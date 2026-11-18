#!/usr/bin/env python3
"""Phase 2.D Hero Test: End-to-end 256x256 Metal -> AIR -> SPIR-V -> Vulkan red clear.

Proves the complete Phase 2 stack end-to-end through `MetalShim`'s Objective-C
dispatch surface:
  1. Precompiled `.metallib` (`MTLB` + Darwin-wrapped LLVM AIR bitcode) loaded via
     `-[MTLDevice newLibraryWithFile:error:]` and `-[MTLLibrary newFunctionWithName:]`.
  2. AIR -> SPIR-V translation (`spirv-val` verified) -> `VkShaderModule` ->
     `VkPipeline` via `-[MTLDevice newRenderPipelineStateWithDescriptor:error:]`.
  3. 256x256 `MTLTexture` backed by real `VkImage` + `VkImageView` + `VkDeviceMemory`
     (pre-poisoned with solid blue via `replaceRegion:...` to prove GPU overwrite).
  4. `MTLCommandQueue` -> `MTLCommandBuffer` -> `MTLRenderCommandEncoder` clearing
     to black in `loadAction` and drawing a full-screen triangle via
     `drawPrimitives:vertexStart:vertexCount:` with the SPIR-V-compiled red shaders,
     followed by `endEncoding`, `commit`, and `waitUntilCompleted` (`vkQueueSubmit` +
     `vkWaitForFences`).
  5. Readback via `-[MTLTexture getBytes:bytesPerRow:fromRegion:mipmapLevel:]`
     asserting all 65,536 pixels (262,144 bytes) are pixel-perfect red!
"""
from __future__ import annotations

from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import build_metallib
from air.spirv_emitter import validate_spirv_bytes
from air.translate import translate_air_to_spirv
from arm64_metal_shim import (
    DummyMetalHarness,
    MTLCommandBufferStatus,
    MTLLoadAction,
    MTLPixelFormat,
    MTLPrimitiveType,
    MTLResourceOptions,
    MTLStorageMode,
    MTLStoreAction,
)

CLEAR_FULLSCREEN_VS_IR = r'''
source_filename = "clear_fullscreen_vertex"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @clear_fullscreen_vertex(i32 %0) {
  %2 = and i32 %0, 1
  %3 = shl i32 %2, 2
  %4 = uitofp i32 %3 to float
  %5 = fadd fast float %4, -1.000000e+00
  %6 = and i32 %0, 2
  %7 = shl i32 %6, 1
  %8 = uitofp i32 %7 to float
  %9 = fadd fast float %8, -1.000000e+00
  %10 = insertelement <4 x float> <float poison, float poison, float 0.000000e+00, float 1.000000e+00>, float %5, i64 0
  %11 = insertelement <4 x float> %10, float %9, i64 1
  ret <4 x float> %11
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @clear_fullscreen_vertex, !3, !5}
!3 = !{!4}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"position"}
!5 = !{!6}
!6 = !{i32 0, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

CLEAR_SOLID_RED_FS_IR = r'''
source_filename = "clear_solid_red_fragment"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @clear_solid_red_fragment(<4 x float> %0) {
  ret <4 x float> <float 1.000000e+00, float 0.000000e+00, float 0.000000e+00, float 1.000000e+00>
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @clear_solid_red_fragment, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6}
!6 = !{i32 0, !"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"pos", !"air.arg_unused"}
'''

VBUF_QUAD_VS_IR = r'''
source_filename = "vbuf_quad_vs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.VPos = type { <4 x float>, <4 x float> }

define <{ <4 x float>, <4 x float> }> @vbuf_quad_vs(ptr addrspace(1) nocapture readonly %0, i32 %1) {
  %3 = zext i32 %1 to i64
  %4 = getelementptr inbounds %struct.VPos, ptr addrspace(1) %0, i64 %3, i32 0
  %5 = load <4 x float>, ptr addrspace(1) %4, align 16
  %6 = getelementptr inbounds %struct.VPos, ptr addrspace(1) %0, i64 %3, i32 1
  %7 = load <4 x float>, ptr addrspace(1) %6, align 16
  %8 = insertvalue <{ <4 x float>, <4 x float> }> undef, <4 x float> %5, 0
  %9 = insertvalue <{ <4 x float>, <4 x float> }> %8, <4 x float> %7, 1
  ret <{ <4 x float>, <4 x float> }> %9
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @vbuf_quad_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"pos"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"col"}
!6 = !{!7, !8}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"VPos", !"air.arg_name", !"verts"}
!8 = !{i32 1, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

VBUF_QUAD_FS_IR = r'''
source_filename = "vbuf_quad_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @vbuf_quad_fs(<4 x float> %0) {
  ret <4 x float> %0
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @vbuf_quad_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"col"}
'''


class TestMetalEndToEndClear(unittest.TestCase):
    """2.D Hero Test: 256x256 pixel-perfect red render through MetalShim -> SPIR-V -> Vulkan."""

    def test_256x256_red_clear_routed_through_spirv_shaders_to_vulkan(self) -> None:
        width, height = 256, 256
        metallib_bytes = build_metallib([
            ('clear_fullscreen_vertex', 'vertex', CLEAR_FULLSCREEN_VS_IR),
            ('clear_solid_red_fragment', 'fragment', CLEAR_SOLID_RED_FS_IR),
        ])

        with tempfile.TemporaryDirectory() as tmp:
            metallib_path = Path(tmp) / 'clear_red.metallib'
            metallib_path.write_bytes(metallib_bytes)

            # Confirm SPIR-V output passes Khronos spirv-val
            has_spirv_val = shutil.which('spirv-val') is not None
            for stage in ('vertex', 'fragment'):
                spv = translate_air_to_spirv(metallib_path, stage)
                ok, msg = validate_spirv_bytes(spv, require_spirv_val=has_spirv_val)
                self.assertTrue(ok, msg)

            with DummyMetalHarness(use_vulkan=True) as harness:
                shim = harness.shim
                self.assertIsNotNone(shim.vk_ctx, 'Expected real VulkanDeviceContext on WSLg/host')

                dev = harness.dlsym('_MTLCreateSystemDefaultDevice')()
                lib = harness.msg_send(dev, 'newLibraryWithFile:error:', str(metallib_path), 0)
                vs = harness.msg_send(lib, 'newFunctionWithName:', 'clear_fullscreen_vertex')
                fs = harness.msg_send(lib, 'newFunctionWithName:', 'clear_solid_red_fragment')

                for pf, expected_pixel in (
                    (MTLPixelFormat.RGBA8Unorm, b'\xff\x00\x00\xff'),  # R=255, G=0, B=0, A=255
                    (MTLPixelFormat.BGRA8Unorm, b'\x00\x00\xff\xff'),  # B=0, G=0, R=255, A=255
                ):
                    rp_desc = harness.msg_send(harness.objc_class('MTLRenderPipelineDescriptor'), 'new')
                    harness.msg_send(rp_desc, 'setVertexFunction:', vs)
                    harness.msg_send(rp_desc, 'setFragmentFunction:', fs)
                    rp_colors = harness.msg_send(rp_desc, 'colorAttachments')
                    rp_c0 = harness.msg_send(rp_colors, 'objectAtIndexedSubscript:', 0)
                    harness.msg_send(rp_c0, 'setPixelFormat:', pf)

                    pso = harness.msg_send(dev, 'newRenderPipelineStateWithDescriptor:error:', rp_desc, 0)
                    self.assertIsNotNone(shim.get_object(pso).vk_impl)
                    self.assertGreater(shim.get_object(pso).vk_impl.vk_pipeline, 0)

                    tex_desc = harness.msg_send(
                        harness.objc_class('MTLTextureDescriptor'),
                        'texture2DDescriptorWithPixelFormat:width:height:mipmapped:',
                        pf,
                        width,
                        height,
                        0,
                    )
                    tex = harness.msg_send(dev, 'newTextureWithDescriptor:', tex_desc)
                    self.assertIsNotNone(shim.get_object(tex).vk_impl)

                    # Pre-fill with solid green so we prove the GPU pass overwrote every pixel!
                    poison_green = b'\x00\xff\x00\xff' * (width * height)
                    harness.msg_send(
                        tex,
                        'replaceRegion:mipmapLevel:withBytes:bytesPerRow:',
                        ((0, 0, 0), (width, height, 1)),
                        0,
                        poison_green,
                        width * 4,
                    )

                    # Set render-pass clearColor to black (0,0,0,1) so ONLY the SPIR-V fragment shader paints red!
                    pass_desc = harness.msg_send(harness.objc_class('MTLRenderPassDescriptor'), 'renderPassDescriptor')
                    pass_colors = harness.msg_send(pass_desc, 'colorAttachments')
                    pass_c0 = harness.msg_send(pass_colors, 'objectAtIndexedSubscript:', 0)
                    harness.msg_send(pass_c0, 'setTexture:', tex)
                    harness.msg_send(pass_c0, 'setLoadAction:', MTLLoadAction.Clear)
                    harness.msg_send(pass_c0, 'setStoreAction:', MTLStoreAction.Store)
                    harness.msg_send(pass_c0, 'setClearColor:', (0.0, 0.0, 0.0, 1.0))

                    queue = harness.msg_send(dev, 'newCommandQueue')
                    cmd_buf = harness.msg_send(queue, 'commandBuffer')
                    enc = harness.msg_send(cmd_buf, 'renderCommandEncoderWithDescriptor:', pass_desc)
                    harness.msg_send(enc, 'setRenderPipelineState:', pso)
                    harness.msg_send(enc, 'drawPrimitives:vertexStart:vertexCount:', MTLPrimitiveType.Triangle, 0, 3)
                    harness.msg_send(enc, 'endEncoding')

                    harness.msg_send(cmd_buf, 'commit')
                    harness.msg_send(cmd_buf, 'waitUntilCompleted')
                    self.assertEqual(harness.msg_send(cmd_buf, 'status'), MTLCommandBufferStatus.Completed)

                    readback = bytearray(width * height * 4)
                    harness.msg_send(
                        tex,
                        'getBytes:bytesPerRow:fromRegion:mipmapLevel:',
                        readback,
                        width * 4,
                        ((0, 0, 0), (width, height, 1)),
                        0,
                    )
                    self.assertEqual(len(readback), 256 * 256 * 4)
                    self.assertEqual(bytes(readback), expected_pixel * (width * height))

    def test_256x256_heap_texture_and_vertex_buffer_red_quad_e2e(self) -> None:
        width, height = 256, 256
        metallib_bytes = build_metallib([
            ('vbuf_quad_vs', 'vertex', VBUF_QUAD_VS_IR),
            ('vbuf_quad_fs', 'fragment', VBUF_QUAD_FS_IR),
        ])

        with DummyMetalHarness(use_vulkan=True) as harness:
            dev = harness.dlsym('_MTLCreateSystemDefaultDevice')()
            lib = harness.msg_send(dev, 'newLibraryWithData:error:', metallib_bytes, 0)
            vs = harness.msg_send(lib, 'newFunctionWithName:', 'vbuf_quad_vs')
            fs = harness.msg_send(lib, 'newFunctionWithName:', 'vbuf_quad_fs')

            rp_desc = harness.msg_send(harness.objc_class('MTLRenderPipelineDescriptor'), 'new')
            harness.msg_send(rp_desc, 'setVertexFunction:', vs)
            harness.msg_send(rp_desc, 'setFragmentFunction:', fs)
            c0 = harness.msg_send(harness.msg_send(rp_desc, 'colorAttachments'), 'objectAtIndexedSubscript:', 0)
            harness.msg_send(c0, 'setPixelFormat:', MTLPixelFormat.RGBA8Unorm)
            pso = harness.msg_send(dev, 'newRenderPipelineStateWithDescriptor:error:', rp_desc, 0)

            # Allocate 256x256 target texture from an MTLHeap
            heap_desc = harness.msg_send(harness.objc_class('MTLHeapDescriptor'), 'new')
            harness.msg_send(heap_desc, 'setSize:', 2 * 1024 * 1024)
            harness.msg_send(heap_desc, 'setStorageMode:', MTLStorageMode.Private)
            heap = harness.msg_send(dev, 'newHeapWithDescriptor:', heap_desc)

            tex_desc = harness.msg_send(
                harness.objc_class('MTLTextureDescriptor'),
                'texture2DDescriptorWithPixelFormat:width:height:mipmapped:',
                MTLPixelFormat.RGBA8Unorm,
                width,
                height,
                0,
            )
            tex = harness.msg_send(heap, 'newTextureWithDescriptor:', tex_desc)

            # 6 vertices (2 triangles covering [-1, 1]^2) with solid red vertex color (1, 0, 0, 1)
            quad = [
                (-1.0, -1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                ( 1.0, -1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (-1.0,  1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (-1.0,  1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                ( 1.0, -1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                ( 1.0,  1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
            ]
            vbytes = b''.join(struct.pack('<8f', *v) for v in quad)
            vbuf = harness.msg_send(
                dev,
                'newBufferWithBytes:length:options:',
                vbytes,
                len(vbytes),
                MTLResourceOptions.StorageModeShared,
            )

            pass_desc = harness.msg_send(harness.objc_class('MTLRenderPassDescriptor'), 'renderPassDescriptor')
            pc0 = harness.msg_send(harness.msg_send(pass_desc, 'colorAttachments'), 'objectAtIndexedSubscript:', 0)
            harness.msg_send(pc0, 'setTexture:', tex)
            harness.msg_send(pc0, 'setLoadAction:', MTLLoadAction.Clear)
            harness.msg_send(pc0, 'setStoreAction:', MTLStoreAction.Store)
            harness.msg_send(pc0, 'setClearColor:', (0.0, 0.0, 1.0, 1.0))

            queue = harness.msg_send(dev, 'newCommandQueue')
            cb = harness.msg_send(queue, 'commandBuffer')
            enc = harness.msg_send(cb, 'renderCommandEncoderWithDescriptor:', pass_desc)
            harness.msg_send(enc, 'setRenderPipelineState:', pso)
            harness.msg_send(enc, 'setVertexBuffer:offset:atIndex:', vbuf, 0, 0)
            harness.msg_send(enc, 'drawPrimitives:vertexStart:vertexCount:', MTLPrimitiveType.Triangle, 0, 6)
            harness.msg_send(enc, 'endEncoding')
            harness.msg_send(cb, 'commit')
            harness.msg_send(cb, 'waitUntilCompleted')

            readback = bytearray(width * height * 4)
            harness.msg_send(
                tex,
                'getBytes:bytesPerRow:fromRegion:mipmapLevel:',
                readback,
                width * 4,
                None,
                0,
            )
            self.assertEqual(bytes(readback), b'\xff\x00\x00\xff' * (width * height))


if __name__ == '__main__':
    unittest.main(verbosity=2)
