"""Mach kernel timers reached by CFRunLoop, per XNU kern/mk_timer.c."""
import struct,time
class Timers:
    def __init__(self,kernel):self.kernel=kernel;self.armed={};self.names=set();self.knotes={}
    def call(self,number,args):
        k=self.kernel
        if number==-91:
            name=k.new_port('guest',receive=True,send=False,timer=True);k._port(name);self.names.add(name);return name
        name=args[0]&0xffffffff;port=k.ports.get(name)
        if port is None:return 15
        if not port.get('receive'):return 17
        if name not in self.names:return 4
        if number==-92:
            self.armed.pop(name,None);self.names.remove(name);k.remove_port(name,port);return 0
        if number==-93:self.armed[name]=args[1];return 0
        deadline=self.armed.pop(name,0)
        if args[1]:
            if not k.writable_pointer(args[1],8):return 5
            k.machine.mem_write(args[1],struct.pack('<Q',deadline))
        return 0
    def expire(self):
        now=time.monotonic_ns();k=self.kernel
        for name,deadline in list(self.armed.items()):
            if deadline>now:continue
            del self.armed[name]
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
            if kn.period and not kn.flags&0x10: # EV_ONESHOT clear: an interval knote counts every period since it last fired.
                count=1+(now-kn.deadline)//kn.period;kn.deadline+=count*kn.period
            else:count=1;del self.knotes[kn]
            kn.sdata+=count;kn.active=True
            if not kn.disabled:
                if queue.workloop_id is None:k.kevent_wakeup(queue)
                else:k.workloop_wakeup(queue)
    def knote_arm(self,queue,kn):
        """EVFILT_TIMER knote with kn.deadline and kn.period set: fires from expire(), which real idle waits reach."""
        self.knotes[kn]=queue
    def knote_cancel(self,kn):self.knotes.pop(kn,None)
    def next_deadline(self):return min([*self.armed.values(),*(kn.deadline for kn in self.knotes)],default=None)
