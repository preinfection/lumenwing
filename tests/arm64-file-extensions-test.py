"""Authenticated visible-file capabilities and the original Apple client ABI."""
import importlib.util,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'wsl'))
from arm64_file_extensions import FileExtensions,READ,READ_WRITE,CONTAINER

class View:
    guest_pid=100;other_task_paths={101:'/child'}
    def __init__(self,root,writable=False):self.root=Path(root);self.writable=writable;self.writable_root=str(root)
    def host_path(self,path):return str(self.root/path.lstrip('/')) if path=='/file' else None
    def writable_host(self,path):return self.host_path(path) if self.writable else None

class Checks(unittest.TestCase):
    def test_container_capability_requires_a_real_writable_directory(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'file';path.mkdir();authority=FileExtensions();view=View(root,True)
            token,error=authority.issue(view,CONTAINER,'/file',101,1);self.assertEqual(error,0)
            child=View(root,True);child.guest_pid=101
            handle,error=authority.fork().consume(child,token);self.assertEqual(error,0)
            self.assertEqual(authority.issue(View(root),CONTAINER,'/file'),(None,30))
            path.rmdir();path.write_bytes(b'not a container')
            self.assertEqual(authority.issue(view,CONTAINER,'/file'),(None,20))
    def test_authenticated_scope_recipient_release_and_foreign_run(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root)/'file').write_bytes(b'owned fixture');view=View(root)
            authority=FileExtensions();token,error=authority.issue(view,READ,'/file',101,1)
            self.assertEqual(error,0);self.assertEqual(authority.consume(view,token),(None,13))
            child=View(root);child.guest_pid=101;receiver=authority.fork()
            handle,error=receiver.consume(child,token);self.assertEqual(error,0)
            self.assertEqual(receiver.release(handle),0);self.assertEqual(receiver.release(handle),22)
            self.assertEqual(FileExtensions().consume(child,token),(None,13))
            changed=token[:-1]+(b'0' if token[-1:]!=b'0' else b'1')
            self.assertEqual(receiver.consume(child,changed),(None,13))
            self.assertEqual(authority.issue(view,READ,'/file',102,1),(None,3))

    def test_capabilities_cannot_expand_view_or_readonly_rights(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'file';path.write_bytes(b'owned fixture');view=View(root);authority=FileExtensions()
            self.assertEqual(authority.issue(view,READ_WRITE,'/file'),(None,30))
            writable=View(root,True);rw,error=authority.issue(writable,READ_WRITE,'/file');self.assertEqual(error,0)
            self.assertEqual(authority.consume(writable,rw)[1],0)
            self.assertEqual(authority.issue(view,READ,'/outside'),(None,2))
            self.assertEqual(authority.issue(view,'unsupported','/file'),(None,45))
            token,error=authority.issue(view,READ,'/file');self.assertEqual(error,0)
            replacement=Path(root)/'replacement';replacement.write_bytes(b'different vnode');replacement.replace(path)
            self.assertEqual(authority.consume(view,token),(None,2))

    @unittest.skipUnless(Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e').exists(),'Apple cache not provisioned')
    def test_original_sandbox_issue_consume_and_release_functions(self):
        spec=importlib.util.spec_from_file_location('native_fixture',ROOT/'tests/arm64-native-runtime-test.py')
        native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        from dyld_cache import Cache
        symbols={}
        with Cache(native.CACHE) as cache:
            for name in ('issue_file','issue_file_to_process','consume','release'):
                symbols[name]=cache.lookup('/usr/lib/system/libsystem_sandbox.dylib','_sandbox_extension_'+name)
        defines=''.join(f'#define S_{name} {address:#x}ULL\n' for name,address in symbols.items())
        source=defines+r'''
typedef struct {unsigned int value[8];} Audit;
int main(void){
    char*(*issue)(const char*,const char*,unsigned)=(void*)S_issue_file;
    char*(*bound)(const char*,const char*,unsigned,Audit)=(void*)S_issue_file_to_process;
    long(*consume)(const char*)=(void*)S_consume;int(*release)(long)=(void*)S_release;
    char *token=issue("com.apple.app-sandbox.read","/file",0);if(!token)return 90;
    long handle=consume(token);if(handle<0)return 91;if(release(handle))return 92;
    if(release(handle)!=-1)return 93;
    token[0]^=1;if(consume(token)!=-1)return 94;token[0]^=1;
    ((void(*)(void*))N_free)(token);
    Audit audit={{0,0,0,0,0,((unsigned(*)(void))N_getpid)(),0,1}};
    token=bound("com.apple.app-sandbox.read","/file",0,audit);if(!token)return 95;
    handle=consume(token);if(handle<0||release(handle))return 96;
    ((void(*)(void*))N_free)(token);return 42;
}'''
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'LUMENWING_FILE_EXTENSIONS':'1'}):
            (Path(root)/'file').write_bytes(b'owned native fixture')
            result=native.NativeRuntimeTests().guest(source,['_free','_getpid'],view=root)
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
        operations=[row for row in result.get('machTraps',[]) if row.get('number')==381]
        self.assertTrue(operations)
        self.assertTrue(any(row.get('fileCapabilityModel') for row in operations))

if __name__=='__main__':unittest.main(verbosity=2)
