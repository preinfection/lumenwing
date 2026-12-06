"""Optional Windows DXGI vblank observations for the display timing fallback.

These observations supply the decoded phase/period reply. The separate,
default-off shared-page experiment implements only its fixed-rate fields.
"""
import guest_clock as guest_time
import json
import atexit
import hmac
import os
import secrets
import socket
import struct
import time
from pathlib import Path


def host_timing(path):
    try:
        sample=json.loads(Path(path).read_text(encoding='utf8'))
    except (OSError, ValueError):
        return None
    return observed_timing(sample)


def observed_timing(sample):
    if not isinstance(sample,dict) or sample.get('kind')!='windows-dxgi-wait-for-vblank' or sample.get('version')!=1:
        return None
    fields=('sample_unix_ns','period_ns','sequence','pid')
    if any(type(sample.get(name)) is not int or sample[name]<=0 for name in fields):
        return None
    if not 4_000_000<=sample['period_ns']<=100_000_000 or sample['sequence']<20:
        return None
    # Convert the callback observation through the two hosts' real Unix clock.
    # This is approximate phase correlation, not a scan-out timestamp. Reject
    # stale, future or clock-stepped observations instead of extrapolating them.
    before=guest_time.monotonic_ns()
    wall=time.time_ns() # Validate host observation freshness in the host clock domain.
    after=guest_time.monotonic_ns()
    age=wall-sample['sample_unix_ns']
    if age<0 or age>250_000_000:
        return None
    phase=(before+after)//2-age
    if phase<=0:return None
    return dict(phase=phase,period=sample['period_ns'],sample_age_ns=age,
                correlation_read_span_ns=after-before,sequence=sample['sequence'],
                windows_pid=sample['pid'],phase_correlation='Unix clocks; approximate')


class NativeTimingReceiver:
    """Nonblocking authenticated observations; no disk read in the frame path."""
    def __init__(self,base,bind_host):
        from arm64_surface_stream import local_stream_host
        self.owner=os.getpid();base=Path(base)
        self.path=base.with_name(f'{base.stem}-{self.owner}{base.suffix}')
        self.token=secrets.token_bytes(32);self.latest=None;self.wall=0;self.accepted=0;self.closed=False
        self.peer=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.peer.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,16*1024)
        try:
            host=local_stream_host(bind_host);self.peer.bind((host,0));self.peer.setblocking(False)
            record=dict(version=1,kind='macrun-native-display-clock',host=host,port=self.peer.getsockname()[1],
                        token=self.token.hex(),source_epoch=self.owner)
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.path.open('x') as file:json.dump(record,file)
        except BaseException:self.peer.close();raise
        atexit.register(self.close)

    def poll(self):
        if self.closed or self.owner!=os.getpid():return None
        for _ in range(32):
            try:data,_=self.peer.recvfrom(73)
            except BlockingIOError:break
            if len(data)!=72 or not hmac.compare_digest(data[:32],self.token):continue
            sequence,qpc,wall,period,pid=struct.unpack('<5Q',data[32:])
            if not sequence or not qpc or not pid or wall<=self.wall:continue
            sample=dict(version=1,kind='windows-dxgi-wait-for-vblank',sequence=sequence,
                        sample_qpc_ns=qpc,sample_unix_ns=wall,period_ns=period,pid=pid,native_cpp=True)
            if observed_timing(sample) is None:continue
            self.wall=wall;self.latest=sample;self.accepted+=1
        return observed_timing(self.latest) if self.latest else None

    def close(self):
        if self.closed:return
        self.closed=True;self.peer.close()
        if self.owner==os.getpid():
            try:self.path.unlink(missing_ok=True)
            except OSError:pass


def fixed_rate_page(observed):
    """Experimental fixed-rate subset of the 27.2 SkyLight 144-byte page.

    Reader evidence: prior VBL ns at 0x18283c824 reads +16; refresh period ns
    at 0x18283c9e0 reads +8; raw Mach refresh timing at 0x18283c574 reads
    period/phase at +24/+32. The scheduling reader at 0x18283c28c consumes
    +40/+48/+56/+72; values below reproduce its decoded 33023 fallback's
    fixed-rate fields. Variable-refresh features remain zero. +8/+16 are ns; the
    others are Mach times, in guest_clock ticks (24 MHz).
    """
    data=bytearray(144)
    if observed is None:return bytes(data)
    phase,period=observed['phase'],observed['period']
    tick_phase,tick_period=guest_time.ticks_from_ns(phase),guest_time.ticks_from_ns(period) # Mach fields: guest_clock ticks
    for offset,value in ((8,period),(16,phase),(24,tick_period),(32,tick_phase),
                         (40,tick_period),(48,tick_period),(56,tick_phase),(72,tick_phase)):
        struct.pack_into('<Q',data,offset,value)
    data[136]=1
    return bytes(data)


def poll_refresh_page(kernel,force=False):
    if os.environ.get('LUMENWING_HOST_VBLANK_PAGE')!='1':return
    server=getattr(getattr(kernel,'launchd',None),'windowserver',None)
    name=getattr(server,'refresh_timing_memory',None)
    if name is None:return
    now=guest_time.monotonic_ns()
    if not force and now<getattr(server,'host_refresh_poll_at',0):return
    server.host_refresh_poll_at=now+4_000_000
    descriptor=os.environ.get('LUMENWING_HOST_VBLANK_DESCRIPTOR_BASE')
    if descriptor:
        receiver=getattr(server,'native_timing_receiver',None)
        if receiver is None or receiver.owner!=os.getpid():
            receiver=server.native_timing_receiver=NativeTimingReceiver(descriptor,os.environ.get('LUMENWING_HOST_VBLANK_BIND','127.0.0.1'))
        observed=receiver.poll()
    else:
        path=os.environ.get('LUMENWING_HOST_VBLANK_FILE')
        observed=host_timing(path) if path else None
    identity=(observed['windows_pid'],observed['sequence']) if observed else None
    if identity==getattr(server,'host_refresh_identity',None) and not force:return
    port=kernel.ports.get(name)
    region=port.get('region') if port else None
    if region is None:return
    region.region[136:137]=b'\0'
    region.region[:144]=fixed_rate_page(observed)
    server.host_refresh_identity=identity
    kernel.record(dict(kind='display',action='observed-dxgi-refresh-page',valid=observed is not None,
                       fixed_rate_subset=True,observation=observed))
