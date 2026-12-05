"""Fixed replacement must retire actual cache backing, including lazy neighbors."""
import importlib.util,sys,tempfile,os,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from arm64_mach import MachVM,cache_mem_regions
from dyld_cache import Pager
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UcError
class CacheReplacement(unittest.TestCase):
 def test_cache_replacement_keeps_neighbors_and_never_resurrects_retired_pages(self):
  for whole,preload in ((False,False),(False,True),(True,True)):
   with self.subTest(whole=whole,preload=preload),tempfile.TemporaryFile() as file,patch.dict(os.environ,{'LUMENWING_CACHE_MAP_WHOLE':'1' if whole else ''}):
    data=b''.join(bytes([i+1])*4096 for i in range(32));file.write(data);file.flush()
    mapping=SimpleNamespace(address=0x200000,size=len(data),slide=None,protection=3,file=file,file_offset=0)
    class Cache:

     def mapping(self,address):
      if mapping.address<=address<mapping.address+mapping.size:return mapping
      raise ValueError('outside cache')
     def page(self,mapping,index,*args):return data[index*4096:(index+1)*4096]
    Cache.mappings=[mapping]
    machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);cache_mem_regions(machine);pager=Pager(Cache(),machine,max_bytes=1<<20)
    class Reader:
     def __init__(self):self.pager=pager
     def read(self,address,size):pager.ensure(address,size);return bytes(machine.mem_read(address,size))
    reader=Reader();k=MachVM(machine,pager.budget,reader.read,lambda:[(0x200000,0x220000)])
    address=0x204000;span=16384
    if preload:self.assertEqual(reader.read(address,1),b'\x05')
    prior=pager.budget.used
    self.assertEqual(k.map_anonymous(address,span,0x4080,0,3,3),(0,address))
    self.assertEqual(reader.read(address,span),bytes(span));machine.mem_write(address,b'private')
    self.assertEqual(reader.read(address-4096,1),b'\x04');self.assertEqual(reader.read(address+span,1),b'\x09')
    self.assertEqual(reader.read(address,7),b'private')
    self.assertEqual(k.deallocate(k.SELF,address,span),2)
    self.assertEqual(k.map_anonymous(address,span,0x4000,0,3),(2,0))
    self.assertEqual(reader.read(address,7),b'private')
    file.seek(0);self.assertEqual(file.read(),data)
 def test_failed_replacement_preserves_original_cache_mapping(self):
  machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);machine.mem_map(0x200000,16384,3);machine.mem_write(0x200000,b'original')
  from arm64_memory import Budget
  budget=Budget(0);mapping=SimpleNamespace(address=0x200000,size=16384,protection=3)
  pager=SimpleNamespace(cache=SimpleNamespace(mapping=lambda a:mapping),detach_charge=lambda a,b:0,detach=lambda a,b:self.fail('mutation before budget check'))
  class Reader:
   def __init__(self):self.pager=pager
   def read(self,a,n):return bytes(machine.mem_read(a,n))
  k=MachVM(machine,budget,Reader().read,lambda:[(0x200000,0x204000)])
  self.assertEqual(k.map_anonymous(0x200000,16384,0x4080,0,3),(6,0));self.assertEqual(bytes(machine.mem_read(0x200000,8)),b'original')
if __name__=='__main__':unittest.main(verbosity=2)
