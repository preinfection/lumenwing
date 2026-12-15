"""Small native libSystem programs; two host processes, no app or simulator boot."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('spawn_fixture', ROOT/'tests/arm64-spawn-test.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)
base = fixture.base
base.SYMBOLS += ['_semaphore_create', '_semaphore_destroy', '_semaphore_wait',
                 '_semaphore_signal', '_semaphore_signal_all', '_semaphore_timedwait',
                 '_semaphore_wait_signal', '_semaphore_signal_thread']
base.PRELUDE += r'''
#define SCREATE ((int(*)(unsigned,unsigned*,int,int))N_semaphore_create)
#define SDESTROY ((int(*)(unsigned,unsigned))N_semaphore_destroy)
#define SWAIT ((int(*)(unsigned))N_semaphore_wait)
#define SSIGNAL ((int(*)(unsigned))N_semaphore_signal)
#define SALL ((int(*)(unsigned))N_semaphore_signal_all)
#define STHREAD ((int(*)(unsigned,unsigned))N_semaphore_signal_thread)
#define STIMED ((int(*)(unsigned,unsigned long long))N_semaphore_timedwait)
#define SWAITSIGNAL ((int(*)(unsigned,unsigned))N_semaphore_wait_signal)
typedef struct{H h;unsigned count,name,p1;unsigned short p2;unsigned char disp,kind;char trailer[128];}__attribute__((packed)) PortMessage;
static int send_semaphore(unsigned svc,unsigned sem,unsigned reply){
    PortMessage m={0};m.h.bits=0x80000000|19|(reply?21<<8:0);m.h.size=40;
    m.h.remote=svc;m.h.local=reply;m.h.id=8001;m.count=1;m.name=sem;m.disp=19;
    return MSG(&m,1,40,0,0,0,0);
}
'''


class NativeSemaphores(unittest.TestCase):
    def exercise(self, child_body, parent_body):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)/'Test.app/Contents/MacOS'; root.mkdir(parents=True)
            child = r'''int main(){unsigned svc=0,sem=0,reply=0;
                if(SCREATE(TASK,&sem,0,0)||PALLOC(TASK,1,&reply))return 61;
                if(LOOKUP(BOOT,"com.macrun.test.semaphore",&svc))return 62;
                if(send_semaphore(svc,sem,reply))return 63;
                CHILD_BODY
                return 42;}'''.replace('CHILD_BODY', child_body)
            base.compile_guest(root, 'Child', child)
            parent = r'''int main(){unsigned svc=port_with_send();int pid=-1,status=-1;
                char *argv[]={"child",0},*env[]={0};
                if(!svc||REGISTER(BOOT,"com.macrun.test.semaphore",svc))return 70;
                if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 71;
                PortMessage r={0};if(MSG(&r,2,0,sizeof r,svc,0,0))return 72;
                if(r.h.id!=8001||r.count!=1||!r.name)return 73;
                unsigned sem=r.name;
                PARENT_BODY
                if(WAIT(pid,&status,0)!=pid||status!=(42<<8))return 74;
                return 43;}'''.replace('CHILD',str(root/'Child')).replace('PARENT_BODY',parent_body)
            result = base.run(base.compile_guest(root,'Parent',parent),root,
                              base.ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],43,result.get('stderr'))
            self.assertEqual(result['childProcesses'][0]['exitCode'],42)

    def test_signal_from_another_task_wakes_the_owner(self):
        self.exercise('if(SWAIT(sem))return 64;', 'if(SSIGNAL(sem))return 75;')

    def test_remote_counts_timeouts_and_wait_signal(self):
        self.exercise('PlainRecv a={0};if(MSG(&a,2,0,sizeof a,reply,0,0))return 64;', r'''
            if(STIMED(sem,0)!=49)return 75;
            if(SALL(sem)||STIMED(sem,0)!=49)return 76;
            if(STHREAD(sem,0)!=24||STIMED(sem,0)!=49)return 77;
            if(SWAITSIGNAL(sem,sem))return 78;
            if(SSIGNAL(sem)||STIMED(sem,0)||STIMED(sem,0)!=49)return 79;
            if(STIMED(sem,20000000ULL<<32)!=49)return 80;
            Plain a={0};a.h.bits=18;a.h.size=sizeof a;a.h.remote=r.h.remote;
            if(MSG(&a,1,sizeof a,0,0,0,0))return 81;
        ''')

    def test_destroying_a_foreign_right_does_not_destroy_the_owners_semaphore(self):
        self.exercise(r'''PlainRecv a={0};if(MSG(&a,2,0,sizeof a,reply,0,0))return 64;
                         if(SSIGNAL(sem)||STIMED(sem,0)||SDESTROY(TASK,sem))return 65;''', r'''
            if(SDESTROY(TASK,sem))return 75;
            Plain a={0};a.h.bits=18;a.h.size=sizeof a;a.h.remote=r.h.remote;
            if(MSG(&a,1,sizeof a,0,0,0,0))return 76;
        ''')

    def test_owner_destruction_terminates_a_remote_wait(self):
        self.exercise(r'''PlainRecv a={0};if(MSG(&a,2,0,sizeof a,reply,0,0))return 64;
                         if(SDESTROY(TASK,sem))return 65;''', r'''
            Plain a={0};a.h.bits=18;a.h.size=sizeof a;a.h.remote=r.h.remote;
            if(MSG(&a,1,sizeof a,0,0,0,0))return 75;
            int e=SWAIT(sem);if(e!=37&&e!=20&&e!=15)return 76;
        ''')

    def test_owner_exit_ends_a_wait_without_a_synthetic_signal(self):
        self.exercise(r'''PlainRecv a={0};if(MSG(&a,2,0,sizeof a,reply,0,0))return 64;''', r'''
            Plain a={0};a.h.bits=18;a.h.size=sizeof a;a.h.remote=r.h.remote;
            if(MSG(&a,1,sizeof a,0,0,0,0))return 75;
            int e=SWAIT(sem);if(e!=37&&e!=20&&e!=15)return 76;
        ''')


if __name__ == '__main__': unittest.main()
