"""Cached lookups and memory-mapped cache reads may change the cost of real runs, never their answers."""
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_objc_dyld
from arm64_cache_bridge import CacheBridge
from dyld_cache import Cache, read_at, view_at

CACHE = '/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'


class Views(unittest.TestCase):
    def test_a_view_equals_a_read_and_refuses_the_same_bad_ranges(self):
        with tempfile.NamedTemporaryFile() as handle:
            handle.write(bytes(range(256)) * 10)
            handle.flush()
            with open(handle.name, 'rb') as file:
                for position, length in ((0, 1), (5, 100), (2559, 1), (2560, 0), (100, 0)):
                    self.assertEqual(view_at(file, position, length), read_at(file, position, length))
                for position, length in ((2560, 1), (2559, 2), (-1, 1), (0, -1), (0, 17 * 1024 * 1024)):
                    for reader in (view_at, read_at):
                        with self.assertRaises(ValueError):
                            reader(file, position, length)

    @unittest.skipUnless(os.path.exists(CACHE), 'Apple cache not provisioned')
    def test_real_cache_reads_match_the_file_including_across_a_mapping_end(self):
        chooser = random.Random(7)
        with Cache(CACHE) as cache:
            for mapping in cache.mappings[:12]:
                for _ in range(20):
                    offset = chooser.randrange(max(mapping.size - 4096, 1))
                    size = chooser.randrange(1, 4096)
                    expected = read_at(mapping.file, mapping.file_offset + offset, size)
                    self.assertEqual(cache.read(mapping.address + offset, size), expected)
            first = cache.mappings[0]
            with self.assertRaises(ValueError):
                cache.read(first.address - 1, 1)


class Lookups(unittest.TestCase):
    def setUp(self):
        self.calls = []
        test = self

        class Table:
            def __init__(self, reader, address, base):
                pass

            def objects(self, name):
                test.calls.append(name)
                return [(0x1000, 1)] if name != 'absent' else []
        self.original = arm64_objc_dyld.ObjectHashTable
        arm64_objc_dyld.ObjectHashTable = Table

    def tearDown(self):
        arm64_objc_dyld.ObjectHashTable = self.original

    def bridge(self, tables=None):
        return SimpleNamespace(cache=SimpleNamespace(objc_tables=tables if tables is not None else {'classes': 0x10, 'protocols': 0x20}, read=None, base=0))

    def test_each_name_is_looked_up_once_per_kind_including_absent_names(self):
        bridge = self.bridge()
        for _ in range(3):
            self.assertEqual(CacheBridge.objc_cache_objects(bridge, 'classes', 'A'), [(0x1000, 1)])
            self.assertEqual(CacheBridge.objc_cache_objects(bridge, 'classes', 'absent'), [])
        self.assertEqual(self.calls, ['A', 'absent'])
        CacheBridge.objc_cache_objects(bridge, 'protocols', 'A')
        self.assertEqual(self.calls, ['A', 'absent', 'A'])

    def test_a_missing_table_is_empty(self):
        self.assertEqual(CacheBridge.objc_cache_objects(self.bridge({}), 'classes', 'A'), [])

    def test_the_loaded_bit_is_read_from_guest_memory_every_time(self):
        import struct
        memory = {0x104: struct.pack('<I', 16), 0x108 + 2 * 16: struct.pack('<Q', 0)}
        reads = []

        def read(address, size):
            reads.append(address)
            return memory[address]
        bridge = SimpleNamespace(cache=SimpleNamespace(objc_tables={'headerInfoRW': 0x100}), read=read)
        self.assertFalse(CacheBridge.objc_image_loaded(bridge, 2))
        memory[0x108 + 2 * 16] = struct.pack('<Q', 1)
        self.assertTrue(CacheBridge.objc_image_loaded(bridge, 2))
        self.assertEqual(reads.count(0x104), 1)
        self.assertEqual(reads.count(0x108 + 2 * 16), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
