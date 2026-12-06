"""Opt-in native compilers for Xcode builds (LUMENWING_NATIVE_TOOLS=1).

When a guest task spawns one of Xcode's compiler executables, the forked child runs a native Linux build of the same open-source
tool instead of emulating Apple's arm64 binary. Measured 2026-12-06 (tools/cli/native-swift-check.sh): the open-source Swift 6.4.2
for Linux (same version as Xcode 27.2's swiftlang-6.4.2.1.9) compiles for arm64-apple-macos with Xcode's SDK in 1.7 s where Apple's
swift-frontend under emulation takes ~30 s, and its output links and runs.

Paths: the native tool (only it, never this emulator) runs in a private mount namespace in which the guest's own paths name the same files the guest sees, so no
argument, response file or output path is rewritten. Xcode and its SDK already sit at their host paths in the guest view; the
guest's writable folders (/var/root, /private/var/root, /tmp, /private/tmp, /var/folders, /private/var/folders) are bound from the
run's writable root. Descriptors 0-2 are the guest's: a real host pipe or file is handed over as is; a captured stream (no entry)
is collected and reported like an emulated child's output. The exit status goes to the parent through the child report, as for any
child task.

Use with SWIFT_ENABLE_EXPLICIT_MODULES=NO (measured 2026-12-06): with explicit modules, Apple's in-process scanner writes Apple clang
settings (CPU feature list, clang ABI-compat version, ...) into the PCM jobs only, so PCMs the native clang builds never match the
compile jobs. Implicit modules let the native frontend build and cache them itself, consistently. Hello then builds with every
Swift job native (0.4-0.75 s each).

Kept out on purpose: Apple-only frontend options. If the native tool rejects an argument ("unknown argument"), the child falls back
to Apple's binary under emulation (LUMENWING_NATIVE_TOOLS_FALLBACK=0 turns that off), and the fallback is recorded.

Environment:
  LUMENWING_NATIVE_TOOLS=1            turn it on (default off)
  LUMENWING_NATIVE_SWIFT=<dir>        native Swift toolchain root (default /root/macrun-tools/swift-6.4.2)
  LUMENWING_NATIVE_TOOLS_LOG=<file>   one JSON line per routed spawn (tool, seconds, exit code, fallback)
"""
import ctypes,json,os,subprocess,time

TOOLCHAIN_SUFFIX='/Toolchains/XcodeDefault.xctoolchain/usr/bin/'
# Apple executable name -> native executable name in the native toolchain's usr/bin.
TOOLS={'swift-frontend':'swift-frontend'}
GUEST_BINDS=(('/var/root','private/var/root'),('/private/var/root','private/var/root'),('/tmp','private/tmp'),('/private/tmp','private/tmp'),
             ('/var/folders','private/var/folders'),('/private/var/folders','private/var/folders'))
MS_REC,MS_PRIVATE,MS_BIND=0x4000,0x40000,0x1000

def enabled():return os.environ.get('LUMENWING_NATIVE_TOOLS')=='1'

# --- SDK stat cache reuse (LUMENWING_TOOL_CACHE=1) -------------------------------------------------------------------------------
# xcodebuild runs `clang-stat-cache <SDK> -o <DerivedData>/SDKStatCaches.noindex/<name>.sdkstatcache` (15 MB for the 27.2 macOS SDK):
# 49 s emulated in a Hello build, every build with fresh DerivedData. Measured 2026-12-06: with the output already present the tool
# itself only prints "Failed to create FS event stream. Considering the cache up-to-date." (no FSEvents here) and leaves it
# byte-identical, after 16.6 s of start-up. So: an existing output -> exit 0 at once (the tool's own verdict); a missing one -> a stored
# copy for this exact SDK (keyed by its path, mtime and SDKSettings) is copied in; none stored -> Apple's tool runs and its result is
# stored when it exits 0 (after_child, in the parent).
def tool_cache_enabled():return os.environ.get('LUMENWING_TOOL_CACHE')=='1'

def tool_cache_dir():
    return os.environ.get('LUMENWING_TOOL_CACHE_DIR') or os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'),'lumenwing','tool-cache')

def stat_cache_job(kernel,request):
    """(host SDK, guest output, host output, store path) for a clang-stat-cache spawn of the form xcodebuild uses, else None."""
    if not request.host_path.endswith(TOOLCHAIN_SUFFIX+'clang-stat-cache'):return None
    args=list(request.argv[1:])
    if '-o' in args:
        i=args.index('-o')
        if i+1>=len(args):return None
        output=args[i+1];rest=args[:i]+args[i+2:]
    else:output,rest=(args[1],args[:1]) if len(args)==2 else (None,args)
    if output is None or len(rest)!=1 or rest[0].startswith('-'):return None
    sdk=kernel.host_path(rest[0]);host_output=kernel.writable_host(output)
    if sdk is None or host_output is None or not os.path.isdir(sdk):return None
    import hashlib
    identity=[os.path.realpath(sdk),os.stat(sdk).st_mtime_ns]
    for name in ('SDKSettings.json','SDKSettings.plist'):
        try:info=os.stat(os.path.join(sdk,name));identity+=[name,info.st_size,info.st_mtime_ns]
        except OSError:pass
    key=hashlib.sha256(repr(identity).encode()).hexdigest()[:32]
    return sdk,output,host_output,os.path.join(tool_cache_dir(),'sdkstatcache-'+key)

def reuse_stat_cache(process,request):
    """In a forked spawn child: answer a clang-stat-cache run from what is already there; False when Apple's tool must run."""
    job=stat_cache_job(process.kernel,request)
    if job is None:return False
    _,_,host_output,store=job
    if not os.path.isfile(host_output):
        if not os.path.isfile(store):return False
        import shutil
        os.makedirs(os.path.dirname(host_output),exist_ok=True)
        shutil.copyfile(store,host_output+'.lumenwing-tmp');os.replace(host_output+'.lumenwing-tmp',host_output)
    log=os.environ.get('LUMENWING_NATIVE_TOOLS_LOG')
    if log:
        try:
            with open(log,'a') as stream:stream.write(json.dumps(dict(tool='clang-stat-cache',reused=True,output=job[1]))+'\n')
        except OSError:pass
    process.report_and_exit(0)

def after_child(kernel,child,status):
    """In the parent, when a child has been reaped: store a fresh SDK stat cache Apple's tool just wrote (exit status 0)."""
    if not tool_cache_enabled() or status!=0 or not child.get('request'):return
    try:
        job=stat_cache_job(kernel,child['request'])
        if job is None or os.path.isfile(job[3]) or not os.path.isfile(job[2]):return
        import shutil
        os.makedirs(os.path.dirname(job[3]),exist_ok=True)
        shutil.copyfile(job[2],job[3]+f'.{os.getpid()}');os.replace(job[3]+f'.{os.getpid()}',job[3])
    except OSError:pass # a cache that cannot be written only means the next build scans again

def native_for(host_path):
    """The native executable standing in for this Apple tool, or None."""
    if TOOLCHAIN_SUFFIX not in host_path:return None
    name=TOOLS.get(os.path.basename(host_path))
    if name is None:return None
    native=os.path.join(os.environ.get('LUMENWING_NATIVE_SWIFT') or '/root/macrun-tools/swift-6.4.2','usr','bin',name)
    return native if os.access(native,os.X_OK) else None

# Options only Apple's build of the tools knows, measured 2026-12-06 in a real Hello xcodebuild: the open-source swift-frontend 6.4.2
# rejects them ("unknown argument"). -clang-vendor-feature=+... toggles Apple clang behaviour inside the Clang importer (arrives
# wrapped in -Xcc/-Xclang); -stack-check asks Apple's frontend for stack probes. Dropped, with their -Xcc/-Xclang wrappers.
# Second round, same build: Apple clang's -ivfsstatcache <file> (Xcode's SDK stat cache; takes a value, which must go too or clang
# reads the cache file as a source), -fstack-check, -fno-odr-hash-protocols.
APPLE_ONLY_PREFIXES=('-clang-vendor-feature',)
APPLE_ONLY=frozenset(('-stack-check','-fstack-check','-fno-odr-hash-protocols'))
APPLE_ONLY_WITH_VALUE=frozenset(('-ivfsstatcache',))
WRAPPERS=('-Xcc','-Xclang')

def strip_apple_only(args):
    out=[];skip_value=False
    for arg in args:
        if skip_value:
            if arg in WRAPPERS:continue # the wrapper of the dropped option's value
            skip_value=False;continue    # the value itself
        if arg in APPLE_ONLY or arg in APPLE_ONLY_WITH_VALUE or arg.startswith(APPLE_ONLY_PREFIXES):
            while out and out[-1] in WRAPPERS:out.pop() # the wrappers only carried this option
            skip_value=arg in APPLE_ONLY_WITH_VALUE
            continue
        out.append(arg)
    return out

def strip_scanned_cpu(args):
    """Explicit-module PCM jobs carry Apple clang's CPU/feature list from Apple's in-process scanner (-Xcc -target-cpu -Xcc apple-m1,
    -Xcc -target-feature -Xcc +v8.5a ...); the compile jobs that load those PCMs carry none and take the native clang's defaults
    (+v8.4a ...). Clang compares the two lists as text, so a PCM built with Apple's list fails to load ("configuration mismatch",
    measured 2026-12-06). Dropping the list lets one native clang pick the same defaults in every job."""
    out=[];i=0
    while i<len(args):
        if args[i]=='-Xcc' and i+3<len(args) and args[i+1] in ('-target-cpu','-target-feature') and args[i+2]=='-Xcc':i+=4;continue
        out.append(args[i]);i+=1
    return out

def arguments(host_path,argv):
    """argv for the native tool: Apple-only options dropped, the scanner's CPU list dropped from PCM jobs, and Apple's own
    resource directory (its SwiftShims and macOS modules), as Apple's frontend would find next to itself."""
    args=strip_apple_only(argv[1:])
    if '-emit-pcm' in args:args=strip_scanned_cpu(args)
    if os.path.basename(host_path)=='swift-frontend' and '-resource-dir' not in args:
        args+=['-resource-dir',host_path.split(TOOLCHAIN_SUFFIX)[0]+'/Toolchains/XcodeDefault.xctoolchain/usr/lib/swift']
    return args

def guest_view():
    """Make this (forked child) process's mount namespace show the guest's writable folders at their guest paths."""
    root=os.environ.get('LUMENWING_WRITABLE_ROOT')
    if not root:raise ValueError('native tools need LUMENWING_WRITABLE_ROOT (the guest view of /var/root, /tmp)')
    libc=ctypes.CDLL('libc.so.6',use_errno=True)
    def mount(source,target,flags):
        if libc.mount(source.encode() if source else None,target.encode(),None,flags,None)!=0:
            error=ctypes.get_errno();raise OSError(error,f'mount {source} -> {target}: {os.strerror(error)}')
    os.unshare(os.CLONE_NEWNS)
    mount(None,'/',MS_REC|MS_PRIVATE) # nothing done here reaches the host's namespace
    for guest,relative in GUEST_BINDS:
        source=os.path.join(root,relative)
        if not os.path.isdir(source):continue
        os.makedirs(guest,exist_ok=True) # empty mount points; the binds themselves vanish with this process
        mount(source,guest,MS_BIND|MS_REC)

def stdio(kernel):
    """(Popen target per guest 0-2, {fd: where collected output goes}). Real pipes/files are passed as is, set blocking as a native
    writer expects. Output 1/2 without a host descriptor is collected: into the entry's own handle when it has one (an in-memory
    stream), else into the child report (a captured stream, which has no entry). Input without a host descriptor reads as empty."""
    targets=[];collected={}
    for fd in (0,1,2):
        entry=kernel.files.get(fd);handle=entry.get('handle') if entry else None
        try:host=handle.fileno() if handle is not None else None
        except (AttributeError,OSError,ValueError):host=None
        if host is not None:
            os.set_blocking(host,True);targets.append(host)
        elif fd==0:targets.append(subprocess.DEVNULL)
        else:
            targets.append(subprocess.PIPE);collected[fd]=handle if handle is not None and hasattr(handle,'write') else 'report'
    return targets,collected

def run(process,request):
    """In a forked spawn child: run the native tool for request and exit through the child report. Returns False (and changes
    nothing) when this spawn is not routed; returns False after a recorded fallback, so the caller execs Apple's binary."""
    if tool_cache_enabled():reuse_stat_cache(process,request) # exits this child when the stat cache can be reused
    if not enabled():return False
    native=native_for(request.host_path)
    if native is None:return False
    kernel=process.kernel;started=time.monotonic()
    targets,collected=stdio(kernel)
    cwd=getattr(process,'working_directory','') or kernel.working_directory or '/'
    env=dict(request.env);env.setdefault('TMPDIR','/tmp/');env['PATH']=os.path.dirname(native)+':/usr/bin:/bin'
    stderr_target=targets[2]
    # The namespace is made in the tool's own process (preexec_fn), so this emulator keeps the host's /tmp and a fallback runs as usual.
    # cwd is applied after preexec_fn, inside the guest view, so a guest working folder such as /var/root/dev/Hello resolves.
    child=subprocess.Popen([native,*arguments(request.host_path,request.argv)],stdin=targets[0],stdout=targets[1],stderr=subprocess.PIPE,
                           cwd=None,env=env,preexec_fn=lambda:(guest_view(),os.chdir(cwd if os.path.isdir(cwd) else '/')))
    out,err=child.communicate()
    seconds=round(time.monotonic()-started,3)
    fallback=child.returncode!=0 and b'unknown argument' in (err or b'') and os.environ.get('LUMENWING_NATIVE_TOOLS_FALLBACK','1')=='1'
    log=os.environ.get('LUMENWING_NATIVE_TOOLS_LOG')
    if log:
        try:
            with open(log,'a') as stream:stream.write(json.dumps(dict(tool=os.path.basename(request.host_path),native=native,seconds=seconds,
                exitCode=child.returncode,fallback=fallback,stderr=(err or b'')[-4000:].decode('utf8','replace') if child.returncode else '',
                argv=list(request.argv[1:])))+'\n')
        except OSError:pass
    if fallback:return False # Apple's binary runs instead; nothing was written to the guest's streams yet
    result={}
    if err and isinstance(stderr_target,int) and stderr_target>=0: # stderr was always piped here, to check for a fallback
        view=memoryview(err)
        while view:view=view[os.write(stderr_target,view):]
    for fd,data in ((1,out),(2,err)):
        where=collected.get(fd)
        if not data or where is None:continue
        if where=='report':result['stdout' if fd==1 else 'stderr']=data.decode('utf8','replace')
        else:where.write(data)
    process.report_and_exit(child.returncode,result=result)
