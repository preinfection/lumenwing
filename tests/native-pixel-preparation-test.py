"""Independent pixel/hash/count checks against the built Windows C++ DLL."""
import ctypes as c,hashlib,os,pathlib,random,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'windows'))
from native_viewer import load,PixelProof

@unittest.skipUnless(os.name=='nt' and os.environ.get('LUMENWING_PIXEL_TEST_DLL'),'requires built native Windows pixel DLL')
class Pixels(unittest.TestCase):
    def test_pixels_hash_and_counts_match_independent_reference(self):
        native=load(os.environ['LUMENWING_PIXEL_TEST_DLL']);rng=random.Random(18741)
        for width,height in [(1,1),(3,7),(64,48),(480,632)]:
            raw=bytes(rng.randrange(256) if rng.randrange(4) else 0 for _ in range(width*height*4))
            stride=width*4;size=len(raw);out=(c.c_ubyte*size)();proof=PixelProof()
            self.assertEqual(native.prepare_pixels(c.c_char_p(raw),size,out,size,width,height,stride,c.byref(proof)),1)
            expected=b''.join(raw[y*stride:(y+1)*stride] for y in range(height-1,-1,-1))
            self.assertEqual(bytes(out),expected);self.assertEqual(bytes(proof.hash),hashlib.sha256(expected).digest())
            self.assertEqual(proof.nonzero,sum(v!=0 for v in expected));self.assertEqual(proof.alpha_nonzero,sum(v!=0 for v in expected[3::4]))
    def test_bad_extent_and_overlapping_buffers_rejected_before_write(self):
        native=load(os.environ['LUMENWING_PIXEL_TEST_DLL']);data=(c.c_ubyte*16)(*range(16));out=(c.c_ubyte*16)(*([199]*16));proof=PixelProof()
        for size,capacity,width,height,stride in [(15,16,2,2,8),(16,15,2,2,8),(16,16,2,2,7),(16,16,0,2,8)]:
            self.assertEqual(native.prepare_pixels(data,size,out,capacity,width,height,stride,c.byref(proof)),0)
            self.assertEqual(bytes(out),bytes([199]*16))
        self.assertEqual(native.prepare_pixels(data,16,data,16,2,2,8,c.byref(proof)),0)
        self.assertEqual(bytes(data),bytes(range(16)))

if __name__=='__main__':unittest.main(verbosity=2)
