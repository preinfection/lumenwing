"""Guest threads: Apple's REAL 27.2 libpthread and libdispatch from the shared cache, on arm64_threads' scheduler.

Each guest is compiled C that calls real cache functions by address in native runtime mode, so libSystem's own
initializer registers with bsdthread_register exactly as on a Mac. A passing test shows the named behaviour of
those real functions on this kernel; it does not show that any framework or app works.
"""
import importlib.util, os, subprocess, sys, tempfile, unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
spec = importlib.util.spec_from_file_location('experiment', ROOT / 'wsl/arm64-experiment.py')
runtime = importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
import arm64_mach, arm64_threads
if not issubclass(arm64_mach.MachVM, arm64_threads.ThreadedMachVM):
    arm64_mach.MachVM = arm64_threads.ThreadedMachVM  # Until run_image builds the threaded kernel itself.
CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
SYSTEM = '/usr/lib/libSystem.B.dylib'
BASE = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld']
PRELUDE = r'''
typedef unsigned long u64;
#define CREATE ((int(*)(void**,void*,void*(*)(void*),void*))N_pthread_create)
#define JOIN ((int(*)(void*,void**))N_pthread_join)
#define LOCK ((int(*)(void*))N_pthread_mutex_lock)
#define UNLOCK ((int(*)(void*))N_pthread_mutex_unlock)
#define MUTEX_INIT ((int(*)(void*,void*))N_pthread_mutex_init)
#define YIELD ((int(*)(void))N_sched_yield)
struct timespec_ { long sec, nsec; };
'''
THREADS = ['_pthread_create', '_pthread_join']
MUTEX = THREADS + ['_pthread_mutex_init', '_pthread_mutex_lock', '_pthread_mutex_unlock', '_sched_yield']


def guest_in_view(source, symbols, view):
    """guest, with a library view of its own."""
    from dyld_cache import Cache
    with Cache(CACHE) as cache:
        defines = ''.join(f'#define N{name} {cache.lookup(SYSTEM, name):#x}ULL\n' for name in symbols)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder); (root / 'main.c').write_text(defines + PRELUDE + source)
        subprocess.run([*BASE, '-O1', '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')], check=True, capture_output=True, text=True)
        return runtime.run_image(root / 'main', library_root=view, host_bridge=True, shared_cache=str(CACHE), unsigned_pac=True,
                                 native_runtime=True, instructions=10**11, timeout_us=120000000, memory_mb=2048)


def guest(source, symbols, memory_mb=2048, timeout_s=120):
    from dyld_cache import Cache
    with Cache(CACHE) as cache:
        defines = ''.join(f'#define N{name} {cache.lookup(SYSTEM, name):#x}ULL\n' for name in symbols)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder); (root / 'main.c').write_text(defines + PRELUDE + source)
        subprocess.run([*BASE, '-O1', '-fno-stack-protector', '-Wl,-e,_main', str(root / 'main.c'), '-o', str(root / 'main')],
                       check=True, capture_output=True, text=True)
        return runtime.run_image(root / 'main', library_root=root, host_bridge=True, shared_cache=str(CACHE), unsigned_pac=True,
                                 native_runtime=True, instructions=10**11, timeout_us=timeout_s * 1000000, memory_mb=memory_mb)


def thread_events(result, action=None):
    return [e for e in result['machTraps'] if e.get('kind') == 'thread' and (action is None or e['action'] == action)]


def calls(result, number):
    return [e for e in result['machTraps'] if e.get('kind') in ('bsd', 'mach') and e.get('number') == number]


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class RealPthread(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('LUMENWING_NATIVE_QUANTUM'), 'Native checkpoint is opt-in')
    def test_compute_only_thread_gives_way_without_a_guest_system_call(self):
        result=guest(r'''
static volatile int started=0,done=0;
static void *work(void *arg){
    started=1;
    while(!done){ __asm__ volatile("" ::: "memory"); }
    return (void*)35;
}
int main(void){
    void *thread=0,*value=0;
    if(CREATE(&thread,0,work,0))return 90;
    while(!started)YIELD();
    done=1;
    if(JOIN(thread,&value))return 91;
    return (int)(long)value+7;
}''',THREADS+['_sched_yield'],timeout_s=5)
        self.assertEqual(result['exitCode'],42)
        self.assertGreater(result['nativeSchedulingQuantum']['yields'],0)

    def test_real_pthread_create_runs_the_thread_and_join_returns_its_value(self):
        result = guest(r'''
static void *work(void *arg){ *(volatile int*)arg=7; return (void*)(long)35; }
int main(void){
    volatile int seen=0; void *thread=0, *value=0;
    if(CREATE(&thread,0,work,(void*)&seen))return 90;
    if(JOIN(thread,&value))return 91;
    if(seen!=7)return 92;
    return (int)(long)value+7;
}''', THREADS)
        self.assertEqual(result['exitCode'], 42)
        # libSystem's real initializer registered; the kernel took its TSD layout from the copied-in data.
        registration = calls(result, 366)[0]['registration']
        self.assertEqual(registration['tsd_offset'], 224)
        self.assertEqual(calls(result, 366)[0]['returnValue'], 0x400001df)  # exactly the implemented features, KEVENT, WORKLOOP and COOPERATIVE_WORKQ included
        created = calls(result, 360)
        self.assertEqual(len(created), 1)
        self.assertTrue(int(created[0]['startFlags'], 16) & arm64_threads.PTHREAD_START_TSD_BASE_SET)
        self.assertEqual([e['thread'] for e in thread_events(result, 'create')], [2])
        self.assertEqual([e['thread'] for e in thread_events(result, 'exit')], [2])
        # The join really waited: main blocked on the thread's exit gate and was woken by the exiting thread.
        self.assertEqual(thread_events(result, 'block')[0]['thread'], 1)
        self.assertEqual(thread_events(result, 'block')[0]['wait']['on'], 'ulock')
        self.assertEqual(len(calls(result, 361)), 1)  # bsdthread_terminate, not a synthesized return

    def test_a_thread_that_never_blocks_gives_way_to_a_new_thread(self):
        # r58, real Xcode: the display update cycle kept the main thread running, so new threads and _NSEventThread never ran and real clicks went unread.
        result = guest(r'''
static void *work(void *arg){ *(volatile int*)arg=7; return 0; }
int main(void){
    volatile int seen=0; void *thread=0;
    if(CREATE(&thread,0,work,(void*)&seen))return 90;
    u64 start=((u64(*)(void))N_mach_absolute_time)();
    while(!seen) if(((u64(*)(void))N_mach_absolute_time)()-start>240000000ul) return 91; /* 10 s of 24 MHz mach ticks */
    return 42;
}''', THREADS + ['_mach_absolute_time'])
        self.assertEqual(result['exitCode'], 42)
        self.assertGreaterEqual(result['guestThreads']['preemptions'], 1)
    def test_a_timed_wait_comes_due_while_another_thread_never_blocks(self):
        result = guest(r'''
static long mutex[8] __attribute__((aligned(16))), cond[6] __attribute__((aligned(16)));
static void *work(void *arg){
    struct timespec_ wait={0,50000000};
    LOCK(mutex);
    ((int(*)(void*,void*,struct timespec_*))N_pthread_cond_timedwait_relative_np)(cond,mutex,&wait);
    *(volatile int*)arg=7; return 0;
}
int main(void){
    volatile int seen=0; void *thread=0;
    MUTEX_INIT(mutex,0); ((int(*)(void*,void*))N_pthread_cond_init)(cond,0);
    if(CREATE(&thread,0,work,(void*)&seen))return 90;
    u64 start=((u64(*)(void))N_mach_absolute_time)();
    while(!seen) if(((u64(*)(void))N_mach_absolute_time)()-start>240000000ul) return 91; /* 10 s of 24 MHz mach ticks */
    return 42;
}''', MUTEX + ['_pthread_cond_init', '_pthread_cond_timedwait_relative_np', '_mach_absolute_time'])
        self.assertEqual(result['exitCode'], 42)
    def test_deadline_preemption_does_not_wait_for_a_compute_slice(self):
        with mock.patch.dict('os.environ',{'LUMENWING_DEADLINE_PREEMPT':'1'}):
            result = guest(r'''
static long mutex[8] __attribute__((aligned(16))), cond[6] __attribute__((aligned(16)));
struct State { volatile int armed, seen; volatile u64 elapsed; };
static void *work(void *arg){
    struct State *s=arg;
    struct timespec_ wait={0,50000000};
    LOCK(mutex);
    u64 start=((u64(*)(void))N_mach_absolute_time)();
    s->armed=1;
    ((int(*)(void*,void*,struct timespec_*))N_pthread_cond_timedwait_relative_np)(cond,mutex,&wait);
    s->elapsed=((u64(*)(void))N_mach_absolute_time)()-start;
    s->seen=1;UNLOCK(mutex);return 0;
}
int main(void){
    struct State s={0};void *thread=0;
    MUTEX_INIT(mutex,0);((int(*)(void*,void*))N_pthread_cond_init)(cond,0);
    if(CREATE(&thread,0,work,&s))return 90;
    u64 start=((u64(*)(void))N_mach_absolute_time)();
    while(!s.seen)if(((u64(*)(void))N_mach_absolute_time)()-start>240000000ul)return 91; /* 10 s of 24 MHz mach ticks */
    if(JOIN(thread,0))return 92;
    char text[32];int n=31;text[n--]='\n';u64 value=s.elapsed;
    do{text[n--]='0'+value%10;value/=10;}while(value);
    ((long(*)(int,const void*,u64))N_write)(1,text+n+1,31-n);
    return s.armed && s.elapsed>=1200000 && s.elapsed<3600000 ? 42 : 93; /* 50..150 ms in 24 MHz ticks */
}''', MUTEX + ['_pthread_cond_init','_pthread_cond_timedwait_relative_np','_mach_absolute_time','_write'])
        self.assertEqual(result['exitCode'],42,(result['stdout'],result.get('guestThreads')))
        self.assertGreaterEqual(result['guestThreads']['deadlinePreemptions'],1)
    def test_a_short_blocking_program_is_not_preempted(self):
        # Under a slice nothing changes: the interleaving is still a pure function of the guest's own calls.
        result = guest(r'''
static void *work(void *arg){ *(volatile int*)arg=7; return 0; }
int main(void){
    volatile int seen=0; void *thread=0;
    if(CREATE(&thread,0,work,(void*)&seen))return 90;
    if(JOIN(thread,0))return 91;
    return seen==7?42:92;
}''', THREADS)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(result['guestThreads']['preemptions'], 0)
    def test_contended_mutex_blocks_in_psynch_and_the_unlock_hands_it_over(self):
        result = guest(r'''
static long mutex[8] __attribute__((aligned(16))); static volatile int counter;
static void *work(void *arg){ if(LOCK(mutex))return (void*)1; counter=counter*10+2; UNLOCK(mutex); return 0; }
int main(void){
    void *thread=0,*value=(void*)9;
    if(MUTEX_INIT(mutex,0))return 90;
    if(LOCK(mutex))return 91;
    if(CREATE(&thread,0,work,0))return 92;
    for(int i=0;i<3;i++)YIELD();     /* the thread runs and blocks on the held mutex */
    counter=1;
    if(UNLOCK(mutex))return 93;
    if(JOIN(thread,&value))return 94;
    return value?95:counter==12?42:96;
}''', MUTEX)
        self.assertEqual(result['exitCode'], 42)  # 12: the thread's critical section ran after main's, never during it
        self.assertEqual(len(calls(result, 301)), 1)  # psynch_mutexwait: libpthread's own contended path
        self.assertEqual(len(calls(result, 302)), 1)  # psynch_mutexdrop
        blocked = [e for e in thread_events(result, 'block') if e['thread'] == 2]
        self.assertEqual(blocked[0]['wait']['on'], 'psynch_mutex')

    RWLOCK = THREADS + ['_pthread_rwlock_init', '_pthread_rwlock_rdlock', '_pthread_rwlock_wrlock', '_pthread_rwlock_unlock', '_sched_yield']
    RW = r'''
#define RW_INIT ((int(*)(void*,void*))N_pthread_rwlock_init)
#define RD ((int(*)(void*))N_pthread_rwlock_rdlock)
#define WR ((int(*)(void*))N_pthread_rwlock_wrlock)
#define RW_UNLOCK ((int(*)(void*))N_pthread_rwlock_unlock)
'''

    def test_contended_rwlock_writer_blocks_in_psynch_and_the_unlock_hands_it_over(self):
        # r76: real FinderKit's real pthread_rwlock contends under real NSLocalSavePanel. Real libpthread here, not a stand-in.
        result = guest(self.RW + r'''
static long lock[32] __attribute__((aligned(16))); static volatile int counter;
static void *work(void *arg){ if(WR(lock))return (void*)1; counter=counter*10+2; RW_UNLOCK(lock); return 0; }
int main(void){
    void *thread=0,*value=(void*)9;
    if(RW_INIT(lock,0))return 90;
    if(WR(lock))return 91;
    if(CREATE(&thread,0,work,0))return 92;
    for(int i=0;i<3;i++)YIELD();
    counter=1;
    if(RW_UNLOCK(lock))return 93;
    if(JOIN(thread,&value))return 94;
    return value?95:counter==12?42:96;
}''', self.RWLOCK)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len(calls(result, 307)), 1)  # psynch_rw_wrlock: libpthread's own contended path
        self.assertEqual(len(calls(result, 308)), 1)  # psynch_rw_unlock
        blocked = [e for e in thread_events(result, 'block') if e['thread'] == 2]
        self.assertEqual(blocked[0]['wait']['on'], 'psynch_rw_write')

    def test_rwlock_readers_blocked_behind_a_writer_are_all_granted_together(self):
        result = guest(self.RW + r'''
static long lock[32] __attribute__((aligned(16))); static volatile int inside,most,total;
static void *reader(void *arg){ if(RD(lock))return (void*)1; inside++; if(inside>most)most=inside; for(int i=0;i<4;i++)YIELD(); total++; inside--; return (void*)(long)RW_UNLOCK(lock); }
int main(void){
    void *threads[3],*value;
    if(RW_INIT(lock,0))return 90;
    if(WR(lock))return 91;
    for(int i=0;i<3;i++)if(CREATE(&threads[i],0,reader,0))return 92;
    for(int i=0;i<6;i++)YIELD();
    if(inside||total)return 93;          /* The writer holds it: no reader is inside. */
    if(RW_UNLOCK(lock))return 94;
    for(int i=0;i<3;i++){ if(JOIN(threads[i],&value))return 95; if(value)return 96; }
    if(total!=3)return 97;
    if(most!=3)return 98;                /* All three inside at once: readers share. */
    if(WR(lock))return 99;               /* And it is free afterwards. */
    return RW_UNLOCK(lock)?100:42;
}''', self.RWLOCK)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len(calls(result, 306)), 3)  # psynch_rw_rdlock, once per reader

    def test_rwlock_keeps_writers_exclusive_under_mixed_contention(self):
        result = guest(self.RW + r'''
static long lock[32] __attribute__((aligned(16))); static volatile int writers,readers,bad; static volatile long value;
static void *writer(void *arg){ for(int i=0;i<40;i++){ if(WR(lock))return (void*)1; if(writers||readers)bad++; writers++; long seen=value; YIELD(); value=seen+1; writers--; if(RW_UNLOCK(lock))return (void*)2; YIELD(); } return 0; }
static void *reader(void *arg){ for(int i=0;i<40;i++){ if(RD(lock))return (void*)3; if(writers)bad++; __sync_fetch_and_add(&readers,1); YIELD(); __sync_fetch_and_sub(&readers,1); if(RW_UNLOCK(lock))return (void*)4; YIELD(); } return 0; }
int main(void){
    void *threads[6],*result;
    if(RW_INIT(lock,0))return 90;
    for(int i=0;i<3;i++)if(CREATE(&threads[i],0,writer,0))return 91;
    for(int i=3;i<6;i++)if(CREATE(&threads[i],0,reader,0))return 92;
    for(int i=0;i<6;i++){ if(JOIN(threads[i],&result))return 93; if(result)return 94; }
    if(bad)return 95;
    return value==120?42:96;             /* No write was lost: every increment was alone. */
}''', self.RWLOCK)
        self.assertEqual(result['exitCode'], 42)
        self.assertGreater(len(calls(result, 307)) + len(calls(result, 306)), 0)  # The yields really caused contention.

    def test_condition_variable_signal_wakes_the_waiter_through_psynch(self):
        result = guest(r'''
static long mutex[8] __attribute__((aligned(16))), cond[6] __attribute__((aligned(16))); static volatile int ready, item;
static void *producer(void *arg){ LOCK(mutex); item=41; ready=1; ((int(*)(void*))N_pthread_cond_signal)(cond); UNLOCK(mutex); return 0; }
int main(void){
    void *thread=0;
    MUTEX_INIT(mutex,0); ((int(*)(void*,void*))N_pthread_cond_init)(cond,0);
    LOCK(mutex);
    if(CREATE(&thread,0,producer,0))return 90;
    while(!ready) if(((int(*)(void*,void*))N_pthread_cond_wait)(cond,mutex))return 91;
    if(UNLOCK(mutex))return 92;
    if(JOIN(thread,0))return 93;
    return item+1;
}''', MUTEX + ['_pthread_cond_init', '_pthread_cond_wait', '_pthread_cond_signal'])
        self.assertEqual(result['exitCode'], 42)
        waits, signals = calls(result, 305), calls(result, 304)
        self.assertEqual(len(waits), 1)
        self.assertEqual(len(signals), 1)
        # Measured sequence words: the waiter entered with L=0x100, so the signal (L=0x100, U=0) matches it exactly.
        # A direct grant returns 0 to the waiter (psynch_cvcontinue) and INC|C to the signaller, as L reaches S.
        self.assertEqual(waits[0]['resumedWith'], 0)
        self.assertFalse(waits[0]['failed'])
        self.assertEqual(signals[0]['returnValue'], 0x101)

    def test_condition_timed_wait_times_out_after_real_time_and_reacquires_the_mutex(self):
        result = guest(r'''
static long mutex[8] __attribute__((aligned(16))), cond[6] __attribute__((aligned(16)));
int main(void){
    struct timespec_ wait={0,50000000};
    MUTEX_INIT(mutex,0); ((int(*)(void*,void*))N_pthread_cond_init)(cond,0);
    LOCK(mutex);
    u64 before=((u64(*)(void))N_mach_absolute_time)();
    int r=((int(*)(void*,void*,struct timespec_*))N_pthread_cond_timedwait_relative_np)(cond,mutex,&wait);
    u64 after=((u64(*)(void))N_mach_absolute_time)();
    if(r!=60)return 90;                          /* ETIMEDOUT */
    if(after-before<1200000)return 91;           /* 50 ms of 24 MHz mach ticks: the full interval passed */
    if(UNLOCK(mutex))return 92;                  /* the mutex was reacquired on return */
    return 42;
}''', MUTEX + ['_pthread_cond_init', '_pthread_cond_timedwait_relative_np', '_mach_absolute_time'])
        self.assertEqual(result['exitCode'], 42)
        waits = calls(result, 305)
        self.assertEqual(len(waits), 1)
        self.assertTrue(waits[0]['failed'])
        self.assertEqual(waits[0]['resumedWith'] & 0xff, 60)  # ETIMEDOUT from the continuation, with any CV state bits above

    def test_dispatch_semaphore_between_threads_uses_the_semaphore_traps(self):
        result = guest(r'''
static void *sema; static volatile int value;
static void *work(void *arg){ value=42; ((long(*)(void*))N_dispatch_semaphore_signal)(sema); return 0; }
int main(void){
    void *thread=0;
    sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    if(!sema)return 90;
    if(CREATE(&thread,0,work,0))return 91;
    if(((long(*)(void*,unsigned long))N_dispatch_semaphore_wait)(sema,~0UL))return 92;
    if(JOIN(thread,0))return 93;
    return value;
}''', THREADS + ['_dispatch_semaphore_create', '_dispatch_semaphore_wait', '_dispatch_semaphore_signal'])
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len(calls(result, -36)), 1)  # semaphore_wait_trap blocked main
        self.assertEqual(len(calls(result, -33)), 1)  # semaphore_signal_trap woke it

    def test_dispatch_semaphore_wait_with_a_timeout_returns_nonzero_when_nobody_signals(self):
        result = guest(r'''
int main(void){
    void *sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    u64 deadline=((u64(*)(u64,long))N_dispatch_time)(0,30000000);
    long r=((long(*)(void*,u64))N_dispatch_semaphore_wait)(sema,deadline);
    return r?42:90;
}''', ['_dispatch_semaphore_create', '_dispatch_semaphore_wait', '_dispatch_time'])
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual([c['resumedWith'] for c in calls(result, -38)], [arm64_threads.KERN_OPERATION_TIMED_OUT])

    def test_contended_os_unfair_lock_waits_on_its_owner_and_is_handed_over(self):
        result = guest(r'''
static unsigned lock __attribute__((aligned(4))); static volatile int counter;
#define OLOCK ((void(*)(void*))N_os_unfair_lock_lock)
#define OUNLOCK ((void(*)(void*))N_os_unfair_lock_unlock)
static void *work(void *arg){ OLOCK(&lock); counter=counter*10+2; OUNLOCK(&lock); return 0; }
int main(void){
    void *thread=0;
    OLOCK(&lock);
    if(CREATE(&thread,0,work,0))return 90;
    for(int i=0;i<3;i++)YIELD();
    counter=1;
    OUNLOCK(&lock);
    if(JOIN(thread,0))return 91;
    return counter==12?42:92;
}''', THREADS + ['_os_unfair_lock_lock', '_os_unfair_lock_unlock', '_sched_yield'])
        self.assertEqual(result['exitCode'], 42)
        waits = [c for c in calls(result, 515) + calls(result, 544) if c['thread'] == 2 and c['opcode'] == arm64_threads.UL_UNFAIR_LOCK]
        self.assertEqual(len(waits), 1)
        self.assertEqual(int(waits[0]['expected'], 16) | 3, 0x1103)  # the lock word named main's thread port as owner

    def test_raw_ulock_answers_follow_xnu(self):
        result = guest(r'''
#define WAIT ((int(*)(unsigned,void*,u64,unsigned))N___ulock_wait)
#define WAKE ((int(*)(unsigned,void*,u64))N___ulock_wake)
static unsigned word __attribute__((aligned(8)));
int main(void){
    if(WAKE(0x01000001,&word,0)!=-2)return 90;           /* COMPARE_AND_WAIT|NO_ERRNO, no waiters: -ENOENT */
    if(WAIT(0x01000009,&word,0,0)!=-22)return 91;        /* unknown opcode: -EINVAL */
    if(WAIT(0x01000001,(char*)&word+1,0,0)!=-22)return 92; /* misaligned: -EINVAL */
    word=5;
    if(WAIT(0x01000001,&word,4,0)!=0)return 93;          /* value already changed: returns at once, no other waiters */
    word=0x1103;                                         /* xnu compares the value first, then resolves the owner */
    if(WAIT(0x01000002,&word,0x1103,0)!=-105)return 94;  /* unfair lock owned by the caller itself: -EOWNERDEAD */
    word=5;
    if(WAIT(0x01000001,&word,5,1000)!=-60)return 95;     /* nothing wakes it: -ETIMEDOUT after 1 ms */
    return 42;
}''', ['___ulock_wait', '___ulock_wake'])
        self.assertEqual(result['exitCode'], 42)

    def test_restartable_synchronize_sends_another_thread_in_a_range_to_its_recovery(self):
        # xnu kern/restartable.c. The worker blocks inside a registered range; real task_restartable_ranges_synchronize must
        # move it, so it returns 2 from the recovery code and never runs the 1 path after the trap.
        # Real libobjc has already registered, and a task registers only once (a separate rule, checked by the mach suite).
        # So for this test alone that rule is off, and the guest's range replaces libobjc's. Everything else here is real.
        once = property(lambda self: 0, lambda self, value: None)
        with mock.patch.object(arm64_threads.ThreadedMachVM, 'restartable_registrations', once, create=True):
            result = guest(r'''
__asm__(".text\n.p2align 2\n_ranged:\n nop\n mov x16,#-36\n svc #0x80\n mov x0,#1\n ret\n_recovered:\n mov x0,#2\n ret\n_ranged_end:\n");
extern long ranged(unsigned); extern char recovered[], ranged_end[];
struct range { u64 location; unsigned short length, recovery; unsigned flags; };
static unsigned semaphore;
static void *work(void *arg){ return (void *)ranged(semaphore); }
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_; void *thread, *value=0;
    char *start=(char *)ranged;
    struct range one={(u64)start,(unsigned short)(ranged_end-start),(unsigned short)(recovered-start),0};
    if(((int(*)(unsigned,struct range*,unsigned))N_task_restartable_ranges_register)(task,&one,1))return 90;
    if(((int(*)(unsigned,unsigned*,int,int))N_semaphore_create)(task,&semaphore,0,0))return 91;
    if(CREATE(&thread,0,work,0))return 92;
    YIELD();
    if(((int(*)(unsigned))N_task_restartable_ranges_synchronize)(task))return 93;
    if(((int(*)(unsigned))N_semaphore_signal)(semaphore))return 94;
    if(JOIN(thread,&value))return 95;
    return value==(void*)2?42:(value==(void*)1?96:97);
}''', MUTEX + ['_mach_task_self_', '_task_restartable_ranges_register', '_task_restartable_ranges_synchronize', '_semaphore_create', '_semaphore_signal'])
        self.assertEqual(result['exitCode'], 42)
    def test_restartable_synchronize_leaves_a_thread_outside_a_range(self):
        # With real libobjc's own registered ranges, the path real Xcode took: the worker is elsewhere, so it returns from the trap as usual.
        result = guest(r'''
__asm__(".text\n.p2align 2\n_ranged:\n nop\n mov x16,#-36\n svc #0x80\n mov x0,#1\n ret\n");
extern long ranged(unsigned);
static unsigned semaphore;
static void *work(void *arg){ return (void *)ranged(semaphore); }
int main(void){
    unsigned task=*(unsigned*)N_mach_task_self_; void *thread, *value=0;
    if(((int(*)(unsigned,unsigned*,int,int))N_semaphore_create)(task,&semaphore,0,0))return 91;
    if(CREATE(&thread,0,work,0))return 92;
    YIELD();
    if(((int(*)(unsigned))N_task_restartable_ranges_synchronize)(task))return 93;
    if(((int(*)(unsigned))N_semaphore_signal)(semaphore))return 94;
    if(JOIN(thread,&value))return 95;
    return value==(void*)1?42:97;
}''', MUTEX + ['_mach_task_self_', '_task_restartable_ranges_synchronize', '_semaphore_create', '_semaphore_signal'])
        self.assertEqual(result['exitCode'], 42)
    def test_restartable_lookup_follows_xnus_bounds(self):
        # _ranges_lookup: exactly at a range's start or end needs no reset; strictly inside gives location + recovery.
        ranges = [(0x1000, 16, 12, 0), (0x2000, 8, 4, 0)]
        lookup = arm64_mach.MachVM.restartable_recovery
        self.assertIsNone(lookup(ranges, 0xfff)); self.assertIsNone(lookup(ranges, 0x1000))
        self.assertEqual(lookup(ranges, 0x1004), 0x100c); self.assertEqual(lookup(ranges, 0x100f), 0x100c)
        self.assertIsNone(lookup(ranges, 0x1010)); self.assertEqual(lookup(ranges, 0x2004), 0x2004)
    def test_a_wait_nobody_can_satisfy_stops_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked, 'Every guest thread is blocked and none has a timeout'):
            guest(r'''
static void *sema;
static void *work(void *arg){ ((long(*)(void*,unsigned long))N_dispatch_semaphore_wait)(sema,~0UL); return 0; }
int main(void){
    void *thread=0;
    sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    if(CREATE(&thread,0,work,0))return 90;
    JOIN(thread,0);
    return 42;
}''', THREADS + ['_dispatch_semaphore_create', '_dispatch_semaphore_wait'])

    def test_four_threads_contending_are_correct_and_the_schedule_is_deterministic(self):
        source = r'''
static long mutex[8] __attribute__((aligned(16))); static volatile long total;
static void *work(void *arg){
    for(int i=0;i<25;i++){ if(LOCK(mutex))return (void*)1; long t=total; YIELD(); total=t+(long)arg; UNLOCK(mutex); YIELD(); }
    return 0;
}
int main(void){
    void *threads[4]; void *value;
    MUTEX_INIT(mutex,0);
    for(long i=0;i<4;i++) if(CREATE(&threads[i],0,work,(void*)(i+1)))return 90;
    for(int i=0;i<4;i++){ if(JOIN(threads[i],&value)||value)return 91; }
    return total==250?42:92;                       /* 25 * (1+2+3+4): no update was lost */
}'''
        first, second = guest(source, MUTEX), guest(source, MUTEX)
        self.assertEqual(first['exitCode'], 42)
        self.assertEqual(second['exitCode'], 42)
        self.assertGreater(len(calls(first, 301)), 0)  # the yields inside the critical section really caused contention
        schedule = lambda r: [(e['action'], e['thread']) for e in thread_events(r)]
        self.assertEqual(schedule(first), schedule(second))


WORKQ = ['__pthread_workqueue_init', '__pthread_workqueue_addthreads', '_dispatch_semaphore_create', '_dispatch_semaphore_wait',
         '_dispatch_semaphore_signal']
WORKQ_PRELUDE = r"""
static void *sema; static volatile unsigned long priorities[4]; static volatile int runs; static volatile void *selves[4];
static void worker(unsigned long priority){
    void *self; __asm__ volatile("mrs %0, TPIDRRO_EL0" : "=r"(self));
    priorities[runs]=priority; selves[runs]=self; runs++;
    ((long(*)(void*))N_dispatch_semaphore_signal)(sema);
}
#define WQ_INIT() (sema=((void*(*)(long))N_dispatch_semaphore_create)(0), ((int(*)(void(*)(unsigned long),int,int))N__pthread_workqueue_init)(worker,0,0))
#define ADD(n,p) ((int(*)(int,unsigned long))N__pthread_workqueue_addthreads)(n,p)
#define WAIT() ((long(*)(void*,unsigned long))N_dispatch_semaphore_wait)(sema,~0UL)
"""


@unittest.skipUnless(CACHE.exists(), 'Apple cache not provisioned')
class PortRequests(unittest.TestCase):
    def test_rpc_peers_have_distinct_ids_for_the_same_scheduler_slot(self):
        vm = arm64_threads.ThreadedMachVM
        thread = arm64_threads.GuestThread(17, 0x6f03, 'pthread')
        a, b = vm.__new__(vm), vm.__new__(vm)
        a.task_identity = (101, 1, 101)
        b.task_identity = (102, 101, 101)
        self.assertNotEqual(a.guest_thread_id(thread), b.guest_thread_id(thread))
        before = a.guest_thread_id(thread)
        a.task_identity = (101, 1, 100)
        self.assertEqual(before, a.guest_thread_id(thread))
        self.assertEqual(thread.ident, 17)

    def test_thread_identifier_info(self):
        source = r"""
int main(void) {
    unsigned port = ((unsigned(*)(void))N_mach_thread_self)();
    int (*info)(unsigned,int,void*,unsigned*) = (void*)N_thread_info;
    unsigned count = 5;
    u64 fields[3] = {0}, base, tid;
    if (info(port,4,fields,&count) != 4) return 1;
    count = 6;
    if (info(port,4,fields,&count) || count != 6) return 2;
    if (((int(*)(void*,u64*))N_pthread_threadid_np)(0,&tid) || tid != fields[0]) return 3;
    if ((tid >> 32) != ((unsigned(*)(void))N_getpid)()) return 5;
    __asm__("mrs %0, TPIDRRO_EL0" : "=r"(base));
    if (!fields[1] || fields[1] != (base & ~7UL)) return 4;
    return fields[2] <= fields[1] || fields[2] >= fields[1]+4096;
}
"""
        result = guest(source, ['_mach_thread_self', '_thread_info', '_pthread_threadid_np', '_getpid'])
        self.assertEqual(result.get('exitCode'), 0, result.get('error'))

    def test_send_possible_and_dead_name_requests_follow_xnu(self):
        # Real libdispatch's dispatch_mach asks these. The stop was: Mach notification 66 is not implemented (claude3-occl-2).
        source=r"""
typedef unsigned int port_t;
typedef struct{unsigned bits,size,remote,local,voucher;int id;unsigned ndr[2];unsigned name;unsigned pad[32];}message_t;
#define mach_task_self_ (*(port_t*)N_mach_task_self_)
#define mach_port_allocate ((int(*)(port_t,int,port_t*))N_mach_port_allocate)
#define mach_port_insert_right ((int(*)(port_t,port_t,port_t,int))N_mach_port_insert_right)
#define mach_port_mod_refs ((int(*)(port_t,port_t,int,int))N_mach_port_mod_refs)
#define mach_port_request_notification ((int(*)(port_t,port_t,int,unsigned,port_t,int,port_t*))N_mach_port_request_notification)
#define mach_port_type ((int(*)(port_t,port_t,unsigned*))N_mach_port_type)
#define mach_port_set_attributes ((int(*)(port_t,port_t,int,int*,unsigned))N_mach_port_set_attributes)
#define mach_msg ((int(*)(void*,int,unsigned,unsigned,port_t,unsigned,port_t))N_mach_msg)
#define SEND_ONCE 21
static port_t notify;
static int next(int id,port_t name){
    message_t m;
    if(mach_msg(&m,0x102,0,sizeof m,notify,0,0))return 1;
    return m.id==id&&m.name==name?0:2;
}
static int none(void){message_t m;return mach_msg(&m,0x102,0,sizeof m,notify,0,0)==0x10004003?0:3;}
static int send(port_t to,int options){
    message_t m={0};m.bits=19;m.size=24;m.remote=to;m.id=9;
    return mach_msg(&m,options,24,0,0,0,0);
}
int main(void){
    port_t self=mach_task_self_,port,previous=1;unsigned type;message_t m;
    if(mach_port_allocate(self,1,&notify))return 90;
    if(mach_port_allocate(self,1,&port)||mach_port_insert_right(self,port,port,20))return 91;
    /* Armed, with room: fires at once. */
    if(mach_port_request_notification(self,port,66,1,notify,SEND_ONCE,&previous)||previous)return 92;
    if(next(66,port))return 93;
    if(none())return 94;
    /* Full, armed: nothing yet, then a receive makes room. */
    int limit=1;
    if(mach_port_set_attributes(self,port,1,&limit,1))return 95;
    if(send(port,1))return 96;
    if(mach_port_request_notification(self,port,66,1,notify,SEND_ONCE,&previous)||previous)return 97;
    if(none())return 98;
    if(mach_port_type(self,port,&type)||(type&0xe0000000)!=0xc0000000)return 99;  /* DNREQUEST|SPREQUEST, armed so not DELAYED. */
    if(mach_msg(&m,2,0,sizeof m,port,0,0))return 100;
    if(next(66,port))return 101;
    if(none())return 102;                                                         /* One shot. */
    if(mach_port_type(self,port,&type)||(type&0xe0000000))return 103;
    /* Not armed: a delayed request stays quiet until MACH_SEND_NOTIFY times out on a full queue. */
    if(send(port,1))return 104;
    if(mach_port_request_notification(self,port,66,0,notify,SEND_ONCE,&previous)||previous)return 105;
    if(mach_port_type(self,port,&type)||(type&0xe0000000)!=0xe0000000)return 106;
    if(send(port,0x91)!=0x10000004)return 107;                                    /* SEND_MSG|SEND_TIMEOUT|SEND_NOTIFY: SEND_TIMED_OUT, and arms. */
    if(mach_port_type(self,port,&type)||(type&0xe0000000)!=0xc0000000)return 108;
    if(none())return 109;
    if(mach_msg(&m,2,0,sizeof m,port,0,0))return 110;
    if(next(66,port))return 111;
    /* A new request hands back the old one, and null cancels. */
    if(mach_port_request_notification(self,port,72,0,notify,SEND_ONCE,&previous)||previous)return 112;
    if(mach_port_request_notification(self,port,72,0,0,0,&previous)||!previous)return 113;
    if(mach_port_type(self,port,&type)||(type&0x80000000))return 114;
    port_t none_previous=1;
    if(mach_port_request_notification(self,port,72,0,0,0,&none_previous)||none_previous)return 115;
    /* The receive right dies under a send right: a dead name, and the dead-name notification. */
    if(mach_port_request_notification(self,port,72,0,notify,SEND_ONCE,&previous)||previous)return 116;
    if(mach_port_mod_refs(self,port,1,-1))return 117;
    if(next(72,port))return 118;
    if(mach_port_type(self,port,&type)||!(type&(1<<20)))return 119;
    /* On a dead name a send-possible request says dead at once; a dead-name request is an invalid argument. */
    if(mach_port_request_notification(self,port,66,1,notify,SEND_ONCE,&previous)||previous)return 120;
    if(next(72,port))return 121;
    if(mach_port_request_notification(self,port,72,0,notify,SEND_ONCE,&previous)!=4)return 122;
    /* A receive right alone going away: port deleted. */
    port_t only;
    if(mach_port_allocate(self,1,&only))return 123;
    if(mach_port_request_notification(self,only,72,0,notify,SEND_ONCE,&previous)||previous)return 124;
    if(mach_port_mod_refs(self,only,1,-1))return 125;
    if(next(65,only))return 126;
    /* A name that does not exist, and a port set. */
    if(mach_port_request_notification(self,0x7ffffffc,66,1,notify,SEND_ONCE,&previous)!=15)return 127;
    port_t set;
    if(mach_port_allocate(self,3,&set))return 128;
    if(mach_port_request_notification(self,set,66,1,notify,SEND_ONCE,&previous)!=17)return 129;
    return 42;
}"""
        result=guest(source,['_mach_task_self_','_mach_port_allocate','_mach_port_insert_right','_mach_port_mod_refs','_mach_port_request_notification','_mach_port_type','_mach_port_set_attributes','_mach_msg'])
        self.assertEqual(result['exitCode'],42)
class WorkloopSoftDelete(unittest.TestCase):
    # Real libdispatch sends EV_ADD|EV_DELETE|EV_ENABLE, NOTE_WL_THREAD_REQUEST, on returning from a workloop: measured in real iconservicesagent, and it stopped there with ENOENT.
    def kqueue(self):
        from arm64_kqueue import KQueue
        queue=KQueue.__new__(KQueue);queue.workloop_id=0x4180;queue.knotes={}
        return queue
    def change(self,flags):
        from arm64_kqueue import EVFILT_WORKLOOP,NOTE_WL_THREAD_REQUEST
        return [0x4180,EVFILT_WORKLOOP,flags,0,0,NOTE_WL_THREAD_REQUEST,0,0,0,0,0,0]
    def test_add_and_delete_with_nothing_to_delete_is_no_error(self):
        from arm64_kqueue import EV_ADD,EV_DELETE,EV_ENABLE,EV_ERROR
        kev=self.change(EV_ADD|EV_DELETE|EV_ENABLE);self.kqueue().register(kev)
        self.assertFalse(kev[2]&EV_ERROR);self.assertEqual(kev[7],0)
    def test_a_plain_delete_of_nothing_still_fails(self):
        from arm64_kqueue import EV_DELETE,EV_ERROR
        kev=self.change(EV_DELETE);self.kqueue().register(kev)
        self.assertTrue(kev[2]&EV_ERROR);self.assertEqual(kev[7],2)
class WorkloopSyncIPC(unittest.TestCase):
    # Real libdispatch's _dispatch_sync_ipc_handoff_begin and _end, as measured in a real icon service: EV_ADD|EV_DISABLE with the dispatch word, then a soft delete.
    PORT=0x5a03;WORD=0x7000
    def kqueue(self,value):
        import types
        from arm64_kqueue import KQueue
        queue=KQueue.__new__(KQueue);queue.workloop_id=0x4180;queue.knotes={}
        queue.kernel=types.SimpleNamespace(read=lambda address,size:value.to_bytes(8,'little'))
        return queue
    def begin(self,value,flags=None,fflags=None):
        from arm64_kqueue import EVFILT_WORKLOOP,EV_ADD,EV_DISABLE,NOTE_WL_SYNC_IPC,NOTE_WL_IGNORE_ESTALE
        return [self.PORT,EVFILT_WORKLOOP,EV_ADD|EV_DISABLE if flags is None else flags,0,0x4180,NOTE_WL_SYNC_IPC|NOTE_WL_IGNORE_ESTALE if fflags is None else fflags,0,0,0,self.WORD,(1<<64)-1,value]
    def end(self):
        from arm64_kqueue import EVFILT_WORKLOOP,EV_ADD,EV_DELETE,EV_ENABLE,NOTE_WL_SYNC_IPC
        return [self.PORT,EVFILT_WORKLOOP,EV_ADD|EV_DELETE|EV_ENABLE,0,0x4180,NOTE_WL_SYNC_IPC,0,0,0,0,0,0]
    def test_begin_then_end_keeps_then_removes_the_knote_and_never_waits(self):
        from arm64_kqueue import EV_ERROR
        queue=self.kqueue(0x4180);kev=self.begin(0x4180);queue.register(kev)
        self.assertFalse(kev[2]&EV_ERROR);self.assertEqual(len(queue.knotes),1)
        kev=self.end();queue.register(kev)
        self.assertFalse(kev[2]&EV_ERROR);self.assertEqual(queue.knotes,{})
    def test_a_stale_word_leaves_no_knote_and_is_hidden_when_asked(self):
        from arm64_kqueue import EV_ERROR,EVFILT_WORKLOOP,NOTE_WL_SYNC_IPC
        queue=self.kqueue(0x9999);kev=self.begin(0x4180);queue.register(kev)
        self.assertFalse(kev[2]&EV_ERROR);self.assertEqual(queue.knotes,{})
        kev=self.begin(0x4180,fflags=NOTE_WL_SYNC_IPC);queue.register(kev)
        self.assertTrue(kev[2]&EV_ERROR);self.assertEqual(kev[7],70) # ESTALE, Darwin's number
    def test_end_with_nothing_begun_is_no_error(self):
        from arm64_kqueue import EV_ERROR
        kev=self.end();self.kqueue(0).register(kev);self.assertFalse(kev[2]&EV_ERROR)
    def test_attach_without_disable_is_refused(self):
        from arm64_kqueue import EV_ADD,EV_ERROR
        queue=self.kqueue(0x4180);kev=self.begin(0x4180,flags=EV_ADD);queue.register(kev)
        self.assertTrue(kev[2]&EV_ERROR);self.assertEqual(kev[7],22)
class RealWorkqueue(unittest.TestCase):
    def test_stale_workloop_delete_redelivers_error_to_same_pthread(self):
        # Model a dispatch queue word changing while its servicer tries to park.
        result=guest(r'''
struct kev { u64 ident; short filter; unsigned short flags; unsigned qos; u64 udata; unsigned fflags,xflags; long data; u64 ext[4]; };
static void *sema;
static volatile int seen;
static u64 word=42, first;
static void worker(u64 p){}
static void kevents(void **events,int *n){}
static void workloop(u64 *ident,void **events,int *n){
 struct kev *k=*events;
 u64 me=((u64(*)(void))N_pthread_self)();
 if(!first){
   first=me;
   *k=(struct kev){0x1234,-17,7,0,0,1,0,0,{0,(u64)&word,~0UL,19}};
   *n=1;
   return;
 }
 seen=me==first && *ident==0x1234 && *n==1 && k->ident==*ident &&
      k->filter==-17 && (k->flags&0x4000) && k->data==70 && k->ext[3]==42 ? 42:95;
 *k=(struct kev){0x1234,-17,7,0,0,1,0,0,{0,(u64)&word,~0UL,42}};
 *n=1;
 ((long(*)(void*))N_dispatch_semaphore_signal)(sema);
}
int main(){
 sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
 if(((int(*)(void*,void*,void*,int,int))N__pthread_workqueue_init_with_workloop)(worker,kevents,workloop,0,0))return 90;
 struct kev request={0x1234,-17,0x21,0x8ff,0,1,0,0,{0}};
 if(((int(*)(u64,void*,int,void*,int,void*,void*,unsigned))N_kevent_id)(0x1234,&request,1,0,0,0,0,0x401))return 91;
 if(((long(*)(void*,u64))N_dispatch_semaphore_wait)(sema,~0UL))return 92;
 return seen;
}''',['__pthread_workqueue_init_with_workloop','_kevent_id','_dispatch_semaphore_create','_dispatch_semaphore_wait','_dispatch_semaphore_signal','_pthread_self'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([e['events'] for e in thread_events(result,'workloop deliver')],[1,1])

    def test_successful_empty_workloop_scan_keeps_the_id_prefix_for_real_pthread(self):
        # Explicit empty-scan fixture: a pending knote became inactive before
        # the worker scan. No event is invented. Real libpthread must still
        # pass the valid eventlist-8 workloop ID to the callback with count0.
        import arm64_kqueue
        def empty_scan(queue):
            for kn in queue.knotes.values():kn.active=False
            return []
        with mock.patch.object(arm64_kqueue.KQueue,'workloop_events',empty_scan):
            result=guest(r'''
struct kev { u64 ident; short filter; unsigned short flags; unsigned qos; u64 udata; unsigned fflags,xflags; long data; u64 ext[4]; };
static void *sema;static volatile int seen;
static void worker(u64 p){}
static void kevents(void **events,int *n){}
static void workloop(u64 *ident,void **events,int *n){
 seen=ident&&*ident==0x1234&&events&&*events&&n&&!*n?42:95;
 ((long(*)(void*))N_dispatch_semaphore_signal)(sema);
}
int main(){
 sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
 if(((int(*)(void*,void*,void*,int,int))N__pthread_workqueue_init_with_workloop)(worker,kevents,workloop,0,0))return 90;
 struct kev request={0x1234,-17,0x21,0x8ff,0,1,0,0,{0}};
 if(((int(*)(u64,void*,int,void*,int,void*,void*,unsigned))N_kevent_id)(0x1234,&request,1,0,0,0,0,0x401))return 91;
 if(((long(*)(void*,u64))N_dispatch_semaphore_wait)(sema,~0UL))return 92;
 return seen;
}''',['__pthread_workqueue_init_with_workloop','_kevent_id','_dispatch_semaphore_create','_dispatch_semaphore_wait','_dispatch_semaphore_signal'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([e['events'] for e in thread_events(result,'workloop deliver')],[0])

    def test_a_thread_request_runs_the_worker_on_a_new_workqueue_thread_at_the_requested_qos(self):
        result = guest(WORKQ_PRELUDE + r"""
int main(void){
    if(WQ_INIT())return 80;
    if(ADD(1,0x8ff))return 81;                    /* one thread at QOS_CLASS_DEFAULT (THREAD_QOS_LEGACY) */
    if(WAIT())return 82;
    return runs==1&&priorities[0]==0x8ff?42:90;   /* libpthread rebuilt the priority from the kernel's upcall flags */
}""", WORKQ)
        self.assertEqual(result['exitCode'], 42)
        setup = [c for c in calls(result, 368) if c.get('options') == '0x400']
        self.assertEqual(setup[0]['dispatchConfig']['version'], 2)  # real WQOPS_SETUP_DISPATCH config
        created = [e for e in thread_events(result, 'create') if e.get('workqueue')]
        self.assertEqual([(e['thread'], e['qos']) for e in created], [(2, 4)])
        parked = [c for c in calls(result, 368) if c.get('parked')]
        self.assertEqual(len(parked), 1)  # the worker returned with WQOPS_THREAD_RETURN and parked

    def test_a_later_request_reuses_the_parked_thread(self):
        result = guest(WORKQ_PRELUDE + r"""
int main(void){
    if(WQ_INIT())return 80;
    if(ADD(1,0x8ff)||WAIT())return 81;
    if(ADD(1,0x8ff)||WAIT())return 82;
    return runs==2&&selves[0]==selves[1]?42:90;  /* same pthread TSD both times */
}""", WORKQ)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len([e for e in thread_events(result, 'create') if e.get('workqueue')]), 1)
        self.assertEqual(len([e for e in thread_events(result, 'wake') if e.get('value') == 'workqueue reuse']), 1)

    def test_kqueue_entry_points_stop_by_name(self):
        with self.assertRaisesRegex(runtime.ExecutionBlocked, r'kevent_qos \(BSD 374.*no events were synthesized'):
            guest(r"""
int main(void){ return ((int(*)(int,void*,int,void*,int,void*,void*,unsigned))N_kevent_qos)(-1,0,0,0,0,0,0,0)==0?42:43; }""", ['_kevent_qos'])

    def test_real_kqueue_gives_a_descriptor_that_is_not_a_file(self):
        # Real FSEventStreamCreate calls real kqueue(). xnu kqueue_internal and its fileops. No knote is registered yet: a change stops by name, next test.
        result = guest(r"""
static long raw(long number,long a,long b,long c){
    register long x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c,x16 __asm__("x16")=number;long failed;
    __asm__ volatile("svc #0x80\ncset %[failed],cs":[failed]"=r"(failed),"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x16)::"memory","cc");
    return failed?-x0:x0;
}
int main(void){
    char byte;
    int first=((int(*)(void))N_kqueue)();
    if(first<3)return 90;
    int second=((int(*)(void))N_kqueue)();
    if(second!=first+1)return 91;                           /* The same table as files: the lowest free number. */
    if(raw(92,first,2,1))return 92;                         /* F_SETFD, FD_CLOEXEC */
    if(raw(92,first,3,0)!=2)return 93;                      /* F_GETFL: O_RDWR */
    if(raw(3,first,(long)&byte,1)!=-6)return 94;            /* read: ENXIO */
    if(raw(199,first,0,0)!=-29)return 95;                   /* lseek: ESPIPE */
    if(((int(*)(int))N_close)(first))return 96;
    if(((int(*)(void))N_kqueue)()!=first)return 97;         /* Closing frees the number. */
    return 42;
}""", ['_kqueue', '_close'])
        self.assertEqual(result['exitCode'], 42)

    def test_a_vnode_watch_registers_and_never_fires_on_a_read_only_view(self):
        # Real FSEvents watches "/" this way: EVFILT_VNODE, EV_ADD|EV_CLEAR, NOTE_DELETE|WRITE|EXTEND|RENAME, on an O_EVTONLY descriptor.
        with tempfile.TemporaryDirectory() as view:
            (Path(view) / 'folder').mkdir()
            result = guest_in_view(r"""
struct kev { unsigned long ident; short filter; unsigned short flags; unsigned fflags; long data; void *udata; };
struct span { long seconds, nanoseconds; };
#define KEVENT ((int(*)(int,struct kev*,int,struct kev*,int,struct span*))N_kevent)
#define OPEN ((int(*)(const char*,int,...))N_open)
int main(void){
    int kq=((int(*)(void))N_kqueue)(),fd=OPEN("/folder",0x8000);
    if(kq<3||fd<3)return 90;
    struct kev add={fd,-4,0x21,0x27,0,0},out[2];struct span now={0,0};
    if(KEVENT(kq,&add,1,0,0,0))return 91;                 /* Real call: nothing asked back. */
    if(KEVENT(kq,0,0,out,2,&now))return 92;               /* A poll: nothing has happened, and nothing can. */
    struct kev remove={fd,-4,0x2,0,0,0};
    if(KEVENT(kq,&remove,1,0,0,0))return 93;
    if(KEVENT(kq,&remove,1,0,0,0)!=-1)return 94;          /* ENOENT: already gone. */
    if(KEVENT(kq,&add,1,0,0,0))return 95;
    if(((int(*)(int))N_close)(fd))return 96;              /* The watch goes with its descriptor. */
    if(KEVENT(kq,&remove,1,0,0,0)!=-1)return 97;
    struct kev bad={99,-4,0x21,0x27,0,0};
    if(KEVENT(kq,&bad,1,0,0,0)!=-1)return 98;             /* EBADF */
    if(KEVENT(99,&add,0,0,0,0)!=-1)return 99;
    return 42;
}""", ['_kqueue', '_kevent', '_open', '_close'], view)
            self.assertEqual(result['exitCode'], 42)

    def test_waiting_on_a_watch_that_can_never_fire_stops_by_name(self):
        with tempfile.TemporaryDirectory() as view:
            with self.assertRaisesRegex(runtime.ExecutionBlocked, r'kevent \(BSD 363'):
                guest_in_view(r"""
struct kev { unsigned long ident; short filter; unsigned short flags; unsigned fflags; long data; void *udata; };
int main(void){
    int kq=((int(*)(void))N_kqueue)();struct kev out[1];
    return ((int(*)(int,struct kev*,int,struct kev*,int,void*))N_kevent)(kq,0,0,out,1,0)==0?42:43;
}""", ['_kqueue', '_kevent'], view)

    def test_a_user_change_on_a_descriptor_kqueue_registers_without_inventing_an_event(self):
        result=guest(r"""
struct kev { unsigned long ident; short filter; unsigned short flags; unsigned fflags; long data; void *udata; };
int main(void){
    struct kev change={7,-10,1,0,0,0};
    int kq=((int(*)(void))N_kqueue)();
    return ((int(*)(int,struct kev*,int,struct kev*,int,void*))N_kevent)(kq,&change,1,0,0,0)==0?42:43;
}""", ['_kqueue', '_kevent'])
        self.assertEqual(result['exitCode'],42)

    def test_descriptor_user_trigger_clear_receipts_and_bounded_output(self):
        result=guest(r"""
struct kev {u64 ident;short filter;unsigned short flags;unsigned fflags;long data;void*udata;};
#define KQ ((int(*)(int,struct kev*,int,struct kev*,int,void*))N_kevent)
int main(void){
 int q=((int(*)(void))N_kqueue)();struct timespec_ zero={0,0};struct kev out[2];
 struct kev changes[2]={{0,-10,0x21,0,0,0},{7,-10,0x21,0,0,0}};
 if(KQ(q,changes,2,out,2,&zero))return 90;
 changes[0]=(struct kev){0,-10,0,0xc1000055,42,(void*)0xCAFE};
 changes[1]=(struct kev){7,-10,0,0x01000000,11,0};
 if(KQ(q,changes,2,out,1,&zero)!=1||out[0].ident!=0||out[0].fflags!=0x55||out[0].data!=42||out[0].udata!=(void*)0xCAFE)return 91;
 if(KQ(q,0,0,out,1,&zero)!=1||out[0].ident!=7)return 92;
 if(KQ(q,0,0,out,2,&zero)!=0)return 93;
 changes[0]=(struct kev){0,-10,0x42,0,0,0};
 if(KQ(q,changes,1,out,1,&zero)!=1||!(out[0].flags&0x4000)||out[0].data)return 94;
 if(KQ(q,changes,1,out,1,&zero)!=1||out[0].data!=2)return 95;
 return 42;
}""",['_kqueue','_kevent'])
        self.assertEqual(result['exitCode'],42)

    def test_descriptor_user_wait_wakes_only_after_a_real_other_thread_trigger(self):
        result=guest(r"""
struct kev {u64 ident;short filter;unsigned short flags;unsigned fflags;long data;void*udata;};
#define KQ ((int(*)(int,struct kev*,int,struct kev*,int,void*))N_kevent)
static int q;static volatile int waiting,done;
static void*worker(void*unused){struct kev out;waiting=1;int n=KQ(q,0,0,&out,1,0);done=n==1&&out.ident==0&&out.data==77;return 0;}
int main(void){
 q=((int(*)(void))N_kqueue)();struct kev change={0,-10,0x21,0,0,0};void*thread=0;
 if(KQ(q,&change,1,0,0,0))return 90;
 if(CREATE(&thread,0,worker,0))return 91;
 while(!waiting)YIELD();
 for(int n=0;n<20;n++)YIELD();if(done)return 92;
 change.flags=0;change.fflags=0x1000000;change.data=77;
 if(KQ(q,&change,1,0,0,0)||JOIN(thread,0)||!done)return 93;
 struct kev out;struct timespec_ timeout={0,2000000};
 if(KQ(q,0,0,&out,1,&timeout))return 94;
 return 42;
}""",['_kqueue','_kevent',*THREADS,'_sched_yield'])
        self.assertEqual(result['exitCode'],42)
        self.assertTrue(any(e.get('wait',{}).get('on')=='descriptor kevent' for e in thread_events(result) if isinstance(e.get('wait'),dict)))

    def test_workqueue_kqueue_registers_user_events_with_xnu_answers(self):
        result = guest(r"""
struct kev { u64 ident; short filter; unsigned short flags; unsigned qos; u64 udata; unsigned fflags, xflags; long data; u64 ext[4]; };
#define KQ ((int(*)(int,struct kev*,int,struct kev*,int,void*,void*,unsigned))N_kevent_qos)
int main(void){
    struct kev add={7,-10,0x21,0,0x55,0,0,0,{0}}, out[2];
    if(KQ(-1,&add,1,0,0,0,0,0x21)!=0)return 90;                /* EV_ADD|EV_CLEAR on the workq kqueue: no output */
    struct kev twice={7,-10,0x21|0x40,0,0x55,0,0,0,{0}};          /* EV_RECEIPT: the registration result comes back */
    if(KQ(-1,&twice,1,out,1,0,0,0x23)!=1)return 91;
    if(!(out[0].flags&0x4000)||out[0].data!=0)return 92;        /* EV_ERROR with data 0: success */
    struct kev missing={8,-10,0x2|0x40,0,0,0,0,0,{0}};           /* EV_DELETE of an unknown knote, with receipt */
    if(KQ(-1,&missing,1,out,1,0,0,0x23)!=1||out[0].data!=2)return 93;  /* ENOENT */
    if(KQ(-1,&add,1,out,2,0,0,0x21)!=-1)return 94;              /* asking a workq kqueue for events: EINVAL */
    struct kev del={7,-10,0x2,0,0,0,0,0,{0}};
    if(KQ(-1,&del,1,0,0,0,0,0x21)!=0)return 95;
    if(KQ(-1,&del,1,0,0,0,0,0x21)!=-1)return 96;                /* already deleted: ENOENT as the call's error */
    return 42;
}""", ['_kevent_qos'])
        self.assertEqual(result['exitCode'], 42)

    def test_real_dispatch_workloop_runs_work_on_a_workloop_servicer_thread(self):
        result = guest(r"""
static void *sema; static volatile int value;
static void work(void *context){ value=(int)(long)context; ((long(*)(void*))N_dispatch_semaphore_signal)(sema); }
int main(void){
    sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    void *loop=((void*(*)(const char*))N_dispatch_workloop_create)("test.loop");
    if(!loop)return 90;
    ((void(*)(void*,void*,void(*)(void*)))N_dispatch_async_f)(loop,(void*)42L,work);
    if(((long(*)(void*,unsigned long))N_dispatch_semaphore_wait)(sema,~0UL))return 92;
    /* Signalling makes main runnable before the callback returns. Let the
       servicer finish and park before process exit, also with short slices. */
    ((int(*)(void))N_sched_yield)();
    return value;
}""", ['_dispatch_workloop_create', '_dispatch_async_f', '_dispatch_semaphore_create', '_dispatch_semaphore_wait', '_dispatch_semaphore_signal', '_sched_yield'])
        self.assertEqual(result['exitCode'], 42)
        actions = [e['action'] for e in thread_events(result)]
        self.assertIn('workloop request', actions)  # kevent_id EVFILT_WORKLOOP NOTE_WL_THREAD_REQUEST from real libdispatch
        delivered = thread_events(result, 'workloop deliver')
        self.assertEqual([e['events'] for e in delivered], [1])  # the thread request's own event, below the pthread_t
        returns = [c for c in calls(result, 368) if c.get('options') == '0x100']
        self.assertEqual(len(returns), 1)  # WQOPS_THREAD_WORKLOOP_RETURN, which deleted the request and parked
        self.assertTrue(returns[0].get('parked'))

    def test_workloop_sync_wait_blocks_until_a_matching_wake(self):
        result = guest(r"""
struct kev { u64 ident; short filter; unsigned short flags; unsigned qos; u64 udata; unsigned fflags, xflags; long data; u64 ext[4]; };
#define KQ ((int(*)(u64,struct kev*,int,void*,int,void*,void*,unsigned))N_kevent_id)
static volatile int seen;
static void *work(void *arg){
    struct kev wake={7,-17,0x9,0,0,8,0,0,{0}};
    seen=1;
    return (void*)(long)KQ(0x1234,&wake,1,0,0,0,0,0x401);
}
int main(void){
    void *thread=0,*value=(void*)9;
    if(CREATE(&thread,0,work,0))return 90;
    struct kev wait={7,-17,0x9,0,0,4,0,0,{0}};
    if(KQ(0x1234,&wait,1,0,0,0,0,0x401))return 91;
    if(!seen)return 92;
    if(JOIN(thread,&value)||value)return 93;
    /* Wake is sticky: a later WAIT on this same gate must not block. */
    if(KQ(0x1234,&wait,1,0,0,0,0,0x401))return 94;
    struct kev del={7,-17,2,0,0,8,0,0,{0}};
    return KQ(0x1234,&del,1,0,0,0,0,0x401)?95:42;
}""", THREADS + ['_kevent_id'], timeout_s=30)
        self.assertEqual(result['exitCode'], 42)
        self.assertEqual(len([e for e in thread_events(result, 'block') if e['wait']['on'] == 'workloop_sync']), 1)

    def test_real_dispatch_after_runs_on_time_through_the_manager_thread_and_a_kernel_timer(self):
        symbols = ['_dispatch_semaphore_create', '_dispatch_semaphore_wait', '_dispatch_semaphore_signal',
                   '_dispatch_get_global_queue', '_dispatch_after_f', '_dispatch_time', '_mach_absolute_time']
        result = guest(r"""
static void *sema; static volatile u64 fired;
static void tick(void *c){ fired=((u64(*)(void))N_mach_absolute_time)(); ((long(*)(void*))N_dispatch_semaphore_signal)(sema); }
int main(void){
    u64 start=((u64(*)(void))N_mach_absolute_time)();
    sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    void *queue=((void*(*)(long,unsigned long))N_dispatch_get_global_queue)(0,0);
    ((void(*)(u64,void*,void*,void(*)(void*)))N_dispatch_after_f)(((u64(*)(u64,long))N_dispatch_time)(0,300000000),queue,0,tick);
    if(((long(*)(void*,u64))N_dispatch_semaphore_wait)(sema,((u64(*)(u64,long))N_dispatch_time)(0,8000000000L)))return 90;
    return fired-start>=7200000?42:91;             /* never early: 300 ms is 7200000 ticks at the 125/3 timebase */
}""", symbols, timeout_s=60)
        self.assertEqual(result['exitCode'], 42)
        changes = [c for e in result['machTraps'] for c in e.get('changes') or []]
        self.assertTrue([c for c in changes if c['filter'] == 'TIMER'], 'libdispatch never armed a kernel timer')
        upcalls = [e for e in thread_events(result, 'kevent deliver')]
        self.assertTrue(upcalls)

    def test_a_cancelled_dispatch_timer_never_runs_and_a_later_one_still_does(self):
        symbols = ['_dispatch_semaphore_create', '_dispatch_semaphore_wait', '_dispatch_semaphore_signal',
                   '_dispatch_get_global_queue', '_dispatch_time', '_dispatch_source_create', '_dispatch_source_set_timer',
                   '_dispatch_source_set_event_handler_f', '_dispatch_source_cancel', '_dispatch_resume', '__dispatch_source_type_timer']
        result = guest(r"""
static void *sema; static volatile int early, late;
static void first(void *c){ early=1; }
static void second(void *c){ late=1; ((long(*)(void*))N_dispatch_semaphore_signal)(sema); }
static void *timer(void *queue, void(*work)(void*), long nanoseconds){
    void *s=((void*(*)(void*,u64,u64,void*))N_dispatch_source_create)((void*)N__dispatch_source_type_timer,0,0,queue);
    ((void(*)(void*,u64,u64,u64))N_dispatch_source_set_timer)(s,((u64(*)(u64,long))N_dispatch_time)(0,nanoseconds),~0ULL,0);
    ((void(*)(void*,void(*)(void*)))N_dispatch_source_set_event_handler_f)(s,work);
    ((void(*)(void*))N_dispatch_resume)(s);
    return s;
}
int main(void){
    sema=((void*(*)(long))N_dispatch_semaphore_create)(0);
    void *queue=((void*(*)(long,unsigned long))N_dispatch_get_global_queue)(0,0);
    void *cancelled=timer(queue,first,200000000);
    ((void(*)(void*))N_dispatch_source_cancel)(cancelled);
    timer(queue,second,600000000);
    if(((long(*)(void*,u64))N_dispatch_semaphore_wait)(sema,((u64(*)(u64,long))N_dispatch_time)(0,8000000000L)))return 90;
    return early?91:late?42:92;
}""", symbols, timeout_s=60)
        self.assertEqual(result['exitCode'], 42)

    def test_a_request_without_a_qos_is_refused_as_xnu_refuses_it(self):
        result = guest(WORKQ_PRELUDE + r"""
int main(void){
    if(WQ_INIT())return 80;
    return ADD(1,0)==22?42:90;                    /* THREAD_QOS_UNSPECIFIED: EINVAL */
}""", WORKQ)
        self.assertEqual(result['exitCode'], 42)


if __name__ == '__main__':
    unittest.main(verbosity=2)
