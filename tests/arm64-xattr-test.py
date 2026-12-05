"""Native Darwin xattrs persist with the actual vnode across guest runs."""
import importlib.util,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('native_files',Path(__file__).with_name('arm64-native-runtime-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
class Attributes(unittest.TestCase):
 def test_native_attributes_persist_and_follow_rename_and_open_descriptor(self):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':folder,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
   root=Path(folder);p=root/'private/var/root/file';p.parent.mkdir(parents=True);p.write_bytes(b'file contents')
   r=native.NativeRuntimeTests().guest(native.RAW+r'''
static int same(char*a,char*b,int n){for(int i=0;i<n;i++)if(a[i]!=b[i])return 0;return 1;}
int main(){
 int failed=0;char b[128];const char*p="/private/var/root/file",*n="com.apple.CloudKit.databaseUUID";
 long fd=sys(5,(long)p,2,0,0,0,0,&failed);if(failed)return 90;
 if(sys(236,(long)p,(long)n,(long)"uuid",4,0,2,&failed)||failed)return 91;
 if(sys(236,(long)p,(long)n,(long)"bad",3,0,2,&failed)!=17||!failed)return 92;
 if(sys(235,fd,(long)n,0,0,0,0,&failed)!=4||failed)return 93;
 b[0]=42;if(sys(235,fd,(long)n,(long)b,3,0,0,&failed)!=34||!failed||b[0]!=42)return 94;
 if(sys(128,(long)p,(long)"/private/var/root/moved",0,0,0,0,&failed)||failed)return 95;
 if(sys(237,fd,(long)n,(long)"new",3,0,4,&failed)||failed)return 96;
 if(sys(234,(long)"/private/var/root/moved",(long)n,(long)b,128,0,0,&failed)!=3||failed||!same(b,"new",3))return 97;
 if(sys(241,fd,(long)b,sizeof b,0,0,0,&failed)!=32||failed)return 98;
 return 42;
}''',view=folder)
   self.assertEqual(r.get('exitCode'),42,r.get('error'))
   self.assertEqual(os.getxattr(p.with_name('moved'),'user.macrun.darwin.com.apple.CloudKit.databaseUUID'),b'new')
   r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(){int failed=0;char b[8];const char*p="/private/var/root/moved",*n="com.apple.CloudKit.databaseUUID";
 if(sys(234,(long)p,(long)n,(long)b,sizeof b,0,0,&failed)!=3||failed||b[0]!='n'||b[2]!='w')return 90;
 if(sys(238,(long)p,(long)n,0,0,0,0,&failed)||failed)return 91;
 if(sys(234,(long)p,(long)n,(long)b,sizeof b,0,0,&failed)!=93||!failed)return 92;
 if(sys(238,(long)p,(long)n,0,0,0,0,&failed)!=93||!failed)return 93;
 if(sys(240,(long)p,0,0,0,0,0,&failed)||failed)return 94;
 if(sys(236,(long)p,(long)n,(long)"x",1,0,4,&failed)!=93||!failed)return 95;
 return 42;}''',view=folder)
   self.assertEqual(r.get('exitCode'),42,r.get('error'));self.assertEqual(p.with_name('moved').read_bytes(),b'file contents')
 def test_existing_empty_view_native_errors(self):
  native.NativeRuntimeTests().test_extended_attributes_answer_as_xnu_for_a_view_with_none()
 def test_unknown_option_remains_a_named_stop(self):
  native.NativeRuntimeTests().test_extended_attribute_options_nobody_has_measured_stop_by_name()
if __name__=='__main__':unittest.main(verbosity=2)
