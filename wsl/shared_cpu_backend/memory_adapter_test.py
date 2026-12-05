"""Offline native memory behavior, stock-Unicorn comparison and real cache pager."""
import fcntl,hashlib,json,os,secrets,struct,subprocess,sys,tempfile,time
from pathlib import Path
from unicorn import Uc,UcError,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_INTR,UC_ERR_WRITE_PROT,UC_ERR_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED,arm64_const as regs
from unicorn.unicorn_py3.unicorn import uclib
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from shared_memory import SharedBacking

def page(*words):return struct.pack('<'+'I'*len(words),*words)+bytes(4096-4*len(words))
def execute(machine,entry):
    if isinstance(machine,KernelCpu):
        machine.reg_write(regs.UC_ARM64_REG_PC,entry);smc=0
        for _ in range(32):
            event=machine.run_slice(10000)
            if event['reason']==8:
                smc+=1;event=machine.step_instruction()
                if event['reason']==7:continue
            if event['reason']==1:continue
            if event['reason']==2 and machine.handle_fault(event):continue
            event['smc_boundaries']=smc;return event
        raise AssertionError('Native execution did not reach its bounded stop')
    try:machine.emu_start(entry,0,count=10000)
    except UcError as error:return dict(reason=2,errno=error.errno)
    return dict(reason=0)
def fresh(directory,native):
    if native:return KernelCpu(SharedClient(directory))
    machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);machine.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX);machine.hook_add(UC_HOOK_INTR,lambda cpu,number,user:cpu.emu_stop());return machine
def close(machine):
    if isinstance(machine,KernelCpu):machine.close();machine.client.close()
def snapshot(machine,target,size=16):
    return dict(registers=[machine.reg_read(getattr(regs,'UC_ARM64_REG_X'+str(i))) for i in range(5)],pc=machine.reg_read(regs.UC_ARM64_REG_PC),memory=bytes(machine.mem_read(target,size)).hex())
def behavior(directory,native,case):
    machine=fresh(directory,native);code=0x4000;target=0x8000
    try:
        if case=='protected-loader-write':
            machine.mem_map(target,4096,1);machine.mem_write(target,struct.pack('<Q',19))
            machine.mem_map(code,4096,5);machine.mem_write(code,page(0xf9400020,0xd4000001));machine.reg_write(regs.UC_ARM64_REG_X1,target)
            assert execute(machine,code)['reason']==0 and machine.reg_read(regs.UC_ARM64_REG_X0)==19
            # Use a fresh instruction address for the protection comparison;
            # stock Unicorn requires explicit TC invalidation for host edits.
            store_code=0x5000;machine.mem_map(store_code,4096,5);machine.mem_write(store_code,page(0xf9000020,0xd4000001));machine.reg_write(regs.UC_ARM64_REG_X0,37)
            fault=execute(machine,store_code)
            if native:assert fault['reason']==2 and fault['detail']==1 and fault['fault_access']==2
            else:assert fault['errno']==UC_ERR_WRITE_PROT
            return snapshot(machine,target)
        if case=='clipped-regions':
            machine.mem_map(target,12288,3);machine.mem_protect(target+4096,4096,1)
            first=list(machine.mem_regions());machine.mem_unmap(target+4096,4096);machine.mem_map(target+4096,4096,0)
            machine.mem_write(target+4096,b'actual host initializer');second=list(machine.mem_regions())
            return dict(initial=first,after=second,host_read=bytes(machine.mem_read(target+4096,23)).hex())
        if case=='mapping-boundaries':
            machine.mem_map(target,8192,3);machine.mem_map(target+8192,4096,3)
            first=list(machine.mem_regions());machine.mem_protect(target+4096,8192,3)
            return dict(initial=first,after_same_protection=list(machine.mem_regions()))
        if case.startswith('lse-'):
            content=bytearray(page());struct.pack_into('<Q',content,0,7);struct.pack_into('<II',content,128,0xd2800020,0xd4000001)
            machine.mem_map(target,4096,7);machine.mem_write(target,bytes(content));assert execute(machine,target+128)['reason']==0
        else:
            machine.mem_map(target,4096,7);machine.mem_write(target,page(0xd2800020,0xd4000001));assert execute(machine,target)['reason']==0
        machine.mem_map(code,4096,5);machine.reg_write(regs.UC_ARM64_REG_X1,target)
        if case=='scalar-code-store':
            machine.mem_write(code,page(0xb9000022,0xd61f0020));machine.reg_write(regs.UC_ARM64_REG_X2,0xd2800540)
        elif case=='pair-code-store':
            machine.mem_write(code,page(0xa8810c22,0xd61f0080));machine.reg_write(regs.UC_ARM64_REG_X4,target)
            machine.reg_write(regs.UC_ARM64_REG_X2,(0x91000c00<<32)|0xd2800040);machine.reg_write(regs.UC_ARM64_REG_X3,(0xd503201f<<32)|0xd4000001)
        elif case=='exclusive-code-store':machine.mem_write(code,page(0x885f7c22,0x5280a802,0x72ba5002,0x88037c22,0x35ffff83,0xd61f0020))
        elif case=='lse-overlapping-swap':machine.mem_write(code,page(0xb8228022,0xd4000001));machine.reg_write(regs.UC_ARM64_REG_X2,13)
        elif case=='lse-overlapping-add':machine.mem_write(code,page(0xb8220022,0xd4000001));machine.reg_write(regs.UC_ARM64_REG_X2,13)
        elif case in ('lse-matching-cas','lse-mismatching-cas'):
            machine.mem_write(code,page(0x88a27c23,0xd4000001));machine.reg_write(regs.UC_ARM64_REG_X2,7 if case=='lse-matching-cas' else 5);machine.reg_write(regs.UC_ARM64_REG_X3,13)
        else:raise ValueError('Unknown memory behavior')
        result=execute(machine,code);assert result['reason']==0,result
        return snapshot(machine,target)
    finally:close(machine)

def borrowed_aliases(directory):
    machine=fresh(directory,True);backing=SharedBacking(8192);backing.write(4096,struct.pack('<Q',77))
    try:
        machine.mem_map_ptr(0x10000,4096,3,backing.address+4096);machine.mem_map_ptr(0x20000,4096,1,backing.address+4096)
        machine.mem_write(0x10000,struct.pack('<Q',88));assert backing.read(4096,8)==struct.pack('<Q',88) and machine.mem_read(0x20000,8)==struct.pack('<Q',88)
        before=list(machine.mem_regions())
        try:machine.mem_map(0x10000,4096)
        except RuntimeError:pass
        else:raise AssertionError('Overlapping mapping accepted')
        assert list(machine.mem_regions())==before
        try:machine.mem_map_ptr(0x30000,4096,3,1)
        except ValueError:pass
        else:raise AssertionError('Unknown live host pointer copied as an alias')
        machine.mem_unmap(0x10000,4096);assert machine.mem_read(0x20000,8)==struct.pack('<Q',88)
        return dict(shared_aliases=True,overlap_atomic=True,unknown_pointer_refused=True)
    finally:close(machine)

def real_cache_pager(directory):
    from dyld_cache import Cache,Pager
    from arm64_threads import ThreadedMachVM
    machine=fresh(directory,True);calls=[]
    try:
        with Cache(Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')) as cache:
            pager=Pager(cache,machine,max_bytes=16*1024*1024,unsigned_auth=True);kernel=ThreadedMachVM(machine,pager.budget)
            machine.mem_map(0x4000,4096,5);machine.mem_write(0x4000,page(0xd4000001|(0xfffe<<5)))
            machine.mem_map(0x20000,16384,3);machine.reg_write(regs.UC_ARM64_REG_SP,0x24000)
            for symbol,expected in [('_getpid',os.getpid()),('_mach_task_self',kernel.SELF)]:
                entry=cache.lookup('/usr/lib/system/libsystem_kernel.dylib',symbol);assert entry
                machine.reg_write(regs.UC_ARM64_REG_X30,0x4000);event=execute(machine,entry);machine.dispatch_svc(kernel,event)
                final=execute(machine,machine.reg_read(regs.UC_ARM64_REG_PC))
                assert final['reason']==0 and final['detail']==0xfffe and machine.reg_read(regs.UC_ARM64_REG_X0)==expected,final
                calls.append(dict(symbol=symbol,value=expected))
            return dict(actual_apple_calls=calls,existing_pager_mapped_bytes=pager.mapped_bytes,regions=len(list(machine.mem_regions())),original_device_opened=False)
    finally:close(machine)

def immutable_large_write_and_fault_errors(directory):
    machine=fresh(directory,True);address=0x100000;payload=bytes(range(256))*16384;calls=[];original_call=machine.client.call
    try:
        machine.mem_map(address,len(payload),1)
        def counted(request,fd=None):calls.append(request.get('op'));return original_call(request,fd=fd)
        machine.client.call=counted;started=time.perf_counter();machine.mem_write(address,payload);elapsed=time.perf_counter()-started;machine.client.call=original_call
        assert calls==['host_write_fd'],calls
        assert hashlib.sha256(machine.mem_read(address,len(payload))).digest()==hashlib.sha256(payload).digest()
        fd=os.memfd_create('offline-rejected-mutable-source',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        try:
            os.ftruncate(fd,4096);fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK)
            try:machine.client.call(dict(op='host_write_fd',context=machine.context,address=address,size=4,offset=0),fd=fd)
            except RuntimeError as error:assert 'immutable' in str(error)
            else:raise AssertionError('Mutable write source accepted')
            assert machine.mem_read(address,64)==payload[:64]
        finally:os.close(fd)
        for action,expected in [(lambda:machine.mem_read(0xdead0000,8),UC_ERR_READ_UNMAPPED),(lambda:machine.mem_write(0xdead0000,b'x'),UC_ERR_WRITE_UNMAPPED)]:
            try:action()
            except UcError as error:assert error.errno==expected
            else:raise AssertionError('Actual unmapped memory did not preserve the Unicorn error type')
        marker=RuntimeError('Offline host cancellation fixture');original_read=machine.client.read
        def cancelled(*args):raise marker
        machine.client.read=cancelled
        try:machine.mem_read(address,8)
        except RuntimeError as error:assert error is marker
        else:raise AssertionError('Host cancellation became a fabricated memory result')
        finally:machine.client.read=original_read
        return dict(bytes=len(payload),write_requests=1,write_seconds=elapsed,scope='This isolated host-write transfer only',immutable_source_required=True,actual_memory_fault_types_preserved=True,host_cancellation_propagated=True)
    finally:machine.client.call=original_call;close(machine)

def main(library):
    worker=None
    with tempfile.TemporaryDirectory(prefix='mr-memory-') as directory:
        root=Path(directory);os.chmod(root,0o700);(root/'token').write_text(secrets.token_hex(32));os.chmod(root/'token',0o600)
        with (root/'worker.log').open('w+') as log:
            try:
                worker=subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_worker.py')),'--directory',directory,'--library',library],stdout=log,stderr=log)
                deadline=time.monotonic()+20
                while not (root/'ready.json').exists():
                    if worker.poll() is not None:log.seek(0);raise RuntimeError(log.read())
                    if time.monotonic()>deadline:raise TimeoutError('Worker readiness')
                    time.sleep(.02)
                cases=[]
                for case in ['protected-loader-write','clipped-regions','mapping-boundaries','scalar-code-store','pair-code-store','exclusive-code-store','lse-overlapping-swap','lse-overlapping-add','lse-matching-cas','lse-mismatching-cas']:
                    reference=behavior(directory,False,case);actual=behavior(directory,True,case);assert actual==reference,dict(case=case,reference=reference,actual=actual);cases.append(case)
                return dict(passed=True,reference_library=str(uclib._name),differential_cases=cases,aliases=borrowed_aliases(directory),large_host_write=immutable_large_write_and_fault_errors(directory),real_cache_pager=real_cache_pager(directory),original_device_opened=False,simulator_integrated=False,native_display_verified=False)
            finally:
                if worker is not None and worker.poll() is None:worker.terminate();worker.wait(timeout=5)

if __name__=='__main__':print(json.dumps(main(sys.argv[1])),flush=True)
