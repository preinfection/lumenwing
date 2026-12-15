#!/usr/bin/env python3
"""Disassemble the arm64e shared cache at addresses, with symbol names (the cache's own symbol tables).

  cache-dis.py ADDRESS [ADDRESS ...] [--before N] [--count N] [--function]   (run in WSL, PYTHONPATH with capstone)
  cache-dis.py --name SYMBOL   print the address of an exported/local symbol (first image that has it)
  cache-dis.py --mig ID        find MIG stubs that send message ID (a 'mov wN,#ID' next to mach_msg) in SkyLight/HIServices/etc.

--function starts at the containing symbol and runs to the next symbol (capped by --count).
"""
import argparse,bisect,struct,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'wsl'))
import capstone,dyld_cache,arm64_progress
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'
cache=dyld_cache.Cache(CACHE)
order=sorted((address,name) for name,address in cache.images.items());starts=[a for a,_ in order]
tables={}
def image_at(address):
    i=bisect.bisect_right(starts,address)-1
    for j in range(i,max(i-40,-1),-1):  # images' text follows their header; check a few candidates
        img=cache.image(order[j][1])
        if any(vm<=address<vm+size for vm,size,_,_,prot in img.segments if prot&4):return img
def table(img):
    if id(img) not in tables:tables[id(img)]=arm64_progress.Table(img)
    return tables[id(img)]
def stub(address):
    """An objc_msgSend selector stub ('adrp x1; ldr x1,[x1,#off]; adrp x16; ldr x16; br x16', in the cache's stub islands): its selector."""
    try:
        words=struct.unpack('<2I',bytes(cache.read(address,8)))
        if words[0]&0x9f00001f!=0x90000001:return None  # adrp x1
        imm=((words[0]>>29)&3)|(((words[0]>>5)&0x7ffff)<<2)
        if imm&(1<<20):imm-=1<<21
        page=(address&~0xfff)+(imm<<12)
        if words[1]&0xffc003ff==0x91000021:selector=page+((words[1]>>10)&0xfff)  # add x1,x1,#imm: the selector string itself
        elif words[1]&0xffc003ff==0xf9400021:  # ldr x1,[x1,#imm]: a selector reference
            selector=struct.unpack('<Q',bytes(cache.read(page+((words[1]>>10)&0xfff)*8,8)))[0]&0xfffffffff
        else:return None
        return bytes(cache.read(selector,128)).split(b'\0',1)[0].decode('latin1')
    except Exception:return None
def name(address):
    img=image_at(address)
    if img is None:
        selector=stub(address)
        return f'objc_msgSend[{selector}]' if selector else '?'
    return f"{img.path.name}:{table(img).name(address) or hex(address)}"
md=capstone.Cs(capstone.CS_ARCH_ARM64,capstone.CS_MODE_ARM);md.detail=False
def dis(start,count):
    data=bytes(cache.read(start,count*4))
    for ins in md.disasm(data,start):
        note=''
        if ins.mnemonic in('bl','b','adrp') and ins.op_str.startswith('#0x'):
            target=int(ins.op_str[1:].split(',')[0],16) if ins.mnemonic!='adrp' else None
            if target:note='   ; '+name(target)
        print(f'{ins.address:#x}: {ins.mnemonic:8} {ins.op_str}{note}')
p=argparse.ArgumentParser();p.add_argument('addresses',nargs='*');p.add_argument('--before',type=int,default=0)
p.add_argument('--count',type=int,default=40);p.add_argument('--function',action='store_true');p.add_argument('--name')
p.add_argument('--mig',type=int);p.add_argument('--catalogue',metavar='JSON');p.add_argument('--subsystems',metavar='IMAGE');p.add_argument('--out',default='subsystems.json');p.add_argument('--pointers-to');p.add_argument('--image',default='SkyLight');p.add_argument('--images',default='SkyLight,HIServices,AppKit,HIToolbox,CoreGraphics')
a=p.parse_args()
if a.name:
    for _,n in order:
        img=cache.image(n);t=table(img)
        for k,strx in enumerate(t.strings):
            if t.text(strx)==a.name:print(hex(t.addresses[k]),n);raise SystemExit
    raise SystemExit('not found')
if a.pointers_to:
    # Where an image's data holds a pointer to ADDRESS (low 36 bits; cache pointers carry PAC/high bits), with the 64 bytes before and after.
    target=int(a.pointers_to,16);img=cache.image(next(n for _,n in order if Path(n).name==a.image))
    for vm,size,_,_,prot in img.segments:
        if prot&4 or not prot&1 or size>32<<20:continue
        data=bytes(cache.read(vm,size))
        for off in range(0,len(data)-8,8):
            if struct.unpack_from('<Q',data,off)[0]&0xfffffffff==target:
                print(hex(vm+off));lo=max(0,off-64)
                for row in range(lo,min(len(data),off+72),8):print('  ',hex(vm+row),data[row:row+8].hex(),struct.unpack_from('<II',data,row))
    raise SystemExit
if a.subsystems:
    # The real server's MIG subsystems inside an image (WindowServer's routines live in SkyLight): struct mig_subsystem
    # {server 8, start 4, end 4, maxsize 4, pad 4, reserved 8, routine_descriptor[end-start]} with
    # routine_descriptor {impl 8, stub 8, argc 4, descr_count 4, arg_descr 8, max_reply_msg 4, pad 4} = 40 bytes.
    import json
    img=cache.image(next(n for _,n in order if Path(n).name==a.subsystems));t=table(img);out={}
    strip=lambda v:v&0xfffffffff  # cache pointers: low 36 bits are the address
    code=[(vm,vm+size) for vm,size,_,_,prot in img.segments if prot&4]
    incode=lambda v:any(lo<=v<hi for lo,hi in code)
    for vm,size,_,_,prot in img.segments:
        if prot&4 or not prot&1 or size>32<<20:continue  # data segments only; not __LINKEDIT
        data=bytes(cache.read(vm,size))
        for off in range(0,len(data)-64,8):
            start,end,maxsize=struct.unpack_from('<III',data,off+8)
            if not(29000<=start<42000 and 0<end-start<=600 and 24<=maxsize<=0x10000):continue
            server=strip(struct.unpack_from('<Q',data,off)[0])
            if server and not incode(server):continue
            routines=[]
            for i in range(end-start):
                base=off+32+i*40
                if base+40>len(data):break
                impl,stub,argc,descr,argd,reply=struct.unpack_from('<QQIIQI',data,base);stub=strip(stub)
                if stub and incode(stub):
                    n=t.name(stub) or hex(stub)
                    routines.append(dict(id=start+i,stub=n,stub_at=hex(stub),argc=argc,max_reply=reply))
            print(hex(vm+off),start,end,maxsize,t.name(server),len(routines),'routines')
            out[start]=dict(end=end,maxsize=maxsize,server=t.name(server),routines=routines)
    json.dump(out,open(a.out,'w'),indent=1);raise SystemExit
if a.catalogue:
    # Every MIG send in SkyLight: 'mov wN,#ID' (29000..41999) followed in the same function by a call with w1 = mach_msg options
    # (1 send only, 3 send+receive), w2 = send size, w3 = receive size. Output: one JSON list per ID.
    import json
    img=cache.image(next(n for _,n in order if Path(n).name=='SkyLight'));t=table(img);rows={}
    for vm,size,_,_,prot in img.segments:
        if not prot&4:continue
        data=bytes(cache.read(vm,size))
        for off in range(0,len(data),4):
            word=struct.unpack_from('<I',data,off)[0]
            if word&0xffe00000!=0x52800000:continue
            imm=(word>>5)&0xffff
            if not 29000<=imm<42000:continue
            address=vm+off;i=bisect.bisect_right(t.addresses,address)-1
            fn=t.text(t.strings[i]) if i>=0 else hex(address)
            regs={};found=None
            for ins in md.disasm(data[off:off+4*48],address):
                if ins.mnemonic=='mov' and ins.op_str[:3] in ('w1,','w2,','w3,','x1,','x2,','x3,') and '#' in ins.op_str:
                    regs['w'+ins.op_str[1]]=int(ins.op_str.split('#')[1],0)
                if ins.mnemonic=='bl' and 'w1' in regs:found=dict(options=regs.get('w1'),send=regs.get('w2'),receive=regs.get('w3'),call=ins.op_str);break
                if ins.mnemonic in('ret','retab'):break
            rows.setdefault(imm,[]).append(dict(function=fn,at=hex(address),**(found or {})))
    json.dump({str(k):v for k,v in sorted(rows.items())},open(a.catalogue,'w'),indent=1)
    print(len(rows),'message IDs');raise SystemExit
if a.mig is not None:
    want={'movz':a.mig};imm=f'#{a.mig:#x}'
    for _,n in order:
        if not any(part==Path(n).name for part in a.images.split(',')):continue
        img=cache.image(n)
        for vm,size,_,_,prot in img.segments:
            if not prot&4:continue
            data=bytes(cache.read(vm,size))
            # mov wN,#imm16 = 0x52800000 | imm<<5 | rd
            for rd in range(31):
                pat=struct.pack('<I',0x52800000|(a.mig<<5)|rd);off=data.find(pat)
                while off>=0:
                    if off%4==0:print(hex(vm+off),name(vm+off))
                    off=data.find(pat,off+1)
    raise SystemExit
for text in a.addresses:
    address=int(text,16)
    print('==',hex(address),name(address))
    if a.function:
        img=image_at(address);t=table(img);i=bisect.bisect_right(t.addresses,address)-1
        start=t.addresses[i];end=t.addresses[i+1] if i+1<len(t.addresses) else start+a.count*4
        dis(start,min((end-start)//4,a.count))
    else:dis(address-4*a.before,a.count)
