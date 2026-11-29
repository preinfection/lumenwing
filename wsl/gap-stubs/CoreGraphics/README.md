# CoreGraphics.framework Gap Stubs (`wsl/gap-stubs/CoreGraphics`)

Comprehensive, stateful, thread-safe C additions library for `CoreGraphics.framework`, implementing **478 exported symbols** (both ELF `sym` and Mach-O `_sym` aliases):
- **348 / 348 (100.0%)** of all missing and stub-only `CoreGraphics` symbols imported across all **1,197** Mach-O binaries in Xcode 27.2 (`623` in `Contents/{MacOS,Frameworks,SharedFrameworks,SystemFrameworks,PlugIns,Library,XPCServices,OtherFrameworks}` + `574` in `Contents/Developer/{usr,Library,Platforms/MacOSX.platform/Developer}`, `xcode-system-resources-27.2` including `CoreDeviceUtilities`, and `mobiledevice-27.2`), verified against Darling's installed `CoreGraphics` + `Onyx2D` exports.
- **130 extended non-colliding `CoreGraphics` symbols** covering an RPN PostScript/PDF content-stream `CGPDFScanner` & `CGPDFOperatorTable` engine, `CGDisplayStream` & `CGDisplayStreamUpdate` dirty-rect merging, Lab/Calibrated/DeviceN color spaces, HDR/EDR content headroom (`CGColor`, `CGImage`, `CGContext`), linearized/HLG/PQ color-space constructors, De Casteljau Bezier path flattening & component splitting, `CGDisplayMode` & `CFUUIDRef` display ID round-tripping, macOS TCC screen-capture/event-access grants, `CGWindowList*`, tagged PDF structure, and extended `CGS*` window-level/alpha/property/onscreen enumeration APIs.

## Architecture & Subsystems

| File | Scope | Key Capabilities |
|---|---|---|
| `CoreGraphics_additions.h` | Public C API | Full CoreGraphics types, constants, 478 exported prototypes, telemetry controls, and standalone Linux test-bridge helpers |
| `cg_internal.h` | Internal ABI & Registry | Dual ELF + Mach-O symbol alias macros (`sym` + `_sym`), Apple Block ABI literal layout, atomic refcounted `CGObjectHeader` |
| `additions.c` | Runtime, Constants, Geometry & Color | Safe pointer hash-set registry (never dereferences unknown foreign Cocotron pointers), dynamic `CoreFoundation` `dlsym` bridge, 30 constants, affine/rect math, 64-byte bitmap row alignment, stateful `CGColorSpace` (sRGB/DisplayP3/BT.2020/HLG/PQ/Extended/Linear/Indexed/ICC v4.3/Clone), `CGColor` + HDR headroom, `CGColorTransform` pixel conversion |
| `cg_context_gstate.c` | Context, GState, Clip, Style, Gradient & PDF | Stateful `CGContext` + foreign-pointer shadow table, EDR target headroom & tone-mapped image drawing, 24 `CGGStateGet*` accessors, `CGRenderingState`, `CGClipStack`/`CGClip`/`CGClipMask`, `CGSoftMask`, `CGStyle`, `CGGradient` (Apple Block iteration), `CGPattern`, `CGPDFContext` + tagged PDF + `CGPDFDocument` queries, `CGMetalContextCreate`, `CGIOSurfaceContextCreate` |
| `cg_image_path_font.c` | DataProvider, Image, Path, Font & Region | Sequential & URL `CGDataProvider`, `CGImage` + HDR headroom + PAM file writer + `CGImageProvider` + `CGImageBlockSet`, cubic-Bezier `CGPath` rounded rects + De Casteljau `CGPathCreateCopyByFlattening` + `CGPathCreateSeparateComponents` + `CGPathCreateEncodedData`/`CGPathCreateWithData`, `CGFont`/`CGGlyphBuilder`, multi-rect `CGRegion` + `shape_*` algebra |
| `cg_display_cgs_swift.c` | Display, `CGDisplayMode`, `CGDisplayStream`, `CGS*` & Swift | Stateful WindowServer (`CGS*`) connection, cursor, space, window (bounds/level/alpha/opacity/properties/shadow/onscreen lists), hotkey, zoom, and bounding-shape registries; `CGDisplayStream` & `CGDisplayStreamUpdate` merging; `CGDisplayMode` & `DisplayID <-> CFUUID` round-trip; TCC grants; `CGWindowList*`; 11 Swift `CoreGraphics` overlay functions & `Mc` protocol conformance descriptors |
| `cg_pdf_scanner.c` | PDF Content-Stream RPN Scanner & Lab/DeviceN | RPN tokenizer and operand-stack `CGPDFScanner` (`PopBoolean`, `PopInteger`, `PopNumber`, `PopName`, `PopString`, `PopArray`, `PopDictionary`, `PopStream`), `CGPDFOperatorTable`, `CGPDFContentStream`, and `CGColorSpaceCreateLab`/`CalibratedGray`/`CalibratedRGB`/`DeviceN` + TypeIDs |
| `test_additions.c` | Verification Suite | 23 test suites (997 assertions), including 8-thread concurrency stress test, pipe-captured `stderr` diagnostic verification, RPN PDF operator execution, and live `dlopen`/`dlsym` verification across all 348 Mach-O + 348 ELF symbols |

## Build & Verify

```bash
cd wsl/gap-stubs/CoreGraphics
make clean && make test
```

Enable runtime diagnostic logging to `stderr` via `LUMENWING_CG_LOG=1` or `CGStubSetLoggingEnabled(true)`.
