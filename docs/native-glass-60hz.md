# Native Glass and 60 Hz validation

Macrun captures transactions from an Apple `NSGlassEffectView` fixture and Xcode 27.2. The experimental Metal path draws a visible Glass view over the fixture's changing backdrop and renders the captured Xcode license window on the Intel Iris Xe. Macrun's normal software path draws the fixture as a plain backdrop. Stable 60 FPS in Xcode remains unverified.

## Native frame path

- The companion batches each native log marker into one syscall, starts polling promptly for a commit seed transition, and backs off to longer polls when idle.
- An inline transaction without descriptors reads directly into the reusable Mach message buffer. The host builds packets in a mutable buffer and reuses the hashes it has already verified against the capture manifest.
- The companion publishes completed pixels before hashing them and writing the diagnostic receipt. Receipts record monotonic intervals for staging, applying, rendering, and publishing. A damage-only commit that performs no render acknowledges the source without publishing a stale frame.
- Guest thread suspension and resumption now maintain a suspend count and preserve existing wait state. This fixes the first measured AppKit blocker in the fixture. [XNU thread suspension and resumption](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/kern/thread_act.c)
- Large permanent no-access address reservations now have a separate 128 GiB virtual address budget. Host-backed mappings still use the configured memory budget. An overwrite of a reservation with backed memory must fit that budget before the old mapping is changed.

## What the measurements show

Each color test rendered 620 changing Apple CALayer frames, one native pass per commit, using fast Unicorn, whole-cache mapping, and a Linux filesystem for both ends of the replay. The cadence checker discarded ten warmup frames. Intervals below are between complete frame publications and exclude Windows presentation and Xcode's own update time.

| Workload | Measured intervals | Median | p99 | Worst | Over 16.67 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 64 × 48 changing color fixture | 609 | 4.95 ms | 6.56 ms | 13.93 ms | 0 |
| 320 × 228 changing color fixture | 609 | 6.76 ms | 11.08 ms | 15.90 ms | 0 |
| 320 × 228 one-pass Glass replay | 1 | 32.67 ms | — | 32.67 ms | 1 |

In a separate short A/B run, the same three small plain-color commits produced identical hashes with the old poll settings and the new defaults. The two post-startup intervals went from 77.08/73.92 ms to 50.63/22.17 ms on stock Unicorn. The Glass replay's later native render-to-marker phase took 20.84 ms on its own, above the complete 60 Hz frame budget.

The WSL Vulkan inventory currently exposes llvmpipe, a CPU device. Macrun's companion uses QuartzCore's software callbacks. GPU-backed rendering of the actual Glass material remains a separate milestone. A Windows display trace is required to verify actual presentation cadence. [DXGI frame latency and presentation](https://learn.microsoft.com/en-us/windows/uwp/gaming/reduce-latency-with-dxgi-1-3-swap-chains)

The Windows viewer's GDI check copied all 320 × 228 RGB pixels from the saved native replay correctly. That check uses an offscreen Windows bitmap that does not measure display timing.

## Fresh Xcode startup

The first default-appearance Xcode 27.2 launch stopped in libmalloc with `pointer range initial reservation failed`. Cocoa's allocator requested a 24 GiB inaccessible address range while Macrun was charging virtual reservations to the 4 GiB memory budget. The separate reservation budget fixed that crash.

The subsequent 80-second capture ended while Xcode was discovering SDKs. The 165-second capture reached the Apple TV, Watch, and XR SDK build specifications. Both timed out before WindowServer request `30263`, which creates a window. The last request was `30208`, which sets event coalescing. Neither capture contained a Core Animation commit, so the companion had no frame to render. This describes the isolated default-appearance launches. Earlier Macrun runs captured Xcode windows.

Guest C-string reads now copy up to 256 bytes at a time within the current memory page. The guard-page regression checks that a path ending at the last readable byte still works. A 200-byte path in Unicorn took one bridge read instead of 201, with a median of 2.34 µs instead of 348.44 µs over five batches of 2,000 reads. A separate 165-second Xcode run reached another platform specification but still had no commits. The microbenchmark measures only path copying.

The extended capture used fast Unicorn, whole-cache mapping, and an isolated Linux-backed guest home and capture directory. It went through SDK and extension setup, parsed build specs, and rendered UI assets. The first window creation was at about 3m 27s. Commit 0 arrived at about 3m 56s and applied without a drawable root. Commit 1 arrived at about 4m 04s with the layer tree and rasters for the Xcode and Apple SDKs Agreement window. The companion rendered and published it at 480 × 632. The Windows viewer verified the pixels through an offscreen GDI copy. Xcode subsequently waited for an event on the agreement; the probe ended there without input.

The one-pass exact replay rendered four Xcode frames across five same-context commits. The three subsequent publish intervals were 61.17, 67.37, and 60.35 ms. The native draw-to-marker phase alone took 38.20 to 39.89 ms on those three commits. Relocating ten verified self-context portal references removed all ten missing-source annotations in the last native tree. All four corresponding frame hashes were unchanged, even though the tree contains `glassBackground` filters. The extended startup solved the missing first frame. Its timing and the replay timings measure different stages.

To rerun the cold-start check from the repository in the provisioned Ubuntu environment:

```bash
run=$(mktemp -d)
tools=/root/macrun-tools
env -u MACRUN_EXTRA_ROOT -u MACRUN_INPUT_DIR -u MACRUN_CHECKPOINT \
  PYTHONPATH="$tools/arm64-deps" LIBUNICORN_PATH="$tools/unicorn-fast" \
  MACRUN_FAST_MEMORY=1 MACRUN_CACHE_MAP_WHOLE=1 \
  MACRUN_WRITABLE_ROOT="$run/home" MACRUN_CA_CAPTURE_DIR="$run/ca-commits" \
  MACRUN_LIVE_DIR="$run/live" MACRUN_PROGRESS=1 \
  python3 wsl/arm64-experiment.py /root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode \
  --native-runtime --host-bridge --unsigned-pac --memory-mb 4096 \
  --wall-seconds 420 --timeout-us 420000000 --trace "$run/trace.json" \
  --shared-cache "$tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e" \
  --library-root "$tools/xcode-system-resources-27.2" \
  --library-root "$tools/mobiledevice-27.2/root" --library-root "$tools/os-files-27.2"
```

Read `live/progress.json`, `live/windowserver.log`, and `ca-commits/capture-format.json` in that run directory to distinguish active startup, a created window, and a saved commit.

## Xcode frame latency

The 16.67 ms budget includes QuartzCore, the frame handoff, and Windows presentation. The native draw and log time is already part of the publish-to-publish interval. A captured license dialog gives three publication intervals after the first drawable frame, including two with identical pixels. It is a regression workload, with a changing sustained Xcode workload still needed for a 60 Hz result.

The saved transactions contain the source's monotonic scheduling timestamps. After a WSL restart, these timestamps were ahead of the replay's clock. QuartzCore's server thread armed an approximately 500 ms timer while draining the future transaction. For saved replays, `--apply-future-commits-now` adjusts only the future scheduling header in the companion's copy. Frame receipts disclose which commits were changed. Live producer sessions retain their own scheduling.

| 480 × 632 Xcode license dialog replay | Commit 2 | Commit 3 | Commit 8 |
| --- | ---: | ---: | ---: |
| Exact replay after a WSL restart | 581.43 ms | 587.12 ms | 659.36 ms |
| Saved timestamp rebasing, one pass | 49.84 ms | 60.55 ms | 48.02 ms |
| Rebasing and the existing damage renderer | 27.98 ms | 65.20 ms | 21.86 ms |

The four frame hashes matched across these runs, and all original capture files retained their hashes. Source changes that caused the software renderer to repaint incurred about 36 ms inside the render-to-marker phase even with damage mode. The two lighter commits spent 4–6 ms in that phase. Profiling the costly draw identified QuartzCore's ARM64 software texture sampling and color multiplication loops. Two local experiments accelerated those loops while matching all four hashes, but the changed frame still spent 33–37 ms in the draw phase. Those experimental hooks are outside the runtime. The measurements in the table stop at Linux-side complete-frame publication.

The Windows viewer now responds to directory-change notifications when available and continues polling as a fallback. For a lower-latency handoff, the companion can stream the latest complete BGRA frame over authenticated localhost. Repeated 60-frame cross-WSL publish-and-read checks using bytes from the native 480 × 632 capture delivered all pixels intact. After connection startup the median request-to-readable-frame time was 2.09–2.21 ms and the worst observed time was 3.90 ms. The shared-folder version of this probe took 22.28 ms median. Both include a Windows-to-WSL command to trigger publication and exclude scanout. An actual QuartzCore companion replay also delivered a frame over this route that passed the Windows viewer's offscreen GDI pixel check.

In WSL, append `--stream-frames /mnt/c/path/to/stream.json` to the companion command. Use a fresh, user-local descriptor filename and keep `--out` on the Linux filesystem. On Windows, run the viewer with `--directory C:\path\to\run --stream-descriptor C:\path\to\stream.json`. The descriptor is removed when the companion closes. The viewer consumes the newest complete frame, so a slow viewer can skip older frames.

XNULinux runs its hosted kernel on ARM64 Linux. Its published GPU bridge uses the virtio-gpu Venus driver, and its DGX Spark run uses CPU rendering. The Macrun test host reports x86_64 under WSL. XNULinux's Metal-to-Vulkan code is a reference for a separate renderer backend. [XNULinux architecture and requirements](https://github.com/AFK-surf/xnulinux#how-it-works)

### Hardware path and upstream tests

An isolated Mesa Dozen 26.3.1 installation exposed the physical Intel Iris Xe to Vulkan through D3D12. Macrun's two Metal shim render-and-readback tests passed on that device. The driver was extracted to a separate directory and selected with `VK_DRIVER_FILES` and `LD_LIBRARY_PATH` for these tests. The distribution's graphics packages were left in place. [Kisak Mesa package archive](https://launchpad.net/~kisak/+archive/ubuntu/kisak-mesa)

The upstream metal2vulkan CLI compiled four render pipelines and six compute entry points from Xcode 27.2's original DTGanacheImageViewer shader library. The emitted SPIR-V passed validation. The shaders belong to Xcode's image viewer. Actual QuartzCore Glass pipelines and their pixels require separate verification. [metal2vulkan](https://github.com/steelbrain/metal2vulkan/tree/fc9c999)

Apple's `MTLCreateSystemDefaultDevice` calls SkyLight's display accelerator query. Macrun now handles that request and reports that there is no Darwin accelerator attached to its guest display. The Linux GPU is available to Macrun's host Vulkan code. The guest accelerator and the host device are distinct interfaces.

The isolated XNULinux prototype cross-compiled its Objective-C++ plugin for the ARM64 guest and built its Rust Metal bridge as an x86-64 Linux library. The plugin's private bridge calls use typed marshalling across the guest boundary. They opened a real Iris Xe device and queue from the QuartzCore guest, outside the default runtime. QuartzCore's first GPU draw accepted the captured Xcode license-window transaction and entered the renderer with an Iris Xe render target. The bridge created the command buffer and render encoder after translating the attachment handles. QuartzCore then reached the unwired viewport call before submitting a draw or producing pixels. [XNULinux Metal plugin](https://github.com/AFK-surf/xnulinux/tree/803cfe0/gpu/xnu-cpu-metal)

QuartzCore requests its approximately 179 MiB Metal library with one file read. Large regular-file reads now copy in 4 MiB pieces after validating the guest destination, with a 256 MiB request limit. The actual QuartzCore library loaded and the guest Metal renderer initialized in the prototype. A regression exercises positional reads and verifies that invalid destinations fail before modifying guest memory.

The GPU render-and-readback test at 480 × 632 alternated two full-screen shaders. All 620 GPU frames matched their expected pixels. The 600 timed samples after warmup had a median of 12.73 ms, a p99 of 22.18 ms, and a maximum of 24.33 ms. There were 87 misses at 16.67 ms. These times exclude QuartzCore, the Windows transfer, and screen presentation.

A fresh Xcode 27.2 window captured 13 transactions. Its ordered window received 120 scroll events, and the capture count stayed at 13. This run provides no changing scroll frames for an end-to-end 60 Hz result.

The companion stages verified commit packets in memory and exposes them to the guest through its existing read-only packet path. The native color companion test and byte-for-byte packet regression passed. The actual 480 × 632 Xcode replay reproduced all four frame hashes with the new feed. Its three publication intervals in that run were 28.17, 57.82, and 19.15 ms.

### Native Glass through Metal on the Iris Xe

`scripts/probe-quartzcore-metal.py` starts the companion with Apple's Metal callbacks and the isolated XNULinux plugin. The bridge translates QuartzCore's texture uploads, pipeline descriptors, shader specializations, and indexed draws. It submits and waits for QuartzCore's command buffers, reads the actual target texture by its typed guest handle, and flips the texture rows for the Windows viewer. The normal companion publishes the BGRA frames and records the backend in its receipts.

The 320 × 228 AppKit fixture drew its native Glass shape. Across a horizontal row inside the blue backdrop, a pixel outside the shape was RGB `0,136,255` and a pixel inside was `74,202,255`. The prior software replay showed the blue backdrop throughout that row. The first Xcode draw also invoked Apple's `glass_background_sdf_cr_lph` and `sdf_filter_vert_lph` pipeline. The release bridge streamed an actual 480 × 632 Xcode frame over localhost, and the Windows viewer verified all RGB pixels through an offscreen GDI copy. Exact visual comparison against a physical Mac remains open.

| Release Metal bridge workload | Post-warmup publication intervals | Median | Maximum | Over 16.67 ms |
| --- | ---: | ---: | ---: | ---: |
| 480 × 632 Xcode license capture, damage mode | 3 | 110.38 ms | 409.47 ms | 3 |
| 320 × 228 Glass fixture, Iris Xe | 111 | 65.12 ms | 175.64 ms | 111 |
| 320 × 228 Glass fixture, CPU Vulkan renderer | 111 | 58.77 ms | 149.63 ms | 111 |

The license workload published four frames. Two intervals repeated the prior pixels, and the interval with a changed frame took 409.47 ms. That frame spent 371.51 ms in the render-to-marker phase. The Glass fixture's Iris Xe render-to-marker median was about 55 ms after warmup, including GPU readback. Each fixture run published 122 changing frames. Each frame file matched its receipt hash. The timings stop at Linux frame publication.

A second Metal replay used matching software tree evidence to relocate ten self-context portal references. The native Metal tree showed zero missing portal sources after relocation. The last frame visibly recovered the Save, Disagree, and Agree labels in the Glass buttons. The application icon at the top of the captured dialog was still absent. The experimental probe accepts `--portal-evidence` from a matching exact replay made with `--dump-native-tree`.

The live follower verified the fresh Xcode producer epoch on all four published frames. WindowServer delivered 120 wheel events, five Page Down key presses and releases, and a click in the text region. The app's captured transaction count stayed at 13. The tested input produced no changing frames for live cadence measurement.

On the provisioned WSL environment, the following commands capture a longer changing backdrop fixture and replay it. The scout directory contains the existing cross-compiled XNULinux guest plugin, syscall symbol map, and host bridge.

```bash
scout=/root/macrun-prof/metal-scout.aLdEY5
mesa=/root/macrun-prof/dozen-86x44cze
export PYTHONPATH=/root/macrun-tools/arm64-deps
export LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast
export MACRUN_FAST_MEMORY=1 MACRUN_CACHE_MAP_WHOLE=1
export VK_DRIVER_FILES="$mesa/dzn.json"
export LD_LIBRARY_PATH="$mesa/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib"
run=$(mktemp -d)
python3 tests/probe-native-liquid-glass.py --out "$run/source" --frames 122
python3 scripts/probe-quartzcore-metal.py --scout "$scout" \
  --bridge-library "$scout/bridge-target/release/libxnu_m2v.so" \
  --source "$run/source/source-commits" --out "$run/metal" \
  --width 320 --height 228 --max-commits 123
python3 scripts/check-native-frame-cadence.py "$run/metal" --min-intervals 100
```

## Reproducing the native replay

### Actual Xcode scrolling follow-up

Actual Xcode 27.2 now produces changing scroll frames using its own AppKit
preferences `-NSScrollViewUseLegacyScrolling YES -NSScrollAnimationEnabled NO`
(pass these through `MACRUN_GUEST_ARGS`). Liquid Glass remains enabled. This
is an immediate-scrolling compatibility workaround; animated scrolling still
needs a working display-link timing path.

The live source `/root/macrun-prof/macrun-xcode-scroll-trace-9v8gpru8`
produced 283 commits. Its Iris Xe Metal follower
`/root/macrun-prof/xcode-metal-immediate-live` published 45 distinct pixel
hashes and suppressed 13 unchanged readbacks. The scrolling BGRA output passed
the Windows viewer's GDI pixel check at 480 by 632. Changed-frame publication
intervals after the first three frames had a median of 219.29 ms. This does
not satisfy the 60 FPS target.

The opt-in native PACGA helper in `wsl/arm64_pac_fast.c` preserves the Python
BLAKE2b hash. Build instructions are in the source. Set `MACRUN_PAC_LIBRARY`
to the compiled library and run `tests/arm64-pac-fast-check.py`. Ten thousand
random register cases matched, including SP and the zero register. The measured
100,000-call comparison was 3.55 to 3.77 times faster. The existing real native
runtime PACGA regression also passed with this helper.

The isolated Unicorn patch `scripts/patches/unicorn-ram-host-mru.patch` updates
the existing RAM block cache after a successful host-pointer lookup. Sixteen
fast-memory tests passed, including unmap/remap, protections and rewritten
code. Replaying the actual changing Xcode capture without sampling reduced
median render-to-marker time after the first four published frames from
168.79 ms to 133.73 ms in one control/treatment pair. Source commit IDs matched;
three early frames differed while native animations were active, and the
remaining 42 frames matched exactly. This is replay evidence, not sustained
live Xcode or Windows scan-out evidence. The original emulator library remains
available unchanged at `/root/macrun-tools/unicorn-fast/libunicorn.so.2`.

The native helper now optionally owns PACGA interrupt dispatch with
`MACRUN_NATIVE_PAC_INTERRUPT=1`; other faults and syscalls retain Unicorn's
Python exception guard. Ten thousand random register cases also passed when
executed as actual guest instructions. Its reusable OpenSSL contexts are local
to each host thread and reinitialized with the guest's key for each operation.

`MACRUN_NATIVE_CLOCK=1` is a separate experimental option. It reads Linux's real
monotonic clock in the native interrupt callback and forces the normal clock
trap path at least once per millisecond of clock reads for host polling and
scheduling. `tests/arm64-native-clock-check.py` checked 200,000 guest reads,
including both clock trap numbers: 199,987 were handled natively, 13 reached
the normal callback, and return values stayed within real monotonic bounds.
The real dispatch timer regression passed. `MACRUN_CLOCK_FAST=1` separately
enables bounded clock polling when native clock dispatch is off.

An actual Xcode run with diagnostic AppKit tracing off received 600 wheel
events at 60 Hz and captured 538 commits at
`/root/macrun-prof/macrun-xcode-scroll-trace-k_6iw24i`. Replay with the native
clock option disabled in the follower completed with 88 distinct published
frame hashes and a median render-to-marker time of 142.24 ms after the first
four publications. All render-start timings were present in this replay.
An earlier live follower encountered an absent render-start timestamp;
diagnostic timing fields now retain `null` when absent instead of stopping
frame delivery. Missing timings are not evidence that a frame met its budget.

Bridge instrumentation separates encoder argument conversion, native creation,
and handle allocation. A changed-frame sample spent 46.18 ms in 25 native
encoder creations and 0.52 ms converting arguments. An experimental managed
buffer mirror matched all 45 reference hashes but slowed rendering to about
258 ms; it was removed. An idle-host synchronous-lowering replay measured
142.53 ms median, versus the earlier worker result of 133.73 ms. These results
still do not demonstrate sustained 60 FPS in actual live Xcode on Windows.

Use the project's existing Ubuntu and Apple cache, and a new output directory.

```bash
export PYTHONPATH=/root/macrun-tools/arm64-deps
export LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast
export MACRUN_FAST_MEMORY=1 MACRUN_CACHE_MAP_WHOLE=1
export PYTHONDONTWRITEBYTECODE=1
out=$(mktemp -d)
python3 tests/probe-native-liquid-glass.py --out "$out/source"
python3 wsl/arm64_ca_companion.py --source "$out/source/source-commits" \
  --out "$out/exact" --width 320 --height 228 --context 1 \
  --max-commits 3 --wall-seconds 90 --dump-native-tree --frames-per-commit 1
python3 wsl/arm64_ca_companion.py --source "$out/source/source-commits" \
  --out "$out/relocated" --width 320 --height 228 --context 1 \
  --max-commits 3 --wall-seconds 90 --dump-native-tree --frames-per-commit 1 \
  --relocate-portals --portal-evidence "$out/exact"
```

The second replay binds the native tree's portal IDs to the original captured bytes and patches only matching self-context fields in the companion's copy. The measured run matched three fields. The native tree reported one remaining missing-source annotation after relocation, down from three, and the frame hashes stayed identical.

The throughput check is independent of the Glass fixture:

```bash
out=$(mktemp -d)
MACRUN_CA_BENCH_FRAMES=620 MACRUN_CA_BENCH_WIDTH=320 MACRUN_CA_BENCH_HEIGHT=228 \
  MACRUN_COMPANION_TEST_OUT="$out" python3 tests/arm64-ca-companion-test.py
python3 scripts/check-native-frame-cadence.py "$out/companion"
```

## Actual scrolling and Windows composition, November 27

The server advertised a single display mode numbered 1. The actual
`SLSGetCurrentDisplayMode` returns that number, and
`SLSGetDisplayModeDescriptionOfLength` uses it as a zero-based array index.
That lookup returned 1000. SkyLight's original `SLSGetCALocalDisplay` update
then failed before filling the refresh intervals, leaving QuartzCore's scroll
display-link timer at zero. The mode number is now 0; IODisplayModeID stays 1.
The native regression executes both SkyLight lookups and the real
`CALocalDisplay` refresh-rate getter and observes 0.016666666666666666 seconds.

Actual Xcode with default animated scrolling, without the legacy/immediate
scrolling preferences, subsequently recorded a 0.016666667-second timer,
26 `_advanceTimeWithDisplayLink:` callbacks and 20 clip-view position updates.
The diagnostic source is `/root/macrun-prof/macrun-xcode-scroll-trace-xkxmbr65`.

A longer source run with tracing disabled received 1,801 wheel events and
captured 1,590 commits. Its companion selected 322 context-1 commits and
published 115 changing frames, suppressing 206 identical readbacks. All 115
reached the actual Windows viewer. Independently computed Windows pixel hashes
match every corresponding native receipt and verified live source epoch.
Windows localhost forwarding timed out here, so the viewer's explicit
`--stream-via-wsl` option carried the authenticated stream through binary pipes.
A separate 480 x 632 offscreen GDI check verified those relay bytes exactly.

With `--presentation-log`, the viewer records each changing pixel draw after
`GdiFlush` and `DwmFlush`. These are composition-barrier observations, not
physical scanout timestamps. The longer run's median Windows interval was
208.1938 ms, with zero of 114 intervals at or below 16.67 ms. Median native
render-to-marker time was 137.505093 ms. This is not sustained 60 FPS.
The source is `/root/macrun-prof/macrun-xcode-scroll-trace-9n4hx04e`, and the
companion is `/root/macrun-prof/xcode-mode-index-long-live`.

The optional fixed-input PAC helper preserves the existing keyed BLAKE2b
contract while caching the key-dependent compression block. It passed 10,000
randomized register/instruction cases and 1,024 alternating-key cases against
Python. Four interleaved 88-frame Xcode replays preserved every reference hash.
Their timing varied substantially: OpenSSL publish medians 138.97/201.78 ms,
fixed-input 134.72/185.16 ms. These results do not establish a stable overall
speedup or an end-to-end frame-rate claim. The optional register path now also
covers SIMD registers; overlapping aliases and saved contexts match the public
Unicorn binding. Both options retain their existing default-off behavior.

## Optional renderer acceleration

These options are experiments and do not establish sustained live 60 FPS.
Keep the original emulator and host bridge libraries alongside each new build.

`MACRUN_NATIVE_THREAD_CONTEXT=1` saves scheduler CPU state through reusable
Unicorn contexts. It does not save or restore guest memory. Detached register
access remains available for kernel return values and restartable PC changes.

`MACRUN_METAL_SAMPLE_CACHE=1` caches eligible shader-read-only linear buffer
textures as GPU images. Each entry owns a retained native buffer clone and
compares its current CPU bytes before reusing an upload. Render attachments,
explicit texture writes and buffer bindings invalidate the corresponding
entries. This requires `scripts/patches/xnulinux-metal-buffer-clone.patch` in
the isolated C ABI bridge. The cache bounds retained snapshots to 64 MiB.

`MACRUN_METAL_NATIVE_SETTERS=/absolute/path/helper.so` dispatches supported
encoder calls inside the native SVC callback. Build its helper with:

```bash
cc -O3 -Wall -Wextra -Werror -shared -fPIC wsl/arm64_metal_interrupt.c -o /tmp/metal-dispatch.so
```

It requires native interrupt ABI 3. The current Metal dispatch ABI is 4;
ABI 3 checkpoints remain loadable. ABI 4 batches scalar, SIMD and result
register access without changing the guest call ABI. Resource kinds,
retained handles, mirror copies, scalar arguments, SIMD arguments and indexed
draw stack arguments follow the guarded Python path's ABI. Unsupported calls
return to that path. `MACRUN_METAL_NATIVE_OPERATIONS` optionally selects an
explicit comma-separated subset of full `_xm2v_...` symbol names; an empty
value selects none and unknown names are rejected. Some combined-path replays
have six early frames with small pixel differences; other repetitions match
all 88 reference hashes. This remains unresolved and the option remains off
by default. Isolated buffer-only, draw-only, setter-only and no-buffer groups
each matched all 88 reference frames in the recorded operation matrix.

`MACRUN_NATIVE_MEMMOVE=/absolute/path/helper.so` enables a RAM-only platform
memmove ABI intrinsic in native-runtime processes, including the source
application. Build with:

```bash
cc -O3 -Wall -Wextra -Werror -shared -fPIC wsl/arm64_native_memmove.c -o /tmp/native-memmove.so
```

Installation checks the platform entry's instructions. The current ABI 2
helper leaves copies below 1 KiB in guest code. Larger copies use a temporary
buffer after checking every source and destination mapping, including overlap,
read/write protection, arithmetic overflow and a 32 MiB bound. Executable
destinations and unsupported mappings fall back to original guest code.
Existing MMIO mappings reject installation and new MMIO mappings are refused
while the intrinsic is installed. ABI 1 checkpoints remain loadable; they do
not have the size threshold. Run results report calls, bytes and fallbacks in
`nativeMemmove`; renderer runs additionally write `native-memmove-counts.json`.

The 88-frame ABI 1 replay matched every reference hash and recorded 54,646
native copies, 423,631,143 copied bytes and 3,777 fallbacks. This is saved-source
replay evidence, with scheduling timestamps rebased, rather than live FPS.

## Direct Windows-to-WSL frame connection

The publisher still binds loopback by default. If Windows localhost forwarding
is unavailable, `MACRUN_FRAME_BIND=<WSL-private-IPv4-address>` binds the
authenticated publisher to that specific WSL address. `hostname -I` supplies
the current address. The descriptor records it and the Windows viewer reads it
automatically; omit `--stream-via-wsl` to use direct TCP. Old descriptors without
a host retain loopback behavior. The binary relay remains available and also
honors the descriptor's address. Wildcard, public, multicast and non-IP hosts
are rejected; the existing random 32-byte authentication token is unchanged.

A labelled 30-transfer test verified every byte of 1,213,440-byte payloads and
measured a 7.1469 ms median round trip. A separate saved native QuartzCore frame
passed the 480 x 632 Windows GDI pixel check over the authenticated direct
connection. These checks validate transport and pixel delivery, not live Xcode
FPS or physical scanout.

## CPU exit and timer experiments

`scripts/patches/unicorn-cold-exit-spills.patch` applies after the earlier
exit-helper patches. Build an isolated emulator with
`-DMACRUN_COLD_EXIT_BUILD`, then enable `MACRUN_COLD_EXIT_TEST=1` explicitly.
On x86-64 for an ARM64 guest without indirect globals or delay slots, it tests
the original exit-request word while preserving the scratch register. Only
the taken exit branch assigns C call arguments and spills guest globals.
That branch calls a helper which unconditionally performs the original
precise exit; it cannot return into code compiled with different register
allocations. All other configurations retain the existing helper path.

The 200-case checkpoint comparison covers synchronous read, write and code
stops and PC redirection, comparing all scalar/vector registers, flags, stack,
PC, observed callbacks and memory hashes. All states matched. A temporary
uprobe counted 200 entries to the new cold-exit helper during this comparison,
then was removed. The 16 fast-memory tests and 513-map collision/remap check
also passed. One 88-frame replay matched every reference hash; its 76.76 ms
median render time does not demonstrate a performance improvement or 60 FPS.

`MACRUN_DEADLINE_PREEMPT=1` checks timed waits at kernel boundaries at most
once per millisecond and promptly schedules a newly runnable timed waiter.
It retains the normal FIFO queue for untimed wakeups and leaves the historical
slice unchanged. The fast-clock path must return to the scheduler when the
deadline check is due. IPC timer expiration propagates awakened threads as
well as expiring Mach timers. The real-pthread regression verifies a 50 ms
condition wait completes between 50 and 150 ms while another thread reads
the clock in a busy loop. Results expose `deadlinePreemptions` and
`deadlinePreemptionEnabled`. This remains an explicit experiment.

Optional `MACRUN_RENDER_CPU_TIMES=1` adds main-thread CPU time to renderer
receipts and encoder-creation diagnostics. An isolated bridge with
`xm2v_command_buffer_times` (`scripts/patches/xnulinux-command-buffer-times.patch`,
applied to the cloned external C ABI bridge) enables `MACRUN_METAL_GPU_TIMES=1`; completed command
buffers then report original runtime GPU/kernel times before release.
The measured driver lacks host-clock calibration, so GPU durations are usable
but their absolute host-clock placements are approximate. These values are
neither frame-delivery intervals nor scanout observations.

## Combined CPU and delivery experiment

The separate `build-render-batch` Unicorn build adds explicit opt-ins:

- `MACRUN_TCG_PACGA=1` configures each engine with the existing per-run keyed
  BLAKE2b contract. PACGA executes as a translated helper, preserving all other
  guest registers, rather than taking an undefined-instruction interrupt.
- `MACRUN_TCG_MEMMOVE=1`, with RAM-only fast memory, recognizes the verified
  platform memmove entry. Contiguous readable RAM and writable non-executable
  destinations use host memmove and return inside translated execution. Copies
  spanning mappings, unsupported mappings, snapshot/COW mode, overflow and copies
  over 32 MiB retain guest execution. `MACRUN_NATIVE_MEMMOVE_MIN_BYTES` selects the
  explicit threshold; the existing default remains 1024. Code rewrites require
  Unicorn's normal translation-cache invalidation and are checked at translation.
- `MACRUN_ENV_EXIT_TEST=1`, with the earlier cold-exit build and option enabled,
  compares the same exit-request word relative to the fixed environment register.
  The continuing path needs no scratch-register save, absolute-pointer load or
  stack traffic. The exceptional path retains the original precise exit.

The independent native memory helper accepts ABI 3 as well as the ABI 1/2
checkpoints. ABI 3 can validate current mapped spans without allocating a complete
region list. That helper's small-copy experiment was slower and is not the chosen
path. The bounded instruction-hook cache is also optional and remains off.

The commit feed retains at most 64 MiB and 4096 verified attachment blobs, checking
file identity and timestamps before reuse. Changed files are verified again.
Status-file updates are coalesced to 100 ms, with immediate terminal status;
individual frame receipts and source ordering are preserved. Linux frame sends
use scatter/gather with partial-send handling. The Windows viewer can draw from
its owned received bytearray without an additional frame-sized copy.

One sequential 404-commit saved-source comparison, with portal relocation enabled
in both runs, produced 106 distinct frames each. Median render time after four
published frames was 175.60 ms for the checkpoint and 84.35 ms for the combined
experiment. The last 40 medians were 105.02 and 83.38 ms. Of 106 source-frame
hashes, 105 matched exactly. The first frame differed in 47 pixels, by at most one
channel value, in the Agree-label region. This difference remains disclosed;
its cause is not proven. The run is not live 60 FPS evidence.

The combined build passed 200 full-state exit comparisons, 240 randomized
overlapping copies plus guarded cases, 4096 actual guest PACGA cases across two
engines and changing keys, the feed/stream checks, and all 41 thread tests.
The buffered viewer passed exact RGB comparisons at native and doubled size,
horizontal/vertical letterboxing, repeated resizes and no GDI resource growth.

## Further CPU research, November 27

`MACRUN_TCG_DYLD=1` and `unicorn-tcg-dyld.patch` add a bounded, per-engine table
for pure loader metadata calls. The installer reads the actual main executable's
platform, minimum OS and SDK metadata, requires the header mapping to be read-only,
and leaves dynamic image, selector, callback and TLS APIs on their existing path.
The first instruction is checked during translation; rewritten code follows guest
execution after Unicorn's required invalidation. Queries return within translated
execution without a Python hook or PC-writing register API call. The option is off
by default. 4343 translated-call checks covered version sets, random arguments,
full scalar state, default-off behavior, rewriting and installation guards.

A 404-commit labelled replay retained 106 frames and matched 105 prior hashes,
with the first-frame rounding difference still present. Median rendering was
96.510 ms, versus the earlier batch's 84.344 ms: no speedup is established.
The subsequent live source handled over 277,000 metadata calls in translation.
Its renderer produced 145 distinct frames, but the viewer launch inherited a
hidden-window state and composed only the last 11 after explicitly being shown.
Those 11 hashes and epochs match, including resumed scrolling; their 358.047 ms
median interval is partial evidence and cannot support a full-run comparison.
The native render median was 100.893 ms. Genuine sustained 60 FPS remains unmet.

`MACRUN_TLB_DIRTY_INDEX=1` and `unicorn-indexed-dirty.patch` target a separate
CPU profile finding: code translation repeatedly scanned every main TLB slot to
mark a small virtual range dirty. The opt-in checks only the possible indexed
slots for a bounded aligned range, retains the original tag tests, and still
scans every associative victim entry. Other ranges keep the full scan. Four
4099-plus-state runs (4109 observations each), with ordinary and fast memory,
matched exactly across indexed mode on/off, including guest instruction rewrites,
collisions, page crossings and unmap/remap. The 200 full-state exit checks also
matched. This establishes correctness coverage, not an Xcode speedup.

## Native Windows graphics experiment

The experimental `metal2vulkan-native-windows.patch` was built in an isolated
runtime snapshot, preserving the original Linux runtime and its existing dirty
changes. Platform-neutral dirty-page and rotation code remains available on
non-Unix hosts; Unix descriptor imports/exports retain an explicit unavailable
boundary. Ordinary owned Vulkan textures were cleared and read back directly
through the Intel Iris Xe Windows Vulkan driver in three colors, with exact pixels.

`--record-metal-calls` in the QuartzCore Metal probe records relocatable C ABI
inputs and exact shader/data payloads. These recordings contain private guest
assets and must stay out of Git. The recorder retains at most 512 MiB of unique
payloads and 100000 records. Buffer updates are recorded in changed 64-KiB chunks;
resource identities survive host pointer reuse. Replay checks payload hashes and
bounds, retains at most 64 MiB of small payloads, maps large immutable inputs
without a frame-sized copy, and releases owned resources on interruption.
`scripts/replay-metal-calls.py` selects the native graphics library explicitly.

A 40-source-commit recording contained 13746 actual Metal API calls and 39 GPU
readbacks, including unchanged readbacks. Replaying it through the existing Dozen
backend reproduced all 39 hashes exactly. The native Windows replay executed the
same calls and produced the Xcode agreement UI with glass and Save/Disagree/Agree
labels; every channel differed from Dozen by at most 2. No software path was added
to emulate Metal's arithmetic bits. The original source's blank application icon
remains blank.

In one sequential warm-cache comparison, measured native C ABI call time summed
to 5787.361 ms through Dozen and 492.416 ms through native Windows Vulkan, a ratio
of 11.753. This compares only that graphics portion. It excludes ARM64 guest
execution and live delivery, and is not an overall FPS claim. Cold native Windows
pipeline creation also took substantially longer before its shader cache warmed.

`--metal-remote-descriptor` (or `MACRUN_METAL_REMOTE_DESCRIPTOR`) connects the
emulated QuartzCore renderer to the native Windows DLL over authenticated local
TCP. Resource constructors and queries return actual native results. State changes,
draws and void releases remain ordered in bounded batches; a native refusal ends
the session at the next barrier before a readback can be published. Resource ids
are owned, pointer-bearing descriptors are relocated, and CPU buffer aliases share
one bounded mirror, including aliases cloned before the first mapping. Exact
4-KiB changed pages are uploaded by `arm64_metal_dirty.c`; no GPU completion is
invented. CPU mirrors are bounded at 256 MiB and individual buffers at 64 MiB.

Two saved-guest runs produced 20 frames through this transport, all hashes matching
each other and the final frame matching the independent Windows graphics replay.
The second run's median render-to-marker was 104.372 ms, with 1308 round trips.
This is still saved-source evidence, with 40 retimed commits, not live FPS.

Optional `MACRUN_METAL_REMOTE_COMMANDS` points to the compiled
`arm64_metal_remote_queue.cpp`. Sixteen fixed drawing-state operations can then stay
inside the native Unicorn interrupt service. The single-session queue holds at
most 8192 commands, preserves scalar and floating-point ABI values, and declines
before mutation when full so the guarded path can drain it. It does not construct
resources, upload textures, touch guest mappings, or report GPU completion. The
C++ ABI 2 queue also handles buffer bindings and indexed draws: it captures exact
changed 4-KiB pages into a separate 16-MiB bounded payload at each binding. Shared
buffer aliases use the same shadow, and later CPU writes cannot change an earlier
queued snapshot. It reserves every upload plus the operation before modifying the
queue or shadow; capacity refusal returns to the guarded path. Texture
bindings backed by linear CPU buffers also retain that path; only ordinary
owned textures use native queued binding. ABI/order and
overflow checks covered 8193 commands; socket checks cover aliases, release budgets,
invalid packet bounds, and native refusal before queries/readback.

An initial saved-sequence queue run handled 2508 native operations. Its median
render-to-marker was 92.049 ms; 19/20 hashes matched, with the remaining frame
(source commit 105) differing at one pixel by one channel level. This is a
preliminary comparison, with the cause of that difference unproven, and does not
establish a sustained live speedup. `native-windows-transport-comparison.json` in
the current task outputs records the bounds and measurements.

Optional `MACRUN_METAL_REMOTE_DEFER_ENCODERS=1` lets encoder constructors return
pending command-stream identities. Actual native creation executes in order and
must succeed at the next reply barrier before any frame can be published. This
changes refusal timing; synchronous constructors remain the default. Combined with
ordered void releases, the saved sequence used 583 round trips rather than 1308,
with a 70.376 ms median and all 20 hashes matching. A subsequent run with queued
ordinary texture bindings and translated dyld metadata used 3285 native queue
operations, also matching all hashes, at 72.453 ms. This does not establish an
additional texture-binding speedup. Successful actual GPU completion can be reused
for repeated waits/status of the same owned command buffer; submission alone
never enters that cache, and deferred errors are still checked first.

A fresh live source delivered all 141 distinct frames through Windows Vulkan and
the buffered GDI viewer, with exact hashes and verified source epochs, zero retimed
commits, and 9 frames after resumed scrolling. Median native rendering was
130.107 ms; median Windows interval was 225.170 ms, including idle intervals. No
interval met 16.67 ms. A short CPU profile overlapped the run. A second combined
batch-mode live run is being measured separately. Complete source UI and sustained
60 FPS remain unmet. The experimental Windows runtime has 53 platform warnings
and incomplete development checks; its local development checkpoint is not a
claim that those gates passed.

The completed second live run produced and delivered all 123 distinct frames,
with matching hashes, verified source epochs and zero retimed commits. Median
native rendering was 85.269 ms. Median Windows interval was 330.499 ms, including
idle time; no interval met 16.67 ms. Ten frames followed resumed scrolling.
Saved-sequence development work overlapped source startup, so the two live runs
do not isolate an end-to-end speedup.

`MACRUN_METAL_REMOTE_DEFER_RESOURCES=1` additionally queues texture, pipeline,
command-buffer, depth/stencil and sampler construction. CPU buffers, function
queries, device opening and native completion remain checked reply barriers.
The client validates ownership of the parent kind; actual native construction
must succeed before later calls/readbacks execute. A saved 40-commit sequence
produced all 20 matching hashes with 329 round trips and a 59.115 ms render median.
This sequence is not a live source regardless of its timestamp-retiming count.
It overlapped the second live run and is preliminary performance evidence.
Seven real-socket checks passed, including pending resource chains, native
constructor refusal, completion caching and native queue ordering.

## Native C++ input and presentation

`windows/native_viewer.cpp` owns the Win32 window procedure, mouse capture,
click counting, wheel accumulation, keyboard translation, letterbox coordinates,
GDI backing surface and DwmFlush presentation. The title counts different pixel
hashes completed in the previous second; resize paints and repeated pixel content
do not inflate FPS, and idle displays 0 FPS. Windows BCrypt hashes the owned BGRA
buffer used for drawing. Receipts include that hash and native QPC timestamps;
they are not proof of physical scanout. `windows/native_viewer.py` still owns
authenticated network transport and source-epoch validation. This is not an
entirely native emulator or transport stack.

`scripts/build-native-viewer.ps1` builds the C++ DLL with an explicit MinGW compiler
and output path. The native window checks verified an exact client pixel, shared
letterbox coordinates, native mouse events naming the displayed sequence, no FPS
increase for duplicate content, idle 0 FPS, resizing, and no additional GDI handle
growth over repeated open/close. Two GDI handles were initialized once by Windows.

The first full C++ drawing-queue saved sequence used 7700 native operations and
329 round trips, reproduced all 20 reference hashes, and had a 41.129 ms median
native render. A subsequent gather-send run under concurrent source startup had
63.531 ms, also with matching hashes; no gather-send speedup is established.
Scatter/gather sends are bounded to 256 vectors per syscall and preserve partial
writes. Two native queue checks and eight real-socket/protocol checks passed.

The C++ live run produced and delivered all 176 different frames, with exact
hashes and verified source epochs, zero retimed commits, and 18 frames after idle
and resumed scrolling. Median native rendering was 54.311 ms; median Windows
interval was 149.256 ms. Only two isolated intervals met 16.67 ms; sustained 60 FPS
is not achieved. The viewer restarted once to replace unavailable root UNC access
with an authenticated input relay; the repeated reconnect frame was counted once.
Other development work overlapped source startup, so these runs are not an
isolated end-to-end performance comparison.

`wsl/arm64_input_stream.py` relays only authenticated input naming the one actual
live source token, epoch and window. C++ mouse movement/down/up at (200,250) in the
agreement text reached the real guest's event datagrams and was logged delivered,
with observed latencies of 65.545, 41.942 and 27.356 ms. Python still relays these
events into the kernel's existing mailbox. A subsequent idle-wait change selects
on the existing inotify descriptor instead of sleeping for 100 ms. It wakes on
real input notifications and preserves actual timer deadlines. Two idle-wait
checks and 19 existing input checks passed; fresh live latency verification is
running separately. Complete UI (including the missing app icon), sustained
16.67-ms rendering and complete native transport remain outstanding.

The next live run completed with 153 different frames, all delivered by the C++
window with exact hashes and verified source epochs, no retimed commits, and no
viewer reconnect. Eleven frames followed resumed scrolling. Native rendering had
a 52.725 ms median and Windows presentation intervals a 236.112 ms median; there
was one isolated interval at most 16.67 ms, with no sustained sequence. Different
source transactions mean these separate runs are not a controlled speedup claim.
With the interruptible idle wait, the recorded C++ mouse move/press/release reached
the guest in 19.166/1.646/4.891 ms. These are three observed input events, not a
general latency bound. The native window DLL was built without compiler warnings
using the new build script, and its current ABI-1 checks passed.

## Source-side mapping cost

A six-second cProfile sample enabled only after real scrolling began in a fresh
Xcode source. It excluded app startup. Of 6.022 profiled seconds, 452 pointer maps
used 0.878 seconds and 452 unmaps 0.818 seconds in the native API calls. Native
instruction execution used 1.775 seconds. Other sizeable findings included the
IPC expiry scan (0.336 seconds) and kqueue Mach-port notification scan (0.130
seconds). These are diagnostic timings with profiling overhead, not FPS.

`scripts/patches/unicorn-incremental-map.patch` adds opt-in
`MACRUN_INCREMENTAL_MAP=1` for ARM64 engines. It updates a uniquely owned,
page-aligned plain-RAM leaf in the existing address-space view rather than
rebuilding every range and radix entry. Its mutable radix retains all levels;
partial overwrite of a wide leaf preserves every sibling. Removed section
pointers become safe unassigned tombstones before their regions are freed.
The existing complete rebuild reclaims section indices before their bounded
IOTLB range fills. Listener notifications and complete TLB flushes remain.
Overlaps, hierarchies, MMIO, shared/snapshot views and nested emulation retain
the original topology path. The feature is off by default.

Four memory-observation runs matched with the feature on/off: 8027 observations
each in ordinary memory mode (including real MMIO), and 8025 each in fast memory
mode. They cover random unmap/remap, permissions, splitting a wide radix leaf,
host-pointer storage, section-index exhaustion, mapping inside an emulation
callback and memory snapshots. Enabled runs performed 11511 delta updates.
Another 4109 self-modifying-code observations matched in each memory mode.

A sequential focused VM workload with 1500 regions and 2100 system calls took
0.825 seconds with deltas off and 0.571 seconds on. This is an isolated workload,
not an Xcode FPS comparison. A saved real-Xcode sequence performed 734 deltas
and reproduced all 20 frame hashes; its 54.332-ms render median did not show a
renderer speedup against earlier runs. A fresh source-side profile and native
Windows delivery run are measuring the intended source-side improvement.

## Coordinated source and display work

The memory patch also indexes RAM blocks by size while preserving their original
largest-first ordering and stable ties. IPC expiry visits only ports with actual
receive waiters; Mach-port notification visits matching knotes. Three indexed
IPC checks and the 33 actual Apple IPC checks passed. A later six-second source
sample reduced mean native unmap cost from 1.81 to 0.220 ms, and map cost from
1.94 to 1.279 ms. The samples execute different transactions and do not establish
an overall FPS gain.

The native C++ viewer ABI 3 observes the actual monitor with DXGI WaitForVBlank
and sends authenticated, bounded UDP observations directly to the source. The
guest's experimental fixed-rate shared timing page rejects stale/future samples.
The measured monitor period is not rendering FPS or physical scanout proof.
Interactive harness runs use a 2-ms guest scheduling slice, rather than the
core's default 500-ms slice. Five actual dispatch checks passed. The workloop
fixture explicitly yields after its semaphore wakes main so the servicer can
park before process exit; the park assertion remains intact.

Fresh live run `xcode-native-clock-live-9` applied 590 source transactions and
delivered all 194 distinct frames to Windows with exact hashes and source epochs.
It accepted 1320 native display-clock observations. Native rendering median was
60.774 ms and Windows frame interval median 133.332 ms. Eight intervals met
16.67 ms, with at most two consecutively. Thirty-three frames followed resumed
scrolling. Sustained 60 FPS remains unachieved; the app icon is still absent.
The workload is the Xcode agreement window, not the complete IDE.

## Disabled drawing-coalescing experiment

`MACRUN_CA_COALESCE_COMMITS=4` experimentally applies every queued transaction
in order before drawing, bounded to four transactions and 16.67 ms of application.
The feed validates complete successor bytes without consuming them; incomplete
data, epoch boundaries and commit limits force drawing. Frame metadata names the
combined source commits. Eighteen feed checks passed. A 40-transaction saved
sequence acknowledged all 40 in order and reduced actual render calls from 39
to 12, but filtered edge pixels differed. Forcing full native damage did not
restore reference equivalence. This path remains disabled by default and has
not been enabled for live Xcode. It is not accepted performance evidence.

## Native code-lookup review

A 656-sample CPU profile of the saved sequence attributed 8.08% to
`qemu_ram_block_from_host`; instruction-level samples concentrate on the RAM
linked-list walk. It includes some teardown, and is not FPS evidence. The
opt-in `MACRUN_RAM_HOST_CACHE=1` patch adds a bounded 1024-set, four-way cache.
Entries validate their host range. Removing a block or adding an overlapping
host alias invalidates affected entries; unrelated temporary mappings retain
hot code entries. The original direct cache remains, and default behavior is
unchanged. The previous native library is preserved separately.

The new executable-page check uncovered an existing permission bug even with
the feature disabled: translated code could still run after execute permission
was removed. A separate patch invalidates translated blocks and the instruction
TLB on execute-right changes. Both cache variants now match across 4398
observations with 1024 colliding executable regions, eviction, host-storage reuse,
overlapping aliases and execute-right changes. The four existing memory-mode
runs still match (8027 ordinary and 8025 fast-memory observations each), and
4109 indexed self-modifying-code observations match. Current saved-frame and
live performance validation remains outstanding; no speedup is established.

## November 28 native presentation and scheduling evidence

The native Windows server now owns the C++ window beside the Rust Vulkan
bridge. Actual GPU readbacks are row-flipped and presented on Windows;
authenticated frame proofs return to WSL, with first/every-60th pixel samples
checked independently. This removes the Windows-to-WSL-to-Windows presentation
pixel round trip, but still uses GPU-to-CPU readback and GDI composition.

Live run `xcode-native-direct-window-live-15` delivered 197 changed-frame
receipts, all matching the renderer hashes and source epoch, with the source
alive. There were 108 globally unique hashes (returning to earlier pixels is
allowed; duplicate consecutive pixels do not increase the changed-frame count).
619 GPU readbacks required 11 validation samples, 13,347,840 bytes rather than
751,119,360 bytes of full readbacks; the measured reduction was 98.22 percent.
The exact byte total is recorded in the companion evidence JSON. Native render
median was 55.828 ms; Windows presentation interval median was 133.609 ms, with
zero intervals at or below 16.67 ms. No sustained 60 FPS is established.
The actual native mouse move/down/up reached the guest after 65.532, 64.233,
and 45.290 ms. The Xcode application icon remains absent, and this is the
agreement window rather than the complete IDE.

`MACRUN_NATIVE_QUANTUM=<library>` adds a default-off C++ synchronous scheduling
checkpoint. A separate Unicorn patch emits a counter at ARM64 block entry,
calling the native clock check every 64 blocks before any guest instruction.
On expiry the existing runner returns safely, polls actual input/display/capture
events without changing guest registers, and invokes the real scheduler.
Asynchronous watchdog stops remain final even if a checkpoint also fired.
The first instruction-start placement avoids attempting exception restoration
before TCG has instruction metadata. The original binary and source are saved
in `/root/macrun-prof/native-quantum-baseline-1`.

601 deliberately frequent yields preserved all integer, vector and flag
registers and memory exactly, including destructive context save/restore
between yields. A separate real Apple pthread fixture now demonstrates a
compute-only worker yielding to its parent without calling a guest syscall.
That fixture and the existing real workloop, dispatch-after and cancelled-timer
fixtures pass with the native checkpoint and 4-KB CPU pages. Tight-loop native
checkpoint overhead is measurable; live throughput improvement is unproven.

The first live checkpoint run, `xcode-native-quantum-direct-live-16`, produced
3379 source transactions but stopped the renderer at transaction 1 on an
unsupported gradient object. It is invalid FPS evidence. The source's terminal
SIGTERM was the harness measurement limit, not a guest crash. Original
QuartzCore decoder instructions establish type20's stop data, float/double
coordinates, optional color function, and color space. Supporting that layout
lets all ten portal fields in the captured transaction decode. Ten relocation
checks pass, including all optional gradient wire fields, precision modes,
sanity checks and truncation rejection. A saved 40-transaction native replay
completed with 22 changed frames. Live run17 then delivered all 177 changed
frames to Windows with exact hashes and live source epochs, including 31 after
resumed scrolling. Median native rendering was 58.573 ms and Windows intervals
149.733 ms. Native mouse move/down/up delivery was 7.859/6.066/2.271 ms.
The source recorded 11075 synchronous native yields. Input tracing and six
seconds of CPU profiling make this a diagnostic run; a native compilation
overlapped its later idle period. The icon remains absent and 60 FPS is unmet.

## Native binary drawing dispatcher

An active renderer profile collected 1495 CPU samples over six seconds. The
newer `build-incremental-map` configuration had omitted the earlier 16-bit jump
cache and `MACRUN_COLD_EXIT_BUILD` settings. Isolated `build-coordinated-tuned`
combines those settings and host compiler tuning with the newer patches.
4398 executable-cache observations and full scheduling-state checks still
match. An initial timing-sensitive gradient capture differed at a few button
edge pixels by at most two channel levels; it is not exact comparison evidence.

The opt-in `MACRUN_METAL_BINARY_QUEUE=1` path sends the bounded native queue as
80-byte drawing commands and its original upload snapshots, avoiding per-command
Python dictionary/JSON conversion. The Windows server requires a native
dispatcher DLL explicitly. C++ validates the entire batch's sizes, owned handle
kinds, and upload ranges before mutation, then calls the actual Rust graphics
bridge in order. Any native refusal stops the session before a frame completion
can be claimed. No application drawing or shader logic was replaced.

The compiled Windows dispatcher fixture checks all 16 function signatures,
floating-point and signed arguments, upload ordering, retired handles, malformed
batch rejection before any changes, and refusal barriers. The existing RPC
checks pass (the Linux-only native queue check skips on Windows). The stable
40-transaction canonical capture produced 24 identical frame hashes with the
combined binary-dispatch/tuned build. Its native render median was 42.773 ms,
compared with 51.057 ms in the earlier clear-target reference. The older and
newer replay runs have different clock epochs and replay timing adjustments;
these timings are not controlled live-FPS speedup evidence. Live validation
of the combined path remains required.

The combined path's fresh live run18 completed: all 193 changed frames matched
Windows C++ receipts with verified live source epochs, 31 after resumed scrolling.
Median native rendering was 48.923 ms; median Windows interval was 124.993 ms;
none met 16.67 ms. Native mouse delivery was 8.699/3.012/5.340 ms. This confirms
the combined implementation works, not sustained 60 FPS or an isolated speedup.

A default-off damaged-region clear experiment is rejected and removed from
the active code. Its faster replay lost pixels. Original native damage bounds
covered the full canvas in all 39 calls, and bypassing the explicit full-update
path did not preserve the compositor's rendered contents. The private patch
and comparison evidence are retained; they are not performance evidence.

The original `lsd` daemon can now be included in diagnostic runs to investigate
the absent icon. Its first pause was syscall284, `access_extended`, while opening
its store. The new bounded bulk access handler preserves the existing guest
filesystem view and returns per-file errors. Its descriptor rules and limits
come from [XNU's public syscall implementation](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/vfs/vfs_syscalls.c)
and [the interface header](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/unistd.h).
The original Apple `accessx_np` wrapper fixture and two malformed-table/view
checks pass. The paused daemon resumed through the existing retry-safe live
workflow; fresh-source verification and actual icon recovery remain unproven.

An additional default-off `MACRUN_CA_EVENT_WAIT=1` path replaces the render
driver's up-to-200-ms publication polling delay with inotify. Notifications only
wake the driver; the normal complete-transaction checks still decide readiness.
The host wait respects actual guest timer deadlines and yields to runnable guest
threads. Its publication-race, incomplete-file and descriptor-lifetime checks
pass. Live run20 delivered 148 changed frames with matching live Windows receipts,
including 28 after resumed scrolling. Median native rendering was 48.167 ms and
Windows delivery interval 233.544 ms. Different source transactions prevent an
isolated timing comparison; none met 16.67 ms.

Live phase review21 delivered 188 changed frames with exact Windows hashes and
verified source epochs, including 32 after resumed scrolling. Median native
rendering was 48.427 ms and Windows delivery interval 133.888 ms; none met
16.67 ms. Across all 579 raw draws (including unchanged pixels), the render-entry
to frame marker measured 29.425 ms wall / 19.214 ms Linux thread CPU median.
The Windows operation totals show that GPU work is only one part of the cost.
Child terminal reports now show the original LaunchServices and icon helpers
waiting normally after the earlier access_extended fix; the icon remains absent.

The old damage-bounds conclusion above needs a correction: original
CARenderUpdateGetBounds returns the input viewport, not the repaint region.
Original CARenderUpdateCopyRegion converts its CA::Shape into an owned CGS region;
CGSGetRegionBounds and CGSReleaseRegion query and release that original region.
The default-off MACRUN_CA_NATIVE_DAMAGE path uses these original functions.
An empty geometric region does not prove unchanged animation pixels, so the
driver retains the full draw in that case. A separate default-off partial clear
experiment unions the entire bounding rectangle into the original update before
clearing it, avoiding lost pixels in holes. Metal upload coordinates use the
native texture's y coordinate directly; applying an extra row inversion caused
large pixel loss and was rejected. The corrected partial experiment still has
1–2 channel-level differences and is not enabled in live runs.

MACRUN_CA_REPLAY_FRAME_TIME is a diagnostic for saved captures only. It supplies
the recorded transaction time to the original render-update API for repeatable
pixel comparison. It refuses a live source and is never live FPS evidence.

MACRUN_CA_BATCH_CLEAR, also default off, encodes the same full transparent clear
at the start of QuartzCore's next actual command buffer. Original drawing follows
in that buffer, with the normal completion/readback barrier. It removes the
separate clear queue and its intermediate host wait. Refusal, missing submission,
or premature readback fails rather than publishing a frame. In the recorded-time
40-transaction comparison, all 23 changed frame hashes match exactly; 39 clears
were armed, encoded, submitted and read back, while completion waits fell from
78 to 39 and RPC round trips from 367 to 328. This did not establish a render
time gain (45.602 versus 46.768 ms median), and is not sustained FPS evidence.

Service exec previously rebuilt its file view around the helper executable and
lost its client's admitted app bundle. ProcessSupport now retains the exact
admitted bundles across exec/fork. Parent directories reveal only names leading
to those bundles; symlink escape and unrelated host files remain inaccessible.
An actual Apple exec/open/read fixture verifies this, alongside the existing view
boundary checks. Fresh diagnostic22 reached original icon rendering and paused at
syscall545, before any measured window appeared. Its 660-second source budget
then expired; it is not FPS evidence. The new bounded proc_info_extended_id path
checks the existing task identity/version and reuses the existing path query.
An actual Apple proc_pidpath_audittoken fixture verifies valid/stale identities,
unknown tasks and buffer limits. Primary contracts: XNU proc_info.c and libproc.c.

Windows viewer ABI4 adds C++ row conversion, SHA256 and pixel counts in one native
preparation call. It rejects invalid extents/overlap, keeps the rendered-image
hash check, and preserves visible-paint-only FPS receipts. A fresh standalone DLL
preserves ABI3 for comparisons. Independent randomized pixels/counts/hash checks
and the native window duplicate/minimized fixture pass. A synthetic 480x632
preparation-only comparison measured 2.378 ms Python / 1.055 ms C++; these are not
live rendering or FPS measurements. Fresh live23 combines this with full batched
clear and the bundle/identity fixes; its result remains to be inspected.

Diagnostic23 reached Apple's actual icon resampling after the file-view and
identity fixes, but its icon helper then ended at the previously unsupported
cross-task transfer of a 147456-byte shared named memory entry. No measured
window appeared; the owned waiting source was stopped, and the run is not FPS
evidence. Shared named entries now retain their backing at creation, so an entry
outlives its original mapping. When exported, a bounded ordinary RAM backing is
made memfd-backed at the same host address, retaining existing aliases. Actual
SCM_RIGHTS descriptors accompany the private Unix-socket frame; receivers map
the same live pages. The wire protocol requires fresh cooperating tasks.
Executable sharing, oversized backings and unsupported shapes remain explicit
stops. Per-entry and aggregate bounds, partial stream writes, descriptor
alignment, closure on malformed frames and normal right cleanup are enforced.

The original Apple allocate/make-entry/map/message/wait/deallocate fixture runs
two real guest processes and verifies bidirectional writes, independent private
copies, refusal of extra permissions, source unmap/release/exit survival and
receiver port/mapping release. All pass. Seven existing memory-entry checks,
twelve existing process/message checks, and two Unix descriptor/framing checks
also pass. This is actual sharing, not a copied replacement for live pages.
Fresh diagnostic24 recovered the actual Xcode icon: it is visible in the first
and final snapshots rendered by original QuartzCore, including the small icon
in the scrolled Glass header. All 182 changed frames matched live Windows
receipts, including 32 after resumed scrolling. Median native rendering was
47.524 ms, Windows delivery interval 150.874 ms, and no interval met 16.67 ms.
The icon helper subsequently paused on a one-shot workloop-event cleanup error;
this diagnostic does not claim successful helper cleanup or complete IDE scope.

That cleanup exposed an actual event-lifetime bug: EV_ONESHOT|EV_DISPATCH2 was
being deleted immediately, instead of remaining disabled with deferred deletion
as XNU knote_process requires. The event now survives for explicit enabled
deletion or one final enabled EV_DELETE delivery; it never receives another Mach
message. Ordinary one-shot removal and missing-event ENOENT remain unchanged.
Four focused lifecycle checks and three original Apple workloop/dispatch-timer
checks pass. Existing paused24 already lost its original event, so no replacement
event was injected into that task; fresh-source validation is required.

Fresh run25 validates the cleanup fix: the icon appears in both actual snapshots,
all three original helper terminal reports show normal idle waits at bounded
shutdown, and there are no unsupported helper stops. All 176 changed frames
match Windows receipts, 32 after resumed scrolling. Median changed-frame render
time is 46.756 ms; delivery interval is 167.357 ms, with none at 16.67 ms. The
full transparent clear was armed/encoded/submitted/read back 579 times. Per raw
draw, measured Windows pixel preparation averaged 1.899 ms versus 3.219 ms in
run21, and native completion waits averaged 1.647 versus 2.322 ms. Different
transactions, phase boundaries and icon availability prevent an isolated
before/after performance claim. Changed-frame Linux render CPU remains about
30.225 ms, already above the complete frame budget.

An isolated emulator build adds default-off MACRUN_TCG_FORWARD_TRACE. It forms
fall-through traces across forward conditional branches using original lowering
for every instruction and normal target lookup on side exits. Debug stepping,
block/edge/count observers retain old boundaries. Thirty-two randomized complete
register/SIMD/memory comparisons, fault/retry, code observers, context restore,
rewrite and until-address checks pass, as does native scheduling-state restore.
All 23 changed replay frames match exactly. Its first comparison was slower
(48.115 ms control / 51.878 ms enabled), so it remains disabled in live runs.
The earlier tuned binary and source checkpoint are preserved.

The cache's immutable Objective-C class count now uses the existing native dyld
metadata table, removing Python crossings for that constant. Selector-name lookup
memoization remains bounded to 65536 entries and 8 MiB of name payload, retains
negative answers, and keys on table identity plus copied name bytes. It never
caches loaded-image state. Independent real-table and full-register native checks
pass, as do the existing 4343 translated dyld observations. All 23 saved replay
frame hashes match. Fresh run26 delivered 186 exact matching Windows frames,
33 after resumed scrolling, native median 48.539 ms / Windows interval 133.257 ms.
The source made 80197 native class-count queries and reused 48027 selector
answers. These optimizations do not establish a cadence improvement.

A separate default-off C++ resolved TLV cache handles hot descriptor/TSD lookups;
cold allocation still runs through the existing bridge with its original TLS
template. Both cached export and bridge-owned thunk entries use the same native
cache. The Python code-hook range excludes those native entries to prevent double
dispatch. Registration invalidates a descriptor before assigning new metadata.
Capacity is 65536 resolved entries; overflow clears the cache and falls back
normally. Randomized GPR/SIMD/flags checks verify all other state, separate thread
storage, template-sharing offsets, invalidation and removal. An actual compiled
thread-local/pthread fixture verifies independent initialized/zero-filled values,
persistent writes, and over 100 native hits. The renderer-only replay makes no
TLV calls, so it is not useful evidence of this optimization's speed. Fresh
source run27 recorded 37797 native hits, 20 misses/updates and no native errors.
All 161 changed source-texture frames matched Windows receipts; median render
time was 47.991 ms and Windows delivery interval 183.215 ms. This does not
establish a cadence improvement or meet the goal.

An opt-in Rust Win32 Vulkan presentation module now blits the actual completed
BGRA8 QuartzCore render target directly into a Windows swapchain. It borrows the
actual rendering queue under the runtime's submission lock, pins its exact device
generation, restores the source image to GENERAL, and owns only its presentation
objects. The native C++ ABI5 window does no GDI image drawing in this mode. The
normal presentation path and its pre-change Rust DLL remain available separately.

The hardware fixture passed on the Iris Xe: actual GPU renderpass red/green/blue
clears matched independent composited-screen samples exactly; a nonuniform test
texture verified vertical orientation and that presentation preserves the source.
The screen check explicitly accounts for Windows DPI and exposes only its own
labelled test window. These are correctness checks, not Xcode or FPS results.
Fresh actual Xcode run28 used the initial correctness implementation: 185 changed
frames had matching source-texture diagnostic hashes and composition receipts,
including 27 after resumed scrolling. Median render time was 47.337 ms; median
Windows delivery interval was 100.059 ms. This remains above the target, and
different live transactions prevent a controlled performance comparison.
Per-frame diagnostic GPU readback is retained
for source-texture hashes and samples. Its receipt hash is not an independently
read back swapchain-image hash; metadata and the analyzer explicitly distinguish
that limitation. DwmFlush remains a composition observation, not physical scanout.

The next presentation revision assigns one completion semaphore per swapchain
image and removes the ordinary whole-queue idle wait, retaining a transfer fence
before reusing the source and command buffer. This follows the Vulkan Guide's
image-acquisition reuse rule. Its separate DLL built successfully, and exact
composited-screen colors, orientation, source preservation and 120 rapid
presentation cycles passed. Fresh live29 is collecting actual Xcode results.
Live29 completed with 198 changed frames and matching source-texture diagnostic
hashes/composition receipts, including 31 after resumed scrolling. Median full
render time was 49.674 ms and Windows delivery interval 133.362 ms. The native
GPU presentation call averaged 0.656 ms host wall time; diagnostic preparation
averaged 1.259 ms, across 567 raw frames. This call timer is not a GPU timestamp.
The agreement window, icon and Glass header remain visible; the complete IDE
and sustained 60 FPS remain unverified.

A new default-off C/C++ buffer-staging experiment removes whole-mirror copies
before each queued binding and records changed page offsets once. Its bounded
borrowed source is consumed on every success/refusal path; capacity checks occur
before modifying local data, upload payloads or shadows. Shared aliases preserve
each successive snapshot, including local-only repairs when the upload shadow
already matches the source. Queue snapshot/alias/overflow checks and actual
guest full-register/flags/fallback checks pass. Existing native setter ABI3/4
libraries remain supported; ABI5 staging additionally requires the explicit
MACRUN_METAL_SPARSE_STAGE=1 switch and a matching isolated queue library.

Saved runs reduced local copies from about 1.84 GB of bound source bytes to
15.94 MB of changed pages. However, render medians did not establish a repeatable
speedup, and one Glass-header frame differed in 775 color bytes by one level.
Further isolation found a small variation even in one ABI5 run with direct
staging disabled; it has not been attributed to a copy error or to timing.
Neither direct staging nor the new setter binary is enabled in live runs.
The original binaries and a source checkpoint are preserved. This is diagnostic
work, not a completed performance optimization or fidelity validation.
The actual local
driver inventory lists swapchain support but no swapchain-maintenance or present-
wait extension, so no extension-based presentation-completion fence is assumed.
[Vulkan swapchain semaphore reuse](https://docs.vulkan.org/guide/latest/swapchain_semaphore_reuse.html)

An isolated default-off second-slot translated-block cache preserves full
state, code invalidation, permission faults and remapping in the collision
fixture. A subsequent control/enabled/enabled/control comparison used identical
recorded Xcode transactions, 39 raw draws and 23 changed images per run. Every
image hash matched. Despite about 143000 second-slot hits, enabled medians were
46.093/45.780 ms versus control 45.203/45.123 ms. It remains disabled; no live
performance benefit is claimed. The saved source and earlier tuned CPU binary
are preserved independently.

Fresh diagnostic32 separately profiled six seconds of actual source scrolling
with Python wall-time instrumentation, then six seconds with CPU-clock sampling.
The Python sample recorded 5.979 s total, including 2.507 s inside emu_start
excluding Python child calls, 0.155/0.128 s in 332 map/unmap calls each, 0.249 s
in Mach-port notification routing, 0.179 s in proxy sweeps, and 0.378 s resolving
two diagnostic stack reports. Instrumentation changes these timings; they are
not an unprofiled frame budget. The independent CPU sample had 2995 samples and
no lost samples. Self shares included translation lookup 7.55%, global block
lookup 5.58%, block-tree comparison 3.87%, host RAM-block lookup 2.97% and Python
evaluation 13.39%. These independent percentages and overlapping wall-time call
totals must not be added together.

Diagnostic32 delivered 180 changed frames with matching source-texture hashes
and composition receipts, 34 after resumed scrolling. Its 49.398 ms renderer
median and 132.632 ms delivery interval are diagnostic timings, not an isolated
speed comparison. Source notification logging now uses existing reverse
port-set memberships instead of scanning every port for every server request;
simple stand-in kernels retain the old scan. The original Apple allocation,
membership, receive, extraction and blocked-port-set wakeup checks pass.

Fresh live33 keeps the earlier renderer, old native drawing dispatch, old buffer
queue and buffered GPU presenter. Only the Xcode source and its helpers use the
isolated translated-block victim-cache build. The requested progress-disable
value was the nonempty string "0", which the old reporter treated as enabled;
live33 still has stack reports and does not validate disabling them. Fresh runs
now pass an empty value, and the reporter recognizes explicit false values.
Bounded helper terminal reports are retained.
The source cache remains an experiment: the saved renderer-only comparison did
not benefit, and no source cadence benefit is claimed before this run finishes.
