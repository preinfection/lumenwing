"""Cache metadata spans stay bounded and source-checked before first lookup."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
spec=importlib.util.spec_from_file_location('cache_fixture',ROOT/'tests/dyld-cache-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from dyld_cache import Cache,DeferredExportTrie,MAX_READ


class DeferredExports(unittest.TestCase):
    BASE=fixture.CacheTests.BASE;NAME=fixture.CacheTests.NAME
    setUp=fixture.CacheTests.setUp
    fixture=fixture.CacheTests.fixture
    def test_deferred_bytes_are_exact_and_lookup_materializes_once(self):
        with Cache(self.fixture()) as cache:
            image=cache.image(self.NAME);trie=image.export_trie
            self.assertIsInstance(trie,DeferredExportTrie);self.assertIsNone(trie._data)
            expected=cache.read(self.BASE+1024,len(b'\0\1_probe\0\x0a\x03\0\x80\x02\0'))
            self.assertEqual(cache.lookup(self.NAME,'_probe'),self.BASE+4352)
            self.assertEqual(trie.data,expected);self.assertEqual(trie._parts,[])
            self.assertIs(trie.data,trie.data)
    def test_source_edit_before_lookup_is_rejected_without_publishing_bytes(self):
        path=self.fixture()
        with Cache(path) as cache:
            trie=cache.image(self.NAME).export_trie
            with path.open('r+b') as stream:stream.seek(1024);stream.write(b'changed')
            with self.assertRaisesRegex(ValueError,'source changed'):trie.get('_probe')
            self.assertIsNone(trie._data)
    def test_span_bounds_are_checked_even_when_no_symbol_is_looked_up(self):
        with Cache(self.fixture()) as cache:
            for address,size in ((self.BASE-4096,8),(self.BASE+8190,8),(self.BASE,MAX_READ+1)):
                with self.subTest(address=address,size=size),self.assertRaises(ValueError):
                    DeferredExportTrie(cache,address,size,self.BASE)
    def test_materialized_export_bytes_can_outlive_the_cache(self):
        with Cache(self.fixture()) as cache:
            trie=cache.image(self.NAME).export_trie;self.assertEqual(trie.get('_probe')['address'],self.BASE+4352)
        self.assertIsNone(trie.get('_missing'));self.assertEqual(trie.get('_probe')['address'],self.BASE+4352)


if __name__=='__main__':unittest.main()
