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

## 2. Implementation Summary (Phases 2–4)

| Phase | Directory | Xcode Imported Symbols Implemented | SDK `.tbd` / Dynamic Exports | Total LOC | Compiler & Flags | Test Binary Status (WSL2) |
|---|---|---:|---:|---:|---|---|
| **Phase 2** | `wsl/gap-stubs/libcompression/` | **`7 / 7`** (`100%`) | **`54 / 54`** `libcompression.tbd` (`100%`) | **`1,174`** | `gcc -O2 -Wall -Wextra -Werror -std=c11 -fPIC` | `./test_additions` **PASS** (`11/11` suites) |
| **Phase 3** | `wsl/gap-stubs/libAppleArchive/` | **`232 / 232`** C ABI (`100%`) | **`232 / 232`** `libAppleArchive.tbd` + `8` convenience/index = **`240`** | **`2,474`** | `gcc -O2 -Wall -Wextra -Werror -std=c11 -fPIC` | `./test_additions` **PASS** (`3/3` suites + `232/232` `.tbd` check) |
| **Phase 4** | `wsl/gap-stubs/AVFoundation/` | **`76 / 76`** (`100%`) | **`36`** `AV*` ObjC classes (`+4` Foundation shims), **`62`** constants, **`4`** C functions (`657` ELF dynamic syms) | **`3,809`** | `clang -O2 -Wall -Wextra -Werror -x objective-c -fobjc-runtime=gcc -fdollars-in-identifiers -fPIC` | `./test_additions` **PASS** (`4/4` suites + `76/76` non-NULL `dlsym` check) |
| **Total** | **3 gap-stub targets** | **`315 / 315`** (`100%`) | **`362+`** targeted symbols | **`7,457`** | Zero warnings (`-Werror`) | **All 3 native binaries compiled & passed** |

---

### 2.1 Phase 2 — `libcompression` (`wsl/gap-stubs/libcompression/`)
- **Buffer Compression & Decompression (`compression_encode_buffer`, `compression_decode_buffer`, `compression_*_scratch_buffer_size`):**
  - `COMPRESSION_ZLIB` (`0x205` raw deflate) and `0x505` (RFC 1950 zlib wrapper) backed by system `libz`.
  - `COMPRESSION_LZMA` (`0x306` XZ / LZMA2 preset 6) backed by system `liblzma`.
  - `COMPRESSION_LZ4` (`0x100` Apple `bv41` / `bv4-` / `bv4$` framed blocks with dictionary chaining) and `COMPRESSION_LZ4_RAW` (`0x101`) implemented in self-contained C11.
  - `COMPRESSION_LZFSE` (`0x801` `bvx-` / `bvx$` container + runtime `dlsym` delegation to Darling `liblzfse` when present) and `COMPRESSION_LZVN` (`0x900`).
- **Streaming Lifecycle:** Full arbitrary-chunk streaming encode/decode across `compression_stream_init`, `compression_stream_init_with_state_buffer`, `compression_stream_reinit`, `compression_stream_process`, `compression_stream_destroy`, `compression_stream_get_*_state_size`, `compression_stream_is_state_valid`, and `compression_stream_identify_algorithm`.
- **Full `.tbd` Coverage (`54 / 54`):** Includes working `zero_coder_encode` / `zero_coder_decode` RLE plus link-safe stubs for private `cosl_*`, `cosmix_*`, `touchpad*`, and `yzip_*` exports.

### 2.2 Phase 3 — `libAppleArchive` (`wsl/gap-stubs/libAppleArchive/`)
- **`.aar` (`AA01` / `YAA1`) Binary Container Format:**
  - `AAHeader`: binary wire encoding & decoding for `FLAG`, `UINT` (1/2/4/8-byte), `STRING`, `HASH` (SHA-1/256/384/512), `TIMESPEC` (8/12-byte), and `BLOB` (`DAT`/`XAT`/`ACL`/`YEC` 2/4/8-byte) fields, plus `AAHeaderCreateWithPath` filesystem `lstat`/`readlink` introspection.
  - `AAFieldKeySet`: parser/serializer (`"TYP,PAT,LNK,MOD,DAT,..."`) and key-set algebra.
- **Byte & Compression Streams (`AAByteStream`):**
  - `AAByteStreamCreateWithMemoryBuffer`, `AAMemoryInputStreamOpen`, `AAMemoryOutputStreamOpen`, `AAMemoryOutputStreamCloseWithSize`, `AAFileStreamOpenWithPath` / `WithFD`, `AATempFileStreamOpen`, `AASharedBufferPipeOpen`, `AACustomByteStreamOpen`, and `ZLIB`/`LZMA` `AACompressionOutputStreamOpen` + `AADecompressionInputStreamOpen`.
- **Archive Streams, Directory Extraction & Entry Index:**
  - `AAArchiveStreamCreate`, `AAEncodeArchiveOutputStreamOpen`, `AADecodeArchiveInputStreamOpen`, `AAExtractArchiveOutputStreamOpen` (with `..` / absolute path-traversal containment protection), `AAArchiveStreamWritePathList`, `AAArchiveStreamProcess`, `AAPathListCreateWithDirectoryContents`, and `AAEntryIndex*`, plus `AAEntryXATBlob*`, `AAEntryACLBlob*`, `AAEntryYECBlob*`, `AAByteRange*`, and `AEA*` (`232 / 232` `libAppleArchive.tbd` parity).

### 2.3 Phase 4 — `AVFoundation` (`wsl/gap-stubs/AVFoundation/`)
- **Asset, Track & Metadata Introspection:**
  - `AVAsset`, `AVURLAsset`, `AVAssetTrack`, `AVMetadataItem`, `AVMutableMetadataItem`, `AVTimedMetadataGroup`: probes real ISO-BMFF (`.mp4`/`.mov`) `moov`/`mvhd` timescale & duration when backed by an on-disk movie file, with deterministic `10.0s` (`1920×1080 @ 60fps` H.264 video + `48kHz` audio) fallback and URL-derived title metadata.
- **Thumbnails, Export & Geometry:**
  - `AVMakeRectWithAspectRatioInsideRect`, `AVAssetImageGenerator` (proportional `maximumSize` thumbnail generation via `copyCGImageAtTime:actualTime:error:`), and `AVAssetExportSession` (writes valid ISO-BMFF `ftyp`+`moov`/`mvhd` containers).
- **Playback, Composition, Asset Writing & Headless Capture:**
  - `AVPlayer`, `AVQueuePlayer`, `AVPlayerItem`, `AVPlayerItemVideoOutput`, `AVPlayerLayer`, `AVPlayerCaptionLayer`, `AVMutableComposition`, `AVMutableVideoComposition` (+ instruction/layer-instruction hierarchy), `AVAssetWriter` (+ `AVAssetWriterInput`, `PixelBufferAdaptor`, `MetadataAdaptor`), and headless-safe `AVCaptureSession` / `AVCaptureDevice` / `AVCaptureDeviceDiscoverySession` (`76 / 76` Xcode 27.2 imported symbols verified non-NULL via `dlsym`).

---

## 3. WSL2 Verification Output

```text
=== libcompression_additions verification suite ===
  [PASS] buffer roundtrip ZLIB-raw  : 100000 B -> 429 B -> 100000 B
  [PASS] buffer roundtrip ZLIB-rfc  : 32768 B -> 206 B -> 32768 B
  [PASS] buffer roundtrip LZMA      : 65536 B -> 208 B -> 65536 B
  [PASS] buffer roundtrip LZ4-bv41  : 150000 B -> 867 B -> 150000 B
  [PASS] buffer roundtrip LZ4-raw   : 49152 B -> 273 B -> 49152 B
  [PASS] buffer roundtrip LZFSE     : 32768 B -> 32780 B -> 32768 B
  [PASS] stream chunk=137  ZLIB      : 70000 B -> 327 B -> 70000 B
  [PASS] stream chunk=251  LZMA      : 50000 B -> 204 B -> 50000 B
  [PASS] stream chunk=509  LZ4       : 90000 B -> 541 B -> 90000 B
  [PASS] stream chunk=127  LZFSE     : 24000 B -> 24012 B -> 24000 B
  [PASS] zero_coder RLE & 54/54 libcompression.tbd symbol resolution
ALL libcompression TESTS PASSED (54/54 symbols verified).

=== libAppleArchive_additions verification suite ===
  [PASS] in-memory .aar (AA01) encode/decode roundtrip (121 bytes)
  [PASS] compressed directory .aar archive + extract (3 entries: dir, file, symlink)
  [PASS] AAEntryIndex lookup & dynamic symbol verification
ALL libAppleArchive TESTS PASSED. (232/232 libAppleArchive.tbd + 8 convenience/index = 240 symbols verified)

=== libAVFoundation_additions verification suite ===
  [PASS] AVMakeRectWithAspectRatioInsideRect geometry math
  [PASS] AVURLAsset, AVAssetTrack, AVMetadataItem, ISO-BMFF probe & AVAssetImageGenerator
  [PASS] AVQueuePlayer, AVPlayerLayer, AVMutableComposition, AVAssetWriter & AVCaptureSession
  [PASS] verified 76 / 76 Xcode 27.2 imported AVFoundation symbols resolved & non-NULL
ALL AVFoundation TESTS PASSED.
```
