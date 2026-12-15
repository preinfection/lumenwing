"""AF_UNIX sockets for a task of a process tree, each a real host AF_UNIX socket. First needed 2026-11-30: real launchd_sim's system logger socket,
without which its system domain never leaves bootstrap mode, so logd and notifyd never start.

A socket's path is a file of the guest's view: bound in the writable home, found by any task through its own view. No network family exists here
(EAFNOSUPPORT, as before). What is not handled stops by name. Constants and layouts: xnu sys/socket.h, sys/un.h, netinet, from memory, except where
a real caller is named."""
import guest_clock as guest_time
from arm64_host_wait import select_fds as _macrun_host_select
import errno,os,select,socket,struct,time

SOCKET_CALLS=frozenset((97,104,98,409,106,30,404,133,413,29,403,28,402,27,401,105,118,134,32,31,135))
SOL_SOCKET,SOL_LOCAL=0xffff,0
DARWIN={errno.EAGAIN:35,errno.EINPROGRESS:36,errno.EALREADY:37,errno.ENOTSOCK:38,errno.EDESTADDRREQ:39,errno.EMSGSIZE:40,errno.EPROTOTYPE:41,errno.ENOPROTOOPT:42,
        errno.EADDRINUSE:48,errno.EADDRNOTAVAIL:49,errno.ECONNRESET:54,errno.ENOBUFS:55,errno.EISCONN:56,errno.ENOTCONN:57,errno.ETIMEDOUT:60,errno.ECONNREFUSED:61,errno.EOPNOTSUPP:102}
def darwin(error):return DARWIN.get(error.errno,error.errno)


class SocketHandle:
    """What files[fd]['handle'] is for a socket. Close is the only file operation it has; reads and writes go through call()."""
    def __init__(self,sock):self.sock=sock;sock.setblocking(False)
    def fileno(self):return self.sock.fileno()
    def close(self):self.sock.close()
    def _not_a_file(self,*args):raise ValueError('A file operation on a socket is not implemented')
    read=write=seek=_not_a_file


def add(kernel,sock,kind):
    fd=kernel.lowest_descriptor()
    kernel.files[fd]=dict(path='socket',host=None,directory=False,position=0,handle=SocketHandle(sock),access=2,socket=True,kind=kind,nonblock=False,name=b'',peer=b'',listening=False)
    return fd


def sockaddr(path):return bytes((2+len(path)+1 if path else 16,1))+path+(b'\0' if path else bytes(14))
def read_path(kernel,address,length):
    raw=bytes(kernel.read(address,length))
    if len(raw)<2 or raw[1]!=1:return None
    return raw[2:].split(b'\0',1)[0].decode('utf8')


def put_address(kernel,pointer,length_pointer,path):
    if not pointer or not length_pointer:return 0
    room=struct.unpack('<I',bytes(kernel.read(length_pointer,4)))[0];data=sockaddr(path)
    if not kernel.writable_pointer(length_pointer,4) or not kernel.writable_pointer(pointer,min(room,len(data))):return 14
    kernel.machine.mem_write(pointer,data[:room]);kernel.machine.mem_write(length_pointer,struct.pack('<I',len(data)));return 0


class Directory:
    """A host path may be longer than a host sun_path: it is reached through its open folder."""
    def __init__(self,host):self.host=host
    def __enter__(self):
        self.fd=os.open(os.path.dirname(self.host),os.O_PATH|os.O_DIRECTORY);return f'/proc/self/fd/{self.fd}/{os.path.basename(self.host)}'
    def __exit__(self,*_):os.close(self.fd)


def wait(kernel,pc,event,fd,entry,attempt,writing=False):
    """Run attempt; where it would block, EAGAIN for a non-blocking socket, else park this guest thread until it does not."""
    def once():
        try:return attempt(),0
        except BlockingIOError:return None
        except OSError as error:return 0,darwin(error)
    got=once()
    if got is not None:return kernel.bsd_return(pc,event,*got)
    if entry['nonblock']:return kernel.bsd_return(pc,event,0,35)
    def poll(thread):
        got=once();now=guest_time.monotonic_ns()
        if got is not None:return kernel.wake(thread,got[1] or got[0],bool(got[1]))
        if kernel.idle_budget_end is not None and now>kernel.idle_budget_end:raise ValueError('Run time budget ended while waiting on a socket')
        thread.deadline=now+10_000_000
    from arm64_ready_wait import Recheck
    sources=lambda:([],[entry['handle']]) if writing else ([entry['handle']],[])
    kernel.active_event=event;kernel.block(pc,dict(on='socket',fd=fd),guest_time.monotonic_ns()+10_000_000,Recheck(poll,sources))


def vectors(kernel,pointer,count):
    if not 0<=count<=1024:raise OSError(errno.EMSGSIZE,'')
    return [struct.unpack('<QQ',bytes(kernel.read(pointer+16*i,16))) for i in range(count)]


def scatter(kernel,parts,data):
    for base,length in parts:
        piece=data[:length];data=data[length:]
        if piece:kernel.machine.mem_write(base,piece)


def call(support,number,args,pc,event):
    """Handle one call if it concerns a socket: True when it did."""
    from unicorn import UcError
    k=support.kernel;fd=args[0]&0xffffffff;entry=k.files.get(fd)
    mine=entry is not None and entry.get('socket')
    if number not in SOCKET_CALLS and not(mine and number in(3,396,4,397,121,412,92,406,339)):return False
    try:_call(support,k,number,args,pc,event,fd,entry,mine)
    except UcError:k.bsd_return(pc,event,0,14)
    except OSError as error:k.bsd_return(pc,event,0,darwin(error))
    except ValueError as error:
        if not str(error).startswith('Unmapped guest memory read'):raise
        k.bsd_return(pc,event,0,14)
    return True


def _call(support,k,number,args,pc,event,fd,entry,mine):
    done=lambda value,error=0:k.bsd_return(pc,event,value,error)
    if number in(97,135):
        domain,kind=args[0]&0xffffffff,args[1]&0xffffffff;event.update(domain=domain,type=kind)
        if domain!=1:
            if domain in(2,17,30,32):return done(0,47) # EAFNOSUPPORT: no packet, route or kernel-control family exists here
            raise ValueError(f'socket domain={domain} type={kind} is not implemented')
        if kind not in(1,2):return done(0,43 if kind>5 else 44) # EPROTONOSUPPORT, ESOCKTNOSUPPORT
        host=socket.SOCK_STREAM if kind==1 else socket.SOCK_DGRAM
        if number==97:return done(add(k,socket.socket(socket.AF_UNIX,host),kind))
        if not k.writable_pointer(args[3],8):return done(0,14)
        pair=[add(k,s,kind) for s in socket.socketpair(socket.AF_UNIX,host)]
        k.machine.mem_write(args[3],struct.pack('<2i',*pair));return done(0)
    if entry is None:return done(0,9)
    if not mine:return done(0,38) # ENOTSOCK
    sock=entry['handle'].sock
    if number in(92,406):
        command=args[1]&0xffffffff
        if command==3:return done(2|(4 if entry['nonblock'] else 0))
        if command==4:entry['nonblock']=bool(args[2]&4);return done(0)
        if command in(1,2):
            if command==1:return done(1 if fd in support.cloexec else 0)
            (support.cloexec.add if args[2]&1 else support.cloexec.discard)(fd);return done(0)
        if command in(0,67):
            target=max(3,args[2]&0xffffffff)
            while target in k.files:target+=1
            k.files[target]=entry
            if command==67:support.cloexec.add(target)
            return done(target)
        if command in(73,74):return done(0) # F_SETNOSIGPIPE, F_GETNOSIGPIPE: no signal is sent here either way
        raise ValueError(f'fcntl command {command} on a socket is not implemented')
    if number==339: # fstat64: struct stat64 { i32 dev, u16 mode at 4, ... }, all zero but S_IFSOCK; the other fields of a socket have no value here
        if not k.writable_pointer(args[1],144):return done(0,14)
        data=bytearray(144);struct.pack_into('<H',data,4,0o140666);k.machine.mem_write(args[1],bytes(data));return done(0)
    if number==104: # bind: the path must be new, in the writable home
        path=read_path(k,args[1],args[2]&0xffffffff);event['path']=path
        if path is None:return done(0,47)
        host=k.writable_host(path)
        if host is None:return done(0,30 if k.host_path(os.path.dirname(path)) else 2)
        if not os.path.isdir(os.path.dirname(host)):return done(0,2)
        with Directory(host) as short:sock.bind(short)
        entry['name']=path.encode();return done(0)
    if number in(98,409): # connect / connect_nocancel: identical socket operation
        path=read_path(k,args[1],args[2]&0xffffffff);event['path']=path
        if path is None:return done(0,47)
        host=k.host_path(path)
        if host is None:return done(0,2)
        with Directory(host) as short:sock.connect(short)
        entry['peer']=path.encode();return done(0)
    if number==106:sock.listen(max(1,min(args[1]&0xffffffff,128)));entry['listening']=True;return done(0)
    if number in(30,404):
        def accept():
            new,_=sock.accept();got=add(k,new,1);k.files[got]['name']=entry['name'];put_address(k,args[1],args[2],b'');return got
        return wait(k,pc,event,fd,entry,accept)
    if number in(133,413,4,397,121,412,28,402):
        host=None;flags=0
        if number in(121,412):parts=vectors(k,args[1],args[2]&0xffffffff)
        elif number in(28,402):
            name,namelen,vector,count,control,controllen,_=struct.unpack('<QI4xQi4xQIi',bytes(k.read(args[1],48)));flags=args[2]&0xffffffff
            if control and controllen:raise ValueError('sendmsg with control data is not implemented')
            parts=vectors(k,vector,count);host=(name,namelen) if name else None
        else:
            parts=[(args[1],args[2])]
            if number in(133,413):flags=args[3]&0xffffffff;host=(args[4],args[5]&0xffffffff) if args[4] else None
        if flags&~0x80080:raise ValueError(f'send flags {flags:#x} are not implemented') # MSG_DONTWAIT 0x80, MSG_NOSIGNAL 0x80000
        if sum(n for _,n in parts)>16*1024*1024:return done(0,40)
        data=b''.join(bytes(k.read(base,n)) for base,n in parts if n)
        if host:
            path=read_path(k,*host);event['path']=path;target=k.host_path(path) if path else None
            if target is None:return done(0,2)
        def send():
            if not host:return sock.send(data,socket.MSG_NOSIGNAL)
            with Directory(target) as short:return sock.sendto(data,socket.MSG_NOSIGNAL,short)
        return wait(k,pc,event,fd,dict(entry,nonblock=entry['nonblock'] or bool(flags&0x80)),send,writing=True)
    if number in(29,403,3,396,27,401):
        flags=0;address=length=0;message=0
        if number in(27,401):
            message=args[1];name,namelen,vector,count,control,controllen,_=struct.unpack('<QI4xQi4xQIi',bytes(k.read(message,48)));parts=vectors(k,vector,count);flags=args[2]&0xffffffff
        else:
            parts=[(args[1],args[2])]
            if number in(29,403):flags=args[3]&0xffffffff;address,length=args[4],args[5]
        if flags&~0x82:raise ValueError(f'receive flags {flags:#x} are not implemented') # MSG_PEEK 2, MSG_DONTWAIT 0x80
        for base,n in parts:
            if n and not k.writable_pointer(base,n):return done(0,14)
        size=min(sum(n for _,n in parts),16*1024*1024)
        def receive():
            if message:
                # Ancillary data (passed descriptors, credentials) is not modelled: recvmsg_into would drop it silently, so a message carrying any stops by name.
                data,ancillary,got,_=sock.recvmsg(size,256,socket.MSG_PEEK if flags&2 else 0)
                if ancillary:raise ValueError('recvmsg with control data is not implemented')
                scatter(k,parts,data);k.machine.mem_write(message+40,struct.pack('<Ii',0,0x10 if got&socket.MSG_TRUNC else 0));k.machine.mem_write(message+8,bytes(4))
                return len(data)
            data=sock.recv(size,socket.MSG_PEEK if flags&2 else 0);scatter(k,parts,data)
            if address:put_address(k,address,length,b'')
            return len(data)
        return wait(k,pc,event,fd,dict(entry,nonblock=entry['nonblock'] or bool(flags&0x80)),receive)
    if number==105:
        level,name=args[1]&0xffffffff,args[2]&0xffffffff;event.update(level=level,option=name)
        if level==SOL_SOCKET and name==0x1100: # SO_DEFUNCTOK, uipc_socket.c
            if args[4]<4:return done(0,22)
            value=struct.unpack('<i',bytes(k.read(args[3],4)))[0]
            if value==0 and os.geteuid()!=0:return done(0,1)
            # Eligibility is per socket; no background-defunct event has been
            # requested in this kernel. Retain the flag rather than silently
            # discard it or change the underlying socket's connection state.
            entry['defunct_ok']=bool(value)
            return done(0)
        if level==SOL_SOCKET and name in(0x1022,0x4,0x1001,0x1002,0x8,0x10,0x400,0x1005,0x1006):return done(0) # NOSIGPIPE, REUSEADDR, SNDBUF, RCVBUF, KEEPALIVE, DONTROUTE, TIMESTAMP, SNDTIMEO, RCVTIMEO: accepted, not applied to the host socket
        raise ValueError(f'setsockopt level {level:#x} option {name:#x} is not implemented')
    if number==118:
        level,name=args[1]&0xffffffff,args[2]&0xffffffff;event.update(level=level,option=name)
        if level==SOL_SOCKET and name==0x1100:
            size=struct.unpack('<I',bytes(k.read(args[4],4)))[0];amount=min(size,4)
            if not k.writable_pointer(args[4],4) or (amount and not k.writable_pointer(args[3],amount)):return done(0,14)
            if amount:k.machine.mem_write(args[3],struct.pack('<i',int(entry.get('defunct_ok',True)))[:amount])
            k.machine.mem_write(args[4],struct.pack('<I',amount));return done(0)
        if level==SOL_SOCKET and name==0x1008:value=entry['kind']
        elif level==SOL_SOCKET and name==0x1007:value=DARWIN.get(*2*(sock.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR),))
        elif level==SOL_SOCKET and name in(0x1001,0x1002):value=8192 if name==0x1002 else 8192 # net.local.stream.sendspace/recvspace defaults
        elif level==SOL_LOCAL and name in(2,3):value=struct.unpack('<3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[0] # LOCAL_PEERPID, LOCAL_PEEREPID: guest pids are host pids
        else:raise ValueError(f'getsockopt level {level:#x} option {name:#x} is not implemented')
        if not k.writable_pointer(args[4],4) or not k.writable_pointer(args[3],4):return done(0,14)
        k.machine.mem_write(args[3],struct.pack('<i',value));k.machine.mem_write(args[4],struct.pack('<I',4));return done(0)
    if number==134:sock.shutdown(args[1]&3);return done(0)
    if number in(32,31):
        if number==31:sock.getpeername()
        error=put_address(k,args[1],args[2],entry['name'] if number==32 else entry['peer']);return done(0,error)
    raise ValueError(f'socket call {number} is not implemented')


# ----- EVFILT_READ and EVFILT_WRITE, for sockets and host pipes ------------------------------------------------------
def watchable(kernel,fd):
    from arm64_mach import HostPipeEnd
    entry=kernel.files.get(fd)
    if entry is None:return None
    return entry if entry.get('socket') or isinstance(entry.get('handle'),HostPipeEnd) else False


def state(entry,kind):
    """(ready, data, at end) of one descriptor."""
    handle=entry['handle'];number=handle.fileno()
    if kind==-2:
        ready=bool(_macrun_host_select([],[number],[],0)[1]);return ready,8192 if ready else 0,False
    if not _macrun_host_select([number],[],[],0)[0]:return False,0,False
    if entry.get('listening'):return True,1,False # at least one connection waits; how many is not known to the host caller
    if entry.get('socket'):
        try:data=handle.sock.recv(65536,socket.MSG_PEEK|socket.MSG_DONTWAIT)
        except BlockingIOError:return False,0,False
        except OSError as error:
            if error.errno==errno.ENOTCONN:return False,0,False
            if error.errno==errno.EINVAL and entry['kind']==1:
                # Linux select also reports bound, unconnected UNIX streams as readable.
                # A shared host listener may have started listening via another descriptor.
                if handle.sock.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN):return True,1,False
                return False,0,False
            return True,0,True
        return True,len(data),not data and entry['kind']==1
    import array,fcntl,termios
    count=array.array('i',[0]);fcntl.ioctl(number,termios.FIONREAD,count);return True,count[0],count[0]==0


def poll(kernel):
    """Fire the READ/WRITE knotes whose descriptor became ready. At most once a millisecond while threads run."""
    queue=kernel.__dict__.get('kqueue')
    if queue is None or not queue.__dict__.get('file_notes'):return
    now=guest_time.monotonic()
    if now<kernel.__dict__.get('file_notes_next',0):return
    kernel.file_notes_next=now+.001;found=False
    for owner in [queue,*queue.workloops.values()]:
        for key,kn in list(owner.knotes.items()):
            if kn.filter not in(-1,-2):continue
            entry=watchable(kernel,kn.ident)
            if not entry:del owner.knotes[key];continue # knote_fdclose: a closed descriptor's knotes go with it
            found=True
            if kn.disabled or kn.active:continue
            if state(entry,kn.filter)[0]:
                kn.active=True
                if owner.workloop_id is None:kernel.kevent_wakeup(owner)
                else:kernel.workloop_wakeup(owner)
    queue.file_notes=found


def read_pollable(entry):
    if not entry.get('socket') or entry['kind']!=1 or entry['listening']:return True
    sock=entry['handle'].sock
    try:sock.getpeername()
    except OSError as error:
        if error.errno!=errno.ENOTCONN:raise
        return bool(sock.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN))
    return True


def descriptors(kernel):
    """Host descriptors an idle wait should also wake for."""
    queue=kernel.__dict__.get('kqueue');out=[]
    if queue is None or not queue.__dict__.get('file_notes'):return out
    for owner in [queue,*queue.workloops.values()]:
        for kn in owner.knotes.values():
            if kn.filter==-1 and not kn.disabled and not kn.active:
                entry=watchable(kernel,kn.ident)
                if entry and read_pollable(entry):out.append(entry['handle'].fileno())
    return out
