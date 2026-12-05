"""Opt-in unsigned-pointer execution for a subset of ARM64e instructions.

This is NOT pointer authentication: signing/verification are omitted, and the
cache pager must supply unsigned pointers. PACGA, authenticated loads and other
unimplemented operations are not synthesized. Encodings are checked against
clang-15's ARMv8.3 assembler fixtures in the tests.
"""
import hashlib,os,struct
from unicorn import arm64_const as regs
X=[getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)]
HINTS={0xd503211f,0xd503215f,0xd503219f,0xd50321df,0xd503231f,0xd503235f,0xd503239f,0xd50323df,
       0xd503233f,0xd503237f,0xd50323bf,0xd50323ff,0xd50320ff}

PACGA_KEY=globals().get('PACGA_KEY') or os.urandom(16) # One per run: real CF signs its objects with pacga, and a new key would make every earlier object fail its check.
def is_pacga(instruction): return instruction&0xffe0fc00==0x9ac03000
def native_pacga():
    """Explicit opt-in, with the Python path retained for every other run."""
    path=os.environ.get('LUMENWING_PAC_LIBRARY')
    if not path:return None
    import ctypes
    from unicorn.unicorn_py3.unicorn import uclib
    library=ctypes.CDLL(path)
    call=library.macrun_pacga
    call.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_int),ctypes.c_int,ctypes.c_int,ctypes.c_uint64,ctypes.c_uint32,ctypes.c_char_p]
    call.restype=ctypes.c_int
    registers=(ctypes.c_int*31)(*X)
    def execute(machine,address,instruction):
        if getattr(machine,'macrun_shared_backend',False):
            return machine.native_helpers.execute_pacga(library,address,instruction,PACGA_KEY)
        error=call(machine._uch,uclib.uc_reg_read,uclib.uc_reg_write,registers,regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_PC,address,instruction,PACGA_KEY)
        if error:raise ValueError(f'Native PACGA failed with error {error}')
    return execute

_native_pacga=native_pacga()
def install_native_interrupt(machine,callback):
    """Opt-in native dispatch, retaining the guarded Python syscall/fault path."""
    if os.environ.get('LUMENWING_TCG_PACGA')=='1':
        if os.environ.get('LUMENWING_NATIVE_PAC_INTERRUPT')!='1':
            raise ValueError('TCG PACGA requires the native interrupt checkpoint path')
        import ctypes
        from unicorn.unicorn_py3.unicorn import uclib
        configure=uclib.uc_macrun_set_pacga_key
        configure.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_size_t]
        configure.restype=ctypes.c_int
        key=ctypes.create_string_buffer(PACGA_KEY)
        status=configure(machine._uch,key,16)
        if status:raise ValueError(f'Cannot configure TCG PACGA: Unicorn error {status}')
        machine.macrun_tcg_pacga=True
    if os.environ.get('LUMENWING_NATIVE_PAC_INTERRUPT')!='1':return False
    if getattr(machine,'macrun_shared_backend',False):
        return machine.native_helpers.install_pac_interrupt(os.environ['LUMENWING_PAC_LIBRARY'],PACGA_KEY,callback)
    import ctypes
    from unicorn import UC_HOOK_INTR
    from unicorn.unicorn_py3.unicorn import uclib,uccallback
    library=ctypes.CDLL(os.environ['LUMENWING_PAC_LIBRARY'])
    class State(ctypes.Structure):
        _fields_=[('read_reg',ctypes.c_void_p),('write_reg',ctypes.c_void_p),('read_mem',ctypes.c_void_p),('fallback',ctypes.c_void_p),
                  ('registers',ctypes.c_int*31),('sp',ctypes.c_int),('pc',ctypes.c_int),('key',ctypes.c_ubyte*16),('calls',ctypes.c_uint64),('error',ctypes.c_int),
                  ('native_clock',ctypes.c_int),('clock_deadline',ctypes.c_uint64),('clock_calls',ctypes.c_uint64),
                  ('service',ctypes.c_void_p),('service_state',ctypes.c_void_p)]
    state=State()
    if os.environ.get('LUMENWING_NATIVE_CLOCK')=='1':
        if library.macrun_interrupt_abi() not in (2,3):raise ValueError('Native clock requires interrupt ABI 2 or 3')
        state.native_clock=1
    kind=ctypes.CFUNCTYPE(None,ctypes.c_void_p,ctypes.c_uint32,ctypes.c_void_p)
    @uccallback(machine,kind)
    def fallback(uc,number,user):
        if state.error:raise ValueError(f'Native PACGA interrupt failed with error {state.error}')
        callback(uc,number,user)
    for field,function in [('read_reg',uclib.uc_reg_read),('write_reg',uclib.uc_reg_write),('read_mem',uclib.uc_mem_read),('fallback',fallback)]:
        setattr(state,field,ctypes.cast(function,ctypes.c_void_p).value)
    state.registers[:]=X;state.sp=regs.UC_ARM64_REG_SP;state.pc=regs.UC_ARM64_REG_PC;state.key[:]=PACGA_KEY
    handle=ctypes.c_size_t()
    error=uclib.uc_hook_add(machine._uch,ctypes.byref(handle),ctypes.c_int(UC_HOOK_INTR),ctypes.cast(library.macrun_pac_interrupt,ctypes.c_void_p),
                           ctypes.cast(ctypes.pointer(state),ctypes.c_void_p),ctypes.c_uint64(1),ctypes.c_uint64(0))
    if error:raise ValueError(f'Cannot install native PACGA interrupt: Unicorn error {error}')
    machine.native_pac_interrupt=(state,library,fallback,handle)
    return True

def execute_pacga(machine,address,instruction):
    """PACGA Xd,Xn,Xm|SP in software: a keyed hash in the top 32 bits, the low 32 zero.

    Its architectural contract is a keyed MAC whose key is private to the system, and objc4 uses
    it as a keyed string hash. So this per-run keyed BLAKE2 is valid; it is not QARMA.
    """
    if _native_pacga is not None:return _native_pacga(machine,address,instruction)
    rd,rn,rm=instruction&31,(instruction>>5)&31,(instruction>>16)&31
    left=0 if rn==31 else machine.reg_read(X[rn])
    right=machine.reg_read(regs.UC_ARM64_REG_SP) if rm==31 else machine.reg_read(X[rm])
    digest=hashlib.blake2b(struct.pack('<QQ',left,right),digest_size=4,key=PACGA_KEY).digest()
    if rd!=31: machine.reg_write(X[rd],int.from_bytes(digest,'little')<<32)
    machine.reg_write(regs.UC_ARM64_REG_PC,address+4)
def handle(machine,address,instruction,enabled):
    hints=instruction in HINTS
    reg_op=instruction&0xffffc000==0xdac10000 or instruction&0xfffffbe0==0xdac143e0
    returning=instruction in (0xd65f0bff,0xd65f0fff)
    branching=instruction&0xffdff800==0xd71f0800 or instruction&0xffdff81f==0xd61f081f
    if not (hints or reg_op or returning or branching): return False
    if not enabled: raise ValueError('ARM64e execution requires explicit unsigned-pointer emulation; PAC authentication is not implemented')
    if returning: target=machine.reg_read(regs.UC_ARM64_REG_LR)
    elif branching:
        register=(instruction>>5)&31
        if register==31: raise ValueError('Invalid ARM64e branch register')
        target=machine.reg_read(X[register])
        if instruction&(1<<21): machine.reg_write(regs.UC_ARM64_REG_LR,address+4)
    else: target=address+4
    machine.reg_write(regs.UC_ARM64_REG_PC,target); return True
