"""The scheduler serves the same waits in the same order as a scan of every thread, and looks at fewer of them."""
import collections
import pathlib
import random
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_threads
from arm64_ipc import IPCKernel
from arm64_threads import CONTEXT, GuestThread, ThreadedMachVM

MS = 1_000_000


class Threads(dict):
    """Counts the scans of every thread."""
    scans = 0
    def values(self): self.scans += 1; return super().values()


class Clock:
    now = 1_000 * MS
    def monotonic_ns(self): return self.now
    def monotonic(self): return self.now / 1e9
    def sleep(self, seconds): self.now += max(0, round(seconds * 1e9))


class Sched(IPCKernel):
    """The production scheduler without a CPU."""
    def __init__(self, clock, preempt=False):
        self.clock = clock; self.machine = SimpleNamespace(reg_read=lambda r: 0, reg_write=lambda r, v: None)
        main = GuestThread(1, 0x103, 'main'); main.state = 'running'
        self.threads = Threads({main.port: main}); self.current = main; self.run_queue = collections.deque()
        self.switches = 0; self.active_event = None; self.deadline_preempt = preempt
        self.deadline_preemptions = 0; self.deadline_checked_at = 0; self.slice_started = clock.now
        self.timers = SimpleNamespace(expire=lambda: None, next_deadline=lambda: None); self.log = []

    def save(self, thread): thread.context = [0] * len(CONTEXT)
    def load(self, thread): thread.context = None
    def callbacks(self): return None
    def record(self, event): pass
    def flush_stderr(self, force=False): pass

    def add(self, state='runnable', deadline=None):
        ident = len(self.threads) + 1
        thread = GuestThread(ident, 0x100 * ident + 3, 'pthread'); self.threads[thread.port] = thread
        thread.context = [0] * len(CONTEXT)
        if state == 'runnable': self.run_queue.append(thread)
        else: self.park(thread, deadline, state)
        return thread

    def park(self, thread, deadline, state='blocked'):
        """block() for a thread that is not current: the same entry, without giving up the CPU."""
        if state != 'blocked': thread.state = state; return
        if thread in self.run_queue: self.run_queue.remove(thread)
        before, self.current = self.current, thread
        with patch.object(Sched, 'switch', lambda kernel: None):
            self.block(0, {}, deadline, lambda t: (self.log.append(t.ident), self.wake(t, 0)))
        self.current = before


class Scan(Sched):
    """The earlier expiry: every thread, in creation order."""
    def expire_due(self, now):
        awakened = []
        for thread in list(self.threads.values()):
            if thread.state == 'blocked' and thread.deadline is not None and thread.deadline <= now:
                deadline = thread.deadline; thread.on_timeout(thread)
                if thread.runnable(): awakened.append((deadline, thread))
        before = {id(t) for t in self.threads.values() if t.runnable()}
        self.timers.expire()
        awakened.extend((now, t) for t in self.threads.values() if t.runnable() and id(t) not in before)
        return awakened


class TimedWaits(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(); self.enterContext(patch.object(arm64_threads, 'guest_time', self.clock))

    def test_random_waits_expire_as_a_full_scan_expires_them(self):
        for seed in range(40):
            rng = random.Random(seed); kernels = Sched(self.clock), Scan(self.clock); now = self.clock.now
            for _ in range(300):
                state = rng.choice(('runnable', 'blocked', 'blocked', 'exited')); timed = rng.random() < .5
                when = now + rng.randrange(40) * MS if timed else None
                for k in kernels: k.add(state, when)
            for _ in range(60):
                now += rng.randrange(4) * MS; ident = rng.randrange(2, 302); again = now + rng.randrange(30) * MS; act = rng.random()
                for k in kernels:
                    thread = list(k.threads.values())[ident - 1]
                    if act < .3 and thread.state == 'runnable': k.park(thread, again)
                    elif act < .5 and thread.state == 'blocked': k.wake(thread, 0)      # ended early: its deadline must not fire
                    elif act < .6 and thread.state == 'blocked' and thread.deadline: thread.deadline = again  # re-armed in place
                    elif act < .7: thread.suspend_count = 1 - thread.suspend_count
                mine, theirs = ([(d, t.ident) for d, t in k.expire_due(now)] for k in kernels)
                self.assertEqual(mine, theirs)
                self.assertEqual([t.ident for t in kernels[0].run_queue], [t.ident for t in kernels[1].run_queue])
            self.assertEqual(kernels[0].log, kernels[1].log)

    def test_cost_follows_timed_waits_not_threads(self):
        k = Sched(self.clock)
        for _ in range(400): k.add('blocked')
        for _ in range(400): k.add('exited')
        timed = [k.add('blocked', self.clock.now + 50 * MS) for _ in range(5)]
        self.assertEqual(k.timed_threads(), timed)
        k.threads.scans = 0
        for step in range(100): k.expire_due(self.clock.now)
        self.assertEqual(k.threads.scans, 0)

    def test_timer_wakes_are_reported_with_their_time(self):
        k = Sched(self.clock); waiter = k.add('blocked'); k.add(); stopped = k.add('blocked'); stopped.suspend_count = 1
        k.timers.expire = lambda: (k.wake(waiter, 0), k.wake(stopped, 0))
        self.assertEqual(k.expire_due(7), [(7, waiter)])  # not the thread already queued, nor the suspended one

    def test_idle_takes_the_soonest_and_lowest_thread(self):
        k = Sched(self.clock); later = self.clock.now + 9 * MS; soon = self.clock.now + 5 * MS
        k.add('blocked'); k.add('blocked', later); first = k.add('blocked', soon); k.add('blocked', soon)
        k.expire_earliest_deadline()
        self.assertEqual(k.log, [first.ident]); self.assertEqual(self.clock.now, soon)

    def test_no_timed_wait_still_stops_by_name(self):
        k = Sched(self.clock); k.add('blocked')
        with self.assertRaisesRegex(ValueError, 'no wakeup was synthesized'): k.expire_earliest_deadline()

    def test_fork_child_does_not_expire_its_parents_threads(self):
        k = Sched(self.clock); gone = k.add('blocked', self.clock.now); k.threads.pop(gone.port)
        self.assertEqual(k.expire_due(self.clock.now), []); self.assertEqual(k.log, [])

    def alternate(self, kernel, until):
        """Two of many workers hand the CPU to each other every millisecond and never use up a slice."""
        while self.clock.now < until and not kernel.log:
            self.clock.now += MS; kernel.yield_cpu(0, 0); kernel.preempt_if_due()

    def test_threads_that_keep_yielding_cannot_starve_a_timed_wait(self):
        k = Sched(self.clock); start = self.clock.now
        for _ in range(200): k.add()
        sleeper = k.add('blocked', start + 50 * MS)
        with patch.object(ThreadedMachVM, 'SLICE_NS', 500 * MS): self.alternate(k, start + 5_000 * MS)
        self.assertEqual(k.log, [sleeper.ident])  # without the sweep it never expires, however long they run
        self.assertLessEqual(self.clock.now - start, 502 * MS)
        self.assertIs(k.run_queue[-1], sleeper)  # first in, first out: it joins the end
        self.assertEqual(k.preemptions, 0)

    def test_workers_run_in_order_around_the_main_thread(self):
        k = Sched(self.clock); workers = [k.add() for _ in range(300)]; ran = []
        for _ in range(301): k.yield_cpu(0, 0); ran.append(k.current.ident)
        self.assertEqual(ran, [w.ident for w in workers] + [1])

    def test_deadline_preemption_still_runs_the_earliest_first(self):
        k = Sched(self.clock, preempt=True); now = self.clock.now
        for _ in range(300): k.add()
        k.add('blocked', now + 2 * MS); first = k.add('blocked', now + MS)
        self.clock.now += 3 * MS; k.preempt_if_due()
        self.assertIs(k.current, first); self.assertEqual(k.deadline_preemptions, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
