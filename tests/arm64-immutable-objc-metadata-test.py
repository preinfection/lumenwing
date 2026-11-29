"""Immutable cache answers stay exact through native calls and bounded reuse."""
import ctypes as c,os,pathlib,random,struct,sys,unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from dyld_cache import Cache
from arm64_tcg_dyld import install
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'

class ImmutableMetadata(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.cache=Cache(CACHE)
    @classmethod
    def tearDownClass(cls):cls.cache.close()
    def test_cached_known_unknown_and_mutable_name_buffers_match_uncached_table(self):
        cache=self.cache;table=cache.objc_tables.get('selectors')
        labels=[b'alloc',b'init',b'dealloc',b'release',b'setNeedsDisplay:',b'macrun_nonexistent_selector_18741']
        expected=[cache._objc_selector_uncached(name,table) for name in labels]
        self.assertTrue(expected[0]);self.assertIsNone(expected[-1])
        for _ in range(3):self.assertEqual([cache.objc_selector(bytearray(name)) for name in labels],expected)
        # A different table identity must never reuse an old answer.
        cache.objc_tables['selectors']=None
        try:self.assertIsNone(cache.objc_selector(b'alloc'))
        finally:cache.objc_tables['selectors']=table
        self.assertEqual(cache.objc_selector(b'alloc'),expected[0])
    def test_native_class_count_preserves_all_other_registers(self):
        cache=self.cache;table=cache.objc_tables['classes']
        _,capacity,occupied,_,mask=struct.unpack('<5I',cache.read(table,20))
        expected=occupied+struct.unpack('<I',cache.read(table+32+1024+mask+1+capacity+capacity*4+capacity*8,4))[0]
        self.assertEqual(cache.objc_class_count(),expected)
        u=Uc(UC_ARCH_ARM64,UC_MODE_ARM);u.mem_map(0x1000,8192);u.mem_write(0x1000,struct.pack('<2I',0xd28000e0,0xd65f03c0));u.mem_protect(0x2000,4096,1)
        bridge=SimpleNamespace(cache=cache,machine=u,main_header=lambda:0x2000,read=lambda a,n:bytes(u.mem_read(a,n)),
            build_version=lambda h:(1,0x1b0000,0x1b0200),CODE=0x6000000000,CODE_SIZE=65536,calls={0x1000:'__dyld_objc_class_count'})
        with patch.dict(os.environ,LUMENWING_TCG_DYLD='1'):self.assertEqual(install(bridge),{0x1000})
        regs=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(31)]+[r.UC_ARM64_REG_SP,r.UC_ARM64_REG_NZCV]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]
        rng=random.Random(647)
        for _ in range(64):
            values=[rng.getrandbits(128) if reg in regs[-32:] else rng.getrandbits(64) for reg in regs]
            values[30]=0x3000;values[32]=rng.randrange(16)<<28
            for reg,value in zip(regs,values):u.reg_write(reg,value)
            u.emu_start(0x1000,0x3000);values[0]=expected
            self.assertEqual([u.reg_read(reg) for reg in regs],values)
        self.assertEqual(bridge.tcg_dyld_counts(),{'__dyld_objc_class_count':64})

if __name__=='__main__':unittest.main(verbosity=2)
