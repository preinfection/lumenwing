"""Guest threads for the one emulated task: a scheduler on one Unicorn CPU, cooperative up to a time slice.

Every guest thread shares the one CPU. A thread runs until it blocks in the kernel (ulock, semaphore,
join), yields (thread_switch, swtch_pri) or terminates; the next runnable thread then runs, in FIFO
order. There is no timer interrupt. A guest that busy-waits without entering the kernel never lets
another thread run; real Apple code yields or blocks in the kernel when it waits.

Time slice: a thread that keeps running for SLICE_NS gives way at its next kernel call, after that call
has returned, and timed waits that have come due expire there too. Only then does host time affect the
interleaving. Measured on r58, real Xcode: a press on a button started a display update cycle that takes
longer than its own period, so real Xcode's main thread never blocked. _NSEventThread, which receives
WindowServer's events, and new workqueue threads stayed runnable for good, so clicks went unread. A real
kernel preempts far more often, so real code cannot depend on the absence of this.

Kernel behaviour follows Darling's copies of Apple's sources: libpthread kern/kern_support.c
(bsdthread_register, bsdthread_create, bsdthread_terminate), xnu bsd/kern/sys_ulock.c (ulock_wait2,
ulock_wake) and osfmk/kern/sync_sema.c (semaphore traps). Anything else stops by name.
"""
import guest_clock as guest_time
import collections, os, struct, time
from unicorn import arm64_const as regs
from arm64_mach import MachVM

# Saved per thread. Q registers cover the FP/SIMD file; TPIDRRO_EL0 is the TSD base Apple code reads.
CONTEXT = ([getattr(regs, f'UC_ARM64_REG_X{i}') for i in range(29)] +
           [regs.UC_ARM64_REG_X29, regs.UC_ARM64_REG_X30, regs.UC_ARM64_REG_SP, regs.UC_ARM64_REG_PC,
            regs.UC_ARM64_REG_NZCV, regs.UC_ARM64_REG_FPCR, regs.UC_ARM64_REG_FPSR,
            regs.UC_ARM64_REG_TPIDR_EL0, regs.UC_ARM64_REG_TPIDRRO_EL0] +
           [getattr(regs, f'UC_ARM64_REG_Q{i}') for i in range(32)])
CARRY = 1 << 29

# libpthread kern_internal.h
PTHREAD_START_CUSTOM = 0x01000000
PTHREAD_START_SETSCHED = 0x02000000
PTHREAD_START_QOSCLASS = 0x08000000
PTHREAD_START_TSD_BASE_SET = 0x10000000
PTHREAD_START_SUSPENDED = 0x20000000
MAX_PTHREAD_SIZE = 64 * 1024
# DISPATCHFUNC | FINEPRIO | BSDTHREADCTL | SETSELF | QOS_MAINTENANCE | KEVENT | WORKLOOP | QOS_DEFAULT.
# WORKLOOP: libpthread keeps libdispatch's workloop callback only with this bit, and libdispatch uses workloops anyway;
# arm64_kqueue serves kevent_id thread requests (NOTE_WL_SYNC_* stop by name).
# KEVENT: 27.2 libdispatch stops at init without it ("BUG IN LIBDISPATCH: Missing Kevent WORKQ support"), yet plain
# dispatch_async uses only the workqueue. Every kqueue entry point (kqueue, kevent, kevent64, kevent_qos, kevent_id)
# stops by name below, so a program that needs kqueue stops instead of being answered falsely.
PTHREAD_FEATURES = 0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x40 | 0x80 | 0x100 | 0x40000000  # 0x100: the cooperative workqueue (WQOPS_QUEUE_REQTHREADS2)
KQUEUE_CALLS = {362: 'kqueue', 363: 'kevent', 369: 'kevent64', 374: 'kevent_qos', 375: 'kevent_id'}
BSDTHREAD_CTL_QOS_OVERRIDE_START, BSDTHREAD_CTL_QOS_OVERRIDE_END, BSDTHREAD_CTL_SET_SELF = 0x40, 0x80, 0x100
BSDTHREAD_CTL_QOS_OVERRIDE_RESET, BSDTHREAD_CTL_QOS_OVERRIDE_DISPATCH, BSDTHREAD_CTL_QOS_MAX_PARALLELISM = 0x200, 0x400, 0x800
BSDTHREAD_CTL_WORKQ_ALLOW_KILL, BSDTHREAD_CTL_SET_QOS = 0x1000, 0x10
BSDTHREAD_CTL_ASYNC_OVERRIDE_ADD, BSDTHREAD_CTL_ASYNC_OVERRIDE_RESET = 0x401, 0x402
SET_SELF_QOS, SET_SELF_VOUCHER, SET_SELF_FIXEDPRIORITY, SET_SELF_TIMESHARE, SET_SELF_KEVENT_UNBIND = 0x1, 0x2, 0x4, 0x8, 0x10
THREAD_QOS_LAST, THREAD_QOS_MIN_TIER_IMPORTANCE = 7, -15
EPERM, EBADMSG = 1, 94
REGISTRATION_BYTES = 52  # struct _pthread_registration_data as this kernel knows it (packed)
THREAD_QOS_LEGACY = 4

# xnu bsd/sys/ulock.h
UL_COMPARE_AND_WAIT, UL_UNFAIR_LOCK, UL_COMPARE_AND_WAIT_SHARED = 1, 2, 3
UL_UNFAIR_LOCK64_SHARED, UL_COMPARE_AND_WAIT64, UL_COMPARE_AND_WAIT64_SHARED = 4, 5, 6
ULF_WAKE_ALL, ULF_WAKE_THREAD, ULF_WAKE_ALLOW_NON_OWNER = 0x100, 0x200, 0x400
ULF_WAIT_WORKQ_DATA_CONTENTION, ULF_WAIT_CANCEL_POINT, ULF_WAIT_ADAPTIVE_SPIN = 0x10000, 0x20000, 0x40000
ULF_NO_ERRNO = 0x01000000
ULF_WAIT_MASK = ULF_NO_ERRNO | ULF_WAIT_WORKQ_DATA_CONTENTION | ULF_WAIT_CANCEL_POINT | ULF_WAIT_ADAPTIVE_SPIN
ULF_WAKE_MASK = ULF_NO_ERRNO | ULF_WAKE_ALL | ULF_WAKE_THREAD | ULF_WAKE_ALLOW_NON_OWNER

# Darwin errno and kern_return_t values used here.
ENOENT, ESRCH, EINTR, EFAULT, EINVAL, EDOM, EALREADY, ETIMEDOUT, EOWNERDEAD = 2, 3, 4, 14, 22, 33, 37, 60, 105
KERN_SUCCESS, KERN_INVALID_ARGUMENT, KERN_INVALID_NAME, KERN_INVALID_VALUE = 0, 4, 15, 18
KERN_INVALID_CAPABILITY, KERN_NOT_WAITING, KERN_TERMINATED, KERN_OPERATION_TIMED_OUT = 20, 24, 37, 49
MACH_PORT_DEAD = 0xffffffff
ENOTSUP = 45

# Workqueue: xnu bsd/pthread/workqueue_syscalls.h, priority_private.h, workqueue_internal.h; libpthread kern_support.c
WQOPS_THREAD_RETURN, WQOPS_QUEUE_NEWSPISUPP, WQOPS_QUEUE_REQTHREADS = 0x004, 0x010, 0x020
WQOPS_THREAD_KEVENT_RETURN, WQOPS_SET_EVENT_MANAGER_PRIORITY, WQOPS_THREAD_WORKLOOP_RETURN = 0x040, 0x080, 0x100
WQOPS_SHOULD_NARROW, WQOPS_SETUP_DISPATCH = 0x200, 0x400
# Read 2026-11-29 from real 27.2 libpthread: _pthread_workqueue_add_cooperativethreads calls workq_kernreturn(48, NULL, count, priority) with no feature
# check, and _pthread_wqthread turns start flag 0x1000000 into priority flag 0x08000000 (the cooperative pool, where Swift concurrency's global
# executor runs its tasks). Answering EINVAL left every Swift task unstarted: real simdiskimaged never ran performInitialScanAndMount.
WQOPS_QUEUE_REQTHREADS2, WQ_FLAG_THREAD_COOPERATIVE, PRIORITY_COOPERATIVE_FLAG = 0x030, 0x1000000, 0x08000000
WQ_FLAG_THREAD_PRIO_QOS, WQ_FLAG_THREAD_OVERCOMMIT, WQ_FLAG_THREAD_REUSE = 0x4000, 0x10000, 0x20000
WQ_FLAG_THREAD_NEWSPI, WQ_FLAG_THREAD_TSD_BASE_SET = 0x40000, 0x200000
WQ_FLAG_THREAD_KEVENT, WQ_FLAG_THREAD_WORKLOOP, WQ_FLAG_THREAD_EVENT_MANAGER = 0x80000, 0x400000, 0x100000
WQ_KEVENT_LIST_LEN, KEVENT_QOS_SIZE = 16, 72
PRIORITY_QOS_CLASS_MASK, PRIORITY_OVERCOMMIT_FLAG, PRIORITY_EVENT_MANAGER_FLAG = 0x003fff00, 0x80000000, 0x02000000
PTH_DEFAULT_STACKSIZE, PTHREAD_T_OFFSET = 512 * 1024, 12 * 1024
WQ_MAX_THREADS = 512                      # WORKQUEUE_MAXTHREADS
WQ_MAX_CONSTRAINED = 64                   # max(64, 1 CPU * WORKQUEUE_CONSTRAINED_FACTOR 5)


class GuestThread:
    def __init__(self, ident, port, kind):
        self.ident = ident; self.port = port; self.kind = kind
        self.state = 'runnable'      # runnable, running, blocked, exited
        self.context = None          # register values while not on the CPU
        self.wait = None             # description of what a blocked thread waits for
        self.deadline = None         # host monotonic ns at which a timed wait expires
        self.frames = []             # this thread's guest callback frames (arm64_callbacks)
        self.pthread = None
        self.on_timeout = None
        self.qos = 0                 # THREAD_QOS_POLICY tier; 0 = no QoS policy
        self.overcommit = False; self.cooperative = False
        self.on_resume = None        # called when a woken thread is put back on the CPU
        self.suspend_count = 0       # user suspend count, independent of IPC waits

    def runnable(self):
        return self.state == 'runnable' and not getattr(self, 'suspend_count', 0)

    def describe(self):
        return dict(thread=self.ident, port=hex(self.port), kind=self.kind, state=self.state,
                    wait=self.wait, suspendCount=getattr(self, 'suspend_count', 0),
                    pthread=hex(self.pthread) if self.pthread else None)


class ThreadedMachVM(MachVM):
    """MachVM plus guest threads. Thread-related calls are handled here; all others go to MachVM."""
    THREAD_BSD = frozenset((186, 301, 302, 303, 304, 305, 306, 307, 308, 312, 331, 360, 361, 362, 363, 366, 367, 368, 369, 372, 374, 375, 478, 515, 516, 530, 544))
    BSD_SYSCALLS = MachVM.BSD_SYSCALLS | THREAD_BSD
    # 27.2 libpthread crashes ("BUG IN LIBPTHREAD: Missing required kernel support") if any feature is claimed
    # without all of FINEPRIO|BSDTHREADCTL|SETSELF|QOS_MAINTENANCE|QOS_DEFAULT, so they are claimed together.
    FEATURES_READY = True
    THREAD_TRAPS = frozenset((-27, -33, -34, -35, -36, -37, -38, -39, -59, -61))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        main = GuestThread(1, self.THREAD, 'main'); main.state = 'running'
        self.threads = {main.port: main}; self.current = main; self.next_ident = 2
        self.run_queue = collections.deque()
        self.ulocks = {}             # address -> dict(opcode, owner thread or None, waiters [threads])
        self.registration = None
        self.switches = 0; self.active_event = None
        self.deadline_preempt = os.environ.get('LUMENWING_DEADLINE_PREEMPT') == '1'
        self.deadline_preemptions = 0
        self.deadline_checked_at = 0
        from arm64_psynch import Psynch
        self.psynch = Psynch(self)
        self.workq = None            # created by workq_open, as xnu's struct workqueue
        from arm64_kqueue import KQueue
        self.kqueue = KQueue(self)    # the process's workqueue kqueue (kqworkq)

    # ----- scheduler -----------------------------------------------------------------------------------
    def save(self, thread):
        if os.environ.get('LUMENWING_NATIVE_THREAD_CONTEXT')=='1':
            from arm64_native_context import SavedContext
            saved=getattr(thread,'native_saved_context',None)
            if saved is None:
                saved=thread.native_saved_context=SavedContext(self.machine,CONTEXT)
            else:saved.update(self.machine)
            thread.context = saved
        else:
            thread.context = [self.machine.reg_read(r) for r in CONTEXT]

    def load(self, thread):
        from arm64_native_context import SavedContext
        if isinstance(thread.context,SavedContext):thread.context.restore(self.machine)
        else:
            for register, value in zip(CONTEXT, thread.context): self.machine.reg_write(register, value)
        thread.context = None

    def reset_restartable_pcs(self):
        """task_restartable_ranges_synchronize (xnu kern/restartable.c): every other thread with a PC in a range resumes at
        its recovery point. xnu does this by AST on return to user; a thread off the CPU here is reset in its saved context."""
        ranges = getattr(self, 'restartable_ranges', None)
        if not ranges: return
        slot = CONTEXT.index(regs.UC_ARM64_REG_PC)
        for thread in self.threads.values():
            if thread is self.current or thread.state == 'exited' or thread.context is None: continue
            recovery = self.restartable_recovery(ranges, thread.context[slot])
            if recovery is not None:
                self.record(dict(kind='thread', action='restartable reset', thread=thread.ident, pc=hex(thread.context[slot]), recovery=hex(recovery)))
                thread.context[slot] = recovery

    def callbacks(self):
        from arm64_callbacks import Callbacks
        return Callbacks.for_machine(self.machine)

    # Keep the historical slice unless the caller requests a shorter UI
    # quantum. A 500 ms slice can keep a runnable display thread off CPU for
    # many refresh intervals while another guest thread performs work.
    SLICE_NS = int(os.environ.get('LUMENWING_SLICE_NS', '500000000'))
    slice_started = 0
    preemptions = 0

    def timed_threads(self):
        """The threads in a timed wait, in creation order. block() is the only way into one, so only those are looked at:
        idle workers and threads that ended stay in self.threads and used to be scanned every time."""
        timed = self.__dict__.get('timed_waits')
        if timed is None:  # first use, or a kernel made before a live reload
            timed = self.timed_waits = {t.ident: t for t in self.threads.values()}
        waiting = []
        for ident, thread in list(timed.items()):
            # The second test is for fork, whose child keeps only the calling thread.
            if thread.state == 'blocked' and thread.deadline is not None and self.threads.get(thread.port) is thread:
                waiting.append(thread)
            else: del timed[ident]
        waiting.sort(key=lambda t: t.ident)
        return waiting

    def expire_due(self, now):
        """Timed waits whose deadline has passed, while some thread still runs, so no idle wait will reach them.
        Each thread is tested again at its turn, because an earlier one's timeout can wake it."""
        awakened=[]
        for thread in self.timed_threads():
            if thread.state == 'blocked' and thread.deadline is not None and thread.deadline <= now:
                deadline=thread.deadline
                thread.on_timeout(thread)
                if thread.runnable():awakened.append((deadline,thread))
        return awakened

    def flush_stderr(self, force=False):
        """The guest's real stderr, kept current in <live folder>/stderr.txt. It was only written at the run's end, and real Xcode's own report of an uncaught exception goes there (r71). Here, not in arm64_live, because arm64_live is not reloaded in a live run. Read only on the guest."""
        now = guest_time.monotonic()
        if not force and now - self.__dict__.get('stderr_at', 0) < 2: return  # checked first: this runs after every kernel call
        self.stderr_at = now
        folder = os.environ.get('LUMENWING_LIVE_DIR')
        if folder and os.environ.get('LUMENWING_THREAD_CPU') == '1':  # per-guest-thread host time, sampled every 2 s
            stamp = guest_time.monotonic_ns(); current = self.__dict__.get('current')
            totals = {t.ident: getattr(t, 'cpu_ns', 0) + (stamp - getattr(self, 'slice_started', stamp) if t is current else 0) for t in self.threads.values()}
            with open(os.path.join(folder, 'threads-cpu.jsonl'), 'a') as stream: stream.write(__import__('json').dumps(dict(at=stamp, pid=os.getpid(), cpu=totals, kinds={t.ident: t.kind for t in self.threads.values()}, syscalls=self.__dict__.get('syscall_profile'))) + '\n')
        streams = self.__dict__.get('captured_streams')
        if not folder or not streams: return
        if os.environ.get('LUMENWING_LIVE_STDOUT')=='1' and streams.get(1):
            data=streams[1];start=self.__dict__.get('stdout_written',0)
            if len(data)>start:
                with open(os.path.join(folder,'stdout.txt'),'ab') as stream:stream.write(bytes(data[start:]))
                self.stdout_written=len(data)
        data = streams.get(2); start = self.__dict__.get('stderr_written', 0)
        if data is None or len(data) == start: return
        with open(os.path.join(folder, 'stderr.txt'), 'ab') as stream: stream.write(bytes(data[start:]))
        self.stderr_written = len(data)
    def preempt_if_due(self):
        """Called between kernel calls, outside the CPU, with the current thread's call already returned."""
        self.flush_stderr()
        if self.__dict__.get('itimer_real') or self.__dict__.get('pending_signals'):
            # The return to user mode, where xnu delivers a signal (arm64_signals): after this call, never in the middle of one.
            from arm64_signals import deliver_pending
            deliver_pending(self)
        if getattr(self.current, 'suspend_count', 0):
            self.switch()
            return
        now = guest_time.monotonic_ns()
        if getattr(self,'deadline_preempt',False) and now>=getattr(self,'deadline_checked_at',0):
            self.deadline_checked_at=now+1_000_000;self.expired_at=now
            awakened=self.expire_due(now)
            if awakened:
                # A real timed wait must not sit behind the rest of a 500 ms
                # compute slice. The interrupted thread returns to the normal
                # FIFO queue; untimed wakeups keep their existing ordering.
                _,chosen=min(awakened,key=lambda item:(item[0],item[1].ident))
                self.run_queue.remove(chosen)
                self.run_queue.appendleft(chosen)
                self.preemptions+=1
                self.deadline_preemptions+=1
                self.switch()
                return
        if now - self.slice_started < self.SLICE_NS:
            # switch() starts a new slice, so threads that keep handing the CPU to each other never reach the end of one, and
            # timed waits, timers and other tasks' messages went unserved for as long as they did. Serve them once a slice of
            # real time anyway. Nothing is preempted: what wakes joins the end of the run queue.
            if now - self.__dict__.setdefault('expired_at', now) >= self.SLICE_NS:
                self.expired_at = now
                self.expire_due(now)
            return
        self.slice_started = self.expired_at = now
        self.expire_due(now)
        if any(t.runnable() for t in self.run_queue):
            self.preemptions += 1
            self.switch()

    def switch(self):
        """Leave the current thread (its context must already hold its resume point) and run the next."""
        previous = self.current
        if previous.state == 'running': previous.state = 'runnable'; self.run_queue.append(previous)
        while True:
            while self.run_queue and not self.run_queue[0].runnable(): self.run_queue.popleft()
            if self.run_queue: break
            self.expire_earliest_deadline()
        chosen = self.run_queue.popleft()
        callbacks = self.callbacks()
        if callbacks is not None and chosen is not previous:
            previous.frames = callbacks.frames; callbacks.frames = chosen.frames
        if previous.state != 'exited' and previous.context is None and chosen is not previous: self.save(previous)
        # A thread that blocked carries a saved context holding its kernel result, even when it is the one
        # chosen again (a timed wait with no other thread runnable), so load whatever context exists.
        if chosen.context is not None: self.load(chosen)
        if chosen.on_resume is not None:
            resume, chosen.on_resume = chosen.on_resume, None
            resume(chosen)
        event = getattr(chosen, 'blocked_event', None)
        if event is not None:  # the call that blocked now returns: record what it returned
            chosen.blocked_event = None
            event['resumedWith'] = self.machine.reg_read(regs.UC_ARM64_REG_X0)
            if event.get('kind') == 'bsd': event['failed'] = bool(self.machine.reg_read(regs.UC_ARM64_REG_NZCV) & CARRY)
        now_ns = guest_time.monotonic_ns()
        previous.cpu_ns = getattr(previous, 'cpu_ns', 0) + now_ns - getattr(self, 'slice_started', now_ns)  # host time while it was current
        chosen.state = 'running'; self.current = chosen; self.switches += 1; self.slice_started = now_ns
        self.record(dict(kind='thread', action='run', thread=chosen.ident, previous=previous.ident))

    def expire_earliest_deadline(self):
        """No thread can run. Real time passes until the earliest timed wait expires; without one, stop."""
        timed = self.timed_threads()
        if not timed:
            raise ValueError('Every guest thread is blocked and none has a timeout; no wakeup was synthesized: ' +
                             repr([t.describe() for t in self.threads.values() if t.state != 'exited']))
        thread = min(timed, key=lambda t: (t.deadline, t.ident))
        remaining = thread.deadline - guest_time.monotonic_ns()
        if remaining > 0: guest_time.sleep(remaining / 1e9)
        thread.on_timeout(thread)

    def block(self, pc, wait, deadline=None, on_timeout=None):
        """Block the current thread inside a call whose PC is pc. Its result is set when it is woken."""
        thread = self.current
        thread.state = 'blocked'; thread.wait = wait; thread.deadline = deadline; thread.on_timeout = on_timeout
        if deadline is not None:
            if self.__dict__.get('timed_waits') is None: self.timed_threads()
            self.timed_waits[thread.ident] = thread
        thread.blocked_event = self.active_event
        self.machine.reg_write(regs.UC_ARM64_REG_PC, pc + 4)
        self.save(thread)
        self.record(dict(kind='thread', action='block', thread=thread.ident, wait=wait))
        self.switch()

    def wake(self, thread, value, failed=None, on_resume=None):
        """Make a blocked thread runnable with x0=value; failed sets or clears carry (BSD), None leaves it.
        on_resume runs when the thread is back on the CPU, for results the kernel computes only then."""
        context = thread.context
        context[CONTEXT.index(regs.UC_ARM64_REG_X0)] = value & ((1 << 64) - 1)
        if failed is not None:
            index = CONTEXT.index(regs.UC_ARM64_REG_NZCV)
            context[index] = (context[index] | CARRY) if failed else (context[index] & ~CARRY)
        thread.state = 'runnable'; thread.wait = None; thread.deadline = None; thread.on_timeout = None
        thread.on_resume = on_resume
        self.run_queue.append(thread)
        self.record(dict(kind='thread', action='wake', thread=thread.ident, value=value))

    def set_result(self, value, failed):
        """Set the running thread's syscall result in place (it already sits past its svc)."""
        self.machine.reg_write(regs.UC_ARM64_REG_X0, value & ((1 << 64) - 1))
        flags = self.machine.reg_read(regs.UC_ARM64_REG_NZCV) & ~CARRY
        self.machine.reg_write(regs.UC_ARM64_REG_NZCV, flags | (CARRY if failed else 0))

    def yield_cpu(self, pc, value):
        """Return value from the current call and let every other runnable thread run first."""
        self.machine.reg_write(regs.UC_ARM64_REG_X0, value); self.machine.reg_write(regs.UC_ARM64_REG_PC, pc + 4)
        if any(t.runnable() for t in self.run_queue): self.switch()

    def thread_report(self):
        return dict(threads=[t.describe() for t in self.threads.values()], switches=self.switches, preemptions=self.preemptions,
                    deadlinePreemptions=getattr(self,'deadline_preemptions',0),
                    deadlinePreemptionEnabled=getattr(self,'deadline_preempt',False),
                    deadlineLastCheck=getattr(self,'deadline_checked_at',0))

    # ----- dispatch ------------------------------------------------------------------------------------
    def bsd_trap(self, number, pc):
        if number not in self.THREAD_BSD: return super().bsd_trap(number, pc)
        args = [self.machine.reg_read(getattr(regs, 'UC_ARM64_REG_X' + str(i))) for i in range(8)]
        event = dict(kind='bsd', number=number, pc=hex(pc), arguments=[hex(v) for v in args],
                     thread=self.current.ident); self.record(event); self.active_event = event
        if number == 186:
            # XNU's thread_selfcounts returns ENOTSUP without CONFIG_PERVASIVE_CPI.
            # This CPU runtime does not expose physical guest cycle counters.
            return self.bsd_return(pc, event, 0, ENOTSUP)
        handler = {301: self.psynch_call, 302: self.psynch_call, 303: self.psynch_call, 304: self.psynch_call,
                   305: self.psynch_call, 306: self.psynch_call, 307: self.psynch_call, 308: self.psynch_call, 312: self.psynch_call, 360: self.bsdthread_create,
                   367: self.workq_open, 368: self.workq_kernreturn, 478: self.bsdthread_ctl,
                   362: self.kqueue_call, 363: self.kqueue_call, 369: self.kqueue_call, 374: self.kqueue_call, 375: self.kqueue_call, 361: self.bsdthread_terminate, 366: self.bsdthread_register,
                   331: self.disable_threadsignal, 372: self.thread_selfid, 515: self.ulock_wait, 516: self.ulock_wake, 530: self.kqueue_workloop_ctl, 544: self.ulock_wait2}[number]
        if handler == self.psynch_call: return handler(number, args, pc, event)
        if handler == self.kqueue_call: return handler(number, args, pc, event)
        handler(args, pc, event)

    def bsd_return(self, pc, event, value, error=0):
        event.update(returnValue=error if error else value)
        self.bsd_finish(pc, error if error else value, bool(error))

    def trap(self, number, pc):
        if number not in self.THREAD_TRAPS: return super().trap(number, pc)
        args = [self.machine.reg_read(getattr(regs, 'UC_ARM64_REG_X' + str(i))) for i in range(8)]
        event = dict(kind='mach', number=number, pc=hex(pc), arguments=[hex(v) for v in args],
                     thread=self.current.ident); self.record(event); self.active_event = event
        if number == -27:  # mach_thread_self: the calling thread's own port.
            self.mach_return(pc, event, self.send_right(self.current.port))
        elif number == -33: self.semaphore_signal(pc, event, args[0] & 0xffffffff, None, False)
        elif number == -34: self.semaphore_signal(pc, event, args[0] & 0xffffffff, None, True)
        elif number == -35: self.semaphore_signal(pc, event, args[0] & 0xffffffff, args[1] & 0xffffffff, False)
        elif number == -36: self.semaphore_wait(pc, event, args[0] & 0xffffffff, None, None)
        elif number == -37: self.semaphore_wait(pc, event, args[0] & 0xffffffff, args[1] & 0xffffffff, None)
        elif number == -38: self.semaphore_wait(pc, event, args[0] & 0xffffffff, None, (args[1] & 0xffffffff, args[2] & 0xffffffff))
        elif number == -39: self.semaphore_wait(pc, event, args[0] & 0xffffffff, args[1] & 0xffffffff, (args[2] & 0xffffffff, args[3] & 0xffffffff))
        elif number in (-59, -61): self.thread_switch(pc, event, number, args)

    def mach_return(self, pc, event, value):
        event['return'] = value
        self.machine.reg_write(regs.UC_ARM64_REG_X0, value); self.machine.reg_write(regs.UC_ARM64_REG_PC, pc + 4)

    # ----- pthread kernel support (libpthread kern/kern_support.c) ---------------------------------------
    def disable_threadsignal(self, args, pc, event):
        # xnu kern_sig.c: the exiting thread takes no more signals and cannot be canceled. This kernel
        # delivers no signals and has no cancellation, so recording the flag is the whole effect.
        self.current.signals_disabled = True
        self.bsd_return(pc, event, 0)

    def guest_thread_id(self, thread):
        # Scheduler ordinals are local to an image. LLDB's RPC peers share
        # the same thread ID space for calls in both directions. Keep the
        # scheduler's trace IDs small but namespace public IDs by guest PID.
        return self.thread_id_for_slot(thread.ident)

    def thread_selfid(self, args, pc, event):
        self.bsd_return(pc, event, self.guest_thread_id(self.current))

    def bsdthread_register(self, args, pc, event):
        threadstart, wqthread, size, data, data_size, dispatch_offset = args[0], args[1], args[2] & 0xffffffff, args[3], args[4], args[5]
        size -= (1 << 32) if size & (1 << 31) else 0
        if size < 0 or size > MAX_PTHREAD_SIZE: return self.bsd_return(pc, event, 0, EINVAL)
        fields = dict(version=0, dispatch_queue_offset=0, main_qos=0, tsd_offset=0, return_to_kernel_offset=0,
                      mach_thread_self_offset=0, stack_addr_hint=0, mutex_default_policy=0, joinable_offset_bits=0)
        copied = 0
        if data:
            if data_size < 8: return self.bsd_return(pc, event, 0, EINVAL)
            copied = min(REGISTRATION_BYTES, data_size)
            if not self.writable_pointer(data, copied): return self.bsd_return(pc, event, 0, EFAULT)
            raw = bytes(self.read(data, copied)) + bytes(REGISTRATION_BYTES - copied)
            values = struct.unpack('<QQQIIIQII', raw)
            fields = dict(zip(fields, values))
            event.update(registration={k: v for k, v in fields.items()}, registrationBytes=data_size)
            if fields['version'] != data_size: return self.bsd_return(pc, event, 0, EINVAL)
        else:
            fields['dispatch_queue_offset'] = dispatch_offset
        if self.registration is not None: return self.bsd_return(pc, event, 0, EINVAL)  # one registration per process
        if size >= 8 and fields['tsd_offset'] <= size - 8: limit = size - fields['tsd_offset'] - 8
        else: fields['tsd_offset'] = 0; limit = 0
        for key in ('dispatch_queue_offset', 'return_to_kernel_offset', 'mach_thread_self_offset'):
            if fields[key] > limit: fields[key] = 0
        # The pthread stack hint is where the main thread's stack ends: the top of its mapping, page truncated.
        hint = struct.unpack('<Q', self.sysctl_value((1, 59)))[0] & ~(self.PAGE - 1)
        if data: self.current.qos = THREAD_QOS_LEGACY  # qos_main_thread_active: unspecified main becomes LEGACY
        self.registration = dict(threadStart=threadstart, workqueueThread=wqthread, pthreadSize=size,
                                 tsdOffset=fields['tsd_offset'], dispatchOffset=fields['dispatch_queue_offset'],
                                 machThreadSelfOffset=fields['mach_thread_self_offset'], stackHint=hint)
        self.thread_registration = {k: (hex(v) if isinstance(v, int) and k != 'pthreadSize' else v) for k, v in self.registration.items()}
        if data:
            # Copy-out as xnu does: this kernel's struct size, the main thread's QoS (unspecified becomes
            # LEGACY), the stack hint and the default mutex policy (0: no boot argument sets one).
            main_qos = (1 << (8 + THREAD_QOS_LEGACY - 1)) | 0xff
            out = struct.pack('<QQQIIIQII', REGISTRATION_BYTES, fields['dispatch_queue_offset'], main_qos, fields['tsd_offset'],
                              fields['return_to_kernel_offset'], fields['mach_thread_self_offset'], hint, 0, fields['joinable_offset_bits'])
            self.machine.mem_write(data, out[:copied])
        # Only the PTHREAD_FEATURE_* bits this kernel implements (libpthread kern_internal.h): the dispatch
        # workqueue (DISPATCHFUNC), QoS-encoded priorities (FINEPRIO), QoS maintenance and default classes.
        # Not claimed: BSDTHREADCTL and SETSELF (no bsdthread_ctl), KEVENT and WORKLOOP (no kqueue).
        self.bsd_return(pc, event, PTHREAD_FEATURES if self.FEATURES_READY else 0)

    def bsdthread_create(self, args, pc, event):
        function, argument, stack, pthread, flags = args[0], args[1], args[2], args[3], args[4] & 0xffffffff
        if self.registration is None: return self.bsd_return(pc, event, 0, EINVAL)
        if not flags & PTHREAD_START_CUSTOM: return self.bsd_return(pc, event, 0, EINVAL)
        if flags & PTHREAD_START_SUSPENDED:
            raise ValueError('bsdthread_create with PTHREAD_START_SUSPENDED is not implemented')
        port = self.new_port('thread')
        thread = GuestThread(self.next_ident, port, 'pthread'); self.next_ident += 1
        thread.pthread = pthread
        tsd = 0
        if flags & PTHREAD_START_QOSCLASS and not flags & PTHREAD_START_SETSCHED:
            thread.qos = self.priority_qos(flags & 0xffffff)
            if not thread.qos: del self.ports[port]; return self.bsd_return(pc, event, 0, EINVAL)
        if self.registration['tsdOffset']:
            tsd = pthread + self.registration['tsdOffset']; flags |= PTHREAD_START_TSD_BASE_SET
        if self.registration['machThreadSelfOffset'] and tsd:
            slot = tsd + self.registration['machThreadSelfOffset']
            if not self.writable_pointer(slot, 8):
                del self.ports[port]; return self.bsd_return(pc, event, 0, EFAULT)
            self.machine.mem_write(slot, struct.pack('<Q', port))
        # QoS and scheduling policy only order threads on a real scheduler; this one runs them in FIFO order.
        state = {regs.UC_ARM64_REG_PC: self.registration['threadStart'], regs.UC_ARM64_REG_SP: stack,
                 regs.UC_ARM64_REG_X0: pthread, regs.UC_ARM64_REG_X1: port, regs.UC_ARM64_REG_X2: function,
                 regs.UC_ARM64_REG_X3: argument, regs.UC_ARM64_REG_X4: stack, regs.UC_ARM64_REG_X5: flags,
                 regs.UC_ARM64_REG_TPIDRRO_EL0: tsd}
        thread.context = [state.get(r, 0) for r in CONTEXT]
        self.threads[port] = thread; self.run_queue.append(thread)
        event.update(createdThread=thread.ident, threadPort=hex(port), startFlags=hex(flags))
        self.record(dict(kind='thread', action='create', thread=thread.ident, port=hex(port), pthread=hex(pthread)))
        self.bsd_return(pc, event, pthread)

    def bsdthread_terminate(self, args, pc, event):
        address, size, kport, semaphore = args[0], args[1], args[2] & 0xffffffff, args[3] & 0xffffffff
        thread = self.current
        # The main thread may end too, and the task lives on through the others: real dispatch_main does it, as a real XPC service's main thread finishes xpc_main.
        # The main stack was laid out by the loader, not allocated through this kernel, so it stays mapped. A thread that ended cannot tell.
        if size and address and thread.kind != 'main':
            result = self.deallocate(self.SELF, address, size)
            event.update(stackDeallocation=result)
        directories=self.__dict__.get('directories')
        if directories is not None:directories.clear_thread(thread)
        thread.state = 'exited'; thread.context = None
        self.release_ulock_ownership(thread)
        if semaphore:
            port = self.ports.get(semaphore)
            if port is not None and port['kind'] == 'semaphore':
                if port.get('link') is not None:
                    from arm64_semaphore_link import for_kernel
                    # bsdthread_terminate does not return to this thread. The
                    # owner still performs the actual signal and reports failure.
                    for_kernel(self).request(port,'signal',(None,False,True),lambda:None,
                        lambda result:self.record(dict(kind='semaphore',action='thread exit signal',result=result)))
                else: self.signal_port(port, None, False)
        if kport: self.port_deallocate(self.SELF, kport)
        event.update(terminatedThread=thread.ident)
        self.record(dict(kind='thread', action='exit', thread=thread.ident))
        self.switch()

    def release_ulock_ownership(self, thread):
        for ull in self.ulocks.values():
            if ull['owner'] is thread: ull['owner'] = None

    # ----- workqueue (xnu bsd/pthread/pthread_workqueue.c, libpthread kern_support.c) --------------------
    def workq_open(self, args, pc, event):
        if self.registration is None: return self.bsd_return(pc, event, 0, EINVAL)
        if self.workq is None:
            self.workq = dict(requests=collections.deque(), idle=[], threads=[], manager_priority=0)
        self.bsd_return(pc, event, 0)

    def workq_kernreturn(self, args, pc, event):
        options, item, arg2, arg3 = args[0] & 0xffffffff, args[1], args[2] & 0xffffffff, args[3] & 0xffffffff
        signed = lambda v: v - (1 << 32) if v & (1 << 31) else v
        event.update(options=hex(options))
        if self.registration is None: return self.bsd_return(pc, event, 0, EINVAL)
        wq = self.workq
        if options == WQOPS_QUEUE_NEWSPISUPP:  # arg2 = offset of the serial number in a dispatch queue
            self.dispatch_serialno_offset = signed(arg2)
            return self.bsd_return(pc, event, 0)
        if options == WQOPS_SETUP_DISPATCH:  # item = struct workq_dispatch_config, arg2 = its size
            size = min(24, signed(arg2))
            if size < 0 or not self.writable_pointer(item, max(size, 1)): return self.bsd_return(pc, event, 0, EFAULT)
            version, flags, serialno, label = struct.unpack('<IIQQ', bytes(self.read(item, size)) + bytes(24 - size))
            event.update(dispatchConfig=dict(version=version, flags=flags, serialno=serialno, label=label))
            if flags or version < 1: return self.bsd_return(pc, event, 0, ENOTSUP)
            self.dispatch_serialno_offset = serialno
            if version >= 2: self.dispatch_label_offset = label
            return self.bsd_return(pc, event, 0)
        if options == WQOPS_QUEUE_REQTHREADS:  # workq_reqthreads(p, arg2 = count, arg3 = pthread priority)
            count, priority = signed(arg2), arg3
            qos = self.priority_qos(priority)
            if wq is None or count <= 0 or count > 0xffff or qos == 0: return self.bsd_return(pc, event, 0, EINVAL)
            if priority & PRIORITY_EVENT_MANAGER_FLAG:
                raise ValueError('workqueue event manager thread request is not implemented (it needs kevent)')
            for _ in range(count): wq['requests'].append(dict(qos=qos, overcommit=bool(priority & PRIORITY_OVERCOMMIT_FLAG)))
            event.update(requested=count, qos=qos)
            self.workq_service()
            return self.bsd_return(pc, event, 0)
        if options == WQOPS_QUEUE_REQTHREADS2:  # workq_reqthreads for the cooperative pool: arg2 = count, arg3 = priority with the cooperative flag
            count, priority = signed(arg2), arg3
            qos = self.priority_qos(priority)
            if wq is None or count <= 0 or count > 0xffff or qos == 0 or priority & (PRIORITY_OVERCOMMIT_FLAG | PRIORITY_EVENT_MANAGER_FLAG):
                return self.bsd_return(pc, event, 0, EINVAL)
            for _ in range(count): wq['requests'].append(dict(qos=qos, overcommit=False, cooperative=True))
            event.update(requested=count, qos=qos, cooperative=True)
            self.workq_service()
            return self.bsd_return(pc, event, 0)
        if options == WQOPS_SET_EVENT_MANAGER_PRIORITY:
            if wq is None: return self.bsd_return(pc, event, 0, EINVAL)
            wq['manager_priority'] = max(wq['manager_priority'], arg2)
            return self.bsd_return(pc, event, 0)
        if options == WQOPS_SHOULD_NARROW:
            thread = self.current
            if thread.kind != 'workqueue' or thread.overcommit or self.priority_qos(arg2) == 0:
                return self.bsd_return(pc, event, 0, EINVAL)
            busy = [t for t in wq['threads'] if t.state != 'exited' and t not in wq['idle'] and not t.overcommit]
            return self.bsd_return(pc, event, 1 if len(busy) > WQ_MAX_CONSTRAINED else 0)
        if options == WQOPS_THREAD_RETURN:
            if self.current.kind != 'workqueue': return self.bsd_return(pc, event, 0, EINVAL)
            return self.workq_thread_return(pc, event)
        if options == WQOPS_THREAD_WORKLOOP_RETURN:  # item = changes, arg2 = how many
            thread = self.current; workloop = getattr(thread, 'workloop', None)
            if thread.kind != 'workqueue' or workloop is None: return self.bsd_return(pc, event, 0, EINVAL)
            if signed(arg2) > 0:
                # As in kevent_workq_internal, parking provides the worker's
                # stack event list for receipts and errors (including ESTALE).
                # If any were emitted, keep the binding and re-enter pthread
                # without scanning other knotes or consuming another request.
                out = thread.pthread - WQ_KEVENT_LIST_LEN * KEVENT_QOS_SIZE
                count, error = workloop.process_changes(item, signed(arg2), out, WQ_KEVENT_LIST_LEN, event)
                if error: return self.bsd_return(pc, event, 0, error)
                if count:
                    request = dict(qos=thread.qos, overcommit=thread.overcommit, workloop=workloop)
                    self.workq_setup(thread, request, first_use=False, receipts=count)
                    self.load(thread)
                    event.update(reused=True, receipts=count)
                    return
            workloop.servicer = None; thread.workloop = None  # unbind
            if any(kn.active and not kn.disabled and not (kn.filter == -17 and workloop.owner is not None)
                   for kn in workloop.knotes.values()):
                workloop.request_pending = True
                wq['requests'].appendleft(dict(qos=workloop.request_qos or THREAD_QOS_LEGACY, overcommit=False, workloop=workloop))
            workloop.reap_released_workloop()
            return self.workq_thread_return(pc, event)
        if options == WQOPS_THREAD_KEVENT_RETURN:
            thread=self.current;queue=getattr(thread,'kevent_queue',None)
            if thread.kind!='workqueue' or queue is None:return self.bsd_return(pc,event,0,EINVAL)
            if signed(arg2)>0:
                _,error=queue.process_changes(item,signed(arg2),0,0,event)
                if error:raise ValueError(f'kevent workqueue return change failed: errno{error}')
            manager=thread.kevent_manager;thread.kevent_queue=None
            if manager:queue.manager_servicer=None
            else:queue.servicer=None
            if any(kn.active and not kn.disabled and manager==bool(kn.qos&PRIORITY_EVENT_MANAGER_FLAG) for kn in queue.knotes.values()):
                if manager:queue.manager_pending=True
                else:queue.request_pending=True
                wq['requests'].appendleft(dict(qos=thread.qos or THREAD_QOS_LEGACY,overcommit=False,kevent_queue=queue,manager=manager))
            return self.workq_thread_return(pc,event)
        self.bsd_return(pc, event, 0, EINVAL)

    @staticmethod
    def priority_qos(priority):  # _pthread_priority_thread_qos: lowest set QoS class bit, 1-based
        bits = (priority & PRIORITY_QOS_CLASS_MASK) >> 8
        return (bits & -bits).bit_length() if bits else 0

    def workloop_wakeup(self, workloop):
        """kqueue_threadreq_initiate for a workloop: one servicer request at the workloop's QoS, if none is pending."""
        if workloop.request_pending or workloop.servicer is not None: return
        if self.workq is None:
            raise ValueError('workloop thread request before workq_open is not implemented')
        workloop.request_pending = True
        self.workq['requests'].append(dict(qos=workloop.request_qos or THREAD_QOS_LEGACY, overcommit=False, workloop=workloop))
        self.record(dict(kind='thread', action='workloop request', workloop=hex(workloop.workloop_id), qos=workloop.request_qos))
        self.workq_service()
    def kevent_wakeup(self,queue):
        """kqworkq_request_help: the manager bucket gets the event manager thread, and other knotes a QoS worker."""
        if self.workq is None:raise ValueError('kevent request before workq_open')
        active=[kn for kn in queue.knotes.values() if kn.active and not kn.disabled]
        managed=[kn for kn in active if kn.qos&PRIORITY_EVENT_MANAGER_FLAG];others=[kn for kn in active if not kn.qos&PRIORITY_EVENT_MANAGER_FLAG]
        if managed and not queue.manager_pending and queue.manager_servicer is None:
            queue.manager_pending=True
            self.workq['requests'].append(dict(qos=THREAD_QOS_LEGACY,overcommit=False,kevent_queue=queue,manager=True))
        if others and not queue.request_pending and queue.servicer is None:
            queue.request_pending=True
            qos=max(self.priority_qos(kn.qos) for kn in others) or THREAD_QOS_LEGACY
            self.workq['requests'].append(dict(qos=qos,overcommit=False,kevent_queue=queue,manager=False))
        self.workq_service()

    def workq_service(self):
        """Give each pending request a thread: an idle one first, else a new one, within the pool limits.
        Leftover requests wait for a worker to return. Threads run when the scheduler reaches them."""
        wq = self.workq
        while wq['requests']:
            request = wq['requests'][0]
            if wq['idle']:
                wq['requests'].popleft(); thread = wq['idle'].pop(0)
                self.workq_setup(thread, request, first_use=False)
                thread.state = 'runnable'; thread.wait = None; self.run_queue.append(thread)
                self.record(dict(kind='thread', action='wake', thread=thread.ident, value='workqueue reuse'))
                continue
            live = [t for t in wq['threads'] if t.state != 'exited']
            cooperative = bool(request.get('cooperative'))
            # The cooperative pool has its own width (xnu wq_cooperative_queue_has_space), apart from the constrained pool.
            constrained = [t for t in live if not t.overcommit and getattr(t, 'cooperative', False) == cooperative]
            if len(live) >= WQ_MAX_THREADS or (not request['overcommit'] and not request.get('manager') and len(constrained) >= WQ_MAX_CONSTRAINED): return
            wq['requests'].popleft(); self.workq_create_thread(request)

    def workq_create_thread(self, request):
        """workq_create_threadstack, then workq_setup_thread with WQ_SETUP_FIRST_USE."""
        pthread_bytes = (self.registration['pthreadSize'] + PTHREAD_T_OFFSET + self.PAGE - 1) & ~(self.PAGE - 1)
        result, stack = self.map_anonymous(0, self.PAGE + PTH_DEFAULT_STACKSIZE + pthread_bytes, 1 | (30 << 24), self.PAGE - 1, 3)
        if result: raise ValueError(f'workqueue thread stack allocation failed: kern_return {result}')
        if self.protect(self.SELF, stack, self.PAGE, 0, 0): raise ValueError('workqueue guard page protection failed')
        port = self.new_port('thread')
        thread = GuestThread(self.next_ident, port, 'workqueue'); self.next_ident += 1
        thread.stack = stack; thread.pthread = stack + self.PAGE + PTH_DEFAULT_STACKSIZE + PTHREAD_T_OFFSET
        self.threads[port] = thread; self.workq['threads'].append(thread)
        self.workq_setup(thread, request, first_use=True)
        self.run_queue.append(thread)
        self.record(dict(kind='thread', action='create', thread=thread.ident, port=hex(port), workqueue=True, qos=request['qos']))

    def workq_setup(self, thread, request, first_use, receipts=0):
        """workq_set_register_state: enter start_wqthread(self, kport, stack_bottom, kevent_list, flags, nkevents)
        with the pthread_t 12 KiB below the top of the allocation and the stack just under it."""
        manager = bool(request.get('manager'))
        # workq_setup_and_run: the manager thread carries its own flag instead of a QoS.
        flags = WQ_FLAG_THREAD_NEWSPI | (WQ_FLAG_THREAD_EVENT_MANAGER if manager else request['qos'] | WQ_FLAG_THREAD_PRIO_QOS)
        if request['overcommit']: flags |= WQ_FLAG_THREAD_OVERCOMMIT
        if request.get('cooperative'): flags |= WQ_FLAG_THREAD_COOPERATIVE
        if not first_use: flags |= WQ_FLAG_THREAD_REUSE
        workloop = request.get('workloop')
        thread.workloop = workloop
        queue=request.get('kevent_queue');thread.kevent_queue=queue;thread.kevent_manager=manager
        event_list, event_count, stack_top = 0, 0, thread.pthread & ~15
        if workloop is not None or queue is not None:
            # workq_kevent: up to 16 kevent_qos_s just below the pthread_t, the workloop id just below them (it is
            # copied out at eventlist - 8 and taken from the data area), and the stack below the unused data area.
            flags |= WQ_FLAG_THREAD_KEVENT | (WQ_FLAG_THREAD_WORKLOOP if workloop is not None else 0)
            source=workloop if workloop is not None else queue
            if manager: source.manager_pending = False; source.manager_servicer = thread
            else: source.request_pending = False; source.servicer = thread
            event_list = thread.pthread - WQ_KEVENT_LIST_LEN * KEVENT_QOS_SIZE
            event_count = receipts
            if not receipts:
                events = source.workloop_events() if workloop is not None else source.workloop_events(manager)
                if events: self.machine.mem_write(event_list, b''.join(events))
                event_count = len(events)
            self.machine.mem_write(event_list - 8, struct.pack('<Q', workloop.workloop_id if workloop is not None else 0))
            stack_top = (event_list - 8) & ~15
            # kern_support.c workq_kevent preserves this pointer on success,
            # including zero events. Libpthread reads the workloop id at -8;
            # NULL here makes its callback dereference address -8.
            self.record(dict(kind='thread', action='workloop deliver' if workloop is not None else 'kevent deliver', thread=thread.ident, workloop=hex(workloop.workloop_id) if workloop is not None else None, events=event_count))
        tsd = thread.pthread + self.registration['tsdOffset'] if self.registration['tsdOffset'] else 0
        if first_use and tsd: flags |= WQ_FLAG_THREAD_TSD_BASE_SET  # thread_set_tsd_base succeeded
        thread.overcommit = request['overcommit'] or manager; thread.cooperative = bool(request.get('cooperative')); thread.upcall_flags = flags; thread.qos = request['qos']
        state = {regs.UC_ARM64_REG_PC: self.registration['workqueueThread'], regs.UC_ARM64_REG_SP: stack_top,
                 regs.UC_ARM64_REG_X0: thread.pthread, regs.UC_ARM64_REG_X1: thread.port,
                 regs.UC_ARM64_REG_X2: thread.stack + self.PAGE, regs.UC_ARM64_REG_X3: event_list, regs.UC_ARM64_REG_X4: flags,
                 regs.UC_ARM64_REG_X5: event_count,
                 regs.UC_ARM64_REG_TPIDRRO_EL0: tsd}
        thread.context = [state.get(r, 0) for r in CONTEXT]

    def workq_thread_return(self, pc, event):
        """WQOPS_THREAD_RETURN: run the next pending request on this same thread, or park it as idle."""
        thread = self.current; wq = self.workq
        if wq['requests']:
            request = wq['requests'].popleft()
            self.workq_setup(thread, request, first_use=False)
            self.load(thread)  # unix_syscall_return(EJUSTRETURN) re-enters start_wqthread
            event.update(reused=True)
            return
        wq['idle'].append(thread)
        event.update(parked=True)
        self.block(pc, dict(on='workqueue idle'))

    FILTERS = {-1: 'READ', -2: 'WRITE', -3: 'AIO', -4: 'VNODE', -5: 'PROC', -6: 'SIGNAL', -7: 'TIMER', -8: 'MACHPORT',
               -9: 'FS', -10: 'USER', -12: 'VM', -13: 'SOCK', -14: 'MEMORYSTATUS', -15: 'EXCEPT', -17: 'WORKLOOP'}

    def kqueue_workloop_ctl(self, args, pc, event):
        """kqueue_workloop_ctl(cmd, options, params, size), measured from real libdispatch under real audio HAL code, r70: an explicit workloop with scheduling parameters. Layout from memory of xnu sys/event.h: version, flags, then the id, a u64, at +8.
        Workloops exist here anyway, made on first use. Creating one explicitly makes it now, and an existing id is EEXIST. The scheduling parameters are recorded and NOT APPLIED: this scheduler has no real-time class, so a real-time audio workloop runs like any other."""
        from arm64_kqueue import KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST
        command, options, params, size = args[0] & 0xffffffff, args[1] & 0xffffffff, args[2], args[3]
        if options or size < 16 or size > 64: raise ValueError(f'kqueue_workloop_ctl options {options:#x} size {size} are not implemented')
        data = bytes(self.read(params, size)); ident = struct.unpack_from('<Q', data, 8)[0]
        event.update(command=command, params=data.hex(), workloop=hex(ident), note='scheduling parameters recorded, not applied')
        if command == 1:
            error, created = self.kqueue.workloop(ident, KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST)
            if not error:created.explicit_workloop_hold=True
            return self.bsd_return(pc, event, 0, error)
        if command == 2:
            found = self.kqueue.workloops.get(ident)
            if found is None: return self.bsd_return(pc, event, 0, ENOENT)
            # XNU KQ_WORKLOOP_DESTROY releases the creator's scheduling-parameter retain.
            # Knotes, the owner and a pending/bound servicer keep it alive until they drain.
            # Releasing the same creator retain again is EINVAL while those users remain.
            if not found.explicit_workloop_hold:return self.bsd_return(pc,event,0,EINVAL)
            found.explicit_workloop_hold=False;found.explicit_workloop_released=True
            found.reap_released_workloop()
            return self.bsd_return(pc, event, 0, 0)
        raise ValueError(f'kqueue_workloop_ctl command {command} is not implemented')
    def kqueue_call(self, number, args, pc, event):
        """kqueue(362) kevent(363) kevent64(369) kevent_qos(374) kevent_id(375). kqueue() gives a real descriptor (xnu kqueue_internal: falloc, FREAD|FWRITE).
        The workqueue and workloop kqueues are in arm64_kqueue. Anything else stops by name, recording the decoded change list
        (xnu sys/event.h kevent, kevent64_s and kevent_qos_s) as evidence: no knote on a descriptor kqueue is registered, and no event synthesized."""
        if number == 362:
            descriptor = self.lowest_descriptor()
            self.files[descriptor] = dict(path='', host=None, directory=False, position=0, handle=None, kqueue=True)
            event.update(descriptor=descriptor)
            return self.bsd_return(pc, event, descriptor, 0)
        if number in (363, 369) and self.descriptor_kevent_handled(number, args, pc, event): return
        # kevent64(fd, changes, nchanges, events, nevents, flags, timeout);
        # kevent_qos / kevent_id(fd or id, changes, nchanges, events, nevents, data_out, data_available, flags)
        if number == 374 and args[7] & 0x20:  # kevent_qos on the workqueue kqueue: arm64_kqueue
            value, error = self.kqueue.kevent_qos(args, event)
            return self.bsd_return(pc, event, value, error)
        if number == 375:  # kevent_id on a workloop: arm64_kqueue
            value, error = self.kqueue.kevent_id(args, event)
            pending = getattr(self, 'pending_kevent_wait', None)
            self.pending_kevent_wait = None
            if pending is not None:
                queue, kn = pending
                if error:
                    kn.waiter = None
                else:
                    self.bsd_return(pc, event, value, 0)
                    return self.block(pc, dict(on='workloop_sync', workloop=hex(queue.workloop_id), ident=hex(kn.ident)))
            return self.bsd_return(pc, event, value, error)
        flags = args[5] & 0xffffffff if number == 369 else args[7] & 0xffffffff if number in (374, 375) else 0
        changes = []
        if number in (363, 369, 374, 375) and args[1]:
            size = 32 if number == 363 else 48 if number == 369 else 72
            for index in range(min(args[2] & 0xffffffff, 16)):
                raw = bytes(self.read(args[1] + index * size, size))
                if number in (363, 369): # struct kevent is kevent64_s without its ext words.
                    ident, kind, kflags, fflags, data, udata = struct.unpack_from('<QhHIqQ', raw); qos = None
                else:
                    ident, kind, kflags, qos, udata, fflags, xflags, data = struct.unpack_from('<QhHIQIIq', raw)
                changes.append(dict(ident=hex(ident), filter=self.FILTERS.get(kind, kind), flags=hex(kflags),
                                    fflags=hex(fflags), data=data, qos=hex(qos) if qos is not None else None, udata=hex(udata)))
        event.update(kqueueFlags=hex(flags), changes=changes)
        summary = ', '.join(f"{c['filter']}(ident {c['ident']}, flags {c['flags']}, fflags {c['fflags']})" for c in changes)
        raise ValueError(f'{KQUEUE_CALLS[number]} (BSD {number}, descriptor {args[0] & 0xffffffff}, flags {flags:#x}, changes [{summary}]) is not implemented: '
                         'no knote on a descriptor kqueue was registered; no events were synthesized')

    def descriptor_kevent_handled(self, number, args, pc, event):
        """kevent and kevent64 on a kqueue descriptor, for what real callers have asked: EVFILT_VNODE on a descriptor in this read-only view. The watch is
        registered and truly never fires, because nothing here can change a file. Other filters, flags and a wait that nothing could end stop by name."""
        from arm64_descriptor_kqueue import handled
        if handled(self,number,args,pc,event):return True
        entry = self.files.get(args[0] & 0xffffffff)
        if entry is None: self.bsd_return(pc, event, 0, 9); return True # xnu kevent_get_kq: not a descriptor at all, EBADF.
        if not entry.get('kqueue'): self.bsd_return(pc, event, 0, 9); return True # Not a kqueue: fp_get_ftype fails with EBADF.
        size = 32 if number == 363 else 48; count = args[2] & 0xffffffff; wanted = args[4] & 0xffffffff
        timeout = args[5] if number == 363 else args[6]; flags = 0 if number == 363 else args[5] & 0xffffffff
        if flags: return False
        changes = [struct.unpack_from('<QhHIqQ', bytes(self.read(args[1] + index * size, size))) for index in range(count)]
        known = entry.setdefault('knotes', {})
        for ident, kind, kflags, fflags, data, udata in changes:
            if kind != -4 or kflags & ~(0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x20): return False # EVFILT_VNODE; EV_ADD, DELETE, ENABLE, DISABLE, ONESHOT, CLEAR.
            if (ident & 0xffffffff) not in self.files or self.files[ident & 0xffffffff].get('kqueue'):
                if wanted: return False # xnu reports this through an EV_ERROR event in the list, which is not derived here.
                self.bsd_return(pc, event, 0, 9); return True
            if kflags & 0x2:
                if (ident, kind) not in known:
                    if wanted: return False
                    self.bsd_return(pc, event, 0, 2); return True # ENOENT
                del known[(ident, kind)]
            elif kflags & 0x1: known[(ident, kind)] = dict(flags=kflags, fflags=fflags, udata=udata)
        event.update(knotes=len(known))
        if wanted:
            # Nothing is ever pending here. A zero timeout polls and finds nothing; waiting would never end, so that stops by name rather than hang or invent a wake.
            seconds, nanoseconds = struct.unpack('<qq', bytes(self.read(timeout, 16))) if timeout else (None, None)
            if seconds != 0 or nanoseconds != 0: return False
        self.bsd_return(pc, event, 0, 0); return True

    # ----- bsdthread_ctl (xnu bsd/pthread/pthread_workqueue.c) ------------------------------------------
    def bsdthread_ctl(self, args, pc, event):
        command, arg1, arg2, arg3 = args[0] & 0xffffffff, args[1], args[2], args[3]
        event.update(command=hex(command))
        error, value = self.bsdthread_ctl_command(command, arg1, arg2, arg3, event)
        self.bsd_return(pc, event, value, error)

    def bsdthread_ctl_command(self, command, arg1, arg2, arg3, event):
        current = self.current
        def port_thread(name):
            thread = self.threads.get(name & 0xffffffff)
            return thread if thread is not None and thread.state != 'exited' else None
        if command == BSDTHREAD_CTL_SET_SELF: return self.set_self(arg1 & 0xffffffff, arg2 & 0xffffffff, arg3 & 0xffffffff, event), 0
        if command == BSDTHREAD_CTL_QOS_OVERRIDE_START:  # an override only raises a priority, which this FIFO scheduler has none of
            if not self.priority_qos(arg2 & 0xffffffff): return EINVAL, 0
            return (0 if port_thread(arg1) else ESRCH), 0
        if command == BSDTHREAD_CTL_QOS_OVERRIDE_END:
            if arg3: return EINVAL, 0
            return (0 if port_thread(arg1) else ESRCH), 0
        if command == BSDTHREAD_CTL_QOS_OVERRIDE_DISPATCH:
            if not self.priority_qos(arg2 & 0xffffffff): return EINVAL, 0
            thread = port_thread(arg1)
            if thread is None: return ESRCH, 0
            return (0 if thread.kind == 'workqueue' else EPERM), 0
        if command == BSDTHREAD_CTL_QOS_OVERRIDE_RESET: return (0 if current.kind == 'workqueue' else EPERM), 0
        if command == BSDTHREAD_CTL_QOS_MAX_PARALLELISM:  # (qos, flags): QOS_PARALLELISM_COUNT_LOGICAL 0x1, REALTIME 0x2
            if arg3: return EINVAL, 0
            qos, flags = arg1 & 0xffffffff, arg2
            if flags & ~0x3: return EINVAL, 0
            if flags & 0x2:
                if qos: return EINVAL, 0
            elif qos == 0 or qos >= THREAD_QOS_LAST: return EINVAL, 0
            return 0, 1  # this machine emulates one CPU (commpage NCPUS, ACTIVE/PHYSICAL/LOGICAL_CPUS are 1)
        if command == BSDTHREAD_CTL_WORKQ_ALLOW_KILL:
            if arg2 or arg3: return EINVAL, 0
            if current.kind == 'workqueue': current.kill_allowed = bool(arg1)
            return 0, 0
        if command in (BSDTHREAD_CTL_SET_QOS, BSDTHREAD_CTL_ASYNC_OVERRIDE_ADD, BSDTHREAD_CTL_ASYNC_OVERRIDE_RESET): return ENOTSUP, 0
        return EINVAL, 0

    def set_self(self, priority, voucher, flags, event):
        """bsdthread_set_self: QoS, voucher and scheduling policy of the calling thread."""
        thread = self.current; workqueue = thread.kind == 'workqueue'
        event.update(priority=hex(priority), voucher=hex(voucher), flags=hex(flags))
        if flags & ~(SET_SELF_QOS | SET_SELF_VOUCHER | SET_SELF_FIXEDPRIORITY | SET_SELF_TIMESHARE | SET_SELF_KEVENT_UNBIND):
            raise ValueError(f'bsdthread_ctl SET_SELF flags {flags:#x} are not implemented')
        unbind_rv = qos_rv = voucher_rv = fixedpri_rv = 0
        if flags & SET_SELF_KEVENT_UNBIND:
            unbind_rv = EINVAL if not workqueue else EALREADY  # no workqueue thread is ever bound to a kqueue request here
        if flags & SET_SELF_QOS:
            low = priority & 0xff; qos = self.priority_qos(priority)
            relpri = (low - 0x100 if low & 0x80 else low) + 1  # _pthread_priority_relpri: (int8_t)(pp & 0xff) + 1
            if qos == 0 or relpri > 0 or relpri < THREAD_QOS_MIN_TIER_IMPORTANCE: qos_rv = EINVAL
            elif not workqueue and not thread.qos: qos_rv = EPERM
            else:
                thread.qos = qos
                if workqueue: thread.overcommit = bool(priority & PRIORITY_OVERCOMMIT_FLAG)
        if flags & SET_SELF_VOUCHER:
            port=self.ports.get(voucher) if voucher else None
            if voucher and (not port or port['kind']!='voucher' or port['urefs']<=0):voucher_rv=2 # ENOENT, bsdthread_set_self.
            else:
                previous=getattr(thread,'voucher',0)
                if previous in self.ports:self.ports[previous]['thread_refs']=max(0,self.ports[previous].get('thread_refs',1)-1)
                thread.voucher=voucher
                if port:port['thread_refs']=port.get('thread_refs',0)+1
        if not qos_rv and flags & (SET_SELF_FIXEDPRIORITY | SET_SELF_TIMESHARE):
            if workqueue: fixedpri_rv = ENOTSUP
            else: thread.timeshare = not flags & SET_SELF_FIXEDPRIORITY
        if qos_rv and voucher_rv: return EBADMSG
        return unbind_rv or qos_rv or voucher_rv or fixedpri_rv

    # ----- psynch (libpthread kern/kern_synch.c, in arm64_psynch) -----------------------------------------
    def psynch_call(self, number, args, pc, event):
        u32 = lambda v: v & 0xffffffff
        p = self.psynch
        if number == 301: outcome = p.mutexwait(pc, args[0], u32(args[1]), u32(args[2]), args[3], u32(args[4]))
        elif number == 302: outcome = p.mutexdrop(args[0], u32(args[1]), u32(args[2]), args[3], u32(args[4]))
        elif number == 303:  # cvbroad(cv, cvlsgen, cvudgen, flags, mutex, mugen, tid)
            if (u32(args[2]) >> 8) > 0x8000: outcome = (16, 0)  # EBUSY: more waiters than any task can hold threads
            else: outcome = p.cvsignal(args[0], u32(args[1]), u32(args[2] >> 32), u32(args[1] >> 32), u32(args[3]), True, 0)
        elif number == 304:  # cvsignal(cv, cvlsgen, cvugen, thread_port, mutex, mugen, tid, flags)
            outcome = p.cvsignal(args[0], u32(args[1]), u32(args[2]), u32(args[1] >> 32), u32(args[7]), False, u32(args[3]))
        elif number == 305:  # cvwait(cv, cvlsgen, cvugen, mutex, mugen, flags, sec, nsec)
            seconds = args[6] - (1 << 64) if args[6] >> 63 else args[6]
            outcome = p.cvwait(pc, args[0], args[1], u32(args[2]), args[3], args[4], u32(args[5]), seconds, u32(args[7]))
        elif number == 306: outcome = p.rw_lock(pc, 1, args[0], u32(args[1]), u32(args[2]), u32(args[3]), u32(args[4]))  # rw_rdlock(rwlock, lgenval, ugenval, rw_wc, flags)
        elif number == 307: outcome = p.rw_lock(pc, 4, args[0], u32(args[1]), u32(args[2]), u32(args[3]), u32(args[4]))  # rw_wrlock
        elif number == 308: outcome = p.rw_unlock(args[0], u32(args[1]), u32(args[2]), u32(args[3]), u32(args[4]))
        else: outcome = p.cvclrprepost(args[0], u32(args[1]), u32(args[2]), u32(args[3]), u32(args[4]), u32(args[5]), u32(args[6]))
        if outcome is None: return  # the thread blocked; its continuation sets the result
        error, value = outcome
        self.bsd_return(pc, event, value, error)

    # ----- ulocks (xnu bsd/kern/sys_ulock.c) -------------------------------------------------------------
    def ulock_wait(self, args, pc, event):
        self.ulock_wait_common(pc, event, args[0] & 0xffffffff, args[1], args[2], (args[3] & 0xffffffff) * 1000)

    def ulock_wait2(self, args, pc, event):
        self.ulock_wait_common(pc, event, args[0] & 0xffffffff, args[1], args[2], args[3])

    def ulock_result(self, pc, event, flags, value, error):
        if error and flags & ULF_NO_ERRNO: value, error = -error, 0
        self.bsd_return(pc, event, value & ((1 << 64) - 1), error)

    def ulock_wait_common(self, pc, event, operation, address, expected, timeout_ns):
        opcode, flags = operation & 0xff, operation & 0xffffff00
        event.update(opcode=opcode, address=hex(address), expected=hex(expected), timeoutNs=timeout_ns)
        if flags & ~ULF_WAIT_MASK & 0xffffffff: return self.ulock_result(pc, event, flags, 0, EINVAL)
        if opcode not in (UL_UNFAIR_LOCK, UL_COMPARE_AND_WAIT, UL_COMPARE_AND_WAIT64, UL_COMPARE_AND_WAIT_SHARED, UL_COMPARE_AND_WAIT64_SHARED):
            return self.ulock_result(pc, event, flags, 0, EINVAL)
        # The shared opcodes key on the VM object; this process maps no shared memory, so the address identifies it.
        size = 8 if opcode in (UL_COMPARE_AND_WAIT64, UL_COMPARE_AND_WAIT64_SHARED) else 4
        if address == 0 or address & (size - 1): return self.ulock_result(pc, event, flags, 0, EINVAL)
        # xnu counts this caller as a waiter on the ull before any check below, and every early return
        # drops it again: the result is then the number of other waiters.
        ull = self.ulocks.get(address)
        others = ull['nwaiters'] if ull else 0
        if ull is not None and ull['opcode'] != opcode: return self.ulock_result(pc, event, flags, others, EDOM)
        try: current = int.from_bytes(bytes(self.read(address, size)), 'little')
        except Exception: return self.ulock_result(pc, event, flags, others, EFAULT)
        if current != (expected & ((1 << (8 * size)) - 1)): return self.ulock_result(pc, event, flags, others, 0)
        owner = None
        if opcode == UL_UNFAIR_LOCK:
            name = (expected & 0xffffffff) | 3
            owner = self.threads.get(name)
            if owner is self.current or (owner is not None and owner.state == 'exited'): owner = None
            if owner is None and name != MACH_PORT_DEAD: return self.ulock_result(pc, event, flags, others, EOWNERDEAD)
        if ull is None: ull = self.ulocks[address] = dict(opcode=opcode, owner=None, waiters=[], nwaiters=0)
        if opcode == UL_UNFAIR_LOCK: ull['owner'] = owner
        thread = self.current; ull['waiters'].append(thread); ull['nwaiters'] += 1
        thread.wake_flags = flags
        deadline = guest_time.monotonic_ns() + timeout_ns if timeout_ns else None

        def expired(waiter, address=address):
            self.ulocks[address]['waiters'].remove(waiter)
            self.ulock_wake_thread(waiter, address, ETIMEDOUT)
        self.block(pc, dict(on='ulock', address=hex(address), opcode=opcode), deadline, expired)

    def ulock_wake_thread(self, waiter, address, error):
        """Wake a waiter already removed from the wait queue. Like ulock_wait_cleanup, it leaves the ull's
        waiter count only when it runs again, and its result is the count it leaves behind."""
        flags = waiter.wake_flags

        def cleanup(thread):
            entry = self.ulocks[address]; entry['nwaiters'] -= 1; remaining = entry['nwaiters']
            if not remaining: del self.ulocks[address]
            if error and flags & ULF_NO_ERRNO: self.set_result(-error, False)
            elif error: self.set_result(error, True)
            else: self.set_result(remaining, False)
        self.wake(waiter, 0, False, cleanup)

    def ulock_wake(self, args, pc, event):
        operation, address, wake_value = args[0] & 0xffffffff, args[1], args[2]
        opcode, flags = operation & 0xff, operation & 0xffffff00
        event.update(opcode=opcode, address=hex(address))
        if opcode not in (UL_UNFAIR_LOCK, UL_COMPARE_AND_WAIT, UL_COMPARE_AND_WAIT64, UL_COMPARE_AND_WAIT_SHARED, UL_COMPARE_AND_WAIT64_SHARED):
            return self.ulock_result(pc, event, flags, 0, EINVAL)
        unfair = opcode == UL_UNFAIR_LOCK
        if flags & ~ULF_WAKE_MASK & 0xffffffff: return self.ulock_result(pc, event, flags, 0, EINVAL)
        if flags & ULF_WAKE_THREAD and (flags & ULF_WAKE_ALL or unfair): return self.ulock_result(pc, event, flags, 0, EINVAL)
        if flags & ULF_WAKE_ALLOW_NON_OWNER and not unfair: return self.ulock_result(pc, event, flags, 0, EINVAL)
        if address == 0: return self.ulock_result(pc, event, flags, 0, EINVAL)
        target = None
        if flags & ULF_WAKE_THREAD:
            target = self.threads.get(wake_value & 0xffffffff)
            if target is None or target is self.current or target.state == 'exited':
                return self.ulock_result(pc, event, flags, 0, ESRCH)
        ull = self.ulocks.get(address)
        if ull is None: return self.ulock_result(pc, event, flags, 0, ENOENT)  # nobody waits here
        if ull['opcode'] != opcode: return self.ulock_result(pc, event, flags, 0, EDOM)
        if unfair and ull['owner'] is not self.current and not flags & ULF_WAKE_ALLOW_NON_OWNER:
            return self.ulock_result(pc, event, flags, 0, 0)  # late wake: the kernel already knows the owner
        if target is not None:
            if target not in ull['waiters']: return self.ulock_result(pc, event, flags, 0, EALREADY)
            woken = [target]
        elif flags & ULF_WAKE_ALL: woken = list(ull['waiters'])
        else: woken = ull['waiters'][:1]
        if unfair: ull['owner'] = None if flags & ULF_WAKE_ALL else (woken[0] if woken else None)
        for waiter in woken:
            ull['waiters'].remove(waiter); self.ulock_wake_thread(waiter, address, 0)
        event.update(woken=[w.ident for w in woken])
        self.ulock_result(pc, event, flags, 0, 0)

    # ----- semaphores (xnu osfmk/kern/sync_sema.c) -------------------------------------------------------
    def semaphore_port(self, name):
        if name in (0, MACH_PORT_DEAD): return None, KERN_INVALID_NAME
        port = self.ports.get(name)
        if port is None: return None, KERN_INVALID_NAME
        if port['kind'] != 'semaphore': return None, KERN_INVALID_CAPABILITY
        port.setdefault('waiters', collections.deque()); port.setdefault('active', True)
        return port, KERN_SUCCESS

    def semaphore_wake(self, thread, result):
        completion = getattr(thread, 'semaphore_completion', None)
        if completion is not None: completion(result)
        else: self.wake(thread, result)

    def destroy_semaphore(self, port):
        port['active'] = False
        waiters = port.setdefault('waiters', collections.deque())
        while waiters: self.semaphore_wake(waiters.popleft(), KERN_TERMINATED)

    def signal_port(self, port, thread, everyone, prepost=True):
        """semaphore_signal_internal with SEMAPHORE_SIGNAL_PREPOST; returns a kern_return_t."""
        if not port['active']: return KERN_TERMINATED
        waiters = port['waiters']
        if thread is not None:
            if isinstance(thread, tuple):
                thread = next((w for w in waiters if getattr(w, 'identity', (self.guest_pid, getattr(w, 'ident', None))) == thread), None)
                if thread is None: return KERN_NOT_WAITING
            if thread not in waiters: return KERN_NOT_WAITING
            waiters.remove(thread); self.semaphore_wake(thread, KERN_SUCCESS); return KERN_SUCCESS
        if everyone:
            while waiters: self.semaphore_wake(waiters.popleft(), KERN_SUCCESS)
            return KERN_SUCCESS
        if waiters: self.semaphore_wake(waiters.popleft(), KERN_SUCCESS); return KERN_SUCCESS
        if prepost:
            port['value'] += 1
            return KERN_SUCCESS
        return KERN_NOT_WAITING

    def semaphore_signal(self, pc, event, name, thread_name, everyone):
        port, kr = self.semaphore_port(name)
        if kr: return self.mach_return(pc, event, kr)
        thread = None
        if thread_name:
            thread = self.threads.get(thread_name)
            if thread is None: return self.mach_return(pc, event, KERN_INVALID_ARGUMENT)
        prepost = thread_name is None and not everyone
        if port.get('link') is not None:
            from arm64_semaphore_link import for_kernel
            return for_kernel(self).signal(pc, event, port, thread, everyone, prepost)
        kr = self.signal_port(port, thread, everyone, prepost=prepost)
        self.mach_return(pc, event, kr)

    def semaphore_wait(self, pc, event, name, signal_name, timeout):
        deadline = None; noblock = False
        if timeout is not None:
            seconds, nanoseconds = timeout
            if nanoseconds >= 1000000000: return self.mach_return(pc, event, KERN_INVALID_VALUE)
            if not seconds and not nanoseconds: noblock = True
            else: deadline = guest_time.monotonic_ns() + seconds * 1000000000 + nanoseconds
        port, kr = self.semaphore_port(name)
        if kr: return self.mach_return(pc, event, kr)
        signal = None
        if signal_name is not None:
            signal, kr = self.semaphore_port(signal_name)
            if kr: return self.mach_return(pc, event, kr)
        if port.get('link') is not None or (signal is not None and signal.get('link') is not None):
            from arm64_semaphore_link import for_kernel
            return for_kernel(self).wait(pc, event, port, signal, deadline, noblock)
        if not port['active']: result = KERN_TERMINATED
        elif port['value'] > 0: port['value'] -= 1; result = KERN_SUCCESS
        elif noblock: result = KERN_OPERATION_TIMED_OUT
        else: result = None
        if signal is not None:
            if signal is port and result is None and not port['waiters']:
                # Assert this wait before signalling the same semaphore.
                result = KERN_SUCCESS
                signalled = KERN_SUCCESS
            else: signalled = self.signal_port(signal, None, False)
            if signalled == KERN_TERMINATED and result is None: result = KERN_TERMINATED
        if result is not None: return self.mach_return(pc, event, result)
        thread = self.current; port['waiters'].append(thread)

        def expired(waiter, port=port):
            port['waiters'].remove(waiter); self.wake(waiter, KERN_OPERATION_TIMED_OUT)
        self.block(pc, dict(on='semaphore', port=hex(name)), deadline, expired)

    def kernel_rpc(self, port, name, message, bits, body):
        if (port['kind'] == 'host' and message == 205) or port['kind'].startswith('iokit'):
            # host_get_io_master and IOKit routines: arm64_iokit (Claude 3). Only derived routines answer.
            from arm64_iokit import IOKit
            if getattr(self, 'iokit', None) is None: self.iokit = IOKit(self)
            if port['kind'] == 'host':
                if len(body) > 8: raise ValueError('Malformed host_get_io_master request')
                # mach_msg_body_t, then a port descriptor delivering a send right (PORT_SEND=17, PORT_DESCRIPTOR=0).
                return True, struct.pack('<IIIHBB', 1, self.iokit.get_master(), 0, 0, 17, 0)
            return self.iokit.rpc(port, name, message, bits, body)
        if port['kind'] == 'thread' and message in (3605, 3606):
            # XNU thread_act.defs: thread_suspend/thread_resume take only the
            # target port. The glass fixture reaches the 24-byte suspend RPC.
            if body or bits & 0x80000000: raise ValueError('Malformed thread suspend/resume request')
            thread = self.threads.get(name)
            result = KERN_SUCCESS
            if thread is None:
                result = KERN_INVALID_ARGUMENT
            elif thread.state == 'exited':
                result = KERN_TERMINATED
            else:
                count = getattr(thread, 'suspend_count', 0)
                if message == 3605:
                    thread.suspend_count = count + 1
                elif not count:
                    result = 5  # KERN_FAILURE, unmatched thread_resume in XNU.
                else:
                    thread.suspend_count = count - 1
                    if thread.runnable() and thread not in self.run_queue:self.run_queue.append(thread)
                if result == KERN_SUCCESS:
                    self.record(dict(kind='thread', action='suspend' if message == 3605 else 'resume',
                                     thread=thread.ident, suspendCount=thread.suspend_count))
            return False, bytes((0, 0, 0, 0, 1, 0, 0, 0)) + struct.pack('<i', result)
        if port['kind'] == 'thread' and message == 3612:  # thread_info(thread, flavor, &out[], &count), numbers from memory of thread_act.defs and thread_info.h. Measured asker: real caulk under real audio HAL start, r70.
            if len(body) != 16: raise ValueError('Malformed thread_info request')
            flavor, count = struct.unpack_from('<iI', body, 8)
            if flavor == 4:  # THREAD_IDENTIFIER_INFO, three uint64_t fields
                thread = self.threads.get(name)
                if count < 6 or thread is None or thread.state == 'exited':
                    return False, body[:8] + struct.pack('<i', KERN_INVALID_ARGUMENT)
                register = regs.UC_ARM64_REG_TPIDRRO_EL0
                if thread is self.current:
                    handle = self.machine.reg_read(register)
                else:
                    handle = thread.context[CONTEXT.index(register)]
                handle &= ~7
                offset = (self.registration or {}).get('dispatchOffset', 0)
                queue = handle + offset if handle and offset else 0
                return False, body[:8] + struct.pack('<iI3Q', 0, 6, self.guest_thread_id(thread), handle, queue)
            if flavor == 10 and count >= 5:
                # THREAD_SCHED_TIMESHARE_INFO, from memory: max, base and current priority, depressed, depress priority. Measured asker: real HALSystem::InitializeShell, r70. Inferred, stated: an ordinary user thread's 63, 31, 31. This scheduler has no priorities to report.
                return False, body[:8] + struct.pack('<iI5i', 0, 5, 63, 31, 31, 0, 0)
            if flavor == 5 and count >= 28:
                # THREAD_EXTENDED_INFO, layout from memory of thread_info.h: two u64 times, cpu usage, policy, run state, flags, sleep time, current, base and max priority, 64-byte name; 28 words, as real code asked on r72. Times 0 and the same ordinary priorities as above: not kept here. The name is empty: not kept here.
                running = getattr(self.current, 'port', None) == name
                return False, body[:8] + struct.pack('<iI', 0, 28) + struct.pack('<QQ8i', 0, 0, 0, 1, 1 if running else 3, 0, 0, 31, 31, 63) + bytes(64)
            if flavor != 3: raise ValueError(f'thread_info flavor {flavor} is not implemented; count {count}')
            if count < 10: return False, body[:8] + struct.pack('<i', 4)  # THREAD_BASIC_INFO needs 10 words: KERN_INVALID_ARGUMENT.
            # Times and cpu_usage are 0 because this kernel does not track them per thread.
            running = getattr(self.current, 'port', None) == name
            suspended = getattr(self.threads.get(name), 'suspend_count', 0)
            info = struct.pack('<IIII6i', 0, 0, 0, 0, 0, 1, 4 if suspended else 1 if running else 3, 0, suspended, 0)
            return False, body[:8] + struct.pack('<iI', 0, 10) + info
        if port['kind'] == 'thread' and message == 3617:  # thread_policy_set(thread, flavor, info[], count): xnu thread_policy.c. Kept, not applied, as thread_policy below: this scheduler has no priorities. Flavors: EXTENDED 1, TIME_CONSTRAINT 2, PRECEDENCE 3, AFFINITY 4, QOS 9, from memory of thread_policy.h.
            if len(body) < 16: raise ValueError('Malformed thread_policy_set request')
            flavor, count = struct.unpack_from('<iI', body, 8)
            if flavor not in (1, 2, 3, 4, 9): raise ValueError(f'thread_policy_set flavor {flavor} is not implemented')
            if count > 16 or len(body) != 16 + count * 4:
                raise ValueError('Malformed thread_policy_set policy data')
            if flavor == 3 and not count:
                return False, body[:8] + struct.pack('<i', KERN_INVALID_ARGUMENT)
            port.setdefault('policies', {})[flavor] = body[16:16 + count * 4]
            return False, bytes((0, 0, 0, 0, 1, 0, 0, 0)) + struct.pack('<i', 0)
        if port['kind'] == 'thread' and message == 3618:
            if len(body) != 20 or bits & 0x80000000:
                raise ValueError('Malformed thread_policy_get request')
            flavor, count, get_default = struct.unpack_from('<iIi', body, 8)
            if flavor != 3:
                raise ValueError(f'thread_policy_get flavor {flavor} is not implemented')
            thread = self.threads.get(name)
            if thread is None or count == 0:
                return False, body[:8] + struct.pack('<i', KERN_INVALID_ARGUMENT)
            if thread.state == 'exited':
                return False, body[:8] + struct.pack('<i', KERN_TERMINATED)
            # XNU reports the configured precedence and leaves CountInOut unchanged.
            count = min(count, 16)
            precedence = bytes(4) if get_default else port.get('policies', {}).get(flavor, bytes(4))[:4]
            return (False, body[:8] + struct.pack('<iI', KERN_SUCCESS, count)
                    + precedence + bytes(4 * (count - 1)) + struct.pack('<i', get_default))
        if port['kind'] == 'thread' and message == 3616:  # thread_policy(thread, policy, base[], set_limit), through real pthread_setschedparam. xnu thread_policy.c: POLICY_TIMESHARE 1, RR 2, FIFO 4.
            if len(body) < 16: raise ValueError('Malformed thread_policy request')
            policy, count = struct.unpack_from('<iI', body, 8)
            ndr = bytes((0, 0, 0, 0, 1, 0, 0, 0))
            if policy not in (1, 2, 4): return False, ndr + struct.pack('<i', 4)  # KERN_INVALID_ARGUMENT
            # Kept, not applied: this scheduler runs one thread at a time and has no priorities, so the guest's request changes no timing here.
            port['policy'] = (policy, body[16:16 + count * 4])
            return False, ndr + struct.pack('<i', 0)
        if port['kind'] == 'task' and message == 3419:  # semaphore_destroy(task, semaphore)
            if len(body) != 16 or struct.unpack_from('<I', body, 0)[0] != 1: raise ValueError('Malformed semaphore_destroy request')
            ndr = bytes((0, 0, 0, 0, 1, 0, 0, 0)); target = struct.unpack_from('<I', body, 4)[0]
            semaphore, kr = self.semaphore_port(target)
            if kr: return False, ndr + struct.pack('<i', KERN_INVALID_ARGUMENT)
            if not semaphore.get('link'): self.destroy_semaphore(semaphore)
            self.remove_port(target, semaphore)
            return False, ndr + struct.pack('<i', KERN_SUCCESS)
        return super().kernel_rpc(port, name, message, bits, body)

    # ----- yielding ------------------------------------------------------------------------------------
    def thread_switch(self, pc, event, number, args):
        if number == -61:  # thread_switch(thread_name, option, option_time)
            name, option = args[0] & 0xffffffff, args[1] & 0xffffffff
            event.update(option=option)
            if option > 5: return self.mach_return(pc, event, KERN_INVALID_ARGUMENT)
            target = self.threads.get(name) if name else None
            if target is not None and target.runnable() and target in self.run_queue:
                self.run_queue.remove(target); self.run_queue.appendleft(target)  # hand off to the named thread
            # Depress and wait options only lower priority or bound a sleep; yielding is their effect here.
            return self.yield_cpu(pc, KERN_SUCCESS)
        # swtch_pri: yield, then report whether other threads are runnable.
        self.yield_cpu(pc, 1 if any(t.runnable() for t in self.run_queue) else 0)
