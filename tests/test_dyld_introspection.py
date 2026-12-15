"""Exercise LLDB's current-task dyld queries against a small cache image."""
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
from arm64_cache_bridge import CacheBridge


class Introspection(unittest.TestCase):
    def test_snapshot_and_segment(self):
        data = bytearray(4096)
        bridge = object.__new__(CacheBridge)
        bridge.read = lambda address, size: bytes(data[address:address+size])
        bridge.write = lambda address, value: data.__setitem__(slice(address,address+len(value)),value)
        bridge.cache = SimpleNamespace(base=256, read=bridge.read)
        slots = iter([1500, 1520, 1540])
        def allocate(value):
            address = next(slots)
            bridge.write(address, value)
            return address
        bridge.alloc = allocate
        def call(name, a=0, b=0):
            return bridge.invoke('_dyld_' + name, a, b, 0, {})
        struct.pack_into('<QQ', data, 256+136, 256, 1)
        struct.pack_into('<16sQII', data, 512, b'x'*16, 1024, 256, 512)
        struct.pack_into('<II', data, 1040, 1, 72)
        struct.pack_into('<II16sQQ20xI', data, 1056, 25, 72, b'__TEXT', 1024, 256, 5)
        struct.pack_into('<Q', data, 80, 12345)
        process = call('process_create_for_current_task')
        snapshot = call('process_snapshot_create_for_process', process)
        call('process_dispose', process)
        cache = call('process_snapshot_get_shared_cache', snapshot)
        image = call('shared_cache_for_each_image', cache, 64).calls[0].arguments[1]
        self.assertEqual(call('image_get_installname', image), 768)
        self.assertEqual(call('image_copy_uuid', image, 128), 1)
        self.assertEqual(data[128:144], b'x'*16)
        segment = call('image_for_each_segment_info', image, 64).calls[0]
        self.assertEqual(segment.address, 12345)
        self.assertEqual(segment.arguments, (64,1540,1024,256,5))
        call('process_snapshot_dispose', snapshot)
        with self.assertRaises(ValueError):
            call('process_snapshot_get_shared_cache', snapshot)


if __name__ == '__main__':
    unittest.main()
