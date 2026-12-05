"""Real CPU hook/return-address changes, cancellation and strict operand validation."""
import json,struct,sys
from provider_adapter_test import main
from shared_client import SharedClient
from kernel_adapter import KernelCpu
from unicorn import UC_HOOK_CODE,UC_HOOK_INTR,arm64_const as regs

def exercise(directory):
    client=SharedClient(directory);original=client.op;packets=[];cancel=[False];failure=ValueError('Hook-policy transport cancellation fixture')
    def tracked(name,*args,**kwargs):
        if name=='hooks':
            packets.append(kwargs['ranges'])
            if cancel[0]:
                cancel[0]=False;original(name,*args,**kwargs);raise failure
        return original(name,*args,**kwargs)
    client.op=tracked;cpu=KernelCpu(client);calls=[]
    program=struct.pack('<II',0xd2800540,0xd4000001)+bytes(4088)
    try:
        cpu.mem_map(0x4000,4096,5);cpu.mem_write(0x4000,program)
        cpu.hook_add(UC_HOOK_INTR,lambda machine,number,user:machine.emu_stop())
        handle=cpu.hook_add(UC_HOOK_CODE,lambda machine,pc,size,user:calls.append(pc),begin=0x4000,end=0x4000)
        before=len(packets)
        for i in range(64):cpu.emu_start(0x4000,0);assert cpu.reg_read(regs.UC_ARM64_REG_X0)==42
        assert calls==[0x4000]*64 and len(packets)==before
        cpu.emu_start(0x4000,0x4004);assert cpu.reg_read(regs.UC_ARM64_REG_PC)==0x4004 and cpu.reg_read(regs.UC_ARM64_REG_X0)==42
        # Restoration is deferred until the next execution or explicit sync.
        # The separate candidate test exercises direct native run and step.
        cpu._sync_code_hooks()
        assert len(packets)==before+2,'Changed return policy was not acknowledged and restored'
        # Equality with a valid integer must not let bool/float bypass validation.
        extra=cpu.hook_add(UC_HOOK_CODE,lambda *args:None,begin=1,end=1);valid=cpu.code_hooks[extra];count=len(packets)
        for bad in (True,1.0):
            cpu.code_hooks[extra]=(valid[0],valid[1],bad,1)
            try:cpu._sync_code_hooks()
            except ValueError:pass
            else:raise AssertionError('Cache equality bypassed invalid hook operand validation')
            assert len(packets)==count
        cpu.code_hooks[extra]=valid;cpu._sync_code_hooks();cpu.hook_del(extra)
        cpu.mem_map(0x8000,4096,5);cpu.mem_write(0x8000,program);cancel[0]=True
        try:cpu.hook_add(UC_HOOK_CODE,lambda *args:None,begin=0x8000,end=0x8000)
        except ValueError as error:assert error is failure
        else:raise AssertionError('Hook update swallowed cancellation')
        count=len(packets);cpu.emu_start(0x8000,0);assert len(packets)==count+1 and cpu.reg_read(regs.UC_ARM64_REG_X0)==42
        other=cpu.hook_add(UC_HOOK_CODE,lambda machine,pc,size,user:calls.append(pc),begin=0x8000,end=0x8000)
        cpu.emu_start(0x8000,0);assert calls[-1]==0x8000 and cpu.reg_read(regs.UC_ARM64_REG_X0)==42
        cpu.hook_del(other);count=len(calls);cpu.emu_start(0x8000,0);assert len(calls)==count
        cpu.hook_del(handle)
        return dict(passed=True,real_native_instructions=True,repeated_runs=64,repeated_policy_packets=0,changed_until_installed_and_retired=True,invalid_equal_operands_refused=True,cancellation_identity_preserved=True,committed_but_unacknowledged_update_resynchronized=True,new_page_policy_and_removal_verified=True,original_device_opened=False,native_display_verified=False)
    finally:cpu.close();client.close()

if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise)))
