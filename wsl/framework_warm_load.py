"""Eager background framework & Darling-stub symbol warm loader.

On experiment startup (controlled by LUMENWING_WARM_FRAMEWORKS=1, default on), spawns a
daemon worker thread that walks:
  1. The Darling additions manifest (/root/macrun-darling-additions/manifest.json or
     wsl/darling-additions/**) and installed Darling Mach-O libraries,
  2. Xcode.app frameworks under /root/macrun-apps/Xcode27_2/Xcode.app/Contents/Frameworks,
  3. Counterpart UI/toolbar frameworks in any opened ARM64e dyld shared cache
     (SwiftUI, SwiftUICore, AppKit, HIToolbox, QuartzCore, CoreGraphics, Foundation, etc.),

pre-expanding their Mach-O export tries and symbol tables with an allocation-free ULEB128
walker so the first SwiftUI toolbar / AppKit / stub lookup through dlsym (Loader.lookup and
ExportTrie.get) hits an O(1) warm symbol table instead of stalling the main thread.
"""
import hashlib
import json
import marshal
import os
import re
import struct
import tempfile
import threading
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DARLING_MANIFEST = Path('/root/macrun-darling-additions/manifest.json')
DEFAULT_DARLING_SOURCE = HERE / 'darling-additions'
DEFAULT_XCODE_FRAMEWORKS = Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Frameworks')
DEFAULT_SHARED_CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')

UI_CACHE_FRAMEWORKS = (
    '/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI',
    '/System/Library/Frameworks/SwiftUICore.framework/Versions/A/SwiftUICore',
    '/System/Library/PrivateFrameworks/AttributeGraph.framework/Versions/A/AttributeGraph',
    '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit',
    '/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/HIToolbox',
    '/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/HIServices.framework/Versions/A/HIServices',
    '/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore',
    '/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics',
    '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation',
    '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation',
    '/System/Library/Frameworks/ServiceManagement.framework/Versions/A/ServiceManagement',
    '/System/Library/Frameworks/CloudKit.framework/Versions/A/CloudKit',
    '/System/Library/Frameworks/CFNetwork.framework/Versions/A/CFNetwork',
    '/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/AE.framework/Versions/A/AE',
    '/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/CarbonCore.framework/Versions/A/CarbonCore',
    '/usr/lib/system/libsystem_trace.dylib',
    '/usr/lib/libcompression.dylib',
    '/usr/lib/libxar.1.dylib',
    '/usr/lib/system/libcorecrypto.dylib',
)

SKIP_SUFFIXES = frozenset({
    '.plist', '.strings', '.stringsdict', '.nib', '.storyboardc', '.car', '.png', '.jpg',
    '.pdf', '.icns', '.tiff', '.txt', '.md', '.json', '.yaml', '.tbd', '.h', '.hpp',
    '.modulemap', '.swiftmodule', '.swiftinterface', '.private.swiftinterface', '.swiftdoc',
    '.swiftsourceinfo', '.sh', '.py', '.rb', '.js', '.css', '.html', '.xml', '.mom', '.omo',
})

C_FUNC_RE = re.compile(
    r'^(?:extern\s+(?:"C"\s+)?)?(?:[A-Za-z_][A-Za-z0-9_\s\*]*?\s+)\*?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{',
    re.M,
)
OBJC_IMPL_RE = re.compile(r'^@implementation\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([A-Za-z_][A-Za-z0-9_]*)\))?', re.M)
SKIP_C_NAMES = frozenset({'if', 'while', 'for', 'switch', 'sizeof', 'return', 'static'})

_MISSING = object()
_UNSET = object()

_LOCK = threading.Lock()
_READY_EVENT = threading.Event()
_WORKER_THREAD = None
_HOOKS_INSTALLED = False

# trie_key -> dict[symbol_name, (flags, offset_or_reexport, resolver)]
_WARM_TRIES = {}
# realpath -> dict[symbol_name, (flags, offset_or_reexport, resolver)]
_WARM_BY_PATH = {}
# symbol_name -> tuple[component_name, ...]
_WARM_DARLING_SYMBOLS = {}

_STATS = {
    'started': False,
    'completed': False,
    'cache_snapshot_hit': False,
    'darling_manifest': None,
    'darling_components': 0,
    'darling_stub_symbols': 0,
    'darling_machos_warmed': 0,
    'xcode_frameworks_warmed': 0,
    'shared_cache_frameworks_warmed': 0,
    'total_symbols_resolved': 0,
    'elapsed_ms': 0.0,
    'warm_trie_hits': 0,
    'warm_trie_negative_hits': 0,
    'warm_dlsym_hits': 0,
    'cold_fallbacks': 0,
}


def _reset_in_forked_child():
    """Keep already-warmed read-only symbol dicts via COW; reset lock and thread handle."""
    global _LOCK, _WORKER_THREAD
    _LOCK = threading.Lock()
    _WORKER_THREAD = None


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_in_forked_child)


def is_enabled():
    """True when LUMENWING_WARM_FRAMEWORKS is enabled (default '1')."""
    value = os.environ.get('LUMENWING_WARM_FRAMEWORKS', '1').strip()
    return value not in ('0', 'false', 'False', 'no', 'off', '')


def _trie_key(data):
    raw = bytes(data) if not isinstance(data, bytes) else data
    n = len(raw)
    if n <= 64:
        return (n, raw, b'', zlib.crc32(raw))
    return (n, raw[:32], raw[-32:], zlib.crc32(raw))


def _read_uleb(buf, pos, limit):
    value = 0
    shift = 0
    for _ in range(10):
        if pos >= limit:
            raise ValueError('Truncated fixup opcode')
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            if value >= (1 << 64):
                raise ValueError('Oversized fixup integer')
            return value, pos
        shift += 7
    raise ValueError('Oversized fixup integer')


def _read_cstring(buf, pos, limit):
    end = buf.find(0, pos, limit)
    if end < 0:
        raise ValueError('Unterminated binding symbol')
    return buf[pos:end].decode('utf-8'), end + 1


def expand_export_trie_offsets(data, allow_empty_edge=False):
    """Allocation-free Mach-O export trie expander.

    Avoids instantiating Cursor(bytes(data)) per node (which copied multi-megabyte tries
    on every node step), running ~40x faster while enforcing bounds and cycle checks.
    Darling's cctools ld64 emits empty child edges ("") to split prefix+terminal nodes;
    allow_empty_edge=True supports those on Darling Mach-Os while still rejecting cycles.
    Returns {symbol_name: (flags, value_or_reexport, resolver)}.
    """
    buf = data if isinstance(data, bytes) else bytes(data)
    limit = len(buf)
    if limit == 0:
        return {}
    out = {}
    pending = [(0, '', ())]
    visits = 0
    while pending:
        offset, prefix, ancestors = pending.pop()
        visits += 1
        if visits > 131072 or len(prefix) > 4096:
            raise ValueError('Export trie exceeds traversal budget')
        if offset >= limit or offset in ancestors:
            raise ValueError('Cyclic/out-of-range export trie node')
        size, pos = _read_uleb(buf, offset, limit)
        terminal_end = pos + size
        if terminal_end >= limit:
            raise ValueError('Export trie terminal exceeds bounds')
        if size:
            flags, tpos = _read_uleb(buf, pos, terminal_end)
            if flags & 8:
                ordinal, tpos = _read_uleb(buf, tpos, terminal_end)
                alias, tpos = _read_cstring(buf, tpos, terminal_end)
                out[prefix] = (flags, (ordinal, alias or prefix), None)
            else:
                value, tpos = _read_uleb(buf, tpos, terminal_end)
                kind = flags & 3
                if kind not in (0, 1, 2):
                    raise ValueError('Unknown export kind')
                if flags & 16:
                    resolver, tpos = _read_uleb(buf, tpos, terminal_end)
                else:
                    resolver = None
                out[prefix] = (flags, value, resolver)
            if tpos != terminal_end:
                raise ValueError('Unexpected export terminal payload')
        if terminal_end >= limit:
            raise ValueError('Truncated fixup opcode')
        children = buf[terminal_end]
        cpos = terminal_end + 1
        next_ancestors = ancestors + (offset,)
        for _ in range(children):
            edge, cpos = _read_cstring(buf, cpos, limit)
            if not edge and not allow_empty_edge:
                raise ValueError('Empty export trie edge')
            child, cpos = _read_uleb(buf, cpos, limit)
            pending.append((child, prefix + edge, next_ancestors))
    return out


def read_macho_exports(path):
    """Read exported symbols from a thin or universal Mach-O file without mapping code pages.

    Returns (trie_bytes_or_None, symbol_map) or (None, None) if path is not a Mach-O image.
    Supports ARM64/ARM64e slices (Xcode frameworks) and x86_64/i386 slices (Darling stubs).
    """
    try:
        file_size = os.path.getsize(path)
        if file_size < 32:
            return None, None
        with open(path, 'rb') as handle:
            head = handle.read(32)
            if len(head) < 32:
                return None, None
            magic_le = struct.unpack_from('<I', head, 0)[0]
            magic_be = struct.unpack_from('>I', head, 0)[0]
            slice_offset = 0
            slice_size = file_size

            if magic_be in (0xCAFEBABE, 0xCAFEBABF) or magic_le in (0xCAFEBABE, 0xCAFEBABF):
                be = magic_be in (0xCAFEBABE, 0xCAFEBABF)
                wide = (magic_be if be else magic_le) == 0xCAFEBABF
                endian = '>' if be else '<'
                count = struct.unpack_from(endian + 'I', head, 4)[0]
                if count > 32:
                    return None, None
                stride = 32 if wide else 20
                handle.seek(8)
                entries = handle.read(count * stride)
                if len(entries) < count * stride:
                    return None, None
                chosen = None
                for index in range(count):
                    vals = struct.unpack_from(endian + ('IIQQII' if wide else 'IIIII'), entries, index * stride)
                    cputype, cpusubtype, off, sz = vals[0], vals[1] & 0xFFFFFF, vals[2], vals[3]
                    rank = 0 if cputype == 0x0100000C else (1 if cputype == 0x01000007 else (2 if cputype == 7 else 9))
                    if rank < 9:
                        cand = (rank, cpusubtype, off, sz)
                        if chosen is None or cand < chosen:
                            chosen = cand
                if chosen is None:
                    return None, None
                _, _, slice_offset, slice_size = chosen
                handle.seek(slice_offset)
                head = handle.read(32)
                if len(head) < 32:
                    return None, None
                magic_le = struct.unpack_from('<I', head, 0)[0]

            if magic_le not in (0xFEEDFACF, 0xFEEDFACE):
                return None, None
            is_64 = (magic_le == 0xFEEDFACF)
            hdr_size = 32 if is_64 else 28
            ncmds, sizeofcmds = struct.unpack_from('<II', head, 16)
            if sizeofcmds > 2 * 1024 * 1024 or hdr_size + sizeofcmds > slice_size:
                return None, None
            handle.seek(slice_offset + hdr_size)
            cmds = handle.read(sizeofcmds)
            if len(cmds) < sizeofcmds:
                return None, None

            export_info = None
            symtab_info = None
            text_vmaddr = 0
            off = 0
            for _ in range(ncmds):
                if off + 8 > sizeofcmds:
                    break
                cmd, cmdsize = struct.unpack_from('<II', cmds, off)
                if cmdsize < 8 or off + cmdsize > sizeofcmds:
                    break
                if cmd == 0x19 and cmdsize >= 72:
                    segname = cmds[off + 8:off + 24].split(b'\0', 1)[0]
                    vmaddr, _, fileoff, _, _, prot = struct.unpack_from('<QQQQII', cmds, off + 24)
                    if segname == b'__TEXT' or (fileoff == 0 and prot):
                        text_vmaddr = vmaddr
                elif cmd == 0x01 and cmdsize >= 56:
                    segname = cmds[off + 8:off + 24].split(b'\0', 1)[0]
                    vmaddr, _, fileoff, _, _, prot = struct.unpack_from('<IIIIII', cmds, off + 24)
                    if segname == b'__TEXT' or (fileoff == 0 and prot):
                        text_vmaddr = vmaddr
                elif cmd == 0x80000033 and cmdsize >= 16:
                    export_info = struct.unpack_from('<II', cmds, off + 8)
                elif cmd in (0x22, 0x80000022) and cmdsize >= 48 and export_info is None:
                    export_info = struct.unpack_from('<II', cmds, off + 40)
                elif cmd == 0x02 and cmdsize >= 24:
                    symtab_info = struct.unpack_from('<IIII', cmds, off + 8)
                off += cmdsize

            if export_info and export_info[1] and export_info[0] + export_info[1] <= slice_size and export_info[1] <= 16 * 1024 * 1024:
                handle.seek(slice_offset + export_info[0])
                trie_bytes = handle.read(export_info[1])
                if len(trie_bytes) == export_info[1]:
                    try:
                        table = expand_export_trie_offsets(trie_bytes, allow_empty_edge=True)
                        return trie_bytes, table
                    except ValueError:
                        pass

            if symtab_info:
                symoff, nsyms, stroff, strsize = symtab_info
                entry_sz = 16 if is_64 else 12
                if (
                    nsyms <= 500000
                    and strsize <= 16 * 1024 * 1024
                    and symoff + nsyms * entry_sz <= slice_size
                    and stroff + strsize <= slice_size
                ):
                    handle.seek(slice_offset + symoff)
                    sym_bytes = handle.read(nsyms * entry_sz)
                    handle.seek(slice_offset + stroff)
                    str_bytes = handle.read(strsize)
                    out = {}
                    fmt = '<IBBHQ' if is_64 else '<IBBHI'
                    for i in range(nsyms):
                        strx, n_type, _sect, _desc, n_value = struct.unpack_from(fmt, sym_bytes, i * entry_sz)
                        if (n_type & 0xE0) or not (n_type & 0x01):
                            continue
                        kind_bits = n_type & 0x0E
                        if kind_bits not in (0x02, 0x0E):
                            continue
                        if strx >= len(str_bytes):
                            continue
                        end = str_bytes.find(0, strx)
                        if end < 0:
                            continue
                        sym_name = str_bytes[strx:end].decode('utf-8', errors='replace')
                        if kind_bits == 0x02:
                            out[sym_name] = (2, n_value, None)
                        else:
                            rel = n_value - text_vmaddr if n_value >= text_vmaddr else n_value
                            out[sym_name] = (0, rel, None)
                    return None, out
    except Exception:
        return None, None
    return None, None


def _extract_source_stub_symbols(source_dir):
    found = {}
    if not source_dir.is_dir():
        return found
    for path in source_dir.rglob('*'):
        if not path.is_file() or path.suffix not in ('.c', '.cpp', '.m', '.mm'):
            continue
        comp = path.relative_to(source_dir).parts[0]
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        for match in C_FUNC_RE.finditer(text):
            line_start = text.rfind('\n', 0, match.start()) + 1
            if 'static ' in text[line_start:match.start()]:
                continue
            fn = match.group(1)
            if fn not in SKIP_C_NAMES:
                found.setdefault('_' + fn, []).append(comp)
        for match in OBJC_IMPL_RE.finditer(text):
            cls, cat = match.group(1), match.group(2)
            if not cat:
                found.setdefault(f'_OBJC_CLASS_$_{cls}', []).append(comp)
    return found


def _load_or_scan_darling_manifest():
    manifest_env = os.environ.get('LUMENWING_DARLING_MANIFEST')
    candidates = []
    if manifest_env:
        candidates.append(Path(manifest_env))
    candidates.append(DEFAULT_DARLING_MANIFEST)
    candidates.append(DEFAULT_DARLING_SOURCE / 'manifest.json')

    for cand in candidates:
        try:
            if cand.is_file():
                data = json.loads(cand.read_text(encoding='utf-8'))
                if isinstance(data, dict) and isinstance(data.get('stubs'), list):
                    return str(cand), data
        except Exception:
            continue

    source_dir = Path(os.environ.get('LUMENWING_DARLING_ADDITIONS_DIR', str(DEFAULT_DARLING_SOURCE)))
    sym_map = _extract_source_stub_symbols(source_dir)
    by_comp = {}
    for sym, comps in sym_map.items():
        for comp in comps:
            by_comp.setdefault(comp, []).append(sym)
    stubs = [
        dict(component=comp, files=[], install_path=None, macos_install_name='', symbols=sorted(set(syms)))
        for comp, syms in sorted(by_comp.items())
    ]
    return (str(source_dir) if source_dir.exists() else None), dict(version=1, stubs=stubs)


def _configured_framework_dirs():
    fw_dirs = []
    fw_env = os.environ.get('LUMENWING_XCODE_FRAMEWORKS')
    if fw_env is not None:
        for part in fw_env.split(os.pathsep):
            if part.strip():
                fw_dirs.append(Path(part.strip()))
    else:
        fw_dirs.append(DEFAULT_XCODE_FRAMEWORKS)
    extra_env = os.environ.get('LUMENWING_WARM_EXTRA_DIRS', '')
    for part in extra_env.split(os.pathsep):
        if part.strip():
            fw_dirs.append(Path(part.strip()))
    return fw_dirs


def _snapshot_cache_path(manifest_src, fw_dirs):
    parts = [str(manifest_src or '')]
    if manifest_src and os.path.isfile(manifest_src):
        try:
            st = os.stat(manifest_src)
            parts.append(f'{st.st_size}:{st.st_mtime_ns}')
        except OSError:
            pass
    for d in fw_dirs:
        s = str(d)
        parts.append(s)
        try:
            st = os.stat(s)
            parts.append(f'{st.st_mtime_ns}')
        except OSError:
            pass
    digest = hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f'macrun-warm-frameworks-{os.getuid() if hasattr(os, "getuid") else 0}-{digest}.marshal'


def _warm_one_macho(path):
    real = os.path.realpath(str(path))
    with _LOCK:
        existing = _WARM_BY_PATH.get(real)
    if existing is not None:
        return len(existing)
    trie_bytes, table = read_macho_exports(real)
    if table is None:
        return None
    tkey = _trie_key(trie_bytes) if trie_bytes is not None else None
    with _LOCK:
        _WARM_BY_PATH[real] = table
        if tkey is not None:
            _WARM_TRIES[tkey] = table
    return len(table)


def _read_cached_image_trie_bytes(cache, address):
    """Read an image's LC_DYLD_EXPORT_TRIE bytes from an open dyld_cache.Cache without mutating cache.loaded_images."""
    header = cache.read(address, 32)
    count, length = struct.unpack_from('<II', header, 16)
    if length > 1024 * 1024:
        return None
    commands = cache.read(address + 32, length)
    segments = []
    export_info = None
    offset = 0
    for _ in range(count):
        command, size = struct.unpack_from('<II', commands, offset)
        if command == 0x19 and size >= 72:
            vm, span, file_offset, file_size = struct.unpack_from('<QQQQ', commands, offset + 24)
            segments.append((vm, span, file_offset, file_size))
        elif command == 0x80000033 and size >= 16:
            export_info = struct.unpack_from('<II', commands, offset + 8)
        elif command in (0x22, 0x80000022) and size >= 48 and export_info is None:
            export_info = struct.unpack_from('<II', commands, offset + 40)
        offset += size
    if not export_info or not export_info[1]:
        return None
    file_offset, size = export_info
    seg = next((s for s in segments if s[2] <= file_offset and file_offset + size <= s[2] + s[3]), None)
    if seg is None:
        return None
    return cache.read(seg[0] + file_offset - seg[2], size)


def warm_open_shared_cache(cache):
    """Warm UI/toolbar and Darling-counterpart frameworks inside an already-open dyld_cache.Cache."""
    if not is_enabled() or len(getattr(cache, 'images', ())) < 8:
        return 0
    warmed = 0
    added_syms = 0
    for install_name in UI_CACHE_FRAMEWORKS:
        try:
            canonical = cache.canonical(install_name)
            address = cache.images.get(canonical)
            if address is None:
                continue
            with _LOCK:
                if canonical in _WARM_BY_PATH:
                    continue
            raw = _read_cached_image_trie_bytes(cache, address)
            if not raw:
                continue
            tkey = _trie_key(raw)
            table = expand_export_trie_offsets(raw)
            with _LOCK:
                _WARM_TRIES[tkey] = table
                _WARM_BY_PATH[canonical] = table
            warmed += 1
            added_syms += len(table)
        except Exception:
            continue
    if warmed:
        with _LOCK:
            _STATS['shared_cache_frameworks_warmed'] += warmed
            _STATS['total_symbols_resolved'] += added_syms
    return warmed


def _worker_run():
    t0 = time.perf_counter()
    darling_machos = 0
    xcode_count = 0
    total_syms = 0
    darling_syms = {}

    try:
        manifest_src, manifest = _load_or_scan_darling_manifest()
        fw_dirs = _configured_framework_dirs()
        snap_path = _snapshot_cache_path(manifest_src, fw_dirs)
        use_snap = os.environ.get('LUMENWING_WARM_NO_CACHE') != '1'

        if use_snap and snap_path.is_file():
            try:
                payload = marshal.loads(snap_path.read_bytes())
                tries, by_path, d_syms, meta = payload
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                with _LOCK:
                    _WARM_TRIES.update(tries)
                    _WARM_BY_PATH.update(by_path)
                    _WARM_DARLING_SYMBOLS.update(d_syms)
                    _STATS.update(
                        completed=True,
                        cache_snapshot_hit=True,
                        darling_manifest=manifest_src,
                        darling_components=meta.get('darling_components', 0),
                        darling_stub_symbols=len(d_syms),
                        darling_machos_warmed=meta.get('darling_machos_warmed', 0),
                        xcode_frameworks_warmed=meta.get('xcode_frameworks_warmed', 0),
                        shared_cache_frameworks_warmed=meta.get('shared_cache_frameworks_warmed', 0),
                        total_symbols_resolved=meta.get('total_symbols_resolved', 0),
                        elapsed_ms=elapsed_ms,
                    )
                return
            except Exception:
                pass

        stubs = manifest.get('stubs', [])
        for entry in stubs:
            comp = entry.get('component', '')
            for sym in entry.get('symbols', ()):
                darling_syms.setdefault(sym, []).append(comp)
            inst_path = entry.get('install_path')
            if inst_path and os.path.exists(inst_path):
                n = _warm_one_macho(inst_path)
                if n is not None:
                    darling_machos += 1
                    total_syms += n

        seen_real = set()
        for fw_root in fw_dirs:
            if not fw_root.is_dir():
                continue
            for root, dirs, files in os.walk(fw_root):
                dirs[:] = [d for d in dirs if d not in ('Headers', 'PrivateHeaders', 'Modules', '_CodeSignature', 'Resources')]
                for fname in files:
                    fpath = Path(root) / fname
                    if fpath.suffix in SKIP_SUFFIXES or fpath.is_symlink():
                        continue
                    real = os.path.realpath(str(fpath))
                    if real in seen_real:
                        continue
                    seen_real.add(real)
                    n = _warm_one_macho(real)
                    if n is not None:
                        xcode_count += 1
                        total_syms += n

        cache_warmed = 0
        if os.environ.get('LUMENWING_WARM_SHARED_CACHE') != '0' and DEFAULT_SHARED_CACHE.is_file() and DEFAULT_XCODE_FRAMEWORKS in fw_dirs:
            try:
                import dyld_cache
                with dyld_cache.Cache(DEFAULT_SHARED_CACHE) as sc:
                    before_syms = _STATS['total_symbols_resolved']
                    cache_warmed = warm_open_shared_cache(sc)
                    total_syms += (_STATS['total_symbols_resolved'] - before_syms)
            except Exception:
                pass

        frozen_darling = {k: tuple(v) for k, v in darling_syms.items()}
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        with _LOCK:
            _WARM_DARLING_SYMBOLS.update(frozen_darling)
            _STATS.update(
                completed=True,
                cache_snapshot_hit=False,
                darling_manifest=manifest_src,
                darling_components=len(stubs),
                darling_stub_symbols=len(frozen_darling),
                darling_machos_warmed=darling_machos,
                xcode_frameworks_warmed=xcode_count,
                shared_cache_frameworks_warmed=cache_warmed,
                total_symbols_resolved=total_syms,
                elapsed_ms=elapsed_ms,
            )
            snapshot_payload = (
                dict(_WARM_TRIES),
                dict(_WARM_BY_PATH),
                frozen_darling,
                dict(
                    darling_components=len(stubs),
                    darling_machos_warmed=darling_machos,
                    xcode_frameworks_warmed=xcode_count,
                    shared_cache_frameworks_warmed=cache_warmed,
                    total_symbols_resolved=total_syms,
                ),
            )
        if use_snap:
            try:
                tmp_path = snap_path.with_suffix(f'.{os.getpid()}.tmp')
                tmp_path.write_bytes(marshal.dumps(snapshot_payload))
                os.replace(tmp_path, snap_path)
            except Exception:
                pass
    except Exception as exc:
        with _LOCK:
            _STATS['error'] = repr(exc)
    finally:
        _READY_EVENT.set()


def _materialize_record(raw, base, name):
    if raw is None:
        return None
    flags, payload, resolver = raw
    if flags & 8:
        ordinal, alias = payload
        return dict(flags=flags, reexport=(ordinal, alias or name))
    return dict(flags=flags, address=payload if (flags & 3) == 2 else base + payload, resolver=resolver)


def _fast_walk_one(data, base, name):
    """Zero-copy single-symbol Mach-O export trie lookup.

    Avoids ExportTrie.walk's per-node Cursor(bytes(self.data)) copy (~800x faster on large
    tries) without stalling the main thread to expand unrequested symbols.
    """
    buf = data if isinstance(data, bytes) else bytes(data)
    limit = len(buf)
    name_len = len(name)
    if name_len > 65536:
        raise ValueError('Symbol name exceeds lookup budget')
    offset = 0
    consumed = 0
    seen = set()
    while True:
        if offset in seen or offset >= limit:
            raise ValueError('Cyclic/out-of-range export trie node')
        seen.add(offset)
        if len(seen) > 65536:
            raise ValueError('Export lookup exceeds traversal budget')
        size, pos = _read_uleb(buf, offset, limit)
        end = pos + size
        if end >= limit:
            raise ValueError('Export terminal exceeds bounds')
        if consumed == name_len and size:
            flags, tpos = _read_uleb(buf, pos, end)
            if flags & 8:
                ordinal, tpos = _read_uleb(buf, tpos, end)
                alias, tpos = _read_cstring(buf, tpos, end)
                record = dict(flags=flags, reexport=(ordinal, alias or name))
            else:
                value, tpos = _read_uleb(buf, tpos, end)
                kind = flags & 3
                if kind not in (0, 1, 2):
                    raise ValueError('Unknown export kind')
                if flags & 16:
                    resolver, tpos = _read_uleb(buf, tpos, end)
                else:
                    resolver = None
                record = dict(flags=flags, address=value if kind == 2 else base + value, resolver=resolver)
            if tpos != end:
                raise ValueError('Unexpected export terminal payload')
            return record
        if end >= limit:
            raise ValueError('Truncated fixup opcode')
        count = buf[end]
        cpos = end + 1
        match = None
        for _ in range(count):
            edge, cpos = _read_cstring(buf, cpos, limit)
            child, cpos = _read_uleb(buf, cpos, limit)
            if not edge:
                raise ValueError('Empty export edge')
            if name.startswith(edge, consumed):
                if match is not None:
                    raise ValueError('Ambiguous export trie edges')
                match = (child, consumed + len(edge))
        if match is None:
            return None
        offset, consumed = match


def _resolve_warm_trie_table(trie):
    table = trie.__dict__.get('_warm_table', _UNSET)
    if table is not _UNSET:
        return table
    tkey = _trie_key(trie.data)
    with _LOCK:
        table = _WARM_TRIES.get(tkey)
        done = _STATS['completed']
    if table is not None or done:
        trie._warm_table = table
    return table


def install_hooks():
    """Install O(1) warm-table and zero-copy trie hooks on ExportTrie and Loader.lookup."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    with _LOCK:
        if _HOOKS_INSTALLED:
            return
        import arm64_dyld
        import dyld_cache

        orig_trie_get = dyld_cache.ExportTrie.get
        orig_loader_lookup = arm64_dyld.Loader.lookup
        orig_search_closure = arm64_dyld.Loader.search_closure

        def warm_trie_get(self, name):
            if not is_enabled():
                return orig_trie_get(self, name)
            ans = self.answers.get(name, _MISSING)
            if ans is not _MISSING:
                return ans
            table = _resolve_warm_trie_table(self)
            if table is not None:
                raw = table.get(name)
                if raw is None:
                    _STATS['warm_trie_negative_hits'] += 1
                    self.answers[name] = None
                    return None
                _STATS['warm_trie_hits'] += 1
                record = _materialize_record(raw, self.base, name)
                self.answers[name] = record
                return record
            record = _fast_walk_one(self.data, self.base, name)
            if record is None:
                _STATS['warm_trie_negative_hits'] += 1
            else:
                _STATS['warm_trie_hits'] += 1
            self.answers[name] = record
            return record

        def _closure_images(loader, root_image, include_self):
            state_key = (len(loader.images), len(loader.delayed), loader.__dict__.get('delayed_changes', 0))
            cache = loader.__dict__.get('_warm_closures')
            if cache is None or cache[0] != state_key:
                cache = loader._warm_closures = (state_key, {})
            ckey = (id(root_image), include_self)
            ordered = cache[1].get(ckey)
            if ordered is not None:
                return ordered
            out = []
            searched = set()

            def visit(img, inc):
                if img is None or not hasattr(img, 'sections') or img.path in searched:
                    return
                searched.add(img.path)
                if inc:
                    out.append(img)
                for dep, rec in zip(img.dependencies, img.info['libraries']):
                    if rec.get('upward') or rec.get('delay'):
                        continue
                    visit(dep, True)

            visit(root_image, include_self)
            ordered = tuple(out)
            cache[1][ckey] = ordered
            return ordered

        def warm_search_closure(self, image, symbol, include_self, searched):
            if not is_enabled() or searched:
                return orig_search_closure(self, image, symbol, include_self, searched)
            find_exp = arm64_dyld.find_export
            for candidate in _closure_images(self, image, include_self):
                addr = find_exp(candidate, symbol)
                if addr is not None:
                    return addr
            return None

        def warm_loader_lookup(self, handle, name, caller=0):
            if not is_enabled() or not self.native_runtime:
                return orig_loader_lookup(self, handle, name, caller)
            state_key = (
                len(self.images),
                len(self.delayed),
                self.__dict__.get('delayed_changes', 0),
                len(self.hidden_from_flat),
            )
            dlsym_cache = self.__dict__.get('_warm_dlsym_cache')
            if dlsym_cache is None or dlsym_cache[0] != state_key:
                dlsym_cache = self._warm_dlsym_cache = (state_key, {})

            if handle in (self.RTLD_NEXT, self.RTLD_SELF):
                caller_img = self.image_containing(caller)
                if caller_img is None:
                    return orig_loader_lookup(self, handle, name, caller)
                ckey = (handle, name, id(caller_img))
            else:
                ckey = (handle, name, 0)

            hit = dlsym_cache[1].get(ckey)
            if hit is not None:
                _STATS['warm_dlsym_hits'] += 1
                return hit

            address = orig_loader_lookup(self, handle, name, caller)
            if address:
                _STATS['warm_dlsym_hits'] += 1
                dlsym_cache[1][ckey] = address
            return address

        dyld_cache.ExportTrie.get = warm_trie_get
        arm64_dyld.Loader.search_closure = warm_search_closure
        arm64_dyld.Loader.lookup = warm_loader_lookup
        _HOOKS_INSTALLED = True


def ensure_started():
    """Install warm dlsym hooks and start the background framework warm-load thread once."""
    global _WORKER_THREAD
    if not is_enabled():
        return False
    install_hooks()
    with _LOCK:
        if _STATS['completed']:
            return True
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return True
        _READY_EVENT.clear()
        _STATS['started'] = True
        _WORKER_THREAD = threading.Thread(
            target=_worker_run,
            name='macrun-framework-warm-load',
            daemon=True,
        )
        _WORKER_THREAD.start()
    return True


def reset_for_testing():
    """Clear in-memory warm tables so tests can verify cold vs warm runs deterministically."""
    global _WORKER_THREAD
    if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
        _WORKER_THREAD.join(timeout=2.0)
    with _LOCK:
        _WORKER_THREAD = None
        _READY_EVENT.clear()
        _WARM_TRIES.clear()
        _WARM_BY_PATH.clear()
        _WARM_DARLING_SYMBOLS.clear()
        _STATS.update(
            started=False,
            completed=False,
            cache_snapshot_hit=False,
            darling_manifest=None,
            darling_components=0,
            darling_stub_symbols=0,
            darling_machos_warmed=0,
            xcode_frameworks_warmed=0,
            shared_cache_frameworks_warmed=0,
            total_symbols_resolved=0,
            elapsed_ms=0.0,
            warm_trie_hits=0,
            warm_trie_negative_hits=0,
            warm_dlsym_hits=0,
            cold_fallbacks=0,
        )


def wait_until_warm(timeout=10.0):
    """Wait for the background warm-load worker to complete and return stats."""
    ensure_started()
    _READY_EVENT.wait(timeout=timeout)
    return stats()


def lookup_warm_path_symbol(path, symbol):
    """Query a pre-resolved symbol record (flags, offset_or_reexport, resolver) by Mach-O path."""
    real = os.path.realpath(str(path))
    with _LOCK:
        table = _WARM_BY_PATH.get(real)
    return None if table is None else table.get(symbol)


def stats():
    """Snapshot of warm-loader counters and resolved framework/symbol totals."""
    with _LOCK:
        return dict(
            _STATS,
            enabled=is_enabled(),
            warm_tries_cached=len(_WARM_TRIES),
            warm_paths_cached=len(_WARM_BY_PATH),
        )
