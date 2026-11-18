#!/usr/bin/env python3
"""Tests for Phase 2.C `wsl/metal_command_impl.py` (textured + vertex-buffered GPU draw)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import struct
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import build_metallib
from arm64_metal_shim import (
    MTLCommandBufferStatus,
    MTLLoadAction,
    MTLPixelFormat,
    MTLPrimitiveType,
    MTLResourceOptions,
    MTLStoreAction,
)
from metal_buffer_impl import VulkanBufferImpl
from metal_command_impl import (
    VkDescriptorBufferInfo,
    VkDescriptorImageInfo,
    VkDescriptorPoolCreateInfo,
    VkDescriptorPoolSize,
    VkDescriptorSetAllocateInfo,
    VkFramebufferCreateInfo,
    VkRenderPassBeginInfo,
    VkWriteDescriptorSet,
    VulkanCommandQueueImpl,
)
from metal_heap_impl import VulkanDeviceContext
from metal_pipeline_impl import VulkanLibraryImpl, VulkanRenderPipelineStateImpl
from metal_texture_impl import VulkanTextureImpl

QUAD_VS_IR = r'''
source_filename = "quad_vs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.QuadVertex = type { <4 x float>, <2 x float>, <2 x float> }

define <{ <4 x float>, <2 x float> }> @quad_vs(ptr addrspace(1) nocapture readonly %0, i32 %1) {
  %3 = zext i32 %1 to i64
  %4 = getelementptr inbounds %struct.QuadVertex, ptr addrspace(1) %0, i64 %3, i32 0
  %5 = load <4 x float>, ptr addrspace(1) %4, align 16
  %6 = getelementptr inbounds %struct.QuadVertex, ptr addrspace(1) %0, i64 %3, i32 1
  %7 = load <2 x float>, ptr addrspace(1) %6, align 8
  %8 = insertvalue <{ <4 x float>, <2 x float> }> undef, <4 x float> %5, 0
  %9 = insertvalue <{ <4 x float>, <2 x float> }> %8, <2 x float> %7, 1
  ret <{ <4 x float>, <2 x float> }> %9
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @quad_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"pos"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!6 = !{!7, !8}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"QuadVertex", !"air.arg_name", !"vbuf"}
!8 = !{i32 1, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

QUAD_FS_IR = r'''
source_filename = "quad_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @quad_fs(<2 x float> %0, ptr addrspace(1) nocapture readonly %1, ptr addrspace(2) nocapture readonly %2) {
  %4 = call { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1) %1, ptr addrspace(2) %2, <2 x float> %0, i1 true, <2 x i32> zeroinitializer, i1 false, float 0.0, float 0.0, i32 0)
  %5 = extractvalue { <4 x float>, i8 } %4, 0
  ret <4 x float> %5
}

declare { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1), ptr addrspace(2), <2 x float>, i1, <2 x i32>, i1, float, float, i32)

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @quad_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6, !7, !8}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!7 = !{i32 1, !"air.texture", !"air.location_index", i32 0, i32 1, !"air.sample", !"air.arg_type_name", !"texture2d<float, sample>", !"air.arg_name", !"srcTex"}
!8 = !{i32 2, !"air.sampler", !"air.location_index", i32 0, i32 1, !"air.arg_type_name", !"sampler", !"air.arg_name", !"samp"}
'''


class TestMetalCommandImpl(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = VulkanDeviceContext()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ctx.close()

    def test_vulkan_command_and_descriptor_struct_sizes(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(VkFramebufferCreateInfo), 64)
            self.assertEqual(ctypes.sizeof(VkRenderPassBeginInfo), 64)
            self.assertEqual(ctypes.sizeof(VkDescriptorPoolSize), 8)
            self.assertEqual(ctypes.sizeof(VkDescriptorPoolCreateInfo), 40)
            self.assertEqual(ctypes.sizeof(VkDescriptorSetAllocateInfo), 40)
            self.assertEqual(ctypes.sizeof(VkDescriptorBufferInfo), 24)
            self.assertEqual(ctypes.sizeof(VkDescriptorImageInfo), 24)
            self.assertEqual(ctypes.sizeof(VkWriteDescriptorSet), 64)

    def test_render_command_encoder_vertex_buffer_and_fragment_texture_draw(self) -> None:
        archive = build_metallib([
            ('quad_vs', 'vertex', QUAD_VS_IR),
            ('quad_fs', 'fragment', QUAD_FS_IR),
        ])
        lib = VulkanLibraryImpl(self.ctx, archive)
        pso = VulkanRenderPipelineStateImpl.from_shaders(
            self.ctx,
            vertex_shader=lib.new_function('quad_vs'),
            fragment_shader=lib.new_function('quad_fs'),
            color_pixel_format=MTLPixelFormat.RGBA8Unorm,
        )

        # Create 16x16 solid green source texture (R=0, G=255, B=0, A=255)
        src_tex = VulkanTextureImpl.from_descriptor(
            self.ctx,
            {'pixelFormat': MTLPixelFormat.RGBA8Unorm, 'width': 16, 'height': 16},
        )
        src_tex.replace_region(None, 0, b'\x00\xff\x00\xff' * (16 * 16), 16 * 4)

        # Create 32x32 render target texture
        dst_tex = VulkanTextureImpl.from_descriptor(
            self.ctx,
            {'pixelFormat': MTLPixelFormat.RGBA8Unorm, 'width': 32, 'height': 32},
        )

        # Pack 6 vertices (2 triangles covering [-1, 1]^2) at byte offset 256 (aligned to minStorageBufferOffsetAlignment)
        verts = [
            (-1.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
            ( 1.0, -1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
            (-1.0,  1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0),
            (-1.0,  1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0),
            ( 1.0, -1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
            ( 1.0,  1.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0),
        ]
        vbytes = b''.join(struct.pack('<8f', *v) for v in verts)
        padded_vbuf = bytes(256) + vbytes
        vbuf = VulkanBufferImpl.from_bytes(
            self.ctx,
            padded_vbuf,
            len(padded_vbuf),
            options=MTLResourceOptions.StorageModeShared,
        )

        try:
            queue = VulkanCommandQueueImpl(self.ctx)
            cmd_buf = queue.command_buffer(label='TexturedQuadCB')
            self.assertEqual(cmd_buf.status, MTLCommandBufferStatus.NotEnqueued)
            cmd_buf.enqueue()
            self.assertEqual(cmd_buf.status, MTLCommandBufferStatus.Enqueued)

            enc = cmd_buf.render_command_encoder(
                color_texture=dst_tex,
                load_action=MTLLoadAction.Clear,
                store_action=MTLStoreAction.Store,
                clear_color=(0.0, 0.0, 0.0, 0.0),
            )
            enc.set_render_pipeline_state(pso)
            enc.set_vertex_buffer(vbuf, offset=256, index=0)
            enc.set_fragment_texture(src_tex, index=0)
            enc.draw_primitives(MTLPrimitiveType.Triangle, vertex_start=0, vertex_count=6)
            enc.end_encoding()

            cmd_buf.commit()
            cmd_buf.wait_until_completed()
            self.assertEqual(cmd_buf.status, MTLCommandBufferStatus.Completed)

            rendered = dst_tex.get_bytes(None, 32 * 4, None, 0)
            self.assertEqual(rendered, b'\x00\xff\x00\xff' * (32 * 32))
        finally:
            vbuf.destroy()
            src_tex.destroy()
            dst_tex.destroy()
            pso.destroy()

    def test_blit_command_encoder_copy_and_synchronize(self) -> None:
        src = VulkanBufferImpl.from_bytes(self.ctx, b'VulkanBlitCopy!!' * 4, 64, options=MTLResourceOptions.StorageModeShared)
        dst = VulkanBufferImpl.from_length(self.ctx, 64, options=MTLResourceOptions.StorageModeManaged)
        try:
            queue = VulkanCommandQueueImpl(self.ctx)
            cb = queue.command_buffer()
            blit = cb.blit_command_encoder()
            blit.copy_from_buffer(src, 0, dst, 0, 64)
            blit.synchronize_resource(dst)
            blit.end_encoding()
            cb.commit()
            cb.wait_until_completed()

            self.assertEqual(ctypes.string_at(dst.contents, 64), b'VulkanBlitCopy!!' * 4)
        finally:
            src.destroy()
            dst.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
