"""The guest walk over the cache's class and protocol tables must show a block exactly what the normal bridge shows it."""
import os
import pathlib
import random
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM
from unicorn import arm64_const as r
import arm64_objc_dyld
import arm64_objc_walk as walk
from arm64_cache_bridge import CacheBridge
from arm64_callbacks import Callbacks, Sequence

CACHE = pathlib.Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
BASE = 0x180000000
OBJECTS, HEADERS, STRIDE, IMAGES = BASE + 0x1000, BASE + 0x8000, 16, 64
ENTRY, BACK, SEEN, NESTED, BLOCKS, NAMES, STACK = 0x10000, 0x12000, 0x13000, 0x14000, 0x15000, 0x20000, 0x40000
CLASSES = '__dyld_for_each_objc_class'
X = [getattr(r, f'UC_ARM64_REG_X{i}') for i in range(31)]
KEPT = X[19:30] + [r.UC_ARM64_REG_SP] + [getattr(r, f'UC_ARM64_REG_D{i}') for i in range(8, 16)]  # what a C function must preserve


def table_for(names):
    """A real ObjectHashTable over `names` {name: [(object offset, image index)]}: only the name hash is replaced by a list position."""
    keys = list(names); objects = []; duplicates = []
    for key in keys:
        rows = names[key]
        if len(rows) == 1: objects.append(rows[0][0] << 1 | rows[0][1] << 48)
        else:
            objects.append(1 | len(duplicates) << 1 | len(rows) << 48)
            duplicates += [offset << 1 | index << 48 for offset, index in rows]
    data = struct.pack(f'<{len(objects)}QI{len(duplicates)}Q', *objects, len(duplicates), *duplicates)
    table = object.__new__(arm64_objc_dyld.ObjectHashTable)
    table.read = lambda address, size: data[address - OBJECTS:address - OBJECTS + size]
    table.cache_base = BASE; table.capacity = len(objects); table.objects_address = OBJECTS
    table.duplicate_count = len(duplicates); table.duplicates_address = OBJECTS + 8 * len(objects) + 4
    table.try_get_index = lambda name: keys.index(name) if name in keys else None
    return table, data


class World:
    """A CPU with the real CacheBridge and Callbacks, and a loop that answers after each stop as arm64_runner does."""
    def __init__(self, names, switch='1', names_mapped=True, **machine_attributes):
        self.machine = machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        for name, value in machine_attributes.items(): setattr(machine, name, value)
        machine.mem_map(0x10000, 0x8000); machine.mem_map(STACK, 0x10000); machine.mem_map(BASE, 0x10000)
        machine.mem_write(ENTRY, struct.pack('<2I', 0xd2800fe0, 0xd65f03c0))  # mov x0, #127; ret: must never be what answers
        machine.mem_write(SEEN, struct.pack('<I', 0xd65f03c0))
        self.table, data = table_for(names); machine.mem_write(OBJECTS, data)
        machine.mem_write(HEADERS, struct.pack('<II', IMAGES, STRIDE))
        self.where = {name: NAMES + 0x100 * i for i, name in enumerate([*names, b'absent'])}
        self.names_mapped = False
        bridge = self.bridge = object.__new__(CacheBridge)
        machine.mem_map(bridge.CODE, bridge.CODE_SIZE); machine.mem_map(bridge.DATA, 0x10000)
        bridge.machine = machine; bridge.next_data = bridge.DATA; bridge.resolvers = {}; bridge.loader = None
        bridge.cache = SimpleNamespace(base=BASE, read=self.table.read, objc_tables=dict(classes=1, protocols=1, headerInfoRW=HEADERS))
        bridge.pager = SimpleNamespace(ensure=self.ensure)
        bridge.calls = {ENTRY: CLASSES}
        bridge.callbacks = Callbacks(bridge, bridge.CODE + bridge.CODE_SIZE - 4096)
        self.block = BLOCKS; machine.mem_write(BLOCKS, struct.pack('<QIIQQ', 0, 0x50000000, 0, SEEN, 0))
        self.seen = []; self.stops = 0; self.act = lambda world, count, stop: None
        if names_mapped: self.ensure(NAMES, 1)
        with patch.object(arm64_objc_dyld, 'ObjectHashTable', lambda *a: self.table), \
                patch.dict(os.environ, LUMENWING_NATIVE_OBJC_WALK=switch, LUMENWING_SIM_ROOT=''):
            self.installed = walk.install(bridge, self.intercept)
        if not self.installed: machine.hook_add(UC_HOOK_CODE, self.intercept, begin=ENTRY, end=ENTRY)
        machine.hook_add(UC_HOOK_CODE, self.intercept, begin=bridge.CODE, end=bridge.CODE + bridge.CODE_SIZE - 1)
        machine.hook_add(UC_HOOK_CODE, self.called, begin=SEEN, end=SEEN)

    def ensure(self, address, size):
        if not self.names_mapped and NAMES <= address < NAMES + 0x10000:
            self.names_mapped = True; self.machine.mem_map(NAMES, 0x10000)
            for name, place in self.where.items(): self.machine.mem_write(place, name + b'\0')

    def mark(self, index, bit):
        self.machine.mem_write(HEADERS + 8 + index * STRIDE, struct.pack('<Q', 0xabcde0 | bit))  # other bits must not count as loaded

    def intercept(self, uc, address, size, user):
        self.stops += 1; self.stopped = address; uc.emu_stop()

    def called(self, uc, address, size, user):
        """The block's body. It may use every register a C function may use."""
        block, found, loaded, stop = (uc.reg_read(register) for register in X[:4])
        self.seen.append((block, found, loaded, uc.mem_read(stop, 1)[0]))
        self.act(self, len(self.seen), stop)
        for register in X[:18]: uc.reg_write(register, 0xdeadbeef00000000)

    def ask(self, name, values=()):
        machine = self.machine; bridge = self.bridge; self.seen = []; self.stops = 0
        for register, value in zip(KEPT, values): machine.reg_write(register, value)
        machine.reg_write(r.UC_ARM64_REG_SP, STACK + 0x8000)
        machine.reg_write(X[0], self.where[name]); machine.reg_write(X[1], self.block); machine.reg_write(X[30], BACK)
        before = [machine.reg_read(register) for register in KEPT]; place = ENTRY
        with patch.object(arm64_objc_dyld, 'ObjectHashTable', lambda *a: self.table):
            for _ in range(100000):
                self.stopped = None
                machine.emu_start(place, BACK)
                if self.stopped is None: break  # it ran to BACK
                if not bridge.callbacks.handle(self.stopped):
                    a, b, c = (machine.reg_read(register) for register in X[:3]); self.question = (a, b)
                    value = bridge.invoke(bridge.calls[self.stopped], a, b, c, {}); back = machine.reg_read(X[30])
                    if isinstance(value, Sequence): bridge.callbacks.schedule(value, back)
                    else: machine.reg_write(X[0], value); machine.reg_write(r.UC_ARM64_REG_PC, back)
                place = machine.reg_read(r.UC_ARM64_REG_PC)
                if place == BACK: break
            else: raise AssertionError('The walk did not end')
        return list(self.seen), machine.reg_read(X[0]), before == [machine.reg_read(register) for register in KEPT]


class ObjCWalkTests(unittest.TestCase):
    def test_random_walks_match_the_bridge(self):
        rng = random.Random(1330)
        names = {f'Name{i}'.encode(): [(rng.randrange(8, 1 << 40, 8), rng.randrange(IMAGES)) for _ in range(rng.choice([1, 1, 2, 5, 40]))]
                 for i in range(24)}
        old, new = World(names, switch=''), World(names)
        self.assertEqual((old.installed, new.installed), (set(), {ENTRY}))
        for _ in range(400):
            bits = [rng.randrange(2) for _ in range(IMAGES)]
            name = rng.choice([*names, b'absent']); stop_at = rng.choice([0, 1, 2, 3, 30]); loads = rng.randrange(IMAGES)
            def act(world, count, stop):
                world.mark(loads, count & 1)  # the block itself loads and unloads an image
                if count == stop_at: world.machine.mem_write(stop, bytes([rng_stop]))
            rng_stop = rng.choice([1, 255])
            values = [rng.getrandbits(64) for _ in KEPT]; answers = []
            for world in (old, new):
                world.act = act
                for index, bit in enumerate(bits): world.mark(index, bit)
                answers.append(world.ask(name, values))
            self.assertEqual(answers[0], answers[1])
            self.assertEqual(answers[1][1:], (0, True))
            self.assertEqual(new.stops, 0)
        self.assertEqual(new.bridge.objc_walk.report()['fallbacks'], 0)

    def test_a_long_walk_needs_no_stop_and_shows_every_entry_in_order(self):
        rows = [(8 * i + 8, i % IMAGES) for i in range(300)]
        old, new = World({b'Common': rows}, switch=''), World({b'Common': rows})
        for world in (old, new):
            world.mark(5, 1)
            seen, _, kept = world.ask(b'Common')
            self.assertEqual(seen, [(BLOCKS, BASE + offset, int(index == 5), 0) for offset, index in rows])
            self.assertTrue(kept)
        self.assertEqual((old.stops, new.stops), (301, 0))
        report = new.bridge.objc_walk.report()
        self.assertEqual((report['walks'], report['offered'], report['absent']), (1, 300, 0))

    def test_nothing_is_shown_after_stop(self):
        world = World({b'Common': [(8 * i + 8, i) for i in range(9)]})
        world.act = lambda world, count, stop: world.machine.mem_write(stop, b'\1') if count == 4 else None
        self.assertEqual(len(world.ask(b'Common')[0]), 4)
        world.act = lambda world, count, stop: None
        self.assertEqual(len(world.ask(b'Common')[0]), 9)  # the next walk starts with stop clear

    def test_an_image_loaded_by_the_block_counts_for_the_next_entry(self):
        world = World({b'Common': [(8, 1), (16, 2), (24, 3)]})
        world.act = lambda world, count, stop: world.mark(count + 1, 1)
        self.assertEqual([loaded for _, _, loaded, _ in world.ask(b'Common')[0]], [0, 1, 1])

    def test_a_walk_inside_a_walk_has_its_own_stop(self):
        world = World({b'Outer': [(8, 1), (16, 2), (24, 3)], b'Inner': [(0x100, 4), (0x108, 5)]})
        # The outer block walks Inner with the recording block: stp; ldr x0, name; ldr x1, block; bl each; ldp; ret; literals
        code = struct.pack('<6I2Q', 0xa9bf7bfd, 0x580000a0, 0x580000c1, 0x94000000 | (ENTRY - NESTED - 12 >> 2) & 0x3ffffff,
                           0xa8c17bfd, 0xd65f03c0, world.where[b'Inner'], BLOCKS)
        world.machine.mem_write(NESTED, code)
        world.block = BLOCKS + 0x100
        world.machine.mem_write(world.block, struct.pack('<QIIQQ', 0, 0x50000000, 0, NESTED, 0))
        world.act = lambda world, count, stop: world.machine.mem_write(stop, b'\1')
        seen, _, kept = world.ask(b'Outer')
        self.assertEqual([found for _, found, _, _ in seen], [BASE + 0x100] * 3)  # each inner walk stopped; the outer one did not
        self.assertTrue(kept); self.assertEqual(world.stops, 0)

    def test_an_unmapped_name_goes_to_the_bridge_unchanged(self):
        world = World({b'Common': [(8, 1), (16, 2)]}, names_mapped=False)
        self.assertEqual([found for _, found, _, _ in world.ask(b'Common')[0]], [BASE + 8, BASE + 16])
        self.assertEqual(world.question, (world.where[b'Common'], BLOCKS))
        self.assertGreater(world.stops, 0)
        self.assertEqual(world.bridge.objc_walk.report()['fallbacks'], 1)
        self.assertEqual(len(world.ask(b'Common')[0]), 2)
        self.assertEqual(world.stops, 0)  # the bridge mapped the page, so the second question stops nothing

    def test_off_by_default_and_on_the_shared_backend(self):
        self.assertEqual(World({b'A': [(8, 1)]}, switch='').installed, set())
        self.assertEqual(World({b'A': [(8, 1)]}, macrun_shared_backend=True).installed, set())

    @unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
    def test_real_tables_decode_to_the_same_entries(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            for kind in ('classes', 'protocols'):
                table = arm64_objc_dyld.ObjectHashTable(cache.read, cache.objc_tables[kind], cache.base)
                self.assertIsNone(walk.entries(table, b'NoSuchNameInThisCacheAtAll'))
                for name in (b'NSObject', b'NSCopying', b'NSString', b'NSWindow', b'NSApplicationDelegate', b'OS_dispatch_queue'):
                    found = table.objects(name)
                    if not found: continue
                    address, count = walk.entries(table, name)
                    raw = struct.unpack(f'<{count}Q', cache.read(address, 8 * count))
                    self.assertEqual([(cache.base + (value >> 1 & (1 << 47) - 1), value >> 48) for value in raw], found)


if __name__ == '__main__': unittest.main()
