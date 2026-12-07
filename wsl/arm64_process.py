"""Bounded exec-in-place, opt-in child processes and notifyd polling for the ARM64 virtual kernel.

No child is invented. Ordinary spawn stops by name unless the runner asked for
ProcessSupport(spawn_children=True): then each child is a real forked host process
holding its own kernel and address space, replaced by exec with the requested image,
and its PID and exit status are that process's own. Mach messages cross through
arm64_task_link. Asynchronous notify registrations stop by name. Apple libSystem/Libnotify code
remains untouched. Attach at kernel construction; use run_exec_chain at the host
runner boundary. Primary contracts: xnu spawn_internal.h/kern_exec.c and Apple's
Libnotify notify_ipc.defs/libnotify.c. See outputs/codex/HANDOFF.md.
"""
import guest_clock as guest_time
import contextvars,functools,gc,hashlib,json,os,signal,socket,struct,sys,time
from dataclasses import dataclass

NDR=bytes((0,0,0,0,1,0,0,0))
SETEXEC=0x40
CLOEXEC_DEFAULT=0x4000 # POSIX_SPAWN_CLOEXEC_DEFAULT
KILLED='killed by signal ' # a task's end by kill(2) from another task: its report's error, read back as that signal's wait status
_CURRENT_PROCESS=globals().get('_CURRENT_PROCESS') or contextvars.ContextVar('arm64_process',default=None)
_CURRENT_ARGV0=globals().get('_CURRENT_ARGV0') or contextvars.ContextVar('arm64_argv0',default=None)

def process_entrypoint(function):
    """Optional process injection without changing the runner's public signature."""
    @functools.wraps(function)
    def entry(*args,process_support=None,argv0=None,**options):
        process_token=_CURRENT_PROCESS.set(process_support);argv_token=_CURRENT_ARGV0.set(argv0)
        try:return function(*args,**options)
        finally:_CURRENT_ARGV0.reset(argv_token);_CURRENT_PROCESS.reset(process_token)
    entry.process_support_version=2
    return entry

def attach_current_process(kernel):
    process=_CURRENT_PROCESS.get()
    if process is not None:process.attach(kernel)

def current_process_support():
    return _CURRENT_PROCESS.get()

def current_argv0(default):
    value=_CURRENT_ARGV0.get()
    return default if value is None else value

@dataclass
class ExecRequest(ValueError):
    host_path:str
    guest_path:str
    argv:tuple
    env:dict
    special_ports:dict=None # posix_spawn port actions: which special port -> this task's name for it
    dataless_policy:object=None
    def __str__(self):return f'exec-in-place requested: {self.guest_path}'

_PARENT_IMAGE=[]
if os.environ.get('LUMENWING_FRESH_CODE')=='1':import arm64_live;arm64_live.STAMPS.update(arm64_live.stamps())
def keep_parent_shared():
    """In a forked child: what it inherited from its parent's image stays as it is, so its pages stay shared with the parent. Freeing or collecting it would
    write to nearly every page and make each child copy its parent (measured 2026-11-30: about 110 MB a child, 35 children at once from real launchd_sim)."""
    frame=sys._getframe();frames=[]
    while frame is not None:frames.append(frame);frame=frame.f_back
    _PARENT_IMAGE.append((frames,[dict(f.f_locals) for f in frames if f.f_code.co_name in ('run_image','_run_image')]))
    gc.freeze()
def child_environment(pid):
    """The host settings a forked child must not share with its parent. A child of real Xcode would otherwise poll the same input mailbox and take the user's clicks, write the same live and capture folders,
    and fork checkpoints of itself. It keeps its own live folder under the parent's, so its stops and reports can be read."""
    os.environ['LUMENWING_CHILD_TASK']='1'
    os.environ['LUMENWING_WRITABLE_ROOT_SHARED']='1' # One filesystem, as on a real system: what a helper records, its client must see. Only the first task of a run starts a fresh home.
    inbox=os.environ.get('LUMENWING_INPUT_DIR')
    live_parent=os.environ.get('LUMENWING_LIVE_DIR')
    # The run's watch-on sits beside its input folder, or beside its live folder when the run takes no input (a scouting run).
    watched=os.path.exists(os.path.join(os.path.dirname(inbox.rstrip('/')),'watch-on')) if inbox else bool(live_parent) and any(os.path.exists(os.path.join(folder,'watch-on')) for folder in (live_parent,os.path.dirname(live_parent.rstrip('/'))))  # a child's own live folder holds its watch-on
    for key in ('LUMENWING_INPUT_DIR','LUMENWING_CHECKPOINT','LUMENWING_CA_VIEW_DIR','LUMENWING_CA_CAPTURE_DIR','LUMENWING_PROGRESS','LUMENWING_NATIVE_CAPTURE_REQUEST'):os.environ.pop(key,None)
    if os.environ.get('LUMENWING_CHILD_PROGRESS')=='1':os.environ['LUMENWING_PROGRESS']='1'
    if os.environ.get('LUMENWING_SCOUT'):
        # Scouting: each task keeps its own list beside the run's, <file>.child-<pid>, so a child's gaps are not written over by its parent's.
        os.environ['LUMENWING_SCOUT']=os.environ['LUMENWING_SCOUT'].split('.child-')[0]+f'.child-{pid}'
    live=os.environ.get('LUMENWING_LIVE_DIR')
    if live:
        folder=os.path.join(live,f'child-{pid}');os.makedirs(folder,exist_ok=True);os.environ['LUMENWING_LIVE_DIR']=folder
        # Keep diagnostic requests scoped to each child when the log hooks are off, too.
        if watched or os.environ.get('LUMENWING_CHILD_WATCH'):os.environ['LUMENWING_CHILD_WATCH']=folder
        if watched:
            open(os.path.join(folder,'watch-on'),'w').close()
    else:os.environ.pop('LUMENWING_CHILD_WATCH',None)

class ProcessSupport:
    """One virtual process, retaining descriptors/PID across successful execs."""
    spawn_children=False;child_report=None;world=None;parent_link=None
    FILE_ACTIONS_HEADER=8;FILE_ACTION_SIZE=1040 # Measured from real libSystem: 3 actions are 3128 bytes; dup2 is kind 2, then source, then target. LUMENWING_DUMP_FILE_ACTIONS shows the bytes.
    WAIT_POLL_NS=20_000_000
    def __init__(self,spawn_children=False):
        self.kernel=None;self.files={};self.next_descriptor=3;self.signal_mask=0
        self.cloexec=set();self.transitions=[]
        self.io_policies={}
        self.spawn_children=spawn_children;self.children={};self.finished_children=[]
        self.file_extensions=None
        if os.environ.get('LUMENWING_FILE_EXTENSIONS')=='1':
            from arm64_file_extensions import FileExtensions
            self.file_extensions=FileExtensions()
    def inherit_file_view(self,kernel):
        """Exec changes the executable, not the filesystem visible to a task.

        Keep only app bundles already admitted by the runner. Fork naturally
        copies this tuple; service exec must not hide its client's bundle.
        No parent folder or arbitrary host path is admitted.
        """
        bundle=kernel.file_roots[1] if kernel.file_roots else None
        # LUMENWING_VIEW_BUNDLES (':'-separated): app bundles the run admits for every task, as a Mac shows /Applications/Xcode.app to any program.
        # Set by tools/cli/run_tool.py to the Xcode that DEVELOPER_DIR names; measured need 2026-12-06: real xcrun ("missing DEVELOPER_DIR path").
        bundles=getattr(self,'view_bundles',None)
        if bundles is None:bundles=tuple(os.path.realpath(b) for b in os.environ.get('LUMENWING_VIEW_BUNDLES','').split(':') if b)
        if bundle is not None and str(bundle) not in bundles:bundles=(*bundles,str(bundle))
        self.view_bundles=bundles;kernel.inherited_bundles=bundles
        kernel.view_allowed=None
    def attach(self,kernel):
        from unicorn import arm64_const as regs
        self.kernel=kernel
        kernel.process_file_view=self
        if not hasattr(self,'task_identity'):self.task_identity=kernel.guest_identity()
        kernel.task_identity=self.task_identity # exec replaces the image, not the task.
        if self.spawn_children:self.attach_world(kernel)
        from arm64_codesign import TaskPaths;kernel.other_task_paths=TaskPaths(getattr(self,'other_task_paths',{})) # falls back to the run's registry
        kernel.files=self.files;kernel.next_descriptor=self.next_descriptor;kernel.signal_mask=self.signal_mask
        kernel.io_policies=dict(self.io_policies)
        original=kernel.bsd_trap if 'bsd_trap' in vars(kernel) else (lambda number,pc,k=kernel:type(k).bsd_trap(k,number,pc))
        import arm64_sockets
        kernel.BSD_SYSCALLS=kernel.BSD_SYSCALLS|{59,244}|({7,400}|arm64_sockets.SOCKET_CALLS if self.spawn_children else set())
        from arm64_reg_batch import read_x
        def trap(number,pc):
            args=read_x(kernel.machine,8)  # X0..X7 in one batched read
            if self.spawn_children and number in (3,396) and isinstance(kernel.files.get(args[0]&0xffffffff,{}).get('handle'),self.host_pipe_end()):
                event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);kernel.record(event)
                self.pipe_read(args,pc,event)
            elif self.spawn_children and (number in arm64_sockets.SOCKET_CALLS or kernel.files.get(args[0]&0xffffffff,{}).get('socket') and number in (3,396,92,406,339)):
                event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);kernel.record(event)
                arm64_sockets.call(self,number,args,pc,event)
            elif self.spawn_children and number in (7,400):
                event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);kernel.record(event)
                self.wait_call(args,pc,event)
            elif number in (59,244) or number in (92,406) and args[1]&0xffffffff in (1,2):
                event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);kernel.record(event)
                try:value,error=self.bsd_call(number,args,event)
                except ExecRequest:
                    event['execInPlace']=True;raise
                event['returnValue']=error or value;kernel.bsd_finish(pc,error or value,bool(error))
            else:
                original(number,pc)
                if number in (5,398):
                    fd=kernel.machine.reg_read(regs.UC_ARM64_REG_X0)
                    if fd in kernel.files and args[1]&0x1000000:self.cloexec.add(fd)
                elif number in (6,399):self.cloexec.discard(args[0]&0xffffffff)
        kernel.bsd_trap=trap
    WAIT_READ_NS=10_000_000
    def pipe_read(self,args,pc,event):
        """read on a real host pipe: bytes, EOF, or park this guest thread until there are. Another thread, or another task, is what ends the wait; the run's budget ends a wait nobody ends."""
        k=self.kernel;entry=k.files[args[0]&0xffffffff];size=args[2];address=args[1]
        if entry.get('access')==1:return k.bsd_return(pc,event,0,9)
        if size>16*1024*1024:raise ValueError('File read exceeds buffer budget')
        if size and not k.writable_pointer(address,size):return k.bsd_return(pc,event,0,14)
        def attempt():
            try:data=entry['handle'].read(size)
            except BlockingIOError:return None
            if data:k.machine.mem_write(address,data)
            return len(data)
        got=attempt()
        if got is not None:return k.bsd_return(pc,event,got,0)
        if entry.get('nonblocking'):return k.bsd_return(pc,event,0,35) # EAGAIN: xnu pipe_read with FNONBLOCK and nothing to read.
        def poll(thread):
            got=attempt();now=guest_time.monotonic_ns()
            if got is not None:return k.wake(thread,got,False)
            if k.idle_budget_end is not None and now>k.idle_budget_end:raise ValueError('Run time budget ended while waiting on a pipe')
            thread.deadline=now+self.WAIT_READ_NS
        k.active_event=event
        k.block(pc,dict(on='pipe read',fd=args[0]&0xffffffff),guest_time.monotonic_ns()+self.WAIT_READ_NS,poll)
    def attach_world(self,kernel):
        from arm64_ipc import Right
        from arm64_task_link import TaskWorld
        carried=self.__dict__.pop('carried_world',None)
        self.world=TaskWorld(kernel);kernel.process_support=self
        if carried is not None:self.world.restore(carried) # exec in place: the links, the bootstrap port and the rights passed through to children
        # launchd starts a Mac app with /dev/null on 0. Real Foundation's standard input handle is -1 without it, and real NSTask then cannot build its file actions (measured). Only with child tasks on. 1 and 2 stay the captured streams.
        # LUMENWING_GUEST_STDIN_FD: a host pipe the first task reads as its standard input (tools/cli/run_tool.py --stdin-script, for a tool driven
        # over stdin such as sourcekit-lsp). Taken once, so tasks it starts get /dev/null as launchd gives them.
        stdin_fd=os.environ.pop('LUMENWING_GUEST_STDIN_FD',None)
        if 0 not in self.files and stdin_fd is not None:
            from arm64_mach import HostPipeEnd
            self.files[0]=dict(path='(pipe)',host=None,directory=False,position=0,handle=HostPipeEnd(os.dup(int(stdin_fd)),False),access=0,pipe=True)
        if 0 not in self.files:self.files[0]=dict(path='/dev/null',host=os.devnull,directory=False,position=0,handle=open(os.devnull,'rb'),access=0) # self.files: attach hands these to the kernel just after this.
        if self.parent_link is not None:
            # The bootstrap port is inherited, so a child's launchd is the same one as its parent's.
            sock,launchd,registered=self.parent_link;self.parent_link=None;link=self.world.add(sock,'parent')
            if launchd:kernel.special_ports[4]=link.bring(('mine',launchd,17)).name;kernel._copyout_right(Right(kernel.special_ports[4],17,17))
            names=[]
            for name in registered: # mach_ports_register's rights are inherited too.
                if not name:names.append(0);continue
                mine=link.bring(('mine',name,17)).name;kernel._copyout_right(Right(mine,17,17));names.append(mine)
            kernel.registered_ports=names
    @staticmethod
    def host_pipe_end():
        from arm64_mach import HostPipeEnd
        return HostPipeEnd
    def file_actions(self,size,pointer):
        """posix_spawn_file_actions_t as real libSystem builds it, read at the __posix_spawn boundary. Its layout is measured in tests/arm64-spawn-test.py. Kinds not measured stop by name."""
        k=self.kernel;raw=bytes(k.read(pointer,size))
        if os.environ.get('LUMENWING_DUMP_FILE_ACTIONS'):raise ValueError(f'file actions, {size} bytes: {raw[:200].hex()}')
        alloc,count=struct.unpack_from('<ii',raw)
        if count<0 or size<self.FILE_ACTIONS_HEADER+count*self.FILE_ACTION_SIZE:raise ValueError(f'posix_spawn file actions of {size} bytes for {count} actions differ from the measured layout')
        actions=[]
        for index in range(count):
            at=self.FILE_ACTIONS_HEADER+index*self.FILE_ACTION_SIZE
            kind,fd=struct.unpack_from('<ii',raw,at)
            if kind==0: # addopen, as real posix_spawn_file_actions_addopen (0x180553b38) writes it: fd +4, oflag +8, mode u16 +12, path +14 (1024 bytes).
                oflag,mode=struct.unpack_from('<iH',raw,at+8);actions.append(('open',fd,raw[at+14:at+1038].split(bytes(1))[0].decode(),oflag,mode))
            elif kind==1:actions.append(('close',fd))
            elif kind==2:actions.append(('dup2',fd,struct.unpack_from('<i',raw,at+8)[0]))
            elif kind==3:actions.append(('inherit',fd))
            elif kind==4: # PSFA_FILEPORT_DUP2 uses a Mach port name in the descriptor field.
                port_name, target = struct.unpack_from('<Ii', raw, at+4)
                actions.append(('fileport_dup2', port_name, target))
            elif kind==5: # PSFA_CHDIR, posix_spawn_file_actions_addchdir_np: path +8 (1024 bytes), the union after psfaa_filedes (xnu spawn_internal.h). First needed 2026-12-05: real xcodebuild.
                actions.append(('chdir',raw[at+8:at+1032].split(bytes(1))[0].decode()))
            else:raise ValueError(f'posix_spawn file action kind {kind} is not implemented')
        return actions
    def port_actions(self,size,pointer):
        """posix_spawn port actions, as real posix_spawnattr_setspecialport_np (0x180553b08) and posix_spawn (0x18054ef88) build them: {u32 alloc, u32 count},
        then 24 bytes each: {type, mask, port, behavior, flavor, which}. Type 0 is a special port; only the bootstrap port (4) means something here."""
        raw=bytes(self.kernel.read(pointer,size));count=struct.unpack_from('<i',raw,4)[0];ports={}
        if count<0 or size<8+count*24:raise ValueError(f'posix_spawn port actions of {size} bytes for {count} actions differ from the read layout')
        for index in range(count):
            kind,mask,port,behavior,flavor,which=struct.unpack_from('<6I',raw,8+24*index)
            if kind==1: # An exception port: exceptions are not delivered to ports here, so it is recorded and not kept.
                self.kernel.record(dict(kind='spawn',action='exception port not kept',mask=hex(mask),port=hex(port)));continue
            if kind==4:ports.setdefault('registered',[]).append(port);continue # posix_spawnattr_set_registered_ports_np
            if kind==3:continue # an importance watch port: importance is not modelled
            if kind!=0 or which!=4:raise ValueError(f'posix_spawn port action kind {kind}, special port {which}, is not implemented')
            ports[which]=port
        return ports
    def check_file_actions(self,actions):
        """The error real posix_spawn would return, in the parent, before any child exists. EBADF for a descriptor not open at that action."""
        k=self.kernel
        open_now=set(k.files)|{1,2} # The captured output streams are open without an entry here.
        unchanged=set(k.files)
        for action in actions:
            if action[0]=='close':
                if action[1] not in open_now:return 9
                open_now.discard(action[1])
                unchanged.discard(action[1])
            elif action[0]=='open':
                error=self.open_action(action,check=True)
                if error:return error
                open_now.add(action[1])
                unchanged.discard(action[1])
            elif action[0]=='dup2':
                if action[1] not in open_now:return 9
                open_now.add(action[2])
                if action[1]!=action[2]:unchanged.discard(action[2])
            elif action[0]=='fileport_dup2':
                port=k.ports.get(action[1],{})
                if port.get('kind')!='fileport' or not port.get('urefs'):return 22
                target=action[2]
                if not 0<=target<k.descriptor_limit():return 9
                if target in unchanged and k.files[target].get('guard'):return 1
                open_now.add(target)
                unchanged.discard(target)
            elif action[0]=='chdir':
                # xnu exec_handle_file_actions runs chdir_internal in the child; its error is posix_spawn's. Paths resolve as chdir(2)'s do.
                host=k.host_path(action[1])
                if host is None:return 2
                if not os.path.isdir(host):return 20
            elif action[1] not in open_now:return 9
        return 0
    def open_action(self,action,check=False):
        """An addopen file action: the descriptor entry, or with check only its errno."""
        k=self.kernel;_,fd,path,oflag,mode=action;host=k.host_path(path)
        if path in ('/dev/null','/dev/console'):
            if check:return 0
            return dict(path=path,host=os.devnull,directory=False,position=0,handle=open(os.devnull,'r+b',buffering=0),access=oflag&3)
        writing=oflag&3;target=k.writable_host(path) if writing else None
        if writing and target is None:return 30 if check else None
        if host is None and not oflag&0x200:return 2
        if not writing:
            if check:return 0
            entry=dict(path=path,host=host,directory=os.path.isdir(host),position=0,handle=None if os.path.isdir(host) else open(host,'rb'))
            directories=k.__dict__.get('directories')
            return directories.hold_entry(entry) if directories is not None else entry
        if check:return 0 if os.path.isdir(os.path.dirname(target)) else 2
        descriptor,error=k.open_writable(path,target,oflag,mode)
        if error:raise ValueError(f'posix_spawn open action of {path!r} failed in the child: {error}')
        return k.files.pop(descriptor)
    def apply_file_actions(self,actions,close_others):
        """In the forked child, in order, as xnu exec_handle_file_actions does. Descriptors sharing one open file share one entry, so a close leaves the others working."""
        k=self.kernel;files=k.files;keep=set()
        port_entries={id(k.ports[action[1]]['entry']) for action in actions if action[0]=='fileport_dup2'}
        def release(fd):
            entry=files.pop(fd,None);self.cloexec.discard(fd)
            if entry and id(entry) not in port_entries and entry['handle'] is not None and not any(other is entry for other in files.values()):entry['handle'].close()
        for action in actions:
            if action[0]=='close':release(action[1])
            elif action[0]=='open':
                entry=self.open_action(action);release(action[1]);files[action[1]]=entry;keep.add(action[1])
            elif action[0]=='dup2':
                source,target=action[1],action[2]
                if source!=target:
                    if source not in files:raise ValueError(f'posix_spawn dup2 of captured stream {source} to {target} is not implemented')
                    entry=files[source];release(target);files[target]=entry
                self.cloexec.discard(target);keep.add(target)
            elif action[0]=='fileport_dup2':
                _,port_name,target=action
                entry=k.ports[port_name]['entry']
                release(target)
                files[target]=entry
                keep.add(target)
            elif action[0]=='chdir': # As chdir(2) here (arm64_mach number 12): kept for the task; relative to the working directory so far.
                path=action[1];base=path if path.startswith('/') else os.path.join(k.working_directory,path)
                self.working_directory=os.path.normpath(base)
            else:
                self.cloexec.discard(action[1]);keep.add(action[1])
        if close_others: # POSIX_SPAWN_CLOEXEC_DEFAULT: only what the actions named survives. Captured streams 1 and 2 have no entry here and stay.
            for fd in [fd for fd in files if fd not in keep]:release(fd)
    def vector(self,pointer):
        if not pointer:return ()
        values=[];size=0
        for index in range(4096):
            address=struct.unpack('<Q',bytes(self.kernel.read(pointer+index*8,8)))[0]
            if not address:return tuple(values)
            value=self.kernel.c_string(address,limit=65536);size+=len(value.encode('utf8'))+1
            if size>262144:raise ValueError('exec argument/environment bytes exceed implementation budget')
            values.append(value)
        raise ValueError('exec vector exceeds implementation budget')
    def bsd_call(self,number,args,event):
        from unicorn import UcError
        k=self.kernel
        if number in (92,406):
            fd,command=args[0]&0xffffffff,args[1]&0xffffffff
            if fd not in k.files and fd not in (1,2):return 0,9
            entry=k.files.get(fd,{})
            if command==1:return (1 if fd in self.cloexec or entry.get('cloexec') else 0)|(2 if entry.get('clofork') or entry.get('confined') else 0),0
            if args[2]&~3:raise ValueError('F_SETFD flags other than FD_CLOEXEC|FD_CLOFORK are not implemented')
            if fd in (1,2) and args[2]&3:raise ValueError('FD_CLOEXEC on captured output streams is not implemented')
            if entry.get('guard') is not None and not (args[2]&1):return 0,1 # EPERM: kGUARD_EXC_NOCLOEXEC.
            if args[2]&1:self.cloexec.add(fd)
            else:self.cloexec.discard(fd)
            if fd in k.files:
                entry['cloexec']=bool(args[2]&1)
                entry['clofork']=bool((args[2]&2) or entry.get('confined') or ((entry.get('guard') or (0,0))[1]&1))
            return 0,0
        try:
            if number==244:
                _,path_pointer,descriptor,argv,envp=args[:5];flags=0;actions=[];child_signals=None;special_ports={};dataless_policy=None
                if descriptor:
                    # 27.2 __posix_spawn descriptor: nine LP64 size/pointer pairs.
                    fields=struct.unpack('<18Q',bytes(k.read(descriptor,144)))
                    size,attr=fields[:2]
                    # Index 6 and 7: the MAC-policy record real NSTask sets with posix_spawnattr_setmacpolicyinfo_np. This kernel has no MAC policies, and such a record only ever narrows what the child may do, so it is not read; the trace says so.
                    allowed=(2,3,4,5,6,7) if self.spawn_children else ()
                    extra=[index for index,value in enumerate(fields) if index>=2 and value and index not in allowed]
                    if extra:raise ValueError(f'posix_spawn file/port/credential actions are not implemented: descriptor fields {extra}')
                    if fields[6] or fields[7]:event.update(macPolicyRecordIgnored=True)
                    if fields[3]:actions=self.file_actions(fields[2],fields[3])
                    if fields[5]:special_ports=self.port_actions(fields[4],fields[5])
                    if size:
                        if not attr or size<2:return 0,22
                        if size>4096:raise ValueError('posix_spawn attribute block exceeds implementation budget')
                        attributes=bytes(k.read(attr,size));self.last_spawn_attributes=attributes
                        flags=struct.unpack_from('<H',attributes)[0]
                        event.update(attributeSize=size,spawnFlags=flags)
                        # Accept only the default 256-byte attribute record emitted
                        # by the tested 27.2 posix_spawnattr_init, apart from flags.
                        # A fingerprint guard prevents silently ignoring unflagged
                        # binary preferences, roles, QoS or future extension fields.
                        # This is a measured version boundary, not an XNU constant.
                        # +80: INFERENCE, the QoS clamp (it precedes the Darwin role read at +88 in xnu's struct; real xpcproxy_sim sets 1). There is no QoS scheduling here, so it is noted, not applied.
                        # With child tasks on, the signal fields real NSTask sets are read and blanked first: sigdefault at +4, sigmask at +8, by the values real posix_spawnattr_set* wrote (measured with hooks).
                        checked=bytearray(attributes)
                        if self.spawn_children and size==256:
                            child_signals=struct.unpack_from('<II',attributes,4);checked[4:12]=bytes(8);checked[200:216]=bytes(16);checked[36:40]=bytes(4);event.update(qosClamp=struct.unpack_from('<Q',attributes,80)[0]);checked[80:88]=bytes(8);checked[88:92]=bytes(4);checked[16:32]=bytes(16);checked[112:128]=bytes([255])*16;event.update(childSignalMask=hex(child_signals[1]))
                            options=struct.unpack_from('<I',attributes,128)[0]
                            if options==4:
                                # Native 27.2 setdataless_iopolicy_np stores the
                                # requested policy OR 4 at +152 and sets bit 4
                                # at +128. Its stores were verified in libSystem.
                                encoded=struct.unpack_from('<I',attributes,152)[0]
                                if encoded not in (4,5,6):return 0,22
                                dataless_policy=encoded&3
                                checked[128:132]=bytes(4);checked[152:156]=bytes(4)
                                event.update(datalessPolicy=dataless_policy)
                        if size!=256 or hashlib.sha256(bytes(checked[2:])).hexdigest()!='cd617177687efd270817e7aea1e0e5dc6be176002981f925b76b5b7f19669d67':
                            raise ValueError('posix_spawn nondefault or unrecognized attributes are not implemented: nonzero bytes '+repr([(i,b) for i,b in enumerate(checked) if b][:40]))
                if not flags&SETEXEC and not self.spawn_children:raise ValueError('posix_spawn child creation is not implemented; no child PID was synthesized')
                # 0x2 SETPGROUP, 0x4 SETSIGDEF, 0x8 SETSIGMASK, as real NSTask asks. No signals are delivered here, so SETSIGDEF changes nothing; the mask is kept and a new group is the child's own.
                # 0x200 NANO_ALLOCATOR only asks libmalloc, through apple[], for its nano zone: the allocator's own choice is kept instead, and noted.
                if flags&0x200:event.update(nanoAllocatorNotApplied=True)
                child_flags=CLOEXEC_DEFAULT|0x200|0x8|0x4|0x2
                if flags!=SETEXEC and (flags&~(child_flags|SETEXEC) or (flags and not self.spawn_children)):raise ValueError(f'posix_spawn attributes {flags:#x} are not implemented')
                if flags&SETEXEC and flags&0x2:raise ValueError('posix_spawn SETEXEC with a new group is not implemented')
            else:path_pointer,argv,envp=args[:3]
            path=k.c_string(path_pointer);event['path']=path
            host=k.host_path(path)
            if host is None:return 0,2
            if os.path.normpath(path)!=os.path.abspath(host):
                # Known limit, with child tasks on: argv[0] is the guest's, but this image's own executable path reads as the host path. Small tools do not look; a tool that does may stop or misbehave.
                if not self.spawn_children:raise ValueError('exec through a view alias needs guest executable-path plumbing; not implemented')
                event.update(hostPathForGuest=host)
            if not os.path.isfile(host) or not os.access(host,os.X_OK):return 0,13
            with open(host,'rb') as file:header=file.read(32)
            if len(header)!=32:return 0,8
            magic,cpu=struct.unpack_from('<II',header)
            universal=magic in (0xbebafeca,0xbfbafeca)
            if universal and not self.spawn_children:raise ValueError('exec of a universal Mach-O is not implemented')
            if not universal: # A universal child: the runner's own loader picks its arm64 slice, or stops by name.
                if magic!=0xfeedfacf:return 0,8
                if cpu!=0x100000c:return 0,86 # EBADARCH, not ENOEXEC (which spawnp retries with a shell).
                if struct.unpack_from('<I',header,12)[0]!=2:return 0,8
            values=self.vector(argv)
            if not values:raise ValueError('exec with empty argv is not implemented by the current stack builder')
            env={}
            for entry in self.vector(envp):
                key,separator,value=entry.partition('=')
                if not separator or not key or key in env:raise ValueError('exec environment without unique NAME=VALUE entries is not implemented')
                env[key]=value
        except UcError:return 0,14
        # Replacement is executed only after leaving emu_start and disposing the
        # previous address space. A successful SETEXEC must never return to libc.
        request=ExecRequest(host,path,values,env)
        if number==244:
            request.dataless_policy=dataless_policy
            if any(name and name not in k.ports for value in special_ports.values() for name in (value if isinstance(value,list) else [value])):return 0,22
            request.special_ports=special_ports
            if flags&SETEXEC:
                error=self.check_file_actions(actions)
                if error:return 0,error
                if flags&0x8 and child_signals:self.signal_mask=k.signal_mask=child_signals[1]
                if actions or flags&CLOEXEC_DEFAULT:self.apply_file_actions(actions,bool(flags&CLOEXEC_DEFAULT))
        if number==244 and not flags&SETEXEC:
            error=self.check_file_actions(actions)
            if error:return 0,error
            mask=child_signals[1] if flags&0x8 and child_signals else None
            return self.spawn_child(args[0],request,event,actions,bool(flags&CLOEXEC_DEFAULT),bool(flags&0x2),mask)
        directories=k.__dict__.get('directories')
        if directories is not None:directories.promote_for_exec()
        raise request
    def spawn_child(self,pid_pointer,request,event,actions=(),close_others=False,new_group=False,signal_mask=None):
        """xnu posix_spawn without SETEXEC. All the exec checks passed, so the failure paths above leave no child. The forked host process
        leaves through ExecRequest like any exec: it unwinds this kernel and builds the requested image, keeping the inherited descriptors."""
        k=self.kernel
        if pid_pointer and not k.writable_pointer(pid_pointer,4):return 0,14
        parent=k.guest_pid;group=k.guest_pgid
        launchd=(request.special_ports or {}).get(4) or k.special_ports.get(4)
        registered=(request.special_ports or {}).get('registered')
        if registered is None:registered=k.__dict__.get('registered_ports',())
        registered=[name if (k.ports.get(name) or {}).get('kind') in ('guest','service') else 0 for name in registered]
        reader,writer=os.pipe()
        try:
            ours,theirs=socket.socketpair()
            try:pid=os.fork()
            except OSError:
                ours.close();theirs.close();raise
        except OSError:
            os.close(reader);os.close(writer);raise
        if pid==0:
            child_environment(os.getpid())
            os.close(reader);ours.close()
            self.world.close_sockets();self.world=None;self.parent_link=(theirs,launchd,registered)
            for child in self.children.values():os.close(child['pipe'])
            if self.child_report is not None:os.close(self.child_report)
            self.children={};self.finished_children=[];self.child_report=writer
            self.task_identity=k.task_identity=(os.getpid(),parent,os.getpid() if new_group else group)
            if signal_mask is not None:self.signal_mask=k.signal_mask=signal_mask # commit_exec keeps the kernel's.
            directories=k.__dict__.get('directories')
            if directories is not None:directories.promote_for_exec()
            self.apply_file_actions(actions,close_others)
            self.other_task_paths={parent:k.main_path} # The parent's path, kept for the new image's kernel.
            if self.file_extensions is not None:self.file_extensions=self.file_extensions.fork()
            keep_parent_shared()
            # LUMENWING_NATIVE_TOOLS=1: an Xcode compiler runs as its native Linux build and this child exits through its report;
            # otherwise (or after a recorded fallback) the requested image is built here as usual.
            import arm64_native_tools;arm64_native_tools.run(self,request)
            raise request
        os.close(writer);os.set_blocking(reader,False);theirs.close()
        link=self.world.add(ours,f'child {pid}')
        for name in [launchd,*registered]:
            if not name:continue
            # What the child's inherited bootstrap (or registered) right is: one send, held there until it lets go.
            k._port(name);port=k.ports[name];port['transit_refs']=port.get('transit_refs',0)+1;port['send_transit']=port.get('send_transit',0)+1
            link.exported.setdefault(name,[0,0])[0]+=1
        from owned_child_cleanup import capture_owned_child
        self.children[pid]=dict(pipe=reader,data=b'',path=request.guest_path,host_identity=capture_owned_child(pid),request=request)
        for link_up in self.world.links:
            if link_up.label=='parent':link_up.send('forked',os.getpid())
        from arm64_codesign import TaskPaths;k.other_task_paths=getattr(k,'other_task_paths',None) or TaskPaths();k.other_task_paths[pid]=request.guest_path
        if pid_pointer:k.machine.mem_write(pid_pointer,struct.pack('<i',pid))
        event.update(childPid=pid,childPath=request.guest_path)
        return 0,0
    def child_exit_status(self,pid):
        """For EVFILT_PROC: False if this is not a child, None while it runs, else its wait status. The child stays unreaped, so a later wait4 still gets it."""
        child=self.children.get(pid)
        if child is None:
            # Any live task can be watched on a Mac, not only a child. One of this run's: whether it has ended is the host's to say, polled in poll_children.
            from arm64_codesign import executable_of
            if executable_of(pid) is None or self.task_ended(pid):return False
            self.__dict__.setdefault('watched_tasks',{})[pid]=None;return None
        self.read_child(child)
        return child.get('status')
    @staticmethod
    def host_start(pid):
        """The host's start time of a process (/proc/<pid>/stat field 22), which a reused pid does not share; None once it is gone."""
        try:
            with open(f'/proc/{pid}/stat') as stream:return int(stream.read().rsplit(')',1)[1].split()[19])
        except (OSError,IndexError,ValueError):return None
    @staticmethod
    def request_kill(target,signum,sender):
        """kill(target, SIGKILL) from another task of this run (bsd_trap 37). Each task is its own host process, which only the task itself can end
        cleanly (its ports are released and its parent reads its end), so the signal is left for it in the run's process registry and
        poll_kill_request ends it within about a second; Darwin's kill also returns before the target has ended. The target's host start
        time goes with the request, so a later process that reuses the pid never takes it for its own. False if the target has gone."""
        folder=os.environ.get('LUMENWING_PROC_REGISTRY');start=ProcessSupport.host_start(target)
        if not folder or start is None:return False
        temporary=os.path.join(folder,f'.{target}.kill.{os.getpid()}')
        with open(temporary,'w') as stream:json.dump(dict(signal=signum,sender=sender,start=start),stream)
        os.replace(temporary,os.path.join(folder,f'{target}.kill'));return True
    def poll_kill_request(self,pid):
        """A SIGKILL left for this task by request_kill: the task ends as a Mac process killed by that signal. At most once a second."""
        if self.child_report is None or time.monotonic()<self.__dict__.get('kill_poll_at',0):return
        self.kill_poll_at=time.monotonic()+1;folder=os.environ.get('LUMENWING_PROC_REGISTRY')
        if not folder:return
        path=os.path.join(folder,f'{pid}.kill')
        try:
            with open(path) as stream:request=json.load(stream)
        except (OSError,ValueError):return
        os.unlink(path)
        if request.get('start')!=self.host_start(os.getpid()):return # left for an earlier process with this pid
        self.report_and_exit(None,error=f"{KILLED}{request['signal']} from pid {request['sender']}")
    @staticmethod
    def task_ended(pid):
        try:
            with open(f'/proc/{pid}/stat') as stream:return stream.read().rsplit(')',1)[1].split()[0] in 'ZX'
        except OSError:return True
    def read_child(self,child):
        """Take what the child's report pipe holds. EOF means it has ended; its status comes from its report, and a child with none shows as signalled, which wait4 then stops on by name."""
        if child.get('eof'):return
        try:
            while True:
                chunk=os.read(child['pipe'],65536)
                if not chunk:
                    child['eof']=True
                    try:code=json.loads(child['data']).get('exitCode') if child['data'] else None
                    except ValueError:code=None
                    child['status']=((code if isinstance(code,int) else 0)&255)<<8 if code is not None else self.crash_status(child)
                    return
                child['data']+=chunk
        except BlockingIOError:pass
    def crash_status(self,child):
        """The wait status of a child that ended without an exit code. A guest trap (BRK, reported as CPU exception 7) is the SIGTRAP a Mac would send; anything else is this emulator's own stop, shown as SIGKILL."""
        try:error=json.loads(child['data']).get('error') if child['data'] else None
        except ValueError:error=None
        if error and error.startswith(KILLED):return int(error[len(KILLED):].split()[0])
        return 5 if error and 'Guest CPU exception 7' in error else 9
    def poll_children(self):
        kqueue=getattr(self.kernel,'kqueue',None)
        watched=self.__dict__.get('watched_tasks')
        if watched and kqueue is not None and guest_time.monotonic()>=self.__dict__.get('watch_tasks_at',0):
            self.watch_tasks_at=guest_time.monotonic()+.25
            for pid in list(watched):
                if self.task_ended(pid):del watched[pid];kqueue.child_exited(pid,0)
        for pid,child in list(self.children.items()):
            if child.get('eof'):continue
            self.read_child(child)
            if child.get('eof') and kqueue is not None:kqueue.child_exited(pid,child['status'])
        if self.__dict__.get('_boot_simulator_helpers') is not None:
            from arm64_simulator_helper_startup import poll
            poll(self)
    def reap(self,candidates,status):
        """A child that has finished: its PID, with its wait status written. A child that died without reporting, or that stopped, stops the parent by name: no status is made up."""
        for pid in candidates:
            child=self.children[pid]
            self.read_child(child)
            if not child.get('eof'):continue
            os.close(child['pipe']);del self.children[pid]
            _,host=os.waitpid(pid,0)
            report=json.loads(child['data']) if child['data'] else None
            if report and str(report.get('error')).startswith(KILLED): # killed by another task: a signalled end, as wait4 reports it on a Mac
                self.finished_children.append(dict(pid=pid,path=child['path'],exitCode=None,signal=child.get('status',9)))
                if status:self.kernel.machine.mem_write(status,struct.pack('<i',child.get('status',9)))
                return pid
            if (report is None or not os.WIFEXITED(host) or report.get('error')) and os.environ.get('LUMENWING_SIM_PROCESSES')=='1':
                # A launchd must outlive its jobs: the child's crash is its wait status, and its own report keeps the reason.
                self.finished_children.append(dict(pid=pid,path=child['path'],exitCode=None,error=str((report or {}).get('error'))[:300]))
                if status:self.kernel.machine.mem_write(status,struct.pack('<i',child.get('status',9)))
                return pid
            if report is None or not os.WIFEXITED(host):raise ValueError(f"Child {pid} ({child['path']}) ended without a result, host status {host:#x}")
            if report.get('error'):raise ValueError(f"Child {pid} ({child['path']}) stopped: {report['error']}")
            self.finished_children.append(dict(pid=pid,path=child['path'],exitCode=os.WEXITSTATUS(host),stdout=report.get('stdout',''),stderr=report.get('stderr','')))
            import arm64_native_tools;arm64_native_tools.after_child(self.kernel,child,os.WEXITSTATUS(host)) # LUMENWING_TOOL_CACHE: keep a fresh SDK stat cache
            if status:self.kernel.machine.mem_write(status,struct.pack('<i',os.WEXITSTATUS(host)<<8))
            return pid
        return None
    def wait_call(self,args,pc,event):
        """wait4 and wait4_nocancel: xnu kern_exit.c. Only the forms measured so far; the others stop by name."""
        k=self.kernel;pid=struct.unpack('<i',struct.pack('<I',args[0]&0xffffffff))[0];status=args[1];options=args[2]&0xffffffff
        if args[3]:
            if not k.writable_pointer(args[3],144):return k.bsd_return(pc,event,0,14)
            k.machine.mem_write(args[3],bytes(144));event['rusageNotKept']=True # struct rusage: usage is not kept here, so it reads as zero; named in the trace
        if options&~3:raise ValueError(f'wait4 options {options:#x} are not implemented')
        if pid==0 or pid<-1:raise ValueError(f'wait4 of a process group ({pid}) is not implemented')
        if status and not k.writable_pointer(status,4):return k.bsd_return(pc,event,0,14)
        candidates=[child for child in self.children if pid in (-1,child)]
        if not candidates:return k.bsd_return(pc,event,0,10) # ECHILD
        done=self.reap(candidates,status)
        if done or options&1:return k.bsd_return(pc,event,done or 0,0) # WNOHANG returns 0 while no child has finished.
        def poll(thread):
            done=self.reap(candidates,status);now=guest_time.monotonic_ns()
            if done:return k.wake(thread,done,False)
            budget=k.idle_budget_end
            if budget is not None and now>budget:raise ValueError(f'Run time budget ended while waiting for child {candidates}')
            thread.deadline=now+self.WAIT_POLL_NS
        k.active_event=event
        k.block(pc,dict(on='wait4',pid=pid),guest_time.monotonic_ns()+self.WAIT_POLL_NS,poll)
    def report_and_exit(self,exit_code,error=None,result=None):
        """The end of a forked child: its result goes to the parent, and the host process really exits with its exit code. It never returns to the caller of the parent's run."""
        result=result or {}
        if self.world is not None:self.world.terminate_receive_rights()
        for link in self.world.links if self.world is not None else ():link.flush(5) # messages already sent must arrive although this task ends
        data=json.dumps(dict(exitCode=exit_code,error=error,stdout=result.get('stdout',''),stderr=result.get('stderr',''))).encode()
        full=json.dumps(dict(exitCode=exit_code,error=error,stdout=result.get('stdout',''),stderr=result.get('stderr',''),pc=result.get('pc'),blockedContext=result.get('blockedContext'),
                             serviceLookups=result.get('serviceLookups'),missingFiles=(result.get('missingFiles') or [])[-30:],recent=(result.get('machTraps') or [])[-int(os.environ.get('LUMENWING_REPORT_EVENTS') or 120):],guestThreads=result.get('guestThreads'),guestThreadStacks=result.get('guestThreadStacks')),default=str).encode()
        # A child's end stays readable while its parent runs on, and after a parent's own stop has dropped its pipes: its live folder, and LUMENWING_CHILD_LOG for a run with no live folder.
        live=os.environ.get('LUMENWING_LIVE_DIR');log=os.environ.get('LUMENWING_CHILD_LOG')
        for path,mode,text in ((os.path.join(live,'child-report.json') if live else None,'wb',full),(log,'ab',full+b'\n')):
            if path:
                try:
                    with open(path,mode) as stream:stream.write(text)
                except OSError:pass
        try:
            while data:data=data[os.write(self.child_report,data):]
        except OSError:pass
        os._exit(exit_code if exit_code is not None else 127)
    def commit_exec(self,request):
        k=self.kernel;self.files=k.files;self.next_descriptor=k.next_descriptor;self.signal_mask=k.signal_mask
        self.io_policies=dict(k.__dict__.get('io_policies',{}))
        if request.dataless_policy is not None:
            self.io_policies[(0,3)]=request.dataless_policy or 1
        for fd in self.cloexec:
            entry=self.files.pop(fd,None)
            if entry and entry['handle'] is not None and not any(other is entry for other in self.files.values()):entry['handle'].close()
        self.cloexec.clear();self.transitions.append(dict(path=request.guest_path,argv=list(request.argv),pid=self.kernel.guest_pid))
        if request.special_ports and self.world is not None:
            if 4 in request.special_ports:k.special_ports[4]=request.special_ports[4]
            if 'registered' in request.special_ports:k.registered_ports=list(request.special_ports['registered'])
        if self.world is not None:
            for link in self.world.links:
                if link.label=='parent':link.send('execed',os.getpid())
        if self.world is not None:self.carried_world=self.world.carry();self.world=None
        retire=getattr(k.machine,'retire_for_exec',None)
        if retire is not None:retire()
        self.kernel=None
    def close(self):
        # Preserve the failing host operation before cleanup when allocation
        # failed before a guest report could be created. Do not alter the error.
        import sys
        error=sys.exc_info()[1];live=os.environ.get('LUMENWING_LIVE_DIR')
        if isinstance(error,OSError) and error.errno==12 and live:
            try:
                import traceback
                with open(os.path.join(live,'host-allocation-error.json'),'w') as stream:
                    json.dump(dict(pid=os.getpid(),at=time.time(),error=str(error),
                                   traceback=''.join(traceback.format_exception(type(error),error,error.__traceback__,chain=False))),stream)
            except Exception:pass
        cleanup_errors=[]
        try:
            from owned_child_cleanup import retire_children
            result=retire_children(self.__dict__.get('children',{}),self.read_child)
            self.host_child_cleanup=result
            if result['remaining'] or result['refused']:
                raise RuntimeError('Owned child cleanup incomplete: '+json.dumps(result))
        except BaseException as failure:cleanup_errors.append(failure)
        try:
            for entry in self.files.values():
                if entry['handle'] is not None:entry['handle'].close()
            self.files.clear()
        except BaseException as failure:cleanup_errors.append(failure)
        self.kernel=None
        for machine in reversed(self.__dict__.pop('_deferred_cpu_images',[])):
            try:machine.retire_for_exec()
            except BaseException as failure:cleanup_errors.append(failure)
        if cleanup_errors:
            if error is not None:
                for failure in cleanup_errors:error.add_note('Host cleanup also failed: '+repr(failure))
            else:
                for failure in cleanup_errors[1:]:cleanup_errors[0].add_note('Additional host cleanup failure: '+repr(failure))
                raise cleanup_errors[0]

    def serve_after_exit(self,seconds,result,*,replace_boot_timer=False,guest_environment=None):
        """Keep this host's bootstrap/IPC broker alive after a successful CLI exit.

        The guest tool has finished. Its services remain real child tasks, and
        only the host broker is polled; the exited guest CPU is never resumed.
        Opt-in and bounded, for a standalone simulator session without Xcode.
        """
        if not seconds or self.child_report is not None or not self.spawn_children or self.world is None:return
        if not 0<seconds<=86400:raise ValueError('Service host duration must be between 1 and 86400 seconds')
        started=guest_time.monotonic();deadline=started+seconds
        folder=os.environ.get('LUMENWING_LIVE_DIR')
        result['serviceHost']=dict(guestExited=True,guestExitCode=result.get('exitCode'),limitSeconds=seconds)
        import arm64_runner
        early=self.__dict__.get('_boot_simulator_helpers')
        helpers=early.manager if early is not None else None
        if helpers is None and folder and os.environ.get('LUMENWING_SIM_HELPERS'):
            from arm64_service_helpers import SimulatorHelpers
            helpers=SimulatorHelpers(folder,json.loads(os.environ['LUMENWING_SIM_HELPERS']),guest_environment)
        if replace_boot_timer:
            # Allow the poll loop to end normally before interrupting blocked
            # host work with the CLI's existing signal handler.
            signal.setitimer(signal.ITIMER_REAL, seconds+5)
        try:
            if folder:
                with open(os.path.join(folder,'guest-completed.json'),'w') as stream:json.dump(result['serviceHost'],stream)
            while self.world.links and guest_time.monotonic()<deadline:
                runner=arm64_runner.Runner.active
                request=getattr(runner,'stop_request',None)
                if request is not None:raise request
                if folder and os.path.exists(os.path.join(folder,'services-stop')):break
                self.world.poll()
                if helpers is not None:
                    if early is not None:
                        from arm64_simulator_helper_startup import poll
                        poll(self,after_exit=True,require_providers=result.get('exitCode')!=0)
                    else:helpers.poll(self)
                if folder and os.path.exists(os.path.join(folder,'state-dump-request')):
                    os.unlink(os.path.join(folder,'state-dump-request'))
                    import arm64_state_dump;arm64_state_dump.dump(self.kernel,folder)
                time.sleep(.005)
            result['serviceHost']['elapsedSeconds']=round(guest_time.monotonic()-started,3)
            self.poll_children()
            result['serviceHost']['children']=[dict(pid=p,waitStatus=c.get('status')) for p,c in self.children.items()]
        finally:
            if replace_boot_timer:
                signal.setitimer(signal.ITIMER_REAL, 0)

SIM_CACHE='System/Library/Caches/com.apple.dyld/dyld_sim_shared_cache_arm64'
SIM_PLATFORMS=frozenset((7,8,9,12)) # iOS, tvOS, watchOS, visionOS simulators (mach-o/loader.h PLATFORM_*)
_HOST_VIEW={}
def binary_platform(path):
    """LC_BUILD_VERSION's platform of a Mach-O's arm64 slice, or None."""
    from arm64_codesign import slice_offset
    with open(path,'rb') as stream:
        stream.seek(slice_offset(path));header=stream.read(32)
        if len(header)!=32 or struct.unpack_from('<I',header)[0]!=0xfeedfacf:return None
        count,size=struct.unpack_from('<II',header,16);commands=stream.read(size)
    at=0
    for _ in range(count):
        kind,length=struct.unpack_from('<II',commands,at)
        if kind==0x32:return struct.unpack_from('<I',commands,at+8)[0]
        at+=length
    return None
def simulator_options(options,env,path=None):
    """Opt-in (LUMENWING_SIM_PROCESSES=1): an image started with DYLD_ROOT_PATH is a simulator process. On a Mac, dyld then loads dyld_sim from that
    root, which loads the runtime's own shared cache. This emulator stands in for dyld, so it goes straight to that cache and makes the runtime root
    the only library root, so the runtime's libraries are found, not the Mac's. The root is a guest path, found under the current library roots.
    Read 2026-11-30: the iOS 27.2 runtime ships RuntimeRoot/sbin/launchd_sim, usr/lib/dyld_sim and a prebuilt arm64 dyld_sim_shared_cache_arm64."""
    if os.environ.get('LUMENWING_SIM_PROCESSES')!='1':return
    if path is not None:
        # The Mac's own cache and roots, kept from the first image: a simulator task can exec a Mac one, and the reverse (launchd_sim_trampoline, a
        # macOS binary in the runtime, spawns launchd_sim). As dyld does, the binary's own platform decides, not the variable alone.
        _HOST_VIEW.setdefault('shared_cache',options.get('shared_cache'));_HOST_VIEW.setdefault('library_root',options.get('library_root'))
        options.update(_HOST_VIEW);os.environ.pop('LUMENWING_SIM_ROOT',None)
        if binary_platform(path) not in SIM_PLATFORMS:return
        if not env or not env.get('DYLD_ROOT_PATH'):raise ValueError(f'Simulator binary {path} started without DYLD_ROOT_PATH')
    elif not env or not env.get('DYLD_ROOT_PATH'):return
    guest=env['DYLD_ROOT_PATH'].rstrip('/')
    roots=options.get('library_root') or []
    roots=[roots] if isinstance(roots,(str,os.PathLike)) else list(roots)
    host=next((os.path.join(str(root),guest.lstrip('/')) for root in roots if os.path.isdir(os.path.join(str(root),guest.lstrip('/')))),None)
    if host is None and os.path.isdir(guest):host=guest
    if host is None:raise ValueError(f'Simulator process: DYLD_ROOT_PATH {guest!r} is under no library root')
    cache=os.path.join(host,SIM_CACHE)
    if not os.path.isfile(cache):raise ValueError(f'Simulator process: no simulator shared cache at {cache!r}')
    os.environ.setdefault('LUMENWING_HOST_SHARED_CACHE',str(options.get('shared_cache'))) # the Mac's cache, for the libraries the simulator cache leaves out (sim_cache)
    options.update(shared_cache=cache,library_root=[host,*roots]) # libraries come from the runtime first; a simulator process sees the Mac's files too
    os.environ['LUMENWING_SIM_GUEST_ROOT']=guest
    os.environ['LUMENWING_SIM_ROOT']=host # for code that must tell a simulator process from a Mac one

def _exec_timing(phase,path,**fields):
    target=os.environ.get('LUMENWING_EXEC_TIMING')
    if target:
        row=dict(at=time.monotonic(),pid=os.getpid(),phase=phase,path=str(path),**fields)
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        try:os.write(fd,(json.dumps(row,default=str)+'\n').encode())
        finally:os.close(fd)

def run_exec_chain(run_one,path,process=None,max_execs=16,**options):
    """run_one(path, process_support=..., argv0=..., **options) is injected.

    Owner integration wraps run_image and adds two internal hooks. Only the cause
    ExecRequest is consumed; all other stops/errors propagate unchanged.
    """
    process=process or ProcessSupport(spawn_children=bool(os.environ.get('LUMENWING_SPAWN_CHILDREN')));history=[];stdout='';stderr=''
    try:
        while True:
            try:
                result=run_one(path,process_support=process,**options)
                result.update(execTransitions=list(process.transitions),processImages=history,
                              stdout=stdout+result.get('stdout',''),stderr=stderr+result.get('stderr',''))
                if process.child_report is not None:process.report_and_exit(result.get('exitCode',127),result=result)
                if process.__dict__.get('finished_children'):result['childProcesses']=list(process.finished_children)
                return result
            except ValueError as error:
                cause=error
                while cause is not None and type(cause).__name__!='ExecRequest':cause=cause.__cause__ # By name, as arm64_live does: a live reload makes a new class.
                if cause is None:
                    if process.child_report is not None:process.report_and_exit(None,error=str(error),result=getattr(error,'result',None))
                    raise
                if len(history)>=max_execs:raise ValueError('exec chain exceeds implementation budget') from error
                prior=getattr(error,'result',{})
                _exec_timing('exec_requested',path,next=cause.host_path,argv=list(cause.argv),
                    host_us=prior.get('hostMicroseconds'),emu_us=prior.get('emulatedMicroseconds'),
                    quiet_calls=prior.get('quietHostCalls'),syscalls=prior.get('systemCalls'))
                history.append(dict(path=str(path),status='replaced-by-exec',exitCode=None))
                stdout+=prior.get('stdout','');stderr+=prior.get('stderr','')
                _exec_timing('commit_begin',path)
                process.commit_exec(cause);path=cause.host_path
                _exec_timing('commit_done',path)
                if process.child_report is not None and not history[:-1]:stdout=stderr='' # A spawned child's first image: what is captured so far is its parent's, copied by fork.
                options.update(arguments=list(cause.argv[1:]),argv0=cause.argv[0],environment=cause.env)
                simulator_options(options,cause.env,cause.host_path)
                cause.__traceback__=None;cause.__context__=None;cause.__cause__=None
            # Release retired Unicorn/hook cycles before constructing another
            # address space. Do not retain an ExecRequest traceback to that space.
            _exec_timing('gc_begin',path)
            gc.collect()
            _exec_timing('gc_done',path)
            if os.environ.get('LUMENWING_FRESH_CODE')=='1':
                import arm64_live
                fresh=arm64_live.refresh()
                if fresh['changed'] and os.environ.get('LUMENWING_CHILD_WATCH'):
                    with open(os.path.join(os.environ['LUMENWING_CHILD_WATCH'],'fresh-code.json'),'w') as stream:json.dump(fresh,stream)
    finally:process.close()

class NotifyService:
    """An in-memory notifyd polling namespace; no dispatch/signal delivery claims.

    Fresh names start at generation1, new clients last-seen0. Posting coalesces;
    set_state changes state without posting. Tokens belong to a client PID.
    This object can be shared by multiple future ProcessSupport instances.
    """
    SERVICE='com.apple.system.notification_center'
    def __init__(self,pid=None):
        self.pid=os.getpid() if pid is None else pid
        self.names={};self.tokens={};self.next_id=1;self.events=[]
    def register(self,pid,token,name):
        if (pid,token) in self.tokens:raise ValueError('duplicate notify client token')
        if not name:return 1,0
        if name not in self.names:
            self.names[name]=dict(id=self.next_id,generation=1,state=0);self.next_id+=1
        self.tokens[pid,token]=dict(name=name,last=0)
        return 0,self.names[name]['id']
    def check(self,pid,token):
        item=self.tokens.get((pid,token))
        if item is None:return 2,0
        generation=self.names[item['name']]['generation'];changed=int(generation!=item['last']);item['last']=generation
        return 0,changed
    def post(self,name):
        item=self.names.get(name)
        if item is not None:item['generation']=(item['generation']+1)&0xffffffff
        return 0,item['id'] if item else 0xffffffffffffffff
    def cancel(self,pid,token):
        item=self.tokens.pop((pid,token),None)
        if item is None:return 2
        name=item['name']
        if not any(t['name']==name for t in self.tokens.values()):del self.names[name]
        return 0
    def _by_id(self,nid):return next((item for item in self.names.values() if item['id']==nid),None)
    def _by_token(self,pid,token):
        token=self.tokens.get((pid,token));return self.names.get(token['name']) if token else None
    @staticmethod
    def _name(body):
        # MIG c_string variable field: NDR, offset, count, bytes padded to4.
        if len(body)<16 or body[:8]!=NDR:raise ValueError('Malformed notify name request')
        offset,count=struct.unpack_from('<II',body,8)
        if offset or not 1<=count<=512 or len(body)<16+count or body[15+count]!=0:raise ValueError('Malformed notify name bounds')
        raw=body[16:16+count-1]
        if b'\0' in raw:raise ValueError('Malformed embedded NUL in notify name')
        return raw.decode('utf8'),(16+count+3)&~3
    def rpc(self,pid,message,body):
        # IPC_VERSION3 uses base1000; older-base choice has identical routine offsets.
        number=message-(78945000 if message>=78945000 else 1000)
        self.events.append(dict(pid=pid,message=message,bytes=len(body)))
        if len(self.events)>4096:del self.events[:2048]
        def fixed(size):
            if len(body)!=size or size and body[:8]!=NDR:raise ValueError(f'Malformed notify RPC {message}')
        if number==23: # checkin
            fixed(0);return NDR+struct.pack('<iIII',0,3,self.pid,0)
        if number in (11,12): # register_plain_2 / register_check_2
            name,end=self._name(body)
            if len(body)!=end+4:raise ValueError('Malformed notify registration')
            token=struct.unpack_from('<i',body,end)[0];status,nid=self.register(pid,token,name)
            if number==11:return None # simpleroutine
            return NDR+struct.pack('<iiiQi',0,-1,-1,nid,status) # no shared memory: real library uses plain polling
        if number==2:
            fixed(12);status,changed=self.check(pid,struct.unpack_from('<i',body,8)[0])
            return NDR+struct.pack('<iii',0,changed,status)
        if number in (8,10):
            name,end=self._name(body)
            if len(body)!=end+4:raise ValueError('Malformed notify post request')
            claim=struct.unpack_from('<i',body,end)[0]
            if claim:raise ValueError('notify claim_root_access is not implemented')
            status,nid=self.post(name)
            return NDR+struct.pack('<iQi',0,nid,status) if number==8 else None
        if number==9:
            fixed(20);nid,claim=struct.unpack_from('<Qi',body,8)
            if claim:raise ValueError('notify claim_root_access is not implemented')
            item=self._by_id(nid)
            if item:item['generation']=(item['generation']+1)&0xffffffff
            return None
        if number==16:
            fixed(12);self.cancel(pid,struct.unpack_from('<i',body,8)[0]);return None
        if number in (3,17,18):
            fixed(16 if number==17 else 12)
            item=self._by_id(struct.unpack_from('<Q',body,8)[0]) if number==17 else self._by_token(pid,struct.unpack_from('<i',body,8)[0])
            status=0 if item else (1 if number==17 else 2);state=item['state'] if item else 0
            if number==18:return NDR+struct.pack('<iQQi',0,state,item['id'] if item else 0,status)
            return NDR+struct.pack('<iQi',0,state,status)
        if number in (19,20):
            fixed(28 if number==19 else 24)
            if number==19:nid,state,claim=struct.unpack_from('<QQi',body,8);item=self._by_id(nid)
            else:token,state,claim=struct.unpack_from('<iQi',body,8);item=self._by_token(pid,token)
            if claim:raise ValueError('notify claim_root_access is not implemented')
            if item:item['state']=state
            if number==19:return None
            return NDR+struct.pack('<iQi',0,item['id'] if item else 0,0 if item else 2)
        raise ValueError(f'notify RPC {message} is not implemented; asynchronous delivery needs guest scheduling')
    def attach(self,kernel):
        """Return service port for a bootstrap provider to publish. No fake launchd."""
        port=kernel.new_port('notifyd');original=kernel.mach_msg2
        original_trap=kernel.trap
        def trap(number,pc):
            if number!=-50:return original_trap(number,pc)
            # xnu kern/ipc_tt.c thread_get_special_reply_port allocates a receive
            # right for the current thread's synchronous RPCs. Scheduling/QoS
            # linkage is vacuous here; this module serves one running thread.
            from unicorn import arm64_const as regs
            reply=kernel.new_port('guest',receive=True,send=True,specialReply=True)
            kernel.record(dict(kind='mach',number=-50,pc=hex(pc),returnValue=reply))
            kernel.machine.reg_write(regs.UC_ARM64_REG_X0,reply);kernel.machine.reg_write(regs.UC_ARM64_REG_PC,pc+4)
        kernel.trap=trap
        def mach_msg2(args,event):
            data,options,bits_size,names,voucher_id,descriptors_name,sizes,timeout=args
            if names&0xffffffff!=port:return original(args,event)
            bits=bits_size&0xffffffff;send_size=bits_size>>32;local=names>>32;message=voucher_id>>32
            if not options&1 or bits&0x80000000 or not 24<=send_size<=4096:raise ValueError('Unsupported notify message envelope')
            body=bytes(kernel.read(data+24,send_size-24));reply=self.rpc(kernel.guest_pid,message,body)
            event.update(message=message,destination=hex(port),options=hex(options),service=self.SERVICE)
            if reply is None:
                if options&2:raise ValueError('notify simpleroutine unexpectedly requests a reply')
                return 0
            if options&3!=3 or local!=descriptors_name>>32 or local not in kernel.ports or bits&0xff00!=0x1500:raise ValueError('Unsupported notify RPC reply envelope')
            size=24+len(reply)
            if sizes&0xffffffff<size+8:raise ValueError('Notify RPC receive buffer too small')
            kernel.machine.mem_write(data,struct.pack('<IIIIiI',0x1200,size,0,local,0,message+100)+reply+struct.pack('<II',0,8))
            return 0
        kernel.mach_msg2=mach_msg2
        return port

def main():
    """Opt-in launcher: python arm64_process.py <arm64-experiment arguments>."""
    import importlib.util,pathlib,sys
    path=pathlib.Path(__import__('os').environ.get('LUMENWING_SOURCE_DIR') or pathlib.Path(__file__).parent)/'arm64-experiment.py'
    spec=importlib.util.spec_from_file_location('process_experiment_cli',path)
    runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
    if not getattr(runtime.run_image,'process_support_version',0):raise SystemExit('Process integration hooks are not installed')
    execute=runtime.run_image
    runtime.run_image=lambda path,**options:run_exec_chain(execute,path,**options)
    return runtime.main()

_live_proc=_CURRENT_PROCESS.get()
if _live_proc is not None and getattr(_live_proc,'kernel',None) is not None:
    _k=_live_proc.kernel
    for _cell in getattr(vars(_k).get('bsd_trap'),'__closure__',None) or ():
        try:_val=_cell.cell_contents
        except ValueError:continue
        if getattr(_val,'__self__',None) is _k and getattr(getattr(_val,'__func__',None),'__name__',None)=='bsd_trap':
            _cell.cell_contents=lambda n,p,k=_k:type(k).bsd_trap(k,n,p)

if __name__=='__main__':
    import sys
    # This file as a script is __main__, and arm64-experiment and arm64_service_launch import a second copy, with its own ExecRequest. Measured, r77: a service launched by launchd raised the imported class, the chain in __main__ did not know it, and the child ended at once. So the imported copy runs all of it.
    sys.path.insert(0,__import__('os').environ.get('LUMENWING_SOURCE_DIR') or __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
    import arm64_process
    sys.exit(arm64_process.main())
