"""Actual loader paths over worker-owned COW files, isolated from device data."""
import hashlib,json,os,struct,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from provider_adapter_test import main
from memory_adapter_test import execute,real_cache_pager
from worker_test import fixture
from unicorn import arm64_const as regs

def exercise(directory):
    client=SharedClient(directory);first=KernelCpu(client);second=KernelCpu(client)
    checks=[]
    try:
        with tempfile.TemporaryFile() as source:
            original=struct.pack('<II',0xd2800020,0xd4000001)+bytes(4088)+b'z'*4096
            source.write(original);source.flush();fd=source.fileno();address=0x8000
            first.mem_map_private_file(address,8192,7,fd);second.mem_map_private_file(address,8192,7,fd)
            assert execute(first,address)['reason']==0 and first.reg_read(regs.UC_ARM64_REG_X0)==1
            first.mem_write(address,struct.pack('<I',0xd2800540))
            assert execute(first,address)['reason']==0 and first.reg_read(regs.UC_ARM64_REG_X0)==42
            assert execute(second,address)['reason']==0 and second.reg_read(regs.UC_ARM64_REG_X0)==1
            first.mem_unmap(address+4096,4096)
            assert first.mem_read(address,4)==struct.pack('<I',0xd2800540)
            assert os.pread(fd,8192,0)==original;checks.append('private code edits preserve other context and file')
            before=list(first.mem_regions());quota=client.op('stats')['contexts']
            for bad_size,bad_offset in [(12288,0),(4096,1),(4096,8192)]:
                try:first.mem_map_private_file(0x400000,bad_size,5,fd,bad_offset)
                except (ValueError,RuntimeError):pass
                else:raise AssertionError('Invalid private file range accepted')
            assert list(first.mem_regions())==before and client.op('stats')['contexts']==quota
            checks.append('rejected ranges leave mappings intact')
            # The real native ImagePager takes this branch before any raw mmap.
            from arm64_memory import ImagePager,Budget
            path='/proc/self/fd/'+str(fd)
            image=SimpleNamespace(file_path=path,file_base=0,data=original)
            region=SimpleNamespace(start=0x100000,span=12288,length=4103,offset=0,protection=3,image=image)
            pager=ImagePager(first,Budget(32768));assert pager.map_segment(region)
            assert first.mem_read(region.start,12288)==original[:4103]+bytes(12288-4103)
            first.mem_write(region.start,b'private');assert os.pread(fd,8192,0)==original
            checks.append('existing ImagePager file plus partial tail and zero fill')
            from dyld_cache import Pager
            from unicorn import UC_MEM_READ_UNMAPPED
            mapping=SimpleNamespace(address=0x300000,size=8192,slide=SimpleNamespace(page_size=4096),flags=4,protection=1)
            cache=SimpleNamespace(mappings=[mapping],mapping=lambda address:mapping)
            pager=Pager(cache,first,max_bytes=32768,unsigned_auth=True)
            pager.decoded_backing=SimpleNamespace(descriptor=lambda mapping:fd,map=lambda *args:(_ for _ in ()).throw(AssertionError('A client private view was copied')))
            assert pager.map_fault(first,UC_MEM_READ_UNMAPPED,mapping.address,4,0,None)
            assert pager.map_fault(first,UC_MEM_READ_UNMAPPED,mapping.address+4096,4,0,None)
            assert first.mem_read(mapping.address,8192)==original
            pager.data_const_writer(1);first.mem_write(mapping.address,b'decoded');pager.data_const_writer(-1)
            assert os.pread(fd,8192,0)==original
            assert [(a,b,p) for a,b,p in first.mem_regions() if mapping.address<=a<mapping.address+8192]==[(mapping.address,mapping.address+4095,1),(mapping.address+4096,mapping.address+8191,1)]
            checks.append('existing decoded-cache mapping and scoped DATA_CONST protection')
        # Closed sender FD: mmap retains the source reference, with COW bytes.
        assert second.mem_read(address,8)==original[:8]
        checks.append('closed sender descriptor keeps worker view usable')
    finally:first.close();second.close();client.close()
    # Use the actual native Pager.map_whole with unmodified Apple fixture pages.
    metadata=json.loads(Path(__file__).resolve().parents[1].joinpath('shared-kernel-fixture.json').read_text())
    _,pages=fixture(metadata['fixture']);client=SharedClient(directory);machine=KernelCpu(client)
    try:
        from dyld_cache import Pager
        with tempfile.TemporaryFile() as source:
            source.write(b''.join(data for _,data in pages));source.flush()
            mappings=[SimpleNamespace(address=address,size=4096,slide=None,file=source,file_offset=i*4096,protection=5) for i,(address,data) in enumerate(pages)]
            cache=SimpleNamespace(mappings=mappings);old=os.environ.pop('LUMENWING_CACHE_MAP_WHOLE',None)
            try:pager=Pager(cache,machine,max_bytes=65536,unsigned_auth=True);pager.map_whole()
            finally:
                if old is not None:os.environ['LUMENWING_CACHE_MAP_WHOLE']=old
            for address,data in pages:assert machine.mem_read(address,4096)==data
            data=Path(metadata['data_fixture']).read_bytes()
            for i,address in enumerate(metadata['data_pages']):machine.mem_map(address,4096,3);machine.mem_write(address,data[i*4096:(i+1)*4096])
            machine.reg_write(regs.UC_ARM64_REG_PC,metadata['entries']['_getpid']);event=machine.run_slice()
            assert event['reason']==0 and event['detail']==0x80 and machine.reg_read(regs.UC_ARM64_REG_X16)==20,event
            checks.append('existing cache whole-file provider executes unchanged Apple getpid to real SVC')
    finally:machine.close();client.close()
    return dict(passed=True,checks=checks,actual_lazy_cache=real_cache_pager(directory),original_device_opened=False,simulator_integrated=False,native_display_verified=False)

if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise)),flush=True)
