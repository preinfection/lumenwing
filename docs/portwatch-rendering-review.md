# Portwatch rendering review

## November 27, 2026 continuation

The earlier inventory below is historical. A fresh tracker snapshot retrieved on November 27 US Eastern time carries update timestamp `2026-11-28T01:29:17.988Z`. Current source was inspected without executing external binaries:

| Source checkpoint | Concrete finding | Transfer to Lumenwing |
| --- | --- | --- |
| [Foxhound `3d52ac8`](https://github.com/readmet3xt-lab/foxhound/tree/3d52ac8a978b963e19218a249c946252899d5cad) | Its findings describe repeated descriptor preparation as a CPU bottleneck, deferred work, parallel translation, and shorter synchronization. Its reported prologue frame times fell from 280 ms to 46–65 ms over several revisions, with scene variability. | Eliminate repeated bridge work and avoid serializing preparation behind submission. These figures are author reports on different hardware, not Lumenwing measurements. |
| [victory-fork `2f3f399`](https://github.com/fxceless/victory-fork/tree/2f3f39931ae6c40d3ba7d23a804d0c5710318587) | `host.rs::wait_for_slots` releases the submission lock while waiting for a sufficient descriptor allocation, rather than always settling every flight. | Audit waits by the resource actually needed; retain dependency ordering. |
| [VIctory-NVIDIA `a4d05e7`](https://github.com/trustno1-coder/VIctory-NVIDIA/tree/a4d05e7fd0af904130809c334a6008d62c24db6a) | `shadow.rs::exact` reuses existing shadows but still allocates a new shared buffer while holding `EXACT` in this checkpoint. | Do not assume that a reported lock fix exists in every fork. Inspect the actual version and lifetime rules before transferring an approach. |

The reported 3-to-30 FPS progression is not established here as a controlled overnight comparison of identical scenes, settings, hardware and genuine frames. Some entries separately expose frame generation. The transferable result is structural removal of redundant CPU work and global waits. Lumenwing additionally translates ARM64 execution, which these native x86-64 title paths do not require.

Lumenwing's latest saved-sequence patch reduced median rendering from 175.603 to 84.344 ms, but the subsequent live run's median Windows interval was 282.644 ms. Those measure different stages; the saved replay improvement does not prove live 60 FPS. The next patch targets pure dyld platform/version queries: the source made 137,723 active-platform queries and 135,728 program-SDK comparisons. `LUMENWING_TCG_DYLD=1` captures real read-only executable metadata and handles those ABI returns inside translation. Dynamic lookup, image loading, TLS, callbacks and mutable-state APIs retain their bridge. It is default-off and requires the isolated Unicorn patch; results must be checked on real labelled frames and live delivery.

The [Portwatch tracker](https://portwatch-vi.xyz/) was inventoried from the public homepage, the live `data/tracker.json` and `data/pinned.json`. The CSV records 710 repository roots, 643 profiles (including owners inferred from the repository URLs), and 13 links to specific repository content. It includes 44 distinct repository entries from “Scout spotted” mentions and preserves the field path for filtered, flagged, and ignored entries. A listing is not verification that a repository or its releases are safe, accessible, or accurate.

Six candidates were shallow-cloned in a separate review directory without checking out or executing their code. The links below pin the reviewed versions.

| Candidate | Finding for Lumenwing |
| --- | --- |
| [Kelvaroq](https://github.com/stellarr-studio/kelvaroq/tree/e062a82e04853bbcae281d166980e0a9b65c975a) | Its asynchronous Present patch separates submission work from GPU fence waits and instruments both. The specific wait code is tied to the VIctory renderer. |
| [XCL](https://github.com/xcl-dev/xcl/tree/8b957bec6f82495aec940944c6bf47faa02db590) | Performs shader preparation before boot and preserves the HWND across that transition. Useful precedent for measuring cold startup separately from steady frame presentation. |
| [NativeX-Runtime](https://github.com/ProhorovIlja/NativeX-Runtime/tree/b3087ce0ab191227dc9e7af37cab97a0b097bb98) | Measures median and tail frame intervals in a bounded sample ring. Use a similar method for guest commit arrival, compositor completion, frame-file publication, and viewer pickup. |
| [OpenScarlett](https://github.com/californiaAlmonds/OpenScarlett/tree/48a98fcd31a9f5d6c8ba344592215c1539d6e7dc) | Its D3D12 presentation tests are a reference for a future swap-chain backend. The current Lumenwing viewer uses GDI with BGRA frame files. |
| [Native-Victory-macOS](https://github.com/LakshanSivakumar/Native-Victory-macOS/tree/c3d328b43897962f97daf5e96d4c97966411c11b) | Uses a GPU presentation blit and dedicated drawable acquisition on a Metal host. Its drawable APIs are specific to macOS. |
| [victory-fork](https://github.com/fxceless/victory-fork/tree/81d54b06f728ade90e450acb67e8c2e0735b024d) | Its frame and queue implementation is coupled to the Xbox runtime and its graphics translation. |

The reviewed code targets Xbox-compatible or title-specific graphics. Lumenwing receives Darwin QuartzCore transactions and presents BGRA pixels on Windows. This patch is original Lumenwing code with no external dependency.

## Measured changes

The software fallback now samples the visible rectangle before converting pixels to floats. It skips offscreen backing stores and reports short or invalid raster layouts without hiding other valid layers. Its blend writes directly to a view of the target frame. The Windows viewer wakes for window messages independently of frame polling. The default remains 30 polls per second with optional `--poll-hz 60` or `--poll-hz 120`; this setting controls file pickup, not the guest refresh rate.

Synthetic single-layer Windows benchmarks compared the patched software compositor with the prior Git version. The returned bytes and render report matched for all three benchmark cases. Medians exclude two warmup calls.

| Input texture | Output frame | Before | After |
| --- | --- | ---: | ---: |
| 3840 × 2160 | 640 × 360 | 104.10 ms | 17.10 ms |
| 1920 × 1080 | 1920 × 1080 | 187.62 ms | 126.22 ms |
| 1280 × 800 | 1280 × 800 | 89.02 ms | 61.51 ms |

Five compositor tests and four frame transport tests passed. A delayed synthetic frame exercised viewer polling and produced an exact Windows GDI pixel blit at each configured rate. The native QuartzCore companion has a separate rendering path. These results do not measure Xcode FPS, physical display latency, or long-running guest stability.

## Liquid Glass

The software decoder recognizes Backdrop, SDF and Portal layer records. The fallback compositor does not implement their effects or filter arrays. Use a captured guest material fixture to establish the expected backdrop, clipping, and transparency before implementing those effects. Compare the replay pixels and record phase timings on both the fallback and native companion. End-to-end Xcode validation should cover opening its existing windows, interaction, and repeated redraws before making a stability or FPS claim.
