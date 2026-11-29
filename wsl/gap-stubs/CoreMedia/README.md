# CoreMedia.framework Gap Stubs (`wsl/gap-stubs/CoreMedia`)

Stateful, thread-safe C11 implementation of `CoreMedia.framework` (`/System/Library/Frameworks/CoreMedia.framework/Versions/A/CoreMedia`), exporting **585 / 585 (100.0%)** of all undefined `CoreMedia` symbols (`198` constants/globals + `387` functions, exported under both ELF `sym` and Mach-O `_sym` names = `1,170` symbols) extracted via `llvm-nm-18 -u -m` across all **1,825** Mach-O binaries in `/root/macrun-apps/Xcode27_2/Xcode.app` (`61` `CoreMedia`-linking binaries, compared against Darling's upstream `8 / 9086` symbols).

## Top Xcode 27.2 Consumers & Ranked Symbols

Direct consumers include `IDEKit`, `TestResultsUI`, `DTGTTimeline`, `MLModelKit`, `MLSharedKit`, `SceneKit`, `SpriteKit`, `RealityFoundation`, `CoreRE`, `VFX`, `CarPlaySimulator`, `libswiftCoreMedia.dylib`, `VideoToolbox`, `MediaToolbox`, and `CMPhoto`.

| Rank | Refs | Symbol | Subsystem |
|---:|---:|---|---|
| 1 | 16 | `_kCMTimeZero` | `CMTime` constant |
| 2–6 | 9–11 | `_CMTimeGetSeconds`, `_CMTimeMake`, `_CMTimeAdd`, `_CMTimeCompare`, `_CMTimeSubtract` | 128-bit rational `CMTime` arithmetic |
| 7–8 | 7 | `_CMTimeMakeFromDictionary`, `_CMTimeMakeWithSeconds` | `CMTime` serialization & float conversion |
| 9–19 | 5–6 | `_CMBlockBufferCreateWithMemoryBlock`, `_CMBlockBufferReplaceDataBytes`, `_CMBlockBufferGetDataLength`, `_CMBlockBufferGetDataPointer`, `_CMTimeConvertScale`, `_CMTimeRange*`, `_kCMTimeInvalid` | `CMBlockBuffer` & `CMTimeRange` |
| 20–36 | 4 | `_CMSampleBufferCreate`, `_CMSampleBufferGetDataBuffer`, `_CMSampleBufferGetFormatDescription`, `_CMSampleBufferGetImageBuffer`, `_CMSampleBufferGetNumSamples`, `_CMSampleBufferGetSampleSize`, `_CMVideoFormatDescriptionCreateFromHEVCParameterSets`, `_CMVideoFormatDescriptionGetDimensions`, `_FigSemaphore*` | `CMSampleBuffer`, `CMVideoFormatDescription` & `FigSemaphore` |

## Subsystems Implemented

- **[CoreMedia_additions.h](CoreMedia_additions.h) & [cm_internal.h](cm_internal.h):** Public SDK types (`CMTime`, `CMTimeRange`, `CMTimeMapping`, `CMTag`, `CMVideoDimensions`, `CMSampleTimingInfo`), dual ELF/Mach-O symbol alias macros, atomic diagnostic logging, and safe pointer hash-set object registry.
- **[additions.c](additions.c):**
  - All `198` constants (`5` `kCMTime*`, `kCMTimeRangeInvalid`, `3` `kCMTag*`, `14` `kFigTag*`, `gGMFigKTraceEnabled`, and `174` compile-time `CFStringRef` constants; the `8` upstream Darling constants use weak aliases to avoid duplicate-symbol collisions).
  - Overflow-safe `__int128` `CMTime*` and `CMTimeRange*` math, all `6` rounding modes, and dictionary/string serialization.
  - Stateful `CMBlockBuffer*`, `CMMemoryPool*`, `CMAttachment*` (`CMSetAttachment`, `CMGetAttachment`, `CMPropagateAttachments`), `CMFormatDescription*` / `CMVideoFormatDescription*` (HEVC/H.264 parameter sets + QuickTime `ImageDescription` parsing), `CMSampleBuffer*`, `CMSimpleQueue*`, `CMClock*` (`CLOCK_MONOTONIC`), `CMTimebase*`, `CMSync*`, `CMTag*`, `CMTagCollection*`, and `CMTaggedBufferGroup*`.
- **[cm_fig_private.c](cm_fig_private.c):**
  - Real POSIX-backed `FigSemaphore*`, `FigSimpleMutex*`, `FigReentrantMutex*`, `FigReadWriteLock*`, `FigThread*`, and `FigAtomic*`.
  - Stateful `CMBaseObject*`, `CMByteStream*` / `FigByteStream*`, `FigAtomStream*` / `FigAtomWriter*`, `FigFile*`, `FigCFDictionary*` (`41`), `FigCFArray*` (`21`), `FigCFNumber*` (`11`), `FigPriorityQueue*`, `FigRegistry*`, and `FigH264Bridge_*` / `FigHEVCBridge_*` / `FigAV1Bridge_*`.
- **[test_additions.c](test_additions.c):** Verifies stderr diagnostic logging capture, rational time/range math, block buffer & byte stream I/O, HEVC format descriptions & sample buffers, clocks/timebases/queues/tags/semaphores, and `1,170` `dlsym` lookups (`585` ELF + `585` Mach-O).

## Build, Test & Diagnostic Logging

```bash
cd wsl/gap-stubs/CoreMedia
make clean && make test
```

Set `LUMENWING_CM_LOG=1` (or `STUB_VERBOSE=1`, or call `CMStubSetLoggingEnabled(true)`) to log all stub invocations to `stderr`.
