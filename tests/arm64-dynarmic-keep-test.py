"""Short native ARM64 fragments validate the opt-in exec translation cache."""
import ctypes
import mmap
import os
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unicorn import Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_READ, UC_PROT_ALL, UC_HOOK_CODE, UC_ERR_FETCH_PROT
from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X3
from unicorn.unicorn_py3.unicorn import uclib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))

AVAILABLE = os.environ.get('LUMENWING_DYNARMIC_KEEP') == '1' and hasattr(uclib,'uc_macrun_park')


@unittest.skipUnless(AVAILABLE,'requires the opt-in Dynarmic keep backend')
class TranslationKeep(unittest.TestCase):
    BASE=0x180000000
    PAGE=4096

    def setUp(self):
        self.buffers=[];self.machines=[]
        self.park=uclib.uc_macrun_park
        self.park.argtypes=[ctypes.c_void_p,ctypes.c_uint64,ctypes.c_uint64]
        self.park.restype=ctypes.c_int
        self.count=uclib.uc_macrun_keep_counts
        self.count.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint64)]
        self.count.restype=None

    def tearDown(self):
        for machine in self.machines:
            for first,last,_ in list(machine.mem_regions()):machine.mem_unmap(first,last-first+1)
        self.machines.clear()
        for buffer in self.buffers:buffer.close()

    def machine(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);self.machines.append(machine);return machine

    def map(self,machine,value=42,perms=UC_PROT_ALL,address=None):
        buffer=mmap.mmap(-1,self.PAGE);self.buffers.append(buffer)
        buffer[:8]=struct.pack('<II',0xd2800000|(value<<5),0xd503201f) # mov x0,#value; nop
        pointer=ctypes.addressof(ctypes.c_ubyte.from_buffer(buffer))
        machine.mem_map_ptr(self.BASE if address is None else address,self.PAGE,perms,pointer)

    def execute(self,machine):
        machine.emu_start(self.BASE,self.BASE+4)
        return machine.reg_read(UC_ARM64_REG_X0)

    def counts(self,machine):
        values=(ctypes.c_uint64*3)();self.count(machine._uch,values);return tuple(values)

    def warmed(self):
        old=self.machine();self.map(old);self.assertEqual(self.execute(old),42)
        self.assertEqual(self.park(old._uch,self.BASE,self.BASE+self.PAGE),0)
        new=self.machine();self.assertEqual(new._uch.value,old._uch.value)
        return old,new

    def test_identical_bytes_are_verified_and_registers_are_reset(self):
        old,new=self.warmed();self.map(new)
        self.assertEqual(new.reg_read(UC_ARM64_REG_X3),0)
        self.assertEqual(self.execute(new),42)
        kept,verified,dropped=self.counts(new)
        self.assertGreaterEqual(kept,1);self.assertGreaterEqual(verified,1);self.assertEqual(dropped,0)

    def test_changed_bytes_at_the_same_address_never_reuse_old_code(self):
        old,new=self.warmed();self.map(new,17)
        self.assertEqual(self.execute(new),17)
        self.assertGreaterEqual(self.counts(new)[2],1)

    def test_identical_read_only_bytes_cannot_execute_a_kept_translation(self):
        old,new=self.warmed();self.map(new,perms=UC_PROT_READ)
        with self.assertRaises(UcError) as error:self.execute(new)
        self.assertEqual(error.exception.errno,UC_ERR_FETCH_PROT)

    def test_hooks_from_the_old_image_are_not_called_by_the_new_image(self):
        old=self.machine();self.map(old);hits=[]
        old.hook_add(UC_HOOK_CODE,lambda *args:hits.append(True))
        self.assertEqual(self.execute(old),42);self.assertTrue(hits)
        self.assertEqual(self.park(old._uch,self.BASE,self.BASE+self.PAGE),0)
        new=self.machine();self.map(new);hits.clear()
        self.assertEqual(self.execute(new),42);self.assertEqual(hits,[])

    @unittest.skipUnless(hasattr(uclib,'uc_macrun_set_quantum') and os.environ.get('LUMENWING_NATIVE_QUANTUM'),
                         'requires translated scheduling checkpoint')
    def test_native_scheduling_callback_does_not_survive_image_retirement(self):
        from arm64_native_quantum import NativeQuantum
        old=self.machine();self.map(old);self.assertEqual(self.execute(old),42)
        quantum=NativeQuantum(old,os.environ['LUMENWING_NATIVE_QUANTUM'],lambda:None)
        try:
            quantum.arm();before=quantum.state.checks
            self.assertEqual(self.park(old._uch,self.BASE,self.BASE+self.PAGE),0)
            new=self.machine();self.map(new);self.assertEqual(self.execute(new),42)
            self.assertEqual(quantum.state.checks,before)
        finally:quantum.close()

    @unittest.skipUnless(hasattr(uclib,'uc_macrun_keep_pages'),'requires page inventory ABI')
    def test_prewarm_maps_and_verifies_inherited_bytes_before_first_native_entry(self):
        import sys
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
        from arm64_keep_prewarm import prewarm
        from arm64_memory import Budget
        old,new=self.warmed()
        mapping=SimpleNamespace(address=self.BASE,size=self.PAGE,slide=None,protection=5)
        budget=Budget(self.PAGE);calls=[]
        def ensure(address,size):
            calls.append((address,size));budget.claim(self.PAGE);self.map(new)
        pager=SimpleNamespace(cache=SimpleNamespace(mapping=lambda address:mapping),
                              budget=budget,map_chunk=65536,ensure=ensure)
        with patch.dict(os.environ,{'LUMENWING_DYNARMIC_KEEP_PREWARM':'1'}):
            receipt=prewarm(new,pager,limit=self.PAGE)
        self.assertEqual(calls,[(self.BASE,1)])
        self.assertEqual(receipt['inherited_pages'],1)
        self.assertEqual(receipt['mapped_bytes'],self.PAGE)
        self.assertEqual(self.execute(new),42)
        self.assertEqual(self.counts(new),(1,1,0))

    @unittest.skipUnless(hasattr(uclib,'uc_macrun_keep_pages'),'requires page inventory ABI')
    def test_prewarm_limit_leaves_unmapped_pages_for_normal_safe_invalidation(self):
        import sys
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
        from arm64_keep_prewarm import prewarm
        from arm64_memory import Budget
        old,new=self.warmed()
        mapping=SimpleNamespace(address=self.BASE,size=self.PAGE,slide=None,protection=5)
        pager=SimpleNamespace(cache=SimpleNamespace(mapping=lambda address:mapping),
                              budget=Budget(self.PAGE),map_chunk=65536,
                              ensure=lambda *args:self.fail('Budget must prevent prewarm'))
        with patch.dict(os.environ,{'LUMENWING_DYNARMIC_KEEP_PREWARM':'1'}):
            receipt=prewarm(new,pager,limit=0)
        self.assertEqual(receipt['mapped_bytes'],0)
        self.map(new,17);self.assertEqual(self.execute(new),17)
        self.assertEqual(self.counts(new),(1,0,1))


if __name__=='__main__':unittest.main()
