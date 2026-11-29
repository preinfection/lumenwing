"""Real libproc audit-token wrapper plus stale-identity and extent failures."""
import importlib.util,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'wsl'))

class Identity(unittest.TestCase):
    def test_original_wrapper_checks_version_and_buffer_extent(self):
        spec=importlib.util.spec_from_file_location('native_fixture',ROOT/'tests/arm64-native-runtime-test.py')
        native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        source=r'''
int main(void){
 unsigned token[8]={0};char path[4096];
 int(*pid)(void)=(void*)N_getpid;
 int(*wrapper)(void*,void*,unsigned)=(void*)N_proc_pidpath_audittoken;
 int*(*error)(void)=(void*)N___error;
 token[5]=pid();token[7]=1;
 int length=wrapper(token,path,sizeof(path));if(length<=0||path[0]!='/')return 81;
 token[7]=2;path[0]='Z';if(wrapper(token,path,sizeof(path))!=0||*error()!=3||path[0]!='Z')return 82;
 token[7]=1;if(wrapper(token,path,1023)!=0||*error()!=12)return 83;
 if(wrapper(token,path,4097)!=0||*error()!=84)return 84;
 token[5]=2147483647;if(wrapper(token,path,sizeof(path))!=0||*error()!=3)return 85;
 return 42;
}'''
        with tempfile.TemporaryDirectory() as view:
            result=native.NativeRuntimeTests().guest(source,['_getpid','_proc_pidpath_audittoken','___error'],view=view)
        self.assertEqual(result.get('exitCode'),42,result.get('error'))

if __name__=='__main__':unittest.main(verbosity=2)
