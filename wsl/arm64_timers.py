"""Mach kernel timers reached by CFRunLoop, per XNU kern/mk_timer.c."""
import guest_clock as guest_time
import json,os,struct,time
def _record_boot_timer(kernel, action, note, queue, now):
    target = os.environ.get('LUMENWING_BOOT_TIMERS')
    executable = os.path.basename(str(kernel.main_path or ''))
    if not target or executable not in {
        'com.apple.CoreSimulator.CoreSimulatorService', 'SimLaunchHost.arm64', 'simctl'
    }:
        return
    row = dict(at=time.time(), monotonic_ns=now, pid=os.getpid(), image=executable,
               action=action, ident=hex(note.ident), deadline_ns=note.deadline,
               period_ns=note.period, queue=id(queue), workloop=queue.workloop_id)
    try:
        with open(target, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(row) + '\n')
    except OSError:
        pass

class Timers:
    def __init__(self,kernel):self.kernel=kernel;self.armed={};self.armed_ticks={};self.names=set();self.knotes={}
    def call(self,number,args):
        k=self.kernel
        if number==-91:
            name=k.new_port('guest',receive=True,send=False,timer=True);k._port(name);self.names.add(name);return name
        name=args[0]&0xffffffff;port=k.ports.get(name)
        if port is None:return 15
        if not port.get('receive'):return 17
        if name not in self.names:return 4
        if number==-92:
            self.armed.pop(name,None);self.armed_ticks.pop(name,None);self.names.remove(name);k.remove_port(name,port);return 0
        if number==-93: # the guest's deadline is in mach ticks: kept in ns for expiry, with the exact ticks for mk_timer_cancel
            self.armed[name]=guest_time.ns_from_ticks(args[1]);self.armed_ticks[name]=args[1];return 0
        self.armed.pop(name,None);deadline=self.armed_ticks.pop(name,0)
        if args[1]:
            if not k.writable_pointer(args[1],8):return 5
            k.machine.mem_write(args[1],struct.pack('<Q',deadline))
        return 0
    def expire(self):
        if not hasattr(self,'bootstrap_grace'):
            from arm64_bootstrap_grace import BootstrapGrace
            self.bootstrap_grace=BootstrapGrace(self)
        self.bootstrap_grace.tick()
        now=guest_time.monotonic_ns();k=self.kernel
        for name,deadline in list(self.armed.items()):
            if deadline>now:continue
            del self.armed[name];self.armed_ticks.pop(name,None)
            port=k.ports.get(name)
            if port is None or not port.get('receive'):continue
            # XNU mk_timer_expire sends once for each armed expiration,
            # regardless of earlier unread messages. Its kernel send uses
            # MACH_SEND_KERNEL_DEFAULT (MACH_SEND_ALWAYS), so neither an
            # outstanding timer message nor the user-send qlimit coalesces it.
            # Exact mk_timer_expire_msg_t: header id0 + unused[3] zero u64.
            from arm64_ipc import Message
            message=Message(0,name,0,0,0,bytes(24),sender_audit=bytes(32))
            k._enqueue(name,message)
        for kn,queue in list(self.knotes.items()):
            if kn.deadline>now:continue
            _record_boot_timer(k, 'fire', kn, queue, now)
            if kn.period and not kn.flags&0x10: # EV_ONESHOT clear: an interval knote counts every period since it last fired.
                count=1+(now-kn.deadline)//kn.period;kn.deadline+=count*kn.period
            else:count=1;del self.knotes[kn]
            kn.sdata+=count;kn.active=True
            if not kn.disabled:
                if queue.workloop_id is None:k.kevent_wakeup(queue)
                else:k.workloop_wakeup(queue)
    def knote_arm(self,queue,kn):
        """EVFILT_TIMER knote with kn.deadline and kn.period set: fires from expire(), which real idle waits reach."""
        if not hasattr(self,'bootstrap_grace'):
            from arm64_bootstrap_grace import BootstrapGrace
            self.bootstrap_grace=BootstrapGrace(self)
        self.bootstrap_grace.prepare(queue,kn)
        self.knotes[kn]=queue
        _record_boot_timer(self.kernel, 'arm', kn, queue, guest_time.monotonic_ns())
        if self.bootstrap_grace.seconds and kn.ident==0xffffffffffffff00 and kn.filter==-7 and not kn.period:
            self.bootstrap_grace.next_scan=0
            self.bootstrap_grace.tick()
    def knote_cancel(self,kn):
        queue = self.knotes.pop(kn, None)
        if queue is not None:
            _record_boot_timer(self.kernel, 'cancel', kn, queue, guest_time.monotonic_ns())
    def next_deadline(self):
        if hasattr(self,'bootstrap_grace'):self.bootstrap_grace.tick()
        return min([*self.armed.values(),*(kn.deadline for kn in self.knotes)],default=None)
