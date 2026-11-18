#!/usr/bin/env python3
"""Tests for Phase 2.B `wsl/air/spirv_emitter.py` (binary SPIR-V 1.3 builder)."""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.spirv_emitter import (
    BUILTIN_GLOBAL_INVOCATION_ID,
    BUILTIN_POSITION,
    BUILTIN_VERTEX_INDEX,
    EXEC_MODE_LOCAL_SIZE,
    EXEC_MODE_ORIGIN_UPPER_LEFT,
    EXEC_MODEL_FRAGMENT,
    EXEC_MODEL_GLCOMPUTE,
    EXEC_MODEL_VERTEX,
    GLSL_FCLAMP,
    OP_ACCESS_CHAIN,
    OP_COMPOSITE_CONSTRUCT,
    OP_COMPOSITE_EXTRACT,
    OP_F_ADD,
    OP_F_MUL,
    OP_LOAD,
    OP_RETURN,
    OP_STORE,
    SC_INPUT,
    SC_OUTPUT,
    SC_STORAGE_BUFFER,
    SPIRV_MAGIC,
    SPIRV_VERSION_1_3,
    SPIRVModule,
    validate_spirv_bytes,
)


class TestSPIRVEmitter(unittest.TestCase):
    def test_header_magic_type_deduplication_and_fragment_validation(self) -> None:
        m = SPIRVModule()
        f32 = m.type_float(32)
        self.assertEqual(f32, m.type_float(32))  # Deduplicated!
        v4f = m.type_vector(f32, 4)
        self.assertEqual(v4f, m.type_vector(f32, 4))

        out_color = m.global_variable(SC_OUTPUT, v4f, name='fragColor', location=0)
        red = m.const_composite(v4f, [m.const_f32(1.0), m.const_f32(0.0), m.const_f32(0.0), m.const_f32(1.0)])

        fn = m.new_function(m.type_void(), name='main')
        entry = fn.new_block('entry')
        entry.emit_raw(OP_STORE, out_color, red)
        entry.emit_raw(OP_RETURN, is_terminator=True)

        m.add_entry_point(EXEC_MODEL_FRAGMENT, fn.func_id, 'main', [out_color])
        m.add_execution_mode(fn.func_id, EXEC_MODE_ORIGIN_UPPER_LEFT)

        spv = m.to_bytes()
        magic, ver, _gen, bound, schema = struct.unpack_from('<5I', spv, 0)
        self.assertEqual(magic, SPIRV_MAGIC)
        self.assertEqual(ver, SPIRV_VERSION_1_3)
        self.assertGreater(bound, 5)
        self.assertEqual(schema, 0)

        ok, msg = validate_spirv_bytes(spv)
        self.assertTrue(ok, msg)

    def test_vertex_builtin_and_glsl_ext_inst_validation(self) -> None:
        m = SPIRVModule()
        u32 = m.type_int(32, 0)
        f32 = m.type_float(32)
        v4f = m.type_vector(f32, 4)

        vid_var = m.global_variable(SC_INPUT, u32, name='vid', builtin=BUILTIN_VERTEX_INDEX)
        pos_var = m.global_variable(SC_OUTPUT, v4f, name='gl_Position', builtin=BUILTIN_POSITION)

        fn = m.new_function(m.type_void(), name='main')
        blk = fn.new_block('entry')
        _vid = m.emit_result(blk, OP_LOAD, u32, vid_var)
        clamped = m.emit_glsl(blk, GLSL_FCLAMP, f32, m.const_f32(1.5), m.const_f32(0.0), m.const_f32(1.0))
        summed = m.emit_result(blk, OP_F_ADD, f32, clamped, m.const_f32(-0.5))
        pos = m.emit_result(blk, OP_COMPOSITE_CONSTRUCT, v4f, summed, m.const_f32(0.0), m.const_f32(0.0), m.const_f32(1.0))
        blk.emit_raw(OP_STORE, pos_var, pos)
        blk.emit_raw(OP_RETURN, is_terminator=True)

        m.add_entry_point(EXEC_MODEL_VERTEX, fn.func_id, 'main', [vid_var, pos_var])
        ok, msg = validate_spirv_bytes(m.to_bytes())
        self.assertTrue(ok, msg)

    def test_compute_storage_buffer_and_local_size_validation(self) -> None:
        m = SPIRVModule()
        u32 = m.type_int(32, 0)
        v3u = m.type_vector(u32, 3)
        f32 = m.type_float(32)

        rt_arr = m.type_runtime_array(f32, array_stride=4)
        blk_ty = m.type_struct([rt_arr], name='SSBO', block=True, member_offsets=[0])
        ssbo_var = m.global_variable(SC_STORAGE_BUFFER, blk_ty, name='data', descriptor_set=0, binding=0)
        gid_var = m.global_variable(SC_INPUT, v3u, name='gid', builtin=BUILTIN_GLOBAL_INVOCATION_ID)

        fn = m.new_function(m.type_void(), name='main')
        blk = fn.new_block('entry')
        gid = m.emit_result(blk, OP_LOAD, v3u, gid_var)
        gx = m.emit_result(blk, OP_COMPOSITE_EXTRACT, u32, gid, 0)
        ptr_f32 = m.type_pointer(SC_STORAGE_BUFFER, f32)
        elem_ptr = m.emit_result(blk, OP_ACCESS_CHAIN, ptr_f32, ssbo_var, m.const_u32(0), gx)
        cur = m.emit_result(blk, OP_LOAD, f32, elem_ptr)
        doubled = m.emit_result(blk, OP_F_MUL, f32, cur, m.const_f32(2.0))
        blk.emit_raw(OP_STORE, elem_ptr, doubled)
        blk.emit_raw(OP_RETURN, is_terminator=True)

        m.add_entry_point(EXEC_MODEL_GLCOMPUTE, fn.func_id, 'main', [gid_var])
        m.add_execution_mode(fn.func_id, EXEC_MODE_LOCAL_SIZE, 64, 1, 1)

        ok, msg = validate_spirv_bytes(m.to_bytes())
        self.assertTrue(ok, msg)


if __name__ == '__main__':
    unittest.main(verbosity=2)
