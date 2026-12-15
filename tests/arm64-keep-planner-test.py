"""Run directly for unittests, or pass --bench for synthetic comparisons."""
import ctypes
import gc
import os
from pathlib import Path
import random
from statistics import median
import sys
import time
import tracemalloc
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
from arm64_keep_prewarm import dense_plan, prewarm

P = 4096
G = 65536
BASE = 0x101000  # Deliberately not chunk aligned.
POLICY = 'LUMENWING_PREWARM_POLICY'
ENABLE = 'LUMENWING_DYNARMIC_KEEP_PREWARM'
KEEP = 'LUMENWING_DYNARMIC_KEEP'
MODULE = 'unicorn.unicorn_py3.unicorn'


def mapping(size, base=BASE, unit=None, protection=5):
    return NS(address=base, size=size, protection=protection,
              slide=NS(page_size=unit) if unit else None)


class Inventory:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, machine, output, count):
        self.calls.append((machine, output is None, count))
        if output is not None:
            for index, address in enumerate(self.pages):
                output[index] = address
        return len(self.pages)


def run(pager, pages, limit, policy='dense', *, query=None, flags=None):
    env = {ENABLE: '1', KEEP: '1'}
    if policy is not None:
        env[POLICY] = policy
    env.update(flags or {})
    lib = NS(uc_macrun_keep_pages=query or Inventory(pages))
    with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, {MODULE: NS(uclib=lib)}):
        return prewarm(NS(_uch=123), pager, limit)


class Pager:
    """Model Pager.ensure and map_fault charges, without a decoder or guest."""
    def __init__(self, *mappings, chunk=G, used=0, remaining=16 << 20):
        self.mappings = mappings
        self.cache = NS(mapping=self.lookup)
        self.map_chunk = chunk
        self.budget = NS(used=used, limit=used + remaining)
        self.detached = []
        self.pages = {}
        self.calls = []
        self.whole_views = []

    def lookup(self, address):
        for m in self.mappings:
            if m.address <= address < m.address + m.size:
                return m
        raise ValueError('no mapping')

    def fault_range(self, address):
        m = self.lookup(address)
        unit = m.slide.page_size if m.slide else P
        index = (address - m.address) // unit
        if m.address + index * unit in self.pages or (self.whole_views and not m.slide):
            return None
        chunk = self.map_chunk if m.size >= G else unit
        low = m.address + index * unit // chunk * chunk
        high = min(low + chunk, m.address + m.size)
        for first, last in self.detached:
            if first <= address < last:
                return None
            if last <= address:
                low = max(low, last)
            elif first > address:
                high = min(high, first)
        return range(low, high, unit)

    def ensure(self, address, size):
        if size != 1 or not self.lookup(address).protection & 4:
            raise AssertionError('invalid request')
        self.calls.append(address)
        region = self.fault_range(address)
        if region is not None:
            self.budget.used += region.stop - region.start
            if self.budget.used > self.budget.limit:
                raise AssertionError('budget exceeded')
            self.pages.update(dict.fromkeys(region, region.step))


class PlannerTests(unittest.TestCase):
    def test_probe_and_explicit_opt_in(self):
        pages = [BASE] + [BASE + G + i * P for i in range(16)]
        for policy in (None, '', 'DENSE', 'other', 'dense'):
            with self.subTest(policy=policy):
                pager = Pager(mapping(2 * G), remaining=G)
                result = run(pager, pages, G, policy)
                self.assertGreaterEqual(result.pop('seconds'), 0)
                self.assertEqual(result, dict(inherited_pages=17, requested_groups=1,
                                              mapped_bytes=G, limit_bytes=G))
                self.assertEqual(pager.calls, [BASE + G if policy == 'dense' else BASE])
                self.assertEqual(len(set(pages) & pager.pages.keys()), 16 if policy == 'dense' else 1)

    def test_default_preserves_group_order_and_first_representative(self):
        pages = [BASE + G + P, BASE + G, BASE + G, BASE, BASE + 2 * G]
        pager = Pager(mapping(2 * G + P))
        run(pager, pages, G + P, None)
        self.assertEqual(pager.calls, [pages[0], pages[-1]])

    def test_gates_and_missing_backend(self):
        query = Mock()
        self.assertIsNone(run(None, [], G, query=query, flags={ENABLE: '0', KEEP: '0'}))
        with self.assertRaisesRegex(ValueError, 'requires'):
            run(None, [], G, query=query, flags={KEEP: '0'})
        query.assert_not_called()
        with patch.dict(os.environ, {ENABLE: '1', KEEP: '1'}), \
                patch.dict(sys.modules, {MODULE: NS(uclib=NS())}):
            with self.assertRaisesRegex(ValueError, 'does not support'):
                prewarm(None, None)

    def test_query_abi_and_inventory_guards(self):
        for count in (0, 65536):
            query = Inventory([BASE] * count)
            result = run(Pager(mapping(G)), [], G, query=query)
            self.assertEqual(result['inherited_pages'], count)
            self.assertEqual(query.calls, [(123, True, 0), (123, False, count)])
            self.assertEqual(query.argtypes, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64),
                                              ctypes.c_uint64])
            self.assertIs(query.restype, ctypes.c_uint64)
        for counts, message in (([65537], 'bound'), ([2, 1], 'changed'), ([1, 2], 'changed')):
            with self.assertRaisesRegex(ValueError, message):
                run(None, [], G, query=Mock(side_effect=counts))

    def test_determinism_and_deduplication(self):
        a, b, c = BASE, BASE + G, BASE + 2 * G
        pages = [a + P] * 20 + [c + 3 * P, b + 5 * P, c + P, b + 2 * P]
        pager = Pager(mapping(3 * G))
        for order in (pages, reversed(pages), sorted(pages)):
            self.assertEqual(list(dense_plan(order, pager)),
                             [(b + 2 * P, G), (c + P, G), (a + P, G)])
        self.assertEqual(pager.calls, [])

    def test_density_and_greedy_counterexample(self):
        # The smaller tail wins on density but strands 11 pages of budget.
        pages = [BASE + i * P for i in range(11)] + [BASE + G + i * P for i in range(4)]
        for policy, hits in ((None, 11), ('dense', 4)):
            pager = Pager(mapping(G + 5 * P))
            run(pager, pages, G, policy)
            self.assertEqual(len(set(pages) & pager.pages.keys()), hits)

    def test_caps_skip_expensive_group_and_fit_tail(self):
        pages = [BASE + i * P for i in range(16)] + [BASE + G + P]
        for limit, remaining, expected in ((0, G, 0), (G, 0, 0), (G, 2 * P - 1, 0),
                                            (2 * P, G, 2 * P), (G, 2 * P, 2 * P),
                                            (G, 2 * G, G), (2 * G, G, G)):
            with self.subTest(limit=limit, remaining=remaining):
                pager = Pager(mapping(G + 2 * P), used=7 * P, remaining=remaining)
                result = run(pager, pages, limit)
                self.assertEqual(result['mapped_bytes'], expected)
                self.assertEqual(pager.budget.used, 7 * P + expected)
                self.assertEqual(pager.calls, [] if not expected else
                                 [BASE if expected == G else pages[-1]])

    def test_small_slide_and_large_chunk(self):
        a, b = BASE, BASE + 3 * G
        pager = Pager(mapping(8 * P, unit=4 * P), mapping(3 * G, b, 4 * P), chunk=2 * G)
        pages = [a, a + 7 * P, a + 6 * P, b + P, b + G, b + 2 * G + P]
        # Two different inherited addresses in a single 16 KiB slide page.
        self.assertEqual(list(dense_plan(pages, pager)),
                         [(a + 6 * P, 4 * P), (a, 4 * P), (b + P, 2 * G), (b + 2 * G + P, G)])
        run(pager, pages, 4 * P)
        self.assertEqual(pager.calls, [a + 6 * P])

    def test_small_mapping_and_partial_final_unit(self):
        pager = Pager(mapping(3 * P), mapping(G + P, BASE + G, 4 * P))
        pages = [BASE + 2 * G, BASE + 2 * P, BASE]
        result = run(pager, pages, 3 * P)
        self.assertEqual(pager.calls, sorted(pages))
        self.assertEqual(result['mapped_bytes'], 3 * P)

    def test_minimal_pager_and_lookup_errors(self):
        m = mapping(P)
        budget = NS(used=0, limit=P)
        pager = NS(cache=NS(mapping=lambda address: m), budget=budget, ensure=Mock())
        run(pager, [BASE - P, BASE, BASE + P], P)
        pager.ensure.assert_called_once_with(BASE, 1)
        pager.cache.mapping = Mock(side_effect=OSError('cache read failed'))
        with self.assertRaisesRegex(OSError, 'cache read failed'):
            run(pager, [BASE], P)

    def test_missing_nonexec_whole_and_resident(self):
        a, b, c = BASE, BASE + G, BASE + 2 * G
        pager = Pager(mapping(G, a, protection=3), mapping(G, b), mapping(8 * P, c, 4 * P))
        pager.whole_views = [object()]
        pager.pages[c] = 4 * P
        run(pager, [a - P, a, b, c + P, c + 5 * P, c + G], 4 * G)
        self.assertEqual(pager.calls, [c + 5 * P])

    def test_resident_unit_does_not_discount_fault_charge(self):
        pager = Pager(mapping(G))
        pager.pages[BASE] = P
        pages = [BASE, BASE + P]
        self.assertEqual(list(dense_plan(pages, pager)), [(BASE + P, G)])
        run(pager, pages, G - P)
        self.assertEqual(pager.calls, [])

    def test_detached_splits_with_overlaps_and_boundary_addresses(self):
        pager = Pager(mapping(G))
        pager.detached = [(BASE + i * P, BASE + j * P) for i, j in [(9, 12), (3, 6), (2, 4)]]
        pages = [BASE + i * P for i in (1, 2, 4, 6, 7, 9, 11, 12)]
        run(pager, pages, 5 * P)
        self.assertEqual(pager.calls, [BASE + 6 * P, BASE + P])
        self.assertEqual(pager.budget.used, 5 * P)

    def test_cut_through_slide_unit(self):
        pager = Pager(mapping(G, unit=4 * P))
        pager.detached = [(BASE + P, BASE + 4 * P)]
        run(pager, [BASE, BASE + P, BASE + 5 * P], G)
        self.assertEqual(pager.calls, [BASE + 5 * P])

    def test_actual_charge_and_ensure_errors(self):
        pager = Pager(mapping(3 * G), used=P, remaining=G)
        pages = [BASE, BASE + G, BASE + 2 * G]

        def partial(address, size):
            if address != BASE:
                pager.budget.used += P

        pager.ensure = Mock(side_effect=partial)
        result = run(pager, pages, G)
        self.assertEqual(result['requested_groups'], 2)
        self.assertEqual(result['mapped_bytes'], P)
        pager = Pager(mapping(3 * G))
        pager.ensure = Mock(side_effect=ValueError('decoder failed'))
        with self.assertRaisesRegex(ValueError, 'decoder failed'):
            run(pager, pages, 2 * G)

    def test_seeded_safety(self):
        rng = random.Random(73911)
        for trial in range(150):
            unit = rng.choice([P, 4 * P])
            chunk = rng.choice([G, 2 * G, 16 * G])
            size = rng.randint(1, 100) * unit
            pager = Pager(mapping(size, unit=unit), mapping(G, BASE + size, protection=3),
                          chunk=chunk, used=3 * P, remaining=rng.randrange(100) * P)
            for _ in range(rng.randrange(6)):
                first = BASE + rng.randrange(size // unit) * unit
                pager.detached.append((first, first + rng.randint(1, 6) * unit))
            pages = [BASE + rng.randrange(-2, size // P + 20) * P for _ in range(200)]
            if trial % 2:
                region = pager.fault_range(BASE)
                if region:
                    pager.pages.update(dict.fromkeys(region, unit))
            limit = rng.randrange(100) * P
            before = pager.budget.used
            # Compute true charges independently, using the per-fault loop.
            costs = {}
            for address in set(pages):
                if BASE <= address < BASE + size:
                    region = pager.fault_range(address)
                    if region:
                        costs[address] = region
            with self.subTest(trial=trial):
                plan = list(dense_plan(pages, pager))
                self.assertEqual({costs[a] for a, _ in plan}, set(costs.values()))
                self.assertEqual(len(plan), len(set(costs.values())))
                for address, span in plan:
                    self.assertEqual(span, costs[address].stop - costs[address].start)
                result = run(pager, pages, limit)
                self.assertLessEqual(pager.budget.used, min(before + limit, pager.budget.limit))
                self.assertEqual(result['mapped_bytes'], pager.budget.used - before)
                self.assertEqual(result['requested_groups'], len(pager.calls))
                self.assertEqual(len(pager.calls), len({costs[a] for a in pager.calls}))
                spare = min(before + limit, pager.budget.limit) - pager.budget.used
                for address in costs:
                    region = pager.fault_range(address)
                    if region:
                        self.assertGreater(region.stop - region.start, spare)


def benchmark():
    """Measure the entire call, excluding fixture setup and coverage counting."""
    n = 65536
    limit = 16 << 20
    print('layout policy covered groups bytes median_cpu_ms peak_MiB')
    for layout, sparse in [('sparse', n), ('dense', 0), ('mixed', n // 2)]:
        pages = [BASE + i * G for i in range(sparse)]
        pages.extend(BASE + sparse * G + i * P for i in range(n - sparse))
        m = mapping(sparse * G + (n - sparse) * P)
        for policy in ('default', 'dense'):
            env = {ENABLE: '1', KEEP: '1'}
            if policy == 'dense':
                env[POLICY] = policy
            machine = NS(_uch=123)
            lib = NS(uc_macrun_keep_pages=Inventory(pages))
            times = []
            with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, {MODULE: NS(uclib=lib)}):
                for _ in range(5):
                    pager = Pager(m, remaining=limit)
                    gc.collect()
                    start = time.process_time()
                    prewarm(machine, pager, limit)
                    times.append(time.process_time() - start)
                pager = Pager(m, remaining=limit)
                gc.collect()
                tracemalloc.start()
                result = prewarm(machine, pager, limit)
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
            print(layout, policy, len(set(pages).intersection(pager.pages)),
                  result['requested_groups'], result['mapped_bytes'],
                  f'{median(times) * 1000:.2f}', f'{peak / (1 << 20):.2f}', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--bench']:
        benchmark()
    else:
        unittest.main()
