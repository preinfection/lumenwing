# QuartzCore Gap Additions (`wsl/gap-stubs/QuartzCore`)

Self-contained C and Objective-C implementation providing **100% standalone coverage** (`288/288` unique imports) of the `QuartzCore.framework` symbols and classes referenced across all 679 host Mach-O binaries in **Xcode 27.2**, replacing both missing symbols and hollow/minimal Cocotron stubs in Darling.

## Overview

- **Exported Dynamic Symbols (`QuartzCore_additions.so`):** `1,299` defined dynamic symbols (`166` C runtime/math/render functions, `145+` string & struct constants, and **42** stateful Objective-C classes).
- **C Subsystems (`additions.c`, `QuartzCore_additions.h`):**
  - Monotonic media clock (`CACurrentMediaTime`).
  - Full public `CATransform3D` value API (`CATransform3DIdentity`, `IsIdentity`, `EqualToTransform`, `MakeTranslation`, `MakeScale`, `MakeRotation`, `Translate`, `Scale`, `Rotate`, `Concat`, exact 4x4 cofactor `CATransform3DInvert`, and `QCAffineTransform` 2D bridge) alongside private pointer-based `CATransform3D*_` helpers.
  - Thread-safe 4,096-entry bidirectional string-atom interning (`CAInternAtom`, `CAAtomGetString`).
  - 5x4 Porter-Duff `CAColorMatrix` construction & concatenation and `CAFrameRateRange`.
  - Pixel-allocated `CABackingStore` & `CAMachPort` lifecycle.
  - Ring-buffered `CAImageQueue` with buffer registration, timestamp range consumption, collection, and eviction release callbacks.
  - Refcounted `CARenderContext`, `CARenderServer`, `CARenderUpdate`, `CARenderOGLContext`, `CARenderHitTestTree` spatial hit-testing, and `CARenderNotification` observer dispatch.
- **42 Stateful Objective-C Classes (`QuartzCore_objc.m`, `QuartzCore_objc.h`):**
  - **Core Timing, Transactions & Value Functions:** `CAMediaTimingFunction` (Newton-Raphson + bisection cubic Bezier solver), `CATransaction` (32-deep nested scope stack, completion callbacks, recursive lock), `CAValueFunction` (11 transform synthesis operators).
  - **Animation Hierarchy:** `CAAnimation`, `CAPropertyAnimation`, `CABasicAnimation` (Bezier-mapped & additive scalar interpolation), `CAKeyframeAnimation` (linear, discrete, and Catmull-Rom/TCB cubic spline evaluator), `CASpringAnimation` (closed-form underdamped, critically damped, and overdamped harmonic oscillator solver + perceptual duration/bounce parameterization), `CAAnimationGroup`, `CATransition`.
  - **Layer Hierarchy:** `CALayer` (keyed animation table & dirty display/layout passes), `CAShapeLayer` (stroke trim perimeter + non-zero winding & even-odd ray-cast polygon fill), `CAGradientLayer` (multi-stop axial, radial, and conic color interpolation), `CAReplicatorLayer` ($T^k$ instance transforms & RGBA color offsets), `CAScrollLayer` (axis-constrained scrolling), `CATiledLayer`, `CATextLayer`, `CATransformLayer` (`isOpaque == NO`, sublayer-only `hitTest:`), `CABackdropLayer`, `CAPortalLayer`, `CALayerHost`, `CAMetalLayer` + `CAMetalDrawable`, `CAOpenGLLayer`, `CAEmitterLayer` + `CAEmitterCell`.
  - ** Compositor, Display, Mesh, EDR & Remote Effects:** `CAContext`, `CARenderer`, `CADisplay`, `CADisplayLink` (selector dispatch), `CAWindowServer`, `CAFilter` (19 builtin filter types & retained KVC table), `CAPackage`, `CAStateController`, `CAEDRMetadata`, `CAMutableMeshTransform`, `CABatchHandle`, `CAStereoMetalTexture`, `CARemoteEffect`, `CARemoteEffectGroup`, `CARemoteExternalEffect`, `CARemotePropertyEffect`.

## Build & Verification

```bash
make clean && make test
```

Builds `QuartzCore_additions.so` (plus `libQuartzCore_additions.so` and `libQuartzCore_additions.dylib` for `apply-darling-additions.sh` / `tests/run.mjs` compatibility) and executes `test_additions` (`22` test suites, `411` assertions).
