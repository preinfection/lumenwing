"""Exact native codec bytes, output ownership and refusal before exposure."""
import gc
import os
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_zstd import Zstandard


class Codec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library=os.environ.get('LUMENWING_ZSTD_TEST_LIBRARY') or (
            r'C:\Program Files\Git\mingw64\bin\libzstd.dll' if os.name=='nt' else 'libzstd.so.1')
        try:cls.codec=Zstandard(cls.library)
        except OSError as error:raise unittest.SkipTest(str(error))
    def test_empty_small_large_and_incompressible_payloads_are_exact(self):
        for data in (b'',b'one pixel',b'\x10\x20\x30\xff'*3_162_132,os.urandom(2*1024*1024)):
            with self.subTest(size=len(data)):
                encoded=self.codec.compress(data)
                self.assertEqual(self.codec.decompress(encoded,len(data)),data)
    def test_compressed_view_cannot_expose_unwritten_allocation_capacity(self):
        encoded=self.codec.compress(b'known bytes'*100_000)
        self.assertEqual(len(encoded),len(encoded.obj))
        self.assertLess(len(encoded),1000)
    def test_previous_outputs_remain_owned_after_subsequent_calls_and_codec_deletion(self):
        codec=Zstandard(self.library);data=b'retained output'*100_000
        encoded=codec.compress(data);decoded=codec.decompress(encoded,len(data))
        for _ in range(8):codec.decompress(codec.compress(b'other data'*1000),10_000)
        del codec;gc.collect()
        self.assertEqual(decoded,data)
        self.assertEqual(self.codec.decompress(encoded,len(data)),data)
    def test_writable_views_and_immutable_sources_produce_identical_output(self):
        data=b'\x11\x22\x33\xff'*100_000
        self.assertEqual(self.codec.compress(data),self.codec.compress(memoryview(bytearray(data))))
    def test_wrong_output_lengths_and_truncated_frames_are_refused(self):
        data=b'refusal must not return partially initialized memory'*1000
        encoded=self.codec.compress(data)
        for size in (len(data)-1,len(data)+1):
            with self.subTest(size=size),self.assertRaisesRegex(ValueError,'declared size'):
                self.codec.decompress(encoded,size)
        with self.assertRaisesRegex(ValueError,'declared size'):self.codec.decompress(encoded[:-1],len(data))
    def test_invalid_frame_and_negative_output_size_are_refused(self):
        with self.assertRaises(ValueError):self.codec.decompress(b'not a zstd frame',4096)
        with self.assertRaises(ValueError):self.codec.decompress(b'',-1)


if __name__=='__main__':unittest.main()
