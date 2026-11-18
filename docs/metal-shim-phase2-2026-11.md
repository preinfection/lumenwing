# Metal -> Vulkan Phase 2 Architecture, Coverage, & Gap Report (`2026-11`)

- **Date:** 2026-11-17
- **Branch:** `feat/metal-shim-phase2-2026-11` (stacked on `feat/metal-shim-2026-11`)
- **End-to-End 256x256 Red Clear Hero Test (`wsl/tests/metal-end-to-end-clear-test.py`):** **PASSING** (pixel-perfect across all 65,536 pixels in both `RGBA8Unorm` and `BGRA8Unorm`, plus `MTLHeap`-backed texture + vertex-buffered quad).
- **SPIR-V Translator Coverage (10-Shader `.metallib` Fixture Set):** **90.0% (9 / 10)** validated with Khronos `spirv-val --target-env vulkan1.3` and `vkCreateShaderModule`.
- **Bonus Unmodified Apple Production `.metallib` Probe (`Xcode 27.2` `DTGanacheImageViewer`):** **42.9% (9 / 21)** passing `spirv-val --target-env vulkan1.3`.

---

## 1. Phase 2 Architecture

Phase 2 replaces the Phase 1 null-driver stubs along the critical rendering path with real host Vulkan objects and an AIR-to-SPIR-V 1.3 shader compiler:

```text
  MetalShim (wsl/arm64_metal_shim.py)
   |
   +--> 2.A Memory & Resources
   |     |-- wsl/metal_heap_impl.py     : VulkanDeviceContext (VkDevice, VkQueue, VkCommandPool)
   |     |                                + VMA-style VulkanMemoryPool & VulkanHeapImpl (MTLHeap)
   |     |-- wsl/metal_buffer_impl.py   : VulkanBufferImpl (VkBuffer, Shared/Managed/Private,
   |     |                                contents, didModifyRange:, synchronizeResource)
   |     +-- wsl/metal_texture_impl.py  : VulkanTextureImpl (VkImage + VkImageView, multi-mip,
   |                                      replaceRegion:..., getBytes:...)
   |
   +--> 2.B AIR -> SPIR-V 1.3 Compiler
   |     |-- wsl/air/parser.py          : MTLB (.metallib) + 0x0B17C0DE Darwin bitcode unwrap
   |     |                                + llvm-dis AIR metadata & SSA IR parser
   |     |-- wsl/air/spirv_emitter.py   : Deduplicated SPIR-V 1.3 binary builder + spirv-val runner
   |     +-- wsl/air/translate.py       : AIR -> SPIR-V lowering + descriptor/stage IO reflection
   |
   +--> 2.C Pipelines & Command Execution
         |-- wsl/metal_pipeline_impl.py : VulkanLibraryImpl, VulkanFunctionImpl,
         |                                VulkanRenderPipelineStateImpl (VkShaderModule,
         |                                VkDescriptorSetLayout[2], VkPipelineLayout, VkPipeline)
         +-- wsl/metal_command_impl.py  : VulkanCommandQueueImpl, VulkanCommandBufferImpl,
                                          VulkanRenderCommandEncoderImpl, VulkanBlitCommandEncoderImpl
```

### Key Engineering Decisions

1. **VMA-Equivalent Pooled Block Allocator (`wsl/metal_heap_impl.py`):**
   - Groups suballocations into per-memory-type `VkDeviceMemory` slabs using an ordered free-list with alignment padding, remainder splitting, and immediate neighbor coalescing on `free()`.
   - Persistently maps `HOST_VISIBLE` slabs once per `VkDeviceMemory` block (`mapped_ptr = mapped_base + offset`), avoiding Vulkan's single-active-`vkMapMemory`-per-allocation restriction while supporting arbitrary suballocated `MTLBuffer`s.
   - Oversized allocations (`> block_size // 2`) automatically take a dedicated `VkDeviceMemory` path. `VulkanHeapImpl` supports both `MTLHeapTypeAutomatic` and `MTLHeapTypePlacement` (byte-offset aliasing).
2. **Unified `{ RuntimeArray<T> }` `StorageBuffer` Lowering (`wsl/air/translate.py`):**
   - Vertex and Compute resources bind in `DescriptorSet = 0`; Fragment resources bind in `DescriptorSet = 1`.
   - Metal `[[buffer(N)]]` maps to `binding = N` (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER` wrapping a `Block`-decorated `{ RuntimeArray<ElemType> }`), handling both indexed `device T*` arrays and `constant Uniforms&` single-element structs uniformly via `OpAccessChain`.
   - Metal `[[texture(T)]]` maps to `binding = 32 + T` (`VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER`).
   - Integer widths (`i8`/`i16`/`i32`/`i64`) lower to 32-bit SPIR-V integers in `Logical GLSL450` mode so shaders run on baseline Vulkan devices without requiring `Int8`/`Int16`/`Int64` hardware capabilities.
3. **Deferred Pre-Pass Barrier Emission (`wsl/metal_command_impl.py`):**
   - Metal allows `setFragmentTexture:atIndex:` *after* `renderCommandEncoderWithDescriptor:`, whereas Vulkan forbids non-self `vkCmdPipelineBarrier` layout transitions inside an active `VkRenderPass`.
   - `VulkanRenderCommandEncoderImpl` stages draw commands and, at `endEncoding`, emits all sampled-texture `SHADER_READ_ONLY_OPTIMAL` transitions and host-buffer flushes **before** `vkCmdBeginRenderPass`, then records dynamic viewport/scissor, descriptor-set writes, `vkCmdDraw` calls, and `vkCmdEndRenderPass`.

---

## 2. Real Vulkan vs. Still-Stubbed Metal Classes

| Metal Protocol / Class | Phase 2 Status | Backing Host Vulkan Objects | Still Stubbed / Deferred |
|---|---|---|---|
| `MTLDevice` | **REAL** | `VkInstance`, `VkPhysicalDevice`, `VkDevice`, `VulkanMemoryPool` | Async `*WithCompletionHandler:`, runtime MSL source compiler (`newLibraryWithSource:...`), raytracing |
| `MTLBuffer` | **REAL** | `VkBuffer` + pooled/heap `VkDeviceMemory`, `vkMapMemory`, `vkFlushMappedMemoryRanges`, `vkInvalidateMappedMemoryRanges` | Zero-copy `mem_map_ptr` alias into Unicorn guest VM (`HostBridge` currently mirrors guest buffer RAM) |
| `MTLTexture` | **REAL** | `VkImage` + `VkImageView` + `VkDeviceMemory`, staging `vkCmdCopyBufferToImage` / `vkCmdCopyImageToBuffer` | 3D/cube array views, MSAA resolve attachments, `IOSurface` shared backing sync |
| `MTLHeap` | **REAL** | Dedicated `VkDeviceMemory` slab (`Automatic` coalescing + `Placement` offset aliasing) | Cross-queue hazard tracking fences |
| `MTLLibrary` / `MTLFunction` | **REAL** | `MTLB` parser + `llvm-dis` + AIR->SPIR-V 1.3 translator (`VulkanLibraryImpl` / `VulkanFunctionImpl`) | `MTLFunctionConstantValues` specialization constants, linked dynamic libraries |
| `MTLRenderPipelineState` | **REAL** | `VkShaderModule` (VS+FS), `VkDescriptorSetLayout` (Set 0 & Set 1), `VkPipelineLayout`, `VkRenderPass`, `VkPipeline` | `MTLVertexDescriptor` `[[stage_in]]` attribute remapping, depth/stencil attachment formats, MRT (`colorAttachments[1..7]`) |
| `MTLCommandQueue` | **REAL** | `VkQueue` + resettable `VkCommandPool` | Multi-queue priority classes |
| `MTLCommandBuffer` | **REAL** | Primary `VkCommandBuffer` + `VkFence` (`vkQueueSubmit`, `vkWaitForFences`) + transient pool cleanup | Guest `addScheduledHandler:` / `addCompletedHandler:` block callbacks, `presentDrawable:` -> `WindowServer` |
| `MTLRenderCommandEncoder` | **REAL** | `vkCmdBeginRenderPass`, `vkCmdBindPipeline`, `vkUpdateDescriptorSets`, `vkCmdBindDescriptorSets`, `vkCmdDraw`, `vkCmdEndRenderPass` | Indexed draws (`drawIndexedPrimitives:...`), `setVertexBytes:` / `setFragmentBytes:` push constants, depth/stencil dynamic state |
| `MTLBlitCommandEncoder` | **PARTIAL (REAL buffer copy & sync)** | `vkCmdCopyBuffer`, `VkBufferMemoryBarrier` + host cache invalidation (`synchronizeResource:`) | `copyFromTexture:...`, `generateMipmapsForTexture:`, `fillBuffer:range:value:` via encoder |
| `MTLComputePipelineState` / `MTLComputeCommandEncoder` | **SPIR-V READY / STUB DISPATCH** | Translator emits valid `GLCompute` SPIR-V (`compute_saxpy_buffer_cs`); shim dispatch remains Phase 1 stub | `vkCreateComputePipelines` + `vkCmdDispatch` wiring in `metal_command_impl.py` |
| `MTLSamplerState` / `MTLDepthStencilState` | **STUB** (default linear sampler active) | `VulkanDeviceContext.default_sampler` (`VkSampler`) | Per-slot custom `VkSampler` binding, depth/stencil state application |
| `MTLEvent` / `MTLSharedEvent` / `MTLFence` | **STUB** | Handle & `signaledValue` state tracking | `VK_SEMAPHORE_TYPE_TIMELINE` & `VkEvent` |
| `CAMetalLayer` / `MTLDrawable` | **PARTIAL** | `nextDrawable` allocates a real `VkImage`-backed `MTLTexture` | Copy-out to `arm64_iosurface.py` / `arm64_windowserver.py` on present |

---

## 3. SPIR-V Translator Coverage Report

### 3.1 Representative 10-Shader `.metallib` Fixture Suite (`9 / 10 = 90.0%`)

Tested in `wsl/tests/air-translate-e2e-test.py` (`TestAIRTranslateE2E.test_ten_shader_metallib_fixture_suite_coverage`), assembled with `llvm-as` into Darwin-wrapped AIR bitcode inside an `MTLB` `.metallib` container and validated with both **`spirv-val --target-env vulkan1.3`** and **`vkCreateShaderModule`**:

| # | Shader Entry Point | Stage | AIR Features Exercised | `spirv-val` + `VkShaderModule` |
|---:|---|---|---|---|
| 1 | `clear_fullscreen_vertex` | `vertex` | `[[vertex_id]]`, bitwise `and`/`shl`, `uitofp`, `fadd`, `insertelement`, `[[position]]` | **PASS** |
| 2 | `clear_solid_red_fragment` | `fragment` | Constant `<4 x float>` red output, `OriginUpperLeft`, `[[color(0)]]` | **PASS** |
| 3 | `vertex_buffer_color_vs` | `vertex` | `device const ColoredVertex* [[buffer(0)]]`, `zext`, struct `getelementptr`, `load`, `insertvalue`, stage-out `Location 0` | **PASS** |
| 4 | `passthrough_interpolated_fs` | `fragment` | Interpolated `air.fragment_input` (`Location 0`), alpha channel `insertelement` | **PASS** |
| 5 | `uniform_transform_2d_vs` | `vertex` | Vertex `buffer(0)` + constant `TransformUniforms [[buffer(1)]]`, `fmul`, `fadd`, `shufflevector` | **PASS** |
| 6 | `textured_tint_2d_fs` | `fragment` | `texture2d<float> [[texture(0)]]`, `sampler`, `@air.sample_texture_2d.v4f32`, tuple `extractvalue`, uniform tint | **PASS** |
| 7 | `procedural_mix_clamp_fs` | `fragment` | `@air.fast_fmax.f32`, `@air.fast_fabs.f32`, `@air.fast_clamp.f32`, `@air.mix.v4f32` (`GLSL.std.450`) | **PASS** |
| 8 | `alpha_cutout_discard_fs` | `fragment` | Multi-block CFG (`fcmp olt`, `OpSelectionMerge`, `OpBranchConditional`, `@air.discard_fragment` -> `OpKill`) | **PASS** |
| 9 | `compute_saxpy_buffer_cs` | `compute` | `!air.kernel`, `[[thread_position_in_grid]]` (`GlobalInvocationId`), read/write `StorageBuffer` `load` + `store`, `LocalSize` | **PASS** |
| 10 | `compute_threadgroup_atomic_hist_cs` | `compute` | `metal::_atomic` + `@air.wg.barrier` + `@air.atomic.global.add.s.i32` | **EXPECTED FAIL** (`UnsupportedAIRFeatureError`) |

### 3.2 Unmodified Xcode 27.2 `.metallib` Probe (`9 / 21 = 42.9%`)

Against Apple's shipping `DTGanacheImageViewer.framework/Versions/A/Resources/default.metallib` (`air64_v26`, `metalfe-32023.922.4`), **9 of 21** shaders (`edgeVertexShader`, `edgeFragmentShader`, `imageVertexShader`, `stencilVertexShader`, `stencilFragmentShader`, `checkerboardVertexShader`, `checkerboardFragmentShader`, `emptyFragmentShader`, `gridVertexShader`) translate directly to SPIR-V 1.3 and pass `spirv-val --target-env vulkan1.3`.

---

## 4. First Known Failures & Next Steps

1. **Workgroup Barriers & Atomic Intrinsics (`compute_threadgroup_atomic_hist_cs`, `findNonZeroAverage_*`):**
   - *Failure:* `UnsupportedAIRFeatureError: AIR atomic buffer operations are not yet lowered to SPIR-V` / `@air.wg.barrier`.
   - *Fix for Phase 3:* Lower `@air.wg.barrier` to `OpControlBarrier(Workgroup, Workgroup, AcquireRelease | WorkgroupMemory)` and `@air.atomic.global.*` / `@air.atomic.local.*` to `OpAtomicIAdd` / `OpAtomicExchange` / `OpAtomicStore`.
2. **SSA `phi` Nodes in Diamond/Loop CFGs (`edgeLineFragmentShader`, `notableValueFragmentShader`):**
   - *Failure:* `UnsupportedAIRFeatureError: Unsupported AIR instruction opcode 'phi'`.
   - *Fix for Phase 3:* Two-pass block lowering that emits `OpPhi` with `(value_id, pred_block_label_id)` pairs after predecessor blocks are translated (plus `OpLoopMerge` for back-edges).
3. **Texture Array & Null-Check Intrinsics (`imageFragmentShader`, `postGlowFragmentShader`, `stencilLineFragmentShader`):**
   - *Failure:* `@air.get_width_texture_2d_array`, `@air.get_array_size_texture_2d_array`, and `@air.is_null_texture_2d`.
   - *Fix for Phase 3:* Add `arrayed=1` `OpTypeImage` support (`Dim2D`, `arrayed=1`) + `OpImageQuerySizeLod` `.z` extraction for array layer count.
4. **Indexed Draws, `set*Bytes:` Push Constants, & `IOSurface` Presentation:**
   - Wire `vkCmdBindIndexBuffer` + `vkCmdDrawIndexed` in `wsl/metal_command_impl.py`, transient ring-buffer uploads for `setVertexBytes:length:atIndex:` / `setFragmentBytes:length:atIndex:`, and `presentDrawable:` pixel copy into `wsl/arm64_iosurface.py` (`Surface.region`) so rendered Metal frames appear in `arm64_windowserver.py`.
