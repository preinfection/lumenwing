"""Host FD readiness without Linux select's 1024-descriptor ceiling.

Keep the original select path for ordinary descriptors. Large Linux FDs use
ppoll with nanosecond timeout accounting; native guest FD guards are unchanged.
"""
import ctypes as c,errno,math,os,select,time

class PollFd(c.Structure):_fields_=[('fd',c.c_int),('events',c.c_short),('revents',c.c_short)]
class Timespec(c.Structure):_fields_=[('seconds',c.c_long),('nanoseconds',c.c_long)]
_libc=c.CDLL(None,use_errno=True) if os.name=='posix' else None
_ppoll=getattr(_libc,'ppoll',None)
if _ppoll is not None:
    _ppoll.argtypes=[c.POINTER(PollFd),c.c_size_t,c.POINTER(Timespec),c.c_void_p];_ppoll.restype=c.c_int
def _fd(value):
    number=value if isinstance(value,int) else value.fileno()
    if not isinstance(number,int):raise TypeError('fileno() returned a non-integer')
    if number<0:raise ValueError('file descriptor cannot be a negative integer')
    if number>0x7fffffff:raise OverflowError('file descriptor is greater than maximum')
    return number
def _host_select_fds(readers,writers,exceptional,timeout=None):
    if _ppoll is None:return select.select(readers,writers,exceptional,timeout)
    groups=[list(readers),list(writers),list(exceptional)];fds=[[_fd(value) for value in group] for group in groups]
    if not any(fd>=1024 for group in fds for fd in group):return select.select(*groups,timeout)
    if timeout is None:deadline=None
    else:
        seconds=float(timeout)
        if math.isnan(seconds):raise ValueError('Invalid value NaN (not a number)')
        if not math.isfinite(seconds) or seconds>=0x7fffffffffffffff:raise OverflowError('timeout is too large')
        if seconds<0:raise ValueError('timeout must be non-negative')
        deadline=time.monotonic()+seconds
    masks={}
    for group,mask in zip(fds,[select.POLLIN,select.POLLOUT,select.POLLPRI]):
        for fd in group:masks[fd]=masks.get(fd,0)|mask
    values=(PollFd*len(masks))(*(PollFd(fd,mask,0) for fd,mask in masks.items()))
    while True:
        if deadline is None:pointer=None
        else:
            remaining=max(0,deadline-time.monotonic());whole=int(remaining);stamp=Timespec(whole,min(999999999,math.ceil((remaining-whole)*1_000_000_000)));pointer=c.byref(stamp)
        result=_ppoll(values,len(values),pointer,None)
        if result>=0:break
        number=c.get_errno()
        if number!=errno.EINTR:raise OSError(number,os.strerror(number))
        # Python signal exceptions propagate from ctypes. A handled signal
        # without an exception retries only the remaining original timeout.
    ready={row.fd:row.revents for row in values}
    if any(events&select.POLLNVAL for events in ready.values()):raise OSError(errno.EBADF,os.strerror(errno.EBADF))
    conditions=[select.POLLIN|select.POLLHUP|select.POLLERR,select.POLLOUT|select.POLLERR,select.POLLPRI]
    return tuple([value for value,fd in zip(group,numbers) if ready.get(fd,0)&mask] for group,numbers,mask in zip(groups,fds,conditions))

def select_fds(readers,writers,exceptional,timeout=None):
    import guest_clock
    clock=guest_clock.reader()
    if clock is None or timeout is None:return _host_select_fds(readers,writers,exceptional,timeout)
    # Materialize iterators once: the same FD sets survive an interrupted wait.
    readers,writers,exceptional=list(readers),list(writers),list(exceptional)
    seconds=float(timeout)
    if not math.isfinite(seconds) or seconds<0:return _host_select_fds(readers,writers,exceptional,timeout)
    end=clock.monotonic_ns()+int(seconds*1e9)
    while True:
        clock.wait()
        remaining=max(0,(end-clock.monotonic_ns())/1e9)
        ready=_host_select_fds(readers,writers,exceptional,remaining)
        if any(ready) or clock.monotonic_ns()>=end:return ready
