"""Write PNGs of the simulator's frames: the GPU readbacks of screen-sized textures in a boot's Metal recordings (LUMENWING_SIM_METAL_RECORD).
Usage: recording-frames.py RECORD_FOLDER OUT_FOLDER [width height]. Picks the first, last and three evenly spaced frames that are not empty.
First run 2026-12-06 (boot ios-standalone-g785he8h): the iOS 27.2 Apple logo, then the logo with the boot progress bar."""
import json,struct,zlib,glob,sys,os
from pathlib import Path
RECORD,OUT=sys.argv[1],Path(sys.argv[2]);OUT.mkdir(parents=True,exist_ok=True)
WIDTH,HEIGHT=(int(sys.argv[3]),int(sys.argv[4])) if len(sys.argv)>4 else (1206,2622)
def png(path,w,h,bgra,stride,scale=2):
    rows=[]
    for y in range(0,h,scale):
        line=bgra[y*stride:y*stride+w*4];px=bytearray()
        for x in range(0,w*4,4*scale):b,g,r,a=line[x:x+4];px+=bytes((r,g,b))
        rows.append(b'\0'+bytes(px))
    W=len(range(0,w,scale));H=len(rows)
    def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d))
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',W,H,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows),6))+chunk(b'IEND',b''))
found=[]
for rec in glob.glob(RECORD+'/metal-*'):
    root=Path(rec)
    for line in (root/'calls.jsonl').read_text().splitlines():
        try:row=json.loads(line)
        except ValueError:break
        if row.get('call')=='texture_get_bytes' and 'readback' in row:
            d=(root/'blobs'/row['readback']['blob']).read_bytes();stride=row['args'][2]['value']
            if len(d)>=stride*HEIGHT and stride>=WIDTH*4:found.append((root.name,len(found),d,stride,len(d)-d.count(0)))
print('readbacks',len(found))
picked=[f for f in found if f[4]>0]
for sel in sorted({0,len(picked)//4,len(picked)//2,3*len(picked)//4,len(picked)-1}):
    if not picked:break
    name,idx,d,stride,nz=picked[sel];p=OUT/f'frame-{sel:03d}-{name}.png';png(p,WIDTH,HEIGHT,d,stride);print(p,'non-zero bytes',nz)
