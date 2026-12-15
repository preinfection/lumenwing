#!/usr/bin/env python3
"""Standalone CoreSimulator session. Xcode's GUI is never launched.

Requires user-supplied runtime/system assets and the built emulator backend.
The simctl guest may exit while its host bootstrap broker keeps services alive.
"""
import argparse,hashlib,json,os,pathlib,plistlib,shlex,shutil,signal,subprocess,sys,tempfile,time,uuid

ROOT=pathlib.Path(__file__).resolve().parents[2]
SERVICES=','.join(('com.apple.lsd.mapdb','com.apple.lsd.modifydb','com.apple.CoreSimulator.CoreSimulatorService',
 'com.apple.CoreSimulator.simdiskimaged','com.apple.CoreSimulator.SimulatorTrampoline','com.apple.CoreSimulator.SimLaunchHost-arm64',
 'com.apple.CoreSimulator.SimAudioProcessorServices.SimAudioProcessorService','com.apple.CoreSimulator.SimStreamProcessorServices.SimStreamProcessorService',
 'com.apple.CoreSimulator.SimRenderingServices.SimRenderServer','com.apple.CoreSimulator.SimRenderingServices.SimMetalHost',
 'com.apple.system.notification_center','com.apple.trustd','com.apple.tccd.system'))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--assets',type=pathlib.Path,default=pathlib.Path('/root/macrun-tools'))
    p.add_argument('--runtime',type=pathlib.Path,default=pathlib.Path('/root/macrun-tools/first-launch-27.2-lean'))
    p.add_argument('--home',type=pathlib.Path)
    p.add_argument('--device',default='iPhone 17')
    p.add_argument('--seconds',type=int,default=7200)
    p.add_argument('--run-directory',type=pathlib.Path,default=pathlib.Path('/root/macrun-prof'))
    p.add_argument('--backend-directory',type=pathlib.Path,help='explicit Unicorn-compatible backend directory')
    p.add_argument('--frame-helper',type=pathlib.Path,help='native macOS SimScreen observer')
    p.add_argument('--hid-helper',type=pathlib.Path,help='native macOS helper for the owned input relay')
    p.add_argument('--quiet-guest-boot',action='store_true',help='defer detailed guest log hooks during startup')
    p.add_argument('--bootstrap-grace-seconds',type=int,choices=(0,120),default=0,help='explicit 120-second grace for the verified native CoreSimulator bootstrap timer')
    p.add_argument('--cpu-worker-directory',type=pathlib.Path)
    p.add_argument('--debugger',action='store_true',help='freeze the whole guest system and clocks on a diagnostic stop; requires a clock-aware worker')
    p.add_argument('--live-reload',action='store_true',help='allow reviewed emulator source fixes to resume a stopped handler; default keeps source frozen')
    p.add_argument('--metal-remote-descriptor',type=pathlib.Path,help='use an already configured authenticated remote Metal server; requires LUMENWING_SIM_METAL assets')
    p.add_argument('--batch-task-links',action='store_true',help='opt in to batched Mach task-link readiness checks')
    p.add_argument('--cached-task-link-sweep',action='store_true',help='opt in to mutation-validated negative sweep caching')
    p.add_argument('--compiled-kernel-directory',type=pathlib.Path,help='use an existing source-matched compiled kernel snapshot; incompatible with live reload')
    p.add_argument('--private-cache-chunks',action='store_true',help='explicit reviewed lazy private raw-cache mapping mode')
    p.add_argument('--decoded-cache-root',type=pathlib.Path,help='prebuilt immutable decoded-cache artifacts, privately mapped on either CPU backend')
    p.add_argument('--cache-headers-root',type=pathlib.Path,help='prebuilt immutable copies of actual cache headers; never builds during startup')
    p.add_argument('--native-export-trie',action='store_true',help='use the existing ABI-checked native export lookup parser')
    p.add_argument('--keep-shared-translations',action='store_true',help='retain byte-verified shared-cache translations across exec; requires a supporting per-process backend')
    p.add_argument('--prewarm-kept-translations',action='store_true',help='enable translation reuse, private cache chunks and bounded verification before native entry')
    p.add_argument('--native-quantum-library',type=pathlib.Path,help='explicit ABI-checked native scheduler checkpoint; requires a supporting per-process CPU backend')
    p.add_argument('--original-shared-worker',action='store_true',help='explicit reviewed original-device shared CPU mode; requires the preserved data inode')
    p.add_argument('--keep-native-services-after-boot-timeout',action='store_true',help='keep the bounded native broker after the exact boot-client callback timeout; preserve the failed CLI result')
    p.add_argument('--prestart-native-trust-service',action='store_true',help='start the real native trust daemon before CoreSimulator; keep all native signature checks')
    p.add_argument('--native-async-client',type=pathlib.Path,help='explicit native CoreSimulator asynchronous boot client')
    p.add_argument('--native-async-client-sha256',help='pinned SHA-256 of the explicit native boot client')
    a=p.parse_args()
    from metal_options import select_metal_provider
    try:metal_environment,metal_receipt=select_metal_provider(os.environ,a.metal_remote_descriptor)
    except (OSError,ValueError) as error:p.error(str(error))
    kernel_receipt={}
    if a.native_export_trie:
        from kernel_options import validate_native_export_trie
        try:kernel_receipt.update(validate_native_export_trie())
        except (OSError,AttributeError,ValueError) as error:p.error(str(error))
    native_quantum_library=a.native_quantum_library or (pathlib.Path(os.environ['LUMENWING_NATIVE_QUANTUM']) if os.environ.get('LUMENWING_NATIVE_QUANTUM') else None)
    if native_quantum_library is not None:
        if a.cpu_worker_directory is not None:p.error('Native scheduling checkpoints require the per-process CPU backend')
        from kernel_options import validate_native_quantum
        try:kernel_receipt.update(validate_native_quantum(a.backend_directory or a.assets/'dynarmic-unicorn',native_quantum_library))
        except (OSError,ValueError) as error:p.error(str(error))
    prewarm_translations=a.prewarm_kept_translations or os.environ.get('LUMENWING_DYNARMIC_KEEP_PREWARM')=='1'
    keep_translations=a.keep_shared_translations or prewarm_translations or os.environ.get('LUMENWING_DYNARMIC_KEEP')=='1'
    if keep_translations:
        if a.cpu_worker_directory is not None:p.error('Translation reuse requires the per-process CPU backend')
        from kernel_options import validate_translation_backend
        try:kernel_receipt.update(validate_translation_backend(a.backend_directory or a.assets/'dynarmic-unicorn',prewarm_translations))
        except (OSError,ValueError) as error:p.error(str(error))
    if a.cached_task_link_sweep:
        from kernel_options import validate_cached_sweeps
        try:kernel_receipt.update(validate_cached_sweeps())
        except (ImportError,OSError,ValueError) as error:p.error(str(error))
    if a.compiled_kernel_directory is not None:
        if a.live_reload or a.debugger:p.error('Compiled kernel snapshots require frozen source; disable live reload/debugger')
        from kernel_options import validate_compiled_kernel
        try:kernel_receipt.update(validate_compiled_kernel(a.compiled_kernel_directory))
        except (OSError,ValueError) as error:p.error(str(error))
    if a.debugger:
        if a.cpu_worker_directory is None:p.error('--debugger requires an explicit CPU worker')
        sys.path.insert(0,str(ROOT/'wsl'))
        from guest_debugger import control
        try:control(a.cpu_worker_directory,'status')
        except (OSError,RuntimeError,ValueError) as error:p.error('Debugger worker verification failed: '+str(error))
    if a.native_async_client is not None or a.native_async_client_sha256 is not None:
        if a.native_async_client is None or a.native_async_client_sha256 is None or not a.original_shared_worker:
            p.error('Native asynchronous boot requires a binary, digest and preserved original worker')
        if not a.native_async_client.is_absolute() or not a.native_async_client.is_file():p.error('Native asynchronous boot executable is missing')
        if hashlib.sha256(a.native_async_client.read_bytes()).hexdigest()!=a.native_async_client_sha256:p.error('Native asynchronous boot executable digest differs')
        if a.keep_native_services_after_boot_timeout:p.error('Asynchronous boot reports its native callback result directly')
    if a.prestart_native_trust_service:
        if a.cpu_worker_directory is None or a.home is None:p.error('Native trust startup requires an explicit worker and preserved home')
        try:canonical=str(uuid.UUID(a.device)).upper()
        except ValueError:p.error('Native trust startup requires the exact device UUID')
        if a.device!=canonical:p.error('Native trust startup requires the canonical device UUID')
    if a.keep_native_services_after_boot_timeout:
        if a.cpu_worker_directory is None or a.home is None:p.error('Native boot timeout hosting requires an explicit worker and preserved home')
        try:canonical=str(uuid.UUID(a.device)).upper()
        except ValueError:p.error('Native boot timeout hosting requires the exact device UUID')
        if a.device!=canonical:p.error('Native boot timeout hosting requires the canonical device UUID')
    if a.decoded_cache_root is not None:
        from kernel_options import validate_decoded_cache_root
        try:kernel_receipt.update(validate_decoded_cache_root(a.decoded_cache_root))
        except (OSError,ValueError) as error:p.error(str(error))
    if a.cache_headers_root is not None:
        from kernel_options import validate_cache_headers_root
        try:kernel_receipt.update(validate_cache_headers_root(a.cache_headers_root))
        except (OSError,ValueError) as error:p.error(str(error))
    if not 1<=a.seconds<=86400:p.error('--seconds must be between 1 and 86400')
    simctl=a.assets/'xcode-system-resources-27.2/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/Resources/bin/simctl'
    if not simctl.is_file():p.error('User-supplied CoreSimulator simctl executable is missing')
    boot_client=a.native_async_client or simctl
    boot_arguments=['--device',a.device] if a.native_async_client else ['bootstatus',a.device,'-b']
    helper_paths={kind:path for kind,path in (('frame',a.frame_helper),('hid',a.hid_helper)) if path is not None}
    if helper_paths:
        try:device_udid=str(uuid.UUID(a.device)).upper()
        except ValueError:p.error('--device must be the exact device UUID when using native helpers')
        for path in helper_paths.values():
            if not path.is_file():p.error(f'Native helper is missing: {path}')
    if a.bootstrap_grace_seconds:
        try:device_udid=str(uuid.UUID(a.device)).upper()
        except ValueError:p.error('Bootstrap grace requires the exact device UUID')
        if a.device!=device_udid or a.home is None:p.error('Bootstrap grace requires a canonical UUID and an explicit preserved home')
    if a.original_shared_worker:
        if a.cpu_worker_directory is None:p.error('Original shared mode requires an explicit worker')
        original=pathlib.Path('/root/macrun-prof/macrun-xcode-project-lkp0e7xm/home')
        device='D766F277-7283-4DF7-9DC1-39B47B790A95'
        if a.home is None or a.home.resolve()!=original or a.device!=device:p.error('Original shared mode requires the preserved home and exact device UUID')
        data=original/'private/var/root/Library/Developer/CoreSimulator/Devices'/device/'data'
        if (data.stat().st_dev,data.stat().st_ino)!=(2096,3291692):p.error('Original shared mode data inode changed')
        if plistlib.loads((data.parent/'device.plist').read_bytes())['UDID']!=device:p.error('Original shared device metadata changed')
    if a.cpu_worker_directory is not None:
        if not a.cpu_worker_directory.is_absolute():p.error('CPU worker directory must be absolute')
        ready=json.loads((a.cpu_worker_directory/'ready.json').read_text())
        expected_profile='simulator-original' if a.original_shared_worker else 'simulator-fixture'
        if ready.get('profile')!=expected_profile:p.error('Simulator worker profile does not match its explicit launch mode')
        if ready.get('code_domains')!=2:p.error('Simulator requires the tested two-domain worker capability')
        if ready.get('cache_affinity_capacity')!=6:p.error('Simulator requires the tested bounded VM cache capability')
        if ready.get('boot_id')!=pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip():p.error('CPU worker boot identity changed')
        fields=pathlib.Path(f"/proc/{ready['pid']}/stat").read_text().rsplit(')',1)[1].split()
        if fields[0] in 'XZ' or int(fields[19])!=ready['start_ticks']:p.error('CPU worker start identity changed')
    a.run_directory.mkdir(parents=True,exist_ok=True)
    run=pathlib.Path(tempfile.mkdtemp(prefix='ios-standalone-',dir=a.run_directory));(run/'live').mkdir()
    if not a.quiet_guest_boot:
        (run/'live/watch-on').touch();(run/'watch-on').touch()
    home=(a.home or run/'home').resolve()
    if a.home is not None:
        try:canonical_device=str(uuid.UUID(a.device)).upper()
        except ValueError:canonical_device=None
        if canonical_device==a.device:
            data=home/'private/var/root/Library/Developer/CoreSimulator/Devices'/a.device/'data'
            if data.is_dir():
                sys.path.insert(0,str(ROOT/'wsl'))
                from arm64_simulator_home import stage_mobile_home
                stage_mobile_home(home,a.device)
    env=metal_environment
    if a.batch_task_links:env['LUMENWING_BATCH_TASK_LINK_POLL']='1'
    if a.cached_task_link_sweep:env['LUMENWING_CACHED_TASK_LINK_SWEEP']='1'
    env.update(LUMENWING_BOOTSTRAP_GRACE_SECONDS=str(a.bootstrap_grace_seconds),LUMENWING_BOOT_DEVICE_UDID=a.device if a.bootstrap_grace_seconds else '')
    for k in ('LUMENWING_INPUT_DIR','LUMENWING_CHECKPOINT','LUMENWING_CA_CAPTURE_DIR','LUMENWING_PROJECT_BINARY','LUMENWING_GUEST_ARGS',
              'LUMENWING_SCOUT','LUMENWING_SCOUT_ALL'):env.pop(k,None)
    for key in ('LUMENWING_NATIVE_ASYNC_BOOT','LUMENWING_NATIVE_ASYNC_BOOT_PATH','LUMENWING_NATIVE_ASYNC_BOOT_SHA256','LUMENWING_NATIVE_ASYNC_BOOT_DEVICE'):env.pop(key,None)
    if a.native_async_client is not None:
        env.update(LUMENWING_NATIVE_ASYNC_BOOT='1',LUMENWING_NATIVE_ASYNC_BOOT_PATH=str(boot_client),LUMENWING_NATIVE_ASYNC_BOOT_SHA256=a.native_async_client_sha256,LUMENWING_NATIVE_ASYNC_BOOT_DEVICE=a.device)
    env.pop('LUMENWING_SIM_HELPERS',None)
    env.pop('LUMENWING_CACHE_PRIVATE_CHUNKS',None)
    env.pop('LUMENWING_BOOTSTATUS_KEEP_DEVICE',None)
    env.pop('LUMENWING_BOOTSTATUS_KEEP_PATH',None)
    for key in ('LUMENWING_PRESTART_NATIVE_TRUST','LUMENWING_PRESTART_TRUST_DEVICE','LUMENWING_PRESTART_TRUST_BOOT_PATH'):env.pop(key,None)
    if a.prestart_native_trust_service:
        env.update(LUMENWING_PRESTART_NATIVE_TRUST='1',LUMENWING_PRESTART_TRUST_DEVICE=a.device,LUMENWING_PRESTART_TRUST_BOOT_PATH=str(boot_client))
    if a.keep_native_services_after_boot_timeout:
        env.update(LUMENWING_BOOTSTATUS_KEEP_DEVICE=a.device,LUMENWING_BOOTSTATUS_KEEP_PATH=str(simctl))
    if helper_paths:
        directory=run/'helpers'
        directory.mkdir(mode=0o700)
        for kind,path in helper_paths.items():
            executable=directory/('macrun-frame-observer' if kind=='frame' else 'macrun-hid-client')
            shutil.copyfile(path,executable)
            executable.chmod(0o700)
        env['LUMENWING_SIM_HELPERS']=json.dumps(dict(kinds=list(helper_paths),device=device_udid))
    env.update(PYTHONPATH=str(a.assets/'arm64-deps'),PYTHONDONTWRITEBYTECODE='1',LIBUNICORN_PATH=str(a.backend_directory or a.assets/'dynarmic-unicorn'),
        LUMENWING_FAST_MEMORY='1',LUMENWING_CACHE_MAP_WHOLE='1',LUMENWING_FAST_REGISTERS='1',LUMENWING_NATIVE_THREAD_CONTEXT='1',
        LUMENWING_TCG_DYLD='1',LUMENWING_NATIVE_SELECTOR='1',LUMENWING_NATIVE_PAC_INTERRUPT='1',LUMENWING_NATIVE_CLOCK='1',
        LUMENWING_PAC_LIBRARY=str(a.assets/'unicorn-fast/libmacrun_pac_service.so'),LUMENWING_NATIVE_TLV=str(a.assets/'unicorn-fast/libmacrun_tlv_v1.so'),
        LUMENWING_CYTHON_DIR='',LUMENWING_WARM_FRAMEWORKS='0',LUMENWING_START_SLOTS='4',LUMENWING_FRESH_CODE='0',
        LUMENWING_LIVE_RELOAD='1' if a.debugger or a.live_reload else '0',LUMENWING_DEBUGGER='1' if a.debugger else '0',LUMENWING_ALLOW_STATE_QUERY='0',
        LUMENWING_SPAWN_CHILDREN='1',LUMENWING_DISKARBITRATION='1',LUMENWING_SIM_PROCESSES='1',LUMENWING_CODESIGN='1',LUMENWING_FILE_EXTENSIONS='1',
        LUMENWING_KEEP_SERVICES_SECONDS=str(a.seconds),LUMENWING_WRITABLE_ROOT=str(home),LUMENWING_PROC_REGISTRY=str(run/'procs'),
        LUMENWING_LIVE_DIR=str(run/'live'),LUMENWING_CHILD_WATCH=str(run/'live'),
        LUMENWING_REPORT_EVENTS='1500',LUMENWING_LAUNCH_SERVICES=SERVICES,LUMENWING_LAUNCHD_LOG=str(run/'launchd.jsonl'),
        LUMENWING_RUNTIME_DAEMONS='/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot',
        LUMENWING_GUEST_ARGS=shlex.join(boot_arguments),
        LUMENWING_GUEST_ENV='DEVELOPER_DIR=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer')
    if a.compiled_kernel_directory is not None:env['LUMENWING_CYTHON_DIR']=kernel_receipt['compiled_kernel_directory']
    if keep_translations:env['LUMENWING_DYNARMIC_KEEP']='1'
    if prewarm_translations:env['LUMENWING_DYNARMIC_KEEP_PREWARM']='1'
    if native_quantum_library is not None:env['LUMENWING_NATIVE_QUANTUM']=kernel_receipt['native_quantum_library']
    if a.cpu_worker_directory is not None:
        env['LUMENWING_SHARED_CPU_DIR']=str(a.cpu_worker_directory)
        env['LUMENWING_SHARED_MEMORY_PROVIDERS']='1'
        env['LUMENWING_SHARED_JIT_DOMAINS']='1'
        env['LUMENWING_SHARED_JIT_AFFINITY']='1'
        env.pop('LUMENWING_CACHE_MAP_WHOLE',None) # Checked shared CPU supports the real lazy pager without per-region Unicorn churn.
        env.pop('LUMENWING_DECODED_CACHE_ROOT',None)
        env['LUMENWING_OBJC_THUNKS']='0';env['LUMENWING_SWIFT_SHIM']='0'
    if a.private_cache_chunks or prewarm_translations:
        env['LUMENWING_CACHE_PRIVATE_CHUNKS']='1'
        env.pop('LUMENWING_CACHE_MAP_WHOLE',None)
    if a.decoded_cache_root is not None:env['LUMENWING_DECODED_CACHE_ROOT']=str(a.decoded_cache_root)
    if a.cache_headers_root is not None:env['LUMENWING_CACHE_HEADERS_ROOT']=str(a.cache_headers_root)
    if a.native_export_trie:
        env['LUMENWING_NATIVE_TRIE']='1'
        env['LUMENWING_NATIVE_TRIE_LIB']=kernel_receipt['native_export_trie_library']
    if home.exists() and any(home.iterdir()):env['LUMENWING_WRITABLE_ROOT_SHARED']='1'
    else:env.pop('LUMENWING_WRITABLE_ROOT_SHARED',None)
    command=[sys.executable,'-u',str(ROOT/'wsl/arm64-experiment.py'),str(boot_client),'--native-runtime','--host-bridge','--unsigned-pac',
        '--memory-mb','4096','--wall-seconds',str(a.seconds),'--timeout-us',str(a.seconds*1000000),
        '--shared-cache',str(a.assets/'runtime-assets/dyld-cache/dyld_shared_cache_arm64e'),'--trace',str(run/'trace.json')]
    for root in (a.runtime,a.assets/'xcode-system-resources-27.2',a.assets/'mobiledevice-27.2/root',a.assets/'os-files-27.2'):
        command+=['--library-root',str(root)]
    print(run,flush=True)
    def interrupted(*_):raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,interrupted)
    with (run/'launch.log').open('w') as log:
        child=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        root_fields=pathlib.Path(f'/proc/{child.pid}/stat').read_text().rsplit(')',1)[1].split()
        root_start=int(root_fields[19]);boot_id=pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        (run/'session.json').write_text(json.dumps(dict(pid=child.pid,launcher=os.getpid(),home=str(home),device=a.device,
                                                       xcode_gui=False,command=command,
                                                       batch_task_links=env.get('LUMENWING_BATCH_TASK_LINK_POLL')=='1',
                                                       cached_task_link_sweep=env.get('LUMENWING_CACHED_TASK_LINK_SWEEP')=='1',
                                                       private_cache_chunks=env.get('LUMENWING_CACHE_PRIVATE_CHUNKS')=='1',
                                                       whole_cache_mapping=env.get('LUMENWING_CACHE_MAP_WHOLE')=='1',
                                                       **metal_receipt,**kernel_receipt),indent=2))
        try:return child.wait()
        except KeyboardInterrupt:return 130
        finally:
            sys.path.insert(0,str(ROOT/'wsl'))
            from simulator_launcher_lifetime import normal_shutdown
            normal_shutdown(child,root_start,boot_id,home,run)

if __name__=='__main__':raise SystemExit(main())
