"""ARM64 (AAPCS64 + Apple Darwin ARM64) calling-convention pack/unpack helpers.

Provides deterministic argument extraction, call-frame setup, return-value
marshaling, and Objective-C method type-encoding parsing over a Unicorn
ARM64 instance (`Uc`).

Key Apple Darwin ARM64 differences from generic AAPCS64 (controlled by `darwin=True`):
  - Fixed sub-8-byte scalar stack arguments pack at their natural alignment
    (1, 2, or 4 bytes) rather than occupying a full 8-byte stack slot each.
  - Homogeneous Floating-Point Aggregates (HFAs of 1..4 `float`s or `double`s,
    including nested structs such as `CGRect = {CGPoint, CGSize}`) pass and
    return in `S0..S3` / `D0..D3`.
  - Non-HFA composite arguments larger than 16 bytes are copied to caller-owned
    memory and passed as an 8-byte pointer in the next GPR/stack slot.
  - Non-HFA composite return values larger than 16 bytes are written to the
    caller-supplied buffer pointed to by `X8` (indirect result register).
"""
from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Any, Sequence

from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_Q0,
    UC_ARM64_REG_Q1,
    UC_ARM64_REG_Q2,
    UC_ARM64_REG_Q3,
    UC_ARM64_REG_Q4,
    UC_ARM64_REG_Q5,
    UC_ARM64_REG_Q6,
    UC_ARM64_REG_Q7,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
    UC_ARM64_REG_X3,
    UC_ARM64_REG_X4,
    UC_ARM64_REG_X5,
    UC_ARM64_REG_X6,
    UC_ARM64_REG_X7,
    UC_ARM64_REG_X8,
)

GPR_REGS = (
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
    UC_ARM64_REG_X3,
    UC_ARM64_REG_X4,
    UC_ARM64_REG_X5,
    UC_ARM64_REG_X6,
    UC_ARM64_REG_X7,
)

SIMD_REGS = (
    UC_ARM64_REG_Q0,
    UC_ARM64_REG_Q1,
    UC_ARM64_REG_Q2,
    UC_ARM64_REG_Q3,
    UC_ARM64_REG_Q4,
    UC_ARM64_REG_Q5,
    UC_ARM64_REG_Q6,
    UC_ARM64_REG_Q7,
)

UINT64_MASK = (1 << 64) - 1
_OBJC_QUALIFIERS = frozenset("rnNoORVAj")


def _align_up(value: int, align: int) -> int:
    return (value + align - 1) & ~(align - 1)


def _sign_extend(value: int, bits: int) -> int:
    mask = (1 << bits) - 1
    value &= mask
    sign_bit = 1 << (bits - 1)
    return (value ^ sign_bit) - sign_bit


@dataclass(frozen=True)
class AbiType:
    """Base ABI type descriptor."""
    kind: str
    size: int
    align: int


@dataclass(frozen=True)
class ScalarType(AbiType):
    signed: bool = False
    is_float: bool = False


@dataclass(frozen=True)
class HFAType(AbiType):
    elem: ScalarType = None  # type: ignore[assignment]
    count: int = 0

    def __init__(self, elem: ScalarType, count: int):
        if not elem.is_float or elem.size not in (4, 8):
            raise ValueError(f"HFA element must be float32 or float64, got {elem}")
        if not 1 <= count <= 4:
            raise ValueError(f"HFA count must be 1..4, got {count}")
        object.__setattr__(self, "kind", "hfa")
        object.__setattr__(self, "size", elem.size * count)
        object.__setattr__(self, "align", elem.align)
        object.__setattr__(self, "elem", elem)
        object.__setattr__(self, "count", count)


@dataclass(frozen=True)
class CompositeType(AbiType):
    fields: tuple[AbiType, ...] = ()

    def __init__(self, size: int, align: int = 8, fields: Sequence[AbiType] = ()):
        if size < 0:
            raise ValueError("Composite size cannot be negative")
        align = max(1, align)
        object.__setattr__(self, "kind", "composite")
        object.__setattr__(self, "size", size)
        object.__setattr__(self, "align", align)
        object.__setattr__(self, "fields", tuple(fields))


@dataclass(frozen=True)
class Signature:
    return_type: AbiType
    arg_types: tuple[AbiType, ...]
    darwin: bool = True


@dataclass(frozen=True)
class ObjCCallFrame:
    receiver: int
    selector: int
    args: tuple[Any, ...]
    sret_addr: int
    super_struct_addr: int
    lookup_class: int
    lr: int
    sp: int


VOID = AbiType("void", 0, 1)
BOOL = ScalarType("bool", 1, 1, signed=False, is_float=False)
INT8 = ScalarType("i8", 1, 1, signed=True, is_float=False)
UINT8 = ScalarType("u8", 1, 1, signed=False, is_float=False)
INT16 = ScalarType("i16", 2, 2, signed=True, is_float=False)
UINT16 = ScalarType("u16", 2, 2, signed=False, is_float=False)
INT32 = ScalarType("i32", 4, 4, signed=True, is_float=False)
UINT32 = ScalarType("u32", 4, 4, signed=False, is_float=False)
INT64 = ScalarType("i64", 8, 8, signed=True, is_float=False)
UINT64 = ScalarType("u64", 8, 8, signed=False, is_float=False)
PTR = ScalarType("ptr", 8, 8, signed=False, is_float=False)
ID = PTR
CLASS = PTR
SEL = PTR
FLOAT32 = ScalarType("f32", 4, 4, signed=True, is_float=True)
FLOAT64 = ScalarType("f64", 8, 8, signed=True, is_float=True)
HFA = HFAType
Composite = CompositeType

_NAMED_TYPES: dict[str, AbiType] = {
    "v": VOID,
    "void": VOID,
    "B": BOOL,
    "bool": BOOL,
    "c": INT8,
    "i8": INT8,
    "C": UINT8,
    "u8": UINT8,
    "s": INT16,
    "i16": INT16,
    "S": UINT16,
    "u16": UINT16,
    "i": INT32,
    "i32": INT32,
    "I": UINT32,
    "u32": UINT32,
    "l": INT64,
    "q": INT64,
    "i64": INT64,
    "L": UINT64,
    "Q": UINT64,
    "u64": UINT64,
    "f": FLOAT32,
    "f32": FLOAT32,
    "float": FLOAT32,
    "d": FLOAT64,
    "f64": FLOAT64,
    "double": FLOAT64,
    "@": ID,
    "#": CLASS,
    ":": SEL,
    "*": PTR,
    "^": PTR,
    "ptr": PTR,
}


def coerce_type(spec: AbiType | str) -> AbiType:
    """Convert an AbiType or shorthand/ObjC type string into an AbiType."""
    if isinstance(spec, AbiType):
        return spec
    if spec in _NAMED_TYPES:
        return _NAMED_TYPES[spec]
    parsed, end = parse_objc_type(spec, 0)
    while end < len(spec) and spec[end].isdigit():
        end += 1
    if end != len(spec):
        raise ValueError(f"Unconsumed trailing characters in type spec {spec!r}")
    return parsed


def _flatten_float_leaves(abi_type: AbiType) -> list[ScalarType] | None:
    if isinstance(abi_type, ScalarType):
        return [abi_type] if abi_type.is_float else None
    if isinstance(abi_type, HFAType):
        return [abi_type.elem] * abi_type.count
    if isinstance(abi_type, CompositeType) and abi_type.fields:
        leaves: list[ScalarType] = []
        for field in abi_type.fields:
            sub = _flatten_float_leaves(field)
            if sub is None:
                return None
            leaves.extend(sub)
        return leaves
    return None


def make_struct_type(fields: Sequence[AbiType | str]) -> AbiType:
    """Build a struct ABI descriptor, automatically classifying 1..4 float/double structs as HFAType."""
    coerced = tuple(coerce_type(f) for f in fields)
    if not coerced:
        return CompositeType(0, 1, ())
    offset = 0
    max_align = 1
    for field in coerced:
        if field.size == 0:
            continue
        max_align = max(max_align, field.align)
        offset = _align_up(offset, field.align) + field.size
    total_size = _align_up(offset, max_align)
    leaves = _flatten_float_leaves(CompositeType(total_size, max_align, coerced))
    if leaves and 1 <= len(leaves) <= 4:
        first = leaves[0]
        if all(leaf.kind == first.kind for leaf in leaves) and total_size == first.size * len(leaves):
            return HFAType(first, len(leaves))
    return CompositeType(total_size, max_align, coerced)


def _skip_digits_and_sign(text: str, pos: int) -> int:
    if pos < len(text) and text[pos] in "+-":
        pos += 1
    while pos < len(text) and text[pos].isdigit():
        pos += 1
    return pos


def parse_objc_type(encoding: str, pos: int = 0) -> tuple[AbiType, int]:
    """Parse one Objective-C `@encode(...)` type starting at `pos`."""
    n = len(encoding)
    while pos < n and encoding[pos] in _OBJC_QUALIFIERS:
        pos += 1
    if pos >= n:
        raise ValueError(f"Unexpected end of Objective-C type encoding: {encoding!r}")
    ch = encoding[pos]
    if ch in "vBcCsSiIlLqQfd*#:":
        return _NAMED_TYPES[ch], pos + 1
    if ch == "D":  # long double: 8 bytes on Darwin ARM64
        return FLOAT64, pos + 1
    if ch == "@":
        pos += 1
        if pos < n and encoding[pos] == "?":
            pos += 1
        elif pos < n and encoding[pos] == '"':
            end = encoding.find('"', pos + 1)
            if end < 0:
                raise ValueError(f"Unterminated class name in Objective-C encoding: {encoding!r}")
            pos = end + 1
        return ID, pos
    if ch == "^":
        pos += 1
        if pos < n and encoding[pos] == "?":
            return PTR, pos + 1
        if pos < n and encoding[pos] not in ")}]=0123456789+-":
            _, pos = parse_objc_type(encoding, pos)
        return PTR, pos
    if ch == "b":  # bitfield bN
        pos += 1
        end = _skip_digits_and_sign(encoding, pos)
        bits = int(encoding[pos:end] or "1")
        size = 1 if bits <= 8 else 2 if bits <= 16 else 4 if bits <= 32 else 8
        return ScalarType("u64" if size == 8 else f"u{size * 8}", size, size), end
    if ch == "[":  # [count type]
        pos += 1
        num_end = pos
        while num_end < n and encoding[num_end].isdigit():
            num_end += 1
        if num_end == pos:
            raise ValueError(f"Missing array count in Objective-C encoding: {encoding!r}")
        count = int(encoding[pos:num_end])
        elem_type, pos = parse_objc_type(encoding, num_end)
        if pos >= n or encoding[pos] != "]":
            raise ValueError(f"Unterminated array in Objective-C encoding: {encoding!r}")
        return make_struct_type([elem_type] * count), pos + 1
    if ch == "{":  # {Name=field1field2...}
        pos += 1
        depth = 1
        eq_pos = None
        scan = pos
        while scan < n and depth > 0:
            c = encoding[scan]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            elif c == "=" and depth == 1 and eq_pos is None:
                eq_pos = scan
            scan += 1
        if depth != 0:
            raise ValueError(f"Unterminated struct in Objective-C encoding: {encoding!r}")
        if eq_pos is None:
            return CompositeType(0, 1), scan + 1
        cur = eq_pos + 1
        fields: list[AbiType] = []
        while cur < scan:
            if encoding[cur] == '"':
                qend = encoding.find('"', cur + 1)
                if qend < 0 or qend >= scan:
                    raise ValueError(f"Unterminated struct field name in {encoding!r}")
                cur = qend + 1
            field_type, cur = parse_objc_type(encoding, cur)
            fields.append(field_type)
        return make_struct_type(fields), scan + 1
    if ch == "(":  # (Union=a|b...)
        pos += 1
        depth = 1
        eq_pos = None
        scan = pos
        while scan < n and depth > 0:
            c = encoding[scan]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            elif c == "=" and depth == 1 and eq_pos is None:
                eq_pos = scan
            scan += 1
        if depth != 0:
            raise ValueError(f"Unterminated union in Objective-C encoding: {encoding!r}")
        if eq_pos is None:
            return CompositeType(0, 1), scan + 1
        cur = eq_pos + 1
        max_size = 0
        max_align = 1
        while cur < scan:
            if encoding[cur] == '"':
                qend = encoding.find('"', cur + 1)
                cur = qend + 1
            member_type, cur = parse_objc_type(encoding, cur)
            max_size = max(max_size, member_type.size)
            max_align = max(max_align, member_type.align)
        return CompositeType(_align_up(max_size, max_align), max_align), scan + 1
    if ch == "?":
        return PTR, pos + 1
    raise ValueError(f"Unsupported Objective-C type code {ch!r} at offset {pos} in {encoding!r}")


def parse_objc_signature(type_encoding: str | bytes, *, darwin: bool = True) -> Signature:
    """Parse a full Objective-C method type encoding (e.g. `'q32@0:8q16q24'`)."""
    if isinstance(type_encoding, bytes):
        type_encoding = type_encoding.decode("ascii")
    pos = 0
    n = len(type_encoding)
    ret_type, pos = parse_objc_type(type_encoding, pos)
    pos = _skip_digits_and_sign(type_encoding, pos)
    args: list[AbiType] = []
    while pos < n:
        arg_type, pos = parse_objc_type(type_encoding, pos)
        pos = _skip_digits_and_sign(type_encoding, pos)
        args.append(arg_type)
    return Signature(ret_type, tuple(args), darwin=darwin)


def _q_to_bytes(qval: int) -> bytes:
    return int(qval & ((1 << 128) - 1)).to_bytes(16, "little")


def _bytes_to_q(raw: bytes) -> int:
    return int.from_bytes(raw.ljust(16, b"\x00")[:16], "little")


def _decode_scalar(stype: ScalarType, raw_int: int) -> bool | int | float:
    if stype.is_float:
        if stype.size == 4:
            return struct.unpack("<f", struct.pack("<I", raw_int & 0xFFFFFFFF))[0]
        return struct.unpack("<d", struct.pack("<Q", raw_int & UINT64_MASK))[0]
    if stype.kind == "bool":
        return bool(raw_int & 0xFF)
    bits = stype.size * 8
    if stype.signed:
        return _sign_extend(raw_int, bits)
    return raw_int & ((1 << bits) - 1)


def _encode_scalar_bits(stype: ScalarType, value: Any) -> int:
    if stype.is_float:
        if stype.size == 4:
            return struct.unpack("<I", struct.pack("<f", float(value)))[0]
        return struct.unpack("<Q", struct.pack("<d", float(value)))[0]
    if stype.kind == "bool":
        return 1 if value else 0
    bits = stype.size * 8
    return int(value) & ((1 << bits) - 1)


def _encode_composite_bytes(ctype: CompositeType, value: bytes | bytearray | memoryview | Sequence[Any]) -> bytes:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) > ctype.size:
            raise ValueError(f"Composite byte length {len(raw)} exceeds {ctype.size}")
        return raw.ljust(ctype.size, b"\x00")
    if ctype.fields and isinstance(value, Sequence):
        if len(value) != len(ctype.fields):
            raise ValueError(f"Expected {len(ctype.fields)} struct fields, got {len(value)}")
        buf = bytearray(ctype.size)
        offset = 0
        for field, item in zip(ctype.fields, value):
            offset = _align_up(offset, field.align)
            chunk = _serialize_value(field, item)
            buf[offset : offset + field.size] = chunk
            offset += field.size
        return bytes(buf)
    raise TypeError(f"Unsupported composite value {value!r} for {ctype}")


def _serialize_value(abi_type: AbiType, value: Any) -> bytes:
    if isinstance(abi_type, ScalarType):
        bits = _encode_scalar_bits(abi_type, value)
        fmt = {1: "<B", 2: "<H", 4: "<I", 8: "<Q"}[abi_type.size]
        return struct.pack(fmt, bits)
    if isinstance(abi_type, HFAType):
        fmt = f"<{abi_type.count}{'f' if abi_type.elem.size == 4 else 'd'}"
        return struct.pack(fmt, *(float(v) for v in value))
    if isinstance(abi_type, CompositeType):
        return _encode_composite_bytes(abi_type, value)
    return b""


def unpack_args(uc, arg_types: Sequence[AbiType | str], *, darwin: bool = True) -> tuple[Any, ...]:
    """Extract AAPCS64 / Darwin ARM64 arguments from `uc` registers and stack."""
    types = [coerce_type(t) for t in arg_types]
    ngrn = 0
    nsrn = 0
    sp = uc.reg_read(UC_ARM64_REG_SP)
    nsaa = sp
    out: list[Any] = []

    for t in types:
        if t.kind == "void":
            out.append(None)
            continue
        if isinstance(t, ScalarType):
            if t.is_float:
                if nsrn < 8:
                    qraw = _q_to_bytes(uc.reg_read(SIMD_REGS[nsrn]))
                    nsrn += 1
                    val = struct.unpack_from("<f" if t.size == 4 else "<d", qraw, 0)[0]
                    out.append(val)
                else:
                    slot_align = t.align if darwin else max(8, t.align)
                    slot_size = t.size if darwin else max(8, t.size)
                    nsaa = _align_up(nsaa, slot_align)
                    raw = bytes(uc.mem_read(nsaa, t.size))
                    nsaa += slot_size
                    out.append(struct.unpack("<f" if t.size == 4 else "<d", raw)[0])
            else:
                if ngrn < 8:
                    reg_val = uc.reg_read(GPR_REGS[ngrn])
                    ngrn += 1
                    out.append(_decode_scalar(t, reg_val))
                else:
                    slot_align = t.align if darwin else max(8, t.align)
                    slot_size = t.size if darwin else max(8, t.size)
                    nsaa = _align_up(nsaa, slot_align)
                    raw = bytes(uc.mem_read(nsaa, t.size))
                    nsaa += slot_size
                    raw_int = int.from_bytes(raw, "little")
                    out.append(_decode_scalar(t, raw_int))
        elif isinstance(t, HFAType):
            fmt_ch = "f" if t.elem.size == 4 else "d"
            if nsrn + t.count <= 8:
                elems = []
                for _ in range(t.count):
                    qraw = _q_to_bytes(uc.reg_read(SIMD_REGS[nsrn]))
                    nsrn += 1
                    elems.append(struct.unpack_from("<" + fmt_ch, qraw, 0)[0])
                out.append(tuple(elems))
            else:
                nsrn = 8
                slot_align = t.align if darwin else max(8, t.align)
                nsaa = _align_up(nsaa, slot_align)
                raw = bytes(uc.mem_read(nsaa, t.size))
                nsaa += t.size if darwin else _align_up(t.size, 8)
                out.append(struct.unpack(f"<{t.count}{fmt_ch}", raw))
        elif isinstance(t, CompositeType):
            if t.size == 0:
                out.append(b"")
            elif t.size > 16:
                # AAPCS64 B.3: composite > 16B is passed by reference in a pointer slot.
                if ngrn < 8:
                    ptr = uc.reg_read(GPR_REGS[ngrn])
                    ngrn += 1
                else:
                    nsaa = _align_up(nsaa, 8)
                    ptr = struct.unpack("<Q", bytes(uc.mem_read(nsaa, 8)))[0]
                    nsaa += 8
                out.append(bytes(uc.mem_read(ptr, t.size)))
            else:
                words = (t.size + 7) // 8
                if t.align == 16 and (ngrn & 1):
                    ngrn += 1
                if ngrn + words <= 8:
                    buf = bytearray()
                    for _ in range(words):
                        buf.extend(struct.pack("<Q", uc.reg_read(GPR_REGS[ngrn])))
                        ngrn += 1
                    out.append(bytes(buf[: t.size]))
                else:
                    ngrn = 8
                    nsaa = _align_up(nsaa, max(8, t.align) if not darwin else max(t.align, 8))
                    raw = bytes(uc.mem_read(nsaa, t.size))
                    nsaa += _align_up(t.size, 8)
                    out.append(raw)
        else:
            raise TypeError(f"Unhandled ABI type {t!r}")
    return tuple(out)


def pack_args(
    uc,
    arg_types: Sequence[AbiType | str],
    values: Sequence[Any],
    *,
    sp: int | None = None,
    sret_addr: int | None = None,
    lr: int | None = None,
    darwin: bool = True,
) -> int:
    """Pack `values` into `uc` registers and stack per AAPCS64 / Darwin ARM64.

    Allocates any spilled stack slots and >16B composite argument copies below
    `sp` (or current `SP`), aligns `SP` to 16 bytes, and returns the new `SP`.
    """
    types = [coerce_type(t) for t in arg_types]
    if len(types) != len(values):
        raise ValueError(f"Expected {len(types)} argument values, got {len(values)}")

    base_sp = uc.reg_read(UC_ARM64_REG_SP) if sp is None else sp
    # First allocate caller-owned copies for any >16B non-HFA composite arguments.
    copy_cursor = base_sp
    indirect_ptrs: dict[int, int] = {}
    for idx, (t, val) in enumerate(zip(types, values)):
        if isinstance(t, CompositeType) and t.size > 16:
            raw = _encode_composite_bytes(t, val)
            copy_cursor = (copy_cursor - t.size) & ~max(15, t.align - 1)
            uc.mem_write(copy_cursor, raw)
            indirect_ptrs[idx] = copy_cursor

    ngrn = 0
    nsrn = 0
    stack_writes: list[tuple[int, bytes]] = []
    stack_off = 0

    for idx, (t, val) in enumerate(zip(types, values)):
        if t.kind == "void":
            continue
        if isinstance(t, ScalarType):
            if t.is_float:
                raw_bytes = _serialize_value(t, val)
                if nsrn < 8:
                    uc.reg_write(SIMD_REGS[nsrn], _bytes_to_q(raw_bytes))
                    nsrn += 1
                else:
                    slot_align = t.align if darwin else max(8, t.align)
                    slot_size = t.size if darwin else max(8, t.size)
                    stack_off = _align_up(stack_off, slot_align)
                    stack_writes.append((stack_off, raw_bytes.ljust(slot_size, b"\x00") if not darwin else raw_bytes))
                    stack_off += slot_size
            else:
                bits = _encode_scalar_bits(t, val)
                if ngrn < 8:
                    uc.reg_write(GPR_REGS[ngrn], bits)
                    ngrn += 1
                else:
                    slot_align = t.align if darwin else max(8, t.align)
                    slot_size = t.size if darwin else max(8, t.size)
                    stack_off = _align_up(stack_off, slot_align)
                    raw_bytes = bits.to_bytes(slot_size, "little")
                    stack_writes.append((stack_off, raw_bytes))
                    stack_off += slot_size
        elif isinstance(t, HFAType):
            fmt_ch = "f" if t.elem.size == 4 else "d"
            if len(val) != t.count:
                raise ValueError(f"Expected {t.count} HFA elements, got {len(val)}")
            if nsrn + t.count <= 8:
                for item in val:
                    elem_bytes = struct.pack("<" + fmt_ch, float(item))
                    uc.reg_write(SIMD_REGS[nsrn], _bytes_to_q(elem_bytes))
                    nsrn += 1
            else:
                nsrn = 8
                slot_align = t.align if darwin else max(8, t.align)
                stack_off = _align_up(stack_off, slot_align)
                raw_bytes = struct.pack(f"<{t.count}{fmt_ch}", *(float(item) for item in val))
                stack_writes.append((stack_off, raw_bytes))
                stack_off += t.size if darwin else _align_up(t.size, 8)
        elif isinstance(t, CompositeType):
            if t.size == 0:
                continue
            if t.size > 16:
                ptr = indirect_ptrs[idx]
                if ngrn < 8:
                    uc.reg_write(GPR_REGS[ngrn], ptr)
                    ngrn += 1
                else:
                    stack_off = _align_up(stack_off, 8)
                    stack_writes.append((stack_off, struct.pack("<Q", ptr)))
                    stack_off += 8
            else:
                raw = _encode_composite_bytes(t, val)
                words = (t.size + 7) // 8
                padded = raw.ljust(words * 8, b"\x00")
                if t.align == 16 and (ngrn & 1):
                    ngrn += 1
                if ngrn + words <= 8:
                    for w in range(words):
                        word = struct.unpack_from("<Q", padded, w * 8)[0]
                        uc.reg_write(GPR_REGS[ngrn], word)
                        ngrn += 1
                else:
                    ngrn = 8
                    stack_off = _align_up(stack_off, max(8, t.align))
                    stack_writes.append((stack_off, raw))
                    stack_off += _align_up(t.size, 8)
        else:
            raise TypeError(f"Unhandled ABI type {t!r}")

    frame_size = _align_up(stack_off, 16)
    final_sp = (copy_cursor - frame_size) & ~0xF
    if frame_size:
        uc.mem_write(final_sp, b"\x00" * frame_size)
        for off, data in stack_writes:
            uc.mem_write(final_sp + off, data)
    uc.reg_write(UC_ARM64_REG_SP, final_sp)
    if sret_addr is not None:
        uc.reg_write(UC_ARM64_REG_X8, sret_addr & UINT64_MASK)
    if lr is not None:
        uc.reg_write(UC_ARM64_REG_LR, lr & UINT64_MASK)
    return final_sp


def write_return(uc, ret_type: AbiType | str, value: Any, *, sret_addr: int | None = None) -> None:
    """Write a function's return value back into Unicorn guest registers / `[X8]`."""
    t = coerce_type(ret_type)
    if t.kind == "void":
        return
    if isinstance(t, ScalarType):
        bits = _encode_scalar_bits(t, value)
        if t.is_float:
            raw = struct.pack("<I" if t.size == 4 else "<Q", bits)
            uc.reg_write(UC_ARM64_REG_Q0, _bytes_to_q(raw))
        else:
            if t.signed and t.size < 8 and int(value) < 0:
                bits = int(value) & UINT64_MASK
            uc.reg_write(UC_ARM64_REG_X0, bits & UINT64_MASK)
        return
    if isinstance(t, HFAType):
        fmt_ch = "f" if t.elem.size == 4 else "d"
        if len(value) != t.count:
            raise ValueError(f"Expected {t.count} HFA elements for return, got {len(value)}")
        for i, item in enumerate(value):
            raw = struct.pack("<" + fmt_ch, float(item))
            uc.reg_write(SIMD_REGS[i], _bytes_to_q(raw))
        return
    if isinstance(t, CompositeType):
        raw = _encode_composite_bytes(t, value)
        if t.size == 0:
            return
        if t.size > 16:
            dest = uc.reg_read(UC_ARM64_REG_X8) if sret_addr is None else sret_addr
            if not dest:
                raise ValueError("Large composite return requires a non-NULL X8 indirect result buffer")
            uc.mem_write(dest, raw)
            return
        padded = raw.ljust(16, b"\x00")
        w0, w1 = struct.unpack("<QQ", padded)
        uc.reg_write(UC_ARM64_REG_X0, w0)
        if t.size > 8:
            uc.reg_write(UC_ARM64_REG_X1, w1)
        return
    raise TypeError(f"Unhandled return type {t!r}")


def read_return(uc, ret_type: AbiType | str, *, sret_addr: int | None = None) -> Any:
    """Read a function's return value from Unicorn guest registers / `[X8]`."""
    t = coerce_type(ret_type)
    if t.kind == "void":
        return None
    if isinstance(t, ScalarType):
        if t.is_float:
            qraw = _q_to_bytes(uc.reg_read(UC_ARM64_REG_Q0))
            return struct.unpack_from("<f" if t.size == 4 else "<d", qraw, 0)[0]
        return _decode_scalar(t, uc.reg_read(UC_ARM64_REG_X0))
    if isinstance(t, HFAType):
        fmt_ch = "f" if t.elem.size == 4 else "d"
        elems = []
        for i in range(t.count):
            qraw = _q_to_bytes(uc.reg_read(SIMD_REGS[i]))
            elems.append(struct.unpack_from("<" + fmt_ch, qraw, 0)[0])
        return tuple(elems)
    if isinstance(t, CompositeType):
        if t.size == 0:
            return b""
        if t.size > 16:
            src = uc.reg_read(UC_ARM64_REG_X8) if sret_addr is None else sret_addr
            if not src:
                raise ValueError("Large composite return requires a non-NULL sret_addr / X8")
            return bytes(uc.mem_read(src, t.size))
        w0 = uc.reg_read(UC_ARM64_REG_X0)
        w1 = uc.reg_read(UC_ARM64_REG_X1) if t.size > 8 else 0
        return struct.pack("<QQ", w0, w1)[: t.size]
    raise TypeError(f"Unhandled return type {t!r}")


def clear_nil_return(uc) -> None:
    """Match Apple ARM64 `objc_msgSend` nil-receiver ABI: zero X0, X1, and D0..D3 (Q0..Q3)."""
    uc.reg_write(UC_ARM64_REG_X0, 0)
    uc.reg_write(UC_ARM64_REG_X1, 0)
    for reg in SIMD_REGS[:4]:
        uc.reg_write(reg, 0)


def unpack_objc_call(
    uc,
    signature: Signature | str | bytes | None = None,
    *,
    extra_args: Sequence[AbiType | str] = (),
    super_call: bool = False,
    super2: bool = False,
    stret: bool = False,
    stret_in_x0: bool = False,
    darwin: bool = True,
) -> ObjCCallFrame:
    """Extract `(self, SEL, args)` and ABI metadata for an `objc_msgSend*` guest call."""
    if isinstance(signature, (str, bytes)):
        sig = parse_objc_signature(signature, darwin=darwin)
        param_types = list(sig.arg_types)
    elif isinstance(signature, Signature):
        sig = signature
        param_types = list(sig.arg_types)
        darwin = sig.darwin
    else:
        sig = None
        param_types = [ID, SEL, *(coerce_type(a) for a in extra_args)]

    if len(param_types) < 2:
        param_types = [ID, SEL, *param_types]

    if stret and stret_in_x0:
        full_types = [PTR, *param_types]
        unpacked = unpack_args(uc, full_types, darwin=darwin)
        sret_addr = unpacked[0]
        first_arg = unpacked[1]
        selector = unpacked[2]
        explicit_args = unpacked[3:]
    else:
        unpacked = unpack_args(uc, param_types, darwin=darwin)
        sret_addr = uc.reg_read(UC_ARM64_REG_X8) if (stret or (sig and isinstance(sig.return_type, CompositeType) and sig.return_type.size > 16)) else 0
        first_arg = unpacked[0]
        selector = unpacked[1]
        explicit_args = unpacked[2:]

    super_struct_addr = 0
    lookup_class = 0
    if super_call or super2:
        super_struct_addr = first_arg
        receiver, cls_field = struct.unpack("<QQ", bytes(uc.mem_read(super_struct_addr, 16)))
        if super2 and cls_field:
            # struct objc_class has superclass at +8 on LP64.
            lookup_class = struct.unpack("<Q", bytes(uc.mem_read(cls_field + 8, 8)))[0]
        else:
            lookup_class = cls_field
    else:
        receiver = first_arg

    return ObjCCallFrame(
        receiver=receiver,
        selector=selector,
        args=tuple(explicit_args),
        sret_addr=sret_addr,
        super_struct_addr=super_struct_addr,
        lookup_class=lookup_class,
        lr=uc.reg_read(UC_ARM64_REG_LR),
        sp=uc.reg_read(UC_ARM64_REG_SP),
    )
