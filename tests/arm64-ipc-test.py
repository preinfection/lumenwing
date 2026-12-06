"""Actual Apple mach_msg/mach_port/pthread functions on the scoped IPC kernel."""
import importlib.util,os,pathlib,subprocess,sys,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
WSL=pathlib.Path(os.environ.get('LUMENWING_IPC_RUNTIME',ROOT/'wsl'));sys.path.insert(0,str(WSL))
spec=importlib.util.spec_from_file_location('ipc_experiment',WSL/'arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from arm64_ipc import IPCKernel
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e';SYSTEM='/usr/lib/libSystem.B.dylib'
PRELUDE=r'''
typedef unsigned u32;typedef unsigned long u64;
struct msg{u32 bits,size,remote,local,voucher,id;u64 value;unsigned char rest[128];};
struct options{u32 flags,qlimit;u64 reserved;};
#define TASK (*(u32*)N_mach_task_self_)
#define MSG ((int(*)(void*,u32,u32,u32,u32,u32,u32))N_mach_msg)
#define MOD ((int(*)(u32,u32,u32,int))N_mach_port_mod_refs)
#define CREATE ((int(*)(void**,void*,void*(*)(void*),void*))N_pthread_create)
#define JOIN ((int(*)(void*,void**))N_pthread_join)
#define YIELD ((int(*)(void))N_sched_yield)
static u32 port(int send){struct options o={send?16:0,0,0};u32 p=0;
 if(((int(*)(u32,void*,u64,u32*))N_mach_port_construct)(TASK,&o,0,&p))return 0;return p;}
static int send(u32 p,u64 value){struct msg m={19,32,p,0,0,123,value};return MSG(&m,1,32,0,0,0,0);}
static int recv(u32 p,struct msg*m,u32 flags,u32 timeout){return MSG(m,2|flags,0,sizeof(*m),p,timeout,0);}
'''
SYMBOLS=['_mach_msg','_mach_port_construct','_mach_task_self_','_mach_port_mod_refs','_pthread_create','_pthread_join','_sched_yield',
         '_mach_port_allocate','_mach_port_insert_right','_mach_port_insert_member','_mach_port_extract_member']
SYMBOLS+=['_host_create_mach_voucher','_mach_voucher_attr_command','_mach_host_self']
SYMBOLS+=['_mk_timer_create','_mk_timer_destroy','_mk_timer_arm','_mk_timer_arm_leeway','_mk_timer_cancel','_mach_absolute_time','_work_interval_create','_work_interval_notify','_work_interval_destroy','_work_interval_instance_alloc','_work_interval_instance_start','_work_interval_instance_update','_work_interval_instance_finish','_work_interval_instance_get_id','_work_interval_instance_free','_clock_get_time','_host_get_clock_service','_mach_host_self']
SYMBOLS+=['_mach_generate_activity_id']
SYMBOLS+=['_bootstrap_look_up','_bootstrap_port']
SYMBOLS+=['_mach_port_guard','_mach_port_unguard','_mach_port_destruct','_mach_port_get_context']
SYMBOLS+=['_task_name_for_pid','_getpid','_mach_port_deallocate']
SYMBOLS+=['_mach_port_get_refs','_mach_port_get_attributes','_mach_port_set_attributes','_mach_port_request_notification']
def guest(source,service=False,timeout_us=30000000,symbols=()):
    from dyld_cache import Cache
    with Cache(CACHE) as cache:defines=''.join(f'#define N{n} {cache.lookup(SYSTEM,n):#x}ULL\n' for n in (*SYMBOLS,*symbols))
    with tempfile.TemporaryDirectory() as folder:
        root=pathlib.Path(folder);(root/'main.c').write_text(defines+PRELUDE+source)
        subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector','-Wl,-e,_main',str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True,text=True)
        # Explicit kernel-service fixture; no Apple client routine is bridged.
        if service:
            import arm64_ipc
            original=arm64_ipc.IPCKernel
            class Service(original):
                def __init__(self,*a,**k):
                    super().__init__(*a,**k)
                    name=self.new_port('service',send=True,handler=lambda m:dict(id=m['id']+100,body=m['body']))
                    assert name==0x2003
            arm64_ipc.IPCKernel=Service
        try:
            return runtime.run_image(root/'main',library_root=root,host_bridge=True,shared_cache=CACHE,unsigned_pac=True,native_runtime=True,
                                     memory_mb=2048,instructions=10**11,timeout_us=timeout_us)
        finally:
            if service:arm64_ipc.IPCKernel=original
class RealIPC(unittest.TestCase):
    def test_native_thread_suspend_counts_and_self_suspend(self):
        result=guest(r'''
#define SUSPEND ((int(*)(u32))N_thread_suspend)
#define RESUME ((int(*)(u32))N_thread_resume)
static volatile int phase;
static void* worker(void*arg) {
    phase=1;
    u32 self=((u32(*)(void))N_mach_thread_self)();
    if(SUSPEND(self))return (void*)1;
    phase=2;
    return 0;
}
int main(void) {
    void* t=0;
    if(CREATE(&t,0,worker,0))return 90;
    u32 port=((u32(*)(void*))N_pthread_mach_thread_np)(t);
    if(!port||SUSPEND(port)||SUSPEND(port))return 91;
    YIELD();if(phase)return 92;
    if(RESUME(port))return 93;
    YIELD();if(phase)return 94;
    if(RESUME(port))return 95;
    YIELD();if(phase!=1)return 96;
    if(RESUME(port))return 97;
    void* status=(void*)2;
    if(JOIN(t,&status)||status||phase!=2)return 98;
    if(RESUME(((u32(*)(void))N_mach_thread_self)())!=5)return 99;
    return 42;
}''',symbols=('_thread_suspend','_thread_resume','_mach_thread_self','_pthread_mach_thread_np'))
        self.assertEqual(result.get('exitCode'),42,str(result.get('error')))

    def test_task_name_for_self_is_restricted_refcounted_and_not_a_control_port(self):
        r=guest(r'''int main(){
          int(*name)(u32,int,u32*)=(void*)N_task_name_for_pid;
          int(*drop)(u32,u32)=(void*)N_mach_port_deallocate;
          int pid=((int(*)(void))N_getpid)();u32 a=0,b=0,c=0,d=0,bad=123;
          if(name(TASK,pid,&a)||!a||a==TASK||name(TASK,pid,&b)||a!=b)return 91;
          if(name(a,pid,&bad)!=5||bad)return 92;
          bad=123;if(name(0,pid,&bad)!=5||bad)return 93;
          bad=123;if(name(TASK,-1,&bad)!=5||bad)return 94;
          if(drop(TASK,a)||name(TASK,pid,&c)||c!=b)return 95;
          if(drop(TASK,b)||drop(TASK,c)||name(TASK,pid,&d)||!d||d==a)return 96;
          if(name(TASK,pid,0))return 97; /* xnu ignores failed copyout */
          return 42;}''')
        self.assertEqual(r['exitCode'],42)

    def test_real_bootstrap_returns_windowserver_send_right(self):
        r=guest(r'''int main(){u32 p=0;int r=((int(*)(u32,const char*,u32*))N_bootstrap_look_up)(*(u32*)N_bootstrap_port,"com.apple.windowserver.active",&p);return r?r:p?42:90;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_port_guard_unguard_and_guarded_destruct(self):
        r=guest(r'''int main(){u32 p=port(1);
        int(*guard)(u32,u32,u64,int)=(void*)N_mach_port_guard;
        int(*unguard)(u32,u32,u64)=(void*)N_mach_port_unguard;
        u64 context=99;int(*get)(u32,u32,u64*)=(void*)N_mach_port_get_context;
        if(guard(TASK,p,0x12345678,1)||get(TASK,p,&context)||context||unguard(TASK,p,0x12345678))return 90;
        if(guard(TASK,p,0x87654321,0))return 91;
        if(get(TASK,p,&context)||context!=0x87654321)return 93;
        return ((int(*)(u32,u32,int,u64))N_mach_port_destruct)(TASK,p,-1,0x87654321)?92:42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_bootstrap_unknown_service(self):
        r=guest(r'''int main(){u32 p=0;int r=((int(*)(u32,const char*,u32*))N_bootstrap_look_up)(*(u32*)N_bootstrap_port,"org.macrun.no-such-service",&p);return r==1102&&!p?42:90;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_activity_id_ranges_validation_and_copyout(self):
        r=guest(r'''int main(){int(*gen)(u32,int,u64*)=(void*)N_mach_generate_activity_id;u64 a=0,b=0,c=0;
        if(gen(0,3,&a)||!a||gen(0xffffffff,2,&b)||b!=a+3)return 90;
        if(gen(TASK,0,&c)!=4||gen(TASK,17,&c)!=4||gen(TASK,-1,&c)!=4||c)return 91;
        if(gen(TASK,4,0)!=14||gen(TASK,1,&c)||c!=b+6)return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_os_trace_zero_timeout_context_trailer_poll(self):
        r=guest(r'''int main(){u32 p=port(1);struct msg m={0};m.value=99;
        if(recv(p,&m,0x4000100,0)!=0x10004003||m.value!=99)return 90;return 42;}''')
        self.assertEqual(r['exitCode'],42)
        self.assertTrue(any(e.get('options')=='0x404000102' and e.get('timeoutMs')==0 for e in r['machTraps']))
    def test_fifo_send_receive_and_trailer(self):
        r=guest(r'''int main(){u32 p=port(1);struct msg m={0};if(!p)return 90;
        for(int i=1;i<=3;i++)if(send(p,i))return 91;
        for(int i=1;i<=3;i++){if(recv(p,&m,0x100,0)||m.value!=i||m.local!=p||m.remote||m.id!=123||m.bits!=0x1100)return 92;
        if(*(u32*)(m.rest)!=0||*(u32*)(m.rest+4)!=8)return 93;}return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_receive_blocks_then_other_real_pthread_sends(self):
        r=guest(r'''static u32 p;static void*worker(void*a){return (void*)(long)send(p,77);}
        int main(){p=port(1);void*t=0,*v=(void*)9;struct msg m={0};if(CREATE(&t,0,worker,0))return 90;
        if(recv(p,&m,0,0)||m.value!=77||JOIN(t,&v)||v)return 91;return 42;}''')
        self.assertEqual(r['exitCode'],42)
        waits=[e for e in r['machTraps'] if e.get('action')=='block' and e.get('wait',{}).get('on')=='mach_receive']
        self.assertEqual(len(waits),1)
        self.assertTrue(any(e.get('resumedWith')==0 and e.get('receiveName') for e in r['machTraps']))
    def test_timed_receive_waits_and_expires(self):
        r=guest('int main(){struct msg m={0};return recv(port(1),&m,0x100,3)==0x10004003?42:90;}')
        self.assertEqual(r['exitCode'],42)
        self.assertTrue(any(e.get('resumedWith')==0x10004003 for e in r['machTraps']))
    def test_no_timeout_no_runnable_thread_stops_honestly(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Every guest thread is blocked'):
            guest('int main(){struct msg m={0};return recv(port(1),&m,0,0);}')
    def test_send_once_reply_right_transfers_and_is_consumed(self):
        r=guest(r'''int main(){u32 server=port(1),reply=port(0);struct msg m={19|(21<<8),32,server,reply,0,456,11};
        if(MSG(&m,1,32,0,0,0,0)||recv(server,&m,0x100,0)||m.remote!=reply||(m.bits&255)!=18)return 90;
        m.bits=18;m.remote=reply;m.local=0;m.value=22;
        if(MSG(&m,1,32,0,0,0,0)||MSG(&m,1,32,0,0,0,0)!=0x1000000a)return 91;
        if(recv(reply,&m,0x100,0)||m.value!=22||m.bits!=0x1200)return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_port_descriptor_copy_send(self):
        r=guest(r'''struct complex{u32 bits,size,remote,local,voucher,id,count,name,pad;unsigned short pad2;unsigned char disposition,type;u64 value;};
        int main(){u32 p=port(1),q=port(1);struct complex m={0x80000013,48,p,0,0,789,1,q,0,0,19,0,33};
        struct msg out={0};if(MSG(&m,1,48,0,0,0,0)||recv(p,&out,0x100,0))return 90;
        struct complex*c=(void*)&out;if(c->name!=q||c->disposition!=17||c->value!=33)return 91;
        if(MOD(TASK,q,0,-1)||MOD(TASK,q,0,-1)||send(q,1)!=0x1000000a)return 92;
        if(MOD(TASK,q,1,0))return 93;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_out_of_line_port_array(self):
        r=guest(r'''
        struct __attribute__((packed,aligned(4))) ports_message {
            u32 bits,size,remote,local,voucher,id,count;
            u64 address;
            unsigned char deallocate,copy,disposition,kind;
            u32 entries,value;
        };
        int main(void) {
            u32 destination=port(1),right=port(1),names[]={right,0,0xffffffff,right};
            struct ports_message m={0x80000013,sizeof(m),destination,0,0,789,1,
                                    (u64)names,0,1,17,2,4,42};
            if (MSG(&m,1,sizeof(m),0,0,0,0)!=0x1000000a) return 90;
            m.disposition=19;
            if (MSG(&m,1,sizeof(m),0,0,0,0)) return 91;
            names[0]=0;
            struct msg out={0};
            if (recv(destination,&out,0x100,0)) return 92;
            struct ports_message *received=(void *)&out;
            if (received->size!=sizeof(m)||received->address==(u64)names||
                received->count!=1||received->disposition!=17||received->kind!=2||
                received->copy!=1||received->deallocate!=1||received->entries!=4||
                received->value!=42) return 93;
            u32 *copied=(void *)received->address;
            if (copied[0]!=right||copied[1]||copied[2]!=0xffffffff||copied[3]!=right) return 94;
            if (MOD(TASK,right,0,-3)||send(right,1)!=0x1000000a) return 95;
            m.address=0;m.entries=0;
            if (MSG(&m,1,sizeof(m),0,0,0,0)||recv(destination,&out,0x100,0)) return 96;
            if (received->address||received->entries||received->value!=42) return 97;
            return 42;
        }''')
        self.assertEqual(r.get('exitCode'),42,str(r.get('error')))
    def test_native_exception_port_has_a_send_right_and_immovable_receive_right(self):
        r=guest(r'''
        struct desc{u32 name,pad;unsigned short pad2;unsigned char disposition,kind;};
        struct complex{u32 bits,size,remote,local,voucher,id,count;struct desc port;};
        int main(void) {
            u32 receiver=port(1),protected=0;
            struct options opts={0x8010,0,0};
            int (*construct)(u32,void*,u64,u32*)=(void*)N_mach_port_construct;
            if (construct(TASK,&opts,0,&protected)||!protected) return 90;
            struct complex move={0x80000013,sizeof(move),receiver,0,0,789,1,{protected,0,0,16,0}};
            if (MSG(&move,1,sizeof(move),0,0,0,0)!=0x1000000a) return 91;
            struct msg out={0};
            if (recv(receiver,&out,0x100,0)!=0x10004003) return 92;
            if (send(protected,42)||recv(protected,&out,0x100,0)||out.value!=42) return 93;
            return 42;
        }''')
        self.assertEqual(r.get('exitCode'),42,str(r.get('error')))
    def test_oversize_large_preserves_message(self):
        r=guest(r'''int main(){u32 p=port(1);struct msg m={0};if(send(p,44))return 90;
        m.local=0;
        if(MSG(&m,2|4|8|0x100,0,24,p,0,0)!=0x10004004||m.size!=32||m.local!=p)return 91;
        if(recv(p,&m,0x100,0)||m.value!=44)return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_oversize_discard_releases_transferred_rights(self):
        r=guest(r'''
        struct desc{u32 name,pad;unsigned short pad2;unsigned char disposition,kind;};
        struct complex{u32 bits,size,remote,local,voucher,id,count;struct desc ports[2];};
        int main(){
            u32 destination=port(1),reply=port(0),sole_send=port(1),receive=port(1),notice=port(0);
            int(*request)(u32,u32,int,u32,u32,u32,u32*)=(void*)N_mach_port_request_notification;
            u32 previous=99;
            if(request(TASK,sole_send,70,1,notice,21,&previous)||previous)return 90;
            if(send(receive,7))return 91;
            struct complex m={0x80001513,sizeof(m),destination,reply,0,789,2,
                {{sole_send,0,0,17,0},{receive,0,0,16,0}}};
            if(MSG(&m,1,sizeof(m),0,0,0,0))return 92;
            struct msg out={0};out.rest[0]=0xa5;
            if(MSG(&out,2|0x100,0,32,destination,0,0)!=0x10004004)return 93;
            if(out.size!=24||out.remote||out.local!=destination||out.voucher||out.id!=789||
               out.value!=((u64)8<<32)||out.rest[0]!=0xa5)return 94;
            if(recv(destination,&out,0x100,0)!=0x10004003)return 95;
            if(recv(reply,&out,0x100,0)||out.id!=71||out.size!=24||out.bits!=0x1200)return 96;
            if(recv(notice,&out,0x100,0)||out.id!=70||*(u32*)out.rest!=1)return 97;
            if(send(receive,8)!=0x10000003)return 98;
            if(send(destination,9)||recv(destination,&out,0x100,0)||out.value!=9)return 99;
            return 42;
        }''')
        self.assertEqual(r['exitCode'],42)
    def test_full_queue_zero_send_timeout_preserves_rights(self):
        r=guest(r'''int main(){u32 p=port(1);struct msg m={17,32,p,0,0,123,8};
        for(int i=0;i<5;i++)if(send(p,i))return 90;
        if(MSG(&m,1|16,32,0,0,0,0)!=0x10000004)return 91;
        if(recv(p,&m,0x100,0)||send(p,9))return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_port_death_wakes_blocked_receiver(self):
        r=guest(r'''static u32 p;static void*worker(void*a){struct msg m={0};return (void*)(long)recv(p,&m,0,0);}
        int main(){p=port(1);void*t=0,*v=0;if(CREATE(&t,0,worker,0))return 90;YIELD();
        if(MOD(TASK,p,1,-1)||JOIN(t,&v)||(long)v!=0x10004009)return 91;
        if(send(p,3)!=0x10000003)return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_virtual_service_handler_combined_rpc(self):
        r=guest(r'''int main(){u32 reply=port(0);struct msg m={19|(21<<8),32,0x2003,reply,0,100,88};
        if(MSG(&m,3,32,sizeof m,reply,0,0)||m.id!=200||m.value!=88||m.local!=reply)return 90;return 42;}''',service=True)
        self.assertEqual(r['exitCode'],42)
    def test_portset_allocate_membership_receive_and_extract(self):
        r=guest(r'''int main(){u32 ps=0,p=0;struct msg m={0};
        if(((int(*)(u32,u32,u32*))N_mach_port_allocate)(TASK,3,&ps))return 90;
        if(((int(*)(u32,u32,u32*))N_mach_port_allocate)(TASK,1,&p))return 91;
        if(((int(*)(u32,u32,u32,u32))N_mach_port_insert_right)(TASK,p,p,20))return 92;
        if(((int(*)(u32,u32,u32))N_mach_port_insert_member)(TASK,p,ps)||send(p,55))return 93;
        if(recv(ps,&m,0x100,0)||m.local!=p||m.value!=55)return 94;
        if(((int(*)(u32,u32,u32))N_mach_port_extract_member)(TASK,p,ps)||send(p,66))return 95;
        if(recv(ps,&m,0x100,0)!=0x10004003||recv(p,&m,0x100,0)||m.value!=66)return 96;
        if(MOD(TASK,ps,3,-1))return 97;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_blocked_portset_receive_wakes_on_member_send(self):
        r=guest(r'''static u32 p;static void*worker(void*a){return (void*)(long)send(p,77);}
        int main(){u32 ps=0;p=port(1);void*t=0,*v=0;struct msg m={0};
        if(((int(*)(u32,u32,u32*))N_mach_port_allocate)(TASK,3,&ps)||((int(*)(u32,u32,u32))N_mach_port_insert_member)(TASK,p,ps))return 90;
        if(CREATE(&t,0,worker,0)||recv(ps,&m,0,0)||m.local!=p||m.value!=77||JOIN(t,&v)||v)return 91;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_bank_create_and_source_backed_attribute_results(self):
        r=guest(r'''int main(){u32 recipe[4]={3,610,0,0},voucher=0,host=((u32(*)(void))N_mach_host_self)();
        if(((int(*)(u32,void*,u32,u32*))N_host_create_mach_voucher)(host,recipe,16,&voucher)||!voucher)return 90;
        int(*cmd)(u32,u32,u32,void*,u32,void*,u32*)=(void*)N_mach_voucher_attr_command;u32 value=0,n=4;
        if(cmd(voucher,3,3,0,0,&value,&n)||n!=4||value!=~0u)return 91;
        unsigned char token[96];n=96;if(cmd(voucher,3,2,0,0,token,&n)!=14)return 92;
        n=1;if(cmd(voucher,3,1,0,0,&value,&n)!=3)return 93;
        return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_unsupported_voucher_recipe_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Voucher recipe key=7'):
            guest(r'''int main(){u32 recipe[4]={7,211,0,0},voucher=0,host=((u32(*)(void))N_mach_host_self)();
            return ((int(*)(u32,void*,u32,u32*))N_host_create_mach_voucher)(host,recipe,16,&voucher);}''')
    def test_real_mach_timer_arms_and_wakes_receive_with_exact_message(self):
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
        u64 now=((u64(*)(void))N_mach_absolute_time)();
        if(!timer||((int(*)(u32,u64))N_mk_timer_arm)(timer,now+3000000))return 90;
        if(recv(timer,&m,0,0)||m.id||m.size!=48||m.value||*(u64*)m.rest||*(u64*)(m.rest+8))return 91;
        if(((int(*)(u32))N_mk_timer_destroy)(timer))return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_oversize_discard_accepts_a_kernel_message_without_a_voucher(self):
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
        u64 now=((u64(*)(void))N_mach_absolute_time)();
        if(!timer||((int(*)(u32,u64))N_mk_timer_arm)(timer,now+3000000))return 90;
        if(MSG(&m,2,0,32,timer,0,0)!=0x10004004||m.id||m.size!=24||m.local!=timer)return 91;
        if(recv(timer,&m,0x100,0)!=0x10004003)return 92;
        return ((int(*)(u32))N_mk_timer_destroy)(timer)?93:42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_timer_arm_leeway_wakes_receive_with_exact_message(self):
        # r58: real UpdateCycle arms its timer this way, flags 1, leeway 0.
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
        u64 now=((u64(*)(void))N_mach_absolute_time)();
        if(!timer||((int(*)(u32,u64,u64,u64))N_mk_timer_arm_leeway)(timer,1,now+3000000,0))return 90;
        if(recv(timer,&m,0,0)||m.id||m.size!=48||m.value||*(u64*)m.rest||*(u64*)(m.rest+8))return 91;
        if(((int(*)(u32))N_mk_timer_destroy)(timer))return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_a_port_destroyed_request_hands_the_receive_right_over_with_its_messages(self):
        # xnu ipc_port_destroy. The right arrives in message id 69, complex, one port descriptor, MOVE_RECEIVE, and what was queued in it comes along.
        r=guest(r'''struct full{u32 bits,size,remote,local,voucher,id;u32 count;u32 name,pad;unsigned short pad2;unsigned char disp,kind;unsigned char rest[128];};
        int main(){u32 p=port(1),n=port(0),previous=9;if(!p||!n)return 90;
        if(send(p,77))return 91;
        if(((int(*)(u32,u32,int,u32,u32,u32,u32*))N_mach_port_request_notification)(TASK,p,69,0,n,21,&previous)||previous)return 92;
        if(MOD(TASK,p,1,-1))return 93;
        struct full f;if(MSG(&f,2,0,sizeof(f),n,0,0))return 94;
        if(f.id!=69||!(f.bits&0x80000000)||f.count!=1||f.disp!=16||!f.name)return 95;
        struct msg m;if(recv(f.name,&m,0,0))return 96;
        if(m.id!=123||m.value!=77)return 97;
        if(MOD(TASK,f.name,1,-1))return 98;
        return 42;}''')
        self.assertEqual(r['exitCode'],42,r.get('error'))
    def test_real_work_interval_create_notify_destroy(self):
        # r58: real AppKit creates one as a scroll begins (flags 0x30000000).
        r=guest(r'''int main(){void*interval=0,*other=0;
        if(((int(*)(void**,u32))N_work_interval_create)(&interval,0x30000000)||!interval)return 90;
        if(((int(*)(void**,u32))N_work_interval_create)(&other,0x30000000)||!other||((u64*)other)[1]==((u64*)interval)[1])return 91;
        if(((int(*)(void*,u64,u64,u64,u64,u32))N_work_interval_notify)(interval,1,2,3,4,0))return 92;
        if(((int(*)(void*))N_work_interval_destroy)(interval))return 93;
        if(((int(*)(void*))N_work_interval_destroy)(other))return 94;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_work_interval_instance_start_update_finish(self):
        # r58: real AppKit's PerfRegulatorStart starts an instance right after creating the interval.
        r=guest(r'''int main(){void*interval=0;
        if(((int(*)(void**,u32))N_work_interval_create)(&interval,0x30000000)||!interval)return 90;
        void*one=((void*(*)(void*))N_work_interval_instance_alloc)(interval);if(!one)return 91;
        if(((u64(*)(void*))N_work_interval_instance_get_id)(one))return 92;
        if(((int(*)(void*))N_work_interval_instance_start)(one))return 93;
        u64 id=((u64(*)(void*))N_work_interval_instance_get_id)(one);if(!id)return 94;
        if(((int(*)(void*))N_work_interval_instance_update)(one))return 95;
        if(((int(*)(void*))N_work_interval_instance_finish)(one))return 96;
        if(((int(*)(void*))N_work_interval_instance_start)(one))return 97;
        if(((u64(*)(void*))N_work_interval_instance_get_id)(one)==id)return 98;
        ((void(*)(void*))N_work_interval_instance_free)(one);
        if(((int(*)(void*))N_work_interval_destroy)(interval))return 99;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_clock_get_time_on_the_system_and_calendar_clocks(self):
        r=guest(r'''int main(){u32 host=((u32(*)(void))N_mach_host_self)(),system=0,calendar=0;struct{u32 s;int n;}a={0},b={0},c={0};
        if(((int(*)(u32,int,u32*))N_host_get_clock_service)(host,0,&system)||!system)return 90;
        if(((int(*)(u32,int,u32*))N_host_get_clock_service)(host,1,&calendar)||!calendar)return 91;
        if(((int(*)(u32,void*))N_clock_get_time)(system,&a))return 92;
        if(((int(*)(u32,void*))N_clock_get_time)(system,&b))return 93;
        if(b.s<a.s||(b.s==a.s&&b.n<a.n))return 94;
        if(((int(*)(u32,void*))N_clock_get_time)(calendar,&c))return 95;
        if(c.s<1700000000u)return 96;
        return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_timer_leeway_accepts_additional_flag_bits(self):
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
        u64 flags[]={0,1,3,0xffffffffffffffffUL};
        if(!timer)return 90;
        for(int i=0;i<4;i++){
            if(((int(*)(u32,u64,u64,u64))N_mk_timer_arm_leeway)(timer,flags[i],1,1000))return 91;
            if(recv(timer,&m,0x100,0)||m.id||m.size!=48)return 92;
        }
        return ((int(*)(u32))N_mk_timer_destroy)(timer)?93:42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_timer_cancel_returns_armed_deadline_and_no_message(self):
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();u64 deadline=((u64(*)(void))N_mach_absolute_time)()+1000000000,out=0;struct msg m={0};
        if(((int(*)(u32,u64))N_mk_timer_arm)(timer,deadline)||((int(*)(u32,u64*))N_mk_timer_cancel)(timer,&out)||out!=deadline)return 90;
        if(recv(timer,&m,0x100,0)!=0x10004003)return 91;
        out=99;if(((int(*)(u32,u64*))N_mk_timer_cancel)(timer,&out)||out)return 92;return 42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_timer_rearm_preserves_both_unread_expirations(self):
        """XNU sends each expiration; rearming/cancelling never consumes an already queued message."""
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();u64 out=99;struct msg m={0};
        if(!timer)return 90;
        if(((int(*)(u32,u64))N_mk_timer_arm)(timer,1))return 91;
        if(((int(*)(u32,u64))N_mk_timer_arm)(timer,1))return 92;
        if(((int(*)(u32,u64*))N_mk_timer_cancel)(timer,&out)||out)return 93;
        for(int i=0;i<2;i++)if(recv(timer,&m,0x100,0)||m.id||m.size!=48||m.value||*(u64*)m.rest||*(u64*)(m.rest+8))return 94;
        if(recv(timer,&m,0x100,0)!=0x10004003)return 95;
        return ((int(*)(u32))N_mk_timer_destroy)(timer)?96:42;}''')
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_port_get_refs_counts_each_kind_of_right(self):
        r=guest(r'''int main(){int(*refs)(u32,u32,u32,u32*)=(void*)N_mach_port_get_refs;u32 n=99;
        u32 p=port(1);if(!p)return 90;
        if(refs(TASK,p,0,&n)||n!=1)return 91;                     /* send: one user reference */
        if(refs(TASK,p,1,&n)||n!=1)return 92;                     /* receive */
        if(refs(TASK,p,2,&n)||n!=0)return 93;                     /* no send-once right held */
        if(refs(TASK,p,3,&n)||n!=0)return 94;                     /* not a port set */
        if(MOD(TASK,p,0,1))return 95;
        if(refs(TASK,p,0,&n)||n!=2)return 96;                     /* send: now two */
        if(refs(TASK,0,0,&n)||n!=0)return 97;                     /* a null name holds no send rights */
        if(refs(TASK,0,1,&n)!=17)return 98;                       /* or receive: KERN_INVALID_RIGHT */
        if(refs(TASK,0x7ffff03,0,&n)!=15)return 99;               /* no such name: KERN_INVALID_NAME */
        return refs(TASK,p,9,&n)==18?42:100;}''')                 # right out of range: KERN_INVALID_VALUE
        self.assertEqual(r['exitCode'],42)
    def test_real_mach_port_get_attributes_reads_the_queue_limit(self):
        r=guest(r'''int main(){int(*get)(u32,u32,int,u32*,u32*)=(void*)N_mach_port_get_attributes;int(*set)(u32,u32,int,u32*,u32)=(void*)N_mach_port_set_attributes;
        u32 p=port(1),limit=0,count=1;if(!p)return 90;
        if(get(TASK,p,1,&limit,&count)||count!=1||limit!=5)return 91;       /* MACH_PORT_QLIMIT_DEFAULT */
        limit=9;if(set(TASK,p,1,&limit,1))return 92;
        limit=0;count=1;if(get(TASK,p,1,&limit,&count)||limit!=9)return 93;
        count=1;if(get(TASK,0,1,&limit,&count)!=17)return 94;               /* null name: KERN_INVALID_RIGHT */
        count=1;if(get(TASK,0x7ffff03,1,&limit,&count)!=15)return 95;       /* no such name */
        count=0;return get(TASK,p,1,&limit,&count)==5?42:96;}''')           # too small a buffer: KERN_FAILURE
        self.assertEqual(r['exitCode'],42)
    def test_native_dead_name_table_attribute_validates_the_receive_right(self):
        r=guest(r'''int main(){
        int(*set)(u32,u32,int,u32*,u32)=(void*)N_mach_port_set_attributes;
        u32 p=port(1),size=1024;if(!p)return 90;
        if(set(TASK,p,4,&size,1))return 91;
        size=0xffffffff;if(set(TASK,p,4,&size,1))return 92; /* ignored by current XNU */
        if(set(TASK,p,4,&size,0)!=5)return 93;
        if(set(TASK,0,4,&size,1)!=17)return 94;
        return set(TASK,0x7ffff03,4,&size,1)==15?42:95;}''')
        self.assertEqual(r['exitCode'],42,r.get('error'))
    def test_an_idle_app_waits_for_a_timer_over_a_minute_away(self):
        """A real kernel just sleeps: an idle app is not an error, however long until its next timer."""
        r=guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
        u64 start=((u64(*)(void))N_mach_absolute_time)();
        if(!timer||((int(*)(u32,u64))N_mk_timer_arm)(timer,start+1464000000UL))return 90; /* 61 s of 24 MHz mach ticks */
        if(recv(timer,&m,0,0))return 91;
        return ((u64(*)(void))N_mach_absolute_time)()-start>=1464000000UL?42:92;}''',timeout_us=120000000)
        self.assertEqual(r['exitCode'],42,r.get('error'))
    def test_an_idle_wait_past_the_run_budget_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Run time budget ended'):
            guest(r'''int main(){u32 timer=((u32(*)(void))N_mk_timer_create)();struct msg m={0};
            u64 start=((u64(*)(void))N_mach_absolute_time)();
            if(!timer||((int(*)(u32,u64))N_mk_timer_arm)(timer,start+1000000000000UL))return 90;
            recv(timer,&m,0,0);return 91;}''',timeout_us=20000000)
if __name__=='__main__':unittest.main(verbosity=2)
