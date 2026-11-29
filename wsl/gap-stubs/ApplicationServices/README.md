# ApplicationServices Gap Additions (`wsl/gap-stubs/ApplicationServices`)

Self-contained C11 implementation providing **100% standalone coverage** (`48/48` unique imports) of `ApplicationServices.framework` / `HIServices` across all 679 host Mach-O binaries in **Xcode 27.2** (Audit Rank #55, Leaf Tier 0, 111 transitive Xcode binary references), replacing both missing symbols and auto-generated `puts("STUB: ...")` placeholders in Darling's `HIServices.c`.

## Implemented Subsystems

- **Diagnostic Call Logger:** Atomic call counter (`ASAdditionsGetLoggedCallCount`) and optional `LUMENWING_AS_LOG=1` stderr tracing.
- **`AXValue` Typed Boxing:** Deep-copied `CGPoint`, `CGSize`, `CGRect`, `CFRange`, and `AXError` value containers with strict `AXValueType` checking.
- **`AXUIElement` Accessibility Tree, Hit-Testing & Remote Tokens:** System-wide, application, and child elements, multi-attribute & parameterized queries, recursive `AXUIElementCopyHierarchy` snapshots, spatial `_AXUIElementCopyElementAtPositionIncludeIgnored` hit-testing, and `_AXUIElementRemoteTokenCreate` / `_AXUIElementCreateWithRemoteToken` serialization.
- **`AXObserver` Notification Dispatch & `_AXInterface` Display Preferences:** Thread-safe observer subscriptions, duplicate-registration guards, `AXNotifyElement` live callback delivery, and contrast/motion/transparency/color-differentiation state flags & notification constants.
- **Process Manager, `CoreDrag` & `UAZoom`:** `ProcessSerialNumber <-> pid_t` registration (`_RegisterApplication`, `GetProcessPID`, `_SetFrontProcessWithOptions`, `GetApplicationIsDaemon`), `CoreDragChangeBehaviors`, and `UAZoomChangeFocus`.

## Build & Verification

```bash
make clean && make test
```
