import importlib.util,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('native',Path(__file__).with_name('arm64-native-runtime-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
class RandomRemap(unittest.TestCase):
 def test_native_random_shared_remap_preserves_backing_and_protection(self):
  r=native.NativeRuntimeTests().guest(r'''
#define ALLOC ((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)
#define FREE ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)
#define REMAP ((int(*)(unsigned,unsigned long*,unsigned long,unsigned long,int,unsigned,unsigned long,int,int*,int*,int))N_mach_vm_remap)
int main(){unsigned self=*(unsigned*)N_mach_task_self_;unsigned long a=0,b=0,c=0;int current=0,maximum=0;
 if(ALLOC(self,&a,16384,1))return 90;
 *(volatile int*)a=17;
 if(REMAP(self,&b,16384,0xffff,9,self,a,0,&current,&maximum,1))return 91;
 if(!b||b==a||(b&0xffff)||current!=3||maximum!=7)return 92;
 if(REMAP(self,&c,16384,0xffff,9,self,a,0,&current,&maximum,1))return 93;
 if(!c||c==a||c==b||(c&0xffff))return 94;
 if(*(volatile int*)b!=17||*(volatile int*)c!=17)return 95;
 *(volatile int*)b=42;if(*(volatile int*)c!=42||*(volatile int*)a!=42)return 96;
 if(FREE(self,a,16384)||*(volatile int*)b!=42)return 97;
 if(FREE(self,b,16384)||*(volatile int*)c!=42||FREE(self,c,16384))return 98;
 return 42;}''',['_mach_vm_allocate','_mach_vm_deallocate','_mach_vm_remap','_mach_task_self_'])
  self.assertEqual(r.get('exitCode'),42,r.get('error'))
if __name__=='__main__':unittest.main(verbosity=2)
