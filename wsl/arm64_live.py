"""With LUMENWING_DEBUGGER=1, the shared worker freezes guest execution and the
run's guest clocks at a stop. Other guest host processes are debugger-stopped;
the failing caller retains its Python stack for a real host-handler repair.
Host guards and external wall-clock limits continue. A completed safe call
releases its pause at the next CPU entry, after the reply has been committed.
An unhandled precise CPU fault retains its PC and is retried without skipping
the instruction. No success result or memory contents are fabricated.

Legacy live development runs: at a retry-safe stop, pause, let the kernel's own Python be fixed, and carry on, instead of repeating many minutes of startup.

Set LUMENWING_LIVE_DIR. At a stop the run writes <dir>/stop.json and waits for <dir>/go, then patches changed modules and retries the call.
Only this kernel's Python changes. Apple's code and the guest's state are never touched. A trace from such a run says so in liveReloads, and a
fresh run is what verifies it. Retry-safe means a BSD syscall or a dyld bridge call: a Mach message has consumed its rights before its handler runs,
so a retry would consume them twice, and those stops end the run as usual.

When anything changed, every kernel module is run again in dependency order, because a class can compute a value from its parent's at creation
(BSD_SYSCALLS does). A class's existing dict, list or set is kept: it may be live state (Callbacks.live), so a changed table of constants does not take effect.

Limits, all of them visible: code already bound stays old (a hook's bound method, an instance wrapper made at startup); state an __init__ would have
set is not created, so new handlers use getattr defaults; and arm64-experiment.py itself is not patched.

Checkpoints: with LUMENWING_CHECKPOINT=1, each pause first forks a frozen copy of the whole run, replacing the previous copy, and so does each safe point
once LUMENWING_CHECKPOINT_EVERY seconds (default 600) have passed, because a long run may have no stops to save at. If the run later crashes or is lost,
touching <dir>/restore wakes the copy. A copy from a pause then waits at that same stop for <dir>/go, as a fresh pause does; a copy from a safe point
carries straight on. A memory guard stops the runner, not the copy: the copy lists itself in /tmp/macrun-checkpoint-keep. An unused copy ends itself an
hour after its runner is gone. Guest memory is private anonymous
memory, so the copy's guest is exactly as it was. What the two share: file descriptor offsets, and the clock moves on, so a restored guest sees time
pass as across a sleep. Costs up to one more run's worth of memory as the run writes. A restored run says so in liveReloads, and only a fresh run verifies.
"""
import hashlib,json,os,signal,sys,time,traceback,types

def fix_cells(value,new,old):
    """A method's zero-argument super() holds its class in a closure cell: point it at the class that stays."""
    if isinstance(value,(staticmethod,classmethod)):value=value.__func__
    functions=(value.fget,value.fset,value.fdel) if isinstance(value,property) else (value,)
    for function in functions:
        for cell in getattr(function,'__closure__',None) or ():
            try:
                if cell.cell_contents is new:cell.cell_contents=old
            except ValueError:pass # An empty cell.
def patch_module(module,edited=True):
    """Run a module's source in its own namespace, then put its new methods on the existing classes. Live objects keep their class, so isinstance holds.
    edited=False means its source did not change, and it is only being run again for a class computing from a parent: it keeps every module-level value, plain ones
    too. A value can come from something random: arm64_pac.PACGA_KEY did, and regenerating it made real CF trap on every object signed before the patch."""
    old={name:value for name,value in vars(module).items() if isinstance(value,type) and value.__module__==module.__name__}
    # Anything at module level that is not a plain constant, function, class or module has an identity live code depends on, such as a ContextVar with tokens
    # outstanding, or a sentinel like arm64_ipc.BLOCKED. It stays. A changed constant takes effect; a changed one of these does not.
    plain=(int,float,str,bytes,tuple,frozenset,bool,type(None),type,types.FunctionType,types.ModuleType,types.BuiltinFunctionType)
    code=(type,types.FunctionType,types.ModuleType,types.BuiltinFunctionType)
    kept={name:value for name,value in vars(module).items() if not name.startswith('__') and not isinstance(value,plain if edited else code)}
    exec(compile(open(module.__file__,encoding='utf8').read(),module.__file__,'exec'),module.__dict__)
    module.__dict__.update(kept)
    for name,existing in old.items():
        new=module.__dict__.get(name)
        if new is existing or not isinstance(new,type):continue
        for key,value in vars(new).items():
            if key in ('__dict__','__weakref__') or isinstance(value,(types.MemberDescriptorType,types.GetSetDescriptorType)):continue
            if isinstance(value,(dict,list,set,bytearray)) and key in vars(existing):continue # May be live state.
            fix_cells(value,new,existing)
            setattr(existing,key,value)
        module.__dict__[name]=existing
def source_hashes():
    hashes={};cache=globals().setdefault('_SOURCE_HASH_CACHE',{})
    for name,module in list(sys.modules.items()):
        path=getattr(module,'__file__',None)
        if path and path.endswith('.py') and (name.startswith('arm64_') or name=='dyld_cache') and name!='arm64_live':
            info=os.stat(path)
            stamp=(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
            previous=cache.get(path)
            if previous is not None and previous[0]==stamp:
                hashes[name]=previous[1];continue
            digest=hashlib.sha256()
            try:
                with open(path,'rb') as stream:
                    block=65536;position=0
                    while True:
                        try:chunk=stream.read(block)
                        except OSError as error:
                            # WSL's file server can reject a larger read under
                            # host memory pressure. Retry from the last fully
                            # hashed byte, with bounded smaller requests.
                            if error.errno!=12 or block<=4096:raise
                            stream.seek(position);block//=2;continue
                        if not chunk:break
                        digest.update(chunk);position+=len(chunk)
            except OSError as error:
                raise OSError(error.errno,f'Hashing live module {name}: {error.strerror}',path) from error
            hashes[name]=digest.hexdigest()[:16]
            cache[path]=(stamp,hashes[name])
    return hashes
STAMPS={}
def stamps():
    """Size and change time of every kernel module's source: a stat each, where a hash would read them all."""
    out={}
    for name,module in list(sys.modules.items()):
        path=getattr(module,'__file__',None)
        if path and path.endswith('.py') and (name.startswith('arm64_') or name in('dyld_cache','sim_cache')) and name!='arm64_live':
            info=os.stat(path);out[name]=(info.st_size,info.st_mtime_ns)
    return out
def refresh():
    """LUMENWING_FRESH_CODE=1, between an exec and the new image, when no guest is loaded: modules edited since this process's code was loaded are run again.
    A development aid: the run says so (freshCode in its report), and only a run from a clean start verifies a change."""
    current=stamps();changed=[name for name,stamp in current.items() if STAMPS.setdefault(name,stamp)!=stamp];problems=[]
    if changed:
        for name in sorted(current,key=lambda name:(RANKS.get(name,6),name)):
            try:patch_module(sys.modules[name],edited=name in changed)
            except Exception as problem:problems.append(f'{name}: {problem}')
        STAMPS.update(current)
    return dict(changed=sorted(changed),problems=problems)
RANKS={'dyld_cache':0,'arm64_mach':1,'arm64_bridge':1,'arm64_threads':2,'arm64_ipc':3,'arm64_launchd':4,'arm64_xpc_peer':5} # Parents before those computing from them.
class LiveSession:
    def __init__(self,folder,snapshot,result,kernel=None):
        self.debug_pause=None
        self.owner_pid=os.getpid()
        self.folder=folder;self.snapshot=snapshot;self.result=result;self.hashes=source_hashes();self.stops=0;self.kernel=kernel
        os.makedirs(folder,exist_ok=True);self.checkpointing=bool(os.environ.get('LUMENWING_CHECKPOINT'))
        for name in ('go','stop.json'):
            if os.path.exists(os.path.join(folder,name)):os.remove(os.path.join(folder,name))
        result['liveReloads']=[]
    def scope_to_current_process(self):
        pid=os.getpid()
        if pid==self.owner_pid:return
        # A fork may fail before exec creates a new LiveSession. Its inherited
        # pause handler must use the child's diagnostic folder immediately.
        expected=os.path.join(self.folder,f'child-{pid}')
        configured=os.environ.get('LUMENWING_LIVE_DIR')
        self.folder=configured if configured==expected else expected
        os.makedirs(self.folder,exist_ok=True)
        self.owner_pid=pid;self.stops=0;self.checkpointing=False
        self.checkpoint_pid=None
    def run(self,call):
        self.scope_to_current_process()
        if self.checkpointing:self.periodic_checkpoint()  # LUMENWING_CHECKPOINT read once: this wraps every retry-safe kernel call
        while True:
            try:
                return call() # pause() has already released any debugger pause before this retry
            except Exception as error:
                if 'measurement limit' in str(error) or str(error).startswith('Run time budget ended'):raise # A limit or a signal from outside, never a stop to pause at.
                if type(error).__name__=='ExecRequest':raise # Not a stop: a forked child leaving for its new image. Measured on r61: paused here, it wrote stop.json into its parent's live folder.
                self.pause(error)
    def periodic_checkpoint(self):
        if not os.environ.get('LUMENWING_CHECKPOINT'):return
        now=time.monotonic()
        if now-getattr(self,'checkpoint_at',self.__dict__.setdefault('started_at',now))<float(os.environ.get('LUMENWING_CHECKPOINT_EVERY','600')):return
        self.checkpoint()
    def checkpoint(self):
        if not os.environ.get('LUMENWING_CHECKPOINT'):return
        if os.environ.get('LUMENWING_SHARED_CPU_DIR'):
            raise ValueError('Host fork checkpoints cannot preserve a shared CPU context; checkpoint creation is refused')
        self.checkpoint_at=time.monotonic()
        previous=getattr(self,'checkpoint_pid',None)
        if previous:
            raise ValueError('Existing diagnostic checkpoint is preserved; identity-verified retirement is required before replacement')
        sys.stdout.flush();sys.stderr.flush()
        runner=os.getpid();pid=os.fork()
        if pid:
            self.checkpoint_pid=pid
            with open(os.path.join(self.folder,'checkpoint.json'),'w') as stream:json.dump(dict(pid=pid,runner=runner,stop=self.stops,atUTC=time.strftime('%H:%M:%SZ',time.gmtime())),stream)
            return
        os.setsid() # The copy outlives the runner's process group, so a crash or a group stop leaves it. Stop it by its pid in checkpoint.json.
        signal.alarm(0)
        keep='/tmp/macrun-checkpoint-keep';os.makedirs(keep,exist_ok=True);mark=os.path.join(keep,str(os.getpid()));open(mark,'w').close()
        restore=os.path.join(self.folder,'restore');gone=None
        # Told to stop while frozen, a copy ends and writes nothing: its normal stop would save its old state over the runner's trace, as it did on r68.
        def end_frozen(number,frame):
            try:os.remove(mark)
            except OSError:pass
            os._exit(0)
        carried=signal.signal(signal.SIGTERM,end_frozen)
        while not os.path.exists(restore):
            time.sleep(1)
            try:os.kill(runner,0);gone=None
            except OSError:gone=gone or time.monotonic()
            if gone and time.monotonic()-gone>3600:
                os.remove(mark);os._exit(0)
        signal.signal(signal.SIGTERM,carried)
        os.remove(restore);os.remove(mark)
        self.checkpoint_pid=None
        signal.alarm(int(os.environ.get('LUMENWING_CHECKPOINT_WALL','5400')))
        self.result['liveReloads'].append(dict(stop=self.stops,error='Restored from a checkpoint; this run lost what came after it',changed={},failed=[]))
        with open(os.path.join(self.folder,'restored.json'),'w') as stream:json.dump(dict(pid=os.getpid(),stop=self.stops,atUTC=time.strftime('%H:%M:%SZ',time.gmtime())),stream)
    def pause(self,error):
        self.scope_to_current_process()
        if os.environ.get('LUMENWING_DEBUGGER')=='1':
            client=getattr(getattr(self.kernel,'machine',None),'client',None)
            if client is not None and getattr(client,'owner_pid',os.getpid())!=os.getpid():
                # A child that fails between fork and exec still holds its parent's client, closed at fork. Pause through
                # a connection of its own (the worker knows it as this pid), so it can stop for repair like any process.
                from shared_client import SharedClient
                client=SharedClient(os.environ['LUMENWING_SHARED_CPU_DIR']);self.pause_client=client
            if client is None or getattr(client,'debug_clock',None) is None:
                raise RuntimeError('Whole-system debugger requires a clock-aware shared CPU') from error
            paused=client.op('debug_pause',reason=f'{type(error).__name__}: {error}')
            self.debug_pause=paused['generation'];self.debug_pause_client=client
            if hasattr(client,'debug_resume_generation'):client.debug_resume_generation=None
        if self.kernel is not None and hasattr(self.kernel,'flush_stderr'):self.kernel.flush_stderr(True)
        self.stops+=1;report=dict(stop=self.stops,hostPid=self.owner_pid,error=str(error)[:4000],kind=type(error).__name__,
            hostFrames=[f'{frame.name}:{frame.lineno}' for frame in traceback.extract_tb(error.__traceback__)[-6:]])
        report['debuggerPauseGeneration']=self.debug_pause
        report['retryBoundary']='Existing handler call; committed side effects are retained, not rolled back'
        report.update(self.snapshot())
        temporary=os.path.join(self.folder,'stop.tmp')
        with open(temporary,'w') as stream:json.dump(report,stream,default=lambda value:value.hex() if isinstance(value,(bytes,bytearray)) else str(value))
        for attempt in range(50): # On /mnt/c a Windows reader can hold the file for a moment; Codex's client lost a run to this.
            try:os.replace(temporary,os.path.join(self.folder,'stop.json'));break
            except PermissionError:
                if attempt==49:raise
                time.sleep(0.02)
        go=os.path.join(self.folder,'go')
        self.checkpoint()
        while True:
            while not os.path.exists(go):time.sleep(0.5)
            try:os.remove(go)
            except FileNotFoundError:continue
            if os.environ.get('LUMENWING_LIVE_RELOAD')=='0':
                with open(os.path.join(self.folder,'resume-rejected.json'),'w') as stream:
                    json.dump(dict(pid=self.owner_pid,reason='Source reload disabled for this run'),stream)
                continue
            break
        current=source_hashes();changed=sorted(name for name,digest in current.items() if digest!=self.hashes.get(name))
        failed=[]
        if changed:
            for name in sorted(current,key=lambda name:(RANKS.get(name,6),name)):
                # A module first imported since the last pause has no earlier hash, so nothing says it was edited.
                try:patch_module(sys.modules[name],edited=name in self.hashes and self.hashes[name]!=current[name])
                except Exception as problem:
                    if 'measurement limit' in str(problem):raise
                    failed.append(f'{name}: {problem}') # A source error remains retryable; external termination does not.
        self.hashes=current
        # arm64_process adds to BSD_SYSCALLS on the kernel instance, which would hide the class's new value.
        if self.kernel is not None and 'BSD_SYSCALLS' in vars(self.kernel):self.kernel.BSD_SYSCALLS=self.kernel.BSD_SYSCALLS|type(self.kernel).BSD_SYSCALLS
        self.result['liveReloads'].append(dict(stop=self.stops,error=str(error)[:600],changed={name:current[name] for name in changed},failed=failed))
        with open(os.path.join(self.folder,'reload.json'),'w') as stream:json.dump(self.result['liveReloads'][-1],stream)
        # Release the whole-system pause before the handler is retried. A retried handler may wait on the guest clock
        # (select or mach_msg with a timeout, a sleep), and a frozen clock only this guest could unfreeze never moves:
        # the system hung until a manual resume. The retry now runs like any other call; failing again pauses again.
        if self.debug_pause is not None:
            client=self.debug_pause_client
            try:client.op('debug_resume',generation=self.debug_pause)
            finally:
                self.debug_pause=None;self.debug_pause_client=None
                if client is getattr(self,'pause_client',None):client.close();self.pause_client=None
