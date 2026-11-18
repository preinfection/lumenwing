"""openat (BSD 463) through Apple's REAL 27.2 libsystem_kernel openat and read, on the read-only view.
Patch for Claude 2's arm64_mach.py; reached by SkyLight's os_log_create (_os_trace_read_file_at)."""
import importlib.util, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
spec = importlib.util.spec_from_file_location('experiment', ROOT / 'wsl/arm64-experiment.py')
runtime = importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
SYSTEM = '/usr/lib/libSystem.B.dylib'
BASE = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld']


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class OpenAt(unittest.TestCase):
    def test_real_openat_resolves_against_a_directory_descriptor_and_reports_xnu_errors(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            defines = ''.join(f'#define N{n} {cache.lookup(SYSTEM, n):#x}ULL\n' for n in ('_open', '_openat', '_read', '_close', '___error'))
        source = r'''
#define OPEN ((int(*)(const char*,int,...))N_open)
#define OPENAT ((int(*)(int,const char*,int,...))N_openat)
#define READ ((long(*)(int,void*,unsigned long))N_read)
#define ERRNO (*((int*(*)(void))N___error)())
int main(void){
    char buffer[16];
    int dir=OPEN("/nested",0x100000);                       /* O_RDONLY|O_DIRECTORY */
    if(dir<0)return 90;
    int file=OPENAT(dir,"inner.txt",0);
    if(file<0)return 91;
    if(READ(file,buffer,16)!=5||buffer[0]!='h'||buffer[4]!='o')return 92;
    int absolute=OPENAT(12345,"/alpha",0);                  /* absolute: the descriptor is ignored */
    if(absolute<0||READ(absolute,buffer,16)!=1||buffer[0]!='x')return 93;
    if(OPENAT(12345,"inner.txt",0)!=-1||ERRNO!=9)return 94; /* EBADF */
    if(OPENAT(file,"x",0)!=-1||ERRNO!=20)return 95;         /* ENOTDIR: a file is no directory */
    if(OPENAT(dir,"missing",0)!=-1||ERRNO!=2)return 96;     /* ENOENT */
    if(OPENAT(dir,"inner.txt",1)!=-1||ERRNO!=30)return 97;  /* EROFS: the view is read-only */
    return 42;
}'''
        with tempfile.TemporaryDirectory() as view, tempfile.TemporaryDirectory() as folder:
            (Path(view) / 'alpha').write_bytes(b'x'); (Path(view) / 'nested').mkdir()
            (Path(view) / 'nested' / 'inner.txt').write_bytes(b'hello')
            root = Path(folder); (root / 'main.c').write_text(defines + source)
            subprocess.run([*BASE, '-O1', '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')],
                           check=True, capture_output=True, text=True)
            result = runtime.run_image(root / 'main', library_root=view, host_bridge=True, shared_cache=str(CACHE), unsigned_pac=True,
                                       native_runtime=True, instructions=10**11, timeout_us=120000000, memory_mb=2048)
        self.assertEqual(result['exitCode'], 42)
        self.assertGreaterEqual(len([t for t in result['machTraps'] if t.get('number') == 463]), 6)

    def test_real_getrlimit_and_sysconf_report_the_open_file_limit(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            defines = ''.join(f'#define N{n} {cache.lookup(SYSTEM, n):#x}ULL\n' for n in ('_getrlimit', '_sysconf'))
        source = r'''
struct rl { unsigned long cur, max; };
int main(void){
    struct rl r={0,0};
    if(((int(*)(int,struct rl*))N_getrlimit)(8,&r))return 90;              /* RLIMIT_NOFILE */
    if(r.cur!=256||r.max!=0x7fffffffffffffffUL)return 91;
    if(((long(*)(int))N_sysconf)(5)!=256)return 92;                       /* _SC_OPEN_MAX, which uses the POSIX flag */
    if(((int(*)(int,struct rl*))N_getrlimit)(9,&r)!=-1)return 93;          /* RLIM_NLIMITS: EINVAL */
    if(((int(*)(int,struct rl*))N_getrlimit)(3,&r)||r.cur!=2*1024*1024||r.max!=r.cur)return 94; /* RLIMIT_STACK: the 2 MiB main stack */
    return 42;
}'''
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / 'main.c').write_text(defines + source)
            subprocess.run([*BASE, '-O1', '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')],
                           check=True, capture_output=True, text=True)
            result = runtime.run_image(root / 'main', library_root=root, host_bridge=True, shared_cache=str(CACHE), unsigned_pac=True,
                                       native_runtime=True, instructions=10**11, timeout_us=120000000, memory_mb=2048)
        self.assertEqual(result['exitCode'], 42)


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class HostSpecialPort(unittest.TestCase):
    def test_real_host_get_special_port_on_the_unprivileged_host_port_is_invalid_argument(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            defines = ''.join(f'#define N{n} {cache.lookup(SYSTEM, n):#x}ULL\n' for n in ('_host_get_special_port', '_mach_host_self'))
        source = r"""
int main(void){
    unsigned port=0x5a5a, host=((unsigned(*)(void))N_mach_host_self)();
    int kr=((int(*)(unsigned,int,int,unsigned*))N_host_get_special_port)(host,0,1,&port);   /* HOST_PORT */
    if(kr!=4)return 90;                                         /* KERN_INVALID_ARGUMENT, as xnu host.c answers */
    if(port!=0x5a5a)return 91;                                  /* no right was copied out */
    return 42;
}"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / 'main.c').write_text(defines + source)
            subprocess.run([*BASE, '-O1', '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')],
                           check=True, capture_output=True, text=True)
            result = runtime.run_image(root / 'main', library_root=root, host_bridge=True, shared_cache=str(CACHE), unsigned_pac=True,
                                       native_runtime=True, instructions=10**11, timeout_us=120000000, memory_mb=2048)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len([t for t in result['machTraps'] if t.get('message') == 412]), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
