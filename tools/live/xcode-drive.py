#!/usr/bin/env python3
"""Drive a live Xcode run without the person's mouse or keyboard (run in WSL).

  xcode-drive.py RUN_NAME shot [OUT.png]          the frame on screen now (needs the presenter's snapshot thread)
  xcode-drive.py RUN_NAME click-window ID X Y    click directly in one native Xcode window
  xcode-drive.py RUN_NAME move-window ID X Y     hover inside a window to reveal contextual controls
  xcode-drive.py RUN_NAME shot-window ID OUT.png   save just that window's frame
  xcode-drive.py RUN_NAME click X Y               left click at window point X,Y (top-left origin, window pixels)
  xcode-drive.py RUN_NAME key VK [VK ...]         Windows virtual key codes (13 return, 27 escape, 9 tab, 32 space)
  xcode-drive.py RUN_NAME key-window ID VK [CHARS] [FLAGS]  one targeted key, with native NSEvent modifier flags
  xcode-drive.py RUN_NAME type-window ID TEXT    type ASCII source text into the observed editor window
  xcode-drive.py RUN_NAME open-workspace ID PATH   open a guest .xcworkspace using Xcode's workspace document type
  xcode-drive.py RUN_NAME shot-window ID OUT.png --viewer NAME   snapshot a reconnected presenter for the same source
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
    viewer=run
    if len(rest)>=2 and rest[-2]=='--viewer':
        viewer=(run/rest[-1]).resolve()
        if viewer.parent!=run.resolve() or json.loads((viewer/'recovery.json').read_text())['source']!=str(source):
            raise SystemExit('Viewer does not belong to this run')
        rest=rest[:-2]
    snaps=viewer/'snapshots';request=snaps/'request'
    before=(snaps/'latest.json').stat().st_mtime if (snaps/'latest.json').exists() else 0
    request.touch()
    for _ in range(50):
        if not request.exists() and (snaps/'latest.json').exists() and (snaps/'latest.json').stat().st_mtime>before:break
        time.sleep(.2)
    else:raise SystemExit('no snapshot: is the presenter running with its snapshot thread?')
    meta=json.loads((snaps/'latest.json').read_text())
    if viewer!=run and meta.get('source_epoch')!=json.loads((source/'capture/capture-format.json').read_text())['source_epoch']:
        raise SystemExit('Recovered viewer and current source epochs differ')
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
elif command=='open-workspace':
    from pathlib import PurePosixPath
    target=int(rest[0],0)
    path=PurePosixPath(rest[1])
    if not path.is_absolute() or '..' in path.parts or path.suffix!='.xcworkspace' or path.root!='/':
        raise SystemExit('Expected an absolute guest .xcworkspace path')
    send('open-document',0,0,target=target,path=str(path),typed=True,type='com.apple.dt.document.workspace')
    print('Requested workspace',path,'from window',target)
elif command=='move-window':
    target,x,y=int(rest[0],0),float(rest[1]),float(rest[2])
    send('mouse-moved',x,y,target=target)
    print('hovered',target,x,y)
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
elif command=='key-window':
    target=int(rest[0],0);vk=int(rest[1],0);chars=rest[2] if len(rest)>2 else '';flags=int(rest[3],0) if len(rest)>3 else 0
    send('key-down',0,0,target=target,vk=vk,chars=chars,flags=flags)
    send('key-up',0,0,target=target,vk=vk,chars=chars,flags=flags)
    print('key',vk,'window',target)
elif command=='type-window':
    target=int(rest[0],0);text=rest[1];shift=0x20000
    punctuation={plain:(vk,0) for plain,vk in zip(' ;=,-./`[\\]\'',(0x20,0xBA,0xBB,0xBC,0xBD,0xBE,0xBF,0xC0,0xDB,0xDC,0xDD,0xDE))}
    punctuation.update({ch:(vk,shift) for ch,vk in zip(':+<_>?~{|}"',(0xBA,0xBB,0xBC,0xBD,0xBE,0xBF,0xC0,0xDB,0xDC,0xDD,0xDE))})
    punctuation.update({ch:(ord(key),shift) for ch,key in zip('!@#$%^&*()','1234567890')})
    punctuation.update({'\n':(0x0D,0),'\t':(0x09,0)})
    keys=[]
    for ch in text:
        if ch.isascii() and ch.isalnum():keys.append((ord(ch.upper()),shift if ch.isupper() else 0,ch))
        elif ch in punctuation:keys.append((*punctuation[ch], '\r' if ch=='\n' else ch))
        else:raise ValueError('The source-text test driver supports ASCII input only; unsupported character '+repr(ch))
    for vk,flags,chars in keys:
        send('key-down',0,0,target=target,vk=vk,chars=chars,flags=flags)
        send('key-up',0,0,target=target,vk=vk,chars=chars,flags=flags)
    print('typed',len(keys),'characters into window',target)
elif command=='stop':
    stop=source/'live/stop.json'
    if stop.exists():
        s=json.loads(stop.read_text());print(s.get('error'));print('last requests',[r['id'] for r in (s.get('windowServerRequests') or [])][-8:])
    elif (source/'trace.json').exists():
        # Fatal guest aborts finish the source and write its trace without a
        # resumable stop.json. Absence of that file does not mean it is alive.
        s=json.loads((source/'trace.json').read_text())
        print('source ended:',s.get('status'),'exit code',s.get('exitCode'))
        if s.get('error'):print(s['error'])
    else:
        progress=source/'live/progress.json'
        pid=json.loads(progress.read_text()).get('pid') if progress.exists() else receipt.get('source_harness_pid')
        group=Path('/proc')/str(pid)/'cgroup'
        try:alive=('lumenwing-xcode-'+name) in group.read_text()
        except FileNotFoundError:alive=False
        print('running' if alive else 'source is not running; terminal trace is not available yet')
