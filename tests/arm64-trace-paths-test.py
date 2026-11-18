"""Actual file failures remain visible after normal syscall trace eviction."""
import importlib.util,pathlib,sys,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'wsl'))
spec=importlib.util.spec_from_file_location('native_trace_paths',ROOT/'tests/arm64-native-runtime-test.py')
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)

class MissingPathTests(unittest.TestCase):
    def test_native_missing_paths_survive_rolling_trace_eviction(self):
        result=native.NativeRuntimeTests().guest(native.RAW+r'''
int main(void){
 int(*open)(const char*,int,...)=(void*)N_open;
 if(open("/macrun-missing-early",0)!=-1||open("/macrun-missing-early",0)!=-1)return 90;
 int failed=0;
 for(unsigned i=0;i<5000;i++)if(sys(20,0,0,0,0,0,0,&failed)<=0||failed)return 92;
 if(open("/macrun-missing-late",0)!=-1)return 91;
 return 42;
}''',['_open'])
        self.assertEqual(result['exitCode'],42)
        self.assertGreater(result['machTrapsDropped'],0)
        self.assertFalse(any(e.get('path')=='/macrun-missing-early' for e in result['machTraps']))
        found={item['path']:item['count'] for item in result['missingFiles']}
        self.assertEqual(found['/macrun-missing-early'],2)
        self.assertEqual(found['/macrun-missing-late'],1)
        self.assertEqual(result['missingFilesStats']['droppedEvents'],0)

if __name__=='__main__':unittest.main(verbosity=2)
