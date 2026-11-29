import ctypes as c
import struct
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_sample_cache import SampleCache


class SampleLifetime(unittest.TestCase):
    def setUp(self):
        self.source=c.create_string_buffer(bytes(range(64)))
        self.other=c.create_string_buffer(bytes([255])*64)
        self.buffers={10:self.source,20:self.other}
        self.retained={}
        self.images={}
        self.uploads=[]
        self.dropped=[]
        def clone(handle):
            key=1000+len(self.retained)
            self.retained[key]=self.buffers[handle]
            return key
        def contents(handle):return c.addressof(self.retained[handle])
        def create(device,descriptor):
            key=2000+len(self.images);self.images[key]=b'';return key
        def upload(handle,*args):
            pointer,row=args[8],args[9]
            self.images[handle]=c.string_at(pointer,row*args[4])
            self.uploads.append(handle)
            return True
        self.cache=SampleCache(1,clone,contents,lambda _:64,create,upload,
                               lambda h:self.dropped.append(('texture',h)),
                               lambda h:self.retained.pop(h),limit=128)
        self.descriptor=struct.pack('<10Q',2,80,4,4,1,1,1,1,0,1)
        self.identity=(10,object())
        self.resources={7:self.identity}
        self.syncs=[]
    def tearDown(self):self.cache.close()
    def add(self,token=30,descriptor=None):
        return self.cache.add(token,7,10,descriptor or self.descriptor,0,16,self.identity)
    def bind(self):return self.cache.bind(30,self.resources,lambda *args:self.syncs.append(args))

    def test_cpu_changes_upload_and_unchanged_bytes_do_not(self):
        self.assertTrue(self.add())
        image=self.bind()
        self.assertEqual(self.images[image],bytes(range(64)))
        self.bind();self.assertEqual(len(self.uploads),1)
        self.source[31]=b'X'
        self.bind()
        self.assertEqual(self.images[image][31:32],b'X')
        self.assertEqual(len(self.uploads),2)

    def test_reused_guest_token_and_native_pointer_do_not_switch_retained_source(self):
        self.add();image=self.bind()
        self.resources.pop(7)
        self.buffers[10]=self.other
        # Equal native pointer numbers in a fresh resource tuple still have a
        # different lifetime. The cloned original remains the upload source.
        self.resources[7]=tuple([10,object()])
        before=len(self.syncs)
        self.bind()
        self.assertEqual(len(self.syncs),before)
        self.assertEqual(self.images[image],bytes(range(64)))

    def test_bounds_and_non_sampled_usage_keep_original_path(self):
        fields=list(struct.unpack('<10Q',self.descriptor));fields[-1]=5
        self.assertFalse(self.add(descriptor=struct.pack('<10Q',*fields)))
        self.assertFalse(self.cache.add(30,7,10,self.descriptor,16,16,self.identity))
        self.assertFalse(self.retained)

    def test_disabling_buffer_releases_cached_image_and_clone(self):
        self.add();self.bind()
        self.cache.disable_buffer(10)
        self.assertFalse(self.retained)
        self.assertEqual(self.cache.allocated,0)
        self.assertIsNone(self.bind())

    def test_unchanged_guest_mirror_skips_native_buffer_copy(self):
        self.add()
        guest=c.create_string_buffer(bytes(range(64)))
        syncs=[]
        def sync(*args):
            syncs.append(args)
            c.memmove(self.source,guest,64)
        mirror=lambda token:(c.addressof(guest),64)
        image=self.cache.bind(30,self.resources,sync,mirror)
        self.cache.bind(30,self.resources,sync,mirror)
        self.assertEqual(len(syncs),1)
        guest[7]=b'Z'
        self.cache.bind(30,self.resources,sync,mirror)
        self.assertEqual(len(syncs),2)
        self.assertEqual(self.images[image][7:8],b'Z')

if __name__=='__main__':unittest.main(verbosity=2)
