"""Opt-in resolved TLV cache; the original bridge allocates every cold template."""
import ctypes as c,os
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib,uccallback

class State(c.Structure):
    _fields_=[('read',c.c_void_p),('write',c.c_void_p),('fallback',c.c_void_p),
        ('x0',c.c_int),('tsd',c.c_int),('lr',c.c_int),('pc',c.c_int),
        ('hits',c.c_uint64),('misses',c.c_uint64),('updates',c.c_uint64),('clears',c.c_uint64),('error',c.c_uint64),('cache',c.c_void_p)]

class NativeTLV:
    def __new__(cls,bridge,path,entry,intercept):
        if getattr(bridge.machine,'macrun_shared_backend',False):
            from shared_native_helpers import SharedNativeTLV
            return SharedNativeTLV(bridge,path,entry,intercept)
        return super().__new__(cls)
    def __init__(self,bridge,path,entry,intercept):
        self.bridge=bridge;self.machine=machine=bridge.machine;self.library=library=c.CDLL(path);self.state=state=State()
        if library.macrun_tlv_abi()!=1:raise ValueError('Native TLV ABI mismatch')
        state.read=c.cast(uclib.uc_reg_read,c.c_void_p).value;state.write=c.cast(uclib.uc_reg_write,c.c_void_p).value
        state.x0,state.tsd,state.lr,state.pc=r.UC_ARM64_REG_X0,r.UC_ARM64_REG_TPIDRRO_EL0,r.UC_ARM64_REG_LR,r.UC_ARM64_REG_PC
        kind=c.CFUNCTYPE(None,c.c_void_p,c.c_uint64,c.c_uint32,c.c_void_p)
        @uccallback(machine,kind)
        def fallback(uc,address,size,user):
            if state.error:raise ValueError('Native TLV register operation failed: '+str(state.error))
            intercept(uc,address,size,user)
        self.fallback=fallback;state.fallback=c.cast(fallback,c.c_void_p).value
        library.macrun_tlv_init.argtypes=[c.POINTER(State)];library.macrun_tlv_init.restype=c.c_int
        library.macrun_tlv_release.argtypes=[c.POINTER(State)]
        library.macrun_tlv_remember.argtypes=[c.POINTER(State),c.c_uint64,c.c_uint64,c.c_uint64];library.macrun_tlv_remember.restype=c.c_int
        library.macrun_tlv_invalidate.argtypes=[c.POINTER(State),c.c_uint64]
        if not library.macrun_tlv_init(c.byref(state)):raise ValueError('Native TLV cache allocation failed')
        self.handles=[]
        for address in ([entry] if isinstance(entry,int) else entry):
            handle=c.c_size_t()
            error=uclib.uc_hook_add(machine._uch,c.byref(handle),UC_HOOK_CODE,c.cast(library.macrun_tlv_hook,c.c_void_p),c.byref(state),c.c_uint64(address),c.c_uint64(address))
            if error:
                self.close();raise ValueError('Cannot install native TLV hook: '+str(error))
            self.handles.append(handle)
    def remember(self,descriptor,tsd,target):
        if not self.library.macrun_tlv_remember(c.byref(self.state),descriptor,tsd,target):raise ValueError('Native TLV cache update failed')
    def invalidate(self,descriptor):self.library.macrun_tlv_invalidate(c.byref(self.state),descriptor)
    def report(self):return {key:int(getattr(self.state,key)) for key in ['hits','misses','updates','clears','error']}
    def close(self):
        for handle in self.handles:
            error=uclib.uc_hook_del(self.machine._uch,handle)
            if error:raise ValueError('Cannot remove native TLV hook')
        self.handles=[]
        if self.state.cache:self.library.macrun_tlv_release(c.byref(self.state))

def install(bridge,intercept):
    path=os.environ.get('LUMENWING_NATIVE_TLV')
    if not path:return set()
    entries=[address for address,name in bridge.calls.items() if name=='__tlv_bootstrap']
    if not 1<=len(entries)<=8:raise ValueError('Native TLV requires bounded owned bootstrap entries')
    bridge.native_tlv=NativeTLV(bridge,path,entries,intercept)
    return set(entries)
