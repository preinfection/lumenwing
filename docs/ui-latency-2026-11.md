# UI Input & Framework Lazy-Binding Latency Report (November 2026)

- **Date:** 2026-11-17
- **Branch:** `perf/ui-latency-2026-11`
- **Owned files modified/added:**
  - `wsl/arm64_window_input_fast.py` (new — event-driven `inotify` watcher + lock-free WSL2 9P relay)
  - `wsl/arm64_window_input.py` (internals swapped to `arm64_window_input_fast` with 1-line fallback; public API unchanged)
  - `wsl/framework_warm_load.py` (new — background Mach-O export trie & `LC_SYMTAB` warm-loader + zero-copy `ExportTrie` / `Loader.lookup` hooks)
  - `wsl/apply-darling-additions.sh` (additive `$ADD/manifest.json` stub manifest emission)
  - `wsl/arm64-experiment.py` (top-of-file `LUMENWING_WARM_FRAMEWORKS=1` default-on flag)
  - `tests/run.mjs` (new regression & latency tests; `76/76` passing)
- **Ownership boundary verification:** `arm64_windowserver.py`, `arm64_bridge.py`, `arm64_skylight_transaction.py`, `drive_run.py`, `arm64_mach.py`, `arm64_dyld.py`, and `arm64_translation_cache.py` were **not** modified.

---

## 1. Baseline Bottleneck Analysis (`/root/macrun-prof` & `r88`–`r90` Runs)

### 1.1 Live `py-spy` CPU Profile (`/root/macrun-prof/spy-r81.raw`)

After `LUMENWING_FAST_MEMORY=1` and `unicorn-fast/libunicorn.so.2` reduced `Uc.mem_map_ptr` from `41.48%` (`spy-toggles.raw`) to `1.08%`, filesystem polling inside `wsl/arm64_window_input.py` became the single largest host CPU stall in live UI runs (`555` total samples):

| Function (`spy-r81.raw`) | Self Samples | % Total CPU | Call Path |
|---|---:|---:|---|
| `Path.stat` (`pathlib.py:842`) | 88 | **15.86%** | `MachVM.time_trap` -> `poll_input` -> `dump_threads` / `arm64_guest_watch.poll` |
| `os.path.exists` (`<frozen genericpath>:19`) | 40 | **7.21%** | `MachVM.time_trap` -> `poll_input` -> `poll_input_trace` (`trace-on`) |
| `Path._scandir` / `_WildcardSelector` | 21 | **3.78%** | Directory enumeration in `poll_input` (`*.json`) |
| **Combined `poll_input` polling** | **149 (incl.)** | **26.80% incl. / 23.07% self (`stat` + `exists`)** | Every `50 ms` (`20 Hz`) + `1 Hz` request checks across WSL2 9P (`/mnt/c`) |

In addition to burning 23–27% of host CPU at idle, gating `poll_input` behind a `50 ms` `input_next_poll` interval meant every viewer mouse/key event waited up to `50 ms` (plus 9P round-trip latency on `/mnt/c`) before reaching WindowServer.

### 1.2 Cold `dlsym` & First-Frame Lazy-Binding Bottleneck (`/root/macrun-prof/prof.raw` & `dyld_cache.py`)

In `prof.raw` (`12,540` native + Python samples), symbol/export resolution accounted for **`739` samples (`5.89%`)**. Code inspection of `dyld_cache.ExportTrie.walk` (`wsl/dyld_cache.py:111`) and `arm64_dyld.Loader.lookup` (`wsl/arm64_dyld.py:754-785`) exposed two compounding causes of multi-millisecond UI freezes during first-frame SwiftUI toolbar and Darling stub rendering:

1. **Per-node multi-megabyte buffer copy inside `ExportTrie.walk`:**
   Every node step in `ExportTrie.walk(name)` executed `cursor = Cursor(self.data)`, and `Cursor.__init__` executed `self.data = bytes(data)` — copying an entire `0.5–2.5 MB` export trie buffer on **every single trie depth step** (~10–20 MB copied per cold symbol lookup in a large framework such as `SwiftUI`, `AppKit`, or `IDEKit`).
2. **Linear cold scan across 70–200+ frameworks on `dlsym(RTLD_DEFAULT, ...)` and `search_closure`:**
   First-frame toolbar rendering triggers lazy `dlopen`/`dlsym` lookups that probe dozens of frameworks before finding (or negatively confirming) each symbol, multiplying the cold trie cost across every loaded framework on the main thread.

### 1.3 Historical `r88`–`r90` Baseline Run Timestamps

Recorded from live capture artifacts (`<live>/ca-commits/*-commit.json` and `<live>/input/input-log.jsonl`):

| Run | First Paint (`0-commit.json`) | Window Settle (`5-commit.json`) | First Interactive Click -> Next Commit | Subsequent Toggle Commit Latencies |
|---|---:|---:|---:|---:|
| `r88` | `1794962323.816` | `1794962345.104` (`+21.29 s`) | `1,568.4 ms` | — |
| `r89` | `1794964393.504` | `1794964411.685` (`+18.18 s`) | `35,734.8 ms` (`74.18 s` from `0-commit`) | `680.6 ms`, `627.5 ms` |
| `r90` | `1794968327.046` | `1794968352.806` (`+25.76 s`) | `47,175.5 ms` (`92.03 s` from `0-commit`) | `941.9 ms`, `683.4 ms` |

---

## 2. Architecture of Changes

### Part 1 — Event-Driven Input Bridge (`wsl/arm64_window_input_fast.py` + `wsl/arm64_window_input.py`)

- **Kernel `inotify` watcher (`InotifyInputWatcher`):**
  Uses `pyinotify` when installed or raw `libc.so.6` `inotify_init1(IN_NONBLOCK | IN_CLOEXEC)` / `inotify_add_watch` via `ctypes` to watch:
  - `<LUMENWING_INPUT_DIR>` (`*.json` viewer click/key/wheel files and `trace-on`),
  - `<live>` (`guest-watch.txt`, `threads-dump-request`, `watch-on`, `messages-on`, `watch-at.json`, `calls-on`, plus dynamic creation of `input` or `ca-commits`),
  - `<live>/ca-commits` (`*-commit.json` and `capture-format.json`).
- **WSL2 9P (`/mnt/c`, `V9FS_MAGIC = 0x01021997`) detection & lock-free off-thread relay:**
  On WSL2 `drvfs` (`/mnt/c`), Linux `inotify_add_watch` returns a valid watch descriptor (`wd >= 0`) without emitting host VFS notifications. `arm64_window_input_fast.py` inspects `statfs` `f_type`; on native Linux filesystems (`ext4`/`tmpfs`) it runs with zero threads (100% fork-safe for `arm64_process.py`), while on `v9fs` (`0x01021997`) an off-main-thread daemon scanner collects directory snapshots outside the watcher lock and pulses a real `/tmp` `inotify` descriptor — eliminating 100% of main-thread `Path.stat` / `os.path.exists` / `os.listdir` syscalls during steady-state guest execution.
- **Public API & 1-line fallback:**
  `wsl/arm64_window_input.py` retains its exact public API and falls back to `_poll_input_legacy(kernel)` via:
  ```python
  if not is_inotify_available(): return _poll_input_legacy(kernel)
  ```
  Delivered `input-log.jsonl` records now include `queued_at` and `latency_ms` alongside `at`.

### Part 2 — Eager Framework Symbol Warm-Loader (`wsl/framework_warm_load.py` + `wsl/apply-darling-additions.sh`)

- **Additive Darling stub manifest (`wsl/apply-darling-additions.sh`):**
  Emits `$ADD/manifest.json` (`17` Darling components, `173` stubbed C/ObjC symbols, build outputs, installed `/usr/local/libexec/darling` Mach-O paths, and canonical macOS install names) without altering what `apply-darling-additions.sh` patches or installs.
- **Background warm-loader worker (`wsl/framework_warm_load.py`):**
  Wired behind `LUMENWING_WARM_FRAMEWORKS=1` (default on) at the top of `wsl/arm64-experiment.py`. On startup, a daemon worker thread walks:
  1. All `17` Darling stub components & installed Mach-O libraries from `manifest.json` (`17/17` Mach-Os warmed, handling both universal `x86_64`/`i386` and `arm64` slices plus `cctools` empty-edge tries and `LC_SYMTAB`),
  2. All `54` Mach-O frameworks under `/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Frameworks`,
  3. All `19` counterpart UI/toolbar shared-cache frameworks (`SwiftUI`, `SwiftUICore`, `AttributeGraph`, `AppKit`, `HIToolbox`, `HIServices`, `QuartzCore`, `CoreGraphics`, `Foundation`, `CoreFoundation`, `ServiceManagement`, `CloudKit`, `CFNetwork`, `AE`, `CarbonCore`, `libsystem_trace`, `libcompression`, `libxar`, `libcorecrypto`),
  resolving **`186,214` exported symbols** across **`90` frameworks** into O(1) lookup tables (`50.7 ms` from `/tmp` marshal snapshot; `853.8 ms` cold Xcode+Darling walk) and installing runtime O(1) warm hooks + a zero-copy `_fast_walk_one` fallback on `dyld_cache.ExportTrie.get` and `arm64_dyld.Loader.lookup`.

---

## 3. Before / After Measurements

### 3.1 Input Delivery Latency & Main-Thread Syscall Elimination (`30` Viewer Clicks + `MachVM.time_trap` Loop)

| Environment & Mode | Mean `latency_ms` | Median `latency_ms` | p95 `latency_ms` | Max `latency_ms` | Main-Thread `stat` / `exists` / `listdir` Calls (1.5 s) | Improvement |
|---|---:|---:|---:|---:|---:|---:|
| **Linux ext4 (`/tmp`) — Before (`LUMENWING_DISABLE_INOTIFY=1`)** | `25.523 ms` | `23.909 ms` | `47.546 ms` | `49.077 ms` | `2` / `1` / `32` (`35` total) | Baseline |
| **Linux ext4 (`/tmp`) — After (`inotify-fast`)** | **`1.105 ms`** (`2.253 ms` under load) | **`1.009 ms`** | **`1.430 ms`** | **`4.234 ms`** | **`0` / `0` / `0` (`0` total)** | **`23.1×` lower mean latency (`-95.7%`), `100%` polling syscalls eliminated** |
| **WSL2 9P (`/mnt/c`) — Before (`LUMENWING_DISABLE_INOTIFY=1`)** | `69.084 ms` | `66.013 ms` | `139.830 ms` | `144.923 ms` | `2` / `1` / `34` (`37` 9P RPCs) | Baseline (`23.07%` CPU in `spy-r81.raw`) |
| **WSL2 9P (`/mnt/c`) — After (`inotify-fast` + 9P relay)** | **`36.228 ms`** | **`35.303 ms`** | **`45.779 ms`** | **`62.273 ms`** | **`0` / `0` / `0` (`0` on main thread)** | **`1.91×` lower mean / `3.05×` lower p95, `+27.2%` guest trap throughput, `0` main-thread 9P stats** |

#### Logged Timestamp Excerpts (`input-log.jsonl`)

**Before (`LUMENWING_DISABLE_INOTIFY=1`, legacy 50 ms polling):**
```json
{"kind": "input", "action": "delivered", "event": "left-down", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 1, "queued_at": 1794971809.9043374, "latency_ms": 48.55, "at": 1794971809.952887}
{"kind": "input", "action": "delivered", "event": "left-up", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 2, "queued_at": 1794971809.9157226, "latency_ms": 76.935, "at": 1794971809.992658}
{"kind": "input", "action": "delivered", "event": "left-down", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 3, "queued_at": 1794971809.9634626, "latency_ms": 29.549, "at": 1794971809.9930112}
```

**After (`arm64_window_input_fast.py`, `inotify` active):**
```json
{"kind": "input", "action": "delivered", "event": "left-down", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 1, "queued_at": 1794971812.2943764, "latency_ms": 1.375, "at": 1794971812.2957513}
{"kind": "input", "action": "delivered", "event": "left-up", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 2, "queued_at": 1794971812.302759, "latency_ms": 0.844, "at": 1794971812.3036027}
{"kind": "input", "action": "delivered", "event": "left-down", "x": 240.0, "y": 314.0, "window": 7, "owner": 3, "event_number": 3, "queued_at": 1794971812.3143752, "latency_ms": 1.354, "at": 1794971812.3157291}
```

---

### 3.2 First-Frame Toolbar & Stub `dlsym` Lookup Pass (`74` Loaded UI + Xcode Frameworks, `164` Symbols)

Queries `164` real `AppKit`, `SwiftUI`, `HIToolbox`, `QuartzCore`, Darling stub, `IDEKit`, and `IDEFoundation` symbols (including `50` missing-symbol toolbar probes that traverse all `74` frameworks):

| Metric | Cold Baseline (`LUMENWING_WARM_FRAMEWORKS=0`) | Warm Eager-Load (`LUMENWING_WARM_FRAMEWORKS=1`) | Improvement |
|---|---:|---:|---:|
| **Total First-Frame `dlsym` Burst (`164` lookups)** | `234.11 ms` (`547.84 ms` cold cache) | **`18.20 ms`** (`17.73 ms` best) | **`12.86×` – `30.10×` faster (`-215.9 ms` to `-529.6 ms`)** |
| **Mean Latency per `dlsym`** | `1.426 ms` (`3.338 ms` cold) | **`0.111 ms`** | **`12.85×` – `30.07×` faster** |
| **p95 Latency per `dlsym`** | `3.152 ms` (`9.303 ms` cold) | **`0.161 ms`** | **`19.58×` – `57.78×` faster** |
| **Max Single-Symbol `dlsym` Pause** | `7.315 ms` (`12.302 ms` cold) | **`1.073 ms` – `1.975 ms`** | **Eliminates tens-of-ms main-thread stalls** |
| **Warm Symbol Table Coverage** | `0` frameworks | **`90` frameworks (`186,214` symbols: `17` Darling + `54` Xcode + `19` UI cache)** | **`8,773` O(1) warm hits, `0` cold fallbacks** |

---

### 3.3 Fresh End-to-End ARM64 `--native-runtime` Session (First-Paint / Lazy-Load -> Interactive Click Response)

Executed via `wsl/arm64-experiment.py --host-bridge --native-runtime --unsigned-pac` (`LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast`, `LUMENWING_FAST_MEMORY=1`, `LUMENWING_CACHE_MAP_WHOLE=1`) loading `CoreGraphics`, `ServiceManagement`, and `HIToolbox` dynamically via `dlopen`, running `245` `dlsym(RTLD_DEFAULT, ...)` toolbar/stub lookups, and processing `8` live viewer clicks during the guest runloop:

| Metric | Fresh Baseline (`WARM_FRAMEWORKS=0`, Legacy Poll) | Fresh Optimized (`WARM_FRAMEWORKS=1`, `inotify`) | Improvement |
|---|---:|---:|---:|
| **Process Start -> Interactive Completion** | `29,048.52 ms` (`1794973182.739` -> `1794973211.788`) | **`26,926.97 ms`** (`1794973211.798` -> `1794973238.725`) | **`-2,121.55 ms` (`-2.12 s` / `7.3%` faster end-to-end)** |
| **Viewer Click -> Kernel Delivery (`8` clicks during run)** | `1,511.4 ms` – `1,956.2 ms` (mean `1,733.8 ms`, stalled behind cold `dlsym` + poll window) | **`0.709 ms` – `2.885 ms` (mean `1.998 ms`)** | **`867×` faster interactive click response (`-1,731.8 ms`)** |

---

## 4. Test & Regression Summary

- `node tests/run.mjs`: **`76 passed, 0 failed`** (all `70` prior unit, `osascript`, `darling-additions`, and end-to-end conversion/Darling tests plus `6` new `input-fast` and `warm-load` checks).
- `python3 tests/arm64-window-input-test.py`: **`19/19` passed** in default `inotify` mode (`0.277 s`), fallback `LUMENWING_DISABLE_INOTIFY=1` mode (`0.399 s`), and WSL2 `/mnt/c` 9P relay mode (`7.023 s`).
- `python3 tests/arm64-guest-watch-test.py`: **`8/8` passed**.
- `python3 tests/arm64-spawn-test.py`: **`12/12` passed** (verified fork-safety across `arm64_process.py`).
- `python3 tests/dyld-cache-test.py`: **`16/16` passed**.
- `python3 tests/arm64-dyld-rpath-test.py` & `tests/arm64-objc-dyld-test.py`: **`23/23` passed**.
