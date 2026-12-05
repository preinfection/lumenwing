import os,struct,sys,json,tempfile
from pathlib import Path
from types import SimpleNamespace
R=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(R/'wsl'),'/root/macrun-tools/arm64-deps']
from dyld_cache import Cache
from arm64_tcg_dyld import install
os.environ.update(LUMENWING_TCG_DYLD='1',LUMENWING_NATIVE_SELECTOR='1')
results=[]
for path in ['/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e','/root/macrun-tools/first-launch-27.2-lean/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/System/Library/Caches/com.apple.dyld/dyld_sim_shared_cache_arm64']:
 with Cache(path,persistent_index=False) as cache:
  for available in [False,True]:
   mapped=[]
   class Machine:
    macrun_shared_backend=True
    def __init__(self):self.client=SimpleNamespace(native_selector=available,native_dyld_metadata=True)
    def mem_regions(self):return [(0x1000,0x1fff,5)]
    def install_dyld_metadata(self,records,**options):self.records=records;self.options=options
    def dyld_metadata_counts(self):return [0]*len(self.records)
   machine=Machine();header=bytearray(32)
   def read(address,size):return bytes(header[address-0x1000:address-0x1000+size]) if 0x1000<=address<0x1020 else struct.pack('<I',0xd65f03c0)
   bridge=SimpleNamespace(machine=machine,cache=cache,main_header=lambda:0x1000,build_version=lambda address:(1,0x1a0000,0x1b0000),read=read,CODE=0x100000,CODE_SIZE=0x1000,calls={0x2000:'__dyld_get_objc_selector',0x100020:'__dyld_get_objc_selector'},pager=SimpleNamespace(ensure=lambda address,size:mapped.append((address,size))),cstring=lambda pointer:b'init')
   targets=install(bridge)
   if available:
    assert targets=={0x2000,0x100020};assert len(machine.records)==2 and all(x[4]==5 for x in machine.records);assert machine.options['selector_fallback'](0x55)==cache.objc_selector(b'init');assert mapped and mapped[0][0]==cache.objc_tables['selectors'];assert mapped[-1]==(cache.objc_selector(b'init'),5)
   else:assert not targets and not machine.records and not mapped and not machine.options
   results.append(dict(cache=path,compiled_capability=available,native_and_owned_thunk_routing_correct=True,real_fallback_pointer_matches=True,guest_code_executed=False))
(Path(os.environ.get('LUMENWING_TEST_RESULT_DIR',tempfile.gettempdir()))/'selector-installer-unit-result.json').write_text(json.dumps(dict(passed=True,results=results),indent=2));print(json.dumps(dict(passed=True,checks=len(results),original_device_opened=False)))
