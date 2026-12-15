"""Offline only. Compare synthetic mailbox inputs with expected server calls."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'wsl'))
from arm64_window_input import poll_input

DEFAULT = ROOT / 'tests/fixtures/xcode-keyboard.json'
MAX_BYTES = 256 * 1024


class Recorder:
    def __init__(self):
        self.windows = {7: dict(endpoint=17, ordered=True), 8: dict(endpoint=18, ordered=True)}
        self.connections = {3: dict(endpoints=[17]), 4: dict(endpoints=[18])}
        self.calls = []

    def post_key_event(self, owner, phase, code, chars, window, flags=0):
        self.calls.append([owner, phase, code, chars, window, flags])


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate field')
    return result


def load_fixture(path):
    if path.suffix != '.json' or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('expected a local JSON fixture')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('fixture too large')
    obj = json.loads(data.decode('utf-8'), object_pairs_hook=unique)
    if (type(obj) is not dict or obj.keys() != {'synthetic', 'cases'}
            or obj['synthetic'] is not True or type(obj['cases']) is not list
            or not 1 <= len(obj['cases']) <= 128):
        raise ValueError('expected an explicitly synthetic case list')
    seen = set()
    for case in obj['cases']:
        if (type(case) is not dict or case.keys() != {'name', 'events', 'expected'}
                or type(case['name']) is not str or not case['name'].isprintable()
                or not 1 <= len(case['name']) <= 64 or case['name'] in seen
                or type(case['events']) is not list or not 1 <= len(case['events']) <= 128
                or type(case['expected']) is not list):
            raise ValueError('invalid synthetic case')
        seen.add(case['name'])
        for event in case['events']:
            if (type(event) is not dict or event.keys() - {'event', 'vk', 'scan', 'chars', 'flags', 'window'}
                    or event.get('event') not in ('key-down', 'key-up')
                    or type(event.get('window')) is not int or event['window'] not in (7, 8)
                    or type(event.get('vk')) is not int or not 0 <= event['vk'] <= 255
                    or type(event.get('chars', '')) is not str
                    or type(event.get('flags', 0)) is not int or not 0 <= event.get('flags', 0) <= 0xffffffff
                    or type(event.get('scan', 0)) is not int or not 0 <= event.get('scan', 0) <= 511):
                raise ValueError('only synthetic key records for windows 7 and 8 are allowed')
        for row in case['expected']:
            if (type(row) is not list or len(row) != 6 or type(row[3]) is not str
                    or any(type(row[i]) is not int for i in (0, 1, 2, 4, 5))):
                raise ValueError('invalid expected server call')
    return obj['cases']


def describe(row):
    owner, phase, code, text, window, flags = row
    return (f'{window}/{owner} {"down" if phase == 10 else "up"} '
            f'0x{code:02x} 0x{flags:08x} {json.dumps(text, ensure_ascii=True)}')


def replay(cases):
    print('Synthetic dry run | window/owner phase Mac-code flags text')
    matches = emitted = submitted = 0
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / 'input'
        folder.mkdir()
        server = Recorder()
        kernel = SimpleNamespace(guest_pid=101, task_start_ns=789, main_path='Xcode',
                                 input_next_request_poll=float('inf'), record=lambda entry: None,
                                 launchd=SimpleNamespace(windowserver=server))
        # Do not inherit a live directory, request hooks or document settings.
        with patch.dict(os.environ, {'LUMENWING_INPUT_DIR': str(folder),
                                     'LUMENWING_DISABLE_INOTIFY': '1'}, clear=True):
            import time
            for case in cases:
                server.calls.clear()
                for event in case['events']:
                    record = dict(event, source_token='101:789', source_epoch=os.getpid(), at=time.time())
                    submitted += 1
                    (folder / f'{submitted:08d}.json').write_text(json.dumps(record), encoding='ascii')
                kernel.input_next_poll = 0
                count = poll_input(kernel)
                emitted += count
                ok = count == len(server.calls) and server.calls == case['expected']
                matches += ok
                print(f'{"MATCH" if ok else "DIFF"} {case["name"]} | ' +
                      (' | '.join(map(describe, server.calls)) or '(no calls)'))
    print(f'{matches}/{len(cases)} cases matched, {emitted}/{submitted} key events emitted.')
    print('Transport only. Host capture, focus, AppKit dispatch and Xcode actions are unverified.')
    return 0 if matches == len(cases) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', required=True)
    parser.add_argument('fixture', nargs='?', type=Path, default=DEFAULT)
    args = parser.parse_args()
    try:
        cases = load_fixture(args.fixture)
    except (OSError, ValueError, RecursionError):
        parser.error('invalid or unavailable synthetic JSON fixture')
    return replay(cases)


if __name__ == '__main__':
    sys.exit(main())
