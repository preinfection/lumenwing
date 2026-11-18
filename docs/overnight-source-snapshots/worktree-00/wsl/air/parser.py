#!/usr/bin/env python3
"""AIR (`.metallib` container + Apple LLVM bitcode / IR) parser for Phase 2.B.

Supports:
1. Binary `.metallib` (`MTLB`) container parsing (`parse_metallib`) and building
   (`build_metallib` + `assemble_air_bitcode`), verified against real Xcode 27.2
   `.metallib` files (`MTLB` header, `NAME`/`TYPE`/`HASH`/`OFFT`/`VERS`/`MDSZ`
   function directory tags, and `0x0B17C0DE` Darwin bitcode wrappers).
2. Disassembling LLVM bitcode (`BC\\xc0\\xde` or Darwin bitcode wrapper) via
   `llvm-dis-18` / `llvm-dis-15` / `llvm-dis` (or `llvmlite` fallback), plus
   direct textual AIR LLVM-IR parsing.
3. Extracting AIR module headers (`air.version`, `air.language_version`, target
   triple), entry points (`!air.vertex`, `!air.fragment`, `!air.kernel`),
   function signatures, stage inputs/outputs, bound buffers/textures/samplers,
   named struct layouts, and SSA basic-block instructions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
from typing import Any, Sequence

MTLB_MAGIC = b'MTLB'
DARWIN_BITCODE_WRAPPER_MAGIC = b'\xde\xc0\x17\x0b'
LLVM_BITCODE_MAGIC = b'BC\xc0\xde'

MTLB_FUNC_TYPE_VERTEX = 0
MTLB_FUNC_TYPE_FRAGMENT = 1
MTLB_FUNC_TYPE_KERNEL = 2
MTLB_FUNC_TYPE_OTHER = 4

STAGE_BY_MTLB_TYPE: dict[int, str] = {
    MTLB_FUNC_TYPE_VERTEX: 'vertex',
    MTLB_FUNC_TYPE_FRAGMENT: 'fragment',
    MTLB_FUNC_TYPE_KERNEL: 'compute',
    MTLB_FUNC_TYPE_OTHER: 'compute',
}
MTLB_TYPE_BY_STAGE: dict[str, int] = {
    'vertex': MTLB_FUNC_TYPE_VERTEX,
    'fragment': MTLB_FUNC_TYPE_FRAGMENT,
    'compute': MTLB_FUNC_TYPE_KERNEL,
    'kernel': MTLB_FUNC_TYPE_KERNEL,
}


# ---------------------------------------------------------------------------
# Data Model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MetallibEntry:
    name: str
    func_type: int
    bitcode_offset: int
    bitcode_size: int
    bitcode: bytes
    air_version: tuple[int, int] = (2, 6)
    language_version: tuple[int, int] = (3, 1)
    sha256: bytes = b''

    @property
    def stage(self) -> str:
        return STAGE_BY_MTLB_TYPE.get(self.func_type, 'unknown')


@dataclass(frozen=True)
class MetallibArchive:
    version_flags: bytes
    file_size: int
    entries: tuple[MetallibEntry, ...]

    def get_entry(self, *, name: str | None = None, stage: str | None = None) -> MetallibEntry:
        norm_stage = 'compute' if stage == 'kernel' else stage
        
        # Try exact match first
        for entry in self.entries:
            if name is not None and entry.name != name:
                continue
            if norm_stage is not None and entry.stage != norm_stage:
                continue
            return entry
            
        # Fallback: if stage was requested but not found, try any entry if they are 'unknown'
        if norm_stage is not None:
            for entry in self.entries:
                if name is not None and entry.name != name:
                    continue
                if entry.stage == 'unknown':
                    return entry
                    
        raise KeyError(
            f'No .metallib entry matching name={name!r} stage={stage!r} '
            f'(available={[(e.name, e.stage) for e in self.entries]})'
        )


@dataclass(frozen=True)
class AIRStructField:
    offset: int
    size: int
    type_name: str
    name: str


@dataclass(frozen=True)
class AIROutputBinding:
    kind: str               # 'position' | 'vertex_output' | 'render_target' | 'depth'
    type_name: str
    name: str
    index: int = 0          # Location or render_target index


@dataclass(frozen=True)
class AIRInputBinding:
    param_index: int
    kind: str               # 'buffer' | 'texture' | 'sampler' | 'vertex_id' | 'instance_id' | 'position' | 'vertex_input' | 'fragment_input' | 'thread_position_in_grid' | 'thread_position_in_threadgroup' | 'threadgroup_position_in_grid'
    location_index: int = 0
    address_space: int = 0
    access: str = 'read'    # 'read' | 'write' | 'read_write' | 'sample'
    arg_type_name: str = ''
    arg_name: str = ''
    user_tag: str = ''
    buffer_size: int = 0
    struct_fields: tuple[AIRStructField, ...] = ()
    is_unused: bool = False
    interpolation: str = 'perspective'  # 'perspective' | 'no_perspective' | 'flat'


@dataclass(frozen=True)
class AIRParam:
    index: int
    type_str: str
    name: str
    attrs: str = ''


@dataclass(frozen=True)
class AIRInstruction:
    opcode: str
    result: str | None
    raw: str
    text: str


@dataclass
class AIRBasicBlock:
    label: str
    instructions: list[AIRInstruction] = field(default_factory=list)


@dataclass
class AIRFunction:
    name: str
    return_type: str
    params: list[AIRParam]
    blocks: list[AIRBasicBlock]
    is_declaration: bool = False


@dataclass
class AIREntryPoint:
    name: str
    stage: str              # 'vertex' | 'fragment' | 'compute'
    outputs: list[AIROutputBinding]
    inputs: list[AIRInputBinding]
    workgroup_size: tuple[int, int, int] = (64, 1, 1)

    @property
    def bound_buffers(self) -> list[AIRInputBinding]:
        return [b for b in self.inputs if b.kind == 'buffer']

    @property
    def bound_textures(self) -> list[AIRInputBinding]:
        return [b for b in self.inputs if b.kind == 'texture']

    @property
    def bound_samplers(self) -> list[AIRInputBinding]:
        return [b for b in self.inputs if b.kind == 'sampler']


@dataclass
class AIRModule:
    source_filename: str
    target_datalayout: str
    target_triple: str
    air_version: tuple[int, int, int]
    language_version: tuple[str, int, int, int]
    compile_options: tuple[str, ...]
    structs: dict[str, tuple[list[str], bool]]  # '%struct.X' -> (member_llvm_types, is_packed)
    functions: dict[str, AIRFunction]
    entry_points: list[AIREntryPoint]
    sampler_globals: list[str]
    raw_ir: str

    def find_entry_point(self, *, stage: str | None = None, name: str | None = None) -> AIREntryPoint:
        norm_stage = 'compute' if stage == 'kernel' else stage
        for ep in self.entry_points:
            if name is not None and ep.name != name:
                continue
            if norm_stage is not None and ep.stage != norm_stage:
                continue
            return ep
        raise KeyError(
            f'No AIR entry point matching stage={stage!r} name={name!r} '
            f'(available={[(e.name, e.stage) for e in self.entry_points]})'
        )


# ---------------------------------------------------------------------------
# `.metallib` (`MTLB`) Container Parser & Builder + LLVM Bitcode Helpers
# ---------------------------------------------------------------------------

def _find_llvm_tool(prefix: str) -> str:
    for candidate in (f'{prefix}-20', f'{prefix}-19', f'{prefix}-18', f'{prefix}-16', f'{prefix}-15', prefix):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError(f'Required LLVM tool {prefix!r} (e.g. {prefix}-20 or {prefix}-19) not found in PATH')


def unwrap_bitcode(data: bytes) -> bytes:
    """Extract raw `BC\\xc0\\xde` stream from a Darwin bitcode wrapper if present."""
    if data[:4] == DARWIN_BITCODE_WRAPPER_MAGIC and len(data) >= 20:
        _magic, _ver, bc_off, bc_size, _cpu = struct.unpack_from('<5I', data, 0)
        if 20 <= bc_off <= len(data) and bc_off + bc_size <= len(data):
            return data[bc_off:bc_off + bc_size]
    if data[:4] == LLVM_BITCODE_MAGIC:
        return data
    idx = data.find(LLVM_BITCODE_MAGIC)
    if idx >= 0:
        return data[idx:]
    raise ValueError('Data is neither a Darwin bitcode wrapper nor raw LLVM bitcode')


def wrap_darwin_bitcode(raw_bc: bytes, cputype: int = 0x0100000C) -> bytes:
    """Wrap raw `BC\\xc0\\xde` bytes in Apple's 20-byte Darwin bitcode wrapper."""
    if raw_bc[:4] == DARWIN_BITCODE_WRAPPER_MAGIC:
        return raw_bc
    header = struct.pack('<5I', 0x0B17C0DE, 0, 20, len(raw_bc), cputype)
    return header + raw_bc


def assemble_air_bitcode(llvm_ir_text: str, *, wrap_darwin: bool = True) -> bytes:
    """Assemble textual AIR LLVM-IR into binary LLVM bitcode via `llvm-as`."""
    llvm_as = _find_llvm_tool('llvm-as')
    proc = subprocess.run(
        [llvm_as, '-o', '-'],
        input=llvm_ir_text.encode('utf-8'),
        capture_output=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode('utf-8', 'replace').strip()
        raise ValueError(f'llvm-as failed to assemble AIR IR: {err}')
    bc = proc.stdout
    return wrap_darwin_bitcode(bc) if wrap_darwin else bc


def disassemble_air_bitcode(bitcode_bytes: bytes) -> str:
    """Disassemble AIR bitcode (`.air` / `.bc` / Darwin-wrapped) into LLVM-IR text."""
    try:
        llvm_dis = _find_llvm_tool('llvm-dis')
    except RuntimeError:
        llvm_dis = ''

    if llvm_dis:
        for payload in (bitcode_bytes, unwrap_bitcode(bitcode_bytes)):
            proc = subprocess.run([llvm_dis, '-o', '-'], input=payload, capture_output=True)
            if proc.returncode == 0:
                return proc.stdout.decode('utf-8', 'replace')
        err = proc.stderr.decode('utf-8', 'replace').strip()
        raise ValueError(f'llvm-dis failed on AIR bitcode: {err}')

    # Optional llvmlite fallback if llvm-dis binary is absent
    try:
        from llvmlite import binding as llvm  # type: ignore[import-not-found]
        mod = llvm.parse_bitcode(unwrap_bitcode(bitcode_bytes))
        return str(mod)
    except Exception as exc:  # pragma: no cover
        raise RuntimeError('Neither llvm-dis nor llvmlite could disassemble AIR bitcode') from exc


def parse_metallib(source: bytes | str | Path) -> MetallibArchive:
    """Parse an Apple `.metallib` (`MTLB`) binary container."""
    data = Path(source).read_bytes() if isinstance(source, (str, Path)) else bytes(source)
    if len(data) < 88 or data[:4] != MTLB_MAGIC:
        raise ValueError('Input is not a valid MTLB (.metallib) container')

    version_flags = data[4:16]
    (
        file_size,
        func_list_off,
        func_list_sz,
        _pub_meta_off,
        _pub_meta_sz,
        _priv_meta_off,
        _priv_meta_sz,
        bc_sec_off,
        bc_sec_sz,
    ) = struct.unpack_from('<9Q', data, 16)

    if func_list_off + 4 > len(data) or bc_sec_off > len(data):
        raise ValueError('Truncated MTLB section offsets')

    entry_count = struct.unpack_from('<I', data, func_list_off)[0]
    cursor = func_list_off + 4
    func_end_limit = min(len(data), func_list_off + func_list_sz + 8)

    raw_entries: list[dict[str, Any]] = []
    for _ in range(entry_count):
        if cursor + 4 > func_end_limit:
            raise ValueError('Truncated MTLB function directory entry')
        entry_size = struct.unpack_from('<I', data, cursor)[0]
        if entry_size < 8 or cursor + entry_size > len(data):
            raise ValueError(f'Invalid MTLB entry size {entry_size} at {cursor}')
        entry_end = cursor + entry_size
        pos = cursor + 4
        info: dict[str, Any] = {
            'name': '',
            'type': MTLB_FUNC_TYPE_VERTEX,
            'bc_rel': 0,
            'bc_size': 0,
            'air_ver': (2, 6),
            'lang_ver': (3, 1),
            'hash': b'',
        }
        while pos + 4 <= entry_end:
            tag = data[pos:pos + 4].decode('ascii', 'replace')
            pos += 4
            if tag == 'ENDT':
                break
            if pos + 2 > entry_end:
                raise ValueError(f'Truncated MTLB tag {tag!r}')
            tlen = struct.unpack_from('<H', data, pos)[0]
            pos += 2
            val = data[pos:pos + tlen]
            pos += tlen
            if tag == 'NAME':
                info['name'] = val.split(b'\x00', 1)[0].decode('utf-8', 'replace')
            elif tag == 'TYPE' and tlen >= 1:
                info['type'] = val[0]
            elif tag == 'HASH':
                info['hash'] = bytes(val)
            elif tag == 'OFFT' and tlen >= 24:
                info['bc_rel'] = struct.unpack_from('<3Q', val, 0)[2]
            elif tag == 'MDSZ' and tlen >= 8:
                info['bc_size'] = struct.unpack_from('<Q', val, 0)[0]
            elif tag == 'VERS' and tlen >= 8:
                a_maj, a_min, l_maj, l_min = struct.unpack_from('<4H', val, 0)
                info['air_ver'] = (a_maj, a_min)
                info['lang_ver'] = (l_maj, l_min)
        raw_entries.append(info)
        cursor = entry_end

    entries: list[MetallibEntry] = []
    for idx, info in enumerate(raw_entries):
        abs_off = bc_sec_off + int(info['bc_rel'])
        sz = int(info['bc_size'])
        if sz == 0:
            if idx + 1 < len(raw_entries):
                sz = int(raw_entries[idx + 1]['bc_rel']) - int(info['bc_rel'])
            else:
                sz = max(0, min(len(data), bc_sec_off + bc_sec_sz) - abs_off)
        bc_slice = data[abs_off:abs_off + sz]
        entries.append(
            MetallibEntry(
                name=info['name'],
                func_type=info['type'],
                bitcode_offset=abs_off,
                bitcode_size=sz,
                bitcode=bc_slice,
                air_version=info['air_ver'],
                language_version=info['lang_ver'],
                sha256=info['hash'],
            )
        )

    return MetallibArchive(version_flags=version_flags, file_size=file_size, entries=tuple(entries))


def build_metallib(functions: Sequence[tuple[str, str, bytes | str]]) -> bytes:
    """Build a binary Apple `.metallib` (`MTLB`) container from `(name, stage, ir_or_bc)` tuples."""
    compiled: list[tuple[str, int, bytes]] = []
    for name, stage, payload in functions:
        ftype = MTLB_TYPE_BY_STAGE[stage]
        if isinstance(payload, str):
            bc = assemble_air_bitcode(payload, wrap_darwin=True)
        elif payload[:4] in (DARWIN_BITCODE_WRAPPER_MAGIC, LLVM_BITCODE_MAGIC):
            bc = wrap_darwin_bitcode(payload)
        else:
            bc = assemble_air_bitcode(payload.decode('utf-8'), wrap_darwin=True)
        # Pad bitcode slice to 16-byte boundary as Apple's metallib linker does
        pad = (16 - (len(bc) % 16)) % 16
        bc_padded = bc + (b'\x00' * pad)
        compiled.append((name, ftype, bc_padded))

    def _tlv(tag: bytes, val: bytes) -> bytes:
        return tag + struct.pack('<H', len(val)) + val

    dir_blobs: list[bytes] = [struct.pack('<I', len(compiled))]
    bc_chunks: list[bytes] = []
    bc_cursor = 0
    for name, ftype, bc in compiled:
        name_bytes = name.encode('utf-8') + b'\x00'
        digest = hashlib.sha256(bc).digest()
        body = b''.join([
            _tlv(b'NAME', name_bytes),
            _tlv(b'TYPE', bytes([ftype])),
            _tlv(b'HASH', digest),
            _tlv(b'OFFT', struct.pack('<3Q', 0, 0, bc_cursor)),
            _tlv(b'VERS', struct.pack('<4H', 2, 6, 3, 1)),
            _tlv(b'MDSZ', struct.pack('<Q', len(bc))),
            b'ENDT',
        ])
        entry_total = 4 + len(body)
        dir_blobs.append(struct.pack('<I', entry_total) + body)
        bc_chunks.append(bc)
        bc_cursor += len(bc)

    func_dir = b''.join(dir_blobs)
    ext_footer = b'ENDT'
    pub_meta = b'\x04\x00\x00\x00ENDT'
    priv_meta = b'\x04\x00\x00\x00ENDT'
    bitcode_blob = b''.join(bc_chunks)

    header_size = 88
    func_list_off = header_size
    func_list_sz = len(func_dir)
    pub_off = func_list_off + func_list_sz + len(ext_footer)
    pub_sz = len(pub_meta)
    priv_off = pub_off + pub_sz
    priv_sz = len(priv_meta)
    bc_off = priv_off + priv_sz
    bc_sz = len(bitcode_blob)
    total_size = bc_off + bc_sz

    version_flags = bytes.fromhex('01800200070000810e000000')
    header = (
        MTLB_MAGIC
        + version_flags
        + struct.pack(
            '<9Q',
            total_size,
            func_list_off,
            func_list_sz,
            pub_off,
            pub_sz,
            priv_off,
            priv_sz,
            bc_off,
            bc_sz,
        )
    )
    return header + func_dir + ext_footer + pub_meta + priv_meta + bitcode_blob


# ---------------------------------------------------------------------------
# Textual AIR LLVM-IR Parser
# ---------------------------------------------------------------------------

def split_top_level(text: str, sep: str = ',') -> list[str]:
    """Split `text` by `sep` outside nested `()`, `{}`, `[]`, `<>`, and `\"...\"`."""
    parts: list[str] = []
    cur: list[str] = []
    depth_paren = 0
    depth_brace = 0
    depth_brack = 0
    depth_angle = 0
    in_quotes = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_quotes:
            cur.append(ch)
            if ch == '\\' and i + 1 < len(text):
                i += 1
                cur.append(text[i])
            elif ch == '"':
                in_quotes = False
            i += 1
            continue
        if ch == '"':
            in_quotes = True
        elif ch == '(':
            depth_paren += 1
        elif ch == ')':
            depth_paren = max(0, depth_paren - 1)
        elif ch == '{':
            depth_brace += 1
        elif ch == '}':
            depth_brace = max(0, depth_brace - 1)
        elif ch == '[':
            depth_brack += 1
        elif ch == ']':
            depth_brack = max(0, depth_brack - 1)
        elif ch == '<':
            depth_angle += 1
        elif ch == '>':
            depth_angle = max(0, depth_angle - 1)

        if (
            ch == sep
            and depth_paren == 0
            and depth_brace == 0
            and depth_brack == 0
            and depth_angle == 0
        ):
            parts.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = ''.join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_ir_comment_and_trailing_metadata(line: str) -> str:
    # Strip `; ...` comments outside quotes
    out: list[str] = []
    in_q = False
    for ch in line:
        if ch == '"':
            in_q = not in_q
        if ch == ';' and not in_q:
            break
        out.append(ch)
    cleaned = ''.join(out).strip()
    if not cleaned:
        return ''
    # Strip trailing instruction metadata attachments (`, !tbaa !27, !alias.scope !31`)
    parts = split_top_level(cleaned, ',')
    kept: list[str] = []
    for idx, part in enumerate(parts):
        if idx > 0 and part.startswith('!'):
            continue
        kept.append(part)
    return ', '.join(kept)


def _parse_md_item(token: str) -> Any:
    tok = token.strip()
    if tok.startswith('!"') and tok.endswith('"'):
        return tok[2:-1]
    if tok.startswith('!{') and tok.endswith('}'):
        inner = tok[2:-1].strip()
        if not inner:
            return []
        return [_parse_md_item(x) for x in split_top_level(inner, ',')]
    if re.fullmatch(r'!\d+', tok):
        return ('mdref', int(tok[1:]))
    m_int = re.fullmatch(r'i\d+\s+(-?\d+)', tok)
    if m_int:
        return int(m_int.group(1))
    m_fn = re.search(r'@([A-Za-z0-9_.$]+)', tok)
    if m_fn:
        return ('symbol', m_fn.group(1))
    return tok


def _resolve_md(item: Any, md_nodes: dict[int, Any], depth: int = 0) -> Any:
    if depth > 16:
        return item
    if isinstance(item, tuple) and len(item) == 2 and item[0] == 'mdref':
        target = md_nodes.get(item[1])
        return _resolve_md(target, md_nodes, depth + 1)
    if isinstance(item, list):
        return [_resolve_md(x, md_nodes, depth + 1) for x in item]
    return item


def _parse_struct_type_info(raw_list: Any) -> tuple[AIRStructField, ...]:
    if not isinstance(raw_list, list):
        return ()
    fields: list[AIRStructField] = []
    i = 0
    while i + 4 < len(raw_list):
        if isinstance(raw_list[i], int) and isinstance(raw_list[i + 1], int) and isinstance(raw_list[i + 3], str) and isinstance(raw_list[i + 4], str):
            fields.append(
                AIRStructField(
                    offset=int(raw_list[i]),
                    size=int(raw_list[i + 1]),
                    type_name=str(raw_list[i + 3]),
                    name=str(raw_list[i + 4]),
                )
            )
            i += 5
        else:
            i += 1
    return tuple(fields)


def _parse_air_outputs(raw_outputs: Any) -> list[AIROutputBinding]:
    if not isinstance(raw_outputs, list):
        return []
    outputs: list[AIROutputBinding] = []
    vertex_out_loc = 0
    for entry in raw_outputs:
        if not isinstance(entry, list) or not entry:
            continue
        kind_tag = str(entry[0]) if isinstance(entry[0], str) else ''
        type_name = 'float4'
        arg_name = ''
        for idx, tok in enumerate(entry):
            if tok == 'air.arg_type_name' and idx + 1 < len(entry):
                type_name = str(entry[idx + 1])
            elif tok == 'air.arg_name' and idx + 1 < len(entry):
                arg_name = str(entry[idx + 1])
        if kind_tag == 'air.position':
            outputs.append(AIROutputBinding(kind='position', type_name=type_name, name=arg_name or 'position', index=0))
        elif kind_tag == 'air.vertex_output':
            user_tag = str(entry[1]) if len(entry) > 1 and isinstance(entry[1], str) and not entry[1].startswith('air.') else ''
            outputs.append(
                AIROutputBinding(
                    kind='vertex_output',
                    type_name=type_name,
                    name=arg_name or user_tag or f'out{vertex_out_loc}',
                    index=vertex_out_loc,
                )
            )
            vertex_out_loc += 1
        elif kind_tag == 'air.render_target':
            rt_idx = int(entry[1]) if len(entry) > 1 and isinstance(entry[1], int) else 0
            outputs.append(AIROutputBinding(kind='render_target', type_name=type_name, name=arg_name or f'color{rt_idx}', index=rt_idx))
        elif kind_tag in ('air.depth', 'air.depth_any', 'air.depth_greater', 'air.depth_less'):
            outputs.append(AIROutputBinding(kind='depth', type_name='float', name=arg_name or 'depth', index=0))
    return outputs


def _parse_air_inputs(raw_inputs: Any) -> list[AIRInputBinding]:
    if not isinstance(raw_inputs, list):
        return []
    inputs: list[AIRInputBinding] = []
    frag_in_loc = 0
    for entry in raw_inputs:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        param_idx = int(entry[0]) if isinstance(entry[0], int) else len(inputs)
        raw_kind = str(entry[1]) if isinstance(entry[1], str) else ''
        kind = raw_kind[4:] if raw_kind.startswith('air.') else raw_kind

        loc_idx = 0
        addr_space = 0
        access = 'read'
        arg_type_name = ''
        arg_name = ''
        user_tag = ''
        buf_size = 0
        struct_fields: tuple[AIRStructField, ...] = ()
        is_unused = 'air.arg_unused' in entry
        interp = 'perspective'

        if kind in ('fragment_input', 'vertex_input') and len(entry) > 2 and isinstance(entry[2], str) and not entry[2].startswith('air.'):
            user_tag = entry[2]
        if kind == 'fragment_input':
            loc_idx = frag_in_loc
            frag_in_loc += 1

        i = 2
        while i < len(entry):
            tok = entry[i]
            if tok == 'air.location_index' and i + 1 < len(entry) and isinstance(entry[i + 1], int):
                loc_idx = int(entry[i + 1])
                i += 2
                continue
            if tok == 'air.address_space' and i + 1 < len(entry) and isinstance(entry[i + 1], int):
                addr_space = int(entry[i + 1])
                i += 2
                continue
            if tok == 'air.buffer_size' and i + 1 < len(entry) and isinstance(entry[i + 1], int):
                buf_size = int(entry[i + 1])
                i += 2
                continue
            if tok == 'air.arg_type_name' and i + 1 < len(entry):
                arg_type_name = str(entry[i + 1])
                i += 2
                continue
            if tok == 'air.arg_name' and i + 1 < len(entry):
                arg_name = str(entry[i + 1])
                i += 2
                continue
            if tok == 'air.struct_type_info' and i + 1 < len(entry):
                struct_fields = _parse_struct_type_info(entry[i + 1])
                i += 2
                continue
            if tok in ('air.read', 'air.write', 'air.read_write', 'air.sample'):
                access = str(tok)[4:]
            elif tok == 'air.flat':
                interp = 'flat'
            elif tok == 'air.no_perspective':
                interp = 'no_perspective'
            i += 1

        inputs.append(
            AIRInputBinding(
                param_index=param_idx,
                kind=kind,
                location_index=loc_idx,
                address_space=addr_space,
                access=access,
                arg_type_name=arg_type_name,
                arg_name=arg_name,
                user_tag=user_tag,
                buffer_size=buf_size,
                struct_fields=struct_fields,
                is_unused=is_unused,
                interpolation=interp,
            )
        )
    return inputs


def _parse_param_token(param_str: str, index: int) -> AIRParam:
    tok = param_str.strip()
    m_named = re.search(r'(%[A-Za-z0-9_.$]+)\s*$', tok)
    if m_named:
        ssa_name = m_named.group(1)
        prefix = tok[:m_named.start()].strip()
    else:
        ssa_name = f'%{index}'
        prefix = tok

    # Extract leading LLVM type token from parameter attributes
    # e.g. `ptr addrspace(1) nocapture readonly ...` -> `ptr addrspace(1)`
    # e.g. `<4 x float> returned` -> `<4 x float>`
    # e.g. `i32 noundef` -> `i32`
    m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\b(.*)$', prefix)
    if m_ptr:
        return AIRParam(index=index, type_str=m_ptr.group(1).strip(), name=ssa_name, attrs=m_ptr.group(2).strip())

    if prefix.startswith(('<', '{', '[', '%')):
        close_map = {'<': '>', '{': '}', '[': ']'}
        if prefix[0] in close_map:
            # Handle `<{ ... }>` vs `<4 x float>`
            open_ch = prefix[0]
            close_ch = close_map[open_ch]
            depth = 0
            end_pos = len(prefix)
            for pos, ch in enumerate(prefix):
                if ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                    if depth == 0:
                        end_pos = pos + 1
                        break
            ty_s = prefix[:end_pos].strip()
            rest = prefix[end_pos:].strip()
            # Check typed pointer suffix `*` or `addrspace(N)*`
            m_star = re.match(r'^((?:\s*addrspace\(\d+\))?\s*\*+)(.*)$', rest)
            if m_star:
                ty_s = f'{ty_s} {m_star.group(1).strip()}'
                rest = m_star.group(2).strip()
            return AIRParam(index=index, type_str=ty_s, name=ssa_name, attrs=rest)

    parts = prefix.split(None, 1)
    ty_s = parts[0] if parts else 'i32'
    rest = parts[1] if len(parts) > 1 else ''
    return AIRParam(index=index, type_str=ty_s, name=ssa_name, attrs=rest)


def _parse_function_header(header_line: str) -> tuple[str, str, list[AIRParam]]:
    # Locate `@funcName(`
    m_at = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\(', header_line)
    if not m_at:
        raise ValueError(f'Cannot parse LLVM function header: {header_line!r}')
    fn_name = m_at.group(1) or m_at.group(2)

    prefix = header_line[:m_at.start()].strip()
    # Strip leading `define` / `declare` and linkage/attribute tokens (`internal`, `dso_local`, `fastcc`, etc.)
    prefix = re.sub(r'^(?:define|declare)\s+', '', prefix)
    while True:
        stripped = re.sub(
            r'^(?:internal|private|external|linkonce_odr|weak_odr|dso_local|local_unnamed_addr|unnamed_addr|noundef|noalias|fastcc|spir_kernel|spir_func)\s+',
            '',
            prefix,
        )
        if stripped == prefix:
            break
        prefix = stripped
    return_type = prefix.strip()

    # Extract balanced `(...)` parameter list starting at `m_at.end() - 1`
    open_paren = m_at.end() - 1
    depth = 0
    close_paren = len(header_line)
    for pos in range(open_paren, len(header_line)):
        if header_line[pos] == '(':
            depth += 1
        elif header_line[pos] == ')':
            depth -= 1
            if depth == 0:
                close_paren = pos
                break
    params_str = header_line[open_paren + 1:close_paren].strip()
    params: list[AIRParam] = []
    if params_str and params_str != '...':
        for idx, p_tok in enumerate(split_top_level(params_str, ',')):
            if p_tok == '...':
                continue
            params.append(_parse_param_token(p_tok, idx))
    return fn_name, return_type, params


def parse_air_ir(llvm_ir: str) -> AIRModule:
    """Parse disassembled AIR LLVM-IR text into a structured `AIRModule`."""
    source_filename = ''
    datalayout = ''
    triple = ''
    structs: dict[str, tuple[list[str], bool]] = {}
    sampler_globals: list[str] = []
    named_md: dict[str, list[Any]] = {}
    numbered_md: dict[int, Any] = {}
    functions: dict[str, AIRFunction] = {}

    lines = llvm_ir.splitlines()
    idx = 0
    n = len(lines)
    while idx < n:
        raw_line = lines[idx]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(';'):
            idx += 1
            continue

        if stripped.startswith('source_filename'):
            m = re.search(r'"([^"]*)"', stripped)
            if m:
                source_filename = m.group(1)
            idx += 1
            continue
        if stripped.startswith('target datalayout'):
            m = re.search(r'"([^"]*)"', stripped)
            if m:
                datalayout = m.group(1)
            idx += 1
            continue
        if stripped.startswith('target triple'):
            m = re.search(r'"([^"]*)"', stripped)
            if m:
                triple = m.group(1)
            idx += 1
            continue

        m_struct = re.match(r'^(%[A-Za-z0-9_.$"]+)\s*=\s*type\s+(<\{.*\}|\{.*\})\s*$', stripped)
        if m_struct:
            sname = m_struct.group(1).replace('"', '')
            body = m_struct.group(2)
            packed = body.startswith('<{')
            inner = body[2:-2].strip() if packed else body[1:-1].strip()
            members = split_top_level(inner, ',') if inner else []
            structs[sname] = (members, packed)
            idx += 1
            continue

        if stripped.startswith('@__air_sampler_state'):
            gname = stripped.split('=', 1)[0].strip()
            sampler_globals.append(gname)
            idx += 1
            continue

        m_num_md = re.match(r'^!(\d+)\s*=\s*(?:distinct\s+)?(!\{.*\})\s*$', stripped)
        if m_num_md:
            numbered_md[int(m_num_md.group(1))] = _parse_md_item(m_num_md.group(2))
            idx += 1
            continue

        m_named_md = re.match(r'^!([A-Za-z0-9_.]+)\s*=\s*(!\{.*\})\s*$', stripped)
        if m_named_md:
            named_md[m_named_md.group(1)] = _parse_md_item(m_named_md.group(2))
            idx += 1
            continue

        if stripped.startswith('declare '):
            fn_name, ret_ty, params = _parse_function_header(stripped)
            functions[fn_name] = AIRFunction(name=fn_name, return_type=ret_ty, params=params, blocks=[], is_declaration=True)
            idx += 1
            continue

        if stripped.startswith('define '):
            fn_name, ret_ty, params = _parse_function_header(stripped)
            blocks: list[AIRBasicBlock] = []
            # In LLVM IR, if parameters are unnamed (%0..%{k-1}), the unnamed entry basic block gets %{k}!
            default_entry_label = str(len(params)) if all(p.name == f'%{p.index}' for p in params) else 'entry'
            current_block: AIRBasicBlock | None = None
            idx += 1
            while idx < n:
                bline = lines[idx]
                bstripped = bline.strip()
                idx += 1
                if not bstripped or bstripped.startswith(';'):
                    continue
                if bstripped == '}':
                    break
                # Explicit block label (`entry:` or `23:` or `"bb.1":`)
                m_lbl = re.match(r'^(?:"([^"]+)"|([A-Za-z0-9_.$]+)):\s*(?:;.*)?$', bline.lstrip())
                if m_lbl and not bline.startswith('  '):
                    lbl = m_lbl.group(1) or m_lbl.group(2)
                    current_block = AIRBasicBlock(label=lbl)
                    blocks.append(current_block)
                    continue
                # Also handle indented numeric labels occasionally emitted
                m_lbl_any = re.match(r'^([A-Za-z0-9_.$]+):\s*(?:;.*)?$', bstripped)
                if m_lbl_any and '=' not in bstripped and not bstripped.startswith(('ret', 'br', 'unreachable')):
                    current_block = AIRBasicBlock(label=m_lbl_any.group(1))
                    blocks.append(current_block)
                    continue

                inst_clean = _strip_ir_comment_and_trailing_metadata(bstripped)
                if not inst_clean:
                    continue
                if current_block is None:
                    current_block = AIRBasicBlock(label=default_entry_label)
                    blocks.append(current_block)

                m_assign = re.match(r'^(%[A-Za-z0-9_.$"]+)\s*=\s*(.+)$', inst_clean)
                if m_assign:
                    res_ssa = m_assign.group(1)
                    rhs = m_assign.group(2).strip()
                else:
                    res_ssa = None
                    rhs = inst_clean
                # Normalize `tail call` / `musttail call` / `notail call` -> opcode `call`
                rhs_norm = re.sub(r'^(?:tail|musttail|notail)\s+call\b', 'call', rhs)
                op_tok = rhs_norm.split(None, 1)[0]
                current_block.instructions.append(
                    AIRInstruction(opcode=op_tok, result=res_ssa, raw=bstripped, text=rhs_norm)
                )
            functions[fn_name] = AIRFunction(name=fn_name, return_type=ret_ty, params=params, blocks=blocks, is_declaration=False)
            continue

        idx += 1

    # Resolve AIR header metadata
    air_ver_raw = _resolve_md(named_md.get('air.version', []), numbered_md)
    air_version = (2, 6, 0)
    if isinstance(air_ver_raw, list) and air_ver_raw and isinstance(air_ver_raw[0], list) and len(air_ver_raw[0]) >= 3:
        v = air_ver_raw[0]
        air_version = (int(v[0]), int(v[1]), int(v[2]))

    lang_raw = _resolve_md(named_md.get('air.language_version', []), numbered_md)
    lang_version = ('Metal', 3, 1, 0)
    if isinstance(lang_raw, list) and lang_raw and isinstance(lang_raw[0], list) and len(lang_raw[0]) >= 4:
        lv = lang_raw[0]
        lang_version = (str(lv[0]), int(lv[1]), int(lv[2]), int(lv[3]))

    opts_raw = _resolve_md(named_md.get('air.compile_options', []), numbered_md)
    compile_options: list[str] = []
    if isinstance(opts_raw, list):
        for item in opts_raw:
            if isinstance(item, list) and item:
                compile_options.append(str(item[0]))

    # Resolve workgroup size hints if present (`!air.max_work_group_size`)
    default_wg = (64, 1, 1)
    wg_raw = _resolve_md(named_md.get('air.max_work_group_size', []), numbered_md)
    if isinstance(wg_raw, list) and wg_raw and isinstance(wg_raw[0], list) and len(wg_raw[0]) >= 3:
        w0 = wg_raw[0]
        if all(isinstance(x, int) for x in w0[:3]):
            default_wg = (max(1, int(w0[0])), max(1, int(w0[1])), max(1, int(w0[2])))

    # Extract `!air.vertex`, `!air.fragment`, `!air.kernel` entry points
    entry_points: list[AIREntryPoint] = []
    for md_key, stage_name in (('air.vertex', 'vertex'), ('air.fragment', 'fragment'), ('air.kernel', 'compute')):
        if md_key not in named_md:
            continue
        ep_list = _resolve_md(named_md[md_key], numbered_md)
        if not isinstance(ep_list, list):
            continue
        for ep_node in ep_list:
            if not isinstance(ep_node, list) or not ep_node:
                continue
            sym = ep_node[0]
            if isinstance(sym, tuple) and len(sym) == 2 and sym[0] == 'symbol':
                ep_name = sym[1]
            else:
                ep_name = str(sym).lstrip('@')
            raw_outs = ep_node[1] if len(ep_node) > 1 else []
            raw_ins = ep_node[2] if len(ep_node) > 2 else []
            entry_points.append(
                AIREntryPoint(
                    name=ep_name,
                    stage=stage_name,
                    outputs=_parse_air_outputs(raw_outs),
                    inputs=_parse_air_inputs(raw_ins),
                    workgroup_size=default_wg,
                )
            )

    return AIRModule(
        source_filename=source_filename,
        target_datalayout=datalayout,
        target_triple=triple,
        air_version=air_version,
        language_version=lang_version,
        compile_options=tuple(compile_options),
        structs=structs,
        functions=functions,
        entry_points=entry_points,
        sampler_globals=sampler_globals,
        raw_ir=llvm_ir,
    )


def parse_air_module(
    source: bytes | str | Path,
    *,
    stage: str | None = None,
    entry_name: str | None = None,
) -> AIRModule:
    """Parse an `.metallib`, `.air`/`.bc` bitcode file/bytes, or `.ll` AIR LLVM-IR text."""
    if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source and Path(source).exists()):
        path = Path(source)
        raw = path.read_bytes()
    elif isinstance(source, (bytes, bytearray, memoryview)):
        raw = bytes(source)
    elif isinstance(source, str):
        return parse_air_ir(source)
    else:
        raise TypeError(f'Unsupported AIR module source: {type(source)!r}')

    if raw[:4] == MTLB_MAGIC:
        archive = parse_metallib(raw)
        selected = archive.get_entry(name=entry_name, stage=stage)
        ir_text = disassemble_air_bitcode(selected.bitcode)
        return parse_air_ir(ir_text)

    if raw[:4] in (DARWIN_BITCODE_WRAPPER_MAGIC, LLVM_BITCODE_MAGIC):
        ir_text = disassemble_air_bitcode(raw)
        return parse_air_ir(ir_text)

    return parse_air_ir(raw.decode('utf-8'))
