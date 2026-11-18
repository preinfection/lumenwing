#!/usr/bin/env python3
"""Direct, bounded function probes of real macOS shared-cache code.

No image initializers or macOS services are provided. The optional unsigned-PAC
mode is for emulator bring-up and does not implement PAC authentication.
"""
import argparse,json,struct,sys
from pathlib import Path
sys.path.insert(0,'/root/macrun-tools/arm64-deps'); sys.path.insert(0,str(Path(__file__).resolve().parent))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_CODE,UcError
from unicorn import arm64_const as regs
from dyld_cache import Cache,Pager
from arm64_cache_bridge import CacheBridge
import arm64_pac

class CachedExecution:
    STACK=0x7000000000; SENTINEL=0x7fff00000000
    def __init__(self,path,unsigned_auth=False,max_bytes=64*1024*1024):
        self.cache=Cache(path); self.unsigned_auth=unsigned_auth; self.machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        # Same CPU model as run_image's unsigned-PAC mode: LSE and LDAPR exist, PAC keys stay disabled.
        if unsigned_auth: self.machine.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
        self.machine.mem_map(self.STACK,2*1024*1024); self.machine.mem_map(self.SENTINEL,4096)
        self.pager=Pager(self.cache,self.machine,max_bytes,unsigned_auth); self.streams={1:bytearray(),2:bytearray()}
        self.bridge=CacheBridge(self.machine,self.streams,self.cache,self.pager); self.result=None
        from arm64_runner import Runner
        self.runner=Runner(self.machine,self.bridge)
        self.machine.hook_add(UC_HOOK_CODE,self.code)
    def close(self): self.cache.close()
    def __enter__(self): return self
    def __exit__(self,*_): self.close()
    def code(self,machine,address,size,user):
        self.result['instructions']+=1; self.result['lastPC']=hex(address)
        if self.runner.intercept(address): return
        instruction=struct.unpack('<I',bytes(machine.mem_read(address,4)))[0]
        if arm64_pac.handle(machine,address,instruction,self.unsigned_auth):
            self.result['unsignedPACInstructions']+=1; return
        if instruction&0xffe0001f==0xd4000001: raise ValueError('A direct cache probe reached an unimplemented Darwin syscall')
    def call(self,library,symbol,arguments=(),instructions=100000,timeout_us=2000000):
        if len(arguments)>8 or instructions<1 or instructions>5000000 or not 1<=timeout_us<=30000000: raise ValueError('Invalid cache probe arguments/budget')
        entry=self.cache.lookup(library,symbol)
        if entry is None: raise ValueError(f'Cached function not found: {library} {symbol}')
        self.result=dict(status='running',library=library,symbol=symbol,entry=hex(entry),instructions=0,unsignedPACInstructions=0,unsignedPointerEmulation=self.unsigned_auth,initializersExecuted=False)
        self.machine.reg_write(regs.UC_ARM64_REG_SP,self.STACK+2*1024*1024-16); self.machine.reg_write(regs.UC_ARM64_REG_LR,self.SENTINEL)
        for index in range(8): self.machine.reg_write(arm64_pac.X[index],arguments[index] if index<len(arguments) else 0)
        start=len(self.bridge.events)
        try:
            self.runner.run(entry,self.SENTINEL,self.result,instructions,timeout_us)
            if self.machine.reg_read(regs.UC_ARM64_REG_PC)!=self.SENTINEL: raise ValueError('Cache probe stopped without returning (instruction/time budget)')
            self.result.update(status='completed',returnValue=self.machine.reg_read(regs.UC_ARM64_REG_X0))
        except (ValueError,UcError,OSError,struct.error) as exc:
            cause=self.pager.error if isinstance(exc,UcError) and self.pager.error is not None else exc
            self.result.update(status='blocked',error=str(cause))
            if cause is not exc: raise cause from exc
            raise
        finally:
            self.result['hostCalls']=self.bridge.events[start:]; self.result['mappedCacheBytes']=self.pager.mapped_bytes
            self.result['guestHeap']=self.bridge.heap.stats()
            self.result['pc']=hex(self.machine.reg_read(regs.UC_ARM64_REG_PC))
            if self.result['status']=='blocked':
                self.result['lastMemoryFault']=self.pager.last_fault
                self.result['registers']={f'x{i}':hex(self.machine.reg_read(arm64_pac.X[i])) for i in range(8)}
        return self.result['returnValue']

def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('cache'); parser.add_argument('library'); parser.add_argument('symbol')
    parser.add_argument('arguments',nargs='*',type=lambda s:int(s,0)); parser.add_argument('--unsigned-pac',action='store_true'); parser.add_argument('--trace',type=Path)
    args=parser.parse_args(); result=None
    with CachedExecution(args.cache,args.unsigned_pac) as execution:
        try: execution.call(args.library,args.symbol,args.arguments); status=0
        except (ValueError,UcError,OSError,struct.error) as exc:
            print(str(exc),file=sys.stderr); status=2
        result=execution.result
    if args.trace: args.trace.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2)); return status

if __name__=='__main__': sys.exit(main())
