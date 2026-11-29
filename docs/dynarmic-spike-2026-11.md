# Dynarmic ARM64 -> x86-64 JIT Spike & Viability Report (November 2026)

- **Date:** 2026-11-17
- **Agent:** c8
- **Branch:** `spike/dynarmic-2026-11`
- **Spike code:** `wsl/dynarmic_spike/{build.sh, wrapper.py, bench.py, README.md}`
- **Build sandbox:** `/root/macrun-tools/dynarmic-spike/` (isolated from `/root/macrun-tools/unicorn-fast` and `/root/macrun-tools/unicorn-src`)
- **Verdict:** **NO (do not swap now — estimated 8–11 engineer-weeks for ~1.28x end-to-end gain at current 34.6% CPU share; revisit only once guest CPU > 70%)**

---

## 1. Fork Selection & WSL2 Build Verification

Both candidate forks were queried on 2026-11-17 before cloning:

| Repository | Default Branch | Archived | Latest Commit SHA | Commit Date | Status |
|---|---|---|---|---|---|
| `lioncash/dynarmic` | `master` | **Yes** (`true`) | `a41c380246d3d9f9874f0f792d234dc0cc17c180` | `2024-03-03` | Frozen upstream |
| **`azahar-emu/dynarmic`** | `master` | **No** (`false`) | `a46601580d5512d324104f985b5f0209dc980ddc` | **`2026-09-26`** | **Selected (2.5 yrs fresher)** |

### Build Summary (`/root/macrun-tools/dynarmic-spike/`)

- **Host:** WSL2 Ubuntu 24.04 (`6.18.33.2-microsoft-standard-WSL2`), 11th Gen Intel Core i7-1165G7 @ 2.80 GHz (Tiger Lake, 8 threads, BMI2/AVX-512), GCC 13.3.0, CMake 3.28.3, Ninja 1.11.1, Boost 1.83.0.
- **Configuration:** `-DCMAKE_BUILD_TYPE=Release -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DDYNARMIC_FRONTENDS=A64 -DDYNARMIC_TESTS=OFF -DDYNARMIC_USE_BUNDLED_EXTERNALS=ON -DDYNARMIC_WARNINGS_AS_ERRORS=OFF` (bundled submodules: `fmt`, `mcl`, `robin-map`, `xbyak`, `zycore`, `zydis`).
- **Outcome:** Built cleanly on **attempt #1** (`171/171` Ninja targets, zero errors). Linked with a 350-LOC C++20 C-ABI fastmem shim (`shim/dynarmic_c_api.cpp`) into `/root/macrun-tools/dynarmic-spike/libdynarmic_spike.so` (`8.3 MiB`).
- **Fastmem configuration:** Each `create_jit()` reserves a 64 GiB (`2^36`) `PROT_NONE | MAP_NORESERVE` arena (`0` bytes initial RSS) bound to `UserConfig::fastmem_pointer` (`fastmem_address_space_bits = 36`, `silently_mirror_fastmem = false`, `enable_cycle_counting = false`, direct host pointers for `tpidr_el0` / `tpidrro_el0`). `set_memory()` promotes touched 4 KiB pages to `PROT_READ | PROT_WRITE` via `mprotect` and selectively invalidates translated code ranges if overwriting previously fetched code pages.
- **Python wrapper (`wsl/dynarmic_spike/wrapper.py`):** `ctypes` wrapper exposing strictly the six required public symbols: `create_jit`, `set_memory`, `write_register`, `read_register`, `run`, `stop`.

---

## 2. Three-Column Benchmark Results

Harness: `python3 wsl/dynarmic_spike/bench.py --iters 10000000 --runs 7`

Each engine runs in an isolated child process so `LIBUNICORN_PATH` loads the exact intended shared library (verified via `/proc/self/maps`). Column **(b)** enables `LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast` **plus** `LUMENWING_FAST_MEMORY=1` (`wsl/arm64_fast_memory.py` `UC_TLB_VIRTUAL` custom C TLB fill) so Unicorn is measured at its strongest production configuration; bare `unicorn-fast` without `LUMENWING_FAST_MEMORY=1` is also noted below.

### Workloads (`10,000,000` iterations each)

1. **Tight Integer Loop** (`4` insns/iter = `40,000,000` guest insns):
   `add x1, x1, x0` -> `sub x0, x0, #1` -> `cmp x0, #0` -> `b.ne loop` -> `svc #0`.
   Verified post-state on all engines: `x0 = 0x0`, `x1 = 0x2d7988896b40` (`10,000,000 * 10,000,001 / 2` mod `2^64`).
2. **Hot Memory `STR/LDR` Loop** (`7` insns/iter = `70,000,000` guest insns, `10M` 64-bit `LDR` + `10M` 64-bit `STR` = `20M` memory ops over a 256-slot / 2 KiB L1-resident ring buffer):
   `and x3, x0, #0x7f8` -> `ldr x4, [x2, x3]` -> `eor x4, x4, x0` -> `add x1, x1, x4` -> `str x1, [x2, x3]` -> `subs x0, x0, #1` -> `b.ne mem_loop` -> `ldr x5, [x2, #8]` -> `svc #0`.
   `ldr` precedes `str` on each slot with a loop-carried `LDR -> EOR -> ADD -> STR` dependency, preventing SSA store-to-load forwarding. Verified post-state on all engines (and against a pure-Python reference at 50k iterations): `x0 = 0x0`, `x1 = 0xd59284b491e6bf29`, `x5 = 0x9456aab7202ca4aa`.

### Benchmark Table (Warm Median of 7 Runs, 10M Iterations)

| Benchmark / Metric | (a) Stock Unicorn (`2.1.4`) | (b) `unicorn-fast` (`+LUMENWING_FAST_MEMORY=1`) | (c) Dynarmic (`azahar` + 64 GiB fastmem) |
|---|---:|---:|---:|
| **Integer loop — warm median** (`40M` insns) | **35.62 ms** (`1,123 MIPS`) | **32.80 ms** (`1,220 MIPS`) | **22.30 ms** (`1,793 MIPS`) |
| Integer loop — best warm run | 32.42 ms (`1,234 MIPS`) | 30.60 ms (`1,307 MIPS`) | 20.03 ms (`1,997 MIPS`) |
| Integer loop — cold 1st run (incl. JIT init) | 34.95 ms | 42.59 ms | 160.71 ms |
| **Memory `STR/LDR` loop — warm median** (`70M` insns) | **938.19 ms** (`75 MIPS`) | **145.77 ms** (`480 MIPS`) | **54.42 ms** (`1,286 MIPS`) |
| Memory `STR/LDR` loop — best warm run | 861.36 ms (`81 MIPS`) | 124.25 ms (`563 MIPS`) | 43.73 ms (`1,601 MIPS`) |
| **Memory throughput** (`20M` 64-bit `LDR`+`STR`) | **21.3 Mops/s** | **137.2 Mops/s** | **367.5 Mops/s** |
| Memory loop — cold 1st run (incl. JIT + fault) | 904.76 ms | 158.12 ms | 56.59 ms |
| **Dynarmic speedup (Integer / Memory)** | **1.60x / 17.24x** | **1.47x / 2.68x** | **1.00x / 1.00x (baseline)** |

*Note on bare `/root/macrun-tools/unicorn-fast` without `LUMENWING_FAST_MEMORY=1`:* Because `unicorn-fast`'s C patches (`exec.c` `find_ram_offset` O(1) bump + `memory.c` `flatview_insert` binary search) target VM mapping churn rather than TCG codegen, bare `unicorn-fast` with Unicorn's default `UC_TLB_CPU` still routes every MMU-off `STR` through QEMU's self-modifying-code C helper (`993.89 ms` / `70 MIPS` / `20.1 Mops/s` on the memory loop; `56.32 ms` on integer loop). Against bare `unicorn-fast`, Dynarmic is **18.26x faster** on memory ops; against `unicorn-fast` + `LUMENWING_FAST_MEMORY=1` (`UC_TLB_VIRTUAL`), Dynarmic is still **2.68x faster** (`54.42 ms` vs `145.77 ms`) because Dynarmic emits direct `[r13 + vaddr]` x86-64 addressing instead of QEMU TCG's software TLB tag lookup on every load and store.

---

## 3. Architectural Gap Audit for a Full `Lumenwing` Swap

Direct inspection of `azahar-emu/dynarmic` (`src/dynarmic/frontend/A64/decoder/a64.inc`, `src/dynarmic/backend/x64/emit_x64_memory.h`, `src/dynarmic/backend/exception_handler_posix.cpp`) against `Lumenwing`'s ARM64 runtime (`wsl/arm64-experiment.py`, `wsl/arm64_mach.py`, `wsl/arm64_pac.py`, `wsl/dyld_cache.py`, `wsl/arm64_cache_bridge.py`, `wsl/arm64_threads.py`) reveals **why Dynarmic cannot run macOS 27.2 `arm64e` / Xcode 27.2 out of the box**: Dynarmic was built for Nintendo Switch (Cortex-A57, ARMv8.0-A) and explicitly omits ARMv8.1–v8.3 extensions.

| Gap Area | Rank | Est. Effort | Root Cause & Required Engineering |
|---|---:|---:|---|
| **1. TBI Pointer Masking** (`TCR_EL1.TBI0`, bits `[63:56]`) | **Easy** | **0.5 wk** (2–3 days) | **Current `Lumenwing`:** `objc4` and `libmalloc` place non-zero tags in bits `[63:56]` on user pointers (`bit 55 == 0`) while kernel-half addresses (`bit 55 == 1`) and instruction fetches must still fault (`wsl/arm64_mach.py:1807-1868`). Unicorn workarounds currently duplicate `mem_map_ptr` regions per tag (`tagged_fault` / `tagged_views`).<br>**Dynarmic status:** `EmitFastmemVAddr<A64EmitContext>` (`emit_x64_memory.h:168-205`) checks `vaddr >> fastmem_address_space_bits` on raw 64-bit `vaddr`, while `MemoryReadCode(vaddr)` is already cleanly separated for instruction fetches.<br>**Fix:** Add ~15 lines in `EmitFastmemVAddr<A64EmitContext>` (and `EmitVAddrLookup`) when a new `UserConfig::enable_tbi0` flag is set: test bit 55 (`bt vaddr, 55; jc abort`) and strip bits `[63:56]` via BMI2 `bzhi` (`shl 8; shr 8` fallback) on data accesses only. Eliminates `tagged_views` aliasing completely. |
| **2. PAC Stripping / Unsigned ARM64e** (ARMv8.3-PAuth) | **Medium** | **1.5–2.0 wks** | **Current `Lumenwing`:** Apple's `dyld_shared_cache_arm64e` and Xcode 27.2 `arm64e` binaries execute hint-space PAC (`PACIASP`/`AUTIASP`), register-space PAC/AUT/XPAC (`PACIA`, `PACDA`, `AUTIA`, `XPACI`), fused auth-branches (`RETAA`, `RETAB`, `BRAA*`, `BLRAA*`), authenticated loads (`LDRAA`, `LDRAB`), and **`PACGA`** (which CoreFoundation and `objc4` use as a keyed 32-bit MAC in bits `[63:32]`, `wsl/arm64_pac.py:14-27`).<br>**Dynarmic status:** In `src/dynarmic/frontend/A64/decoder/a64.inc`, **all 15+ PAC/AUT/XPAC/BRA/RETA/PACGA lines are commented out (`//INST(...)`)** (`BLRAA*` and `LDRAA`/`LDRAB` are absent). Executing any non-hint ARM64e PAC opcode raises `Exception::UnallocatedEncoding`.<br>**Fix:** Uncomment and wire decoder patterns in `a64.inc` (verifying no bitmask ordering collisions), implement unsigned-mode translator visitors (`XPAC*`/`PACI*`/`AUTI*` -> strip/no-op; `RETAA`/`RETAB` -> `RET`; `BRAA*`/`BLRAA*` -> `BR`/`BLR`; `LDRAA`/`LDRAB` -> standard offset/writeback `LDR`64), and implement `PACGA` via a per-process keyed hash callout matching `arm64_pac.execute_pacga`. Validate all encodings against `clang-18 -march=armv8.3-a` test vectors. |
| **3. LSE Atomics & RCpc** (ARMv8.1-LSE + ARMv8.3-RCpc) | **Hard** | **2.5–3.5 wks** | **Current `Lumenwing`:** macOS 27.2 `libsystem_pthread`, `libdispatch`, `libmalloc`, `objc4`, and Swift runtime (`swift_retain`/`swift_release`) unconditionally emit ARMv8.1 LSE atomics (`CAS*` 8/16/32/64, `CASP*` 128-bit pair, `SWP*`, `LDADD*`, `LDCLR*`, `LDEOR*`, `LDSET*`, `LDSMAX*`/`LDSMIN*`/`LDUMAX*`/`LDUMIN*`, `ST<OP>*` aliases) and ARMv8.3 RCpc (`LDAPRB`, `LDAPRH`, `LDAPR`, `LDAPUR*`). Unicorn enables all of these via `ctl_set_cpu_model(UC_CPU_ARM64_MAX)`.<br>**Dynarmic status:** In `a64.inc`, `CASP`, `CAS*`, `LDADD*`, `SWP*`, and `LDAPR*` are **all commented out (`//INST(...)`)**, and `LDCLR`/`LDEOR`/`LDSET`/`LD*MAX`/`LD*MIN` are completely absent. Dynarmic only implements ARMv8.0 `LDXR`/`STXR` exclusives.<br>**Why Hard:** Spans all four compiler tiers: (1) ~45 instruction decode entries across 4 sizes x 4 orderings; (2) new non-eliminable atomic RMW/CAS/CAS128 IR opcodes in `ir/opcodes.inc` + `dead_code_elimination_pass.cpp` (critical when `Rt == XZR` for `STADD`/`STSET`); (3) x86-64 codegen (`lock cmpxchg`, `lock cmpxchg16b`, `lock xadd`, `xchg`, and CAS retry loops for `LDCLR`/`LDSET`/`LDMIN`/`LDMAX`); and (4) **SIGSEGV fastmem patch stubs** (`GenFastmemFallbacks` in `a64_emit_x64_memory.cpp:114-275` currently only generates stubs for plain reads/writes — an unregistered `lock xadd` faulting on a cold `dyld_shared_cache` page triggers `ASSERT_FALSE("iter != fastmem_patch_info.end()")`!). |
| **4. Darling / `Lumenwing` Syscall, Lazy-Pager & Bridge Surface** | **Hard** | **3.5–5.0 wks** | **Current `Lumenwing`:** Runs ARM64e user-space frameworks atop a 49-module Python Darwin virtual kernel (`MachVM` / `ThreadedMachVM` / `IPCKernel` + `CacheBridge` + `dyld_cache.Pager` + `ImagePager`). Five deep mismatches exist with Dynarmic's execution model:<br>1. **Lazy shared-cache & Mach-O paging (`dyld_cache.py`, `arm64_fast_memory.py`):** Pages fault in on demand, strip slide-v5 PAC bits, map via `mprotect`, and **restart the faulting instruction**. In Dynarmic, `recompile_on_fastmem_failure = true` permanently blacklists any block that ever took a cold page fault from using fastmem unless `SigHandler` (`exception_handler_posix.cpp`) is extended to resolve demand-paged faults *in-place* inside the signal handler (`mprotect` + populate page + `return` to re-execute the faulting `mov` at the same RIP!).<br>2. **Per-page `PROT_READ`/`WRITE`/`EXEC` vs permission faults:** `mprotect`, ImageIO guard pages (`PROT_NONE`), and `__DATA_CONST` TPRO require distinguishing *unmapped lazy faults* from *permission violations* (`SEGV_MAPERR` vs `SEGV_ACCERR` in `siginfo_t`) and cleanly aborting to Python with exact faulting guest PC rather than mid-block state.<br>3. **47-bit guest VA layout:** `Lumenwing` places `dyld_shared_cache` at `0x180000000`, `MachVM` allocations at `0x100000000000` (`16 TiB`), and `GUEST_HEAP` at `0x540000000000` (`84 TiB`). A `2^47` fastmem reservation exhausts Linux x86-64's `128 TiB` user VA space, requiring either relocating `MachVM`/`GUEST_HEAP` into a `2^39` (`512 GiB`) arena or hybrid fastmem + sparse page table.<br>4. **PC-targeted bridge hooks (`CacheBridge`):** Dynarmic has no `UC_HOOK_CODE`/`UC_HOOK_BLOCK` equivalent; intercepting 60+ `_dyld_*`/`_dlopen`/`__tlv_bootstrap` addresses requires injecting `SVC #thunk_id` trampolines during `MemoryReadCode` or adding frontend PC hook checks.<br>5. **49-module `Uc` adapter & cooperative thread context switching (`arm64_threads.py`):** Wrapping X0..X30, Q0..Q31, SP, PC, NZCV, FPCR, FPSR, `TPIDR_EL0`, `TPIDRRO_EL0`, `mem_regions()`, and `UcError` parity across the existing test suite. |

**Total Estimated Effort for a Production `Lumenwing` Swap:** **8 to 11 engineer-weeks** (single senior systems/JIT engineer, including differential fuzzing of LSE/PAC encodings and passing all existing `Lumenwing` ARM64/MachVM/WindowServer tests).

---

## 4. Whole-System ROI & Verdict

### Amdahl's Law Against Live `Lumenwing` Flamegraphs (`spy-r81.raw`)

Per `docs/unicorn-perf-2026-11.md` (Section 1, post-`unicorn-fast` + `LUMENWING_FAST_MEMORY=1` live capture `spy-r81.raw`), guest CPU execution inside `Uc.emu_start` accounts for **34.59%** of live wall-clock samples (the remaining **65.41%** is Python UI input-file polling, `MachVM` / IPC / WindowServer host handling, and `dyld_cache` Python slide-v5 paging).

Even applying Dynarmic's full **2.68x** hot memory-loop advantage over `unicorn-fast + LUMENWING_FAST_MEMORY=1` across all of `Uc.emu_start`:

$$\text{Projected End-to-End Speedup Today} = \frac{1}{(1 - 0.3459) + \frac{0.3459}{2.68}} = \mathbf{1.28\times} \quad (\approx 21.8\% \text{ wall-clock reduction})$$

### Final Verdict: **NO (Do Not Swap Now)**

1. **Dynarmic's raw JIT + fastmem engine is genuinely fast** — **1.47x faster** on integer ALU (`1,793 MIPS` vs `1,220 MIPS`) and **2.68x faster** on memory-intensive loops (`1,286 MIPS` / `367.5 Mops/s` vs `480 MIPS` / `137.2 Mops/s`) than our best `unicorn-fast + LUMENWING_FAST_MEMORY=1` stack (and **17.24x faster** than Stock Unicorn).
2. **However, Dynarmic is strictly an ARMv8.0-A JIT today.** Bringing up ARMv8.1 LSE atomics, ARMv8.3 RCpc, ARMv8.3 unsigned PAC + `PACGA`, in-signal-handler demand paging without fastmem blacklisting, and a 49-module `MachVM`/`CacheBridge` adapter requires **8–11 engineer-weeks** of high-risk compiler/signal-handler work and permanent maintenance of a custom Dynarmic fork.
3. **At today's 34.6% guest-CPU share, an 8–11 week rewrite buys at most ~1.28x end-to-end speedup**, whereas Unicorn's `UC_CPU_ARM64_MAX` + `unicorn-fast` + `LUMENWING_FAST_MEMORY=1` **already runs ARMv8.1 LSE + ARMv8.3 RCpc + 480 MIPS virtual-TLB correctly today**.
4. **Re-evaluation trigger:** Keep this spike (`wsl/dynarmic_spike/`) as the reference harness. Revisit a Dynarmic swap **only after** (a) Xcode 27.2 reaches interactive IDE / `xcodebuild` execution under Unicorn and (b) Python host/UI overhead is reduced such that `Uc.emu_start` exceeds **70–80%** of wall-clock runtime (where Dynarmic's 2.68x JIT advantage translates into a **>2.0x** end-to-end speedup).
