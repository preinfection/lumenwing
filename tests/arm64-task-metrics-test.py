"""Python 3.12. Run directly for tests, or with --bench for local timings."""
import gc
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import random
from statistics import median
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_guest_processes as registry
from arm64_task_metrics import Ledger, UNIT as U, PAGE as P, validate
import arm64_task_metrics_store as ipc
from arm64_task_metrics_rpc import try_task_info

# Captured IDEFoundation TASK_VM_INFO_PURGEABLE request followed by
# boundary and unrelated requests. Keep the wire bytes independent of the codec.
CASES = [dict(port=dict(kind='task_name', pid=200), body_hex=wire) for wire in (
    '0000000001000000170000005d000000',
    '00000000010000001700000023000000',
    '0000000001000000160000005d000000',
    '00000000010000001600000024000000',
    '00000000010000000100000008000000',
    '00000000010000000f00000008000000',
)]
SEED = 273405
B = 0x100000000
ABSENT = ('compressed', 'reusable')


def kernel(pid=200):
    return NS(guest_pid=pid, guest_ppid=1, guest_pgid=pid)


def complete():
    ledger = Ledger(page_events=True, purge_events=True)
    ledger.map(B, P, purge='volatile')
    ledger.map(B + P, P, kind='file', shared=True)
    ledger.map(B + 2 * P, P)
    for i in range(12):
        ledger.resident(B + i * U, i)
    for i in range(8, 12):
        ledger.release(B + i * U)
    ledger.totals(purgeable_volatile_pmap=P, purgeable_volatile_resident=P,
                  reusable=0, reusable_peak=P, compressed=P, compressed_peak=2 * P,
                  compressed_lifetime=4 * P, phys_footprint=2 * P)
    return ledger


class FakePager:
    def __init__(self, ledger):
        self.ledger = ledger
        self.budget = NS(used=0)
        self.cached = []

    def map(self, start, size, fail=False):
        self.budget.used += size
        if fail:
            self.budget.used -= size
            raise OSError('emulator map failed')
        self.cached.append((start, start + size - 1, 3))
        self.ledger.map(start, size)

    def page_in(self, start, first):
        for i in range(4):
            self.ledger.resident(start + i * U, first + i)


class LedgerTests(unittest.TestCase):
    def test_startup_failure_and_missing_data(self):
        ledger = Ledger()
        pager = FakePager(ledger)
        pager.map(B, 24 << 30)
        pager.cached.clear()
        with self.assertRaises(OSError):
            pager.map(0, P, fail=True)
        pager.page_in(B, 0)  # Only partial producer coverage.
        s = ledger.snapshot()
        self.assertEqual((s['virtual_size'], s['region_count']), (24 << 30, 1))
        for key in ('resident_size', 'resident_size_peak', 'phys_footprint',
                    'reusable', 'compressed', 'purgeable_volatile_virtual'):
            self.assertIsNone(s[key])
        ledger.invalidate()
        self.assertIsNone(ledger.snapshot()['virtual_size'])

    def test_subpages_fragments_and_peak(self):
        l = Ledger(page_events=True)
        pager = FakePager(l)
        pager.map(B, 3 * P)
        self.assertEqual(l.snapshot()['resident_size'], 0)
        pager.page_in(B, 1)
        l.protect(B + U, 2 * U, 1)
        self.assertEqual(l.snapshot()['region_count'], 3)
        l.protect(B + U, 2 * U, 3)
        self.assertEqual(l.snapshot()['region_count'], 1)
        l.unmap(B + U, 2 * U)
        s = l.snapshot()
        self.assertEqual((s['page_size'], s['resident_size'], s['resident_size_peak'],
                          s['region_count']), (P, 2 * U, P, 2))
        with self.assertRaises(ValueError):
            l.protect(B, P, 7)
        self.assertEqual(l.snapshot(), s)
        l.unmap(B, 3 * P)
        self.assertEqual(l.snapshot()['resident_size'], 0)
        self.assertEqual(l.snapshot()['resident_size_peak'], P)

    def test_aliases_independent_views_and_cow(self):
        l = Ledger(page_events=True)
        l.map(B, P, kind='file')
        l.map(B + P, P, kind='file', shared=True)
        l.alias(B + 2 * P, U, B + U)
        for addr in (B + P, B + U, B + 2 * P):
            l.resident(addr, 10)
        self.assertEqual(l.snapshot()['external'], U)
        with self.assertRaises(ValueError):
            l.dirty(B + U)
        l.dirty(B + 2 * P, cow_token=11)
        l.dirty(B + U)
        s = l.snapshot()
        self.assertEqual((s['resident_size'], s['private_footprint'], s['dirty']), (2 * U, U, U))
        l.unmap(B, P)
        self.assertEqual(l.snapshot()['resident_size'], 2 * U)
        l.release(B + P)
        self.assertEqual(l.snapshot()['external'], 0)
        l.unmap(B + 2 * P, U)
        self.assertEqual(l.snapshot()['resident_size'], 0)

    def test_purge_and_explicit_absence(self):
        l = Ledger(page_events=True, purge_events=True, absent=ABSENT)
        l.map(B, P, purge='nonvolatile')
        l.set_purgeable(B, 'volatile')
        l.alias(0, U, B)
        s = l.snapshot()
        self.assertEqual(s['purgeable_volatile_virtual'], P + U)
        self.assertIsNone(s['purgeable_volatile_resident'])
        self.assertEqual(s['compressed_lifetime'], 0)
        l.totals(purgeable_volatile_resident=0, purgeable_volatile_pmap=0)
        l.set_purgeable(0, 'nonvolatile')
        self.assertEqual(l.snapshot()['purgeable_volatile_virtual'], 0)
        with self.assertRaises(ValueError):
            l.totals(compressed=0)
        with self.assertRaises(ValueError):
            l.totals(purgeable_volatile_pmap=P)

    def test_fork_exec_continuity(self):
        l = complete()
        child = l.fork()
        self.assertEqual(child.snapshot()['resident_size_peak'], 2 * P)
        self.assertIsNone(child.snapshot()['phys_footprint'])
        child.dirty(B, cow_token=99)
        child.unmap(B + P, P)
        self.assertEqual(l.snapshot()['dirty'], 0)
        self.assertEqual(l.snapshot()['resident_size_peak'], 3 * P)
        self.assertEqual(child.snapshot()['resident_size'], P)
        child.exec_reset(page_events=True)
        self.assertEqual(child.snapshot()['resident_size_peak'], 0)
        self.assertEqual(child.snapshot()['virtual_size'], 0)
        l.invalidate(vm=False)
        self.assertIsNone(l.snapshot()['resident_size_peak'])
        self.assertEqual(l.snapshot()['virtual_size'], 3 * P)

    def test_event_validation(self):
        l = complete()
        before = l.snapshot()
        for args in [(-U, U), (1, P), (B, P), (0, 0), (B, -1), (0, 1),
                     (1 << 64, U), (False, U), ((1 << 64) - U, 2 * U)]:
            with self.assertRaises(ValueError):
                l.map(*args)
        for fn, args in [(l.protect, (B, U, 8)), (l.resident, (0, 3)),
                         (l.resident, (B, True)), (l.alias, (0, 2 * P, B)),
                         (l.set_purgeable, (B + P, 'volatile')), (l.dirty, (B + 2 * P,))]:
            with self.assertRaises(ValueError):
                fn(*args)
        for kwargs in [dict(compressed_peak=P), dict(phys_footprint=-1),
                       dict(internal=0), dict(reusable=True)]:
            with self.assertRaises(ValueError):
                l.totals(**kwargs)
        self.assertEqual(l.snapshot(), before)

    def test_random_intervals(self):
        rng = random.Random(SEED)
        l = Ledger(page_events=True)
        # Independent finite grid. Each cell stores allocation, protection, frame.
        cells = [None] * 128
        peak = 0
        for step in range(5000):
            a = rng.randrange(len(cells))
            b = min(len(cells), a + rng.randrange(1, 13))
            start, size = B + a * U, (b - a) * U
            prot, op = rng.randrange(8), rng.randrange(6)
            if op < 2 and not any(cells[a:b]):
                l.map(start, size, prot)
                for i in range(a, b):
                    cells[i] = [step, prot, None]
            elif op == 2:
                l.unmap(start, size)
                cells[a:b] = [None] * (b - a)
            elif op == 3 and all(cells[a:b]):
                l.protect(start, size, prot)
                for c in cells[a:b]:
                    c[1] = prot
            elif cells[a]:
                if op == 4:
                    l.release(start)
                    cells[a][2] = None
                else:
                    frame = rng.randrange(24)
                    l.resident(start, frame)
                    cells[a][2] = frame
            physical = {c[2] for c in cells if c and c[2] is not None}
            peak = max(peak, len(physical))
            regions = sum(1 for i, c in enumerate(cells) if c and
                          (not i or not cells[i-1] or c[:2] != cells[i-1][:2]))
            s = validate(l.snapshot())
            self.assertEqual((s['virtual_size'], s['region_count'], s['resident_size'],
                              s['resident_size_peak']),
                             (sum(bool(c) for c in cells) * U, regions,
                              len(physical) * U, peak * U), step)


# Hand-written little-endian bytes. No production format, packer or count constants.
BAD = bytes.fromhex('0000000001000000 04000000')
NO = bytes.fromhex('0000000001000000 2e000000')
OK36 = bytes.fromhex('0000000001000000 00000000 24000000')
OK38 = bytes.fromhex('0000000001000000 00000000 26000000')
PREFIX = bytes.fromhex("""
    00c0000000000000 03000000 00400000
    0080000000000000 00c0000000000000
    0000000000000000 0000000000000000
    0040000000000000 0080000000000000
    0040000000000000 0040000000000000
    0000000000000000 0040000000000000
""")
VOL = bytes.fromhex('0040000000000000 0040000000000000 0040000000000000')
TAIL = bytes.fromhex('0040000000000000 0080000000000000 0000010000000000')
FOOT = bytes.fromhex('0080000000000000')


class WireTests(unittest.TestCase):
    def setUp(self):
        self.k = kernel(100)
        self.s = complete().snapshot()
        self.k.task_metrics_store = NS(read=lambda pid, binding: self.s if pid == 200 else None)
        self.port = dict(CASES[0]['port'], metrics_binding=('fixture',))
        self.body = bytes.fromhex(CASES[0]['body_hex'])

    def rpc(self, body, port=None, message=3405):
        return try_task_info(self.k, self.port if port is None else port, message, body)

    def test_all_supplied_cases(self):
        for case, expected in zip(CASES, [OK38 + PREFIX + VOL + TAIL + FOOT, BAD,
                                          OK38 + PREFIX + bytes(24) + TAIL + FOOT,
                                          OK36 + PREFIX + bytes(24) + TAIL, None, None], strict=True):
            result = self.rpc(bytes.fromhex(case['body_hex']))
            self.assertEqual(result, None if expected is None else (False, expected))

    def test_capacity_boundaries(self):
        for count in (0, 1, 35, 36, 37, 38, 39, 42, 84, 86, 87, 89, 93, 94, 0xffffffff):
            expected = BAD if count < 36 else (OK36 + PREFIX + VOL + TAIL if count < 38
                                              else OK38 + PREFIX + VOL + TAIL + FOOT)
            self.assertEqual(self.rpc(self.body[:12] + count.to_bytes(4, 'little'),
                                      dict(self.port, kind='task')), (False, expected))

    def test_unrelated_and_malformed(self):
        for flavor in (1, 3, 15, 17, 18, 28):
            self.assertIsNone(self.rpc(self.body[:8] + bytes([flavor]) + self.body[9:]))
        self.assertIsNone(self.rpc(self.body, message=4817))
        self.assertIsNone(self.rpc(self.body, dict(kind='thread')))
        self.assertIsNone(self.rpc(self.body[:11]))
        for body in [self.body[:12], self.body[:-1], self.body + b'x', bytes(8) + self.body[8:]]:
            self.assertEqual(self.rpc(body), (False, BAD))
        for port in [dict(kind='task'), dict(self.port, pid=True), dict(self.port, pid=300),
                     dict(self.port, metrics_binding=None)]:
            self.assertEqual(self.rpc(self.body, port), (False, NO))

    def test_no_fabricated_measurements(self):
        for key in self.s.keys() - {'dirty', 'private_footprint'}:
            with patch.dict(self.s, {key: None}):
                self.assertEqual(self.rpc(self.body), (False, NO), key)
        self.s['purgeable_volatile_resident'] = None
        self.assertEqual(self.rpc(bytes.fromhex(CASES[2]['body_hex'])),
                         (False, OK38 + PREFIX + bytes(24) + TAIL + FOOT))
        l = Ledger()
        FakePager(l).map(B, 24 << 30)
        self.s = l.snapshot()
        self.assertEqual(self.rpc(self.body), (False, NO))

    def test_large_size_and_invalid_values(self):
        self.s['virtual_size'] = 1 << 40
        self.assertEqual(self.rpc(self.body)[1][16:24], bytes.fromhex('0000000000010000'))
        for key, v in [('region_count', 1 << 31), ('resident_size', 0), ('page_size', U),
                       ('compressed', -1), ('compressed_peak', 1.0), ('internal', True),
                       ('external_peak', 0), ('phys_footprint', 1 << 64), ('device', 1)]:
            with patch.dict(self.s, {key: v}):
                self.assertEqual(self.rpc(self.body), (False, NO))


def child_writer(pipe):
    k = kernel()
    registry.register_task(k)
    store = ipc.Store(k)
    pipe.send(store.publish(complete()))
    if pipe.recv() == 'rotate':
        # One live registration, alternating a complete and a partial packet.
        stamp = time.monotonic_ns()
        store.clock = lambda: stamp
        pipe.send(stamp)
        pipe.recv()
        for i in range(40):
            stamp += ipc.INTERVAL
            if not store.publish(complete() if i % 2 else Ledger()):
                raise RuntimeError('publication failed')
        pipe.send(stamp)
        pipe.recv()
    # Leave stale files behind to exercise exit handling.


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'LUMENWING_PROC_REGISTRY': str(self.root)}))
        self.k = kernel()
        self.now = 5_000_000_000
        self.store = ipc.Store(self.k, lambda: self.now)
        self.real = registry.host_identity(os.getpid())
        if not self.real:
            self.enterContext(patch.object(registry, 'host_identity',
                return_value=('22222222-2222-2222-2222-222222222222', 15)))
        self.assertFalse(self.store.publish(complete()))
        self.now += ipc.INTERVAL
        registry.register_task(self.k)
        self.binding = self.store.bind(200)
        self.assertIsNotNone(self.binding)
        self.task = self.root / '.guest-tasks' / f'{os.getpid()}.json'
        self.path = self.root / ipc.DIR / self.task.name
        self.ledger = complete()
        self.assertTrue(self.store.publish(self.ledger))

    def read(self):
        return self.store.read(200, self.binding)

    def test_heartbeat_stale_and_withdraw(self):
        self.assertEqual(self.read(), self.ledger.snapshot())
        self.now -= 1
        self.assertIsNone(self.read())
        self.now += 1
        original = self.path.stat().st_ino
        self.now += ipc.INTERVAL
        self.assertFalse(self.store.publish(self.ledger))
        self.assertEqual(self.path.stat().st_ino, original)
        self.now += ipc.HEARTBEAT - ipc.INTERVAL
        self.assertTrue(self.store.publish(self.ledger))
        self.assertNotEqual(self.path.stat().st_ino, original)
        self.now += ipc.TTL
        self.assertIsNotNone(self.read())
        self.now += 1
        self.assertIsNone(self.read())
        self.assertTrue(self.store.withdraw())
        self.assertIsNone(self.read())

    def test_rate_limit_and_changed_measurements(self):
        self.ledger.unmap(B, P)
        with patch.object(ipc, '_root', side_effect=AssertionError('disk access')):
            for _ in range(200):
                self.assertFalse(self.store.publish(self.ledger))
        self.now += ipc.INTERVAL
        self.assertTrue(self.store.publish(self.ledger))
        self.assertIsNone(self.read()['phys_footprint'])

    def test_corrupt_torn_duplicate_and_wrong_schema(self):
        raw = self.path.read_bytes()
        for data in (b'', b'{', raw[:-1], b'[]', b'\xff', b'x' * 4097,
                     b'{"version":1,' + raw[1:], raw.replace(b'"dirty":0', b'"dirty":1')):
            self.path.write_bytes(data)
            self.assertIsNone(self.read())
        for key, value in [('version', 2), ('binding', []), ('time_ns', True),
                           ('sample', {}), ('time_ns', -1), ('sample', dict(self.ledger.snapshot(),
                                                                            resident_size=-1))]:
            packet = json.loads(raw)
            del packet['sha256']
            packet[key] = value
            packet['sha256'] = hashlib.sha256(ipc._encode(packet)).hexdigest()
            self.path.write_text(json.dumps(packet))
            self.assertIsNone(self.read())

    def test_symlinks_permissions_and_types(self):
        backup = self.root / 'copy'
        self.path.rename(backup)
        self.path.symlink_to(backup)
        self.assertIsNone(self.read())
        self.now += ipc.HEARTBEAT
        self.assertFalse(self.store.publish(self.ledger))
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertIsNone(self.read())
        self.path.unlink()
        backup.rename(self.path)
        self.path.chmod(0o644)
        self.assertIsNone(self.read())
        self.path.chmod(0o600)
        self.assertIsNotNone(self.read())
        self.task.chmod(0o666)
        self.assertIsNone(self.read())
        self.task.chmod(0o600)
        with patch.object(os, 'geteuid', return_value=os.geteuid() + 1):
            self.assertIsNone(self.read())
        for path in [self.task, self.task.parent, self.path.parent]:
            path.rename(backup)
            path.symlink_to(backup)
            self.assertIsNone(self.read())
            path.unlink()
            backup.rename(path)
        link = self.root / 'link'
        link.symlink_to(self.root)
        with patch.dict(os.environ, {'LUMENWING_PROC_REGISTRY': str(link)}):
            self.assertIsNone(self.store.bind(200))

    def test_registry_schema_and_binding_reuse(self):
        row = json.loads(self.task.read_text())
        for field, value in [('host_pid', 0), ('version', True), ('guest_pid', 200.0),
                             ('identity', ['wrong', 2]), ('uid', os.getuid() + 1),
                             ('parent', -1), ('group', 2**32)]:
            self.task.write_text(json.dumps(dict(row, **{field: value})))
            self.assertIsNone(self.store.bind(200))
        self.task.write_bytes(b'x' * 4097)
        self.assertIsNone(self.store.bind(200))
        registry.register_task(self.k)
        self.assertIsNone(self.read())
        self.assertIsNone(self.store.read(200, self.store.bind(200)))  # old snapshot
        self.now += ipc.HEARTBEAT
        self.assertTrue(self.store.publish(self.ledger))
        self.assertIsNone(self.read())
        self.assertIsNotNone(self.store.read(200, self.store.bind(200)))

    def test_pid_change_between_checks(self):
        birth = tuple(self.binding[2:4])
        with patch.object(registry, 'host_identity', side_effect=[birth, (birth[0], birth[1] + 1)]):
            self.assertIsNone(self.read())
        with patch.object(registry, 'host_identity', return_value=None):
            self.assertIsNone(self.read())
        self.task.unlink()
        self.assertIsNone(self.read())

    def test_duplicate_live_guests_and_bounds(self):
        row = json.loads(self.task.read_text())
        other = os.getpid() + 1
        extra = self.task.with_name(f'{other}.json')
        extra.write_text(json.dumps(dict(row, host_pid=other)))
        with patch.object(registry, 'host_identity', return_value=tuple(row['identity'])):
            self.assertIsNone(self.store.bind(200))
            self.assertIsNone(self.read())
        with patch.object(ipc, 'LIMIT', 1):
            self.assertIsNone(self.store.bind(200))
            extra.unlink()
            self.now += ipc.HEARTBEAT
            self.assertFalse(self.store.publish(self.ledger))

    def test_failed_rename_keeps_previous_packet(self):
        self.now += ipc.HEARTBEAT
        with patch.object(os, 'replace', side_effect=OSError('no space')):
            self.assertFalse(self.store.publish(Ledger()))
        self.assertEqual(self.read(), self.ledger.snapshot())
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def _spawn(self):
        if not self.real:
            self.skipTest('requires Linux birth identities')
        self.store.withdraw()
        self.task.unlink()
        ctx = multiprocessing.get_context('spawn')
        parent, child = ctx.Pipe()
        p = ctx.Process(target=child_writer, args=(child,))
        p.start()
        child.close()

        def cleanup():
            parent.close()
            if p.is_alive():
                p.terminate()
                p.join()
            p.close()
        self.addCleanup(cleanup)
        self.assertTrue(parent.poll(10) and parent.recv())
        return parent, p

    def test_spawned_target_and_exit(self):
        parent, p = self._spawn()
        k = kernel(100)
        k.task_metrics_store = ipc.Store(k)
        port = dict(CASES[0]['port'], metrics_binding=k.task_metrics_store.bind(200))
        body = bytes.fromhex(CASES[0]['body_hex'])
        self.assertEqual(try_task_info(k, port, 3405, body), (False, OK38 + PREFIX + VOL + TAIL + FOOT))
        parent.send('exit')
        p.join(10)
        self.assertEqual(p.exitcode, 0)
        self.assertEqual(try_task_info(k, port, 3405, body), (False, NO))

    def test_atomic_rotation(self):
        parent, p = self._spawn()
        parent.send('rotate')
        self.assertTrue(parent.poll(10))
        stamp = parent.recv()
        reader = ipc.Store(kernel(100), lambda: stamp)
        binding = reader.bind(200)
        full, partial = complete().snapshot(), Ledger().snapshot()
        self.assertEqual(reader.read(200, binding), full)
        parent.send('start')
        for i in range(80):
            stamp += ipc.INTERVAL // 2
            # Racing a replacement or simulated clock skew may refuse a read.
            self.assertIn(reader.read(200, binding), (full, partial, None))
        self.assertTrue(parent.poll(10))
        stamp = parent.recv()
        self.assertEqual(reader.read(200, binding), full)
        parent.send('exit')
        p.join(10)
        self.assertEqual(p.exitcode, 0)


def bench():
    order = list(range(10_000))
    random.Random(SEED).shuffle(order)

    def populate():
        ledger = Ledger()
        for i in order:
            ledger.map(B + 2 * i * P, P)
        assert ledger.snapshot()['region_count'] == len(order)
        return ledger

    base = populate()

    def churn():
        for _ in range(20_000):
            base.map(B + 9999 * P, P)
            base.unmap(B + 9999 * P, P)
        assert base.snapshot()['region_count'] == len(order)

    def idle():
        for _ in range(100_000):
            base.snapshot()

    def measure(name, fn):
        times = []
        for _ in range(3):
            gc.collect()
            start = time.perf_counter_ns()
            fn()
            times.append((time.perf_counter_ns() - start) / 1e6)
        gc.collect()
        tracemalloc.start()
        fn()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(f'{name}: {median(times):.2f} ms, {peak / 1024:.2f} KiB peak', flush=True)

    print(f'seed={SEED}, median of 3, separate tracemalloc run')
    measure('10000 disjoint maps', populate)
    measure('20000 middle map/unmap pairs', churn)
    measure('100000 idle ledger samples', idle)
    if registry.host_identity(os.getpid()):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'LUMENWING_PROC_REGISTRY': tmp}):
            k = kernel()
            registry.register_task(k)
            store = ipc.Store(k, lambda: 5_000_000_000)
            binding = store.bind(200)
            if not store.publish(base):
                raise RuntimeError('benchmark publication failed')

            def read():
                for _ in range(500):
                    if store.read(200, binding) is None:
                        raise RuntimeError('benchmark read failed')

            measure('500 validated IPC reads', read)
    else:
        print('IPC timing unavailable without Linux birth identities')


if __name__ == '__main__':
    if sys.argv[1:] == ['--bench']:
        bench()
    else:
        unittest.main()
