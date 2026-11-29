"""arm64_fast_memory: faults handled outside Unicorn resume exactly, protections still hold, and slow hooks are refused."""
import ctypes,mmap,os,struct,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import *
from unicorn.arm64_const import *
import arm64_fast_memory
from arm64_runner import Runner

CODE=0x100000000;DATA=0x200000000;STACK=0x300000000;FAR=0x700000000
def words(*values):return b''.join(struct.pack('<I',value) for value in values)
NOP=0xd503201f

class FastMemoryTests(unittest.TestCase):
    def setUp(self):
        self.machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);self.machine.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        self.fast=arm64_fast_memory.FastMemory(self.machine)
        self.machine.mem_map(CODE,0x4000,5);self.machine.mem_map(DATA,0x4000,3);self.machine.mem_map(STACK,0x10000,3)
        self.seen=[]
    def mapper(self,machine,access,address,size,value,user):
        self.seen.append((access,address));base=address&~0x3fff
        machine.mem_map(base,0x4000,7);machine.mem_write(base,struct.pack('<QQ',0x1111,0x2222));return True
    def run_guest(self,code,count,**registers):
        """Through the real Runner, as a real run goes."""
        self.machine.mem_write(CODE,code)
        for name,value in registers.items():self.machine.reg_write(globals()['UC_ARM64_REG_'+name.upper()],value)
        runner=Runner(self.machine,None);runner.use_count=False;state=dict(instructions=0)
        runner.run(CODE,CODE+4*count,state,1<<40,5_000_000)
    def reg(self,name):return self.machine.reg_read(globals()['UC_ARM64_REG_'+name.upper()])
    def test_off_unless_asked(self):
        old=os.environ.pop('LUMENWING_FAST_MEMORY',None)
        try:self.assertIsNone(arm64_fast_memory.install(Uc(UC_ARCH_ARM64,UC_MODE_ARM)))
        finally:
            if old is not None:os.environ['LUMENWING_FAST_MEMORY']=old
    def test_unmapped_load_is_mapped_by_the_handler_and_resumes_at_the_load(self):
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.mapper)
        self.run_guest(words(0x910004a5,0xf9400022,0x910004a5,0xf9000422,NOP),4,x1=FAR,x5=0) # add x5; ldr x2,[x1]; add x5; str x2,[x1,#8]
        self.assertEqual(self.seen,[(UC_MEM_READ_UNMAPPED,FAR)])
        self.assertEqual(self.reg('x2'),0x1111);self.assertEqual(self.reg('x5'),2) # The add before the fault ran once.
        self.assertEqual(bytes(self.machine.mem_read(FAR+8,8)),struct.pack('<Q',0x1111))
    def test_writeback_happens_once(self):
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.mapper)
        self.run_guest(words(0xf8408422,NOP),1,x1=FAR) # ldr x2,[x1],#8
        self.assertEqual((self.reg('x1'),self.reg('x2')),(FAR+8,0x1111))
        self.run_guest(words(0xa9bf7bfd,NOP),1,sp=0x710004000,x29=7,x30=9) # stp x29,x30,[sp,#-16]!
        self.assertEqual(self.reg('sp'),0x710003ff0);self.assertEqual(bytes(self.machine.mem_read(0x710003ff0,16)),struct.pack('<QQ',7,9))
    def test_access_across_a_page_edge_faults_on_the_second_page(self):
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.mapper);self.machine.mem_write(DATA+0x3ff8,struct.pack('<Q',5))
        self.run_guest(words(0xa9400c22,NOP),1,x1=DATA+0x3ff8) # ldp x2,x3,[x1]
        self.assertEqual(self.seen,[(UC_MEM_READ_UNMAPPED,DATA+0x4000)]);self.assertEqual((self.reg('x2'),self.reg('x3')),(5,0x1111))
    def test_fetch_fault_is_mapped_and_runs(self):
        def code(machine,access,address,size,value,user):
            self.seen.append((access,address));machine.mem_map(address,0x4000,5);machine.mem_write(address,words(0xd2800540,0xd65f03c0));return True # mov x0,#42; ret
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,code)
        self.run_guest(words(0xd63f0020,NOP),1,x1=FAR) # blr x1
        self.assertEqual(self.seen,[(UC_MEM_FETCH_UNMAPPED,FAR)]);self.assertEqual(self.reg('x0'),42)
    def test_returning_to_the_stop_address_ends_the_run_though_the_page_before_it_is_unmapped(self):
        # Measured, Unicorn 2.1.4: on reaching the stop address it also looks up the page before. A real run's sentinel has nothing below it.
        sentinel=0x7fff00000000;self.machine.mem_map(sentinel,0x1000)
        self.machine.mem_write(CODE,words(0xd2800540,0xd65f03c0));self.machine.reg_write(UC_ARM64_REG_LR,sentinel) # mov x0,#42; ret
        runner=Runner(self.machine,None);runner.use_count=False;runner.run(CODE,sentinel,dict(instructions=0),1<<40,5_000_000)
        self.assertEqual((self.reg('x0'),self.reg('pc')),(42,sentinel))
    def test_handlers_run_in_order_until_one_maps_and_ranges_are_honoured(self):
        order=[]
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:order.append('ranged') or True,begin=0x900000000,end=0x900000fff)
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:order.append('first') or False)
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:order.append('second') or self.mapper(*a))
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:order.append('third') or True)
        self.run_guest(words(0xf9400022,NOP),1,x1=FAR)
        self.assertEqual(order,['first','second'])
    def test_a_fault_nobody_maps_is_the_same_error_as_before(self):
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:False)
        with self.assertRaises(UcError) as caught:self.run_guest(words(0xf9400022,NOP),1,x1=FAR)
        self.assertEqual(caught.exception.errno,UC_ERR_READ_UNMAPPED);self.assertEqual(self.reg('pc'),CODE)
    def test_a_removed_handler_is_not_called(self):
        handle=self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.mapper);self.machine.hook_del(handle)
        with self.assertRaises(UcError):self.run_guest(words(0xf9400022,NOP),1,x1=FAR)
        self.assertEqual(self.seen,[])
    def test_read_only_page_refuses_a_store_even_after_a_load_filled_the_tlb(self):
        self.machine.mem_map(0x800000000,0x4000,1);self.machine.mem_write(0x800000000,struct.pack('<Q',5))
        with self.assertRaises(UcError) as caught:self.run_guest(words(0xf9400023,0xf9000022,NOP),2,x1=0x800000000,x2=9)
        self.assertEqual(caught.exception.errno,UC_ERR_WRITE_PROT);self.assertEqual(bytes(self.machine.mem_read(0x800000000,8)),struct.pack('<Q',5))
    def test_protection_changes_reach_warm_pages(self):
        store=words(0xf9000022,NOP);load=words(0xf9400022,NOP)
        self.run_guest(store,1,x1=DATA);self.machine.mem_protect(DATA,0x4000,1)
        with self.assertRaises(UcError) as caught:self.run_guest(store,1,x1=DATA)
        self.assertEqual(caught.exception.errno,UC_ERR_WRITE_PROT)
        self.run_guest(load,1,x1=DATA);self.machine.mem_protect(DATA,0x4000,0)
        with self.assertRaises(UcError) as caught:self.run_guest(load,1,x1=DATA)
        self.assertEqual(caught.exception.errno,UC_ERR_READ_PROT)
        self.machine.mem_protect(DATA,0x4000,3);self.run_guest(load,1,x1=DATA);self.machine.mem_unmap(DATA,0x4000)
        with self.assertRaises(UcError) as caught:self.run_guest(load,1,x1=DATA)
        self.assertEqual(caught.exception.errno,UC_ERR_READ_UNMAPPED)
    def test_remap_to_other_host_memory_is_what_the_guest_then_reads(self):
        self.machine.mem_write(DATA,struct.pack('<Q',1));load=words(0xf9400022,NOP);self.run_guest(load,1,x1=DATA)
        self.buffer=mmap.mmap(-1,0x4000);self.buffer[:8]=struct.pack('<Q',99)
        self.machine.mem_unmap(DATA,0x4000);self.machine.mem_map_ptr(DATA,0x4000,3,ctypes.addressof(ctypes.c_char.from_buffer(self.buffer)))
        self.run_guest(load,1,x1=DATA);self.assertEqual(self.reg('x2'),99)
        self.run_guest(words(0xf9000422,NOP),1,x1=DATA);self.assertEqual(self.buffer[8:16],struct.pack('<Q',99)) # A guest store lands in that host memory.
    def test_data_is_not_executable_and_rewritten_code_is_retranslated(self):
        self.machine.mem_write(DATA,words(NOP,NOP))
        with self.assertRaises(UcError) as caught:self.machine.emu_start(DATA,DATA+4)
        self.assertEqual(caught.exception.errno,UC_ERR_FETCH_PROT)
        self.machine.mem_protect(CODE,0x4000,7)
        self.run_guest(words(0xd2800020,NOP),1);self.assertEqual(self.reg('x0'),1)
        self.run_guest(words(0xd2800040,NOP),1);self.assertEqual(self.reg('x0'),2)
        # The guest replaces its own instruction, then calls it.
        self.machine.mem_write(CODE+0x100,words(0xd2800020,0xd65f03c0))
        self.run_guest(words(0x94000040,0xb9010022,0x9400003e,NOP),3,x1=CODE,x2=0xd2800040)
        self.assertEqual(self.reg('x0'),2)
    def test_slow_memory_hooks_are_refused_by_name(self):
        for kind in (UC_HOOK_MEM_READ,UC_HOOK_MEM_WRITE,UC_HOOK_MEM_READ_AFTER,UC_HOOK_MEM_WRITE_PROT,UC_HOOK_MEM_UNMAPPED|UC_HOOK_MEM_WRITE):
            with self.assertRaisesRegex(ValueError,'[Ff]ast memory mode'):self.machine.hook_add(kind,lambda *a:None)
    def test_other_hooks_still_reach_unicorn(self):
        hits=[];handle=self.machine.hook_add(UC_HOOK_CODE,lambda machine,address,size,user:hits.append(address),begin=CODE+4,end=CODE+4)
        self.run_guest(words(NOP,NOP,NOP),2);self.assertEqual(hits,[CODE+4])
        self.machine.hook_del(handle)
    def test_it_is_faster_than_stock_on_a_call_load_store_loop(self):
        """A floor, not the measured figure (about 8x here): this fails if the mode stops helping."""
        import time
        loop=words(0xf9400022,0x91000442,0xf9000022,0x94000004,0xf1000400,0x54ffff61,NOP,
                   0xa9bf7bfd,0x910003fd,0xf9400423,0x8b020063,0xf9000423,0xa8c17bfd,0xd65f03c0)
        def timed(machine):
            machine.mem_write(CODE,loop);best=None
            for _ in range(3):
                machine.reg_write(UC_ARM64_REG_X0,300000);machine.reg_write(UC_ARM64_REG_X1,DATA);machine.reg_write(UC_ARM64_REG_SP,STACK+0x8000)
                started=time.perf_counter();machine.emu_start(CODE,CODE+24);spent=time.perf_counter()-started;best=spent if best is None else min(best,spent)
            return best
        stock=Uc(UC_ARCH_ARM64,UC_MODE_ARM);stock.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        stock.mem_map(CODE,0x4000,5);stock.mem_map(DATA,0x4000,3);stock.mem_map(STACK,0x10000,3);stock.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:False)
        self.machine.hook_add(UC_HOOK_MEM_UNMAPPED,lambda *a:False)
        self.assertLess(timed(self.machine)*3,timed(stock))

if __name__=='__main__':unittest.main(verbosity=2)
