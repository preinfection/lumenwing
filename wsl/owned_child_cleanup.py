"""Linux host cleanup: direct children only, pinned identity, SIGTERM only.

This is a host lifetime rule, never a fabricated guest result. A child that
does not exit remains recorded and is reported; it is never escalated.
"""
import os,signal,time
from pathlib import Path

def identity(pid):
    try:
        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
    except (FileNotFoundError,ProcessLookupError):return None
    return dict(pid=pid,start=int(fields[19]),parent=int(fields[1]),
                boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip())

def capture_owned_child(pid):
    pin=identity(pid)
    if pin is None or pin['parent']!=os.getpid():
        raise RuntimeError(f'Cannot pin direct child {pid}')
    return pin

def retire_children(children,drain=None,timeout=5.0):
    if not 0<=timeout<=10:raise ValueError('Invalid child cleanup timeout')
    deadline=time.monotonic()+timeout;pending={};refused=[];reaped=[];signalled=[]
    for pid,child in list(children.items()):
        try:done,status=os.waitpid(pid,os.WNOHANG)
        except ChildProcessError:
            refused.append(dict(pid=pid,reason='not an unreaped direct child'));continue
        if done:
            reaped.append(dict(pid=pid,status=status));continue
        pin=child.get('host_identity')
        if pin is None or identity(pid)!=pin or pin['parent']!=os.getpid():
            refused.append(dict(pid=pid,reason='birth identity mismatch'));continue
        fd=os.pidfd_open(pid,0)
        try:
            # The open pidfd pins the task; check birth/lineage again before
            # signalling so a stale record cannot target a recycled PID.
            if identity(pid)!=pin:
                refused.append(dict(pid=pid,reason='identity changed while pinning'));continue
            signal.pidfd_send_signal(fd,signal.SIGTERM)
            signalled.append(pid);pending[pid]=child
        except ProcessLookupError:pending[pid]=child
        finally:os.close(fd)
    while pending:
        for pid,child in list(pending.items()):
            if drain is not None:drain(child)
            done,status=os.waitpid(pid,os.WNOHANG)
            if done:reaped.append(dict(pid=pid,status=status));del pending[pid]
        if not pending or time.monotonic()>=deadline:break
        time.sleep(.005)
    for row in reaped:
        child=children[row['pid']]
        if drain is not None:drain(child)
        os.close(child['pipe']);del children[row['pid']]
    return dict(signalled=signalled,reaped=reaped,remaining=list(pending),refused=refused,
                forced_termination=False)
