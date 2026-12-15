"""EV_CLEAR delivers real descriptor transitions across guest kevent calls."""
import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_descriptor_kqueue as queue


class DescriptorEdges(unittest.TestCase):
    def setUp(self):
        self.client, self.peer = socket.socketpair()
        self.addCleanup(self.client.close)
        self.addCleanup(self.peer.close)
        self.memory = bytearray(256)
        def write(at, data):
            self.memory[at:at+len(data)] = data
        def finish(pc, event, result, error):
            self.assertEqual(error, 0)
            self.count = result
        handle = SimpleNamespace(sock=self.client, fileno=self.client.fileno)
        self.kernel = SimpleNamespace(
            files={4:dict(handle=handle, socket=True, kind=1), 6:dict(kqueue=True)},
            read=lambda at, size:self.memory[at:at+size],
            writable_pointer=lambda at, size:at+size<=256,
            machine=SimpleNamespace(mem_write=write), bsd_return=finish)

    def poll(self, kind=0, flags=0):
        if kind:
            queue.EVENT.pack_into(self.memory, 32, 4, kind, flags, 0, 0, 123)
        args = [6, 32, int(bool(kind)), 96, 1, 224]
        self.assertTrue(queue.handled(self.kernel, 363, args, 0, {}))
        return queue.EVENT.unpack_from(self.memory, 96) if self.count else None

    def test_read_edge_survives_drain_and_refill(self):
        self.assertIsNone(self.poll(-1, 0x25))
        self.peer.sendall(b'a')
        self.assertEqual(self.poll()[4:], (1, 123))
        self.assertIsNone(self.poll())
        self.assertEqual(self.client.recv(1), b'a')
        self.peer.sendall(b'bc')
        self.assertEqual(self.poll()[4:], (2, 123))

    def test_write_edge_and_level(self):
        self.assertEqual(self.poll(-2, 0x25)[1], -2)
        self.assertIsNone(self.poll())
        self.assertEqual(self.poll(-2, 0x05)[1], -2)
        self.assertEqual(self.poll()[1], -2)
        self.assertIsNone(self.poll(-2, queue.DELETE))


if __name__ == '__main__':
    unittest.main()
