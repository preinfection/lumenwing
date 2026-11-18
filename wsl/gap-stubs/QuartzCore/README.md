# QuartzCore Gap Additions (`wsl/gap-stubs/QuartzCore`)

Substantive C and Objective-C implementation filling the `QuartzCore.framework` symbol and class gaps required by **Xcode 27.2** (scanned across all 678 Mach-O binaries in `Xcode.app` against Darling's `QuartzCore`).

## Overview

- **Exported Dynamic Symbols (`QuartzCore_additions.so`):** 774 defined symbols (`152` C runtime/math/render functions, `55+` string & struct constants, and **21** stateful Objective-C classes with 8–18 methods per class).
- **C Subsystems (`additions.c`, `QuartzCore_additions.h`):**
  - Thread-safe 4,096-entry bidirectional string-atom interning (`CAInternAtom`, `CAAtomGetString`).
  - 5x4 Porter-Duff `CAColorMatrix` construction & concatenation, `CAFrameRateRange`, and 4x4 `CATransform3D*_` linear algebra (translation, left/right order, scale, Rodrigues axis-angle rotation, concatenation).
  - Pixel-allocated `CABackingStore` & `CAMachPort` lifecycle.
  - Ring-buffered `CAImageQueue` with buffer registration, timestamp range consumption, collection, and eviction release callbacks.
  - Refcounted `CARenderContext`, `CARenderServer`, `CARenderUpdate`, `CARenderOGLContext`, `CARenderHitTestTree` spatial hit-testing, and `CARenderNotification` observer dispatch.
- **21 Stateful Objective-C Classes (`QuartzCore_objc.m`, `QuartzCore_objc.h`):**
  - **15 Missing Classes:** `CABackdropLayer`, `CABatchHandle`, `CADisplay`, `CADisplayLink`, `CAEDRMetadata`, `CAMutableMeshTransform`, `CAPackage`, `CAPortalLayer`, `CARemoteEffect`, `CARemoteEffectGroup`, `CARemoteExternalEffect`, `CARemotePropertyEffect`, `CAStateController`, `CAStereoMetalTexture`, `CAWindowServer`.
  - **6 Replaced Hollow Stub Classes:** `CASpringAnimation` (closed-form underdamped, critically damped, and overdamped harmonic oscillator solver + perceptual duration/bounce parameterization), `CAKeyframeAnimation` (linear, discrete, and Catmull-Rom/TCB cubic spline evaluator), `CAFilter` (19 builtin filter types, defaults, and retained KVC table), `CATextLayer` (multiline/wrapped `preferredFrameSize`), `CALayerHost` (live `CARenderContextById` resolution), and `CATransformLayer` (`QCLayer` subclass, `isOpaque == NO`, sublayer-only `hitTest:`).

## Build & Verification

```bash
make clean && make test
```

Builds `QuartzCore_additions.so` (along with `libQuartzCore_additions.so` and `libQuartzCore_additions.dylib` for `apply-darling-additions.sh` / `tests/run.mjs` compatibility) and runs `test_additions` (14 test suites, 257 assertions).
