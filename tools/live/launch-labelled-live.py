import fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path
from runtime_options import select_runtime as apply_options

def select_runtime(environment):
    selected = apply_options(environment)
    if selected.get('LUMENWING_PACKAGED_RUNTIME') == '1':
        selected['LUMENWING_DYNARMIC_FALLBACK']='/root/.local/share/lumenwing/native-27.2-v002/fallback/libunicorn.so.2'
        for key,value in selected.items():
            if key.startswith('LUMENWING_') and value.startswith('/root/macrun-tools/unicorn-fast/'):
                selected[key] = value.replace('/root/macrun-tools/', '/root/.local/share/lumenwing/native-27.2-v002/', 1)
        for key in ('LD_LIBRARY_PATH','VK_DRIVER_FILES'):
            selected.pop(key,None)
    return selected

old=Path(os.environ.get('LUMENWING_LIVE_RUN_DIR') or Path(__file__).parent)
work=Path(os.environ.get('LUMENWING_LIVE_RUN_DIR') or Path(__file__).parent)  # where the run receipt goes
repo=Path(__file__).resolve().parents[2]  # this Lumenwing checkout (was the old macrun tree)
prof=Path('/root/macrun-prof')
prof.mkdir(mode=0o700, exist_ok=True)
lock=(prof/'labelled-live-launch.lock').open('a')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
env=dict(os.environ,PYTHONPATH='/root/macrun-tools/arm64-deps',LIBUNICORN_PATH='/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-cold-exit',
    LUMENWING_COLD_EXIT_TEST='1',LUMENWING_INLINE_EXIT_TEST='1',LUMENWING_NATIVE_THREAD_CONTEXT='1',LUMENWING_FAST_REGISTERS='1',LUMENWING_PAC_LIBRARY='/root/macrun-tools/unicorn-fast/libmacrun_pac_service.so',LUMENWING_NATIVE_PAC_INTERRUPT='1',LUMENWING_NATIVE_CLOCK='1',LUMENWING_FAST_MEMORY='1',LUMENWING_CACHE_MAP_WHOLE='1',PYTHONDONTWRITEBYTECODE='1',
    VK_DRIVER_FILES='/root/macrun-prof/dozen-86x44cze/dzn.json',LD_LIBRARY_PATH='/root/macrun-prof/dozen-86x44cze/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib',LUMENWING_METAL_WORKER='1',LUMENWING_METAL_SAMPLE_CACHE='1',LUMENWING_METAL_NATIVE_SETTERS='/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi4.so',LUMENWING_NATIVE_MEMMOVE='/root/macrun-tools/unicorn-fast/libmacrun_memmove_abi2.so',LUMENWING_DEADLINE_PREEMPT='1',
    LUMENWING_SCROLL_WARMUP='45',LUMENWING_SCROLL_EVENTS='1800',LUMENWING_SCROLL_RATE='60',LUMENWING_SCROLL_TRACE='0',LUMENWING_SCROLL_SETTLE='90',LUMENWING_FRAME_BIND='auto',LUMENWING_RENDER_BRIDGE='/root/macrun-prof/metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so',
    LUMENWING_SLICE_NS=os.environ.get('LUMENWING_SLICE_NS','2000000'))
env.pop('LUMENWING_HOOK_CACHE',None)
env['LIBUNICORN_PATH']=os.environ.get('LUMENWING_TEST_UNICORN',env['LIBUNICORN_PATH'])
env['LUMENWING_METAL_NATIVE_SETTERS']=os.environ.get('LUMENWING_TEST_SETTERS',env['LUMENWING_METAL_NATIVE_SETTERS'])
out=prof/(sys.argv[1] if len(sys.argv)>1 else 'xcode-labelled-buffered-live-1')
stream=sys.argv[2] if len(sys.argv)>2 else 'labelled-buffered-stream.json'
if out.exists():raise FileExistsError(out)
processes=[]
group=None
parent_group=None
if env.get('LUMENWING_XCODE_MEMORY_GIB'):
    memory_gib=int(env['LUMENWING_XCODE_MEMORY_GIB'])
    if not 4<=memory_gib<=12:raise ValueError('Xcode memory budget must be 4..12 GiB')
    parent_group=Path('/sys/fs/cgroup')/Path('/proc/self/cgroup').read_text().strip().split('::',1)[1].lstrip('/')
    group=Path('/sys/fs/cgroup')/('lumenwing-'+out.name)
    group.mkdir()
    (group/'memory.high').write_text(str((memory_gib-2)*(1<<30)))
    (group/'memory.max').write_text(str(memory_gib*(1<<30)))
    (group/'memory.swap.max').write_text(str(32*(1<<30)))
    (group/'cgroup.procs').write_text(str(os.getpid()))
def interrupted(signum,frame):raise SystemExit(0)
signal.signal(signal.SIGTERM,interrupted)
try:
    source_env=dict(env)
    if env.get('LUMENWING_TEST_SOURCE_UNICORN'):source_env['LIBUNICORN_PATH']=env['LUMENWING_TEST_SOURCE_UNICORN']
    if env.get('LUMENWING_TEST_SOURCE_TB_VICTIM_CACHE')=='1':source_env['LUMENWING_TB_VICTIM_CACHE']='1'
    if env.get('LUMENWING_TEST_SOURCE_DYNARMIC')=='1':
        # Xcode's process on the Dynarmic-backed libunicorn; Unicorn-internal options stay with the renderer only.
        for key in [k for k in source_env if k.startswith(('LUMENWING_TCG_PACGA','LUMENWING_TCG_MEMMOVE','LUMENWING_NATIVE_MEMMOVE','LUMENWING_TB_',
                    'LUMENWING_INCREMENTAL_MAP','LUMENWING_RAM_HOST_CACHE','LUMENWING_TLB_DIRTY_INDEX','LUMENWING_HOOK_CACHE','LUMENWING_COLD_EXIT_TEST','LUMENWING_INLINE_EXIT_TEST','LUMENWING_LAZY_FILL','LUMENWING_BTI_','LUMENWING_KEEP_JMP'))]:
            source_env.pop(key)
        source_env.pop('LUMENWING_NATIVE_QUANTUM',None)
        source_env.update(LIBUNICORN_PATH='/root/macrun-tools/dynarmic-unicorn',LUMENWING_TCG_DYLD='1',LUMENWING_NATIVE_SELECTOR='1',
                          LUMENWING_PAC_LIBRARY='/root/macrun-tools/unicorn-fast/libmacrun_pac_service.so',LUMENWING_NATIVE_PAC_INTERRUPT='1',LUMENWING_NATIVE_CLOCK='1')
    if env.get('LUMENWING_TEST_SOURCE_BRANCH_CACHE')=='1':source_env.update(LUMENWING_LAZY_FILL_RESTORE='1',LUMENWING_BTI_FLAGLESS='1',LUMENWING_KEEP_JMP_ON_MAP='1')
    if env.get('LUMENWING_TEST_SOURCE_QUANTUM'):source_env['LUMENWING_NATIVE_QUANTUM']=env['LUMENWING_TEST_SOURCE_QUANTUM']
    source_env=select_runtime(source_env)
    source=subprocess.Popen([sys.executable,'-u',os.environ.get('LUMENWING_TEST_SOURCE_HARNESS',str(Path(__file__).parent/'capture-profiled-source.py'))],env=source_env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
    processes.append(source)
    source_path=Path(source.stdout.readline().strip())
    if source_path.parent!=prof or not source_path.name.startswith('macrun-xcode-scroll-trace-'):raise RuntimeError(str(source_path))
    receipt=dict(source=str(source_path),output=str(out),launcher_pid=os.getpid(),source_harness_pid=source.pid,stream=str(old/stream),
                 cgroup=str(group) if group is not None else None)
    (work/'labelled-live-processes.json').write_text(json.dumps(receipt,indent=2))
    print(json.dumps(receipt),flush=True)
    if env.get('LUMENWING_INPUT_STREAM_DESCRIPTOR'):
        relay=subprocess.Popen([sys.executable,'-u',str(repo/'wsl/arm64_input_stream.py'),
            '--source',str(source_path),'--descriptor',env['LUMENWING_INPUT_STREAM_DESCRIPTOR'],
            '--host','127.0.0.1' if env.get('LUMENWING_PACKAGED_RUNTIME')=='1' else env['LUMENWING_HOST_VBLANK_BIND'],'--startup-seconds','2400' if env.get('LUMENWING_PACKAGED_RUNTIME')=='1' else '660'],env=env,start_new_session=True)
        processes.append(relay)
    render_env=dict(env)
    if env.get('LUMENWING_TEST_RENDER_DYNARMIC')=='1':
        # The renderer on the Dynarmic-backed libunicorn: Unicorn-internal options off; the native interrupt service stays
        # (the Metal setters run under it), plus dirty-page buffer mirrors through the ABI 6 setter library.
        for key in [k for k in render_env if k.startswith(('LUMENWING_TCG_PACGA','LUMENWING_TCG_MEMMOVE','LUMENWING_NATIVE_MEMMOVE','LUMENWING_TB_',
                    'LUMENWING_INCREMENTAL_MAP','LUMENWING_RAM_HOST_CACHE','LUMENWING_TLB_DIRTY_INDEX','LUMENWING_HOOK_CACHE','LUMENWING_COLD_EXIT_TEST',
                    'LUMENWING_INLINE_EXIT_TEST','LUMENWING_NATIVE_QUANTUM','LUMENWING_DEADLINE_PREEMPT','LUMENWING_LAZY_FILL','LUMENWING_BTI_','LUMENWING_KEEP_JMP'))]:
            render_env.pop(key)
        render_env.update(LIBUNICORN_PATH='/root/macrun-tools/dynarmic-unicorn',LUMENWING_TEST_UNICORN='/root/macrun-tools/dynarmic-unicorn',
                          LUMENWING_TCG_DYLD='1',LUMENWING_NATIVE_SELECTOR='1',LUMENWING_METAL_MIRROR_DIRTY='1',
                          LUMENWING_TEST_SETTERS='/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi6_dirty.so',
                          LUMENWING_METAL_NATIVE_SETTERS='/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi6_dirty.so')
    render_env=select_runtime(render_env)
    renderer=subprocess.Popen([sys.executable,'-u',os.environ.get('LUMENWING_TEST_RENDER_HARNESS',str(old/'render-fixed-scroll.py')),source_path.name,out.name,stream],env=render_env,start_new_session=True)
    processes.append(renderer)
    resume=None
    if os.environ.get('LUMENWING_INTERACTIVE')!='1': # the scripted scroll benchmark's helper; a person at the window needs none
        resume_env=dict(env,LUMENWING_RESUME_WAIT='1')
        resume=subprocess.Popen([sys.executable,'-u',str(old/'resume-scroll.py'),source_path.name],env=resume_env,start_new_session=True)
        processes.append(resume)
    for line in source.stdout: print('source:',line.strip(),flush=True)
    source_code=source.wait();print('source_exit',source_code,flush=True)
    if source_code:raise RuntimeError(f'Owned source harness exited {source_code}; draining its own remaining processes')
    print('renderer_exit',renderer.wait(),flush=True)
    if resume is not None:print('resume_exit',resume.wait(),flush=True)
finally:
    for process in reversed(processes):
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=15)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
    if group is not None:
        (parent_group/'cgroup.procs').write_text(str(os.getpid()))
        # A guest may park on a diagnostic boundary after SIGTERM while its
        # wrapper exits. The fresh, owned cgroup also contains those descendants.
        if (group/'cgroup.procs').read_text().strip():
            (group/'cgroup.kill').write_text('1')
        for _ in range(50):
            try:group.rmdir();break
            except OSError:time.sleep(.1)
