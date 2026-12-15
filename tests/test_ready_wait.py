"""A parked guest wait is looked at when its real host descriptor is ready, through the real idle wait.

Every tick and the idle slice are set to 5 s here. A wait that still depends on its tick therefore
takes 5 s, and one that is woken by the descriptor takes milliseconds.
"""
import os
import pathlib
import select
import socket
import struct
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_descriptor_kqueue as kqueue
import arm64_ready_wait as ready_wait
import arm64_select
import arm64_sockets
from arm64_mach import HostPipeEnd
from arm64_process import ProcessSupport
from arm64_task_link import TaskWorld

LONG = 5_000_000_000


class Kernel:
    """Only what the wait functions use: memory, descriptors, one parked thread."""
    main_path = '/usr/libexec/test'
    idle_budget_end = None
    guest_pid = 1

    def __init__(self):
        self.files = {}; self.memory = bytearray(8192); self.machine = self
        self.threads = {}; self.run_queue = []; self.result = None; self.process_support = None
        self.timers = SimpleNamespace(next_deadline=lambda: None, expire=lambda: None)
        self.current = self.thread()
        self._expire = lambda: None; self.expire_earliest_deadline = lambda: None; self.remove_port = lambda *a: None

    def thread(self):
        """A new running thread. Those woken before it have run, as the scheduler takes them off its queue;
        one left there would make the idle wait return at once without waiting for anything."""
        self.run_queue.clear()
        made = SimpleNamespace(state='running', deadline=None, on_timeout=None, runnable=lambda: made.state == 'runnable')
        self.threads[len(self.threads) + 1] = made
        return made

    def read(self, address, size): return bytes(self.memory[address:address + size])
    def mem_write(self, address, data): self.memory[address:address + len(data)] = data
    def writable_pointer(self, address, size): return True
    def descriptor_limit(self): return 256
    def bsd_return(self, pc, event, value, error=0): self.result = (value, error)

    def block(self, pc, wait, deadline=None, on_timeout=None):
        thread = self.current
        thread.state = 'blocked'; thread.deadline = deadline; thread.on_timeout = on_timeout

    def wake(self, thread, value, failed=None, on_resume=None):
        thread.state = 'runnable'; thread.deadline = thread.on_timeout = None
        self.run_queue.append(thread); self.result = (value, failed)

    def expire_due(self, now):
        for thread in list(self.threads.values()):
            if thread.state == 'blocked' and thread.deadline <= now: thread.on_timeout(thread)


@unittest.skipUnless(sys.platform.startswith('linux'), 'host readiness is Linux code')
class ReadyWait(unittest.TestCase):
    def setUp(self):
        for target, name, value in ((arm64_select, 'POLL_NS', LONG), (kqueue, 'POLL_NS', LONG),
                                    (ProcessSupport, 'WAIT_READ_NS', LONG), (ProcessSupport, 'WAIT_POLL_NS', LONG),
                                    (TaskWorld, 'IDLE_SLICE', 5)):
            self.enterContext(patch.object(target, name, value))
        self.enterContext(patch.dict(os.environ, {'LUMENWING_SIM_PROCESSES': '', 'LUMENWING_INPUT_DIR': '',
                                                  'LUMENWING_CHILD_WATCH': '', 'LUMENWING_READY_WAITS': ''}))
        self.k = Kernel(); self.world = TaskWorld(self.k); self.world.poll = lambda: None
        quiet, self.peer_of_link = self.pair()
        self.world.links = [SimpleNamespace(closed=False, sock=quiet, outbox=[])]

    def pair(self, kind=socket.SOCK_STREAM):
        ends = socket.socketpair(socket.AF_UNIX, kind)
        for end in ends: self.addCleanup(end.close); end.setblocking(False)
        return ends

    def guest_socket(self, fd, sock):
        self.k.files[fd] = dict(handle=arm64_sockets.SocketHandle(sock), socket=True, kind=1, listening=False, nonblock=False)
        return self.k.files[fd]

    def idle_until_woken(self, act, limit=2):
        """Idle for real until the parked thread is runnable. act happens 30 ms into the wait."""
        self.assertEqual(self.k.current.state, 'blocked')
        timer = threading.Timer(.03, act); timer.start(); started = time.monotonic()
        while self.k.current.state == 'blocked' and time.monotonic() - started < limit: self.k.expire_earliest_deadline()
        elapsed = time.monotonic() - started; timer.join()
        self.assertEqual(self.k.current.state, 'runnable')
        self.assertGreaterEqual(elapsed, .02)  # never before the data came
        self.assertLess(elapsed, limit)

    def test_select_read(self):
        mine, peer = self.pair(); self.guest_socket(5, mine)
        self.k.mem_write(64, struct.pack('<I', 1 << 5))
        arm64_select.call(self.k, (6, 64, 0, 0, 0), 0, {})
        self.idle_until_woken(lambda: peer.send(b'x'))
        self.assertEqual(self.k.result, (1, False)); self.assertEqual(self.k.read(64, 4), struct.pack('<I', 1 << 5))

    def test_poll_reports_room_to_write(self):
        mine, peer = self.pair(); self.guest_socket(5, mine)
        try:
            while True: mine.send(bytes(65536))
        except BlockingIOError: pass
        self.k.mem_write(64, struct.pack('<ihh', 5, arm64_select.POLLOUT, 0))
        arm64_select.poll_call(self.k, (64, 1, 0xffffffff), 0, {})

        def drain():
            try:
                while True: peer.recv(1 << 20)
            except BlockingIOError: pass
        self.idle_until_woken(drain)
        self.assertEqual(struct.unpack('<ihh', self.k.read(64, 8))[2], arm64_select.POLLOUT)

    def kevent(self, change=None):
        self.k.files.setdefault(9, dict(kqueue=True))
        if change: self.k.mem_write(128, kqueue.EVENT.pack(*change))
        self.assertTrue(kqueue.handled(self.k, 363, (9, 128, 1 if change else 0, 256, 1, 0, 0, 0), 0, {}))

    def test_kevent_read_level(self):
        mine, peer = self.pair(); self.guest_socket(5, mine)
        self.kevent((5, -1, kqueue.ADD, 0, 0, 77))
        self.idle_until_woken(lambda: peer.send(b'abc'))
        ident, kind, _, _, data, udata = kqueue.EVENT.unpack(self.k.read(256, 32))
        self.assertEqual((ident, kind, data, udata), (5, -1, 3, 77))

    def test_kevent_clear_reports_one_edge_and_then_does_not_spin(self):
        mine, peer = self.pair(); self.guest_socket(5, mine)
        self.kevent((5, -1, kqueue.ADD | kqueue.CLEAR, 0, 0, 0))
        self.idle_until_woken(lambda: peer.send(b'a'))
        # The byte is still unread, so the socket stays readable, but its edge has been delivered.
        self.k.current = self.k.thread(); self.kevent()
        started = time.monotonic()
        with patch.object(TaskWorld, 'IDLE_SLICE', .05): self.k.expire_earliest_deadline()
        self.assertGreater(time.monotonic() - started, .04)  # it really waited; the taken edge did not end the wait
        self.assertEqual(self.k.current.state, 'blocked')
        self.idle_until_woken(lambda: peer.send(b'b'))

    def test_debug_channel_exit_reaches_a_parked_debugger(self):
        ours, task = self.pair(socket.SOCK_SEQPACKET)
        self.k.process_support = SimpleNamespace(debug_targets={123: ours}, poll_kill_request=lambda pid: None)
        self.kevent((123, -5, kqueue.ADD, 0x84000000, 0, 0))
        self.idle_until_woken(lambda: task.send(b'X' + struct.pack('<I', 3 << 8)))
        self.assertEqual(self.k.process_support.debug_status, {123: 3 << 8})

    def test_blocking_receive(self):
        mine, peer = self.pair(); entry = self.guest_socket(5, mine)
        arm64_sockets.wait(self.k, 0, {}, 5, entry, lambda: len(mine.recv(16)))
        self.idle_until_woken(lambda: peer.send(b'abcd'))
        self.assertEqual(self.k.result, (4, False))

    def test_pipe_read_gets_data_and_end_of_file(self):
        for finish in ('data', 'eof'):
            with self.subTest(finish):
                reader, writer = os.pipe(); end = HostPipeEnd(reader, False); self.addCleanup(end.close)
                self.k.current = self.k.thread(); self.k.files[7] = dict(handle=end, access=0)
                support = ProcessSupport.__new__(ProcessSupport); support.kernel = self.k
                support.pipe_read((7, 512, 16, 0, 0, 0, 0, 0), 0, {})
                self.idle_until_woken(lambda: os.write(writer, b'hi') if finish == 'data' else os.close(writer))
                self.assertEqual(self.k.result, (2 if finish == 'data' else 0, False))
                if finish == 'data': os.close(writer)

    def test_wait4_sees_its_child_end(self):
        reader, writer = os.pipe(); os.set_blocking(reader, False); self.addCleanup(os.close, reader)
        support = ProcessSupport.__new__(ProcessSupport); support.kernel = self.k
        support.children = {44: dict(pipe=reader, data=b'')}

        def reap(candidates, status):  # the real one also reaps a host process, which this child is not
            child = support.children[44]; support.read_child(child)
            return 44 if child.get('eof') else None
        support.reap = reap
        support.wait_call((44, 0, 0, 0, 0, 0, 0, 0), 0, {})
        self.idle_until_woken(lambda: os.close(writer))
        self.assertEqual(self.k.result, (44, False))

    def test_a_ready_descriptor_that_ends_no_wait_cannot_spin(self):
        mine, peer = self.pair(); peer.send(b'x'); checks = []

        def look(thread): checks.append(1); thread.deadline = time.monotonic_ns() + 50_000_000
        self.k.block(0, {}, time.monotonic_ns() + 50_000_000, ready_wait.Recheck(look, lambda: ([mine], [])))
        end = time.monotonic() + .3
        while time.monotonic() < end: self.k.expire_earliest_deadline()
        self.assertLessEqual(len(checks), 20)  # about two per 50 ms tick, not thousands

    def test_off_switch_and_unusable_descriptors_keep_the_old_wait(self):
        mine, peer = self.pair(); peer.send(b'x')
        wait = ready_wait.Recheck(lambda thread: self.fail('checked early'), lambda: ([mine], []))
        self.k.block(0, {}, time.monotonic_ns() + LONG, wait)
        with patch.dict(os.environ, {'LUMENWING_READY_WAITS': '0'}):
            self.assertEqual(ready_wait.waiting(self.k, time.monotonic_ns()), [])
        calls = []

        def picky(readers, writers, _, pause):
            calls.append(list(readers))
            if len(readers) > 1: raise OSError(9, 'Bad file descriptor')
            return [], [], []
        entry = (self.k.current, wait, [1 << 20], [])
        self.assertEqual(ready_wait.select_ready(picky, [3], [], [entry], 0), [])
        self.assertEqual(calls, [[3, 1 << 20], [3]])
        mine.close()
        self.assertEqual(ready_wait.waiting(self.k, time.monotonic_ns()), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
