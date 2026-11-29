"""ABI intrinsic: overlapping RAM copies and side-effect-free guarded fallback."""
import os
import random
import struct
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
from arm64_native_memmove import NativeMemmove

class Memmove(unittest.TestCase):
    def test_existing_mmio_rejects_installation(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        machine.mmio_map(0x10000,0x1000,lambda *args:0,None,None,None)
        with self.assertRaisesRegex(ValueError,'RAM-only'):
            NativeMemmove(machine,os.environ['LUMENWING_NATIVE_MEMMOVE'],0x1000)

    def test_overlaps_page_edges_and_guarded_fallback(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        machine.mem_map(0x1000,0x1000)
        machine.mem_write(0x1000,struct.pack('<II',0xd2800029,0xd65f03c0)) # mov x9,#1; ret
        machine.mem_protect(0x1000,0x1000,5)
        machine.mem_map(0x4000,0x8000,3)
        helper=NativeMemmove(machine,os.environ['LUMENWING_NATIVE_MEMMOVE'],0x1000,minimum_bytes=0)
        rng=random.Random(923)
        def invoke(dst,src,length):
            for reg,value in [(r.UC_ARM64_REG_X0,dst),(r.UC_ARM64_REG_X1,src),(r.UC_ARM64_REG_X2,length),
                              (r.UC_ARM64_REG_LR,0x1800),(r.UC_ARM64_REG_X9,0),(r.UC_ARM64_REG_X19,0x3344),
                              (r.UC_ARM64_REG_SP,0x9ff0)]:machine.reg_write(reg,value)
            machine.emu_start(0x1000,0x1800)
            self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X0),dst)
            self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X19),0x3344)
            self.assertEqual(machine.reg_read(r.UC_ARM64_REG_SP),0x9ff0)
        try:
            for i in range(200):
                raw=rng.randbytes(0x8000)
                length=rng.choice([0,1,15,32,63,64,257,4095,4096,8193])
                src=rng.randrange(0,len(raw)-length+1)
                dst=rng.randrange(0,len(raw)-length+1)
                expected=bytearray(raw);expected[dst:dst+length]=raw[src:src+length]
                machine.mem_write(0x4000,raw)
                invoke(0x4000+dst,0x4000+src,length)
                self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X9),0,
                                 (i,length,helper.state.calls,helper.state.fallbacks))
                self.assertEqual(bytes(machine.mem_read(0x4000,len(raw))),expected)
            invoke(0,0xffffffffffffffff,0)
            self.assertEqual(helper.state.calls,201)
            before=bytes(machine.mem_read(0x4000,0x8000))
            for dst,src,length in [(0x4000,0x2000,64),(0x4000,0xbff0,32),
                                   (0x1000,0x4000,32),(0x4000,0x4000,33*1024*1024),
                                   (0x4000,0xfffffffffffffff0,32)]:
                invoke(dst,src,length)
                self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X9),1)
                self.assertEqual(bytes(machine.mem_read(0x4000,0x8000)),before)
            self.assertEqual(helper.state.fallbacks,5)
            if helper.library.macrun_memmove_abi()>=2:
                helper.state.minimum_bytes=1024
                invoke(0x5000,0x4000,512)
                self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X9),1)
                self.assertEqual(helper.state.fallbacks,6)
            with self.assertRaisesRegex(ValueError,'RAM-only'):machine.mmio_map(0x10000,0x1000)
            if helper.library.macrun_memmove_abi()>=3:
                from unicorn.unicorn_py3.unicorn import uclib
                if hasattr(uclib,'uc_macrun_data_range'):
                    self.assertGreater(helper.state.range_calls,0)
        finally:helper.close()

    def test_live_range_permissions_and_remapping(self):
        import ctypes as c
        from unicorn.unicorn_py3.unicorn import uclib
        if not hasattr(uclib,'uc_macrun_data_range'):
            self.skipTest('Checkpoint Unicorn has no live-range API')
        check=uclib.uc_macrun_data_range
        check.argtypes=[c.c_void_p,c.c_uint64,c.c_uint64,c.c_uint32,c.c_int]
        check.restype=c.c_int
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        machine.mem_map(0x4000,0x3000,3)
        def valid(address,length,permissions=2,data_only=1):
            return bool(check(machine._uch,address,length,permissions,data_only))
        self.assertTrue(valid(0x4ff0,0x1020))
        machine.mem_protect(0x5000,0x1000,1)
        self.assertFalse(valid(0x4ff0,0x1020))
        self.assertTrue(valid(0x4ff0,0x1020,1,0))
        machine.mem_protect(0x5000,0x1000,7)
        self.assertFalse(valid(0x4ff0,0x1020))
        self.assertTrue(valid(0x4ff0,0x1020,1,0))
        machine.mem_unmap(0x5000,0x1000)
        self.assertFalse(valid(0x4ff0,0x1020,1,0))
        machine.mem_map(0x5000,0x1000,3)
        self.assertTrue(valid(0x4ff0,0x1020))
        self.assertFalse(valid(0xfffffffffffffff0,32))
        machine.mmio_map(0x8000,0x1000,lambda *args:0,None,None,None)
        self.assertFalse(valid(0x8000,16,1,0))

if __name__=='__main__':unittest.main(verbosity=2)
