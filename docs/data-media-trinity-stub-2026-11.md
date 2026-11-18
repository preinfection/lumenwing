# Data, Compression & Media Trinity Stubs (`libcompression`, `libAppleArchive`, `AVFoundation`)

- **Date:** 2026-11-18
- **Agent:** `c7`
- **Branch:** `feat/gap-data-media-trinity-2026-11`
- **Target Bundle:** `/root/macrun-apps/Xcode27_2/Xcode.app` (`Xcode 27.2`, `622` bundled Mach-O binaries + `278` `Developer` / `CoreDevice` / `CoreSimulator` Mach-O binaries)
- **Owned Directories:**
  - `wsl/gap-stubs/libcompression/`
  - `wsl/gap-stubs/libAppleArchive/`
  - `wsl/gap-stubs/AVFoundation/`

---

## 1. Phase 1 — Xcode 27.2 Actual Import Extraction & Ranking

Using `llvm-otool-15 -Lv` and `llvm-nm-15 -u -m` across all `622` Mach-O binaries under `Xcode.app/Contents/{MacOS,Frameworks,SharedFrameworks,SystemFrameworks,PlugIns}` plus `278` Mach-O binaries under `Contents/Developer` and `XcodeSystemResources` (`CoreDevice`, `CoreSimulator`, `DVTDownloads`), cross-referenced against `docs/darling-gap-audit-data.json` (`analysis/darling-gap-2026-11`) and the bundled `MacOSX27.2.sdk` `.tbd` manifests:

| Target | Install Name | SDK `.tbd` Exports | Direct Bundled Refs | Transitive Xcode Refs | Unique Direct Imported Symbols | Primary Gap Classification |
|---|---|---:|---:|---:|---:|---|
| **`libcompression`** | `/usr/lib/libcompression.dylib` | `54` | `18` (`+logdump`) | `160` (`96` strong) | **`7`** (+stream/codec internals) | Buffer API lacked `LZ4`/`LZMA`/`ZLIB` encode; **all `compression_stream_*` APIs (`9×` in Xcode) were unimplemented stubs** (`7/54` impl) |
| **`libAppleArchive`** | `/usr/lib/libAppleArchive.dylib` | `232` | `1` (`DebugSymbolsDT`) + `AppleArchive.framework` (`17` Swift callers) | `106` (`94` strong) | **`232` C ABI surface** backing `DebugSymbolsDT`, `DVTDownloads`, `ba-serve`, `CoreDevice` | **Entire library missing (`0/232` impl, Rank #10 startup blocker in `xcode-roadmap.md`)** |
| **`AVFoundation`** | `/System/Library/Frameworks/AVFoundation.framework/Versions/A/AVFoundation` | `4,380` | `18` (`+7` Sim/Device) | `57` (`40` strong) | **`76`** (`30` ObjC classes, `45` constants, `1` C fn) | Darling's `AVAsset`, `AVURLAsset`, `AVAssetTrack`, `AVAssetImageGenerator`, `AVPlayer` are auto-generated `STUB:` shells (`71/4380` impl) |

---

### 1.1 `libcompression.dylib` — Ranked Xcode Imports (`18` Direct Bundled Binaries)

Direct linking Xcode binaries (`strong`): `LoggingSupportHost`, `LLDB`, `debugserver`, `SymbolicationDT`, `GPUTools`, `GPUToolsTransportXcode`, `DTXConnectionServices`, `SwiftUITracingSupportDT`, `DNTDocumentationSupport`, `GPUToolsPlatformSupport`, `SceneKit`, `CoreRE`, `RESync`, `VFX`, `GPUToolsASVC`, `GTShaderProfiler`, `GPUToolsCompatService`, `GPUToolsAgentService` (+ `Developer/usr/bin/logdump`).

| Rank | Symbol | Xcode Binary Refs | Representative Consumers |
|---:|---|---:|---|
| 1 | `_compression_decode_buffer` | **11** | `LoggingSupportHost`, `LLDB`, `GPUTools`, `DNTDocumentationSupport` |
| 2 | `_compression_encode_buffer` | **9** | `LoggingSupportHost`, `debugserver`, `GPUTools`, `DTXConnectionServices` |
| 3 | `_compression_stream_init` | **9** | `SymbolicationDT`, `GPUToolsTransportXcode`, `SwiftUITracingSupportDT` |
| 4 | `_compression_stream_process` | **9** | `SymbolicationDT`, `GPUToolsTransportXcode`, `SwiftUITracingSupportDT` |
| 5 | `_compression_stream_destroy` | **9** | `SymbolicationDT`, `GPUToolsTransportXcode`, `SwiftUITracingSupportDT` |
| 6 | `_compression_decode_scratch_buffer_size` | **6** | `LLDB`, `GPUTools`, `GPUToolsPlatformSupport` |
| 7 | `_compression_encode_scratch_buffer_size` | **6** | `debugserver`, `DTXConnectionServices`, `GPUToolsPlatformSupport` |

*(All remaining `47` symbols in `libcompression.tbd` — including `compression_stream_init_with_state_buffer`, `compression_stream_reinit`, `compression_stream_identify_algorithm`, `compression_stream_get_*_state_size`, `compression_stream_is_state_valid`, and `zero_coder_*` — are also exported so `libswiftCompression.dylib` and `libAppleArchive.dylib` link cleanly at `54/54` coverage.)*

---

### 1.2 `libAppleArchive.dylib` — Direct & Swift-Overlay Consumers (`106` Transitive Binaries)

- **Direct `LC_LOAD_DYLIB` startup blocker:** `SharedFrameworks/DebugSymbolsDT.framework/Versions/A/DebugSymbolsDT` (loaded on Xcode `main` → `libIDEApplicationLoader` → `DVTFoundation` → `SymbolicationDT` → `DebugSymbolsDT`; documented as the first hard `dlopen` failure in `docs/xcode-roadmap.md`).
- **Transitive `AppleArchive.framework` / `libswiftAppleArchive.dylib` consumers (`17` bundled + `Developer` / `CoreDevice` / `CoreSimulator`):** `DVTDownloads`, `ba-serve`, `ba-package`, `xcodeproj`, `CoreDevice` (`CoreDevice_CustomDump`, `CoreDeviceClientJSONSupport`, `SimulatorCoreDevicePlugin`), `CoreSimulator` (`simctl`, `simdiskimaged`, `SimPasteboardPlus`, `SimRenderServer`).
- **Core C primitives exercised by those callers:**
  1. Byte streams: `AAFileStreamOpenWithPath`, `AAFileStreamOpenWithFD`, `AAMemoryInputStreamOpen`, `AAMemoryOutputStreamOpen`, `AAMemoryOutputStreamCloseWithSize`, `AAByteStreamCreateWithMemoryBuffer`, `AATempFileStreamOpen`, `AACustomByteStreamOpen`, `AASharedBufferPipeOpen`, `AACompressionOutputStreamOpen`, `AADecompressionInputStreamOpen`, `AAByteStreamRead` / `Write` / `PRead` / `PWrite` / `Seek` / `Process` / `Close`.
  2. Field keys & `.aar` headers: `AAFieldKeySetCreate`, `AAFieldKeySetCreateWithString`, `AAFieldKeySetInsertKey` / `ContainsKey` / `Serialize`, `AAHeaderCreate`, `AAHeaderCreateWithPath`, `AAHeaderCreateWithEncodedData`, `AAHeaderSetField*` / `GetField*`, `AAHeaderGetEncodedData` / `Size` (`AA01` / `YAA1` wire format).
  3. Archive streams & directory extraction: `AAArchiveStreamCreate`, `AAEncodeArchiveOutputStreamOpen`, `AADecodeArchiveInputStreamOpen`, `AAExtractArchiveOutputStreamOpen`, `AAArchiveStreamWriteHeader` / `WriteBlob` / `ReadHeader` / `ReadBlob` / `WritePathList` / `Process` / `Close`, `AAPathListCreateWithDirectoryContents`, `AAEntryXATBlob*`, `AAEntryACLBlob*`, `AAEntryIndex*`, and `AEAContext*` / `AEADecryptionInputStreamOpen`.

---

### 1.3 `AVFoundation.framework` — Ranked Xcode Imports (`76` Unique Symbols Across `18` Bundled Binaries)

Direct linking Xcode binaries (`strong`): `IDEKit`, `DVTMarkup`, `DTGTTimeline`, `MLSharedKit`, `TestResultsUI`, `CarPlaySimulator`, `CarPlaySDK`, `MLModelKit`, `MLCoreKit`, `RealityFusion`, `CoreRealityIO`, `RealityFoundation`, `SceneKit`, `SpriteKit`, `CoreRE`, `VFX`, `GTTimeline`, `IDEInterfaceBuilderCocoaIntegration` (+ `simctl`, `CoreSimulatorBridge`, `SimRenderServer`, `SimulatorCoreDevicePlugin`).

| Rank | Refs | Symbol | Kind | Primary Consumers |
|---:|---:|---|---|---|
| 1 | **8** | `_AVMediaTypeVideo` | `NSString *` | `DTGTTimeline`, `TestResultsUI`, `CarPlaySimulator` |
| 2 | **7** | `_OBJC_CLASS_$_AVPlayer` | ObjC Class | `IDEKit`, `DVTMarkup`, `TestResultsUI` |
| 3 | **5** | `_AVFileTypeQuickTimeMovie` | `NSString *` | `CarPlaySimulator`, `MLModelKit`, `SceneKit` |
| 4 | **5** | `_OBJC_CLASS_$_AVAssetImageGenerator` | ObjC Class | `DTGTTimeline`, `MLSharedKit`, `TestResultsUI` |
| 5 | **5** | `_OBJC_CLASS_$_AVPlayerItem` | ObjC Class | `TestResultsUI`, `MLModelKit`, `SpriteKit` |
| 6 | **5** | `_OBJC_CLASS_$_AVURLAsset` | ObjC Class | `MLSharedKit`, `TestResultsUI`, `MLCoreKit` |
| 7 | **4** | `_AVVideoCodecKey` | `NSString *` | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 8 | **4** | `_AVVideoHeightKey` | `NSString *` | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 9 | **4** | `_AVVideoWidthKey` | `NSString *` | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 10 | **4** | `_OBJC_CLASS_$_AVAssetTrack` | ObjC Class | `DTGTTimeline`, `TestResultsUI`, `MLModelKit` |
| 11 | **4** | `_OBJC_CLASS_$_AVAssetWriter` | ObjC Class | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 12 | **4** | `_OBJC_CLASS_$_AVAssetWriterInput` | ObjC Class | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 13 | **4** | `_OBJC_CLASS_$_AVAssetWriterInputPixelBufferAdaptor` | ObjC Class | `CarPlaySimulator`, `SceneKit`, `CoreRE` |
| 14 | **3** | `_OBJC_CLASS_$_AVCaptureDeviceInput` | ObjC Class | `MLModelKit`, `SceneKit`, `VFX` |
| 15 | **3** | `_OBJC_CLASS_$_AVCaptureSession` | ObjC Class | `MLModelKit`, `SceneKit`, `VFX` |
| 16 | **3** | `_OBJC_CLASS_$_AVCaptureVideoDataOutput` | ObjC Class | `MLModelKit`, `SceneKit`, `VFX` |
| 17 | **3** | `_OBJC_CLASS_$_AVPlayerItemVideoOutput` | ObjC Class | `SceneKit`, `SpriteKit`, `VFX` |
| 18–29 | **2** | `_OBJC_CLASS_$_AVAsset`, `_OBJC_CLASS_$_AVCaptureDevice`, `_OBJC_CLASS_$_AVCaptureDeviceDiscoverySession`, `_OBJC_CLASS_$_AVMutableVideoComposition`, `_AVCaptureDeviceTypeBuiltInWideAngleCamera`, `_AVFileTypeMPEG4`, `_AVLayerVideoGravityResizeAspect`, `_AVMediaCharacteristicContainsAlphaChannel`, `_AVPlayerItemDidPlayToEndTimeNotification`, `_AVVideoCodecH264`, `_AVVideoCodecTypeHEVC`, `_AVVideoCompressionPropertiesKey` | Mixed (`4` Classes + `8` Constants) | `IDEKit`, `TestResultsUI`, `MLModelKit`, `SceneKit`, `SpriteKit`, `CoreRE`, `VFX`, `IBCocoaIntegration` |
| 30–76 | **1** | `14` ObjC classes (`AVAssetExportSession`, `AVAssetWriterInputMetadataAdaptor`, `AVCaptureConnection`, `AVCaptureInput`, `AVCaptureOutput`, `AVMutableComposition`, `AVMutableMetadataItem`, `AVMutableVideoCompositionInstruction`, `AVMutableVideoCompositionLayerInstruction`, `AVPlayerCaptionLayer`, `AVPlayerLayer`, `AVQueuePlayer`, `AVTimedMetadataGroup`, `AVVideoCompositionLayerInstruction` + base `AVMetadataItem`), `32` `NSString *` constants, and `_AVMakeRectWithAspectRatioInsideRect` | Mixed (`14` Classes + `32` Constants + `1` C fn) | `IDEKit`, `TestResultsUI`, `MLModelKit`, `RealityFoundation`, `CoreRE`, `VFX` |

---

## 2. Implementation Progress

- **Phase 1 (Import Audit & Ranking):** Complete (`622` bundled + `278` Developer/Simulator Mach-O binaries scanned).
- **Phase 2 (`wsl/gap-stubs/libcompression/`):** In progress -> see Commit 2.
- **Phase 3 (`wsl/gap-stubs/libAppleArchive/`):** Pending -> see Commit 3.
- **Phase 4 (`wsl/gap-stubs/AVFoundation/`):** Pending -> see Commit 4.
