"""Exercise real WindowServer encoding after the desktop mailbox translation."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_window_input as consumer
import arm64_window_input_fast as fast
from arm64_windowserver import WindowServer


class KeyboardWire(unittest.TestCase):
    def decode(self, owner, kind, data):
        self.assertEqual((kind, data[:4]), (0, struct.pack('>I', 2)))
        fields = {}
        offset = 4
        for field in (53,54,55,56,57,58,59,51,52,106,107,9,8,10,76,77,78,79,80,81,127,128):
            header, value = struct.unpack_from('>II', data, offset)
            tag = 0x2c000 if field in (56,57) else 0x10000 if field == 58 else 0x14000
            self.assertEqual(header, tag | field)
            fields[field] = value
            offset += 8 if tag == 0x14000 else 12
        count, tag = struct.unpack_from('>HH', data, offset)
        self.assertEqual((tag, len(data)), (0x4052, 196 + 4 * count))
        units = struct.unpack_from(f'>{count}I', data, offset + 4)
        text = struct.pack(f'<{count}H', *units).decode('utf-16-le')
        self.assertEqual((fields[52], fields[80]), (owner, 16 if count else 0))
        return [owner, fields[55], fields[9], text, fields[51], fields[59]]

    def check_mailbox(self, legacy):
        cases = json.loads((ROOT / 'tests/fixtures/xcode-keyboard.json').read_text())['cases']
        expected = []
        for case in cases:
            for entry in case['expected']:
                # The synthetic consumer sees the Windows text. The Mac wire
                # must leave character generation to AppKit for these chords.
                if case['name'].startswith('Command+') or case['name'] in ('Focus-loss releases', 'F6', 'F7', 'F8'):
                    entry[3] = ''
                expected.append(entry)
        self.assertEqual(len(expected), 44)
        records, packets = [], []
        server = WindowServer.__new__(WindowServer)
        server.windows = {7: dict(endpoint=17), 8: dict(endpoint=18)}
        server.connections = {3: dict(endpoints=[17]), 4: dict(endpoints=[18])}
        server.queue_datagram = lambda *args: packets.append(self.decode(*args))
        server.kernel = SimpleNamespace(guest_pid=101, task_start_ns=789, main_path='Xcode',
            launchd=SimpleNamespace(windowserver=server), record=records.append,
            input_next_request_poll=float('inf'))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = dict(LUMENWING_INPUT_DIR=str(folder))
        if legacy:
            env['LUMENWING_DISABLE_INOTIFY'] = '1'
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.addCleanup(fast.close_all_watchers)
        for i, event in enumerate(e for case in cases for e in case['events']):
            row = dict(at=time.time(), source_epoch=os.getpid(), source_token='101:789', window=7)
            row.update(event)
            (folder / f'{i:04}.json').write_text(json.dumps(row))
        self.assertEqual(consumer.poll_input(server.kernel), len(expected))
        self.assertEqual(hasattr(server.kernel, '_input_watcher_binding'), not legacy)
        self.assertEqual(packets, expected)
        keys = [r for r in records if r.get('action') == 'key']
        self.assertEqual(len(keys), len(expected))
        self.assertFalse(any('chars' in r for r in records))
        self.assertEqual([r['flags'] for r in keys], [row[5] for row in expected])

    def test_legacy(self):
        self.check_mailbox(True)

    def test_function_keys_leave_layout_to_appkit(self):
        server = WindowServer.__new__(WindowServer)
        server.windows = {7: {}}
        server.kernel = SimpleNamespace(record=lambda row: None)
        wire = []
        server.queue_datagram = lambda *args: wire.append(self.decode(*args))
        # F1, F6, F20. Keep unrelated private use characters and arrow text.
        for key, flags, text, expected in [
            (122, 0x800000, '\uf704', ''), (97, 0x820000, '\uf709', ''),
            (90, 0x800000, '\uf717', ''), (97, 0, '\uf709', '\uf709'),
            (126, 0xa00000, '\uf700', '\uf700'), (0, 0x800000, '\ue000', '\ue000'),
        ]:
            server.post_key_event(3, 10, key, text, 7, flags=flags)
            self.assertEqual(wire[-1], [3, 10, key, expected, 7, flags])

    def test_command_equivalent_uses_layout_and_plain_text_survives(self):
        server = WindowServer.__new__(WindowServer)
        server.windows = {7: {}}
        server.kernel = SimpleNamespace(record=lambda row: None)
        wire = []
        server.queue_datagram = lambda *args: wire.append(self.decode(*args))
        for flags, text, expected in [
            (0x100000, 'u', ''), (0x120000, 'U', ''), (0x100008, 'u', ''),
            (0, 'u', 'u'), (0x20000, 'U', 'U'), (0x40000, '\x15', '\x15'),
            (0x100000, 'ü', 'ü'), (0x100000, 'ab', 'ab'), (0x100000, '', ''),
        ]:
            for phase in (10, 11):
                server.post_key_event(3, phase, 32, text, 7, flags=flags)
                self.assertEqual(wire[-1], [3, phase, 32, expected, 7, flags])

    @unittest.skipUnless(fast.is_inotify_available(), 'inotify unavailable')
    def test_inotify(self):
        self.check_mailbox(False)


if __name__ == '__main__':
    unittest.main()
