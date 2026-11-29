"""PNG of the latest frame a running follow renderer has drawn. Usage: snap.py <render out dir> <png>"""
import json, sys, zlib, struct
from pathlib import Path
out, png = Path(sys.argv[1]), sys.argv[2]
h = json.loads((out / 'frames/current.json').read_text()); W, H, S = h['width'], h['height'], h['stride']
px = (out / 'frames' / h['frame']).read_bytes()
rows = bytearray()
for y in range(H):
    row = bytearray(px[y * S:y * S + W * 4]); row[0::4], row[2::4] = row[2::4], row[0::4]
    rows += b'\0' + row
def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
Path(png).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(bytes(rows), 6)) + chunk(b'IEND', b''))
st = json.loads((out / 'status.json').read_text())
print('png', W, H, 'source commit', h.get('source_commit'), 'status', st.get('status'), str(st.get('error', ''))[:300])
