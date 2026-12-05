"""The read-only watch: real os_log's encoded arguments, and a watch problem never reaches the guest."""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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


class SymbolLookup(unittest.TestCase):
    def test_direct_exports_need_no_full_symbol_scan_and_new_images_are_seen(self):
        import arm64_progress
        image=SimpleNamespace(path='/usr/lib/example.dylib',export_trie={'_first':dict(flags=0,resolver=None,address=123)})
        images=[image];w=watch.Watch.__new__(watch.Watch);w.loader=lambda:SimpleNamespace(images=images)
        with patch.object(arm64_progress,'Table',side_effect=AssertionError('unnecessary symbol scan')):
            self.assertEqual(w.find({'example.dylib':('_first',)}),{'_first':123})
            self.assertEqual(w.find({'example.dylib':('_first',)}),{'_first':123})
            images.append(SimpleNamespace(path='/usr/lib/later.dylib',export_trie={'_later':dict(flags=0,resolver=None,address=456)}))
            self.assertEqual(w.find({'later.dylib':('_later',)}),{'_later':456})

    def test_private_symbols_scan_once_and_reexport_misses_can_resolve_later(self):
        import arm64_progress,arm64_dyld
        image=SimpleNamespace(path='/usr/lib/example.dylib',export_trie={})
        w=watch.Watch.__new__(watch.Watch);w.loader=lambda:SimpleNamespace(images=[image])
        table=SimpleNamespace(addresses=[123],strings=[0],text=lambda _: '_private')
        with patch.object(arm64_progress,'Table',return_value=table) as scans,patch.object(arm64_dyld,'find_export',side_effect=[None,456]):
            wanted={'example.dylib':('_private','_reexport')}
            self.assertEqual(w.find(wanted),{'_private':123})
            self.assertEqual(w.find(wanted),{'_private':123,'_reexport':456})
            self.assertEqual(scans.call_count,1)


class ThreadDumps(unittest.TestCase):
    def test_symbols_follow_the_child_address_space_and_cache_survives_new_images(self):
        import arm64_progress
        from arm64_window_input import dump_threads
        from unicorn.arm64_const import UC_ARM64_REG_PC
        child=SimpleNamespace(path='/child.dylib',slide=0,segments=[(0x1000,0x1000,0,0,5)])
        loader=SimpleNamespace(images=[child])
        class Reader:
            def read(self,*args):raise AssertionError('No guest memory should be read for a zero frame pointer')
        reader=Reader();reader.loader=loader
        pc=[0x1100]
        machine=SimpleNamespace(reg_read=lambda reg:pc[0] if reg==UC_ARM64_REG_PC else 0)
        thread=SimpleNamespace(state='blocked',context=None,describe=lambda:dict(thread=1,state='blocked'))
        kernel=SimpleNamespace(machine=machine,read=reader.read,threads={1:thread})
        def table(image):return SimpleNamespace(name=lambda address:image.path+' symbol')
        with tempfile.TemporaryDirectory() as temp,patch.object(arm64_progress,'Table',side_effect=table) as scans:
            folder=Path(temp)/'input';folder.mkdir()
            def capture():
                (Path(temp)/'threads-dump-request').touch()
                dump_threads(kernel,str(folder))
                return json.loads((Path(temp)/'threads-dump.json').read_text())[0]['frames'][0]
            self.assertEqual(capture()['image'],'child.dylib')
            self.assertEqual(capture()['name'],'/child.dylib symbol')
            self.assertEqual(scans.call_count,1)
            loader.images.append(SimpleNamespace(path='/later.dylib',slide=0,segments=[(0x3000,0x1000,0,0,5)]))
            pc[0]=0x3100
            self.assertEqual(capture()['image'],'later.dylib')
            self.assertEqual(scans.call_count,2)
            pc[0]=0x1100
            self.assertEqual(capture()['name'],'/child.dylib symbol')
            self.assertEqual(scans.call_count,2)
            reader.loader=SimpleNamespace(images=[SimpleNamespace(path='/replacement.dylib',slide=0,segments=[(0x1000,0x1000,0,0,5)])])
            self.assertEqual(capture()['image'],'replacement.dylib')
            self.assertEqual(scans.call_count,3)
            self.assertFalse((Path(temp)/'threads-dump.tmp').exists())


if __name__ == '__main__':
    unittest.main()
