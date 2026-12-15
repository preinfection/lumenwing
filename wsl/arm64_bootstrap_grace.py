"""Explicit, bounded CoreSimulator bootstrap grace. All native replies stay required."""
import guest_clock as guest_time
import json,math,os,time,uuid
from pathlib import Path

IDENT=0xffffffffffffff00
class BootstrapGrace:
    def __init__(self,timers):
        value=os.environ.get('LUMENWING_BOOTSTRAP_GRACE_SECONDS','0')
        if value not in ('0','120'):raise ValueError('Bootstrap grace must be 0 or 120 seconds')
        self.timers=timers;self.seconds=int(value);self.original=None;self.selected=None;self.selected_queue=None
        self.submitted=None;self.next_scan=0;self.applied=False
        if self.seconds:
            raw=os.environ.get('LUMENWING_BOOT_DEVICE_UDID','')
            self.device=str(uuid.UUID(raw)).upper()
            if raw!=self.device:raise ValueError('Bootstrap grace requires the exact canonical device UUID')
    def prepare(self,queue,note):
        if self.applied and queue is self.selected_queue and note.ident==IDENT and note.filter==-7 and not note.period and abs(note.deadline-self.original)<25_000_000:
            note.deadline+=self.seconds*1_000_000_000
    def tick(self):
        if not self.seconds or self.applied:return
        kernel=self.timers.kernel
        path=kernel.main_path
        # All processes reach this from timer polling. Their executable path
        # is stable between execs; parse it only when that actual path changes.
        role=self.__dict__.get('image_role')
        if role is None or role[0]!=path:
            role=self.image_role=(path,Path(path or '').name=='com.apple.CoreSimulator.CoreSimulatorService')
        if not role[1]:return
        now=guest_time.monotonic_ns()
        if now<self.next_scan:return
        self.next_scan=now+100_000_000
        candidates=[note for note in self.timers.knotes if note.ident==IDENT and note.filter==-7 and not note.period and note.deadline>now]
        if not candidates:return
        target='com.apple.CoreSimulator.SimDevice.'+self.device
        if self.submitted is None:
            path=Path(os.environ['LUMENWING_LAUNCHD_LOG'])
            try:
                with path.open('rb') as stream:
                    if os.fstat(stream.fileno()).st_size>16*1024*1024:raise ValueError('Bootstrap journal exceeds grace audit bound')
                    raw=stream.read()
            except FileNotFoundError:return
            matches=[]
            for line in raw.splitlines(keepends=True):
                if not line.endswith(b'\n') or b'SubmitJob' not in line:continue
                row=json.loads(line)
                job=row.get('request',{}).get('request',{}).get('SubmitJob',{})
                if job.get('Label')==target:
                    at=row.get('at')
                    if type(at) not in (int,float) or not math.isfinite(at):raise ValueError('Invalid bootstrap submission timestamp')
                    matches.append(at)
            if not matches:return
            if len(matches)!=1:raise ValueError('Ambiguous bootstrap submission; grace refused')
            self.submitted=matches[0]
        # The journal stamps host wall time but timer deadlines are guest time, which stands still during a debugger
        # pause; mixing them missed the timer after any pause. Host time only orders events (the submission came
        # first); the native timer is chosen by its own guest-clock remaining time: armed for 45 s, so at most 45 s left.
        if time.time()<self.submitted:return
        matches=[note for note in candidates if 0<note.deadline-now<=46_200_000_000]
        if len(matches)>1:raise ValueError('Ambiguous bootstrap timer; grace refused')
        if not matches:return
        note=matches[0];self.selected=note;self.selected_queue=self.timers.knotes[note];self.original=note.deadline
        note.deadline+=self.seconds*1_000_000_000;self.applied=True
        receipt=dict(at=time.time(),pid=os.getpid(),device=self.device,native_timer=hex(note.ident),
                     original_deadline_ns=self.original,new_deadline_ns=note.deadline,
                     additional_seconds=self.seconds,original_remaining_seconds=(self.original-now)/1e9,
                     native_reply_required=True)
        folder=os.environ.get('LUMENWING_LIVE_DIR')
        if folder:
            with (Path(folder)/'bootstrap-grace.json').open('x') as stream:json.dump(receipt,stream)
