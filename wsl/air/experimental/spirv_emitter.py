#!/usr/bin/env python3
"""Khronos-compliant SPIR-V 1.3 binary module emitter for Vulkan 1.1 - 1.4.

Emits valid binary SPIR-V modules (`0x07230203` magic, version `1.3`, Logical
`GLSL450` memory model) in strict Khronos section order:
  1. Capabilities
  2. Extensions
  3. ExtInstImport (`GLSL.std.450`)
  4. MemoryModel (`Logical GLSL450`)
  5. EntryPoints
  6. ExecutionModes (`OriginUpperLeft`, `LocalSize`, `DepthReplacing`)
  7. Debug (`OpName`, `OpMemberName`)
  8. Annotations (`OpDecorate`, `OpMemberDecorate`)
  9. Types, Constants, SpecConstants, and Global Variables (deduplicated)
  10. Functions (entry-block `Function` variables, `OpPhi` headers, basic blocks, terminators)

Includes `validate_spirv_bytes` which runs Khronos `spirv-val --target-env vulkan1.3`
when installed and always verifies binary header/word-count structural invariants.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import shutil
import struct
import subprocess
from typing import Sequence

# ---------------------------------------------------------------------------
# SPIR-V Magic, Versions, & Enumerants
# ---------------------------------------------------------------------------

SPIRV_MAGIC = 0x07230203
SPIRV_VERSION_1_3 = 0x00010300
SPIRV_GENERATOR_MACRUN = 0x4D43524E  # 'MCRN'

# Capabilities
CAP_MATRIX = 0
CAP_SHADER = 1
CAP_FLOAT16 = 9
CAP_CLIP_DISTANCE = 32
CAP_CULL_DISTANCE = 33
CAP_IMAGE_CUBE_ARRAY = 34
CAP_SAMPLE_RATE_SHADING = 35
CAP_SAMPLED_1D = 43
CAP_IMAGE_1D = 44
CAP_SAMPLED_BUFFER = 45
CAP_IMAGE_BUFFER = 46
CAP_IMAGE_QUERY = 50
CAP_DERIVATIVE_CONTROL = 51
CAP_STORAGE_IMAGE_EXTENDED_FORMATS = 54
CAP_STORAGE_IMAGE_READ_WITHOUT_FORMAT = 55
CAP_STORAGE_IMAGE_WRITE_WITHOUT_FORMAT = 56
CAP_GROUP_NON_UNIFORM = 61
CAP_SHADER_VIEWPORT_INDEX_LAYER_EXT = 5254

# Addressing & Memory Models
ADDR_MODEL_LOGICAL = 0
MEM_MODEL_GLSL450 = 1

# Execution Models
EXEC_MODEL_VERTEX = 0
EXEC_MODEL_FRAGMENT = 4
EXEC_MODEL_GLCOMPUTE = 5

# Execution Modes
EXEC_MODE_ORIGIN_UPPER_LEFT = 7
EXEC_MODE_DEPTH_REPLACING = 12
EXEC_MODE_LOCAL_SIZE = 17

# Storage Classes
SC_UNIFORM_CONSTANT = 0
SC_INPUT = 1
SC_UNIFORM = 2
SC_OUTPUT = 3
SC_WORKGROUP = 4
SC_PRIVATE = 6
SC_FUNCTION = 7
SC_PUSH_CONSTANT = 9
SC_STORAGE_BUFFER = 12

# Image Dimensionality
DIM_1D = 0
DIM_2D = 1
DIM_3D = 2
DIM_CUBE = 3
DIM_BUFFER = 5

# Image Formats
IMAGE_FORMAT_UNKNOWN = 0
IMAGE_FORMAT_RGBA32F = 1
IMAGE_FORMAT_RGBA16F = 2
IMAGE_FORMAT_R32F = 3
IMAGE_FORMAT_RGBA8 = 4
IMAGE_FORMAT_R32UI = 33

# Decorations
DEC_SPEC_ID = 1
DEC_BLOCK = 2
DEC_ROW_MAJOR = 4
DEC_COL_MAJOR = 5
DEC_ARRAY_STRIDE = 6
DEC_MATRIX_STRIDE = 7
DEC_BUILTIN = 11
DEC_NO_PERSPECTIVE = 13
DEC_FLAT = 14
DEC_NON_WRITABLE = 24
DEC_NON_READABLE = 25
DEC_LOCATION = 30
DEC_BINDING = 33
DEC_DESCRIPTOR_SET = 34
DEC_OFFSET = 35

# BuiltIns
BUILTIN_POSITION = 0
BUILTIN_POINT_SIZE = 1
BUILTIN_CLIP_DISTANCE = 3
BUILTIN_VERTEX_ID = 5
BUILTIN_INSTANCE_ID = 6
BUILTIN_PRIMITIVE_ID = 7
BUILTIN_LAYER = 9
BUILTIN_VIEWPORT_INDEX = 10
BUILTIN_FRAG_COORD = 15
BUILTIN_POINT_COORD = 16
BUILTIN_FRONT_FACING = 17
BUILTIN_SAMPLE_ID = 18
BUILTIN_SAMPLE_MASK = 20
BUILTIN_FRAG_DEPTH = 22
BUILTIN_NUM_WORKGROUPS = 24
BUILTIN_WORKGROUP_SIZE = 25
BUILTIN_WORKGROUP_ID = 26
BUILTIN_LOCAL_INVOCATION_ID = 27
BUILTIN_GLOBAL_INVOCATION_ID = 28
BUILTIN_LOCAL_INVOCATION_INDEX = 29
BUILTIN_SUBGROUP_SIZE = 36
BUILTIN_NUM_SUBGROUPS = 38
BUILTIN_SUBGROUP_ID = 40
BUILTIN_SUBGROUP_LOCAL_INVOCATION_ID = 41
BUILTIN_VERTEX_INDEX = 42
BUILTIN_INSTANCE_INDEX = 43

# Scopes & Memory Semantics (for barriers & atomics)
SCOPE_DEVICE = 1
SCOPE_WORKGROUP = 2
SCOPE_SUBGROUP = 3
SCOPE_INVOCATION = 4

MEM_SEMANTICS_NONE = 0x0
MEM_SEMANTICS_ACQUIRE = 0x2
MEM_SEMANTICS_RELEASE = 0x4
MEM_SEMANTICS_ACQUIRE_RELEASE = 0x8
MEM_SEMANTICS_UNIFORM_MEMORY = 0x40
MEM_SEMANTICS_SUBGROUP_MEMORY = 0x80
MEM_SEMANTICS_WORKGROUP_MEMORY = 0x100
MEM_SEMANTICS_IMAGE_MEMORY = 0x800

# Function / Selection / Loop Control
FUNC_CONTROL_NONE = 0
SELECTION_CONTROL_NONE = 0
LOOP_CONTROL_NONE = 0

# Image Operands
IMG_OPERAND_BIAS = 0x00000001
IMG_OPERAND_LOD = 0x00000002
IMG_OPERAND_GRAD = 0x00000004
IMG_OPERAND_CONST_OFFSET = 0x00000008
IMG_OPERAND_OFFSET = 0x00000010
IMG_OPERAND_SAMPLE = 0x00000040
IMG_OPERAND_MIN_LOD = 0x00000080

# GLSL.std.450 Extended Instruction Numbers
GLSL_ROUND = 1
GLSL_ROUND_EVEN = 2
GLSL_TRUNC = 3
GLSL_FABS = 4
GLSL_SABS = 5
GLSL_FSIGN = 6
GLSL_SSIGN = 7
GLSL_FLOOR = 8
GLSL_CEIL = 9
GLSL_FRACT = 10
GLSL_RADIANS = 11
GLSL_DEGREES = 12
GLSL_SIN = 13
GLSL_COS = 14
GLSL_TAN = 15
GLSL_ASIN = 16
GLSL_ACOS = 17
GLSL_ATAN = 18
GLSL_SINH = 19
GLSL_COSH = 20
GLSL_TANH = 21
GLSL_ASINH = 22
GLSL_ACOSH = 23
GLSL_ATANH = 24
GLSL_ATAN2 = 25
GLSL_POW = 26
GLSL_EXP = 27
GLSL_LOG = 28
GLSL_EXP2 = 29
GLSL_LOG2 = 30
GLSL_SQRT = 31
GLSL_INVERSE_SQRT = 32
GLSL_DETERMINANT = 33
GLSL_MATRIX_INVERSE = 34
GLSL_MODF_STRUCT = 36
GLSL_FMIN = 37
GLSL_UMIN = 38
GLSL_SMIN = 39
GLSL_FMAX = 40
GLSL_UMAX = 41
GLSL_SMAX = 42
GLSL_FCLAMP = 43
GLSL_UCLAMP = 44
GLSL_SCLAMP = 45
GLSL_FMIX = 46
GLSL_STEP = 48
GLSL_SMOOTHSTEP = 49
GLSL_FMA = 50
GLSL_FREXP_STRUCT = 52
GLSL_LDEXP = 53
GLSL_PACK_SNORM_4X8 = 54
GLSL_PACK_UNORM_4X8 = 55
GLSL_PACK_SNORM_2X16 = 56
GLSL_PACK_UNORM_2X16 = 57
GLSL_PACK_HALF_2X16 = 58
GLSL_UNPACK_SNORM_2X16 = 60
GLSL_UNPACK_UNORM_2X16 = 61
GLSL_UNPACK_HALF_2X16 = 62
GLSL_UNPACK_SNORM_4X8 = 63
GLSL_UNPACK_UNORM_4X8 = 64
GLSL_LENGTH = 66
GLSL_DISTANCE = 67
GLSL_CROSS = 68
GLSL_NORMALIZE = 69
GLSL_FACE_FORWARD = 70
GLSL_REFLECT = 71
GLSL_REFRACT = 72
GLSL_FIND_ILSB = 73
GLSL_FIND_SMSB = 74
GLSL_FIND_UMSB = 75
GLSL_NMIN = 79
GLSL_NMAX = 80
GLSL_NCLAMP = 81

# SPIR-V Core Opcodes
OP_NOP = 0
OP_UNDEF = 1
OP_NAME = 5
OP_MEMBER_NAME = 6
OP_EXTENSION = 10
OP_EXT_INST_IMPORT = 11
OP_EXT_INST = 12
OP_MEMORY_MODEL = 14
OP_ENTRY_POINT = 15
OP_EXECUTION_MODE = 16
OP_CAPABILITY = 17
OP_TYPE_VOID = 19
OP_TYPE_BOOL = 20
OP_TYPE_INT = 21
OP_TYPE_FLOAT = 22
OP_TYPE_VECTOR = 23
OP_TYPE_MATRIX = 24
OP_TYPE_IMAGE = 25
OP_TYPE_SAMPLER = 26
OP_TYPE_SAMPLED_IMAGE = 27
OP_TYPE_ARRAY = 28
OP_TYPE_RUNTIME_ARRAY = 29
OP_TYPE_STRUCT = 30
OP_TYPE_POINTER = 32
OP_TYPE_FUNCTION = 33
OP_CONSTANT_TRUE = 41
OP_CONSTANT_FALSE = 42
OP_CONSTANT = 43
OP_CONSTANT_COMPOSITE = 44
OP_CONSTANT_NULL = 46
OP_SPEC_CONSTANT_TRUE = 48
OP_SPEC_CONSTANT_FALSE = 49
OP_SPEC_CONSTANT = 50
OP_SPEC_CONSTANT_COMPOSITE = 51
OP_FUNCTION = 54
OP_FUNCTION_PARAMETER = 55
OP_FUNCTION_END = 56
OP_FUNCTION_CALL = 57
OP_VARIABLE = 59
OP_LOAD = 61
OP_STORE = 62
OP_COPY_MEMORY = 63
OP_ACCESS_CHAIN = 65
OP_DECORATE = 71
OP_MEMBER_DECORATE = 72
OP_VECTOR_EXTRACT_DYNAMIC = 77
OP_VECTOR_INSERT_DYNAMIC = 78
OP_VECTOR_SHUFFLE = 79
OP_COMPOSITE_CONSTRUCT = 80
OP_COMPOSITE_EXTRACT = 81
OP_COMPOSITE_INSERT = 82
OP_COPY_OBJECT = 83
OP_TRANSPOSE = 84
OP_SAMPLED_IMAGE = 86
OP_IMAGE_SAMPLE_IMPLICIT_LOD = 87
OP_IMAGE_SAMPLE_EXPLICIT_LOD = 88
OP_IMAGE_SAMPLE_DREF_IMPLICIT_LOD = 89
OP_IMAGE_SAMPLE_DREF_EXPLICIT_LOD = 90
OP_IMAGE_FETCH = 95
OP_IMAGE_GATHER = 96
OP_IMAGE_DREF_GATHER = 97
OP_IMAGE_READ = 98
OP_IMAGE_WRITE = 99
OP_IMAGE = 100
OP_IMAGE_QUERY_SIZE_LOD = 103
OP_IMAGE_QUERY_SIZE = 104
OP_IMAGE_QUERY_LEVELS = 106
OP_IMAGE_QUERY_SAMPLES = 107
OP_CONVERT_F_TO_U = 109
OP_CONVERT_F_TO_S = 110
OP_CONVERT_S_TO_F = 111
OP_CONVERT_U_TO_F = 112
OP_U_CONVERT = 113
OP_S_CONVERT = 114
OP_F_CONVERT = 115
OP_BITCAST = 124
OP_S_NEGATE = 126
OP_F_NEGATE = 127
OP_I_ADD = 128
OP_F_ADD = 129
OP_I_SUB = 130
OP_F_SUB = 131
OP_I_MUL = 132
OP_F_MUL = 133
OP_U_DIV = 134
OP_S_DIV = 135
OP_F_DIV = 136
OP_U_MOD = 137
OP_S_REM = 138
OP_S_MOD = 139
OP_F_REM = 140
OP_F_MOD = 141
OP_VECTOR_TIMES_SCALAR = 142
OP_MATRIX_TIMES_SCALAR = 143
OP_VECTOR_TIMES_MATRIX = 144
OP_MATRIX_TIMES_VECTOR = 145
OP_MATRIX_TIMES_MATRIX = 146
OP_DOT = 148
OP_I_ADD_CARRY = 149
OP_I_SUB_BORROW = 150
OP_ANY = 154
OP_ALL = 155
OP_IS_NAN = 156
OP_IS_INF = 157
OP_LOGICAL_EQUAL = 164
OP_LOGICAL_NOT_EQUAL = 165
OP_LOGICAL_OR = 166
OP_LOGICAL_AND = 167
OP_LOGICAL_NOT = 168
OP_SELECT = 169
OP_I_EQUAL = 170
OP_I_NOT_EQUAL = 171
OP_U_GREATER_THAN = 172
OP_S_GREATER_THAN = 173
OP_U_GREATER_THAN_EQUAL = 174
OP_S_GREATER_THAN_EQUAL = 175
OP_U_LESS_THAN = 176
OP_S_LESS_THAN = 177
OP_U_LESS_THAN_EQUAL = 178
OP_S_LESS_THAN_EQUAL = 179
OP_F_ORD_EQUAL = 180
OP_F_UNORD_EQUAL = 181
OP_F_ORD_NOT_EQUAL = 182
OP_F_UNORD_NOT_EQUAL = 183
OP_F_ORD_LESS_THAN = 184
OP_F_UNORD_LESS_THAN = 185
OP_F_ORD_GREATER_THAN = 186
OP_F_UNORD_GREATER_THAN = 187
OP_F_ORD_LESS_THAN_EQUAL = 188
OP_F_UNORD_LESS_THAN_EQUAL = 189
OP_F_ORD_GREATER_THAN_EQUAL = 190
OP_F_UNORD_GREATER_THAN_EQUAL = 191
OP_SHIFT_RIGHT_LOGICAL = 194
OP_SHIFT_RIGHT_ARITHMETIC = 195
OP_SHIFT_LEFT_LOGICAL = 196
OP_BITWISE_OR = 197
OP_BITWISE_XOR = 198
OP_BITWISE_AND = 199
OP_NOT = 200
OP_BIT_FIELD_INSERT = 201
OP_BIT_FIELD_S_EXTRACT = 202
OP_BIT_FIELD_U_EXTRACT = 203
OP_BIT_REVERSE = 204
OP_BIT_COUNT = 205
OP_DPDX = 207
OP_DPDY = 208
OP_FWIDTH = 209
OP_DPDX_FINE = 210
OP_DPDY_FINE = 211
OP_FWIDTH_FINE = 212
OP_DPDX_COARSE = 213
OP_DPDY_COARSE = 214
OP_FWIDTH_COARSE = 215
OP_CONTROL_BARRIER = 224
OP_MEMORY_BARRIER = 225
OP_ATOMIC_LOAD = 227
OP_ATOMIC_STORE = 228
OP_ATOMIC_EXCHANGE = 229
OP_ATOMIC_COMPARE_EXCHANGE = 230
OP_ATOMIC_I_INCREMENT = 232
OP_ATOMIC_I_DECREMENT = 233
OP_ATOMIC_I_ADD = 234
OP_ATOMIC_I_SUB = 235
OP_ATOMIC_S_MIN = 236
OP_ATOMIC_U_MIN = 237
OP_ATOMIC_S_MAX = 238
OP_ATOMIC_U_MAX = 239
OP_ATOMIC_AND = 240
OP_ATOMIC_OR = 241
OP_ATOMIC_XOR = 242
OP_PHI = 245
OP_LOOP_MERGE = 246
OP_SELECTION_MERGE = 247
OP_LABEL = 248
OP_BRANCH = 249
OP_BRANCH_CONDITIONAL = 250
OP_SWITCH = 251
OP_KILL = 252
OP_RETURN = 253
OP_RETURN_VALUE = 254
OP_UNREACHABLE = 255


def encode_string_words(text: str) -> list[int]:
    """Encode a UTF-8 string into null-terminated 32-bit little-endian SPIR-V words."""
    raw = text.encode('utf-8') + b'\x00'
    pad = (4 - (len(raw) % 4)) % 4
    raw += b'\x00' * pad
    return list(struct.unpack(f'<{len(raw) // 4}I', raw))


def encode_inst(opcode: int, *operands: int) -> list[int]:
    word_count = 1 + len(operands)
    header = ((word_count & 0xFFFF) << 16) | (opcode & 0xFFFF)
    return [header, *(w & 0xFFFFFFFF for w in operands)]


@dataclass
class SPIRVBasicBlockBuilder:
    label_id: int
    phis: list[list[int]] = field(default_factory=list)
    local_vars: list[list[int]] = field(default_factory=list)
    body: list[list[int]] = field(default_factory=list)
    terminated: bool = False

    def emit_phi(self, result_type_id: int, result_id: int, pairs: Sequence[tuple[int, int]]) -> None:
        flat: list[int] = [result_type_id, result_id]
        for val_id, pred_lbl_id in pairs:
            flat.append(val_id)
            flat.append(pred_lbl_id)
        self.phis.append(encode_inst(OP_PHI, *flat))

    def emit_raw(self, opcode: int, *operands: int, is_terminator: bool = False) -> None:
        if self.terminated:
            return
        self.body.append(encode_inst(opcode, *operands))
        if is_terminator:
            self.terminated = True


@dataclass
class SPIRVFunctionBuilder:
    module: SPIRVModule
    func_id: int
    return_type_id: int
    func_type_id: int
    control: int = FUNC_CONTROL_NONE
    param_words: list[list[int]] = field(default_factory=list)
    blocks: list[SPIRVBasicBlockBuilder] = field(default_factory=list)

    def add_parameter(self, param_type_id: int, name: str | None = None) -> int:
        pid = self.module.alloc_id(name)
        self.param_words.append(encode_inst(OP_FUNCTION_PARAMETER, param_type_id, pid))
        return pid

    def new_block(self, name: str | None = None) -> SPIRVBasicBlockBuilder:
        lbl = self.module.alloc_id(name)
        blk = SPIRVBasicBlockBuilder(label_id=lbl)
        self.blocks.append(blk)
        return blk

    def add_local_variable(self, pointee_type_id: int, name: str | None = None, initializer_id: int | None = None) -> int:
        if not self.blocks:
            self.new_block('entry')
        ptr_ty = self.module.type_pointer(SC_FUNCTION, pointee_type_id)
        vid = self.module.alloc_id(name)
        ops = [ptr_ty, vid, SC_FUNCTION]
        if initializer_id is not None:
            ops.append(initializer_id)
        # SPIR-V rule: all Function-storage OpVariables MUST reside at the top of the entry block.
        self.blocks[0].local_vars.append(encode_inst(OP_VARIABLE, *ops))
        return vid

    def encode(self) -> list[int]:
        words: list[int] = []
        words.extend(encode_inst(OP_FUNCTION, self.return_type_id, self.func_id, self.control, self.func_type_id))
        for pw in self.param_words:
            words.extend(pw)
        for idx, blk in enumerate(self.blocks):
            words.extend(encode_inst(OP_LABEL, blk.label_id))
            for phi_w in blk.phis:
                words.extend(phi_w)
            if idx == 0:
                for lv in blk.local_vars:
                    words.extend(lv)
            for inst in blk.body:
                words.extend(inst)
        words.extend(encode_inst(OP_FUNCTION_END))
        return words


class SPIRVModule:
    """Structured SPIR-V 1.3 binary emitter with deduplicated type/constant tables."""

    def __init__(self, *, version: int = SPIRV_VERSION_1_3):
        self.version = version
        self._next_id = 1

        self._capabilities: list[int] = []
        self._extensions: list[str] = []
        self._ext_imports: dict[str, int] = {}
        self._entry_points: list[tuple[int, int, str, list[int]]] = []
        self._execution_modes: list[list[int]] = []
        self._debug_insts: list[list[int]] = []
        self._decorations: list[list[int]] = []
        self._types_consts_globals: list[list[int]] = []
        self._functions: list[SPIRVFunctionBuilder] = []

        self._type_cache: dict[tuple[object, ...], int] = {}
        self._const_cache: dict[tuple[object, ...], int] = {}

        self.require_capability(CAP_SHADER)

    @property
    def bound(self) -> int:
        return self._next_id

    def alloc_id(self, debug_name: str | None = None) -> int:
        ident = self._next_id
        self._next_id += 1
        if debug_name:
            self.set_name(ident, debug_name)
        return ident

    # -- Module Header Sections ---------------------------------------------

    def require_capability(self, capability: int) -> None:
        if capability not in self._capabilities:
            self._capabilities.append(capability)

    def require_extension(self, ext_name: str) -> None:
        if ext_name not in self._extensions:
            self._extensions.append(ext_name)

    def import_glsl_std450(self) -> int:
        existing = self._ext_imports.get('GLSL.std.450')
        if existing is not None:
            return existing
        ext_id = self.alloc_id()
        self._ext_imports['GLSL.std.450'] = ext_id
        return ext_id

    def set_name(self, target_id: int, name: str) -> None:
        self._debug_insts.append(encode_inst(OP_NAME, target_id, *encode_string_words(name)))

    def set_member_name(self, struct_type_id: int, member_index: int, name: str) -> None:
        self._debug_insts.append(encode_inst(OP_MEMBER_NAME, struct_type_id, member_index, *encode_string_words(name)))

    def decorate(self, target_id: int, decoration: int, *extra_literals: int) -> None:
        self._decorations.append(encode_inst(OP_DECORATE, target_id, decoration, *extra_literals))

    def member_decorate(self, struct_type_id: int, member_index: int, decoration: int, *extra_literals: int) -> None:
        self._decorations.append(encode_inst(OP_MEMBER_DECORATE, struct_type_id, member_index, decoration, *extra_literals))

    def add_entry_point(self, exec_model: int, func_id: int, name: str, interface_ids: Sequence[int]) -> None:
        seen: set[int] = set()
        uniq: list[int] = []
        for iid in interface_ids:
            if iid not in seen:
                seen.add(iid)
                uniq.append(iid)
        self._entry_points.append((exec_model, func_id, name, uniq))

    def add_execution_mode(self, func_id: int, mode: int, *literals: int) -> None:
        self._execution_modes.append(encode_inst(OP_EXECUTION_MODE, func_id, mode, *literals))

    # -- Deduplicated Type Constructors -------------------------------------

    def type_void(self) -> int:
        key = ('void',)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_VOID, tid))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_bool(self) -> int:
        key = ('bool',)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_BOOL, tid))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_int(self, width: int = 32, signed: int = 0) -> int:
        key = ('int', width, signed)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_INT, tid, width, signed))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_float(self, width: int = 32) -> int:
        if width == 16:
            self.require_capability(CAP_FLOAT16)
        key = ('float', width)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_FLOAT, tid, width))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_vector(self, component_type_id: int, count: int) -> int:
        key = ('vec', component_type_id, count)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_VECTOR, tid, component_type_id, count))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_matrix(self, column_vec_type_id: int, column_count: int) -> int:
        self.require_capability(CAP_MATRIX)
        key = ('mat', column_vec_type_id, column_count)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_MATRIX, tid, column_vec_type_id, column_count))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_image(
        self,
        sampled_type_id: int,
        dim: int = DIM_2D,
        *,
        depth: int = 0,
        arrayed: int = 0,
        ms: int = 0,
        sampled: int = 1,
        image_format: int = 0,
    ) -> int:
        if dim == DIM_1D:
            self.require_capability(CAP_SAMPLED_1D if sampled == 1 else CAP_IMAGE_1D)
        elif dim == DIM_CUBE and arrayed == 1:
            self.require_capability(CAP_IMAGE_CUBE_ARRAY)
        elif dim == DIM_BUFFER:
            self.require_capability(CAP_SAMPLED_BUFFER if sampled == 1 else CAP_IMAGE_BUFFER)
        if sampled == 2 and image_format == IMAGE_FORMAT_UNKNOWN:
            self.require_capability(CAP_STORAGE_IMAGE_READ_WITHOUT_FORMAT)
            self.require_capability(CAP_STORAGE_IMAGE_WRITE_WITHOUT_FORMAT)
        key = ('image', sampled_type_id, dim, depth, arrayed, ms, sampled, image_format)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(
                encode_inst(OP_TYPE_IMAGE, tid, sampled_type_id, dim, depth, arrayed, ms, sampled, image_format)
            )
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_sampler(self) -> int:
        key = ('sampler',)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_SAMPLER, tid))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_sampled_image(self, image_type_id: int) -> int:
        key = ('sampled_image', image_type_id)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_SAMPLED_IMAGE, tid, image_type_id))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_array(self, elem_type_id: int, length: int, *, array_stride: int | None = None) -> int:
        len_const = self.const_u32(max(1, length))
        key = ('array', elem_type_id, len_const, array_stride)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_ARRAY, tid, elem_type_id, len_const))
            if array_stride is not None:
                self.decorate(tid, DEC_ARRAY_STRIDE, array_stride)
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_runtime_array(self, elem_type_id: int, *, array_stride: int) -> int:
        key = ('rt_array', elem_type_id, array_stride)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_RUNTIME_ARRAY, tid, elem_type_id))
            self.decorate(tid, DEC_ARRAY_STRIDE, array_stride)
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_struct(
        self,
        member_types: Sequence[int],
        *,
        name: str | None = None,
        block: bool = False,
        member_offsets: Sequence[int] | None = None,
        deduplicate: bool = False,
    ) -> int:
        if deduplicate and not block and member_offsets is None:
            key = ('struct', tuple(member_types))
            if key in self._type_cache:
                return self._type_cache[key]
        tid = self.alloc_id(name)
        self._types_consts_globals.append(encode_inst(OP_TYPE_STRUCT, tid, *member_types))
        if block:
            self.decorate(tid, DEC_BLOCK)
        if member_offsets is not None:
            for idx, off in enumerate(member_offsets):
                self.member_decorate(tid, idx, DEC_OFFSET, off)
        if deduplicate and not block and member_offsets is None:
            self._type_cache[('struct', tuple(member_types))] = tid
        return tid

    def type_pointer(self, storage_class: int, pointee_type_id: int) -> int:
        key = ('ptr', storage_class, pointee_type_id)
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_POINTER, tid, storage_class, pointee_type_id))
            self._type_cache[key] = tid
        return self._type_cache[key]

    def type_function(self, return_type_id: int, param_types: Sequence[int] = ()) -> int:
        key = ('fn', return_type_id, tuple(param_types))
        if key not in self._type_cache:
            tid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_TYPE_FUNCTION, tid, return_type_id, *param_types))
            self._type_cache[key] = tid
        return self._type_cache[key]

    # -- Constants, SpecConstants, & Global Variables -----------------------

    def const_bool(self, value: bool) -> int:
        bval = bool(value)
        key = ('bool', bval)
        if key not in self._const_cache:
            bty = self.type_bool()
            cid = self.alloc_id()
            op = OP_CONSTANT_TRUE if bval else OP_CONSTANT_FALSE
            self._types_consts_globals.append(encode_inst(op, bty, cid))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def spec_const_bool(self, spec_id: int, default: bool = False, *, name: str | None = None) -> int:
        bty = self.type_bool()
        cid = self.alloc_id(name)
        op = OP_SPEC_CONSTANT_TRUE if default else OP_SPEC_CONSTANT_FALSE
        self._types_consts_globals.append(encode_inst(op, bty, cid))
        self.decorate(cid, DEC_SPEC_ID, spec_id)
        return cid

    def spec_const_u32(self, spec_id: int, default: int = 0, *, name: str | None = None) -> int:
        uty = self.type_int(32, 0)
        cid = self.alloc_id(name)
        self._types_consts_globals.append(encode_inst(OP_SPEC_CONSTANT, uty, cid, default & 0xFFFFFFFF))
        self.decorate(cid, DEC_SPEC_ID, spec_id)
        return cid

    def spec_const_f32(self, spec_id: int, default: float = 0.0, *, name: str | None = None) -> int:
        fty = self.type_float(32)
        bits = struct.unpack('<I', struct.pack('<f', float(default)))[0]
        cid = self.alloc_id(name)
        self._types_consts_globals.append(encode_inst(OP_SPEC_CONSTANT, fty, cid, bits))
        self.decorate(cid, DEC_SPEC_ID, spec_id)
        return cid

    def const_int(self, int_type_id: int, value: int, *, width: int = 32) -> int:
        masked = value & ((1 << width) - 1)
        key = ('int', int_type_id, width, masked)
        if key not in self._const_cache:
            cid = self.alloc_id()
            if width <= 32:
                words = [masked & 0xFFFFFFFF]
            else:
                words = [masked & 0xFFFFFFFF, (masked >> 32) & 0xFFFFFFFF]
            self._types_consts_globals.append(encode_inst(OP_CONSTANT, int_type_id, cid, *words))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def const_u32(self, value: int) -> int:
        return self.const_int(self.type_int(32, 0), value, width=32)

    def const_i32(self, value: int) -> int:
        return self.const_int(self.type_int(32, 1), value, width=32)

    def const_f32(self, value: float) -> int:
        bits = struct.unpack('<I', struct.pack('<f', float(value)))[0]
        fty = self.type_float(32)
        key = ('f32', fty, bits)
        if key not in self._const_cache:
            cid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_CONSTANT, fty, cid, bits))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def const_composite(self, composite_type_id: int, constituent_ids: Sequence[int]) -> int:
        key = ('comp', composite_type_id, tuple(constituent_ids))
        if key not in self._const_cache:
            cid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_CONSTANT_COMPOSITE, composite_type_id, cid, *constituent_ids))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def const_null(self, type_id: int) -> int:
        key = ('null', type_id)
        if key not in self._const_cache:
            cid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_CONSTANT_NULL, type_id, cid))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def undef_value(self, type_id: int) -> int:
        key = ('undef', type_id)
        if key not in self._const_cache:
            cid = self.alloc_id()
            self._types_consts_globals.append(encode_inst(OP_UNDEF, type_id, cid))
            self._const_cache[key] = cid
        return self._const_cache[key]

    def global_variable(
        self,
        storage_class: int,
        pointee_type_id: int,
        *,
        name: str | None = None,
        location: int | None = None,
        builtin: int | None = None,
        descriptor_set: int | None = None,
        binding: int | None = None,
        flat: bool = False,
        no_perspective: bool = False,
        non_writable: bool = False,
        non_readable: bool = False,
        initializer_id: int | None = None,
    ) -> int:
        ptr_ty = self.type_pointer(storage_class, pointee_type_id)
        vid = self.alloc_id(name)
        ops = [ptr_ty, vid, storage_class]
        if initializer_id is not None:
            ops.append(initializer_id)
        self._types_consts_globals.append(encode_inst(OP_VARIABLE, *ops))
        if location is not None:
            self.decorate(vid, DEC_LOCATION, location)
        if builtin is not None:
            self.decorate(vid, DEC_BUILTIN, builtin)
        if descriptor_set is not None:
            self.decorate(vid, DEC_DESCRIPTOR_SET, descriptor_set)
        if binding is not None:
            self.decorate(vid, DEC_BINDING, binding)
        if flat:
            self.decorate(vid, DEC_FLAT)
        if no_perspective:
            self.decorate(vid, DEC_NO_PERSPECTIVE)
        if non_writable:
            self.decorate(vid, DEC_NON_WRITABLE)
        if non_readable:
            self.decorate(vid, DEC_NON_READABLE)
        return vid

    # -- Functions & Instruction Emission -----------------------------------

    def new_function(
        self,
        return_type_id: int,
        param_types: Sequence[int] = (),
        *,
        name: str | None = None,
    ) -> SPIRVFunctionBuilder:
        fn_ty = self.type_function(return_type_id, param_types)
        fid = self.alloc_id(name)
        fn = SPIRVFunctionBuilder(module=self, func_id=fid, return_type_id=return_type_id, func_type_id=fn_ty)
        self._functions.append(fn)
        return fn

    def emit_result(
        self,
        block: SPIRVBasicBlockBuilder,
        opcode: int,
        result_type_id: int,
        *operands: int,
        name: str | None = None,
    ) -> int:
        rid = self.alloc_id(name)
        block.emit_raw(opcode, result_type_id, rid, *operands)
        return rid

    def emit_glsl(
        self,
        block: SPIRVBasicBlockBuilder,
        glsl_inst: int,
        result_type_id: int,
        *operands: int,
    ) -> int:
        ext_set = self.import_glsl_std450()
        return self.emit_result(block, OP_EXT_INST, result_type_id, ext_set, glsl_inst, *operands)

    # -- Binary Serialization -----------------------------------------------

    def to_words(self) -> list[int]:
        words: list[int] = [
            SPIRV_MAGIC,
            self.version,
            SPIRV_GENERATOR_MACRUN,
            self.bound,
            0,
        ]
        for cap in self._capabilities:
            words.extend(encode_inst(OP_CAPABILITY, cap))
        for ext in self._extensions:
            words.extend(encode_inst(OP_EXTENSION, *encode_string_words(ext)))
        for ext_name, ext_id in self._ext_imports.items():
            words.extend(encode_inst(OP_EXT_INST_IMPORT, ext_id, *encode_string_words(ext_name)))
        words.extend(encode_inst(OP_MEMORY_MODEL, ADDR_MODEL_LOGICAL, MEM_MODEL_GLSL450))
        for exec_model, fn_id, ep_name, iface in self._entry_points:
            words.extend(encode_inst(OP_ENTRY_POINT, exec_model, fn_id, *encode_string_words(ep_name), *iface))
        for em in self._execution_modes:
            words.extend(em)
        for dbg in self._debug_insts:
            words.extend(dbg)
        for dec in self._decorations:
            words.extend(dec)
        for tcg in self._types_consts_globals:
            words.extend(tcg)
        for fn in self._functions:
            words.extend(fn.encode())
        words[3] = self.bound
        return words

    def to_bytes(self) -> bytes:
        words = self.to_words()
        return struct.pack(f'<{len(words)}I', *words)


def validate_spirv_bytes(
    spirv_bytes: bytes,
    *,
    target_env: str = 'vulkan1.3',
    require_spirv_val: bool = False,
) -> tuple[bool, str]:
    """Validate SPIR-V binary invariants and run `spirv-val` if installed."""
    if len(spirv_bytes) < 20 or len(spirv_bytes) % 4 != 0:
        return False, f'Invalid SPIR-V byte length {len(spirv_bytes)}'
    magic, _version, _gen, bound, reserved = struct.unpack_from('<5I', spirv_bytes, 0)
    if magic != SPIRV_MAGIC:
        return False, f'Invalid SPIR-V magic {magic:#x}'
    if bound < 1 or reserved != 0:
        return False, f'Invalid SPIR-V header bound={bound} reserved={reserved}'

    total_words = len(spirv_bytes) // 4
    words = struct.unpack(f'<{total_words}I', spirv_bytes)
    cursor = 5
    saw_memory_model = False
    saw_entry_point = False
    while cursor < total_words:
        header = words[cursor]
        wcount = header >> 16
        opcode = header & 0xFFFF
        if wcount == 0 or cursor + wcount > total_words:
            return False, f'Malformed instruction word count {wcount} at word {cursor} (opcode={opcode})'
        if opcode == OP_MEMORY_MODEL:
            saw_memory_model = True
        elif opcode == OP_ENTRY_POINT:
            saw_entry_point = True
        cursor += wcount

    if not saw_memory_model or not saw_entry_point:
        return False, 'SPIR-V module missing OpMemoryModel or OpEntryPoint'

    spirv_val = shutil.which('spirv-val')
    if spirv_val is None:
        if require_spirv_val:
            return False, 'spirv-val binary is not installed in PATH'
        return True, 'structural-ok (spirv-val not in PATH)'

    proc = subprocess.run(
        [spirv_val, '--target-env', target_env, '-'],
        input=spirv_bytes,
        capture_output=True,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).decode('utf-8', 'replace').strip()
        return False, f'spirv-val failed: {err}'
    return True, 'spirv-val-ok'
