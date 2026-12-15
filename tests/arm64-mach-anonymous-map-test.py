"""Mach's null/dead memory-object forms allocate real anonymous backing."""
import struct,sys,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from arm64_mach import MachVM
from arm64_memory import Budget

class AnonymousMap(unittest.TestCase):
    def setUp(self):
        self.machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        self.kernel=MachVM(self.machine,Budget(16<<20))

    def request(self,object_name,size=16384,protection=3):
        body=struct.pack('<IIIHBB',1,object_name,0,0,17,0)+bytes((0,0,0,0,1,0,0,0))
        body+=struct.pack('<QQQiQiiii',0,size,0,1,0x123000,1,protection,protection,2)
        complex_,reply=self.kernel.kernel_rpc(self.kernel.ports[self.kernel.SELF],self.kernel.SELF,4811,0x80000000,body)
        self.assertFalse(complex_)
        return struct.unpack_from('<i',reply,8)[0],struct.unpack_from('<Q',reply,12)[0] if len(reply)==20 else None

    def test_dead_memory_object_is_real_zero_filled_anonymous_memory(self):
        error,address=self.request(0xffffffff)
        self.assertEqual(error,0)
        self.assertEqual(bytes(self.machine.mem_read(address,16384)),bytes(16384))
        self.machine.mem_write(address,b'owned mapping')
        self.assertEqual(bytes(self.machine.mem_read(address,13)),b'owned mapping')

    def test_null_memory_object_keeps_anonymous_behavior(self):
        error,address=self.request(0)
        self.assertEqual(error,0)
        self.assertEqual(bytes(self.machine.mem_read(address,16)),bytes(16))

    def test_dead_object_does_not_bypass_size_validation(self):
        before=dict(self.kernel.allocations)
        self.assertEqual(self.request(0xffffffff,size=0),(4,None))
        self.assertEqual(dict(self.kernel.allocations),before)

    def test_live_nonnull_objects_are_not_silently_mapped_as_anonymous(self):
        with self.assertRaisesRegex(ValueError,'memory object port'):self.request(0x12303)

    def test_nsurlsessiond_captured_dead_object_and_masked_permissions(self):
        # Real paused sender: 8,568,832 bytes, ANYWHERE, COPY, RW|IS_MASK.
        error,address=self.request(0xffffffff,size=8568832,protection=0x43)
        self.assertEqual(error,0)
        self.assertEqual(bytes(self.machine.mem_read(address,16)),bytes(16))
        self.machine.mem_write(address+8568832-4,b'last')
        self.assertEqual(bytes(self.machine.mem_read(address+8568832-4,4)),b'last')

    def test_mask_bit_does_not_allow_unknown_protection_bits(self):
        self.assertEqual(self.request(0xffffffff,protection=0xc3),(4,None))

if __name__=='__main__':unittest.main()
