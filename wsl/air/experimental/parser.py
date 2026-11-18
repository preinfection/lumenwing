#!/usr/bin/env python3
"""AIR (`.metallib` container + Apple LLVM bitcode / IR) parser for Phase 2/3.

Supports:
1. Binary `.metallib` (`MTLB`) container parsing (`parse_metallib`), including
   Universal Fat (`0xCAFEBABE` / `0xCAFEBABF`) `.metallib` containers, `0xca`-byte
   encoded Apple compressed AIR detection (`CompressedAIRBitcodeError`), and
   `0x0B17C0DE` Darwin bitcode unwrapping.
2. Disassembling LLVM bitcode (`BC\\xc0\\xde` or Darwin bitcode wrapper) via
   `llvm-dis-21` / `llvm-dis-20` / `llvm-dis-19` / `llvm-dis-18` / `llvm-dis`,
   plus direct textual AIR LLVM-IR parsing.
3. Extracting AIR module headers (`air.version`, `air.language_version`, target
   triple), entry points (`!air.vertex`, `!air.fragment`, `!air.kernel`,
   `!air.visible`, plus stitchable/visible function auto-inference), function-
   constant prefix qualifiers (`!"air.function_constant", !pred`), C++-quoted
   symbols & struct layouts (`%"struct.RB::Shader::Globals"`), packed `<{...}>`
   structs, multi-line `switch` terminators, module/threadgroup globals, static
   initializers (`section "air.static_init"`), and SSA basic-block instructions.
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
FAT_CIGAM_BE = b'\xca\xfe\xba\xbe'
FAT_CIGAM_64_BE = b'\xca\xfe\xba\xbf'
DARWIN_BITCODE_WRAPPER_MAGIC = b'\xde\xc0\x17\x0b'
LLVM_BITCODE_MAGIC = b'BC\xc0\xde'

MTLB_FUNC_TYPE_VERTEX = 0
MTLB_FUNC_TYPE_FRAGMENT = 1
MTLB_FUNC_TYPE_KERNEL = 2
MTLB_FUNC_TYPE_VISIBLE = 3
MTLB_FUNC_TYPE_STITCHABLE = 4

STAGE_BY_MTLB_TYPE: dict[int, str] = {
    MTLB_FUNC_TYPE_VERTEX: 'vertex',
    MTLB_FUNC_TYPE_FRAGMENT: 'fragment',
    MTLB_FUNC_TYPE_KERNEL: 'compute',
    MTLB_FUNC_TYPE_VISIBLE: 'visible',
    MTLB_FUNC_TYPE_STITCHABLE: 'visible',
}
MTLB_TYPE_BY_STAGE: dict[str, int] = {
    'vertex': MTLB_FUNC_TYPE_VERTEX,
    'fragment': MTLB_FUNC_TYPE_FRAGMENT,
    'compute': MTLB_FUNC_TYPE_KERNEL,
    'kernel': MTLB_FUNC_TYPE_KERNEL,
    'visible': MTLB_FUNC_TYPE_VISIBLE,
}


class CompressedAIRBitcodeError(ValueError):
    """Raised when encountering Apple's proprietary `0xca`-byte compressed AIR stream."""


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
        return STAGE_BY_MTLB_TYPE.get(self.func_type, 'visible')

    @property
    def is_ca_compressed(self) -> bool:
        if not self.bitcode:
            return False
        if self.bitcode[0] == 0xCA and self.bitcode[:4] not in (FAT_CIGAM_BE, FAT_CIGAM_64_BE):
            return True
        if self.bitcode[:4] == DARWIN_BITCODE_WRAPPER_MAGIC and len(self.bitcode) >= 24:
            bc_off = struct.unpack_from('<I', self.bitcode, 8)[0]
            if 20 <= bc_off < len(self.bitcode) and self.bitcode[bc_off] == 0xCA:
                return True
        return False


@dataclass(frozen=True)
class MetallibArchive:
    version_flags: bytes
    file_size: int
    entries: tuple[MetallibEntry, ...]

    def get_entry(
        self,
        *,
        name: str | None = None,
        stage: str | None = None,
        skip_ca_compressed: bool = True,
    ) -> MetallibEntry:
        norm_stage = 'compute' if stage == 'kernel' else stage
        wildcard_stage = norm_stage in (None, 'auto', 'unknown', 'any', 'visible')

        # 1. Exact name + stage match (preferring non-0xca-compressed entries when name is None)
        for entry in self.entries:
            if name is None and skip_ca_compressed and entry.is_ca_compressed:
                continue
            if name is not None and entry.name != name:
                continue
            if not wildcard_stage and norm_stage != entry.stage:
                if not (norm_stage in ('compute', 'fragment') and entry.stage == 'visible'):
                    continue
            return entry

        # 2. Explicit name match regardless of stage metadata
        if name is not None:
            for entry in self.entries:
                if entry.name == name:
                    return entry

        # 3. Fallback to any non-compressed entry when stage is wildcard/flexible
        if wildcard_stage:
            for entry in self.entries:
                if not (skip_ca_compressed and entry.is_ca_compressed):
                    return entry

        raise KeyError(
            f'No .metallib entry matching name={name!r} stage={stage!r} '
            f'(available={[(e.name, e.stage) for e in self.entries[:12]]})'
        )


@dataclass(frozen=True)
class AIRStructField:
    offset: int
    size: int
    type_name: str
    name: str


@dataclass(frozen=True)
class AIROutputBinding:
    kind: str               # 'position' | 'vertex_output' | 'render_target' | 'depth' | 'point_size' | ...
    type_name: str
    name: str
    index: int = 0


@dataclass(frozen=True)
class AIRInputBinding:
    param_index: int
    kind: str
    location_index: int = 0
    address_space: int = 0
    access: str = 'read'
    arg_type_name: str = ''
    arg_name: str = ''
    user_tag: str = ''
    buffer_size: int = 0
    struct_fields: tuple[AIRStructField, ...] = ()
    is_unused: bool = False
    interpolation: str = 'perspective'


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
    is_internal: bool = False
    is_static_init: bool = False


@dataclass
class AIREntryPoint:
    name: str
    stage: str              # 'vertex' | 'fragment' | 'compute' | 'visible'
    outputs: list[AIROutputBinding]
    inputs: list[AIRInputBinding]
    workgroup_size: tuple[int, int, int] = (64, 1, 1)

    @property
    def bound_buffers(self) -> list[AIRInputBinding]:
        return [b for b in self.inputs if b.kind in ('buffer', 'indirect_argument')]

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
    structs: dict[str, tuple[list[str], bool]]
    functions: dict[str, AIRFunction]
    entry_points: list[AIREntryPoint]
    sampler_globals: list[str]
    raw_ir: str
    threadgroup_globals: dict[str, str] = field(default_factory=dict)
    module_globals: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    function_constants: dict[str, tuple[int, str, bool]] = field(default_factory=dict)
    static_init_functions: list[str] = field(default_factory=list)

    def find_entry_point(self, *, stage: str | None = None, name: str | None = None) -> AIREntryPoint:
        norm_stage = 'compute' if stage == 'kernel' else stage
        wildcard = norm_stage in (None, 'auto', 'unknown', 'any', 'visible')

        # 1. Exact match
        for ep in self.entry_points:
            if name is not None and ep.name != name:
                continue
            if not wildcard and ep.stage != norm_stage:
                continue
            return ep

        # 2. Match by explicit name (or case/namespace-stripped tail fallback)
        if name is not None:
            for ep in self.entry_points:
                if ep.name == name:
                    return ep
            if name in self.functions and not self.functions[name].is_declaration:
                return _synthesize_entry_point_from_function(self.functions[name], self.functions)
            for ep in self.entry_points:
                if ep.name.endswith(f'::{name}') or name.endswith(f'::{ep.name}'):
                    return ep

        # 3. Visible / stitchable fallback when stage is fragment/compute/wildcard
        if wildcard and self.entry_points:
            return self.entry_points[0]
        for ep in self.entry_points:
            if ep.stage == 'visible':
                return ep

        raise KeyError(
            f'No AIR entry point matching stage={stage!r} name={name!r} '
            f'(available={[(e.name, e.stage) for e in self.entry_points]})'
        )


# ---------------------------------------------------------------------------
# `.metallib` (`MTLB`) Container Parser & Builder + LLVM Bitcode Helpers
# ---------------------------------------------------------------------------

def _find_llvm_tool(prefix: str) -> str:
    for candidate in (
        f'{prefix}-21',
        f'{prefix}-20',
        f'{prefix}-19',
        f'{prefix}-18',
        f'{prefix}-17',
        f'{prefix}-16',
        f'{prefix}-15',
        prefix,
    ):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError(f'Required LLVM tool {prefix!r} (e.g. {prefix}-20 or {prefix}-18) not found in PATH')


def unwrap_bitcode(data: bytes) -> bytes:
    """Extract raw `BC\\xc0\\xde` stream from a Darwin bitcode wrapper, rejecting `0xca` compression."""
    if not data:
        raise ValueError('Empty AIR bitcode slice')
    if data[0] == 0xCA and data[:4] not in (FAT_CIGAM_BE, FAT_CIGAM_64_BE):
        raise CompressedAIRBitcodeError('Skipping 0xca-encoded proprietary compressed AIR bitcode')
    if data[:4] == DARWIN_BITCODE_WRAPPER_MAGIC and len(data) >= 20:
        _magic, _ver, bc_off, bc_size, _cpu = struct.unpack_from('<5I', data, 0)
        if 20 <= bc_off <= len(data) and bc_off + bc_size <= len(data):
            inner = data[bc_off:bc_off + bc_size]
            if inner and inner[0] == 0xCA:
                raise CompressedAIRBitcodeError('Skipping 0xca-encoded proprietary compressed AIR bitcode')
            return inner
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
    unwrapped = unwrap_bitcode(bitcode_bytes)
    candidates: list[str] = []
    for ver in ('llvm-dis-21', 'llvm-dis-20', 'llvm-dis-19', 'llvm-dis-18', 'llvm-dis-16', 'llvm-dis-15', 'llvm-dis'):
        found = shutil.which(ver)
        if found and found not in candidates:
            candidates.append(found)

    last_err = ''
    for llvm_dis in candidates:
        for payload in (unwrapped, bitcode_bytes):
            proc = subprocess.run([llvm_dis, '-o', '-'], input=payload, capture_output=True)
            if proc.returncode == 0:
                return proc.stdout.decode('utf-8', 'replace')
            last_err = proc.stderr.decode('utf-8', 'replace').strip()

    if candidates:
        raise ValueError(f'llvm-dis failed on AIR bitcode: {last_err}')

    try:
        from llvmlite import binding as llvm  # type: ignore[import-not-found]
        mod = llvm.parse_bitcode(unwrapped)
        return str(mod)
    except Exception as exc:  # pragma: no cover
        raise RuntimeError('Neither llvm-dis nor llvmlite could disassemble AIR bitcode') from exc


def _unwrap_fat_metallib_if_needed(data: bytes) -> bytes:
    """Unwrap Universal (`0xCAFEBABE` / `0xCAFEBABF`) `.metallib` containers or flag `0xca` compression."""
    if len(data) >= 8 and data[:4] == FAT_CIGAM_BE:
        nfat = struct.unpack_from('>I', data, 4)[0]
        if 0 < nfat <= 32 and len(data) >= 8 + nfat * 20:
            for i in range(nfat):
                _cpu, _sub, offset, size, _align = struct.unpack_from('>IIIII', data, 8 + i * 20)
                if offset + size <= len(data) and data[offset:offset + 4] == MTLB_MAGIC:
                    return data[offset:offset + size]
    elif len(data) >= 8 and data[:4] == FAT_CIGAM_64_BE:
        nfat = struct.unpack_from('>I', data, 4)[0]
        if 0 < nfat <= 32 and len(data) >= 8 + nfat * 32:
            for i in range(nfat):
                _cpu, _sub, offset, size, _align, _res = struct.unpack_from('>IIQQII', data, 8 + i * 32)
                if offset + size <= len(data) and data[offset:offset + 4] == MTLB_MAGIC:
                    return data[offset:offset + size]
    elif data and data[0] == 0xCA:
        raise CompressedAIRBitcodeError('Skipping 0xca-encoded proprietary compressed metallib')
    return data


def parse_metallib(source: bytes | str | Path) -> MetallibArchive:
    """Parse an Apple `.metallib` (`MTLB` or Universal Fat `MTLB`) binary container."""
    raw = Path(source).read_bytes() if isinstance(source, (str, Path)) else bytes(source)
    data = _unwrap_fat_metallib_if_needed(raw)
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


def _strip_ir_comment(line: str) -> str:
    out: list[str] = []
    in_q = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '\\' and in_q and i + 1 < len(line):
            out.append(ch)
            out.append(line[i + 1])
            i += 2
            continue
        if ch == '"':
            in_q = not in_q
        if ch == ';' and not in_q:
            break
        out.append(ch)
        i += 1
    return ''.join(out).strip()


def _strip_ir_comment_and_trailing_metadata(line: str) -> str:
    cleaned = _strip_ir_comment(line)
    if not cleaned:
        return ''
    parts = split_top_level(cleaned, ',')
    kept: list[str] = []
    for idx, part in enumerate(parts):
        if idx > 0 and part.startswith('!'):
            continue
        kept.append(part)
    return ', '.join(kept)


def _decode_llvm_escaped_name(name: str) -> str:
    """Decode LLVM hex escapes such as `\\01` or `\\22` inside quoted identifiers."""
    def _repl(m: re.Match[str]) -> str:
        return chr(int(m.group(1), 16))
    decoded = re.sub(r'\\([0-9A-Fa-f]{2})', _repl, name)
    if decoded.startswith('\x01'):
        decoded = decoded[1:]
    return decoded


def _parse_md_item(token: str) -> Any:
    tok = token.strip()
    if tok.startswith('!"') and tok.endswith('"'):
        return _decode_llvm_escaped_name(tok[2:-1])
    if tok.startswith('!{') and tok.endswith('}'):
        inner = tok[2:-1].strip()
        if not inner:
            return []
        return [_parse_md_item(x) for x in split_top_level(inner, ',')]
    if re.fullmatch(r'!\d+', tok):
        return ('mdref', int(tok[1:]))
    if tok in ('i1 true', 'true'):
        return True
    if tok in ('i1 false', 'false'):
        return False
    m_int = re.fullmatch(r'i\d+\s+(-?\d+)', tok)
    if m_int:
        return int(m_int.group(1))
    # Support both `@plain_symbol` and quoted C++/namespaced `@"realitykit::vsGeometryModifier"`
    m_fn = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))', tok)
    if m_fn:
        sym_name = _decode_llvm_escaped_name(m_fn.group(1) or m_fn.group(2))
        return ('symbol', sym_name)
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
        if (
            isinstance(raw_list[i], int)
            and isinstance(raw_list[i + 1], int)
            and isinstance(raw_list[i + 3], str)
            and isinstance(raw_list[i + 4], str)
        ):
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
    visible_rt_loc = 0
    for raw_entry in raw_outputs:
        if not isinstance(raw_entry, list) or not raw_entry:
            continue
        entry = list(raw_entry)
        # Unwrap leading `"air.function_constant", <pred_node>` prefix qualifier if present
        while len(entry) >= 3 and entry[0] == 'air.function_constant':
            entry = entry[2:]
        if not entry:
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
        elif kind_tag in ('air.vertex_output', 'air.mesh_vertex_output', 'air.mesh_primitive_output'):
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
        elif kind_tag == 'air.visible_output':
            outputs.append(AIROutputBinding(kind='render_target', type_name=type_name, name=arg_name or f'vis_out{visible_rt_loc}', index=visible_rt_loc))
            visible_rt_loc += 1
        elif kind_tag in ('air.depth', 'air.depth_any', 'air.depth_greater', 'air.depth_less'):
            outputs.append(AIROutputBinding(kind='depth', type_name='float', name=arg_name or 'depth', index=0))
        elif kind_tag in ('air.point_size', 'air.render_target_array_index', 'air.viewport_array_index', 'air.clip_distance'):
            outputs.append(AIROutputBinding(kind=kind_tag[4:], type_name=type_name, name=arg_name or kind_tag[4:], index=0))
    return outputs


def _parse_air_inputs(raw_inputs: Any) -> list[AIRInputBinding]:
    if not isinstance(raw_inputs, list):
        return []
    inputs: list[AIRInputBinding] = []
    stage_in_loc = 0
    vis_tex_loc = 0
    for raw_entry in raw_inputs:
        if not isinstance(raw_entry, list) or len(raw_entry) < 2:
            continue
        param_idx = int(raw_entry[0]) if isinstance(raw_entry[0], int) else len(inputs)
        rest = list(raw_entry[1:])
        # Unwrap `"air.function_constant", <pred_node>` prefix qualifier when followed by another `air.*` kind
        while (
            len(rest) >= 3
            and rest[0] == 'air.function_constant'
            and isinstance(rest[2], str)
            and rest[2].startswith('air.')
            and rest[2] not in ('air.location_index', 'air.arg_type_name', 'air.arg_name', 'air.arg_unused')
        ):
            rest = rest[2:]

        raw_kind = str(rest[0]) if rest and isinstance(rest[0], str) else ''
        kind = raw_kind[4:] if raw_kind.startswith('air.') else raw_kind

        loc_idx = 0
        has_explicit_loc = False
        addr_space = 0
        access = 'read'
        arg_type_name = ''
        arg_name = ''
        user_tag = ''
        buf_size = 0
        struct_fields: tuple[AIRStructField, ...] = ()
        is_unused = 'air.arg_unused' in rest
        interp = 'perspective'

        if kind in ('fragment_input', 'vertex_input') and len(rest) > 1 and isinstance(rest[1], str) and not rest[1].startswith('air.'):
            user_tag = rest[1]

        i = 1
        while i < len(rest):
            tok = rest[i]
            if tok in ('air.location_index', 'air.function_constant') and i + 1 < len(rest) and isinstance(rest[i + 1], int):
                loc_idx = int(rest[i + 1])
                has_explicit_loc = True
                i += 2
                continue
            if tok == 'air.address_space' and i + 1 < len(rest) and isinstance(rest[i + 1], int):
                addr_space = int(rest[i + 1])
                i += 2
                continue
            if tok == 'air.buffer_size' and i + 1 < len(rest) and isinstance(rest[i + 1], int):
                buf_size = int(rest[i + 1])
                i += 2
                continue
            if tok == 'air.arg_type_name' and i + 1 < len(rest):
                arg_type_name = str(rest[i + 1])
                i += 2
                continue
            if tok == 'air.arg_name' and i + 1 < len(rest):
                arg_name = str(rest[i + 1])
                i += 2
                continue
            if tok == 'air.struct_type_info' and i + 1 < len(rest):
                struct_fields = _parse_struct_type_info(rest[i + 1])
                i += 2
                continue
            if tok in ('air.read', 'air.write', 'air.read_write', 'air.sample', 'air.gather'):
                access = str(tok)[4:]
                if access == 'gather':
                    access = 'sample'
            elif tok == 'air.flat':
                interp = 'flat'
            elif tok in ('air.no_perspective', 'air.center_no_perspective', 'air.centroid_no_perspective', 'air.sample_no_perspective'):
                interp = 'no_perspective'
            i += 1

        if kind == 'visible_input':
            t_low = arg_type_name.lower()
            if 'texture' in t_low or 'depth2d' in t_low or 'depthcube' in t_low:
                kind = 'texture'
                access = 'write' if 'write' in t_low and 'read' not in t_low else ('read_write' if 'read_write' in t_low else 'sample')
                if not has_explicit_loc:
                    loc_idx = vis_tex_loc
                    vis_tex_loc += 1
            elif 'sampler' in t_low:
                kind = 'sampler'
            else:
                kind = 'fragment_input'

        if kind in ('fragment_input', 'vertex_input', 'stage_in'):
            if not has_explicit_loc:
                loc_idx = stage_in_loc
            stage_in_loc = max(stage_in_loc, loc_idx + 1)

        if kind == 'indirect_argument':
            kind = 'buffer'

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
    m_named = re.search(r'(%("?)[A-Za-z0-9_.$:]+\2)\s*$', tok)
    if m_named:
        ssa_name = '%' + _decode_llvm_escaped_name(m_named.group(1)[1:].replace('"', ''))
        prefix = tok[:m_named.start()].strip()
    else:
        ssa_name = f'%{index}'
        prefix = tok

    m_ptr = re.match(r'^(ptr(?:\s+addrspace\(\d+\))?)\b(.*)$', prefix)
    if m_ptr:
        return AIRParam(index=index, type_str=m_ptr.group(1).strip(), name=ssa_name, attrs=m_ptr.group(2).strip())

    if prefix.startswith('%'):
        m_sty = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s*(.*)$', prefix)
        if m_sty:
            clean_sty = '%' + _decode_llvm_escaped_name(m_sty.group(1)[1:].replace('"', ''))
            return AIRParam(index=index, type_str=clean_sty, name=ssa_name, attrs=m_sty.group(2))

    if prefix.startswith(('<', '{', '[')):
        close_map = {'<': '>', '{': '}', '[': ']'}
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
        m_star = re.match(r'^((?:\s*addrspace\(\d+\))?\s*\*+)(.*)$', rest)
        if m_star:
            ty_s = f'{ty_s} {m_star.group(1).strip()}'
            rest = m_star.group(2).strip()
        return AIRParam(index=index, type_str=ty_s, name=ssa_name, attrs=rest)

    parts = prefix.split(None, 1)
    ty_s = parts[0] if parts else 'i32'
    rest = parts[1] if len(parts) > 1 else ''
    return AIRParam(index=index, type_str=ty_s, name=ssa_name, attrs=rest)


def _parse_function_header(header_line: str) -> tuple[str, str, list[AIRParam], bool, bool]:
    m_at = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\(', header_line)
    if not m_at:
        raise ValueError(f'Cannot parse LLVM function header: {header_line!r}')
    fn_name = _decode_llvm_escaped_name(m_at.group(1) or m_at.group(2))
    is_static_init = 'air.static_init' in header_line

    prefix = header_line[:m_at.start()].strip()
    is_internal = bool(re.search(r'\b(?:internal|private)\b', prefix))
    prefix = re.sub(r'^(?:define|declare)\s+', '', prefix)
    while True:
        stripped = re.sub(
            r'^(?:internal|private|external|linkonce_odr|weak_odr|weak|available_externally|dso_local|local_unnamed_addr|unnamed_addr|noundef|noalias|signext|zeroext|inreg|fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|fastcc|spir_kernel|spir_func|arm_aapcs_vfpcc|align\s+\d+|dereferenceable\(\d+\))\s+',
            '',
            prefix,
        )
        if stripped == prefix:
            break
        prefix = stripped
    return_type = prefix.strip()

    open_paren = m_at.end() - 1
    depth = 0
    in_q = False
    close_paren = len(header_line)
    for pos in range(open_paren, len(header_line)):
        ch = header_line[pos]
        if ch == '"':
            in_q = not in_q
        elif not in_q:
            if ch == '(':
                depth += 1
            elif ch == ')':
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
    return fn_name, return_type, params, is_internal, is_static_init


def _synthesize_entry_point_from_function(
    fn: AIRFunction,
    all_functions: dict[str, AIRFunction] | None = None,
) -> AIREntryPoint:
    """Synthesize an `AIREntryPoint` for stitchable / visible / library AIR functions."""
    tex_params: set[str] = set()
    tex_write_params: set[str] = set()
    sampler_params: set[str] = set()

    def _scan_fn(target_fn: AIRFunction, param_map: dict[str, str], depth: int = 0) -> None:
        if depth > 4:
            return
        for blk in target_fn.blocks:
            for inst in blk.instructions:
                t = inst.text
                if '@air.sample_texture_' in t or '@air.gather_' in t or '@air.sample_depth_' in t:
                    m_c = re.search(r'\((.*)\)', t)
                    if m_c:
                        cargs = split_top_level(m_c.group(1), ',')
                        if cargs:
                            p0 = cargs[0].split()[-1]
                            tex_params.add(param_map.get(p0, p0))
                        if len(cargs) > 1:
                            p1 = cargs[1].split()[-1]
                            sampler_params.add(param_map.get(p1, p1))
                elif '@air.read_texture_' in t or '@air.get_width_' in t or '@air.get_height_' in t or '@air.get_depth_' in t:
                    m_c = re.search(r'\((.*)\)', t)
                    if m_c:
                        cargs = split_top_level(m_c.group(1), ',')
                        if cargs:
                            p0 = cargs[0].split()[-1]
                            tex_params.add(param_map.get(p0, p0))
                elif '@air.write_texture_' in t:
                    m_c = re.search(r'\((.*)\)', t)
                    if m_c:
                        cargs = split_top_level(m_c.group(1), ',')
                        if cargs:
                            p0 = cargs[0].split()[-1]
                            orig = param_map.get(p0, p0)
                            tex_params.add(orig)
                            tex_write_params.add(orig)
                elif inst.opcode == 'call' and all_functions:
                    mc = re.search(r'@(?:"([^"]+)"|([A-Za-z0-9_.$]+))\s*\((.*)\)', t)
                    if mc:
                        cname = _decode_llvm_escaped_name(mc.group(1) or mc.group(2))
                        callee_fn = all_functions.get(cname)
                        if callee_fn and not callee_fn.is_declaration:
                            cargs = split_top_level(mc.group(3), ',') if mc.group(3).strip() else []
                            sub_map = {}
                            for pidx, cp in enumerate(callee_fn.params):
                                if pidx < len(cargs):
                                    av = cargs[pidx].split()[-1]
                                    sub_map[cp.name] = param_map.get(av, av)
                            _scan_fn(callee_fn, sub_map, depth + 1)

    _scan_fn(fn, {p.name: p.name for p in fn.params})

    # Visible / stitchable functions translate cleanly to Fragment (supporting Location IO + implicit derivatives)
    inferred_stage = 'fragment'
    inputs: list[AIRInputBinding] = []
    buf_idx = 0
    tex_idx = 0
    loc_idx = 0

    for p in fn.params:
        p_low = p.type_str.lower()
        if p.name in sampler_params or 'sampler' in p_low:
            inputs.append(AIRInputBinding(param_index=p.index, kind='sampler', location_index=0, arg_name=f'samp_{p.index}'))
        elif p.name in tex_params or 'texture' in p_low or 'depth2d' in p_low or 'depthcube' in p_low:
            acc = 'write' if p.name in tex_write_params else 'sample'
            inputs.append(AIRInputBinding(param_index=p.index, kind='texture', location_index=tex_idx, access=acc, arg_type_name=p.type_str, arg_name=f'tex_{tex_idx}'))
            tex_idx += 1
        elif p.type_str.startswith('ptr'):
            addr_m = re.search(r'addrspace\((\d+)\)', p.type_str)
            aspace = int(addr_m.group(1)) if addr_m else 1
            if aspace == 3:
                inputs.append(AIRInputBinding(param_index=p.index, kind='threadgroup', location_index=buf_idx, address_space=3, access='read_write', arg_name=f'tg_{buf_idx}'))
            else:
                ro = 'readonly' in p.attrs or aspace == 2
                inputs.append(AIRInputBinding(param_index=p.index, kind='buffer', location_index=buf_idx, address_space=aspace, access='read' if ro else 'read_write', arg_name=f'buf_{buf_idx}'))
            buf_idx += 1
        else:
            inputs.append(AIRInputBinding(param_index=p.index, kind='fragment_input', location_index=loc_idx, arg_name=f'in_{loc_idx}'))
            loc_idx += 1

    outputs: list[AIROutputBinding] = []
    if fn.return_type.strip() != 'void':
        outputs.append(AIROutputBinding(kind='render_target', type_name='float4', name='out0', index=0))

    return AIREntryPoint(
        name=fn.name,
        stage=inferred_stage,
        outputs=outputs,
        inputs=inputs,
        workgroup_size=(64, 1, 1),
    )


def parse_air_ir(llvm_ir: str) -> AIRModule:
    """Parse disassembled AIR LLVM-IR text into a structured `AIRModule`."""
    source_filename = ''
    datalayout = ''
    triple = ''
    structs: dict[str, tuple[list[str], bool]] = {}
    sampler_globals: list[str] = []
    threadgroup_globals: dict[str, str] = {}
    module_globals: dict[str, tuple[int, str, str]] = {}
    named_md: dict[str, list[Any]] = {}
    numbered_md: dict[int, Any] = {}
    functions: dict[str, AIRFunction] = {}
    static_init_functions: list[str] = []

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

        # Support C++ colons/templates in quoted struct names + packed `<{ ... }>` + `opaque`
        m_struct = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s*=\s*type\s+(<\{.*?\}>|\{.*\}|opaque)\s*$', stripped)
        if m_struct:
            sname = '%' + _decode_llvm_escaped_name(m_struct.group(1)[1:].replace('"', ''))
            body = m_struct.group(2)
            if body == 'opaque':
                structs[sname] = (['i32'], False)
            else:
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

        # Module-level globals (`@__metal_implicit_fc_pred_0 = internal addrspace(2) global i8 0, align 1`, `@tg = ... addrspace(3) global ...`)
        if stripped.startswith('@') and '=' in stripped and not stripped.startswith(('@llvm.global_ctors', '@llvm.compiler.used')):
            g_lhs, g_rhs = stripped.split('=', 1)
            raw_gname = g_lhs.strip()
            if raw_gname.startswith('@"') and raw_gname.endswith('"'):
                g_name = '@' + _decode_llvm_escaped_name(raw_gname[2:-1])
            else:
                g_name = '@' + _decode_llvm_escaped_name(raw_gname[1:])
            aspace_m = re.search(r'addrspace\((\d+)\)', g_rhs)
            aspace = int(aspace_m.group(1)) if aspace_m else 0
            # Strip trailing `, section "..."`, `, align N`, `, !dbg ...`
            rhs_parts = split_top_level(_strip_ir_comment(g_rhs), ',')
            decl_main = rhs_parts[0] if rhs_parts else g_rhs
            m_glob = re.search(r'\b(?:global|constant)\s+(.+)$', decl_main)
            if m_glob:
                ty_and_val = m_glob.group(1).strip()
                if aspace == 3:
                    m_tg = re.match(r'^(.+?)\s+(?:undef|poison|zeroinitializer)\s*$', ty_and_val)
                    if m_tg:
                        threadgroup_globals[g_name] = m_tg.group(1).strip()
                module_globals[g_name] = (aspace, ty_and_val, decl_main)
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
            fn_name, ret_ty, params, is_int, is_sinit = _parse_function_header(stripped)
            functions[fn_name] = AIRFunction(
                name=fn_name,
                return_type=ret_ty,
                params=params,
                blocks=[],
                is_declaration=True,
                is_internal=is_int,
                is_static_init=is_sinit,
            )
            idx += 1
            continue

        if stripped.startswith('define '):
            fn_name, ret_ty, params, is_int, is_sinit = _parse_function_header(stripped)
            if is_sinit:
                static_init_functions.append(fn_name)
            blocks: list[AIRBasicBlock] = []
            default_entry_label = str(len(params)) if all(p.name == f'%{p.index}' for p in params) else 'entry'
            current_block: AIRBasicBlock | None = None
            idx += 1
            while idx < n:
                bline = lines[idx]
                bstripped = _strip_ir_comment(bline)
                idx += 1
                if not bstripped:
                    continue
                if bstripped == '}':
                    break

                # Explicit block label (`entry:` or `23:` or `"bb.1":`)
                m_lbl = re.match(r'^(?:"([^"]+)"|([A-Za-z0-9_.$:-]+)):$', bstripped)
                if m_lbl and not bline.startswith('  '):
                    lbl = _decode_llvm_escaped_name(m_lbl.group(1) or m_lbl.group(2))
                    current_block = AIRBasicBlock(label=lbl)
                    blocks.append(current_block)
                    continue
                if m_lbl and '=' not in bstripped and not bstripped.startswith(('ret', 'br', 'unreachable', 'switch')):
                    lbl = _decode_llvm_escaped_name(m_lbl.group(1) or m_lbl.group(2))
                    current_block = AIRBasicBlock(label=lbl)
                    blocks.append(current_block)
                    continue

                # Concatenate multi-line instructions (such as `switch ... [ ... ]`)
                combined = bstripped
                brack_balance = combined.count('[') - combined.count(']')
                while brack_balance > 0 and idx < n:
                    nxt = _strip_ir_comment(lines[idx])
                    idx += 1
                    if nxt:
                        combined = f'{combined} {nxt}'
                        brack_balance += nxt.count('[') - nxt.count(']')

                inst_clean = _strip_ir_comment_and_trailing_metadata(combined)
                if not inst_clean:
                    continue
                if current_block is None:
                    current_block = AIRBasicBlock(label=default_entry_label)
                    blocks.append(current_block)

                m_assign = re.match(r'^(%(?:"[^"]+"|[A-Za-z0-9_.$:-]+))\s*=\s*(.+)$', inst_clean)
                if m_assign:
                    res_ssa = '%' + _decode_llvm_escaped_name(m_assign.group(1)[1:].replace('"', ''))
                    rhs = m_assign.group(2).strip()
                else:
                    res_ssa = None
                    rhs = inst_clean
                rhs_norm = re.sub(r'^(?:tail|musttail|notail)\s+call\b', 'call', rhs)
                op_tok = rhs_norm.split(None, 1)[0]
                current_block.instructions.append(
                    AIRInstruction(opcode=op_tok, result=res_ssa, raw=combined, text=rhs_norm)
                )
            functions[fn_name] = AIRFunction(
                name=fn_name,
                return_type=ret_ty,
                params=params,
                blocks=blocks,
                is_declaration=False,
                is_internal=is_int,
                is_static_init=is_sinit,
            )
            continue

        idx += 1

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

    default_wg = (64, 1, 1)
    wg_raw = _resolve_md(named_md.get('air.max_work_group_size', []), numbered_md)
    if isinstance(wg_raw, list) and wg_raw and isinstance(wg_raw[0], list) and len(wg_raw[0]) >= 3:
        w0 = wg_raw[0]
        if all(isinstance(x, int) for x in w0[:3]):
            default_wg = (max(1, int(w0[0])), max(1, int(w0[1])), max(1, int(w0[2])))

    function_constants: dict[str, tuple[int, str, bool]] = {}
    fc_raw = _resolve_md(named_md.get('air.function_constants', []), numbered_md)
    if isinstance(fc_raw, list):
        for fc_node in fc_raw:
            if isinstance(fc_node, list) and len(fc_node) >= 4:
                sym = fc_node[0]
                if isinstance(sym, tuple) and len(sym) == 2 and sym[0] == 'symbol':
                    g_key = '@' + sym[1]
                    fc_ty = str(fc_node[1])
                    fc_idx = int(fc_node[3]) if isinstance(fc_node[3], int) else 0
                    fc_req = bool(fc_node[4]) if len(fc_node) > 4 else False
                    function_constants[g_key] = (fc_idx, fc_ty, fc_req)

    entry_points: list[AIREntryPoint] = []
    seen_ep_names: set[str] = set()
    for md_key, stage_name in (
        ('air.vertex', 'vertex'),
        ('air.fragment', 'fragment'),
        ('air.kernel', 'compute'),
        ('air.visible', 'fragment'),
    ):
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
                ep_name = _decode_llvm_escaped_name(str(sym).lstrip('@').strip('"'))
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
            seen_ep_names.add(ep_name)

    # Also discover visible / stitchable / library functions lacking `!air.*` lists
    for fn_name, fn_obj in functions.items():
        if fn_obj.is_declaration or fn_obj.is_internal or fn_obj.is_static_init or fn_name in seen_ep_names:
            continue
        if fn_name.startswith(('llvm.', 'air.', '_ZN5metal22_stitching_traits_impl', '_GLOBAL__sub_I_')):
            continue
        entry_points.append(_synthesize_entry_point_from_function(fn_obj, functions))
        seen_ep_names.add(fn_name)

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
        threadgroup_globals=threadgroup_globals,
        module_globals=module_globals,
        function_constants=function_constants,
        static_init_functions=static_init_functions,
    )


def parse_air_module(
    source: bytes | str | Path,
    *,
    stage: str | None = None,
    entry_name: str | None = None,
) -> AIRModule:
    """Parse an `.metallib`, `.air`/`.bc` bitcode file/bytes, or `.ll` AIR LLVM-IR text."""
    if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source and Path(source).exists()):
        raw = Path(source).read_bytes()
    elif isinstance(source, (bytes, bytearray, memoryview)):
        raw = bytes(source)
    elif isinstance(source, str):
        return parse_air_ir(source)
    else:
        raise TypeError(f'Unsupported AIR module source: {type(source)!r}')

    raw_unwrapped = _unwrap_fat_metallib_if_needed(raw)
    if raw_unwrapped[:4] == MTLB_MAGIC:
        archive = parse_metallib(raw_unwrapped)
        selected = archive.get_entry(name=entry_name, stage=stage)
        ir_text = disassemble_air_bitcode(selected.bitcode)
        return parse_air_ir(ir_text)

    if raw_unwrapped[:4] in (DARWIN_BITCODE_WRAPPER_MAGIC, LLVM_BITCODE_MAGIC) or (raw_unwrapped and raw_unwrapped[0] == 0xCA):
        ir_text = disassemble_air_bitcode(raw_unwrapped)
        return parse_air_ir(ir_text)

    return parse_air_ir(raw_unwrapped.decode('utf-8'))
