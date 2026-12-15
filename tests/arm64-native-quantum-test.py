"""Compare exact CPU state after repeated synchronous native scheduling stops."""
import hashlib,json,os,struct,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
from arm64_runner import Runner
from arm64_native_quantum import NativeQuantum

library=os.environ['LUMENWING_NATIVE_QUANTUM']
quantum_ns=int(os.environ.get('LUMENWING_QUANTUM_TEST_NS','20000'))
stress_context=os.environ.get('LUMENWING_QUANTUM_TEST_CONTEXT','1')=='1'
clock_reads=os.environ.get('LUMENWING_QUANTUM_TEST_CLOCK')=='1'
words=(0xf9400129,0xd53be04a,0x8b090000,0xca000021,0x4ee18400,
       0xf1000442,0x54ffff41,0xd280000a,0xd65f03c0) if clock_reads else (
        0xf9400129,0x8b090000,0xca000021,0x4ee18400,0xf1000442,0x54ffff61,0xd65f03c0)
code=struct.pack('<'+'I'*len(words),*words)
registers=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(29)]+[
    r.UC_ARM64_REG_FP,r.UC_ARM64_REG_LR,r.UC_ARM64_REG_SP,r.UC_ARM64_REG_PC,
    r.UC_ARM64_REG_NZCV]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]

def execute(enabled):
    u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    u.ctl_set_page_size(4096)
    u.mem_map(0x10000,4096);u.mem_write(0x10000,code)
    u.mem_map(0x20000,16384)
    u.mem_write(0x20000,b''.join(struct.pack('<Q',0x20000+8*((i+1)%1024)) for i in range(1024)))
    for i,reg in enumerate(registers):u.reg_write(reg,(i+1)*0x12345678)
    u.reg_write(r.UC_ARM64_REG_LR,0x30000)
    u.reg_write(r.UC_ARM64_REG_X9,0x20000)
    u.reg_write(r.UC_ARM64_REG_X2,2_000_000)
    runner=Runner(u,None);runner.use_count=False
    services=[]
    def service():
        pc=u.reg_read(r.UC_ARM64_REG_PC)
        # A counter read may split a block. Every service still resumes at
        # an actual instruction; final registers/memory must match exactly.
        assert (0x10000<=pc<0x10000+len(code) and pc%4==0) if clock_reads else pc in (0x10000,0x10018),hex(pc)
        if not stress_context:
            services.append(pc)
            return
        saved=u.context_save()
        # A scheduler can restore another thread's complete CPU context.
        # Destroy all register banks, then restore the interrupted thread.
        for reg in registers:u.reg_write(reg,0)
        u.context_restore(saved)
        services.append(pc)
    if enabled:runner.native_quantum=NativeQuantum(u,library,service,quantum_ns)
    started=time.monotonic()
    try:runner.run(0x10000,0x30000,dict(instructions=0),1,10_000_000)
    finally:
        report=runner.native_quantum.report() if enabled else None
        if enabled:runner.native_quantum.close()
    state=[u.reg_read(reg) for reg in registers]
    assert state[2]==0,state[2]
    assert u.reg_read(r.UC_ARM64_REG_PC)==0x30000
    return dict(state=state,memory=hashlib.sha256(bytes(u.mem_read(0x20000,16384))).hexdigest(),
                seconds=time.monotonic()-started,services=len(services),native=report)

baseline=execute(False);native=execute(True)
assert native['state']==baseline['state']
assert native['memory']==baseline['memory']
assert native['services']>=(100 if quantum_ns==20_000 else 1),native
for record in (baseline,native):
    record['register_digest']=hashlib.sha256(json.dumps(record.pop('state')).encode()).hexdigest()
print(json.dumps(dict(exact_register_and_memory_match=True,baseline=baseline,native=native,
                      clock_read_variant=clock_reads,
                      live_fps_evidence=False)))
