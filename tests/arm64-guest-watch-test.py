"""The read-only watch: real os_log's encoded arguments, and a watch problem never reaches the guest."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_guest_watch as watch


class Arguments(unittest.TestCase):
    def test_real_layout_scalar_string_object(self):
        raw = bytes((2, 3)) + bytes((0x00, 4)) + struct.pack('<I', 7) + bytes((0x22, 8)) + struct.pack('<Q', 0x1000) + bytes((0x42, 8)) + struct.pack('<Q', 0x2000)
        seen = []

        def text(pointer, is_object=False):
            seen.append((pointer, is_object))
            return f'at {pointer:#x}'
        self.assertEqual(watch.decode_log_arguments(lambda at, size: raw, text, 0x500, len(raw)), [7, 'at 0x1000', 'at 0x2000'])
        self.assertEqual(seen, [(0x1000, False), (0x2000, True)])

    def test_empty_or_impossible_buffers_give_nothing(self):
        self.assertEqual(watch.decode_log_arguments(None, None, 0, 10), [])
        self.assertEqual(watch.decode_log_arguments(None, None, 0x500, 1), [])
        self.assertEqual(watch.decode_log_arguments(None, None, 0x500, 1 << 20), [])

    def test_truncated_buffer_stops_at_its_end(self):
        raw = bytes((2, 5)) + bytes((0x00, 4)) + struct.pack('<I', 9)
        self.assertEqual(watch.decode_log_arguments(lambda at, size: raw, None, 0x500, len(raw)), [9])


class Poll(unittest.TestCase):
    def test_nothing_happens_without_a_request(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'input').mkdir()
            kernel = SimpleNamespace()
            watch.poll(kernel, str(Path(temp) / 'input'))
            self.assertFalse(hasattr(kernel, 'guest_watch'))
            self.assertFalse((Path(temp) / 'guest-watch.txt').exists())

    def test_a_failed_install_is_written_down_and_ends_the_request(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'input').mkdir()
            (Path(temp) / 'watch-on').write_text('')
            # No machine: Watch cannot be built.
            watch.poll(SimpleNamespace(), str(Path(temp) / 'input'))
            self.assertIn('watch could not change', (Path(temp) / 'guest-watch.txt').read_text())
            self.assertFalse((Path(temp) / 'watch-on').exists())

    def test_a_hook_problem_is_shown_once_and_not_raised(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'input').mkdir()
            w = watch.Watch(SimpleNamespace(machine=None), str(Path(temp) / 'input'))

            def broken():
                raise ValueError('no')
            hook = w.guarded(broken)
            hook(None, 0, 4, None)
            hook(None, 0, 4, None)
            w.log.close()
            self.assertEqual((Path(temp) / 'guest-watch.txt').read_text().count('watch problem'), 1)


class Strings(unittest.TestCase):
    def reader(self, memory):
        w = watch.Watch.__new__(watch.Watch)
        w.memory = lambda address, size: memory[address][:size]
        w.word = lambda address: struct.unpack('<Q', memory[address][:8])[0]
        return w

    def test_a_string_held_by_pointer(self):
        w = self.reader({0x108: bytes((0x60,)), 0x110: struct.pack('<Q', 0x900), 0x118: struct.pack('<Q', 5), 0x900: b'hello'})
        self.assertEqual(w.cf_string(0x100), 'hello')

    def test_an_inline_string_with_its_length_byte(self):
        w = self.reader({0x108: bytes((0x04,)), 0x110: bytes((3,)), 0x111: b'abc'})
        self.assertEqual(w.cf_string(0x100), 'abc')


if __name__ == '__main__':
    unittest.main()
