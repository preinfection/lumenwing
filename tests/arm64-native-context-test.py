import random
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as regs
from arm64_native_context import SavedContext
from arm64_threads import CONTEXT


class NativeContexts(unittest.TestCase):
    def test_all_scheduler_registers_and_detached_kernel_edits_match(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        randoms=random.Random(872311)
        vectors={getattr(regs,f'UC_ARM64_REG_Q{i}') for i in range(32)}
        machine.mem_map(0x1000,0x1000)
        for iteration in range(40):
            for register in CONTEXT:
                value=randoms.getrandbits(128 if register in vectors else 64)
                machine.reg_write(register,value)
            expected=[machine.reg_read(register) for register in CONTEXT]
            saved=SavedContext(machine,CONTEXT)
            self.assertEqual(expected,list(saved))
            for register in CONTEXT:machine.reg_write(register,0)
            # Kernel results, carry bit, restartable PC and a full SIMD value.
            for register,value in ((regs.UC_ARM64_REG_X0,0x12345678),
                                   (regs.UC_ARM64_REG_NZCV,1<<29),
                                   (regs.UC_ARM64_REG_PC,0x1000),
                                   (regs.UC_ARM64_REG_Q17,(1<<127)|0x1324)):
                index=CONTEXT.index(register)
                saved[index]=value
                expected[index]=value
            machine.mem_write(0x1000,b'live')
            saved.restore(machine)
            self.assertEqual(expected,[machine.reg_read(register) for register in CONTEXT])
            self.assertEqual(bytes(machine.mem_read(0x1000,4)),b'live')

    def test_bulk_update_reuses_detached_storage(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        saved=SavedContext(machine,CONTEXT)
        native=saved.native
        for value in range(100):
            machine.reg_write(regs.UC_ARM64_REG_X3,value)
            machine.reg_write(regs.UC_ARM64_REG_Q9,(value<<100)|value)
            saved.update(machine)
            self.assertIs(saved.native,native)
            machine.reg_write(regs.UC_ARM64_REG_X3,0)
            machine.reg_write(regs.UC_ARM64_REG_Q9,0)
            saved.restore(machine)
            self.assertEqual(machine.reg_read(regs.UC_ARM64_REG_X3),value)
            self.assertEqual(machine.reg_read(regs.UC_ARM64_REG_Q9),(value<<100)|value)

if __name__=='__main__':unittest.main(verbosity=2)
