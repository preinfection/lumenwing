"""Existing Runner and native Mach handlers through actual shared CPU traps."""
import json,os,struct,sys,threading,time
from pathlib import Path
from types import SimpleNamespace
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from provider_adapter_test import main
from worker_test import fixture
from arm64_memory import Budget
from arm64_threads import ThreadedMachVM
from arm64_runner import Runner
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_INTR,UC_HOOK_CODE,UC_HOOK_MEM_READ_UNMAPPED,UcError,UC_ERR_READ_UNMAPPED,arm64_const as regs

def exercise(directory):
    client=SharedClient(directory);machine=KernelCpu(client);checks=[]
    try:
        machine.mem_map(0x4000,4096,5);machine.mem_write(0x4000,struct.pack('<II',0x91000400,0x17ffffff))
        reference=Uc(UC_ARCH_ARM64,UC_MODE_ARM);reference.mem_map(0x4000,4096);reference.mem_write(0x4000,machine.mem_read(0x4000,8));reference.emu_start(0x4000,0,count=10)
        machine.emu_start(0x4000,0,count=10)
        assert (machine.reg_read(regs.UC_ARM64_REG_X0),machine.reg_read(regs.UC_ARM64_REG_PC))==(reference.reg_read(regs.UC_ARM64_REG_X0),reference.reg_read(regs.UC_ARM64_REG_PC))
        checks.append('finite architectural instruction count matches stock Unicorn')
        machine.reg_write(regs.UC_ARM64_REG_X0,0);machine.emu_start(0x4000,0x4004)
        assert machine.reg_read(regs.UC_ARM64_REG_X0)==1 and machine.reg_read(regs.UC_ARM64_REG_PC)==0x4004
        checks.append('until stops before target instruction')
        machine.mem_write(0x4100,struct.pack('<III',0xd4001001,0xd4200020,0))
        interrupts=[]
        handle=machine.hook_add(UC_HOOK_INTR,lambda cpu,number,user:(interrupts.append((number,cpu.reg_read(regs.UC_ARM64_REG_PC))),cpu.emu_stop()))
        for pc in [0x4100,0x4104,0x4108]:machine.emu_start(pc,0)
        assert interrupts==[(2,0x4104),(7,0x4104),(1,0x4108)],interrupts
        machine.hook_del(handle);checks.append('SVC, genuine BRK and undefined exception state match stock Unicorn')
        marker=RuntimeError('offline interrupt cancellation')
        def cancelled(*args):raise marker
        handle=machine.hook_add(UC_HOOK_INTR,cancelled)
        try:machine.emu_start(0x4100,0x4200)
        except RuntimeError as error:assert error is marker
        else:raise AssertionError('Interrupt cancellation was lost')
        machine.hook_del(handle)
        machine.mem_write(0x4200,struct.pack('<I',0xf9400020));machine.reg_write(regs.UC_ARM64_REG_X1,0x200000)
        try:machine.emu_start(0x4200,0x4204)
        except UcError as error:assert error.errno==UC_ERR_READ_UNMAPPED
        else:raise AssertionError('Genuine unmapped load was lost')
        assert machine.reg_read(regs.UC_ARM64_REG_PC)==0x4200
        def demand_map(cpu,access,address,size,value,user):
            cpu.mem_map(0x200000,4096,3);cpu.mem_write(0x200000,struct.pack('<Q',42));return True
        handle=machine.hook_add(UC_HOOK_MEM_READ_UNMAPPED,demand_map)
        machine.emu_start(0x4200,0x4204,count=1);machine.hook_del(handle)
        assert machine.reg_read(regs.UC_ARM64_REG_X0)==42 and machine.reg_read(regs.UC_ARM64_REG_PC)==0x4204
        checks.append('callback cancellation and fault PC propagate without fabricated recovery')
        checks.append('resolved demand fault retries without consuming the finite instruction count')
        started=time.monotonic();machine.emu_start(0x4000,0,timeout=1000);assert time.monotonic()-started<2
        stopper=threading.Timer(.02,machine.emu_stop);stopper.start()
        try:machine.emu_start(0x4000,0)
        finally:stopper.join()
        assert machine.reg_read(regs.UC_ARM64_REG_PC) in (0x4000,0x4004)
        checks.append('bounded slices return on timeout and external stop at actual architectural state')
    finally:machine.close();client.close()

    metadata=json.loads(Path(__file__).resolve().parents[1].joinpath('shared-kernel-fixture.json').read_text());_,pages=fixture(metadata['fixture'])
    client=SharedClient(directory);machine=KernelCpu(client);calls=[]
    try:
        for address,data in pages:client.map_code(machine.context,address,data)
        data=Path(metadata['data_fixture']).read_bytes()
        for i,address in enumerate(metadata['data_pages']):machine.mem_map(address,4096,3);machine.mem_write(address,data[i*4096:(i+1)*4096])
        sentinel=0x30000;machine.mem_map(sentinel,4096,5);machine.mem_write(sentinel,struct.pack('<I',0xd4200020))
        machine.mem_map(0x20000,4096,3);machine.reg_write(regs.UC_ARM64_REG_SP,0x21000)
        kernel=ThreadedMachVM(machine,Budget(8*1024*1024));runner=Runner(machine,None);runner.use_count=False
        def interrupt(cpu,number,user):
            assert number==2 and runner.in_emulation
            pc=cpu.reg_read(regs.UC_ARM64_REG_PC)-4;assert cpu.mem_read(pc,4)==struct.pack('<I',0xd4001001)
            call=cpu.reg_read(regs.UC_ARM64_REG_X16)
            def invoke():
                assert not runner.in_emulation;calls.append(call)
                if call&(1<<63):kernel.trap(call-(1<<64),pc)
                else:kernel.bsd_trap(call,pc)
            runner.defer(invoke,retry_safe=False)
        machine.hook_add(UC_HOOK_INTR,interrupt)
        for symbol,wanted in [('_getpid',os.getpid()),('_mach_task_self',kernel.SELF)]:
            machine.reg_write(regs.UC_ARM64_REG_X30,sentinel);state={'instructions':0}
            runner.run(metadata['entries'][symbol],sentinel,state,10000,5_000_000)
            assert machine.reg_read(regs.UC_ARM64_REG_PC)==sentinel and machine.reg_read(regs.UC_ARM64_REG_X0)==wanted,(symbol,machine.state)
        checks.append('unchanged existing Runner defers real Apple getpid and mach_task_self to actual native kernel handlers')
        assert calls==[20,(-28)&((1<<64)-1)],calls
    finally:machine.close();client.close()
    return dict(passed=True,checks=checks,original_device_opened=False,simulator_integrated=False,native_display_verified=False)

if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise)),flush=True)
