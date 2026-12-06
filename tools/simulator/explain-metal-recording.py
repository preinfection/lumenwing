"""Explain a simulator Metal recording (LUMENWING_SIM_METAL_RECORD): each texture (size, format, usage), render pass (target, load/store,
clear colour), draw and readback (source texture, bytes, whether any were non-zero), in call order. Read-only.
Layouts are the bridge's C ABI (metal-scout gpu-time-bridge/src/lib.rs: Xm2vTextureDesc, Xm2vRenderPassDesc)."""
import json,struct,sys
from pathlib import Path
root=Path(sys.argv[1]);blobs=root/'blobs'
LOAD={0:'dontcare',1:'load',2:'clear'};STORE={0:'dontcare',1:'store',2:'resolve'}
def blob(node):
    if not isinstance(node,dict) or 'blob' not in node:return None
    try:return (blobs/node['blob']).read_bytes()
    except OSError:return None
textures={};passes=0
for line in (root/'calls.jsonl').read_text().splitlines():
    try:row=json.loads(line)
    except ValueError:break
    call=row.get('call')
    if not call:continue
    args=row.get('args',[])
    if call=='texture_new':
        data=blob(args[1]);h=row.get('result_handle')
        if data and len(data)>=80:
            kind,fmt,w,hh,depth,mips,samples,arr,opts,usage=struct.unpack_from('<10Q',data)
            textures[h]=(w,hh,fmt);print(f'texture #{h}: {w}x{hh} format {fmt} usage {usage:#x} storage-options {opts:#x}')
    elif call=='render_encoder_new':
        passes+=1;data=blob(args[1]);patches=dict((o,c) for o,c in args[1].get('patches',[]))
        count=struct.unpack_from('<I',data)[0] if data else '?'
        line=f'render pass {passes} (encoder #{row.get("result_handle")}): {count} colour attachments'
        for i in range(min(int(count) if isinstance(count,int) else 0,8)):
            at=8+72*i;tex=patches.get(at,{}).get('handle')
            if tex is None:continue # an unused attachment slot
            level,slc,load,store=struct.unpack_from('<4Q',data,at+8);r,g,b,a=struct.unpack_from('<4d',data,at+40)
            line+=f' | [{i}] texture #{tex} {textures.get(tex,"?")} load={LOAD.get(load,load)} store={STORE.get(store,store)} clear=({r:.2f},{g:.2f},{b:.2f},{a:.2f})'
        print(line)
    elif 'draw' in call:print(f'  {call} {[a.get("value") for a in args[1:6] if isinstance(a,dict)]}')
    elif call=='texture_get_bytes':
        tex=args[0].get('handle');data=blob(row.get('readback')) if 'readback' in row else None
        nz=(len(data)-data.count(0)) if data else '?';alpha=sum(1 for x in data[3::4] if x) if data else '?'
        print(f'readback texture #{tex} {textures.get(tex,"?")} row={args[2].get("value")} -> {len(data) if data else "?"} bytes, non-zero {nz}, alpha>0 {alpha}')
    elif call in ('command_buffer_commit','command_buffer_wait_until_completed'):print(f'  {call}')
