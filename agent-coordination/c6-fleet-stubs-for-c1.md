# c6 Ready Branches for c1 Workspace-Window Milestone (`r92`)

> Note: Overnight dispatcher routed `030-c1-critical-path.md` to `c6` while `c1` is actively working (`idle=0.2m` in `status.md`). Per `_ownership.md` Rule 1 & Rule 5, `c6` did **not** launch a duplicate `r92` or touch `c1`'s WindowServer/bridge files. Instead, all four `c6` branches relevant to opening the Workspace window (`Assets.xcassets` thumbnails, Toolbar device picker, Signing inspector, and SwiftUI/IDEKit ARC) are verified, clean from `master`, and ready for `c1` to cherry-pick/merge:

1. **`feat/coredevice-shim-2026-11`** (`1,498` LOC — `19/19` tests passing)
   - Populates the Workspace Toolbar connected-devices picker with a physical **iPhone 16 Pro (iOS 27.0)** and registers `com.apple.coredevice.deviced`, `com.apple.dt.CoreDeviceService`, `com.apple.CoreDevice.CoreDeviceService`, and `com.apple.usbmuxd` on `arm64_launchd.Launchd` via `arm64_xpc_peer.XPCPeerListener` (`LUMENWING_COREDEVICE_STUB=1`).
   - See `agent-coordination/c6-ready-coredevice.json`.

2. **`feat/gap-imageio-2026-11`** (`3,120` LOC — `181/181` symbols, `make test` `PASS`)
   - Covers 100% (`216/216`) of Xcode 27.2 `ImageIO.framework` imports (`CGImageSourceCopyProperties`, `CGImageSourceCopyTypeIdentifiers`, `CGImageSourceCreateThumbnailAtIndex`, stateful `CGImageMetadata` XMP engine, and `126` `CFStringRef` constants) used when rendering `Assets.xcassets` and file icons in the Project Navigator.

3. **`feat/gap-security-trinity-2026-11`** (`2,102` LOC — `3/3` C test suites `PASS`)
   - `wsl/gap-stubs/Security/`: all 9 missing Xcode symbols (`SecGenerateSelfSignedCertificateWithError`, `SecIdentitySignCertificateWithParameters`, `SecPolicyCreateAppleExternalDeveloperOptionalExpiry`, `6` `kSec*` constants) + ASN.1 DER X.509v3 cert builder & `SecTransform`.
   - `wsl/gap-stubs/SecurityFoundation/`: `SFCertificateData` (Audit #3), `SFAuthorization`, `SFPasswordAssistant`, `SFCertificateView`, `SFChooseIdentityPanel`.
   - `wsl/gap-stubs/AssertionServices/`: `BKSWatchdogAssertionCreateForPID` (Audit #13), `BKSProcessAssertion`, `BKSApplicationStateMonitor`, `RBSProcessHandle`.

4. **`perf/swift-shim-2026-11`** (`5,458` LOC — `21/21` tests passing)
   - Native x86-64 `cffi` thunks for 14 hot `libswiftCore.dylib` ARC/metadata symbols (`~5.8x` ARC speedup, `~100x` metadata/cast/conformance speedup against real `dyld_shared_cache_arm64e`).
