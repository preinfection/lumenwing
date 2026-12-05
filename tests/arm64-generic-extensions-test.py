import importlib.util,os,unittest,sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
repo=Path(__file__).resolve().parents[1];sys.path.insert(0,str(repo/'wsl'))
from arm64_file_extensions import FileExtensions
class Generic(unittest.TestCase):
 def test_generic_class_authentication_recipient_fork_and_release(self):
  issuer=SimpleNamespace(guest_pid=101,other_task_paths={102:'/recipient'});peer=SimpleNamespace(guest_pid=102)
  authority=FileExtensions();token,error=authority.issue_generic(issuer,'com.apple.tcc.kTCCServicePhotos',102,1)
  self.assertEqual(error,0);self.assertEqual(authority.consume(issuer,token),(None,13))
  receiver=authority.fork();handle,error=receiver.consume(peer,token);self.assertEqual(error,0)
  self.assertEqual(receiver.handles[handle]['extension_class'],'com.apple.tcc.kTCCServicePhotos')
  self.assertEqual(receiver.release(handle),0);self.assertEqual(receiver.release(handle),22)
  self.assertEqual(FileExtensions().consume(peer,token),(None,13))
  altered=token[:-1]+(b'0' if token[-1:]!=b'0' else b'1');self.assertEqual(receiver.consume(peer,altered),(None,13))
  self.assertEqual(authority.issue_generic(issuer,'service',103,1),(None,3))
  self.assertEqual(authority.issue_generic(issuer,'service',102,2),(None,3))
  self.assertEqual(authority.issue_generic(issuer,''),(None,22))
  self.assertEqual(authority.issue_generic(issuer,'x'*128),(None,63))
 def test_original_generic_issue_to_process_consume_and_release(self):
  spec=importlib.util.spec_from_file_location('native_files',repo/'tests/arm64-native-runtime-test.py');native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
  from dyld_cache import Cache
  names=('_sandbox_extension_issue_generic','_sandbox_extension_issue_generic_to_process','_sandbox_extension_consume','_sandbox_extension_release')
  with Cache(native.CACHE) as cache:defines=''.join(f'#define N{name} {cache.lookup("/usr/lib/system/libsystem_sandbox.dylib",name):#x}ULL\n' for name in names)
  source=defines+r'''
struct audit{unsigned value[8];};
int main(){
 char*(*issue)(const char*,unsigned long)=(void*)N_sandbox_extension_issue_generic;
 char*(*bound)(const char*,unsigned long,struct audit)=(void*)N_sandbox_extension_issue_generic_to_process;
 long(*consume)(const char*)=(void*)N_sandbox_extension_consume;int(*release)(long)=(void*)N_sandbox_extension_release;
 char*t=issue("com.apple.tcc.kTCCServicePhotos",0);if(!t)return 90;
 long h=consume(t);if(h<0||release(h)||release(h)!=-1)return 91;
 t[0]^=1;if(consume(t)!=-1)return 92;t[0]^=1;((void(*)(void*))N_free)(t);
 struct audit a={{0,0,0,0,0,((unsigned(*)(void))N_getpid)(),0,1}};
 t=bound("com.apple.tcc.kTCCServicePhotos",0,a);if(!t)return 93;
 h=consume(t);if(h<0||release(h))return 94;((void(*)(void*))N_free)(t);return 42;}'''
  with patch.dict(os.environ,{'LUMENWING_FILE_EXTENSIONS':'1'}):r=native.NativeRuntimeTests().guest(source,['_free','_getpid'])
  self.assertEqual(r.get('exitCode'),42,r.get('error'))
  self.assertTrue(any(e.get('extensionKind')==3 and e.get('returnValue')==0 for e in r.get('machTraps',[])))
if __name__=='__main__':unittest.main(verbosity=2)
