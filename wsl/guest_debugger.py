"""Debugger controller: freeze the guest cohort, never the host guard or worker.

SIGSTOP/SIGCONT are debugger controls, not termination. pidfds pin identities.
Only authenticated native CPU clients and their descendants join the cohort.
The failing caller remains parked in LiveSession and can repair host handlers;
no guest CPU execution is permitted until the pause has been released.
"""
import json,os,signal,time
from pathlib import Path
from guest_clock import ClockOwner,birth

class DebugPaused(Exception):pass

class Debugger:
    def __init__(self,directory):
        self.directory=Path(directory);self.clock=ClockOwner();self.stopped={}
        self.holder=None;self.reason=None;self.generation=0;self.members={}
    def member(self,pid):
        self.members[pid]=birth(pid)
    def status(self):
        return dict(paused=self.clock.paused,generation=self.generation,holder=self.holder,reason=self.reason,
                    stopped=[dict(pid=p,start_ticks=v[1]) for p,v in self.stopped.items()],clock=self.clock.descriptor())
    def receipt(self):
        target=self.directory/'debugger-status.json';temp=target.with_suffix('.tmp')
        try:temp.write_text(json.dumps(self.status(),indent=2));os.replace(temp,target)
        except OSError as error:
            import sys;print(f'debugger status receipt not written: {error}',file=sys.stderr,flush=True)
    def cohort(self):
        rows={}
        for path in Path('/proc').iterdir():
            if not path.name.isdecimal():continue
            try:
                info=(path/'stat').read_text().rsplit(')',1)[1].split()
                rows[int(path.name)]=(int(info[1]),int(info[19]),info[0])
            except (OSError,ValueError,IndexError):continue
        found={p for p,start in self.members.items() if p in rows and rows[p][1]==start}
        while True:
            extra={p for p,row in rows.items() if row[0] in found and p not in found}
            if not extra:break
            found.update(extra)
        return {p:rows[p] for p in found if p!=os.getpid()}
    def pause(self,holder,reason):
        if self.clock.paused:
            # Another guest failing meanwhile parks like every other call made during a pause: the worker answers
            # 'paused, not executed', its client waits on the clock and resends, and it takes the next pause.
            if holder!=self.holder:raise DebugPaused()
            return self.status()
        self.holder=holder;self.reason=str(reason)[:4000];self.generation+=1;self.clock.pause()
        try:
            # Iterate to include a child forked immediately before its parent
            # stopped. No guest client can execute ARM instructions meanwhile.
            for iteration in range(8):
                cohort=self.cohort();added=False
                for pid,(_,start,state) in cohort.items():
                    if pid==holder or pid in self.stopped or state in ('Z','X'):continue
                    if state in ('T','t'):raise RuntimeError('Guest was already stopped by another debugger')
                    fd=None
                    try:
                        fd=os.pidfd_open(pid)
                        if birth(pid)!=start:os.close(fd);continue
                        signal.pidfd_send_signal(fd,signal.SIGSTOP)
                    except (ProcessLookupError,FileNotFoundError):
                        if fd is not None:os.close(fd)
                        continue
                    self.stopped[pid]=(fd,start);added=True
                deadline=time.monotonic()+2
                while True:
                    pending=[]
                    for pid,(fd,start) in self.stopped.items():
                        try:
                            data=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
                            if int(data[19])==start and data[0] not in ('T','t','Z','X'):pending.append(pid)
                        except FileNotFoundError:pass
                    if not pending:break
                    if time.monotonic()>deadline:raise RuntimeError(f'Guest pause not acknowledged: {pending}')
                    time.sleep(.002)
                if not added:break
            else:raise RuntimeError('Guest cohort kept changing during debugger pause')
            self.receipt();return self.status()
        except BaseException:
            self.resume();raise
    def resume(self,generation=None):
        # Already released (the CLI resumed first, or the holder disconnected): nothing to do, and the holder must not fail for it.
        if not self.clock.paused and not self.stopped:return self.status()
        if generation is not None and generation!=self.generation:raise ValueError('Stale debugger pause generation')
        self.clock.resume()
        for pid,(fd,start) in list(self.stopped.items()):
            try:signal.pidfd_send_signal(fd,signal.SIGCONT)
            except ProcessLookupError:pass
            finally:os.close(fd);del self.stopped[pid]
        self.holder=None;self.reason=None;self.receipt();return self.status()
    def permitted(self,client,op):
        if not self.clock.paused:return True
        if op in ('stats','get','read','regions','dyld_metadata_counts'):return True
        # Repairs may commit a real kernel reply while the guest stays frozen.
        # The owner cannot execute/step any ARM code during that repair.
        return client['pid']==self.holder and op not in ('run','step','run_state','step_state')
    def close(self):
        try:self.resume()
        finally:self.clock.close()

def control(directory,op,**fields):
    from shared_client import SharedClient
    client=SharedClient(directory,debugger=True)
    try:return client.op('debug_'+op,**fields)
    finally:client.close()


def allows_handler_reload(kernel):
    if os.environ.get('LUMENWING_DEBUGGER')!='1':return False
    client=getattr(getattr(kernel,'machine',None),'client',None)
    from shared_client import SharedClient
    if not isinstance(client,SharedClient) or client.owner_pid!=os.getpid():return False
    clock=getattr(client,'debug_clock',None)
    return clock is not None and clock.pid==client.worker_pid and clock.alive()

def prepare_shutdown(directory,members):
    """Release a live debugger, or return pinned stops of a dead worker.

    Orphaned stops receive TERM first and CONT only to let normal exit run;
    they must never resume guest execution against a dead clock/CPU worker.
    """
    directory=Path(directory);ready=json.loads((directory/'ready.json').read_text())
    clock=ready.get('debugger_clock')
    if clock is None:return []
    if clock['boot_id']!=Path('/proc/sys/kernel/random/boot_id').read_text().strip():raise PermissionError('Debugger boot changed during shutdown')
    def alive():
        try:
            row=Path(f"/proc/{clock['pid']}/stat").read_text().rsplit(')',1)[1].split()
            return int(row[19])==clock['start_ticks'] and row[0] not in ('Z','X')
        except FileNotFoundError:return False
    if alive():
        try:control(directory,'resume');return []
        except (OSError,RuntimeError):
            if alive():raise
    try:status=json.loads((directory/'debugger-status.json').read_text())
    except FileNotFoundError:return [] # never paused: no stops to release
    if status['clock']!=clock:raise PermissionError('Orphaned debugger identity changed')
    pins={row['pid']:row['start'] for row in members}
    return [row for row in status['stopped'] if pins.get(row['pid'])==row['start_ticks']]

def main():
    import argparse
    parser=argparse.ArgumentParser(description='Pause/resume one authenticated emulated system')
    parser.add_argument('--directory',required=True)
    parser.add_argument('action',choices=('pause','resume','status','snapshot'))
    parser.add_argument('--generation',type=int);parser.add_argument('--reason',default='Manual debugger pause')
    args=parser.parse_args();fields={}
    if args.action=='pause':fields['reason']=args.reason
    if args.action=='resume' and args.generation is not None:fields['generation']=args.generation
    print(json.dumps(control(args.directory,args.action,**fields),indent=2))

if __name__=='__main__':main()
