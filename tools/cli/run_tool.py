#!/usr/bin/env python3
"""Run one macOS command-line tool (clang, swift-frontend, ld, xcodebuild...) under Lumenwing.

Usage (WSL, root): run_tool.py [--cores 1] [--seconds 600] [--home DIR] [--cwd DIR] -- /path/to/tool args...

Each run gets its own folder in --run-directory (launch.log = the tool's output, trace.json) and,
unless --home is given, a fresh empty writable root. Runs in its own cgroup capped at --cores CPUs,
so it can sit beside a simulator boot. Exit status = the tool's.
"""
import argparse,json,os,pathlib,shlex,subprocess,sys,tempfile,uuid

ROOT=pathlib.Path(__file__).resolve().parents[2]
DEVELOPER='/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer'

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--assets',type=pathlib.Path,default=pathlib.Path('/root/macrun-tools'))
    p.add_argument('--runtime',type=pathlib.Path,default=pathlib.Path('/root/macrun-tools/first-launch-27.2-lean'))
    p.add_argument('--backend-directory',type=pathlib.Path)
    p.add_argument('--extra-library-root',type=pathlib.Path,action='append',default=[],
                   help='Additional guest files used only if absent from the runtime')
    p.add_argument('--home',type=pathlib.Path)
    p.add_argument('--cwd',help='guest working directory')
    p.add_argument('--env',action='append',default=[],help='extra guest NAME=value')
    p.add_argument('--cores',type=float,default=1)
    p.add_argument('--memory-gb',type=float,default=4)
    p.add_argument('--seconds',type=int,default=600)
    p.add_argument('--live-repair',action='store_true',
                   help='Keep retryable stops available for arm64_live until the wall timeout')
    p.add_argument('--run-directory',type=pathlib.Path,default=pathlib.Path('/root/macrun-prof/cli'))
    p.add_argument('--sim-metal',help='JSON of the simulator Metal device (LUMENWING_SIM_METAL, as start_lumenwing_pp.py sets it); the tool must be named as a Metal host task')
    p.add_argument('--launch-services',default='',help='comma-separated XPC service names that may be launched as real child tasks (LUMENWING_LAUNCH_SERVICES), e.g. the tool own embedded service')
    p.add_argument('--runtime-daemons',help='guest RuntimeRoot used for an explicitly admitted daemon missing from the macOS view; same fallback as the live launcher')
    p.add_argument('--stdin-script',type=pathlib.Path,help='JSON list of {"send": text} and {"wait": seconds} steps written, in order, to the tool standard input through a pipe; it is closed after the last step')
    p.add_argument('tool');p.add_argument('arguments',nargs=argparse.REMAINDER)
    a=p.parse_args()
    if a.arguments[:1]==['--']:a.arguments=a.arguments[1:]
    tool=pathlib.Path(a.tool)
    if not tool.is_file():p.error(f'tool not found: {tool}')
    a.run_directory.mkdir(parents=True,exist_ok=True)
    run=pathlib.Path(tempfile.mkdtemp(prefix=tool.name+'-',dir=a.run_directory));(run/'live').mkdir()
    home=(a.home or run/'home').resolve();home.mkdir(parents=True,exist_ok=True)
    guest_env=['DEVELOPER_DIR='+DEVELOPER,'HOME=/var/root','TMPDIR=/tmp/',*a.env]
    env={k:v for k,v in os.environ.items() if not k.startswith(('MACRUN_','LUMENWING_'))}
    env.update(PYTHONPATH=str(a.assets/'arm64-deps'),PYTHONDONTWRITEBYTECODE='1',
        LIBUNICORN_PATH=str(a.backend_directory or a.assets/'dynarmic-unicorn'),
        LUMENWING_FAST_MEMORY='1',LUMENWING_CACHE_MAP_WHOLE='1',LUMENWING_FAST_REGISTERS='1',LUMENWING_NATIVE_THREAD_CONTEXT='1',
        LUMENWING_TCG_DYLD='1',LUMENWING_NATIVE_SELECTOR='1',LUMENWING_NATIVE_PAC_INTERRUPT='1',LUMENWING_NATIVE_CLOCK='1',
        LUMENWING_PAC_LIBRARY=str(a.assets/'unicorn-fast/libmacrun_pac_service.so'),LUMENWING_NATIVE_TLV=str(a.assets/'unicorn-fast/libmacrun_tlv_v1.so'),
        LUMENWING_CYTHON_DIR=os.environ.get('LUMENWING_CYTHON_DIR',''),LUMENWING_WARM_FRAMEWORKS='0',LUMENWING_START_SLOTS='2',LUMENWING_FRESH_CODE='0',
        LUMENWING_SPAWN_CHILDREN='1',LUMENWING_CODESIGN='1',LUMENWING_FILE_EXTENSIONS='1',LUMENWING_EXIT_THROUGH_LIBSYSTEM='1',
        LUMENWING_WRITABLE_ROOT=str(home),LUMENWING_PROC_REGISTRY=str(run/'procs'),
        LUMENWING_LIVE_DIR=str(run/'live'),LUMENWING_CHILD_WATCH=str(run/'live'),LUMENWING_LAUNCHD_LOG=str(run/'launchd.jsonl'),
        LUMENWING_GUEST_ARGS=shlex.join(a.arguments),LUMENWING_GUEST_ENV=' '.join(guest_env))
    for name in ('LUMENWING_FILE_METADATA_TRACE','LUMENWING_SPAWN_AUDIT_DIR','LUMENWING_SIM_METAL_TRACE','LUMENWING_SIM_METAL_RECORD','LUMENWING_SURFACE_PIXEL_LOG','LUMENWING_DYNARMIC_STATS',
                 'LUMENWING_NATIVE_TOOLS','LUMENWING_NATIVE_SWIFT','LUMENWING_NATIVE_TOOLS_LOG','LUMENWING_NATIVE_TOOLS_FALLBACK',
                 'LUMENWING_NATIVE_TRIE','LUMENWING_NATIVE_TRIE_LIB','LUMENWING_TOOL_CACHE','LUMENWING_TOOL_CACHE_DIR',
                 'LUMENWING_CACHE_HEADERS_ROOT','LUMENWING_DECODED_CACHE_ROOT','LUMENWING_CACHE_PRIVATE_CHUNKS',
                 'LUMENWING_BATCH_TASK_LINK_POLL','LUMENWING_CACHED_TASK_LINK_SWEEP',
                 'LUMENWING_FILE_IDENTITIES','LUMENWING_THREAD_DIRECTORIES','LUMENWING_SANDBOX_UNSANDBOXED','LUMENWING_NATIVE_TRUST_CACHE','LUMENWING_HOST_DYNAMIC_STORE',
                 'LUMENWING_DISKARBITRATION','LUMENWING_DISKARBITRATION_STRICT','LUMENWING_POWER_ASSERTIONS',
                 'LUMENWING_DYNARMIC_CODE_LOG','LUMENWING_DYNARMIC_CODE_RANGE','LUMENWING_DYNARMIC_KEEP','LUMENWING_DYNARMIC_KEEP_LOG'): # opt-in diagnostics and switches pass through
        if os.environ.get(name):env[name]=os.environ[name]
    if a.live_repair:env['LUMENWING_LIVE_STDOUT']='1'
    if os.environ.get('LUMENWING_DEVELOPER_MODE')=='1':env['LUMENWING_DEVELOPER_MODE']='1'
    for name in ('LUMENWING_BOOT_PHASES','LUMENWING_EXEC_TIMING'): # launch timing files, opt-in
        if os.environ.get(name):env[name]=os.environ[name]
    if any(home.iterdir()):
        env['LUMENWING_WRITABLE_ROOT_SHARED']='1' # a prepared home (sources to build) is reused, as run.py does
        # A fresh home gets a Mac's /tmp and /var links from arm64-experiment; a prepared one must have them too, or a file one process
        # writes to /tmp (writes always map /tmp to /private/tmp) is invisible to the next one's reads. Measured: ld could not open clang's /tmp/*.o.
        for name in ('tmp','var'):
            (home/'private'/name).mkdir(parents=True,exist_ok=True)
            if not (home/name).is_symlink():(home/name).symlink_to('private/'+name)
    # A Mac process always has a working directory; without one getcwd fails (measured: dash, "getcwd() failed"). Default: the home folder.
    env['LUMENWING_GUEST_CWD']=a.cwd or '/private/var/root'
    services=a.assets/'xcode-services-27.2'
    if tool.name=='xcodebuild':
        tests=(services/'usr/libexec/testmanagerd').is_file()
        if not a.launch_services:
            a.launch_services='com.apple.dt.Xcode.sourcecontrol.Git,com.apple.dt.Xcode.sourcecontrol.WorkingCopyScanner'
            if tests:a.launch_services+=',com.apple.testmanagerd.control,com.apple.testmanagerd,com.apple.dt.xctestd.target'
        if tests:env.setdefault('LUMENWING_POWER_ASSERTIONS','1')
    if a.launch_services:env['LUMENWING_LAUNCH_SERVICES']=a.launch_services
    if a.runtime_daemons:env['LUMENWING_RUNTIME_DAEMONS']=a.runtime_daemons
    if os.environ.get('LUMENWING_TASK_METRICS')=='1':env['LUMENWING_TASK_METRICS']='1'
    if os.environ.get('LUMENWING_LOOKUP_PRUNE')=='1':env['LUMENWING_LOOKUP_PRUNE']='1'
    if os.environ.get('LUMENWING_DYLD_PAIR')=='1':env['LUMENWING_DYLD_PAIR']='1'
    if os.environ.get('LUMENWING_SWIFT_ANSWERS')=='1':env['LUMENWING_SWIFT_ANSWERS']='1'
    if os.environ.get('LUMENWING_SWIFT_INLINE')=='1':env['LUMENWING_SWIFT_INLINE']='1'
    if os.environ.get('LUMENWING_NATIVE_OBJC_WALK')=='1':env['LUMENWING_NATIVE_OBJC_WALK']='1'
    env['LUMENWING_VIEW_BUNDLES']=DEVELOPER.rsplit('/Contents/',1)[0] # Xcode.app, which DEVELOPER_DIR names: in view for every tool, as on a Mac
    if a.sim_metal:
        # Default renderer: lavapipe (CPU). LUMENWING_VK_DRIVER_FILES picks another Vulkan driver, e.g. Mesa's Dozen (Vulkan on the
        # host GPU through WSL's D3D12), with LUMENWING_VK_LIBRARY_PATH for its libraries (and /usr/lib/wsl/lib for libd3d12).
        env.update(LUMENWING_SIM_METAL=a.sim_metal,LP_NUM_THREADS=str(max(1,int(a.cores))),
                   VK_DRIVER_FILES=os.environ.get('LUMENWING_VK_DRIVER_FILES') or '/usr/share/vulkan/icd.d/lvp_icd.json')
        if os.environ.get('LUMENWING_VK_LIBRARY_PATH'):
            env['LD_LIBRARY_PATH']=':'.join(p for p in (os.environ['LUMENWING_VK_LIBRARY_PATH'],env.get('LD_LIBRARY_PATH','')) if p)
    command=[sys.executable,'-u',str(ROOT/'wsl/arm64-experiment.py'),str(tool),'--native-runtime','--host-bridge','--unsigned-pac',
        '--memory-mb','4096','--wall-seconds',str(a.seconds),'--timeout-us',str(a.seconds*1000000),
        '--shared-cache',str(a.assets/'runtime-assets/dyld-cache/dyld_shared_cache_arm64e'),'--trace',str(run/'trace.json')]
    for root in (a.runtime,a.assets/'xcode-system-resources-27.2',a.assets/'mobiledevice-27.2/root',a.assets/'os-files-27.2'):
        command+=['--library-root',str(root)]
    for root in a.extra_library_root:
        command+=['--library-root',str(root.resolve(strict=True))]
    if tool.name in ('xcodebuild','lldb','xctest') and services.is_dir() and services not in a.extra_library_root:
        command+=['--library-root',str(services)]
    group=pathlib.Path('/sys/fs/cgroup')/('lumenwing-cli-'+uuid.uuid4().hex[:8]);group.mkdir()
    (group/'cpu.max').write_text(f'{int(a.cores*100000)} 100000');(group/'memory.max').write_text(str(int(a.memory_gb*(1<<30))))
    def join():(group/'cgroup.procs').write_text(str(os.getpid()))
    print(run,flush=True)
    try:
        with (run/'launch.log').open('w') as log:
            if a.stdin_script:env['LUMENWING_GUEST_STDIN_FD']='0' # the host process's own stdin, the pipe below
            child=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.PIPE if a.stdin_script else subprocess.DEVNULL,
                                   start_new_session=True,preexec_fn=join)
            if a.stdin_script:
                import threading,time
                steps=json.loads(a.stdin_script.read_text())
                def feed():
                    try:
                        for step in steps:
                            if 'wait' in step:time.sleep(float(step['wait']))
                            else:child.stdin.write(step['send'].encode());child.stdin.flush();print(f"stdin: sent {len(step['send'])} bytes",flush=True)
                    except (BrokenPipeError,ValueError):pass
                    finally:
                        try:child.stdin.close()
                        except OSError:pass
                threading.Thread(target=feed,daemon=True).start()
            # A gap in any process (the tool or a child it spawns, such as clang -cc1 or ld) writes stop.json and parks
            # for a live repair. A one-shot tool run has nobody to repair it: report the stop and end the run.
            status=None
            while status is None:
                try:status=child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    stops=sorted((run/'live').rglob('stop.json'))
                    if stops and not a.live_repair:
                        for stop in stops:
                            try:error=json.loads(stop.read_text()).get('error')
                            except (OSError,ValueError):error='(unreadable)'
                            print(f'STOP {stop.parent.relative_to(run)}: {error}',flush=True)
                        status=125
    finally:
        try:(group/'cgroup.kill').write_text('1')
        except OSError:pass
        import time
        for _ in range(50): # the group empties a moment after the kill; remove it so runs do not pile up cgroups
            try:group.rmdir();break
            except OSError:time.sleep(.1)
    (run/'exit').write_text(str(status))
    return status

if __name__=='__main__':raise SystemExit(main())
