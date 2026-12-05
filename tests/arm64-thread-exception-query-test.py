"""Apple's MIG client reads the actual absent per-thread exception table."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('native_ipc',Path(__file__).with_name('arm64-ipc-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)

class ThreadExceptions(unittest.TestCase):
    def test_native_empty_table_and_invalid_mask(self):
        result=native.guest(r'''
#define GET ((int(*)(u32,u32,u32*,u32*,u32*,u32*,u32*))N_thread_get_exception_ports)
int main(void){
    u32 t=((u32(*)(void))N_mach_thread_self)();
    volatile u32 masks[32],ports[32],behaviors[32],flavors[32];u32 count;
    for(int pass=0;pass<2;pass++){
        for(int i=0;i<32;i++)masks[i]=ports[i]=behaviors[i]=flavors[i]=0xabcdef01;
        count=32;int error=GET(t,pass?0:0x3ffe,masks,&count,ports,behaviors,flavors);
        if(error)return 90;
        if(count)return 91;
        for(int i=0;i<32;i++)if(masks[i]!=0xabcdef01||ports[i]!=0xabcdef01||behaviors[i]!=0xabcdef01||flavors[i]!=0xabcdef01)return 92;
    }
    count=32;if(GET(t,1,masks,&count,ports,behaviors,flavors)!=4)return 93;
    count=32;if(GET(t,0x80000000,masks,&count,ports,behaviors,flavors)!=4)return 94;
    u32 handler=port(1);
    if(((int(*)(u32,u32,u32,int,int))N_thread_set_exception_ports)(t,0x22,handler,0x80000004,7)!=46)return 95;
    count=32;if(GET(t,0x22,masks,&count,ports,behaviors,flavors)||count)return 96;
    if(((int(*)(u32,u32,u32,int,int))N_thread_set_exception_ports)(t,0x22,0,0x80000004,7))return 97;
    return 42;
}''',symbols=('_thread_get_exception_ports','_thread_set_exception_ports','_mach_thread_self'))
        self.assertEqual(result.get('exitCode'),42,result.get('error'))

if __name__=='__main__':unittest.main(verbosity=2)
