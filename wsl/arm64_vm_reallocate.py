"""mach_vm_reallocate's native 4829 ABI, from the supplied 27.2 SDK.

The SDK defines option 0 as deallocating a relocated source and option 1 as
replacing it with fresh zero-filled memory. No guest result is synthesized
without performing the allocation and preserving the data.
"""
import struct
from unicorn import UcError

def reallocate(kernel,port_name,body,ndr):
    def reply(error,address=None):
        return False,ndr+struct.pack('<i',error)+(struct.pack('<Q',address) if not error else b'')
    if len(body)!=56:return reply(4)
    source,source_size,hint,new_size,mask,options,flags=struct.unpack_from('<5QII',body,8)
    kernel.record(dict(kind='vm',action='reallocate request',source=hex(source),source_size=source_size,new_size=new_size,options=options,flags=hex(flags),mask=hex(mask)))
    if port_name!=kernel.SELF:return reply(46) # This kernel owns only its current task's VM.
    page=kernel.PAGE
    if (not source_size or not new_size or source&(page-1) or new_size<source_size
            or source+source_size>1<<48 or new_size>1<<48 or options not in (0,1)):
        return reply(4)
    alignment=(mask|(page-1))+1
    if alignment&(alignment-1) or flags&~kernel.VM_MAP_FLAGS:return reply(4)
    if flags&kernel.VM_FLAGS_OVERWRITE:return reply(46) # Unsupported atomic replacement of a separate destination.
    old_span=(source_size+page-1)&~(page-1);new_span=(new_size+page-1)&~(page-1)
    end=source+old_span
    if not flags&1:
        target=hint&~(page-1)
        if target+new_span>1<<48:return reply(4)
        if target<end and source<target+new_span:return reply(3)
    if any(source<last and first<end for first,last in kernel.__dict__.get('permanent_ranges',())):return reply(2)
    cursor=source;pieces=[]
    for base,length in kernel.allocations.overlapping(source,end):
        first=max(base,source);last=min(base+length,end)
        if first!=cursor:return reply(1)
        pieces.append((base,length));cursor=last
    if cursor!=end:return reply(1)
    regions=list(kernel._overlapping_regions(source,end))
    cursor=source;protections=set()
    for low,high,protection in regions:
        first=max(low,source);last=min(high+1,end)
        if first!=cursor:return reply(1)
        protections.add(protection);cursor=last
    if cursor!=end:return reply(1)
    if len(protections)!=1:return reply(46) # Mixed protection ranges remain an explicit unsupported capability.
    current=next(iter(protections));maximum=min(kernel.max_protections.get(base,7) for base,_ in pieces)
    if not current&1:return reply(2)
    # Read before allocating/replacing anything, so failed source validation is atomic.
    try:contents=bytes(kernel.machine.mem_read(source,old_span))
    except UcError:return reply(1)
    error,target=kernel.map_anonymous(hint if not flags&1 else 0,new_span,flags,mask,3,7)
    if error:return reply(error)
    try:
        kernel.machine.mem_write(target,contents)
        kernel.set_protection(target,new_span,current)
        if maximum!=7:kernel.max_protections[target]=maximum
        if options==1:
            # A fresh object preserves existing aliases of the old object.
            error,_=kernel.overwrite_anonymous(source,old_span,page,current,maximum)
            if error:
                kernel.deallocate(kernel.SELF,target,new_span)
                return reply(error)
        else:
            error=kernel.deallocate(kernel.SELF,source,old_span)
            if error:
                kernel.deallocate(kernel.SELF,target,new_span)
                return reply(error)
    except BaseException:
        # An unexpected host failure remains visible; never acknowledge a partial operation.
        kernel.deallocate(kernel.SELF,target,new_span)
        raise
    kernel.record(dict(kind='vm',action='reallocated',source=hex(source),target=hex(target),source_size=old_span,size=new_span,source_zero_filled=options==1))
    return reply(0,target)
