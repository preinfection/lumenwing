"""Existing VM allocation/zero/release paths over real shared CPU memory."""
import ctypes,errno,fcntl,json,os,secrets,struct,subprocess,sys,tempfile,time
from pathlib import Path
from arm64_mach import HostRegion
from arm64_memory import Budget
from arm64_threads import ThreadedMachVM
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from unicorn import arm64_const as regs

class OwnedTestDirectory(tempfile.TemporaryDirectory):
    def __init__(self,*args,**kwargs):self.owner_pid=os.getpid();super().__init__(*args,**kwargs)
    def cleanup(self):
        if self.owner_pid==os.getpid():return super().cleanup()
        self._finalizer.detach() # An inherited child must never remove its parent's worker endpoint.

def exercise(directory):
    assert HostRegion.__module__=='shared_host_region';client=SharedClient(directory);machine=KernelCpu(client);page=HostRegion.PAGE
    try:
        machine.mem_map(0x20000,page,3);kernel=ThreadedMachVM(machine,Budget(8*1024*1024))
        assert kernel.allocate(kernel.SELF,0x20000,2*page,1)==0
        address,=struct.unpack('<Q',machine.mem_read(0x20000,8));host=kernel.hosts[address][0];original_fd=host.ensure_shared_fd()
        assert machine.mem_read(address,8)==bytes(8)
        machine.mem_write(address,b'abcdefgh');machine.mem_write(address+page,b'preserved')
        assert kernel.madvise_zero(address,page)==0 and machine.mem_read(address,8)==bytes(8) and machine.mem_read(address+page,9)==b'preserved'
        host.retain(0,2*page);alias=0x400000;machine.mem_map_ptr(alias,2*page,3,host.address)
        assert kernel.deallocate(kernel.SELF,address,2*page)==0
        assert machine.mem_read(alias+page,9)==b'preserved'
        machine.mem_unmap(alias,2*page);host.release(0,2*page)
        assert host.shared_fd is None and host.region is None
        try:os.fstat(original_fd)
        except OSError as error:assert error.errno==errno.EBADF
        else:raise AssertionError('Retired host region leaked its owning FD')
    finally:machine.close();client.close()
    # Importing a backing is genuinely shared. A mutation still invalidates
    # executable receivers after the creating guest has unmapped its alias.
    client=SharedClient(directory);writer=KernelCpu(client);reader=KernelCpu(client);source=HostRegion(page,False);imported=None
    try:
        source.region.write(0,struct.pack('<II',0xd2800020,0xd4000001));writer.mem_map_ptr(0x10000,page,3,source.address)
        imported=HostRegion.from_shared_fd(source.ensure_shared_fd(),page);reader.mem_map_ptr(0x8000,page,5,imported.address)
        reader.reg_write(regs.UC_ARM64_REG_PC,0x8000);assert reader.run_slice()['state']['x'][0]==1
        writer.mem_unmap(0x10000,page);source.region.write(0,struct.pack('<I',0xd2800540))
        reader.reg_write(regs.UC_ARM64_REG_PC,0x8000);result=reader.run_slice();assert result['reason']==0 and result['state']['x'][0]==42
        assert ctypes.string_at(imported.address,4)==struct.pack('<I',0xd2800540)
        source.zero(0,page);assert ctypes.string_at(imported.address,16)==bytes(16)
    finally:
        writer.close();reader.close();client.close();source.free(0,page)
        if imported is not None:imported.free(0,page)
    return dict(passed=True,existing_kernel_allocation=True,zero_reclaims_shared_backing=True,live_alias_after_creator_unmap=True,fd_retired_after_final_release=True,imported_backing_is_shared=True,code_invalidation_after_creator_unmap=True,original_device_opened=False,simulator_integrated=False,native_display_verified=False)

def main(library,exercise_fn=exercise,profile='offline'):
    worker=None;owner_pid=os.getpid()
    with OwnedTestDirectory(prefix='mr-provider-') as directory:
        root=Path(directory);os.chmod(root,0o700);(root/'token').write_text(secrets.token_hex(32));os.chmod(root/'token',0o600)
        with (root/'worker.log').open('w+') as log:
            try:
                worker=subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_worker.py')),'--directory',directory,'--library',library,'--profile',profile],stdout=log,stderr=log)
                deadline=time.monotonic()+20
                while not (root/'ready.json').exists():
                    if worker.poll() is not None:log.seek(0);raise RuntimeError(log.read())
                    if time.monotonic()>deadline:raise TimeoutError('Provider worker readiness')
                    time.sleep(.02)
                return exercise_fn(directory)
            finally:
                if owner_pid==os.getpid() and worker is not None and worker.poll() is None:worker.terminate();worker.wait(timeout=5)
if __name__=='__main__':print(json.dumps(main(sys.argv[1])),flush=True)
