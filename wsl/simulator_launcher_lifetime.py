"""Normal shutdown of one identified launcher group; no forced termination."""
import json,os,signal,time
from pathlib import Path

def identity(pid):
    try:fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
    except FileNotFoundError:return None
    return dict(pid=pid,state=fields[0],group=int(fields[2]),start=int(fields[19]))

def group_members(group,home,run):
    members=[]
    for item in Path('/proc').iterdir():
        if not item.name.isdecimal():continue
        current=identity(int(item.name))
        if not current or current['group']!=group or current['state'] in 'XZ':continue
        try:raw=(item/'environ').read_bytes().split(b'\0')
        except (FileNotFoundError,ProcessLookupError):continue
        env=dict(entry.split(b'=',1) for entry in raw if b'=' in entry)
        live=env.get(b'LUMENWING_LIVE_DIR',b'');expected=os.fsencode(str(run/'live'))
        if env.get(b'LUMENWING_WRITABLE_ROOT')!=os.fsencode(str(home)) or not (live==expected or live.startswith(expected+b'/')):
            raise PermissionError('Process-group member is outside this identified simulator home/run')
        members.append(current)
    return members

def normal_shutdown(child,root_start,boot_id,home,run,poll_seconds=.25):
    home=Path(home);run=Path(run)
    if Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=boot_id:raise PermissionError('Launcher boot identity changed')
    current=identity(child.pid)
    if current and current['state'] not in 'XZ' and (current['start']!=root_start or current['group']!=child.pid):raise PermissionError('Native root identity changed')
    members=group_members(child.pid,home,run)
    if members:
        # A debugger stop must not prevent the existing normal SIGTERM cleanup.
        # Derive the worker from this pinned root, not from ambient shell state.
        # Nothing here may skip the SIGTERM below: a member that has just exited, or a worker that died before
        # any pause, leaves no stops to release.
        orphaned=[]
        try:
            raw=Path(f"/proc/{members[0]['pid']}/environ").read_bytes().split(b'\0')
            env=dict(entry.split(b'=',1) for entry in raw if b'=' in entry)
            if env.get(b'LUMENWING_DEBUGGER')==b'1':
                from guest_debugger import prepare_shutdown
                orphaned=prepare_shutdown(os.fsdecode(env[b'LUMENWING_SHARED_CPU_DIR']),members)
        except Exception as error:
            print(json.dumps(dict(kind='debugger-shutdown-skipped',error=f'{type(error).__name__}: {error}')),flush=True)
        try:os.killpg(child.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        for pin in orphaned:
            now=identity(pin['pid'])
            if not now or now['start']!=pin['start_ticks'] or now['group']!=child.pid:continue
            try:
                descriptor=os.pidfd_open(pin['pid'])
                try:
                    now=identity(pin['pid'])
                    if now and now['start']==pin['start_ticks']:signal.pidfd_send_signal(descriptor,signal.SIGCONT)
                finally:os.close(descriptor)
            except ProcessLookupError:pass
    initial=members;started=time.monotonic();reported=False
    while True:
        child.poll();members=group_members(child.pid,home,run)
        if not members:break
        if time.monotonic()-started>=30 and not reported:
            print(json.dumps(dict(kind='normal-shutdown-wait',group=child.pid,members=members,forced_signals=[])),flush=True);reported=True
        time.sleep(poll_seconds)
    child.wait() # Reap the owned launcher after its identified group has exited.
    # A receipt failure must not change the already-completed process action.
    receipt=dict(at=time.time(),root_pid=child.pid,root_start=root_start,boot_id=boot_id,initial_members=initial,remaining_members=[],signals=['SIGTERM'] if initial else [],forced_signals=[],seconds=time.monotonic()-started)
    try:(run/'normal-shutdown.json').write_text(json.dumps(receipt,indent=2))
    except OSError as error:receipt['receipt_error']=str(error)
    return receipt
