#!/usr/bin/env python3
"""Tests for Phase 2.C `wsl/metal_pipeline_impl.py` (`VkPipeline` + `VkPipelineLayout`)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import build_metallib
from arm64_metal_shim import MTLPixelFormat, MTLPrimitiveType
from metal_heap_impl import VulkanDeviceContext
from metal_pipeline_impl import (
    VkAttachmentDescription,
    VkAttachmentReference,
    VkDescriptorSetLayoutBinding,
    VkDescriptorSetLayoutCreateInfo,
    VkGraphicsPipelineCreateInfo,
    VkPipelineColorBlendAttachmentState,
    VkPipelineColorBlendStateCreateInfo,
    VkPipelineDynamicStateCreateInfo,
    VkPipelineInputAssemblyStateCreateInfo,
    VkPipelineLayoutCreateInfo,
    VkPipelineMultisampleStateCreateInfo,
    VkPipelineRasterizationStateCreateInfo,
    VkPipelineShaderStageCreateInfo,
    VkPipelineVertexInputStateCreateInfo,
    VkPipelineViewportStateCreateInfo,
    VkRect2D,
    VkRenderPassCreateInfo,
    VkShaderModuleCreateInfo,
    VkSubpassDependency,
    VkSubpassDescription,
    VkViewport,
    VulkanLibraryImpl,
    VulkanRenderPipelineStateImpl,
)

VS_IR = r'''
source_filename = "pipe_vs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.V = type { <4 x float>, <2 x float> }

define <{ <4 x float>, <2 x float> }> @pipe_vs(ptr addrspace(1) nocapture readonly %0, i32 %1) {
  %3 = zext i32 %1 to i64
  %4 = getelementptr inbounds %struct.V, ptr addrspace(1) %0, i64 %3, i32 0
  %5 = load <4 x float>, ptr addrspace(1) %4, align 16
  %6 = getelementptr inbounds %struct.V, ptr addrspace(1) %0, i64 %3, i32 1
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
!2 = !{ptr @pipe_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"pos"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!6 = !{!7, !8}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"V", !"air.arg_name", !"vbuf"}
!8 = !{i32 1, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

FS_IR = r'''
source_filename = "pipe_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @pipe_fs(<2 x float> %0, ptr addrspace(1) nocapture readonly %1, ptr addrspace(2) nocapture readonly %2) {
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
!2 = !{ptr @pipe_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6, !7, !8}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!7 = !{i32 1, !"air.texture", !"air.location_index", i32 0, i32 1, !"air.sample", !"air.arg_type_name", !"texture2d<float, sample>", !"air.arg_name", !"tex"}
!8 = !{i32 2, !"air.sampler", !"air.location_index", i32 0, i32 1, !"air.arg_type_name", !"sampler", !"air.arg_name", !"samp"}
'''


class TestMetalPipelineImpl(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = VulkanDeviceContext()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ctx.close()

    def test_vulkan_pipeline_struct_sizes(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(VkShaderModuleCreateInfo), 40)
            self.assertEqual(ctypes.sizeof(VkDescriptorSetLayoutBinding), 24)
            self.assertEqual(ctypes.sizeof(VkDescriptorSetLayoutCreateInfo), 32)
            self.assertEqual(ctypes.sizeof(VkPipelineLayoutCreateInfo), 48)
            self.assertEqual(ctypes.sizeof(VkAttachmentDescription), 36)
            self.assertEqual(ctypes.sizeof(VkAttachmentReference), 8)
            self.assertEqual(ctypes.sizeof(VkSubpassDescription), 72)
            self.assertEqual(ctypes.sizeof(VkSubpassDependency), 28)
            self.assertEqual(ctypes.sizeof(VkRenderPassCreateInfo), 64)
            self.assertEqual(ctypes.sizeof(VkPipelineShaderStageCreateInfo), 48)
            self.assertEqual(ctypes.sizeof(VkPipelineVertexInputStateCreateInfo), 48)
            self.assertEqual(ctypes.sizeof(VkPipelineInputAssemblyStateCreateInfo), 32)
            self.assertEqual(ctypes.sizeof(VkViewport), 24)
            self.assertEqual(ctypes.sizeof(VkRect2D), 16)
            self.assertEqual(ctypes.sizeof(VkPipelineViewportStateCreateInfo), 48)
            self.assertEqual(ctypes.sizeof(VkPipelineRasterizationStateCreateInfo), 64)
            self.assertEqual(ctypes.sizeof(VkPipelineMultisampleStateCreateInfo), 48)
            self.assertEqual(ctypes.sizeof(VkPipelineColorBlendAttachmentState), 32)
            self.assertEqual(ctypes.sizeof(VkPipelineColorBlendStateCreateInfo), 56)
            self.assertEqual(ctypes.sizeof(VkPipelineDynamicStateCreateInfo), 32)
            self.assertEqual(ctypes.sizeof(VkGraphicsPipelineCreateInfo), 144)

    def test_library_function_and_vk_graphics_pipeline_creation(self) -> None:
        metallib_bytes = build_metallib([
            ('pipe_vs', 'vertex', VS_IR),
            ('pipe_fs', 'fragment', FS_IR),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            lib_path = Path(tmp) / 'pipe.metallib'
            lib_path.write_bytes(metallib_bytes)

            lib = VulkanLibraryImpl(self.ctx, lib_path, label='TestLib')
            self.assertEqual(lib.function_names, ['pipe_vs', 'pipe_fs'])

            vs_fn = lib.new_function('pipe_vs')
            fs_fn = lib.new_function('pipe_fs')
            self.assertEqual(vs_fn.stage, 'vertex')
            self.assertEqual(fs_fn.stage, 'fragment')

            pso = VulkanRenderPipelineStateImpl.from_shaders(
                self.ctx,
                vertex_shader=vs_fn,
                fragment_shader=fs_fn,
                color_pixel_format=MTLPixelFormat.BGRA8Unorm,
                blending_enabled=True,
                primitive_topology=MTLPrimitiveType.Triangle,
                label='TexturedPSO',
            )
            try:
                self.assertGreater(pso.vk_pipeline, 0)
                self.assertGreater(pso.vk_pipeline_layout, 0)
                self.assertGreater(pso.vk_render_pass, 0)
                self.assertGreater(pso.set_layouts[0], 0)
                self.assertGreater(pso.set_layouts[1], 0)
                self.assertEqual(len(pso.descriptor_bindings), 2)
            finally:
                pso.destroy()
            self.assertEqual(pso.vk_pipeline, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
