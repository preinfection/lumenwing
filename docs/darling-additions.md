> Updated November 3, 2026: the historical status below is superseded by
> `native-roadmap.md`, including verified compression/NIBArchive work and the
> remaining KeepingYouAwake menu crash. AppleScript has since been hooked in;
> the old "not yet hooked in" paragraph is historical.
>
> December 9, 2026 compatibility update: the installer now also offers `CoreVideo`
> and `CoreThemeDefinition`. These are for the Darling/Cocotron runtime only.
> The current ARM64 Xcode experiment uses native Apple frameworks from a shared
> cache; these additions neither replace that cache nor fix its drawing-port stop.

## December 9 compatibility changes

The NIBArchive decoder rejects dictionaries with an unmatched final element before
lazy decoding, instead of silently dropping it. Keyed `NSMenuItem` decoding now
restores `NSState` when present and preserves the default when absent. Original
fixtures cover dictionary pairs/rejection, shared object-data fields and checked,
mixed, unchecked and absent menu state. Run `bash wsl/nib-test/run.sh` in WSL.

`CoreVideo` adds the public `kCVPixelBufferPlaneAlignmentKey` declaration and
constant if missing. The key is `PlaneAlignment`; this does not implement planar
pixel-buffer allocation or alignment. `CoreThemeDefinition` provides only its
error-domain constant and four `NSObject` classes: `CoreThemeDocument`,
`TDDistiller`, `TDNamedAssetImportInfo` and `TDThemeBitSource`. It does not provide
asset import, distillation, catalog creation or write methods. A pre-existing
upstream framework is preserved. Run `bash tests/darling-compat-frameworks.sh`
after building/installing these two Darling components.

These are original scoped changes informed by the behaviors and symbol names in
[Darling Cocotron PR138](https://github.com/darlinghq/darling-cocotron/pull/138),
[Darling PR3079](https://github.com/darlinghq/darling/pull/3079) and
[Darling PR3081](https://github.com/darlinghq/darling/pull/3081). No upstream
implementation or compiled nib was copied. The two constant string values were
also checked against the locally installed native cache: `PlaneAlignment` and
`com.apple.CoreThemeDefinition.ErrorDomain`. Existing Darling GPL and Cocotron MIT
notices remain intact; the additions retain this repository's attribution license.

Use `LUMENWING_BUILD_JOBS=1` for the targeted build on a memory-constrained host.
The shell installer regression uses disposable trees and checks repeatability,
backups, framework installation layout and preservation of an upstream framework.

Validation on December 9: all six installer-regression stages, 36 native
NIB/menu checks and nine native framework-loading checks passed. Checked and mixed
menu states failed before the patch and passed after the Darling AppKit rebuild.
The new framework builds include x86_64 and i386; runtime tests exercised x86_64.
The binary nib fixtures are authored test data, not an ibtool-generated integration
fixture. No GUI application or full simulator boot was used for this validation.

# Darling additions and AppleScript replacement: status

Written 2026-11-02 from what's on disk. The additions were made in a separate
Opus 5.5 session; this file documents them without reproducing the code.

## What it is
Darling (the macOS translation layer in WSL) lacked Apple functions that real
native Mac apps need, so they failed to load. `wsl/darling-additions/` holds
original implementations of those functions. `wsl/apply-darling-additions.sh`
(181 lines) copies them into the Darling source tree at `/root/darling`,
rebuilds only the affected libraries and installs them. It's idempotent, and it
backs up every file it touches once.

Usage:

    apply-darling-additions.sh [--no-build] [component ...]

The components are listed in the table below. With none named, it applies all of them.

## Files (wsl/darling-additions, 1,717 lines)
| Component | File | Lines | What it adds |
|---|---|---|---|
| AE (CoreServices) | `AE/stub.c` | 665 | Apple Event descriptors: lists, records, events, object specifiers. Sending to other processes reports "not running". |
| CoreFoundation | `CoreFoundation/macrun-CFFileDescriptor.c` | 338 | CFFileDescriptor on libdispatch with one-shot run-loop callbacks (included from CFMachPort.c). |
| ServiceManagement | `ServiceManagement/SMAppService.m` | 189 | SMAppService (macOS 13 login items). Registration is recorded in preferences; nothing launches at login. |
| QuartzCore | `QuartzCore/macrun-transform3d.m` | 142 | The CATransform3D function family (Darling only had the identity). |
| CFNetwork | `CFNetwork/macrun-sessionconfig.m` | 127 | NSURLSessionConfiguration with real stored properties plus the ephemeral/background factories (fixes magnetX). |
| HIToolbox (Carbon) | `HIToolbox/macrun-symbolic-hotkeys.c` | 64 | Symbolic hot-key API (empty system table, push/pop mode stack). |
| CoreGraphics | `CoreGraphics/macrun-cgevent.m` | 55 | CGEvent flag and key-state functions. |
| CarbonCore | `CarbonCore/macrun-fscopy.cpp` | 54 | FSCopyObjectSync using copyfile(3). Also fixes Darling's FSGetCatalogInfo, which was exported under a C++ name because its signature didn't match the header. |
| Foundation | `Foundation/macrun-processinfo.m` | 36 | NSProcessInfo power/thermal state API and notification names. |
| xar | `xar/macrun-safe-path.c` | 36 | xar_get_safe_path (relative path kept inside the extraction directory). |
| corecrypto | `corecrypto/macrun-drbg.c` | 6 | ccDRBGGetRngState. |
| CloudKit | `CloudKit/macrun-constants.m` | 5 | CKOwnerDefaultName. |

Build note: the 32-bit (i386) half of CFNetwork needed its instance variables
declared in `NSURLSession.h`, because the legacy runtime can't synthesize them.

## Result so far
- All 12 libraries built and installed.
- Missing-symbol re-check (`wsl/missing-symbols.sh`): **Flycut, KeepingYouAwake,
  SlowQuitApps and magnetX have no real gaps left.** Only the known libSystem
  false alarms remain.
- **Not yet verified:** that these apps actually launch and draw. The symbol
  checker can't see Objective-C methods or behaviour.

## Backups (rollback)
Installed libraries, each saved as `<library>.bak-macrun` under
`/usr/local/libexec/darling`: ServiceManagement, CloudKit, CoreFoundation, AE,
CarbonCore, Foundation, CFNetwork, CoreGraphics, HIToolbox, QuartzCore, libxar,
plus libcorecrypto and OpenGL.

Caution: the libcorecrypto and OpenGL backups predate this work. They were made
by the earlier fixes (18 corecrypto exports, EGL→GLX port). Restoring them would
undo those fixes as well.

Edited Darling sources are saved as `<file>.macrun-orig` under
`/root/darling/src`: the corecrypto export list and ccrng.c, xar util.c,
CFNetwork NSURLSession.m and NSURLSession.h, CoreFoundation CFMachPort.c,
Foundation NSProcessInfo.m, Cocotron CGEventSource.m and CATransform3D.m,
ServiceManagement CMakeLists.txt, HIToolbox constants.c, CarbonCore
FileManager.cpp and FileManager.h, AE stub.c, CloudKit CloudKit.m.

## AppleScript replacement (src/engine/shim/osascript.js, 1,718 lines)
An interpreter for the everyday subset of AppleScript that apps send through
`osascript -e ...`: tell blocks, variables, lists/records, if/repeat/try, and
common commands, carried out with Windows features (media session controls for
Spotify/Music, toasts, dialogs, clipboard).

It's written in Node 5-safe syntax, because Baritone ships Electron 0.37.8 —
older than the ES2016/Electron 1.x baseline the rest of the shim assumes.

**Not yet hooked in.** As of this writing, `electron-shim.js` hasn't been
changed (last modified 17:29), so apps don't call the interpreter yet. The
session also found a shim bug it plans to fix: the sync and `exec` launch paths
drop a redirect's environment variables, which would start Electron as a full
app instead of running a script.

## Still to do
1. Launch Flycut / KeepingYouAwake / SlowQuitApps / magnetX through
   `bash /root/run-mac-app.sh <app> 150` and check for a drawn window.
2. Re-test what worked before the rebuild (AppKit test window, jq, AnyBar),
   since CoreFoundation and Foundation were rebuilt.
3. Hook osascript.js into the shim, fix the redirect-environment bug, add tests.
   Then `node tests/run.mjs`; previously 47/47.
