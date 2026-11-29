"""Colliding translated targets preserve invalidation, faults and CPU state."""
import ctypes as c,hashlib,json,os,struct,time
from unittest.mock import patch
from unicorn import Uc,UcError,UC_ARCH_ARM64,UC_MODE_ARM,UC_PROT_READ,UC_PROT_WRITE,UC_PROT_ALL
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib
counter=uclib.uc_macrun_tb_victim_counts;counter.argtypes=[c.c_void_p,c.POINTER(c.c_uint64)];counter.restype=None
REGS=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(29)]+[r.UC_ARM64_REG_FP,r.UC_ARM64_REG_LR,r.UC_ARM64_REG_SP,r.UC_ARM64_REG_PC,r.UC_ARM64_REG_NZCV]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]

def execute(enabled):
    with patch.dict(os.environ,LUMENWING_TB_VICTIM_CACHE=str(int(enabled))):u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    u.ctl_set_page_size(4096);a=0x10000;b=a+0x1000000;end=0x5000000
    # add x0,x0,#1; subs x2,x2,#1; b.eq return; br x10/x11; ret
    body=[0x91000400,0xf1000442,0x54000040,0xd61f0140,0xd65f03c0]
    for address,branch in [(a,0xd61f0140),(b,0xd61f0160)]:
        u.mem_map(address,4096);words=list(body);words[3]=branch;u.mem_write(address,struct.pack('<5I',*words))
    for i,reg in enumerate(REGS):u.reg_write(reg,(i+1)*0x12345678)
    u.reg_write(r.UC_ARM64_REG_LR,end);u.reg_write(r.UC_ARM64_REG_X10,b);u.reg_write(r.UC_ARM64_REG_X11,a)
    observations=[];started=time.monotonic()
    def run(iterations):
        u.reg_write(r.UC_ARM64_REG_X0,0);u.reg_write(r.UC_ARM64_REG_X2,iterations);u.emu_start(a,end)
        return [u.reg_read(reg) for reg in REGS]
    state=run(200000);assert u.reg_read(r.UC_ARM64_REG_X0)==200000
    counts=(c.c_uint64*2)();counter(u._uch,counts)
    assert bool(counts[0])==enabled,(enabled,list(counts))
    # Rewrite either primary/victim entry; execute the changed code, never a
    # stale block. Then remove execute permission and require its real fault.
    u.mem_write(b,struct.pack('<I',0x91000c00));u.ctl_remove_cache(b,b+20)
    observations.append(run(10)[0]);assert observations[-1]==20
    u.mem_protect(b,4096,UC_PROT_READ|UC_PROT_WRITE)
    try:run(10)
    except UcError as error:observations.append(error.errno);observations.append(u.reg_read(r.UC_ARM64_REG_PC));assert observations[-1]==b
    else:raise AssertionError('Victim bypassed execute protection')
    u.mem_protect(b,4096,UC_PROT_ALL);assert run(10)[0]==20
    u.mem_unmap(b,4096);u.mem_map(b,4096);words=list(body);words[0]=0x91001400;words[3]=0xd61f0160
    u.mem_write(b,struct.pack('<5I',*words));observations.append(run(10)[0]);assert observations[-1]==30
    u.ctl_flush_tb();observations.append(run(10)[0]);assert observations[-1]==30
    return dict(state=state,observations=observations,counts=list(counts),seconds=time.monotonic()-started)

baseline=execute(False);candidate=execute(True)
assert baseline['state']==candidate['state'];assert baseline['observations']==candidate['observations']
for row in (baseline,candidate):row['state_digest']=hashlib.sha256(json.dumps(row.pop('state')).encode()).hexdigest()
print(json.dumps(dict(exact_state_and_fault_match=True,baseline=baseline,candidate=candidate,synthetic_only=True,live_fps_evidence=False)))
