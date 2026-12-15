import sys,unittest,struct
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
sys.path.insert(0,'/root/macrun-tools/arm64-deps')
from arm64_cache_bridge import CacheBridge
class Platforms(unittest.TestCase):
 def test_launchservices_disk_header_keeps_simulator_platform_from_load_commands(self):
  # LaunchServices parses an executable header read into a temporary buffer,
  # then feeds it to dyld_get_image_versions. A zero platform leaves its
  # LSExecutablePlatformKey unset and prevents matching WidgetKit's platform 7.
  main=0x10000;disk=0x20000;block=0x30000;invoke=0xabc
  def image(platform):
   return struct.pack('<8I',0xfeedfacf,0x100000c,0,2,1,24,0,0)+struct.pack('<6I',0x32,24,platform,0x1b0000,0x1b0200,0)
  memory={main:image(7),disk:image(7),block+16:struct.pack('<Q',invoke)}
  def read(address,size):
   for base,data in memory.items():
    if base<=address and address+size<=base+len(data):return data[address-base:address-base+size]
   raise AssertionError(f'unexpected read {address:#x}+{size}')
  b=CacheBridge.__new__(CacheBridge);b.main_header=lambda:main;b.read=read;b.cache=SimpleNamespace(mappings=[])
  self.assertEqual(b.dyld_api('_dyld_get_active_platform',0,0,0,{}),7)
  self.assertEqual(b.dyld_api('_dyld_get_image_versions',disk,block,0,{}).calls[0].arguments,(block,7,0x1b0200,0x1b0000))
 def test_program_versions_are_one_launch_snapshot_and_other_images_stay_distinct(self):
  b=CacheBridge.__new__(CacheBridge);b.main_header=lambda:123;calls=[]
  def actual(h):calls.append(h);return (7,0x1b0000,0x1b0200) if h==123 else (2,0x1a0000,0x1a0000)
  b.build_version=actual
  for _ in range(100):self.assertEqual(b.version_at_least(123,(0x1b0000<<32)|2,2,{}),1)
  self.assertEqual(calls,[123]);self.assertEqual(b.version_at_least(456,(0x1b0000<<32)|2,2,{}),0)
  self.assertEqual(calls,[123,456]);self.assertEqual(b.program_build_version(),(7,0x1b0000,0x1b0200))
 def test_base_platform_and_native_version_gates(self):
  b=CacheBridge.__new__(CacheBridge);b.main_header=lambda:123;b.build_version=lambda h:(7,0x1b0000,0x1b0200)
  for p,wanted in ((0,0),(1,1),(2,2),(6,2),(7,2),(8,3),(9,4),(10,10),(11,11),(12,11),(123,123)):
   self.assertEqual(b.dyld_api('_dyld_get_base_platform',p,0,0,{}),wanted)
  self.assertEqual(b.dyld_api('_dyld_get_active_platform',0,0,0,{}),7)
  self.assertEqual(b.version_at_least(123,(0x1b0000<<32)|2,2,{}),1)
  self.assertEqual(b.version_at_least(123,(0x1b0300<<32)|2,2,{}),0)
  self.assertEqual(b.version_at_least(123,(0x1b0000<<32)|1,2,{}),0)
  token=(0x1b0200<<32)|7
  self.assertEqual(b.dyld_api('_dyld_version_token_at_least',token,(0x1b0000<<32)|2,0,{}),1)
  self.assertEqual(b.dyld_api('_dyld_version_token_at_least',token,(0x1b0300<<32)|2,0,{}),0)
  self.assertEqual(b.dyld_api('_dyld_version_token_at_least',token,(0x1b0000<<32)|7,0,{}),0)
  self.assertEqual(b.dyld_api('_dyld_version_token_at_least',token,(0x07ea0901<<32)|0xffffffff,0,{}),1)
 def test_simulator_cache_callback_reports_recorded_platform_and_versions(self):
  raw=bytearray(400);struct.pack_into('<I',raw,216,7);struct.pack_into('<III',raw,364,0x1b0200,6,0x1a0000)
  b=CacheBridge.__new__(CacheBridge);b.cache=SimpleNamespace(base=0x10000,read=lambda a,n:raw[a-0x10000:a-0x10000+n],mappings=[SimpleNamespace(address=0x10000,size=400)])
  b.main_header=lambda:0x20000;b.build_version=lambda h:(7,0x1b0000,0x1b0200);b.read=lambda a,n:struct.pack('<Q',0xabc)
  seq=b.dyld_api('_dyld_get_image_versions',0x10020,0x30000,0,{})
  self.assertEqual(seq.calls[0].arguments,(0x30000,7,0x1b0200,0x1b0200))
  catalyst=CacheBridge.__new__(CacheBridge);catalyst.cache=b.cache;catalyst.main_header=b.main_header;catalyst.build_version=lambda h:(6,0x190000,0x1a0000)
  self.assertEqual(catalyst.cache_build_version(),(6,0x1a0000,0x1a0000))
if __name__=='__main__':unittest.main(verbosity=2)
