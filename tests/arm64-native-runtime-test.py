"""Native runtime mode: Apple's libSystem and objc4 run on the virtual kernel; the Loader stands in for dyld.

Each guest is compiled C calling real cache functions by address. A passing test shows that behaviour
only; it does not show that a framework, the IDE or a Simulator works.
"""
import importlib.util,os,struct,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('experiment',ROOT/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
CACHE=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
SYSTEM='/usr/lib/libSystem.B.dylib'
BASE=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
RAW=r'''
static long sys(long n,long a,long b,long c,long d,long e,long f,int*failed){
    register long x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c,x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x16 __asm__("x16")=n;
    long carry;
    __asm__ volatile("svc #0x80\ncset %[carry],cs":[carry]"=r"(carry),"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3),"+r"(x4),"+r"(x5),"+r"(x16)::"memory","cc");
    *failed=(int)carry;return x0;
}
'''

def mark_delayed(binary,install_name):
    """Rewrite one LC_LOAD_DYLIB as the SDK's dylib_use_command, in place, using the padding after its path."""
    data=bytearray(binary.read_bytes()); count=struct.unpack_from('<I',data,16)[0]; offset=32
    for _ in range(count):
        command,size=struct.unpack_from('<II',data,offset)
        if command==0xc:
            name=struct.unpack_from('<I',data,offset+8)[0]
            path=bytes(data[offset+name:offset+size]).split(b'\0',1)[0]
            if path==install_name.encode():
                if len(path)+1+28>size: raise ValueError('No padding to spare for a dylib_use_command')
                current,compat=struct.unpack_from('<II',data,offset+16)
                struct.pack_into('<IIIII',data,offset+8,28,0x1a741800,current,compat,8)
                data[offset+28:offset+size]=path+bytes(size-28-len(path))
                binary.write_bytes(data); return
        offset+=size
    raise ValueError(f'{install_name} is not linked by {binary}')

@unittest.skipUnless(CACHE.exists(),'Apple cache not provisioned')
class NativeRuntimeTests(unittest.TestCase):
    def guest(self,source,symbols=(),view=None,links=(),memory_mb=2048,dylibs=(),delay=(),build=(),**kwargs):
        """dylibs: (install name, source, install names it links) built into the library root, dependencies first; main links those nothing else links.
        delay: install names whose link from main is rewritten as a real dylib_use_command with DYLIB_USE_DELAYED_INIT.
        build: (path, source) dylibs placed in the library root and linked by nothing, for the guest to open."""
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            def locate(name):
                return next(a for a in (cache.lookup(library,name) for library in (SYSTEM,'/usr/lib/libobjc.A.dylib')) if a is not None)
            defines=''.join(f'#define N{name} {locate(name):#x}ULL\n' for name in symbols)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'main.c').write_text(defines+source);linked=[]
            (root/'stub.S').write_text('.text\n.globl _stub_unused\n_stub_unused:\n ret\n')
            for index,name in enumerate(links):
                stub=root/f'stub{index}.dylib'
                subprocess.run([*BASE,'-dynamiclib',f'-Wl,-install_name,{name}',str(root/'stub.S'),'-o',str(stub)],check=True,capture_output=True)
                linked.append('-Wl,-needed_library,'+str(stub))
            for index,(name,text) in enumerate(build):
                source=root/f'built{index}.c'; source.write_text(defines+text); (root/name.lstrip('/')).parent.mkdir(parents=True,exist_ok=True)
                subprocess.run([*BASE,'-dynamiclib','-O1','-fno-stack-protector',f'-Wl,-install_name,{name}',str(source),'-o',str(root)+name],check=True,capture_output=True,text=True)
            for index,(name,text,needs) in enumerate(dylibs):
                source=root/f'dylib{index}.c'; source.write_text(defines+text)
                subprocess.run([*BASE,'-dynamiclib','-O1','-fno-stack-protector',f'-Wl,-install_name,{name}',*(f'-Wl,-needed_library,{root}{need}' for need in needs),str(source),'-o',str(root)+name],check=True,capture_output=True,text=True)
                if not any(name in other[2] for other in dylibs): linked.append(f'-Wl,-needed_library,{root}{name}') # main links only the top ones.
            subprocess.run([*BASE,'-O1','-fno-stack-protector','-Wl,-e,_main',*linked,str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True,text=True)
            for name in delay: mark_delayed(root/'main',name)
            return runtime.run_image(root/'main',library_root=view or root,host_bridge=True,shared_cache=str(CACHE),unsigned_pac=True,
                                     native_runtime=True,instructions=10**11,timeout_us=120000000,memory_mb=memory_mb,**kwargs)
    def test_real_libsystem_initializer_runs_first_and_main_returns(self):
        result=self.guest('int main(void){return 42;}')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['guestCallbacks'][0]['label'],SYSTEM+' initializer')
        self.assertTrue(all(call['status']=='completed' for call in result['guestCallbacks']))
        self.assertEqual(result['instructionsCounted'],False) # No per-instruction hook: counts must not be claimed.
    def test_dyld_tls_destructors_follow_pthread_and_libc_exit(self):
        result=self.guest(r'''
typedef void (*destructor)(void*);
#define REGISTER ((void(*)(destructor,void*))N__tlv_atexit)
static volatile int order;
static void destroy(void*value){
    int digit=(int)(long)value;
    order=10*order+digit;
    if(digit==2)REGISTER(destroy,(void*)3);
    if(digit==4&&order==2314)((long(*)(int,const char*,long))N_write)(1,"TLV exit\n",9);
}
static void*worker(void*unused){
    REGISTER(destroy,(void*)1);
    REGISTER(destroy,(void*)2);
    return (void*)7;
}
int main(void){
    void*thread=0,*value=0;
    REGISTER(destroy,(void*)4);
    if(((int(*)(void**,void*,void*(*)(void*),void*))N_pthread_create)(&thread,0,worker,0))return 90;
    if(((int(*)(void*,void**))N_pthread_join)(thread,&value)||value!=(void*)7||order!=231)return 91;
    ((void(*)(int))N_exit)(42);
    return 92;
}''',('__tlv_atexit','_pthread_create','_pthread_join','_write','_exit'))
        self.assertEqual(result['exitCode'],42,result.get('error'))
        self.assertEqual(result['stdout'],'TLV exit\n')
    def test_launch_mode_matches_the_actual_loader_and_cache_header(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            kind=struct.unpack('<Q',cache.read(cache.base+104,8))[0]
        expected=0x40 if kind==1 else 0
        result=self.guest('int main(void){return ((unsigned(*)(void))N__dyld_launch_mode)()=='+str(expected)+' ? 42 : 91;}',[ '__dyld_launch_mode'])
        self.assertEqual(result['exitCode'],42)
    def test_objc4_receives_its_images_exactly_once(self):
        result=self.guest('int main(void){return 42;}')
        self.assertTrue(result['nativeObjCCallbacks']['delivered'])
        mapped=[call for call in result['guestCallbacks'] if call['label'].startswith('objc map_images')]
        self.assertEqual(len(mapped),1)
        self.assertEqual(mapped[0]['status'],'completed')
    def test_native_malloc_family_works_and_is_not_the_bridged_heap(self):
        result=self.guest(r'''
int main(void){
    void*(*my_malloc)(unsigned long)=(void*)N_malloc;void(*my_free)(void*)=(void*)N_free;
    void*(*my_realloc)(void*,unsigned long)=(void*)N_realloc;unsigned long(*size)(const void*)=(void*)N_malloc_size;
    unsigned char*block=my_malloc(100);
    if(!block||size(block)<100)return 90;
    for(int i=0;i<100;i++)block[i]=(unsigned char)i;
    block=my_realloc(block,100000);
    if(!block||size(block)<100000)return 91;
    for(int i=0;i<100;i++)if(block[i]!=(unsigned char)i)return 92;
    my_free(block);
    return 42;
}''',['_malloc','_free','_realloc','_malloc_size'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['guestHeap']['allocations'],0) # All of it was Apple's allocator.
    def test_native_objc_runtime_finds_a_real_class_and_selector(self):
        result=self.guest(r'''
int main(void){
    void*(*lookup)(const char*)=(void*)N_objc_lookUpClass;const char*(*name)(void*)=(void*)N_class_getName;
    void*(*sel)(const char*)=(void*)N_sel_registerName;const char*(*selname)(void*)=(void*)N_sel_getName;
    void*cls=lookup("NSObject");
    if(!cls)return 90;
    const char*text=name(cls);
    const char*want="NSObject";
    for(int i=0;i<9;i++)if(text[i]!=want[i])return 91;
    if(lookup("NoSuchClassAnywhere"))return 92;
    void*first=sel("retain"),*second=sel("retain");
    if(!first||first!=second)return 93;
    if(selname(first)[0]!='r')return 94;
    return 42;
}''',['_objc_lookUpClass','_class_getName','_sel_registerName','_sel_getName'],links=['/usr/lib/libobjc.A.dylib'])
        self.assertEqual(result['exitCode'],42)
    def test_cached_selector_identity_matches_the_cache_table(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:expected=cache.objc_selector(b'retain')
        self.assertIsNotNone(expected)
        result=self.guest(f'''
int main(void){{
    void*(*sel)(const char*)=(void*)N_sel_registerName;
    return sel("retain")==(void*){expected:#x}ULL?42:90;
}}''',['_sel_registerName'],links=['/usr/lib/libobjc.A.dylib'])
        self.assertEqual(result['exitCode'],42) # Method lists in the cache use these exact strings.
    def test_upward_links_do_not_order_initializers(self):
        cf='/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation'
        foundation='/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation'
        from arm64_dyld import Loader
        from types import SimpleNamespace as N
        def image(name,*links):return N(path=name,sections=[],dependencies=[],info=dict(libraries=[dict(path=l,upward=u) for l,u in links]))
        low=image(cf,(foundation,True));high=image(foundation,(cf,False));high.dependencies=[low];low.dependencies=[high]
        order=Loader.bottom_up(N(images=[low,high],delayed=set()))
        self.assertEqual([i.path for i in order],[cf,foundation]) # CoreFoundation first, despite its upward link.
    def test_real_opendir_and_readdir_list_the_view(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'alpha').write_bytes(b'x');(Path(view)/'nested').mkdir()
            for index in range(60):(Path(view)/f'many-file-with-a-long-enough-name-{index:03}').write_bytes(b'')
            result=self.guest(r'''
struct entry{unsigned long ino,seek;unsigned short reclen,namlen;unsigned char type;char name[1024];};
int main(void){
    void*(*open)(const char*)=(void*)N_opendir;struct entry*(*read)(void*)=(void*)N_readdir;int(*done)(void*)=(void*)N_closedir;
    void *dir=open("/");
    if(!dir)return 90;
    int total=0,dots=0,alpha=0,nested=0;struct entry *e;
    while((e=read(dir))){
        total++;
        if(e->name[0]=='.')dots++;
        if(e->name[0]=='a'&&e->name[4]=='a'&&!e->name[5]&&e->namlen==5&&e->type==8)alpha=1;
        if(e->name[0]=='n'&&e->name[5]=='d'&&!e->name[6]&&e->type==4)nested=1;
    }
    if(dots!=2)return 91;
    if(!alpha)return 92;
    if(!nested)return 93;
    if(total<64)return 94;                          /* Crosses more than one read. */
    if(done(dir))return 95;
    return 42;
}''',['_opendir','_readdir','_closedir'],view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fstatfs_reports_the_read_only_view_without_claiming_apfs(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned char info[2168];
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    if(sys(346,fd,(long)info,0,0,0,0,&failed)||failed)return 91;
    if(*(unsigned*)(info+64)!=0x1001)return 92;       /* MNT_RDONLY|MNT_LOCAL */
    if(info[72]!='m'||info[73]!='a')return 93;
    if(!*(unsigned*)info)return 94;                   /* A real block size. */
    if(sys(346,99,(long)info,0,0,0,0,&failed)!=9||!failed)return 95;
    if(sys(345,(long)"/missing",(long)info,0,0,0,0,&failed)!=2||!failed)return 96;
    if(sys(344,fd,(long)info,1024,(long)(info+1100),0,0,&failed)!=22||!failed)return 97; /* Not a directory. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_real_approximate_time_falls_back_and_advances(self):
        result=self.guest(r'''
int main(void){
    unsigned long (*now)(void)=(void*)N_mach_approximate_time;
    unsigned long first=now();
    for(volatile int i=0;i<200000;i++);
    unsigned long second=now();
    return first&&second>first?42:90;
}''',['_mach_approximate_time'])
        self.assertEqual(result['exitCode'],42)
    def test_kern_bootargs_is_a_real_empty_string(self):
        result=self.guest(r'''
int main(void){
    int (*get)(const char*,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctlbyname;
    char value[8]={'x','x'};unsigned long size=sizeof value;
    if(get("kern.bootargs",value,&size,0,0))return 90;
    return size==1&&value[0]==0?42:91;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_madvise_keeps_contents_and_checks_its_range(self):
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    unsigned long page=0;
    if(((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)(*(unsigned*)N_mach_task_self_,&page,32768,1))return 90;
    *(volatile char*)page=7;
    if(sys(75,page,32768,7,0,0,0,&failed)||failed)return 91;             /* MADV_FREE_REUSABLE */
    if(*(volatile char*)page!=7)return 92;                               /* Contents may be kept, and are. */
    if(sys(75,page,32768,8,0,0,0,&failed)||failed)return 93;             /* MADV_FREE_REUSE */
    if(sys(75,page+1,16384,3,0,0,0,&failed)||failed)return 94;           /* xnu widens an unaligned range to whole pages. */
    if(sys(75,page+32767,1,3,0,0,0,&failed)||failed)return 96;           /* One unaligned byte at the end of the allocation. */
    if(sys(75,page+1,-1UL,3,0,0,0,&failed)!=22||!failed)return 97;       /* EINVAL: the range wraps. */
    if(sys(75,0,16384,5,0,0,0,&failed)!=22||!failed)return 98;           /* MADV_FREE at page zero is refused on arm64. */
    if(sys(75,0x10000000000000L,16384,0,0,0,0,&failed)!=12||!failed)return 95; /* ENOMEM: unmapped */
    return 42;
}''',['_mach_vm_allocate','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_dyld_is_preoptimized_objc_image_loaded_reads_the_table_and_bounds_it(self):
        result=self.guest(r'''
int main(void){
    typedef _Bool(*query)(unsigned short);
    query loaded=(query)N__dyld_is_preoptimized_objc_image_loaded;
    const unsigned *table=((const unsigned*(*)(void))N__dyld_for_objc_header_opt_rw)();
    if(!table)return 90;
    if(loaded(0xffff))return 91;                                    /* Past the count: false, as DyldAPIs.cpp. */
    int count=0;
    for(unsigned i=0;i<table[0];i++){
        unsigned long entry=*(const unsigned long*)((const char*)table+8+i*table[1]);
        if(loaded(i)!=(_Bool)(entry&1))return 92;
        count+=entry&1;
    }
    return count?42:93;                                             /* libobjc and libSystem's images are loaded. */
}''',['__dyld_is_preoptimized_objc_image_loaded','__dyld_for_objc_header_opt_rw'])
        self.assertEqual(result['exitCode'],42)
    def test_madvise_unknown_behaviour_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'madvise behaviour 6 is not implemented'):
            self.guest(RAW+r'''
int main(void){ int failed=0; unsigned long page=0; ((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)(*(unsigned*)N_mach_task_self_,&page,16384,1); sys(75,page,16384,6,0,0,0,&failed); return 42; }''',['_mach_vm_allocate','_mach_task_self_'])
    DLFCN=r'''
typedef void *(*open_t)(const char*,int);typedef void *(*sym_t)(void*,const char*);typedef char *(*err_t)(void);
static int same(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
static int has(const char*a,const char*b){for(;*a;a++){const char*x=a,*y=b;while(*y&&*x==*y){x++;y++;}if(!*y)return 1;}return 0;}
'''
    # These install names are outside libSystem's closure, so the images are absent until the guest opens them.
    NOT_LOADED='/usr/lib/libbsm.0.dylib'
    def test_cached_image_is_absent_before_dlopen(self):
        # Guards the tests below: a load at startup would make them pass without proving anything.
        result=self.guest('int main(void){return 42;}')
        self.assertNotIn(self.NOT_LOADED,result['libraries'])
    def test_dlopen_loads_a_cached_image_and_dlsym_finds_its_real_function(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;err_t err=(err_t)N_dlerror;
    void *h=open("/usr/lib/libbsm.0.dylib",5);
    if(!h)return 90;
    if(open("/usr/lib/libbsm.0.dylib",1)!=h)return 91;          /* One image, one handle. */
    unsigned (*audit_token_to_pid)(unsigned*)=sym(h,"audit_token_to_pid");
    if(!audit_token_to_pid)return 92;
    /* Real Apple code: the pid is word 5 of an audit token. A 32-byte struct is passed by reference on arm64. */
    unsigned token[8]={0,0,0,0,0,1234,0,0};
    if(audit_token_to_pid(token)!=1234)return 93;
    if(sym(h,"no_such_symbol_anywhere"))return 94;
    const char *e=err();
    if(!e||!has(e,"no_such_symbol_anywhere")||!has(e,"symbol not found"))return 95;
    if(err())return 96;                                         /* dlerror clears. */
    return 42;
}''',['_dlopen','_dlsym','_dlerror'])
        self.assertEqual(result['exitCode'],42)
        self.assertIn(self.NOT_LOADED,result['libraries'])
    def test_dlopen_from_acts_for_the_image_at_the_given_address(self):
        # @loader_path resolves against the image holding the address, not the immediate caller: here libBelow, in a subfolder.
        result=self.guest(self.DLFCN+r'''
int main(void){
    void *(*from)(const char*,int,void*)=(void*)N_dlopen_from;sym_t sym=(sym_t)N_dlsym;open_t open=(open_t)N_dlopen;
    void *h=open("/sub/libBelow.dylib",1);
    if(!h)return 90;
    void *value=sym(h,"below_value");
    if(!value)return 91;
    if(from("@loader_path/libSibling.dylib",1,(void*)main))return 92;     /* Beside main: there is none. */
    void *found=from("@loader_path/libSibling.dylib",1,value);            /* Beside libBelow: there is. */
    if(!found)return 93;
    if(!sym(found,"sibling_value"))return 94;
    return 42;
}''',['_dlopen','_dlopen_from','_dlsym'],build=[('/sub/libBelow.dylib',self.COUNTER%'below_value'),('/sub/libSibling.dylib',self.COUNTER%'sibling_value')])
        self.assertEqual(result['exitCode'],42)
    def test_dlopen_of_a_missing_library_is_null_with_dyld_format_and_is_traced(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;err_t err=(err_t)N_dlerror;
    if(open("/usr/lib/libNoSuchLibraryHere.dylib",1))return 90;
    const char *e=err();
    if(!e||!has(e,"dlopen(/usr/lib/libNoSuchLibraryHere.dylib, 0x0001)"))return 91;
    return 42;
}''',['_dlopen','_dlerror'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([item['path'] for item in result['failedDlopens']],['/usr/lib/libNoSuchLibraryHere.dylib'])
    def test_dlopen_of_a_leaf_name_searches_the_fallback_paths(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;err_t err=(err_t)N_dlerror;
    void *found=open("libSystem.B.dylib",1);
    if(!found||!sym(found,"malloc"))return 90;
    if(open("libNoSuchLibraryHere.dylib",1))return 91;
    const char *e=err();
    if(!e||!has(e,"dlopen(libNoSuchLibraryHere.dylib, 0x0001)"))return 92;
    return 42;
}''',['_dlopen','_dlsym','_dlerror'])
        self.assertEqual(result['exitCode'],42,result.get('error'))
        self.assertEqual([item['path'] for item in result['failedDlopens']],['libNoSuchLibraryHere.dylib'])
    def test_dlopen_noload_and_null_path(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    if(open("/usr/lib/libbsm.0.dylib",0x11))return 90;          /* NOLOAD: not loaded yet. */
    void *h=open("/usr/lib/libbsm.0.dylib",1);
    if(!h)return 91;
    if(open("/usr/lib/libbsm.0.dylib",0x11)!=h)return 92;       /* NOLOAD: loaded now. */
    if(open((const char*)0,1)!=(void*)-2)return 93;             /* RTLD_DEFAULT. */
    if(open((const char*)0,0x101)!=(void*)-5)return 94;         /* RTLD_FIRST gives RTLD_MAIN_ONLY. */
    return 42;
}''',['_dlopen','_dlsym'])
        self.assertEqual(result['exitCode'],42)
    def test_a_live_run_pauses_at_a_stop_and_carries_on_after_the_fix(self):
        # A real guest makes a syscall nobody implements: the run pauses, the kernel gains it, and the same guest finishes with what it answered.
        import arm64_ipc,arm64_threads,json,threading,time
        real=arm64_threads.ThreadedMachVM.bsd_trap;known=arm64_ipc.IPCKernel.BSD_SYSCALLS;log=[]
        with tempfile.TemporaryDirectory() as folder:
            def developer():
                stop=os.path.join(folder,'stop.json')
                for _ in range(600):
                    if os.path.exists(stop):break
                    time.sleep(0.1)
                report=json.load(open(stop));log.append(report)
                arm64_ipc.IPCKernel.BSD_SYSCALLS=known|{55}
                def fixed(self,number,pc):
                    if number==55:self.bsd_finish(pc,7,False);return
                    return real(self,number,pc)
                arm64_threads.ThreadedMachVM.bsd_trap=fixed
                open(os.path.join(folder,'go'),'w').close()
            helper=threading.Thread(target=developer);helper.start();os.environ['LUMENWING_LIVE_DIR']=folder
            try:
                result=self.guest(RAW+r'''
int main(void){int failed=0;long value=sys(55,0,0,0,0,0,0,&failed);return !failed&&value==7?42:90;}''')
            finally:
                del os.environ['LUMENWING_LIVE_DIR'];arm64_ipc.IPCKernel.BSD_SYSCALLS=known;arm64_threads.ThreadedMachVM.bsd_trap=real;helper.join()
        self.assertEqual(result['exitCode'],42)
        self.assertIn('Unsupported Darwin syscall 55',log[0]['error'])
        self.assertTrue(log[0]['blockedContext']['frames'] is not None)
        self.assertEqual(len(result['liveReloads']),1)                 # The trace says this run was changed while running.
    def test_a_cf_object_signed_before_a_live_patch_still_passes_real_cf_afterwards(self):
        # Real CF signs an object's header with pacga, which arm64_pac computes with a per-run key. r30 and r31 trapped in CF after a patch regenerated that key.
        import arm64_live,threading,time,types
        sessions=[];start=arm64_live.LiveSession.__init__
        def recording(session,*args,**kwargs):
            start(session,*args,**kwargs);sessions.append(session)
        arm64_live.LiveSession.__init__=recording
        with tempfile.TemporaryDirectory() as folder:
            def developer():
                stop=os.path.join(folder,'stop.json')
                for _ in range(600):
                    if os.path.exists(stop):break
                    time.sleep(0.1)
                kernel=sessions[0].kernel;real=kernel.bsd_trap # On the instance: a patch re-runs the kernel's modules, as it must, and instance attributes survive.
                kernel.BSD_SYSCALLS=kernel.BSD_SYSCALLS|{55}
                def fixed(number,pc):
                    if number==55:kernel.bsd_finish(pc,7,False);return
                    return real(number,pc)
                kernel.bsd_trap=fixed
                open(os.path.join(folder,'go'),'w').close()
            helper=threading.Thread(target=developer);helper.start();os.environ['LUMENWING_LIVE_DIR']=folder
            try:
                result=self.guest(RAW+r'''
typedef void* obj;
#define SYM(name) ((void*(*)(void*,const char*))N_dlsym)(cf,name)
int main(void){
    int failed=0;
    void*cf=((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",1);
    if(!cf)return 90;
    obj text=((obj(*)(void*,const char*,unsigned))SYM("CFStringCreateWithCString"))(0,"signed before the patch",0x08000100);
    if(!text)return 91;
    if(sys(55,0,0,0,0,0,0,&failed)!=7||failed)return 92;       /* The run pauses and patches here. */
    ((obj(*)(obj))SYM("CFRetain"))(text);                       /* Real CF checks the header it signed before. */
    if(((long(*)(obj))SYM("CFStringGetLength"))(text)!=23)return 93;
    ((void(*)(obj))SYM("CFRelease"))(text);
    ((void(*)(obj))SYM("CFRelease"))(text);
    return 42;
}''',['_dlopen','_dlsym'])
            finally:
                del os.environ['LUMENWING_LIVE_DIR'];arm64_live.LiveSession.__init__=start;helper.join()
        self.assertEqual(result['exitCode'],42)
        self.assertTrue(result['liveReloads'][0]['changed'])            # Modules really were run again, which is what regenerated the key.
    def test_a_live_patch_keeps_live_objects_and_their_class(self):
        import arm64_live,importlib.util,sys as system
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'patched_example.py'
            path.write_text("import contextvars\nVAR=contextvars.ContextVar('v',default=None)\nSENTINEL=object()\nTABLE={}\nLIMIT=1\nclass Base:\n    state={}\n    def who(self):return 'base'\nclass Child(Base):\n    def who(self):return 'child of '+super().who()\n    def size(self):return LIMIT\ndef helper():return 'old'\n")
            spec=importlib.util.spec_from_file_location('patched_example',path);module=importlib.util.module_from_spec(spec);system.modules['patched_example']=module;spec.loader.exec_module(module)
            live=module.Child();old_child=module.Child;module.Base.state['kept']=1
            token=module.VAR.set(1);sentinel=module.SENTINEL;module.TABLE['kept']=1
            path.write_text("import contextvars\nVAR=contextvars.ContextVar('v',default=None)\nSENTINEL=object()\nTABLE={}\nLIMIT=2\nclass Base:\n    state={}\n    def who(self):return 'new base'\nclass Child(Base):\n    def who(self):return 'new child of '+super().who()\n    def size(self):return LIMIT\n    def added(self):return 'added'\ndef helper():return 'new'\n")
            arm64_live.patch_module(module);del system.modules['patched_example']
        self.assertIs(module.Child,old_child)                          # The class stays, so isinstance on live objects holds.
        self.assertIsInstance(live,module.Child)
        self.assertEqual(live.who(),'new child of new base')           # Its methods are new, zero-argument super() included.
        self.assertEqual((live.size(),live.added(),module.helper()),(2,'added','new'))
        self.assertEqual(module.Base.state,{'kept':1})                 # Class-level live state survives.
        module.VAR.reset(token)                                        # r28 lost its trace here: a token must still match its ContextVar after a patch.
        self.assertIs(module.SENTINEL,sentinel)                        # Module-level identity survives too: arm64_ipc.BLOCKED is compared by identity.
        self.assertEqual(module.TABLE,{'kept':1})
    def test_a_live_patch_keeps_every_value_of_a_module_nobody_edited(self):
        import arm64_live,importlib.util,sys as system
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'unedited_example.py'
            path.write_text("import os\nKEY=os.urandom(16)\nNUMBER=len(KEY)\nclass Child:\n    def key(self):return KEY\n")
            spec=importlib.util.spec_from_file_location('unedited_example',path);module=importlib.util.module_from_spec(spec);system.modules['unedited_example']=module;spec.loader.exec_module(module)
            key=module.KEY;live=module.Child()
            arm64_live.patch_module(module,edited=False)
            self.assertEqual(module.KEY,key)                           # A random constant stays, and the running method sees it.
            self.assertEqual(live.key(),key)
            path.write_text("LIMIT=2\nclass Child:\n    def key(self):return LIMIT\n")
            arm64_live.patch_module(module,edited=True);del system.modules['unedited_example']
        self.assertEqual(live.key(),2)                                 # An edited module's constants do take effect.
    def test_a_live_run_does_not_retry_a_mach_message_or_catch_a_limit(self):
        import arm64_live
        with tempfile.TemporaryDirectory() as folder:
            session=arm64_live.LiveSession(folder,dict,{})
            def limit():raise ValueError('Wall-clock limit of 5 s reached in x; this is a measurement limit, not a guest failure')
            with self.assertRaisesRegex(ValueError,'measurement limit'):session.run(limit)
            self.assertFalse(os.path.exists(os.path.join(folder,'stop.json')))
        import arm64_runner
        class Machine:
            def emu_stop(self):pass
        runner=arm64_runner.Runner(Machine(),None)
        runner.defer(lambda:None);self.assertFalse(runner.retry_safe)  # Default, which is what a Mach trap gets.
        runner.defer(lambda:None,retry_safe=True);self.assertTrue(runner.retry_safe)
    def test_runtime_library_version_reads_loaded_images_as_dyld_does(self):
        # Real AppKit asks this for a library it wants to recognize. dyld's nameMatch: the leaf exactly, or lib<name>.<anything>.dylib.
        result=self.guest(r'''
#define RUNTIME ((int(*)(const char*))N_NSVersionOfRunTimeLibrary)
#define LINK ((int(*)(const char*))N_NSVersionOfLinkTimeLibrary)
int main(void){
    if(RUNTIME("libQtGuiUnigine_x64.4.dylib")!=-1)return 90;
    int system=RUNTIME("System");                                 /* lib<name>.B.dylib */
    if(system<=0)return 91;
    if(RUNTIME("libSystem.B.dylib")!=system)return 92;            /* The leaf exactly. */
    if(RUNTIME("Syste")!=-1)return 93;                            /* A prefix alone: the next character must be a dot. */
    if(RUNTIME("libSystem")!=-1)return 94;
    if(RUNTIME("objc.A")<=0)return 95;                            /* lib<name>.dylib needs the dot after the name too: objc.A is libobjc.A. */
    if(RUNTIME("AppKit")!=-1)return 96;                           /* In the cache, not loaded here. */
    if(!((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/AppKit.framework/AppKit",1))return 97;
    if(RUNTIME("AppKit")<=0)return 98;                            /* Now it is. */
    if(LINK("NoSuchLibrary")!=-1)return 99;
    return 42;
}''',['_NSVersionOfRunTimeLibrary','_NSVersionOfLinkTimeLibrary','_dlopen'])
        self.assertEqual(result['exitCode'],42)
    def test_real_fsevents_keeps_its_watched_paths_with_the_real_firmlinks_file(self):
        # Real Xcode: FSEventStreamCreate, then CFArrayGetCount(FSEventStreamCopyPathsBeingWatched(stream)). That copy must not be NULL on a Mac.
        firmlinks=Path('/root/macrun-tools/os-files-27.2/usr/share/firmlinks')
        if not firmlinks.exists():self.skipTest('The real firmlinks file is not provisioned')
        for present,expected in ((True,42),(False,93)): # Without the file real FSEvents loses the paths: that is what stopped real Xcode.
          with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir()
            if present:(Path(view)/'usr'/'share').mkdir(parents=True);(Path(view)/'usr'/'share'/'firmlinks').write_bytes(firmlinks.read_bytes())
            result=self.guest(r'''
typedef void* obj;
#define SYM(handle,name) ((void*(*)(void*,const char*))N_dlsym)(handle,name)
static void callback(void*a,void*b,unsigned long c,void*d,void*e,void*f){}
int main(void){
    void*cf=((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",1);
    void*cs=((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/CoreServices.framework/CoreServices",1);
    if(!cf||!cs)return 90;
    obj text=((obj(*)(void*,const char*,unsigned))SYM(cf,"CFStringCreateWithCString"))(0,"/folder",0x08000100);
    obj items[1]={text};
    obj paths=((obj(*)(void*,const void**,long,const void*))SYM(cf,"CFArrayCreate"))(0,(const void**)items,1,SYM(cf,"kCFTypeArrayCallBacks"));
    if(!paths)return 91;
    obj stream=((obj(*)(void*,void*,void*,obj,unsigned long,double,unsigned))SYM(cs,"FSEventStreamCreate"))(0,callback,0,paths,~0UL,1.0,7);
    if(!stream)return 92;
    obj copied=((obj(*)(obj))SYM(cs,"FSEventStreamCopyPathsBeingWatched"))(stream);
    if(!copied)return 93;
    return ((long(*)(obj))SYM(cf,"CFArrayGetCount"))(copied)==1?42:94;
}''',['_dlopen','_dlsym'],view=view)
            self.assertEqual(result['exitCode'],expected,(present,result.get('stderr')))
    def test_real_nsbundle_finds_a_resource_in_a_real_plugin_shaped_bundle(self):
        # Real DevToolsCore: [bundle pathForResource:ofType:] through real Foundation and CoreFoundation, whose objects carry a signed header real CF checks.
        with tempfile.TemporaryDirectory() as view:
            contents=Path(view)/'Plug.ideplugin'/'Contents';(contents/'Resources').mkdir(parents=True)
            (contents/'Info.plist').write_text('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.plug</string><key>CFBundlePackageType</key><string>BNDL</string></dict></plist>')
            (contents/'Resources'/'Thing.xcspec').write_text('x')
            result=self.guest(r'''
typedef void* obj;
#define SYM(handle,name) ((void*(*)(void*,const char*))N_dlsym)(handle,name)
#define MSG0 ((obj(*)(obj,void*))N_objc_msgSend)
#define MSG1 ((obj(*)(obj,void*,obj))N_objc_msgSend)
#define MSG2 ((obj(*)(obj,void*,obj,obj))N_objc_msgSend)
#define REG(n) ((void*(*)(const char*))N_sel_registerName)(n)
int main(void){
    void*cf=((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",1);
    void*foundation=((void*(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/Foundation.framework/Foundation",1);
    if(!cf||!foundation)return 90;
    obj(*text)(void*,const char*,unsigned)=SYM(cf,"CFStringCreateWithCString");
    obj path=text(0,"/Plug.ideplugin",0x08000100),name=text(0,"Thing",0x08000100),type=text(0,"xcspec",0x08000100);
    obj pool=MSG0(MSG0(((obj(*)(const char*))N_objc_getClass)("NSAutoreleasePool"),REG("alloc")),REG("init"));
    obj bundle=MSG1(((obj(*)(const char*))N_objc_getClass)("NSBundle"),REG("bundleWithPath:"),path);
    if(!bundle)return 91;
    obj found=MSG2(bundle,REG("pathForResource:ofType:"),name,type);
    if(!found)return 92;
    return pool?42:93;
}''',['_dlopen','_dlsym','_objc_msgSend','_sel_registerName','_objc_getClass'],view=view)
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
    def test_dlopen_image_header_follows_dyld_and_real_objc_enumerates(self):
        # dyld DyldAPIs.cpp:181, then real objc_enumerateClasses given a Mach header, as real Foundation does for a loaded plugin (objc4 accepts it itself).
        result=self.guest(r'''
struct info {const char*path;void*base;const char*name;void*address;};
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,void*,_Bool*);void*descriptor;} block_t;
static volatile int count;
static void seen(block_t*self,void*cls,_Bool*stop){count++;}
static block_t each={0,0x50000000,0,seen,0};
#define HEADER ((void*(*)(void*))N__dyld_get_dlopen_image_header)
int main(void){
    struct info i={0};
    void *handle=((void*(*)(const char*,int))N_dlopen)("/usr/lib/libbsm.0.dylib",1);
    void *first=((void*(*)(const char*,int))N_dlopen)("/usr/lib/libbsm.0.dylib",0x101);
    if(!handle||!first)return 90;
    void *inside=((void*(*)(void*,const char*))N_dlsym)(handle,"au_open");
    if(!inside||!((int(*)(void*,struct info*))N_dladdr)(inside,&i))return 91;
    if(HEADER(handle)!=i.base||HEADER(first)!=i.base)return 92;           /* A handle, with or without RTLD_FIRST. */
    void *main_header=((void*(*)(void))N__dyld_get_prog_image_header)();
    if(HEADER((void*)-5L)!=main_header)return 93;                         /* RTLD_MAIN_ONLY */
    if(HEADER((void*)-3L)!=main_header)return 94;                         /* RTLD_SELF, called from main's image. */
    if(HEADER(i.base))return 95;                                          /* A Mach header is not a handle. */
    if(HEADER(0))return 96;
    if(!((int(*)(void*,struct info*))N_dladdr)((void*)N_objc_getClass,&i))return 97;
    ((void(*)(const void*,const char*,void*,void*,block_t*))N_objc_enumerateClasses)(i.base,0,0,0,&each);
    return count>0?42:98;                                                 /* Real objc found libobjc's own classes from its header. */
}''',['_dlopen','_dlsym','_dladdr','__dyld_get_dlopen_image_header','__dyld_get_prog_image_header','_objc_enumerateClasses','_objc_getClass'])
        self.assertEqual(result['exitCode'],42)
    def test_dlclose_follows_dyld(self):
        result=self.guest(r'''
#define CLOSE ((int(*)(void*))N_dlclose)
int main(void){
    void*handle=((void*(*)(const char*,int))N_dlopen)("/usr/lib/libbsm.0.dylib",1);
    void*first=((void*(*)(const char*,int))N_dlopen)("/usr/lib/libbsm.0.dylib",0x101);
    if(!handle||!first)return 90;
    if(CLOSE(first)||CLOSE(handle))return 91;                    /* With and without the RTLD_FIRST bit, as real Xcode closes one. */
    if(CLOSE((void*)-2L)||CLOSE((void*)-5L))return 92;           /* RTLD_DEFAULT and RTLD_MAIN_ONLY are silently accepted. */
    if(CLOSE((void*)0x1234)!=-1)return 93;
    if(!((const char*(*)(void))N_dlerror)())return 94;           /* The reason is left for dlerror. */
    if(CLOSE(0)!=-1)return 95;
    return 42;
}''',['_dlopen','_dlclose','_dlerror'])
        self.assertEqual(result['exitCode'],42)
    def test_a_plugin_in_the_app_bundle_opens_by_its_absolute_path(self):
        # Real CFBundle loads Xcode's plugins by full path. The bundle is at its own absolute path, not under a library root: the view here is another folder.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'marker').write_bytes(b'x')
            result=self.guest(r'''
#define OPEN ((void*(*)(const char*,int))N_dlopen)
#define PRE ((_Bool(*)(const char*))N_dlopen_preflight)
static char path[1024],other[1024];
static char *ends(char*s,const char*tail){char*at=s;while(*at)at++;while(at>s&&at[-1]!='/')at--;while((*at++=*tail++));return s;}
int main(void){
    unsigned size=sizeof path;
    if(((int(*)(char*,unsigned*))N__NSGetExecutablePath)(path,&size))return 90;
    for(unsigned i=0;(other[i]=path[i]);i++);
    ends(path,"plugin.dylib");
    if(!PRE(path))return 91;                                     /* A real Mach-O with a compatible slice; nothing loaded. */
    if(!PRE("/usr/lib/libSystem.B.dylib"))return 92;             /* In the cache. */
    void*handle=OPEN(path,0x109);                                /* RTLD_FIRST|RTLD_GLOBAL|RTLD_LAZY, as real CFBundle opens. */
    if(!handle)return 93;
    int(*value)(void)=((void*(*)(void*,const char*))N_dlsym)(handle,"plugin_value");
    if(!value||value()!=7)return 94;
    ends(other,"plugin.missing");
    if(PRE(other))return 95;
    if(!((const char*(*)(void))N_dlerror)())return 96;           /* The reason is left for dlerror, as dyld does. */
    if(OPEN(other,1))return 97;
    if(PRE("/etc/hostname"))return 98;                           /* A host path outside the view stays out. */
    return 42;
}''',['_dlopen','_dlsym','_dlerror','_dlopen_preflight','__NSGetExecutablePath'],view=view,build=[('/plugin.dylib','int plugin_value(void){return 7;}')])
            self.assertEqual(result['exitCode'],42)
    def test_dlopen_preflight_refuses_a_file_that_is_not_a_library(self):
        result=self.guest(r'''
static char path[1024];
int main(void){
    unsigned size=sizeof path;
    if(((int(*)(char*,unsigned*))N__NSGetExecutablePath)(path,&size))return 90;
    char*at=path;while(*at)at++;while(at>path&&at[-1]!='/')at--;const char*tail="main.c";while((*at++=*tail++));
    if(((_Bool(*)(const char*))N_dlopen_preflight)(path))return 91;
    return ((const char*(*)(void))N_dlerror)()?42:92;
}''',['_dlerror','_dlopen_preflight','__NSGetExecutablePath'])
        self.assertEqual(result['exitCode'],42)
    def test_dlopen_mode_naming_neither_lazy_nor_now_is_a_lazy_open(self):
        # dyld APIs::dlopen_from tests single bits and rejects nothing. Real vImage passes mode 0.
        result=self.guest(r'''
int main(void){
    void *(*open)(const char*,int)=(void*)N_dlopen;void*(*sym)(void*,const char*)=(void*)N_dlsym;
    void *global=open("/usr/lib/libobjc.A.dylib",0),*local=open("/usr/lib/libbsm.0.dylib",4);
    if(!global||!local)return 90;
    if(!sym(global,"objc_getClass"))return 91;
    return 42;
}''',['_dlopen','_dlsym'])
        self.assertEqual(result['exitCode'],42)
    def test_dlopen_stops_by_name_on_an_unknown_mode_bit(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'Unsupported dlopen mode 0x201'):
            self.guest(r'''
int main(void){ void *(*open)(const char*,int)=(void*)N_dlopen; return open("/usr/lib/libobjc.A.dylib",0x201)?42:90; }''',['_dlopen'])
    def test_dlsym_handle_searches_dependents_but_first_only_does_not(self):
        # malloc lives in a dependent of libbsm, which re-exports nothing: dlsymSelf finds it, RTLD_FIRST (staticLink) does not.
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    void *h=open("/usr/lib/libbsm.0.dylib",1),*first=open("/usr/lib/libbsm.0.dylib",0x101);
    if(!h||!first||first==h)return 90;
    if(sym(h,"malloc")!=(void*)N_malloc)return 91;
    if(sym(first,"malloc"))return 92;
    if(!sym(first,"audit_token_to_pid"))return 93;
    return 42;
}''',['_dlopen','_dlsym','_malloc'])
        self.assertEqual(result['exitCode'],42)
    def test_dlsym_magic_handles(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    if(sym((void*)-2,"malloc")!=(void*)N_malloc)return 90;     /* RTLD_DEFAULT. */
    if(sym((void*)-3,"malloc")!=(void*)N_malloc)return 91;     /* RTLD_SELF: main links libSystem here. */
    if(sym((void*)-5,"malloc"))return 92;                      /* RTLD_MAIN_ONLY: main does not export it. */
    if(sym((void*)-2,"audit_token_to_pid"))return 93;          /* Not loaded yet. */
    if(!open("/usr/lib/libbsm.0.dylib",1))return 94;
    if(!sym((void*)-2,"audit_token_to_pid"))return 95;         /* Global open: now visible. */
    return 42;
}''',['_dlopen','_dlsym','_malloc'],links=[SYSTEM])
        self.assertEqual(result['exitCode'],42)
    def test_rtld_local_hides_from_default_search_until_a_global_open(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    void *h=open("/usr/lib/libbsm.0.dylib",5);
    if(!h)return 90;
    if(sym((void*)-2,"audit_token_to_pid"))return 91;          /* LOCAL: hidden from flat search. */
    if(!sym(h,"audit_token_to_pid"))return 92;                 /* Its handle still works. */
    if(open("/usr/lib/libbsm.0.dylib",1)!=h)return 93;
    if(!sym((void*)-2,"audit_token_to_pid"))return 94;         /* dyld unhides on a non-LOCAL open. */
    return 42;
}''',['_dlopen','_dlsym'])
        self.assertEqual(result['exitCode'],42)
    # volatile: otherwise LLVM's GlobalOpt evaluates this constructor at compile time and removes it, proving nothing.
    COUNTER=r'''
static volatile int runs;
__attribute__((constructor)) static void count(void){runs++;}
int %s(void){return runs;}
'''
    def test_load_commands_decode_real_dylib_use_flags(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            def edge(owner,leaf): return next(r for r in cache.image(owner).info['libraries'] if r['path'].endswith(leaf))
            cmark=edge('/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation','libcmark-gfm.dylib')
            self.assertEqual((cmark['delay'],cmark['upward'],cmark['weak'],cmark['reexport']),(True,False,False,False)) # flags 8
            services=edge('/System/Library/Frameworks/Security.framework/Versions/A/Security','CoreServices')
            self.assertEqual((services['delay'],services['upward'],services['weak'],services['reexport']),(False,True,True,False)) # flags 5
    def test_a_delay_only_image_is_unseen_until_dlopen_activates_it(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;unsigned(*count)(void)=(void*)N__dyld_image_count;
    unsigned before=count();
    if(sym((void*)-2,"delayed_value")||sym((void*)-2,"below_value"))return 90;   /* Absent from flat search. */
    if(open("/libDelayed.dylib",0x11))return 91;                                 /* NOLOAD does not see or activate it. */
    void *h=open("/libDelayed.dylib",1);
    if(!h)return 92;
    int(*delayed)(void)=sym(h,"delayed_value"),(*below)(void)=sym(h,"below_value");
    if(!delayed||!below)return 93;
    if(delayed()!=1||below()!=1)return 94;                                       /* Initializers ran, once, inside dlopen. */
    if(count()!=before+2)return 95;                                              /* It and its strong dependency are now listed. */
    if(!sym((void*)-2,"delayed_value"))return 96;
    if(open("/libDelayed.dylib",0x11)!=h)return 97;
    return 42;
}''',['_dlopen','_dlsym','__dyld_image_count'],
            dylibs=[('/libBelow.dylib',self.COUNTER%'below_value',[]),('/libDelayed.dylib',self.COUNTER%'delayed_value',['/libBelow.dylib'])],delay=['/libDelayed.dylib'])
        self.assertEqual(result['exitCode'],42)
    def test_a_launch_runs_normal_links_but_leaves_a_delay_only_link_delayed(self):
        # libBoth is linked normally and libDelayed only with the delay flag.
        result=self.guest(self.DLFCN+r'''
int main(void){
    sym_t sym=(sym_t)N_dlsym;
    int(*both)(void)=sym((void*)-2,"both_value");
    if(!both)return 90;
    if(both()!=1)return 91;                                                      /* Reached strongly, so it ran before main. */
    if(sym((void*)-2,"delayed_value"))return 92;                                 /* The delay-only one did not. */
    return 42;
}''',['_dlsym'],dylibs=[('/libBoth.dylib',self.COUNTER%'both_value',[]),('/libDelayed.dylib',self.COUNTER%'delayed_value',[])],delay=['/libDelayed.dylib'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['delayedLibraries'],[str(Path(next(p for p in result['libraries'] if p.endswith('libDelayed.dylib'))))])
    def test_dlopen_runs_an_already_loaded_images_pending_initializers_before_returning(self):
        # Both are linked by main, so both are scheduled at launch, with libOuter's first. libOuter's constructor opens libInner.
        outer=self.DLFCN+r'''
static int saw=-1;
__attribute__((constructor)) static void opens(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    void *h=open("/libInner.dylib",1);
    int(*inner)(void)=h?sym(h,"inner_value"):0;
    saw=inner?inner():-2;
}
int outer_saw(void){return saw;}
'''
        result=self.guest(self.DLFCN+r'''
int main(void){
    sym_t sym=(sym_t)N_dlsym;
    int(*saw)(void)=sym((void*)-2,"outer_saw"),(*inner)(void)=sym((void*)-2,"inner_value");
    if(!saw||!inner)return 90;
    if(saw()!=1)return 91;      /* The nested dlopen ran libInner's constructor before returning. */
    if(inner()!=1)return 92;    /* And the launch sequence did not run it again. */
    return 42;
}''',['_dlopen','_dlsym'],dylibs=[('/libOuter.dylib',outer,[]),('/libInner.dylib',self.COUNTER%'inner_value',[])])
        self.assertEqual(result['exitCode'],42)
        labels=[call['label'] for call in result['guestCallbacks']]
        self.assertEqual(sum('libInner' in label for label in labels),1)
        self.assertLess(next(i for i,l in enumerate(labels) if 'libOuter' in l),next(i for i,l in enumerate(labels) if 'libInner' in l))
    def test_dlsym_runs_a_real_export_resolver_and_returns_its_answer(self):
        result=self.guest(self.DLFCN+r'''
int main(void){
    sym_t sym=(sym_t)N_dlsym;
    unsigned long first=(unsigned long)sym((void*)-2,"os_apt_msg_async_task_waiting_on_4swift");
    if(!first)return 90;
    if(first>>32==0x60)return 91;    /* A bridge thunk, not the resolver's answer. */
    if((unsigned long)sym((void*)-2,"os_apt_msg_async_task_waiting_on_4swift")!=first)return 92;
    return 42;
}''',['_dlsym'])
        self.assertEqual(result['exitCode'],42)
        self.assertTrue(any('export resolver' in call['label'] for call in result['guestCallbacks']))
    LOOP=r'''
int main(void){
    volatile unsigned long total=0;
    for(unsigned long i=0;i<200000;i++)total+=i;
    return total==19999900000UL?42:90;
}'''
    def test_block_counting_measures_a_loop_of_known_length(self):
        counted=self.guest(self.LOOP,count_blocks=True)
        self.assertEqual(counted['exitCode'],42)
        self.assertEqual(counted['instructionsCounted'],'executed translation blocks')
        # The loop body is at least 5 instructions at -O1 (load, add, store, compare, branch) and well under 20.
        startup=self.guest('int main(void){return 42;}',count_blocks=True)['instructions']
        self.assertGreater(startup,0)
        self.assertGreater(counted['instructions'],startup+200000*5)
        self.assertLess(counted['instructions'],startup*1.2+200000*20)
    def test_the_native_default_without_an_instruction_limit_changes_no_result(self):
        limited=self.guest(self.LOOP,count_blocks=True,instruction_limit=True)
        free=self.guest(self.LOOP,count_blocks=True)
        self.assertEqual((limited['exitCode'],free['exitCode']),(42,42))
        self.assertLess(abs(limited['instructions']-free['instructions']),limited['instructions']*0.02)
    def lazy_entry(self,owner,target):
        """(owner header, flag address, slot address, the export the first slot must hold), read from the real cache."""
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            address=cache.images[owner];count,size=struct.unpack('<II',cache.read(address+16,8))
            commands=cache.read(address+32,size);offset=0;image=cache.image(owner)
            for _ in range(count):
                command,length=struct.unpack_from('<II',commands,offset)
                if command==0x3a:
                    dataoff,datasize=struct.unpack_from('<II',commands,offset+8)
                    vm,span,fileoff,filesize,prot=next(s for s in image.segments if s[2]<=dataoff and dataoff+datasize<=s[2]+s[3])
                    blob=cache.read(vm+dataoff-fileoff,datasize)
                    path,flag,flags,fmt,chain,symbols,table=struct.unpack_from('<IIHHIII',blob)
                    if blob[path:].split(b'\0',1)[0].decode()==target:
                        first=blob[struct.unpack_from('<I',blob,table)[0]:].split(b'\0',1)[0].decode()
                        return address,address+flag,address+chain,cache.resolve(target,first)[1]['address'],flags
                offset+=length
        raise AssertionError(f'{owner} has no lazy entry for {target}')
    def test_lazy_load_opens_the_dependency_and_sets_the_flag_of_a_real_prebound_entry(self):
        # Apple's data: libSystem's closure holds libobjc, whose lazy entry names libswiftCore, which nothing here has loaded.
        target='/usr/lib/swift/libswiftCore.dylib'
        header,flag,slot,export,flags=self.lazy_entry('/usr/lib/libobjc.A.dylib',target)
        self.assertTrue(flags&2)
        self.assertNotIn(target,self.guest('int main(void){return 42;}')['libraries'])
        result=self.guest(self.DLFCN+rf'''
int main(void){{
    void(*lazy)(unsigned*,const void*)=(void*)N__dyld_lazy_load;sym_t sym=(sym_t)N_dlsym;
    volatile unsigned *flag=(unsigned*){flag:#x}ULL;
    if(*flag)return 90;
    lazy((unsigned*)flag,(const void*){header:#x}ULL);
    if(*flag!=1)return 91;
    if(*(unsigned long*){slot:#x}ULL!={export:#x}ULL)return 92;   /* The slot still holds the real export. */
    if(!sym((void*)-2,"swift_retain"))return 93;                  /* The image was really loaded and is visible. */
    lazy((unsigned*)0x10,(const void*){header:#x}ULL);            /* A flag matching no entry does nothing. */
    return 42;
}}''',['__dyld_lazy_load','_dlsym'])
        self.assertEqual(result['exitCode'],42)
        self.assertIn(target,result['libraries'])
    def bind_chain(self,target,weak,symbols=('_a','_b')):
        """Run the lazy bind walker on a two-slot chain in the SDK's dyld_chained_ptr_arm64e_auth_bind encoding."""
        from arm64_dyld import Loader
        from types import SimpleNamespace as N
        auth_bind=lambda ordinal,step:ordinal|step<<51|1<<62|1<<63
        memory={0x1000:struct.pack('<Q',auth_bind(1,1)),0x1008:struct.pack('<Q',auth_bind(0,0))}
        loader=N(shared_cache=None,bridge=N(read=lambda address,size:memory[address][:size]),machine=N(mem_write=memory.__setitem__))
        Loader.bind_lazy(loader,dict(format=9,chain=0x1000,symbols=list(symbols),weak=weak,path='/x'),target)
        return struct.unpack('<Q',memory[0x1000])[0],struct.unpack('<Q',memory[0x1008])[0]
    def test_lazy_bind_walks_the_chain_with_each_slots_own_ordinal(self):
        from types import SimpleNamespace as N
        image=N(exports={'_a':0xaaaa,'_b':0xbbbb})
        self.assertEqual(self.bind_chain(image,False),(0xbbbb,0xaaaa))
    def test_lazy_bind_of_an_absent_weak_library_writes_null_pointers(self):
        # The kind of entry the 27.2 cache cannot prebind: a weak link to /AppleInternal, absent on customer systems.
        self.assertEqual(self.bind_chain(None,True),(0,0))
    def test_lazy_bind_missing_symbol_is_null_when_weak_and_stops_by_name_otherwise(self):
        from types import SimpleNamespace as N
        image=N(exports={'_a':0xaaaa})
        self.assertEqual(self.bind_chain(image,True),(0,0xaaaa))
        with self.assertRaisesRegex(ValueError,"failed to find symbol '_b'"): self.bind_chain(image,False)
    def test_every_real_swift_table_entry_rehashes_to_its_own_slot(self):
        # Proves the layout and the hash against Apple's data: any error sends entries to the wrong slot or check byte.
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            swift=cache.swift_optimizations()
            self.assertGreaterEqual(swift.version,3)
            self.assertTrue(swift.pointer_tables)
            tables=[(table,'pointer') for table in swift.pointer_tables.values() if table.occupied]+[(swift.types,'pair'),(swift.metadata,'pair')]
            self.assertEqual(len(tables),3) # 27.2 has one empty pointer table and one with 2762 entries.
            checked=0
            for table,kind in tables:
                targets=struct.unpack(f'<{table.capacity}I',cache.read(table.targets,table.capacity*4))
                occupied=[index for index,target in enumerate(targets) if target!=0xffffffff]
                self.assertEqual(len(occupied),table.occupied) # The header's count agrees with the array it describes.
                for index in occupied[:400]: # A sample per table keeps this fast.
                    entry=table.address+targets[index]
                    if kind=='pointer':
                        where,count=struct.unpack('<II',cache.read(entry,8))
                        offsets=list(struct.unpack(f'<{count}Q',cache.read(table.address+where,count*8)))
                        self.assertEqual(table.index(struct.pack('<I',count),struct.pack(f'<{count}Q',*offsets)),index)
                        self.assertIsNotNone(table.find_pointers(offsets))
                    else:
                        key,protocol=struct.unpack('<QQ',cache.read(entry,16))
                        self.assertEqual(table.index(struct.pack('<Q',key),struct.pack('<Q',protocol)),index)
                        self.assertTrue(table.find_conformances(key,protocol))
                    checked+=1
                if kind=='pointer': self.assertIsNone(table.find_pointers([0x123450,0x678900])) # Never stored.
            self.assertEqual(checked,1200)
            self.assertEqual(swift.types.find_conformances(0x123450,0x678900),[])
    def test_swift_entry_points_answer_from_the_real_tables(self):
        from dyld_cache import Cache
        swift_core='/usr/lib/swift/libswiftCore.dylib'
        with Cache(CACHE) as cache:
            swift=cache.swift_optimizations();base=cache.base;data=base+swift.data
            address,table=next((a,t) for a,t in swift.pointer_tables.items() if t.occupied)
            target=next(t for t in map(table.target,range(table.capacity)) if t!=0xffffffff)
            where,count=struct.unpack('<II',cache.read(table.address+target,8))
            offsets=struct.unpack(f'<{count}Q',cache.read(table.address+where,count*8))
            stored=struct.unpack('<Q',cache.read(table.address+target+8,8))[0]&((1<<63)-1)
            image=cache.image(swift_core);segments=[(vm-base,vm-base+span) for vm,span,*_ in image.segments]
            # A conformance whose descriptor lives in libswiftCore, so only opening that library can make it visible.
            conformance=None;types=swift.types
            for index in range(types.capacity):
                t=types.target(index)
                if t==0xffffffff: continue
                type_key,protocol,raw=struct.unpack('<QQQ',cache.read(types.address+t,24))
                offset=(raw>>1)&((1<<47)-1)
                if not raw&1 and any(a<=offset<b for a,b in segments):
                    conformance=(type_key+base,protocol+base,offset+base);break
        self.assertIsNotNone(conformance)
        keys=','.join(f'(const void*){base+o:#x}ULL' for o in offsets[1:]) or '0'
        result=self.guest(self.DLFCN+rf'''
typedef struct {{unsigned long kind;const void*value;}} found_t;
int main(void){{
    const void*(*data)(void)=(void*)N__dyld_get_swift_prespecialized_data;
    const void*(*entry)(const void*,const void*,unsigned long,const void**)=(void*)N__dyld_find_pointer_hash_table_entry;
    found_t(*find)(const void*,const void*,const void*)=(void*)N__dyld_find_protocol_conformance;
    open_t open=(open_t)N_dlopen;
    if(data()!=(const void*){data:#x}ULL)return 90;
    const void*rest[]={{{keys}}};
    if(entry((const void*){address:#x}ULL,(const void*){base+offsets[0]:#x}ULL,{count-1},(const void**)rest)!=(const void*){base+stored:#x}ULL)return 91;
    if(entry((const void*)0x1000,(const void*){base+offsets[0]:#x}ULL,{count-1},(const void**)rest))return 92; /* Not a table of this cache. */
    if(entry((const void*){address:#x}ULL,(const void*)0x1000,0,(const void**)0))return 93;                     /* A key outside the cache. */
    const void*protocol=(const void*){conformance[1]:#x}ULL,*type=(const void*){conformance[0]:#x}ULL;
    found_t before=find(protocol,0,type);
    if(before.kind!=2||before.value)return 94;                                                                  /* Its library is not loaded. */
    if(!open("{swift_core}",1))return 95;
    found_t after=find(protocol,0,type);
    if(after.kind!=0)return 96;
    if(after.value!=(const void*){conformance[2]:#x}ULL)return 97;
    return 42;
}}''',['__dyld_get_swift_prespecialized_data','__dyld_find_pointer_hash_table_entry','__dyld_find_protocol_conformance','_dlopen'])
        self.assertEqual(result['exitCode'],42)
    def test_commpage_processor_trace_and_research_fields_read_zero(self):
        result=self.guest('''int main(void){volatile unsigned char*page=(unsigned char*)0xfffffc000ULL;
    return (page[0x340]|page[0x341]|page[0x342])?90:42;}''')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual({key:result['commpageReads'][key] for key in ('0x340','0x341','0x342')},{'0x340':1,'0x341':1,'0x342':1})
    TAGGED=r'''
#define TAG 0x8000000000000000UL
static volatile unsigned long *anonymous(int *failed){return (volatile unsigned long*)sys(197,0,32768,3,0x1002,-1,0,failed);} /* MAP_ANON|MAP_PRIVATE */
'''
    def test_top_byte_ignore_tagged_and_plain_addresses_share_memory(self):
        result=self.guest(RAW+self.TAGGED+r'''
int main(void){
    int failed=0;volatile unsigned long *plain=anonymous(&failed);
    if(failed)return 90;
    volatile unsigned long *tagged=(volatile unsigned long*)((unsigned long)plain|TAG);
    tagged[1]=0x1122334455667788UL;                  /* The first touch at this tag. */
    if(plain[1]!=0x1122334455667788UL)return 91;
    plain[2]=0xaabbccddUL;
    if(tagged[2]!=0xaabbccddUL)return 92;
    volatile unsigned long *other=(volatile unsigned long*)((unsigned long)plain|(0x7fUL<<56));
    if(other[2]!=0xaabbccddUL)return 93;             /* Any tag value. */
    /* Malloc'ed memory too, the way objc4 tags a method list. */
    unsigned long *(*allocate)(unsigned long)=(void*)N_malloc;
    volatile unsigned *list=(unsigned*)((unsigned long)allocate(64)|TAG);
    list[0]=27;list[1]=43;
    if(list[0]!=27||list[1]!=43)return 94;
    return 42;
}''',['_malloc'])
        self.assertEqual(result['exitCode'],42)
    def test_top_byte_ignore_follows_protection_changes(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'write-protected'):
            self.guest(RAW+self.TAGGED+r'''
int main(void){
    int failed=0;volatile unsigned long *plain=anonymous(&failed);
    volatile unsigned long *tagged=(volatile unsigned long*)((unsigned long)plain|TAG);
    tagged[0]=1;                                     /* The alias exists now. */
    if(sys(74,(long)plain,32768,1,0,0,0,&failed)||failed)return 90; /* mprotect read-only */
    if(tagged[0]!=1)return 91;                       /* Reads still work. */
    tagged[0]=2;                                     /* A write must fault, through the alias as well. */
    return 42;
}''')
    def test_top_byte_ignore_does_not_outlive_unmapping(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Invalid memory read'):
            self.guest(RAW+self.TAGGED+r'''
int main(void){
    int failed=0;volatile unsigned long *plain=anonymous(&failed);
    volatile unsigned long *tagged=(volatile unsigned long*)((unsigned long)plain|TAG);
    tagged[0]=1;
    if(sys(73,(long)plain,32768,0,0,0,0,&failed)||failed)return 90; /* munmap */
    return tagged[0]?42:43;                          /* Must fault, not read freed memory. */
}''')
    def test_top_byte_ignore_of_unowned_memory_stays_a_visible_fault(self):
        # Only this kernel's own allocations are aliased so far; a stack address stops rather than pretending.
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Invalid memory read'):
            self.guest(RAW+self.TAGGED+r'''
int main(void){
    volatile long local=5;
    return *(volatile long*)((unsigned long)&local|TAG)==5?42:90;
}''')
    def test_function_variant_slots_hold_the_default_implementation_from_the_table(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache: entries=cache.function_variants()
        self.assertEqual(len(entries),7)
        slots=','.join(f"{entry['location']:#x}UL" for entry in entries)
        # Each real implementation is a two-instruction boolean: the default answers 0, the memory-tagged one 1.
        result=self.guest(r'''
int main(void){
    unsigned long slots[]={'''+slots+r'''};
    for(int i=0;i<7;i++){
        int(*function)(void)=*(int(**)(void))slots[i];
        if(!function)return 90+i;
        if(function()!=0)return 70+i;
    }
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(len(result['functionVariants']),7)
    def test_a_symlink_staged_in_a_library_root_extends_the_view(self):
        from arm64_dyld import view_bases
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'root';payload=Path(folder)/'payload'/'System';outside=Path(folder)/'outside'
            (root/'Library'/'Apple').mkdir(parents=True);payload.mkdir(parents=True);outside.mkdir()
            (root/'Library'/'Apple'/'System').symlink_to(payload)
            (root/'inner').mkdir();(root/'Library'/'link').symlink_to(root/'inner')
            bases=view_bases(root)
            self.assertIn(os.path.realpath(payload),bases)
            self.assertNotIn(os.path.realpath(outside),bases)    # Only what the root links to.
            self.assertNotIn(os.path.realpath(root/'inner'),bases) # Already inside.
    def test_dyld_stack_range_is_empty_as_no_dyld_stack_exists(self):
        result=self.guest(r'''
int main(void){
    const void *bottom=(void*)1,*top=(void*)1;
    ((void(*)(const void**,const void**))N__dyld_stack_range)(&bottom,&top);
    return bottom||top?90:42;
}''',['__dyld_stack_range'])
        self.assertEqual(result['exitCode'],42)
    def test_dyld_images_for_addresses_reports_image_offset_and_uuid(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            malloc=cache.lookup(SYSTEM,'_malloc');owner=next(a for a in sorted(cache.images.values(),reverse=True) if a<=malloc)
            count,size=struct.unpack('<II',cache.read(owner+16,8));commands=cache.read(owner+32,size);offset=0
            for _ in range(count):
                command,length=struct.unpack_from('<II',commands,offset)
                if command==0x1b:uuid=commands[offset+8:offset+24];break
                offset+=length
        expected=','.join(str(b) for b in uuid)
        result=self.guest(r'''
typedef struct{unsigned char uuid[16];unsigned long offset;const void*image;} info_t;
extern const char __dso_handle[];
int main(void){
    void(*images)(unsigned,const void**,info_t*)=(void*)N__dyld_images_for_addresses;
    const void*addresses[4]={(const void*)main,(const void*)N_malloc,(const void*)0x1000,(const void*)(0x80000000000000UL|N_malloc)};
    info_t infos[4];
    for(unsigned long i=0;i<sizeof infos;i++)((unsigned char*)infos)[i]=0xee;
    images(4,addresses,infos);
    if(infos[0].image!=(const void*)0x100000000UL)return 90;                       /* main's own header. */
    if(infos[0].offset!=(unsigned long)main-0x100000000UL)return 91;
    if(infos[1].image!=(const void*)'''+f'{owner:#x}'+r'''UL)return 92;
    if(infos[1].offset!=N_malloc-'''+f'{owner:#x}'+r'''UL)return 93;
    static const unsigned char uuid[16]={'''+expected+r'''};
    for(int i=0;i<16;i++)if(infos[1].uuid[i]!=uuid[i])return 97;                   /* The owning image's real LC_UUID. */
    if(infos[2].image||infos[2].offset)return 94;                                  /* Unknown: all zero. */
    for(int i=0;i<16;i++)if(infos[2].uuid[i])return 95;
    if(infos[3].image!=infos[1].image||infos[3].offset!=infos[1].offset)return 96; /* Pointer bits are stripped. */
    return 42;
}''',['__dyld_images_for_addresses','_malloc'])
        self.assertEqual(result['exitCode'],42)
    PORTS=r'''
typedef struct{unsigned flags,limit;unsigned long reserved[2];} options_t;
typedef struct{unsigned bits,size,remote,local,voucher;int id;} header_t;
#define TASK (*(unsigned*)N_mach_task_self_)
static int construct(unsigned flags,unsigned limit,unsigned *port){options_t o={flags,limit,{0,0}};*port=0;
    return ((int(*)(unsigned,options_t*,unsigned long,unsigned*))N_mach_port_construct)(TASK,&o,0,port);}
static int send(unsigned port){header_t m={19,24,port,0,0,7};  /* MACH_MSG_TYPE_COPY_SEND; MACH_SEND_MSG|MACH_SEND_TIMEOUT, zero timeout. */
    return ((int(*)(void*,int,unsigned,unsigned,unsigned,unsigned,unsigned))N_mach_msg)(&m,0x11,24,0,0,0,0);}
'''
    PORT_SYMBOLS=['_mach_port_construct','_mach_msg','_mach_task_self_']
    def test_mach_port_construct_honours_the_queue_limit_it_is_given(self):
        result=self.guest(self.PORTS+r'''
int main(void){
    unsigned port;
    if(construct(0x12,7,&port)||!port)return 90;     /* MPO_QLIMIT|MPO_INSERT_SEND_RIGHT */
    for(int i=0;i<7;i++)if(send(port))return 91;
    if(send(port)!=0x10000004)return 92;             /* MACH_SEND_TIMED_OUT at exactly 7, not the default 5. */
    if(construct(0x12,1024,&port)||!port)return 93;  /* MACH_PORT_QLIMIT_MAX is allowed. */
    if(construct(0x12,1025,&port)!=18)return 94;     /* KERN_INVALID_VALUE above it. */
    if(construct(0x10,0,&port)||!port)return 95;     /* Without MPO_QLIMIT the default applies. */
    for(int i=0;i<5;i++)if(send(port))return 96;
    if(send(port)!=0x10000004)return 97;
    return 42;
}''',self.PORT_SYMBOLS)
        self.assertEqual(result['exitCode'],42)
    def test_mach_port_construct_accepts_the_flags_libxpc_really_passes(self):
        # 0x203b, measured from libxpc's _xpc_mach_send_get_right. Enforced reply semantics only concern service ports.
        result=self.guest(self.PORTS+r'''
int main(void){
    unsigned port;
    if(construct(0x203b,5,&port)||!port)return 90;
    return send(port)?91:42;
}''',self.PORT_SYMBOLS)
        self.assertEqual(result['exitCode'],42)
    def test_mach_port_construct_stops_by_name_on_a_service_port_type(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Unsupported mach_port_construct flags 0x'):
            self.guest(self.PORTS+r'''
int main(void){unsigned port;return construct(0x400,0,&port);}''',self.PORT_SYMBOLS)
    def test_objc_class_lookup_uses_the_cache_table_and_real_loaded_state(self):
        from dyld_cache import Cache
        from arm64_objc_dyld import ObjectHashTable
        with Cache(CACHE) as cache:
            classes=ObjectHashTable(cache.read,cache.objc_tables['classes'],cache.base)
            nsobject=[address for address,index in classes.objects('NSObject')]
            self.assertTrue(nsobject)
            self.assertTrue(classes.objects('AVPlayer'))  # In AVFoundation, which this guest never loads.
        result=self.guest(r'''
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,void*,_Bool,_Bool*);void*descriptor;} block_t;
static int calls,loaded,unloaded,stop_after;static void *last;
static void seen(block_t*self,void*object,_Bool is_loaded,_Bool*stop){calls++;last=object;if(is_loaded)loaded++;else unloaded++;if(stop_after&&calls>=stop_after)*stop=1;}
static block_t block={0,0x50000000,0,seen,0};
int main(void){
    void(*each)(const char*,block_t*)=(void*)N__dyld_for_each_objc_class;
    each("NSObject",&block);
    if(calls<1||!loaded)return 90;                       /* libobjc is mapped, so its class is loaded. */
    if(last!=(void*)'''+f'{nsobject[-1]:#x}'+r'''UL)return 91;  /* The table's own address. */
    calls=loaded=unloaded=0;each("AVPlayer",&block);
    if(calls<1||loaded||!unloaded)return 92;             /* Known to the cache, but its image is not loaded here. */
    calls=loaded=unloaded=0;each("NoSuchClassInThisCacheAtAll",&block);
    if(calls)return 93;
    return 42;
}''',['__dyld_for_each_objc_class'])
        self.assertEqual(result['exitCode'],42)
    def test_for_each_objc_class_stops_when_asked_and_reads_nothing_past_it(self):
        # r76: the walk is lazy now. The block still sees every object in order until it says stop, and not one after.
        from dyld_cache import Cache
        from arm64_objc_dyld import ObjectHashTable
        with Cache(CACHE) as cache:
            total=len(ObjectHashTable(cache.read,cache.objc_tables['classes'],cache.base).objects('NSObject'))
        result=self.guest(r'''
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,void*,_Bool,_Bool*);void*descriptor;} block_t;
static int calls,stop_after;static void *first,*again;
static void seen(block_t*self,void*object,_Bool is_loaded,_Bool*stop){calls++;if(calls==1){if(first)again=object;else first=object;}if(stop_after&&calls>=stop_after)*stop=1;}
static block_t block={0,0x50000000,0,seen,0};
int main(void){
    void(*each)(const char*,block_t*)=(void*)N__dyld_for_each_objc_class;
    each("NSObject",&block);
    if(calls!='''+str(total)+r''')return 90;              /* All of them with no stop. */
    calls=0;stop_after=1;each("NSObject",&block);
    if(calls!=1)return 91;                               /* Stopped on the first. */
    if(again!=first)return 92;                           /* The same order each time. */
    return 42;
}''',['__dyld_for_each_objc_class'])
        self.assertEqual(result['exitCode'],42)
    def test_objc_table_treats_a_collision_with_a_longer_name_as_no_match(self):
        # A real Xcode class absent from the cache whose hash lands on a longer stored name. It must be a miss, as strcmp makes it.
        from dyld_cache import Cache
        from arm64_objc_dyld import ObjectHashTable
        with Cache(CACHE) as cache:
            classes=ObjectHashTable(cache.read,cache.objc_tables['classes'],cache.base)
            self.assertEqual(classes.objects('_TtC6IDEKit20IDENavigationOverlay'),[])
            self.assertTrue(classes.objects('NSObject'))
    def test_a_busy_guest_outruns_the_callback_trace_without_failing(self):
        # Real objc makes more callback rounds than the trace holds. The newest stay and the rest are counted.
        result=self.guest(r'''
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,void*,_Bool,_Bool*);void*descriptor;} block_t;
static volatile int calls;
static void seen(block_t*self,void*object,_Bool is_loaded,_Bool*stop){calls++;}
static block_t block={0,0x50000000,0,seen,0};
int main(void){
    void(*each)(const char*,block_t*)=(void*)N__dyld_for_each_objc_class;
    for(int i=0;i<9000;i++)each("NSObject",&block);
    return calls>=9000?42:90;
}''',['__dyld_for_each_objc_class'])
        self.assertEqual(result['exitCode'],42)
        self.assertLessEqual(len(result['guestCallbacks']),8192)
        self.assertGreater(result['guestCallbacksDropped'],0)
        self.assertEqual(sum(call['status']=='running' for call in result['guestCallbacks']),0)
    def test_madvise_zero_zeroes_exactly_the_range_and_checks_it_as_xnu_does(self):
        result=self.guest(RAW+self.TAGGED+r'''
int main(void){
    int failed=0;volatile unsigned long *page=anonymous(&failed);
    if(failed)return 90;
    volatile unsigned long *second=page+16384/8,*tagged=(volatile unsigned long*)((unsigned long)page|TAG);
    page[1]=11;second[1]=22;
    if(tagged[1]!=11)return 91;
    if(sys(75,(long)page,16384,11,0,0,0,&failed)||failed)return 92;     /* MADV_ZERO one page. */
    if(page[1]!=0)return 93;                                            /* Really zero. */
    if(tagged[1]!=0)return 94;                                          /* Through a tagged view too. */
    if(second[1]!=22)return 95;                                         /* The next page is untouched. */
    page[1]=33;if(page[1]!=33)return 96;                                /* Still ordinary writable memory. */
    if(sys(75,(long)page,0,11,0,0,0,&failed)||failed)return 97;         /* Empty range. */
    if(sys(74,(long)second,16384,1,0,0,0,&failed)||failed)return 80;    /* Second page read-only. */
    if(sys(75,(long)page,32768,11,0,0,0,&failed)!=1||!failed)return 81; /* EPERM from the second page ... */
    if(page[1]!=33)return 82;                                           /* ... and nothing was zeroed. */
    if(sys(74,(long)second,16384,7,0,0,0,&failed)||failed)return 83;    /* Read, write and execute. */
    if(sys(75,(long)second,16384,11,0,0,0,&failed)!=1||!failed)return 84; /* EPERM: executable. */
    if(sys(74,(long)second,16384,3,0,0,0,&failed)||failed)return 85;
    if(sys(73,(long)second,16384,0,0,0,0,&failed)||failed)return 86;    /* munmap leaves a hole. */
    if(sys(75,(long)page,32768,11,0,0,0,&failed)!=22||!failed)return 87; /* EINVAL for a hole. */
    if(page[1]!=33)return 88;
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_dladdr_names_real_functions_as_dyld_does(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            malloc=cache.lookup(SYSTEM,'_malloc');owner=next(a for a in sorted(cache.images.values(),reverse=True) if a<=malloc)
        result=self.guest(self.DLFCN+r'''
typedef struct{const char*fname;void*fbase;const char*sname;void*saddr;} info_t;
int main(void){
    int(*lookup)(const void*,info_t*)=(void*)N_dladdr;info_t info;
    const char *name=(const char*)N_malloc;
    if(lookup((void*)N_malloc,&info)!=1)return 90;
    if(info.fbase!=(void*)'''+f'{owner:#x}'+r'''UL)return 91;
    if(!info.fname||!has(info.fname,"libsystem_malloc"))return 92;
    if(!info.sname||!same(info.sname,"malloc"))return 93;              /* The real name, with no leading underscore. */
    if(info.saddr!=(void*)N_malloc)return 94;
    if(lookup((char*)N_malloc+4,&info)!=1||info.saddr!=(void*)N_malloc)return 95; /* Nearest at or below. */
    if(lookup((void*)(N_malloc|(0x80UL<<48)),&info)!=1||info.saddr!=(void*)N_malloc)return 96; /* Pointer bits stripped. */
    if(lookup((void*)'''+f'{owner:#x}'+r'''UL,&info)!=1||!same(info.sname,"__dso_handle")||info.saddr!=info.fbase)return 97; /* The header. */
    if(lookup((void*)0x1000,&info)!=0)return 98;                       /* Unknown address. */
    if(lookup((void*)N_malloc,(info_t*)0)!=0)return 99;                /* NULL info. */
    return 42;
}''',['_dladdr','_malloc'])
        self.assertEqual(result['exitCode'],42)
    def test_kern_osversion_is_the_build_of_the_os_this_cache_came_from(self):
        import plistlib
        build=plistlib.load((CACHE.parent.parent/'BuildManifest.plist').open('rb'))['ProductBuildVersion']
        result=self.guest(RAW+r'''
int main(void){
    int failed=0,mib[2]={1,65};char value[32];unsigned long length=sizeof value;
    const char *expected="BUILD";
    if(sys(202,(long)mib,2,(long)value,(long)&length,0,0,&failed)||failed)return 90;
    for(unsigned long i=0;;i++){if(value[i]!=expected[i])return 91;if(!expected[i]){if(length!=i+1)return 92;break;}}
    return 42;
}'''.replace('BUILD',build))
        self.assertEqual(result['exitCode'],42)
    def test_dyld_image_header_and_path_containing_address(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            malloc=cache.lookup(SYSTEM,'_malloc');owner=next(a for a in sorted(cache.images.values(),reverse=True) if a<=malloc)
        result=self.guest(self.DLFCN+r'''
int main(void){
    const void*(*header)(const void*)=(void*)N_dyld_image_header_containing_address;
    const char*(*path)(const void*)=(void*)N_dyld_image_path_containing_address;
    if(header((void*)N_malloc)!=(void*)'''+f'{owner:#x}'+r'''UL)return 90;
    if(header((void*)main)!=(void*)0x100000000UL)return 91;
    if(header((void*)0x1000)||path((void*)0x1000))return 92;                                   /* Unknown. */
    if(header((void*)(N_malloc|(0x80UL<<48)))!=header((void*)N_malloc))return 93;              /* Stripped. */
    const char*name=path((void*)(N_malloc|(0x80UL<<48)));
    if(!name||!has(name,"libsystem_malloc"))return 94;
    return 42;
}''',['_dyld_image_header_containing_address','_dyld_image_path_containing_address','_malloc'])
        self.assertEqual(result['exitCode'],42)
    OS_FILES=Path('/root/macrun-tools/os-files-27.2')
    def test_real_imp_implementation_with_block_runs_through_apples_trampolines(self):
        if not (self.OS_FILES/'usr/lib/libobjc-trampolines.dylib').exists(): self.skipTest('os-files-27.2 not provisioned')
        result=self.guest(r'''
typedef struct block{void*isa;int flags,reserved;long(*invoke)(struct block*,long);struct{unsigned long reserved,size;}*descriptor;long captured;} block_t;
static long add(block_t*self,long value){return self->captured+value;}
static struct{unsigned long reserved,size;} descriptor={0,sizeof(block_t)};
int main(void){
    block_t block={(void*)N__NSConcreteGlobalBlock,0x50000000,0,add,&descriptor,40};
    void*(*make)(void*)=(void*)N_imp_implementationWithBlock;
    long(*imp)(long,long)=make(&block);
    if(!imp)return 90;
    if(imp(2,0x999)!=42)return 91;    /* The trampoline moves self into the block's first argument and overwrites _cmd. */
    long(*other)(long,long)=make(&block);
    if(!other||other==imp)return 92;  /* Each block has its own trampoline. */
    if(other(5,0)!=45)return 93;
    if(!((void*(*)(void*))N_imp_getBlock)(imp))return 94;
    return 42;
}''',['__NSConcreteGlobalBlock','_imp_implementationWithBlock','_imp_getBlock'],view=str(self.OS_FILES))
        self.assertEqual(result['exitCode'],42)
        self.assertIn(str(self.OS_FILES/'usr/lib/libobjc-trampolines.dylib'),result['libraries'])
    def test_dyld_get_image_versions_reports_each_kind_of_image_as_dyld_does(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            os_version=struct.unpack('<I',cache.read(cache.base+364,4))[0]
            libsystem=cache.images[SYSTEM]
        result=self.guest(self.DLFCN+r'''
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,unsigned,unsigned,unsigned);void*descriptor;} block_t;
static volatile int calls;static volatile unsigned platform,sdk,minimum;
static void seen(block_t*self,unsigned p,unsigned s,unsigned m){calls++;platform=p;sdk=s;minimum=m;}
static block_t block={0,0x50000000,0,seen,0};
int main(void){
    void(*versions)(const void*,block_t*)=(void*)N_dyld_get_image_versions;
    versions((void*)0x100000000UL,&block);                   /* The main program's own: macOS 11 here. */
    if(calls!=1||platform!=1||sdk!=0xb0000||minimum!=0xb0000)return 90;
    calls=0;versions((void*)'''+f'{libsystem:#x}'+r'''UL,&block);
    if(calls!=1||platform!=1||sdk!='''+f'{os_version:#x}'+r'''||minimum!='''+f'{os_version:#x}'+r''')return 91; /* The cache's version for both. */
    return 42;
}''',['_dyld_get_image_versions'])
        self.assertEqual(result['exitCode'],42)
    def test_dyld_get_image_versions_calls_back_for_each_platform_of_a_disk_image(self):
        # A real zippered-style Apple dylib has two LC_BUILD_VERSION commands: the trampolines library does.
        if not (self.OS_FILES/'usr/lib/libobjc-trampolines.dylib').exists(): self.skipTest('os-files-27.2 not provisioned')
        result=self.guest(self.DLFCN+r'''
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,unsigned,unsigned,unsigned);void*descriptor;} block_t;
static volatile int calls,mac;
static void seen(block_t*self,unsigned p,unsigned s,unsigned m){calls++;if(p==1)mac=1;}
static block_t block={0,0x50000000,0,seen,0};
int main(void){
    open_t open=(open_t)N_dlopen;sym_t sym=(sym_t)N_dlsym;
    void *h=open("/usr/lib/libobjc-trampolines.dylib",0x106);
    if(!h)return 90;
    const void*(*header)(const void*)=(void*)N_dyld_image_header_containing_address;
    const void*mh=header(sym(h,"_objc_blockTrampolineImpl"));
    if(!mh)return 91;
    ((void(*)(const void*,block_t*))N_dyld_get_image_versions)(mh,&block);
    if(calls!=2)return 92;
    return mac?42:93;
}''',['_dlopen','_dlsym','_dyld_get_image_versions','_dyld_image_header_containing_address'],view=str(self.OS_FILES))
        self.assertEqual(result['exitCode'],42)
    def test_writev_gathers_buffers_and_checks_arguments(self):
        result=self.guest(RAW+r'''
typedef struct{const void*base;unsigned long length;} iovec_t;
int main(void){
    int failed=0;iovec_t parts[3]={{"to",2},{"",0},{"gether",6}};
    if(sys(121,2,(long)parts,3,0,0,0,&failed)!=8||failed)return 90;   /* Real writev would go through the same trap. */
    if(sys(121,2,(long)parts,0,0,0,0,&failed)!=22||!failed)return 91; /* EINVAL: no vectors. */
    if(sys(121,2,(long)parts,1025,0,0,0,&failed)!=22||!failed)return 92;
    if(sys(121,77,(long)parts,1,0,0,0,&failed)!=9||!failed)return 93; /* EBADF. */
    if(sys(121,2,16,1,0,0,0,&failed)!=14||!failed)return 94;          /* EFAULT: an unmapped vector. */
    iovec_t bad={(void*)16,4};
    if(sys(121,2,(long)&bad,1,0,0,0,&failed)!=14||!failed)return 95;  /* EFAULT: an unmapped buffer. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['stderr'],'together')
    def test_cached_framework_paths_resolve_through_their_symlinks(self):
        from dyld_cache import Cache
        real='/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/LaunchServices.framework/Versions/A/LaunchServices'
        with Cache(CACHE) as cache:
            self.assertIn(real,cache.images)
            for spelling in ('/System/Library/Frameworks/CoreServices.framework/Versions/Current/Frameworks/LaunchServices.framework/Versions/Current/LaunchServices', # Real CoreFoundation asks for this.
                             '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/LaunchServices',
                             '/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/LaunchServices.framework/Versions/Current/LaunchServices',
                             real):
                self.assertEqual(cache.canonical(spelling),real)
            for absent in ('/System/Library/Frameworks/CoreServices.framework/Versions/B/Frameworks/LaunchServices.framework/LaunchServices', # Not a link.
                           '/System/Library/Frameworks/NoSuch.framework/Versions/Current/NoSuch'):
                self.assertNotIn(cache.canonical(absent),cache.images)
    def test_a_real_abort_stops_with_the_message_apple_recorded(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'Guest called abort\(\): .*reason 7') as raised:
            self.guest(r'''
int main(void){((void(*)(const char*,...))N_abort_report_np)("reason %d",7);return 90;}''',['_abort_report_np'])
        self.assertTrue(any('reason 7' in item['message'] for item in raised.exception.result['guestAbort']))
    def test_a_plain_abort_stops_by_name_without_a_message(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'Guest called abort\(\)'):
            self.guest('int main(void){((void(*)(void))N_abort)();return 90;}',['_abort'])
    def test_a_large_real_xpc_message_arrives_out_of_line_and_decodes(self):
        # Real libxpc moves a big dictionary into an OOL region with an empty inline body. Reaching the service's own check of
        # the fields proves the whole payload was carried and decoded; it then rejects this deliberately unusual request by name.
        size=100000
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'version exchange differs from the measured shape') as raised:
            self.guest(r'''
typedef void* obj;
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,obj);void*descriptor;} block_t;
static void ev(block_t*self,obj e){}
static block_t handler={0,0x50000000,0,ev,0};
static char big[SIZE];
int main(void){
    for(unsigned long i=0;i<sizeof big;i++)big[i]=(char)(65+i%26);
    big[sizeof big-1]=0;
    obj c=((obj(*)(const char*,void*,unsigned long))N_xpc_connection_create_mach_service)("com.apple.coreservices.launchservicesd",0,0);
    ((void(*)(obj,block_t*))N_xpc_connection_set_event_handler)(c,&handler);
    ((void(*)(obj))N_xpc_connection_resume)(c);
    obj m=((obj(*)(void*,void*,unsigned long))N_xpc_dictionary_create)(0,0,0);
    ((void(*)(obj,const char*,long))N_xpc_dictionary_set_int64)(m,"command",100);
    ((void(*)(obj,const char*,const char*))N_xpc_dictionary_set_string)(m,"payload",big);
    ((obj(*)(obj,obj))N_xpc_connection_send_message_with_reply_sync)(c,m);
    return 42;
}'''.replace('SIZE',str(size)),['_xpc_connection_create_mach_service','_xpc_connection_set_event_handler','_xpc_connection_resume','_xpc_dictionary_create','_xpc_dictionary_set_int64','_xpc_dictionary_set_string','_xpc_connection_send_message_with_reply_sync'])
        request=next(e['request'] for e in raised.exception.result['machTraps'] if e.get('kind')=='xpc' and e.get('action')=='message')
        self.assertEqual(request['command'],100)
        self.assertEqual(len(request['payload']),size-1)
        self.assertEqual(request['payload'][:4],'ABCD')
    def test_a_large_real_check_in_round_trips_through_real_libxpc(self):
        # The shape real Xcode sends: nested declared types and a body large enough to go out of line both ways. Real libxpc reads the reply.
        result=self.guest(r'''
typedef void* obj;
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,obj);void*descriptor;} block_t;
static void ev(block_t*self,obj e){}
static block_t handler={0,0x50000000,0,ev,0};
static char big[40000];
#define S(o,k,v) ((void(*)(obj,const char*,const char*))N_xpc_dictionary_set_string)(o,k,v)
#define I(o,k,v) ((void(*)(obj,const char*,long))N_xpc_dictionary_set_int64)(o,k,v)
#define V(o,k,v) ((void(*)(obj,const char*,obj))N_xpc_dictionary_set_value)(o,k,v)
#define DICT() ((obj(*)(void*,void*,unsigned long))N_xpc_dictionary_create)(0,0,0)
int main(void){
    for(unsigned long i=0;i<sizeof big;i++)big[i]=(char)(65+i%26);
    big[sizeof big-1]=0;
    obj c=((obj(*)(const char*,void*,unsigned long))N_xpc_connection_create_mach_service)("com.apple.coreservices.launchservicesd",0,0);
    ((void(*)(obj,block_t*))N_xpc_connection_set_event_handler)(c,&handler);
    ((void(*)(obj))N_xpc_connection_resume)(c);
    obj type=DICT();S(type,"CFBundleURLName","com.example.nested");
    obj list=((obj(*)(void*,unsigned long))N_xpc_array_create)(0,0);
    ((void(*)(obj,unsigned long,obj))N_xpc_array_set_value)(list,(unsigned long)-1,type);
    obj info=DICT();S(info,"ApplicationType","Foreground");S(info,"CFBundleIdentifier","com.example.big");S(info,"Long",big);V(info,"CFBundleURLTypes",list);
    obj hello=DICT();I(hello,"command",100);((void(*)(obj,const char*,unsigned long))N_xpc_dictionary_set_uint64)(hello,"clientversion",277872640);I(hello,"session",100000);
    ((obj(*)(obj,obj))N_xpc_connection_send_message_with_reply_sync)(c,hello);   /* The real client's order: version exchange names the session, then -2 means it. */
    obj m=DICT();I(m,"command",500);I(m,"session",-2);V(m,"info",info);
    ((void(*)(obj,const char*,unsigned))N_xpc_dictionary_set_mach_send)(m,"deathport",*(unsigned*)N_mach_task_self_);
    obj r=((obj(*)(obj,obj))N_xpc_connection_send_message_with_reply_sync)(c,m);
    if(!((_Bool(*)(obj,const char*))N_xpc_dictionary_get_bool)(r,"success"))return 90;
    obj stored=((obj(*)(obj,const char*))N_xpc_dictionary_get_dictionary)(r,"result");
    if(!stored)return 91;
    const char*got=((const char*(*)(obj,const char*))N_xpc_dictionary_get_string)(stored,"Long");
    if(!got)return 92;
    for(unsigned long i=0;i<sizeof big;i++)if(got[i]!=big[i])return 93;   /* Every byte came back out of line. */
    obj back=((obj(*)(obj,const char*))N_xpc_dictionary_get_value)(stored,"CFBundleURLTypes");
    if(!back||((unsigned long(*)(obj))N_xpc_array_get_count)(back)!=1)return 94;
    obj first=((obj(*)(obj,unsigned long))N_xpc_array_get_value)(back,0);
    const char*name=((const char*(*)(obj,const char*))N_xpc_dictionary_get_string)(first,"CFBundleURLName");
    const char*want="com.example.nested";
    for(int i=0;;i++){if(!name||name[i]!=want[i])return 95;if(!want[i])break;}
    if(!((obj(*)(obj,const char*))N_xpc_dictionary_get_value)(stored,"LSASN"))return 96;
    return 42;
}''',['_xpc_connection_create_mach_service','_xpc_connection_set_event_handler','_xpc_connection_resume','_xpc_dictionary_create','_xpc_dictionary_set_int64','_xpc_dictionary_set_uint64','_xpc_dictionary_set_string','_xpc_dictionary_set_value','_xpc_dictionary_set_mach_send','_xpc_array_create','_xpc_array_set_value','_xpc_connection_send_message_with_reply_sync','_xpc_dictionary_get_bool','_xpc_dictionary_get_dictionary','_xpc_dictionary_get_string','_xpc_dictionary_get_value','_xpc_array_get_count','_xpc_array_get_value','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_dlsym_with_a_handle_that_names_no_image_fails_as_dyld_does(self):
        # dyld DyldAPIs.cpp APIs::dlsym: invalid handle sets the error and returns NULL. It does not stop the process.
        result=self.guest(r'''
int main(void){
    void*found=((void*(*)(void*,const char*))N_dlsym)((void*)0,"strlen");
    if(found)return 90;
    const char*text=((const char*(*)(void))N_dlerror)();
    if(!text)return 91;
    const char*want="dlsym(0x0, strlen): invalid handle";
    for(int i=0;;i++){if(text[i]!=want[i])return 92;if(!want[i])break;}
    return 42;
}''',['_dlsym','_dlerror'])
        self.assertEqual(result['exitCode'],42)
    def test_a_shared_remap_shows_the_same_pages_at_both_addresses(self):
        # Real mach_vm_remap with copy=FALSE, as LaunchServices remaps its session page. Each side outlives the other's unmap.
        result=self.guest(r'''
#define ALLOC ((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)
#define FREE ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)
#define REMAP ((int(*)(unsigned,unsigned long*,unsigned long,unsigned long,int,unsigned,unsigned long,int,int*,int*,int))N_mach_vm_remap)
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_;
    unsigned long a=0,b=0,c=0;int current=-1,maximum=-1;
    if(ALLOC(self,&a,3*16384,1))return 90;
    volatile int*from=(int*)a;
    from[0]=7;from[16384/4]=8;from[2*16384/4]=9;
    if(REMAP(self,&b,16384,0,1,self,a+16384,0,&current,&maximum,1))return 91;      /* The middle page, shared. */
    if(!b||b==a+16384)return 92;
    if(current!=3||maximum!=7)return 93;                                            /* The source's protections. */
    volatile int*to=(int*)b;
    if(*to!=8)return 94;
    *to=21;if(from[16384/4]!=21)return 95;                                          /* Writes show both ways. */
    from[16384/4]=22;if(*to!=22)return 96;
    if(FREE(self,a,3*16384))return 97;                                              /* The source goes; the shared page must stay. */
    if(*to!=22)return 98;
    *to=23;if(*to!=23)return 99;
    if(FREE(self,b,16384))return 100;
    if(ALLOC(self,&c,16384,1))return 101;                                           /* Still a working address space after both. */
    if(*(volatile int*)c)return 102;
    return 42;
}''',['_mach_vm_allocate','_mach_vm_deallocate','_mach_vm_remap','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_a_shared_remap_of_memory_this_kernel_cannot_alias_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'mach_vm_remap sharing 0x[0-9a-f]+\+0x4000, which is not one host-backed allocation'):
            self.guest(r'''
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_;unsigned long b=0;int current,maximum;
    ((int(*)(unsigned,unsigned long*,unsigned long,unsigned long,int,unsigned,unsigned long,int,int*,int*,int))N_mach_vm_remap)(self,&b,16384,0,1,self,N_strlen&~16383UL,0,&current,&maximum,1); /* A cache page. */
    return 42;
}''',['_mach_vm_remap','_mach_task_self_','_strlen'])
    def test_a_host_region_frees_a_page_only_when_nobody_shows_it(self):
        import arm64_mach,ctypes
        region=arm64_mach.HostRegion(3*16384,False)
        ctypes.memmove(region.address,bytes([7])*(3*16384),3*16384)
        region.retain(16384,16384)                                    # A second mapping shows the middle page.
        region.release(0,3*16384)                                     # The first mapping goes.
        self.assertEqual(ctypes.string_at(region.address+16384,4),bytes([7])*4)   # The shared page keeps its data.
        self.assertEqual(ctypes.string_at(region.address,4),bytes(4))             # The others are freed.
        self.assertEqual(region.live,16384)
        region.release(16384,16384)                                   # The last mapping goes: the host memory is closed.
        self.assertTrue(region.region.closed)
    def test_mach_vm_copy_copies_and_reports_a_hole(self):
        result=self.guest(r'''
#define ALLOC ((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)
#define COPY ((int(*)(unsigned,unsigned long,unsigned long,unsigned long))N_mach_vm_copy)
#define FREE ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_;
    unsigned long a=0,b=0,hole=0;
    if(ALLOC(self,&a,32768,1)||ALLOC(self,&b,32768,1)||ALLOC(self,&hole,16384,1))return 90;
    volatile char*from=(char*)a,*to=(char*)b;
    for(int i=0;i<32768;i++)from[i]=(char)(i*7+1);
    if(COPY(self,a,32768,b))return 91;
    for(int i=0;i<32768;i++)if(to[i]!=from[i])return 92;
    from[0]=99;if(to[0]==99)return 93;   /* A copy, not an alias. */
    if(FREE(self,hole,16384))return 94;
    if(COPY(self,hole,16384,b)!=1)return 95;   /* KERN_INVALID_ADDRESS */
    if(COPY(self,a,16384,hole)!=1)return 96;
    if(COPY(self,a,0,hole))return 97;   /* Nothing to copy succeeds. */
    return 42;
}''',['_mach_vm_allocate','_mach_vm_copy','_mach_vm_deallocate','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_the_kernel_reports_one_cpu_everywhere_it_is_asked(self):
        # Sysctl names as xnu kern_mib.c has them, agreeing with the commpage, which real libdispatch also reads.
        result=self.guest(r'''
#define BYNAME ((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)
static const char *names[]={"hw.ncpu","hw.activecpu","hw.physicalcpu","hw.physicalcpu_max","hw.logicalcpu","hw.logicalcpu_max","hw.nperflevels","hw.perflevel0.physicalcpu","hw.perflevel0.physicalcpu_max","hw.perflevel0.logicalcpu","hw.perflevel0.logicalcpu_max"};
int main(void){
    for(int i=0;i<sizeof names/sizeof names[0];i++){
        int value=-1;unsigned long size=sizeof value;
        if(BYNAME(names[i],&value,&size,0,0))return 90+i;
        if(value!=1||size!=4)return 100+i;
    }
    if(*(volatile unsigned char*)(0xfffffc000UL+0x34)!=1||*(volatile unsigned char*)(0xfffffc000UL+0x36)!=1)return 110;
    int value=42;unsigned long size=4;
    if(BYNAME("hw.perflevel1.physicalcpu_max",&value,&size,0,0)!=-1||value!=42||size!=4)return 111;
    if(BYNAME("hw.perflevel0.physicalcpu_max",0,0,&value,4)!=-1)return 112;
    return 42;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_the_kernel_reports_a_virtual_machine(self):
        result=self.guest(r'''
int main(void){
    int value=-1;unsigned long size=sizeof value;
    if(((int(*)(const char*,void*,unsigned long*,void*,unsigned long))N_sysctlbyname)("kern.hv_vmm_present",&value,&size,0,0))return 90;
    return value==1&&size==4?42:91;
}''',['_sysctlbyname'])
        self.assertEqual(result['exitCode'],42)
    def test_real_bootstrap_register_of_a_per_pid_service(self):
        # HIServices registers com.apple.axserver this way. Real libxpc checks the reply. A per-pid service is not found by an ordinary lookup.
        result=self.guest(r'''
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_,bootstrap=*(unsigned*)N_bootstrap_port,port=0,found=0;
    if(((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)(self,1,&port)||!port)return 90;
    if(((int(*)(unsigned,const char*,unsigned,int))N_bootstrap_register2)(bootstrap,"com.example.perpid",port,1))return 91;
    if(((int(*)(unsigned,const char*,unsigned*))N_bootstrap_look_up)(bootstrap,"com.example.perpid",&found)!=1102)return 92; /* BOOTSTRAP_UNKNOWN_SERVICE */
    return 42;
}''',['_mach_task_self_','_bootstrap_port','_mach_port_allocate','_bootstrap_register2','_bootstrap_look_up'])
        self.assertEqual(result['exitCode'],42)
    def test_bootstrap_register_cases_nobody_has_measured_stop_by_name(self):
        source=r'''
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_,bootstrap=*(unsigned*)N_bootstrap_port,port=0;
    ((int(*)(unsigned,int,unsigned*))N_mach_port_allocate)(self,1,&port);
    for(int i=0;i<COUNT;i++)((int(*)(unsigned,const char*,unsigned,int))N_bootstrap_register2)(bootstrap,"com.example.perpid",port,FLAGS);
    return 42;
}'''
        names=['_mach_task_self_','_bootstrap_port','_mach_port_allocate','_bootstrap_register2']
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r"bootstrap_register2 flags 0x0 for 'com.example.perpid' are not implemented"):
            self.guest(source.replace('COUNT','1').replace('FLAGS','0'),names)
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r"bootstrap_register2 of 'com.example.perpid' when already registered"):
            self.guest(source.replace('COUNT','2').replace('FLAGS','1'),names)
    def test_extended_attributes_answer_as_xnu_for_a_view_with_none(self):
        # Real Foundation's file manager asks listxattr. xnu vfs_syscalls.c checks options, then the object, then the name.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x');(Path(view)/'link').symlink_to('data')
            long='a'*128
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static char b[64];
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(sys(240,(long)"/data",0,0,0,0,0,&failed)||failed)return 90;              /* listxattr: nothing, size query. */
    if(sys(240,(long)"/data",(long)b,sizeof b,0,0,0,&failed)||failed)return 91;
    if(sys(240,(long)"/link",0,0,1,0,0,&failed)||failed)return 92;              /* NOFOLLOW */
    if(sys(241,fd,0,0,0,0,0,&failed)||failed)return 93;                         /* flistxattr */
    if(sys(234,(long)"/data",(long)"com.apple.x",(long)b,sizeof b,0,0,&failed)!=93||!failed)return 94; /* ENOATTR */
    if(sys(235,fd,(long)"com.apple.x",(long)b,sizeof b,0,0,&failed)!=93||!failed)return 95;
    if(sys(240,(long)"/absent",0,0,0,0,0,&failed)!=2||!failed)return 96;
    if(sys(234,(long)"/absent",(long)"com.apple.x",0,0,0,0,&failed)!=2||!failed)return 97;
    if(sys(241,99,0,0,0,0,0,&failed)!=9||!failed)return 98;
    if(sys(240,(long)"/data",0,0,8,0,0,&failed)!=22||!failed)return 99;         /* XATTR_NOSECURITY */
    if(sys(241,fd,0,0,1,0,0,&failed)!=22||!failed)return 100;                   /* NOFOLLOW on a descriptor. */
    if(sys(234,(long)"/data",(long)"",0,0,0,0,&failed)!=22||!failed)return 101;
    if(sys(234,(long)"/data",(long)"LONG",0,0,0,0,&failed)!=63||!failed)return 102;
    return 42;
}'''.replace('LONG',long),view=view)
            self.assertEqual(result['exitCode'],42)
    def test_extended_attribute_options_nobody_has_measured_stop_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            with self.assertRaisesRegex(runtime.ExecutionBlocked,r'extended attribute call 240 options 0x40 are not implemented'):
                self.guest(RAW+r'''
int main(void){int failed=0;sys(240,(long)"/data",0,0,0x40,0,0,&failed);return 42;}''',view=view)
    def test_open_gives_the_lowest_free_descriptor(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    #define OPEN() sys(5,(long)"/data",0x1000000,0,0,0,0,&failed)
    long a=OPEN(),b=OPEN(),c=OPEN();
    if(b!=a+1||c!=b+1)return 90;
    if(sys(6,b,0,0,0,0,0,&failed)||failed)return 91;
    if(OPEN()!=b)return 92;                                     /* The gap is filled first. */
    if(OPEN()!=c+1)return 93;
    for(int i=0;i<3000;i++){long f=OPEN();if(f!=c+2)return 94;sys(6,f,0,0,0,0,0,&failed);} /* Open and close forever: the number never climbs. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_mkdir_on_the_read_only_view_answers_as_xnu_resolves(self):
        # Real Foundation creating Xcode's caches: mkdirat(AT_FDCWD, path, 0777), with intermediates, so it walks up after each ENOENT.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'var').mkdir();(Path(view)/'file').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    if(sys(475,-2,(long)"/var/root/Library/Caches",0777,0,0,0,&failed)!=2||!failed)return 90;  /* ENOENT: the parent is absent. */
    if(sys(475,-2,(long)"/var/root",0777,0,0,0,&failed)!=30||!failed)return 91;                /* EROFS: this is the level that would create it. */
    if(sys(475,-2,(long)"/var",0777,0,0,0,&failed)!=17||!failed)return 92;                     /* EEXIST */
    if(sys(475,-2,(long)"/var/",0777,0,0,0,&failed)!=17||!failed)return 93;
    if(sys(475,-2,(long)"/file/under",0777,0,0,0,&failed)!=20||!failed)return 94;              /* ENOTDIR */
    if(sys(136,(long)"/var/root",0777,0,0,0,0,&failed)!=30||!failed)return 95;                 /* mkdir: the same. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_removing_or_renaming_on_the_read_only_view_answers_as_xnu_looks_up(self):
        # Real DevToolsCore clears a stale cache file with unlink before writing a new one.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'file').write_bytes(b'x');(Path(view)/'folder').mkdir()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    if(sys(10,(long)"/absent",0,0,0,0,0,&failed)!=2||!failed)return 90;                     /* unlink: ENOENT, which callers clearing a stale file expect. */
    if(sys(10,(long)"/file",0,0,0,0,0,&failed)!=30||!failed)return 91;                      /* EROFS */
    if(sys(472,-2,(long)"/file",0,0,0,0,&failed)!=30||!failed)return 92;                    /* unlinkat */
    if(sys(137,(long)"/folder",0,0,0,0,0,&failed)!=30||!failed)return 93;                   /* rmdir */
    if(sys(128,(long)"/file",(long)"/other",0,0,0,0,&failed)!=30||!failed)return 94;        /* rename */
    if(sys(128,(long)"/absent",(long)"/other",0,0,0,0,&failed)!=2||!failed)return 95;
    if(sys(465,-2,(long)"/file",-2,(long)"/other",0,0,&failed)!=30||!failed)return 96;      /* renameat */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_signal_actions_are_recorded_and_read_back_as_xnu_does(self):
        # Real DevToolsCore calls real signal(SIGPIPE, ...). Nothing is delivered; the old action must still be true.
        result=self.guest(RAW+r'''
static void handler(int number){}
struct old_action {void*handler;unsigned mask;int flags;};
struct new_action {void*handler;void*trampoline;unsigned mask;int flags;};
int main(void){
    int failed=0;struct old_action was={(void*)7,7,7};
    void*(*sig)(int,void*)=(void*)N_signal;
    if(sig(13,(void*)1))return 90;                                /* SIG_DFL before; now SIG_IGN. */
    if(sig(13,handler)!=(void*)1)return 91;                       /* The action just set comes back. */
    if(sig(13,0)!=handler)return 92;
    if(sys(46,2,0,(long)&was,0,0,0,&failed)||failed)return 93;    /* A signal nobody set. */
    if(was.handler||was.mask||was.flags!=2)return 94;             /* SIG_DFL, empty, SA_RESTART. */
    struct new_action now={handler,0,~0u,0x41};                   /* SA_ONSTACK|SA_SIGINFO, no SA_RESTART. */
    if(sys(46,2,(long)&now,0,0,0,0,&failed)||failed)return 95;
    if(sys(46,2,0,(long)&was,0,0,0,&failed)||failed)return 96;
    if(was.handler!=handler||was.flags!=0x41)return 97;
    if(was.mask!=(~0u&~(1u<<8|1u<<16)))return 98;                 /* SIGKILL and SIGSTOP cannot be masked. */
    if(sys(46,9,0,(long)&was,0,0,0,&failed)!=22||!failed)return 99;
    if(sys(46,17,0,0,0,0,0,&failed)!=22||!failed)return 100;
    if(sys(46,32,0,0,0,0,0,&failed)!=22||!failed)return 101;
    if(sys(46,2,8,0,0,0,0,&failed)!=14||!failed)return 102;       /* EFAULT */
    return 42;
}''',['_signal'])
        self.assertEqual(result['exitCode'],42)
    def test_open_no_follow_flags_answer_as_xnu_namei(self):
        # Real AppKit opens //private/var/db/eligibilityd/eligibility.plist with O_NOFOLLOW_ANY. Enforced, not ignored; absent stays absent.
        with tempfile.TemporaryDirectory() as view:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'x')
            (root/'through').symlink_to('real');(root/'real'/'alias').symlink_to('data')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    #define ANY 0x20000000
    long fd=sys(5,(long)"//real/data",ANY,0,0,0,0,&failed);     /* No symlink anywhere: opens, double slash and all. */
    if(failed||fd<3)return 90;
    if(sys(5,(long)"/through/data",ANY,0,0,0,0,&failed)!=62||!failed)return 91;  /* ELOOP: a symlink midway. */
    if(sys(5,(long)"/real/alias",ANY,0,0,0,0,&failed)!=62||!failed)return 92;    /* ELOOP: a symlink last. */
    if(sys(5,(long)"//real/absent/thing",ANY,0,0,0,0,&failed)!=2||!failed)return 93; /* ENOENT: nothing invented. */
    fd=sys(5,(long)"/through/data",0x100,0,0,0,0,&failed);      /* O_NOFOLLOW only cares about the last component. */
    if(failed||fd<3)return 94;
    if(sys(5,(long)"/real/alias",0x100,0,0,0,0,&failed)!=62||!failed)return 95;
    fd=sys(5,(long)"/real/alias",0,0,0,0,0,&failed);            /* No flag: followed. */
    if(failed||fd<3)return 96;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_faccessat_answers_as_xnu_for_flags_descriptors_and_links(self):
        # Real Xcode asks faccessat(AT_FDCWD,<font folder>,F_OK,AT_EACCESS|AT_SYMLINK_NOFOLLOW) while loading DVTUserInterfaceKit's fonts.
        with tempfile.TemporaryDirectory() as view:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'x')
            (root/'through').symlink_to('real');(root/'real'/'alias').symlink_to('data');(root/'real'/'dangling').symlink_to('absent')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    #define CWD 0xfffffffeUL
    #define NOFOLLOW 0x20
    #define ANY 0x800
    if(sys(466,CWD,(long)"/real/data",0,0x30,0,0,&failed)||failed)return 90;
    if(sys(466,CWD,(long)"/real/absent",0,0x30,0,0,&failed)!=2||!failed)return 91;
    if(sys(466,CWD,(long)"/real/dangling",0,0,0,0,&failed)!=2||!failed)return 92;         /* Followed: its target is absent. */
    if(sys(466,CWD,(long)"/real/dangling",0,NOFOLLOW,0,0,&failed)||failed)return 93;      /* Not followed: the link exists. */
    if(sys(466,CWD,(long)"/through/data",0,NOFOLLOW,0,0,&failed)||failed)return 94;       /* Only the last component is held back. */
    if(sys(466,CWD,(long)"/through/data",0,ANY,0,0,&failed)!=62||!failed)return 95;       /* ELOOP: a symlink midway. */
    if(sys(466,CWD,(long)"/real/alias",0,ANY,0,0,&failed)!=62||!failed)return 96;         /* ELOOP: a symlink last. */
    if(sys(466,CWD,(long)"/real/data",2,0,0,0,&failed)!=30||!failed)return 97;            /* EROFS: this view is read-only. */
    if(sys(466,CWD,(long)"/real/data",4,0,0,0,&failed)||failed)return 98;
    long folder=sys(5,(long)"/real",0,0,0,0,0,&failed);
    if(failed||folder<3)return 99;
    if(sys(466,folder,(long)"data",0,0,0,0,&failed)||failed)return 100;                   /* Relative to an open directory. */
    long file=sys(5,(long)"/real/data",0,0,0,0,0,&failed);
    if(failed||file<3)return 101;
    if(sys(466,file,(long)"data",0,0,0,0,&failed)!=20||!failed)return 102;                /* ENOTDIR */
    if(sys(466,9999,(long)"data",0,0,0,0,&failed)!=9||!failed)return 103;                 /* EBADF */
    if(sys(466,9999,(long)"/real/data",0,0,0,0,&failed)||failed)return 104;               /* An absolute path ignores the descriptor. */
    if(sys(466,CWD,(long)"/real/data",0,0x40,0,0,&failed)!=22||!failed)return 105;        /* EINVAL: AT_SYMLINK_FOLLOW is outside faccessat's mask. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_real_libdispatch_finds_no_persona_and_accepts_the_answer(self):
        # Real AppKit -> UserManagement -> voucher_get_current_persona -> kpersona_get. Measured in the cache: errno other than ESRCH reaches dispatch's crash report.
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    unsigned id=7;unsigned long length=1;
    if(sys(494,4,0,0,(long)&id,(long)&length,0,&failed)!=3||!failed)return 90;   /* ESRCH */
    if(id!=7)return 91;                                                          /* Nothing copied out. */
    if(((unsigned(*)(void))N_voucher_get_current_persona)()!=0xffffffffu)return 92; /* PERSONA_ID_NONE, from real libdispatch. */
    return 42;
}''',['_voucher_get_current_persona'])
        self.assertEqual(result['exitCode'],42)
    def test_persona_operations_this_kernel_cannot_answer_stop_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'persona operation 2 is not implemented'):
            self.guest(RAW+r'''
int main(void){
    int failed=0;
    sys(494,2,0,0,0,0,0,&failed);
    return 42;
}''')
    def test_symlinks_are_seen_as_links_and_real_realpath_resolves_them(self):
        # This kernel used to present no links: lstat reported the target, readlink said EINVAL, so real libc's realpath left a link's path unresolved.
        with tempfile.TemporaryDirectory() as view:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'x')
            (root/'through').symlink_to('real');(root/'real'/'alias').symlink_to('data');(root/'real'/'dangling').symlink_to('absent')
            (root/'absolute').symlink_to('/real/data') # Means the guest's /, as /etc/localtime's target does on a real Mac.
            result=self.guest(RAW+r'''
static int same(const char *a,const char *b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
int main(void){
    int failed=0;
    char status[144];char path[1024];
    #define MODE (*(unsigned short*)(status+4)&0170000)
    if(sys(340,(long)"/real/alias",(long)status,0,0,0,0,&failed)||failed)return 90;
    if(MODE!=0120000)return 91;                                             /* lstat: the link. */
    if(sys(338,(long)"/real/alias",(long)status,0,0,0,0,&failed)||failed)return 92;
    if(MODE!=0100000)return 93;                                             /* stat: its target. */
    if(sys(340,(long)"/real/dangling",(long)status,0,0,0,0,&failed)||failed)return 94; /* The link exists though its target does not. */
    if(sys(338,(long)"/real/dangling",(long)status,0,0,0,0,&failed)!=2||!failed)return 95;
    if(sys(340,(long)"/through/",(long)status,0,0,0,0,&failed)||failed)return 96;
    if(MODE!=0040000)return 97;                                             /* A trailing slash follows. */
    long length=sys(58,(long)"/real/alias",(long)path,sizeof path,0,0,0,&failed);
    if(failed||length!=4||path[0]!='d'||path[3]!='a')return 98;
    path[1]='?';
    if(sys(58,(long)"/real/alias",(long)path,1,0,0,0,&failed)!=1||failed||path[1]!='?')return 99; /* Truncated silently, no terminator. */
    if(sys(58,(long)"/real/data",(long)path,sizeof path,0,0,0,&failed)!=22||!failed)return 100;   /* EINVAL: not a link. */
    if(sys(58,(long)"/real/absent",(long)path,sizeof path,0,0,0,&failed)!=2||!failed)return 101;
    char *(*resolve)(const char*,char*)=(char*(*)(const char*,char*))N_realpath$DARWIN_EXTSN;
    if(!resolve("/through/alias",path)||!same(path,"/real/data"))return 102;  /* Real libc's own walk. */
    if(!resolve("/absolute",path)||!same(path,"/real/data"))return 103;       /* An absolute target stays inside the guest. */
    if(sys(338,(long)"/absolute",(long)status,0,0,0,0,&failed)||failed)return 104;
    if(resolve("/real/dangling",path))return 105;                             /* ENOENT, from real libc. */
    return 42;
}''',['_realpath$DARWIN_EXTSN'],view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fstatat64_answers_as_xnu_for_flags_descriptors_and_links(self):
        # Real Xcode's IDEKit asks fstatat64(AT_FDCWD,"/tmp/IDEApplicationRelaunchInfo/Xcode.txt",&st,AT_SYMLINK_NOFOLLOW) in applicationWillFinishLaunching.
        with tempfile.TemporaryDirectory() as view:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'xyz')
            (root/'through').symlink_to('real');(root/'real'/'alias').symlink_to('data');(root/'real'/'dangling').symlink_to('absent')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    char status[144];
    #define CWD 0xfffffffeUL
    #define MODE (*(unsigned short*)(status+4)&0170000)
    #define SIZE (*(long*)(status+96))
    if(sys(470,CWD,(long)"/real/absent",(long)status,0x20,0,0,&failed)!=2||!failed)return 90;
    if(sys(470,CWD,(long)"/real/data",(long)status,0,0,0,&failed)||failed)return 91;
    if(MODE!=0100000||SIZE!=3)return 92;
    if(sys(470,CWD,(long)"/real/alias",(long)status,0,0,0,&failed)||failed)return 93;
    if(MODE!=0100000)return 94;                                                    /* Followed. */
    if(sys(470,CWD,(long)"/real/alias",(long)status,0x20,0,0,&failed)||failed)return 95;
    if(MODE!=0120000)return 96;                                                    /* AT_SYMLINK_NOFOLLOW: the link. */
    if(sys(470,CWD,(long)"/real/dangling",(long)status,0x20,0,0,&failed)||failed)return 97;
    if(sys(470,CWD,(long)"/real/dangling",(long)status,0,0,0,&failed)!=2||!failed)return 98;
    if(sys(470,CWD,(long)"/through/data",(long)status,0x800,0,0,&failed)!=62||!failed)return 99; /* ELOOP */
    if(sys(470,CWD,(long)"/real/data",(long)status,0x200,0,0,&failed)||failed)return 100;        /* AT_REALDEV */
    if(sys(470,CWD,(long)"/real/data",(long)status,0x40,0,0,&failed)!=22||!failed)return 101;    /* Outside the mask. */
    long folder=sys(5,(long)"/real",0,0,0,0,0,&failed);
    if(failed||folder<3)return 102;
    if(sys(470,folder,(long)"data",(long)status,0,0,0,&failed)||failed)return 103;
    long file=sys(5,(long)"/real/data",0,0,0,0,0,&failed);
    if(failed||file<3)return 104;
    if(sys(470,file,(long)"data",(long)status,0,0,0,&failed)!=20||!failed)return 105;            /* ENOTDIR */
    if(sys(470,9999,(long)"data",(long)status,0,0,0,&failed)!=9||!failed)return 106;             /* EBADF */
    if(sys(470,CWD,(long)"/real/data",8,0,0,0,&failed)!=14||!failed)return 107;                  /* EFAULT */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_a_live_service_stop_pauses_and_retries_the_same_message_on_new_code(self):
        # A WindowServer stop used to end a live run, costing a whole startup. Without a live session a stop still raises, as a result run needs.
        import arm64_ipc,arm64_live,json,threading,time as clock
        class Server:
            def handle(self,message):raise ValueError('needs implementation')
        class Kernel:_call_handler=arm64_ipc.IPCKernel._call_handler
        message=dict(id=7)
        with self.assertRaisesRegex(ValueError,'needs implementation'):Kernel()._call_handler(Server().handle,message)
        with tempfile.TemporaryDirectory() as folder:
            kernel=Kernel();kernel.live_session=arm64_live.LiveSession(folder,lambda:{},{})
            def fix():
                while not os.path.exists(folder+'/stop.json'):clock.sleep(0.05)
                Server.handle=lambda self,received:dict(answered=received['id']) # What a reload does to a class.
                open(folder+'/go','w').close()
            helper=threading.Thread(target=fix);helper.start()
            reply=kernel._call_handler(Server().handle,message);helper.join()
            self.assertEqual(reply,dict(answered=7))
            self.assertIn('needs implementation',json.loads(Path(folder+'/stop.json').read_text())['error'])
    def test_hw_memsize_is_this_machines_real_physical_memory_as_a_u64(self):
        # Real MobileGestalt asks, under GenerativeModels availability.
        total=os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_PHYS_PAGES')
        result=self.guest(rf'''
int main(void){{
    int (*get)(const char*,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctlbyname;
    unsigned long value=0,length=sizeof value;
    if(get("hw.memsize",&value,&length,0,0))return 90;
    if(length!=8)return 91;
    if(value!={total}UL)return 92;
    int mib[2]={{6,24}};
    int (*byid)(int*,unsigned,void*,unsigned long*,void*,unsigned long)=(void*)N_sysctl;
    value=0;length=8;
    if(byid(mib,2,&value,&length,0,0)||value!={total}UL)return 93;
    return 42;
}}''',['_sysctlbyname','_sysctl'])
        self.assertEqual(result['exitCode'],42)
    def test_dyld_objc_class_count_is_answered_by_the_bridge(self):
        # Real objc4 calls it from lookUpImpOrForward. Real libdyld's code needs dyld's gAPIs, absent here: reached in r39 as a NULL read at 0x180465660.
        result=self.guest(r'''
int main(void){
    unsigned count=((unsigned(*)(void))N__dyld_objc_class_count)();
    return count>30000?42:90;
}''',['__dyld_objc_class_count'])
        self.assertEqual(result['exitCode'],42)
    def test_a_signal_during_emulation_stops_after_it_and_never_inside_a_hook(self):
        # ctypes swallows an exception raised in a Unicorn callback, so a raising signal handler made a bridged function run for real (r39).
        import arm64_runner
        error=ValueError('Signal 15 from outside this process; this is a measurement limit')
        seen=[]
        class Machine:
            def emu_stop(self):seen.append('emu_stop')
            def emu_start(self,*args,**kwargs):
                runner.stop_from_outside(error) # As a signal handler would, inside a hook: it must not raise here.
                seen.append('returned from hook')
        runner=arm64_runner.Runner(Machine(),None)
        with self.assertRaisesRegex(ValueError,'measurement limit'):runner.run(1,2,dict(instructions=0),10,10**6)
        self.assertEqual(seen,['emu_stop','returned from hook'])
        with self.assertRaisesRegex(ValueError,'measurement limit'):runner.stop_from_outside(error) # Outside emulation it raises at once.
    def test_the_writable_home_writes_only_where_a_mac_lets_it_and_stays_opt_in(self):
        # Real Xcode, measured in r39: mkdir under /var/root/Library/Caches, its plugin cache there, access to /var/folders/zz/... and /var/tmp/.
        source=RAW+r'''
static int same(const char *a,const char *b,int n){for(int i=0;i<n;i++)if(a[i]!=b[i])return 0;return 1;}
int main(void){
    int failed=0;
    char status[144],data[16];
    #define W(path,flags,mode) sys(5,(long)path,flags,mode,0,0,0,&failed)
    #define SIZE (*(long*)(status+96))
    if(sys(136,(long)"/var/root/Library",0755,0,0,0,0,&failed)||failed)return 90;
    if(sys(136,(long)"/var/root/Library",0755,0,0,0,0,&failed)!=17||!failed)return 91;       /* EEXIST */
    if(sys(136,(long)"/var/root/absent/x",0755,0,0,0,0,&failed)!=2||!failed)return 92;       /* ENOENT */
    long fd=W("/var/root/Library/a",0x602,0644);                                            /* O_RDWR|O_CREAT|O_TRUNC */
    if(failed||fd<3)return 93;
    if(sys(4,fd,(long)"hello",5,0,0,0,&failed)!=5||failed)return 94;
    if(sys(154,fd,(long)"HE",2,0,0,0,&failed)!=2||failed)return 95;                          /* pwrite at 0 keeps the position. */
    if(sys(4,fd,(long)"!",1,0,0,0,&failed)!=1||failed)return 96;
    if(sys(153,fd,(long)data,6,0,0,0,&failed)!=6||!same(data,"HEllo!",6))return 97;
    if(sys(201,fd,3,0,0,0,0,&failed)||failed)return 98;                                      /* ftruncate */
    if(sys(95,fd,0,0,0,0,0,&failed)||failed)return 99;                                       /* fsync */
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 100;
    if(sys(338,(long)"/private/var/root/Library/a",(long)status,0,0,0,0,&failed)||failed||SIZE!=3)return 101; /* /var and /private/var are one. */
    if(W("/var/root/Library/a",0xa00,0644)!=17||!failed)return 102;                         /* O_CREAT|O_EXCL: EEXIST */
    fd=W("/tmp/w",0x201,0644);                                                              /* O_WRONLY|O_CREAT */
    if(failed||fd<3)return 103;
    if(sys(3,fd,(long)data,1,0,0,0,&failed)!=9||!failed)return 104;                          /* Read on write-only: EBADF */
    sys(6,fd,0,0,0,0,0,&failed);
    fd=W("/tmp/w",0,0);
    if(failed||fd<3)return 105;
    if(sys(4,fd,(long)"x",1,0,0,0,&failed)!=9||!failed)return 106;                           /* Write on read-only: EBADF */
    sys(6,fd,0,0,0,0,0,&failed);
    if(sys(128,(long)"/tmp/w",(long)"/var/tmp/moved",0,0,0,0,&failed)||failed)return 107;
    if(sys(33,(long)"/tmp/w",0,0,0,0,0,&failed)!=2||!failed)return 108;
    if(sys(33,(long)"/var/tmp/moved",2,0,0,0,0,&failed)||failed)return 109;                  /* access(W_OK) */
    if(sys(10,(long)"/var/tmp/moved",0,0,0,0,0,&failed)||failed)return 110;
    if(sys(137,(long)"/var/root/Library",0,0,0,0,0,&failed)!=66||!failed)return 111;         /* ENOTEMPTY, Darwin's number. */
    if(sys(33,(long)"/var/folders/zz/zyxvpxvq6csfxvn_n0000000000000/T",2,0,0,0,0,&failed)||failed)return 112;
    /* Everything else stays read-only. */
    if(W("/real/new",0x201,0644)!=30||!failed)return 113;                                   /* EROFS */
    if(W("/real/data",1,0)!=30||!failed)return 114;
    if(sys(136,(long)"/real/dir",0755,0,0,0,0,&failed)!=30||!failed)return 115;
    if(sys(10,(long)"/real/data",0,0,0,0,0,&failed)!=30||!failed)return 116;
    if(sys(128,(long)"/var/root/Library/a",(long)"/real/a",0,0,0,0,&failed)!=30||!failed)return 117;
    if(W("/var/root/../../../real/new",0x201,0644)!=30||!failed)return 118;                 /* .. cannot climb out. */
    if(sys(33,(long)"/real/data",2,0,0,0,0,&failed)!=30||!failed)return 119;
    if(sys(4,77,(long)"x",1,0,0,0,&failed)!=9||!failed)return 120;
    /* The *at calls relative to an open directory, as real CFPreferences makes them. */
    long home=W("/var/root",0x40100000,0);
    if(failed||home<3)return 126;
    if(sys(475,home,(long)"Prefs",0700,0,0,0,&failed)||failed)return 127;
    if(sys(475,home,(long)"Prefs",0700,0,0,0,&failed)!=17||!failed)return 128;
    if(sys(475,9999,(long)"Prefs",0700,0,0,0,&failed)!=9||!failed)return 129;
    long inner=sys(463,home,(long)"Prefs/f",0x201,0644,0,0,&failed);
    if(failed||inner<3)return 130;
    if(sys(475,inner,(long)"x",0700,0,0,0,&failed)!=20||!failed)return 131;                  /* ENOTDIR */
    if(sys(465,home,(long)"Prefs/f",home,(long)"Prefs/g",0,0,&failed)||failed)return 132;    /* renameat */
    if(sys(472,home,(long)"Prefs/g",0,0,0,0,&failed)||failed)return 133;                     /* unlinkat */
    /* A large real file, as real Xcode's 3.3 MB plugin cache: not the output streams' budget. */
    long big=W("/tmp/big",0x201,0644);
    if(failed||big<3)return 143;
    static char large[3*1024*1024];large[sizeof large-1]='z';
    if(sys(4,big,(long)large,sizeof large,0,0,0,&failed)!=(long)sizeof large||failed)return 144;
    sys(6,big,0,0,0,0,0,&failed);
    if(sys(338,(long)"/tmp/big",(long)status,0,0,0,0,&failed)||failed||SIZE!=sizeof large)return 145;
    /* Owner, mode and times on a directory's descriptor, as real CFPreferences does. */
    long made=sys(463,home,(long)"Prefs",0x100100,0,0,0,&failed);                            /* O_DIRECTORY|O_NOFOLLOW */
    if(failed||made<3)return 134;
    if(sys(123,made,0,0,0,0,0,&failed)||failed)return 135;                                   /* fchown */
    if(sys(123,made,-1,-1,0,0,0,&failed)||failed)return 136;
    if(sys(124,made,0700,0,0,0,0,&failed)||failed)return 137;                                /* fchmod */
    if(sys(139,made,0,0,0,0,0,&failed)||failed)return 138;                                   /* futimes */
    long outside=W("/real",0x100000,0);
    if(failed||outside<3)return 139;
    if(sys(123,outside,0,0,0,0,0,&failed)!=30||!failed)return 140;                           /* EROFS */
    if(sys(16,(long)"/real/data",0,0,0,0,0,&failed)!=30||!failed)return 141;
    if(sys(16,(long)"/tmp/absent",0,0,0,0,0,&failed)!=2||!failed)return 142;
    struct{const char *base;unsigned long length;}parts[2]={{"ab",2},{"cde",3}};
    fd=W("/tmp/v",0x201,0644);
    if(failed||fd<3)return 121;
    if(sys(121,fd,(long)parts,2,0,0,0,&failed)!=5||failed)return 122;
    sys(6,fd,0,0,0,0,0,&failed);
    if(sys(338,(long)"/tmp/v",(long)status,0,0,0,0,&failed)||failed||SIZE!=5)return 123;
    fd=W("/tmp/v",0,0);
    if(failed||fd<3)return 124;
    if(sys(121,fd,(long)parts,2,0,0,0,&failed)!=9||!failed)return 125;
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as home:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'x')
            os.environ['LUMENWING_WRITABLE_ROOT']=home
            try:result=self.guest(source,view=view)
            finally:del os.environ['LUMENWING_WRITABLE_ROOT']
            self.assertEqual(result['exitCode'],42)
            self.assertEqual((Path(home)/'private/var/root/Library/a').read_bytes(),b'HEl')
            self.assertEqual((root/'real'/'data').read_bytes(),b'x')
            self.assertFalse((root/'real'/'new').exists())
            os.environ['LUMENWING_WRITABLE_ROOT']=home # A second run must not inherit the first's home.
            try:
                with self.assertRaisesRegex(Exception,'not empty'):self.guest('int main(void){return 42;}',view=view)
            finally:del os.environ['LUMENWING_WRITABLE_ROOT']
        # Without the setting nothing is writable, as before.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'var').mkdir();(Path(view)/'var'/'root').mkdir()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    if(sys(136,(long)"/var/root/Library",0755,0,0,0,0,&failed)!=30||!failed)return 90;
    if(sys(5,(long)"/var/root/a",0x201,0644,0,0,0,&failed)!=30||!failed)return 91;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_every_service_asked_for_is_listed_with_its_answer(self):
        # An absent daemon stops nothing: real libxpc sees error 124. The list is what shows it, whatever the rolling trace drops.
        result=self.guest(r'''
int main(void){
    unsigned port=0,bootstrap=0;
    int (*special)(unsigned,int,unsigned*)=(void*)N_task_get_special_port;
    int (*lookup)(unsigned,const char*,unsigned*)=(void*)N_bootstrap_look_up;
    unsigned self=*(unsigned*)N_mach_task_self_;
    if(special(self,4,&bootstrap))return 90;
    if(lookup(bootstrap,"com.apple.example.absent",&port)!=1102)return 91;
    lookup(bootstrap,"com.apple.example.absent",&port);
    if(lookup(bootstrap,"com.apple.windowserver.active",&port))return 92;
    return 42;
}''',['_task_get_special_port','_bootstrap_look_up','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
        listed={entry['name']:entry for entry in result['serviceLookups']}
        self.assertEqual((listed['com.apple.example.absent']['answer'],listed['com.apple.example.absent']['count']),('absent',2))
        self.assertEqual(listed['com.apple.windowserver.active']['answer'],'provided')
    def test_gethostuuid_is_this_machines_real_identity_through_real_libsystem(self):
        # Real CoreFoundation's by-host preferences ask, once a home exists (r41).
        expected=bytes.fromhex(Path('/etc/machine-id').read_text().strip())
        check=' '.join(f'if(id[{i}]!={b})return {90+i};' for i,b in enumerate(expected))
        result=self.guest(RAW+r'''
int main(void){
    unsigned char id[16]={0};
    long wait[2]={1,0};
    int failed=0;
    if(((int(*)(unsigned char*,const void*))N_gethostuuid)(id,wait))return 80;
    '''+check+r'''
    if(sys(142,(long)id,8,0,0,0,0,&failed)!=14||!failed)return 81;   /* EFAULT: a bad timespec. */
    if(sys(142,8,(long)wait,0,0,0,0,&failed)!=14||!failed)return 82; /* EFAULT: a bad buffer. */
    return 42;
}''',['_gethostuuid'])
        self.assertEqual(result['exitCode'],42)
    def test_dirty_tracking_follows_xnus_flag_rules_through_real_libsystem(self):
        # Real AppKit -> Foundation -> libxpc xpc_transactions_enable, in NSApplication run (r40).
        result=self.guest(RAW+r'''
int main(void){
    int (*track)(int,unsigned)=(void*)N_proc_track_dirty;
    int pid=((int(*)(void))N_getpid)(),failed=0;
    if(sys(336,8,pid,2,1,0,0,&failed)!=22||!failed)return 88;                         /* SET before tracking: EINVAL */
    if(track(pid,1))return 90;                                                        /* PROC_DIRTY_TRACK */
    if(((int(*)(int,unsigned))N_proc_set_dirty)(pid,1))return 89;
    unsigned got=0;
    if(((int(*)(int,unsigned*))N_proc_get_dirty)(pid,&got)||got!=5)return 87;         /* TRACKED and IS_DIRTY */
    if(track(pid,3))return 91;                                                        /* Cumulative, with ALLOW_IDLE_EXIT. */
    if(sys(336,8,pid,1,2,0,0,&failed)!=22||!failed)return 92;                         /* ALLOW_IDLE_EXIT without TRACK */
    if(sys(336,8,pid,1,8,0,0,&failed)!=22||!failed)return 93;                         /* LAUNCH_IN_PROGRESS without TRACK */
    if(sys(336,8,pid,1,0x17,0,0,&failed)!=22||!failed)return 94;                      /* DEFER and DEFER_ALWAYS */
    if(sys(336,8,pid,1,5,0,0,&failed)!=22||!failed)return 95;                         /* DEFER without ALLOW_IDLE_EXIT */
    return 42;
}''',['_proc_track_dirty','_proc_set_dirty','_proc_get_dirty','_getpid'])
        self.assertEqual(result['exitCode'],42)
    def test_o_search_opens_a_directory_for_searching_only(self):
        # Real CFPreferences on /var/root/Library, flags 0x40100000 (r41).
        with tempfile.TemporaryDirectory() as view:
            root=Path(view);(root/'real').mkdir();(root/'real'/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    char data[4];
    long fd=sys(5,(long)"/real",0x40100000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    if(sys(5,(long)"/absent",0x40100000,0,0,0,0,&failed)!=2||!failed)return 91;       /* ENOENT */
    if(sys(5,(long)"/real/data",0x40100000,0,0,0,0,&failed)!=20||!failed)return 92;   /* ENOTDIR */
    fd=sys(5,(long)"/real/data",0x40000000,0,0,0,0,&failed);                          /* O_EXEC on a file. */
    if(failed||fd<3)return 93;
    if(sys(3,fd,(long)data,1,0,0,0,&failed)!=9||!failed)return 94;                    /* EBADF: not opened for reading. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_an_apps_own_xpc_services_are_read_from_its_bundle_and_others_still_stop(self):
        # Real ViewBridge's connection registers Xcode's own frameworks with launchd (r40). They are not in the measured OS list; the bundle on disk says what they hold.
        import arm64_launchd,plistlib
        with tempfile.TemporaryDirectory() as folder:
            app=Path(folder)/'My.app'
            versions=app/'Contents/Frameworks/Kit.framework/Versions/A';service=versions/'XPCServices/one.xpc/Contents';service.mkdir(parents=True)
            (versions.parent/'Current').symlink_to('A')
            (service/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='com.example.one')))
            plugin=app/'Contents/PlugIns/P.ideplugin/Contents';(plugin/'XPCServices/two.xpc').mkdir(parents=True)
            (plugin/'XPCServices/two.xpc/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='com.example.two')))
            staged=Path(folder)/'root'/'Other.framework/Versions/A';(staged/'XPCServices/three.xpc').mkdir(parents=True)
            (staged/'XPCServices/three.xpc/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='com.example.three')))
            class Kernel:
                file_roots=([Path(folder)/'root'],app)
                def record(self,event):pass
            launchd=arm64_launchd.Launchd(Kernel());launchd._measured_xpc_services={}
            launchd.register_embedded_services({f'{staged}/Other':2},800)
            self.assertEqual(list(launchd.pid_domain_services),['com.example.three']);launchd.pid_domain_services.clear()
            target=Path(folder)/'payload/Linked.framework';(target/'XPCServices/four.xpc').mkdir(parents=True) # A root's link leads here; the view knows its real target.
            (target/'XPCServices/four.xpc/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='com.example.four')))
            Kernel.view_allowed=[str(Path(folder)/'payload')]
            launchd.register_embedded_services({f'{target}/Linked':2},800)
            self.assertEqual(list(launchd.pid_domain_services),['com.example.four']);launchd.pid_domain_services.clear();del Kernel.view_allowed
            launchd.register_embedded_services({f'{versions}/Kit':2,f'{plugin}/MacOS/P':2,f'{app}/Contents/Frameworks/Empty.framework/Empty':2},800)
            self.assertEqual(sorted(launchd.pid_domain_services),['com.example.one','com.example.two'])
            self.assertEqual(launchd.pid_domain_services['com.example.one']['bundle'],f'{versions}/XPCServices/one.xpc')
            with self.assertRaisesRegex(ValueError,'outside the measured'):launchd.register_embedded_services({'/elsewhere/X.framework/X':2},800)
    def test_real_amkrtemp_names_an_atomic_temp_file_from_the_sentinel(self):
        # Real Foundation's atomic Data.write -> real amkrtemp -> this sysctl, saving Xcode's plugin cache (r41).
        result=self.guest(r'''
int main(void){
    char *name=((char*(*)(const char*))N__amkrtemp)("/tmp/file");
    if(!name)return 90;
    const char *want="/tmp/file.sb-";
    for(int i=0;want[i];i++)if(name[i]!=want[i])return 91;
    char *again=((char*(*)(const char*))N__amkrtemp)("/tmp/file");
    if(!again)return 92;
    for(int i=0;i<21;i++)if(name[i]!=again[i])return 93;                          /* One sentinel for the run. */
    return 42;
}''',['__amkrtemp'])
        self.assertEqual(result['exitCode'],42)
    def test_a_bad_path_pointer_is_efault_in_any_file_call(self):
        # Real IconServices calls open(NULL) while real SwiftUI draws Xcode's LicenseAgreementView (r40).
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    char status[144];
    if(sys(5,0,0,0,0,0,0,&failed)!=14||!failed)return 90;                 /* open(NULL) */
    if(sys(338,0,(long)status,0,0,0,0,&failed)!=14||!failed)return 91;    /* stat(NULL) */
    if(sys(463,0xfffffffeUL,8,0,0,0,0,&failed)!=14||!failed)return 92;    /* openat, a bad low address. */
    if(sys(136,0,0755,0,0,0,0,&failed)!=14||!failed)return 93;            /* mkdir(NULL) */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_anonymous_shared_mmap_is_zeroed_memory_and_its_tag_follows_xnu(self):
        # Real ImageIO's request, measured in r40 decoding an image for real CoreGraphics: RW, MAP_SHARED|MAP_ANON|MAP_UNIX03, fd = tag 70 | VM_FLAGS_PURGABLE.
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    volatile char *page=(volatile char*)sys(197,0,0x14000,3,0x41001,0x46000002,0,&failed);
    if(failed||!page)return 90;
    if(page[0]||page[0x13fff])return 91;                                    /* Zeroed. */
    page[0x13fff]=9;if(page[0x13fff]!=9)return 92;                          /* Writable. */
    int state=0;
    if(((int(*)(unsigned,unsigned long,int,int*))N_mach_vm_purgable_control)(*(unsigned*)N_mach_task_self_,(unsigned long)page,1,&state))return 93; /* Really purgeable: real ImageIO may ask. */
    if(sys(197,0,16384,3,0x41001,-1,0,&failed)==0||failed)return 94;        /* No tag at all. */
    if(sys(197,0,16384,3,0x41001,0x46000001,0,&failed)!=22||!failed)return 95; /* EINVAL: a bit outside fd's VM flags. */
    return 42;
}''',['_mach_vm_purgable_control','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_anonymous_mmap_with_superpage_flags_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,r'MAP_ANON with VM flags 0x10000'):
            self.guest(RAW+r'''
int main(void){
    int failed=0;sys(197,0,16384,3,0x1002,0x10000,0,&failed);return 42;
}''')
    def test_setting_the_maximum_of_part_of_an_allocation_clips_it_as_xnu_does(self):
        # Real ImageIO's guard page, measured in r40: mach_vm_protect(task, page, 0x4000, TRUE, VM_PROT_NONE).
        result=self.guest(RAW+r'''
#define ALLOCATE ((int(*)(unsigned,unsigned long*,unsigned long,int))N_mach_vm_allocate)
#define PROTECT ((int(*)(unsigned,unsigned long,unsigned long,int,int))N_mach_vm_protect)
#define FREE ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)
int main(void){
    unsigned self=*(unsigned*)N_mach_task_self_;
    unsigned long base=0;
    if(ALLOCATE(self,&base,0xc000,1))return 90;                 /* Three pages. */
    *(volatile char*)base=1;*(volatile char*)(base+0x8000)=3;
    if(PROTECT(self,base+0x4000,0x4000,1,0))return 91;          /* The middle page's maximum: none. */
    if(PROTECT(self,base+0x4000,0x4000,0,3)!=2)return 92;       /* KERN_PROTECTION_FAILURE: the maximum holds. */
    if(PROTECT(self,base,0x4000,0,3))return 93;                 /* Its neighbours are unaffected. */
    if(PROTECT(self,base+0x8000,0x4000,0,3))return 94;
    if(*(volatile char*)base!=1||*(volatile char*)(base+0x8000)!=3)return 95; /* Contents kept across the clip. */
    if(PROTECT(self,base,0xc000,0,1)!=2)return 96;              /* A range over the guard fails too. */
    if(PROTECT(self,base,0xc000,1,3)!=2)return 97;              /* A maximum cannot rise: the middle page's is none. */
    if(PROTECT(self,base+0x4000,0x4000,0,3)!=2)return 101;      /* Refused whole, so nothing changed. */
    if(FREE(self,base,0xc000))return 98;                        /* The clipped pieces free as one range. */
    unsigned long again=base;
    if(ALLOCATE(self,&again,0x4000,0))return 99;                /* The guard does not outlive it. */
    if(PROTECT(self,again,0x4000,0,3))return 100;
    return 42;
}''',['_mach_vm_allocate','_mach_vm_protect','_mach_vm_deallocate','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_task_base_qos_policy_follows_xnu_validation(self):
        # Real CoreFoundation sets it at launch, and logged "CF failed to set QOS policy 0x0; err 46" when this kernel refused.
        result=self.guest(r'''
int main(void){
    int (*set)(unsigned,int,int*,unsigned)=(void*)N_task_policy_set;
    unsigned self=*(unsigned*)N_mach_task_self_;
    int unspecified[2]={0,0},tiers[2]=TIERS,bad[2]={1,0},bad2[2]={0,0x00ff0001};
    if(set(self,8,unspecified,2))return 90;
    if(set(self,8,tiers,2))return 91;
    if(set(self,8,bad,2)!=4)return 92;            /* KERN_INVALID_ARGUMENT */
    if(set(self,8,bad2,2)!=4)return 93;           /* A latency-tier value as a throughput tier. */
    if(set(self,8,unspecified,1)!=4)return 94;    /* Too few values. */
    return 42;
}'''.replace('TIERS','{0x00ff0001,0x00fe0006}'),['_task_policy_set','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)
    def test_code_signing_identity_agrees_with_the_status_this_kernel_reports(self):
        # Real libsystem_coreservices asks CS_OPS_IDENTITY. xnu kern_proc.c: without CS_VALID or CS_DEBUGGED it is EINVAL, and this kernel's status has neither.
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;static char b[64];unsigned status=7;
    long pid=sys(20,0,0,0,0,0,0,&failed);
    if(sys(169,pid,0,(long)&status,4,0,0,&failed)||failed||status)return 90;   /* CS_OPS_STATUS: no flags. */
    if(sys(169,pid,11,(long)b,8,0,0,&failed)!=22||!failed)return 91;           /* CS_OPS_IDENTITY: EINVAL */
    if(sys(169,pid,14,(long)b,64,0,0,&failed)!=22||!failed)return 92;          /* CS_OPS_TEAMID: EINVAL */
    if(sys(169,pid,11,(long)b,7,0,0,&failed)!=34||!failed)return 93;           /* ERANGE comes first. */
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_open_accepts_o_evtonly_as_real_fsevents_asks(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    long fd=sys(5,(long)"/folder",0x8000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    return sys(6,fd,0,0,0,0,0,&failed)==0&&!failed?42:91;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fcntl_nocache_succeeds_and_reading_still_works(self):
        # Real Foundation's Data(contentsOf:) asks this first, as Xcode reads its required-plugins file.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'cached')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static char b[8];
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(sys(92,fd,48,1,0,0,0,&failed)||failed)return 90;
    if(sys(3,fd,(long)b,6,0,0,0,&failed)!=6||failed||b[0]!='c'||b[5]!='d')return 91;
    if(sys(92,fd,48,0,0,0,0,&failed)||failed)return 92;
    if(sys(92,99,48,1,0,0,0,&failed)!=9||!failed)return 93;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fcntl_rdadvise_is_a_hint_and_reading_still_works(self):
        # r58: real CoreNLP asks this as real text selection tokenizes a double-clicked word.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'cached')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static char b[8];static long advice[2]={0,6};
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(sys(92,fd,44,(long)advice,0,0,0,&failed)||failed)return 90;
    if(sys(3,fd,(long)b,6,0,0,0,&failed)!=6||failed||b[0]!='c'||b[5]!='d')return 91;
    if(sys(92,fd,44,0,0,0,0,&failed)!=14||!failed)return 92;
    if(sys(92,99,44,(long)advice,0,0,0,&failed)!=9||!failed)return 93;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fcntl_getpath_returns_the_opened_path(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;char path[1024];
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    if(sys(92,fd,50,(long)path,0,0,0,&failed)||failed)return 91;
    if(path[0]!='/'||path[1]!='d'||path[4]!='a'||path[5])return 92;
    if(sys(92,1,50,(long)path,0,0,0,&failed)!=9||!failed)return 93;  /* A stream has no path. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_packs_what_the_url_enumerator_asks_as_xnu_does(self):
        # Real Xcode's request: common 0xa006060d, directory 4, options 0x25. Layout from xnu vfs_attrlist.c attr_pack_common.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir();(Path(view)/'folder'/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
struct list_t {unsigned short count,reserved;unsigned common,volume,directory,file,fork;};
static int same(const char*a,const char*b){for(;;a++,b++){if(*a!=*b)return 0;if(!*a)return 1;}}
int main(void){
    int failed=0;static unsigned b[64];
    struct list_t list={5,0,0xa006060d,0,4,0,0};
    if(sys(220,(long)"/folder",(long)&list,(long)b,sizeof b,0x25,0,&failed)||failed)return 90;
    /* length, returned 5 words, name ref 2, fsid 2, type, crtime 4, mtime 4, mode, flags, mount status = 22 words,
       a word xnu's fixed size counts for the unpacked error, then "folder\0" padded to 8. */
    if(b[0]!=4*23+8)return 91;
    if(b[1]!=0x8006060d)return 92;                  /* ATTR_CMN_ERROR is neither packed nor returned here. */
    if(b[2]||b[3]!=4||b[4]||b[5])return 93;         /* The directory attribute came back. */
    if((int)b[6]!=4*23-6*4||b[7]!=7)return 94;      /* attrreference_t: offset from itself, length with the NUL. */
    if(!same((char*)&b[6]+(int)b[6],"folder"))return 95;
    if(b[10]!=2)return 96;                          /* VDIR, at the right place: name and fsid before it. */
    if((b[19]&0170000)!=0040000)return 97;          /* ATTR_CMN_ACCESSMASK carries S_IFDIR. */
    if(b[21])return 98;                             /* Not a mount point. */
    if(sys(220,(long)"/",(long)&list,(long)b,sizeof b,0x25,0,&failed)||failed)return 100;
    if(!same((char*)&b[6]+(int)b[6],"/")||b[21]!=1)return 101; /* The root is a mount point. */
    if(sys(220,(long)"/folder/data",(long)&list,(long)b,sizeof b,0x25,0,&failed)||failed)return 102;
    if(b[1]!=0x8006060d||b[3])return 103;           /* A file: no directory attribute, and none claimed. */
    if(b[0]!=4*22+8)return 104;                     /* One word less, "data\0" padded to 8. */
    if(!same((char*)&b[6]+(int)b[6],"data")||b[10]!=1)return 105;
    if((b[19]&0170000)!=0100000)return 106;         /* S_IFREG. */
    static unsigned short_buffer[8];                /* Too short: what fits, with the full size reported (REPORT_FULLSIZE). */
    short_buffer[7]=0x12345678;
    if(sys(220,(long)"/folder",(long)&list,(long)short_buffer,28,0x25,0,&failed)||failed)return 107;
    if(short_buffer[0]!=4*23+8||short_buffer[6]==0||short_buffer[7]!=0x12345678)return 108;
    if(sys(220,(long)"/folder",(long)&list,(long)short_buffer,28,0x21,0,&failed)||failed)return 109;
    if(short_buffer[0]!=28)return 110;              /* Without it: the size copied. */
    if(sys(220,(long)"/folder",(long)&list,(long)short_buffer,3,0x21,0,&failed)!=34||!failed)return 111; /* ERANGE. */
    if(sys(220,(long)"/absent",(long)&list,(long)b,sizeof b,0x25,0,&failed)!=2||!failed)return 112;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_error_is_packed_first_without_returned_attrs(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned b[16];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x20000008,0,0,0,0};
    b[1]=7;
    if(sys(220,(long)"/data",(long)&list,(long)b,sizeof b,1,0,&failed)||failed)return 90;
    return b[0]==12&&b[1]==0&&b[2]==1?42:91;   /* length, error 0, VREG. */
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_object_id_follows_the_type_as_coretext_asks(self):
        # CoreText -> CGFontCreateWithPathAndName asks common 0x2b: name, device, type, object id.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned b[16];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x2b,0,0,0,0};
    if(sys(220,(long)"/folder",(long)&list,(long)b,sizeof b,0,0,&failed)||failed)return 90;
    if(b[0]!=4*7+8)return 91;                      /* length, name ref 2, device, type, object id 2, "folder\0" padded. */
    if(b[1]!=4*6||b[2]!=7)return 92;               /* The name lies after the fixed part, from the reference itself. */
    if(b[4]!=2)return 93;
    if(*(unsigned long*)&b[5]!=INOul)return 94;
    return 42;
}'''.replace('INO',str((Path(view)/'folder').stat().st_ino)),view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_pack_invalid_packs_and_returns_the_error_word(self):
        # Real Xcode's next request: options 0x29, NOFOLLOW|PACK_INVAL_ATTRS|ATTR_CMN_EXTENDED.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir();(Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
static int same(const char*a,const char*b){for(;;a++,b++){if(*a!=*b)return 0;if(!*a)return 1;}}
int main(void){
    int failed=0;static unsigned b[64];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0xa006060d,0,4,0,0};
    b[6]=7;
    if(sys(220,(long)"/folder",(long)&list,(long)b,sizeof b,0x29,0,&failed)||failed)return 90;
    if(b[0]!=4*23+8)return 91;                      /* No gap: the error word is packed. */
    if(b[1]!=0xa006060d||b[3]!=4)return 92;         /* Returned, with everything else asked for. */
    if(b[6])return 93;                              /* The error word itself, right after the returned set. */
    if((int)b[7]!=4*23-7*4||b[8]!=7)return 94;
    if(!same((char*)&b[7]+(int)b[7],"folder"))return 95;
    if(b[11]!=2)return 96;                          /* VDIR, one word later than without PACK_INVAL. */
    if(sys(220,(long)"/data",(long)&list,(long)b,sizeof b,0x29,0,&failed)||failed)return 97;
    if(b[1]!=0xa006060d||b[3])return 98;            /* A file: the directory attribute is neither packed nor returned. */
    if(b[0]!=4*22+8)return 99;
    list.common=0x20000008;                         /* PACK_INVAL requires RETURNED_ATTRS. */
    if(sys(220,(long)"/folder",(long)&list,(long)b,sizeof b,0x29,0,&failed)!=22||!failed)return 100;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_data_protection_is_lacking_as_xnu_answers(self):
        # Real Foundation's file manager asks for only this, options NOFOLLOW, and reads a failure as no protection class.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned b[16];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x40000000,0,0,0,0};
    if(sys(220,(long)"/data",(long)&list,(long)b,8,1,0,&failed)!=22||!failed)return 90; /* EINVAL, with no RETURNED_ATTRS. */
    list.common=0xc0000008;                                                          /* Dropped with it: no room left, not listed. */
    if(sys(220,(long)"/data",(long)&list,(long)b,sizeof b,1,0,&failed)||failed)return 91;
    if(b[0]!=4*7||b[1]!=0x80000008||b[6]!=1)return 92;                               /* length, returned 5, type. */
    b[7]=7;                                                                          /* Under PACK_INVAL: zero, in its place, still not listed. */
    if(sys(220,(long)"/data",(long)&list,(long)b,sizeof b,9,0,&failed)||failed)return 93;
    if(b[0]!=4*8||b[1]!=0x80000008||b[6]!=1||b[7])return 94;
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_real_statfs_reads_the_view_through_the_fast_path(self):
        # Real statfs in 27.2 libsystem is getattrlist asking xnu's fast-statfs attributes, as dirhelper does for "/". All must agree with the raw call.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
static int same(const char*a,const char*b){for(;;a++,b++){if(*a!=*b)return 0;if(!*a)return 1;}}
struct fs {unsigned bsize;int iosize;unsigned long blocks,bfree,bavail,files,ffree;int fsid[2];unsigned owner,type,flags,subtype;char typename_[16],on[1024],from[1024];unsigned flagsext,reserved[7];};
int main(void){
    static struct fs s;int failed=0;static unsigned b[64];
    if(((int(*)(const char*,struct fs*))N_statfs)("/",&s))return 90;
    if(!same(s.on,"/"))return 91;                                /* dirhelper checks exactly this. */
    if(!same(s.typename_,"macrun")||!same(s.from,"macrun-view"))return 92;
    if(s.flags!=0x1001||s.type||s.subtype||s.owner)return 93;
    if(((int(*)(const char*,struct fs*))N_statfs)("/absent",&s)!=-1)return 94;
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x80000004,0x8078d001,0,0,0};
    if(sys(220,(long)"/",(long)&list,(long)b,sizeof b,1,0,&failed)||failed)return 95;
    if(b[1]!=0x80000004||b[2]!=0x78d001)return 96;               /* Packed attributes; ATTR_VOL_INFO is never returned. */
    /* length, returned 5, fsid 2, type, mount point ref 2, flags, device ref 2, ext flags, type name ref 2, subtype, owner */
    if(b[7]!=0||b[8]!=0)return 97;                               /* fsid val[1], ATTR_VOL_FSTYPE. */
    if(!same((char*)&b[9]+(int)b[9],"/")||b[10]!=2)return 99;
    if(b[11]!=0x1001)return 100;
    if(!same((char*)&b[12]+(int)b[12],"macrun-view")||b[13]!=12)return 101;
    if(b[14])return 102;
    if(!same((char*)&b[15]+(int)b[15],"macrun")||b[16]!=7)return 103;
    if(b[17]||b[18])return 104;
    static unsigned real[64];                                    /* FSOPT_RETURN_REALDEV, as dirhelper's real call: this view has no stacking, so the same. */
    if(sys(220,(long)"/",(long)&list,(long)real,sizeof real,0x201,0,&failed)||failed)return 105;
    if(real[0]!=b[0])return 106;
    for(unsigned i=0;i<b[0]/4;i++)if(real[i]!=b[i])return 107;
    return 42;
}''',['_statfs'],view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_no_firmlink_path_is_the_path_in_a_view_with_none(self):
        # Real FSEvents asks this of each watched root: RETURNED_ATTRS and ATTR_CMNEXT_NOFIRMLINKPATH, options ATTR_CMN_EXTENDED.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir();(Path(view)/'folder'/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
static int same(const char*a,const char*b){for(;;a++,b++){if(*a!=*b)return 0;if(!*a)return 1;}}
int main(void){
    int failed=0;static unsigned b[256];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x80000000,0,0,0,0x20};
    if(sys(220,(long)"/",(long)&list,(long)b,sizeof b,0x20,0,&failed)||failed)return 90;
    if(b[1]!=0x80000000||b[5]!=0x20)return 91;                 /* The fork word of the returned set. */
    if(!same((char*)&b[6]+(int)b[6],"/")||b[7]!=2)return 92;
    if(sys(220,(long)"/folder/data",(long)&list,(long)b,sizeof b,0x20,0,&failed)||failed)return 93;
    if(!same((char*)&b[6]+(int)b[6],"/folder/data"))return 94;
    if(b[0]!=4*8+16)return 95;                                 /* length, returned 5, ref 2, "/folder/data" with its NUL padded to 16. */
    if(sys(220,(long)"/",(long)&list,(long)b,sizeof b,0,0,&failed)!=22||!failed)return 96; /* EINVAL without FSOPT_ATTR_CMN_EXTENDED. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlist_with_other_options_stops_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            with self.assertRaisesRegex(runtime.ExecutionBlocked,r'getattrlist options 0x801 are not implemented'):
                self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned b[16];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x80000008,0,0,0,0};
    sys(220,(long)"/data",(long)&list,(long)b,sizeof b,0x801,0,&failed);
    return 42;
}''',view=view)
    def test_shared_cache_contains_path_answers_for_the_real_cache(self):
        result=self.guest(r'''
#define HAS ((_Bool(*)(const char*))N__dyld_shared_cache_contains_path)
int main(void){
    if(!HAS("/usr/lib/libSystem.B.dylib"))return 90;
    if(!HAS("/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit"))return 91;
    if(!HAS("/System/Library/Frameworks/AppKit.framework/AppKit"))return 92;        /* The link spelling, as dlopen takes it. */
    if(HAS("/System/Library/Frameworks/AppKit.framework/Versions/B/AppKit"))return 93; /* That version does not exist. */
    if(HAS("/usr/lib/libnot-a-real-library.dylib"))return 94;
    return 42;
}''',['__dyld_shared_cache_contains_path'])
        self.assertEqual(result['exitCode'],42)
    def test_find_unwind_sections_reports_the_real_image_sections(self):
        result=self.guest(r'''
struct sections {void*mh;void*dwarf;unsigned long dwarf_length;void*compact;unsigned long compact_length;};
struct info {const char*path;void*base;const char*name;void*address;};
int main(void){
    struct sections s={0};struct info i={0};
    if(!((int(*)(void*,struct info*))N_dladdr)((void*)N_qsort,&i))return 90;
    if(!((_Bool(*)(void*,struct sections*))N__dyld_find_unwind_sections)((void*)N_qsort,&s))return 91;
    if(s.mh!=i.base)return 92;
    if(!s.compact||!s.compact_length)return 93;      /* Real libsystem_c has __unwind_info. */
    if((char*)s.compact<(char*)s.mh)return 94;
    if(*(unsigned*)s.compact!=1)return 95;           /* unwind_info_section_header.version */
    struct sections t={0};
    /* A signed-looking pointer is stripped first. */
    if(!((_Bool(*)(void*,struct sections*))N__dyld_find_unwind_sections)((void*)(N_qsort|(0x12UL<<56)),&t)||t.compact!=s.compact)return 96;
    if(((_Bool(*)(void*,struct sections*))N__dyld_find_unwind_sections)((void*)0x10,&t))return 97;
    return 42;
}''',['_dladdr','_qsort','__dyld_find_unwind_sections'])
        self.assertEqual(result['exitCode'],42)
    def test_real_libunwind_walks_a_stack_through_a_cached_image(self):
        # Real _Unwind_Backtrace from a comparator called by real qsort: it must pass through real libsystem_c.
        result=self.guest(r'''
struct info {const char*path;void*base;const char*name;void*address;};
static void *wanted;static volatile int frames,through;
static int visit(void*context,void*unused){
    unsigned long ip=((unsigned long(*)(void*))N__Unwind_GetIP)(context);struct info i={0};
    frames++;
    if(ip&&((int(*)(void*,struct info*))N_dladdr)((void*)ip,&i)&&i.base==wanted)through++;
    return 0;
}
static volatile int walked;
static int compare(const void*a,const void*b){
    if(!walked){walked=1;((int(*)(void*,void*))N__Unwind_Backtrace)(visit,0);}
    return *(const int*)a-*(const int*)b;
}
int main(void){
    struct info i={0};
    ((int(*)(void*,struct info*))N_dladdr)((void*)N_qsort,&i);wanted=i.base;
    static int list[]={3,1,2};
    ((void(*)(void*,unsigned long,unsigned long,int(*)(const void*,const void*)))N_qsort)(list,3,4,compare);
    if(!walked)return 90;
    if(frames<3)return 91;
    if(!through)return 92;
    return list[0]==1&&list[2]==3?42:93;
}''',['_dladdr','_qsort','__Unwind_Backtrace','__Unwind_GetIP'])
        self.assertEqual(result['exitCode'],42)
    def test_a_real_objc_throw_searches_the_stack_and_reaches_the_uncaught_handler(self):
        # Real objc_exception_throw -> real __cxa_throw -> real libunwind phase 1 finds no handler -> objc's terminate handler -> ours.
        result=self.guest(r'''
static void *thrown;
static void uncaught(void*exception){((void(*)(int))N__exit)(exception==thrown?42:91);}
int main(void){
    ((void*(*)(void(*)(void*)))N_objc_setUncaughtExceptionHandler)(uncaught);
    thrown=((void*(*)(void*,unsigned long))N_class_createInstance)(((void*(*)(const char*))N_objc_getClass)("NSObject"),0);
    if(!thrown)return 90;
    ((void(*)(void*))N_objc_exception_throw)(thrown);
    return 92;
}''',['_objc_setUncaughtExceptionHandler','_objc_exception_throw','_class_createInstance','_objc_getClass','__exit'])
        self.assertEqual(result['exitCode'],42)
    def test_getattrlistbulk_packs_the_input_method_listing_real_appkit_asks_for(self):
        # common 0x82079e0b, file 0x22d: the exact request real AppKit's first event pull sends for /System/Library/Input Methods.
        with tempfile.TemporaryDirectory() as view:
            folder=Path(view)/'folder';folder.mkdir();(folder/'data').write_bytes(b'hello');(folder/'sub').mkdir()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned char b[4096];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x82079e0b,0,0,0x22d,0};
    long fd=sys(5,(long)"/folder",0x1000000|0x100000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    long n=sys(461,fd,(long)&list,(long)b,sizeof b,8,0,&failed);
    if(failed||n!=2)return 91;
    unsigned*w=(unsigned*)b;                                         /* "data": a file first. */
    if(w[1]!=0x82079e0b||w[4]!=0x22d)return 92;                      /* The file attributes are in the returned set. */
    /* length, 5 returned words, name ref 8, devid, type, crtime 16, mtime 16, ctime 16, atime 16, uid, gid, mode, flags, fileid 8 */
    unsigned char*at=b+4+20+8+4;
    if(*(unsigned*)at!=1)return 93;                                  /* VREG */
    at+=4+64+4+4;
    if((*(unsigned*)at&0170000)!=0100000)return 94;                  /* The mode, in place. */
    at+=4+4+8;
    if(*(unsigned*)at!=1)return 95;                                  /* Link count. */
    at+=4+8+4+4;
    if(*(long*)at!=5)return 96;                                      /* Data length: five bytes. */
    w=(unsigned*)(b+w[0]);                                           /* "sub": a directory. */
    if(w[1]!=0x82079e0b||w[4])return 97;                             /* No file attributes for a directory. */
    return 42;
}''',view=view)
        self.assertEqual(result['exitCode'],42)

    def test_getattrlistbulk_lists_a_directory_as_xnu_packs_it(self):
        # Real Xcode's URL enumerator lists /System/Library/Frameworks this way. Layout from xnu vfs_attrlist.c.
        with tempfile.TemporaryDirectory() as view:
            folder=Path(view)/'folder';folder.mkdir();(folder/'sub').mkdir();(folder/'data').write_bytes(b'x');(folder/'link').symlink_to('data')
            result=self.guest(RAW+r'''
static int same(const char*a,const char*b){for(;;a++,b++){if(*a!=*b)return 0;if(!*a)return 1;}}
int main(void){
    int failed=0;static unsigned char b[4096];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0xa006060d,0,4,0,0};
    long fd=sys(5,(long)"/folder",0x1000000|0x100000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    long n=sys(461,fd,(long)&list,(long)b,sizeof b,8,0,&failed);    /* PACK_INVAL_ATTRS. */
    if(failed||n!=3)return 91;                                       /* Not "." or "..". */
    static const char *names[]={"data","link","sub"};static const unsigned types[]={1,5,2},extra[]={0,0,4},modes[]={0100000,0120000,040000};
    unsigned char*at=b;
    for(int i=0;i<3;i++){
        unsigned*w=(unsigned*)at;
        if(w[0]&7)return 92;                                         /* Each entry is aligned to 8. */
        if(w[1]!=0xa006060d||w[3]!=extra[i])return 93;               /* The directory attribute only for the directory. */
        if(w[6])return 94;                                           /* The error word. */
        if(!same((char*)&w[7]+(int)w[7],names[i]))return 95;
        if(w[11]!=types[i])return 96;                                /* A link is reported as a link: never followed. */
        if((w[20]&0170000)!=modes[i])return 97;
        at+=w[0];
    }
    if(sys(461,fd,(long)&list,(long)b,sizeof b,8,0,&failed)!=0||failed)return 98; /* The end: 0, no error. */
    if(sys(199,fd,0,0,0,0,0,&failed)!=0||failed)return 99;           /* Rewinding restarts it, as xnu's offset rule does. */
    if(sys(461,fd,(long)&list,(long)b,sizeof b,8,0,&failed)!=3)return 100;
    sys(199,fd,0,0,0,0,0,&failed);
    if(sys(461,fd,(long)&list,(long)b,12,8,0,&failed)!=34||!failed)return 101; /* ERANGE: not one entry fits. */
    static unsigned char one[132];
    long first=sys(461,fd,(long)&list,(long)one,sizeof one,8,0,&failed);
    if(failed||first!=1)return 102;                                  /* One fits; the next waits. */
    if(sys(461,fd,(long)&list,(long)b,sizeof b,8,0,&failed)!=2)return 103;
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} bad={5,0,0x8,0,0,0,0};
    sys(199,fd,0,0,0,0,0,&failed);
    if(sys(461,fd,(long)&bad,(long)b,sizeof b,0,0,&failed)!=22||!failed)return 104; /* EINVAL: the name and returned set are required. */
    if(sys(461,99,(long)&list,(long)b,sizeof b,0,0,&failed)!=9||!failed)return 105;
    long file=sys(5,(long)"/folder/data",0x1000000,0,0,0,0,&failed);
    if(sys(461,file,(long)&list,(long)b,sizeof b,0,0,&failed)!=20||!failed)return 106; /* ENOTDIR */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_getattrlistbulk_with_file_attributes_stops_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'folder').mkdir()
            with self.assertRaisesRegex(runtime.ExecutionBlocked,r'getattrlistbulk common=0x80000009 directory=0x0 file=0x2 fork=0x0 options=0x0 is not implemented'):
                self.guest(RAW+r'''
int main(void){
    int failed=0;static unsigned char b[512];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0x80000009,0,0,2,0};
    long fd=sys(5,(long)"/folder",0x1000000|0x100000,0,0,0,0,&failed);
    sys(461,fd,(long)&list,(long)b,sizeof b,0,0,&failed);
    return 42;
}''',view=view)
    def test_a_directory_listing_overlays_every_library_root(self):
        # One guest directory, parts of it in two roots: both show, and the earlier root wins a shared name.
        import arm64_mach
        with tempfile.TemporaryDirectory() as first,tempfile.TemporaryDirectory() as second:
            for root,names in ((first,('a','shared')),(second,('b','shared'))):
                (Path(root)/'dir').mkdir()
                for name in names:(Path(root)/'dir'/name).write_text(root)
            (Path(first)/'dir'/'shared').write_text('first')
            class View:
                file_roots=([first,second],None);view_allowed=[os.path.realpath(first),os.path.realpath(second)]
                view_directories=arm64_mach.MachVM.view_directories;directory_listing=arm64_mach.MachVM.directory_listing;bundle_child=arm64_mach.MachVM.bundle_child
            entry=dict(path='/dir',host=os.path.realpath(first+'/dir'))
            names=[item[0] for item in View().directory_listing(entry)]
            self.assertEqual(names,['.','..','a','b','shared'])
            self.assertEqual(Path(entry['children']['shared']).read_text(),'first')
            self.assertEqual(Path(entry['children']['b']).parent.parent.resolve(),Path(second).resolve())
    def test_folders_above_the_app_bundle_exist_and_show_only_the_way_down(self):
        # libc's realpath asks getattrlist(common 0x2b) of each component: real Xcode got ENOENT for /root, so no path in its own bundle could resolve.
        import arm64_mach
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as host:
            app=Path(host)/'apps'/'My.app';(app/'Contents').mkdir(parents=True);(Path(host)/'apps'/'private').write_text('x');(Path(host)/'other').mkdir()
            (Path(view)/'usr').mkdir()
            class View:
                file_roots=([view],app);main_path=None
                host_path=arm64_mach.MachVM.host_path;bundle_child=arm64_mach.MachVM.bundle_child;link_at=arm64_mach.MachVM.link_at;view_candidates=arm64_mach.MachVM.view_candidates;absolute_link_target=arm64_mach.MachVM.absolute_link_target;view_directories=arm64_mach.MachVM.view_directories;directory_listing=arm64_mach.MachVM.directory_listing
            guest=View();apps=str(app.parent)
            self.assertEqual(guest.host_path(apps),os.path.realpath(apps))
            self.assertEqual(guest.host_path('/'+apps.lstrip('/').replace('/','//')),os.path.realpath(apps)) # As namei, extra slashes change nothing.
            self.assertEqual(guest.host_path(str(app)),os.path.realpath(app))
            self.assertIsNone(guest.host_path(apps+'/private'))    # Beside the bundle: still not in the view.
            self.assertIsNone(guest.host_path(host+'/other'))
            self.assertIsNone(guest.host_path(str(app)+'/absent')) # Inside, absent: absent.
            self.assertIsNone(guest.bundle_child(str(app)))        # The bundle itself lists normally.
            names=[item[0] for item in guest.directory_listing(dict(path=apps,host=guest.host_path(apps)))]
            self.assertEqual(names,['.','..','My.app'])
            names=[item[0] for item in guest.directory_listing(dict(path='/',host=guest.host_path('/')))]
            self.assertEqual(names,['.','..',*sorted([str(app).split('/')[1],'usr'])])
    def test_mmap_shares_a_read_only_file_of_any_size_as_real_icu_asks(self):
        # libicucore's real call: PROT_READ, MAP_SHARED|MAP_UNIX03 on /usr/share/icu's 36 MB file. Here 40 MB, sparse, so the test costs no disk.
        with tempfile.TemporaryDirectory() as view:
            path=Path(view)/'data'
            with open(path,'wb') as stream:
                stream.truncate(40*1024*1024+100)
                stream.seek(0);stream.write(b'HEAD')
                stream.seek(32*1024*1024);stream.write(b'DEEP')
                stream.seek(40*1024*1024+96);stream.write(b'TAIL')
            before=path.read_bytes()
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;unsigned long size=40UL*1024*1024+100,span=40UL*1024*1024+16384;
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    volatile char*a=(volatile char*)sys(197,0,size,1,0x40001,fd,0,&failed);
    if(failed)return 91;
    if(*(volatile unsigned*)a!=0x44414548)return 92;                                /* "HEAD" */
    if(*(volatile unsigned*)(a+32*1024*1024)!=0x50454544)return 93;                 /* "DEEP", past any copy limit */
    if(*(volatile unsigned*)(a+size-4)!=0x4c494154)return 94;                       /* "TAIL" */
    for(unsigned long at=size;at<span;at+=4093)if(a[at])return 95;                  /* Past the end of the file, in its last page: zero, no fault. */
    if(a[span-1])return 96;
    volatile char*b=(volatile char*)sys(197,0,4,1,0x40002,fd,0,&failed);            /* A private mapping shows the same bytes. */
    if(failed||*(volatile unsigned*)b!=0x44414548)return 97;
    unsigned self=*(unsigned*)N_mach_task_self_;
    #define PROTECT ((int(*)(unsigned,unsigned long,unsigned long,int,int))N_mach_vm_protect)
    if(PROTECT(self,(unsigned long)a,16384,0,3)!=2)return 98;                       /* KERN_PROTECTION_FAILURE: shared and read-only has no write. */
    if(PROTECT(self,(unsigned long)b,16384,0,3))return 99;                          /* Private may: writes go to a private copy. */
    *(volatile unsigned*)b=0x21212121;
    if(*(volatile unsigned*)a!=0x44414548)return 100;                               /* Not seen through the shared mapping. */
    if(sys(73,(long)a,size,0,0,0,0,&failed)||failed)return 101;
    if(sys(73,(long)b,4,0,0,0,0,&failed)||failed)return 102;
    volatile char*c=(volatile char*)sys(197,0,size,1,0x40001,fd,0,&failed);         /* Mapping it again still works. */
    if(failed||*(volatile unsigned*)c!=0x44414548)return 103;
    return 42;
}''',['_mach_task_self_','_mach_vm_protect'],view=view)
            self.assertEqual(result['exitCode'],42)
            self.assertEqual(path.read_bytes(),before)                                      # The host file was never written.
    def test_mmap_writable_or_anonymous_shared_stops_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(bytes(100))
            with self.assertRaisesRegex(runtime.ExecutionBlocked,r'mmap MAP_SHARED with protection 0x3 anonymous=False is not implemented'):
                self.guest(RAW+r'''
int main(void){
    int failed=0;long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    sys(197,0,100,3,0x40001,fd,0,&failed);return 42;
}''',view=view)
    def test_unlinkat_removes_a_directory_and_refuses_a_symlink_when_asked(self):
        # Real libsystem_sandbox under real lsd: AT_REMOVEDIR, with AT_SYMLINK_NOFOLLOW_ANY. /tmp is a link on a Mac.
        source=RAW+r'''
int main(void){
    int failed=0;
    if(sys(136,(long)"/private/tmp/d",0755,0,0,0,0,&failed)||failed)return 90;
    long e=sys(472,-2,(long)"/tmp/d",0x880,0,0,0,&failed);
    if(!failed||e!=62)return 91;                                     /* ELOOP: a link in the path. */
    failed=0;if(sys(472,-2,(long)"/private/tmp/d",0x880,0,0,0,&failed)||failed)return 92;
    long gone=sys(472,-2,(long)"/private/tmp/d",0x80,0,0,0,&failed);
    if(!failed||gone!=2)return 93;                                   /* It went. */
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as home:
            os.environ['LUMENWING_WRITABLE_ROOT']=home
            try:result=self.guest(source,view=view)
            finally:del os.environ['LUMENWING_WRITABLE_ROOT']
            self.assertEqual(result['exitCode'],42,result.get('error'))
    def test_mmap_shared_writable_in_the_home_writes_the_real_file(self):
        # Real IconServices' icon store index. O_RDWR|O_CREAT in the writable home, extended by a write, then mapped shared: a store through the mapping is in the file, and a change to the file shows in the mapping.
        source=RAW+r'''
int main(void){
    int failed=0;static char zero[20000];
    long fd=sys(5,(long)"/tmp/index",0x202,0644,0,0,0,&failed);if(failed)return 90;
    if(sys(4,fd,(long)zero,20000,0,0,0,&failed)!=20000||failed)return 91;
    char *map=(char*)sys(197,0,20000,3,1,fd,0,&failed);if(failed)return 92;
    if(map[0]||map[19999])return 93;
    map[3]='Q';map[19999]='Z';
    char back[4];if(sys(153,fd,(long)back,4,0,0,0,&failed)!=4||failed||back[3]!='Q')return 94;  /* pread sees the store. */
    char put='M';if(sys(154,fd,(long)&put,1,7,0,0,&failed)!=1||failed)return 95;
    if(map[7]!='M')return 96;                                                                  /* The mapping sees the file. */
    if(sys(73,(long)map,20000,0,0,0,0,&failed)||failed)return 97;
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view,tempfile.TemporaryDirectory() as home:
            os.environ['LUMENWING_WRITABLE_ROOT']=home
            try:result=self.guest(source,view=view)
            finally:del os.environ['LUMENWING_WRITABLE_ROOT']
            self.assertEqual(result['exitCode'],42,result.get('error'))
            data=(Path(home)/'private/tmp/index').read_bytes()
            self.assertEqual((data[3],data[7],data[19999]),(ord('Q'),ord('M'),ord('Z')))
    def test_mmap_resilient_media_maps_a_private_file_and_refuses_anonymous(self):
        # libFontParser's real call: PROT_READ, MAP_PRIVATE|MAP_RESILIENT_MEDIA|MAP_UNIX03 on a font file.
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'font').write_bytes(b'FONT'+bytes(20000))
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;
    long fd=sys(5,(long)"/font",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    long at=sys(197,0,20004,1,0x44002,fd,0,&failed);
    if(failed)return 91;
    if(*(volatile unsigned*)at!=0x544e4f46)return 92;       /* "FONT" */
    if(sys(197,0,16384,3,0x45002,-1,0,&failed)!=22||!failed)return 93; /* EINVAL with MAP_ANON. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fgetattrlist_describes_the_read_only_view_truthfully(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;unsigned buffer[10];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,0,0x80024000,0,0,0};
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    if(sys(228,fd,(long)&list,(long)buffer,40,0,0,&failed)||failed)return 91;
    if(buffer[0]!=40)return 92;                     /* Length. */
    if(buffer[1]!=0x1001)return 93;                 /* MNT_RDONLY|MNT_LOCAL. */
    if(!(buffer[2]&0x100)||!(buffer[6]&0x100))return 94; /* Case sensitive, and marked valid. */
    if(buffer[6]&0x400)return 95;                   /* A capability not stated stays not valid. */
    if(buffer[3]||buffer[7])return 96;              /* Interfaces: nothing claimed. */
    if(sys(228,99,(long)&list,(long)buffer,40,0,0,&failed)!=9||!failed)return 97; /* EBADF. */
    return 42;
}''',view=view)
            self.assertEqual(result['exitCode'],42)
    def test_fgetattrlist_with_other_attributes_stops_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'x')
            with self.assertRaisesRegex(runtime.ExecutionBlocked,r'fgetattrlist size=40 common=0x1 volume=0x0 .* is not implemented'):
                self.guest(RAW+r'''
int main(void){
    int failed=0;unsigned buffer[10];
    struct {unsigned short count,reserved;unsigned common,volume,directory,file,fork;} list={5,0,1,0,0,0,0};
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    sys(228,fd,(long)&list,(long)buffer,40,0,0,&failed);
    return 42;
}''',view=view)
    def test_image_path_containing_address_names_the_real_image_or_null(self):
        result=self.guest(r'''
int main(void){
    const char*(*path)(const void*)=(void*)N_dyld_image_path_containing_address;
    const char *here=path((void*)N_dyld_image_path_containing_address);
    if(!here)return 90;
    int found=0;
    for(const char *p=here;*p;p++)if(p[0]=='l'&&p[1]=='i'&&p[2]=='b'&&p[3]=='d'&&p[4]=='y'&&p[5]=='l'&&p[6]=='d')found=1;
    if(!found)return 91;
    if(path((void*)8))return 92;
    return 42;
}''',['_dyld_image_path_containing_address'])
        self.assertEqual(result['exitCode'],42)
    def test_read_only_files_read_stat_seek_and_refuse_writes(self):
        with tempfile.TemporaryDirectory() as view:
            (Path(view)/'data').write_bytes(b'hello world')
            result=self.guest(RAW+r'''
int main(void){
    int failed=0;char buffer[16];unsigned char info[144];
    long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);
    if(failed||fd<3)return 90;
    if(sys(3,fd,(long)buffer,5,0,0,0,&failed)!=5||failed)return 91;
    if(buffer[0]!='h'||buffer[4]!='o')return 92;
    if(sys(3,fd,(long)buffer,5,0,0,0,&failed)!=5||buffer[1]!='w')return 93;  /* Position advanced. */
    if(sys(153,fd,(long)buffer,5,6,0,0,&failed)!=5||buffer[0]!='w')return 94; /* pread keeps position. */
    if(sys(199,fd,0,0,0,0,0,&failed)!=0||failed)return 95;                    /* lseek. */
    if(sys(339,fd,(long)info,0,0,0,0,&failed)||failed)return 96;
    if(*(long*)(info+96)!=11)return 97;                                       /* st_size. */
    if(!(*(unsigned short*)(info+4)&0100000))return 98;                       /* S_IFREG. */
    if(sys(6,fd,0,0,0,0,0,&failed)||failed)return 99;
    if(sys(6,fd,0,0,0,0,0,&failed)!=9||!failed)return 100;                    /* Closed: EBADF. */
    if(sys(5,(long)"/data",1,0,0,0,0,&failed)!=30||!failed)return 101;        /* O_WRONLY: EROFS. */
    if(sys(5,(long)"/new",0x201,0,0,0,0,&failed)!=30||!failed)return 102;     /* O_CREAT: EROFS. */
    if(sys(5,(long)"/absent",0,0,0,0,0,&failed)!=2||!failed)return 103;       /* ENOENT. */
    if(sys(338,(long)"/data",(long)info,0,0,0,0,&failed)||failed)return 104;
    if(*(long*)(info+96)!=11)return 105;
    return 42;
}''',view=view)
        self.assertEqual(result['exitCode'],42)
    def test_identity_and_kernel_answers_are_the_hosts_real_ones(self):
        result=self.guest(RAW+r'''
int main(void){
    int failed=0;unsigned info[8];
    return (int)sys(24,0,0,0,0,0,0,&failed)==EXPECTED?42:90;
}'''.replace('EXPECTED',str(os.getuid())))
        self.assertEqual(result['exitCode'],42)
    def test_pacga_is_a_stable_keyed_hash_with_a_clear_low_half(self):
        result=self.guest(r'''
static unsigned long pacga(unsigned long a,unsigned long b){unsigned long out;__asm__("pacga %0,%1,%2":"=r"(out):"r"(a),"r"(b));return out;}
int main(void){
    unsigned long first=pacga(5,7),again=pacga(5,7),other=pacga(6,7),modifier=pacga(5,8);
    if(first!=again)return 90;
    if(first&0xffffffffUL)return 91;
    if(first==other||first==modifier)return 92;
    return 42;
}'''.replace('static unsigned long pacga','__attribute__((target("branch-protection=none"))) static unsigned long pacga'))
        self.assertEqual(result['exitCode'],42)
    def test_guest_cpu_exception_is_reported_not_swallowed(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked,'Guest CPU exception 7'):
            self.guest('int main(void){__asm__("brk #1");return 42;}')
    def test_image_enumeration_and_load_notifications_are_consistent(self):
        result=self.guest(r'''
static int seen;
static void on_load(unsigned count,const void*const*headers,const char*const*paths){seen+=count;}
int main(void){
    unsigned(*count)(void)=(void*)N__dyld_image_count;
    const void*(*header)(unsigned)=(void*)N__dyld_get_image_header;
    const char*(*name)(unsigned)=(void*)N__dyld_get_image_name;
    void(*observe)(void*)=(void*)N__dyld_register_for_bulk_image_loads;
    unsigned total=count();
    if(total<5)return 90;
    if(header(0)!=(void*)0x100000000UL)return 91;  /* The main executable is first. */
    if(name(0)[0]!='/')return 92;
    if(header(total))return 93;                    /* Past the end. */
    observe(on_load);
    if((unsigned)seen!=total)return 94;            /* Delivered at registration. */
    return 42;
}''',['__dyld_image_count','__dyld_get_image_header','__dyld_get_image_name','__dyld_register_for_bulk_image_loads'])
        self.assertEqual(result['exitCode'],42)
    def test_native_malloc_failure_under_a_small_budget_is_a_real_null(self):
        # Its 128 MiB region reservation is refused, so the guest sees NULL rather than a fake block.
        result=self.guest(r'''
int main(void){return ((void*(*)(unsigned long))N_malloc)(100000)?90:42;}''',['_malloc'],memory_mb=128)
        self.assertEqual(result['exitCode'],42)
        self.assertIn(6,[t.get('return') for t in result['machTraps'] if t.get('number')==-15]) # KERN_RESOURCE_SHORTAGE.
    def test_native_runtime_requires_the_explicit_modes(self):
        with self.assertRaisesRegex(ValueError,'requires a shared cache and unsigned-PAC'):
            runtime.run_image('/bin/true',native_runtime=True)

if __name__=='__main__':unittest.main(verbosity=2)
