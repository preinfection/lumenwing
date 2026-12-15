"""The code signature an executable really carries, for csops (opt-in, LUMENWING_CODESIGN=1), and the run's process registry.

Why: real SimLaunchHost lets a client start a simulator session only if the client holds the entitlement com.apple.private.CoreSimulator.server
(read 2026-11-30 from its strings and Client.swift). Entitlements of a peer are read from the kernel, by pid or audit token (csops_audittoken),
and the kernel answers from the code signature of that process's executable. Until now every process here reported itself unsigned.

Layout (from memory of xnu's cs_blobs.h, the format every signed Mach-O on disk uses; all fields big-endian):
  LC_CODE_SIGNATURE (0x1d): dataoff, datasize -> SuperBlob: magic 0xfade0cc0, length, count, then (type, offset) index entries.
  slot 0 CodeDirectory (magic 0xfade0c02): identOffset at +20 -> the signing identifier, a C string.
  slot 5 entitlements, magic 0xfade7171 (XML plist); slot 7 DER entitlements, magic 0xfade7172.
The registry: each task writes <LUMENWING_PROC_REGISTRY>/<guest pid> holding its executable's host path, so another task can be asked about.
"""
from functools import lru_cache
import hashlib, os, plistlib, stat, struct
from pathlib import Path
from xml.parsers.expat import ExpatError

MAGIC_SUPERBLOB, MAGIC_CODEDIRECTORY, MAGIC_ENTITLEMENTS, MAGIC_DER = 0xfade0cc0, 0xfade0c02, 0xfade7171, 0xfade7172
_cache = {}


def register(pid, host_path):
    folder = os.environ.get('LUMENWING_PROC_REGISTRY')
    if not folder: return
    os.makedirs(folder, exist_ok=True)
    temporary = os.path.join(folder, f'.{pid}.tmp')
    with open(temporary, 'w') as stream: stream.write(str(host_path))
    os.replace(temporary, os.path.join(folder, str(pid)))


def executable_of(pid):
    folder = os.environ.get('LUMENWING_PROC_REGISTRY')
    if not folder: return None
    try:
        with open(os.path.join(folder, str(pid))) as stream: return stream.read().strip() or None
    except OSError: return None


def signature(host_path):
    """{'identity': str|None, 'entitlements': bytes|None (whole blob), 'der': bytes|None (whole blob)} or None when unsigned/unreadable."""
    if host_path in _cache: return _cache[host_path]
    result = None
    try:
        with open(host_path, 'rb') as stream: data = stream.read()
        result = _parse(data)
    except (OSError, struct.error, ValueError): result = None
    _cache[host_path] = result
    return result


def simulator_xml_entitlements(host_path, runtime_root):
    """Read Apple simulator entitlements from an explicitly trusted runtime package."""
    if not runtime_root:
        return None
    try:
        root = Path(runtime_root).resolve(strict=True)
        path = Path(host_path).resolve(strict=True)
        if not path.is_relative_to(root):
            return None
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != root.stat().st_uid or info.st_mode & 0o022:
            return None
        fingerprint = (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
        return _simulator_xml(str(path),fingerprint)
    except (OSError,ValueError,struct.error,ExpatError,plistlib.InvalidFileException,OverflowError):
        return None


@lru_cache(maxsize=128)
def _simulator_xml(path, fingerprint):
    with open(path,'rb') as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns) != fingerprint:
            return None
        image = _thin(stream.read())
    if struct.unpack_from('<I',image)[0] != 0xfeedfacf:
        return None
    count, command_bytes = struct.unpack_from('<II',image,16)
    commands_end = 32 + command_bytes
    position = 32
    section = None
    signature = b''
    platform = None
    for _ in range(count):
        kind, length = struct.unpack_from('<II',image,position)
        if length < 8 or position + length > min(commands_end,len(image)):
            return None
        if kind == 0x32 and length >= 24:
            platform = struct.unpack_from('<I',image,position+8)[0]
        if kind == 0x19 and length >= 72:
            for offset in range(position+72,position+length-79,80):
                if image[offset:offset+32] == b'__entitlements\0\0__TEXT' + bytes(10):
                    size, start = struct.unpack_from('<QI',image,offset+40)
                    if section is not None or not 0 < size <= 1024*1024:
                        return None
                    section = start,start+size
        if kind == 0x1d and length >= 16:
            start, size = struct.unpack_from('<II',image,position+8)
            signature = image[start:start+size]
        position += length
    if platform not in (7,8,9,12) or not section or not signature:
        return None
    start,end = section
    if not 0 < start < end <= len(image) or not _signed_simulator_section(image,signature,commands_end,start,end):
        return None
    xml = image[start:end].rstrip(b'\0')
    if not isinstance(plistlib.loads(xml),dict):
        return None
    return struct.pack('>II',MAGIC_ENTITLEMENTS,8+len(xml)) + xml


def _signed_simulator_section(image, signature, commands_end, start, end):
    magic, limit, count = struct.unpack_from('>III',signature)
    if magic != MAGIC_SUPERBLOB or not 12+8*count <= limit <= len(signature):
        return False
    for i in range(count):
        slot, offset = struct.unpack_from('>II',signature,12+8*i)
        if slot != 0 or offset + 40 > limit:
            continue
        magic, length = struct.unpack_from('>II',signature,offset)
        if magic != MAGIC_CODEDIRECTORY or not 40 <= length <= limit-offset:
            return False
        code = signature[offset:offset+length]
        hashes, _, _, code_slots, code_limit = struct.unpack_from('>5I',code,16)
        size, method, _, page_bits = struct.unpack_from('>4B',code,36)
        if (size,method) != (32,2) or not 12 <= page_bits <= 16 or max(end,commands_end) > code_limit:
            return False
        page = 1 << page_bits
        indices = set(range((commands_end+page-1)//page)) | set(range(start//page,(end-1)//page+1))
        if hashes < 40 or max(indices) >= code_slots or hashes + code_slots*size > length:
            return False
        return all(hashlib.sha256(image[index*page:min((index+1)*page,code_limit)]).digest() ==
                   code[hashes+index*size:hashes+(index+1)*size] for index in indices)
    return False


_hashes = {}


def cdhash(host_path):
    """The code's hash as xnu keeps it: its best CodeDirectory (SHA-256 before SHA-1, the primary slot or an alternate one) hashed with its own algorithm, first 20 bytes."""
    if host_path not in _hashes:
        _hashes[host_path] = None
        try:
            with open(host_path, 'rb') as stream: data = _thin(stream.read())
            ncmds = struct.unpack_from('<I', data, 16)[0]; offset = 32; blob = None
            for _ in range(ncmds):
                command, size = struct.unpack_from('<II', data, offset)
                if command == 0x1d: at, length = struct.unpack_from('<II', data, offset + 8); blob = data[at:at + length]
                offset += size
            if blob is not None and struct.unpack_from('>I', blob, 0)[0] == MAGIC_SUPERBLOB:
                best = None
                for index in range(struct.unpack_from('>I', blob, 8)[0]):
                    slot, at = struct.unpack_from('>II', blob, 12 + index * 8)
                    if slot != 0 and not 0x1000 <= slot < 0x1005: continue
                    magic, length = struct.unpack_from('>II', blob, at); directory = blob[at:at + length]
                    if magic != MAGIC_CODEDIRECTORY: continue
                    kind = directory[37]; rank = {1: 1, 3: 2, 2: 3, 4: 4}.get(kind, 0)  # SHA-1, SHA-256 truncated, SHA-256, SHA-384
                    if rank and (best is None or rank > best[0]): best = rank, kind, directory
                if best: _hashes[host_path] = {1: hashlib.sha1, 2: hashlib.sha256, 3: hashlib.sha256, 4: hashlib.sha384}[best[1]](best[2]).digest()[:20]
        except (OSError, struct.error, ValueError, IndexError): pass
    return _hashes[host_path]


def slice_offset(host_path):
    """Offset of the arm64 slice in a fat file, 0 for a thin one (CS_OPS_PIDOFFSET)."""
    try:
        with open(host_path, 'rb') as stream: data = stream.read(4096)
    except OSError: return 0
    magic = struct.unpack_from('>I', data, 0)[0]
    if magic not in (0xcafebabe, 0xcafebabf): return 0
    count = struct.unpack_from('>I', data, 4)[0]; wide = magic == 0xcafebabf; slices = []
    for index in range(count):
        if wide: cputype, subtype, offset, size = struct.unpack_from('>iiQQ', data, 8 + index * 32)
        else: cputype, subtype, offset, size = struct.unpack_from('>iiII', data, 8 + index * 20)
        if cputype == 0x0100000c: slices.append(((subtype & 0xff) != 2, offset))
    return sorted(slices)[0][1] if slices else 0


def _thin(data):
    magic = struct.unpack_from('>I', data, 0)[0]
    if magic in (0xcafebabe, 0xcafebabf):  # fat: the arm64 slice (cputype 0x0100000c), arm64e first if both
        count = struct.unpack_from('>I', data, 4)[0]; wide = magic == 0xcafebabf; slices = []
        for index in range(count):
            if wide: cputype, subtype, offset, size = struct.unpack_from('>iiQQ', data, 8 + index * 32)
            else: cputype, subtype, offset, size = struct.unpack_from('>iiII', data, 8 + index * 20)
            if cputype == 0x0100000c: slices.append(((subtype & 0xff) != 2, offset, size))
        if not slices: raise ValueError('no arm64 slice')
        _, offset, size = sorted(slices)[0]
        return data[offset:offset + size]
    return data


def _parse(data):
    data = _thin(data)
    if struct.unpack_from('<I', data, 0)[0] != 0xfeedfacf: raise ValueError('not a 64-bit Mach-O')
    ncmds = struct.unpack_from('<I', data, 16)[0]; offset = 32; blob = None
    for _ in range(ncmds):
        command, size = struct.unpack_from('<II', data, offset)
        if command == 0x1d:
            dataoff, datasize = struct.unpack_from('<II', data, offset + 8); blob = data[dataoff:dataoff + datasize]
        offset += size
    if blob is None or struct.unpack_from('>I', blob, 0)[0] != MAGIC_SUPERBLOB: return None
    count = struct.unpack_from('>I', blob, 8)[0]; found = {}
    for index in range(count):
        slot, at = struct.unpack_from('>II', blob, 12 + index * 8)
        magic, length = struct.unpack_from('>II', blob, at)
        found.setdefault(slot, blob[at:at + length])
    identity = None
    directory = found.get(0)
    if directory and struct.unpack_from('>I', directory, 0)[0] == MAGIC_CODEDIRECTORY:
        ident = struct.unpack_from('>I', directory, 20)[0]
        identity = directory[ident:directory.index(0, ident)].decode('utf8', 'replace')
    entitlements = found.get(5) if found.get(5) and struct.unpack_from('>I', found[5], 0)[0] == MAGIC_ENTITLEMENTS else None
    der = found.get(7) if found.get(7) and struct.unpack_from('>I', found[7], 0)[0] == MAGIC_DER else None
    # The Mach-O load command may include trailing alignment bytes. Return
    # only the embedded SuperBlob length, never data outside the signature.
    total = struct.unpack_from('>I', blob, 4)[0]
    valid = 12 + 8*count <= total <= len(blob)
    if valid:
        for index in range(count):
            at = struct.unpack_from('>I', blob, 16 + index*8)[0]
            if not 12 + 8*count <= at <= total-8:
                valid = False
                break
            if not 8 <= struct.unpack_from('>I', blob, at+4)[0] <= total-at:
                valid = False
                break
    return dict(identity=identity, entitlements=entitlements, der=der,
                embedded_blob=blob[:total] if valid and identity else None)


def copy_signature_blob(kernel, signed, address, size):
    """CS_OPS_BLOB reads the original signature. It grants no signing status."""
    blob = signed.get('embedded_blob') if signed else None
    if not blob:
        return 22
    if size < 8:
        return 34
    short = size < len(blob)
    data = struct.pack('>II', 0, len(blob)) if short else blob
    if not kernel.writable_pointer(address, len(data)):
        return 14
    kernel.machine.mem_write(address, data)
    return 34 if short else 0


class TaskPaths(dict):
    """A task's known executable paths of other tasks (pid -> path), falling back to the run's registry, so a task can ask about any task of the
    run, as on a Mac. Measured 2026-11-30: real tccd's proc_pidpath_audittoken() of the SimulatorTrampoline service failed "No such process",
    and tccd could not attribute its request. Paths are the host paths each task's kernel knows its executable by, as main_path is."""
    def __getitem__(self, pid):
        # The fork record can still name xpcproxy_sim after exec. Prefer the
        # current image published by the run's registry, with the fork record
        # as a fallback until the new image has registered.
        path = executable_of(pid)
        if path is not None:
            return path
        return super().__getitem__(pid)
    def __contains__(self, pid):
        return dict.__contains__(self, pid) or executable_of(pid) is not None
    def get(self, pid, default=None):
        try: return self[pid]
        except KeyError: return default


def set_responsible(pid, responsible):
    """Record, for the whole run, that `responsible` answers for `pid` (libquarantine call 181)."""
    folder = os.environ.get('LUMENWING_PROC_REGISTRY')
    if not folder: return False
    path = os.path.join(folder, f'responsible-{pid}')
    with open(path + '.new', 'w') as stream: stream.write(str(responsible))
    os.replace(path + '.new', path)
    return True


def responsible_for(pid):
    """The pid responsible for `pid`: itself until one was recorded."""
    folder = os.environ.get('LUMENWING_PROC_REGISTRY')
    try:
        with open(os.path.join(folder, f'responsible-{pid}')) as stream: return int(stream.read())
    except (OSError, TypeError, ValueError): return pid
