"""Mach messages between guest tasks, each in its own host process. Opt-in: ProcessSupport(spawn_children=True).

Each kernel keeps its own port names. A right whose port lives in another task is a local proxy: a guest port with no
receive right that carries link and remote. Sending to it moves the message over a host socket, where the owner delivers it
through its normal queue, so the receiving thread, kqueue and trailer paths are the ordinary ones. Audit tokens are the
sender's own. Contract: xnu ipc_kmsg.c and ipc_right.c, for what a task sees; the transport is ours and no message is invented.

Not carried yet, and what happens: a voucher is dropped (the receiver sees none, recorded). A copied memory entry is carried by value;
bounded non-executable shared entries use live memfd pages and SCM_RIGHTS. Other kernel objects stop by name. A moved receive right with waiters or a port set stops by name. A full remote queue
does not hold the sender back. Notifications addressed to a port in another task are dropped.
"""
import array,os,pickle,select,socket,struct,time
from arm64_ipc import Message,Right

class Link:
    """The connection to one other task. proxies: their port name -> our proxy name. exported: our port name -> [send, send-once] held there."""
    # Wire framing is size + descriptor count + pickle, with actual descriptor
    # rights on the first byte. Use fresh cooperating processes after changing
    # this protocol; an old checkpoint is not a compatible running peer.
    # The WindowServer stand-in's pages for a connecting client. It makes them and never writes them after (read in arm64_windowserver.py), so a copy shows what sharing would. Each process has its own copy of the one a client may write, 'state-table control': nothing here reads a client's writes to it.
    UNCHANGING_SERVER_PAGES=('connection shared state','server state','server state extension','state-table control','state table','state-table extension')
    def __init__(self,world,sock,label):
        self.world=world;self.kernel=world.kernel;self.sock=sock;self.label=label;self.proxies={};self.exported={}
        self.inbox=b'';self.closed=False;sock.setblocking(False);self.outbox=[]
        self.outgoing_fds=[];self.incoming_fds=[];self.current_fds=();self.used_fds=set()
    # ----- bytes ---------------------------------------------------------------------------------------
    def send(self,*item):
        descriptors=self.outgoing_fds;self.outgoing_fds=[]
        try:
            if self.closed:return
            data=pickle.dumps(item,protocol=5)
            if len(data)>128*1024*1024 or len(descriptors)>256:raise ValueError('Task-link message exceeds its bound')
            # Queued, then written. A peer that does not read (paused, or busy) must not stop this task, which may be the one every other talks through: measured
            # 2026-11-30, one paused daemon stopped launchd_sim and with it the whole simulator. A peer that reads takes it all here; one that does not is waited
            # for once, for a second, and what is left goes out from poll().
            waiting=bool(self.outbox);self.outbox.append([struct.pack('<II',len(data),len(descriptors))+data,descriptors]);descriptors=[]
            if sum(len(d) for d,_ in self.outbox)>512*1024*1024:raise ValueError('Task-link outgoing queue exceeds its bound')
            self.flush(0 if waiting else self.SEND_WAIT)
        finally:
            for fd in descriptors:os.close(fd)
    SEND_WAIT=1.0
    def flush(self,wait=0):
        """Write what is queued, in order. Descriptor rights accompany the first byte of their message once, even after a partial write. True when nothing is left."""
        end=time.monotonic()+wait
        while self.outbox and not self.closed:
            # Keep draining a peer that is also sending.
            readable,writable,_=select.select([self.sock],[self.sock],[],max(0,min(end-time.monotonic(),wait)))
            if readable and not self.fill():break
            if writable:
                data,fds=self.outbox[0]
                try:count=self.sock.sendmsg([data],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',fds))]) if fds else self.sock.send(data)
                except BlockingIOError:count=0
                except OSError:self.closed=True;break
                if count:
                    for fd in fds:os.close(fd)
                    self.outbox[0]=[data[count:],[]]
                    if count==len(data):del self.outbox[0]
                    continue
            if time.monotonic()>=end:break
        if self.closed:
            for _,fds in self.outbox:
                for fd in fds:os.close(fd)
            self.outbox.clear()
        return not self.outbox
    def fill(self):
        try:
            chunk,controls,flags,_=self.sock.recvmsg(1<<20,socket.CMSG_SPACE(256*array.array('i').itemsize),getattr(socket,'MSG_CMSG_CLOEXEC',0))
        except BlockingIOError:return True
        except OSError:chunk=b''
        else:
            for level,kind,value in controls:
                if level!=socket.SOL_SOCKET or kind!=socket.SCM_RIGHTS:raise ValueError('Unexpected task-link ancillary data')
                received=array.array('i');received.frombytes(value[:len(value)-len(value)%received.itemsize]);self.incoming_fds.extend(received)
            if flags&socket.MSG_CTRUNC or len(self.incoming_fds)>4096:
                self.close_descriptors();raise ValueError('Task-link descriptor transfer exceeded its bound')
        if not chunk:self.closed=True;return False
        self.inbox+=chunk;return True
    def poll(self):
        if self.outbox:self.flush()
        while not self.closed and select.select([self.sock],[],[],0)[0]:
            if not self.fill():break
        while len(self.inbox)>=8:
            size,count=struct.unpack_from('<II',self.inbox)
            if size>128*1024*1024 or count>256:
                self.close_descriptors();raise ValueError('Invalid task-link frame bounds')
            if len(self.inbox)<8+size or len(self.incoming_fds)<count:break
            packet=self.inbox[8:8+size];self.inbox=self.inbox[8+size:]
            self.current_fds=self.incoming_fds[:count];del self.incoming_fds[:count];self.used_fds=set()
            try:
                item=pickle.loads(packet);getattr(self,'on_'+item[0])(*item[1:])
            finally:
                for fd in self.current_fds:os.close(fd)
                self.current_fds=();self.used_fds=set()
        if self.closed and self.inbox:
            self.close_descriptors();raise ValueError('Task-link ended with an incomplete frame')
        if self.closed and not self.inbox:self.world.lost(self)
    def close_descriptors(self):
        for fd in self.outgoing_fds+self.incoming_fds+[fd for _,fds in self.outbox for fd in fds]:os.close(fd)
        self.outbox=[]
        self.outgoing_fds=[];self.incoming_fds=[]
    def log(self,what,**fields):
        """With LUMENWING_LINK_LOG=1, each move of a receive right and each lost port, as a line in links.log of the task's live folder."""
        folder=os.environ.get('LUMENWING_CHILD_WATCH')
        if os.environ.get('LUMENWING_LINK_LOG')!='1' or not folder:return
        with open(os.path.join(folder,'links.log'),'a') as stream:stream.write(f"{time.strftime('%H:%M:%S')} {os.getpid()} {self.label} {what} "+' '.join(f'{k}={hex(v) if type(v) is int else v}' for k,v in fields.items())+'\n')
    # ----- rights leaving ------------------------------------------------------------------------------
    def export(self,right):
        """Right has been consumed by the sender, so transit_refs (and send_transit) already count it."""
        if right is None:return None
        k=self.kernel;name=right.name;port=k.ports[name]
        if port['kind']=='dead' and right.kind in (17,18):
            # The port died while this right was on its way: what arrives is MACH_PORT_DEAD, as for any right to a dead port.
            port['transit_refs']=port.get('transit_refs',0)-1
            if right.kind==17:port['send_transit']=port.get('send_transit',0)-1
            if port.get('urefs',0)<=0 and port['transit_refs']<=0:k.remove_port(name,port)
            return ('dead',)
        if right.kind==16:return self.export_receive(name,port)
        if right.kind not in (17,18):raise ValueError(f'Cross-task right kind {right.kind} is not implemented')
        if port.get('link') is self and port.get('remote') is not None:
            # It goes home: the proxy's own count stays until released; this in-transit copy ends here.
            port['transit_refs']-=1
            if right.kind==17:port['send_transit']-=1
            else:port['link_onces']-=1
            return ('yours',port['remote'],right.kind)
        if port['kind']=='memory_object' and right.kind==17 and ('snapshot' in port or port.get('role') in self.UNCHANGING_SERVER_PAGES or self.is_session_page(port)):return self.export_memory_copy(name,port)
        if port['kind']=='memory_object' and right.kind==17 and 'region' in port:return self.export_memory_shared(name,port)
        if port['kind']=='task_id_token' and right.kind==17:
            # A token only names the task that made it. Real SkyLight sends one when connecting to the WindowServer, from real iconservicesd or its agent. Using one, in any task, stops by name until something implements it, so the far side's copy names only where it came from.
            port['transit_refs']=port.get('transit_refs',0)-1;port['send_transit']=port.get('send_transit',0)-1
            if port['urefs']<=0 and port['transit_refs']<=0:self.kernel.remove_port(name,port)
            return ('token',)
        if port['kind']=='fileport' and right.kind==17: # fileport_makeport's right: the open file itself crosses, as its descriptor
            entry=port['entry'];fields={key:value for key,value in entry.items() if key not in ('handle','guard','knotes') and isinstance(value,(str,int,bool,bytes,type(None)))};index=None
            if entry.get('handle') is not None:index=len(self.outgoing_fds);self.outgoing_fds.append(os.dup(entry['handle'].fileno()))
            port['transit_refs']-=1;port['send_transit']-=1
            if port['urefs']<=0 and port['transit_refs']<=0:k.remove_port(name,port)
            return ('fileport',index,fields,type(entry.get('handle')).__name__,getattr(entry.get('handle'),'writer',False))
        if port['kind']=='task_name' and right.kind==17:
            # A task name right only names a task, so it crosses as that task's pid. First sent 2026-11-30 by the iOS UserEventAgent, its own.
            pid=port['pid'];port['transit_refs']=port.get('transit_refs',0)-1;port['send_transit']=port.get('send_transit',0)-1
            if port['urefs']<=0 and port['transit_refs']<=0 and k.__dict__.get('task_name_port')!=name:k.remove_port(name,port)
            return ('task_name',pid)
        if port['kind'] not in ('guest','service'):raise ValueError(f"Cross-task transfer of a {port['kind']} right is not implemented, for {name:#x}: role {port.get('role')!r}, size {port.get('size')}, fields {sorted(port)}, kind {right.kind}, sending to {self.label!r}")
        self.exported.setdefault(name,[0,0])[right.kind==18]+=1
        return ('mine',name,right.kind)
    @staticmethod
    def is_session_page(port):
        """The LaunchServices stand-in's session page. It does change: the front application at +80 and a change count at +32. A child's copy keeps the values from when it connected and sees no later change. First asker: real iconservicesd or its agent, faceless, which inferred to be harmless; a child that needs the live values would need truly shared pages. Logged on each copy."""
        role=str(port.get('role'));return role.startswith('launchservices session ') and role.endswith(' info page')
    def export_memory_copy(self,name,port):
        """A copied named entry, MAP_MEM_VM_COPY: its bytes were fixed when it was made and nothing writes them, so carrying them is what sharing the object would show. The receiver gets its own object. Measured asker: real libxpc's large data values, for real IconServices."""
        k=self.kernel;port['transit_refs']=port.get('transit_refs',0)-1;port['send_transit']=port.get('send_transit',0)-1
        fields={key:port[key] for key in ('snapshot','size','data_offset','protection') if key in port}
        if 'snapshot' not in fields:
            import ctypes
            fields['snapshot']=ctypes.string_at(port['region'].address+port.get('region_shift',0),port['size']);fields['data_offset']=0
        fields['role']=f"{port.get('role','memory entry')}, from another task"
        if port['urefs']<=0 and port['transit_refs']<=0:k.remove_port(name,port)
        k.record(dict(kind='task-link',action='memory entry copied',bytes=len(fields['snapshot']),role=port.get('role')))
        return ('memory',fields)
    def export_memory_shared(self,name,port):
        k=self.kernel;host=port['region']
        if port['protection']&4:raise ValueError('Cross-task executable memory sharing is not implemented')
        for base,(region,_) in k.hosts.items():
            if region is host and any(first<=base<=last and protection&4 for first,last,protection in k.machine.mem_regions()):
                raise ValueError('Cross-task shared backing has an executable alias')
        fields={key:port[key] for key in ('size','data_offset','protection','region_shift') if key in port}
        fields.update(backing_size=len(host.region),role=port.get('role','shared memory entry')+', from another task')
        fd=os.dup(host.ensure_shared_fd());index=len(self.outgoing_fds);self.outgoing_fds.append(fd)
        port['transit_refs']-=1;port['send_transit']-=1
        if port['urefs']<=0 and port['transit_refs']<=0:k.remove_port(name,port)
        k.record(dict(kind='task-link',action='memory entry shared',bytes=fields['size'],backingBytes=fields['backing_size']))
        return ('shared-memory-fd',index,fields)
    def export_receive(self,name,port):
        """MOVE_RECEIVE: this name becomes a proxy for the port's new home. Until the new name is known, sends to it wait in held."""
        k=self.kernel;state=k.ipc_ports[name];self.log('receive right leaves',name=name,queued=len(state['queue']))
        if port['kind']!='guest' or state['waiters'] or port.get('sets') or port.get('link'):
            raise ValueError(f'Cross-task move of receive right {name:#x} with waiters or a port set is not implemented')
        port['transit_refs']-=1;port.pop('in_transit',None)
        # What already waits in the port travels with the right, in order, as xnu moves a port with its queue: a client may send to a launched service before it checks in.
        # It travels inside the right: the old home may be gone before the new one answers (measured 2026-11-30: launchd_sim's holding tank returns the
        # service port and exits, and SimLaunchHost's waiting message used to end with it).
        # A connection port in a waiting check-in is labelled with this very service, whose new name is not known yet: 'moving' stands for it.
        outer=self.__dict__.get('moving');self.moving=name
        try:queued=[self.pack(message) for message in state['queue']];state['queue'].clear()
        finally:self.moving=outer
        # xnu keeps ip_pdrequest and ip_nsrequest in the port, so a moved right carries them: they fire when the new owner destroys the right or its last sender goes, not here. Measured asker: a client of real lsd, whose moved right held a port-destroyed request.
        requests={key:self.export(port.pop(key)) for key in ('pdrequest','nsrequest') if port.get(key)}
        if 'nsrequest' in requests:requests['nssync']=port.pop('nssync',0)
        if 'pdrequest' in requests:port['request_moved']=True
        port.update(link=self,remote=None,held=[],link_sends=1,link_onces=port.get('send_once',0))
        self.exported.pop(name,None)
        # A connection port's label names its service, in the new home's names when the service lives there.
        service=k.ports.get(port.get('service_parent')) or {}
        return ('moved',name,state['qlimit'],port.get('make_send_count',0),'moving' if outer is not None and port.get('service_parent')==outer else service.get('remote') if service.get('link') is self else None,requests,queued)
    def forward(self,name,port,message):
        """Called in place of delivery when the destination is a proxy."""
        if port.get('remote') is None:port['held'].append(message);return
        if message.destination_type==18:port['link_onces']-=1
        try:self.send('msg',port['remote'],self.pack(message))
        finally:
            for fd in self.outgoing_fds:os.close(fd)
            self.outgoing_fds=[]
    def pack(self,message):
        """A message as it crosses the link, its rights exported."""
        if message.voucher:
            self.kernel.ports[message.voucher.name]['transit_refs']-=1
            self.kernel.record(dict(kind='task-link',action='voucher not carried',id=message.id))
        descriptors=[]
        for d in message.descriptors:
            if d.get('kind')=='ool':descriptors.append(dict(kind='ool',data=d['data']))
            else:descriptors.append(dict(kind='port',token=self.export(d['right']),dead=d.get('dead',False)))
        return dict(bits=message.bits,id=message.id,body=bytes(message.body),aux=bytes(message.auxiliary),audit=bytes(message.sender_audit),
                    destination_type=message.destination_type,reply=self.export(message.reply),descriptors=descriptors)
    def unpack(self,target,fields):
        reply=self.bring(fields['reply']);descriptors=[]
        for d in fields['descriptors']:
            if d['kind']=='ool':descriptors.append(dict(kind='ool',data=d['data'],right=None));continue
            right=self.bring(d['token']);descriptors.append(dict(kind='port',name=right.name if right else 0,disposition=right.kind if right else d.get('disposition',17),right=right,dead=d.get('dead',False) or d['token']==('dead',)))
        return Message(fields['bits'],target,reply.name if reply else 0,None,fields['id'],fields['body'],descriptors,reply,fields['destination_type'],fields['audit'],auxiliary=fields['aux'])
    def sweep(self):
        """A proxy with no rights left: the owner stops counting them. A sender's message is always forwarded before this runs, so no-senders cannot overtake it."""
        k=self.kernel
        for remote,name in list(self.proxies.items()):
            port=k.ports.get(name)
            if port is None or port.get('link') is not self:counts=(port or {}).get('link_sends',0),(port or {}).get('link_onces',0)
            elif port['urefs']>0 or port.get('send_once',0)>0 or port.get('transit_refs',0)>0:continue
            else:counts=port.get('link_sends',0),port.get('link_onces',0);k.remove_port(name,port)
            del self.proxies[remote]
            self.send('release',remote,*counts)
    # ----- rights arriving -----------------------------------------------------------------------------
    def bring(self,token):
        if token is None:return None
        k=self.kernel;form=token[0]
        if form=='yours':
            _,name,kind=token;port=k._port(name)
            if port is None or kind==18:
                held=self.exported.get(name)
                if held and kind==18:held[1]-=1 # The send-once came home; its transit count now belongs to the arriving right.
                return Right(name,kind,kind)
            port['transit_refs']=port.get('transit_refs',0)+1
            port['send_transit']=port.get('send_transit',0)+1
            return Right(name,17,17)
        if form=='moved':return self.bring_receive(*token[1:])
        if form=='token':
            name=k.new_port('task_id_token',from_task=self.label);port=k.ports[name]
            port['urefs']=0;port['transit_refs']=1;port['send_transit']=1
            return Right(name,17,17)
        if form=='dead':return None
        if form=='fileport':
            _,index,fields,kind,writer=token;handle=None
            if index is not None:
                if type(index) is not int or not 0<=index<len(self.current_fds):raise ValueError('Invalid fileport descriptor index')
                fd=os.dup(self.current_fds[index]);self.used_fds.add(index)
                if kind=='SocketHandle':
                    from arm64_sockets import SocketHandle
                    handle=SocketHandle(socket.socket(fileno=fd))
                elif kind=='HostPipeEnd':
                    from arm64_mach import HostPipeEnd
                    handle=HostPipeEnd(fd,writer)
                else:handle=os.fdopen(fd,'r+b' if fields.get('writable') else 'rb',buffering=0)
            name=k.new_port('fileport',entry=dict(fields,handle=handle));port=k.ports[name]
            port['urefs']=0;port['transit_refs']=1;port['send_transit']=1
            return Right(name,17,17)
        if form=='task_name':
            # One name port per task here, as a Mac has one; what it is used for later stops by name if it needs the other task.
            pid=token[1];names=k.__dict__.setdefault('foreign_task_names',{});name=names.get(pid) if pid!=k.guest_pid else k.__dict__.get('task_name_port')
            if name is None or (k.ports.get(name) or {}).get('kind')!='task_name':
                name=k.new_port('task_name',pid=pid,**({'task':k.SELF} if pid==k.guest_pid else {}));k.ports[name]['urefs']=0
                if pid==k.guest_pid:k.task_name_port=name
                else:names[pid]=name
            port=k.ports[name];port['transit_refs']=port.get('transit_refs',0)+1;port['send_transit']=port.get('send_transit',0)+1
            return Right(name,17,17)
        if form=='memory':
            name=k.new_port('memory_object',**token[1]);port=k.ports[name]
            port['urefs']=0;port['transit_refs']=1;port['send_transit']=1
            return Right(name,17,17)
        if form=='shared-memory-fd':
            from arm64_mach import HostRegion
            _,index,fields=token
            if type(index) is not int or not 0<=index<len(self.current_fds) or index in self.used_fds:raise ValueError('Invalid shared-memory descriptor index')
            span=fields.get('backing_size');shift=fields.get('region_shift',0);size=fields.get('size');protection=fields.get('protection');data_offset=fields.get('data_offset',0)
            if any(type(v) is not int for v in (span,shift,size,protection,data_offset)) or shift<0 or size<=0 or shift%k.PAGE or size%k.PAGE or shift+size>span or protection&~3 or not 0<=data_offset<k.PAGE:
                raise ValueError('Invalid shared-memory entry extent or protection')
            regions={id(p['region']):p['region'] for p in k.ports.values() if p.get('entry_region_ref') and 'region' in p}
            if sum(len(r.region) for r in regions.values())+span>256*1024*1024:raise ValueError('Shared memory entries exceed256MiB aggregate bound')
            region=HostRegion.from_shared_fd(self.current_fds[index],span);self.used_fds.add(index)
            name=k.new_port('memory_object',region=region,region_shift=shift,size=size,protection=protection,data_offset=data_offset,role=fields['role'],entry_region_ref=(region,0,span))
            port=k.ports[name];port['urefs']=0;port['transit_refs']=1;port['send_transit']=1
            return Right(name,17,17)
        _,remote,kind=token
        name=self.proxies.get(remote)
        if name is None:
            name=k.new_port('guest',receive=False,send=False,link=self,remote=remote,link_sends=0,link_onces=0,transit_refs=0,send_transit=0);k.ports[name]['urefs']=0
            k._port(name);self.proxies[remote]=name
        port=k.ports[name];port['transit_refs']+=1
        if kind==17:port['send_transit']+=1;port['link_sends']+=1
        else:port['link_onces']+=1
        return Right(name,kind,kind)
    def bring_receive(self,remote,qlimit,make_send_count,service=None,requests=(),queued=()):
        k=self.kernel;name=self.proxies.pop(remote,None);self.log('receive right arrives',remote=remote,known=name)
        if name is not None:
            port=k.ports[name]
            for field in ('link','remote'):port.pop(field,None)
            self.exported.setdefault(name,[0,0])[0]+=port.pop('link_sends',0);self.exported[name][1]+=port.pop('link_onces',0)
        else:
            name=k.new_port('guest',receive=False,send=False);k.ports[name]['urefs']=0;k._port(name);port=k.ports[name]
        # The old home's proxy holds one send until it lets go, so no-senders waits for it.
        self.exported.setdefault(name,[0,0])[0]+=1
        port['send_transit']=port.get('send_transit',0)+1
        port['transit_refs']=port.get('transit_refs',0)+2 # That hold, and the right arriving now.
        port['make_send_count']=make_send_count;k.ipc_ports[name]['qlimit']=qlimit
        if service=='moving':service=self.__dict__.get('arriving')
        if service is not None:port['service_parent']=service
        for key,value in dict(requests).items():port[key]=value if key=='nssync' else self.bring(value)
        self.send('bind',remote,name)
        outer=self.__dict__.get('arriving');self.arriving=name
        try:
            for fields in queued:k._enqueue(name,self.unpack(name,fields)) # what was waiting in the port, in order, ahead of anything sent since
        finally:self.arriving=outer
        return Right(name,16,16)
    # ----- wire events ---------------------------------------------------------------------------------
    def on_msg(self,target,fields):
        k=self.kernel;port=k._port(target);message=self.unpack(target,fields)
        if fields['destination_type']==18:
            held=self.exported.get(target)
            if held:held[1]-=1
            if port is not None:port['transit_refs']=port.get('transit_refs',0)-1
        if port is None or port['kind']=='dead':
            self.log('MESSAGE DROPPED',id=fields['id'],target=target);k.record(dict(kind='task-link',action='message to a dead port dropped',id=fields['id'],target=hex(target)));return
        if port.get('link') is not None:port['link'].forward(target,port,message)
        elif port['kind']=='service':k._service(port,target,message)
        else:k._enqueue(target,message)
    def on_release(self,name,sends,onces):
        k=self.kernel;port=k.ports.get(name);held=self.exported.get(name)
        if held:
            held[0]-=sends;held[1]-=onces
            if held==[0,0]:del self.exported[name]
        if port is None:return
        port['send_transit']=port.get('send_transit',0)-sends
        port['transit_refs']=port.get('transit_refs',0)-sends-onces
        k._check_no_senders(name)
    def on_bind(self,old,new):
        port=self.kernel.ports.get(old);self.log('bind',old=old,new=new,kind=(port or {}).get('kind'))
        if port is None:return
        port['remote']=new;self.proxies[new]=old
        for message in port.pop('held',[]):self.forward(old,port,message)
    def on_execed(self,pid):self.note_child(pid,0x20000000)
    def on_forked(self,pid):self.note_child(pid,0x40000000)
    def note_child(self,pid,note):
        kqueue=getattr(self.kernel,'kqueue',None)
        if kqueue is not None:kqueue.child_event(pid,note)
    def on_dead(self,remote):
        name=self.proxies.pop(remote,None)
        if name is not None:self.proxy_died(name)
    def proxy_died(self,name):
        """The real port is gone: what this task holds is a dead name, and a dead-name request fires. xnu ipc_port_dnnotify."""
        k=self.kernel;port=k.ports.get(name)
        if port is None:return
        for field in ('link','remote','held'):port.pop(field,None)
        # xnu would hand the right to the port-destroyed request when its owner dies. The right, its queue and the request were all in the process that ended, so here it dies. Not measured as needed; recorded where it happens.
        if port.pop('request_moved',None):k.record(dict(kind='task-link',action='moved right with a port-destroyed request died with its task, not handed back',name=hex(name)))
        request=port.pop('request',None);port.update(kind='dead',receive=False,send=False)
        if request:k._fire_request(request['right'],72,name)

class TaskWorld:
    """The links of one kernel. Adds polling at trap entry and while every thread is idle; a run with no world pays nothing."""
    IDLE_SLICE=0.02
    def __init__(self,kernel):
        self.kernel=kernel;self.links=[];k=kernel
        kernel.task_world=self
        expire=k._expire;idle=k.expire_earliest_deadline;remove=k.remove_port
        def poll_then_expire():
            self.poll();expire()
        def poll_when_idle():
            live=[link for link in self.links if not link.closed]
            if not live:return idle()
            # Measured, r78: with a real service alive beside real Xcode, this wait was the only idle path, and a click sat in the input folder unread.
            if os.environ.get('LUMENWING_INPUT_DIR'):
                from arm64_window_input import poll_input
                if poll_input(k):return
            elif os.environ.get('LUMENWING_CHILD_WATCH') and hasattr(k,'poll_child_watch'):k.poll_child_watch()
            now=time.monotonic_ns();waits=[t.deadline for t in k.threads.values() if t.state=='blocked' and t.deadline is not None]
            timer=k.timers.next_deadline()
            if timer is not None:waits.append(timer)
            soonest=min(waits) if waits else None
            if soonest is not None and soonest<=now:return idle()
            budget=k.idle_budget_end
            if budget is not None and now>budget:raise ValueError('Run time budget ended while every thread was idle, waiting for another task')
            pause=self.IDLE_SLICE if soonest is None else min(self.IDLE_SLICE,(soonest-now)/1e9)
            import arm64_sockets
            select.select([link.sock for link in live]+arm64_sockets.descriptors(k),[link.sock for link in live if link.outbox],[],pause)
            self.poll()
        def remove_and_tell(name,port):
            had_receive=port.get('receive');result=remove(name,port)
            # A port-destroyed request kept the port alive: its proxies still lead to it.
            if had_receive and not port.get('in_transit') and not port.get('link'):
                for link in self.links:
                    if name in link.exported:
                        link.log('receive right destroyed',name=name);link.send('dead',name);del link.exported[name]
            return result
        k._expire=poll_then_expire;k.expire_earliest_deadline=poll_when_idle;k.remove_port=remove_and_tell
    def add(self,sock,label):
        link=Link(self,sock,label);self.links.append(link);return link
    def poll(self):
        for link in list(self.links):
            link.poll()
            if not link.closed:link.sweep()
        process=self.kernel.__dict__.get('process_support')
        if process is not None:process.poll_children()
        import arm64_sockets;arm64_sockets.poll(self.kernel)
    def lost(self,link):
        """The other task's process ended: every right into it is dead, and every right it held is released."""
        if link not in self.links:return
        self.links.remove(link);k=self.kernel;link.close_descriptors();link.sock.close()
        for name in list(link.proxies.values()):link.proxy_died(name)
        link.proxies.clear()
        for name,(sends,onces) in list(link.exported.items()):
            port=k.ports.get(name)
            if port is None:continue
            port['send_transit']=port.get('send_transit',0)-sends
            port['transit_refs']=port.get('transit_refs',0)-sends-onces
            k._check_no_senders(name)
        link.exported.clear()
        k.record(dict(kind='task-link',action='other task ended',label=link.label))
    def carry(self):
        """This task execs in place. As xnu's ipc_task_reset, its port space ends: rights it held are released and ports it received on die, except its
        bootstrap port and the rights only passing through it (a child's inherited bootstrap port is a proxy here). What the next image's kernel needs."""
        k=self.kernel;self.poll()
        for link in self.links:
            if not link.flush(30):raise ValueError('exec while another task does not read its messages is not implemented')
        bootstrap=k.special_ports.get(4);boot=k.ports.get(bootstrap)
        if bootstrap and (boot is None or boot.get('link') is None):raise ValueError('exec of a task holding its own bootstrap server is not implemented')
        passing={name for link in self.links for name in link.exported if (k.ports.get(name) or {}).get('link') is not None}
        registered=[name if (k.ports.get(name) or {}).get('link') is not None else 0 for name in k.__dict__.get('registered_ports',())]
        for link in self.links:link.log('exec',exported=[hex(n) for n in link.exported],proxies={hex(a):hex(b) for a,b in link.proxies.items()},passing=[hex(n) for n in passing])
        keep=passing|({bootstrap} if bootstrap else set())|{name for name in registered if name}
        for name in keep:
            if k.ports[name].get('remote') is None or k.ports[name].get('held'):raise ValueError('exec while a moved receive right is still being bound is not implemented')
        links=[];ports={}
        for name in keep:
            port=k.ports[name];sends=sum(l.exported.get(name,[0,0])[0] for l in self.links);onces=sum(l.exported.get(name,[0,0])[1] for l in self.links)
            ports[name]=dict(owner=self.links.index(port['link']),remote=port['remote'],link_sends=port.get('link_sends',0),link_onces=port.get('link_onces',0),sends=sends,onces=onces)
        for link in self.links:
            for name in [n for n in link.exported if n not in keep]:
                link.send('dead',name);del link.exported[name]
            for remote,name in list(link.proxies.items()):
                if name in keep:continue
                port=k.ports.get(name) or {}
                link.send('release',remote,port.get('link_sends',0),port.get('link_onces',0));del link.proxies[remote]
            links.append(dict(sock=link.sock,label=link.label,inbox=link.inbox,fds=link.incoming_fds,proxies=dict(link.proxies),exported={n:list(v) for n,v in link.exported.items()},closed=link.closed))
        k.record(dict(kind='task-link',action='exec: links carried',links=len(links),kept=[hex(n) for n in keep]))
        return dict(links=links,ports=ports,bootstrap=bootstrap,registered=registered,next_port=k.next_port)
    def restore(self,state):
        k=self.kernel
        k.next_port=max(k.next_port,state['next_port']) # names of the old image are not reused: a message already on its way to one finds nothing
        for entry in state['links']:
            link=self.add(entry['sock'],entry['label']);link.inbox=entry['inbox'];link.incoming_fds=entry['fds'];link.proxies=entry['proxies'];link.exported=entry['exported'];link.closed=entry['closed']
        for name,entry in state['ports'].items():
            boot=name==state['bootstrap'] or name in state['registered']
            k.ports[name]=dict(kind='guest',urefs=1 if boot else 0,receive=False,send=boot,link=self.links[entry['owner']],remote=entry['remote'],link_sends=entry['link_sends'],link_onces=entry['link_onces'],
                               transit_refs=entry['sends']+entry['onces'],send_transit=entry['sends'])
            k._port(name)
        if state['bootstrap']:k.special_ports[4]=state['bootstrap']
        k.registered_ports=state['registered']
    def close_sockets(self):
        """In a forked child: these belong to the parent's kernel."""
        for link in self.links:link.close_descriptors();link.sock.close()
        self.links=[]
