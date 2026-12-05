# Standalone iPhone input

The Windows viewer sends contacts and physical HID keys through the run's WSL
relay. A macOS guest helper uses CoreSimulator to look up the selected device's
DTUHID digitizer service. The helper waits for an Apple XPC reply before the
relay accepts input. CoreSimulator 1174.21 ships DTUHID in its iPhone platform
overlay. The service, payload and endpoint conventions follow
[Meta's DTUHID transport](https://github.com/facebook/idb/blob/main/FBSimulatorControl/HID/SimulatorDigitizerHIDTransport.swift),
[connection](https://github.com/facebook/idb/blob/main/FBSimulatorControl/HID/SimulatorDTUHIDConnection.swift)
and [CoreSimulator XPC connector](https://github.com/facebook/idb/blob/main/FBSimulatorControl/XPC/SimulatorXPCConnection.swift).

## Build

From the checkout in WSL, build the ARM64 Mach-O against the extracted macOS SDK.

```sh
python3 tools/simulator/build-hid-client.py \
  --sdk "$SDK" --output "$BUILD/macrun-hid-client"
```

Build the x64 Windows DLL with MinGW-w64 from the same source revision. Set
`BUILD` to a directory on the Windows mount.

```sh
x86_64-w64-mingw32-g++ -std=c++17 -O2 -shared -static \
  -static-libgcc -static-libstdc++ windows/native_viewer.cpp \
  -o "$BUILD/macrun_native_viewer.dll" -ldwmapi -lbcrypt -ldxgi -lws2_32 -lgdi32
```

## Start and stop

Use the current owned boot and its committed-frame publisher. Required frame
metadata includes the source process ID in `source_epoch`, the identity
`PID:LinuxStartTicks` in `source_token`, `source_epoch_verified=true`,
`present_order_verified=true`, `device_udid`, `window_id`, `sequence`,
`source_commit`, and `display_rotation` in clockwise degrees from the natural
display. The publisher must have evidence for commit ordering. A read-only
IOSurface buffer observer cannot supply this evidence.

Run the relay in WSL with fresh descriptor and audit paths. Make the viewer
descriptor readable by the Windows client in an account-private directory.
On a Windows mount without POSIX metadata, the descriptor inherits the
directory's Windows access rules. Use a directory with an account-private ACL.

```sh
python3 wsl/arm64_simulator_input.py --run "$RUN" \
  --device-udid "$DEVICE_UDID" --window "$DISPLAY_ID" \
  --descriptor "$INPUT_DESCRIPTOR" --helper-args "$RUN/hid-helper-args.json" \
  --audit-log "$RUN/hid-audit.jsonl"
```

The relay finds the single live renderer in the run's verified process group.
Pass both `--source-pid` and `--source-start-ticks` when pinning a particular
renderer. Use `--startup-seconds 3600` when starting the relay early in a long
boot.

The launcher must start the helper as an owned guest child in the same
bootstrap world as the booted simctl and CoreSimulatorService. Preserve the
boot's HOME, developer directory, library roots and process-group membership.
The relay publishes `socket`, `relay_pid`, and `device_udid` in the helper
argument file until the helper authenticates. The helper takes
`GUEST_SOCKET RELAY_PID DEVELOPER_DIR DEVICE_UDID` in that order. Wait until
BackBoard has a real display before opening the viewer. The relay exposes the
Windows endpoint after the helper joins, and verifies the daemon on the first
viewer connection. Launcher support to start this child in the owned boot is a
pending integration step.

Open the viewer on Windows using the descriptors from this run.

```powershell
python windows/native_viewer.py --library $ViewerDll `
  --stream-descriptor $FrameDescriptor --simulator-input-descriptor $InputDescriptor `
  --presentation-log $PresentationLog --input-log $InputLog `
  --snapshot-directory $ScreenshotDirectory
```

Click or touch the display to tap. Drag to swipe, or use the mouse wheel in
scrollable views. Focus the window to type, using the guest's keyboard layout.
Press **F12** for the Simulator Home action. With the ABI 7 DLL and Pillow
installed, press **F11** to save the displayed frame and its verification
metadata as a PNG and JSON pair. Closing the window drains pending release
records. Then stop the relay with Ctrl+C. Leave simulator shutdown to the owner
of the boot.

## Verify guest response

Use a genuine SpringBoard frame and keep the frame and input logs. Tap two
built-in app icons, operate an in-app control, swipe a scrollable view, type into
a text field, and return to SpringBoard. Save the resulting Apple frames with
their source sequence and record the corresponding input sequence. In the
viewer log, `collected_qpc_ns` is on the same Windows clock as the presentation
receipt. The relay's `dtuhid-liveness-reply` records an Apple daemon response.
A `relay-accepted` row records handling of a viewer event and does not attest to
its visible effect.

The local regression commands cover mapping, authentication, event ordering,
letterboxing, capture and cancellation. The Win32 test opens a labelled fixture
window and injects window-local messages.

```powershell
python tests/simulator-input-test.py
$env:LUMENWING_TEST_NATIVE_VIEWER = $ViewerDll
python tests/native-simulator-input-test.py
```
