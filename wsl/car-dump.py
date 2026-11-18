#!/usr/bin/env python3
"""Dump an asset catalog (Assets.car): facet names, their renditions and how
each rendition's image is stored. Original tool for inspecting the format
macrun's Assets.car reader handles.

usage: car-dump.py <Assets.car> [name-filter]
"""
import struct, sys

RENDITION_ATTRS = {1: 'element', 2: 'part', 3: 'size', 4: 'direction', 6: 'value', 7: 'appearance',
                   8: 'dim1', 9: 'dim2', 10: 'state', 11: 'layer', 12: 'scale', 13: 'localization',
                   14: 'presentation', 15: 'idiom', 16: 'subtype', 17: 'identifier', 18: 'previousValue',
                   19: 'previousState', 20: 'sizeClassH', 21: 'sizeClassV', 22: 'memoryClass',
                   23: 'graphicsClass', 24: 'displayGamut', 25: 'deploymentTarget', 26: 'glyphWeight',
                   27: 'glyphSize'}


class Bom:
    def __init__(self, b):
        if b[:8] != b'BOMStore':
            raise SystemExit('not a BOM store')
        self.b = b
        (ver, nblocks, ioff, ilen, voff, vlen) = struct.unpack_from('>6I', b, 8)
        n = struct.unpack_from('>I', b, ioff)[0]
        self.blocks = [struct.unpack_from('>II', b, ioff + 4 + 8 * k) for k in range(n)]
        cnt = struct.unpack_from('>I', b, voff)[0]
        self.vars, i = {}, voff + 4
        for _ in range(cnt):
            idx, ln = struct.unpack_from('>IB', b, i); i += 5
            self.vars[b[i:i + ln].decode()] = idx; i += ln

    def block(self, idx):
        a, ln = self.blocks[idx]
        return self.b[a:a + ln]

    def tree(self, name):
        """(key bytes, value bytes) for every leaf entry of a BOM tree"""
        t = self.block(self.vars[name])
        assert t[:4] == b'tree', t[:4]
        child = struct.unpack_from('>I', t, 8)[0]
        node = child
        while True:  # walk down to the leftmost leaf
            p = self.block(node)
            leaf, count = struct.unpack_from('>HH', p, 0)
            if leaf:
                break
            node = struct.unpack_from('>I', p, 12)[0]
        out = []
        while node:
            p = self.block(node)
            leaf, count, fwd, back = struct.unpack_from('>HHII', p, 0)
            for k in range(count):
                vi, ki = struct.unpack_from('>II', p, 12 + 8 * k)
                out.append((self.block(ki), self.block(vi)))
            node = fwd
        return out


def parse_car(path):
    bom = Bom(open(path, 'rb').read())
    kf = bom.block(bom.vars['KEYFORMAT'])
    tag, ver, cnt = struct.unpack_from('<4sII', kf, 0)
    keyformat = list(struct.unpack_from(f'<{cnt}I', kf, 12))
    facets = {}
    for k, v in bom.tree('FACETKEYS'):
        name = k.decode('utf8', 'replace')
        hx, hy, n = struct.unpack_from('<HHH', v, 0)
        attrs = dict(struct.unpack_from('<HH', v, 6 + 4 * j) for j in range(n))
        facets[name] = attrs
    renditions = []
    for k, v in bom.tree('RENDITIONS'):
        key = struct.unpack_from(f'<{len(keyformat)}H', k, 0)
        attrs = dict(zip(keyformat, key))
        (tag, ver, flags, w, h, scale, pixfmt, cs) = struct.unpack_from('<4sIIIIIII', v, 0)
        name = v[40:40 + 128].split(b'\0')[0].decode('utf8', 'replace')
        tlvlen, _, _, rlen = struct.unpack_from("<4I", v, 168)
        payload = v[184 + tlvlen:184 + tlvlen + rlen]
        ptag = payload[:4][::-1].decode('latin1') if len(payload) >= 4 else ''
        extra = ''
        if ptag == 'CELM':
            _, cver, ctype, clen = struct.unpack_from('<4sIII', payload, 0)
            extra = f'compression {ctype} len {clen} first {payload[16:20]!r}'
        elif ptag == 'RAWD':
            _, rver, rl = struct.unpack_from('<4sII', payload, 0)
            extra = f'raw {rl} bytes {payload[12:16]!r}'
        renditions.append(dict(attrs=attrs, csi=tag[::-1].decode(), w=w, h=h, scale=scale / 100,
                               fmt=struct.pack('<I', pixfmt)[::-1].decode('latin1'), name=name,
                               payload=ptag, extra=extra))
    return keyformat, facets, renditions


if __name__ == '__main__':
    keyformat, facets, renditions = parse_car(sys.argv[1])
    flt = sys.argv[2] if len(sys.argv) > 2 else ''
    print('keyformat:', [RENDITION_ATTRS.get(a, a) for a in keyformat])
    for name, attrs in sorted(facets.items()):
        if flt.lower() not in name.lower():
            continue
        ident = attrs.get(17)
        print(f'{name}: identifier {ident}')
        for r in renditions:
            if r['attrs'].get(17) == ident:
                print(f"    {r['name']} {r['w']}x{r['h']} @{r['scale']}x fmt {r['fmt']} {r['payload']} {r['extra']}"
                      f" appearance {r['attrs'].get(7)} idiom {r['attrs'].get(15)}")
