#!/usr/bin/env python3
"""AIR -> Vulkan SPIR-V 1.3 translator & glue layer for macrun Phase 2.

Entry points:
- `translate_air_to_spirv(module_or_path, stage='auto', entry_point=None) -> bytes`
- `translate_air_module(module_or_path, stage='auto', entry_point=None) -> TranslatedShader`

Descriptor convention (consumed by `wsl/metal_pipeline_impl.py` & `wsl/metal_command_impl.py`):
- Vertex & Compute stages use `DescriptorSet = 0`:
  - `[[buffer(N)]]`  -> `set = 0, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 0, binding = 32 + T`  (`VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER` or storage image)
- Fragment stage uses `DescriptorSet = 1`:
  - `[[buffer(N)]]`  -> `set = 1, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 1, binding = 32 + T`  (`VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER` or storage image)
"""
from __future__ import annotations

from dataclasses import dataclass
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
    CompressedAIRBitcodeError,
    _decode_llvm_escaped_name,
    parse_air_module,
    split_top_level,
)
from .spirv_emitter import (
    BUILTIN_FRAG_COORD,
    BUILTIN_FRAG_DEPTH,
    BUILTIN_FRONT_FACING,
    BUILTIN_GLOBAL_INVOCATION_ID,
    BUILTIN_INSTANCE_INDEX,
    BUILTIN_LOCAL_INVOCATION_ID,
    BUILTIN_LOCAL_INVOCATION_INDEX,
    BUILTIN_NUM_WORKGROUPS,
    BUILTIN_POINT_COORD,
    BUILTIN_POINT_SIZE,
    BUILTIN_POSITION,
    BUILTIN_SAMPLE_ID,
    BUILTIN_VERTEX_INDEX,
    BUILTIN_WORKGROUP_ID,
    BUILTIN_WORKGROUP_SIZE,
    CAP_IMAGE_QUERY,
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
    GLSL_INVERSE_SQRT,
    GLSL_LDEXP,
    GLSL_LENGTH,
    GLSL_LOG,
    GLSL_LOG2,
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
    GLSL_FSIGN,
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
    IMAGE_FORMAT_RGBA32F,
    IMAGE_FORMAT_UNKNOWN,
    IMG_OPERAND_BIAS,
    IMG_OPERAND_GRAD,
    IMG_OPERAND_LOD,
    LOOP_CONTROL_NONE,
    MEM_SEMANTICS_ACQUIRE_RELEASE,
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
    OP_BITWISE_AND,
    OP_BITWISE_OR,
    OP_BITWISE_XOR,
    OP_BIT_COUNT,
    OP_BIT_FIELD_S_EXTRACT,
    OP_BIT_FIELD_U_EXTRACT,
    OP_BIT_REVERSE,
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
    OP_DOT,
    OP_DPDX,
    OP_DPDY,
    OP_FWIDTH,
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
    OP_IMAGE,
    OP_IMAGE_DREF_GATHER,
    OP_IMAGE_FETCH,
    OP_IMAGE_GATHER,
    OP_IMAGE_QUERY_LEVELS,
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
    OP_NOT,
    OP_RETURN,
    OP_SELECT,
    OP_SELECTION_MERGE,
    OP_SHIFT_LEFT_LOGICAL,
    OP_SHIFT_RIGHT_ARITHMETIC,
    OP_SHIFT_RIGHT_LOGICAL,
    OP_STORE,
    OP_SWITCH,
    OP_S_DIV,
    OP_S_GREATER_THAN,
    OP_S_GREATER_THAN_EQUAL,
    OP_S_LESS_THAN,
    OP_S_LESS_THAN_EQUAL,
    OP_S_REM,
    OP_UNREACHABLE,
    OP_U_DIV,
    OP_U_GREATER_THAN,
    OP_U_GREATER_THAN_EQUAL,
    OP_U_LESS_THAN,
    OP_U_LESS_THAN_EQUAL,
    OP_U_MOD,
    OP_VECTOR_EXTRACT_DYNAMIC,
    OP_VECTOR_INSERT_DYNAMIC,
    OP_VECTOR_SHUFFLE,
    SCOPE_DEVICE,
    SCOPE_SUBGROUP,
    SCOPE_WORKGROUP,
    SC_FUNCTION,
    SC_INPUT,
    SC_OUTPUT,
    SC_STORAGE_BUFFER,
    SC_UNIFORM_CONSTANT,
    SC_WORKGROUP,
    SELECTION_CONTROL_NONE,
    SPIRVBasicBlockBuilder,
    SPIRVFunctionBuilder,
    SPIRVModule,
)

TEXTURE_BINDING_BASE = 32


class UnsupportedAIRFeatureError(ValueError):
    """Raised when an AIR shader uses an instruction or feature outside Phase 2 scope."""


@dataclass(frozen=True)
class DescriptorBindingSpec:
    stage: str
    kind: str
    metal_index: int
    descriptor_set: int
    binding: int
    access: str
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
# Internal Type & Layout Representation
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
    orig_llvm: str = ''


@dataclass(frozen=True)
class _TextureBindingInfo:
    var_id: int
    sampled_img_ty: int     # 0 if storage image (sampled == 2)
    raw_img_ty: int
    dim: int                # DIM_1D / DIM_2D / DIM_3D / DIM_CUBE / DIM_BUFFER
    arrayed: int            # 0 or 1
    depth: int              # 0 or 1
    sampled: int            # 1 (sampled) or 2 (storage read/write)


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    return (val + align - 1) & ~(align - 1)


def _parse_float_literal(tok: str) -> float:
    s = tok.strip()
    # LLVM IEEE-754 binary16 hex literal: `0xH3C00`
    if s.startswith(('0xH', '0xh')):
        bits16 = int(s[3:], 16) & 0xFFFF
        val = float(struct.unpack('<e', struct.pack('<H', bits16))[0])
        return val
    # LLVM IEEE-754 binary64 hex literal: `0x3FF0000000000000`
    if s.startswith(('0x', '0X')) and 'p' not in s.lower():
        hex_digits = s[2:]
        if len(hex_digits) <= 16:
            bits64 = int(hex_digits.ljust(16, '0'), 16)
            return float(struct.unpack('>d', struct.pack('>Q', bits64))[0])
    return float(s)


def _metal_type_name_to_llvm(type_name: str) -> str:
    clean = type_name.strip()
    table = {
        'float': 'float', 'half': 'float', 'bfloat': 'float',
        'float2': '<2 x float>', 'float3': '<3 x float>', 'float4': '<4 x float>',
        'half2': '<2 x float>', 'half3': '<3 x float>', 'half4': '<4 x float>',
        'int': 'i32', 'uint': 'i32', 'short': 'i32', 'ushort': 'i32', 'char': 'i32', 'uchar': 'i32',
        'long': 'i32', 'ulong': 'i32',
        'int2': '<2 x i32>', 'int3': '<3 x i32>', 'int4': '<4 x i32>',
        'uint2': '<2 x i32>', 'uint3': '<3 x i32>', 'uint4': '<4 x i32>',
        'short2': '<2 x i32>', 'short3': '<3 x i32>', 'short4': '<4 x i32>',
        'ushort2': '<2 x i32>', 'ushort3': '<3 x i32>', 'ushort4': '<4 x i32>',
        'uchar4': '<4 x i32>', 'char4': '<4 x i32>',
        'bool': 'i1', 'bool2': '<2 x i1>', 'bool3': '<3 x i1>', 'bool4': '<4 x i1>',
        'float2x2': '[2 x <2 x float>]',
        'float3x3': '[3 x <3 x float>]',
        'float4x4': '[4 x <4 x float>]',
        'half3x3': '[3 x <3 x float>]',
        'half4x4': '[4 x <4 x float>]',
    }
    return table.get(clean, 'float')


def _infer_texture_shape(arg_type_name: str, fn: AIRFunction, param_ssa: str) -> tuple[int, int, int]:
    """Return `(dim, arrayed, is_depth)` from AIR metadata & intrinsic call names."""
    tn = arg_type_name.lower()
    is_depth = 1 if 'depth' in tn else 0
    arrayed = 1 if '_array' in tn else 0
    if 'cube' in tn:
        dim = DIM_CUBE
    elif '3d' in tn:
        dim = DIM_3D
    elif 'buffer' in tn:
        dim = DIM_BUFFER
    elif '1d' in tn:
        dim = DIM_1D
    else:
        dim = DIM_2D

    # Cross-check intrinsic calls using `param_ssa` (and `extractvalue` aliases) in case metadata omitted `arg_type_name`
    derived_ssas = {param_ssa}
    for blk in fn.blocks:
        for inst in blk.instructions:
            if inst.opcode == 'extractvalue' and inst.result:
                for d in list(derived_ssas):
                    if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                        derived_ssas.add(inst.result)

    pat = re.compile(r'@air\.(?:sample|read|write|gather|get_\w+|is_null)_(?:texture|depth)_([A-Za-z0-9_]+?)(?:\.|\()')
    ssa_pat = re.compile('(?:' + '|'.join(re.escape(d) for d in derived_ssas) + r')(?![A-Za-z0-9_.$])')
    for blk in fn.blocks:
        for inst in blk.instructions:
            if inst.opcode == 'call' and ssa_pat.search(inst.text):
                m = pat.search(inst.text)
                if m:
                    kind_s = m.group(1)
                    if 'depth' in inst.text and '@air.sample_depth_' in inst.text or '@air.gather_compare_' in inst.text:
                        is_depth = 1
                    if 'array' in kind_s:
                        arrayed = 1
                    if 'cube' in kind_s:
                        dim = DIM_CUBE
                    elif '3d' in kind_s:
                        dim = DIM_3D
                    elif 'buffer' in kind_s:
                        dim = DIM_BUFFER
                    elif '1d' in kind_s:
                        dim = DIM_1D
    return dim, arrayed, is_depth


# ---------------------------------------------------------------------------
# Target Datalayout Byte-Size / Offset Calculator (for Raw Word-Buffer GEP)
# ---------------------------------------------------------------------------

def _llvm_raw_size_align(llvm_ty: str, structs: dict[str, tuple[list[str], bool]]) -> tuple[int, int]:
    """Compute exact Apple `air64` memory `(byte_size, alignment)` of an LLVM type."""
    t = re.sub(r'\b(?:noundef|returned|signext|zeroext|inreg)\b', '', llvm_ty).strip()
    if t == 'void':
        return 0, 1
    if t in ('i1', 'i8'):
        return 1, 1
    if t in ('i16', 'half', 'bfloat'):
        return 2, 2
    if t in ('i32', 'float'):
        return 4, 4
    if t in ('i64', 'double') or t.startswith('ptr'):
        return 8, 8
    if t == 'i128':
        return 16, 16
    if t.startswith('<') and 'x' in t and t.endswith('>') and not t.startswith('<{'):
        m = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', t)
        if m:
            cnt = int(m.group(1))
            esz, eal = _llvm_raw_size_align(m.group(2), structs)
            alloc_cnt = 4 if cnt == 3 else cnt
            return esz * cnt, max(eal, esz * alloc_cnt)
    if t.startswith('[') and t.endswith(']'):
        m = re.fullmatch(r'\[\s*(\d+)\s*x\s*(.+)\s*\]', t)
        if m:
            cnt = int(m.group(1))
            esz, eal = _llvm_raw_size_align(m.group(2), structs)
            stride = _align_up(esz, eal)
            return stride * cnt, eal
    if t.startswith(('<{', '{')):
        packed = t.startswith('<{')
        inner = t[2:-2].strip() if packed else t[1:-1].strip()
        parts = split_top_level(inner, ',') if inner else []
        cur = 0
        max_al = 1
        for p in parts:
            msz, mal = _llvm_raw_size_align(p, structs)
            al = 1 if packed else mal
            cur = _align_up(cur, al)
            cur += msz
            max_al = max(max_al, al)
        return _align_up(cur, max_al), max_al
    if t.startswith('%'):
        cname = _decode_llvm_escaped_name(t.replace('"', ''))
        if cname in structs:
            members, packed = structs[cname]
            cur = 0
            max_al = 1
            for p in members:
                msz, mal = _llvm_raw_size_align(p, structs)
                al = 1 if packed else mal
                cur = _align_up(cur, al)
                cur += msz
                max_al = max(max_al, al)
            return _align_up(max(1, cur), max_al), max_al
    return 4, 4


def _llvm_struct_field_offset_and_type(
    llvm_ty: str,
    field_idx: int,
    structs: dict[str, tuple[list[str], bool]],
) -> tuple[int, str]:
    t = llvm_ty.strip()
    packed = False
    members: list[str] = []
    if t.startswith(('<{', '{')):
        packed = t.startswith('<{')
        inner = t[2:-2].strip() if packed else t[1:-1].strip()
        members = split_top_level(inner, ',') if inner else []
    elif t.startswith('%'):
        cname = _decode_llvm_escaped_name(t.replace('"', ''))
        if cname in structs:
            members, packed = structs[cname]
    cur = 0
    for idx, m_ty in enumerate(members):
        msz, mal = _llvm_raw_size_align(m_ty, structs)
        al = 1 if packed else mal
        cur = _align_up(cur, al)
        if idx == field_idx:
            return cur, m_ty
        cur += msz
    return field_idx * 4, 'i32'


# ---------------------------------------------------------------------------
# Core Translator
# ---------------------------------------------------------------------------

class _AIRFunctionTranslator:
    def __init__(self, air_mod: AIRModule, ep: AIREntryPoint, fn: AIRFunction):
        self.air_mod = air_mod
        self.ep = ep
        self.fn = fn
        self.spv = SPIRVModule()
        self.spv_fn: SPIRVFunctionBuilder | None = None

        self.stage = 'compute' if ep.stage == 'visible' else ep.stage
        self.desc_set = 1 if self.stage == 'fragment' else 0
        self.type_cache: dict[str, _TypeDesc] = {}

        # SSA symbol tables
        self.ssa_values: dict[str, int] = {}
        self.ssa_types: dict[str, _TypeDesc] = {}

        # Typed pointer chains: ssa -> (storage_class, base_var_id, cur_typedesc, index_id_tuple)
        self.ptr_chains: dict[str, tuple[int, int, _TypeDesc, tuple[int, ...]]] = {}
        # Word-addressed StorageBuffer byte-offset chains: ssa -> (base_var_id, byte_offset_u32_id, cur_llvm_type)
        self.word_buf_chains: dict[str, tuple[int, int, str]] = {}

        # Texture parameter SSA name -> _TextureBindingInfo
        self.texture_vars: dict[str, _TextureBindingInfo] = {}

        self.interface_ids: list[int] = []
        self.output_targets: list[tuple[str, int, _TypeDesc]] = []
        self.compute_return_var_id: int | None = None
        self.descriptor_specs: list[DescriptorBindingSpec] = []
        self.stage_in_specs: list[StageIOSpec] = []
        self.stage_out_specs: list[StageIOSpec] = []

        # Deferred `OpPhi` records: (air_blk_label, spv_blk, res_ty, phi_spv_id, [(val_str, pred_lbl), ...])
        self.deferred_phis: list[tuple[str, SPIRVBasicBlockBuilder, _TypeDesc, int, list[tuple[str, str]]]] = []
        # Actual emitted SPIR-V CFG edges: dst_label -> list[src_label]
        self.cfg_preds: dict[str, list[str]] = {}

    # -- LLVM Type Lowering -------------------------------------------------

    def lower_type(self, llvm_ty: str) -> _TypeDesc:
        t = llvm_ty.strip()
        if not t.startswith('%'):
            t = re.sub(r'"[^"]*"', '', t)
        else:
            t = re.sub(r'\s+"[^"]*"', '', t)
        while True:
            s2 = re.sub(
                r'(?:^|\s+)(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|returned|signext|zeroext|inreg|noalias|nocapture|readonly|readnone|nonnull|align\s+\d+|dereferenceable(?:_or_null)?\(\d+\))(?=\s|$)',
                ' ',
                t,
            ).strip()
            if s2 == t:
                break
            t = s2
        if t in self.type_cache:
            return self.type_cache[t]

        if t == 'void':
            desc = _TypeDesc('void', self.spv.type_void(), byte_size=0, alignment=1, orig_llvm=t)
        elif t == 'i1':
            desc = _TypeDesc('bool', self.spv.type_bool(), byte_size=1, alignment=1, orig_llvm=t)
        elif re.fullmatch(r'i(8|16|32|64|128)', t):
            desc = _TypeDesc('int', self.spv.type_int(32, 0), byte_size=4, alignment=4, orig_llvm=t)
        elif t in ('float', 'half', 'bfloat', 'double'):
            desc = _TypeDesc('float', self.spv.type_float(32), byte_size=4, alignment=4, orig_llvm=t)
        elif t.startswith('<') and 'x' in t and t.endswith('>') and not t.startswith('<{'):
            m_vec = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', t)
            if not m_vec:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM vector type: {t!r}')
            cnt = int(m_vec.group(1))
            elem = self.lower_type(m_vec.group(2))
            if cnt == 1:
                desc = elem
            elif cnt in (2, 3, 4):
                vec_align = elem.byte_size * (4 if cnt == 3 else cnt)
                desc = _TypeDesc(
                    'vec',
                    self.spv.type_vector(elem.spv_id, cnt),
                    elem=elem,
                    count=cnt,
                    byte_size=elem.byte_size * cnt,
                    alignment=max(4, vec_align),
                    orig_llvm=t,
                )
            else:
                # Wide LLVM vectors (e.g. `<8 x float>` / `<16 x half>`): lower as fixed SPIR-V Array!
                stride = max(4, elem.byte_size)
                arr_id = self.spv.type_array(elem.spv_id, cnt, array_stride=stride)
                desc = _TypeDesc(
                    'array',
                    arr_id,
                    elem=elem,
                    count=cnt,
                    byte_size=stride * cnt,
                    alignment=max(4, elem.alignment),
                    orig_llvm=t,
                )
        elif t.startswith('[') and t.endswith(']'):
            m_arr = re.fullmatch(r'\[\s*(\d+)\s*x\s*(.+)\s*\]', t)
            if not m_arr:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM array type: {t!r}')
            cnt = max(1, int(m_arr.group(1)))
            elem = self.lower_type(m_arr.group(2))
            stride = _align_up(max(4, elem.byte_size), max(4, elem.alignment))
            arr_id = self.spv.type_array(elem.spv_id, cnt, array_stride=stride)
            desc = _TypeDesc(
                'array',
                arr_id,
                elem=elem,
                count=cnt,
                byte_size=stride * cnt,
                alignment=max(4, elem.alignment),
                orig_llvm=t,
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
                al = max(4, m.alignment) if m.kind in ('vec', 'array', 'struct') else (4 if m.byte_size >= 4 else 4)
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += max(4, m.byte_size)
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
                orig_llvm=t,
            )
        elif t.startswith('%'):
            clean_name = _decode_llvm_escaped_name(t.replace('"', ''))
            if clean_name == '%struct.metal::_atomic' or '.metal::_atomic' in clean_name:
                member_strs, packed = (['i32'], False)
            elif clean_name in self.air_mod.structs:
                member_strs, packed = self.air_mod.structs[clean_name]
            elif 'metal::matrix' in clean_name:
                member_strs, packed = (['[4 x <4 x float>]'], False)
            elif 'metal::texture' in clean_name or 'metal::depth' in clean_name:
                member_strs, packed = (['i32'], False)
            else:
                raise UnsupportedAIRFeatureError(f'Unknown named AIR struct type: {t!r}')
            if not member_strs:
                member_strs = ['i32']
            members = tuple(self.lower_type(p) for p in member_strs)
            offsets = []
            cursor = 0
            max_align = 4
            for m in members:
                al = max(4, m.alignment)
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += max(4, m.byte_size)
                max_align = max(max_align, al)
            total_sz = _align_up(max(4, cursor), max_align)
            st_id = self.spv.type_struct(
                [m.spv_id for m in members],
                name=re.sub(r'[^A-Za-z0-9_]', '_', clean_name.lstrip('%')),
                member_offsets=offsets,
            )
            desc = _TypeDesc(
                'struct',
                st_id,
                members=members,
                member_offsets=tuple(offsets),
                byte_size=total_sz,
                alignment=max_align,
                orig_llvm=t,
            )
        elif t.startswith('ptr') or t.endswith('*'):
            desc = _TypeDesc('ptr', self.spv.type_int(32, 0), byte_size=8, alignment=8, orig_llvm=t)
        else:
            raise UnsupportedAIRFeatureError(f'Unsupported AIR LLVM type: {t!r}')

        self.type_cache[t] = desc
        return desc

    # -- Buffer Mode Analysis (Typed Struct vs Word-Addressed Raw Buffer) ---

    def _buffer_needs_word_addressing(self, param_ssa: str) -> bool:
        """Return True if `param_ssa` uses byte GEP, sub-32-bit fields, atomics, casts, or type-punned loads."""
        derived: set[str] = {param_ssa}
        gep_elem_types: set[str] = set()
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode in ('bitcast', 'addrspacecast') and inst.result:
                    for d in list(derived):
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            derived.add(inst.result)
                elif inst.opcode == 'getelementptr' and inst.result:
                    body = re.sub(r'^(?:inbounds|nuw|nsw)\s+', '', inst.text[len('getelementptr'):].strip())
                    parts = split_top_level(body, ',')
                    if len(parts) >= 2:
                        base_ssa = parts[1].split()[-1]
                        if base_ssa in derived:
                            derived.add(inst.result)
                            elem_t = parts[0].strip()
                            gep_elem_types.add(elem_t)
                            if elem_t in ('i8', 'i16', 'half', 'bfloat', 'i64'):
                                return True
                            if '_atomic' in elem_t or '::' in elem_t:
                                return True
                elif inst.opcode == 'call':
                    if '@air.atomic.' in inst.text:
                        for d in derived:
                            if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                                return True
                    elif not re.search(r'@(?:air\.|llvm\.)', inst.text):
                        # Passed to internal helper function
                        for d in derived:
                            if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                                return True
                elif inst.opcode in ('load', 'store'):
                    for d in derived:
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            if re.search(r'\b(?:i8|i16|i64|half|bfloat)\b', inst.text):
                                return True
                elif inst.opcode in ('phi', 'select'):
                    for d in derived:
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            return True
        if len(gep_elem_types) > 1:
            return True
        # Check if single GEP struct contains sub-32-bit/nested-array/matrix members
        for et in gep_elem_types:
            cname = _decode_llvm_escaped_name(et.replace('"', ''))
            if cname in self.air_mod.structs:
                mems, packed = self.air_mod.structs[cname]
                if packed:
                    return True
                joined = ' '.join(mems)
                if any(tok in joined for tok in ('half', 'i8', 'i16', 'i64', '[', '%')):
                    return True
        return False

    def _infer_buffer_elem_type(self, param_ssa: str, binding: AIRInputBinding) -> _TypeDesc:
        pat_gep = re.compile(
            r'^getelementptr\s+(?:inbounds\s+)?(.+?),\s*ptr(?:\s+addrspace\(\d+\))?\s+'
            + re.escape(param_ssa)
            + r'\b'
        )
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'getelementptr':
                    m = pat_gep.match(inst.text)
                    if m:
                        return self.lower_type(m.group(1).strip())

        pat_load = re.compile(
            r'^load\s+(?:volatile\s+)?(.+?),\s*ptr(?:\s+addrspace\(\d+\))?\s+' + re.escape(param_ssa) + r'\b'
        )
        pat_store = re.compile(
            r'^store\s+(?:volatile\s+)?(.+?)\s+[^,]+,\s*ptr(?:\s+addrspace\(\d+\))?\s+' + re.escape(param_ssa) + r'\b'
        )
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'load':
                    m = pat_load.match(inst.text)
                    if m:
                        return self.lower_type(m.group(1).strip())
                elif inst.opcode == 'store':
                    m = pat_store.match(inst.text)
                    if m:
                        return self.lower_type(m.group(1).strip())

        if binding.struct_fields:
            members = tuple(self.lower_type(_metal_type_name_to_llvm(f.type_name)) for f in binding.struct_fields)
            offsets = []
            cur = 0
            for m in members:
                cur = _align_up(cur, max(4, m.alignment))
                offsets.append(cur)
                cur += max(4, m.byte_size)
            st_id = self.spv.type_struct(
                [m.spv_id for m in members],
                name=re.sub(r'[^A-Za-z0-9_]', '_', binding.arg_type_name or 'AIRBufferStruct'),
                member_offsets=offsets,
            )
            return _TypeDesc('struct', st_id, members=members, member_offsets=tuple(offsets), byte_size=_align_up(cur, 16), alignment=16)

        return self.lower_type(_metal_type_name_to_llvm(binding.arg_type_name or 'float4'))

    # -- Parameter, Input, Descriptor, and Output Setup ---------------------

    def _setup_interface_and_bindings(self, entry_block: SPIRVBasicBlockBuilder) -> None:
        # Module-level threadgroup (`addrspace(3)`) globals
        for g_name, g_ty_str in self.air_mod.threadgroup_globals.items():
            g_desc = self.lower_type(g_ty_str)
            # Strip `ArrayStride` requirement mismatch: Workgroup variables don't need Block
            var_id = self.spv.global_variable(SC_WORKGROUP, g_desc.spv_id, name=g_name.lstrip('@'))
            self.ptr_chains[g_name] = (SC_WORKGROUP, var_id, g_desc, ())

        inputs_by_param = {inp.param_index: inp for inp in self.ep.inputs}
        used_bindings: set[int] = set()
        builtin_in_vars: dict[int, int] = {}

        for param in self.fn.params:
            inp = inputs_by_param.get(param.index)
            if inp is None:
                # Unannotated fallback parameter (e.g. stitchable/visible function)
                if param.type_str.startswith('ptr'):
                    inp = AIRInputBinding(param_index=param.index, kind='buffer', location_index=param.index)
                else:
                    inp = AIRInputBinding(
                        param_index=param.index,
                        kind='fragment_input' if self.stage == 'fragment' else 'value_param',
                        location_index=param.index,
                    )

            if inp.kind in ('buffer', 'indirect_buffer', 'argument_buffer') or (
                inp.kind == 'function_constant' and param.type_str.startswith('ptr')
            ):
                bind_idx = inp.location_index
                while bind_idx in used_bindings:
                    bind_idx += 1
                used_bindings.add(bind_idx)

                read_only = inp.access == 'read' and not self._buffer_has_writes_or_atomics(param.name)
                if self._buffer_needs_word_addressing(param.name):
                    u32_id = self.spv.type_int(32, 0)
                    rt_arr_id = self.spv.type_runtime_array(u32_id, array_stride=4)
                    block_struct_id = self.spv.type_struct(
                        [rt_arr_id],
                        name=f'WordBufferBlock_{bind_idx}',
                        block=True,
                        member_offsets=[0],
                    )
                    var_id = self.spv.global_variable(
                        SC_STORAGE_BUFFER,
                        block_struct_id,
                        name=inp.arg_name or f'wbuf_{bind_idx}',
                        descriptor_set=self.desc_set,
                        binding=bind_idx,
                        non_writable=read_only,
                    )
                    self.word_buf_chains[param.name] = (var_id, self.spv.const_u32(0), 'i8')
                else:
                    elem_desc = self._infer_buffer_elem_type(param.name, inp)
                    stride = _align_up(max(4, elem_desc.byte_size), max(4, elem_desc.alignment))
                    rt_arr_id = self.spv.type_runtime_array(elem_desc.spv_id, array_stride=stride)
                    block_struct_id = self.spv.type_struct(
                        [rt_arr_id],
                        name=f'BufferBlock_{bind_idx}',
                        block=True,
                        member_offsets=[0],
                    )
                    var_id = self.spv.global_variable(
                        SC_STORAGE_BUFFER,
                        block_struct_id,
                        name=inp.arg_name or f'buf_{bind_idx}',
                        descriptor_set=self.desc_set,
                        binding=bind_idx,
                        non_writable=read_only,
                    )
                    self.ptr_chains[param.name] = (SC_STORAGE_BUFFER, var_id, elem_desc, (self.spv.const_u32(0),))

                self.descriptor_specs.append(
                    DescriptorBindingSpec(
                        stage=self.stage,
                        kind='buffer',
                        metal_index=inp.location_index,
                        descriptor_set=self.desc_set,
                        binding=bind_idx,
                        access=inp.access,
                        name=inp.arg_name or f'buffer{bind_idx}',
                    )
                )

            elif inp.kind == 'threadgroup':
                u32_arr = self.lower_type('[256 x i32]')
                var_id = self.spv.global_variable(SC_WORKGROUP, u32_arr.spv_id, name=inp.arg_name or f'tg_{inp.location_index}')
                self.ptr_chains[param.name] = (SC_WORKGROUP, var_id, u32_arr, ())

            elif inp.kind == 'texture':
                dim, arrayed, is_depth = _infer_texture_shape(inp.arg_type_name, self.fn, param.name)
                vk_binding = TEXTURE_BINDING_BASE + inp.location_index
                while vk_binding in used_bindings:
                    vk_binding += 1
                used_bindings.add(vk_binding)

                f32_id = self.spv.type_float(32)
                is_storage_img = inp.access in ('write', 'read_write') or self._texture_has_writes(param.name)
                if is_storage_img:
                    img_ty = self.spv.type_image(
                        f32_id, dim, depth=0, arrayed=arrayed, sampled=2, image_format=IMAGE_FORMAT_RGBA32F
                    )
                    var_id = self.spv.global_variable(
                        SC_UNIFORM_CONSTANT,
                        img_ty,
                        name=inp.arg_name or f'st_tex_{inp.location_index}',
                        descriptor_set=self.desc_set,
                        binding=vk_binding,
                        non_readable=(inp.access == 'write' and not self._texture_has_reads(param.name)),
                    )
                    self.texture_vars[param.name] = _TextureBindingInfo(
                        var_id=var_id, sampled_img_ty=0, raw_img_ty=img_ty, dim=dim, arrayed=arrayed, depth=0, sampled=2
                    )
                else:
                    img_ty = self.spv.type_image(
                        f32_id, dim, depth=is_depth, arrayed=arrayed, sampled=1, image_format=IMAGE_FORMAT_UNKNOWN
                    )
                    sampled_img_ty = self.spv.type_sampled_image(img_ty)
                    var_id = self.spv.global_variable(
                        SC_UNIFORM_CONSTANT,
                        sampled_img_ty,
                        name=inp.arg_name or f'tex_{inp.location_index}',
                        descriptor_set=self.desc_set,
                        binding=vk_binding,
                    )
                    self.texture_vars[param.name] = _TextureBindingInfo(
                        var_id=var_id, sampled_img_ty=sampled_img_ty, raw_img_ty=img_ty,
                        dim=dim, arrayed=arrayed, depth=is_depth, sampled=1,
                    )
                if not param.type_str.startswith('ptr'):
                    t_param_desc = self.lower_type(param.type_str)
                    self.ssa_values[param.name] = self.spv.const_null(t_param_desc.spv_id)
                    self.ssa_types[param.name] = t_param_desc
                self.descriptor_specs.append(
                    DescriptorBindingSpec(
                        stage=self.stage,
                        kind='texture',
                        metal_index=inp.location_index,
                        descriptor_set=self.desc_set,
                        binding=vk_binding,
                        access=inp.access,
                        name=inp.arg_name or f'texture{inp.location_index}',
                    )
                )

            elif inp.kind == 'sampler':
                if not param.type_str.startswith('ptr'):
                    p_desc = self.lower_type(param.type_str)
                    self.ssa_values[param.name] = self.spv.const_null(p_desc.spv_id)
                    self.ssa_types[param.name] = p_desc
                continue

            elif inp.kind == 'function_constant':
                p_desc = self.lower_type(param.type_str)
                spec_id = inp.location_index
                if p_desc.kind == 'bool':
                    cid = self.spv.spec_const_bool(spec_id, False, name=inp.arg_name)
                elif p_desc.kind == 'int':
                    cid = self.spv.spec_const_u32(spec_id, 0, name=inp.arg_name)
                elif p_desc.kind == 'float':
                    cid = self.spv.spec_const_f32(spec_id, 0.0, name=inp.arg_name)
                else:
                    cid = self.spv.const_null(p_desc.spv_id)
                self.ssa_values[param.name] = cid
                self.ssa_types[param.name] = p_desc

            elif inp.kind == 'value_param':
                # Stitchable / compute value parameter: synthesize default null/spec value or uniform load
                p_desc = self.lower_type(param.type_str)
                if p_desc.kind == 'float':
                    cid = self.spv.spec_const_f32(100 + param.index, 0.0, name=inp.arg_name)
                elif p_desc.kind == 'int':
                    cid = self.spv.spec_const_u32(100 + param.index, 0, name=inp.arg_name)
                elif p_desc.kind == 'bool':
                    cid = self.spv.spec_const_bool(100 + param.index, False, name=inp.arg_name)
                else:
                    cid = self.spv.const_null(p_desc.spv_id)
                self.ssa_values[param.name] = cid
                self.ssa_types[param.name] = p_desc

            elif inp.kind in ('vertex_id', 'instance_id', 'base_vertex', 'base_instance', 'amplification_id'):
                target_desc = self.lower_type(param.type_str)
                u32_desc = self.lower_type('i32')
                builtin_code = BUILTIN_VERTEX_INDEX if 'vertex' in inp.kind else BUILTIN_INSTANCE_INDEX
                if self.stage != 'vertex':
                    # Fallback if amplification_id appears in non-vertex
                    self.ssa_values[param.name] = self.spv.const_null(target_desc.spv_id)
                    self.ssa_types[param.name] = target_desc
                else:
                    if builtin_code in builtin_in_vars:
                        var_id = builtin_in_vars[builtin_code]
                    else:
                        var_id = self.spv.global_variable(SC_INPUT, u32_desc.spv_id, name=inp.arg_name or inp.kind, builtin=builtin_code)
                        self.interface_ids.append(var_id)
                        builtin_in_vars[builtin_code] = var_id
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                    self.ssa_values[param.name] = val_id
                    self.ssa_types[param.name] = target_desc

            elif inp.kind == 'position' and self.stage == 'fragment':
                v4_desc = self.lower_type('<4 x float>')
                var_id = self.spv.global_variable(SC_INPUT, v4_desc.spv_id, name='gl_FragCoord', builtin=BUILTIN_FRAG_COORD)
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, v4_desc.spv_id, var_id)
                p_desc = self.lower_type(param.type_str)
                if p_desc.kind == 'vec' and p_desc.count < 4:
                    lanes = list(range(p_desc.count))
                    val_id = self.spv.emit_result(entry_block, OP_VECTOR_SHUFFLE, p_desc.spv_id, val_id, val_id, *lanes)
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = p_desc

            elif inp.kind == 'front_facing' and self.stage == 'fragment':
                b_desc = self.lower_type('i1')
                var_id = self.spv.global_variable(SC_INPUT, b_desc.spv_id, name='gl_FrontFacing', builtin=BUILTIN_FRONT_FACING)
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, b_desc.spv_id, var_id)
                p_desc = self.lower_type(param.type_str)
                if p_desc.kind == 'int':
                    val_id = self.spv.emit_result(entry_block, OP_SELECT, p_desc.spv_id, val_id, self.spv.const_u32(1), self.spv.const_u32(0))
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = p_desc

            elif inp.kind == 'point_coord' and self.stage == 'fragment':
                v2_desc = self.lower_type('<2 x float>')
                var_id = self.spv.global_variable(SC_INPUT, v2_desc.spv_id, name='gl_PointCoord', builtin=BUILTIN_POINT_COORD)
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, v2_desc.spv_id, var_id)
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = v2_desc

            elif inp.kind == 'sample_id' and self.stage == 'fragment':
                u32_desc = self.lower_type('i32')
                # Avoid requiring SampleRateShading capability unless needed: provide spec constant 0
                cid = self.spv.spec_const_u32(250, 0, name='sample_id')
                self.ssa_values[param.name] = cid
                self.ssa_types[param.name] = u32_desc

            elif inp.kind in ('fragment_input', 'vertex_input', 'stage_in'):
                if param.type_str.startswith('ptr'):
                    # Pointer `stage_in` (e.g. compute `RealityCoreDeformation` `renormalizeV2`) -> StorageBuffer!
                    bind_idx = 28
                    while bind_idx in used_bindings:
                        bind_idx += 1
                    used_bindings.add(bind_idx)
                    u32_id = self.spv.type_int(32, 0)
                    rt_arr_id = self.spv.type_runtime_array(u32_id, array_stride=4)
                    block_struct_id = self.spv.type_struct([rt_arr_id], name=f'StageInBlock_{bind_idx}', block=True, member_offsets=[0])
                    var_id = self.spv.global_variable(
                        SC_STORAGE_BUFFER, block_struct_id, name='stage_in_buf', descriptor_set=self.desc_set, binding=bind_idx
                    )
                    self.word_buf_chains[param.name] = (var_id, self.spv.const_u32(0), 'i8')
                elif self.stage == 'compute':
                    # GLCompute forbids Location-decorated SC_INPUT variables: synthesize neutral/spec value
                    p_desc = self.lower_type(param.type_str)
                    self.ssa_values[param.name] = self.spv.const_null(p_desc.spv_id)
                    self.ssa_types[param.name] = p_desc
                else:
                    p_desc = self.lower_type(param.type_str)
                    is_int_or_bool_in_frag = self.stage == 'fragment' and (
                        p_desc.kind in ('int', 'bool')
                        or (p_desc.kind == 'vec' and p_desc.elem is not None and p_desc.elem.kind in ('int', 'bool'))
                        or p_desc.kind in ('struct', 'array')
                    )
                    var_id = self.spv.global_variable(
                        SC_INPUT,
                        p_desc.spv_id,
                        name=inp.arg_name or f'in_{inp.location_index}',
                        location=inp.location_index,
                        flat=(inp.interpolation == 'flat' or is_int_or_bool_in_frag),
                        no_perspective=(inp.interpolation == 'no_perspective' and not is_int_or_bool_in_frag),
                    )
                    self.interface_ids.append(var_id)
                    val_id = self.spv.emit_result(entry_block, OP_LOAD, p_desc.spv_id, var_id)
                    self.ssa_values[param.name] = val_id
                    self.ssa_types[param.name] = p_desc
                    self.stage_in_specs.append(
                        StageIOSpec(location=inp.location_index, type_str=param.type_str, name=inp.arg_name or f'in_{inp.location_index}')
                    )

            elif inp.kind in (
                'thread_position_in_grid',
                'thread_position_in_threadgroup',
                'threadgroup_position_in_grid',
                'threads_per_threadgroup',
                'threadgroups_per_grid',
                'threads_per_grid',
                'thread_index_in_threadgroup',
                'thread_index_in_simdgroup',
                'simdgroup_index_in_threadgroup',
                'threads_per_simdgroup',
            ):
                target_desc = self.lower_type(param.type_str)
                if inp.kind in ('thread_index_in_threadgroup', 'thread_index_in_simdgroup', 'simdgroup_index_in_threadgroup', 'threads_per_simdgroup'):
                    if inp.kind == 'threads_per_simdgroup':
                        val_id = self.spv.const_u32(32)
                    else:
                        u32_desc = self.lower_type('i32')
                        var_id = self.spv.global_variable(SC_INPUT, u32_desc.spv_id, name=inp.kind, builtin=BUILTIN_LOCAL_INVOCATION_INDEX)
                        self.interface_ids.append(var_id)
                        val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                        if inp.kind == 'thread_index_in_simdgroup':
                            val_id = self.spv.emit_result(entry_block, OP_BITWISE_AND, u32_desc.spv_id, val_id, self.spv.const_u32(31))
                        elif inp.kind == 'simdgroup_index_in_threadgroup':
                            val_id = self.spv.emit_result(entry_block, OP_SHIFT_RIGHT_LOGICAL, u32_desc.spv_id, val_id, self.spv.const_u32(5))
                    self.ssa_values[param.name] = val_id
                    self.ssa_types[param.name] = target_desc
                else:
                    v3u_desc = self.lower_type('<3 x i32>')
                    if inp.kind == 'threads_per_threadgroup':
                        wgx, wgy, wgz = self.ep.workgroup_size
                        vec3_val = self.spv.const_composite(
                            v3u_desc.spv_id, [self.spv.const_u32(wgx), self.spv.const_u32(wgy), self.spv.const_u32(wgz)]
                        )
                    elif inp.kind == 'threads_per_grid':
                        var_id = self.spv.global_variable(SC_INPUT, v3u_desc.spv_id, name='num_wg', builtin=BUILTIN_NUM_WORKGROUPS)
                        self.interface_ids.append(var_id)
                        nwg = self.spv.emit_result(entry_block, OP_LOAD, v3u_desc.spv_id, var_id)
                        wgx, wgy, wgz = self.ep.workgroup_size
                        wgs = self.spv.const_composite(
                            v3u_desc.spv_id, [self.spv.const_u32(wgx), self.spv.const_u32(wgy), self.spv.const_u32(wgz)]
                        )
                        vec3_val = self.spv.emit_result(entry_block, OP_I_MUL, v3u_desc.spv_id, nwg, wgs)
                    else:
                        builtin_map = {
                            'thread_position_in_grid': BUILTIN_GLOBAL_INVOCATION_ID,
                            'thread_position_in_threadgroup': BUILTIN_LOCAL_INVOCATION_ID,
                            'threadgroup_position_in_grid': BUILTIN_WORKGROUP_ID,
                            'threadgroups_per_grid': BUILTIN_NUM_WORKGROUPS,
                        }
                        var_id = self.spv.global_variable(
                            SC_INPUT, v3u_desc.spv_id, name=inp.kind, builtin=builtin_map[inp.kind]
                        )
                        self.interface_ids.append(var_id)
                        vec3_val = self.spv.emit_result(entry_block, OP_LOAD, v3u_desc.spv_id, var_id)

                    if target_desc.kind == 'int':
                        extracted = self.spv.emit_result(entry_block, OP_COMPOSITE_EXTRACT, target_desc.spv_id, vec3_val, 0)
                        self.ssa_values[param.name] = extracted
                    elif target_desc.kind == 'vec' and target_desc.count == 2:
                        shuf = self.spv.emit_result(entry_block, OP_VECTOR_SHUFFLE, target_desc.spv_id, vec3_val, vec3_val, 0, 1)
                        self.ssa_values[param.name] = shuf
                    else:
                        self.ssa_values[param.name] = vec3_val
                    self.ssa_types[param.name] = target_desc

            else:
                # Unknown auxiliary input metadata: if `ptr`, bind as WordBuffer; else neutral constant
                if param.type_str.startswith('ptr'):
                    bind_idx = 20
                    while bind_idx in used_bindings:
                        bind_idx += 1
                    used_bindings.add(bind_idx)
                    u32_id = self.spv.type_int(32, 0)
                    rt_arr_id = self.spv.type_runtime_array(u32_id, array_stride=4)
                    blk_st = self.spv.type_struct([rt_arr_id], name=f'AuxPtrBlock_{bind_idx}', block=True, member_offsets=[0])
                    var_id = self.spv.global_variable(
                        SC_STORAGE_BUFFER, blk_st, name=f'aux_buf_{bind_idx}', descriptor_set=self.desc_set, binding=bind_idx
                    )
                    self.word_buf_chains[param.name] = (var_id, self.spv.const_u32(0), 'i8')
                    self.ssa_values[param.name] = self.spv.const_u32(0)
                    self.ssa_types[param.name] = self.lower_type(param.type_str)
                elif self.stage == 'compute':
                    # GLCompute forbids Location-decorated SC_INPUT variables: synthesize neutral/spec value
                    p_desc = self.lower_type(param.type_str)
                    self.ssa_values[param.name] = self.spv.const_null(p_desc.spv_id)
                    self.ssa_types[param.name] = p_desc
                else:
                    p_desc = self.lower_type(param.type_str)
                    self.ssa_values[param.name] = self.spv.const_null(p_desc.spv_id)
                    self.ssa_types[param.name] = p_desc

        # Setup stage outputs
        ret_desc = self.lower_type(self.fn.return_type)
        if ret_desc.kind == 'void':
            return

        if self.stage == 'compute':
            # Stitchable/visible compute function returning a value: store into StorageBuffer at binding 31
            ret_bind = 31
            while ret_bind in used_bindings:
                ret_bind += 1
            stride = _align_up(max(4, ret_desc.byte_size), max(4, ret_desc.alignment))
            rt_arr = self.spv.type_runtime_array(ret_desc.spv_id, array_stride=stride)
            blk_st = self.spv.type_struct([rt_arr], name='ComputeReturnBlock', block=True, member_offsets=[0])
            self.compute_return_var_id = self.spv.global_variable(
                SC_STORAGE_BUFFER, blk_st, name='compute_ret', descriptor_set=self.desc_set, binding=ret_bind
            )
            return

        if len(self.ep.outputs) <= 1 and ret_desc.kind != 'struct':
            out = self.ep.outputs[0] if self.ep.outputs else AIROutputBinding(
                kind='position' if self.stage == 'vertex' else 'render_target',
                type_name='float4',
                name='out0',
                index=0,
            )
            self._register_single_output(out, ret_desc)
        elif ret_desc.kind == 'struct':
            outs = self.ep.outputs
            if not outs:
                # Synthesize default outputs matching struct members
                outs = [
                    AIROutputBinding(
                        kind='position' if (self.stage == 'vertex' and i == 0) else ('vertex_output' if self.stage == 'vertex' else 'render_target'),
                        type_name='float4',
                        name=f'out{i}',
                        index=max(0, i - 1) if self.stage == 'vertex' else i,
                    )
                    for i in range(len(ret_desc.members))
                ]
            for idx, member_desc in enumerate(ret_desc.members):
                out = outs[idx] if idx < len(outs) else AIROutputBinding(
                    kind='vertex_output' if self.stage == 'vertex' else 'render_target',
                    type_name='float4',
                    name=f'out{idx}',
                    index=idx,
                )
                self._register_single_output(out, member_desc)
        else:
            for out in self.ep.outputs:
                self._register_single_output(out, ret_desc)

    def _register_single_output(self, out: AIROutputBinding, ty_desc: _TypeDesc) -> None:
        if out.kind == 'position':
            v4f = self.lower_type('<4 x float>')
            var_id = self.spv.global_variable(SC_OUTPUT, v4f.spv_id, name='gl_Position', builtin=BUILTIN_POSITION)
            self.interface_ids.append(var_id)
            self.output_targets.append(('position', var_id, v4f))
        elif out.kind == 'point_size':
            f32 = self.lower_type('float')
            var_id = self.spv.global_variable(SC_OUTPUT, f32.spv_id, name='gl_PointSize', builtin=BUILTIN_POINT_SIZE)
            self.interface_ids.append(var_id)
            self.output_targets.append(('point_size', var_id, f32))
        elif out.kind == 'depth':
            f32 = self.lower_type('float')
            var_id = self.spv.global_variable(SC_OUTPUT, f32.spv_id, name='gl_FragDepth', builtin=BUILTIN_FRAG_DEPTH)
            self.interface_ids.append(var_id)
            self.output_targets.append(('depth', var_id, f32))
        else:
            is_int_in_vert = self.stage == 'vertex' and (
                ty_desc.kind in ('int', 'bool')
                or (ty_desc.kind == 'vec' and ty_desc.elem is not None and ty_desc.elem.kind in ('int', 'bool'))
            )
            used_locs = {spec.location for spec in self.stage_out_specs}
            loc = out.index
            while loc in used_locs:
                loc += 1
            var_id = self.spv.global_variable(
                SC_OUTPUT,
                ty_desc.spv_id,
                name=out.name or f'out_{loc}',
                location=loc,
                flat=is_int_in_vert,
            )
            self.interface_ids.append(var_id)
            self.output_targets.append((out.kind, var_id, ty_desc))
            self.stage_out_specs.append(StageIOSpec(location=loc, type_str=out.type_name, name=out.name))

    def _ssa_is_used(self, ssa_name: str) -> bool:
        pat = re.compile(re.escape(ssa_name) + r'(?![A-Za-z0-9_.$])')
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if pat.search(inst.text):
                    return True
        return False

    def _buffer_has_writes_or_atomics(self, param_ssa: str) -> bool:
        derived = {param_ssa}
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode in ('getelementptr', 'bitcast', 'addrspacecast') and inst.result:
                    for d in list(derived):
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            derived.add(inst.result)
                elif inst.opcode == 'store' or '@air.atomic.' in inst.text:
                    for d in derived:
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            return True
        return False

    def _derived_texture_ssas(self, param_ssa: str) -> set[str]:
        derived = {param_ssa}
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if inst.opcode == 'extractvalue' and inst.result:
                    for d in list(derived):
                        if re.search(re.escape(d) + r'(?![A-Za-z0-9_.$])', inst.text):
                            derived.add(inst.result)
        return derived

    def _texture_has_writes(self, param_ssa: str) -> bool:
        derived = self._derived_texture_ssas(param_ssa)
        pat = re.compile('(?:' + '|'.join(re.escape(d) for d in derived) + r')(?![A-Za-z0-9_.$])')
        return any(
            '@air.write_texture_' in inst.text and pat.search(inst.text)
            for blk in self.fn.blocks for inst in blk.instructions
        )

    def _texture_has_reads(self, param_ssa: str) -> bool:
        derived = self._derived_texture_ssas(param_ssa)
        pat = re.compile('(?:' + '|'.join(re.escape(d) for d in derived) + r')(?![A-Za-z0-9_.$])')
        return any(
            ('@air.read_texture_' in inst.text or '@air.sample_texture_' in inst.text or '@air.gather_' in inst.text)
            and pat.search(inst.text)
            for blk in self.fn.blocks for inst in blk.instructions
        )

    # -- Value & Constant Resolution ----------------------------------------

    def resolve_value(self, token: str, expected_type: _TypeDesc) -> int:
        tok = token.strip()
        while True:
            s2 = re.sub(r'^(?:noundef|nocapture|readonly|readnone|nonnull|signext|zeroext|inreg|align\s+\d+|dereferenceable\(\d+\))\s+', '', tok).strip()
            if s2 == tok:
                break
            tok = s2

        if tok in self.ssa_values:
            return self.ssa_values[tok]

        if tok in ('undef', 'poison'):
            return self.spv.undef_value(expected_type.spv_id)
        if tok in ('zeroinitializer', 'null'):
            return self.spv.const_null(expected_type.spv_id)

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
            return self.spv.const_u32(int(tok, 0))

        if expected_type.kind == 'float':
            return self.spv.const_f32(_parse_float_literal(tok))

        # LLVM 20 uniform vector `splat (<ty> <scalar>)` constant syntax
        if expected_type.kind in ('vec', 'array') and tok.startswith('splat'):
            assert expected_type.elem is not None
            m_sp = re.match(r'^splat\s*\((.+)\)$', tok)
            if m_sp:
                _, inner_val = self._split_type_and_value(m_sp.group(1).strip())
                elem_id = self.resolve_value(inner_val, expected_type.elem)
                return self.spv.const_composite(expected_type.spv_id, [elem_id] * expected_type.count)

        if expected_type.kind in ('vec', 'array') and tok.startswith(('<', '[')) and tok.endswith(('>', ']')):
            assert expected_type.elem is not None
            inner = tok[1:-1].strip()
            elem_tokens = split_top_level(inner, ',')
            elem_ids: list[int] = []
            for etok in elem_tokens:
                _, val_str = self._split_type_and_value(etok)
                elem_ids.append(self.resolve_value(val_str, expected_type.elem))
            if all(etok.endswith(('undef', 'poison')) for etok in elem_tokens):
                return self.spv.undef_value(expected_type.spv_id)
            return self.spv.const_composite(expected_type.spv_id, elem_ids)

        if expected_type.kind == 'struct' and tok.startswith(('<{', '{')):
            packed = tok.startswith('<{')
            inner = tok[2:-2].strip() if packed else tok[1:-1].strip()
            elem_tokens = split_top_level(inner, ',')
            elem_ids = []
            for idx_m, m_desc in enumerate(expected_type.members):
                if idx_m < len(elem_tokens):
                    _, val_str = self._split_type_and_value(elem_tokens[idx_m])
                    elem_ids.append(self.resolve_value(val_str, m_desc))
                else:
                    elem_ids.append(self.spv.const_null(m_desc.spv_id))
            return self.spv.const_composite(expected_type.spv_id, elem_ids)

        raise UnsupportedAIRFeatureError(f'Cannot resolve AIR value {tok!r} of type {expected_type.kind}')

    # -- CFG Normalization, RPO Ordering, & Structured Merge Analysis -------

    @staticmethod
    def _extract_block_succs(blocks: Sequence[AIRBasicBlock]) -> dict[str, list[str]]:
        known = {b.label for b in blocks}
        succs: dict[str, list[str]] = {b.label: [] for b in blocks}
        for b in blocks:
            if not b.instructions:
                continue
            last = b.instructions[-1]
            if last.opcode == 'br':
                rest = last.text[2:].strip()
                if rest.startswith('label '):
                    lbl = rest.split('%', 1)[1].strip().strip('"')
                    if lbl in known:
                        succs[b.label].append(lbl)
                else:
                    m = re.match(r'^i1\s+[^,]+,\s*label\s+%("?[^,"]+"?),\s*label\s+%("?[^,"]+"?)$', rest)
                    if m:
                        for g in (m.group(1).strip('"'), m.group(2).strip('"')):
                            if g in known and g not in succs[b.label]:
                                succs[b.label].append(g)
            elif last.opcode == 'switch':
                for m_lbl in re.finditer(r'label\s+%("?[^,"\s\]]+"?)', last.text):
                    lbl = m_lbl.group(1).strip('"')
                    if lbl in known and lbl not in succs[b.label]:
                        succs[b.label].append(lbl)
        return succs

    def _order_blocks_rpo(self) -> list[AIRBasicBlock]:
        """Order reachable basic blocks in Reverse Post-Order so dominators precede dominated blocks."""
        orig = list(self.fn.blocks)
        if len(orig) <= 1:
            return orig
        by_lbl = {b.label: b for b in orig}
        succs = self._extract_block_succs(orig)
        visited: set[str] = set()
        post_order: list[str] = []
        stack: list[tuple[str, int]] = [(orig[0].label, 0)]
        visited.add(orig[0].label)
        while stack:
            lbl, idx = stack[-1]
            dsts = succs.get(lbl, [])
            if idx < len(dsts):
                stack[-1] = (lbl, idx + 1)
                nxt = dsts[idx]
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, 0))
            else:
                stack.pop()
                post_order.append(lbl)
        post_order.reverse()
        return [by_lbl[lbl] for lbl in post_order]

    def _analyze_cfg(self, blocks: Sequence[AIRBasicBlock]) -> tuple[dict[str, int], dict[str, tuple[str, str]], dict[str, str]]:
        """Return `(block_order, loop_headers[hdr -> (merge, continue)], selection_merges[blk -> merge])`."""
        order = {b.label: idx for idx, b in enumerate(blocks)}
        succs = self._extract_block_succs(blocks)

        # Identify back-edges `src -> hdr` where `order[src] >= order[hdr]`
        back_latches: dict[str, list[str]] = {}
        for src, dst_list in succs.items():
            for dst in dst_list:
                if order[src] >= order[dst]:
                    back_latches.setdefault(dst, []).append(src)

        loop_headers: dict[str, tuple[str, str]] = {}
        loop_bounds: list[tuple[int, int]] = []
        for hdr, latches in back_latches.items():
            max_latch_idx = max(order[l] for l in latches)
            loop_bounds.append((order[hdr], max_latch_idx))
            cont_lbl = min(latches, key=lambda l: order[l])
            exit_candidates = [
                dst
                for b in blocks[order[hdr]:max_latch_idx + 1]
                for dst in succs[b.label]
                if order[dst] > max_latch_idx
            ]
            if exit_candidates:
                merge_lbl = min(exit_candidates, key=lambda l: order[l])
                loop_headers[hdr] = (merge_lbl, cont_lbl)

        # Forward DAG reachability for selection merge post-dominator lookup
        fwd_reach: dict[str, set[str]] = {}
        for b in reversed(blocks):
            rset = {b.label}
            for dst in succs[b.label]:
                if order[dst] > order[b.label]:
                    rset |= fwd_reach.get(dst, {dst})
            fwd_reach[b.label] = rset

        selection_merges: dict[str, str] = {}
        for b in blocks:
            if b.label in loop_headers or len(succs[b.label]) < 2:
                continue
            b_idx = order[b.label]
            # Loop latch blocks (which have a back-edge to an enclosing loop header) must NOT emit OpSelectionMerge
            if any(order[d] <= b_idx for d in succs[b.label]):
                continue
            # Find innermost enclosing loop `[lo .. hi]`, if any: selection merges must stay `<= hi`
            enclosing = [(lo, hi) for lo, hi in loop_bounds if lo <= b_idx <= hi]
            max_allowed_idx = min(hi for _, hi in enclosing) if enclosing else len(blocks)

            fwd_succs = [d for d in succs[b.label] if order[d] > b_idx]
            in_bound_succs = [d for d in fwd_succs if order[d] <= max_allowed_idx]
            if len(in_bound_succs) >= 2:
                common = {x for x in fwd_reach[in_bound_succs[0]] if order[x] <= max_allowed_idx}
                for d in in_bound_succs[1:]:
                    common &= fwd_reach[d]
                if common:
                    selection_merges[b.label] = min(common, key=lambda l: order[l])
                    continue
            if in_bound_succs:
                continuing = [d for d in in_bound_succs if succs.get(d)]
                if len(continuing) == 1:
                    selection_merges[b.label] = continuing[0]
                else:
                    selection_merges[b.label] = max(in_bound_succs, key=lambda l: order[l])

        return order, loop_headers, selection_merges

    def _split_conditional_loop_headers(self, blocks: list[AIRBasicBlock]) -> list[AIRBasicBlock]:
        """Split any loop header whose conditional branch does not target its loop merge or continue block."""
        order, loop_headers, _ = self._analyze_cfg(blocks)
        succs = self._extract_block_succs(blocks)
        out: list[AIRBasicBlock] = []
        for b in blocks:
            if b.label in loop_headers and len(succs.get(b.label, [])) >= 2:
                m_lbl, c_lbl = loop_headers[b.label]
                b_succs = succs[b.label]
                if m_lbl not in b_succs and c_lbl not in b_succs:
                    phis = [i for i in b.instructions if i.opcode == 'phi']
                    rest = [i for i in b.instructions if i.opcode != 'phi']
                    body_lbl = f'{b.label}_lbody'
                    br_txt = f'br label %{body_lbl}'
                    hdr_blk = AIRBasicBlock(
                        label=b.label,
                        instructions=phis + [AIRInstruction(opcode='br', result=None, raw=br_txt, text=br_txt)],
                    )
                    # Rewrite any `phi` in immediate successors referencing `%b.label` -> `%body_lbl`
                    by_lbl = {x.label: x for x in blocks}
                    pred_pat = re.compile(r',\s*%"?' + re.escape(b.label) + r'"?\s*\]')
                    for s_lbl in b_succs:
                        s_blk = by_lbl.get(s_lbl)
                        if s_blk:
                            for idx_i, s_inst in enumerate(s_blk.instructions):
                                if s_inst.opcode == 'phi':
                                    nt = pred_pat.sub(f', %{body_lbl} ]', s_inst.text)
                                    if nt != s_inst.text:
                                        s_blk.instructions[idx_i] = AIRInstruction(opcode='phi', result=s_inst.result, raw=nt, text=nt)
                    body_blk = AIRBasicBlock(label=body_lbl, instructions=rest)
                    out.append(hdr_blk)
                    out.append(body_blk)
                    continue
            out.append(b)
        return out

    def _split_shared_selection_merges(self, blocks: list[AIRBasicBlock]) -> list[AIRBasicBlock]:
        """Insert trampoline merge blocks so every loop/selection construct has a unique, properly nested merge."""
        tramp_counter = 0
        phi_counter = 0
        for _ in range(48):
            order, loop_headers, selection_merges = self._analyze_cfg(blocks)
            succs = self._extract_block_succs(blocks)
            # Loop Continue Targets cannot simultaneously serve as inner OpSelectionMerge targets
            claimed: set[str] = {c for _m, c in loop_headers.values()}
            split_done = False

            # Process ALL structured headers (both loop headers and selection headers) outermost-first!
            for b in blocks:
                is_loop_hdr = b.label in loop_headers
                is_sel_hdr = b.label in selection_merges
                if not is_loop_hdr and not is_sel_hdr:
                    continue
                m = loop_headers[b.label][0] if is_loop_hdr else selection_merges[b.label]
                if m not in claimed:
                    claimed.add(m)
                    continue

                m_idx = order[m]
                if is_loop_hdr:
                    # Rewrite exits to `m` from inside this loop `[order[b] .. m_idx - 1]` dominated by `b`
                    reach_without_b: set[str] = set()
                else:
                    reach_without_b = set()
                if blocks[0].label != b.label:
                    reach_without_b.add(blocks[0].label)
                    q0 = [blocks[0].label]
                    while q0:
                        c0 = q0.pop()
                        for d0 in succs.get(c0, []):
                            if d0 != b.label and d0 not in reach_without_b:
                                reach_without_b.add(d0)
                                q0.append(d0)

                sub_region: set[str] = {b.label}
                queue = [b.label]
                while queue:
                    cur = queue.pop()
                    for dst in succs.get(cur, []):
                        if order[b.label] < order[dst] < m_idx and dst not in sub_region and dst not in reach_without_b:
                            sub_region.add(dst)
                            queue.append(dst)

                tramp_lbl = f'{m}_tr{tramp_counter}'
                tramp_counter += 1
                tramp_insts: list[AIRInstruction] = []

                # Rewrite terminators inside `sub_region` jumping to `m` -> `tramp_lbl`
                lbl_pat = re.compile(r'label\s+%"?' + re.escape(m) + r'"?(?=$|[\s,\]])')
                by_lbl = {blk.label: blk for blk in blocks}
                rewritten_any = False
                for s_lbl in sub_region:
                    s_blk = by_lbl[s_lbl]
                    if s_blk.instructions:
                        last_i = s_blk.instructions[-1]
                        new_txt, n_rep = lbl_pat.subn(f'label %{tramp_lbl}', last_i.text)
                        if n_rep > 0:
                            s_blk.instructions[-1] = AIRInstruction(
                                opcode=last_i.opcode, result=last_i.result, raw=new_txt, text=new_txt
                            )
                            rewritten_any = True

                if not rewritten_any:
                    claimed.add(m)
                    continue

                # Partition `phi` incoming arms on `m` between `sub_region` and outside predecessors
                m_blk = by_lbl[m]
                new_m_insts: list[AIRInstruction] = []
                for inst in m_blk.instructions:
                    if inst.opcode == 'phi' and inst.result:
                        body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', inst.text[3:].strip())
                        fb = body.find('[')
                        ty_s = body[:fb].strip()
                        _, pairs = self._parse_phi_instruction(inst.text)
                        in_sub = [(v, p) for v, p in pairs if p in sub_region]
                        out_sub = [(v, p) for v, p in pairs if p not in sub_region]
                        if in_sub and out_sub:
                            tr_ssa = f'%_trphi_{phi_counter}'
                            phi_counter += 1
                            tr_txt = f'phi {ty_s} ' + ', '.join(f'[ {v}, %{p} ]' for v, p in in_sub)
                            tramp_insts.append(AIRInstruction(opcode='phi', result=tr_ssa, raw=tr_txt, text=tr_txt))
                            m_arms = out_sub + [(tr_ssa, tramp_lbl)]
                            m_txt = f'phi {ty_s} ' + ', '.join(f'[ {v}, %{p} ]' for v, p in m_arms)
                            new_m_insts.append(AIRInstruction(opcode='phi', result=inst.result, raw=m_txt, text=m_txt))
                            continue
                        if in_sub and not out_sub:
                            tramp_insts.append(inst)
                            continue
                    new_m_insts.append(inst)
                m_blk.instructions = new_m_insts

                br_txt = f'br label %{m}'
                tramp_insts.append(AIRInstruction(opcode='br', result=None, raw=br_txt, text=br_txt))
                tramp_blk = AIRBasicBlock(label=tramp_lbl, instructions=tramp_insts)
                blocks.insert(m_idx, tramp_blk)
                split_done = True
                break

            if not split_done:
                break
        return blocks

    def _propagate_ptr_aliases(self, ptr_aliases: list[tuple[str, str]]) -> None:
        changed = True
        while changed:
            changed = False
            for dst_ssa, src_ssa in ptr_aliases:
                if src_ssa in self.word_buf_chains and dst_ssa not in self.word_buf_chains:
                    self.word_buf_chains[dst_ssa] = self.word_buf_chains[src_ssa]
                    changed = True
                if src_ssa in self.ptr_chains and dst_ssa not in self.ptr_chains:
                    self.ptr_chains[dst_ssa] = self.ptr_chains[src_ssa]
                    changed = True
                if src_ssa in self.texture_vars and dst_ssa not in self.texture_vars:
                    self.texture_vars[dst_ssa] = self.texture_vars[src_ssa]
                    changed = True

    # -- Top-Level Function Translation -------------------------------------

    def translate(self) -> TranslatedShader:
        if not self.fn.blocks:
            raise UnsupportedAIRFeatureError(f'AIR entry point {self.ep.name!r} is a declaration without a body')

        blocks = self._split_shared_selection_merges(
            self._split_conditional_loop_headers(self._order_blocks_rpo())
        )
        self.fn = AIRFunction(
            name=self.fn.name,
            return_type=self.fn.return_type,
            params=self.fn.params,
            blocks=blocks,
            is_declaration=self.fn.is_declaration,
            is_internal=self.fn.is_internal,
        )

        void_id = self.spv.type_void()
        spv_fn = self.spv.new_function(void_id, name='main')
        self.spv_fn = spv_fn

        block_map: dict[str, SPIRVBasicBlockBuilder] = {}
        for air_blk in blocks:
            block_map[air_blk.label] = spv_fn.new_block(f'bb_{air_blk.label}')
            self.cfg_preds[air_blk.label] = []

        entry_spv_blk = block_map[blocks[0].label]
        self._setup_interface_and_bindings(entry_spv_blk)

        ptr_aliases: list[tuple[str, str]] = []
        ptr_offset_phis: list[tuple[str, str, SPIRVBasicBlockBuilder, int, list[tuple[str, str]]]] = []

        # Pre-allocate SSA IDs for all `phi` instructions across all blocks so forward/back-edge uses resolve
        for air_blk in blocks:
            spv_blk = block_map[air_blk.label]
            for inst in air_blk.instructions:
                if inst.opcode == 'phi' and inst.result:
                    phi_ty, pairs = self._parse_phi_instruction(inst.text)
                    if phi_ty.kind == 'ptr':
                        non_undef = [(v, p) for v, p in pairs if v not in ('undef', 'poison', 'null', 'zeroinitializer')]
                        if len(non_undef) == 1:
                            ptr_aliases.append((inst.result, non_undef[0][0]))
                            self.ssa_values[inst.result] = self.spv.const_u32(0)
                            self.ssa_types[inst.result] = phi_ty
                            continue
                        if len(non_undef) >= 2:
                            pid = self.spv.alloc_id(inst.result.lstrip('%'))
                            self.ssa_values[inst.result] = pid
                            self.ssa_types[inst.result] = phi_ty
                            ptr_offset_phis.append((inst.result, air_blk.label, spv_blk, pid, pairs))
                            continue
                        self.ssa_values[inst.result] = self.spv.const_u32(0)
                        self.ssa_types[inst.result] = phi_ty
                        continue
                    pid = self.spv.alloc_id(inst.result.lstrip('%'))
                    self.ssa_values[inst.result] = pid
                    self.ssa_types[inst.result] = phi_ty
                    self.deferred_phis.append((air_blk.label, spv_blk, phi_ty, pid, pairs))

        _order, loop_headers, selection_merges = self._analyze_cfg(blocks)

        for air_blk in blocks:
            self._propagate_ptr_aliases(ptr_aliases)
            for res_ssa, _bl, _sb, pid, pairs in ptr_offset_phis:
                if res_ssa not in self.word_buf_chains:
                    for v_s, _p_s in pairs:
                        if v_s in self.word_buf_chains:
                            self.word_buf_chains[res_ssa] = (self.word_buf_chains[v_s][0], pid, 'i8')
                            break
            spv_blk = block_map[air_blk.label]
            loop_info = loop_headers.get(air_blk.label)
            sel_merge = selection_merges.get(air_blk.label)
            for inst in air_blk.instructions:
                if spv_blk.terminated:
                    break
                if inst.opcode == 'phi':
                    continue
                self._lower_instruction(inst, air_blk.label, spv_blk, block_map, loop_info, sel_merge)
                if ptr_aliases:
                    self._propagate_ptr_aliases(ptr_aliases)
            if not spv_blk.terminated:
                spv_blk.emit_raw(OP_RETURN, is_terminator=True)

        # Patch pointer byte-offset `OpPhi` nodes
        u32_ty = self.lower_type('i32')
        for res_ssa, blk_lbl, spv_blk, pid, raw_pairs in ptr_offset_phis:
            actual_preds = list(dict.fromkeys(self.cfg_preds.get(blk_lbl, [])))
            val_by_pred = {pred_l: val_s for val_s, pred_l in raw_pairs}
            encoded_pairs_p: list[tuple[int, int]] = []
            for pred_l in actual_preds:
                v_s = val_by_pred.get(pred_l, 'undef')
                if v_s in self.word_buf_chains:
                    off_id = self.word_buf_chains[v_s][1]
                else:
                    off_id = self.spv.const_u32(0)
                encoded_pairs_p.append((off_id, block_map[pred_l].label_id))
            if encoded_pairs_p:
                spv_blk.emit_phi(u32_ty.spv_id, pid, encoded_pairs_p)

        # Patch all deferred `OpPhi` nodes matching unique SPIR-V predecessor edges
        for blk_lbl, spv_blk, phi_ty, pid, raw_pairs in self.deferred_phis:
            actual_preds = list(dict.fromkeys(self.cfg_preds.get(blk_lbl, [])))
            val_by_pred = {pred_l: val_s for val_s, pred_l in raw_pairs}
            encoded_pairs: list[tuple[int, int]] = []
            for pred_l in actual_preds:
                if pred_l in val_by_pred:
                    vid = self.resolve_value(val_by_pred[pred_l], phi_ty)
                else:
                    vid = self.spv.undef_value(phi_ty.spv_id)
                encoded_pairs.append((vid, block_map[pred_l].label_id))
            if encoded_pairs:
                spv_blk.emit_phi(phi_ty.spv_id, pid, encoded_pairs)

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

    def _parse_phi_instruction(self, text: str) -> tuple[_TypeDesc, list[tuple[str, str]]]:
        body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', text[3:].strip())
        first_brack = body.find('[')
        if first_brack < 0:
            raise UnsupportedAIRFeatureError(f'Malformed phi instruction: {text!r}')
        ty_str = body[:first_brack].strip()
        phi_ty = self.lower_type(ty_str)
        pairs: list[tuple[str, str]] = []
        for arm in split_top_level(body[first_brack:], ','):
            arm_s = arm.strip()
            if arm_s.startswith('[') and arm_s.endswith(']'):
                inner = arm_s[1:-1].strip()
                vp = split_top_level(inner, ',')
                if len(vp) == 2:
                    val_s = vp[0].strip()
                    pred_s = vp[1].strip().lstrip('%').strip('"')
                    pairs.append((val_s, pred_s))
        return phi_ty, pairs

    def _split_type_and_value(self, typed_operand: str) -> tuple[_TypeDesc, str]:
        s = typed_operand.strip()
        while True:
            s2 = re.sub(
                r'^(?:noundef|nocapture|readonly|readnone|nonnull|signext|zeroext|inreg|noalias|align\s+\d+|dereferenceable(?:_or_null)?\(\d+\))\s+',
                '',
                s,
            ).strip()
            if s2 == s:
                break
            s = s2
        m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\b\s*(.+)$', s)
        if m_ptr:
            v_str = m_ptr.group(2).strip()
            v_tok = v_str.split()[-1].replace('"', '')
            return self.lower_type(m_ptr.group(1)), v_tok
        if s.startswith('%'):
            m_sty = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s+(.+)$', s)
            if m_sty:
                return self.lower_type(m_sty.group(1)), m_sty.group(2).strip()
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
                        return self.lower_type(t_str), v_str
        parts = s.split(None, 1)
        if len(parts) < 2:
            return self.lower_type('i32'), parts[0]
        return self.lower_type(parts[0]), parts[1].strip()

    def _split_raw_llvm_type_and_value(self, typed_operand: str) -> tuple[str, str]:
        s = typed_operand.strip()
        m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\b\s*(.+)$', s)
        if m_ptr:
            return m_ptr.group(1).strip(), m_ptr.group(2).strip().split()[-1].replace('"', '')
        if s.startswith('%'):
            m_sty = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s+(.+)$', s)
            if m_sty:
                return m_sty.group(1), m_sty.group(2).strip()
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
                        return s[:idx + 1].strip(), s[idx + 1:].strip()
        parts = s.split(None, 1)
        return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else '0')

    def _coerce_output_value(self, blk: SPIRVBasicBlockBuilder, val_id: int, src_ty: _TypeDesc, dst_ty: _TypeDesc) -> int:
        if src_ty.spv_id == dst_ty.spv_id:
            return val_id
        if src_ty.kind in ('float', 'int') and dst_ty.kind == 'vec' and dst_ty.elem and dst_ty.elem.spv_id == src_ty.spv_id:
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([val_id] * dst_ty.count))
        if src_ty.kind == 'vec' and dst_ty.kind in ('float', 'int') and src_ty.elem and src_ty.elem.spv_id == dst_ty.spv_id:
            return self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, dst_ty.spv_id, val_id, 0)
        if src_ty.kind == 'array' and dst_ty.kind == 'vec' and src_ty.elem and dst_ty.elem and src_ty.elem.spv_id == dst_ty.elem.spv_id:
            comps = [
                self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, dst_ty.elem.spv_id, val_id, min(i, src_ty.count - 1))
                for i in range(dst_ty.count)
            ]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *comps)
        if src_ty.kind == 'vec' and dst_ty.kind == 'vec' and src_ty.elem and dst_ty.elem and src_ty.elem.spv_id == dst_ty.elem.spv_id:
            if src_ty.count < dst_ty.count:
                zero = self.spv.const_f32(0.0) if dst_ty.elem.kind == 'float' else self.spv.const_u32(0)
                one = self.spv.const_f32(1.0) if dst_ty.elem.kind == 'float' else self.spv.const_u32(1)
                comps = [
                    self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, dst_ty.elem.spv_id, val_id, i)
                    for i in range(src_ty.count)
                ]
                while len(comps) < dst_ty.count:
                    comps.append(one if len(comps) == 3 else zero)
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *comps)
            lanes = list(range(dst_ty.count))
            return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, dst_ty.spv_id, val_id, val_id, *lanes)
        return val_id

    # -- Instruction Lowering -----------------------------------------------

    def _lower_instruction(
        self,
        inst: AIRInstruction,
        cur_label: str,
        blk: SPIRVBasicBlockBuilder,
        block_map: dict[str, SPIRVBasicBlockBuilder],
        loop_info: tuple[str, str] | None,
        sel_merge: str | None,
    ) -> None:
        op = inst.opcode
        txt = inst.text

        # -- Return & Unreachable -------------------------------------------
        if op == 'unreachable':
            blk.emit_raw(OP_UNREACHABLE, is_terminator=True)
            return

        if op == 'ret':
            rest = txt[3:].strip()
            if rest == 'void' or not rest:
                blk.emit_raw(OP_RETURN, is_terminator=True)
                return
            ret_ty, ret_val_str = self._split_type_and_value(rest)
            ret_id = self.resolve_value(ret_val_str, ret_ty)
            if self.compute_return_var_id is not None:
                ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, ret_ty.spv_id)
                z0 = self.spv.const_u32(0)
                ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, self.compute_return_var_id, z0, z0)
                blk.emit_raw(OP_STORE, ac, ret_id)
            elif ret_ty.kind == 'struct':
                for idx, (_kind, out_var_id, out_ty) in enumerate(self.output_targets):
                    if idx < len(ret_ty.members):
                        m_ty = ret_ty.members[idx]
                        field_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m_ty.spv_id, ret_id, idx)
                        coerced = self._coerce_output_value(blk, field_id, m_ty, out_ty)
                        blk.emit_raw(OP_STORE, out_var_id, coerced)
            elif self.output_targets:
                _kind, out_var_id, out_ty = self.output_targets[0]
                coerced = self._coerce_output_value(blk, ret_id, ret_ty, out_ty)
                blk.emit_raw(OP_STORE, out_var_id, coerced)
            blk.emit_raw(OP_RETURN, is_terminator=True)
            return

        # -- Branches & Switch ----------------------------------------------
        if op == 'br':
            rest = txt[2:].strip()
            if rest.startswith('label '):
                lbl = rest.split('%', 1)[1].strip().strip('"')
                if loop_info is not None:
                    m_lbl, c_lbl = loop_info
                    blk.emit_raw(OP_LOOP_MERGE, block_map[m_lbl].label_id, block_map[c_lbl].label_id, LOOP_CONTROL_NONE)
                blk.emit_raw(OP_BRANCH, block_map[lbl].label_id, is_terminator=True)
                self.cfg_preds[lbl].append(cur_label)
                return
            m_cbr = re.match(r'^i1\s+([^,]+),\s*label\s+%("?[^,"]+"?),\s*label\s+%("?[^,"]+"?)$', rest)
            if not m_cbr:
                raise UnsupportedAIRFeatureError(f'Unsupported AIR branch syntax: {txt!r}')
            cond_tok = m_cbr.group(1).strip()
            cond_id = self.resolve_value(cond_tok, self.lower_type('i1'))
            if cond_tok in self.ssa_types and self.ssa_types[cond_tok].kind == 'int':
                cond_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, self.spv.type_bool(), cond_id, self.spv.const_u32(0))
            t_lbl = m_cbr.group(2).strip('"')
            f_lbl = m_cbr.group(3).strip('"')
            if t_lbl == f_lbl:
                if loop_info is not None:
                    m_lbl, c_lbl = loop_info
                    blk.emit_raw(OP_LOOP_MERGE, block_map[m_lbl].label_id, block_map[c_lbl].label_id, LOOP_CONTROL_NONE)
                blk.emit_raw(OP_BRANCH, block_map[t_lbl].label_id, is_terminator=True)
                self.cfg_preds[t_lbl].append(cur_label)
                return
            if loop_info is not None:
                m_lbl, c_lbl = loop_info
                blk.emit_raw(OP_LOOP_MERGE, block_map[m_lbl].label_id, block_map[c_lbl].label_id, LOOP_CONTROL_NONE)
            elif sel_merge is not None:
                blk.emit_raw(OP_SELECTION_MERGE, block_map[sel_merge].label_id, SELECTION_CONTROL_NONE)
            blk.emit_raw(
                OP_BRANCH_CONDITIONAL,
                cond_id,
                block_map[t_lbl].label_id,
                block_map[f_lbl].label_id,
                is_terminator=True,
            )
            self.cfg_preds[t_lbl].append(cur_label)
            self.cfg_preds[f_lbl].append(cur_label)
            return

        if op == 'switch':
            m_sw = re.match(r'^switch\s+([^,]+),\s*label\s+%("?[^,"\s\[]+"?)\s*\[(.*)\]$', txt.strip())
            if not m_sw:
                raise UnsupportedAIRFeatureError(f'Malformed switch instruction: {txt!r}')
            sel_ty, sel_val_s = self._split_type_and_value(m_sw.group(1))
            sel_id = self.resolve_value(sel_val_s, sel_ty)
            def_lbl = m_sw.group(2).strip('"')
            cases_str = m_sw.group(3).strip()
            case_operands: list[int] = []
            seen_targets = [def_lbl]
            for m_case in re.finditer(r'i(\d+)\s+(-?\d+),\s*label\s+%("?[^,"\s\]]+"?)', cases_str):
                bit_w = int(m_case.group(1))
                c_val = int(m_case.group(2)) & ((1 << min(32, bit_w)) - 1)
                c_lbl = m_case.group(3).strip('"')
                case_operands.extend([c_val, block_map[c_lbl].label_id])
                seen_targets.append(c_lbl)
            merge_lbl = sel_merge or def_lbl
            blk.emit_raw(OP_SELECTION_MERGE, block_map[merge_lbl].label_id, SELECTION_CONTROL_NONE)
            blk.emit_raw(OP_SWITCH, sel_id, block_map[def_lbl].label_id, *case_operands, is_terminator=True)
            for tgt in seen_targets:
                self.cfg_preds[tgt].append(cur_label)
            return

        # -- Local Stack Allocation (`alloca`) ------------------------------
        if op == 'alloca':
            body = txt[6:].strip()
            parts = split_top_level(body, ',')
            alloc_ty = self.lower_type(parts[0])
            assert self.spv_fn is not None and inst.result is not None
            var_id = self.spv_fn.add_local_variable(alloc_ty.spv_id, name=inst.result.lstrip('%'))
            self.ptr_chains[inst.result] = (SC_FUNCTION, var_id, alloc_ty, ())
            return

        # -- Binary Float & Integer Ops -------------------------------------
        bin_ops = {
            'fadd': OP_F_ADD, 'fsub': OP_F_SUB, 'fmul': OP_F_MUL, 'fdiv': OP_F_DIV, 'frem': OP_F_REM,
            'add': OP_I_ADD, 'sub': OP_I_SUB, 'mul': OP_I_MUL,
            'udiv': OP_U_DIV, 'sdiv': OP_S_DIV, 'urem': OP_U_MOD, 'srem': OP_S_REM,
            'and': OP_BITWISE_AND, 'or': OP_BITWISE_OR, 'xor': OP_BITWISE_XOR,
            'shl': OP_SHIFT_LEFT_LOGICAL, 'lshr': OP_SHIFT_RIGHT_LOGICAL, 'ashr': OP_SHIFT_RIGHT_ARITHMETIC,
        }
        if op in bin_ops:
            body = txt[len(op):].strip()
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|nuw|nsw|exact|disjoint)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            halves = split_top_level(body, ',')
            raw_ty, lhs_str = self._split_raw_llvm_type_and_value(halves[0])
            ty_desc = self.lower_type(raw_ty)
            rhs_str = halves[1].strip()
            lhs_id = self.resolve_value(lhs_str, ty_desc)
            rhs_id = self.resolve_value(rhs_str, ty_desc)
            if ty_desc.kind == 'vec' and ty_desc.elem is not None:
                if lhs_str in self.ssa_types and self.ssa_types[lhs_str].kind != 'vec':
                    lhs_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty_desc.spv_id, *([lhs_id] * ty_desc.count))
                if rhs_str in self.ssa_types and self.ssa_types[rhs_str].kind != 'vec':
                    rhs_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty_desc.spv_id, *([rhs_id] * ty_desc.count))

            # Mask sub-32-bit unsigned right shifts / divisions so widened 32-bit sign bits don't leak
            sub_m = re.search(r'\bi(8|16)\b', raw_ty)
            if sub_m and op in ('lshr', 'udiv', 'urem'):
                bw = int(sub_m.group(1))
                mask_c = self._splat_u32((1 << bw) - 1, ty_desc)
                lhs_id = self.spv.emit_result(blk, OP_BITWISE_AND, ty_desc.spv_id, lhs_id, mask_c)
                if op in ('udiv', 'urem'):
                    rhs_id = self.spv.emit_result(blk, OP_BITWISE_AND, ty_desc.spv_id, rhs_id, mask_c)

            if ty_desc.kind == 'bool' or (ty_desc.kind == 'vec' and ty_desc.elem is not None and ty_desc.elem.kind == 'bool'):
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
                s_rhs = self.spv.emit_result(blk, OP_BITCAST, s_ty, rhs_id) if op != 'ashr' else rhs_id
                tmp = self.spv.emit_result(blk, bin_ops[op], s_ty, s_lhs, s_rhs)
                res_id = self.spv.emit_result(blk, OP_BITCAST, ty_desc.spv_id, tmp)
            else:
                res_id = self.spv.emit_result(blk, bin_ops[op], ty_desc.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = ty_desc
            return

        if op == 'fneg':
            body = txt[4:].strip()
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            ty_desc, val_str = self._split_type_and_value(body)
            val_id = self.resolve_value(val_str, ty_desc)
            res_id = self.spv.emit_result(blk, OP_F_NEGATE, ty_desc.spv_id, val_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = ty_desc
            return

        if op == 'freeze':
            _, val_str = self._split_type_and_value(txt[6:].strip())
            ty_desc, _ = self._split_type_and_value(txt[6:].strip())
            assert inst.result is not None
            self.ssa_values[inst.result] = self.resolve_value(val_str, ty_desc)
            self.ssa_types[inst.result] = ty_desc
            return

        # -- Casts & Extensions ---------------------------------------------
        if op in ('zext', 'sext', 'trunc', 'uitofp', 'sitofp', 'fptoui', 'fptosi', 'fpext', 'fptrunc', 'bitcast', 'addrspacecast', 'ptrtoint', 'inttoptr'):
            body = re.sub(r'^(?:nneg|nuw|nsw)\s+', '', txt[len(op):].strip())
            src_part, dst_ty_str = body.rsplit(' to ', 1)
            raw_src_ty, src_val_str = self._split_raw_llvm_type_and_value(src_part)
            src_ty = self.lower_type(raw_src_ty)
            dst_ty = self.lower_type(dst_ty_str)

            # Propagate pointer chains through `bitcast` / `addrspacecast`
            if op in ('bitcast', 'addrspacecast') and (src_val_str in self.ptr_chains or src_val_str in self.word_buf_chains):
                assert inst.result is not None
                if src_val_str in self.ptr_chains:
                    self.ptr_chains[inst.result] = self.ptr_chains[src_val_str]
                if src_val_str in self.word_buf_chains:
                    self.word_buf_chains[inst.result] = self.word_buf_chains[src_val_str]
                return

            src_id = self.resolve_value(src_val_str, src_ty)

            if op == 'zext' and src_ty.kind in ('bool', 'vec') and (src_ty.kind == 'bool' or (src_ty.elem and src_ty.elem.kind == 'bool')):
                one = self._splat_u32(1, dst_ty)
                zero = self._splat_u32(0, dst_ty)
                res_id = self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, one, zero)
            elif op == 'sext' and src_ty.kind in ('bool', 'vec') and (src_ty.kind == 'bool' or (src_ty.elem and src_ty.elem.kind == 'bool')):
                all_ones = self._splat_u32(0xFFFFFFFF, dst_ty)
                zero = self._splat_u32(0, dst_ty)
                res_id = self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, all_ones, zero)
            elif op == 'trunc' and dst_ty.kind in ('bool', 'vec') and (dst_ty.kind == 'bool' or (dst_ty.elem and dst_ty.elem.kind == 'bool')):
                one = self._splat_u32(1, src_ty)
                zero = self._splat_u32(0, src_ty)
                masked = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, one)
                res_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, masked, zero)
            elif op == 'zext':
                m_bw = re.search(r'\bi(8|16)\b', raw_src_ty)
                if m_bw:
                    bw = int(m_bw.group(1))
                    res_id = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, src_id, self._splat_u32((1 << bw) - 1, dst_ty))
                else:
                    res_id = src_id
            elif op == 'sext':
                m_bw = re.search(r'\bi(8|16)\b', raw_src_ty)
                if m_bw:
                    bw = int(m_bw.group(1))
                    sh = self._splat_u32(32 - bw, dst_ty)
                    shl_id = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, src_id, sh)
                    s_ty = self._signed_equiv(dst_ty)
                    s_shl = self.spv.emit_result(blk, OP_BITCAST, s_ty, shl_id)
                    s_ext = self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s_ty, s_shl, sh)
                    res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, s_ext)
                else:
                    res_id = src_id
            elif op == 'uitofp':
                if src_ty.kind == 'bool':
                    src_id = self.spv.emit_result(blk, OP_SELECT, self.spv.type_int(32, 0), src_id, self.spv.const_u32(1), self.spv.const_u32(0))
                else:
                    m_bw = re.search(r'\bi(8|16)\b', raw_src_ty)
                    if m_bw:
                        src_id = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, self._splat_u32((1 << int(m_bw.group(1))) - 1, src_ty))
                res_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, dst_ty.spv_id, src_id)
            elif op == 'sitofp':
                m_bw = re.search(r'\bi(8|16)\b', raw_src_ty)
                s_ty = self._signed_equiv(src_ty)
                if m_bw:
                    sh = self._splat_u32(32 - int(m_bw.group(1)), src_ty)
                    shl_id = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, src_ty.spv_id, src_id, sh)
                    s_shl = self.spv.emit_result(blk, OP_BITCAST, s_ty, shl_id)
                    s_val = self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s_ty, s_shl, sh)
                else:
                    s_val = self.spv.emit_result(blk, OP_BITCAST, s_ty, src_id)
                res_id = self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, s_val)
            elif op == 'fptoui':
                res_id = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, dst_ty.spv_id, src_id)
            elif op == 'fptosi':
                s_ty = self._signed_equiv(dst_ty)
                tmp = self.spv.emit_result(blk, OP_CONVERT_F_TO_S, s_ty, src_id)
                res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, tmp)
            elif op == 'bitcast':
                res_id = self._lower_value_bitcast(blk, src_id, raw_src_ty, src_ty, dst_ty_str.strip(), dst_ty)
            else:
                res_id = src_id
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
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
            raw_val_ty, lhs_str = self._split_raw_llvm_type_and_value(halves[0])
            val_ty = self.lower_type(raw_val_ty)
            rhs_str = halves[1].strip()
            lhs_id = self.resolve_value(lhs_str, val_ty)
            rhs_id = self.resolve_value(rhs_str, val_ty)

            bool_ty = self.lower_type('i1')
            res_ty = (
                _TypeDesc('vec', self.spv.type_vector(bool_ty.spv_id, val_ty.count), elem=bool_ty, count=val_ty.count)
                if val_ty.kind == 'vec'
                else bool_ty
            )
            if op == 'fcmp':
                if pred == 'true':
                    res_id = self.resolve_value('true', res_ty)
                elif pred == 'false':
                    res_id = self.resolve_value('false', res_ty)
                elif pred == 'ord':
                    n1 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, lhs_id)
                    n2 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, rhs_id)
                    any_n = self.spv.emit_result(blk, OP_LOGICAL_OR, res_ty.spv_id, n1, n2)
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_NOT, res_ty.spv_id, any_n)
                elif pred == 'uno':
                    n1 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, lhs_id)
                    n2 = self.spv.emit_result(blk, OP_IS_NAN, res_ty.spv_id, rhs_id)
                    res_id = self.spv.emit_result(blk, OP_LOGICAL_OR, res_ty.spv_id, n1, n2)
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
                if val_ty.kind == 'bool' or (val_ty.kind == 'vec' and val_ty.elem and val_ty.elem.kind == 'bool'):
                    b_op = OP_LOGICAL_EQUAL if pred == 'eq' else OP_LOGICAL_NOT_EQUAL
                    res_id = self.spv.emit_result(blk, b_op, res_ty.spv_id, lhs_id, rhs_id)
                else:
                    m_bw = re.search(r'\bi(8|16)\b', raw_val_ty)
                    if m_bw:
                        bw = int(m_bw.group(1))
                        if pred.startswith('s'):
                            sh = self._splat_u32(32 - bw, val_ty)
                            s_ty = self._signed_equiv(val_ty)
                            lhs_id = self.spv.emit_result(blk, OP_BITCAST, val_ty.spv_id, self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s_ty, self.spv.emit_result(blk, OP_BITCAST, s_ty, self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, val_ty.spv_id, lhs_id, sh)), sh))
                            rhs_id = self.spv.emit_result(blk, OP_BITCAST, val_ty.spv_id, self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s_ty, self.spv.emit_result(blk, OP_BITCAST, s_ty, self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, val_ty.spv_id, rhs_id, sh)), sh))
                        else:
                            mask_c = self._splat_u32((1 << bw) - 1, val_ty)
                            lhs_id = self.spv.emit_result(blk, OP_BITWISE_AND, val_ty.spv_id, lhs_id, mask_c)
                            rhs_id = self.spv.emit_result(blk, OP_BITWISE_AND, val_ty.spv_id, rhs_id, mask_c)
                    i_map = {
                        'eq': OP_I_EQUAL, 'ne': OP_I_NOT_EQUAL,
                        'ult': OP_U_LESS_THAN, 'ule': OP_U_LESS_THAN_EQUAL,
                        'ugt': OP_U_GREATER_THAN, 'uge': OP_U_GREATER_THAN_EQUAL,
                        'slt': OP_S_LESS_THAN, 'sle': OP_S_LESS_THAN_EQUAL,
                        'sgt': OP_S_GREATER_THAN, 'sge': OP_S_GREATER_THAN_EQUAL,
                    }
                    if pred in ('slt', 'sle', 'sgt', 'sge'):
                        s_ty = self._signed_equiv(val_ty)
                        lhs_id = self.spv.emit_result(blk, OP_BITCAST, s_ty, lhs_id)
                        rhs_id = self.spv.emit_result(blk, OP_BITCAST, s_ty, rhs_id)
                    res_id = self.spv.emit_result(blk, i_map[pred], res_ty.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = res_ty
            return

        if op == 'select':
            body = txt[6:].strip()
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            parts = split_top_level(body, ',')
            cond_ty, cond_str = self._split_type_and_value(parts[0])
            val_ty, t_str = self._split_type_and_value(parts[1])
            _, f_str = self._split_type_and_value(parts[2])
            if val_ty.kind == 'ptr':
                assert inst.result is not None
                if t_str in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[t_str]
                elif f_str in self.texture_vars:
                    self.texture_vars[inst.result] = self.texture_vars[f_str]
                elif t_str in self.word_buf_chains and f_str in self.word_buf_chains:
                    b1, off1, lt1 = self.word_buf_chains[t_str]
                    b2, off2, _ = self.word_buf_chains[f_str]
                    if b1 == b2:
                        c_id = self.resolve_value(cond_str, cond_ty)
                        sel_off = self.spv.emit_result(blk, OP_SELECT, self.spv.type_int(32, 0), c_id, off1, off2)
                        self.word_buf_chains[inst.result] = (b1, sel_off, lt1)
                    else:
                        self.word_buf_chains[inst.result] = self.word_buf_chains[t_str]
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = val_ty
                return
            cond_id = self.resolve_value(cond_str, cond_ty)
            actual_cond_ty = self.ssa_types.get(cond_str, cond_ty)
            if actual_cond_ty.kind == 'int':
                cond_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, self.spv.type_bool(), cond_id, self.spv.const_u32(0))
                actual_cond_ty = self.lower_type('i1')
            elif actual_cond_ty.kind == 'vec' and actual_cond_ty.elem and actual_cond_ty.elem.kind == 'int':
                vbool_ty = self.spv.type_vector(self.spv.type_bool(), actual_cond_ty.count)
                cond_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, vbool_ty, cond_id, self.spv.const_null(actual_cond_ty.spv_id))
                actual_cond_ty = self.lower_type(f'<{actual_cond_ty.count} x i1>')
            if val_ty.kind == 'vec' and actual_cond_ty.kind == 'bool':
                vbool_ty = self.spv.type_vector(self.spv.type_bool(), val_ty.count)
                cond_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vbool_ty, *([cond_id] * val_ty.count))
            t_id = self.resolve_value(t_str, val_ty)
            f_id = self.resolve_value(f_str, val_ty)
            if val_ty.kind in ('struct', 'array'):
                # SPIR-V < 1.4 forbids composite OpSelect without CooperativeMatrix/1.4: select component-wise!
                res_id = self._select_composite(blk, val_ty, cond_id, t_id, f_id)
            else:
                res_id = self.spv.emit_result(blk, OP_SELECT, val_ty.spv_id, cond_id, t_id, f_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = val_ty
            return

        # -- Vector & Aggregate Manipulation --------------------------------
        if op == 'extractelement':
            parts = split_top_level(txt[len('extractelement'):].strip(), ',')
            vec_ty, vec_str = self._split_type_and_value(parts[0])
            idx_ty, idx_str = self._split_type_and_value(parts[1])
            assert inst.result is not None
            vec_id = self.resolve_value(vec_str, vec_ty)
            if vec_ty.elem is None:
                # 1-element vector collapsed to scalar
                self.ssa_values[inst.result] = vec_id
                self.ssa_types[inst.result] = vec_ty
                return
            if idx_str.lstrip('-').isdigit():
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, vec_ty.elem.spv_id, vec_id, int(idx_str))
            elif vec_ty.kind == 'vec':
                idx_id = self.resolve_value(idx_str, idx_ty)
                res_id = self.spv.emit_result(blk, OP_VECTOR_EXTRACT_DYNAMIC, vec_ty.elem.spv_id, vec_id, idx_id)
            else:
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, vec_ty.elem.spv_id, vec_id, 0)
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = vec_ty.elem
            return

        if op == 'insertelement':
            parts = split_top_level(txt[len('insertelement'):].strip(), ',')
            vec_ty, vec_str = self._split_type_and_value(parts[0])
            elem_ty, elem_str = self._split_type_and_value(parts[1])
            idx_ty, idx_str = self._split_type_and_value(parts[2])
            assert inst.result is not None
            elem_id = self.resolve_value(elem_str, elem_ty)
            if vec_ty.elem is None:
                self.ssa_values[inst.result] = elem_id
                self.ssa_types[inst.result] = vec_ty
                return
            vec_id = self.resolve_value(vec_str, vec_ty)
            if idx_str.lstrip('-').isdigit():
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, vec_ty.spv_id, elem_id, vec_id, int(idx_str))
            elif vec_ty.kind == 'vec':
                idx_id = self.resolve_value(idx_str, idx_ty)
                res_id = self.spv.emit_result(blk, OP_VECTOR_INSERT_DYNAMIC, vec_ty.spv_id, vec_id, elem_id, idx_id)
            else:
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, vec_ty.spv_id, elem_id, vec_id, 0)
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = vec_ty
            return

        if op == 'shufflevector':
            parts = split_top_level(txt[len('shufflevector'):].strip(), ',')
            v1_ty, v1_str = self._split_type_and_value(parts[0])
            v2_ty, v2_str = self._split_type_and_value(parts[1])
            mask_part = parts[2].strip()
            m_mask_ty = re.match(r'^<\s*(\d+)\s*x\s*i\d+\s*>\s*(.+)$', mask_part)
            if not m_mask_ty:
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

            elem_desc = v1_ty.elem if v1_ty.elem is not None else v1_ty
            in_cnt = v1_ty.count if v1_ty.elem is not None else 1
            elem_llvm = 'float' if elem_desc.kind == 'float' else ('i1' if elem_desc.kind == 'bool' else 'i32')
            out_ty = self.lower_type(f'<{out_cnt} x {elem_llvm}>')
            v1_id = self.resolve_value(v1_str, v1_ty)
            v2_id = self.resolve_value(v2_str, v2_ty)

            if v1_ty.kind == 'vec' and out_ty.kind == 'vec':
                res_id = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, out_ty.spv_id, v1_id, v2_id, *lanes)
            else:
                # General scalar/wide-vector shuffle via component extract + construct
                comps: list[int] = []
                for ln in lanes:
                    if ln == 0xFFFFFFFF:
                        comps.append(self.spv.undef_value(elem_desc.spv_id))
                    elif ln < in_cnt:
                        comps.append(
                            v1_id if in_cnt == 1 else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, elem_desc.spv_id, v1_id, ln)
                        )
                    else:
                        idx2 = ln - in_cnt
                        comps.append(
                            v2_id if in_cnt == 1 else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, elem_desc.spv_id, v2_id, idx2)
                        )
                res_id = comps[0] if out_cnt == 1 else self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, out_ty.spv_id, *comps)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = out_ty
            return

        if op == 'extractvalue':
            parts = split_top_level(txt[len('extractvalue'):].strip(), ',')
            agg_ty, agg_str = self._split_type_and_value(parts[0])
            indices = [int(p) for p in parts[1:]]
            cur_ty = agg_ty
            for idx in indices:
                cur_ty = cur_ty.members[idx] if cur_ty.kind == 'struct' else (cur_ty.elem or cur_ty)
            agg_id = self.resolve_value(agg_str, agg_ty)
            res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, cur_ty.spv_id, agg_id, *indices)
            assert inst.result is not None
            if agg_str in self.texture_vars:
                self.texture_vars[inst.result] = self.texture_vars[agg_str]
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = cur_ty
            return

        if op == 'insertvalue':
            parts = split_top_level(txt[len('insertvalue'):].strip(), ',')
            agg_ty, agg_str = self._split_type_and_value(parts[0])
            elt_ty, elt_str = self._split_type_and_value(parts[1])
            indices = [int(p) for p in parts[2:]]
            agg_id = self.resolve_value(agg_str, agg_ty)
            elt_id = self.resolve_value(elt_str, elt_ty)
            res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, agg_ty.spv_id, elt_id, agg_id, *indices)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = agg_ty
            return

        # -- Buffer / Local / Workgroup GEP, Load, and Store ----------------
        if op == 'getelementptr':
            body = re.sub(r'^(?:inbounds|nuw|nsw)\s+', '', txt[len('getelementptr'):].strip())
            parts = split_top_level(body, ',')
            raw_elem_ty = parts[0].strip()
            _, base_ptr_ssa = self._split_type_and_value(parts[1])
            u32_ty = self.lower_type('i32')

            if base_ptr_ssa in self.word_buf_chains:
                base_var_id, cur_byte_off, _ = self.word_buf_chains[base_ptr_ssa]
                cur_ty_s = raw_elem_ty
                new_off = cur_byte_off
                for step_i, idx_part in enumerate(parts[2:]):
                    _, idx_val_str = self._split_type_and_value(idx_part)
                    if step_i == 0:
                        esz, _ = _llvm_raw_size_align(cur_ty_s, self.air_mod.structs)
                        idx_id = self.resolve_value(idx_val_str, u32_ty)
                        if esz != 0 and idx_val_str != '0':
                            delta = idx_id if esz == 1 else self.spv.emit_result(blk, OP_I_MUL, u32_ty.spv_id, idx_id, self.spv.const_u32(esz))
                            new_off = delta if new_off == self.spv.const_u32(0) else self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, new_off, delta)
                    else:
                        if cur_ty_s.startswith(('<{', '{', '%')):
                            f_idx = int(idx_val_str, 0)
                            f_off, f_ty = _llvm_struct_field_offset_and_type(cur_ty_s, f_idx, self.air_mod.structs)
                            if f_off != 0:
                                new_off = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, new_off, self.spv.const_u32(f_off))
                            cur_ty_s = f_ty
                        elif cur_ty_s.startswith(('[', '<')):
                            m_inner = re.fullmatch(r'[\[<]\s*\d+\s*x\s*(.+?)\s*[\]>]', cur_ty_s)
                            inner_ty = m_inner.group(1).strip() if m_inner else 'float'
                            esz, eal = _llvm_raw_size_align(inner_ty, self.air_mod.structs)
                            stride = _align_up(esz, eal) if cur_ty_s.startswith('[') else esz
                            idx_id = self.resolve_value(idx_val_str, u32_ty)
                            if stride != 0 and idx_val_str != '0':
                                delta = idx_id if stride == 1 else self.spv.emit_result(blk, OP_I_MUL, u32_ty.spv_id, idx_id, self.spv.const_u32(stride))
                                new_off = self.spv.emit_result(blk, OP_I_ADD, u32_ty.spv_id, new_off, delta)
                            cur_ty_s = inner_ty
                assert inst.result is not None
                self.word_buf_chains[inst.result] = (base_var_id, new_off, cur_ty_s)
                return

            if base_ptr_ssa not in self.ptr_chains:
                if base_ptr_ssa.startswith('@'):
                    # Module-level constant table pointer (`@_ZN2RB...`, `@_ZL15kEnableClipping`):
                    # synthesize a zero-initialized Private variable so constant-table GEP + Load succeeds.
                    c_desc = self.lower_type(raw_elem_ty)
                    priv_var = self.spv.global_variable(
                        self.spv.type_int(32, 0) and 6,  # SC_PRIVATE = 6
                        c_desc.spv_id,
                        name=re.sub(r'[^A-Za-z0-9_]', '_', base_ptr_ssa.lstrip('@')),
                        initializer_id=self.spv.const_null(c_desc.spv_id),
                    )
                    self.ptr_chains[base_ptr_ssa] = (6, priv_var, c_desc, ())
                else:
                    raise UnsupportedAIRFeatureError(f'GEP on unknown pointer source {base_ptr_ssa!r} in {txt!r}')
            sc, base_var_id, cur_desc, prev_indices = self.ptr_chains[base_ptr_ssa]
            new_indices = list(prev_indices)

            for step_i, idx_part in enumerate(parts[2:]):
                _, idx_val_str = self._split_type_and_value(idx_part)
                if sc == SC_STORAGE_BUFFER and len(new_indices) == 1 and step_i == 0:
                    idx_id = self.resolve_value(idx_val_str, u32_ty)
                    new_indices.append(idx_id)
                elif sc in (SC_FUNCTION, SC_WORKGROUP, 6) and step_i == 0:
                    # First GEP index on `alloca T` or `@tg = global T`: must be 0
                    continue
                else:
                    if cur_desc.kind == 'struct':
                        f_idx = int(idx_val_str, 0)
                        cur_desc = cur_desc.members[f_idx]
                        new_indices.append(self.spv.const_u32(f_idx))
                    elif cur_desc.kind in ('array', 'vec') and cur_desc.elem is not None:
                        cur_desc = cur_desc.elem
                        new_indices.append(self.resolve_value(idx_val_str, u32_ty))
            assert inst.result is not None
            self.ptr_chains[inst.result] = (sc, base_var_id, cur_desc, tuple(new_indices))
            return

        if op == 'load':
            body = re.sub(r'^(?:atomic|volatile)\s+', '', txt[4:].strip())
            parts = split_top_level(body, ',')
            raw_val_ty = parts[0].strip()
            val_ty = self.lower_type(raw_val_ty)
            _, ptr_ssa = self._split_type_and_value(parts[1])
            assert inst.result is not None

            if ptr_ssa in self.word_buf_chains:
                base_var_id, byte_off, _ = self.word_buf_chains[ptr_ssa]
                res_id = self._load_from_word_buffer(blk, base_var_id, byte_off, raw_val_ty, val_ty)
                self.ssa_values[inst.result] = res_id
                self.ssa_types[inst.result] = val_ty
                return

            if ptr_ssa not in self.ptr_chains and ptr_ssa.startswith('@'):
                self.ssa_values[inst.result] = self.spv.const_null(val_ty.spv_id)
                self.ssa_types[inst.result] = val_ty
                return

            ac_id, pointee_desc = self._materialize_typed_access_chain(blk, ptr_ssa, val_ty)
            loaded = self.spv.emit_result(blk, OP_LOAD, pointee_desc.spv_id, ac_id)
            if pointee_desc.spv_id != val_ty.spv_id:
                if pointee_desc.byte_size == val_ty.byte_size:
                    loaded = self.spv.emit_result(blk, OP_BITCAST, val_ty.spv_id, loaded)
                else:
                    loaded = self._coerce_output_value(blk, loaded, pointee_desc, val_ty)
            self.ssa_values[inst.result] = loaded
            self.ssa_types[inst.result] = val_ty
            return

        if op == 'store':
            body = re.sub(r'^(?:atomic|volatile)\s+', '', txt[5:].strip())
            parts = split_top_level(body, ',')
            raw_val_ty, val_str = self._split_raw_llvm_type_and_value(parts[0])
            val_ty = self.lower_type(raw_val_ty)
            _, ptr_ssa = self._split_type_and_value(parts[1])
            val_id = self.resolve_value(val_str, val_ty)

            if ptr_ssa in self.word_buf_chains:
                base_var_id, byte_off, _ = self.word_buf_chains[ptr_ssa]
                self._store_to_word_buffer(blk, base_var_id, byte_off, raw_val_ty, val_ty, val_id)
                return

            ac_id, pointee_desc = self._materialize_typed_access_chain(blk, ptr_ssa, val_ty)
            if pointee_desc.spv_id != val_ty.spv_id:
                val_id = self.spv.emit_result(blk, OP_BITCAST, pointee_desc.spv_id, val_id)
            blk.emit_raw(OP_STORE, ac_id, val_id)
            return

        # -- Intrinsic & Helper Calls ---------------------------------------
        if op == 'call':
            self._lower_call(inst, blk, block_map)
            return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR instruction opcode {op!r}: {txt!r}')

    # -- Word-Addressed Raw StorageBuffer Load / Store Engine ---------------

    def _load_u32_word(self, blk: SPIRVBasicBlockBuilder, base_var_id: int, word_idx_id: int) -> int:
        u32_id = self.spv.type_int(32, 0)
        ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_id)
        ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, base_var_id, self.spv.const_u32(0), word_idx_id)
        return self.spv.emit_result(blk, OP_LOAD, u32_id, ac)

    def _store_u32_word(self, blk: SPIRVBasicBlockBuilder, base_var_id: int, word_idx_id: int, u32_val_id: int) -> None:
        u32_id = self.spv.type_int(32, 0)
        ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_id)
        ac = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, base_var_id, self.spv.const_u32(0), word_idx_id)
        blk.emit_raw(OP_STORE, ac, u32_val_id)

    def _load_from_word_buffer(
        self,
        blk: SPIRVBasicBlockBuilder,
        base_var_id: int,
        byte_off_id: int,
        raw_llvm_ty: str,
        val_ty: _TypeDesc,
    ) -> int:
        u32_id = self.spv.type_int(32, 0)
        f32_id = self.spv.type_float(32)
        v2f_id = self.spv.type_vector(f32_id, 2)
        word_idx = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, byte_off_id, self.spv.const_u32(2))
        rt = raw_llvm_ty.strip()

        if rt in ('i32', 'i64'):
            return self._load_u32_word(blk, base_var_id, word_idx)
        if rt in ('float', 'double'):
            w = self._load_u32_word(blk, base_var_id, word_idx)
            return self.spv.emit_result(blk, OP_BITCAST, f32_id, w)
        if rt in ('i8', 'i1'):
            w = self._load_u32_word(blk, base_var_id, word_idx)
            rem = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, byte_off_id, self.spv.const_u32(3))
            sh = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, u32_id, rem, self.spv.const_u32(3))
            b = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, w, sh)
            masked = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, b, self.spv.const_u32(0xFF))
            if rt == 'i1':
                return self.spv.emit_result(blk, OP_I_NOT_EQUAL, self.spv.type_bool(), masked, self.spv.const_u32(0))
            return masked
        if rt == 'i16':
            w = self._load_u32_word(blk, base_var_id, word_idx)
            rem = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, byte_off_id, self.spv.const_u32(2))
            sh = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, u32_id, rem, self.spv.const_u32(3))
            h = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, w, sh)
            return self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, h, self.spv.const_u32(0xFFFF))
        if rt in ('half', 'bfloat'):
            w = self._load_u32_word(blk, base_var_id, word_idx)
            pair = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f_id, w)
            rem = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, byte_off_id, self.spv.const_u32(2))
            lane = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, rem, self.spv.const_u32(1))
            return self.spv.emit_result(blk, OP_VECTOR_EXTRACT_DYNAMIC, f32_id, pair, lane)

        m_vec = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', rt)
        if m_vec:
            cnt = int(m_vec.group(1))
            et = m_vec.group(2).strip()
            if et == 'i8' and cnt in (2, 3, 4):
                w = self._load_u32_word(blk, base_var_id, word_idx)
                comps = [
                    self.spv.emit_result(
                        blk, OP_BITWISE_AND, u32_id,
                        self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, w, self.spv.const_u32(i * 8)),
                        self.spv.const_u32(0xFF),
                    )
                    for i in range(cnt)
                ]
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, val_ty.spv_id, *comps)
            if et == 'i16' and cnt in (2, 3, 4):
                w0 = self._load_u32_word(blk, base_var_id, word_idx)
                w1 = self._load_u32_word(blk, base_var_id, self.spv.emit_result(blk, OP_I_ADD, u32_id, word_idx, self.spv.const_u32(1))) if cnt > 2 else w0
                raw_halves = [
                    self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, w0, self.spv.const_u32(0xFFFF)),
                    self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, w0, self.spv.const_u32(16)),
                    self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, w1, self.spv.const_u32(0xFFFF)),
                    self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, w1, self.spv.const_u32(16)),
                ]
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, val_ty.spv_id, *raw_halves[:cnt])
            if et in ('half', 'bfloat') and cnt in (2, 3, 4):
                w0 = self._load_u32_word(blk, base_var_id, word_idx)
                p0 = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f_id, w0)
                if cnt == 2:
                    return p0
                w1 = self._load_u32_word(blk, base_var_id, self.spv.emit_result(blk, OP_I_ADD, u32_id, word_idx, self.spv.const_u32(1)))
                p1 = self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, v2f_id, w1)
                lanes = list(range(cnt))
                return self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, val_ty.spv_id, p0, p1, *lanes)
            if et in ('float', 'i32', 'i64', 'double') and val_ty.elem is not None:
                esz = 8 if et in ('i64', 'double') else 4
                comps = []
                for i in range(cnt):
                    off_i = byte_off_id if i == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_id, byte_off_id, self.spv.const_u32(i * esz))
                    comps.append(self._load_from_word_buffer(blk, base_var_id, off_i, et, val_ty.elem))
                return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, val_ty.spv_id, *comps)

        if val_ty.kind == 'array' and val_ty.elem is not None:
            m_arr = re.fullmatch(r'[\[<]\s*(\d+)\s*x\s*(.+)\s*[\]>]', rt)
            et = m_arr.group(2).strip() if m_arr else 'float'
            esz, eal = _llvm_raw_size_align(et, self.air_mod.structs)
            stride = _align_up(esz, eal)
            comps = []
            for i in range(val_ty.count):
                off_i = byte_off_id if i == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_id, byte_off_id, self.spv.const_u32(i * stride))
                comps.append(self._load_from_word_buffer(blk, base_var_id, off_i, et, val_ty.elem))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, val_ty.spv_id, *comps)

        if val_ty.kind == 'struct':
            comps = []
            for idx_m, m_desc in enumerate(val_ty.members):
                f_off, f_ty = _llvm_struct_field_offset_and_type(rt, idx_m, self.air_mod.structs)
                off_m = byte_off_id if f_off == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_id, byte_off_id, self.spv.const_u32(f_off))
                comps.append(self._load_from_word_buffer(blk, base_var_id, off_m, f_ty, m_desc))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, val_ty.spv_id, *comps)

        return self.spv.const_null(val_ty.spv_id)

    def _store_to_word_buffer(
        self,
        blk: SPIRVBasicBlockBuilder,
        base_var_id: int,
        byte_off_id: int,
        raw_llvm_ty: str,
        val_ty: _TypeDesc,
        val_id: int,
    ) -> None:
        u32_id = self.spv.type_int(32, 0)
        f32_id = self.spv.type_float(32)
        v2f_id = self.spv.type_vector(f32_id, 2)
        word_idx = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, byte_off_id, self.spv.const_u32(2))
        rt = raw_llvm_ty.strip()

        if rt in ('i32', 'i64', 'i16', 'i8'):
            self._store_u32_word(blk, base_var_id, word_idx, val_id)
            return
        if rt in ('float', 'double'):
            w = self.spv.emit_result(blk, OP_BITCAST, u32_id, val_id)
            self._store_u32_word(blk, base_var_id, word_idx, w)
            return
        if rt in ('half', 'bfloat'):
            pair = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, v2f_id, val_id, self.spv.const_f32(0.0))
            w = self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, u32_id, pair)
            self._store_u32_word(blk, base_var_id, word_idx, w)
            return
        m_vec = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', rt)
        if m_vec and val_ty.elem is not None:
            cnt = int(m_vec.group(1))
            et = m_vec.group(2).strip()
            if et in ('half', 'bfloat') and cnt in (2, 4):
                p0 = val_id if cnt == 2 else self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, v2f_id, val_id, val_id, 0, 1)
                self._store_u32_word(blk, base_var_id, word_idx, self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, u32_id, p0))
                if cnt == 4:
                    p1 = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, v2f_id, val_id, val_id, 2, 3)
                    idx1 = self.spv.emit_result(blk, OP_I_ADD, u32_id, word_idx, self.spv.const_u32(1))
                    self._store_u32_word(blk, base_var_id, idx1, self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, u32_id, p1))
                return
            for i in range(cnt):
                comp = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, val_ty.elem.spv_id, val_id, i)
                off_i = byte_off_id if i == 0 else self.spv.emit_result(blk, OP_I_ADD, u32_id, byte_off_id, self.spv.const_u32(i * 4))
                self._store_to_word_buffer(blk, base_var_id, off_i, et, val_ty.elem, comp)

    def _materialize_typed_access_chain(
        self,
        blk: SPIRVBasicBlockBuilder,
        ptr_ssa: str,
        target_ty: _TypeDesc,
    ) -> tuple[int, _TypeDesc]:
        if ptr_ssa not in self.ptr_chains:
            raise UnsupportedAIRFeatureError(f'Load/store on untracked pointer {ptr_ssa!r}')
        sc, base_var_id, cur_desc, indices = self.ptr_chains[ptr_ssa]
        effective_indices = list(indices)
        if sc == SC_STORAGE_BUFFER and len(effective_indices) == 1:
            effective_indices.append(self.spv.const_u32(0))
        while cur_desc.spv_id != target_ty.spv_id:
            if cur_desc.kind == 'struct' and cur_desc.members:
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.members[0]
            elif cur_desc.kind in ('array', 'vec') and cur_desc.elem is not None:
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.elem
            else:
                break
        if not effective_indices:
            return base_var_id, cur_desc
        ptr_ty_id = self.spv.type_pointer(sc, cur_desc.spv_id)
        ac_id = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty_id, base_var_id, *effective_indices)
        return ac_id, cur_desc

    # -- Helper Type & Bitcast Utilities ------------------------------------

    def _splat_u32(self, val: int, ty: _TypeDesc) -> int:
        c = self.spv.const_u32(val)
        if ty.kind == 'vec':
            return self.spv.const_composite(ty.spv_id, [c] * ty.count)
        return c

    def _signed_equiv(self, ty: _TypeDesc) -> int:
        s32 = self.spv.type_int(32, 1)
        if ty.kind == 'vec':
            return self.spv.type_vector(s32, ty.count)
        return s32

    def _select_composite(self, blk: SPIRVBasicBlockBuilder, ty: _TypeDesc, cond_id: int, t_id: int, f_id: int) -> int:
        if ty.kind == 'struct':
            comps = []
            for idx_m, m_desc in enumerate(ty.members):
                tm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m_desc.spv_id, t_id, idx_m)
                fm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, m_desc.spv_id, f_id, idx_m)
                comps.append(self._select_composite(blk, m_desc, cond_id, tm, fm))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty.spv_id, *comps)
        if ty.kind == 'array' and ty.elem is not None:
            comps = []
            for i in range(ty.count):
                tm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ty.elem.spv_id, t_id, i)
                fm = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, ty.elem.spv_id, f_id, i)
                comps.append(self._select_composite(blk, ty.elem, cond_id, tm, fm))
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ty.spv_id, *comps)
        if ty.kind == 'vec':
            vbool = self.spv.type_vector(self.spv.type_bool(), ty.count)
            vc = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vbool, *([cond_id] * ty.count))
            return self.spv.emit_result(blk, OP_SELECT, ty.spv_id, vc, t_id, f_id)
        return self.spv.emit_result(blk, OP_SELECT, ty.spv_id, cond_id, t_id, f_id)

    def _lower_value_bitcast(
        self,
        blk: SPIRVBasicBlockBuilder,
        src_id: int,
        raw_src: str,
        src_ty: _TypeDesc,
        raw_dst: str,
        dst_ty: _TypeDesc,
    ) -> int:
        if src_ty.spv_id == dst_ty.spv_id:
            return src_id
        u32_id = self.spv.type_int(32, 0)
        f32_id = self.spv.type_float(32)
        v2f_id = self.spv.type_vector(f32_id, 2)
        # `<2 x half>` <-> `i32` / `float`
        if raw_src in ('i32', 'float') and re.fullmatch(r'<\s*2\s*x\s*half\s*>', raw_dst):
            u_val = src_id if src_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, u32_id, src_id)
            return self.spv.emit_glsl(blk, GLSL_UNPACK_HALF_2X16, dst_ty.spv_id, u_val)
        if re.fullmatch(r'<\s*2\s*x\s*half\s*>', raw_src) and raw_dst in ('i32', 'float'):
            packed = self.spv.emit_glsl(blk, GLSL_PACK_HALF_2X16, u32_id, src_id)
            return packed if dst_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, f32_id, packed)
        # `<4 x i8>` <-> `i32` / `float`
        if raw_src in ('i32', 'float') and re.fullmatch(r'<\s*4\s*x\s*i8\s*>', raw_dst):
            u_val = src_id if src_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, u32_id, src_id)
            comps = [
                self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_id, u_val, self.spv.const_u32(i * 8)), self.spv.const_u32(0xFF))
                for i in range(4)
            ]
            return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *comps)
        if re.fullmatch(r'<\s*4\s*x\s*i8\s*>', raw_src) and raw_dst in ('i32', 'float'):
            acc = self.spv.const_u32(0)
            for i in range(4):
                c = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, u32_id, src_id, i)
                m = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, c, self.spv.const_u32(0xFF))
                s = m if i == 0 else self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, u32_id, m, self.spv.const_u32(i * 8))
                acc = s if i == 0 else self.spv.emit_result(blk, OP_BITWISE_OR, u32_id, acc, s)
            return acc if dst_ty.kind == 'int' else self.spv.emit_result(blk, OP_BITCAST, f32_id, acc)
        if src_ty.byte_size == dst_ty.byte_size and src_ty.kind in ('int', 'float', 'vec') and dst_ty.kind in ('int', 'float', 'vec'):
            return self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, src_id)
        return self.spv.const_null(dst_ty.spv_id)

    # -- Intrinsic & Internal Helper Call Lowering --------------------------

    def _lower_call(
        self,
        inst: AIRInstruction,
        blk: SPIRVBasicBlockBuilder,
        block_map: dict[str, SPIRVBasicBlockBuilder],
    ) -> None:
        m_call = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\((.*)\)', inst.text)
        if not m_call:
            raise UnsupportedAIRFeatureError(f'Malformed AIR call instruction: {inst.text!r}')
        callee = _decode_llvm_escaped_name(m_call.group(1) or m_call.group(2))
        args_raw = split_top_level(m_call.group(3), ',') if m_call.group(3).strip() else []

        ret_prefix = inst.text[:m_call.start()].strip()
        ret_prefix = re.sub(r'^call\s+', '', ret_prefix)
        while True:
            s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef|signext|zeroext|inreg|fastcc|spir_func|arm_aapcs_vfpcc)\s+', '', ret_prefix)
            if s2 == ret_prefix:
                break
            ret_prefix = s2

        # 0. LLVM lifetime / assume / debug no-ops & memcpy/memset
        if callee.startswith(('llvm.lifetime.', 'llvm.assume', 'llvm.dbg.', 'llvm.experimental.noalias', 'air.mem_barrier')):
            return

        if callee.startswith('llvm.memcpy.'):
            _, dst_p = self._split_type_and_value(args_raw[0])
            _, src_p = self._split_type_and_value(args_raw[1])
            if dst_p in self.ptr_chains and src_p in self.ptr_chains:
                sc_d, vd, desc_d, idxs_d = self.ptr_chains[dst_p]
                sc_s, vs, desc_s, idxs_s = self.ptr_chains[src_p]
                if desc_d.spv_id == desc_s.spv_id and not idxs_d and not idxs_s:
                    loaded = self.spv.emit_result(blk, OP_LOAD, desc_s.spv_id, vs)
                    blk.emit_raw(OP_STORE, vd, loaded)
            return

        if callee.startswith('llvm.memset.'):
            _, dst_p = self._split_type_and_value(args_raw[0])
            if dst_p in self.ptr_chains:
                _sc, vd, desc_d, idxs_d = self.ptr_chains[dst_p]
                if not idxs_d:
                    blk.emit_raw(OP_STORE, vd, self.spv.const_null(desc_d.spv_id))
            return

        # 1. Fragment Discard & Derivatives
        if callee == 'air.discard_fragment':
            blk.emit_raw(OP_KILL, is_terminator=True)
            return

        if callee.startswith(('air.dfdx.', 'air.dfdy.', 'air.fwidth.')):
            dst_ty = self.lower_type(ret_prefix)
            arg_ty, arg_s = self._split_type_and_value(args_raw[0])
            arg_id = self.resolve_value(arg_s, arg_ty)
            if self.stage != 'fragment':
                res_id = self.spv.const_null(dst_ty.spv_id)
            else:
                op_code = OP_DPDX if 'dfdx' in callee else (OP_DPDY if 'dfdy' in callee else OP_FWIDTH)
                res_id = self.spv.emit_result(blk, op_code, dst_ty.spv_id, arg_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        # 2. Workgroup / SIMD Barriers & Atomics
        if callee in ('air.wg.barrier', 'air.simdgroup.barrier'):
            exec_scope = self.spv.const_u32(SCOPE_WORKGROUP if 'wg' in callee else SCOPE_SUBGROUP)
            mem_scope = self.spv.const_u32(SCOPE_WORKGROUP)
            sem = self.spv.const_u32(MEM_SEMANTICS_ACQUIRE_RELEASE | MEM_SEMANTICS_WORKGROUP_MEMORY | MEM_SEMANTICS_UNIFORM_MEMORY)
            blk.emit_raw(OP_CONTROL_BARRIER, exec_scope, mem_scope, sem)
            return

        if callee.startswith('air.atomic.'):
            self._lower_atomic_call(callee, args_raw, ret_prefix, inst.result, blk)
            return

        # 3. Texture Null Check, Null Handle, Queries, Sample, Gather, Read, & Write
        if callee.startswith(('air.is_null_texture', 'air.is_null_depth')):
            assert inst.result is not None
            b_ty = self.lower_type('i1')
            self.ssa_values[inst.result] = self.spv.const_bool(False)
            self.ssa_types[inst.result] = b_ty
            return

        if callee.startswith(('air.get_null_texture', 'air.get_null_depth', 'air.get_read_sampler')):
            if inst.result is not None:
                r_ty = self.lower_type(ret_prefix)
                self.ssa_values[inst.result] = self.spv.const_null(r_ty.spv_id)
                self.ssa_types[inst.result] = r_ty
            return

        if callee.startswith(('air.sample_texture_', 'air.sample_depth_', 'air.gather_')):
            self._lower_texture_sample_or_gather(callee, args_raw, ret_prefix, inst.result, blk)
            return

        if callee.startswith('air.read_texture_'):
            self._lower_texture_read(callee, args_raw, ret_prefix, inst.result, blk)
            return

        if callee.startswith('air.write_texture_'):
            self._lower_texture_write(callee, args_raw, blk)
            return

        if callee.startswith(('air.get_width_', 'air.get_height_', 'air.get_depth_', 'air.get_array_size_', 'air.get_num_mip_levels_')):
            self._lower_texture_query(callee, args_raw, inst.result, blk)
            return

        # 4. Type Conversions (`@air.convert.*`)
        if callee.startswith('air.convert.'):
            raw_src_ty, src_str = self._split_raw_llvm_type_and_value(args_raw[0])
            src_ty = self.lower_type(raw_src_ty)
            dst_ty = self.lower_type(ret_prefix)
            src_id = self.resolve_value(src_str, src_ty)
            src_scalar = src_ty.elem.kind if src_ty.kind == 'vec' and src_ty.elem is not None else src_ty.kind
            dst_scalar = dst_ty.elem.kind if dst_ty.kind == 'vec' and dst_ty.elem is not None else dst_ty.kind

            if src_scalar == 'int' and dst_scalar == 'float':
                m_bw = re.search(r'\.([su])\.(?:v\d+)?i(8|16)\b', callee)
                if m_bw:
                    sign_ch, bw_s = m_bw.group(1), int(m_bw.group(2))
                    if sign_ch == 'u':
                        src_id = self.spv.emit_result(blk, OP_BITWISE_AND, src_ty.spv_id, src_id, self._splat_u32((1 << bw_s) - 1, src_ty))
                        res_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, dst_ty.spv_id, src_id)
                    else:
                        sh = self._splat_u32(32 - bw_s, src_ty)
                        s_ty = self._signed_equiv(src_ty)
                        s_shl = self.spv.emit_result(blk, OP_BITCAST, s_ty, self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, src_ty.spv_id, src_id, sh))
                        s_val = self.spv.emit_result(blk, OP_SHIFT_RIGHT_ARITHMETIC, s_ty, s_shl, sh)
                        res_id = self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, s_val)
                elif '.s.' in callee:
                    s_ty = self._signed_equiv(src_ty)
                    s_val = self.spv.emit_result(blk, OP_BITCAST, s_ty, src_id)
                    res_id = self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, s_val)
                else:
                    res_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, dst_ty.spv_id, src_id)
            elif src_scalar == 'float' and dst_scalar == 'int':
                if callee.startswith('air.convert.s.'):
                    s_ty = self._signed_equiv(dst_ty)
                    tmp = self.spv.emit_result(blk, OP_CONVERT_F_TO_S, s_ty, src_id)
                    res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, tmp)
                else:
                    res_id = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, dst_ty.spv_id, src_id)
            elif src_scalar == 'float' and dst_scalar == 'bool':
                zero_f = self.spv.const_null(src_ty.spv_id)
                res_id = self.spv.emit_result(blk, OP_F_ORD_NOT_EQUAL, dst_ty.spv_id, src_id, zero_f)
            elif src_scalar == 'int' and dst_scalar == 'bool':
                zero_i = self.spv.const_null(src_ty.spv_id)
                res_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, dst_ty.spv_id, src_id, zero_i)
            elif src_scalar == 'bool' and dst_scalar == 'float':
                one_f = self.spv.const_composite(dst_ty.spv_id, [self.spv.const_f32(1.0)] * dst_ty.count) if dst_ty.kind == 'vec' else self.spv.const_f32(1.0)
                zero_f = self.spv.const_null(dst_ty.spv_id)
                res_id = self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, one_f, zero_f)
            elif src_scalar == 'bool' and dst_scalar == 'int':
                one_i = self._splat_u32(1, dst_ty)
                zero_i = self._splat_u32(0, dst_ty)
                res_id = self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, src_id, one_i, zero_i)
            else:
                res_id = src_id
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        # 5. Special Math / Vector / Integer / Bit Intrinsics
        if callee.startswith(('air.dot.', 'llvm.FMulAdd.', 'llvm.fmuladd.', 'air.saturate.', 'air.fast_saturate.', 'air.fmod.', 'air.fast_fmod.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw]
            arg_ids = [self.resolve_value(s, t) for t, s in parsed_args]
            if callee.startswith('air.dot.'):
                if parsed_args[0][0].kind == 'float':
                    res_id = self.spv.emit_result(blk, OP_F_MUL, dst_ty.spv_id, arg_ids[0], arg_ids[1])
                else:
                    res_id = self.spv.emit_result(blk, OP_DOT, dst_ty.spv_id, arg_ids[0], arg_ids[1])
            elif 'saturate' in callee:
                arg_ty = parsed_args[0][0]
                z = self.resolve_value('zeroinitializer' if arg_ty.kind == 'vec' else '0.0', arg_ty)
                one = (
                    self.spv.const_composite(arg_ty.spv_id, [self.spv.const_f32(1.0)] * arg_ty.count)
                    if arg_ty.kind == 'vec'
                    else self.spv.const_f32(1.0)
                )
                res_id = self.spv.emit_glsl(blk, GLSL_FCLAMP, dst_ty.spv_id, arg_ids[0], z, one)
            elif 'fmod' in callee:
                res_id = self.spv.emit_result(blk, OP_F_REM, dst_ty.spv_id, arg_ids[0], arg_ids[1])
            else:
                res_id = self.spv.emit_glsl(blk, GLSL_FMA, dst_ty.spv_id, *arg_ids)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        if callee.startswith(('llvm.abs.', 'air.abs.s.')):
            dst_ty = self.lower_type(ret_prefix)
            t0, s0 = self._split_type_and_value(args_raw[0])
            v0 = self.resolve_value(s0, t0)
            s_ty = self._signed_equiv(dst_ty)
            sv = self.spv.emit_result(blk, OP_BITCAST, s_ty, v0)
            sabs = self.spv.emit_glsl(blk, GLSL_SABS, s_ty, sv)
            res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, sabs)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        int_minmax_map = (
            (('llvm.umin.', 'air.min.u.'), GLSL_UMIN, False),
            (('llvm.umax.', 'air.max.u.'), GLSL_UMAX, False),
            (('llvm.smin.', 'air.min.s.'), GLSL_SMIN, True),
            (('llvm.smax.', 'air.max.s.'), GLSL_SMAX, True),
            (('air.clamp.u.',), GLSL_UCLAMP, False),
            (('air.clamp.s.',), GLSL_SCLAMP, True),
        )
        for prefixes, glsl_op, is_signed in int_minmax_map:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                arg_ids = [self.resolve_value(s, t) for t, s in (self._split_type_and_value(a) for a in args_raw)]
                if is_signed:
                    s_ty = self._signed_equiv(dst_ty)
                    s_args = [self.spv.emit_result(blk, OP_BITCAST, s_ty, aid) for aid in arg_ids]
                    tmp = self.spv.emit_glsl(blk, glsl_op, s_ty, *s_args)
                    res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, tmp)
                else:
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *arg_ids)
                assert inst.result is not None
                self.ssa_values[inst.result] = res_id
                self.ssa_types[inst.result] = dst_ty
                return

        if callee.startswith('air.rotate.'):
            dst_ty = self.lower_type(ret_prefix)
            t0, s0 = self._split_type_and_value(args_raw[0])
            t1, s1 = self._split_type_and_value(args_raw[1])
            v0 = self.resolve_value(s0, t0)
            v1 = self.resolve_value(s1, t1)
            mask31 = self._splat_u32(31, dst_ty)
            sh_l = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, v1, mask31)
            sh_r = self.spv.emit_result(blk, OP_BITWISE_AND, dst_ty.spv_id, self.spv.emit_result(blk, OP_I_SUB, dst_ty.spv_id, self._splat_u32(32, dst_ty), sh_l), mask31)
            lo = self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, dst_ty.spv_id, v0, sh_l)
            hi = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, dst_ty.spv_id, v0, sh_r)
            res_id = self.spv.emit_result(blk, OP_BITWISE_OR, dst_ty.spv_id, lo, hi)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        if callee.startswith(('air.popcount.', 'llvm.ctpop.', 'air.clz.', 'llvm.ctlz.', 'air.ctz.', 'llvm.cttz.', 'llvm.bitreverse.', 'air.reverse_bits.')):
            dst_ty = self.lower_type(ret_prefix)
            t0, s0 = self._split_type_and_value(args_raw[0])
            v0 = self.resolve_value(s0, t0)
            if 'popcount' in callee or 'ctpop' in callee:
                res_id = self.spv.emit_result(blk, OP_BIT_COUNT, dst_ty.spv_id, v0)
            elif 'bitreverse' in callee or 'reverse_bits' in callee:
                res_id = self.spv.emit_result(blk, OP_BIT_REVERSE, dst_ty.spv_id, v0)
            elif 'ctz' in callee or 'cttz' in callee:
                res_id = self.spv.emit_glsl(blk, GLSL_FIND_ILSB, dst_ty.spv_id, v0)
            else:
                msb = self.spv.emit_glsl(blk, GLSL_FIND_UMSB, dst_ty.spv_id, v0)
                res_id = self.spv.emit_result(blk, OP_I_SUB, dst_ty.spv_id, self._splat_u32(31, dst_ty), msb)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        if callee.startswith(('air.isnan.', 'air.isinf.', 'air.any.', 'air.all.')):
            dst_ty = self.lower_type(ret_prefix)
            t0, s0 = self._split_type_and_value(args_raw[0])
            v0 = self.resolve_value(s0, t0)
            op_map_p = {'isnan': OP_IS_NAN, 'isinf': OP_IS_INF, 'any': OP_ANY, 'all': OP_ALL}
            k = next(key for key in op_map_p if key in callee)
            res_id = self.spv.emit_result(blk, op_map_p[k], dst_ty.spv_id, v0)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        glsl_table = (
            (('air.fast_fmax.', 'air.fmax.', 'llvm.maxnum.', 'llvm.maximum.'), GLSL_FMAX),
            (('air.fast_fmin.', 'air.fmin.', 'llvm.minnum.', 'llvm.minimum.'), GLSL_FMIN),
            (('air.fast_fmax3.', 'air.fmax3.'), GLSL_FMAX),
            (('air.fast_fmin3.', 'air.fmin3.'), GLSL_FMIN),
            (('air.fast_fabs.', 'air.fabs.', 'llvm.fabs.'), GLSL_FABS),
            (('air.sign.', 'air.fast_sign.'), GLSL_FSIGN),
            (('air.fast_clamp.', 'air.clamp.'), GLSL_FCLAMP),
            (('air.mix.', 'air.fast_mix.'), GLSL_FMIX),
            (('air.fast_sin.', 'air.sin.', 'llvm.sin.'), GLSL_SIN),
            (('air.fast_cos.', 'air.cos.', 'llvm.cos.'), GLSL_COS),
            (('air.fast_tan.', 'air.tan.', 'llvm.tan.'), GLSL_TAN),
            (('air.fast_asin.', 'air.asin.'), GLSL_ASIN),
            (('air.fast_acos.', 'air.acos.'), GLSL_ACOS),
            (('air.fast_atan.', 'air.atan.'), GLSL_ATAN),
            (('air.fast_atan2.', 'air.atan2.'), GLSL_ATAN2),
            (('air.fast_sinh.', 'air.sinh.'), GLSL_SINH),
            (('air.fast_cosh.', 'air.cosh.'), GLSL_COSH),
            (('air.fast_tanh.', 'air.tanh.'), GLSL_TANH),
            (('air.fast_asinh.', 'air.asinh.'), GLSL_ASINH),
            (('air.fast_acosh.', 'air.acosh.'), GLSL_ACOSH),
            (('air.fast_atanh.', 'air.atanh.'), GLSL_ATANH),
            (('air.fast_sqrt.', 'air.sqrt.', 'llvm.sqrt.'), GLSL_SQRT),
            (('air.fast_rsqrt.', 'air.rsqrt.'), GLSL_INVERSE_SQRT),
            (('air.fast_floor.', 'air.floor.', 'llvm.floor.'), GLSL_FLOOR),
            (('air.fast_ceil.', 'air.ceil.', 'llvm.ceil.'), GLSL_CEIL),
            (('air.fast_trunc.', 'air.trunc.', 'llvm.trunc.'), GLSL_TRUNC),
            (('air.fast_fract.', 'air.fract.'), GLSL_FRACT),
            (('air.fast_round.', 'air.round.', 'llvm.round.'), GLSL_ROUND),
            (('air.rint.', 'llvm.rint.', 'llvm.nearbyint.'), GLSL_ROUND_EVEN),
            (('air.fast_exp.', 'air.exp.', 'llvm.exp.'), GLSL_EXP),
            (('air.fast_exp2.', 'air.exp2.', 'llvm.exp2.'), GLSL_EXP2),
            (('air.fast_log.', 'air.log.', 'llvm.log.'), GLSL_LOG),
            (('air.fast_log2.', 'air.log2.', 'llvm.log2.'), GLSL_LOG2),
            (('air.fast_pow.', 'air.pow.', 'llvm.pow.', 'air.fast_powr.', 'air.powr.'), GLSL_POW),
            (('air.fma.', 'llvm.fma.'), GLSL_FMA),
            (('air.step.',), GLSL_STEP),
            (('air.smoothstep.',), GLSL_SMOOTHSTEP),
            (('air.fast_length.', 'air.length.'), GLSL_LENGTH),
            (('air.fast_distance.', 'air.distance.'), GLSL_DISTANCE),
            (('air.cross.', 'air.fast_cross.'), GLSL_CROSS),
            (('air.fast_normalize.', 'air.normalize.'), GLSL_NORMALIZE),
            (('air.faceforward.',), GLSL_FACE_FORWARD),
            (('air.reflect.',), GLSL_REFLECT),
            (('air.refract.',), GLSL_REFRACT),
            (('air.ldexp.', 'llvm.ldexp.'), GLSL_LDEXP),
        )
        for prefixes, glsl_op in glsl_table:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                parsed_args = [self._split_type_and_value(a) for a in args_raw]
                arg_ids = [self.resolve_value(s, t) for t, s in parsed_args]
                if glsl_op in (GLSL_FMAX, GLSL_FMIN) and len(arg_ids) == 3:
                    t12 = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, arg_ids[0], arg_ids[1])
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, t12, arg_ids[2])
                elif glsl_op in (GLSL_STEP, GLSL_SMOOTHSTEP) and dst_ty.kind == 'vec':
                    # Splat scalar edge arguments to match vector `x` operand if needed
                    coerced = []
                    for (at, _), aid in zip(parsed_args, arg_ids):
                        if at.kind == 'float':
                            coerced.append(self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([aid] * dst_ty.count)))
                        else:
                            coerced.append(aid)
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *coerced)
                elif glsl_op == GLSL_FMIX and len(parsed_args) == 3:
                    t_ty = parsed_args[2][0]
                    if t_ty.kind == 'float' and dst_ty.kind == 'vec':
                        a_vec = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([arg_ids[2]] * dst_ty.count))
                        res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, arg_ids[0], arg_ids[1], a_vec)
                    elif t_ty.kind in ('int', 'bool') or (t_ty.kind == 'vec' and t_ty.elem and t_ty.elem.kind in ('int', 'bool')):
                        cond_id = arg_ids[2]
                        if t_ty.kind == 'int':
                            cond_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, self.spv.type_bool(), cond_id, self.spv.const_u32(0))
                            if dst_ty.kind == 'vec':
                                bvec_ty = self.spv.type_vector(self.spv.type_bool(), dst_ty.count)
                                cond_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, bvec_ty, *([cond_id] * dst_ty.count))
                        elif t_ty.kind == 'bool' and dst_ty.kind == 'vec':
                            bvec_ty = self.spv.type_vector(self.spv.type_bool(), dst_ty.count)
                            cond_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, bvec_ty, *([cond_id] * dst_ty.count))
                        elif t_ty.kind == 'vec' and t_ty.elem and t_ty.elem.kind == 'int':
                            bvec_ty = self.spv.type_vector(self.spv.type_bool(), dst_ty.count)
                            zvec = self.spv.const_null(t_ty.spv_id)
                            cond_id = self.spv.emit_result(blk, OP_I_NOT_EQUAL, bvec_ty, cond_id, zvec)
                        res_id = self.spv.emit_result(blk, OP_SELECT, dst_ty.spv_id, cond_id, arg_ids[1], arg_ids[0])
                    else:
                        res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *arg_ids)
                elif glsl_op == GLSL_FCLAMP and dst_ty.kind == 'vec' and len(parsed_args) == 3:
                    coerced = [
                        self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, *([aid] * dst_ty.count))
                        if at.kind == 'float' else aid
                        for (at, _), aid in zip(parsed_args, arg_ids)
                    ]
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *coerced)
                else:
                    res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *arg_ids)
                assert inst.result is not None
                self.ssa_values[inst.result] = res_id
                self.ssa_types[inst.result] = dst_ty
                return

        # 5b. Sincos, Sinpi/Cospi/Tanpi, & Norm Pack/Unpack Intrinsics
        if callee.startswith(('air.sinpi.', 'air.fast_sinpi.', 'air.cospi.', 'air.fast_cospi.', 'air.tanpi.', 'air.fast_tanpi.')):
            dst_ty = self.lower_type(ret_prefix)
            x_ty, x_s = self._split_type_and_value(args_raw[0])
            x_id = self.resolve_value(x_s, x_ty)
            pi_s = self.spv.const_f32(3.141592653589793)
            pi_id = self.spv.const_composite(dst_ty.spv_id, [pi_s] * dst_ty.count) if dst_ty.kind == 'vec' else pi_s
            rad = self.spv.emit_result(blk, OP_F_MUL, dst_ty.spv_id, x_id, pi_id)
            gop = GLSL_SIN if 'sinpi' in callee else (GLSL_COS if 'cospi' in callee else GLSL_TAN)
            res_id = self.spv.emit_glsl(blk, gop, dst_ty.spv_id, rad)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        if callee.startswith(('air.fast_sincos.', 'air.sincos.')):
            dst_ty = self.lower_type(ret_prefix)
            x_ty, x_s = self._split_type_and_value(args_raw[0])
            x_id = self.resolve_value(x_s, x_ty)
            sin_id = self.spv.emit_glsl(blk, GLSL_SIN, x_ty.spv_id, x_id)
            cos_id = self.spv.emit_glsl(blk, GLSL_COS, x_ty.spv_id, x_id)
            if len(args_raw) >= 2:
                _, cos_ptr = self._split_type_and_value(args_raw[1])
                if cos_ptr in self.ptr_chains:
                    ac_id, _ = self._materialize_typed_access_chain(blk, cos_ptr, x_ty)
                    blk.emit_raw(OP_STORE, ac_id, cos_id)
                elif cos_ptr in self.word_buf_chains:
                    bv, bo, _ = self.word_buf_chains[cos_ptr]
                    self._store_to_word_buffer(blk, bv, bo, 'float', x_ty, cos_id)
            if inst.result is not None:
                if dst_ty.kind == 'struct' and len(dst_ty.members) == 2:
                    self.ssa_values[inst.result] = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, dst_ty.spv_id, sin_id, cos_id)
                else:
                    self.ssa_values[inst.result] = sin_id
                self.ssa_types[inst.result] = dst_ty
            return

        pack_unpack_map = (
            ('air.unpack.unorm4x8.', GLSL_UNPACK_UNORM_4X8),
            ('air.unpack.snorm4x8.', GLSL_UNPACK_SNORM_4X8),
            ('air.unpack.unorm2x16.', GLSL_UNPACK_UNORM_2X16),
            ('air.unpack.snorm2x16.', GLSL_UNPACK_SNORM_2X16),
            ('air.pack.unorm4x8.', GLSL_PACK_UNORM_4X8),
            ('air.pack.snorm4x8.', GLSL_PACK_SNORM_4X8),
            ('air.pack.unorm2x16.', GLSL_PACK_UNORM_2X16),
            ('air.pack.snorm2x16.', GLSL_PACK_SNORM_2X16),
        )
        for pfx, g_op in pack_unpack_map:
            if callee.startswith(pfx):
                dst_ty = self.lower_type(ret_prefix)
                t0, s0 = self._split_type_and_value(args_raw[0])
                v0 = self.resolve_value(s0, t0)
                if 'unpack' in pfx and t0.kind == 'vec':
                    # Pack <4 x i8> or <2 x i16> vector lanes into packed u32 word first
                    u32_id = self.spv.type_int(32, 0)
                    bits_per = 8 if '4x8' in pfx else 16
                    acc = self.spv.const_u32(0)
                    for i in range(t0.count):
                        c = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, u32_id, v0, i)
                        m = self.spv.emit_result(blk, OP_BITWISE_AND, u32_id, c, self.spv.const_u32((1 << bits_per) - 1))
                        sh = m if i == 0 else self.spv.emit_result(blk, OP_SHIFT_LEFT_LOGICAL, u32_id, m, self.spv.const_u32(i * bits_per))
                        acc = sh if i == 0 else self.spv.emit_result(blk, OP_BITWISE_OR, u32_id, acc, sh)
                    v0 = acc
                res_id = self.spv.emit_glsl(blk, g_op, dst_ty.spv_id, v0)
                assert inst.result is not None
                self.ssa_values[inst.result] = res_id
                self.ssa_types[inst.result] = dst_ty
                return

        # Late-bound dynamic stitchable references (`*.MTL_VISIBLE_FN_REF`)
        if callee.endswith('.MTL_VISIBLE_FN_REF'):
            if inst.result is not None:
                dst_ty = self.lower_type(ret_prefix)
                if dst_ty.kind == 'ptr':
                    u32_id = self.spv.type_int(32, 0)
                    rt_arr = self.spv.type_runtime_array(u32_id, array_stride=4)
                    st_id = self.spv.type_struct([rt_arr], name='VisibleRefBlock', block=True, member_offsets=[0])
                    vid = self.spv.global_variable(SC_STORAGE_BUFFER, st_id, name='vis_ref_buf', descriptor_set=self.desc_set, binding=29, non_writable=True)
                    self.word_buf_chains[inst.result] = (vid, self.spv.const_u32(0), 'i8')
                self.ssa_values[inst.result] = self.spv.const_null(dst_ty.spv_id)
                self.ssa_types[inst.result] = dst_ty
            return

        # 6. Inline Single-Block Internal Module Helper Functions (`@_ZL...`, `@_Z...`)
        helper_fn = self.air_mod.functions.get(callee)
        if helper_fn is not None and not helper_fn.is_declaration and len(helper_fn.blocks) == 1:
            self._inline_single_block_helper(helper_fn, args_raw, ret_prefix, inst.result, blk, block_map)
            return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR intrinsic call @{callee}')

    def _inline_single_block_helper(
        self,
        helper_fn: AIRFunction,
        args_raw: list[str],
        ret_prefix: str,
        call_res_ssa: str | None,
        blk: SPIRVBasicBlockBuilder,
        block_map: dict[str, SPIRVBasicBlockBuilder],
    ) -> None:
        saved_vals = dict(self.ssa_values)
        saved_tys = dict(self.ssa_types)
        saved_ptrs = dict(self.ptr_chains)
        saved_wbufs = dict(self.word_buf_chains)
        saved_texs = dict(self.texture_vars)

        for idx_p, hp in enumerate(helper_fn.params):
            if idx_p >= len(args_raw):
                break
            arg_ty, arg_val_s = self._split_type_and_value(args_raw[idx_p])
            if arg_ty.kind == 'ptr':
                if arg_val_s in self.word_buf_chains:
                    self.word_buf_chains[hp.name] = self.word_buf_chains[arg_val_s]
                if arg_val_s in self.ptr_chains:
                    self.ptr_chains[hp.name] = self.ptr_chains[arg_val_s]
                if arg_val_s in self.texture_vars:
                    self.texture_vars[hp.name] = self.texture_vars[arg_val_s]
            else:
                self.ssa_values[hp.name] = self.resolve_value(arg_val_s, arg_ty)
                self.ssa_types[hp.name] = arg_ty

        ret_id: int | None = None
        ret_desc = self.lower_type(ret_prefix)
        for h_inst in helper_fn.blocks[0].instructions:
            if h_inst.opcode == 'ret':
                rest = h_inst.text[3:].strip()
                if rest and rest != 'void':
                    r_ty, r_s = self._split_type_and_value(rest)
                    ret_id = self.resolve_value(r_s, r_ty)
                break
            self._lower_instruction(h_inst, 'inline', blk, block_map, None, None)

        self.ssa_values = saved_vals
        self.ssa_types = saved_tys
        self.ptr_chains = saved_ptrs
        self.word_buf_chains = saved_wbufs
        self.texture_vars = saved_texs
        if call_res_ssa is not None and ret_id is not None:
            self.ssa_values[call_res_ssa] = ret_id
            self.ssa_types[call_res_ssa] = ret_desc

    # -- Atomic Lowering ----------------------------------------------------

    def _lower_atomic_call(
        self,
        callee: str,
        args_raw: list[str],
        ret_prefix: str,
        res_ssa: str | None,
        blk: SPIRVBasicBlockBuilder,
    ) -> None:
        _, ptr_ssa = self._split_type_and_value(args_raw[0])
        u32_ty = self.lower_type('i32')
        is_local = '.local.' in callee
        scope = self.spv.const_u32(SCOPE_WORKGROUP if is_local else SCOPE_DEVICE)
        mem_cls = MEM_SEMANTICS_WORKGROUP_MEMORY if is_local else MEM_SEMANTICS_UNIFORM_MEMORY
        sem = self.spv.const_u32(MEM_SEMANTICS_ACQUIRE_RELEASE | mem_cls)
        sem_relaxed = self.spv.const_u32(mem_cls)

        if ptr_ssa in self.word_buf_chains:
            base_var_id, byte_off, _ = self.word_buf_chains[ptr_ssa]
            word_idx = self.spv.emit_result(blk, OP_SHIFT_RIGHT_LOGICAL, u32_ty.spv_id, byte_off, self.spv.const_u32(2))
            ptr_ty = self.spv.type_pointer(SC_STORAGE_BUFFER, u32_ty.spv_id)
            ac_id = self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty, base_var_id, self.spv.const_u32(0), word_idx)
        else:
            ac_id, _ = self._materialize_typed_access_chain(blk, ptr_ssa, u32_ty)

        if '.load.' in callee:
            rid = self.spv.emit_result(blk, OP_ATOMIC_LOAD, u32_ty.spv_id, ac_id, scope, sem_relaxed)
            if res_ssa:
                self.ssa_values[res_ssa] = rid
                self.ssa_types[res_ssa] = u32_ty
            return

        val_ty, val_s = self._split_type_and_value(args_raw[1])
        val_id = self.resolve_value(val_s, val_ty)
        if val_ty.kind == 'float':
            val_id = self.spv.emit_result(blk, OP_BITCAST, u32_ty.spv_id, val_id)

        if '.store.' in callee:
            blk.emit_raw(OP_ATOMIC_STORE, ac_id, scope, sem_relaxed, val_id)
            return

        if '.cmpxchg.' in callee:
            cmp_ty, cmp_s = self._split_type_and_value(args_raw[2])
            new_id = self.resolve_value(cmp_s, cmp_ty)
            old_id = self.spv.emit_result(blk, OP_ATOMIC_COMPARE_EXCHANGE, u32_ty.spv_id, ac_id, scope, sem, sem, new_id, val_id)
            if res_ssa:
                ret_ty = self.lower_type(ret_prefix)
                if ret_ty.kind == 'struct':
                    eq_b = self.spv.emit_result(blk, OP_I_EQUAL, self.spv.type_bool(), old_id, val_id)
                    tup = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, old_id, eq_b)
                    self.ssa_values[res_ssa] = tup
                else:
                    self.ssa_values[res_ssa] = old_id
                self.ssa_types[res_ssa] = ret_ty
            return

        op_map = (
            ('.add.', OP_ATOMIC_I_ADD),
            ('.sub.', OP_ATOMIC_I_SUB),
            ('.xchg.', OP_ATOMIC_EXCHANGE),
            ('.and.', OP_ATOMIC_AND),
            ('.or.', OP_ATOMIC_OR),
            ('.xor.', OP_ATOMIC_XOR),
            ('.min.u.', OP_ATOMIC_U_MIN),
            ('.max.u.', OP_ATOMIC_U_MAX),
            ('.min.s.', OP_ATOMIC_U_MIN),
            ('.max.s.', OP_ATOMIC_U_MAX),
        )
        spv_op = OP_ATOMIC_I_ADD
        for key, code in op_map:
            if key in callee:
                spv_op = code
                break
        rid = self.spv.emit_result(blk, spv_op, u32_ty.spv_id, ac_id, scope, sem, val_id)
        if res_ssa:
            ret_ty = self.lower_type(ret_prefix)
            if ret_ty.kind == 'float':
                rid = self.spv.emit_result(blk, OP_BITCAST, ret_ty.spv_id, rid)
            self.ssa_values[res_ssa] = rid
            self.ssa_types[res_ssa] = ret_ty

    # -- Texture Sample / Gather / Read / Write / Query Lowering ------------

    def _pack_image_coords(
        self,
        blk: SPIRVBasicBlockBuilder,
        tinfo: _TextureBindingInfo,
        coord_id: int,
        coord_ty: _TypeDesc,
        array_slice_arg: str | None,
        is_float_coord: bool,
    ) -> int:
        scalar_ty = self.lower_type('float' if is_float_coord else 'i32')
        if tinfo.dim == DIM_1D:
            base_lanes = 1
        elif tinfo.dim == DIM_2D:
            base_lanes = 2
        else:
            base_lanes = 3  # 3D or Cube

        total_lanes = base_lanes + (1 if tinfo.arrayed and tinfo.dim != DIM_3D else 0)

        # Extract scalar components of `coord_id`
        in_comps: list[int] = []
        if coord_ty.kind in ('float', 'int'):
            c0 = coord_id
            if is_float_coord and coord_ty.kind == 'int':
                c0 = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, scalar_ty.spv_id, c0)
            in_comps.append(c0)
        elif coord_ty.kind == 'vec':
            for i in range(coord_ty.count):
                ci = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, coord_ty.elem.spv_id, coord_id, i)  # type: ignore[union-attr]
                if is_float_coord and coord_ty.elem and coord_ty.elem.kind == 'int':
                    ci = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, scalar_ty.spv_id, ci)
                in_comps.append(ci)

        zero = self.spv.const_f32(0.0) if is_float_coord else self.spv.const_u32(0)
        while len(in_comps) < base_lanes:
            in_comps.append(zero)
        out_comps = in_comps[:base_lanes]

        if total_lanes > base_lanes:
            if array_slice_arg is not None:
                sl_ty, sl_s = self._split_type_and_value(array_slice_arg)
                sl_id = self.resolve_value(sl_s, sl_ty)
                if is_float_coord and sl_ty.kind == 'int':
                    sl_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, scalar_ty.spv_id, sl_id)
                out_comps.append(sl_id)
            else:
                out_comps.append(zero)

        if len(out_comps) == 1:
            return out_comps[0]
        vec_ty = self.spv.type_vector(scalar_ty.spv_id, len(out_comps))
        return self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vec_ty, *out_comps)

    def _get_or_synth_texture(self, tex_ssa: str, callee: str, *, for_write: bool = False) -> _TextureBindingInfo:
        if tex_ssa in self.texture_vars:
            return self.texture_vars[tex_ssa]
        # Argument-buffer / dynamically loaded texture handle: synthesize descriptor binding
        dim, arrayed, is_depth = _infer_texture_shape(callee, self.fn, tex_ssa)
        vk_binding = 60 + len(self.texture_vars)
        f32_id = self.spv.type_float(32)
        if for_write:
            img_ty = self.spv.type_image(f32_id, dim, depth=0, arrayed=arrayed, sampled=2, image_format=IMAGE_FORMAT_RGBA32F)
            var_id = self.spv.global_variable(SC_UNIFORM_CONSTANT, img_ty, name=f'argbuf_st_tex_{vk_binding}', descriptor_set=self.desc_set, binding=vk_binding)
            tinfo = _TextureBindingInfo(var_id=var_id, sampled_img_ty=0, raw_img_ty=img_ty, dim=dim, arrayed=arrayed, depth=0, sampled=2)
        else:
            img_ty = self.spv.type_image(f32_id, dim, depth=is_depth, arrayed=arrayed, sampled=1, image_format=IMAGE_FORMAT_UNKNOWN)
            s_ty = self.spv.type_sampled_image(img_ty)
            var_id = self.spv.global_variable(SC_UNIFORM_CONSTANT, s_ty, name=f'argbuf_tex_{vk_binding}', descriptor_set=self.desc_set, binding=vk_binding)
            tinfo = _TextureBindingInfo(var_id=var_id, sampled_img_ty=s_ty, raw_img_ty=img_ty, dim=dim, arrayed=arrayed, depth=is_depth, sampled=1)
        self.texture_vars[tex_ssa] = tinfo
        return tinfo

    def _lower_texture_sample_or_gather(
        self,
        callee: str,
        args_raw: list[str],
        ret_prefix: str,
        res_ssa: str | None,
        blk: SPIRVBasicBlockBuilder,
    ) -> None:
        _, tex_ssa = self._split_type_and_value(args_raw[0])
        tinfo = self._get_or_synth_texture(tex_ssa, callee, for_write=False)
        if tinfo.sampled_img_ty == 0:
            raise UnsupportedAIRFeatureError(f'Cannot sample non-sampled storage texture {tex_ssa!r}')

        sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
        uv_ty, uv_str = self._split_type_and_value(args_raw[2])
        uv_raw = self.resolve_value(uv_str, uv_ty)
        array_arg = args_raw[3] if (tinfo.arrayed and len(args_raw) > 3 and not args_raw[3].strip().startswith('i1 ')) else None
        coord_id = self._pack_image_coords(blk, tinfo, uv_raw, uv_ty, array_arg, is_float_coord=True)

        v4f_ty = self.lower_type('<4 x float>')
        f32_ty = self.lower_type('float')

        if tinfo.depth == 1 and ('compare' in callee or 'sample_depth' in callee):
            # Depth comparison / depth sample -> scalar float result (or <4 x float> for gather_compare)
            dref = self.spv.const_f32(0.5)
            for a in args_raw[3:]:
                at, av = self._split_type_and_value(a)
                if at.kind == 'float':
                    dref = self.resolve_value(av, at)
                    break
            if 'gather' in callee:
                texel_id = self.spv.emit_result(blk, OP_IMAGE_DREF_GATHER, v4f_ty.spv_id, sampled_img, coord_id, dref)
            elif self.stage == 'fragment' and 'lod' not in callee:
                texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_DREF_IMPLICIT_LOD, f32_ty.spv_id, sampled_img, coord_id, dref)
            else:
                texel_id = self.spv.emit_result(
                    blk, OP_IMAGE_SAMPLE_DREF_EXPLICIT_LOD, f32_ty.spv_id, sampled_img, coord_id, dref, IMG_OPERAND_LOD, self.spv.const_f32(0.0)
                )
        elif 'gather' in callee:
            texel_id = self.spv.emit_result(blk, OP_IMAGE_GATHER, v4f_ty.spv_id, sampled_img, coord_id, self.spv.const_u32(0))
        elif self.stage == 'fragment' and 'grad' not in callee:
            texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_IMPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id)
        else:
            lod0 = self.spv.const_f32(0.0)
            texel_id = self.spv.emit_result(
                blk, OP_IMAGE_SAMPLE_EXPLICIT_LOD, v4f_ty.spv_id, sampled_img, coord_id, IMG_OPERAND_LOD, lod0
            )

        ret_ty = self.lower_type(ret_prefix)
        assert res_ssa is not None
        if ret_ty.kind == 'struct':
            val_part = texel_id
            if ret_ty.members[0].kind == 'float' and tinfo.depth == 0:
                val_part = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, f32_ty.spv_id, texel_id, 0)
            elif ret_ty.members[0].kind == 'vec' and ret_ty.members[0].elem and ret_ty.members[0].elem.kind == 'int':
                val_part = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, ret_ty.members[0].spv_id, texel_id)
            tup_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, val_part, self.spv.const_u32(0))
            self.ssa_values[res_ssa] = tup_id
            self.ssa_types[res_ssa] = ret_ty
        else:
            if ret_ty.kind == 'float' and tinfo.depth == 0:
                texel_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, f32_ty.spv_id, texel_id, 0)
            self.ssa_values[res_ssa] = texel_id
            self.ssa_types[res_ssa] = ret_ty

    def _lower_texture_read(
        self,
        callee: str,
        args_raw: list[str],
        ret_prefix: str,
        res_ssa: str | None,
        blk: SPIRVBasicBlockBuilder,
    ) -> None:
        _, tex_ssa = self._split_type_and_value(args_raw[0])
        tinfo = self._get_or_synth_texture(tex_ssa, callee, for_write=False)
        c_ty, c_str = self._split_type_and_value(args_raw[1])
        c_raw = self.resolve_value(c_str, c_ty)
        array_arg = args_raw[2] if (tinfo.arrayed and len(args_raw) > 2) else None
        coord_id = self._pack_image_coords(blk, tinfo, c_raw, c_ty, array_arg, is_float_coord=False)

        v4f_ty = self.lower_type('<4 x float>')
        if tinfo.sampled == 2:
            raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
            texel_id = self.spv.emit_result(blk, OP_IMAGE_READ, v4f_ty.spv_id, raw_img, coord_id)
        else:
            sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
            raw_img = self.spv.emit_result(blk, OP_IMAGE, tinfo.raw_img_ty, sampled_img)
            if tinfo.dim in (DIM_BUFFER, DIM_CUBE):
                texel_id = self.spv.const_null(v4f_ty.spv_id)
            else:
                lod_idx = 3 if tinfo.arrayed else 2
                lod_ty, lod_str = self._split_type_and_value(args_raw[lod_idx]) if len(args_raw) > lod_idx else (self.lower_type('i32'), '0')
                lod_id = self.resolve_value(lod_str, lod_ty)
                texel_id = self.spv.emit_result(blk, OP_IMAGE_FETCH, v4f_ty.spv_id, raw_img, coord_id, IMG_OPERAND_LOD, lod_id)

        ret_ty = self.lower_type(ret_prefix)
        assert res_ssa is not None
        if ret_ty.kind == 'struct':
            val_part = texel_id
            if ret_ty.members[0].kind == 'vec' and ret_ty.members[0].elem and ret_ty.members[0].elem.kind == 'int':
                val_part = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, ret_ty.members[0].spv_id, texel_id)
            tup_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, val_part, self.spv.const_u32(0))
            self.ssa_values[res_ssa] = tup_id
            self.ssa_types[res_ssa] = ret_ty
        else:
            self.ssa_values[res_ssa] = texel_id
            self.ssa_types[res_ssa] = ret_ty

    def _lower_texture_write(self, callee: str, args_raw: list[str], blk: SPIRVBasicBlockBuilder) -> None:
        _, tex_ssa = self._split_type_and_value(args_raw[0])
        tinfo = self._get_or_synth_texture(tex_ssa, callee, for_write=True)
        raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)

        c_ty, c_str = self._split_type_and_value(args_raw[1])
        c_raw = self.resolve_value(c_str, c_ty)

        # In `@air.write_texture_2d_array(tex, coord, slice, color, ...)` vs `@air.write_texture_2d(tex, coord, color, ...)`
        # check whether arg 2 is scalar slice index or vector color!
        a2_ty, a2_str = self._split_type_and_value(args_raw[2])
        if (tinfo.arrayed or tinfo.dim == DIM_CUBE) and a2_ty.kind == 'int' and len(args_raw) > 3:
            coord_id = self._pack_image_coords(blk, tinfo, c_raw, c_ty, args_raw[2], is_float_coord=False)
            col_ty, col_str = self._split_type_and_value(args_raw[3])
        else:
            coord_id = self._pack_image_coords(blk, tinfo, c_raw, c_ty, None, is_float_coord=False)
            col_ty, col_str = a2_ty, a2_str

        col_id = self.resolve_value(col_str, col_ty)
        v4f_ty = self.lower_type('<4 x float>')
        if col_ty.kind == 'vec' and col_ty.elem and col_ty.elem.kind == 'int':
            col_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, v4f_ty.spv_id, col_id)
        elif col_ty.kind == 'float':
            col_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, v4f_ty.spv_id, col_id, col_id, col_id, col_id)
        blk.emit_raw(OP_IMAGE_WRITE, raw_img, coord_id, col_id)

    def _lower_texture_query(
        self,
        callee: str,
        args_raw: list[str],
        res_ssa: str | None,
        blk: SPIRVBasicBlockBuilder,
    ) -> None:
        self.spv.require_capability(CAP_IMAGE_QUERY)
        _, tex_ssa = self._split_type_and_value(args_raw[0])
        tinfo = self._get_or_synth_texture(tex_ssa, callee, for_write=False)
        u32_ty = self.lower_type('i32')

        if tinfo.sampled == 2:
            raw_img = self.spv.emit_result(blk, OP_LOAD, tinfo.raw_img_ty, tinfo.var_id)
        else:
            sampled_img = self.spv.emit_result(blk, OP_LOAD, tinfo.sampled_img_ty, tinfo.var_id)
            raw_img = self.spv.emit_result(blk, OP_IMAGE, tinfo.raw_img_ty, sampled_img)

        if 'num_mip_levels' in callee:
            if tinfo.sampled == 2:
                dim_id = self.spv.const_u32(1)
            else:
                dim_id = self.spv.emit_result(blk, OP_IMAGE_QUERY_LEVELS, u32_ty.spv_id, raw_img)
            assert res_ssa is not None
            self.ssa_values[res_ssa] = dim_id
            self.ssa_types[res_ssa] = u32_ty
            return

        # Determine result vector length of OpImageQuerySize / OpImageQuerySizeLod:
        # 1D -> 1 (+arrayed), 2D/Cube -> 2 (+arrayed), 3D -> 3
        base_dims = 1 if tinfo.dim in (DIM_1D, DIM_BUFFER) else (3 if tinfo.dim == DIM_3D else 2)
        q_lanes = base_dims + (1 if tinfo.arrayed and tinfo.dim != DIM_3D else 0)
        q_ty = u32_ty if q_lanes == 1 else self.lower_type(f'<{q_lanes} x i32>')

        if tinfo.sampled == 2 or tinfo.dim == DIM_BUFFER:
            sz_val = self.spv.emit_result(blk, OP_IMAGE_QUERY_SIZE, q_ty.spv_id, raw_img)
        else:
            lod_ty, lod_str = self._split_type_and_value(args_raw[1]) if len(args_raw) > 1 else (u32_ty, '0')
            lod_id = self.resolve_value(lod_str, lod_ty)
            sz_val = self.spv.emit_result(blk, OP_IMAGE_QUERY_SIZE_LOD, q_ty.spv_id, raw_img, lod_id)

        if 'width' in callee:
            comp = 0
        elif 'height' in callee:
            comp = min(1, q_lanes - 1)
        elif 'depth' in callee:
            comp = min(2, q_lanes - 1)
        else:  # array_size
            comp = q_lanes - 1

        dim_id = sz_val if q_lanes == 1 else self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, u32_ty.spv_id, sz_val, comp)
        assert res_ssa is not None
        self.ssa_values[res_ssa] = dim_id
        self.ssa_types[res_ssa] = u32_ty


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
    if norm_stage not in (None, 'auto', 'unknown', 'visible', 'vertex', 'fragment', 'compute'):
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
