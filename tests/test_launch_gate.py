"""The suspended launch gate: requests are answered while it holds, and only a resume opens it, at once."""
import os
import pathlib
import socket
import struct
import sys
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_debug_task as debug
from arm64_process import ProcessSupport


@unittest.skipUnless(sys.platform.startswith('linux'), 'the gate is a Linux SOCK_SEQPACKET pair')
class LaunchGate(unittest.TestCase):
    def setUp(self):
        self.parent, gate = socket.socketpair(type=socket.SOCK_SEQPACKET); self.addCleanup(self.parent.close)
        self.support = ProcessSupport(); self.support.start_gate = gate
        self.support.kernel = SimpleNamespace(guest_pid=os.getpid(), current=SimpleNamespace(port=7))
        self.released = self.error = None

        def hold():
            try: self.support.wait_for_launch(); self.released = time.monotonic()
            except ValueError as error: self.error = error
        self.task = threading.Thread(target=hold, daemon=True); self.task.start()

    def test_resume_opens_the_gate_at_once(self):
        time.sleep(.25)  # past two of its 100 ms housekeeping turns
        self.assertIsNone(self.released)
        sent = time.monotonic(); self.parent.sendall(b'C'); self.task.join(2)
        self.assertLess(self.released - sent, .08)  # a missed notification would cost up to a 100 ms turn

    def test_requests_are_answered_without_opening_it(self):
        started = time.monotonic()
        for _ in range(200): self.assertEqual(debug.exchange(self.parent, b'pid'), struct.pack('<I', os.getpid()))
        self.assertLess(time.monotonic() - started, 2)  # 200 requests at 100 ms each would take 20 s
        self.assertEqual(debug.exchange(self.parent, b'attach'), b'S' + struct.pack('<I', 7))
        for request, count in ((b'suspend', 1), (b'resume', 0)):
            self.assertEqual(debug.exchange(self.parent, request), b'N' + struct.pack('<I', count))
        time.sleep(.15); self.assertIsNone(self.released)  # the count reached 0; only C releases
        self.parent.sendall(b'C'); self.task.join(2)
        self.assertIsNotNone(self.released); self.assertTrue(self.support.debug_resumed)
        self.support.debug_exit.close()

    def test_a_lost_parent_is_an_error_not_a_resume(self):
        self.parent.close(); self.task.join(2)
        self.assertIsNone(self.released); self.assertRegex(str(self.error), 'without resuming')


if __name__ == '__main__':
    unittest.main(verbosity=2)
