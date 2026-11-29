"""Bulk access checks over the existing guest file view; no access is granted.

Interface/layout: Apple XNU bsd/sys/unistd.h and bsd/vfs/vfs_syscalls.c,
access_extended/access1. Host ACLs are not Darwin ACLs; this view has none.
"""
import os,struct
from unicorn import UcError

def check(kernel,entries,size,results):
    if size>16384:return 0,12
    if size<18:return 0,22
    try:data=bytearray(kernel.read(entries,size))
    except (UcError,ValueError):return 0,14
    data[-1]=0;maximum=count=(size-2)//16;rows=[];i=0
    while i<count:
        offset,flags,_,_=struct.unpack_from('<4I',data,i*16);j=offset//16
        if offset>=size or j>maximum or (j and j<=i) or (not j and not i):return 0,22
        if j:count=min(count,j)
        rows.append((offset,flags));i+=1
    if count>100:return 0,12
    if not kernel.writable_pointer(results,count*4):return 0,14
    answers=[];path=None
    for offset,flags in rows:
        if offset:
            raw=bytes(data[offset:data.index(0,offset)])
            if len(raw)>=1024:return 0,63
            path=os.fsdecode(raw)
        if flags&~0x3ffe07 or (flags&7 and flags&~7):answers.append(22);continue
        host=kernel.host_path(path)
        mode=(flags&7)|((4 if flags&0x200 else 0)|(2 if flags&0x357400 else 0)|(1 if flags&0x800 else 0))
        try:
            if host is None:raise FileNotFoundError()
            os.stat(host)
            if mode&2 and kernel.writable_host(path) is None:error=30
            elif not os.access(host,mode&7):error=13
            elif flags&0x1000 and not os.access(os.path.dirname(host),os.W_OK|os.X_OK):error=13
            else:error=0
        except OSError as problem:error=kernel.DARWIN_ERRNO.get(problem.errno,problem.errno) or 2
        answers.append(error)
    kernel.machine.mem_write(results,struct.pack('<'+'I'*count,*answers))
    return 0,0
