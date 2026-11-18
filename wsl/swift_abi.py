"""Swift ARM64 Darwin ABI helpers: calling convention, tagged/bridge pointers, and object/metadata layouts.

Verified against Apple's Swift runtime ABI (SwiftShims/RefCount.h, BridgeObject.h,
MetadataValues.h, Metadata.h, Casting.h) and the macOS 27.2 (26B123) arm64e
libswiftCore.dylib image in dyld_shared_cache_arm64e.
"""
from __future__ import annotations

import ctypes
import struct
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple

UINT64_MASK = (1 << 64) - 1
UINT32_MASK = (1 << 32) - 1

# ---------------------------------------------------------------------------
# ARM64 Darwin pointer, ISA, Objective-C TaggedPointer, and Swift BridgeObject
# ---------------------------------------------------------------------------

ARM64_VA_MASK = (1 << 48) - 1
# Verified in macOS 27.2 libswiftCore (_swift_getObjectType @ 0x18062ff14,
# _swift_isUniquelyReferenced_nonNull @ 0x1806efd28): `and x16, x8, #0x7ffffffffffff8`.
ARM64_SWIFT_ISA_MASK = 0x007FFFFFFFFFFFF8
ARM64_OBJC_ISA_MASK = 0x0000000FFFFFFFF8

# Objective-C ARM64 Darwin tagged pointers set MSB (bit 63).
OBJC_TAG_MASK = 1 << 63
OBJC_TAG_BASIC_INDEX_MASK = 0x7
OBJC_TAG_EXTENDED_SENTINEL = 0x7
OBJC_TAG_EXT_INDEX_SHIFT = 55
OBJC_TAG_EXT_INDEX_MASK = 0xFF

# Swift BridgeObject on ARM64 Darwin (verified against _swift_bridgeObjectRetain
# @ 0x18062e804 and _swift_bridgeObjectRelease @ 0x18062f398):
# - Bit 63: ObjC tagged pointer / Swift small-value immediate -> ARC is a no-op.
# - Bit 62: Non-native Objective-C reference bit (when bit 63 == 0).
# - Bits 2..0: Low spare tag bits on 8-byte-aligned heap pointers.
BRIDGE_TAGGED_VALUE_BIT = 1 << 63
BRIDGE_NON_NATIVE_OBJC_BIT = 1 << 62
BRIDGE_LOW_SPARE_BITS_MASK = 0x7
BRIDGE_OBJECT_POINTER_MASK = 0x0FFFFFFFFFFFFFF8

# ---------------------------------------------------------------------------
# HeapObject & 64-bit InlineRefCounts (RefCountBitsInt<8, true>)
# ---------------------------------------------------------------------------

HEAP_OBJECT_HEADER_STRUCT = struct.Struct('<QQ')
HEAP_OBJECT_HEADER_SIZE = HEAP_OBJECT_HEADER_STRUCT.size  # 16 bytes

PURE_SWIFT_DEALLOC_SHIFT = 0
PURE_SWIFT_DEALLOC_MASK = 1 << PURE_SWIFT_DEALLOC_SHIFT  # 0x1

UNOWNED_REF_COUNT_SHIFT = 1
UNOWNED_REF_COUNT_BITS = 31
UNOWNED_REF_COUNT_ONE = 1 << UNOWNED_REF_COUNT_SHIFT  # 0x2
UNOWNED_REF_COUNT_MAX = (1 << UNOWNED_REF_COUNT_BITS) - 1
UNOWNED_REF_COUNT_MASK = UNOWNED_REF_COUNT_MAX << UNOWNED_REF_COUNT_SHIFT  # 0xFFFFFFFE

IS_DEINITING_SHIFT = 32
IS_DEINITING_MASK = 1 << IS_DEINITING_SHIFT  # 0x1_0000_0000

STRONG_EXTRA_REF_COUNT_SHIFT = 33
STRONG_EXTRA_REF_COUNT_BITS = 30
STRONG_EXTRA_REF_COUNT_ONE = 1 << STRONG_EXTRA_REF_COUNT_SHIFT  # 0x2_0000_0000 (8589934592)
STRONG_EXTRA_REF_COUNT_MAX = (1 << STRONG_EXTRA_REF_COUNT_BITS) - 1
STRONG_EXTRA_REF_COUNT_MASK = STRONG_EXTRA_REF_COUNT_MAX << STRONG_EXTRA_REF_COUNT_SHIFT

USE_SLOW_RC_SHIFT = 63
USE_SLOW_RC_MASK = 1 << USE_SLOW_RC_SHIFT  # 0x80000000_00000000

# Live objects start with PureSwiftDealloc=1 and UnownedRefCount=1 (+1 live bias),
# StrongExtraRefCount=0 (meaning strong refcount == 1). Verified in _swift_allocObject:
# `mov w8, #3; stp x17, x8, [x0]`.
INITIAL_INLINE_REF_COUNTS = PURE_SWIFT_DEALLOC_MASK | UNOWNED_REF_COUNT_ONE  # 0x3
INITIAL_OBJC_INLINE_REF_COUNTS = UNOWNED_REF_COUNT_ONE  # 0x2 (PureSwiftDealloc=0)

# Immortal objects set UseSlowRC (bit 63) and all low 32 bits (`cmn w1, #1`).
IMMORTAL_LOW_BITS = 0xFFFFFFFF
IMMORTAL_REF_COUNTS = USE_SLOW_RC_MASK | IMMORTAL_LOW_BITS  # 0x80000000_FFFFFFFF

# Side-table pointer encoding when UseSlowRC == 1 and low 32 bits != 0xFFFFFFFF:
# `HeapObjectSideTableEntry *entry = (bits & SIDE_TABLE_RAW_MASK) << 3`
SIDE_TABLE_RAW_MASK = (1 << 62) - 1
SIDE_TABLE_SHIFT = 3
SIDE_TABLE_REFCOUNTS_OFFSET = 16

# ---------------------------------------------------------------------------
# Swift Metadata Kinds, Class Flags, Cast Flags, Protocol Conformance Flags
# ---------------------------------------------------------------------------

METADATA_KIND_CLASS = 0x000
METADATA_KIND_IS_NON_TYPE = 0x400
METADATA_KIND_MAX_ENUMERATED = 0x7FF

METADATA_KIND_STRUCT = 0x200
METADATA_KIND_ENUM = 0x201
METADATA_KIND_OPTIONAL = 0x202
METADATA_KIND_FOREIGN_CLASS = 0x203
METADATA_KIND_FOREIGN_REFERENCE_TYPE = 0x204
METADATA_KIND_OPAQUE = 0x300
METADATA_KIND_TUPLE = 0x301
METADATA_KIND_FUNCTION = 0x302
METADATA_KIND_EXISTENTIAL = 0x303
METADATA_KIND_METATYPE = 0x304
METADATA_KIND_OBJC_CLASS_WRAPPER = 0x305  # 773
METADATA_KIND_EXISTENTIAL_METATYPE = 0x306
METADATA_KIND_HEAP_LOCAL_VARIABLE = 0x400
METADATA_KIND_HEAP_GENERIC_LOCAL_VARIABLE = 0x500
METADATA_KIND_ERROR_OBJECT = 0x501

# objc_class.bits low flags
FAST_IS_SWIFT_LEGACY = 0x1
FAST_IS_SWIFT_STABLE = 0x2

# Swift ClassFlags (at ClassMetadata + 40 on 64-bit)
SWIFT_CLASS_IS_SWIFT_PRE_STABLE = 0x1
SWIFT_CLASS_USES_SWIFT_REFCOUNTING = 0x2
SWIFT_CLASS_HAS_CUSTOM_OBJC_NAME = 0x4

# DynamicCastFlags (include/swift/Runtime/Casting.h)
DYNAMIC_CAST_UNCONDITIONAL = 0x1
DYNAMIC_CAST_TAKE_ON_SUCCESS = 0x2
DYNAMIC_CAST_DESTROY_ON_FAILURE = 0x4
DYNAMIC_CAST_ISOLATED_CONFORMANCE = 0x8

# TypeReferenceKind in ProtocolConformanceFlags ((flags >> 3) & 0x7)
TYPE_REF_DIRECT_TYPE_DESCRIPTOR = 0x0
TYPE_REF_INDIRECT_TYPE_DESCRIPTOR = 0x1
TYPE_REF_DIRECT_OBJC_CLASS_NAME = 0x2
TYPE_REF_INDIRECT_OBJC_CLASS = 0x3


# ---------------------------------------------------------------------------
# ctypes Structures for C/Python Interop
# ---------------------------------------------------------------------------

class CHeapObject(ctypes.Structure):
    """16-byte Swift HeapObject header in 64-bit guest memory."""
    _fields_ = [
        ('metadata', ctypes.c_uint64),
        ('refCounts', ctypes.c_uint64),
    ]


class CValueWitnessTable(ctypes.Structure):
    """Standard Swift ValueWitnessTable prefix through extraInhabitantCount."""
    _fields_ = [
        ('initializeBufferWithCopyOfBuffer', ctypes.c_uint64),
        ('destroy', ctypes.c_uint64),
        ('initializeWithCopy', ctypes.c_uint64),
        ('assignWithCopy', ctypes.c_uint64),
        ('initializeWithTake', ctypes.c_uint64),
        ('assignWithTake', ctypes.c_uint64),
        ('getEnumTagSinglePayload', ctypes.c_uint64),
        ('storeEnumTagSinglePayload', ctypes.c_uint64),
        ('size', ctypes.c_uint64),
        ('stride', ctypes.c_uint64),
        ('flags', ctypes.c_uint32),
        ('extraInhabitantCount', ctypes.c_uint32),
    ]


class CSwiftClassMetadata(ctypes.Structure):
    """64-bit ARM64 Darwin Swift ClassMetadata layout (starting at address point +0, with -16/-8 header)."""
    _fields_ = [
        ('isa', ctypes.c_uint64),                 # +0
        ('superclass', ctypes.c_uint64),          # +8
        ('cache_buckets', ctypes.c_uint64),       # +16
        ('cache_mask_occupied', ctypes.c_uint64), # +24
        ('rodata_bits', ctypes.c_uint64),         # +32 (ro | FAST_IS_SWIFT_STABLE)
        ('flags', ctypes.c_uint32),               # +40 (ClassFlags)
        ('instanceAddressPoint', ctypes.c_uint32),# +44
        ('instanceSize', ctypes.c_uint32),        # +48
        ('instanceAlignMask', ctypes.c_uint16),   # +52
        ('reserved', ctypes.c_uint16),            # +54
        ('classSize', ctypes.c_uint32),           # +56
        ('classAddressPoint', ctypes.c_uint32),   # +60
        ('description', ctypes.c_uint64),         # +64 (ClassDescriptor *)
        ('ivarDestroyer', ctypes.c_uint64),       # +72
    ]


class CProtocolConformanceDescriptor(ctypes.Structure):
    """16-byte TargetProtocolConformanceDescriptor fixed header."""
    _fields_ = [
        ('protocolDescriptorOffset', ctypes.c_int32),
        ('nominalTypeDescriptorOffset', ctypes.c_int32),
        ('witnessTablePatternOffset', ctypes.c_int32),
        ('conformanceFlags', ctypes.c_uint32),
    ]


# ---------------------------------------------------------------------------
# TaggedPointer & BridgeObject Unpacking
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TaggedPointerInfo:
    raw: int
    is_tagged: bool
    is_extended: bool
    tag: int
    payload: int


def is_objc_tagged_pointer(raw: int) -> bool:
    """True when `raw` has the ARM64 Darwin Objective-C tagged pointer MSB set."""
    return bool((raw & UINT64_MASK) & OBJC_TAG_MASK)


def unpack_tagged_pointer(raw: int) -> TaggedPointerInfo:
    """Decode an ARM64 Darwin Objective-C tagged pointer (unobfuscated layout)."""
    val = raw & UINT64_MASK
    if not (val & OBJC_TAG_MASK):
        return TaggedPointerInfo(raw=val, is_tagged=False, is_extended=False, tag=0, payload=val)
    basic_tag = val & OBJC_TAG_BASIC_INDEX_MASK
    if basic_tag == OBJC_TAG_EXTENDED_SENTINEL:
        ext_tag = (val >> OBJC_TAG_EXT_INDEX_SHIFT) & OBJC_TAG_EXT_INDEX_MASK
        payload = (val >> 3) & ((1 << 52) - 1)
        return TaggedPointerInfo(raw=val, is_tagged=True, is_extended=True, tag=ext_tag, payload=payload)
    payload = (val >> 3) & ((1 << 60) - 1)
    return TaggedPointerInfo(raw=val, is_tagged=True, is_extended=False, tag=basic_tag, payload=payload)


@dataclass(frozen=True)
class BridgeObjectInfo:
    raw: int
    is_nil: bool
    is_tagged_value: bool
    is_objc_bridged: bool
    is_native_swift: bool
    object_pointer: int
    spare_bits: int


def unpack_bridge_object(raw: int) -> BridgeObjectInfo:
    """Unpack an ARM64 Darwin Swift BridgeObject into its kind, heap address, and spare bits."""
    val = raw & UINT64_MASK
    if val == 0:
        return BridgeObjectInfo(
            raw=0,
            is_nil=True,
            is_tagged_value=False,
            is_objc_bridged=False,
            is_native_swift=False,
            object_pointer=0,
            spare_bits=0,
        )
    if val & BRIDGE_TAGGED_VALUE_BIT:
        return BridgeObjectInfo(
            raw=val,
            is_nil=False,
            is_tagged_value=True,
            is_objc_bridged=False,
            is_native_swift=False,
            object_pointer=0,
            spare_bits=val & ~BRIDGE_OBJECT_POINTER_MASK,
        )
    is_objc = bool(val & BRIDGE_NON_NATIVE_OBJC_BIT)
    ptr = val & BRIDGE_OBJECT_POINTER_MASK
    spare = val & ~BRIDGE_OBJECT_POINTER_MASK
    return BridgeObjectInfo(
        raw=val,
        is_nil=False,
        is_tagged_value=False,
        is_objc_bridged=is_objc,
        is_native_swift=not is_objc,
        object_pointer=ptr,
        spare_bits=spare,
    )


def pack_bridge_object(pointer: int, *, objc: bool = False, spare_bits: int = 0) -> int:
    """Pack a heap pointer into a Swift BridgeObject word."""
    ptr = pointer & BRIDGE_OBJECT_POINTER_MASK
    if spare_bits & ~(BRIDGE_LOW_SPARE_BITS_MASK | (0x3 << 60)):
        raise ValueError(f'Invalid BridgeObject spare bits: {spare_bits:#x}')
    word = ptr | (spare_bits & UINT64_MASK)
    if objc:
        word |= BRIDGE_NON_NATIVE_OBJC_BIT
    return word & UINT64_MASK


# ---------------------------------------------------------------------------
# InlineRefCounts & HeapObject Header Helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InlineRefCounts:
    """Decoded 64-bit Swift InlineRefCounts word (`object + 8`)."""
    bits: int = INITIAL_INLINE_REF_COUNTS

    @property
    def use_slow_rc(self) -> bool:
        return bool(self.bits & USE_SLOW_RC_MASK)

    @property
    def is_immortal(self) -> bool:
        return self.use_slow_rc and (self.bits & UINT32_MASK) == IMMORTAL_LOW_BITS

    @property
    def has_side_table(self) -> bool:
        return self.use_slow_rc and not self.is_immortal

    @property
    def side_table_address(self) -> int:
        if not self.has_side_table:
            return 0
        return ((self.bits & SIDE_TABLE_RAW_MASK) << SIDE_TABLE_SHIFT) & ARM64_VA_MASK

    @property
    def pure_swift_dealloc(self) -> bool:
        return False if self.use_slow_rc else bool(self.bits & PURE_SWIFT_DEALLOC_MASK)

    @property
    def unowned_count(self) -> int:
        if self.use_slow_rc:
            return 0
        return (self.bits & UNOWNED_REF_COUNT_MASK) >> UNOWNED_REF_COUNT_SHIFT

    @property
    def is_deiniting(self) -> bool:
        if self.use_slow_rc:
            return False
        return bool(self.bits & IS_DEINITING_MASK)

    @property
    def strong_extra_count(self) -> int:
        if self.use_slow_rc:
            return 0
        return (self.bits & STRONG_EXTRA_REF_COUNT_MASK) >> STRONG_EXTRA_REF_COUNT_SHIFT

    @property
    def strong_count(self) -> Optional[int]:
        """Effective strong reference count, or None when immortal / side-tabled."""
        if self.is_immortal or self.has_side_table:
            return None
        if self.is_deiniting:
            return 0
        return self.strong_extra_count + 1

    @property
    def is_uniquely_referenced(self) -> bool:
        """Matches `_swift_isUniquelyReferenced_nonNull` inline fast path: `(bits >> 32) == 0`."""
        if self.use_slow_rc:
            return False
        return (self.bits >> 32) == 0

    @classmethod
    def make(
        cls,
        *,
        strong_count: int = 1,
        unowned_count: int = 1,
        is_deiniting: bool = False,
        pure_swift_dealloc: bool = True,
        immortal: bool = False,
    ) -> 'InlineRefCounts':
        if immortal:
            return cls(IMMORTAL_REF_COUNTS)
        if strong_count < 0 or (strong_count == 0 and not is_deiniting):
            raise ValueError('Live inline HeapObject must have strong_count >= 1 unless is_deiniting=True')
        extra = 0 if is_deiniting else (strong_count - 1)
        if extra > STRONG_EXTRA_REF_COUNT_MAX:
            raise ValueError('strong_count exceeds inline 30-bit extra refcount capacity')
        if not 0 <= unowned_count <= UNOWNED_REF_COUNT_MAX:
            raise ValueError('unowned_count exceeds inline 31-bit capacity')
        word = (1 if pure_swift_dealloc else 0)
        word |= (unowned_count << UNOWNED_REF_COUNT_SHIFT)
        if is_deiniting:
            word |= IS_DEINITING_MASK
        word |= (extra << STRONG_EXTRA_REF_COUNT_SHIFT)
        return cls(word & UINT64_MASK)


@dataclass(frozen=True)
class HeapObjectHeader:
    """16-byte Swift HeapObject header (`{ metadata, refCounts }`)."""
    metadata: int
    ref_counts: InlineRefCounts

    @property
    def clean_metadata(self) -> int:
        return self.metadata & ARM64_SWIFT_ISA_MASK

    def to_bytes(self) -> bytes:
        return HEAP_OBJECT_HEADER_STRUCT.pack(self.metadata & UINT64_MASK, self.ref_counts.bits & UINT64_MASK)

    @classmethod
    def from_bytes(cls, data: bytes) -> 'HeapObjectHeader':
        metadata, rc_bits = HEAP_OBJECT_HEADER_STRUCT.unpack_from(data, 0)
        return cls(metadata=metadata, ref_counts=InlineRefCounts(rc_bits))

    @classmethod
    def read_from(cls, machine, address: int) -> 'HeapObjectHeader':
        raw = bytes(machine.mem_read(address & ARM64_VA_MASK, HEAP_OBJECT_HEADER_SIZE))
        return cls.from_bytes(raw)

    def write_to(self, machine, address: int) -> None:
        machine.mem_write(address & ARM64_VA_MASK, self.to_bytes())


def resolve_relative_pointer(
    field_address: int,
    relative_offset: int,
    read_u64: Optional[Callable[[int], int]] = None,
) -> int:
    """Resolve a Swift signed 32-bit TargetRelativeDirectPointer / TargetRelativeIndirectablePointer."""
    if relative_offset == 0:
        return 0
    if relative_offset & 1 and read_u64 is not None:
        slot = (field_address + (relative_offset & ~1)) & UINT64_MASK
        return read_u64(slot) & ARM64_VA_MASK
    return (field_address + relative_offset) & UINT64_MASK


def normalize_metadata_kind(raw_kind: int) -> int:
    """Map the first pointer-sized word of a Swift Metadata record to its logical MetadataKind."""
    val = raw_kind & UINT64_MASK
    if val > METADATA_KIND_MAX_ENUMERATED:
        return METADATA_KIND_CLASS
    return val


# ---------------------------------------------------------------------------
# Swift ARM64 Calling Convention (`swiftcc` + runtime helpers)
# ---------------------------------------------------------------------------

class SwiftCallABI:
    """ARM64 `swiftcc` and Swift runtime register accessors over a Unicorn `Uc` instance.

    Key differences from C AAPCS64:
    - `X20` is `swiftself` (context / `self` parameter, e.g. `HeapMetadata::destroy`).
    - `X21` is `swifterror` (in/out error pointer, preserved when no error is thrown).
    - `X22` is `swiftasync` (async task context).
    - Direct return values may occupy up to 4 integer registers (`X0..X3`) and 4 SIMD/FP
      registers (`D0..D3` / `Q0..Q3`); larger aggregates use indirect result pointer `X8`.
    """

    def __init__(self, machine):
        from unicorn import arm64_const as regs
        self.machine = machine
        self.regs = regs
        self.ARG_REGS = (
            regs.UC_ARM64_REG_X0,
            regs.UC_ARM64_REG_X1,
            regs.UC_ARM64_REG_X2,
            regs.UC_ARM64_REG_X3,
            regs.UC_ARM64_REG_X4,
            regs.UC_ARM64_REG_X5,
            regs.UC_ARM64_REG_X6,
            regs.UC_ARM64_REG_X7,
        )
        self.RET_REGS = self.ARG_REGS[:4]
        self.REG_INDIRECT_RESULT = regs.UC_ARM64_REG_X8
        self.REG_SWIFT_SELF = regs.UC_ARM64_REG_X20
        self.REG_SWIFT_ERROR = regs.UC_ARM64_REG_X21
        self.REG_SWIFT_ASYNC = regs.UC_ARM64_REG_X22
        self.REG_FP = regs.UC_ARM64_REG_FP
        self.REG_LR = regs.UC_ARM64_REG_LR
        self.REG_SP = regs.UC_ARM64_REG_SP
        self.REG_PC = regs.UC_ARM64_REG_PC

    def read_args(self, count: int) -> Tuple[int, ...]:
        """Read `count` 64-bit integer/pointer arguments (X0..X7, then stack slots at SP)."""
        uc = self.machine
        reg_count = min(count, 8)
        values = [uc.reg_read(self.ARG_REGS[i]) & UINT64_MASK for i in range(reg_count)]
        if count > 8:
            extra = count - 8
            sp = uc.reg_read(self.REG_SP) & ARM64_VA_MASK
            stack_bytes = bytes(uc.mem_read(sp, extra * 8))
            values.extend(struct.unpack(f'<{extra}Q', stack_bytes))
        return tuple(values)

    def read_swiftself(self) -> int:
        return self.machine.reg_read(self.REG_SWIFT_SELF) & UINT64_MASK

    def write_swiftself(self, value: int) -> None:
        self.machine.reg_write(self.REG_SWIFT_SELF, value & UINT64_MASK)

    def read_swifterror(self) -> int:
        return self.machine.reg_read(self.REG_SWIFT_ERROR) & UINT64_MASK

    def write_swifterror(self, value: int) -> None:
        self.machine.reg_write(self.REG_SWIFT_ERROR, value & UINT64_MASK)

    def read_swiftasync(self) -> int:
        return self.machine.reg_read(self.REG_SWIFT_ASYNC) & UINT64_MASK

    def write_swiftasync(self, value: int) -> None:
        self.machine.reg_write(self.REG_SWIFT_ASYNC, value & UINT64_MASK)

    def read_indirect_result(self) -> int:
        return self.machine.reg_read(self.REG_INDIRECT_RESULT) & UINT64_MASK

    def write_indirect_result(self, ptr: int) -> None:
        self.machine.reg_write(self.REG_INDIRECT_RESULT, ptr & UINT64_MASK)

    def pack_call(
        self,
        args: Sequence[int],
        *,
        swiftself: Optional[int] = None,
        swifterror: Optional[int] = None,
        swiftasync: Optional[int] = None,
        indirect_result: Optional[int] = None,
    ) -> int:
        """Write `args` into X0..X7 + 8-byte stack slots at SP, returning updated SP."""
        uc = self.machine
        for idx, val in enumerate(args[:8]):
            uc.reg_write(self.ARG_REGS[idx], val & UINT64_MASK)
        sp = uc.reg_read(self.REG_SP) & ARM64_VA_MASK
        if len(args) > 8:
            extra = args[8:]
            alloc_bytes = ((len(extra) * 8 + 15) // 16) * 16
            sp = (sp - alloc_bytes) & UINT64_MASK
            uc.mem_write(sp, struct.pack(f'<{len(extra)}Q', *(v & UINT64_MASK for v in extra)))
            uc.reg_write(self.REG_SP, sp)
        if swiftself is not None:
            self.write_swiftself(swiftself)
        if swifterror is not None:
            self.write_swifterror(swifterror)
        if swiftasync is not None:
            self.write_swiftasync(swiftasync)
        if indirect_result is not None:
            self.write_indirect_result(indirect_result)
        return sp

    def read_return_words(self, count: int = 1) -> Tuple[int, ...]:
        if not (1 <= count <= 4):
            raise ValueError('swiftcc direct integer return supports 1..4 words (X0..X3)')
        return tuple(self.machine.reg_read(self.RET_REGS[i]) & UINT64_MASK for i in range(count))

    def write_return(self, value: int) -> None:
        self.machine.reg_write(self.ARG_REGS[0], value & UINT64_MASK)

    def write_return_words(self, words: Sequence[int]) -> None:
        if len(words) > 4:
            raise ValueError('swiftcc direct integer return supports at most 4 words (X0..X3)')
        for reg, word in zip(self.RET_REGS, words):
            self.machine.reg_write(reg, word & UINT64_MASK)

    def return_to_caller(self, result: Optional[int] = None) -> None:
        if result is not None:
            self.write_return(result)
        lr = self.machine.reg_read(self.REG_LR) & UINT64_MASK
        self.machine.reg_write(self.REG_PC, lr)
