"""Actual Apple syscall stubs through the existing, separate-process kernel."""
import fcntl,json,mmap,os,secrets,struct,subprocess,sys,tempfile,time
from pathlib import Path
from types import SimpleNamespace
from shared_client import SharedClient
from kernel_adapter import KernelCpu
from worker_test import fixture
from unicorn import arm64_const as regs,UC_HOOK_CODE,UC_HOOK_MEM_READ_UNMAPPED,UC_MEM_READ_UNMAPPED
from arm64_threads import ThreadedMachVM,CONTEXT

def child(directory,metadata):
    metadata=json.loads(Path(metadata).read_text());_,pages=fixture(metadata['fixture'])
    domain=int(os.environ.get('LUMENWING_TEST_CODE_DOMAIN','0'));client=SharedClient(directory);machine=KernelCpu(client,code_domain=domain)
    if os.environ.get('LUMENWING_TEST_CACHE_AFFINITY')=='1':client.op('cache_affinity',machine.context,enabled=True)
    for address,data in pages:client.map_code(machine.context,address,data)
    initial_data=Path(metadata['data_fixture']).read_bytes()
    demand_pages={address:initial_data[index*4096:(index+1)*4096] for index,address in enumerate(metadata['data_pages'])}
    demand_faults=[]
    def demand_map(machine,access,address,size,value,user):
        base=address&~4095
        if base not in demand_pages:return False
        assert access==UC_MEM_READ_UNMAPPED and size==4 and value==0
        demand_faults.append(dict(address=hex(address),size=size,pc=hex(machine.reg_read(regs.UC_ARM64_REG_PC))))
        data=demand_pages.pop(base)
        data_fd=os.memfd_create('offline-apple-library-data',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);os.ftruncate(data_fd,4096);os.pwrite(data_fd,data,0)
        fcntl.fcntl(data_fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK)
        client.call(dict(op='map_shared',context=machine.context,address=base,offset=0,size=4096,writable=True),fd=data_fd);os.close(data_fd);return True
    client.map_code(machine.context,0x4000,struct.pack('<I',0xd4000001|(0xfffe<<5))+bytes(4092))
    fd=os.memfd_create('offline-native-stack',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);os.ftruncate(fd,4096)
    stack=mmap.mmap(fd,4096);fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK)
    client.call(dict(op='map_shared',context=machine.context,address=0x20000,offset=0,size=4096,writable=True),fd=fd);os.close(fd)
    os.environ['LUMENWING_NATIVE_THREAD_CONTEXT']='1'
    kernel=ThreadedMachVM(machine,SimpleNamespace(limit=16*1024*1024))
    cancelled=ValueError('Offline fault-callback cancellation fixture');cancel_once=[True]
    def fault_cancel(machine,access,address,size,value,user):
        if cancel_once[0]:cancel_once[0]=False;raise cancelled
        return False
    machine.hook_add(UC_HOOK_MEM_READ_UNMAPPED,fault_cancel)
    machine.hook_add(UC_HOOK_MEM_READ_UNMAPPED,demand_map)
    checks=[]
    for symbol,expected,trap_number in [('_getpid',os.getpid(),20),('_mach_task_self',kernel.SELF,-28)]:
        machine.reg_write(regs.UC_ARM64_REG_PC,metadata['entries'][symbol]);machine.reg_write(regs.UC_ARM64_REG_X30,0x4000);machine.reg_write(regs.UC_ARM64_REG_SP,0x21000)
        first=machine.run_slice()
        if first['reason']==2:
            before=json.dumps(machine.state,sort_keys=True)
            try:machine.handle_fault(first)
            except ValueError as error:assert error is cancelled
            else:raise AssertionError('Fault callback swallowed cancellation')
            assert json.dumps(machine.state,sort_keys=True)==before and len(demand_faults)==0
            assert machine.handle_fault(first);first=machine.run_slice()
        machine.dispatch_svc(kernel,first)
        assert machine.reg_read(regs.UC_ARM64_REG_X0)==expected
        final=machine.run_slice()
        assert final['reason']==0 and final['detail']==0xfffe and final['state']['x'][0]==expected,final
        assert kernel.events[-1]['number']==trap_number
        checks.append({'symbol':symbol,'value':expected,'native_trap_number':trap_number})
        if symbol=='_getpid':
            # Apple's own wrapper populated its private cache. A second call
            # must return the same real PID without inventing another syscall.
            events=len(kernel.events);machine.reg_write(regs.UC_ARM64_REG_PC,metadata['entries'][symbol]);machine.reg_write(regs.UC_ARM64_REG_X30,0x4000)
            cached=machine.run_slice();assert cached['reason']==0 and cached['detail']==0xfffe and cached['state']['x'][0]==expected and len(kernel.events)==events
    assert kernel.guest_pid==os.getpid() and kernel.guest_pid!=client.worker_pid
    # Hook actual Apple instructions, then execute their unchanged bytes once.
    hook_calls=[]
    entry=metadata['entries']['_mach_task_self'];original=machine.mem_read(entry,4)
    handle=machine.hook_add(UC_HOOK_CODE,lambda cpu,address,size,user:hook_calls.append((address,size)),begin=entry,end=entry)
    machine.reg_write(regs.UC_ARM64_REG_PC,entry);machine.reg_write(regs.UC_ARM64_REG_X30,0x4000)
    boundary=machine.run_slice();assert boundary['reason']==6 and machine.reg_read(regs.UC_ARM64_REG_PC)==entry
    step=machine.dispatch_code_hook(boundary);assert step['reason']==7 and machine.mem_read(entry,4)==original
    actual_svc=machine.run_slice();machine.dispatch_svc(kernel,actual_svc)
    final=machine.run_slice();assert final['reason']==0 and final['detail']==0xfffe and final['state']['x'][0]==kernel.SELF
    assert hook_calls==[(entry,4)]
    machine.hook_del(handle);machine.reg_write(regs.UC_ARM64_REG_PC,entry)
    assert machine.run_slice()['reason']==0,'Removed code hook left a stale bridge trap'
    # Use the actual existing scheduler/SavedContext path, including detached
    # register edits and update-in-place, without snapshotting guest memory.
    saved_values=[machine.reg_read(register) for register in CONTEXT]
    kernel.save(kernel.current);saved=kernel.current.context
    assert list(saved)==saved_values
    machine.reg_write(regs.UC_ARM64_REG_X0,0x1234);machine.reg_write(regs.UC_ARM64_REG_Q0,(1<<127)|0x5678)
    kernel.load(kernel.current);assert [machine.reg_read(register) for register in CONTEXT]==saved_values
    kernel.save(kernel.current);saved=kernel.current.context
    saved[CONTEXT.index(regs.UC_ARM64_REG_X0)]=0x87654321
    saved[CONTEXT.index(regs.UC_ARM64_REG_Q0)]=(1<<126)|0xabcdef
    kernel.load(kernel.current);assert machine.reg_read(regs.UC_ARM64_REG_X0)==0x87654321 and machine.reg_read(regs.UC_ARM64_REG_Q0)==(1<<126)|0xabcdef
    machine.reg_write(regs.UC_ARM64_REG_X0,0x1111);kernel.save(kernel.current);kernel.load(kernel.current);assert machine.reg_read(regs.UC_ARM64_REG_X0)==0x1111
    foreign=KernelCpu(client)
    try:
        try:foreign.context_restore(machine.context_save())
        except ValueError:pass
        else:raise AssertionError('CPU snapshot crossed a virtual address-space owner')
    finally:foreign.close()
    assert len(demand_faults)==1
    print(json.dumps({'pid':os.getpid(),'worker_pid':client.worker_pid,'context':machine.context,'checks':checks,'actual_apple_data_demand_faults':demand_faults,'fault_cancellation_propagated_unchanged':True,'actual_apple_code_hook_and_original_instruction_step':True,'existing_scheduler_cpu_snapshot_round_trip':True}),flush=True)
    assert sys.stdin.readline().strip()=='release';machine.close();client.close();stack.close()

def main(library,metadata):
    children=[];worker=None;domains=os.environ.get('LUMENWING_TEST_JIT_DOMAINS')=='1';affine=os.environ.get('LUMENWING_TEST_CACHE_AFFINITY')=='1';jit_count=5 if affine else 2 if domains else 1
    with tempfile.TemporaryDirectory(prefix='mr-kernel-') as directory:
        root=Path(directory);os.chmod(root,0o700);(root/'token').write_text(secrets.token_hex(32));os.chmod(root/'token',0o600)
        with (root/'worker.log').open('w+') as log:
            try:
                worker=subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_worker.py')),'--directory',directory,'--library',library,'--profile','simulator-fixture' if domains else 'offline'],stdout=log,stderr=log)
                deadline=time.monotonic()+20
                while not (root/'ready.json').exists():
                    if worker.poll() is not None:log.seek(0);raise RuntimeError(log.read())
                    if time.monotonic()>deadline:raise TimeoutError('Worker readiness')
                    time.sleep(.02)
                for index in range(4):
                    child_env=dict(os.environ,LUMENWING_TEST_CODE_DOMAIN=str(index%(2 if domains else 1)))
                    children.append(subprocess.Popen([sys.executable,__file__,'--client',directory,metadata],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=child_env))
                rows=[]
                for process in children:
                    line=process.stdout.readline()
                    if not line:raise RuntimeError(process.stderr.read())
                    rows.append(json.loads(line))
                inspector=SharedClient(directory);stats=inspector.op('stats');assert stats['jit_instances']==jit_count and stats['contexts']==4,stats
                try:inspector.op('code_domain',rows[0]['context'],domain=1)
                except RuntimeError as error:assert 'Context does not belong' in str(error)
                else:raise AssertionError('Foreign connection changed a code-domain hint')
                try:inspector.op('cache_affinity',rows[0]['context'],enabled=True)
                except RuntimeError as error:assert 'Context does not belong' in str(error)
                else:raise AssertionError('Foreign connection changed VM cache affinity')
                forked=os.fork()
                if forked==0:
                    try:inspector.op('stats')
                    except RuntimeError as error:os._exit(0 if 'forked CPU client' in str(error) else 2)
                    except BaseException:os._exit(3)
                    os._exit(4)
                _,status=os.waitpid(forked,0);assert os.waitstatus_to_exitcode(status)==0,'Inherited connection was used after fork'
                assert inspector.op('stats')['contexts']==4
                assert len({r['pid'] for r in rows})==4
                for process in children:
                    out,err=process.communicate('release\n',timeout=10);assert process.returncode==0,(out,err)
                inspector.close()
                return dict(passed=True,real_client_processes=4,jit_instances=jit_count,checks=rows,worker_stats=stats,inherited_connection_refused_after_actual_fork=True,foreign_domain_change_refused=True,existing_kernel_handlers=True,original_device_opened=False,full_unicorn_adapter=False,simulator_integrated=False,native_display_verified=False)
            finally:
                for process in children:
                    if process.poll() is None:process.terminate();process.wait(timeout=5)
                if worker is not None and worker.poll() is None:worker.terminate();worker.wait(timeout=5)

if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--client':child(sys.argv[2],sys.argv[3])
    elif len(sys.argv)==3:print(json.dumps(main(sys.argv[1],sys.argv[2])),flush=True)
    else:raise SystemExit('kernel_adapter_test.py LIBRARY FIXTURE_METADATA')
