import os
import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as regs
import arm64_fast_registers

class Registers(unittest.TestCase):
    def test_scalar_vector_and_context_states_match_public_binding(self):
        stock=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        fast=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        with patch.dict(os.environ,{'LUMENWING_FAST_REGISTERS':'1'}):self.assertTrue(arm64_fast_registers.install(fast))
        rng=random.Random(813294)
        scalar=[getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(31)]
        scalar += [regs.UC_ARM64_REG_PC,regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_NZCV]
        for i in range(1000):
            for reg in scalar:
                value=rng.getrandbits(80)-(1<<79)
                stock.reg_write(reg,value)
                fast.reg_write(reg,value)
                self.assertEqual(stock.reg_read(reg),fast.reg_read(reg),(i,reg))
            for kind in ('Q','V','D','S','W'):
                index=rng.randrange(31 if kind=='W' else 32)
                reg=getattr(regs,f'UC_ARM64_REG_{kind}{index}')
                value=rng.getrandbits(160)-(1<<159)
                stock.reg_write(reg,value)
                fast.reg_write(reg,value)
                self.assertEqual(stock.reg_read(reg),fast.reg_read(reg))
                if kind in ('Q','V','D','S'):
                    for alias in ('Q','V','D','S'):
                        overlapping=getattr(regs,f'UC_ARM64_REG_{alias}{index}')
                        self.assertEqual(stock.reg_read(overlapping),fast.reg_read(overlapping))
            # Mixed-width/vector operations may alter their overlapping X/D state.
            for reg in scalar:self.assertEqual(stock.reg_read(reg),fast.reg_read(reg))
        saved=fast.context_save()
        before=[fast.reg_read(r) for r in scalar]
        vector_regs=[getattr(regs,f'UC_ARM64_REG_Q{i}') for i in range(32)]
        vector_before=[fast.reg_read(r) for r in vector_regs]
        for r in scalar:fast.reg_write(r,0)
        for r in vector_regs:fast.reg_write(r,0)
        fast.context_restore(saved)
        self.assertEqual(before,[fast.reg_read(r) for r in scalar])
        self.assertEqual(vector_before,[fast.reg_read(r) for r in vector_regs])

if __name__=='__main__':unittest.main(verbosity=2)
