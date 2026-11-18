# `libswiftCore.dylib` Deep Additions (`wsl/gap-stubs/libswiftCore`)

Implements all **150+ missing Xcode 27.2 `libswiftCore.dylib` symbols** (plus runtime glue across all 8 Swift subsystems: `Concurrency`, `Collections`, `String`, `SwiftUI`, `Combine`, `Foundation`, `Testing`, `Numerics`) with real, stateful C implementations.

## Build & Test

```bash
make test
```

Produces `libswiftCore_additions.so` and runs `./test_additions`. See `docs/libswiftcore-stub-2026-11.md` for full ABI design and symbol coverage report.
