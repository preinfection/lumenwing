#!/usr/bin/env python3
"""Tests for Phase 2.B `wsl/air/parser.py` (`.metallib` & AIR bitcode/IR parser)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import (
    assemble_air_bitcode,
    build_metallib,
    parse_air_module,
    parse_metallib,
    unwrap_bitcode,
)

SAMPLE_VERTEX_IR = r'''
source_filename = "sample_vs.metal"
target datalayout = "e-p:64:64:64-i32:32:32-f32:32:32-v128:128:128"
target triple = "air64_v26-apple-macosx14.0.0"

%struct.VertexIn = type { <4 x float>, <4 x float> }
%struct.Uniforms = type { <4 x float> }

define <{ <4 x float>, <4 x float> }> @sample_vs(ptr addrspace(1) nocapture readonly %0, ptr addrspace(2) nocapture readonly %1, i32 %2) {
  %4 = zext i32 %2 to i64
  %5 = getelementptr inbounds %struct.VertexIn, ptr addrspace(1) %0, i64 %4, i32 0
  %6 = load <4 x float>, ptr addrspace(1) %5, align 16
  %7 = getelementptr inbounds %struct.VertexIn, ptr addrspace(1) %0, i64 %4, i32 1
  %8 = load <4 x float>, ptr addrspace(1) %7, align 16
  %9 = getelementptr inbounds %struct.Uniforms, ptr addrspace(2) %1, i64 0, i32 0
  %10 = load <4 x float>, ptr addrspace(2) %9, align 16
  %11 = fadd fast <4 x float> %6, %10
  %12 = insertvalue <{ <4 x float>, <4 x float> }> undef, <4 x float> %11, 0
  %13 = insertvalue <{ <4 x float>, <4 x float> }> %12, <4 x float> %8, 1
  ret <{ <4 x float>, <4 x float> }> %13
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}

!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @sample_vs, !3, !6}
!3 = !{!4, !5}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"position"}
!5 = !{!"air.vertex_output", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"color"}
!6 = !{!7, !8, !9}
!7 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_name", !"VertexIn", !"air.arg_name", !"vertices"}
!8 = !{i32 1, !"air.buffer", !"air.location_index", i32 1, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_name", !"Uniforms", !"air.arg_name", !"uniforms"}
!9 = !{i32 2, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

SAMPLE_FRAGMENT_IR = r'''
source_filename = "sample_fs.metal"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @sample_fs(<4 x float> %0, <2 x float> %1, ptr addrspace(1) nocapture readonly %2, ptr addrspace(2) nocapture readonly %3) {
  %5 = call { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1) %2, ptr addrspace(2) %3, <2 x float> %1, i1 true, <2 x i32> zeroinitializer, i1 false, float 0.0, float 0.0, i32 0)
  %6 = extractvalue { <4 x float>, i8 } %5, 0
  %7 = fmul fast <4 x float> %6, %0
  ret <4 x float> %7
}

declare { <4 x float>, i8 } @air.sample_texture_2d.v4f32(ptr addrspace(1), ptr addrspace(2), <2 x float>, i1, <2 x i32>, i1, float, float, i32)

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}

!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @sample_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6, !7, !8, !9}
!6 = !{i32 0, !"air.fragment_input", !"user(locn0)", !"air.arg_type_name", !"float4", !"air.arg_name", !"color"}
!7 = !{i32 1, !"air.fragment_input", !"user(locn1)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!8 = !{i32 2, !"air.texture", !"air.location_index", i32 0, i32 1, !"air.sample", !"air.arg_type_name", !"texture2d<float, sample>", !"air.arg_name", !"tex"}
!9 = !{i32 3, !"air.sampler", !"air.location_index", i32 0, i32 1, !"air.arg_type_name", !"sampler", !"air.arg_name", !"samp"}
'''


class TestAIRParser(unittest.TestCase):
    def test_bitcode_assemble_unwrap_and_parse_vertex_metadata(self) -> None:
        wrapped_bc = assemble_air_bitcode(SAMPLE_VERTEX_IR, wrap_darwin=True)
        self.assertEqual(wrapped_bc[:4], b'\xde\xc0\x17\x0b')
        raw_bc = unwrap_bitcode(wrapped_bc)
        self.assertEqual(raw_bc[:4], b'BC\xc0\xde')

        mod = parse_air_module(wrapped_bc)
        self.assertEqual(mod.air_version, (2, 6, 0))
        self.assertEqual(mod.language_version, ('Metal', 3, 1, 0))
        self.assertIn('air64_v26', mod.target_triple)
        self.assertIn('%struct.VertexIn', mod.structs)
        self.assertIn('%struct.Uniforms', mod.structs)

        ep = mod.find_entry_point(stage='vertex')
        self.assertEqual(ep.name, 'sample_vs')
        self.assertEqual([o.kind for o in ep.outputs], ['position', 'vertex_output'])
        self.assertEqual(len(ep.bound_buffers), 2)
        self.assertEqual(ep.bound_buffers[0].location_index, 0)
        self.assertEqual(ep.bound_buffers[0].arg_name, 'vertices')
        self.assertEqual(ep.bound_buffers[1].location_index, 1)
        self.assertEqual(ep.bound_buffers[1].address_space, 2)

        fn = mod.functions['sample_vs']
        self.assertEqual(len(fn.params), 3)
        self.assertEqual(len(fn.blocks), 1)
        self.assertEqual(fn.blocks[0].instructions[-1].opcode, 'ret')

    def test_metallib_archive_roundtrip_and_texture_sampler_extraction(self) -> None:
        blob = build_metallib([
            ('sample_vs', 'vertex', SAMPLE_VERTEX_IR),
            ('sample_fs', 'fragment', SAMPLE_FRAGMENT_IR),
        ])
        self.assertEqual(blob[:4], b'MTLB')

        with tempfile.TemporaryDirectory() as tmp:
            lib_path = Path(tmp) / 'default.metallib'
            lib_path.write_bytes(blob)

            archive = parse_metallib(lib_path)
            self.assertEqual(len(archive.entries), 2)
            self.assertEqual(archive.entries[0].name, 'sample_vs')
            self.assertEqual(archive.entries[0].stage, 'vertex')
            self.assertEqual(archive.entries[1].name, 'sample_fs')
            self.assertEqual(archive.entries[1].stage, 'fragment')

            fs_mod = parse_air_module(lib_path, stage='fragment')
            fs_ep = fs_mod.find_entry_point(stage='fragment')
            self.assertEqual(fs_ep.name, 'sample_fs')
            self.assertEqual(len(fs_ep.bound_textures), 1)
            self.assertEqual(fs_ep.bound_textures[0].arg_name, 'tex')
            self.assertEqual(fs_ep.bound_textures[0].location_index, 0)
            self.assertEqual(len(fs_ep.bound_samplers), 1)
            self.assertEqual(fs_ep.outputs[0].kind, 'render_target')

    def test_real_xcode_metallib_if_readable(self) -> None:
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

        archive = parse_metallib(xcode_lib)
        self.assertGreaterEqual(len(archive.entries), 20)
        vs_mod = parse_air_module(xcode_lib, stage='vertex', entry_name='edgeVertexShader')
        vs_ep = vs_mod.find_entry_point(stage='vertex', name='edgeVertexShader')
        self.assertEqual(len(vs_ep.bound_buffers), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
