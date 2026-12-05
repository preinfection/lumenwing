import importlib.util,os,struct,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('dyld-cache-test.py'))
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from dyld_cache import Cache,Pager
from arm64_cache_bridge import CacheBridge
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UcError
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_LR

class Mutability(unittest.TestCase):
 def setup_cache(self,whole):
  f=fixture.CacheTests();f.setUp();self.addCleanup(f.temp.cleanup);path=f.fixture()
  data=bytearray(path.read_bytes());struct.pack_into('<Q',data,664,4);struct.pack_into('<II',data,672,3,1);path.write_bytes(data)
  cache=Cache(path);self.addCleanup(cache.close);machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
  with patch.dict(os.environ,LUMENWING_CACHE_MAP_WHOLE='1' if whole else ''):pager=Pager(cache,machine)
  machine.mem_map(0x10000,4096,7);machine.mem_write(0x10000,struct.pack('<II',0xf9000020,0xd65f03c0)) # str x0,[x1];ret
  machine.reg_write(UC_ARM64_REG_LR,0x10008)
  def store(address,value):
   machine.reg_write(UC_ARM64_REG_X0,value);machine.reg_write(UC_ARM64_REG_X1,address);machine.emu_start(0x10000,0x10008)
  return path,cache,machine,pager,store
 def test_nested_scopes_lazy_faults_and_whole_views_restore_real_protection(self):
  for whole in (False,True):
   with self.subTest(whole=whole):
    path,c,m,p,store=self.setup_cache(whole);before=path.read_bytes();a=c.base+4352
    p.ensure(a,8)
    with self.assertRaises(UcError):store(a,123)
    p.data_const_writer(1);store(a,123);p.data_const_writer(1);p.data_const_writer(-1);store(a+8,456)
    p.data_const_writer(-1)
    self.assertEqual(struct.unpack('<QQ',m.mem_read(a,16)),(123,456))
    with self.assertRaises(UcError):store(a,789)
    self.assertEqual(path.read_bytes(),before)
    with self.assertRaisesRegex(ValueError,'Unbalanced'):p.data_const_writer(-1)
 def test_native_block_scope_validates_index_and_restores_on_completion(self):
  path,c,m,p,store=self.setup_cache(False);m.mem_map(0x20000,4096,3)
  b=CacheBridge.__new__(CacheBridge);b.machine=m;b.pager=p;b.mutable_requests=[];b.objc_mapped=0x10000;b.mutable_block=0x20000;b.next_data=0x20040
  m.mem_write(b.mutable_block,bytes(32));b.read=lambda a,n:bytes(m.mem_read(a,n))
  def alloc(raw):
   a=b.next_data;b.next_data+=len(raw);m.mem_write(a,raw);return a
  b.alloc=alloc;b.objc_info=lambda image:bytes(32)
  image=SimpleNamespace(cache=c);call=b.objc_mapped_call([image]);block=call.arguments[2];call.begin()
  with self.assertRaisesRegex(ValueError,'outside'):b.invoke('@dyld_mark_image_mutable',block,1,0,{})
  b.invoke('@dyld_mark_image_mutable',block,0,0,{})
  # The page faults for the first time inside the active native notification.
  a=c.base+4352;store(a,42);self.assertEqual(struct.unpack('<Q',m.mem_read(a,8))[0],42)
  nested=b.objc_mapped_call([image]);nested.begin();b.invoke('@dyld_mark_image_mutable',nested.arguments[2],0,0,{})
  nested.complete();store(a,43);call.complete()
  with self.assertRaises(UcError):store(a,44)
  with self.assertRaisesRegex(ValueError,'outside'):b.invoke('@dyld_mark_image_mutable',block,0,0,{})
if __name__=='__main__':unittest.main(verbosity=2)
