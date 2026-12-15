"""Scheduling ticks must leave the existing host-backed ARM counter unchanged."""
import os
import struct
import time
import unittest
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_LR
from unicorn.unicorn_py3.unicorn import uclib


@unittest.skipUnless(hasattr(uclib,'uc_macrun_set_quantum') and os.environ.get('LUMENWING_NATIVE_QUANTUM'),
                     'requires the opt-in tick-enabled Dynarmic backend')
class ClockContract(unittest.TestCase):
    def test_counter_keeps_its_original_frequency_and_host_monotonic_origin(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);base,end=0x10000,0x30000
        machine.mem_map(base,4096)
        machine.mem_write(base,struct.pack('<III',0xd53be040,0xd53be001,0xd65f03c0))
        machine.reg_write(UC_ARM64_REG_LR,end);machine.emu_start(base,end)
        for _ in range(8):
            before=time.monotonic_ns();machine.emu_start(base,end);after=time.monotonic_ns()
            self.assertEqual(machine.reg_read(UC_ARM64_REG_X1),62500000)
            observed=machine.reg_read(UC_ARM64_REG_X0)*16
            self.assertGreaterEqual(observed,before-16)
            self.assertLessEqual(observed,after+16)


if __name__=='__main__':unittest.main()
