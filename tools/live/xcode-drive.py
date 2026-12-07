#!/usr/bin/env python3
"""Drive a live Xcode run without the person's mouse or keyboard (run in WSL).

  xcode-drive.py RUN_NAME shot [OUT.png]          the frame on screen now (needs the presenter's snapshot thread)
  xcode-drive.py RUN_NAME click-window ID X Y    click directly in one native Xcode window
  xcode-drive.py RUN_NAME shot-window ID OUT.png   save just that window's frame
  xcode-drive.py RUN_NAME click X Y               left click at window point X,Y (top-left origin, window pixels)
  xcode-drive.py RUN_NAME key VK [VK ...]         Mac virtual key codes (36 return, 53 escape, 48 tab, 49 space)
  xcode-drive.py RUN_NAME stop                    what stopped Xcode, if it stopped (error and the last WindowServer requests)

RUN_NAME is the -Name given to tools/live/xcode-live.ps1; the run folder is ..\\lumenwing-runs\\live\\RUN_NAME on Windows.
Events go to the source's input folder in the format capture-profiled-source.py's scripted input uses.
"""
import json,struct,sys,time,zlib
from pathlib import Path
runs=Path('/mnt/c/Users/ekfb2/projects/lumenwing-runs/live')
name,command,*rest=sys.argv[1:]
run=runs/name
receipt=json.loads((run/'labelled-live-processes.json').read_text())
source=Path(receipt['source'])

def png(path,width,height,bgra):
    rows=b''.join(b'\0'+bytes(bgra[y*width*4:(y+1)*width*4]) for y in range(height))
    # BGRA -> RGBA per row (skip filter byte)
    out=bytearray(rows)
    for y in range(height):
        base=y*(width*4+1)+1
        out[base:base+width*4:4],out[base+2:base+width*4:4]=rows[base+2:base+width*4:4],rows[base:base+width*4:4]
    chunk=lambda kind,data:struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(bytes(out),3))+chunk(b'IEND',b''))

display=(source/'capture/windows.json').exists() and json.loads((run/'processes.json').read_text()).get('display',True)
def send(kind,x,y,target=None,**fields):
    commit=json.loads((source/'capture/1-commit.json').read_text());window=commit['window_mapping']
    # Display runs: X,Y are display points and the source hit-tests (window 0x7fffffff); otherwise Xcode's first window.
    event=dict(event=kind,x=x,y=y,window=target if target is not None else (0x7fffffff if display else window['window']),source_token=commit['source_token'],source_epoch=commit['source_epoch'],at=time.time(),**fields)
    temporary=source/'input'/f'{time.time_ns()}.tmp'
    temporary.write_text(json.dumps(event));temporary.rename(temporary.with_suffix('.json'))
    time.sleep(.08)

if command in ('shot','shot-window'):
    snaps=run/'snapshots';request=snaps/'request'
    before=(snaps/'latest.json').stat().st_mtime if (snaps/'latest.json').exists() else 0
    request.touch()
    for _ in range(50):
        if not request.exists() and (snaps/'latest.json').exists() and (snaps/'latest.json').stat().st_mtime>before:break
        time.sleep(.2)
    else:raise SystemExit('no snapshot: is the presenter running with its snapshot thread?')
    meta=json.loads((snaps/'latest.json').read_text())
    pixels=(snaps/'latest.bgra').read_bytes()
    if command=='shot-window':
        ident=int(rest.pop(0),0)
        tile=next((tile for tile in meta.get('window_tiles',[]) if tile['window']==ident),None)
        if tile is None:raise SystemExit(f'No tile for live window {ident}')
        row=meta['width']*4
        left=tile['x']*4
        pixels=b''.join(pixels[i*row+left:i*row+left+tile['width']*4] for i in range(tile['y'],tile['y']+tile['height']))
        meta.update(width=tile['width'],height=tile['height'])
    out=rest[0] if rest else str(run/'latest.png')
    png(out,meta['width'],meta['height'],pixels)
    print(out,meta['width'],meta['height'],'sample',meta.get('sample'))
elif command in ('click','click-window'):
    target=int(rest.pop(0),0) if command=='click-window' else None
    x,y=float(rest[0]),float(rest[1])
    send('mouse-moved',x,y,target=target)
    send('left-down',x,y,target=target,clicks=1)
    send('left-up',x,y,target=target,clicks=1)
    print('clicked',x,y)
elif command=='key':
    for vk in rest:
        send('key-down',0,0,vk=int(vk,0));send('key-up',0,0,vk=int(vk,0))
    print('keys',rest)
elif command=='stop':
    stop=source/'live/stop.json'
    if not stop.exists():print('running');raise SystemExit
    s=json.loads(stop.read_text());print(s.get('error'));print('last requests',[r['id'] for r in (s.get('windowServerRequests') or [])][-8:])
