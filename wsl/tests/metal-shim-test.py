#!/usr/bin/env python3
"""Coverage suite for `wsl/arm64_metal_shim.py` and `wsl/vulkan_bridge.py`.

Verifies:
1. `arm64_metal_shim` and `vulkan_bridge` load inside an isolated dummy harness
   without Unicorn or external package import errors.
2. `METAL_DISPATCH_TABLE` covers Apple's public `Metal.framework` C entry points
   and Objective-C protocol selectors (`MTLDevice`, `MTLCommandQueue`,
   `MTLCommandBuffer`, `MTLBuffer`, `MTLTexture`, `MTLRenderPipelineState`,
   `MTLRenderCommandEncoder`, plus supporting protocols and descriptors), with
   exact Objective-C `@encode` parameter counts matching colon arities.
3. Every stubbed C entry point and every Objective-C class/instance selector in
   the dispatch table is callable without crashing, logs a `MetalCallLogEntry`,
   and returns plausible handles/values.
4. `VulkanBridge` matches 64-bit Vulkan ABI struct layouts, ranks physical
   devices deterministically, and successfully creates a `VkInstance` and picks
   a physical device against WSLg / host Vulkan (`libvulkan.so.1`).
5. When Unicorn + `clang-15` are present in WSL, real compiled ARM64 Mach-O
   guest code links against `Metal.framework`, invokes `_MTLCreateSystemDefaultDevice`
   and `_objc_msgSend` through `attach_to_bridge`, writes to `[MTLBuffer contents]`,
   records a render pass, commits, and exits cleanly.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WSL_DIR.parent
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

import arm64_metal_shim as metal_shim
from arm64_metal_shim import (
    DummyMetalHarness,
    EXPORTED_OBJC_CLASSES,
    METAL_C_ENTRYPOINTS,
    METAL_DISPATCH_TABLE,
    MTLCommandBufferStatus,
    MTLGPUFamily,
    MTLLoadAction,
    MTLPixelFormat,
    MTLPrimitiveType,
    MTLResourceOptions,
    MTLStorageMode,
    MTLStoreAction,
    MTLTextureType,
    MTLTextureUsage,
    MetalShim,
    REQUIRED_CORE_PROTOCOLS,
    attach_to_bridge,
)
import vulkan_bridge
from vulkan_bridge import (
    VK_API_VERSION_1_3,
    VK_PHYSICAL_DEVICE_TYPE_CPU,
    VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU,
    VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU,
    VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU,
    VK_QUEUE_COMPUTE_BIT,
    VK_QUEUE_GRAPHICS_BIT,
    VK_QUEUE_TRANSFER_BIT,
    VkApplicationInfo,
    VkExtensionProperties,
    VkInstanceCreateInfo,
    VkPhysicalDeviceMemoryProperties,
    VkPhysicalDeviceProperties,
    VkQueueFamilyProperties,
    VulkanBridge,
    VulkanPhysicalDevice,
    VulkanQueueFamily,
    rank_physical_devices,
)


def tokenize_objc_encoding(encoding: str) -> list[str]:
    """Split an Objective-C `@encode` signature into `[return_type, self, _cmd, *params]`."""
    tokens: list[str] = []
    i = 0
    n = len(encoding)
    qualifiers = set('rnNoORV')
    while i < n:
        # Skip optional stack offset digits if present
        while i < n and encoding[i].isdigit():
            i += 1
        if i >= n:
            break
        start = i
        while i < n and encoding[i] in qualifiers:
            i += 1
        while i < n and encoding[i] == '^':
            i += 1
        if i >= n:
            tokens.append(encoding[start:i])
            break
        ch = encoding[i]
        if ch in '{([':
            close = {'{': '}', '(': ')', '[': ']'}[ch]
            depth = 1
            i += 1
            while i < n and depth > 0:
                if encoding[i] == ch:
                    depth += 1
                elif encoding[i] == close:
                    depth -= 1
                i += 1
        elif ch == '@':
            i += 1
            if i < n and encoding[i] == '?':  # block `@?`
                i += 1
        else:
            i += 1
        tokens.append(encoding[start:i])
    return tokens


# Canonical Apple public Metal header selectors that MUST exist on the core protocols.
APPLE_CANONICAL_SELECTORS: dict[str, tuple[str, ...]] = {
    'MTLDevice': (
        'name',
        'registryID',
        'maxThreadsPerThreadgroup',
        'isLowPower',
        'isHeadless',
        'isRemovable',
        'hasUnifiedMemory',
        'recommendedMaxWorkingSetSize',
        'currentAllocatedSize',
        'maxBufferLength',
        'supportsFamily:',
        'supportsFeatureSet:',
        'supportsTextureSampleCount:',
        'newCommandQueue',
        'newCommandQueueWithMaxCommandBufferCount:',
        'newBufferWithLength:options:',
        'newBufferWithBytes:length:options:',
        'newBufferWithBytesNoCopy:length:options:deallocator:',
        'newTextureWithDescriptor:',
        'newTextureWithDescriptor:iosurface:plane:',
        'newSamplerStateWithDescriptor:',
        'newDepthStencilStateWithDescriptor:',
        'newHeapWithDescriptor:',
        'newDefaultLibrary',
        'newDefaultLibraryWithBundle:error:',
        'newLibraryWithFile:error:',
        'newLibraryWithURL:error:',
        'newLibraryWithData:error:',
        'newLibraryWithSource:options:error:',
        'newRenderPipelineStateWithDescriptor:error:',
        'newRenderPipelineStateWithDescriptor:options:reflection:error:',
        'newComputePipelineStateWithFunction:error:',
        'newFence',
        'newEvent',
        'newSharedEvent',
    ),
    'MTLCommandQueue': (
        'device',
        'label',
        'setLabel:',
        'commandBuffer',
        'commandBufferWithDescriptor:',
        'commandBufferWithUnretainedReferences',
        'insertDebugCaptureBoundary',
    ),
    'MTLCommandBuffer': (
        'device',
        'commandQueue',
        'retainedReferences',
        'label',
        'setLabel:',
        'status',
        'error',
        'enqueue',
        'commit',
        'addScheduledHandler:',
        'addCompletedHandler:',
        'presentDrawable:',
        'presentDrawable:atTime:',
        'presentDrawable:afterMinimumDuration:',
        'waitUntilScheduled',
        'waitUntilCompleted',
        'renderCommandEncoderWithDescriptor:',
        'computeCommandEncoder',
        'blitCommandEncoder',
        'encodeWaitForEvent:value:',
        'encodeSignalEvent:value:',
        'pushDebugGroup:',
        'popDebugGroup',
    ),
    'MTLBuffer': (
        'device',
        'label',
        'setLabel:',
        'cpuCacheMode',
        'storageMode',
        'hazardTrackingMode',
        'resourceOptions',
        'setPurgeableState:',
        'allocatedSize',
        'length',
        'contents',
        'didModifyRange:',
        'newTextureWithDescriptor:offset:bytesPerRow:',
        'addDebugMarker:range:',
        'removeAllDebugMarkers',
        'gpuAddress',
    ),
    'MTLTexture': (
        'device',
        'label',
        'setLabel:',
        'storageMode',
        'allocatedSize',
        'rootResource',
        'parentTexture',
        'buffer',
        'iosurface',
        'iosurfacePlane',
        'textureType',
        'pixelFormat',
        'width',
        'height',
        'depth',
        'mipmapLevelCount',
        'sampleCount',
        'arrayLength',
        'usage',
        'isFramebufferOnly',
        'gpuResourceID',
        'getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:',
        'getBytes:bytesPerRow:fromRegion:mipmapLevel:',
        'replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:',
        'replaceRegion:mipmapLevel:withBytes:bytesPerRow:',
        'newTextureViewWithPixelFormat:',
        'newTextureViewWithPixelFormat:textureType:levels:slices:',
    ),
    'MTLRenderPipelineState': (
        'label',
        'device',
        'maxTotalThreadsPerThreadgroup',
        'threadgroupSizeMatchesTileSize',
        'imageblockSampleLength',
        'imageblockMemoryLengthForDimensions:',
        'supportIndirectCommandBuffers',
        'gpuResourceID',
    ),
    'MTLRenderCommandEncoder': (
        'device',
        'label',
        'setLabel:',
        'endEncoding',
        'insertDebugSignpost:',
        'pushDebugGroup:',
        'popDebugGroup',
        'setRenderPipelineState:',
        'setViewport:',
        'setViewports:count:',
        'setScissorRect:',
        'setScissorRects:count:',
        'setFrontFacingWinding:',
        'setCullMode:',
        'setDepthClipMode:',
        'setDepthBias:slopeScale:clamp:',
        'setTriangleFillMode:',
        'setBlendColorRed:green:blue:alpha:',
        'setDepthStencilState:',
        'setStencilReferenceValue:',
        'setVertexBytes:length:atIndex:',
        'setVertexBuffer:offset:atIndex:',
        'setVertexBufferOffset:atIndex:',
        'setVertexTexture:atIndex:',
        'setVertexSamplerState:atIndex:',
        'setFragmentBytes:length:atIndex:',
        'setFragmentBuffer:offset:atIndex:',
        'setFragmentBufferOffset:atIndex:',
        'setFragmentTexture:atIndex:',
        'setFragmentSamplerState:atIndex:',
        'useResource:usage:',
        'useResource:usage:stages:',
        'useHeap:',
        'updateFence:afterStages:',
        'waitForFence:beforeStages:',
        'drawPrimitives:vertexStart:vertexCount:',
        'drawPrimitives:vertexStart:vertexCount:instanceCount:',
        'drawPrimitives:vertexStart:vertexCount:instanceCount:baseInstance:',
        'drawPrimitives:indirectBuffer:indirectBufferOffset:',
        'drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:',
        'drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:',
        'drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:baseVertex:baseInstance:',
    ),
}


class TestShimDummyHarnessLoad(unittest.TestCase):
    """Deliverable 1: Shim loads inside a dummy harness without import errors."""

    def test_isolated_subprocess_import_without_unicorn(self) -> None:
        env = dict(os.environ)
        env['PYTHONPATH'] = str(WSL_DIR)
        code = (
            'import arm64_metal_shim, vulkan_bridge; '
            'h = arm64_metal_shim.DummyMetalHarness(use_vulkan=False); '
            'dev = h.dlsym("_MTLCreateSystemDefaultDevice")(); '
            'assert dev > 0; '
            'h.close()'
        )
        proc = subprocess.run([sys.executable, '-S', '-c', f'import site; import sys; sys.path.insert(0, {str(WSL_DIR)!r}); {code}'], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_dummy_harness_dlsym_and_objc_exports(self) -> None:
        with DummyMetalHarness(use_vulkan=False) as harness:
            for c_name, spec in METAL_C_ENTRYPOINTS.items():
                self.assertIsNotNone(harness.dlsym(c_name))
                self.assertIsNotNone(harness.dlsym(spec.symbol))
            for cls_name in EXPORTED_OBJC_CLASSES:
                cls_ptr = harness.dlsym(f'_OBJC_CLASS_$_{cls_name}')
                self.assertIsInstance(cls_ptr, int)
                self.assertGreater(cls_ptr, 0)
                self.assertEqual(harness.objc_class(cls_name), cls_ptr)


class TestAppleDispatchTableConformance(unittest.TestCase):
    """Deliverable 2: Dispatch table matches Apple's Metal protocol surface."""

    def test_required_protocols_present(self) -> None:
        expected = {
            'MTLDevice',
            'MTLCommandQueue',
            'MTLCommandBuffer',
            'MTLBuffer',
            'MTLTexture',
            'MTLRenderPipelineState',
            'MTLRenderCommandEncoder',
        }
        self.assertTrue(expected.issubset(set(REQUIRED_CORE_PROTOCOLS)))
        self.assertTrue(expected.issubset(set(METAL_DISPATCH_TABLE)))

    def test_canonical_apple_selectors_match(self) -> None:
        for proto, selectors in APPLE_CANONICAL_SELECTORS.items():
            self.assertIn(proto, METAL_DISPATCH_TABLE, f'Missing protocol {proto}')
            table = METAL_DISPATCH_TABLE[proto]
            for sel in selectors:
                self.assertIn(sel, table, f'Missing Apple selector -[{proto} {sel}]')

    def test_every_selector_encoding_matches_colon_arity(self) -> None:
        valid_returns = {'void', 'handle', 'u64', 'bool', 'f64', 'ptr', 'mtl_size', 'size_align'}
        checked = 0
        for proto, table in METAL_DISPATCH_TABLE.items():
            self.assertGreater(len(table), 0, f'Empty table for {proto}')
            for sel, spec in table.items():
                self.assertEqual(sel, spec.selector)
                self.assertIn(spec.return_kind, valid_returns, f'{proto}.{sel} invalid return_kind')
                self.assertTrue(spec.vulkan_target.strip(), f'{proto}.{sel} missing vulkan_target')
                tokens = tokenize_objc_encoding(spec.encoding)
                self.assertGreaterEqual(
                    len(tokens),
                    3,
                    f'{proto}.{sel} encoding {spec.encoding!r} lacks return + self + _cmd',
                )
                self.assertEqual(tokens[1], '@', f'{proto}.{sel} receiver token must be @')
                self.assertEqual(tokens[2], ':', f'{proto}.{sel} _cmd token must be :')
                explicit_params = tokens[3:]
                self.assertEqual(
                    len(explicit_params),
                    spec.arity,
                    f'{proto}.{sel}: encoding {spec.encoding!r} has {len(explicit_params)} params '
                    f'({explicit_params}), expected {spec.arity} from colon count',
                )
                checked += 1
        self.assertGreater(checked, 400)


class TestEveryStubbedCallCallable(unittest.TestCase):
    """Every C entry point and every ObjC selector is callable without crashing and logs."""

    def test_all_c_entrypoints_callable_and_logged(self) -> None:
        shim = MetalShim()
        for name, spec in METAL_C_ENTRYPOINTS.items():
            before = len(shim.call_log)
            dummy_args = tuple(range(1, spec.arity + 1))
            res = shim.call_c_function(name, *dummy_args)
            self.assertEqual(len(shim.call_log), before + 1)
            entry = shim.call_log[-1]
            self.assertEqual(entry.category, 'c_entry')
            self.assertEqual(entry.selector, name)
            if spec.return_kind == 'handle':
                self.assertIsInstance(res, int)
                self.assertGreater(res, 0)
                self.assertTrue(shim.is_metal_handle(res))

    def test_every_dispatch_table_selector_callable_without_crashing(self) -> None:
        shim = MetalShim()
        dev = shim.call_c_function('MTLCreateSystemDefaultDevice')
        queue = shim.objc_msg_send(dev, 'newCommandQueue')
        layer = shim.objc_msg_send(shim.class_handles['CAMetalLayer'], 'new')
        shim.objc_msg_send(layer, 'setDevice:', dev)
        tex_desc = shim.objc_msg_send(
            shim.class_handles['MTLTextureDescriptor'],
            'texture2DDescriptorWithPixelFormat:width:height:mipmapped:',
            MTLPixelFormat.BGRA8Unorm,
            64,
            64,
            0,
        )
        canonical_instances: dict[str, int] = {
            'MTLDevice': dev,
            'MTLCommandQueue': queue,
            'MTLCommandBuffer': shim.objc_msg_send(queue, 'commandBuffer'),
            'CAMetalLayer': layer,
            'MTLDrawable': shim.objc_msg_send(layer, 'nextDrawable'),
            'NSArray': shim._alloc_nsarray([dev, dev]),
        }

        # Nil-Nullable handle getters that legitimately return 0 prior to mutation
        nullable_getters = {
            'error', 'logs', 'heap', 'rootResource', 'parentTexture', 'buffer',
            'iosurface', 'label', 'vertexFunction', 'fragmentFunction',
            'vertexDescriptor', 'visibilityResultBuffer', 'resolveTexture',
            'texture', 'colorspace', 'preprocessorMacros', 'computeFunction',
            'remoteStorageBuffer', 'functionConstantsDictionary', 'firstObject', 'lastObject',
        }

        invoked_total = 0
        for kind, table in METAL_DISPATCH_TABLE.items():
            cls_handle = shim.class_handles[kind]

            # 1. Invoke all class methods on the class object
            for sel, spec in table.items():
                if not spec.is_class_method:
                    continue
                before = len(shim.call_log)
                args = tuple(1 for _ in range(spec.arity))
                res = shim.objc_msg_send(cls_handle, sel, *args)
                self.assertEqual(len(shim.call_log), before + 1)
                self.assertGreater(res, 0, f'+[{kind} {sel}] did not return a handle')
                invoked_total += 1

            # 2. Obtain or allocate an instance and invoke every instance method
            if kind in canonical_instances:
                inst = canonical_instances[kind]
            else:
                inst_obj = shim._alloc_handle(kind, device=dev)
                shim._populate_nested_descriptors(inst_obj)
                inst = inst_obj.handle

            for sel, spec in table.items():
                if spec.is_class_method:
                    continue
                if sel == 'release':
                    # Keep instance retain_count >= 1 across exhaustive iteration
                    shim.objc_msg_send(inst, 'retain')
                before = len(shim.call_log)
                if sel == 'respondsToSelector:':
                    args: tuple[object, ...] = ('self',)
                elif 'Descriptor:' in sel and spec.arity >= 1:
                    args = (tex_desc, *(0 for _ in range(spec.arity - 1)))
                else:
                    args = tuple(1 for _ in range(spec.arity))

                res = shim.objc_msg_send(inst, sel, *args)
                self.assertGreaterEqual(len(shim.call_log), before + 1)
                last = shim.call_log[-1]
                self.assertEqual(last.target_type, kind)
                self.assertEqual(last.selector, sel)
                self.assertEqual(last.receiver, inst)

                if spec.return_kind == 'handle' and sel not in nullable_getters and not (kind == 'NSObject' and sel == 'superclass'):
                    self.assertIsInstance(res, int, f'-[{kind} {sel}] non-int handle')
                    self.assertGreater(res, 0, f'-[{kind} {sel}] returned null handle')
                    self.assertTrue(shim.is_metal_handle(res), f'-[{kind} {sel}] unregistered handle')
                invoked_total += 1

        self.assertGreater(invoked_total, 400)

    def test_end_to_end_null_driver_render_compute_blit_frame(self) -> None:
        events = []
        shim = MetalShim(log_sink=events.append)

        # Device + capabilities
        dev = shim.call_c_function('MTLCreateSystemDefaultDevice')
        self.assertEqual(shim.objc_msg_send(dev, 'supportsFamily:', MTLGPUFamily.Apple7), 1)
        self.assertEqual(shim.objc_msg_send(dev, 'supportsFamily:', MTLGPUFamily.Metal3), 1)
        self.assertEqual(shim.objc_msg_send(dev, 'supportsTextureSampleCount:', 4), 1)
        self.assertEqual(shim.objc_msg_send(dev, 'supportsTextureSampleCount:', 3), 0)

        # Library + functions + render pipeline
        lib = shim.objc_msg_send(dev, 'newDefaultLibrary')
        vs = shim.objc_msg_send(lib, 'newFunctionWithName:', 'vertex_main')
        fs = shim.objc_msg_send(lib, 'newFunctionWithName:', 'fragment_main')
        rp_desc = shim.objc_msg_send(shim.class_handles['MTLRenderPipelineDescriptor'], 'new')
        shim.objc_msg_send(rp_desc, 'setVertexFunction:', vs)
        shim.objc_msg_send(rp_desc, 'setFragmentFunction:', fs)
        color_arr = shim.objc_msg_send(rp_desc, 'colorAttachments')
        color0 = shim.objc_msg_send(color_arr, 'objectAtIndexedSubscript:', 0)
        shim.objc_msg_send(color0, 'setPixelFormat:', MTLPixelFormat.BGRA8Unorm)
        pso = shim.objc_msg_send(dev, 'newRenderPipelineStateWithDescriptor:error:', rp_desc, 0)
        self.assertEqual(shim.get_object(pso).kind, 'MTLRenderPipelineState')

        # Vertex buffer with real backing memory check
        vertices = struct.pack('<6f', 0.0, 0.5, -0.5, -0.5, 0.5, -0.5)
        vbuf = shim.objc_msg_send(
            dev,
            'newBufferWithBytes:length:options:',
            vertices,
            len(vertices),
            MTLResourceOptions.StorageModeShared,
        )
        contents_ptr = shim.objc_msg_send(vbuf, 'contents')
        self.assertGreater(contents_ptr, 0)
        self.assertEqual(ctypes.string_at(contents_ptr, len(vertices)), vertices)
        self.assertGreaterEqual(shim.objc_msg_send(dev, 'currentAllocatedSize'), 256)

        # CAMetalLayer + drawable + render pass
        layer = shim.objc_msg_send(shim.class_handles['CAMetalLayer'], 'new')
        shim.objc_msg_send(layer, 'setDevice:', dev)
        drawable = shim.objc_msg_send(layer, 'nextDrawable')
        drawable_tex = shim.objc_msg_send(drawable, 'texture')
        self.assertEqual(shim.objc_msg_send(drawable_tex, 'pixelFormat'), MTLPixelFormat.BGRA8Unorm)

        pass_desc = shim.objc_msg_send(
            shim.class_handles['MTLRenderPassDescriptor'],
            'renderPassDescriptor',
        )
        pass_colors = shim.objc_msg_send(pass_desc, 'colorAttachments')
        pass_c0 = shim.objc_msg_send(pass_colors, 'objectAtIndexedSubscript:', 0)
        shim.objc_msg_send(pass_c0, 'setTexture:', drawable_tex)
        shim.objc_msg_send(pass_c0, 'setLoadAction:', MTLLoadAction.Clear)
        shim.objc_msg_send(pass_c0, 'setStoreAction:', MTLStoreAction.Store)

        # Command queue -> command buffer -> render + compute + blit encoders
        queue = shim.objc_msg_send(dev, 'newCommandQueue')
        cmd_buf = shim.objc_msg_send(queue, 'commandBuffer')
        self.assertEqual(shim.objc_msg_send(cmd_buf, 'status'), MTLCommandBufferStatus.NotEnqueued)
        shim.objc_msg_send(cmd_buf, 'enqueue')
        self.assertEqual(shim.objc_msg_send(cmd_buf, 'status'), MTLCommandBufferStatus.Enqueued)

        renc = shim.objc_msg_send(cmd_buf, 'renderCommandEncoderWithDescriptor:', pass_desc)
        shim.objc_msg_send(renc, 'setRenderPipelineState:', pso)
        shim.objc_msg_send(renc, 'setVertexBuffer:offset:atIndex:', vbuf, 0, 0)
        shim.objc_msg_send(renc, 'drawPrimitives:vertexStart:vertexCount:', MTLPrimitiveType.Triangle, 0, 3)
        shim.objc_msg_send(renc, 'endEncoding')
        self.assertEqual(shim.get_object(renc).state['drawCalls'], 1)
        self.assertEqual(shim.get_object(renc).state['encodingState'], 'ended')

        cenc = shim.objc_msg_send(cmd_buf, 'computeCommandEncoder')
        cpso = shim.objc_msg_send(dev, 'newComputePipelineStateWithFunction:error:', vs, 0)
        shim.objc_msg_send(cenc, 'setComputePipelineState:', cpso)
        shim.objc_msg_send(cenc, 'dispatchThreadgroups:threadsPerThreadgroup:', (1, 1, 1), (64, 1, 1))
        shim.objc_msg_send(cenc, 'endEncoding')
        self.assertEqual(shim.get_object(cenc).state['dispatchCalls'], 1)

        benc = shim.objc_msg_send(cmd_buf, 'blitCommandEncoder')
        dst_buf = shim.objc_msg_send(dev, 'newBufferWithLength:options:', 64, 0)
        shim.objc_msg_send(benc, 'copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:', vbuf, 0, dst_buf, 0, 24)
        shim.objc_msg_send(benc, 'endEncoding')
        self.assertEqual(shim.get_object(benc).state['blitCalls'], 1)

        shim.objc_msg_send(cmd_buf, 'presentDrawable:', drawable)
        shim.objc_msg_send(cmd_buf, 'commit')
        shim.objc_msg_send(cmd_buf, 'waitUntilCompleted')
        self.assertEqual(shim.objc_msg_send(cmd_buf, 'status'), MTLCommandBufferStatus.Completed)
        self.assertEqual(len(events), len(shim.call_log))

        # Nil receiver returns 0; unimplemented selector raises explicitly
        self.assertEqual(shim.objc_msg_send(0, 'commit'), 0)
        with self.assertRaisesRegex(ValueError, 'Unimplemented Metal Objective-C selector'):
            shim.objc_msg_send(dev, 'nonExistentAppleSelector:')


class TestVulkanBridgeAndWSLgIntegration(unittest.TestCase):
    """Deliverable 3: Vulkan bridge creates an instance and picks a physical device."""

    def test_vulkan_abi_struct_sizes_and_offsets(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(VkApplicationInfo), 48)
            self.assertEqual(ctypes.sizeof(VkInstanceCreateInfo), 64)
            self.assertEqual(ctypes.sizeof(VkPhysicalDeviceProperties), 824)
            self.assertEqual(VkPhysicalDeviceProperties.limits.offset, 296)
            self.assertEqual(VkPhysicalDeviceProperties.sparseProperties.offset, 800)
            self.assertEqual(ctypes.sizeof(VkQueueFamilyProperties), 24)
            self.assertEqual(ctypes.sizeof(VkPhysicalDeviceMemoryProperties), 520)
            self.assertEqual(VkPhysicalDeviceMemoryProperties.memoryHeaps.offset, 264)
            self.assertEqual(ctypes.sizeof(VkExtensionProperties), 260)

    def test_physical_device_ranking_policy(self) -> None:
        gfx_q = (VulkanQueueFamily(0, VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT | VK_QUEUE_TRANSFER_BIT, 1, 64),)
        transfer_only_q = (VulkanQueueFamily(0, VK_QUEUE_TRANSFER_BIT, 1, 64),)

        cpu_dev = VulkanPhysicalDevice(
            handle=0x100, index=0, name='llvmpipe (LLVM 20.1.2, 256 bits)',
            vendor_id=0x10005, device_id=0, device_type=VK_PHYSICAL_DEVICE_TYPE_CPU,
            api_version=VK_API_VERSION_1_3, driver_version=1, pipeline_cache_uuid=b'\x01' * 16,
            queue_families=gfx_q, device_local_bytes=8 << 30, has_unified_memory=True,
        )
        vgpu_dev = VulkanPhysicalDevice(
            handle=0x200, index=1, name='Microsoft Direct3D12 (Dozen)',
            vendor_id=0x1414, device_id=1, device_type=VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU,
            api_version=VK_API_VERSION_1_3, driver_version=1, pipeline_cache_uuid=b'\x02' * 16,
            queue_families=gfx_q, device_local_bytes=4 << 30, has_unified_memory=True,
        )
        igpu_dev = VulkanPhysicalDevice(
            handle=0x300, index=2, name='Intel Iris Xe',
            vendor_id=0x8086, device_id=2, device_type=VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU,
            api_version=VK_API_VERSION_1_3, driver_version=1, pipeline_cache_uuid=b'\x03' * 16,
            queue_families=gfx_q, device_local_bytes=6 << 30, has_unified_memory=True,
        )
        dgpu_dev = VulkanPhysicalDevice(
            handle=0x400, index=3, name='NVIDIA RTX 4080',
            vendor_id=0x10DE, device_id=3, device_type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU,
            api_version=VK_API_VERSION_1_3, driver_version=1, pipeline_cache_uuid=b'\x04' * 16,
            queue_families=gfx_q, device_local_bytes=16 << 30, has_unified_memory=False,
        )
        headless_xfer = VulkanPhysicalDevice(
            handle=0x500, index=4, name='DMA Engine',
            vendor_id=0x10DE, device_id=4, device_type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU,
            api_version=VK_API_VERSION_1_3, driver_version=1, pipeline_cache_uuid=b'\x05' * 16,
            queue_families=transfer_only_q, device_local_bytes=32 << 30, has_unified_memory=False,
        )

        ranked = rank_physical_devices([cpu_dev, vgpu_dev, igpu_dev, dgpu_dev, headless_xfer])
        self.assertEqual([d.handle for d in ranked], [0x400, 0x300, 0x200, 0x100])

        by_name = rank_physical_devices([cpu_dev, vgpu_dev, dgpu_dev], preferred_name='Dozen')
        self.assertEqual(by_name[0].handle, 0x200)

        no_cpu = rank_physical_devices([cpu_dev], allow_cpu=False)
        self.assertEqual(no_cpu, [])

    def test_live_wslg_vulkan_instance_and_physical_device_selection(self) -> None:
        with VulkanBridge() as bridge:
            inst = bridge.create_instance()
            self.assertGreater(inst, 0)
            exts = bridge.enumerate_instance_extensions()
            self.assertIsInstance(exts, list)

            devices = bridge.enumerate_physical_devices()
            self.assertGreaterEqual(len(devices), 1, 'Expected at least 1 Vulkan physical device in WSLg/host')

            picked = bridge.pick_physical_device()
            self.assertGreater(picked.handle, 0)
            self.assertTrue(picked.name)
            self.assertIsNotNone(picked.graphics_queue_family)
            self.assertGreater(picked.registry_id, 0)

            summary = bridge.summary()
            self.assertEqual(summary['selectedDevice']['name'], picked.name)

            # Verify MetalShim consumes live Vulkan physical device metadata
            shim = MetalShim(vulkan_bridge=bridge)
            mtl_dev = shim.call_c_function('MTLCreateSystemDefaultDevice')
            name_nsstr = shim.objc_msg_send(mtl_dev, 'name')
            self.assertIn(picked.name, shim.get_object(name_nsstr).state['text'])
            self.assertEqual(shim.objc_msg_send(mtl_dev, 'registryID'), picked.registry_id)

        self.assertEqual(bridge.instance, 0)


def _arm64_guest_prereqs_available() -> bool:
    try:
        return os.access('/root/macrun-tools/arm64-deps', os.R_OK) and shutil.which('clang-15') is not None
    except OSError:
        return False


class TestHostBridgeARM64Integration(unittest.TestCase):
    """End-to-end ARM64 Mach-O execution through `HostBridge` + `attach_to_bridge`."""

    @unittest.skipUnless(
        _arm64_guest_prereqs_available(),
        'ARM64 Unicorn guest fixture requires readable /root/macrun-tools/arm64-deps and clang-15',
    )
    def test_compiled_arm64_macho_executes_metal_shim_calls(self) -> None:
        if '/root/macrun-tools/arm64-deps' not in sys.path:
            sys.path.insert(0, '/root/macrun-tools/arm64-deps')
        import importlib.util

        exp_spec = importlib.util.spec_from_file_location('arm64_experiment', WSL_DIR / 'arm64-experiment.py')
        assert exp_spec is not None and exp_spec.loader is not None
        exp = importlib.util.module_from_spec(exp_spec)
        exp_spec.loader.exec_module(exp)

        from arm64_bridge import HostBridge
        from arm64_dyld import Loader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def build(src: str, ext: str, out_name: str, *, dylib: bool = False, install_name: str = '', libs: tuple[Path, ...] = ()) -> Path:
                src_path = root / f'{out_name}.{ext}'
                src_path.write_text(src)
                out_path = root / out_name
                cmd = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld', '-O0']
                if dylib:
                    cmd += ['-dynamiclib', f'-Wl,-install_name,{install_name}']
                else:
                    cmd += ['-Wl,-e,_main', '-Wl,-rpath,@loader_path']
                cmd += [str(src_path), *(str(p) for p in libs), '-o', str(out_path)]
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(f'clang-15 failed:\n{proc.stderr}')
                return out_path

            sys_dylib = build(
                '.text\n.globl dyld_stub_binder\ndyld_stub_binder:\n ret\n',
                'S',
                'libSystem.dylib',
                dylib=True,
                install_name='/usr/lib/libSystem.B.dylib',
            )
            objc_dylib = build(
                '.text\n.globl _objc_msgSend\n_objc_msgSend:\n ret\n.globl _sel_registerName\n_sel_registerName:\n ret\n',
                'S',
                'libobjc.dylib',
                dylib=True,
                install_name='/usr/lib/libobjc.A.dylib',
            )
            metal_dylib = build(
                '.text\n.globl _MTLCreateSystemDefaultDevice\n_MTLCreateSystemDefaultDevice:\n ret\n'
                '.data\n.globl _OBJC_CLASS_$_MTLRenderPassDescriptor\n.p2align 3\n'
                '_OBJC_CLASS_$_MTLRenderPassDescriptor:\n .quad 0\n',
                'S',
                'Metal.dylib',
                dylib=True,
                install_name='/System/Library/Frameworks/Metal.framework/Versions/A/Metal',
            )

            guest_c = r'''
typedef unsigned long NSUInteger;
extern void *MTLCreateSystemDefaultDevice(void);
extern void *sel_registerName(const char *name);
extern void *objc_msgSend(void);
extern char OBJC_CLASS_$_MTLRenderPassDescriptor;

int main(void) {
    void *(*msg0)(void *, void *) = (void *(*)(void *, void *))objc_msgSend;
    void *(*msg1)(void *, void *, NSUInteger) = (void *(*)(void *, void *, NSUInteger))objc_msgSend;
    void *(*msg1p)(void *, void *, void *) = (void *(*)(void *, void *, void *))objc_msgSend;
    void *(*msg2)(void *, void *, NSUInteger, NSUInteger) = (void *(*)(void *, void *, NSUInteger, NSUInteger))objc_msgSend;
    void (*msg3_buf)(void *, void *, void *, NSUInteger, NSUInteger) =
        (void (*)(void *, void *, void *, NSUInteger, NSUInteger))objc_msgSend;
    void (*msg3_draw)(void *, void *, NSUInteger, NSUInteger, NSUInteger) =
        (void (*)(void *, void *, NSUInteger, NSUInteger, NSUInteger))objc_msgSend;

    void *dev = MTLCreateSystemDefaultDevice();
    if (!dev) return 10;

    void *queue = msg0(dev, sel_registerName("newCommandQueue"));
    if (!queue) return 11;

    void *buf = msg2(dev, sel_registerName("newBufferWithLength:options:"), 64, 0);
    if (!buf) return 12;
    unsigned int *ptr = (unsigned int *)msg0(buf, sel_registerName("contents"));
    if (!ptr) return 13;
    ptr[0] = 0xCAFEBABEu;
    if (ptr[0] != 0xCAFEBABEu) return 14;

    void *passCls = (void *)&OBJC_CLASS_$_MTLRenderPassDescriptor;
    void *passDesc = msg0(passCls, sel_registerName("renderPassDescriptor"));
    if (!passDesc) return 15;

    void *cmdBuf = msg0(queue, sel_registerName("commandBuffer"));
    if (!cmdBuf) return 16;

    void *enc = msg1p(cmdBuf, sel_registerName("renderCommandEncoderWithDescriptor:"), passDesc);
    if (!enc) return 17;

    msg3_buf(enc, sel_registerName("setVertexBuffer:offset:atIndex:"), buf, 0, 0);
    msg3_draw(enc, sel_registerName("drawPrimitives:vertexStart:vertexCount:"), 3, 0, 3);
    msg0(enc, sel_registerName("endEncoding"));
    msg0(cmdBuf, sel_registerName("commit"));

    NSUInteger status = (NSUInteger)msg0(cmdBuf, sel_registerName("status"));
    if (status != 4) return 18;
    return 42;
}
'''
            exe = build(guest_c, 'c', 'metal_probe', libs=(sys_dylib, objc_dylib, metal_dylib))

            # Map executable + attach MetalShim onto HostBridge
            machine = exp.Uc(exp.UC_ARCH_ARM64, exp.UC_MODE_ARM)
            streams = {1: bytearray(), 2: bytearray()}
            bridge = HostBridge(machine, streams)
            shim = attach_to_bridge(bridge, use_vulkan=True)

            # Parse thin Mach-O segments and LC_MAIN
            raw = exe.read_bytes()
            ncmds, cmd_size = struct.unpack_from('<II', raw, 16)
            off = 32
            entry = None
            segments = []
            for _ in range(ncmds):
                cmd, sz = struct.unpack_from('<II', raw, off)
                if cmd == 0x19:
                    vmaddr, vmsize, fileoff, filesize, maxprot, initprot = struct.unpack_from('<QQQQII', raw, off + 24)
                    if initprot:
                        segments.append((vmaddr, vmsize, fileoff, filesize, initprot))
                        base = vmaddr & ~0xFFF
                        map_sz = ((vmaddr - base + vmsize + 0xFFF) // 0x1000) * 0x1000
                        machine.mem_map(base, map_sz, exp.UC_PROT_ALL)
                        if filesize:
                            machine.mem_write(vmaddr, raw[fileoff:fileoff + filesize])
                        machine.mem_protect(base, map_sz, initprot & 7)
                elif cmd == 0x80000028:
                    entryoff = struct.unpack_from('<Q', raw, off + 8)[0]
                    for vmaddr, vmsize, fileoff, filesize, prot in segments:
                        if fileoff <= entryoff < fileoff + filesize:
                            entry = vmaddr + entryoff - fileoff
                off += sz

            assert entry is not None
            total = sum(((vmaddr % 0x1000 + vmsize + 0xFFF) // 0x1000) * 0x1000 for vmaddr, vmsize, *_ in segments)
            loader = Loader(machine, exe, root, total, bridge, None)
            bridge.loader = loader
            loader.initialize()

            stack = 0x7000000000
            sentinel = 0x7FFF00000000
            machine.mem_map(stack, 0x40000)
            machine.mem_map(sentinel, 0x1000)
            machine.reg_write(exp.UC_ARM64_REG_SP, stack + 0x3F000)
            machine.reg_write(exp.UC_ARM64_REG_LR, sentinel)

            def on_code(uc, address, size, user_data):
                if address == sentinel:
                    uc.emu_stop()
                    return
                bridge.handle(address)

            machine.hook_add(exp.UC_HOOK_CODE, on_code)
            machine.emu_start(entry, sentinel, count=50000)
            ret = machine.reg_read(exp.UC_ARM64_REG_X0)
            shim.close()

            self.assertEqual(ret, 42)
            logged_selectors = [e.selector for e in shim.call_log]
            self.assertEqual(
                logged_selectors,
                [
                    'MTLCreateSystemDefaultDevice',
                    'newCommandQueue',
                    'newBufferWithLength:options:',
                    'contents',
                    'renderPassDescriptor',
                    'commandBuffer',
                    'renderCommandEncoderWithDescriptor:',
                    'setVertexBuffer:offset:atIndex:',
                    'drawPrimitives:vertexStart:vertexCount:',
                    'endEncoding',
                    'commit',
                    'status',
                ],
            )


if __name__ == '__main__':
    unittest.main(verbosity=2)
