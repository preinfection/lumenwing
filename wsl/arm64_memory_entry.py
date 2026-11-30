"""Copied Mach named memory entries, reached by real libxpc's large data values.

XNU vm_user.c mach_make_memory_entry_internal's MAP_MEM_VM_COPY branch.
The copy is eager here, retaining real source bytes independently of later writes
or source deallocation. Shared entries retain their actual host pages; bounded
non-executable entries can cross tasks through arm64_task_link. Parent subentries
remain a named stop.
"""
import struct
from unicorn import UcError

NDR=bytes((0,0,0,0,1,0,0,0))
COPY,DATA_ADDR,IS_MASK=0x200000,0x100000,0x40
NAMED_CREATE,PURGABLE=0x20000,0x40000 # mach/memory_object_types.h
SHARE=0x400000 # MAP_MEM_VM_SHARE: the entry names the live pages. QuartzCore uses it to hand a backing store to the render server.

def from_bytes(kernel,data):
    """A virtual server's copied entry, owning one send right ready to move."""
    data=bytes(data);span=(len(data)+kernel.PAGE-1)&~(kernel.PAGE-1)
    if not span or span>16*1024*1024:raise ValueError('Outgoing memory entry size outside1..16MiB')
    if sum(len(p.get('snapshot',b'')) for p in kernel.ports.values())+span>16*1024*1024:
        raise ValueError('Outgoing memory entries exceed16MiB aggregate budget')
    name=kernel.new_port('memory_object',snapshot=data+bytes(span-len(data)),size=span,data_offset=0,protection=3,role='server copied memory entry')
    kernel.record(dict(kind='memory_object',action='create server copy',name=hex(name),bytes=len(data)))
    return name

def make_entry(kernel,bits,body):
    def error(code):return False,NDR+struct.pack('<i',code)
    if not bits&0x80000000 or len(body)!=44 or struct.unpack_from('<I',body)[0]!=1:
        raise ValueError('Malformed mach_make_memory_entry request')
    parent,_,_,disposition,kind=struct.unpack_from('<IIHBB',body,4)
    if kind or disposition not in (17,19):raise ValueError('Unsupported memory-entry parent descriptor')
    if body[16:24]!=NDR:raise ValueError('Unsupported memory-entry NDR')
    size,address,permission=struct.unpack_from('<QQI',body,24)
    if parent:raise ValueError('Parent memory-entry extraction is not implemented')
    if permission&NAMED_CREATE:
        # MAP_MEM_NAMED_CREATE: a new object of its own, zero-filled, address ignored. MAP_MEM_PURGABLE only allows its pages to be purged under pressure, which
        # this kernel never does. First asked 2026-11-30 by real iOS backboardd (0x60003).
        if permission&~(NAMED_CREATE|PURGABLE|7) or permission&4:raise ValueError(f'mach_make_memory_entry permission {permission:#x} is not implemented')
        span=(size+kernel.PAGE-1)&~(kernel.PAGE-1)
        if not span:return error(4)
        if span>64*1024*1024:raise ValueError(f'A named memory object of {span} bytes exceeds the 64 MiB budget')
        from arm64_mach import HostRegion
        host=HostRegion(span,False)
        name=kernel.new_port('memory_object',region=host,region_shift=0,size=span,data_offset=0,protection=permission&3,role='shared memory entry',entry_region_ref=(host,0,span))
        kernel.record(dict(kind='memory_object',action='create named',name=hex(name),bytes=span))
        return True,struct.pack('<IIIHBB',1,name,0,0,17,0)+NDR+struct.pack('<Q',span)
    share=bool(permission&SHARE)
    if permission&~(COPY|SHARE|DATA_ADDR|IS_MASK|7) or share==bool(permission&COPY):
        raise ValueError(f'mach_make_memory_entry permission {permission:#x} is not implemented')
    if address+size>=1<<64:return error(1)
    start=address&~(kernel.PAGE-1);end=(address+size+kernel.PAGE-1)&~(kernel.PAGE-1);span=end-start
    if not span:return error(4)
    if share:
        cursor=start
        for first,last,protection in sorted(kernel.machine.mem_regions()):
            if first<=cursor<=last:
                if not protection&1:return error(2)
                cursor=min(end,last+1)
                if cursor==end:break
        if cursor!=end:return error(1)
        data_offset=address-start if permission&DATA_ADDR else 0
        name=kernel.new_port('memory_object',shared_address=start,size=span,data_offset=data_offset,protection=permission&7,role='shared memory entry')
        # The named object outlives the source mapping. Retain the real backing
        # now, rather than trying to rediscover a possibly unmapped address.
        for base,length in kernel.allocations.items():
            if base<=start and end<=base+length and base in kernel.hosts:
                host,shift=kernel.hosts[base];shift+=start-base;host.retain(shift,span)
                kernel.ports[name].update(region=host,region_shift=shift,entry_region_ref=(host,shift,span));break
        kernel.record(dict(kind='memory_object',action='create share',name=hex(name),source=hex(address),bytes=span,dataOffset=data_offset))
        return True,struct.pack('<IIIHBB',1,name,0,0,17,0)+NDR+struct.pack('<Q',span-data_offset)
    if span>16*1024*1024:raise ValueError('Copied memory entry exceeds16MiB budget')
    if sum(len(p.get('snapshot',b'')) for p in kernel.ports.values())+span>16*1024*1024:return error(6)
    cursor=start
    # Copyin requires actual readable mappings; do not read through PROT_NONE.
    try:
        contents=bytes(kernel.read(start,span))
        for first,last,protection in sorted(kernel.machine.mem_regions()):
            if first<=cursor<=last:
                if not protection&1:return error(2)
                cursor=min(end,last+1)
                if cursor==end:break
        if cursor!=end:return error(1)
    except (UcError,ValueError):return error(1)
    data_offset=address-start if permission&DATA_ADDR else 0
    name=kernel.new_port('memory_object',snapshot=contents,size=span,data_offset=data_offset,protection=permission&7,role='copied memory entry')
    kernel.record(dict(kind='memory_object',action='create copy',name=hex(name),source=hex(address),bytes=span,dataOffset=data_offset))
    return True,struct.pack('<IIIHBB',1,name,0,0,17,0)+NDR+struct.pack('<Q',span-data_offset)
