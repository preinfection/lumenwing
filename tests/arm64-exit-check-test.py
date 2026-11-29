"""Report precise guest state when memory/code callbacks stop the CPU.

Compare JSON output using the baseline and patched Unicorn libraries.
"""
import json
import struct
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_MEM_READ,UC_HOOK_MEM_WRITE,UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_PC,UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_X2

results=[]
for name,hook,words in [('read',UC_HOOK_MEM_READ,(0xf9400020,0x91000402)),
                         ('write',UC_HOOK_MEM_WRITE,(0xf9000020,0x91000402)),
                         ('code',UC_HOOK_CODE,(0xf9400020,0x91000402))]:
    uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    uc.mem_map(0x1000,0x1000)
    uc.mem_map(0x3000,0x1000)
    uc.mem_write(0x1000,struct.pack('<2I',*words))
    uc.mem_write(0x3000,struct.pack('<Q',0x12345678))
    uc.reg_write(UC_ARM64_REG_X0,0x87654321)
    uc.reg_write(UC_ARM64_REG_X1,0x3000)
    uc.reg_write(UC_ARM64_REG_X2,0x55)
    seen=[]
    def stop(machine,*args):
        seen.append(args[:-1])
        machine.emu_stop()
    if name=='code':uc.hook_add(hook,stop,begin=0x1000,end=0x1000)
    else:uc.hook_add(hook,stop,begin=0x3000,end=0x3007)
    uc.emu_start(0x1000,0x1008)
    results.append(dict(kind=name,pc=uc.reg_read(UC_ARM64_REG_PC),x0=uc.reg_read(UC_ARM64_REG_X0),
                        x2=uc.reg_read(UC_ARM64_REG_X2),memory=bytes(uc.mem_read(0x3000,8)).hex(),callbacks=seen))
print(json.dumps(results,sort_keys=True))
