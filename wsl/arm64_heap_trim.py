"""Return unused host allocator pages while a simulator task is idle.

Only glibc's free chunks are released. Live guest mappings and allocations,
native objects, and translated code are retained. No guest result changes.
"""
import os
import time
import json

_trim=None

def reclaim():
    import ctypes
    global _trim
    if _trim is None:
        _trim=ctypes.CDLL(None).malloc_trim
        _trim.argtypes=[ctypes.c_size_t];_trim.restype=ctypes.c_int
    def resident():
        with open('/proc/self/statm') as stream:return int(stream.read().split()[1])*os.sysconf('SC_PAGE_SIZE')
    def swapped():
        with open('/proc/self/status') as stream:return next(int(line.split()[1])*1024 for line in stream if line.startswith('VmSwap:'))
    before=resident();before_swap=swapped();started=time.monotonic_ns();result=_trim(0);elapsed=time.monotonic_ns()-started
    after=resident();after_swap=swapped()
    return dict(before_bytes=before,after_bytes=after,released_bytes=max(0,before-after),before_swap_bytes=before_swap,
                after_swap_bytes=after_swap,released_swap_bytes=max(0,before_swap-after_swap),elapsed_ns=elapsed,allocator_result=result)


def cgroup_pressure():
    """A soft cgroup threshold can be pressured while global RAM is available."""
    from pathlib import Path
    try:
        with open('/proc/self/cgroup') as stream:
            unified=next((line.rstrip('\n').split('::',1)[1] for line in stream if line.startswith('0::')),None)
        if not unified or not unified.startswith('/') or '..' in Path(unified).parts:return False
        root=Path('/sys/fs/cgroup');directory=root/unified.lstrip('/')
        for _ in range(32):
            if directory==root:break
            with open(directory/'memory.high') as stream:raw=stream.read().strip()
            if raw!='max':
                high=int(raw)
                with open(directory/'memory.current') as stream:current=int(stream.read())
                if high>=0 and current>0 and current*5>=high*4:return True
            directory=directory.parent
    except (OSError,ValueError,StopIteration):return False
    return False

def poll_idle(kernel):
    if os.environ.get('LUMENWING_SIM_PROCESSES')!='1':return
    name=os.path.basename(kernel.main_path or '')
    if not name or name in {'SpringBoard','backboardd','SimRenderServer','SimMetalHost','simctl','NativeAsyncBootClient','Simulator','Xcode','macrun-frame-observer','macrun-hid-client'}:return
    now=time.monotonic()
    due=kernel.__dict__.setdefault('host_heap_trim_due',now+15)
    if now<due:return
    if any(t.state in ('running','runnable') for t in kernel.threads.values()):
        kernel.host_heap_trim_due=now+1
        return
    kernel.host_heap_trim_due=now+60
    with open('/proc/meminfo') as stream:
        memory={key:int(value.split()[0]) for line in stream for key,value in [line.split(':',1)] if key in ('MemAvailable','MemTotal')}
    if memory['MemAvailable']>=memory['MemTotal']//5:
        if os.environ.get('LUMENWING_CGROUP_IDLE_TRIM')!='1' or not cgroup_pressure():return
    result=reclaim()
    kernel.record(dict(kind='host-memory',action='trim idle allocator',**result))
    folder=os.environ.get('LUMENWING_LIVE_DIR')
    if folder:
        with open('/proc/self/stat') as stream:started=int(stream.read().rsplit(')',1)[1].split()[19])
        path=os.path.join(folder,'host-heap-trim.json')
        with open(path+'.tmp','w') as stream:json.dump(dict(pid=os.getpid(),start_ticks=started,at=time.time(),**result),stream)
        os.replace(path+'.tmp',path)
