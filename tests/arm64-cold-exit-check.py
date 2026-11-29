"""Compare full guest states at synchronous stops against a checkpoint emulator.

Run once with the checkpoint library and --out, then the experimental library
with --compare. Includes live scalar/vector values and stop/redirect callbacks.
"""
import argparse
import hashlib
import json
import random
import struct
from pathlib import Path
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_MEM_READ,UC_HOOK_MEM_WRITE,UC_HOOK_CODE
from unicorn import arm64_const as r

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out',type=Path)
parser.add_argument('--compare',type=Path)
args=parser.parse_args()
randoms=random.Random(67304)
results=[]
for case in range(200):
    machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    machine.mem_map(0x1000,0x1000,5)
    machine.mem_map(0x4000,0x2000,3)
    code=[]
    for step in range(8):
        rd=3+step
        code += [0x91000400|(rd<<5)|rd, # add xd,xd,#1
                 0xab000000|(((rd+1)%18)<<16)|(rd<<5)|rd,
                 0xf9400000|(step<<10)|(20<<5)|12,
                 0xca000000|(12<<16)|(rd<<5)|rd,
                 0xf9000000|(step<<10)|(21<<5)|rd,
                 0x3dc00000|(step<<10)|(20<<5)|step,
                 0x4e208400|(((step+1)%8)<<16)|(step<<5)|step,
                 0x3d800000|(step<<10)|(21<<5)|step,
                 0x91000400|(rd<<5)|rd]
    raw=struct.pack('<'+'I'*len(code),*code)
    machine.mem_write(0x1000,raw)
    machine.mem_write(0x4000,randoms.randbytes(0x2000))
    scalar=[getattr(r,f'UC_ARM64_REG_X{i}') for i in range(31)]
    vectors=[getattr(r,f'UC_ARM64_REG_Q{i}') for i in range(32)]
    for register in scalar:machine.reg_write(register,randoms.getrandbits(64))
    for register in vectors:machine.reg_write(register,randoms.getrandbits(128))
    machine.reg_write(r.UC_ARM64_REG_X20,0x4100)
    machine.reg_write(r.UC_ARM64_REG_X21,0x5100)
    machine.reg_write(r.UC_ARM64_REG_SP,0x5ff0)
    machine.reg_write(r.UC_ARM64_REG_NZCV,randoms.getrandbits(4)<<28)
    mode=('read','write','code','redirect')[case%4]
    target=randoms.randrange(1,17)
    observed=[]
    def memory(uc,kind,address,size,value,user):
        observed.append((kind,address,size,value))
        if len(observed)==target:uc.emu_stop()
    def instruction(uc,address,size,user):
        observed.append((address,size))
        if mode=='redirect':uc.reg_write(r.UC_ARM64_REG_PC,0x1800)
        else:uc.emu_stop()
    if mode in ('read','write'):
        machine.hook_add(UC_HOOK_MEM_READ if mode=='read' else UC_HOOK_MEM_WRITE,memory,begin=0x4000,end=0x5fff)
        end=0x1000+len(raw)
    else:
        address=0x1000+4*randoms.randrange(len(code))
        machine.hook_add(UC_HOOK_CODE,instruction,begin=address,end=address)
        end=0x1800 if mode=='redirect' else 0x1000+len(raw)
    machine.emu_start(0x1000,end)
    assert observed,(case,mode)
    results.append(dict(case=case,mode=mode,observed=observed,
        scalar=[machine.reg_read(reg) for reg in scalar],vectors=[machine.reg_read(reg) for reg in vectors],
        pc=machine.reg_read(r.UC_ARM64_REG_PC),sp=machine.reg_read(r.UC_ARM64_REG_SP),
        nzcv=machine.reg_read(r.UC_ARM64_REG_NZCV),
        memory_sha256=hashlib.sha256(bytes(machine.mem_read(0x4000,0x2000))).hexdigest()))
serialized=json.dumps(results,sort_keys=True)
if args.out:args.out.write_text(serialized)
if args.compare:
    baseline=json.loads(args.compare.read_text())
    for actual,expected in zip(json.loads(serialized),baseline):
        assert actual==expected,(actual['case'],actual['mode'],actual,expected)
    assert len(baseline)==len(results)
print(json.dumps(dict(cases=len(results),states_sha256=hashlib.sha256(serialized.encode()).hexdigest(),
                      checkpoint_match=bool(args.compare))))
