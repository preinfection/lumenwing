"""Guest Mach traps must change memory, not merely return success codes."""
import importlib.util,subprocess,tempfile,unittest,struct
from pathlib import Path
spec=importlib.util.spec_from_file_location('experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
class MachTests(unittest.TestCase):
    def test_sandbox_profile_installation_can_report_unsupported_to_children(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unittest.mock import patch
        finished=[]
        kernel=SimpleNamespace(machine=SimpleNamespace(),files={},record=lambda event:None,file_call=lambda *a:None,
            c_string=lambda a:'Sandbox',bsd_finish=lambda pc,value,failed:finished.append((value,failed)))
        with patch('arm64_mach.read_x',return_value=(0x1000,0,0x2000,0,0,0,0,0)),patch.dict('os.environ',
                {'LUMENWING_CHILD_TASK':'1','LUMENWING_SIM_PROCESSES':'0','LUMENWING_FILE_EXTENSIONS':'0',
                 'LUMENWING_SANDBOX_UNSANDBOXED':'1','LUMENWING_REJECT_UNSUPPORTED_SANDBOX':'0'}):
            MachVM.bsd_trap(kernel,381,0)
            self.assertEqual(finished.pop(),(0,False))
            with patch.dict('os.environ',{'LUMENWING_REJECT_UNSUPPORTED_SANDBOX':'1','LUMENWING_FILE_EXTENSIONS':'1'}):
                MachVM.bsd_trap(kernel,381,0)
            self.assertEqual(finished.pop(),(103,True))

    def test_unsandboxed_query_writes_native_decision_and_validates_output(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unittest.mock import patch
        block=struct.pack('<3Q',0x3000,123,0x4000)
        writes=[];finished=[]
        kernel=SimpleNamespace(machine=SimpleNamespace(mem_write=lambda a,b:writes.append((a,bytes(b)))),
            files={},record=lambda event:None,file_call=lambda *a:None,
            c_string=lambda a:'Sandbox' if a==0x1000 else 'user-preference-read',
            read=lambda a,n:block,writable_pointer=lambda a,n:(a,n)==(0x3000,8),
            bsd_finish=lambda pc,value,failed:finished.append((value,failed)))
        with patch('arm64_mach.read_x',return_value=(0x1000,2,0x2000,0,0,0,0,0)),patch.dict('os.environ',
                {'LUMENWING_SANDBOX_UNSANDBOXED':'1','LUMENWING_SIM_PROCESSES':'0','LUMENWING_FILE_EXTENSIONS':'0'}):
            MachVM.bsd_trap(kernel,381,0)
            self.assertEqual(writes,[(0x3000,bytes(8))]);self.assertEqual(finished.pop(),(0,False))
            writes.clear();kernel.writable_pointer=lambda *a:False
            MachVM.bsd_trap(kernel,381,0)
            self.assertFalse(writes);self.assertEqual(finished.pop(),(14,True))
            with patch.dict('os.environ',{'LUMENWING_SANDBOX_UNSANDBOXED':'0'}):
                MachVM.bsd_trap(kernel,381,0)
            self.assertFalse(writes);self.assertEqual(finished.pop(),(103,True))

    def test_simulator_preference_file_parent_access_stays_in_the_writable_view(self):
        self.check_preference_parent_access({'LUMENWING_SIM_PROCESSES':'1','LUMENWING_SANDBOX_UNSANDBOXED':'0'})

    def test_native_preference_file_parent_access_stays_in_the_writable_view(self):
        self.check_preference_parent_access({'LUMENWING_SIM_PROCESSES':'0','LUMENWING_SANDBOX_UNSANDBOXED':'1'})

    def check_preference_parent_access(self,environment):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve()
            writable=root/'home'
            directory=writable/'private/var/root/Library/Preferences'
            directory.mkdir(parents=True)
            preference=directory/'com.apple.mobilemail.plist'
            preference.touch()
            readonly=root/'runtime.plist'
            readonly.touch()
            block=struct.pack('<qQ',5,0x102)
            arguments=(0x1000,12,0x2000,0,0,0,0,0)
            finished=[]
            entry=dict(path='/var/root/Library/Preferences/com.apple.mobilemail.plist',
                       host=str(preference),directory=False)
            kernel=SimpleNamespace(machine=None,files={5:entry},writable_root=str(writable),
                c_string=lambda address:'Sandbox',read=lambda address,size:block,record=lambda event:None,
                file_call=lambda *args:None,writable_host=lambda guest:str(preference) if guest==entry['path'] else None,
                bsd_return=lambda pc,event,value,error:finished.append((value,error)),
                bsd_finish=lambda pc,value,failed:finished.append((value,failed)))
            with preference.open('rb') as handle, patch('arm64_mach.read_x',return_value=arguments), patch.dict('os.environ',{**environment,'LUMENWING_FILE_EXTENSIONS':'0'}):
                entry['handle']=handle
                MachVM.bsd_trap(kernel,381,0)
                self.assertEqual(finished.pop(),(0,0))
                preference.rename(directory/'old.plist')
                preference.touch()
                MachVM.bsd_trap(kernel,381,0)
                self.assertEqual(finished.pop(),(0,70))
                entry['host']=str(readonly)
                MachVM.bsd_trap(kernel,381,0)
                self.assertEqual(finished.pop(),(0,30))
                kernel.files.clear()
                MachVM.bsd_trap(kernel,381,0)
                self.assertEqual(finished.pop(),(0,9))

    def test_mincore_residency_holes_and_full_large_vector(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unicorn import arm64_const as regs
        page=MachVM.PAGE;count=65537;address=0x10000;vector=0x100000000
        arguments=(address,count*page,vector,0,0,0,0,0)
        writes=[];finished=[]
        kernel=SimpleNamespace(PAGE=page,files={},record=lambda event:None,
            machine=SimpleNamespace(reg_read=lambda r:arguments[r-regs.UC_ARM64_REG_X0],
                                    mem_write=lambda a,b:writes.append((a,bytes(b)))),
            file_call=lambda *a:None,writable_pointer=lambda a,n:True,
            _overlapping_regions=lambda a,b:iter((x for x in [(address,address+page-1,3),
                (address+2*page,address+count*page-1,3)] if x[0]<b and x[1]>=a)),
            bsd_finish=lambda pc,value,failed:finished.append((value,failed)))
        MachVM.bsd_trap(kernel,78,0)
        self.assertEqual(finished.pop(),(0,False))
        self.assertEqual([len(b) for a,b in writes],[65536,1])
        data=b''.join(b for a,b in writes)
        self.assertEqual(data,b'\x01\x00'+b'\x01'*(count-2))
        self.assertEqual(writes[-1][0],vector+65536)
        writes.clear();arguments=(address,0,0,0,0,0,0,0)
        kernel.writable_pointer=lambda a,n:False
        MachVM.bsd_trap(kernel,78,0)
        self.assertEqual(finished.pop(),(0,False));self.assertFalse(writes)
        arguments=(address,page,0,0,0,0,0,0)
        MachVM.bsd_trap(kernel,78,0)
        self.assertEqual(finished.pop(),(14,True));self.assertFalse(writes)
        kernel.writable_pointer=lambda a,n:a==vector
        arguments=(address+1,page,vector,0,0,0,0,0)
        MachVM.bsd_trap(kernel,78,0)
        self.assertEqual(finished.pop(),(0,False))
        self.assertEqual(writes.pop(),(vector,b'\x01\x00'))

    def test_large_regular_read_copies_in_bounded_chunks_and_keeps_pread_position(self):
        from arm64_mach import MachVM
        from io import BytesIO
        from types import SimpleNamespace
        size=17*1024*1024
        writes=[]
        data=b'x'*size
        entry=dict(directory=False,host='/fixture',handle=BytesIO(data),position=8)
        kernel=SimpleNamespace(files={3:entry},
                               machine=SimpleNamespace(mem_write=lambda addr, payload:writes.append((addr,len(payload),payload[:1]))),
                               writable_pointer=lambda addr, length:length<=4*1024*1024)
        self.assertEqual(MachVM.file_call_rest(kernel,153,(3,0x10000,size,0),{}),(size,0))
        self.assertEqual(entry['position'],8)
        self.assertEqual(sum(count for _,count,_ in writes),size)
        self.assertEqual(writes[-1],(0x10000+16*1024*1024,1024*1024,b'x'))
        writes.clear()
        kernel.writable_pointer=lambda addr,length:addr==0x10000
        self.assertEqual(MachVM.file_call_rest(kernel,3,(3,0x10000,size),{}),(0,14))
        self.assertFalse(writes)

    def test_c_string_reads_chunks_without_crossing_an_unmapped_page(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        memory=bytes(4096-201)+b'a'*200+b'\0'
        reads=[]
        def read(address,length):
            reads.append((address,length))
            if address+length>len(memory):
                raise ValueError('Unmapped guest memory read')
            return memory[address:address+length]
        kernel=SimpleNamespace(read=read)
        self.assertEqual(MachVM.c_string(kernel,4096-201),'a'*200)
        self.assertEqual(reads,[(4096-201,201)])
        with self.assertRaisesRegex(ValueError,'budget'):
            MachVM.c_string(kernel,4096-201,200)
        with self.assertRaisesRegex(ValueError,'Unmapped'):
            MachVM.c_string(SimpleNamespace(read=lambda address,length:read(address, length).replace(b'\0',b'_')),4096-201)

    def test_empty_pathname_is_enoent_not_the_working_directory(self):
        import os
        from arm64_mach import MachVM
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root=os.path.realpath(folder);os.makedirs(os.path.join(root,'var/root/dev/Hello'))
            kernel=SimpleNamespace(files={},main_path=None,working_directory='/var/root/dev/Hello',file_roots=([root],None),
                                   view_allowed=[root],view_bundles=lambda:[],writable_root=root)
            kernel.view_candidates=lambda path:MachVM.view_candidates(kernel,path)
            kernel.absolute_link_target=lambda path:None;kernel.bundle_child=lambda path:None
            self.assertEqual(MachVM.host_path(kernel,'.'),os.path.join(root,'var/root/dev/Hello'))
            self.assertIsNone(MachVM.host_path(kernel,''))
            self.assertIsNone(MachVM.writable_host(kernel,''))
    def test_getpgrp_answers_the_guest_group_kept_by_setsid(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        finished=[]
        kernel=SimpleNamespace(task_identity=(700,600,650),record=lambda event:None,file_call=lambda *a:None,
            machine=SimpleNamespace(reg_read=lambda r:0),
            bsd_finish=lambda pc,value,failed=False:finished.append((value,failed)))
        kernel.guest_identity=lambda:MachVM.guest_identity(kernel)
        kernel.guest_pgid=650
        self.assertIn(81,MachVM.BSD_SYSCALLS)
        MachVM.bsd_trap(kernel,81,0)
        self.assertEqual(finished.pop(),(650,False))
        MachVM.bsd_trap(kernel,147,0) # setsid: leader of a new group, which getpgrp then reports.
        self.assertEqual(finished.pop(),(700,False))
        kernel.guest_pgid=kernel.task_identity[2]
        MachVM.bsd_trap(kernel,81,0)
        self.assertEqual(finished.pop(),(700,False))
    def test_getrlimit_nproc_reports_the_kernels_process_limits(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unicorn import arm64_const as regs
        arguments=[7,0x5000,0,0,0,0,0,0];writes=[];finished=[]
        kernel=SimpleNamespace(record=lambda event:None,file_call=lambda *a:None,MAXPROC=MachVM.MAXPROC,MAXPROCPERUID=MachVM.MAXPROCPERUID,
            machine=SimpleNamespace(reg_read=lambda r:arguments[r-regs.UC_ARM64_REG_X0],mem_write=lambda a,b:writes.append((a,bytes(b)))),
            writable_pointer=lambda a,n:a==0x5000,bsd_finish=lambda pc,value,failed=False:finished.append((value,failed)))
        MachVM.bsd_trap(kernel,194,0)
        self.assertEqual(finished.pop(),(0,False))
        self.assertEqual(writes.pop(),(0x5000,struct.pack('<QQ',5333,8000)))
        arguments[0]=7|0x1000 # _RLIMIT_POSIX_FLAG is stripped.
        MachVM.bsd_trap(kernel,194,0)
        self.assertEqual(finished.pop(),(0,False));self.assertEqual(len(writes),1)
        arguments[1]=0x6000
        MachVM.bsd_trap(kernel,194,0)
        self.assertEqual(finished.pop(),(14,True));self.assertEqual(len(writes),1)
    def test_inaccessible_reservation_has_separate_budget_and_backed_overwrite_is_charged(self):
        from arm64_mach import MachVM
        from arm64_memory import Budget
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
        cpu=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        budget=Budget(1024*1024)
        kernel=MachVM(cpu,budget,lambda address,size:cpu.mem_read(address,size))
        reserve=24*1024**3
        kr,base=kernel.map_anonymous(0,reserve,1,0,0,0)
        self.assertEqual(kr,0)
        self.assertEqual(budget.used,0)
        self.assertFalse(kernel.available(base,reserve))
        self.assertEqual(kernel.map_anonymous(0,kernel.UNBACKED_LIMIT,1,0,0,0),(6,0))
        overwrite=kernel.VM_FLAGS_OVERWRITE
        self.assertEqual(kernel.map_anonymous(base,2*budget.limit,overwrite,0,3),(6,0))
        self.assertEqual(kernel.map_anonymous(base,kernel.PAGE,overwrite,0,3),(0,base))
        self.assertEqual(budget.used,kernel.PAGE)
        self.assertEqual(kernel.deallocate(kernel.SELF,base,reserve),0)
        self.assertTrue(kernel.available(base,reserve))
        self.assertEqual(budget.used,0)

    def test_signal_mask_updates_are_observable_and_invalid_how_sets_carry(self):
        result=self.run_guest('''stp x29,x30,[sp,#-32]!
mov w8,#16
str w8,[sp,#16]
mov x0,#1
add x1,sp,#16
add x2,sp,#20
mov x16,#48
svc #0x80
b.cs fail
ldr w8,[sp,#20]
cbnz w8,fail
mov x0,#3
mov x1,#0
add x2,sp,#20
mov x16,#48
svc #0x80
ldr w8,[sp,#20]
cmp w8,#16
b.ne fail
mov x0,#99
add x1,sp,#16
mov x2,#0
mov x16,#48
svc #0x80
b.cc fail
cmp x0,#22
b.ne fail
mov x0,#42
b done
fail:mov x0,#90
done:ldp x29,x30,[sp],#32
ret''')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([t['newMask'] for t in result['machTraps']],[16,16,16])
    def test_native_host_page_size_reads_bootstrapped_kernel_globals(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        spec=importlib.util.spec_from_file_location('cached_execution',Path(__file__).resolve().parents[1]/'wsl/arm64-cache-experiment.py')
        cached=importlib.util.module_from_spec(spec);spec.loader.exec_module(cached)
        from arm64_mach import MachVM
        with cached.CachedExecution(path,unsigned_auth=True) as execution:
            kernel=MachVM(execution.machine,execution.pager.budget,execution.bridge.read)
            info=kernel.bootstrap(execution.cache,execution.pager)
            self.assertEqual(info['absent'],[])
            pointer=execution.bridge.alloc(bytes(8))
            self.assertEqual(execution.call('/usr/lib/libSystem.B.dylib','_host_page_size',[0,pointer]),0)
            self.assertEqual(struct.unpack('<Q',execution.bridge.read(pointer,8))[0],16384)
            thread=execution.call('/usr/lib/libSystem.B.dylib','_pthread_self')
            self.assertEqual(thread,kernel.thread_address)
            self.assertEqual(execution.call('/usr/lib/libSystem.B.dylib','_pthread_mach_thread_np',[thread]),kernel.THREAD)
    def native_guest(self,source,symbols=(),*,executable='main',**kwargs):
        """Compile C against real cache addresses (macro N<symbol>) and run it through full startup."""
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        from dyld_cache import Cache
        with Cache(path) as cache:
            defines=''.join(f'#define N{name} {cache.lookup("/usr/lib/libSystem.B.dylib",name):#x}ULL\n' for name in symbols)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);file=root/'main.c';binary=root/executable;file.write_text(defines+source)
            binary.parent.mkdir(parents=True,exist_ok=True)
            try:subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector','-Wl,-e,_main',str(file),'-o',str(binary)],check=True,capture_output=True,text=True)
            except subprocess.CalledProcessError as error:raise AssertionError(f'Native fixture compilation failed: {error.stderr}') from error
            return runtime.run_image(binary,library_root=root,host_bridge=True,shared_cache=str(path),unsigned_pac=True,instructions=5000000,timeout_us=30000000,memory_mb=64,guest_heap_mb=4,**kwargs)
    def test_startup_runs_real_libc_initialization_first(self):
        result=self.native_guest('int main(void){return 42;}')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['guestCallbacks'][0]['label'],'/usr/lib/system/libsystem_c.dylib ___libc_init')
        self.assertEqual(result['guestCallbacks'][0]['status'],'completed')
    def test_apple_vector_carries_real_entropy_and_path(self):
        result=self.native_guest(r'''
static int starts(const char*s,const char*p){while(*p)if(*s++!=*p++)return 0;return 1;}
int main(int c,char**v,char**e,char**apple){
    int path=0,guard=0,entropy=0,munge=0;
    for(char**a=apple;*a;a++){
        path|=starts(*a,"executable_path=/");guard|=starts(*a,"stack_guard=0x");
        entropy|=starts(*a,"malloc_entropy=0x");munge|=starts(*a,"ptr_munge=0x");
    }
    return 64|path|guard<<1|entropy<<2|munge<<3;
}''')
        # Everything reaches main except stack_guard, which native libc consumes and scrubs.
        self.assertEqual(result['exitCode'],64|1|4|8)
        self.assertGreaterEqual(result['quietHostCalls']['_bzero'],1)
    def test_native_exit_handler_runs_once_with_its_argument(self):
        result=self.native_guest(r'''
static long value;
static void store(void*slot){*(long*)slot=42;}
int main(void){
    int(*reg)(void(*)(void*),void*,void*)=(void*)N___cxa_atexit;void(*fin)(void*)=(void*)N___cxa_finalize;
    if(reg(store,&value,(void*)0x7111))return 90;
    fin((void*)0x7111);if(value!=42)return 91;
    value=99;fin((void*)0x7111);if(value!=99)return 92;
    return 42;
}''',['___cxa_atexit','___cxa_finalize'])
        self.assertEqual(result['exitCode'],42)
    def test_host_statistics_reject_task_port_without_writing_vm_data(self):
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_,count=104;
    int data[104]={123};
    int (*stats64)(unsigned,int,int*,unsigned*)=(void*)N_host_statistics64;
    int (*stats)(unsigned,int,int*,unsigned*)=(void*)N_host_statistics;
    if(stats64(task,4,data,&count)!=22||data[0]!=123||count!=104)return 90;
    if(stats(task,3,data,&count)!=22||data[0]!=123||count!=104)return 91;
    if(stats(((unsigned(*)(void))N_mach_host_self)(),3,data,&count)||count!=4)return 92;
    return 42;
}''',['_host_statistics64','_host_statistics','_mach_task_self_','_mach_host_self'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_purgeable_vm_info_rejects_short_buffer_and_reports_absent_ledgers(self):
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_,count=35;
    int data[93]={123};
    int (*info)(unsigned,int,int*,unsigned*)=(void*)N_task_info;
    if(info(task,23,data,&count)!=4||data[0]!=123)return 90;
    count=93;
    if(info(task,23,data,&count)!=46||data[0]!=123)return 91;
    count=7;
    if(info(task,1,data,&count)!=4||data[0]!=123)return 92;
    count=8;
    if(info(task,1,data,&count)!=46||data[0]!=123)return 93;
    return 42;
}''',['_task_info','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_processor_load_info_returns_one_guest_cpu_and_owned_array(self):
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_,n=0,count=0,*data=0;
    unsigned host=((unsigned(*)(void))N_mach_host_self)();
    int (*info)(unsigned,int,unsigned*,unsigned**,unsigned*)=(void*)N_host_processor_info;
    if(info(host,2,&n,&data,&count)||n!=1||count!=4||!data)return 90;
    if(!(data[0]|data[1]|data[2]|data[3]))return 91;
    if(((int(*)(unsigned,void*,unsigned long))N_mach_vm_deallocate)(task,data,16))return 92;
    if(info(host,999,&n,&data,&count)!=4)return 93;
    return 42;
}''',['_host_processor_info','_mach_vm_deallocate','_mach_task_self_','_mach_host_self'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_native_mach_rpcs_return_real_rights_and_real_errors(self):
        result=self.native_guest(r'''
int main(void){
    unsigned(*host_self)(void)=(void*)N_mach_host_self;
    int(*clock)(unsigned,int,unsigned*)=(void*)N_host_get_clock_service;
    int(*sem)(unsigned,unsigned*,int,int)=(void*)N_semaphore_create;
    int(*release)(unsigned,unsigned)=(void*)N_mach_port_deallocate;
    unsigned task=*(unsigned*)N_mach_task_self_,host=host_self(),first=0,second=0,other=0,semaphore=0;
    if(clock(host,0,&first)||!first)return 90;
    if(clock(host,0,&second)||second!=first)return 91; /* One name, a second reference. */
    if(clock(host,99,&other)!=4||other)return 92;      /* KERN_INVALID_ARGUMENT. */
    if(sem(task,&semaphore,0,0)||!semaphore||semaphore==first)return 93;
    if(sem(task,&other,0,-1)!=4)return 94;
    if(release(task,0x7777)!=15)return 95;             /* KERN_INVALID_NAME. */
    /* Libc's own clock port is the same name: its reference plus this test's two. */
    if(release(task,first)||release(task,first)||release(task,first))return 96;
    if(release(task,first)!=15)return 97;              /* Every reference is gone. */
    if(release(task,host))return 98;
    return 42;
}''',['_mach_host_self','_host_get_clock_service','_semaphore_create','_mach_port_deallocate','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([t['message'] for t in result['machTraps'] if t['number']==-47 and t['pc']][-5:],[206,206,206,3418,3418])
    RAW_SYSCALL=r'''
static long sys(long n,long a,long b,long c,long d,long e,long f,int*failed){
    register long x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c,x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x16 __asm__("x16")=n;
    long carry;
    __asm__ volatile("svc #0x80\ncset %[carry],cs":[carry]"=r"(carry),"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3),"+r"(x4),"+r"(x5),"+r"(x16)::"memory","cc");
    *failed=(int)carry;return x0;
}
'''
    def test_getlogin_copies_bounded_guest_session_field(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0; char name[256];
    for(int i=0;i<256;i++)name[i]='!';
    if(sys(49,0,0,0,0,0,0,&failed)||failed)return 90;
    if(sys(49,0,1,0,0,0,0,&failed)!=14||!failed)return 91;
    if(sys(49,(long)name,2,0,0,0,0,&failed)||failed)return 92;
    if(name[0]!='r'||name[1]!='o'||name[2]!='!')return 93;
    if(sys(49,(long)name,256,0,0,0,0,&failed)||failed)return 94;
    if(name[2]!='o'||name[3]!='t'||name[255]!='!')return 95;
    for(int i=4;i<255;i++)if(name[i])return 96;
    return 42;
}''',environment={'USER':'untrusted'})
        self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_raw_syscall_results_and_error_flags(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;long stack;
    if(sys(266,(long)"com.example.absent",0,0,0,0,0,&failed)!=2||!failed)return 90;  /* shm_open: ENOENT. */
    if(sys(54,1,0x4004667a,(long)&stack,0,0,0,&failed)!=25||!failed)return 91;       /* isatty(1): ENOTTY. */
    if(sys(54,1,0x40487413,(long)&stack,0,0,0,&failed)!=25||!failed)return 92;
    if(sys(54,9,0x4004667a,(long)&stack,0,0,0,&failed)!=9||!failed)return 93;        /* EBADF. */
    if(sys(97,1,2,0,0,0,0,&failed)!=47||!failed)return 94;                           /* socket: EAFNOSUPPORT. */
    if(sys(381,(long)"Sandbox",2,0,0,0,0,&failed)!=103||!failed)return 95;           /* __mac_syscall: ENOPOLICY. */
    if(sys(327,0,0,0,0,0,0,&failed)!=0||failed)return 96;                            /* issetugid. */
    int flags=-1;
    if(sys(169,0,0,(long)&flags,4,0,0,&failed)!=0||failed||flags!=0)return 97;       /* csops: CS_VALID not claimed. */
    if(sys(169,0,0,(long)&flags,8,0,0,&failed)!=0||failed)return 98;                /* CS_OPS_STATUS ignores usersize, per kern_proc.c. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
        self.assertIn(dict(policy='Sandbox',call=2),[{k:t.get(k) for k in('policy','call')} for t in result['machTraps'] if t['number']==381])
    def test_native_preference_parent_check_uses_the_open_file(self):
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as home:
            directory=Path(home)/'private/var/root/Library/Preferences'
            directory.mkdir(parents=True)
            with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1','LUMENWING_WRITABLE_ROOT':home,
                                        'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long directory=sys(5,(long)"/private/var/root/Library/Preferences",0x40100000,0,0,0,0,&failed);
    if(failed)return 90;
    long fd=sys(463,directory,(long)"example.plist",0x200,0600,0,0,&failed);
    if(failed)return 91;
    long check[2]={fd,0x102};
    if(sys(381,(long)"Sandbox",12,(long)check,0,0,0,&failed)||failed)return 92;
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 93;
    fd=sys(463,directory,(long)"example.plist",2,0,0,0,&failed);
    if(failed)return 94;
    if(sys(4,fd,(long)"saved",5,0,0,0,&failed)!=5||failed)return 95;
    return 42;
}''')
            self.assertEqual(result['exitCode'],42,result.get('machTraps',[])[-8:])
            self.assertEqual((directory/'example.plist').read_bytes(),b'saved')

    def test_native_simulator_ocsp_cache_is_writable_only_for_trustd(self):
        self.check_native_ocsp_cache({'LUMENWING_SIM_PROCESSES':'1','LUMENWING_NATIVE_TRUST_CACHE':'0'})

    def test_native_host_ocsp_cache_is_writable_only_for_trustd(self):
        self.check_native_ocsp_cache({'LUMENWING_SIM_PROCESSES':'0','LUMENWING_NATIVE_TRUST_CACHE':'1'})

    def check_native_ocsp_cache(self,environment):
        import os
        from unittest.mock import patch
        from arm64_mach import MachVM

        with tempfile.TemporaryDirectory() as home:
            private=Path(home)/MachVM.OCSP_CACHE_DIRECTORY.lstrip('/')
            (Path(home)/'var').symlink_to('private/var')
            outside=Path(home)/'outside'
            outside.touch()
            with patch.dict(os.environ,{**environment,'LUMENWING_WRITABLE_ROOT':home,
                                        'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                ordinary=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long result=sys(5,(long)"/var/protected/trustd/private/FFFFEEEE-DDDD-CCCC-BBBB-AAAA00000000/ocspcache.sqlite3",0x202,0600,0,0,0,&failed);
    return result==30&&failed ? 42 : 90;
}''')
                self.assertFalse(private.exists())
                trust=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    const char* directory="/var/protected/trustd/private/FFFFEEEE-DDDD-CCCC-BBBB-AAAA00000000";
    long dir=sys(5,(long)directory,0x40100000,0,0,0,0,&failed);
    if(failed)return 90;
    long fd=sys(463,dir,(long)"ocspcache.sqlite3",0x202,0600,0,0,&failed);
    if(failed)return 91;
    if(sys(4,fd,(long)"cache",5,0,0,0,&failed)!=5||failed)return 92;
    fd=sys(463,dir,(long)"ocspcache.sqlite3-wal",0x202,0600,0,0,&failed);
    if(failed)return 93;
    if(sys(463,dir,(long)"TrustSettings.plist",0x202,0600,0,0,&failed)!=30||!failed)return 94;
    return 42;
}''',executable='usr/libexec/trustd')
                (private/'ocspcache.sqlite3-shm').symlink_to(outside)
                symlink_probe=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long result=sys(5,(long)"/var/protected/trustd/private/FFFFEEEE-DDDD-CCCC-BBBB-AAAA00000000/ocspcache.sqlite3-shm",0x402,0600,0,0,0,&failed);
    return result==30&&failed ? 42 : 90;
}''',executable='usr/libexec/trustd')
            self.assertEqual(ordinary['exitCode'],42,ordinary.get('machTraps',[])[-8:])
            self.assertEqual(trust['exitCode'],42,trust.get('machTraps',[])[-8:])
            self.assertEqual(symlink_probe['exitCode'],42,symlink_probe.get('machTraps',[])[-8:])
            self.assertEqual((private/'ocspcache.sqlite3').read_bytes(),b'cache')
            self.assertTrue((private/'ocspcache.sqlite3-wal').is_file())
            self.assertEqual(outside.read_bytes(),b'')

    def test_unsupported_requests_block_by_name(self):
        for body,message in (('sys(54,1,0x7777,0,0,0,0,&failed)','ioctl request 0x7777'),
                             ('sys(266,(long)"x",0x200,0,0,0,0,&failed)',"shm_open creating 'x'"),
                             ('sys(97,2,1,0,0,0,0,&failed)','socket domain=2 type=1'),
                             ('sys(169,0,99,0,0,0,0,&failed)','csops operation=99'),
                             ('sys(336,2,1,32767,0,0,0,&failed)','proc_info call=2 pid=1 flavor=32767')):
            with self.subTest(body=body):
                with self.assertRaisesRegex(runtime.ExecutionBlocked,message):
                    self.native_guest(self.RAW_SYSCALL+'int main(void){int failed=0;'+body+';return 42;}')
    def test_sysctl_length_query_truncation_and_unknown_names(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,mib[2]={1,59};unsigned long value=0,length=0;
    if(sys(202,(long)mib,2,0,(long)&length,0,0,&failed)||failed||length!=8)return 90; /* Length query. */
    length=8;
    if(sys(202,(long)mib,2,(long)&value,(long)&length,0,0,&failed)||failed)return 91;
    if(value<=(unsigned long)&value||value-(unsigned long)&value>0x400000)return 92;  /* Above this frame, within the stack. */
    length=4;
    if(sys(202,(long)mib,2,(long)&value,(long)&length,0,0,&failed)!=12||!failed)return 93; /* Truncated: ENOMEM. */
    if(sys(202,(long)mib,99,0,(long)&length,0,0,&failed)!=22||!failed)return 94;
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'sysctl \[6, 9999\] is not implemented; no value was synthesized'):
            self.native_guest(self.RAW_SYSCALL+'int main(void){int failed=0,mib[2]={6,9999};long length=8,value;sys(202,(long)mib,2,(long)&value,(long)&length,0,0,&failed);return 42;}')
    def test_native_entropy_telemetry_is_absent_through_both_sysctl_apis(self):
        # Security's entropy-health analytics returns on the first unavailable
        # sysctl. No Apple health measurements exist in this host-backed RNG.
        result=self.native_guest(self.RAW_SYSCALL+r'''
static unsigned long count(const char*s){unsigned long n=0;while(s[n])n++;return n;}
int main(void){
    const char*names[]={"kern.entropy.health.startup_done",
        "kern.entropy.health.adaptive_proportion_test.failure_count",
        "kern.entropy.health.adaptive_proportion_test.max_observation_count",
        "kern.entropy.health.adaptive_proportion_test.reset_count",
        "kern.entropy.health.repetition_count_test.failure_count",
        "kern.entropy.health.repetition_count_test.max_observation_count",
        "kern.entropy.health.repetition_count_test.reset_count",
        "kern.entropy.filter.accepted_sample_count",
        "kern.entropy.filter.rejected_sample_count",
        "kern.entropy.filter.total_sample_count"};
    for(unsigned i=0;i<sizeof(names)/sizeof(*names);i++){
        unsigned long value=0x1122334455667788UL,length=sizeof(value);
        int failed=0,mib[2]={0,3};volatile int oid[8];for(int j=0;j<8;j++)oid[j]=55;
        unsigned long oid_length=sizeof(oid);
        if(sys(202,(long)mib,2,(long)oid,(long)&oid_length,(long)names[i],count(names[i]),&failed)!=2||!failed)return 90;
        if(oid_length!=sizeof(oid))return 91;
        for(int j=0;j<8;j++)if(oid[j]!=55)return 92;
        failed=0;
        if(sys(274,(long)names[i],count(names[i]),(long)&value,(long)&length,0,0,&failed)!=2||!failed)return 93;
        if(value!=0x1122334455667788UL||length!=sizeof(value))return 94;
        failed=0;
        if(sys(274,(long)names[i],count(names[i]),0,(long)&length,0,0,&failed)!=2||!failed||length!=sizeof(value))return 95;
        failed=0;
        if(sys(274,(long)names[i],count(names[i]),0,0,(long)&value,sizeof(value),&failed)!=2||!failed)return 96;
        if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)(names[i],&value,&length,0,0)!=-1||*((int*(*)(void))N___error)()!=2)return 97;
        if(value!=0x1122334455667788UL||length!=sizeof(value))return 98;
    }
    return 42;
}''',['_sysctlbyname','___error'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))
        calls=[e for e in result['machTraps'] if e.get('number')==274 and e.get('name','').startswith('kern.entropy.')]
        self.assertGreaterEqual(len(calls),30)
        self.assertTrue(all(e.get('returnValue')==2 for e in calls),calls)

    def test_native_security_entropy_analytics_returns_without_measurements(self):
        from dyld_cache import Cache
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        with Cache(path) as cache:
            security='/System/Library/Frameworks/Security.framework/Versions/A/Security'
            analytics=cache.lookup(security,'_SecCoreAnalyticsSendKernEntropyAnalytics')
            random=cache.lookup(security,'_SecRandomCopyBytes')
        result=self.native_guest(r'''
int main(void){
    ((void(*)(void))ANALYTICS)();
    volatile unsigned char data[18];for(int i=0;i<18;i++)data[i]=0xa5;
    if(((int(*)(void*,unsigned long,void*))RANDOM)(0,16,(void*)(data+1)))return 90;
    if(data[0]!=0xa5||data[17]!=0xa5)return 91;
    int changed=0;for(int i=1;i<17;i++)changed|=data[i]!=0xa5;
    return changed?42:92;
}'''.replace('ANALYTICS',hex(analytics)+'ULL').replace('RANDOM',hex(random)+'ULL'),native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))
        unavailable=[e for e in result['machTraps'] if e.get('number')==202 and e.get('mib')==[0,3] and e.get('returnValue')==2]
        self.assertGreaterEqual(len(unavailable),2) # Real health + filter analytics returned on absent counters.

    def test_unknown_entropy_sysctls_still_block(self):
        for number in (202,274):
            with self.subTest(number=number),self.assertRaisesRegex(runtime.ExecutionBlocked,'kern.entropy.health.unimplemented'):
                self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,mib[2]={0,3};unsigned long length=8,value=55;
    const char*name="kern.entropy.health.unimplemented";
    unsigned long size=0;while(name[size])size++;
    if(NUMBER==202)sys(202,(long)mib,2,(long)&value,(long)&length,(long)name,size,&failed);
    else sys(274,(long)name,size,(long)&value,(long)&length,0,0,&failed);
    return 42;
}'''.replace('NUMBER',str(number)))

    def test_procargs2_reports_current_guest_exec_strings(self):
        result=self.native_guest(r'''
int main(void){
    int(*query)(int*,unsigned,void*,unsigned long*,const void*,unsigned long)=(void*)N_sysctl;
    int mib[]={1,49,((int(*)(void))N_getpid)()};
    unsigned long n=0;
    if(query(mib,3,0,&n,0,0)||n<20||n>2048)return 91;
    char buf[2048];unsigned long capacity=n;
    if(query(mib,3,buf,&capacity,0,0)||capacity!=n||*(int*)buf!=3)return 92;
    char *p=buf+4;
    while(*p)p++;
    p++;
    for(char *q=buf+4;*q;q++)if(*p++!=*q)return 93;
    const char expected[]="\0two words\0\0GUEST=value\0";
    for(unsigned i=0;i<sizeof(expected);i++)if(*p++!=expected[i])return 94;
    if(p!=buf+n)return 95;
    capacity=4;
    if(query(mib,3,buf,&capacity,0,0)!=-1)return 96;
    return 42;
}''',['_sysctl','_getpid'],arguments=['two words',''],environment={'GUEST':'value'})
        self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_native_sysctl_procname_stores_name_truncates_reads_and_bounds_writes(self):
        result=self.native_guest(r'''
int main(void){
    int mib[2]={1,62};char name[64]={0};unsigned long length=sizeof(name);
    int(*query)(int*,unsigned,void*,unsigned long*,const void*,unsigned long)=(void*)N_sysctl;
    if(query(mib,2,name,&length,0,0)||length!=5||name[0]!='m'||name[4])return 90;
    char replacement[32];for(int i=0;i<32;i++)replacement[i]='a'+i%26;
    if(query(mib,2,0,0,replacement,32))return 91;
    length=sizeof(name);if(query(mib,2,name,&length,0,0)||length!=33||name[32])return 92;
    for(int i=0;i<32;i++)if(name[i]!=replacement[i])return 93;
    length=3;name[0]=name[1]=name[2]=0;
    if(query(mib,2,name,&length,0,0)||length!=3||name[0]!='a'||name[1]!='b'||name[2])return 94;
    char invalid[33]={0};
    if(query(mib,2,0,0,invalid,33)!=-1)return 95;
    length=sizeof(name);
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.procname",name,&length,0,0)||length!=33||name[0]!='a'||name[31]!=replacement[31])return 96;
    return 42;
}''',['_sysctl','_sysctlbyname'])
        self.assertEqual(result['exitCode'],42,[e for e in result.get('machTraps',[]) if e.get('number')==202][-8:])
        oversized=[e for e in result['machTraps'] if e.get('number')==202 and e.get('arguments',[None]*6)[5]=='0x21']
        self.assertEqual([e['returnValue'] for e in oversized],[22])

    def test_debugger_guest_cpu_queries(self):
        result=self.native_guest(r'''
int main(void){
    const char *names[]={"hw.cpu64bit_capable","sysctl.proc_translated","sysctl.proc_cputype","machdep.virtual_address_size"};
    int expected[]={1,0,0x0100000c,48};
    for(int i=0;i<4;i++){
        int value=-1;
        unsigned long length=sizeof(value);
        if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)(names[i],&value,&length,0,0))return 90+i;
        if(length!=4||value!=expected[i])return 94+i;
    }
    return 42;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_sysctl_osenvironment_without_device_tree_has_no_data(self):
        result=self.native_guest(r'''
int main(void){
    unsigned char data[16];for(int i=0;i<16;i++)data[i]=0xa5;
    unsigned long length=sizeof(data);
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("hw.osenvironment",data,&length,0,0)!=-1||length!=16)return 90;
    for(int i=0;i<16;i++)if(data[i]!=0xa5)return 91;
    return 42;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
        calls=[e for e in result['machTraps'] if e.get('number')==202]
        self.assertEqual(calls[-1]['returnValue'],22)

    def test_native_sysctl_minimalboot_matches_the_empty_boot_arguments(self):
        result=self.native_guest(r'''
int main(void){
    int value=-1;unsigned long length=sizeof(value);
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.minimalboot",&value,&length,0,0)||length!=4||value)return 90;
    value=-1;length=sizeof(value);
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.darkboot",&value,&length,0,0)||length!=4||value)return 92;
    char args[8]={1};length=sizeof(args);
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.bootargs",args,&length,0,0)||length!=1||args[0])return 91;
    return 42;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_getifaddrs_reports_the_guests_empty_interface_list(self):
        result=self.native_guest(r'''
int main(void){
    void *list=(void*)1;
    if(((int(*)(void**))N_getifaddrs)(&list)||list)return 90;
    ((void(*)(void*))N_freeifaddrs)(list);
    return 42;
}''',['_getifaddrs','_freeifaddrs'])
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_renameatx_without_flags_moves_the_real_file(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            directory=Path(home)/'private/tmp';directory.mkdir(parents=True)
            (directory/'before').write_bytes(b'actual rename payload')
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(r'''
int main(void){
    return ((int(*)(int,const char*,int,const char*,unsigned))N_renameatx_np)(-2,"/private/tmp/before",-2,"/private/tmp/after",0)?90:42;
}''',['_renameatx_np'])
            self.assertEqual(result['exitCode'],42,result.get('error'))
            self.assertFalse((directory/'before').exists())
            self.assertEqual((directory/'after').read_bytes(),b'actual rename payload')

    def test_native_developer_mode_query_has_no_absent_policy_data(self):
        result=self.native_guest(r'''
int main(void){
    int value=55;unsigned long length=4;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("security.mac.amfi.developer_mode_status",&value,&length,0,0)!=-1||value!=55)return 90;
    return 42;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
        self.assertEqual([e['returnValue'] for e in result['machTraps'] if e.get('number')==202][-1],2)

    def test_native_atm_diagnostic_request_requires_its_real_entitlement(self):
        result=self.native_guest(r'''
int main(void){
    unsigned host=((unsigned(*)(void))N_mach_host_self)();
    return ((int(*)(unsigned,unsigned))N_host_set_atm_diagnostic_flag)(host,1)==8?42:90;
}''',['_mach_host_self','_host_set_atm_diagnostic_flag'])
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_fileset_uuid_query_without_a_kernel_collection(self):
        result=self.native_guest(r'''
int main(void){
    const char* names[]={"kern.filesetuuid","kern.kernelcacheuuid","kern.systemfilesetuuid","kern.auxiliaryfilesetuuid"};
    for(int n=0;n<4;n++){
        unsigned char value[64];for(int i=0;i<64;i++)value[i]=55;
        unsigned long length=sizeof value;
        if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)(names[n],value,&length,0,0)!=-1)return 90;
        if(*((int*(*)(void))N___error)()!=2||length!=sizeof value)return 91;
        for(int i=0;i<64;i++)if(value[i]!=55)return 92;
    }
    return 42;
}''',['_sysctlbyname','___error'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_kernel_uuid_is_empty_without_a_macho_kernel(self):
        result=self.native_guest(r'''
int main(void){
    char value[37];for(int i=0;i<37;i++)value[i]=55;
    unsigned long length=sizeof value;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.uuid",value,&length,0,0)||length!=1||value[0])return 90;
    for(int i=1;i<37;i++)if(value[i]!=55)return 91;
    return 42;
}''',['_sysctlbyname'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_optional_kernel_facilities_report_their_absence(self):
        result=self.native_guest(r'''
int main(void){
    int pid=((int(*)(void))N_getpid)();
    if(((int(*)(unsigned,int,unsigned,void*,unsigned long))N_memorystatus_control)(14,pid,1,0,0)!=-1||*((int*(*)(void))N___error)()!=78)return 90;
    int value=55;unsigned long length=sizeof value;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("hw.jetsam_properties_product_type",&value,&length,0,0)!=-1||*((int*(*)(void))N___error)()!=2||value!=55)return 91;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("security.mac.platform_exec_logging",&value,&length,0,0)||value||length!=4)return 92;
    return 42;
}''',['_memorystatus_control','_sysctlbyname','___error','_getpid'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_unsupported_process_metrics_preserve_the_callers_buffer(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;long pid=((int(*)(void))N_getpid)();
    if(sys(336,8,pid+1,3,0,0,0,&failed)!=45||!failed)return 90;
    unsigned char value[512];for(int i=0;i<512;i++)value[i]=55;
    if(((int(*)(int,int,void*))N_proc_pid_rusage)(pid,6,value)!=-1||*((int*(*)(void))N___error)()!=22)return 91;
    for(int i=0;i<512;i++)if(value[i]!=55)return 92;
    int enable=1;unsigned long length=4;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("security.mac.platform_exec_logging",0,0,&enable,4)!=-1||*((int*(*)(void))N___error)()!=45)return 93;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("security.mac.platform_exec_logging",&enable,&length,0,0)||enable)return 94;
    return 42;
}''',['_getpid','_proc_pid_rusage','_sysctlbyname','___error'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_thread_cpu_limit_reports_the_absent_blocking_ledger(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    if(sys(446,-1,3,0x1e5a,0,0,0,&failed)!=45||!failed)return 90;
    if(sys(446,-1,3,0x1e00,0,0,0,&failed)!=22||!failed)return 91;
    if(sys(446,-1,3,0x1e64,0,0,0,&failed)!=22||!failed)return 92;
    return 42;
}''',native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_absent_pressure_monitor_and_readonly_exclusive_create(self):
        result=self.native_guest(r'''
int main(void){
    int value=55;unsigned long size=4;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.memorystatus_vm_pressure_level",&value,&size,0,0)!=-1||*((int*(*)(void))N___error)()!=2||value!=55||size!=4)return 90;
    if(((int(*)(const char*,int,int))N_open)("/private/var/MobileSoftwareUpdate/readonly-fixture",0xa02,0600)!=-1||*((int*(*)(void))N___error)()!=30)return 91;
    return 42;
}''',['_sysctlbyname','___error','_open'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_kext_request_reports_the_absent_extension_manager(self):
        result=self.native_guest(r'''
int main(void){
    unsigned host=((unsigned(*)(void))N_mach_host_self)();
    const char request[]="<dict><key>Predicate</key><string>Get Loaded Kext Info</string></dict>";
    unsigned long response=0,log=0;unsigned responseSize=0,logSize=0;int operation=99;
    int result=((int(*)(unsigned,unsigned,const void*,unsigned,unsigned long*,unsigned*,unsigned long*,unsigned*,int*))N_kext_request)(host,0,request,sizeof request,&response,&responseSize,&log,&logSize,&operation);
    return result==46&&!response&&!log&&operation==99?42:90;
}''',['_mach_host_self','_kext_request'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_parent_exit_reason_query_does_not_invent_a_reason(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as registry:
            child=subprocess.Popen(['/bin/true'])
            try:
                os.waitid(os.P_PID,child.pid,os.WEXITED|os.WNOWAIT)
                (Path(registry)/str(child.pid)).write_text('/bin/true')
                with patch.dict(os.environ,{'LUMENWING_PROC_REGISTRY':registry}):
                    result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;unsigned char buffer[24];for(int i=0;i<24;i++)buffer[i]=55;
    if(sys(336,2,CHILD_PID,25,0,(long)buffer,sizeof buffer,&failed)!=2||!failed)return 90;
    for(int i=0;i<24;i++)if(buffer[i]!=55)return 91;
    return 42;
}'''.replace('CHILD_PID',str(child.pid)),native_runtime=True)
                self.assertEqual(result['exitCode'],42,result.get('error'))
            finally:child.wait()

    def test_native_process_platform_comes_from_the_loaded_macho(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;unsigned platform=99;long pid=((int(*)(void))N_getpid)();
    if(sys(336,2,pid,30,0,(long)&platform,4,&failed)!=4||failed||platform!=1)return 90;
    platform=99;
    if(sys(336,2,pid,30,0,(long)&platform,3,&failed)!=22||!failed||platform!=99)return 91;
    return 42;
}''',['_getpid'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_nocache_mapping_reads_the_actual_file(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            path=Path(home)/'private/tmp/actual';path.parent.mkdir(parents=True)
            path.write_bytes(b'actual nocache mapping bytes'+bytes(16384-28))
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(r'''
int main(void){
    int fd=((int(*)(const char*,int))N_open)("/private/tmp/actual",0);if(fd<0)return 90;
    const char* mapped=((void*(*)(void*,unsigned long,int,int,int,long))N_mmap)(0,16384,1,0x40402,fd,0);
    if(mapped==(void*)-1)return 91;
    const char* expected="actual nocache mapping bytes";
    for(int i=0;expected[i];i++)if(mapped[i]!=expected[i])return 92;
    if(mapped[16383])return 93;
    if(((int(*)(void*,unsigned long))N_munmap)((void*)mapped,16384))return 94;
    return ((int(*)(int))N_close)(fd)?95:42;
}''',['_open','_mmap','_munmap','_close'],native_runtime=True)
            self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_strip_private_writable_file_mapping(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            path=Path(home)/'private/tmp/strip-map';path.parent.mkdir(parents=True)
            source=bytes(16384)+b'object!'
            path.write_bytes(source)
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long fd=sys(5,(long)"/private/tmp/strip-map",0,0,0,0,0,&failed);if(failed)return 90;
    long a=sys(197,0,7,3,0x42002,fd,16384,&failed);if(failed)return 91;
    long b=sys(197,0,7,3,0x42002,fd,16384,&failed);if(failed||a==b)return 92;
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 93;
    volatile unsigned char* p=(void*)a;volatile unsigned char* q=(void*)b;
    if(p[0]!='o'||q[6]!='!'||p[7]||q[16383])return 94;
    p[0]='X';p[7]=13;p[16383]=17;q[6]='Y';
    if(q[0]!='o'||q[7]||q[16383]||p[6]!='!'||p[0]!='X'||q[6]!='Y')return 95;
    if(sys(73,a,16384,0,0,0,0,&failed)||failed)return 96;
    if(sys(73,b,16384,0,0,0,0,&failed)||failed)return 97;
    fd=sys(5,(long)"/private/tmp/strip-map",1,0,0,0,0,&failed);if(failed)return 98;
    if(sys(197,0,7,3,0x42002,fd,16384,&failed)!=13||!failed)return 99;
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 100;
    return 42;
}''')
            self.assertEqual(result['exitCode'],42,result.get('error'))
            self.assertEqual(path.read_bytes(),source)

    def test_native_msync_flushes_real_shared_file_after_fd_close(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            path=Path(home)/'private/tmp/msync-file';path.parent.mkdir(parents=True);path.write_bytes(bytes(16384))
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;long fd=sys(5,(long)"/private/tmp/msync-file",2,0,0,0,0,&failed);if(failed)return 90;
    long address=sys(197,0,16384,3,1,fd,0,&failed);if(failed)return 91;
    unsigned char* p=(void*)address;for(int i=0;i<5;i++)p[i]=71+i;
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 92;
    if(sys(65,address,5,0x10,0,0,0,&failed)||failed)return 93;
    if(sys(405,address,5,1,0,0,0,&failed)||failed)return 94;
    if(sys(65,address+1,5,0x10,0,0,0,&failed)!=22||!failed)return 95;
    if(sys(65,address,0,0x10,0,0,0,&failed)!=22||!failed)return 96;
    if(sys(65,address,5,0x11,0,0,0,&failed)!=22||!failed)return 97;
    if(sys(65,0x500000000000UL,16384,0x10,0,0,0,&failed)!=12||!failed)return 98;
    return 42;
}''')
            self.assertEqual(result['exitCode'],42,result.get('error'))
            self.assertEqual(path.read_bytes()[:5],b'GHIJK')

    def test_native_route_socket_and_jetsam_limit_are_absent(self):
        from arm64_process import ProcessSupport
        result=self.native_guest(r'''
int main(void){
    if(((int(*)(int,int,int))N_socket)(17,3,0)!=-1||*((int*(*)(void))N___error)()!=47)return 90;
    int value=55;unsigned long length=4;
    if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)("kern.max_task_pmem",&value,&length,0,0)!=-1||*((int*(*)(void))N___error)()!=2||value!=55)return 91;
    return 42;
}''',['_socket','_sysctlbyname','___error'],native_runtime=True,process_support=ProcessSupport(spawn_children=True))
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_local_boot_and_unavailable_debug_clock_facilities(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,value=99,mib[2]={1,40};unsigned long length=4;
    if(sys(202,(long)mib,2,(long)&value,(long)&length,0,0,&failed)||failed||value||length!=4)return 90;
    const char* absent[]={"vm.task_no_footprint_for_debug","kern.monotonicclock_usecs"};
    for(int n=0;n<2;n++){
        unsigned long data[2]={55,66};length=sizeof data;
        if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)(absent[n],data,&length,0,0)!=-1||*((int*(*)(void))N___error)()!=2||data[0]!=55||data[1]!=66)return 91;
    }
    unsigned long address=55;
    if(((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)(*(unsigned*)N_mach_task_self_,&address,16384,0x400001)!=4||address!=55)return 92;
    return 42;
}''',['_sysctlbyname','___error','_mach_vm_allocate','_mach_task_self_'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_rename_swap_exchanges_both_actual_files_atomically(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            directory=Path(home)/'private/tmp';directory.mkdir(parents=True)
            first,second=directory/'first',directory/'second'
            first.write_bytes(b'first payload');second.write_bytes(b'second payload')
            identities=(first.stat().st_ino,second.stat().st_ino)
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(r'''
int main(void){
    int(*swap)(int,const char*,int,const char*,unsigned)=(void*)N_renameatx_np;
    if(swap(-2,"/private/tmp/first",-2,"/private/tmp/second",2))return 90;
    if(swap(-2,"/private/tmp/first",-2,"/private/tmp/missing",2)!=-1||*((int*(*)(void))N___error)()!=2)return 91;
    return 42;
}''',['_renameatx_np','___error'],native_runtime=True)
            self.assertEqual(result['exitCode'],42,result.get('error'))
            self.assertEqual((first.read_bytes(),second.read_bytes()),(b'second payload',b'first payload'))
            self.assertEqual((first.stat().st_ino,second.stat().st_ino),identities[::-1])
            self.assertFalse((directory/'missing').exists())

    def test_native_rename_exclusive_preserves_existing_targets(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            directory=Path(home)/'private/tmp';directory.mkdir(parents=True)
            source,target=directory/'source',directory/'target'
            source.write_bytes(b'source payload');target.write_bytes(b'target payload')
            identities=(source.stat().st_ino,target.stat().st_ino)
            (directory/'dangling').symlink_to('missing')
            (directory/'source-dir').mkdir()
            (directory/'source-dir'/'child').write_bytes(b'child payload')
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(r'''
int main(void){
    int(*rename_excl)(int,const char*,int,const char*,unsigned)=(void*)N_renameatx_np;
    int*(*error)(void)=(void*)N___error;
    if(rename_excl(-2,"/private/tmp/source",-2,"/private/tmp/target",4)!=-1||*error()!=17)return 90;
    if(rename_excl(-2,"/private/tmp/source",-2,"/private/tmp/dangling",4)!=-1||*error()!=17)return 91;
    if(rename_excl(-2,"/private/tmp/source",-2,"/private/tmp/target",6)!=-1||*error()!=22)return 92;
    if(rename_excl(-2,"/private/tmp/missing",-2,"/private/tmp/absent",4)!=-1||*error()!=2)return 93;
    if(rename_excl(-2,"/private/tmp/source",-2,"/private/tmp/moved",4))return 94;
    if(rename_excl(-2,"/private/tmp/source-dir",-2,"/private/tmp/moved-dir",4))return 95;
    return 42;
}''',['_renameatx_np','___error'],native_runtime=True)
            self.assertEqual(result['exitCode'],42,result.get('error'))
            self.assertEqual(target.read_bytes(),b'target payload')
            self.assertEqual(target.stat().st_ino,identities[1])
            self.assertEqual((directory/'moved').read_bytes(),b'source payload')
            self.assertEqual((directory/'moved').stat().st_ino,identities[0])
            self.assertEqual((directory/'moved-dir'/'child').read_bytes(),b'child payload')
            self.assertTrue((directory/'dangling').is_symlink())
            self.assertFalse(source.exists())
            self.assertFalse((directory/'absent').exists())

    def test_native_vm_read_returns_an_independent_owned_copy(self):
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_;unsigned long address=0,copy=0;unsigned count=0;
    if(((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)(task,&address,16384,1))return 90;
    unsigned char* data=(void*)address;for(int i=0;i<64;i++)data[i]=i+1;
    if(((int(*)(unsigned,unsigned long,unsigned long,unsigned long*,unsigned*))N_mach_vm_read)(task,address+3,47,&copy,&count)||count!=47||copy==address+3)return 91;
    unsigned char* other=(void*)copy;for(int i=0;i<47;i++)if(other[i]!=i+4)return 92;
    other[0]=99;if(data[3]!=4)return 93;
    if(((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)(task,copy,count))return 94;
    copy=55;count=66;
    if(((int(*)(unsigned,unsigned long,unsigned long,unsigned long*,unsigned*))N_mach_vm_read)(task,1,16,&copy,&count)!=1||copy!=55||count!=66)return 95;
    return ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)(task,address,16384)?96:42;
}''',['_mach_task_self_','_mach_vm_allocate','_mach_vm_read','_mach_vm_deallocate'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_process_role_policy_reports_the_missing_scheduler(self):
        result=self.native_guest(r'''
int main(void){
    int pid=((int(*)(void))N_getpid)();
    if(((int(*)(int,int,int))N_setpriority)(6,pid,4)!=-1||*((int*(*)(void))N___error)()!=45)return 90;
    if(((int(*)(int,int,int))N_setpriority)(4,pid,0)!=-1||*((int*(*)(void))N___error)()!=45)return 91;
    const char* absent[]={"kern.exclaves_status","kern.roots_installed"};
    for(int n=0;n<2;n++){
        unsigned long value=55,length=sizeof value;
        if(((int(*)(const char*,void*,unsigned long*,const void*,unsigned long))N_sysctlbyname)(absent[n],&value,&length,0,0)!=-1||*((int*(*)(void))N___error)()!=2||value!=55)return 92;
    }
    return 42;
}''',['_setpriority','_getpid','___error','_sysctlbyname'],native_runtime=True)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_kern_proc_pid_can_inspect_a_registered_peer(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as registry:
            child=subprocess.Popen(['/bin/sleep','300'])
            try:
                (Path(registry)/str(child.pid)).write_text('/bin/sleep')
                with patch.dict(os.environ,{'LUMENWING_PROC_REGISTRY':registry}):
                    result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,mib[4]={1,14,1,PEER_PID};unsigned char value[648];unsigned long length=sizeof value;
    if(sys(202,(long)mib,4,(long)value,(long)&length,0,0,&failed)||failed||length!=648)return 90;
    if(*(int*)(value+40)!=PEER_PID||value[36]!=2||value[243]!='s'||value[244]!='l')return 91;
    return 42;
}'''.replace('PEER_PID',str(child.pid)))
                self.assertEqual(result['exitCode'],42,result.get('error'))
            finally:
                child.terminate();child.wait()

    def test_native_event_only_open_watches_the_symlink_itself(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            directory=Path(home)/'private/tmp';directory.mkdir(parents=True)
            (directory/'target').write_bytes(b'not the link')
            (directory/'link').symlink_to('target')
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home,'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(r'''
int main(void){
    int fd=((int(*)(const char*,int))N_open)("/private/tmp/link",0x208000);
    if(fd<0)return 90;
    unsigned char stat[144]={0};
    if(((int(*)(int,void*))N_fstat)(fd,stat)||(*(unsigned short*)(stat+4)&0170000)!=0120000)return 91;
    char c;
    if(((long(*)(int,void*,unsigned long))N_read)(fd,&c,1)!=-1)return 92;
    return ((int(*)(int))N_close)(fd)?93:42;
}''',['_open','_fstat','_read','_close'],native_runtime=True)
            self.assertEqual(result['exitCode'],42,result.get('error'))
            reads=[e for e in result['machTraps'] if e.get('number') in (3,396)]
            self.assertEqual(reads[-1]['returnValue'],9)

    def test_getattrlist_gives_every_attribute_real_core_services_needs_for_a_valid_file(self):
        # r74: real parseAttributeBuffer marks attributes valid only with 0x79c0d returned. Real CoreServicesInternal asks only for what ATTR_VOL_ATTRIBUTES says this kernel supports.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x80079e0d,0,4,0,0};
    unsigned buffer[64]={0};
    if(sys(220,(long)"/",(long)&list,(long)buffer,sizeof buffer,0,0,&failed)||failed)return 90;
    if(buffer[1]!=0x80079e0d||buffer[3]!=4)return 91;  /* The returned set is all that was asked. */
    /* Name reference, FSID, then the type: a directory. */
    if(buffer[6+2+2]!=2)return 92;
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} volume={5,0,0,0xC0000000,0,0,0};
    unsigned answer[64]={0};
    if(sys(220,(long)"/",(long)&volume,(long)answer,sizeof answer,0,0,&failed)||failed)return 93;
    if((answer[1]&0x79c0d)!=0x79c0d)return 94;  /* Valid common attributes cover real code's rule. */
    if((answer[1]&0x204000)!=0x204000)return 95;  /* r75: Finder info and user access, or real isHidden and isReadable fail the whole lookup. */
    /* Finder info sits between the times and the owner, 32 bytes, zero; user access follows the flags. */
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} finder={5,0,0x80004000|0x8000|0x200000,0,0,0,0};
    unsigned info[64];for(int i=0;i<64;i++)info[i]=0xaaaaaaaa;
    if(sys(220,(long)"/",(long)&finder,(long)info,sizeof info,0,0,&failed)||failed)return 96;
    if(info[0]!=4+20+32+4+4||info[1]!=(0x80004000|0x8000|0x200000))return 97;
    for(int i=6;i<14;i++)if(info[i])return 98;
    if(info[14]!=0)return 99;   /* Owner: root. */
    if((info[15]&5)!=5)return 100;  /* Root reads and enters a directory. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_a_named_semaphore_is_absent_until_made_as_real_lsd_checks(self):
        # Real lsd's first-boot marker: open without create says whether it was made since this boot.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long e=sys(268,(long)"com.apple.lsd.firstboot",0,0,0,0,0,&failed);
    if(!failed||e!=2)return 90;                                                /* ENOENT */
    failed=0;long a=sys(268,(long)"com.apple.lsd.firstboot",0x200,0644,1,0,0,&failed);
    if(failed||!a)return 91;
    long b=sys(268,(long)"com.apple.lsd.firstboot",0,0,0,0,0,&failed);
    if(failed||!b||a==b)return 92;
    long x=sys(268,(long)"com.apple.lsd.firstboot",0xa00,0644,1,0,0,&failed);
    if(!failed||x!=17)return 93;                                               /* EEXIST with O_EXCL */
    failed=0;if(sys(269,a,0,0,0,0,0,&failed)||failed)return 94;
    long c=sys(269,a,0,0,0,0,0,&failed);if(!failed||c!=22)return 95;           /* Closed already. */
    failed=0;if(sys(270,(long)"com.apple.lsd.firstboot",0,0,0,0,0,&failed)||failed)return 96;
    long g=sys(268,(long)"com.apple.lsd.firstboot",0,0,0,0,0,&failed);
    if(!failed||g!=2)return 97;                                                /* Unlinked. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_shared_write_only_mmap_keeps_a_single_posix_shm_backing(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home,patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':home}):
            result=self.native_guest(r'''
#define MAP ((void*(*)(void*,unsigned long,int,int,int,long))N_mmap)
int main(void){
    const char*name="/FBW1:macrun";
    int fd=((int(*)(const char*,int,int))N_shm_open)(name,0x202,0600);
    if(fd<0||((int(*)(int,long))N_ftruncate)(fd,16384))return 90;
    volatile unsigned char*writer=MAP(0,16384,2,1,fd,0);
    volatile unsigned char*reader=MAP(0,16384,1,1,fd,0);
    if(writer==(void*)-1||reader==(void*)-1||reader[31])return 91;
    writer[31]=43;
    if(reader[31]!=43)return 92;
    if(((int(*)(const char*))N_shm_unlink)(name)||((int(*)(int))N_close)(fd))return 93;
    writer[31]=42;
    return reader[31];
}''',('_shm_open','_ftruncate','_mmap','_shm_unlink','_close'),native_runtime=True)
        self.assertEqual(result['exitCode'],42)
    def test_open_with_a_data_protection_class_opens_as_plain_open_does(self):
        # Real IconServices in a real icon service. No data protection on this disk, so the class has no effect.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    long fd=sys(216,(long)"/",0,4,0,0,0,&failed);
    if(failed||fd<0)return 90;
    long none=sys(216,(long)"/no/such/file/here",0,4,0,0,0,&failed);
    if(!failed||none!=2)return 91;  /* ENOENT, as open says. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_io_policy_is_kept_and_read_back(self):
        # r75, real DesktopServicesPriv under real NSLocalSavePanel. This kernel schedules no I/O, so a policy only reads back.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,param[3]={0,7,3};
    if(sys(322,2,(long)param,0,0,0,0,&failed)||failed)return 90;  /* IOPOL_CMD_SET */
    param[2]=99;
    if(sys(322,1,(long)param,0,0,0,0,&failed)||failed||param[2]!=3)return 91;  /* IOPOL_CMD_GET */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)

    def test_native_hard_link_save_backup_shares_inode_and_stays_inside_writable_home(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);directory=home/'private/var/root/dev/Hello/Hello';directory.mkdir(parents=True)
            source=directory/'main.swift';source.write_bytes(b'original source')
            (home/'var').symlink_to('private/var')
            with patch.dict(os.environ,{'LUMENWING_WRITABLE_ROOT':str(home),'LUMENWING_WRITABLE_ROOT_SHARED':'1'}):
                result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    const char*source="/var/root/dev/Hello/Hello/main.swift";
    const char*backup="/private/var/root/dev/Hello/Hello/main~.swift";
    if(sys(9,(long)source,(long)backup,0,0,0,0,&failed)||failed)return 90;
    if(sys(9,(long)source,(long)backup,0,0,0,0,&failed)!=17||!failed)return 91;
    if(sys(9,(long)"/var/root/missing",(long)"/var/root/new",0,0,0,0,&failed)!=2||!failed)return 92;
    if(sys(9,(long)source,(long)"/outside",0,0,0,0,&failed)!=30||!failed)return 93;
    if(sys(9,(long)"/main",(long)"/var/root/runtime-alias",0,0,0,0,&failed)!=18||!failed)return 94;
    failed=0;
    if(sys(57,(long)source,(long)"/var/root/source-link",0,0,0,0,&failed)||failed)return 95;
    if(sys(9,(long)"/var/root/source-link",(long)"/var/root/followed-link",0,0,0,0,&failed)||failed)return 96;
    if(sys(57,(long)"/main",(long)"/var/root/runtime-link",0,0,0,0,&failed)||failed)return 97;
    if(sys(9,(long)"/var/root/runtime-link",(long)"/var/root/runtime-escape",0,0,0,0,&failed)!=18||!failed)return 98;
    return 42;
}''')
            self.assertEqual(result['exitCode'],42,result.get('machTraps',[])[-8:])
            backup=directory/'main~.swift';followed=home/'private/var/root/followed-link'
            self.assertEqual(source.stat().st_ino,backup.stat().st_ino)
            self.assertEqual(source.stat().st_ino,followed.stat().st_ino)
            self.assertFalse(followed.is_symlink())
            self.assertEqual(source.stat().st_nlink,3)
            source.unlink()
            self.assertEqual(backup.read_bytes(),b'original source')
            self.assertEqual(backup.stat().st_nlink,2)
            self.assertFalse((home/'private/var/root/runtime-alias').exists())
            self.assertFalse((home/'private/var/root/runtime-escape').exists())

    def test_file_materialization_policy_cannot_be_changed_by_another_thread(self):
        from arm64_mach import MachVM
        from types import SimpleNamespace
        from unittest.mock import patch
        block=bytearray(12);finished=[];events=[]
        def write(address,data):
            self.assertEqual(address,0x2008);block[8:12]=data
        kernel=SimpleNamespace(machine=SimpleNamespace(mem_write=write),files={},current=SimpleNamespace(ident=1),
            record=events.append,file_call=lambda *a:None,read=lambda a,n:bytes(block),
            writable_pointer=lambda a,n:(a,n)==(0x2000,12),bsd_finish=lambda pc,value,failed:finished.append((value,failed)))
        def call(command,scope,kind,policy):
            block[:]=struct.pack('<iii',scope,kind,policy)
            with patch('arm64_mach.read_x',return_value=(command,0x2000,0,0,0,0,0,0)):
                MachVM.bsd_trap(kernel,322,0)
            self.assertEqual(finished.pop(),(0,False))
            return struct.unpack('<iii',block)[2]
        with patch.dict('os.environ',{'LUMENWING_FILE_EXTENSIONS':'0'}):
            call(2,1,3,1) # Main thread disables materialization while coordinating a save.
            kernel.current.ident=2
            self.assertEqual(call(1,1,3,99),0)
            call(2,1,3,2)
            kernel.current.ident=1
            self.assertEqual(call(1,1,3,99),1)
            call(2,0,9,1) # Process policy is still shared.
            kernel.current.ident=2
            self.assertEqual(call(1,0,9,99),1)
            call(2,1,3,0) # Background thread restores its own default.
            kernel.current.ident=1
            self.assertEqual(call(1,1,3,99),1)
        self.assertEqual(events[-1]['io_type'],3)
        self.assertEqual(events[-1]['kind'],'bsd')

    def test_dataless_resolver_node_is_absent_without_creating_a_registration(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,mib[2]={0,3},output[4]={11,22,33,44};unsigned long length=sizeof output;
    long error=sys(202,(long)mib,2,(long)output,(long)&length,(long)"vfs.nspace.resolver",19,&failed);
    if(error!=2||!failed||length!=sizeof output||output[0]!=11||output[3]!=44)return 90;
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)

    def test_what_real_xcodes_workspace_window_asks_this_kernel(self):
        # r73, real Xcode's workspace window and chooser: each answer is honest about this kernel, and no network family opens.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,pid=0,mib[2]={1,1};char text[16]={0};unsigned long length=sizeof text;
    if(sys(97,1,1,0,0,0,0,&failed)!=47||!failed)return 90;   /* socket AF_UNIX stream: EAFNOSUPPORT. */
    failed=0;
    if(sys(501,0,0,0,0,0,0,&failed)!=45||!failed)return 91;  /* necp_open: ENOTSUP. */
    if(sys(165,0,0,0,0,0,0,&failed)!=45||!failed)return 165;  /* quotactl: ENOTSUP. */
    failed=0;
    /* A size query reserves 20 additional PID slots. The filled buffer
       below must still return just the one actual guest PID. */
    if(sys(336,1,1,0,0,0,0,&failed)!=(1+20)*sizeof(pid)||failed)return 92;
    if(sys(336,1,1,0,0,(long)&pid,4,&failed)!=4||failed)return 93;
    if(pid!=sys(20,0,0,0,0,0,0,&failed))return 94;
    if(sys(202,(long)mib,2,(long)text,(long)&length,0,0,&failed)||failed)return 95;
    if(text[0]!='D'||text[5]!='n'||text[6])return 96;        /* kern.ostype. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_sysctlbyname_versions_match_the_real_sdk_system_version(self):
        plist=Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX27.2.sdk/System/Library/CoreServices/SystemVersion.plist')
        if not plist.exists():self.skipTest('Xcode SDK is not present')
        import plistlib
        real=plistlib.loads(plist.read_bytes())
        template=r'''
int main(void){
    int(*query)(const char*,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctlbyname;
    char value[32];unsigned long length=sizeof value;
    if(query("NAME",value,&length,0,0))return 90;
    const char*expected="EXPECTED";
    for(unsigned long i=0;;i++){if(value[i]!=expected[i])return 91;if(!expected[i]){if(length!=i+1)return 92;break;}}
    return 42;
}'''
        for name,key in (('kern.osproductversion','ProductVersion'),('kern.iossupportversion','iOSSupportVersion')):
            with self.subTest(name=name):
                result=self.native_guest(template.replace('NAME',name).replace('EXPECTED',real[key]),['_sysctlbyname'])
                self.assertEqual(result['exitCode'],42)
        with self.assertRaisesRegex(runtime.ExecutionBlocked,"sysctl name 'hw.nosuchname' is not implemented"):
            self.native_guest('''int main(void){char value[8];unsigned long length=8;
    return ((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("hw.nosuchname",value,&length,0,0);}''',['_sysctlbyname'])
    def test_access_sees_only_the_read_only_view_and_symlinks_cannot_escape_it(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as outside:
            secret=Path(outside)/'secret';secret.write_text('x');(Path(view)/'present').write_text('x')
            (Path(view)/'escape').symlink_to(secret)
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder);file=root/'main.c';binary=root/'main'
                file.write_text(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;
    if(sys(33,(long)"/present",0,0,0,0,0,&failed)||failed)return 90;
    if(sys(33,(long)"/present",4,0,0,0,0,&failed)||failed)return 91;
    if(sys(33,(long)"/present",2,0,0,0,0,&failed)!=30||!failed)return 92;  /* EROFS. */
    if(sys(33,(long)"/absent",0,0,0,0,0,&failed)!=2||!failed)return 93;    /* ENOENT. */
    if(sys(33,(long)"/escape",0,0,0,0,0,&failed)!=2||!failed)return 94;    /* Links out of the view are not visible. */
    if(sys(33,(long)"relative",0,0,0,0,0,&failed)!=2||!failed)return 95;
    if(sys(33,(long)"/present",8,0,0,0,0,&failed)!=22||!failed)return 96;
    return 42;
}''')
                subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector','-Wl,-e,_main',str(file),'-o',str(binary)],check=True,capture_output=True,text=True)
                result=runtime.run_image(binary,library_root=view,host_bridge=True,shared_cache=str(path),unsigned_pac=True,memory_mb=64)
            self.assertEqual(result['exitCode'],42)
    def test_mprotect_is_enforced_and_limited_to_guest_allocations(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'READ_PROT'):
            self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;unsigned long address=0;
    if(sys(-10,*(unsigned*)N_mach_task_self_,(long)&address,32768,1,0,0,&failed))return 90;
    *(volatile long*)address=1;
    if(sys(74,address,16384,0,0,0,0,&failed)||failed)return 91;
    *(volatile long*)(address+16384)=2; /* The second page stays writable. */
    return *(volatile long*)address?92:93; /* The guard page must fault. */
}''',['_mach_task_self_'])
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'mprotect outside guest Mach VM allocations'):
            self.native_guest(self.RAW_SYSCALL+'int main(void){int failed=0;sys(74,0x100000000UL,16384,1,0,0,0,&failed);return 42;}')
    def test_proc_info_reports_the_real_image_uuid(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;unsigned char info[56];
    long pid=sys(20,0,0,0,0,0,0,&failed);
    if(sys(336,2,pid,17,0,(long)info,56,&failed)!=56||failed)return 90;
    const unsigned*header=(const unsigned*)0x100000000UL;
    const unsigned char*command=(const unsigned char*)(header+8);
    for(unsigned i=0;i<header[4];i++){
        unsigned kind=*(const unsigned*)command,size=*(const unsigned*)(command+4);
        if(kind==0x1b){
            for(int b=0;b<16;b++)if(info[b]!=command[8+b])return 91;
            if(*(unsigned long*)(info+16)!=(unsigned long)pid)return 92;
            return 42;
        }
        command+=size;
    }
    return 93;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_native_time_functions_advance_from_the_host_clock(self):
        result=self.native_guest(r'''
int main(void){
    unsigned long(*absolute)(void)=(void*)N_mach_absolute_time;unsigned long(*continuous)(void)=(void*)N_mach_continuous_time;
    int(*timebase)(unsigned*)=(void*)N_mach_timebase_info;unsigned info[2]={0,0};
    unsigned long first=absolute();
    for(volatile int i=0;i<2000;i++);
    unsigned long second=absolute();
    if(!first||second<=first)return 90;
    if(continuous()<second)return 91;
    if(timebase(info)||info[0]!=125||info[1]!=3)return 92; /* Apple silicon: a 24 MHz counter */
    return 42;
}''',['_mach_absolute_time','_mach_continuous_time','_mach_timebase_info'])
        self.assertEqual(result['exitCode'],42)
    def test_cached_regions_match_a_fresh_scan_after_every_kind_of_change(self):
        # A stale list would give false answers without stopping anything, so every changing call is checked against Unicorn's own answer.
        import random,arm64_mach
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);arm64_mach.cache_mem_regions(machine)
        host=arm64_mach.HostRegion(16384*8,False);page=16384;rng=random.Random(7);mapped=[]
        def same():self.assertEqual(machine.mem_regions(),sorted(machine.fresh_mem_regions()))
        same()
        for step in range(400):
            action=rng.randrange(4);slot=0x100000000+rng.randrange(64)*page
            if action==0 and slot not in mapped:machine.mem_map(slot,page,3);mapped.append(slot)
            elif action==1 and slot not in mapped:machine.mem_map_ptr(slot,page,1,host.address+rng.randrange(8)*page);mapped.append(slot)
            elif action==2 and mapped:machine.mem_protect(rng.choice(mapped),page,rng.choice((1,3)))
            elif action==3 and mapped:
                gone=rng.choice(mapped);mapped.remove(gone);machine.mem_unmap(gone,page)
            same()
        with self.assertRaises(Exception):machine.mem_unmap(0x900000000,page) # A failing change must not leave a wrong list either.
        same()
    def test_writable_pointer_agrees_with_a_full_scan(self):
        import random,arm64_mach
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);arm64_mach.cache_mem_regions(machine)
        page=16384
        for index,protection in enumerate((3,1,3,3,1)):machine.mem_map(0x100000000+index*2*page,page,protection)
        machine.mem_map(0x100000000+10*page,page,3);machine.mem_map(0x100000000+11*page,page,3)    # Two neighbours, which Unicorn keeps as separate regions.
        check=type('Kernel',(),dict(machine=machine,read=lambda self,address,length:bytes(machine.mem_read(address,length)),writable_pointer=arm64_mach.MachVM.writable_pointer))()
        rng=random.Random(11)
        for _ in range(3000):
            address=0x100000000+rng.randrange(-page,14*page);length=rng.choice((1,8,page,2*page))
            scan=any(a<=address and address+length<=b+1 and p&2 for a,b,p in machine.fresh_mem_regions())
            try:machine.mem_read(address,length);readable=True
            except Exception:readable=False
            self.assertEqual(check.writable_pointer(address,length),readable and scan,(hex(address),length))
    def test_a_process_sees_its_own_folder_and_nothing_else_outside_the_view(self):
        # r69: real CFBundleGetMainBundle stats the folder. Without it a bare program has no main bundle, and real IOSurface reads through that NULL.
        import arm64_mach,inspect,os,tempfile
        cls=next(c for _,c in inspect.getmembers(arm64_mach,inspect.isclass) if 'host_path' in c.__dict__)
        kernel=cls.__new__(cls)
        with tempfile.TemporaryDirectory() as temp:
            os.makedirs(temp+'/a/b');kernel.main_path=temp+'/a/program';kernel.file_roots=None
            self.assertEqual(kernel.host_path(temp+'/a'),os.path.realpath(temp+'/a'))
            self.assertEqual(kernel.host_path(temp+'/a/program'),os.path.realpath(temp+'/a/program'))
            self.assertIsNone(kernel.host_path(temp+'/a/b'));self.assertIsNone(kernel.host_path(temp))
    def test_this_system_is_not_about_to_reboot_userspace(self):
        result=self.native_guest(r'''
int main(void){
    int value=7;unsigned long length=4;
    if(((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("kern.willuserspacereboot",&value,&length,0,0))return 90;
    return value==0&&length==4?42:91;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_no_apple_chip_is_claimed(self):
        result=self.native_guest(r'''
int main(void){
    unsigned value=7;unsigned long length=4;
    if(((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("hw.cpufamily",&value,&length,0,0))return 90;
    if(value!=0||length!=4)return 91;
    value=7;length=4;
    if(((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("hw.cpusubfamily",&value,&length,0,0))return 94;
    if(value!=0||length!=4)return 95;
    int packages=7;length=4;
    if(((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("hw.packages",&packages,&length,0,0))return 92;
    return packages==1?42:93;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_a_cpu_feature_not_answered_is_not_claimed(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,mib[2]={0,3},oid[8];unsigned long length=sizeof oid;static const char name[]="hw.optional.ucnormal_mem";
    return sys(202,(long)mib,2,(long)oid,(long)&length,(long)name,sizeof name-1,&failed)==2&&failed?42:90;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_no_cpu_speed_is_invented(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    /* Name to OID, the first half of sysctlbyname: ENOENT. Raw, because libc's error path needs thread storage this bare guest has not set up. */
    int failed=0,mib[2]={0,3},oid[8];unsigned long length=sizeof oid;static const char name[]="hw.cpufrequency_max";
    long value=sys(202,(long)mib,2,(long)oid,(long)&length,(long)name,sizeof name-1,&failed);
    if(value!=2||!failed)return 90;
    int bus[2]={6,14};failed=0;length=sizeof oid;
    return sys(202,(long)bus,2,(long)oid,(long)&length,0,0,&failed)==2&&failed?42:91;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_real_gethostname_gets_a_name_that_is_not_this_pcs(self):
        result=self.native_guest(r'''
int main(void){
    static char name[64];
    if(((int(*)(char*,unsigned long))N_gethostname)(name,64))return 90;
    return name[0]=='l'&&name[8]=='t'&&name[9]==0?42:91;
}''',['_gethostname'])
        self.assertEqual(result['exitCode'],42)
    def test_an_explicit_workloop_is_made_once_and_can_be_destroyed(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;struct{int version,flags;unsigned long id;int rest[5];} p={36,1,0x4180,{20,0,0,0,0}};
    if(sys(530,1,0,(long)&p,36,0,0,&failed)||failed)return 90;
    if(sys(530,1,0,(long)&p,36,0,0,&failed)!=17||!failed)return 91; /* EEXIST. */
    failed=0;if(sys(530,2,0,(long)&p,36,0,0,&failed)||failed)return 92;
    if(sys(530,2,0,(long)&p,36,0,0,&failed)!=2||!failed)return 93; /* ENOENT. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_native_busy_workloop_release_preserves_knote_until_its_real_delete(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0;struct{int version,flags;unsigned long id;int rest[5];} p={36,1,0x4180,{20,0,0,0,0}};
    struct{unsigned long ident;short filter;unsigned short flags;unsigned qos;unsigned long udata;unsigned fflags,xflags;long data;unsigned long ext[4];} ev={7,-10,0x21,0x1900,0,0,0,0,{0,0,0,0}};
    int(*kevent)(unsigned long,void*,int,void*,int,void*,void*,unsigned)=(void*)N_kevent_id;
    if(sys(530,1,0,(long)&p,36,0,0,&failed)||failed)return 90;
    if(kevent(p.id,&ev,1,0,0,0,0,0x20402))return 91;
    if(sys(530,2,0,(long)&p,36,0,0,&failed)||failed)return 92;
    if(kevent(p.id,0,0,0,0,0,0,0x20402))return 93; /* knote still retains workloop */
    if(sys(530,2,0,(long)&p,36,0,0,&failed)!=22||!failed)return 94;
    ev.flags=2;
    if(kevent(p.id,&ev,1,0,0,0,0,0x20402))return 95;
    if(kevent(p.id,0,0,0,0,0,0,0x20402)!=-1)return 96;
    failed=0;
    if(sys(530,1,0,(long)&p,36,0,0,&failed)||failed)return 97; /* id reusable */
    return 42;
}''',['_kevent_id'])
        self.assertEqual(result['exitCode'],42,result.get('machTraps',[])[-8:])
    def test_real_thread_info_describes_the_running_thread(self):
        # Through real thread_info, as real caulk calls it.
        result=self.native_guest(r'''
int main(void){
    int info[10]={9,9,9,9,9,9,9,9,9,9};unsigned count=10;
    unsigned self=((unsigned(*)(void))N_mach_thread_self)();
    if(((int(*)(unsigned,int,int*,unsigned*))N_thread_info)(self,3,info,&count))return 90;
    if(count!=10)return 91;
    if(info[5]!=1)return 92; /* POLICY_TIMESHARE. */
    if(info[6]!=1)return 93; /* TH_STATE_RUNNING: it is the caller. */
    if(info[8])return 94; /* Not suspended. */
    count=5;
    if(((int(*)(unsigned,int,int*,unsigned*))N_thread_info)(self,10,info,&count)||count!=5)return 95;
    if(info[1]!=31||info[3])return 96; /* A user thread's base priority, not depressed. */
    static int extended[28];count=28;
    if(((int(*)(unsigned,int,int*,unsigned*))N_thread_info)(self,5,extended,&count)||count!=28)return 97;
    if(extended[5]!=1||extended[6]!=1||extended[10]!=31)return 98; /* Policy, running, base priority. */
    return 42;
}''',['_mach_thread_self','_thread_info'])
        self.assertEqual(result['exitCode'],42)
    def test_real_mach_port_names_lists_a_real_port_with_its_rights(self):
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_,port=0,*names=0,*types=0,count=0,type_count=0;
    if(((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)(task,1,&port)||!port)return 90;
    if(((int(*)(unsigned,unsigned**,unsigned*,unsigned**,unsigned*))N_mach_port_names)(task,&names,&count,&types,&type_count))return 91;
    if(!count||count!=type_count||!names||!types)return 92;
    int found=0;for(unsigned i=0;i<count;i++)if(names[i]==port){found=1;if(!(types[i]&(1<<17)))return 93;}
    if(!found)return 94;
    if(((int(*)(unsigned,unsigned long,unsigned long))N_vm_deallocate)(task,(unsigned long)names,count*4))return 95;
    if(((int(*)(unsigned,unsigned long,unsigned long))N_vm_deallocate)(task,(unsigned long)types,type_count*4))return 96;
    return 42;
}''',['_mach_task_self_','_mach_port_allocate','_mach_port_names','_vm_deallocate'])
        self.assertEqual(result['exitCode'],42)
    def test_real_pid_for_task_gives_this_process_id(self):
        result=self.native_guest(r'''
int main(void){
    int pid=-7,other=-7;
    if(((int(*)(unsigned,int*))N_pid_for_task)(*(unsigned*)N_mach_task_self_,&pid))return 90;
    if(pid!=((int(*)(void))N_getpid)())return 91;
    if(((int(*)(unsigned,int*))N_pid_for_task)(0x7777,&other)!=5||other!=-1)return 92;
    return 42;
}''',['_pid_for_task','_mach_task_self_','_getpid'])
        self.assertEqual(result['exitCode'],42)
    def test_real_task_info_says_this_is_a_64_bit_task(self):
        result=self.native_guest(r'''
int main(void){
    unsigned flags=0,count=1;
    if(((int(*)(unsigned,int,unsigned*,unsigned*))N_task_info)(*(unsigned*)N_mach_task_self_,28,&flags,&count))return 90;
    return count==1&&flags==3?42:91;
}''',['_task_info','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_a_live_task_is_no_corpse(self):
        result=self.native_guest(r'''
int main(void){
    unsigned long address=7;unsigned long size=7;unsigned task=*(unsigned*)N_mach_task_self_;
    return ((int(*)(unsigned,unsigned,unsigned long*,unsigned long*))N_task_map_corpse_info_64)(task,task,&address,&size)==4?42:90;
}''',['_task_map_corpse_info_64','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_dyld_process_info_says_it_is_unavailable(self):
        result=self.native_guest(r'''
int main(void){
    int error=7;
    void *info=((void*(*)(unsigned,unsigned long,int*))N__dyld_process_info_create)(*(unsigned*)N_mach_task_self_,0,&error);
    return !info&&error==5?42:90;
}''',['__dyld_process_info_create','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_real_proc_pid_rusage_gives_memory_and_no_invented_times(self):
        result=self.native_guest(r'''
int main(void){
    static unsigned long info[12];info[2]=7;
    if(((int(*)(int,int,void*))N_proc_pid_rusage)(((int(*)(void))N_getpid)(),0,info))return 90;
    if(info[2])return 91; /* user time is not kept */
    if(!info[8])return 92; /* resident: mapped bytes */
    return 42;
}''',['_proc_pid_rusage','_getpid'])
        self.assertEqual(result['exitCode'],42)
    def test_real_extract_right_makes_a_send_once_right(self):
        # As real CA::Render::encode_sync_request calls it.
        result=self.native_guest(r'''
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_,port=0,right=0,type=0;
    if(((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)(task,1,&port)||!port)return 90;
    if(((int(*)(unsigned,unsigned,int,unsigned*,unsigned*))N_mach_port_extract_right)(task,port,21,&right,&type))return 91;
    if(type!=18||!right||right==0xffffffff)return 92;
    return 42;
}''',['_mach_task_self_','_mach_port_allocate','_mach_port_extract_right'])
        self.assertEqual(result['exitCode'],42)
    def test_this_disk_has_no_protection_class(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int failed=0,ends[2];
    if(((int(*)(int*))N_pipe)(ends))return 90;
    return sys(92,ends[0],63,0,0,0,0,&failed)==45&&failed?42:91;
}''',['_pipe'])
        self.assertEqual(result['exitCode'],42)
    def test_a_real_pipe_carries_bytes_then_ends_when_the_writer_closes(self):
        # Through real libc pipe, as real NSPipe calls it.
        result=self.native_guest(self.RAW_SYSCALL+r'''
int main(void){
    int ends[2]={-1,-1},failed=0;static char buffer[16];
    if(((int(*)(int*))N_pipe)(ends)||ends[0]<3||ends[1]<3||ends[0]==ends[1])return 90;
    if(((long(*)(int,const void*,unsigned long))N_write)(ends[1],"hello",5)!=5)return 91;
    if(((long(*)(int,void*,unsigned long))N_read)(ends[0],buffer,3)!=3||buffer[0]!='h'||buffer[2]!='l')return 92;
    if(sys(3,ends[1],(long)buffer,3,0,0,0,&failed)!=9||!failed)return 93; /* The write end cannot be read: EBADF. */
    if(sys(199,ends[0],0,0,0,0,0,&failed)!=29||!failed)return 94; /* ESPIPE. */
    if(((int(*)(int))N_close)(ends[1]))return 95;
    if(((long(*)(int,void*,unsigned long))N_read)(ends[0],buffer,16)!=2||buffer[0]!='l'||buffer[1]!='o')return 96;
    if(((long(*)(int,void*,unsigned long))N_read)(ends[0],buffer,16)!=0)return 97; /* End of file. */
    return ((int(*)(int))N_close)(ends[0])?98:42;
}''',['_pipe','_write','_read','_close'])
        self.assertEqual(result['exitCode'],42)
    def test_a_read_that_would_wait_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'would wait, which is not implemented'):
            self.native_guest(r'''
int main(void){
    int ends[2];static char buffer[4];
    ((int(*)(int*))N_pipe)(ends);
    ((long(*)(int,void*,unsigned long))N_read)(ends[0],buffer,4);
    return 42;
}''',['_pipe','_read'])
    def test_proc_pidpath_returns_the_real_executable_path(self):
        # Real proc_pidpath (libproc), as CoreFoundation calls it, and xnu's size checks through the raw call.
        result=self.native_guest(r'''
__asm__(".text\n.p2align 2\n_pi:\n mov x16,#336\n svc #0x80\n b.cc 1f\n neg x0,x0\n1:\n ret\n");
extern long pi(long call,long pid,long flavor,long arg,void*buffer,long size);
int main(void){
    long pid=((int(*)(void))N_getpid)();
    static char path[4096];static char outer[1024];
    int length=((int(*)(int,void*,unsigned))N_proc_pidpath)((int)pid,path,4096);
    if(length<6)return 90;
    if(path[0]!='/'||path[length])return 91;
    if(path[length-4]!='m'||path[length-3]!='a'||path[length-2]!='i'||path[length-1]!='n')return 92;  /* The executable, named main. */
    if(pi(2,pid,11,0,outer,1023)!=-12)return 93;     /* ENOMEM: under MAXPATHLEN. */
    if(pi(2,pid,11,0,path,4097)!=-84)return 94;      /* EOVERFLOW: over 4*MAXPATHLEN. */
    if(pi(2,pid,11,0,outer,1024))return 95;          /* Exactly MAXPATHLEN. */
    if(pi(2,pid,11,0,(void*)8,1024)!=-14)return 96;  /* EFAULT. */
    return 42;
}''',['_getpid','_proc_pidpath'])
        self.assertEqual(result['exitCode'],42)
    def test_setting_a_thread_name_follows_xnus_proc_setcontrol(self):
        # xnu bsd/kern/proc_info.c proc_setcontrol, PROC_SELFSET_THREADNAME, through the raw call and real pthread_setname_np.
        result=self.native_guest(r'''
__asm__(".text\n.p2align 2\n_pi:\n mov x16,#336\n svc #0x80\n b.cc 1f\n neg x0,x0\n1:\n ret\n");
extern long pi(long call,long pid,long flavor,long arg,const void*buffer,long size);
int main(void){
    long pid=((int(*)(void))N_getpid)();
    static char name[64]="worker";
    if(pi(5,pid,2,0,name,6))return 90;
    if(pi(5,pid+1,2,0,name,6)!=-22)return 91;      /* EINVAL: another process. */
    if(pi(5,pid,2,0,name,64)!=-63)return 92;       /* ENAMETOOLONG: above MAXTHREADNAMESIZE-1. */
    if(pi(5,pid,2,0,name,63))return 93;            /* Exactly the limit. */
    if(pi(5,pid,2,0,(void*)8,6)!=-14)return 94;    /* EFAULT: copyin failed. */
    if(((int(*)(const char*))N_pthread_setname_np)("worker"))return 95;
    return 42;
}''',['_getpid','_pthread_setname_np'])
        self.assertEqual(result['exitCode'],42)
    def test_reply_ports_and_restartable_ranges(self):
        result=self.native_guest(r'''
struct range{unsigned long location;unsigned short length,recovery;unsigned flags;};
int main(void){
    unsigned(*reply)(void)=(void*)N_mach_reply_port;
    int(*release)(unsigned,unsigned)=(void*)N_mach_port_deallocate;
    int(*reg)(unsigned,struct range*,unsigned)=(void*)N_task_restartable_ranges_register;
    int(*sync)(unsigned)=(void*)N_task_restartable_ranges_synchronize;
    unsigned task=*(unsigned*)N_mach_task_self_,a=reply(),b=reply();
    if(!a||!b||a==b)return 90;
    if(release(task,a)!=17)return 91; /* Receive right only: KERN_INVALID_RIGHT. */
    struct range ranges[1]={{0x100000000UL,16,8,0}};
    if(reg(task,ranges,1))return 92;
    if(sync(task))return 93; /* A body-less request still needs a well-formed reply. */
    return 42;
}''',['_mach_reply_port','_mach_port_deallocate','_task_restartable_ranges_register','_task_restartable_ranges_synchronize','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42,[{k:t.get(k) for k in('number','message','replyMessage','return','arguments')} for t in result['machTraps'][-3:]])
    def test_host_info_serves_priority_and_refuses_other_flavors(self):
        result=self.native_guest(r'''
int main(void){
    int(*info)(unsigned,int,int*,unsigned*)=(void*)N_host_info;unsigned(*self)(void)=(void*)N_mach_host_self;
    int data[8];unsigned count=8,host=self();
    if(info(host,5,data,&count)||count!=8)return 90;
    if(data[3]!=31||data[6]!=0||data[7]!=79)return 91; /* MAXPRI_RESERVED, xnu host.c. */
    count=2;
    if(info(host,5,data,&count)!=5)return 92; /* KERN_FAILURE: too small. */
    return 42;
}''',['_host_info','_mach_host_self'])
        self.assertEqual(result['exitCode'],42)
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'host_info flavor 32767 is not implemented'):
            self.native_guest(r'''int main(void){int data[32];unsigned count=32;
    return ((int(*)(unsigned,int,int*,unsigned*))N_host_info)(((unsigned(*)(void))N_mach_host_self)(),32767,data,&count);}''',['_host_info','_mach_host_self'])
    def test_commpage_fields_are_true_for_this_machine(self):
        result=self.native_guest(r'''
int main(void){
    volatile unsigned char*page=(void*)0xfffffc000UL;
    if(page[0x22]!=1||page[0x34]!=1||page[0x35]!=1||page[0x36]!=1||page[0x2f]!=1)return 90; /* One CPU. */
    unsigned long wide=*(volatile unsigned long*)(page+0x10);unsigned narrow=*(volatile unsigned*)(page+0x20);
    if(wide!=narrow)return 96;                                /* One value, as commpage.c writes it. */
    if((narrow>>16&255)!=page[0x22]||!(narrow&0x8000))return 97; /* kNumCPUs is the NCPUS byte, and kUP is set for one CPU. */
    if((page[0x21]&3)!=3)return 98;                           /* kHasAdvSIMD and kHasAdvSIMD_HPFPCvt: the byte real vImage tests. */
    /* What those two bits claim really executes here: a vector fused multiply-add and a half-precision conversion. */
    float in[4]={1.5f,2.5f,3.5f,4.5f},out[4];unsigned short half[4];
    __asm__ volatile("ld1 {v0.4s},[%0]\nfmov v1.4s,#2.0\nmovi v2.4s,#0\nfmla v2.4s,v0.4s,v1.4s\nst1 {v2.4s},[%1]\nfcvtn v3.4h,v0.4s\nst1 {v3.4h},[%2]\n":: "r"(in),"r"(out),"r"(half):"v0","v1","v2","v3","memory");
    if(out[0]!=3.0f||out[3]!=9.0f||half[0]!=0x3e00)return 99;
    if(page[0x90]||page[0x91]||page[0x10c])return 91;
    if(*(volatile unsigned*)(page+0x100))return 92;
    if(*(volatile unsigned long*)(page+0x98))return 93;
    if(*(volatile unsigned*)0xfffff4084UL)return 95;
    return (int)(*(volatile unsigned long*)(page+0x38)>>20)+100;
}''')
        self.assertEqual(result['exitCode'],(result['memoryBudget']['limitBytes']>>20)+100) # This guest's real budget.
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'Read-only commpage read at \+0x88 size=8 is not implemented'):
            self.native_guest('int main(void){return (int)*(volatile long*)0xfffff4088UL;}')
    def test_dyld_queries_answer_from_real_load_commands(self):
        result=self.native_guest(self.RAW_SYSCALL+r'''
static long twice(long value){return value*2;}
static unsigned long pair(unsigned long*second){
    register unsigned long x0 __asm__("x0"),x1 __asm__("x1")=99;register unsigned long x16 __asm__("x16")=N__dyld_get_lib_msg_send_offsets;
    __asm__ volatile("blr x16":"=r"(x0),"+r"(x1):"r"(x16):"x30","memory","cc");
    *second=x1;return x0;
}
static int data;
int main(void){
    const void*header=(void*)0x100000000UL;
    if(!((int(*)(unsigned long))N_dyld_program_sdk_at_least)(0x000b000000000001UL))return 90;
    if(((int(*)(unsigned long))N_dyld_program_sdk_at_least)(0x000b000100000001UL))return 91;
    if(!((int(*)(unsigned long))N_dyld_program_minos_at_least)(0x000b000000000001UL))return 92;
    if(!((int(*)(const void*,unsigned long))N_dyld_minos_at_least)(header,0x000b000000000001UL))return 93;
    if(((unsigned(*)(const void*))N_dyld_get_sdk_version)(header)!=0xb0000)return 94;
    if(((unsigned(*)(const void*))N_dyld_get_min_os_version)(header)!=0xb0000)return 95;
    if(((unsigned(*)(void))N_dyld_get_program_sdk_version)()!=0xb0000)return 96;
    if(((unsigned(*)(void))N_dyld_get_program_min_os_version)()!=0xb0000)return 97;
    unsigned long token=((unsigned long(*)(void))N_dyld_get_program_sdk_version_token)();
    if(((unsigned(*)(unsigned long))N_dyld_version_token_get_platform)(token)!=1)return 98;
    if(!((int(*)(unsigned long,unsigned long))N_dyld_version_token_at_least)(token,0x000b000000000001UL))return 99;
    if(((int(*)(unsigned long,unsigned long))N_dyld_version_token_at_least)(token,0x000c000000000001UL))return 100;
    if(((int(*)(unsigned))N_dyld_is_simulator_platform)(1)||!((int(*)(unsigned))N_dyld_is_simulator_platform)(7))return 101;
    if(((int(*)(void))N_dyld_process_is_restricted)())return 102;
    if(!((int(*)(unsigned long))N_dyld_program_sdk_at_least)(0x07e40901ffffffffUL))return 103;  /* Fall 2020: macOS 11. */
    if(((int(*)(unsigned long))N_dyld_program_sdk_at_least)(0x07e50901ffffffffUL))return 104;   /* Fall 2021 is newer. */
    if(((long(*)(const void*))N__dyld_get_image_slide)((void*)N_getprogname))return 105;
    if(((int(*)(const char*))N_NSVersionOfLinkTimeLibrary)("NoSuchLibrary")!=-1)return 106;
    if(!((int(*)(const void*,long))N__dyld_is_memory_immutable)((void*)N_getprogname,8))return 107;
    if(((int(*)(const void*,long))N__dyld_is_memory_immutable)(&data,4))return 108;
    if(((long(*)(long(*)(long),long))N__dyld_call_with_writable_tpro_memory)(twice,21)!=42)return 109;
    const char*selector=((const char*(*)(const char*))N__dyld_get_objc_selector)("retain");
    if(!selector||selector[0]!='r'||selector[5]!='n'||selector[6])return 110;
    if(((const void*(*)(const char*))N__dyld_get_objc_selector)("a_selector_that_does_not_exist_anywhere"))return 112;
    unsigned long count;
    if(pair(&count)||count)return 111;
    ((void(*)(void))N__dyld_initializer)();
    return 42;
}''',['_dyld_program_sdk_at_least','_dyld_program_minos_at_least','_dyld_minos_at_least','_dyld_get_sdk_version','_dyld_get_min_os_version',
       '_dyld_get_program_sdk_version','_dyld_get_program_min_os_version','_dyld_get_program_sdk_version_token','_dyld_version_token_get_platform','_dyld_version_token_at_least',
       '_dyld_is_simulator_platform','_dyld_process_is_restricted','__dyld_get_image_slide','_getprogname','_NSVersionOfLinkTimeLibrary','__dyld_is_memory_immutable',
       '__dyld_call_with_writable_tpro_memory','__dyld_get_objc_selector','__dyld_get_lib_msg_send_offsets','__dyld_initializer'])
        self.assertEqual(result['exitCode'],42)
    def test_link_time_library_version_comes_from_the_load_command(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        from dyld_cache import Cache
        with Cache(path) as cache:address=cache.lookup('/usr/lib/libSystem.B.dylib','_NSVersionOfLinkTimeLibrary')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'lib.S').write_text('.text\n.globl _unused\n_unused:\n ret\n')
            base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
            subprocess.run([*base,'-dynamiclib','-Wl,-install_name,/usr/lib/libExample.B.dylib','-Wl,-current_version,3.2.1',str(root/'lib.S'),'-o',str(root/'libExample.dylib')],check=True,capture_output=True)
            (root/'main.c').write_text(f'''int main(void){{
    int(*version)(const char*)=(void*){address:#x}ULL;
    if(version("Example")!=0x30201)return 90;
    if(version("Exam")!=-1)return 91; /* Whole names only. */
    return 42;
}}''')
            subprocess.run([*base,'-O1','-fno-stack-protector','-Wl,-e,_main','-Wl,-needed_library,'+str(root/'libExample.dylib'),str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True)
            (Path(folder)/'usr/lib').mkdir(parents=True);(Path(folder)/'usr/lib/libExample.B.dylib').write_bytes((root/'libExample.dylib').read_bytes())
            result=runtime.run_image(root/'main',library_root=root,host_bridge=True,shared_cache=str(path),unsigned_pac=True,memory_mb=64)
        self.assertEqual(result['exitCode'],42)
    def test_native_issetugid_reports_an_unchanged_identity(self):
        result=self.native_guest('int main(void){return 42+((int(*)(void))N_issetugid)();}',['_issetugid'])
        self.assertEqual(result['exitCode'],42)
        self.assertIn(327,[t['number'] for t in result['machTraps']]) # It really reached the trap.
    def test_undefined_kernel_rpc_blocks_instead_of_replying(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'Kernel RPC 3405 to a task port is not implemented for task_info flavor 99; no reply was synthesized') as caught:
            self.native_guest(r'''
int main(void){
    int(*info)(unsigned,int,void*,unsigned*)=(void*)N_task_info;
    unsigned task=*(unsigned*)N_mach_task_self_,count=8;long data[8];
    return info(task,99,data,&count);
}''',['_task_info','_mach_task_self_'])
        self.assertEqual(caught.exception.result['status'],'blocked')
    def test_sysctlbyname_keeps_this_processs_system_version_compat(self):
        # Real libSystem sysctlbyname traps straight to Darwin syscall 274: set the flag, read it back, and the bare length query.
        result=self.native_guest(r'''
int main(void){
    int(*by_name)(const char*,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctlbyname;
    const char*name="kern.system_version_compat";int one=1,value=0;unsigned long length=sizeof value;
    if(by_name(name,0,0,&one,4))return 1;
    if(by_name(name,&value,&length,0,0)||value!=1||length!=4)return 2;
    length=0;
    if(by_name(name,0,&length,0,0)||length!=4)return 3;
    return by_name(name,0,0,&one,2)==-1?42:4; /* EINVAL for a value that is not an int */
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_task_dyld_info_reports_no_registered_image_infos(self):
        # As xnu does for a task whose dyld has registered no dyld_all_image_infos: success, address 0, size 0, format 0.
        result=self.native_guest(r'''
int main(void){
    int(*info)(unsigned,int,void*,unsigned*)=(void*)N_task_info;
    unsigned task=*(unsigned*)N_mach_task_self_,count=5;struct{unsigned long address,size;int format;}data={1,1,1};
    if(info(task,17,&data,&count)!=0||count!=5)return 1;
    if(data.address||data.size||data.format)return 2;
    count=4;
    return info(task,17,&data,&count)==4?42:3; /* KERN_INVALID_ARGUMENT for a short buffer */
}''',['_task_info','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_mach_vm_map_honours_alignment_and_protection(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'WRITE_PROT') as caught:
            self.run_guest('''stp x29,x30,[sp,#-32]!
mov x16,#-28
svc #0x80
str xzr,[sp,#16]
add x1,sp,#16
mov x2,#16384
mov x3,#0xfffff
movz x4,#1
movk x4,#0x4900,lsl #16
mov x5,#1
mov x16,#-15
svc #0x80
cbnz x0,fail
ldr x8,[sp,#16]
tst x8,#0xfffff
b.ne fail
ldr x9,[x8]
cbnz x9,fail
str x8,[x8]
fail: mov x0,#90
ldp x29,x30,[sp],#32
ret''')
        trap=[t for t in caught.exception.result['machTraps'] if t['number']==-15]
        self.assertEqual(trap[0]['return'],0) # Mapped aligned and readable; only the write is refused.
    def test_dyld_platform_and_sdk_come_from_the_image_and_others_are_named_failures(self):
        result=self.native_guest(r'''
int main(void){
    unsigned(*platform)(void)=(void*)N_dyld_get_active_platform;
    int(*sdk)(const void*,unsigned long)=(void*)N_dyld_sdk_at_least;
    const void*header=(void*)0x100000000UL;
    if(platform()!=1)return 90;
    if(!sdk(header,0x000b000000000001UL))return 91; /* macOS 11.0: this fixture's SDK. */
    if(sdk(header,0x000b000100000001UL))return 92;  /* macOS 11.1 is newer. */
    if(sdk(header,0x0001000000000002UL))return 93;  /* Another platform never matches. */
    return 42;
}''',['_dyld_get_active_platform','_dyld_sdk_at_least'])
        self.assertEqual(result['exitCode'],42)
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Darwin bridge function is not implemented: _dyld_need_closure'):
            self.native_guest('int main(void){return ((int(*)(void))N_dyld_need_closure)();}',['_dyld_need_closure'])
    def test_unsigned_pac_mode_selects_a_cpu_with_real_atomics_and_no_pointer_auth(self):
        # Real instructions observed in the 27.2 cache: casa in os_unfair_lock, ldapr in dispatch_once.
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'main.S';binary=root/'main'
            source.write_text('''.text
.globl _main
_main:
sub sp,sp,#16
str xzr,[sp]
mov x8,sp
mov w9,#0
mov w10,#7
casa w9,w10,[x8]
cbnz w9,fail
ldapr w11,[x8]
cmp w11,#7
b.ne fail
mov x0,#42
b done
fail: mov x0,#90
done: add sp,sp,#16
ret
''')
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-march=armv8.5-a','-nostdlib','-fuse-ld=lld','-Wl,-e,_main',str(source),'-o',str(binary)],check=True,capture_output=True)
            result=runtime.run_image(binary,library_root=root,host_bridge=True,shared_cache=str(path),unsigned_pac=True,memory_mb=64)
            self.assertEqual(result['exitCode'],42)
            source.write_text('.text\n.globl _main\n_main:\nmov x0,#1\nmov x1,#2\npacga x0,x0,x1\nret\n')
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-march=armv8.5-a','-nostdlib','-fuse-ld=lld','-Wl,-e,_main',str(source),'-o',str(binary)],check=True,capture_output=True)
            with self.assertRaisesRegex(runtime.ExecutionBlocked,'UC_ERR_EXCEPTION'): # PACGA is not synthesized.
                runtime.run_image(binary,library_root=root,host_bridge=True,shared_cache=str(path),unsigned_pac=True,memory_mb=64)
    def cached_guest(self,body,**kwargs):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'main.S';binary=root/'main'
            source.write_text('.text\n.globl _main\n_main:\n'+body+'\n')
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-Wl,-e,_main',str(source),'-o',str(binary)],check=True,capture_output=True)
            return runtime.run_image(binary,library_root=root,host_bridge=True,shared_cache=str(path),unsigned_pac=True,memory_mb=64,**kwargs)
    @staticmethod
    def load_address(register,address):
        return (f'movz {register},#{address&0xffff}\nmovk {register},#{(address>>16)&0xffff},lsl #16\n'
                f'movk {register},#{(address>>32)&0xffff},lsl #32\n')
    def test_process_globals_hold_the_real_arguments_and_environment(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        from dyld_cache import Cache
        system='/usr/lib/libSystem.B.dylib'
        with Cache(path) as cache:
            address={name:cache.lookup(system,name) for name in ('_environ','_NXArgc','_NXArgv','___progname')}
        result=self.cached_guest(self.load_address('x8',address['_NXArgc'])+'''ldr w9,[x8]
cmp w9,#2
b.ne fail
'''+self.load_address('x8',address['_NXArgv'])+'''ldr x9,[x8]
ldr x9,[x9,#8]
ldrb w9,[x9]
cmp w9,#'a'
b.ne fail
'''+self.load_address('x8',address['_environ'])+'''ldr x9,[x8]
ldr x10,[x9,#8]
cbnz x10,fail
ldr x9,[x9]
ldrb w9,[x9]
cmp w9,#'Q'
b.ne fail
'''+self.load_address('x8',address['___progname'])+'''ldr x9,[x8]
ldrb w10,[x9]
cmp w10,#'m'
b.ne fail
ldrb w10,[x9,#4]
cbnz w10,fail
mov x0,#42
ret
fail: mov x0,#90
ret''',arguments=['alpha'],environment={'QUESTION':'yes'})
        self.assertEqual(result['exitCode'],42)
    def test_native_accessors_read_values_set_by_real_libc_initialization(self):
        result=self.native_guest(r'''
int main(int argc,char**argv,char**envp){
    char***(*get_env)(void)=(void*)N__NSGetEnviron;char***(*get_argv)(void)=(void*)N__NSGetArgv;
    int*(*get_argc)(void)=(void*)N__NSGetArgc;const char*(*name)(void)=(void*)N_getprogname;
    void*(*header)(void)=(void*)N__NSGetMachExecuteHeader;
    if(*get_env()!=envp)return 90;
    if(*get_argv()!=argv)return 91;
    if(*get_argc()!=2||argc!=2)return 92;
    if((*get_argv())[1][0]!='a')return 93;
    if((*get_env())[0][0]!='Q')return 94;
    const char*n=name();
    if(n[0]!='m'||n[1]!='a'||n[2]!='i'||n[3]!='n'||n[4])return 95;
    if(header()!=(void*)0x100000000UL)return 96;
    return 42;
}''',['__NSGetEnviron','__NSGetArgv','__NSGetArgc','_getprogname','__NSGetMachExecuteHeader'],arguments=['alpha'],environment={'QUESTION':'yes'})
        self.assertEqual(result['exitCode'],42)
    COMMPAGE_ADDRESS='''movz x9,#0xc000
movk x9,#0xffff,lsl #16
movk x9,#0xf,lsl #32
add x9,x9,#OFFSET
'''
    def test_commpage_serves_the_quiescent_counter_and_counts_the_read(self):
        result=self.cached_guest(self.COMMPAGE_ADDRESS.replace('OFFSET','0x180')+'''ldr x0,[x9]
add x0,x0,#42
ret''')
        self.assertEqual(result['exitCode'],42)
        startup=self.cached_guest('mov x0,#42\nret')['commpageReads'].get('0x180',0) # Native libc init reads it too.
        self.assertEqual(result['commpageReads']['0x180'],startup+1)
        self.assertEqual(result['machBootstrap']['commpage']['address'],'0xfffffc000')
    def test_commpage_unknown_field_and_wrong_size_are_explicit_failures(self):
        for offset,load,message in (('0x20','ldr x0,[x9]',r'\+0x20 size=8'),('0x180','ldr w0,[x9]',r'\+0x180 size=4')):
            with self.subTest(offset=offset):
                with self.assertRaisesRegex(runtime.ExecutionBlocked,message+' is not implemented; no value was synthesized') as caught:
                    self.cached_guest(self.COMMPAGE_ADDRESS.replace('OFFSET',offset)+load+'\nret')
                self.assertEqual(caught.exception.result['status'],'blocked')
    def test_commpage_is_read_only_to_the_guest(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'WRITE_PROT') as caught:
            self.cached_guest(self.COMMPAGE_ADDRESS.replace('OFFSET','0x180')+'str xzr,[x9]\nret')
        context=caught.exception.result['blockedContext']
        self.assertEqual(int(context['registers']['x9'],16),0xfffffc180) # The stop records real state.
    def test_native_dispatch_once_runs_its_function_once_and_later_calls_skip_it(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        spec=importlib.util.spec_from_file_location('cached_execution',Path(__file__).resolve().parents[1]/'wsl/arm64-cache-experiment.py')
        cached=importlib.util.module_from_spec(spec);spec.loader.exec_module(cached)
        from arm64_mach import MachVM
        with cached.CachedExecution(path,unsigned_auth=True) as execution:
            kernel=MachVM(execution.machine,execution.pager.budget,execution.bridge.read);kernel.bootstrap(execution.cache,execution.pager)
            bridge=execution.bridge;system='/usr/lib/libSystem.B.dylib'
            code=0x530000000000;execution.machine.mem_map(code,16384)
            execution.machine.mem_write(code,struct.pack('<4I',0xf9400001,0x91000421,0xf9000001,0xd65f03c0)) # ldr x1,[x0]; add x1,x1,#1; str x1,[x0]; ret
            execution.machine.mem_protect(code,16384,5)
            token=bridge.alloc(bytes(8));calls=bridge.alloc(bytes(8))
            for _ in range(5):execution.call(system,'_dispatch_once_f',[token,calls,code])
            self.assertEqual(struct.unpack('<Q',bridge.read(calls,8))[0],1)
            self.assertNotEqual(struct.unpack('<Q',bridge.read(token,8))[0],0)
            self.assertGreaterEqual(kernel.commpage_reads.get('0x180',0),1) # The native path really used the counter.
    def test_anywhere_allocation_ignores_an_uninitialized_address_value(self):
        result=self.run_guest('''stp x29,x30,[sp,#-32]!
mov x16,#-28
svc #0x80
mov x8,#-16384
str x8,[sp,#16]
add x1,sp,#16
mov x2,#16384
mov x3,#1
mov x16,#-10
svc #0x80
cbnz x0,fail
ldr x8,[sp,#16]
mov x9,#-16384
cmp x8,x9
b.eq fail
str x8,[x8]
mov x0,#42
b done
fail: mov x0,#90
done: ldp x29,x30,[sp],#32
ret''')
        self.assertEqual(result['exitCode'],42);self.assertEqual(result['machTraps'][1]['return'],0)
    def test_native_exit_handlers_past_one_table_run_last_in_first_out(self):
        # Enough registrations to pass the first native table, so Libc must chain another.
        result=self.native_guest(r'''
static long counter,slots[100];
static void stamp(void*slot){*(long*)slot=++counter;}
int main(void){
    int(*reg)(void(*)(void*),void*,void*)=(void*)N___cxa_atexit;void(*fin)(void*)=(void*)N___cxa_finalize;
    for(int i=0;i<100;i++)if(reg(stamp,&slots[i],(void*)0x7222))return 90;
    fin((void*)0x7222);
    for(int i=0;i<100;i++)if(slots[i]!=100-i)return 91;
    if(counter!=100)return 92;
    fin((void*)0x7222); /* A second pass must not rerun anything. */
    if(counter!=100)return 93;
    return 42;
}''',['___cxa_atexit','___cxa_finalize'])
        self.assertEqual(result['exitCode'],42)
        self.assertGreater(result['guestHeap']['allocations'],0,'Native registration never chained a table through malloc')
    def run_guest(self,body):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'main.S';binary=root/'main'
            source.write_text('.text\n.globl _main\n_main:\n'+body+'\n')
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-Wl,-e,_main',str(source),'-o',str(binary)],check=True,capture_output=True)
            return runtime.run_image(binary)
    def test_allocate_zeroed_memory_write_read_and_deallocate(self):
        result=self.run_guest('''stp x29,x30,[sp,#-48]!
stp x19,x20,[sp,#16]
mov x16,#-28
svc #0x80
mov x19,x0
str xzr,[sp,#32]
mov x0,x19
add x1,sp,#32
mov x2,#123
mov x3,#1
mov x16,#-10
svc #0x80
cbnz x0,fail
ldr x20,[sp,#32]
ldr x8,[x20]
cbnz x8,fail
mov x8,#42
str x8,[x20]
ldr x9,[x20]
cmp x9,#42
b.ne fail
mov x0,x19
mov x1,x20
mov x2,#123
mov x16,#-12
svc #0x80
cbnz x0,fail
mov x0,#42
b done
fail: mov x0,#90
done:
ldp x19,x20,[sp,#16]
ldp x29,x30,[sp],#48
ret''')
        self.assertEqual(result['exitCode'],42);self.assertEqual(result['mappedMachVMBytes'],0)
        self.assertEqual([t['number'] for t in result['machTraps']],[-28,-10,-12])
    def test_oversize_vm_request_reports_resource_shortage_without_mapping(self):
        result=self.run_guest('''stp x29,x30,[sp,#-32]!
mov x16,#-28
svc #0x80
str xzr,[sp,#16]
add x1,sp,#16
mov x2,#0x100000000
mov x3,#1
mov x16,#-10
svc #0x80
cmp x0,#6
b.ne fail
ldr x8,[sp,#16]
cbnz x8,fail
mov x0,#42
b done
fail: mov x0,#90
done: ldp x29,x30,[sp],#32
ret''')
        self.assertEqual(result['exitCode'],42);self.assertEqual(result['mappedMachVMBytes'],0)
    def test_clonefileat_validates_xnu_rules_on_non_apfs_view(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        import os
        from dyld_cache import Cache
        with Cache(path) as cache:
            defines=''.join(f'#define N{name} {cache.lookup("/usr/lib/libSystem.B.dylib",name):#x}ULL\n' for name in ('_clonefileat','___error'))
        source=r'''
#define CLONEFILEAT ((int(*)(int,const char*,int,const char*,unsigned))N_clonefileat)
#define ERRNO (*((int*(*)(void))N___error)())
int main(void){
    if(CLONEFILEAT(-2,"/template.swift",-2,"/var/root/out.swift",0x10)!=-1||ERRNO!=22)return 90; /* EINVAL */
    if(CLONEFILEAT(-2,"/missing.swift",-2,"/var/root/out.swift",5)!=-1||ERRNO!=2)return 91;      /* ENOENT src */
    if(CLONEFILEAT(-2,"/template.swift",-2,"/template.swift",5)!=-1||ERRNO!=17)return 92;        /* EEXIST dst */
    if(CLONEFILEAT(-2,"/template.swift",-2,"/var/root/nope/out.swift",5)!=-1||ERRNO!=2)return 93;/* ENOENT parent */
    if(CLONEFILEAT(-2,"/template.swift",-2,"/readonly.swift",5)!=-1||ERRNO!=30)return 94;        /* EROFS */
    if(CLONEFILEAT(-2,"/template.swift",-2,"/var/root/out.swift",5)!=-1||ERRNO!=45)return 95;    /* ENOTSUP */
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as home,tempfile.TemporaryDirectory() as folder:
            (Path(view)/'template.swift').write_bytes(b'import SwiftUI\n')
            root=Path(folder);(root/'main.c').write_text(defines+source)
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector','-Wl,-e,_main',str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True,text=True)
            previous=os.environ.get('LUMENWING_WRITABLE_ROOT');os.environ['LUMENWING_WRITABLE_ROOT']=home
            try:result=runtime.run_image(root/'main',library_root=view,host_bridge=True,shared_cache=str(path),unsigned_pac=True,native_runtime=True,instructions=50000000,timeout_us=60000000,memory_mb=128,guest_heap_mb=8)
            finally:
                if previous is None:os.environ.pop('LUMENWING_WRITABLE_ROOT',None)
                else:os.environ['LUMENWING_WRITABLE_ROOT']=previous
            self.assertEqual(result['exitCode'],42)
            self.assertEqual(len([t for t in result['machTraps'] if t.get('number')==462]),6)
    def test_guarded_open_pwrite_confine_flock_and_close(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists():self.skipTest('Apple cache not provisioned')
        import os
        from dyld_cache import Cache
        with Cache(path) as cache:
            defines=''.join(f'#define N{name} {cache.lookup("/usr/lib/libSystem.B.dylib",name):#x}ULL\n' for name in (
                '_guarded_open_np','_guarded_pwrite_np','_guarded_close_np','_fcntl','_pread','_close','___error'))
        source=r'''
#define GOPEN ((int(*)(const char*,const unsigned long long*,unsigned,int,...))N_guarded_open_np)
#define GPWRITE ((long(*)(int,const unsigned long long*,const void*,unsigned long,long long))N_guarded_pwrite_np)
#define GCLOSE ((int(*)(int,const unsigned long long*))N_guarded_close_np)
#define FCNTL ((int(*)(int,int,...))N_fcntl)
#define PREAD ((long(*)(int,void*,unsigned long,long long))N_pread)
#define CLOSE ((int(*)(int))N_close)
#define ERRNO (*((int*(*)(void))N___error)())
struct flock_s { long long l_start; long long l_len; int l_pid; short l_type; short l_whence; };
int main(void){
    unsigned long long g=0x08fd4dbfade2deadULL,bad=0x1234ULL;
    if(GOPEN("/var/root/Cache.db",&g,0x1f,0x9000100,0)!=-1||ERRNO!=2)return 80;
    int fd=GOPEN("/var/root/Cache.db",&g,0x1f,0x9000302,0644);
    if(fd<3)return 81;
    if(FCNTL(fd,95,1)!=0)return 82;
    if(FCNTL(fd,96,0)!=1)return 83;
    struct flock_s fl={0,0,0,3,0};
    if(FCNTL(fd,8,&fl)!=0)return 84;
    if(CLOSE(fd)!=-1||ERRNO!=1)return 85;
    if(GPWRITE(fd,&bad,"SQLite",6,0)!=-1||ERRNO!=1)return 86;
    if(GPWRITE(fd,&g,"SQLite",6,0)!=6)return 87;
    char buf[8]={0};
    if(PREAD(fd,buf,6,0)!=6||buf[0]!='S'||buf[5]!='e')return 88;
    if(GCLOSE(fd,&g)!=0)return 89;
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as home,tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'main.c').write_text(defines+source)
            subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector','-Wl,-e,_main',str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True,text=True)
            previous=os.environ.get('LUMENWING_WRITABLE_ROOT');os.environ['LUMENWING_WRITABLE_ROOT']=home
            try:result=runtime.run_image(root/'main',library_root=view,host_bridge=True,shared_cache=str(path),unsigned_pac=True,native_runtime=True,instructions=50000000,timeout_us=60000000,memory_mb=128,guest_heap_mb=8)
            finally:
                if previous is None:os.environ.pop('LUMENWING_WRITABLE_ROOT',None)
                else:os.environ['LUMENWING_WRITABLE_ROOT']=previous
            self.assertEqual(result['exitCode'],42)
if __name__=='__main__':unittest.main(verbosity=2)
