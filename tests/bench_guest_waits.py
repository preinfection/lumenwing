"""Before and after cost of patches 0001 to 0004, without a guest CPU. Linux only; run from tests/.

    PYTHONPATH=/root/macrun-tools/arm64-deps:$PWD/../wsl python3 -B bench_guest_waits.py

Each part prints the old and the new way in the same process. These are unit costs. They do not say
how often Xcode pays them, so they are not a prediction of time saved in the app.
"""
import os
import pathlib
import socket
import statistics
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / 'file-panel'), str(HERE.parent / 'wsl')]


def each(work, count):
    """Best of five, in microseconds per call."""
    best = float('inf')
    for _ in range(5):
        started = time.perf_counter()
        for _ in range(count): work()
        best = min(best, time.perf_counter() - started)
    return best / count * 1e6


def replies():
    """How late a parked recv returns after its data, at the production 10 ms tick."""
    import arm64_sockets
    from arm64_task_link import TaskWorld
    from test_ready_wait import Kernel
    os.environ.pop('LUMENWING_INPUT_DIR', None); os.environ.pop('LUMENWING_SIM_PROCESSES', None)
    for setting, name in (('0', 'tick only'), ('1', 'woken by the descriptor')):
        late = []
        with patch.dict(os.environ, {'LUMENWING_READY_WAITS': setting}):
            for number in range(100):
                k = Kernel(); world = TaskWorld(k); world.poll = lambda: None
                pairs = [socket.socketpair() for _ in range(2)]; mine, peer = pairs[0]
                world.links = [SimpleNamespace(closed=False, sock=pairs[1][0], outbox=[])]
                entry = dict(handle=arm64_sockets.SocketHandle(mine), socket=True, kind=1, listening=False, nonblock=False)
                sent = []

                def reply(): sent.append(time.perf_counter()); peer.send(b'x')
                arm64_sockets.wait(k, 0, {}, 5, entry, lambda: len(mine.recv(1)))
                timer = threading.Timer(.001 + number % 10 * .001, reply); timer.start()
                while k.current.state == 'blocked': k.expire_earliest_deadline()
                late.append((time.perf_counter() - sent[0]) * 1000); timer.join()
                for pair in pairs:
                    for end in pair: end.close()
        print(f'  {name}: median {statistics.median(late):.2f} ms, worst {max(late):.2f} ms after the data')


def expiry():
    from test_timed_waits import Clock, Scan, Sched
    clock = Clock()
    for cls, name in ((Scan, 'every thread'), (Sched, 'timed waits only')):
        k = cls(clock)
        for _ in range(300): k.add('blocked')
        for _ in range(300): k.add('exited')
        for _ in range(20): k.add('blocked', clock.now + 10 ** 12)
        print(f'  {name}: {each(lambda: k.expire_due(clock.now), 500):.1f} us (621 threads, 20 of them timed)')


def clocks():
    import guest_clock
    os.environ.pop('LUMENWING_SHARED_CPU_DIR', None); guest_clock.reader()
    print(f"  os.environ.get of the unset name: {each(lambda: os.environ.get('LUMENWING_SHARED_CPU_DIR'), 100000):.3f} us")
    print(f'  reader() now, the whole call: {each(guest_clock.reader, 100000):.3f} us')


def lookups():
    import arm64_file_metadata as metadata
    from host import harness
    with tempfile.TemporaryDirectory() as folder:
        roots = [pathlib.Path(os.path.realpath(folder)) / name for name in ('home', 'upper', 'lower')]
        for root in roots: (root / 'work').mkdir(parents=True)
        k = harness()(roots)
        for depth in (2, 5, 10, 20):
            parent = '/work' + ''.join(f'/d{n}' for n in range(depth)); path = parent + '/leaf'
            (roots[2] / parent[1:]).mkdir(parents=True, exist_ok=True); (roots[2] / path[1:]).touch()
            costs = []
            for batched in (False, True):
                with patch.object(metadata, 'BATCH', batched): costs.append(each(lambda: metadata.lookup(k, path), 200))
            print(f'  {depth + 2} components: walk {costs[0]:.0f} us, batched {costs[1]:.0f} us')
        k.close()


if __name__ == '__main__':
    for part in (replies, expiry, clocks, lookups):
        print(part.__name__)
        try: part()
        except ImportError as error: print('  skipped, its patch is not applied:', error)
