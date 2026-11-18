# Metal → Vulkan Phase 2 Coverage Push & Failure Taxonomy (`2026-11`)

- **Date:** 2026-11-18
- **Agent:** `b1` (inheriting `c3` + `c4`)
- **Branch:** `feat/b1-swift-metal-mega-2026-11`
- **Translator Stack:** `wsl/air/parser.py`, `wsl/air/spirv_emitter.py`, `wsl/air/translate.py` (`llvm-dis-20` + SPIR-V 1.3 + `spirv-val --target-env vulkan1.3` + `vkCreateShaderModule`)
- **Fixture Corpus:** `wsl/air/fixtures/apple/` (**30** distinct SHA-256 Apple `.metallib` archives selected from 97 staged Xcode 27.2 / macOS 27.2 SDK `.metallib` files)

---

## 1. Headline Coverage Progression (Before vs. After Part B4)

Every translated shader reported as passing below satisfied **both** Khronos `spirv-val --target-env vulkan1.3` validation **and** live Vulkan driver ingestion via `vkCreateShaderModule` (`wsl/tests/air-translate-e2e-test.py`).

| Metric | Baseline (`c4` Phase 2) | After Part B4 (`b1`) | Delta |
|---|---:|---:|---:|
| **Apple `.metallib` libraries with ≥ 1 passing shader** (all 30) | `11 / 30` (`36.7%`) | **`28 / 30` (`93.3%`)** | **`+17` libs (`+56.6 pp`)** |
| **Non-empty Apple `.metallib` libraries with ≥ 1 passing shader** *(excl. 0-entry #13)* | `11 / 29` (`37.9%`) | **`28 / 29` (`96.6%`)** | **`+17` libs (`+58.7 pp`)** |
| **Apple `.metallib` libraries passing first entry** | `6 / 30` (`20.0%`) | **`20 / 30` (`66.7%`)** | **`+14` libs (`+46.7 pp`)** |
| **Sampled real Apple shaders passing `spirv-val` + `vkCreateShaderModule`** | `56 / 536` (`10.4%`) | **`314 / 561` (`56.0%`)** | **`5.6×` (`+45.6 pp`)** |
| **10-shader synthetic `.metallib` suite (`TEN_SHADER_FIXTURE_SPECS`)** | `9 / 10` (`90.0%`) | **`10 / 10` (`100.0%`)** | **`+10.0 pp`** |

> Note on sampled shader denominator (`536` → `561`): `17_CoreImage_sdk_fat.metallib` previously failed at the container header (`0 / 0` sampled) because it is wrapped in a `0xCAFEBABE` Universal Fat header; unwrapping Fat `.metallib` containers exposed its 75 `CoreImage` shaders and added `25` sampled entries (`13 / 25` passing).

---

## 2. Staged 30-Metallib Corpus (`wsl/air/fixtures/apple/`)

Surveying all 97 files in `C:\Users\Public\macrun-metallibs\` revealed 63 distinct SHA-256 `.metallib` blobs (with platform SDK duplicates across macOS, iOS, tvOS, watchOS, and visionOS). We staged **30 distinct SHA-256 fixtures** (+ `manifest.json`) spanning all 9 target Apple graphics frameworks plus Xcode GPU inspection plugins, sampling up to 25–28 entries stratified across `vertex`, `fragment`, `compute`, and `visible`/stitchable stages per archive:

| # | Fixture (`wsl/air/fixtures/apple/`) | Framework Family | Archive Entries | Baseline Pass | After B4 Pass | Notes |
|---:|---|---|---:|---:|---:|---|
| 01 | `01_RenderBox_macos.metallib` | `RenderBox` | 109 | `0 / 25` | **`13 / 25`** | SwiftUI 2D vector/gradient/blur compositor (macOS) |
| 02 | `02_RenderBox_tvos.metallib` | `RenderBox` | 109 | `0 / 25` | **`13 / 25`** | `RenderBox` tvOS AssetRuntime build |
| 03 | `03_IconRendering_macos.metallib` | `IconRendering` | 14 | `0 / 14` | **`12 / 14`** | `MTLFunctionTypeVisible` (`type=4`) stitchable shaders (`85.7%`) |
| 04 | `04_IconRendering_ios.metallib` | `IconRendering` | 14 | `0 / 14` | **`12 / 14`** | iOS `IconRendering` stitchable shaders (`85.7%`) |
| 05 | `05_CoreRE_default.metallib` | `CoreRE` | 502 | `0 / 28` | **`8 / 28`** | RealityKit PBR, shadow, & Gaussian post-process shaders |
| 06 | `06_CoreRE_custom.metallib` | `CoreRE` | 407 | `0 / 28` | **`4 / 28`** | RealityKit custom surface/geometry modifier API |
| 07 | `07_CoreRE_mvf.metallib` | `CoreRE` | 54 | `0 / 25` | **`25 / 25`** | **`100%`** — Metal vertex fetch (`re::vertexfetch::*`) visible functions |
| 08 | `08_CoreRE_mxi.metallib` | `CoreRE` | 55 | `0 / 25` | **`5 / 25`** | Mixed-reality frustum culling & SDF breakthrough passes |
| 09 | `09_SceneKit_default.metallib` | `SceneKit` | 327 | `5 / 25` | **`22 / 25`** | **`88%`** — Cube/equirectangular/dual-paraboloid IBL & PBR passes |
| 10 | `10_SpriteKit_default.metallib` | `SpriteKit` | 19 | `13 / 19` | **`18 / 19`** | **`94.7%`** — 2D sprite, SDF stroke, & point-sprite shaders |
| 11 | `11_VFX_default.metallib` | `VFX` | 649 | `1 / 28` | **`18 / 28`** | Apple VFX particle simulation, IBL compute, & ray helpers |
| 12 | `12_ShaderGraph_MaterialX_Common.metallib` | `MaterialX` / `ShaderGraph` | 20 | `0 / 20` | **`18 / 20`** | **`90.0%`** — MaterialX standard surface & RealityKit node library |
| 13 | `13_ShaderGraph_MaterialX_1_38.metallib` | `ShaderGraph` / `MaterialX` | 0 | `0 / 0` | `0 / 0` *(empty)* | 118-byte `MTLB` umbrella header (`entry_count = 0`) |
| 14 | `14_CoreImage_macos_default.metallib` | `CoreImage` | 60 | `2 / 25` | **`7 / 25`** | Guided filter, RGB↔RGBA conversion, & bilateral kernels |
| 15 | `15_CoreImage_PortraitBlurV2.metallib` | `CoreImage` | 35 | `0 / 25` | **`6 / 25`** | Stitchable portrait depth/matte blur kernels |
| 16 | `16_CoreImage_PortraitBlurV3.metallib` | `CoreImage` | 7 | `0 / 7` | **`3 / 7`** | Disparity refinement & portrait blur V3 |
| 17 | `17_CoreImage_sdk_fat.metallib` | `CoreImage` | 75 | `0 / 0` *(err)* | **`13 / 25`** | Universal Fat (`0xCAFEBABE`) container wrapping 2 `MTLB` slices |
| 18 | `18_CoreMaterial3D_default.metallib` | `ShaderGraph` / `CoreMaterial3D` | 191 | `0 / 25` | **`25 / 25`** | **`100%`** — 3D material surface/shader-graph visible library |
| 19 | `19_RealityCoreDeformation_default.metallib` | `CoreRE` / `RealityCore` | 2 | `0 / 2` | `0 / 2` | Mesh skinning/blend-shape compute kernels (see Failure #2) |
| 20 | `20_RealityCoreTextureImport_default.metallib` | `CoreRE` / `RealityCore` | 9 | `0 / 9` | **`9 / 9`** | **`100%`** — sRGB↔Linear & 2D texture repack compute kernels |
| 21 | `21_RealityCoreTextureProcessing_default.metallib` | `CoreRE` / `RealityCore` | 10 | `0 / 10` | **`2 / 10`** | Cubemap mip/IBL prefiltering compute kernels |
| 22 | `22_RealityToolKit_default.metallib` | `CoreRE` / `RealityToolKit` | 13 | `1 / 13` | **`8 / 13`** | Spatial grid, bounding box, & outline shaders |
| 23 | `23_DTGanache_default.metallib` | `Xcode GPUDebugger` | 19 | `10 / 19` | **`11 / 19`** | Vector canvas & squircle vertex/fragment shaders |
| 24 | `24_DTGanacheImageProcessor_default.metallib` | `Xcode GPUDebugger` | 57 | `0 / 25` | **`4 / 25`** | HDR tonemapping & histogram compute/render shaders |
| 25 | `25_DTGanacheImageViewer_default.metallib` | `Xcode GPUDebugger` | 21 | `10 / 21` | **`10 / 21`** | Texture/stencil inspector shaders |
| 26 | `26_DTGTTimeline_default.metallib` | `Xcode GPUDebugger` | 29 | `10 / 25` | **`17 / 25`** | GPU trace timeline instanced bar/track shaders |
| 27 | `27_GLToolsCore_default.metallib` | `Xcode GPUDebugger` | 16 | `0 / 16` | **`16 / 16`** | **`100%`** — Packed pixel format decode (`B5G6R5`, `BGR5A1`, etc.) |
| 28 | `28_GPUToolsRenderer_default.metallib` | `Xcode GPUDebugger` | 127 | `2 / 25` | **`7 / 25`** | Framebuffer/attachment visualization shaders |
| 29 | `29_SpatialInspector_default.metallib` | `Xcode SpatialInspector` | 11 | `1 / 11` | **`6 / 11`** | Xcode 3D scene hierarchy & wireframe shaders |
| 30 | `30_SourceEditor_default.metallib` | `Xcode SourceEditor` | 2 | `1 / 2` | **`2 / 2`** | **`100%`** — Xcode editor minimap vertex & `0xH3C00` half fragment |

---

## 3. Translation Paths Fixed in Part B4 (14 Distinct Paths)

1. **`llvm-dis-20` Toolchain Upgrade (`wsl/air/parser.py`):**
   - Installed `llvm-20` (`20.1.2`) in WSL and prioritized `llvm-dis-20` / `llvm-as-20` in `_find_llvm_tool` so modern AIR v2.6–v2.8 opaque-pointer bitcode records disassemble cleanly.
2. **Proprietary `0xca` Bitcode Compression Skip + Universal Fat (`0xCAFEBABE`) Unwrapping (`wsl/air/parser.py`):**
   - Added `CompressedAIRBitcodeError` to cleanly skip Apple `0xca`-encoded compressed AIR bitcode slices (both raw and inside `0x0B17C0DE` Darwin bitcode wrappers), while distinguishing and unwrapping `0xCAFEBABE` / `0xCAFEBABF` Universal Fat `.metallib` containers (`17_CoreImage_sdk_fat.metallib`).
3. **Multi-Shader, Visible, & Stitchable Entry-Point Synthesis (`wsl/air/parser.py`):**
   - Mapped `MTLB` `func_type` `3` & `4` (`MTLFunctionTypeVisible` / stitchable functions) to `visible` stage, added `!air.visible` / `!air.stitchable` / `!air.intersection` metadata parsing, and synthesized `AIREntryPoint` bindings directly from external `define` signatures when module-level entry metadata is absent (`IconRendering`, `MaterialX`, `CoreMaterial3D`, `CoreRE/mvf`, `CoreImage`).
4. **Quoted C++ Namespaced Symbols & `%"struct.X::Y"` / Packed `<{...}>` Struct Parsing (`wsl/air/parser.py`, `wsl/air/translate.py`):**
   - Updated metadata symbol regexes (`ptr @"realitykit::vsGeometryModifier"`), LLVM `\xx` hex-escape decoding, packed struct `<{ ... }>` syntax, `%"struct.RB::Shader::Globals.34"` quoted struct names, and built-in `%struct.metal::matrix` / `%struct.metal::_atomic` definitions.
5. **LLVM 20 `splat (...)` Vector Constants & IEEE-754 `0xHXXXX` Half Literals (`wsl/air/translate.py`):**
   - Lowered LLVM 20's new uniform vector constant syntax `splat (float 1.000000e+00)` to `OpConstantComposite` and decoded `0xH3C00` half-precision hex literals via IEEE-754 binary16 unpacking (`SourceEditor` `minimapLineBarFragment`).
6. **Word-Addressed `RuntimeArray<uint32>` Raw Buffer GEP + `UnpackHalf2x16` / `PackHalf2x16` (`wsl/air/translate.py`):**
   - Implemented an `air64` datalayout byte-offset calculator for opaque-pointer byte GEPs (`getelementptr i8, ptr addrspace(1) %0, i64 24`), `half` / `i8` / `i16` sub-word fields, and vectorized half loads/stores (`<2 x half>`, `<4 x half>`), lowering them to word-aligned `StorageBuffer` accesses + `GLSL.std.450 UnpackHalf2x16` / `PackHalf2x16` bitfield extraction.
7. **Read-Write Storage Textures (`OpImageWrite` / `OpImageRead`) (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
   - Lowered `access::write` / `access::read_write` textures (`sampled=2`, `Rgba32f`, `StorageImageReadWithoutFormat` / `StorageImageWriteWithoutFormat` capabilities) and `@air.write_texture_*` / `@air.read_texture_*` intrinsics across 1D/2D/3D/Array/Cube targets — unlocking `100+` compute kernels across `SceneKit`, `VFX`, `RealityCoreTextureImport`, and `GLToolsCore`.
8. **Cube, 3D, Array, & Depth Textures + `ImageQuery` Intrinsics (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
   - Added shape inference and coordinate packing for `texturecube`, `texture2d_array`, `texture3d`, `depth2d`, `@air.sample_depth_*` (`OpImageSampleDrefImplicitLod` / `ExplicitLod`), `@air.gather_*` (`OpImageGather` / `OpImageDrefGather`), and `@air.get_width_*` / `get_height_*` / `get_num_mip_levels_*` (`OpImageQuerySizeLod`, `OpImageQueryLevels` with `ImageQuery` capability).
9. **Metal `[[function_constant(N)]]` Specialization Constants (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
   - Emitted `OpSpecConstantTrue` / `OpSpecConstantFalse` / `OpSpecConstant` decorated with `SpecId = N` (`RenderBox`, `CoreRE`, `VFX`).
10. **Function-Local `alloca` (`SC_FUNCTION` `OpVariable`) (`wsl/air/translate.py`):**
    - Emitted `OpVariable` in the SPIR-V entry block preload section with typed `OpAccessChain` loads/stores (`SceneKit`, `DTGanache`, `DTGTTimeline`).
11. **Multi-Block Structured Control Flow (`OpPhi`, `OpLoopMerge`, `OpSwitch`, `OpUnreachable`) (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
    - Implemented post-dominator `OpSelectionMerge` & back-edge `OpLoopMerge` inference, two-pass `OpPhi` patching aligned to actual emitted SPIR-V predecessors, integer `OpSwitch`, and `OpUnreachable`.
12. **Threadgroup Memory, Workgroup Barriers, & Buffer Atomics (`wsl/air/spirv_emitter.py`, `wsl/air/translate.py`):**
    - Lowered `addrspace(3)` `@global` and `threadgroup` pointer parameters (`SC_WORKGROUP`), `@air.wg.barrier` / `@air.simdgroup.barrier` (`OpControlBarrier`), and `@air.atomic.global.*` / `@air.atomic.local.*` (`OpAtomicIAdd`, `OpAtomicISub`, `OpAtomicExchange`, `OpAtomicCompareExchange`, `OpAtomicUMin`/`UMax`/`SMin`/`SMax`/`And`/`Or`/`Xor`) — bringing the 10-shader synthetic benchmark to **`10 / 10` (`100%`)**.
13. **Expanded Stage Built-ins (`wsl/air/translate.py`):**
    - Added `front_facing` (`FrontFacing`), `point_coord` (`PointCoord`), `sample_id`, `amplification_id`, `indirect_buffer`, `argument_buffer`, `stage_in` compute buffers, `thread_index_in_threadgroup` (`LocalInvocationIndex`), `simdgroup_index_in_threadgroup`, and `threads_per_simdgroup`.
14. **Expanded AIR Math, Bitwise, Derivative, Pack/Unpack, & Helper-Inlining Lowering (`wsl/air/translate.py`):**
    - Added `@air.sign.*`, `popcount`, `clz`/`ctz`, `sincos`, `dfdx`/`dfdy`/`fwidth`, `pack_unorm4x8_to_uint` / `unpack_unorm4x8_to_float` (and `2x16`/`snorm` variants), `@llvm.smin`/`smax`/`umin`/`umax`/`fshl`/`fshr`/`bitreverse`, `.MTL_VISIBLE_FN_REF` stubs, and single-block internal helper function inlining.

---

## 4. Ranked Remaining Failures & Phase 3 Remediation Plan (Part B6)

Across the `561` sampled shaders (`314` passing, `247` failing), remaining failures cluster cleanly into 5 well-defined compiler features ranked by shader impact:

| Rank | Failure Category | Sampled Count | Share of Failures | Representative Shaders | Root Cause & Phase 3 Remediation |
|---:|---|---:|---:|---|---|
| **1** | **Multi-block out-of-line C++ helper calls (`call @_Z...`)** | **88** | `35.6%` | `01_RenderBox::accumulator_coverage_fragment` (`@_ZN2RB6Shader17accumulator_shape...`), `23_DTGanache::lineSegmentFragmentShader` (`@_ZL21dashedSegmentCoverage...`), `24_DTGanacheImageProcessor::image_fragment_float` (`@_Z16image_fragment_T...`), `21_RealityCoreTextureProcessing::re::generatePrefilteredDiffuseMap` | Currently only single-block internal helper `define`s are inlined (`len(helper.blocks) == 1`). **Fix:** Either emit true SPIR-V `OpFunction` + `OpFunctionCall` for pure value helpers, or run `opt-20 -passes='always-inline'` on the disassembled LLVM-IR module prior to SPIR-V lowering (eliminating all internal helper calls in one pass). |
| **2** | **By-value struct / argument-buffer parameter ABI (`%0` struct & nested ptr-in-struct GEP)** | **76** | `30.8%` | `15_CoreImage_PortraitBlurV2::_blurmap_x_smoothing` (`%struct.coreimage::sampler`), `06_CoreRE_custom::realitykit::surface::api::time` (`%struct.REFragmentArguments`), `08_CoreRE_mxi::vsPlanarBreakthroughPrepass`, `19_RealityCoreDeformation::renormalizeV2` | Stitchable CoreImage/RealityKit functions pass `coreimage::sampler` or Metal 3 argument-buffer structs containing device pointers by value or unnamed `%0` parameter slots. **Fix:** Assign synthetic `%0..%N` names using LLVM's exact unnamed-value counter (accounting for unnamed basic blocks) and flatten Metal argument-buffer structs into `PhysicalStorageBufferAddresses` (`VK_KHR_buffer_device_address`) or bound `StorageBuffer` descriptors. |
| **3** | **Shared `OpSelectionMerge` target across nested short-circuit branches** | **34** | `13.8%` | `14_CoreImage_macos_default::computeXFocalPlaneWeights`, `25_DTGanacheImageViewer::edgeLineFragmentShader`, `12_ShaderGraph_MaterialX_Common::ND_realitykit_light_spill_specular_surface`, `05_CoreRE_default::horizontalGaussianBlur` | SPIR-V structured CFG rules forbid two `OpSelectionMerge` headers from naming the same merge block (`Block '%bb_X' is already a merge block for another header`), which Clang emits for `if (a && b)`. **Fix:** When two selection headers resolve to the same post-dominator `M`, insert a 2-instruction trampoline block (`%tramp -> OpBranch %M`) as the inner header's merge target and update `%M`'s `OpPhi` predecessor list. |
| **4** | **Type-width edge cases in vector `FMix` / `FDiv` / dynamic `extractelement`** | **23** | `9.3%` | `03_IconRendering_macos::glassHighlight` (`FDiv` scalar/vec promotion), `17_CoreImage_sdk_fat::linear_to_srgb` (`FMix` bool-select vs float blend), `23_DTGanache::squircleFragmentShader` | LLVM IR occasionally mixes `<N x i1>` masks in `select` or scalar-by-vector `fdiv` splats where one operand lowered to a different vector width. **Fix:** Coerce operands via `_coerce_binop_operands` before `GLSL_FMIX` / `OP_F_DIV` and handle variable `insertelement`/`shufflevector` constant expressions. |
| **5** | **Pointer `OpPhi` (`SPV_KHR_variable_pointers`) & Raytracing Intersection Types** | **26** | `10.5%` | `05_CoreRE_default::realitykit::fsSurfacePbr` (`phi ptr addrspace(1)`), `11_VFX_default::sphereIntersectionFunction` (`type=6` intersection) | Logical SPIR-V 1.3 disallows `OpPhi` on `StorageBuffer` pointers without `VariablePointersStorageBuffer`, and `MTLFunctionTypeIntersection` (`type=6`) uses ray-query/intersection intrinsics. **Fix:** Lower word-addressed buffer pointers to integer byte-offset `OpPhi`s (`u32` byte offset against a common buffer variable) or enable `Capability VariablePointersStorageBuffer`. |

---

## 5. End-to-End Integration with `libswiftCore` SwiftUI Glue (Part C1)

`wsl/tests/libswiftcore-metal-glue-test.py` validates the full stack tying Part A (`libswiftCore_additions.so`) and Part B (`wsl/air/translate.py` + `metal_shim` + Vulkan) together:

1. **Host FFI + Live Vulkan Render Verification:**
   - Loads `libswiftCore_additions.so`, registers `DummyMetalHarness(use_vulkan=True)` callbacks with `_swiftcore_swiftui_register_metal_hooks`, invokes `SwiftUI._MetalRenderLayer.device` (`_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ`) and `commandQueue` (`_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ`), compiles a `.metallib` vertex+fragment shader pair through `wsl/air/translate.py` into SPIR-V, renders a green triangle into a `16×16` `MTLPixelFormatBGRA8Unorm` texture on the host Vulkan GPU, and verifies pixel readback (`G == 255`, exterior `(0, 0, 0, 255)`).
2. **Compiled ARM64 Mach-O Guest Smoke Test (Unicorn + `HostBridge`):**
   - Compiles an ARM64 macOS Mach-O executable (`clang-15 -target arm64-apple-macos11`) linking against `libswiftCore.dylib` (`_SwiftStdlibVersion.current` + `SwiftUI._MetalRenderLayer.{device,commandQueue}`) and Objective-C `objc_msgSend`, executes it inside `Unicorn` ARM64 + `HostBridge` + `attach_to_bridge`, creates a live Vulkan-backed `MTLDevice` → `MTLCommandQueue` → `MTLCommandBuffer`, commits it, and verifies `MTLCommandBufferStatusCompleted == 4`.
