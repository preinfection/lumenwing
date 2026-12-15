"""Decoded COW pages on the ordinary memory API; no guest code executes."""
import importlib.util
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
spec=importlib.util.spec_from_file_location('cache_fixture',ROOT/'tests/dyld-cache-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from dyld_cache import Cache,Pager
import arm64_decoded_cache as decoded
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM


@unittest.skipUnless(hasattr(os,'pread'),'requires Linux private mappings')
class PrivateDecoded(unittest.TestCase):
    BASE=fixture.CacheTests.BASE;NAME=fixture.CacheTests.NAME
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.decoded_root=self.root/'decoded'
        self.path=fixture.CacheTests.fixture(self,slide=True)
        self.existing=set(decoded._FILE_BACKINGS)
        self.env=patch.dict(os.environ,{'LUMENWING_DECODED_CACHE_ROOT':str(self.decoded_root),'LUMENWING_CACHE_MAP_WHOLE':''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        for key in set(decoded._FILE_BACKINGS)-self.existing:
            descriptor,_=decoded._FILE_BACKINGS.pop(key);os.close(descriptor)
            decoded._VERIFIED_CHUNKS.pop(key,None)

    def prepare(self,cache):
        return decoded.build(cache,self.decoded_root,unsigned_auth=True)

    def pager(self,cache,budget=1<<20):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        return machine,Pager(cache,machine,max_bytes=budget,unsigned_auth=True)

    def test_decoded_bytes_equal_original_decoder_and_raw_source_is_unchanged(self):
        before=self.path.read_bytes()
        with Cache(self.path) as cache:
            self.prepare(cache);machine,pager=self.pager(cache);address=self.BASE+8192
            pager.ensure(address,4096)
            self.assertEqual(bytes(machine.mem_read(address,4096)),cache.page(cache.mapping(address),0,True,{}))
            self.assertEqual(pager.budget.used,4096);self.assertEqual(len(pager.decoded_views),1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_private_writes_do_not_change_peer_or_artifact(self):
        with Cache(self.path) as cache:
            self.prepare(cache);first,a=self.pager(cache);second,b=self.pager(cache);address=self.BASE+8192
            a.ensure(address,4096);b.ensure(address,4096)
            expected=bytes(second.mem_read(address,4096));first.mem_write(address,b'private writes')
            self.assertEqual(bytes(second.mem_read(address,4096)),expected)
            fd=a.decoded_backing.descriptor(cache.mapping(address))
            self.assertEqual(os.pread(fd,4096,0),expected)

    def test_cache_overwrite_stays_detached_from_the_file_backing(self):
        with Cache(self.path) as cache:
            self.prepare(cache);machine,pager=self.pager(cache);address=self.BASE+8192
            pager.ensure(address,4096);pager.detach(address,address+4096)
            machine.mem_map(address,4096,3);machine.mem_write(address,b'replacement')
            pager.ensure(address,4096)
            self.assertEqual(bytes(machine.mem_read(address,11)),b'replacement')
            self.assertEqual(pager.budget.used,0)

    def test_scoped_data_const_writes_preserve_private_mapping_and_restore_permissions(self):
        data=bytearray(self.path.read_bytes());struct.pack_into('<Q',data,680+40,4)
        struct.pack_into('<II',data,680+48,1,1);self.path.write_bytes(data)
        with Cache(self.path) as cache:
            self.prepare(cache);machine,pager=self.pager(cache);address=self.BASE+8192
            pager.ensure(address,4096)
            permissions=lambda:next(protection for low,high,protection in machine.mem_regions() if low<=address<=high)
            self.assertEqual(permissions(),1);pager.data_const_writer(1);self.assertEqual(permissions(),3)
            machine.mem_write(address,b'private');pager.data_const_writer(-1);self.assertEqual(permissions(),1)
            self.assertNotEqual(os.pread(pager.decoded_backing.descriptor(cache.mapping(address)),7,0),b'private')

    def test_budget_rejection_leaves_no_mapping_or_charge(self):
        with Cache(self.path) as cache:
            self.prepare(cache);machine,pager=self.pager(cache,budget=2048)
            with self.assertRaisesRegex(ValueError,'budget exceeded'):pager.ensure(self.BASE+8192,1)
            self.assertEqual(list(machine.mem_regions()),[]);self.assertEqual(pager.budget.used,0)

    def test_changed_artifact_is_rejected_before_mapping(self):
        with Cache(self.path) as cache:
            result=self.prepare(cache);file=next(Path(result['folder']).glob('*.bin'))
            file.chmod(0o644);file.write_bytes(b'x'*file.stat().st_size);file.chmod(0o444)
            machine,pager=self.pager(cache)
            with self.assertRaisesRegex(ValueError,'hash/identity'):pager.ensure(self.BASE+8192,1)
            self.assertEqual(list(machine.mem_regions()),[]);self.assertEqual(pager.budget.used,0)

    def test_pointer_aliases_keep_the_original_decoder_path(self):
        with Cache(self.path) as cache:
            self.prepare(cache);machine,pager=self.pager(cache);address=self.BASE+8192
            pager.pointer_aliases[self.BASE+0x180]=self.BASE+0x380
            pager.ensure(address,4096)
            self.assertEqual(bytes(machine.mem_read(address,4096)),cache.page(cache.mapping(address),0,True,pager.pointer_aliases))
            self.assertEqual(pager.decoded_views,[])


if __name__=='__main__':unittest.main()
