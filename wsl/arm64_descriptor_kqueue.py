"""Synchronous descriptor kevent: USER triggers and real pipe/socket/PTY readiness.

This queue belongs to the open descriptor entry, so dup aliases share it. It
does not schedule workqueue workers or turn an untriggered USER note into data.
"""
import select
import struct
import guest_clock as clock
from arm64_kqueue import guest_memory_fault

EVENT=struct.Struct('<QhHIqQ')
ADD,DELETE,ENABLE,DISABLE,ONESHOT,CLEAR,RECEIPT,DISPATCH=1,2,4,8,16,32,64,128
ERROR,EOF=0x4000,0x8000
TRIGGER,VALUE,CONTROL=0x1000000,0xffffff,0xc0000000
POLL_NS=10_000_000


def handled(kernel,number,args,pc,event):
    entry=kernel.files.get(args[0]&0xffffffff)
    if not entry or not entry.get('kqueue'):return False # Existing descriptor validation handles EBADF.
    count,wanted=args[2]&0xffffffff,args[4]&0xffffffff
    flags=0 if number==363 else args[5]&0xffffffff
    if flags:return False
    if count&0x80000000 or wanted&0x80000000:
        kernel.bsd_return(pc,event,0,22);return True
    if count>16384 or wanted>16384:raise ValueError('Descriptor kevent list exceeds budget')
    size=32 if number==363 else 48
    try:changes=[list(EVENT.unpack(bytes(kernel.read(args[1]+i*size,size))[:32])) for i in range(count)]
    except Exception as error:
        if not guest_memory_fault(error):raise
        kernel.bsd_return(pc,event,0,14);return True
    if any(c[1] not in (-10,-1,-2,-5) or c[2]&~0xff for c in changes):
        if entry.get('descriptor_events'):
            raise ValueError('Mixing unsupported changes with an active descriptor event queue is not implemented')
        return False
    if not changes and 'descriptor_events' not in entry:return False
    timeout=args[5] if number==363 else args[6]
    duration=None
    if wanted:
        if not kernel.writable_pointer(args[3],wanted*size):
            kernel.bsd_return(pc,event,0,14);return True
        if timeout:
            try:sec,nsec=struct.unpack('<qq',bytes(kernel.read(timeout,16)))
            except Exception as error:
                if not guest_memory_fault(error):raise
                kernel.bsd_return(pc,event,0,14);return True
            if sec<0 or not 0<=nsec<1_000_000_000:
                kernel.bsd_return(pc,event,0,22);return True
            duration=sec*1_000_000_000+nsec
    notes=entry.setdefault('descriptor_events',{})
    receipts=[]
    def pack(c):return EVENT.pack(*c)+bytes(size-32)
    for change in changes:
        ident,kind,fl,ff,data,udata=change;key=(ident,kind);note=notes.get(key);error=0
        if fl&DELETE:
            if note is None:error=2
            else:del notes[key]
        else:
            if note is None and not fl&ADD:error=2
            if kind==-5 and not error:
                channels=getattr(getattr(kernel,'process_support',None),'debug_targets',{})
                if ident not in channels:error=3
                elif ff&~0x86000000:raise ValueError('Unsupported debug task process notification')
            if kind in (-1,-2) and not error:
                from arm64_sockets import watchable
                watched=watchable(kernel,ident)
                if watched is None:error=9
                elif watched is False:raise ValueError('Descriptor kevent readiness on this file type is not implemented')
            if not error:
                if note is None:
                    note=dict(flags=fl&(ONESHOT|CLEAR|DISPATCH),fflags=ff&VALUE,data=data,udata=udata,
                              disabled=bool(fl&DISABLE),active=bool(kind==-10 and ff&TRIGGER))
                    notes[key]=note
                else:
                    if fl&ADD:
                        note['flags']=fl&(ONESHOT|CLEAR|DISPATCH)
                        note['disabled']=bool(fl&DISABLE)
                    control=ff&CONTROL
                    if control==0x40000000:note['fflags']&=ff&VALUE
                    elif control==0x80000000:note['fflags']|=ff&VALUE
                    elif control==0xc0000000:note['fflags']=ff&VALUE
                    note.update(data=data,udata=udata)
                    if kind==-10 and ff&TRIGGER:note['active']=True
                    if fl&DISABLE:note['disabled']=True
                    elif fl&ENABLE:note['disabled']=False
                if kind==-5 and fl&ADD:note.update(fflags=ff,channel=channels[ident])
                if kind in (-1,-2) and fl&ADD:
                    note.pop('edge',None)
                    note.pop('watched',None)
                    if fl&CLEAR:
                        # Track transitions even when the guest drains and refills
                        # the socket between two kevent calls. Each knote owns its
                        # monitor, so consuming a read edge preserves write edges.
                        edge=select.epoll()
                        mask=select.EPOLLIN if kind==-1 else select.EPOLLOUT
                        edge.register(watched['handle'].fileno(),mask|select.EPOLLET)
                        note.update(edge=edge,watched=watched)
        if error or fl&RECEIPT:
            if len(receipts)<wanted:
                copy=change[:];copy[2]|=ERROR;copy[4]=error;receipts.append(pack(copy))
            elif error:
                kernel.bsd_return(pc,event,0,error);return True
    event.update(descriptor=args[0]&0xffffffff,knotes=len(notes),
                 changes=[dict(ident=hex(c[0]),filter={-10:'USER',-1:'READ',-2:'WRITE',-5:'PROC'}[c[1]],flags=hex(c[2]),fflags=hex(c[3])) for c in changes])
    def collect():
        output=[]
        for key,note in list(notes.items()):
            if len(output)>=wanted:break
            if note['disabled']:continue
            ident,kind=key;ready=note['active'];data=note['data'];fl=note['flags'];ff=note['fflags']
            if kind==-5:
                import socket
                try:status=note['channel'].recv(13,socket.MSG_PEEK|socket.MSG_DONTWAIT)
                except BlockingIOError:continue
                if status[:1]==b'B':
                    from arm64_debug_task import attach
                    note['channel'].recv(13)
                    if attach(kernel,ident,status[1:]):raise ValueError('Guest breakpoint delivery failed')
                    continue
                if not status:raise ValueError('Guest debugger lost the suspended task before exit')
                if status[:1]!=b'X':continue
                data=struct.unpack('<I',status[1:])[0] if ff&0x04000000 else 0
                kernel.process_support.__dict__.setdefault('debug_status',{})[ident]=data
                ff&=0x84000000
                ready=True;fl|=EOF|ONESHOT
                note['flags']|=ONESHOT
            if kind in (-1,-2):
                from arm64_sockets import watchable,state
                watched=watchable(kernel,ident)
                if not watched or watched is not note.get('watched',watched):
                    del notes[key];continue # knote_fdclose: a closed watched descriptor loses its note.
                if 'edge' in note and not note['edge'].poll(0,1):continue
                ready,data,ended=state(watched,kind);ff=0
                if ended:fl|=EOF
            if not ready:continue
            output.append(pack([ident,kind,fl,ff,data,note['udata']]))
            if note['flags']&CLEAR:note['active']=False
            if note['flags']&DISPATCH:note['disabled']=True
            if note['flags']&ONESHOT:del notes[key]
        if output:kernel.machine.mem_write(args[3],b''.join(output))
        return len(output)
    if receipts:
        kernel.machine.mem_write(args[3],b''.join(receipts));kernel.bsd_return(pc,event,len(receipts),0);return True
    got=collect() if wanted else 0
    if got or not wanted or duration==0:
        kernel.bsd_return(pc,event,got,0);return True
    deadline=None if duration is None else clock.monotonic_ns()+duration
    def poll(thread):
        now=clock.monotonic_ns()
        if not any(other is entry for other in kernel.files.values()):return kernel.wake(thread,9,True)
        got=collect()
        if got or deadline is not None and now>=deadline:return kernel.wake(thread,got,False)
        if kernel.idle_budget_end is not None and now>kernel.idle_budget_end:
            raise ValueError('Run time budget ended while waiting on a descriptor kqueue')
        thread.deadline=min(now+POLL_NS,deadline) if deadline is not None else now+POLL_NS
    def sources():
        """What collect() would look at now. A CLEAR note's own epoll is ready only for an edge not yet taken."""
        from arm64_sockets import watchable,read_pollable
        readers=[];writers=[]
        for (ident,kind),note in notes.items():
            if note['disabled'] or kind==-10:continue
            if kind==-5:readers.append(note['channel'])
            elif 'edge' in note:readers.append(note['edge'])
            else:
                watched=watchable(kernel,ident)
                if watched and kind==-2:writers.append(watched['handle'])
                elif watched and read_pollable(watched):readers.append(watched['handle'])
        return readers,writers
    from arm64_ready_wait import Recheck
    now=clock.monotonic_ns();kernel.active_event=event
    kernel.block(pc,dict(on='descriptor kevent',fd=args[0]&0xffffffff),min(now+POLL_NS,deadline) if deadline is not None else now+POLL_NS,Recheck(poll,sources))
    return True
