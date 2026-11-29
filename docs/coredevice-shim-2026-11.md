# CoreDevice Shim & XPC Daemon Hub (`feat/coredevice-shim-2026-11`)

## Overview

Xcode 27.2 queries Apple's CoreDevice subsystem (`CoreDevice.framework`, `DVTCoreDevice`, `com.apple.coredevice.deviced`, and `com.apple.dt.CoreDeviceService`) when populating the workspace run-destination / connected-devices picker. Without a responding CoreDevice service, `libxpc` bootstrap lookups return `error = 124` (`XPC_ERROR_CONNECTION_INVALID`) and Xcode shows no physical iOS target.

This branch implements:
1. **`wsl/coredevice_shim.py`** — `DeviceToken`, `LocalDevice`, `RemoteDevice`, `DeviceHubClient`, and `DVTCoreDeviceServicesClient` covering **52 Objective-C / DVT selectors** (`OBJC_SELECTOR_MAP`) and exposing a connected, paired, trusted physical **iPhone 16 Pro** running **iOS 27.0 (`24A335`)**.
2. **`wsl/xpc_hub_stub.py`** — `CoreDeviceXPCService` and `CoreDeviceXPCHub` serving `com.apple.coredevice.deviced`, `com.apple.dt.CoreDeviceService`, `com.apple.CoreDevice.CoreDeviceService`, and `com.apple.usbmuxd` both in pure Python and over `Lumenwing`'s live Mach/XPC v5 binary wire protocol (`arm64_xpc_peer.XPCPeerListener` + `arm64_launchd.Launchd` auto-registration without modifying `wsl/arm64_launchd.py`).
3. **`wsl/stub_flags.py`** — sets `LUMENWING_COREDEVICE_STUB = 1` (overrideable via `LUMENWING_COREDEVICE_STUB=0` in the environment).
4. **`wsl/arm64_thunks_init.py`** — one-line auto-registration import (`import coredevice_shim`).

## Mock Physical Device Fixture

| Property | Value |
|---|---|
| Marketing / Device Name | `iPhone 16 Pro` |
| Product Type / Hardware Model | `iPhone17,1` / `D93AP` |
| UDID | `00008130-001615562E08801E` |
| CoreDevice UUID | `8D3A16B0-27B2-4F90-9A16-001615562E08` |
| OS / Build Version | `iOS 27.0` (`24A335`) |
| CPU Architecture | `arm64e` (`["arm64e", "arm64"]`) |
| Platform Identifier | `com.apple.platform.iphoneos` |
| State | `connected=True`, `trusted=True`, `paired=True`, `developerModeStatus="enabled"`, `ddiServicesAvailable=True` |

## XPC Services & Operations Implemented

- **Services:** `com.apple.coredevice.deviced`, `com.apple.dt.CoreDeviceService`, `com.apple.CoreDevice.CoreDeviceService`, `com.apple.usbmuxd`
- **Commands:** `ping` / `handshake`, `listDevices` (`DeviceList` attached USB compatibility for `usbmuxd`), `getDeviceInfo` / `inquireDevice`, `pairDevice`, `unpairDevice`, `mountDDI`, `openTunnel`, `listApps`, `installApp`, `uninstallApp`, `launchApp`, `terminateApp`, `acquireAssertion`, `subscribeDeviceEvents`, plus graceful `error: 0` ack for unknown probe commands.

## Verification

```bash
python3 wsl/tests/coredevice-test.py
python3 wsl/tests/coredevice-xpc-test.py
```
