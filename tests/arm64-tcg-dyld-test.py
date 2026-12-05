"""Compare actual translated loader metadata calls against the Python bridge contract."""
import ctypes as c
import os
from pathlib import Path
import random
import struct
import sys
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
sys.path.insert(0,'/root/macrun-tools/arm64-deps')
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_ERR_ARG
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib
from arm64_tcg_dyld import Record,install
from arm64_cache_bridge import CacheBridge

configure=uclib.uc_macrun_set_dyld
configure.argtypes=[c.c_void_p,c.POINTER(Record),c.c_uint32];configure.restype=c.c_int
count=uclib.uc_macrun_dyld_count
count.argtypes=[c.c_void_p,c.c_uint32];count.restype=c.c_uint64
rng=random.Random(81035)
uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
uc.mem_map(0x1000,0x2000)
# An unconfigured entry is ordinary guest code, and an enabled entry leaves
# every register except the ABI return value and PC unchanged.
word=0xd28000e0 # mov x0,#7
uc.mem_write(0x1000,struct.pack('<II',word,0xd65f03c0))
uc.reg_write(r.UC_ARM64_REG_LR,0x2000)
uc.emu_start(0x1000,0x2000)
assert uc.reg_read(r.UC_ARM64_REG_X0)==7
registers=[getattr(r,f'UC_ARM64_REG_X{i}') for i in range(31)]+[r.UC_ARM64_REG_SP,r.UC_ARM64_REG_NZCV]
cases=0
for platform,minimum,sdk in ((1,0xa0f00,0xb0000),(1,0x1b0000,0x1b0200),(7,0x120000,0x120100)):
    bridge=CacheBridge.__new__(CacheBridge)
    bridge.main_header=lambda:0
    bridge.build_version=lambda header:(platform,minimum,sdk)
    for kind in range(5):
        if kind==3 and platform!=1: continue
        value=platform|(sdk<<32)
        record=Record(0x1000,value,CacheBridge.macos_fall_set(sdk),word,kind)
        assert configure(uc._uch,c.pointer(record),1)==0
        initial_count=count(uc._uch,0)
        values=[0,1,7,8,9,12,0xffffffff,(sdk<<32)|platform,((sdk+1)<<32)|platform,
                (CacheBridge.macos_fall_set(sdk)<<32)|0xffffffff]
        values += [rng.getrandbits(64) for _ in range(300)]
        for a in values:
            b=rng.getrandbits(64)
            initial=[rng.getrandbits(64) for _ in registers]
            initial[0],initial[1],initial[30],initial[-1]=a,b,0x2000,rng.randrange(16)<<28
            for reg,v in zip(registers,initial):uc.reg_write(reg,v)
            if kind==0: expected=value
            elif kind==1: expected=a&0xffffffff
            elif kind==2: expected=int((a&0xffffffff) in (7,8,9,12))
            elif kind==3: expected=CacheBridge.version_at_least(bridge,0,a,2,{})
            else: expected=int((a&0xffffffff)==(b&0xffffffff) and a>>32>=b>>32)
            uc.emu_start(0x1000,0x2000)
            actual=[uc.reg_read(reg) for reg in registers]
            initial[0]=expected
            assert actual==initial,(kind,a,actual,initial)
            assert uc.reg_read(r.UC_ARM64_REG_PC)==0x2000
            cases+=1
        assert count(uc._uch,0)-initial_count==len(values)
last_count=count(uc._uch,0)
# Rewritten code is ordinary guest code after Unicorn's required invalidation.
uc.mem_write(0x1000,struct.pack('<I',0xd2800120)) # mov x0,#9
uc.ctl_remove_cache(0x1000,0x1008)
uc.emu_start(0x1000,0x2000)
assert uc.reg_read(r.UC_ARM64_REG_X0)==9
assert count(uc._uch,0)==last_count
assert configure(uc._uch,None,33)==UC_ERR_ARG
assert configure(uc._uch,None,1)==UC_ERR_ARG
bad=(Record*2)(Record(0x1000,0,0,word,0),Record(0x1000,0,0,word,0))
assert configure(uc._uch,bad,2)==UC_ERR_ARG
assert count(uc._uch,0)==last_count
assert configure(uc._uch,None,0)==0
uc.emu_start(0x1000,0x2000)
assert uc.reg_read(r.UC_ARM64_REG_X0)==9
# The installer never captures writable header metadata, or enables by default.
bridge=SimpleNamespace(main_header=lambda:0x2000,read=lambda a,n:struct.pack('<I',0),machine=uc)
os.environ.pop('LUMENWING_TCG_DYLD',None)
assert install(bridge)==set()
os.environ['LUMENWING_TCG_DYLD']='1'
assert install(bridge)==set()
uc.mem_protect(0x2000,0x1000,5)
bridge.read=lambda address,size:bytes(uc.mem_read(address,size))
bridge.CODE=0x6000000000;bridge.CODE_SIZE=65536
bridge.calls={0x1000:'_dyld_program_sdk_at_least',0x1010:'_dyld_get_base_platform',0x1020:'_dyld_version_token_at_least'}
bridge.build_version=lambda header:(1,0x1b0000,0x1b0200)
bridge.macos_fall_set=CacheBridge.macos_fall_set
assert install(bridge)=={0x1000}
installed_count=bridge.tcg_dyld_counts().get('_dyld_program_sdk_at_least',0)
for query,expected in (((0x1b0200<<32)|1,1),((0x1b0300<<32)|1,0),((0x1b0200<<32)|7,0)):
    uc.reg_write(r.UC_ARM64_REG_X0,query)
    uc.emu_start(0x1000,0x2000)
    assert uc.reg_read(r.UC_ARM64_REG_X0)==expected,(query,expected,uc.reg_read(r.UC_ARM64_REG_X0),bridge.tcg_dyld_counts())
assert bridge.tcg_dyld_counts()=={'_dyld_program_sdk_at_least':installed_count+3}
print({'actual_translated_calls':cases+3,'full_register_state':'matched','rewrites':'ordinary guest code','default':'off','installer':'read-only metadata configured'})
