"""Normal per-process memory API: raw cache chunks remain private and bounded."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
spec=importlib.util.spec_from_file_location('raw_cache_fixture',ROOT/'tests/dyld-cache-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from dyld_cache import Cache,Pager
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM


@unittest.skipUnless(hasattr(os,'pread'),'requires Linux private mappings')
class PrivateRaw(unittest.TestCase):
    BASE=fixture.CacheTests.BASE;NAME=fixture.CacheTests.NAME
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=fixture.CacheTests.fixture(self)
        self.env=patch.dict(os.environ,{'LUMENWING_CACHE_PRIVATE_CHUNKS':'1','LUMENWING_DECODED_CACHE_ROOT':'','LUMENWING_CACHE_MAP_WHOLE':''})
        self.env.start();self.addCleanup(self.env.stop)

    def pager(self,cache,budget=1<<20):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        return machine,Pager(cache,machine,max_bytes=budget)

    def test_raw_bytes_match_original_decoder_and_source_never_changes(self):
        original=self.path.read_bytes()
        with Cache(self.path) as cache:
            machine,pager=self.pager(cache);pager.ensure(self.BASE,8192)
            self.assertEqual(bytes(machine.mem_read(self.BASE,8192)),original)
            self.assertEqual(pager.budget.used,8192);self.assertEqual(len(pager.private_raw_views),2)
        self.assertEqual(self.path.read_bytes(),original)

    def test_private_writes_do_not_change_another_task_or_input(self):
        original=self.path.read_bytes()
        with Cache(self.path) as cache:
            first,a=self.pager(cache);second,b=self.pager(cache)
            a.ensure(self.BASE,1);b.ensure(self.BASE,1)
            first.mem_write(self.BASE,b'private')
            self.assertEqual(bytes(second.mem_read(self.BASE,7)),original[:7])
        self.assertEqual(self.path.read_bytes(),original)

    def test_budget_rejection_leaves_no_mapping_or_charge(self):
        with Cache(self.path) as cache:
            machine,pager=self.pager(cache,2048)
            with self.assertRaisesRegex(ValueError,'budget exceeded'):pager.ensure(self.BASE,1)
            self.assertEqual(pager.budget.used,0);self.assertEqual(list(machine.mem_regions()),[])

    def test_aliases_and_overridden_decoders_use_the_original_path(self):
        with Cache(self.path) as cache:
            machine,pager=self.pager(cache);pager.pointer_aliases={1:2}
            pager.ensure(self.BASE,1);self.assertEqual(pager.private_raw_views,[])
        with Cache(self.path) as cache:
            original=cache.page;calls=[]
            def page(*args):calls.append(True);return original(*args)
            cache.page=page
            machine,pager=self.pager(cache);pager.ensure(self.BASE,1)
            self.assertTrue(calls);self.assertEqual(pager.private_raw_views,[])

    def test_detach_never_restores_file_bytes_over_a_replacement(self):
        with Cache(self.path) as cache:
            machine,pager=self.pager(cache);pager.ensure(self.BASE,1)
            pager.detach(self.BASE,self.BASE+4096)
            machine.mem_map(self.BASE,4096);machine.mem_write(self.BASE,b'replaced')
            pager.ensure(self.BASE,1)
            self.assertEqual(bytes(machine.mem_read(self.BASE,8)),b'replaced')
            self.assertEqual(pager.budget.used,0)

    def test_simulator_and_shifted_host_raw_pages_equal_the_original_sim_decoder(self):
        from sim_cache import SimHostCache,HOST_SLIDE
        with Cache(self.path) as host:
            # Reuse a parsed synthetic cache's normalized mapping metadata;
            # exercise the actual SimHostCache.page/read implementations.
            sim=SimHostCache.__new__(SimHostCache);sim.__dict__.update(host.__dict__)
            sim.host=host;mapping=host.mappings[0]
            shifted=SimpleNamespace(address=mapping.address+HOST_SLIDE,size=mapping.size,
                file=mapping.file,file_offset=mapping.file_offset,slide=None,flags=mapping.flags,
                protection=mapping.protection,host_mapping=mapping,host_start=mapping.address)
            sim.mappings=[mapping,shifted];sim.starts=[m.address for m in sim.mappings]
            machine,pager=self.pager(sim)
            for item in sim.mappings:
                pager.ensure(item.address,item.size)
                expected=b''.join(sim.page(item,i) for i in range(item.size//4096))
                self.assertEqual(bytes(machine.mem_read(item.address,item.size)),expected)
            self.assertEqual(len(pager.private_raw_views),4)

    def test_unreviewed_cache_subclass_retains_its_original_decoder(self):
        class CustomCache(Cache):pass
        with CustomCache(self.path) as cache:
            machine,pager=self.pager(cache);pager.ensure(self.BASE,1)
            self.assertEqual(pager.private_raw_views,[])


if __name__=='__main__':unittest.main()
