# CoreDevice Shim Design (2026-11)

## Design Overview
To allow Xcode 27.0 to recognize our ARM64 emulation environment as a valid target, we must implement a CoreDevice shim. This shim will provide the necessary XPC interface to spoof a physical iOS device.

## Mock Device
- **Device**: iPhone 16 Pro
- **UDID**: `00008130-001615562E08801E`
- **Name**: "MacRun-iPhone-16-Pro"
- **OS Version**: iOS 27.0
- **State**: `trusted=true`, `connected=true`

## XPC Services
- `com.apple.coredevice.deviced`
- `com.apple.dt.CoreDeviceService`

## Shim Classes
- `DVTCoreDeviceServicesClient`
- `DeviceHubClient`
- `RemoteDevice`
- `LocalDevice`
- `DeviceToken`

## Implementation Plan
1.  Implement `coredevice_shim.py` with mock device state.
2.  Implement `xpc_hub_stub.py` to handle XPC requests for mock device data.
3.  Register with `arm64_thunks_init.py`.
4.  Configure `MACRUN_COREDEVICE_STUB=1` in `wsl/stub_flags.py`.
