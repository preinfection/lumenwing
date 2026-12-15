"""A reply that comes after its request timed out must never answer a later request."""
import pathlib
import socket
import struct
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_debug_task as debug

BREAK = b'B' + struct.pack('<IQ', 7, 0x4000)
EXIT = b'X' + struct.pack('<I', 0)


class DebugChannelOrder(unittest.TestCase):
    def setUp(self):
        self.client, self.task = socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.addCleanup(self.client.close); self.addCleanup(self.task.close)
        self.task.settimeout(2)

    def time_out(self, request):
        with patch.object(debug, 'REPLY_SECONDS', .05), self.assertRaises(TimeoutError): debug.exchange(self.client, request)
        self.assertEqual(self.task.recv(8192), request)

    def answer_next(self, reply):
        """Queue the reply now: the socket keeps the order, so no second thread is needed."""
        self.task.sendall(reply)

    def test_ordinary_requests_are_unchanged(self):
        for request, reply in ((b'attach', b'S\7\0\0\0'), (b'suspend', b'N\1\0\0\0')):
            self.answer_next(reply)
            self.assertEqual(debug.exchange(self.client, request), reply)
            self.assertEqual(self.task.recv(8192), request)

    def test_late_reply_is_dropped_before_the_next_request(self):
        self.time_out(b'pid')
        self.answer_next(b'late'); self.answer_next(b'S\7\0\0\0')
        self.assertEqual(debug.exchange(self.client, b'attach'), b'S\7\0\0\0')
        self.assertEqual(self.task.recv(8192), b'attach')

    def test_slow_launch_then_retry_still_attaches(self):
        """Hello answers only after it has linked. debugserver's retried task_for_pid must not leave an old reply for the attach to read."""
        kernel = SimpleNamespace(ports={}, process_support=SimpleNamespace(debug_targets={123: self.client}))
        def new_port(kind, **fields): kernel.ports[99] = dict(kind=kind, **fields); return 99
        kernel.new_port = new_port
        pid = struct.pack('<I', 123)
        with patch.object(debug, 'REPLY_SECONDS', .05): self.assertEqual(debug.obtain(kernel, 123), 0)
        self.answer_next(pid); self.answer_next(pid)
        self.assertEqual(debug.obtain(kernel, 123), 99)
        self.answer_next(b'S\7\0\0\0')
        self.assertEqual(debug.exchange(self.client, b'attach')[:1], b'S')

    def test_event_before_a_late_reply_is_left_for_the_kqueue(self):
        for event in (BREAK, EXIT):
            self.time_out(b'suspend')
            self.answer_next(event); self.answer_next(b'N\1\0\0\0')
            started = time.monotonic()
            with self.assertRaises(TimeoutError): debug.exchange(self.client, b'threads')
            self.assertLess(time.monotonic() - started, 1)
            self.task.setblocking(False)
            with self.assertRaises(BlockingIOError): self.task.recv(8192)  # nothing was asked
            self.task.settimeout(2)
            self.assertEqual(self.client.recv(len(event)), event)  # as collect() does
            self.answer_next(b'the new answer')
            self.assertEqual(debug.exchange(self.client, b'threads'), b'the new answer')
            self.assertEqual(self.task.recv(8192), b'threads')

    def test_still_silent_task_keeps_one_deadline_and_one_owed_reply(self):
        self.time_out(b'pid')
        started = time.monotonic()
        with patch.object(debug, 'REPLY_SECONDS', .2), self.assertRaises(TimeoutError): debug.exchange(self.client, b'pid')
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(debug.OWED[self.client], 1)

    def test_closed_task_is_an_os_error(self):
        self.time_out(b'pid')
        self.task.close()
        with self.assertRaises(OSError): debug.exchange(self.client, b'pid')


if __name__ == '__main__':
    unittest.main()
