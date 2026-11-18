#!/usr/bin/env python3
"""End-to-end AIR -> SPIR-V translation tests + 10-shader synthetic & 30-Apple-metallib benchmarks."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import (
    CompressedAIRBitcodeError,
    build_metallib,
    disassemble_air_bitcode,
    parse_metallib,
    unwrap_bitcode,
)
from air.spirv_emitter import validate_spirv_bytes
from air.translate import (
    UnsupportedAIRFeatureError,
    translate_air_module,
    translate_air_to_spirv,
)
from metal_heap_impl import VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, VulkanDeviceContext


class _VkShaderModuleCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('codeSize', ctypes.c_size_t),
        ('pCode', ctypes.POINTER(ctypes.c_uint32)),
    ]


# ---------------------------------------------------------------------------
# 10-Shader Representative AIR Fixture Suite (assembled into `.metallib`)
# ---------------------------------------------------------------------------

SHADER_1_CLEAR_FULLSCREEN_VS = r'''
source_filename = "clear_fullscreen_vertex"
target triple = "air64_v26-apple-macosx14.0.0"

; Full-screen triangle from vertex_id (0 -> (-1,-1), 1 -> (3,-1), 2 -> (-1,3))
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

SHADER_2_CLEAR_SOLID_RED_FS = r'''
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

SHADER_3_VERTEX_BUFFER_COLOR_VS = r'''
source_filename = "vertex_buffer_color_vs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.ColoredVertex = type { <4 x float>, <4 x float> }

define <{ <4 x float>, <4 x float> }> @vertex_buffer_color_vs(ptr addrspace(1) nocapture readonly %0, i32 %1) {
  %3 = zext i32 %1 to i64
  %4 = getelementptr inbounds %struct.ColoredVertex, ptr addrspace(1) %0, i64 %3, i32 0
  %5 = load <4 x float>, ptr addrspace(1) %4, align 16
  %6 = getelementptr inbounds %struct.ColoredVertex, ptr addrspace(1) %0, i64 %3, i32 1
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
!2 = !{ptr @vertex_buffer_color_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"position"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"color"}
!6 = !{!7, !8}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"ColoredVertex", !"air.arg_name", !"verts"}
!8 = !{i32 1, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

SHADER_4_INTERPOLATED_COLOR_FS = r'''
source_filename = "passthrough_interpolated_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @passthrough_interpolated_fs(<4 x float> %0) {
  %2 = insertelement <4 x float> %0, float 1.000000e+00, i64 3
  ret <4 x float> %2
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @passthrough_interpolated_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"color"}
'''

SHADER_5_UNIFORM_TRANSFORM_VS = r'''
source_filename = "uniform_transform_2d_vs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.Pos2D = type { <2 x float>, <2 x float> }
%struct.TransformUniforms = type { <2 x float>, <2 x float> }

define <{ <4 x float>, <2 x float> }> @uniform_transform_2d_vs(ptr addrspace(1) nocapture readonly %0, ptr addrspace(2) nocapture readonly %1, i32 %2) {
  %4 = zext i32 %2 to i64
  %5 = getelementptr inbounds %struct.Pos2D, ptr addrspace(1) %0, i64 %4, i32 0
  %6 = load <2 x float>, ptr addrspace(1) %5, align 8
  %7 = getelementptr inbounds %struct.Pos2D, ptr addrspace(1) %0, i64 %4, i32 1
  %8 = load <2 x float>, ptr addrspace(1) %7, align 8
  %9 = getelementptr inbounds %struct.TransformUniforms, ptr addrspace(2) %1, i64 0, i32 0
  %10 = load <2 x float>, ptr addrspace(2) %9, align 8
  %11 = getelementptr inbounds %struct.TransformUniforms, ptr addrspace(2) %1, i64 0, i32 1
  %12 = load <2 x float>, ptr addrspace(2) %11, align 8
  %13 = fmul fast <2 x float> %6, %10
  %14 = fadd fast <2 x float> %13, %12
  %15 = shufflevector <2 x float> %14, <2 x float> poison, <4 x i32> <i32 0, i32 1, i32 poison, i32 poison>
  %16 = shufflevector <4 x float> %15, <4 x float> <float poison, float poison, float 0.000000e+00, float 1.000000e+00>, <4 x i32> <i32 0, i32 1, i32 6, i32 7>
  %17 = insertvalue <{ <4 x float>, <2 x float> }> undef, <4 x float> %16, 0
  %18 = insertvalue <{ <4 x float>, <2 x float> }> %17, <2 x float> %8, 1
  ret <{ <4 x float>, <2 x float> }> %18
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @uniform_transform_2d_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"position"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!6 = !{!7, !8, !9}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"Pos2D", !"air.arg_name", !"vbuf"}
!8 = !{i32 1, !"air.buffer", !"air.location_index", i32 1, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_name", !"TransformUniforms", !"air.arg_name", !"ubuf"}
!9 = !{i32 2, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

SHADER_6_TEXTURED_TINT_FS = r'''
source_filename = "textured_tint_2d_fs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.TintUniform = type { <4 x float> }

define <4 x float> @textured_tint_2d_fs(<2 x float> %0, ptr addrspace(2) nocapture readonly %1, ptr addrspace(1) nocapture readonly %2, ptr addrspace(2) nocapture readonly %3) {
  %5 = call { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1) %2, ptr addrspace(2) %3, <2 x float> %0, i1 true, <2 x i32> zeroinitializer, i1 false, float 0.000000e+00, float 0.000000e+00, i32 0)
  %6 = extractvalue { <4 x float>, i8 } %5, 0
  %7 = getelementptr inbounds %struct.TintUniform, ptr addrspace(2) %1, i64 0, i32 0
  %8 = load <4 x float>, ptr addrspace(2) %7, align 16
  %9 = fmul fast <4 x float> %6, %8
  ret <4 x float> %9
}

declare { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1), ptr addrspace(2), <2 x float>, i1, <2 x i32>, i1, float, float, i32)

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @textured_tint_2d_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6, !7, !8, !9}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!7 = !{i32 1, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_name", !"TintUniform", !"air.arg_name", !"tint"}
!8 = !{i32 2, !"air.texture", !"air.location_index", i32 0, i32 1, !"air.sample", !"air.arg_type_name", !"texture2d<float, sample>", !"air.arg_name", !"tex"}
!9 = !{i32 3, !"air.sampler", !"air.location_index", i32 0, i32 1, !"air.arg_type_name", !"sampler", !"air.arg_name", !"samp"}
'''

SHADER_7_PROCEDURAL_MIX_CLAMP_FS = r'''
source_filename = "procedural_mix_clamp_fs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.Palette = type { <4 x float>, <4 x float> }

define <4 x float> @procedural_mix_clamp_fs(<2 x float> %0, ptr addrspace(2) nocapture readonly %1) {
  %3 = extractelement <2 x float> %0, i64 0
  %4 = extractelement <2 x float> %0, i64 1
  %5 = call fast float @air.fast_fmax.f32(float %3, float %4)
  %6 = call fast float @air.fast_fabs.f32(float %5)
  %7 = call fast float @air.fast_clamp.f32(float %6, float 0.000000e+00, float 1.000000e+00)
  %8 = getelementptr inbounds %struct.Palette, ptr addrspace(2) %1, i64 0, i32 0
  %9 = load <4 x float>, ptr addrspace(2) %8, align 16
  %10 = getelementptr inbounds %struct.Palette, ptr addrspace(2) %1, i64 0, i32 1
  %11 = load <4 x float>, ptr addrspace(2) %10, align 16
  %12 = insertelement <4 x float> poison, float %7, i64 0
  %13 = shufflevector <4 x float> %12, <4 x float> poison, <4 x i32> zeroinitializer
  %14 = call fast <4 x float> @air.mix.v4f32(<4 x float> %9, <4 x float> %11, <4 x float> %13)
  ret <4 x float> %14
}

declare float @air.fast_fmax.f32(float, float)
declare float @air.fast_fabs.f32(float)
declare float @air.fast_clamp.f32(float, float, float)
declare <4 x float> @air.mix.v4f32(<4 x float>, <4 x float>, <4 x float>)

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @procedural_mix_clamp_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6, !7}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!7 = !{i32 1, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_name", !"Palette", !"air.arg_name", !"palette"}
'''

SHADER_8_ALPHA_CUTOUT_DISCARD_FS = r'''
source_filename = "alpha_cutout_discard_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @alpha_cutout_discard_fs(<4 x float> %0) {
  %2 = extractelement <4 x float> %0, i64 3
  %3 = fcmp fast olt float %2, 5.000000e-01
  br i1 %3, label %4, label %5

4:
  call void @air.discard_fragment()
  br label %5

5:
  ret <4 x float> %0
}

declare void @air.discard_fragment()

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @alpha_cutout_discard_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"color"}
'''

SHADER_9_COMPUTE_SAXPY_CS = r'''
source_filename = "compute_saxpy_buffer_cs"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.SaxpyParams = type { float }

define void @compute_saxpy_buffer_cs(ptr addrspace(1) nocapture readonly %0, ptr addrspace(1) nocapture %1, ptr addrspace(2) nocapture readonly %2, i32 %3) {
  %5 = zext i32 %3 to i64
  %6 = getelementptr inbounds float, ptr addrspace(1) %0, i64 %5
  %7 = load float, ptr addrspace(1) %6, align 4
  %8 = getelementptr inbounds float, ptr addrspace(1) %1, i64 %5
  %9 = load float, ptr addrspace(1) %8, align 4
  %10 = getelementptr inbounds %struct.SaxpyParams, ptr addrspace(2) %2, i64 0, i32 0
  %11 = load float, ptr addrspace(2) %10, align 4
  %12 = fmul fast float %11, %7
  %13 = fadd fast float %12, %9
  store float %13, ptr addrspace(1) %8, align 4
  ret void
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.kernel = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @compute_saxpy_buffer_cs, !3, !4}
!3 = !{}
!4 = !{!5, !6, !7, !8}
!5 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"float", !"air.arg_name", !"x"}
!6 = !{i32 1, !"air.buffer", !"air.location_index", i32 1, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_name", !"float", !"air.arg_name", !"y"}
!7 = !{i32 2, !"air.buffer", !"air.location_index", i32 2, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_name", !"SaxpyParams", !"air.arg_name", !"params"}
!8 = !{i32 3, !"air.thread_position_in_grid", !"air.arg_type_name", !"uint", !"air.arg_name", !"gid"}
'''

SHADER_10_THREADGROUP_ATOMIC_HIST_CS = r'''
source_filename = "compute_threadgroup_atomic_hist_cs"
target triple = "air64_v26-apple-macosx14.0.0"

%"struct.metal::_atomic" = type { i32 }

define void @compute_threadgroup_atomic_hist_cs(ptr addrspace(1) nocapture %0, i32 %1) {
  %3 = zext i32 %1 to i64
  %4 = getelementptr inbounds %"struct.metal::_atomic", ptr addrspace(1) %0, i64 %3, i32 0
  call void @air.wg.barrier(i32 2, i32 1)
  %5 = call i32 @air.atomic.global.add.s.i32(ptr addrspace(1) %4, i32 1, i32 0, i32 2, i1 true)
  ret void
}

declare void @air.wg.barrier(i32, i32)
declare i32 @air.atomic.global.add.s.i32(ptr addrspace(1), i32, i32, i32, i1)

!air.version = !{!0}
!air.language_version = !{!1}
!air.kernel = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @compute_threadgroup_atomic_hist_cs, !3, !4}
!3 = !{}
!4 = !{!5, !6}
!5 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_name", !"metal::_atomic", !"air.arg_name", !"bins"}
!6 = !{i32 1, !"air.thread_position_in_grid", !"air.arg_type_name", !"uint", !"air.arg_name", !"gid"}
'''

TEN_SHADER_FIXTURE_SPECS: tuple[tuple[str, str, str, bool], ...] = (
    ('clear_fullscreen_vertex', 'vertex', SHADER_1_CLEAR_FULLSCREEN_VS, True),
    ('clear_solid_red_fragment', 'fragment', SHADER_2_CLEAR_SOLID_RED_FS, True),
    ('vertex_buffer_color_vs', 'vertex', SHADER_3_VERTEX_BUFFER_COLOR_VS, True),
    ('passthrough_interpolated_fs', 'fragment', SHADER_4_INTERPOLATED_COLOR_FS, True),
    ('uniform_transform_2d_vs', 'vertex', SHADER_5_UNIFORM_TRANSFORM_VS, True),
    ('textured_tint_2d_fs', 'fragment', SHADER_6_TEXTURED_TINT_FS, True),
    ('procedural_mix_clamp_fs', 'fragment', SHADER_7_PROCEDURAL_MIX_CLAMP_FS, True),
    ('alpha_cutout_discard_fs', 'fragment', SHADER_8_ALPHA_CUTOUT_DISCARD_FS, True),
    ('compute_saxpy_buffer_cs', 'compute', SHADER_9_COMPUTE_SAXPY_CS, True),
    ('compute_threadgroup_atomic_hist_cs', 'compute', SHADER_10_THREADGROUP_ATOMIC_HIST_CS, True),
)

APPLE_FIXTURES_DIR = WSL_DIR / 'air' / 'fixtures' / 'apple'


class TestAIRTranslateE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = VulkanDeviceContext()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ctx.close()

    def _assert_vk_shader_module_loads(self, spirv_bytes: bytes) -> None:
        word_count = len(spirv_bytes) // 4
        code_buf = (ctypes.c_uint32 * word_count).from_buffer_copy(spirv_bytes)
        info = _VkShaderModuleCreateInfo(
            sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
            pNext=None,
            flags=0,
            codeSize=len(spirv_bytes),
            pCode=code_buf,
        )
        fn_create = self.ctx.resolve(
            'vkCreateShaderModule',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(_VkShaderModuleCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fn_destroy = self.ctx.resolve('vkDestroyShaderModule', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
        mod = ctypes.c_uint64(0)
        res = int(fn_create(ctypes.c_void_p(self.ctx.device), ctypes.byref(info), None, ctypes.byref(mod)))
        self.assertEqual(res, 0)
        self.assertGreater(mod.value, 0)
        fn_destroy(ctypes.c_void_p(self.ctx.device), mod.value, None)

    def test_clear_color_metallib_pair_translates_and_validates_with_spirv_val(self) -> None:
        has_spirv_val = shutil.which('spirv-val') is not None
        metallib_bytes = build_metallib([
            ('clear_fullscreen_vertex', 'vertex', SHADER_1_CLEAR_FULLSCREEN_VS),
            ('clear_solid_red_fragment', 'fragment', SHADER_2_CLEAR_SOLID_RED_FS),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'clear_color.metallib'
            path.write_bytes(metallib_bytes)

            vs_spv = translate_air_to_spirv(path, 'vertex')
            fs_spv = translate_air_to_spirv(path, 'fragment')

            ok_vs, msg_vs = validate_spirv_bytes(vs_spv, require_spirv_val=has_spirv_val)
            self.assertTrue(ok_vs, msg_vs)
            ok_fs, msg_fs = validate_spirv_bytes(fs_spv, require_spirv_val=has_spirv_val)
            self.assertTrue(ok_fs, msg_fs)

            self._assert_vk_shader_module_loads(vs_spv)
            self._assert_vk_shader_module_loads(fs_spv)

    def test_ten_shader_metallib_fixture_suite_coverage(self) -> None:
        has_spirv_val = shutil.which('spirv-val') is not None
        archive_bytes = build_metallib([(name, stage, ir) for name, stage, ir, _ in TEN_SHADER_FIXTURE_SPECS])

        passed = 0
        failures: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ten_shader_suite.metallib'
            path.write_bytes(archive_bytes)

            for name, stage, _ir, expected_ok in TEN_SHADER_FIXTURE_SPECS:
                try:
                    translated = translate_air_module(path, stage, entry_point=name)
                    ok, msg = validate_spirv_bytes(translated.spirv_bytes, require_spirv_val=has_spirv_val)
                    self.assertTrue(ok, f'{name} failed validation: {msg}')
                    self._assert_vk_shader_module_loads(translated.spirv_bytes)
                    passed += 1
                    self.assertTrue(expected_ok, f'{name} unexpectedly succeeded')
                except UnsupportedAIRFeatureError as exc:
                    failures.append((name, str(exc)))
                    self.assertFalse(expected_ok, f'{name} unexpectedly failed: {exc}')

        coverage_pct = (passed / len(TEN_SHADER_FIXTURE_SPECS)) * 100.0
        self.assertEqual(passed, 10)
        self.assertAlmostEqual(coverage_pct, 100.0)
        self.assertEqual(len(failures), 0)

    def test_skip_0xca_proprietary_compressed_bitcode(self) -> None:
        # 1. Raw 0xca-prefixed proprietary compressed bitcode / container raises CompressedAIRBitcodeError
        raw_ca = b'\xca\x55\x00\x01' + b'\xaa' * 60
        with self.assertRaises(CompressedAIRBitcodeError):
            unwrap_bitcode(raw_ca)
        with self.assertRaises(CompressedAIRBitcodeError):
            disassemble_air_bitcode(raw_ca)
        with self.assertRaises(CompressedAIRBitcodeError):
            parse_metallib(raw_ca)

        # 2. Darwin bitcode wrapper (0x0B17C0DE) wrapping a 0xca compressed stream raises CompressedAIRBitcodeError
        wrapped_ca = struct.pack('<5I', 0x0B17C0DE, 0, 20, len(raw_ca), 0x0100000C) + raw_ca
        with self.assertRaises(CompressedAIRBitcodeError):
            unwrap_bitcode(wrapped_ca)

        # 3. Universal Fat container (0xCAFEBABE, starts with 0xca!) is properly unwrapped rather than skipped
        fat_fixture = APPLE_FIXTURES_DIR / '17_CoreImage_sdk_fat.metallib'
        self.assertTrue(fat_fixture.is_file(), f'Missing staged fixture {fat_fixture}')
        self.assertEqual(fat_fixture.read_bytes()[:4], b'\xca\xfe\xba\xbe')
        fat_arch = parse_metallib(fat_fixture)
        self.assertGreaterEqual(len(fat_arch.entries), 70)

    def test_thirty_apple_metallib_fixtures_coverage(self) -> None:
        has_spirv_val = shutil.which('spirv-val') is not None
        manifest_path = APPLE_FIXTURES_DIR / 'manifest.json'
        self.assertTrue(manifest_path.is_file(), f'Missing fixture manifest: {manifest_path}')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(len(manifest), 30, 'Expected exactly 30 diverse Apple .metallib fixtures')

        libs_non_empty = 0
        libs_with_any_pass = 0
        libs_first_entry_pass = 0
        sampled_total = 0
        sampled_passed = 0
        skipped_compressed = 0
        per_lib_summary: list[str] = []

        for item in manifest:
            fname = item['fixture']
            fpath = APPLE_FIXTURES_DIR / fname
            self.assertTrue(fpath.is_file(), f'Missing Apple metallib fixture: {fpath}')

            try:
                arch = parse_metallib(fpath)
            except CompressedAIRBitcodeError:
                skipped_compressed += 1
                per_lib_summary.append(f'  [SKIP-0xca] {fname}')
                continue

            if len(arch.entries) == 0:
                per_lib_summary.append(f'  [EMPTY  0/0] {fname} (0-entry umbrella header)')
                continue

            libs_non_empty += 1

            # Deterministic stratified sample across stages (up to 28 shaders per library)
            selected: list[tuple[int, object]] = []
            seen_idx: set[int] = set()
            for target_st in ('vertex', 'fragment', 'compute', 'visible'):
                for idx_e, entry in enumerate(arch.entries):
                    if entry.stage == target_st and idx_e not in seen_idx:
                        selected.append((idx_e, entry))
                        seen_idx.add(idx_e)
                        if sum(1 for _, se in selected if se.stage == target_st) >= 7:
                            break
            for idx_e, entry in enumerate(arch.entries):
                if len(selected) >= 25:
                    break
                if idx_e not in seen_idx:
                    selected.append((idx_e, entry))
                    seen_idx.add(idx_e)
            selected.sort(key=lambda t: t[0])

            lib_passed = 0
            lib_tested = 0
            first_ok = False
            for pos, (_idx_e, entry) in enumerate(selected):
                try:
                    translated = translate_air_module(fpath, entry.stage, entry_point=entry.name)
                except CompressedAIRBitcodeError:
                    skipped_compressed += 1
                    continue
                except Exception:
                    lib_tested += 1
                    sampled_total += 1
                    continue

                lib_tested += 1
                sampled_total += 1
                ok, _msg = validate_spirv_bytes(translated.spirv_bytes, require_spirv_val=has_spirv_val)
                if ok:
                    self._assert_vk_shader_module_loads(translated.spirv_bytes)
                    lib_passed += 1
                    sampled_passed += 1
                    if pos == 0:
                        first_ok = True

            if lib_passed > 0:
                libs_with_any_pass += 1
            if first_ok:
                libs_first_entry_pass += 1
            per_lib_summary.append(
                f'  [{lib_passed:2d}/{lib_tested:2d} pass] {fname:45s} (archive entries={len(arch.entries)})'
            )

        lib_any_pct = 100.0 * libs_with_any_pass / len(manifest)
        lib_non_empty_pct = 100.0 * libs_with_any_pass / max(1, libs_non_empty)
        shader_pct = 100.0 * sampled_passed / max(1, sampled_total)
        print(
            f'\n[30-Apple-Metallib Coverage] '
            f'libs_any_pass={libs_with_any_pass}/{len(manifest)} ({lib_any_pct:.1f}%, '
            f'{libs_with_any_pass}/{libs_non_empty}={lib_non_empty_pct:.1f}% non-empty), '
            f'libs_first_entry={libs_first_entry_pass}/{len(manifest)}, '
            f'sampled_shaders={sampled_passed}/{sampled_total} ({shader_pct:.1f}%), '
            f'skipped_0xca={skipped_compressed}'
        )
        for line in per_lib_summary:
            print(line)

        self.assertEqual(libs_non_empty, 29)
        self.assertGreaterEqual(libs_with_any_pass, 28)
        self.assertGreaterEqual(libs_first_entry_pass, 20)
        self.assertGreaterEqual(sampled_passed, 310)
        self.assertGreaterEqual(shader_pct, 55.0)

    def test_real_xcode_27_2_shaders_translate_and_validate_if_readable(self) -> None:
        xcode_lib = Path(
            '/root/macrun-apps/Xcode27_2/Xcode.app/Contents/SharedFrameworks/'
            'DTGanacheImageViewer.framework/Versions/A/Resources/default.metallib'
        )
        try:
            readable = os.access(xcode_lib, os.R_OK)
        except OSError:
            readable = False
        if not readable:
            self.skipTest('Xcode 27.2 default.metallib requires root access in WSL')

        has_spirv_val = shutil.which('spirv-val') is not None
        real_targets = (
            ('edgeVertexShader', 'vertex'),
            ('edgeFragmentShader', 'fragment'),
            ('stencilVertexShader', 'vertex'),
            ('stencilFragmentShader', 'fragment'),
            ('emptyFragmentShader', 'fragment'),
        )
        for ep_name, stage in real_targets:
            translated = translate_air_module(xcode_lib, stage, entry_point=ep_name)
            ok, msg = validate_spirv_bytes(translated.spirv_bytes, require_spirv_val=has_spirv_val)
            self.assertTrue(ok, f'Real Xcode shader {ep_name} failed spirv-val: {msg}')
            self._assert_vk_shader_module_loads(translated.spirv_bytes)


if __name__ == '__main__':
    unittest.main(verbosity=2)
