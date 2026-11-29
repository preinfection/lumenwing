"""Guarded TCG memmove: real instructions, overlaps, fallbacks and code invalidation."""
import json
import random
import struct
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn import arm64_const as r
from arm64_fast_memory import FastMemory
from arm64_native_memmove import TCGMemmove

machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
FastMemory(machine)
machine.mem_map(0x1000,0x1000,7)
entry=bytes.fromhex('030001cb7f0002eb430e0054')
marker=struct.pack('<II',0xd2800029,0xd65f03c0) # mov x9,#1; ret
machine.mem_write(0x1000,entry+marker)
machine.mem_write(0x11d0,marker) # Both directions of the original b.lo fallback.
machine.mem_protect(0x1000,0x1000,5)
machine.mem_map(0x4000,0x8000,3)
helper=TCGMemmove(machine,0x1000,0)
rng=random.Random(7314)
def invoke(dst,src,length):
    for reg,value in [(r.UC_ARM64_REG_X0,dst),(r.UC_ARM64_REG_X1,src),
                      (r.UC_ARM64_REG_X2,length),(r.UC_ARM64_REG_X9,0),
                      (r.UC_ARM64_REG_LR,0x1200),(r.UC_ARM64_REG_X19,0x183749)]:
        machine.reg_write(reg,value)
    machine.emu_start(0x1000,0x1200)
    assert machine.reg_read(r.UC_ARM64_REG_PC)==0x1200
    assert machine.reg_read(r.UC_ARM64_REG_X0)==dst
    assert machine.reg_read(r.UC_ARM64_REG_X19)==0x183749
    return machine.reg_read(r.UC_ARM64_REG_X9)
try:
    for case in range(240):
        original=rng.randbytes(0x8000)
        size=rng.choice([0,1,7,15,16,31,63,64,257,1023,1024,4095,8193])
        src=rng.randrange(len(original)-size+1);dst=rng.randrange(len(original)-size+1)
        expected=bytearray(original);expected[dst:dst+size]=original[src:src+size]
        machine.mem_write(0x4000,original)
        assert invoke(0x4000+dst,0x4000+src,size)==0,case
        assert bytes(machine.mem_read(0x4000,len(original)))==expected,case
    assert helper.state.calls==240
    original=bytes(machine.mem_read(0x4000,0x8000))
    for dst,src,size in [(0x4000,0x2000,16),(0x1000,0x4000,32),
                         (0x4000,0xfffffffffffffff0,32),(0x4000,0xbff0,32),
                         (0x4000,0x4000,33*1024*1024)]:
        assert invoke(dst,src,size)==1
        assert bytes(machine.mem_read(0x4000,0x8000))==original
    # Fresh protections and remaps must be checked on every invocation.
    machine.mem_protect(0x5000,0x1000,1)
    assert invoke(0x5000,0x4000,32)==1
    machine.mem_protect(0x5000,0x1000,7)
    assert invoke(0x5000,0x4000,32)==1
    machine.mem_unmap(0x5000,0x1000)
    assert invoke(0x5000,0x4000,32)==1
    machine.mem_map(0x5000,0x1000,3)
    assert invoke(0x5000,0x4000,32)==0
    before=helper.state.calls
    # Unicorn requires explicit TB invalidation for host-written code. A newly
    # translated rewritten entry must execute that code, never the intrinsic.
    machine.mem_write(0x1000,marker)
    machine.ctl_remove_cache(0x1000,0x1014)
    machine.ctl_remove_cache(0x1000,0x1014)
    assert invoke(0x5000,0x4000,32)==1
    assert helper.state.calls==before
    machine.mem_write(0x1000,entry+marker)
    machine.ctl_remove_cache(0x1000,0x1014)
    machine.ctl_remove_cache(0x1000,0x1014)
    assert invoke(0x5000,0x4000,32)==0
    final=dict(calls=helper.state.calls,bytes=helper.state.bytes,
               guarded_fallbacks=helper.state.fallbacks,cases=240,all_pixels_match=True)
finally:helper.close()
assert invoke(0x5000,0x4000,32)==1
print(json.dumps(final))
