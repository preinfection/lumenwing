"""Default-off RAM-only memmove ABI intrinsic; all fallback calls run guest code."""
import ctypes as c
import os
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib

class State(c.Structure):
    _fields_=[('read',c.c_void_p),('write',c.c_void_p),
              ('read_memory',c.c_void_p),('write_memory',c.c_void_p),
              ('regions',c.c_void_p),('release',c.c_void_p),
              ('x0',c.c_int),('x1',c.c_int),('x2',c.c_int),('lr',c.c_int),('pc',c.c_int),
              ('calls',c.c_uint64),('bytes',c.c_uint64),('fallbacks',c.c_uint64),
              ('scratch',c.c_void_p),('capacity',c.c_size_t),('minimum_bytes',c.c_uint64),
              ('data_range',c.c_void_p),('range_calls',c.c_uint64)]

class NativeMemmove:
    def __init__(self,machine,path,entry,minimum_bytes=1024):
        if machine._mmio_callbacks:raise ValueError('Native memmove requires RAM-only mappings')
        self.machine=machine
        self.library=c.CDLL(path)
        abi=self.library.macrun_memmove_abi()
        if abi not in (1,2,3):raise ValueError('Native memmove requires ABI 1, 2 or 3')
        self.state=State()
        self.state.minimum_bytes=minimum_bytes
        if abi>=3 and hasattr(uclib,'uc_macrun_data_range'):
            self.state.data_range=c.cast(uclib.uc_macrun_data_range,c.c_void_p).value
        for name,symbol in [('read','uc_reg_read'),('write','uc_reg_write'),
                            ('read_memory','uc_mem_read'),('write_memory','uc_mem_write'),
                            ('regions','uc_mem_regions'),('release','uc_free')]:
            setattr(self.state,name,c.cast(getattr(uclib,symbol),c.c_void_p).value)
        self.state.x0,self.state.x1,self.state.x2=r.UC_ARM64_REG_X0,r.UC_ARM64_REG_X1,r.UC_ARM64_REG_X2
        self.state.lr,self.state.pc=r.UC_ARM64_REG_LR,r.UC_ARM64_REG_PC
        self.handle=c.c_size_t()
        status=uclib.uc_hook_add(machine._uch,c.byref(self.handle),UC_HOOK_CODE,
                                c.cast(self.library.macrun_memmove,c.c_void_p),c.byref(self.state),
                                c.c_uint64(entry),c.c_uint64(entry))
        if status:raise ValueError('Cannot install native memmove: '+str(status))
        self.original_mmio=machine.mmio_map
        def refuse_mmio(*args,**kwargs):raise ValueError('Native memmove requires RAM-only mappings')
        machine.mmio_map=refuse_mmio

    def close(self):
        if not self.handle.value:return
        uclib.uc_hook_del(self.machine._uch,self.handle)
        self.handle.value=0
        self.machine.mmio_map=self.original_mmio
        self.library.macrun_memmove_release(c.byref(self.state))

class TCGMemmove:
    """Guarded RAM copy in a separately built emulator; no PC-writing code hook."""
    def __init__(self,machine,entry,minimum_bytes=1024):
        if not hasattr(machine,'fast_memory') or machine._mmio_callbacks:
            raise ValueError('TCG memmove requires RAM-only fast memory')
        self.machine=machine
        self.configure=uclib.uc_macrun_set_memmove
        self.configure.argtypes=[c.c_void_p,c.c_uint64,c.c_uint64]
        self.configure.restype=c.c_int
        self.counts=uclib.uc_macrun_memmove_counts
        self.counts.argtypes=[c.c_void_p,c.POINTER(c.c_uint64)]
        self.counts.restype=None
        status=self.configure(machine._uch,entry,minimum_bytes)
        if status:raise ValueError('Cannot configure TCG memmove: '+str(status))
        self.minimum_bytes=minimum_bytes
        self.original_mmio=machine.mmio_map
        def refuse_mmio(*args,**kwargs):raise ValueError('TCG memmove requires RAM-only mappings')
        machine.mmio_map=refuse_mmio
        self.active=True

    @property
    def state(self):
        values=(c.c_uint64*3)()
        self.counts(self.machine._uch,values)
        state=State()
        state.calls,state.bytes,state.fallbacks=values
        state.minimum_bytes=self.minimum_bytes
        return state

    def close(self):
        if not self.active:return
        status=self.configure(self.machine._uch,0,0)
        if status:raise ValueError('Cannot disable TCG memmove: '+str(status))
        self.machine.mmio_map=self.original_mmio
        self.active=False

def install(machine,cache):
    path=os.environ.get('LUMENWING_NATIVE_MEMMOVE')
    tcg=os.environ.get('LUMENWING_TCG_MEMMOVE')=='1'
    if not path and not tcg:return None
    entry=cache.lookup('/usr/lib/system/libsystem_platform.dylib','__platform_memmove')
    if entry is None or cache.read(entry,12)!=bytes.fromhex('030001cb7f0002eb430e0054'):
        raise ValueError('Native memmove platform entry does not match the verified ABI')
    minimum=int(os.environ.get('LUMENWING_NATIVE_MEMMOVE_MIN_BYTES','1024'))
    if not 0<=minimum<=32*1024*1024:raise ValueError('Invalid native memmove minimum size')
    if tcg:return TCGMemmove(machine,entry,minimum)
    return NativeMemmove(machine,path,entry,minimum_bytes=minimum)
