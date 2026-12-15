"""kqueue for the one task, starting with the workqueue kqueue that libdispatch registers with.

A port of the parts of xnu bsd/kern/kern_event.c that real 27.2 code has reached: kevent_qos with
KEVENT_FLAG_WORKQ (kevent_get_kqwq, kevent_internal, kevent_register) and the EVFILT_USER filter
(filt_userattach / filt_usertouch). Anything else, including delivering an active knote to a kevent
workqueue thread, other filters and file-descriptor kqueues, stops by name with the decoded change.
"""
import guest_clock as guest_time
import struct
import time

KEVENT_FLAG_IMMEDIATE, KEVENT_FLAG_ERROR_EVENTS, KEVENT_FLAG_STACK_DATA = 0x1, 0x2, 0x8
KEVENT_FLAG_WORKQ, KEVENT_FLAG_WORKLOOP, KEVENT_FLAG_PARKING = 0x20, 0x400, 0x800
KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST, KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST = 0x20000, 0x40000
KEVENT_FLAG_USER = (KEVENT_FLAG_IMMEDIATE | KEVENT_FLAG_ERROR_EVENTS | KEVENT_FLAG_STACK_DATA | KEVENT_FLAG_WORKQ |
                    KEVENT_FLAG_WORKLOOP | KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST | KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST)
KEVENT_ID_FLAG_USER = KEVENT_FLAG_WORKLOOP | KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST | KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST
EV_ADD, EV_DELETE, EV_ENABLE, EV_DISABLE, EV_ONESHOT, EV_CLEAR = 0x1, 0x2, 0x4, 0x8, 0x10, 0x20
EV_RECEIPT, EV_DISPATCH, EV_UDATA_SPECIFIC, EV_VANISHED, EV_ERROR = 0x40, 0x80, 0x100, 0x200, 0x4000
EV_DISPATCH2 = EV_DISPATCH | EV_UDATA_SPECIFIC
EVFILT_MACHPORT, EVFILT_USER, EVFILT_MEMORYSTATUS, EVFILT_WORKLOOP, EVFILT_SYSCOUNT = -8, -10, -14, -17, 18
EVFILT_TIMER = -7
EVFILT_PROC = -5
EVFILT_VNODE = -4
NOTE_EXIT, NOTE_EXITSTATUS = 0x80000000, 0x04000000 # xnu sys/event.h
NOTE_FORK, NOTE_EXEC = 0x40000000, 0x20000000
# xnu sys/event.h EVFILT_TIMER fflags.
NOTE_SECONDS, NOTE_USECONDS, NOTE_NSECONDS, NOTE_ABSOLUTE, NOTE_MACHTIME = 0x1, 0x2, 0x4, 0x8, 0x100
# A knote with this QoS is in kqworkq's manager bucket: only the event manager thread receives it.
PRIORITY_EVENT_MANAGER_FLAG = 0x02000000
NOTE_WL_THREAD_REQUEST, NOTE_WL_SYNC_WAIT, NOTE_WL_SYNC_WAKE, NOTE_WL_SYNC_IPC, NOTE_WL_COMMANDS_MASK = 0x1, 0x4, 0x8, 0x80000000, 0x8000000f
NOTE_WL_UPDATE_QOS, NOTE_WL_END_OWNERSHIP, NOTE_WL_DISCOVER_OWNER, NOTE_WL_IGNORE_ESTALE, NOTE_WL_UPDATES_MASK = 0x10, 0x20, 0x80, 0x100, 0x1f0
EV_EXTIDX_WL_ADDR, EV_EXTIDX_WL_MASK, EV_EXTIDX_WL_VALUE = 1, 2, 3
ERANGE, EALREADY, ESTALE, EOWNERDEAD, EEXIST, EXDEV = 34, 37, 70, 105, 17, 18
# xnu sys/event.h: EVFILT_MEMORYSTATUS_ALL_MASK and the macOS-only proc-limit state bits.
MEMORYSTATUS_ALL_MASK = 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x20 | 0xf0000000
NOTE_MEMORYSTATUS_PROC_LIMIT_WARN, NOTE_MEMORYSTATUS_PROC_LIMIT_CRITICAL = 0x10, 0x20
PROC_LIMIT_WARN_STATES, PROC_LIMIT_CRITICAL_STATES = 0x40 | 0x80, 0x100 | 0x200
ENOTSUP = 45
NOTE_TRIGGER, NOTE_FFCTRLMASK, NOTE_FFLAGSMASK = 0x01000000, 0xc0000000, 0x00ffffff
NOTE_FFNOP, NOTE_FFAND, NOTE_FFOR, NOTE_FFCOPY = 0, 0x40000000, 0x80000000, 0xc0000000
EINVAL, ENOENT, EINPROGRESS = 22, 2, 36
KEVENT_QOS = struct.Struct('<QhHIQIIq4Q')  # ident, filter, flags, qos, udata, fflags, xflags, data, ext[4]
FILTERS = {-1: 'READ', -2: 'WRITE', -3: 'AIO', -4: 'VNODE', -5: 'PROC', -6: 'SIGNAL', -7: 'TIMER', -8: 'MACHPORT',
           -9: 'FS', -10: 'USER', -12: 'VM', -13: 'SOCK', -14: 'MEMORYSTATUS', -15: 'EXCEPT', -17: 'WORKLOOP'}


def now_ns():
    return guest_time.monotonic_ns()


def guest_memory_fault(error):
    """Only an emulator memory-read failure is EFAULT, never a control exception.

    CacheBridge.read wraps UcError in ValueError with an explicit cause.
    Direct Bridge.read leaves that same UcError intact. Budget/guard errors,
    external cancellation and unrelated host failures must propagate.
    """
    from unicorn import UcError
    return isinstance(error,UcError) or (isinstance(error,ValueError) and isinstance(error.__cause__,UcError))


class Knote:
    def __init__(self, kev):
        self.ident, self.filter, self.flags, self.qos, self.udata, self.sfflags, self.xflags, self.sdata = kev[:8]
        self.ext = list(kev[8:]); self.disabled = False; self.active = False; self.queued = False

class _Knotes(dict):
    """Mach-port notifications visit matching notes, in original insertion order."""
    def __init__(self,owner=None,registry=None):
        super().__init__();self.ports={};self.order={};self.serial=0
        self.owner=owner;self.registry=registry  # registry: port name -> {queue: None} of queues with a knote on it (shared by the process's queues)
    def _remove_port(self,key,kn):
        if kn.filter==EVFILT_MACHPORT:
            entries=self.ports[kn.ident];entries.pop(key)
            if not entries:
                self.ports.pop(kn.ident)
                if self.registry is not None:
                    queues=self.registry.get(kn.ident)
                    if queues is not None:
                        queues.pop(self.owner,None)
                        if not queues:self.registry.pop(kn.ident)
    def __setitem__(self,key,kn):
        if key in self:self._remove_port(key,self[key])
        else:self.order[key]=self.serial;self.serial+=1
        super().__setitem__(key,kn)
        if kn.filter==EVFILT_MACHPORT:
            self.ports.setdefault(kn.ident,{})[key]=kn
            if self.registry is not None:self.registry.setdefault(kn.ident,{})[self.owner]=None
    def __delitem__(self,key):
        self._remove_port(key,self[key]);super().__delitem__(key);self.order.pop(key)
        self.owner.reap_released_workloop()
    def pop(self,key,*default):
        if key not in self:
            if default:return default[0]
            raise KeyError(key)
        value=self[key];del self[key];return value
    def clear(self):
        if self.registry is not None:
            for name in self.ports:
                queues=self.registry.get(name)
                if queues is not None:
                    queues.pop(self.owner,None)
                    if not queues:self.registry.pop(name)
        super().clear();self.ports.clear();self.order.clear()
        self.owner.reap_released_workloop()
    def for_port(self,name):
        entries=self.ports.get(name)
        if not entries:return ()
        if len(entries)==1:return list(entries.values())  # one watcher: registration order is trivially kept
        return [entries[key] for key in sorted(entries,key=self.order.__getitem__)]


class KQueue:
    """The process's workqueue kqueue (struct kqworkq): knotes keyed by (ident, filter), or with udata for EV_UDATA_SPECIFIC.
    Workloops (struct kqworkloop) are KQueue objects too, with a dynamic id, an owner and one servicer request."""
    def __init__(self, kernel, workloop_id=None, root=None):
        # root: the process's workqueue kqueue. Its port_queues index says which queues watch each Mach port, so a posted
        # message visits only those (in creation order: the kqueue first, then workloops) instead of every workloop.
        self.root = root if root is not None else self
        if root is None: self.port_queues = {}; self.created = 0
        self.root.created += 1; self.serial = self.root.created
        self.kernel = kernel; self.knotes = _Knotes(self, self.root.port_queues); self.workloop_id = workloop_id; self.workloops = {}
        self.owner = None; self.request_qos = 0; self.request_pending = False; self.servicer = None
        self.manager_pending = False; self.manager_servicer = None
        self.explicit_workloop_hold = False
        self.explicit_workloop_released = False

    def reap_released_workloop(self):
        """Drop a released creator reference only after the workloop's remaining users drain."""
        if (self.explicit_workloop_released and not self.knotes and self.owner is None
                and self.servicer is None and not self.request_pending
                and self.root.workloops.get(self.workloop_id) is self):
            del self.root.workloops[self.workloop_id]
            return True
        return False

    def workloop(self, ident, flags):
        """kqworkloop_get_or_create: (errno, workloop)."""
        found = self.workloops.get(ident)
        if found is not None and found.reap_released_workloop():found=None
        if found is not None and flags & KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST: return EEXIST, None
        if found is None:
            if flags & KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST: return ENOENT, None
            found = self.workloops[ident] = KQueue(self.kernel, ident, self.root)
        return 0, found

    def kevent_id(self, args, event):
        """kevent_id(id, changelist, nchanges, eventlist, nevents, data_out, data_available, flags): (retval, errno)."""
        ident, nevents, flags = args[0], args[4] & 0xffffffff, args[7] & 0xffffffff & KEVENT_FLAG_USER
        if flags & (KEVENT_FLAG_WORKQ | KEVENT_FLAG_WORKLOOP) != KEVENT_FLAG_WORKLOOP: return 0, EINVAL
        bound = getattr(self.kernel.current, 'workloop', None)
        if bound is not None and bound.workloop_id == ident:
            if flags & KEVENT_FLAG_DYNAMIC_KQ_MUST_NOT_EXIST: return 0, EEXIST
            target = bound
        elif not flags & KEVENT_FLAG_ERROR_EVENTS and nevents > 0: return 0, EXDEV  # kevent_args_requesting_events
        else:
            error, target = self.workloop(ident, flags)
            if error: return 0, error
        event.update(workloop=hex(ident))
        return target.process_changes(args[1], args[2] & 0xffffffff, args[3], nevents, event)

    def key(self, ident, kind, flags, udata):
        return (ident, kind, udata) if flags & EV_UDATA_SPECIFIC else (ident, kind)

    def kevent_qos(self, args, event):
        """kevent_qos(fd, changelist, nchanges, eventlist, nevents, data_out, data_available, flags): (retval, errno)."""
        changes, nchanges, events, nevents = args[1], args[2] & 0xffffffff, args[3], args[4] & 0xffffffff
        flags = args[7] & 0xffffffff & KEVENT_FLAG_USER
        if flags & KEVENT_ID_FLAG_USER: return 0, EINVAL
        if not flags & KEVENT_FLAG_WORKQ:
            raise ValueError(f'kevent_qos on file descriptor kqueue {args[0] & 0xffffffff} is not implemented (flags {flags:#x})')
        if not flags & KEVENT_FLAG_ERROR_EVENTS and nevents > 0: return 0, EINVAL  # kevent_get_kqwq: events only reach threads
        return self.process_changes(changes, nchanges, events, nevents, event)

    def process_changes(self, changes, nchanges, events, nevents, event):
        """kevent_internal's change loop: register each change; errors and receipts come back as events."""
        noutputs = 0; error = 0; out = events; decoded = []
        while nchanges > 0 and error == 0:
            if not self.readable(changes): return 0, 14  # EFAULT
            kev = list(KEVENT_QOS.unpack(bytes(self.kernel.read(changes, KEVENT_QOS.size)))); changes += KEVENT_QOS.size
            decoded.append(dict(ident=hex(kev[0]), filter=FILTERS.get(kev[1], kev[1]), flags=hex(kev[2]), fflags=hex(kev[5])))
            self.register(kev)
            if noutputs < nevents and kev[2] & (EV_ERROR | EV_RECEIPT):
                if not kev[2] & EV_ERROR: kev[2] |= EV_ERROR; kev[7] = 0
                self.kernel.machine.mem_write(out, KEVENT_QOS.pack(*kev)); out += KEVENT_QOS.size; noutputs += 1
            elif kev[2] & EV_ERROR:
                error = kev[7]
            nchanges -= 1
        event.update(changes=decoded)
        return noutputs, error

    def readable(self, address):
        try: self.kernel.read(address, KEVENT_QOS.size); return True
        except Exception as error:
            if not guest_memory_fault(error):raise
            return False

    @staticmethod
    def memorystatus_flags(new, previous):
        """macOS keeps one warn/critical notification per active/inactive limit: a fresh interest arms both states,
        and a continued interest keeps whichever states are still armed."""
        for limit, states in ((NOTE_MEMORYSTATUS_PROC_LIMIT_WARN, PROC_LIMIT_WARN_STATES),
                              (NOTE_MEMORYSTATUS_PROC_LIMIT_CRITICAL, PROC_LIMIT_CRITICAL_STATES)):
            if new & limit: new |= (previous & states) if previous & limit else states
        return new

    def machport_ready(self, name):
        """Whether a message is queued on the port or on a member of the port set (Codex's arm64_ipc queues)."""
        ready = getattr(self.kernel, '_ready', None)
        if ready is None or getattr(self.kernel, '_port', None) is None: return False
        self.kernel._port(name)
        return ready(name) is not None

    def child_exited(self,pid,status):
        """A watched child task ended: its knotes fire, here and on the workloops, as xnu's proc_knote does at exit."""
        for queue in [self,*self.workloops.values()]:
            for kn in list(queue.knotes.values()):
                if kn.filter!=EVFILT_PROC or kn.ident!=pid:continue
                kn.sdata=status;kn.active=True;kn.proc_events=getattr(kn,'proc_events',0)|NOTE_EXIT|NOTE_EXITSTATUS
                if kn.disabled:continue
                if queue.workloop_id is None:self.kernel.kevent_wakeup(queue)
                else:self.kernel.workloop_wakeup(queue)

    def child_event(self,pid,note):
        """A watched child forked or execed (NOTE_FORK, NOTE_EXEC): those of its knotes that asked fire, as proc_knote does."""
        for queue in [self,*self.workloops.values()]:
            for kn in list(queue.knotes.values()):
                if kn.filter!=EVFILT_PROC or kn.ident!=pid or not kn.sfflags&note:continue
                kn.proc_events=getattr(kn,'proc_events',0)|note;kn.active=True
                if kn.disabled:continue
                if queue.workloop_id is None:self.kernel.kevent_wakeup(queue)
                else:self.kernel.workloop_wakeup(queue)

    def machport_posted(self,name):
        watching=self.root.port_queues.get(name)
        if not watching:return  # no queue of the process has a knote on this port (the common case)
        queues=list(watching) if len(watching)==1 else sorted(watching,key=lambda q:q.serial)
        for queue in queues:
            if queue is not self and self.workloops.get(queue.workloop_id) is not queue:continue  # not one of this queue's
            for kn in queue.knotes.for_port(name):
                if kn.filter!=EVFILT_MACHPORT or kn.ident!=name or kn.disabled:continue
                kn.active=queue.machport_ready(name)
                if kn.active:
                    if queue.workloop_id is None:self.kernel.kevent_wakeup(queue)
                    else:self.kernel.workloop_wakeup(queue)

    def machport_event(self,kn):
        k=self.kernel;actual=k._ready(kn.ident)
        if actual is None:kn.active=False;return None
        flags=kn.flags;ext=list(kn.ext);ext[3]=0;data=0
        if kn.sfflags&2:
            address,capacity=ext[:2]
            if not capacity:
                # Dedicated real guest buffer supplies the filter data area;
                # its lifetime exceeds this upcall, so dispatch can consume it.
                # 512 buffers, used round and round: a worker is done with one when it comes back for more, at most 16 events at a time. One per message ran a
                # talkative iOS daemon out of memory (measured 2026-11-30: diagnosticd).
                capacity=65536;ring=k.__dict__.setdefault('machport_buffers',[[],0]);slot=ring[1]%512;ring[1]+=1
                if slot==len(ring[0]):
                    result,address=k.map_anonymous(0,capacity,1,0,3)
                    if result:raise ValueError('Mach-port event data-buffer allocation failed')
                    ring[0].append(address)
                address=ring[0][slot]
            options=kn.sfflags|0x100
            status,message,size,member=k._take(kn.ident,capacity,options)
            needed=k._size(message,options)[1]
            status=k._copyout(address,member,options,status,message,capacity)
            ext[0]=address;ext[1]=needed
            if status==0x10004004:data=member
            fflags=status
        else:data=actual;fflags=0 # the result, not the options asked for (0x8000): real libdispatch (0x1e6749784) takes only 0 or a receive error here
        kn.active=self.machport_ready(kn.ident)
        if flags&EV_DISPATCH:kn.disabled=True
        if flags&EV_ONESHOT:self.finish_oneshot(kn)
        k.record(dict(kind='kqueue',action='machport receive',port=hex(kn.ident),buffer=hex(ext[0]),bytes=ext[1],status=fflags))
        return KEVENT_QOS.pack(kn.ident,kn.filter,flags,kn.qos,kn.udata,fflags,kn.xflags,data,*ext)

    def machport_attach(self, kn):
        """filt_machportattach: (errno, active). Unknown names give ENOENT and special reply ports ENOTSUP; a port set
        or a receive right links the knote, which is active at once when a message is already queued."""
        name = kn.ident & 0xffffffff; port = self.kernel.ports.get(name)
        if port is None: return 2, False  # ENOENT
        if port.get('kind') == 'portset': pass
        elif port.get('receive'):
            if port.get('specialReply'): return ENOTSUP, False
        else:
            raise ValueError(f'EVFILT_MACHPORT on name {name:#x} without a receive right or port set is not implemented')
        kn.flags &= ~0x8000; kn.ext[3] = 0  # EV_EOF cleared, ext[3] reset
        return 0, self.machport_ready(name)

    # ----- EVFILT_WORKLOOP (filt_wlattach / filt_wltouch / filt_wlupdate) --------------------------------
    def workloop_register(self, kev, fail, soft=False):
        ident, flags, qos_priority, fflags = kev[0], kev[2], kev[3], kev[5]
        if self.workloop_id is None: return fail(ENOTSUP)  # not a workloop
        command = fflags & NOTE_WL_COMMANDS_MASK
        if command in (NOTE_WL_SYNC_WAIT, NOTE_WL_SYNC_WAKE):
            return self.workloop_sync_register(kev, fail)
        if command == NOTE_WL_SYNC_IPC: return self.workloop_sync_ipc_register(kev, fail, soft)
        if command != NOTE_WL_THREAD_REQUEST:
            raise ValueError(f'EVFILT_WORKLOOP command {command:#x} (flags {flags:#x}) is not implemented')
        key = (ident, EVFILT_WORKLOOP); kn = self.knotes.get(key)
        # EV_ADD|EV_DELETE on a workloop is a soft delete: nothing to delete is no error. From memory of xnu kevent_register, not read here. Measured asker: real libdispatch on returning from a workloop, in real iconservicesagent, and this was ENOENT.
        if kn is None and soft: return
        if kn is None and not flags & EV_ADD: return fail(ENOENT)
        if kn is not None and kn.sfflags & NOTE_WL_COMMANDS_MASK != NOTE_WL_THREAD_REQUEST: return fail(EINVAL)  # validate
        if flags & EV_DELETE:  # filt_wlallow_drop
            if fflags & (NOTE_WL_DISCOVER_OWNER | NOTE_WL_UPDATE_QOS): return fail(EINVAL)
            error = self.workloop_update(kev, 0)
            if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: return  # not dropped, and no error reported
            if error: return fail(error)
            del self.knotes[key]; self.request_qos = 0  # KQWL_UTQ_SET_QOS_INDEX with no thread request left
            return
        qos = self.kernel.priority_qos(qos_priority)
        if kn is None:  # filt_wlattach
            if ident != self.workloop_id: return fail(EINVAL)
            if qos == 0: return fail(ERANGE)
            if self.request_qos: return fail(EALREADY)
            error = self.workloop_update(kev, qos)
            if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: error = 0
            if error: return fail(error)
            kn = Knote(kev); kn.flags |= EV_CLEAR; kn.disabled = bool(flags & EV_DISABLE)
            self.knotes[key] = kn
        else:  # filt_wltouch
            if qos == 0 and fflags & NOTE_WL_UPDATE_QOS: return fail(ERANGE)
            error = self.workloop_update(kev, qos if fflags & NOTE_WL_UPDATE_QOS else 0)
            if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: error = 0
            if error: return fail(error)
            kn.sfflags = (kn.sfflags & ~NOTE_WL_UPDATES_MASK) | fflags; kn.ext = list(kev[8:]); kn.udata = kev[4]
            if flags & EV_DISABLE: kn.disabled = True
        if flags & EV_ENABLE: kn.disabled = False
        kn.active = True  # just attaching or touching a thread request fires it
        if not kn.disabled: self.kernel.workloop_wakeup(self)

    def workloop_sync_register(self, kev, fail):
        """XNU filt_wlattach/touch: a disabled sync knote is a wait gate, not an event."""
        ident, flags, fflags = kev[0], kev[2], kev[5]
        key = (ident, EVFILT_WORKLOOP); kn = self.knotes.get(key)
        command = fflags & NOTE_WL_COMMANDS_MASK
        if kn is None and not flags & EV_ADD: return fail(ENOENT)
        if fflags & NOTE_WL_UPDATE_QOS: return fail(EINVAL)
        if flags & EV_DELETE and fflags & NOTE_WL_DISCOVER_OWNER: return fail(EINVAL)
        if command == NOTE_WL_SYNC_WAIT and fflags & NOTE_WL_END_OWNERSHIP: return fail(EINVAL)
        if kn is None:
            if ident == self.workloop_id or not flags & EV_DISABLE or fflags & NOTE_WL_END_OWNERSHIP:
                return fail(EINVAL)
        elif not kn.sfflags & (NOTE_WL_SYNC_WAIT | NOTE_WL_SYNC_WAKE) or flags & EV_ENABLE and not flags & EV_DELETE:
            return fail(EINVAL)
        error = self.workloop_update(kev, 0)
        if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: return
        if error: return fail(error)
        if kn is None:
            kn = Knote(kev); kn.disabled = True; kn.waiter = None
            self.knotes[key] = kn
        else:
            kn.sfflags = (kn.sfflags & ~NOTE_WL_UPDATES_MASK) | fflags
            kn.ext = list(kev[8:]); kn.udata = kev[4]
        if flags & EV_DELETE or command == NOTE_WL_SYNC_WAKE:
            kn.sfflags |= NOTE_WL_SYNC_WAKE
            waiter = kn.waiter; kn.waiter = None
            pending = getattr(self.kernel, 'pending_kevent_wait', None)
            if pending is not None and pending[1] is kn:
                self.kernel.pending_kevent_wait = None
            elif waiter is not None:
                self.kernel.wake(waiter, 0, failed=False)
            if flags & EV_DELETE: del self.knotes[key]
        elif not kn.sfflags & NOTE_WL_SYNC_WAKE:
            if kn.waiter is not None and kn.waiter is not self.kernel.current:
                raise ValueError('multiple waiters on one workloop sync knote are not implemented')
            kn.waiter = self.kernel.current
            self.kernel.pending_kevent_wait = (self, kn)
        # Ending an owner can release a real, already-active thread request.
        if self.owner is None and any(k.active and not k.disabled for k in self.knotes.values()):
            self.kernel.workloop_wakeup(self)

    def workloop_sync_ipc_debounce(self, kev):
        """filt_wlupdate_sync_ipc's check of the dispatch word: errno, 0 when it still holds."""
        address, mask, expected = kev[8 + EV_EXTIDX_WL_ADDR], kev[8 + EV_EXTIDX_WL_MASK], kev[8 + EV_EXTIDX_WL_VALUE]
        if not address: return 0
        try: value = int.from_bytes(bytes(self.kernel.read(address, 8)), 'little')
        except Exception as error:
            if not guest_memory_fault(error):raise
            return 14  # EFAULT
        kev[8 + EV_EXTIDX_WL_VALUE] = value
        return ESTALE if value & mask != expected & mask else 0

    def workloop_sync_ipc_register(self, kev, fail, soft):
        """NOTE_WL_SYNC_IPC, xnu kern_event.c filt_wlattach, filt_wlvalidate_kev_flags, filt_wlupdate_sync_ipc. Real libdispatch's _dispatch_sync_ipc_handoff_begin and _end, around a synchronous message on port `ident`. In xnu it pushes the workloop's priority through that port's turnstile and never waits. This scheduler has no such push, so only the validation, the debounce and the knote remain. Measured asker: real iconservicesd's or its agent's real libdispatch."""
        ident, flags, fflags = kev[0], kev[2], kev[5]
        key = (ident, EVFILT_WORKLOOP); kn = self.knotes.get(key)
        if kn is None and soft: return  # kevent_register: EV_ADD|EV_DELETE on a workloop does not care about ENOENT.
        if kn is None and not flags & EV_ADD: return fail(ENOENT)
        if kn is None:
            if not flags & EV_DISABLE or fflags & (NOTE_WL_UPDATE_QOS | NOTE_WL_DISCOVER_OWNER): return fail(EINVAL)
            error = self.workloop_sync_ipc_debounce(kev)
            if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: return  # filt_wlattach: hidden, with no knote left.
            if error: return fail(error)
            kn = Knote(kev); kn.disabled = True; self.knotes[key] = kn
            return
        if not kn.sfflags & NOTE_WL_SYNC_IPC or flags & (EV_ENABLE | EV_DELETE) == EV_ENABLE: return fail(EINVAL)
        error = self.workloop_sync_ipc_debounce(kev)
        if error == ESTALE and fflags & NOTE_WL_IGNORE_ESTALE: error = 0
        if error: return fail(error)
        if flags & EV_DELETE: del self.knotes[key]

    def workloop_update(self, kev, qos):
        """filt_wlupdate: debounce against the dispatch queue word, ownership, and the request QoS. Returns errno."""
        address, mask, expected = kev[8 + EV_EXTIDX_WL_ADDR], kev[8 + EV_EXTIDX_WL_MASK], kev[8 + EV_EXTIDX_WL_VALUE]
        new_owner = self.owner
        if address:
            try: value = int.from_bytes(bytes(self.kernel.read(address, 8)), 'little')
            except Exception as error:
                if not guest_memory_fault(error):raise
                return 14  # EFAULT
            kev[8 + EV_EXTIDX_WL_VALUE] = value
            if value & mask != expected & mask: return ESTALE
            if kev[5] & NOTE_WL_DISCOVER_OWNER:
                name = value & 0xffffffff & ~0x3
                if name:
                    owner = self.kernel.threads.get(name | 3)
                    if owner is None or owner.state == 'exited': return EOWNERDEAD
                    new_owner = owner
        if kev[5] & NOTE_WL_END_OWNERSHIP and new_owner is self.kernel.current: new_owner = None
        if new_owner is not None and new_owner is self.servicer: new_owner = None  # the servicer itself is never the owner
        self.owner = new_owner
        if qos: self.request_qos = qos
        self.reap_released_workloop()
        return 0

    def timer_params(self, kev):
        """filt_timervalidate: (errno, deadline, period), both in host nanoseconds. NOTE_MACHTIME data is in guest mach ticks
        (guest_clock: 24 MHz), converted here. Continuous time equals absolute time because this machine never sleeps. Leeway may be zero."""
        fflags, data = kev[5], kev[7]
        units = fflags & (NOTE_SECONDS | NOTE_USECONDS | NOTE_NSECONDS | NOTE_MACHTIME)
        if units & (units - 1): return EINVAL, 0, 0
        if data < 0: return ERANGE, 0, 0
        if units == NOTE_MACHTIME: data = guest_time.ns_from_ticks(data)
        scale = {NOTE_SECONDS: 1000000000, NOTE_USECONDS: 1000, NOTE_NSECONDS: 1, NOTE_MACHTIME: 1, 0: 1000000}[units]
        now = guest_time.monotonic_ns()
        if fflags & NOTE_ABSOLUTE:  # calendar epoch, unless NOTE_MACHTIME says mach time; always one shot
            return 0, data if units == NOTE_MACHTIME else now + data * scale - guest_time.time_ns(), 0
        return 0, now + data * scale, max(data * scale, 1)

    def timer_set(self, kn, kev):
        """filt_timerattach / filt_timertouch: new parameters replace any pending fire. (errno, active)."""
        error, deadline, period = self.timer_params(kev)
        if error: return error, False
        kn.sfflags = kev[5]; kn.ext = list(kev[8:]); kn.deadline = deadline; kn.period = period; kn.sdata = 0
        if not kn.flags & EV_UDATA_SPECIFIC: kn.udata = kev[4]
        kn.flags |= EV_CLEAR
        if kev[5] & NOTE_ABSOLUTE: kn.flags |= EV_ONESHOT
        self.kernel.timers.knote_arm(self, kn)
        return 0, deadline <= now_ns()

    def finish_oneshot(self,kn):
        # XNU knote_process: ONESHOT + DISPATCH2 keeps a disabled tombstone
        # until explicit deletion or the final enabled EV_DELETE delivery.
        if kn.flags&EV_DISPATCH2==EV_DISPATCH2 and not getattr(kn,'deferdelete',False):
            kn.deferdelete=True;kn.disabled=True;kn.active=False;return
        for key,value in list(self.knotes.items()):
            if value is kn:del self.knotes[key]

    def workloop_events(self, manager=None):
        """kqworkloop_begin_processing + filt_wlprocess: the active knotes' events, consumed (EV_CLEAR).
        On the workqueue kqueue, manager chooses the manager bucket (True) or the others (False)."""
        events = []
        for kn in list(self.knotes.values()):
            if len(events)>=16: break # WQ_KEVENT_LIST_LEN, whatever the filter: more would run past libdispatch's list (measured: 23 Mach messages at once ended real iOS logd)
            if not kn.active or kn.disabled: continue
            if manager is not None and manager != bool(kn.qos & PRIORITY_EVENT_MANAGER_FLAG): continue
            if getattr(kn,'deferdelete',False):
                events.append(KEVENT_QOS.pack(kn.ident,kn.filter,EV_DISPATCH2|EV_ONESHOT|EV_DELETE,kn.qos,kn.udata,0,0,0,0,0,0,0))
                self.finish_oneshot(kn)
                if len(events)==16:break
                continue
            if kn.filter == EVFILT_TIMER:  # filt_timerprocess: fires so far in data, and the raw deadline stays hidden
                events.append(KEVENT_QOS.pack(kn.ident, kn.filter, kn.flags, kn.qos, kn.udata, 0, kn.xflags, kn.sdata or 1, 0, *kn.ext[1:]))
                kn.sdata = 0; kn.active = False
                if kn.flags & EV_DISPATCH: kn.disabled = True
                if kn.flags & EV_ONESHOT:
                    self.kernel.timers.knote_cancel(kn)
                    self.finish_oneshot(kn)
                if len(events) == 16: break  # WQ_KEVENT_LIST_LEN
                continue
            if kn.filter == EVFILT_WORKLOOP and self.owner is not None: continue  # stays active until ownership ends
            if kn.filter == EVFILT_MACHPORT:
                packed=self.machport_event(kn)
                if packed:events.append(packed)
                continue
            if kn.filter==EVFILT_USER:
                events.append(KEVENT_QOS.pack(kn.ident,kn.filter,kn.flags,kn.qos,kn.udata,kn.sfflags&NOTE_FFLAGSMASK,kn.xflags,kn.sdata,*kn.ext))
                if kn.flags&EV_CLEAR:kn.active=False
                if kn.flags&EV_DISPATCH:kn.disabled=True
                if kn.flags&EV_ONESHOT:self.finish_oneshot(kn)
                continue
            if kn.filter==EVFILT_PROC: # filt_proc: which watched events happened, and with NOTE_EXITSTATUS the wait status in data. A process ends once, so this is its only event.
                fired=getattr(kn,'proc_events',NOTE_EXIT|NOTE_EXITSTATUS)&kn.sfflags;kn.proc_events=0
                events.append(KEVENT_QOS.pack(kn.ident,kn.filter,kn.flags,kn.qos,kn.udata,fired,kn.xflags,kn.sdata,*kn.ext))
                kn.active=False
                if kn.flags&EV_DISPATCH:kn.disabled=True
                if kn.flags&EV_ONESHOT:self.finish_oneshot(kn)
                continue
            if kn.filter in (-1,-2):
                import arm64_sockets
                entry=arm64_sockets.watchable(self.kernel,kn.ident);ready,count,ended=arm64_sockets.state(entry,kn.filter) if entry else (False,0,False)
                kn.active=False # poll() makes it active again while the descriptor stays ready: level-triggered, as xnu's filt_soread
                if not ready:continue
                events.append(KEVENT_QOS.pack(kn.ident,kn.filter,kn.flags|(0x8000 if ended else 0),kn.qos,kn.udata,0,kn.xflags,count,*kn.ext))
                if kn.flags&EV_DISPATCH:kn.disabled=True
                if kn.flags&EV_ONESHOT:self.finish_oneshot(kn)
                if len(events)==16:break
                continue
            if kn.filter != EVFILT_WORKLOOP:
                raise ValueError(f'delivering EVFILT_{FILTERS.get(kn.filter, kn.filter)} events on a workloop is not implemented')
            events.append(KEVENT_QOS.pack(kn.ident, kn.filter, kn.flags, kn.qos, kn.udata, kn.sfflags, kn.xflags, kn.sdata, *kn.ext))
            if kn.flags & EV_CLEAR: kn.active = False
            if len(events) == 16: break  # WQ_KEVENT_LIST_LEN
        return events

    def register(self, kev):
        """kevent_register: errors are reported in the kevent itself (EV_ERROR, data = errno), as in xnu."""
        ident, kind, flags = kev[0], kev[1], kev[2]
        def fail(code): kev[2] |= EV_ERROR; kev[7] = code
        if not (kind < 0 and kind + EVFILT_SYSCOUNT >= 0): return fail(EINVAL)
        if flags & EV_VANISHED and flags & (EV_ADD | EV_DISPATCH2) != (EV_ADD | EV_DISPATCH2): return fail(EINVAL)
        soft = flags & (EV_ADD | EV_DELETE) == EV_ADD | EV_DELETE
        if flags & EV_DELETE: flags &= ~EV_ADD
        if flags & EV_DISABLE: flags &= ~EV_ENABLE
        kev[2] = flags
        if kind == EVFILT_WORKLOOP: return self.workloop_register(kev, fail, soft)
        process=self.kernel.__dict__.get('process_support')
        if kind==EVFILT_PROC and (process is None or kev[5]&~(NOTE_EXIT|NOTE_EXITSTATUS|NOTE_FORK|NOTE_EXEC)):
            raise ValueError(f'kqueue EVFILT_PROC (ident {ident:#x}, fflags {kev[5]:#x}) is not implemented beyond a child task and exit')
        if kind not in (EVFILT_USER, EVFILT_MEMORYSTATUS, EVFILT_MACHPORT, EVFILT_TIMER, EVFILT_PROC, -6, -9, EVFILT_VNODE, -1, -2):
            raise ValueError(f'kqueue filter EVFILT_{FILTERS.get(kind, kind)} (ident {ident:#x}, flags {flags:#x}) is not implemented')
        key = self.key(ident, kind, flags, kev[4]); kn = self.knotes.get(key)
        if kn is None and not flags & EV_ADD: return fail(ENOENT)
        if kn is None:
            kn = Knote(kev); kn.disabled = bool(flags & EV_DISABLE)
            if flags & EV_VANISHED: kev[2] &= ~EV_VANISHED; kn.flags &= ~EV_VANISHED; kn.reqvanish = True  # KN_REQVANISH
            if kind == EVFILT_USER: result = bool(kn.sfflags & NOTE_TRIGGER)  # filt_userattach
            elif kind == EVFILT_MACHPORT:
                error, result = self.machport_attach(kn)
                if error: return fail(error)
            elif kind == EVFILT_TIMER:
                error, result = self.timer_set(kn, kev)
                if error: return fail(error)
            elif kind==EVFILT_PROC: # filt_procattach. Only a child of this task is known here: ESRCH otherwise, as for a process that is gone.
                ended=process.child_exit_status(ident)
                if ended is False:return fail(3)
                if kn.sfflags&NOTE_EXITSTATUS and ident not in process.children:return fail(13) # EACCES: only a parent may ask for the status, which is not known here for others
                kn.sdata=ended or 0;result=ended is not None;kn.proc_events=NOTE_EXIT|NOTE_EXITSTATUS if result else 0
            elif kind in (-1,-2): # EVFILT_READ, EVFILT_WRITE, on a socket or a host pipe
                import arm64_sockets
                entry=arm64_sockets.watchable(self.kernel,ident)
                if entry is None:return fail(9)
                if entry is False:raise ValueError(f'kqueue filter EVFILT_{FILTERS[kind]} on a descriptor that is neither a socket nor a pipe is not implemented')
                (self.kernel.kqueue or self).file_notes=True;result=arm64_sockets.state(entry,kind)[0]
            elif kind==EVFILT_VNODE: # filt_vnodeattach: an open descriptor (EBADF otherwise), interest in sfflags. Measured asker 2026-11-29: real Xcode once
                # CoreSimulator reached its service. INFERENCE, kept honest: changes made on the host or by another emulated process are not watched here,
                # so the knote never fires; changes this process makes itself are not reported either.
                if ident not in getattr(self.kernel,'files',{}):return fail(9)
                kn.sdata=0;result=False
            elif kind==-9: # EVFILT_FS, filt_fsattach: interest in mounts. The view has one volume, nothing is mounted or unmounted, so it never fires.
                kn.flags|=EV_CLEAR;kn.sdata=0;result=False
            elif kind==-6: # filt_sigattach: interest only; no signal was posted.
                if not 1<=ident<32:return fail(EINVAL)
                kn.flags|=EV_CLEAR;kn.sdata=0;result=False
            else:  # filt_memorystatusattach + memorystatus_knote_register
                kn.flags |= EV_CLEAR; kn.sdata = 0
                if kn.sfflags & MEMORYSTATUS_ALL_MASK != kn.sfflags: return fail(ENOTSUP)  # knote_set_error: dropped
                kn.sfflags = self.memorystatus_flags(kn.sfflags, 0)
                result = False  # active only when the kernel posts pressure or limit events; this kernel posts none
            self.knotes[key] = kn
        elif flags & EV_DELETE:
            if not flags & EV_ENABLE and kn.flags & EV_DISPATCH2 == EV_DISPATCH2 and kn.disabled:
                kn.deferdelete=True;return fail(EINPROGRESS)
            if kind == EVFILT_TIMER: self.kernel.timers.knote_cancel(kn)
            del self.knotes[key]; return
        elif getattr(kn,'deferdelete',False):
            result=bool(flags&EV_ENABLE)
            if flags&EV_DISABLE:kn.disabled=True
        elif kind == EVFILT_TIMER:
            if flags & EV_DISABLE: kn.disabled = True
            error, result = self.timer_set(kn, kev)
            if error: return fail(error)
        elif kind == EVFILT_MACHPORT:  # filt_machporttouch: new receive options and buffer, then re-evaluate
            kn.sfflags = kev[5]; kn.ext = list(kev[8:])
            if not kn.flags & EV_UDATA_SPECIFIC: kn.udata = kev[4]
            if flags & EV_DISABLE: kn.disabled = True
            result = self.machport_ready(kn.ident)
        elif kind == EVFILT_VNODE:  # filt_vnodetouch: new interest; still nothing to report
            kn.sfflags = kev[5]
            if not kn.flags & EV_UDATA_SPECIFIC: kn.udata = kev[4]
            if flags & EV_DISABLE: kn.disabled = True
            result = False
        elif kind in (-1,-2):
            import arm64_sockets
            if flags&EV_DISABLE:kn.disabled=True
            entry=arm64_sockets.watchable(self.kernel,ident);result=bool(entry) and arm64_sockets.state(entry,kind)[0]
        elif kind in (-6,-9,EVFILT_PROC):
            if flags&EV_DISABLE:kn.disabled=True
            result=kn.active
        elif kind == EVFILT_MEMORYSTATUS:  # filt_memorystatustouch: new interest, keeping the one-shot limit states
            kn.sfflags = self.memorystatus_flags(kev[5] & MEMORYSTATUS_ALL_MASK, kn.sfflags)
            if not kn.flags & EV_UDATA_SPECIFIC: kn.udata = kev[4]
            if flags & EV_DISABLE: kn.disabled = True
            result = kn.active
        else:
            control, value = kev[5] & NOTE_FFCTRLMASK, kev[5] & NOTE_FFLAGSMASK  # filt_usertouch
            if control == NOTE_FFAND: kn.sfflags &= value
            elif control == NOTE_FFOR: kn.sfflags |= value
            elif control == NOTE_FFCOPY: kn.sfflags = value
            kn.sdata = kev[7]
            result = bool(kev[5] & NOTE_TRIGGER) or kn.active
            if not kn.flags & EV_UDATA_SPECIFIC: kn.udata = kev[4]
            if flags & EV_DISABLE: kn.disabled = True
        if flags & EV_ENABLE: kn.disabled = False
        kn.active = result
        if kn.active and not kn.disabled:
            if self.workloop_id is not None:
                self.kernel.workloop_wakeup(self);return
            self.kernel.kevent_wakeup(self)
