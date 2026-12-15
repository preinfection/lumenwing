"""Darwin select/select_nocancel over actual guest files, pipes and sockets."""
import guest_clock as guest_time
from arm64_host_wait import select_fds as _macrun_host_select
import select,struct,time
from unicorn import UcError

POLL_NS=5_000_000

def call(kernel,args,pc,event):
    from arm64_mach import GuestPipeEnd,HostPipeEnd,CapturedStream
    nfds=struct.unpack('<i',struct.pack('<I',args[0]&0xffffffff))[0]
    if nfds<0:return kernel.bsd_return(pc,event,0,22)
    if nfds>65536:raise ValueError(f'select bitmap exceeds the descriptor budget: {nfds}')
    size=((nfds+31)//32)*4;sets=[]
    try:
        for pointer in args[1:4]:
            if pointer and size and not kernel.writable_pointer(pointer,size):return kernel.bsd_return(pc,event,0,14)
            bits=int.from_bytes(kernel.read(pointer,size),'little') if pointer and size else 0
            sets.append([fd for fd in range(nfds) if bits>>fd&1])
        timeout=None
        if args[4]:
            seconds,microseconds=struct.unpack('<qi4x',bytes(kernel.read(args[4],16)))
            if seconds<0 or not 0<=microseconds<1_000_000:return kernel.bsd_return(pc,event,0,22)
            timeout=seconds*1_000_000_000+microseconds*1000
    except (ValueError,UcError):return kernel.bsd_return(pc,event,0,14)
    deadline=guest_time.monotonic_ns()+timeout if timeout is not None else None
    event.update(nfds=nfds,timeoutNs=timeout,requestedDescriptors=sets)

    def readiness():
        ready=[[],[],[]]
        for kind,fds in enumerate(sets):
            for fd in fds:
                entry=kernel.files.get(fd)
                if entry is None:return None,9
                handle=entry.get('handle')
                if entry.get('socket') or isinstance(handle,HostPipeEnd):
                    host=handle.fd if isinstance(handle,HostPipeEnd) else handle.fileno()
                    lists=[[],[],[]];lists[kind]=[host]
                    try:available=bool(_macrun_host_select(*lists,0)[kind])
                    except (OSError,ValueError):return None,9
                elif isinstance(handle,GuestPipeEnd):
                    pipe=handle.pipe
                    available=(bool(pipe.data) or not pipe.writers) if kind==0 else (len(pipe.data)<pipe.LIMIT or not pipe.readers) if kind==1 else False
                elif isinstance(handle,CapturedStream):
                    if kind==0:raise ValueError('select read on a captured output stream is not implemented')
                    available=kind==1 and len(handle.stream)<4*1024*1024
                elif entry.get('kqueue') or entry.get('eventonly'):
                    raise ValueError(f'select on this non-data descriptor is not implemented: {fd}')
                else:
                    # Vnode select reports regular files and directories ready,
                    # including EOF; a later read determines its byte count.
                    available=kind!=2
                if available:ready[kind].append(fd)
        return ready,0

    def finish(ready):
        for pointer,fds in zip(args[1:4],ready):
            if pointer and size:
                if not kernel.writable_pointer(pointer,size):return 0,14
        for pointer,fds in zip(args[1:4],ready):
            if pointer and size:kernel.machine.mem_write(pointer,sum(1<<fd for fd in fds).to_bytes(size,'little'))
        return sum(map(len,ready)),0

    ready,error=readiness()
    if error:return kernel.bsd_return(pc,event,0,error)
    if any(ready) or timeout==0:
        value,error=finish(ready);return kernel.bsd_return(pc,event,value,error)
    def poll(thread):
        ready,error=readiness();now=guest_time.monotonic_ns()
        if error or any(ready) or deadline is not None and now>=deadline:
            value=0
            if not error:value,error=finish(ready)
            event.update(returnValue=error or value)
            kernel.wake(thread,error or value,bool(error));return
        thread.deadline=min(now+POLL_NS,deadline) if deadline is not None else now+POLL_NS
    def sources():
        found=[[],[]]
        for kind in (0,1):
            for fd in sets[kind]:
                entry=kernel.files.get(fd) or {};handle=entry.get('handle')
                if entry.get('socket') or isinstance(handle,HostPipeEnd):found[kind].append(handle)
        return found
    from arm64_ready_wait import Recheck
    kernel.active_event=event
    first=guest_time.monotonic_ns()+POLL_NS
    kernel.block(pc,dict(on='select',nfds=nfds),min(first,deadline) if deadline is not None else first,Recheck(poll,sources))


# ----- poll / poll_nocancel (230 / 417) ------------------------------------------------------------------------------
# Darwin sys/poll.h bits. xnu implements poll over kevent (bsd/kern/sys_generic.c poll_callback): readable sets the requested
# POLLIN|POLLRDNORM; EOF sets POLLHUP and then any requested read bit (POLLIN|POLLRDNORM|POLLPRI|POLLRDBAND); writable sets the
# requested POLLOUT|POLLWRNORM|POLLWRBAND unless hung up; a descriptor that is not open is POLLNVAL; fd < 0 is skipped.
POLLIN,POLLPRI,POLLOUT,POLLRDNORM,POLLRDBAND,POLLWRBAND,POLLHUP,POLLNVAL=0x1,0x2,0x4,0x40,0x80,0x100,0x10,0x20
READ_BITS=POLLIN|POLLRDNORM;EOF_READ_BITS=POLLIN|POLLRDNORM|POLLPRI|POLLRDBAND;WRITE_BITS=POLLOUT|POLLWRBAND


def descriptor_state(kernel,fd):
    """(readable, writable, hung up) of one guest descriptor, now; None if it is not open."""
    from arm64_mach import GuestPipeEnd,HostPipeEnd,CapturedStream
    entry=kernel.files.get(fd)
    if entry is None:
        if fd in (1,2):return False,True,False # the captured output streams have no entry here
        return None
    handle=entry.get('handle')
    if entry.get('socket') or isinstance(handle,HostPipeEnd):
        poller=select.poll();poller.register(handle.fileno(),select.POLLIN|select.POLLOUT)
        bits=dict(poller.poll(0)).get(handle.fileno(),0)
        hup=bool(bits&(select.POLLHUP|select.POLLERR))
        if isinstance(handle,HostPipeEnd) and handle.writer:return False,bool(bits&select.POLLOUT) and not hup,hup
        return bool(bits&select.POLLIN) or hup,bool(bits&select.POLLOUT) and not hup,hup
    if isinstance(handle,GuestPipeEnd):
        pipe=handle.pipe
        if handle.writer:hup=not pipe.readers;return False,not hup and len(pipe.data)<pipe.LIMIT,hup
        hup=not pipe.writers;return bool(pipe.data) or hup,False,hup
    if isinstance(handle,CapturedStream):return False,len(handle.stream)<4*1024*1024,False
    if entry.get('kqueue') or entry.get('eventonly'):raise ValueError(f'poll on this non-data descriptor is not implemented: {fd}')
    return True,True,False # a vnode is always ready (xnu filt_vnread reports regular files ready); a read finds the bytes


def poll_call(kernel,args,pc,event):
    """poll(fds, nfds, timeout ms): an array of struct pollfd {int fd; short events; short revents}."""
    pointer,nfds=args[0],args[1]&0xffffffff;timeout=struct.unpack('<i',struct.pack('<I',args[2]&0xffffffff))[0]
    if nfds>kernel.descriptor_limit():return kernel.bsd_return(pc,event,0,22) # EINVAL past RLIMIT_NOFILE, as xnu poll_nocancel
    size=nfds*8
    try:
        if size and not kernel.writable_pointer(pointer,size):return kernel.bsd_return(pc,event,0,14)
        raw=bytes(kernel.read(pointer,size)) if size else b''
    except (ValueError,UcError):return kernel.bsd_return(pc,event,0,14)
    entries=[struct.unpack_from('<ihh',raw,8*i)[:2] for i in range(nfds)]
    deadline=None if timeout<0 else guest_time.monotonic_ns()+timeout*1_000_000
    event.update(nfds=nfds,timeoutMs=timeout,requested=[[fd,hex(events)] for fd,events in entries])

    def results():
        out=[]
        for fd,events in entries:
            if fd<0:out.append(0);continue
            state=descriptor_state(kernel,fd)
            if state is None:out.append(POLLNVAL);continue
            readable,writable,hup=state;events&=0xffff;revents=0
            if hup:revents|=POLLHUP|(events&EOF_READ_BITS)
            elif readable:revents|=events&READ_BITS
            if writable and not hup:revents|=events&(WRITE_BITS|POLLOUT)
            out.append(revents)
        return out

    def finish(out):
        data=bytearray(raw)
        for i,revents in enumerate(out):struct.pack_into('<h',data,8*i+6,struct.unpack('<h',struct.pack('<H',revents))[0])
        if size:kernel.machine.mem_write(pointer,bytes(data))
        return sum(1 for revents in out if revents)

    out=results()
    if any(out) or timeout==0:
        value=finish(out);event.update(returnValue=value);return kernel.bsd_return(pc,event,value,0)
    def wait(thread):
        out=results();now=guest_time.monotonic_ns()
        if any(out) or deadline is not None and now>=deadline:
            value=finish(out);event.update(returnValue=value);kernel.wake(thread,value,False);return
        thread.deadline=min(now+POLL_NS,deadline) if deadline is not None else now+POLL_NS
    def sources():
        from arm64_mach import HostPipeEnd
        readers=[];writers=[]
        for fd,events in entries:
            entry=(kernel.files.get(fd) if fd>=0 else None) or {};handle=entry.get('handle')
            if not entry.get('socket') and not isinstance(handle,HostPipeEnd):continue
            if events&EOF_READ_BITS:readers.append(handle)
            if events&(WRITE_BITS|POLLOUT):writers.append(handle)
        return readers,writers
    from arm64_ready_wait import Recheck
    kernel.active_event=event
    first=guest_time.monotonic_ns()+POLL_NS
    kernel.block(pc,dict(on='poll',nfds=nfds),min(first,deadline) if deadline is not None else first,Recheck(wait,sources))
