"""Reuse reviewed native helper libraries through real CPU register callbacks.

No Unicorn engine handle is fabricated. Helper calls use opaque NULL and their
documented callbacks, which access this actual KernelCpu's architectural state.
"""
import ctypes as c,os
from unicorn import UcError,UC_ERR_ARG,UC_ERR_EXCEPTION,UC_HOOK_CODE,UC_HOOK_INTR,arm64_const as regs

REG_ACCESS=c.CFUNCTYPE(c.c_int,c.c_void_p,c.c_int,c.c_void_p)
MEM_ACCESS=c.CFUNCTYPE(c.c_int,c.c_void_p,c.c_uint64,c.c_void_p,c.c_size_t)

class RegisterCallbacks:
    def __init__(self,machine):
        self.machine=machine;self.frames=[]
        self.read=REG_ACCESS(self._read);self.write=REG_ACCESS(self._write);self.memory=MEM_ACCESS(self._memory)
    def failed(self,error):
        if self.frames and not self.frames[-1]:self.frames[-1].append(error)
        return UC_ERR_EXCEPTION
    def _read(self,opaque,register,pointer):
        try:return self.machine._do_reg_read(register,pointer)
        except BaseException as error:return self.failed(error)
    def _write(self,opaque,register,pointer):
        try:return self.machine._do_reg_write(register,pointer)
        except BaseException as error:return self.failed(error)
    def _memory(self,opaque,address,pointer,size):
        try:
            if not pointer and size:return UC_ERR_ARG
            data=self.machine.mem_read(address,size);c.memmove(pointer,data,size);return 0
        except UcError as error:return error.errno
        except BaseException as error:return self.failed(error)
    def invoke(self,function,*args):
        frame=[];self.frames.append(frame)
        try:
            result=function(*args)
            if frame:raise frame[0]
            return result
        finally:self.frames.pop()
    def execute_pacga(self,library,address,instruction,key):
        registers=(c.c_int*31)(*(getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)))
        status=self.invoke(library.macrun_pacga,None,c.cast(self.read,c.c_void_p),c.cast(self.write,c.c_void_p),registers,regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_PC,address,instruction,key)
        if status:raise ValueError('Native PACGA callback failed: '+str(status))
    def install_pac_interrupt(self,path,key,callback):
        library=c.CDLL(path)
        if library.macrun_interrupt_abi() not in (2,3):raise ValueError('Native PAC interrupt ABI mismatch')
        class State(c.Structure):
            _fields_=[('read_reg',c.c_void_p),('write_reg',c.c_void_p),('read_mem',c.c_void_p),('fallback',c.c_void_p),('registers',c.c_int*31),('sp',c.c_int),('pc',c.c_int),('key',c.c_ubyte*16),('calls',c.c_uint64),('error',c.c_int),('native_clock',c.c_int),('clock_deadline',c.c_uint64),('clock_calls',c.c_uint64),('service',c.c_void_p),('service_state',c.c_void_p)]
        state=State();state.read_reg=c.cast(self.read,c.c_void_p);state.write_reg=c.cast(self.write,c.c_void_p);state.read_mem=c.cast(self.memory,c.c_void_p)
        fallback_type=c.CFUNCTYPE(None,c.c_void_p,c.c_uint32,c.c_void_p)
        @fallback_type
        def fallback(opaque,number,user):
            try:
                if state.error:raise ValueError('Native PAC interrupt failed: '+str(state.error))
                callback(self.machine,number,None)
            except BaseException as error:self.failed(error)
        state.fallback=c.cast(fallback,c.c_void_p);state.registers[:]=[getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)];state.sp=regs.UC_ARM64_REG_SP;state.pc=regs.UC_ARM64_REG_PC;state.key[:]=key
        state.native_clock=int(os.environ.get('LUMENWING_NATIVE_CLOCK')=='1')
        library.macrun_pac_interrupt.argtypes=[c.c_void_p,c.c_uint32,c.c_void_p];library.macrun_pac_interrupt.restype=None
        def interrupt(machine,number,user):
            self.invoke(library.macrun_pac_interrupt,None,number,c.byref(state))
            if state.error:raise ValueError('Native PAC interrupt failed: '+str(state.error))
        handle=self.machine.hook_add(UC_HOOK_INTR,interrupt)
        self.machine.native_pac_interrupt=(state,library,fallback,handle)
        if state.native_clock and hasattr(self.machine,'configure_native_clock'):
            try:poll_ns=int(os.environ.get('LUMENWING_HOST_POLL_NS','1000000'))
            except ValueError:poll_ns=1000000
            if not 100000<=poll_ns<=20000000:poll_ns=1000000
            self.machine.configure_native_clock(handle,poll_ns)
            if getattr(getattr(self.machine,'client',None),'debug_clock',None) is not None:
                # Worker fast clocks use virtual time. Expired/observed traps
                # must reach the Python guest clock, not this legacy host shim.
                state.native_clock=0
        return True

class SharedNativeTLV:
    def __init__(self,bridge,path,entry,intercept):
        from arm64_native_tlv import State
        self.bridge=bridge;self.machine=bridge.machine;self.api=self.machine.native_helpers;self.library=library=c.CDLL(path);self.state=state=State();self.handles=[]
        if library.macrun_tlv_abi()!=1:raise ValueError('Native TLV ABI mismatch')
        state.read=c.cast(self.api.read,c.c_void_p);state.write=c.cast(self.api.write,c.c_void_p)
        state.x0,state.tsd,state.lr,state.pc=regs.UC_ARM64_REG_X0,regs.UC_ARM64_REG_TPIDRRO_EL0,regs.UC_ARM64_REG_LR,regs.UC_ARM64_REG_PC
        fallback_type=c.CFUNCTYPE(None,c.c_void_p,c.c_uint64,c.c_uint32,c.c_void_p)
        @fallback_type
        def fallback(opaque,address,size,user):
            try:
                if state.error:raise ValueError('Native TLV register operation failed: '+str(state.error))
                intercept(self.machine,address,size,None)
            except BaseException as error:self.api.failed(error)
        self.fallback=fallback;state.fallback=c.cast(fallback,c.c_void_p)
        library.macrun_tlv_init.argtypes=[c.POINTER(State)];library.macrun_tlv_init.restype=c.c_int
        library.macrun_tlv_release.argtypes=[c.POINTER(State)]
        library.macrun_tlv_remember.argtypes=[c.POINTER(State),c.c_uint64,c.c_uint64,c.c_uint64];library.macrun_tlv_remember.restype=c.c_int
        library.macrun_tlv_invalidate.argtypes=[c.POINTER(State),c.c_uint64]
        library.macrun_tlv_hook.argtypes=[c.c_void_p,c.c_uint64,c.c_uint32,c.c_void_p];library.macrun_tlv_hook.restype=None
        if not library.macrun_tlv_init(c.byref(state)):raise ValueError('Native TLV cache allocation failed')
        def hook(machine,address,size,user):
            self.api.invoke(library.macrun_tlv_hook,None,address,size,c.byref(state))
            if state.error:raise ValueError('Native TLV register operation failed: '+str(state.error))
        try:
            for address in ([entry] if isinstance(entry,int) else entry):self.handles.append(self.machine.hook_add(UC_HOOK_CODE,hook,begin=address,end=address))
        except BaseException:self.close();raise
    def remember(self,descriptor,tsd,target):
        if not self.library.macrun_tlv_remember(c.byref(self.state),descriptor,tsd,target):raise ValueError('Native TLV cache update failed')
    def invalidate(self,descriptor):self.library.macrun_tlv_invalidate(c.byref(self.state),descriptor)
    def report(self):return {key:int(getattr(self.state,key)) for key in ['hits','misses','updates','clears','error']}
    def close(self):
        if self.machine.client.owner_pid!=os.getpid():
            # keep_parent_shared retains this inherited image until process
            # exit; neither its parent's remote hooks nor C cache are ours.
            self.handles=[];return
        for handle in self.handles:self.machine.hook_del(handle)
        self.handles=[]
        if self.state.cache:self.library.macrun_tlv_release(c.byref(self.state))
