"""What Apple's installer puts on disk for a flat .pkg: the Payload (gzip'd cpio, odc or newc) unpacked at the package's
install location. Scripts are not run. Usage: pkgextract.py <pkg> <dest root> <install prefix, e.g. / or Library/Apple>"""
import os, stat, struct, sys, zlib, io, gzip
import xml.etree.ElementTree as ET
pkg, dest, prefix = sys.argv[1], sys.argv[2], sys.argv[3].strip('/')
f = open(pkg, 'rb'); magic, hsize, ver, tc, tu, ck = struct.unpack('>4sHHQQI', f.read(28))
f.seek(hsize); root = ET.fromstring(zlib.decompress(f.read(tc))); heap = hsize + tc
d = next(e for e in root.iter('file') if e.findtext('name') == 'Payload').find('data')
f.seek(heap + int(d.findtext('offset'))); raw = f.read(int(d.findtext('length')))
if raw[:4] == b'pbzx':
    # Apple pbzx: magic, u64 chunk size, then per chunk u64 flags + u64 length + data (xz stream, or stored when length == chunk size).
    import lzma
    pos, out = 12, bytearray()
    while pos < len(raw):
        flags, length = struct.unpack_from('>QQ', raw, pos); pos += 16
        chunk = raw[pos:pos + length]; pos += length
        out += lzma.decompress(chunk) if chunk[:6] == b'\xfd7zXZ\x00' else chunk
    data = bytes(out)
else:
    data = gzip.decompress(raw)
base = os.path.join(dest, prefix); os.makedirs(base, exist_ok=True)
pos, n, links = 0, 0, 0
while pos < len(data):
    if data[pos:pos + 6] == b'070707':
        h = data[pos:pos + 76]; mode = int(h[18:24], 8); namesize = int(h[59:65], 8); filesize = int(h[65:76], 8)
        name = data[pos + 76:pos + 76 + namesize - 1].decode(); pos += 76 + namesize; body = data[pos:pos + filesize]; pos += filesize
    elif data[pos:pos + 6] in (b'070701', b'070702'):
        h = data[pos:pos + 110]; fld = [int(h[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
        mode, filesize, namesize = fld[1], fld[6], fld[11]
        name = data[pos + 110:pos + 110 + namesize - 1].decode(); pos = (pos + 110 + namesize + 3) & ~3
        body = data[pos:pos + filesize]; pos = (pos + filesize + 3) & ~3
    else: raise SystemExit(f'bad cpio header at {pos}: {data[pos:pos+8]!r}')
    if name == 'TRAILER!!!': break
    rel = os.path.normpath(name).lstrip('./') if name not in ('.', './') else ''
    if rel.startswith('..'): raise SystemExit(f'unsafe path {name}')
    out = os.path.join(base, rel) if rel else base
    t = stat.S_IFMT(mode)
    if t == stat.S_IFDIR: os.makedirs(out, exist_ok=True)
    elif t == stat.S_IFLNK:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.lexists(out): os.remove(out)
        os.symlink(body.decode(), out); links += 1
    elif t == stat.S_IFREG:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, 'wb') as w: w.write(body)
        os.chmod(out, mode & 0o7777); n += 1
print(f'{os.path.basename(pkg)}: {n} files, {links} links -> {base}')
