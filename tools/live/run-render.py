import os, subprocess, sys, time
from pathlib import Path
root=Path('/root/macrun-prof'); repo=Path('/mnt/c/Users/ekfb2/projects/macrun')
env=dict(os.environ,PYTHONPATH='/root/macrun-tools/arm64-deps',LIBUNICORN_PATH='/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-cold-exit',MACRUN_COLD_EXIT_TEST='1',MACRUN_INLINE_EXIT_TEST='1',MACRUN_NATIVE_THREAD_CONTEXT='1',MACRUN_FAST_REGISTERS='1',MACRUN_PAC_LIBRARY='/root/macrun-tools/unicorn-fast/libmacrun_pac_service.so',MACRUN_NATIVE_PAC_INTERRUPT='1',MACRUN_NATIVE_CLOCK='1',MACRUN_FAST_MEMORY='1',MACRUN_CACHE_MAP_WHOLE='1',PYTHONDONTWRITEBYTECODE='1',VK_DRIVER_FILES='/root/macrun-prof/dozen-86x44cze/dzn.json',LD_LIBRARY_PATH='/root/macrun-prof/dozen-86x44cze/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib',MACRUN_METAL_SAMPLE_CACHE='1',MACRUN_METAL_NATIVE_SETTERS='/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi4.so',MACRUN_NATIVE_MEMMOVE='/root/macrun-tools/unicorn-fast/libmacrun_memmove_abi2.so',MACRUN_METAL_WORKER='1',MACRUN_DEADLINE_PREEMPT='1',MACRUN_METAL_GPU_TIMES='1',MACRUN_RENDER_CPU_TIMES='1')
command=['python3','-u',str(repo/'scripts/probe-quartzcore-metal.py'),'--scout',str(root/'metal-scout.aLdEY5'),'--bridge-library',str(root/'metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so'),'--source',str(root/'macrun-xcode-scroll-trace-1pymnzik/capture'),'--out',str(root/sys.argv[1]),'--width','480','--height','632','--max-commits','80','--changed-frames-only','--inline-metal-calls','--damage-only','--wall-seconds','120','--dump-native-tree']+sys.argv[2:]
if os.environ.get('MACRUN_TEST_SOURCE'):
    command[command.index('--source')+1]=os.environ['MACRUN_TEST_SOURCE']
env['LIBUNICORN_PATH']=os.environ.get('MACRUN_TEST_UNICORN',env['LIBUNICORN_PATH'])
env['MACRUN_METAL_WORKER']=os.environ.get('MACRUN_TEST_WORKER',env['MACRUN_METAL_WORKER'])
env['MACRUN_NATIVE_MEMMOVE']=os.environ.get('MACRUN_TEST_MEMMOVE',env['MACRUN_NATIVE_MEMMOVE'])
env['MACRUN_METAL_NATIVE_SETTERS']=os.environ.get('MACRUN_TEST_SETTERS',env['MACRUN_METAL_NATIVE_SETTERS'])
if os.environ.get('MACRUN_GUEST_PROFILE_SCRIPT'):
    command[2]=os.environ['MACRUN_GUEST_PROFILE_SCRIPT']
if os.environ.get('MACRUN_NO_DIAGNOSTICS')=='1':
    command.remove('--dump-native-tree')
    env.pop('MACRUN_RENDER_CPU_TIMES',None)
    env.pop('MACRUN_METAL_GPU_TIMES',None)
if os.environ.get('MACRUN_TEST_DYNARMIC')=='1':
    # The renderer on the Dynarmic-backed libunicorn: Unicorn-internal options off, Dynarmic's native intrinsics on.
    for key in [k for k in env if k.startswith(('MACRUN_TCG_PACGA','MACRUN_TCG_MEMMOVE','MACRUN_NATIVE_MEMMOVE','MACRUN_TB_','MACRUN_INCREMENTAL_MAP',
                'MACRUN_RAM_HOST_CACHE','MACRUN_TLB_DIRTY_INDEX','MACRUN_HOOK_CACHE',
                'MACRUN_COLD_EXIT_TEST','MACRUN_INLINE_EXIT_TEST','MACRUN_NATIVE_QUANTUM','MACRUN_DEADLINE_PREEMPT'))]:
        env.pop(key)
    env.update(LIBUNICORN_PATH='/root/macrun-tools/dynarmic-unicorn',MACRUN_TCG_DYLD='1',MACRUN_NATIVE_SELECTOR='1')
print('Launching',command,flush=True)
with (root/(sys.argv[1]+'.log')).open('w') as log:
    process=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT)
    if os.environ.get('MACRUN_PROFILE')=='1':
        while process.poll() is None and len(list((root/sys.argv[1]).glob('frame-*-receipt.json')))<12:time.sleep(.05)
        if process.poll() is None:
            graph=['--call-graph','dwarf,8192'] if os.environ.get('MACRUN_PROFILE_GRAPH')=='1' else ['-g']
            subprocess.run(['/usr/lib/linux-tools-6.8.0-149/perf','record','-F','199','-e','cpu-clock',*graph,'-p',str(process.pid),'-o',str(root/(sys.argv[1]+'.data')),'--','sleep','6'],check=True)
    result=process.wait()
print('Exit',result,flush=True)
raise SystemExit(result)
