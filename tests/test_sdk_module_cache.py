"""Run on Linux with python3 tests/test_sdk_module_cache.py."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/live"))
import sdk_module_cache as cache


class CacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        change = patch.object(cache, 'ROOT', root)
        change.start()
        self.addCleanup(change.stop)
        self.old = root / 'macrun-xcode-scroll-trace-one'
        self.new = root / 'macrun-xcode-scroll-trace-two'
        self.new.mkdir()
        folder = self.old / cache.CACHE
        folder.mkdir(parents=True)
        self.pcm = folder / 'Core-12345678.pcm'
        self.pcm.write_bytes(b'one')
        self.key = dict(xcode='B1', sdk='A2')
        self.receipt = self.old / cache.RECEIPT
        self.receipt.write_text(json.dumps(self.key))

    def test_copies_private_outputs_only(self):
        for extra in ['modules.timestamp', 'stray.pcm', 'foo-12345678.pcm.tmp', 'X-12345678.o']:
            (self.pcm.parent / extra).write_bytes(b'skip')
        swift = self.pcm.with_name('Foo-ABCDEF1234.swiftmodule')
        swift.write_bytes(b'module')
        result = cache.reuse(self.old, self.new, self.key)
        self.assertEqual(result['files'], 2)
        self.assertEqual(result['bytes'], 9)
        dest = self.new / cache.CACHE / self.pcm.name
        self.assertEqual(dest.stat().st_mtime_ns, self.pcm.stat().st_mtime_ns)
        dest.write_bytes(b'two')
        self.assertEqual(self.pcm.read_bytes(), b'one')

    def test_missing_or_changed_identity(self):
        for changed in [dict(xcode='B2', sdk='A2'), dict(xcode='B1', sdk='A3')]:
            self.assertEqual(cache.reuse(self.old, self.new, changed)['files'], 0)
        self.receipt.unlink()
        self.assertEqual(cache.reuse(self.old, self.new, self.key)['files'], 0)
        self.assertFalse((self.new / cache.CACHE).exists())

    def test_reject_links(self):
        other = self.pcm.with_name('Link-12345678.pcm')
        other.symlink_to(self.pcm)
        with self.assertRaises(ValueError):
            cache.reuse(self.old, self.new, self.key)
        other.unlink()
        os.link(self.pcm, other)
        with self.assertRaises(ValueError):
            cache.reuse(self.old, self.new, self.key)
        self.assertFalse((self.new / cache.CACHE).exists())

    def test_reject_link_parent(self):
        folder = self.pcm.parent
        saved = folder.with_name('saved')
        folder.rename(saved)
        folder.symlink_to(saved)
        with self.assertRaises(ValueError):
            cache.reuse(self.old, self.new, self.key)

    def test_reject_oversize_or_occupied(self):
        with patch.object(cache, 'LIMIT', 1), self.assertRaises(ValueError):
            cache.reuse(self.old, self.new, self.key)
        self.assertFalse((self.new / cache.CACHE).exists())
        (self.new / cache.CACHE).mkdir()
        with self.assertRaises(ValueError):
            cache.reuse(self.old, self.new, self.key)


if __name__ == '__main__':
    unittest.main()
