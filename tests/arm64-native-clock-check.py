"""Check optional C clock dispatch against host monotonic time (as 24 MHz mach ticks) and fallback routing."""
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X2,UC_ARM64_REG_X16
import arm64_pac

uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
uc.mem_map(0x1000,0x1000)
# svc #0x80; subs x2,x2,#1; b.ne -8. The end address stops execution.
uc.mem_write(0x1000,b''.join(w.to_bytes(4,'little') for w in (0xd4001001,0xf1000442,0x54ffffc1)))
fallbacks=[]
def fallback(machine,number,user):
    assert number==2
    value=time.monotonic_ns()*3//125  # mach ticks: 24 MHz, as the kernel trap answers (guest_clock)
    fallbacks.append(value)
    machine.reg_write(UC_ARM64_REG_X0,value)
assert arm64_pac.install_native_interrupt(uc,fallback)
assert uc.native_pac_interrupt[0].native_clock
for trap in (0xfffffffd,0xfffffffc):
    uc.reg_write(UC_ARM64_REG_X16,trap)
    uc.reg_write(UC_ARM64_REG_X2,100000)
    start=time.monotonic_ns()
    uc.emu_start(0x1000,0x100c)
    end=time.monotonic_ns()
    assert start*3//125<=uc.reg_read(UC_ARM64_REG_X0)<=end*3//125  # 24 MHz mach ticks
    assert uc.reg_read(UC_ARM64_REG_X2)==0
state=uc.native_pac_interrupt[0]
assert state.clock_calls>0 and len(fallbacks)>0
assert state.clock_calls+len(fallbacks)==200000
print(json.dumps(dict(clock_reads=200000,native_reads=state.clock_calls,normal_path_reads=len(fallbacks),monotonic_bounds_verified=True)))
