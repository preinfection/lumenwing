import importlib.util,os,struct,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_access_extended import check

class Checks(unittest.TestCase):
    @unittest.skipUnless(Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e').exists(),'Apple cache required')
    def test_original_accessx_wrapper_reports_each_result(self):
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('native_fixture',root/'tests/arm64-native-runtime-test.py')
        native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        source=r'''
struct Entry{unsigned offset;int flags;int padding[2];};
struct Packet{struct Entry items[3];char existing[6];char missing[9];};
int main(void){
    struct Packet p={{{48,0,0,0},{0,0x400,0,0},{54,0,0,0}},"/file","/missing"};
    int results[3]={-1,-1,-1};
    int (*accessx)(void*,unsigned long,void*)=(void*)N_accessx_np;
    if(accessx(&p,sizeof(p),results))return 90;
    if(results[0]||results[1]!=30||results[2]!=2)return 91;
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'file').write_bytes(b'original wrapper fixture')
            result=native.NativeRuntimeTests().guest(source,['_accessx_np'],view=view)
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
    def test_access_results_use_existing_view_and_reused_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'writable').write_text('a');(root/'readonly').write_text('b')
            names=b'/writable\0/readonly\0/missing\0'
            packet=b''.join(struct.pack('<4I',offset,flags,0,0) for offset,flags in [(64,0x400),(0,0x200),(74,0x400),(84,0)])+names
            output=[]
            kernel=SimpleNamespace(read=lambda address,size:packet[:size],writable_pointer=lambda address,size:True,
                machine=SimpleNamespace(mem_write=lambda address,data:output.append((address,data))),DARWIN_ERRNO={},
                host_path=lambda path:str(root/path.lstrip('/')),writable_host=lambda path:str(root/'writable') if path=='/writable' else None)
            self.assertEqual(check(kernel,1,len(packet),2),(0,0))
            self.assertEqual(struct.unpack('<4I',output[0][1]),(0,0,30,2))
            output.clear();kernel.writable_pointer=lambda address,size:False
            self.assertEqual(check(kernel,1,len(packet),2),(0,14));self.assertFalse(output)
    def test_malformed_table_has_no_output_side_effect(self):
        output=[];packet=struct.pack('<4I',32,0,0,0)+struct.pack('<4I',16,0,0,0)+b'/a\0'
        kernel=SimpleNamespace(read=lambda address,size:packet,writable_pointer=lambda address,size:True,
            machine=SimpleNamespace(mem_write=lambda *args:output.append(args)))
        self.assertEqual(check(kernel,1,len(packet),2),(0,22));self.assertFalse(output)
        self.assertEqual(check(kernel,1,16385,2),(0,12))
        self.assertEqual(check(kernel,1,17,2),(0,22))

if __name__=='__main__':unittest.main()
