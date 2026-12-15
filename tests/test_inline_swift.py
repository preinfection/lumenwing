"""A Swift conformance answer given inside the CPU hook must equal the normal bridge's, and change no other register."""
import os
import pathlib
import random
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn import arm64_const as r
import arm64_inline_swift as inline
from arm64_cache_bridge import CacheBridge

BASE, SIZE = 0x180000000, 0x100000
HEADERS, STRIDE, IMAGES = BASE + 0x8000, 16, 64
ENTRY, LOOP, BACK = 0x10000, 0x11000, 0x12000
QUADS = [getattr(r, f'UC_ARM64_REG_Q{i}') for i in range(32)]
REGISTERS = [getattr(r, f'UC_ARM64_REG_X{i}') for i in range(31)] + [r.UC_ARM64_REG_SP, r.UC_ARM64_REG_NZCV] + QUADS


class Table:
    def __init__(self, entries): self.entries = entries; self.calls = 0
    def find_conformances(self, key, protocol):
        self.calls += 1
        return list(self.entries.get((key, protocol), ()))


class World:
    """The real CacheBridge.swift_api over small tables, with the headers paged in on demand and a runner-like stop."""
    def __init__(self, types, metadata=None, switch='1'):
        self.machine = machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        machine.mem_map(ENTRY, 0x4000)
        machine.mem_write(ENTRY, struct.pack('<2I', 0xd2800fe0, 0xd65f03c0))  # mov x0,#127; ret: must never be what answers
        self.types, self.metadata = Table(types), Table(metadata or {})
        swift = SimpleNamespace(version=1, data=0, types=self.types, metadata=self.metadata, foreign=None)
        self.bridge = bridge = object.__new__(CacheBridge)
        bridge.machine = machine
        bridge.cache = SimpleNamespace(base=BASE, region_size=SIZE, objc_tables={'headerInfoRW': HEADERS}, swift_optimizations=lambda: swift)
        bridge.pager = SimpleNamespace(ensure=self.ensure)
        bridge.calls = {ENTRY: inline.NAME, bridge.CODE + 16: inline.NAME}
        self.mapped = False; self.bits = [0] * IMAGES; self.seen = []
        with patch.dict(os.environ, LUMENWING_SWIFT_INLINE=switch):
            self.installed = inline.install(bridge, self.intercept)

    def ensure(self, address, size):
        if self.mapped: return
        self.mapped = True
        self.machine.mem_map(HEADERS, 0x1000)
        self.machine.mem_write(HEADERS, struct.pack('<II', IMAGES, STRIDE))
        for index, bit in enumerate(self.bits): self.mark(index, bit)

    def mark(self, index, bit):
        self.bits[index] = bit
        # Other bits of the header must not count as "loaded".
        if self.mapped: self.machine.mem_write(HEADERS + 8 + index * STRIDE, struct.pack('<Q', 0xabcde0 | bit))

    def intercept(self, uc, address, size, user):
        self.seen.append([uc.reg_read(register) for register in REGISTERS])
        uc.emu_stop()

    def normal(self, *question):
        """What the unchanged bridge answers: (x0, x1)."""
        status = self.bridge.swift_api(inline.NAME, *question, {})
        return status, self.machine.reg_read(r.UC_ARM64_REG_X1)

    def ask(self, *question, values=None):
        values = list(values or [0] * len(REGISTERS))
        values[:3] = question; values[30] = BACK
        for register, value in zip(REGISTERS, values): self.machine.reg_write(register, value)
        stops = len(self.seen)
        self.machine.emu_start(ENTRY, BACK)
        if len(self.seen) != stops:  # Runner.run: the CPU has stopped, so the bridge answers here
            status, found = self.normal(*question)
            self.machine.reg_write(r.UC_ARM64_REG_X0, status)
            self.machine.reg_write(r.UC_ARM64_REG_PC, BACK)
        return values, [self.machine.reg_read(register) for register in REGISTERS]


class InlineSwiftTests(unittest.TestCase):
    def test_random_questions_match_the_bridge_in_every_register(self):
        rng = random.Random(6473)
        keys = [0x100 * i for i in range(1, 9)]; protocols = [0x4000 + 0x40 * i for i in range(4)]
        def entries():
            return {(key, protocol): [(rng.randrange(1, SIZE), rng.randrange(IMAGES)) for _ in range(rng.randrange(1, 4))]
                    for key in keys for protocol in protocols if rng.random() < .6}
        world = World(entries(), entries())
        self.assertEqual(world.installed, {ENTRY})
        pointers = [BASE + key for key in keys] + [0, 0x600000000010, BASE - 8, BASE + SIZE, BASE + 0x9990]
        world.normal(BASE + protocols[0], 0, BASE + keys[0]); world.bridge.read(HEADERS, 8)
        world.bridge.objc_image_loaded(0)  # the bridge has now read the header size once, as it has early in a real process
        found = 0
        for _ in range(1500):
            world.mark(rng.randrange(IMAGES), rng.randrange(2))
            question = (rng.choice([BASE + p for p in protocols] * 3 + [0, 0x600000000100]), rng.choice(pointers), rng.choice(pointers))
            expected = world.normal(*question)
            values = [rng.getrandbits(128 if register in QUADS else 64) for register in REGISTERS]
            values[32] = rng.randrange(16) << 28
            values, after = world.ask(*question, values=values)
            values[0], values[1] = expected
            self.assertEqual(after, values)
            self.assertEqual(world.machine.reg_read(r.UC_ARM64_REG_PC), BACK)
            found += expected[0] == 0
        self.assertGreater(found, 100)
        self.assertLess(found, 1400)
        report = world.bridge.inline_swift.report()
        self.assertEqual((world.seen, report['fallbacks']), ([], 0))
        self.assertGreater(report['hits'], report['lookups'])

    def test_loaded_bit_is_read_for_every_call(self):
        world = World({(0x100, 0x4000): [(0x111, 1), (0x222, 2)]}, {(0x200, 0x4000): [(0x333, 3)]})
        question = (BASE + 0x4000, BASE + 0x200, BASE + 0x100)
        world.bridge.objc_image_loaded(0)
        for bits, answer in [((0, 0, 0), None), ((0, 0, 1), 0x333), ((0, 1, 1), 0x222), ((1, 1, 1), 0x111), ((0, 0, 1), 0x333), ((0, 0, 0), None)]:
            for index, bit in enumerate(bits, 1): world.mark(index, bit)
            after = world.ask(*question)[1]
            self.assertEqual(after[:2], [0, BASE + answer] if answer else [2, 0])
        self.assertEqual(world.seen, [])
        self.assertEqual((world.types.calls, world.metadata.calls), (1, 1))

    def test_unread_headers_go_to_the_bridge_with_registers_unchanged(self):
        for size_known in (False, True):
            world = World({(0x100, 0x4000): [(0x111, 1)]})
            world.bits[1] = 1
            if size_known: world.bridge.objc_header_entry_size = STRIDE  # then only the unmapped page is missing
            values, after = world.ask(BASE + 0x4000, 0, BASE + 0x100, values=list(range(50, 81)) + [0x9000, 0] + [7] * 32)
            self.assertEqual(world.seen, [values])
            self.assertEqual(after[:2], [0, BASE + 0x111])
            self.assertEqual(world.bridge.inline_swift.report()['fallbacks'], 1)
            self.assertEqual(world.ask(BASE + 0x4000, 0, BASE + 0x100)[1][:2], [0, BASE + 0x111])
            self.assertEqual(len(world.seen), 1)  # the page is mapped now, so the second question needs no stop

    def test_a_failing_table_goes_to_the_bridge(self):
        world = World({(0x100, 0x4000): [(0x111, 1)]})
        good = world.types.find_conformances
        world.types.find_conformances = Mock(side_effect=[ValueError('unreadable'), good(0x100, 0x4000)])
        world.bits[1] = 1
        self.assertEqual(world.ask(BASE + 0x4000, 0, BASE + 0x100)[1][:2], [0, BASE + 0x111])
        self.assertEqual(len(world.seen), 1)
        self.assertEqual(world.bridge.inline_swift.known, {})  # a failure is never remembered

    def test_guest_loop_runs_on_without_one_stop(self):
        world = World({(0x100, 0x4000): [(0x111, 1)]})
        world.bridge.objc_image_loaded(0); world.mark(1, 1)
        # loop: mov x0,x20; mov x1,x21; mov x2,x22; bl ENTRY; add x23,x23,x1; subs x19,x19,#1; b.ne loop
        call = 0x94000000 | ((ENTRY - LOOP - 12) // 4 & 0x3ffffff)
        world.machine.mem_write(LOOP, struct.pack('<7I', 0xaa1403e0, 0xaa1503e1, 0xaa1603e2, call, 0x8b0102f7, 0xf1000673, 0x54000001 | (-6 & 0x7ffff) << 5))
        for number, value in ((19, 1000), (20, BASE + 0x4000), (21, 0), (22, BASE + 0x100), (23, 0)):
            world.machine.reg_write(getattr(r, f'UC_ARM64_REG_X{number}'), value)
        world.machine.emu_start(LOOP, LOOP + 28)
        self.assertEqual(world.machine.reg_read(r.UC_ARM64_REG_X23), 1000 * (BASE + 0x111))
        self.assertEqual(world.seen, [])
        self.assertEqual(world.bridge.inline_swift.report(), dict(hits=999, lookups=1, fallbacks=0, questions=1))

    def test_memory_is_bounded(self):
        world = World({})
        for heap in range(0x600000000000, 0x600000000000 + 64 * 100, 64): world.ask(BASE + 0x4000, heap, 0)
        self.assertEqual(world.bridge.inline_swift.report()['questions'], 1)  # all heap metadata is one question
        with patch.object(inline, 'LIMIT', 4):
            for descriptor in range(0x100, 0x1100, 0x100): world.ask(BASE + 0x4000, 0, BASE + descriptor)
        self.assertLessEqual(len(world.bridge.inline_swift.known), 4)

    def test_off_by_default_and_on_the_shared_backend(self):
        world = World({}, switch='0')
        self.assertEqual(world.installed, set())
        self.assertFalse(hasattr(world.bridge, 'inline_swift'))
        shared = SimpleNamespace(cache=world.bridge.cache, machine=SimpleNamespace(macrun_shared_backend=True), calls={ENTRY: inline.NAME})
        with patch.dict(os.environ, LUMENWING_SWIFT_INLINE='1'):
            self.assertEqual(inline.install(shared, None), set())


if __name__ == '__main__':
    unittest.main()
