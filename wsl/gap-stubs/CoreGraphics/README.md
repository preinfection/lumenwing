# CoreGraphics.framework Gap Stubs (`wsl/gap-stubs/CoreGraphics`)

Comprehensive, stateful, thread-safe C additions library for `CoreGraphics.framework`, implementing **367 exported symbols**:
- **343 / 343 (100.0%)** of all missing and stub-only `CoreGraphics` symbols imported across all **623** macOS Mach-O binaries inside Xcode 27.2 (`Contents/{MacOS,Frameworks,SharedFrameworks,SystemFrameworks,PlugIns,Library,XPCServices,OtherFrameworks}`), verified against Darling's installed `CoreGraphics` + `Onyx2D` exports.
- **24 extended non-colliding `CoreGraphics` symbols** covering macOS TCC screen-capture/event-access preflight & request APIs, `CGWindowList*` introspection & compositing, display state queries, color-space output/ICC capability checks, tagged PDF structure APIs, and `CGContextResetState`.

## Architecture & Subsystems

| File | Scope | Key Capabilities |
|---|---|---|
| `CoreGraphics_additions.h` | Public C API | Full CoreGraphics types, constants, 367 exported prototypes, telemetry controls, and standalone Linux test-bridge helpers |
| `cg_internal.h` | Internal ABI & Registry | Dual ELF + Mach-O symbol alias macros (`sym` + `_sym`), Apple Block ABI literal layout, atomic refcounted `CGObjectHeader` |
| `additions.c` | Runtime, Constants, Geometry & Color | Safe pointer hash-set registry (never dereferences unknown foreign Cocotron pointers), dynamic `CoreFoundation` `dlsym` bridge, 22 constants, affine/rect math, 64-byte bitmap row alignment, stateful `CGColorSpace` (sRGB/DisplayP3/BT.2020/HLG/PQ/Extended/Linear/Indexed/ICC v4.3), `CGColor`, `CGColorTransform` pixel conversion |
| `cg_context_gstate.c` | Context, GState, Clip, Style, Gradient & PDF | Stateful `CGContext` + foreign-pointer shadow table, 24 `CGGStateGet*` accessors, `CGRenderingState`, `CGClipStack`/`CGClip`/`CGClipMask`, `CGSoftMask`, `CGStyle`, `CGGradient` (with Apple Block iteration), `CGPattern`, `CGPDFContext` + tagged PDF, `CGMetalContextCreate`, `CGIOSurfaceContextCreate` |
| `cg_image_path_font.c` | DataProvider, Image, Path, Font & Region | Sequential & URL `CGDataProvider`, `CGImage` + PAM file writer + `CGImageProvider` + `CGImageBlockSet`, cubic-Bezier `CGPath` rounded rects + `CGPathCreateEncodedData`/`CGPathCreateWithData` binary serialization, `CGFont`/`CGGlyphBuilder`, multi-rect `CGRegion` + `shape_*` algebra |
| `cg_display_cgs_swift.c` | Display, Event, `CGS*` WindowServer & Swift Overlay | Stateful WindowServer (`CGS*`) connection, cursor, space, window, hotkey, zoom, and bounding-shape registries; TCC preflight/request grants; `CGWindowList*`; 11 Swift `CoreGraphics` overlay functions & `Mc` protocol conformance descriptors |
| `test_additions.c` | Verification Suite | 13 test suites (903 assertions), including 8-thread concurrency stress test, pipe-captured `stderr` diagnostic verification, and live `dlopen`/`dlsym` verification across all 343 Xcode Mach-O + 343 ELF symbols |

## Build & Verify

```bash
cd wsl/gap-stubs/CoreGraphics
make clean && make test
```

Enable runtime diagnostic logging to `stderr` via `MACRUN_CG_LOG=1` or `CGStubSetLoggingEnabled(true)`.
