"""Bounded Mach VM for the emulator's one virtual task, not host Mach IPC."""
import guest_clock as guest_time
from arm64_host_wait import select_fds as _macrun_host_select
import bisect,struct,os,stat,time
from pathlib import Path
from unicorn import UC_HOOK_MEM_READ,UC_HOOK_MEM_UNMAPPED,UcError,arm64_const as regs
_XREG=tuple(getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(29))+(regs.UC_ARM64_REG_X29,regs.UC_ARM64_REG_X30)  # register ids, looked up once
from arm64_reg_batch import read_x  # X0..Xn in one uc_reg_read_batch call

def _region_slice(regions,start,end_inclusive):
    lo=bisect.bisect_right(regions,(start,1<<64,8))-1
    if lo<0 or regions[lo][1]<start:lo+=1
    hi=lo
    while hi<len(regions) and regions[hi][0]<=end_inclusive:hi+=1
    return lo,hi

def cache_mem_regions(machine):
    """Unicorn rebuilds its whole region list through ctypes on every mem_regions call, and real Xcode holds thousands of regions and makes many calls.
    Keep a sorted copy, updated in O(log R) across mem_map, mem_map_ptr, mem_unmap and mem_protect, and re-synced from Unicorn on any failed call."""
    fresh=machine.mem_regions;cached=[None]
    stats=dict(freshRebuilds=0,incrementalUpdates=0,queries=0)
    def regions():
        stats['queries']+=1
        if cached[0] is None:
            stats['freshRebuilds']+=1
            cached[0]=sorted(fresh())
        return cached[0]
    def wrap_map(call):
        def mapped(address,size,perms=7,*rest,**kwargs):
            try:result=call(address,size,perms,*rest,**kwargs)
            except BaseException:cached[0]=None;raise
            items=cached[0]
            if items is not None:
                stats['incrementalUpdates']+=1
                bisect.insort(items,(int(address),int(address)+int(size)-1,int(perms)))
            return result
        return mapped
    def wrap_map_ptr(call):
        def mapped_ptr(address,size,perms,ptr,*rest,**kwargs):
            try:result=call(address,size,perms,ptr,*rest,**kwargs)
            except BaseException:cached[0]=None;raise
            items=cached[0]
            if items is not None:
                stats['incrementalUpdates']+=1
                bisect.insort(items,(int(address),int(address)+int(size)-1,int(perms)))
            return result
        return mapped_ptr
    def wrap_unmap(call):
        def unmapped(address,size,*rest,**kwargs):
            try:result=call(address,size,*rest,**kwargs)
            except BaseException:cached[0]=None;raise
            items=cached[0]
            if items is not None and size:
                stats['incrementalUpdates']+=1
                addr=int(address);end=addr+int(size)-1;lo,hi=_region_slice(items,addr,end);kept=[]
                if lo<hi:
                    if items[lo][0]<addr:kept.append((items[lo][0],addr-1,items[lo][2]))
                    if items[hi-1][1]>end:kept.append((end+1,items[hi-1][1],items[hi-1][2]))
                items[lo:hi]=kept
            return result
        return unmapped
    def wrap_protect(call):
        def protected(address,size,perms=7,*rest,**kwargs):
            try:result=call(address,size,perms,*rest,**kwargs)
            except BaseException:cached[0]=None;raise
            items=cached[0]
            if items is not None and size:
                stats['incrementalUpdates']+=1
                addr=int(address);end=addr+int(size)-1;prot=int(perms);lo,hi=_region_slice(items,addr,end);pieces=[]
                for first,last,old in items[lo:hi]:
                    if first<addr:pieces.append((first,addr-1,old))
                    pieces.append((max(first,addr),min(last,end),prot))
                    if last>end:pieces.append((end+1,last,old))
                items[lo:hi]=pieces
            return result
        return protected
    def changing(call):
        def changed(*args,**kwargs):
            cached[0]=None
            try:return call(*args,**kwargs)
            finally:cached[0]=None
        return changed
    machine.mem_regions=regions;machine.fresh_mem_regions=fresh;machine._region_cache_stats=stats
    machine.mem_map=wrap_map(machine.mem_map)
    machine.mem_map_ptr=wrap_map_ptr(machine.mem_map_ptr)
    if hasattr(machine,'mem_map_private_file'):machine.mem_map_private_file=wrap_map_ptr(machine.mem_map_private_file)
    machine.mem_unmap=wrap_unmap(machine.mem_unmap)
    machine.mem_protect=wrap_protect(machine.mem_protect)
    if hasattr(machine,'mmio_map'):machine.mmio_map=changing(machine.mmio_map)

class AllocationMap(dict):
    """Disjoint guest kernel allocations {base: span} with a sorted base index for O(log A) range queries."""
    def __init__(self,*args,**kwargs):
        super().__init__();self.bases=[]
        if args or kwargs:self.update(*args,**kwargs)
    def __setitem__(self,base,span):
        if base not in self:bisect.insort(self.bases,base)
        super().__setitem__(base,span)
    def __delitem__(self,base):
        super().__delitem__(base)
        index=bisect.bisect_left(self.bases,base)
        if index<len(self.bases) and self.bases[index]==base:self.bases.pop(index)
    def pop(self,base,*default):
        if base in self:
            value=super().pop(base)
            index=bisect.bisect_left(self.bases,base)
            if index<len(self.bases) and self.bases[index]==base:self.bases.pop(index)
            return value
        if default:return default[0]
        raise KeyError(base)
    def setdefault(self,base,default=None):
        if base in self:return self[base]
        self[base]=default;return default
    def clear(self):
        super().clear();self.bases.clear()
    def update(self,*args,**kwargs):
        for base,span in dict(*args,**kwargs).items():self[base]=span
    def containing(self,address):
        index=bisect.bisect_right(self.bases,address)-1
        if index<0:return None
        base=self.bases[index];span=self[base]
        return (base,span) if address<base+span else None
    def overlapping(self,start,end):
        if start>=end or not self.bases:return
        index=bisect.bisect_right(self.bases,start)-1
        if index<0 or self.bases[index]+self[self.bases[index]]<=start:index+=1
        bases=self.bases
        while index<len(bases) and bases[index]<end:
            base=bases[index];yield base,self[base];index+=1
class GuestPipe:
    """One pipe inside this guest's kernel, for threads of this task only: it does not cross to a child process, and a child's task cannot use it. Reads take what is there; the last writer gone means end of file.
    A read on an empty pipe with a writer still open would wait, which is not implemented: it stops by name, so nothing is answered for it. So does a write with no reader."""
    LIMIT=65536 # xnu's pipe grows to 64 KiB. A full pipe would wait too, so it also stops by name.
    def __init__(self):
        self.data=bytearray();self.writers=1;self.readers=1
    def end(self,writer):return GuestPipeEnd(self,writer)
def followed_links_exceed(path,limit):
    """Whether resolving this host path follows more than limit symbolic links, counted as a kernel's lookup does (each link, nested ones too)."""
    import stat as _stat
    pending=[part for part in reversed(path.split('/')) if part];current='/';count=0
    while pending:
        name=pending.pop()
        if name=='.':continue
        if name=='..':current=os.path.dirname(current) or '/';continue
        following=os.path.join(current,name)
        try:mode=os.lstat(following).st_mode
        except OSError:return False # a missing part is the caller's ENOENT, not a loop
        if not _stat.S_ISLNK(mode):current=following;continue
        count+=1
        if count>limit:return True
        target=os.readlink(following)
        if target.startswith('/'):current='/'
        pending.extend(part for part in reversed(target.split('/')) if part)
    return False

class GuestPipeEnd:
    def __init__(self,pipe,writer):
        self.pipe=pipe;self.writer=writer;self.closed=False
    def seek(self,position):return position # A pipe has no position: real read and write calls keep none.
    def read(self,size):
        pipe=self.pipe
        if not size:return b''
        if not pipe.data and pipe.writers:raise ValueError('read on an empty pipe with a writer still open would wait, which is not implemented')
        taken=bytes(pipe.data[:size]);del pipe.data[:size]
        return taken
    def write(self,data):
        pipe=self.pipe
        if not pipe.readers:raise ValueError('write on a pipe with no reader would raise SIGPIPE, which is not implemented')
        if len(pipe.data)+len(data)>pipe.LIMIT:raise ValueError('write to a full pipe would wait, which is not implemented')
        pipe.data.extend(data)
        return len(data)
    def close(self):
        if self.closed:return
        self.closed=True
        if self.writer:self.pipe.writers-=1
        else:self.pipe.readers-=1

class CapturedStream:
    """A descriptor duplicated from captured stream 1 or 2: writes go to that stream's captured bytes, as the two share one open file. Measured asker: real NSTask, which dups a child's standard streams."""
    def __init__(self,stream):self.stream=stream
    def seek(self,position):return position
    def read(self,size):raise ValueError('read from a captured output stream is not implemented')
    def write(self,data):
        if len(self.stream)+len(data)>4*1024*1024:raise ValueError('Probe output exceeds budget')
        self.stream.extend(bytes(data));return len(data)
    def close(self):pass

class HostEventHandle:
    """A real O_PATH descriptor for an event-only vnode, including a symlink."""
    def __init__(self,fd):self.fd=fd;self.closed=False
    def fileno(self):return self.fd
    def close(self):
        if not self.closed:os.close(self.fd);self.closed=True
    def read(self,*args):raise OSError(9,'Event-only descriptor has no data access')
    write=seek=read

class HostPipeEnd:
    """One end of a real host pipe, used when child tasks are on, so a forked child holds the same pipe and EOF comes when the last writer anywhere closes. ProcessSupport parks a guest read that would wait; a write waits here, briefly, for another process to drain the pipe."""
    WRITE_WAIT=10
    def __init__(self,fd,writer):
        self.fd=fd;self.writer=writer;self.closed=False
        os.set_blocking(fd,False)
    def seek(self,position):return position
    def fileno(self):return self.fd # For EVFILT_READ/WRITE (arm64_sockets.state) and fstat; measured need 2026-12-05: libdispatch read sources on xcodebuild's service pipes.
    def read(self,size):return os.read(self.fd,size) if size else b''
    def write(self,data):
        import select
        view=memoryview(bytes(data));end=guest_time.monotonic()+self.WRITE_WAIT
        while view:
            try:view=view[os.write(self.fd,view):]
            except BlockingIOError:
                if guest_time.monotonic()>end:raise ValueError('write to a full pipe that no other process drained is not implemented')
                _macrun_host_select([],[self.fd],[],0.05)
            except BrokenPipeError:raise ValueError('write on a pipe with no reader would raise SIGPIPE, which is not implemented')
        return len(data)
    def close(self):
        if not self.closed:self.closed=True;os.close(self.fd)

_BUILDS={} # build manifest path -> its ProductBuildVersion
class HostRegion:
    """Host memory behind one guest mapping, released as the guest unmaps it."""
    def __init__(self,span,noreserve):
        import ctypes,mmap
        self.region=mmap.mmap(-1,span,flags=mmap.MAP_PRIVATE|mmap.MAP_ANONYMOUS|(0x4000 if noreserve else 0)) # 0x4000: Linux MAP_NORESERVE
        self.anchor=ctypes.c_char.from_buffer(self.region);self.address=ctypes.addressof(self.anchor);self.live=span;self.shared={}
        self.shared_fd=None
    def write(self,offset,data):
        self.region[offset:offset+len(data)]=data
    def ensure_shared_fd(self):
        """Preserve every alias's host address while making its pages shareable."""
        if self.shared_fd is not None:return self.shared_fd
        import ctypes,fcntl,mmap
        span=len(self.region)
        if span>64*1024*1024:raise ValueError('Shared memory backing exceeds64MiB bound')
        fd=os.memfd_create('macrun-memory',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        try:
            os.ftruncate(fd,span)
            contents=memoryview(self.region);written=0
            try:
                while written<span:
                    count=os.pwrite(fd,contents[written:],written)
                    if count<=0:raise OSError('Short shared-memory initialization')
                    written+=count
            finally:contents.release()
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SEAL)
            libc=ctypes.CDLL(None,use_errno=True);libc.mmap.restype=ctypes.c_void_p
            libc.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
            placed=libc.mmap(self.address,span,mmap.PROT_READ|mmap.PROT_WRITE,mmap.MAP_SHARED|0x10,fd,0) # Linux MAP_FIXED, as in the file-backed mmap path.
            if placed!=self.address:raise OSError(ctypes.get_errno(),'Shared-memory remap failed')
            self.shared_fd=fd;return fd
        except BaseException:
            os.close(fd);raise
    @classmethod
    def from_shared_fd(cls,fd,span):
        import ctypes,mmap,stat
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size!=span or not 0<span<=64*1024*1024 or span%cls.PAGE:
            raise ValueError('Invalid shared-memory backing descriptor')
        owned=os.dup(fd)
        try:region=mmap.mmap(owned,span,flags=mmap.MAP_SHARED,prot=mmap.PROT_READ|mmap.PROT_WRITE)
        except BaseException:os.close(owned);raise
        result=cls.__new__(cls);result.region=region;result.anchor=ctypes.c_char.from_buffer(region)
        result.address=ctypes.addressof(result.anchor);result.live=span;result.shared={};result.shared_fd=owned
        return result
    def __del__(self):
        fd=getattr(self,'shared_fd',None)
        if fd is not None:os.close(fd);self.shared_fd=None
    PAGE=16384
    def retain(self,offset,size):
        """One more guest mapping now shows these pages (a shared mach_vm_remap)."""
        for page in range(offset,offset+size,self.PAGE):self.shared[page]=self.shared.get(page,0)+1
    def release(self,offset,size):
        import mmap
        if self.shared:
            # Pages another mapping still shows stay as they are; only what nobody shows any more is freed.
            for page in range(offset,offset+size,self.PAGE):
                if self.shared.get(page):
                    self.shared[page]-=1
                    if not self.shared[page]:del self.shared[page]
                else:self.free(page,self.PAGE)
            return
        self.free(offset,size)
    def free(self,offset,size):
        import mmap
        self.live-=size
        if self.live:
            if self.shared_fd is None:self.region.madvise(mmap.MADV_DONTNEED,offset,size)
            return
        del self.anchor;self.region.close()
        if self.shared_fd is not None:os.close(self.shared_fd);self.shared_fd=None
    def zero(self,offset,size):
        """Anonymous host pages read back as zero after this, and their memory is returned."""
        import mmap
        if self.shared_fd is None:self.region.madvise(mmap.MADV_DONTNEED,offset,size)
        else:
            import ctypes
            ctypes.memset(self.address+offset,0,size)
if os.environ.get('LUMENWING_SHARED_MEMORY_PROVIDERS')=='1':
    from shared_host_region import provider_class
    HostRegion=provider_class(HostRegion)

class MachVM:
    _default_nofile_limit = (256, (1 << 63) - 1)
    _max_files_per_process = 122880
    MAXPROC,MAXPROCPERUID=8000,5333 # kern.maxproc, kern.maxprocperuid; also RLIMIT_NPROC's hard and soft limits
    PAGE=16384
    SELF=0x1003
    THREAD=0x1103
    HOST=0x1203
    TIME_TRAPS=frozenset((0xfffffffd,0xfffffffc)) # w16=-3 absolute, -4 continuous.
    SYSCTL_ABSENT=frozenset(('vfs.generic.apfs.rosp','hw.target','kern.osvariant_status','hw.ephemeral_storage','hw.willshutdown','hw.cpufrequency','hw.cpufrequency_max','hw.cpufrequency_min')) # cpufrequency and _max and _min: absent on real Apple Silicon Macs, from memory; the first two asked by real AppleSystemInfo, r70. willshutdown: xnu registers it from IOPMrootDomain (Darling xnu iokit/Kernel/IOPMrootDomain.cpp:1220); this kernel has no power management. HIServices 0x192755198 treats failure like 0.
    # Identity, signals, memory, kernel queries, and the read-only file calls handled by file_call.
    BSD_SYSCALLS=frozenset((93,407,230,417,117,53,184,78,430,431,12,37,147,60,284,268,269,270,216,322,165,501,502,522,523,41,195,3,5,6,10,20,24,25,33,34,35,39,43,46,47,48,54,58,73,74,75,92,97,116,128,136,137,153,169,170,194,197,199,202,220,221,228,229,234,235,236,237,238,239,240,241,242,245,249,266,277,282,283,286,292,327,336,338,339,340,341,342,343,344,345,346,366,381,396,398,399,406,414,441,442,443,444,461,462,463,464,465,466,467,468,470,472,475,483,484,485,486,487,500,494,517,524,15,95,124,131,138,139,154,201,408,415,142,16,123,218,42,217,427))
    BSD_SYSCALLS=BSD_SYSCALLS|{545,57,474,267,479,89,90,488,440,446,451,96,65,405,409,323,520,100,310} # 100 getpriority, 310 getsid: real swift-frontend (2026-12-05)
    BSD_SYSCALLS=BSD_SYSCALLS|{274} # sysctlbyname: the iOS runtime's real notifyd (2026-12-07)
    BSD_SYSCALLS=BSD_SYSCALLS|{83,86} # setitimer, getitimer: real git's progress meter (2026-12-12), arm64_signals
    BSD_SYSCALLS=BSD_SYSCALLS|{9} # link: NSDocument's main.swift -> main~.swift save backup
    BSD_SYSCALLS=BSD_SYSCALLS|{151,26} # getpgid, guest debugger attach
    BSD_SYSCALLS=BSD_SYSCALLS|{49} # getlogin, lldb-rpc-server
    BSD_SYSCALLS=BSD_SYSCALLS|{81} # getpgrp: macOS /bin/sh (bash) under LLDB's shell-expanding run alias (2026-12-12)
    BSD_SYSCALLS=BSD_SYSCALLS|{333} # __pthread_canceled: pthread_setcancelstate in real git's run-command (2026-12-12)
    # XNU publishes this test control only in development or debug builds.
    SYSCTL_ABSENT = SYSCTL_ABSENT | {'kern.memorystatus_vm_pressure_send'}
    # File coordination is available without a dataless namespace materializer. This
    # filesystem view has no dataless files or resolver upcall channel to register.
    SYSCTL_ABSENT = SYSCTL_ABSENT | {'vfs.nspace.resolver'}
    # This stand-in has no AMFI kernel policy or developer-mode state.
    SYSCTL_ABSENT=SYSCTL_ABSENT|{'security.mac.amfi.developer_mode_status','hw.jetsam_properties_product_type','kern.max_task_pmem',
                              'vm.task_no_footprint_for_debug','kern.monotonicclock_usecs','kern.exclaves_status','kern.roots_installed',
                              'kern.memorystatus_vm_pressure_level'}
    # XNU entropy_sysctl.c exports measurements from its interrupt-sample
    # collector and health tests (osfmk/prng/entropy.c). This runtime uses
    # host OS randomness and has no such collector or counters. Report their
    # absence, not fabricated success/failure counts. Security's
    # SecCoreAnalyticsSendKernEntropyAnalytics skips unavailable telemetry.
    SYSCTL_ABSENT=SYSCTL_ABSENT|{
        'kern.entropy.health.startup_done',
        *(f'kern.entropy.health.{test}.{field}'
          for test in ('adaptive_proportion_test','repetition_count_test')
          for field in ('failure_count','max_observation_count','reset_count')),
        *(f'kern.entropy.filter.{field}_sample_count' for field in ('accepted','rejected','total')),
    }
    COMMPAGE=0xfffffc000
    # Only defined fields are served; any other read is an explicit failure, so an
    # unknown kernel field can never be mistaken for a real zero.
    #   +0x180 CPU quiescent counter: libdispatch's once generation. It stays constant
    #   with one guest thread. Tokens then remain in their generation state, which
    #   native dispatch_once treats as initialized; only promotion to DONE is deferred.
    #   +0xc8 _COMM_PAGE_APPROX_TIME_SUPPORTED: 0, so mach_approximate_time falls back to mach_absolute_time.
    #   +0x104 _COMM_PAGE_ATM_DIAGNOSTIC_CONFIG: 0, as this kernel has no diagnostic config set. os_log reads it.
    #   +0x340 _COMM_PAGE_APT_MSG_POLICY: 0. Per libsystem_platform's resolvers, a set bit selects code writing the trace register
    #   S3_5_C15_C1_4 and 0 selects a bare ret. This CPU has no Apple Processor Trace.
    #   +0x341 _COMM_PAGE_APT_ACTIVE: 0, for the same reason. +0x342 _COMM_PAGE_SECURITY_RESEARCH_DEVICE_ERM_ACTIVE: 0, as this is no research device.
    #   +0x10c is absent from XNU's public cpu_capabilities.h. In 27.2 libdyld it selects
    #   whether Apple-specific system register S3_6_C15_C1_5 is read; 0 takes the path
    #   that does not, which is correct for this CPU because it has no such register.
    #   +0x100 _COMM_PAGE_KDEBUG_ENABLE: 0, because this kernel has no kdebug tracing.
    #   +0x022,+0x02f,+0x034..+0x036 NCPUS, CPU_CLUSTERS, ACTIVE/PHYSICAL/LOGICAL_CPUS: this
    #   emulator executes one guest thread on one virtual CPU.
    #   +0x090,+0x091 USER_TIMEBASE, CONT_HWCLOCK: 0, so native time queries reach this kernel,
    #   which answers from a host clock instead of having guests read a counter register.
    #   +0x098 CONT_TIMEBASE: 0, because this machine has never slept, so continuous equals absolute time.
    #   +0x010 CPU_CAPABILITIES64, +0x020 CPU_CAPABILITIES (its low word, of which +0x022 NCPUS is the kNumCPUs byte): xnu osfmk/arm/commpage/commpage.c
    #   commpage_init_cpu_capabilities. Set: what that function sets for every arm64 CPU and this one has: kFastThreadLocalStorage (TPIDRRO), kHasVfp, kHasFMA,
    #   kHasEvent, kUP, one CPU, and from its PFR0 check kHasAdvSIMD and kHasAdvSIMD_HPFPCvt: real vImage returns early without them, and this CPU executes them.
    #   Not set: every optional feature and cache line size, so native code takes generic paths. Those are unclaimed, not false: a real Mac would set them.
    #   +0x120..+0x140 NEWTIMEOFDAY_DATA: all five u64 fields are read together. A zero tick then marks
    #   the data unavailable, so native gettimeofday uses its syscall.
    CPU_CAPABILITIES=0x80|0x100|0x200|0x400|0x1000|0x2000|0x8000|1<<16
    COMMPAGE_FIELDS={0x120:(8,0),0x128:(8,0),0x130:(8,0),0x138:(8,0),0x140:(8,0),0x10:(8,CPU_CAPABILITIES),0x20:(4,CPU_CAPABILITIES),0x21:(1,CPU_CAPABILITIES>>8&255),0x180:(8,0),0x10c:(1,0),0x100:(4,0),0x104:(4,0),0x340:(1,0),0x341:(1,0),0x342:(1,0),0xc8:(1,0),0x22:(1,1),0x2f:(1,1),0x34:(1,1),0x35:(1,1),0x36:(1,1),0x90:(1,0),0x91:(1,0),0x98:(8,0)}
    # The address is as read by 27.2 native code; XNU's header places RO fields at _COMM_PAGE_RO_ADDRESS.
    #   +0x084 _COMM_PAGE_DEV_FIRM: 0, because this is not development firmware.
    COMMPAGE_RO=0xfffff4000
    COMMPAGE_RO_FIELDS={0x84:(4,0)}
    @property
    def working_directory(self):
        directories=self.__dict__.get('directories')
        if directories is not None:
            current=directories.current_path()
            if current is not None:return current
        # What chdir set; else, in a simulator boot, / : every task there comes from a launchd, which runs its jobs in /. Otherwise unknown, and relative paths resolve to nothing.
        # LUMENWING_GUEST_CWD: the folder a one-shot tool run starts in (tools/cli/run_tool.py --cwd), as a shell's cwd would be; children inherit it, as across fork.
        return getattr(self.__dict__.get('process_support'),'working_directory','') or os.environ.get('LUMENWING_GUEST_CWD','') or ('/' if os.environ.get('LUMENWING_SIM_PROCESSES')=='1' else '')
    @property
    def guest_pid(self):return self.guest_identity()[0]
    def thread_id_for_slot(self,slot):
        # A host checkpoint retains guest_pid. A spawned guest gets its own
        # namespace even when both peers use the same local scheduler slot.
        return (self.guest_pid<<32)|slot
    @property
    def guest_ppid(self):return self.guest_identity()[1]
    @property
    def guest_pgid(self):return self.guest_identity()[2]
    def guest_identity(self):
        # Old live objects acquire identity on first use before a host fork.
        if not hasattr(self,'task_identity'):self.task_identity=(os.getpid(),os.getppid(),os.getpgrp())
        return self.task_identity
    def __init__(self,machine,budget,reader=None,reserved=None):
        # A host checkpoint forks the emulator, not the guest task. All guest
        # PID/audit/proc/voucher interfaces retain this original task identity.
        self.task_identity=(os.getpid(),os.getppid(),os.getpgrp())
        self.machine=machine;self.budget=budget;self.read=reader or machine.mem_read
        self.reserved=reserved or (lambda:[])
        self.next_address=0x100000000000;self.allocations=AllocationMap(); # Below 2^45: real libmalloc's xzone segment table asserts on higher addresses.
        self.hosts={};self.unbacked=[];self.tags=set();self.max_protections={};self.events=[];self.mapped_bytes=0 # hosts: allocation base -> (HostRegion, offset).
        machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.tagged_fault)
        self.signal_mask=0;self.commpage_reads={};self.file_roots=None;self.thread_registration=None;self.main_header=None;self.main_path=None
        self.trusted_simulator_entitlements_root = os.environ.get('LUMENWING_TRUSTED_SIM_ENTITLEMENTS_ROOT')
        # Virtual port namespace of the one task. Not host Mach and not general IPC.
        self.next_port=0x2003;self.ports={self.SELF:dict(kind='task',urefs=1),self.THREAD:dict(kind='thread',urefs=1),self.HOST:dict(kind='host',urefs=0)}
        self.clock_ports={};self.restartable_registrations=0;self.events_dropped=0;self.special_ports={}
        self.files={};self.next_descriptor=3
        from arm64_thread_directories import attach as attach_directories
        attach_directories(self)
    os_version=None;os_build=None
    def bootstrap(self,cache,pager,process=None):
        self.os_version=cache.os_version
        # The build of the OS this cache came from, in the BuildManifest of its restore image. The SDK's plist names a different build.
        # A simulator task asks the Mac's own kernel, so its answer is the host cache's build, not the runtime's.
        host=os.environ.get('LUMENWING_HOST_SHARED_CACHE') if os.environ.get('LUMENWING_SIM_ROOT') else None
        from pathlib import Path
        manifest=(Path(host) if host else cache.path).parent.parent/'BuildManifest.plist'
        if manifest.is_file():
            if str(manifest) not in _BUILDS: # 9% of an iOS process's start when parsed each time; forked tasks inherit it
                # Measured 2026-12-06: the 27.2 manifest is 31 MB and takes 2.5 s to parse, in every spawned tool of a build. The answer
                # is kept on disk, keyed by the file's identity (size, mtime, inode), so each later process reads it at once.
                from arm64_build_manifest import cached_product_build_version
                _BUILDS[str(manifest)]=cached_product_build_version(manifest,os.environ.get('LUMENWING_COMPACT_BUILD_MANIFEST')=='1')
            self.os_build=_BUILDS[str(manifest)]
        # libsyscall/mach/mach_init.c uses these public ABI globals. Core
        # provider libraries are bridged, so establish the virtual kernel's
        # task and page parameters before native dependent initializers run.
        values=[('_mach_task_self_',self.SELF,'<I')]
        for prefix in ('_vm_page_','_vm_kernel_page_'):
            values.extend([(prefix+'size',self.PAGE,'<Q'),(prefix+'mask',self.PAGE-1,'<Q'),(prefix+'shift',14,'<I')])
        if process is not None:
            # Process startup publishes these crt globals, which native accessors such
            # as _NSGetEnviron and getprogname read. Values are this guest's real stack data.
            values.extend([('_NXArgc',process['argc'],'<I'),('_NXArgv',process['argv'],'<Q'),
                           ('_environ',process['envp'],'<Q'),('___progname',process['progname'],'<Q')])
        installed=[];absent=[]
        for name,value,fmt in values:
            address=cache.lookup('/usr/lib/libSystem.B.dylib',name)
            if address is None:absent.append(name);continue
            data=struct.pack(fmt,value);pager.ensure(address,len(data));self.machine.mem_write(address,data)
            installed.append(dict(symbol=name,address=hex(address),value=value,bytes=len(data)))
        thread=self.bootstrap_thread(cache,pager)
        commpage=self.bootstrap_commpage()
        return dict(installed=installed,absent=absent,pageBytes=self.PAGE,virtualTaskPort=self.SELF,initialThread=thread,commpage=commpage)
    def bootstrap_commpage(self):
        report=[]
        # +0x038 _COMM_PAGE_MEMORY_SIZE: all the memory this guest can ever map is its budget.
        writable=dict(self.COMMPAGE_FIELDS);writable[0x38]=(8,self.budget.limit)
        # +0x0a0 _COMM_PAGE_BOOTTIME_USEC: wall time when the monotonic clock behind the time traps read zero.
        writable[0xa0]=(8,int((guest_time.time()-guest_time.monotonic())*1000000))
        for base,label,fields in ((self.COMMPAGE,'',writable),(self.COMMPAGE_RO,'read-only ',self.COMMPAGE_RO_FIELDS)):
            if not self.available(base,self.PAGE):raise ValueError('Commpage region overlaps another mapping')
            self.budget.claim(self.PAGE);self.machine.mem_map(base,self.PAGE,1)
            for offset,(size,value) in fields.items():
                self.machine.mem_write(base+offset,value.to_bytes(size,'little'))
            def read(machine,access,address,size,value,user,base=base,label=label,fields=fields):
                offset=address-base;field=fields.get(offset)
                if field is None or field[0]!=size:
                    raise ValueError(f'{label.capitalize() or "C"}{"ommpage" if not label else "commpage"} read at +{offset:#x} size={size} is not implemented; no value was synthesized')
                key=('ro+' if label else '')+hex(offset);self.commpage_reads[key]=self.commpage_reads.get(key,0)+1
            # arm64_fast_memory: a read hook anywhere slows every guest load, so that mode runs without this check; a read of an undefined field then returns the page's zero.
            if getattr(self.machine,'fast_memory',None) is None:self.machine.hook_add(UC_HOOK_MEM_READ,read,begin=base,end=base+self.PAGE-1)
            report.append(dict(address=hex(base),bytes=self.PAGE,fields=[hex(offset) for offset in fields]))
        return dict(address=report[0]['address'],pages=report,scope='Read-only; only listed fields are defined, every other read blocks execution')
    def program_vars(self,cache,main_header,allocate):
        """struct ProgramVars { mh, NXArgcPtr, NXArgvPtr, environPtr, __prognamePtr }"""
        pointers=[cache.lookup('/usr/lib/libSystem.B.dylib',name) for name in ('_NXArgc','_NXArgv','_environ','___progname')]
        if None in pointers:raise ValueError('Native program variables are unavailable')
        return allocate(struct.pack('<5Q',main_header,*pointers))
    def native_libc_init(self,cache,main_header,allocate,apple):
        """Invocation of real ___libc_init, per Libc's _libc_init.c signature.

        Native libc then builds its own state: program variables, exit-handler table,
        clock port, xlocale, stack guard and stdio. The fork callbacks are NULL because
        fork is not implemented. libSystem's other initializer steps are not run here.
        """
        from arm64_callbacks import Invocation
        entry=cache.lookup('/usr/lib/libSystem.B.dylib','___libc_init')
        if entry is None:raise ValueError('Native ___libc_init entry is unavailable')
        return Invocation(entry,(self.program_vars(cache,main_header,allocate),0,0,0,apple),label='/usr/lib/system/libsystem_c.dylib ___libc_init')
    def bootstrap_thread(self,cache,pager):
        entry=cache.lookup('/usr/lib/libSystem.B.dylib','_pthread_self')
        if entry is None:raise ValueError('Native pthread_self entry is unavailable')
        words=struct.unpack('<5I',cache.read(entry,20))
        mrs,load,adrp,ldr,xor=words
        offset=(load>>12)&511;offset-=512 if offset&256 else 0
        if mrs!=0xd53bd060 or offset!=-224 or adrp&0x9f000000!=0x90000000 or ldr&0xffc00000!=0xf9400000:
            raise ValueError('Unrecognized ARM64 native pthread_self ABI')
        register=adrp&31
        if (ldr>>5)&31!=register or ldr&31!=register:raise ValueError('Unrecognized native pthread cookie load')
        relative=((adrp>>29)&3)|(((adrp>>5)&0x7ffff)<<2)
        if relative&(1<<20):relative-=1<<21
        cookie_address=((entry+8)&~4095)+(relative<<12)+((ldr>>10)&4095)*8
        base=0x510000000000
        if not self.available(base,self.PAGE):raise ValueError('Initial guest pthread region overlaps another mapping')
        self.budget.claim(self.PAGE);self.machine.mem_map(base,self.PAGE,3)
        pager.ensure(cookie_address,8)
        cookie=int.from_bytes(os.urandom(8),'little') or 1
        self.machine.mem_write(cookie_address,struct.pack('<Q',cookie))
        self.machine.mem_write(base,struct.pack('<Q',base^cookie))
        tsd=base+224
        self.machine.mem_write(tsd,struct.pack('<Q',base))
        self.machine.mem_write(tsd+24,struct.pack('<Q',self.THREAD))
        self.machine.mem_write(base+216,struct.pack('<Q',self.thread_id_for_slot(1)))
        sp=self.machine.reg_read(regs.UC_ARM64_REG_SP)
        for first,last,protection in self.machine.mem_regions():
            if first<=sp<=last:
                self.main_stack=(first,last+1) # The main thread's whole stack mapping; it cannot grow.
                self.machine.mem_write(base+176,struct.pack('<QQ',last+1,first));break
        self.machine.reg_write(regs.UC_ARM64_REG_TPIDRRO_EL0,tsd)
        self.thread_address=base
        return dict(address=hex(base),tsd=hex(tsd),bytes=self.PAGE,virtualThreadPort=self.THREAD,
                    scope='Initial emulator thread only; creation/scheduling are not implemented',unsignedPAC=True)
    VM_FLAGS_OVERWRITE=0x4000 # xnu mach/vm_statistics.h: delete any existing mappings first
    VM_FLAGS_PURGABLE=0x2 # Ordinary memory here: a kernel may purge, or may never purge, and this one never does.
    VM_FLAGS_PERMANENT=0x80
    VM_MAP_FLAGS=0xff000009|VM_FLAGS_OVERWRITE|VM_FLAGS_PURGABLE|VM_FLAGS_PERMANENT
    def _regions(self):
        regions=self.machine.mem_regions()
        return regions if isinstance(regions,list) else sorted(regions)
    def _overlapping_regions(self,start,end):
        if start>=end:return
        regions=self._regions()
        if not regions:return
        index=bisect.bisect_right(regions,(start,1<<64,8))-1
        if index<0 or regions[index][1]<start:index+=1
        while index<len(regions) and regions[index][0]<end:
            yield regions[index];index+=1
    def claimed(self):
        """Address ranges in use, including reservations the CPU emulator does not hold."""
        return [(a,b+1) for a,b,p in self.machine.mem_regions()]+list(self.reserved())+self.unbacked
    def available(self,address,size):
        end=address+size
        if address<self.PAGE or end>1<<48 or end<=address:return False
        if next(self._overlapping_regions(address,end),None) is not None:return False
        if any(address<last and first<end for first,last in self.unbacked):return False
        return not any(address<last and first<end for first,last in self.reserved())
    def sysctl_value(self,mib):
        """Bytes for a defined read-only MIB, or None. Unknown MIBs block instead of guessing."""
        if mib==(4,17,0,0,3,0):
            # CTL_NET/PF_ROUTE/NET_RT_IFLIST: this kernel implements only
            # AF_UNIX sockets and owns no packet-network interfaces to list.
            return b''
        if mib==(1,59): # CTL_KERN, KERN_USRSTACK64: the top of this guest's real stack mapping.
            sp=self.machine.reg_read(regs.UC_ARM64_REG_SP)
            top=next((last+1 for first,last,protection in self.machine.mem_regions() if first<=sp<=last),None)
            if top is None:raise ValueError('Stack pointer is outside every guest mapping')
            return struct.pack('<Q',top)
        if mib==(6,7):return struct.pack('<i',self.PAGE) # CTL_HW, HW_PAGESIZE: this kernel's own page size.
        if mib==(1,29):return struct.pack('<i',10240) # CTL_KERN, KERN_MAXFILESPERPROC. A limit, not a measure: the guest may open this many; it is the classic Mac default, and the host enforces its own.
        if mib==(1,14,0): # KERN_PROC_ALL: the actual registered tasks of this virtual process family.
            pids={self.guest_pid};folder=os.environ.get('LUMENWING_PROC_REGISTRY')
            if folder:
                try:pids.update(int(name) for name in os.listdir(folder) if name.isdigit())
                except FileNotFoundError:pass
            # Reuse the same scoped per-PID records. An ended/reused foreign
            # PID is rejected there; unrelated host tasks are never listed.
            return b''.join(self.sysctl_value((1,14,1,pid)) for pid in sorted(pids))
        if len(mib)==4 and mib[:3]==(1,14,1): # CTL_KERN, KERN_PROC, KERN_PROC_PID.
            # 648 bytes. p_flag at 32, p_stat at 36, then p_pid and p_comm.
            pid=mib[3];path=self.main_path;status=2
            if pid!=self.guest_pid:
                from arm64_codesign import executable_of
                path=executable_of(pid)
                if not path:return b''
                try:
                    with open(f'/proc/{pid}/stat') as stream:fields=stream.read().rsplit(')',1)[1].split()
                except OSError:return b''
                # A registry entry alone must not describe an unrelated
                # host PID that reused an ended task's name.
                if int(fields[2])!=os.getpgrp():return b''
                status=5 if fields[0] in 'XZ' else 2
            data=bytearray(648);data[36]=status;struct.pack_into('<i',data,40,pid)
            traced=(pid==self.guest_pid and getattr(self,'debug_attached',False)) or any(
                p.get('kind')=='debug_task' and p.get('pid')==pid and p.get('attached') for p in self.ports.values())
            struct.pack_into('<I',data,32,4|(0x800 if traced else 0)) # P_LP64, P_TRACED
            name=os.path.basename(path or '').encode('utf8')[:16];data[243:243+len(name)]=name
            return bytes(data)
        return None
    @staticmethod
    def restartable_recovery(ranges,pc):
        # xnu kern/restartable.c _ranges_lookup: only strictly inside a range; exactly at its start or its end needs no reset.
        for location,length,recovery,_ in ranges:
            if location<pc<location+length:return location+recovery
        return None
    def reset_restartable_pcs(self):
        pass # One thread: nothing else can be inside a range. ThreadedMachVM covers the others.
    def sysctl_named(self):
        """Named values: {name: (private oid, bytes)}. Real kernels number these dynamically too."""
        table={'kern.bootargs':((1,0x10002),b'\0')} # This virtual kernel is booted with no boot arguments.
        table['kern.netboot']=((1,40),struct.pack('<i',0)) # KERN_NETBOOT: assets and device data are local files.
        table['kern.procname']=((1,62),self.__dict__.get('process_name',os.path.basename(self.main_path or '').encode()[:32])+b'\0')
        # XNU bsd_init.c/kern_sysctl.c: minimalboot is zero unless the
        # -minimalboot boot argument was provided. This run has no boot args.
        table['kern.minimalboot']=((1,0x10060),struct.pack('<i',0))
        # XNU sysctl_singleuser reports boothowto & RB_SINGLE. No -s boot
        # argument was supplied to this virtual kernel.
        table['kern.singleuser']=((1,0x10069),struct.pack('<i',0))
        # XNU bsd_init.c initializes darkboot to zero. This runtime has
        # neither requested dark boot nor loaded an NVRAM darkboot flag.
        table['kern.darkboot']=((1,0x10067),struct.pack('<i',0))
        # XNU kern_mib.c: the OID exists, but a boot with no device-tree
        # osenvironment property answers EINVAL instead of supplying a string.
        table['hw.osenvironment']=((6,0x10060),None)
        # XNU kern_sysctl.c sysctl_filesetuuid returns ENOENT without an
        # MH_FILESET kernel collection. This kernel has no such collection.
        table['kern.filesetuuid']=((1,0x10061),None)
        # The sibling handlers also return ENOENT without their respective
        # kernel collections. None is loaded by this userspace runtime.
        for name,oid in (('kernelcacheuuid',0x10063),('systemfilesetuuid',0x10064),('auxiliaryfilesetuuid',0x10065)):
            table['kern.'+name]=((1,oid),None)
        # XNU debug.c leaves kernel_uuid_string empty without a Mach-O
        # LC_UUID. There is no native Mach-O kernel image in this runtime.
        table['kern.uuid']=((1,0x10062),b'\0')
        # XNU kern_exec.c defaults platform exec logging to zero. This
        # runtime likewise has no platform-code execution logging enabled.
        table['security.mac.platform_exec_logging']=((1,0x10066),struct.pack('<i',0))
        # The guest runs on a virtual machine (this emulator), not on Apple hardware: xnu's kern.hv_vmm_present is 1 then.
        table['kern.hv_vmm_present']=((1,0x10003),struct.pack('<i',1))
        # One emulated CPU, the same as the commpage's +0x22, +0x34, +0x35, +0x36. xnu kern_mib.c: all are int; only ncpu and activecpu have fixed numbers.
        for name,oid in (('ncpu',3),('activecpu',25),('physicalcpu',0x10000),('physicalcpu_max',0x10001),('logicalcpu',0x10002),('logicalcpu_max',0x10003)):
            table['hw.'+name]=((6,oid),struct.pack('<i',1))
        # The virtual CPU is one homogeneous SMP group, not Apple P/E cores.
        # XNU kern_mib.c groups its physical/logical counts by CPU type.
        table['hw.nperflevels']=((6,0x10100),struct.pack('<i',1))
        for index,name in enumerate(('physicalcpu','physicalcpu_max','logicalcpu','logicalcpu_max'),1):
            table['hw.perflevel0.'+name]=((6,0x10100+index),struct.pack('<i',1))
        table['hw.l2cachesize']=((6,0x10110),None)  # XNU's named API returns a quad.
        # XNU bsd/kern/kern_mib.c exposes per-level cache sizes as ints.
        # The sole virtual CPU uses the same backing cache as the global query.
        table['hw.perflevel0.l2cachesize']=((6,0x10111),None)
        table['hw.perflevel0.cpusperl2']=((6,0x10112),struct.pack('<i',1))
        # xnu kern_mib.c: HW_MEMSIZE, a u64 of physical bytes. This machine's real amount, measured, not a Mac's and not the guest's address-space budget.
        # A Mac's Sandbox publishes a per-boot random string that real libsystem_sandbox amkrtemp puts in atomic temp names; with none it returns NULL and every atomic save fails.
        # Random here too, once per run, so it identifies nothing. Inferred: the form .sb-<8 hex>. This kernel has no Sandbox policy otherwise (__mac_syscall answers ENOPOLICY).
        # Real Security asks while it validates a code signature: may Apple-internal QA root certificates count? No: that is what a retail Mac means. The value is inferred, not read; it can only make validation stricter.
        # A CHOICE, not a measurement: real Security's +[SFAnalytics hwModelID] 0x185024320 builds a string from this with no check, and throws if it is absent (measured in real trustd), so a Mac always has one. This is no Mac model.
        # VirtualMac2,1 is, from memory, what a macOS guest of Apple's own virtualization reports: the nearest truthful thing this emulated machine can say.
        table['hw.model']=((6,2),b'VirtualMac2,1\0')
        # What real uname asks, r73, under real Xcode's workspace window; numbers from memory of sys/sysctl.h. This kernel is no Darwin kernel, but the code above it is built for one: type and machine say what the code expects. Release: from memory, a Mac on 26 gives Darwin 25, so 27.2 would be 26.2.0: inferred. The version string says what this really is.
        table['kern.ostype']=((1,1),b'Darwin\0')
        table['kern.osrelease']=((1,2),b'26.2.0\0')
        table['kern.version']=((1,4),b'Darwin Kernel Version 26.2.0: stand-in kernel, macrun emulation\0')
        table['hw.machine']=((6,1),b'arm64\0')
        # The same choice for its sibling, r73, under real Xcode's workspace window. That a Mac gives the same string for both: from memory. The OID is this kernel's own.
        table['hw.product']=((6,0x10042),b'VirtualMac2,1\0')
        # Asked by real code on r70, under real SCDynamicStore work. This system is not about to do a userspace reboot: 0. Type int: inferred, not read. The OID is this kernel's own, as xnu assigns such numbers at boot.
        table['kern.willuserspacereboot']=((1,0x10040),struct.pack('<i',0))
        table['kern.safeboot']=((1,66),struct.pack('<i',0)) # r75, stop 6: this machine is not booted in safe mode. MIB 66 from memory of sysctl.h, KERN_SAFEBOOT.
        # CPUFAMILY_UNKNOWN, 0, from memory of mach/machine.h: this emulated CPU is no Apple chip, and none is claimed. Measured asker: real AppleSystemInfo, from real DVTFoundation, r70. Type uint32: from memory. The OID is this kernel's own.
        # KERN_HOSTNAME, number from memory of sys/sysctl.h: 'localhost', xnu's until someone sets a name, from memory. This PC's real name stays out of the guest. Measured asker: real gethostname, from real CoreSimulator, r70.
        table['kern.hostname']=((1,10),b'localhost\0')
        table['hw.cputype']=((6,0x10043),struct.pack('<i',0x0100000c)) # CPU_TYPE_ARM64
        table['hw.cpu64bit_capable']=((6,0x10045),struct.pack('<i',1)) # LLDB queries the ARM64 guest's word size.
        table['sysctl.proc_translated']=((0,0x10046),struct.pack('<i',0)) # Guest executables are ARM64, never Rosetta x86 tasks.
        table['machdep.virtual_address_size']=((7,0x10047),struct.pack('<i',48)) # VM mappings are bounded by 1<<48.
        table['sysctl.proc_cputype']=((0,0x10048),table['hw.cputype'][1])
        table['hw.cpusubtype']=((6,0x10044),struct.pack('<i',2)) # CPU_SUBTYPE_ARM64E, as this kernel's host_info answers
        table['hw.cpufamily']=((6,0x10040),struct.pack('<I',0))
        # FinderKit's Go to Folder probes both. mach/machine.h defines
        # CPUSUBFAMILY_UNKNOWN for a CPU with no Apple chip subfamily.
        table['hw.cpusubfamily']=((6,0x10049),struct.pack('<I',0))
        # One emulated CPU, so one package, as hw.ncpu above. Measured asker: real ASI_NumberOfCPUs, from real DVTLocalComputerLocator, r70.
        table['hw.packages']=((6,0x10041),struct.pack('<i',1))
        # Process limits. MIBs from memory of xnu sys/sysctl.h (KERN_MAXPROC 6, KERN_MAXPROCPERUID 30). The values are this stand-in kernel's own
        # limits, chosen generous and not measured from a Mac; nothing here enforces them. Asked 2026-11-30 by real CoreSimulatorService booting a device.
        with open('/proc/stat') as stream:boot=next(int(l.split()[1]) for l in stream if l.startswith('btime '))
        table['kern.boottime']=((1,21),struct.pack('<qii',boot,0,0)) # KERN_BOOTTIME, struct timeval: when the machine this guest runs on booted. First asked 2026-11-30 by real iOS logd.
        # IOPMrootDomain.cpp sysctl_sleepwaketime exports user64_timeval.
        # Its zero-initialized timestamps change only on actual sleep/wake.
        # This virtual machine has never entered either transition.
        table['kern.waketime']=((1,0x10068),struct.pack('<qii',0,0,0))
        # XNU kern_clock.c sysctl_clockrate: the 100 Hz accounting clock
        # also used by host_statistics, in struct clockinfo field order.
        table['kern.clockrate']=((1,12),struct.pack('<5i',100,10000,0,100,100))
        with open('/proc/sys/kernel/random/boot_id') as stream:session=stream.read().strip().upper() # this boot's own id. Name only, so a dynamic OID of this kernel's own. First asked by real iOS logd.
        table['kern.bootsessionuuid']=((1,0x10051),session.encode()+bytes(1))
        table['kern.maxproc']=((1,6),struct.pack('<i',self.MAXPROC))
        table['kern.maxprocperuid']=((1,30),struct.pack('<i',self.MAXPROCPERUID))
        table['kern.maxfiles']=((1,7),struct.pack('<i',245760))        # KERN_MAXFILES; also this kernel's own generous choice
        # KERN_ARGMAX 8: ARG_MAX of sys/syslimits.h, 1024*1024 on macOS. Asked 2026-12-05 by real clang 21 before it spawns ld, to decide
        # whether the link line needs a response file. Nothing here enforces it.
        table['kern.argmax']=((1,8),struct.pack('<i',1024*1024))
        table['kern.maxfilesperproc']=((1,29),struct.pack('<i',self._max_files_per_process)) # KERN_MAXFILESPERPROC
        # kern.num_files, open files system-wide: name only, so a dynamic OID of this kernel's own. The files this process has open, the only
        # ones this kernel sees; counted at each call.
        table['kern.num_files']=((1,0x10050),struct.pack('<i',len(self.files)))
        table['kern.hostid']=((1,11),struct.pack('<i',0)) # KERN_HOSTID: 0 until someone sets it, from memory of xnu. Measured asker: real libbsm audit_set_terminal_host, as real authd reads its client's audit token.
        table['security.mac.amfi.qa_root_certs_allowed']=((1,0x10005),struct.pack('<i',0))
        table['security.mac.lockdown_mode_state']=((1,0x10041),struct.pack('<i',0)) # Lockdown Mode is off: true of this system. Measured asker: real code under real NSSavePanel, save-panel-probe.py. Type int: inferred. The OID is this kernel's own.
        table['security.mac.sandbox.sentinel']=((1,0x10004),self.__dict__.setdefault('sandbox_sentinel',b'.sb-'+os.urandom(4).hex().encode()+b'\0'))
        table['hw.memsize']=((6,24),struct.pack('<Q',os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_PHYS_PAGES')))
        if os.environ.get('LUMENWING_DEVELOPER_MODE')=='1':
            # Opt-in experiment (2026-12-13): whoever starts the run declares developer mode on for this guest. Type int: inferred. The
            # OID is this kernel's own. Measured asker: DTServiceHub, whose last query this is before it exits 1. Cause not shown.
            table['security.mac.amfi.developer_mode_status']=((1,0x10006),struct.pack('<i',1))
        if self.os_version is not None:
            # The release this shared cache declares itself to be, spelled as SystemVersion.plist
            # spells it ("27.2", never "27.2.0"). The 27.2 SDK plist gives iOSSupportVersion 27.2 too.
            release=self.os_version[:-2] if self.os_version.endswith('.0') else self.os_version
            table['kern.osproductversion']=((1,0x10000),release.encode('ascii')+b'\0')
            table['kern.iossupportversion']=((1,0x10001),release.encode('ascii')+b'\0')
        if self.os_build:table['kern.osversion']=((1,65),self.os_build.encode('ascii')+b'\0') # CTL_KERN, KERN_OSVERSION.
        return table
    # kern.system_version_compat: a per-process int any process may read or set for itself (CTLFLAG_RW|CTLFLAG_ANYBODY, OID_AUTO in xnu, so
    # its number is the kernel's to choose; this one is in the automatic range). Measured asker: the iOS 27.2 runtime's real notifyd, through
    # the Mac libSystem, sets it to 1 at start (2026-12-07). Kept and answered; what xnu does with it, reading SystemVersionCompat.plist in
    # place of SystemVersion.plist, is not done here.
    SYSTEM_VERSION_COMPAT_OID=(1,0x1f0)
    def sysctl(self,mib,old,length_pointer,new,new_length):
        if len(mib)==3 and tuple(mib[:2])==(1,49): # KERN_PROCARGS2
            if new or new_length:return 1
            if mib[2]!=self.guest_pid:
                from arm64_guest_processes import tasks
                return 1 if any(t['guest_pid']==mib[2] for t in tasks(self)) else 22
            if not self.__dict__.get('exec_strings'):return 22
            executable,argv,env=self.exec_strings
            strings=b'\0'.join(s.encode('utf8') for s in (executable,*argv,*env))+b'\0\0'
            if old:
                if not length_pointer or not self.writable_pointer(length_pointer,8):return 14
                size=struct.unpack('<Q',bytes(self.read(length_pointer,8)))[0]-4
                if not 0<size<=1024*1024:return 22
                if size<len(strings):
                    # XNU sysctl_procargsx retains its historical short-buffer
                    # behavior. The unused tail of the rounded page is zero.
                    clear=min(size,(-size)%16384)
                    strings=strings[-size:][:size-clear]+bytes(clear)
            return self.sysctl_copy(mib,struct.pack('<i',len(argv))+strings,old,length_pointer)
        if tuple(mib)==self.SYSTEM_VERSION_COMPAT_OID:
            error=0
            if old or length_pointer:
                error=self.sysctl_copy(mib,struct.pack('<i',self.__dict__.get('system_version_compat',0)),old,length_pointer)
            if not error and new:
                if new_length!=4:return 22
                self.system_version_compat=struct.unpack('<i',bytes(self.read(new,4)))[0]
            return error
        if mib==(1,14,0) and (new or new_length):return 1
        if mib in tuple((6,0x10100+i) for i in range(5)) and (new or new_length):return 1
        if mib in ((1,0x10068),(1,0x10069)) and (new or new_length):return 1 # CTLFLAG_RD: EPERM
        if mib in ((6,20),(6,0x10110),(6,0x10111)):
            if new or new_length:
                return 1
            if 'l2_cache_size' not in self.__dict__:
                # JIT loads use the Linux CPU's data caches. Use the capacity
                # visible on this CPU for sizing the guest's native work tiles.
                self.l2_cache_size = None
                try:
                    cpu = min(os.sched_getaffinity(0))
                    root = Path(f'/sys/devices/system/cpu/cpu{cpu}/cache')
                    for entry in root.glob('index*'):
                        if (entry/'level').read_text().strip() != '2' or (entry/'type').read_text().strip() not in ('Unified','Data'):
                            continue
                        size = (entry/'size').read_text().strip()
                        capacity = int(size[:-1]) * 1024 if size.endswith('K') else int(size)
                        if 0 < capacity < (1 << 31):
                            self.l2_cache_size = capacity
                        break
                except (OSError, ValueError, AttributeError):
                    pass
            if self.l2_cache_size is None:
                return 22  # XNU returns EINVAL when there is no L2 size.
            value = struct.pack('<Q' if mib[1] == 0x10110 else '<i', self.l2_cache_size)
            return self.sysctl_copy(mib,value,old,length_pointer)
        if mib==(1,0x10067) and new:
            # kern.darkboot, XNU sysctl_darkboot/memory_maintenance.h. This
            # runtime has no dark-boot or NVRAM state to set. Clearing its
            # already-clear flag is supported; setting it is not.
            if old or length_pointer:
                error=self.sysctl_copy(mib,struct.pack('<i',0),old,length_pointer)
                if error:return error
            if new_length<4:return 22
            try:value=struct.unpack('<i',bytes(self.read(new,4)))[0]
            except (ValueError,UcError):return 14
            if os.getuid()!=0:
                import plistlib
                from arm64_codesign import signature
                xml=(signature(self.main_path) or {}).get('entitlements')
                entitlements=plistlib.loads(xml[8:]) if xml else {}
                if entitlements.get('com.apple.private.kernel.darkboot') is not True:return 1
            if value not in (0,1,2):return 22
            return 0 if value==0 else 45
        if mib==(6,0x10060):return 1 if new else 22
        if mib in ((1,0x10061),(1,0x10063),(1,0x10064),(1,0x10065)):return 1 if new else 2
        if mib==(1,0x10066) and (new or new_length):
            # Reading the disabled state is supported; enabling platform
            # code execution logging is not implemented by this runtime.
            return 45
        if mib==(1,62):
            # XNU kern_sysctl.c sysctl_procname: p_name is 2*MAXCOMLEN+1
            # bytes. sysctl_io_string(trunc=1) returns a NUL-terminated short
            # read successfully and accepts writes of at most 32 bytes.
            value=self.__dict__.get('process_name',os.path.basename(self.main_path or '').encode()[:32])+b'\0'
            if old or length_pointer:
                if length_pointer and old:
                    if not self.writable_pointer(length_pointer,8):return 14
                    capacity=struct.unpack('<Q',bytes(self.read(length_pointer,8)))[0]
                    if 0<capacity<len(value):value=value[:capacity-1]+b'\0'
                error=self.sysctl_copy(mib,value,old,length_pointer)
                if error:return error
            if new:
                if new_length>=33:return 22
                self.process_name=bytes(self.read(new,new_length)).split(b'\0',1)[0]
            return 0
        if tuple(mib) in ((6,14),(6,15)):return 2 # HW_BUS_FREQ and HW_CPU_FREQ, numbers from memory of sys/sysctl.h: ENOENT, absent like hw.cpufrequency. Measured asker of the first: real AppleSystemInfo, r70.
        if mib==(0,3): # Name to OID, the first half of sysctlbyname.
            name=bytes(self.read(new,new_length)).split(b'\0',1)[0].decode('utf8','replace')
            if self.sysctl_absent(name):return 2 # ENOENT: reviewed names this kernel really lacks. Others block below.
            entry=(self.SYSTEM_VERSION_COMPAT_OID,None) if name=='kern.system_version_compat' else self.sysctl_named().get(name)
            if entry is None and name.startswith('hw.perflevel'):
                group,separator,field=name[len('hw.perflevel'):].partition('.')
                if separator and group.isdigit() and int(group)>0 and field in ('physicalcpu','physicalcpu_max','logicalcpu','logicalcpu_max','l2cachesize','cpusperl2'):return 2
            # A CPU feature this kernel does not answer for is not claimed: ENOENT, which real probing code takes as no. Measured first with hw.optional.ucnormal_mem, r72. A name with its own answer above keeps it.
            if entry is None and name.startswith('hw.optional.'):return 2
            if entry is None:raise ValueError(f'sysctl name {name!r} is not implemented; no value was synthesized')
            value=struct.pack(f'<{len(entry[0])}i',*entry[0])
        else:
            if len(mib)==3 and mib[:2] in ((0,0x10046),(0,0x10048)):
                from arm64_codesign import executable_of
                from arm64_process import ProcessSupport
                pid=mib[2]
                if pid!=self.guest_pid and (pid<=0 or executable_of(pid) is None or ProcessSupport.task_ended(pid)):return 3
                mib=mib[:2]
            value=next((data for oid,data in self.sysctl_named().values() if oid==mib),None)
            if value is None:value=self.sysctl_value(mib)
            if value is not None and (new or new_length):raise ValueError(f'Setting sysctl {list(mib)} is not implemented')
        return self.sysctl_copy(mib,value,old,length_pointer)
    def sysctl_absent(self,name):
        if name=='security.mac.amfi.developer_mode_status' and os.environ.get('LUMENWING_DEVELOPER_MODE')=='1':return False
        return name in self.SYSCTL_ABSENT
    def sysctl_copy(self,mib,value,old,length_pointer):
        if value is None:raise ValueError(f'sysctl {list(mib)} is not implemented; no value was synthesized')
        if not length_pointer or not self.writable_pointer(length_pointer):return 14 # EFAULT
        capacity=struct.unpack('<Q',bytes(self.read(length_pointer,8)))[0]
        self.machine.mem_write(length_pointer,struct.pack('<Q',len(value))) # Bare length query when old is NULL.
        if not old:return 0
        if capacity and not self.writable_pointer(old,min(capacity,len(value))):return 14
        self.machine.mem_write(old,value[:capacity])
        return 12 if capacity<len(value) else 0 # ENOMEM: truncated copy, as BSD sysctl reports it.
    # Where a real Mac lets a root process write that real Xcode has been measured asking for (r39). Everything else in the view stays read-only.
    WRITABLE_PREFIXES=('/private/var/root','/private/tmp','/private/var/tmp','/private/var/folders','/Library/Preferences','/Library/Caches','/Library/Developer/CoreSimulator') # Preferences: real DVTLicenseAgreement atomic save. Caches: original iconservicesd's store, redirected into this run's own writable home. CoreSimulator: real simdiskimaged creates /Library/Developer/CoreSimulator/Images for runtime disk images and stops when it cannot (2026-11-29); root may write there on a Mac.
    # The host trust daemon runs as the guest's root user. Keep its revocation cache in this run's home.
    OCSP_CACHE_DIRECTORY='/private/var/protected/trustd/private/FFFFEEEE-DDDD-CCCC-BBBB-AAAA00000000'
    OCSP_CACHE_FILES=frozenset('ocspcache.sqlite3'+suffix for suffix in ('','-journal','-wal','-shm'))
    DARWIN_ERRNO={39:66,40:62,36:63} # Linux ENOTEMPTY, ELOOP and ENAMETOOLONG; the others used here have the same numbers.
    def prepare_simulator_ocsp_cache(self):
        if (os.environ.get('LUMENWING_SIM_PROCESSES')!='1' and os.environ.get('LUMENWING_NATIVE_TRUST_CACHE')!='1') or not getattr(self,'writable_root',None):return
        executable='/usr/libexec/trustd'
        if not self.main_path or not self.main_path.endswith(executable) or self.host_path(executable)!=self.main_path:return
        if self.main_path.startswith(self.writable_root+os.sep):return
        directory=Path(self.writable_root,self.OCSP_CACHE_DIRECTORY.lstrip('/'))
        if directory.resolve()!=directory:raise ValueError('Native trust cache directory must not traverse a symlink')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.simulator_ocsp_cache=directory

    def mount_flags(self,host):
        """MNT_LOCAL, and MNT_RDONLY for anything but the run's writable home, where files can be made. First seen 2026-11-30: real CoreData opened every store
        read-only because the volume said so."""
        root=self.__dict__.get('writable_root')
        return 0x1000 if root and (host==root or str(host).startswith(root+os.sep)) else 0x1001
    def writable_host(self,path,depth=0):
        """The host path of a guest path inside the opt-in writable home (LUMENWING_WRITABLE_ROOT), else None. /var and /tmp are links on a Mac, so they count; .. cannot climb out."""
        if not path:return None # xnu namei: an empty pathname is ENOENT, never the working directory (see host_path).
        root=self.__dict__.get('writable_root')
        # A relative path names a file in the working directory, as host_path resolves it. Measured 2026-12-06: real ld's access("hello", W_OK)
        # on its existing output answered EROFS, so a second link over the same output failed ("ld: can't write output file").
        if root is not None and not path.startswith('/') and self.working_directory:path=os.path.join(self.working_directory,path)
        if root is None or not path.startswith('/'):return None
        guest=os.path.normpath('/'+path.lstrip('/'))
        if guest=='/var' or guest.startswith('/var/') or guest=='/tmp' or guest.startswith('/tmp/'):guest='/private'+guest
        # Authorize the destination after resolving guest absolute parent links.
        # Simulator frameworks also use /private/var/mobile, an alias of the
        # selected device's data directory. The destination must still pass
        # the writable-prefix and run-home checks below.
        target=self.absolute_link_target(os.path.dirname(guest))
        if target is not None:
            if depth>=32:return None
            return self.writable_host(os.path.join(target,os.path.basename(guest)),depth+1)
        if not any(guest==prefix or guest.startswith(prefix+'/') for prefix in self.WRITABLE_PREFIXES):
            directory=self.__dict__.get('simulator_ocsp_cache')
            parent,name=os.path.split(guest)
            if directory is None or not (guest==self.OCSP_CACHE_DIRECTORY or parent==self.OCSP_CACHE_DIRECTORY and name in self.OCSP_CACHE_FILES):return None
            host=directory if guest==self.OCSP_CACHE_DIRECTORY else directory/name
            return str(host) if os.path.realpath(host)==str(host) and not host.is_symlink() else None
        # An absolute symlink belongs to the guest namespace. Resolve parent
        # links there before Linux realpath can interpret / as the host's /.
        # Keep the leaf itself intact for unlink/rename and O_NOFOLLOW.
        host=os.path.join(root,guest.lstrip('/'))
        parent=os.path.realpath(os.path.dirname(host)) # A link the guest made may not lead out.
        return host if parent==root or parent.startswith(root+os.sep) else None
    def open_writable(self,path,target,flags,mode):
        """open for writing or creating, inside the writable home. The host file is opened read-write and the access mode is kept here, so a read on a write-only descriptor answers EBADF as xnu does."""
        wanted=os.O_RDWR|(os.O_CREAT if flags&0x200 else 0)|(os.O_TRUNC if flags&0x400 else 0)|(os.O_EXCL if flags&0x800 else 0)|os.O_NOFOLLOW*bool(flags&0x100)
        try:
            if os.path.isdir(target):return 0,21 # EISDIR
            handle=os.fdopen(os.open(target,wanted,mode&0o7777),'r+b',0)
        except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
        descriptor=self.lowest_descriptor()
        self.files[descriptor]=dict(path=path,host=target,directory=False,position=0,handle=handle,access=flags&3,append=bool(flags&8),writable=True,cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
        return descriptor,0
    def write_file(self,descriptor,data,offset=None,guarded=False):
        """write or pwrite on an opened file: (count, errno). A file not opened for writing is EBADF."""
        entry=self.files.get(descriptor)
        if entry is None or not entry.get('writable') or entry['access']==0:return 0,9
        if entry.get('terminal') and offset is not None:return 0,29 # pwrite on a tty: ESPIPE.
        if not guarded and (entry.get('guard') or (0,0))[1]&0x10:return 0,1 # EPERM: GUARD_WRITE.
        handle=entry['handle'];position=offset
        if position is None:position=os.fstat(handle.fileno()).st_size if entry['append'] else entry['position']
        handle.seek(position);count=handle.write(bytes(data))
        if offset is None:entry['position']=position+count
        return count,0
    def writable_call(self,number,args):
        """Calls that change files, for the writable home: (value, errno), or None if this call does not concern it."""
        def attempt(action):
            try:action();return 0,0
            except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
        if number==9:
            # Darwin link follows the source symlink (XNU linkat_internal with
            # AT_SYMLINK_FOLLOW). Resolve through the guest view, never the host's /.
            source_path,destination_path=self.c_string(args[0]),self.c_string(args[1])
            source=self.host_path(source_path)
            if source is None:return 0,self.__dict__.get('lookup_error') or 2
            destination=self.writable_host(destination_path)
            if destination is None:return 0,30
            root=self.__dict__.get('writable_root')
            # Do not create a writable alias to an immutable runtime asset, even
            # when the backing Linux filesystem happens to have the same st_dev.
            if not root or not os.path.realpath(source).startswith(root+os.sep):return 0,18
            return attempt(lambda:os.link(source,destination,follow_symlinks=False))
        if number in (154,415): # pwrite, pwrite_nocancel
            if args[2]>16*1024*1024:raise ValueError('File write exceeds buffer budget')
            try:data=bytes(self.read(args[1],args[2]))
            except (ValueError,UcError):return 0,14
            return self.write_file(args[0]&0xffffffff,data,args[3])
        if number in (201,95,408,131,124,139,123): # ftruncate, fsync, fsync_nocancel, flock, fchmod, futimes, fchown
            entry=self.files.get(args[0]&0xffffffff)
            if entry is None:return 0,9
            if number in (95,408,131):return 0,0 # One process and nothing to flush to: both true here. A lock this process asks for is granted.
            if number==201:
                # xnu: ftruncate on a descriptor not open for writing is EINVAL.
                if not entry.get('writable') or entry['access']==0:return 0,22
                return attempt(lambda:os.ftruncate(entry['handle'].fileno(),args[1]))
            # Also on a directory's descriptor, which has no host handle: by its path, and only inside the writable home.
            target=self.writable_host(entry['path'])
            if target is None:return 0,30 # EROFS
            if number==124:return attempt(lambda:os.chmod(target,args[1]&0o7777))
            if number==123:return self.set_owner(target,args[1],args[2])
            return attempt(lambda:os.utime(target)) if not args[1] else self.set_times(lambda value:os.utime(target,ns=value),args[1])
        if number in (15,138,16): # chmod, utimes, chown
            path=self.c_string(args[0]);target=self.writable_host(path)
            if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None else (0,30)
            if number==15:return attempt(lambda:os.chmod(target,args[1]&0o7777))
            if number==16:return self.set_owner(target,args[1],args[2])
            return attempt(lambda:os.utime(target)) if not args[1] else self.set_times(lambda value:os.utime(target,ns=value),args[1])
        return None
    def set_owner(self,target,user,group):
        """chown as the root this process is: a 32-bit -1 leaves that id alone, as in xnu."""
        try:os.chown(target,-1 if user&0xffffffff==0xffffffff else user&0xffffffff,-1 if group&0xffffffff==0xffffffff else group&0xffffffff);return 0,0
        except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
    def set_times(self,apply,pointer):
        try:access,access_us,modify,modify_us=struct.unpack('<qi4xqi4x',bytes(self.read(pointer,32)))
        except (ValueError,UcError):return 0,14
        try:apply((access*10**9+access_us*1000,modify*10**9+modify_us*1000));return 0,0
        except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
    def at_path(self,descriptor,path):
        """The guest path an *at call names: (path, errno). An absolute path ignores the descriptor. AT_FDCWD with a relative path stops by name: this kernel keeps no working directory."""
        if path.startswith('/'):return path,0
        if descriptor==0xfffffffe and self.working_directory:return os.path.join(self.working_directory,path),0
        if descriptor==0xfffffffe:raise ValueError(f'BSD call relative to the current directory is not implemented: {path}')
        entry=self.files.get(descriptor)
        if entry is None:return path,9 # EBADF
        if not entry['directory']:return path,20 # ENOTDIR
        return entry['path'].rstrip('/')+'/'+path,0
    def view_bundles(self):
        current=self.file_roots[1] if self.file_roots else None
        return tuple(dict.fromkeys([*getattr(self,'inherited_bundles',()),*([str(current)] if current is not None else [])]))
    def supports_lookup_steps(self):
        # A custom policy may only accept one argument and must always run.
        return (getattr(self.host_path,'__func__',None) is MachVM.host_path and
                getattr(self.link_at,'__func__',None) is MachVM.link_at)
    def view_candidates(self,path):
        """Where this guest path could be on the host, in the order host_path tries them."""
        roots,bundle=self.file_roots if self.file_roots else ((),None)
        candidates=[os.path.join(str(root),path.lstrip('/')) for root in roots]
        if any(path==bundle or path.startswith(bundle+'/') for bundle in self.view_bundles()):candidates.insert(0,path)
        # A library loaded from a root is known to the guest by that root's host path (the loader's image path), so code that builds file
        # paths from its own bundle, such as NSBundle bundleForClass, asks for paths under it. Measured 2026-11-29: real CoreSimulator read
        # <bundle>/XPCServices/...CoreSimulatorService.xpc/Contents/Info.plist through such a path, got nothing, and gave up on its service.
        elif any(path==str(root) or path.startswith(str(root).rstrip('/')+'/') for root in roots):candidates.insert(0,path)
        return candidates
    def link_at(self,path,step=None):
        """The host path of the symlink this guest path names, if its last component is one, else None. A trailing slash follows it, as namei does."""
        if not path.startswith('/') or path.endswith('/'):return None
        candidates=step.names if step is not None else self.view_candidates(path)
        found=next((candidate for candidate in candidates if os.path.lexists(candidate)),None)
        return found if found is not None and os.path.islink(found) else None
    def guest_realpath(self,path):
        """An absolute guest path with each symbolic link in it resolved in the guest's namespace (an absolute target from the guest's /), as xnu's
        vn_getpath names a vnode. Past MAXSYMLINKS (32) links the path is given back as it was: a descriptor's file was found, so no ELOOP is due."""
        remaining=[part for part in path.split('/') if part and part!='.'];resolved=[];links=0
        while remaining:
            part=remaining.pop(0)
            if part=='..':
                if resolved:resolved.pop()
                continue
            link=self.link_at('/'+'/'.join(resolved+[part]))
            if link is None:resolved.append(part);continue
            links+=1
            if links>32:return os.path.normpath(path)
            target=os.readlink(link)
            if target.startswith('/'):resolved=[]
            remaining=[piece for piece in target.split('/') if piece and piece!='.']+remaining
        return '/'+'/'.join(resolved)
    def absolute_link_target(self,path):
        """A real Mac's link can hold an absolute target, such as /etc/localtime's, which means the guest's /, never this machine's. The guest path it leads to, else None."""
        parts=[part for part in path.split('/') if part and part!='.']
        for count in range(1,len(parts)+1):
            link=self.link_at('/'+'/'.join(parts[:count]))
            if link is not None and os.readlink(link).startswith('/'):return os.path.join(os.readlink(link),*parts[count:])
        return None
    def host_path(self,path,depth=0,step=None):
        """Host path for a guest path in the read-only view, or None if the guest cannot see one.

        file_roots is (roots, bundle): guest / is the ordered roots (first match wins), and the app
        bundle also appears at its own absolute path. Symlinks may not lead out of the view.
        """
        self.lookup_error=0 # why the last lookup found nothing, when that is not ENOENT
        # xnu namei: an empty pathname is ENOENT; joined to the working directory it would name that folder. Measured 2026-12-12: real
        # LLDB's shell-expanding run alias tests Exists(LLDB_ARGDUMPER_PATH) with the variable unset, i.e. stat(""); a success made it run
        # /bin/sh -c ' "" <program>' in place of lldb-argdumper, and the shell's 127 failed the launch.
        if not path:return None
        if path.startswith('/dev/ttys'):
            for entry in self.files.values():
                if entry and entry.get('pty_master') and entry.get('pty_slave')==path:
                    host=entry['pty_host_slave']
                    return host if os.path.exists(host) else None
        if self.main_path is not None and path in (self.main_path,os.path.dirname(self.main_path)):return os.path.realpath(path) # A process can always see its own executable, and the folder it is in.
        # r69: without the folder, real CFBundleGetMainBundle was NULL for a program outside the view, and real IOSurface then read through that NULL on its first connect. Measured: work/claude-2/bundle-probe.py.
        if not path.startswith('/') and self.working_directory:path=os.path.join(self.working_directory,path)
        if not path.startswith('/') or not self.file_roots:return None
        roots,bundle=self.file_roots
        candidates=step.names if step is not None else self.view_candidates(path)
        if getattr(self,'view_allowed',None) is None:
            from arm64_dyld import view_bases
            self.view_allowed=[base for root in roots for base in view_bases(root)]+[os.path.realpath(bundle) for bundle in self.view_bundles()]
        allowed=self.view_allowed
        for candidate in candidates:
            # realpath counts no links, and a link to "." (real: Ruby.framework/Headers/ruby/ruby in the macOS SDK) resolves at any depth. xnu namei
            # fails past MAXSYMLINKS (32) links in one lookup with ELOOP; only a path of more parts than that can reach it, so only such a path is counted.
            if path.count('/')>32 and followed_links_exceed(candidate,32):self.lookup_error=62;return None
            if step and step.direct(candidate):
                real=candidate
            else:
                real=os.path.realpath(candidate)
                if not os.path.exists(real):continue
            if any(real==base or real.startswith(base+os.sep) for base in allowed):return real
        if self.bundle_child(path) is not None and os.path.isdir(path):return os.path.realpath(path)
        target=self.absolute_link_target(path) if depth<32 else None # MAXSYMLINKS in xnu; past it the walk has no answer here.
        return self.host_path(target,depth+1) if target is not None else None
    def bundle_child(self,path):
        """The next name toward the app bundle when this guest path is a folder above it, else None. A bundle's folders exist, so libc's realpath, which asks
        getattrlist of each component, can walk down to it. Inferred difference: a Mac has /Applications here, and these names are this machine's."""
        return next(iter(self.bundle_children(path)),None)
    def bundle_children(self,path):
        if not path.startswith('/'):return ()
        above=[part for part in path.split('/') if part and part!='.'];children=[]
        for bundle in self.view_bundles():
            parts=[part for part in bundle.split('/') if part]
            if len(above)<len(parts) and parts[:len(above)]==above and parts[len(above)] not in children:children.append(parts[len(above)])
        return tuple(children)
    def view_directories(self,path,host):
        """Host directories that make up one guest directory. The view is one tree: ordered roots overlay, so each root's copy contributes."""
        import arm64_file_metadata as metadata
        if metadata.BATCH and self.file_roots:
            from arm64_lookup_batch import overlay_directories
            return overlay_directories(self,path,host)
        folders=[host];roots=self.file_roots[0] if self.file_roots else ()
        for root in roots:
            # A hidden symlink is not a lower directory of this union.
            candidate=os.path.join(os.path.realpath(root),path.lstrip('/')).rstrip('/') or '/'
            if candidate!=os.path.realpath(candidate):continue
            if candidate not in folders and os.path.isdir(candidate) and any(candidate==base or candidate.startswith(base+os.sep) for base in self.view_allowed):folders.append(candidate)
        return folders
    def directory_listing(self,entry):
        """An open directory's names: ".", "..", then its children sorted. A name in an earlier root hides that name in a later one, as host_path resolves it."""
        import arm64_file_metadata as metadata
        path,host,info,fd=metadata.descriptor_object(self,entry,True)
        from arm64_file_identity import object_id
        current=object_id(host,info,descriptor=fd)
        if entry.get('position') and 'listing_path' in entry and entry['names'][0][1]!=current:
            import errno
            raise OSError(errno.ESTALE,'Directory changed during enumeration')
        if not entry.get('position') or entry.get('listing_path')!=path:
            listing=[('.',current,4),('..',metadata.parent_id(self,path,dirent=True),4)];children={}
            toward=self.bundle_children(path) # Above admitted bundles only their own paths show.
            for folder in self.view_directories(path,host):
                outside=bool(toward) and not any(folder==base or folder.startswith(base+os.sep) for base in self.view_allowed)
                with os.scandir(folder) as found:
                    for item in sorted(found,key=lambda item:item.name):
                        if item.name in children or (outside and item.name not in toward):continue
                        children[item.name]=item.path
                        kind=10 if item.is_symlink() else 4 if item.is_dir(follow_symlinks=False) else 8 if item.is_file(follow_symlinks=False) else 0
                        listing.append((item.name,object_id(item.path,item.stat(follow_symlinks=False),False),kind))
            for name in toward:
                if name in children:continue
                found=metadata.admitted(self,os.path.join(path,name))
                children[name]=found;listing.append((name,object_id(found,os.stat(found)),4))
            entry['listing_path']=path
            entry['names']=[*listing[:2],*sorted(listing[2:],key=lambda item:item[0])];entry['children']=children
        return entry['names']
    def c_string(self,pointer,limit=4096):
        data=bytearray()
        while len(data)<limit:
            address=pointer+len(data)
            # Stop at the page boundary so a valid NUL at the end of a
            # mapped page never forces a read from the following page.
            count=min(256,limit-len(data),4096-address%4096)
            try:chunk=bytes(self.read(address,count))
            except (ValueError,UcError):
                # A guest segment can end within a page. Preserve the exact
                # first unreadable byte when a bulk copy is rejected.
                for offset in range(count):
                    byte=bytes(self.read(address+offset,1))
                    if byte==b'\0':return data.decode('utf8','replace')
                    data.extend(byte)
                continue
            end=chunk.find(b'\0')
            if end>=0:
                data.extend(chunk[:end])
                return data.decode('utf8','replace')
            data.extend(chunk)
        raise ValueError(f'Guest C string exceeds kernel budget: {limit} bytes at {pointer:#x} with no NUL, '
                         f'starting {bytes(data[:240])!r} ... ending {bytes(data[-120:])!r}')
    def writable_pointer(self,address,length=8):
        try:self.read(address,length)
        except (ValueError,UcError):return False
        regions=self.machine.mem_regions()
        if not isinstance(regions,list):regions=sorted(regions)
        import bisect
        index=bisect.bisect_right(regions,(address,1<<64,8))-1 # The one region that could hold address: Unicorn's regions do not overlap.
        return index>=0 and regions[index][0]<=address and address+length<=regions[index][1]+1 and bool(regions[index][2]&2)
    def bsd_trap(self,number,pc):
        args=read_x(self.machine,8)
        event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
        directories=self.__dict__.get('directories')
        if directories is not None and directories.call(number,args,pc,event):return
        if number in (433,434): # pid_suspend / pid_resume
            from arm64_codesign import executable_of
            pid = args[0] & 0xffffffff
            # XNU's task_pidresume returns KERN_FAILURE for an active task
            # with no PID-suspend hold. The BSD wrapper maps that to EPERM.
            # POSIX stops are independent and must not be cleared.
            known = pid == self.guest_pid or executable_of(pid) is not None
            if pid == 0:
                error = 1
            elif not known or self.process_support.task_ended(pid):
                error = 3
            else:
                error = 45 if number == 433 else 1
            event.update(pid=pid, returnValue=error)
            self.bsd_finish(pc,error,True)
            return
        if number==451 and args[0] not in (1,2,3):
            # sys_generic.c telemetry(): unrecognized commands are EINVAL.
            # Do not silently accept newer private sampling commands or
            # manufacture telemetry. Known commands still need real handlers.
            event.update(telemetryCommand=args[0],returnValue=22)
            self.bsd_finish(pc,22,True);return
        if number==96 and args[0]&0xffffffff in (4,5,6,7,8,9):
            # Darwin process, GPU, UI role, game mode, CarPlay, and runaway
            # mitigation scheduling are unavailable in this runtime.
            which,priority=args[0]&0xffffffff,args[2]&0xffffffff
            max_priority={4:0xffffffff,5:7,6:7,7:1,8:1,9:1}[which]
            error=45 if priority<=max_priority else 22
            event.update(which=which,role=priority,returnValue=error)
            self.bsd_finish(pc,error,True)
            return
        if number==100 and ((args[0]&0xffffffff,args[1]&0xffffffff)==(3,0) or (args[0]&0xffffffff)==0 and (args[1]&0xffffffff) in (0,self.guest_pid)):
            # getpriority, xnu bsd/kern/kern_resource.c. PRIO_DARWIN_THREAD (3) with who 0 asks whether the calling thread
            # was put in the background: 0, nothing here ever does. PRIO_PROCESS (0) for this process: its nice value, 0,
            # as nothing here calls setpriority on it. Measured asker 2026-12-05: real swift-frontend (LLVM thread priority).
            event.update(which=args[0]&0xffffffff,who=args[1]&0xffffffff,returnValue=0)
            self.bsd_finish(pc,0);return
        if (number == 323 and tuple(value & 0xffffffff for value in args[:4]) == (1, 10, 4, 3)
                and (args[5] & 0xffffffff) in (0, self.guest_pid)):
            # process_policy: self, process scope, SET, resource-usage CPU.
            # Like XNU with CONFIG_NOMONITORS, this runtime accepts valid
            # CPU exception-monitor requests without starting a monitor.
            try:
                attribute, percent, interval, deadline = struct.unpack('<IIQQ', self.read(args[4], 24))
            except ValueError as error:
                if not str(error).startswith('Unmapped guest memory read'):
                    raise
                event.update(returnValue=14)
                self.bsd_finish(pc, 14, True)
                return
            if (attribute & 0xffff) == 5:
                error = 45 if deadline else 0
                event.update(cpuMonitor='unavailable', cpuLimitPercent=percent,
                             cpuLimitIntervalSeconds=interval, returnValue=error)
                self.bsd_finish(pc, error, bool(error))
                return
        if number==440:
            # syscalls.master: memorystatus_control is nosys without
            # CONFIG_MEMORYSTATUS. This runtime has no jetsam subsystem.
            event.update(returnValue=78);self.bsd_finish(pc,78,True);return
        if number==446 and args[1]&0xffffffff==1 and args[0]&0xffffffff==self.guest_pid:
            # No per-process wakeup monitor in the virtual scheduler.
            event.update(returnValue=45)
            self.bsd_finish(pc,45,True);return
        if number==446 and args[1]&0xffffffff==3:
            # proc_rlimit_control(RLIMIT_THREAD_CPULIMITS). XNU passes the
            # packed percentage/refill value directly, not through copyin.
            # This scheduler has no blocking CPU ledger: report that rather
            # than pretending to enforce the requested per-thread limit.
            pid=args[0]&0xffffffff;flags=args[2]&0xffffffff
            percent=flags&255;refill_ms=flags>>8
            if pid!=0xffffffff:
                raise ValueError('proc_rlimit_control thread limit requires a supported target lookup')
            error=22 if not 0<percent<100 else 45
            event.update(cpuLimitPercent=percent,cpuLimitRefillMs=refill_ms,returnValue=error)
            self.bsd_finish(pc,error,True);return
        try:outcome=self.file_call(number,args,event)
        except ValueError as error: # xnu's copyin and copyinstr answer EFAULT for a bad user pointer, in any call. Real IconServices calls open(NULL) (r40).
            if not str(error).startswith('Unmapped guest memory read'):raise
            outcome=(0,14)
        if outcome is not None:
            value,error=outcome;event.update(returnValue=error if error else value)
            self.bsd_finish(pc,error if error else value,bool(error));return
        if number == 89:  # getdtablesize()
            limit = self.descriptor_limit()
            event.update(returnValue=limit)
            self.bsd_finish(pc, limit)
            return
        if number==194: # getrlimit(which,rlp): xnu strips _RLIMIT_POSIX_FLAG (0x1000), EINVAL from RLIM_NLIMITS (9) up.
            which=(args[0]&0xffffffff)&~0x1000;event.update(which=which)
            if which>=9:event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            # RLIMIT_NOFILE: proc0's limit (bsd_init.c), cur NOFILE 256 and max RLIM_INFINITY, inherited because no launchd
            # here changed it; this kernel does not yet enforce it on open. RLIMIT_STACK: the main stack really mapped for
            # this process, which never grows, so soft and hard limits are both its size (not xnu's DFLSSIZ 8 MiB).
            if which==8:limit=getattr(self,'nofile_limit',self._default_nofile_limit)
            elif which==3 and getattr(self,'main_stack',None):limit=(self.main_stack[1]-self.main_stack[0],)*2
            # RLIMIT_NPROC: proc0's limit too (bsd_init.c: cur maxprocperuid, max maxproc), the same values kern.maxprocperuid and
            # kern.maxproc report here; spawn does not enforce it. Asked by macOS /bin/sh (bash) to size its job table, 2026-12-12.
            elif which==7:limit=(self.MAXPROCPERUID,self.MAXPROC)
            else:raise ValueError(f'getrlimit resource {which} is not implemented; no value was synthesized')
            error=0 if self.writable_pointer(args[1],16) else 14
            if not error:self.machine.mem_write(args[1],struct.pack('<QQ',*limit))
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==195: # setrlimit(which,rlp), RLIMIT_NOFILE only, which real xcodebuild raises at startup. Kept for getrlimit; as with getrlimit, open does not enforce it here. xnu: soft above hard is EINVAL. Others stop by name.
            which=(args[0]&0xffffffff)&~0x1000;event.update(which=which)
            if which!=8:raise ValueError(f'setrlimit resource {which} is not implemented')
            try:soft,hard=struct.unpack('<QQ',bytes(self.read(args[1],16)))
            except UcError:event.update(returnValue=14);self.bsd_finish(pc,14,True);return
            error=22 if soft>hard else 0
            if not error:self.nofile_limit=(soft,hard)
            event.update(returnValue=error,soft=soft,hard=hard);self.bsd_finish(pc,error,bool(error));return
        if number==327: # issetugid: this guest process never changed identity.
            event.update(returnValue=0);self.bsd_finish(pc,0);return
        if number==60: # umask(mask): xnu umask() sets the process's file creation mask to mask & ALLPERMS and returns the old one. Kept per process here and
            # not applied to host files (they are created with the host's own mask). Measured asker 2026-11-29: a CoreSimulator service process.
            args=read_x(self.machine,1)
            old_mask=getattr(self,'file_mode_mask',0o022);self.file_mode_mask=args[0]&0o7777
            event.update(returnValue=old_mask);self.bsd_finish(pc,old_mask);return
        if number==20: # getpid: the emulator is the one process the guest runs in.
            event.update(returnValue=self.guest_pid);self.bsd_finish(pc,self.guest_pid);return
        if number==286: # pthread_getugid_np: no per-thread identity was ever set here.
            event.update(returnValue=3);self.bsd_finish(pc,3,True);return # ESRCH
        if number==520: # terminate_with_payload, xnu bsd/kern/kern_sig.c.
            # A host SIGKILL cannot implement guest exit-reason delivery. Keep
            # unsupported termination explicit until guest signal delivery is
            # implemented and covered by process-lifecycle tests.
            pid=struct.unpack('<i',struct.pack('<I',args[0]&0xffffffff))[0]
            error=22 if pid<=0 else 45 # EINVAL / ENOTSUP in Darwin.
            event.update(pid=pid,terminationUnsupported=True)
            event.update(returnValue=error)
            self.bsd_finish(pc,error,bool(error));return
        if number==26:
            from arm64_debug_task import attach
            request,pid=(v&0xffffffff for v in args[:2])
            if request==14:error=attach(self,pid)
            elif request==13:
                thread=self.ports.get(args[2]&0xffffffff,{})
                signo=args[3]&0xffffffff
                task=next((p for p in self.ports.values() if p.get('kind')=='debug_task' and p.get('pid')==pid and p.get('attached')),None)
                if not task or thread.get('kind')!='debug_thread' or thread['channel'] is not task['channel']:error=3
                elif signo>=32:error=22
                elif signo:error=45
                else:
                    task['pending_signal']=0
                    error=0
            else:raise ValueError(f'Guest debugger request {request} is not implemented')
            event.update(request=request,pid=pid,returnValue=error)
            self.bsd_finish(pc,error,bool(error));return
        if number in (83,86): # setitimer, getitimer, xnu kern_time.c: arm64_signals, which also delivers the SIGALRM an ITIMER_REAL posts.
            from arm64_signals import itimer_call
            value,error=itimer_call(self,number,args,event);event.update(returnValue=error or value);self.bsd_finish(pc,error or value,bool(error));return
        if number==333: # __pthread_canceled(action), xnu kern_sig.c: 1 enables and 2 disables cancellation for the calling thread (UT_CANCELDISABLE);
            # 0 asks whether a cancel is pending: only __pthread_markcancel (332) makes one, and it is not implemented (it stops by name), so none ever
            # is and the answer is xnu's EINVAL. Measured asker 2026-12-12: real git's run-command, pthread_setcancelstate around its fork.
            action=args[0]&0xffffffff;holder=self.__dict__.get('current') or self
            if action in (1,2):holder.cancel_disabled=action==2;error=0
            else:error=22
            event.update(action=action,returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==81: # getpgrp(), xnu kern_prot.c: the caller's process group; it cannot fail. The guest's group, as getpgid(0) and setsid keep it.
            value=self.guest_pgid;event.update(returnValue=value);self.bsd_finish(pc,value,False);return
        if number==49: # kern_prot.c getlogin copies a bounded session field, even for short buffers.
            # The local GUI guest has one root login. Do not expose the host's login or trust $USER.
            length=min(args[1]&0xffffffff,255) # MAXLOGNAME
            error=0
            if length:
                if not self.writable_pointer(args[0],length):error=14
                else:self.machine.mem_write(args[0],b'root'[:length].ljust(length,b'\0'))
            event.update(length=length,returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==151:
            from arm64_guest_processes import tasks
            pid=args[0]&0xffffffff
            group=self.guest_pgid if pid in (0,self.guest_pid) else next(
                (task['group'] for task in tasks(self) if task['guest_pid']==pid),None)
            value=3 if group is None else group
            event.update(pid=pid,returnValue=value)
            self.bsd_finish(pc,value,group is None);return
        if number==37: # kill(pid,sig), xnu kern_sig.c. Signal zero checks real run membership.
            # Termination requests go through the recipient's guest mailbox.
            # Never translate a guest PID into a host signal.
            from arm64_codesign import executable_of
            from arm64_process import ProcessSupport
            args=read_x(self.machine,2);pid,signum=struct.unpack('<ii',struct.pack('<II',args[0]&0xffffffff,args[1]&0xffffffff))
            event.update(pid=pid,signal=signum)
            if not 0<=signum<32:event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            # Xcode cancels a preview compiler and the plug-ins it spawned as
            # one job. A group can outlive its leader. Never signal a host group.
            if pid<-1 and signum in (0,9,15):
                from arm64_guest_processes import signal_group
                error,count=signal_group(self,-pid,signum)
                event.update(returnValue=error,groupMembers=count)
                if signum:event.update(killRequested=bool(count))
                self.bsd_finish(pc,error,bool(error));return
            target=-pid if pid<-1 else pid
            if pid in (0,-1):raise ValueError(f'kill of {pid} (a group or everyone), signal {signum}, is not implemented')
            if signum==19 and pid>0 and self.__dict__.get('process_support') and self.process_support.resume_child(pid):
                event.update(returnValue=0,resumedChild=True)
                self.bsd_finish(pc,0,False);return
            error=3 if target!=self.guest_pid and (executable_of(target) is None or ProcessSupport.task_ended(target)) else 0
            if not error and (signum==9 or (signum in (6,15) and pid>0 and
                    pid in getattr(self.__dict__.get('process_support'),'children',{}))) and target!=self.guest_pid:
                # Xcode cancels test children with SIGTERM and asks a stalled
                # debugger helper to abort with SIGABRT. The target's
                # disposition and mask belong to the receiving guest.
                if not ProcessSupport.request_kill(target,signum,self.guest_pid):error=3
                event.update(killRequested=not error)
            elif not error and signum:
                raise ValueError(f'kill({pid},{signum}) requires guest signal delivery; host process termination is refused')
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==78: # mincore(addr,len,vec), xnu kern_mman.c: one byte per page. Every mapped page here is resident (MINCORE_INCORE). First asked by real SQLite in an iOS daemon.
            address,length,vector=args[0],args[1],args[2];error=0
            # XNU mincore_sanitize rounds the address down and the end up.
            # SQLite probes an arbitrary tokenizer pointer, not a page base.
            end=(address+length+self.PAGE-1)&~(self.PAGE-1)
            start=address&~(self.PAGE-1);count=(end-start)//self.PAGE if length else 0
            address=start
            if end>1<<48:error=22
            else:
                for offset in range(0,count,65536):
                    size=min(count-offset,65536);start=address+offset*self.PAGE
                    if not self.writable_pointer(vector+offset,size):error=14;break
                    data=bytearray(size)
                    for first,last,_ in self._overlapping_regions(start,start+size*self.PAGE):
                        lo=max(0,(first-start)//self.PAGE);hi=min(size,(last-start)//self.PAGE+1)
                        data[lo:hi]=b'\x01'*(hi-lo)
                    self.machine.mem_write(vector+offset,bytes(data))
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==430: # fileport_makeport(fd,*port), xnu kern_descrip.c: a send right that names the open file. First needed 2026-11-30: xpc_fd_create in real iOS daemons.
            fd,pointer=args[0]&0xffffffff,args[1];entry=self.files.get(fd);error=0
            if entry is None:error=9
            elif not self.writable_pointer(pointer,4):error=14
            elif entry.get('kqueue'):error=22
            else:
                name=self.new_port('fileport',entry=entry,send=True);self.machine.mem_write(pointer,struct.pack('<I',name))
            event.update(descriptor=fd,returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==431: # fileport_makefd(port): a descriptor for the same open file, close-on-exec, as xnu makes it.
            port=self.ports.get(args[0]&0xffffffff)
            if port is None or port['kind']!='fileport':event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            fd=self.lowest_descriptor();self.files[fd]=port['entry'];support=self.__dict__.get('process_support')
            if support is not None:support.cloexec.add(fd)
            event.update(returnValue=fd);self.bsd_finish(pc,fd);return
        if number==12: # chdir(path), xnu vfs_syscalls.c. Kept for the task (spawn and exec inherit it); a relative path then resolves from it in host_path.
            # The host process stays where it is. First needed 2026-11-30: real xpcproxy_sim, for a job's working directory.
            path=self.c_string(args[0]);event['path']=path;host=self.host_path(path);error=0 if host is not None and os.path.isdir(host) else 20 if host is not None else 2
            if not error:
                base=path if path.startswith('/') else os.path.join(self.working_directory,path)
                support=self.__dict__.get('process_support')
                if support is None:raise ValueError('chdir outside a process tree is not implemented')
                support.working_directory=os.path.normpath(base)
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==147: # setsid, xnu kern_prot.c: EPERM for a process group leader, else a new session and group led by the caller. Kept in the guest's
            # identity only: the host process keeps its own session, so another task's proc_info does not show it yet. First needed 2026-11-30: real xpcproxy_sim.
            pid,parent,group=self.guest_identity();error=1 if group==pid else 0
            if not error:
                self.task_identity=(pid,parent,pid);self.guest_session=pid # getsid answers it
                support=self.__dict__.get('process_support')
                if support is not None:support.task_identity=self.task_identity;support.guest_session=pid # kept across exec
            event.update(returnValue=error or pid);self.bsd_finish(pc,error or pid,bool(error));return
        if number==310: # getsid(pid), xnu kern_prot.c: the session of pid (0 = the caller), ESRCH for no such process.
            # Guest pids are host pids, so the host answers for other tasks: real swift-frontend (LLVM LockFileManager) asks it of the pid
            # recorded in a module-cache lock to learn whether the owner still runs; an owner that died must be ESRCH, or the lock is
            # waited on forever. The caller's own session is the guest's, as setsid above keeps it. Measured asker 2026-12-05.
            pid=args[0]&0xffffffff;own=self.guest_identity()[0]
            if pid in (0,own):
                support=self.__dict__.get('process_support')
                value,error=(getattr(support,'guest_session',None) or self.__dict__.get('guest_session') or os.getsid(0)),0
            else:
                try:value,error=os.getsid(pid),0
                except ProcessLookupError:value,error=0,3
                except PermissionError:value,error=0,1
            event.update(pid=pid,returnValue=error or value);self.bsd_finish(pc,error or value,bool(error));return
        identity={24:os.getuid,25:os.geteuid,39:lambda:self.guest_ppid,43:os.getegid,47:os.getgid}.get(number)
        if identity is not None: # The real identity of the process the guest runs in.
            event.update(returnValue=identity());self.bsd_finish(pc,identity());return
        if number in (266,267): # shm_open(name,oflag,mode), shm_unlink(name): POSIX shared memory, xnu posix_shm.c.
            # Each object is a host file under the run's shared writable home, so every task of the run maps the same bytes: a writer's MAP_SHARED
            # mapping is the host file itself (as for any writable file here) and a reader maps it read-only. First needed 2026-11-30: the iOS
            # notifyd publishes its state in apple.shm.notification_center and aborts without it. Without a writable home, none exist (as before).
            name=self.c_string(args[0]);flags=args[1]&0xffffffff if number==266 else 0;event.update(name=name,flags=flags)
            root=self.__dict__.get('writable_root')
            if root is None:
                if flags&0x200:raise ValueError(f'shm_open creating {name!r} without a writable home is not implemented')
                event.update(returnValue=2);self.bsd_finish(pc,2,True);return # ENOENT
            if not name or len(name)>=32:event.update(returnValue=63);self.bsd_finish(pc,63,True);return # ENAMETOOLONG: PSHMNAMLEN 31
            folder=os.path.join(root,'.posix-shm');os.makedirs(folder,exist_ok=True)
            host=os.path.join(folder,name.replace('%','%25').replace('/','%2F'))
            if number==267:
                try:os.unlink(host);self.bsd_finish(pc,0,False)
                except OSError:self.bsd_finish(pc,2,True)
                return
            if not flags&0x200 and not os.path.exists(host):event.update(returnValue=2);self.bsd_finish(pc,2,True);return
            descriptor,error=self.open_writable('/posix-shm/'+name,host,flags&~0x400 if os.path.exists(host) and not flags&0x400 else flags,args[2]&0o7777)
            event.update(returnValue=error or descriptor);self.bsd_finish(pc,error if error else descriptor,bool(error));return
        if number==54: # ioctl: only terminal queries. FIODTYPE, TIOCGETA (isatty), TIOCGWINSZ (terminal size; real derq asks it of stdin).
            descriptor,request=args[0]&0xffffffff,args[1]&0xffffffff
            from arm64_pty import ioctl as pty_ioctl
            terminal_error=pty_ioctl(self,descriptor,request,args[2])
            if terminal_error is not None:
                event.update(descriptor=descriptor,request=hex(request),returnValue=terminal_error)
                self.bsd_finish(pc,terminal_error,bool(terminal_error));return
            if request not in (0x4004667a,0x40487413,0x40087468):raise ValueError(f'ioctl request {request:#x} on descriptor {descriptor} is not implemented')
            # No descriptor here is a terminal: the standard streams (captured, a pipe or /dev/null) and open files answer ENOTTY, as xnu's
            # non-tty ioctl does; a closed descriptor is EBADF.
            error=25 if descriptor in (0,1,2) or descriptor in getattr(self,'files',{}) else 9
            event.update(returnValue=error);self.bsd_finish(pc,error,True);return
        if number==33 and not args[0]: # access(NULL, mode): xnu copyinstr fails, EFAULT. Measured 2026-11-30 from the iOS 27.2 simulator's libSystem initializer.
            return self.bsd_return(pc,event,0,14)
        if number==33: # access(path,mode) on the guest's read-only filesystem view.
            path=self.c_string(args[0]);mode=args[1]&0xffffffff;host=self.host_path(path);event.update(path=path,mode=mode)
            if mode&~7:error=22
            elif host is None:error=2 # ENOENT
            elif mode&2 and self.writable_host(path) is None:error=30 # EROFS: this view is read-only.
            else:error=0 if os.access(host,(os.R_OK if mode&4 else 0)|(os.X_OK if mode&1 else 0)|os.F_OK) else 13
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==466: # faccessat(fd,path,amode,flag), xnu vfs_syscalls.c faccessat_internal
            directory=args[0]&0xffffffff;path=self.c_string(args[1]);mode=args[2]&0xffffffff;flag=args[3]&0xffffffff;event.update(path=path,mode=mode,flag=hex(flag))
            if flag&~(0x30|0x800|0x2000):event.update(returnValue=22);self.bsd_finish(pc,22,True);return # EINVAL: faccessat's own mask.
            if flag&0x2000:raise ValueError(f'faccessat AT_RESOLVE_BENEATH is not implemented: {path}')
            if mode&~7:raise ValueError(f'faccessat mode {mode:#x} is not implemented: {path}')
            error=0
            if directory==0xfffffffe and self.working_directory:path=os.path.join(self.working_directory,path)
            if not path.startswith('/'): # An absolute path ignores the descriptor, as openat.
                if directory==0xfffffffe:raise ValueError(f'faccessat relative to the current directory is not implemented: {path}') # AT_FDCWD
                entry=self.files.get(directory)
                if entry is None:error=9 # EBADF
                elif not entry['directory']:error=20 # ENOTDIR
                else:path=entry['path'].rstrip('/')+'/'+path
            if error:pass
            elif flag&0x800 and self.symlink_in_path(path,False):error=62 # ELOOP: NAMEI_NOFOLLOW_ANY, a symlink anywhere.
            elif flag&0x20 and self.symlink_in_path(path,True):error=30 if mode&2 else 0 # The link itself exists, wherever it points.
            else:
                host=self.host_path(path)
                if host is None:error=2 # ENOENT
                elif mode&2 and self.writable_host(path) is None:error=30 # EROFS: this view is read-only.
                else:error=0 if os.access(host,(os.R_OK if mode&4 else 0)|(os.X_OK if mode&1 else 0)|os.F_OK) else 13
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==494: # persona(operation,flags,info,id,idlen,path), xnu sys_persona.c. Real libdispatch's voucher_get_current_persona asks PERSONA_OP_GET
            # and accepts only ESRCH (no persona). Inferred: an ordinary Mac app has none. This kernel has no personas, so nothing is copied out. Other operations stop by name.
            # 6, PERSONA_OP_PIDINFO, number from memory of sys_persona.h, asked by real CFPrefs in direct mode: the same answer, no persona.
            # 5, PERSONA_OP_INFO, also from memory of sys_persona.h, r70, asked while a real IDEIntelligenceChat plugin loads: a persona this kernel does not have: the same answer.
            if args[0]&0xffffffff not in (4,5,6):raise ValueError(f'persona operation {args[0]&0xffffffff} is not implemented')
            event.update(operation=args[0]&0xffffffff,returnValue=3);self.bsd_finish(pc,3,True);return
        if number==202: # sysctl(name,namelen,old,oldlenp,new,newlen)
            pointer,count,old,length_pointer,new,new_length=args[0],args[1]&0xffffffff,args[2],args[3],args[4],args[5]
            if not 1<=count<=12:error=22
            else:
                mib=struct.unpack(f'<{count}i',bytes(self.read(pointer,count*4)));event.update(mib=list(mib))
                if mib==(0,3) and new and 0<new_length<=256: # Name to OID: the trace names the question, as for 274. The answer is unchanged.
                    try:event.update(name=bytes(self.read(new,new_length)).split(b'\0',1)[0].decode('utf8','replace'))
                    except (ValueError,UcError):pass
                error=self.sysctl(mib,old,length_pointer,new,new_length)
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==274: # sysctlbyname(name,namelen,old,oldlenp,new,newlen): xnu's one-call form of name-to-OID (sysctl 0.3) then sysctl
            pointer,count,old,length_pointer,new,new_length=args[0],args[1]&0xffffffff,args[2],args[3],args[4],args[5]
            if not 1<=count<=256:error=22
            else:
                name=bytes(self.read(pointer,count)).split(b'\0',1)[0].decode('utf8','replace');event.update(name=name)
                oid=self.SYSTEM_VERSION_COMPAT_OID if name=='kern.system_version_compat' else (self.sysctl_named().get(name) or (None,))[0]
                if self.sysctl_absent(name):error=2 # ENOENT, also for the one-call API.
                else:
                    if oid is None:raise ValueError(f'sysctlbyname {name!r} is not implemented; no value was synthesized')
                    error=self.sysctl(tuple(oid),old,length_pointer,new,new_length)
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==366: # bsdthread_register(thread_start,wqthread,pthread_size,data,data_size,dispatch_offset)
            if self.thread_registration is not None:
                event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            # Recorded for a future scheduler. Returning 0 claims no kernel pthread features,
            # which is true: this kernel cannot create threads or workqueue threads yet.
            self.thread_registration=dict(threadStart=hex(args[0]),workqueueThread=hex(args[1]),pthreadSize=args[2],data=hex(args[3]),dataSize=args[4],dispatchOffset=args[5])
            event.update(returnValue=0);self.bsd_finish(pc,0);return
        if number==74: # mprotect(address,length,protection), enforced by the CPU emulator.
            address,length,protection=args[0],args[1],args[2]&0xffffffff
            if address&(self.PAGE-1) or protection&~7:error=22
            else:
                end=(address+length+self.PAGE-1)&~(self.PAGE-1)
                hit=self.allocations.containing(address) or (self.allocations.containing(address-1) if end==address and address else None)
                owner=hit[0] if hit is not None and end<=hit[0]+hit[1] else None
                if owner is None:
                    raise ValueError(f'mprotect outside guest Mach VM allocations is not implemented: {address:#x}+{length:#x}')
                if protection&self.max_protections.get(owner,7)!=protection:error=13 # EACCES: KERN_PROTECTION_FAILURE
                else:
                    if end>address:self.set_protection(address,end-address,protection)
                    error=0
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==545: # proc_info_extended_id; XNU proc_info.c, proc_pidpath_audittoken's real wrapper.
            call,pid,flavor,flags=args[0]&0xffffffff,args[1]&0xffffffff,args[2]&0xffffffff,args[3]&0xffffffff
            if flags&3==3:
                event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            if flags&~3:raise ValueError(f'proc_info_extended_id flags {flags:#x} are not implemented')
            if call!=2:raise ValueError(f'proc_info_extended_id call {call} is not implemented')
            # The existing task audit token and UNIQIDENTIFIERINFO use version
            # 1 and the actual task PID as unique ID. Reject stale identities;
            # never query unrelated host tasks or ignore the comparison.
            known=pid==self.guest_pid or pid in getattr(self,'other_task_paths',{})
            if not known or flags==1 and args[4]!=1 or flags==2 and args[4]!=pid:
                event.update(returnValue=3);self.bsd_finish(pc,3,True);return
            event.update(identityFlags=flags,identityChecked=bool(flags))
            args=[call,pid,flavor,args[5],args[6],args[7]];number=336
        if number==336: # proc_info(call,pid,flavor,arg,buffer,size)
            call,pid,flavor,buffer,size=args[0]&0xffffffff,args[1]&0xffffffff,args[2]&0xffffffff,args[4],args[5]&0xffffffff
            if call == 2 and flavor == 19:  # PROC_PIDARCHINFO
                error, architecture = self.process_architecture(pid, size)
                if not error:
                    if not self.writable_pointer(buffer, 8):
                        error = 14
                    else:
                        self.machine.mem_write(buffer, architecture)
                event.update(returnValue=error or 8)
                self.bsd_finish(pc, error or 8, bool(error))
                return
            if call==2 and flavor==27 and pid==self.guest_pid:
                # PROC_PIDLISTDYNKQUEUES returns the total number of actual
                # dynamic workloops, even when the buffer holds fewer IDs.
                error=12 if buffer and size<8 else 22 if not buffer and size else 0
                ids=list(getattr(getattr(self,'kqueue',None),'workloops',{}))[:128*1024]
                data=struct.pack('<'+str(min(len(ids),size//8))+'Q',*ids[:size//8]) if buffer else b''
                if not error and data and not self.writable_pointer(buffer,len(data)):error=14
                if not error and data:self.machine.mem_write(buffer,data)
                event.update(returnValue=error or len(ids));self.bsd_finish(pc,error or len(ids),bool(error));return
            if call==2 and flavor==11 and pid==0:
                # proc_pidpathinfo: PID 0 has no executable vnode. Apply the
                # API's buffer checks before reporting that absent image.
                error=12 if size<1024 else 84 if size>4096 else 3
                event.update(returnValue=error);self.bsd_finish(pc,error,True);return
            if call==8 and pid!=self.guest_pid:
                # No cross-task memorystatus subsystem. Report the
                # CONFIG_MEMORYSTATUS-disabled result from proc_info.c,
                # rather than invent another task's dirty flags.
                event.update(returnValue=45);self.bsd_finish(pc,45,True);return
            if call==9 and flavor>0:
                # This runtime exports rusage_info_v0 only. Like XNU's
                # version check, unsupported versions fail with EINVAL.
                event.update(returnValue=22);self.bsd_finish(pc,22,True);return
            if call==2 and flavor==25:
                # PROC_PIDEXITREASONBASICINFO (proc_info_private.h). XNU
                # permits the parent, including for a zombie, and returns
                # ENOENT when no OS_REASON object was attached. This
                # runtime does not create OS_REASON objects on child exit.
                from arm64_codesign import executable_of
                error=22 if size<24 else 0
                if not error:
                    try:
                        if pid!=self.guest_pid and executable_of(pid) is None:raise FileNotFoundError()
                        with open(f'/proc/{pid}/stat') as stream:fields=stream.read().rsplit(')',1)[1].split()
                    except OSError:error=3
                    else:error=2 if int(fields[1])==self.guest_pid else 13
                event.update(returnValue=error);self.bsd_finish(pc,error,True);return
            if call==2 and flavor==30:
                # PROC_PIDPLATFORMINFO returns the platform actually
                # recorded by the executable's LC_BUILD_VERSION.
                from arm64_codesign import executable_of
                from arm64_process import binary_platform
                path=self.main_path if pid==self.guest_pid else executable_of(pid)
                if size<4:error=22
                elif not path or not os.path.exists(f'/proc/{pid}'):error=3
                elif not self.writable_pointer(buffer,4):error=14
                else:
                    platform=binary_platform(path)
                    if platform is None:raise ValueError('PROC_PIDPLATFORMINFO for an image without LC_BUILD_VERSION is not implemented')
                    self.machine.mem_write(buffer,struct.pack('<I',platform));error=0
                event.update(returnValue=error or 4);self.bsd_finish(pc,error or 4,bool(error));return
            if call==1:  # PROC_INFO_CALL_LISTPIDS; pid is the selector, flavor its argument.
                from arm64_guest_processes import list_pids
                value,error=list_pids(self,pid,flavor,buffer,size)
                event.update(returnValue=error or value,processListType=pid)
                self.bsd_finish(pc,error or value,bool(error));return
            if call==8 and flavor==1 and pid==self.guest_pid: # PROC_INFO_CALL_DIRTYCONTROL, PROC_DIRTYCONTROL_TRACK: xnu memorystatus_dirty_track, as real libxpc's xpc_transactions_enable asks.
                # Kept and never acted on: no one here exits a clean process, which is the only thing tracking permits. memorystatus_validate_track_flags's rules, in its order.
                flags=args[3]&0xffffffff
                error=22 if (flags&2 and not flags&1) or (flags&8 and not flags&1) or (flags&4 and flags&0x10) or (flags&0x14 and not flags&2) else 0
                if not error:self.dirty_tracking=getattr(self,'dirty_tracking',0)|flags
                event.update(returnValue=error,flags=hex(flags));self.bsd_finish(pc,error,bool(error));return
            if call==8 and flavor==2 and pid==self.guest_pid: # PROC_DIRTYCONTROL_SET: memorystatus_dirty_set. Not tracked is EINVAL.
                error=0 if getattr(self,'dirty_tracking',0)&1 else 22
                if not error:self.process_dirty=bool(args[3]&0xffffffff)
                event.update(returnValue=error,dirty=args[3]&0xffffffff);self.bsd_finish(pc,error,bool(error));return
            if call==8 and flavor==3 and pid==self.guest_pid: # PROC_DIRTYCONTROL_GET: memorystatus_dirty_get. PROC_DIRTY_TRACKED 1, ALLOWS_IDLE_EXIT 2, IS_DIRTY 4, LAUNCH_IS_IN_PROGRESS 8.
                tracking=getattr(self,'dirty_tracking',0)
                value=(tracking&1)|(tracking&2)|(4 if tracking&1 and getattr(self,'process_dirty',False) else 0)|(tracking&8)
                event.update(returnValue=value);self.bsd_finish(pc,value,False);return
            if call==5 and flavor==2: # PROC_INFO_CALL_SETCONTROL, PROC_SELFSET_THREADNAME: xnu bsd/kern/proc_info.c proc_setcontrol.
                if pid!=self.guest_pid:error=22 # EINVAL
                elif size>63:error=63 # ENAMETOOLONG: buffersize > MAXTHREADNAMESIZE-1
                else:
                    try:name=bytes(self.read(buffer,size)) if size else b''
                    except (ValueError,UcError):error=14 # EFAULT: copyin failed
                    else:
                        # bsd_setthreadname on the calling thread; this kernel keeps the name per guest thread.
                        self.thread_names=getattr(self,'thread_names',{});self.thread_names[getattr(self,'current',0)]=name.split(bytes(1))[0].decode('utf8','replace');error=0
                event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
            if call==2 and flavor==11 and (pid==self.guest_pid or pid in getattr(self,'other_task_paths',{})): # PROC_PIDPATHINFO, proc_pidpath's call. xnu bsd/kern/proc_info.c proc_pidinfo, proc_pidpathinfo.
                # Size checks first: under MAXPATHLEN is ENOMEM, over 4*MAXPATHLEN is EOVERFLOW. The whole buffer is copied out, zero after the path.
                # Another task's path: only a parent or child, as they are the only tasks one guest can know of. Measured asker: a real XPC service, about its client.
                path=self.main_path if pid==self.guest_pid else self.other_task_paths[pid]
                text=(path or '').encode()+b'\0'
                if not path:raise ValueError('PROC_PIDPATHINFO before the main executable is known')
                error=12 if size<1024 else 84 if size>4096 else 63 if len(text)>size else 14 if not self.writable_pointer(buffer,size) else 0
                if not error:self.machine.mem_write(buffer,text.ljust(size,bytes(1)))
                event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
            if call==2 and flavor==2 and pid==self.guest_pid: # PROC_PIDTASKALLINFO, for a run whose process wrapper holds the older IPCKernel.bsd_trap, which a reload cannot replace; arm64_ipc answers it on a fresh run. Same bytes.
                if size<232:error=22
                elif not self.writable_pointer(buffer,232):error=14
                else:
                    name=os.path.basename(self.main_path or '').encode();start_sec,start_ns=divmod(self.__dict__.get('task_start_ns',0),1000000000)
                    live=sum(1 for t in self.threads.values() if t.state!='exited');running=sum(1 for t in self.threads.values() if t.state in ('running','runnable'))
                    data=struct.pack('<12I16s32s5Ii2Q',0x10,2,0,self.guest_pid,self.guest_ppid,os.geteuid(),os.getegid(),os.getuid(),os.getgid(),os.geteuid(),os.getegid(),0,name[:15],name[:31],2+len(self.files),self.guest_pgid,0,0xffffffff,0,0,start_sec,start_ns//1000)
                    data+=struct.pack('<6Q12i',self.mapped_bytes,self.mapped_bytes,0,0,0,0,0,0,0,0,0,0,0,0,0,live,running,31)
                    self.machine.mem_write(buffer,data);error=0
                event.update(returnValue=error);self.bsd_finish(pc,232 if not error else error,bool(error));return
            if call==9 and flavor==0 and pid==self.guest_pid: # proc_pid_rusage, RUSAGE_INFO_V0, numbers and layout from memory of libproc and sys/resource.h: uuid, then ten u64. Measured asker: real IDEKit, r71.
                # Mapped bytes stand in for resident and footprint, as in PROC_PIDTASKALLINFO above. Times, wakeups, pageins and wired are not kept here, so they read 0. The buffer has no size argument in this call.
                if not self.writable_pointer(buffer,96):error=14
                else:
                    self.machine.mem_write(buffer,bytes(16)+struct.pack('<10Q',0,0,0,0,0,0,self.mapped_bytes,self.mapped_bytes,0,0));error=0
                event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
            needed={17:56,13:64,20:40}.get(flavor)
            if call!=2 or needed is None or pid!=self.guest_pid:raise ValueError(f'proc_info call={call} pid={pid} flavor={flavor} is not implemented; no value was synthesized')
            if size<needed:error=22
            elif not self.writable_pointer(buffer,needed):error=14
            else:
                if flavor==17: # PROC_PIDUNIQIDENTIFIERINFO: image UUID, unique id, parent id, versions, reserved.
                    data=self.main_uuid()+struct.pack('<QQiiQQ',self.guest_pid,self.guest_ppid,1,0,0,0)
                elif flavor==20: # PROC_PIDCOALITIONINFO: xnu proc_pidcoalitioninfo bzero()s the 40 bytes, then task_coalition_ids
                    data=bytes(40) # gives 0 for each coalition the task is not in; this kernel has no coalitions (Darling xnu bsd/kern/proc_info.c, osfmk/kern/coalition.c:1403).
                else: # PROC_PIDT_SHORTBSDINFO: pid, ppid, pgid, status (SRUN), name, flags, uid, gid, ruid, rgid, svuid, svgid, reserved.
                    name=os.path.basename(self.main_path or '').encode('utf8')[:15]
                    data=struct.pack('<IIII16sIIIIIIII',self.guest_pid,self.guest_ppid,self.guest_pgid,2,name,0,os.geteuid(),os.getegid(),os.getuid(),os.getgid(),os.geteuid(),os.getegid(),0)
                self.machine.mem_write(buffer,data);error=0
            event.update(returnValue=error);self.bsd_finish(pc,needed if not error else error,bool(error));return
        if number==97: # socket(domain,type,protocol): this kernel has no socket layer.
            domain,kind=args[0]&0xffffffff,args[1]&0xffffffff
            # AF_UNIX only, and no network family: 1,1 is real Security's check_system_keychain 0x184f6c6dc, r73, which logs "Can't get socket" and carries on at 0x184f6c770.
            if (domain,kind) not in ((1,2),(1,1)):raise ValueError(f'socket domain={domain} type={kind} is not implemented')
            event.update(returnValue=47);self.bsd_finish(pc,47,True);return # EAFNOSUPPORT
        if number==479: # openbyid_np(fsid,objid,oflags): xnu vfs_syscalls.c, open by volume and file id. Only ids this kernel handed out (a binary's,
            # in a responsibility attribution) are known; anything else is ENOENT. Read-only opens only.
            fsid=struct.unpack('<2I',bytes(self.read(args[0],8)));objid=struct.unpack('<Q',bytes(self.read(args[1],8)))[0];flags=args[2]&0xffffffff # fsobj_id_t *: by pointer (real responsibility_identity_open_binary_fd passes sp)
            event.update(fsid=list(fsid),objid=objid,flags=hex(flags))
            from arm64_file_identity import enabled,resolve,object_id
            if enabled():
                try:guest,host=resolve(self,fsid,objid)
                except OSError as error:return self.bsd_return(pc,event,0,{116:70,95:45}.get(error.errno,error.errno))
            else:host=self.__dict__.get('file_ids',{}).get((fsid[0],objid))
            if host is None:event.update(returnValue=2);self.bsd_finish(pc,2,True);return
            if flags&3:raise ValueError(f'openbyid_np for writing ({flags:#x}) is not implemented')
            try:
                if not stat.S_ISREG(os.lstat(host).st_mode):return self.bsd_return(pc,event,0,2)
                handle=os.fdopen(os.open(host,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW),'rb')
                if enabled() and object_id(host,os.fstat(handle.fileno()),descriptor=handle.fileno())!=objid:
                    handle.close();return self.bsd_return(pc,event,0,70) # The name changed after the handle lookup.
            except OSError as error:return self.bsd_return(pc,event,0,self.DARWIN_ERRNO.get(error.errno,error.errno))
            descriptor=self.lowest_descriptor()
            self.files[descriptor]=dict(path=guest if enabled() else host,host=host,directory=False,position=0,handle=handle,cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
            event.update(returnValue=descriptor);self.bsd_finish(pc,descriptor,False);return
        if number==381: # __mac_syscall(policy,call,arg): this kernel has no MAC policies.
            policy=self.c_string(args[0]);call=args[1]&0xffffffff
            # An explicit compatibility diagnostic for trusted fixtures. A caller
            # that requires a real sandbox must see the unsupported policy
            # before any emulated success path. This cannot isolate the caller.
            if policy=='Sandbox' and call==0 and os.environ.get('LUMENWING_REJECT_UNSUPPORTED_SANDBOX')=='1':
                event.update(policy=policy,call=call,returnValue=103,note='sandbox profile unavailable')
                self.bsd_finish(pc,103,True);return
            if policy=='Sandbox' and os.environ.get('LUMENWING_FILE_EXTENSIONS')=='1':
                from arm64_file_extensions import syscall
                result=syscall(self,call,args[2],event)
                if result is not None:
                    value,error=result;event.update(policy=policy,call=call,returnValue=error or value)
                    self.bsd_finish(pc,error or value,bool(error));return
            if policy=='Sandbox' and call==12 and (os.environ.get('LUMENWING_SIM_PROCESSES')=='1' or os.environ.get('LUMENWING_SANDBOX_UNSANDBOXED')=='1'):
                # libsystem_sandbox's sandbox_passthrough_access takes {fd, mode}.
                # CFPreferences/cfprefsd use 0x102 to check the parent of an open preference
                # file before saving. Apply the same writable-view checks to native Xcode.
                try:descriptor,mode=struct.unpack('<qQ',bytes(self.read(args[2],16)))
                except (ValueError,UcError):return self.bsd_return(pc,event,0,14)
                event.update(policy=policy,call=call,descriptor=descriptor,mode=hex(mode))
                if mode!=0x102:return self.bsd_return(pc,event,0,45)
                entry=self.files.get(descriptor)
                if entry is None:return self.bsd_return(pc,event,0,9)
                if entry.get('eventonly') or entry.get('pipe') or not entry.get('host'):
                    return self.bsd_return(pc,event,0,9)
                target=self.writable_host(entry['path'])
                host=os.path.realpath(entry['host'])
                root=self.__dict__.get('writable_root')
                if not root or target is None or os.path.realpath(target)!=host or not host.startswith(root+os.sep):
                    return self.bsd_return(pc,event,0,30)
                directory=host
                if not entry['directory']:
                    handle=entry.get('handle')
                    if handle is None:return self.bsd_return(pc,event,0,9)
                    try:
                        opened=os.fstat(handle.fileno())
                        current=os.stat(host)
                    except OSError as error:
                        return self.bsd_return(pc,event,0,self.DARWIN_ERRNO.get(error.errno,error.errno))
                    if not stat.S_ISREG(opened.st_mode):return self.bsd_return(pc,event,0,45)
                    if not os.path.samestat(opened,current):return self.bsd_return(pc,event,0,70) # ESTALE
                    directory=os.path.dirname(host)
                return self.bsd_return(pc,event,0,0 if os.access(directory,os.W_OK|os.X_OK) else 13)
            # A real daemon enters its real sandbox at start, and real trustd exits if it cannot (measured: "Failed to enter trustd sandbox"). Real libsandbox compiled its real profile first. This kernel ACCEPTS that one call in a
            # launched child and DOES NOT ENFORCE the profile: entering a sandbox only ever takes rights away, so nothing is granted, but the daemon runs with more access than on a real Mac. Stated in the trace.
            if policy=='Sandbox' and call==0 and os.environ.get('LUMENWING_CHILD_TASK'):
                event.update(policy=policy,call=call,returnValue=0,note='sandbox profile accepted, not enforced')
                self.bsd_finish(pc,0,False);return
            # Opt-in, LUMENWING_SANDBOX_UNSANDBOXED: as on a Mac where the Sandbox is loaded and this process has no profile, a sandbox_check (call 2) passes. ENOPOLICY otherwise; nothing here enforces a sandbox either way.
            if policy=='Sandbox' and call==2 and os.environ.get('LUMENWING_SANDBOX_UNSANDBOXED')=='1':
                # libsystem_sandbox reads the decision through the first word's output pointer;
                # syscall success alone leaves its initial denied value intact. Same ABI as the
                # simulator path below, including EFAULT before writing an inaccessible result.
                try:
                    result,pid,operation=struct.unpack('<3Q',bytes(self.read(args[2],24)))
                    if result and not self.writable_pointer(result,8):raise ValueError('result pointer')
                except (ValueError,UcError):
                    event.update(policy=policy,call=call,returnValue=14);self.bsd_finish(pc,14,True);return
                if result:self.machine.mem_write(result,bytes(8))
                event.update(policy=policy,call=call,pid=pid,operation=self.c_string(operation) if operation else '',
                             returnValue=0,note='sandbox check passes: no profile')
                self.bsd_finish(pc,0,False);return
            # Quarantine call 182: responsibility_get_responsible_audit_token_for_audit_token (real libquarantine 0x1be392748). Argument block, read
            # there: u64 pid, u64 pid version, u64 out-token pointer (the caller's second argument; real tccd passes a zeroed 32-byte audit token),
            # u64 pointer to an out u64, u64 the fourth argument. INFERENCE: nothing here records responsibility, so a process is its own responsible
            # process, as a Mac's is until something sets one; its token is this kernel's own form with that pid and pid version. A pid outside the
            # run is ESRCH. Measured 2026-11-30: real tccd failed with ENOPOLICY and could not attribute SimulatorTrampoline's request.
            if policy=='Quarantine' and call==182 and not struct.unpack_from('<Q',bytes(self.read(args[2]+16,8)))[0]:
                # The attribution form (no out-token): responsibility_get_attribution_for_audittoken (real libquarantine 0x1be3937b0), read 2026-11-30.
                # A 200-byte block of pointers; each buffer has a length word the kernel sets (ERANGE with the needed length when a buffer is short, and
                # libquarantine grows the entitlement buffer and asks again). Filled from the process's real code signature, as csops is: its
                # executable path, signing identifier and XML entitlements; platform-binary; no team id, hosted path or persistent identifier.
                import arm64_codesign
                block=struct.unpack('<25Q',bytes(self.read(args[2],200)))
                pid=block[0]&0xffffffff;target=pid
                path=self.main_path if target==self.guest_pid else getattr(self,'other_task_paths',{}).get(target)
                if path is None:event.update(policy=policy,call=call,pid=pid,returnValue=3);self.bsd_finish(pc,3,True);return
                signed=arm64_codesign.signature(path) or {}
                xml=(signed.get('entitlements') or b'')[8:] # the blob's own 8-byte header is not part of the plist
                def put_text(length_pointer,buffer,data):
                    capacity=struct.unpack('<Q',bytes(self.read(length_pointer,8)))[0]
                    self.machine.mem_write(length_pointer,struct.pack('<Q',len(data)))
                    if len(data)>capacity:return 34
                    if data:self.machine.mem_write(buffer,data)
                    return 0
                error=0
                for length_pointer,buffer,data in ((block[3],block[4],str(path).encode()+bytes(1)),(block[8],block[9],(signed.get('identity') or '').encode()+bytes(1) if signed.get('identity') else b''),
                                                   (block[6],block[7],b''),(block[14],block[15],b''),(block[22],block[23],b''),(block[12],block[13],xml)):
                    if length_pointer:error=put_text(length_pointer,buffer,data) or error
                status=(0x1|0x20000000|0x4000000) if signed else 0
                # The binary's device and file id, read 2026-11-30 from real responsibility_identity_open_binary_fd: openbyid_np(fsid {dev,0}, objid)
                # from identity +112 (block slot 20) and +96 (slot 21), when the byte at +124 (slot 24) is set. The host file's own numbers; openbyid_np
                # below maps them back to this file.
                from arm64_file_identity import object_id
                try:host_stat=os.stat(path);dev,ino=host_stat.st_dev&0x7fffffff,object_id(path,host_stat)
                except OSError:dev=ino=0
                if ino:self.__dict__.setdefault('file_ids',{})[(dev,ino)]=str(path)
                for pointer,value,size in ((block[5],0,8),(block[11],1 if signed else 0,8),(block[17],1,4),(block[18],0,4),(block[19],status,8),(block[20],dev,4),(block[21],ino,8)):
                    if pointer:self.machine.mem_write(pointer,value.to_bytes(size,'little'))
                if block[10]:self.machine.mem_write(block[10],bytes(16))
                if block[16]:self.machine.mem_write(block[16],bytes(32))
                if block[24]:self.machine.mem_write(block[24],bytes((1 if signed else 0,)))
                event.update(policy=policy,call=call,pid=pid,returnValue=error,attribution=True)
                self.bsd_finish(pc,error,bool(error));return
            if policy=='Quarantine' and call==182:
                block=bytes(self.read(args[2],48));pid,version,out_token,out_word,extra=struct.unpack_from('<5Q',block)
                pid&=0xffffffff;known=pid==self.guest_pid or pid in getattr(self,'other_task_paths',{})
                error=0 if known else 3
                import arm64_codesign
                asked=pid;pid=arm64_codesign.responsible_for(pid) # the pid itself until call 181 recorded another
                if not error and out_token:
                    token=list(struct.unpack('<8I',self._audit()));token[5]=pid
                    if pid==asked:token[7]=version&0xffffffff
                    if not self.writable_pointer(out_token,32):error=14
                    else:self.machine.mem_write(out_token,struct.pack('<8I',*token))
                if not error and out_word and self.writable_pointer(out_word,8):self.machine.mem_write(out_word,bytes(8))
                event.update(policy=policy,call=call,pid=pid,returnValue=error)
                self.bsd_finish(pc,error,bool(error));return
            # Call 181, responsibility_set_pid_responsible_for_pid (real libquarantine 0x1be3929bc): {s64 pid, s64 responsible pid}. Call 180,
            # responsibility_get_responsible_for_pid (0x1be392800): {s64 pid, u64 *responsible pid, u64 *unique id, u64 *path length, char *path}.
            # Recorded for the run, where every task's 180 and 182 read it. INFERENCE: who may set it is not read from the kernel extension; real
            # tccd checks its caller's entitlement before it asks, and here root may. Measured 2026-11-30: real simulator-trampoline ended at
            # "failed to set responsibility" because tccd's call 181 was ENOPOLICY.
            if policy=='Quarantine' and call in (180,181):
                import arm64_codesign
                block=struct.unpack('<5q',bytes(self.read(args[2],40))) if call==180 else struct.unpack('<2q',bytes(self.read(args[2],16)))
                pid=block[0]&0xffffffff;paths=getattr(self,'other_task_paths',{})
                known=lambda p:p==self.guest_pid or p in paths
                error=0
                if not known(pid):error=3 # ESRCH
                elif call==181:
                    responsible=block[1]&0xffffffff
                    if not known(responsible):error=3
                    elif os.geteuid():error=1 # EPERM
                    elif not arm64_codesign.set_responsible(pid,responsible):error=45 # no run registry to hold it
                    event.update(responsible=responsible)
                else:
                    responsible=arm64_codesign.responsible_for(pid)
                    path=str(self.main_path if responsible==self.guest_pid else paths.get(responsible) or '').encode()+bytes(1)
                    outputs=[(block[1],struct.pack('<Q',responsible)),(block[2],struct.pack('<Q',responsible))] # unique id: this kernel's own number, the pid
                    if block[3]:
                        capacity=struct.unpack('<Q',bytes(self.read(block[3],8)))[0];outputs.append((block[3],struct.pack('<Q',len(path))))
                        if len(path)>capacity:error=34
                        elif block[4]:outputs.append((block[4],path))
                    for address,data in outputs:
                        if not address:continue
                        if not self.writable_pointer(address,len(data)):error=14
                        else:self.machine.mem_write(address,data)
                event.update(policy=policy,call=call,pid=pid,returnValue=error)
                self.bsd_finish(pc,error,bool(error));return
            # A launched child asking for its own quarantine: it has none, ENOATTR, as libquarantine expects of an unquarantined process. Measured: real iconservicesagent's main takes ENOATTR to mean "start a new one" and exits on anything else, as it did on ENOPOLICY.
            if policy=='Quarantine' and call==84 and os.environ.get('LUMENWING_CHILD_TASK'):
                event.update(policy=policy,call=call,returnValue=93,note='this process has no quarantine')
                self.bsd_finish(pc,93,True);return # ENOATTR
            # And applying a new one to itself, call 87, is accepted and NOT ENFORCED: on a real Mac it marks files this process creates. Nothing here reads quarantine marks. Stated in the trace.
            if policy=='Quarantine' and call==87 and os.environ.get('LUMENWING_CHILD_TASK'):
                event.update(policy=policy,call=call,returnValue=0,note='quarantine accepted, not enforced')
                self.bsd_finish(pc,0,False);return
            if policy=='Sandbox' and call==2 and os.environ.get('LUMENWING_SIM_PROCESSES')=='1':
                # sandbox_check: {u64 *result, pid, operation name, filter type, filter, flags}; result 0 is allowed, 1 denied (read in libsystem_sandbox 0x25b3fdd30-0x25b3fdf5c,
                # 2026-11-30). No task here has a sandbox, so nothing is denied: what a Mac answers for an unsandboxed process. ENOPOLICY read as "denied": real
                # SpringBoard gave up on RunningBoard and real CoreData on its store. Simulator boots only; other runs keep the answer their results were measured with.
                try:
                    result,pid,operation=struct.unpack('<3Q',bytes(self.read(args[2],24)))
                    if result and not self.writable_pointer(result,8):raise ValueError('result pointer')
                except (ValueError,UcError):event.update(policy=policy,call=call,returnValue=14);self.bsd_finish(pc,14,True);return
                if result:self.machine.mem_write(result,bytes(8))
                event.update(policy=policy,call=call,pid=pid,operation=self.c_string(operation) if operation else '',returnValue=0)
                self.bsd_finish(pc,0,False);return
            event.update(policy=policy,call=call,returnValue=103)
            import arm64_scout
            if arm64_scout.enabled():arm64_scout.note(self,'mac policy',f'{policy} call {call}','errno 103 (ENOPOLICY)',pc) # silent until now: no stop, so never listed
            self.bsd_finish(pc,103,True);return # ENOPOLICY
        if number==339: # fstat64(descriptor,buffer): captured output streams behave as pipes.
            descriptor,buffer=args[0]&0xffffffff,args[1]
            if descriptor not in (1,2):error=9 # EBADF
            elif not self.writable_pointer(buffer,144):error=14
            else:
                data=bytearray(144);struct.pack_into('<H',data,4,0o010600);struct.pack_into('<H',data,6,1) # S_IFIFO|0600, one link.
                struct.pack_into('<Q',data,8,descriptor);struct.pack_into('<i',data,112,4096) # Inode, st_blksize.
                self.machine.mem_write(buffer,bytes(data));error=0
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==116: # gettimeofday(timeval,timezone,mach_absolute): real host wall time.
            timeval,zone,absolute=args[0],args[1],args[2];now=guest_time.time_ns()
            for pointer in (p for p in (timeval,zone,absolute) if p):
                if not self.writable_pointer(pointer,8):
                    event.update(returnValue=14);self.bsd_finish(pc,14,True);return
            if timeval:self.machine.mem_write(timeval,struct.pack('<qi4x',now//1000000000,(now//1000)%1000000))
            if zone:self.machine.mem_write(zone,bytes(8)) # UTC with no daylight rule.
            if absolute:self.machine.mem_write(absolute,struct.pack('<Q',guest_time.mach_ticks()))
            event.update(returnValue=0);self.bsd_finish(pc,0);return
        if number==165: # quotactl(path, cmd, id, addr), number from memory of syscalls.master. Measured asker: r75, after real Next on the new project form, on the way to the real in-process save panel. This kernel keeps no disk quotas on any volume: ENOTSUP, as for a volume without them.
            event.update(returnValue=45);self.bsd_finish(pc,45,True);return
        if number==322: # iopolicysys(cmd,param), number from memory of syscalls.master: _iopol_param_t {scope, type, policy}, IOPOL_CMD_GET 0, SET 1. Measured asker: real DesktopServicesPriv, under real NSLocalSavePanel, r75. This kernel schedules no I/O, so a policy is kept and read back and changes nothing.
            command=args[0]&0xffffffff
            # Read in xnu bsd/sys/resource.h: IOPOL_CMD_GET 1, IOPOL_CMD_SET 2. The note above, from memory, had these wrong, so r75 and r76 stored a real GET as a SET. Real lsd's _LSServerMain sets type 9, real setiopolicy_np.
            if command not in (1,2):raise ValueError(f'iopolicysys command {command} is not implemented')
            if not self.writable_pointer(args[1],12):
                event.update(returnValue=14);self.bsd_finish(pc,14,True);return
            scope,kind,policy=struct.unpack('<iii',bytes(self.read(args[1],12)))
            policies=self.__dict__.setdefault('io_policies',{})
            # IOPOL_SCOPE_THREAD is local to the calling thread, not the process. Sharing it let
            # a background reader restore DEFAULT while NSFileCoordinator's main thread held OFF,
            # triggering its materializationOffState assertion during Xcode Save (2026-12-09).
            key=(scope,self.current.ident if scope==1 else None,kind)
            if command==2:policies[key]=policy
            else:
                policy=policies.get(key,0) # IOPOL_DEFAULT
                self.machine.mem_write(args[1]+8,struct.pack('<i',policy))
            event.update(returnValue=0,scope=scope,io_type=kind,policy=policy);self.bsd_finish(pc,0,False);return
        if number in (268,269,270): # sem_open(name,oflag,mode,value), sem_close(sem), sem_unlink(name). Measured asker: real lsd's _LSServerMain, which opens com.apple.lsd.firstboot to learn whether first-boot work was done since this boot. Waiting and posting (271, 272, 273) stop by name: nothing has asked. Names are per process here: one real asker so far.
            semaphores=self.__dict__.setdefault('named_semaphores',{});opened=self.__dict__.setdefault('open_semaphores',{})
            if number==269:
                if opened.pop(args[0],None) is None:
                    event.update(returnValue=22);self.bsd_finish(pc,22,True);return # EINVAL
                event.update(returnValue=0);self.bsd_finish(pc,0,False);return
            name=self.c_string(args[0]);event.update(path=name)
            if number==270:
                if name not in semaphores:
                    event.update(returnValue=2);self.bsd_finish(pc,2,True);return # ENOENT
                del semaphores[name];event.update(returnValue=0);self.bsd_finish(pc,0,False);return
            oflag=args[1]&0xffffffff
            if oflag&~0xa00:raise ValueError(f'sem_open flags {oflag:#x} are not implemented: {name}')
            if name not in semaphores:
                if not oflag&0x200: # O_CREAT
                    event.update(returnValue=2);self.bsd_finish(pc,2,True);return # ENOENT
                semaphores[name]=args[3]&0xffffffff
            elif oflag&0x800: # O_EXCL
                event.update(returnValue=17);self.bsd_finish(pc,17,True);return # EEXIST
            handle=self.__dict__.get('next_semaphore',0x1000);self.next_semaphore=handle+8;opened[handle]=name
            event.update(returnValue=handle);self.bsd_finish(pc,handle,False);return
        if number in (501,522): # necp_open(flags), necp_session_open(flags), xnu bsd/net/necp_client.c. This kernel has no network policy layer and no network path: ENOTSUP.
            event.update(returnValue=45);self.bsd_finish(pc,45,True);return
        if number in (502,523): # necp_client_action(necp_fd,...), necp_session_action(necp_fd,...), xnu bsd/net/necp_client.c:6524: necp_find_fd_data returns EBADF on -1/unopened fd and EINVAL on a non-NECP fd (r91).
            err=22 if (args[0]&0xffffffff) in self.files else 9
            event.update(action=args[1]&0xffffffff,returnValue=err);self.bsd_finish(pc,err,True);return
        if number==500: # getentropy(buffer,size): real host randomness; the kernel limit is 256 bytes.
            buffer,size=args[0],args[1]
            if size>256:error=22
            elif size and not self.writable_pointer(buffer,size):error=14
            else:
                if size:self.machine.mem_write(buffer,os.urandom(size))
                error=0
            event.update(returnValue=error,size=size);self.bsd_finish(pc,error,bool(error));return
        if number==75: # madvise(address,length,behaviour)
            address,length,behaviour=args[0],args[1],args[2]&0xffffffff
            event.update(behaviour=behaviour)
            if behaviour==11: # MADV_ZERO really zeroes, so unlike the advice below it must act.
                error=self.madvise_zero(address,length)
                event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
            # NORMAL, RANDOM, SEQUENTIAL, WILLNEED, DONTNEED, FREE, FREE_REUSABLE, FREE_REUSE, CAN_REUSE. All are advice about
            # paging: keeping the contents and the host pages is permitted, so this kernel acts on none of them.
            if behaviour not in (0,1,2,3,4,5,7,8,9):raise ValueError(f'madvise behaviour {behaviour} is not implemented')
            # madvise_sanitize asks vm_sanitize_addr_size for no alignment check, so xnu widens to whole pages; only wrapping is EINVAL.
            last=address+length;end=(last+self.PAGE-1)&~(self.PAGE-1);cursor=address&~(self.PAGE-1)
            if length and end>=1<<64:error=22 # EINVAL
            elif not cursor and length and behaviour in (5,7):error=22 # MADV_FREE, MADV_FREE_REUSABLE at page zero, refused under __arm64__.
            else:
                for first,last,_ in self._overlapping_regions(cursor,end): # usually one mapping covers it
                    if first<=cursor:cursor=max(cursor,last+1)
                    else:break
                if cursor<end:
                    for first,last in sorted(self.claimed()):
                        if first<=cursor<last:cursor=last
                error=0 if cursor>=end else 12 # ENOMEM: part of the range is not mapped.
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==228: # fgetattrlist
            import arm64_file_metadata as metadata
            descriptor=args[0]&0xffffffff
            event.update(descriptor=descriptor)
            entry=self.files.get(descriptor)
            error=9 if entry is None else metadata.answer(self,args,event,entry=entry)
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==220:
            answer=getattr(self,'answer_getattrlist',None)
            if answer is not None and answer(pc):return
            import arm64_file_metadata as metadata
            error=metadata.answer(self,args,event)
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number==483: # csrctl: virtual policy has active config 0 (no relaxations).
            operation,address,size=args[0]&0xffffffff,args[1],args[2]
            event.update(operation=operation)
            if operation not in (0,1):raise ValueError(f'csrctl operation {operation} is not implemented')
            if not address or size!=4:error=22 # kern_csr.c syscall wrapper validation.
            elif operation==0:
                try:mask=struct.unpack('<I',bytes(self.read(address,4)))[0];error=0 if mask==0 else 1
                except (UcError,ValueError):error=14
            elif not self.writable_pointer(address,4):error=14
            else:self.machine.mem_write(address,bytes(4));error=0
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return

        if number in (169,170) and os.environ.get('LUMENWING_CODESIGN')=='1': # csops from the executable's real code signature (arm64_codesign)
            pid,operation,address,size=args[0]&0xffffffff,args[1]&0xffffffff,args[2],args[3]
            event.update(operation=operation,pid=pid);error=0
            import arm64_codesign
            target=self.guest_pid if pid==0 else pid
            path=self.main_path if target==self.guest_pid else arm64_codesign.executable_of(target)
            if number==170 and not args[4]:error=22
            elif path is None:error=3 # ESRCH: no such task in this run
            elif number==170:
                try:token=struct.unpack('<8I',bytes(self.read(args[4],32)))
                except (UcError,ValueError):error=14
                else:
                    if token[5]!=target:error=3
            signed=arm64_codesign.signature(path) if not error else None
            if not error:
                # CS_VALID|CS_SIGNED|CS_PLATFORM_BINARY for a signed Apple executable (this kernel loads only Apple's), 0 for an unsigned one. INFERENCE:
                # the hardened-runtime and other flags a real kernel adds per binary are not derived here.
                status=(0x1|0x20000000|0x4000000) if signed else 0
                if operation==0: # CS_OPS_STATUS
                    if address:
                        if not self.writable_pointer(address,4):error=14
                        else:self.machine.mem_write(address,struct.pack('<I',status))
                elif operation==10: # CS_OPS_BLOB. XNU kern_proc.c csops_copy_token.
                    error=arm64_codesign.copy_signature_blob(self,signed,address,size)
                elif operation in (7,16,11): # CS_OPS_ENTITLEMENTS_BLOB, CS_OPS_DER_ENTITLEMENTS_BLOB, CS_OPS_IDENTITY
                    if not signed:error=22
                    else:
                        if operation==11:
                            text=(signed['identity'] or '').encode()+bytes(1);blob=struct.pack('>II',0,8+len(text))+text # fake header (magic 0) + identifier, kern_proc.c
                        else:
                            blob=signed['entitlements' if operation==7 else 'der']
                            simulator_root=getattr(self,'trusted_simulator_entitlements_root',None)
                            if operation==7 and simulator_root and (number!=170 or token[7]==1):
                                # iOS simulator roles are embedded separately from the
                                # macOS code-signing blob in the installed Apple package.
                                try:
                                    owned=target==self.guest_pid or os.getpgid(target)==os.getpgrp()
                                except OSError:
                                    owned=False
                                if owned:
                                    blob=arm64_codesign.simulator_xml_entitlements(path,simulator_root) or blob
                        if blob is None:
                            # No such blob: xnu copies out an empty fake header (magic 0, length 8).
                            blob=struct.pack('>II',0,8)
                        if size<8:error=34 # ERANGE
                        elif len(blob)>size:
                            # Too small: the header alone, so the caller learns the length, and ERANGE (kern_proc.c).
                            if not self.writable_pointer(address,8):error=14
                            else:self.machine.mem_write(address,blob[:8]);error=34
                        elif not self.writable_pointer(address,len(blob)):error=14
                        else:self.machine.mem_write(address,blob)
                elif operation==5: # CS_OPS_CDHASH: the 20 bytes that identify the code, from its own CodeDirectory.
                    digest=arm64_codesign.cdhash(path)
                    if digest is None:error=22
                    elif size!=20:error=22
                    elif not self.writable_pointer(address,20):error=14
                    else:self.machine.mem_write(address,digest)
                elif operation==14:error=22 # CS_OPS_TEAMID: Apple platform binaries carry no team id
                elif operation==17:
                    # A parsed CodeDirectory does not establish an AMFI
                    # validation category. This runtime has no trust-cache /
                    # certificate classifier; do not invent PLATFORM status.
                    error=45 if signed else 22
                elif operation==6: # CS_OPS_PIDOFFSET: the executable's offset in its file, u64 (a fat slice's offset). Asked by real tccd.
                    offset=arm64_codesign.slice_offset(path)
                    if size<8:error=34
                    elif not self.writable_pointer(address,8):error=14
                    else:self.machine.mem_write(address,struct.pack('<Q',offset))
                else:raise ValueError(f'csops operation={operation} is not implemented (LUMENWING_CODESIGN)')
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return
        if number in (169,170): # csops / csops_audittoken; kern_proc.c validation order.
            pid,operation,address,size=args[0]&0xffffffff,args[1]&0xffffffff,args[2],args[3]
            event.update(operation=operation)
            if number==170 and not args[4]:error=22 # wrapper rejects NULL token before proc lookup.
            elif pid not in (0,self.guest_pid):error=3 # This virtual process table contains only self.
            else:
                error=0
                if number==170:
                    try:token=struct.unpack('<8I',bytes(self.read(args[4],32)))
                    except (UcError,ValueError):error=14
                    else:
                        if token[5]!=self.guest_pid or token[7]!=1:error=3
                if not error:
                    if operation in (7,16):error=22 # Neither CS_VALID nor CS_DEBUGGED is set.
                    # CS_OPS_IDENTITY, CS_OPS_TEAMID, kern_proc.c: under 8 bytes is ERANGE, then the same flags. CS_OPS_STATUS here says not valid, so giving an identity would contradict it.
                    # Known difference: a real signed app is valid and answers with its identity, and real Xcode's binary does carry one.
                    elif operation in (11,14):error=34 if size<8 else 22
                    elif operation!=0:raise ValueError(f'csops operation={operation} is not implemented')
                    elif address:
                        # CS_OPS_STATUS ignores usersize and permits NULL useraddr.
                        if not self.writable_pointer(address,4):error=14
                        else:self.machine.mem_write(address,bytes(4))
            event.update(returnValue=error);self.bsd_finish(pc,error,bool(error));return

        if number!=48:raise ValueError(f'Unsupported BSD syscall {number}')
        how,pointer,old_pointer=args[:3];old=self.signal_mask;error=0;new=old
        if pointer:
            try:mask=struct.unpack('<I',bytes(self.read(pointer,4)))[0]
            except (ValueError,UcError):error=14
            if not error:
                mask&=~((1<<8)|(1<<16)) # SIGKILL/SIGSTOP cannot be blocked.
                if how==1:new=old|mask
                elif how==2:new=old&~mask
                elif how==3:new=mask
                else:error=22
        if not error and old_pointer and not self.writable_pointer(old_pointer,4):error=14
        if not error:
            self.signal_mask=new
            if old_pointer:self.machine.mem_write(old_pointer,struct.pack('<I',old))
        event.update(returnValue=error,oldMask=old,newMask=self.signal_mask)
        self.bsd_finish(pc,error,bool(error))
    def record(self,event):
        """Keep the newest traps: a busy guest must not fail because its trace is full."""
        if len(self.events)>=4096:
            del self.events[:2048];self.events_dropped+=2048
        self.events.append(event)
    # O_NONBLOCK, O_NOFOLLOW, O_NOCTTY, O_DIRECTORY, O_CLOEXEC, O_CLOFORK are meaningful or harmless on a read-only view.
    OPEN_FLAGS=0x4|0x100|0x8000|0x20000|0x100000|0x1000000|0x8000000|0x20000000|0x40000000 # 0x8000000 O_CLOFORK. 0x40000000 O_EXEC, with O_DIRECTORY that is O_SEARCH (bsd/sys/fcntl.h). 0x20000000 O_NOFOLLOW_ANY, checked in open_path. 0x8000 O_EVTONLY.
    OPEN_FLAGS=OPEN_FLAGS|0x200000 # O_SYMLINK: the final link itself, for the event-only form below.
    @staticmethod
    def stat_bytes(info,host=None,follow=True,descriptor=None):
        """Darwin's 144-byte struct stat, with 64-bit inodes, from a real host stat result."""
        def timespec(ns):return struct.pack('<qq',ns//1000000000,ns%1000000000)
        from arm64_file_identity import object_id
        return (struct.pack('<iHHQIIi4x',info.st_dev&0x7fffffff,info.st_mode,min(info.st_nlink,65535),object_id(host,info,follow,descriptor),info.st_uid,info.st_gid,0)+
                timespec(info.st_atime_ns)+timespec(info.st_mtime_ns)+timespec(info.st_ctime_ns)+timespec(info.st_ctime_ns)+
                struct.pack('<qqiIIi2q',info.st_size,info.st_blocks,info.st_blksize,0,0,0,0,0))
    def bsd_mmap(self,args,event):
        """BSD mmap197: anonymous memory and readable regular files.

        Constants/validation: xnu bsd/sys/mman.h, kern_mman.c and libsyscall's
        wrappers/unix03/mmap.c. Other forms stop before modifying mappings.
        A file mapping shows the host file itself, paged in on demand. Writable MAP_SHARED on a
        read-write descriptor in the guest's writable home uses the shared host backing.
        """
        import stat
        address,length,protection,flags,descriptor,offset=args[:6]
        protection&=0xffffffff;flags&=0xffffffff;descriptor&=0xffffffff
        anonymous=bool(flags&0x1000);fixed=bool(flags&0x10)
        event.update(flags=hex(flags),protection=protection,descriptor=descriptor,offset=offset)
        # MAP_RESILIENT_MEDIA 0x4000 (kern_mman.c): zero-fill pages whose backing store fails to page in. Here the file is read in full up front, so nothing can fail later.
        # MAP_RESILIENT_CODESIGN 0x2000, name from memory of mman.h: tolerate pages that fail code signing. Nothing here enforces code signing, so it changes nothing.
        # MAP_NOCACHE is a VM paging policy. This runtime has no guest
        # page cache; the mapping still exposes the file's actual bytes.
        # Linux may cache its backing file independently.
        if flags&0x400:event['noGuestPageCache']=True
        # MAP_NORESERVE 0x40: no swap reservation. xnu accepts it and has no reservation to skip, so it changes nothing.
        # Measured asker 2026-12-05: real clang 21 -cc1 mapping its source file (LLVM MemoryBuffer, flags 0x46042).
        if flags&~(0x1000|0x10|0x2|0x1|0x40000|0x4000|0x2000|0x400|0x200|0x800|0x40):
            raise ValueError(f'mmap flags {flags:#x} are not implemented')
        # MAP_JIT uses anonymous private backing. Follow kern_mman.c's
        # invalid-combination checks before allocating anything. This runtime
        # already executes guest-generated code from its real VM mappings;
        # hardened-runtime entitlement and per-thread W^X policy are not modeled.
        if flags&0x800:
            if not anonymous or flags&(0x10|0x1|0x2000|0x4000):return 0,22
            event['jitMapping']=True
        # MAP_HASSEMAPHORE (0x200) is an advisory flag, not a different
        # backing object. The existing shared file mapping remains real.
        if flags&0x4000 and anonymous:return 0,22
        if flags&3 not in (1,2):return 0,22
        # Anonymous MAP_SHARED: with one process nothing can see it but this one, so it is ordinary zeroed memory. A fork would need more; none can happen with it mapped, since fork stops by name.
        # A file in the writable home opened read-write, mapped MAP_SHARED and writable: the host file itself, so writes reach the file and every task mapping it sees them. Measured asker: real IconServices' icon store index, -[NSData(ISMutableStoreIndex)], in a real icon service. Anything else writable and shared stops by name.
        shared_entry=self.files.get(descriptor) if flags&1 and not anonymous else None
        shared_writable=bool(shared_entry and shared_entry.get('writable') and
                             shared_entry.get('access')==2 and protection in (2,3))
        if flags&1 and not anonymous and protection&~1 and not shared_writable:raise ValueError(f'mmap MAP_SHARED with protection {protection:#x} anonymous={anonymous} is not implemented')
        if protection&~7:raise ValueError(f'mmap protection {protection:#x} is not implemented')
        if not length or length>=(1<<63) or offset>=(1<<63) or offset+length>=(1<<63):return 0,22
        if offset&(self.PAGE-1):return 0,22
        if fixed and address&(self.PAGE-1):return 0,22
        if anonymous and offset:raise ValueError('mmap MAP_ANON with nonzero offset is not implemented')
        # kern_mman.c: in MAP_ANON, fd carries Mach VM flags: the alias tag (ignored here), VM_FLAGS_SUPERPAGE_MASK, VM_FLAGS_PURGABLE, VM_FLAGS_4GB_CHUNK. Others are EINVAL. Real ImageIO passes tag 70 | PURGABLE.
        vm_flags=descriptor if anonymous and descriptor!=0xffffffff else 0
        if vm_flags&~(0xff000000|0x70000|2|4):return 0,22
        if vm_flags&(0x70000|4):raise ValueError(f'mmap MAP_ANON with VM flags {vm_flags:#x} is not implemented')
        span=(length+self.PAGE-1)&~(self.PAGE-1)
        contents=None
        if not anonymous:
            entry=self.files.get(descriptor)
            if entry is None:return 0,9
            if entry['directory']:return 0,19 # ENODEV: not a regular file.
            handle=entry['handle'];info=os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):return 0,19
            # Apple's strip opens the original read-only and edits a private copy
            # (PROT_READ|PROT_WRITE, flags 0x42002). Both backing paths below
            # already isolate MAP_PRIVATE writes from the file and other mappings.
            private_writable=bool(flags&2 and protection in (2,3))
            if private_writable and (entry.get('access')==1 or entry.get('eventonly')):return 0,13
            if protection&~1 and not (shared_writable or private_writable):
                raise ValueError(f'mmap writable/executable file mapping is not implemented: {protection:#x}')
            if offset+span>((info.st_size+self.PAGE-1)&~(self.PAGE-1)):
                raise ValueError('mmap whole pages beyond file EOF requires SIGBUS support; not implemented')
            contents=min(span,max(0,info.st_size-offset))
        if not fixed:
            candidate=((address or self.next_address)+self.PAGE-1)&~(self.PAGE-1)
            candidate=max(candidate,self.PAGE)
            if not self.available(candidate,span):
                for first,last in sorted(self.claimed()):
                    if candidate<last and first<candidate+span:candidate=(last+self.PAGE-1)&~(self.PAGE-1)
            if candidate+span>1<<48:return 0,12
            address=candidate
        # Writable/execute-only protections imply read on Darwin arm64.
        current=protection|(1 if protection&6 else 0)
        # xnu kern_mman.c: a file opened read-only and mapped shared has no write in its maximum protection; private keeps it, since writes go to a private copy.
        maximum=5 if flags&1 and not anonymous and not shared_writable else 7 # MAP_ANON: VM_PROT_ALL.
        file_host=None
        if contents is not None and flags&1 and getattr(self.machine,'macrun_shared_backend',False):
            file_host=HostRegion.from_file(handle.fileno(),span,offset,contents)
            file_host.region.check_protection(0,span,current)
            self._pending_file_host=file_host
        try:result,mapped=self.map_anonymous(address,span,(self.VM_FLAGS_OVERWRITE if fixed else 0)|(vm_flags&self.VM_FLAGS_PURGABLE),0,current,maximum)
        finally:self.__dict__.pop('_pending_file_host',None)
        if result:return 0,{1:14,2:13,3:12,4:22,6:12}.get(result,22)
        if contents and file_host is None:
            if mapped not in self.hosts:raise ValueError(f'mmap file with protection {protection:#x} over an unbacked reservation is not implemented')
            # Over the anonymous span just mapped, so bytes from end of file to the end of the last guest page stay zero. The host's pages are smaller than
            # the guest's, and reading a host page wholly past the end of a file would raise SIGBUS in this process. MAP_PRIVATE: the host file is never written.
            import ctypes
            libc=ctypes.CDLL(None,use_errno=True);libc.mmap.restype=ctypes.c_void_p
            libc.mmap.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_long]
            host,base=self.hosts[mapped]
            if getattr(self.machine,'macrun_shared_backend',False):
                # MAP_PRIVATE takes an independent file snapshot into the
                # existing shared memfd. Host and CPU retain the same bytes;
                # later private writes cannot modify the original file or a
                # second mapping. Visibility of subsequent file changes is
                # unspecified for MAP_PRIVATE. EOF tail stays zero-filled.
                copied=0
                try:
                    while copied<contents:
                        chunk=os.pread(handle.fileno(),min(contents-copied,1024*1024),offset+copied)
                        if not chunk:raise OSError(5,'File changed while creating private mapping')
                        host.region.write(base+copied,chunk);copied+=len(chunk)
                except BaseException:
                    self.unmap_owned(mapped,mapped+span);raise
            else:
                placed=libc.mmap(host.address+base,contents,3,0x11 if shared_writable else 0x12,handle.fileno(),offset) # PROT_READ|PROT_WRITE, MAP_SHARED or MAP_PRIVATE, MAP_FIXED
                if placed!=host.address+base:
                    self.unmap_owned(mapped,mapped+span);return 0,5 # EIO
                meter=self.__dict__.get('task_meter')
                if meter is not None:meter.guarded(meter.file_view,host.address+base,contents,shared_writable)
        if not fixed:self.next_address=max(self.next_address,mapped+span)
        return mapped,0

    def bsd_msync(self,args,event):
        address,length,flags=args[:3];flags&=0xffffffff
        if address&(self.PAGE-1) or not length or address+length>1<<48:return 0,22
        if flags&0x11==0x11:return 0,22
        if flags&~0x13:raise ValueError(f'msync flags {flags:#x} need implementation')
        end=(address+length+self.PAGE-1)&~(self.PAGE-1);cursor=address;parts=[]
        while cursor<end:
            owner=self.allocations.containing(cursor)
            if owner is None:
                if next(self._overlapping_regions(cursor,cursor+1),None) is not None:
                    raise ValueError('msync on a nonowned image mapping needs implementation')
                return 0,12
            base,span=owner;stop=min(end,base+span)
            if base not in self.hosts:raise ValueError('msync on an unbacked reservation needs implementation')
            host,offset=self.hosts[base];parts.append((host.address+offset+cursor-base,stop-cursor));cursor=stop
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True);sync=libc.msync
        sync.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int];sync.restype=ctypes.c_int
        host_flags=(1 if flags&1 else 4)|(2 if flags&2 else 0)
        for pointer,size in parts:
            if sync(pointer,size,host_flags):return 0,ctypes.get_errno()
        event.update(synchronizedBytes=end-address,hostMsyncFlags=host_flags)
        return 0,0
    def bsd_munmap(self,args):
        """BSD munmap73; holes are allowed, nonowned images/stack stop by name."""
        address,length=args[:2]
        if address&(self.PAGE-1) or not length or address+length>1<<48:return 0,22
        end=(address+length+self.PAGE-1)&~(self.PAGE-1)
        owned=[(base,base+size) for base,size in self.allocations.overlapping(address,end)]
        for first,last,protection in self._overlapping_regions(address,end):
            cursor=max(address,first);stop=min(end,last+1)
            for base,finish in owned:
                if base<=cursor<finish:cursor=finish
            if cursor<stop:raise ValueError(f'munmap outside guest kernel allocations is not implemented: {cursor:#x}')
        for first,last in self.reserved():
            if address<last and first<end:raise ValueError('munmap of reserved image memory is not implemented')
        self.unmap_owned(address,end)
        return 0,0

    def lowest_descriptor(self):
        """The lowest free number, as POSIX requires and xnu's fdalloc does. Real callers can depend on it: fd_set stops at 1024."""
        descriptor=3
        while descriptor in self.files:descriptor+=1
        return descriptor
    def descriptor_limit(self):
        soft_limit, _ = getattr(self, 'nofile_limit', self._default_nofile_limit)
        return min(soft_limit, self._max_files_per_process)
    def file_call(self,number,args,event):
        """Read-only file syscalls over the guest's view. Returns (value, errno or 0); None if not a file call."""
        if number in (217,427):
            from arm64_file_identity import syscall
            result=syscall(self,number,args,event)
            if result is not None:return result
        if number==284:
            from arm64_access_extended import check
            event.update(entries_bytes=args[1])
            return check(self,args[0],args[1],args[2])
        # A kqueue descriptor is no file. xnu's kqueue fileops: fo_no_read and fo_no_write give ENXIO; lseek on a non-vnode is ESPIPE. Other calls stop by name.
        target=args[4] if number==197 else args[0]
        if number in (3,396,153,414,199,339,346,344,228,235,241,197) and self.files.get(target&0xffffffff,{}).get('kqueue') and not (number==197 and args[3]&0x1000):
            if number in (3,396,153,414):return 0,6
            if number==199:return 0,29
            raise ValueError(f'BSD call {number} on a kqueue descriptor is not implemented')
        if number==197:return self.bsd_mmap(args,event)
        if number in (234,235,236,237,238,239,240,241):
            from arm64_xattr import call
            return call(self,number,args,event)
        if number==73:return self.bsd_munmap(args)
        if number==42: # pipe(), xnu sys_pipe.c: the read end in x0, the write end in x1. Measured asker: real NSPipe, under real DVTTask, r70.
            reader=self.lowest_descriptor();self.files[reader]=None
            writer=self.lowest_descriptor();del self.files[reader]
            if self.__dict__.get('task_world') is not None: # Child tasks on: a real host pipe, which a child inherits. A SIGPIPE on write cannot kill the host here: Python ignores it.
                read_fd,write_fd=os.pipe();ends=HostPipeEnd(read_fd,False),HostPipeEnd(write_fd,True)
            else:
                shared=GuestPipe();ends=shared.end(False),shared.end(True)
            self.files[reader]=dict(path='(pipe)',host=None,directory=False,position=0,handle=ends[0],access=0,pipe=True)
            self.files[writer]=dict(path='(pipe)',host=None,directory=False,position=0,handle=ends[1],access=1,pipe=True,append=False,writable=True)
            self.machine.reg_write(regs.UC_ARM64_REG_X1,writer)
            return reader,0
        if number in (153,414,199) and self.files.get(args[0]&0xffffffff,{}).get('pipe'):return 0,29 # pread and lseek on a pipe: ESPIPE.
        if number==339 and self.files.get(args[0]&0xffffffff,{}).get('pipe'): # fstat64: a FIFO, as the captured streams answer below. A pipe has no file to stat.
            if not self.writable_pointer(args[1],144):return 0,14
            data=bytearray(144);struct.pack_into('<H',data,4,0o010600);struct.pack_into('<H',data,6,1)
            self.machine.mem_write(args[1],bytes(data));return 0,0
        if number==216: # open_dprotected_np(path,flags,class,dpflags,mode): measured from real IconServices in a real icon service. As 218 below, with no directory: this disk has no data protection, so the class is recorded and has no effect. A relative path stops by name in openat: this kernel keeps no working directory.
            if args[3]&0xffffffff:raise ValueError(f'open_dprotected_np flags {args[3]:#x} are not implemented')
            event.update(protectionClass=args[2]&0xffffffff)
            number,args=463,(0xfffffffe,args[0],args[1],args[4])
        if number==218: # openat_dprotected_np(fd,path,flags,class,dpflags,mode): measured from real Foundation writing a file atomically in real iconservicesagent. This disk has no data protection, so the class is recorded and has no effect.
            if args[4]&0xffffffff:raise ValueError(f'openat_dprotected_np flags {args[4]:#x} are not implemented')
            event.update(protectionClass=args[3]&0xffffffff)
            number,args=463,(args[0],args[1],args[2],args[5])
        if number in (463,464): # openat(fd,path,flags,mode), openat_nocancel: xnu vfs_syscalls.c openat_internal
            directory=args[0]&0xffffffff;path=self.c_string(args[1])
            if directory==0xfffffffe and self.working_directory:path=os.path.join(self.working_directory,path)
            if not path.startswith('/'): # An absolute path ignores the descriptor.
                if directory==0xfffffffe:raise ValueError(f'openat relative to the current directory is not implemented: {path}') # AT_FDCWD
                entry=self.files.get(directory)
                if entry is None:return 0,9 # EBADF
                if not entry['directory']:return 0,20 # ENOTDIR
                path=entry['path'].rstrip('/')+'/'+path
            event.update(directory=directory)
            return self.open_path(path,args[2]&0xffffffff,event,args[3]&0xffffffff)
        if number==277: # open_extended(path,flags,uid,gid,mode,xsecurity), xnu vfs_syscalls.c.
            descriptor,error=self.open_path(self.c_string(args[0]),args[1]&0xffffffff,event,args[4]&0xffffffff)
            if not error and descriptor in self.files:
                target=self.writable_host(self.files[descriptor]['path'])
                if target is not None and ((args[2]&0xffffffff)!=0xffffffff or (args[3]&0xffffffff)!=0xffffffff):self.set_owner(target,args[2],args[3])
            return descriptor,error
        if number in (441,484): # guarded_open_np(path,guard,guardflags,flags,mode), guarded_open_dprotected_np(...,dpclass,dpflags,mode), xnu kern_guarded.c. Measured asker: real libsqlite3 opening Cache.db, r91.
            guard_ptr,guardflags,flags=args[1],args[2]&0xffffffff,args[3]&0xffffffff
            mode=(args[4] if number==441 else args[6])&0xffffffff
            if number==484:
                if args[5]&0xffffffff:raise ValueError(f'guarded_open_dprotected_np dpflags {args[5]:#x} are not implemented')
                event.update(protectionClass=args[4]&0xffffffff)
            if not flags&0x01000000 or (guardflags&2)!=2 or guardflags&~0x1f:return 0,22 # O_CLOEXEC and GUARD_DUP required; GUARD_ALL=0x1f.
            try:guard=struct.unpack('<Q',bytes(self.read(guard_ptr,8)))[0]
            except (ValueError,UcError):return 0,14
            if not guard:return 0,22
            descriptor,error=self.open_path(self.c_string(args[0]),flags|0x08000000,event,mode)
            if not error and descriptor in self.files:
                self.files[descriptor]['guard']=(guard,guardflags);self.files[descriptor]['cloexec']=True;self.files[descriptor]['clofork']=True
            return descriptor,error
        if number in (5,398): # open, open_nocancel
            return self.open_path(self.c_string(args[0]),args[1]&0xffffffff,event,args[2]&0xffffffff)
        return self.file_call_rest(number,args,event)
    def symlink_in_path(self,path,last_only):
        """Is a component of this guest path a symlink in the view, resolving each prefix as host_path does: the first root holding it, or the app bundle? Stops at the first
        component that does not exist, because the walk would fail there first. Inferred difference: a link the view staged itself counts, though a Mac has a directory there."""
        roots,bundle=self.file_roots if self.file_roots else ((),None)
        parts=[part for part in path.split('/') if part and part!='.']
        if '..' in parts:
            # namei takes .. from the directory it has reached, after following the links before it. Only the last component is not followed:
            # its parent is that physical directory (guest_realpath, free of ..), and only the name in it is asked about.
            # Measured asker 2026-12-12: Xcode's real Git service, faccessat(AT_SYMLINK_NOFOLLOW) of its Git.xpc/../../../../../../Developer/usr/bin/git.
            if last_only:
                if parts[-1]=='..':return False
                return self.symlink_in_path(self.guest_realpath('/'+'/'.join(parts[:-1])).rstrip('/')+'/'+parts[-1],True)
            # NOFOLLOW_ANY: the first link met is ELOOP, so until then each .. leaves a real directory and the walked prefix shortens.
            walked=[]
            for part in parts:
                if part=='..':
                    if walked:walked.pop()
                    continue
                walked.append(part)
                found=next((candidate for candidate in self.view_candidates('/'+'/'.join(walked)) if os.path.lexists(candidate)),None)
                if found is None:return False
                if os.path.islink(found):return True
            return False
        for count in range(1,len(parts)+1):
            prefix='/'+'/'.join(parts[:count])
            candidates=self.view_candidates(prefix)
            # Staged by this machine's own folders, above the guest's real tree: a bundle's host path is a fact of here, not of the guest's path.
            found=next((candidate for candidate in candidates if os.path.lexists(candidate)),None)
            if found is None:return False
            if os.path.islink(found) and (not last_only or count==len(parts)):return True
        return False
    def open_path(self,path,flags,event,mode=0o644):
        """open on the read-only view: (descriptor, errno)."""
        if not path.startswith('/') and self.working_directory:path=os.path.normpath(os.path.join(self.working_directory,path)) # what F_GETPATH then answers
        if True:
            event.update(path=path,flags=hex(flags))
            if path.startswith('/dev/'):
                from arm64_pty import open_path as open_pty
                terminal=open_pty(self,path,flags)
                if terminal is not None:return terminal
            if path=='/dev/urandom' and not flags&3:
                descriptor=self.lowest_descriptor()
                self.files[descriptor]=dict(path=path,host=path,directory=False,position=0,handle=open('/dev/urandom','rb',0),access=0,append=False,writable=False,pipe=True,cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
                return descriptor,0
            if path=='/dev/null': # A real Mac's null device, which no view holds: real NSTask opens it before every launch. Reads end at once; writes vanish.
                descriptor=self.lowest_descriptor()
                self.files[descriptor]=dict(path=path,host=os.devnull,directory=False,position=0,handle=open(os.devnull,'r+b',0),access=flags&3,append=False,writable=True,pipe=True,cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
                return descriptor,0
            target=self.writable_host(path)
            # In the writable home also O_EXCL and O_APPEND. O_SHLOCK and O_EXLOCK are granted: there is one process.
            # O_UNIQUE, SDK fcntl.h: only if the file has one link. A directory passes: measured from real libsystem_coreservices makeDirectory, as real dirhelper makes a daemon's temp folder. A file stops by name: what xnu answers is not read.
            if flags&0x2000:
                resolved=target or self.host_path(path)
                if not (resolved and os.path.isdir(resolved)):raise ValueError(f'open with O_UNIQUE of something other than a directory is not implemented: {path}')
                flags&=~0x2000
            if flags&~(self.OPEN_FLAGS|3|8|0x200|0x400|0x800|(0x20 if target is not None else 0)|(0x10 if target is not None or not flags&3 else 0)):raise ValueError(f'open flags {flags:#x} are not implemented: {path}') # O_APPEND/O_EXCL are understood on the read-only view too; writes there fail below.
            # xnu namei: O_NOFOLLOW_ANY starts the link count at its maximum, so any symlink in the path is ELOOP; O_NOFOLLOW does that for the last component.
            if flags&0x20000000 and self.symlink_in_path(path,False):return 0,62
            if flags&0x100 and self.symlink_in_path(path,True):return 0,62
            if flags&0x200000:
                if not flags&0x8000 or flags&(3|0x600):
                    raise ValueError(f'O_SYMLINK data access flags {flags:#x} are not implemented: {path}')
                link=target if target and os.path.islink(target) else self.link_at(path)
                host=link or self.host_path(path)
                if host is None:return 0,2
                handle=HostEventHandle(os.open(host,os.O_PATH|os.O_NOFOLLOW))
                descriptor=self.lowest_descriptor()
                self.files[descriptor]=dict(path=path,host=host,directory=not bool(link) and os.path.isdir(host),
                    position=0,handle=handle,access=1,eventonly=True,
                    cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
                return descriptor,0
            host=self.host_path(path)
            if host is None and not flags&0x200:return 0,2 # ENOENT
            if (flags&3 or flags&0x600) and target is not None:return self.open_writable(path,target,flags,mode)
            if flags&3 or flags&0x600:return 0,30 # EROFS: the view cannot be written or created in.
            if flags&0x100000 and not os.path.isdir(host):return 0,20 # ENOTDIR
            descriptor=self.lowest_descriptor()
            self.files[descriptor]=dict(path=path,host=host,directory=os.path.isdir(host),position=0,handle=None if os.path.isdir(host) else open(host,'rb'),cloexec=bool(flags&0x01000000),clofork=bool(flags&0x08000000))
            if flags&0x40000000:self.files[descriptor]['access']=1 # Not readable, so a read is EBADF.
            return descriptor,0
    def file_call_rest(self,number,args,event):
        if number in (153,414,199) and self.files.get(args[0]&0xffffffff,{}).get('terminal'):return 0,29 # ESPIPE
        if number in (65,405):return self.bsd_msync(args,event)
        if number==488:
            # Darwin RENAME_SWAP exchanges names; RENAME_EXCL must not replace.
            flags=args[4]&0xffffffff
            if flags==6:return 0,22 # XNU rejects RENAME_SWAP | RENAME_EXCL.
            if flags not in (0,2,4):raise ValueError(f'renameatx_np flags {flags:#x} are not implemented')
            event['renameFlags']=flags
            return self.file_call_rest(465,args,event)
        if number in (9,154,415,201,95,408,131,124,139,15,138,123,16):
            if number==9:event.update(path=self.c_string(args[0]),link=self.c_string(args[1]))
            return self.writable_call(number,args)
        if number in (242,245,249): # fsctl(path,cmd,data,options), ffsctl(fd,cmd,data,options), fsctlat(dirfd,path,cmd,data,options), xnu vfs_syscalls.c fsctl_internal.
            base=1 if number==249 else 0
            cmd,udata,options=args[base+1]&0xffffffff,args[base+2],args[base+3]&0xffffffff
            event.update(command=hex(cmd),options=hex(options))
            if number==245:
                entry=self.files.get(args[0]&0xffffffff)
                if entry is None:return 0,9
                if entry.get('pipe') or entry.get('kqueue'):return 0,25 # ENOTTY
            else:
                if cmd==0x80046820:return 0,22 # FSIOC_FD_ONLY_OPEN_ONCE via path is EINVAL.
                raw_path=self.c_string(args[base])
                path,error=self.at_path(args[0]&0xffffffff,raw_path) if number==249 else (raw_path,0)
                if error:return 0,error
                event.update(path=path)
                if self.host_path(path) is None and (not (options&1) or self.link_at(path) is None):return 0,2
            size=(cmd>>16)&0x1fff
            if size>8192:return 0,22 # IOCPARM_MAX
            if (cmd&0x80000000) and size:
                try:bytes(self.read(udata,size))
                except (ValueError,UcError):return 0,14
            if cmd==0x80044101:return 0,0 # FSIOC_SYNC_VOLUME
            return 0,25 # ENOTTY: err_ioctl on a non-APFS/HFS volume.
        if number in (221,229,524): # setattrlist(path,alist,buf,size,options), fsetattrlist(fd,...), setattrlistat(dirfd,path,alist,buf,size,options), xnu vfs_attrlist.c.
            base=1 if number==524 else 0
            alist_ptr,buf_ptr,buf_size,options=args[base+1],args[base+2],args[base+3],args[base+4]&0xffffffff
            try:count,_,common,volume,directory,file_attributes,fork=struct.unpack('<HHIIIII',bytes(self.read(alist_ptr,24)))
            except (ValueError,UcError):return 0,14
            event.update(common=hex(common),options=hex(options))
            if count!=5 or volume or directory or fork or (common&~0x51c7ff00) or (file_attributes&~0x20):return 0,22 # ATTR_BIT_MAP_COUNT, ATTR_CMN_SETMASK, ATTR_FILE_SETMASK.
            if buf_size>65536:return 0,12 # ENOMEM: ATTR_MAX_BUFFER
            if number==229:
                entry=self.files.get(args[0]&0xffffffff)
                if entry is None:return 0,9
                target=self.writable_host(entry['path'])
                if target is None:return 0,30
            else:
                raw_path=self.c_string(args[base])
                path,error=self.at_path(args[0]&0xffffffff,raw_path) if number==524 else (raw_path,0)
                if error:return 0,error
                event.update(path=path)
                if options&0x800 and self.symlink_in_path(path,False):return 0,62 # FSOPT_NOFOLLOW_ANY
                target=self.writable_host(path)
                if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None and self.link_at(path) is None else (0,30)
            if not common and not file_attributes:return 0,0
            try:raw=bytes(self.read(buf_ptr,buf_size))
            except (ValueError,UcError):return 0,14
            cursor=0;mtime_ns=None;atime_ns=None;uid=0xffffffff;gid=0xffffffff;mode=None
            def take(n):
                nonlocal cursor
                if cursor+n>len(raw):raise ValueError('short')
                part=raw[cursor:cursor+n];cursor+=n;return part
            try:
                if common&0x100:take(4) # ATTR_CMN_SCRIPT
                if common&0x200:take(16) # ATTR_CMN_CRTIME
                if common&0x400:sec,nsec=struct.unpack('<qq',take(16));mtime_ns=sec*10**9+nsec # ATTR_CMN_MODTIME
                if common&0x800:take(16) # ATTR_CMN_CHGTIME (advisory, ignored by xnu)
                if common&0x1000:sec,nsec=struct.unpack('<qq',take(16));atime_ns=sec*10**9+nsec # ATTR_CMN_ACCTIME
                if common&0x2000:take(16) # ATTR_CMN_BKUPTIME
                if common&0x4000:take(32) # ATTR_CMN_FNDRINFO
                if common&0x8000:uid=struct.unpack('<I',take(4))[0] # ATTR_CMN_OWNERID
                if common&0x10000:gid=struct.unpack('<I',take(4))[0] # ATTR_CMN_GRPID
                if common&0x20000:mode=struct.unpack('<I',take(4))[0] # ATTR_CMN_ACCESSMASK
                if common&0x40000:take(4) # ATTR_CMN_FLAGS
                if common&0x400000:take(8) # ATTR_CMN_EXTENDED_SECURITY (attrreference_t)
                if common&0x800000:take(16) # ATTR_CMN_UUID
                if common&0x1000000:take(16) # ATTR_CMN_GRPUUID
                if common&0x10000000:take(16) # ATTR_CMN_ADDEDTIME
                if common&0x40000000:return 0,45 # ATTR_CMN_DATA_PROTECT_FLAGS: ENOTSUP on this disk.
                if file_attributes&0x20:take(4) # ATTR_FILE_DEVTYPE
            except ValueError:return 0,22
            if uid!=0xffffffff or gid!=0xffffffff:
                _,err=self.set_owner(target,uid,gid)
                if err:return 0,err
            if mode is not None and not os.path.islink(target):
                try:os.chmod(target,mode&0o7777)
                except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            if mtime_ns is not None or atime_ns is not None:
                info=os.lstat(target) if (options&1 or os.path.islink(target)) else os.stat(target)
                try:os.utime(target,ns=(info.st_atime_ns if atime_ns is None else atime_ns,info.st_mtime_ns if mtime_ns is None else mtime_ns),follow_symlinks=not (options&1 and os.path.islink(target)))
                except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            return 0,0
        if number in (34,35): # chflags(path,flags), fchflags(fd,flags), xnu vfs_syscalls.c: libcopyfile copies st_flags (0 here).
            if number==35:
                entry=self.files.get(args[0]&0xffffffff)
                if entry is None:return 0,9
                return (0,30) if self.writable_host(entry['path']) is None else (0,0)
            path=self.c_string(args[0]);event.update(path=path);target=self.writable_host(path)
            if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None and self.link_at(path) is None else (0,30)
            return 0,0
        if number in (282,283): # chmod_extended(path,uid,gid,mode,xsecurity), fchmod_extended(fd,uid,gid,mode,xsecurity), xnu vfs_syscalls.c.
            uid,gid,mode,xsecurity=args[1]&0xffffffff,args[2]&0xffffffff,args[3]&0xffffffff,args[4]
            if xsecurity not in (0,1,0xffffffffffffffff):
                try:magic,entrycount=struct.unpack_from('<I32xI',bytes(self.read(xsecurity,40)))
                except (ValueError,UcError):return 0,14
                if magic!=0x012cc16d:return 0,22 # KAUTH_FILESEC_MAGIC
                if entrycount not in (0,0xffffffff):return 0,45 # KAUTH_FILESEC_NOACL; real ACL entries are ENOTSUP on this volume.
            if number==283:
                entry=self.files.get(args[0]&0xffffffff)
                if entry is None:return 0,9
                target=self.writable_host(entry['path'])
                if target is None:return 0,30
            else:
                path=self.c_string(args[0]);event.update(path=path);target=self.writable_host(path)
                if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None and self.link_at(path) is None else (0,30)
            if uid!=0xffffffff or gid!=0xffffffff:
                _,err=self.set_owner(target,uid,gid)
                if err:return 0,err
            if mode!=0xffffffff and not os.path.islink(target):
                try:os.chmod(target,mode&0o7777)
                except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            return 0,0
        if number in (467,468): # fchmodat(fd,path,mode,flag), fchownat(fd,path,uid,gid,flag), xnu vfs_syscalls.c.
            flag=args[3 if number==467 else 4]&0xffffffff
            if flag&~0x20:return 0,22 # AT_SYMLINK_NOFOLLOW
            path,error=self.at_path(args[0]&0xffffffff,self.c_string(args[1]))
            if error:return 0,error
            event.update(path=path);target=self.writable_host(path)
            if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None and self.link_at(path) is None else (0,30)
            if number==467:
                if os.path.islink(target) and flag&0x20:return 0,45 # ENOTSUP: symlink mode change on Linux.
                try:os.chmod(target,args[2]&0o7777);return 0,0
                except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            return self.set_owner(target,args[2],args[3])
        if number==142: # gethostuuid(uuid,timeout), xnu sys_generic.c: copyin the timespec, then copyout the platform UUID. This machine's real identity, its machine-id; a Mac's IOPlatformUUID is not invented.
            try:bytes(self.read(args[1],16))
            except (ValueError,UcError):return 0,14
            with open('/etc/machine-id') as stream:identity=bytes.fromhex(stream.read().strip())
            if len(identity)!=16:raise ValueError('/etc/machine-id is not 16 bytes, so gethostuuid has no true answer')
            if not self.writable_pointer(args[0],16):return 0,14
            self.machine.mem_write(args[0],identity);return 0,0
        if number==46: # sigaction(signum,nsa,osa), xnu bsd/kern/kern_sig.c. Actions are recorded and read back. This kernel delivers no signal yet: a raise that needs one stops by name.
            signum,new,old=args[0]&0xffffffff,args[1],args[2];event.update(signum=signum)
            if not 0<signum<32 or signum in (9,17):return 0,22 # EINVAL: out of range, SIGKILL, SIGSTOP.
            if new:
                try:handler,trampoline,mask,flags=struct.unpack('<QQIi',bytes(self.read(new,24))) # struct __sigaction: handler, trampoline, mask, flags.
                except (ValueError,UcError):return 0,14
            actions=self.__dict__.setdefault('signal_actions',{})
            current=actions.get(signum,(0,0,2)) # SIG_DFL, empty mask, and SA_RESTART: xnu reports it unless ps_sigintr has the signal.
            if old:
                if not self.writable_pointer(old,16):return 0,14
                self.machine.mem_write(old,struct.pack('<QIi',current[0],current[1],current[2]&0x7b)) # struct sigaction. Flags xnu reports: ONSTACK, RESTART, NOCLDSTOP, NODEFER, NOCLDWAIT, SIGINFO.
            if new:
                actions[signum]=(handler,mask&~(1<<8|1<<16),flags) # setsigvec: SIGKILL and SIGSTOP cannot be masked.
                self.__dict__.setdefault('signal_trampolines',{})[signum]=trampoline # ps_trampact: where arm64_signals.sendsig starts a delivery
                if handler==1:(self.__dict__.get('pending_signals') or set()).discard(signum) # setting SIG_IGN discards a pending signal
            return 0,0
        if number in (10,128,137,465,472): # unlink, rename, rmdir, renameat, unlinkat. xnu's lookup, for a delete or rename on a read-only mount: absent ENOENT, present EROFS.
            path=self.c_string(args[1] if number in (465,472) else args[0])
            if number in (465,472):
                path,error=self.at_path(args[0]&0xffffffff,path)
                if error:return 0,error
            event.update(path=path)
            if not path.startswith('/') and self.working_directory:path=os.path.normpath(os.path.join(self.working_directory,path)) # relative: from the working directory, as xnu's namei (measured: real ld unlinking its old output)
            if not path.startswith('/'):raise ValueError(f'BSD call {number} on relative path {path!r} with no working directory is not implemented')
            # unlinkat: AT_REMOVEDIR 0x80 removes a directory, xnu sys/fcntl.h; 0x800 AT_SYMLINK_NOFOLLOW_ANY is ELOOP for a symlink anywhere, as faccessat and fstatat here. Measured asker: real libsystem_sandbox, under real lsd's real startup.
            if number==472 and args[2]&0xffffffff&~0x880:raise ValueError(f'unlinkat flags {args[2]&0xffffffff:#x} are not implemented: {path}')
            if number==472 and args[2]&0x800 and self.symlink_in_path(path,False):return 0,62
            target=self.writable_host(path)
            if target is None or not os.path.lexists(target):return (0,2) if self.host_path(path) is None and self.link_at(path) is None else (0,30)
            try:
                if number in (128,465):
                    other=self.c_string(args[3] if number==465 else args[1])
                    if number==465:
                        other,error=self.at_path(args[2]&0xffffffff,other)
                        if error:return 0,error
                    destination=self.writable_host(other);event.update(destination=other)
                    if destination is None:return 0,30 # EROFS: the destination is on the read-only view.
                    if event.get('renameFlags') in (2,4):
                        import ctypes
                        exchange=ctypes.CDLL(None,use_errno=True).renameat2
                        exchange.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
                        exchange.restype=ctypes.c_int
                        # Linux RENAME_EXCHANGE=2, RENAME_NOREPLACE=1. Both
                        # execute atomically, including the destination check.
                        flags=2 if event['renameFlags']==2 else 1
                        if exchange(-100,os.fsencode(target),-100,os.fsencode(destination),flags):
                            error=ctypes.get_errno();raise OSError(error,os.strerror(error))
                    else:os.rename(target,destination)
                elif number==137 or number==472 and args[2]&0x80:os.rmdir(target)
                else:os.unlink(target)
            except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            return 0,0
        if number in (57,474): # symlink(target,path), symlinkat(target,fd,path) (474 in xnu syscalls.master; 465 is renameat): xnu vfs_syscalls.c. First asked 2026-11-30 by real CoreSimulatorService booting a device.
            # The link text is stored as given; an absolute one is read later as the guest's /, as a Mac's is (absolute_link_target).
            link=self.c_string(args[0]);path=self.c_string(args[2] if number==474 else args[1])
            if number==474:
                path,error=self.at_path(args[1]&0xffffffff,path)
                if error:return 0,error
            event.update(path=path,link=link)
            if not path.startswith('/') and self.working_directory:path=os.path.normpath(os.path.join(self.working_directory,path)) # xnu namei: from the working directory
            if not path.startswith('/'):raise ValueError(f'symlink at relative path {path!r} with no working directory is not implemented')
            if self.host_path(path) is not None or self.link_at(path) is not None:return 0,17 # EEXIST
            parent=self.host_path(os.path.dirname(path.rstrip('/')) or '/')
            if parent is None:return 0,2 # ENOENT
            if not os.path.isdir(parent):return 0,20 # ENOTDIR
            target=self.writable_host(path)
            if target is None:return 0,30 # EROFS
            try:os.symlink(link,target);return 0,0
            except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
        if number in (136,292,475): # mkdir(path,mode), mkdir_extended(path,uid,gid,mode,xsecurity), mkdirat(fd,path,mode).
            path=self.c_string(args[1] if number==475 else args[0])
            if number==475:
                path,error=self.at_path(args[0]&0xffffffff,path)
                if error:return 0,error
            event.update(path=path)
            # xnu namei: a relative path starts at the working directory. Measured asker 2026-12-12: real git clone ScmSample ScmClone.
            if not path.startswith('/') and self.working_directory:path=os.path.normpath(os.path.join(self.working_directory,path))
            if not path.startswith('/'):raise ValueError(f'mkdir of relative path {path!r} with no working directory is not implemented')
            if self.host_path(path) is not None:return 0,17 # EEXIST
            parent=self.host_path(os.path.dirname(path.rstrip('/')) or '/')
            if parent is None:return 0,2 # ENOENT
            if not os.path.isdir(parent):return 0,20 # ENOTDIR
            target=self.writable_host(path)
            if target is None:return 0,30 # EROFS. A real Mac's home is writable; set LUMENWING_WRITABLE_ROOT for that.
            mode=(args[1] if number==136 else (args[3] if number==292 else args[2]))&0o7777
            try:
                os.mkdir(target,mode)
                if number==292 and ((args[1]&0xffffffff)!=0xffffffff or (args[2]&0xffffffff)!=0xffffffff):self.set_owner(target,args[1],args[2])
                return 0,0
            except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
        if number==517: # fclonefileat(src_fd,dst_dirfd,dst,flags), xnu vfs_syscalls.c.
            flags=args[3]&0xffffffff;event.update(flags=hex(flags))
            if flags&~0xe:return 0,22
            if (args[0]&0xffffffff) not in self.files:return 0,9
            destination,error=self.at_path(args[1]&0xffffffff,self.c_string(args[2]))
            if error:return 0,error
            event.update(destination=destination)
            if self.host_path(destination) is not None or self.link_at(destination) is not None:return 0,17
            parent=self.host_path(os.path.dirname(destination.rstrip('/')) or '/')
            if parent is None:return 0,2
            if not os.path.isdir(parent):return 0,20
            if self.writable_host(destination) is None:return 0,30
            return 0,45 # ENOTSUP: non-APFS view.
        if number==462: # clonefileat(src_dirfd,src,dst_dirfd,dst,flags), xnu vfs_syscalls.c clonefileat_internal, sys/clonefile.h. Measured asker: real libcopyfile COPYFILE_CLONE under Xcode3ProjectTemplateFactory after Save panel Create, r91.
            flags=args[4]&0xffffffff;event.update(flags=hex(flags))
            if flags&~0xf:return 0,22 # EINVAL: CLONE_NOFOLLOW|CLONE_NOOWNERCOPY|CLONE_ACL|CLONE_NOFOLLOW_ANY.
            source,error=self.at_path(args[0]&0xffffffff,self.c_string(args[1]))
            if error:return 0,error
            destination,error=self.at_path(args[2]&0xffffffff,self.c_string(args[3]))
            if error:return 0,error
            event.update(path=source,destination=destination)
            if flags&8 and (self.symlink_in_path(source,False) or self.symlink_in_path(destination,False)):return 0,62 # ELOOP: CLONE_NOFOLLOW_ANY.
            if self.host_path(source) is None and not (flags&1 and self.link_at(source) is not None):return 0,2 # ENOENT
            if self.host_path(destination) is not None or self.link_at(destination) is not None:return 0,17 # EEXIST
            parent=self.host_path(os.path.dirname(destination.rstrip('/')) or '/')
            if parent is None:return 0,2 # ENOENT
            if not os.path.isdir(parent):return 0,20 # ENOTDIR
            if self.writable_host(destination) is None:return 0,30 # EROFS
            return 0,45 # ENOTSUP: macrun-view is not APFS and has no copy-on-write VNOP_CLONEFILE; libcopyfile COPYFILE_CLONE falls back to byte copy.
        if number==443: # guarded_kqueue_np(guard,guardflags), xnu kern_guarded.c.
            guardflags=args[1]&0xffffffff
            if (guardflags&2)!=2 or guardflags&~0x1f:return 0,22
            try:guard=struct.unpack('<Q',bytes(self.read(args[0],8)))[0]
            except (ValueError,UcError):return 0,14
            if not guard:return 0,22
            descriptor=self.lowest_descriptor()
            self.files[descriptor]=dict(path='',host=None,directory=False,position=0,handle=None,kqueue=True,guard=(guard,guardflags),cloexec=True,clofork=True)
            return descriptor,0
        if number==444: # change_fdguard_np(fd,guard,guardflags,nguard,nguardflags,fdflagsp), xnu kern_guarded.c.
            fd,guard_ptr,guardflags,nguard_ptr,nguardflags,fdflagsp=args[0]&0xffffffff,args[1],args[2]&0xffffffff,args[3],args[4]&0xffffffff,args[5]
            oldg=newg=nfdflags=0
            try:
                if guard_ptr:oldg=struct.unpack('<Q',bytes(self.read(guard_ptr,8)))[0]
                if nguard_ptr:newg=struct.unpack('<Q',bytes(self.read(nguard_ptr,8)))[0]
                if fdflagsp:nfdflags=struct.unpack('<i',bytes(self.read(fdflagsp,4)))[0]
            except (ValueError,UcError):return 0,14
            entry=self.files.get(fd)
            if entry is None:return 0,9
            if fdflagsp:
                if not self.writable_pointer(fdflagsp,4):return 0,14
                ofl=(1 if entry.get('cloexec') else 0)|(2 if entry.get('clofork') or entry.get('confined') else 0)
                self.machine.mem_write(fdflagsp,struct.pack('<i',ofl))
            cur=entry.get('guard')
            if cur is not None:
                if not guard_ptr or not guardflags:return 0,22
                if not oldg:return 0,1
            elif guard_ptr or guardflags:return 0,22
            if nguard_ptr:
                if not newg or (nguardflags&2)!=2 or nguardflags&~0x1f:return 0,22
                if cur is not None and cur!=(oldg,guardflags):return 0,1
                entry['guard']=(newg,nguardflags);entry['cloexec']=True
                entry['clofork']=bool((nguardflags&1) or (nfdflags&2) or entry.get('confined'))
                return 0,0
            if cur is None or nguardflags:return 0,22
            if cur!=(oldg,guardflags):return 0,1
            entry.pop('guard',None);entry['cloexec']=bool(nfdflags&1);entry['clofork']=bool((nfdflags&2) or entry.get('confined'))
            return 0,0
        if number in (485,486,487): # guarded_write_np, guarded_pwrite_np, guarded_writev_np, xnu kern_guarded.c.
            fd=args[0]&0xffffffff;entry=self.files.get(fd)
            try:guard=struct.unpack('<Q',bytes(self.read(args[1],8)))[0]
            except (ValueError,UcError):return 0,14
            if entry is None:return 0,9
            if entry.get('guard') is None:return 0,22
            if entry['guard'][0]!=guard:return 0,1
            if number==487:
                count=args[3]&0xffffffff
                if not 0<count<=1024:return 0,22
                data=bytearray()
                try:
                    for base,length in struct.iter_unpack('<QQ',bytes(self.read(args[2],count*16))):
                        if length>16*1024*1024 or len(data)+length>16*1024*1024:raise ValueError('File write exceeds buffer budget')
                        if length:data.extend(self.read(base,length))
                except (ValueError,UcError) as error:
                    if 'budget' in str(error):raise
                    return 0,14
                return self.write_file(fd,data,None,guarded=True)
            if args[3]>16*1024*1024:raise ValueError('File write exceeds buffer budget')
            try:data=bytes(self.read(args[2],args[3]))
            except (ValueError,UcError):return 0,14
            return self.write_file(fd,data,args[4] if number==486 else None,guarded=True)
        if number in (6,399,442): # close, close_nocancel, guarded_close_np
            fd=args[0]&0xffffffff;entry=self.files.get(fd)
            if number==442:
                try:guard=struct.unpack('<Q',bytes(self.read(args[1],8)))[0]
                except (ValueError,UcError):return 0,14
                if entry is None:return 0,9
                if entry.get('guard') is None:return 0,22
                if entry['guard'][0]!=guard:return 0,1
            elif entry is not None and (entry.get('guard') or (0,0))[1]&1:return 0,1 # EPERM: GUARD_CLOSE.
            entry=self.files.pop(fd,None)
            if entry is None:return 0,9
            for other in self.files.values(): # xnu knote_fdclose: a closed descriptor's knotes go with it.
                if other.get('knotes'):other['knotes']={key:value for key,value in other['knotes'].items() if key[0]&0xffffffff!=fd}
            if entry['handle'] is not None and not any(other is entry or other.get('handle') is entry['handle'] for other in self.files.values()):entry['handle'].close() # A dup may still hold it.
            return 0,0
        if number==41: # dup: xnu shares one open file, so the position is shared; the same entry under the lowest free descriptor. FD_CLOEXEC is per descriptor and starts clear, which ProcessSupport's own set already gives.
            source=args[0]&0xffffffff;entry=self.files.get(source)
            streams=self.__dict__.get('captured_streams')
            if entry is None and source in (1,2) and streams is not None:
                entry=self.files.setdefault(source,dict(path=f'(captured stream {source})',host=None,directory=False,position=0,handle=CapturedStream(streams[source]),access=1,append=False,writable=True,pipe=True))
            if entry is None:return 0,9
            if (entry.get('guard') or (0,0))[1]&2:return 0,1 # EPERM: GUARD_DUP.
            descriptor=self.lowest_descriptor();self.files[descriptor]=entry;return descriptor,0
        if number==90: # dup2(from,to): xnu kern_descrip.c. `to` is closed first; the two then share one open file. First asked 2026-11-30 by real launchd_sim, /dev/null over 0, 1 and 2.
            source,target=args[0]&0xffffffff,args[1]&0xffffffff;entry=self.files.get(source);streams=self.__dict__.get('captured_streams')
            if entry is None and source in (1,2) and streams is not None:
                entry=self.files.setdefault(source,dict(path=f'(captured stream {source})',host=None,directory=False,position=0,handle=CapturedStream(streams[source]),access=1,append=False,writable=True,pipe=True))
            if entry is None or target>=245760:return 0,9
            if (entry.get('guard') or (0,0))[1]&2:return 0,1
            if source!=target:
                old=self.files.get(target)
                if old is not None and (old.get('guard') or (0,0))[0]:return 0,1 # guarded descriptors cannot be closed this way
                self.files[target]=entry
                if old is not None and old['handle'] is not None and not any(other is old or other.get('handle') is old['handle'] for other in self.files.values()):old['handle'].close()
            event.update(source=source,target=target);return target,0
        if number in (3,396,153,414): # read, read_nocancel, pread, pread_nocancel
            entry=self.files.get(args[0]&0xffffffff)
            if entry is None or entry.get('access')==1:return 0,9 # EBADF, also for a write-only descriptor.
            if entry['directory']:return 0,21 # EISDIR
            size=args[2]
            positional=number in (153,414);offset=args[3] if positional else entry['position']
            if size>16*1024*1024:
                if size>256*1024*1024 or not entry.get('host') or entry.get('pipe'):
                    raise ValueError('File read exceeds buffer budget')
                # Foundation reads QuartzCore's metallib in one syscall.
                # Validate the guest destination first and keep each host
                # allocation small even though the requested read is large.
                chunk=4*1024*1024
                if any(not self.writable_pointer(args[1]+start,min(chunk,size-start)) for start in range(0,size,chunk)):
                    return 0,14
                entry['handle'].seek(offset)
                copied=0
                while copied<size:
                    data=entry['handle'].read(min(chunk,size-copied))
                    if not data:break
                    self.machine.mem_write(args[1]+copied,data)
                    copied+=len(data)
                if not positional:entry['position']=offset+copied
                return copied,0
            if size and not self.writable_pointer(args[1],size):return 0,14
            entry['handle'].seek(offset);data=entry['handle'].read(size)
            if data:self.machine.mem_write(args[1],data)
            if not positional:entry['position']=offset+len(data)
            return len(data),0
        if number==199: # lseek
            entry=self.files.get(args[0]&0xffffffff)
            if entry is None:return 0,9
            offset=args[1]-((1<<64) if args[1]>>63 else 0);whence=args[2]&0xffffffff
            if whence not in (0,1,2):raise ValueError(f'lseek whence {whence} is not implemented')
            base=(0,entry['position'],os.fstat(entry['handle'].fileno()).st_size if entry.get('handle') is not None else os.path.getsize(entry['host']) if whence==2 else 0)[whence]
            if base+offset<0:return 0,22
            entry['position']=base+offset;return entry['position'],0
        if number==470: # fstatat64(fd,path,buffer,flag), xnu vfs_syscalls.c fstatat64
            directory=args[0]&0xffffffff;path=self.c_string(args[1]);flag=args[3]&0xffffffff;event.update(path=path,flag=hex(flag))
            if flag&~(0x20|0x200|0x400|0x800|0x2000):return 0,22 # EINVAL: fstatat64's own mask.
            if flag&(0x400|0x2000):raise ValueError(f'fstatat64 flag {flag:#x} is not implemented: {path}') # AT_FDONLY, AT_RESOLVE_BENEATH. AT_REALDEV: this view has one volume.
            if not path:return 0,2
            import arm64_file_metadata as metadata
            if directory==0xfffffffe and not path.startswith('/'):
                try:base=self.working_directory
                except ValueError:return 0,70
                if not base:return 0,2
                path=os.path.join(base,path)
            if not path.startswith('/'): # An absolute path ignores the descriptor, as openat.
                entry=self.files.get(directory)
                if entry is None:return 0,9 # EBADF
                if not entry['directory']:return 0,20 # ENOTDIR
                try:base,_,_,_=metadata.descriptor_object(self,entry,True)
                except OSError as exc:return 0,metadata.error_code(self,exc)
                path=os.path.join(base,path)
            if flag&0x800 and self.symlink_in_path(path,False):return 0,62 # ELOOP: NAMEI_NOFOLLOW_ANY.
            try:_,host,info=metadata.lookup(self,path,flag&0x20)
            except OSError as exc:return 0,metadata.error_code(self,exc)
            if not self.writable_pointer(args[2],144):return 0,14
            try:data=self.stat_bytes(info,host,not bool(flag&0x20))
            except OSError as exc:return 0,metadata.error_code(self,exc)
            self.machine.mem_write(args[2],data);return 0,0
        if number in (338,340,341,342): # stat64, lstat64 and extended variants
            import arm64_file_metadata as metadata
            path=self.c_string(args[0]);event.update(path=path)
            try:_,host,info=metadata.lookup(self,path,number in (340,342))
            except OSError as exc:return 0,metadata.error_code(self,exc)
            if not self.writable_pointer(args[1],144):return 0,14
            if number in (341,342) and args[2] and not self.writable_pointer(args[3],8):return 0,14 # susize(xsecurity_size, 0)
            try:data=self.stat_bytes(info,host,number not in (340,342))
            except OSError as exc:return 0,metadata.error_code(self,exc)
            self.machine.mem_write(args[1],data)
            if number in (341,342) and args[2]:self.machine.mem_write(args[3],struct.pack('<Q',0)) # KAUTH_FILESEC_NONE
            return 0,0
        if number in (339,343) and (args[0]&0xffffffff) in self.files: # fstat64, fstat64_extended of an opened file
            entry=self.files[args[0]&0xffffffff]
            if not self.writable_pointer(args[1],144):return 0,14
            if number==343 and args[2] and not self.writable_pointer(args[3],8):return 0,14
            if entry.get('pipe'):
                data=bytearray(144);struct.pack_into('<H',data,4,0o010600);struct.pack_into('<H',data,6,1);payload=bytes(data)
            else:
                import arm64_file_metadata as metadata
                descriptor=metadata.host_fd(entry)
                try:
                    info=os.fstat(descriptor) if descriptor is not None else os.stat(entry['host'])
                    payload=self.stat_bytes(info,entry['host'],descriptor=descriptor)
                except OSError as exc:return 0,metadata.error_code(self,exc)
            self.machine.mem_write(args[1],payload)
            if number==343 and args[2]:self.machine.mem_write(args[3],struct.pack('<Q',0))
            return 0,0
        if number==343: # fstat64_extended on captured streams (1,2) or an unallocated descriptor.
            descriptor=args[0]&0xffffffff
            if descriptor not in (1,2):return 0,9
            if not self.writable_pointer(args[1],144) or (args[2] and not self.writable_pointer(args[3],8)):return 0,14
            data=bytearray(144);struct.pack_into('<H',data,4,0o010600);struct.pack_into('<H',data,6,1);struct.pack_into('<Q',data,8,descriptor);struct.pack_into('<i',data,112,4096)
            self.machine.mem_write(args[1],bytes(data))
            if args[2]:self.machine.mem_write(args[3],struct.pack('<Q',0))
            return 0,0
        if number in (345,346): # statfs64, fstatfs64
            import arm64_file_metadata as metadata
            fd=None
            try:
                if number==346:
                    entry=self.files.get(args[0]&0xffffffff)
                    if entry is None:return 0,9
                    if not entry.get('host'):return 0,22
                    host=entry['host'];fd=metadata.host_fd(entry)
                    info=os.fstat(fd) if fd is not None else os.stat(host)
                else:
                    path=self.c_string(args[0]);event.update(path=path)
                    _,host,info=metadata.lookup(self,path)
                if not self.writable_pointer(args[1],2168):return 0,14
                volume=os.fstatvfs(fd) if fd is not None else os.statvfs(host)
            except OSError as exc:return 0,metadata.error_code(self,exc)
            data=bytearray(2168) # struct statfs64: bsize, iosize, blocks, bfree, bavail, files, ffree, fsid, owner, type, flags, subtype, then names.
            struct.pack_into('<IiQQQQQiiIIII',data,0,volume.f_frsize,volume.f_bsize,volume.f_blocks,volume.f_bfree,volume.f_bavail,volume.f_files,volume.f_ffree,info.st_dev&0x7fffffff,0,0,0,self.mount_flags(host),0)
            data[72:72+6]=b'macrun';data[88:89]=b'/';data[1112:1112+11]=b'macrun-view' # Not APFS, and it does not pretend to be.
            self.machine.mem_write(args[1],bytes(data));return 0,0
        if number==344: # getdirentries64(fd,buffer,size,position): records for one read-only directory.
            descriptor,buffer,size,position=args[0]&0xffffffff,args[1],args[2],args[3]
            entry=self.files.get(descriptor)
            if entry is None:return 0,9
            if not entry['directory']:return 0,22 # EINVAL, as for a vnode that is not a directory.
            if not self.writable_pointer(buffer,size) or not self.writable_pointer(position,8):return 0,14
            import arm64_file_metadata as metadata
            try:self.directory_listing(entry)
            except OSError as exc:return 0,metadata.error_code(self,exc)
            # With 1024 bytes or more, xnu reserves the last 4 for flags; GETDIRENTRIES64_EOF is bit 0.
            extended=size>=1024;room=size-4 if extended else size
            data=bytearray();index=entry['position']
            while index<len(entry['names']):
                name,inode,kind=entry['names'][index];encoded=name.encode('utf8','surrogateescape')
                length=(1048+len(encoded)-1023+7)&~7 # EXT_DIRENT_LEN
                if len(data)+length>room:
                    if not data:return 0,22
                    break
                record=struct.pack('<QQHHB',inode,index+1,length,len(encoded),kind)+encoded
                data+=record+bytes(length-len(record));index+=1
            entry['position']=index
            self.machine.mem_write(buffer,bytes(data));self.machine.mem_write(position,struct.pack('<q',index))
            if extended:self.machine.mem_write(buffer+size-4,struct.pack('<I',1 if index>=len(entry['names']) else 0))
            return len(data),0
        if number in (92,406): # fcntl, fcntl_nocancel
            descriptor,command=args[0]&0xffffffff,args[1]&0xffffffff;event.update(command=command)
            if descriptor not in self.files and descriptor not in (1,2):return 0,9
            if command in (1,2):return 0,0 # F_GETFD, F_SETFD: close-on-exec is meaningless with no exec here.
            if self.files.get(descriptor,{}).get('kqueue'):
                if command==3:return 2,0 # F_GETFL: xnu kqueue_internal opens it FREAD|FWRITE, which is O_RDWR.
                raise ValueError(f'fcntl command {command} on a kqueue descriptor is not implemented')
            if command in (0,67): # F_DUPFD, F_DUPFD_CLOEXEC, xnu kern_descrip.c.
                minimum=args[2]&0xffffffff
                if minimum>=10240:return 0,22
                entry=self.files.get(descriptor)
                if entry is None:return 0,9
                if (entry.get('guard') or (0,0))[1]&2:return 0,1
                target=max(3,minimum)
                while target in self.files:target+=1
                self.files[target]=entry;return target,0
            if command==3: # F_GETFL: access mode | O_NONBLOCK (4) | O_APPEND (8), the open file's status flags.
                entry=self.files.get(descriptor,{})
                return entry.get('access',0)|(4 if entry.get('nonblocking') else 0)|(8 if entry.get('append') else 0),0
            if command==4: # F_SETFL: O_NONBLOCK/O_APPEND, kept on the open file (shared by its dups, as xnu's fileglob is).
                # O_NONBLOCK first mattered 2026-12-05: real SWBBuildService and xcodebuild read their pipes from a dispatch source until EAGAIN;
                # a read that parked instead held the queue that should answer the request, and both sides waited forever.
                if descriptor in self.files:self.files[descriptor].update(append=bool(args[2]&8),nonblocking=bool(args[2]&4))
                return 0,0
            if command in (7,66,92,94,8,9,10,90,91,93): # F_GETLK/F_SETLK/F_SETLKW/F_OFD_* advisory byte-range locks, xnu kern_descrip.c (struct flock, 24 bytes).
                entry=self.files.get(descriptor)
                if entry is None:return 0,9
                try:raw=bytearray(self.read(args[2],24))
                except (ValueError,UcError):return 0,14
                _,_,_,l_type,l_whence=struct.unpack('<qqihh',raw)
                if l_type not in (1,2,3) or l_whence not in (0,1,2):return 0,22
                if command in (7,66,92,94):
                    if not self.writable_pointer(args[2],24):return 0,14
                    struct.pack_into('<h',raw,20,2);self.machine.mem_write(args[2],bytes(raw));return 0,0
                if l_type==1 and entry.get('access')==1:return 0,9
                if l_type==3 and (not entry.get('writable') or entry.get('access')==0):return 0,9
                return 0,0
            if command==43: # F_SETSIZE: ftruncate equivalent.
                entry=self.files.get(descriptor)
                if entry is None:return 0,9
                if not entry.get('writable') or entry.get('access')==0:return 0,22
                try:os.ftruncate(entry['handle'].fileno(),args[2]);return 0,0
                except OSError as error:return 0,self.DARWIN_ERRNO.get(error.errno,error.errno)
            if command==42: # F_PREALLOCATE, sys/fcntl.h (struct fstore_t, 32 bytes on LP64): libcopyfile probes preallocation and ignores ENOTSUP on non-HFS/APFS volumes.
                if descriptor not in self.files:return 0,9
                if not self.writable_pointer(args[2],32):return 0,14
                return 0,45
            if command==44: # F_RDADVISE, from memory of xnu (struct radvisory {off_t, int}): a hint to read ahead. Measured on r58: real CoreNLP as it opens its data for a double-clicked word. This read-only view has nothing to read ahead, so a hint changes nothing.
                if not self.writable_pointer(args[2],12):return 0,14
                return 0,0
            if command in (63,64,99,100): # F_GETPROTECTIONCLASS, F_SETPROTECTIONCLASS, F_PUNCHHOLE, F_TRIM_ACTIVE_FILE: ENOTSUP on this disk.
                return 0,45
            if command in (45,48,55,62,73,76): # F_RDAHEAD, F_NOCACHE, F_GLOBAL_NOCACHE, F_NODIRECT, F_SETNOSIGPIPE, F_SINGLE_WRITER.
                return (0,0) if descriptor in self.files or descriptor in (1,2) else (0,9)
            if command==74:return 0,0 # F_GETNOSIGPIPE
            if command in (95,96): # F_SETCONFINED (95), F_GETCONFINED (96), xnu kern_descrip.c:1175. Measured asker: real libsqlite3 on Cache.db, r91.
                entry=self.files.get(descriptor)
                if entry is None:return 0,9
                if command==96:return int(bool(entry.get('confined'))),0
                if not (args[2]&0xffffffff):return 0,1 # EPERM: FG_CONFINED is immutable.
                if entry.get('confined'):return 0,0
                if sum(1 for other in self.files.values() if other is entry or (entry.get('handle') is not None and other.get('handle') is entry.get('handle')))!=1:return 0,35 # EAGAIN
                if not entry.get('clofork'):return 0,9 # EBADF: opened without O_CLOFORK.
                entry['confined']=True;return 0,0
            if command in (40,51,85): # F_FLUSH_DATA (40), F_FULLFSYNC (51), F_BARRIERFSYNC (85), sys/fcntl.h, xnu kern_descrip.c: flush buffered writes on an open vnode descriptor.
                if descriptor not in self.files:return 0,9
                handle=self.files[descriptor].get('handle')
                if handle is not None and self.files[descriptor].get('writable'):handle.flush()
                return 0,0
            if command in (50,102): # F_GETPATH (50), F_GETPATH_NOFIRMLINK (102): the descriptor's path, normalized, with every guest symbolic link resolved, as xnu's
                # vn_getpath names a vnode (a vnode has no link in its path). Streams have none, and macrun-view has no firmlinks. Measured 2026-12-12: libc's
                # getcwd is open(".") then F_GETPATH; with /var unresolved, real git init stored core.worktree=/private/var/... (its realpath) in .git/config.
                if descriptor not in self.files:return 0,9
                if not self.writable_pointer(args[2],1024):return 0,14 # The caller's buffer must hold MAXPATHLEN.
                path=os.path.normpath(self.files[descriptor]['path'])
                text=(self.guest_realpath(path) if path.startswith('/') else path).encode('utf8')+b'\0'
                if len(text)>1024:return 0,63 # ENAMETOOLONG
                self.machine.mem_write(args[2],text);return 0,0
            raise ValueError(f'fcntl command {command} is not implemented')
        if number==58: # readlink
            path=self.c_string(args[0]);event.update(path=path);link=self.link_at(path)
            if link is None:return 0,2 if self.host_path(path) is None else 22 # EINVAL: not a link.
            target=os.fsencode(os.readlink(link))[:args[2]] # Truncated without complaint, and not terminated.
            if target and not self.writable_pointer(args[1],len(target)):return 0,14
            if target:self.machine.mem_write(args[1],target)
            return len(target),0
        return None
    def process_architecture(self, pid, size):
        if size < 8:
            return 12, None
        if pid == self.guest_pid and self.main_header is not None:
            return 0, bytes(self.read(self.main_header+4, 8))
        if not 0 < pid < 0x80000000:
            return 3, None
        from arm64_codesign import executable_of
        from arm64_dyld import audit, select_arm64_slice
        from arm64_process import ProcessSupport
        path = executable_of(pid)
        if path is None or ProcessSupport.task_ended(pid):
            return 3, None
        try:
            if os.getpgid(pid) != os.getpgrp():
                return 3, None
            image = select_arm64_slice(audit.read_macho(path), allow_arm64e=True)
        except (OSError, ValueError, struct.error):
            return 3, None
        if image is None:
            return 3, None
        return 0, struct.pack('<II', 0x0100000c, image['cpuSubtype'])

    def main_uuid(self):
        """The main executable's LC_UUID, or zeros for a binary that has none."""
        if self.main_header is None:return bytes(16)
        _,_,_,_,count,size=struct.unpack('<6I',bytes(self.read(self.main_header,24)))
        commands=bytes(self.read(self.main_header+32,size));offset=0
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==0x1b:return commands[offset+8:offset+24]
            offset+=length
        return bytes(16)
    def time_trap(self,number,pc,poll=True):
        """arm64 machine-dependent clock traps: real host monotonic time, in mach ticks (guest_clock: 24 MHz, as on Apple silicon)."""
        value=guest_time.monotonic_ns();ticks=guest_time.ticks_from_ns(value)
        self.record(dict(kind='machdep',number=number,pc=hex(pc),returnValue=ticks))
        self.machine.reg_write(regs.UC_ARM64_REG_X0,ticks);self.machine.reg_write(regs.UC_ARM64_REG_PC,pc+4)
        if not poll:return
        self.poll_host_events(value)
    def poll_child_watch(self):
        """A child task has no input folder; its guest watch and thread dumps are polled here, at most once a second, from its own live folder.
        Also called from the idle wait (arm64_task_link), where a child blocked on another task spends its time."""
        if guest_time.monotonic()<getattr(self,'child_watch_next',0):return
        self.child_watch_next=guest_time.monotonic()+1;folder=os.environ['LUMENWING_CHILD_WATCH']
        import arm64_guest_watch;arm64_guest_watch.poll(self,os.path.join(folder,'input'))
        if os.path.exists(os.path.join(folder,'threads-dump-request')):
            from arm64_window_input import dump_threads;dump_threads(self,os.path.join(folder,'input'))
        if os.path.exists(os.path.join(folder,'state-dump-request')):
            os.unlink(os.path.join(folder,'state-dump-request'))
            try:
                import importlib,arm64_state_dump;importlib.reload(arm64_state_dump).dump(self,folder)
            except Exception as problem:self.record(dict(kind='state-dump',error=repr(problem))) # a failed question must not stop the task
    def poll_host_events(self,value=None):
        """Poll actual host events outside CPU execution, without changing guest registers."""
        if value is None:value=guest_time.monotonic_ns()
        self.clock_poll_deadline=value+1_000_000
        meter=self.__dict__.get('task_meter')
        if meter is not None:meter.tick()
        profile=self.__dict__.get('syscall_profile') if os.environ.get('LUMENWING_POLL_PROFILE')=='1' else None
        def timed(label,started):  # LUMENWING_POLL_PROFILE=1: time each host poll by part, in the syscall profile
            if profile is not None:
                row=profile.setdefault('poll:'+label,[0,0]);row[0]+=1;row[1]+=time.monotonic_ns()-started
        if os.environ.get('LUMENWING_HOST_VBLANK_PAGE')=='1':
            from arm64_display_timing import poll_refresh_page
            started=time.monotonic_ns();poll_refresh_page(self);timed('vblank-page',started)
        if os.environ.get('LUMENWING_INPUT_DIR'):
            from arm64_window_input import poll_input
            started=time.monotonic_ns();poll_input(self);timed('input',started)
        elif os.environ.get('LUMENWING_CHILD_WATCH'):self.poll_child_watch()
        support=self.__dict__.get('process_support')
        if support is not None:support.poll_kill_request(self.guest_pid)
        if os.environ.get('LUMENWING_NATIVE_CAPTURE_REQUEST') or os.environ.get('LUMENWING_LIVE_DIR'):
            # Explicit route C developer request only. All rendering remains in
            # Apple AppKit/CoreGraphics; no Apple instruction bytes are changed.
            from arm64_window_capture import poll_capture_request
            started=time.monotonic_ns();poll_capture_request(self);timed('capture-request',started)
    def bsd_finish(self,pc,value,failed=False):
        """Darwin's syscall return: the carry flag selects success or errno in x0."""
        flags=self.machine.reg_read(regs.UC_ARM64_REG_NZCV)&~(1<<29)
        if failed:flags|=1<<29
        self.machine.reg_write(regs.UC_ARM64_REG_NZCV,flags)
        self.machine.reg_write(regs.UC_ARM64_REG_X0,value);self.machine.reg_write(regs.UC_ARM64_REG_PC,pc+4)
    def mach_msg2(self,args,event):
        """Synchronous RPC to a kernel-owned virtual port, through mach_msg2_trap.

        This serves only the MIG routines in kernel_rpc. Delivery between guest ports,
        queues, blocking receives and timeouts are not implemented and raise explicitly.
        """
        data,options,bits_size,names,voucher_id,descriptors_name,sizes,timeout=args
        bits=bits_size&0xffffffff;send_size=bits_size>>32;remote=names&0xffffffff;local=names>>32
        message=voucher_id>>32;receive_name=descriptors_name>>32;receive_size=sizes&0xffffffff
        event.update(message=message,destination=hex(remote),options=hex(options))
        if options&3!=3:raise ValueError(f'mach_msg2 without a combined send and receive is not implemented: options={options:#x}, message={message}')
        port=self.ports.get(remote)
        if port is None:return 0x10000003 # MACH_SEND_INVALID_DEST
        if local!=receive_name or local not in self.ports:raise ValueError(f'mach_msg2 receive on a different port is not implemented: local={local:#x}, receive={receive_name:#x}')
        if bits&0xff00!=0x1500:raise ValueError(f'mach_msg2 reply disposition is not implemented: bits={bits:#x}')
        if not 24<=send_size<=4096:return 0x10000002 # MACH_SEND_MSG_TOO_SMALL
        body=bytes(self.read(data+24,send_size-24))
        if port['kind'] in ('debug_task','debug_thread'):
            event['debugRequest']=body[:48].hex()
        live=self.__dict__.get('live_session') # Live runs only: a kernel routine that stops pauses and runs again on new code, as a service does (arm64_ipc._call_handler).
        complex_reply,reply=live.run(lambda:self.kernel_rpc(port,remote,message,bits,body)) if live is not None else self.kernel_rpc(port,remote,message,bits,body)
        size=24+len(reply)
        if receive_size<size+8:raise ValueError(f'Kernel RPC reply exceeds the receive buffer: {size+8}>{receive_size}, message={message}')
        # Received form: the destination is the reply port, nothing to reply to, plus the default trailer.
        header=struct.pack('<IIIIiI',(0x80000000 if complex_reply else 0)|0x1200,size,0,local,0,message+100)
        self.machine.mem_write(data,header+reply+struct.pack('<II',0,8))
        event.update(replyMessage=message+100);return 0
    def kernel_rpc(self,port,name,message,bits,body):
        """Return (complex, reply body). Only defined routines exist; anything else blocks."""
        # NDR_record, little-endian. Always the kernel's own: some requests carry no body to copy.
        ndr=bytes((0,0,0,0,1,0,0,0))
        if port['kind']=='task' and message==4829:
            from arm64_vm_reallocate import reallocate
            return reallocate(self,name,body,ndr)
        if port['kind']=='task' and message==4804:
            # mach_vm_read: an actual private copy, returned by an OOL
            # descriptor. The caller owns and deallocates the copied pages.
            if len(body)!=24:raise ValueError('Malformed mach_vm_read request')
            source,size=struct.unpack_from('<QQ',body,8)
            if size>256*1024*1024:raise ValueError(f'mach_vm_read exceeds the copy budget: {size}')
            if source+size>1<<64:return False,ndr+struct.pack('<i',1)
            try:contents=bytes(self.read(source,size)) if size else b''
            except (ValueError,UcError):return False,ndr+struct.pack('<i',1)
            cursor=source
            for low,high,protection in self._overlapping_regions(source,source+size):
                if low<=cursor<=high:
                    if not protection&1:return False,ndr+struct.pack('<i',2)
                    cursor=high+1
                    if cursor>=source+size:break
            if size and cursor<source+size:return False,ndr+struct.pack('<i',1)
            address=0
            if size:
                error,address=self.map_anonymous(0,size,1,0,3)
                if error:return False,ndr+struct.pack('<i',error)
                self.machine.mem_write(address,contents)
            self.record(dict(kind='mach_vm',action='read',source=hex(source),bytes=size,copy=hex(address)))
            return True,struct.pack('<IQBBBBI',1,address,0,1,0,1,size)+ndr+struct.pack('<I',size)
        if port['kind']=='host' and message==425:
            # host_priv.defs kext_request. No kernel extension manager is
            # present here. Reject before consuming/copying request data;
            # the caller retains its input on a transport-level error.
            if len(body)!=36 or struct.unpack_from('<I',body)[0]!=1 or body[15]!=1:
                raise ValueError('Malformed kext_request request')
            return False,ndr+struct.pack('<i',46)
        if port['kind']=='host' and message==225:
            # mach_host.defs / host.c host_set_atm_diagnostic_flag. This
            # kernel has no CONFIG_ATM facility; apply XNU's entitlement
            # check, then its KERN_NOT_SUPPORTED branch, without changing
            # the diagnostic commpage value.
            if len(body)!=12:raise ValueError('Malformed host_set_atm_diagnostic_flag request')
            import plistlib
            from arm64_codesign import signature
            signed=signature(self.main_path) or {}
            xml=signed.get('entitlements')
            entitlements=plistlib.loads(xml[8:]) if xml else {}
            error=46 if entitlements.get('com.apple.private.set-atm-diagnostic-flag') is True else 8
            return False,ndr+struct.pack('<i',error)
        if port['kind']=='task' and message in (216,219):
            # IDEFoundation asks mach_task_self for HOST_VM_INFO64 while
            # launching. Neither host_statistics entry accepts a task port.
            # XNU host.c rejects the failed host conversion before copyout.
            if len(body)!=16:raise ValueError('Malformed host statistics request')
            return False,ndr+struct.pack('<i',22) # KERN_INVALID_HOST
        if port['kind']=='host' and message in (204,216):
            # host_processor_info and host_statistics see the same counters.
            # The guest exposes one logical CPU, backed by the scheduler's
            # aggregate user/system/idle/nice ticks (one 100 Hz counter each).
            if message==204:
                if len(body)!=12:raise ValueError('Malformed host_processor_info request')
                if struct.unpack_from('<i',body,8)[0]!=2:return False,ndr+struct.pack('<i',4)
            else:
                if len(body)!=16:raise ValueError('Malformed host_statistics request')
                flavor,count=struct.unpack_from('<iI',body,8)
                if flavor!=3:return False,ndr+struct.pack('<i',4)
                if count<4:return False,ndr+struct.pack('<i',5)
            try:
                with open('/proc/stat') as stream:cpu=stream.readline().split()
            except OSError:return False,ndr+struct.pack('<i',5)
            if not cpu or cpu[0]!='cpu' or len(cpu)<9:raise ValueError('Host CPU statistics are unavailable')
            ticks=list(map(int,cpu[1:]))
            user,nice,system,idle,iowait,irq,softirq,steal=ticks[:8]
            values=(user,system+irq+softirq,idle+iowait+steal,nice)
            rate=os.sysconf('SC_CLK_TCK')
            counters=tuple((value*100//rate)&0xffffffff for value in values)
            if message==204: # PROCESSOR_CPU_LOAD_INFO, OOL array owned by the caller
                error,address=self.map_anonymous(0,16,1,0,3)
                if error:return False,ndr+struct.pack('<i',error)
                self.machine.mem_write(address,struct.pack('<4I',*counters))
                return True,struct.pack('<IQBBBBI',1,address,0,1,0,1,16)+ndr+struct.pack('<II',1,4)
            return False,ndr+struct.pack('<iI4I',0,4,*counters)
        if port['kind']=='host' and message==206: # host_get_clock_service(host,clock_id,&clock)
            if len(body)!=12:raise ValueError('Malformed host_get_clock_service request')
            clock=struct.unpack_from('<i',body,8)[0]
            if clock not in (0,1):return False,ndr+struct.pack('<i',4) # KERN_INVALID_ARGUMENT
            if clock in self.clock_ports:self.send_right(self.clock_ports[clock])
            else:self.clock_ports[clock]=self.new_port('clock',clock=clock)
            # mach_msg_body_t, then a port descriptor delivering a send right (PORT_SEND=17, PORT_DESCRIPTOR=0).
            return True,struct.pack('<IIIHBB',1,self.clock_ports[clock],0,0,17,0)
        if port['kind']=='clock' and message==1000: # clock_get_time(clock,&time): xnu clock_oldops.c, mach_timespec_t {u32 seconds, i32 nanoseconds}. Clock 0 is the system clock, 1 the calendar. Measured asker: a real XPC service starting.
            if body:raise ValueError('Malformed clock_get_time request')
            seconds,nanoseconds=divmod(guest_time.time_ns() if port['clock']==1 else guest_time.monotonic_ns(),1000000000)
            return False,ndr+struct.pack('<iIi',0,seconds&0xffffffff,nanoseconds)
        if port['kind']=='host' and message==217: # host_request_notification(host,type,port), named from memory of mach_host.defs. Measured asker: real libdispatch's calendar-change registration, r73, real Xcode's workspace window.
            # Port descriptor, NDR, type: 1 CALENDAR_CHANGE or 2 CALENDAR_SET, from memory of host_info.h. Accepted and the right is held, as a real kernel does. Nothing here changes the calendar, so it is never sent, and a clock jump across a restore goes unreported.
            if len(body)<4 or struct.unpack_from('<i',body,len(body)-4)[0] not in (1,2):raise ValueError(f'host_request_notification form {body.hex()} is not implemented; no reply was synthesized')
            return False,ndr+struct.pack('<i',0)
        if port['kind']=='host' and message==412: # host_get_special_port(host_priv,node,which,&port)
            if len(body)!=16:raise ValueError('Malformed host_get_special_port request')
            # xnu host.c: an unprivileged host port converts to HOST_PRIV_NULL, so every id is KERN_INVALID_ARGUMENT.
            # This task's host port is the unprivileged one: no launchd granted it host_priv.
            return False,ndr+struct.pack('<i',4)
        if port['kind']=='host' and message==200: # host_info(host,flavor,info,&count)
            if len(body)!=16:raise ValueError('Malformed host_info request')
            flavor,count=struct.unpack_from('<ii',body,8)
            if flavor==12: # HOST_PREFERRED_USER_ARCH, SDK host_info.h: {cpu_type, cpu_subtype}. Measured asker: real trustd. arm64e is what this cache's system code is, and the slice chosen for a real daemon.
                if count<2:return False,ndr+struct.pack('<i',5)
                return False,ndr+struct.pack('<ii2i',0,2,0x100000c,2)
            if flavor==1: # HOST_BASIC_INFO, from memory of SDK host_info.h: max_cpus, avail_cpus, memory_size (natural_t, capped at 2 GiB as xnu does),
                # cpu_type, cpu_subtype, cpu_threadtype, physical_cpu, physical_cpu_max, logical_cpu, logical_cpu_max, then u64 max_mem: 12 words.
                # The same answers as hw.ncpu (one emulated CPU), host_info 12 (arm64e) and hw.memsize. Asked 2026-11-30 by a real CoreSimulator helper booting a device.
                if count<1:return False,ndr+struct.pack('<i',5)
                memory=os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_PHYS_PAGES')
                words=struct.unpack('<12I',struct.pack('<iiIiiiiiiiQ',1,1,min(memory,0x80000000),0x100000c,2,0,1,1,1,1,memory))
                count=min(count,12)
                return False,ndr+struct.pack(f'<ii{count}I',0,count,*words[:count])
            if flavor!=5:raise ValueError(f'host_info flavor {flavor} is not implemented; no reply was synthesized')
            if count<8:return False,ndr+struct.pack('<i',5) # KERN_FAILURE
            # HOST_PRIORITY_INFO: kernel, system, server, user, depress, idle, minimum, maximum.
            return False,ndr+struct.pack('<ii8i',0,8,80,80,64,31,0,0,0,79)
        if port['kind']=='task' and message==3450: # task_map_corpse_info_64(task,corpse,&address,&size), named from real libsystem_kernel. Measured asker: real CoreSymbolication's CSCppMachTask, r71, under real DVTStackBacktrace.
            # This task is alive, not a crash corpse, and this kernel makes none. KERN_INVALID_ARGUMENT, from memory of xnu for a task that is no corpse.
            return False,ndr+struct.pack('<i',4)
        if port['kind']=='task' and message==3405: # task_info(task,flavor,info,&count)
            if len(body)!=16:raise ValueError('Malformed task_info request')
            flavor,count=struct.unpack_from('<ii',body,8)
            if flavor==17:
                # TASK_DYLD_INFO {all_image_info_addr, all_image_info_size, all_image_info_format}: five words. This loader publishes no
                # dyld_all_image_infos block, so the task has none registered, and xnu answers that with success and zeros (the task's
                # fields start at 0 until dyld sets them). Not an invented pointer. Was KERN_NOT_SUPPORTED, which real JavaScriptCore turns
                # into a crash: libpas _pas_scavenger_notify_eligibility_if_needed (0x1a0414b2c) asks for this, crashes with 0x47 when
                # the call fails, and with address 0 leaves the scavenger off until dyld is ready. Measured 2026-12-07: opening a
                # project made +[WebView initialize] -> JSC::initialize, and Xcode crashed there.
                if count<5:return False,ndr+struct.pack('<i',4)
                return False,ndr+struct.pack('<iI',0,5)+bytes(20)
            if flavor==15: # TASK_AUDIT_TOKEN: auid, euid, egid, ruid, rgid, pid, asid, pidversion.
                if count<8:return False,ndr+struct.pack('<i',4)
                # A live process's pid version is nonzero (libxpc asserts it); this is the PID's first generation.
                return False,ndr+struct.pack('<ii8I',0,8,0xffffffff,os.geteuid(),os.getegid(),os.getuid(),os.getgid(),self.guest_pid,0,1)
            if flavor==28: # TASK_FLAGS_INFO, number and bits from memory of task_info.h: TF_LP64 1, TF_64B_DATA 2: this is a 64-bit task. Measured asker: real CSTaskIs64Bit, r71, under real DVTStackBacktrace.
                if count<1:return False,ndr+struct.pack('<i',4)
                return False,ndr+struct.pack('<iiI',0,1,3)
            raise ValueError(f'Kernel RPC 3405 to a task port is not implemented for task_info flavor {flavor}; no reply was synthesized')
        if port['kind']=='task' and message==3409:
            if len(body)!=12:raise ValueError('Malformed task_get_special_port request')
            which=struct.unpack_from('<i',body,8)[0]
            if which not in self.special_ports and which not in (4,7,9,10,11):
                raise ValueError(f'task_get_special_port {which} is not implemented')
            value=self.special_ports.get(which,0)
            if value:
                if value not in self.ports:raise ValueError('Stored special port is invalid; dead-right conversion is not implemented')
                self.send_right(value)
            return True,struct.pack('<IIIHBB',1,value,0,0,17,0)
        if port['kind']=='task' and message==3410:
            if len(body)!=28 or struct.unpack_from('<I',body)[0]!=1:raise ValueError('Malformed task_set_special_port request')
            which=struct.unpack_from('<i',body,24)[0];value=struct.unpack_from('<I',body,4)[0]
            if which in (1,2):return False,ndr+struct.pack('<i',8) # csr config0: KERN_NO_ACCESS.
            if which not in (4,7,9,10,11):return False,ndr+struct.pack('<i',4)
            if value:
                target=self.ports.get(value)
                if target is None:raise ValueError('task_set_special_port with an unknown right needs IPC copyin; not implemented')
                if body[14]!=19:raise ValueError('task_set_special_port disposition other than COPY_SEND is not implemented')
                if not target.get('receive') and target['kind'] not in ('task','thread','host'):
                    raise ValueError('task_set_special_port of a send-only guest name needs object/name separation; not implemented')
                if target['urefs']<=0 or target.get('receive') and not target.get('send'):
                    raise ValueError('task_set_special_port without a send right is not implemented')
                # A stored kernel reference is NOT another client user reference.
                target['special_refs']=target.get('special_refs',0)+1
            previous=self.special_ports.get(which,0)
            if previous:
                old=self.ports.get(previous)
                # A port whose task ended, or an inherited bootstrap port (held from the start by this kernel, not by a set), has no count to drop.
                if old is not None and old.get('special_refs'):old['special_refs']-=1
            self.special_ports[which]=value
            return False,ndr+struct.pack('<i',0)

        if port['kind']=='task' and message==8000: # xnu kern/restartable.c _ranges_validate.
            if len(body)<12:raise ValueError('Malformed restartable ranges request')
            count=struct.unpack_from('<I',body,8)[0]
            if count>64 or len(body)!=12+16*count:raise ValueError('Malformed restartable ranges count')
            ranges=sorted(struct.unpack_from('<QHHI',body,12+16*i) for i in range(count))
            invalid=not count or any(length>4096 or recovery>4096 or flags or
                start+length>0xffffffffffffffff or start+recovery>0xffffffffffffffff
                for start,length,recovery,flags in ranges)
            invalid=invalid or any(a[0]+a[1]>b[0] for a,b in zip(ranges,ranges[1:]))
            if invalid:return False,ndr+struct.pack('<i',4)
            threads=getattr(self,'threads',{})
            if self.restartable_registrations or sum(getattr(t,'state',None)!='exited' for t in threads.values())>1:
                return False,ndr+struct.pack('<i',46) # release kernels register once, before other threads.
            self.restartable_registrations=1;self.restartable_ranges=ranges
            return False,ndr+struct.pack('<i',0)
        if port['kind']=='task' and message==8001:
            if body:raise ValueError('Malformed restartable synchronize request')
            self.reset_restartable_pcs()
            return False,ndr+struct.pack('<i',0)

        if port['kind']=='task' and message==4811: # _kernelrpc_mach_vm_map (libsyscall mach_vm_map's non-trap path)
            # mach_msg_body_t, port descriptor(object), NDR, address, size, mask, flags, offset, copy,
            # cur_protection, max_protection, inheritance: MIG's 4-byte packing, 76 bytes after the header.
            if len(body)!=76 or struct.unpack_from('<I',body,0)[0]!=1:raise ValueError('Malformed _kernelrpc_mach_vm_map request')
            memory_object=struct.unpack_from('<I',body,4)[0]
            address,size,mask,flags,offset,copy,current,maximum,inheritance=struct.unpack_from('<QQQiQiiii',body,24)
            # XNU vm_map_enter_mem_object treats !IP_VALID(port), including
            # MACH_PORT_DEAD, as anonymous backing and ignores object offset/copy.
            if memory_object not in (0,0xffffffff):raise ValueError(f'mach_vm_map of memory object port {memory_object:#x} is not implemented; no reply was synthesized')
            # Anonymous backing has no named-entry permission ceiling to
            # intersect. XNU strips IS_MASK before installing its protections.
            current&=~0x40;maximum&=~0x40
            if (current|maximum)&~7 or not 0<=inheritance<=2 or size==0:return False,ndr+struct.pack('<i',4) # KERN_INVALID_ARGUMENT
            if flags&~self.VM_MAP_FLAGS:raise ValueError(f'Unsupported Mach VM allocation flags {flags:#x}')
            # Inheritance only matters at fork, which this one-task kernel never performs; it is validated, not stored.
            result,mapped=self.map_anonymous(address,size,flags&0xffffffff,mask,current,maximum)
            if result:return False,ndr+struct.pack('<i',result) # mig_reply_error_t: NDR + RetCode
            return False,ndr+struct.pack('<iQ',0,mapped)
        if port['kind']=='task' and message==4807: # mach_vm_copy(task,source,size,dest): xnu vm_map_copyin, then vm_map_copy_overwrite.
            if len(body)!=32:raise ValueError('Malformed mach_vm_copy request') # NDR, then three 64-bit values (MIG packing 4).
            source,size,dest=struct.unpack_from('<QQQ',body,8)
            if not size:return False,ndr+struct.pack('<i',0) # copyin of zero bytes yields no copy; overwrite with none succeeds.
            # The budget bounds one transient host copy. Real CALayer tinting of real Xcode's 360x27057 license text copies 39 MB (r49).
            if size>256*1024*1024:raise ValueError(f'mach_vm_copy of {size:#x} bytes exceeds the copy budget; no reply was synthesized')
            if source+size>1<<64 or dest+size>1<<64:return False,ndr+struct.pack('<i',1) # KERN_INVALID_ADDRESS
            try:contents=bytes(self.read(source,size)) # Maps image and cache pages on the way.
            except (ValueError,UcError):return False,ndr+struct.pack('<i',1) # copyin: KERN_INVALID_ADDRESS
            def covered(start,length,need):
                cursor=start
                for low,high,protection in self._overlapping_regions(start,start+length):
                    if low<=cursor<=high:
                        if protection&need!=need:return 2 # KERN_PROTECTION_FAILURE
                        cursor=high+1
                        if cursor>=start+length:return 0
                return 1 # KERN_INVALID_ADDRESS: a hole in the range
            error=covered(source,size,1) or covered(dest,size,2)
            if error:return False,ndr+struct.pack('<i',error)
            self.machine.mem_write(dest,contents) # One task: the overwrite is an immediate private copy.
            return False,ndr+struct.pack('<i',0)
        if port['kind']=='task' and message==4813: # mach_vm_remap: 13 routines into mach_vm.defs, read from libobjc's real caller.
            # mach_msg_body_t, port descriptor(src_task), NDR, target_address, size, mask, flags, src_address, copy, inheritance.
            if len(body)!=68 or struct.unpack_from('<I',body,0)[0]!=1:raise ValueError('Malformed mach_vm_remap request')
            source_task=struct.unpack_from('<I',body,4)[0]
            target,size,mask,flags,source,copy,inheritance=struct.unpack_from('<QQQiQii',body,24)
            if source_task!=self.SELF:raise ValueError(f'mach_vm_remap from task port {source_task:#x} is not implemented; no reply was synthesized')
            if flags&~self.VM_MAP_FLAGS:raise ValueError(f'Unsupported mach_vm_remap flags {flags:#x}')
            if not size or not 0<=inheritance<=2:return False,ndr+struct.pack('<i',4) # KERN_INVALID_ARGUMENT
            first=source&~(self.PAGE-1);span=((source+size+self.PAGE-1)&~(self.PAGE-1))-first
            if not copy:
                # Shared: both addresses show the same pages, as xnu's copy=FALSE. Needs one allocation this kernel backs with host memory, which
                # can be mapped twice. Image and cache pages, and a range crossing allocations, stop by name.
                hit=self.allocations.containing(first)
                owner=hit[0] if hit is not None and first+span<=hit[0]+hit[1] else None
                pieces=None
                if owner is None and hit is not None and hit[0] in self.hosts:
                    # 2026-11-29, real Xcode opening its template chooser: one 4 MB range over two adjacent allocations (1 MB + 3 MB), each backed by a
                    # different host block. When every page of the range lies in some host-backed allocation, the target is split at the same boundaries
                    # and each part maps the same host pages as its source part, so both addresses still show the same memory.
                    pieces=[];cursor=first
                    while cursor<first+span:
                        piece=self.allocations.containing(cursor)
                        if piece is None or piece[0] not in self.hosts:pieces=None;break
                        end=min(piece[0]+piece[1],first+span);pieces.append((cursor,end-cursor,piece[0]));cursor=end
                if pieces:
                    current=next((protection for low,high,protection in self._overlapping_regions(first,first+1) if low<=first<=high),0)
                    if any(protection!=current for low,high,protection in self._overlapping_regions(first,first+span)):
                        raise ValueError(f'mach_vm_remap sharing {first:#x}+{span:#x} over pieces with different protections is not implemented; no reply was synthesized')
                    maximum=min(self.max_protections.get(base,7) for _,_,base in pieces)
                    result,mapped=self.map_anonymous(target,span,flags&0xffffffff,mask,current,maximum)
                    if result:return False,ndr+struct.pack('<i',result)
                    for start,length,base in pieces[1:]:self.clip_allocation(mapped+start-first)
                    for start,length,base in pieces:
                        host,offset=self.hosts[base];offset+=start-base;at=mapped+start-first
                        self.machine.mem_unmap(at,length);self.machine.mem_map_ptr(at,length,current,host.address+offset)
                        self.hosts[at]=(host,offset);host.retain(offset,length)
                    self.record(dict(kind='vm',action='remap shared pieces',source=hex(first),size=hex(span),target=hex(mapped),pieces=len(pieces)))
                    return False,ndr+struct.pack('<iQii',0,mapped,current,maximum)
                if owner is None or owner not in self.hosts:
                    near=[(hex(a),hex(s),a in self.hosts) for a,s in (self.allocations.containing(p) or (None,None) for p in range(first,first+span,self.PAGE*64)) if a is not None]
                    raise ValueError(f'mach_vm_remap sharing {first:#x}+{span:#x}, which is not one host-backed allocation, is not implemented; no reply was synthesized. '
                                     f'containing={hit and (hex(hit[0]),hex(hit[1]))} host-backed={hit is not None and hit[0] in self.hosts} spans={sorted(set(near))[:8]} '
                                     f'regions={[(hex(l),hex(h),p) for l,h,p in self._overlapping_regions(first,first+span)][:8]} '
                                     f'hosts={[(hex(a),id(self.hosts[a][0]),hex(getattr(self.hosts[a][0],"address",0)),hex(self.hosts[a][1])) for a,s in sorted(set((x[0],x[1]) for x in (self.allocations.containing(p) for p in range(first,first+span,self.PAGE*64)) if x)) if a in self.hosts]}')
                current=next((protection for low,high,protection in self._overlapping_regions(first,first+1) if low<=first<=high),0);maximum=self.max_protections.get(owner,7)
                result,mapped=self.map_anonymous(target,span,flags&0xffffffff,mask,current,maximum)
                if result:return False,ndr+struct.pack('<i',result)
                host,offset=self.hosts[owner];offset+=first-owner
                self.machine.mem_unmap(mapped,span);self.machine.mem_map_ptr(mapped,span,current,host.address+offset)
                self.hosts[mapped]=(host,offset);host.retain(offset,span)
                return False,ndr+struct.pack('<iQii',0,mapped,current,maximum)
            if span>16*1024*1024:raise ValueError(f'mach_vm_remap of {span:#x} bytes exceeds the copy budget; no reply was synthesized')
            try:contents=bytes(self.read(first,span)) # Maps image and cache pages on the way.
            except (ValueError,UcError):return False,ndr+struct.pack('<i',1) # KERN_INVALID_ADDRESS
            current=7;covered=first
            for low,high,protection in self._overlapping_regions(first,first+span):
                if low<=covered<=high:
                    current&=protection;covered=high+1
                    if covered>=first+span:break
            if covered<first+span:return False,ndr+struct.pack('<i',1)
            # The source's own maximum where this kernel recorded one. Image segments record none, so their current protection stands for it.
            hit=self.allocations.containing(first)
            owner=hit[0] if hit is not None else None
            maximum=self.max_protections.get(owner,7) if owner is not None else current
            result,mapped=self.map_anonymous(target,span,flags&0xffffffff,mask,current,maximum)
            if result:return False,ndr+struct.pack('<i',result)
            self.machine.mem_write(mapped,contents) # A private copy, as copy=TRUE asks; the source is not shared.
            return False,ndr+struct.pack('<iQii',0,mapped,current,maximum)
        if port['kind']=='task' and message==4816: # mach_vm_region(task,&address,&size,flavor,info,&count,&object_name). r49: real CA::Render::Shmem::new_shmem asks whether an image's bytes can only be read.
            # Request NDR, address, flavor, count. Reply per real _mach_vm_region 0x18054c830: complex, null port descriptor, NDR, address, size, count, info. Per xnu vm_map_region: the object name is
            # null, and a count under 9 is KERN_INVALID_ARGUMENT. Only this kernel's own allocations are answered. An address elsewhere stops: images and the cache keep no map a real answer could come from.
            if len(body)!=24:raise ValueError('Malformed mach_vm_region request')
            address,flavor,count=struct.unpack_from('<QiI',body,8)
            if flavor!=9:raise ValueError(f'mach_vm_region flavor {flavor} is not implemented; no reply was synthesized') # VM_REGION_BASIC_INFO_64
            if count<9:return False,ndr+struct.pack('<i',4)
            owner=self.allocations.containing(address)
            if owner is None:raise ValueError(f'mach_vm_region of {address:#x}, outside this kernel\'s allocations, is not implemented; no reply was synthesized')
            base,end=owner[0],owner[0]+owner[1]
            # Stretches of one protection, as vm_map entries would be. Not given to Unicorn means protection none (unbacked).
            pieces=[];at=base
            for low,high,current in self._overlapping_regions(base,end):
                if low>at:pieces.append([at,low,0])
                first=max(low,base);last=min(high+1,end)
                if pieces and pieces[-1][1]==first and pieces[-1][2]==current:pieces[-1][1]=last
                else:pieces.append([first,last,current])
                at=last
            if at<end:pieces.append([at,end,0])
            start,stop,current=next(piece for piece in pieces if piece[0]<=address<piece[1])
            # Inferred, labelled: inheritance is the default VM_INHERIT_COPY, as this kernel does not keep it; not shared, offset 0, default behaviour and unwired suit its private anonymous memory.
            info=struct.pack('<iiIIIQiHxx',current,self.max_protections.get(base,7),1,0,0,0,0,0)
            return True,struct.pack('<IIIHBB',1,0,0,0,17,0)+ndr+struct.pack('<QQI',start,stop-start,9)+info
        if port['kind']=='task' and message==4822: # mach_vm_deferred_reclamation_buffer_allocate(task,capacity,max_capacity)
            # xnu vm_user.c returns KERN_NOT_SUPPORTED without CONFIG_DEFERRED_RECLAIM. This kernel has no deferred reclaim.
            if len(body)!=16:raise ValueError('Malformed mach_vm_deferred_reclamation_buffer_allocate request')
            return False,ndr+struct.pack('<i',46) # KERN_NOT_SUPPORTED
        if port['kind']=='task' and message==3418: # semaphore_create(task,&semaphore,policy,value)
            if len(body)!=16:raise ValueError('Malformed semaphore_create request')
            policy,value=struct.unpack_from('<ii',body,8)
            if value<0 or not 0<=policy<=7:return False,ndr+struct.pack('<i',4) # KERN_INVALID_ARGUMENT
            semaphore=self.new_port('semaphore',policy=policy,value=value)
            return True,struct.pack('<IIIHBB',1,semaphore,0,0,17,0)
        import arm64_scout
        if arm64_scout.enabled():
            arm64_scout.note(self,'kernel rpc',f'{message} to a {port["kind"]} port',f'MIG {arm64_scout.MIG_BAD_ID}')
            return False,ndr+struct.pack('<i',arm64_scout.MIG_BAD_ID)
        raise ValueError(f'Kernel RPC {message} to a {port["kind"]} port is not implemented; no reply was synthesized')
    # Flags whose effect does not change observable single-thread right semantics here.
    # Context guards and the optional send right are honoured; others only tag the port.
    # 0x2000 MPO_ENFORCE_REPLY_PORT_SEMANTICS: xnu mach_port.c only reads it for MPO_SERVICE_PORT, whose type bits stop below.
    PORT_FLAGS=0x1|0x2|0x4|0x8|0x10|0x20|0x40|0x80|0x100|0x1000|0x2000
    QLIMIT_MAX=1024 # MACH_PORT_QLIMIT_MAX
    def new_port(self,kind,**fields):
        name=self.next_port;self.next_port+=0x100
        self.ports[name]=dict(kind=kind,urefs=1,**fields);return name
    def send_right(self,name):
        """One more user reference to a kernel port this task already names."""
        self.ports[name]['urefs']+=1
        if self.ports[name].get('receive'):self.ports[name]['send']=True
        return name
    def port_deallocate(self,task,name):
        if task!=self.SELF:return 16 # KERN_INVALID_TASK
        port=self.ports.get(name)
        if port is None:return 15 # KERN_INVALID_NAME
        if port['urefs']<=0 or port.get('receive') and not port.get('send'):return 17 # KERN_INVALID_RIGHT
        port['urefs']-=1
        # The task's own well-known kernel ports keep their names when references reach zero.
        if not port['urefs']:
            if port.get('receive'):port['send']=False
            elif port['kind'] not in ('task','thread','host') and not port.get('transit_refs',0):self.remove_port(name,port)
        return 0
    def port_mod_refs(self,task,name,right,delta):
        if task!=self.SELF:return 16
        delta-=(1<<32) if delta&(1<<31) else 0
        if right>=6:return 18 # MACH_PORT_RIGHT_NUMBER; validate before null/dead name.
        if name in (0,0xffffffff):return 0 if right in (0,2) else 15 # Null/dead names: send rights are a no-op, otherwise KERN_INVALID_VALUE.
        port=self.ports.get(name)
        if port is None:return 15 # KERN_INVALID_NAME
        if right==0: # MACH_PORT_RIGHT_SEND
            if port.get('receive') and not port.get('send'):return 17
            if port['urefs']+delta<0:return 18
            port['urefs']+=delta
            if not port['urefs'] and port['kind'] not in ('task','thread','host') and not port.get('transit_refs',0):self.remove_port(name,port)
            return 0
        if right==1: # MACH_PORT_RIGHT_RECEIVE: only releasing it is meaningful.
            if not port.get('receive'):return 17
            if delta!=-1:return 18 if delta else 0
            if port.get('special_refs'):raise ValueError('Destroying a receive right retained by a special port needs dead-name IPC; not implemented')
            self.remove_port(name,port);return 0
        raise ValueError(f'mach_port_mod_refs right {right} is not implemented')
    def remove_port(self,name,port):
        del self.ports[name]
        retained=port.pop('entry_region_ref',None)
        if retained is not None:retained[0].release(retained[1],retained[2])
        if port['kind']=='clock':del self.clock_ports[port['clock']]
    def port_construct(self,task,options,context,pointer):
        if task!=self.SELF:return 16
        if not self.writable_pointer(pointer,4):return 1
        flags=struct.unpack('<I',bytes(self.read(options,4)))[0]
        if flags&~self.PORT_FLAGS:raise ValueError(f'Unsupported mach_port_construct flags {flags:#x}')
        limit=None
        if flags&2: # MPO_QLIMIT: mach_port_options_t { flags, mpl { mpl_qlimit } }. xnu rejects above the maximum.
            limit=struct.unpack('<I',bytes(self.read(options+4,4)))[0]
            if limit>self.QLIMIT_MAX:return 18 # KERN_INVALID_VALUE
        name=self.new_port('guest',receive=True,send=bool(flags&0x10),guard=context if flags&1 else None,flags=flags)
        if limit is not None and hasattr(self,'ipc_ports'):
            self._port(name);self.ipc_ports[name]['qlimit']=limit # Message delivery's queue honours the limit asked for.
        self.machine.mem_write(pointer,struct.pack('<I',name));return 0
    def allocate(self,task,pointer,size,flags,mask=0,protection=3):
        if task!=self.SELF:return 16 # KERN_INVALID_TASK
        if not self.writable_pointer(pointer):return 1 # KERN_INVALID_ADDRESS
        if flags&0x400000:
            # Bit 22 is outside vm_statistics.h VM_FLAGS_USER_ALLOCATE.
            # Reject this unsupported request before creating a mapping.
            return 4
        if flags&~self.VM_MAP_FLAGS:raise ValueError(f'Unsupported Mach VM allocation flags {flags:#x}')
        if protection&~7:return 4 # KERN_INVALID_ARGUMENT
        if size==0:
            self.machine.mem_write(pointer,bytes(8));return 0
        # With VM_FLAGS_ANYWHERE the incoming value is not an address request: guests
        # may leave it uninitialized. Only a fixed request reads it.
        requested=0 if flags&1 else struct.unpack('<Q',bytes(self.read(pointer,8)))[0]
        result,address=self.map_anonymous(requested,size,flags,mask,protection)
        if result:return result
        self.machine.mem_write(pointer,struct.pack('<Q',address));return 0
    def map_anonymous(self,requested,size,flags,mask,protection,max_protection=7):
        """Map zero-filled memory for this task: (kern_return, address). Shared by the
        mach_vm_allocate/map traps and the _kernelrpc_mach_vm_map MIG routine."""
        span=(size+self.PAGE-1)&~(self.PAGE-1)
        anywhere=bool(flags&1);alignment=(mask|(self.PAGE-1))+1
        if not anywhere and flags&self.VM_FLAGS_OVERWRITE:
            result,address=self.overwrite_anonymous(requested,span,alignment,protection,max_protection)
            if not result and flags&self.VM_FLAGS_PURGABLE:
                # A new anonymous purgeable object starts nonvolatile, even
                # when VM_FLAGS_OVERWRITE replaced an older mapping.
                self.__dict__.setdefault('purgable',{})[address]=[span,0]
            if not result and flags&self.VM_FLAGS_PERMANENT:self.__dict__.setdefault('permanent_ranges',[]).append((address,address+span))
            return result,address
        reserve=self.is_unbacked_reservation(span,protection,max_protection)
        if reserve:
            if self.unbacked_bytes()+span>self.UNBACKED_LIMIT:return 6,0
        elif span>self.budget.limit-self.budget.used:return 6,0 # KERN_RESOURCE_SHORTAGE
        if alignment&(alignment-1):raise ValueError(f'Unsupported Mach VM alignment mask {mask:#x}')
        if anywhere and flags&8:
            # VM_FLAGS_RANDOM_ADDR: choose a genuinely random, aligned hole.
            # Bound retries like XNU's vm_map_random_address_for_size; no pages
            # or budget are consumed when no candidate fits.
            import secrets
            slots=((1<<47)-span)//alignment
            if slots<=1:return 3,0
            for _ in range(1000):
                address=(1+secrets.randbelow(slots-1))*alignment
                if self.available(address,span):break
            else:return 3,0
        elif anywhere:address=(self.next_address+alignment-1)&~(alignment-1)
        else:
            address=requested&~(self.PAGE-1)
            if address&(alignment-1):return 4,0
        if not self.available(address,span):return 3,0 # KERN_NO_SPACE
        self.map_region(address,span,protection,max_protection)
        if flags&self.VM_FLAGS_PURGABLE:self.__dict__.setdefault('purgable',{})[address]=[span,0]
        if flags&self.VM_FLAGS_PERMANENT:self.__dict__.setdefault('permanent_ranges',[]).append((address,address+span))
        if not reserve:self.budget.claim(span)
        self.allocations[address]=span;self.mapped_bytes+=span
        if max_protection!=7:self.max_protections[address]=max_protection
        if anywhere and not flags&8:self.next_address=address+span
        return 0,address
    LAZY_BYTES=256*1024*1024
    # Permanent no-access address space uses no host pages. Bound it
    # independently so libmalloc can reserve its arena without enlarging the
    # host-backed mapping budget.
    UNBACKED_LIMIT=128*1024**3
    def is_unbacked_reservation(self,span,protection,max_protection):
        return span>=self.LAZY_BYTES and protection==max_protection==0

    def unbacked_bytes(self):
        return sum(last-first for first,last in self.unbacked)

    def map_region(self,address,span,protection,max_protection=7):
        """Map zero-filled guest memory over host memory this kernel owns, so tagged_fault can alias it. Large requests are
        MAP_NORESERVE: like a real kernel, untouched pages cost nothing. A large reservation with current and maximum
        protection NONE, such as malloc's 24 GiB pointer range, can never become accessible, and is not given to Unicorn
        at all: Unicorn's cost to split, protect or unmap part of a region grows with the size of the whole region
        (about 5 s per call at 24 GiB). It has no hosts entry, so a tagged access to it stays a visible fault."""
        if self.is_unbacked_reservation(span,protection,max_protection):
            self.unbacked.append((address,address+span));return
        host=self.__dict__.pop('_pending_file_host',None) or HostRegion(span,span>=self.LAZY_BYTES)
        self.machine.mem_map_ptr(address,span,protection,host.address)
        self.hosts[address]=(host,0)
    def tagged_fault(self,machine,access,address,size,value,user):
        """ARM's Top Byte Ignore, which Darwin enables and objc4 relies on: a data access ignores bits 63:56. Unicorn only drops
        them in its MMU, which is off here, and TCR_EL1.TBI alone has no effect (work/claude-2/tbi-probe*.py). So on the first
        access with a given tag, this kernel's own memory is also mapped at the tagged address: same host pages, no cost after.
        Other memory, images and stacks, is not aliased: such an access stays a visible fault at its tagged address."""
        tag=address>>56
        if not tag or address>>55&1:return False # Bit 55 set selects the kernel half of the address space.
        clean=address&((1<<56)-1)
        owner=self.allocations.containing(clean)
        if owner is None or owner[0] not in self.hosts:return False
        base,length=owner;host,offset=self.hosts[base];alias=tag<<56|base
        initial=0 if getattr(host.region,'is_shared_file',False) else 7
        machine.mem_map_ptr(alias,length,initial,host.address+offset)
        for first,last,protection in list(self._overlapping_regions(base,base+length)):
            low,high=max(first,base),min(last+1,base+length)
            if low<high and protection!=initial:machine.mem_protect(alias+low-base,high-low,protection)
        self.tags.add(tag);return True
    def madvise_zero(self,address,length):
        """MADV_ZERO per xnu vm_map_zero: errno 0, or EINVAL for a hole, or EPERM unless every entry is writable and not executable."""
        if not length:return 0
        if address&(self.PAGE-1):raise ValueError(f'madvise MADV_ZERO at unaligned {address:#x} is not implemented: xnu widens it to whole pages')
        end=(address+length+self.PAGE-1)&~(self.PAGE-1);pieces=[];cursor=address
        if end<=address or end>1<<48:return 22
        for base,size in self.allocations.overlapping(address,end):
            first,last=max(address,base),min(end,base+size)
            if first!=cursor:break
            pieces.append((base,first,last));cursor=last
        if cursor!=end:
            # Memory this kernel does not own, such as images or stacks, stops by name rather than being zeroed through another route.
            if next(self._overlapping_regions(cursor,cursor+1),None) is not None or any(first<=cursor<last for first,last in self.unbacked) or any(first<=cursor<last for first,last in self.reserved()):
                raise ValueError(f'madvise MADV_ZERO outside guest Mach VM allocations is not implemented: {cursor:#x}')
            return 22 # KERN_INVALID_ADDRESS: a hole.
        for base,first,last in pieces:
            if base not in self.hosts:return 1 # A reservation with no access at all: KERN_PROTECTION_FAILURE.
            covered=first
            for low,high,protection in self._overlapping_regions(first,last):
                if low<=covered<=high:
                    if protection&2==0 or protection&4:return 1 # KERN_PROTECTION_FAILURE, which madvise reports as EPERM.
                    covered=high+1
                    if covered>=last:break
        meter=self.__dict__.get('task_meter')
        if meter is not None:meter.guarded(meter.leaving,address,end-address)
        for base,first,last in pieces:
            host,offset=self.hosts[base];host.zero(offset+first-base,last-first)
        return 0
    def tagged_views(self,start,end):
        """The (address,size) pieces of tagged aliases covering [start,end) of untagged memory."""
        if not self.tags:return []
        views=[]
        for tag in self.tags:
            low,high=tag<<56|start,tag<<56|end
            for first,last,protection in self._overlapping_regions(low,high):
                a,b=max(first,low),min(last+1,high)
                if a<b:views.append((a,b-a))
        return views
    def set_protection(self,address,size,protection):
        end=address+size
        if any(address<last and first<end for first,last in self.unbacked):
            # Only NONE can apply to an unbacked reservation, which has no pages to change.
            if protection or not any(first<=address and end<=last for first,last in self.unbacked):
                raise ValueError(f'Protection {protection} over an unbacked reservation is not implemented: {address:#x}+{size:#x}')
            return
        self.machine.mem_protect(address,size,protection)
        for view,length in self.tagged_views(address,address+size):self.machine.mem_protect(view,length,protection)
    def overwrite_anonymous(self,requested,span,alignment,protection,max_protection):
        """VM_FLAGS_OVERWRITE at a fixed address: replace this task's mappings in the range.
        xnu vm_map_enter restores the old entries if the new map fails, so every check here
        runs before anything is removed. Writable shared-cache data can be replaced:
        JavaScriptCore makes its configuration page permanent this way. Other
        images and the stack still stop by name."""
        if alignment&(alignment-1):raise ValueError(f'Unsupported Mach VM alignment {alignment:#x}')
        address=requested&~(self.PAGE-1);end=address+span
        if address&(alignment-1):return 4,0
        if address<self.PAGE or end>1<<48 or end<=address:return 3,0 # KERN_NO_SPACE
        if any(address<last and first<end for first,last in self.__dict__.get('permanent_ranges',())):return 2,0
        pager=getattr(getattr(self.read,'__self__',None),'pager',None)
        if pager is not None:
            try:cache_mapping=pager.cache.mapping(address)
            except ValueError:cache_mapping=None
            if cache_mapping is None or end>cache_mapping.address+cache_mapping.size or not cache_mapping.protection&2 or cache_mapping.protection&4:pager=None
        owned=[(max(address,base),min(end,base+length)) for base,length in self.allocations.overlapping(address,end)]
        for first,last in [(a,b+1) for a,b,p in self._overlapping_regions(address,end)]+[(f,l) for f,l in self.reserved() if address<l and f<end]:
            cursor=max(first,address);stop=min(last,end)
            for start,finish in owned:
                if cursor<stop and start<=cursor:cursor=max(cursor,finish)
            if cursor<stop and pager is None:raise ValueError(f'VM_FLAGS_OVERWRITE over memory outside guest Mach VM allocations is not implemented: {cursor:#x}')
        replaced=sum(last-first for first,last in owned)
        unbacked_replaced=sum(max(0,min(end,last)-max(address,first)) for first,last in self.unbacked)
        reserve=self.is_unbacked_reservation(span,protection,max_protection)
        if reserve:
            if self.unbacked_bytes()-unbacked_replaced+span>self.UNBACKED_LIMIT:return 6,0
        elif span-(replaced-unbacked_replaced)>self.budget.limit-self.budget.used+(pager.detach_charge(address,end) if pager is not None else 0):return 6,0
        purgeable=[base for base,value in self.__dict__.get('purgable',{}).items()
                   if base<end and address<base+value[0]]
        if any(base<address or base+self.purgable[base][0]>end for base in purgeable):
            raise ValueError('Partial overwrite of an existing purgeable object is not implemented')
        self.unmap_owned(address,end)
        if pager is not None:pager.detach(address,end)
        self.map_region(address,span,protection,max_protection)
        if not reserve:self.budget.claim(span)
        self.allocations[address]=span;self.mapped_bytes+=span
        if max_protection!=7:self.max_protections[address]=max_protection
        for base in purgeable:del self.purgable[base]
        return 0,address
    def release_unbacked(self,start,end):
        """Drop [start,end) from an unbacked reservation, keeping what remains. False if it lies in no reservation."""
        for index,(first,last) in enumerate(self.unbacked):
            if first<=start and end<=last:
                self.unbacked[index:index+1]=[piece for piece in ((first,start),(end,last)) if piece[0]<piece[1]]
                return True
        return False
    def clip_allocation(self,at):
        """Split the allocation holding this address in two there, keeping host pages and maximum protection, as unmap_owned does for what remains. Nothing is mapped or changed."""
        owner=self.allocations.containing(at)
        if owner is not None and owner[0]<at<owner[0]+owner[1]:
            base,length=owner
            self.allocations[base]=at-base;self.allocations[at]=base+length-at
            if base in self.hosts:
                host,offset=self.hosts[base];self.hosts[at]=(host,offset+at-base)
            if base in self.max_protections:self.max_protections[at]=self.max_protections[base]
    def unmap_owned(self,start,end):
        """Unmap this task's allocations inside [start,end), keeping what remains of each and its maximum protection."""
        for base,length in list(self.allocations.overlapping(start,end)):
            first=max(start,base);last=min(end,base+length)
            for view,size in self.tagged_views(first,last):self.machine.mem_unmap(view,size)
            backed=not self.release_unbacked(first,last)
            if backed:self.machine.mem_unmap(first,last-first)
            del self.allocations[base]
            host,offset=self.hosts.pop(base,(None,0))
            if host is not None:host.release(offset+first-base,last-first)
            maximum=self.max_protections.pop(base,7)
            if base<first:
                self.allocations[base]=first-base
                if host is not None:self.hosts[base]=(host,offset)
                if maximum!=7:self.max_protections[base]=maximum
            if last<base+length:
                self.allocations[last]=base+length-last
                if host is not None:self.hosts[last]=(host,offset+last-base)
                if maximum!=7:self.max_protections[last]=maximum
            if backed:self.budget.release(last-first)
            self.mapped_bytes-=last-first
    def purgable_control(self,task,address,control,pointer):
        """mach_vm_purgable_control, per xnu vm_map_purgable_control. This kernel never purges, so a volatile region keeps its
        bytes and is never reported empty, which a kernel is free to do. Each answer is the region's real last state."""
        if task!=self.SELF:return 16 # KERN_INVALID_TASK
        if not self.writable_pointer(pointer,4):return 1 # KERN_INVALID_ADDRESS
        if control not in (0,1,2):raise ValueError(f'mach_vm_purgable_control control {control} is not implemented')
        entry=next((v for a,v in self.__dict__.get('purgable',{}).items() if a<=address<a+v[0]),None)
        if entry is None:return 4 # KERN_INVALID_ARGUMENT: not a purgeable object
        requested=struct.unpack('<i',bytes(self.read(pointer,4)))[0]
        previous=entry[1]
        if control!=1:
            kind=requested&3 # VM_PURGABLE_STATE_MASK: 0 nonvolatile, 1 volatile, 2 empty, 3 deny
            if kind>=2:raise ValueError(f'mach_vm_purgable_control to state {kind} is not implemented; it would discard contents')
            entry[1]=kind
        self.machine.mem_write(pointer,struct.pack('<i',previous))
        return 0
    def deallocate(self,task,address,size):
        if task!=self.SELF:return 16
        if not size:return 0
        start=address&~(self.PAGE-1);end=(address+size+self.PAGE-1)&~(self.PAGE-1)
        if any(start<last and first<end for first,last in self.__dict__.get('permanent_ranges',())):return 2
        for owned in [a for a in self.__dict__.get('purgable',{}) if start<=a<end]:del self.purgable[owned]
        if end<=start or end>1<<48:return 4 # KERN_INVALID_ARGUMENT
        pieces=[];covered=start
        for base,length in self.allocations.overlapping(start,end):
            first=max(start,base);last=min(end,base+length)
            if first!=covered:raise ValueError('Mach VM deallocation outside guest kernel allocations is not implemented')
            pieces.append((base,length,first,last));covered=last
        if covered!=end:raise ValueError('Mach VM deallocation outside guest kernel allocations is not implemented')
        self.unmap_owned(start,end)
        return 0
    def protect(self,task,address,size,set_maximum,protection):
        """_kernelrpc_mach_vm_protect_trap(task,address,size,set_maximum,new_protection): xnu vm_map_protect
        over this task's own allocations. Nothing changes unless the whole request is valid, as in vm_map_protect."""
        port=self.ports.get(task,{})
        if port.get('kind')=='debug_task' and port.get('attached') and not set_maximum and size==4:
            # A four-byte guest breakpoint slot, never host page permissions.
            if protection in (3,19):port['breakpoint_address']=address
            elif protection==5:port.pop('breakpoint_address',None)
            else:return 2
            return 0
        if task!=self.SELF:return 16 # KERN_INVALID_TASK
        if protection&0x10:raise ValueError('mach_vm_protect with VM_PROT_COPY is not implemented; no reply was synthesized')
        if protection&~7:return 4 # KERN_INVALID_ARGUMENT
        if not size:return 0
        start=address&~(self.PAGE-1);end=(address+size+self.PAGE-1)&~(self.PAGE-1)
        if end<=start or end>1<<48:return 4
        pieces=[];cursor=start
        for base,length in self.allocations.overlapping(start,end):
            first=max(start,base);last=min(end,base+length)
            if first!=cursor:break
            pieces.append((base,length,first,last));cursor=last
        if cursor!=end:
            if next(self._overlapping_regions(cursor,cursor+1),None) is not None or any(first<=cursor<last for first,last in self.reserved()):
                raise ValueError(f'mach_vm_protect outside guest Mach VM allocations is not implemented: {cursor:#x}')
            return 1 # KERN_INVALID_ADDRESS: part of the range is not mapped at all.
        if set_maximum:
            # xnu vm_map_protect clips the map entries at both edges, so a maximum belongs to exactly the range asked. Real ImageIO makes guard pages this way (r40).
            self.clip_allocation(start);self.clip_allocation(end)
            pieces=[(base,length,base,base+length) for base,length in self.allocations.overlapping(start,end) if start<=base and base+length<=end]
            # vm_map_protect: a maximum cannot rise, so (new & old maximum) must equal new, checked over the whole range first. Execute may be added back where code signing is not enforced (inferred here).
            if any(protection&(self.max_protections.get(base,7)|(protection&4))!=protection for base,length,first,last in pieces):return 2 # KERN_PROTECTION_FAILURE
            for base,length,first,last in pieces:
                # The new maximum also limits the current protection of every page in the range.
                for low,high,current in list(self._overlapping_regions(first,last)):
                    a,b=max(low,first),min(high+1,last)
                    if a<b:self.set_protection(a,b-a,current&protection)
                if protection==7:self.max_protections.pop(base,None)
                else:self.max_protections[base]=protection
            return 0
        if any(protection&self.max_protections.get(base,7)!=protection for base,length,first,last in pieces):
            return 2 # KERN_PROTECTION_FAILURE
        self.set_protection(start,end-start,protection)
        return 0
    def trap(self,number,pc):
        args=read_x(self.machine,8)
        event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
        if number==-28:value=self.send_right(self.SELF)
        elif number==-27:value=self.send_right(self.THREAD)
        elif number==-29:value=self.send_right(self.HOST)
        elif number==-18:value=self.port_deallocate(args[0]&0xffffffff,args[1]&0xffffffff)
        elif number==-19:value=self.port_mod_refs(args[0]&0xffffffff,args[1]&0xffffffff,args[2]&0xffffffff,args[3]&0xffffffff)
        elif number==-26:value=self.new_port('guest',receive=True,send=False) # mach_reply_port
        elif number==-89: # mach_timebase_info: an Apple silicon Mac's 24 MHz counter, 125/3 (guest_clock.TIMEBASE).
            if self.writable_pointer(args[0],8):self.machine.mem_write(args[0],struct.pack('<II',*guest_time.TIMEBASE));value=0
            else:value=1 # KERN_INVALID_ADDRESS
        elif number==-24:value=self.port_construct(args[0]&0xffffffff,args[1],args[2],args[3])
        elif number==-47:value=self.mach_msg2(args,event)
        elif number==-10:value=self.allocate(args[0]&0xffffffff,args[1],args[2],args[3]&0xffffffff)
        elif number==-11:value=self.purgable_control(args[0]&0xffffffff,args[1],args[2]&0xffffffff,args[3])
        elif number==-12:value=self.deallocate(args[0]&0xffffffff,args[1],args[2])
        elif number==-14:value=self.protect(args[0]&0xffffffff,args[1],args[2],args[3]&0xffffffff,args[4]&0xffffffff)
        elif number==-15:value=self.allocate(args[0]&0xffffffff,args[1],args[2],args[4]&0xffffffff,args[3],args[5]&0xffffffff) # mach_vm_map(task,*addr,size,mask,flags,cur_prot)
        else:raise ValueError(f'Unsupported Mach trap {number}; no success was synthesized')
        event['return']=value
        self.machine.reg_write(regs.UC_ARM64_REG_X0,value);self.machine.reg_write(regs.UC_ARM64_REG_PC,pc+4)
