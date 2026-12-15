"""Run-local guest time. Host guards must continue to import stdlib time.

The CPU worker is the only clock writer. Readers map its size-sealed memfd
read-only and use a sequence counter; no host clock is changed or patched.
"""
import json,mmap,os,struct,time as host
try:import fcntl
except ImportError:fcntl=None # Windows frame/timing clients use host-clock fallback.
from pathlib import Path

MAGIC=0x4d52444247434c31
WORDS=struct.Struct('<8Q')
_reader=None
_directory=None
_checked=False

def birth(pid):
    return int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19])

class ClockOwner:
    def __init__(self):
        if fcntl is None:raise OSError('Guest clock ownership requires Linux')
        self.fd=os.memfd_create('macrun-debugger-clock',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        os.ftruncate(self.fd,4096)
        fcntl.fcntl(self.fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
        self.page=mmap.mmap(self.fd,4096);self.sequence=0;self.paused=False;self.total=0
        self.at=0;self.wall=0;self.start=birth(os.getpid());self.publish()
    def publish(self):
        self.sequence+=2
        struct.pack_into('<Q',self.page,8,self.sequence-1)
        # Keep the sequence word odd until all other fields are committed.
        struct.pack_into('<Q',self.page,0,MAGIC)
        struct.pack_into('<6Q',self.page,16,int(self.paused),self.total,self.at,self.wall,os.getpid(),self.start)
        struct.pack_into('<Q',self.page,8,self.sequence)
    def pause(self):
        if not self.paused:
            self.at=host.monotonic_ns();self.wall=host.time_ns();self.paused=True;self.publish()
    def resume(self):
        if self.paused:
            self.total+=host.monotonic_ns()-self.at;self.paused=False;self.publish()
    def descriptor(self):return dict(pid=os.getpid(),start_ticks=self.start,fd=self.fd,abi=1,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    def close(self):self.page.close();os.close(self.fd)

class ClockReader:
    def __init__(self,descriptor):
        if fcntl is None:raise OSError('Guest clock attachment requires Linux')
        if descriptor.get('boot_id')!=Path('/proc/sys/kernel/random/boot_id').read_text().strip():raise RuntimeError('Debugger clock belongs to another boot')
        if descriptor.get('abi')!=1:raise RuntimeError('Unsupported debugger clock ABI')
        self.pid=descriptor['pid'];self.start=descriptor['start_ticks']
        if birth(self.pid)!=self.start:raise RuntimeError('Stale debugger clock owner')
        fd=os.open(f'/proc/{self.pid}/fd/{descriptor["fd"]}',os.O_RDONLY|os.O_CLOEXEC)
        try:
            seals=fcntl.fcntl(fd,fcntl.F_GET_SEALS)
            if os.fstat(fd).st_size!=4096 or seals & (fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK)!=(fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK):
                raise RuntimeError('Debugger clock must have a sealed size')
            self.page=mmap.mmap(fd,4096,access=mmap.ACCESS_READ)
        finally:os.close(fd)
        values=self.snapshot()
        if values[0]!=MAGIC or values[6:]!=(self.pid,self.start):raise RuntimeError('Invalid debugger clock page or identity')
    def alive(self):
        try:return birth(self.pid)==self.start
        except (FileNotFoundError,ProcessLookupError):return False
    def snapshot(self):
        for attempt in range(1000):
            seq=struct.unpack_from('<Q',self.page,8)[0]
            if not seq&1:
                values=WORDS.unpack_from(self.page)
                if seq==struct.unpack_from('<Q',self.page,8)[0] and seq==values[1]:return values
            if attempt%32==0:
                if not self.alive():raise RuntimeError('Debugger clock owner exited')
                host.sleep(.0001)
        raise RuntimeError('Debugger clock writer stalled')
    def _now(self,wall=False):
        while True:
            values=self.snapshot();_,seq,paused,total,at,stamp,_,_=values
            current=(stamp if wall else at) if paused else (host.time_ns() if wall else host.monotonic_ns())
            if seq==struct.unpack_from('<Q',self.page,8)[0]:return current-total
    def monotonic_ns(self):return self._now()
    def time_ns(self):return self._now(True)
    def wait(self):
        while self.snapshot()[2]:
            if not self.alive():raise RuntimeError('Debugger worker exited while paused')
            host.sleep(.01)
    def close(self):self.page.close()

# Every clock read asks whether this run has a shared clock. os.environ.get() encodes the name, and raises and catches a KeyError when it is
# unset, so compare the stored value itself first. Any change made through os.environ is still seen by the very next read.
_ENV_KEY=getattr(os.environ,'encodekey',str)('LUMENWING_SHARED_CPU_DIR')
_raw=None

def reader():
    global _reader,_directory,_checked,_raw
    values=getattr(os.environ,'_data',None);raw=values.get(_ENV_KEY) if values is not None else None
    if values is not None and raw==_raw and (_checked or not raw):return _reader
    _raw=None # a failed open below must be tried again by the next read
    directory=os.environ.get('LUMENWING_SHARED_CPU_DIR')
    if directory!=_directory:
        if _reader is not None:_reader.close()
        _directory=directory;_reader=None;_checked=False
    if not _checked and directory:
        descriptor=json.loads((Path(directory)/'ready.json').read_text()).get('debugger_clock')
        if descriptor is not None:_reader=ClockReader(descriptor)
        elif os.environ.get('LUMENWING_DEBUGGER')=='1':raise RuntimeError('This worker cannot freeze guest clocks')
        _checked=True
    _raw=raw
    return _reader

def monotonic_ns():
    clock=reader();return host.monotonic_ns() if clock is None else clock.monotonic_ns()
def monotonic():return monotonic_ns()/1e9
def time_ns():
    clock=reader();return host.time_ns() if clock is None else clock.time_ns()
def time():return time_ns()/1e9
def sleep(seconds):
    if seconds<0:return host.sleep(seconds)
    clock=reader()
    if clock is None:return host.sleep(seconds)
    end=monotonic()+seconds
    while True:
        clock.wait();remaining=end-monotonic()
        if remaining<=0:return
        host.sleep(min(.05,remaining))
# Mach time as an Apple silicon Mac reports it: a 24 MHz counter, mach_timebase_info 125/3. Real Apple code relies on this rate without
# asking: measured 2026-12-06, macOS 27.2's Swift concurrency runtime turns sleep deadlines into ticks at a fixed 125/3, so with 1-ns ticks
# every Task.sleep (and sourcekit-lsp's request timeouts built on it) ended at once. LUMENWING_NS_MACH_TICKS=1 restores the old 1/1 ticks.
NS_TICKS=os.environ.get('LUMENWING_NS_MACH_TICKS')=='1'
TIMEBASE=(1,1) if NS_TICKS else (125,3)
def ticks_from_ns(ns):return ns if NS_TICKS else ns*3//125
# A deadline in ticks becomes the first nanosecond at which the tick counter has reached it, so round up. Rounded down, a timer could be due
# while mach_absolute_time still read one tick less than its deadline.
def ns_from_ticks(ticks):return ticks if NS_TICKS else -(-ticks*125//3)
def mach_ticks():return ticks_from_ns(monotonic_ns())
def __getattr__(name):return getattr(host,name)
