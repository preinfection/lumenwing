"""Pause guest execution before running host calls and changing image maps."""
import guest_clock as guest_time
import os,threading,time

class Runner:
    active=None # The runner whose guest is executing, for a signal handler.
    def stop_from_outside(self,error):
        """A wall-clock limit or signal. It may arrive inside a Unicorn hook, and ctypes swallows an exception raised in a callback: the hook then returns without
        doing its work, so a bridged function runs for real. That turned guard stops into false guest crashes (r39: a NULL read in real libdyld) and looked like an
        ignored SIGTERM. So during emulation only ask to stop, and raise once emu_start has returned."""
        if not getattr(self,'in_emulation',False):raise error
        self.stop_request=error;self.machine.emu_stop()
    def __init__(self,machine,bridge):
        self.machine=machine; self.bridge=bridge; self.pending=None; self.state=None; self.use_count=True; self.live=None; self.retry_safe=False; self.native_quantum=None
    @staticmethod
    def resume_after_fault(): pass
    def intercept(self,address):
        if self.bridge is None: return False
        if getattr(self.bridge,'native_capture_needs_runner',False):self.bridge.native_capture_runner=self
        if address not in self.bridge.calls and address!=self.bridge.callbacks.address: return False
        self.pending=address; self.retry_safe=True; self.machine.emu_stop(); return True
    # arm64_progress. Class values, not __init__ state: a reload must reach a run already going, whose run() frame stays old. So defer carries the report too.
    progress_at=0.0;progress_reporter=None
    def progress_tick(self):
        """At most once per interval, with emu_start returned. Read-only; a failure here stops the reports, never the run."""
        import arm64_progress
        self.progress_at=guest_time.monotonic()+arm64_progress.INTERVAL
        if self.live is None:
            self.progress_at=float('inf');return
        try:
            if self.progress_reporter is None:
                if not arm64_progress.enabled(self.live.folder):
                    self.progress_at=float('inf');return
                self.progress_reporter=arm64_progress.Reporter(self.machine,self.bridge,self.live)
            self.progress_reporter.report()
        except Exception as problem:
            self.progress_at=float('inf')
            arm64_progress.fail(self.live.folder,problem)
    def defer(self,callback,retry_safe=False):
        if guest_time.monotonic()>=self.progress_at:
            inner=callback
            def callback():
                if guest_time.monotonic()>=self.progress_at:self.progress_tick() # run() may have just reported: it also reports as emu_start returns.
                inner()
        self.pending=callback;self.retry_safe=retry_safe;self.machine.emu_stop()
    # One watchdog thread, not emu_start's timeout: that makes Unicorn start, poll and join a thread on every entry, measured 300 to 350 us a call against 17 to 21 (work/claude-2/emu-start-cost.py), and real Xcode
    # enters thousands of times a second. It stops the guest for the time limit only, and that stop is final.
    # NEVER RESUME AFTER AN ASYNCHRONOUS STOP. An emu_stop from another thread, or emu_start's own timeout, can leave pc on a load that has already finished, so resuming runs it again: `ldr w9,[x9]` then loads through
    # its own result. Measured within 7 resumes in every mode (work/claude-2/reload-stress.py); it crashed r50 and r51 with impossible registers. A stop from inside a hook is at a known instruction, and is safe.
    # The lock means a stop only lands inside the emu_start it was meant for. Threads do not survive fork, so a restored checkpoint starts its own (see run).
    watchdog_pid=None;emu_deadline=None;in_emulation=False
    def start_watchdog(self):
        self.watchdog_pid=os.getpid();self.watchdog_lock=threading.Lock()
        threading.Thread(target=self.watchdog,args=(self.watchdog_pid,),daemon=True).start()
    def watchdog(self,pid):
        while self.watchdog_pid==pid:
            deadline=self.emu_deadline
            guest_time.sleep(0.1 if deadline is None else min(0.1,max(0.001,deadline-guest_time.monotonic())))
            if not self.in_emulation:continue
            deadline=self.emu_deadline
            if deadline is not None and guest_time.monotonic()>=deadline:
                with self.watchdog_lock:
                    if self.in_emulation:
                        self.watchdog_stopped=True
                        self.machine.emu_stop()
    def run(self,entry,sentinel,state,instructions,timeout_us):
        self.state=state; current=entry; emulated_us=host_us=0
        try:
            while current!=sentinel:
                remaining=instructions-state['instructions']; time_left=timeout_us-emulated_us
                if remaining<=0 or time_left<=0: return
                if self.watchdog_pid!=os.getpid(): self.start_watchdog()
                self.pending=None; started=guest_time.monotonic_ns(); Runner.active=self; self.emu_deadline=guest_time.monotonic()+time_left/1000000; self.watchdog_stopped=False
                if self.native_quantum is not None:self.native_quantum.arm()
                engine=getattr(self.machine,'exception_delivery',None)
                if engine is not None:engine.begin_emulation()
                self.in_emulation=True
                debug_step=getattr(self.machine,'debug_step',None)
                try:
                    self.machine.emu_start(current,sentinel,timeout=0,count=1 if debug_step else remaining if self.use_count else 0)
                    if debug_step and self.pending is None and not self.watchdog_stopped:
                        from unicorn.arm64_const import UC_ARM64_REG_PC
                        from arm64_debug_task import stop_at
                        self.machine.debug_step=None
                        self.retry_safe=False
                        self.pending=lambda:stop_at(debug_step,self.machine.reg_read(UC_ARM64_REG_PC),stepped=True)
                except Exception as fault:
                    # arm64_fast_memory: no fault hooks inside Unicorn, so an unmapped access ends emu_start here, at a known instruction with
                    # nothing half done (tests/arm64-fast-memory-test.py). A handler that maps the page lets the same instruction run again.
                    fast=getattr(self.machine,'fast_memory',None)
                    if self.__dict__.get('stop_request') is not None or self.watchdog_stopped:raise
                    engine=getattr(self.machine,'exception_delivery',None)
                    terminal=fault
                    try:handled=bool(fast is not None and fast.handle(fault))
                    except Exception as mapped_fault:
                        from unicorn import UcError
                        if not isinstance(mapped_fault,UcError):raise
                        handled=False;terminal=mapped_fault
                    if handled:self.pending=self.resume_after_fault
                    elif engine is not None and engine.prepare_fault(terminal):self.pending=engine.deliver_prepared
                    elif self.live is not None and os.environ.get('LUMENWING_DEBUGGER')=='1' and getattr(self.machine,'macrun_shared_backend',False):
                        # The shared CPU returned the precise unhandled fault
                        # state. Park it for inspection; never advance PC or
                        # convert the fault into a success/zero-filled read.
                        self.live.pause(terminal)
                        self.machine.client.debug_resume_generation=self.live.debug_pause
                        self.live.debug_pause=None
                        self.pending=self.resume_after_fault
                    else:raise terminal
                    self.retry_safe=False
                finally:
                    with self.watchdog_lock: self.in_emulation=False
                    emulated_us+=(guest_time.monotonic_ns()-started)//1000
                request=self.__dict__.pop('stop_request',None)
                if request is not None: raise request
                if self.watchdog_stopped:return # An asynchronous stop is always final, even if a checkpoint also fired.
                if self.native_quantum is not None and self.native_quantum.expired() and self.pending is None:
                    self.pending=self.native_quantum.service;self.retry_safe=False
                if self.pending is None: return # The guest finished, or the watchdog ended it; see above for why it is never resumed.
                if guest_time.monotonic()>=self.progress_at: self.progress_tick()
                # dylib fixups, class registration and callbacks can map many
                # pages. Perform those operations after emu_start has returned,
                # outside Unicorn's running CPU and timeout worker.
                started=time.monotonic_ns()
                try:
                    def step(pending=self.pending):
                        if callable(pending): pending()
                        elif not self.bridge.handle(pending): raise ValueError('Pending bridge target disappeared')
                    if self.live is not None and self.retry_safe: self.live.run(step) # arm64_live: only calls with no effect before they fail.
                    else: step()
                finally: host_us+=(time.monotonic_ns()-started)//1000
                if self.bridge is not None and self.bridge.exit_code is not None: return
                from unicorn.arm64_const import UC_ARM64_REG_PC
                current=self.machine.reg_read(UC_ARM64_REG_PC)
        finally:
            state['emulatedMicroseconds']=emulated_us; state['hostMicroseconds']=host_us
            self.watchdog_pid=None;self.emu_deadline=None
