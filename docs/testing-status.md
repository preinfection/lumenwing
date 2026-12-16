# Lumenwing testing status

December 16, 2026 | Xcode 27.2 | Windows 11 and WSL2

## v0.0.2 runtime release

The Windows ZIP now contains the native runtime. The Windows graphics bridge, guest Metal libraries and CPU components were rebuilt. Their interfaces were compared with the demo. This release still needs a clean install on another Windows PC, a first launch with cold caches and a repeat of the build, debugger, signing and Simulator checks. The results below come from earlier builds.

## v0.0.1 launcher preview

The demo used a configured PC, cached files and a simulated setup sequence. The Windows viewer was manually reconnected during the run. The packaged input relay now waits for replies on a separate thread and reopens on new input after a disconnect. This change has only been reviewed in code. Recheck delayed replies, lost connections, held keys, rapid clicks and viewer shutdown on a real guest. The earlier results below predate this change. The v0.0.1 launcher ZIP excludes the separate native runtime and Apple files.

> [!WARNING]
> **Testing is incomplete.** Run trusted projects in a disposable environment. The emulator runs as root inside WSL and does not enforce all macOS sandbox policies. Save a separate copy of your work before trying the editor or debugger.

## What ran for this update

| Check | Result |
|---|---|
| Windows unit checks (`node tests/run.mjs unit`) | 44 passed. This excludes end-to-end app conversions. |
| Changed Python tests in WSL | 914 passed and 6 skipped across 91 unittest files. A separate native scheduling test also passed. |
| Source checks | Compiled the changed Python files, built the Dynarmic wrapper and optional native test helpers, and checked the staged diff for whitespace errors. |

These totals use the final run of each test file after setup and reruns. Most ran with the patched Unicorn library. The Dynarmic clock, endpoint, translation reuse and Swift return-register checks ran against a fresh build of this checkout. An older local Dynarmic build failed three endpoint checks. Rebuild the library before comparing results.

The full emulator suite on both CPU backends, a clean installation on a second PC and the converter's end-to-end fixtures remain outstanding. The sample results below come from one laptop.

### Windows launcher check on December 15

The native launcher opened a fresh profile with a staged Hello project in Xcode 27.2 (27B51). This session reused the installed Apple files, preferences and caches. It used a 10 GiB guest limit and an 85-minute session. The first frame took about 12 minutes. Reopening the launcher reattached to the same guest. The old input helper timed out during startup and was restarted manually. Its startup wait has since been increased.

Guest input events triggered Run and then Test. The Swift build took 365 seconds. A breakpoint stopped the program at line 2 with the input 19. Step Over showed 42, Step Out returned to the caller, and Continue finished the program with exit code 0. The launch report included warnings about runtime diagnostics. The test build took 519 seconds and the Test action took 641 seconds in total. The saved result bundle recorded one successful XCTest case, Checks.testAddition, with zero failures. This case checks integer addition only.

The project session used a development copy of the fallback CPU library. A subsequent launch from a freshly extracted private ZIP used the packaged CPU libraries, an empty launcher profile and the default 8 GiB guest limit. Set Up built the two missing Python helpers. The first Xcode frame arrived in about ten minutes. Windows viewer clicks advanced through Components, external agent permissions and What's New to the welcome screen. The welcome icon was blank. The guest and viewer exited with code 0. Both sessions reused the installed Apple files and existing licence record.

The installer subsequently staged the four Xcode support packages in a temporary directory. All 2,938 staged payload files and links checked against the installed roots matched. Extraction receipts and files outside those packages were excluded. A second staging attempt preserved the original files. This does not cover downloading or extracting the full XIP, macOS restore or simulator on another machine.

Repeat the complete workflow from the extracted package on an independent PC, including manual keyboard and mouse input, editing, export and reopening. The performance and compatibility checks below remain open.

### Six skipped checks

| Test file | Missing coverage | How to rerun |
|---|---|---|
| [WindowServer](../tests/arm64-windowserver-test.py) | Three checks replay the same missing capture. They cover transaction 30430, the window ordering notification and the 30474 window query. | Point `LUMENWING_C15_REQUEST` at the original `c15-30430-request.json`. These three checks previously errored on a machine-specific path. A missing default capture now reports a skip. An explicitly set invalid path still fails. |
| [WindowServer](../tests/arm64-windowserver-test.py) | The real AppKit and SkyLight handshake needs an external test client. | Set `LUMENWING_APPKIT_CLIENT` to the directory with `client.py` and provision the matching dyld cache. |
| [Launch Services](../tests/arm64-lsd-startup-test.py) | Native service startup after CoreSimulator forks. | With the matching service assets installed, set `LUMENWING_LSD_STARTUP_TEST=1`. |
| [Source control](../tests/arm64-source-control-test.py) | The opt-in, end-to-end local Git workflow was not repeated. | Set `LUMENWING_SCM_E2E=1` with the guest tools installed. See the [earlier 46-step run](source-control-2026-12.md). |

Run each linked test file with Python 3 in WSL from the checkout. Use `PYTHONPATH="$PWD/wsl:/root/macrun-tools/arm64-deps"` and the CPU library appropriate to that test. Keep optional flags scoped to the relevant command.

## What worked on sample projects

- **Hello** opened in Xcode, built and ran. The debugger stopped at a breakpoint, stepped through Swift code and displayed 42. XCTest recorded one passing arithmetic test. The keyboard-driven trials used injected input.
- **ScmApp** resolved a local Git package at version 1.0.0 and built in Xcode. The navigator showed a branch and a modified Swift file.
- **Beacon** archived and exported locally with ad hoc signing. The exported app opened its guest window and exited successfully.
- **Harbor** built successfully. The build produced preview artifacts, but the session stopped during preview cancellation.

## Nine known issues

| Area | Last observation and next check |
|---|---|
| Startup | One launch took about 154 seconds just to produce the first transaction. Time cold and warm launches to a usable editor. |
| Build | A Hello rebuild took 43 seconds and a fresh ScmApp build took about 252 seconds. Repeat clean, edited and unchanged builds against the 30-second target. |
| Test | One Hello test took about 287 seconds including its build. Repeat Test after Run, verify the result bundle and time visible feedback. |
| Menus and popups | Under load, clicks can take minutes to show a result. Measure time from input to readable content, including the wait for Xcode to produce it. |
| Debugger Continue | A click sometimes left the target paused even when the shortcut worked. Repeat Continue after stepping and changing the layout. |
| Console layout | The debugger console overlapped the editor. Check resizing and opening or closing the inspector while paused. |
| Save As and file dialogs | Save As produced a blank alert. A later rendering correction passed offline checks. Verify a readable alert, Save As, Cancel, reopen and file contents in a fresh session. |
| SwiftUI previews | Retest Canvas load, edit, cancel and refresh after the guest process-group changes. A successful build alone cannot confirm the preview. |
| Sandbox isolation | Guest policies are incomplete. Verify enforcement with isolated fixtures before considering untrusted workloads. |

## Six areas with partial coverage

- **Source control** - Test clone, commit, branch changes, merge conflicts, history, pull and push in Xcode against a disposable repository.
- **Swift Package Manager** - Test adding, updating and removing remote packages, pinned versions and clean rebuilds from the UI.
- **Instruments** - Investigate repeated DTServiceHub exits and record a usable profile from a real session.
- **CPU and memory gauges** - Compare visible readings against independent measurements while running and paused.
- **Physical shortcuts** - Use a real Windows keyboard for Build, Run, Test and debugger controls. Check modifier release and Windows key conflicts with the [keyboard checklist](xcode-keyboard.md).
- **Other controls** - Exercise menus, toolbar actions, settings, dark mode, preference persistence and longer sessions under memory pressure.

## Two checks that need extra setup

1. Sign, export and verify a build with an Apple Developer identity and its private key. Only ad hoc signing has been demonstrated.
2. Pair a physical Apple device, install a build, run it and attach the debugger.

## Simulator and backend follow-up

The iOS Simulator is outside the 17 desktop areas above. Earlier runs reached a home screen. Repeat a clean boot, unlock, check icons and widgets, send touch and keyboard input, and run an app from Xcode. See [Simulator input](../tools/simulator/input.md).

An earlier optimized-backend Mach run failed one PACGA exception check. The reference Mach rerun passed all 120 cases. Repeat the optimized run and stress the intermittent Mach receive stall seen while moving a port right. A successful isolated rerun does not establish long-session reliability.
