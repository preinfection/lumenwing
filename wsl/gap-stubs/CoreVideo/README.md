# CoreVideo Gap Additions (`wsl/gap-stubs/CoreVideo`)

Self-contained C11 implementation providing **100% standalone coverage** (`86/86` unique imports) of `CoreVideo.framework` across all 679 host Mach-O binaries in **Xcode 27.2** (Audit Rank #37, Leaf Tier 0, 137 transitive Xcode binary references), replacing both missing CoreVideo symbols and Darling's `void *(void)` placeholder stubs in `src/frameworks/CoreVideo/src/stubs.c`.

## Implemented Subsystems (`199` Defined Dynamic Symbols: `110` Functions + `89` Constants)

- **Diagnostic Call Logger & Monotonic Host Clock (`additions.c`):**
  - Atomic call counter (`CVAdditionsGetLoggedCallCount`), last-function tracker, and `LUMENWING_CV_LOG=1` / `CVAdditionsSetLogStderr` trace output.
  - `CVGetCurrentHostTime`, `CVGetHostClockFrequency` (1 GHz `CLOCK_MONOTONIC`), `CVGetHostClockMinimumTimeDelta`, `kCVZeroTime`, and `kCVIndefiniteTime`.
- **Polymorphic `CVBuffer` & Selective Attachment Propagation (`additions.c`):**
  - Thread-safe refcounting (`CVBufferRetain`, `CVBufferRelease`), 32-slot attachment table (`CVBufferSetAttachment`, `GetAttachment`, `CopyAttachment`, `CopyAttachments`, `RemoveAttachment`, `RemoveAllAttachments`), and `CVBufferPropagateAttachments` honoring `kCVAttachmentMode_ShouldPropagate` vs `kCVAttachmentMode_ShouldNotPropagate`.
- **`CVImageBuffer` & `CVPixelFormatDescription` Registry (`additions.c`):**
  - Encoded dimensions, centered clean-aperture math (`CVImageBufferSetCleanAperture` / `GetCleanRect`), display dimensions, and ColorSpace resolution (`P3_D65`, `ITU_R_2020`, `ITU_R_709_2`, `sRGB`).
  - Built-in specs for 12 chunky & planar formats (`32BGRA`, `32ARGB`, `32RGBA`, `64RGBAHalf`, `L008`, `L00h`, `2C08`, `fdep`, `420v`, `420f`, `x420`, `y420`) plus custom format registration.
- **Chunky, Multi-Planar, External-Memory & IOSurface `CVPixelBuffer` (`additions.c`):**
  - 64-byte-aligned backing memory with custom stride/plane alignment, extended pixel borders, lock/unlock base-address gating, ceiling chroma subsampling for odd dimensions, external byte/planar release callbacks, and `IOSurface` wrapping.
- **Recycling `CVPixelBufferPool`, `CVMetalTextureCache` & `CVDisplayLink` (`cv_pool_metal_displaylink.c`):**
  - `CVPixelBufferPool` with pre-warming (`MinimumBufferCount`), zero-churn free-list buffer recycling, `AllocationThreshold` enforcement (`kCVReturnWouldExceedAllocationThreshold`), `Flush`, and `ScanIOSurfacesWithOptions`.
  - `CVMetalTextureCache` creating per-plane `CVMetalTextureRef` wrappers and normalized clean-aperture UV coordinates.
  - `CVDisplayLink` supporting both C output callbacks (`CVDisplayLinkSetOutputCallback`) and Clang Block ABI output handlers (`CVDisplayLinkSetOutputHandler`), pause/start/stop state validation, and bidirectional `hostTime <-> videoTime` `CVDisplayLinkTranslateTime`.

## Build & Verification

```bash
make clean && make test
```

Builds `CoreVideo_additions.so` (along with `libCoreVideo_additions.so` and `libCoreVideo_additions.dylib`) and executes `test_additions` (`12` test suites, `151` assertions).
