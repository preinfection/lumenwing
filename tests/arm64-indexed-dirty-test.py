"""Guest self-modifying stores, TLB collisions and executable mapping reuse."""
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib
from arm64_fast_memory import install

uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
if os.environ.get('LUMENWING_CPU_PAGE_SIZE'):uc.ctl_set_page_size(int(os.environ['LUMENWING_CPU_PAGE_SIZE']))
install(uc)
uc.mem_map(0x1000,0x2000)
uc.mem_write(0x1000,struct.pack('<II',0xb9000001,0xd65f03c0)) # str w1,[x0]; ret
base=0x100000000
addresses=[base+i*0x10000 for i in range(513)]
observed=[]
def execute(address):
    uc.reg_write(r.UC_ARM64_REG_LR,0x2000)
    uc.emu_start(address,0x2000)
    value=uc.reg_read(r.UC_ARM64_REG_X0)
    observed.append(value)
    return value
def write_guest(address,word):
    uc.reg_write(r.UC_ARM64_REG_X0,address)
    uc.reg_write(r.UC_ARM64_REG_X1,word)
    execute(0x1000)
for i,address in enumerate(addresses):
    uc.mem_map(address,0x1000)
    uc.mem_write(address,struct.pack('<II',0xd2800000|(i<<5),0xd65f03c0))
    assert execute(address)==i
for turn in range(3):
    for i,address in enumerate(reversed(addresses)):
        value=i+1024+turn*1024
        write_guest(address,0xd2800000|(value<<5))
        # No explicit cache removal: a guest store must invalidate its code.
        assert execute(address)==value
    for i in range(turn,len(addresses),3):
        address=addresses[i]
        uc.mem_unmap(address,0x1000);uc.mem_map(address,0x1000)
        uc.mem_write(address,struct.pack('<II',0xd2800060,0xd65f03c0))
        assert execute(address)==3
# A block crossing a target page boundary is dirtied on both pages.
cross=base+0x4000000
uc.mem_map(cross,0x2000)
uc.mem_write(cross+0xffc,struct.pack('<III',0xd2800080,0x91000400,0xd65f03c0))
assert execute(cross+0xffc)==5
write_guest(cross+0x1000,0x91000800)
assert execute(cross+0xffc)==6
write_guest(cross+0xffc,0xd28000c0)
assert execute(cross+0xffc)==8
values=(c.c_uint64*2)()
uclib.uc_macrun_dirty_counts.argtypes=[c.c_void_p,c.POINTER(c.c_uint64)]
uclib.uc_macrun_dirty_counts(uc._uch,values)
enabled=os.environ.get('LUMENWING_TLB_DIRTY_INDEX')=='1'
assert values[0 if enabled else 1]>0
if not enabled: assert values[0]==0
print(json.dumps(dict(guest_states=len(observed),digest=hashlib.sha256(json.dumps(observed).encode()).hexdigest(),indexed=values[0],scanned=values[1],cpu_page_size=uc.ctl_get_page_size(),fast_memory=os.environ.get('LUMENWING_FAST_MEMORY')=='1')))
