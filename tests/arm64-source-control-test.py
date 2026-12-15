"""Source control under Lumenwing: the kernel behaviour real git depends on, and the validation driver's own logic.

Run (WSL):  PYTHONPATH=wsl:/root/macrun-tools/arm64-deps python3 tests/arm64-source-control-test.py
End to end, opt-in (one guest at a time, one CPU, several minutes):  LUMENWING_SCM_E2E=1 ... same command.

The kernel tests cover the integrated local Git support. Native guest tests require the Apple cache.
"""
import importlib.util,os,pathlib,struct,subprocess,sys,tempfile,unittest
from types import SimpleNamespace

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'wsl'))
spec=importlib.util.spec_from_file_location('validate_git',ROOT/'tools/source-control/validate_git.py')
driver=importlib.util.module_from_spec(spec);spec.loader.exec_module(driver)

def mach():
    from arm64_mach import MachVM
    return MachVM

class Writes:
    def __init__(self):self.data={}
    def mem_write(self,address,data):self.data[address]=bytes(data)

class KernelTests(unittest.TestCase):
    def bsd(self,number,arguments,**attributes):
        from unicorn import arm64_const as regs
        finished=[];values=list(arguments)+[0]*(8-len(arguments))
        kernel=SimpleNamespace(record=lambda event:None,file_call=lambda *a:None,
            machine=SimpleNamespace(reg_read=lambda r:values[r-regs.UC_ARM64_REG_X0]),
            bsd_finish=lambda pc,value,failed=False:finished.append((value,failed)),**attributes)
        mach().bsd_trap(kernel,number,0)
        return kernel,finished.pop()

    def test_pthread_canceled_keeps_the_disable_flag_and_reports_no_pending_cancel(self):
        self.assertIn(333,mach().BSD_SYSCALLS)
        kernel,result=self.bsd(333,[2]) # PTHREAD_CANCEL_DISABLE, as real git's run-command sets around its fork
        self.assertEqual(result,(0,False));self.assertTrue(kernel.cancel_disabled)
        kernel,result=self.bsd(333,[1])
        self.assertEqual(result,(0,False));self.assertFalse(kernel.cancel_disabled)
        _,result=self.bsd(333,[0]) # pthread_testcancel: no __pthread_markcancel ever ran, so xnu's EINVAL
        self.assertEqual(result,(22,True))
        _,result=self.bsd(333,[7])
        self.assertEqual(result,(22,True))

    def test_pthread_canceled_flag_belongs_to_the_calling_thread(self):
        thread=SimpleNamespace()
        kernel,result=self.bsd(333,[2],current=thread)
        self.assertEqual(result,(0,False));self.assertTrue(thread.cancel_disabled);self.assertFalse(hasattr(kernel,'cancel_disabled'))

    def guest_tree(self,folder):
        root=pathlib.Path(folder)
        (root/'private/var/root/dev/ScmSample').mkdir(parents=True)
        (root/'var').symlink_to('private/var')
        framework=root/'Library/Frameworks/F.framework';(framework/'Versions/A').mkdir(parents=True)
        (framework/'Versions/A/F').write_bytes(b'')
        (framework/'Versions/Current').symlink_to('A');(framework/'F').symlink_to('Versions/Current/F')
        (root/'etc').mkdir();(root/'etc/absolute').symlink_to('/private/var/root')
        for index in range(40):(root/f'loop{index}').symlink_to(f'loop{index+1}')
        def link_at(path):
            if not path.startswith('/') or path.endswith('/'):return None
            host=root/path.lstrip('/')
            return str(host) if host.is_symlink() else None
        return root,link_at

    def test_guest_realpath_resolves_relative_absolute_and_nested_links(self):
        with tempfile.TemporaryDirectory() as folder:
            _,link_at=self.guest_tree(folder)
            kernel=SimpleNamespace(link_at=link_at)
            real=lambda path:mach().guest_realpath(kernel,path)
            self.assertEqual(real('/var/root/dev/ScmSample'),'/private/var/root/dev/ScmSample')
            self.assertEqual(real('/var/root/dev/ScmSample/.git'),'/private/var/root/dev/ScmSample/.git')
            self.assertEqual(real('/Library/Frameworks/F.framework/F'),'/Library/Frameworks/F.framework/Versions/A/F')
            self.assertEqual(real('/etc/absolute/dev'),'/private/var/root/dev')
            self.assertEqual(real('/var/root/../root/dev'),'/private/var/root/dev')
            self.assertEqual(real('/private/var/root'),'/private/var/root')
            self.assertEqual(real('/'),'/')
            self.assertEqual(real('/loop0'),'/loop0') # past MAXSYMLINKS: given back as opened

    def test_a_nofollow_check_of_a_path_with_dot_dot_resolves_the_parent_physically(self):
        # Xcode's real Git service: faccessat(AT_SYMLINK_NOFOLLOW) of Git.xpc/../../../../../../Developer/usr/bin/git.
        with tempfile.TemporaryDirectory() as folder:
            root,link_at=self.guest_tree(folder)
            (root/'Library/Frameworks/F.framework/Versions/A/XPCServices/S.xpc').mkdir(parents=True)
            (root/'Library/bin').mkdir();(root/'Library/bin/tool').write_bytes(b'');(root/'Library/bin/link').symlink_to('tool')
            kernel=SimpleNamespace(link_at=link_at,file_roots=None,view_candidates=lambda path:[str(root/path.lstrip('/'))])
            kernel.guest_realpath=lambda path:mach().guest_realpath(kernel,path)
            kernel.symlink_in_path=lambda path,last:mach().symlink_in_path(kernel,path,last)
            through='/Library/Frameworks/F.framework/Versions/A/XPCServices/S.xpc/../../../../../../bin/'
            self.assertFalse(kernel.symlink_in_path(through+'tool',True))
            self.assertTrue(kernel.symlink_in_path(through+'link',True))
            self.assertFalse(kernel.symlink_in_path(through+'tool',False))     # NOFOLLOW_ANY: no link on the way
            # Through Versions/Current, a link: .. leaves the directory it leads to (A), and NOFOLLOW_ANY meets the link.
            self.assertFalse(kernel.symlink_in_path('/Library/Frameworks/F.framework/Versions/Current/XPCServices/../F',True))
            self.assertTrue(kernel.symlink_in_path('/Library/Frameworks/F.framework/Versions/Current/XPCServices/../F',False))
            self.assertFalse(kernel.symlink_in_path('/Library/bin/..',True))

    def test_f_getpath_names_the_file_without_symbolic_links(self):
        with tempfile.TemporaryDirectory() as folder:
            _,link_at=self.guest_tree(folder)
            memory=Writes()
            kernel=SimpleNamespace(files={3:dict(path='/var/root/dev/ScmSample/./',directory=True)},link_at=link_at,
                                   writable_pointer=lambda address,size:True,machine=memory)
            kernel.guest_realpath=lambda path:mach().guest_realpath(kernel,path)
            for command in (50,102): # F_GETPATH, F_GETPATH_NOFIRMLINK: what libc's getcwd reads after open(".")
                self.assertEqual(mach().file_call_rest(kernel,406,[3,command,0x9000,0,0,0,0,0],{}),(0,0))
                self.assertEqual(memory.data[0x9000],b'/private/var/root/dev/ScmSample\0')
            self.assertEqual(mach().file_call_rest(kernel,92,[9,50,0x9000,0,0,0,0,0],{}),(0,9))

    def test_mkdir_and_symlink_resolve_a_relative_path_from_the_working_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);(root/'dev/ScmSample').mkdir(parents=True)
            def host(path):
                candidate=root/path.lstrip('/')
                return str(candidate) if candidate.exists() or candidate.is_symlink() else None
            strings={0x100:'ScmClone',0x200:'ScmClone/link',0x300:'target'}
            kernel=SimpleNamespace(files={},working_directory='/dev',c_string=lambda address:strings[address],host_path=host,
                                   link_at=lambda path:None,writable_host=lambda path:str(root/path.lstrip('/')),DARWIN_ERRNO={},
                                   at_path=lambda fd,path:mach().at_path(kernel,fd,path))
            self.assertEqual(mach().file_call_rest(kernel,136,[0x100,0o755,0,0,0,0,0,0],{}),(0,0)) # mkdir("ScmClone") in /dev
            self.assertTrue((root/'dev/ScmClone').is_dir())
            self.assertEqual(mach().file_call_rest(kernel,136,[0x100,0o755,0,0,0,0,0,0],{}),(0,17)) # EEXIST now
            self.assertEqual(mach().file_call_rest(kernel,57,[0x300,0x200,0,0,0,0,0,0],{}),(0,0)) # symlink("target","ScmClone/link")
            self.assertEqual(os.readlink(root/'dev/ScmClone/link'),'target')
            kernel.working_directory=''
            with self.assertRaisesRegex(ValueError,'no working directory'):
                mach().file_call_rest(kernel,136,[0x100,0o755,0,0,0,0,0,0],{})

def process_harness():
    """tests/arm64-process-test.py's real-libSystem guest harness (clang-15 against the cache), with what the fork tests call."""
    spec=importlib.util.spec_from_file_location('scm_process_test',ROOT/'tests'/'arm64-process-test.py')
    base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    base.SYMBOLS+=['_fork','_getppid','_waitpid','__exit','_pipe','_write','_close','_mach_port_allocate','_mach_task_self_',
                   '_sigaction','_sigprocmask','_setitimer','_getitimer','_pthread_create','_pthread_join']
    base.PRELUDE+=r'''
#define FORK ((int(*)(void))N_fork)
#define GETPPID ((int(*)(void))N_getppid)
#define WAIT ((int(*)(int,int*,int))N_waitpid)
#define QUIT ((void(*)(int))N__exit)
#define PIPE ((int(*)(int*))N_pipe)
#define WRITE ((long(*)(int,const void*,unsigned long))N_write)
#define CLOSE ((int(*)(int))N_close)
#define PALLOC ((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)
#define TASK (*(unsigned*)N_mach_task_self_)
#define SIGACTION ((int(*)(int,const void*,void*))N_sigaction)
#define SETITIMER ((int(*)(int,const long*,long*))N_setitimer)
#define GETITIMER ((int(*)(int,long*))N_getitimer)
#define PTHREAD_CREATE ((int(*)(void**,void*,void*(*)(void*),void*))N_pthread_create)
#define PTHREAD_JOIN ((int(*)(void*,void**))N_pthread_join)
struct user_sigaction{void *handler;unsigned mask;int flags;};
'''
    return base

CACHE_PRESENT=os.path.exists('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')

@unittest.skipUnless(CACHE_PRESENT,'Apple cache not provisioned')
class GuestForkTests(unittest.TestCase):
    """Real Apple libSystem fork() (its atfork handlers, libdyld's fork hooks and __fork) across two real guest processes."""
    def run_parent(self,source,extra=None):
        base=process_harness()
        with tempfile.TemporaryDirectory() as name:
            root=pathlib.Path(name)
            if extra:base.compile_guest(root,'Child',extra)
            path=base.compile_guest(root,'Parent',source.replace('CHILD',str(root/'Child')))
            return base.run(path,root,base.ProcessSupport(spawn_children=True))

    def test_fork_child_runs_on_with_its_own_pid_and_a_copy_of_memory(self):
        result=self.run_parent(r'''static volatile int shared=5;
            int main(void){
                int parent=GETPID(),fds[2],status=-1,got=0;
                if(PIPE(fds))return 1;
                int pid=FORK();
                if(pid<0)return 2;
                if(pid==0){
                    shared=99;
                    if(GETPPID()!=parent)QUIT(3);
                    int me=GETPID();
                    if(me==parent)QUIT(4);
                    if(WRITE(fds[1],&me,4)!=4)QUIT(5);
                    QUIT(7);
                }
                CLOSE(fds[1]);
                if(READ(fds[0],&got,4)!=4)return 6;
                if(got!=pid)return 8;
                if(WAIT(pid,&status,0)!=pid)return 9;
                if(status!=(7<<8))return 10;
                if(shared!=5)return 11;
                return 42;
            }''')
        self.assertEqual(result['exitCode'],42,result.get('error'))
        self.assertEqual([c.get('exitCode') for c in result.get('childProcesses',[])],[7])

    def test_fork_then_exec_reports_the_new_images_exit(self):
        # git's run-command: fork, then exec in the child, then waitpid in the parent.
        result=self.run_parent(r'''int main(void){
                char *argv[]={"child",0},*env[]={0};int status=-1;
                int pid=FORK();
                if(pid==0){EXEC("CHILD",argv,env);QUIT(127);}
                if(pid<0)return 1;
                if(WAIT(pid,&status,0)!=pid)return 2;
                return status==(42<<8)?42:3;
            }''',extra='int main(void){return 42;}')
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_fork_child_is_a_new_task_whose_mach_calls_work(self):
        result=self.run_parent(r'''int main(void){
                int status=-1;
                int pid=FORK();
                if(pid==0){unsigned port=0;QUIT(PALLOC(TASK,1,&port)==0&&port?0:5);}
                if(pid<0)return 1;
                if(WAIT(pid,&status,0)!=pid)return 2;
                return status==0?42:3;
            }''')
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_fork_while_another_thread_waits_keeps_only_the_caller_in_the_child(self):
        # git clone --no-local: the sideband demultiplexer thread reads the pack while the caller forks index-pack.
        result=self.run_parent(r'''static int fds[2];
            static void *worker(void *unused){char c=0;READ(fds[0],&c,1);return c=='x'?(void*)1:0;}
            int main(void){
                void *thread=0,*answer=0;int status=-1;
                if(PIPE(fds))return 1;
                if(PTHREAD_CREATE(&thread,0,worker,0))return 2;
                int pid=FORK();
                if(pid==0)QUIT(7);
                if(pid<0)return 3;
                if(WAIT(pid,&status,0)!=pid)return 4;
                if(WRITE(fds[1],"x",1)!=1)return 5;
                if(PTHREAD_JOIN(thread,&answer)||answer!=(void*)1)return 6;
                return status==(7<<8)?42:7;
            }''')
        self.assertEqual(result['exitCode'],42,result.get('error'))

@unittest.skipUnless(CACHE_PRESENT,'Apple cache not provisioned')
class GuestSignalTests(unittest.TestCase):
    """ITIMER_REAL and SIGALRM through real libSystem: sigaction's _sigtramp, the handler, then sigreturn back to the interrupted code.
    A signal is delivered on a return from the kernel, so each wait loop makes a real call: getppid (libSystem answers getpid from a cache)."""
    def run_guest(self,source):
        base=process_harness()
        with tempfile.TemporaryDirectory() as name:
            root=pathlib.Path(name)
            return base.run(base.compile_guest(root,'Main',source),root,base.ProcessSupport(spawn_children=True))

    def test_a_one_shot_and_a_periodic_itimer_raise_sigalrm_and_the_interrupted_code_runs_on(self):
        result=self.run_guest(r'''static volatile int fired=0,seen=0;
            static void on_alarm(int sig){fired++;seen=sig;}
            int main(void){
                struct user_sigaction action={(void*)on_alarm,0,2}; /* SA_RESTART, as git's progress.c */
                long once[4]={0,0,0,20000},left[4]={9,9,9,9},period[4]={0,5000,0,5000},off[4]={0},old[4]={0};
                unsigned long spins=0;volatile double carried=1.5;
                if(SIGACTION(14,&action,0))return 1;
                if(SETITIMER(0,once,0))return 2;
                if(GETITIMER(0,left))return 3;
                if(left[0]||left[1]||left[2]||left[3]<=0||left[3]>20000)return 4;
                while(!fired&&spins<50000000){GETPPID();spins++;carried*=1.0000001;}
                if(fired!=1||seen!=14)return 5;
                if(!(carried>1.5))return 6;
                if(GETITIMER(0,left)||left[2]||left[3])return 7;   /* a one-shot timer is disarmed once it fires */
                fired=0;
                if(SETITIMER(0,period,0))return 8;
                while(fired<3&&spins<100000000){GETPPID();spins++;}
                if(SETITIMER(0,off,old))return 9;
                if(old[0]!=0||old[1]!=5000)return 10;
                int after=fired;
                for(int i=0;i<2000;i++)GETPPID();
                if(fired!=after)return 11;                          /* disarmed: no more signals */
                return fired>=3?42:12;
            }''')
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_a_siginfo_handler_gets_the_signal_number_and_a_context_and_a_blocked_signal_waits(self):
        result=self.run_guest(r'''static volatile int fired=0,signo=0;static volatile long context=0;
            static void on_alarm(int sig,void *info,void *uc){fired++;signo=((int*)info)[0];context=(long)uc;}
            int main(void){
                struct user_sigaction action={(void*)on_alarm,0,0x40}; /* SA_SIGINFO */
                long once[4]={0,0,0,1000};unsigned mask=1u<<13,none=0;
                if(SIGACTION(14,&action,0))return 1;
                if(((int(*)(int,const unsigned*,unsigned*))N_sigprocmask)(1,&mask,0))return 2;   /* SIG_BLOCK SIGALRM */
                if(SETITIMER(0,once,0))return 3;
                for(unsigned long i=0;i<20000;i++)GETPPID();
                if(fired)return 4;                                   /* blocked: pending, not delivered */
                if(((int(*)(int,const unsigned*,unsigned*))N_sigprocmask)(3,&none,0))return 5;   /* SIG_SETMASK 0 */
                for(unsigned long i=0;i<1000&&!fired;i++)GETPPID();
                return fired==1&&signo==14&&context?42:6;
            }''')
        self.assertEqual(result['exitCode'],42,result.get('error'))

class XcodeGitServiceTests(unittest.TestCase):
    """xcodebuild -scmProvider xcode opens one connection per instance of the _MultipleInstances Git service."""
    def lookup(self,flags,instance):
        import unittest.mock
        from unittest.mock import patch
        from arm64_launchd import Launchd,encode_dictionary,decode_dictionary
        import arm64_service_launch
        kernel=SimpleNamespace(ports={0x500:{'kind':'guest','receive':True},0x600:{'kind':'guest','receive':True}},
                               record=lambda event:None,_audit=lambda:bytes(32))
        launchd=Launchd(kernel)
        ports={'8f24129bf2cc439d8a46fcde719d3ce4':0x500,'104dd74640bc49f3a85c2776f24e0cad':0x600}
        name='com.apple.dt.Xcode.sourcecontrol.Git'
        # The real request bytes' shape, from scm-svc-diag-1212-9JMD launchd.jsonl.
        body=encode_dictionary({'handle':28554,'instance':instance,'flags':flags,'name':name,'type':5,'lookup-handle':0})
        with patch.object(arm64_service_launch,'launch_xpc_instance',side_effect=lambda l,n,i:ports[i]) as launch:
            reply=launchd.handle(dict(id=0x40000324,body=body,descriptors=[]))
        return launch,reply,decode_dictionary(bytes(reply['body']),reply.get('descriptors',[]))
    def test_each_instance_of_a_flags_0x20_lookup_gets_its_own_instance_port(self):
        for instance,port in (('8f24129bf2cc439d8a46fcde719d3ce4',0x500),('104dd74640bc49f3a85c2776f24e0cad',0x600)):
            launch,reply,decoded=self.lookup(0x20,instance)
            launch.assert_called_once_with(unittest.mock.ANY,'com.apple.dt.Xcode.sourcecontrol.Git',instance)
            self.assertEqual(decoded['error'],0)
            self.assertEqual(reply['descriptors'],[{'name':port,'disposition':20}])
    def test_the_measured_flags_4_lookup_still_uses_instances(self):
        launch,reply,_=self.lookup(4,'8f24129bf2cc439d8a46fcde719d3ce4')
        launch.assert_called_once()
        self.assertEqual(reply['descriptors'],[{'name':0x500,'disposition':20}])

class DriverTests(unittest.TestCase):
    def test_steps_are_unique_dated_local_and_never_global(self):
        ids=[step['id'] for step in driver.STEPS]
        self.assertEqual(len(ids),len(set(ids)))
        for step in driver.STEPS:
            text=' '.join(step['args'])
            self.assertNotIn('--global',text);self.assertNotIn('--system',text)
            self.assertNotRegex(text,r'(https?|ssh|git)://|@[\w.-]+:')   # no network remote
            if step['args'][:1]==['commit'] or step['args'][:1]==['merge']:
                self.assertIn('GIT_COMMITTER_DATE',step['env'],step['id'])  # deterministic commit ids
            for key,value in {**driver.BASE_ENV,**step['env']}.items():
                self.assertFalse(any(c.isspace() for c in key+value),f'{key}={value}: run_tool splits the guest environment on spaces')
        self.assertEqual(driver.BASE_ENV['GIT_CONFIG_NOSYSTEM'],'1')
        self.assertTrue(driver.BASE_ENV['GIT_CONFIG_GLOBAL'].startswith('/var/root/'))
        covered={step['args'][0] for step in driver.STEPS}
        for command in ('init','status','add','commit','branch','switch','checkout','diff','log','blame','merge','clone','fsck'):
            self.assertIn(command,covered)
        self.assertTrue(any(step['id']=='merge-conflict' and step['exit']==1 for step in driver.STEPS))

    def test_guest_paths_map_into_the_disposable_home_only(self):
        base=pathlib.Path('/tmp/home/private/var/root')
        self.assertEqual(driver.guest_to_host(base,'/var/root/dev/ScmSample'),base/'dev/ScmSample')
        with self.assertRaises(ValueError):driver.guest_to_host(base,'/Users/someone')

    def test_judge_reports_exit_checks_reference_and_stops(self):
        step=dict(exit=0,reference_exit=0,checks=['Cloning into'],compare='reference')
        good=dict(exitCode=0,stdout='x\n',stderr="Cloning into 'C'...\n")
        self.assertEqual(driver.judge(step,good,dict(exitCode=0,stdout='x\n',stderr='')),[])
        problems=driver.judge(step,dict(good,exitCode=None,stdout='y\n',stops=['STOP live: Unsupported Darwin syscall 333']),dict(exitCode=0,stdout='x\n'))
        self.assertTrue(any('exit None' in p for p in problems));self.assertTrue(any('differs' in p for p in problems))
        self.assertTrue(any('333' in p for p in problems))

    def test_fixture_is_a_tiny_xcode_project(self):
        files=sorted(str(p.relative_to(driver.FIXTURE)) for p in driver.FIXTURE.rglob('*') if p.is_file())
        self.assertEqual(files,['.gitignore','ScmSample.xcodeproj/project.pbxproj','ScmSample/main.swift'])
        self.assertIn('let greeting = "Hello"',(driver.FIXTURE/'ScmSample/main.swift').read_text())

@unittest.skipUnless(os.environ.get('LUMENWING_SCM_E2E')=='1','end to end: set LUMENWING_SCM_E2E=1 (one guest at a time, one CPU)')
class EndToEnd(unittest.TestCase):
    def test_validate_git_passes(self):
        done=subprocess.run([sys.executable,str(ROOT/'tools/source-control/validate_git.py')],capture_output=True,text=True,timeout=7200)
        self.assertEqual(done.returncode,0,done.stdout[-4000:]+done.stderr[-2000:])

if __name__=='__main__':unittest.main(verbosity=2)
