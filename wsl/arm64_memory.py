"""Shared bounded memory accounting and lazy pages for bundled Mach-O images."""
import bisect,os,struct
from types import SimpleNamespace
from unicorn import UC_HOOK_MEM_UNMAPPED

class Budget:
    def __init__(self,limit): self.limit=limit; self.used=0
    def claim(self,size):
        if size<0 or self.used+size>self.limit: raise ValueError('ARM64 mapped-memory budget exceeded')
        self.used+=size
    def release(self,size):
        if size<0 or size>self.used: raise ValueError('Invalid mapped-memory budget release')
        self.used-=size

class PrivateFileMapping:
    """A file-backed COW mapping owned by the pager, without CPython's duplicate FD."""

    libc = None

    def __init__(self, descriptor, size, offset):
        import ctypes
        import mmap

        if self.libc is None:
            libc = ctypes.CDLL(None, use_errno=True)
            libc.mmap.restype = ctypes.c_void_p
            libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_long]
            libc.munmap.restype = ctypes.c_int
            libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            type(self).libc = libc
        address = self.libc.mmap(None, size, mmap.PROT_READ | mmap.PROT_WRITE,
                                 mmap.MAP_PRIVATE, descriptor, offset)
        if address == ctypes.c_void_p(-1).value:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        self.address = address
        self.size = size
        self.unmap = self.libc.munmap

    def __del__(self):
        if getattr(self, 'address', None) is not None:
            self.unmap(self.address, self.size)

class ImagePager:
    PAGE=4096
    CHUNK=16384
    # Each Unicorn mem_map gets slower as regions accumulate (12 ms each by about 2,000 regions), so large segments map in
    # larger pieces: far fewer regions, at the cost of copying some bytes that may not be touched.
    LARGE_CHUNK=256*1024
    LARGE_REGION=1024*1024
    def __init__(self,machine,budget):
        self.machine=machine; self.budget=budget; self.ranges=[]; self.starts=[]; self.pages={}; self.mapped_bytes=0; self.error=None
        self.whole_segments=os.environ.get('LUMENWING_SEGMENT_MAP')=='1'
        self.hook=machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.fault)
    def register(self,image):
        for vm,size,offset,length,protection in image.segments:
            if not size or not protection: continue
            if vm%self.PAGE: raise ValueError('Unaligned Mach-O segment VM address')
            start=vm+image.slide; span=(size+self.PAGE-1)&~(self.PAGE-1)
            if any(start<r.start+r.span and r.start<start+span for r in self.ranges): raise ValueError('Bundled Mach-O images overlap')
            self.ranges.append(SimpleNamespace(start=start,span=span,image=image,offset=offset,length=length,protection=protection))
        self.ranges.sort(key=lambda r:r.start); self.starts=[r.start for r in self.ranges]
        image.ensure=self.ensure
    def region(self,address):
        index=bisect.bisect_right(self.starts,address)-1
        if index<0: return None
        region=self.ranges[index]
        return region if address<region.start+region.span else None
    def ensure(self,address,size):
        current=address
        while current<address+size:
            base=current&~(self.PAGE-1)
            if base not in self.pages:
                region=self.region(current)
                if region is None: return
                self.map_page(region,base)
            current=base+self.PAGE
    def map_segment(self,region):
        """One region for a whole segment, over a private map of its own file: pages nobody touches cost no memory, and a write stays in this process. Each extra Unicorn region slows every later map. Opt-in, LUMENWING_SEGMENT_MAP. True when mapped; False when this image has no file to map, and the chunks below serve it."""
        path=getattr(region.image,'file_path',None)
        if path is None or (getattr(region.image,'file_base',0)+region.offset)%self.PAGE:return False
        if hasattr(self.machine,'mem_map_private_file'):
            import os
            self.budget.claim(region.span);mapped=[]
            try:
                length=min(region.length,region.span);whole=length&~(self.PAGE-1)
                if whole:
                    descriptor=os.open(path,os.O_RDONLY)
                    try:self.machine.mem_map_private_file(region.start,whole,region.protection&7,descriptor,getattr(region.image,'file_base',0)+region.offset)
                    finally:os.close(descriptor)
                    mapped.append((region.start,whole))
                if whole<region.span:
                    self.machine.mem_map(region.start+whole,region.span-whole,region.protection&7);mapped.append((region.start+whole,region.span-whole))
                    if length>whole:self.machine.mem_write(region.start+whole,bytes(region.image.data[region.offset+whole:region.offset+length]))
            except BaseException:
                for address,size in reversed(mapped):self.machine.mem_unmap(address,size)
                self.budget.release(region.span);raise
            for page in range(region.start,region.start+region.span,self.PAGE):self.pages[page]=self.PAGE
            self.mapped_bytes+=region.span
            return True
        import ctypes,mmap,os
        libc=ctypes.CDLL(None,use_errno=True);libc.mmap.restype=ctypes.c_void_p
        libc.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
        failed=ctypes.c_void_p(-1).value
        self.budget.claim(region.span)
        host=libc.mmap(None,region.span,3,mmap.MAP_PRIVATE|mmap.MAP_ANONYMOUS|0x4000,-1,0) # 0x4000: Linux MAP_NORESERVE
        if host in (None,failed):
            self.budget.release(region.span);raise OSError(ctypes.get_errno(),'Cannot reserve a segment')
        length=min(region.length,region.span);whole=length&~(self.PAGE-1)
        if whole:
            descriptor=os.open(path,os.O_RDONLY)
            try:mapped=libc.mmap(host,whole,3,mmap.MAP_PRIVATE|0x10,descriptor,getattr(region.image,'file_base',0)+region.offset)
            finally:os.close(descriptor)
            if mapped!=host:
                self.budget.release(region.span);raise OSError(ctypes.get_errno(),'Cannot map a segment')
        if length>whole: # The file's last partial page: copied, so what follows it in the file stays out and zero-fill stays zero.
            tail=bytes(region.image.data[region.offset+whole:region.offset+length]);ctypes.memmove(host+whole,tail,len(tail))
        self.machine.mem_map_ptr(region.start,region.span,region.protection&7,host)
        for page in range(region.start,region.start+region.span,self.PAGE):self.pages[page]=self.PAGE
        self.mapped_bytes+=region.span
        return True
    def map_page(self,region,base):
        # getattr: a live reload at a stop patches this method onto a pager made before the attribute existed.
        if getattr(self,'whole_segments',False) and self.map_segment(region):return
        chunk=self.LARGE_CHUNK if region.span>=self.LARGE_REGION else self.CHUNK
        base=region.start+((base-region.start)//chunk)*chunk
        span=min(chunk,region.start+region.span-base)
        self.budget.claim(span); relative=base-region.start
        self.machine.mem_map(base,span)
        if relative<region.length:
            count=min(span,region.length-relative); position=region.offset+relative
            self.machine.mem_write(base,bytes(region.image.data[position:position+count]))
        self.machine.mem_protect(base,span,region.protection&7)
        for page in range(base,base+span,self.PAGE): self.pages[page]=self.PAGE
        self.mapped_bytes+=span
    def fault(self,machine,access,address,size,value,user):
        region=self.region(address)
        if region is None or address&~(self.PAGE-1) in self.pages: return False
        try: self.ensure(address,size); return True
        except (ValueError,OSError,struct.error) as exc: self.error=exc; return False
