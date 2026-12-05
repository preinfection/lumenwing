"""Opt-in fast guest memory: LUMENWING_FAST_MEMORY=1. Stock Unicorn 2.1.4, no rebuild.

Measured on bare Unicorn (work of Nov 9, scratch benchmarks): arithmetic runs at about 2,700 MIPS, but
  - every guest store took about 38 ns: with the MMU off each page counts as executable, and Unicorn never marks an
    executable page dirty, so every store goes through its slow helper;
  - once any UC_HOOK_MEM_READ or UC_HOOK_MEM_WRITE hook exists, on any range, code translated afterwards sends every
    load and store through the helpers too;
  - a UC_HOOK_MEM_UNMAPPED hook that covers a page also keeps that page's stores slow.
A call/load/store loop ran at 68 MIPS; with this module, 525.

What it changes:
  1. Virtual-TLB mode with our own C fill (arm64_tlb_fill.c), so data pages are not executable in the TLB.
  2. No memory hooks inside Unicorn. The fill refuses a page that has no mapping, which ends emu_start with an
     error at the faulting instruction; Runner.run asks handle() here, which calls the same fault handlers in the
     same order, and execution resumes at that instruction. Handlers are given the faulting PAGE address (Unicorn's
     ARM page is 1 KiB) and size 1, not the exact address and size. A fault nobody maps is raised as the same
     UC_ERR_*_UNMAPPED error as before.
  3. UC_HOOK_MEM_READ/WRITE hooks are refused by name. Callers that used them do something else in this mode:
     the commpage's undefined-field check is off (such a read returns the page's zero), and IOSurface write
     tracking compares pixel bytes when asked.
"""
import ctypes,hashlib,os,subprocess
from unicorn import (UcError,UC_ERR_EXCEPTION,UC_MEM_FETCH,UC_MEM_WRITE,UC_ERR_FETCH_UNMAPPED,UC_ERR_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED,UC_HOOK_MEM_FETCH_UNMAPPED,UC_HOOK_MEM_READ,
                     UC_HOOK_MEM_READ_AFTER,UC_HOOK_MEM_READ_UNMAPPED,UC_HOOK_MEM_UNMAPPED,UC_HOOK_MEM_WRITE,UC_HOOK_MEM_WRITE_UNMAPPED,
                     UC_HOOK_MEM_FETCH_PROT,UC_HOOK_MEM_READ_PROT,UC_HOOK_MEM_WRITE_PROT,UC_HOOK_TLB_FILL,UC_MEM_FETCH_UNMAPPED,
                     UC_MEM_READ_UNMAPPED,UC_MEM_WRITE_UNMAPPED,UC_TLB_VIRTUAL)

def enabled():return os.environ.get('LUMENWING_FAST_MEMORY')=='1'

class Record(ctypes.Structure):
    _fields_=[('address',ctypes.c_uint64),('fills',ctypes.c_uint64),('type',ctypes.c_int32),('fault',ctypes.c_int32),('mem_read',ctypes.c_void_p)]

SOURCE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'arm64_tlb_fill.c')
def helper():
    """The compiled fill, built once per source version into a private cache folder."""
    with open(SOURCE,'rb') as stream:digest=hashlib.sha256(stream.read()).hexdigest()[:16]
    folder=os.environ.get('LUMENWING_HELPER_DIR') or os.path.join(os.path.expanduser('~'),'.cache','macrun')
    path=os.path.join(folder,f'tlb-fill-{digest}.so')
    if not os.path.exists(path):
        os.makedirs(folder,exist_ok=True);partial=f'{path}.{os.getpid()}'
        subprocess.run(['gcc','-O2','-shared','-fPIC','-o',partial,SOURCE],check=True)
        os.replace(partial,path)
    return ctypes.CDLL(path)

UNMAPPED=UC_HOOK_MEM_READ_UNMAPPED|UC_HOOK_MEM_WRITE_UNMAPPED|UC_HOOK_MEM_FETCH_UNMAPPED
assert UNMAPPED==UC_HOOK_MEM_UNMAPPED
SLOW=UC_HOOK_MEM_READ|UC_HOOK_MEM_READ_AFTER|UC_HOOK_MEM_WRITE|UC_HOOK_MEM_READ_PROT|UC_HOOK_MEM_WRITE_PROT|UC_HOOK_MEM_FETCH_PROT

class FastMemory:
    def __init__(self,machine):
        import unicorn.unicorn_py3.unicorn as binding
        self.machine=machine;self.record=Record();self.handlers=[];self.next_handle=-1;self.faults=0;self.library=helper()
        self.record.mem_read=ctypes.cast(binding.uclib.uc_mem_read,ctypes.c_void_p).value
        machine.ctl_tlb_mode(UC_TLB_VIRTUAL)
        handle=ctypes.c_size_t();add=binding.uclib.uc_hook_add
        status=add(machine._uch,ctypes.byref(handle),ctypes.c_int(UC_HOOK_TLB_FILL),ctypes.cast(self.library.macrun_tlb_fill,ctypes.c_void_p),
                   ctypes.cast(ctypes.pointer(self.record),ctypes.c_void_p),ctypes.c_uint64(1),ctypes.c_uint64(0))
        if status:raise ValueError(f'Cannot install the TLB fill: Unicorn error {status}')
        self.inner_add=machine.hook_add;self.inner_del=machine.hook_del
        self.sync_faults=getattr(binding.uclib,'uc_macrun_sync_faults',None) is not None and os.environ.get('LUMENWING_SYNC_FAULTS','1')=='1'
        machine.hook_add=self.hook_add;machine.hook_del=self.hook_del;machine.fast_memory=self
    def hook_add(self,htype,callback,user_data=None,begin=1,end=0,*args,**kwargs):
        if htype&UNMAPPED:
            if htype&~UNMAPPED:raise ValueError('Fast memory mode takes unmapped-access hooks only on their own')
            if self.sync_faults:
                # The Dynarmic-backed libunicorn runs these inside the faulting access (no stop and resume), which lets it
                # drop per-access halt checks; a fault nobody maps still ends emu_start with the unmapped-access error.
                return self.inner_add(htype,callback,user_data,begin,end,*args,**kwargs)
            self.next_handle-=1;self.handlers.append((self.next_handle,htype,callback,user_data,begin,end));return self.next_handle
        if htype&SLOW:raise ValueError(f'Fast memory mode has no memory hooks inside the emulator (hook type {htype:#x}): each one sends every guest load or store through a slow path')
        return self.inner_add(htype,callback,user_data,begin,end,*args,**kwargs)
    def hook_del(self,handle):
        if isinstance(handle,int) and handle<0:
            self.handlers=[entry for entry in self.handlers if entry[0]!=handle];return None
        return self.inner_del(handle)
    def handle(self,error):
        """After emu_start failed. True when a fault handler mapped the page, so the guest can resume at its pc. A fault nobody maps
        is raised as the unmapped-access error Unicorn would have given with hooks."""
        if os.environ.get('LUMENWING_FAST_DEBUG'):
            from unicorn.arm64_const import UC_ARM64_REG_PC
            pc=self.machine.reg_read(UC_ARM64_REG_PC)
            try:word=bytes(self.machine.mem_read(pc,4)).hex()
            except Exception:word='unreadable'
            import sys;print(f'fast-memory error={error!r} errno={getattr(error,"errno",None)} fault={self.record.fault} address={self.record.address:#x} type={self.record.type} fills={self.record.fills} pc={pc:#x} word={word}',file=sys.stderr,flush=True)
        code=getattr(error,'errno',None)
        if code==UC_ERR_FETCH_UNMAPPED: # Translation blocks never cross a page, so the pc is the address that could not be fetched.
            from unicorn.arm64_const import UC_ARM64_REG_PC
            address=self.machine.reg_read(UC_ARM64_REG_PC);kind=UC_MEM_FETCH
        elif code==UC_ERR_EXCEPTION and self.record.fault:address=self.record.address;kind=self.record.type
        else:return False
        self.record.fault=0;self.faults+=1
        access,wanted,failure=((UC_MEM_WRITE_UNMAPPED,UC_HOOK_MEM_WRITE_UNMAPPED,UC_ERR_WRITE_UNMAPPED) if kind==UC_MEM_WRITE else
                               (UC_MEM_FETCH_UNMAPPED,UC_HOOK_MEM_FETCH_UNMAPPED,UC_ERR_FETCH_UNMAPPED) if kind==UC_MEM_FETCH else
                               (UC_MEM_READ_UNMAPPED,UC_HOOK_MEM_READ_UNMAPPED,UC_ERR_READ_UNMAPPED))
        for _,htype,callback,user_data,begin,end in list(self.handlers):
            if not htype&wanted or (begin<=end and not begin<=address<=end):continue
            if callback(self.machine,access,address,1,0,user_data):return True
        self.last_unmapped=address
        if code==failure:return False
        raise UcError(failure) from None

def install(machine):
    """On when asked for by LUMENWING_FAST_MEMORY=1. Before any hook or mapping. Returns the FastMemory, or None when off."""
    if enabled() and getattr(machine,'macrun_shared_backend',False):return machine.enable_checked_memory()
    return FastMemory(machine) if enabled() else None
