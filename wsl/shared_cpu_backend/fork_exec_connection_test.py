"""Real fork handoff: detach inherited CPU socket, create a fresh exec context.

This verifies the CPU connection boundary used by fork-then-exec; full native
posix_spawn remains an integration gate, and general guest fork is not claimed.
"""
import json,os,select,signal,struct,sys,time
from pathlib import Path
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from provider_adapter_test import main
from worker_test import fixture
from arm64_memory import Budget
from arm64_threads import ThreadedMachVM
from unicorn import arm64_const as regs

def exercise(directory):
    client=SharedClient(directory);parent=KernelCpu(client);parent.mem_map(0x10000,4096,3);parent.mem_write(0x10000,b'parent')
    before=client.op('stats')['contexts'];reader,writer=os.pipe();pid=os.fork()
    if pid==0:
        os.close(reader);child_client=None;child=None
        try:
            assert client.socket.fileno()==-1,'Inherited socket survived child fork hook'
            try:client.op('stats')
            except RuntimeError as error:assert 'forked CPU client' in str(error)
            else:raise AssertionError('Inherited connection accepted a child request')
            parent.close() # Must not destroy the real parent's remote context.
            child_client=SharedClient(directory);child=KernelCpu(child_client)
            assert child.context is not None and child_client.owner_pid==os.getpid()
            child.mem_map(0x10000,4096,3);assert child.mem_read(0x10000,6)==bytes(6);child.mem_write(0x10000,b'child!')
            metadata=json.loads(Path(__file__).resolve().parents[1].joinpath('shared-kernel-fixture.json').read_text());_,pages=fixture(metadata['fixture'])
            for address,data in pages:child_client.map_code(child.context,address,data)
            data=Path(metadata['data_fixture']).read_bytes()
            for i,address in enumerate(metadata['data_pages']):child.mem_map(address,4096,3);child.mem_write(address,data[i*4096:(i+1)*4096])
            sentinel=0x4000;child.mem_map(sentinel,4096,5);child.mem_write(sentinel,struct.pack('<I',0xd4000001|(0xfffe<<5)))
            child.reg_write(regs.UC_ARM64_REG_X30,sentinel);child.reg_write(regs.UC_ARM64_REG_PC,metadata['entries']['_getpid'])
            kernel=ThreadedMachVM(child,Budget(8*1024*1024));event=child.run_slice();assert event['reason']==0 and event['detail']==0x80
            child.dispatch_svc(kernel,event);event=child.run_slice();assert event['reason']==0 and event['detail']==0xfffe
            assert child.reg_read(regs.UC_ARM64_REG_X0)==os.getpid()
            result=dict(passed=True,pid=os.getpid(),actual_apple_getpid=child.reg_read(regs.UC_ARM64_REG_X0),fresh_context=child.context,inherited_socket_closed=True,fresh_private_data=True)
            child.close();child_client.close();os.write(writer,json.dumps(result).encode());os.close(writer);os._exit(0)
        except BaseException as error:
            try:
                if child is not None:child.close()
                if child_client is not None:child_client.close()
                os.write(writer,json.dumps(dict(passed=False,error=repr(error))).encode())
            finally:os._exit(1)
    os.close(writer);reaped=False
    try:
        ready,_,_=select.select([reader],[],[],20)
        assert ready,'Fresh child context timed out'
        result=json.loads(os.read(reader,8192));actual,status=os.waitpid(pid,0);reaped=True
        assert actual==pid and os.waitstatus_to_exitcode(status)==0 and result['passed'],result
        assert result['pid']==pid and result['actual_apple_getpid']==pid and result['fresh_context']!=parent.context
        assert parent.mem_read(0x10000,6)==b'parent' and client.op('stats')['contexts']==before
        result.update(parent_context_preserved=True,child_context_released=True,full_native_posix_spawn_verified=False,original_device_opened=False,simulator_integrated=False,native_display_verified=False);return result
    finally:
        os.close(reader)
        if not reaped:
            # Only this test's direct, unreaped child; ordinary termination.
            try:os.kill(pid,signal.SIGTERM)
            except ProcessLookupError:pass
            os.waitpid(pid,0)
        parent.close();client.close()

if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise)),flush=True)
