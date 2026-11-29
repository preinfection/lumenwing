# Bugs and fixes

Each entry lists the symptom, the cause and how sure that cause is, the change, the test and the result. Back to the [project history](README.md).

## BUG-01

**Simulator download filled the E: drive; WSL went read-only**

- Component: Host storage and WSL
- Status: verified. Infrastructure recovered and checked. This does not show the simulator works: it was never extracted.
- Symptoms: The Linux root filesystem remounted read-only with I/O errors, affecting every session using WSL.
- Cause (confirmed): Free space was judged with df inside WSL, which reports a 1 TB virtual size. The 8.3 GB download plus 5.8 GB of decrypted output grew the virtual disk until E: had about 31 MB left.
- Change: With the owner's approval, the distro was stopped, backed up with a matching SHA-256, and moved to C: with wsl --manage --move.
- Test: A write, fsync, read and delete check inside WSL after the move.
- Result: Root not read-only; the check passed; Xcode, the shared cache and the runtime archive were present.
- Limits: The simulator runtime was not extracted or booted afterwards.
- History:
  - 2026-11-03 E: filled during simulator decryption; WSL root read-only.
  - 2026-11-03 Verified backup, then move to C:.
  - 2026-11-03 Filesystem check passed.

## BUG-02

**Text drew as missing-glyph boxes**

- Component: Fonts and OS files
- Status: verified. Readable text shown on a fresh Xcode run (r50).
- Symptoms: First the test program's text, then the whole license body in r49, drew as boxes.
- Cause (confirmed): Font files were absent from the copied OS files: a file trace showed ENOENT on Helvetica and HelveticaNeue paths.
- Change: The missing fonts were copied unmodified from the matching macOS image.
- Test: A CoreText probe resolved the copied fonts to themselves, none to LastResort.
- Result: r50 drew the license body as real text.
- Limits: Only fonts that real lookups asked for were copied; about 573 MB of other fonts were deliberately left out.
- History:
  - 2026-11-04 Test program text and r49 license body drew boxes.
  - 2026-11-05 Readable body text on a fresh run.

## BUG-03

**Window capture hook never fired on Xcode**

- Component: Emulator hooks (capture)
- Status: verified. The next Xcode run produced the first window capture.
- Symptoms: r49's main thread passed the hooked address, yet no capture ran.
- Cause (confirmed): In Unicorn 2.1.4, a code hook added after a block was already translated gets no hits until that block is retranslated.
- Change: Translated code is flushed once when the hook is installed.
- Test: A focused hook test.
- Result: Capture of the license window worked on r49.
- Limits: Any later code hook can meet the same trap.
- History:
  - 2026-11-04 Hook fixed; capture produced the first Xcode window picture.

## BUG-04

**Runner stops corrupted guest state and faked crashes**

- Component: Emulator runner
- Status: focused-test. Both causes were shown and fixed with tests. Any strange fault right at a stop should still be checked against them.
- Symptoms: r39 ended on a NULL read seconds after a guard's stop signal. r50 and r51 crashed with impossible register values.
- Cause (confirmed): r39: a signal raised inside an emulator hook let a bridged function run for real (sequence inferred from timestamps). r50/r51: resuming after an asynchronous stop could re-run a finished load (shown by a stress test).
- Change: Signals now stop the guest only after emulation returns. Nothing resumes after an asynchronous stop; a watchdog only ends runs at their time limit.
- Test: A signal test, and a reload stress test where every asynchronous mode failed within 7 resumes before the fix.
- Result: The crash pattern was not reported again in the reviewed records.
- Limits: The progress reports that used time slices now update only at traps.
- History:
  - 2026-11-04 Signal handling moved outside emulation.
  - 2026-11-05 Resume-after-stop shown by stress test and removed.

## BUG-05

**Capturing at an arbitrary clock tick crashed the app**

- Component: Window capture
- Status: superseded. Replaced by capture at AppKit's event entry, then by rendering Xcode's own Core Animation commits.
- Symptoms: A delayed capture ran inside the run loop and Apple's lock code deliberately trapped on a recursive lock.
- Cause (confirmed): Drawing was triggered at a point where AppKit already held locks.
- Change: Capture moved to the entry of NSApplication's event method, before its prologue.
- Test: Event-entry capture completed on a test program and resumed the original method.
- Result: Later Xcode windows were drawn by Apple's renderer from saved commits instead.
- Limits: Arbitrary-clock capture stays disabled.
- History:
  - 2026-11-04 Recursive-lock trap in a persistent test client.

## BUG-06

**Title bar area blank in the test program**

- Component: Rendering (title bar)
- Status: superseded. Later frames show title controls; title text on the test program was still missing when last reported.
- Symptoms: The top 28 pixels of the test window stayed empty in captures.
- Cause (inferred): Not established. Title-bar pixels were thought to arrive through Core Animation rather than the bitmap capture path.
- Change: Several native rendering experiments; later the commit-replay renderer.
- Test: Viewed captures.
- Result: Active red/yellow/green title controls appeared once the window became key; Xcode's workspace frame shows traffic lights.
- Limits: Title text on the test program was still absent in the last report.
- History:
  - 2026-11-04 Blank title area.
  - 2026-11-04 Title controls drawn in colour after a real click; title text still missing.

## BUG-07

**Clicks reached Xcode but changed nothing**

- Component: Input delivery and thread scheduling
- Status: verified. A click changed a real Xcode frame on r58; later runs were clicked through setup.
- Symptoms: On r56, scrollbar clicks were delivered with no visible effect. On r58, the owner's clicks stopped being processed after 77 of 104 events.
- Cause (inferred): r58: threads only switched when one blocked, so AppKit's event thread never ran while the main thread was busy (inferred from the trace and scheduler). r56: the overlay scrollbar may need hover (inferred, not proven).
- Change: A thread now yields after 500 ms at its next kernel call. The viewer gained hover, drag and click count.
- Test: Thread tests that fail without the time slice.
- Result: A double click selected a word in the license text on r58.
- Limits: This changes the rule that thread interleaving depends only on the guest's calls.
- History:
  - 2026-11-05 Scrollbar clicks: 0 pixels changed.
  - 2026-11-05 Scheduler time slice; viewer input extended.
  - 2026-11-05 Double click changes 536 pixels.

## BUG-08

**Clicks dropped as stale while Xcode was busy**

- Component: Input delivery
- Status: verified. Clicks on later runs (r73) were delivered and acted on.
- Symptoms: On r72, two New Project clicks were silently dropped; a tool printed "delivered" for dropped events.
- Cause (confirmed): Input older than 10 seconds was discarded, and Xcode's busy main thread polled 72 s later.
- Change: The stale limit went from 10 to 300 seconds; token and epoch checks still refuse an old run's clicks. The latency tool was corrected.
- Test: Input test passes.
- Result: New Project was delivered 0.83 s after the next click.
- Limits: A related tool bug on 10 Nov sent a click to the wrong window (see BUG-21).
- History:
  - 2026-11-05 Stale limit raised; click delivered.

## BUG-09

**Buttons drew without their shapes**

- Component: Rendering (controls)
- Status: partial. The Import Settings button gained its shape on r70; Skip still showed no bezel.
- Symptoms: License and Import Settings buttons were labels only; CoreImage printed "failed to create empty surface".
- Cause (inferred): Two measured gaps: 26 appearance catalogs (including Aqua.car) were missing from the OS files, and the runtime refused CoreImage's surface requests on an unsourced row-size rule. That the refusal caused the missing shapes on r70 is a strong inference.
- Change: The catalogs were copied unmodified; the row-size rule was removed.
- Test: A real NSButton probe drew 3,074 pixels instead of 0.
- Result: A rounded bezel appeared on Import Settings in a live r70 frame.
- Limits: Skip has no visible bezel (reason not read). Liquid Glass styling was off in all these runs.
- History:
  - 2026-11-05 Catalogs copied; probe draws button shapes.
  - 2026-11-05 Surface row-size refusal removed.
  - 2026-11-05 Bezel visible on one button.

## BUG-10

**Missing AVKit images crashed Xcode (NaN layout multiplier)**

- Component: OS files (AVKit)
- Status: verified. r72 passed the point where r71 died. The cause is a strong inference, not a direct measurement.
- Symptoms: r71 ended on NSInternalInconsistencyException "Multiplier is not finite" from AVKit's playback indicator view.
- Cause (inferred): A 0/0 image size from an image AVKit could not load: AVKit.framework and its asset catalogs were absent.
- Change: AVKit, AVFoundation, their helper frameworks and 573 other folders were copied unmodified from the OS image.
- Test: A fresh run (r72).
- Result: r72 went past the crash and reached the welcome window.
- Limits: Only proves that crash point; other media pieces have no media server here.
- History:
  - 2026-11-05 Abort at about 18:09.
  - 2026-11-05 579 bundles copied.
  - 2026-11-05 Passed the crash point.

## BUG-11

**Grey bands where macOS would blur (glass and backdrop layers)**

- Component: Rendering (backdrop and glass)
- Status: partial. The experimental GPU path draws Glass in the fixture and the captured Xcode agreement window.
- Symptoms: A flat grey band over the workspace toolbar, path bar and bottom bar.
- Cause (inferred): The layers are Xcode's own backdrop layers. Apple's CPU renderer skips backdrop capture by design, and each window is drawn alone on its own canvas, so there is little to blur. Inferred, not tested.
- Change: Added an experimental QuartzCore Metal path through the XNULinux Metal-to-Vulkan bridge.
- Test: Rendered the AppKit Glass fixture and captured Xcode agreement transactions on the Iris Xe.
- Result: Glass is visible in the fixture, and a second Xcode replay recovered the three Glass button labels.
- Limits: Glass in the live workspace, visual parity with a Mac, and sustained 60 FPS remain unverified.
- History:
  - 2026-11-05 CPU renderer cannot blur glass.
  - 2026-11-05 Grey traced to real backdrop layers.
  - 2026-11-26 The Iris Xe replay produced native Glass pixels and ran Apple's Glass shaders on Xcode's captured window.

## BUG-12

**What's New window drew solid white**

- Component: Rendering / media
- Status: superseded. On r85 (10 Nov) the What's New window drew its full content.
- Symptoms: Window 6 (460×617) on r72 was blank white with rounded corners.
- Cause (inferred): Xcode's layer tree had a full-window opaque white layer over a video player host, so white is what QuartzCore computed. That it waits for an intro video is inferred.
- Change: None recorded.
- Test: Layer tree dump of the replayed commits.
- Result: r85 drew the window's text, icons and Continue button (the r72 and r84 captures were white).
- Limits: Why it rendered on r85 is not recorded. On r85, clicks reached it but its Continue button did not act on them.
- History:
  - 2026-11-05 White is a real top layer.
  - 2026-11-10 Window drawn with content.

## BUG-13

**Xcode cannot save its preferences**

- Component: Writable home folder
- Status: unresolved. Measured, not fixed.
- Symptoms: Settings are not remembered between runs.
- Cause (confirmed): Xcode's preference writes were refused: "No write access to parent directory" of its plist.
- Change: None; left out of r73 to avoid risk.
- Test: Xcode's own log.
- Result: Not fixed in the reviewed records.
- Limits: Every run starts from first launch.
- History:
  - 2026-11-05 Writes refused.

## BUG-14

**Sheets and menus never ordered in; each window on its own canvas**

- Component: WindowServer stand-in and renderer
- Status: unresolved. Clicks still reached the sheet, but window order is not modelled.
- Symptoms: The template sheet and New Project menu were drawn by Xcode, yet the runtime's window server recorded them as not ordered. The sheet and the workspace are separate pictures.
- Cause (unknown): A real order or attach-sheet path is not seen by the stand-in. SkyLight logged "SLSTransaction commit with no context" at those moments: a lead, not read.
- Change: Deferred ordering of a never-seen window now passes instead of stopping.
- Test: A click on Next in the sheet worked on r73.
- Result: Interaction works on that path; composition into one screen does not exist.
- Limits: Overlap between windows is not computed anywhere (see also BUG-20).
- History:
  - 2026-11-05 Sheet drawn but not ordered.
  - 2026-11-06 Click on the sheet works anyway.

## BUG-15

**"Unable to create an open panel" at the save step**

- Component: Save panel (remote service)
- Status: verified. With a real AppKit setting, later runs opened the in-process panel.
- Symptoms: After Next on the project form, Xcode showed its error alert. No project was created.
- Cause (confirmed): macOS's separate open-and-save panel service does not run here.
- Change: Runs pass -NSUseRemoteSavePanel NO, a setting real AppKit reads. The key name was inferred from a function name; AppKit then printed it.
- Test: r74 onwards.
- Result: The local save panel was requested (and crashed on r74 and r75, see BUG-16).
- Limits: Real Mac apps use the remote panel.
- History:
  - 2026-11-06 Error alert.
  - 2026-11-06 Setting read by real AppKit.

## BUG-16

**Wrong file-attribute answers broke folder lookups in the save panel**

- Component: Kernel stand-in (getattrlist)
- Status: verified. r76 passed both crash points and drew the panel.
- Symptoms: r74 and r75 crashed with a NULL read in Finder code while resolving "/" and then the Library folder.
- Cause (confirmed): The runtime's volume-attributes answer left out attributes it actually supported, so Apple's code filtered them out: first boot-volume info, then Finder info and user access, needed by real getters. Measured step by step with hooks.
- Change: Declared and answered the missing attributes. A guessed fix (creating a Containers folder) was tested and refuted, then kept because real code asks for it.
- Test: Kernel tests; then r76.
- Result: r76 reached "Open Sync Completed" with no NULL read, then drew the save panel.
- Limits: Apple's code filters once per process, so r74 and r75 could not recover.
- History:
  - 2026-11-06 Volume attributes declared.
  - 2026-11-06 Finder info and user access answered.
  - 2026-11-06 Lookups succeed; panel drawn.

## BUG-17

**Icons show Apple's dashed placeholder**

- Component: Icon services
- Status: unresolved. Real icon services now run in tests, yet the placeholder remains; why is unknown.
- Symptoms: The welcome window, alerts and save-panel folders show a dashed rounded square instead of icons.
- Cause (unknown): First inferred: no icon service ran, so IconServices returned its placeholder. With the real services running in rehearsals, the placeholder still came back.
- Change: Real iconservicesagent launched as a child process; cross-task memory transfer added.
- Test: Icon rehearsals.
- Result: No errors, an image comes back, still the placeholder.
- History:
  - 2026-11-04 Placeholder traced to missing service (lead).
  - 2026-11-05 Real icon agent starts, parked at a cross-task stop.
  - 2026-11-06 Real services run; placeholder remains.

## BUG-18

**Save panel stuck on "Loading…"**

- Component: Save panel (Finder code, icon services)
- Status: focused-test. Ended in rehearsals with real icon services; not yet shown in an Xcode run.
- Symptoms: Folder columns kept a Loading indicator for about 3 hours on r76.
- Cause (confirmed): Measured: icon failures made Finder nodes fire change events, restarting the folder fetch; the busy count stayed at 4 to 6. A failed connection is cached, so the process cannot recover.
- Change: Real com.apple.iconservices and its store run as child processes.
- Test: Rehearsals i4, i5, i8, i10: loading ended (907 s in i4).
- Result: Not run in a full Xcode session before the evidence cutoff.
- History:
  - 2026-11-06 Loading for about 3 h.
  - 2026-11-06 Loading ends with real icon services in rehearsals.

## BUG-19

**Save panel sidebar empty**

- Component: Shared file list and disk arbitration services
- Status: unresolved. Parked.
- Symptoms: The left 200 pixels are flat grey; logs say "Empty Favorites".
- Cause (inferred): The real sharedfilelistd waits forever on diskarbitrationd, which exits; inferred that configd is absent and power management would be next.
- Change: None kept: with the service, a real panel hangs, so it is left out.
- Test: Rehearsals.
- Result: Sidebar stays empty.
- Limits: Why the left corners are opaque is unknown.
- History:
  - 2026-11-06 Empty sidebar measured.
  - 2026-11-06 Service chain traced; parked.

## BUG-20

**Create button stays disabled**

- Component: AppKit occlusion check / WindowServer stand-in
- Status: partial. r91 left a project bundle and starter files on disk. The saved UI frames do not show the Create button changing state.
- Symptoms: Create is grey in every save-panel picture.
- Cause (confirmed): Measured on a real save panel in rehearsals: name, folder and enabled state were fine, but AppKit's clickjacking guard marked the panel occluded (reason 2) and waited for notification 1319, "region became unoccluded", which the stand-in never sent.
- Change: The stand-in now sends 1318/1319. It treats an ordered-in window as uncovered without computing overlap.
- Test: 77 WindowServer tests pass. Rehearsal i15 was running at the last record.
- Result: Verified that the r91 guest home contains the project bundle, starter Swift files and asset catalogue.
- Limits: An open editor and a successful build remain unverified.
- History:
  - 2026-11-06 Create grey.
  - 2026-11-06 Occlusion reason measured.
  - 2026-11-06 1318/1319 implemented; tests pass.
  - 2026-11-18 The guest home contains project files. The saved native capture shows only Import Settings.

## BUG-21

**"Unable to load simulator devices" alert; closing it breaks the welcome window**

- Component: CoreSimulator (absent) and window handling
- Status: unresolved. Workaround: leave the alert up.
- Symptoms: The alert appears on runs that reach the welcome window. On r85, closing it blanked the welcome window and clicks had no effect for the rest of the run.
- Cause (unknown): The alert itself is accurate: no simulator service runs here. Why closing it tears down the welcome window is not known.
- Change: A WindowServer message sent when a window closes is now handled (with a test). Runs leave the alert open.
- Test: r87 reached the New Project menu with the alert left alone.
- Result: Unresolved. On r84, a click tool bug sent OK to the wrong window and blocked New Project for about 15 minutes; the tool was fixed.
- History:
  - 2026-11-06 Alert left alone.
  - 2026-11-10 Click tool targeted the wrong window.
  - 2026-11-10 Closing the alert broke the welcome window.

## BUG-22

**Dark appearance argument has no effect**

- Component: Appearance settings
- Status: unresolved. Not attempted further before the cutoff.
- Symptoms: With -AppleInterfaceStyle Dark, AppKit still logged the light Aqua appearance.
- Cause (unknown): Not read. The plan was Xcode's own Settings > Appearance after a project exists.
- Change: None.
- Test: Xcode's log on r74.
- Result: Light appearance in every picture.
- History:
  - 2026-11-06 Argument ignored.

## BUG-23

**First launched helper service died at once**

- Component: Process launcher
- Status: focused-test. Fixed with a test; ended r77.
- Symptoms: On r77, the real iconservicesagent died immediately.
- Cause (confirmed): The launcher script existed twice in memory (as the script and as an imported module), each with its own request type, so a launch request looked like a stop.
- Change: The script runs the imported copy and matches the request by name.
- Test: Test added.
- Result: r77 was ended; the fix was not shown in a following full run in the records.
- History:
  - 2026-11-06 Fixed with a test.

## BUG-24

**Input not polled when service tasks changed the idle path**

- Component: Runtime idle loop / input delivery
- Status: focused-test. Code and test added; not shown in a later full run within the reviewed records.
- Symptoms: On r78, a Skip click sat unread in the input folder.
- Cause (confirmed): With a real service alive, the multi-task idle wait became the only idle path, and it never read input.
- Change: That idle path now polls input.
- Test: Test added.
- Result: No later run is recorded as confirming this specific path.
- Limits: On 10 Nov, the input-folder polling was further trimmed to once a second for speed.
- History:
  - 2026-11-06 Fixed with a test.

## BUG-25

**Everything is slow: minutes to start, seconds per click**

- Component: Emulator performance
- Status: partial. Measured gains on real runs; still far from a Mac's speed.
- Symptoms: First drawing commits after 10 to 38 minutes; first clicks took 34 to 102 s; a burst of typed keys waited about 220 s for first-run code.
- Cause (confirmed): Profiles found, in turn: the shared cache mapped page by page (86% of samples on r70); Unicorn's region search quadratic in the number of regions; a thread started per emulator call; a bridge reading every Objective-C class flag. Repeated clicks on r80: 46% region add/remove, 26% running Xcode code, about 8% input-folder polling.
- Change: Whole-file cache mapping, thread-free emulator calls, lazy class lookups, an opt-in fast-memory mode, and a patched Unicorn build (owner approved). PyPy and the Dynarmic engine were tried and parked.
- Test: A/B timings on real guests and on Xcode; suites run with each switch.
- Result: r81: first window 363 s; repeated clicks 0.3 to 0.9 s to commit, 0.6 to 1.4 s to the screen. First-time actions on 10 Nov still took about 15 to 90 s (Skip 17.9 s, Continue 42 s and 87 s).
- Limits: Fast-memory mode drops one safety check by design. Keyboard latency in Xcode is unmeasured. Not a Mac-like experience.
- History:
  - 2026-11-05 Thread-free emulator calls: about 23% less wall time on a real guest.
  - 2026-11-05 Whole cache mapping: 2.5x on an AppKit load.
  - 2026-11-05 Unicorn region cost found; build waited for approval.
  - 2026-11-06 Lazy class lookups; no seconds gain shown yet.
  - 2026-11-09 Fast memory on Xcode.
  - 2026-11-10 Patched engine on Xcode; PyPy and Dynarmic parked.

## BUG-26

**Checkpoint and snapshot restore problems**

- Component: Live checkpoints
- Status: partial. Checkpoints saved runs several times; full snapshot resume is not usable yet.
- Symptoms: Stopping a frozen copy overwrote a run's trace; a restored test client failed XPC checks; on r82 the restored run lost its helper services.
- Cause (confirmed): A frozen copy wrote its own result on SIGTERM. Guest process ids followed the host's after fork. Helper services are separate processes that die with the old run.
- Change: Copies end with SIGKILL and write nothing; guest identity stored per task.
- Test: Checkpoint and fork-identity tests.
- Result: r73 continued after a restore; r82 restore woke in about a second but was not usable.
- Limits: Restored runs are not a clean proof of what follows; the guest sees the clock jump.
- History:
  - 2026-11-04 Checkpoints for live runs.
  - 2026-11-04 SIGTERM to a copy overwrote a trace.
  - 2026-11-04 Guest identity survives fork.
  - 2026-11-10 Snapshot resume half works.

## BUG-27

**Runs ended by memory pressure on a 16 GB PC**

- Component: Host resources
- Status: unresolved. The last recorded run (r87) ended this way.
- Symptoms: Guards or the agent host's low-memory cleanup stopped runs: r62, r64, r65 lost to rehearsals; r73 stopped by a guard; r83, r84 and r87 killed.
- Cause (confirmed): Opening a project took Xcode to about 2.4 GB plus about 1.6 GB for two helper services, alongside tools and other sessions.
- Change: Serial runs, a 1 GiB guard, checkpoints.
- Result: Still ending runs on 10 Nov.
- History:
  - 2026-11-05 Rehearsals and Xcode runs did not fit together.
  - 2026-11-05 Symbol tools caused a guard stop; restored.
  - 2026-11-10 Run killed after New Project.

## BUG-28

**Crash inside Swift reference counting**

- Component: Unknown (threads, fast-memory mode or Xcode code path)
- Status: unresolved. Seen once; cause not established.
- Symptoms: r86 ended about 4 minutes in with an invalid memory read.
- Cause (unknown): An object whose memory held garbage was retained. A timing race in thread emulation or a fast-memory error were suggested; neither was shown.
- Change: None.
- Result: Did not recur on r87.
- History:
  - 2026-11-10 UC_ERR_READ_UNMAPPED.

## BUG-29

**Loader bugs on a first-launch plugin load**

- Component: Dynamic loader (dyld stand-in)
- Status: verified. Later runs went past this step.
- Symptoms: r70 stopped while Xcode loaded a plugin after Continue.
- Cause (confirmed): @rpath was read only from the requester and main program; library ordinals of 128 and up were read as negative (from memory of dyld, not read); a stopped load could not be retried safely.
- Change: Rpaths through the whole load chain, unsigned ordinals, retryable loads starting from the file's bytes.
- Test: Six rpath tests; Objective-C and IOSurface suites.
- Result: Subsequent runs passed the External Agent Access step.
- Limits: A dlopen caller's own rpaths are still not read.
- History:
  - 2026-11-05 Three loader fixes with tests.
  - 2026-11-05 Run continued past External Agent Access.

## BUG-30

**Capture plumbing lost commits**

- Component: Core Animation capture
- Status: focused-test. Both fixed with tests.
- Symptoms: r68 saved commits only from index 3, so its history could not be rendered. A capturing run would also have died after about ten clicks.
- Cause (confirmed): Capture was switched on after the run started; and the commit inbox stopped at 64 entries inside a Mach message.
- Change: Capture turns on before the guest starts; capturing runs keep commit bytes on disk with a 200,000 limit.
- Test: Capture and feed tests.
- Result: Later runs rendered from their first commit.
- History:
  - 2026-11-05 Inbox limit fixed (found by ChatGPT).
  - 2026-11-05 Capture on from the start.

## BUG-31

**Windows never told they were visible (occlusion notifications)**

- Component: WindowServer stand-in
- Status: partial. Visibility reached AppKit on the test program; the related unoccluded-region notice for Create is unproven (BUG-20).
- Symptoms: An ordered window kept occlusion state 8192 (not visible) and AppKit never drew it.
- Cause (confirmed): AppKit sets Visible only from SkyLight notification 912, which the stand-in never posted. Read from AppKit 27.2 code. An early inference that pulling events alone would deliver it was tested and found wrong.
- Change: Notification 912 posted in the real format, with the datagram ping and the 30117 fetch path.
- Test: On the test program, AppKit's handler ran and occlusion became 8194 (visible).
- Result: Visibility works on the test program. Visibility is answered without computing overlap, as an inference: one display, one desktop.
- Limits: Not a real occlusion calculation; see BUG-20.
- History:
  - 2026-11-04 912 posted.
  - 2026-11-04 Earlier delivery inference wrong.
  - 2026-11-04 Occlusion 8194 on the test program.
  - 2026-11-06 Unoccluded-region notices 1318/1319 added.

## BUG-32

**Xcode scroll transactions initially stall, then Metal output repeats**

- Component: WindowServer input and Core Animation
- Status: partial. A later run produced scroll transactions after input initialization. Its tested Metal frames repeated the same pixels.
- Symptoms: The agreement window stayed at 13 captured transactions after the input sequence.
- Cause (unknown): The reason Xcode did not emit a new transaction after input remains unknown.
- Test: Sent 120 wheel events, five Page Down presses and releases, and a click over the agreement text to a fresh Xcode process.
- Result: The first test stopped at 13 transactions. In the later test Xcode’s transaction count advanced from 253 to 558 during 300 queued wheel events.
- Limits: The 61 Metal frames for source commits in the later input range had the same pixel hash. Sustained scrolling and Windows display cadence remain unverified.
- History:
  - 2026-11-26 The transaction count stayed at 13 after the tested input.
  - 2026-11-26 The warm run produced new Xcode transactions. The corresponding published Metal frames showed no change in pixels.

