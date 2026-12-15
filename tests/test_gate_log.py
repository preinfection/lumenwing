"""The launch gate's opt-in record counts requests and their times, and is absent by default."""
import json
import os
import pathlib
import socket
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_debug_task as debug
import arm64_gate_log as gate_log
from arm64_process import ProcessSupport


@unittest.skipUnless(sys.platform.startswith('linux'), 'the gate is a Linux SOCK_SEQPACKET pair')
class GateRecord(unittest.TestCase):
    def hold(self, requests):
        parent, gate = socket.socketpair(type=socket.SOCK_SEQPACKET); support = ProcessSupport(); support.start_gate = gate
        support.kernel = SimpleNamespace(guest_pid=os.getpid(), current=SimpleNamespace(port=7))
        task = threading.Thread(target=support.wait_for_launch, daemon=True); task.start()
        for request in requests: debug.exchange(parent, request)
        parent.sendall(b'C'); task.join(2); self.assertFalse(task.is_alive()); parent.close()

    def test_one_row_per_release(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'timing.jsonl'
            with patch.dict(os.environ, {'LUMENWING_EXEC_TIMING': str(target)}): self.hold([b'pid', b'pid', b'bad'])
            [row] = [json.loads(line) for line in target.read_text().splitlines()]
        self.assertEqual(row['phase'], 'launch_gate')
        self.assertEqual({name: r['count'] for name, r in row['requests'].items()}, {'pid': 2, 'task': 1})
        self.assertLessEqual(row['requests']['pid']['first'], row['requests']['pid']['last'])
        self.assertLessEqual(row['requests']['pid']['last'], row['held'])

    def test_off_by_default(self):
        with patch.dict(os.environ):
            os.environ.pop('LUMENWING_EXEC_TIMING', None)
            self.assertIsNone(gate_log.start(None)); self.hold([b'pid'])

    def test_kinds(self):
        for command, name in ((b'images:\0\0\0\0', 'images'), (b'M' + bytes(16), 'read'), (b'W' + bytes(12), 'breakpoint'),
                              (b't' + bytes(12), 'thread'), (b'threads', 'threads'), (bytes(24), 'task')):
            self.assertEqual(gate_log.kind(command), name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
