"""VM boundaries, file tails, protection and budget for grouped lazy pages."""
import importlib.util,unittest
from pathlib import Path
from types import SimpleNamespace
spec=importlib.util.spec_from_file_location('experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
from arm64_memory import Budget,ImagePager
class MemoryTests(unittest.TestCase):
    def setUp(self): self.machine=runtime.Uc(runtime.UC_ARCH_ARM64,runtime.UC_MODE_ARM)
    def image(self):
        return SimpleNamespace(segments=[(0x100000,0x5000,0,0x4100,3),(0x105000,0x1000,0x5000,0x1000,5)],
            slide=0,data=b'A'*0x4100+bytes(0xf00)+b'B'*0x1000)
    def test_chunk_stops_at_segment_boundary_and_preserves_file_zerofill(self):
        pager=ImagePager(self.machine,Budget(0x10000)); pager.register(self.image())
        pager.ensure(0x104000,0x1000)
        self.assertEqual(bytes(self.machine.mem_read(0x1040f0,32)),b'A'*16+bytes(16))
        self.assertEqual(pager.mapped_bytes,0x1000)
        with self.assertRaises(runtime.UcError): self.machine.mem_read(0x105000,1)
        pager.ensure(0x105000,1)
        self.assertEqual(bytes(self.machine.mem_read(0x105000,1)),b'B')
        regions=list(self.machine.mem_regions()); self.assertTrue(any(start==0x105000 and protection==5 for start,end,protection in regions))
        pager.ensure(0x100001,1); self.assertEqual(pager.mapped_bytes,0x6000)
        pager.ensure(0x103fff,1); self.assertEqual(pager.mapped_bytes,0x6000)
    def test_failed_budget_does_not_map_or_claim_a_partial_chunk(self):
        budget=Budget(0x3000); pager=ImagePager(self.machine,budget); pager.register(self.image())
        with self.assertRaisesRegex(ValueError,'budget'): pager.ensure(0x100000,1)
        self.assertEqual(budget.used,0); self.assertEqual(pager.mapped_bytes,0)
        self.assertEqual(list(self.machine.mem_regions()),[])
    def test_a_whole_segment_is_one_region_with_the_same_bytes_as_chunks(self):
        import os,tempfile
        contents=b'A'*0x4100+b'X'*0xf00+b'B'*0x1000 # X: file bytes past the first segment's file size, which must not show.
        with tempfile.NamedTemporaryFile(delete=False) as file:file.write(b'P'*0x2000+contents);name=file.name
        self.addCleanup(os.unlink,name)
        def pager(whole):
            machine=runtime.Uc(runtime.UC_ARCH_ARM64,runtime.UC_MODE_ARM);made=ImagePager(machine,Budget(0x100000));made.whole_segments=whole
            made.register(SimpleNamespace(segments=[(0x100000,0x6000,0,0x4100,3),(0x106000,0x1000,0x5000,0x1000,5)],slide=0,data=contents,file_path=name,file_base=0x2000))
            return machine,made
        whole_machine,whole=pager(True);chunk_machine,chunks=pager(False)
        for made in (whole,chunks):
            for address in range(0x100000,0x107000,0x1000):made.ensure(address,1)
        self.assertEqual(bytes(whole_machine.mem_read(0x100000,0x7000)),bytes(chunk_machine.mem_read(0x100000,0x7000)))
        self.assertEqual(bytes(whole_machine.mem_read(0x1040f0,32)),b'A'*16+bytes(16))
        self.assertEqual(bytes(whole_machine.mem_read(0x106000,1)),b'B')
        self.assertEqual(sorted(whole_machine.mem_regions()),[(0x100000,0x105fff,3),(0x106000,0x106fff,5)])
        self.assertGreater(len(list(chunk_machine.mem_regions())),2)
        self.assertEqual(whole.mapped_bytes,0x7000)
        whole_machine.mem_write(0x100000,b'Z'*8) # Stays in this process.
        self.assertEqual(bytes(whole_machine.mem_read(0x100000,8)),b'Z'*8)
        self.assertEqual(open(name,'rb').read(0x2008)[0x2000:],b'A'*8)
    def test_an_image_with_no_file_still_uses_chunks(self):
        pager=ImagePager(self.machine,Budget(0x10000));pager.whole_segments=True;pager.register(self.image())
        pager.ensure(0x104000,1);self.assertEqual(pager.mapped_bytes,0x1000)
class LinkSpeed(unittest.TestCase):
    '''The caches and chunks may change the cost of linking, never its answers.'''
    TRIE = bytes([0, 2, ord('a'), 0, 8, ord('b'), 0, 14, 2, 0, 16, 0, 0, 0, 2, 0, 32, 0, 0, 0])

    def tries(self):
        from dyld_cache import ExportTrie
        return ExportTrie(self.TRIE, 0x1000)

    def test_a_cached_answer_equals_a_fresh_walk(self):
        trie = self.tries()
        for name in ('a', 'b', 'missing', 'ab', ''):
            first = trie.get(name)
            self.assertEqual(first, self.tries().walk(name), name)
            self.assertEqual(trie.get(name), first, name)
        self.assertEqual(trie.get('a')['address'], 0x1010)
        self.assertEqual(trie.get('b')['address'], 0x1020)
        self.assertIsNone(trie.get('missing'))

    def test_a_repeated_name_is_walked_once_including_absent_names(self):
        trie = self.tries()
        walks = []
        original = trie.walk
        trie.walk = lambda name: (walks.append(name), original(name))[1]
        for _ in range(3):
            trie.get('a')
            trie.get('missing')
        self.assertEqual(walks, ['a', 'missing'])

    def test_a_malformed_table_still_raises_every_time(self):
        from dyld_cache import ExportTrie
        trie = ExportTrie(bytes([200]), 0x1000)
        for _ in range(2):
            with self.assertRaises(ValueError):
                trie.get('a')

    def pager(self):
        from types import SimpleNamespace
        from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc
        from arm64_memory import Budget, ImagePager
        machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        pager = ImagePager(machine, Budget(64 << 20))
        return machine, pager, SimpleNamespace

    def test_a_large_segment_maps_in_large_pieces_with_the_right_bytes(self):
        machine, pager, namespace = self.pager()
        size = 4 << 20
        data = bytes((index >> 12) & 255 for index in range(size))
        image = namespace(segments=[(0x100000000, size, 0, size, 1)], slide=0, data=data)
        pager.register(image)
        pager.ensure(0x100000000 + 300 * 1024 + 5, 1)
        self.assertEqual(len(list(machine.mem_regions())), 1)
        self.assertEqual(pager.mapped_bytes, 256 * 1024)
        self.assertEqual(bytes(machine.mem_read(0x100000000 + 300 * 1024, 4096)), data[300 * 1024:300 * 1024 + 4096])
        first, last, protection = list(machine.mem_regions())[0]
        self.assertEqual((first, last + 1), (0x100000000 + 256 * 1024, 0x100000000 + 512 * 1024))
        self.assertEqual(protection, 1)
        pager.ensure(0x100000000 + 400 * 1024, 1)
        self.assertEqual(len(list(machine.mem_regions())), 1)

    def test_a_small_segment_keeps_small_pieces_and_a_tail_stops_at_its_end(self):
        machine, pager, namespace = self.pager()
        small = namespace(segments=[(0x200000000, 64 * 1024, 0, 64 * 1024, 3)], slide=0, data=bytes(64 * 1024))
        pager.register(small)
        pager.ensure(0x200000000, 1)
        self.assertEqual(pager.mapped_bytes, 16 * 1024)
        tail = (1 << 20) + 20 * 1024
        large = namespace(segments=[(0x300000000, tail, 0, 4096, 3)], slide=0, data=b'\x07' * 4096)
        pager.register(large)
        pager.ensure(0x300000000 + tail - 1, 1)
        regions = sorted(machine.mem_regions())
        self.assertEqual(regions[-1][1] + 1, 0x300000000 + (tail + 4095 & ~4095))
        pager.ensure(0x300000000, 1)
        self.assertEqual(bytes(machine.mem_read(0x300000000 + 4095, 2)), b'\x07\x00')


if __name__=='__main__': unittest.main(verbosity=2)
