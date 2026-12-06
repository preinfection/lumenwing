"""Original Apple select, real readiness, cooperative waits, timeout and errors."""
import importlib.util,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('native_ipc',Path(__file__).with_name('arm64-ipc-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
spec=importlib.util.spec_from_file_location('batch',Path(__file__).with_name('arm64-simulator-batch-test.py'))
batch=importlib.util.module_from_spec(spec);spec.loader.exec_module(batch)
SOURCE=batch.RAW+r'''
#define SELECT ((int(*)(int,void*,void*,void*,void*))N_select)
#define PIPE ((int(*)(int*))N_pipe)
#define READ ((long(*)(int,void*,long))N_read)
#define WRITE ((long(*)(int,const void*,long))N_write)
#define CLOSE ((int(*)(int))N_close)
struct tv{long sec;int usec,pad;};
static int ends[2];static volatile int produced;
static void*writer(void*x){for(int i=0;i<3;i++)YIELD();produced=1;return (void*)(WRITE(ends[1],"x",1)!=1);}
int main(){
 if(PIPE(ends)||ends[1]>=32)return 90;
 u32 bits[2]={1U<<ends[0],0xabcdef};struct tv zero={0},wait={0,500000};
 if(SELECT(ends[0]+1,bits,0,0,&zero)||bits[0]||bits[1]!=0xabcdef)return 91;
 bits[0]=1U<<ends[0];void*t=0,*status=0;if(CREATE(&t,0,writer,0))return 92;
 if(SELECT(ends[0]+1,bits,0,0,&wait)!=1||!produced||bits[0]!=(1U<<ends[0])||bits[1]!=0xabcdef)return 93;
 char ch=0;if(READ(ends[0],&ch,1)!=1||ch!='x'||JOIN(t,&status)||status)return 94;
 int failed=0;u32 out=1U<<ends[1];
 if(sys(407,ends[1]+1,0,(long)&out,0,(long)&zero,0,&failed)!=1||failed||out!=(1U<<ends[1]))return 95;
 bits[0]=1U<<ends[0];struct tv pause={0,2000};u64 before=((u64(*)(void))N_mach_absolute_time)();
 if(SELECT(ends[0]+1,bits,0,0,&pause)||bits[0])return 96;
 if(((u64(*)(void))N_mach_absolute_time)()-before<48000)return 97; /* 2 ms of 24 MHz mach ticks */
 if(CLOSE(ends[1]))return 98;bits[0]=1U<<ends[0];
 if(SELECT(ends[0]+1,bits,0,0,&zero)!=1||READ(ends[0],&ch,1))return 99;
 if(CLOSE(ends[0]))return 100;bits[0]=1U<<ends[0];
 if(sys(93,ends[0]+1,(long)bits,0,0,(long)&zero,0,&failed)!=9||!failed||bits[0]!=(1U<<ends[0]))return 101;
 if(sys(93,-1,0,0,0,(long)&zero,0,&failed)!=22||!failed)return 102;
 struct tv bad={0,1000000};if(sys(93,0,0,0,0,(long)&bad,0,&failed)!=22||!failed)return 103;
 if(sys(93,1,1,0,0,(long)&zero,0,&failed)!=14||!failed)return 104;
 return 42;
}'''
class NativeSelect(unittest.TestCase):
 def test_native_select_for_guest_and_host_pipes(self):
  from arm64_process import ProcessSupport
  original=native.runtime.run_image
  for host in (False,True):
   def image(*a,**k):
    process=ProcessSupport(spawn_children=host)
    try:return original(*a,process_support=process,**k)
    finally:process.close()
   with self.subTest(host=host),patch.object(native.runtime,'run_image',image):
    r=native.guest(SOURCE,symbols=('_select','_pipe','_read','_write','_close'),timeout_us=300000000)
    self.assertEqual(r.get('exitCode'),42,r.get('error'))
 def test_native_regular_file_read_write_and_exception_sets(self):
  spec=importlib.util.spec_from_file_location('files',Path(__file__).with_name('arm64-native-runtime-test.py'));files=importlib.util.module_from_spec(spec);spec.loader.exec_module(files)
  with tempfile.TemporaryDirectory() as view:
   (Path(view)/'file').write_bytes(b'')
   r=files.NativeRuntimeTests().guest(files.RAW+r'''
int main(){int failed=0;long fd=sys(5,(long)"/file",0,0,0,0,0,&failed);if(failed)return 90;
 unsigned bits[3]={1U<<fd,1U<<fd,1U<<fd};long tv[2]={0};
 if(sys(93,fd+1,(long)&bits[0],(long)&bits[1],(long)&bits[2],(long)tv,0,&failed)!=2||failed)return 91;
 if(bits[0]!=(1U<<fd)||bits[1]!=(1U<<fd)||bits[2])return 92;return 42;}''',view=view)
   self.assertEqual(r.get('exitCode'),42,r.get('error'))
if __name__=='__main__':unittest.main(verbosity=2)
