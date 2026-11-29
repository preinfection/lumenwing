"""Persistent ARM64 -> x86-64 TCG translation cache (Rosetta 2 oahd-style).

Opt-in via LUMENWING_TC_CACHE=1. Translated basic blocks produced by Unicorn's TCG
are persisted per Mach-O / dyld_shared_cache UUID as memory-mapped .mctc files
under C:\\Users\\ekfb2\\.macrun-tc\\ (/mnt/c/Users/ekfb2/.macrun-tc on WSL).

Cache key:   (binary UUID, binary offset, Unicorn version + CPU feature hash)
Cache value: canonical x86-64 host code + SLEB128 PC-restore search table +
             relocation records (uc ptr, libunicorn helper pool, epilogue/ret) +
             TB direct-jump reset offsets.
"""
from __future__ import annotations

import ctypes
import hashlib
import mmap
import os
import struct
import threading
import zlib
from pathlib import Path

ENV_FLAG = 'LUMENWING_TC_CACHE'
ENV_DIR = 'LUMENWING_TC_DIR'
DEFAULT_WINDOWS_DIR = r'C:\Users\ekfb2\.macrun-tc'
DEFAULT_WSL_DIR = '/mnt/c/Users/ekfb2/.macrun-tc'
ISOLATED_UNICORN_LIB = '/var/tmp/macrun-unicorn-tc/lib'

MAGIC = b'MCTC0001'
LC_UUID = 0x1B

HEADER_FMT = '<8s16s32sQQQQQIII20s'
HEADER_PREFIX_FMT = '<8s16s32sQQQQQII'
HEADER_SIZE = struct.calcsize(HEADER_FMT)
assert HEADER_SIZE == 128

ENTRY_FMT = '<QQQIIIIHHHH4HQ'
ENTRY_SIZE = struct.calcsize(ENTRY_FMT)
assert ENTRY_SIZE == 64

RELOC_FMT = '<IHHQ'
RELOC_SIZE = struct.calcsize(RELOC_FMT)
assert RELOC_SIZE == 16

EXPORT_HDR_FMT = '<QQ'
EXPORT_HDR_SIZE = struct.calcsize(EXPORT_HDR_FMT)
assert EXPORT_HDR_SIZE == 16


class _PyBuffer(ctypes.Structure):
    _fields_ = [
        ('buf', ctypes.c_void_p),
        ('obj', ctypes.py_object),
        ('len', ctypes.c_ssize_t),
        ('itemsize', ctypes.c_ssize_t),
        ('readonly', ctypes.c_int),
        ('ndim', ctypes.c_int),
        ('format', ctypes.c_char_p),
        ('shape', ctypes.POINTER(ctypes.c_ssize_t)),
        ('strides', ctypes.POINTER(ctypes.c_ssize_t)),
        ('suboffsets', ctypes.POINTER(ctypes.c_ssize_t)),
        ('internal', ctypes.c_void_p),
    ]


_get_buffer = ctypes.pythonapi.PyObject_GetBuffer
_get_buffer.argtypes = [ctypes.py_object, ctypes.POINTER(_PyBuffer), ctypes.c_int]
_get_buffer.restype = ctypes.c_int

_release_buffer = ctypes.pythonapi.PyBuffer_Release
_release_buffer.argtypes = [ctypes.POINTER(_PyBuffer)]
_release_buffer.restype = None


def enabled() -> bool:
    return os.environ.get(ENV_FLAG) == '1'


def default_cache_dir() -> Path:
    override = os.environ.get(ENV_DIR)
    if override:
        return Path(override)
    if os.name == 'nt':
        return Path(DEFAULT_WINDOWS_DIR)
    wsl_parent = Path('/mnt/c/Users/ekfb2')
    if wsl_parent.exists():
        return Path(DEFAULT_WSL_DIR)
    return Path.home() / '.macrun-tc'


def _lib_has_tc_hooks(folder: str) -> bool:
    if not folder:
        return False
    candidate = Path(folder) / 'libunicorn.so.2'
    if not candidate.is_file():
        candidate = Path(folder) / 'libunicorn.so'
    if not candidate.is_file():
        return False
    try:
        lib = ctypes.CDLL(str(candidate))
        return hasattr(lib, 'uc_macrun_tc_register_region')
    except OSError:
        return False


def prepare_environment() -> Path:
    """Ensure the cache directory exists and point LIBUNICORN_PATH to the TC-capable Unicorn build before import."""
    cache_dir = default_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    current = os.environ.get('LIBUNICORN_PATH', '')
    if not _lib_has_tc_hooks(current) and _lib_has_tc_hooks(ISOLATED_UNICORN_LIB):
        os.environ['LIBUNICORN_PATH'] = ISOLATED_UNICORN_LIB
    return cache_dir


def extract_macho_uuid(slice_bytes: bytes | memoryview) -> tuple[bytes, str]:
    """Return (16-byte UUID, source) from an ARM64 Mach-O slice, or a deterministic SHA-256 content fallback."""
    view = memoryview(slice_bytes)
    if len(view) >= 32 and bytes(view[:4]) == b'\xcf\xfa\xed\xfe':
        ncmds, sizeofcmds = struct.unpack_from('<II', view, 16)
        end = min(len(view), 32 + sizeofcmds)
        offset = 32
        for _ in range(ncmds):
            if offset + 8 > end:
                break
            cmd, cmdsize = struct.unpack_from('<II', view, offset)
            if cmdsize < 8 or offset + cmdsize > end:
                break
            if cmd == LC_UUID and cmdsize >= 24:
                raw_uuid = bytes(view[offset + 8:offset + 24])
                if any(raw_uuid):
                    return raw_uuid, 'LC_UUID'
            offset += cmdsize
    digest = hashlib.sha256(b'macrun-macho-no-uuid:' + bytes(view)).digest()[:16]
    return digest, 'sha256-fallback'


def extract_shared_cache_uuid(cache) -> tuple[bytes, str]:
    """Return (16-byte UUID, source) from dyld_cache_header.uuid (offset 88)."""
    raw_uuid = bytes(cache.read(cache.base + 88, 16))
    if any(raw_uuid):
        return raw_uuid, 'dyld_cache_header.uuid'
    digest = hashlib.sha256(b'macrun-dyld-cache-no-uuid:' + bytes(cache.read(cache.base, 4096))).digest()[:16]
    return digest, 'sha256-fallback'


class _MappedCacheFile:
    """Holds a read-only mmap and its pinned zero-copy buffer pointer for the lifetime of a Uc instance."""

    def __init__(self, path: Path):
        self.path = path
        self.file = path.open('rb')
        try:
            if hasattr(mmap, 'MAP_PRIVATE') and hasattr(mmap, 'PROT_READ'):
                self.mm = mmap.mmap(self.file.fileno(), 0, flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ)
            else:
                self.mm = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        except Exception:
            self.file.close()
            raise
        self._pybuf = _PyBuffer()
        if _get_buffer(self.mm, ctypes.byref(self._pybuf), 0) != 0:
            self.mm.close()
            self.file.close()
            raise RuntimeError(f'PyObject_GetBuffer failed for {path}')
        self._closed = False

    @property
    def address(self) -> int:
        return int(self._pybuf.buf)

    @property
    def size(self) -> int:
        return int(self._pybuf.len)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        _release_buffer(ctypes.byref(self._pybuf))
        self.mm.close()
        self.file.close()


def _bind_uclib():
    import unicorn.unicorn_py3.unicorn as binding
    lib = binding.uclib
    if not hasattr(lib, 'uc_macrun_tc_register_region'):
        return None
    if not getattr(lib, '_macrun_tc_typed', False):
        lib.uc_macrun_tc_enable.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.uc_macrun_tc_enable.restype = ctypes.c_int

        lib.uc_macrun_tc_version_hash.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8)]
        lib.uc_macrun_tc_version_hash.restype = ctypes.c_int

        lib.uc_macrun_tc_register_region.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        lib.uc_macrun_tc_register_region.restype = ctypes.c_int

        lib.uc_macrun_tc_export_range.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        lib.uc_macrun_tc_export_range.restype = ctypes.c_ssize_t

        lib.uc_macrun_tc_get_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
        lib.uc_macrun_tc_get_stats.restype = ctypes.c_int

        lib._macrun_tc_typed = True
    return lib


def _align8(n: int) -> int:
    return (n + 7) & ~7


def _unpack_blocks_from_section(entries_mv: memoryview, blob_mv: memoryview, count: int) -> dict[tuple, tuple[tuple, bytes]]:
    """Unpack (entry_key -> (entry_fields_without_blob_off, raw_reloc_code_search)) for merging."""
    out: dict[tuple, tuple[tuple, bytes]] = {}
    blob_len = len(blob_mv)
    for i in range(count):
        fields = struct.unpack_from(ENTRY_FMT, entries_mv, i * ENTRY_SIZE)
        (
            bin_off,
            cs_base,
            blob_rel_off,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        ) = fields
        item_len = reloc_count * RELOC_SIZE + code_size + search_size
        if blob_rel_off + item_len > blob_len:
            continue
        key = (bin_off, flags, cflags, cs_base)
        meta = (
            bin_off,
            cs_base,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        )
        out[key] = (meta, bytes(blob_mv[blob_rel_off:blob_rel_off + item_len]))
    return out


def _pack_merged_blocks(blocks: dict[tuple, tuple[tuple, bytes]]) -> tuple[int, bytearray]:
    """Pack sorted blocks into contiguous (entries + 8B-aligned blob) bytearray."""
    keys = sorted(blocks.keys())
    count = len(keys)
    entries_buf = bytearray(count * ENTRY_SIZE)
    blob_parts = bytearray()
    for idx, key in enumerate(keys):
        meta, raw_item = blocks[key]
        (
            bin_off,
            cs_base,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        ) = meta
        blob_rel_off = len(blob_parts)
        struct.pack_into(
            ENTRY_FMT,
            entries_buf,
            idx * ENTRY_SIZE,
            bin_off,
            cs_base,
            blob_rel_off,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        )
        blob_parts.extend(raw_item)
        pad = _align8(len(blob_parts)) - len(blob_parts)
        if pad:
            blob_parts.extend(b'\x00' * pad)
    return count, entries_buf + blob_parts


def _entry_key_at(entries_mv: memoryview, idx: int) -> tuple[int, int, int, int]:
    off = idx * ENTRY_SIZE
    bin_off, cs_base = struct.unpack_from('<QQ', entries_mv, off)
    flags, cflags = struct.unpack_from('<II', entries_mv, off + 24)
    return (bin_off, flags, cflags, cs_base)


def _fast_append_merge(
    prior_mm_view: memoryview,
    prior_count: int,
    new_blocks: dict[tuple, tuple[tuple, bytes]],
) -> tuple[int, bytearray | None]:
    """Splice newly recorded blocks into an already-sorted mmap'd MCTC0001 payload in O(K log N) without unpacking existing entries."""
    if not new_blocks:
        return prior_count, None
    prior_entries_end = HEADER_SIZE + prior_count * ENTRY_SIZE
    prior_entries = prior_mm_view[HEADER_SIZE:prior_entries_end]
    prior_blob = prior_mm_view[prior_entries_end:]
    prior_blob_len = len(prior_blob)
    prior_blob_pad = _align8(prior_blob_len) - prior_blob_len
    base_blob_off = prior_blob_len + prior_blob_pad

    insertions: list[tuple[int, tuple, bytes]] = []
    lo_hint = 0
    for key in sorted(new_blocks.keys()):
        lo, hi = lo_hint, prior_count
        while lo < hi:
            mid = (lo + hi) >> 1
            if _entry_key_at(prior_entries, mid) < key:
                lo = mid + 1
            else:
                hi = mid
        lo_hint = lo
        if lo < prior_count and _entry_key_at(prior_entries, lo) == key:
            continue
        meta, raw_item = new_blocks[key]
        insertions.append((lo, meta, raw_item))

    if not insertions:
        return prior_count, None

    entries_out = bytearray()
    new_blob_tail = bytearray()
    prev_idx = 0
    single_entry = bytearray(ENTRY_SIZE)

    for ins_idx, meta, raw_item in insertions:
        if ins_idx > prev_idx:
            entries_out.extend(prior_entries[prev_idx * ENTRY_SIZE:ins_idx * ENTRY_SIZE])
            prev_idx = ins_idx
        (
            bin_off,
            cs_base,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        ) = meta
        blob_rel_off = base_blob_off + len(new_blob_tail)
        struct.pack_into(
            ENTRY_FMT,
            single_entry,
            0,
            bin_off,
            cs_base,
            blob_rel_off,
            flags,
            cflags,
            code_size,
            search_size,
            guest_size,
            icount,
            reloc_count,
            pad0,
            jr0,
            jr1,
            ji0,
            ji1,
            reserved,
        )
        entries_out.extend(single_entry)
        new_blob_tail.extend(raw_item)
        pad = _align8(len(new_blob_tail)) - len(new_blob_tail)
        if pad:
            new_blob_tail.extend(b'\x00' * pad)

    if prev_idx < prior_count:
        entries_out.extend(prior_entries[prev_idx * ENTRY_SIZE:prior_count * ENTRY_SIZE])

    merged_count = prior_count + len(insertions)
    merged_payload = bytearray(len(entries_out) + base_blob_off + len(new_blob_tail))
    pos = len(entries_out)
    merged_payload[:pos] = entries_out
    merged_payload[pos:pos + prior_blob_len] = prior_blob
    merged_payload[pos + base_blob_off:] = new_blob_tail
    return merged_count, merged_payload


def build_mctc_bytes(
    uuid_bytes: bytes,
    unicorn_hash: bytes,
    image_base: int,
    cpu_model: int,
    block_count: int,
    payload: bytes | bytearray | memoryview,
) -> bytes:
    """Serialize a complete MCTC0001 file with header and payload CRC32s."""
    entries_offset = HEADER_SIZE
    blob_offset = HEADER_SIZE + block_count * ENTRY_SIZE
    file_size = HEADER_SIZE + len(payload)
    payload_crc32 = zlib.crc32(payload) & 0xFFFFFFFF
    prefix = struct.pack(
        HEADER_PREFIX_FMT,
        MAGIC,
        uuid_bytes,
        unicorn_hash,
        image_base,
        block_count,
        entries_offset,
        blob_offset,
        file_size,
        cpu_model & 0xFFFFFFFF,
        payload_crc32,
    )
    header_crc32 = zlib.crc32(prefix) & 0xFFFFFFFF
    header = prefix + struct.pack('<I20s', header_crc32, b'\x00' * 20)
    assert len(header) == HEADER_SIZE
    return header + bytes(payload)


class TranslationCache:
    """Owns per-binary .mctc mmaps and flushes newly translated blocks on exit."""

    def __init__(self, machine, cache_dir: Path | str | None = None, record: bool = True):
        self.machine = machine
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.lib = _bind_uclib()
        self.active = self.lib is not None
        self.record = bool(record)
        self._closed = False
        self._flushed = False
        self._targets: dict[str, dict] = {}
        self._mmaps: dict[str, _MappedCacheFile] = {}
        self.rejected_files: dict[str, str] = {}
        self.loaded_files: dict[str, dict] = {}
        self.saved_files: dict[str, dict] = {}
        self.unicorn_hash = b'\x00' * 32
        self.cpu_model = 0

        if self.active:
            rc = self.lib.uc_macrun_tc_enable(self.machine._uch, 1 if self.record else 0)
            if rc != 0:
                self.active = False
            else:
                buf = (ctypes.c_uint8 * 32)()
                if self.lib.uc_macrun_tc_version_hash(self.machine._uch, buf) == 0:
                    self.unicorn_hash = bytes(buf)
                else:
                    self.active = False

    def set_cpu_model(self, cpu_model: int) -> None:
        self.cpu_model = int(cpu_model) & 0xFFFFFFFF
        if self.active:
            buf = (ctypes.c_uint8 * 32)()
            if self.lib.uc_macrun_tc_version_hash(self.machine._uch, buf) == 0:
                self.unicorn_hash = bytes(buf)

    def cache_file_for_uuid(self, uuid_bytes: bytes) -> Path:
        return self.cache_dir / f'{uuid_bytes.hex()}.mctc'

    def _try_open_valid_mctc(self, uuid_bytes: bytes, image_base: int) -> _MappedCacheFile | None:
        uuid_hex = uuid_bytes.hex()
        if uuid_hex in self._mmaps:
            return self._mmaps[uuid_hex]
        path = self.cache_file_for_uuid(uuid_bytes)
        if not path.is_file():
            return None
        try:
            mapped = _MappedCacheFile(path)
        except OSError as exc:
            self.rejected_files[uuid_hex] = f'open-error: {exc}'
            return None

        reason = self._validate_mapped(mapped, uuid_bytes, image_base)
        if reason is not None:
            self.rejected_files[uuid_hex] = reason
            mapped.close()
            return None

        self._mmaps[uuid_hex] = mapped
        return mapped

    def _validate_mapped(self, mapped: _MappedCacheFile, expected_uuid: bytes, expected_base: int) -> str | None:
        mm = mapped.mm
        size = mapped.size
        if size < HEADER_SIZE:
            return 'truncated-header'
        hdr_bytes = mm[:HEADER_SIZE]
        (
            magic,
            file_uuid,
            u_hash,
            img_base,
            block_count,
            entries_off,
            blob_off,
            file_size,
            cpu_model,
            payload_crc,
            header_crc,
            _reserved,
        ) = struct.unpack(HEADER_FMT, hdr_bytes)
        if magic != MAGIC:
            return 'bad-magic'
        calc_hdr_crc = zlib.crc32(hdr_bytes[:104]) & 0xFFFFFFFF
        if calc_hdr_crc != header_crc:
            return 'header-crc-mismatch'
        if file_size != size or entries_off != HEADER_SIZE:
            return 'size-mismatch'
        expected_blob_off = HEADER_SIZE + block_count * ENTRY_SIZE
        if blob_off != expected_blob_off or blob_off > file_size:
            return 'bad-offsets'
        if file_uuid != expected_uuid:
            return 'uuid-mismatch'
        if u_hash != self.unicorn_hash:
            return 'unicorn-version-mismatch'
        if cpu_model != (self.cpu_model & 0xFFFFFFFF):
            return 'cpu-model-mismatch'
        if img_base != (expected_base & 0xFFFFFFFFFFFFFFFF):
            return 'image-base-mismatch'
        # Sequential CRC32 scan validates integrity and prefetches the mmap into OS page cache.
        view = memoryview(mm)
        try:
            calc_payload_crc = zlib.crc32(view[HEADER_SIZE:file_size]) & 0xFFFFFFFF
        finally:
            view.release()
        if calc_payload_crc != payload_crc:
            return 'payload-crc-mismatch'
        self.loaded_files[expected_uuid.hex()] = dict(
            path=str(mapped.path),
            blockCount=block_count,
            fileBytes=file_size,
            imageBase=hex(img_base),
        )
        return None

    def register_binary(
        self,
        uuid_bytes: bytes,
        image_base: int,
        exec_ranges: list[tuple[int, int]],
        label: str = '',
        uuid_source: str = 'LC_UUID',
    ) -> bool:
        """Register executable guest VA ranges for a Mach-O or dyld_shared_cache UUID."""
        if not self.active or self._closed:
            return False
        if len(uuid_bytes) != 16:
            raise ValueError('Binary UUID must be 16 bytes')
        clean_ranges = [(int(s), int(e)) for s, e in exec_ranges if int(e) > int(s)]
        if not clean_ranges:
            return False
        uuid_hex = uuid_bytes.hex()
        entry = self._targets.get(uuid_hex)
        if entry is None:
            entry = dict(
                uuid=uuid_bytes,
                uuidSource=uuid_source,
                label=label,
                imageBase=int(image_base) & 0xFFFFFFFFFFFFFFFF,
                ranges=[],
            )
            self._targets[uuid_hex] = entry
        for r in clean_ranges:
            if r not in entry['ranges']:
                entry['ranges'].append(r)

        mapped = self._try_open_valid_mctc(uuid_bytes, entry['imageBase'])
        if mapped is None:
            return False

        ok = True
        for start, end in clean_ranges:
            rc = self.lib.uc_macrun_tc_register_region(
                self.machine._uch,
                start,
                end,
                entry['imageBase'],
                mapped.address,
                mapped.size,
            )
            if rc != 0:
                self.rejected_files[uuid_hex] = f'c-register-rc-{rc}'
                ok = False
                break
        return ok

    def register_macho_image(self, image) -> bool:
        """Register an arm64_dyld.Image instance."""
        if not self.active or self._closed:
            return False
        uuid_bytes = getattr(image, 'uuid', None)
        uuid_source = getattr(image, 'uuid_source', 'LC_UUID')
        if uuid_bytes is None:
            uuid_bytes, uuid_source = extract_macho_uuid(image.data)
            image.uuid = uuid_bytes
            image.uuid_source = uuid_source
        base_segs = [vm for vm, size, off, length, prot in image.segments if off == 0 and prot]
        if not base_segs:
            return False
        image_base = min(base_segs) + image.slide
        exec_ranges = [
            (vm + image.slide, vm + image.slide + size)
            for vm, size, off, length, prot in image.segments
            if (prot & 4) and size > 0
        ]
        return self.register_binary(
            uuid_bytes,
            image_base,
            exec_ranges,
            label=str(image.path),
            uuid_source=uuid_source,
        )

    def register_shared_cache(self, cache) -> bool:
        """Register executable span of a dyld_shared_cache under its single header UUID."""
        if not self.active or self._closed or cache is None:
            return False
        uuid_bytes, uuid_source = extract_shared_cache_uuid(cache)
        exec_starts = [m.address for m in cache.mappings if (m.protection & 4) and m.size > 0]
        exec_ends = [m.address + m.size for m in cache.mappings if (m.protection & 4) and m.size > 0]
        exec_ranges = [(min(exec_starts), max(exec_ends))] if exec_starts else []
        return self.register_binary(
            uuid_bytes,
            cache.base,
            exec_ranges,
            label=str(cache.path),
            uuid_source=uuid_source,
        )

    def _export_single_range(self, start: int, end: int, image_base: int) -> tuple[int, bytearray]:
        needed = self.lib.uc_macrun_tc_export_range(self.machine._uch, start, end, image_base, None, 0)
        if needed < EXPORT_HDR_SIZE:
            return 0, bytearray()
        buf = (ctypes.c_uint8 * needed)()
        written = self.lib.uc_macrun_tc_export_range(
            self.machine._uch,
            start,
            end,
            image_base,
            ctypes.cast(buf, ctypes.c_void_p),
            needed,
        )
        if written < EXPORT_HDR_SIZE:
            return 0, bytearray()
        raw = bytearray(buf)
        block_count, _blob_size = struct.unpack_from(EXPORT_HDR_FMT, raw, 0)
        if block_count == 0:
            return 0, bytearray()
        return block_count, raw[EXPORT_HDR_SIZE:written]

    def stats(self) -> dict:
        raw = (ctypes.c_uint64 * 10)()
        if self.active and not self._closed:
            self.lib.uc_macrun_tc_get_stats(self.machine._uch, raw)
        return dict(
            active=self.active,
            cacheDir=str(self.cache_dir),
            unicornHash=self.unicorn_hash.hex(),
            hits=int(raw[0]),
            misses=int(raw[1]),
            recorded=int(raw[2]),
            uncacheable=int(raw[3]),
            registeredRegions=int(raw[4]),
            relocationsApplied=int(raw[5]),
            codeBytesLoaded=int(raw[6]),
            codeBytesRecorded=int(raw[7]),
            warmInstantiationMs=round(int(raw[8]) / 1_000_000.0, 3),
            coldTranslationMs=round(int(raw[9]) / 1_000_000.0, 3),
            loadedFiles=dict(self.loaded_files),
            savedFiles=dict(self.saved_files),
            rejectedFiles=dict(self.rejected_files),
        )

    def close(self, flush: bool = True) -> dict:
        """Snapshot stats, optionally flush newly recorded blocks to disk, and release mmaps.

        Note: mmaps are closed BEFORE atomic os.replace so Windows NTFS / WSL drvfs
        never raises EACCES due to an open mapped section on the target .mctc file.
        """
        final_stats = self.stats()
        if self._closed:
            return final_stats

        pending_writes: list[tuple[str, Path, bytes, int, str]] = []
        if flush and self.active and self.record and not self._flushed:
            self._flushed = True
            for uuid_hex, target in self._targets.items():
                ranges = target['ranges']
                image_base = target['imageBase']
                uuid_bytes = target['uuid']

                exported_chunks: list[tuple[int, bytearray]] = []
                total_new = 0
                for start, end in ranges:
                    cnt, payload = self._export_single_range(start, end, image_base)
                    if cnt > 0:
                        exported_chunks.append((cnt, payload))
                        total_new += cnt

                if total_new == 0:
                    continue

                prior_mapped = self._mmaps.get(uuid_hex)
                if prior_mapped is None and len(exported_chunks) == 1:
                    # Fast path: single-range cold write already sorted & 8B-aligned by C.
                    merged_count, merged_payload = exported_chunks[0]
                elif prior_mapped is not None:
                    new_blocks: dict[tuple, tuple[tuple, bytes]] = {}
                    for cnt, chunk_payload in exported_chunks:
                        mv = memoryview(chunk_payload)
                        try:
                            entries_end = cnt * ENTRY_SIZE
                            new_blocks.update(
                                _unpack_blocks_from_section(
                                    mv[:entries_end],
                                    mv[entries_end:],
                                    cnt,
                                )
                            )
                        finally:
                            mv.release()
                    mm_view = memoryview(prior_mapped.mm)
                    try:
                        prior_count = struct.unpack_from('<Q', mm_view, 64)[0]
                        merged_count, merged_payload = _fast_append_merge(mm_view, prior_count, new_blocks)
                    finally:
                        mm_view.release()
                    if merged_payload is None:
                        continue
                else:
                    merged_blocks: dict[tuple, tuple[tuple, bytes]] = {}
                    for cnt, chunk_payload in exported_chunks:
                        mv = memoryview(chunk_payload)
                        try:
                            entries_end = cnt * ENTRY_SIZE
                            merged_blocks.update(
                                _unpack_blocks_from_section(
                                    mv[:entries_end],
                                    mv[entries_end:],
                                    cnt,
                                )
                            )
                        finally:
                            mv.release()
                    merged_count, merged_payload = _pack_merged_blocks(merged_blocks)

                if merged_count == 0:
                    continue
                prior_count_val = self.loaded_files.get(uuid_hex, {}).get('blockCount', 0)
                if prior_mapped is not None and merged_count == prior_count_val:
                    continue

                file_bytes = build_mctc_bytes(
                    uuid_bytes=uuid_bytes,
                    unicorn_hash=self.unicorn_hash,
                    image_base=image_base,
                    cpu_model=self.cpu_model,
                    block_count=merged_count,
                    payload=merged_payload,
                )
                pending_writes.append(
                    (uuid_hex, self.cache_file_for_uuid(uuid_bytes), file_bytes, merged_count, target['label'])
                )

        # Release all open mmaps BEFORE replacing files on Windows / WSL drvfs.
        for mapped in self._mmaps.values():
            mapped.close()
        self._mmaps.clear()
        self._closed = True

        tid = threading.get_ident()
        pid = os.getpid()
        for uuid_hex, target_path, file_bytes, merged_count, label in pending_writes:
            tmp_path = target_path.with_name(f'.tmp.{uuid_hex}.{pid}.{tid}.mctc')
            try:
                tmp_path.write_bytes(file_bytes)
                os.replace(tmp_path, target_path)
                self.saved_files[uuid_hex] = dict(
                    path=str(target_path),
                    blockCount=merged_count,
                    fileBytes=len(file_bytes),
                    label=label,
                )
            except OSError as exc:
                self.saved_files[uuid_hex] = dict(
                    path=str(target_path),
                    error=str(exc),
                    label=label,
                )
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass

        final_stats['savedFiles'] = dict(self.saved_files)
        return final_stats


def install(machine, unsigned_pac: bool = False, cache_dir: Path | str | None = None) -> TranslationCache | None:
    """Attach a TranslationCache to `machine` when LUMENWING_TC_CACHE=1 (or when cache_dir is explicitly passed)."""
    if cache_dir is None and not enabled():
        return None
    from unicorn.arm64_const import UC_CPU_ARM64_MAX
    tc = TranslationCache(machine, cache_dir=cache_dir)
    if unsigned_pac:
        tc.set_cpu_model(UC_CPU_ARM64_MAX)
    machine.translation_cache = tc
    return tc
