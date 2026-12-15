"""Synthetic desktop key fixtures only. Run from an extracted mini-tree."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_keyboard as kb
import arm64_window_input as consumer
import arm64_window_input_fast as fast

TOOL = ROOT / 'tools/live/keyboard-replay.py'
FIXTURE = ROOT / 'tests/fixtures/xcode-keyboard.json'


def down(vk, **fields):
    return dict(event='key-down', vk=vk, **fields)


def up(vk, **fields):
    return dict(event='key-up', vk=vk, **fields)


class Translation(unittest.TestCase):
    def test_original_ansi_positions_and_supplied_text(self):
        self.assertIs(kb.MAC_KEYCODES, consumer.MAC_KEYCODES)
        groups = [
            (range(65, 91), [0, 11, 8, 2, 14, 3, 5, 4, 34, 38, 40, 37, 46,
                             45, 31, 35, 12, 15, 1, 17, 32, 9, 13, 7, 16, 6]),
            (range(48, 58), [29, 18, 19, 20, 21, 23, 22, 26, 28, 25]),
            ([186, 187, 188, 189, 190, 191, 192, 219, 220, 221, 222, 32],
             [41, 24, 43, 27, 47, 44, 50, 33, 42, 30, 39, 49]),
        ]
        for keys, codes in groups:
            for vk, code in zip(keys, codes, strict=True):
                self.assertEqual(consumer.MAC_KEYCODES[vk], code)
                for phase, make in [(10, down), (11, up)]:
                    self.assertEqual(kb.translate_key(make(vk, chars='ß', flags=0x1f0000)),
                                     (phase, code, 'ß', 0x1f0000))

    def test_function_row(self):
        codes = [122, 120, 99, 118, 96, 97, 98, 100, 101, 109,
                 103, 111, 105, 107, 113, 106, 64, 79, 80, 90]
        for i, code in enumerate(codes):
            vk = 112 + i
            self.assertEqual(kb.translate_key(down(vk)), (10, code, chr(0xf704 + i), 0x800000))
            self.assertEqual(kb.translate_key(up(vk)), (11, code, '', 0))
            self.assertEqual(kb.translate_key(up(vk, chars='λ', flags=0x120000)),
                             (11, code, 'λ', 0x920000))
        for vk in range(132, 136):
            with self.assertRaisesRegex(ValueError, 'unsupported'):
                kb.translate_key(down(vk))

    def test_navigation_and_controls(self):
        for vk, code, text, flags in [
                (37, 123, '\uf702', 0xa00000), (38, 126, '\uf700', 0xa00000),
                (39, 124, '\uf703', 0xa00000), (40, 125, '\uf701', 0xa00000),
                (36, 115, '\uf729', 0x800000), (35, 119, '\uf72b', 0x800000),
                (33, 116, '\uf72c', 0x800000), (34, 121, '\uf72d', 0x800000),
                (46, 117, '\uf728', 0x800000), (8, 51, '\x7f', 0),
                (13, 36, '\r', 0), (9, 48, '\t', 0), (27, 53, '\x1b', 0)]:
            self.assertEqual(kb.translate_key(down(vk, flags=0x60000)),
                             (10, code, text, flags | 0x60000))
            self.assertEqual(kb.translate_key(up(vk, flags=0)), (11, code, '', 0))
        self.assertEqual(kb.translate_key(down(8, chars='\b')), (10, 51, '\x7f', 0))
        self.assertEqual(kb.translate_key(down(72, chars='\b', flags=0x40000)),
                         (10, 4, '\b', 0x40000))
        self.assertEqual(kb.translate_key(down(37, chars='λ', flags=0x80000)),
                         (10, 123, 'λ', 0xa80000))

    def test_keypad(self):
        for vk, code in [(96, 82), (97, 83), (98, 84), (99, 85), (100, 86), (101, 87),
                         (102, 88), (103, 89), (104, 91), (105, 92), (106, 67),
                         (107, 69), (109, 78), (110, 65), (111, 75), (12, 71)]:
            self.assertEqual(kb.translate_key(down(vk, chars=',', flags=0x10000)),
                             (10, code, ',', 0x210000))
        self.assertEqual(kb.translate_key(down(13, scan=0x11c, chars='\r')), (10, 76, '\x03', 0x200000))
        self.assertEqual(kb.translate_key(down(13, scan=0x1c)), (10, 36, '\r', 0))
        self.assertEqual(kb.translate_key(up(13, scan=0x11c)), (11, 76, '', 0))

    def test_generic_and_explicit_modifiers(self):
        for vk, scan, code in [(16, 42, 56), (16, 54, 60), (17, 29, 59), (17, 285, 62),
                               (18, 56, 58), (18, 312, 61), (20, 58, 57), (91, 91, 55),
                               (92, 92, 54), (160, 54, 56), (161, 42, 60),
                               (162, 29, 59), (163, 29, 62), (164, 56, 58), (165, 56, 61)]:
            self.assertEqual(kb.translate_key(down(vk, scan=scan, flags=0x70000)),
                             (10, code, '', 0x70000))
            self.assertEqual(kb.translate_key(up(vk, scan=scan, flags=0)), (11, code, '', 0))
        self.assertEqual(kb.translate_key(down(91)), (10, 55, '', 0))
        self.assertEqual(kb.translate_key(down(85, flags=0x40000)), (10, 32, '', 0x40000))

    def test_dead_keys_unicode_and_utf16_boundary(self):
        for text in ('', 'e\u0301', '語🙂', '👩\u200d💻', '\x15', '\r\n', '🙂' * 2047 + 'x'):
            for make in (down, up):
                self.assertEqual(kb.translate_key(make(222, chars=text)).chars, text)
        self.assertEqual(kb.translate_key(down(65, chars='\ud83d\ude42')).chars, '🙂')
        for bad in ('\ud800', '\udfff', '\udc00\ud800', 'x\ud800y', 'x\0y', '🙂' * 2048, 'x' * 4096):
            with self.assertRaises(ValueError):
                kb.translate_key(down(65, chars=bad))

    def test_invalid_inputs(self):
        for record in (None, [], {}, {'vk': 65}, {'event': 'key-down'},
                       dict(event='key-repeat', vk=65), dict(event=[], vk=65)):
            with self.assertRaises(ValueError):
                kb.translate_key(record)
        for field, values in [('vk', (-1, 256, True, 65.0, '65', [], None)),
                              ('scan', (-1, 512, False, 1.2, '0', None)),
                              ('flags', (-1, 1 << 32, True, 1.0, [], None)),
                              ('chars', (1, False, {}, [], None))]:
            for value in values:
                with self.assertRaises(ValueError):
                    kb.translate_key(dict(down(65), **{field: value}))

    def test_seeded_stream(self):
        rng = random.Random(271206)
        # Independent oracles for mixed categories. No table lookups here.
        cases = [(65, 0, '', 0), (85, 32, '', 0), (186, 41, '', 0), (91, 55, '', 0),
                 (117, 97, '\uf709', 0x800000), (39, 124, '\uf703', 0xa00000),
                 (111, 75, '', 0x200000), (46, 117, '\uf728', 0x800000)]
        for _ in range(5000):
            phase = rng.choice([10, 11])
            vk, code, fallback, extra = rng.choice(cases)
            text = rng.choice(['', '', 'a', '𝄞', 'ä', '\x15', 'e\u0301'])
            flags = rng.choice((0, rng.randrange(32) << 16))
            event = (down if phase == 10 else up)(vk, flags=flags, chars=text, scan=rng.randrange(512))
            before = event.copy()
            translated = kb.translate_key(event)
            self.assertEqual(translated.event_type, phase)
            self.assertEqual(translated.code, code)
            self.assertEqual(translated.chars, text or (fallback if phase == 10 else ''))
            self.assertEqual(translated.flags, 0 if phase == 11 and not (text or flags) else flags | extra)
            self.assertEqual(event, before)
            kb.translate_key(down(16, flags=0x20000))
            self.assertEqual(kb.translate_key(event), translated)


class Server:
    def __init__(self):
        self.windows = {7: dict(endpoint=17, ordered=True), 8: dict(endpoint=18, ordered=True)}
        self.connections = {3: dict(endpoints=[17]), 4: dict(endpoints=[18])}
        self.calls = []

    def post_key_event(self, owner, phase, code, chars, window, flags=0):
        chars.encode('utf-16-le')
        self.calls.append([owner, phase, code, chars, window, flags])

    def post_mouse_event(self, *args, **kwargs):
        raise AssertionError('a key must never become a mouse event')


class Mailbox(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'input'
        self.folder.mkdir()
        self.enterContext(patch.dict(os.environ, {'LUMENWING_INPUT_DIR': str(self.folder)}, clear=True))
        self.server, self.log, self.seq = Server(), [], 0
        self.kernel = NS(guest_pid=101, task_start_ns=789, main_path='Xcode',
                         launchd=NS(windowserver=self.server), record=self.log.append,
                         input_next_request_poll=float('inf'))
        self.addCleanup(fast.close_all_watchers)

    def write(self, raw):
        self.seq += 1
        tmp = self.folder / f'{self.seq:06d}.tmp'
        tmp.write_bytes(raw)
        tmp.replace(tmp.with_suffix('.json'))

    def send(self, event, omit=()):
        row = dict(window=7, at=time.time(), source_epoch=os.getpid(), source_token='101:789')
        row.update(event)
        for field in omit:
            del row[field]
        self.write(json.dumps(row).encode())

    def poll(self):
        self.kernel.input_next_poll = 0
        return consumer.poll_input(self.kernel)

    def check_fixture(self):
        cases = json.loads(FIXTURE.read_text())['cases']
        for case in cases:
            for event in case['events']:
                self.send(event)
        expected = [row for case in cases for row in case['expected']]
        self.assertEqual(self.poll(), len(expected))
        self.assertEqual(self.server.calls, expected)
        self.assertEqual(self.poll(), 0)
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_fixture_legacy(self):
        os.environ['LUMENWING_DISABLE_INOTIFY'] = '1'
        self.check_fixture()
        self.assertFalse(hasattr(self.kernel, '_input_watcher_binding'))

    def test_fixture_inotify(self):
        if not fast.is_inotify_available():
            self.skipTest('inotify unavailable')
        self.assertEqual(self.poll(), 0)
        self.check_fixture()
        self.assertTrue(hasattr(self.kernel, '_input_watcher_binding'))

    def test_bad_record_never_blocks_next_or_logs_text(self):
        for raw in (b'\xff', b'[]', b'{', b'null', b'{"event":[]}', b'{}', b'x' * 65537,
                    b'[' * 1500 + b']' * 1500, b'{"event":"key-down","event":"key-up"}'):
            self.write(raw)
        secret = 'SYNTHETIC_PRIVATE_TEXT'
        for fields in (dict(vk=255), dict(vk=secret), dict(vk=[]), dict(flags=None),
                       dict(scan=512), dict(chars='\ud800'), dict(chars='\0'),
                       dict(chars='🙂' * 2048), dict(window=[]), dict(window=True),
                       dict(at='x'), dict(at=float('nan')), dict(at=float('inf')),
                       dict(at=10**400), dict(source_epoch=float(os.getpid())), dict(event='bad')):
            self.send(dict(down(65, chars=secret), **fields))
        for field in ('event', 'vk', 'at', 'window', 'source_epoch', 'source_token'):
            self.send(down(65, chars=secret), omit=[field])
        self.send(down(117))
        self.assertEqual(self.poll(), 1)
        self.assertEqual(self.server.calls, [[3, 10, 97, '\uf709', 7, 0x800000]])
        self.assertEqual(len(self.log), self.seq)
        self.assertTrue(any(e.get('vk') == 255 and 'unsupported VK' in e['action'] for e in self.log))
        self.assertNotIn(secret, json.dumps(self.log))
        self.assertNotIn(secret, (self.folder / consumer.LOG_NAME).read_text())

    def test_routing_and_changed_identity(self):
        self.send(down(66, window=consumer.DISPLAY_WINDOW, chars='b'))
        self.server._layout_text = '{"windows":[{"window":7},{"window":8}]}'
        self.send(up(66, window=7))
        self.send(down(66, window=9))
        self.send(down(66, at=time.time() - 301))
        self.send(down(66, source_epoch=os.getpid() + 1))
        self.send(down(66, source_token='100:789'))
        self.assertEqual(self.poll(), 2)
        self.assertEqual(self.server.calls, [[4, 10, 11, 'b', 8, 0], [3, 11, 11, '', 7, 0]])
        self.send(down(85, flags=0x100000))
        self.kernel.task_start_ns = 790
        self.send(down(85, source_token='101:790', chars='u'))
        self.assertEqual(self.poll(), 1)
        self.assertEqual(self.server.calls[-1], [3, 10, 32, 'u', 7, 0])

    def test_missing_and_ambiguous_owners(self):
        self.server.windows[9] = dict(endpoint=999)
        self.server.connections[5] = dict(endpoints=[17])
        for w in (9, 7, 8):
            self.send(down(65, window=w))
        self.assertEqual(self.poll(), 1)
        self.assertEqual(self.server.calls, [[4, 10, 0, '', 8, 0]])

    def test_seeded_mailbox_order_and_isolation(self):
        rng = random.Random(271207)
        expected = []
        for _ in range(350):
            w = rng.choice([7, 8, 9])
            phase = rng.choice([10, 11])
            flags = rng.randrange(32) << 16
            row = (down if phase == 10 else up)(85, window=w, chars='u', flags=flags)
            invalid = rng.choice([{}, {}, dict(source_epoch=os.getpid()+1),
                                  dict(at=1), dict(vk=255), dict(source_token='stale')])
            row.update(invalid)
            self.send(row)
            if not invalid and w in (7, 8):
                expected.append([3 if w == 7 else 4, phase, 32, 'u', w, flags])
        self.assertEqual(self.poll(), len(expected))
        self.assertEqual(self.server.calls, expected)
        self.assertEqual(self.poll(), 0)


class Replay(unittest.TestCase):
    def test_offline_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / 'live'
            outside.mkdir()
            marker = outside / 'untouched.json'
            marker.write_text('{}')
            env = dict(os.environ, LUMENWING_INPUT_DIR=str(outside), LUMENWING_OPEN_DOCUMENT='unsafe')
            def run(*args):
                return subprocess.run([sys.executable, '-B', str(TOOL), *args], env=env,
                                      capture_output=True, text=True, timeout=10)
            self.assertEqual(run().returncode, 2)
            result = run('--dry-run')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('16/16 cases matched, 44/44 key events emitted', result.stdout)
            self.assertIn(r'\ud83d\ude42', result.stdout)
            self.assertIn('Xcode actions are unverified', result.stdout)
            self.assertEqual(list(outside.iterdir()), [marker])
            path = Path(tmp) / 'input.json'
            for edit in (dict(synthetic=False), dict(endpoint='forbidden'),
                         dict(synthetic=1), dict(cases=[])):
                path.write_text(json.dumps(dict(json.loads(FIXTURE.read_text()), **edit)))
                self.assertEqual(run('--dry-run', path).returncode, 2)
            obj = json.loads(FIXTURE.read_text())
            obj['cases'][0]['events'][0]['event'] = 'open-document'
            path.write_text(json.dumps(obj))
            self.assertEqual(run('--dry-run', path).returncode, 2)
            obj = json.loads(FIXTURE.read_text())
            obj['cases'][0]['expected'][0][2] = 99
            path.write_text(json.dumps(obj))
            self.assertEqual(run('--dry-run', path).returncode, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
