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
    kernel.active_event=event
    first=guest_time.monotonic_ns()+POLL_NS
    kernel.block(pc,dict(on='select',nfds=nfds),min(first,deadline) if deadline is not None else first,poll)
