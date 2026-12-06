"""Client view of real MAP_SHARED file bytes, with a zero guest-page tail.

The initial reservation is new, owned VA only. MAP_FIXED is used solely inside
that reservation before registering or exporting it. No live mapping is patched.
"""
import ctypes,errno,fcntl,os,stat,weakref
from shared_memory import SharedBacking,libc,registry

class IOVec(ctypes.Structure):
    _fields_=[('base',ctypes.c_void_p),('length',ctypes.c_size_t)]
for name in ('process_vm_readv','process_vm_writev'):
    fn=getattr(libc,name);fn.argtypes=[ctypes.c_int,ctypes.POINTER(IOVec),ctypes.c_ulong,ctypes.POINTER(IOVec),ctypes.c_ulong,ctypes.c_ulong];fn.restype=ctypes.c_ssize_t

class FileBacking:
    is_shared_file=True
    def __init__(self,descriptor,size,file_offset,contents):
        if type(size) is not int or not 0<size<=4*1024**3 or size%4096 or file_offset%4096 or not 0<contents<=size:raise ValueError('Invalid shared-file view bounds')
        info=os.fstat(descriptor);access=fcntl.fcntl(descriptor,fcntl.F_GETFL)&os.O_ACCMODE
        if not stat.S_ISREG(info.st_mode) or access==os.O_WRONLY or file_offset+contents>info.st_size:raise ValueError('Invalid shared-file descriptor')
        self.size=size;self.file_offset=file_offset;self.file_prefix=(contents+4095)&~4095;self.writable=access==os.O_RDWR
        self.address=None;self.fd=None;self.tail=None;self._users=weakref.WeakSet()
        self.fd=os.dup(descriptor)
        try:
            self.address=libc.mmap(None,size,0,0x22|0x4000,-1,0) # Own new PROT_NONE reservation.
            if self.address==ctypes.c_void_p(-1).value:self.address=None;raise OSError(ctypes.get_errno(),'Shared file reservation failed')
            placed=libc.mmap(self.address,self.file_prefix,1|(2 if self.writable else 0),0x11,self.fd,file_offset)
            if placed!=self.address:raise OSError(ctypes.get_errno(),'Shared file mapping failed')
            if size>self.file_prefix:
                self.tail=SharedBacking(size-self.file_prefix)
                placed=libc.mmap(self.address+self.file_prefix,size-self.file_prefix,3,0x11,self.tail.fd,0)
                if placed!=self.address+self.file_prefix:raise OSError(ctypes.get_errno(),'Shared file guest tail failed')
            registry[self.address]=self
        except BaseException:self.close();raise
    def __len__(self):return self.size
    def bounds(self,offset,size):
        if type(offset) is not int or type(size) is not int or offset<0 or size<0 or offset+size>self.size:raise ValueError('Shared-file bounds exceeded')
    def check_protection(self,offset,size,protection):
        self.bounds(offset,size)
        if protection&4:raise ValueError('Shared regular-file executable mappings are not implemented')
        if protection&2:
            if not self.writable:raise ValueError('Shared regular-file backing is not writable')
            # Bytes past EOF live in a private zero tail: writes there would never reach the file or its other
            # mappings, so refuse as before rather than silently diverge.
            if offset+size>self.file_prefix:raise ValueError('Writable shared regular-file mapping past end of file is not implemented')
    def pieces(self,offset,size):
        self.bounds(offset,size);end=offset+size;out=[]
        if offset<self.file_prefix:
            count=min(end,self.file_prefix)-offset
            out.append(dict(op='map_shared_file',relative=0,size=count,fd=self.fd,offset=self.file_offset+offset))
        if end>self.file_prefix:
            first=max(offset,self.file_prefix)
            out.append(dict(op='map_shared_memory',relative=first-offset,size=end-first,fd=self.tail.fd,offset=first-self.file_prefix))
        return out
    def _transfer(self,offset,buffer,size,write):
        self.bounds(offset,size)
        if not size:return
        local=IOVec(ctypes.addressof(buffer),size);remote=IOVec(self.address+offset,size)
        fn=libc.process_vm_writev if write else libc.process_vm_readv
        while True:
            copied=fn(os.getpid(),ctypes.byref(local),1,ctypes.byref(remote),1,0)
            if copied<0 and ctypes.get_errno()==errno.EINTR:continue
            if copied!=size:raise OSError(ctypes.get_errno() if copied<0 else errno.EIO,'Shared file page is unavailable; guest SIGBUS delivery is not implemented')
            return
    def read(self,offset,size):
        buffer=ctypes.create_string_buffer(size);self._transfer(offset,buffer,size,False);return buffer.raw
    def write(self,offset,data):
        data=memoryview(data).tobytes();self.check_protection(offset,len(data),2)
        buffer=ctypes.create_string_buffer(data);self._transfer(offset,buffer,len(data),True);self.notify(offset,len(data))
    def zero(self,offset,size):
        self.check_protection(offset,size,2)
        for first in range(offset,offset+size,1024*1024):self.write(first,bytes(min(1024*1024,offset+size-first)))
    def notify(self,offset,size):
        self.bounds(offset,size)
        if not size:return
        seen=set()
        for machine in list(self._users):
            if machine.context is None or machine.client.owner_pid!=os.getpid() or id(machine.client) in seen:continue
            # The reservation is a real shared-file prefix plus a sealed,
            # shared zero tail. Notify each actual backing with its own offset
            # so tail writes keep aliases/JIT views coherent without extending
            # or notifying bytes past the underlying file's host-page extent.
            for piece in self.pieces(offset,size):
                operation='notify_file' if piece['op']=='map_shared_file' else 'notify_backing'
                machine.client.call(dict(op=operation,context=machine.context,offset=piece['offset'],size=piece['size']),fd=piece['fd'])
            seen.add(id(machine.client))
    def close(self):
        address=getattr(self,'address',None)
        if address is not None:libc.munmap(address,self.size);self.address=None
        fd=getattr(self,'fd',None)
        if fd is not None:os.close(fd);self.fd=None
        self.tail=None
    def __del__(self):
        try:self.close()
        except Exception:pass
