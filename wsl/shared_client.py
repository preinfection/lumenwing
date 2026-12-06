"""Synchronous, serialized client for the boot-local native CPU worker."""
import array,base64,fcntl,json,os,socket,struct,threading,weakref
from pathlib import Path
from native_cpu import ABI_VERSION,unsigned

_clients=weakref.WeakSet()
def _after_fork():
    # close(), never shutdown(): the parent's independent descriptor stays live.
    for client in list(_clients):client.socket.close()
os.register_at_fork(after_in_child=_after_fork)

def _start_ticks(pid):
    try:
        row=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        return None if row[0] in ('Z','X') else int(row[19])
    except (OSError,IndexError,ValueError):return None

class SharedClient:
    def __init__(self,directory,timeout=10,debugger=False):
        directory=Path(directory);self.owner_pid=os.getpid();self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);self.socket.settimeout(timeout);self.lock=threading.Lock()
        try:
            self.socket.connect(str(directory/'cpu.sock'))
            pid,uid,gid=struct.unpack('3i',self.socket.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid!=os.getuid():raise RuntimeError('CPU worker UID mismatch')
            self.peer_pid=pid;self.peer_start=_start_ticks(pid)
            result=self.call(dict(token=(directory/'token').read_text().strip(),**({'role':'debugger'} if debugger else {})))
            if result.get('abi')!=ABI_VERSION or result.get('peer_pid')!=os.getpid():raise RuntimeError('CPU worker handshake mismatch')
            self.combined_execution=result.get('combined_execution',False)
            if type(self.combined_execution) is not bool:raise RuntimeError('Invalid combined execution capability')
            self.native_clock=result.get('native_clock',False)
            if type(self.native_clock) is not bool:raise RuntimeError('Invalid native clock capability')
            self.memory_batch=result.get('memory_batch',False)
            if type(self.memory_batch) is not bool:raise RuntimeError('Invalid memory batch capability')
            self.native_dyld_metadata=result.get('native_dyld_metadata',False)
            if type(self.native_dyld_metadata) is not bool:raise RuntimeError('Invalid compiled dyld metadata capability')
            self.native_selector=result.get('native_selector',False)
            if type(self.native_selector) is not bool:raise RuntimeError('Invalid native selector capability')
            self.native_mutable_image=result.get('native_mutable_image',False)
            if type(self.native_mutable_image) is not bool:raise RuntimeError('Invalid mutable-image capability')
            from guest_clock import ClockReader
            descriptor=result.get('debugger_clock')
            self.debug_clock=ClockReader(descriptor) if descriptor else None
            if descriptor is not None and descriptor['pid']!=pid:raise RuntimeError('Clock owner differs from authenticated worker')
            self.worker_pid=pid
            _clients.add(self)
        except BaseException:self.socket.close();raise
    def close(self):
        self.socket.close()
        if getattr(self,'debug_clock',None) is not None:self.debug_clock.close();self.debug_clock=None
    def call(self,request,fd=None):
        if os.getpid()!=self.owner_pid:raise RuntimeError('A forked CPU client must reconnect and clone its private context')
        packet=json.dumps(request,separators=(',',':'),allow_nan=False).encode()
        if len(packet)>65536:raise ValueError('Request packet too large')
        while True:
            with self.lock:
                sent=self.socket.send(packet) if fd is None else self.socket.sendmsg([packet],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
                if sent!=len(packet):raise RuntimeError('Incomplete CPU request')
                reply_packet,ancillary,flags=self._receive_reply()
                if not reply_packet or flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC):raise RuntimeError('CPU worker disconnected or malformed response')
                response=json.loads(reply_packet)
                if type(response) is not dict or type(response.get('ok')) is not bool:raise RuntimeError('Invalid CPU response')
                if response['ok']:return response['value']
                if response.get('paused') is not True or response.get('not_executed') is not True:raise RuntimeError(response.get('error','CPU worker rejected request'))
            # Only a worker-confirmed unexecuted operation may be resent.
            # Release the socket lock while parked; inspections remain usable.
            if response.get('holder')==self.owner_pid and request.get('op') in ('run','step','run_state','step_state'):
                raise RuntimeError('Repair attempted guest execution before the paused handler completed')
            clock=getattr(self,'debug_clock',None)
            if clock is None:raise RuntimeError('Worker paused without a negotiated clock')
            clock.wait()
    def _receive_reply(self):
        # One worker serves every guest process, so a reply can legitimately take
        # longer than the socket timeout under load. Giving up after the request
        # was sent leaves the late reply queued; the next call would then read it
        # as its own answer. Keep waiting while the same worker process is alive.
        # A worker that is alive but never answers must not hold every guest forever: give up after
        # LUMENWING_WORKER_REPLY_SECONDS (default 900, far above any measured reply under swap).
        import time
        limit=time.monotonic()+float(os.environ.get('LUMENWING_WORKER_REPLY_SECONDS','900'))
        while True:
            try:
                reply_packet,ancillary,flags,_=self.socket.recvmsg(65536)
                return reply_packet,ancillary,flags
            except socket.timeout:
                if _start_ticks(self.peer_pid)!=self.peer_start:raise RuntimeError('CPU worker exited while a request was in flight')
                if time.monotonic()>limit:raise RuntimeError('CPU worker alive but gave no reply within LUMENWING_WORKER_REPLY_SECONDS')
    def op(self,op,context=None,**kwargs):return self.call(dict(op=op,**({'context':context} if context is not None else {}),**kwargs))
    def execute_state(self,context,state,budget=100000,*,single_step=False):
        context=unsigned(context)
        if type(single_step) is not bool:raise ValueError('Expected single-step boolean')
        budget=unsigned(budget)
        if not 1<=budget<=1000000:raise ValueError('Worker execution slice exceeded')
        generation=getattr(self,'debug_resume_generation',None)
        if generation is not None:
            self.op('debug_resume',generation=generation)
            self.debug_resume_generation=None
        if self.combined_execution:
            return self.op('step_state' if single_step else 'run_state',context,state=state,**({} if single_step else {'budget':budget}))
        # An older authenticated worker keeps its existing checked operations.
        self.op('set',context,state=state)
        return self.op('step' if single_step else 'run',context,**({} if single_step else {'budget':budget}))
    def checked_memory_batch(self,context,operations):
        if not self.memory_batch:raise RuntimeError('Checked memory batching unavailable')
        encoded=[];total=0
        if type(operations) is not list or not 1<=len(operations)<=64:raise ValueError('Memory batch count exceeded')
        for item in operations:
            if type(item) is not tuple or len(item)!=3:raise ValueError('Invalid memory batch item')
            action,address,value=item;unsigned(address)
            if action=='read':
                size=unsigned(value);encoded.append(dict(op=action,address=address,size=size))
            elif action=='write':
                value=memoryview(value).tobytes();size=len(value);encoded.append(dict(op=action,address=address,data=base64.b64encode(value).decode()))
            else:raise ValueError('Invalid memory batch operation')
            total+=size
            if not 1<=size<=32768 or total>32768 or address+size>1<<64:raise ValueError('Memory batch transfer bounds')
        result=self.op('memory_batch',unsigned(context),operations=encoded)
        if type(result) is not list or len(result)!=len(operations):raise RuntimeError('Invalid memory batch response')
        decoded=[]
        for request,response in zip(encoded,result):
            if request['op']=='read':
                if type(response) is not dict or set(response)!={'data'}:raise RuntimeError('Invalid memory batch read response')
                data=base64.b64decode(response['data'],validate=True)
                if len(data)!=request['size']:raise RuntimeError('Invalid memory batch read length')
                decoded.append(data)
            else:
                if response!={}:raise RuntimeError('Invalid memory batch write response')
                decoded.append(None)
        return decoded
    def map_code(self,context,address,data):
        if address%4096 or len(data)%4096:raise ValueError('Code page alignment')
        for offset in range(0,len(data),32768):self.op('map',context,address=address+offset,data=base64.b64encode(data[offset:offset+32768]).decode(),kind=0)
    def read(self,context,address,size):
        if not 0<size<=16*1024*1024:raise ValueError('Read bounds')
        return b''.join(base64.b64decode(self.op('read',context,address=address+offset,size=min(32768,size-offset))['data'],validate=True) for offset in range(0,size,32768))
    def write(self,context,address,data):
        if not 0<len(data)<=16*1024*1024:raise ValueError('Write bounds')
        for offset in range(0,len(data),32768):self.op('write',context,address=address+offset,data=base64.b64encode(data[offset:offset+32768]).decode())
    def host_write(self,context,address,data):
        if not 0<len(data)<=16*1024*1024:raise ValueError('Write bounds')
        if len(data)<=32768:return self.op('host_write',context,address=address,data=base64.b64encode(data).decode())
        fd=os.memfd_create('macrun-immutable-write-source',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        try:
            os.ftruncate(fd,len(data));view=memoryview(data);offset=0
            while offset<len(view):
                written=os.pwrite(fd,view[offset:],offset)
                if written<=0:raise OSError('Short immutable source write')
                offset+=written
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
            return self.call(dict(op='host_write_fd',context=context,address=address,offset=0,size=len(data)),fd=fd)
        finally:os.close(fd)
    def regions(self,context):
        cursor=0;regions=[]
        for _ in range(512):
            page=self.op('regions',context,cursor=cursor,limit=128);regions.extend(tuple(row) for row in page['regions']);cursor=page['next']
            if cursor is None:return regions
        raise RuntimeError('Region listing did not terminate within its reporting bound')
