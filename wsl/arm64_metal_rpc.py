"""Authenticated, bounded transport to the native Windows Metal/Vulkan bridge.

Resource creation and queries return actual native results. Encoder state calls
are ordered in batches; any deferred refusal stops the stream before readback.
"""
import ctypes as c
import json,os,socket,struct,time
from pathlib import Path
from arm64_metal_recording import ENCODER_ENDS,Recording,RETURNS,type_tag,pointer
from arm64_metal_replay import Replay,ALLOWED

MAX_PACKET=256*1024*1024
MAX_METADATA=4*1024*1024
ASYNC={name for name in ALLOWED if name.startswith('render_encoder_set_')}
ASYNC.update({'render_encoder_draw_primitives','render_encoder_draw_indexed_primitives',
              'render_encoder_end','buffer_did_modify_range'})
ASYNC.update(name for name in ALLOWED if name.endswith('_release'))
PENDING_RESOURCES={'render_encoder_new','texture_new','render_pipeline_new',
                   'command_buffer_new','depth_stencil_new','sampler_new'}


def receive_exact(peer,size):
    data=bytearray(size);view=memoryview(data)
    while view:
        got=peer.recv_into(view)
        if not got:raise EOFError('Native Metal connection ended')
        view=view[got:]
    return data


class LazyNativeFrame:
    """A native-window readback whose reply has not been received yet (asynchronous presentation proof)."""
    deferred=True
    def __init__(self,library,entry,request):self.library=library;self.entry=entry;self.request=request;self.frame=None
    def __len__(self):return self.request['stride']*self.request['height']
    def resolve(self):
        if self.frame is None:
            if self.entry['reply'] is None:self.library.drain_outstanding()
            from arm64_native_present import NativeFrame
            reply=self.entry['reply']
            if reply.get('result') is not True:raise RuntimeError('Actual native GPU readback failed')
            self.frame=NativeFrame.verified_reply(self.request,reply.get('native_frame'),reply['blobs'])
            self.library.native_readbacks+=1
            if self.frame.sampled_pixels_verified:
                self.library.native_pixel_samples+=1;self.library.native_sample_bytes+=len(self.frame)
        return self.frame

def send_packet(peer,metadata,blobs=(),codec=None):
    sizes=[len(blob) for blob in blobs]
    if sum(sizes)>MAX_PACKET:raise ValueError('Native Metal packet exceeds its bound')
    header=dict(message=metadata,sizes=sizes)
    if codec is not None:
        blobs=list(blobs);decoded=[0]*len(blobs)
        for index,blob in enumerate(blobs):
            if len(blob)<1024*1024:continue
            encoded=codec.compress(blob)
            if len(encoded)<len(blob)*.95:
                blobs[index]=encoded;decoded[index]=len(blob);sizes[index]=len(encoded)
        if any(decoded):header['zstd_decoded_sizes']=decoded
    header=json.dumps(header,separators=(',',':')).encode()
    if len(header)>MAX_METADATA:raise ValueError('Native Metal packet exceeds its bound')
    prefix=struct.pack('!II',len(header),sum(sizes))+header
    if not hasattr(peer,'sendmsg'):
        peer.sendall(prefix)
        for blob in blobs:peer.sendall(blob)
        return
    # Changed pages are separate owned snapshots. Send them together without
    # a second buffer-sized copy or a syscall for each 4-KiB page. Bound each
    # vector below the platform IOV_MAX, including an exactly partial send.
    views=[memoryview(value) for value in (prefix,*blobs) if len(value)]
    index=0
    while index<len(views):
        sent=peer.sendmsg(views[index:index+256])
        if sent<=0:raise EOFError('Native Metal connection ended while sending')
        while index<len(views) and sent>=len(views[index]):sent-=len(views[index]);index+=1
        if sent and index<len(views):views[index]=views[index][sent:]


def receive_packet(peer,codec=None):
    size,total=struct.unpack('!II',receive_exact(peer,8))
    if not 0<size<=MAX_METADATA or total>MAX_PACKET:raise ValueError('Invalid native Metal packet size')
    header=json.loads(receive_exact(peer,size));sizes=header['sizes']
    if (not isinstance(sizes,list) or len(sizes)>65536 or
            any(type(n) is not int or n<0 for n in sizes) or sum(sizes)!=total):
        raise ValueError('Invalid native Metal packet layout')
    decoded=header.get('zstd_decoded_sizes')
    if decoded is not None and (codec is None or not isinstance(decoded,list) or len(decoded)!=len(sizes) or
            any(type(n) is not int or n<0 for n in decoded) or
            sum(n or size for n,size in zip(decoded,sizes))>MAX_PACKET):
        raise ValueError('Invalid native Metal compressed packet layout')
    payload=receive_exact(peer,total);view=memoryview(payload);blobs=[];offset=0
    for index,length in enumerate(sizes):
        blob=view[offset:offset+length];offset+=length
        blobs.append(codec.decompress(blob,decoded[index]) if decoded and decoded[index] else blob)
    return header['message'],blobs


class RemoteFunction:
    def __init__(self,backend,name):self.backend=backend;self.name=name;self.argtypes=[];self.restype=None
    def __call__(self,*args):return self.backend.call(self.name,self.restype,self.argtypes,args)


class Backing:
    def __init__(self,data):
        self.data=bytearray(data);self.shadow=bytearray(data)
        self.anchor=(c.c_ubyte*len(self.data)).from_buffer(self.data)
        self.old=(c.c_ubyte*len(self.shadow)).from_buffer(self.shadow)
        self.address=c.addressof(self.anchor);self.aliases=set()


class BufferGroup:
    def __init__(self):self.backing=None;self.aliases=set()


class RemoteLibrary(Recording):
    """ctypes-shaped library facade. No GPU work is executed in this process."""
    is_remote=True
    def __init__(self,descriptor,*,synchronous_waits=False):
        self.binary_queue=os.environ.get('LUMENWING_METAL_BINARY_QUEUE')=='1'
        self.binary_batches=0;self.binary_commands=0
        self.roundtrip_timings={}
        config=json.loads(Path(descriptor).read_text())
        self.codec=None
        if config.get('compression')=='zstd':
            from arm64_zstd import Zstandard
            self.codec=Zstandard('libzstd.so.1')
        host=config['host'];port=config['port'];token=bytes.fromhex(config['token'])
        from arm64_surface_stream import local_stream_host
        local_stream_host(host)
        if len(token)!=32 or type(port) is not int or not 1<=port<=65535:raise ValueError('Invalid native Metal endpoint')
        self.peer=socket.create_connection((host,port),timeout=30);self.peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        self.peer.sendall(token);self.peer.settimeout(60)
        self.functions={};self.handles={};self.kinds={};self.backings={};self.dependencies={};self.groups={}
        self.completed_commands=set()
        self.native_window_request=None
        self.async_readback=False;self.outstanding=[]
        self.native_readbacks=0;self.native_pixel_samples=0;self.native_sample_bytes=0
        self.next_handle=0x6000000000000000;self.pending=[];self.payloads=[];self.payload_bytes=0
        self.last_error=b'';self.closed=False;self.failed=False;self.roundtrips=0;self.uploaded=0;self.mirror_bytes=0
        self.offsets=(c.c_uint32*16384)();self.diff=None
        self.command_queue=None
        self.defer_encoders=os.environ.get('LUMENWING_METAL_REMOTE_DEFER_ENCODERS')=='1'
        self.defer_resources=os.environ.get('LUMENWING_METAL_REMOTE_DEFER_RESOURCES')=='1'
        self.defer_submits=os.environ.get('LUMENWING_METAL_REMOTE_DEFER_SUBMITS')=='1'
        # Opt-in: a wait on a committed command buffer is queued in stream order like a deferred commit; the server runs
        # it before every later row (readbacks, releases, presentation) and a failed wait is fatal at the next reply.
        self.synchronous_waits=synchronous_waits
        self.defer_waits=not synchronous_waits and self.defer_submits and os.environ.get('LUMENWING_METAL_REMOTE_DEFER_WAITS')=='1'
        self.committed_commands=set();self.deferred_waits=0;self.deferred_completed=set()
        commands=os.environ.get('LUMENWING_METAL_REMOTE_COMMANDS')
        if commands:
            from arm64_metal_remote_queue import NativeQueue
            self.command_queue=NativeQueue(commands)
        path=os.environ.get('LUMENWING_METAL_REMOTE_DIFF')
        if path:
            self.diff_library=c.CDLL(path);self.diff=self.diff_library.macrun_metal_changed_pages
            self.diff.argtypes=[c.c_void_p,c.c_void_p,c.c_size_t,c.POINTER(c.c_uint32),c.c_size_t]
            self.diff.restype=c.c_size_t

    def __getattr__(self,name):
        if name=='xm2v_last_error':
            if name not in self.functions:self.functions[name]=RemoteFunction(self,'last_error')
            return self.functions[name]
        if not name.startswith('xm2v_') or name[5:] not in ALLOWED:raise AttributeError(name)
        if name not in self.functions:self.functions[name]=RemoteFunction(self,name[5:])
        return self.functions[name]

    def blob(self,data,patches=()):
        data=bytes(data)
        if len(data)>MAX_PACKET:raise ValueError('Native Metal payload exceeds 256 MiB')
        if self.payload_bytes+len(data)>MAX_PACKET:raise ValueError('Native Metal batch exceeds 256 MiB')
        node=dict(blob=len(self.payloads),size=len(data));self.payloads.append(data);self.payload_bytes+=len(data)
        if patches:node['patches']=list(patches)
        return node

    def write(self,row):self.pending.append(row)

    def readback_native_window_async(self,metadata,operation,*args):
        from arm64_native_present import validate_metadata
        validate_metadata(metadata)
        if self.native_window_request is not None:raise RuntimeError('Nested native window readback')
        self.native_window_request=dict(metadata);self.async_readback=True
        try:
            frame=operation(*args)
            if not isinstance(frame,LazyNativeFrame):raise RuntimeError('Native window did not return a pending GPU-frame proof')
            return frame
        finally:self.native_window_request=None;self.async_readback=False

    def drain_outstanding(self):
        """Receives every reply already owed, in order. A fatal one fails the session here."""
        while self.outstanding:
            entry=self.outstanding.pop(0)
            reply,blobs=receive_packet(self.peer,self.codec);self.roundtrips+=1
            elapsed=time.perf_counter_ns()-entry['sent_ns']
            timing=self.roundtrip_timings.setdefault('async_'+entry['reason'],[0,0,0]);timing[0]+=1;timing[1]+=elapsed;timing[2]=max(timing[2],elapsed)
            if 'fatal' in reply:
                self.failed=True
                raise RuntimeError('Native Metal batch refused: '+reply['fatal'])
            self.last_error=reply.get('error','').encode()
            reply['blobs']=blobs;entry['reply']=reply

    def send_without_reply(self,reason):
        if self.command_queue:self.command_queue.drain(self)
        entry=dict(reason=reason,reply=None,sent_ns=time.perf_counter_ns())
        request=dict(calls=self.pending)
        if self.codec is not None:request['accept_compression']='zstd'
        send_packet(self.peer,request,self.payloads)
        self.pending=[];self.payloads=[];self.payload_bytes=0
        self.outstanding.append(entry)
        return entry

    def readback_native_window(self,metadata,operation,*args):
        from arm64_native_present import NativeFrame,validate_metadata
        validate_metadata(metadata)
        if self.native_window_request is not None:raise RuntimeError('Nested native window readback')
        self.native_window_request=dict(metadata)
        try:
            frame=operation(*args)
            if not isinstance(frame,NativeFrame):raise RuntimeError('Native window did not return an actual GPU-frame proof')
            return frame
        finally:self.native_window_request=None

    def flush(self,reason='ordered_batch'):
        if self.command_queue:self.command_queue.drain(self)
        if not self.pending:
            self.drain_outstanding()
            return dict()
        started=time.perf_counter_ns()
        request=dict(calls=self.pending)
        if self.codec is not None:request['accept_compression']='zstd'
        send_packet(self.peer,request,self.payloads)
        self.drain_outstanding()
        reply,blobs=receive_packet(self.peer,self.codec);self.roundtrips+=1
        elapsed=time.perf_counter_ns()-started
        timing=self.roundtrip_timings.setdefault(reason,[0,0,0]);timing[0]+=1;timing[1]+=elapsed;timing[2]=max(timing[2],elapsed)
        self.pending=[];self.payloads=[];self.payload_bytes=0
        if 'fatal' in reply:
            self.failed=True
            raise RuntimeError('Native Metal batch refused: '+reply['fatal'])
        self.last_error=reply.get('error','').encode()
        reply['blobs']=blobs
        return reply

    def sync_inputs(self,name,args):
        if not (name.startswith(('render_encoder_','compute_encoder_','blit_encoder_')) or
                name in ('buffer_did_modify_range','buffer_new_linear_texture')):return
        wanted={}
        for arg in args:
            if not isinstance(arg,int):continue
            if arg in self.groups:wanted[id(self.groups[arg])]=self.groups[arg]
            for group in self.dependencies.get(arg,()):wanted[id(group)]=group
        for group in wanted.values():
            backing=group.backing
            if backing is None:continue
            live=next((identity for identity in group.aliases if identity in self.handles),None)
            if live is None:continue
            length=len(backing.data)
            if self.diff:
                count=self.diff(c.addressof(backing.old),backing.address,length,self.offsets,len(self.offsets))
                if count>len(self.offsets):raise ValueError('Native dirty-page discovery exceeded its bound')
                offsets=[self.offsets[i] for i in range(count)]
            else:offsets=[off for off in range(0,length,4096) if backing.data[off:off+4096]!=backing.shadow[off:off+4096]]
            for off in offsets:
                size=min(4096,length-off);data=bytes(backing.data[off:off+size])
                self.write(dict(buffer_write=live,offset=off,total_size=length,data=self.blob(data)))
                backing.shadow[off:off+size]=data;self.uploaded+=size

    def call(self,name,result,kinds,args):
        if self.failed:
            if name.endswith('_release') or name in ENCODER_ENDS:return None
            raise RuntimeError('Native Metal session has failed')
        if self.closed:raise RuntimeError('Native Metal backend is closed')
        if self.command_queue:self.command_queue.drain(self)
        if name=='last_error':return self.last_error
        if len(args)!=len(kinds):raise ValueError('Native Metal argument count mismatch')
        if name in ('command_buffer_wait_until_completed','command_buffer_status') and args[0] in self.deferred_completed:
            # Completed by a queued wait: ordered before every later row, failure fatal at the next reply barrier.
            return True if name=='command_buffer_wait_until_completed' else 4
        if name in ('command_buffer_wait_until_completed','command_buffer_status') and args[0] in self.completed_commands:
            # Completion is monotonic for this owned command buffer. Drain
            # deferred errors first; never infer completion from submission.
            self.flush('observed_completion')
            return True if name=='command_buffer_wait_until_completed' else 4
        if name=='command_buffer_commit':self.completed_commands.discard(args[0]);self.committed_commands.add(args[0]);self.deferred_completed.discard(args[0])
        if name=='buffer_contents' and args[0] in self.backings:return self.backings[args[0]].address
        self.sync_inputs(name,args)
        if self.payload_bytes>8*1024*1024 or len(self.pending)>2048:self.flush('queue_bound')
        encoded=[self.argument(name,i,kind,value,args) for i,(kind,value) in enumerate(zip(kinds,args))]
        row=dict(call=name,abi=[type_tag(result),list(map(type_tag,kinds))],args=encoded)
        if self.native_window_request is not None:
            if name!='texture_get_bytes':raise ValueError('Native window request is not a texture readback')
            row['native_window']=self.native_window_request
        identity=None
        if name in RETURNS:
            identity=self.next_handle;self.next_handle+=1;row['result_handle']=identity
            if len(self.handles)>=65536:raise ValueError('Native Metal live resource count exceeds 65536')
        if (name=='render_encoder_new' and self.defer_encoders or
                name in PENDING_RESOURCES and self.defer_resources):
            # A pending resource is a command-stream identity, never a claimed
            # native allocation. Refusal is fatal at the next reply barrier.
            parent={'render_encoder_new':'command_buffer','command_buffer_new':'queue'}.get(name,'device')
            if self.kinds.get(args[0])!=parent:raise ValueError(f'Pending {name} requires an owned {parent}')
            row['require_result']=True
            self.write(row);self.handles[identity]=identity;self.kinds[identity]=RETURNS[name]
            return identity
        self.write(row)
        if name=='command_buffer_wait_until_completed' and self.defer_waits and not self.synchronous_waits and args[0] in self.committed_commands:
            row['deferred_wait']=True;self.deferred_waits+=1
            self.completed_commands.add(args[0]);self.deferred_completed.add(args[0])  # ordered: later rows run after this wait
            return True
        if name=='command_buffer_commit' and self.defer_submits:
            # Metal commit is asynchronous. Queue submission in stream order;
            # its real failure is checked before the next wait/query/readback
            # reply. Queuing never marks the command buffer completed.
            row['deferred_submit']=True
            return True
        if name in ASYNC:
            if name=='render_encoder_end':self.handles.pop(args[0]);self.kinds.pop(args[0],None)
            elif name.endswith('_release'):self.retire(args[0])
            return True if result is c.c_bool else None
        if self.native_window_request is not None and self.async_readback:
            return LazyNativeFrame(self,self.send_without_reply('native_readback'),self.native_window_request)
        reply=self.flush(name);answer=reply.get('result')
        if self.native_window_request is not None:
            from arm64_native_present import NativeFrame
            if answer is not True:raise RuntimeError('Actual native GPU readback failed')
            frame=NativeFrame.verified_reply(self.native_window_request,reply.get('native_frame'),reply['blobs'])
            self.native_readbacks+=1
            if frame.sampled_pixels_verified:self.native_pixel_samples+=1;self.native_sample_bytes+=len(frame)
            return frame
        if (name=='command_buffer_wait_until_completed' and answer is True or
                name=='command_buffer_status' and answer==4):
            self.completed_commands.add(args[0])
        if identity is not None:
            if answer:
                self.handles[identity]=identity;self.kinds[identity]=RETURNS[name]
                if RETURNS[name]=='buffer':
                    group=self.groups[args[0]] if name=='buffer_clone' else BufferGroup()
                    self.groups[identity]=group;group.aliases.add(identity)
                    if group.backing is not None:
                        self.backings[identity]=group.backing
                        if self.command_queue:self.command_queue.buffer(identity,group.backing)
                if name=='buffer_new_linear_texture':self.dependencies[identity]=(self.groups[args[0]],)
                if name=='texture_new_view':self.dependencies[identity]=self.dependencies.get(args[0],())
                return identity
            return None
        if name in ENCODER_ENDS:
            self.retire(args[0])
        if name=='buffer_contents':
            if not answer:return None
            data=reply['blobs'][reply['memory_blob']]
            if self.mirror_bytes+len(data)>256*1024*1024:raise ValueError('Native Metal CPU mirrors exceed 256 MiB')
            backing=Backing(data);group=self.groups[args[0]];group.backing=backing
            for alias in group.aliases:
                self.backings[alias]=backing
                if self.command_queue:self.command_queue.buffer(alias,backing)
            self.mirror_bytes+=len(data)
            return backing.address
        for index,blob in reply.get('outputs',[]):
            data=reply['blobs'][blob]
            if len(data)!=encoded[index]['out']:raise ValueError('Native Metal output length mismatch')
            c.memmove(pointer(args[index]),c.addressof(c.c_ubyte.from_buffer(data)),len(data))
        return answer

    def retire(self,identity):
        """Drop local ownership at the ordered release, without a needless reply."""
        self.handles.pop(identity,None);self.kinds.pop(identity,None)
        if self.command_queue:self.command_queue.forget_buffer(identity)
        self.completed_commands.discard(identity);self.committed_commands.discard(identity);self.deferred_completed.discard(identity)
        self.backings.pop(identity,None)
        group=self.groups.pop(identity,None)
        if group is not None:
            group.aliases.discard(identity)
            if not group.aliases and group.backing is not None and not any(group in value for value in self.dependencies.values()):
                self.mirror_bytes-=len(group.backing.data)
        dependencies=self.dependencies.pop(identity,())
        for parent in dependencies:
            if not parent.aliases and parent.backing is not None and not any(parent in value for value in self.dependencies.values()):
                self.mirror_bytes-=len(parent.backing.data)

    def close(self):
        if self.closed:return
        try:
            if not self.failed:self.flush()
        finally:
            self.closed=True;self.peer.close()
            if self.command_queue:self.command_queue.close()


class RemoteExecutor(Replay):
    def __init__(self,native,loader,cache,frame_presenter=None,profile=False,dispatcher=None):
        super().__init__('.',native,loader,cache);self.payloads=[]
        self.frame_presenter=frame_presenter
        self.profile=profile;self.timings={}
        if frame_presenter is not None:frame_presenter.profile=profile
        self.dispatcher=dispatcher
        self.command_queues={};self.last_completed_queue=None;self.render_target_queues={};self.command_targets={}

    def measure(self,name,started):
        elapsed=time.perf_counter_ns()-started
        entry=self.timings.setdefault(name,[0,0,0])
        entry[0]+=1;entry[1]+=elapsed;entry[2]=max(entry[2],elapsed)

    def blob(self,node):
        index=node['blob'];size=node['size']
        if type(index) is not int or not 0<=index<len(self.payloads):raise ValueError('Native Metal payload identity is invalid')
        data=self.payloads[index]
        if len(data)!=size:raise ValueError('Native Metal payload size mismatch')
        return data

    def argument(self,node,tag,keep,depth=0):
        if 'blob' in node and not node.get('patches'):
            data=self.blob(node)
            if not data:
                buffer=c.create_string_buffer(1);keep.append(buffer);return buffer
            address=c.addressof(c.c_ubyte.from_buffer(data))
            return c.cast(c.c_void_p(address),c.c_char_p) if tag=='string' else c.c_void_p(address)
        return super().argument(node,tag,keep,depth)

    def execute(self,request,payloads):
        rows=request.get('calls')
        if not isinstance(rows,list) or not 1<=len(rows)<=65536:raise ValueError('Invalid native Metal batch')
        self.payloads=payloads;outputs=[];answer=None;reply={}
        for row in rows:
            if 'native_queue' in row:
                packet=row['native_queue']
                if self.dispatcher is None or packet.get('version')!=2:raise ValueError('Native binary drawing dispatcher unavailable')
                started=time.perf_counter_ns() if self.profile else 0
                self.dispatcher.run(bytes(self.blob(packet['commands'])),bytes(self.blob(packet['payload'])),packet['count'])
                if self.profile:self.measure('native_binary_drawing_batch',started)
                continue
            if 'buffer_write' in row:
                handle=self.handles[row['buffer_write']];data=self.blob(row['data']);offset=row['offset']
                size=self.length(handle);destination=self.contents(handle)
                if not destination or row['total_size']!=size or offset<0 or offset+len(data)>size:raise ValueError('Native Metal buffer update is out of bounds')
                if data:c.memmove(destination+offset,c.addressof(c.c_ubyte.from_buffer(data)),len(data))
                continue
            name=row['call'];abi=row['abi'];fn=self.function(name,abi)
            native_window=row.get('native_window')
            if native_window is not None:
                from arm64_native_present import validate_metadata
                size=validate_metadata(native_window)
                if name!='texture_get_bytes' or self.frame_presenter is None:raise ValueError('Native GPU presentation is not available')
                nodes=row['args']
                if len(nodes)!=12 or nodes[1].get('out')!=size:raise ValueError('Native GPU presentation readback size is invalid')
                values=[node.get('value') for node in nodes[2:]]
                expected=[native_window['stride'],0,0,0,0,native_window['width'],native_window['height'],1,0,0]
                if values!=expected:raise ValueError('Native GPU presentation region differs from its actual target')
            if row.get('deferred_submit') and name!='command_buffer_commit':raise ValueError('Invalid deferred submission operation')
            if row.get('deferred_wait') and name!='command_buffer_wait_until_completed':raise ValueError('Invalid deferred wait operation')
            if len(abi[1])!=len(row['args']):raise ValueError('Invalid native Metal argument count')
            keep=[];args=[self.argument(node,kind,keep) for node,kind in zip(row['args'],abi[1])]
            if name=='device_open_direct':args=[self.loader.encode(),None,None,self.cache.encode()]
            started=time.perf_counter_ns() if self.profile else 0
            answer=fn(*args)
            if self.profile:self.measure(name,started)
            if name=='render_encoder_new' and answer and getattr(self.frame_presenter,'gpu_enabled',False):
                queue_id=self.command_queues.get(row['args'][0]['handle'])
                if queue_id is None:raise ValueError('Native render encoder has no owned rendering queue')
                descriptor=c.string_at(args[1],648);count=struct.unpack_from('<I',descriptor)[0]
                if count>8:raise ValueError('Native color-attachment count exceeds descriptor')
                for index in range(count):
                    texture=struct.unpack_from('<Q',descriptor,8+72*index)[0]
                    if texture:
                        command_id=row['args'][0]['handle']
                        self.render_target_queues[texture]=(queue_id,command_id,False)
                        self.command_targets.setdefault(command_id,set()).add(texture)
            if name=='command_buffer_wait_until_completed' and answer is True or name=='command_buffer_status' and answer==4:
                command_id=row['args'][0]['handle'];self.last_completed_queue=self.command_queues.get(command_id)
                for texture in self.command_targets.get(command_id,()):
                    target=self.render_target_queues.get(texture)
                    if target is not None and target[:2]==(self.last_completed_queue,command_id):
                        self.render_target_queues[texture]=(self.last_completed_queue,command_id,True)
            if native_window is not None:
                if not answer:raise RuntimeError(f'Native GPU texture readback failed: {self.error()!r}')
                started=time.perf_counter_ns() if self.profile else 0
                if getattr(self.frame_presenter,'gpu_enabled',False):
                    queue_id=self.last_completed_queue
                    if queue_id not in self.handles or self.kinds.get(queue_id)!='queue':raise ValueError('GPU presentation has no owned completed rendering queue')
                    target=self.render_target_queues.get(args[0])
                    if target is None or target[0]!=queue_id:raise ValueError('GPU presentation queue did not render this actual target')
                    if not target[2]:raise ValueError('GPU target writing command has not completed')
                    proof,sample=self.frame_presenter.present(native_window,c.string_at(args[1],size),gpu_texture=args[0],gpu_queue=self.handles[queue_id])
                else:proof,sample=self.frame_presenter.present(native_window,c.string_at(args[1],size))
                if self.profile:self.measure('host_window_prepare',started)
                if sample is not None:proof['sample_blob']=len(outputs);outputs.append(sample)
                reply['native_frame']=proof
            if row.get('deferred_submit') or row.get('deferred_wait'):
                if not answer:raise RuntimeError(f'{name}: {self.error()!r}')
            if row.get('require_result'):
                if name not in PENDING_RESOURCES:raise ValueError('Unsupported pending native result')
                if not answer:raise RuntimeError(f'{name}: {self.error()!r}')
            if name.endswith('_release') or name in ENCODER_ENDS:
                identity=row['args'][0]['handle']
                if name=='command_buffer_release':
                    self.command_queues.pop(identity,None);self.command_targets.pop(identity,None)
                if name=='queue_release' and self.last_completed_queue==identity:self.last_completed_queue=None
                if name=='texture_release':self.render_target_queues.pop(args[0],None)
                if self.dispatcher:self.dispatcher.remove(identity,self.kinds.get(identity))
                self.handles.pop(identity);self.kinds.pop(identity,None)
            if name in ASYNC and abi[0]=='bool' and not answer:
                raise RuntimeError(f'{name}: {self.error()!r}')
            if 'result_handle' in row and answer:
                identity=row['result_handle']
                if identity in self.handles or len(self.handles)>=65536:raise ValueError('Invalid native Metal resource identity')
                self.handles[identity]=answer;self.kinds[identity]=RETURNS[name];answer=True
                if name=='command_buffer_new':self.command_queues[identity]=row['args'][0]['handle']
                if self.dispatcher:self.dispatcher.add(identity,self.handles[identity],self.kinds[identity])
            if name=='buffer_contents' and answer:
                size=self.length(args[0])
                if not 0<size<=64*1024*1024:raise ValueError('Native buffer CPU contents size is invalid')
                reply['memory_blob']=len(outputs);outputs.append(c.string_at(answer,size));answer=True
            for index,node in enumerate(row['args']):
                if 'out' in node:
                    if native_window is not None and index==1:continue
                    reply.setdefault('outputs',[]).append([index,len(outputs)])
                    # The view retains the native output buffer until the reply is sent.
                    outputs.append(memoryview(args[index]).cast('B'))
        reply['result']=answer
        message=self.error();reply['error']=message.decode('utf8','replace') if message else ''
        return reply,outputs
