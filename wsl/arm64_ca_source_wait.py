"""Bounded Linux notification wait for complete source transactions."""
from arm64_host_wait import select_fds as _macrun_host_select
import ctypes as c
import os,select,time

class SourceWait:
    def __init__(self,path):
        self.fd=None;self.calls=0;self.events=0;self.wait_ns=0
        library=c.CDLL(None,use_errno=True)
        initialize=getattr(library,'inotify_init1',None)
        if initialize is not None:
            initialize.argtypes=[c.c_int];initialize.restype=c.c_int
            add=library.inotify_add_watch;add.argtypes=[c.c_int,c.c_char_p,c.c_uint32];add.restype=c.c_int
            fd=initialize(os.O_NONBLOCK|os.O_CLOEXEC)
            if fd>=0:
                if add(fd,os.fsencode(path),0x8|0x80|0x100|0x400|0x800)>=0:self.fd=fd
                else:os.close(fd)

    def drain(self):
        if self.fd is None:return
        for _ in range(32):
            try:
                if not os.read(self.fd,65536):return
                self.events+=1
            except BlockingIOError:return

    def wait(self,timeout,ready):
        self.calls+=1;self.drain()
        # Publication can occur while notifications are drained. Recheck the
        # actual complete feed before sleeping; an event alone is never a frame.
        if ready():return
        started=time.monotonic_ns()
        try:
            if self.fd is None:time.sleep(min(timeout,.002))
            elif _macrun_host_select([self.fd],[],[],max(0,min(timeout,.2)))[0]:self.drain()
        finally:self.wait_ns+=time.monotonic_ns()-started

    def report(self):
        return dict(inotify=self.fd is not None,calls=self.calls,event_drains=self.events,wait_ns=self.wait_ns)

    def close(self):
        if self.fd is not None:os.close(self.fd);self.fd=None
