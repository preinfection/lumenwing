# Metal -> Vulkan Shim Design & Scaffolding (`2026-11`)

- **Date:** 2026-11-17
- **Branch:** `feat/metal-shim-2026-11`
- **Owned files (all new):**
  - `wsl/vulkan_bridge.py` — thin `ctypes` wrapper over the host Vulkan loader (`VkInstance`, `VkPhysicalDevice` enumeration, capability inspection, and deterministic device selection).
  - `wsl/arm64_metal_shim.py` — Apple `Metal.framework` C entry points, Objective-C protocol/descriptor dispatch table, stateful logging null driver, standalone `DummyMetalHarness`, and `HostBridge` integration (`attach_to_bridge`).
  - `wsl/tests/metal-shim-test.py` — isolated import check, Apple `@encode`/selector conformance checks, exhaustive callable stub coverage, WSLg Vulkan integration test, and Unicorn ARM64 Mach-O guest test.
  - `docs/metal-shim-2026-11.md` — this design and handoff specification.

---

## 1. Architectural Rationale

Emulating Apple's proprietary GPU stack from the bottom up (`IOAccelerator` / `IOGraphicsAccelerator2` user clients in `wsl/arm64_iokit.py` + Apple's user-space `AGXMetalG*` driver bundles + AGX machine code) is intractable and couples `Lumenwing` to undocumented per-generation Apple Silicon command-ring formats.

Instead, `Lumenwing` intercepts at the **public `Metal.framework` + `CAMetalLayer` Objective-C / C ABI boundary** and routes directly to **host Vulkan**:

1. **Prior art (`steelbrain/reims-vgpu` + `metal2vulkan`):** Proved that sanitized Apple Intermediate Representation (`AIR` bitcode inside `.metallib`) can be lowered via a structured LLVM-IR emitter into Vulkan-compliant `OpCapability Shader` / Logical GLSL450 `SPIR-V` at **97% byte-exact equivalence**, bypassing brittle OpenCL SPIR-V paths.
2. **Structural alignment:** Metal and Vulkan 1.3 share explicit command buffers, immutable pipeline state objects (`MTLRenderPipelineState` / `MTLComputePipelineState` <-> `VkPipeline`), explicit render-pass load/store actions (`MTLRenderPassDescriptor` <-> Vulkan 1.3 Dynamic Rendering `VkRenderingInfo`), explicit memory heaps (`MTLHeap` <-> `VkDeviceMemory`), and monotonic 64-bit timeline events (`MTLSharedEvent` <-> `VK_SEMAPHORE_TYPE_TIMELINE`).
3. **WSLg / Host integration:** Inside WSL2, `libvulkan.so.1` exposes Vulkan directly to Python/C on the host side of the Unicorn boundary (via Mesa `dzn` over `/usr/lib/wsl/lib/libd3d12.so` when hardware D3D12 ICDs are installed, native Linux GPU ICDs, or Mesa `llvmpipe` Vulkan 1.4 CPU rasterization out of the box). Presentation routes back into `Lumenwing`'s existing `wsl/arm64_iosurface.py` and `wsl/arm64_windowserver.py` rather than creating a disconnected X11/Wayland window.

```text
  ARM64 Guest Mach-O (AppKit / MetalKit / SwiftUI / CoreImage / Xcode)
        |
        |  _MTLCreateSystemDefaultDevice / _objc_msgSend / CAMetalLayer
        v
  wsl/arm64_bridge.py (HostBridge) + wsl/arm64_metal_shim.py (MetalShim)
        |
        +-- [Phase 1: Implemented] Dispatch Table + Handle Arena + Call Logger
        +-- [Phase 2: Next]        metal2vulkan FFI (.metallib AIR -> SPIR-V)
        +-- [Phase 2: Next]        IOSurface <-> VkImage readback/shared memory
        v
  wsl/vulkan_bridge.py (ctypes libvulkan.so.1 / vulkan-1.dll)
        |
        v
  WSLg / Host Vulkan Driver (Dozen D3D12 / Native ICD / Mesa llvmpipe)
```

---

## 2. Metal Object -> Vulkan Object Mapping Plan

### 2.1 Core Object & Lifecycle Mapping

| Metal API Object / Entry Point | Host Vulkan Counterpart(s) | Key Translation Rules & Semantic Notes |
|---|---|---|
| `MTLCreateSystemDefaultDevice` / `MTLCopyAllDevices` | `VkInstance` + `vkEnumeratePhysicalDevices` | Negotiate Vulkan 1.3; rank `DISCRETE_GPU > INTEGRATED_GPU > VIRTUAL_GPU > CPU`. Return +1 retained `MTLDevice` handle. |
| `MTLDevice` | `VkPhysicalDevice` + `VkDevice` + `VkPipelineCache` | Enable Vulkan 1.2/1.3 core features: `dynamicRendering`, `synchronization2`, `timelineSemaphore`, `bufferDeviceAddress`, `descriptorIndexing`, `scalarBlockLayout`, `shaderSampledImageArrayNonUniformIndexing`. |
| `MTLCommandQueue` | `VkQueue` + per-thread `VkCommandPool` + timeline `VkSemaphore` | Metal guarantees in-order submission across `enqueue` / `commit` calls on one queue. Track a monotonic `uint64_t` submission counter per queue. |
| `MTLCommandBuffer` | `VkCommandBuffer` (`PRIMARY`) + completion `VkFence` / timeline value | Metal command buffers are single-use (`NotEnqueued -> Enqueued -> Committed -> Scheduled -> Completed`). Allocate from a ring of recyclable `VkCommandPool`s once the completion value passes. |
| `MTLRenderPassDescriptor` + `MTLRenderCommandEncoder` | `vkCmdBeginRendering` / `vkCmdEndRendering` (`VkRenderingInfo`) | Prefer **Vulkan 1.3 Dynamic Rendering** (`VK_KHR_dynamic_rendering`) over combinatorial `VkRenderPass` + `VkFramebuffer` caches. Map `MTLLoadAction` (`DontCare/Load/Clear`) -> `VkAttachmentLoadOp` and `MTLStoreAction` -> `VkAttachmentStoreOp` (+ `resolveImageView` for MSAA resolve). |
| `MTLComputeCommandEncoder` | `vkCmdBindPipeline(COMPUTE)` + `vkCmdDispatch` / `vkCmdDispatchIndirect` | Metal `dispatchThreads:threadsPerThreadgroup:` allows non-uniform grid sizes; lower either via SPIR-V bounds guard + `ceil(threads / groupSize)` or `VK_EXT_shader_object` / specialization constants. |
| `MTLBlitCommandEncoder` | `vkCmdCopyBuffer*`, `vkCmdCopyImage*`, `vkCmdBlitImage`, `vkCmdFillBuffer` | Insert `vkCmdPipelineBarrier2` around transfer operations when resources use `MTLHazardTrackingModeTracked` (default). `generateMipmapsForTexture:` expands to a per-mip `vkCmdBlitImage` chain (`LINEAR`). |
| `MTLBuffer` | `VkBuffer` + `VkDeviceMemory` + persistent `vkMapMemory` | Create with `VK_BUFFER_USAGE_TRANSFER_SRC/DST | UNIFORM | STORAGE | VERTEX | INDEX | INDIRECT | SHADER_DEVICE_ADDRESS`. Expose `vkGetBufferDeviceAddress` as `MTLBuffer.gpuAddress`. |
| `MTLTexture` | `VkImage` + `VkDeviceMemory` + default `VkImageView` | Texture views (`newTextureViewWithPixelFormat:...`) allocate lightweight `VkImageView`s aliasing the parent `VkImage` with overridden `VkFormat`, `VkImageSubresourceRange`, and `VkComponentMapping` (`swizzle`). |
| `MTLLibrary` (`.metallib` / MSL) | Parsed `MTLB` container -> `metal2vulkan` -> `VkShaderModule` | Extract per-function AIR bitcode streams, translate AIR -> SPIR-V via `metal2vulkan`, validate with `spirv-val` in debug mode, and pass to `vkCreateShaderModule`. |
| `MTLFunction` + `MTLFunctionConstantValues` | Entry point name + `VkSpecializationInfo` | Metal `[[function_constant(idx)]]` maps 1:1 to SPIR-V `OpSpecConstant*` + `VkSpecializationMapEntry`. |
| `MTLRenderPipelineState` | `VkPipeline` (`GRAPHICS`) + `VkPipelineLayout` + `VkDescriptorSetLayout` | Bake blend factors, color/depth attachment `VkFormat` list (`VkPipelineRenderingCreateInfo`), MSAA sample count, and vertex input layout. Keep viewport, scissor, cull mode, front face, depth bias, blend constants, and stencil reference **dynamic** (`VK_DYNAMIC_STATE_*`). |
| `MTLComputePipelineState` | `VkPipeline` (`COMPUTE`) + `VkPipelineLayout` | Map `threadExecutionWidth` from `VkPhysicalDeviceSubgroupProperties.subgroupSize`. |
| `MTLVertexDescriptor` | `VkPipelineVertexInputStateCreateInfo` | Remap Metal vertex buffer slots (`0..30`, often starting at `30` downward in Xcode/MetalKit templates) into compact Vulkan vertex binding indices `0..N-1` while keeping buffer-table metadata for `setVertexBuffer:offset:atIndex:`. |
| `MTLSamplerState` | `VkSampler` | Cache deduplicated `VkSampler` handles by descriptor hash; `normalizedCoordinates = NO` maps to `unnormalizedCoordinates = VK_TRUE`. |
| `MTLDepthStencilState` | Dynamic depth/stencil state tuple | Apply on `setDepthStencilState:` via Vulkan 1.3 extended dynamic state (`vkCmdSetDepthTestEnable`, `vkCmdSetDepthWriteEnable`, `vkCmdSetDepthCompareOp`, `vkCmdSetStencilTestEnable`, `vkCmdSetStencilOp`) so PSOs do not explode across depth-stencil permutations. |
| `MTLHeap` | Dedicated `VkDeviceMemory` + TLSF/offset suballocator | `MTLHeapTypeAutomatic` uses a host-side TLSF suballocator over one `VkDeviceMemory`; `MTLHeapTypePlacement` binds directly at caller `offset` via `vkBindBufferMemory` / `vkBindImageMemory`. |
| `MTLEvent` / `MTLSharedEvent` | `VkSemaphore` (`VK_SEMAPHORE_TYPE_TIMELINE`) | Exact semantic match: `encodeWaitForEvent:value:` -> `VkSemaphoreSubmitInfo` wait; `encodeSignalEvent:value:` -> signal; CPU `signaledValue` getter/setter -> `vkGetSemaphoreCounterValue` / `vkSignalSemaphore`. |
| `MTLFence` | `VkEvent` (`vkCmdSetEvent2` / `vkCmdWaitEvents2`) | Synchronizes producer/consumer passes across encoders within the same queue when resources use `MTLHazardTrackingModeUntracked`. |
| `CAMetalLayer` + `CAMetalDrawable` + `MTLTexture(iosurface:)` | `VkImage` <-> `arm64_iosurface.Surface` (`SurfaceRegion`) | Back each drawable texture with an `IOSurface` (`arm64_iosurface.Manager`). On `presentDrawable:` + `commit`, copy/blit rendered BGRA8 pixels into `Surface.region.address`, bump `surface.generation`/`seed`, and notify `arm64_windowserver.py` / `arm64_surface_frames.py`. |

### 2.2 Critical Impedance Mismatches & How to Handle Them

1. **Coordinate System (NDC & Viewport Y-Flip):**
   - Metal clip space has **Y pointing up** and depth `Z in [0, 1]`, with top-left texture/framebuffer origin `(0, 0)`.
   - Vulkan clip space has **Y pointing down** and depth `Z in [0, 1]`, with top-left framebuffer origin `(0, 0)`.
   - **Solution:** Use Vulkan 1.1+ negative viewport height (`y = viewport.originY + viewport.height`, `height = -viewport.height`) in `setViewport:` so rasterization matches Metal's winding and top-left origin without rewriting shaders, and invert `MTLWindingClockwise` <-> `MTLWindingCounterClockwise` accordingly when negative height is active.
2. **Flat Per-Stage Binding Tables vs `VkDescriptorSet`:**
   - Metal binds buffers (`0..30`), textures (`0..127`), and samplers (`0..15`) independently per stage (`setVertex*`, `setFragment*`, `setCompute*`), plus inline immediate bytes via `setVertexBytes:length:atIndex:` / `setFragmentBytes:length:atIndex:` (up to 4 KiB).
   - **Solution:**
     - Reserve descriptor set `0` for Vertex bindings, set `1` for Fragment bindings, and set `0` for Compute bindings (or use `VK_KHR_push_descriptor` / ring-allocated descriptor buffers).
     - Route small `set*Bytes:` (<= 128 B) to `vkCmdPushConstants` when shader reflection permits, and spill larger `set*Bytes:` blocks into a per-command-buffer host-visible ring `VkBuffer` bound as a dynamic uniform/storage buffer.
3. **Storage Modes on Non-UMA Hosts:**
   - Apple Silicon guests frequently assume `hasUnifiedMemory == YES` and allocate `MTLStorageModeShared` resources.
   - On discrete GPUs or D3D12 Dozen where `HOST_VISIBLE | HOST_COHERENT` and `DEVICE_LOCAL` may be distinct heaps, allocate `MTLStorageModeShared` buffers in `HOST_VISIBLE | HOST_COHERENT` memory (preferring `DEVICE_LOCAL | HOST_VISIBLE` ReBAR/UMA heaps when available) and `MTLStorageModePrivate` textures/buffers in `DEVICE_LOCAL` memory.

---

## 3. What Was Implemented & Stubbed in This Skeleton

### 3.1 `wsl/vulkan_bridge.py` (Real Host Vulkan FFI)
- Zero-dependency `ctypes` bindings verified byte-for-byte against `/usr/include/vulkan/vulkan_core.h` on 64-bit Linux/WSL (`sizeof(VkApplicationInfo) == 48`, `sizeof(VkInstanceCreateInfo) == 64`, `sizeof(VkPhysicalDeviceProperties) == 824` with `limits` at `+296` and `sparseProperties` at `+800`, `sizeof(VkPhysicalDeviceMemoryProperties) == 520` with `memoryHeaps` at `+264`).
- Resolves Vulkan entry points through `vkGetInstanceProcAddr` with direct `CDLL` fallback.
- Negotiates up to Vulkan 1.3 (`vkEnumerateInstanceVersion`), enumerates instance layers/extensions, creates a real `VkInstance`, enumerates `VkPhysicalDevice` handles, extracts limits/queue families/device-local heap sizes/unified-memory capability, and deterministically picks the best graphics-capable device (`rank_physical_devices`).
- **Live WSL2 verification on this machine:** `libvulkan.so.1` (`1.3.275`) creates a `VkInstance` and selects `llvmpipe (LLVM 20.1.2, 256 bits)` (`apiVersion=1.4.318`, `graphicsQueueFamily=0`, `computeQueueFamily=0`, `deviceLocalBytes=8,193,175,552`, `hasUnifiedMemory=True`). Note: `/usr/lib/wsl/lib/libd3d12.so` is present on this host; if Mesa's `libvulkan_dzn.so` ICD is installed later, `rank_physical_devices` will automatically prefer the `VIRTUAL_GPU`/`INTEGRATED_GPU`/`DISCRETE_GPU` adapter over `CPU` (`llvmpipe`).

### 3.2 `wsl/arm64_metal_shim.py` (Dispatch Table + Null Driver + Bridge Hook)
- **5 C Framework Entry Points (`METAL_C_ENTRYPOINTS`):**
  - `MTLCreateSystemDefaultDevice`, `MTLCopyAllDevices`, `MTLCopyAllDevicesWithObserver`, `MTLRemoveDeviceObserver` (`Metal.framework`), and `CGDirectDisplayCopyCurrentMetalDevice` (`CoreGraphics.framework`).
- **42 Metal / QuartzCore Protocols & Descriptor Classes (+ 3 base Foundation classes = 45 dispatch tables, 1,535 selector entries):**
  - Core required protocols: `MTLDevice`, `MTLCommandQueue`, `MTLCommandBuffer`, `MTLBuffer`, `MTLTexture`, `MTLRenderPipelineState`, `MTLRenderCommandEncoder`.
  - Supporting protocols & classes: `MTLResource`, `MTLCommandEncoder`, `MTLLibrary`, `MTLFunction`, `MTLArgumentEncoder`, `MTLComputePipelineState`, `MTLComputeCommandEncoder`, `MTLBlitCommandEncoder`, `MTLSamplerState`, `MTLDepthStencilState`, `MTLHeap`, `MTLEvent`, `MTLSharedEvent`, `MTLFence`, `MTLDrawable`, `CAMetalLayer`, plus `MTLTextureDescriptor`, `MTLRenderPipelineDescriptor`, `MTLRenderPipelineColorAttachmentDescriptor`, `MTLRenderPassDescriptor`, `MTLRenderPassAttachmentDescriptor`, `MTLAttachmentDescriptorArray`, `MTLVertexDescriptor`, `MTLSamplerDescriptor`, `MTLDepthStencilDescriptor`, `MTLStencilDescriptor`, `MTLHeapDescriptor`, `MTLCompileOptions`, `MTLCommandBufferDescriptor`, `MTLCommandQueueDescriptor`, `MTLComputePipelineDescriptor`, `MTLFunctionConstantValues`.
- **Stateful Null Driver (`MetalShim`):**
  - Logs **every** C entry call and Objective-C selector call into `MetalShim.call_log` (`MetalCallLogEntry` with monotonic `seq`, `timestamp_ns`, `category`, `target_type`, `selector`, `receiver`, `args`, `result`, and `vulkan_target`), plus `logging.getLogger('macrun.metal')` and optional `log_sink` callbacks.
  - Allocates 64-byte-aligned 64-bit handles in `0x6100000000+` (standalone) or inside guest memory with valid Objective-C `isa` headers (`attach_to_bridge`).
  - Allocates real writable memory for `MTLBuffer.contents` (both in pure Python via `ctypes.create_string_buffer` and in Unicorn guest RAM via `bridge.alloc`), tracks `MTLDevice.currentAllocatedSize`, propagates `MTLTextureDescriptor` dimensions/formats into `MTLTexture`, advances `MTLCommandBuffer.status` (`NotEnqueued -> Enqueued -> Completed`), and populates `MTLDevice` properties from `VulkanBridge` when attached.
  - Fails explicitly with `ValueError` on any unknown/unimplemented Objective-C selector (matching `Lumenwing`'s no-silent-invention policy).

### 3.3 `wsl/tests/metal-shim-test.py` (12/12 Passing)
- `TestShimDummyHarnessLoad`: Verifies clean import in a `-S` isolated subprocess without Unicorn, plus `DummyMetalHarness` symbol/class lookups.
- `TestAppleDispatchTableConformance`: Verifies presence of all required protocols, canonical Apple public Metal header selectors, and `@encode` parameter-count parity against colon arity across every entry in `METAL_DISPATCH_TABLE`.
- `TestEveryStubbedCallCallable`: Invokes every C entry point and every `+class` and `-instance` selector across every protocol/class in `METAL_DISPATCH_TABLE` without crashing, plus a full stateful render + compute + blit + `CAMetalLayer` frame test.
- `TestVulkanBridgeAndWSLgIntegration`: Verifies 64-bit Vulkan struct `sizeof`/offsets, physical-device ranking, and live WSLg Vulkan instance creation + physical device selection + `MetalShim` device property binding.
- `TestHostBridgeARM64Integration`: Compiles a real ARM64 Mach-O probe (`clang-15` + `ld64.lld`) and runs it inside Unicorn via `HostBridge` + `attach_to_bridge`, exercising `_MTLCreateSystemDefaultDevice`, `[MTLBuffer contents]` guest memory writes, render command encoding, commit, and completion status check.

---

## 4. What Remains Unimplemented

1. **Logical `VkDevice`, `VkQueue`, and Command Recording:** `VulkanBridge` stops after `VkInstance` + `VkPhysicalDevice` selection; no `vkCreateDevice`, `vkAllocateMemory`, `vkCreateBuffer`, `vkCreateImage`, or `vkQueueSubmit2` calls are made yet.
2. **Shader Translation (`.metallib` AIR -> SPIR-V & Runtime MSL):** `MTLLibrary` and `MTLFunction` return stub handles; `.metallib` (`MTLB` header) parsing, `metal2vulkan` Rust `cdylib` FFI integration, and `newLibraryWithSource:options:error:` compilation are not yet wired.
3. **Render / Compute / Blit Execution:** Draw, dispatch, and blit calls increment per-encoder counters and log their arguments, but produce no rendered pixels yet (`MTLTexture` pixels stay zeroed).
4. **`IOSurface` & `CAMetalLayer` Presentation Readback:** `newTextureWithDescriptor:iosurface:plane:` and `CAMetalLayer.nextDrawable` record handles and dimensions, but do not yet synchronize pixels with `wsl/arm64_iosurface.py` (`Surface.region`) or trigger `arm64_windowserver.py` frame publication.
5. **Asynchronous Guest Block Callbacks:** `addScheduledHandler:`, `addCompletedHandler:`, `addPresentedHandler:`, and async `*WithCompletionHandler:` store guest block pointers without scheduling ARM64 block invocations through `wsl/arm64_callbacks.py`.
6. **Shared-Cache (`native_runtime=True`) Interposition:** `attach_to_bridge` currently wires bridged `HostBridge` imports (`wsl/arm64_bridge.py`). When running against Apple's `dyld_shared_cache_arm64e` (`wsl/arm64_cache_bridge.py` in `native_runtime=True` mode), `Metal.framework` C exports and ObjC classes in the shared cache must also be aliased/intercepted so Apple's cached `Metal.framework` does not drop down into missing `IOAccelerator` IOKit services.

---

## 5. Priority List for the Next Agent

### P0 — Logical `VkDevice`, Memory Allocator, and Clear/Blit Pixel Proof
1. Extend `wsl/vulkan_bridge.py` with `create_logical_device()` enabling Vulkan 1.3 `dynamicRendering`, `synchronization2`, `timelineSemaphore`, and `bufferDeviceAddress`, plus a `VkCommandPool` and `VkQueue`.
2. Back `MTLBuffer` with real `VkBuffer` + `HOST_VISIBLE | HOST_COHERENT` `VkDeviceMemory` mapped directly into Unicorn guest address space via `machine.mem_map_ptr` (`HostRegion` pattern from `wsl/arm64_iosurface.py`) so guest CPU stores are zero-copy visible to Vulkan!
3. Back `MTLTexture` (`BGRA8Unorm`, `RGBA8Unorm`, `Depth32Float`) with `VkImage` + `VkImageView`, and wire `MTLRenderPassDescriptor` `MTLLoadActionClear` (`clearColor`) -> `vkCmdBeginRendering` + `vkCmdEndRendering` + `getBytes:bytesPerRow:fromRegion:mipmapLevel:` staging readback.
4. **Gate:** Guest ARM64 test clears a 64x64 `BGRA8Unorm` `MTLTexture` to `(R=0.0, G=0.5, B=1.0, A=1.0)`, commits, waits, reads back pixels via `getBytes:...`, and verifies exact BGRA bytes from host Vulkan.

### P1 — `IOSurface` + `CAMetalLayer` -> `WindowServer` Bridge
1. Connect `MTLDevice.newTextureWithDescriptor:iosurface:plane:` and `CAMetalLayer.nextDrawable` to `wsl/arm64_iosurface.py` (`Manager.get` / `Manager.create`).
2. On `MTLCommandBuffer.presentDrawable:` + `commit`, enqueue a `vkCmdCopyImageToBuffer` into a staging buffer (or imported host pointer via `VK_EXT_external_memory_host`), copy into `Surface.region.address`, increment `surface.seed` / `surface.generation`, and publish through `iosurfaces.publish(...)`.
3. **Gate:** Headless ARM64 `CAMetalLayer` guest test publishes a non-empty BGRA frame through `arm64_surface_frames.py`.

### P2 — `.metallib` Parser + `metal2vulkan` AIR-to-SPIR-V FFI
1. Write `wsl/metallib_reader.py` to parse Apple's `MTLB` container header, function list (`NAME`, `TYPE`, `HASH`, `OFFT`), and embedded LLVM bitcode (`BC\xc0\xde` / bitcode wrapper) slices.
2. Build `metal2vulkan` as a Linux x86_64 `cdylib` (`libmetal2vulkan.so`) under `/root/macrun-tools/` and bind its AIR-to-SPIR-V entry point + resource binding reflection table via `ctypes`.
3. Wire `MTLDevice.newLibraryWithData:error:` / `newLibraryWithFile:error:` -> `VkShaderModule`, and `newRenderPipelineStateWithDescriptor:error:` -> `vkCreateGraphicsPipelines` (with negative-height `VkViewport` Y-flip).
4. **Gate:** Compiled `.metallib` vertex + fragment shader renders a colored triangle into an `MTLTexture` / `IOSurface` with >= 99% pixel match against expected output.

### P3 — Resource Binding Tables, Push Constants, and Compute Pipelines
1. Implement per-encoder dirty binding state (`vertexBuffers[31]`, `fragmentBuffers[31]`, `textures[128]`, `samplers[16]`) flushed before each `vkCmdDraw*` / `vkCmdDispatch*` into `VkDescriptorSet`s + ring buffer for `setVertexBytes:` / `setFragmentBytes:`.
2. Wire `MTLVertexDescriptor` -> `VkPipelineVertexInputStateCreateInfo` and `MTLDepthStencilState` / `MTLSamplerState`.
3. Wire `MTLComputePipelineState` + `MTLComputeCommandEncoder` (`dispatchThreadgroups:` / `dispatchThreads:`).
4. **Gate:** Textured quad + compute post-process kernel pass end-to-end on WSLg Vulkan (and install `mesa-vulkan-drivers` Dozen `dzn` ICD if D3D12 hardware acceleration is desired alongside `llvmpipe`).

### P4 — Guest Completion Blocks & Shared-Cache (`CacheBridge`) Interposition
1. Schedule `addScheduledHandler:` and `addCompletedHandler:` Objective-C blocks via `wsl/arm64_callbacks.py` (`Invocation` / `Sequence`) upon `commit` completion.
2. Register `Metal.framework` and `CAMetalLayer` overrides in `wsl/arm64_cache_bridge.py` so apps running in `native_runtime=True` mode (CoreImage, MetalKit, SwiftUI, Xcode) route into `arm64_metal_shim.py` instead of probing `IOAccelerator` in `arm64_iokit.py`.
