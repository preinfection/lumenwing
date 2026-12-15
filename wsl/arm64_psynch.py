import guest_clock as guest_time
"""psynch: the kernel half of libpthread's contended mutexes and condition variables.

A port of Darling's copy of Apple's libpthread kern/kern_synch.c (_psynch_mutexwait, _psynch_mutexdrop,
_psynch_cvwait, _psynch_cvsignal, _psynch_cvbroad, _psynch_cvclrprepost and the ksyn_* queue helpers),
kept close to the C so it can be checked against it line by line. Threads block and wake through
arm64_threads' scheduler; a blocked thread's continuation runs when it is back on the CPU, as xnu's
thread_block_parameter continuations do. Read/write locks are ported too (__psynch_rw_lock, _psynch_rw_unlock, kwq_handle_unlock and helpers), first asked for by real FinderKit under real NSLocalSavePanel, r76; the long-read and yield-write forms, which xnu answers ESRCH, are not reached.
Differences from xnu, all unobservable to a single process: process-shared objects are keyed by address
(this process maps no shared memory), and there are no turnstiles or priority pushes.
"""

PTHRW_COUNT_SHIFT = 8
PTHRW_INC = 1 << PTHRW_COUNT_SHIFT
PTHRW_BIT_MASK = PTHRW_INC - 1
PTHRW_COUNT_MASK = ~PTHRW_BIT_MASK & 0xffffffff
PTHRW_MAX_READERS = PTHRW_COUNT_MASK
PTH_RWL_KBIT, PTH_RWL_EBIT, PTH_RWL_MTX_WAIT, PTH_RWL_IBIT = 0x01, 0x02, 0x20, 0x80
PTHRW_RWL_INIT = PTH_RWL_IBIT
PTH_RWS_SBIT = 0x01
PTH_RWS_CV_CBIT, PTH_RWS_CV_PBIT, PTH_RWS_CV_MBIT = 0x01, 0x02, 0x40
PTHRW_RWS_INIT = PTH_RWS_SBIT
PTHREAD_MTX_TID_SWITCHING = (1 << 64) - 1
KWE_THREAD_INWAIT, KWE_THREAD_PREPOST, KWE_THREAD_BROADCAST = 1, 2, 3
_PTHREAD_MTX_OPT_POLICY_FIRSTFIT, _PTHREAD_MTX_OPT_POLICY_MASK = 0x080, 0x1c0
_PTHREAD_MTX_OPT_MUTEX = 0x2000
KSYN_WQTYPE_INWAIT, KSYN_WQTYPE_INDROP = 0x1000, 0x2000
KSYN_WQTYPE_MTX, KSYN_WQTYPE_CVAR, KSYN_WQTYPE_MASK = 0x01, 0x02, 0xff
KSYN_WQTYPE_MUTEXDROP = KSYN_WQTYPE_INDROP | KSYN_WQTYPE_MTX
KSYN_KWF_INITCLEARED, KSYN_KWF_ZEROEDOUT, KSYN_KWF_OVERLAP_GUARD = 0x1, 0x2, 0x8
KSYN_WQTYPE_RWLOCK = 0x04
PTH_RWL_WBIT, PTH_RWL_MBIT = 0x04, 0x40
PTHRW_RWS_SAVEMASK = 0x04  # PTH_RWS_WSVBIT
PTH_RW_TYPE_READ, PTH_RW_TYPE_WRITE, PTH_RW_TYPE_MASK = 0x01, 0x04, 0xff
PTH_RWSHFT_TYPE_READ, PTH_RWSHFT_TYPE_WRITE, PTH_RWSHFT_TYPE_MASK = 0x0100, 0x0400, 0xff00
KW_UNLOCK_PREPOST, KW_UNLOCK_PREPOST_READLOCK, KW_UNLOCK_PREPOST_WRLOCK = 0x01, 0x08, 0x20
KWQ_INTR_READ = 1
KSYN_QUEUE_READ, KSYN_QUEUE_WRITE, KSYN_QUEUE_MAX = 0, 1, 2
SEQFIT, FIRSTFIT = 0, 1
KWQ_INTR_NONE, KWQ_INTR_WRITE = 0, 2  # PTH_RW_TYPE_WRITE
ECVCLEARED, ECVPREPOST = 0x100, 0x200
EINVAL, EBUSY, ESRCH, ETIMEDOUT = 22, 16, 3, 60
KERN_SUCCESS, KERN_NOT_WAITING = 0, 24
M32 = 0xffffffff


def is_seqlower(x, y):
    x &= PTHRW_COUNT_MASK; y &= PTHRW_COUNT_MASK
    return (y - x) < PTHRW_MAX_READERS // 2 if x < y else (x - y) > PTHRW_MAX_READERS // 2


def is_seqlower_eq(x, y):
    return (x & PTHRW_COUNT_MASK) == (y & PTHRW_COUNT_MASK) or is_seqlower(x, y)


def is_seqhigher(x, y):
    x &= PTHRW_COUNT_MASK; y &= PTHRW_COUNT_MASK
    return (x - y) < PTHRW_MAX_READERS // 2 if x > y else (y - x) > PTHRW_MAX_READERS // 2


def is_seqhigher_eq(x, y):
    return (x & PTHRW_COUNT_MASK) == (y & PTHRW_COUNT_MASK) or is_seqhigher(x, y)


def diff_genseq(x, y):
    x &= PTHRW_COUNT_MASK; y &= PTHRW_COUNT_MASK
    if x == y: return 0
    if x > y: return x - y
    return ((PTHRW_MAX_READERS - y) + x + PTHRW_INC) & M32


def find_diff(upto, lowest):
    if upto == lowest: return 0
    diff = diff_genseq(lowest, upto) if is_seqlower(upto, lowest) else diff_genseq(upto, lowest)
    return diff >> PTHRW_COUNT_SHIFT


class KWE:
    def __init__(self, state, lockseq, thread=None):
        self.state = state; self.lockseq = lockseq & PTHRW_COUNT_MASK; self.count = 1
        self.thread = thread; self.psynchretval = 0; self.kwqqueue = None


class Queue:
    def __init__(self):
        self.items = []; self.firstnum = 0; self.lastnum = 0

    @property
    def count(self): return len(self.items)


class KWQ:
    def __init__(self, address):
        self.addr = address; self.type = 0; self.iocount = 0; self.dropcount = 0
        self.queues = [Queue() for _ in range(KSYN_QUEUE_MAX)]
        self.inqueue = 0; self.fakecount = 0; self.lowseq = 0; self.highseq = 0
        self.lword = self.uword = self.sword = 0; self.kflags = 0; self.owner = None
        self.cvkernelseq = 0; self.nextseqword = PTHRW_RWS_INIT
        self.clear_reinit()

    def clear_reinit(self):  # CLEAR_REINIT_BITS
        if self.type & KSYN_WQTYPE_MASK == KSYN_WQTYPE_CVAR and self.inqueue not in (0, self.fakecount):
            raise ValueError(f'psynch CV entries in queue during reinit {self.inqueue}:{self.fakecount}')
        if self.type & KSYN_WQTYPE_MASK == KSYN_WQTYPE_RWLOCK:
            self.nextseqword = PTHRW_RWS_INIT; self.kflags &= ~KSYN_KWF_OVERLAP_GUARD
        self.clear_prepost(); self.lastunlockseq = PTHRW_RWL_INIT; self.lastseqword = PTHRW_RWS_INIT
        self.clear_intr(); self.lword = 0; self.uword = 0; self.sword = PTHRW_RWS_INIT

    def clear_prepost(self): self.prepost = dict(count=0, lseq=0, sseq=PTHRW_RWS_INIT)
    def mark_prepost(self, count, lseq, sseq): self.prepost = dict(count=count, lseq=lseq, sseq=sseq)
    def clear_intr(self): self.intr = dict(type=KWQ_INTR_NONE, count=0, seq=0, returnbits=0)
    def mark_intr(self, kind, count, seq, bits): self.intr = dict(type=kind, count=count, seq=seq, returnbits=bits)
    def used(self): return self.inqueue != 0 or self.prepost['count'] != 0 or self.intr['count'] != 0


class Psynch:
    """psynch syscalls for a ThreadedMachVM kernel (`kernel`)."""
    def __init__(self, kernel):
        self.kernel = kernel; self.table = {}

    # ----- wait queue lifetime ---------------------------------------------------------------------------
    def wqfind(self, address, mgen, ugen, sgen, flags, wqtype):
        kwq = self.table.get(address)
        if kwq is None:
            kwq = self.table[address] = KWQ(address)
        elif kwq.type & KSYN_WQTYPE_MASK != wqtype & KSYN_WQTYPE_MASK:
            if not kwq.used() and kwq.iocount == 0: kwq.type = 0  # mark for reinitialization
            else: return EINVAL, None  # _kwq_report_inuse (the iocount==1 drop-wait case cannot arise without preemption)
        if kwq.type == 0:
            kwq.type = wqtype & KSYN_WQTYPE_MASK; kwq.clear_reinit()
            kwq.lword, kwq.uword, kwq.sword = mgen, ugen, sgen; kwq.owner = None; kwq.kflags = 0
        kwq.iocount += 1
        if wqtype == KSYN_WQTYPE_MUTEXDROP: kwq.dropcount += 1
        return 0, kwq

    def wqrelease(self, kwq, qfreenow, wqtype):
        if wqtype == KSYN_WQTYPE_MUTEXDROP: kwq.dropcount -= 1
        kwq.iocount -= 1
        if qfreenow and kwq.iocount == 0 and not kwq.used():
            # Mutex and CV paths always free immediately (qfreenow=1). A rwlock's stays (qfreenow=0), with its last unlock and overlap state: xnu frees it about 10 s idle, which no thread can tell from keeping it. A new lock at the same address clears it (check_init), as a different kind of lock does (wqfind).
            if self.table.get(kwq.addr) is kwq: del self.table[kwq.addr]

    # ----- queues --------------------------------------------------------------------------------------
    def update_low_high(self, kwq, lockseq):
        if kwq.inqueue == 1: kwq.lowseq = kwq.highseq = lockseq
        else:
            if is_seqlower(lockseq, kwq.lowseq): kwq.lowseq = lockseq
            if is_seqhigher(lockseq, kwq.highseq): kwq.highseq = lockseq

    def find_nextlowseq(self, kwq):
        lowest = None
        for q in kwq.queues:
            if q.count and (lowest is None or is_seqlower(q.firstnum, lowest)): lowest = q.firstnum
        return lowest or 0

    def find_nexthighseq(self, kwq):
        highest = None
        for q in kwq.queues:
            if q.count and (highest is None or is_seqhigher(q.lastnum, highest)): highest = q.lastnum
        return highest or 0

    def queue_insert(self, kwq, kqi, kwe, mgen, fit):
        kq = kwq.queues[kqi]; lockseq = mgen & PTHRW_COUNT_MASK; res = 0
        if kwe.kwqqueue is not None: raise ValueError('psynch: adding enqueued item to another queue')
        if kq.count == 0:
            kq.items.insert(0, kwe); kq.firstnum = kq.lastnum = lockseq
        elif fit == FIRSTFIT:
            kq.items.append(kwe)
            if is_seqlower(lockseq, kq.firstnum): kq.firstnum = lockseq
            if is_seqhigher(lockseq, kq.lastnum): kq.lastnum = lockseq
        elif lockseq in (kq.firstnum, kq.lastnum):
            res = EBUSY  # the cancelled-prepost exception cannot apply: this kernel has no cancellation
        elif is_seqlower(kq.lastnum, lockseq):
            kq.items.append(kwe); kq.lastnum = lockseq
        elif is_seqlower(lockseq, kq.firstnum):
            kq.items.insert(0, kwe); kq.firstnum = lockseq
        else:
            res = ESRCH
            for index, q_kwe in enumerate(kq.items):
                if is_seqhigher(q_kwe.lockseq, lockseq): kq.items.insert(index, kwe); res = 0; break
        if res == 0:
            kwe.kwqqueue = kwq; kwq.inqueue += 1; self.update_low_high(kwq, lockseq)
        return res

    def queue_remove_item(self, kwq, kq, kwe):
        if kq.count == 0: raise ValueError('psynch: removing item from empty queue')
        if kwe.kwqqueue is not kwq: raise ValueError('psynch: removing item from wrong queue')
        kq.items.remove(kwe); kwe.kwqqueue = None
        if kq.count > 0:
            kq.firstnum = kq.items[0].lockseq & PTHRW_COUNT_MASK; kq.lastnum = kq.items[-1].lockseq & PTHRW_COUNT_MASK
        else: kq.firstnum = kq.lastnum = 0
        kwq.inqueue -= 1
        if kwq.inqueue > 0:
            curseq = kwe.lockseq & PTHRW_COUNT_MASK
            if kwq.lowseq == curseq: kwq.lowseq = self.find_nextlowseq(kwq)
            if kwq.highseq == curseq: kwq.highseq = self.find_nexthighseq(kwq)
        else: kwq.lowseq = kwq.highseq = 0

    @staticmethod
    def queue_find_seq(kq, seq):
        return next((k for k in kq.items if k.lockseq & PTHRW_COUNT_MASK == seq), None)

    @staticmethod
    def queue_find_cvpreposeq(kq, cgen):
        lgen = cgen & PTHRW_COUNT_MASK
        for kwe in kq.items:
            if is_seqhigher_eq(kwe.lockseq, cgen):
                if kwe.state == KWE_THREAD_INWAIT and kwe.lockseq & PTHRW_COUNT_MASK != lgen: return None
                return kwe
        return None

    @staticmethod
    def queue_find_signalseq(kwq, kq, uptoseq, signalseq):
        result = None
        for q_kwe in list(kq.items):
            if q_kwe.state == KWE_THREAD_PREPOST and is_seqhigher(q_kwe.lockseq, uptoseq): return result
            if q_kwe.state in (KWE_THREAD_PREPOST, KWE_THREAD_BROADCAST):
                if is_seqlower(q_kwe.lockseq, uptoseq): continue
                return q_kwe
            if q_kwe.state == KWE_THREAD_INWAIT:
                if is_seqhigher(q_kwe.lockseq, uptoseq): return result
                if q_kwe.kwqqueue is kwq:  # no thread here is ever cancelled
                    if is_seqhigher_eq(q_kwe.lockseq, signalseq): return q_kwe
                    if result is None: result = q_kwe
            else: raise ValueError(f'psynch: unknown wait queue element type {q_kwe.state}')
        return result

    def queue_free_items(self, kwq, kqi, upto, everything):
        tseq = upto & PTHRW_COUNT_MASK; kq = kwq.queues[kqi]
        while kq.items:
            kwe = kq.items[0]
            if not everything and is_seqhigher(kwe.lockseq, tseq): break
            if kwe.state == KWE_THREAD_INWAIT:
                self.signal(kwq, kqi, kwe, PTHRW_INC | PTH_RWS_CV_MBIT | PTH_RWL_MTX_WAIT)
            else:
                self.queue_remove_item(kwq, kq, kwe); kwq.fakecount -= 1

    # ----- waiting and waking ----------------------------------------------------------------------------
    def wait(self, kwq, kqi, lockseq, fit, deadline, continuation, pc, label):
        """ksyn_wait: queue the current thread and block it; `continuation(kwe, error)` runs on resume.
        Returns an error if the element cannot be queued, else None (the caller has blocked)."""
        thread = self.kernel.current
        kwe = KWE(KWE_THREAD_INWAIT, lockseq, thread)
        res = self.queue_insert(kwq, kqi, kwe, lockseq, fit)
        if res: return res
        kwe.waiting = True; kwe.continuation = continuation; thread.psynch_kwe = kwe

        def timed_out(waiter):  # the wait ends with THREAD_TIMED_OUT; the element stays queued for the continuation
            kwe.waiting = False
            self.kernel.wake(waiter, 0, False, lambda t: continuation(kwe, ETIMEDOUT))
        self.kernel.block(pc, dict(on=label, address=hex(kwq.addr), seq=hex(kwe.lockseq)), deadline, timed_out)
        return None

    def signal(self, kwq, kqi, kwe, updateval, continuation=None):
        """ksyn_signal: dequeue a waiting element and wake its thread (KERN_NOT_WAITING if it already left)."""
        if kwe is None:
            if not kwq.queues[kqi].items: raise ValueError('psynch: signaling empty queue')
            kwe = kwq.queues[kqi].items[0]
        if kwe.state != KWE_THREAD_INWAIT: raise ValueError('psynch: signaling non-waiting element')
        self.queue_remove_item(kwq, kwq.queues[kqi], kwe)
        kwe.psynchretval = updateval
        if not getattr(kwe, 'waiting', False): return KERN_NOT_WAITING
        kwe.waiting = False
        self.kernel.wake(kwe.thread, 0, False, lambda t: kwe.continuation(kwe, 0))
        return KERN_SUCCESS

    def set_owner(self, kwq, thread):
        kwq.owner = thread  # turnstile owner; this scheduler applies no priority push

    def mtxsignal(self, kwq, kwe, updateval):
        if kwe is None:
            if not kwq.queues[KSYN_QUEUE_WRITE].items: raise ValueError('psynch: ksyn_mtxsignal signaling empty queue')
            kwe = kwq.queues[KSYN_QUEUE_WRITE].items[0]
        ret = self.signal(kwq, KSYN_QUEUE_WRITE, kwe, updateval)
        self.set_owner(kwq, kwe.thread if ret == KERN_SUCCESS else None)
        return ret

    # ----- mutexes ---------------------------------------------------------------------------------------
    def mutexdrop_internal(self, kwq, mgen, ugen, flags):
        firstfit = flags & _PTHREAD_MTX_OPT_POLICY_MASK == _PTHREAD_MTX_OPT_POLICY_FIRSTFIT
        nextgen = (ugen + PTHRW_INC) & M32
        kwq.lastunlockseq = ugen & PTHRW_COUNT_MASK
        while True:  # redrive
            updatebits = (kwq.highseq & PTHRW_COUNT_MASK) | (PTH_RWL_EBIT | PTH_RWL_KBIT)
            if firstfit:
                if kwq.inqueue == 0:
                    kwq.mark_prepost(kwq.prepost['count'] + 1, mgen & PTHRW_COUNT_MASK, 0)
                    self.set_owner(kwq, None)
                elif self.mtxsignal(kwq, None, updatebits) == KERN_NOT_WAITING: continue
                break
            prepost = False
            if kwq.inqueue == 0: prepost = True
            else:
                low_writer = kwq.queues[KSYN_QUEUE_WRITE].firstnum & PTHRW_COUNT_MASK
                if low_writer == nextgen:
                    if self.mtxsignal(kwq, None, updatebits | PTH_RWL_MTX_WAIT) == KERN_NOT_WAITING:
                        kwq.mark_intr(KWQ_INTR_WRITE, 1, nextgen, updatebits)
                elif is_seqhigher(low_writer, nextgen): prepost = True
                else:
                    kwe = self.queue_find_seq(kwq.queues[KSYN_QUEUE_WRITE], nextgen)
                    if kwe is not None:
                        if self.mtxsignal(kwq, kwe, updatebits | PTH_RWL_MTX_WAIT) == KERN_NOT_WAITING: continue
                    else: prepost = True
            if prepost:
                if kwq.prepost['count'] == 0: kwq.mark_prepost(1, nextgen & PTHRW_COUNT_MASK, 0)
                # else __FAILEDUSERTEST__("multiple preposts"): xnu continues without a second prepost.
                self.set_owner(kwq, None)
            break
        self.wqrelease(kwq, 1, KSYN_WQTYPE_MUTEXDROP)
        return 0

    def mutexdrop(self, mutex, mgen, ugen, tid, flags):
        error, kwq = self.wqfind(mutex, mgen, ugen, 0, flags, KSYN_WQTYPE_MUTEXDROP)
        if error: return error, 0
        return 0, self.mutexdrop_internal(kwq, mgen, ugen, flags)

    def mutexwait(self, pc, mutex, mgen, ugen, tid, flags):
        """Returns (error, retval) if it completes now, or None after blocking the current thread."""
        firstfit = flags & _PTHREAD_MTX_OPT_POLICY_MASK == _PTHREAD_MTX_OPT_POLICY_FIRSTFIT
        lseq = mgen & PTHRW_COUNT_MASK
        error, kwq = self.wqfind(mutex, mgen, ugen, 0, flags, KSYN_WQTYPE_INWAIT | KSYN_WQTYPE_MTX)
        if error: return error, 0
        release = lambda: self.wqrelease(kwq, 1, KSYN_WQTYPE_INWAIT | KSYN_WQTYPE_MTX)
        intr = kwq.intr
        if intr['count'] and intr['type'] == KWQ_INTR_WRITE and (not intr['seq'] or is_seqlower_eq(lseq, intr['seq'])):
            intr['count'] -= 1; retval = intr['returnbits']
            if retval == 0: kwq.clear_intr()
            self.set_owner(kwq, self.kernel.current); release(); return 0, retval
        if kwq.prepost['count'] and (firstfit or lseq == kwq.prepost['lseq']):
            kwq.prepost['count'] -= 1
            if not firstfit:
                if kwq.prepost['count'] > 0:
                    kwq.prepost['lseq'] = (kwq.prepost['lseq'] + PTHRW_INC) & M32; release(); return EINVAL, 0
                kwq.clear_prepost()
            if kwq.inqueue == 0: updatebits = lseq | (PTH_RWL_KBIT | PTH_RWL_EBIT)
            else: updatebits = (kwq.highseq & PTHRW_COUNT_MASK) | (PTH_RWL_KBIT | PTH_RWL_EBIT)
            updatebits &= ~PTH_RWL_MTX_WAIT
            self.set_owner(kwq, self.kernel.current); release(); return 0, updatebits
        # Owner hint: only a turnstile inheritor in xnu. Keep the kernel's view unless the hint names a live thread.
        if tid not in (0, PTHREAD_MTX_TID_SWITCHING) and not (kwq.lastunlockseq != PTHRW_RWL_INIT and is_seqlower(ugen, kwq.lastunlockseq)):
            hinted = next((t for t in self.kernel.threads.values()
                           if t.state != 'exited' and self.kernel.guest_thread_id(t) == tid), None)
            if hinted is not None: self.set_owner(kwq, hinted)

        def resume(kwe, error):  # psynch_mtxcontinue
            if error:
                if kwe.kwqqueue is not None: self.queue_remove_item(kwq, kwq.queues[KSYN_QUEUE_WRITE], kwe)
                self.kernel.set_result(error, True)
            else:
                self.kernel.set_result(kwe.psynchretval & ~PTH_RWL_MTX_WAIT, False)
            release()
        error = self.wait(kwq, KSYN_QUEUE_WRITE, mgen, FIRSTFIT if firstfit else SEQFIT, None, resume, pc, 'psynch_mutex')
        if error: release(); return error, 0
        return None

    # ----- pthread_rwlock ------------------------------------------------------------------------------
    @staticmethod
    def check_init(kwq, lgenval):  # _ksyn_check_init
        res = (lgenval & PTHRW_RWL_INIT) != 0
        if res and not kwq.kflags & KSYN_KWF_INITCLEARED:
            kwq.clear_reinit(); kwq.kflags |= KSYN_KWF_INITCLEARED
        return res

    @staticmethod
    def queue_count_tolowest(kq, upto):  # ksyn_queue_count_tolowest
        if kq.count == 0 or is_seqhigher(kq.firstnum, upto): return 0
        if upto == kq.firstnum: return 1
        count = 0
        for kwe in kq.items:
            curval = kwe.lockseq & PTHRW_COUNT_MASK
            if is_seqhigher(curval, upto): break
            count += 1
            if upto == curval: break
        return count

    def find_seq_till(self, kwq, upto, nwaiters):  # (found, count)
        count = 0
        for kq in kwq.queues:
            count += self.queue_count_tolowest(kq, upto)
            if count >= nwaiters: break
        return (count != 0 and count >= nwaiters), count

    @staticmethod
    def find_rw_lowest(kwq, flags, premgen):  # kwq_find_rw_lowest: (type, lowest)
        rwtype = 0; lowest = [0] * KSYN_QUEUE_MAX; numbers = []
        for kqi, shifted, kind, prepost in ((KSYN_QUEUE_READ, PTH_RWSHFT_TYPE_READ, PTH_RW_TYPE_READ, KW_UNLOCK_PREPOST_READLOCK),
                                            (KSYN_QUEUE_WRITE, PTH_RWSHFT_TYPE_WRITE, PTH_RW_TYPE_WRITE, KW_UNLOCK_PREPOST_WRLOCK)):
            kq = kwq.queues[kqi]
            if kq.count != 0 or flags & prepost:
                rwtype |= shifted
                first = premgen
                if kq.count != 0:
                    first = kq.firstnum
                    if flags & prepost and is_seqlower(premgen, first): first = premgen
                lowest[kqi] = first; numbers.append((first, kind))
        if not numbers: raise ValueError('psynch: nothing in the queue for a rwlock grant')
        low, lowtype = numbers[0]
        for number, kind in numbers[1:]:
            if is_seqlower(number, low): low, lowtype = number, kind
        return rwtype | lowtype, lowest

    def wakeupreaders(self, kwq, limitread, allreaders, updatebits):  # ksyn_wakeupreaders: failed wakeups
        kq = kwq.queues[KSYN_QUEUE_READ]; failed = 0
        while kq.count != 0 and (allreaders or is_seqlower(kq.firstnum, limitread)):
            if self.signal(kwq, KSYN_QUEUE_READ, None, updatebits) == KERN_NOT_WAITING: failed += 1
        return failed

    def handle_unlock(self, kwq, rw_wc, flags, premgen):  # kwq_handle_unlock: (updatebits, block)
        kq = kwq.queues[KSYN_QUEUE_READ]; block = 1; updatebits = 0; curthreturns = 0
        kwq.lastseqword = rw_wc; kwq.lastunlockseq = rw_wc & PTHRW_COUNT_MASK
        kwq.kflags &= ~KSYN_KWF_OVERLAP_GUARD
        rwtype, lowest = self.find_rw_lowest(kwq, flags, premgen)
        low_writer = lowest[KSYN_QUEUE_WRITE]
        kind = rwtype & PTH_RW_TYPE_MASK
        if kind == PTH_RW_TYPE_READ:
            if rwtype & PTH_RWSHFT_TYPE_WRITE: updatebits |= PTH_RWL_WBIT | PTH_RWL_KBIT
            limitrdnum = 0; allreaders = 0; numneeded = 0
            if rwtype & PTH_RWSHFT_TYPE_WRITE:
                limitrdnum = low_writer
                numneeded = self.queue_count_tolowest(kq, limitrdnum)
                if flags & KW_UNLOCK_PREPOST_READLOCK and is_seqlower(premgen, limitrdnum):
                    curthreturns = 1; numneeded += 1
            else:
                allreaders = 1
                kwq.kflags |= KSYN_KWF_OVERLAP_GUARD
                numneeded += kq.count
                if flags & KW_UNLOCK_PREPOST_READLOCK:
                    curthreturns = 1; numneeded += 1
            updatebits = (updatebits + (numneeded << PTHRW_COUNT_SHIFT)) & M32
            kwq.nextseqword = ((rw_wc & PTHRW_COUNT_MASK) + updatebits) & M32
            if curthreturns: block = 0
            nfailed = self.wakeupreaders(kwq, limitrdnum, allreaders, updatebits)
            if nfailed: kwq.mark_intr(KWQ_INTR_READ, nfailed, limitrdnum, updatebits)
            if kwq.queues[KSYN_QUEUE_WRITE].count != 0 and not updatebits & PTH_RWL_WBIT:
                raise ValueError(f'psynch: writer pending but no write bit set {updatebits:#x}')
        elif kind == PTH_RW_TYPE_WRITE:
            updatebits |= PTHRW_INC | PTH_RWL_KBIT | PTH_RWL_EBIT
            writers = kwq.queues[KSYN_QUEUE_WRITE]
            if flags & KW_UNLOCK_PREPOST_WRLOCK and low_writer == premgen:
                block = 0
                if writers.count != 0: updatebits |= PTH_RWL_WBIT
            else:
                if writers.count > 1 or flags & KW_UNLOCK_PREPOST_WRLOCK: updatebits |= PTH_RWL_WBIT
                if self.signal(kwq, KSYN_QUEUE_WRITE, None, updatebits) == KERN_NOT_WAITING:
                    kwq.mark_intr(KWQ_INTR_WRITE, 1, low_writer, updatebits)
            kwq.nextseqword = ((rw_wc & PTHRW_COUNT_MASK) + updatebits) & M32
        else: raise ValueError('psynch: invalid type for rwlock grants')
        return updatebits, block

    def handle_preposted_wakeup(self, kwq, kind, lseq):  # _kwq_handle_preposted_wakeup: the granted bits, or None
        if kwq.prepost['count'] == 0 or not is_seqlower_eq(lseq, kwq.prepost['lseq']): return None
        kwq.prepost['count'] -= 1
        if kwq.prepost['count'] > 0: return None
        pp_sseq = kwq.prepost['sseq']
        kwq.clear_prepost(); kwq.kflags &= ~KSYN_KWF_INITCLEARED
        updatebits, block = self.handle_unlock(kwq, pp_sseq, kind | KW_UNLOCK_PREPOST, lseq)
        return None if block else updatebits

    @staticmethod
    def handle_overlap(kwq, kind, lgenval, rw_wc):  # _kwq_handle_overlap: the granted bits, or None
        if kind != PTH_RW_TYPE_READ: return None
        if kwq.kflags & KSYN_KWF_OVERLAP_GUARD and not rw_wc & PTHRW_RWS_SAVEMASK and not lgenval & PTH_RWL_WBIT:
            if is_seqlower_eq(rw_wc, kwq.nextseqword) or is_seqhigher_eq(kwq.lastseqword, rw_wc):
                kwq.nextseqword = (kwq.nextseqword + PTHRW_INC) & M32
                return PTHRW_INC | (kwq.nextseqword & PTHRW_BIT_MASK) | PTH_RWL_MBIT
        return None

    def rw_lock(self, pc, kind, rwlock, lgenval, ugenval, rw_wc, flags):
        """__psynch_rw_lock. (error, retval) if it completes now, or None after blocking the current thread."""
        lockseq = lgenval & PTHRW_COUNT_MASK
        if kind == PTH_RW_TYPE_READ: prepost_type, kqi, label = KW_UNLOCK_PREPOST_READLOCK, KSYN_QUEUE_READ, 'psynch_rw_read'
        else: prepost_type, kqi, label = KW_UNLOCK_PREPOST_WRLOCK, KSYN_QUEUE_WRITE, 'psynch_rw_write'
        wqtype = KSYN_WQTYPE_INWAIT | KSYN_WQTYPE_RWLOCK
        error, kwq = self.wqfind(rwlock, lgenval, ugenval, rw_wc, flags, wqtype)
        if error: return error, 0
        self.check_init(kwq, lgenval)
        release = lambda: self.wqrelease(kwq, 0, wqtype)
        intr = kwq.intr
        if intr['count'] != 0 and intr['type'] == kind and (not intr['seq'] or is_seqlower_eq(lockseq, intr['seq'])):  # _kwq_handle_interrupted_wakeup
            intr['count'] -= 1; retval = intr['returnbits']
            if retval == 0: kwq.clear_intr()
            release(); return 0, retval
        # Overlap first, as it is not counted against the prepost. It uses the flags in lgenval, not lockseq.
        retval = self.handle_overlap(kwq, kind, lgenval, rw_wc)
        if retval is None: retval = self.handle_preposted_wakeup(kwq, prepost_type, lockseq)
        if retval is not None:
            release(); return 0, retval

        def resume(kwe, error):  # _psynch_rw_continue
            if error:
                if kwe.kwqqueue is not None: self.queue_remove_item(kwq, kwq.queues[kqi], kwe)
                self.kernel.set_result(error, True)
            else: self.kernel.set_result(kwe.psynchretval, False)
            release()
        error = self.wait(kwq, kqi, lgenval, SEQFIT, None, resume, pc, label)
        if error: release(); return error, 0
        return None

    def rw_unlock(self, rwlock, lgenval, ugenval, rw_wc, flags):  # _psynch_rw_unlock: (error, retval)
        updatebits = 0; curgen = lgenval & PTHRW_COUNT_MASK; clearedkflags = False
        wqtype = KSYN_WQTYPE_INDROP | KSYN_WQTYPE_RWLOCK
        error, kwq = self.wqfind(rwlock, lgenval, ugenval, rw_wc, flags, wqtype)
        if error: return error, 0
        isinit = self.check_init(kwq, lgenval)
        # If the last unlock's sequence is set, the current one must not be lower: it would be spurious.
        if not (kwq.lastunlockseq != PTHRW_RWL_INIT and is_seqlower(ugenval, kwq.lastunlockseq)):
            diff = find_diff(lgenval, ugenval)  # If L-U != the number of waiters, it needs a prepost.
            found, count = self.find_seq_till(kwq, curgen, diff)
            if not found and (count == 0 or count < diff):
                if kwq.prepost['sseq'] & PTH_RWS_SBIT or is_seqhigher_eq(rw_wc, kwq.prepost['sseq']):
                    kwq.mark_prepost(diff - count, curgen, rw_wc)
                    updatebits = lgenval  # So this one does no unlock handling.
            else:
                if isinit and kwq.kflags & KSYN_KWF_INITCLEARED:
                    kwq.kflags &= ~KSYN_KWF_INITCLEARED; clearedkflags = True
                kwq.clear_prepost()
                updatebits, _ = self.handle_unlock(kwq, rw_wc, 0, 0)
        # rdar://22244050: a failed wakeup's reset state must survive that thread's return.
        if clearedkflags and kwq.intr['count'] > 0: kwq.kflags |= KSYN_KWF_INITCLEARED
        self.wqrelease(kwq, 0, wqtype)
        return 0, updatebits

    # ----- condition variables -------------------------------------------------------------------------
    def update_cvkwq(self, kwq, mgen, ugen, rw_wc):
        sinit = (rw_wc & PTH_RWS_CV_CBIT) != 0
        if kwq.kflags & KSYN_KWF_ZEROEDOUT:
            kwq.lword, kwq.uword, kwq.sword = mgen, ugen, rw_wc; kwq.kflags &= ~KSYN_KWF_ZEROEDOUT
        else:
            if is_seqhigher(mgen, kwq.lword): kwq.lword = mgen
            if is_seqhigher(ugen, kwq.uword): kwq.uword = ugen
            if sinit and is_seqhigher(rw_wc, kwq.sword): kwq.sword = rw_wc
        if sinit and is_seqlower(kwq.cvkernelseq, rw_wc): kwq.cvkernelseq = rw_wc & PTHRW_COUNT_MASK

    def prepost_entry(self, kwq, state, lockseq):  # ksyn_prepost
        kwe = KWE(state, lockseq); kwe.count = 1
        self.queue_insert(kwq, KSYN_QUEUE_WRITE, kwe, lockseq, SEQFIT); kwq.fakecount += 1

    def handle_cvbroad(self, ckwq, upto):
        updatebits = 0; kq = ckwq.queues[KSYN_QUEUE_WRITE]; freed = 0
        for kwe in list(kq.items):
            if is_seqhigher(kwe.lockseq, upto): break
            if kwe.state == KWE_THREAD_INWAIT:
                self.signal(ckwq, KSYN_QUEUE_WRITE, kwe, PTH_RWL_MTX_WAIT); updatebits += PTHRW_INC
            elif kwe.state in (KWE_THREAD_BROADCAST, KWE_THREAD_PREPOST):
                self.queue_remove_item(ckwq, kq, kwe); ckwq.fakecount -= 1; freed += 1
            else: raise ValueError('psynch: unknown kwe state')
        if diff_genseq(ckwq.lword, ckwq.sword): self.prepost_entry(ckwq, KWE_THREAD_BROADCAST, upto)
        return updatebits

    def cvupdate_fixup(self, ckwq, updatebits):
        if ckwq.lword & PTHRW_COUNT_MASK == ckwq.sword & PTHRW_COUNT_MASK:
            if ckwq.inqueue:
                self.queue_free_items(ckwq, KSYN_QUEUE_WRITE, ckwq.lword, False)
                if ckwq.inqueue: raise ValueError('psynch: ksyn_cvupdate_fixup: L == S, but entries in queue beyond S')
            ckwq.lword = ckwq.uword = ckwq.sword = 0; ckwq.kflags |= KSYN_KWF_ZEROEDOUT
            updatebits |= PTH_RWS_CV_CBIT
        elif ckwq.inqueue and ckwq.fakecount == ckwq.inqueue: updatebits |= PTH_RWS_CV_PBIT
        return updatebits

    def cvsignal_one(self, ckwq, thread, uptoseq, signalseq, updatebits):
        """ksyn_cvsignal: returns (updatebits, broadcast)."""
        kq = ckwq.queues[KSYN_QUEUE_WRITE]; uptoseq &= PTHRW_COUNT_MASK; kwe = None
        if thread is not None:
            kwe = getattr(thread, 'psynch_kwe', None)
            if kwe is None or kwe.kwqqueue is not ckwq or is_seqhigher(kwe.lockseq, uptoseq): return updatebits, True
        else:
            kwe = self.queue_find_signalseq(ckwq, kq, uptoseq, signalseq)
        if kwe is not None:
            if kwe.state == KWE_THREAD_INWAIT:
                if is_seqlower(kwe.lockseq, signalseq): return updatebits, True
                self.signal(ckwq, KSYN_QUEUE_WRITE, kwe, PTH_RWL_MTX_WAIT); updatebits += PTHRW_INC
            elif kwe.state == KWE_THREAD_PREPOST: kwe.count += 1
            elif kwe.state == KWE_THREAD_BROADCAST: pass
            else: raise ValueError('psynch: unknown kwe state')
        else:
            self.prepost_entry(ckwq, KWE_THREAD_PREPOST, uptoseq)
        return updatebits, False

    def cvsignal(self, cv, cgen, cugen, csgen, flags, broadcast, threadport):
        uptoseq = cgen & PTHRW_COUNT_MASK; fromseq = ((cugen & PTHRW_COUNT_MASK) + PTHRW_INC) & M32
        if (threadport == 0 and is_seqhigher(fromseq, uptoseq)) or is_seqhigher(csgen, uptoseq): return EINVAL, 0
        thread = None
        if threadport:
            thread = self.kernel.threads.get(threadport)
            if thread is None or thread.state == 'exited': return ESRCH, 0
        error, kwq = self.wqfind(cv, cgen, cugen, csgen, flags, KSYN_WQTYPE_CVAR | KSYN_WQTYPE_INDROP)
        if error: return error, 0
        updatebits = 0
        self.update_cvkwq(kwq, cgen, cugen, csgen)
        if not broadcast and diff_genseq(kwq.lword, kwq.sword):
            updatebits, broadcast = self.cvsignal_one(kwq, thread, uptoseq, fromseq, updatebits)
        if broadcast: updatebits |= self.handle_cvbroad(kwq, uptoseq)
        kwq.sword = (kwq.sword + (updatebits & PTHRW_COUNT_MASK)) & M32
        updatebits = self.cvupdate_fixup(kwq, updatebits)
        self.wqrelease(kwq, 1, KSYN_WQTYPE_INDROP | KSYN_WQTYPE_CVAR)
        return 0, updatebits

    def cvwait(self, pc, cv, cvlsgen, cvugen, mutex, mugen, flags, sec, nsec):
        csgen = (cvlsgen >> 32) & M32; cgen = cvlsgen & M32
        ugen = (mugen >> 32) & M32; mgen = mugen & M32; lockseq = cgen & PTHRW_COUNT_MASK
        if is_seqhigher_eq(csgen, lockseq): return EINVAL, 0
        error, ckwq = self.wqfind(cv, cgen, cvugen, csgen, flags, KSYN_WQTYPE_CVAR | KSYN_WQTYPE_INWAIT)
        if error: return error, 0
        release = lambda: self.wqrelease(ckwq, 1, KSYN_WQTYPE_INWAIT | KSYN_WQTYPE_CVAR)
        if mutex:
            error, _ = self.mutexdrop(mutex, mgen, ugen, 0, flags)
            if error: release(); return error, 0
        self.update_cvkwq(ckwq, cgen, cvugen, csgen)
        kq = ckwq.queues[KSYN_QUEUE_WRITE]; updatebits = 0
        kwe = self.queue_find_cvpreposeq(kq, lockseq)
        if kwe is not None:
            error = 0
            if kwe.state == KWE_THREAD_PREPOST:
                if kwe.lockseq & PTHRW_COUNT_MASK == lockseq:
                    kwe.count -= 1
                    if kwe.count == 0: self.queue_remove_item(ckwq, kq, kwe); ckwq.fakecount -= 1
                else:
                    woke = self.handle_cvbroad(ckwq, kwe.lockseq)
                    if woke: raise ValueError(f'psynch_cvwait: convert pre-post to broadcast woke up {woke} threads')
            elif kwe.state == KWE_THREAD_BROADCAST: pass
            elif kwe.state == KWE_THREAD_INWAIT: error = EBUSY
            else: raise ValueError('psynch_cvwait: unexpected wait queue element type')
            if error == 0:
                updatebits |= PTHRW_INC; ckwq.sword = (ckwq.sword + PTHRW_INC) & M32
                updatebits = self.cvupdate_fixup(ckwq, updatebits)
            release(); return error, updatebits
        import time
        deadline = None
        if sec or nsec & 0x3fffffff:
            deadline = guest_time.monotonic_ns() + sec * 1000000000 + (nsec & 0x3fffffff)

        def resume(kwe, error):  # psynch_cvcontinue
            if error:
                retval = kwe.psynchretval
                if kwe.kwqqueue is not None: self.queue_remove_item(ckwq, ckwq.queues[KSYN_QUEUE_WRITE], kwe)
                if kwe.psynchretval & PTH_RWL_MTX_WAIT: error = 0  # granted while timing out: return normally
                else:
                    ckwq.sword = (ckwq.sword + PTHRW_INC) & M32
                    if ckwq.lword & PTHRW_COUNT_MASK == ckwq.sword & PTHRW_COUNT_MASK:
                        error |= ECVCLEARED
                        if ckwq.inqueue: self.queue_free_items(ckwq, KSYN_QUEUE_WRITE, ckwq.lword, True)
                        ckwq.lword = ckwq.uword = ckwq.sword = 0; ckwq.kflags |= KSYN_KWF_ZEROEDOUT
                    elif ckwq.inqueue and ckwq.fakecount == ckwq.inqueue: error |= ECVPREPOST
                if error: self.kernel.set_result(error, True)
                else: self.kernel.set_result(retval, False)
            else:
                value = PTHRW_INC | PTH_RWS_CV_CBIT if kwe.psynchretval & PTH_RWS_CV_MBIT else 0
                self.kernel.set_result(value, False)
            release()
        error = self.wait(ckwq, KSYN_QUEUE_WRITE, cgen, SEQFIT, deadline, resume, pc, 'psynch_cv')
        if error: release(); return error, 0
        return None

    def cvclrprepost(self, cv, cvgen, cvugen, cvsgen, prepocnt, preposeq, flags):
        mutex = flags & _PTHREAD_MTX_OPT_MUTEX
        wqtype = (KSYN_WQTYPE_MTX if mutex else KSYN_WQTYPE_CVAR) | KSYN_WQTYPE_INDROP
        error, kwq = self.wqfind(cv, cvgen, cvugen, 0 if mutex else cvsgen, flags, wqtype)
        if error: return error, 0
        if mutex:
            firstfit = flags & _PTHREAD_MTX_OPT_POLICY_MASK == _PTHREAD_MTX_OPT_POLICY_FIRSTFIT
            if firstfit and kwq.prepost['count'] and is_seqlower_eq(kwq.prepost['lseq'], cvgen): kwq.clear_prepost()
        else:
            self.queue_free_items(kwq, KSYN_QUEUE_WRITE, preposeq, False)
        self.wqrelease(kwq, 1, wqtype)
        return 0, 0
