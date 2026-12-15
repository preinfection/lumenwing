"""The Swift loader returns a two-register result. Never use an X0-only backend."""
import os, pathlib, random, struct, sys, unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_tcg_dyld import install, uclib
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn import arm64_const as r

class PairedResult(unittest.TestCase):
    def test_return_registers(self):
        names = ['__dyld_find_protocol_conformance_on_disk','__dyld_find_foreign_type_protocol_conformance_on_disk']
        for name in names:
            u=Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            u.mem_map(0x1000,8192)
            u.mem_write(0x1000,struct.pack('<2I',0xd28000e0,0xd65f03c0))
            u.mem_protect(0x2000,4096,1)
            bridge=SimpleNamespace(machine=u,main_header=lambda:0x2000,read=lambda a,n:bytes(u.mem_read(a,n)),
                build_version=lambda h:(1,0x1b0000,0x1b0200),CODE=0x6000000000,CODE_SIZE=65536,
                calls={0x1000:name,0x1010:'__dyld_find_protocol_conformance'})
            with patch.dict(os.environ,LUMENWING_TCG_DYLD='1',LUMENWING_DYLD_PAIR='0'):
                self.assertEqual(install(bridge),set())
            with patch.dict(os.environ,LUMENWING_TCG_DYLD='1',LUMENWING_DYLD_PAIR='1'):
                installed=install(bridge)
            if not hasattr(uclib,'uc_macrun_dyld_pair'):
                self.assertEqual(installed,set())
                continue
            self.assertEqual(installed,{0x1000})
            regs=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(31)]+[r.UC_ARM64_REG_SP,r.UC_ARM64_REG_NZCV]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]
            rng=random.Random(647)
            for _ in range(64):
                values=[rng.getrandbits(128) if reg in regs[-32:] else rng.getrandbits(64) for reg in regs]
                values[30]=0x3000
                values[32]=rng.randrange(16)<<28
                for reg,value in zip(regs,values):u.reg_write(reg,value)
                u.emu_start(0x1000,0x3000)
                values[:2]=[2,0]
                self.assertEqual(u.reg_read(r.UC_ARM64_REG_PC),0x3000)
                self.assertEqual([u.reg_read(reg) for reg in regs],values)
            self.assertEqual(bridge.tcg_dyld_counts(),{name:64})

if __name__=='__main__':unittest.main()
