<p align="center">
  <img src="assets/header.svg" alt="Lumenwing" width="300">
</p>

<p align="center">Run ARM64 Xcode on Windows without booting macOS.</p>

<p align="center">
  <a href="https://github.com/preinfection/lumenwing/releases/tag/v0.0.1"><img alt="Prerelease v0.0.1" height="24" src="https://img.shields.io/badge/Prerelease-v0.0.1-2563eb?labelColor=1e293b"></a>&emsp;<a href="#requirements"><img alt="Windows 11 x64 + WSL 2" height="24" src="https://img.shields.io/badge/Windows-11%20x64%20%2B%20WSL%202-0284c7?labelColor=1e293b"></a>&emsp;<a href="#status"><img alt="Xcode 27.2 ARM64" height="24" src="https://img.shields.io/badge/Xcode-27.2%20ARM64-7c3aed?labelColor=1e293b"></a>
</p>

> [!WARNING]
> **Experimental preview. Testing is incomplete.** Use trusted projects and keep a backup. Guest sandbox rules are only partially enforced, and Xcode can pause for minutes or show blank dialogs.
>
> [Read the test results and remaining work](docs/testing-status.md) before trying it. The checklist covers 9 known issues, 6 areas with partial coverage, 2 checks needing extra setup and a separate Simulator follow-up.

> [!IMPORTANT]
> **Project status**
>
> **1. Maintenance:** I built this mainly as a technical challenge. I don't have the time to maintain it fully. Apart from issues that block you completely, I will only review and merge pull requests.
>
> **2. Apple software:** Lumenwing does not include Xcode, macOS, or any Apple files. You supply your own copies and you are responsible for following Apple's licence terms.
>
> **3. Experimental:** Expect rough edges. Many macOS services are partial stand-ins, and performance depends heavily on your CPU. Every number in this README was measured on a 4-core laptop.
>
> **4. Tested hardware:** I have only tested Lumenwing on one machine: an Intel Core i7-1165G7 (4 cores, 8 threads) with Intel Iris Xe integrated graphics, 16 GB of RAM, and Windows 11 Pro with WSL2 Ubuntu 24.04. Timings, thread counts, memory limits and GPU paths are tuned for that laptop. If your hardware is different, point your own coding agent at this repo and have it adapt the settings and code to your specs.

## What it is

<img src="assets/lumenwing-setup.gif" align="right" width="260" alt="Real frames of Xcode 27.2 setting up in Lumenwing">

Lumenwing runs unmodified macOS ARM64 binaries on an x86-64 Windows PC. WSL 2 runs Linux in a lightweight virtual machine. Lumenwing handles macOS system calls without booting a macOS kernel. Xcode's real executable and Apple's real frameworks run inside an ARM64 emulator in WSL, and a small Python kernel answers the Mach, BSD and XNU calls they make. When AppKit draws, the Core Animation commits are captured, rendered with Apple's own QuartzCore, translated from Metal to Vulkan, and shown in a normal Windows window. Mouse and keyboard input from that window goes back into the emulated app.

The repository also holds Lumenwing's earlier app converter, which handles Mac apps built on cross-platform engines (Electron, Java, Python, LÖVE, Godot, NW.js) by swapping in the Windows build of the same engine. The Xcode work grew out of the question of what to do with native apps that have no engine to swap.

The clip on the right is real frames of Xcode setting itself up in Lumenwing. Only the pauses between clicks are shortened.

<br clear="right">

## How it works

```
 Windows
 ┌────────────────────────────────────────────┐
 │ native window (DXGI present)               │
 │ Metal server: Metal calls run on Vulkan    │
 │ mouse and keys are sent back to WSL        │
 └──────────▲──────────────────────┬──────────┘
      Metal │ calls          input │
 WSL2 (Ubuntu 24.04)               ▼
 ┌────────────────────────────────────────────┐
 │ renderer: Apple QuartzCore replays each    │
 │   Core Animation commit                    │
 │                  ▲ commits                 │
 │ app: Xcode 27.2 (ARM64)                    │
 │   CPU: Unicorn ABI library                 │
 │     (Unicorn or Dynarmic backend)          │
 │   kernel: Mach, BSD, XNU traps in Python   │
 │   window server, launchd, XPC stand-ins    │
 └────────────────────────────────────────────┘
```

**Emulator kernel.** `wsl/arm64-experiment.py` loads Mach-O images and the dyld shared cache, and the `wsl/arm64_*.py` modules answer the system calls Apple's libraries make: Mach messages and ports, threads, kqueue, virtual memory, pointer authentication, launchd and XPC peers, IOKit and IOSurface, and enough of the window server (SkyLight) for AppKit to open windows and receive events. Hot paths can be compiled with Cython (`wsl/cython_build`).

**CPU backends.** Guest code runs through a library with the Unicorn 2.1.4 ABI. The default is a patched Unicorn (patches in `scripts/patches` and `wsl/unicorn-patches`). The faster backend is `wsl/dynarmic_unicorn`, a drop-in `libunicorn.so.2` built on a fork of Dynarmic, chosen with `LIBUNICORN_PATH`. It adds a 48-bit page table, pointer authentication handling, LSE atomics, self-modifying code detection, and a fallback that single-steps unknown instructions on real Unicorn.

**QuartzCore capture.** AppKit and Core Animation run as Apple wrote them. The window server stand-in collects each Core Animation commit, and a companion renderer process replays it through Apple's own `CARenderer`, so shadows, blur and Liquid Glass come from Apple's code rather than a reimplementation.

**Metal to Vulkan.** The renderer's Metal calls are recorded in WSL and sent over an authenticated local connection to `windows/native_metal_server.py`, which runs them on the real Windows Vulkan driver through a patched metal2vulkan runtime (see `scripts/patches/metal2vulkan-native-windows.patch`). Frames are presented through DXGI with asynchronous readback.

**Windows presenter and input.** `windows/native_viewer.cpp` (built as a DLL) and `windows/native_frame_presenter.py` own the window. Clicks, scrolls and key presses go back to WSL over a local TCP stream and are turned into the event records AppKit expects, matched byte for byte against Apple's own encoders.

## Status

### December 2026 preview

Xcode 27.2 opened the Hello project, built and ran Swift code, stopped at a breakpoint and passed a small XCTest. ScmApp resolved and built with a local Git dependency. Beacon was archived and exported with ad hoc signing. Those results cover specific sample projects on one PC.

The latest focused checks passed 44 Windows unit tests and 914 WSL tests. Six WSL tests were skipped. A separate native scheduling check passed. The full test suite and a clean install on a second PC are still pending. See [testing status](docs/testing-status.md) for the six skipped tests, current limitations and live checks to repeat.

### Earlier performance measurements

These measurements came from earlier builds on the same laptop. Frame timing only covers updates that Xcode has produced. A click can still wait minutes for the first update.

| | Result |
|---|---|
| Xcode screens reached | First-launch pages, welcome window, empty workspace, template chooser, project options with typed text, save panel |
| Best live run, agreement window scroll | 244 frames presented in the best 10 seconds, 213 of them distinct (21.3 changing frames per second) |
| Median gap between presented frames | 49.6 ms over the whole run (667 frames, 410 distinct) |
| Input delivery | About 3.5 ms from the Windows window to the guest |
| End to end latency | About 60 to 70 ms (Xcode to commit 17.5 ms, render 23.4 ms) |
| Xcode startup | 147 s on Dynarmic against 192.5 s on Unicorn; 82 s with the native selector and dyld fast paths |
| Dynarmic atomics differential test | 602/602 match the architecture |
| Earlier emulator test suite | 59 of 83 scripts pass on Dynarmic, 60 on Unicorn |

## Requirements

- Windows 11 with WSL2 and Ubuntu 24.04 (the emulator runs as root inside WSL)
- Python 3.11 or newer on Windows, Python 3 in WSL
- clang-15 and ld64.lld in WSL for the test probes, CMake and Ninja for the CPU backends
- A MinGW-w64 g++ on Windows to build the native viewer and Metal dispatcher DLLs
- Xcode 27.2 from Apple: [Xcode_27.2.xip](https://developer.apple.com/services-account/download?path=/Developer_Tools/Xcode_27.2/Xcode_27.2.xip) (needs a free Apple ID sign in)
- The matching macOS 27.2 system files (dyld shared cache, frameworks, fonts). They come from Apple's own macOS 27.2 restore image and are not included in this repository.

## Build and run

All paths below are the defaults the scripts use. Change them to suit your machine.

**1. Emulator dependencies (WSL)**

```bash
python3 -m pip install \
  --target /root/macrun-tools/arm64-deps \
  -r wsl/arm64-experiment-requirements.txt
```

**2. CPU backend (WSL, optional but much faster)**

```bash
# Lumenwing's Dynarmic fork
bash wsl/dynarmic_unicorn/build-dynarmic.sh

# libunicorn.so.2 on Dynarmic
# (installs to /root/macrun-tools/dynarmic-unicorn)
bash wsl/dynarmic_unicorn/build.sh

# compare against Unicorn
python3 wsl/dynarmic_unicorn/diff_test.py

# optional Cython kernel (LUMENWING_CYTHON_DIR)
bash wsl/cython_build/build.sh
```

**3. Your Xcode (WSL)**

```bash
python3 wsl/xip-unpack.py \
  /mnt/c/path/to/Xcode_27.2.xip \
  /root/macrun-apps/Xcode27_2

python3 wsl/xcode-audit.py \
  /root/macrun-apps/Xcode27_2/Xcode.app \
  --output xcode-audit.json
```

**4. Windows presenter**

```powershell
.\scripts\build-native-viewer.ps1 -Compiler g++ `
  -Output build\macrun_native_viewer.dll

.\scripts\build-native-metal-dispatch.ps1 -Compiler g++ `
  -Output build\macrun_native_metal_dispatch.dll
```

**5. Live run**

The launchers I used for the measured runs are in `tools/live`. They start the Windows Metal server and window, then Xcode and the renderer in WSL:

```powershell
.\tools\live\start-labelled-native-live.ps1 `
  -Name my-run-1 -DirectWindow -GpuPresentation `
  -AsyncPresent -SourceDynarmic -RenderDynarmic `
  -NativeTLV
```

`tools/live/analyze-labelled-live.py` and `tools/dyn/live-summary.sh` turn a run into frame and latency numbers. The scripts still contain the absolute paths of my machine, so read them before running and adjust the folders at the top.

For an interactive session, see [the Xcode launcher](tools/live/xcode-live.ps1) and its `-BinDir` requirements. For source-level debugging, follow the [Hello walkthrough](tools/cli/fixtures/Hello/DEBUGGING.md).

**Tests (WSL)**

```bash
python3 tests/arm64-experiment-test.py
# whole suite against one CPU library
bash tools/dyn/suite.sh unicorn \
  /root/macrun-tools/unicorn-fast
```

**The app converter (Windows)**

```powershell
npm install
node src/cli.js <file.dmg|.zip|.pkg|.app>
node scripts/build.mjs --install
```

## Repository layout

| Path | Contents |
|---|---|
| `wsl/` | Emulator kernel (`arm64_*.py`), Mach-O loader, window server and launchd stand-ins, QuartzCore companion renderer, Metal recording and RPC |
| `wsl/dynarmic_unicorn/` | Unicorn ABI library on Dynarmic, fork patches, differential test |
| `wsl/cython_build/` | Optional Cython build of the hot kernel modules |
| `wsl/gap-stubs/`, `wsl/darling-additions/` | Framework stand-ins and additions written for the earlier Darling route |
| `wsl/air/` | Apple AIR to SPIR-V shader translation work |
| `windows/` | Native viewer, frame presenter, Metal server and dispatcher |
| `scripts/` | Build scripts, Unicorn and metal2vulkan patches, Metal probes and replays |
| `src/` | The original app converter (Electron GUI and CLI) |
| `tests/` | Emulator, renderer and converter tests |
| `tools/` | The launch, capture and measurement scripts used for the live Xcode runs |
| `docs/` | Design notes and investigation write-ups |
| `docs/archive/` | Project history with verified numbers and screenshots |

## Project history

The full record of how this got from "Xcode's code starts, no window" to a scrolling Xcode window on Windows is in [docs/archive](docs/archive/README.md), with every bug and fix in [docs/archive/issues.md](docs/archive/issues.md).

## Apple software

Lumenwing contains no Apple software. Xcode, macOS, the dyld shared cache, Apple's frameworks and fonts are not in this repository and are not distributed with it. You need your own legally obtained copies, and running them is subject to Apple's licence terms. Screenshots in the archive show the emulated app's own interface; the licence agreement window is left out.

## License

Lumenwing is released under the [Lumenwing Attribution License](LICENSE). You can use, change and share it, but any copy or derived work has to credit preinfection and the Lumenwing repository in a visible place.

## Credits

Lumenwing is built on a lot of other people's open source work. Thank you to everyone behind these projects.

| Project | What it does for Lumenwing |
|---|---|
| [Unicorn Engine](https://github.com/unicorn-engine/unicorn) | The CPU emulator Lumenwing started on. Its API is still the interface every backend speaks, and a patched build is the default backend. |
| [QEMU](https://www.qemu.org/) | The translator inside Unicorn. |
| [Dynarmic](https://github.com/azahar-emu/dynarmic) (originally by merryhime) | The faster ARM64 to x86 JIT behind the `dynarmic_unicorn` backend. Lumenwing's fork adds LSE atomics, pointer authentication handling and a page table bug fix. |
| [fmt](https://github.com/fmtlib/fmt), [mcl](https://github.com/azahar-emu/mcl), [Zydis](https://github.com/zyantific/zydis), [Zycore](https://github.com/zyantific/zycore-c), [Xbyak](https://github.com/herumi/xbyak), [robin-map](https://github.com/Tessil/robin-map) | Libraries Dynarmic is built with. |
| [metal2vulkan](https://github.com/steelbrain/metal2vulkan) | Translates the renderer's Metal calls to Vulkan, both in WSL and in the Windows Metal server. |
| [xnulinux](https://github.com/AFK-surf/xnulinux) | Its `xnu-cpu-metal` work is the base of Lumenwing's Metal bridge library and the Metal plugin loaded into the emulated app. |
| [Mesa](https://www.mesa3d.org/) (Dozen driver, through the [kisak-mesa](https://launchpad.net/~kisak/+archive/ubuntu/kisak-mesa) packages) | Vulkan on top of Direct3D 12 inside WSL, used for offline rendering and screenshots. |
| [Darling](https://github.com/darlinghq/darling) | The earlier route to running Mac apps. The framework stand-ins in `wsl/gap-stubs` and `wsl/darling-additions` were written for it, and its work shaped how the kernel answers Apple's system calls. |
| [ipsw](https://github.com/blacktop/ipsw) | Downloads and decrypts the needed parts of Apple's macOS restore image. |
| [apfs-fuse](https://github.com/sgan81/apfs-fuse) | Reads the Apple disk images those parts come in. |
| [Cython](https://cython.org/) | Compiles the hottest kernel modules. |
| [py-spy](https://github.com/benfred/py-spy) | Profiling, which found most of the speedups. |
| [Electron](https://www.electronjs.org/) and the npm packages in `package.json` | The original app converter and its window. |

These projects keep their own licences. Parts of Lumenwing that are built from GPL code (the patched Unicorn, the Metal bridge from xnulinux and metal2vulkan) stay under those licences.
