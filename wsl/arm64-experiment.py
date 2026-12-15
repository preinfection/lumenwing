#!/usr/bin/env python3
"""Experimental ARM64 Mach-O execution and an opt-in limited import bridge.
Not a macOS runtime: only limited dyld fixups and selected bridge calls work;
general Objective-C/Swift, threads and frameworks are not implemented.
Unicorn is isolated under /root/macrun-tools/arm64-deps. Unsupported operations
fail explicitly. This backend is never selected automatically by macrun.
"""
import guest_clock as guest_time
import argparse, contextlib, importlib.util, json, os, struct, sys, time
from pathlib import Path
HERE=Path(__file__).resolve().parent
# Translation cache: opt-in (LUMENWING_TC_CACHE=1). Its Unicorn build carries the same fast-memory patches as unicorn-fast.
# Tried as default 2026-11-19 and broke real Xcode: r93 (cold cache) died at 50 s on an unmapped write in objc map_images,
# r94 (warm cache, 11k hits) died at 12 s fetching from unmapped 0x17ff00000. It passes its fixtures only.
if os.environ.get('LUMENWING_TC_CACHE')=='1':
    sys.path.insert(0,str(HERE))
    import arm64_translation_cache; arm64_translation_cache.prepare_environment()
sys.path.insert(0,'/root/macrun-tools/arm64-deps')
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_INTR, UC_PROT_ALL, UcError
from unicorn.arm64_const import UC_ARM64_REG_PC,UC_ARM64_REG_SP,UC_ARM64_REG_LR,UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_X2,UC_ARM64_REG_X3,UC_ARM64_REG_X4,UC_ARM64_REG_X16,UC_ARM64_REG_NZCV,UC_CPU_ARM64_MAX

if str(HERE) not in sys.path: sys.path.insert(0,str(HERE))
import arm64_cython; arm64_cython.activate()  # opt-in compiled kernel modules (LUMENWING_CYTHON_DIR)
from arm64_process import process_entrypoint,attach_current_process,current_argv0,current_process_support,ExecRequest
import arm64_scout
spec=importlib.util.spec_from_file_location('macho_audit',HERE/'xcode-audit.py')
audit=importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)
PAGE=4096; MAX_MEMORY=256*1024*1024
# Separate from dyld handles, bundled image slides, stack and Mach bootstrap data.
GUEST_HEAP=0x540000000000
WARM_FRAMEWORKS=os.environ.setdefault('LUMENWING_WARM_FRAMEWORKS','1') not in ('0','false','False','')
if WARM_FRAMEWORKS: import framework_warm_load; framework_warm_load.ensure_started()
# Native Obj-C and Swift runtime thunks (docs/objc-thunks-2026-11.md, docs/swift-shim-2026-11.md).
# Obj-C thunks stay OFF by default (LUMENWING_OBJC_THUNKS=1 opts in): they were built against the Python stand-in runtime (arm64_objc),
# and real Xcode with --native-runtime crashed at once in r92 (2026-11-19): HostBridge.invoke -> 'NativeObjC' object has no attribute 'object_class'.
# Swift shim is also OFF by default (LUMENWING_SWIFT_SHIM=1 opts in): r93/r95 with it on died at ~55 s writing to 0x1580000000800,
# its arena (DEFAULT_ARENA_GUEST_BASE 0x580000000000) with bit 48 set, from Apple code during objc map_images. r96 with all three off ran on.
# Registrations are idempotent (this file also loads as a second copy under arm64_process).
if os.environ.setdefault('LUMENWING_OBJC_THUNKS','0')=='1':
    import arm64_objc_thunks; arm64_objc_thunks.register_dyld_hooks(); arm64_objc_thunks.set_enabled(True)
if os.environ.setdefault('LUMENWING_SWIFT_SHIM','0')=='1':
    import arm64_swift_shim; arm64_swift_shim.register_swift_thunks()

class ExecutionBlocked(ValueError):
    def __init__(self,message,result):
        super().__init__(message); self.result=result

def stack_frames(uc,limit=24):
    """Frame-pointer walk. Links are plain addresses in unsigned-PAC mode."""
    from unicorn import arm64_const as register_constants
    frames=[];fp=uc.reg_read(register_constants.UC_ARM64_REG_FP)
    for _ in range(limit):
        if not fp or fp&15:break
        try:
            raw=bytes(uc.mem_read(fp,16))
            if len(raw)!=16:break
            parent,link=struct.unpack('<QQ',raw)
        except UcError:break
        frames.append(dict(frame=hex(fp),caller=hex(link)))
        if parent<=fp or parent-fp>2*1024*1024:break
        fp=parent
    return frames

def thread_stacks(uc,kernel):
    """Where each guest thread off the CPU is, from its saved context: pc, lr and a frame-pointer walk."""
    import arm64_threads
    from unicorn import arm64_const as register_constants
    order=list(arm64_threads.CONTEXT); report=[]
    for thread in kernel.threads.values():
        context=thread.context
        if context is None: continue
        value=lambda register:context[order.index(register)]
        fp=value(register_constants.UC_ARM64_REG_FP); frames=[]
        for _ in range(32):
            if not fp or fp&15: break
            try:
                raw=bytes(uc.mem_read(fp,16))
                if len(raw)!=16:break
                parent,link=struct.unpack('<QQ',raw)
            except UcError: break
            frames.append(hex(link))
            if parent<=fp: break
            fp=parent
        report.append(dict(thread=thread.ident,state=thread.state,pc=hex(value(UC_ARM64_REG_PC)),lr=hex(value(UC_ARM64_REG_LR)),frames=frames))
    return report

def blocked_context(uc,pager,bridge):
    """Registers and frames at the stop, recorded instead of being inferred afterwards."""
    from unicorn import arm64_const as register_constants
    context=dict(registers={f'x{i}':hex(uc.reg_read(getattr(register_constants,'UC_ARM64_REG_X'+str(i)))) for i in range(29)},
                 fp=hex(uc.reg_read(register_constants.UC_ARM64_REG_FP)),lr=hex(uc.reg_read(UC_ARM64_REG_LR)),sp=hex(uc.reg_read(UC_ARM64_REG_SP)),frames=stack_frames(uc))
    if pager is not None: context['lastMemoryFault']=pager.last_fault
    # What each register points at, for a stop that is about a value in memory rather than a call. Only memory already mapped is read: this changes no paging.
    pointed={}
    for name,value in context['registers'].items():
        address=int(value,16)&((1<<48)-1)
        if address<0x10000 or value in pointed: continue
        try: pointed[value]=bytes(uc.mem_read(address,96)).hex()
        except UcError: pass
    context['memoryAt']=pointed
    if bridge is not None: context['callbackDepth']=len(bridge.callbacks.frames)
    return context

def _boot_phase(phase,path):
    process=current_process_support()
    if process is not None:process.poll_kill_request(os.getpid())
    log=os.environ.get('LUMENWING_BOOT_PHASES')
    if log:
        data=json.dumps(dict(at=time.monotonic(),pid=os.getpid(),path=str(path),phase=phase))+'\n'
        fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        try:os.write(fd,data.encode())
        finally:os.close(fd)

@contextlib.contextmanager
def start_slot(path):
    """LUMENWING_START_SLOTS=n: at most n tasks of a run link their image at once. Linking waits on no other task, so this cannot deadlock; it keeps a
    boot that starts dozens of tasks from needing every task's peak memory at the same moment (measured 2026-11-30: 37 at once froze an 8 GB machine)."""
    count=int(os.environ.get('LUMENWING_START_SLOTS') or 0)
    if count<1:yield;return
    import fcntl,tempfile
    base=os.environ.get('LUMENWING_PROC_REGISTRY') or tempfile.gettempdir()
    reserved = os.environ.get('LUMENWING_RESERVED_BOOT_SLOT') == '1' and Path(path).name in (
        'simulator-trampoline', 'launchd_sim_trampoline', 'launchd_sim')
    slots = (('bootstrap-tank',) if Path(path).name == 'launchd_sim_trampoline' else ('bootstrap',)) if reserved else range(count)
    files=[open(f'{base.rstrip("/")}.slot{i}','w') for i in slots]
    try:
        held=None
        while held is None:
            for stream in files:
                try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB);held=stream;break
                except BlockingIOError:continue
            if held is None:
                process=current_process_support()
                if process is not None:process.poll_kill_request(os.getpid())
                time.sleep(.05)
        _boot_phase("start_slot_held",path)
        yield
    finally:
        for stream in files:stream.close()

def run_image(path,instructions=100000,timeout_us=2000000,library_root=None,host_bridge=False,arguments=None,environment=None,shared_cache=None,unsigned_pac=False,memory_mb=256,guest_heap_mb=None,native_runtime=False,count_blocks=False,instruction_limit=None,boot_wall_timer=False):
    # Native runtime mode has no per-instruction hook, so far larger budgets are meaningful.
    if native_runtime and not (shared_cache and unsigned_pac): raise ValueError('Native runtime mode requires a shared cache and unsigned-PAC mode')
    if instructions<1 or instructions>(10**13 if native_runtime else 5000000) or timeout_us<1 or timeout_us>(172800000000 if native_runtime else 30000000): raise ValueError('Invalid execution budget')
    # Native malloc reserves large virtual regions. Mappings commit lazily on the host, so in that
    # mode the budget bounds guest address space more than host memory, and needs more room.
    if not isinstance(memory_mb,int) or not 16<=memory_mb<=(32768 if native_runtime else 1024): raise ValueError('Invalid mapped-memory budget')
    arm64_scout.require_no_input()
    memory_limit=memory_mb*1024*1024
    if host_bridge and library_root is None: raise ValueError('Host bridge requires an explicit library root')
    if shared_cache and not host_bridge: raise ValueError('Shared cache requires the explicit host bridge')
    if unsigned_pac and not shared_cache: raise ValueError('Unsigned-PAC mode requires an explicit shared cache')
    if guest_heap_mb is not None and (not shared_cache or not isinstance(guest_heap_mb,int) or not 1<=guest_heap_mb<=256):
        raise ValueError('A guest heap region requires a shared cache and 1..256 MiB')
    path=Path(path)
    _boot_phase("image_begin",path)
    slices=audit.read_macho(path)
    # A real system daemon is universal, with an arm64e slice: taken as the loader's Image takes a library's, only in unsigned-PAC mode.
    usable=[s for s in slices or [] if s['arch']=='arm64' and (not s['arm64e'] or unsigned_pac)]
    # Real trustd holds arm64e subtypes 2 and 12. Subtype 12 opens with an instruction this CPU model does not have; a real Mac without that feature takes subtype 2 too.
    if len(usable)>1: usable=[min(usable,key=lambda s:s['cpuSubtype']&0xffffff)]
    if len(usable)!=1 or (len(slices)!=1 and not unsigned_pac): raise ValueError('This experiment requires a thin ARM64 Mach-O executable')
    image=usable[0]
    if image['fileType']!=2 or image['encrypted']: raise ValueError('Expected an unencrypted Mach-O executable')
    if image['libraries'] and library_root is None: raise ValueError('Dynamic imports require an ARM64 Darwin runtime/ABI bridge, which is not implemented')
    with path.open('rb') as file:
        slice_base=0; slice_length=path.stat().st_size; magic=file.read(4)
        if magic in audit.FATS: # The slice this image is, by the same search as arm64_dyld's Image. The commands below read the slice alone.
            endian,wide=audit.FATS[magic];count=struct.unpack(endian+'I',audit.read_at(file,4,4))[0];stride=32 if wide else 20
            entries=audit.read_at(file,8,count*stride)
            for index in range(count):
                values=struct.unpack_from(endian+('IIQQII' if wide else 'IIIII'),entries,index*stride)
                if values[0]==0x100000c and (values[1]&0xffffff)==(image['cpuSubtype']&0xffffff):slice_base,slice_length=values[2:4];break
            else:raise ValueError('The ARM64 slice was not found in the universal executable')
        header=audit.read_at(file,slice_base,32); ncmds,command_size=struct.unpack_from('<II',header,16)
        commands=audit.read_at(file,slice_base+32,command_size); offset=0; segments=[]; entryoff=None; main_uuid=None
        for _ in range(ncmds):
            command,size=struct.unpack_from('<II',commands,offset); data=commands[offset:offset+size]
            if command==0x19:
                if size<72: raise ValueError('Truncated segment header')
                vmaddr,vmsize,fileoff,filesize,maxprot,initprot=struct.unpack_from('<QQQQII',data,24)
                if filesize>vmsize or fileoff+filesize>path.stat().st_size: raise ValueError('Invalid segment file range')
                if initprot: segments.append((vmaddr,vmsize,fileoff,filesize,initprot))
            elif command==0x80000028:
                if size<24: raise ValueError('Truncated LC_MAIN')
                entryoff=struct.unpack_from('<Q',data,8)[0]
            elif command==0x1b and size>=24:
                raw_uuid=bytes(data[8:24])
                if any(raw_uuid): main_uuid=raw_uuid
            offset+=size
        if entryoff is None: raise ValueError('LC_MAIN is required by the probe backend')
        total=sum(((vmaddr%PAGE+vmsize+PAGE-1)//PAGE)*PAGE for vmaddr,vmsize,*_ in segments)
        if total>memory_limit: raise ValueError('Probe exceeds mapped-memory budget')
        if os.environ.get('LUMENWING_SHARED_CPU_DIR'):
            from shared_loader_cpu import create
            machine=create(UC_ARCH_ARM64,UC_MODE_ARM)
        else:machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        entry=None
        cpu_page_size=os.environ.get('LUMENWING_CPU_PAGE_SIZE')
        if cpu_page_size is not None:
            # The loader maps 4-KiB units. Configure before any API that
            # initializes Unicorn; larger units would merge distinct mappings.
            if cpu_page_size not in ('1024','4096'):raise ValueError('CPU page size must be 1024 or 4096')
            machine.ctl_set_page_size(int(cpu_page_size))
        import arm64_fast_registers; arm64_fast_registers.install(machine)
        import arm64_mach; arm64_mach.cache_mem_regions(machine)
        task_metrics=os.environ.get('LUMENWING_TASK_METRICS')=='1'; task_meter=None
        if task_metrics: # Opt-in: measured guest memory for the debugger's gauge, from before the first mapping.
            import arm64_task_measure; task_meter=arm64_task_measure.install(machine)
        # Real ARM64e libraries use LSE atomics and LDAPR, absent from the default
        # model. PAC keys stay disabled, so MAX still neither signs nor authenticates.
        if unsigned_pac: machine.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        import arm64_fast_memory; arm64_fast_memory.install(machine) # Opt-in, LUMENWING_FAST_MEMORY=1: see that module.
        translation_cache=None
        if os.environ.get('LUMENWING_TC_CACHE')=='1':
            import arm64_translation_cache
            translation_cache=arm64_translation_cache.install(machine,unsigned_pac=unsigned_pac)
        for address,length,fileoff,filesize,protection in segments:
            base=address&~(PAGE-1); size=((address-base+length+PAGE-1)//PAGE)*PAGE
            if not size: continue
            machine.mem_map(base,size,UC_PROT_ALL)
            if filesize:
                file.seek(slice_base+fileoff); data=file.read(filesize)
                if len(data)!=filesize: raise ValueError('Truncated segment bytes')
                machine.mem_write(address,data)
            machine.mem_protect(base,size,protection&7)
            if fileoff<=entryoff<fileoff+filesize and protection&4: entry=address+entryoff-fileoff
        if entry is None: raise ValueError('Entry point is outside executable segment data')
        if translation_cache is not None:
            uuid_source='LC_UUID'
            if main_uuid is None:
                import hashlib; file.seek(slice_base)
                main_uuid=hashlib.sha256(b'macrun-macho-no-uuid:'+file.read(slice_length)).digest()[:16]
                uuid_source='sha256-fallback'
            base_segs=[vm for vm,vmsz,foff,fsz,prot in segments if foff==0 and prot]
            if base_segs:
                exec_ranges=[(vm,vm+vmsz) for vm,vmsz,foff,fsz,prot in segments if (prot&4) and vmsz>0]
                translation_cache.register_binary(main_uuid,min(base_segs),exec_ranges,label=str(path),uuid_source=uuid_source)
    stack=0x7000000000; stack_size=2*1024*1024; sentinel=0x7fff00000000
    machine.mem_map(stack,stack_size); machine.mem_map(sentinel,PAGE)
    machine.reg_write(UC_ARM64_REG_SP,stack+stack_size-16); machine.reg_write(UC_ARM64_REG_LR,sentinel)
    if hasattr(current_process_support(), "start_gate"):
        # The guest runtime returns through the sentinel. Leave a terminating
        # frame record and keep its caller frame address (FP + 16) readable.
        # LLDB drops the Swift caller when either is missing. Do this before
        # dyld saves the entry registers for the initializer callbacks.
        initial_fp=stack+stack_size-32
        machine.reg_write(UC_ARM64_REG_SP,initial_fp)
        machine.mem_write(initial_fp,bytes(16))
        from unicorn.arm64_const import UC_ARM64_REG_FP
        machine.reg_write(UC_ARM64_REG_FP,initial_fp)
    if arguments is None and os.environ.get('LUMENWING_GUEST_ARGS'):import shlex;arguments=shlex.split(os.environ['LUMENWING_GUEST_ARGS']) # shell quoting, so an argument may hold spaces (simctl boot "iPhone 17") # Opt-in: launch arguments for the main image, such as -Key value settings. A child's come from its own spawn.
    argv=[current_argv0(str(path)),*(arguments or [])]; argument_pointers=[]; position=stack
    if len(argv)>4096: raise ValueError('Argument count exceeds budget')
    for argument in argv:
        if '\0' in argument: raise ValueError('Arguments cannot contain NULL')
        data=argument.encode('utf8')+b'\0'
        if position+len(data)>stack+stack_size//2: raise ValueError('Arguments exceed stack budget')
        argument_pointers.append(position); machine.mem_write(position,data); position+=len(data)
    argv_pointer=(position+7)&~7
    machine.mem_write(argv_pointer,struct.pack('<'+'Q'*(len(argv)+1),*argument_pointers,0))
    position=argv_pointer+(len(argv)+1)*8; environment_pointers=[]
    guest_environment=dict(environment or {})
    if environment is None and os.environ.get('LUMENWING_GUEST_ENV'):guest_environment.update(item.split('=',1) for item in os.environ['LUMENWING_GUEST_ENV'].split()) # Opt-in: NAME=value pairs for the main image, such as Apple's __CFPREFERENCES_AVOID_DAEMON=1.
    if len(guest_environment)>4096: raise ValueError('Environment entry count exceeds budget')
    for key,value in guest_environment.items():
        if not isinstance(key,str) or not isinstance(value,str) or '=' in key or '\0' in key+value:
            raise ValueError('Invalid guest environment entry')
        data=(key+'='+value).encode('utf8')+b'\0'
        if position+len(data)>stack+stack_size//2: raise ValueError('Environment exceeds stack budget')
        environment_pointers.append(position); machine.mem_write(position,data); position+=len(data)
    environment_pointer=(position+7)&~7
    machine.mem_write(environment_pointer,struct.pack('<'+'Q'*(len(environment_pointers)+1),*environment_pointers,0))
    # The apple[] vector that exec provides: libc takes its stack guard from here and
    # libmalloc/libplatform their entropy. Values are fresh random, as the kernel's are.
    def entropy(count): return ','.join(hex(int.from_bytes(os.urandom(8),'little')) for _ in range(count))
    apple_strings=[f'executable_path={path}',f'stack_guard={entropy(4)}',f'malloc_entropy={entropy(2)}',f'ptr_munge={entropy(1)}']
    # executable_boothash: the iOS 27.2 simulator's libmalloc stops without it ("BUG IN LIBMALLOC: couldn't find executable_boothash"); read at
    # 0x1c00d4218 (2026-11-30): at least 32 characters, parsed as two 16-hex-digit numbers. INFERENCE: a per-executable 128-bit value; what xnu
    # hashes is not known here, so it is this executable's path hashed, stable for each program.
    import hashlib;apple_strings.append('executable_boothash='+hashlib.sha256(str(path).encode()).hexdigest()[:32])
    position=environment_pointer+(len(environment_pointers)+1)*8; apple_pointers=[]
    for apple_string in apple_strings:
        data=apple_string.encode('utf8')+b'\0'
        if position+len(data)>stack+stack_size//2: raise ValueError('Apple vector exceeds stack budget')
        apple_pointers.append(position); machine.mem_write(position,data); position+=len(data)
    apple_pointer=(position+7)&~7
    machine.mem_write(apple_pointer,struct.pack('<'+'Q'*(len(apple_pointers)+1),*apple_pointers,0))
    machine.reg_write(UC_ARM64_REG_X0,len(argv)); machine.reg_write(UC_ARM64_REG_X1,argv_pointer)
    machine.reg_write(UC_ARM64_REG_X2,environment_pointer); machine.reg_write(UC_ARM64_REG_X3,apple_pointer)
    result=dict(backend='experimental-unicorn-arm64',status='running',exitCode=None,stdout='',stderr='',instructions=0,guestInstructions=0,libraries=[],hostBridge=bool(host_bridge),entry=hex(entry))
    streams={1:bytearray(),2:bytearray()}
    bridge=loader=cache=pager=None; execution_entry=entry
    try:
        if host_bridge:
            if shared_cache:
                from dyld_cache import Cache,Pager
                from arm64_cache_bridge import CacheBridge
                from sim_cache import open_cache
                cache=open_cache(shared_cache); pager=Pager(cache,machine,memory_limit-total,unsigned_pac) # a simulator process gets the runtime's cache plus the host's own libraries
                if isinstance(getattr(cache,'base',None),int) and isinstance(getattr(cache,'region_size',None),int):
                    machine.macrun_keep_range=(cache.base,cache.base+cache.region_size) # LUMENWING_DYNARMIC_KEEP: what an exec may keep translated
                heap_region=None
                if guest_heap_mb:
                    # Charged to the same budget as cache pages; never mapped lazily.
                    heap_size=guest_heap_mb*1024*1024; pager.budget.claim(heap_size)
                    try: machine.mem_map(GUEST_HEAP,heap_size)
                    except Exception:
                        pager.budget.release(heap_size); raise
                    heap_region=(GUEST_HEAP,heap_size)
                bridge=CacheBridge(machine,streams,cache,pager,environment,heap_region=heap_region,native_runtime=native_runtime)
                # High-frequency C functions are counted so they cannot exhaust the
                # bounded trace; every failure of one is still traced.
                if not native_runtime: bridge.quiet_calls=frozenset(CacheBridge.FUNCTIONS)
                result['nativeRuntime']=native_runtime
                result.update(sharedCache=str(cache.path),unsignedPointerEmulation=unsigned_pac)
            else:
                from arm64_bridge import HostBridge
                bridge=HostBridge(machine,streams,environment)
            result['hostCalls']=bridge.events; result['objcRegistrations']=bridge.registrations
            result['tlsRegistrations']=bridge.tls_registrations
            result['guestCallbacks']=bridge.callbacks.events
        from arm64_dyld import Loader
        metal_config=None
        if native_runtime and os.environ.get('LUMENWING_SIM_METAL'):
            from arm64_sim_metal import configuration
            metal_config=configuration(path)
            if metal_config:
                library_root=[metal_config['overlay'],*([library_root] if isinstance(library_root,(str,Path)) else library_root or ())]
        loader=Loader(machine,path,library_root or path.parent,total,bridge,cache)
        _boot_phase("loader_constructed",path)
        loader.initializer_arguments=(len(argv),argv_pointer,environment_pointer,apple_pointer,0)
        with start_slot(path):loader.initialize()
        _boot_phase("loader_initialized",path)
        result['libraries']=loader.library_paths
        from arm64_ipc import IPCKernel as MachVM # Mach VM plus guest threads (bsdthread, ulock, psynch, semaphores)
        reserved_cache=[-1,None]
        def reserved_vm():
            count=len(loader.image_pager.ranges)
            if reserved_cache[0]!=count:
                ranges=[(r.start,r.start+r.span) for r in loader.image_pager.ranges]
                if cache is not None:ranges.extend((r.address,r.address+r.size) for r in cache.mappings)
                reserved_cache[:]=[count,ranges]
            return reserved_cache[1]
        kernel=MachVM(machine,loader.memory_budget,getattr(bridge,'read',None),reserved_vm)
        kernel.captured_streams=streams # So a dup of 1 or 2 keeps writing to the same captured bytes.
        from arm64_trace_paths import capture_missing_paths,capture_windowserver_requests
        capture_missing_paths(kernel,result)
        capture_windowserver_requests(kernel,result)
        from arm64_trace_paths import capture_scouting;capture_scouting(kernel,result)
        attach_current_process(kernel)
        if getattr(getattr(kernel,'process_support',None),'debug_targets',None):
            bridge.debug_kernel=kernel
        result['machTraps']=kernel.events
        kernel.main_header=loader.main_header(); kernel.main_path=str(loader.main.path)
        # Preserve the guest exec image for KERN_PROCARGS2. Never read the
        # Python runner's command line or host environment for this query.
        process=current_process_support()
        executable=process.transitions[-1]['path'] if process and process.transitions else kernel.main_path
        kernel.exec_strings=(executable,tuple(argv),tuple(k+'='+v for k,v in guest_environment.items()))
        if metal_config:
            from arm64_sim_metal import attach
            attach(kernel,bridge,loader,metal_config)
        import arm64_guest_processes;arm64_guest_processes.register_task(kernel)
        if task_metrics: # Without the native runtime the bridge's heap is guest memory too, and is not described here.
            arm64_task_measure.attach(kernel,task_meter if native_runtime else None,loader.image_pager,cache,pager,
                [(vm&~(PAGE-1),(vm+length+PAGE-1)&~(PAGE-1)) for vm,length,*_ in segments if length],[(stack,stack+stack_size)])
        import arm64_codesign;arm64_codesign.register(kernel.guest_pid,kernel.main_path) # the run's process registry (LUMENWING_PROC_REGISTRY), for csops about other tasks
        if library_root is not None:
            roots=[library_root] if isinstance(library_root,(str,Path)) else list(library_root)
            apps=[p for p in path.resolve().parents if p.suffix=='.app']
            writable=os.environ.get('LUMENWING_WRITABLE_ROOT')
            if writable: # Opt-in: a fresh home for this run, first in the view, holding only what a Mac lets this process write. A new account, with nothing invented in it.
                real=os.path.realpath(writable)
                if os.path.exists(real) and os.listdir(real) and not os.environ.get('LUMENWING_WRITABLE_ROOT_SHARED'):raise ValueError(f'LUMENWING_WRITABLE_ROOT {real} is not empty: each run starts a fresh home')
                # Inferred: the folder libSystem computes for root, measured in r39; a real dirhelper would make it.
                # private/var/root/Library/Containers: real FinderKit asks for it (r75), and a real Mac's home has it, made there by containermanagerd, which does not run here. Empty.
                # private/var/root/Library/Preferences(/ByHost): a real account has them from its creation. Without them every preference write of
                # real Xcode was refused ("No write access to parent directory", 52 rejected writes in the 2026-11-29 project run) until something
                # happened to create the folder late. Library/Developer/CoreSimulator: the writable copy of a folder Xcode's system resources already have,
                # so real simdiskimaged can create its Images folder in it (it stops otherwise).
                for name in ('Library/Preferences','Library/Developer/CoreSimulator','private/var/root','private/var/root/Library/Containers','private/var/root/Library/Preferences/ByHost','private/tmp','private/var/tmp','private/var/folders/zz/zyxvpxvq6csfxvn_n0000000000000/T','private/var/folders/zz/zyxvpxvq6csfxvn_n0000000000000/C','private/var/folders/zz/zyxvpxvq6csfxvn_n0000000000000/0'):os.makedirs(os.path.join(real,name),exist_ok=True)
                if not os.environ.get('LUMENWING_WRITABLE_ROOT_SHARED'):os.symlink('private/var',os.path.join(real,'var'));os.symlink('private/tmp',os.path.join(real,'tmp')) # A child uses its parent's.
                kernel.writable_root=real;roots=[real,*roots];result['writableRoot']=real
            kernel.file_roots=([Path(r) for r in roots],apps[-1] if apps else None) # Same outermost bundle as the Loader.
            process=kernel.__dict__.get('process_file_view')
            if process is not None:process.inherit_file_view(kernel)
            kernel.prepare_simulator_ocsp_cache()
        if cache is not None:
            program=argv[0].encode('utf8')
            result['machBootstrap']=kernel.bootstrap(cache,pager,dict(argc=len(argv),argv=argv_pointer,envp=environment_pointer,
                progname=argument_pointers[0]+program.rfind(b'/')+1))
        if bridge is not None:
            from arm64_callbacks import Sequence
            if native_runtime:
                # dyld's initializer call: (argc, argv, envp, apple, vars). libSystem runs first and
                # registers objc4, then everything else is scheduled with callbacks available.
                loader.initializer_arguments=(len(argv),argv_pointer,environment_pointer,apple_pointer,kernel.program_vars(cache,loader.main_header(),bridge.alloc))
                def remaining_initializers():
                    calls=loader.take_initializers()
                    return Sequence(calls) if calls else None
                bridge.callbacks.schedule(Sequence(loader.take_initializers(),result=remaining_initializers),entry)
                execution_entry=machine.reg_read(UC_ARM64_REG_PC)
            else:
                pending=loader.take_initializers()
                if cache is not None:
                    # Real libc initialization comes before anything that depends on libc.
                    pending.insert(0,kernel.native_libc_init(cache,loader.main_header(),bridge.alloc,apple_pointer))
                if pending:
                    bridge.callbacks.schedule(Sequence(pending),entry)
                    execution_entry=machine.reg_read(UC_ARM64_REG_PC)
    except (OSError,ValueError,struct.error,UcError) as exc:
        result.update(status='blocked',error=str(exc),pc=hex(entry))
        if loader is not None:
            result['libraries']=loader.library_paths; result['unavailableWeakLibraries']=loader.unavailable_weak_libraries
            result['loaderState']=dict(loader.operation,fixedImages=len(loader.fixed))
        if loader is not None: loader.close()
        if translation_cache is not None: translation_cache.close(flush=False)
        if cache is not None: cache.close()
        raise ExecutionBlocked(str(exc),result) from exc
    def code(uc,address,size,user):
        result['instructions']+=1
        if runner.intercept(address): return
        result['guestInstructions']+=1
        instruction=struct.unpack('<I',bytes(uc.mem_read(address,4)))[0]
        if cache is not None:
            import arm64_pac
            if arm64_pac.handle(uc,address,instruction,unsigned_pac): return
        if instruction&0xffe0001f!=0xd4000001: return
        system_call(uc,address,instruction)
    def interrupt(uc,number,user):
        # EXCP_SWI leaves PC just past the svc. Any other CPU exception is a guest fault to report.
        address=uc.reg_read(UC_ARM64_REG_PC)-4
        if number==1: # EXCP_UDEF leaves PC on the instruction.
            import arm64_pac
            pc=address+4; word=struct.unpack('<I',bytes(uc.mem_read(pc,4)))[0]
            if arm64_pac.is_pacga(word):
                # PACGA only reads and writes registers. Unlike a kernel trap,
                # it cannot change mappings or require a scheduler transition.
                arm64_pac.execute_pacga(uc,pc,word)
                result['pacgaCalls']=result.get('pacgaCalls',0)+1
                return
        if number!=2: raise ValueError(f'Guest CPU exception {number} at or near {address+4:#x}; no recovery was synthesized')
        result['systemCalls']=result.get('systemCalls',0)+1
        system_call(uc,address,struct.unpack('<I',bytes(uc.mem_read(address,4)))[0])
    def intercept(uc,address,size,user): runner.intercept(address)
    def crash_messages():
        """Messages in each loaded image's __crash_info section, crashreporter_annotations_t { version, message, signature, backtrace, message2 }:
        what Apple's code recorded for the crash reporter just before aborting."""
        found=[]
        for image in loader.images:
            for label,start,size,flags in getattr(image,'sections',()):
                if label!='__crash_info' or size<40: continue
                try:
                    version,message,signature,backtrace,second=struct.unpack('<5Q',bridge.read(start,40))
                    for pointer in (message,second):
                        if pointer: found.append(dict(image=str(image.path),message=bridge.cstring(pointer,4096).decode('utf8','replace')))
                except (ValueError,UcError,struct.error): continue
        return found
    def sliced(call):
        # After the kernel call returned, outside the CPU: the one place a long-running thread gives way. See arm64_threads.py.
        def run():
            call()
            preempt=getattr(kernel,'preempt_if_due',None)
            if preempt is not None:preempt()
        return run
    syscall_profile=None
    if os.environ.get('LUMENWING_SYSCALL_PROFILE')=='1':
        try:syscall_profile=kernel.__dict__.setdefault('syscall_profile',{})
        except NameError:pass  # a run without the Mach kernel: nothing to profile
    def profiled(key,call):
        # LUMENWING_SYSCALL_PROFILE=1: count and time each deferred kernel call by number (written with LUMENWING_THREAD_CPU samples).
        def run():
            started=time.monotonic_ns()
            try:call()
            finally:
                detail=key
                if key=='mach-47':  # split message calls by the message id sent (or 'rcv' for receive-only)
                    sent=(kernel.__dict__.get('active_event') or {}).get('message')
                    detail=f'msg:{sent if sent is not None else "rcv"}'
                if detail!=key:
                    row=syscall_profile.get(detail)
                    if row is None:row=syscall_profile[detail]=[0,0]
                    row[0]+=1;row[1]+=time.monotonic_ns()-started
                row=syscall_profile.get(key)
                if row is None:row=syscall_profile[key]=[0,0]
                row[0]+=1;row[1]+=time.monotonic_ns()-started
        return run
    def system_call(uc,address,instruction):
        if (instruction>>5)&0xffff!=0x80: raise ValueError('Unsupported ARM supervisor call')
        number=uc.reg_read(UC_ARM64_REG_X16)
        if syscall_profile is not None:
            key='mach%d'%(number-(1<<64)) if number&(1<<63) else ('bsd%d'%number)
            if number in (5,398) and os.environ.get('LUMENWING_SYSCALL_PROFILE_PATHS')=='1':  # open/openat by path (first 48 bytes)
                try:
                    raw=bytes(uc.mem_read(uc.reg_read(UC_ARM64_REG_X0 if number==5 else UC_ARM64_REG_X1),48));key='open:'+raw.split(b'\0',1)[0].decode('utf8','replace')
                except Exception:key='open:?'
            if number==32752:key='metal:%d'%uc.reg_read(__import__('unicorn.arm64_const',fromlist=['x']).UC_ARM64_REG_X15)  # renderer Metal bridge call, by function index (X15)
            row=syscall_profile.get('all:'+key)
            if row is None:row=syscall_profile['all:'+key]=[0,0]
            row[0]+=1
            _defer=runner.defer
            def defer(call,retry_safe):_defer(profiled(key,call),retry_safe=retry_safe)
        else:defer=runner.defer
        if number&(1<<63):
            signed_number=number-(1<<64)
            # A Mach trap fails before it changes anything, so a live run may pause and retry it. Not the message traps, whose rights are already consumed; their services and routines retry inside.
            defer(sliced(lambda:arm64_scout.guarded_trap(kernel,signed_number,address,lambda:kernel.trap(signed_number,address))),retry_safe=signed_number not in (-31,-32,-47));return
        # Only an actually registered current-thread handler intercepts this
        # call. Otherwise the original native abort guard below stays reachable.
        engine=kernel.__dict__.get('exceptions')
        if number==328 and engine is not None and engine.accepts_software_signal(number):
            defer(sliced(lambda:engine.software_signal(number,address)),retry_safe=False);return
        if number in kernel.BSD_SYSCALLS:
            inline=getattr(kernel,'inline_bsd_trap',None)
            if inline is not None and inline(number,address):return
            defer(sliced(lambda:arm64_scout.guarded_bsd(kernel,number,address,lambda:kernel.bsd_trap(number,address))),retry_safe=True);return
        if number in kernel.TIME_TRAPS:
            # A clock read needs no host transition until input, capture or
            # the scheduler requires work. Keep the normal path at slice boundaries.
            if (hasattr(kernel,'slice_started')
                    and not getattr(kernel.current,'suspend_count',0)
                    and (not getattr(kernel,'deadline_preempt',False)
                         or guest_time.monotonic_ns()<getattr(kernel,'deadline_checked_at',0))
                    and guest_time.monotonic_ns()-kernel.slice_started<kernel.SLICE_NS
                    and (not any(os.environ.get(name) for name in
                                ('LUMENWING_INPUT_DIR','LUMENWING_NATIVE_CAPTURE_REQUEST','LUMENWING_LIVE_DIR'))
                         or (os.environ.get('LUMENWING_CLOCK_FAST')=='1'
                             and os.environ.get('LUMENWING_NATIVE_CLOCK')!='1'
                             and guest_time.monotonic_ns()<getattr(kernel,'clock_poll_deadline',0)))):
                kernel.time_trap(number,address,poll=False);return
            defer(sliced(lambda:kernel.time_trap(number,address)),retry_safe=True);return
        if number==1:
            result['exitCode']=uc.reg_read(UC_ARM64_REG_X0)&255; uc.emu_stop(); return
        if number==521:
            # abort_with_payload(namespace, code, payload, payload_size, reason_string, flags), xnu kern_exit.c: the process ends with an OS reason. As for abort()
            # below, the run stops with the guest's own reason (namespace 18 is OS_REASON_LIBXPC), read from guest memory; nothing is synthesized.
            ns,code,payload,size,reason=(uc.reg_read(r) for r in (UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_X2,UC_ARM64_REG_X3,UC_ARM64_REG_X4))
            text=''
            if reason:
                try:text=bytes(uc.mem_read(reason,512)).split(b'\0')[0].decode('utf8','replace')
                except Exception as problem:text=f'(reason string unreadable: {problem!r})'
            frames=[f['caller'] for f in stack_frames(uc)]
            result['guestAbort']=[dict(namespace=ns,code=code,payload_size=size,message=text,lr=hex(uc.reg_read(UC_ARM64_REG_LR)),frames=frames)]+crash_messages()
            raise ValueError(f'Guest called abort_with_payload: namespace {ns} code {code:#x}: {text[:700]} | lr {uc.reg_read(UC_ARM64_REG_LR):#x} frames {frames[:24]}')
        if number==328 and uc.reg_read(UC_ARM64_REG_X1)&0xffffffff==6 and bridge is not None and native_runtime:
            # __pthread_kill(thread, SIGABRT): abort() ending the process, with the guest's own reason. Other signals still stop as unsupported.
            result['guestAbort']=crash_messages()
            raise ValueError('Guest called abort(): '+('; '.join(item['message'] for item in result['guestAbort'])[:1500] or 'no crash message was recorded'))
        if number in (4,397,121,412) and kernel.files.get(uc.reg_read(UC_ARM64_REG_X0)&0xffffffff,{}).get('socket'): # on a socket: may wait, so outside the CPU
            def socket_write():
                import arm64_sockets
                from arm64_reg_batch import read_x
                values=read_x(kernel.machine,8);event=dict(kind='bsd',number=number,pc=hex(address),arguments=[hex(v) for v in values]);kernel.record(event)
                arm64_sockets.call(kernel.process_support,number,values,address,event)
            defer(sliced(socket_write),retry_safe=False);return
        if number in (4,397): # write, write_nocancel
            fd=uc.reg_read(UC_ARM64_REG_X0); ptr=uc.reg_read(UC_ARM64_REG_X1); count=uc.reg_read(UC_ARM64_REG_X2)
            flags=uc.reg_read(UC_ARM64_REG_NZCV)&~(1<<29)
            if fd not in streams or fd in kernel.files: # A descriptor 1 or 2 set up by a spawn's file actions is that file, not the captured stream.
                # A file opened in the writable home, else EBADF.
                written,error=kernel.write_file(fd,uc.mem_read(ptr,count)) if count<=1<<30 else (0,27) # A real file: real Xcode's plugin cache is 3.3 MB. EFBIG past 1 GB, this kernel's own limit.
                uc.reg_write(UC_ARM64_REG_X0,error or written)
                if error: flags|=1<<29
            else:
                if count>1024*1024: raise ValueError('Probe write exceeds buffer budget')
                if len(streams[fd])+count>4*1024*1024: raise ValueError('Probe output exceeds budget')
                streams[fd].extend(uc.mem_read(ptr,count)); uc.reg_write(UC_ARM64_REG_X0,count)
            uc.reg_write(UC_ARM64_REG_NZCV,flags); uc.reg_write(UC_ARM64_REG_PC,address+4); return
        if number in (121,412): # writev, writev_nocancel: the same streams as write, gathered from struct iovec { base, length }.
            fd=uc.reg_read(UC_ARM64_REG_X0); vector=uc.reg_read(UC_ARM64_REG_X1); count=uc.reg_read(UC_ARM64_REG_X2)&0xffffffff
            flags=uc.reg_read(UC_ARM64_REG_NZCV)&~(1<<29); error=0; data=bytearray()
            if not 1<=count<=1024: error=22 # EINVAL: xnu's writev bounds, UIO_MAXIOV.
            elif (fd not in streams or fd in kernel.files) and not kernel.files.get(fd,{}).get('writable'): error=9 # EBADF, as for write: other descriptors here are read-only.
            else:
                try:
                    for base,length in struct.iter_unpack('<QQ',bytes(uc.mem_read(vector,count*16))):
                        limit=1024*1024 if fd in streams else 1<<30 # Output streams keep the probe budget; a real file does not.
                        if length>limit or len(data)+length>limit: raise ValueError('Probe write exceeds buffer budget')
                        if length: data.extend(uc.mem_read(base,length))
                except UcError: error=14 # EFAULT
            if not error and (fd not in streams or fd in kernel.files): # A file in the writable home; a read-only descriptor is EBADF inside write_file.
                written,error=kernel.write_file(fd,data)
            elif not error:
                if len(streams[fd])+len(data)>4*1024*1024: raise ValueError('Probe output exceeds budget')
                streams[fd].extend(data); written=len(data)
            if error: uc.reg_write(UC_ARM64_REG_X0,error); flags|=1<<29
            else: uc.reg_write(UC_ARM64_REG_X0,written)
            uc.reg_write(UC_ARM64_REG_NZCV,flags); uc.reg_write(UC_ARM64_REG_PC,address+4); return
        if arm64_scout.enabled():
            def answer():
                arm64_scout.note(kernel,'syscall',f'{number}: no such syscall here',f'errno {arm64_scout.ENOSYS}',address);kernel.bsd_finish(address,arm64_scout.ENOSYS,True)
            runner.defer(answer,retry_safe=True);return
        from unicorn import arm64_const as register_constants
        result['unimplementedSystemCall']=dict(number=number,pc=hex(address),caller=hex(uc.reg_read(UC_ARM64_REG_LR)),arguments=[hex(uc.reg_read(getattr(register_constants,'UC_ARM64_REG_X'+str(i)))) for i in range(8)])
        result['unimplementedSystemCall']['frames']=stack_frames(uc)
        if runner.live is not None:
            # Raised outside the CPU, so a live run can pause here too and find the handler on its retry.
            def after_fix():
                if number not in kernel.BSD_SYSCALLS:raise ValueError(f'Unsupported Darwin syscall {number}; no success was synthesized')
                result.pop('unimplementedSystemCall',None);kernel.bsd_trap(number,address)
            runner.defer(after_fix,retry_safe=True);return
        raise ValueError(f'Unsupported Darwin syscall {number}; no success was synthesized')
    from arm64_runner import Runner
    runner=Runner(machine,bridge); runner.use_count=(not native_runtime) if instruction_limit is None else instruction_limit
    if os.environ.get('LUMENWING_NATIVE_QUANTUM'):
        if not native_runtime:raise ValueError('Native quantum requires native runtime')
        from arm64_native_quantum import NativeQuantum,DEFAULT_QUANTUM_NS
        def service_quantum():
            kernel.poll_host_events()
            kernel.preempt_if_due()
        runner.native_quantum=NativeQuantum(machine,os.environ['LUMENWING_NATIVE_QUANTUM'],
            service_quantum,min(DEFAULT_QUANTUM_NS,kernel.SLICE_NS))
    if os.environ.get('LUMENWING_LIVE_DIR') and native_runtime:
        # A live development run. Its trace carries liveReloads; arm64_live says what that does and does not change.
        from arm64_live import LiveSession
        def live_snapshot():
            report=dict(blockedContext=blocked_context(machine,pager,bridge),machTraps=kernel.events[-40:],windowServerRequests=result.get('windowServerRequests'),pc=hex(machine.reg_read(UC_ARM64_REG_PC)))
            if os.environ.get('LUMENWING_LIVE_STDOUT')=='1':
                report['stdoutTail']=streams[1][-4096:].decode('utf8','replace')
            if loader is not None:
                report['failedDlopens']=loader.failed_opens[-6:];report['libraries']=len(loader.library_paths)
                report['serviceLookups']=list(getattr(getattr(kernel,'launchd',None),'service_lookups',{}).values())
                report['diskImageBases']=[dict(path=str(i.path),slide=hex(i.slide),base=hex(min(vm for vm,size,off,length,prot in i.segments if prot)+i.slide)) for i in loader.images if hasattr(i,'segments') and not hasattr(i,'cache')]
            if bridge is not None: # running totals: the change between two snapshots shows what a stalled process keeps asking
                report['hostCalls']=dict(bridge.quiet_counts)
                if hasattr(bridge,'objc_walk'): report['objcWalk']=bridge.objc_walk.report()
            return report
        runner.live=LiveSession(os.environ['LUMENWING_LIVE_DIR'],live_snapshot,result,kernel)
        kernel.live_session=runner.live # arm64_ipc._call_handler: a service's stop pauses too.
    if native_runtime:
        # No per-instruction hook: thunks and dyld entries stop the CPU exactly, the CPU model runs
        # PAC instructions natively (keys off) and svc arrives as an interrupt. Unicorn's count argument
        # adds such a hook, measured 35x slower (outputs/claude-2/speed/), so native runs pass none:
        # only timeout_us stops them, unless a caller opts back in with instruction_limit=True.
        from arm64_tcg_dyld import install as install_tcg_dyld
        pure_dyld=install_tcg_dyld(bridge)
        from arm64_native_selector import install as install_native_selector
        install_native_selector(bridge) # opt-in; its Python bridge hook stays as the fallback
        from arm64_native_tlv import install as install_native_tlv
        pure_dyld|=install_native_tlv(bridge,intercept)
        from arm64_inline_swift import install as install_inline_swift
        pure_dyld|=install_inline_swift(bridge,intercept) # opt-in; the bridge stays as its fallback
        from arm64_objc_walk import install as install_objc_walk
        pure_dyld|=install_objc_walk(bridge,intercept) # opt-in; the bridge stays as its fallback
        # Native bridge-owned entries must not also run the Python range hook.
        cursor=bridge.CODE
        for address in sorted(a for a in pure_dyld if bridge.CODE<=a<bridge.CODE+bridge.CODE_SIZE):
            if cursor<address:machine.hook_add(UC_HOOK_CODE,intercept,begin=cursor,end=address-1)
            cursor=address+4
        if cursor<bridge.CODE+bridge.CODE_SIZE:machine.hook_add(UC_HOOK_CODE,intercept,begin=cursor,end=bridge.CODE+bridge.CODE_SIZE-1)
        for address in bridge.calls:
            if address not in pure_dyld and not bridge.CODE<=address<bridge.CODE+bridge.CODE_SIZE: machine.hook_add(UC_HOOK_CODE,intercept,begin=address,end=address)
        import arm64_pac
        if not arm64_pac.install_native_interrupt(machine,interrupt):
            machine.hook_add(UC_HOOK_INTR,interrupt)
        result['instructionsCounted']=False
        if count_blocks:
            # Native mode's instruction measure: slows the run, so never time a run that uses it. Whole blocks are counted, so a
            # block cut short by a fault or a stop counts in full, and each one that a stop re-enters counts again.
            def block(uc,address,size,user): result['instructions']+=size//4
            machine.hook_add(UC_HOOK_BLOCK,block); result['instructionsCounted']='executed translation blocks'
    else: machine.hook_add(UC_HOOK_CODE,code)
    replacing_image=False
    try:
        if native_runtime:
            kernel.idle_budget_end=guest_time.monotonic_ns()+timeout_us*1000
        if native_runtime and os.environ.get('LUMENWING_SIM_HELPERS_DURING_BOOT')=='1':
            from arm64_simulator_helper_startup import configure
            configure(kernel.__dict__.get('process_support'),guest_environment)
        _boot_phase("native_entry",path)
        if native_runtime and kernel.__dict__.get('process_support') is not None:
            if hasattr(kernel.process_support,'start_gate'):
                machine.reg_write(UC_ARM64_REG_PC,execution_entry)
                kernel.debug_bridge=bridge
                kernel.debug_code=[(vm+loader.main.slide,vm+loader.main.slide+size)
                    for vm,size,off,length,prot in loader.main.segments if prot&4]
            kernel.process_support.wait_for_launch()
            _boot_phase("launch_released",path)
        if pager is not None and os.environ.get('LUMENWING_DYNARMIC_KEEP_PREWARM')=='1':
            from arm64_keep_prewarm import prewarm
            result['translationPrewarm']=prewarm(machine,pager)
        _boot_phase("guest_started",path)
        runner.run(execution_entry,sentinel,result,instructions,timeout_us)
        # A spawned child's main returned: as a Mac's start code does, call real libSystem exit(), which flushes stdio and runs atexit. Without it, a real tool's printf output is lost (measured, real xcode-select). Only a spawned child, so other runs end as before.
        process=kernel.__dict__.get('process_support')
        # LUMENWING_EXIT_THROUGH_LIBSYSTEM=1 does the same for the top-level program: a one-shot command-line tool (tools/cli/run_tool.py) whose
        # buffered stdout was otherwise lost (measured 2026-12-05: a clang-built hello's puts printed nothing). Off by default so a
        # simulator boot client, whose host services outlive its main, ends exactly as before.
        through_libsystem=process is not None and process.child_report is not None or os.environ.get('LUMENWING_EXIT_THROUGH_LIBSYSTEM')=='1'
        if through_libsystem and result['exitCode'] is None and machine.reg_read(UC_ARM64_REG_PC)==sentinel and cache is not None:
            machine.reg_write(UC_ARM64_REG_LR,sentinel)
            runner.run(cache.lookup('/usr/lib/libSystem.B.dylib','_exit'),sentinel,result,instructions,timeout_us) # x0 still holds main's return value.
        if result['exitCode'] is None:
            if bridge is not None and bridge.exit_code is not None: result['exitCode']=bridge.exit_code
            elif machine.reg_read(UC_ARM64_REG_PC)==sentinel: result['exitCode']=machine.reg_read(UC_ARM64_REG_X0)&255
            else: raise ValueError('Probe stopped without completion (instruction/time budget)')
        result['status']='completed'
        retain_boot_timeout=False
        if process is not None and result['exitCode']!=0:
            from arm64_simulator_service_lifetime import retain_native_boot_services
            retain_boot_timeout=retain_native_boot_services(process,path,arguments,result['exitCode'],streams[2].decode('utf8','replace'))
        if retain_boot_timeout:
            # Preserve the real failed CLI result before hosting its existing
            # native services. The guest CPU is never resumed by this loop.
            result.update(stdout=streams[1].decode('utf8','replace'),stderr=streams[2].decode('utf8','replace'))
            result['nativeBootClientExit']=dict(exitCode=result['exitCode'],stderr=result['stderr'],arguments=list(arguments),nativeBootVerified=False)
            folder=os.environ.get('LUMENWING_LIVE_DIR')
            if folder:
                with open(os.path.join(folder,'native-boot-client-exit.json'),'w') as stream:json.dump(result['nativeBootClientExit'],stream)
        if process is not None and (result['exitCode']==0 or retain_boot_timeout):
            process.serve_after_exit(int(os.environ.get('LUMENWING_KEEP_SERVICES_SECONDS') or 0),result,
                                     replace_boot_timer=boot_wall_timer, guest_environment=guest_environment)
    except ExecRequest as request:
        replacing_image=True
        result.update(status='replaced-by-exec',exitCode=None,stdout=streams[1].decode('utf8','replace'),stderr=streams[2].decode('utf8','replace'))
        request.result=result
        raise
    except (OSError,ValueError,struct.error,UcError) as exc:
        paging_error=pager.error if pager is not None else None
        if paging_error is None and loader is not None: paging_error=loader.image_pager.error
        cause=paging_error if isinstance(exc,UcError) and paging_error is not None else exc
        message=f'ARM64 execution failed: {cause}' if isinstance(cause,UcError) else str(cause)
        result.update(status='blocked',error=message)
        try:result['blockedContext']=blocked_context(machine,pager,bridge)
        except Exception as diagnostic:
            result['blockedContext']=dict(reportError=repr(diagnostic))
            exc.add_note('Stopped-context reporting was incomplete: '+repr(diagnostic))
        raise ExecutionBlocked(message,result) from exc
    finally:
        if replacing_image:
            # No CPU reads from an inherited, deliberately detached parent
            # context. All genuine execution errors retain the reports below.
            if runner.native_quantum is not None:runner.native_quantum.close()
            native_tlv=getattr(bridge,'native_tlv',None)
            if native_tlv is not None:native_tlv.close()
            native_memmove=getattr(bridge,'native_memmove',None)
            if native_memmove is not None:native_memmove.close()
            if loader is not None:loader.close()
            if translation_cache is not None:translation_cache.close(flush=True)
            if cache is not None:cache.close()
        else:
            if runner.native_quantum is not None:
                result['nativeSchedulingQuantum']=runner.native_quantum.report()
                runner.native_quantum.close()
            result['stdout']=streams[1].decode('utf8','replace'); result['stderr']=streams[2].decode('utf8','replace')
            import resource; result['hostPeakRSSMiB']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024
            result['pc']=hex(machine.reg_read(UC_ARM64_REG_PC))
            result['mappedMachVMBytes']=kernel.mapped_bytes
            result['commpageReads']=dict(kernel.commpage_reads)
            if loader is not None:
                # Covers cache and image pages, Mach VM, the heap and bootstrap pages. The
                # stack, the sentinel and the bridge's fixed mappings are not charged.
                result['memoryBudget']=dict(limitBytes=loader.memory_budget.limit,usedBytes=loader.memory_budget.used)
                result['libraries']=loader.library_paths; result['unavailableWeakLibraries']=loader.unavailable_weak_libraries
                result['loaderState']=dict(loader.operation,fixedImages=len(loader.fixed))
                result['failedDlopens']=loader.failed_opens; result['failedDlsyms']=loader.failed_lookups
                result['serviceLookups']=list(getattr(getattr(kernel,'launchd',None),'service_lookups',{}).values())
                # Where each on-disk image was placed, so its frames can be named from fact. Cached images are found through the cache itself.
                result['diskImageBases']=[dict(path=str(i.path),slide=hex(i.slide),base=hex(min(vm for vm,size,off,length,prot in i.segments if prot)+i.slide)) for i in loader.images if hasattr(i,'segments') and not hasattr(i,'cache')]
                result['delayedLibraries']=sorted(str(path) for path in loader.delayed)
                result['functionVariants']=getattr(loader,'function_variants',[])
                if bridge is not None:
                    result['registeredObjCImages']=len(bridge.objc.images); result['registeredObjCClasses']=len(bridge.objc.names)
                    result['ignoredObjCCategories']=bridge.objc.ignored_categories
                    result['duplicateObjCClasses']=bridge.objc.duplicate_classes
                result['mappedImageBytes']=total+loader.image_pager.mapped_bytes
                loader.close()
            if pager is not None: result['mappedCacheBytes']=pager.mapped_bytes
            if hasattr(machine,'native_pac_interrupt'):
                result['pacgaNativeCalls']=machine.native_pac_interrupt[0].calls
                result['clockNativeCalls']=machine.native_pac_interrupt[0].clock_calls
            if getattr(machine,'macrun_tcg_pacga',False):
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                count=uclib.uc_macrun_pacga_count
                count.argtypes=[ctypes.c_void_p];count.restype=ctypes.c_uint64
                result['pacgaTCGCalls']=count(machine._uch)
            if os.environ.get('LUMENWING_HOOK_CACHE')=='1':
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                counts=uclib.uc_macrun_hook_cache_counts
                counts.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_uint64)]
                counts.restype=None
                hits,misses=ctypes.c_uint64(),ctypes.c_uint64()
                counts(machine._uch,ctypes.byref(hits),ctypes.byref(misses))
                result['emulatorHookCache']=dict(enabled=True,hits=hits.value,misses=misses.value)
            native_memmove=getattr(bridge,'native_memmove',None)
            native_tlv=getattr(bridge,'native_tlv',None)
            if native_tlv is not None:
                result['nativeTLV']=native_tlv.report();native_tlv.close()
            if native_memmove is not None:
                result['nativeMemmove']=dict(calls=native_memmove.state.calls,
                    bytes=native_memmove.state.bytes,fallbacks=native_memmove.state.fallbacks,
                    rangeCalls=native_memmove.state.range_calls)
                native_memmove.close()
            result['machTrapsDropped']=kernel.events_dropped
            if bridge is not None: result['guestCallbacksDropped']=bridge.callbacks.events_dropped
            if hasattr(kernel,'thread_report'):
                result['guestThreads']=kernel.thread_report(); result['guestThreadStacks']=thread_stacks(machine,kernel)
                result['cpuPageSize']=machine.ctl_get_page_size()
            if bridge is not None and hasattr(bridge,'heap'):
                result['guestHeap']=bridge.heap.stats(); result['quietHostCalls']=dict(bridge.quiet_counts)
                if hasattr(bridge,'tcg_dyld_counts'): result['tcgDyldCalls']=bridge.tcg_dyld_counts()
                if hasattr(bridge,'inline_swift'): result['inlineSwift']=bridge.inline_swift.report()
                if hasattr(bridge,'objc_walk'): result['objcWalk']=bridge.objc_walk.report()
                if hasattr(bridge,'native_selector_counts'): result['nativeSelector']=bridge.native_selector_counts()
                if hasattr(bridge,'native_mutable_counts'): result['nativeMutableImages']=bridge.native_mutable_counts()
                if os.environ.get('LUMENWING_DUMP_BRIDGE_CALLS'):
                    import json as _json
                    with open(os.environ['LUMENWING_DUMP_BRIDGE_CALLS'],'w') as _out:_json.dump({hex(k):v for k,v in bridge.calls.items()},_out)
                result['nativeObjCCallbacks']=bridge.native_objc_callbacks
                result['recentHostCalls']=list(bridge.recent)[-64:]
                if kernel.__dict__.get('syscall_profile'):result['syscallProfile']={k:list(v) for k,v in kernel.syscall_profile.items()}
                if os.environ.get('LUMENWING_GUEST_SYMBOLS') and getattr(bridge,'loader',None) is not None:
                    # Profiling aid: name every guest block Dynarmic compiled (its perf map, PERF_BUILDID_DIR), so host perf samples
                    # can be summed per guest function. Writes {guest pc: "image!symbol+off"}.
                    import json as _json,re as _re,arm64_progress as _progress
                    _perf=os.path.join(os.environ.get('PERF_BUILDID_DIR','/tmp'),f'perf-{os.getpid()}.map');_names={}
                    if os.path.exists(_perf):
                        _symbols=_progress.Symbols(bridge.loader)
                        for _line in open(_perf):
                            _m=_re.search(r'a64_([0-9A-F]{16})_',_line)
                            if not _m or _m.group(1) in _names:continue
                            try:_entry=_symbols.name(int(_m.group(1),16))
                            except Exception as _error:_entry=dict(error=type(_error).__name__)
                            _names[_m.group(1)]=f"{_entry.get('image','?')}!{_entry.get('name','?')}"
                    with open(os.environ['LUMENWING_GUEST_SYMBOLS'].replace('{pid}',str(os.getpid())),'w') as _out:_json.dump(_names,_out)  # {pid}: one file per process
            if os.environ.get('LUMENWING_VM_PROFILE')=='1':
                result['vmChurnProfile']=dict(
                    regionCache=dict(getattr(machine,'_region_cache_stats',{})),
                    liveRegions=len(list(machine.mem_regions())),
                    liveAllocations=len(kernel.allocations) if 'kernel' in locals() else 0,
                )
            if os.environ.get('LUMENWING_INCREMENTAL_MAP')=='1':
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                delta_count=uclib.uc_macrun_map_delta_count
                delta_count.argtypes=[ctypes.c_void_p];delta_count.restype=ctypes.c_uint64
                result['incrementalMemoryMap']=dict(enabled=True,deltas=int(delta_count(machine._uch)))
            if os.environ.get('LUMENWING_TCG_FORWARD_TRACE')=='1':
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                trace_sites=uclib.uc_macrun_forward_trace_sites
                trace_sites.argtypes=[ctypes.c_void_p];trace_sites.restype=ctypes.c_uint64
                result['nativeForwardTrace']=dict(enabled=True,translated_sites=int(trace_sites(machine._uch)),executed_instructions_counted=False)
            if cache is not None and hasattr(cache,'selector_cache_stats'):
                result['immutableSelectorCache']=dict(cache.selector_cache_stats,entries=len(cache.selector_cache),retained_name_bytes=cache.selector_cache_bytes)
            if os.environ.get('LUMENWING_TB_VICTIM_CACHE')=='1':
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                victim_counts=uclib.uc_macrun_tb_victim_counts
                victim_counts.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint64)];victim_counts.restype=None
                values=(ctypes.c_uint64*2)();victim_counts(machine._uch,values)
                result['nativeTBVictimCache']=dict(enabled=True,second_slot_hits=int(values[0]),second_slot_misses=int(values[1]))
            if os.environ.get('LUMENWING_LAZY_FILL_RESTORE') in ('0','1'):
                import ctypes
                from unicorn.unicorn_py3.unicorn import uclib
                lazy_counts=getattr(uclib,'uc_macrun_lazy_fill_counts',None)
                if lazy_counts is not None: # only the build-lazy-fill emulator exports it
                    lazy_counts.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint64)];lazy_counts.restype=None
                    values=(ctypes.c_uint64*2)();lazy_counts(machine._uch,values)
                    result['nativeLazyFill']=dict(enabled=os.environ['LUMENWING_LAZY_FILL_RESTORE']=='1',restores_skipped=int(values[0]),jump_cache_clears=int(values[1]))
                for name,key,fields in (('uc_macrun_jc_miss_counts','nativeJumpCacheMisses',('empty_slot','same_pc_other_flags','other_block')),
                                        ('uc_macrun_keep_jmp_counts','nativeKeepJumpOnMap',('clears_kept','clears_done'))):
                    counts=getattr(uclib,name,None) # only the build-branch-cache emulator exports these
                    if counts is None:continue
                    counts.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint64)];counts.restype=None
                    values=(ctypes.c_uint64*len(fields))();counts(machine._uch,values)
                    result[key]=dict(zip(fields,(int(v) for v in values)),bti_flagless=os.environ.get('LUMENWING_BTI_FLAGLESS')=='1',keep_jump_on_map=os.environ.get('LUMENWING_KEEP_JMP_ON_MAP')=='1')
            clock_server=getattr(getattr(kernel,'launchd',None),'windowserver',None)
            clock_receiver=getattr(clock_server,'native_timing_receiver',None)
            if clock_receiver is not None:
                sample=clock_receiver.latest or {}
                result['nativeDisplayClock']=dict(transport='authenticated native C++ UDP',
                    accepted_observations=clock_receiver.accepted,provider_pid=sample.get('pid'),
                    last_sequence=sample.get('sequence'),period_ns=sample.get('period_ns'))
            if translation_cache is not None:
                result['translationCache']=translation_cache.close(flush=True)
            if cache is not None: cache.close()
    return result

from shared_loader_cpu import image_scope as shared_cpu_image_scope
run_image=process_entrypoint(shared_cpu_image_scope(run_image))

def main():
    trace_owner=os.getpid()
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('binary'); parser.add_argument('--library-root',action='append',help='ordered library root; repeat for several (first match wins)')
    parser.add_argument('--host-bridge',action='store_true'); parser.add_argument('--trace',type=Path)
    parser.add_argument('--shared-cache'); parser.add_argument('--unsigned-pac',action='store_true')
    parser.add_argument('--memory-mb',type=int,default=256)
    parser.add_argument('--guest-heap-mb',type=int,help='map a dedicated guest malloc region of this size (shared cache only)')
    parser.add_argument('--instructions',type=int,default=100000); parser.add_argument('--timeout-us',type=int,default=2000000)
    parser.add_argument('--native-runtime',action='store_true',help="run Apple's libSystem, libobjc and frameworks natively; the loader stands in only for dyld")
    parser.add_argument('--wall-seconds',type=int,help='stop at this wall time and still write the trace, naming where the host was. --timeout-us counts only time inside the CPU emulator')
    parser.add_argument('--count-blocks',action='store_true',help='native mode: count instructions from executed blocks; slows the run, so do not time it')
    parser.add_argument('--instruction-limit',action='store_true',default=None,help="native mode: enforce --instructions with Unicorn's count, measured 35x slower. Otherwise only --timeout-us stops a native run")
    args=parser.parse_args()
    def write_trace(result):
        # Forked guests inherit the CLI and can reach its error handler. Their
        # diagnostics must not replace a trace from the original invocation.
        pid=os.getpid()
        path=args.trace if pid==trace_owner else args.trace.with_name(f'{args.trace.name}.child-{pid}')
        path.write_text(json.dumps(result,indent=2,default=lambda value:value.hex() if isinstance(value,(bytes,bytearray)) else str(value))+'\n')
    if args.wall_seconds or args.trace:
        import signal,traceback
        def stopped_from_outside(number,frame):
            # Runs between Python bytecodes, so a long stretch inside the emulator is only interrupted when it next returns.
            where=' <- '.join(f'{item.name}:{item.lineno}' for item in reversed(traceback.extract_stack(frame)[-8:]))
            cause=f'Wall-clock limit of {args.wall_seconds} s' if number==signal.SIGALRM else f'Signal {number} from outside this process'
            error=ValueError(f'{cause} reached in {where}; this is a measurement limit, not a guest failure')
            import arm64_runner
            if arm64_runner.Runner.active is None:raise error
            arm64_runner.Runner.active.stop_from_outside(error)
        signal.signal(signal.SIGALRM,stopped_from_outside); signal.signal(signal.SIGTERM,stopped_from_outside)
        if args.wall_seconds: signal.alarm(args.wall_seconds)
    try:
        invoke=run_image
        if os.environ.get('LUMENWING_SPAWN_CHILDREN'):
            # The service opt-in must attach the process manager at the CLI
            # boundary too. A bare run_image has no current virtual process,
            # so launchd cannot actually start an allowed service.
            from functools import partial
            from arm64_process import run_exec_chain
            invoke=partial(run_exec_chain,run_image)
        result=invoke(args.binary,library_root=args.library_root,host_bridge=args.host_bridge,instructions=args.instructions,timeout_us=args.timeout_us,shared_cache=args.shared_cache,unsigned_pac=args.unsigned_pac,memory_mb=args.memory_mb,guest_heap_mb=args.guest_heap_mb,native_runtime=args.native_runtime,count_blocks=args.count_blocks,instruction_limit=args.instruction_limit,boot_wall_timer=bool(args.wall_seconds))
        if args.trace: write_trace(result)
        print(json.dumps(result,indent=2,default=lambda value:value.hex() if isinstance(value,(bytes,bytearray)) else str(value))); return result['exitCode']
    except (OSError,ValueError,struct.error,UcError) as exc:
        if args.trace:
            from native_failure_diagnostics import failure_report
            result=failure_report(exc,ExecutionBlocked)
            write_trace(result)
        print(str(exc),file=sys.stderr); return 2
if __name__=='__main__': sys.exit(main())
