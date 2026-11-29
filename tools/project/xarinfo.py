"""Print PackageInfo (and the TOC file list) of flat .pkg (xar) archives. Usage: xarinfo.py <pkg>..."""
import struct, sys, zlib, re
import xml.etree.ElementTree as ET
for path in sys.argv[1:]:
    f = open(path, 'rb'); h = f.read(28)
    magic, hsize, ver, tc, tu, ck = struct.unpack('>4sHHQQI', h)
    f.seek(hsize); toc = zlib.decompress(f.read(tc)); heap = hsize + tc
    root = ET.fromstring(toc)
    print('==', path.rsplit('/', 1)[-1], [e.findtext('name') for e in root.iter('file')][:12])
    for e in root.iter('file'):
        if e.findtext('name') != 'PackageInfo': continue
        d = e.find('data'); off, ln = int(d.findtext('offset')), int(d.findtext('length'))
        f.seek(heap + off); raw = f.read(ln)
        enc = d.find('encoding').get('style') if d.find('encoding') is not None else ''
        if 'gzip' in enc: raw = zlib.decompress(raw)
        elif 'bzip2' in enc: import bz2; raw = bz2.decompress(raw)
        print(raw.decode(errors="replace")[:int(__import__("os").environ.get("XLEN","1500"))])
