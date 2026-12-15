import importlib.util,json,subprocess,tempfile,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('files',Path(__file__).with_name('arm64-native-runtime-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
class Followup(unittest.TestCase):
 def test_getdtablesize_reports_the_effective_guest_descriptor_limit(self):
  r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(void) {
 int failed=0;
 unsigned long limit[2];
 if(sys(194,8,(long)limit,0,0,0,0,&failed) || failed) return 90;
 if(sys(89,0,0,0,0,0,0,&failed)!=(long)limit[0] || failed) return 91;
 limit[0]=64;
 if(sys(195,8,(long)limit,0,0,0,0,&failed) || failed) return 92;
 if(sys(89,0,0,0,0,0,0,&failed)!=64 || failed) return 93;
 limit[0]=limit[1];
 if(sys(195,8,(long)limit,0,0,0,0,&failed) || failed) return 94;
 return sys(89,0,0,0,0,0,0,&failed)==122880 && !failed ? 42 : 95;
}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_proc_pidarchinfo_reports_no_process_for_negative_pid(self):
  r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(void) {
 int failed=0;
 unsigned int arch[2]={29,37};
 if(sys(336,2,-1,19,0,(long)arch,7,&failed)!=12||!failed) return 90;
 if(sys(336,2,-1,19,0,(long)arch,8,&failed)!=3||!failed) return 91;
 return arch[0]==29&&arch[1]==37?42:92;
}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_proc_pidarchinfo_reports_the_loaded_arm64_image(self):
  r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(void) {
 int failed=0;
 unsigned int arch[2]={0,0};
 long pid=sys(20,0,0,0,0,0,0,&failed);
 if(pid<=0||failed) return 90;
 if(sys(336,2,pid,19,0,0,8,&failed)!=14||!failed) return 91;
 if(sys(336,2,pid,19,0,(long)arch,8,&failed)!=8||failed) return 92;
 return arch[0]==0x0100000c&&arch[1]==0?42:93;
}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_fgetattrlist_reports_open_files_guest_path_with_no_firmlinks(self):
  with tempfile.TemporaryDirectory() as folder:
   Path(folder,'capture').write_bytes(b'diagnostic')
   source=native.RAW+r'''
struct attributes { unsigned short count,reserved; unsigned int common,volume,dir,file,fork; };
int main(void) {
 int failed=0;
 long fd=sys(5,(long)"/capture",0,0,0,0,0,&failed);
 if(failed) return 90;
 struct attributes names={5,0,0x80000000,0,0,0,0x20};
 unsigned int data[16]={0};
 if(sys(228,fd,(long)&names,(long)data,sizeof(data),0x20,0,&failed)||failed) return 91;
 if(data[0]!=44||data[1]!=0x80000000||data[5]!=0x20||data[6]!=8||data[7]!=9) return 92;
 const char *text=(char*)&data[8], *expected="/capture";
 for(int i=0;i<9;i++) if(text[i]!=expected[i]) return 93;
 if(sys(228,fd,(long)&names,(long)data,2,0x20,0,&failed)!=34||!failed) return 94;
 return 42;
}'''
   r=native.NativeRuntimeTests().guest(source,view=folder)
   self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_l2_cache_reports_backing_cpu_size(self):
  expected=subprocess.run(['getconf','LEVEL2_CACHE_SIZE'],capture_output=True,text=True,check=True).stdout.strip()
  if not expected.isdigit() or not int(expected):
   self.skipTest('Host L2 cache sizing is unavailable')
  source=f'#define EXPECTED {int(expected)}\n'+r'''
int main(void) {
 int (*byname)(const char*,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctlbyname;
 int (*numbered)(int*,unsigned,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctl;
 unsigned long length=0, cache=0;
 if(byname("hw.l2cachesize",0,&length,0,0)||length!=8) return 90;
 if(byname("hw.l2cachesize",&cache,&length,0,0)||length!=8||cache!=EXPECTED) return 91;
 int mib[]={6,20};
 unsigned int legacy=0;
 length=4;
 if(numbered(mib,2,&legacy,&length,0,0)||length!=4||legacy!=EXPECTED) return 92;
 length=0;
 if(byname("hw.perflevel0.l2cachesize",0,&length,0,0)||length!=4)return 93;
 unsigned int group=0;
 if(byname("hw.perflevel0.l2cachesize",&group,&length,0,0)||length!=4||group!=legacy)return 94;
 if(byname("hw.perflevel0.cpusperl2",&group,&length,0,0)||length!=4||group!=1)return 95;
 if(byname("hw.perflevel1.l2cachesize",&group,&length,0,0)!=-1)return 96;
 return 42;
}'''
  r=native.NativeRuntimeTests().guest(source,('_sysctlbyname','_sysctl'))
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_thread_selfcounts_leaves_output_untouched_when_counters_are_unavailable(self):
  r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(void) {
 int failed=0;
 volatile unsigned long counts[2]={17,29};
 if (sys(186,1,(long)counts,sizeof(counts),0,0,0,&failed)!=45||!failed) return 90;
 return counts[0]==17&&counts[1]==29?42:91;
}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_thread_precedence_reports_configured_and_default_policy(self):
  source=r'''
int main(void) {
 unsigned int thread = ((unsigned int (*)(void))N_mach_thread_self)();
 int (*get)(unsigned int, int, int *, unsigned int *, int *) = (void *)N_thread_policy_get;
 int (*set)(unsigned int, int, int *, unsigned int) = (void *)N_thread_policy_set;
 int importance = 99, defaults = 0;
 unsigned int count = 1;
 if (get(thread,3,&importance,&count,&defaults) || importance || defaults || count!=1) return 90;
 importance = -3;
 if (set(thread,3,&importance,1)) return 91;
 importance = 99;
 if (get(thread,3,&importance,&count,&defaults) || importance!=-3 || defaults || count!=1) return 92;
 defaults = 1;
 if (get(thread,3,&importance,&count,&defaults) || importance || defaults!=1 || count!=1) return 93;
 count = 0;
 if (get(thread,3,&importance,&count,&defaults)!=4) return 94;
 return 42;
}'''
  symbols=('_mach_thread_self','_thread_policy_get','_thread_policy_set')
  r=native.NativeRuntimeTests().guest(source,symbols)
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_dyld_cache_path_is_exact_and_stable(self):
  source='static const char expected[]='+json.dumps(str(native.CACHE))+';'+r'''
int main(){const char*(*path)(void)=(void*)N_dyld_shared_cache_file_path;
 const char*a=path(),*b=path();if(!a||a!=b)return 90;
 for(int i=0;;i++){if(a[i]!=expected[i])return 91;if(!a[i])break;}return 42;}'''
  r=native.NativeRuntimeTests().guest(source,['_dyld_shared_cache_file_path'])
  self.assertEqual(r.get('exitCode'),42,r.get('error'))
 def test_native_has_semaphore_shared_mapping_uses_actual_file_bytes(self):
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'file';data=bytes(i%251 for i in range(16384));path.write_bytes(data)
   r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(){int failed=0;long fd=sys(5,(long)"/file",0,0,0,0,0,&failed);if(failed)return 90;
 volatile unsigned char*p=(void*)sys(197,0,16384,1,0x40201,fd,0,&failed);if(failed)return 91;
 for(int i=0;i<16384;i++)if(p[i]!=i%251)return 92;
 if(sys(73,(long)p,16384,0,0,0,0,&failed)||failed)return 93;
 if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 94;
 if(sys(197,0,16384,1,0x40201,fd,0,&failed)!=9||!failed)return 95;
 return 42;}''',view=folder)
   self.assertEqual(r.get('exitCode'),42,r.get('error'));self.assertEqual(path.read_bytes(),data)
if __name__=='__main__':unittest.main(verbosity=2)
