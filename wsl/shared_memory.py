"""Client-owned sealed memory backing. No fixed-address remaps or copied aliases."""
import ctypes,fcntl,os,stat,weakref
from dataclasses import dataclass

libc=ctypes.CDLL(None,use_errno=True)
libc.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
libc.mmap.restype=ctypes.c_void_p
libc.munmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t];libc.munmap.restype=ctypes.c_int
libc.fallocate.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_long,ctypes.c_long];libc.fallocate.restype=ctypes.c_int
registry=weakref.WeakValueDictionary()

class SharedBacking:
    def __init__(self,size):
        if type(size) is not int or not 0<size<=4*1024**3 or size%4096:raise ValueError('Invalid shared backing size')
        self.size=size;self.fd=None;self.address=None;self._users=weakref.WeakSet()
        fd=os.memfd_create('macrun-native-guest-memory',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        try:
            os.ftruncate(fd,size);fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
            address=libc.mmap(None,size,3,1|0x4000,fd,0) # MAP_SHARED | MAP_NORESERVE; allocated address only.
            if address==ctypes.c_void_p(-1).value:raise OSError(ctypes.get_errno(),'Shared guest mmap failed')
            self.fd=fd;self.address=address;registry[address]=self
        except BaseException:
            if self.address is not None:libc.munmap(self.address,self.size);self.address=None
            self.fd=None;os.close(fd);raise
    def bounds(self,offset,size):
        if type(offset) is not int or type(size) is not int or offset<0 or size<0 or offset+size>self.size:raise ValueError('Shared backing bounds exceeded')
    def __len__(self):return self.size
    @classmethod
    def from_fd(cls,fd,size):
        info=os.fstat(fd);seals=fcntl.fcntl(fd,fcntl.F_GET_SEALS)
        if not stat.S_ISREG(info.st_mode) or info.st_size!=size or not 0<size<=4*1024**3 or size%4096 or seals&(fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK)!=(fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK):raise ValueError('Invalid size-sealed shared backing descriptor')
        result=cls.__new__(cls);result.size=size;result.fd=None;result.address=None;result._users=weakref.WeakSet();owned=os.dup(fd)
        try:
            address=libc.mmap(None,size,3,1|0x4000,owned,0)
            if address==ctypes.c_void_p(-1).value:raise OSError(ctypes.get_errno(),'Shared descriptor mmap failed')
            result.fd=owned;result.address=address;registry[address]=result;return result
        except BaseException:
            if result.address is not None:libc.munmap(result.address,result.size);result.address=None
            result.fd=None;os.close(owned);raise
    def read(self,offset,size):self.bounds(offset,size);return ctypes.string_at(self.address+offset,size)
    def write(self,offset,data):
        data=memoryview(data).tobytes();self.bounds(offset,len(data));ctypes.memmove(self.address+offset,data,len(data));self.notify(offset,len(data))
    def notify(self,offset,size):
        self.bounds(offset,size)
        if not size:return
        seen=set()
        for machine in list(self._users):
            if machine.context is None or id(machine.client) in seen:continue
            machine.client.call(dict(op='notify_backing',context=machine.context,offset=offset,size=size),fd=self.fd);seen.add(id(machine.client))
    def zero(self,offset,size):
        self.bounds(offset,size)
        if not size:return
        if offset%4096 or size%4096:ctypes.memset(self.address+offset,0,size)
        elif libc.fallocate(self.fd,3,offset,size):raise OSError(ctypes.get_errno(),'Shared-memory hole punch failed') # PUNCH_HOLE | KEEP_SIZE.
        self.notify(offset,size)
    def __del__(self):
        try:
            address=getattr(self,'address',None)
            if address is not None:libc.munmap(address,self.size);self.address=None
            fd=getattr(self,'fd',None)
            if fd is not None:os.close(fd);self.fd=None
        except Exception:pass # OS process exit also releases these owned mappings/descriptors.

def find_backing(pointer,size):
    for backing in list(registry.values()):
        if backing.address<=pointer and pointer+size<=backing.address+backing.size:return backing,pointer-backing.address
    raise ValueError('Host pointer is not registered shared memory; copying a live alias is refused')

@dataclass(frozen=True)
class Segment:
    begin:int
    end:int # exclusive
    protection:int
    backing:SharedBacking
    offset:int=0
    def slice(self,begin,end,protection=None):
        return Segment(begin,end,self.protection if protection is None else protection,self.backing,self.offset+begin-self.begin)
