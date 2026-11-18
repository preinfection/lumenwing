# `AVFoundation` Gap Additions (`wsl/gap-stubs/AVFoundation`)

Implements the stateful `AVFoundation.framework` media introspection, playback, thumbnail generation, video composition, asset writing, and headless capture surface imported across `18` Xcode 27.2 bundled frameworks/plugins (`IDEKit`, `DVTMarkup`, `DTGTTimeline`, `TestResultsUI`, `MLSharedKit`, `MLModelKit`, `MLCoreKit`, `CarPlaySimulator`, `SceneKit`, `SpriteKit`, `RealityFoundation`, `CoreRE`, `VFX`, `GTTimeline`, `IDEInterfaceBuilderCocoaIntegration`) plus Simulator/CoreDevice utilities (`76 / 76` directly imported symbols).

## What Is Implemented
- **Asset & Track Introspection (`AVAsset`, `AVURLAsset`, `AVAssetTrack`, `AVMetadataItem`, `AVMutableMetadataItem`, `AVTimedMetadataGroup`):**
  - Parses real ISO-BMFF (`.mp4` / `.mov`) `moov`/`mvhd` timescale & duration when backed by an on-disk movie file, with deterministic `10.0s` (`1920×1080 @ 60fps` video + `48kHz` audio) fallback for synthetic/documentation URLs.
  - Synchronous KVO readiness (`statusOfValueForKey:error:` → `AVKeyValueStatusLoaded`, `loadValuesAsynchronouslyForKeys:completionHandler:`).
- **Thumbnails & Export (`AVAssetImageGenerator`, `AVAssetExportSession`, `AVMakeRectWithAspectRatioInsideRect`):**
  - Exact aspect-ratio fitting geometry and proportional `maximumSize` thumbnail generation (`copyCGImageAtTime:actualTime:error:`).
  - `AVAssetExportSession` emits valid ISO-BMFF `ftyp`+`moov`/`mvhd` containers to local output URLs.
- **Playback, Composition & Writer Lifecycles (`AVPlayer`, `AVQueuePlayer`, `AVPlayerItem`, `AVPlayerItemVideoOutput`, `AVPlayerLayer`, `AVPlayerCaptionLayer`, `AVMutableComposition`, `AVMutableVideoComposition`, `AVAssetWriter`, `AVAssetWriterInput`, `AVAssetWriterInputPixelBufferAdaptor`, `AVAssetWriterInputMetadataAdaptor`):**
  - Full state-machine transitions (`ReadyToPlay`, `Playing`/`Paused`, seek clamping, `Unknown` → `Writing` → `Completed`).
- **Headless Capture Defaults (`AVCaptureSession`, `AVCaptureDevice`, `AVCaptureDeviceDiscoverySession`, `AVCaptureDeviceInput`, `AVCaptureVideoDataOutput`, `AVCaptureConnection`):**
  - Safe empty camera discovery on headless WSL2 without hanging or dereferencing null devices.
- **Symbol Coverage:** Exports all `76 / 76` Xcode 27.2 imported symbols (`30` `OBJC_CLASS_$_*` + `6` base classes, `45` string constants + `17` companions, and `AVMakeRectWithAspectRatioInsideRect`).

## Build & Test
```bash
make test
```
