"""Bounded headless graphics sessions; every connection owns its executor."""
import hmac
import select
import socket
import threading
import time

from arm64_metal_rpc import receive_exact,receive_packet,send_packet


def serve_peer(peer,executor,codec=None,stopping=None):
    peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);peer.settimeout(120)
    while stopping is None or not stopping.is_set():
        # Idle time is unbounded; a started packet retains its bounded timeout.
        if not select.select([peer],[],[],.2 if stopping is not None else None)[0]:continue
        try:request,payloads=receive_packet(peer)
        except EOFError:return
        try:reply,outputs=executor.execute(request,payloads)
        except Exception as error:
            send_packet(peer,dict(fatal=str(error)));raise
        send_packet(peer,reply,outputs,codec if request.get('accept_compression')=='zstd' else None)


def serve_sessions(listener,token,factory,*,codec=None,max_clients=8,stop=None,on_error=None):
    """Accept concurrent authenticated peers with independent handles and cleanup.

    Headless workers only: native window presentation retains its existing
    single-client owner/thread. The caller continues to own the listener.
    """
    if type(max_clients) is not int or not 1<=max_clients<=32:raise ValueError('Graphics client bound must be 1..32')
    lock=threading.Lock();sessions={};stopping=threading.Event()
    def session(peer):
        executor=None
        try:
            with peer:
                peer.settimeout(30)
                if not hmac.compare_digest(receive_exact(peer,32),token):return
                executor=factory()
                serve_peer(peer,executor,codec,stopping)
        except (OSError,EOFError) as error:
            if not stopping.is_set() and on_error is not None:on_error(error)
        except Exception as error:
            if on_error is not None:on_error(error)
        finally:
            try:
                if executor is not None:executor.close()
            except Exception as error:
                if on_error is not None:on_error(error)
            finally:
                with lock:sessions.pop(peer,None)
    try:
        while stop is None or not stop.is_set():
            if not select.select([listener],[],[],.2)[0]:continue
            peer,_=listener.accept()
            with lock:
                if len(sessions)>=max_clients:peer.close();continue
                worker=threading.Thread(target=session,args=(peer,),daemon=True)
                sessions[peer]=worker
            worker.start()
    finally:
        stopping.set()
        with lock:active=list(sessions.items())
        for peer,_ in active:
            try:peer.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        deadline=time.monotonic()+5
        for _,worker in active:worker.join(max(0,deadline-time.monotonic()))


class OwnedSession:
    """Keep the optional dispatcher's resource table local to one connection."""
    def __init__(self,executor,dispatcher=None,on_close=None):
        self.executor=executor;self.dispatcher=dispatcher;self.on_close=on_close;self.closed=False
    def execute(self,*args):return self.executor.execute(*args)
    def close(self):
        if self.closed:return
        self.closed=True
        try:self.executor.close()
        finally:
            try:
                if self.dispatcher is not None:self.dispatcher.close()
            finally:
                if self.on_close is not None:self.on_close(self.executor)
