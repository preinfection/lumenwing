"""List and print the install scripts inside a flat .pkg (Scripts is a gzip'd cpio). Usage: pkgscripts.py <pkg> [name substring]"""
import gzip, struct, sys, zlib
import xml.etree.ElementTree as ET
pkg = sys.argv[1]; want = sys.argv[2] if len(sys.argv) > 2 else None
f = open(pkg, 'rb'); magic, hsize, ver, tc, tu, ck = struct.unpack('>4sHHQQI', f.read(28))
f.seek(hsize); root = ET.fromstring(zlib.decompress(f.read(tc))); heap = hsize + tc
d = next(e for e in root.iter('file') if e.findtext('name') == 'Scripts').find('data')
f.seek(heap + int(d.findtext('offset'))); data = gzip.decompress(f.read(int(d.findtext('length'))))
pos = 0
while pos < len(data):
    h = data[pos:pos + 76]
    if h[:6] != b'070707': break
    mode = int(h[18:24], 8); namesize = int(h[59:65], 8); size = int(h[65:76], 8)
    name = data[pos + 76:pos + 76 + namesize - 1].decode(); pos += 76 + namesize; body = data[pos:pos + size]; pos += size
    if name == 'TRAILER!!!': break
    print(f'-- {name} ({size} bytes, mode {mode:o})')
    if want and want in name: print(body.decode('utf8', 'replace')[:6000])
