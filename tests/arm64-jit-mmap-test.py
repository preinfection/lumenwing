import importlib.util,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('native',Path(__file__).with_name('arm64-native-runtime-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
class JitMapping(unittest.TestCase):
 def test_native_generated_code_and_invalid_combinations(self):
  r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(){int failed=0;
 for(int i=0;i<4;i++){
  unsigned long flags=i==0?0x41812:i==1?0x41801:i==2?0x40802:0x43802;
  if(sys(197,0,16384,7,flags,-1,0,&failed)!=22||!failed)return 90+i;
 }
 volatile unsigned int*p=(void*)sys(197,0,16384,7,0x41802,-1,0,&failed);
 if(failed)return 95;
 for(int i=0;i<4096;i++)if(p[i])return 96;
 p[0]=0x52800540; p[1]=0xd65f03c0; /* mov w0,#42; ret */
 __asm__ volatile("dsb ish; isb":::"memory");
 if(((int(*)(void))p)()!=42)return 97;
 if(sys(73,(long)p,16384,0,0,0,0,&failed)||failed)return 98;
 return 42;}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))
if __name__=='__main__':unittest.main(verbosity=2)
