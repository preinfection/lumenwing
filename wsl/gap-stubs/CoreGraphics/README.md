# CoreGraphics.framework Gap Stubs (`wsl/gap-stubs/CoreGraphics`)

Stateful C additions library for `CoreGraphics.framework` resolving missing and stub-only symbols imported across Xcode 27.2's Mach-O bundle (`Contents/{MacOS,Frameworks,SharedFrameworks,SystemFrameworks,PlugIns,Library,XPCServices}`).

## Build & Test

```bash
make test
```

Set `MACRUN_CG_LOG=1` at runtime (or call `CGStubSetLoggingEnabled(true)`) to emit structured `[CoreGraphics-gap]` diagnostics to `stderr`.
