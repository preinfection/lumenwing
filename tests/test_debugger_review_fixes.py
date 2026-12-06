"""Checks for the 2026-12-05 review fixes to the guest debugger, shutdown, bootstrap grace and shared files.

No worker, Apple files or timing windows: each fix is exercised on its own.
Run in WSL: python3 tests/test_debugger_review_fixes.py
"""
import json,os,signal,sys,tempfile,threading,time,types
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'wsl'))
import guest_debugger
from guest_debugger import Debugger,DebugPaused

results=[]
def check(name,condition,detail=''):
    results.append(name)
    if not condition:raise AssertionError(f'{name}: {detail}')

def debugger_checks(folder):
    d=Debugger(folder)
    try:
        d.pause(1001,'first failure')
        # 2: a second failing guest parks (paused reply) instead of failing
        try:d.pause(1002,'second failure')
        except DebugPaused:second='parked'
        except Exception as error:second=repr(error)
        check('second guest pause parks',second=='parked',second)
        check('holder repeat pause is the same pause',d.pause(1001,'again')['holder']==1001)
        # 9: resuming twice (CLI first, then the holder) is harmless
        generation=d.generation;d.resume(generation)
        check('resume of released pause is a no-op',d.resume(generation)['paused'] is False)
        check('stale generation after release is a no-op',d.resume(generation-1)['paused'] is False)
        # stale generation while paused is still refused
        d.pause(1001,'third');stale=None
        try:d.resume(d.generation-1)
        except ValueError as error:stale=str(error)
        check('stale generation still refused while paused',stale and 'Stale' in stale,stale)
        d.resume()
        # 5: a status receipt that cannot be written does not raise
        d.directory=Path(folder)/'missing-dir'/'deeper'
        d.pause(1001,'disk full');d.resume()
        check('unwritable receipt does not raise',d.clock.paused is False)
    finally:d.close()

def worker_resume_check():
    # 9, worker side: a guest's debug_resume after the CLI released the pause answers status
    import native_worker
    for module_dir in (ROOT/'wsl',ROOT/'wsl/shared_cpu_backend'):
        text=(module_dir/'native_worker.py').read_text()
        check(f'{module_dir.name} worker resume no-op',"if not d.clock.paused:return d.status()" in text)
    text=(ROOT/'wsl/shared_cpu_backend/native_worker.py').read_text()
    check('backend worker releases a dead holder\'s pause',"debugger.holder==client['pid']" in text)
    check('backend client has the bounded reply wait',(ROOT/'wsl/shared_cpu_backend/shared_client.py').read_text()==(ROOT/'wsl/shared_client.py').read_text())

def prepare_shutdown_check(folder):
    # 6: a debugger worker that died before any pause has no status file: nothing pinned, no exception
    folder=Path(folder)/'cpu';folder.mkdir()
    dead=os.fork()
    if not dead:os._exit(0)
    os.waitpid(dead,0)
    clock=dict(pid=dead,start_ticks=1,fd=3,abi=1,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    (folder/'ready.json').write_text(json.dumps(dict(debugger_clock=clock)))
    check('prepare_shutdown without status file',guest_debugger.prepare_shutdown(folder,[])==[])

def normal_shutdown_check(folder):
    # 6: the group SIGTERM is sent even when the debugger preparation fails
    import subprocess,simulator_launcher_lifetime as lifetime
    run=Path(folder)/'run';home=Path(folder)/'home';(run/'live').mkdir(parents=True);home.mkdir()
    env=dict(os.environ,LUMENWING_WRITABLE_ROOT=str(home),LUMENWING_LIVE_DIR=str(run/'live'),LUMENWING_DEBUGGER='1',
             LUMENWING_SHARED_CPU_DIR=str(Path(folder)/'no-such-worker'))
    child=subprocess.Popen([sys.executable,'-c','import time\nwhile True:time.sleep(.05)'],env=env,start_new_session=True)
    time.sleep(.3)
    start=int(Path(f'/proc/{child.pid}/stat').read_text().rsplit(')',1)[1].split()[19])
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    receipt=lifetime.normal_shutdown(child,start,boot,home,run,poll_seconds=.05)
    check('shutdown terminates group when debugger prep fails',child.returncode==-signal.SIGTERM and receipt['signals']==['SIGTERM'],receipt)

class Note:
    def __init__(self,**fields):self.__dict__.update(fields)

def grace_check():
    # 7: the grace finds the 45 s timer by guest-clock remaining time, even when host time ran on during a pause
    import arm64_bootstrap_grace as grace_module
    device='D766F277-7283-4DF7-9DC1-39B47B790A95'
    with tempfile.TemporaryDirectory() as folder:
        log=Path(folder)/'launchd.jsonl'
        # Submitted 30 s ago by the host clock; a 20 s debugger pause means the guest has seen only 10 s of it.
        row=dict(at=time.time()-30,request=dict(request=dict(SubmitJob=dict(Label='com.apple.CoreSimulator.SimDevice.'+device))))
        log.write_text(json.dumps(row)+'\n')
        os.environ.update(LUMENWING_BOOTSTRAP_GRACE_SECONDS='120',LUMENWING_BOOT_DEVICE_UDID=device,LUMENWING_LAUNCHD_LOG=str(log),LUMENWING_LIVE_DIR=folder)
        now=10**12
        grace_module.guest_time=types.SimpleNamespace(monotonic_ns=lambda:now)
        note=Note(ident=grace_module.IDENT,filter=-7,period=0,deadline=now+35*10**9) # 35 s left on the guest clock
        timers=types.SimpleNamespace(kernel=types.SimpleNamespace(main_path='/x/com.apple.CoreSimulator.CoreSimulatorService'),knotes={note:'queue'})
        g=grace_module.BootstrapGrace(timers);g.tick()
        check('grace applied after a pause',g.applied and note.deadline==now+155*10**9,(g.applied,note.deadline-now))
        check('grace receipt written',(Path(folder)/'bootstrap-grace.json').exists())
        # A longer timer (not the 45 s boot timer) is not taken
        os.remove(Path(folder)/'bootstrap-grace.json')
        other=Note(ident=grace_module.IDENT,filter=-7,period=0,deadline=now+90*10**9)
        timers.knotes={other:'queue'};g=grace_module.BootstrapGrace(timers);g.tick()
        check('grace ignores a longer timer',not g.applied and other.deadline==now+90*10**9)

def shared_file_check(folder):
    # 8: writable mappings that reach past the file's end are refused again; in-file ones still work
    from shared_file_backing import FileBacking
    path=Path(folder)/'data.bin';path.write_bytes(b'x'*5000)
    fd=os.open(path,os.O_RDWR)
    try:
        backing=FileBacking(fd,16384,0,5000)
        try:
            backing.check_protection(0,8192,3)
            refused=None
            try:backing.check_protection(0,16384,3)
            except ValueError as error:refused=str(error)
            check('writable past-EOF mapping refused',refused and 'past end of file' in refused,refused)
            backing.check_protection(0,16384,1)
            check('read-only past-EOF mapping allowed',True)
        finally:backing.close()
    finally:os.close(fd)

def live_pause_check(folder):
    # 1 and 3: the pause is released before the handler is retried, and a forked child pauses through its own client
    import arm64_live
    calls=[]
    class FakeClient:
        def __init__(self,owner):self.owner_pid=owner;self.debug_clock=object();self.closed=False
        def op(self,name,**fields):
            calls.append((name,fields,id(self)))
            return dict(generation=7) if name=='debug_pause' else {}
        def close(self):self.closed=True
    os.environ['LUMENWING_DEBUGGER']='1';os.environ['LUMENWING_LIVE_RELOAD']='1'
    live=Path(folder)/'live'
    session=arm64_live.LiveSession(str(live),lambda:{},{},kernel=types.SimpleNamespace(machine=types.SimpleNamespace(client=FakeClient(os.getpid()))))
    attempts=[]
    def handler():
        attempts.append([c[0] for c in calls])
        if len(attempts)==1:raise ValueError('first try fails')
        return 'done'
    def writer():
        while not (live/'stop.json').exists():time.sleep(.01)
        (live/'go').touch()
    threading.Thread(target=writer,daemon=True).start()
    check('retried handler succeeds',session.run(handler)=='done')
    check('pause released before the retry',attempts[1]==['debug_pause','debug_resume'],attempts)
    check('resume names the pause generation',calls[1][1]=={'generation':7},calls)
    # 3: inherited client from another pid -> a fresh client is used for the pause and closed after
    made=[]
    import shared_client
    original=shared_client.SharedClient
    shared_client.SharedClient=lambda directory:made.append(FakeClient(os.getpid())) or made[-1]
    os.environ['LUMENWING_SHARED_CPU_DIR']=str(Path(folder)/'cpu-x')
    try:
        calls.clear();(live/'stop.json').unlink()
        session.kernel.machine.client=FakeClient(os.getpid()+1) # as if inherited across fork
        attempts.clear();threading.Thread(target=writer,daemon=True).start()
        check('forked pause retried',session.run(handler)=='done')
        check('forked pause used its own client',made and all(c[2]==id(made[0]) for c in calls),calls)
        check('forked pause client closed',made[0].closed)
    finally:shared_client.SharedClient=original

def main():
    with tempfile.TemporaryDirectory() as folder:
        debugger_checks(folder);worker_resume_check();prepare_shutdown_check(folder);normal_shutdown_check(folder)
        grace_check();shared_file_check(folder);live_pause_check(folder)
    print(f'ok: {len(results)} checks: '+', '.join(results))

if __name__=='__main__':main()
