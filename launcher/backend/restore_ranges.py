"""Fetch the three stored AEA members of the pinned Apple ZIP, without extracting the IPSW."""
from contextlib import contextmanager
import hashlib
import http.client
import os
from pathlib import Path
import re
import stat
import time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler, Request
import zlib


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


open_range = build_opener(NoRedirect).open
BLOCK = 32 * 1024**2
CHUNK = 1024**2


def validate(spec):
    if not spec['FirmwareURL'].startswith('https://updates.cdn-apple.com/'):
        raise ValueError('Expected Apple restore URL')
    members = sorted(spec['members'], key=lambda m: m['dataOffset'])
    if len(members) != 3 or len({m['component'] for m in members}) != 3:
        raise ValueError('Invalid restore member list')
    end = 0
    for m in members:
        if not re.fullmatch(r'[0-9-]+\.dmg\.aea', m['component']):
            raise ValueError('Unexpected member name')
        if m['dataOffset'] < end or m['bytes'] < 4:
            raise ValueError('Invalid restore member range')
        end = m['dataOffset'] + m['bytes']
    if end > spec['archiveBytes']:
        raise ValueError('Restore member outside archive')


def chunks(spec, start, size):
    """Retry broken connections at the first missing byte. Never accept a full response."""
    stop = start + size
    failures = 0
    while start < stop:
        last = min(start + BLOCK, stop) - 1
        request = Request(spec['FirmwareURL'], headers={
            'Range': f'bytes={start}-{last}', 'Accept-Encoding': 'identity',
            'If-Match': spec['etag'],
        })
        try:
            with open_range(request, timeout=45) as response:
                h = response.headers
                if (response.status != 206 or h.get('ETag') != spec['etag']
                        or h.get('Content-Range') != f"bytes {start}-{last}/{spec['archiveBytes']}"
                        or h.get('Content-Length') != str(last - start + 1)
                        or h.get('Content-Encoding', 'identity').lower() != 'identity'):
                    raise ValueError('Apple archive or range response changed. No full download attempted.')
                while start <= last:
                    data = response.read(min(CHUNK, last - start + 1))
                    if not data:
                        raise EOFError('Truncated restore image')
                    start += len(data)
                    yield data
            failures = 0
        except (OSError, EOFError, http.client.HTTPException, URLError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
            failures += 1
            if failures > 4:
                raise
            time.sleep(2**(failures - 1))


def probe(spec):
    """Exercise both boundaries of each remote member without creating files."""
    validate(spec)
    for m in spec['members']:
        start, size = m['dataOffset'], m['bytes']
        sample = min(65536, size)
        if not b''.join(chunks(spec, start, sample)).startswith(b'AEA1'):
            raise ValueError('Expected an AEA image')
        if len(b''.join(chunks(spec, start + size - sample, sample))) != sample:
            raise ValueError('Invalid image end')
        print(m['component'], size, 'bytes, both boundaries OK')
    print(sum(m['bytes'] for m in spec['members']), 'bytes required')


@contextmanager
def workspace(work, spec):
    import fcntl
    validate(spec)
    cache = work / ('.lw-restore-' + hashlib.sha256(spec['etag'].encode()).hexdigest()[:16])
    cache.mkdir(mode=0o700, exist_ok=True)
    info = cache.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('Unsafe restore cache directory')
    fd = os.open(cache, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another restore is already running') from None
        yield cache
    finally:
        os.close(fd)


def download(spec, member, cache, report):
    """Check the cached prefix and the new bytes together before the decoder sees them."""
    target = cache / member['component']
    size = member['bytes']
    crc = count = 0
    header = b''
    digests = {a: hashlib.new(a) for a in ('sha256', 'sha384') if a in member}

    def feed(data, phase):
        nonlocal crc, count, header
        if len(header) < 4:
            header += data[:4-len(header)]
        crc = zlib.crc32(data, crc)
        for digest in digests.values():
            digest.update(data)
        count += len(data)
        report(count, phase)

    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(target, flags, 0o600), 'r+b') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise ValueError('Unsafe restore cache file')
        if info.st_size > size:
            file.truncate(0)
        while data := file.read(CHUNK):
            feed(data, "cache")
        if count < size:
            report(count, "download")
        for data in chunks(spec, member['dataOffset'] + count, size - count):
            file.write(data)
            feed(data, "download")
        file.flush()
        if (count != size or header != b'AEA1' or f'{crc:08x}' != member['crc32']
                or any(d.hexdigest() != member[a] for a, d in digests.items())):
            target.unlink()
            raise ValueError('Invalid image. Cleared the damaged cache entry for ' + member['component'])
    return target
