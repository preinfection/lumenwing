"""Darwin pseudo terminals backed by real, run-owned Linux PTY descriptors.

Darwin ioctl numbers/layouts come from the SDK's sys/ttycom.h and termios.h.
Only slaves allocated by this guest's master descriptors can be opened.
"""
import errno,fcntl,json,os,re,stat,struct,termios
from pathlib import Path
from arm64_mach import HostPipeEnd
from arm64_guest_processes import host_identity


def publish_master(fd,number):
    """Publish only a guest allocation, outside the guest filesystem."""
    registry=os.environ.get('LUMENWING_PROC_REGISTRY')
    if not registry:return
    folder=Path(registry)/'.guest-ptys'
    folder.mkdir(mode=0o700,exist_ok=True)
    pid=os.getpid()
    birth=host_identity(pid)
    if birth is None:return
    temp=folder/f'.{pid}-{fd}.tmp'
    temp.write_text(json.dumps([pid,birth,fd]))
    temp.replace(folder/str(number))


def remote_master(path):
    """Xcode can own the master while lldb-rpc-server opens its slave.

    Verify the allocating process and its still-open Linux PTY master.
    A stale mapping must never grant access to a recycled devpts index.
    """
    registry=os.environ.get('LUMENWING_PROC_REGISTRY')
    if not registry or not re.fullmatch(r'/dev/ttys[0-9]{3,9}',path):return None
    number=int(path[9:])
    if path!=f'/dev/ttys{number:03d}':return None
    record=Path(registry)/'.guest-ptys'/str(number)
    try:
        if record.is_symlink() or record.stat().st_size>512:return None
        pid,birth,fd=json.loads(record.read_text())
        if type(pid) is not int or type(fd) is not int or tuple(birth)!=host_identity(pid):return None
        fields=(Path('/proc')/str(pid)/'fdinfo'/str(fd)).read_text().splitlines()
        if f'tty-index:\t{number}' not in fields:return None
        return (pid,birth,fd)
    except (OSError,TypeError,ValueError):return None


class PTYEnd(HostPipeEnd):
    # The file adapter's internal seek is a no-op, as on HostPipeEnd. Guest
    # lseek/pread are rejected with ESPIPE before reaching this adapter.
    def read(self,size):
        try:return super().read(size)
        except OSError as error:
            if self.master and error.errno==errno.EIO:return b'' # Linux master hangup is Darwin EOF.
            raise


def open_path(kernel,path,flags,*,check=False):
    master=path=='/dev/ptmx'
    parent=next((e for e in kernel.files.values() if e and e.get('pty_master') and e.get('pty_slave')==path),None)
    remote=None
    if not master and parent is None:
        remote=remote_master(path)
        if remote is None:return None
    # O_NOCTTY is intentional: guest sessions must never acquire a host tty.
    # LLDB redirects stdout with O_CREAT|O_TRUNC. An existing character
    # device has no file length and neither flag should reach the host.
    if not master:flags&=~0x600
    if flags&~(3|4|0x20000|0x1000000|0x8000000):
        raise ValueError(f'PTY open flags {flags:#x} are not implemented')
    if flags&3==3:return 0,22
    if check:return 0,0
    host='/dev/ptmx' if master else (parent['pty_host_slave'] if parent else f'/dev/pts/{int(path[9:])}')
    try:
        fd=os.open(host,(flags&3)|os.O_NOCTTY|os.O_NONBLOCK|os.O_CLOEXEC)
        if remote is not None and remote_master(path)!=remote:
            os.close(fd);return 0,2
        handle=PTYEnd(fd,False)
        handle.master=master
        entry=dict(path=path,host=host,directory=False,position=0,handle=handle,
                   access=flags&3,writable=(flags&3)!=0,append=False,terminal=True,
                   nonblocking=bool(flags&4),cloexec=bool(flags&0x1000000),clofork=bool(flags&0x8000000))
        if master:
            try:
                number=struct.unpack('<I',fcntl.ioctl(fd,0x80045430,bytes(4)))[0] # Linux TIOCGPTN
                entry.update(pty_master=True,pty_slave=f'/dev/ttys{number:03d}',pty_host_slave=f'/dev/pts/{number}')
                publish_master(fd,number)
            except BaseException:handle.close();raise
        else:entry['pty_slave']=path
        descriptor=kernel.lowest_descriptor();kernel.files[descriptor]=entry
        return descriptor,0
    except OSError as error:return 0,kernel.DARWIN_ERRNO.get(error.errno,error.errno)


# Named bit mappings, rather than passing Darwin masks to Linux ioctls.
INPUT=((1,'IGNBRK'),(2,'BRKINT'),(4,'IGNPAR'),(8,'PARMRK'),(16,'INPCK'),(32,'ISTRIP'),
       (64,'INLCR'),(128,'IGNCR'),(256,'ICRNL'),(512,'IXON'),(1024,'IXOFF'),(2048,'IXANY'),(8192,'IMAXBEL'),(16384,'IUTF8'))
OUTPUT=((1,'OPOST'),(2,'ONLCR'),(16,'OCRNL'),(32,'ONOCR'),(64,'ONLRET'),(128,'OFILL'),(0x20000,'OFDEL'))
CONTROL=((0x400,'CSTOPB'),(0x800,'CREAD'),(0x1000,'PARENB'),(0x2000,'PARODD'),(0x4000,'HUPCL'),(0x8000,'CLOCAL'))
LOCAL=((1,'ECHOKE'),(2,'ECHOE'),(4,'ECHOK'),(8,'ECHO'),(16,'ECHONL'),(32,'ECHOPRT'),(64,'ECHOCTL'),
       (128,'ISIG'),(256,'ICANON'),(1024,'IEXTEN'),(2048,'EXTPROC'),(0x400000,'TOSTOP'),(0x800000,'FLUSHO'),(0x20000000,'PENDIN'),(0x80000000,'NOFLSH'))
CC=((0,'VEOF'),(1,'VEOL'),(2,'VEOL2'),(3,'VERASE'),(4,'VWERASE'),(5,'VKILL'),(6,'VREPRINT'),
    (8,'VINTR'),(9,'VQUIT'),(10,'VSUSP'),(12,'VSTART'),(13,'VSTOP'),(14,'VLNEXT'),(15,'VDISCARD'),(16,'VMIN'),(17,'VTIME'))
SPEEDS={n:getattr(termios,'B'+str(n)) for n in (0,50,75,110,134,150,200,300,600,1200,1800,2400,4800,9600,19200,38400,57600,115200,230400)}


def host_bit(name):
    # Linux UAPI bits omitted by some Python termios builds.
    return getattr(termios,name,{'IUTF8':0x4000,'EXTPROC':0x10000}.get(name,0))


def from_host(value,table):return sum(bit for bit,name in table if host_bit(name) and value&host_bit(name))


def to_host(value,table):
    known=sum(bit for bit,name in table if host_bit(name))
    if value&~known:raise ValueError(f'Unsupported Darwin terminal flags {value&~known:#x}')
    return sum(host_bit(name) for bit,name in table if value&bit)


def get_attributes(fd):
    a=termios.tcgetattr(fd);cc=bytearray(20)
    for index,name in CC:
        v=a[6][getattr(termios,name)];v=v if isinstance(v,int) else v[0]
        cc[index]=255 if v==0 and name not in ('VMIN','VTIME') else v
    control=from_host(a[2],CONTROL)|((a[2]&termios.CSIZE)//termios.CS6<<8)
    if a[2]&termios.CRTSCTS:control|=0x30000
    speeds={v:k for k,v in SPEEDS.items()}
    return struct.pack('<4Q20s4x2Q',from_host(a[0],INPUT),from_host(a[1],OUTPUT),control,from_host(a[3],LOCAL),cc,speeds[a[4]],speeds[a[5]])


def set_attributes(fd,data,when):
    i,o,c,l,cc,isp,osp=struct.unpack('<4Q20s4x2Q',data);a=termios.tcgetattr(fd)
    a[0]=to_host(i,INPUT);a[1]=to_host(o,OUTPUT);a[3]=to_host(l,LOCAL)
    if not c&1: # CIGNORE: only software settings are changed.
        if isp not in SPEEDS or osp not in SPEEDS:return 22
        a[2]=to_host(c&~0x30300,CONTROL)|((c&0x300)>>8)*termios.CS6
        if c&0x30000:
            if c&0x30000!=0x30000:raise ValueError('Asymmetric Darwin hardware flow control is not implemented')
            a[2]|=termios.CRTSCTS
        a[4],a[5]=SPEEDS[isp],SPEEDS[osp]
    for index,name in CC:a[6][getattr(termios,name)]=bytes([0 if cc[index]==255 and name not in ('VMIN','VTIME') else cc[index]])
    termios.tcsetattr(fd,when,a);return 0


def ioctl(kernel,descriptor,request,pointer):
    entry=kernel.files.get(descriptor)
    if request in (0x40047477,0x80047476): # TIOCGPGRP, TIOCSPGRP
        # Guest PTYs are opened with O_NOCTTY. A redirected LLDB console
        # has no foreground process group. Never query or change the
        # foreground group of the WSL terminal which hosts this run.
        if not entry and descriptor not in (0,1,2):return 9
        if request==0x40047477 and not kernel.writable_pointer(pointer,4):return 14
        if request==0x80047476:
            from unicorn import UcError
            try:kernel.read(pointer,4)
            except (ValueError,UcError):return 14
        return 25 # ENOTTY
    if request==0x4004667f: # Darwin FIONREAD: real queued bytes, for PTYs and host pipes.
        if not entry:return 25 if descriptor in (0,1,2) else 9
        handle=entry.get('handle')
        if not isinstance(handle,HostPipeEnd):return 25
        if not kernel.writable_pointer(pointer,4):return 14
        try:count=fcntl.ioctl(handle.fileno(),termios.FIONREAD,bytes(4))
        except OSError as error:return kernel.DARWIN_ERRNO.get(error.errno,error.errno)
        kernel.machine.mem_write(pointer,count);return 0
    if not entry or not entry.get('terminal'):
        if request in (0x20007454,0x20007452,0x40807453,0x80487414,0x80487415,0x80487416,0x80087467):
            return 25 if entry or descriptor in (0,1,2) else 9
        return None
    fd=entry['handle'].fileno();size=(request>>16)&0x1fff
    if request&0x40000000 and size and not kernel.writable_pointer(pointer,size):return 14
    data=None
    if request&0x80000000 and size:
        from unicorn import UcError
        try:data=bytes(kernel.read(pointer,size))
        except (ValueError,UcError):return 14
    try:
        if request in (0x20007454,0x20007452,0x40807453):
            if not entry.get('pty_master'):return 25
            if request==0x20007452:fcntl.ioctl(fd,0x40045431,struct.pack('<i',0)) # Linux TIOCSPTLCK
            elif request==0x20007454:
                # Linux devpts assigns ownership/permissions at allocation.
                info=os.stat(entry['pty_host_slave'])
                if info.st_uid!=os.getuid() or not stat.S_ISCHR(info.st_mode):return 1
            else:kernel.machine.mem_write(pointer,entry['pty_slave'].encode().ljust(128,b'\0'))
        elif request==0x40487413:kernel.machine.mem_write(pointer,get_attributes(fd))
        elif request in (0x80487414,0x80487415,0x80487416):return set_attributes(fd,data,(termios.TCSANOW,termios.TCSADRAIN,termios.TCSAFLUSH)[request-0x80487414])
        elif request==0x40087468:kernel.machine.mem_write(pointer,fcntl.ioctl(fd,termios.TIOCGWINSZ,bytes(8)))
        elif request==0x80087467:fcntl.ioctl(fd,termios.TIOCSWINSZ,data)
        elif request==0x4004667a:kernel.machine.mem_write(pointer,struct.pack('<i',3)) # FIODTYPE D_TTY (sys/conf.h)
        else:raise ValueError(f'PTY ioctl {request:#x} is not implemented')
        return 0
    except (OSError,termios.error) as error:
        number=getattr(error,'errno',None) or error.args[0]
        return kernel.DARWIN_ERRNO.get(number,number)
