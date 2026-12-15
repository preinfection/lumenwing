"""Optional native scanner for large WSL dyld alias tries."""

import ctypes
from functools import cache
import os
import stat
import struct
import sys

try:
    from _sha2 import sha256
except ImportError:
    from hashlib import sha256


@cache
def scanner():
    if not sys.platform.startswith('linux') or sys.byteorder != 'little':
        return None
    try:
        with open(os.path.splitext(__file__)[0] + '.c', 'rb') as stream:
            source = stream.read()
        digest = sha256(source).hexdigest()
        # WSL cleans /tmp at a cold start. Keep reviewed helpers in an owned
        # persistent cache so unchanged helpers survive those cold starts.
        directory = os.environ.get('LUMENWING_NATIVE_HELPER_CACHE') or os.path.join(
            os.path.expanduser('~'), '.cache', 'lumenwing', 'native-helpers')
        if not os.path.isabs(directory):
            return None
        os.makedirs(directory, mode=0o700, exist_ok=True)
        owner = os.lstat(directory)
        if not stat.S_ISDIR(owner.st_mode) or owner.st_uid != os.getuid() or owner.st_mode & 0o077:
            return None
        library = os.path.join(directory, f'cache-trie-{os.uname().machine}-{digest[:20]}.so')
        if not os.path.lexists(library):
            build(library, source)
        metadata = os.lstat(library)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
            return None
        native = ctypes.CDLL(library)
        native.macrun_cache_trie_abi.argtypes = []
        native.macrun_cache_trie_abi.restype = ctypes.c_uint32
        native.macrun_cache_trie_source_sha256.argtypes = []
        native.macrun_cache_trie_source_sha256.restype = ctypes.c_char_p
        if native.macrun_cache_trie_abi() != 1 or native.macrun_cache_trie_source_sha256() != digest.encode('ascii'):
            return None
        scan = native.macrun_scan_cache_trie
        scan.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        scan.restype = ctypes.c_size_t
        scan._lumenwing_receipt = dict(library=library,abi=1,source_sha256=digest)
        return scan
    except (OSError, AttributeError):
        return None


def build(library, source):
    import fcntl
    from pathlib import Path
    import subprocess
    import tempfile

    library = Path(library)
    directory = library.parent
    with (directory / 'build.lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if library.is_file():
            return
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
            partial = Path(handle.name)
        try:
            definition='-DMACRUN_SOURCE_SHA256="'+sha256(source).hexdigest()+'"'
            subprocess.run(['cc', '-x', 'c', '-O2', '-shared', '-fPIC', definition, '-o', str(partial), '-'],
                           input=source, capture_output=True, check=True, timeout=20)
            partial.replace(library)
        except subprocess.SubprocessError as error:
            raise OSError('could not build native cache scanner') from error
        finally:
            partial.unlink(missing_ok=True)


def records(data, count):
    """Return absolute path/index pairs, or None to use the Python decoder."""
    scan = scanner()
    if scan is None:
        return None
    output = ctypes.create_string_buffer(min(max(256, len(data) * 8), 4 * 1024 * 1024))
    used = scan(data, len(data), count, output, len(output))
    if used > len(output):
        return None
    data = ctypes.string_at(output, used)

    def read():
        pos = 0
        while pos < used:
            index, length = struct.unpack_from('<II', data, pos)
            start = pos + 8
            pos = start + length
            yield data[start:pos].decode('ascii'), index

    return read()
