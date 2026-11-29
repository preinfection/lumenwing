# Lumenwing implementation plan

Updated: November 3, 2026. Source: C:\Users\ekfb2\projects\macrun.

## Delivery rules
Preserve existing additions; build affected targets with two jobs. Use original code and local/public interface definitions. Never drive the real mouse or keyboard; use CDP and app-internal debug hooks. Do not send live Spotify controls. Close test apps after verification. Record launch, visible UI, and useful behavior separately. Passing symbol checks never implies runtime compatibility.

## 1. Compression and KeepingYouAwake (in progress)
- Repair the interrupted libcompression installer and retain repeatable backups.
- Build/install the buffer API; test LZFSE, LZVN and raw deflate against known bytes, malformed inputs and insufficient output buffers.
- Verify the Assets.car reader returns complete pixel buffers, correct atlas crops and 1x/2x representations.
- Launch KeepingYouAwake; demonstrate its real status icon and menu. Record remaining functional limitations, including actual Windows sleep-inhibition behavior.
- Gate: successful native compression checks plus visible icon/menu, without replacing assets with placeholders.

## 2. NIBArchive and storyboard coverage
- Audit table offsets, variable-length integers, bounds, object identity/cycles, nil and primitive values, class substitution and replacement delegates.
- Test handcrafted fixtures for supported values and malformed/truncated data; use installed application nibs as integration fixtures without redistributing third-party binaries.
- Handle nib directories, keyedobjects variants, localization and legacy bplist fallback.
- Implement storyboard Info.plist initial-controller resolution and nib loading against actual fixtures.
- Gate: deterministic decoder tests, KeepingYouAwake nib instantiated, legacy Flycut nib regression passes; unsupported storyboard cases produce useful diagnostics.

## 3. Flycut Preferences
- Capture baseline and correlate missing controls with decoder and drawing logs.
- Fix class/key decoding, text field defaults, formatter values or drawing based on observed failures.
- Gate: labels and expected values visible, settings editable and retained after restart; menu/history behavior tested separately.

## 4. Status strip
- Audit current per-process implementation before designing cross-process ownership.
- Provide one owner/host with IPC for item creation, updates, menus and process-death cleanup; preserve app callbacks.
- Obtain primary monitor/work area and changes from the display backend; handle scaling and negative monitor coordinates.
- Maintain mouse-release opening, focus-based dismissal when reported and timed fallback otherwise.
- Gate: Flycut + AnyBar + KeepingYouAwake simultaneously; live AnyBar update; quitting/crashing one app removes only its items; repeated open/close works. Mark physical multi-monitor checks pending if hardware unavailable.

## 5. Minimum viable Auto Layout
- Reproduce SlowQuitApps crash with crash logger and identify the first actual missing API.
- Add constraints/anchors, intrinsic sizes, autoresizing-mask handling and layout invalidation incrementally.
- Implement a bounded priority-aware solver for supported equations/inequalities, with explicit unsupported-case diagnostics and safe frame fallback.
- Test required conflicts, optional priorities, inequality bounds and resize invalidation.
- Gate: SlowQuitApps launches and its overlay can be triggered; avoid claiming global Windows interception works without verification.

## 6. Native launcher lifecycle
- Model setup/install/check/launch/ready/failed states explicitly; ready requires observed app-owned window/status item, not merely a live process.
- Make setup resumable with checkpoint validation, progress, logs and versioned patch application; include GLX/corecrypto fixes.
- Detach launches safely, retain exit status and app identity, report early failures with log excerpts; support delayed startup and background-only tools.
- Add per-app logs/crash logging, real icons, shelf/Desktop/Start shortcuts and complete uninstall ownership tracking.
- Detect stopped/unresponsive Darling; do not reset healthy apps or remove unrelated state.
- Test quoting, paths, failed setup recovery, early crash, no-UI timeout, restart, uninstall boundaries and health recovery.
- Gate: installed launcher handles supported archive conversion through launch and uninstall with actionable errors.

## 7. Release validation
- Run current full suite and focused native tests; rebuild installed launcher after integration.
- App matrix: Flycut, AnyBar, KeepingYouAwake, SlowQuitApps, magnetX and three additional screened candidates.
- For each record: launch, visible UI, exercised features, failures, exact log and screenshot evidence.
- Regressions: AppKit red test window, macOS jq, Electron/NW.js/Java/Python/Godot/LOVE, shim ES2016 parsing and AppleScript dry-run.
- Publish only measured results and list remaining blockers; clean up test apps/processes.

## Future framework track
SwiftUI, Combine, AppIntents and modern Swift Foundation require separate feasibility work after native lifecycle improvements. Inventory the exact binary imports and ABI/runtime requirements of representative apps. Prototype one bounded feature and test a compiled binary before estimating broader coverage. Source-compatible SwiftUI libraries alone do not establish compatibility with existing app binaries. Track ARM-only support separately from framework coverage.

## Progress log
- Confirmed original repository has no Git metadata; do not assume a clean baseline.
- Confirmed libcompression source is present but installed library remains the stub.
- Repaired unfinished multiline CMake patch and made build concurrency configurable (default two jobs).
- Targeted libcompression build started; outcomes recorded below as verified.

### Verified work, November 3
- libcompression built and installed; LZFSE and raw LZVN round trips and raw deflate known vector pass. A truncated-deflate acceptance bug was fixed. Unsupported algorithms and streaming remain unsupported.
- 8 native compression checks and 15 native NIBArchive checks pass. The latter cover primitives, truncated headers/tables, impossible counts, root absence and bad offsets/ranges; object cycles/storyboards are still pending.
- KeepingYouAwake assets decode at both scales (6960 and 25080 atlas bytes). Its status window appears and survives idle running. Its real menu action now dispatches, but menu updating crashes at app address 0x100003e7e while iterating activationDurations and calling localizedTitle. The menu is NOT yet verified usable. Preserve this blocker; do not call phase 1 complete.
- Added missing libtrace compiler logging entry points and a fixed-pitch fallback for NSFont monospacedDigitSystemFontOfSize:weight: (weight matching remains limited).
- Tightened asset pixel-length checks, NIB table/count/reference/varint checks; renamed a decoder helper that collided with NSObject valueForKey:.
- Fixed public mouse-event constructors to resolve window numbers to windows. Debug posted events now stop the sleeping run loop so they are delivered; added optional right-click debug mode.
- Full pre-final-change regression run: 62 passed, zero failed. Subsequent focused NIB/compression tests pass; Flycut's real menu opens and has a captured screenshot after final AppKit rebuild. No claim of a full suite after the last AppKit rebuild.
- Started launcher lifecycle work: run-mac-app.sh now returns the actual app/timeout exit code instead of losing it behind echo, and validates its name/duration arguments. Windows launcher readiness, setup resume, uninstall and health recovery remain pending.
- Test windows/processes cleaned up with darling-reset.sh. The installed Windows launcher executable has not been rebuilt during this work; targeted Darling libraries are installed.

### Next investigation
KeepingYouAwake: reproduce with LUMENWING_CRASHLOG=1 LUMENWING_STATUS_OPEN_MENU=1 LUMENWING_STATUS_DEBUG_RIGHT=1. Inspect the activationDurations array/object lifetime and enumeration, and add a minimal reproducer before changing Foundation. Latest crash log and status trace are in the outputs folder. Do not bypass the app's menu validation to claim compatibility.

## Scope change and newer checkpoint
The user changed the active focus to the latest Xcode on November 3. Earlier historical notes about KeepingYouAwake are superseded: its menu now opens after implementing duration formatting; padded atlas rows and explicit bitmap byte order were corrected. Native lifecycle integration was exercised with a disposable copy: visible readiness, log copying, refusal to uninstall while active, and complete removal after closing, with the original app preserved. Storyboard loading was added but is not yet fully validated. Other earlier roadmap items remain incomplete. No changes were reverted when switching focus. See xcode-roadmap.md for the active work.
