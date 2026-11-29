# AudioToolbox Gap Additions (`wsl/gap-stubs/AudioToolbox`)

Self-contained C and Objective-C implementation providing **100% standalone coverage** (`35/35` unique imports) of `AudioToolbox.framework` across all 679 host Mach-O binaries in **Xcode 27.2** (Audit Rank #50, Leaf Tier 0, 58 transitive Xcode binary references).

## Implemented Subsystems

- **Diagnostic Call Logger (`additions.c`):** Atomic call counters (`ATAdditionsGetLoggedCallCount`) and optional `LUMENWING_AT_LOG=1` stderr trace logging.
- **`AudioServices` System Sound & Completion Block Engine (`additions.c`):** `AudioServicesCreateSystemSoundID`, `DisposeSystemSoundID`, `PlaySystemSound`, `PlayAlertSound`, `PlaySystemSoundWithCompletion` (Clang Block ABI invocation), `StopSystemSound`, `GetPropertyInfo`, `GetProperty`, `SetProperty`.
- **`AudioComponent` Registry & `AudioUnit` DSP Engine (`additions.c`):** Wildcard component discovery across 6 built-in Apple units, stream-format/sample-rate/slice properties, property-change listener callbacks, parameter table, and `AudioUnitRender` callback/silence execution.
- **`AudioFormat`, RIFF/WAVE `AudioFile`, `ExtAudioFile` & `ExtendedAudioBufferList` (`additions.c`):** Canonical ASBD layout calculation, RIFF/WAVE header parser via URL or custom `AudioFileOpenWithCallbacks`, `ExtAudioFileRead` `int16 -> float32` PCM frame conversion, 64-byte-aligned `ExtendedAudioBufferList_Create`/`Prepare`/`Destroy`, and `CACentralStateDump*`.
- **Audio Unit v3 & Spatial Tracking Objective-C Classes (`AudioToolbox_objc.m`):** `AUAudioUnit`, `AUAudioUnitBus`, `AUAudioUnitBusArray`, `AUParameter`, `AUParameterTree`, `AUAudioUnitPreset`, and `STSController`.

## Build & Verification

```bash
make clean && make test
```
