"""Opt-in HostRegion provider: allocate shared backing before it reaches a guest."""
import ctypes,os,stat
from shared_memory import SharedBacking

def provider_class(base):
    class SharedHostRegion(base):
        def initialize(self,backing):
            self._backing=backing;self.region=backing;self.address=backing.address;self.anchor=ctypes.c_char.from_address(self.address)
            self.live=len(backing);self.shared={};self.shared_fd=backing.fd
        def __init__(self,span,noreserve):self.initialize(SharedBacking(span))
        @classmethod
        def from_file(cls,descriptor,span,offset,contents):
            from shared_file_backing import FileBacking
            result=cls.__new__(cls);result.initialize(FileBacking(descriptor,span,offset,contents));return result
        def ensure_shared_fd(self):
            if self._backing is None:raise ValueError('Shared host region has retired')
            if getattr(self._backing,'is_shared_file',False):raise ValueError('Shared regular-file memory-entry export needs explicit transport')
            return self._backing.fd
        @classmethod
        def from_shared_fd(cls,fd,span):
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size!=span or not 0<span<=64*1024*1024 or span%cls.PAGE:raise ValueError('Invalid shared-memory backing descriptor')
            result=cls.__new__(cls);result.initialize(SharedBacking.from_fd(fd,span));return result
        def free(self,offset,size):
            if self._backing is None or offset<0 or size<0 or offset+size>len(self._backing) or size>self.live:raise ValueError('Invalid shared host region release')
            self.live-=size
            if not self.live:self.anchor=None;self.region=None;self.shared_fd=None;self._backing=None
        def zero(self,offset,size):
            if self._backing is None:raise ValueError('Shared host region has retired')
            self._backing.zero(offset,size)
        def write(self,offset,data):
            if self._backing is None:raise ValueError('Shared host region has retired')
            self._backing.write(offset,data)
        def __del__(self):
            # SharedBacking owns the FD/mapping. Live guest aliases retain it.
            self.anchor=None;self.region=None;self.shared_fd=None;self._backing=None
    return SharedHostRegion
