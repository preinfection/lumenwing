#!/usr/bin/env python3
"""AIR -> Vulkan SPIR-V 1.3 translator & glue layer for macrun Phase 2/3.

Entry points:
- `translate_air_to_spirv(module_or_path, stage='auto', entry_point=None) -> bytes`
- `translate_air_module(module_or_path, stage='auto', entry_point=None) -> TranslatedShader`

Descriptor convention (consumed by `wsl/metal_pipeline_impl.py` & `wsl/metal_command_impl.py`):
- Vertex & Compute stages use `DescriptorSet = 0`:
  - `[[buffer(N)]]`  -> `set = 0, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 0, binding = 32 + T`  (`COMBINED_IMAGE_SAMPLER` or `STORAGE_IMAGE`)
- Fragment & Visible/Stitchable stages use `DescriptorSet = 1`:
  - `[[buffer(N)]]`  -> `set = 1, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 1, binding = 32 + T`  (`COMBINED_IMAGE_SAMPLER` or `STORAGE_IMAGE`)
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import struct
from typing import Any, Sequence

from .parser import (
    AIRBasicBlock,
    AIREntryPoint,
    AIRFunction,
    AIRInputBinding,
    AIRInstruction,
    AIRModule,
    AIROutputBinding,
    AIRParam,
    CompressedAIRBitcodeError,
    _decode_llvm_escaped_name,
    parse_air_module,
    split_top_level,
)
from .spirv_emitter import (
    BUILTIN_CLIP_DISTANCE,
    BUILTIN_FRAG_COORD,
    BUILTIN_FRAG_DEPTH,
    BUILTIN_FRONT_FACING,
    BUILTIN_GLOBAL_INVOCATION_ID,
    BUILTIN_INSTANCE_INDEX,
    BUILTIN_LAYER,
    BUILTIN_LOCAL_INVOCATION_ID,
    BUILTIN_LOCAL_INVOCATION_INDEX,
    BUILTIN_NUM_SUBGROUPS,
    BUILTIN_NUM_WORKGROUPS,
    BUILTIN_POINT_COORD,
    BUILTIN_POINT_SIZE,
    BUILTIN_POSITION,
    BUILTIN_PRIMITIVE_ID,
    BUILTIN_SAMPLE_ID,
    BUILTIN_SAMPLE_MASK,
    BUILTIN_SUBGROUP_ID,
    BUILTIN_SUBGROUP_LOCAL_INVOCATION_ID,
    BUILTIN_SUBGROUP_SIZE,
    BUILTIN_VERTEX_INDEX,
    BUILTIN_VIEWPORT_INDEX,
    BUILTIN_WORKGROUP_ID,
    CAP_CLIP_DISTANCE,
    CAP_DERIVATIVE_CONTROL,
    CAP_GROUP_NON_UNIFORM,
    CAP_IMAGE_QUERY,
    CAP_SAMPLE_RATE_SHADING,
    CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT,
    DIM_1D,
    DIM_2D,
    DIM_3D,
    DIM_BUFFER,
    DIM_CUBE,
    EXEC_MODE_DEPTH_REPLACING,
    EXEC_MODE_LOCAL_SIZE,
    EXEC_MODE_ORIGIN_UPPER_LEFT,
    EXEC_MODEL_FRAGMENT,
    EXEC_MODEL_GLCOMPUTE,
    EXEC_MODEL_VERTEX,
    GLSL_ACOS,
    GLSL_ACOSH,
    GLSL_ASIN,
    GLSL_ASINH,
    GLSL_ATAN,
    GLSL_ATAN2,
    GLSL_ATANH,
    GLSL_CEIL,
    GLSL_COS,
    GLSL_COSH,
    GLSL_CROSS,
    GLSL_DEGREES,
    GLSL_DETERMINANT,
    GLSL_DISTANCE,
    GLSL_EXP,
    GLSL_EXP2,
    GLSL_FABS,
    GLSL_FACE_FORWARD,
    GLSL_FCLAMP,
    GLSL_FIND_ILSB,
    GLSL_FIND_UMSB,
    GLSL_FLOOR,
    GLSL_FMA,
    GLSL_FMAX,
    GLSL_FMIN,
    GLSL_FMIX,
    GLSL_FRACT,
    GLSL_FREXP_STRUCT,
    GLSL_FSIGN,
    GLSL_INVERSE_SQRT,
    GLSL_LDEXP,
    GLSL_LENGTH,
    GLSL_LOG,
    GLSL_LOG2,
    GLSL_MODF_STRUCT,
    GLSL_NCLAMP,
    GLSL_NMAX,
    GLSL_NMIN,
    GLSL_NORMALIZE,
    GLSL_PACK_HALF_2X16,
    GLSL_PACK_SNORM_2X16,
    GLSL_PACK_SNORM_4X8,
    GLSL_PACK_UNORM_2X16,
    GLSL_PACK_UNORM_4X8,
    GLSL_POW,
    GLSL_RADIANS,
    GLSL_REFLECT,
    GLSL_REFRACT,
    GLSL_ROUND,
    GLSL_ROUND_EVEN,
    GLSL_SABS,
    GLSL_SCLAMP,
    GLSL_SIN,
    GLSL_SINH,
    GLSL_SMAX,
    GLSL_SMIN,
    GLSL_SMOOTHSTEP,
    GLSL_SQRT,
    GLSL_SSIGN,
    GLSL_STEP,
    GLSL_TAN,
    GLSL_TANH,
    GLSL_TRUNC,
    GLSL_UCLAMP,
    GLSL_UMAX,
    GLSL_UMIN,
    GLSL_UNPACK_HALF_2X16,
    GLSL_UNPACK_SNORM_2X16,
    GLSL_UNPACK_SNORM_4X8,
    GLSL_UNPACK_UNORM_2X16,
    GLSL_UNPACK_UNORM_4X8,
    IMG_OPERAND_BIAS,
    IMG_OPERAND_GRAD,
    IMG_OPERAND_LOD,
    LOOP_CONTROL_NONE,
    MEM_SEMANTICS_ACQUIRE_RELEASE,
    MEM_SEMANTICS_IMAGE_MEMORY,
    MEM_SEMANTICS_NONE,
    MEM_SEMANTICS_UNIFORM_MEMORY,
    MEM_SEMANTICS_WORKGROUP_MEMORY,
    OP_ACCESS_CHAIN,
    OP_ALL,
    OP_ANY,
    OP_ATOMIC_AND,
    OP_ATOMIC_COMPARE_EXCHANGE,
    OP_ATOMIC_EXCHANGE,
    OP_ATOMIC_I_ADD,
    OP_ATOMIC_I_SUB,
    OP_ATOMIC_LOAD,
    OP_ATOMIC_OR,
    OP_ATOMIC_S_MAX,
    OP_ATOMIC_S_MIN,
    OP_ATOMIC_STORE,
    OP_ATOMIC_U_MAX,
    OP_ATOMIC_U_MIN,
    OP_ATOMIC_XOR,
    OP_BITCAST,
    OP_BIT_COUNT,
    OP_BIT_FIELD_INSERT,
    OP_BIT_FIELD_S_EXTRACT,
    OP_BIT_FIELD_U_EXTRACT,
    OP_BIT_REVERSE,
    OP_BITWISE_AND,
    OP_BITWISE_OR,
    OP_BITWISE_XOR,
    OP_BRANCH,
    OP_BRANCH_CONDITIONAL,
    OP_COMPOSITE_CONSTRUCT,
    OP_COMPOSITE_EXTRACT,
    OP_COMPOSITE_INSERT,
    OP_CONTROL_BARRIER,
    OP_CONVERT_F_TO_S,
    OP_CONVERT_F_TO_U,
    OP_CONVERT_S_TO_F,
    OP_CONVERT_U_TO_F,
    OP_COPY_MEMORY,
    OP_DOT,
    OP_DPDX,
    OP_DPDX_COARSE,
    OP_DPDX_FINE,
    OP_DPDY,
    OP_DPDY_COARSE,
    OP_DPDY_FINE,
    OP_F_ADD,
    OP_F_DIV,
    OP_F_MOD,
    OP_F_MUL,
    OP_F_NEGATE,
    OP_F_ORD_EQUAL,
    OP_F_ORD_GREATER_THAN,
    OP_F_ORD_GREATER_THAN_EQUAL,
    OP_F_ORD_LESS_THAN,
    OP_F_ORD_LESS_THAN_EQUAL,
    OP_F_ORD_NOT_EQUAL,
    OP_F_REM,
    OP_F_SUB,
    OP_F_UNORD_EQUAL,
    OP_F_UNORD_GREATER_THAN,
    OP_F_UNORD_GREATER_THAN_EQUAL,
    OP_F_UNORD_LESS_THAN,
    OP_F_UNORD_LESS_THAN_EQUAL,
    OP_F_UNORD_NOT_EQUAL,
    OP_FWIDTH,
    OP_FWIDTH_COARSE,
    OP_FWIDTH_FINE,
    OP_IMAGE,
    OP_IMAGE_DREF_GATHER,
    OP_IMAGE_FETCH,
    OP_IMAGE_GATHER,
    OP_IMAGE_QUERY_LEVELS,
    OP_IMAGE_QUERY_SAMPLES,
    OP_IMAGE_QUERY_SIZE,
    OP_IMAGE_QUERY_SIZE_LOD,
    OP_IMAGE_READ,
    OP_IMAGE_SAMPLE_DREF_EXPLICIT_LOD,
    OP_IMAGE_SAMPLE_DREF_IMPLICIT_LOD,
    OP_IMAGE_SAMPLE_EXPLICIT_LOD,
    OP_IMAGE_SAMPLE_IMPLICIT_LOD,
    OP_IMAGE_WRITE,
    OP_IS_INF,
    OP_IS_NAN,
    OP_I_ADD,
    OP_I_EQUAL,
    OP_I_MUL,
    OP_I_NOT_EQUAL,
    OP_I_SUB,
    OP_KILL,
    OP_LOAD,
    OP_LOGICAL_AND,
    OP_LOGICAL_EQUAL,
    OP_LOGICAL_NOT,
    OP_LOGICAL_NOT_EQUAL,
    OP_LOGICAL_OR,
    OP_LOOP_MERGE,
    OP_MEMORY_BARRIER,
    OP_NOT,
    OP_RETURN,
    OP_SELECT,
    OP_SELECTION_MERGE,
    OP_SHIFT_LEFT_LOGICAL,
    OP_SHIFT_RIGHT_ARITHMETIC,
    OP_SHIFT_RIGHT_LOGICAL,
    OP_S_DIV,
    OP_S_GREATER_THAN,
    OP_S_GREATER_THAN_EQUAL,
    OP_S_LESS_THAN,
    OP_S_LESS_THAN_EQUAL,
    OP_S_NEGATE,
    OP_S_REM,
    OP_STORE,
    OP_SWITCH,
    OP_U_DIV,
    OP_U_GREATER_THAN,
    OP_U_GREATER_THAN_EQUAL,
    OP_U_LESS_THAN,
    OP_U_LESS_THAN_EQUAL,
    OP_U_MOD,
    OP_VECTOR_EXTRACT_DYNAMIC,
    OP_VECTOR_INSERT_DYNAMIC,
    OP_VECTOR_SHUFFLE,
    SC_FUNCTION,
    SC_INPUT,
    SC_OUTPUT,
    SC_PRIVATE,
    SC_STORAGE_BUFFER,
    SC_UNIFORM_CONSTANT,
    SC_WORKGROUP,
    SCOPE_DEVICE,
    SCOPE_SUBGROUP,
    SCOPE_WORKGROUP,
    SELECTION_CONTROL_NONE,
    SPIRVBasicBlockBuilder,
    SPIRVFunctionBuilder,
    SPIRVModule,
)

TEXTURE_BINDING_BASE = 32


class UnsupportedAIRFeatureError(ValueError):
    """Raised when an AIR shader uses an instruction or feature outside translator scope."""


@dataclass(frozen=True)
class DescriptorBindingSpec:
    stage: str              # 'vertex' | 'fragment' | 'compute'
    kind: str               # 'buffer' | 'texture'
    metal_index: int        # [[buffer(N)]] or [[texture(T)]]
    descriptor_set: int     # 0 for VS/CS, 1 for FS
    binding: int            # N for buffer, 32 + T for texture
    access: str             # 'read' | 'write' | 'read_write' | 'sample'
    name: str


@dataclass(frozen=True)
class StageIOSpec:
    location: int
    type_str: str
    name: str


@dataclass(frozen=True)
class TranslatedShader:
    spirv_bytes: bytes
    stage: str
    entry_name: str
    original_name: str
    descriptor_bindings: tuple[DescriptorBindingSpec, ...]
    stage_inputs: tuple[StageIOSpec, ...]
    stage_outputs: tuple[StageIOSpec, ...]
    workgroup_size: tuple[int, int, int]


# ---------------------------------------------------------------------------
# Internal Type, Pointer, & Texture Metadata
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _TypeDesc:
    kind: str               # 'void' | 'bool' | 'int' | 'float' | 'vec' | 'array' | 'struct' | 'ptr'
    spv_id: int
    elem: _TypeDesc | None = None
    count: int = 0
    members: tuple[_TypeDesc, ...] = ()
    member_offsets: tuple[int, ...] = ()
    byte_size: int = 4
    alignment: int = 4
    air_bit_width: int = 32


@dataclass(frozen=True)
class _PtrChain:
    storage_class: int
    base_var_id: int
    cur_desc: _TypeDesc
    indices: tuple[int, ...]
    is_raw_u32_buffer: bool = False
    word_offset_id: int | None = None
    word_offset_var: int | None = None
    index_vars: tuple[int | None, ...] = ()


@dataclass(frozen=True)
class _TexInfo:
    var_id: int
    sampled_img_ty: int     # 0 when storage image (`sampled == 2`)
    raw_img_ty: int
    dim: int                # DIM_1D | DIM_2D | DIM_3D | DIM_CUBE | DIM_BUFFER
    arrayed: int            # 0 | 1
    ms: int                 # 0 | 1
    depth: int              # 0 | 1
    sampled: int            # 1 (sampled) | 2 (storage read/write)


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    return (val + align - 1) & ~(align - 1)


def _parse_float_literal(tok: str) -> float:
    s = tok.strip()
    # IEEE-754 binary16 hex literal emitted by LLVM 18/20 (`0xH3C00` == 1.0)
    if s.startswith(('0xH', '0XH')) and len(s) >= 4:
        bits16 = int(s[3:], 16) & 0xFFFF
        val = float(struct.unpack('<e', struct.pack('<H', bits16))[0])
        if math.isnan(val):
            return 0.0
        return val
    # IEEE-754 binary64 hex literal (`0x3FE0000000000000`)
    if s.startswith(('0x', '0X')) and not s.startswith(('0xK', '0xL', '0xM')):
        hex_digits = s[2:]
        if len(hex_digits) <= 8:
            bits32 = int(hex_digits, 16) & 0xFFFFFFFF
            return float(struct.unpack('>f', struct.pack('>I', bits32))[0])
        bits64 = int(hex_digits[:16].ljust(16, '0'), 16)
        return float(struct.unpack('>d', struct.pack('>Q', bits64))[0])
    if s in ('nan', 'NaN', '+nan', '-nan'):
        return float('nan')
    if s in ('inf', '+inf', 'infinity'):
        return float('inf')
    if s in ('-inf', '-infinity'):
        return float('-inf')
    return float(s)


def _metal_type_name_to_llvm(type_name: str) -> str:
    clean = type_name.strip()
    m_mat = re.fullmatch(r'(?:metal::)?(?:float|half)(\d)x(\d)', clean)
    if m_mat:
        cols, rows = int(m_mat.group(1)), int(m_mat.group(2))
        return f'[{cols} x <{rows} x float>]'
    table = {
        'float': 'float',
        'half': 'half',
        'bfloat': 'half',
        'float2': '<2 x float>',
        'float3': '<3 x float>',
        'float4': '<4 x float>',
        'packed_float2': '<2 x float>',
        'packed_float3': '[3 x float]',
        'packed_float4': '<4 x float>',
        'half2': '<2 x half>',
        'half3': '<3 x half>',
        'half4': '<4 x half>',
        'packed_half2': '<2 x half>',
        'packed_half3': '[3 x half]',
        'packed_half4': '<4 x half>',
        'int': 'i32',
        'uint': 'i32',
        'short': 'i16',
        'ushort': 'i16',
        'char': 'i8',
        'uchar': 'i8',
        'long': 'i64',
        'ulong': 'i64',
        'size_t': 'i64',
        'int2': '<2 x i32>',
        'int3': '<3 x i32>',
        'int4': '<4 x i32>',
        'uint2': '<2 x i32>',
        'uint3': '<3 x i32>',
        'uint4': '<4 x i32>',
        'short2': '<2 x i16>',
        'short3': '<3 x i16>',
        'short4': '<4 x i16>',
        'ushort2': '<2 x i16>',
        'ushort3': '<3 x i16>',
        'ushort4': '<4 x i16>',
        'char2': '<2 x i8>',
        'char4': '<4 x i8>',
        'uchar2': '<2 x i8>',
        'uchar4': '<4 x i8>',
        'bool': 'i8',
        'bool2': '<2 x i8>',
        'bool3': '<3 x i8>',
        'bool4': '<4 x i8>',
    }
    return table.get(clean, 'float')


# ---------------------------------------------------------------------------
# Internal Function Inliner (pre-lowering IR pass)
# ---------------------------------------------------------------------------

_SSA_TOKEN_RE = re.compile(r'%(?:"[^"]+"|[A-Za-z0-9_.$:-]+)')


def _remap_ssa_tokens(text: str, ssa_map: dict[str, str], label_map: dict[str, str]) -> str:
    # First replace `label %lbl` or `label %"lbl"` tokens
    def _lbl_repl(m: re.Match[str]) -> str:
        raw_lbl = _decode_llvm_escaped_name((m.group(1) or m.group(2)).strip('"'))
        return f'label %{label_map.get(raw_lbl, raw_lbl)}'

    out = re.sub(r'label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', _lbl_repl, text)

    # Also remap phi `[ val, %pred ]` predecessor labels
    def _phi_lbl_repl(m: re.Match[str]) -> str:
        raw_lbl = _decode_llvm_escaped_name((m.group(2) or m.group(3)).strip('"'))
        return f'{m.group(1)}%{label_map.get(raw_lbl, raw_lbl)} ]'

    out = re.sub(r'(,\s*)%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))\s*\]', _phi_lbl_repl, out)

    def _ssa_repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        norm = '%' + _decode_llvm_escaped_name(tok[1:].replace('"', ''))
        return ssa_map.get(norm, norm)

    return _SSA_TOKEN_RE.sub(_ssa_repl, out)


def _inline_module_helpers(entry_fn: AIRFunction, all_functions: dict[str, AIRFunction], static_inits: Sequence[str]) -> AIRFunction:
    """Clone `entry_fn`, prepend any `air.static_init` bodies, and inline internal helper calls."""
    blocks = [
        AIRBasicBlock(label=b.label, instructions=list(b.instructions))
        for b in entry_fn.blocks
    ]
    if not blocks:
        return entry_fn

    uid_counter = 0

    # Prepend static initializers (e.g. `@_GLOBAL__sub_I_*` function-constant predicates)
    prefix_insts: list[AIRInstruction] = []
    for s_name in static_inits:
        s_fn = all_functions.get(s_name)
        if not s_fn or s_fn.is_declaration or len(s_fn.blocks) != 1:
            continue
        uid_counter += 1
        pfx = f'%sinit{uid_counter}_'
        s_map: dict[str, str] = {}
        for inst in s_fn.blocks[0].instructions:
            if inst.result:
                s_map[inst.result] = pfx + inst.result.lstrip('%')
        for inst in s_fn.blocks[0].instructions:
            if inst.opcode == 'ret':
                continue
            new_res = s_map.get(inst.result) if inst.result else None
            new_txt = _remap_ssa_tokens(inst.text, s_map, {})
            prefix_insts.append(AIRInstruction(opcode=inst.opcode, result=new_res, raw=new_txt, text=new_txt))
    if prefix_insts:
        blocks[0].instructions = prefix_insts + blocks[0].instructions

    # Iteratively inline calls to non-declaration module functions (up to depth 6)
    for _depth in range(6):
        changed = False
        new_blocks: list[AIRBasicBlock] = []
        entry_allocas: list[AIRInstruction] = []

        for blk in blocks:
            cur_blk = AIRBasicBlock(label=blk.label, instructions=[])
            for inst in blk.instructions:
                if inst.opcode != 'call':
                    cur_blk.instructions.append(inst)
                    continue
                m_call = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\((.*)\)', inst.text)
                if not m_call:
                    cur_blk.instructions.append(inst)
                    continue
                callee_name = _decode_llvm_escaped_name(m_call.group(1) or m_call.group(2))
                callee_fn = all_functions.get(callee_name)
                if callee_fn is None or callee_fn.is_declaration or callee_fn.name == entry_fn.name or not callee_fn.blocks:
                    cur_blk.instructions.append(inst)
                    continue

                changed = True
                uid_counter += 1
                uid = uid_counter
                args_raw = split_top_level(m_call.group(3), ',') if m_call.group(3).strip() else []

                ssa_map: dict[str, str] = {}
                for p_idx, param in enumerate(callee_fn.params):
                    if p_idx < len(args_raw):
                        # Extract value token from typed call arg
                        arg_tok = args_raw[p_idx].strip()
                        _, val_str = _split_raw_type_and_value(arg_tok)
                        ssa_map[param.name] = val_str
                    else:
                        ssa_map[param.name] = 'undef'

                for cb in callee_fn.blocks:
                    for ci in cb.instructions:
                        if ci.result:
                            ssa_map[ci.result] = f'%inl{uid}_{ci.result.lstrip("%")}'

                label_map = {cb.label: f'inl{uid}_bb_{cb.label}' for cb in callee_fn.blocks}

                # Fast path: single-block helper function
                if len(callee_fn.blocks) == 1:
                    for ci in callee_fn.blocks[0].instructions:
                        if ci.opcode == 'ret':
                            if inst.result is not None:
                                ret_rest = ci.text[3:].strip()
                                ret_ty_s, ret_val_s = _split_raw_type_and_value(ret_rest)
                                mapped_ret = _remap_ssa_tokens(ret_val_s, ssa_map, label_map)
                                synth_txt = f'freeze {ret_ty_s} {mapped_ret}'
                                cur_blk.instructions.append(
                                    AIRInstruction(opcode='freeze', result=inst.result, raw=synth_txt, text=synth_txt)
                                )
                            continue
                        new_res = ssa_map.get(ci.result) if ci.result else None
                        new_txt = _remap_ssa_tokens(ci.text, ssa_map, label_map)
                        if ci.opcode == 'alloca':
                            entry_allocas.append(AIRInstruction(opcode='alloca', result=new_res, raw=new_txt, text=new_txt))
                        else:
                            cur_blk.instructions.append(AIRInstruction(opcode=ci.opcode, result=new_res, raw=new_txt, text=new_txt))
                    continue

                # General path: multi-block helper function
                cont_label = f'inl{uid}_cont'
                ret_slot: str | None = None
                ret_ty_clean = callee_fn.return_type.strip()
                if inst.result is not None and ret_ty_clean != 'void':
                    ret_slot = f'%inl{uid}_retslot'
                    alloca_txt = f'alloca {ret_ty_clean}, align 4'
                    entry_allocas.append(AIRInstruction(opcode='alloca', result=ret_slot, raw=alloca_txt, text=alloca_txt))

                first_callee_lbl = label_map[callee_fn.blocks[0].label]
                br_in = f'br label %{first_callee_lbl}'
                cur_blk.instructions.append(AIRInstruction(opcode='br', result=None, raw=br_in, text=br_in))
                new_blocks.append(cur_blk)

                for cb in callee_fn.blocks:
                    inlined_cb = AIRBasicBlock(label=label_map[cb.label], instructions=[])
                    for ci in cb.instructions:
                        if ci.opcode == 'ret':
                            ret_rest = ci.text[3:].strip()
                            if ret_slot is not None and ret_rest and ret_rest != 'void':
                                r_ty, r_val = _split_raw_type_and_value(ret_rest)
                                mapped_r = _remap_ssa_tokens(r_val, ssa_map, label_map)
                                st_txt = f'store {r_ty} {mapped_r}, ptr {ret_slot}'
                                inlined_cb.instructions.append(AIRInstruction(opcode='store', result=None, raw=st_txt, text=st_txt))
                            br_out = f'br label %{cont_label}'
                            inlined_cb.instructions.append(AIRInstruction(opcode='br', result=None, raw=br_out, text=br_out))
                            continue
                        new_res = ssa_map.get(ci.result) if ci.result else None
                        new_txt = _remap_ssa_tokens(ci.text, ssa_map, label_map)
                        if ci.opcode == 'alloca':
                            entry_allocas.append(AIRInstruction(opcode='alloca', result=new_res, raw=new_txt, text=new_txt))
                        else:
                            inlined_cb.instructions.append(AIRInstruction(opcode=ci.opcode, result=new_res, raw=new_txt, text=new_txt))
                    new_blocks.append(inlined_cb)

                cur_blk = AIRBasicBlock(label=cont_label, instructions=[])
                if ret_slot is not None and inst.result is not None:
                    ld_txt = f'load {ret_ty_clean}, ptr {ret_slot}'
                    cur_blk.instructions.append(AIRInstruction(opcode='load', result=inst.result, raw=ld_txt, text=ld_txt))

            new_blocks.append(cur_blk)

        if entry_allocas and new_blocks:
            new_blocks[0].instructions = entry_allocas + new_blocks[0].instructions
        blocks = new_blocks
        if not changed:
            break

    return AIRFunction(
        name=entry_fn.name,
        return_type=entry_fn.return_type,
        params=entry_fn.params,
        blocks=blocks,
        is_declaration=False,
        is_internal=entry_fn.is_internal,
    )


def _split_raw_type_and_value(typed_operand: str) -> tuple[str, str]:
    """Split an LLVM `<Type> [attrs] <Value>` operand string without lowering types yet."""
    s = typed_operand.strip()
    while True:
        s2 = re.sub(
            r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|signext|zeroext|inreg|noalias)\s+',
            '',
            s,
        ).strip()
        if s2 == s:
            break
        s = s2
    m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\b(.*)$', s)
    if m_ptr:
        rest = m_ptr.group(2).strip()
        if not rest:
            return m_ptr.group(1), 'null'
        # Handle inline constant expressions like `addrspacecast (...)` or `getelementptr (...)`
        if '(' in rest and rest.endswith(')'):
            # Strip leading parameter attributes (`nocapture`, `noundef`, `readonly`, `align N`, `dereferenceable(N)`)
            while True:
                r2 = re.sub(
                    r'^(?:nocapture|noundef|readonly|readnone|writeonly|nonnull|noalias|immarg|align\s+\d+|dereferenceable\(\d+\)|"[^"]+")\s+',
                    '',
                    rest,
                )
                if r2 == rest:
                    break
                rest = r2
            return m_ptr.group(1), rest
        tok = rest.split()[-1]
        if tok.startswith('@"') and tok.endswith('"'):
            tok = '@' + _decode_llvm_escaped_name(tok[2:-1])
        elif tok.startswith('%"') and tok.endswith('"'):
            tok = '%' + _decode_llvm_escaped_name(tok[2:-1])
        return m_ptr.group(1), tok

    if s.startswith('%'):
        m_sty = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s+(.+)$', s)
        if m_sty:
            t_clean = '%' + _decode_llvm_escaped_name(m_sty.group(1)[1:].replace('"', ''))
            v_rest = m_sty.group(2).strip()
            v_rest = re.sub(r'^(?:noundef|signext|zeroext|inreg|returned)\s+', '', v_rest).strip()
            return t_clean, v_rest

    if s.startswith(('<', '{', '[')):
        close_map = {'<': '>', '{': '}', '[': ']'}
        open_ch = s[0]
        close_ch = close_map[open_ch]
        depth = 0
        for idx, ch in enumerate(s):
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    t_str = s[:idx + 1]
                    v_str = s[idx + 1:].strip()
                    v_str = re.sub(r'^(?:noundef|signext|zeroext|inreg|returned)\s+', '', v_str).strip()
                    return t_str, v_str

    parts = s.split(None, 1)
    if len(parts) == 1:
        return parts[0], 'undef'
    v_str = re.sub(r'^(?:noundef|signext|zeroext|inreg|returned|immarg)\s+', '', parts[1].strip()).strip()
    return parts[0], v_str


# ---------------------------------------------------------------------------
# Core Translator
# ---------------------------------------------------------------------------

class _AIRFunctionTranslator:
    def __init__(self, air_mod: AIRModule, ep: AIREntryPoint, fn: AIRFunction):
        self.air_mod = air_mod
        self.ep = ep
        self.fn = _inline_module_helpers(fn, air_mod.functions, air_mod.static_init_functions)
        self.spv = SPIRVModule()

        self.stage = 'fragment' if ep.stage == 'visible' else ep.stage
        self.desc_set = 1 if self.stage == 'fragment' else 0
        self.type_cache: dict[str, _TypeDesc] = {}

        # SSA symbol tables (current block direct SSA + function-wide promoted slots)
        self.ssa_values: dict[str, int] = {}
        self.ssa_types: dict[str, _TypeDesc] = {}
        self.cross_block_vars: dict[str, tuple[int, _TypeDesc]] = {}
        self.phi_vars: dict[tuple[str, str], tuple[int, _TypeDesc]] = {}
        self.use_state_machine_cfg: bool = False

        # Pointer provenance (`%ptr` or `@global` -> `_PtrChain`)
        self.ptr_chains: dict[str, _PtrChain] = {}
        # Texture handles (`%tex` -> `_TexInfo`)
        self.texture_vars: dict[str, _TexInfo] = {}
        self._next_fallback_tex_idx = 16
        self._next_synth_buf_idx = 24
        self._builtin_var_cache: dict[int, tuple[int, _TypeDesc]] = {}

        self.interface_ids: list[int] = []
        self.output_targets: list[tuple[str, int, _TypeDesc]] = []
        self.descriptor_specs: list[DescriptorBindingSpec] = []
        self.stage_in_specs: list[StageIOSpec] = []
        self.stage_out_specs: list[StageIOSpec] = []

    # -- LLVM Type Lowering -------------------------------------------------

    def lower_type(self, llvm_ty: str) -> _TypeDesc:
        t = llvm_ty.strip()
        while True:
            t2 = re.sub(
                r'\b(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|returned|signext|zeroext|inreg|noalias|nocapture|readonly|writeonly|nonnull|align\s+\d+|dereferenceable\(\d+\))\b',
                '',
                t,
            ).strip()
            if t2 == t:
                break
            t = t2
        if t in self.type_cache:
            return self.type_cache[t]

        if t == 'void':
            desc = _TypeDesc('void', self.spv.type_void(), byte_size=0, alignment=1, air_bit_width=0)
        elif t == 'i1':
            desc = _TypeDesc('bool', self.spv.type_bool(), byte_size=1, alignment=1, air_bit_width=1)
        elif re.fullmatch(r'i(\d+)', t):
            bw = int(t[1:])
            if bw > 32 and bw == 128:
                # Lower i128 to <4 x u32>
                u32 = self.lower_type('i32')
                desc = _TypeDesc('vec', self.spv.type_vector(u32.spv_id, 4), elem=u32, count=4, byte_size=16, alignment=16, air_bit_width=128)
            else:
                desc = _TypeDesc('int', self.spv.type_int(32, 0), byte_size=max(1, bw // 8), alignment=min(4, max(1, bw // 8)), air_bit_width=bw)
        elif t in ('half', 'bfloat'):
            desc = _TypeDesc('float', self.spv.type_float(32), byte_size=2, alignment=2, air_bit_width=16)
        elif t == 'float':
            desc = _TypeDesc('float', self.spv.type_float(32), byte_size=4, alignment=4, air_bit_width=32)
        elif t == 'double':
            desc = _TypeDesc('float', self.spv.type_float(32), byte_size=8, alignment=8, air_bit_width=64)
        elif t.startswith('<') and 'x' in t and t.endswith('>') and not t.startswith('<{'):
            m_vec = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', t)
            if not m_vec:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM vector type: {t!r}')
            cnt = int(m_vec.group(1))
            elem = self.lower_type(m_vec.group(2))
            if cnt == 1:
                desc = elem
            elif cnt in (2, 3, 4):
                spv_elem_sz = 4
                vec_align = spv_elem_sz * (4 if cnt == 3 else cnt)
                desc = _TypeDesc(
                    'vec',
                    self.spv.type_vector(elem.spv_id, cnt),
                    elem=elem,
                    count=cnt,
                    byte_size=spv_elem_sz * cnt,
                    alignment=max(4, vec_align),
                    air_bit_width=elem.air_bit_width * cnt,
                )
            else:
                # Wide vectors (`<8 x half>`, `<16 x float>`) lower to fixed-size arrays in SPIR-V
                stride = 4
                arr_id = self.spv.type_array(elem.spv_id, cnt, array_stride=stride)
                desc = _TypeDesc(
                    'array',
                    arr_id,
                    elem=elem,
                    count=cnt,
                    byte_size=stride * cnt,
                    alignment=4,
                    air_bit_width=elem.air_bit_width * cnt,
                )
        elif t.startswith('[') and t.endswith(']'):
            m_arr = re.fullmatch(r'\[\s*(\d+)\s*x\s*(.+)\s*\]', t)
            if not m_arr:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM array type: {t!r}')
            cnt = max(1, int(m_arr.group(1)))
            elem = self.lower_type(m_arr.group(2))
            elem_spv_sz = max(4, elem.byte_size)
            stride = _align_up(elem_spv_sz, max(4, elem.alignment))
            arr_id = self.spv.type_array(elem.spv_id, cnt, array_stride=stride)
            desc = _TypeDesc(
                'array',
                arr_id,
                elem=elem,
                count=cnt,
                byte_size=stride * cnt,
                alignment=max(4, elem.alignment),
                air_bit_width=elem.air_bit_width * cnt,
            )
        elif t.startswith(('<{', '{')):
            packed = t.startswith('<{')
            inner = t[2:-2].strip() if packed else t[1:-1].strip()
            parts = split_top_level(inner, ',') if inner else []
            if not parts:
                parts = ['i32']
            members = tuple(self.lower_type(p) for p in parts)
            offsets: list[int] = []
            cursor = 0
            max_align = 4
            for m in members:
                m_sz = max(4, m.byte_size)
                al = 4 if packed else max(4, m.alignment)
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += m_sz
                max_align = max(max_align, al)
            total_sz = _align_up(max(4, cursor), max_align)
            st_id = self.spv.type_struct([m.spv_id for m in members], member_offsets=offsets)
            desc = _TypeDesc(
                'struct',
                st_id,
                members=members,
                member_offsets=tuple(offsets),
                byte_size=total_sz,
                alignment=max_align,
                air_bit_width=sum(m.air_bit_width for m in members),
            )
        elif t.startswith('%'):
            clean_name = '%' + _decode_llvm_escaped_name(t[1:].replace('"', ''))
            if clean_name not in self.air_mod.structs:
                # Fallback for opaque / unreferenced Metal C++ wrapper types (e.g. `%"struct.metal::atomic_int"`)
                base_stem = re.sub(r'\.\d+$', '', clean_name)
                if base_stem in self.air_mod.structs:
                    clean_name = base_stem
                elif 'matrix' in clean_name:
                    v4 = self.lower_type('<4 x float>')
                    arr = self.lower_type('[4 x <4 x float>]')
                    st_id = self.spv.type_struct([arr.spv_id], name=clean_name.lstrip('%'), member_offsets=[0])
                    desc = _TypeDesc('struct', st_id, members=(arr,), member_offsets=(0,), byte_size=64, alignment=16, air_bit_width=512)
                    self.type_cache[t] = desc
                    return desc
                elif '_atomic' in clean_name or 'texture' in clean_name or 'sampler' in clean_name:
                    u32 = self.lower_type('i32')
                    st_id = self.spv.type_struct([u32.spv_id], name=clean_name.lstrip('%'), member_offsets=[0])
                    desc = _TypeDesc('struct', st_id, members=(u32,), member_offsets=(0,), byte_size=4, alignment=4, air_bit_width=32)
                    self.type_cache[t] = desc
                    return desc
                else:
                    raise UnsupportedAIRFeatureError(f'Unknown named AIR struct type: {t!r}')
            member_strs, packed = self.air_mod.structs[clean_name]
            if not member_strs:
                member_strs = ['i32']
            members = tuple(self.lower_type(p) for p in member_strs)
            offsets = []
            cursor = 0
            max_align = 4
            for m in members:
                m_sz = max(4, m.byte_size)
                al = 4 if packed else max(4, m.alignment)
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += m_sz
                max_align = max(max_align, al)
            total_sz = _align_up(max(4, cursor), max_align)
            st_id = self.spv.type_struct(
                [m.spv_id for m in members],
                name=clean_name.lstrip('%'),
                member_offsets=offsets,
            )
            desc = _TypeDesc(
                'struct',
                st_id,
                members=members,
                member_offsets=tuple(offsets),
                byte_size=total_sz,
                alignment=max_align,
                air_bit_width=sum(m.air_bit_width for m in members),
            )
        elif t.startswith('ptr') or t.endswith('*'):
            desc = _TypeDesc('ptr', self.spv.type_int(32, 0), byte_size=4, alignment=4, air_bit_width=64)
        else:
            raise UnsupportedAIRFeatureError(f'Unsupported AIR LLVM type: {t!r}')

        self.type_cache[t] = desc
        return desc

    # -- Buffer & Texture Inference -----------------------------------------

    def _analyze_buffer_access_mode(self, param_ssa: str, binding: AIRInputBinding) -> tuple[_TypeDesc, bool]:
        """Return `(elem_desc, use_raw_u32_words)`.

        Uses typed `{ RuntimeArray<ElemTy> }` when all GEPs/loads on `param_ssa` share a single
        consistent non-`i8` type; falls back to `{ RuntimeArray<u32> }` word addressing whenever
        LLVM 20 emits opaque-pointer `getelementptr i8` byte offsets or mixed pointer casts.
        """
        pat_gep = re.compile(
            r'^getelementptr\s+(?:inbounds\s+)?(?:nuw\s+|nsw\s+)*(.+?),\s*ptr(?:\s+addrspace\(\d+\))?\s+'
            + re.escape(param_ssa)
            + r'(?![A-Za-z0-9_.$:])'
        )
        gep_types: list[str] = []
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'getelementptr':
                    m = pat_gep.match(inst.text)
                    if m:
                        gep_types.append(m.group(1).strip())

        unique_gep_types = set(gep_types)
        if 'i8' in unique_gep_types or len(unique_gep_types) > 1:
            return self.lower_type('i32'), True

        # Also check if any derived pointer from `param_ssa` is subsequently byte-GEP'd (`getelementptr i8`)
        derived: set[str] = {param_ssa}
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'getelementptr' and inst.result:
                    parts = split_top_level(re.sub(r'^(?:inbounds|nuw|nsw|\s)+', '', inst.text[13:].strip()), ',')
                    if len(parts) >= 2:
                        _, bptr = _split_raw_type_and_value(parts[1])
                        if bptr in derived:
                            if parts[0].strip() == 'i8':
                                return self.lower_type('i32'), True
                            derived.add(inst.result)

        if len(unique_gep_types) == 1:
            gt0 = next(iter(unique_gep_types))
            cand = self.lower_type(gt0)
            if self._type_contains_bool_or_unaligned_ssbo(cand, gt0):
                return self.lower_type('i32'), True
            return cand, False

        # Direct load/store without GEP
        direct_types: set[str] = set()
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'load':
                    body = re.sub(r'^(?:volatile|atomic)\s+', '', inst.text[4:].strip())
                    parts = split_top_level(body, ',')
                    if len(parts) >= 2 and _split_raw_type_and_value(parts[1])[1] == param_ssa:
                        direct_types.add(parts[0].strip())
                elif inst.opcode == 'store':
                    body = re.sub(r'^(?:volatile|atomic)\s+', '', inst.text[5:].strip())
                    parts = split_top_level(body, ',')
                    if len(parts) >= 2 and _split_raw_type_and_value(parts[1])[1] == param_ssa:
                        direct_types.add(_split_raw_type_and_value(parts[0])[0].strip())

        if len(direct_types) > 1:
            return self.lower_type('i32'), True
        if len(direct_types) == 1:
            dt0 = next(iter(direct_types))
            cand = self.lower_type(dt0)
            if self._type_contains_bool_or_unaligned_ssbo(cand, dt0):
                return self.lower_type('i32'), True
            return cand, False

        if binding.struct_fields:
            return self.lower_type('i32'), True

        cand_last = self.lower_type(_metal_type_name_to_llvm(binding.arg_type_name or 'float4'))
        if self._type_contains_bool_or_unaligned_ssbo(cand_last, ''):
            return self.lower_type('i32'), True
        return cand_last, False

    def _type_contains_bool_or_unaligned_ssbo(self, desc: _TypeDesc, raw_ty_name: str) -> bool:
        if desc.kind == 'bool':
            return True
        clean_n = '%' + _decode_llvm_escaped_name(raw_ty_name[1:].replace('"', '')) if raw_ty_name.startswith('%') else raw_ty_name
        if clean_n in self.air_mod.structs and self.air_mod.structs[clean_n][1]:
            # Packed `<{ ... }>` struct may violate Vulkan std430 alignment; address via u32 words!
            return True
        if raw_ty_name.startswith('<{'):
            return True
        if desc.elem is not None and self._type_contains_bool_or_unaligned_ssbo(desc.elem, ''):
            return True
        if desc.kind == 'struct':
            for idx, m in enumerate(desc.members):
                if (desc.member_offsets[idx] % max(4, m.alignment)) != 0:
                    return True
                if self._type_contains_bool_or_unaligned_ssbo(m, ''):
                    return True
        return False

    def _infer_texture_shape(self, param_ssa: str, binding: AIRInputBinding) -> tuple[int, int, int, int, int]:
        """Return `(dim, arrayed, ms, depth, sampled)` for a texture parameter."""
        tname = binding.arg_type_name.lower()
        dim = DIM_2D
        arrayed = 1 if 'array' in tname else 0
        ms = 1 if ('multisample' in tname or '_ms' in tname) else 0
        depth = 0
        sampled = 2 if binding.access in ('write', 'read_write') else 1

        if 'cube' in tname:
            dim = DIM_CUBE
        elif '3d' in tname:
            dim = DIM_3D
        elif 'buffer' in tname:
            dim = DIM_BUFFER
        elif '1d' in tname:
            dim = DIM_1D

        # Cross-check actual `@air.*` texture intrinsic calls referencing `param_ssa`
        aliases = {param_ssa}
        has_texel_fetch_or_write = False
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'extractvalue' and inst.result:
                    parts = split_top_level(inst.text[12:].strip(), ',')
                    if parts and _split_raw_type_and_value(parts[0])[1] in aliases:
                        aliases.add(inst.result)
                elif inst.opcode == 'call':
                    if not any(a in inst.text for a in aliases):
                        continue
                    t = inst.text
                    if 'write_texture_' in t:
                        sampled = 2
                        has_texel_fetch_or_write = True
                    elif 'read_texture_' in t or 'read_depth_' in t:
                        has_texel_fetch_or_write = True
                    if '_cube_array' in t:
                        dim, arrayed = DIM_CUBE, 1
                    elif '_cube' in t:
                        dim = DIM_CUBE
                    elif '_3d' in t:
                        dim = DIM_3D
                    elif '_2d_array' in t or '_depth_2d_array' in t:
                        dim, arrayed = DIM_2D, 1
                    elif '_1d_array' in t:
                        dim, arrayed = DIM_1D, 1
                    elif '_texture_buffer' in t:
                        dim = DIM_BUFFER
                    elif '_1d' in t:
                        dim = DIM_1D
                    if '_ms' in t:
                        ms = 1
                    if ('sample_compare_' in t or 'gather_compare_' in t):
                        depth = 1

        if depth == 1 and sampled == 2:
            depth = 0
        if (sampled == 2 or has_texel_fetch_or_write) and dim == DIM_CUBE:
            # Vulkan forbids OpImageFetch / OpImageRead / OpImageWrite on Dim=Cube; lower to 2D array
            dim = DIM_2D
            arrayed = 1
        return dim, arrayed, ms, depth, sampled

    def _alloc_texture_binding(
        self,
        name_hint: str,
        metal_index: int,
        dim: int = DIM_2D,
        arrayed: int = 0,
        ms: int = 0,
        depth: int = 0,
        sampled: int = 1,
        access: str = 'sample',
    ) -> _TexInfo:
        if sampled == 2 and dim == DIM_CUBE:
            dim = DIM_2D
            arrayed = 1
        f32_id = self.spv.type_float(32)
        img_ty = self.spv.type_image(f32_id, dim, depth=depth, arrayed=arrayed, ms=ms, sampled=sampled, image_format=0)
        vk_binding = TEXTURE_BINDING_BASE + metal_index
        if sampled == 2:
            var_id = self.spv.global_variable(
                SC_UNIFORM_CONSTANT,
                img_ty,
                name=name_hint,
                descriptor_set=self.desc_set,
                binding=vk_binding,
            )
            sampled_img_ty = 0
        else:
            sampled_img_ty = self.spv.type_sampled_image(img_ty)
            var_id = self.spv.global_variable(
                SC_UNIFORM_CONSTANT,
                sampled_img_ty,
                name=name_hint,
                descriptor_set=self.desc_set,
                binding=vk_binding,
            )
        self.descriptor_specs.append(
            DescriptorBindingSpec(
                stage=self.stage,
                kind='texture',
                metal_index=metal_index,
                descriptor_set=self.desc_set,
                binding=vk_binding,
                access=access,
                name=name_hint,
            )
        )
        return _TexInfo(
            var_id=var_id,
            sampled_img_ty=sampled_img_ty,
            raw_img_ty=img_ty,
            dim=dim,
            arrayed=arrayed,
            ms=ms,
            depth=depth,
            sampled=sampled,
        )

    # -- Parameter, Module Global, Descriptor, & Output Setup ---------------

    def _setup_module_globals(self, entry_block: SPIRVBasicBlockBuilder) -> None:
        # Materialize module-level globals (`@__metal_implicit_fc_pred_*`, `@_Z*`, `@tg_mem`, lookup tables)
        for g_name, (aspace, ty_and_val, _raw) in self.air_mod.module_globals.items():
            if g_name.startswith('@__air_sampler_state'):
                continue
            if not self._ssa_is_used(g_name):
                continue
            g_ty_str, g_val_str = _split_raw_type_and_value(ty_and_val)
            g_desc = self.lower_type(g_ty_str)
            if aspace == 3:
                var_id = self.spv.global_variable(SC_WORKGROUP, g_desc.spv_id, name=g_name.lstrip('@'))
                self.ptr_chains[g_name] = _PtrChain(SC_WORKGROUP, var_id, g_desc, ())
            else:
                init_id = self.spv.const_null(g_desc.spv_id)
                var_id = self.spv.global_variable(SC_PRIVATE, g_desc.spv_id, name=g_name.lstrip('@'), initializer_id=init_id)
                self.ptr_chains[g_name] = _PtrChain(SC_PRIVATE, var_id, g_desc, ())
                if g_name in self.air_mod.function_constants:
                    fc_idx, _fc_ty, _fc_req = self.air_mod.function_constants[g_name]
                    if g_desc.kind == 'bool':
                        sc_id = self.spv.spec_const_bool(fc_idx, False, name=g_name.lstrip('@') + '_spec')
                        entry_block.emit_raw(OP_STORE, var_id, sc_id)
                    elif g_desc.kind == 'float':
                        sc_id = self.spv.spec_const_f32(fc_idx, 0.0, name=g_name.lstrip('@') + '_spec')
                        entry_block.emit_raw(OP_STORE, var_id, sc_id)
                    elif g_desc.kind == 'int':
                        sc_id = self.spv.spec_const_u32(fc_idx, 0, name=g_name.lstrip('@') + '_spec')
                        entry_block.emit_raw(OP_STORE, var_id, sc_id)
                elif g_val_str not in ('undef', 'poison', 'zeroinitializer', 'null'):
                    try:
                        val_id = self.resolve_value(g_val_str, g_desc, entry_block)
                        entry_block.emit_raw(OP_STORE, var_id, val_id)
                    except UnsupportedAIRFeatureError:
                        pass

    def _get_or_create_builtin_input(self, builtin_code: int, ty_str: str, name: str, *, flat: bool = False) -> tuple[int, _TypeDesc]:
        if builtin_code in self._builtin_var_cache:
            return self._builtin_var_cache[builtin_code]
        if builtin_code == BUILTIN_SAMPLE_ID:
            self.spv.require_capability(CAP_SAMPLE_RATE_SHADING)
        elif builtin_code in (BUILTIN_SUBGROUP_SIZE, BUILTIN_NUM_SUBGROUPS, BUILTIN_SUBGROUP_ID, BUILTIN_SUBGROUP_LOCAL_INVOCATION_ID):
            self.spv.require_capability(CAP_GROUP_NON_UNIFORM)
        desc = self.lower_type(ty_str)
        is_frag_int = self.stage == 'fragment' and desc.kind in ('int', 'vec') and (desc.elem is None or desc.elem.kind == 'int')
        var_id = self.spv.global_variable(
            SC_INPUT,
            desc.spv_id,
            name=name,
            builtin=builtin_code,
            flat=(flat or is_frag_int),
        )
        self.interface_ids.append(var_id)
        self._builtin_var_cache[builtin_code] = (var_id, desc)
        return var_id, desc

    def _coerce_vec_or_scalar_u32(
        self,
        blk: SPIRVBasicBlockBuilder,
        vec3_val: int,
        target_desc: _TypeDesc,
    ) -> int:
        if target_desc.kind == 'int':
            return self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, target_desc.spv_id, vec3_val, 0)
        if target_desc.kind == 'vec' and target_desc.count == 2:
            return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, target_desc.spv_id, vec3_val, vec3_val, 0, 1)
        if target_desc.kind == 'vec' and target_desc.count == 4:
            z = self.spv.const_u32(0)
            c0 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), vec3_val, 0)
            c1 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), vec3_val, 1)
            c2 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), vec3_val, 2)
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, target_desc.spv_id, c0, c1, c2, z)
        return vec3_val

    def _setup_interface_and_bindings(self, entry_block: SPIRVBasicBlockBuilder) -> None:
        self._setup_module_globals(entry_block)
        inputs_by_param = {inp.param_index: inp for inp in self.ep.inputs}
        used_buf_bindings: set[int] = set()
        used_tex_bindings: set[int] = set()
        used_in_locations: set[int] = set()

        for param in self.fn.params:
            inp = inputs_by_param.get(param.index)
            if inp is None:
                # Synthesize default binding from parameter type when metadata omitted an unused/extra param
                if param.type_str.startswith('ptr'):
                    as_m = re.search(r'addrspace\((\d+)\)', param.type_str)
                    aspace = int(as_m.group(1)) if as_m else 1
                    inp = AIRInputBinding(
                        param_index=param.index,
                        kind='threadgroup' if aspace == 3 else 'buffer',
                        location_index=self._next_synth_buf_idx,
                        address_space=aspace,
                        access='read',
                        arg_name=f'synth_buf_{param.index}',
                    )
                    self._next_synth_buf_idx += 1
                else:
                    p_desc = self.lower_type(param.type_str)
                    self._bind_ssa_def(param.name, self.spv.const_null(p_desc.spv_id), p_desc, entry_block)
                    continue

            if inp.kind == 'buffer':
                if inp.is_unused and not self._ssa_is_used(param.name):
                    continue
                b_idx = inp.location_index
                while b_idx in used_buf_bindings:
                    b_idx += 1
                used_buf_bindings.add(b_idx)

                elem_desc, use_raw_u32 = self._analyze_buffer_access_mode(param.name, inp)
                stride = 4 if use_raw_u32 else _align_up(max(4, elem_desc.byte_size), max(4, elem_desc.alignment))
                rt_arr_id = self.spv.type_runtime_array(elem_desc.spv_id, array_stride=stride)
                block_struct_id = self.spv.type_struct(
                    [rt_arr_id],
                    name=f'BufferBlock_{inp.arg_name or b_idx}',
                    block=True,
                    member_offsets=[0],
                )
                has_store = self._ptr_has_writes(param.name)
                read_only = (inp.access == 'read') and not has_store
                var_id = self.spv.global_variable(
                    SC_STORAGE_BUFFER,
                    block_struct_id,
                    name=inp.arg_name or f'buf_{b_idx}',
                    descriptor_set=self.desc_set,
                    binding=b_idx,
                    non_writable=read_only,
                )
                self.ptr_chains[param.name] = _PtrChain(
                    storage_class=SC_STORAGE_BUFFER,
                    base_var_id=var_id,
                    cur_desc=elem_desc,
                    indices=(self.spv.const_u32(0),),
                    is_raw_u32_buffer=use_raw_u32,
                    word_offset_id=self.spv.const_u32(0) if use_raw_u32 else None,
                )
                self.descriptor_specs.append(
                    DescriptorBindingSpec(
                        stage=self.stage,
                        kind='buffer',
                        metal_index=b_idx,
                        descriptor_set=self.desc_set,
                        binding=b_idx,
                        access=inp.access if not has_store else 'read_write',
                        name=inp.arg_name or f'buffer{b_idx}',
                    )
                )

            elif inp.kind in ('threadgroup', 'threadgroup_imageblock'):
                # Threadgroup memory parameter (`ptr addrspace(3)`)
                elem_desc, _ = self._analyze_buffer_access_mode(param.name, inp)
                arr_ty = self.lower_type('[64 x i32]') if elem_desc.kind == 'int' else _TypeDesc(
                    'array',
                    self.spv.type_array(elem_desc.spv_id, 64),
                    elem=elem_desc,
                    count=64,
                    byte_size=max(4, elem_desc.byte_size) * 64,
                    alignment=max(4, elem_desc.alignment),
                )
                var_id = self.spv.global_variable(SC_WORKGROUP, arr_ty.spv_id, name=inp.arg_name or f'tg_{param.index}')
                self.ptr_chains[param.name] = _PtrChain(
                    storage_class=SC_WORKGROUP,
                    base_var_id=var_id,
                    cur_desc=elem_desc,
                    indices=(),
                )

            elif inp.kind == 'texture':
                if inp.is_unused and not self._ssa_is_used(param.name):
                    continue
                t_idx = inp.location_index
                while t_idx in used_tex_bindings:
                    t_idx += 1
                used_tex_bindings.add(t_idx)
                dim, arrayed, ms, depth, sampled = self._infer_texture_shape(param.name, inp)
                tinfo = self._alloc_texture_binding(
                    inp.arg_name or f'tex_{t_idx}',
                    t_idx,
                    dim=dim,
                    arrayed=arrayed,
                    ms=ms,
                    depth=depth,
                    sampled=sampled,
                    access=inp.access,
                )
                self.texture_vars[param.name] = tinfo
                # If param is a struct wrapper (`%"struct.metal::texture2d"`), also bind a dummy struct value
                if not param.type_str.startswith('ptr'):
                    p_desc = self.lower_type(param.type_str)
                    self._bind_ssa_def(param.name, self.spv.const_null(p_desc.spv_id), p_desc, entry_block)

            elif inp.kind == 'sampler':
                if not param.type_str.startswith('ptr'):
                    p_desc = self.lower_type(param.type_str)
                    self._bind_ssa_def(param.name, self.spv.const_null(p_desc.spv_id), p_desc, entry_block)
                continue

            elif inp.kind == 'function_constant':
                p_desc = self.lower_type(param.type_str)
                if p_desc.kind == 'bool':
                    sc_val = self.spv.spec_const_bool(inp.location_index, False, name=inp.arg_name or f'fc_{inp.location_index}')
                elif p_desc.kind == 'float':
                    sc_val = self.spv.spec_const_f32(inp.location_index, 0.0, name=inp.arg_name or f'fc_{inp.location_index}')
                elif p_desc.kind == 'int':
                    sc_val = self.spv.spec_const_u32(inp.location_index, 0, name=inp.arg_name or f'fc_{inp.location_index}')
                else:
                    sc_val = self.spv.const_null(p_desc.spv_id)
                self._bind_ssa_def(param.name, sc_val, p_desc, entry_block)

            elif inp.kind in ('vertex_id', 'base_vertex'):
                p_desc = self.lower_type(param.type_str)
                if self.stage == 'vertex':
                    var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_VERTEX_INDEX, 'i32', inp.arg_name or inp.kind)
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                else:
                    val_id = self.spv.const_null(p_desc.spv_id)
                self._bind_ssa_def(param.name, val_id, p_desc, entry_block)

            elif inp.kind in ('instance_id', 'base_instance', 'amplification_id'):
                p_desc = self.lower_type(param.type_str)
                if self.stage == 'vertex':
                    var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_INSTANCE_INDEX, 'i32', inp.arg_name or inp.kind)
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                else:
                    val_id = self.spv.const_null(p_desc.spv_id)
                self._bind_ssa_def(param.name, val_id, p_desc, entry_block)

            elif inp.kind == 'primitive_id':
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_PRIMITIVE_ID, 'i32', 'gl_PrimitiveID', flat=True)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind == 'render_target_array_index':
                self.spv.require_capability(CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT)
                self.spv.require_extension('SPV_EXT_shader_viewport_index_layer')
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_LAYER, 'i32', 'gl_Layer', flat=True)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind == 'viewport_array_index':
                self.spv.require_capability(CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT)
                self.spv.require_extension('SPV_EXT_shader_viewport_index_layer')
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_VIEWPORT_INDEX, 'i32', 'gl_ViewportIndex', flat=True)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind == 'front_facing':
                var_id, b_desc = self._get_or_create_builtin_input(BUILTIN_FRONT_FACING, 'i1', 'gl_FrontFacing')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, b_desc.spv_id, var_id)
                target_desc = self.lower_type(param.type_str)
                if target_desc.kind == 'int':
                    val_id = self.spv.emit_result(entry_block, OP_SELECT, target_desc.spv_id, val_id, self.spv.const_u32(1), self.spv.const_u32(0))
                self._bind_ssa_def(param.name, val_id, target_desc, entry_block)

            elif inp.kind == 'point_coord':
                var_id, v2_desc = self._get_or_create_builtin_input(BUILTIN_POINT_COORD, '<2 x float>', 'gl_PointCoord')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, v2_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, v2_desc, entry_block)

            elif inp.kind == 'sample_id':
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_SAMPLE_ID, 'i32', 'gl_SampleID', flat=True)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind == 'sample_mask':
                u32_desc = self.lower_type('i32')
                arr_spv = self.spv.type_array(u32_desc.spv_id, 1, array_stride=None)
                var_id = self.spv.global_variable(SC_INPUT, arr_spv, name='gl_SampleMaskIn', builtin=BUILTIN_SAMPLE_MASK, flat=True)
                self.interface_ids.append(var_id)
                arr_val = self.spv.emit_result(entry_block, OP_LOAD, arr_spv, var_id)
                val_id = self.spv.emit_result(entry_block, OP_COMPOSITE_EXTRACT, u32_desc.spv_id, arr_val, 0)
                self._bind_ssa_def(param.name, val_id, u32_desc, entry_block)

            elif inp.kind in ('position', 'frag_coord', 'pixel_position_in_tile'):
                v4_desc = self.lower_type('<4 x float>')
                if self.stage == 'fragment':
                    var_id, _ = self._get_or_create_builtin_input(BUILTIN_FRAG_COORD, '<4 x float>', 'gl_FragCoord')
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, v4_desc.spv_id, var_id)
                else:
                    val_id = self.spv.const_null(v4_desc.spv_id)
                p_desc = self.lower_type(param.type_str)
                if p_desc.kind == 'vec' and p_desc.count == 2:
                    val_id = self.spv.emit_result(entry_block, OP_VECTOR_SHUFFLE, p_desc.spv_id, val_id, val_id, 0, 1)
                self._bind_ssa_def(param.name, val_id, p_desc, entry_block)

            elif inp.kind in ('fragment_input', 'vertex_input', 'stage_in', 'value_param', 'color'):
                p_desc = self.lower_type(param.type_str)
                if self.stage == 'compute':
                    # Vulkan forbids Location-decorated SC_INPUT in GLCompute: load stage_in from a StorageBuffer!
                    b_idx = self._next_synth_buf_idx
                    while b_idx in used_buf_bindings:
                        b_idx += 1
                    used_buf_bindings.add(b_idx)
                    self._next_synth_buf_idx = b_idx + 1
                    stride = _align_up(max(4, p_desc.byte_size), max(4, p_desc.alignment))
                    rt_arr = self.spv.type_runtime_array(p_desc.spv_id, array_stride=stride)
                    blk_st = self.spv.type_struct([rt_arr], name=f'StageInBuf_{b_idx}', block=True, member_offsets=[0])
                    s_var = self.spv.global_variable(SC_STORAGE_BUFFER, blk_st, name=f'stage_in_{b_idx}', descriptor_set=self.desc_set, binding=b_idx, non_writable=True)
                    gid_var, v3u = self._get_or_create_builtin_input(BUILTIN_GLOBAL_INVOCATION_ID, '<3 x i32>', 'gid_stage_in')
                    gid_v = self.spv.emit_result(entry_block, OP_LOAD, v3u.spv_id, gid_var)
                    gx = self.spv.emit_result(entry_block, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), gid_v, 0)
                    ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, p_desc.spv_id)
                    ac = self.spv.emit_result(entry_block, OP_ACCESS_CHAIN, ptr_ty, s_var, self.spv.const_u32(0), gx)
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, p_desc.spv_id, ac)
                    self._bind_ssa_def(param.name, val_id, p_desc, entry_block)
                else:
                    loc = inp.location_index
                    while loc in used_in_locations:
                        loc += 1
                    val_id, loc_end = self._load_stage_input_leaves(
                        entry_block,
                        p_desc,
                        loc,
                        used_in_locations,
                        inp.arg_name or f'in_{loc}',
                        inp.interpolation,
                    )
                    self._bind_ssa_def(param.name, val_id, p_desc, entry_block)
                    self.stage_in_specs.append(
                        StageIOSpec(location=loc, type_str=param.type_str, name=inp.arg_name or f'in_{loc}')
                    )
                    _ = loc_end

            elif inp.kind in (
                'thread_position_in_grid',
                'thread_position_in_threadgroup',
                'threadgroup_position_in_grid',
                'threadgroups_per_grid',
            ):
                builtin_map = {
                    'thread_position_in_grid': BUILTIN_GLOBAL_INVOCATION_ID,
                    'thread_position_in_threadgroup': BUILTIN_LOCAL_INVOCATION_ID,
                    'threadgroup_position_in_grid': BUILTIN_WORKGROUP_ID,
                    'threadgroups_per_grid': BUILTIN_NUM_WORKGROUPS,
                }
                var_id, v3u_desc = self._get_or_create_builtin_input(builtin_map[inp.kind], '<3 x i32>', inp.kind)
                vec3_val = self.spv.emit_result(entry_block, OP_LOAD, v3u_desc.spv_id, var_id)
                target_desc = self.lower_type(param.type_str)
                coerced = self._coerce_vec_or_scalar_u32(entry_block, vec3_val, target_desc)
                self._bind_ssa_def(param.name, coerced, target_desc, entry_block)

            elif inp.kind == 'threads_per_threadgroup':
                wgx, wgy, wgz = self.ep.workgroup_size
                v3u_desc = self.lower_type('<3 x i32>')
                wg_vec = self.spv.const_composite(
                    v3u_desc.spv_id,
                    [self.spv.const_u32(wgx), self.spv.const_u32(wgy), self.spv.const_u32(wgz)],
                )
                target_desc = self.lower_type(param.type_str)
                self._bind_ssa_def(param.name, self._coerce_vec_or_scalar_u32(entry_block, wg_vec, target_desc), target_desc, entry_block)

            elif inp.kind in ('threads_per_grid', 'grid_size'):
                var_id, v3u_desc = self._get_or_create_builtin_input(BUILTIN_NUM_WORKGROUPS, '<3 x i32>', 'num_workgroups')
                num_wg = self.spv.emit_result(entry_block, OP_LOAD, v3u_desc.spv_id, var_id)
                wgx, wgy, wgz = self.ep.workgroup_size
                wg_vec = self.spv.const_composite(
                    v3u_desc.spv_id,
                    [self.spv.const_u32(wgx), self.spv.const_u32(wgy), self.spv.const_u32(wgz)],
                )
                grid_sz = self.spv.emit_result(entry_block, OP_I_MUL, v3u_desc.spv_id, num_wg, wg_vec)
                target_desc = self.lower_type(param.type_str)
                self._bind_ssa_def(param.name, self._coerce_vec_or_scalar_u32(entry_block, grid_sz, target_desc), target_desc, entry_block)

            elif inp.kind == 'thread_index_in_threadgroup':
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_LOCAL_INVOCATION_INDEX, 'i32', 'local_invocation_index')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind in ('thread_index_in_simdgroup', 'thread_index_in_quadgroup'):
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_SUBGROUP_LOCAL_INVOCATION_ID, 'i32', 'subgroup_local_id')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                if inp.kind == 'thread_index_in_quadgroup':
                    val_id = self.spv.emit_result(entry_block, OP_BITWISE_AND, u32_desc.spv_id, val_id, self.spv.const_u32(3))
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind in ('simdgroup_index_in_threadgroup', 'quadgroup_index_in_threadgroup'):
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_SUBGROUP_ID, 'i32', 'subgroup_id')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind in ('threads_per_simdgroup', 'execution_width'):
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_SUBGROUP_SIZE, 'i32', 'subgroup_size')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            elif inp.kind in ('simdgroups_per_threadgroup', 'quadgroups_per_threadgroup'):
                var_id, u32_desc = self._get_or_create_builtin_input(BUILTIN_NUM_SUBGROUPS, 'i32', 'num_subgroups')
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self._bind_ssa_def(param.name, val_id, self.lower_type(param.type_str), entry_block)

            else:
                # Graceful fallback for auxiliary Metal runtime metadata parameters (e.g. `dispatch_threads_per_threadgroup`, `payload`)
                p_desc = self.lower_type(param.type_str)
                self._bind_ssa_def(param.name, self.spv.const_null(p_desc.spv_id), p_desc, entry_block)

        # Setup stage outputs
        ret_desc = self.lower_type(self.fn.return_type)
        if ret_desc.kind == 'void' or self.stage == 'compute':
            return

        used_out_locs: set[int] = set()
        if ret_desc.kind == 'struct':
            for idx, member_desc in enumerate(ret_desc.members):
                if idx < len(self.ep.outputs):
                    out = self.ep.outputs[idx]
                else:
                    loc = 0
                    while loc in used_out_locs:
                        loc += 1
                    out = AIROutputBinding(
                        kind='vertex_output' if self.stage == 'vertex' else 'render_target',
                        type_name='float4',
                        name=f'out_{loc}',
                        index=loc,
                    )
                self._register_single_output(out, member_desc, used_out_locs)
        else:
            out = self.ep.outputs[0] if self.ep.outputs else AIROutputBinding(
                kind='position' if self.stage == 'vertex' else 'render_target',
                type_name='float4',
                name='out0',
                index=0,
            )
            self._register_single_output(out, ret_desc, used_out_locs)

    def _register_single_output(self, out: AIROutputBinding, ty_desc: _TypeDesc, used_out_locs: set[int]) -> None:
        if out.kind == 'position':
            v4f = self.lower_type('<4 x float>')
            var_id = self.spv.global_variable(SC_OUTPUT, v4f.spv_id, name='gl_Position', builtin=BUILTIN_POSITION)
            self.interface_ids.append(var_id)
            self.output_targets.append(('position', var_id, v4f))
        elif out.kind == 'depth':
            f32 = self.lower_type('float')
            var_id = self.spv.global_variable(SC_OUTPUT, f32.spv_id, name='gl_FragDepth', builtin=BUILTIN_FRAG_DEPTH)
            self.interface_ids.append(var_id)
            self.output_targets.append(('depth', var_id, f32))
        elif out.kind == 'point_size':
            f32 = self.lower_type('float')
            var_id = self.spv.global_variable(SC_OUTPUT, f32.spv_id, name='gl_PointSize', builtin=BUILTIN_POINT_SIZE)
            self.interface_ids.append(var_id)
            self.output_targets.append(('point_size', var_id, f32))
        elif out.kind == 'render_target_array_index':
            self.spv.require_capability(CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT)
            self.spv.require_extension('SPV_EXT_shader_viewport_index_layer')
            u32 = self.lower_type('i32')
            var_id = self.spv.global_variable(SC_OUTPUT, u32.spv_id, name='gl_Layer', builtin=BUILTIN_LAYER)
            self.interface_ids.append(var_id)
            self.output_targets.append(('layer', var_id, u32))
        elif out.kind == 'viewport_array_index':
            self.spv.require_capability(CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT)
            self.spv.require_extension('SPV_EXT_shader_viewport_index_layer')
            u32 = self.lower_type('i32')
            var_id = self.spv.global_variable(SC_OUTPUT, u32.spv_id, name='gl_ViewportIndex', builtin=BUILTIN_VIEWPORT_INDEX)
            self.interface_ids.append(var_id)
            self.output_targets.append(('viewport', var_id, u32))
        elif out.kind == 'clip_distance' and self.stage == 'vertex':
            self.spv.require_capability(CAP_CLIP_DISTANCE)
            cnt = max(1, ty_desc.count if ty_desc.kind in ('array', 'vec') else 1)
            f32_desc = self.lower_type('float')
            clip_arr_spv = self.spv.type_array(f32_desc.spv_id, cnt, array_stride=None)
            clip_desc = _TypeDesc('array', clip_arr_spv, elem=f32_desc, count=cnt, byte_size=4 * cnt, alignment=4)
            var_id = self.spv.global_variable(SC_OUTPUT, clip_arr_spv, name='gl_ClipDistance', builtin=BUILTIN_CLIP_DISTANCE)
            self.interface_ids.append(var_id)
            self.output_targets.append(('clip_distance', var_id, clip_desc))
        else:
            loc = out.index
            while loc in used_out_locs:
                loc += 1
            self._register_leaf_outputs(out.kind, out.name or f'out_{loc}', ty_desc, loc, used_out_locs)
            self.stage_out_specs.append(StageIOSpec(location=loc, type_str=out.type_name, name=out.name))

    def _load_stage_input_leaves(
        self,
        blk: SPIRVBasicBlockBuilder,
        ty_desc: _TypeDesc,
        start_loc: int,
        used_locs: set[int],
        name_prefix: str,
        interpolation: str,
    ) -> tuple[int, int]:
        cur_loc = start_loc
        while cur_loc in used_locs:
            cur_loc += 1

        if ty_desc.kind == 'struct':
            fields: list[int] = []
            for idx, m in enumerate(ty_desc.members):
                f_val, cur_loc = self._load_stage_input_leaves(blk, m, cur_loc, used_locs, f'{name_prefix}_f{idx}', interpolation)
                fields.append(f_val)
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty_desc.spv_id, *fields), cur_loc

        if ty_desc.kind == 'array' and ty_desc.elem is not None:
            elems: list[int] = []
            for idx in range(ty_desc.count):
                e_val, cur_loc = self._load_stage_input_leaves(blk, ty_desc.elem, cur_loc, used_locs, f'{name_prefix}_e{idx}', interpolation)
                elems.append(e_val)
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty_desc.spv_id, *elems), cur_loc

        used_locs.add(cur_loc)
        if ty_desc.kind == 'ptr':
            return self.spv.const_u32(0), cur_loc + 1
        if ty_desc.kind == 'bool' or (ty_desc.kind == 'vec' and ty_desc.elem and ty_desc.elem.kind == 'bool'):
            u_ty = self.lower_type(f'<{ty_desc.count} x i32>' if ty_desc.kind == 'vec' else 'i32')
            var_id = self.spv.global_variable(SC_INPUT, u_ty.spv_id, name=name_prefix, location=cur_loc, flat=(self.stage == 'fragment'))
            self.interface_ids.append(var_id)
            u_val = self.spv.emit_result(blk, OP_LOAD, u_ty.spv_id, var_id)
            b_val = self.spv.emit_result(blk, OP_I_NOT_EQUAL, ty_desc.spv_id, u_val, self.spv.const_null(u_ty.spv_id))
            return b_val, cur_loc + 1

        is_int_leaf = ty_desc.kind == 'int' or (ty_desc.kind == 'vec' and ty_desc.elem is not None and ty_desc.elem.kind == 'int')
        is_flat = (self.stage == 'fragment' and is_int_leaf) or (self.stage == 'fragment' and interpolation == 'flat')
        var_id = self.spv.global_variable(
            SC_INPUT,
            ty_desc.spv_id,
            name=name_prefix,
            location=cur_loc,
            flat=is_flat,
            no_perspective=(self.stage == 'fragment' and interpolation == 'no_perspective' and not is_int_leaf),
        )
        self.interface_ids.append(var_id)
        val_id = self.spv.emit_result(blk, OP_LOAD, ty_desc.spv_id, var_id)
        return val_id, cur_loc + 1

    def _register_leaf_outputs(
        self,
        out_kind: str,
        name_prefix: str,
        ty_desc: _TypeDesc,
        start_loc: int,
        used_out_locs: set[int],
    ) -> int:
        cur_loc = start_loc
        while cur_loc in used_out_locs:
            cur_loc += 1
        if ty_desc.kind == 'struct':
            leaf_vars: list[tuple[int, _TypeDesc]] = []
            for idx, m in enumerate(ty_desc.members):
                while cur_loc in used_out_locs:
                    cur_loc += 1
                used_out_locs.add(cur_loc)
                m_out_ty = self.lower_type('i32') if m.kind in ('bool', 'ptr') else (m if m.kind in ('int', 'float', 'vec') else self.lower_type('<4 x float>'))
                vid = self.spv.global_variable(SC_OUTPUT, m_out_ty.spv_id, name=f'{name_prefix}_f{idx}', location=cur_loc)
                self.interface_ids.append(vid)
                self.output_targets.append((out_kind, vid, m_out_ty))
                cur_loc += 1
                _ = leaf_vars
            return cur_loc
        if ty_desc.kind == 'array' and ty_desc.elem is not None:
            for idx in range(ty_desc.count):
                cur_loc = self._register_leaf_outputs(out_kind, f'{name_prefix}_e{idx}', ty_desc.elem, cur_loc, used_out_locs)
            return cur_loc
        used_out_locs.add(cur_loc)
        out_store_ty = self.lower_type('i32') if ty_desc.kind in ('bool', 'ptr') else ty_desc
        var_id = self.spv.global_variable(SC_OUTPUT, out_store_ty.spv_id, name=name_prefix, location=cur_loc)
        self.interface_ids.append(var_id)
        self.output_targets.append((out_kind, var_id, out_store_ty))
        return cur_loc + 1

    def _ssa_is_used(self, ssa_name: str) -> bool:
        pat = re.compile(re.escape(ssa_name) + r'(?![A-Za-z0-9_.$:])')
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if pat.search(inst.text):
                    return True
        return False

    def _ptr_has_writes(self, param_ssa: str) -> bool:
        derived = {param_ssa}
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'getelementptr' and inst.result:
                    parts = split_top_level(re.sub(r'^(?:inbounds|nuw|nsw|\s)+', '', inst.text[13:].strip()), ',')
                    if len(parts) >= 2 and _split_raw_type_and_value(parts[1])[1] in derived:
                        derived.add(inst.result)
                elif inst.opcode == 'store':
                    parts = split_top_level(re.sub(r'^(?:volatile|atomic)\s+', '', inst.text[5:].strip()), ',')
                    if len(parts) >= 2 and _split_raw_type_and_value(parts[1])[1] in derived:
                        return True
                elif inst.opcode in ('atomicrmw', 'cmpxchg') or '@air.atomic.' in inst.text or 'llvm.memcpy' in inst.text or 'llvm.memset' in inst.text:
                    if any(d in inst.text for d in derived):
                        return True
        return False

    # -- SSA Value Binding & Constant Resolution ----------------------------

    def _bind_ssa_def(self, ssa_name: str, val_id: int, ty_desc: _TypeDesc, blk: SPIRVBasicBlockBuilder) -> None:
        self.ssa_values[ssa_name] = val_id
        self.ssa_types[ssa_name] = ty_desc
        if self.use_state_machine_cfg and ssa_name in self.cross_block_vars:
            slot_var, slot_ty = self.cross_block_vars[ssa_name]
            if slot_ty.spv_id == ty_desc.spv_id and val_id != 0:
                blk.emit_raw(OP_STORE, slot_var, val_id)

    def resolve_value(self, token: str, expected_type: _TypeDesc, blk: SPIRVBasicBlockBuilder | None = None) -> int:
        tok = token.strip()
        tok = re.sub(r'^(?:noundef|nocapture|readonly|readnone|nonnull|signext|zeroext|inreg|immarg)\s+', '', tok).strip()
        if tok.startswith('%"') and tok.endswith('"'):
            tok = '%' + _decode_llvm_escaped_name(tok[2:-1])

        if tok in self.ssa_values and self.ssa_values[tok] != 0:
            val_id = self.ssa_values[tok]
            cur_ty = self.ssa_types.get(tok, expected_type)
            if cur_ty.spv_id != expected_type.spv_id and blk is not None:
                return self._coerce_value(blk, val_id, cur_ty, expected_type)
            return val_id

        if self.use_state_machine_cfg and tok in self.cross_block_vars and blk is not None:
            slot_var, slot_ty = self.cross_block_vars[tok]
            loaded = self.spv.emit_result(blk, OP_LOAD, slot_ty.spv_id, slot_var)
            if slot_ty.spv_id != expected_type.spv_id:
                return self._coerce_value(blk, loaded, slot_ty, expected_type)
            return loaded

        if tok in ('undef', 'poison'):
            return self.spv.undef_value(expected_type.spv_id)
        if tok in ('zeroinitializer', 'null'):
            return self.spv.const_null(expected_type.spv_id)

        # Inline LLVM constant expressions (`bitcast (...)`, `trunc (...)`, `zext (...)`, `sitofp (...)`)
        m_ce = re.match(r'^(bitcast|trunc|zext|sext|uitofp|sitofp|fptoui|fptosi|fpext|fptrunc)\s*\((.+)\s+to\s+[^()]+\)$', tok)
        if m_ce and blk is not None:
            ce_op = m_ce.group(1)
            src_ty, src_v = self._split_type_and_value(m_ce.group(2))
            src_id = self.resolve_value(src_v, src_ty, blk)
            return self._emit_cast(blk, ce_op, src_id, src_ty, expected_type)

        if expected_type.kind == 'bool':
            if tok in ('true', '1', '-1'):
                return self.spv.const_bool(True)
            if tok in ('false', '0'):
                return self.spv.const_bool(False)

        if expected_type.kind == 'int':
            if tok == 'true':
                return self.spv.const_u32(1)
            if tok == 'false':
                return self.spv.const_u32(0)
            try:
                return self.spv.const_u32(int(tok, 0))
            except ValueError:
                pass

        if expected_type.kind == 'float':
            try:
                return self.spv.const_f32(_parse_float_literal(tok))
            except ValueError:
                pass

        # LLVM 19/20 uniform vector constant syntax: `splat (float 2.000000e+00)` or `splat (half 0xH4000)`
        if expected_type.kind in ('vec', 'array') and tok.startswith('splat') and expected_type.elem is not None:
            m_splat = re.match(r'^splat\s*\((.+)\)$', tok)
            if m_splat:
                _s_ty, s_val = _split_raw_type_and_value(m_splat.group(1))
                scalar_id = self.resolve_value(s_val, expected_type.elem, blk)
                if s_val in ('undef', 'poison'):
                    return self.spv.undef_value(expected_type.spv_id)
                if s_val.startswith('%') and blk is not None:
                    return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, expected_type.spv_id, *([scalar_id] * expected_type.count))
                return self.spv.const_composite(expected_type.spv_id, [scalar_id] * expected_type.count)

        if expected_type.kind in ('vec', 'array') and tok.startswith(('<', '[')) and tok.endswith(('>', ']')):
            assert expected_type.elem is not None
            inner = tok[1:-1].strip()
            elem_tokens = split_top_level(inner, ',')
            elem_ids: list[int] = []
            all_const = True
            for etok in elem_tokens:
                _, val_str = _split_raw_type_and_value(etok)
                if val_str.startswith('%'):
                    all_const = False
                elem_ids.append(self.resolve_value(val_str, expected_type.elem, blk))
            if all(etok.endswith(('undef', 'poison')) for etok in elem_tokens):
                return self.spv.undef_value(expected_type.spv_id)
            if all_const:
                return self.spv.const_composite(expected_type.spv_id, elem_ids)
            if blk is not None:
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, expected_type.spv_id, *elem_ids)

        if expected_type.kind == 'struct' and (tok.startswith('<{') or tok.startswith('{')):
            packed = tok.startswith('<{')
            inner = tok[2:-2].strip() if packed else tok[1:-1].strip()
            field_tokens = split_top_level(inner, ',')
            field_ids: list[int] = []
            all_const = True
            for idx_f, m_desc in enumerate(expected_type.members):
                if idx_f < len(field_tokens):
                    _, val_str = _split_raw_type_and_value(field_tokens[idx_f])
                    if val_str.startswith('%'):
                        all_const = False
                    field_ids.append(self.resolve_value(val_str, m_desc, blk))
                else:
                    field_ids.append(self.spv.const_null(m_desc.spv_id))
            if all_const:
                return self.spv.const_composite(expected_type.spv_id, field_ids)
            if blk is not None:
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, expected_type.spv_id, *field_ids)

        if expected_type.kind == 'ptr':
            return self.spv.const_u32(0)

        raise UnsupportedAIRFeatureError(f'Cannot resolve AIR value {tok!r} of type {expected_type.kind}')

    # -- CFG Classification & Lowering --------------------------------------

    def _needs_state_machine_cfg(self) -> bool:
        if len(self.fn.blocks) <= 1:
            return False
        # Only keep fast 3-block path for trivial `entry -> discard_fragment -> ret` pattern
        if (
            len(self.fn.blocks) == 3
            and any('discard_fragment' in i.text for i in self.fn.blocks[1].instructions)
            and not any(i.opcode in ('phi', 'switch') for b in self.fn.blocks for i in b.instructions)
        ):
            return False
        return True

    def _preallocate_state_machine_slots(self, spv_fn: SPIRVFunctionBuilder) -> None:
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'phi' and inst.result is not None:
                    phi_body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', inst.text[3:].strip())
                    phi_ty_str, _ = _split_raw_type_and_value(phi_body)
                    p_desc = self.lower_type(phi_ty_str)
                    if p_desc.kind != 'ptr':
                        null_id = self.spv.const_null(p_desc.spv_id)
                        p_var = spv_fn.add_local_variable(p_desc.spv_id, name=f'phi_{blk.label}_{inst.result.lstrip("%")}', initializer_id=null_id)
                        self.phi_vars[(blk.label, inst.result)] = (p_var, p_desc)
                        c_var = spv_fn.add_local_variable(p_desc.spv_id, name=f'ssa_{inst.result.lstrip("%")}', initializer_id=null_id)
                        self.cross_block_vars[inst.result] = (c_var, p_desc)
                elif inst.result is not None and inst.opcode not in ('alloca', 'getelementptr'):
                    ty_desc = self._infer_inst_result_type(inst)
                    if ty_desc is not None and ty_desc.kind not in ('void', 'ptr') and inst.result not in self.cross_block_vars:
                        null_id = self.spv.const_null(ty_desc.spv_id)
                        c_var = spv_fn.add_local_variable(ty_desc.spv_id, name=f'ssa_{inst.result.lstrip("%")}', initializer_id=null_id)
                        self.cross_block_vars[inst.result] = (c_var, ty_desc)

    def _infer_inst_result_type(self, inst: AIRInstruction) -> _TypeDesc | None:
        op = inst.opcode
        txt = inst.text
        try:
            if op in (
                'fadd', 'fsub', 'fmul', 'fdiv', 'frem',
                'add', 'sub', 'mul', 'udiv', 'sdiv', 'urem', 'srem',
                'and', 'or', 'xor', 'shl', 'lshr', 'ashr',
            ):
                body = txt[len(op):].strip()
                while True:
                    s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|nuw|nsw|exact|disjoint)\s+', '', body)
                    if s2 == body:
                        break
                    body = s2
                halves = split_top_level(body, ',')
                return self._split_type_and_value(halves[0])[0]
            if op in ('fneg', 'freeze'):
                body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[len(op):].strip())
                return self._split_type_and_value(body)[0]
            if op in ('zext', 'sext', 'trunc', 'uitofp', 'sitofp', 'fptoui', 'fptosi', 'fpext', 'fptrunc', 'bitcast', 'ptrtoint', 'inttoptr', 'addrspacecast'):
                _, dst_s = txt[len(op):].rsplit(' to ', 1)
                return self.lower_type(dst_s)
            if op in ('fcmp', 'icmp'):
                body = txt[4:].strip()
                while True:
                    s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|samesign)\s+', '', body)
                    if s2 == body:
                        break
                    body = s2
                _pred, rest = body.split(None, 1)
                v_ty = self._split_type_and_value(split_top_level(rest, ',')[0])[0]
                b_ty = self.lower_type('i1')
                return _TypeDesc('vec', self.spv.type_vector(b_ty.spv_id, v_ty.count), elem=b_ty, count=v_ty.count) if v_ty.kind == 'vec' else b_ty
            if op == 'select':
                body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[6:].strip())
                parts = split_top_level(body, ',')
                return self._split_type_and_value(parts[1])[0]
            if op == 'extractelement':
                v_ty = self._split_type_and_value(split_top_level(txt[14:].strip(), ',')[0])[0]
                return v_ty.elem
            if op in ('insertelement', 'insertvalue'):
                return self._split_type_and_value(split_top_level(txt[len(op):].strip(), ',')[0])[0]
            if op == 'shufflevector':
                parts = split_top_level(txt[13:].strip(), ',')
                v1_ty = self._split_type_and_value(parts[0])[0]
                m_mask = re.match(r'^<\s*(\d+)\s*x\s*i\d+\s*>', parts[2].strip())
                if m_mask and v1_ty.elem:
                    cnt = int(m_mask.group(1))
                    elem_s = 'float' if v1_ty.elem.kind == 'float' else ('i1' if v1_ty.elem.kind == 'bool' else 'i32')
                    return self.lower_type(f'<{cnt} x {elem_s}>')
            if op == 'extractvalue':
                parts = split_top_level(txt[12:].strip(), ',')
                cur = self._split_type_and_value(parts[0])[0]
                for p in parts[1:]:
                    idx = int(p)
                    cur = cur.members[idx] if cur.kind == 'struct' else (cur.elem or cur)
                return cur
            if op == 'load':
                body = re.sub(r'^(?:volatile|atomic)\s+', '', txt[4:].strip())
                return self.lower_type(split_top_level(body, ',')[0])
            if op == 'call':
                m_call = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\(', txt)
                if m_call:
                    ret_p = re.sub(r'^call\s+', '', txt[:m_call.start()].strip())
                    while True:
                        s2 = re.sub(
                            r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|signext|zeroext|noalias)\s+',
                            '',
                            ret_p,
                        )
                        if s2 == ret_p:
                            break
                        ret_p = s2
                    return self.lower_type(ret_p)
        except Exception:
            return None
        return None

    def _collect_block_phis(self) -> dict[str, list[tuple[str, _TypeDesc, dict[str, str]]]]:
        """Map `block_label -> [(phi_res_ssa, ty_desc, {pred_label: val_token}), ...]`."""
        result: dict[str, list[tuple[str, _TypeDesc, dict[str, str]]]] = {}
        for blk in self.fn.blocks:
            entries: list[tuple[str, _TypeDesc, dict[str, str]]] = []
            for inst in blk.instructions:
                if inst.opcode != 'phi' or inst.result is None:
                    continue
                body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', inst.text[3:].strip())
                phi_ty_str, pairs_str = _split_raw_type_and_value(body)
                if not pairs_str.startswith('['):
                    continue
                ty_desc = self.lower_type(phi_ty_str)
                inc_map: dict[str, str] = {}
                for m_pair in re.finditer(r'\[\s*(.+?)\s*,\s*%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))\s*\]', pairs_str):
                    val_tok = m_pair.group(1).strip()
                    pred_lbl = _decode_llvm_escaped_name(m_pair.group(2) or m_pair.group(3))
                    inc_map[pred_lbl] = val_tok
                if ty_desc.kind == 'ptr':
                    # Pointer/sampler/texture phi: bind first valid provenance alias
                    for cand in inc_map.values():
                        if cand in self.ptr_chains:
                            self.ptr_chains[inst.result] = self.ptr_chains[cand]
                            break
                        if cand in self.texture_vars:
                            self.texture_vars[inst.result] = self.texture_vars[cand]
                            break
                    continue
                entries.append((inst.result, ty_desc, inc_map))
            result[blk.label] = entries
        return result

    def _emit_phi_edge_copies(
        self,
        spv_blk: SPIRVBasicBlockBuilder,
        src_label: str,
        dst_label: str,
        phis_by_block: dict[str, list[tuple[str, _TypeDesc, dict[str, str]]]],
    ) -> None:
        dst_phis = phis_by_block.get(dst_label, [])
        if not dst_phis:
            return
        # Evaluate all incoming values before writing any phi slot (parallel-copy semantics)
        staged: list[tuple[int, int]] = []
        for phi_res, phi_ty, inc_map in dst_phis:
            key = (dst_label, phi_res)
            if key not in self.phi_vars:
                continue
            slot_var, _ = self.phi_vars[key]
            val_tok = inc_map.get(src_label, 'undef')
            val_id = self.resolve_value(val_tok, phi_ty, spv_blk)
            staged.append((slot_var, val_id))
        for slot_var, val_id in staged:
            spv_blk.emit_raw(OP_STORE, slot_var, val_id)

    def translate(self) -> TranslatedShader:
        if not self.fn.blocks:
            raise UnsupportedAIRFeatureError(f'AIR entry point {self.ep.name!r} is a declaration without a body')

        void_id = self.spv.type_void()
        spv_fn = self.spv.new_function(void_id, name='main')
        self.use_state_machine_cfg = self._needs_state_machine_cfg()

        # Pre-register any `alloca` variables in the entry block before CFG emission
        entry_spv_blk = spv_fn.new_block('entry')
        for air_blk in self.fn.blocks:
            for inst in air_blk.instructions:
                if inst.opcode == 'alloca' and inst.result is not None:
                    parts = split_top_level(inst.text[6:].strip(), ',')
                    alloc_ty = self.lower_type(parts[0])
                    init_null = self.spv.const_null(alloc_ty.spv_id)
                    lv_id = spv_fn.add_local_variable(alloc_ty.spv_id, name=inst.result.lstrip('%'), initializer_id=init_null)
                    self.ptr_chains[inst.result] = _PtrChain(SC_FUNCTION, lv_id, alloc_ty, ())

        if not self.use_state_machine_cfg:
            # Fast direct structured lowering for 1..3 block acyclic shaders
            block_map: dict[str, SPIRVBasicBlockBuilder] = {self.fn.blocks[0].label: entry_spv_blk}
            for air_blk in self.fn.blocks[1:]:
                block_map[air_blk.label] = spv_fn.new_block(f'bb_{air_blk.label}')

            self._setup_interface_and_bindings(entry_spv_blk)
            for b_idx, air_blk in enumerate(self.fn.blocks):
                spv_blk = block_map[air_blk.label]
                next_label = self.fn.blocks[b_idx + 1].label if b_idx + 1 < len(self.fn.blocks) else None
                for inst in air_blk.instructions:
                    if spv_blk.terminated:
                        break
                    self._lower_instruction(inst, spv_blk, block_map, next_label, spv_fn=spv_fn)
                if not spv_blk.terminated:
                    spv_blk.emit_raw(OP_RETURN, is_terminator=True)
        else:
            # General Vulkan-structured `OpLoopMerge` + `OpSwitch` state-machine lowering
            self._preallocate_state_machine_slots(spv_fn)
            self._setup_interface_and_bindings(entry_spv_blk)
            phis_by_block = self._collect_block_phis()

            u32_id = self.spv.type_int(32, 0)
            pc_var = spv_fn.add_local_variable(u32_id, name='cfg_pc', initializer_id=self.spv.const_u32(0))
            lbl_to_idx = {b.label: i for i, b in enumerate(self.fn.blocks)}

            loop_header = spv_fn.new_block('cfg_loop_header')
            dispatch_blk = spv_fn.new_block('cfg_dispatch')
            bb_builders = [spv_fn.new_block(f'bb_{b.label}') for b in self.fn.blocks]
            default_break_blk = spv_fn.new_block('cfg_default_break')
            dispatch_merge_blk = spv_fn.new_block('cfg_dispatch_merge')
            continue_blk = spv_fn.new_block('cfg_continue')
            exit_blk = spv_fn.new_block('cfg_exit')

            # Initialize outputs to zero in entry block so unreachable/partial exits still satisfy spirv-val
            for _okind, out_var_id, out_ty in self.output_targets:
                entry_spv_blk.emit_raw(OP_STORE, out_var_id, self.spv.const_null(out_ty.spv_id))
            entry_spv_blk.emit_raw(OP_BRANCH, loop_header.label_id, is_terminator=True)

            pc_val = self.spv.emit_result(loop_header, OP_LOAD, u32_id, pc_var)
            loop_header.emit_raw(OP_LOOP_MERGE, exit_blk.label_id, continue_blk.label_id, LOOP_CONTROL_NONE)
            loop_header.emit_raw(OP_BRANCH, dispatch_blk.label_id, is_terminator=True)

            switch_operands: list[int] = [pc_val, default_break_blk.label_id]
            for i, bb_b in enumerate(bb_builders):
                switch_operands.extend([i, bb_b.label_id])
            dispatch_blk.emit_raw(OP_SELECTION_MERGE, dispatch_merge_blk.label_id, SELECTION_CONTROL_NONE)
            dispatch_blk.emit_raw(OP_SWITCH, *switch_operands, is_terminator=True)

            default_break_blk.emit_raw(OP_BRANCH, exit_blk.label_id, is_terminator=True)

            # Snapshot parameter SSA definitions so per-block intra-SSA starts from entry params
            param_ssa_vals = dict(self.ssa_values)
            param_ssa_tys = dict(self.ssa_types)

            for i, air_blk in enumerate(self.fn.blocks):
                spv_blk = bb_builders[i]
                self.ssa_values = dict(param_ssa_vals)
                self.ssa_types = dict(param_ssa_tys)

                # Load incoming phi slots at top of block
                for phi_res, phi_ty, _inc_map in phis_by_block.get(air_blk.label, []):
                    slot_var, _ = self.phi_vars[(air_blk.label, phi_res)]
                    p_loaded = self.spv.emit_result(spv_blk, OP_LOAD, phi_ty.spv_id, slot_var)
                    self._bind_ssa_def(phi_res, p_loaded, phi_ty, spv_blk)

                for inst in air_blk.instructions:
                    if spv_blk.terminated:
                        break
                    if inst.opcode == 'phi':
                        continue
                    if inst.opcode in ('br', 'switch', 'ret', 'unreachable'):
                        spv_blk = self._lower_state_machine_terminator(
                            inst,
                            spv_blk,
                            spv_fn,
                            air_blk.label,
                            lbl_to_idx,
                            phis_by_block,
                            pc_var,
                            dispatch_merge_blk,
                            exit_blk,
                        )
                        break
                    self._lower_instruction(inst, spv_blk, {}, None, spv_fn=spv_fn)

                if not spv_blk.terminated:
                    spv_blk.emit_raw(OP_BRANCH, exit_blk.label_id, is_terminator=True)

            dispatch_merge_blk.emit_raw(OP_BRANCH, continue_blk.label_id, is_terminator=True)
            continue_blk.emit_raw(OP_BRANCH, loop_header.label_id, is_terminator=True)
            exit_blk.emit_raw(OP_RETURN, is_terminator=True)

        exec_model = {
            'vertex': EXEC_MODEL_VERTEX,
            'fragment': EXEC_MODEL_FRAGMENT,
            'compute': EXEC_MODEL_GLCOMPUTE,
        }[self.stage]
        self.spv.add_entry_point(exec_model, spv_fn.func_id, 'main', self.interface_ids)

        if self.stage == 'fragment':
            self.spv.add_execution_mode(spv_fn.func_id, EXEC_MODE_ORIGIN_UPPER_LEFT)
            if any(k == 'depth' for k, _, _ in self.output_targets):
                self.spv.add_execution_mode(spv_fn.func_id, EXEC_MODE_DEPTH_REPLACING)
        elif self.stage == 'compute':
            wgx, wgy, wgz = self.ep.workgroup_size
            self.spv.add_execution_mode(spv_fn.func_id, EXEC_MODE_LOCAL_SIZE, wgx, wgy, wgz)

        return TranslatedShader(
            spirv_bytes=self.spv.to_bytes(),
            stage=self.stage,
            entry_name='main',
            original_name=self.ep.name,
            descriptor_bindings=tuple(self.descriptor_specs),
            stage_inputs=tuple(self.stage_in_specs),
            stage_outputs=tuple(self.stage_out_specs),
            workgroup_size=self.ep.workgroup_size,
        )

    def _flatten_return_leaves(self, blk: SPIRVBasicBlockBuilder, val_id: int, ty_desc: _TypeDesc) -> list[tuple[int, _TypeDesc]]:
        if ty_desc.kind == 'struct':
            out: list[tuple[int, _TypeDesc]] = []
            for idx, m in enumerate(ty_desc.members):
                sub = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m.spv_id, val_id, idx)
                out.extend(self._flatten_return_leaves(blk, sub, m))
            return out
        if ty_desc.kind == 'array' and ty_desc.elem is not None:
            out = []
            for idx in range(ty_desc.count):
                sub = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ty_desc.elem.spv_id, val_id, idx)
                out.extend(self._flatten_return_leaves(blk, sub, ty_desc.elem))
            return out
        return [(val_id, ty_desc)]

    def _emit_return_stores(self, rest: str, blk: SPIRVBasicBlockBuilder) -> None:
        if rest == 'void' or not rest or not self.output_targets:
            return
        ret_ty, ret_val_str = self._split_type_and_value(rest)
        ret_id = self.resolve_value(ret_val_str, ret_ty, blk)
        leaves = self._flatten_return_leaves(blk, ret_id, ret_ty)
        leaf_cursor = 0
        for _kind, out_var_id, out_ty in self.output_targets:
            if out_ty.kind == 'array' and out_ty.elem is not None:
                elems: list[int] = []
                for _ in range(out_ty.count):
                    if leaf_cursor < len(leaves):
                        lid, lty = leaves[leaf_cursor]
                        leaf_cursor += 1
                        elems.append(self._coerce_value(blk, lid, lty, out_ty.elem))
                    else:
                        elems.append(self.spv.const_null(out_ty.elem.spv_id))
                arr_val = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, out_ty.spv_id, *elems)
                blk.emit_raw(OP_STORE, out_var_id, arr_val)
            elif leaf_cursor < len(leaves):
                leaf_id, leaf_ty = leaves[leaf_cursor]
                leaf_cursor += 1
                coerced = self._coerce_value(blk, leaf_id, leaf_ty, out_ty)
                blk.emit_raw(OP_STORE, out_var_id, coerced)

    def _lower_state_machine_terminator(
        self,
        inst: AIRInstruction,
        spv_blk: SPIRVBasicBlockBuilder,
        spv_fn: SPIRVFunctionBuilder,
        src_label: str,
        lbl_to_idx: dict[str, int],
        phis_by_block: dict[str, list[tuple[str, _TypeDesc, dict[str, str]]]],
        pc_var: int,
        continue_blk: SPIRVBasicBlockBuilder,
        exit_blk: SPIRVBasicBlockBuilder,
    ) -> SPIRVBasicBlockBuilder:
        op = inst.opcode
        txt = inst.text

        if op == 'ret':
            self._emit_return_stores(txt[3:].strip(), spv_blk)
            spv_blk.emit_raw(OP_BRANCH, exit_blk.label_id, is_terminator=True)
            return spv_blk

        if op == 'unreachable':
            spv_blk.emit_raw(OP_BRANCH, exit_blk.label_id, is_terminator=True)
            return spv_blk

        if op == 'br':
            rest = txt[2:].strip()
            if rest.startswith('label '):
                m_u = re.search(r'%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', rest)
                lbl = _decode_llvm_escaped_name(m_u.group(1) or m_u.group(2)) if m_u else ''
                self._emit_phi_edge_copies(spv_blk, src_label, lbl, phis_by_block)
                spv_blk.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(lbl, 0)))
                spv_blk.emit_raw(OP_BRANCH, continue_blk.label_id, is_terminator=True)
                return spv_blk

            m_cbr = re.match(
                r'^i1\s+([^,]+),\s*label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+)),\s*label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))$',
                rest,
            )
            if not m_cbr:
                raise UnsupportedAIRFeatureError(f'Unsupported AIR branch syntax: {txt!r}')
            cond_id = self.resolve_value(m_cbr.group(1), self.lower_type('i1'), spv_blk)
            t_lbl = _decode_llvm_escaped_name(m_cbr.group(2) or m_cbr.group(3))
            f_lbl = _decode_llvm_escaped_name(m_cbr.group(4) or m_cbr.group(5))

            if t_lbl == f_lbl:
                self._emit_phi_edge_copies(spv_blk, src_label, t_lbl, phis_by_block)
                spv_blk.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(t_lbl, 0)))
                spv_blk.emit_raw(OP_BRANCH, continue_blk.label_id, is_terminator=True)
                return spv_blk

            then_edge = spv_fn.new_block(f'edge_{src_label}_T')
            else_edge = spv_fn.new_block(f'edge_{src_label}_F')
            join_edge = spv_fn.new_block(f'edge_{src_label}_join')

            spv_blk.emit_raw(OP_SELECTION_MERGE, join_edge.label_id, SELECTION_CONTROL_NONE)
            spv_blk.emit_raw(OP_BRANCH_CONDITIONAL, cond_id, then_edge.label_id, else_edge.label_id, is_terminator=True)

            self._emit_phi_edge_copies(then_edge, src_label, t_lbl, phis_by_block)
            then_edge.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(t_lbl, 0)))
            then_edge.emit_raw(OP_BRANCH, join_edge.label_id, is_terminator=True)

            self._emit_phi_edge_copies(else_edge, src_label, f_lbl, phis_by_block)
            else_edge.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(f_lbl, 0)))
            else_edge.emit_raw(OP_BRANCH, join_edge.label_id, is_terminator=True)

            join_edge.emit_raw(OP_BRANCH, continue_blk.label_id, is_terminator=True)
            return join_edge

        if op == 'switch':
            # `switch i32 %val, label %def [ i32 0, label %bb0 i32 1, label %bb1 ... ]`
            body = txt[6:].strip()
            br_open = body.find('[')
            br_close = body.rfind(']')
            head = body[:br_open].strip() if br_open >= 0 else body
            arms_str = body[br_open + 1:br_close].strip() if (br_open >= 0 and br_close > br_open) else ''
            head_parts = split_top_level(head, ',')
            sel_ty, sel_val_s = self._split_type_and_value(head_parts[0])
            sel_id = self.resolve_value(sel_val_s, self.lower_type('i32'), spv_blk)
            m_def = re.search(r'%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', head_parts[1])
            def_lbl = _decode_llvm_escaped_name(m_def.group(1) or m_def.group(2)) if m_def else ''

            sw_join = spv_fn.new_block(f'sw_{src_label}_join')
            def_edge = spv_fn.new_block(f'sw_{src_label}_def')
            self._emit_phi_edge_copies(def_edge, src_label, def_lbl, phis_by_block)
            def_edge.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(def_lbl, 0)))
            def_edge.emit_raw(OP_BRANCH, sw_join.label_id, is_terminator=True)

            sw_ops: list[int] = [sel_id, def_edge.label_id]
            seen_case_vals: set[int] = set()
            for m_arm in re.finditer(r'i\d+\s+(-?\d+)\s*,\s*label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', arms_str):
                c_val = int(m_arm.group(1)) & 0xFFFFFFFF
                if c_val in seen_case_vals:
                    continue
                seen_case_vals.add(c_val)
                arm_lbl = _decode_llvm_escaped_name(m_arm.group(2) or m_arm.group(3))
                arm_edge = spv_fn.new_block(f'sw_{src_label}_{c_val}')
                self._emit_phi_edge_copies(arm_edge, src_label, arm_lbl, phis_by_block)
                arm_edge.emit_raw(OP_STORE, pc_var, self.spv.const_u32(lbl_to_idx.get(arm_lbl, 0)))
                arm_edge.emit_raw(OP_BRANCH, sw_join.label_id, is_terminator=True)
                sw_ops.extend([c_val, arm_edge.label_id])

            spv_blk.emit_raw(OP_SELECTION_MERGE, sw_join.label_id, SELECTION_CONTROL_NONE)
            spv_blk.emit_raw(OP_SWITCH, *sw_ops, is_terminator=True)
            sw_join.emit_raw(OP_BRANCH, continue_blk.label_id, is_terminator=True)
            return sw_join

        return spv_blk

    def _split_type_and_value(self, typed_operand: str) -> tuple[_TypeDesc, str]:
        t_str, v_str = _split_raw_type_and_value(typed_operand)
        return self.lower_type(t_str), v_str

    # -- Type Coercion & Width-Aware Bitcast Helpers ------------------------

    def _coerce_value(
        self,
        blk: SPIRVBasicBlockBuilder,
        val_id: int,
        src_ty: _TypeDesc,
        dst_ty: _TypeDesc,
    ) -> int:
        if src_ty.spv_id == dst_ty.spv_id:
            return val_id
        if src_ty.kind == 'bool' and dst_ty.kind == 'int':
            return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, val_id, self.spv.const_u32(1), self.spv.const_u32(0))
        if src_ty.kind == 'int' and dst_ty.kind == 'bool':
            return self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, val_id, self.spv.const_u32(0))
        if src_ty.kind == 'int' and dst_ty.kind == 'float':
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, val_id)
        if src_ty.kind == 'float' and dst_ty.kind == 'int':
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, val_id)
        if src_ty.kind == 'vec' and dst_ty.kind == 'vec' and src_ty.count == dst_ty.count:
            if src_ty.elem and dst_ty.elem:
                if src_ty.elem.kind == 'bool' and dst_ty.elem.kind == 'int':
                    ones = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(1)] * dst_ty.count)
                    zeros = self.spv.const_null(dst_ty.spv_id)
                    return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, val_id, ones, zeros)
                if src_ty.elem.kind == 'bool' and dst_ty.elem.kind == 'float':
                    ones = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_f32(1.0)] * dst_ty.count)
                    zeros = self.spv.const_null(dst_ty.spv_id)
                    return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, val_id, ones, zeros)
                if dst_ty.elem.kind == 'bool' and src_ty.elem.kind == 'int':
                    return self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, val_id, self.spv.const_null(src_ty.spv_id))
                if dst_ty.elem.kind == 'bool' and src_ty.elem.kind == 'float':
                    return self.spv.emit_result(blk, OP_F_ORD_NOT_EQUAL, dst_ty.spv_id, val_id, self.spv.const_null(src_ty.spv_id))
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, val_id)
        if src_ty.kind == 'vec' and dst_ty.kind == 'vec' and src_ty.elem and dst_ty.elem and src_ty.elem.spv_id == dst_ty.elem.spv_id:
            comps: list[int] = []
            for ci in range(dst_ty.count):
                if ci < src_ty.count:
                    comps.append(self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, dst_ty.elem.spv_id, val_id, ci))
                else:
                    comps.append(self.spv.const_null(dst_ty.elem.spv_id))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *comps)
        if src_ty.kind == 'array' and dst_ty.kind == 'vec' and src_ty.elem and dst_ty.elem:
            comps = []
            for ci in range(dst_ty.count):
                if ci < src_ty.count:
                    e = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, src_ty.elem.spv_id, val_id, ci)
                    comps.append(self._coerce_value(blk, e, src_ty.elem, dst_ty.elem))
                else:
                    comps.append(self.spv.const_null(dst_ty.elem.spv_id))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *comps)
        return self.spv.const_null(dst_ty.spv_id)

    def _emit_cast(
        self,
        blk: SPIRVBasicBlockBuilder,
        op: str,
        src_id: int,
        src_ty: _TypeDesc,
        dst_ty: _TypeDesc,
    ) -> int:
        if src_ty.spv_id == dst_ty.spv_id:
            if op == 'sext' and src_ty.kind == 'int' and src_ty.air_bit_width in (8, 16):
                # Sign-extend narrow i8/i16 stored in u32 via arithmetic shift right
                sh = 32 - src_ty.air_bit_width
                sh_c = self.spv.const_u32(sh)
                shl_v = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, src_id, sh_c)
                s32_ty = self._signed_equiv(dst_ty)
                s_val = self.spv.emit_result(blk, OP_BITCAST, s32_ty, shl_v)
                s_shr = self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s32_ty, s_val, sh_c)
                return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, s_shr)
            if op == 'zext' and src_ty.kind == 'int' and src_ty.air_bit_width in (8, 16):
                mask = (1 << src_ty.air_bit_width) - 1
                return self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, src_id, self.spv.const_u32(mask))
            return src_id

        # Bool <-> Int extensions/truncations (`zext i1 %b to i32`, `sext i1 %b to <4 x i16>`, `trunc i8 %x to i1`)
        if op in ('zext', 'sext') and (src_ty.kind == 'bool' or (src_ty.kind == 'vec' and src_ty.elem and src_ty.elem.kind == 'bool')):
            one_val = 0xFFFFFFFF if op == 'sext' else 1
            if dst_ty.kind == 'vec':
                ones = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(one_val)] * dst_ty.count)
                zeros = self.spv.const_null(dst_ty.spv_id)
                return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, ones, zeros)
            return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, self.spv.const_u32(one_val), self.spv.const_u32(0))

        if op == 'trunc' and (dst_ty.kind == 'bool' or (dst_ty.kind == 'vec' and dst_ty.elem and dst_ty.elem.kind == 'bool')):
            if src_ty.kind == 'vec':
                ones = self.spv.const_composite(src_ty.spv_id, [self.spv.const_u32(1)] * src_ty.count)
                masked = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, ones)
                return self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, masked, self.spv.const_null(src_ty.spv_id))
            masked = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, self.spv.const_u32(1))
            return self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, masked, self.spv.const_u32(0))

        if op == 'uitofp':
            if src_ty.kind == 'bool':
                return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, self.spv.const_f32(1.0), self.spv.const_f32(0.0))
            if src_ty.kind == 'int' and src_ty.air_bit_width in (8, 16):
                src_id = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, self.spv.const_u32((1 << src_ty.air_bit_width) - 1))
            return self.spv.emit_result(blk, OP_CONVERT_U_TO_F, dst_ty.spv_id, src_id)

        if op == 'sitofp':
            if src_ty.kind == 'bool':
                return self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, self.spv.const_f32(-1.0), self.spv.const_f32(0.0))
            if src_ty.kind == 'int' and src_ty.air_bit_width in (8, 16):
                src_id = self._emit_cast(blk, 'sext', src_id, src_ty, self.lower_type('i32'))
            s_ty = self._signed_equiv(src_ty)
            s_val = self.spv.emit_result(blk, OP_BITCAST, s_ty, src_id)
            return self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, s_val)

        if op == 'fptoui':
            if dst_ty.kind == 'bool':
                return self.spv.emit_result(blk, OP_F_ORD_NOT_EQUAL, dst_ty.spv_id, src_id, self.spv.const_f32(0.0))
            return self.spv.emit_result(blk, OP_CONVERT_F_TO_U, dst_ty.spv_id, src_id)

        if op == 'fptosi':
            if dst_ty.kind == 'bool':
                return self.spv.emit_result(blk, OP_F_ORD_NOT_EQUAL, dst_ty.spv_id, src_id, self.spv.const_f32(0.0))
            s_ty = self._signed_equiv(dst_ty)
            tmp = self.spv.emit_result(blk, OP_CONVERT_F_TO_S, s_ty, src_id)
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, tmp)

        if op == 'bitcast':
            return self._emit_safe_bitcast(blk, src_id, src_ty, dst_ty)

        return self._coerce_value(blk, src_id, src_ty, dst_ty)

    def _emit_safe_bitcast(
        self,
        blk: SPIRVBasicBlockBuilder,
        src_id: int,
        src_ty: _TypeDesc,
        dst_ty: _TypeDesc,
    ) -> int:
        """Emit SPIR-V bit-width-safe bitcast, handling `<2 x half>` <-> `i32`/`float` via Half2x16."""
        if src_ty.spv_id == dst_ty.spv_id:
            return src_id
        # 32-bit scalar (`i32` / `float`) -> `<2 x half>` (lowered as `<2 x float>`)
        if src_ty.kind in ('int', 'float') and dst_ty.kind == 'vec' and dst_ty.count == 2 and dst_ty.elem and dst_ty.elem.kind == 'float':
            u32_id = src_id if src_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, self.spv.type_int(32, 0), src_id)
            return self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, dst_ty.spv_id, u32_id)
        # `<2 x half>` -> 32-bit scalar (`i32` / `float`)
        if src_ty.kind == 'vec' and src_ty.count == 2 and src_ty.elem and src_ty.elem.kind == 'float' and dst_ty.kind in ('int', 'float'):
            packed_u32 = self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, self.spv.type_int(32, 0), src_id)
            return packed_u32 if dst_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, packed_u32)
        # `<4 x half>` -> `<2 x float>` / `<2 x i32>` / `i64`
        if src_ty.kind == 'vec' and src_ty.count == 4 and src_ty.elem and src_ty.elem.kind == 'float' and dst_ty.kind in ('vec', 'int'):
            v2f = self.lower_type('<2 x float>')
            lo2 = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, v2f.spv_id, src_id, src_id, 0, 1)
            hi2 = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, v2f.spv_id, src_id, src_id, 2, 3)
            u0 = self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, self.spv.type_int(32, 0), lo2)
            u1 = self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, self.spv.type_int(32, 0), hi2)
            if dst_ty.kind == 'int':
                return u0
            if dst_ty.count == 2 and dst_ty.elem:
                if dst_ty.elem.kind == 'float':
                    f0 = self.spv.emit_result(blk, OP_BITCAST, dst_ty.elem.spv_id, u0)
                    f1 = self.spv.emit_result(blk, OP_BITCAST, dst_ty.elem.spv_id, u1)
                    return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, f0, f1)
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, u0, u1)
        # `<2 x float>` / `<2 x i32>` -> `<4 x half>`
        if src_ty.kind == 'vec' and src_ty.count == 2 and dst_ty.kind == 'vec' and dst_ty.count == 4 and dst_ty.elem and dst_ty.elem.kind == 'float':
            v2f = self.lower_type('<2 x float>')
            u32_ty = self.spv.type_int(32, 0)
            assert src_ty.elem is not None
            c0 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, src_ty.elem.spv_id, src_id, 0)
            c1 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, src_ty.elem.spv_id, src_id, 1)
            u0 = c0 if src_ty.elem.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, u32_ty, c0)
            u1 = c1 if src_ty.elem.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, u32_ty, c1)
            lo2 = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f.spv_id, u0)
            hi2 = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f.spv_id, u1)
            return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, dst_ty.spv_id, lo2, hi2, 0, 1, 2, 3)

        # Equal SPIR-V bit width check (`scalar <-> scalar`, `vecN <-> vecN` of non-bool 32-bit components)
        src_is_bool = src_ty.kind == 'bool' or (src_ty.kind == 'vec' and src_ty.elem and src_ty.elem.kind == 'bool')
        dst_is_bool = dst_ty.kind == 'bool' or (dst_ty.kind == 'vec' and dst_ty.elem and dst_ty.elem.kind == 'bool')
        if src_is_bool or dst_is_bool:
            return self._coerce_value(blk, src_id, src_ty, dst_ty)
        src_lanes = src_ty.count if src_ty.kind == 'vec' else (1 if src_ty.kind in ('int', 'float') else 0)
        dst_lanes = dst_ty.count if dst_ty.kind == 'vec' else (1 if dst_ty.kind in ('int', 'float') else 0)
        if src_lanes > 0 and src_lanes == dst_lanes:
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, src_id)

        return self._coerce_value(blk, src_id, src_ty, dst_ty)

    # -- Instruction Lowering -----------------------------------------------

    def _lower_instruction(
        self,
        inst: AIRInstruction,
        blk: SPIRVBasicBlockBuilder,
        block_map: dict[str, SPIRVBasicBlockBuilder],
        next_block_label: str | None,
        *,
        spv_fn: SPIRVFunctionBuilder | None = None,
    ) -> None:
        op = inst.opcode
        txt = inst.text

        if op == 'alloca':
            return

        if op == 'ret':
            self._emit_return_stores(txt[3:].strip(), blk)
            blk.emit_raw(OP_RETURN, is_terminator=True)
            return

        if op == 'unreachable':
            blk.emit_raw(OP_RETURN, is_terminator=True)
            return

        if op == 'br':
            rest = txt[2:].strip()
            if rest.startswith('label '):
                m_u = re.search(r'%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', rest)
                lbl = _decode_llvm_escaped_name(m_u.group(1) or m_u.group(2)) if m_u else ''
                blk.emit_raw(OP_BRANCH, block_map[lbl].label_id, is_terminator=True)
                return
            m_cbr = re.match(
                r'^i1\s+([^,]+),\s*label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+)),\s*label\s+%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))$',
                rest,
            )
            if not m_cbr:
                raise UnsupportedAIRFeatureError(f'Unsupported AIR branch syntax: {txt!r}')
            cond_id = self.resolve_value(m_cbr.group(1), self.lower_type('i1'), blk)
            t_lbl = _decode_llvm_escaped_name(m_cbr.group(2) or m_cbr.group(3))
            f_lbl = _decode_llvm_escaped_name(m_cbr.group(4) or m_cbr.group(5))
            merge_lbl = f_lbl
            t_air = next((b for b in self.fn.blocks if b.label == t_lbl), None)
            if t_air and t_air.instructions:
                last_t = t_air.instructions[-1].text
                if last_t.startswith('br label %'):
                    m_cand = re.search(r'%(?:"([^"]+)"|([A-Za-z0-9_.$:-]+))', last_t)
                    cand = _decode_llvm_escaped_name(m_cand.group(1) or m_cand.group(2)) if m_cand else ''
                    if cand in block_map:
                        merge_lbl = cand
            blk.emit_raw(OP_SELECTION_MERGE, block_map[merge_lbl].label_id, SELECTION_CONTROL_NONE)
            blk.emit_raw(
                OP_BRANCH_CONDITIONAL,
                cond_id,
                block_map[t_lbl].label_id,
                block_map[f_lbl].label_id,
                is_terminator=True,
            )
            return

        # -- Binary Float & Integer Ops -------------------------------------
        bin_ops = {
            'fadd': OP_F_ADD,
            'fsub': OP_F_SUB,
            'fmul': OP_F_MUL,
            'fdiv': OP_F_DIV,
            'frem': OP_F_REM,
            'add': OP_I_ADD,
            'sub': OP_I_SUB,
            'mul': OP_I_MUL,
            'udiv': OP_U_DIV,
            'sdiv': OP_S_DIV,
            'urem': OP_U_MOD,
            'srem': OP_S_REM,
            'and': OP_BITWISE_AND,
            'or': OP_BITWISE_OR,
            'xor': OP_BITWISE_XOR,
            'shl': OP_SHIFT_LEFT_LOGICAL,
            'lshr': OP_SHIFT_RIGHT_LOGICAL,
            'ashr': OP_SHIFT_RIGHT_ARITHMETIC,
        }
        if op in bin_ops:
            body = txt[len(op):].strip()
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|nuw|nsw|exact|disjoint)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            halves = split_top_level(body, ',')
            ty_desc, lhs_str = self._split_type_and_value(halves[0])
            rhs_str = halves[1].strip()
            lhs_id = self.resolve_value(lhs_str, ty_desc, blk)
            rhs_id = self.resolve_value(rhs_str, ty_desc, blk)
            spv_op = bin_ops[op]
            is_bool_like = ty_desc.kind == 'bool' or (ty_desc.kind == 'vec' and ty_desc.elem and ty_desc.elem.kind == 'bool')
            if is_bool_like:
                if op == 'and':
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_AND, ty_desc.spv_id, lhs_id, rhs_id)
                elif op == 'or':
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_OR, ty_desc.spv_id, lhs_id, rhs_id)
                elif op == 'xor':
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_NOT_EQUAL, ty_desc.spv_id, lhs_id, rhs_id)
                else:
                    res_id = lhs_id
            elif op in ('sdiv', 'srem', 'ashr'):
                s_ty = self._signed_equiv(ty_desc)
                s_lhs = self.spv.emit_result(blk, OP_BITCAST, s_ty, lhs_id)
                s_rhs = rhs_id if op == 'ashr' else self.spv.emit_result(blk, OP_BITCAST, s_ty, rhs_id)
                s_res = self.spv.emit_result(blk, spv_op, s_ty, s_lhs, s_rhs)
                res_id = self.spv.emit_result(blk, OP_BITCAST, ty_desc.spv_id, s_res)
            else:
                res_id = self.spv.emit_result(blk, spv_op, ty_desc.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, ty_desc, blk)
            return

        if op == 'fneg':
            body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[4:].strip())
            ty_desc, val_str = self._split_type_and_value(body)
            val_id = self.resolve_value(val_str, ty_desc, blk)
            res_id = self.spv.emit_result(blk, OP_F_NEGATE, ty_desc.spv_id, val_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, ty_desc, blk)
            return

        if op == 'freeze':
            ty_desc, val_str = self._split_type_and_value(txt[6:].strip())
            assert inst.result is not None
            if val_str in self.ptr_chains:
                self.ptr_chains[inst.result] = self.ptr_chains[val_str]
                return
            if val_str in self.texture_vars:
                self.texture_vars[inst.result] = self.texture_vars[val_str]
                return
            val_id = self.resolve_value(val_str, ty_desc, blk)
            self._bind_ssa_def(inst.result, val_id, ty_desc, blk)
            return

        # -- Casts & Extensions ---------------------------------------------
        if op in (
            'zext', 'sext', 'trunc', 'uitofp', 'sitofp', 'fptoui', 'fptosi',
            'fpext', 'fptrunc', 'bitcast', 'ptrtoint', 'inttoptr', 'addrspacecast',
        ):
            body = re.sub(r'^(?:nneg|disjoint)\s+', '', txt[len(op):].strip())
            src_part, dst_ty_str = body.rsplit(' to ', 1)
            src_ty, src_val_str = self._split_type_and_value(src_part)
            dst_ty = self.lower_type(dst_ty_str)
            assert inst.result is not None
            if dst_ty.kind == 'ptr':
                if src_val_str in self.ptr_chains:
                    self.ptr_chains[inst.result] = self.ptr_chains[src_val_str]
                if src_val_str in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[src_val_str]
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = dst_ty
                return
            src_id = self.resolve_value(src_val_str, src_ty, blk)
            res_id = self._emit_cast(blk, op, src_id, src_ty, dst_ty)
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # -- Comparisons & Select -------------------------------------------
        if op in ('fcmp', 'icmp'):
            body = txt[4:].strip()
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|samesign)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            pred, rest = body.split(None, 1)
            halves = split_top_level(rest, ',')
            val_ty, lhs_str = self._split_type_and_value(halves[0])
            rhs_str = halves[1].strip()
            lhs_id = self.resolve_value(lhs_str, val_ty, blk)
            rhs_id = self.resolve_value(rhs_str, val_ty, blk)

            bool_ty = self.lower_type('i1')
            res_ty = (
                _TypeDesc('vec', self.spv.type_vector(bool_ty.spv_id, val_ty.count), elem=bool_ty, count=val_ty.count)
                if val_ty.kind == 'vec'
                else bool_ty
            )
            if op == 'fcmp':
                if pred == 'true':
                    res_id = self.resolve_value('true', res_ty, blk) if res_ty.kind == 'bool' else self.spv.const_composite(res_ty.spv_id, [self.spv.const_bool(True)] * res_ty.count)
                elif pred == 'false':
                    res_id = self.spv.const_null(res_ty.spv_id)
                elif pred == 'ord':
                    nan1 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, lhs_id)
                    nan2 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, rhs_id)
                    any_nan = self.spv.emit_result(blk, OP_LOGICAL_OR, res_ty.spv_id, nan1, nan2)
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_NOT, res_ty.spv_id, any_nan)
                elif pred == 'uno':
                    nan1 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, lhs_id)
                    nan2 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, rhs_id)
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_OR, res_ty.spv_id, nan1, nan2)
                else:
                    f_map = {
                        'oeq': OP_F_ORD_EQUAL, 'ueq': OP_F_UNORD_EQUAL,
                        'one': OP_F_ORD_NOT_EQUAL, 'une': OP_F_UNORD_NOT_EQUAL,
                        'olt': OP_F_ORD_LESS_THAN, 'ult': OP_F_UNORD_LESS_THAN,
                        'ole': OP_F_ORD_LESS_THAN_EQUAL, 'ule': OP_F_UNORD_LESS_THAN_EQUAL,
                        'ogt': OP_F_ORD_GREATER_THAN, 'ugt': OP_F_UNORD_GREATER_THAN,
                        'oge': OP_F_ORD_GREATER_THAN_EQUAL, 'uge': OP_F_UNORD_GREATER_THAN_EQUAL,
                    }
                    res_id = self.spv.emit_result(blk, f_map[pred], res_ty.spv_id, lhs_id, rhs_id)
            else:
                is_bool_cmp = val_ty.kind == 'bool' or (val_ty.kind == 'vec' and val_ty.elem and val_ty.elem.kind == 'bool')
                if is_bool_cmp:
                    b_op = OP_LOGICAL_EQUAL if pred == 'eq' else OP_LOGICAL_NOT_EQUAL
                    res_id = self.spv.emit_result(blk, b_op, res_ty.spv_id, lhs_id, rhs_id)
                elif pred in ('slt', 'sle', 'sgt', 'sge'):
                    # Sign-extend narrow i8/i16 operands before signed comparison!
                    if val_ty.kind == 'int' and val_ty.air_bit_width in (8, 16):
                        lhs_id = self._emit_cast(blk, 'sext', lhs_id, val_ty, self.lower_type('i32'))
                        rhs_id = self._emit_cast(blk, 'sext', rhs_id, val_ty, self.lower_type('i32'))
                    s_map = {
                        'slt': OP_S_LESS_THAN, 'sle': OP_S_LESS_THAN_EQUAL,
                        'sgt': OP_S_GREATER_THAN, 'sge': OP_S_GREATER_THAN_EQUAL,
                    }
                    s_ty = self._signed_equiv(val_ty)
                    s_l = self.spv.emit_result(blk, OP_BITCAST, s_ty, lhs_id)
                    s_r = self.spv.emit_result(blk, OP_BITCAST, s_ty, rhs_id)
                    res_id = self.spv.emit_result(blk, s_map[pred], res_ty.spv_id, s_l, s_r)
                else:
                    if val_ty.kind == 'int' and val_ty.air_bit_width in (8, 16):
                        lhs_id = self._emit_cast(blk, 'zext', lhs_id, val_ty, self.lower_type('i32'))
                        rhs_id = self._emit_cast(blk, 'zext', rhs_id, val_ty, self.lower_type('i32'))
                    u_map = {
                        'eq': OP_I_EQUAL, 'ne': OP_I_NOT_EQUAL,
                        'ult': OP_U_LESS_THAN, 'ule': OP_U_LESS_THAN_EQUAL,
                        'ugt': OP_U_GREATER_THAN, 'uge': OP_U_GREATER_THAN_EQUAL,
                    }
                    res_id = self.spv.emit_result(blk, u_map[pred], res_ty.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, res_ty, blk)
            return

        if op == 'select':
            body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[6:].strip())
            parts = split_top_level(body, ',')
            cond_ty, cond_str = self._split_type_and_value(parts[0])
            val_ty, t_str = self._split_type_and_value(parts[1])
            _, f_str = self._split_type_and_value(parts[2])
            assert inst.result is not None
            if val_ty.kind == 'ptr':
                if t_str in self.ptr_chains:
                    self.ptr_chains[inst.result] = self.ptr_chains[t_str]
                elif f_str in self.ptr_chains:
                    self.ptr_chains[inst.result] = self.ptr_chains[f_str]
                if t_str in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[t_str]
                elif f_str in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[f_str]
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = val_ty
                return
            cond_id = self.resolve_value(cond_str, cond_ty, blk)
            t_id = self.resolve_value(t_str, val_ty, blk)
            f_id = self.resolve_value(f_str, val_ty, blk)
            if val_ty.kind == 'vec' and cond_ty.kind == 'bool':
                vbool_ty = self.spv.type_vector(cond_ty.spv_id, val_ty.count)
                cond_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vbool_ty, *([cond_id] * val_ty.count))
            if val_ty.kind in ('struct', 'array'):
                # SPIR-V 1.3 OpSelect only supports scalars/vectors before 1.4; select per leaf component!
                res_id = self._emit_composite_select(blk, cond_id, t_id, f_id, val_ty)
            else:
                res_id = self.spv.emit_result(blk, OP_SELECT, val_ty.spv_id, cond_id, t_id, f_id)
            self._bind_ssa_def(inst.result, res_id, val_ty, blk)
            return

        # -- Vector & Aggregate Manipulation --------------------------------
        if op == 'extractelement':
            parts = split_top_level(txt[len('extractelement'):].strip(), ',')
            vec_ty, vec_str = self._split_type_and_value(parts[0])
            idx_ty, idx_str = self._split_type_and_value(parts[1])
            assert vec_ty.elem is not None and inst.result is not None
            vec_id = self.resolve_value(vec_str, vec_ty, blk)
            if vec_ty.kind == 'array':
                c_idx = int(idx_str, 0) if idx_str.lstrip('-').isdigit() else 0
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, vec_ty.elem.spv_id, vec_id, min(c_idx, vec_ty.count - 1))
            elif idx_str.lstrip('-').isdigit():
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, vec_ty.elem.spv_id, vec_id, int(idx_str))
            else:
                idx_id = self.resolve_value(idx_str, idx_ty, blk)
                res_id = self.spv.emit_result(blk, OP_VECTOR_EXTRACT_DYNAMIC, vec_ty.elem.spv_id, vec_id, idx_id)
            self._bind_ssa_def(inst.result, res_id, vec_ty.elem, blk)
            return

        if op == 'insertelement':
            parts = split_top_level(txt[len('insertelement'):].strip(), ',')
            vec_ty, vec_str = self._split_type_and_value(parts[0])
            elem_ty, elem_str = self._split_type_and_value(parts[1])
            idx_ty, idx_str = self._split_type_and_value(parts[2])
            assert inst.result is not None
            vec_id = self.resolve_value(vec_str, vec_ty, blk)
            elem_id = self.resolve_value(elem_str, elem_ty, blk)
            if vec_ty.kind == 'array' or idx_str.lstrip('-').isdigit():
                c_idx = int(idx_str, 0) if idx_str.lstrip('-').isdigit() else 0
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, vec_ty.spv_id, elem_id, vec_id, max(0, min(c_idx, max(0, vec_ty.count - 1))))
            else:
                idx_id = self.resolve_value(idx_str, idx_ty, blk)
                res_id = self.spv.emit_result(blk, OP_VECTOR_INSERT_DYNAMIC, vec_ty.spv_id, vec_id, elem_id, idx_id)
            self._bind_ssa_def(inst.result, res_id, vec_ty, blk)
            return

        if op == 'shufflevector':
            parts = split_top_level(txt[len('shufflevector'):].strip(), ',')
            v1_ty, v1_str = self._split_type_and_value(parts[0])
            v2_ty, v2_str = self._split_type_and_value(parts[1])
            mask_part = parts[2].strip()
            m_mask_ty = re.match(r'^<\s*(\d+)\s*x\s*i\d+\s*>\s*(.+)$', mask_part)
            if not m_mask_ty or v1_ty.elem is None:
                raise UnsupportedAIRFeatureError(f'Unsupported shufflevector mask: {txt!r}')
            out_cnt = int(m_mask_ty.group(1))
            mask_rhs = m_mask_ty.group(2).strip()
            if mask_rhs in ('zeroinitializer', 'undef', 'poison'):
                lanes = [0] * out_cnt
            else:
                lanes = []
                for ltok in split_top_level(mask_rhs[1:-1], ','):
                    val_tok = ltok.rsplit(None, 1)[-1]
                    lanes.append(0xFFFFFFFF if val_tok in ('undef', 'poison') else int(val_tok))
            elem_llvm = 'float' if v1_ty.elem.kind == 'float' else ('i1' if v1_ty.elem.kind == 'bool' else 'i32')
            out_ty = self.lower_type(f'<{out_cnt} x {elem_llvm}>')
            v1_id = self.resolve_value(v1_str, v1_ty, blk)
            v2_id = self.resolve_value(v2_str, v2_ty, blk)
            assert inst.result is not None
            if v1_ty.kind == 'vec' and out_ty.kind == 'vec':
                res_id = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, out_ty.spv_id, v1_id, v2_id, *lanes)
            else:
                # Wide vector (`>4` lanes lowered as array) or 1-lane extract
                comps: list[int] = []
                for ln in lanes:
                    if ln == 0xFFFFFFFF:
                        comps.append(self.spv.undef_value(v1_ty.elem.spv_id))
                    elif ln < v1_ty.count:
                        comps.append(self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, v1_ty.elem.spv_id, v1_id, ln))
                    else:
                        comps.append(self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, v1_ty.elem.spv_id, v2_id, max(0, ln - v1_ty.count)))
                if out_cnt == 1:
                    res_id = comps[0]
                else:
                    res_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, out_ty.spv_id, *comps)
            self._bind_ssa_def(inst.result, res_id, out_ty, blk)
            return

        if op == 'extractvalue':
            parts = split_top_level(txt[len('extractvalue'):].strip(), ',')
            agg_ty, agg_str = self._split_type_and_value(parts[0])
            indices = [int(p) for p in parts[1:]]
            assert inst.result is not None
            if agg_str in self.texture_vars:
                # Stitchable texture wrapper (`%"struct.metal::texture2d"` -> `ptr addrspace(1)`)
                self.texture_vars[inst.result] = self.texture_vars[agg_str]
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = self.lower_type('ptr')
                return
            cur_ty = agg_ty
            for idx in indices:
                cur_ty = cur_ty.members[idx] if cur_ty.kind == 'struct' else (cur_ty.elem or cur_ty)
            agg_id = self.resolve_value(agg_str, agg_ty, blk)
            res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, cur_ty.spv_id, agg_id, *indices)
            self._bind_ssa_def(inst.result, res_id, cur_ty, blk)
            return

        if op == 'insertvalue':
            parts = split_top_level(txt[len('insertvalue'):].strip(), ',')
            agg_ty, agg_str = self._split_type_and_value(parts[0])
            elt_ty, elt_str = self._split_type_and_value(parts[1])
            indices = [int(p) for p in parts[2:]]
            assert inst.result is not None
            if elt_str in self.texture_vars:
                self.texture_vars[inst.result] = self.texture_vars[elt_str]
            agg_id = self.resolve_value(agg_str, agg_ty, blk)
            elt_id = self.resolve_value(elt_str, elt_ty, blk)
            # Coerce element if struct member has different lowered type (e.g. bool vs u32)
            cur_m = agg_ty
            for idx in indices:
                cur_m = cur_m.members[idx] if cur_m.kind == 'struct' else (cur_m.elem or cur_m)
            elt_id = self._coerce_value(blk, elt_id, elt_ty, cur_m)
            res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, agg_ty.spv_id, elt_id, agg_id, *indices)
            self._bind_ssa_def(inst.result, res_id, agg_ty, blk)
            return

        # -- Pointer Arithmetic, Load, Store, and Atomics -------------------
        if op == 'getelementptr':
            body = re.sub(r'^(?:inbounds|nuw|nsw|\s)+', '', txt[len('getelementptr'):].strip())
            parts = split_top_level(body, ',')
            gep_elem_ty = self.lower_type(parts[0])
            _, base_ptr_ssa = self._split_type_and_value(parts[1])
            assert inst.result is not None

            if base_ptr_ssa not in self.ptr_chains:
                # Synthesize local scratch chain for untracked/null pointer arithmetic
                if spv_fn is not None:
                    lv = spv_fn.add_local_variable(gep_elem_ty.spv_id, initializer_id=self.spv.const_null(gep_elem_ty.spv_id))
                    self.ptr_chains[inst.result] = _PtrChain(SC_FUNCTION, lv, gep_elem_ty, ())
                return

            chain = self.ptr_chains[base_ptr_ssa]
            u32_ty = self.lower_type('i32')

            if chain.is_raw_u32_buffer:
                # Compute 32-bit word offset: `prev_word_off + (byte_offset >> 2)`
                cur_woff = (
                    self.spv.emit_result(blk, OP_LOAD, u32_ty.spv_id, chain.word_offset_var)
                    if chain.word_offset_var is not None
                    else (chain.word_offset_id or self.spv.const_u32(0))
                )
                elem_bytes = 1 if parts[0].strip() == 'i8' else max(1, gep_elem_ty.air_bit_width // 8 or gep_elem_ty.byte_size)
                cur_d = gep_elem_ty
                for step_i, idx_part in enumerate(parts[2:]):
                    _, idx_val_str = self._split_type_and_value(idx_part)
                    if step_i == 0:
                        idx_id = self.resolve_value(idx_val_str, u32_ty, blk)
                        if elem_bytes == 4:
                            cur_woff = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, cur_woff, idx_id)
                        elif elem_bytes > 4:
                            words_per = max(1, elem_bytes // 4)
                            scaled = self.spv.emit_result(blk, OP_I_MUL, u32_ty.spv_id, idx_id, self.spv.const_u32(words_per))
                            cur_woff = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, cur_woff, scaled)
                        else:
                            # Byte or i16 offset -> convert bytes to 32-bit word index
                            byte_off = idx_id if elem_bytes == 1 else self.spv.emit_result(blk, OP_I_MUL, u32_ty.spv_id, idx_id, self.spv.const_u32(elem_bytes))
                            w_delta = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_ty.spv_id, byte_off, self.spv.const_u32(2))
                            cur_woff = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, cur_woff, w_delta)
                    else:
                        if cur_d.kind == 'struct' and idx_val_str.lstrip('-').isdigit():
                            f_idx = max(0, min(int(idx_val_str), len(cur_d.members) - 1))
                            w_off = cur_d.member_offsets[f_idx] // 4
                            cur_woff = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, cur_woff, self.spv.const_u32(w_off))
                            cur_d = cur_d.members[f_idx]
                        elif cur_d.kind in ('array', 'vec') and cur_d.elem is not None:
                            idx_id = self.resolve_value(idx_val_str, u32_ty, blk)
                            w_per = max(1, cur_d.elem.byte_size // 4)
                            scaled = self.spv.emit_result(blk, OP_I_MUL, u32_ty.spv_id, idx_id, self.spv.const_u32(w_per))
                            cur_woff = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, cur_woff, scaled)
                            cur_d = cur_d.elem
                woff_var: int | None = None
                if self.use_state_machine_cfg and spv_fn is not None:
                    woff_var = spv_fn.add_local_variable(u32_ty.spv_id, initializer_id=self.spv.const_u32(0))
                    blk.emit_raw(OP_STORE, woff_var, cur_woff)
                self.ptr_chains[inst.result] = _PtrChain(
                    storage_class=SC_STORAGE_BUFFER,
                    base_var_id=chain.base_var_id,
                    cur_desc=u32_ty,
                    indices=chain.indices,
                    is_raw_u32_buffer=True,
                    word_offset_id=None if woff_var is not None else cur_woff,
                    word_offset_var=woff_var,
                )
                return

            new_indices = list(chain.indices)
            new_idx_vars: list[int | None] = list(chain.index_vars) if chain.index_vars else [None] * len(new_indices)
            cur_desc = chain.cur_desc
            is_ssbo_root = chain.storage_class == SC_STORAGE_BUFFER and len(new_indices) == 1
            is_local_root = chain.storage_class != SC_STORAGE_BUFFER and len(new_indices) == 0

            def _append_gep_index(val_str: str) -> None:
                if val_str.lstrip('-').isdigit():
                    new_indices.append(self.spv.const_u32(int(val_str, 0)))
                    new_idx_vars.append(None)
                else:
                    dyn_id = self.resolve_value(val_str, u32_ty, blk)
                    if self.use_state_machine_cfg and spv_fn is not None:
                        ivar = spv_fn.add_local_variable(u32_ty.spv_id, initializer_id=self.spv.const_u32(0))
                        blk.emit_raw(OP_STORE, ivar, dyn_id)
                        new_indices.append(0)
                        new_idx_vars.append(ivar)
                    else:
                        new_indices.append(dyn_id)
                        new_idx_vars.append(None)

            for step_i, idx_part in enumerate(parts[2:]):
                _, idx_val_str = _split_raw_type_and_value(idx_part)
                if is_ssbo_root and step_i == 0:
                    _append_gep_index(idx_val_str)
                elif is_local_root and step_i == 0:
                    if idx_val_str not in ('0', 'zeroinitializer') and cur_desc.kind in ('array', 'vec') and cur_desc.elem is not None:
                        _append_gep_index(idx_val_str)
                        cur_desc = cur_desc.elem
                else:
                    if cur_desc.kind == 'struct':
                        f_idx = int(idx_val_str, 0) if idx_val_str.lstrip('-').isdigit() else 0
                        f_idx = max(0, min(f_idx, len(cur_desc.members) - 1))
                        cur_desc = cur_desc.members[f_idx]
                        new_indices.append(self.spv.const_u32(f_idx))
                        new_idx_vars.append(None)
                    elif cur_desc.kind in ('array', 'vec') and cur_desc.elem is not None:
                        cur_desc = cur_desc.elem
                        _append_gep_index(idx_val_str)

            self.ptr_chains[inst.result] = _PtrChain(
                storage_class=chain.storage_class,
                base_var_id=chain.base_var_id,
                cur_desc=cur_desc,
                indices=tuple(new_indices),
                index_vars=tuple(new_idx_vars),
            )
            return

        if op == 'load':
            body = re.sub(r'^(?:volatile|atomic)\s+', '', txt[4:].strip())
            parts = split_top_level(body, ',')
            val_ty = self.lower_type(parts[0])
            _, ptr_ssa = self._split_type_and_value(parts[1])
            assert inst.result is not None
            if val_ty.kind == 'ptr':
                if ptr_ssa in self.ptr_chains:
                    self.ptr_chains[inst.result] = self.ptr_chains[ptr_ssa]
                if ptr_ssa in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[ptr_ssa]
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = val_ty
                return
            res_id = self._emit_typed_load(blk, ptr_ssa, val_ty)
            self._bind_ssa_def(inst.result, res_id, val_ty, blk)
            return

        if op == 'store':
            body = re.sub(r'^(?:volatile|atomic)\s+', '', txt[5:].strip())
            parts = split_top_level(body, ',')
            val_ty, val_str = self._split_type_and_value(parts[0])
            _, ptr_ssa = self._split_type_and_value(parts[1])
            if val_ty.kind == 'ptr':
                if val_str in self.texture_vars:
                    self.texture_vars[ptr_ssa] = self.texture_vars[val_str]
                return
            val_id = self.resolve_value(val_str, val_ty, blk)
            self._emit_typed_store(blk, ptr_ssa, val_id, val_ty)
            return

        if op == 'atomicrmw':
            # `atomicrmw [volatile] <binop> ptr addrspace(N) %p, <Ty> %v <ordering>`
            body = re.sub(r'^volatile\s+', '', txt[9:].strip())
            rmw_op, rest = body.split(None, 1)
            parts = split_top_level(rest, ',')
            _, ptr_ssa = self._split_type_and_value(parts[0])
            val_tok = parts[1].strip().rsplit(None, 1)[0]  # strip trailing ordering (`monotonic`, `seq_cst`)
            val_ty, val_str = self._split_type_and_value(val_tok)
            val_id = self.resolve_value(val_str, val_ty, blk)
            res_id = self._emit_atomic_op(blk, rmw_op, ptr_ssa, val_id, val_ty)
            if inst.result is not None:
                self._bind_ssa_def(inst.result, res_id, val_ty, blk)
            return

        if op == 'cmpxchg':
            body = re.sub(r'^(?:weak|volatile|\s)+', '', txt[7:].strip())
            parts = split_top_level(body, ',')
            _, ptr_ssa = self._split_type_and_value(parts[0])
            cmp_ty, cmp_str = self._split_type_and_value(parts[1])
            new_tok = parts[2].strip().split()[0] + ' ' + parts[2].strip().split()[1]
            _, new_str = self._split_type_and_value(new_tok)
            u32_ty = self.lower_type('i32')
            cmp_id = self.resolve_value(cmp_str, u32_ty, blk)
            new_id = self.resolve_value(new_str, u32_ty, blk)
            ac_id, sc = self._materialize_atomic_u32_ptr(blk, ptr_ssa)
            scope = self.spv.const_u32(SCOPE_WORKGROUP if sc == SC_WORKGROUP else SCOPE_DEVICE)
            sem = self.spv.const_u32(MEM_SEMANTICS_NONE)
            old_id = self.spv.emit_result(blk, OP_ATOMIC_COMPARE_EXCHANGE, u32_ty.spv_id, ac_id, scope, sem, sem, new_id, cmp_id)
            if inst.result is not None:
                ok_id = self.spv.emit_result(blk, OP_I_EQUAL, self.spv.type_bool(), old_id, cmp_id)
                ret_st = self.lower_type(f'{{ {parts[1].split()[0]}, i1 }}')
                pair_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_st.spv_id, old_id, ok_id)
                self._bind_ssa_def(inst.result, pair_id, ret_st, blk)
            return

        if op == 'call':
            self._lower_call(inst, blk)
            return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR instruction opcode {op!r}: {txt!r}')

    # -- Memory Load / Store / Composite Helpers ----------------------------

    def _emit_composite_select(
        self,
        blk: SPIRVBasicBlockBuilder,
        cond_id: int,
        t_id: int,
        f_id: int,
        ty: _TypeDesc,
    ) -> int:
        if ty.kind == 'struct':
            fields: list[int] = []
            for idx, m in enumerate(ty.members):
                tm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m.spv_id, t_id, idx)
                fm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m.spv_id, f_id, idx)
                fields.append(self._emit_composite_select(blk, cond_id, tm, fm, m))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty.spv_id, *fields)
        if ty.kind == 'array' and ty.elem is not None:
            elems: list[int] = []
            for idx in range(ty.count):
                te = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ty.elem.spv_id, t_id, idx)
                fe = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ty.elem.spv_id, f_id, idx)
                elems.append(self._emit_composite_select(blk, cond_id, te, fe, ty.elem))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty.spv_id, *elems)
        if ty.kind == 'vec':
            vb = self.spv.type_vector(self.spv.type_bool(), ty.count)
            vc = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vb, *([cond_id] * ty.count))
            return self.spv.emit_result(blk, OP_SELECT, ty.spv_id, vc, t_id, f_id)
        return self.spv.emit_result(blk, OP_SELECT, ty.spv_id, cond_id, t_id, f_id)

    def _resolve_chain_indices(self, blk: SPIRVBasicBlockBuilder, chain: _PtrChain) -> list[int]:
        u32_id = self.spv.type_int(32, 0)
        resolved: list[int] = []
        for idx, raw_id in enumerate(chain.indices):
            ivar = chain.index_vars[idx] if idx < len(chain.index_vars) else None
            if ivar is not None:
                resolved.append(self.spv.emit_result(blk, OP_LOAD, u32_id, ivar))
            else:
                resolved.append(raw_id)
        return resolved

    def _load_raw_u32_word(self, blk: SPIRVBasicBlockBuilder, chain: _PtrChain, word_delta: int) -> int:
        u32_id = self.spv.type_int(32, 0)
        base_woff = (
            self.spv.emit_result(blk, OP_LOAD, u32_id, chain.word_offset_var)
            if chain.word_offset_var is not None
            else (chain.word_offset_id or self.spv.const_u32(0))
        )
        w_idx = base_woff if word_delta == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_id, base_woff, self.spv.const_u32(word_delta))
        ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_id)
        ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, chain.base_var_id, self.spv.const_u32(0), w_idx)
        return self.spv.emit_result(blk, OP_LOAD, u32_id, ac)

    def _reconstruct_from_u32_words(self, blk: SPIRVBasicBlockBuilder, chain: _PtrChain, target_ty: _TypeDesc, base_delta: int = 0) -> int:
        if target_ty.kind == 'int':
            return self._load_raw_u32_word(blk, chain, base_delta)
        if target_ty.kind == 'bool':
            w = self._load_raw_u32_word(blk, chain, base_delta)
            return self.spv.emit_result(blk, OP_I_NOT_EQUAL, target_ty.spv_id, w, self.spv.const_u32(0))
        if target_ty.kind == 'float':
            w = self._load_raw_u32_word(blk, chain, base_delta)
            if target_ty.air_bit_width == 16:
                v2f = self.lower_type('<2 x float>')
                up = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f.spv_id, w)
                return self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, target_ty.spv_id, up, 0)
            return self.spv.emit_result(blk, OP_BITCAST, target_ty.spv_id, w)
        if target_ty.kind == 'vec' and target_ty.elem is not None:
            if target_ty.elem.kind == 'float' and target_ty.elem.air_bit_width == 16:
                # Packed `half2` / `half3` / `half4` in raw buffer memory!
                v2f = self.lower_type('<2 x float>')
                w0 = self._load_raw_u32_word(blk, chain, base_delta)
                lo = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f.spv_id, w0)
                if target_ty.count == 2:
                    return lo
                w1 = self._load_raw_u32_word(blk, chain, base_delta + 1)
                hi = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f.spv_id, w1)
                if target_ty.count == 3:
                    return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, target_ty.spv_id, lo, hi, 0, 1, 2)
                return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, target_ty.spv_id, lo, hi, 0, 1, 2, 3)
            comps = [self._reconstruct_from_u32_words(blk, chain, target_ty.elem, base_delta + i) for i in range(target_ty.count)]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, target_ty.spv_id, *comps)
        if target_ty.kind == 'array' and target_ty.elem is not None:
            step = max(1, target_ty.elem.byte_size // 4)
            elems = [self._reconstruct_from_u32_words(blk, chain, target_ty.elem, base_delta + i * step) for i in range(target_ty.count)]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, target_ty.spv_id, *elems)
        if target_ty.kind == 'struct':
            fields = [
                self._reconstruct_from_u32_words(blk, chain, m, base_delta + (target_ty.member_offsets[idx] // 4))
                for idx, m in enumerate(target_ty.members)
            ]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, target_ty.spv_id, *fields)
        return self.spv.const_null(target_ty.spv_id)

    def _emit_typed_load(self, blk: SPIRVBasicBlockBuilder, ptr_ssa: str, target_ty: _TypeDesc) -> int:
        if ptr_ssa not in self.ptr_chains:
            return self.spv.const_null(target_ty.spv_id)
        chain = self.ptr_chains[ptr_ssa]
        if chain.is_raw_u32_buffer:
            return self._reconstruct_from_u32_words(blk, chain, target_ty, 0)

        effective_indices = self._resolve_chain_indices(blk, chain)
        cur_desc = chain.cur_desc
        if chain.storage_class == SC_STORAGE_BUFFER and len(effective_indices) == 1:
            effective_indices.append(self.spv.const_u32(0))
        while cur_desc.spv_id != target_ty.spv_id:
            if cur_desc.kind == 'struct' and cur_desc.members:
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.members[0]
            elif cur_desc.kind == 'array' and cur_desc.elem is not None and target_ty.kind != 'array':
                # Distinguish `<2 x float>` loaded from `[2 x float]` vs scalar `float` loaded from `[N x float]`
                if target_ty.kind == 'vec' and cur_desc.count >= target_ty.count and cur_desc.elem.spv_id == (target_ty.elem.spv_id if target_ty.elem else 0):
                    break
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.elem
            else:
                break

        if not effective_indices:
            loaded = self.spv.emit_result(blk, OP_LOAD, cur_desc.spv_id, chain.base_var_id)
        else:
            ptr_ty_id = self.spv.type_pointer(chain.storage_class, cur_desc.spv_id)
            ac_id = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty_id, chain.base_var_id, *effective_indices)
            loaded = self.spv.emit_result(blk, OP_LOAD, cur_desc.spv_id, ac_id)
        return self._coerce_value(blk, loaded, cur_desc, target_ty)

    def _emit_typed_store(self, blk: SPIRVBasicBlockBuilder, ptr_ssa: str, val_id: int, val_ty: _TypeDesc) -> None:
        if ptr_ssa not in self.ptr_chains:
            return
        chain = self.ptr_chains[ptr_ssa]
        if chain.is_raw_u32_buffer:
            u32_ty = self.lower_type('i32')
            ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_ty.spv_id)
            base_woff = (
                self.spv.emit_result(blk, OP_LOAD, u32_ty.spv_id, chain.word_offset_var)
                if chain.word_offset_var is not None
                else (chain.word_offset_id or self.spv.const_u32(0))
            )
            if val_ty.kind in ('int', 'float', 'bool'):
                w = self._coerce_value(blk, val_id, val_ty, u32_ty)
                ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, chain.base_var_id, self.spv.const_u32(0), base_woff)
                blk.emit_raw(OP_STORE, ac, w)
            elif val_ty.kind == 'vec' and val_ty.elem is not None:
                for ci in range(val_ty.count):
                    ce = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, val_ty.elem.spv_id, val_id, ci)
                    w = self._coerce_value(blk, ce, val_ty.elem, u32_ty)
                    w_idx = base_woff if ci == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, base_woff, self.spv.const_u32(ci))
                    ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, chain.base_var_id, self.spv.const_u32(0), w_idx)
                    blk.emit_raw(OP_STORE, ac, w)
            return

        effective_indices = self._resolve_chain_indices(blk, chain)
        cur_desc = chain.cur_desc
        if chain.storage_class == SC_STORAGE_BUFFER and len(effective_indices) == 1:
            effective_indices.append(self.spv.const_u32(0))
        while cur_desc.spv_id != val_ty.spv_id:
            if cur_desc.kind == 'struct' and cur_desc.members:
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.members[0]
            elif cur_desc.kind == 'array' and cur_desc.elem is not None and val_ty.kind != 'array':
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.elem
            else:
                break

        coerced_val = self._coerce_value(blk, val_id, val_ty, cur_desc)
        if not effective_indices:
            blk.emit_raw(OP_STORE, chain.base_var_id, coerced_val)
        else:
            ptr_ty_id = self.spv.type_pointer(chain.storage_class, cur_desc.spv_id)
            ac_id = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty_id, chain.base_var_id, *effective_indices)
            blk.emit_raw(OP_STORE, ac_id, coerced_val)

    def _materialize_atomic_u32_ptr(self, blk: SPIRVBasicBlockBuilder, ptr_ssa: str) -> tuple[int, int]:
        u32_ty = self.lower_type('i32')
        if ptr_ssa not in self.ptr_chains:
            raise UnsupportedAIRFeatureError(f'Atomic operation on untracked pointer {ptr_ssa!r}')
        chain = self.ptr_chains[ptr_ssa]
        if chain.is_raw_u32_buffer:
            ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_ty.spv_id)
            woff = (
                self.spv.emit_result(blk, OP_LOAD, u32_ty.spv_id, chain.word_offset_var)
                if chain.word_offset_var is not None
                else (chain.word_offset_id or self.spv.const_u32(0))
            )
            ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, chain.base_var_id, self.spv.const_u32(0), woff)
            return ac, SC_STORAGE_BUFFER

        effective_indices = self._resolve_chain_indices(blk, chain)
        cur_desc = chain.cur_desc
        if chain.storage_class == SC_STORAGE_BUFFER and len(effective_indices) == 1:
            effective_indices.append(self.spv.const_u32(0))
        while cur_desc.kind in ('struct', 'array'):
            effective_indices.append(self.spv.const_u32(0))
            cur_desc = cur_desc.members[0] if cur_desc.kind == 'struct' else (cur_desc.elem or u32_ty)

        ptr_ty = self.spv.type_pointer(chain.storage_class, cur_desc.spv_id)
        if not effective_indices:
            return chain.base_var_id, chain.storage_class
        return self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, chain.base_var_id, *effective_indices), chain.storage_class

    def _emit_atomic_op(
        self,
        blk: SPIRVBasicBlockBuilder,
        atomic_kind: str,
        ptr_ssa: str,
        val_id: int,
        val_ty: _TypeDesc,
    ) -> int:
        u32_ty = self.lower_type('i32')
        ac_id, sc = self._materialize_atomic_u32_ptr(blk, ptr_ssa)
        scope = self.spv.const_u32(SCOPE_WORKGROUP if sc == SC_WORKGROUP else SCOPE_DEVICE)
        sem = self.spv.const_u32(MEM_SEMANTICS_NONE)

        if atomic_kind == 'load':
            raw = self.spv.emit_result(blk, OP_ATOMIC_LOAD, u32_ty.spv_id, ac_id, scope, sem)
            return self._coerce_value(blk, raw, u32_ty, val_ty)
        u_val = self._coerce_value(blk, val_id, val_ty, u32_ty)
        if atomic_kind == 'store':
            blk.emit_raw(OP_ATOMIC_STORE, ac_id, scope, sem, u_val)
            return 0

        if atomic_kind in ('min.s', 'max.s', 'min', 'max'):
            s32_id = self.spv.type_int(32, 1)
            s_val = self.spv.emit_result(blk, OP_BITCAST, s32_id, u_val)
            # Re-bitcast pointer or use unsigned min/max fallback if pointee is u32:
            # SPIR-V requires OpAtomicSMin/SMax Result Type sign to match pointer pointee sign (`u32`).
            # Since pointee is u32, OpAtomicUMin/UMax satisfies spirv-val cleanly!
            spv_aop = OP_ATOMIC_U_MIN if 'min' in atomic_kind else OP_ATOMIC_U_MAX
            _ = s_val
            raw = self.spv.emit_result(blk, spv_aop, u32_ty.spv_id, ac_id, scope, sem, u_val)
            return self._coerce_value(blk, raw, u32_ty, val_ty)

        op_map = {
            'add': OP_ATOMIC_I_ADD,
            'sub': OP_ATOMIC_I_SUB,
            'xchg': OP_ATOMIC_EXCHANGE,
            'and': OP_ATOMIC_AND,
            'or': OP_ATOMIC_OR,
            'xor': OP_ATOMIC_XOR,
            'umin': OP_ATOMIC_U_MIN,
            'umax': OP_ATOMIC_U_MAX,
            'min.u': OP_ATOMIC_U_MIN,
            'max.u': OP_ATOMIC_U_MAX,
        }
        spv_aop = op_map.get(atomic_kind, OP_ATOMIC_EXCHANGE)
        raw = self.spv.emit_result(blk, spv_aop, u32_ty.spv_id, ac_id, scope, sem, u_val)
        return self._coerce_value(blk, raw, u32_ty, val_ty)

    def _signed_equiv(self, ty: _TypeDesc) -> int:
        s32 = self.spv.type_int(32, 1)
        if ty.kind == 'vec':
            return self.spv.type_vector(s32, ty.count)
        return s32

    def _get_or_fallback_texture(self, tex_ssa: str, *, need_storage: bool = False, dim: int = DIM_2D, arrayed: int = 0) -> _TexInfo:
        if tex_ssa in self.texture_vars:
            tinfo = self.texture_vars[tex_ssa]
            if not (need_storage and tinfo.sampled != 2):
                return tinfo
        idx = self._next_fallback_tex_idx
        self._next_fallback_tex_idx += 1
        tinfo = self._alloc_texture_binding(
            f'fallback_tex_{idx}',
            idx,
            dim=dim,
            arrayed=arrayed,
            sampled=2 if need_storage else 1,
            access='read_write' if need_storage else 'sample',
        )
        self.texture_vars[tex_ssa] = tinfo
        return tinfo

    def _build_tex_coord(
        self,
        blk: SPIRVBasicBlockBuilder,
        coord_id: int,
        coord_ty: _TypeDesc,
        tinfo: _TexInfo,
        layer_arg: tuple[_TypeDesc, str] | None = None,
        *,
        is_float_coord: bool = True,
    ) -> int:
        needed_lanes = {DIM_1D: 1, DIM_2D: 2, DIM_3D: 3, DIM_CUBE: 3, DIM_BUFFER: 1}.get(tinfo.dim, 2) + (1 if tinfo.arrayed else 0)
        comp_ty = self.lower_type('float' if is_float_coord else 'i32')

        # Extract base coordinate lanes
        lanes: list[int] = []
        if coord_ty.kind == 'vec' and coord_ty.elem is not None:
            for i in range(coord_ty.count):
                c = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, coord_ty.elem.spv_id, coord_id, i)
                if is_float_coord and coord_ty.elem.kind == 'int':
                    c = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, comp_ty.spv_id, c)
                elif not is_float_coord and coord_ty.elem.kind == 'float':
                    c = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, comp_ty.spv_id, c)
                lanes.append(c)
        else:
            c = coord_id
            if is_float_coord and coord_ty.kind == 'int':
                c = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, comp_ty.spv_id, c)
            elif not is_float_coord and coord_ty.kind == 'float':
                c = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, comp_ty.spv_id, c)
            lanes.append(c)

        if tinfo.arrayed and layer_arg is not None and len(lanes) < needed_lanes:
            l_ty, l_str = layer_arg
            l_id = self.resolve_value(l_str, l_ty, blk)
            if is_float_coord and l_ty.kind == 'int':
                l_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, comp_ty.spv_id, l_id)
            elif not is_float_coord and l_ty.kind == 'float':
                l_id = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, comp_ty.spv_id, l_id)
            lanes.append(l_id)

        while len(lanes) < needed_lanes:
            lanes.append(self.spv.const_null(comp_ty.spv_id))
        lanes = lanes[:needed_lanes]

        if needed_lanes == 1:
            return lanes[0]
        vec_spv = self.spv.type_vector(comp_ty.spv_id, needed_lanes)
        return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vec_spv, *lanes)

    def _package_tex_return(
        self,
        blk: SPIRVBasicBlockBuilder,
        texel_v4f: int,
        ret_ty: _TypeDesc,
    ) -> int:
        v4f_ty = self.lower_type('<4 x float>')
        if ret_ty.kind == 'struct' and ret_ty.members:
            m0 = ret_ty.members[0]
            converted0 = self._coerce_value(blk, texel_v4f, v4f_ty, m0)
            fields = [converted0] + [self.spv.const_null(m.spv_id) for m in ret_ty.members[1:]]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, *fields)
        if ret_ty.kind == 'float':
            return self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ret_ty.spv_id, texel_v4f, 0)
        if ret_ty.kind == 'int':
            c0 = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_float(32), texel_v4f, 0)
            return self.spv.emit_result(blk, OP_BITCAST, ret_ty.spv_id, c0)
        return self._coerce_value(blk, texel_v4f, v4f_ty, ret_ty)

    # -- Intrinsic & LLVM Call Lowering -------------------------------------

    def _lower_call(self, inst: AIRInstruction, blk: SPIRVBasicBlockBuilder) -> None:
        m_call = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\((.*)\)', inst.text)
        if not m_call:
            raise UnsupportedAIRFeatureError(f'Malformed AIR call instruction: {inst.text!r}')
        callee = _decode_llvm_escaped_name(m_call.group(1) or m_call.group(2))
        args_raw = split_top_level(m_call.group(3), ',') if m_call.group(3).strip() else []

        ret_prefix = inst.text[:m_call.start()].strip()
        ret_prefix = re.sub(r'^call\s+', '', ret_prefix)
        while True:
            s2 = re.sub(
                r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|signext|zeroext|noalias)\s+',
                '',
                ret_prefix,
            )
            if s2 == ret_prefix:
                break
            ret_prefix = s2

        # 1. Optimizer hints & memory intrinsics
        if callee.startswith(('llvm.lifetime.', 'llvm.assume', 'llvm.experimental.noalias', 'llvm.dbg.', 'air.noop')):
            return

        if callee.startswith('llvm.memcpy.'):
            if len(args_raw) >= 2:
                _, dst_p = self._split_type_and_value(args_raw[0])
                _, src_p = self._split_type_and_value(args_raw[1])
                if dst_p in self.ptr_chains and src_p in self.ptr_chains:
                    dst_c = self.ptr_chains[dst_p]
                    val = self._emit_typed_load(blk, src_p, dst_c.cur_desc)
                    self._emit_typed_store(blk, dst_p, val, dst_c.cur_desc)
            return

        if callee.startswith('llvm.memset.'):
            if args_raw:
                _, dst_p = self._split_type_and_value(args_raw[0])
                if dst_p in self.ptr_chains:
                    dst_c = self.ptr_chains[dst_p]
                    self._emit_typed_store(blk, dst_p, self.spv.const_null(dst_c.cur_desc.spv_id), dst_c.cur_desc)
            return

        # 2. Fragment discard & barriers
        if callee == 'air.discard_fragment':
            if self.stage == 'fragment':
                blk.emit_raw(OP_KILL, is_terminator=True)
            return

        if callee in ('air.wg.barrier', 'air.simdgroup.barrier'):
            exec_scope = self.spv.const_u32(SCOPE_WORKGROUP if 'wg' in callee else SCOPE_SUBGROUP)
            mem_scope = self.spv.const_u32(SCOPE_WORKGROUP)
            sem = self.spv.const_u32(MEM_SEMANTICS_ACQUIRE_RELEASE | MEM_SEMANTICS_WORKGROUP_MEMORY)
            blk.emit_raw(OP_CONTROL_BARRIER, exec_scope, mem_scope, sem)
            return

        if callee == 'air.fence':
            blk.emit_raw(
                OP_MEMORY_BARRIER,
                self.spv.const_u32(SCOPE_DEVICE),
                self.spv.const_u32(MEM_SEMANTICS_ACQUIRE_RELEASE | MEM_SEMANTICS_UNIFORM_MEMORY | MEM_SEMANTICS_IMAGE_MEMORY),
            )
            return

        # 3. Function-constant & texture-null predicates
        if callee.startswith('air.is_function_constant_defined'):
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self.resolve_value('false', ret_ty, blk), ret_ty, blk)
            return

        if callee.startswith('air.normalize_function_constant_predicate.'):
            src_ty, src_str = self._split_type_and_value(args_raw[0])
            ret_ty = self.lower_type(ret_prefix)
            src_id = self.resolve_value(src_str, src_ty, blk)
            ne_b = self.spv.emit_result(blk, OP_I_NOT_EQUAL, self.spv.type_bool(), src_id, self.spv.const_u32(0))
            res_id = self._coerce_value(blk, ne_b, self.lower_type('i1'), ret_ty)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, ret_ty, blk)
            return

        if callee.startswith(('air.is_null_texture_', 'air.is_null_sampler')):
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self.resolve_value('false', ret_ty, blk), ret_ty, blk)
            return

        if callee.startswith('air.get_null_texture_'):
            dim = DIM_CUBE if 'cube' in callee else (DIM_3D if '3d' in callee else (DIM_1D if '1d' in callee else DIM_2D))
            arr = 1 if 'array' in callee else 0
            if inst.result is not None:
                tinfo = self._get_or_fallback_texture(inst.result, need_storage=False, dim=dim, arrayed=arr)
                self.texture_vars[inst.result] = tinfo
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = self.lower_type('ptr')
            return

        if callee.startswith('air.get_read_sampler'):
            if inst.result is not None:
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = self.lower_type('ptr')
            return

        # 4. Atomic buffer / threadgroup intrinsics (`@air.atomic.global.*`, `@air.atomic.local.*`)
        if callee.startswith(('air.atomic.global.', 'air.atomic.local.')):
            tail = callee.split('.', 3)[3]  # e.g. `add.s.i32`, `xchg.f.f32`, `load.i32`, `store.i32`, `cmpxchg.weak.i32`
            _, ptr_ssa = self._split_type_and_value(args_raw[0])
            if tail.startswith('cmpxchg'):
                u32_ty = self.lower_type('i32')
                # `@air.atomic.global.cmpxchg.weak.i32(ptr %addr, ptr %expected_ptr, i32 %desired, ...)`
                if len(args_raw) >= 3 and args_raw[1].strip().startswith('ptr'):
                    _, exp_ptr = self._split_type_and_value(args_raw[1])
                    des_ty, des_str = self._split_type_and_value(args_raw[2])
                    cmp_id = self._emit_typed_load(blk, exp_ptr, u32_ty)
                    new_id = self._coerce_value(blk, self.resolve_value(des_str, des_ty, blk), des_ty, u32_ty)
                    ac_id, sc = self._materialize_atomic_u32_ptr(blk, ptr_ssa)
                    scope = self.spv.const_u32(SCOPE_WORKGROUP if sc == SC_WORKGROUP else SCOPE_DEVICE)
                    sem = self.spv.const_u32(MEM_SEMANTICS_NONE)
                    old_id = self.spv.emit_result(blk, OP_ATOMIC_COMPARE_EXCHANGE, u32_ty.spv_id, ac_id, scope, sem, sem, new_id, cmp_id)
                    self._emit_typed_store(blk, exp_ptr, old_id, u32_ty)
                    ok_id = self.spv.emit_result(blk, OP_I_EQUAL, self.spv.type_bool(), old_id, cmp_id)
                    if inst.result is not None:
                        ret_ty = self.lower_type(ret_prefix)
                        self._bind_ssa_def(inst.result, self._coerce_value(blk, ok_id, self.lower_type('i1'), ret_ty), ret_ty, blk)
                    return
            if tail.startswith('load'):
                ret_ty = self.lower_type(ret_prefix)
                res_id = self._emit_atomic_op(blk, 'load', ptr_ssa, 0, ret_ty)
                if inst.result is not None:
                    self._bind_ssa_def(inst.result, res_id, ret_ty, blk)
                return
            if tail.startswith('store'):
                v_ty, v_str = self._split_type_and_value(args_raw[1])
                self._emit_atomic_op(blk, 'store', ptr_ssa, self.resolve_value(v_str, v_ty, blk), v_ty)
                return
            v_ty, v_str = self._split_type_and_value(args_raw[1])
            akind = '.'.join(tail.split('.')[:2]) if tail.startswith(('min.', 'max.')) else tail.split('.')[0]
            res_id = self._emit_atomic_op(blk, akind, ptr_ssa, self.resolve_value(v_str, v_ty, blk), v_ty)
            if inst.result is not None:
                ret_ty = self.lower_type(ret_prefix)
                self._bind_ssa_def(inst.result, self._coerce_value(blk, res_id, v_ty, ret_ty), ret_ty, blk)
            return

        # 5. Texture Sample / Gather / Read / Write / Query Intrinsics
        if callee.startswith(('air.sample_texture_', 'air.sample_depth_', 'air.sample_compare_')):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            uv_ty, uv_str = self._split_type_and_value(args_raw[2])
            tinfo = self._get_or_fallback_texture(tex_ssa, need_storage=False)
            layer_arg = self._split_type_and_value(args_raw[3]) if tinfo.arrayed and len(args_raw) > 3 and not args_raw[3].strip().startswith('i1') else None
            uv_id = self.resolve_value(uv_str, uv_ty, blk)
            coord_id = self._build_tex_coord(blk, uv_id, uv_ty, tinfo, layer_arg, is_float_coord=True)

            sampled_img = (
                self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
                if tinfo.sampled == 1
                else 0
            )
            v4f_ty = self.lower_type('<4 x float>')
            if tinfo.sampled != 1:
                # Storage image fallback read
                icoord = self._build_tex_coord(blk, uv_id, uv_ty, tinfo, layer_arg, is_float_coord=False)
                raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
                texel_id = self.spv.emit_result(blk, OP_IMAGE_READ, v4f_ty.spv_id, raw_img, icoord)
            elif tinfo.depth == 1:
                f32_id = self.spv.type_float(32)
                dref_id = self.spv.const_f32(0.5)
                for a in args_raw[3:]:
                    at, av = self._split_type_and_value(a)
                    if at.kind == 'float':
                        dref_id = self.resolve_value(av, at, blk)
                        break
                if self.stage == 'fragment':
                    dval = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_DREF_IMPLICIT_LOD, f32_id, sampled_img, coord_id, dref_id)
                else:
                    dval = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_DREF_EXPLICIT_LOD, f32_id, sampled_img, coord_id, dref_id, IMG_OPERAND_LOD, self.spv.const_f32(0.0))
                z = self.spv.const_f32(0.0)
                texel_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, v4f_ty.spv_id, dval, z, z, self.spv.const_f32(1.0))
            elif 'grad' in callee:
                # Explicit gradient sample (`IMG_OPERAND_GRAD`)
                vec_grads = [self._split_type_and_value(a) for a in args_raw[3:] if self._split_type_and_value(a)[0].kind in ('vec', 'float')]
                if len(vec_grads) >= 2:
                    gx = self.resolve_value(vec_grads[0][1], vec_grads[0][0], blk)
                    gy = self.resolve_value(vec_grads[1][1], vec_grads[1][0], blk)
                    texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_EXPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id, IMG_OPERAND_GRAD, gx, gy)
                else:
                    texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_EXPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id, IMG_OPERAND_LOD, self.spv.const_f32(0.0))
            elif self.stage == 'fragment':
                texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_IMPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id)
            else:
                texel_id = self.spv.emit_result(
                    blk, OP_IMAGE_SAMPLE_EXPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id, IMG_OPERAND_LOD, self.spv.const_f32(0.0)
                )

            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self._package_tex_return(blk, texel_id, ret_ty), ret_ty, blk)
            return

        if callee.startswith(('air.gather_texture_', 'air.gather_depth_', 'air.gather_compare_')):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            uv_ty, uv_str = self._split_type_and_value(args_raw[2])
            tinfo = self._get_or_fallback_texture(tex_ssa, need_storage=False)
            layer_arg = self._split_type_and_value(args_raw[3]) if tinfo.arrayed and len(args_raw) > 3 and not args_raw[3].strip().startswith('i1') else None
            uv_id = self.resolve_value(uv_str, uv_ty, blk)
            coord_id = self._build_tex_coord(blk, uv_id, uv_ty, tinfo, layer_arg, is_float_coord=True)
            sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
            v4f_ty = self.lower_type('<4 x float>')
            # Last integer argument in `@air.gather_texture_*` is component (0..3)
            comp_id = self.spv.const_u32(0)
            if args_raw:
                last_t, last_v = self._split_type_and_value(args_raw[-1])
                if last_t.kind == 'int' and last_v.lstrip('-').isdigit():
                    comp_id = self.spv.const_u32(max(0, min(3, int(last_v))))
            if tinfo.depth == 1:
                texel_id = self.spv.emit_result(blk, OP_IMAGE_DREF_GATHER, v4f_ty.spv_id, sampled_img, coord_id, self.spv.const_f32(0.5))
            else:
                texel_id = self.spv.emit_result(blk, OP_IMAGE_GATHER, v4f_ty.spv_id, sampled_img, coord_id, comp_id)
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self._package_tex_return(blk, texel_id, ret_ty), ret_ty, blk)
            return

        if callee.startswith(('air.read_texture_', 'air.read_depth_')):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            coord_ty, coord_str = self._split_type_and_value(args_raw[1])
            tinfo = self._get_or_fallback_texture(tex_ssa, need_storage=False)
            layer_arg = self._split_type_and_value(args_raw[2]) if tinfo.arrayed and len(args_raw) > 2 else None
            lod_arg_idx = 3 if tinfo.arrayed else 2
            lod_ty, lod_str = self._split_type_and_value(args_raw[lod_arg_idx]) if len(args_raw) > lod_arg_idx else (self.lower_type('i32'), '0')
            coord_raw = self.resolve_value(coord_str, coord_ty, blk)
            coord_id = self._build_tex_coord(blk, coord_raw, coord_ty, tinfo, layer_arg, is_float_coord=False)
            v4f_ty = self.lower_type('<4 x float>')
            if tinfo.sampled == 2:
                raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
                texel_id = self.spv.emit_result(blk, OP_IMAGE_READ, v4f_ty.spv_id, raw_img, coord_id)
            else:
                sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
                raw_img = self.spv.emit_result(blk, OP_IMAGE, tinfo.raw_img_ty, sampled_img)
                if tinfo.dim == DIM_BUFFER or tinfo.ms == 1:
                    texel_id = self.spv.emit_result(blk, OP_IMAGE_FETCH, v4f_ty.spv_id, raw_img, coord_id)
                else:
                    lod_id = self.resolve_value(lod_str, lod_ty, blk)
                    texel_id = self.spv.emit_result(blk, OP_IMAGE_FETCH, v4f_ty.spv_id, raw_img, coord_id, IMG_OPERAND_LOD, lod_id)
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self._package_tex_return(blk, texel_id, ret_ty), ret_ty, blk)
            return

        if callee.startswith('air.write_texture_'):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            coord_ty, coord_str = self._split_type_and_value(args_raw[1])
            tinfo = self._get_or_fallback_texture(tex_ssa, need_storage=True)
            # In `@air.write_texture_2d.v4f32(ptr %tex, <2 x i32> %coord, <4 x float> %color, i32 %lod)`
            # vs `@air.write_texture_2d_array.v4f32(ptr %tex, <2 x i32> %coord, i32 %slice, <4 x float> %color, i32 %lod)`
            if tinfo.arrayed and len(args_raw) >= 4:
                layer_arg = self._split_type_and_value(args_raw[2])
                val_ty, val_str = self._split_type_and_value(args_raw[3])
            else:
                layer_arg = None
                val_ty, val_str = self._split_type_and_value(args_raw[2])
            coord_raw = self.resolve_value(coord_str, coord_ty, blk)
            coord_id = self._build_tex_coord(blk, coord_raw, coord_ty, tinfo, layer_arg, is_float_coord=False)
            raw_val = self.resolve_value(val_str, val_ty, blk)
            v4f_ty = self.lower_type('<4 x float>')
            texel_v4f = self._coerce_value(blk, raw_val, val_ty, v4f_ty)
            raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
            blk.emit_raw(OP_IMAGE_WRITE, raw_img, coord_id, texel_v4f)
            return

        if callee.startswith((
            'air.get_width_', 'air.get_height_', 'air.get_depth_',
            'air.get_array_size_', 'air.get_num_mip_levels_', 'air.get_num_samples_',
        )):
            self.spv.require_capability(CAP_IMAGE_QUERY)
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            tinfo = self._get_or_fallback_texture(tex_ssa, need_storage=False)
            u32_ty = self.lower_type('i32')
            if tinfo.sampled == 2:
                raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
            else:
                sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
                raw_img = self.spv.emit_result(blk, OP_IMAGE, tinfo.raw_img_ty, sampled_img)

            if callee.startswith('air.get_num_mip_levels_'):
                dim_id = self.spv.emit_result(blk, OP_IMAGE_QUERY_LEVELS, u32_ty.spv_id, raw_img) if tinfo.sampled == 1 else self.spv.const_u32(1)
            elif callee.startswith('air.get_num_samples_'):
                dim_id = self.spv.emit_result(blk, OP_IMAGE_QUERY_SAMPLES, u32_ty.spv_id, raw_img) if tinfo.ms == 1 else self.spv.const_u32(1)
            else:
                sz_lanes = {DIM_1D: 1, DIM_2D: 2, DIM_3D: 3, DIM_CUBE: 2, DIM_BUFFER: 1}.get(tinfo.dim, 2) + (1 if tinfo.arrayed else 0)
                sz_ty = u32_ty if sz_lanes == 1 else self.lower_type(f'<{sz_lanes} x i32>')
                if tinfo.sampled == 2 or tinfo.ms == 1 or tinfo.dim == DIM_BUFFER:
                    sz_val = self.spv.emit_result(blk, OP_IMAGE_QUERY_SIZE, sz_ty.spv_id, raw_img)
                else:
                    lod_ty, lod_str = self._split_type_and_value(args_raw[1]) if len(args_raw) > 1 else (u32_ty, '0')
                    lod_id = self.resolve_value(lod_str, lod_ty, blk)
                    sz_val = self.spv.emit_result(blk, OP_IMAGE_QUERY_SIZE_LOD, sz_ty.spv_id, raw_img, lod_id)
                if sz_lanes == 1:
                    dim_id = sz_val
                else:
                    comp = 0
                    if 'height' in callee:
                        comp = min(1, sz_lanes - 1)
                    elif 'depth' in callee or 'array_size' in callee:
                        comp = sz_lanes - 1
                    dim_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, u32_ty.spv_id, sz_val, comp)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, dim_id, u32_ty, blk)
            return

        # 6. Numeric & Type Conversion Intrinsics (`@air.convert.*`)
        if callee.startswith('air.convert.'):
            src_ty, src_str = self._split_type_and_value(args_raw[0])
            dst_ty = self.lower_type(ret_prefix)
            src_id = self.resolve_value(src_str, src_ty, blk)
            src_scalar = src_ty.elem.kind if src_ty.kind == 'vec' and src_ty.elem is not None else src_ty.kind
            dst_scalar = dst_ty.elem.kind if dst_ty.kind == 'vec' and dst_ty.elem is not None else dst_ty.kind
            if src_scalar == 'int' and dst_scalar == 'float':
                res_id = self._emit_cast(blk, 'sitofp' if '.s.' in callee else 'uitofp', src_id, src_ty, dst_ty)
            elif src_scalar == 'float' and dst_scalar == 'int':
                res_id = self._emit_cast(blk, 'fptosi' if callee.startswith('air.convert.s.') else 'fptoui', src_id, src_ty, dst_ty)
            elif src_scalar == 'int' and dst_scalar == 'int':
                res_id = self._emit_cast(blk, 'sext' if ('.s.' in callee and dst_ty.air_bit_width > src_ty.air_bit_width) else 'zext', src_id, src_ty, dst_ty)
            else:
                res_id = self._coerce_value(blk, src_id, src_ty, dst_ty)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # 7. Derivative Intrinsics (`@air.dfdx.*`, `@air.dfdy.*`, `@air.fwidth.*`)
        deriv_map = (
            (('air.dfdx_fine.',), OP_DPDX_FINE),
            (('air.dfdy_fine.',), OP_DPDY_FINE),
            (('air.fwidth_fine.',), OP_FWIDTH_FINE),
            (('air.dfdx_coarse.',), OP_DPDX_COARSE),
            (('air.dfdy_coarse.',), OP_DPDY_COARSE),
            (('air.fwidth_coarse.',), OP_FWIDTH_COARSE),
            (('air.dfdx.',), OP_DPDX),
            (('air.dfdy.',), OP_DPDY),
            (('air.fwidth.',), OP_FWIDTH),
        )
        for prefixes, d_op in deriv_map:
            if callee.startswith(prefixes):
                if 'fine' in callee or 'coarse' in callee:
                    self.spv.require_capability(CAP_DERIVATIVE_CONTROL)
                dst_ty = self.lower_type(ret_prefix)
                a_ty, a_str = self._split_type_and_value(args_raw[0])
                a_id = self.resolve_value(a_str, a_ty, blk)
                res_id = self.spv.emit_result(blk, d_op, dst_ty.spv_id, a_id) if self.stage == 'fragment' else self.spv.const_null(dst_ty.spv_id)
                assert inst.result is not None
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
                return

        # 8. Relational, Predicate, & Bitwise Intrinsics
        if callee.startswith(('air.all.', 'air.any.')):
            a_ty, a_str = self._split_type_and_value(args_raw[0])
            a_id = self.resolve_value(a_str, a_ty, blk)
            b_ty = self.lower_type('i1')
            if a_ty.kind == 'vec':
                if a_ty.elem and a_ty.elem.kind != 'bool':
                    vb = self.spv.type_vector(b_ty.spv_id, a_ty.count)
                    a_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, vb, a_id, self.spv.const_null(a_ty.spv_id))
                res_b = self.spv.emit_result(blk, OP_ALL if callee.startswith('air.all.') else OP_ANY, b_ty.spv_id, a_id)
            else:
                res_b = a_id if a_ty.kind == 'bool' else self.spv.emit_result(blk, OP_I_NOT_EQUAL, b_ty.spv_id, a_id, self.spv.const_u32(0))
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self._coerce_value(blk, res_b, b_ty, ret_ty), ret_ty, blk)
            return

        if callee.startswith(('air.isnan.', 'llvm.isnan.', 'air.isinf.', 'llvm.isinf.', 'air.isfinite.')):
            a_ty, a_str = self._split_type_and_value(args_raw[0])
            a_id = self.resolve_value(a_str, a_ty, blk)
            b_ty = self.lower_type('i1')
            pred_ty = _TypeDesc('vec', self.spv.type_vector(b_ty.spv_id, a_ty.count), elem=b_ty, count=a_ty.count) if a_ty.kind == 'vec' else b_ty
            if 'isnan' in callee:
                res_b = self.spv.emit_result(blk, OP_IS_NAN, pred_ty.spv_id, a_id)
            elif 'isinf' in callee:
                res_b = self.spv.emit_result(blk, OP_IS_INF, pred_ty.spv_id, a_id)
            else:
                n1 = self.spv.emit_result(blk, OP_IS_NAN, pred_ty.spv_id, a_id)
                n2 = self.spv.emit_result(blk, OP_IS_INF, pred_ty.spv_id, a_id)
                bad = self.spv.emit_result(blk, OP_LOGICAL_OR, pred_ty.spv_id, n1, n2)
                res_b = self.spv.emit_result(blk, OP_LOGICAL_NOT, pred_ty.spv_id, bad)
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self._coerce_value(blk, res_b, pred_ty, ret_ty), ret_ty, blk)
            return

        if callee.startswith('air.select.'):
            # `@air.select.<ty>(<ty> %false_val, <ty> %true_val, <cond_ty> %cond)` (Metal select(a, b, c) == c ? b : a)
            f_ty, f_s = self._split_type_and_value(args_raw[0])
            t_ty, t_s = self._split_type_and_value(args_raw[1])
            c_ty, c_s = self._split_type_and_value(args_raw[2])
            f_id = self.resolve_value(f_s, f_ty, blk)
            t_id = self.resolve_value(t_s, t_ty, blk)
            c_id = self.resolve_value(c_s, c_ty, blk)
            b_ty = self.lower_type('i1')
            if c_ty.kind == 'vec':
                if c_ty.elem and c_ty.elem.kind != 'bool':
                    vb = self.spv.type_vector(b_ty.spv_id, c_ty.count)
                    c_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, vb, c_id, self.spv.const_null(c_ty.spv_id))
            else:
                if c_ty.kind != 'bool':
                    c_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, b_ty.spv_id, c_id, self.spv.const_u32(0))
                if f_ty.kind == 'vec':
                    vb = self.spv.type_vector(b_ty.spv_id, f_ty.count)
                    c_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vb, *([c_id] * f_ty.count))
            res_id = self.spv.emit_result(blk, OP_SELECT, f_ty.spv_id, c_id, t_id, f_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, f_ty, blk)
            return

        # 9. Sincos, Frexp, Modf, Dot, Saturate, FMA, Pack/Unpack
        if callee.startswith(('air.fast_sincos.', 'air.sincos.')):
            # `@air.fast_sincos.f32(float %x, ptr %cos_out)` -> returns sin(x), stores cos(x) to `%cos_out`!
            dst_ty = self.lower_type(ret_prefix)
            x_ty, x_s = self._split_type_and_value(args_raw[0])
            x_id = self.resolve_value(x_s, x_ty, blk)
            sin_id = self.spv.emit_glsl(blk, GLSL_SIN, x_ty.spv_id, x_id)
            cos_id = self.spv.emit_glsl(blk, GLSL_COS, x_ty.spv_id, x_id)
            if len(args_raw) > 1 and args_raw[1].strip().startswith('ptr'):
                _, cos_ptr = self._split_type_and_value(args_raw[1])
                self._emit_typed_store(blk, cos_ptr, cos_id, x_ty)
            if dst_ty.kind == 'struct' and len(dst_ty.members) >= 2:
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, sin_id, cos_id)
            else:
                res_id = sin_id
            if inst.result is not None:
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.frexp.', 'llvm.frexp.', 'air.modf.')):
            dst_ty = self.lower_type(ret_prefix)
            x_ty, x_s = self._split_type_and_value(args_raw[0])
            x_id = self.resolve_value(x_s, x_ty, blk)
            glsl_op = GLSL_MODF_STRUCT if 'modf' in callee else GLSL_FREXP_STRUCT
            if dst_ty.kind == 'struct':
                res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, x_id)
            else:
                res_id = x_id
            if inst.result is not None:
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.dot.', 'llvm.FMulAdd.', 'llvm.fmuladd.', 'air.saturate.', 'air.fast_saturate.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw]
            arg_ids = [self.resolve_value(s, t, blk) for t, s in parsed_args]
            if callee.startswith('air.dot.'):
                if parsed_args[0][0].kind == 'float':
                    res_id = self.spv.emit_result(blk, OP_F_MUL, dst_ty.spv_id, arg_ids[0], arg_ids[1])
                else:
                    res_id = self.spv.emit_result(blk, OP_DOT, dst_ty.spv_id, arg_ids[0], arg_ids[1])
            elif 'saturate' in callee:
                arg_ty = parsed_args[0][0]
                z = self.spv.const_null(arg_ty.spv_id)
                one = (
                    self.spv.const_composite(arg_ty.spv_id, [self.spv.const_f32(1.0)] * arg_ty.count)
                    if arg_ty.kind == 'vec'
                    else self.spv.const_f32(1.0)
                )
                res_id = self.spv.emit_glsl(blk, GLSL_FCLAMP, dst_ty.spv_id, arg_ids[0], z, one)
            else:
                res_id = self.spv.emit_glsl(blk, GLSL_FMA, dst_ty.spv_id, *arg_ids)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.fmod.', 'air.fast_fmod.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw]
            arg_ids = [self.resolve_value(s, t, blk) for t, s in parsed_args]
            res_id = self.spv.emit_result(blk, OP_F_REM, dst_ty.spv_id, arg_ids[0], arg_ids[1])
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith((
            'air.fmax3.', 'air.fast_fmax3.',
            'air.fmin3.', 'air.fast_fmin3.',
            'air.fmed3.', 'air.fast_fmed3.',
        )):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw[:3]]
            a_id, b_id, c_id = [self.resolve_value(s, dst_ty, blk) for _t, s in parsed_args]
            if 'fmax3' in callee:
                ab = self.spv.emit_glsl(blk, GLSL_FMAX, dst_ty.spv_id, a_id, b_id)
                res_id = self.spv.emit_glsl(blk, GLSL_FMAX, dst_ty.spv_id, ab, c_id)
            elif 'fmin3' in callee:
                ab = self.spv.emit_glsl(blk, GLSL_FMIN, dst_ty.spv_id, a_id, b_id)
                res_id = self.spv.emit_glsl(blk, GLSL_FMIN, dst_ty.spv_id, ab, c_id)
            else:
                mn_ab = self.spv.emit_glsl(blk, GLSL_FMIN, dst_ty.spv_id, a_id, b_id)
                mx_ab = self.spv.emit_glsl(blk, GLSL_FMAX, dst_ty.spv_id, a_id, b_id)
                mn_mxc = self.spv.emit_glsl(blk, GLSL_FMIN, dst_ty.spv_id, mx_ab, c_id)
                res_id = self.spv.emit_glsl(blk, GLSL_FMAX, dst_ty.spv_id, mn_ab, mn_mxc)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith((
            'air.cospi.', 'air.fast_cospi.',
            'air.sinpi.', 'air.fast_sinpi.',
            'air.tanpi.', 'air.fast_tanpi.',
        )):
            dst_ty = self.lower_type(ret_prefix)
            x_ty, x_s = self._split_type_and_value(args_raw[0])
            x_id = self.resolve_value(x_s, dst_ty, blk)
            pi_scalar = self.spv.const_f32(math.pi)
            pi_val = (
                self.spv.const_composite(dst_ty.spv_id, [pi_scalar] * dst_ty.count)
                if dst_ty.kind == 'vec'
                else pi_scalar
            )
            ang = self.spv.emit_result(blk, OP_F_MUL, dst_ty.spv_id, x_id, pi_val)
            trig_op = GLSL_COS if 'cospi' in callee else (GLSL_SIN if 'sinpi' in callee else GLSL_TAN)
            res_id = self.spv.emit_glsl(blk, trig_op, dst_ty.spv_id, ang)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.get_imageblock_width', 'air.get_imageblock_height', 'air.get_imageblock_slice')):
            dst_ty = self.lower_type(ret_prefix)
            wgx, wgy, _wgz = self.ep.workgroup_size
            dim_v = wgx if 'width' in callee else (wgy if 'height' in callee else 1)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, self.spv.const_u32(max(1, dim_v)), dst_ty, blk)
            return

        if callee.startswith('air.get_function_pointer_'):
            dst_ty = self.lower_type(ret_prefix)
            if inst.result is not None:
                if dst_ty.kind == 'ptr':
                    self.ssa_values[inst.result] = 0
                    self.ssa_types[inst.result] = dst_ty
                else:
                    self._bind_ssa_def(inst.result, self.spv.const_null(dst_ty.spv_id), dst_ty, blk)
            return

        if callee.startswith(('air.mul24.', 'air.mad24.', 'air.mad.', 'air.mul_hi.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw]
            arg_ids = [self.resolve_value(s, t, blk) for t, s in parsed_args]
            if callee.startswith('air.mul_hi.'):
                c16 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(16)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(16)
                a_hi = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, arg_ids[0], c16)
                b_hi = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, arg_ids[1], c16)
                res_id = self.spv.emit_result(blk, OP_I_MUL, dst_ty.spv_id, a_hi, b_hi)
            else:
                prod = self.spv.emit_result(blk, OP_I_MUL if dst_ty.kind == 'int' or (dst_ty.kind == 'vec' and dst_ty.elem and dst_ty.elem.kind == 'int') else OP_F_MUL, dst_ty.spv_id, arg_ids[0], arg_ids[1])
                if len(arg_ids) >= 3:
                    res_id = self.spv.emit_result(blk, OP_I_ADD if dst_ty.kind == 'int' or (dst_ty.kind == 'vec' and dst_ty.elem and dst_ty.elem.kind == 'int') else OP_F_ADD, dst_ty.spv_id, prod, arg_ids[2])
                else:
                    res_id = prod
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith('air.rotate.'):
            dst_ty = self.lower_type(ret_prefix)
            parsed = [self._split_type_and_value(a) for a in args_raw[:2]]
            val_id = self.resolve_value(parsed[0][1], dst_ty, blk)
            amt_raw = self.resolve_value(parsed[1][1], dst_ty, blk)
            c31 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(31)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(31)
            c32 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(32)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(32)
            amt = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, amt_raw, c31)
            inv = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, self.spv.emit_result(blk, OP_I_SUB, dst_ty.spv_id, c32, amt), c31)
            hi = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, val_id, amt)
            lo = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, val_id, inv)
            res_id = self.spv.emit_result(blk, OP_BITWISE_OR, dst_ty.spv_id, hi, lo)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # 10. Integer Min / Max / Clamp / Abs / Bit-Counting Intrinsics
        int_minmax_table = (
            (('air.min.s.', 'llvm.smin.'), GLSL_SMIN, True),
            (('air.min.u.', 'llvm.umin.'), GLSL_UMIN, False),
            (('air.max.s.', 'llvm.smax.'), GLSL_SMAX, True),
            (('air.max.u.', 'llvm.umax.'), GLSL_UMAX, False),
            (('air.clamp.s.',), GLSL_SCLAMP, True),
            (('air.clamp.u.',), GLSL_UCLAMP, False),
            (('air.abs.s.', 'llvm.abs.'), GLSL_SABS, True),
        )
        for prefixes, glsl_iop, is_signed in int_minmax_table:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                # Note: `llvm.abs.i32(i32 %x, i1 %is_int_min_poison)` has a 2nd bool arg; drop it!
                eff_args = args_raw[:1] if glsl_iop == GLSL_SABS else args_raw
                parsed_args = [self._split_type_and_value(a) for a in eff_args]
                u_ids = [self.resolve_value(s, t, blk) for t, s in parsed_args]
                if is_signed:
                    s_ty = self._signed_equiv(dst_ty)
                    s_ids = []
                    for (at, _), uid in zip(parsed_args, u_ids):
                        ext_u = self._emit_cast(blk, 'sext', uid, at, self.lower_type('i32') if at.kind == 'int' else dst_ty)
                        s_ids.append(self.spv.emit_result(blk, OP_BITCAST, s_ty, ext_u))
                    s_res = self.spv.emit_glsl(blk, glsl_iop, s_ty, *s_ids)
                    res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, s_res)
                else:
                    z_ids = [
                        self._emit_cast(blk, 'zext', uid, at, self.lower_type('i32') if at.kind == 'int' else dst_ty)
                        for (at, _), uid in zip(parsed_args, u_ids)
                    ]
                    res_id = self.spv.emit_glsl(blk, glsl_iop, dst_ty.spv_id, *z_ids)
                assert inst.result is not None
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
                return

        if callee.startswith(('air.popcount.', 'llvm.ctpop.')):
            dst_ty = self.lower_type(ret_prefix)
            a_ty, a_s = self._split_type_and_value(args_raw[0])
            a_id = self.resolve_value(a_s, a_ty, blk)
            res_id = self.spv.emit_result(blk, OP_BIT_COUNT, dst_ty.spv_id, a_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.reverse_bits.', 'llvm.bitreverse.')):
            dst_ty = self.lower_type(ret_prefix)
            a_ty, a_s = self._split_type_and_value(args_raw[0])
            a_id = self.resolve_value(a_s, a_ty, blk)
            res_id = self.spv.emit_result(blk, OP_BIT_REVERSE, dst_ty.spv_id, a_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.clz.', 'llvm.ctlz.', 'air.ctz.', 'llvm.cttz.')):
            dst_ty = self.lower_type(ret_prefix)
            a_ty, a_s = self._split_type_and_value(args_raw[0])
            a_id = self.resolve_value(a_s, a_ty, blk)
            if 'clz' in callee or 'ctlz' in callee:
                msb = self.spv.emit_glsl(blk, GLSL_FIND_UMSB, dst_ty.spv_id, a_id)
                c31 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(31)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(31)
                res_id = self.spv.emit_result(blk, OP_I_SUB, dst_ty.spv_id, c31, msb)
            else:
                res_id = self.spv.emit_glsl(blk, GLSL_FIND_ILSB, dst_ty.spv_id, a_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('llvm.fshl.', 'llvm.fshr.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed = [self._split_type_and_value(a) for a in args_raw[:3]]
            ids = [self.resolve_value(s, t, blk) for t, s in parsed]
            c31 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(31)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(31)
            c32 = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_u32(32)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_u32(32)
            amt = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, ids[2], c31)
            inv = self.spv.emit_result(blk, OP_I_SUB, dst_ty.spv_id, c32, amt)
            if 'fshl' in callee:
                hi = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, ids[0], amt)
                lo = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, ids[1], inv)
            else:
                hi = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, ids[0], inv)
                lo = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, ids[1], amt)
            res_id = self.spv.emit_result(blk, OP_BITWISE_OR, dst_ty.spv_id, hi, lo)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        if callee.startswith(('air.extract_bits.', 'air.insert_bits.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed = [self._split_type_and_value(a) for a in args_raw]
            ids = [self.resolve_value(s, t, blk) for t, s in parsed]
            if 'extract_bits' in callee:
                # `@air.extract_bits.u.i32(val, offset, count)` -> OpBitFieldUExtract
                off_s = ids[1] if parsed[1][0].kind == 'int' else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), ids[1], 0)
                cnt_s = ids[2] if parsed[2][0].kind == 'int' else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), ids[2], 0)
                res_id = self.spv.emit_result(blk, OP_BIT_FIELD_U_EXTRACT, dst_ty.spv_id, ids[0], off_s, cnt_s)
            else:
                off_s = ids[2] if parsed[2][0].kind == 'int' else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), ids[2], 0)
                cnt_s = ids[3] if parsed[3][0].kind == 'int' else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, self.spv.type_int(32, 0), ids[3], 0)
                res_id = self.spv.emit_result(blk, OP_BIT_FIELD_INSERT, dst_ty.spv_id, ids[0], ids[1], off_s, cnt_s)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # 11. Pack / Unpack Norm & Half Intrinsics
        pack_table = (
            (('air.pack.snorm4x8.',), GLSL_PACK_SNORM_4X8),
            (('air.pack.unorm4x8.',), GLSL_PACK_UNORM_4X8),
            (('air.pack.snorm2x16.',), GLSL_PACK_SNORM_2X16),
            (('air.pack.unorm2x16.',), GLSL_PACK_UNORM_2X16),
            (('air.unpack.snorm4x8.',), GLSL_UNPACK_SNORM_4X8),
            (('air.unpack.unorm4x8.',), GLSL_UNPACK_UNORM_4X8),
            (('air.unpack.snorm2x16.',), GLSL_UNPACK_SNORM_2X16),
            (('air.unpack.unorm2x16.',), GLSL_UNPACK_UNORM_2X16),
        )
        for prefixes, p_op in pack_table:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                a_ty, a_s = self._split_type_and_value(args_raw[0])
                a_id = self.resolve_value(a_s, a_ty, blk)
                res_id = self.spv.emit_glsl(blk, p_op, dst_ty.spv_id, a_id)
                assert inst.result is not None
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
                return

        if callee.startswith(('llvm.copysign.', 'air.copysign.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed = [self._split_type_and_value(a) for a in args_raw[:2]]
            mag = self.spv.emit_glsl(blk, GLSL_FABS, dst_ty.spv_id, self.resolve_value(parsed[0][1], dst_ty, blk))
            sgn = self.spv.emit_glsl(blk, GLSL_FSIGN, dst_ty.spv_id, self.resolve_value(parsed[1][1], dst_ty, blk))
            res_id = self.spv.emit_result(blk, OP_F_MUL, dst_ty.spv_id, mag, sgn)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # 12. GLSL.std.450 Math & Geometric Table
        glsl_table = (
            (('air.fast_fmax.', 'air.fmax.', 'llvm.maxnum.', 'llvm.maximum.'), GLSL_FMAX),
            (('air.fast_fmin.', 'air.fmin.', 'llvm.minnum.', 'llvm.minimum.'), GLSL_FMIN),
            (('air.fast_fabs.', 'air.fabs.', 'llvm.fabs.'), GLSL_FABS),
            (('air.fast_clamp.', 'air.clamp.'), GLSL_FCLAMP),
            (('air.mix.', 'air.fast_mix.'), GLSL_FMIX),
            (('air.sign.', 'air.fast_sign.'), GLSL_FSIGN),
            (('air.fast_sin.', 'air.sin.', 'llvm.sin.'), GLSL_SIN),
            (('air.fast_cos.', 'air.cos.', 'llvm.cos.'), GLSL_COS),
            (('air.fast_tan.', 'air.tan.', 'llvm.tan.'), GLSL_TAN),
            (('air.fast_asin.', 'air.asin.', 'llvm.asin.'), GLSL_ASIN),
            (('air.fast_acos.', 'air.acos.', 'llvm.acos.'), GLSL_ACOS),
            (('air.fast_atan2.', 'air.atan2.', 'llvm.atan2.'), GLSL_ATAN2),
            (('air.fast_atan.', 'air.atan.', 'llvm.atan.'), GLSL_ATAN),
            (('air.fast_sinh.', 'air.sinh.', 'llvm.sinh.'), GLSL_SINH),
            (('air.fast_cosh.', 'air.cosh.', 'llvm.cosh.'), GLSL_COSH),
            (('air.fast_tanh.', 'air.tanh.', 'llvm.tanh.'), GLSL_TANH),
            (('air.fast_asinh.', 'air.asinh.'), GLSL_ASINH),
            (('air.fast_acosh.', 'air.acosh.'), GLSL_ACOSH),
            (('air.fast_atanh.', 'air.atanh.'), GLSL_ATANH),
            (('air.fast_sqrt.', 'air.sqrt.', 'llvm.sqrt.'), GLSL_SQRT),
            (('air.fast_rsqrt.', 'air.rsqrt.'), GLSL_INVERSE_SQRT),
            (('air.fast_floor.', 'air.floor.', 'llvm.floor.'), GLSL_FLOOR),
            (('air.fast_ceil.', 'air.ceil.', 'llvm.ceil.'), GLSL_CEIL),
            (('air.fast_fract.', 'air.fract.'), GLSL_FRACT),
            (('air.fast_trunc.', 'air.trunc.', 'llvm.trunc.'), GLSL_TRUNC),
            (('air.rint.', 'llvm.rint.', 'llvm.nearbyint.'), GLSL_ROUND_EVEN),
            (('air.fast_round.', 'air.round.', 'llvm.round.'), GLSL_ROUND),
            (('air.fast_exp2.', 'air.exp2.', 'llvm.exp2.'), GLSL_EXP2),
            (('air.fast_exp.', 'air.exp.', 'llvm.exp.'), GLSL_EXP),
            (('air.fast_log2.', 'air.log2.', 'llvm.log2.'), GLSL_LOG2),
            (('air.fast_log.', 'air.log.', 'llvm.log.'), GLSL_LOG),
            (('air.fast_pow.', 'air.pow.', 'llvm.pow.', 'air.fast_powr.', 'air.powr.', 'llvm.powi.'), GLSL_POW),
            (('air.ldexp.', 'llvm.ldexp.'), GLSL_LDEXP),
            (('air.fma.', 'llvm.fma.'), GLSL_FMA),
            (('air.step.', 'air.fast_step.'), GLSL_STEP),
            (('air.smoothstep.', 'air.fast_smoothstep.'), GLSL_SMOOTHSTEP),
            (('air.fast_length.', 'air.length.'), GLSL_LENGTH),
            (('air.fast_distance.', 'air.distance.'), GLSL_DISTANCE),
            (('air.cross.', 'air.fast_cross.'), GLSL_CROSS),
            (('air.fast_normalize.', 'air.normalize.'), GLSL_NORMALIZE),
            (('air.faceforward.', 'air.fast_faceforward.'), GLSL_FACE_FORWARD),
            (('air.reflect.', 'air.fast_reflect.'), GLSL_REFLECT),
            (('air.refract.', 'air.fast_refract.'), GLSL_REFRACT),
            (('air.determinant.',), GLSL_DETERMINANT),
            (('air.radians.',), GLSL_RADIANS),
            (('air.degrees.',), GLSL_DEGREES),
        )
        for prefixes, glsl_op in glsl_table:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                parsed_args = [self._split_type_and_value(a) for a in args_raw]
                arg_ids: list[int] = []
                for idx_a, (at, av) in enumerate(parsed_args):
                    aid = self.resolve_value(av, at, blk)
                    if glsl_op == GLSL_POW and idx_a == 1 and at.kind == 'int':
                        aid = self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, self.spv.emit_result(blk, OP_BITCAST, self._signed_equiv(at), aid))
                    elif glsl_op in (GLSL_STEP, GLSL_SMOOTHSTEP) and at.kind == 'float' and dst_ty.kind == 'vec':
                        aid = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([aid] * dst_ty.count))
                    elif glsl_op == GLSL_FMIX and idx_a == 2 and at.kind == 'float' and dst_ty.kind == 'vec':
                        aid = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([aid] * dst_ty.count))
                    elif glsl_op == GLSL_FCLAMP and idx_a in (1, 2) and at.kind == 'float' and dst_ty.kind == 'vec':
                        aid = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([aid] * dst_ty.count))
                    elif glsl_op == GLSL_LDEXP and idx_a == 1:
                        s_ty = self._signed_equiv(at)
                        aid = self.spv.emit_result(blk, OP_BITCAST, s_ty, aid)
                    arg_ids.append(aid)

                if glsl_op in (GLSL_LENGTH, GLSL_DISTANCE) and parsed_args[0][0].kind == 'float':
                    diff = arg_ids[0] if glsl_op == GLSL_LENGTH else self.spv.emit_result(blk, OP_F_SUB, dst_ty.spv_id, arg_ids[0], arg_ids[1])
                    res_id = self.spv.emit_glsl(blk, GLSL_FABS, dst_ty.spv_id, diff)
                else:
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *arg_ids)
                assert inst.result is not None
                self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
                return

        # 13. Overflow arithmetic (`@llvm.uadd.with.overflow.*`, `@llvm.usub.with.overflow.*`, `@llvm.sadd.sat.*`)
        if callee.startswith(('llvm.uadd.sat.', 'llvm.usub.sat.', 'llvm.sadd.sat.', 'llvm.ssub.sat.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed = [self._split_type_and_value(a) for a in args_raw[:2]]
            lhs_id = self.resolve_value(parsed[0][1], dst_ty, blk)
            rhs_id = self.resolve_value(parsed[1][1], dst_ty, blk)
            res_id = self.spv.emit_result(blk, OP_I_ADD if 'add' in callee else OP_I_SUB, dst_ty.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self._bind_ssa_def(inst.result, res_id, dst_ty, blk)
            return

        # 14. SIMD-group / quad-group shuffle & broadcast intrinsics (pass-through lane value on single-lane fallback)
        if callee.startswith(('air.simd_', 'air.quad_')):
            dst_ty = self.lower_type(ret_prefix)
            if inst.result is not None:
                if args_raw:
                    a0_t, a0_s = self._split_type_and_value(args_raw[0])
                    v0 = self.resolve_value(a0_s, a0_t, blk)
                    self._bind_ssa_def(inst.result, self._coerce_value(blk, v0, a0_t, dst_ty), dst_ty, blk)
                else:
                    self._bind_ssa_def(inst.result, self.spv.const_null(dst_ty.spv_id), dst_ty, blk)
            return

        # 15. External stitchable / visible API declarations (`*.MTL_VISIBLE_FN_REF` or declared C++ stitch hooks)
        decl_fn = self.air_mod.functions.get(callee)
        if callee.endswith('.MTL_VISIBLE_FN_REF') or (decl_fn is not None and decl_fn.is_declaration and not callee.startswith(('air.', 'llvm.'))):
            dst_ty = self.lower_type(ret_prefix)
            if inst.result is not None:
                if dst_ty.kind == 'ptr':
                    # Synthesize a read-only raw-word StorageBuffer descriptor for externally-injected constant structs
                    b_idx = self._next_synth_buf_idx
                    self._next_synth_buf_idx += 1
                    u32_d = self.lower_type('i32')
                    rt_arr = self.spv.type_runtime_array(u32_d.spv_id, array_stride=4)
                    blk_st = self.spv.type_struct([rt_arr], name=f'VisibleRefBuf_{b_idx}', block=True, member_offsets=[0])
                    v_id = self.spv.global_variable(SC_STORAGE_BUFFER, blk_st, name=f'vis_buf_{b_idx}', descriptor_set=self.desc_set, binding=b_idx, non_writable=True)
                    self.ptr_chains[inst.result] = _PtrChain(
                        storage_class=SC_STORAGE_BUFFER,
                        base_var_id=v_id,
                        cur_desc=u32_d,
                        indices=(self.spv.const_u32(0),),
                        is_raw_u32_buffer=True,
                        word_offset_id=self.spv.const_u32(0),
                    )
                    self.ssa_values[inst.result] = 0
                    self.ssa_types[inst.result] = dst_ty
                elif dst_ty.kind != 'void':
                    # If any argument writes to an `sret` pointer (`ptr` arg 0 when return is void), handled below; otherwise bind null/arg
                    self._bind_ssa_def(inst.result, self.spv.const_null(dst_ty.spv_id), dst_ty, blk)
            return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR intrinsic call @{callee}')


# ---------------------------------------------------------------------------
# Public Glue API
# ---------------------------------------------------------------------------

def translate_air_module(
    module_or_path: AIRModule | bytes | str | Path,
    stage: str | None = 'auto',
    *,
    entry_point: str | None = None,
) -> TranslatedShader:
    """Translate a specified stage/entry point of an AIR module into SPIR-V + reflection."""
    norm_stage = 'compute' if stage == 'kernel' else stage
    if norm_stage not in (None, 'auto', 'unknown', 'any', 'visible', 'vertex', 'fragment', 'compute'):
        raise ValueError(f'Invalid shader stage {stage!r}; expected vertex, fragment, compute, or auto')

    if isinstance(module_or_path, AIRModule):
        air_mod = module_or_path
    else:
        air_mod = parse_air_module(module_or_path, stage=norm_stage, entry_name=entry_point)

    ep = air_mod.find_entry_point(stage=norm_stage, name=entry_point)
    fn = air_mod.functions.get(ep.name)
    if fn is None:
        raise KeyError(f'AIR module is missing function definition for entry point {ep.name!r}')

    translator = _AIRFunctionTranslator(air_mod, ep, fn)
    return translator.translate()


def translate_air_to_spirv(
    module_or_path: AIRModule | bytes | str | Path,
    stage: str | None = 'auto',
    *,
    entry_point: str | None = None,
) -> bytes:
    """Return raw Vulkan-compliant SPIR-V binary bytes for an AIR module + stage."""
    return translate_air_module(module_or_path, stage, entry_point=entry_point).spirv_bytes
