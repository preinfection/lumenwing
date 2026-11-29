# Project history

This is the evidence archive of the Lumenwing Xcode experiment, moved into the repository so the history sits next to the code. Every entry was written from the project records of the day: run logs, test output and saved frames. Observed results, inferences and open questions are kept apart, and nothing here is rounded up.

Records cover 2026-11-03 to 2026-11-26. Later work (the Dynarmic backend and the live-window speed runs) is summarised in [Later work](#later-work-27-to-29-november) at the end, from the project notes. Bugs and their fixes are in [issues.md](issues.md).

Screenshots of Apple's licence agreement window are left out on purpose.

## Where it stands

**Shown in the records**

- Xcode 27.2's first-launch pages, clicked through ([M-20](#m-20), [M-21](#m-21))
- Welcome window ([M-23](#m-23))
- Main workspace window, empty ([M-24](#m-24))
- Template chooser and project options form, with typed text ([M-25](#m-25), [M-26](#m-26))
- Local save panel ([M-29](#m-29))
- Starter Swift files and an Xcode project bundle saved in the r91 guest home ([M-48](#m-48))
- Repeated clicks drawn in about 0.6 to 1.4 s ([M-33](#m-33))
- Native Liquid Glass in an AppKit fixture on Intel Iris Xe ([M-41](#m-41))
- GPU replay of the Xcode agreement window, with pixels verified on Windows ([M-42](#m-42))
- New Xcode transactions after input initialization in the later scroll test ([M-53](#m-53))

**Not shown yet**

- A visible editor or a project opened in the workspace ([M-48](#m-48), [BUG-20](issues.md#bug-20))
- Editing, building or running code
- A booted iPhone simulator ([BUG-01](issues.md#bug-01), [BUG-21](issues.md#bug-21))
- Dark mode and saved preferences ([BUG-22](issues.md#bug-22), [BUG-13](issues.md#bug-13))
- Long-running IDE stability within the PC's memory limits ([BUG-27](issues.md#bug-27))
- Changing Metal pixels during the later scroll test or sustained 60 FPS with Liquid Glass ([BUG-32](issues.md#bug-32), [M-53](#m-53))

## Timeline

### 2026-11-03

#### M-01

**Handoff: Xcode's own code starts, no window**

The work moved to three parallel agent sessions. At that point the runtime loaded 1,072 Objective-C images and ran a few thousand of Xcode's instructions, into its C++ initializers. No window, no simulator.

#### M-02

**A simulator download filled the E: drive and left WSL read-only**

Decrypting the iOS simulator runtime grew the WSL disk until E: had about 31 MB free. The Linux filesystem went read-only. The distro was backed up, hash-checked, moved to C: and passed a write/read/delete check the same evening. The simulator was never extracted.

Related: [BUG-01](issues.md#bug-01)

#### M-03

**Xcode reaches its own main()**  
<sub>21:35</sub>

All 743 library initializers completed and Xcode's small main loaded its IDE loader library. Shown from addresses and call state, not a symbol, since main has none.

#### M-04

**Xcode enters NSApplicationMain**  
<sub>22:48</sub>

Thread stacks put Xcode inside AppKit's NSApplicationMain, waiting on an XPC reply the runtime could not yet give. Still no window requested.

### 2026-11-04

#### M-05

**AppKit draws text with no GPU (test program)**

A small test program drew readable text with Apple's own AppKit into a CPU buffer, while Metal reported no devices. Offscreen only; not Xcode and not a window.

<img src="images/IMG-01.png" alt="AppKit text drawn on the CPU" width="480">

<sub>IMG-01: White strip with blue text "Real AppKit - CPU rendering". Offscreen bitmap from a small test program. Not a window, not Xcode.</sub>

Related: [BUG-02](issues.md#bug-02)

#### M-06

**Xcode reaches main-menu setup**  
<sub>r33</sub>

A fresh run reached AppKit's _setUpMainMenu after symlinks, folder lookups and several system calls were answered as macOS would.

#### M-07

**First AppKit pixels in the Windows viewer (test program)**  
<sub>13:48</sub>

An early test app showed a real red AppKit box and text in a Windows window, checked pixel by pixel. The 28-pixel title bar stayed blank. Not Xcode.

<img src="images/IMG-02.jpg" alt="Test window in the Windows viewer" width="480">

<sub>IMG-02: A Windows window titled "Lumenwing: AppKitClient | surface 1 | window 1" showing a red AppKit box with the text "Hello from a native Mac (AppKit) app on Windows". A black band sits where the Mac title bar would be. Screenshot of the viewer (JPEG). The outer title bar is Windows'; the Mac title bar area is blank. Test program, not Xcode.</sub>

Related: [BUG-06](issues.md#bug-06)

#### M-08

**Xcode asks for its first window**  
<sub>16:10 / r40</sub>

Real Xcode sent WindowServer request 30263 while building its license window. Nothing was on screen yet.

#### M-09

**A click runs a SwiftUI button action (test program)**  
<sub>21:55</sub>

A click posted to the Windows viewer reached AppKit, ran a SwiftUI button's action and changed the frame from 0 to 1. Not a physical mouse, and not Xcode. On 5 November another run (interaction-4) repeated the button action through the viewer's input files.

<img src="images/IMG-03.png" alt="SwiftUI test window before a click" width="480">

<sub>IMG-03: Grey window: "Real SwiftUI through ARM64", "Rendered by Apple's SwiftUI and AppKit", button "Native button: 0". Title circles grey. Run restored from its own checkpoint. Test program, not Xcode.</sub>

<img src="images/IMG-04.png" alt="SwiftUI test window after a click" width="480">

<sub>IMG-04: Same window; the button reads "Native button: 1" and the title circles are red, yellow and green. Input was a message posted to the viewer, not a physical mouse. Title text absent.</sub>

Related: [BUG-31](issues.md#bug-31)

#### M-10

**First picture of an Xcode window: the license window**  
<sub>22:24 / r49</sub>

AppKit drew the license window into a bitmap for a capture call while Xcode idled in its modal loop. The body was missing-glyph boxes, the buttons had no shapes, and it was not a live window on screen.

Related: [BUG-02](issues.md#bug-02), [BUG-03](issues.md#bug-03)

### 2026-11-05

#### M-11

**Readable license text after fonts were copied**  
<sub>00:08 / r50</sub>

A fresh run drew the license body as real text. A live view built frames from Xcode's own Core Animation commits, without glass, shapes or filters.

Related: [BUG-02](issues.md#bug-02)

#### M-12

**Apple's own CPU renderer draws here**  
<sub>00:30</sub>

QuartzCore's software renderer drew a layer into memory in a small probe. This became the route that draws Xcode's windows.

#### M-13

**Two runs crashed from a runtime bug**  
<sub>00:36 / r50, r51</sub>

Resuming the emulator after an asynchronous stop could run a finished load again. It crashed r50 and r51. Shown by a stress test and fixed.

Related: [BUG-04](issues.md#bug-04)

#### M-14

**A typed key reaches a text field (test program)**  
<sub>02:58</sub>

A key sent through the viewer arrived as a real key event and the field's value became "m". Modifiers, repeat and Xcode were not shown.

<img src="images/IMG-07.png" alt="A typed key in a test text field" width="480">

<sub>IMG-07: The SwiftUI test window with an "m" and a blue insertion point in the top-left field; title circles in colour. Test program. Modifiers, repeat and input methods untested.</sub>

#### M-15

**40 test suites pass on one snapshot**  
<sub>03:45</sub>

544 counted tests passed on one source snapshot. The source moved on afterwards, so this is not a receipt for later code.

#### M-16

**Clicks on Xcode's scrollbar change nothing**  
<sub>06:12 / r56</sub>

All four mouse events were delivered, yet not one pixel changed. The click was not shown working on Xcode yet.

Related: [BUG-07](issues.md#bug-07)

#### M-17

**First click that changes an Xcode frame**  
<sub>07:40 / r58</sub>

A double click on the license text selected one word with AppKit's highlight: 536 pixels changed, all around the word. Run restored from its own checkpoint. No button pressed.

Related: [BUG-07](issues.md#bug-07)

#### M-18

**License accepted through Apple's own command-line tool**

After the owner decided to accept, Apple's xcodebuild -license accept wrote the acceptance file in a small run. The team wrote nothing by hand.

#### M-19

**Import Settings drawn by Apple's renderer**  
<sub>13:55 / r69</sub>

Replaying r69's commits through the renderer drew the first-launch Import Settings window with its animated spinner. Buttons were text only.

<img src="images/IMG-09.png" alt="Import Settings, captured from AppKit" width="480">

<sub>IMG-09: First-launch page: gear icon, "Import Settings", "Checking for saved settings…" with a spinner, Skip in black and a pale Import Settings button. AppKit capture bitmap, not the live renderer.</sub>

<img src="images/IMG-10.png" alt="Import Settings, drawn by Apple's renderer" width="480">

<sub>IMG-10: The same page with rounded window corners. Skip and Import Settings are grey text with no button shapes. Replay of saved commits, not a live run. No button shapes.</sub>

Related: [BUG-09](issues.md#bug-09), [BUG-30](issues.md#bug-30)

#### M-20

**Real button shape, then a click on Skip moves Xcode on**  
<sub>14:34 / r70</sub>

The Import Settings button gained its rounded shape. One click on Skip moved Xcode to its Components page. Skip itself still had no visible shape.

<img src="images/IMG-11.png" alt="First real button shape" width="480">

<sub>IMG-11: Import Settings page; the Import Settings button now has a faint rounded outline. Skip is grey text. One button only; Skip has no bezel. Older (non-glass) design.</sub>

<img src="images/IMG-12.png" alt="Components page after Skip" width="480">

<sub>IMG-12: "Components": macOS 27.2 built in, iOS 27.2 switched on, watchOS, tvOS, visionOS off, blue "Download & Install". Download & Install was not clicked by the team.</sub>

Related: [BUG-09](issues.md#bug-09)

#### M-21

**Setup pages clicked through: iOS off, Continue, Never**  
<sub>15:18 / r70</sub>

The iOS download toggle was turned off (nothing downloaded), Continue pressed, and External Agent Access answered Never. Xcode carried on with first-launch work.

<img src="images/IMG-13.png" alt="iOS download switched off" width="480">

<sub>IMG-13: Components page with every platform off; the button now reads Continue. Identical bytes were saved again after Continue was clicked, before the next page drew.</sub>

<img src="images/IMG-14.png" alt="External Agent Access page" width="480">

<sub>IMG-14: "External Agent Access" with Always selected by default, While Xcode is Open, Never; Learn More and Continue. </sub>

<img src="images/IMG-15.png" alt="External Agent Access set to Never" width="480">

<sub>IMG-15: Same page with Never selected. </sub>

Related: [BUG-29](issues.md#bug-29)

#### M-22

**Xcode aborts on a missing AVKit image**  
<sub>18:09 / r71</sub>

r71 went further than any run, then stopped on an uncaught exception: a layout multiplier was NaN, strongly inferred to come from an image AVKit could not load. Earlier that run, someone clicked by hand in the viewer (inferred to be the owner).

<img src="images/IMG-16.png" alt="Same page on r71, chosen by hand" width="480">

<sub>IMG-16: External Agent Access with "While Xcode is Open" selected. r71 later aborted on the AVKit crash. An identical file appears in r72's tracking folder with an earlier timestamp; the reason is not recorded.</sub>

Related: [BUG-10](issues.md#bug-10)

#### M-23

**Xcode's welcome window**  
<sub>19:03 / r72</sub>

With the AVKit files copied, r72 passed r71's crash and drew the welcome window: Xcode, Version 27.2, Open, Clone and New Project. About 45 minutes from start. Icon is a placeholder; a second window (What's New) stayed white.

<img src="images/IMG-17.png" alt="Xcode welcome window" width="480">

<sub>IMG-17: Close button, dashed placeholder icon, "Xcode", "Version 27.2", buttons Open…, Clone…, New Project with a blue drop-down, and an empty recent-projects area. Placeholder icon; older design; about 45 minutes after start.</sub>

<img src="images/IMG-18.png" alt="What's New window, white" width="480">

<sub>IMG-18: A 460×617 window that is entirely white apart from its rounded corners. Later superseded: r85 drew the content.</sub>

Related: [BUG-10](issues.md#bug-10), [BUG-12](issues.md#bug-12), [BUG-17](issues.md#bug-17), [BUG-21](issues.md#bug-21), [BUG-08](issues.md#bug-08)

#### M-24

**Xcode's main workspace window, empty**  
<sub>23:44 / r73</sub>

Choose Template… from the New Project menu opened an untitled workspace: traffic lights, navigator, toolbar and a "No Selection" editor. No project. The run had been restored once from a checkpoint after a memory stop.

<img src="images/IMG-19.png" alt="New Project menu" width="480">

<sub>IMG-19: Light grey canvas with a menu in the lower left: App, Command Line Tool, Package…, Playground, and Choose Template… highlighted. The menu's own window drawn alone; its position on a real screen is not modelled.</sub>

<img src="images/IMG-20.png" alt="Workspace window, empty" width="480">

<sub>IMG-20: 1280×776: red/yellow/green traffic lights, toolbar, navigator tab icons on the left, a large white editor area, grey band along the bottom. No project. Grey areas are unresolved backdrop layers. Run had been restored once from a checkpoint.</sub>

Related: [BUG-11](issues.md#bug-11), [BUG-13](issues.md#bug-13), [BUG-14](issues.md#bug-14), [BUG-27](issues.md#bug-27)

#### M-25

**Project template chooser**  
<sub>23:59 / r73</sub>

The chooser listed Xcode's real templates. Sheet and workspace were drawn on separate canvases, and the runtime's window server never saw the sheet ordered in.

<img src="images/IMG-21.png" alt="Workspace dimmed behind the sheet" width="480">

<sub>IMG-21: The same workspace, dimmed grey, close button greyed. Drawn on its own canvas; the sheet is a separate picture.</sub>

<img src="images/IMG-22.png" alt="Project template chooser" width="480">

<sub>IMG-22: "Choose a template for your new project:" with tabs Multiplatform, iOS, macOS, watchOS, tvOS, visionOS, DriverKit, Other; App selected; Document App, Foveated Streaming App, Game, Audio Unit Extension App, Safari Extension App, Framework; Cancel, Previous (disabled), Next. Sheet drawn alone; not composited with the workspace.</sub>

Related: [BUG-14](issues.md#bug-14)

### 2026-11-06

#### M-26

**A click on Next reaches the project options form**  
<sub>00:06 / r73</sub>

One delivered click on Next opened "Choose options for your new project". A product name and organization identifier were then typed with real key events.

<img src="images/IMG-23.png" alt="Project options form" width="480">

<sub>IMG-23: "Choose options for your new project:" with empty Product Name, Team (Add account…), Organization Identifier, Bundle Identifier placeholder, Testing System and Storage set to None; Next disabled. </sub>

<img src="images/IMG-24.png" alt="Name typed: HelloXcode" width="480">

<sub>IMG-24: Product Name "HelloXcode" with a text cursor; Bundle Identifier updates to com.yourcompany.HelloXcode. </sub>

<img src="images/IMG-25.png" alt="Final name and identifier" width="480">

<sub>IMG-25: Product Name "preinfection made THIS", Organization Identifier com.example, Bundle Identifier com.example.preinfection-made-THIS; Next enabled. </sub>

Related: [BUG-14](issues.md#bug-14)

#### M-27

**Save step fails: "Unable to create an open panel"**  
<sub>00:25 / r73</sub>

Xcode tried to use macOS's separate save-panel service, which does not run here, and showed its own error. No project was created. The next run used a real AppKit setting to ask for the in-process panel.

<img src="images/IMG-26.png" alt=""Unable to create an open panel"" width="480">

<sub>IMG-26: Small alert with a placeholder icon: "Unable to create an open panel. Try your operation again. If that fails, quit and relaunch the application and try again." and an OK button. </sub>

Related: [BUG-15](issues.md#bug-15)

#### M-28

**The in-process save panel crashes on a file lookup**  
<sub>r74, r75</sub>

Two runs crashed with a NULL read inside Finder code. Both causes were measured: the runtime under-reported which file attributes it supports. Fixed for later runs.

Related: [BUG-16](issues.md#bug-16)

#### M-29

**The save panel appears, with Create disabled**  
<sub>10:54 / r76</sub>

r76 passed the lookup crash and drew the local save panel. Create was grey, the sidebar empty and folders stuck on "Loading…" for about 3 hours.

<img src="images/IMG-28.png" alt="Project form complete (r76)" width="480">

<sub>IMG-28: Product Name "preinfection made THIS", Organization Identifier com.example with cursor, Next enabled. </sub>

<img src="images/IMG-29.png" alt="Save panel, first picture" width="480">

<sub>IMG-29: 880×448 panel: Back/Forward, View buttons, location "Documents", Search, three empty columns, New Folder (grey), Show Options, Cancel, Create (grey). Create disabled; sidebar and columns empty.</sub>

<img src="images/IMG-30.png" alt="Save panel with folders, still loading" width="480">

<sub>IMG-30: Columns list Documents (selected), Downloads, Library; a "Loading…" badge; first column cut off at the grey sidebar edge; Create grey; spinner next to Show Options. Sidebar empty; loading never finished on this run.</sub>

<img src="images/IMG-31.png" alt="Save panel 2.5 hours later" width="480">

<sub>IMG-31: Nearly the same picture as at 11:00: "Loading…" badge and grey Create. </sub>

Related: [BUG-17](issues.md#bug-17), [BUG-18](issues.md#bug-18), [BUG-19](issues.md#bug-19), [BUG-20](issues.md#bug-20)

#### M-30

**Two runs ended by bugs the real services exposed**  
<sub>r77, r78</sub>

In r77 the first launched helper died at once (a module loaded twice). In r78 a click sat unread because a new idle path never polled input. Both fixed with tests. A fix for the disabled Create button was written but not shown working.

Related: [BUG-20](issues.md#bug-20), [BUG-23](issues.md#bug-23), [BUG-24](issues.md#bug-24), [BUG-31](issues.md#bug-31)

#### M-31

**r79 reaches the project form again; its end is not explained**  
<sub>18:27 / r79</sub>

r79 drew the project options form with a name filled in (rendered later from its saved commits). The run then ended after about 2.4 hours with exit code 1. No trace or report explains why.

<img src="images/IMG-32.png" alt="r79 project form, dimmed" width="480">

<sub>IMG-32: Project options form dimmed grey: Product Name "preinfection", Organization Identifier com.example.preinfection; bottom buttons Cancel, Previous and a greyed Finish. Rendered from r79's saved commits; the file is dated 10 Nov. Why the form is dimmed and shows Finish is not recorded.</sub>

### 2026-11-09

#### M-32

**Fast-memory switch roughly halves the waits**  
<sub>23:05 / r80</sub>

First window in 410 s (about 800 s before). First Skip click 21.4 s to a drawing commit (34 to 94 s before). Repeated clicks 1.8 to 3.1 s to the screen.

Related: [BUG-25](issues.md#bug-25)

#### M-33

**Patched emulator engine: repeated clicks under 1.5 s**  
<sub>23:42 / r81</sub>

With the owner's approval, a patched Unicorn build was used. First window at 363 s; repeated clicks 0.3 to 0.9 s to commit and 0.6 to 1.4 s to the screen. PyPy and the Dynarmic engine were tried and parked.

<img src="images/IMG-33.png" alt="Components after Skip in fast mode" width="480">

<sub>IMG-33: Components page, iOS on, Download & Install. Timings are in the records, not in the picture.</sub>

<img src="images/IMG-40.png" alt="Components toggled off in fast mode" width="480">

<sub>IMG-40: "Components" page with macOS 27.2 Built-in, iOS, watchOS, tvOS and visionOS switched off, and a blue rounded Continue button. Click timings come from the run log, not the picture.</sub>

Related: [BUG-25](issues.md#bug-25)

### 2026-11-10

#### M-34

**Snapshot restore half works**  
<sub>00:27 / r82</sub>

A frozen copy woke in about a second and the renderer re-attached, but the helper services died with the old run and old drawing files mixed in.

<img src="images/IMG-34.png" alt="Restored snapshot" width="480">

<sub>IMG-34: Import Settings page with Skip and a filled Import Settings button. Helper services died with the old run; not usable.</sub>

Related: [BUG-26](issues.md#bug-26)

#### M-35

**Runs ended by low memory and by closing an alert**  
<sub>r83, r84, r85</sub>

r83 and r84 were killed when Windows ran low on memory. In r85 the What's New window drew its content for the first time, but closing the "Unable to load simulator devices" alert blanked the welcome window and stopped clicks for the rest of the run.

<img src="images/IMG-41.png" alt="What's New window, still white on r84" width="480">

<sub>IMG-41: A 460×617 rounded white rectangle for window 6, with no text or controls drawn. Superseded on the next run (r85).</sub>

<img src="images/IMG-42.png" alt="Simulator devices alert on r84" width="480">

<sub>IMG-42: 453×162 alert: placeholder icon, "Unable to load simulator devices.", CoreSimulator version message, and outlined Show Details and OK buttons. Drawn on its own canvas, separate from the welcome window.</sub>

<img src="images/IMG-35.png" alt="Welcome window with "No Recent Projects"" width="480">

<sub>IMG-35: Welcome window as on r72, now with "No Recent Projects" in the list area. r84 was later killed by low memory.</sub>

<img src="images/IMG-43.png" alt="Simulator alert canvas after OK" width="480">

<sub>IMG-43: A plain light-grey 453×162 rectangle in the alert window's frame output after OK was clicked. On r85, dismissing this alert also blanked the welcome window and stopped later clicks.</sub>

<img src="images/IMG-36.png" alt="What's New, with content" width="480">

<sub>IMG-36: "What's New in Xcode": Agentic Coding, Device Hub, Themes, a "See Xcode 27 in action." card, Release Notes and Continue. Clicks on Continue did not act on this run.</sub>

<img src="images/IMG-37.png" alt="Welcome window blank after closing the alert" width="480">

<sub>IMG-37: A plain light grey 480×628 canvas where the welcome window was. An identical blank frame was also saved on r84.</sub>

Related: [BUG-12](issues.md#bug-12), [BUG-21](issues.md#bug-21), [BUG-27](issues.md#bug-27)

#### M-36

**Xcode crashes inside Swift reference counting**  
<sub>02:07 / r86</sub>

About 4 minutes in, an invalid memory read inside Swift code ended the run. Seen once; cause unknown.

<img src="images/IMG-44.png" alt="Import Settings before the r86 crash" width="480">

<sub>IMG-44: "Import Settings" with spinner, Skip inside a light-grey capsule bezel on the left, and Import Settings in a grey rounded bezel on the right. r86 crashed about four minutes in inside Swift reference counting.</sub>

Related: [BUG-28](issues.md#bug-28)

#### M-37

**Latest run: back to the New Project menu, then lost**  
<sub>02:21 / r87</sub>

Setup, What's New and the welcome window came up; New Project opened its menu and Choose Template… was picked. About a minute later the run's helpers were killed for low memory and Xcode died with no trace. This is the last recorded Xcode run.

<img src="images/IMG-45.png" alt="External Agent Access set to Never on r87" width="480">

<sub>IMG-45: "External Agent Access" with Never selected and a blue rounded Continue button. </sub>

<img src="images/IMG-38.png" alt="Welcome window on the last recorded run" width="480">

<sub>IMG-38: Welcome window: placeholder icon, Xcode, Version 27.2, Open…, Clone…, New Project. The run died about a minute after Choose Template… was picked.</sub>

<img src="images/IMG-46.png" alt="Welcome window with New Project active (r87)" width="480">

<sub>IMG-46: Welcome window after New Project was clicked and Up and Return were sent; the New Project button shows a darker pressed fill than in IMG-38. The drop-down menu itself is a separate window and is not composited here; the run died about a minute later.</sub>

Related: [BUG-27](issues.md#bug-27)

### 2026-11-18

#### M-38

**Runtime and rendering work integrated**

The overnight work came together in one branch. All 23 standalone C and Objective-C components compiled and passed their test programs, and 44 Windows unit checks passed. The emulator, translation cache, shader and Metal suites also passed.

### 2026-11-26

#### M-39

**A fresh Xcode launch draws its agreement window**

With the default appearance and a fresh guest home, Xcode created its first window at about 3m 27s. The first drawable Core Animation transaction arrived at about 4m 04s. Apple's renderer produced a 480 × 632 frame, and an offscreen Windows GDI copy matched its pixels.

#### M-40

**Saved Xcode frames replay faster and reach Windows over localhost**

After a WSL restart, stale scheduling timestamps held up saved transactions. Rebasing those timestamps in replay brought the three measured publication intervals down from 581 to 659 ms to 48 to 61 ms, with all four frame hashes matching. In a separate frame handoff check, localhost delivered capture bytes in about 2.1 ms median, versus 22.28 ms through the shared folder. The handoff check ended before display scanout.

#### M-41

**Apple's Liquid Glass fixture draws on Intel Iris Xe**

An experimental Metal-to-Vulkan bridge ran Apple's QuartzCore renderer on the Intel Iris Xe. A 320 × 228 AppKit test window showed its Glass shape over a changing backdrop. The Iris Xe run published 122 changing fixture frames, with a median post-warmup interval of 65.12 ms.

<img src="images/IMG-47.png" alt="Native Liquid Glass fixture on Intel Iris Xe" width="480">

<sub>IMG-47: A translucent cyan rounded rectangle over a blue backdrop in the AppKit test window. Captured QuartzCore replay of an AppKit fixture. The still image shows one frame.</sub>

<img src="images/IMG-53.png" alt="Blue backdrop in the software Glass fixture replay" width="480">

<sub>IMG-53: An AppKit test window filled with blue below its grey title strip. AppKit fixture replay using QuartzCore's software callbacks.</sub>

<img src="images/IMG-54.png" alt="Red backdrop in the software Glass fixture replay" width="480">

<sub>IMG-54: The next saved AppKit test frame has a red backdrop and the same grey title strip. AppKit fixture replay using QuartzCore's software callbacks.</sub>

Related: [BUG-11](issues.md#bug-11)

#### M-42

**Xcode's agreement window renders through the GPU bridge**

QuartzCore ran Apple's Glass shaders on the captured Xcode 27.2 window. An offscreen Windows GDI copy verified the streamed frame's RGB pixels. A later replay recovered the Save, Disagree and Agree labels in the Glass buttons. The application icon was still absent. Of the three measured publication intervals, two repeated the prior pixels and the changed frame took 409.47 ms.

Related: [BUG-11](issues.md#bug-11)

#### M-43

**The first scroll test ends without a new Xcode transaction**

In the first live scroll test, WindowServer delivered 120 wheel events, five Page Down presses and releases, and a click over the agreement text. The transaction count stayed at 13. A later run progressed past that point.

Related: [BUG-32](issues.md#bug-32)

#### M-44

**A plain-colour fixture meets the 60 Hz publication budget**

All 609 measured intervals of the changing 320 × 228 CALayer fixture stayed below 16.67 ms. The median was 6.76 ms and the worst was 15.90 ms. The test measured Linux frame publication in the software replay path, before Windows presentation.

### 2026-11-17

#### M-45

**More Xcode runs record input-to-redraw delays**  
<sub>r88 to r90</sub>

Three runs captured first paint and window settling. First clicks took 1.57, 35.73 and 47.18 seconds to reach the next commit. Later toggles on r89 and r90 took about 0.63 to 0.94 seconds.

#### M-46

**Input delivery moves to filesystem notifications**

A focused ARM64 guest test combined event-driven input with preloaded framework symbols. Viewer-to-kernel delivery averaged about 2 ms over eight clicks, down from 1.73 s in that test's baseline. The measurement ended at kernel delivery, before an app redraw.

#### M-47

**Memory mapping speeds up and Dynarmic is tested**

Caching memory-region lookups cut a focused ARM64 runtime workload from 42.81 s to 6.01 s median. In separate tight loops Dynarmic beat the fast Unicorn setup by 1.47 times on integer work and 2.68 times on memory work. The Xcode runtime still uses Unicorn.

### 2026-11-18

#### M-48

**Project files survive on disk after the template workflow**  
<sub>r91</sub>

The r91 run left two Swift files, a starter asset catalogue and an Xcode project bundle in its guest home. The saved screenshot shows Import Settings. The later workspace render was blank, so the visible editor and a successful project build are still unverified.

<img src="images/IMG-50.png" alt="Import Settings in the r88 to r91 captures" width="480">

<sub>IMG-50: Xcode's Import Settings page with the blue gear, saved-settings spinner and Skip button. This frame is from first-launch setup. It does not show the project or workspace.</sub>

Related: [BUG-20](issues.md#bug-20)

#### M-49

**More Apple shaders pass offline translation**

At least one sampled shader passed from each of the 29 non-empty Apple Metal libraries in the test corpus. In total, 474 of 561 sampled shaders passed SPIR-V validation and Vulkan shader-module creation. These are shader conversion checks.

### 2026-11-26

#### M-50

**Software compositing and viewer frame pickup improve**

The fallback compositor samples only the visible area before blending. A focused 4K-to-640 × 360 input-layer test fell from 104.10 ms to 17.10 ms with matching output. The viewer handles messages independently of frame polling.

#### M-51

**The native frame path does less work between commits**

The runtime budgets no-access virtual reservations separately, fixing an allocator stop during fresh startup. The companion stages verified commit packets in memory and measures each frame phase. With the in-memory feed, the Xcode replay reproduced all four frame hashes.

#### M-52

**The compositor keeps the first image attachment in inline commits**

The fallback render path dropped the first out-of-line descriptor even when the transaction stream was already inline. The patch distinguishes the two forms so it retains image attachments in their original order. The project reported 31 focused tests passing.

#### M-53

**A later scroll test produces new Xcode transactions**  
<sub>23:24</sub>

After input initialization, a five-second test queued 300 wheel events. Xcode’s transaction counter advanced from 253 to 558. The Metal follower published 61 frames for commits in that range. All 61 had identical pixels, with a median publication interval of 78.26 ms. Sustained changing frames remain unverified.

Related: [BUG-32](issues.md#bug-32)

## Later work, 27 to 29 November

These entries come from the project notes rather than the archive records, and each number is the one measured at the time.

**28 Nov: Unicorn backed up and a Dynarmic backend added**

A Unicorn 2.1.4 ABI compatible libunicorn.so.2 built on Dynarmic (wsl/dynarmic_unicorn), selected with LIBUNICORN_PATH while Unicorn stays the default. Atomics differential test: 544/544 match the architecture (Unicorn got 492; its signed min/max and 64-bit CASP are wrong). A saved replay gave 20/20 identical frame hashes. Real Xcode A/B: startup 147 s against 192.5 s, 470 commits in an 11.7 s scroll against 5, input delivery 4.2 ms against 157 ms.

**28 Nov: Native selector and dyld fast path**

With the native selector path and the TCG dyld path on Dynarmic, startup dropped to 82 s and Python calls from 586k to 158k. Test suite: 59/83 on Dynarmic against 60 on Unicorn (the two gaps are expected).

**28 Nov: Live run 35, source on Dynarmic**

371 frames (240 distinct) against 198 (158) for the Unicorn run 33; median Windows interval 66.8 ms against 100.2 ms.

**29 Nov: Asynchronous presentation**

Run 37: render time 42.6 ms down to 24.8 ms, 18 intervals at or under 16.67 ms.

**29 Nov: Idle render skip and native TLV**

Skipping renders with empty Core Animation damage cut replay renders from 199 to 67. Run 45 (all Dynarmic, async present, idle skip, native TLV, 60 Hz input): median interval 50.4 ms, about 20 FPS, 517 frames with 306 distinct.

**29 Nov: Hook index, register batching, kqueue port registry**

Run 50: best 10 seconds held 244 presented frames, 213 distinct, which is 21.3 changing frames per second (run 48: 15.5). Whole run 667 frames, 410 distinct, median gap 49.6 ms. Suite 59/83 and the 602/602 differential test unchanged.

**29 Nov: Latency and CPU profile**

Input reaches the guest in about 3.5 ms. Xcode to commit 17.5 ms, render 23.4 ms, about 60 to 70 ms in total. The Xcode process spends 48.7% in the Python kernel and about 31% in JIT guest code. An optional Cython build of the kernel cuts main thread CPU per commit by 14% (13.86 to 11.98 ms) and passes the same 59/83 suite.

**29 Nov: Where the limit is**

Without the renderer, Xcode makes about 65 window commits per second during a 60 Hz scroll (86 per second with the nominal refresh page). In live runs on the 4-core laptop it makes about 30 per second at full CPU on one core, and about 60% of those change pixels, so the window shows 17 to 21 distinct frames per second. Reaching 60 needs native IPC and Metal paths or less CPU contention, not more Python tuning.

