"""Export a follower's real rendered frames as PNGs plus a timing list (each frame's source commit and the moment Xcode made it).
Usage: gifprep.py <follow dir> <run dir> <out dir>"""
import glob, json, os, struct, sys, zlib
fol, run, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
rows = []
for p in glob.glob(f'{fol}/frame-*-receipt.json'):
    r = json.load(open(p)); rows.append(r)
rows.sort(key=lambda r: r['sequence'])
def png(path, W, H, S, px):
    raw = bytearray()
    for y in range(H):
        row = bytearray(px[y * S:y * S + W * 4]); row[0::4], row[2::4] = row[2::4], row[0::4]; raw += b'\0' + row
    c = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + c(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + c(b'IDAT', zlib.compress(bytes(raw), 6)) + c(b'IEND', b''))
timing = []
for r in rows:
    name = r.get('frame') or r.get('name')
    m = json.load(open(f"{run}/capture/{r['source_commit']}-commit.json"))
    W, H, S = r['width'], r['height'], r.get('stride', r['width'] * 4)
    px = open(f'{fol}/frames/{name}', 'rb').read()
    fn = f"f{r['sequence']:04d}.png"; png(f'{out}/{fn}', W, H, S, px)
    timing.append(dict(file=fn, commit=r['source_commit'], sha256=r['sha256'], t=m['source_received_ns'] / 1e9))
json.dump(timing, open(f'{out}/timing.json', 'w'), indent=1)
print(len(timing), 'frames', timing[0]['t'] if timing else None, timing[-1]['t'] if timing else None)
