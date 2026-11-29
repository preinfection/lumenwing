import ctypes as c
import json
import os
import statistics
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

ptr=c.c_void_p
u32=c.c_uint32
hr=c.c_long
class OutputDesc(c.Structure):
    _fields_=[('device',c.c_wchar*32),('rect',wintypes.RECT),('attached',wintypes.BOOL),('rotation',u32),('monitor',ptr)]
def method(obj,index,result,*args):
    vt=c.cast(obj,c.POINTER(c.POINTER(ptr))).contents
    return c.WINFUNCTYPE(result,ptr,*args)(vt[index])
def children(obj,index):
    for i in range(24):
        value=ptr()
        if method(obj,index,hr,u32,c.POINTER(ptr))(obj,i,c.byref(value)):break
        try:yield value
        finally:method(value,2,u32)(value)

destination=Path(sys.argv[1])
duration=float(sys.argv[2])
destination.parent.mkdir(exist_ok=True,parents=True)
iid=c.create_string_buffer(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
factory=ptr()
create=c.WinDLL('dxgi').CreateDXGIFactory1
create.argtypes=[ptr,c.POINTER(ptr)]
create.restype=hr
if create(iid,c.byref(factory)):raise RuntimeError('DXGI factory failed')
try:
    for adapter in children(factory,12):
        for output in children(adapter,7):
            desc=OutputDesc()
            if method(output,7,hr,c.POINTER(OutputDesc))(output,c.byref(desc)) or not desc.attached:continue
            wait=method(output,10,hr)
            stop=time.monotonic()+duration
            previous=None
            intervals=[]
            sequence=0
            while time.monotonic()<stop:
                if wait(output):raise RuntimeError('DXGI WaitForVBlank failed')
                tick=time.perf_counter_ns()
                wall=time.time_ns()
                sequence+=1
                if previous is not None:
                    intervals.append(tick-previous)
                    intervals=intervals[-120:]
                previous=tick
                if len(intervals)<20:continue
                sample=dict(version=1,kind='windows-dxgi-wait-for-vblank',pid=os.getpid(),sequence=sequence,
                            device=desc.device,sample_qpc_ns=tick,sample_unix_ns=wall,
                            period_ns=round(statistics.median(intervals)),interval_count=len(intervals))
                temporary=destination.with_suffix('.tmp')
                temporary.write_text(json.dumps(sample))
                for attempt in range(4):
                    try:
                        os.replace(temporary,destination)
                        break
                    except PermissionError:
                        if attempt<3:time.sleep(.001)
                # If a cross-WSL reader holds the previous file open, keep it
                # until the next real observation. The consumer rejects it once
                # stale; no replacement sample or interval is synthesized.
            raise SystemExit(0)
finally:
    method(factory,2,u32)(factory)
