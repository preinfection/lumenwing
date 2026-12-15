"""Packed headers preserve source bytes and reject changed inputs/artifacts."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
spec=importlib.util.spec_from_file_location('cache_fixture',ROOT/'tests/dyld-cache-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from dyld_cache import Cache
import arm64_cache_headers as headers


@unittest.skipUnless(hasattr(os,'pread'),'Linux artifact ownership and private cache files required')
class Headers(unittest.TestCase):
    BASE=fixture.CacheTests.BASE;NAME=fixture.CacheTests.NAME
    fixture=fixture.CacheTests.fixture
    def setUp(self):
        fixture.CacheTests.setUp(self);self.path=self.fixture();self.artifacts=self.root/'headers'
        self.before=set(headers._OPEN)
    def tearDown(self):
        for key in set(headers._OPEN)-self.before:headers._OPEN.pop(key).close()
    def prepare(self,cache):return Path(headers.build(cache,self.artifacts)['folder'])
    def test_both_cache_keys_survive_compiled_module_paths(self):
        import dyld_cache,arm64_decoded_cache as decoded
        with Cache(self.path) as cache:
            def keys():return headers.signature(cache),decoded.signature(cache,True)
            expected=keys()
            with patch.object(dyld_cache,'__file__','/unrelated/build/dyld_cache.so'):
                self.assertEqual(keys(),expected)
            with patch.dict(os.environ,LUMENWING_SOURCE_DIR=str(self.root)), \
                    patch.object(dyld_cache,'__file__','/unrelated/build/dyld_cache.so'):
                (self.root/'dyld_cache.py').write_text('# modified source')
                for actual,original in zip(keys(),expected):
                    self.assertNotEqual(actual,original)
    def test_packed_header_is_exact_and_loader_uses_it_without_a_raw_header_fallback(self):
        with Cache(self.path) as cache:
            expected=headers.original_header(cache,self.BASE+4096);self.prepare(cache)
            with patch.dict(os.environ,LUMENWING_CACHE_HEADERS_ROOT=str(self.artifacts)),\
                    patch.object(headers,'original_header',side_effect=AssertionError('Packed header should be available')):
                self.assertEqual(headers.read_header(cache,self.BASE+4096),expected)
                self.assertEqual(cache.lookup(self.NAME,'_probe'),self.BASE+4352)
            self.assertEqual(cache.header_cache_stats,dict(hits=2,misses=0))
    def test_source_change_after_verification_is_refused(self):
        with Cache(self.path) as cache:
            self.prepare(cache);backing=headers.Backing(self.artifacts,headers.signature(cache))
            try:
                self.assertEqual(backing.read(cache,self.BASE+4096),headers.original_header(cache,self.BASE+4096))
                with self.path.open('r+b') as stream:stream.seek(4096);stream.write(b'changed')
                with self.assertRaisesRegex(ValueError,'input changed'):backing.read(cache,self.BASE+4096)
            finally:backing.close()
    def test_static_pass_cannot_return_after_its_source_changes(self):
        with Cache(self.path) as cache:
            self.prepare(cache)
            with patch.dict(os.environ,LUMENWING_CACHE_HEADERS_ROOT=str(self.artifacts)):
                with self.assertRaisesRegex(ValueError,'input changed'):
                    with headers.checked_headers(cache):
                        self.assertEqual(headers.read_header(cache,self.BASE+4096),headers.original_header(cache,self.BASE+4096))
                        with self.path.open('r+b') as stream:stream.seek(4096);stream.write(b'changed')
                self.assertIsNone(cache._checked_header_backing)
    def test_corrupt_packed_data_is_refused_before_parsing(self):
        with Cache(self.path) as cache:
            folder=self.prepare(cache);path=folder/'headers.bin';path.chmod(0o644)
            data=bytearray(path.read_bytes());data[0]^=1;path.write_bytes(data);path.chmod(0o444)
            with self.assertRaisesRegex(ValueError,'hash/identity'):headers.Backing(self.artifacts,headers.signature(cache))
    def test_verified_snapshot_stays_exact_if_its_artifact_is_replaced_later(self):
        with Cache(self.path) as cache:
            folder=self.prepare(cache);backing=headers.Backing(self.artifacts,headers.signature(cache))
            expected=headers.original_header(cache,self.BASE+4096)
            try:
                path=folder/'headers.bin';path.chmod(0o644);path.write_bytes(b'x'*path.stat().st_size);path.chmod(0o444)
                self.assertEqual(backing.read(cache,self.BASE+4096),expected)
                with self.assertRaisesRegex(ValueError,'hash/identity'):headers.Backing(self.artifacts,headers.signature(cache))
            finally:backing.close()
    def test_out_of_bounds_record_is_refused_before_any_read(self):
        with Cache(self.path) as cache:
            folder=self.prepare(cache);path=folder/'manifest.json';meta=json.loads(path.read_text())
            next(iter(meta['entries'].values()))[0]=meta['size']
            path.chmod(0o644);path.write_text(json.dumps(meta));path.chmod(0o444)
            with self.assertRaisesRegex(ValueError,'record exceeds'):headers.Backing(self.artifacts,headers.signature(cache))
    def test_unknown_header_address_keeps_original_reader_available(self):
        with Cache(self.path) as cache:
            self.prepare(cache);backing=headers.Backing(self.artifacts,headers.signature(cache))
            try:self.assertIsNone(backing.read(cache,self.BASE))
            finally:backing.close()
    def test_unsafe_root_permissions_cannot_load_artifacts(self):
        with Cache(self.path) as cache:
            self.prepare(cache);self.artifacts.chmod(0o777)
            with self.assertRaisesRegex(ValueError,'ownership/mode'):headers.Backing(self.artifacts,headers.signature(cache))


if __name__=='__main__':unittest.main()
