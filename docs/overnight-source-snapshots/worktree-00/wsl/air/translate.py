#!/usr/bin/env python3
"""AIR -> Vulkan SPIR-V 1.3 translator & glue layer for macrun Phase 2.B.

Entry points:
- `translate_air_to_spirv(module_or_path, stage, entry_point=None) -> bytes`
- `translate_air_module(module_or_path, stage, entry_point=None) -> TranslatedShader`

Descriptor convention (consumed by `wsl/metal_pipeline_impl.py` & `wsl/metal_command_impl.py`):
- Vertex & Compute stages use `DescriptorSet = 0`:
  - `[[buffer(N)]]`  -> `set = 0, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 0, binding = 32 + T`  (`VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER`)
- Fragment stage uses `DescriptorSet = 1`:
  - `[[buffer(N)]]`  -> `set = 1, binding = N`       (`VK_DESCRIPTOR_TYPE_STORAGE_BUFFER`)
  - `[[texture(T)]]` -> `set = 1, binding = 32 + T`  (`VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER`)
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
    parse_air_module,
    split_top_level,
)
from .spirv_emitter import (
    BUILTIN_FRAG_COORD,
    BUILTIN_FRAG_DEPTH,
    BUILTIN_GLOBAL_INVOCATION_ID,
    BUILTIN_INSTANCE_INDEX,
    BUILTIN_LOCAL_INVOCATION_ID,
    BUILTIN_POSITION,
    BUILTIN_VERTEX_INDEX,
    BUILTIN_WORKGROUP_ID,
    CAP_IMAGE_QUERY,
    DIM_2D,
    EXEC_MODE_DEPTH_REPLACING,
    EXEC_MODE_LOCAL_SIZE,
    EXEC_MODE_ORIGIN_UPPER_LEFT,
    EXEC_MODEL_FRAGMENT,
    EXEC_MODEL_GLCOMPUTE,
    EXEC_MODEL_VERTEX,
    GLSL_CEIL,
    GLSL_COS,
    GLSL_EXP,
    GLSL_EXP2,
    GLSL_FABS,
    GLSL_FCLAMP,
    GLSL_FLOOR,
    GLSL_FMA,
    GLSL_FMAX,
    GLSL_FMIN,
    GLSL_FMIX,
    GLSL_FRACT,
    GLSL_INVERSE_SQRT,
    GLSL_LENGTH,
    GLSL_LOG,
    GLSL_LOG2,
    GLSL_NORMALIZE,
    GLSL_POW,
    GLSL_ROUND,
    GLSL_SIN,
    GLSL_SMOOTHSTEP,
    GLSL_SQRT,
    GLSL_STEP,
    IMG_OPERAND_LOD,
    OP_ACCESS_CHAIN,
    OP_BITCAST,
    OP_BITWISE_AND,
    OP_BITWISE_OR,
    OP_BITWISE_XOR,
    OP_BRANCH,
    OP_BRANCH_CONDITIONAL,
    OP_COMPOSITE_CONSTRUCT,
    OP_COMPOSITE_EXTRACT,
    OP_COMPOSITE_INSERT,
    OP_CONVERT_F_TO_S,
    OP_CONVERT_F_TO_U,
    OP_CONVERT_S_TO_F,
    OP_CONVERT_U_TO_F,
    OP_DOT,
    OP_F_ADD,
    OP_F_DIV,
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
    OP_IMAGE_FETCH,
    OP_IMAGE_QUERY_SIZE_LOD,
    OP_IMAGE_SAMPLE_EXPLICIT_LOD,
    OP_IMAGE_SAMPLE_IMPLICIT_LOD,
    OP_I_ADD,
    OP_I_EQUAL,
    OP_I_MUL,
    OP_I_NOT_EQUAL,
    OP_I_SUB,
    OP_KILL,
    OP_LOAD,
    OP_LOGICAL_AND,
    OP_LOGICAL_NOT,
    OP_LOGICAL_OR,
    OP_PHI,
    OP_RETURN,
    OP_SELECT,
    OP_SELECTION_MERGE,
    OP_SHIFT_LEFT_LOGICAL,
    OP_SHIFT_RIGHT_ARITHMETIC,
    OP_SHIFT_RIGHT_LOGICAL,
    OP_STORE,
    OP_S_DIV,
    OP_S_GREATER_THAN,
    OP_S_GREATER_THAN_EQUAL,
    OP_S_LESS_THAN,
    OP_S_LESS_THAN_EQUAL,
    OP_S_REM,
    OP_U_DIV,
    OP_U_GREATER_THAN,
    OP_U_GREATER_THAN_EQUAL,
    OP_U_LESS_THAN,
    OP_U_LESS_THAN_EQUAL,
    OP_U_MOD,
    OP_VECTOR_EXTRACT_DYNAMIC,
    OP_VECTOR_INSERT_DYNAMIC,
    OP_VECTOR_SHUFFLE,
    SC_INPUT,
    SC_OUTPUT,
    SC_STORAGE_BUFFER,
    SC_UNIFORM_CONSTANT,
    SELECTION_CONTROL_NONE,
    SPIRVBasicBlockBuilder,
    SPIRVModule,
)

TEXTURE_BINDING_BASE = 32


class UnsupportedAIRFeatureError(ValueError):
    """Raised when an AIR shader uses an instruction or feature outside Phase 2 scope."""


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


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    return (val + align - 1) & ~(align - 1)


def _parse_float_literal(tok: str) -> float:
    s = tok.strip()
    if s.startswith(('0x', '0X')) and len(s) == 18:
        # LLVM IR encodes exact floats as 64-bit IEEE-754 hex doubles (e.g. 0x3E80000000000000)
        bits = int(s, 16)
        return float(struct.unpack('>d', struct.pack('>Q', bits))[0])
    return float(s)


def _metal_type_name_to_llvm(type_name: str) -> str:
    clean = type_name.strip()
    table = {
        'float': 'float',
        'half': 'float',
        'float2': '<2 x float>',
        'float3': '<3 x float>',
        'float4': '<4 x float>',
        'half2': '<2 x float>',
        'half3': '<3 x float>',
        'half4': '<4 x float>',
        'int': 'i32',
        'uint': 'i32',
        'int2': '<2 x i32>',
        'int3': '<3 x i32>',
        'int4': '<4 x i32>',
        'uint2': '<2 x i32>',
        'uint3': '<3 x i32>',
        'uint4': '<4 x i32>',
        'bool': 'i1',
    }
    return table.get(clean, 'float')


# ---------------------------------------------------------------------------
# Core Translator
# ---------------------------------------------------------------------------

class _AIRFunctionTranslator:
    def __init__(self, air_mod: AIRModule, ep: AIREntryPoint, fn: AIRFunction):
        self.air_mod = air_mod
        self.ep = ep
        self.fn = fn
        self.spv = SPIRVModule()

        self.stage = ep.stage
        self.desc_set = 1 if self.stage == 'fragment' else 0
        self.type_cache: dict[str, _TypeDesc] = {}

        # SSA symbol tables
        self.ssa_values: dict[str, int] = {}
        self.ssa_types: dict[str, _TypeDesc] = {}
        # Pointer provenance for GEP / load / store on buffers:
        # maps SSA ptr name -> (base_var_id, current_elem_typedesc, index_id_tuple)
        self.ptr_chains: dict[str, tuple[int, _TypeDesc, tuple[int, ...]]] = {}
        # Texture parameter SSA name -> combined SampledImage global var ID
        self.texture_vars: dict[str, tuple[int, int, int]] = {}  # ssa -> (var_id, sampled_img_ty, raw_img_ty)

        self.interface_ids: list[int] = []
        self.output_targets: list[tuple[str, int, _TypeDesc]] = []  # (kind, out_var_id, ty_desc)
        self.descriptor_specs: list[DescriptorBindingSpec] = []
        self.stage_in_specs: list[StageIOSpec] = []
        self.stage_out_specs: list[StageIOSpec] = []

    # -- LLVM Type Lowering -------------------------------------------------

    def lower_type(self, llvm_ty: str) -> _TypeDesc:
        t = llvm_ty.strip()
        # Strip trailing parameter/return attributes such as `noundef`, `returned`
        t = re.sub(r'\b(?:noundef|returned|signext|zeroext|inreg)\b', '', t).strip()
        if t in self.type_cache:
            return self.type_cache[t]

        if t == 'void':
            desc = _TypeDesc('void', self.spv.type_void(), byte_size=0, alignment=1)
        elif t == 'i1':
            desc = _TypeDesc('bool', self.spv.type_bool(), byte_size=1, alignment=1)
        elif re.fullmatch(r'i(8|16|32|64)', t):
            # Lower i8/i16/i32/i64 to 32-bit unsigned int in SPIR-V Shader Logical mode
            # so shaders avoid requiring Int8/Int16/Int64 GPU hardware capabilities.
            desc = _TypeDesc('int', self.spv.type_int(32, 0), byte_size=4, alignment=4)
        elif t in ('float', 'half', 'double'):
            desc = _TypeDesc('float', self.spv.type_float(32), byte_size=4, alignment=4)
        elif t.startswith('<') and 'x' in t and t.endswith('>') and not t.startswith('<{'):
            m_vec = re.fullmatch(r'<\s*(\d+)\s*x\s*(.+)\s*>', t)
            if not m_vec:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM vector type: {t!r}')
            cnt = int(m_vec.group(1))
            elem = self.lower_type(m_vec.group(2))
            if cnt == 1:
                desc = elem
            else:
                vec_align = elem.byte_size * (4 if cnt == 3 else cnt)
                desc = _TypeDesc(
                    'vec',
                    self.spv.type_vector(elem.spv_id, cnt),
                    elem=elem,
                    count=cnt,
                    byte_size=elem.byte_size * cnt,
                    alignment=max(4, vec_align),
                )
        elif t.startswith('[') and t.endswith(']'):
            m_arr = re.fullmatch(r'\[\s*(\d+)\s*x\s*(.+)\s*\]', t)
            if not m_arr:
                raise UnsupportedAIRFeatureError(f'Unsupported LLVM array type: {t!r}')
            cnt = max(1, int(m_arr.group(1)))
            elem = self.lower_type(m_arr.group(2))
            stride = _align_up(elem.byte_size, elem.alignment)
            arr_id = self.spv.type_array(elem.spv_id, cnt, array_stride=stride)
            desc = _TypeDesc(
                'array',
                arr_id,
                elem=elem,
                count=cnt,
                byte_size=stride * cnt,
                alignment=elem.alignment,
            )
        elif t.startswith(('<{', '{')):
            packed = t.startswith('<{')
            inner = t[2:-2].strip() if packed else t[1:-1].strip()
            parts = split_top_level(inner, ',') if inner else []
            members = tuple(self.lower_type(p) for p in parts)
            offsets: list[int] = []
            cursor = 0
            max_align = 4
            for m in members:
                al = 1 if packed else m.alignment
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += m.byte_size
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
            )
        elif t.startswith('%'):
            clean_name = t.replace('"', '')
            if clean_name not in self.air_mod.structs:
                raise UnsupportedAIRFeatureError(f'Unknown named AIR struct type: {t!r}')
            member_strs, packed = self.air_mod.structs[clean_name]
            members = tuple(self.lower_type(p) for p in member_strs)
            offsets = []
            cursor = 0
            max_align = 4
            for m in members:
                al = 1 if packed else m.alignment
                cursor = _align_up(cursor, al)
                offsets.append(cursor)
                cursor += m.byte_size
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
            )
        elif t.startswith('ptr'):
            # Opaque pointer placeholder; concrete pointee types come from buffer analysis
            desc = _TypeDesc('ptr', self.spv.type_int(32, 0), byte_size=8, alignment=8)
        else:
            raise UnsupportedAIRFeatureError(f'Unsupported AIR LLVM type: {t!r}')

        self.type_cache[t] = desc
        return desc

    def _infer_buffer_elem_type(self, param_ssa: str, binding: AIRInputBinding) -> _TypeDesc:
        # 1. Inspect explicit `getelementptr [inbounds] <ElemTy>, ptr ... %param_ssa`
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
                        elem_ty_str = m.group(1).strip()
                        if elem_ty_str == '%"struct.metal::_atomic"':
                            raise UnsupportedAIRFeatureError('AIR atomic buffer operations are not yet lowered to SPIR-V')
                        return self.lower_type(elem_ty_str)

        # 2. Inspect direct `load <Ty>, ptr ... %param_ssa` or `store <Ty> ..., ptr ... %param_ssa`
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

        # 3. Synthesize from AIR metadata `struct_fields` or `arg_type_name`
        if binding.struct_fields:
            members = tuple(self.lower_type(_metal_type_name_to_llvm(f.type_name)) for f in binding.struct_fields)
            offsets = tuple(f.offset for f in binding.struct_fields)
            last_end = max((f.offset + f.size for f in binding.struct_fields), default=4)
            st_id = self.spv.type_struct([m.spv_id for m in members], name=binding.arg_type_name or 'AIRBufferStruct', member_offsets=offsets)
            return _TypeDesc('struct', st_id, members=members, member_offsets=offsets, byte_size=_align_up(last_end, 16), alignment=16)

        return self.lower_type(_metal_type_name_to_llvm(binding.arg_type_name or 'float4'))

    # -- Parameter, Input, Descriptor, and Output Setup ---------------------

    def _setup_interface_and_bindings(self, entry_block: SPIRVBasicBlockBuilder) -> None:
        inputs_by_param = {inp.param_index: inp for inp in self.ep.inputs}

        for param in self.fn.params:
            inp = inputs_by_param.get(param.index)
            if inp is None:
                continue

            if inp.kind == 'buffer':
                if inp.is_unused and not self._ssa_is_used(param.name):
                    continue
                elem_desc = self._infer_buffer_elem_type(param.name, inp)
                stride = _align_up(max(4, elem_desc.byte_size), elem_desc.alignment)
                rt_arr_id = self.spv.type_runtime_array(elem_desc.spv_id, array_stride=stride)
                block_struct_id = self.spv.type_struct(
                    [rt_arr_id],
                    name=f'BufferBlock_{inp.arg_name or inp.location_index}',
                    block=True,
                    member_offsets=[0],
                )
                read_only = inp.access == 'read'
                var_id = self.spv.global_variable(
                    SC_STORAGE_BUFFER,
                    block_struct_id,
                    name=inp.arg_name or f'buf_{inp.location_index}',
                    descriptor_set=self.desc_set,
                    binding=inp.location_index,
                    non_writable=read_only,
                )
                # Base chain `(var_id, elem_desc, (const_0,))` points to runtime array `block.elements`
                self.ptr_chains[param.name] = (var_id, elem_desc, (self.spv.const_u32(0),))
                self.descriptor_specs.append(
                    DescriptorBindingSpec(
                        stage=self.stage,
                        kind='buffer',
                        metal_index=inp.location_index,
                        descriptor_set=self.desc_set,
                        binding=inp.location_index,
                        access=inp.access,
                        name=inp.arg_name or f'buffer{inp.location_index}',
                    )
                )

            elif inp.kind == 'texture':
                if inp.is_unused and not self._ssa_is_used(param.name):
                    continue
                if 'read_write' in inp.access or inp.access == 'write':
                    raise UnsupportedAIRFeatureError('Read-write storage texture writes are not yet supported in Phase 2.B')
                f32_id = self.spv.type_float(32)
                img_ty = self.spv.type_image(f32_id, DIM_2D, sampled=1, image_format=0)
                sampled_img_ty = self.spv.type_sampled_image(img_ty)
                vk_binding = TEXTURE_BINDING_BASE + inp.location_index
                var_id = self.spv.global_variable(
                    SC_UNIFORM_CONSTANT,
                    sampled_img_ty,
                    name=inp.arg_name or f'tex_{inp.location_index}',
                    descriptor_set=self.desc_set,
                    binding=vk_binding,
                )
                self.texture_vars[param.name] = (var_id, sampled_img_ty, img_ty)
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
                # Combined image samplers bind at `32 + texture_index`, so standalone sampler handles are metadata-only
                continue

            elif inp.kind in ('vertex_id', 'instance_id'):
                u32_desc = self.lower_type('i32')
                builtin_code = BUILTIN_VERTEX_INDEX if inp.kind == 'vertex_id' else BUILTIN_INSTANCE_INDEX
                var_id = self.spv.global_variable(
                    SC_INPUT,
                    u32_desc.spv_id,
                    name=inp.arg_name or inp.kind,
                    builtin=builtin_code,
                )
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, u32_desc.spv_id, var_id)
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = u32_desc

            elif inp.kind == 'position' and self.stage == 'fragment':
                v4_desc = self.lower_type('<4 x float>')
                var_id = self.spv.global_variable(
                    SC_INPUT,
                    v4_desc.spv_id,
                    name='gl_FragCoord',
                    builtin=BUILTIN_FRAG_COORD,
                )
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, v4_desc.spv_id, var_id)
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = v4_desc

            elif inp.kind in ('fragment_input', 'vertex_input'):
                p_desc = self.lower_type(param.type_str)
                is_int_in_frag = self.stage == 'fragment' and (
                    p_desc.kind == 'int' or (p_desc.kind == 'vec' and p_desc.elem is not None and p_desc.elem.kind == 'int')
                )
                var_id = self.spv.global_variable(
                    SC_INPUT,
                    p_desc.spv_id,
                    name=inp.arg_name or f'in_{inp.location_index}',
                    location=inp.location_index,
                    flat=(inp.interpolation == 'flat' or is_int_in_frag),
                    no_perspective=(inp.interpolation == 'no_perspective'),
                )
                self.interface_ids.append(var_id)
                val_id = self.spv.emit_result(entry_block, OP_LOAD, p_desc.spv_id, var_id)
                self.ssa_values[param.name] = val_id
                self.ssa_types[param.name] = p_desc
                self.stage_in_specs.append(
                    StageIOSpec(location=inp.location_index, type_str=param.type_str, name=inp.arg_name or f'in_{inp.location_index}')
                )

            elif inp.kind in ('thread_position_in_grid', 'thread_position_in_threadgroup', 'threadgroup_position_in_grid'):
                builtin_map = {
                    'thread_position_in_grid': BUILTIN_GLOBAL_INVOCATION_ID,
                    'thread_position_in_threadgroup': BUILTIN_LOCAL_INVOCATION_ID,
                    'threadgroup_position_in_grid': BUILTIN_WORKGROUP_ID,
                }
                v3u_desc = self.lower_type('<3 x i32>')
                var_id = self.spv.global_variable(
                    SC_INPUT,
                    v3u_desc.spv_id,
                    name=inp.kind,
                    builtin=builtin_map[inp.kind],
                )
                self.interface_ids.append(var_id)
                vec3_val = self.spv.emit_result(entry_block, OP_LOAD, v3u_desc.spv_id, var_id)
                target_desc = self.lower_type(param.type_str)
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
                raise UnsupportedAIRFeatureError(f'Unsupported AIR input parameter kind: {inp.kind!r}')

        # Setup stage outputs
        ret_desc = self.lower_type(self.fn.return_type)
        if ret_desc.kind == 'void':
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
            for idx, out in enumerate(self.ep.outputs):
                member_desc = ret_desc.members[idx] if idx < len(ret_desc.members) else self.lower_type(_metal_type_name_to_llvm(out.type_name))
                self._register_single_output(out, member_desc)
        else:
            for out in self.ep.outputs:
                self._register_single_output(out, ret_desc)

    def _register_single_output(self, out: AIROutputBinding, ty_desc: _TypeDesc) -> None:
        if out.kind == 'position':
            var_id = self.spv.global_variable(SC_OUTPUT, ty_desc.spv_id, name='gl_Position', builtin=BUILTIN_POSITION)
            self.interface_ids.append(var_id)
            self.output_targets.append(('position', var_id, ty_desc))
        elif out.kind == 'depth':
            var_id = self.spv.global_variable(SC_OUTPUT, ty_desc.spv_id, name='gl_FragDepth', builtin=BUILTIN_FRAG_DEPTH)
            self.interface_ids.append(var_id)
            self.output_targets.append(('depth', var_id, ty_desc))
        else:
            var_id = self.spv.global_variable(SC_OUTPUT, ty_desc.spv_id, name=out.name or f'out_{out.index}', location=out.index)
            self.interface_ids.append(var_id)
            self.output_targets.append((out.kind, var_id, ty_desc))
            self.stage_out_specs.append(StageIOSpec(location=out.index, type_str=out.type_name, name=out.name))

    def _ssa_is_used(self, ssa_name: str) -> bool:
        pat = re.compile(re.escape(ssa_name) + r'(?![A-Za-z0-9_.$])')
        for blk in self.fn.blocks:
            for inst in blk.instructions:
                if pat.search(inst.text):
                    return True
        return False

    # -- Value & Constant Resolution ----------------------------------------

    def resolve_value(self, token: str, expected_type: _TypeDesc) -> int:
        tok = token.strip()
        # Strip LLVM parameter/operand annotations (`noundef`, `nocapture`, `readonly`)
        tok = re.sub(r'^(?:noundef|nocapture|readonly|readnone|nonnull)\s+', '', tok).strip()
        if tok in self.ssa_values:
            return self.ssa_values[tok]

        if tok in ('undef', 'poison'):
            return self.spv.undef_value(expected_type.spv_id)
        if tok == 'zeroinitializer':
            return self.spv.const_null(expected_type.spv_id)

        if expected_type.kind == 'bool':
            if tok in ('true', '1'):
                return self.spv.const_bool(True)
            if tok in ('false', '0'):
                return self.spv.const_bool(False)

        if expected_type.kind == 'int':
            return self.spv.const_u32(int(tok))

        if expected_type.kind == 'float':
            return self.spv.const_f32(_parse_float_literal(tok))

        if expected_type.kind == 'vec' and tok.startswith('<') and tok.endswith('>'):
            assert expected_type.elem is not None
            inner = tok[1:-1].strip()
            elem_tokens = split_top_level(inner, ',')
            elem_ids: list[int] = []
            for etok in elem_tokens:
                # e.g. `float 1.000000e+00` or `i32 0` or `float poison`
                parts = etok.rsplit(None, 1)
                val_str = parts[-1]
                elem_ids.append(self.resolve_value(val_str, expected_type.elem))
            if all(etok.endswith(('undef', 'poison')) for etok in elem_tokens):
                return self.spv.undef_value(expected_type.spv_id)
            return self.spv.const_composite(expected_type.spv_id, elem_ids)

        raise UnsupportedAIRFeatureError(f'Cannot resolve AIR value {tok!r} of type {expected_type.kind}')

    # -- Instruction Lowering -----------------------------------------------

    def translate(self) -> TranslatedShader:
        if not self.fn.blocks:
            raise UnsupportedAIRFeatureError(f'AIR entry point {self.ep.name!r} is a declaration without a body')

        void_id = self.spv.type_void()
        spv_fn = self.spv.new_function(void_id, name='main')

        block_map: dict[str, SPIRVBasicBlockBuilder] = {}
        for air_blk in self.fn.blocks:
            block_map[air_blk.label] = spv_fn.new_block(f'bb_{air_blk.label}')

        entry_spv_blk = block_map[self.fn.blocks[0].label]
        self._setup_interface_and_bindings(entry_spv_blk)

        # Pre-scan blocks that unconditionally discard so conditional branches know merge targets
        for b_idx, air_blk in enumerate(self.fn.blocks):
            spv_blk = block_map[air_blk.label]
            next_label = self.fn.blocks[b_idx + 1].label if b_idx + 1 < len(self.fn.blocks) else None
            for inst in air_blk.instructions:
                if spv_blk.terminated:
                    break
                self._lower_instruction(inst, spv_blk, block_map, next_label)

        exec_model = {
            'vertex': EXEC_MODEL_VERTEX,
            'fragment': EXEC_MODEL_FRAGMENT,
            'compute': EXEC_MODEL_GLCOMPUTE,
            'unknown': EXEC_MODEL_GLCOMPUTE,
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

    def _split_type_and_value(self, typed_operand: str) -> tuple[_TypeDesc, str]:
        s = typed_operand.strip()
        m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\s+(.+)$', s)
        if m_ptr:
            v_str = m_ptr.group(2).strip()
            # Strip trailing parameter/call operand attributes (`nocapture`, `readonly`, `noundef`) before `%ssa` or `@sym`
            v_tok = v_str.split()[-1]
            return self.lower_type(m_ptr.group(1)), v_tok
        if s.startswith(('<', '{', '[', '%')):
            if s.startswith('%') and ' ' in s:
                t_part, v_part = s.split(None, 1)
                return self.lower_type(t_part), v_part.strip()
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
        return self.lower_type(parts[0]), parts[1].strip()

    def _lower_instruction(
        self,
        inst: AIRInstruction,
        blk: SPIRVBasicBlockBuilder,
        block_map: dict[str, SPIRVBasicBlockBuilder],
        next_block_label: str | None,
    ) -> None:
        op = inst.opcode
        txt = inst.text

        # -- Return ---------------------------------------------------------
        if op == 'ret':
            rest = txt[3:].strip()
            if rest == 'void' or not rest:
                blk.emit_raw(OP_RETURN, is_terminator=True)
                return
            ret_ty, ret_val_str = self._split_type_and_value(rest)
            ret_id = self.resolve_value(ret_val_str, ret_ty)
            if ret_ty.kind == 'struct':
                for idx, (_kind, out_var_id, out_ty) in enumerate(self.output_targets):
                    field_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, out_ty.spv_id, ret_id, idx)
                    blk.emit_raw(OP_STORE, out_var_id, field_id)
            elif self.output_targets:
                _kind, out_var_id, _out_ty = self.output_targets[0]
                blk.emit_raw(OP_STORE, out_var_id, ret_id)
            blk.emit_raw(OP_RETURN, is_terminator=True)
            return

        # -- Branches -------------------------------------------------------
        if op == 'br':
            rest = txt[2:].strip()
            if rest.startswith('label '):
                lbl = rest.split('%', 1)[1].strip().strip('"')
                blk.emit_raw(OP_BRANCH, block_map[lbl].label_id, is_terminator=True)
                return
            m_cbr = re.match(r'^i1\s+([^,]+),\s*label\s+%("?[^,"]+"?),\s*label\s+%("?[^,"]+"?)$', rest)
            if not m_cbr:
                raise UnsupportedAIRFeatureError(f'Unsupported AIR branch syntax: {txt!r}')
            cond_id = self.resolve_value(m_cbr.group(1), self.lower_type('i1'))
            t_lbl = m_cbr.group(2).strip('"')
            f_lbl = m_cbr.group(3).strip('"')
            # Structured CFG merge target: if one branch jumps directly to the merge block,
            # use that merge block; otherwise use the post-dominator `f_lbl` or `next_block_label`.
            merge_lbl = f_lbl
            t_air = next((b for b in self.fn.blocks if b.label == t_lbl), None)
            if t_air and t_air.instructions:
                last_t = t_air.instructions[-1].text
                if last_t.startswith('br label %'):
                    cand = last_t.split('%', 1)[1].strip().strip('"')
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
            # Strip fast-math / wrap flags (`fast`, `nnan`, `ninf`, `nsz`, `arcp`, `contract`, `afn`, `reassoc`, `nuw`, `nsw`, `exact`)
            while True:
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|nuw|nsw|exact)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            halves = split_top_level(body, ',')
            ty_desc, lhs_str = self._split_type_and_value(halves[0])
            rhs_str = halves[1].strip()
            lhs_id = self.resolve_value(lhs_str, ty_desc)
            rhs_id = self.resolve_value(rhs_str, ty_desc)
            spv_op = bin_ops[op]
            if ty_desc.kind == 'bool':
                spv_op = {'and': OP_LOGICAL_AND, 'or': OP_LOGICAL_OR}.get(op, spv_op)
            res_id = self.spv.emit_result(blk, spv_op, ty_desc.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = ty_desc
            return

        if op == 'fneg':
            body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[4:].strip())
            ty_desc, val_str = self._split_type_and_value(body)
            val_id = self.resolve_value(val_str, ty_desc)
            res_id = self.spv.emit_result(blk, OP_F_NEGATE, ty_desc.spv_id, val_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = ty_desc
            return

        # -- Casts & Extensions ---------------------------------------------
        if op in ('zext', 'sext', 'trunc', 'uitofp', 'sitofp', 'fptoui', 'fptosi', 'fpext', 'fptrunc', 'bitcast'):
            body = re.sub(r'^nneg\s+', '', txt[len(op):].strip())
            src_part, dst_ty_str = body.rsplit(' to ', 1)
            src_ty, src_val_str = self._split_type_and_value(src_part)
            dst_ty = self.lower_type(dst_ty_str)
            src_id = self.resolve_value(src_val_str, src_ty)

            if src_ty.spv_id == dst_ty.spv_id:
                res_id = src_id
            elif op == 'uitofp':
                res_id = self.spv.emit_result(blk, OP_CONVERT_U_TO_F, dst_ty.spv_id, src_id)
            elif op == 'sitofp':
                s_ty = self._signed_equiv(src_ty)
                s_val = self.spv.emit_result(blk, OP_BITCAST, s_ty, src_id)
                res_id = self.spv.emit_result(blk, OP_CONVERT_S_TO_F, dst_ty.spv_id, s_val)
            elif op == 'fptoui':
                res_id = self.spv.emit_result(blk, OP_CONVERT_F_TO_U, dst_ty.spv_id, src_id)
            elif op == 'fptosi':
                s_ty = self._signed_equiv(dst_ty)
                tmp = self.spv.emit_result(blk, OP_CONVERT_F_TO_S, s_ty, src_id)
                res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, tmp)
            elif op == 'bitcast':
                res_id = self.spv.emit_result(blk, OP_BITCAST, dst_ty.spv_id, src_id)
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
                s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', body)
                if s2 == body:
                    break
                body = s2
            pred, rest = body.split(None, 1)
            halves = split_top_level(rest, ',')
            val_ty, lhs_str = self._split_type_and_value(halves[0])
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
                i_map = {
                    'eq': OP_I_EQUAL, 'ne': OP_I_NOT_EQUAL,
                    'ult': OP_U_LESS_THAN, 'ule': OP_U_LESS_THAN_EQUAL,
                    'ugt': OP_U_GREATER_THAN, 'uge': OP_U_GREATER_THAN_EQUAL,
                    'slt': OP_S_LESS_THAN, 'sle': OP_S_LESS_THAN_EQUAL,
                    'sgt': OP_S_GREATER_THAN, 'sge': OP_S_GREATER_THAN_EQUAL,
                }
                res_id = self.spv.emit_result(blk, i_map[pred], res_ty.spv_id, lhs_id, rhs_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = res_ty
            return

        if op == 'select':
            body = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc)\s+', '', txt[6:].strip())
            parts = split_top_level(body, ',')
            cond_ty, cond_str = self._split_type_and_value(parts[0])
            val_ty, t_str = self._split_type_and_value(parts[1])
            _, f_str = self._split_type_and_value(parts[2])
            if val_ty.kind == 'ptr':
                # Sampler select (e.g. `select i1 %10, ptr @__air_sampler_state, ptr @__air_sampler_state.1`):
                # Combined image samplers carry the sampler on the host descriptor side, so record a dummy ID.
                assert inst.result is not None
                self.ssa_values[inst.result] = 0
                self.ssa_types[inst.result] = val_ty
                return
            cond_id = self.resolve_value(cond_str, cond_ty)
            if val_ty.kind == 'vec' and cond_ty.kind == 'bool':
                vbool_ty = self.spv.type_vector(cond_ty.spv_id, val_ty.count)
                cond_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, vbool_ty, *([cond_id] * val_ty.count))
            t_id = self.resolve_value(t_str, val_ty)
            f_id = self.resolve_value(f_str, val_ty)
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
            assert vec_ty.elem is not None and inst.result is not None
            vec_id = self.resolve_value(vec_str, vec_ty)
            if idx_str.lstrip('-').isdigit():
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, vec_ty.elem.spv_id, vec_id, int(idx_str))
            else:
                idx_id = self.resolve_value(idx_str, idx_ty)
                res_id = self.spv.emit_result(blk, OP_VECTOR_EXTRACT_DYNAMIC, vec_ty.elem.spv_id, vec_id, idx_id)
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = vec_ty.elem
            return

        if op == 'insertelement':
            parts = split_top_level(txt[len('insertelement'):].strip(), ',')
            vec_ty, vec_str = self._split_type_and_value(parts[0])
            elem_ty, elem_str = self._split_type_and_value(parts[1])
            idx_ty, idx_str = self._split_type_and_value(parts[2])
            assert inst.result is not None
            vec_id = self.resolve_value(vec_str, vec_ty)
            elem_id = self.resolve_value(elem_str, elem_ty)
            if idx_str.lstrip('-').isdigit():
                res_id = self.spv.emit_result(blk, OP_COMPOSITE_INSERT, vec_ty.spv_id, elem_id, vec_id, int(idx_str))
            else:
                idx_id = self.resolve_value(idx_str, idx_ty)
                res_id = self.spv.emit_result(blk, OP_VECTOR_INSERT_DYNAMIC, vec_ty.spv_id, vec_id, elem_id, idx_id)
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = vec_ty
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
            if mask_rhs == 'zeroinitializer':
                lanes = [0] * out_cnt
            else:
                lanes = []
                for ltok in split_top_level(mask_rhs[1:-1], ','):
                    val_tok = ltok.rsplit(None, 1)[-1]
                    lanes.append(0xFFFFFFFF if val_tok in ('undef', 'poison') else int(val_tok))
            out_ty = self.lower_type(f'<{out_cnt} x {"float" if v1_ty.elem.kind == "float" else "i32"}>')
            v1_id = self.resolve_value(v1_str, v1_ty)
            v2_id = self.resolve_value(v2_str, v2_ty)
            res_id = self.spv.emit_result(blk, OP_VECTOR_SHUFFLE, out_ty.spv_id, v1_id, v2_id, *lanes)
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

        # -- Buffer Pointer Arithmetic, Load, and Store ---------------------
        if op == 'getelementptr':
            body = re.sub(r'^inbounds\s+', '', txt[len('getelementptr'):].strip())
            parts = split_top_level(body, ',')
            _src_elem_ty = self.lower_type(parts[0])
            _, base_ptr_ssa = self._split_type_and_value(parts[1])
            if base_ptr_ssa not in self.ptr_chains:
                raise UnsupportedAIRFeatureError(f'GEP on unknown pointer source {base_ptr_ssa!r} in {txt!r}')
            base_var_id, cur_desc, prev_indices = self.ptr_chains[base_ptr_ssa]

            u32_ty = self.lower_type('i32')
            new_indices = list(prev_indices)
            # First GEP index steps into the runtime array (if we are still at the array level `len(prev_indices) == 1`)
            for step_i, idx_part in enumerate(parts[2:]):
                _, idx_val_str = self._split_type_and_value(idx_part)
                if len(new_indices) == 1 and step_i == 0:
                    idx_id = self.resolve_value(idx_val_str, u32_ty)
                    new_indices.append(idx_id)
                else:
                    if cur_desc.kind == 'struct':
                        f_idx = int(idx_val_str)
                        cur_desc = cur_desc.members[f_idx]
                        new_indices.append(self.spv.const_u32(f_idx))
                    elif cur_desc.kind in ('array', 'vec') and cur_desc.elem is not None:
                        cur_desc = cur_desc.elem
                        new_indices.append(self.resolve_value(idx_val_str, u32_ty))
            assert inst.result is not None
            self.ptr_chains[inst.result] = (base_var_id, cur_desc, tuple(new_indices))
            return

        if op == 'load':
            body = re.sub(r'^volatile\s+', '', txt[4:].strip())
            parts = split_top_level(body, ',')
            val_ty = self.lower_type(parts[0])
            _, ptr_ssa = self._split_type_and_value(parts[1])
            ac_id = self._materialize_buffer_access_chain(blk, ptr_ssa, val_ty)
            res_id = self.spv.emit_result(blk, OP_LOAD, val_ty.spv_id, ac_id)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = val_ty
            return

        if op == 'store':
            body = re.sub(r'^volatile\s+', '', txt[5:].strip())
            parts = split_top_level(body, ',')
            val_ty, val_str = self._split_type_and_value(parts[0])
            _, ptr_ssa = self._split_type_and_value(parts[1])
            val_id = self.resolve_value(val_str, val_ty)
            ac_id = self._materialize_buffer_access_chain(blk, ptr_ssa, val_ty)
            blk.emit_raw(OP_STORE, ac_id, val_id)
            return

        # -- Intrinsic Calls ------------------------------------------------
        if op == 'call':
            self._lower_call(inst, blk)
            return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR instruction opcode {op!r}: {txt!r}')

    def _materialize_buffer_access_chain(
        self,
        blk: SPIRVBasicBlockBuilder,
        ptr_ssa: str,
        target_ty: _TypeDesc,
    ) -> int:
        if ptr_ssa not in self.ptr_chains:
            raise UnsupportedAIRFeatureError(f'Buffer load/store on untracked pointer {ptr_ssa!r}')
        base_var_id, cur_desc, indices = self.ptr_chains[ptr_ssa]
        effective_indices = list(indices)
        if len(effective_indices) == 1:
            # Direct dereference of buffer pointer (`*buf`) == element 0 of runtime array
            effective_indices.append(self.spv.const_u32(0))
            while cur_desc.kind == 'struct' and cur_desc.spv_id != target_ty.spv_id and cur_desc.members:
                effective_indices.append(self.spv.const_u32(0))
                cur_desc = cur_desc.members[0]
        ptr_ty_id = self.spv.type_pointer(SC_STORAGE_BUFFER, target_ty.spv_id)
        return self.spv.emit_result(blk, OP_ACCESS_CHAIN, ptr_ty_id, base_var_id, *effective_indices)

    def _signed_equiv(self, ty: _TypeDesc) -> int:
        s32 = self.spv.type_int(32, 1)
        if ty.kind == 'vec':
            return self.spv.type_vector(s32, ty.count)
        return s32

    def _lower_call(self, inst: AIRInstruction, blk: SPIRVBasicBlockBuilder) -> None:
        m_call = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\((.*)\)', inst.text)
        if not m_call:
            raise UnsupportedAIRFeatureError(f'Malformed AIR call instruction: {inst.text!r}')
        callee = m_call.group(1) or m_call.group(2)
        args_raw = split_top_level(m_call.group(3), ',') if m_call.group(3).strip() else []

        # Strip fast-math flags before return type
        ret_prefix = inst.text[:m_call.start()].strip()
        ret_prefix = re.sub(r'^call\s+', '', ret_prefix)
        while True:
            s2 = re.sub(r'^(?:fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|noundef)\s+', '', ret_prefix)
            if s2 == ret_prefix:
                break
            ret_prefix = s2

        if callee == 'air.discard_fragment':
            blk.emit_raw(OP_KILL, is_terminator=True)
            return

        if callee.startswith('air.sample_texture_2d.'):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            uv_ty, uv_str = self._split_type_and_value(args_raw[2])
            if tex_ssa not in self.texture_vars:
                raise UnsupportedAIRFeatureError(f'Unknown texture handle {tex_ssa!r} in {callee}')
            var_id, sampled_img_ty, _raw_img_ty = self.texture_vars[tex_ssa]
            sampled_img = self.spv.emit_result(blk, OP_LOAD, sampled_img_ty, var_id)
            uv_id = self.resolve_value(uv_str, uv_ty)
            v4f_ty = self.lower_type('<4 x float>')
            if self.stage == 'fragment':
                texel_id = self.spv.emit_result(blk, OP_IMAGE_SAMPLE_IMPLICIT_LOD, v4f_ty.spv_id, sampled_img, uv_id)
            else:
                lod0 = self.spv.const_f32(0.0)
                texel_id = self.spv.emit_result(
                    blk, OP_IMAGE_SAMPLE_EXPLICIT_LOD, v4f_ty.spv_id, sampled_img, uv_id, IMG_OPERAND_LOD, lod0
                )
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            if ret_ty.kind == 'struct':
                status0 = self.spv.const_u32(0)
                tup_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, texel_id, status0)
                self.ssa_values[inst.result] = tup_id
                self.ssa_types[inst.result] = ret_ty
            else:
                self.ssa_values[inst.result] = texel_id
                self.ssa_types[inst.result] = v4f_ty
            return

        if callee.startswith('air.read_texture_2d.'):
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            coord_ty, coord_str = self._split_type_and_value(args_raw[1])
            lod_ty, lod_str = self._split_type_and_value(args_raw[2]) if len(args_raw) > 2 else (self.lower_type('i32'), '0')
            var_id, sampled_img_ty, raw_img_ty = self.texture_vars[tex_ssa]
            sampled_img = self.spv.emit_result(blk, OP_LOAD, sampled_img_ty, var_id)
            raw_img = self.spv.emit_result(blk, OP_IMAGE, raw_img_ty, sampled_img)
            coord_id = self.resolve_value(coord_str, coord_ty)
            lod_id = self.resolve_value(lod_str, lod_ty)
            v4f_ty = self.lower_type('<4 x float>')
            texel_id = self.spv.emit_result(blk, OP_IMAGE_FETCH, v4f_ty.spv_id, raw_img, coord_id, IMG_OPERAND_LOD, lod_id)
            ret_ty = self.lower_type(ret_prefix)
            assert inst.result is not None
            if ret_ty.kind == 'struct':
                tup_id = self.spv.emit_result(blk, OP_COMPOSITE_CONSTRUCT, ret_ty.spv_id, texel_id, self.spv.const_u32(0))
                self.ssa_values[inst.result] = tup_id
                self.ssa_types[inst.result] = ret_ty
            else:
                self.ssa_values[inst.result] = texel_id
                self.ssa_types[inst.result] = v4f_ty
            return

        if callee in ('air.get_width_texture_2d', 'air.get_height_texture_2d'):
            self.spv.require_capability(CAP_IMAGE_QUERY)
            _, tex_ssa = self._split_type_and_value(args_raw[0])
            lod_ty, lod_str = self._split_type_and_value(args_raw[1]) if len(args_raw) > 1 else (self.lower_type('i32'), '0')
            var_id, sampled_img_ty, raw_img_ty = self.texture_vars[tex_ssa]
            sampled_img = self.spv.emit_result(blk, OP_LOAD, sampled_img_ty, var_id)
            raw_img = self.spv.emit_result(blk, OP_IMAGE, raw_img_ty, sampled_img)
            lod_id = self.resolve_value(lod_str, lod_ty)
            v2u_ty = self.lower_type('<2 x i32>')
            u32_ty = self.lower_type('i32')
            sz_vec = self.spv.emit_result(blk, OP_IMAGE_QUERY_SIZE_LOD, v2u_ty.spv_id, raw_img, lod_id)
            comp = 0 if 'width' in callee else 1
            dim_id = self.spv.emit_result(blk, OP_COMPOSITE_EXTRACT, u32_ty.spv_id, sz_vec, comp)
            assert inst.result is not None
            self.ssa_values[inst.result] = dim_id
            self.ssa_types[inst.result] = u32_ty
            return

        if callee.startswith('air.convert.'):
            src_ty, src_str = self._split_type_and_value(args_raw[0])
            dst_ty = self.lower_type(ret_prefix)
            src_id = self.resolve_value(src_str, src_ty)
            src_scalar = src_ty.elem.kind if src_ty.kind == 'vec' and src_ty.elem is not None else src_ty.kind
            dst_scalar = dst_ty.elem.kind if dst_ty.kind == 'vec' and dst_ty.elem is not None else dst_ty.kind
            if src_scalar == 'int' and dst_scalar == 'float':
                if '.s.' in callee:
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
            else:
                res_id = src_id
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        if callee.startswith(('air.dot.', 'llvm.FMulAdd.', 'air.saturate.')):
            dst_ty = self.lower_type(ret_prefix)
            parsed_args = [self._split_type_and_value(a) for a in args_raw]
            arg_ids = [self.resolve_value(s, t) for t, s in parsed_args]
            if callee.startswith('air.dot.'):
                res_id = self.spv.emit_result(blk, OP_DOT, dst_ty.spv_id, arg_ids[0], arg_ids[1])
            elif callee.startswith('air.saturate.'):
                arg_ty = parsed_args[0][0]
                z = self.resolve_value('zeroinitializer' if arg_ty.kind == 'vec' else '0.0', arg_ty)
                one = (
                    self.spv.const_composite(arg_ty.spv_id, [self.spv.const_f32(1.0)] * arg_ty.count)
                    if arg_ty.kind == 'vec'
                    else self.spv.const_f32(1.0)
                )
                res_id = self.spv.emit_glsl(blk, GLSL_FCLAMP, dst_ty.spv_id, arg_ids[0], z, one)
            else:
                res_id = self.spv.emit_glsl(blk, GLSL_FMA, dst_ty.spv_id, *arg_ids)
            assert inst.result is not None
            self.ssa_values[inst.result] = res_id
            self.ssa_types[inst.result] = dst_ty
            return

        glsl_table = (
            (('air.fast_fmax.', 'air.fmax.', 'llvm.maxnum.'), GLSL_FMAX),
            (('air.fast_fmin.', 'air.fmin.', 'llvm.minnum.'), GLSL_FMIN),
            (('air.fast_fabs.', 'air.fabs.', 'llvm.fabs.'), GLSL_FABS),
            (('air.fast_clamp.', 'air.clamp.'), GLSL_FCLAMP),
            (('air.mix.', 'air.fast_mix.'), GLSL_FMIX),
            (('air.fast_sin.', 'air.sin.', 'llvm.sin.'), GLSL_SIN),
            (('air.fast_cos.', 'air.cos.', 'llvm.cos.'), GLSL_COS),
            (('air.fast_sqrt.', 'air.sqrt.', 'llvm.sqrt.'), GLSL_SQRT),
            (('air.fast_rsqrt.', 'air.rsqrt.'), GLSL_INVERSE_SQRT),
            (('air.fast_floor.', 'air.floor.', 'llvm.floor.'), GLSL_FLOOR),
            (('air.fast_ceil.', 'air.ceil.', 'llvm.ceil.'), GLSL_CEIL),
            (('air.fast_fract.', 'air.fract.'), GLSL_FRACT),
            (('air.fast_round.', 'air.rint.', 'llvm.rint.'), GLSL_ROUND),
            (('air.fast_exp.', 'air.exp.', 'llvm.exp.'), GLSL_EXP),
            (('air.fast_exp2.', 'air.exp2.', 'llvm.exp2.'), GLSL_EXP2),
            (('air.fast_log.', 'air.log.', 'llvm.log.'), GLSL_LOG),
            (('air.fast_log2.', 'air.log2.', 'llvm.log2.'), GLSL_LOG2),
            (('air.fast_pow.', 'air.pow.', 'llvm.pow.'), GLSL_POW),
            (('air.fma.', 'llvm.fma.'), GLSL_FMA),
            (('air.step.',), GLSL_STEP),
            (('air.smoothstep.',), GLSL_SMOOTHSTEP),
            (('air.fast_length.', 'air.length.'), GLSL_LENGTH),
            (('air.fast_normalize.', 'air.normalize.'), GLSL_NORMALIZE),
        )
        for prefixes, glsl_op in glsl_table:
            if callee.startswith(prefixes):
                dst_ty = self.lower_type(ret_prefix)
                arg_ids = [self.resolve_value(s, t) for t, s in (self._split_type_and_value(a) for a in args_raw)]
                res_id = self.spv.emit_glsl(blk, glsl_op, dst_ty.spv_id, *arg_ids)
                assert inst.result is not None
                self.ssa_values[inst.result] = res_id
                self.ssa_types[inst.result] = dst_ty
                return

        raise UnsupportedAIRFeatureError(f'Unsupported AIR intrinsic call @{callee}')


# ---------------------------------------------------------------------------
# Public Glue API
# ---------------------------------------------------------------------------

def translate_air_module(
    module_or_path: AIRModule | bytes | str | Path,
    stage: str,
    *,
    entry_point: str | None = None,
) -> TranslatedShader:
    """Translate a specified stage/entry point of an AIR module into SPIR-V + reflection."""
    norm_stage = 'compute' if stage == 'kernel' else stage
    if norm_stage not in ('vertex', 'fragment', 'compute'):
        raise ValueError(f'Invalid shader stage {stage!r}; expected vertex, fragment, or compute')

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
    stage: str,
    *,
    entry_point: str | None = None,
) -> bytes:
    """Return raw Vulkan-compliant SPIR-V binary bytes for an AIR module + stage."""
    return translate_air_module(module_or_path, stage, entry_point=entry_point).spirv_bytes
