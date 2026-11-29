"""Resolved native TLV calls preserve thread identity and exact CPU state."""
import importlib.util,os,pathlib,random,struct,sys,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
from arm64_native_tlv import NativeTLV
from arm64_bridge import HostBridge as Bridge

@unittest.skipUnless(os.environ.get('LUMENWING_NATIVE_TLV'),'requires compiled native cache')
class TLV(unittest.TestCase):
    def test_original_pthread_runtime_keeps_compiled_thread_local_values_independent(self):
        root=pathlib.Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('native_fixture',root/'tests/arm64-native-runtime-test.py')
        native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        source=r'''
__thread volatile int number=41;
__thread volatile int empty;
static void*worker(void*arg){
 if(number!=41||empty)return (void*)91;
 for(int i=0;i<100;i++){number++;empty=number;}
 return (void*)(long)(number==141&&empty==141?35:92);
}
int main(void){
 int(*create)(void**,void*,void*(*)(void*),void*)=(void*)N_pthread_create;
 int(*join)(void*,void**)=(void*)N_pthread_join;
 if(number!=41||empty)return 93;number=77;empty=7;
 void*thread=0,*value=0;if(create(&thread,0,worker,0)||join(thread,&value))return 94;
 if(number!=77||empty!=7)return 95;
 return (int)(long)value+7;
}'''
        # The compiler-generated bootstrap import resolves from the real cache;
        # the tiny harness has no SDK text stub for that implicit symbol.
        native.BASE=[*native.BASE,'-Wl,-undefined,dynamic_lookup']
        result=native.NativeRuntimeTests().guest(source,['_pthread_create','_pthread_join'],links=['/usr/lib/libSystem.B.dylib'])
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
        self.assertGreater(result['nativeTLV']['hits'],100);self.assertGreater(result['nativeTLV']['misses'],1)
        self.assertEqual(result['nativeTLV']['error'],0)
    def test_threads_templates_invalidation_and_all_register_banks(self):
        u=Uc(UC_ARCH_ARM64,UC_MODE_ARM);u.mem_map(0x10000,4096);u.mem_write(0x10000,struct.pack('<2I',0xd2800fe0,0xd65f03c0));u.mem_map(0x20000,65536)
        allocations=[]
        def allocate(data):
            address=0x21000+len(allocations)*256;u.mem_write(address,data);allocations.append(address);return address
        bridge=types.SimpleNamespace(machine=u,resolvers={},tls_descriptors={0x20000:(1,8),0x20018:(1,16),0x20030:0x25000},tls_templates={1:bytes(range(32))},alloc=allocate)
        cold=[]
        def intercept(machine,address,size,user):
            descriptor=machine.reg_read(r.UC_ARM64_REG_X0);cold.append(descriptor)
            target=Bridge.invoke(bridge,'__tlv_bootstrap',descriptor,0,0,{})
            machine.reg_write(r.UC_ARM64_REG_X0,target);machine.reg_write(r.UC_ARM64_REG_PC,machine.reg_read(r.UC_ARM64_REG_LR))
        cache=bridge.native_tlv=NativeTLV(bridge,os.environ['LUMENWING_NATIVE_TLV'],0x10000,intercept)
        regs=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(31)]+[r.UC_ARM64_REG_SP,r.UC_ARM64_REG_NZCV,r.UC_ARM64_REG_FPCR,r.UC_ARM64_REG_FPSR,r.UC_ARM64_REG_TPIDRRO_EL0]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]
        rng=random.Random(6471);seen={}
        try:
            for _ in range(4):
                for tsd in [0x30000,0x31000,0x30003]:
                    for descriptor in bridge.tls_descriptors:
                        values=[rng.getrandbits(128) if reg in regs[-32:] else rng.getrandbits(64) for reg in regs]
                        values[0]=descriptor;values[30]=0x11000;values[32]=rng.randrange(16)<<28;values[33]=values[34]=0;values[35]=tsd
                        for reg,value in zip(regs,values):u.reg_write(reg,value)
                        u.emu_start(0x10000,0x11000);target=u.reg_read(r.UC_ARM64_REG_X0)
                        key=(tsd&~7,descriptor)
                        if key in seen:self.assertEqual(target,seen[key])
                        seen[key]=target;values[0]=target;self.assertEqual([u.reg_read(reg) for reg in regs],values)
            self.assertEqual(len(allocations),2);self.assertEqual(len(cold),6)
            self.assertEqual(seen[0x30000,0x20018]-seen[0x30000,0x20000],8)
            self.assertNotEqual(seen[0x30000,0x20000],seen[0x31000,0x20000])
            cache.invalidate(0x20000);bridge.tls_descriptors[0x20000]=(1,24)
            u.reg_write(r.UC_ARM64_REG_X0,0x20000);u.reg_write(r.UC_ARM64_REG_TPIDRRO_EL0,0x30000)
            u.emu_start(0x10000,0x11000);self.assertEqual(u.reg_read(r.UC_ARM64_REG_X0),seen[0x30000,0x20000]+16)
            self.assertEqual(len(cold),7);self.assertEqual(cache.report()['error'],0);self.assertGreater(cache.report()['hits'],20)
            # Capacity eviction must return to the same cold path, with no
            # stale resolved address or unbounded per-thread table growth.
            for index in range(65537):cache.remember(0x1000000+index*24,0x30000,0x24000)
            self.assertGreater(cache.report()['clears'],0)
            u.reg_write(r.UC_ARM64_REG_X0,0x20000);u.emu_start(0x10000,0x11000)
            self.assertEqual(u.reg_read(r.UC_ARM64_REG_X0),seen[0x30000,0x20000]+16);self.assertEqual(len(cold),8)
        finally:cache.close()
        # Removing the optional cache restores the actual instruction stream.
        u.emu_start(0x10000,0x11000);self.assertEqual(u.reg_read(r.UC_ARM64_REG_X0),127)

if __name__=='__main__':unittest.main(verbosity=2)
