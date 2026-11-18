# Metal → Vulkan Phase 2 Coverage Push & Failure Taxonomy (`2026-11`)

- **Date:** 2026-11-18
- **Agent:** `b1` (inheriting `c3` + `c4`)
- **Branch:** `feat/b1-swift-metal-mega-2026-11`
- **Translator Stack:** `wsl/air/parser.py`, `wsl/air/spirv_emitter.py`, `wsl/air/translate.py` (`llvm-dis-20` + `opt-20 -passes='always-inline,function(sroa)'` + SPIR-V 1.3 + `spirv-val --target-env vulkan1.3` + `vkCreateShaderModule`)
- **Fixture Corpus:** `wsl/air/fixtures/apple/` (**30** distinct SHA-256 Apple `.metallib` archives selected from 97 staged Xcode 27.2 / macOS 27.2 SDK `.metallib` files)

---

## 1. Headline Coverage Progression (Before vs. After Part B4)

Every translated shader reported as passing below satisfied **both** Khronos `spirv-val --target-env vulkan1.3` validation **and** live Vulkan driver ingestion via `vkCreateShaderModule` (`wsl/tests/air-translate-e2e-test.py`).

| Metric | Baseline (`c4` Phase 2) | After Part B4 (`b1`) | Delta |
|---|---:|---:|---:|
| **Non-empty Apple `.metallib` libraries with ≥ 1 passing shader** | `11 / 29` (`37.9%`) | **`29 / 29` (`100.0%`)** | **`+18` libs (`+62.1 pp`)** |
| **All 30 staged `.metallib` files with ≥ 1 passing shader** *(incl. 0-entry #13)* | `11 / 30` (`36.7%`) | **`29 / 30` (`96.7%`)** | **`+18` libs (`+60.0 pp`)** |
| **Apple `.metallib` libraries passing first entry** | `6 / 30` (`20.0%`) | **`26 / 30` (`86.7%`)** | **`+20` libs (`+66.7 pp`)** |
| **Apple `.metallib` libraries at `100.0%` shader pass rate** | `0 / 29` (`0.0%`) | **`14 / 29` (`48.3%`)** | **`+14` libs** |
| **Sampled real Apple shaders passing `spirv-val` + `vkCreateShaderModule`** | `56 / 536` (`10.4%`) | **`474 / 561` (`84.5%`)** | **`8.5×` (`+74.1 pp`)** |
| **10-shader synthetic `.metallib` suite (`TEN_SHADER_FIXTURE_SPECS`)** | `9 / 10` (`90.0%`) | **`10 / 10` (`100.0%`)** | **`+10.0 pp`** |

> Note on sampled shader denominator (`536` → `561`): `17_CoreImage_sdk_fat.metallib` previously failed at the container header (`0 / 0` sampled) because it is wrapped in a `0xCAFEBABE` Universal Fat header; unwrapping Fat `.metallib` containers exposed its 75 `CoreImage` shaders and added `25` sampled entries (`18 / 25` passing).

---

## 2. Staged 30-Metallib Corpus (`wsl/air/fixtures/apple/`)

Surveying all 97 files in `C:\Users\Public\macrun-metallibs\` revealed 63 distinct SHA-256 `.metallib` blobs (with platform SDK duplicates across macOS, iOS, tvOS, watchOS, and visionOS). We staged **30 distinct SHA-256 fixtures** (+ `manifest.json`) spanning all 9 target Apple graphics frameworks plus Xcode GPU inspection plugins, sampling up to 25–28 entries stratified across `vertex`, `fragment`, `compute`, and `visible`/stitchable stages per archive:

| # | Fixture (`wsl/air/fixtures/apple/`) | Framework Family | Archive Entries | Baseline Pass | After B4 Pass | Notes |
|---:|---|---|---:|---:|---:|---|
| 01 | `01_RenderBox_macos.metallib` | `RenderBox` | 109 | `0 / 25` | **`23 / 25`** | **`92.0%`** — SwiftUI 2D vector/gradient/blur compositor (macOS) |
| 02 | `02_RenderBox_tvos.metallib` | `RenderBox` | 109 | `0 / 25` | **`23 / 25`** | **`92.0%`** — `RenderBox` tvOS AssetRuntime build |
| 03 | `03_IconRendering_macos.metallib` | `IconRendering` | 14 | `0 / 14` | **`14 / 14`** | **`100.0%`** — `MTLFunctionTypeVisible` (`type=4`) stitchable shaders |
| 04 | `04_IconRendering_ios.metallib` | `IconRendering` | 14 | `0 / 14` | **`14 / 14`** | **`100.0%`** — iOS `IconRendering` stitchable shaders |
| 05 | `05_CoreRE_default.metallib` | `CoreRE` | 502 | `0 / 28` | **`19 / 28`** | **`67.9%`** — RealityKit PBR, shadow, & Gaussian post-process shaders |
| 06 | `06_CoreRE_custom.metallib` | `CoreRE` | 407 | `0 / 28` | **`14 / 28`** | **`50.0%`** — RealityKit custom surface/geometry modifier API |
| 07 | `07_CoreRE_mvf.metallib` | `CoreRE` | 54 | `0 / 25` | **`25 / 25`** | **`100.0%`** — Metal vertex fetch (`re::vertexfetch::*`) visible functions |
| 08 | `08_CoreRE_mxi.metallib` | `CoreRE` | 55 | `0 / 25` | **`11 / 25`** | Mixed-reality frustum culling & SDF breakthrough passes |
| 09 | `09_SceneKit_default.metallib` | `SceneKit` | 327 | `5 / 25` | **`23 / 25`** | **`92.0%`** — Cube/equirectangular/dual-paraboloid IBL & PBR passes |
| 10 | `10_SpriteKit_default.metallib` | `SpriteKit` | 19 | `13 / 19` | **`19 / 19`** | **`100.0%`** — 2D sprite, point-light, SDF stroke, & point-sprite shaders |
| 11 | `11_VFX_default.metallib` | `VFX` | 649 | `1 / 28` | **`18 / 28`** | **`64.3%`** — Apple VFX particle simulation, IBL compute, & ray helpers |
| 12 | `12_ShaderGraph_MaterialX_Common.metallib` | `MaterialX` / `ShaderGraph` | 20 | `0 / 20` | **`20 / 20`** | **`100.0%`** — MaterialX standard surface & RealityKit node library |
| 13 | `13_ShaderGraph_MaterialX_1_38.metallib` | `ShaderGraph` / `MaterialX` | 0 | `0 / 0` | `0 / 0` *(empty)* | 118-byte `MTLB` umbrella header (`entry_count = 0`) |
| 14 | `14_CoreImage_macos_default.metallib` | `CoreImage` | 60 | `2 / 25` | **`25 / 25`** | **`100.0%`** — Guided filter, RGB↔RGBA, focal-plane SLM, & bilateral kernels |
| 15 | `15_CoreImage_PortraitBlurV2.metallib` | `CoreImage` | 35 | `0 / 25` | **`25 / 25`** | **`100.0%`** — Stitchable portrait depth/matte blur V2 kernels |
| 16 | `16_CoreImage_PortraitBlurV3.metallib` | `CoreImage` | 7 | `0 / 7` | **`7 / 7`** | **`100.0%`** — Disparity refinement & portrait blur V3 |
| 17 | `17_CoreImage_sdk_fat.metallib` | `CoreImage` | 75 | `0 / 0` *(err)* | **`18 / 25`** | **`72.0%`** — Universal Fat (`0xCAFEBABE`) container wrapping 2 `MTLB` slices |
| 18 | `18_CoreMaterial3D_default.metallib` | `ShaderGraph` / `CoreMaterial3D` | 191 | `0 / 25` | **`25 / 25`** | **`100.0%`** — 3D material surface/shader-graph visible library |
| 19 | `19_RealityCoreDeformation_default.metallib` | `CoreRE` / `RealityCore` | 2 | `0 / 2` | **`1 / 2`** | Mesh normal renormalization (`renormalizeV2`) passing |
| 20 | `20_RealityCoreTextureImport_default.metallib` | `CoreRE` / `RealityCore` | 9 | `0 / 9` | **`9 / 9`** | **`100.0%`** — sRGB↔Linear & 2D texture repack compute kernels |
| 21 | `21_RealityCoreTextureProcessing_default.metallib` | `CoreRE` / `RealityCore` | 10 | `0 / 10` | **`10 / 10`** | **`100.0%`** — Cubemap mip & GGX diffuse/specular IBL prefiltering |
| 22 | `22_RealityToolKit_default.metallib` | `CoreRE` / `RealityToolKit` | 13 | `1 / 13` | **`10 / 13`** | **`76.9%`** — Spatial grid, bounding box, & outline shaders |
| 23 | `23_DTGanache_default.metallib` | `Xcode GPUDebugger` | 19 | `10 / 19` | **`17 / 19`** | **`89.5%`** — Vector canvas, cubic Bezier, & dashed line shaders |
| 24 | `24_DTGanacheImageProcessor_default.metallib` | `Xcode GPUDebugger` | 57 | `0 / 25` | **`16 / 25`** | HDR tonemapping, min/max, & image inspection shaders |
| 25 | `25_DTGanacheImageViewer_default.metallib` | `Xcode GPUDebugger` | 21 | `10 / 21` | **`14 / 21`** | Texture/stencil inspector & post-glow shaders |
| 26 | `26_DTGTTimeline_default.metallib` | `Xcode GPUDebugger` | 29 | `10 / 25` | **`23 / 25`** | **`92.0%`** — GPU trace timeline instanced bar/track shaders |
| 27 | `27_GLToolsCore_default.metallib` | `Xcode GPUDebugger` | 16 | `0 / 16` | **`16 / 16`** | **`100.0%`** — Packed pixel format decode (`B5G6R5`, `BGR5A1`, etc.) |
| 28 | `28_GPUToolsRenderer_default.metallib` | `Xcode GPUDebugger` | 127 | `2 / 25` | **`25 / 25`** | **`100.0%`** — MSAA resolve & framebuffer visualization shaders |
| 29 | `29_SpatialInspector_default.metallib` | `Xcode SpatialInspector` | 11 | `1 / 11` | **`8 / 11`** | **`72.7%`** — Xcode 3D scene hierarchy & wireframe shaders |
| 30 | `30_SourceEditor_default.metallib` | `Xcode SourceEditor` | 2 | `1 / 2` | **`2 / 2`** | **`100.0%`** — Xcode editor minimap vertex & `0xH3C00` half fragment |

---

## 3. Translation Paths Fixed in Part B4 (18 Distinct Paths)

1. **`llvm-dis-20` + `opt-20` (`always-inline` + `sroa`) Pre-Pass (`wsl/air/parser.py`):**
   - Installed `llvm-20` (`20.1.2`) in WSL, prioritized `llvm-dis-20` / `opt-20`, inlined all multi-block internal/helper C++ functions (`accumulator_shape`, `dashedSegmentCoverage`, `cubicBezierSegmentVertex`, `prefilterDiffuseEnvMap`, `MultiSampleResolve`, etc.), and ran `sroa` to scalarize `coreimage::Sampler_h` / `Destination_h` struct `alloca`s into clean SSA registers.
2. **Proprietary `0xca` Bitcode Compression Skip + Universal Fat (`0xCAFEBABE`) Unwrapping (`wsl/air/parser.py`):**
   - Added `CompressedAIRBitcodeError` to cleanly skip Apple `0xca`-encoded compressed AIR bitcode slices (both raw and inside `0x0B17C0DE` Darwin bitcode wrappers), while distinguishing and unwrapping `0xCAFEBABE` / `0xCAFEBABF` Universal Fat `.metallib` containers (`17_CoreImage_sdk_fat.metallib`).
3. **Multi-Shader, Visible, & Stitchable Entry-Point Synthesis (`wsl/air/parser.py`):**
   - Mapped `MTLB` `func_type` `3` & `4` (`MTLFunctionTypeVisible` / stitchable functions) to `visible` stage, added `!air.visible` / `!air.stitchable` / `!air.intersection` metadata parsing, and synthesized `AIREntryPoint` bindings directly from external `define` signatures when module-level entry metadata is absent (`IconRendering`, `MaterialX`, `CoreMaterial3D`, `CoreRE/mvf`, `CoreImage`).
4. **Conditionally-Enabled Resource Metadata (`[[buffer(N), function_constant(K)]]`) & Wrapper Texture Structs (`wsl/air/parser.py`, `wsl/air/translate.py`):**
   - Preserved `buffer`/`texture`/`sampler`/`threadgroup` kinds when paired with `air.function_constant` (`RealityCoreDeformation`), tracked `extractvalue` aliases from `%"struct.metal::texture2d"` wrapper parameters (`CoreImage_PortraitBlurV2/V3`), and deduplicated `BuiltIn` `SC_INPUT` variables (`CoreRE`).
5. **Quoted C++ Namespaced Symbols & `%"struct.X::Y"` / Packed `<{...}>` Struct Parsing (`wsl/air/parser.py`, `wsl/air/translate.py`):**
   - Updated metadata symbol regexes (`ptr @"realitykit::vsGeometryModifier"`), LLVM `\xx` hex-escape decoding, packed struct `<{ ... }>` syntax, `%"struct.RB::Shader::Globals.34"` quoted struct names, and built-in `%struct.metal::matrix` / `%struct.metal::_atomic` definitions.
6. **LLVM 20 `splat (...)` Vector Constants & IEEE-754 `0xHXXXX` Half Literals (`wsl/air/translate.py`):**
   - Lowered LLVM 20's uniform vector constant syntax `splat (float 1.000000e+00)` to `OpConstantComposite` and decoded `0xH3C00` half-precision hex literals via IEEE-754 binary16 unpacking (`SourceEditor` `minimapLineBarFragment`).
7. **Word-Addressed `RuntimeArray<uint32>` Raw Buffer GEP + `UnpackHalf2x16` / `PackHalf2x16` (`wsl/air/translate.py`):**
   - Implemented an `air64` datalayout byte-offset calculator for opaque-pointer byte GEPs (`getelementptr i8, ptr addrspace(1) %0, i64 24`), `half` / `i8` / `i16` sub-word fields, and vectorized half loads/stores (`<2 x half>`, `<4 x half>`), lowering them to word-aligned `StorageBuffer` accesses + `GLSL.std.450 UnpackHalf2x16` / `PackHalf2x16` bitfield extraction.
8. **Read-Write Storage Textures (`OpImageWrite` / `OpImageRead`) (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
   - Lowered `access::write` / `access::read_write` textures (`sampled=2`, `Rgba32f`, `StorageImageReadWithoutFormat` / `StorageImageWriteWithoutFormat` capabilities) and `@air.write_texture_*` / `@air.read_texture_*` intrinsics across 1D/2D/3D/Array/Cube targets — unlocking `100+` compute kernels across `SceneKit`, `VFX`, `RealityCoreTextureImport`, `RealityCoreTextureProcessing`, and `GLToolsCore`.
9. **Cube, 3D, Array, & Depth Textures + `ImageQuery` Intrinsics (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
   - Added shape inference and coordinate packing for `texturecube`, `texture2d_array`, `texture3d`, `depth2d`, `@air.sample_depth_*`, `@air.gather_*`, `@air.get_null_texture*`, and `@air.get_width_*` / `get_height_*` / `get_num_mip_levels_*` (`OpImageQuerySizeLod`, `OpImageQueryLevels` with `ImageQuery` capability).
10. **Metal `[[function_constant(N)]]` Specialization Constants (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
    - Emitted `OpSpecConstantTrue` / `OpSpecConstantFalse` / `OpSpecConstant` decorated with `SpecId = N` (`RenderBox`, `CoreRE`, `VFX`).
11. **Function-Local `alloca` & Module Constant-Table `SC_PRIVATE` Globals (`wsl/air/translate.py`):**
    - Emitted `OpVariable` in the SPIR-V entry block preload section with typed `OpAccessChain` loads/stores and synthesized `SC_PRIVATE` globals for internal constant tables without polluting SPIR-V 1.3 `OpEntryPoint` interfaces.
12. **Reverse Post-Order (RPO) Block Ordering & Loop-Header Diamond Splitting (`wsl/air/translate.py`):**
    - Ordered reachable basic blocks in RPO so dominators always precede uses (`SpriteKit` `PointLight_FragFunc`, `DTGanache`), omitted `OpSelectionMerge` on `do-while` loop latches, and split conditional loop headers (`_lbody`) when a loop header begins with an internal `if/else` diamond (`RealityCoreDeformation` `renormalizeV2`).
13. **Dominator-Bounded Trampoline Splitting for Shared Merge Targets (`wsl/air/translate.py`):**
    - Inserted trampoline merge blocks (`_trK`) + partitioned `OpPhi` nodes whenever multiple nested selection/loop headers target the same merge block or loop continue target, and deduplicated multi-case `OpSwitch` predecessor lists in `OpPhi` (`RenderBox` `23/25`, `CoreImage` `25/25`, `MaterialX` `20/20`).
14. **Pointer `OpPhi` Aliasing & Byte-Offset `OpPhi` Lowering (`wsl/air/translate.py`):**
    - Lowered conditional pointer `phi`s (`[ %ptr, %pred ], [ undef, %other ]` and multi-arm `WordBufferBlock` pointer `phi`s) into zero-extension pointer aliases and `u32` byte-offset `OpPhi`s (`CoreRE` PBR/shadow shaders).
15. **Threadgroup Memory, Workgroup Barriers, & Vulkan-Compliant Atomics (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
    - Lowered `addrspace(3)` `@global` and `threadgroup` pointer parameters (`SC_WORKGROUP`), `@air.wg.barrier` / `@air.simdgroup.barrier` (`OpControlBarrier`), and `@air.atomic.global.*` / `@air.atomic.local.*` (using relaxed memory-class semantics on `OpAtomicLoad`/`OpAtomicStore` per `VUID-StandaloneSpirv-OpAtomicStore-04730`) — bringing `TEN_SHADER_FIXTURE_SPECS` and `14_CoreImage_macos_default` to **`100%`**.
16. **Boolean `@air.convert.*` & `FMix` Vector-Select Coercion (`wsl/air/translate.py`):**
    - Implemented `float`/`int` ↔ `i1` conversions in `@air.convert.*` (`OP_F_ORD_NOT_EQUAL`, `OP_I_NOT_EQUAL`, `OP_SELECT`) and lowered `mix(a, b, bool_or_int_vec)` to `OpSelect` (`RenderBox`, `DTGanache`, `CoreImage_sdk_fat`).
17. **Expanded Stage Built-ins (`wsl/air/translate.py`):**
    - Added `front_facing`, `point_coord`, `sample_id`, `amplification_id`, `indirect_buffer`, `argument_buffer`, `stage_in` compute buffers, `thread_index_in_threadgroup`, `simdgroup_index_in_threadgroup`, and `threads_per_simdgroup`.
18. **Expanded AIR Math, Bitwise, Rotate, `sinpi`/`cospi`, & Norm Pack/Unpack Intrinsics (`wsl/air/translate.py`):**
    - Added `@air.sign.*`, `popcount`, `clz`/`ctz`, `reverse_bits` (`OpBitReverse`), `rotate`, `sincos`, `sinpi`/`cospi`/`tanpi`, `dfdx`/`dfdy`/`fwidth`, `pack_unorm4x8` / `unpack_unorm4x8` (and `2x16`/`snorm` variants), and `.MTL_VISIBLE_FN_REF` stubs.

---

## 4. Ranked Remaining Failures & Phase 3 Remediation Plan (Part B6)

Across the `561` sampled shaders, **`474` (`84.5%`) pass** and only **`87` (`15.5%`) fail**, clustering into 4 clean Phase 3 compiler tasks:

| Rank | Failure Category | Sampled Count | Share of Failures | Representative Shaders | Root Cause & Phase 3 Remediation |
|---:|---|---:|---:|---|---|
| **1** | **Metal 3 Argument Buffers & Nested Device-Pointer-in-Struct ABI** | **38** | `43.7%` | `06_CoreRE_custom::realitykit::surface::api::time` (`%struct.REFragmentArguments`), `06_CoreRE_custom::fsBreakthroughPrepass`, `11_VFX_default::particle_point_vert`, `17_CoreImage_sdk_fat::Sampler::coord` | RealityKit custom surface modifiers and VFX particle shaders load GPU virtual addresses (`ptr addrspace(1)` / `ptr addrspace(2)`) out of Metal 3 argument buffers (`REFragmentArguments`, `VFXParticleBuffer`). **Fix:** Enable `VK_KHR_buffer_device_address` (`PhysicalStorageBuffer64` addressing model + `OpConvertUToPtr`) so embedded 64-bit GPU pointers inside argument buffers dereference natively on Vulkan 1.3. |
| **2** | **Irreducible / Cross-Jumping Selection & `switch` Fallthrough CFGs** | **33** | `37.9%` | `05_CoreRE_default::vsPlanarBreakthroughPrepass`, `23_DTGanache::squircleFragmentShader`, `24_DTGanacheImageProcessor::Histogram_float`, `01_RenderBox::accumulator_gradient_fragment` | Jump-threading in Apple's `metal-fe` optimizer occasionally produces cross-jumps into the middle of another `if` arm (`block X branches to the selection construct, but not to the selection header`) or non-structured `switch` case exits. **Fix:** Run `opt-20 -passes='structurizecfg'` (LLVM's GPU CFG structurizer used by AMDGPU/SPIR-V backends) prior to SPIR-V emission to eliminate all cross-branching constructs. |
| **3** | **Anonymous Unnamed LLVM Struct Types (`%0 = type { ... }`) & Function-Pointer Signatures** | **13** | `14.9%` | `05_CoreRE_default::realitykit::vsGeometryModifier` (`Unknown named AIR struct type: '%'`), `09_SceneKit_default::scn_distance_to_bezier_curve` (`<2 x float> (...)`), `11_VFX_default::sphereIntersectionFunction` (`type=6`) | Numbered anonymous struct definitions (`%0 = type { ... }`) and indirect visible-function pointer parameter types (`ptr (<2 x float>, ...)`), plus raytracing intersection (`MTLFunctionTypeIntersection`) intrinsics. **Fix:** Track numbered `%N = type { ... }` definitions in `AIRModule.structs` and map `type=6` intersection shaders to `KHR_ray_query`. |
| **4** | **Integer Struct Interpolation Decoration in Fragment I/O (`Flat`)** | **3** | `3.4%` | `08_CoreRE_mxi::fsBreakthroughSceneResolveSDFPassHorizontal`, `fsBreakthroughSceneResolveSDFPassVertical` | Fragment `SC_INPUT` struct containing mixed float and integer members requires per-member `OpMemberDecorate Flat` (or splitting the struct into per-Location variables) under Vulkan `VUID-StandaloneSpirv-Flat-04744`. **Fix:** Flatten `SC_INPUT` / `SC_OUTPUT` structs into individual `Location = K` scalar/vector variables with per-variable `Flat` on integer/bool members. |

---

## 5. End-to-End Integration with `libswiftCore` SwiftUI Glue (Part C1)

`wsl/tests/libswiftcore-metal-glue-test.py` validates the full stack tying Part A (`libswiftCore_additions.so`) and Part B (`wsl/air/translate.py` + `metal_shim` + Vulkan) together:

1. **Host FFI + Live Vulkan Render Verification:**
   - Loads `libswiftCore_additions.so`, registers `DummyMetalHarness(use_vulkan=True)` callbacks, invokes `SwiftUI._MetalRenderLayer.device` (`_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ`) and `commandQueue` (`_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ`), compiles a `.metallib` vertex+fragment shader pair through `wsl/air/translate.py` into SPIR-V, renders a green triangle into a `16×16` `MTLPixelFormatBGRA8Unorm` texture on the host Vulkan GPU, and verifies pixel readback (`G == 255`, exterior `(0, 0, 0, 255)`).
2. **Compiled ARM64 Mach-O Guest Smoke Test (Unicorn + `HostBridge`):**
   - Compiles an ARM64 macOS Mach-O executable (`clang-15 -target arm64-apple-macos11`) linking against `libswiftCore.dylib` (`_SwiftStdlibVersion.current` + `SwiftUI._MetalRenderLayer.{device,commandQueue}`) and Objective-C `objc_msgSend`, executes it inside `Unicorn` ARM64 + `HostBridge` + `attach_to_bridge`, creates a live Vulkan-backed `MTLDevice` → `MTLCommandQueue` → `MTLCommandBuffer`, commits it, and verifies `MTLCommandBufferStatusCompleted == 4`.
