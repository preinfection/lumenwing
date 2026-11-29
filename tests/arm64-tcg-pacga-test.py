"""Actual guest PACGA instructions: keyed results, registers and default-off behavior."""
import ctypes as c
import hashlib
import json
import random
import struct
from unicorn import Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib

configure=uclib.uc_macrun_set_pacga_key
configure.argtypes=[c.c_void_p,c.c_void_p,c.c_size_t];configure.restype=c.c_int
count=uclib.uc_macrun_pacga_count
count.argtypes=[c.c_void_p];count.restype=c.c_uint64
x=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(31)]
registers=x+[r.UC_ARM64_REG_SP,r.UC_ARM64_REG_NZCV]
rng=random.Random(45928)
machines=[]
for _ in range(2):
    uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    uc.mem_map(0x1000,0x1000)
    uc.mem_write(0x1000,struct.pack('<I',0x9ac13002))
    try:uc.emu_start(0x1000,0x1004)
    except UcError:pass
    else:raise AssertionError('PACGA enabled without explicit per-engine key')
    machines.append(uc)
cases=0
for batch in range(64):
    keys=[rng.randbytes(16),rng.randbytes(16)]
    for index,uc in enumerate(machines):
        key=c.create_string_buffer(keys[index])
        assert configure(uc._uch,key,16)==0
    for _ in range(32):
        for index,uc in enumerate(machines):
            key=keys[index]
            initial=[rng.getrandbits(64) for _ in range(32)]+[rng.randrange(16)<<28]
            for reg,value in zip(registers,initial):uc.reg_write(reg,value)
            rd,rn,rm=[rng.randrange(32) for _ in range(3)]
            instruction=0x9ac03000|rd|(rn<<5)|(rm<<16)
            uc.mem_write(0x1000,struct.pack('<I',instruction))
            left=initial[rn] if rn!=31 else 0
            right=initial[rm] # Register 31 is SP for this operand.
            result=int.from_bytes(hashlib.blake2b(struct.pack('<QQ',left,right),digest_size=4,key=key).digest(),'little')<<32
            expected=list(initial)
            if rd!=31:expected[rd]=result
            uc.emu_start(0x1000,0x1004)
            actual=[uc.reg_read(reg) for reg in registers]
            assert actual==expected,(batch,index,rd,rn,rm,actual,expected)
            assert uc.reg_read(r.UC_ARM64_REG_PC)==0x1004
            cases+=1
assert sum(count(uc._uch) for uc in machines)==cases
print(json.dumps(dict(cases=cases,all_keyed_results_and_registers_match=True,
                      actual_tcg_calls=sum(count(uc._uch) for uc in machines),
                      default_off_verified=True,independent_engines=2)))
