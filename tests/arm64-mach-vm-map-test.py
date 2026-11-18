"""mach_vm_map through Apple's REAL 27.2 libsystem_kernel: the MIG 4811 path native malloc init takes, and VM_FLAGS_OVERWRITE.

The 4811 tests were written by Claude 3. The overwrite tests follow xnu vm_map_enter's replace semantics.
"""
import importlib.util
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

WSL = Path(__file__).resolve().parents[1] / 'wsl'
sys.path.insert(0, str(WSL))
spec = importlib.util.spec_from_file_location('experiment', WSL / 'arm64-experiment.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
SYMBOLS = ['_mach_vm_allocate', '_mach_vm_purgable_control', '_mach_vm_map', '_mach_vm_deallocate', '_mprotect', '___error', '_mach_task_self_', '_mach_vm_region']
PRELUDE = r'''
typedef int (*map_t)(unsigned,unsigned long*,unsigned long,unsigned long,int,unsigned,unsigned long,int,int,int,unsigned);
#define MAP ((map_t)N_mach_vm_map)
#define FREE ((int(*)(unsigned,unsigned long,unsigned long))N_mach_vm_deallocate)
#define PROTECT ((int(*)(void*,unsigned long,int))N_mprotect)
#define TASK (*(unsigned*)N_mach_task_self_)
#define PAGE 16384UL
#define OVERWRITE (0x4000|(7<<24))
'''


def guest(source, memory_mb=64):
    from dyld_cache import Cache
    with Cache(CACHE) as cache:
        defines = ''.join(f'#define N{n} {cache.lookup("/usr/lib/libSystem.B.dylib", n):#x}ULL\n' for n in SYMBOLS)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / 'main.c').write_text(defines + PRELUDE + source)
        subprocess.run(['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld', '-O1',
                        '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')],
                       check=True, capture_output=True, text=True)
        return runtime.run_image(root / 'main', library_root=root, host_bridge=True, shared_cache=str(CACHE),
                                 unsigned_pac=True, instructions=5000000, timeout_us=30000000, memory_mb=memory_mb, guest_heap_mb=4)


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class MachVMMapRPC(unittest.TestCase):
    def test_real_mach_vm_region_reports_protection_stretches_and_maximum(self):
        """Through real _mach_vm_region, which checks the reply's whole shape, asked as real CA::Render::Shmem::new_shmem asks: basic info 64, count 9."""
        result = guest(r'''
typedef int (*region_t)(unsigned,unsigned long*,unsigned long*,int,int*,unsigned*,unsigned*);
#define REGION ((region_t)N_mach_vm_region)
int main(void){
    unsigned long a=0,b=0;
    if(MAP(TASK,&a,3*PAGE,0,1,0,0,0,3,3,1))return 90;
    if(PROTECT((void*)(a+PAGE),PAGE,1))return 91;
    unsigned long at,size;int info[10];unsigned count,name;
    at=a+100;count=9;name=77;
    if(REGION(TASK,&at,&size,9,info,&count,&name))return 92;
    if(at!=a||size!=PAGE||count!=9||name!=0)return 93;
    if(info[0]!=3||info[1]!=3||info[2]!=1||info[3]!=0)return 94;
    at=a+PAGE;count=9;
    if(REGION(TASK,&at,&size,9,info,&count,&name))return 95;
    if(at!=a+PAGE||size!=PAGE||info[0]!=1||info[1]!=3)return 96;
    at=a+2*PAGE+8;count=9;
    if(REGION(TASK,&at,&size,9,info,&count,&name))return 97;
    if(at!=a+2*PAGE||size!=PAGE||info[0]!=3)return 98;
    at=a;count=8;
    if(REGION(TASK,&at,&size,9,info,&count,&name)!=4)return 99;
    if(MAP(TASK,&b,PAGE,0,1,0,0,0,1,1,1))return 100; /* Read-only at most: what new_shmem looks for. */
    at=b;count=9;
    if(REGION(TASK,&at,&size,9,info,&count,&name))return 101;
    if(at!=b||size!=PAGE||info[0]!=1||info[1]!=1)return 102;
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42, str(result.get('error'))[:300])

    def test_restricted_max_protection_maps_through_mig_and_is_enforced(self):
        result = guest(r'''
int main(void){
    unsigned long a=0,b=0,c=0;
    if(MAP(TASK,&a,32768,0,1,0,0,0,3,3,1))return 90;
    if(!a||(a&16383))return 91;
    volatile long *p=(long*)a; if(p[0]||p[4095])return 92;
    p[0]=7; if(p[0]!=7)return 93;
    if(PROTECT((void*)a,16384,7)!=-1)return 94;
    if(PROTECT((void*)a,16384,1))return 95;
    if(MAP(TASK,&b,16384,0,1,0,0,0,3,3,7)!=4)return 96;
    if(MAP(TASK,&b,0,0,1,0,0,0,3,3,1)!=4)return 97;
    if(MAP(TASK,&b,16384,0,1,0,0,0,8,3,1)!=4)return 98;
    if(MAP(TASK,&c,16384,0xfffff,1,0,0,0,3,3,1)||(c&0xfffff))return 99;
    unsigned long d=0;
    if(MAP(TASK,&d,16384,0,1,0,0,0,3,7,1)||!d)return 100;
    if(PROTECT((void*)d,16384,7))return 101;
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len([t for t in result['machTraps'] if t.get('message') == 4811]), 5)
        self.assertGreaterEqual(len([t for t in result['machTraps'] if t.get('number') == -15]), 1)
        protects = [t.get('returnValue') for t in result['machTraps'] if t.get('kind') == 'bsd' and t.get('number') == 74]
        self.assertEqual(protects[-3:], [13, 0, 0])

    def test_memory_object_mapping_blocks_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked, r'mach_vm_map of memory object port 0x[0-9a-f]+ is not implemented'):
            guest(r'''
int main(void){ unsigned long a=0; return MAP(TASK,&a,16384,0,1,TASK,0,0,3,3,1)?90:42; }''')


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class Overwrite(unittest.TestCase):
    def test_replaces_only_the_range_with_zeroed_memory_and_keeps_neighbours(self):
        result = guest(r'''
int main(void){
    unsigned long a=0;
    if(MAP(TASK,&a,3*PAGE,0,1,0,0,0,3,7,1))return 90;
    volatile char *p=(char*)a;
    p[0]=1;p[PAGE]=2;p[2*PAGE]=3;
    unsigned long b=a+PAGE;
    if(MAP(TASK,&b,PAGE,0,0|0x0,0,0,0,3,7,1)!=3)return 91;     /* fixed without OVERWRITE: KERN_NO_SPACE */
    if(p[PAGE]!=2)return 92;
    b=a+PAGE;
    if(MAP(TASK,&b,PAGE,0,OVERWRITE,0,0,0,3,7,1))return 93;    /* trap path */
    if(b!=a+PAGE)return 94;
    if(p[PAGE]!=0)return 95;                                    /* new memory is zeroed */
    if(p[0]!=1||p[2*PAGE]!=3)return 96;                         /* neighbours survive */
    p[PAGE]=9; if(p[PAGE]!=9)return 97;
    if(FREE(TASK,a,3*PAGE))return 98;                           /* the split pieces deallocate as one range */
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42)

    def test_mig_path_records_the_new_maximum_protection(self):
        result = guest(r'''
int main(void){
    unsigned long a=0;
    if(MAP(TASK,&a,2*PAGE,0,1,0,0,0,3,7,1))return 90;
    unsigned long b=a+PAGE;
    if(MAP(TASK,&b,PAGE,0,OVERWRITE,0,0,0,3,3,1))return 91;    /* max and inheritance force the MIG path */
    if(PROTECT((void*)b,PAGE,7)!=-1)return 92;                  /* the replaced page has max READ|WRITE */
    if(PROTECT((void*)a,PAGE,7))return 93;                      /* its neighbour keeps max ALL */
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42)
        self.assertGreaterEqual(len([t for t in result['machTraps'] if t.get('message') == 4811]), 1)

    def test_hole_in_the_range_is_allowed_and_memory_is_not_double_charged(self):
        result = guest(r'''
int main(void){
    unsigned long a=0;
    if(MAP(TASK,&a,3*PAGE,0,1,0,0,0,3,7,1))return 90;
    if(FREE(TASK,a+PAGE,PAGE))return 91;                        /* leaves a hole */
    for(int i=0;i<200;i++){
        unsigned long b=a;
        if(MAP(TASK,&b,3*PAGE,0,OVERWRITE,0,0,0,3,7,1))return 92;
        if(b!=a)return 93;
        ((volatile char*)a)[PAGE]=(char)i;
    }
    return 42;
}''', memory_mb=64)
        self.assertEqual(result['exitCode'], 42)

    def test_refused_overwrite_leaves_existing_memory_intact(self):
        result = guest(r'''
int main(void){
    unsigned long a=0,big=0;
    if(MAP(TASK,&a,PAGE,0,1,0,0,0,3,7,1))return 90;
    ((volatile char*)a)[0]=5;
    big=a;
    if(MAP(TASK,&big,1UL<<28,0,OVERWRITE,0,0,0,3,7,1)!=6)return 91; /* over the 64 MiB budget: KERN_RESOURCE_SHORTAGE before removing anything */
    if(((volatile char*)a)[0]!=5)return 92;
    unsigned long odd=a;
    if(MAP(TASK,&odd,PAGE,0xfffffff,OVERWRITE,0,0,0,3,7,1)==0 && (a&0xfffffff))return 93;
    if((a&0xfffffff) && ((volatile char*)a)[0]!=5)return 94;      /* a misaligned request also removes nothing */
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42)

    def test_overwriting_memory_this_kernel_does_not_own_blocks_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked, r'VM_FLAGS_OVERWRITE over memory outside guest Mach VM allocations is not implemented'):
            guest(r'''
int main(void){
    unsigned long code=(unsigned long)&main & ~(PAGE-1);
    return MAP(TASK,&code,PAGE,0,OVERWRITE,0,0,0,3,7,1)?90:42;
}''')


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class LargeReservation(unittest.TestCase):
    RESERVE = r'''
    unsigned long r=0x7180000000UL;
    if(MAP(TASK,&r,1UL<<29,0,0,0,0,0,0,0,1))return 90;          /* 512 MiB fixed, cur=max=NONE, as malloc's pointer range does */
    if(r!=0x7180000000UL)return 91;
'''

    def test_reservation_is_cheap_and_can_be_carved_into_usable_memory(self):
        import resource
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result = guest(r'''
int main(void){''' + self.RESERVE + r'''
    unsigned long used=r+(1UL<<28);
    if(MAP(TASK,&used,4*PAGE,0,OVERWRITE,0,0,0,3,7,1))return 92;
    volatile char *p=(char*)used;
    if(p[0]||p[4*PAGE-1])return 93;
    p[0]=7;p[4*PAGE-1]=8;
    if(p[0]!=7||p[4*PAGE-1]!=8)return 94;
    return 42;
}''', memory_mb=1024)
        self.assertEqual(result['exitCode'], 42)
        grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
        self.assertLess(grown, 256 * 1024, 'a 512 MiB reservation must not commit host memory (KB)')

    def test_reserved_memory_is_inaccessible(self):
        with self.assertRaises(runtime.ExecutionBlocked):
            guest(r'''
int main(void){''' + self.RESERVE + r'''
    return *(volatile char*)(r+PAGE)?90:42;
}''', memory_mb=1024)


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class DeferredReclaim(unittest.TestCase):
    def test_real_allocate_reports_not_supported(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            address = cache.lookup('/usr/lib/system/libsystem_kernel.dylib', '_mach_vm_deferred_reclamation_buffer_allocate')
        result = guest(rf'''
int main(void){{
    unsigned long buffer=0,period=0;
    int kr=((int(*)(unsigned,unsigned long*,unsigned long*,unsigned,unsigned)){address:#x}ULL)(TASK,&buffer,&period,1,2);
    if(kr!=46)return 90;      /* KERN_NOT_SUPPORTED, as xnu returns without CONFIG_DEFERRED_RECLAIM */
    if(buffer||period)return 91;
    return 42;
}}''')
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len([t for t in result['machTraps'] if t.get('message') == 4822]), 1)


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class ReservationBehaviour(unittest.TestCase):
    '''malloc reserves a range with current and maximum NONE, then replaces pieces. Through Apple's real mach_vm_map.
    These must pass with or without the unbacked reservation: it may change the cost, not the behaviour.'''
    RESERVE = r'''
#define SIZE (512UL<<20)
static unsigned long reserve(void){ unsigned long a=0; return MAP(TASK,&a,SIZE,0,1,0,0,0,0,0,1)?0:a; }
'''

    def test_replacing_pieces_gives_zeroed_memory_keeps_neighbours_and_holds_the_range(self):
        result = guest(self.RESERVE + r'''
int main(void){
    unsigned long a=reserve(),b,c,d=0; if(!a)return 90;
    for(int i=0;i<6;i++){
        b=a+(unsigned long)(i+1)*64*PAGE;
        if(MAP(TASK,&b,8*PAGE,0,OVERWRITE,0,0,0,3,3,1))return 91;
        if(b!=a+(unsigned long)(i+1)*64*PAGE)return 92;
        volatile long *p=(long*)b; if(p[0]||p[8*2048-1])return 93;
        p[0]=7; if(p[0]!=7)return 94;
    }
    b=a+64*PAGE; volatile long *q=(long*)(a+128*PAGE); if(*(long*)b!=7||*q!=7)return 95;
    if(MAP(TASK,&d,PAGE,0,1,0,0,0,3,3,1)||!d)return 96;
    if(d>=a&&d<a+SIZE)return 97;
    c=a; if(MAP(TASK,&c,PAGE,0,0,0,0,0,3,3,1)!=3)return 98;
    return 42;
}''', memory_mb=1024)
        self.assertEqual(result['exitCode'], 42)

    def test_protection_follows_the_recorded_maximum(self):
        result = guest(self.RESERVE + r'''
int main(void){
    unsigned long a=reserve(); if(!a)return 90;
    if(PROTECT((void*)a,PAGE,0))return 91;
    if(PROTECT((void*)a,PAGE,3)!=-1)return 92;
    return 42;
}''', memory_mb=1024)
        self.assertEqual(result['exitCode'], 42)
        protects = [t.get('returnValue') for t in result['machTraps'] if t.get('kind') == 'bsd' and t.get('number') == 74]
        self.assertEqual(protects[-2:], [0, 13])

    def test_freeing_a_piece_and_the_rest_releases_the_range(self):
        result = guest(self.RESERVE + r'''
int main(void){
    unsigned long a=reserve(),b; if(!a)return 90;
    if(FREE(TASK,a+64*PAGE,8*PAGE))return 91;
    b=a+64*PAGE; if(MAP(TASK,&b,8*PAGE,0,0,0,0,0,3,3,1)||b!=a+64*PAGE)return 92;
    *(volatile long*)b=7;
    b=a+72*PAGE; if(MAP(TASK,&b,PAGE,0,0,0,0,0,3,3,1)!=3)return 93;
    if(FREE(TASK,a,64*PAGE)||FREE(TASK,a+72*PAGE,SIZE-72*PAGE))return 94;
    b=a; if(MAP(TASK,&b,PAGE,0,0,0,0,0,3,3,1)||b!=a)return 95;
    return 42;
}''', memory_mb=1024)
        self.assertEqual(result['exitCode'], 42)

    def test_touching_the_reservation_is_a_stop_not_zeroes(self):
        with self.assertRaises(runtime.ExecutionBlocked):
            guest(self.RESERVE + r'''
int main(void){ unsigned long a=reserve(); if(!a)return 90; return *(volatile long*)a?91:92; }''', memory_mb=1024)


class PurgeableMemory(unittest.TestCase):
    def test_fixed_purgeable_overwrite_replaces_bytes_resets_state_and_keeps_neighbours(self):
        result=guest(r'''
typedef int (*control_t)(unsigned,unsigned long,int,int*);
int main(void){
    control_t control=(control_t)N_mach_vm_purgable_control;
    unsigned long a=0,b;int state=99;
    if(MAP(TASK,&a,3*PAGE,0,1,0,0,0,3,7,1))return 90;
    volatile long *p=(volatile long*)a;p[0]=11;p[PAGE/8]=22;p[2*PAGE/8]=33;
    b=a+PAGE;
    if(MAP(TASK,&b,PAGE,0,0x02004002,0,0,0,3,7,1)||b!=a+PAGE)return 91;
    if(p[0]!=11||p[PAGE/8]!=0||p[2*PAGE/8]!=33)return 92;
    if(control(TASK,b,1,&state)||state!=0)return 93;
    state=1;if(control(TASK,b,0,&state)||state!=0)return 94;
    p[PAGE/8]=99;
    if(MAP(TASK,&b,PAGE,0,0x02004002,0,0,0,3,7,1))return 95;
    state=99;if(control(TASK,b,1,&state)||state!=0||p[PAGE/8]!=0)return 96;
    if(MAP(TASK,&b,PAGE,0,OVERWRITE,0,0,0,3,7,1))return 97;
    if(control(TASK,b,1,&state)!=4)return 98;
    if(p[0]!=11||p[2*PAGE/8]!=33)return 99;
    if(FREE(TASK,a,3*PAGE))return 100;
    return 42;
}''')
        self.assertEqual(result['exitCode'],42)
    def test_partial_purgeable_object_overwrite_stops_before_any_change(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        from arm64_mach import MachVM
        from arm64_memory import Budget
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);kernel=MachVM(machine,Budget(16*16384))
        result,base=kernel.map_anonymous(0,3*16384,3,0,3)
        self.assertEqual(result,0);machine.mem_write(base,b'keep')
        before=kernel.budget.used
        with self.assertRaisesRegex(ValueError,'Partial overwrite of an existing purgeable object'):
            kernel.map_anonymous(base+16384,16384,0x4002,0,3)
        self.assertEqual(bytes(machine.mem_read(base,4)),b'keep')
        self.assertEqual(kernel.purgable[base],[3*16384,0])
        self.assertEqual(kernel.budget.used,before)
    def test_failed_purgeable_overwrite_keeps_bytes_budget_and_metadata(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        from arm64_mach import MachVM
        from arm64_memory import Budget
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);kernel=MachVM(machine,Budget(4*16384))
        result,base=kernel.map_anonymous(0,16384,3,0,3)
        self.assertEqual(result,0);machine.mem_write(base,b'keep');kernel.purgable[base][1]=1
        before=kernel.budget.used
        self.assertEqual(kernel.map_anonymous(base,8*16384,0x4002,0,3),(6,0))
        self.assertEqual(bytes(machine.mem_read(base,4)),b'keep')
        self.assertEqual(kernel.purgable[base],[16384,1])
        self.assertEqual(kernel.budget.used,before)
    def test_purgeable_memory_keeps_its_bytes_and_reports_its_real_state(self):
        result = guest(r'''
typedef int (*alloc_t)(unsigned,unsigned long*,unsigned long,int);
typedef int (*control_t)(unsigned,unsigned long,int,int*);
int main(void){
    alloc_t allocate=(alloc_t)N_mach_vm_allocate; control_t control=(control_t)N_mach_vm_purgable_control;
    unsigned long a=0,plain=0; int state=99;
    if(allocate(TASK,&a,0x4000,0x1|0x2))return 90;                /* VM_FLAGS_ANYWHERE|VM_FLAGS_PURGABLE */
    *(volatile long*)a=1234;
    if(control(TASK,a,1,&state)||state!=0)return 91;              /* GET: nonvolatile */
    state=1; if(control(TASK,a,0,&state)||state!=0)return 92;     /* SET volatile: old state back */
    state=99; if(control(TASK,a,1,&state)||state!=1)return 93;    /* GET: volatile */
    state=0; if(control(TASK,a,0,&state)||state!=1)return 94;     /* SET nonvolatile: never empty here */
    if(*(volatile long*)a!=1234)return 95;
    if(allocate(TASK,&plain,0x4000,0x1))return 96;
    state=0; if(control(TASK,plain,1,&state)!=4)return 97;        /* not purgeable: KERN_INVALID_ARGUMENT */
    return 42;
}''')
        self.assertEqual(result['exitCode'], 42)


class UnbackedReservationCost(unittest.TestCase):
    def test_a_24_gib_reservation_is_not_held_by_unicorn_and_replacing_pieces_is_cheap(self):
        from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc
        from arm64_mach import MachVM
        from arm64_memory import Budget
        machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        kernel = MachVM(machine, Budget(32768 << 20))
        size = 24 << 30
        result, base = kernel.map_anonymous(0, size, 1, 0, 0, 0)
        self.assertEqual(result, 0)
        # Held by Unicorn, each replacement below costs about 5 s, however small the piece.
        self.assertEqual(list(machine.mem_regions()), [])
        self.assertFalse(kernel.available(base, kernel.PAGE))
        started = time.monotonic()
        for index in range(6):
            wanted = base + (index + 1) * 64 * kernel.PAGE
            self.assertEqual(kernel.map_anonymous(wanted, 8 * kernel.PAGE, kernel.VM_FLAGS_OVERWRITE, 0, 3, 3), (0, wanted))
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(len(list(machine.mem_regions())), 6)
        self.assertEqual(kernel.budget.used, size)


if __name__ == '__main__':
    unittest.main(verbosity=2)
