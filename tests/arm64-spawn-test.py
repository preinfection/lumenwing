"""Real Apple libSystem posix_spawn and waitpid across two real guest processes.

Each child is its own host process with its own kernel and address space. No status is made up: the parent
reads it from the child's real exit. Messages between them are real mach_msg calls in Apple's libSystem, over arm64_task_link.
"""
import importlib.util,os,pathlib,sys,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('process_test',ROOT/'tests'/'arm64-process-test.py')
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
base.SYMBOLS+=['_pipe','_write','_close','_posix_spawn_file_actions_init','_posix_spawn_file_actions_adddup2','_posix_spawn_file_actions_addclose','_posix_spawnattr_setflags','_posix_spawnattr_init','_posix_spawn_file_actions_addinherit_np','_posix_spawn','_waitpid','_getppid','___error','_bootstrap_register','_bootstrap_look_up','_bootstrap_port','_mach_msg','_mach_port_allocate','_mach_port_insert_right','_mach_task_self_','_mach_port_request_notification','_mach_port_mod_refs','_kill','_mach_absolute_time']
base.PRELUDE+=r"""
#define PSPAWN ((int(*)(int*,const char*,void*,void*,char**,char**))N_posix_spawn)
#define WAIT ((int(*)(int,int*,int))N_waitpid)
#define GETPPID ((int(*)(void))N_getppid)
#define KILL ((int(*)(int,int))N_kill)
#define NOW ((unsigned long long(*)(void))N_mach_absolute_time)
#define ERRNO (*((int*(*)(void))N___error)())
#define TASK (*(unsigned*)N_mach_task_self_)
#define BOOT (*(unsigned*)N_bootstrap_port)
#define REGISTER ((int(*)(unsigned,const char*,unsigned))N_bootstrap_register)
#define LOOKUP ((int(*)(unsigned,const char*,unsigned*))N_bootstrap_look_up)
#define MSG ((int(*)(void*,int,unsigned,unsigned,unsigned,unsigned,unsigned))N_mach_msg)
#define PALLOC ((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)
#define PINSERT ((int(*)(unsigned,unsigned,unsigned,int))N_mach_port_insert_right)
#define PIPE ((int(*)(int*))N_pipe)
#define WRITE ((long(*)(int,const void*,unsigned long))N_write)
#define CLOSE ((int(*)(int))N_close)
#define FA_INIT ((int(*)(void**))N_posix_spawn_file_actions_init)
#define FA_DUP2 ((int(*)(void**,int,int))N_posix_spawn_file_actions_adddup2)
#define FA_CLOSE ((int(*)(void**,int))N_posix_spawn_file_actions_addclose)
#define FA_INHERIT ((int(*)(void**,int))N_posix_spawn_file_actions_addinherit_np)
typedef struct{unsigned bits,size,remote,local,voucher;int id;}H;
typedef struct{H h;unsigned count;void*addr;unsigned char dealloc,copy,pad,type;unsigned len;unsigned name,p1;unsigned short p2;unsigned char disp,kind;char text[8];}__attribute__((packed)) Full;
typedef struct{Full m;char trailer[128];}Recv;
typedef struct{H h;char text[8];}Plain;
typedef struct{Plain m;char trailer[128];}PlainRecv;
static int port_with_send(void){unsigned p=0;if(PALLOC(TASK,1,&p)||PINSERT(TASK,p,p,20))return 0;return (int)p;}
static int same(const char*a,const char*b){while(*b)if(*a++!=*b++)return 0;return 1;}
"""
ProcessSupport=base.ProcessSupport;run=base.run;compile_guest=base.compile_guest

class SpawnTests(unittest.TestCase):
    def test_cancel_separate_preview_group(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as name,tempfile.TemporaryDirectory() as registry:
            root=self.folder(name)
            compile_guest(root,'Compiler',r"""int main(void){
                unsigned long long started=NOW();
                if(WRITE(8,"r",1)!=1)return 1;
                while(NOW()-started<480000000ULL)GETPID();
                return 2;
            }""")
            source=r"""int main(void){
                int pid=-1,status=-1,fds[2];void *attr=0,*fa=0;char c=0;
                char *argv[]={"compiler",0},*env[]={0};
                if(PIPE(fds)||INIT(&attr)||FLAGS(&attr,2))return 80;
                if(FA_INIT(&fa)||FA_DUP2(&fa,fds[1],8))return 81;
                if(PSPAWN(&pid,"CHILD",&fa,&attr,argv,env))return 82;
                CLOSE(fds[1]);
                if(READ(fds[0],&c,1)!=1||c!='r')return 83;
                if(KILL(-pid,0)||KILL(-pid,15))return 84;
                if(WAIT(pid,&status,0)!=pid||status!=15)return 85;
                if(KILL(-pid,0)!=-1||ERRNO!=3)return 86;
                return 42;
            }""".replace('CHILD',str(root/'Compiler'))
            with patch.dict(os.environ,LUMENWING_PROC_REGISTRY=registry):
                result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
            self.assertEqual(result['childProcesses'][0]['signal'],15)

    def test_start_suspended_until_parent_continues(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            compile_guest(root,'Child','int main(void){return 42;}')
            source=r'''int main(void){
                void *attr=0;
                char *argv[]={"child",0},*env[]={0};
                int pid=-1,status=-1;
                if(INIT(&attr)||FLAGS(&attr,0x4180))return 1;
                if(PSPAWN(&pid,"CHILD",0,&attr,argv,env))return 2;
                if(WAIT(pid,&status,1)!=0)return 3;
                if(KILL(pid,19))return 4;
                if(WAIT(pid,&status,0)!=pid)return 5;
                return status==(42<<8)?42:6;
            }'''.replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],42,result.get('error'))

    def folder(self,name):
        root=pathlib.Path(name)/'Test.app/Contents/MacOS';root.mkdir(parents=True);return root
    def test_fileport_dup2_inherits_the_open_file_and_rejects_other_ports(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);(root/'data').write_bytes(b'AB')
            compile_guest(root,'Child',r'''int main(void){
                char c=0;
                if(READ(3,&c,1)!=-1)return 60;
                return READ(9,&c,1)==1&&c=='B'?42:61;
            }''')
            source=r'''int main(void){
                int (*make)(int,unsigned*)=(void*)N_fileport_makeport;
                int (*add)(void**,unsigned,int)=(void*)N_posix_spawn_file_actions_add_fileportdup2_np;
                int (*init)(void**)=(void*)N_posix_spawnattr_init;
                int (*flags)(void**,short)=(void*)N_posix_spawnattr_setflags;
                void *attrs=0,*bad=0,*good=0;
                char *argv[]={"child",0},*env[]={0},c=0;
                int fd=OPEN("DATA",0),pid=-1,status=-1;
                unsigned port=0;
                if(fd!=3||READ(fd,&c,1)!=1||c!='A'||make(fd,&port))return 70;
                if(FA_INIT(&bad)||add(&bad,TASK,9)||PSPAWN(&pid,"CHILD",&bad,0,argv,env)!=22||pid!=-1)return 71;
                if(FA_INIT(&good)||add(&good,port,9)||init(&attrs)||flags(&attrs,0x4000))return 72;
                if(PSPAWN(&pid,"CHILD",&good,&attrs,argv,env)||WAIT(pid,&status,0)!=pid)return 73;
                return status==(42<<8)?42:74;
            }'''.replace('DATA',str(root/'data')).replace('CHILD',str(root/'Child'))
            symbols=['_fileport_makeport','_posix_spawn_file_actions_add_fileportdup2_np']
            base.SYMBOLS.extend(symbols)
            try:
                result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:
                del base.SYMBOLS[-len(symbols):]
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_child_is_a_separate_process_with_its_own_exit_status(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            # The view is read-only, so the two prove their identities through argv and the real exit status.
            compile_guest(root,'Child',r"""int shared=1;int main(int argc,char**argv,char**env){
            if(argc!=2||env[0][0]!='K'||env[1])return 90;
            if(shared!=1)return 91;
            int parent=0;for(char*c=argv[1];*c;c++)parent=parent*10+*c-'0';
            if(GETPPID()!=parent||GETPID()==parent)return 92;
            return 1+GETPID()%100;}""")
            source=r"""int shared=1;int main(){int pid=-1,status=-1,n=0,me=GETPID();char text[24],back[24];
            int v=me;while(v){back[n++]='0'+v%10;v/=10;}for(int i=0;i<n;i++)text[i]=back[n-1-i];text[n]=0;
            char*argv[]={"kid",text,0},*env[]={"K=value",0};
            shared=7;
            int e=PSPAWN(&pid,"CHILD",0,0,argv,env);if(e)return 80;if(pid<=0||pid==me)return 81;
            int got=WAIT(pid,&status,0);if(got!=pid)return 82;
            if(status!=(1+pid%100)<<8)return 83;
            if(shared!=7)return 84;
            if(WAIT(pid,&status,0)!=-1||ERRNO!=10)return 85;return 5;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],5,result.get('stderr'))
            [child]=result['childProcesses']
            self.assertNotEqual(child['pid'],os.getpid());self.assertEqual(child['exitCode'],1+child['pid']%100)
    def test_sigkill_from_another_task_ends_it_and_wait_reports_the_signal(self):
        """Measured 2026-12-07: the iOS runtime's datamigrator SIGKILLs a plugin helper; refused, the boot screen stayed at its progress bar.
        The killed child ends itself (its ports released) and the parent's wait reads WIFSIGNALED with signal 9; a second kill finds no process."""
        import unittest.mock as mock
        sys.path.insert(0,str(ROOT/'wsl'));import arm64_codesign
        with tempfile.TemporaryDirectory() as name,tempfile.TemporaryDirectory() as registry:
            root=self.folder(name)
            compile_guest(root,'Spinner',r"""int main(){unsigned long long t=0;for(;;)t+=NOW();return (int)t;}""")
            source=r"""int main(){int pid=-1,status=-1;char*argv[]={"spin",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 80;
            if(KILL(pid,9))return 81;
            if(WAIT(pid,&status,0)!=pid)return 82;
            if(status!=9)return 83;
            if(KILL(pid,9)!=-1||ERRNO!=3)return 84;return 7;}""".replace('CHILD',str(root/'Spinner'))
            with mock.patch.dict(os.environ,{'LUMENWING_PROC_REGISTRY':registry}),mock.patch.object(arm64_codesign,'executable_of',lambda pid:str(root/'Spinner')):
                result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],7,result.get('stderr'))
            [child]=result['childProcesses'];self.assertEqual(child['signal'],9)
            self.assertEqual([n for n in os.listdir(registry) if 'kill' in n],[]) # the request was taken
    def test_missing_executable_leaves_no_child(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            source=r"""int main(){int pid=-1,status=0;char*argv[]={"none",0},*env[]={0};
            int e=PSPAWN(&pid,"MISSING",0,0,argv,env);if(e!=2)return 70;
            if(WAIT(-1,&status,0)!=-1||ERRNO!=10)return 71;return 6;}""".replace('MISSING',str(root/'Missing'))
            self.assertEqual(run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))['exitCode'],6)
    def test_two_children_and_a_shared_descriptor(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);(root/'data').write_bytes(b'AB')
            compile_guest(root,'Child',r"""int main(int argc,char**argv){char c=0;if(argc!=2)return 60;
            if(argv[1][0]=='r'){if(READ(3,&c,1)!=1)return 61;return c=='B'?11:62;}return 12;}""")
            source=r"""int main(){int a=-1,b=-1,status=0,seen=0;char c=0;char*one[]={"k","read",0},*two[]={"k","x",0},*env[]={0};
            int fd=OPEN("DATA",0);if(fd!=3||READ(fd,&c,1)!=1||c!='A')return 50;
            if(PSPAWN(&a,"CHILD",0,0,one,env)||PSPAWN(&b,"CHILD",0,0,two,env))return 51;if(a==b)return 52;
            for(int i=0;i<2;i++){int got=WAIT(-1,&status,0);
              if(got==a&&status==(11<<8))seen|=1;else if(got==b&&status==(12<<8))seen|=2;else return 53;}
            return seen==3?7:54;}""".replace('DATA',str(root/'data')).replace('CHILD',str(root/'Child'))
            self.assertEqual(run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))['exitCode'],7)
    def test_child_that_stops_stops_the_parent_by_name(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);(root/'Bad').write_bytes(b'\xcf\xfa\xed\xfe'+(0x100000c).to_bytes(4,'little')+bytes(4)+(2).to_bytes(4,'little')+bytes(16));(root/'Bad').chmod(0o755)
            source=r"""int main(){int pid=-1,status=0;char*argv[]={"bad",0},*env[]={0};
            if(PSPAWN(&pid,"BAD",0,0,argv,env))return 40;WAIT(pid,&status,0);return 41;}""".replace('BAD',str(root/'Bad'))
            with self.assertRaises(base.runtime.ExecutionBlocked) as caught:run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertIn('stopped',str(caught.exception));self.assertIn('Bad',str(caught.exception))
    def test_messages_rights_and_memory_cross_between_tasks(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            compile_guest(root,'Child',r"""int main(){unsigned svc=0,reply=port_with_send(),mine=port_with_send();if(!reply||!mine)return 60;
            if(LOOKUP(BOOT,"com.macrun.test.echo",&svc)||!svc)return 61;
            static char blob[5000];for(int i=0;i<5000;i++)blob[i]=(char)(i*7);
            Full m;for(unsigned i=0;i<sizeof m;i++)((char*)&m)[i]=0;
            m.h.bits=0x80000000|19|(21<<8);m.h.size=sizeof m;m.h.remote=svc;m.h.local=reply;m.h.id=1234;
            m.count=2;m.addr=blob;m.copy=1;m.type=1;m.len=5000;m.name=mine;m.disp=20;
            m.text[0]='h';m.text[1]='i';
            int e=MSG(&m,1,sizeof m,0,0,0,0);if(e)return 62;
            PlainRecv r;e=MSG(&r,2,0,sizeof r,reply,0,0);if(e)return 63;
            if(r.m.h.id!=1334||!same(r.m.text,"back"))return 64;
            e=MSG(&r,2,0,sizeof r,mine,0,0);if(e)return 65;
            if(r.m.h.id!=77||!same(r.m.text,"pushed"))return 66;
            return 33;}""")
            source=r"""int main(){unsigned svc=port_with_send();if(!svc)return 50;
            if(REGISTER(BOOT,"com.macrun.test.echo",svc))return 51;
            int pid=-1,status=0,me=GETPID();char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 52;
            Recv r;int e=MSG(&r,2|(3<<24),0,sizeof r,svc,0,0);if(e)return 53; /* MACH_RCV_TRAILER_AUDIT, for the sender's real PID. */
            Full*m=&r.m;if(m->h.id!=1234||!(m->h.bits&0x80000000)||m->count!=2||(m->h.bits&0x1f)!=18)return 54;
            if(m->len!=5000||!m->addr)return 55;for(int i=0;i<5000;i++)if(((char*)m->addr)[i]!=(char)(i*7))return 56;
            if(!same(m->text,"hi")||m->disp!=17||!m->name)return 57;
            if(*(int*)(&((char*)&r)[((m->h.size+3)&~3)+20+20])!=pid)return 58;
            Plain p;for(unsigned i=0;i<sizeof p;i++)((char*)&p)[i]=0;
            p.h.bits=18;p.h.size=sizeof p;p.h.remote=m->h.remote;p.h.id=m->h.id+100;p.text[0]='b';p.text[1]='a';p.text[2]='c';p.text[3]='k';
            if(MSG(&p,1,sizeof p,0,0,0,0))return 59;
            unsigned kept=m->name;
            for(unsigned i=0;i<sizeof p;i++)((char*)&p)[i]=0;
            p.h.bits=19;p.h.size=sizeof p;p.h.remote=kept;p.h.id=77;p.text[0]='p';p.text[1]='u';p.text[2]='s';p.text[3]='h';p.text[4]='e';p.text[5]='d';
            if(MSG(&p,1,sizeof p,0,0,0,0))return 44;
            if(WAIT(pid,&status,0)!=pid||status!=(33<<8))return 45;
            p.h.bits=19;p.h.size=sizeof p;p.h.remote=kept;p.h.id=78;
            e=MSG(&p,1,sizeof p,0,0,0,0);if(e!=0x10000003)return 46;
            return me?8:47;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],8,result.get('stderr'))
            self.assertEqual(result['childProcesses'][0]['exitCode'],33)
    def test_moved_receive_right_goes_with_its_messages(self):
        """The shape of the libxpc handshake, measured in arm64_xpc_peer: a client moves a receive right to the server, then sends to it."""
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            compile_guest(root,'Child',r"""int main(){unsigned svc=0,moved=port_with_send();if(!moved)return 60;
            if(LOOKUP(BOOT,"com.macrun.test.moved",&svc))return 61;
            struct{H h;unsigned count;unsigned name,p1;unsigned short p2;unsigned char disp,kind;}__attribute__((packed)) m;
            for(unsigned i=0;i<sizeof m;i++)((char*)&m)[i]=0;
            m.h.bits=0x80000000|19;m.h.size=sizeof m;m.h.remote=svc;m.h.id=0x77303074;m.count=1;m.name=moved;m.disp=16;
            if(MSG(&m,1,sizeof m,0,0,0,0))return 62;
            PlainRecv r;if(MSG(&r,2,0,sizeof r,moved,0,0)!=0x10004002)return 63; /* The receive right has left: RCV_INVALID_NAME. */
            Plain p;for(unsigned i=0;i<sizeof p;i++)((char*)&p)[i]=0;
            p.h.bits=19;p.h.size=sizeof p;p.h.remote=moved;p.h.id=99;p.text[0]='k';
            if(MSG(&p,1,sizeof p,0,0,0,0))return 64;
            return 34;}""")
            source=r"""int main(){unsigned svc=port_with_send();if(!svc)return 50;
            if(REGISTER(BOOT,"com.macrun.test.moved",svc))return 51;
            int pid=-1,status=0;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 52;
            struct{H h;unsigned count;unsigned name,p1;unsigned short p2;unsigned char disp,kind;char trailer[128];}__attribute__((packed)) r;
            if(MSG(&r,2,0,sizeof r,svc,0,0))return 53;
            if(r.h.id!=0x77303074||r.count!=1||r.disp!=16||!r.name)return 54;
            PlainRecv q;if(MSG(&q,2,0,sizeof q,r.name,0,0))return 55;
            if(q.m.h.id!=99||q.m.text[0]!='k')return 56;
            if(WAIT(pid,&status,0)!=pid||status!=(34<<8))return 57;
            return 9;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],9,result.get('stderr'))
    def test_a_port_destroyed_request_travels_with_a_moved_receive_right(self):
        """xnu keeps the request in the port. The mover drops its send and nothing fires. The new owner destroys the right, and it comes home with what was queued in it."""
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            compile_guest(root,'Child',r"""int main(){unsigned svc=0,moved=port_with_send(),n=0,previous=9;if(!moved)return 60;
            if(PALLOC(TASK,1,&n))return 61;
            if(((int(*)(unsigned,unsigned,int,unsigned,unsigned,unsigned,unsigned*))N_mach_port_request_notification)(TASK,moved,69,0,n,21,&previous)||previous)return 62;
            if(LOOKUP(BOOT,"com.macrun.test.pd",&svc))return 63;
            struct{H h;unsigned count;unsigned name,p1;unsigned short p2;unsigned char disp,kind;}__attribute__((packed)) m;
            for(unsigned i=0;i<sizeof m;i++)((char*)&m)[i]=0;
            m.h.bits=0x80000000|19;m.h.size=sizeof m;m.h.remote=svc;m.h.id=0x77303075;m.count=1;m.name=moved;m.disp=16;
            Plain p;for(unsigned i=0;i<sizeof p;i++)((char*)&p)[i]=0;
            p.h.bits=19;p.h.size=sizeof p;p.h.remote=moved;p.h.id=99;p.text[0]='k';
            if(MSG(&p,1,sizeof p,0,0,0,0))return 65;
            if(MSG(&m,1,sizeof m,0,0,0,0))return 64;
            if(((int(*)(unsigned,unsigned,int,int))N_mach_port_mod_refs)(TASK,moved,0,-1))return 66; /* The mover's last send goes, leaving a proxy with nothing. */
            struct{H h;unsigned count;unsigned name,p1;unsigned short p2;unsigned char disp,kind;char trailer[128];}__attribute__((packed)) r;
            if(MSG(&r,2,0,sizeof r,n,0,0))return 67;
            if(r.h.id!=69||!(r.h.bits&0x80000000)||r.count!=1||r.disp!=16||!r.name)return 68;
            PlainRecv q;if(MSG(&q,2,0,sizeof q,r.name,0,0))return 69;
            if(q.m.h.id!=99||q.m.text[0]!='k')return 70;
            return 34;}""")
            source=r"""int main(){unsigned svc=port_with_send();if(!svc)return 50;
            if(REGISTER(BOOT,"com.macrun.test.pd",svc))return 51;
            int pid=-1,status=0;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 52;
            struct{H h;unsigned count;unsigned name,p1;unsigned short p2;unsigned char disp,kind;char trailer[128];}__attribute__((packed)) r;
            if(MSG(&r,2,0,sizeof r,svc,0,0))return 53;
            if(r.h.id!=0x77303075||r.count!=1||r.disp!=16||!r.name)return 54;
            if(((int(*)(unsigned,unsigned,int,int))N_mach_port_mod_refs)(TASK,r.name,1,-1))return 56;
            if(WAIT(pid,&status,0)!=pid||status!=(34<<8))return 57;
            return 9;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],9,result.get('stderr'))
    def test_an_exec_request_from_another_copy_of_the_module_still_leaves_for_the_new_image(self):
        """Measured on r77: run as a script, this module existed twice, and a launched service's request was taken for a stop. The chain must know it by name, and the script must run the imported copy."""
        import importlib.util,types
        path=ROOT/'wsl'/'arm64_process.py'
        loaded=[]
        for name in ('copy_one','copy_two'):
            loader=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(loader);loader.loader.exec_module(module);loaded.append(module)
        first,second=loaded;calls=[]
        def run_one(where,process_support=None,**options):
            calls.append(str(where))
            if len(calls)==1:
                try:raise second.ExecRequest('/new/image','/guest/image',('image',),{})
                except ValueError as error:raise ValueError(str(error)) from error
            return dict(status='completed',exitCode=0)
        process=first.ProcessSupport(spawn_children=False);process.kernel=types.SimpleNamespace(files={},next_descriptor=3,signal_mask=0,guest_pid=1,main_path='/old')
        process.commit_exec=lambda request:None
        result=first.run_exec_chain(run_one,'/old/image',process=process)
        self.assertEqual(result['exitCode'],0);self.assertEqual(calls,['/old/image','/new/image'])
        self.assertIn('arm64_process.main()',path.read_text(encoding='utf-8'))
    def test_an_idle_task_with_a_live_child_still_reads_input(self):
        """Measured on r78: with a real service alive, the idle wait never looked at the input folder, and a click sat there unread."""
        import socket,types,unittest.mock as mock
        sys.path.insert(0,str(ROOT/'wsl'))
        import arm64_task_link,arm64_window_input
        kernel=types.SimpleNamespace(_expire=lambda:None,expire_earliest_deadline=lambda:self.fail('the idle path without children ran'),remove_port=lambda *a:None,threads={},timers=types.SimpleNamespace(next_deadline=lambda:None,expire=lambda:None),idle_budget_end=None)
        world=arm64_task_link.TaskWorld(kernel);ours,theirs=socket.socketpair();world.add(ours,'child')
        asked=[]
        with mock.patch.dict(os.environ,LUMENWING_INPUT_DIR='/nowhere'),mock.patch.object(arm64_window_input,'poll_input',lambda k:asked.append(k) or 1):
            kernel.expire_earliest_deadline()
        self.assertEqual(asked,[kernel])
        ours.close();theirs.close()
    def test_a_child_stdout_reaches_the_parent_through_a_real_pipe(self):
        """What real NSTask does to read a tool's output: pipe, file actions, spawn, read to EOF, wait. The parent's read waits for a task that takes seconds to start."""
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            compile_guest(root,'Child',r"""int main(int argc,char**argv){
            if(WRITE(1,"from the child",14)!=14)return 60;
            char c;if(READ(4,&c,1)!=-1)return 61; /* Descriptor 4 was closed by the file action. */
            return 21;}""")
            source=r"""int main(){int ends[2];if(PIPE(ends))return 50;
            void*fa=0;if(FA_INIT(&fa))return 51;
            if(FA_DUP2(&fa,ends[1],1)||FA_CLOSE(&fa,ends[0])||FA_CLOSE(&fa,ends[1]))return 52;
            int pid=-1,status=-1;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",&fa,0,argv,env))return 53;
            CLOSE(ends[1]);
            static char buf[64];long at=0,n;
            while((n=READ(ends[0],buf+at,sizeof buf-at))>0)at+=n;
            if(n!=0)return 54;
            if(at!=14||!same(buf,"from the child"))return 55;
            if(WAIT(pid,&status,0)!=pid||status!=(21<<8))return 56;
            return 11;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],11,(result.get('stderr'),result.get('childProcesses')))
    def test_chdir_file_action_moves_only_the_child_and_a_missing_folder_fails_the_spawn(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);(root/'sub').mkdir();(root/'sub'/'data').write_bytes(b'C')
            compile_guest(root,'Child',r'''int main(void){char c=0;int fd=OPEN("data",0);return fd>=0&&READ(fd,&c,1)==1&&c=='C'?42:60;}''')
            source=r'''int main(void){
                int (*add)(void**,const char*)=(void*)N_posix_spawn_file_actions_addchdir_np;
                void *bad=0,*good=0;char *argv[]={"child",0},*env[]={0};int pid=-1,status=-1;
                if(FA_INIT(&bad)||add(&bad,"SUB/missing")||PSPAWN(&pid,"CHILD",&bad,0,argv,env)!=2||pid!=-1)return 71;
                if(FA_INIT(&good)||add(&good,"SUB"))return 72;
                if(PSPAWN(&pid,"CHILD",&good,0,argv,env)||WAIT(pid,&status,0)!=pid)return 73;
                if(OPEN("data",0)>=0)return 75; /* the parent did not move */
                return status==(42<<8)?42:74;
            }'''.replace('SUB',str(root/'sub')).replace('CHILD',str(root/'Child'))
            symbols=['_posix_spawn_file_actions_addchdir_np']
            base.SYMBOLS.extend(symbols)
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:del base.SYMBOLS[-len(symbols):]
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_a_nonblocking_pipe_read_returns_eagain_instead_of_waiting(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            source=r'''int main(void){
                int (*fcntl_)(int,int,...)=(void*)N_fcntl;int p[2];char c=0;
                if(PIPE(p))return 70;
                if(fcntl_(p[0],3)&4)return 71;
                if(fcntl_(p[0],4,fcntl_(p[0],3)|4)||!(fcntl_(p[0],3)&4))return 72;
                if(READ(p[0],&c,1)!=-1||ERRNO!=35)return 73;
                if(WRITE(p[1],"Z",1)!=1||READ(p[0],&c,1)!=1||c!='Z')return 74;
                return 42;
            }'''
            base.SYMBOLS.append('_fcntl')
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:base.SYMBOLS.remove('_fcntl')
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_poll_reports_data_then_hangup_on_a_pipe_and_nval_for_a_closed_descriptor(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            source=r'''struct pfd{int fd;short events,revents;};
            int main(void){
                int (*poll_)(struct pfd*,unsigned,int)=(void*)N_poll;int p[2];char c=0;
                if(PIPE(p))return 70;
                struct pfd f[3]={{p[0],1,0},{p[1],4,0},{60,1,0}};
                if(poll_(f,3,0)!=2||f[0].revents!=0||f[1].revents!=4||f[2].revents!=0x20)return 71;
                if(WRITE(p[1],"Z",1)!=1)return 72;
                if(poll_(f,1,-1)!=1||f[0].revents!=1)return 73;
                if(READ(p[0],&c,1)!=1||CLOSE(p[1]))return 74;
                if(poll_(f,1,1000)!=1||f[0].revents!=(0x10|1))return 75;
                return 42;
            }'''
            base.SYMBOLS.append('_poll')
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:base.SYMBOLS.remove('_poll')
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_getrusage_reports_real_cpu_time_and_rejects_an_unknown_target(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            source=r'''struct tv{long s;int us;int pad;};struct ru{struct tv u,s;long l[14];};
            int main(void){
                int (*getrusage_)(int,struct ru*)=(void*)N_getrusage;struct ru r;
                if(getrusage_(5,&r)!=-1||ERRNO!=22)return 70;
                if(getrusage_(0,&r))return 71;
                if(r.u.us<0||r.u.us>=1000000||r.u.s+r.s.s<0||r.u.s*1000000+r.u.us+r.s.s*1000000+r.s.us<=0)return 72;
                if(r.l[0]<1024*1024)return 73; /* ru_maxrss in bytes: at least a megabyte */
                return getrusage_(-1,&r)?74:42;
            }'''
            base.SYMBOLS.append('_getrusage')
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:base.SYMBOLS.remove('_getrusage')
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_sigaltstack_is_kept_per_thread_and_longjmp_reset_succeeds(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name)
            source=r'''typedef struct{void*sp;unsigned long size;int flags;}stk;
            static char area[65536];
            int main(void){
                int (*alt)(const stk*,stk*)=(void*)N_sigaltstack;stk old={0},mine={area,sizeof area,0},tiny={area,100,0},bad={area,sizeof area,8};
                int (*setjmp_)(int*)=(void*)N_setjmp;void (*longjmp_)(int*,int)=(void*)N_longjmp;static int jb[48];static volatile int jumped;
                if(alt(0,&old)||old.flags!=4||old.sp||old.size)return 70;      /* none yet: SS_DISABLE */
                if(alt(&tiny,0)!=-1||ERRNO!=12)return 71;                    /* below MINSIGSTKSZ: ENOMEM */
                if(alt(&bad,0)!=-1||ERRNO!=22)return 72;                     /* unknown flag: EINVAL */
                if(alt(&mine,&old)||old.flags!=4)return 73;
                if(alt(0,&old)||old.sp!=area||old.size!=sizeof area||old.flags!=0)return 74;
                if(setjmp_(jb)==0){jumped=1;longjmp_(jb,1);}                   /* real longjmp sends sigreturn(NULL, UC_RESET_ALT_STACK) */
                if(!jumped||alt(0,&old)||old.flags!=0||old.sp!=area)return 75;
                return 42;
            }'''
            symbols=['_sigaltstack','_setjmp','_longjmp']
            base.SYMBOLS.extend(symbols)
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:del base.SYMBOLS[-len(symbols):]
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_relative_paths_in_the_writable_home_are_writable_and_removable(self):
        # Measured 2026-12-06: a second link over the same output failed: real ld's access("hello", W_OK) answered EROFS, then
        # unlink("hello") stopped (relative paths). Both now resolve from the working directory, as host_path does.
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);home=pathlib.Path(name)/'home';work=home/'private/var/root/w';work.mkdir(parents=True)
            (work/'out').write_bytes(b'old')
            source=r'''int main(void){
                int (*access_)(const char*,int)=(void*)N_access;int (*unlink_)(const char*)=(void*)N_unlink;int (*chdir_)(const char*)=(void*)N_chdir;
                if(chdir_("/private/var/root/w"))return 70;
                if(access_("out",2)!=0)return 71;          /* W_OK on an existing writable file: not EROFS */
                if(unlink_("out")!=0)return 72;            /* a relative unlink in the working directory */
                if(access_("out",0)!=-1||ERRNO!=2)return 73;
                return 42;
            }'''
            symbols=['_access','_unlink','_chdir']
            base.SYMBOLS.extend(symbols)
            saved={k:os.environ.get(k) for k in ('LUMENWING_WRITABLE_ROOT','LUMENWING_WRITABLE_ROOT_SHARED')}
            os.environ.update(LUMENWING_WRITABLE_ROOT=str(home),LUMENWING_WRITABLE_ROOT_SHARED='1') # a prepared home, as run_tool uses
            try:result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            finally:
                del base.SYMBOLS[-len(symbols):]
                for k,v in saved.items():
                    if v is None:os.environ.pop(k,None)
                    else:os.environ[k]=v
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
            self.assertFalse((work/'out').exists())
    def test_a_file_action_on_a_closed_descriptor_returns_ebadf_with_no_child(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);compile_guest(root,'Child',"int main(){return 1;}")
            source=r"""int main(){void*fa=0;if(FA_INIT(&fa)||FA_DUP2(&fa,40,1))return 50;
            int pid=-1,status;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",&fa,0,argv,env)!=9)return 51;
            if(WAIT(-1,&status,0)!=-1||ERRNO!=10)return 52;
            return 12;}""".replace('CHILD',str(root/'Child'))
            self.assertEqual(run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))['exitCode'],12)
    def test_default_still_stops_by_name(self):
        with tempfile.TemporaryDirectory() as name:
            root=self.folder(name);compile_guest(root,'Child',"int main(){return 1;}")
            source=r"""int main(){int pid;char*argv[]={"k",0},*env[]={0};PSPAWN(&pid,"CHILD",0,0,argv,env);return 30;}""".replace('CHILD',str(root/'Child'))
            with self.assertRaises(base.runtime.ExecutionBlocked) as caught:run(compile_guest(root,'Parent',source),root,ProcessSupport())
            self.assertIn('child creation is not implemented',str(caught.exception))

if __name__=='__main__':unittest.main()
