"""Range verification rejects corruption before mapping and bounds first-touch I/O."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl')]
import arm64_decoded_cache as decoded


class ChunkCache:
    def __init__(self,source):
        self.files=[source.open('rb')]
        self.mappings=[N(address=0x10000000,size=3*decoded.CHUNK_BYTES+4096,file_offset=0,
            protection=3,flags=0,slide=N(page_size=4096))]
    def page(self,mapping,index,*args):return bytes([index%251])*4096
    def close(self):self.files[0].close()


@unittest.skipUnless(hasattr(os,'pread'),'requires Linux private mappings')
class ChunkVerification(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);source=self.root/'source';source.write_bytes(b'original input')
        self.cache=ChunkCache(source);self.addCleanup(self.cache.close)
        result=decoded.build(self.cache,self.root/'decoded');self.folder=Path(result['folder'])
        self.mapping=self.cache.mappings[0];self.data=self.folder/f'{self.mapping.address:x}.bin'
        self.existing=set(decoded._FILE_BACKINGS)
    def tearDown(self):
        for key in set(decoded._FILE_BACKINGS)-self.existing:
            descriptor,_=decoded._FILE_BACKINGS.pop(key);os.close(descriptor)
            decoded._VERIFIED_CHUNKS.pop(key,None)
    def backing(self):return decoded.Backing(self.cache,self.root/'decoded',True)
    def corrupt(self,offset):
        self.data.chmod(0o644)
        with self.data.open('r+b') as stream:stream.seek(offset);stream.write(b'BAD!')
        self.data.chmod(0o444)
    def test_first_touch_reads_one_chunk_and_repeated_touch_reads_no_data(self):
        backing=self.backing();original=os.pread;reads=[]
        def read(fd,size,offset):reads.append(size);return original(fd,size,offset)
        with patch.object(decoded.os,'pread',side_effect=read):
            backing.descriptor(self.mapping,4096,4096)
            self.assertEqual(reads,[decoded.CHUNK_BYTES])
            backing.descriptor(self.mapping,8192,4096)
            self.assertEqual(reads,[decoded.CHUNK_BYTES])
        self.assertEqual(len(decoded._VERIFIED_CHUNKS[(backing.key,self.mapping.address)]),1)
    def test_view_crossing_boundary_verifies_both_chunks(self):
        backing=self.backing();backing.descriptor(self.mapping,decoded.CHUNK_BYTES-4096,8192)
        self.assertEqual(decoded._VERIFIED_CHUNKS[(backing.key,self.mapping.address)],{0,1})
    def test_unrequested_corrupt_chunk_is_rejected_when_requested(self):
        self.corrupt(decoded.CHUNK_BYTES+4096);backing=self.backing()
        backing.descriptor(self.mapping,0,4096)
        with self.assertRaisesRegex(ValueError,'hash/identity'):
            backing.descriptor(self.mapping,decoded.CHUNK_BYTES,4096)
        self.assertEqual(decoded._VERIFIED_CHUNKS[(backing.key,self.mapping.address)],{0})
    def test_full_verification_catches_corruption_outside_the_first_view(self):
        self.corrupt(2*decoded.CHUNK_BYTES);backing=self.backing()
        with self.assertRaisesRegex(ValueError,'hash/identity'):backing.descriptor(self.mapping)
        self.assertNotIn((backing.key,self.mapping.address),decoded._FILE_BACKINGS)
    def test_full_verification_checks_the_complete_digest(self):
        path=self.folder/'manifest.json';meta=json.loads(path.read_text())
        meta['entries'][str(self.mapping.address)]['sha256']='0'*64
        path.chmod(0o644);path.write_text(json.dumps(meta));path.chmod(0o444)
        with self.assertRaisesRegex(ValueError,'hash/identity'):self.backing().descriptor(self.mapping)
    def test_changed_data_identity_cannot_reuse_verified_chunks(self):
        backing=self.backing();backing.descriptor(self.mapping,0,4096);self.corrupt(0)
        with self.assertRaisesRegex(ValueError,'changed after verification'):backing.descriptor(self.mapping,0,4096)
    def test_out_of_bounds_ranges_do_not_open_data(self):
        backing=self.backing()
        for offset,size in ((-1,4096),(self.mapping.size,1),(0,0),(0,self.mapping.size+1)):
            with self.subTest(offset=offset,size=size),self.assertRaisesRegex(ValueError,'range exceeds'):
                backing.descriptor(self.mapping,offset,size)
        self.assertNotIn((backing.key,self.mapping.address),decoded._FILE_BACKINGS)


if __name__=='__main__':unittest.main()
