#!/usr/bin/env python3
"""Dump a NIBArchive (binary nib) file: objects with their class and key/value
pairs. Original tool for inspecting the format macrun's decoder reads.

usage: nibarchive-dump.py <file> [max-objects]
"""
import struct, sys

TYPES = {0: 'int8', 1: 'int16', 2: 'int32', 3: 'int64', 4: 'false', 5: 'true',
         6: 'float', 7: 'double', 8: 'data', 9: 'nil', 10: 'object'}


def varint(b, i):
    """7-bit little-endian groups; a set high bit marks the LAST byte."""
    v = shift = 0
    while True:
        c = b[i]; i += 1
        v |= (c & 0x7f) << shift
        shift += 7
        if c & 0x80:
            return v, i


def parse(b):
    if b[:10] != b'NIBArchive':
        raise SystemExit('not a NIBArchive')
    fmt, coder = struct.unpack_from('<II', b, 10)
    (no, oo, nk, ko, nv, vo, nc, co) = struct.unpack_from('<8I', b, 18)
    objs, i = [], oo
    for _ in range(no):
        c, i = varint(b, i); f, i = varint(b, i); n, i = varint(b, i)
        objs.append((c, f, n))
    keys, i = [], ko
    for _ in range(nk):
        n, i = varint(b, i); keys.append(b[i:i + n].decode('utf8', 'replace')); i += n
    vals, i = [], vo
    for _ in range(nv):
        k, i = varint(b, i); t = b[i]; i += 1
        if t == 0: v = struct.unpack_from('<b', b, i)[0]; i += 1
        elif t == 1: v = struct.unpack_from('<h', b, i)[0]; i += 2
        elif t == 2: v = struct.unpack_from('<i', b, i)[0]; i += 4
        elif t == 3: v = struct.unpack_from('<q', b, i)[0]; i += 8
        elif t == 4: v = False
        elif t == 5: v = True
        elif t == 6: v = struct.unpack_from('<f', b, i)[0]; i += 4
        elif t == 7: v = struct.unpack_from('<d', b, i)[0]; i += 8
        elif t == 8: n, i = varint(b, i); v = b[i:i + n]; i += n
        elif t == 9: v = None
        elif t == 10: v = ('obj', struct.unpack_from('<I', b, i)[0]); i += 4
        else: raise SystemExit(f'unknown value type {t} at {i}')
        vals.append((keys[k], t, v))
    classes, i = [], co
    for _ in range(nc):
        n, i = varint(b, i); extra, i = varint(b, i)
        fallbacks = list(struct.unpack_from(f'<{extra}i', b, i)); i += 4 * extra
        classes.append((b[i:i + n].rstrip(b'\0').decode(), fallbacks)); i += n
    return dict(format=fmt, coder=coder, objects=objs, keys=keys, values=vals, classes=classes)


if __name__ == '__main__':
    a = parse(open(sys.argv[1], 'rb').read())
    lim = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    print(f"format {a['format']} coder {a['coder']}: {len(a['objects'])} objects, {len(a['keys'])} keys, "
          f"{len(a['values'])} values, {len(a['classes'])} classes")
    for idx, (c, f, n) in enumerate(a['objects'][:lim]):
        cls, fb = a['classes'][c]
        print(f"#{idx} {cls}{' fallback ' + str(fb) if fb else ''}")
        for k, t, v in a['values'][f:f + n]:
            if t == 8 and isinstance(v, bytes):
                v = repr(v[:40]) + (f'...({len(v)})' if len(v) > 40 else '')
            print(f"    {k} = {TYPES[t]} {v}")
