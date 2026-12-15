"""Independent table-driven little-endian parser. No kernel imports.

Layouts follow the supplied Darwin contract, including the reserved ERROR
space when an error field was requested but omitted on success.
"""
from struct import unpack_from

RETURNED = 1 << 31
ERROR = 1 << 29
PROTECTION = 1 << 30
COMMON = [
    (1, 'name', 'ref'), (2, 'dev', 'I'), (4, 'fsid', '2I'), (8, 'type', 'I'),
    (32, 'object', 'Q'), (64, 'permanent', 'Q'),
    (512, 'birth', 'qq'), (1024, 'modified', 'qq'), (2048, 'changed', 'qq'),
    (4096, 'accessed', 'qq'), (16384, 'finder', '32s'),
    (32768, 'uid', 'I'), (65536, 'gid', 'I'), (131072, 'mode', 'I'),
    (262144, 'flags', 'I'), (2097152, 'access', 'I'), (1 << 25, 'id', 'Q'),
    (1 << 26, 'parent', 'Q'), (1 << 27, 'path', 'ref')]
VOLUME = [
    (1, 'fstype', 'I'), (2, 'signature', 'I'), (4, 'size', 'q'), (8, 'free', 'q'),
    (16, 'available', 'q'), (1 << 23, 'used', 'q'), (32, 'min', 'q'), (64, 'clump', 'q'),
    (128, 'io', 'I'), (4096, 'mount', 'ref'), (8192, 'label', 'ref'),
    (16384, 'mount_flags', 'I'), (32768, 'device', 'ref'), (1 << 17, 'caps', '8I'),
    (1 << 18, 'uuid', '16s'), (1 << 19, 'ext_flags', 'I'), (1 << 28, 'quota', 'q'),
    (1 << 29, 'reserved', 'q'), (1 << 30, 'valid', '10I'),
    (1 << 20, 'type_name', 'ref'), (1 << 21, 'subtype', 'I'), (1 << 22, 'owner', 'I')]
DIR = [(1, 'links', 'I'), (2, 'entries', 'I'), (4, 'mountpoint', 'I'),
       (8, 'allocated', 'q'), (16, 'block', 'I'), (32, 'length', 'q')]
FILE = [(1, 'links', 'I'), (2, 'total', 'q'), (4, 'allocated', 'q'), (8, 'block', 'I'),
        (32, 'rdev', 'I'), (512, 'length', 'q'), (1024, 'data_allocated', 'q'),
        (4096, 'resource', 'q'), (8192, 'resource_allocated', 'q')]
EXT = [(32, 'no_firmlink', 'ref')]


def decode(data, masks, directory, options=0, *, bulk=False):
    import struct
    assert len(data) >= 4 and unpack_from('<I', data)[0] == len(data)
    fields, refs, cursor = {}, [], 4
    def read(fmt):
        nonlocal cursor
        n = struct.calcsize('<'+fmt)
        assert cursor+n <= len(data)
        values = unpack_from('<'+fmt, data, cursor)
        cursor += n
        return values[0] if len(values) == 1 else values

    c, v, d, f, x = masks
    gap = bool(c & RETURNED and c & ERROR and not options & 8)
    expected = (c & ~PROTECTION & (~ERROR if gap else -1), v & ~RETURNED,
                d if directory else 0, 0 if directory else f, x)
    if c & RETURNED:
        fields['returned'] = read('5I')
        assert fields['returned'] == expected
    if expected[0] & ERROR:
        assert read('I') == 0
    for mask, table in zip(expected, (COMMON, VOLUME, DIR, FILE, EXT)):
        for bit, label, fmt in table:
            if not bit & mask:
                continue
            mask ^= bit
            if fmt == 'ref':
                base = cursor
                offset, size = read('iI')
                refs.append((label, base+offset, size))
            else:
                fields[label] = read(fmt)
        if table is COMMON:
            assert not mask & ~(RETURNED | ERROR)
            if c & PROTECTION and options & 8:
                assert read('I') == 0
        else:
            assert not mask
    if gap:
        assert read('I') == 0
    fields['fixed_end'] = cursor
    for label, start, size in refs:
        assert start == cursor and size > 0 and start+size <= len(data)
        raw = data[start:start+size]
        assert raw.endswith(b'\0') and b'\0' not in raw[:-1]
        fields[label] = raw[:-1].decode('utf8', 'surrogateescape')
        cursor = (start+size+3) & ~3
        assert not any(data[start+size:cursor])
    assert cursor == len(data) or (bulk and len(data) == (cursor+7)&~7 and not any(data[cursor:]))
    return fields


def records(data):
    at = 0
    while at < len(data):
        assert at % 8 == 0 and at+4 <= len(data)
        size = unpack_from('<I', data, at)[0]
        assert size >= 24 and size % 4 == 0 and at+size <= len(data)
        yield data[at:at+size]
        at += size
