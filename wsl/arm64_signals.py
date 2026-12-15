"""BSD signal delivery to a guest thread, and the real-time interval timer that raises SIGALRM.

xnu bsd/kern/kern_time.c (setitimer, getitimer, realitexpire), bsd/kern/kern_sig.c (postsig) and bsd/dev/arm/unix_signal.c (sendsig, sigreturn).
A signal is delivered as xnu delivers one: on the way back to user mode, to a thread that does not block it. Here that is the moment
between kernel calls (ThreadedMachVM.preempt_if_due), so a handler runs after the call that was in progress has returned, never in the
middle of one; that is within what a real kernel allows (a signal is only delivered on a return to user mode) and no call is interrupted
(the effect of SA_RESTART for every handler).
The CPU is never interrupted here, by the scheduler or by a signal: code that makes no kernel call (libSystem answers getpid from a cache)
runs on until it makes one, and a pending signal waits for it, as a thread waits for its slice. sendsig builds the real 64-bit frame (siginfo, ucontext, mcontext with the full general and
vector state) on the thread's stack or its alternate stack, and starts the trampoline libsystem passed to sigaction (sa_tramp, _sigtramp),
which calls the handler and then sigreturn with the frame and its token.

Only what is implemented is claimed. Sources of signals here: ITIMER_REAL. A pending signal whose action is the default (terminate,
core, stop) stops by name, as do ITIMER_VIRTUAL and ITIMER_PROF when armed.
Measured asker 2026-12-12: real git's progress meter (progress.c set_progress_signal: SIGALRM handler with SA_RESTART and a 1 s
ITIMER_REAL) in every clone.
"""
import os,struct
import guest_clock as guest_time
from unicorn import UcError,arm64_const as regs

UC_TRAD,UC_FLAVOR=1,30
SA_ONSTACK,SA_RESTART,SA_RESETHAND,SA_NODEFER,SA_SIGINFO=0x1,0x2,0x4,0x10,0x40
SS_ONSTACK,SS_DISABLE=1,4
SIGALRM=14
CANT_MASK=(1<<8)|(1<<16)                 # sigcantmask: SIGKILL, SIGSTOP
DEFAULT_IGNORED={16,19,20,28,29}         # SIGURG, SIGCONT, SIGCHLD, SIGWINCH, SIGINFO: SA_IGNORE in sigprop
REDZONE=128                              # C_64_REDZONE_LEN: arm64 Darwin's leaf red zone, left alone below the interrupted sp
# Layout, all little endian, 64-bit user: struct user_sigframe64 { puctx, token, user64_siginfo_t sinfo, struct user_ucontext64 uctx, mcontext64 mctx }.
SIGINFO_SIZE=104                         # signo, errno, code, pid, uid, status, addr, value, band, pad[7]
UCONTEXT=struct.Struct('<iIQQi4xQQQ')    # uc_onstack, uc_sigmask, uc_stack{ss_sp, ss_size, ss_flags}, uc_link, uc_mcsize, uc_mcontext64
MCONTEXT_SIZE=16+272+520                 # __es {far, esr, exception}, __ss {x[29], fp, lr, sp, pc, cpsr, pad}, __ns {v[32], fpsr, fpcr}
SINFO_AT=16;UCTX_AT=SINFO_AT+SIGINFO_SIZE;MCTX_AT=UCTX_AT+UCONTEXT.size
FRAME_SIZE=(MCTX_AT+MCONTEXT_SIZE+15)&~15
X=[getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(29)]
Q=[getattr(regs,f'UC_ARM64_REG_Q{i}') for i in range(32)]
USER_FLAGS=0xf0000000                    # NZCV: the only PSTATE bits a user mcontext may set (xnu masks the mode bits back to EL0 AArch64)

def bit(signum):return 1<<(signum-1)

def strip(pointer):
    """A code pointer from user memory without its pointer-authentication bits (arm64e signs sa_tramp and the handler)."""
    return pointer&0x0000ffffffffffff if pointer>>48 not in (0,0xffff) else pointer

# ----- ITIMER_REAL (kern_time.c) ----------------------------------------------------------------------------
TIMEVAL=struct.Struct('<qi4x')
def read_itimerval(kernel,pointer):
    interval_s,interval_us,value_s,value_us=struct.unpack('<qi4xqi4x',bytes(kernel.read(pointer,32)))
    return (interval_s,interval_us),(value_s,value_us)
def valid(tv):return 0<=tv[0]<=100_000_000 and 0<=tv[1]<1_000_000 # itimerfix
def ns(tv):return tv[0]*1_000_000_000+tv[1]*1000
def timeval(value):return TIMEVAL.pack(value//1_000_000_000,(value%1_000_000_000)//1000)

def current_itimer(kernel,which,now):
    """getitimer's answer: (interval, time left) in ns. ITIMER_REAL counts down in real time; an expired one-shot reads as zero."""
    if which!=0:return kernel.__dict__.get('itimers_other',{}).get(which,(0,0))
    armed=kernel.__dict__.get('itimer_real')
    if not armed:return 0,0
    deadline,interval=armed
    return interval,max(deadline-now,0)

def itimer_call(kernel,number,args,event):
    """83 setitimer(which, value, ovalue) and 86 getitimer(which, value). Returns (value, errno)."""
    which=args[0]&0xffffffff;event.update(which=which)
    if which>2:return 0,22                                    # EINVAL: not ITIMER_REAL, ITIMER_VIRTUAL or ITIMER_PROF
    now=guest_time.monotonic_ns()
    if number==86:
        out=args[1]
        if not kernel.writable_pointer(out,32):return 0,14
        interval,left=current_itimer(kernel,which,now)
        kernel.machine.mem_write(out,timeval(interval)+timeval(left));return 0,0
    new,old=args[1],args[2]
    request=None
    if new:
        try:request=read_itimerval(kernel,new)
        except (ValueError,UcError):return 0,14
        if not valid(request[0]) or not valid(request[1]):return 0,22
    if old:
        if not kernel.writable_pointer(old,32):return 0,14
        interval,left=current_itimer(kernel,which,now)
        kernel.machine.mem_write(old,timeval(interval)+timeval(left))
    if request is None:return 0,0                             # xnu: a NULL value only reads the old one
    interval,value=ns(request[0]),ns(request[1])
    if not value:interval=0                                   # an unarmed timer keeps no interval
    event.update(intervalNs=interval,valueNs=value)
    if which==0:
        kernel.itimer_real=(now+value,interval) if value else None
        return 0,0
    if value:raise ValueError(f'setitimer({"ITIMER_VIRTUAL" if which==1 else "ITIMER_PROF"}) (a timer of guest CPU time) is not implemented')
    kernel.__dict__.setdefault('itimers_other',{}).pop(which,None)
    return 0,0

# ----- posting and delivery (kern_sig.c) ---------------------------------------------------------------------
def expire(kernel,now):
    """realitexpire: an ITIMER_REAL whose time has come posts SIGALRM and, if periodic, is set again for its next period after now."""
    armed=kernel.__dict__.get('itimer_real')
    if not armed or now<armed[0]:return
    deadline,interval=armed
    kernel.__dict__.setdefault('pending_signals',set()).add(SIGALRM)
    if interval:
        missed=(now-deadline)//interval+1
        kernel.itimer_real=(deadline+missed*interval,interval)
    else:kernel.itimer_real=None
    kernel.record(dict(kind='signal',action='posted',signal=SIGALRM,source='ITIMER_REAL'))

def deliver_pending(kernel):
    """On a return to user mode: post what expired, then deliver at most one pending signal the current thread does not block."""
    if kernel.__dict__.get('itimer_real'):expire(kernel,guest_time.monotonic_ns())
    pending=kernel.__dict__.get('pending_signals')
    if not pending:return False
    thread=getattr(kernel,'current',None)
    if thread is None or getattr(thread,'signals_disabled',False) or getattr(thread,'state','running')=='exited':return False
    blocked=getattr(thread,'signal_mask',0)
    actions=kernel.__dict__.get('signal_actions',{})
    for signum in sorted(pending):
        handler,mask,flags=actions.get(signum,(0,0,SA_RESTART))
        if handler==1:pending.discard(signum);continue        # SIG_IGN: discarded at post time in xnu
        if handler==0 and signum in DEFAULT_IGNORED:pending.discard(signum);continue
        if blocked&bit(signum):continue
        if handler==0:raise ValueError(f'signal {signum} reached its default action (terminate, core or stop), which is not implemented')
        pending.discard(signum)
        sendsig(kernel,thread,signum,handler,mask,flags)
        return True
    return False

def token_of(kernel):
    token=kernel.__dict__.get('sigreturn_token')
    if token is None:token=kernel.sigreturn_token=int.from_bytes(os.urandom(8),'little')|1 # ps_sigreturn_token: random per process
    return token

def sendsig(kernel,thread,signum,catcher,action_mask,flags):
    m=kernel.machine
    tramp=kernel.__dict__.get('signal_trampolines',{}).get(signum)
    if not tramp:raise ValueError(f'signal {signum} has a handler but sigaction gave no trampoline (sa_tramp): delivery without _sigtramp is not implemented')
    old_mask=getattr(thread,'signal_mask',0)
    alt_sp,alt_size,alt_flags=getattr(thread,'sigaltstack',(0,0,SS_DISABLE))
    was_onstack=bool(alt_flags&SS_ONSTACK)
    sp=m.reg_read(regs.UC_ARM64_REG_SP);interrupted_sp=sp
    if flags&SA_ONSTACK and not alt_flags&SS_DISABLE and not was_onstack:
        sp=alt_sp+alt_size;thread.sigaltstack=(alt_sp,alt_size,alt_flags|SS_ONSTACK)
    else:sp-=REDZONE
    sp=(sp-FRAME_SIZE)&~15
    sinfo,uctx,mctx=sp+SINFO_AT,sp+UCTX_AT,sp+MCTX_AT
    if not kernel.writable_pointer(sp,FRAME_SIZE):
        raise ValueError(f'signal {signum}: the frame at {sp:#x} is not writable; xnu would kill the task with SIGILL, which is not implemented')
    token=uctx^token_of(kernel)
    ss=struct.pack('<29Q',*(m.reg_read(r) for r in X))+struct.pack('<4QII',m.reg_read(regs.UC_ARM64_REG_X29),m.reg_read(regs.UC_ARM64_REG_X30),
        interrupted_sp,m.reg_read(regs.UC_ARM64_REG_PC),m.reg_read(regs.UC_ARM64_REG_NZCV)&USER_FLAGS,0)
    vector=b''.join((m.reg_read(r)&((1<<128)-1)).to_bytes(16,'little') for r in Q)+struct.pack('<II',m.reg_read(regs.UC_ARM64_REG_FPSR),m.reg_read(regs.UC_ARM64_REG_FPCR))
    mcontext=struct.pack('<QII',0,0,0)+ss+vector
    siginfo=struct.pack('<iiiiIiQQq',signum,0,0,0,0,0,0,0,0).ljust(SIGINFO_SIZE,b'\0') # si_code 0: as xnu fills it for a kernel-posted SIGALRM
    ucontext=UCONTEXT.pack(int(was_onstack),old_mask,alt_sp,alt_size,alt_flags&~SS_ONSTACK|(SS_ONSTACK if was_onstack else 0),0,MCONTEXT_SIZE,mctx)
    frame=struct.pack('<QQ',uctx,token)+siginfo+ucontext+mcontext
    m.mem_write(sp,frame.ljust(FRAME_SIZE,b'\0'))
    thread.signal_mask=(old_mask|action_mask|(0 if flags&SA_NODEFER else bit(signum)))&~CANT_MASK
    if flags&SA_RESETHAND and signum not in (4,5):          # SIGILL and SIGTRAP are never reset
        kernel.signal_actions[signum]=(0,action_mask,flags&~SA_SIGINFO)
    style=UC_FLAVOR if flags&SA_SIGINFO else UC_TRAD
    for register,value in zip(X[:6],(strip(catcher),style,signum,sinfo,uctx,token)):m.reg_write(register,value)
    m.reg_write(regs.UC_ARM64_REG_SP,sp);m.reg_write(regs.UC_ARM64_REG_PC,strip(tramp))
    kernel.record(dict(kind='signal',action='delivered',signal=signum,thread=getattr(thread,'ident',None),handler=hex(catcher),trampoline=hex(tramp),
                       frame=hex(sp),infostyle=style,interruptedPc=hex(struct.unpack_from('<Q',ss,32*8)[0])))

def sigreturn(kernel,uctx,style,token):
    """184 sigreturn(uctx, infostyle, token) for UC_TRAD and UC_FLAVOR: the thread's state, signal mask and alternate-stack flag come
    back from the frame sendsig wrote (or one the handler changed). The call does not return: the restored pc and x0 are the thread's."""
    m=kernel.machine;thread=kernel.current
    if token!=uctx^token_of(kernel):
        raise ValueError(f'sigreturn token {token:#x} does not match the frame at {uctx:#x}: xnu kills the task (SIGSEGV), which is not implemented')
    onstack,mask,_,_,_,_,mcsize,mctx=UCONTEXT.unpack(bytes(kernel.read(uctx,UCONTEXT.size)))
    raw=bytes(kernel.read(mctx,MCONTEXT_SIZE))
    ss=struct.unpack_from('<29Q4QII',raw,16)
    vector=raw[16+272:]
    for register,value in zip(X,ss[:29]):m.reg_write(register,value)
    m.reg_write(regs.UC_ARM64_REG_X29,ss[29]);m.reg_write(regs.UC_ARM64_REG_X30,ss[30]);m.reg_write(regs.UC_ARM64_REG_SP,ss[31])
    m.reg_write(regs.UC_ARM64_REG_PC,ss[32]);m.reg_write(regs.UC_ARM64_REG_NZCV,ss[33]&USER_FLAGS)
    for index,register in enumerate(Q):m.reg_write(register,int.from_bytes(vector[index*16:index*16+16],'little'))
    fpsr,fpcr=struct.unpack_from('<II',vector,512);m.reg_write(regs.UC_ARM64_REG_FPSR,fpsr);m.reg_write(regs.UC_ARM64_REG_FPCR,fpcr)
    thread.signal_mask=mask&~CANT_MASK
    alt_sp,alt_size,alt_flags=getattr(thread,'sigaltstack',(0,0,SS_DISABLE))
    thread.sigaltstack=(alt_sp,alt_size,alt_flags|SS_ONSTACK if onstack&1 else alt_flags&~SS_ONSTACK)
    kernel.record(dict(kind='signal',action='returned',thread=getattr(thread,'ident',None),pc=hex(ss[32]),infostyle=style))

def forget_for_fork_child(kernel):
    """xnu forkproc: the child starts with no pending signal and no interval timer; actions, masks and the alternate stack are inherited."""
    for name in ('itimer_real','itimers_other','pending_signals'):kernel.__dict__.pop(name,None)
