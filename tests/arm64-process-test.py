"""Real Apple posix_spawnp/exec and Libnotify polling on a virtual service.

LUMENWING_PROCESS_RUNTIME selects the isolated source with owner integration patch.
Bootstrap lookup is a labelled fixture boundary; notification entry points and
MIG stubs run Apple's real cached code. No callback/dispatch support is claimed.
"""
import hashlib,importlib.util,inspect,json,os,pathlib,struct,subprocess,sys,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
WSL=pathlib.Path(os.environ.get('LUMENWING_PROCESS_RUNTIME',ROOT/'wsl'));sys.path.insert(0,str(WSL))
spec=importlib.util.spec_from_file_location('process_experiment',WSL/'arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from arm64_process import ProcessSupport,NotifyService,run_exec_chain,NDR
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'
SYSTEM='/usr/lib/libSystem.B.dylib'
PRELUDE=r'''
#define INIT ((int(*)(void**))N_posix_spawnattr_init)
#define FLAGS ((int(*)(void**,short))N_posix_spawnattr_setflags)
#define SPAWN ((int(*)(int*,const char*,void*,void**,char**,char**))N_posix_spawnp)
#define EXEC ((int(*)(const char*,char**,char**))N_execve)
#define GETPID ((int(*)(void))N_getpid)
#define OPEN ((int(*)(const char*,int,...))N_open)
#define READ ((long(*)(int,void*,unsigned long))N_read)
#define FCNTL ((int(*)(int,int,...))N_fcntl)
#define REG ((unsigned(*)(const char*,int*))N_notify_register_check)
#define CHECK ((unsigned(*)(int,int*))N_notify_check)
#define POST ((unsigned(*)(const char*))N_notify_post)
#define CANCEL ((unsigned(*)(int))N_notify_cancel)
#define GET ((unsigned(*)(int,unsigned long*))N_notify_get_state)
#define SET ((unsigned(*)(int,unsigned long))N_notify_set_state)
'''
SYMBOLS=['_posix_spawnattr_init','_posix_spawnattr_setflags','_posix_spawnp','_execve','_getpid','_open','_read','_fcntl',
         '_notify_register_check','_notify_check','_notify_post','_notify_cancel','_notify_get_state','_notify_set_state']
def compile_guest(root,name,source):
    from dyld_cache import Cache
    with Cache(CACHE) as cache:defines=''.join(f'#define N{n} {cache.lookup(SYSTEM,n):#x}ULL\n' for n in SYMBOLS)
    path=root/name;(root/(name+'.c')).write_text(defines+PRELUDE+source)
    base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
    (root/'stub.S').write_text('.text\n.globl _stub_unused\n_stub_unused:\n ret\n')
    subprocess.run([*base,'-dynamiclib','-Wl,-install_name,'+SYSTEM,str(root/'stub.S'),'-o',str(root/'stub.dylib')],capture_output=True,text=True,check=True)
    subprocess.run([*base,'-O1','-fno-stack-protector','-Wl,-e,_main','-Wl,-needed_library,'+str(root/'stub.dylib'),str(root/(name+'.c')),'-o',str(path)],capture_output=True,text=True,check=True)
    return path
def run(path,view,process=None,**options):
    try:
        return run_exec_chain(runtime.run_image,path,process=process,library_root=view,host_bridge=True,shared_cache=CACHE,
                              unsigned_pac=True,instructions=10**11,timeout_us=120000000,memory_mb=2048,native_runtime=True,**options)
    except runtime.ExecutionBlocked as error:
        if os.environ.get('LUMENWING_PROCESS_TRACE'):
            pathlib.Path(os.environ['LUMENWING_PROCESS_TRACE']).write_text(json.dumps(error.result,indent=2))
            print('STOP',json.dumps(error.result.get('blockedContext')))
            print('RECENT',json.dumps(error.result.get('hostCalls',[])[-5:]))
        raise

class NotifyFixture(ProcessSupport):
    def __init__(self,isolate_vouchers=True):
        super().__init__();self.service=NotifyService();self.isolate_vouchers=isolate_vouchers;self.messages=[]
    def attach(self,kernel):
        super().attach(kernel)
        if self.isolate_vouchers:port=self.service.attach(kernel)
        else:
            # Bootstrap remains the explicit fixture boundary. Messages and
            # their voucher rights travel through the normal IPCKernel path.
            def notify(message):
                voucher=message['voucher']
                self.messages.append(dict(id=message['id'],voucher=voucher,bank=kernel.ports[voucher].get('bank') if voucher else None))
                reply=self.service.rpc(os.getpid(),message['id'],message['body'])
                return dict(id=message['id']+100,body=reply) if reply is not None else None
            port=kernel.new_port('service',receive=True,send=True,handler=notify)
            kernel._port(port)
        bridge=kernel.read.__self__;address=bridge.cache.lookup(SYSTEM,'_bootstrap_look_up2')
        original_rpc=kernel.kernel_rpc
        def rpc(port,name,message,bits,body):
            if port['kind']=='host' and message==412:
                # Fixture dependency, not a fake failure path: XNU host.c returns
                # a send right to realhost.special[HOST_PORT=1]. node is unused.
                if body!=NDR+struct.pack('<ii',-1,1):raise ValueError('Fixture host special-port request is unsupported')
                kernel.send_right(kernel.HOST)
                return True,struct.pack('<IIIHBB',1,kernel.HOST,0,0,17,0)
            return original_rpc(port,name,message,bits,body)
        kernel.kernel_rpc=rpc
        assert address is not None
        # Only bootstrap resolution is replaced by this fixture. All tested APIs
        # below and their MIG serialization remain native Apple instructions.
        for symbol in SYMBOLS:
            if symbol.startswith('_notify_'):assert bridge.cache.lookup(SYSTEM,symbol) not in bridge.calls
        bridge.calls[address]='@test-notify-bootstrap';original=bridge.invoke
        if self.isolate_vouchers:
            voucher=bridge.cache.lookup(SYSTEM,'_voucher_mach_msg_set')
            assert voucher is not None
            bridge.calls[voucher]='@test-no-voucher'
        def invoke(name,a,b,c,event):
            # Explicit fixture for a missing prerequisite: the message carries
            # no voucher. This does NOT verify real voucher/bank implementation.
            if name=='@test-no-voucher':event['fixture']='no message voucher';return 0
            if name!='@test-notify-bootstrap':return original(name,a,b,c,event)
            text=kernel.c_string(b)
            if text!=NotifyService.SERVICE:raise ValueError('Fixture has no bootstrap service '+text)
            if not kernel.writable_pointer(c,4):return 4
            kernel.machine.mem_write(c,struct.pack('<I',port));event['fixture']='notify bootstrap lookup';return 0
        bridge.invoke=invoke

@unittest.skipUnless(getattr(runtime.run_image,'process_support_version',0)>=2,'owner process integration patch not applied; set LUMENWING_PROCESS_RUNTIME')
class AppleProcessTests(unittest.TestCase):
    def folder(self,base):
        root=pathlib.Path(base)/'Test.app/Contents/MacOS';root.mkdir(parents=True);return root
    def test_exec_helper_can_read_original_bundle_without_exposing_siblings(self):
        with tempfile.TemporaryDirectory() as folder:
            base=pathlib.Path(folder);root=self.folder(folder);view=base/'view';view.mkdir()
            secret=base/'unrelated';secret.write_text('secret')
            payload=root.parent/'Resources/icon-data';payload.parent.mkdir();payload.write_text('actual-icon')
            outside=root.parent/'Resources/escape';outside.symlink_to(secret)
            services=base/'services';services.mkdir()
            staged=view/str(services).lstrip('/');staged.parent.mkdir(parents=True);staged.symlink_to(services,target_is_directory=True)
            helper=compile_guest(services,'helper',r'''int main(){char b[32];
            int f=OPEN("ICON",0);if(f<0||READ(f,b,11)!=11||b[0]!='a'||b[10]!='n')return 81;
            if(OPEN("SECRET",0)>=0||OPEN("ESCAPE",0)>=0)return 82;return 42;}'''
                .replace('ICON',str(payload)).replace('SECRET',str(secret)).replace('ESCAPE',str(outside)))
            source=r'''int main(){char*argv[]={"helper",0},*env[]={0};EXEC("HELPER",argv,env);return 99;}'''.replace('HELPER',str(helper))
            result=run(compile_guest(root,'parent',source),view,ProcessSupport())
            self.assertEqual(result['exitCode'],42);self.assertEqual(len(result['execTransitions']),1)
    def test_real_posix_spawnp_setexec_replaces_image_keeps_pid_args_env(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder)
            compile_guest(root,'DeviceHub',r'''int main(int argc,char**argv,char**env){
            if(argc!=2||argv[0][0]!='d'||argv[1][0]!='p'||env[0][0]!='K'||env[0][2]!='v'||env[1])return 90;
            if(GETPID()!=PID_EXPECTED)return 91;return 42;}'''.replace('PID_EXPECTED',str(os.getpid())))
            source=r'''int main(){void*a=0;if(INIT(&a)||FLAGS(&a,0x40))return 90;int pid=-1;
            char*argv[]={"device-custom","payload",0},*env[]={"K=value",0};
            SPAWN(&pid,"CHILD",0,&a,argv,env);return 99;}'''.replace('CHILD',str(root/'DeviceHub'))
            support=ProcessSupport();result=run(compile_guest(root,'DevicesTrampoline',source),root,support)
            if os.environ.get('LUMENWING_ATTRIBUTE_DUMP'):print('ATTR',len(support.last_spawn_attributes),hashlib.sha256(support.last_spawn_attributes[2:]).hexdigest())
            self.assertEqual(result['exitCode'],42);self.assertEqual(len(result['execTransitions']),1)
            self.assertEqual(result['execTransitions'][0]['pid'],os.getpid())
    def test_execve_real_entry_preserves_fd_position_and_closes_cloexec(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder);(root/'data').write_bytes(b'AB')
            compile_guest(root,'DeviceHub',r'''int main(int argc,char**argv){char c=0;
            if(argc!=3||READ(argv[1][0]-'0',&c,1)!=1||c!='B')return 90;
            if(FCNTL(argv[2][0]-'0',1)!=-1)return 91;return 42;}''')
            source=r'''int main(){int fd=OPEN("/data",0),gone=OPEN("/data",0x1000000);char c=0;
            if(fd<3||gone<3||fd>9||gone>9||READ(fd,&c,1)!=1||c!='A'||FCNTL(gone,1)!=1)return 90;
            char f[]={fd+'0',0},g[]={gone+'0',0};char*argv[]={"child",f,g,0},*env[]={0};EXEC("CHILD",argv,env);return 99;}'''.replace('CHILD',str(root/'DeviceHub'))
            result=run(compile_guest(root,'DevicesTrampoline',source),root)
            if result['exitCode']!=42:print('FD TEST',result['exitCode'],json.dumps(result['machTraps'][-12:]))
            self.assertEqual(result['exitCode'],42)
    def test_ordinary_spawn_stops_without_inventing_child(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder);compile_guest(root,'DeviceHub','int main(){return 42;}')
            path=compile_guest(root,'DevicesTrampoline',r'''int main(){int pid=-1;char*argv[]={"child",0},*env[]={0};SPAWN(&pid,"CHILD",0,0,argv,env);return 99;}'''.replace('CHILD',str(root/'DeviceHub')))
            with self.assertRaisesRegex(runtime.ExecutionBlocked,'child creation is not implemented'):run(path,root)
    def test_failed_exec_returns_to_real_caller(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder)
            path=compile_guest(root,'DevicesTrampoline','int main(){char*a[]={"missing",0},*e[]={0};return EXEC("/missing",a,e)==-1?42:90;}')
            result=run(path,root);self.assertEqual(result['exitCode'],42);self.assertEqual(result['execTransitions'],[])
    def test_nondefault_spawn_attributes_stop_by_name(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder);compile_guest(root,'DeviceHub','int main(){return 42;}')
            source=r'''int main(){void*a=0;INIT(&a);FLAGS(&a,0x40);((unsigned char*)a)[16]=1;
            int pid=-1;char*argv[]={"child",0},*env[]={0};SPAWN(&pid,"CHILD",0,&a,argv,env);return 99;}'''.replace('CHILD',str(root/'DeviceHub'))
            with self.assertRaisesRegex(runtime.ExecutionBlocked,'nondefault or unrecognized attributes'):
                run(compile_guest(root,'DevicesTrampoline',source),root)
    def _notify_roundtrip(self,prefix,support):
        with tempfile.TemporaryDirectory() as folder:
            root=self.folder(folder)
            path=compile_guest(root,'notify',r'''int main(){int a=-1,b=-1,c=-1,changed=-1;unsigned long state=99;
            if(REG("self.com.macrun.codex.one",&a)||REG("self.com.macrun.codex.one",&b)||REG("self.com.macrun.codex.two",&c))return 90;
            if(CHECK(a,&changed)||changed!=1||CHECK(a,&changed)||changed)return 91;
            if(CHECK(b,&changed)||changed!=1||CHECK(c,&changed)||changed!=1)return 92;
            if(SET(a,0x123456789UL)||GET(b,&state)||state!=0x123456789UL)return 93;
            if(CHECK(a,&changed)||changed)return 94;
            if(POST("self.com.macrun.codex.one")||POST("self.com.macrun.codex.one"))return 95;
            if(CHECK(a,&changed)||changed!=1||CHECK(a,&changed)||changed||CHECK(b,&changed)||changed!=1)return 96;
            if(CHECK(c,&changed)||changed)return 97;
            if(CANCEL(a)||CHECK(a,&changed)!=2||POST("self.com.macrun.codex.one")||CHECK(b,&changed)||changed!=1)return 98;
            if(CANCEL(b)||CANCEL(c))return 99;return 42;}'''.replace('self.com.macrun',prefix+'com.macrun'))
            result=run(path,root,support);self.assertEqual(result['exitCode'],42)
            if isinstance(support,NotifyFixture):self.assertGreater(len(support.service.events),4)
            return result
    def test_real_notify_self_check_post_state_cancel_and_independent_names(self):
        self._notify_roundtrip('self.',ProcessSupport())
    def test_real_notify_polling_with_explicit_voucher_fixture(self):
        self._notify_roundtrip('',NotifyFixture())
    def test_real_notify_polling_carries_a_native_voucher_to_the_service(self):
        support=NotifyFixture(isolate_vouchers=False)
        result=self._notify_roundtrip('',support)
        self.assertTrue(any(e.get('number')==-70 and e.get('return')==0 for e in result['machTraps']))
        self.assertTrue(any(message['voucher'] and message['bank']=='default_task' for message in support.messages))
        self.assertFalse(any(e.get('fixture')=='no message voucher' for e in result.get('hostCalls',[])))
        self.assertEqual(support.service.tokens,{})

class NotifyContractTests(unittest.TestCase):
    def test_independent_clients_coalesce_and_state_does_not_post(self):
        service=NotifyService();service.register(10,1,'x');service.register(20,1,'x')
        self.assertEqual(service.check(10,1),(0,1));self.assertEqual(service.check(10,1),(0,0))
        service.post('x');service.post('x');self.assertEqual(service.check(10,1),(0,1));self.assertEqual(service.check(20,1),(0,1))
        self.assertEqual(service.check(30,1),(2,0));self.assertEqual(service.cancel(10,1),0);self.assertIn('x',service.names)
        service.cancel(20,1);self.assertNotIn('x',service.names)
    def test_unknown_notify_rpc_stops_by_name(self):
        with self.assertRaisesRegex(ValueError,'asynchronous delivery'):NotifyService().rpc(1,1013,NDR)
    def test_malformed_name_bounds_rejected(self):
        with self.assertRaisesRegex(ValueError,'bounds'):NotifyService().rpc(1,1012,NDR+struct.pack('<II',0,900))
if __name__=='__main__':unittest.main(verbosity=2)
