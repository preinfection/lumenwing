"""Reuse real clang-stat-cache output for the same installed, read-only SDK."""
import hashlib
import os
import stat
import struct
import tempfile


def cache_file(directory, sdk, spelling, tool):
    # Clang stores the exact SDK spelling in the header. The resolved path
    # alone cannot distinguish the versioned and unversioned SDK aliases.
    digest = hashlib.sha256(b'lumenwing-sdk-stat-v2')
    def record(name, info):
        digest.update(os.fsencode(name) + b'\0')
        digest.update(struct.pack('<QQQQQQ', info.st_dev, info.st_ino, info.st_mode,
                                  info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    record(os.path.realpath(tool), os.stat(tool))
    record(spelling, os.stat(sdk))
    base = os.path.realpath(sdk)
    digest.update(os.fsencode(base) + b'\0')
    def walk(path):
        with os.scandir(path) as items:
            for entry in sorted(items, key=lambda item: item.name):
                info = entry.stat(follow_symlinks=False)
                record(entry.name, info)
                if stat.S_ISDIR(info.st_mode):
                    walk(entry.path)
                    digest.update(b'\0')
                elif stat.S_ISLNK(info.st_mode):
                    # All links in this tree are checked in the same walk.
                    # A downward relative link can only leave through another
                    # link, which gets its own check. Avoid resolving the SDK's
                    # long prefix for every Versions/Current framework alias.
                    link = os.readlink(entry.path)
                    if not os.path.isabs(link) and '..' not in link.split(os.sep):
                        continue
                    target = os.path.realpath(entry.path)
                    if os.path.commonpath([base, target]) != base:
                        raise ValueError('SDK link leaves installed tree')
    walk(base)
    return os.path.join(directory, 'sdk-v2-' + digest.hexdigest())


def read_cache(path, spelling):
    with open(path, 'rb') as stream:
        data = stream.read(128 * 1024 * 1024 + 1)
    if not 24 < len(data) <= 128 * 1024 * 1024 or data[:4] != b'Stat':
        raise ValueError('invalid SDK stat cache')
    if not data.startswith(os.fsencode(spelling) + b'\0', 20):
        raise ValueError('SDK path mismatch')
    offset = int.from_bytes(data[4:8], 'little')
    if not 20 + len(os.fsencode(spelling)) < offset < len(data) - 8:
        raise ValueError('truncated SDK stat cache')
    return data


def atomic_copy(data, path):
    folder = os.path.dirname(path)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
        tmp = stream.name
        try:
            stream.write(data)
            stream.close()
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def publish(output, store, spelling):
    data = read_cache(output, spelling)
    os.makedirs(os.path.dirname(store), mode=0o700, exist_ok=True)
    atomic_copy(data, store)
    atomic_copy(hashlib.sha256(data).digest(), store + '.sha256')


def restore(output, store, spelling):
    data = read_cache(store, spelling)
    with open(store + '.sha256', 'rb') as stream:
        if stream.read(33) != hashlib.sha256(data).digest():
            return False
    if os.path.lexists(output):
        if not stat.S_ISREG(os.lstat(output).st_mode):
            return False
        with open(output, 'rb') as stream:
            if stream.read(len(data) + 1) == data:
                return True
    atomic_copy(data, output)
    return True
