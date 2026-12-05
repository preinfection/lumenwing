"""Portable CPU/debugger contracts; no Apple OS assets or device data.

Run in WSL: python3 debugger_test.py /absolute/path/libmacrun_shared_cpu.so
Optional --pac-library includes the separately built native interrupt helper.
"""
import argparse,json,os,secrets,signal,subprocess,sys,tempfile,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library',type=Path);parser.add_argument('--pac-library',type=Path)
    args=parser.parse_args();library=args.library.resolve();assert library.is_file()
    with tempfile.TemporaryDirectory(prefix='lumenwing-debugger-test-') as temporary:
        control=Path(temporary);control.chmod(0o700)
        for name in ('cpu','home','live'):(control/name).mkdir(mode=0o700)
        cpu=control/'cpu';(cpu/'token').write_text(secrets.token_hex(32));(cpu/'token').chmod(0o600)
        (control/'config.json').write_text(json.dumps(dict(source=str(ROOT),backend_source=str(HERE),library=str(library))))
        env={k:v for k,v in os.environ.items() if not k.startswith(('MACRUN_','LUMENWING_'))}
        env.update(PYTHONPATH=str(ROOT/'wsl')+os.pathsep+str(HERE),PYTHONDONTWRITEBYTECODE='1',LUMENWING_SHARED_CPU_DIR=str(cpu),LUMENWING_DEBUGGER='1',LUMENWING_LIVE_RELOAD='1',LUMENWING_ALLOW_STATE_QUERY='0',LUMENWING_WRITABLE_ROOT=str(control/'home'),LUMENWING_LIVE_DIR=str(control/'live'))
        if args.pac_library:env.update(LUMENWING_PAC_LIBRARY=str(args.pac_library.resolve()),LUMENWING_NATIVE_PAC_INTERRUPT='1',LUMENWING_NATIVE_CLOCK='1')
        worker=None;child=None
        try:
            with (control/'worker.log').open('w') as log:
                worker=subprocess.Popen([sys.executable,'-B',str(HERE/'native_worker.py'),'--directory',str(cpu),'--library',str(library),'--debugger'],env=env,stdout=log,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+10
            while not (cpu/'ready.json').exists():
                if worker.poll() is not None:raise RuntimeError((control/'worker.log').read_text())
                if time.monotonic()>=deadline:raise TimeoutError('Worker readiness')
                time.sleep(.01)
            child=subprocess.Popen([sys.executable,'-B',str(HERE/'debugger_contract_child.py'),str(control)],env=env,start_new_session=True)
            status=child.wait(timeout=30)
            if status:raise AssertionError('Debugger contract child failed: '+str(status))
            print((control/'debugger-contract-results.json').read_text())
        finally:
            if child is not None and child.poll() is None:
                sys.path.insert(0,str(ROOT/'wsl'))
                from guest_debugger import control as command
                command(cpu,'resume');os.killpg(child.pid,signal.SIGTERM);child.wait()
            if worker is not None and worker.poll() is None:worker.terminate();worker.wait()

if __name__=='__main__':main()
