import importlib.util,os,tempfile,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('files',Path(__file__).with_name('arm64-native-runtime-test.py'));native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
class Catalog(unittest.TestCase):
 def test_native_catalog_contains_real_self_and_rejects_foreign_process_group(self):
  with tempfile.TemporaryDirectory() as folder:
   child=subprocess.Popen(['/usr/bin/sleep','30'],start_new_session=True)
   try:
    (Path(folder)/str(child.pid)).write_text('/usr/bin/sleep')
    real_run=subprocess.run
    def compiled(*a,**k):
     try:return real_run(*a,**k)
     except subprocess.CalledProcessError as e:raise AssertionError(e.stderr) from e
    with patch.dict(os.environ,{'LUMENWING_PROC_REGISTRY':folder}),patch.object(subprocess,'run',compiled):
     r=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(){int failed=0;int mib[3]={1,14,0};unsigned long size=0;
 if(sys(202,(long)mib,3,0,(long)&size,0,0,&failed)||failed||size!=648)return 90;
 volatile unsigned char data[656];for(int i=0;i<656;i++)data[i]=42;size=648;
 if(sys(202,(long)mib,3,(long)data,(long)&size,0,0,&failed)||failed||size!=648)return 91;
 if(*(int*)(data+40)!=((int(*)(void))N_getpid)()||!data[243])return 92;
 for(int i=648;i<656;i++)if(data[i]!=42)return 93;
 int p[4]={1,14,1,((int(*)(void))N_getpid)()};unsigned char own[648];unsigned long n=648;
 if(sys(202,(long)p,4,(long)own,(long)&n,0,0,&failed)||failed||n!=648)return 94;
 for(int i=0;i<648;i++)if(data[i]!=own[i])return 95;
 if(sys(202,(long)mib,3,0,0,(long)&size,8,&failed)!=1||!failed)return 96;
 return 42;}''',['_getpid'])
    self.assertEqual(r.get('exitCode'),42,r.get('error'))
   finally:child.terminate();child.wait()
if __name__=='__main__':unittest.main(verbosity=2)
