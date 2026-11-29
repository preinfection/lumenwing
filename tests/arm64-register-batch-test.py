import random
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as regs
from arm64_register_batch import IntegerBatch


class Batches(unittest.TestCase):
    def test_reads_and_writes_match_individual_calls(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        registers=[getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(31)]+[regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_PC,regs.UC_ARM64_REG_NZCV]
        batch=IntegerBatch(machine,registers)
        randoms=random.Random(17776)
        for iteration in range(1000):
            values=[randoms.getrandbits(64) for r in registers]
            for register,value in zip(registers,values):machine.reg_write(register,value)
            expected=tuple(machine.reg_read(r) for r in registers)
            self.assertEqual(batch.read(),expected)
            for r in registers:machine.reg_write(r,0)
            batch.write(values)
            self.assertEqual(tuple(machine.reg_read(r) for r in registers),expected)

if __name__=='__main__':unittest.main(verbosity=2)
