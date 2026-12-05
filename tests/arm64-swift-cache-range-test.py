"""Dynamic Swift pointers cannot match cache-only preoptimization keys."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_cache_bridge import CacheBridge

class SwiftCacheRange(unittest.TestCase):
    def setUp(self):
        self.tables=SimpleNamespace(types=Mock(),metadata=Mock(),foreign=Mock())
        self.bridge=CacheBridge.__new__(CacheBridge)
        self.bridge.cache=SimpleNamespace(base=0x1000,region_size=0x1000,swift_optimizations=lambda:self.tables)
        self.registers={};self.bridge.machine=SimpleNamespace(reg_write=self.registers.__setitem__)
        self.bridge.objc_image_loaded=lambda index:True
        self.bridge.read=Mock(side_effect=AssertionError('unnecessary foreign string read'))
    def query(self,a,b,c):return self.bridge.swift_api('__dyld_find_protocol_conformance',a,b,c,{})
    def test_dynamic_type_and_protocol_pointers_miss_without_hashing(self):
        for a,b,c in ((0x500,0x1100,0x1200),(0x1100,0x500,0x800),(0x1100,0x2000,0x3000)):
            self.assertEqual(self.query(a,b,c),2)
        self.tables.types.find_conformances.assert_not_called()
        self.tables.metadata.find_conformances.assert_not_called()
    def test_dynamic_type_can_fall_back_to_real_cached_metadata_result(self):
        self.tables.metadata.find_conformances.return_value=[(0x80,1)]
        self.assertEqual(self.query(0x1100,0x1200,0x500),0)
        self.tables.metadata.find_conformances.assert_called_once_with(0x200,0x100)
        self.tables.types.find_conformances.assert_not_called()
        self.assertIn(0x1080,self.registers.values())
    def test_foreign_protocol_outside_cache_does_not_read_the_identity(self):
        self.assertEqual(self.bridge.swift_api('__dyld_find_foreign_type_protocol_conformance',0x500,0x9999,100,{}),2)
        self.bridge.read.assert_not_called()
        self.tables.foreign.find_foreign.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
