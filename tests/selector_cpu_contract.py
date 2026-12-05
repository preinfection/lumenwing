"""Small CPU instruction tests, using only read-only Apple cache table data.
No Apple application/service is started and no original device path is opened.
"""
from pathlib import Path
import os,tempfile
import sys,json,struct,time
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl/shared_cpu_backend'),str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
from native_cpu import NativeCpu,State
from dyld_cache import Cache
LIB=Path(os.environ['LUMENWING_SHARED_CPU_LIBRARY'])
CALL=0x10000;RETURN=0x20000;NAME=0x50000000
RET=0xd65f03c0;SVC=0xd4001001
cpu=NativeCpu(LIB);assert cpu.native_selector_available
cases=[];started=time.monotonic()
try:
 for path in ['/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e','/root/macrun-tools/first-launch-27.2-lean/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/System/Library/Caches/com.apple.dyld/dyld_sim_shared_cache_arm64']:
  with Cache(path,persistent_index=False) as cache:
   context=cpu.create();table=cache.objc_tables['selectors'];header=cache.read(table,32);_,capacity,occupied,shift,mask,_,salt=struct.unpack('<6IQ',header);span=32+1024+mask+1+capacity*5;base=table&~4095;end=(table+span+4095)&~4095
   cpu.map_memory(context,base,cache.read(base,end-base),1)
   cpu.map(context,CALL,struct.pack('<I',RET)+bytes(4092),0);cpu.map(context,RETURN,struct.pack('<I',SVC)+bytes(4092),0);cpu.map_memory(context,NAME,bytes(8192),3)
   cpu.hooks(context,[(CALL,CALL)]);cpu.dyld_metadata(context,[(CALL,table,0,RET,5,True)])
   def run(name,pointer=NAME):
    cpu.write(context,pointer,name+b'\0');st=State();st.pc=CALL;st.x[0]=pointer;st.x[30]=RETURN;st.x[7]=0xa23b5d;st.pstate=0x60000000;cpu.set(context,st);return cpu.run(context,1000)
   names=[b'init',b'alloc',b'description',b'objectForKey:',b'__codex_missing_selector_5279',b'']
   offsets=struct.unpack('<1024i',cache.read(table+32+1024+mask+1+capacity,4096))
   for offset in offsets:
    if offset:
     chunk=cache.read(table+offset,256);name=chunk.split(b'\0')[0]
     if b'\0' in chunk:names.append(name)
    if len(names)>=30:break
   # Map only the actual canonical-name pages required by these tests.
   for name in names:
    address=cache.objc_selector(name) or 0
    if address:
     lo=address&~4095;hi=(address+len(name)+1+4095)&~4095
     for page in range(lo,hi,4096):
      if not any(a<=page<=z for a,z,_ in cpu.regions(context)):cpu.map_memory(context,page,cache.read(page,4096),1)
   for name in names:
    result=run(name,NAME+4090);assert result.reason==0 and result.state.x[0]==(cache.objc_selector(name) or 0),(name,result.reason,result.state.x[0]);assert result.state.x[7]==0xa23b5d and result.state.pstate==0x60000000
   native_hits=cpu.dyld_metadata_counts(context)[0];assert native_hits==len(names)
   # An additional observer must get control with the original arguments.
   cpu.hooks(context,[(CALL,CALL),(CALL,CALL+4)]);result=run(b'init');assert result.reason==6 and result.state.x[0]==NAME and cpu.dyld_metadata_counts(context)[0]==native_hits
   cpu.hooks(context,[(CALL,CALL)])
   # Missing table data must defer, not acknowledge an unknown selector as nil.
   cpu.dyld_metadata(context,[(CALL,0x555500000000,0,RET,5,True)]);result=run(b'init');assert result.reason==6 and result.state.x[0]==NAME
   cpu.dyld_metadata(context,[(CALL,table,0,RET,5,True)])
   # Single stepping executes the original RET without applying the intrinsic.
   cpu.write(context,NAME,b'init\0');state=State();state.pc=CALL;state.x[0]=NAME;state.x[30]=RETURN;cpu.set(context,state);result=cpu.step(context);assert result.state.pc==RETURN and result.state.x[0]==NAME
   cases.append(dict(cache=path,canonical_names_checked=len(names),actual_cpu_intrinsic_hits=native_hits,observer_preserved=True,unavailable_table_deferred=True,single_step_preserved=True))
   cpu.destroy(context)
finally:cpu.close()
result=dict(passed=True,seconds=time.monotonic()-started,scope='Synthetic RET/SVC CPU units with actual read-only selector table bytes',apple_application_or_service_fixtures_started=False,original_device_opened=False,cases=cases)
(Path(os.environ.get('LUMENWING_TEST_RESULT_DIR',tempfile.gettempdir()))/'selector-cpu-unit-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
