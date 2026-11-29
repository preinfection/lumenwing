# Latest Xcode compatibility work

Target: Xcode 27.2, the latest official release identified on November 3, 2026.
Source archive located: C:\Installers\macOS\Xcode_27.2.xip (2,045,843,072 bytes).
Extraction destination: /root/macrun-apps/Xcode27_2/Xcode.app in Ubuntu-24.04.

## Confirmed facts
- The archive contains com.apple.dt.Xcode version 27.2, CFBundleVersion 25400.63.5, with minimum macOS 26.6. Extracted Info.plist metadata was checked; the archive filename alone was not used as version evidence.
- Apple's release notes specify that Xcode 27 runs only on Apple silicon: https://developer.apple.com/documentation/Xcode-Release-Notes/xcode-27-release-notes
- Official release listing: https://developer.apple.com/news/releases/?id=10292026a
- This machine and installed Darling build are x86_64. A compiled ARM64 Mach-O probe is rejected with "No supported architecture found in fat binary", exit 1. This is an execution prerequisite, before Xcode framework compatibility.
- No claim of Xcode launch, compilation, debugging, signing or Simulator support has been made.

## Work implemented
- wsl/xcode-audit.py: bounded-header Mach-O inventory for main app, embedded frameworks, plugins, toolchain and Simulator binaries. Resolves exact library paths/rpaths; separates weak imports, missing dependencies and CPU mismatches. Reports library presence as untested behavior.
- tests/xcode-audit-test.py: 10 checks pass, including ARM-only main binaries, architecture-mismatched libraries, universal slices, weak links and malformed commands.
- wsl/xip-unpack.py: bounded-memory XAR/pbzx extractor supporting old ASCII and newc cpio, executable modes, symlinks, hardlinks, containment checks and internal Content SHA-1 verification. Does not claim Apple certificate-chain verification.
- tests/xip-unpack-test.py: 9 checks pass. Actual archive extraction completed; see xcode-extraction.log.

## Required milestones, in order
1. Finish extraction, verify internal version/build and archive checksum, and audit the actual CPU slices and dependency graph.
2. Establish an ARM64 Darwin execution backend on this Intel host. Passing a freestanding ARM64 program is the first gate, followed by dynamic loading, system calls, threads, signals and ARM64 runtime libraries. The current x86 Darling frameworks cannot directly satisfy ARM64 calls.
3. Run real Xcode entry points and fix measured dyld/symbol/API failures with focused reproducers. Support required Objective-C/Swift ABI behavior and IPC services; avoid false success from empty stubs.
4. Demonstrate the IDE: launch, project opening/creation, editor input/save, menus and settings, diagnostics and indexing. Capture evidence.
5. Demonstrate a real build and tests using the selected Xcode toolchain and SDKs. Test xcodebuild, build services and dependency resolution separately.
6. Demonstrate LLDB launch/attach, breakpoints, stepping and variable inspection.
7. Demonstrate Simulator boot, app installation, execution and debugging. Device services and signing require separate measured checks and user-controlled authentication.
8. Package supported behavior in Lumenwing and run regression tests. Mark each feature verified, partial, blocked or untested. Do not label the result "100% working" without evidence.

This is an experimental compatibility project. Limited ARM64 guest execution is demonstrated; the complete Darwin execution/runtime milestone and the full requested Xcode outcome are not available.

## Verified checkpoint after extracting the actual Xcode 27.2 bundle
- Extraction completed: 167,193 entries in 358.97 seconds. Internal Content SHA-1 matched: 5313027edde966008140c5c540a60cfeb07606de. Apple signing-chain verification was not performed.
- The actual main executable contains only arm64. Its five direct core runtime/framework dependencies resolve to Darling files with i386/x86_64 slices, not ARM64.
- Audit completed: 1,909 Mach-O binaries; 802 distinct static dependency issues (including weak links and unresolved rpaths, not 802 proven runtime failures). Full inventory: xcode-27.2-audit.json.
- Actual Darling launch failed immediately with "No supported architecture found in fat binary"; see xcode-launch.log.
- Implemented wsl/arm64-experiment.py plus arm64_dyld.py using isolated Unicorn 2.1.4. Original freestanding ARM64 Mach-O probes run on the Intel host. Limited Darwin write/exit, arithmetic, legacy dynamic import binding and pointer rebasing work for the probe fixtures.
- Added modern chained-fixup pointer formats 2 and 6; the actual Xcode main image uses format 6. Pointer authentication is unsupported.
- Experimental Xcode loading now gets past the chained-format rejection and fails at the missing ARM64 AppKit slice. See xcode-experimental-launch.log.
- Focused checks: XIP extractor 9/9, audit 10/10, ARM64 execution/fixups 9/9. These are infrastructure/probe checks, not proof that Xcode features work.
- Full Xcode IDE/build/debugger/Simulator/signing: not working or not tested. No Windows launcher rebuild or claim of a 100% conversion.
- Next required engineering: ARM64 runtime/framework provision or a correct cross-architecture ABI bridge, followed by actual Objective-C/Swift initialization and services. This remains a major unimplemented component.

## Current checkpoint: real main entry executes through a limited import bridge

- Added arm64_bridge.py and arm64_objc.py, with an explicit --host-bridge mode.
  The normal launcher is unchanged. No Xcode binary was patched or replaced.
- Actual Xcode main at 0x100000b68 executes 30 guest instructions, invokes getenv,
  objc_msgSend/UTF8String, then dlopen with its actual bundled loader name.
  There are 33 observed hook steps including those three bridge calls.
- The loader maps libIDEApplicationLoader, DVTFoundation, SymbolicationDT,
  CoreSymbolicationDT and DebugSymbolsDT, but cannot finish linking the graph:
  DebugSymbolsDT requires /usr/lib/libAppleArchive.dylib, which is unavailable.
  The mapped images are not proof of framework operation or successful dlopen.
- Added limited Objective-C metadata/category registration and guest IMP dispatch,
  single-thread raw/zero TLS, runtime dlopen/dlsym, Unicode constant strings,
  arguments/environment, fwrite/exit, universal dylib selection, and strict weak
  dependency handling. Class tokens and unsupported-call traps do not implement
  Foundation or AppKit. Initializers, Swift, threads and services remain major work.
- Fixed a real legacy fixup bug: LLVM can encode a backwards address adjustment
  using uint64 wrapping. Python's unbounded addition previously rejected a valid
  cross-dylib Objective-C fixture. All writes remain segment-bounds checked.
- 44/44 focused checks pass: extraction 9, inventory 10, ARM64 9, import bridge 16.
- Launch result remains: early startup only; no visible Xcode UI or usable IDE
  features. Builds, LLDB, Simulator and signing remain unverified.
- Next required work: implement/provide actual required library behavior beginning
  with the measured libAppleArchive dependency, then continue the strict load graph.
  A complete Foundation/AppKit/ObjC/Swift runtime and Darwin services are still
  needed. Removing the latest missing-file check would not supply these behaviors.
