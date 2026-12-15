"""Single-task Mach message queues, rights and scheduler-backed receives.

Contracts: XNU mach/message.h, ipc_kmsg.c and ipc_mqueue.c. No Mach daemon,
notification or reply is invented.
Service handlers run as virtual kernel services, not guest user processes.
"""
import guest_clock as guest_time
import collections,os,struct,time
from dataclasses import dataclass,field
from unicorn import UcError,arm64_const as regs
_XREG=tuple(getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(29))+(regs.UC_ARM64_REG_X29,regs.UC_ARM64_REG_X30)  # register ids, looked up once
from arm64_reg_batch import read_x  # X0..Xn in one uc_reg_read_batch call
from arm64_threads import ThreadedMachVM

SUCCESS=0;SEND_INVALID_DATA=0x10000002;SEND_INVALID_DEST=0x10000003
SEND_TIMED_OUT=0x10000004;SEND_TOO_SMALL=0x10000008;SEND_INVALID_RIGHT=0x1000000a
RCV_INVALID_NAME=0x10004002;RCV_TIMED_OUT=0x10004003;RCV_TOO_LARGE=0x10004004
RCV_INVALID_DATA=0x10004008;RCV_PORT_DIED=0x10004009
BLOCKED=object()
PORT_DISPOSITIONS={16:16,17:17,18:18,19:17,20:17,21:18}
PORT_TYPE_MASK=0x1dc00
EXCEPTION_PORT_TYPE=0x8000

class InvalidDescriptorRight(ValueError):
    pass

def _message_ports(message):
    for descriptor in message.descriptors:
        if descriptor.get('kind')=='ool_ports':yield from descriptor['ports']
        elif descriptor.get('right') is not None or descriptor.get('dead'):yield descriptor

class _ReceiveWaiters(collections.deque):
    """Index only ports with receivers, retaining port and receiver FIFO order."""
    def __init__(self,kernel,ordinal,values=()):
        super().__init__(values);self.kernel=kernel;self.ordinal=ordinal;self._sync()
    def _sync(self):
        if self:self.kernel.ipc_waiter_states[self.ordinal]=self
        else:self.kernel.ipc_waiter_states.pop(self.ordinal,None)
    def append(self,value):super().append(value);self._sync()
    def appendleft(self,value):super().appendleft(value);self._sync()
    def popleft(self):
        value=super().popleft();self._sync();return value
    def pop(self):
        value=super().pop();self._sync();return value
    def remove(self,value):super().remove(value);self._sync()
    def clear(self):super().clear();self._sync()
    def extend(self,values):
        try:super().extend(values)
        finally:self._sync()
    def extendleft(self,values):
        try:super().extendleft(values)
        finally:self._sync()

@dataclass
class Right:
    name:int
    kind:int # PORT_RECEIVE16, PORT_SEND17, PORT_SEND_ONCE18 after copyout.
    source:int

@dataclass
class Message:
    bits:int
    remote:int
    local:int
    voucher:int
    id:int
    body:bytes
    descriptors:list=field(default_factory=list)
    reply:object=None
    destination_type:int=17
    sender_audit:bytes=b''
    arrival:int=0
    auxiliary:bytes=b''
    dead_reply_kind:int=0

class IPCKernel(ThreadedMachVM):
    IPC_VERSION=1
    BSD_SYSCALLS=ThreadedMachVM.BSD_SYSCALLS|{0,180,191,329,334,347,357,410,423,433,434,499}
    PORT_FLAGS=ThreadedMachVM.PORT_FLAGS|0x800|EXCEPTION_PORT_TYPE|0x10000
    def port_construct(self,task,options,context,pointer):
        if task!=self.SELF:return 16
        flags=struct.unpack('<I',bytes(self.read(options,4)))[0]
        port_type=flags&PORT_TYPE_MASK
        if flags&EXCEPTION_PORT_TYPE and port_type!=EXCEPTION_PORT_TYPE:return 4
        service=None
        if port_type==0x800:
            service=struct.unpack('<I',bytes(self.read(options+8,4)))[0]
            if not service:return 4 # mach_port_construct rejects a null service name.
            if service!=0xfffffffe:
                parent=self.ports.get(service)
                # A client labels its connection port with a send right to the service it talks to; a daemon its own with its checked-in receive
                # right (measured 2026-11-30, real tccd both ways: send-only 0x2e03, receive 0x2f03). Either arrives from another task unmarked.
                # A daemon's own service port, checked in from launchd in another task, arrives here as a plain receive right: launchd's process holds
                # the checked_in mark. INFERENCE: a receive right this task holds is a service port's when a connection port is made under it; xnu
                # would refuse a port that is no service port, which this task cannot tell apart here. Measured 2026-11-30: real tccd, launched for
                # com.apple.tccd.system, made its connection port under its checked-in right.
                if not parent or (parent['kind']!='service' and not parent.get('checked_in') and parent.get('link') is None and not (parent['kind']=='guest' and (parent.get('receive') or parent.get('send')))): # link: a service whose receive right is in another task.
                    raise ValueError(f'Connection-port service label is unavailable for {service:#x}: '+(repr({k:(v if isinstance(v,(int,str,bool,type(None))) else type(v).__name__) for k,v in parent.items()})[:400] if parent else 'no such name in this task'))
        result=super().port_construct(task,options,context,pointer)
        if result==0:
            name=struct.unpack('<I',bytes(self.read(pointer,4)))[0]
            self.ports[name]['context']=context
            if service is not None:self.ports[name]['service_parent']=service
        return result
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.ipc_ports={};self.ipc_sequence=0
        self.ipc_waiter_states={};self.ipc_waiter_serial=0;self.ipc_waiter_index_ready=True
        self.task_start_ns=guest_time.time_ns()
        # The launcher creates the guest's first audit session. This is guest
        # configuration, not the host's session. AU_SESSION_FLAG_HAS_GRAPHIC_ACCESS (0x10, bsm/audit.h) is true: this session has a WindowServer. LaunchServices NormalizeLSSessionID (0x185c0ce4c)
        # uses the real session number only with that bit, and its page cache is keyed by it. No authentication or console flags are granted.
        self.audit_session=dict(asid=100000,auid=os.getuid(),flags=0x10)
        from arm64_vouchers import Vouchers
        self.vouchers=Vouchers(self)
        from arm64_timers import Timers
        self.timers=Timers(self)
        from arm64_exception_delivery import attach as attach_exceptions
        attach_exceptions(self)
    def bootstrap(self,*args,**kwargs):
        if not self.special_ports.get(4):
            from arm64_launchd import Launchd
            self.launchd=Launchd(self);self.launchd.attach()
        return super().bootstrap(*args,**kwargs)
    def sysctl_named(self):
        table=super().sysctl_named()
        table['kern.willshutdown']=((1,0x11000),struct.pack('<i',0)) # No shutdown has been requested in this guest kernel.
        return table
    def _ensure_waiter_index(self):
        # Old stopped/checkpointed kernels acquire the index once on resumption.
        if getattr(self,'ipc_waiter_index_ready',False):return
        self.ipc_waiter_states={};self.ipc_waiter_serial=0
        for state in self.ipc_ports.values():
            state['waiters']=_ReceiveWaiters(self,self.ipc_waiter_serial,state['waiters'])
            self.ipc_waiter_serial+=1
        self.ipc_waiter_index_ready=True
    def _port(self,name):
        port=self.ports.get(name)
        if port is None:return None
        if name not in self.ipc_ports:
            if port.get('receive') and not port.get('send'):port['urefs']=0
            port.setdefault('make_send_count',1 if port.get('receive') and port.get('send') else 0)
            self._ensure_waiter_index()
            waiters=_ReceiveWaiters(self,self.ipc_waiter_serial);self.ipc_waiter_serial+=1
            self.ipc_ports[name]=dict(queue=collections.deque(),waiters=waiters,seqno=0,qlimit=5)
        return port
    def port_sets(self,name):
        """Current reverse memberships, maintained by insert/extract/destroy."""
        port=self.ports.get(name)
        return tuple(port.get('sets',())) if port is not None else ()
    def _audit(self):
        # Use the kernel's own task audit-token policy, not an unrelated host session.
        ndr=bytes((0,0,0,0,1,0,0,0))
        complex_reply,body=self.kernel_rpc(self.ports[self.SELF],self.SELF,3405,0,ndr+struct.pack('<II',15,8))
        if complex_reply or len(body)!=48:raise ValueError('IPC sender audit token is unavailable')
        return body[16:48]
    def _has_send(self,port):
        return port is not None and port['kind']!='dead' and port['urefs']>0 and (port.get('send') or port['kind'] not in ('guest','service'))
    def _right(self,name,disposition):
        if not name:return None
        port=self._port(name)
        if port is None or port['kind']=='dead':raise ValueError('IPC transfer of an invalid/dead right is not implemented')
        if disposition in (16,20,21):
            if not port.get('receive'):raise ValueError('IPC MAKE/MOVE_RECEIVE requires a receive right')
        elif disposition in (17,19):
            if not self._has_send(port):raise ValueError('IPC send-right transfer requires a send right')
        elif disposition==18:
            if not port.get('send_once',0):raise ValueError('IPC MOVE_SEND_ONCE requires a send-once right')
        else:raise ValueError(f'IPC port disposition {disposition} is not implemented')
        return Right(name,16 if disposition==16 else 18 if disposition in (18,21) else 17,disposition)
    def _consume(self,right,transfer=True):
        if right is None:return
        port=self._port(right.name)
        if transfer:
            port['transit_refs']=port.get('transit_refs',0)+1
            if right.kind==17:port['send_transit']=port.get('send_transit',0)+1
        if right.source==16:port['receive']=False;port['in_transit']=True
        elif right.source==17:
            port['urefs']-=1
            if port['urefs']==0:port['send']=False
        elif right.source==18:port['send_once']-=1
        elif right.source==20:port['make_send_count']=port.get('make_send_count',0)+1
    def _copyout_right(self,right):
        if right is None:return 0
        port=self._port(right.name)
        if port is None:return 0xffffffff
        if port['kind']=='dead':
            port['transit_refs']-=1
            if right.kind==17:port['send_transit']-=1
            if not port['urefs'] and not port['transit_refs']:self.remove_port(right.name,port)
            return 0xffffffff
        port['transit_refs']-=1
        if right.kind==17:port['send_transit']-=1
        if right.kind==16:port['receive']=True;port.pop('in_transit',None)
        elif right.kind==17:port['urefs']+=1;port['send']=True
        else:port['send_once']=port.get('send_once',0)+1
        return right.name
    def _discard_message(self,message):
        """Destroy rights and release the body of a dequeued message without copyout."""
        for right in (message.reply,message.voucher,*(d['right'] for d in _message_ports(message))):
            # Kernel-generated messages use zero for an absent voucher.
            if not right:continue
            port=self.ports.get(right.name)
            if port is None:continue
            port['transit_refs']-=1
            if right.kind==17:
                port['send_transit']-=1
                self._check_no_senders(right.name)
                if (not port['urefs'] and not port['transit_refs'] and port['kind'] not in
                        ('guest','service','task','task_name','thread','host')):
                    self.remove_port(right.name,port)
            elif right.kind==16:
                port.pop('in_transit',None)
                port['receive']=True
                self.remove_port(right.name,port)
            elif port['kind']!='dead':
                # ipc_object_destroy sends MACH_NOTIFY_SEND_ONCE when an unused
                # send-once right is destroyed, including a remote reply right.
                notice=Message(0,right.name,0,0,71,b'',destination_type=18,sender_audit=bytes(32))
                if port.get('link'):port['link'].forward(right.name,port,notice)
                elif port.get('receive') or port.get('in_transit'):self._enqueue(right.name,notice)
    def _parse_port_descriptor(self,name,disposition):
        port=self._port(name) if name not in (0,0xffffffff) else None
        if (disposition==16 and port is not None and
                port.get('flags',0)&PORT_TYPE_MASK==EXCEPTION_PORT_TYPE):
            # XNU marks the receive right immovable. A send right is still
            # usable, independently of the unsupported exception registration.
            raise InvalidDescriptorRight('exception-port receive right is immovable')
        if name==0xffffffff or (port is not None and port['kind']=='dead' and disposition in (17,18,19)):
            return dict(kind='port',name=name,disposition=PORT_DISPOSITIONS.get(disposition,17),right=None,
                        dead=True,move_dead=name!=0xffffffff and disposition!=19)
        right=self._right(name,disposition)
        # A null name transfers no right, but its descriptor still carries the
        # received type. Native MIG clients validate null RECEIVE/SEND_ONCE
        # descriptors as strictly as descriptors naming live rights.
        return dict(kind='port',name=name,disposition=right.kind if right else PORT_DISPOSITIONS.get(disposition,17),right=right)
    def _copyout_descriptor_port(self,descriptor):
        return 0xffffffff if descriptor.get('dead') else self._copyout_right(descriptor['right'])
    def _parse(self,args):
        data,options,bits_size,names,voucher_id,descriptors_name,sizes,timeout=args
        bits=bits_size&0xffffffff;size=bits_size>>32
        if not 24<=size<=65536:raise ValueError('IPC send size outside supported24..65536 bytes')
        voucher_name=voucher_id&0xffffffff;voucher=None
        if voucher_name:
            voucher=self._right(voucher_name,(bits>>16)&0x1f)
            if self.ports[voucher_name]['kind']!='voucher':raise ValueError('Message voucher name does not denote a voucher')
        remote=names&0xffffffff;local=names>>32
        payload=bytes(self.read(data+24,size-24));descriptors=[]
        reply=self._right(local,(bits>>8)&0xff) if local else None
        if bits&0x80000000:
            if len(payload)<4:raise ValueError('Malformed complex IPC body')
            count=struct.unpack_from('<I',payload)[0]
            # Expanded inline-port capacity for IconServices surface replies.
            # Every descriptor occupies at least 12 bytes in the send buffer.
            if count>(len(payload)-4)//12:raise ValueError('Malformed IPC descriptor count')
            if count>96:raise ValueError('IPC descriptor count exceeds implementation budget')
            cursor=4;port_array_count=0;out_of_line_count=0
            for _ in range(count):
                if len(payload)<cursor+12:raise ValueError('Malformed IPC descriptor')
                name,padding,pad2,disposition,kind=struct.unpack_from('<IIHBB',payload,cursor)
                if kind in (1,2):
                    # Keep the previous cap on descriptors that copy memory or
                    # reference port arrays, independent of inline port count.
                    out_of_line_count+=1
                    if out_of_line_count>64:raise ValueError('IPC OOL descriptor count exceeds implementation budget')
                if kind==1: # mach_msg_ool_descriptor64_t: address, deallocate:8, copy:8, pad:8, type:8, size. The bytes are copied at send.
                    if len(payload)<cursor+16:raise ValueError('Malformed IPC OOL descriptor')
                    address,deallocate,copy,_,_,length=struct.unpack_from('<QBBBBI',payload,cursor)
                    if copy not in (0,1):raise ValueError(f'IPC OOL copy option {copy} is not implemented') # PHYSICAL_COPY, VIRTUAL_COPY.
                    if length>16*1024*1024:raise ValueError(f'IPC OOL descriptor of {length} bytes exceeds the 16 MiB budget')
                    descriptors.append(dict(kind='ool',data=bytes(self.read(address,length)) if length else b'',right=None,deallocate=(address,length) if deallocate and length else None))
                    cursor+=16;continue
                if kind==2: # mach_msg_ool_ports_descriptor64_t
                    if len(payload)<cursor+16:raise ValueError('Malformed IPC port array descriptor')
                    address,deallocate,copy,disposition,_,entries=struct.unpack_from('<QBBBBI',payload,cursor)
                    port_array_count+=entries
                    if port_array_count>16384:raise ValueError('IPC port array count exceeds implementation budget')
                    if copy not in (0,1) or disposition not in PORT_DISPOSITIONS:
                        raise ValueError(f'IPC port array copy option {copy} or disposition {disposition} is not implemented')
                    size=entries*4
                    names=struct.iter_unpack('<I',self.read(address,size)) if size else ()
                    ports=[self._parse_port_descriptor(value,disposition) for (value,) in names]
                    descriptors.append(dict(kind='ool_ports',ports=ports,disposition=PORT_DISPOSITIONS[disposition],
                                            deallocate=(address,size) if deallocate and size else None))
                    cursor+=16;continue
                if kind!=0:raise ValueError(f'IPC descriptor type {kind} is not implemented')
                descriptors.append(self._parse_port_descriptor(name,disposition));cursor+=12
            payload=payload[cursor:]
        return Message(bits,remote,local,voucher,voucher_id>>32,payload,descriptors,reply,17,self._audit())
    def _wire(self,message,name,options):
        reply_name=0xffffffff if message.dead_reply_kind else self._copyout_right(message.reply)
        remote_type=message.dead_reply_kind or (message.reply.kind if message.reply else 0)
        body=b''
        if message.bits&0x80000000:
            body=struct.pack('<I',len(message.descriptors))
            for descriptor in message.descriptors:
                if descriptor.get('kind')=='ool':
                    data=descriptor['data'];address=0
                    if data:
                        error,address=self.map_anonymous(0,len(data),1,0,3)
                        if error:raise ValueError('OOL receive allocation failed')
                        self.machine.mem_write(address,data)
                    body+=struct.pack('<QBBBBI',address,0,1,0,1,len(data))
                    continue
                if descriptor.get('kind')=='ool_ports':
                    ports=descriptor['ports'];address=0
                    if ports:
                        error,address=self.map_anonymous(0,len(ports)*4,1,0,3)
                        if error:raise ValueError('OOL port array receive allocation failed')
                        names=[self._copyout_descriptor_port(port) for port in ports]
                        self.machine.mem_write(address,struct.pack(f'<{len(names)}I',*names))
                    body+=struct.pack('<QBBBBI',address,1,1,descriptor['disposition'],2,len(ports))
                    continue
                copied=self._copyout_descriptor_port(descriptor)
                body+=struct.pack('<IIHBB',copied,0,0,descriptor.get('disposition',17),0)
        body+=message.body
        voucher_name=0
        if message.voucher:
            if options&0x800:voucher_name=self._copyout_right(message.voucher)
            else:
                port=self.ports[message.voucher.name]
                port['transit_refs']-=1;port['send_transit']-=1
        bits=(message.bits&0x80000000)|remote_type|(message.destination_type<<8)|(17<<16 if voucher_name else 0)
        size=24+len(body)
        header=struct.pack('<6I',bits,size,reply_name,name,voucher_name,message.id)
        return header+body+bytes((-size)&3)+self._trailer(name,options,message.sender_audit)
    def _trailer(self,name,options,token):
        state=self.ipc_ports[name];seqno=state['seqno'];state['seqno']+=1
        element=(options>>24)&15
        trailer_size={0:8,1:12,2:20,3:52,4:60,7:68,8:68}[element]
        uid,gid=struct.unpack_from('<II',token,4)
        trailer=struct.pack('<III2I',0,trailer_size,seqno,uid,gid)+token+struct.pack('<QII',self.ports[name].get('context',0),0,0) # no MAC filter/label policy configured.
        return trailer[:trailer_size]
    def _size(self,message,options):
        size=24+len(message.body)+(4+sum(16 if d.get('kind') in ('ool','ool_ports') else 12 for d in message.descriptors) if message.bits&0x80000000 else 0)
        return size,((size+3)&~3)+{0:8,1:12,2:20,3:52,4:60,7:68,8:68}[(options>>24)&15]
    def _take(self,name,capacity,options,receive_aux=None):
        actual=self._ready(name)
        queue=self.ipc_ports[actual]['queue'];message=queue[0];size,needed=self._size(message,options)
        if capacity<needed or (receive_aux and receive_aux[1]<max(8,len(message.auxiliary))):
            if not options&4:
                queue.popleft();self._space_returned(actual)
                self._discard_message(message)
                self.record(dict(kind='mach',action='discard oversized message',message=message.id,port=hex(actual),
                                 size=size,capacity=capacity,descriptors=len(message.descriptors),reply=bool(message.reply)))
            return RCV_TOO_LARGE,message,size,actual
        taken=queue.popleft();self._space_returned(actual)
        return SUCCESS,taken,size,actual
    def _ready(self,name):
        port=self.ports[name]
        if port['kind']!='portset':return name if self.ipc_ports[name]['queue'] else None
        available=[p for p in port['members'] if p in self.ports and self.ipc_ports[p]['queue']]
        return min(available,key=lambda p:self.ipc_ports[p]['queue'][0].arrival) if available else None
    def _copyout(self,buffer,name,options,status,message,capacity,receive_aux=None):
        if status==RCV_TOO_LARGE:
            if options&4:
                fields=[(buffer+4,self._size(message,options)[0])] if capacity>=8 else []
                if options&8 and capacity>=16:fields.append((buffer+12,name))
                if receive_aux:fields.append((receive_aux[0],len(message.auxiliary)))
                for address,value in fields:
                    if not self.writable_pointer(address,4):return RCV_INVALID_DATA
                    self.machine.mem_write(address,struct.pack('<I',value))
                return status
            # XNU mach_msg_receive_error copies out just the header and trailer
            # after ipc_kmsg_copyout_dest_to_user destroys the payload and rights.
            if capacity<24 or not self.writable_pointer(buffer,min(capacity,32)):
                return RCV_INVALID_DATA
            bits=(message.bits&0x80000000)|(message.destination_type<<8)
            if message.reply:bits|=message.reply.kind
            if message.voucher:bits|=message.voucher.kind<<16
            header=struct.pack('<6I',bits,24,0,name,0,message.id)
            trailer=self._trailer(name,options,bytes(32))
            output=(header+trailer)[:capacity]
            if not self.writable_pointer(buffer,len(output)):return RCV_INVALID_DATA
            self.machine.mem_write(buffer,output)
            if receive_aux:
                address,_=receive_aux
                if not self.writable_pointer(address,8):return RCV_INVALID_DATA
                self.machine.mem_write(address,struct.pack('<II',8 if message.auxiliary else 0,0))
            return status
        _,needed=self._size(message,options)
        if not self.writable_pointer(buffer,needed):return RCV_INVALID_DATA
        self.machine.mem_write(buffer,self._wire(message,name,options))
        if receive_aux:
            address,capacity=receive_aux;aux=message.auxiliary or bytes(8)
            if not self.writable_pointer(address,len(aux)):return RCV_INVALID_DATA
            self.machine.mem_write(address,aux)
        return SUCCESS
    def _pump(self,name):
        state=self.ipc_ports[name]
        while self._ready(name) is not None and state['waiters']:
            waiter=state['waiters'].popleft();thread=waiter['thread']
            if thread.state!='blocked':continue
            status,message,size,actual=self._take(name,waiter['capacity'],waiter['options'],waiter.get('aux'))
            def copy_out(thread,w=waiter,status=status,message=message,name=actual):
                value=self._copyout(w['buffer'],name,w['options'],status,message,w['capacity'],w.get('aux'))
                self.machine.reg_write(regs.UC_ARM64_REG_X0,value)
            self.wake(thread,status,on_resume=copy_out)
    def _enqueue(self,name,message):
        self.ipc_sequence+=1;message.arrival=self.ipc_sequence
        self.ipc_ports[name]['queue'].append(message);self._pump(name)
        names=[name,*self.ports[name].get('sets',())]
        for psname in names[1:]:self._pump(psname)
        kqueue=getattr(self,'kqueue',None)
        if kqueue is not None:
            callback=getattr(kqueue,'machport_posted',None)
            for posted in names:
                if callback:callback(posted)
                elif any(kn.filter==-8 and kn.ident==posted and not kn.disabled for kn in kqueue.knotes.values()):
                    raise ValueError('kqueue Mach-port wake delivery is not implemented; message remains queued')
    def _expire(self):
        self.timers.expire()
        now=guest_time.monotonic_ns()
        self._ensure_waiter_index()
        for _,waiters in sorted(self.ipc_waiter_states.items()):
            for waiter in list(waiters):
                if waiter['deadline'] is not None and waiter['deadline']<=now:
                    waiters.remove(waiter);self.wake(waiter['thread'],RCV_TIMED_OUT)
    def _mark_dead_name(self,port):
        if port['kind']=='dead':return
        # This kernel stores local send-once rights alongside send rights.
        # Both are owned references; conversion must not lose send-once
        # ownership. Exported/in-transit rights are accounted separately.
        port['urefs']=min(0xffff,port['urefs']+port.pop('send_once',0))
        port.update(kind='dead',receive=False,send=False)
    def _fire_dead_name(self,right,name):
        # XNU ipc_right_check: a pending dead-name notice owns one user
        # reference. Account once on conversion, even if its receiver died.
        # MACH_PORT_UREFS_MAX remains pegged rather than wrapping.
        port=self.ports[name]
        if port['urefs']<0xffff:port['urefs']+=1
        self._fire_request(right,72,name)
    def _fire_request(self,right,number,name):
        """ipc_notify_send_possible, _dead_name or _port_deleted: NDR and the name, on the request's send-once right. A dead notify port drops it, as ipc_notify_should_send."""
        target=self._port(right.name)
        if target is None or not target.get('receive'):return
        target['transit_refs']-=1
        self._enqueue(right.name,Message(0,right.name,0,0,number,bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',name),destination_type=18,sender_audit=bytes(32)))
    def _full(self,name):
        state=self.ipc_ports.get(name)
        return state is not None and len(state['queue'])>=state['qlimit']
    def port_request(self,name,port,kind,sync,notify,disposition,previous):
        """mach_port_request_notification for SEND_POSSIBLE (66) and DEAD_NAME (72): xnu ipc_right_request_alloc. One request per name, and a new one cancels the old."""
        if port is None:return 15
        if port['kind']=='portset':return 17
        dead=port['kind']=='dead'
        if not dead and not (self._has_send(port) or port.get('receive') or port.get('send_once',0)):return 17
        if not self.writable_pointer(previous,4):return 14
        if notify and disposition not in (18,21):return 4
        if notify==0 and not port.get('request'):
            self.machine.mem_write(previous,struct.pack('<I',0));return 0
        right=self._right(notify,disposition) if notify else None
        if dead:
            # Only a send-possible request is immediate on a dead name; a dead-name request has no options, so it is KERN_INVALID_ARGUMENT.
            if kind!=66 or right is None:return 4
            self._consume(right);self._fire_dead_name(right,name)
            self.machine.mem_write(previous,struct.pack('<I',0));return 0
        old=port.pop('request',None)
        self.machine.mem_write(previous,struct.pack('<I',self._copyout_right(old['right']) if old else 0))
        if right is None:return 0
        self._consume(right)
        # Send-once rights, kernel objects and queues with room fire at once when armed; the services here are this kernel's own.
        if kind==66 and sync and (port.get('send_once',0) or port['kind']=='service' or not self._full(name)):self._fire_request(right,66,name)
        else:port['request']=dict(right=right,possible=kind==66,armed=bool(kind==66 and sync))
        return 0
    def _space_returned(self,name):
        """ipc_port_spnotify: a queue with room again fires an armed send-possible request, once."""
        port=self.ports.get(name);request=port.get('request') if port else None
        if request and request['armed'] and not self._full(name):
            del port['request'];self._fire_request(request['right'],66,name)
    def _check_no_senders(self,name):
        port=self.ports.get(name)
        if not port or not port.get('nsrequest'):return
        if self._has_send(port) or port.get('send_transit',0):return
        if port['make_send_count']<port.get('nssync',0):return
        right=port.pop('nsrequest');target=self._port(right.name)
        if target is None or not (target.get('receive') or target.get('link')):return
        target['transit_refs']-=1
        body=bytes((0,0,0,0,1,0,0,0))+struct.pack('<I',port['make_send_count'])
        notice=Message(0,right.name,0,0,70,body,destination_type=18,sender_audit=bytes(32))
        if target.get('link'):target['link'].forward(right.name,target,notice)
        else:self._enqueue(right.name,notice)
    def vector_exchange(self,args,pc,event):
        data,options,bits_size,names,voucher_id,descriptors_name,sizes,timeout=args
        sending=bool(options&1);receiving=bool(options&2);sc=bits_size>>32;rc=sizes&0xffffffff;count=max(sc,rc)
        if not 1<=count<=2:return SEND_INVALID_DATA if sending else 0x10004013
        vectors=[struct.unpack('<QQII',bytes(self.read(data+i*24,24))) for i in range(count)]
        event['vectors']=[[hex(v) for v in row] for row in vectors]
        vector=vectors[0];plain=options&~0x100000000
        if sending:
            if not sc:return SEND_TOO_SMALL
            if not vector[0]:return SEND_INVALID_DATA
            if vector[2]<24 or vector[2]&3:return SEND_TOO_SMALL
            aux=b''
            if sc==2 and vectors[1][2]:
                address,_,size,_=vectors[1]
                if size<8:return 0x10000018 # MACH_SEND_AUX_TOO_SMALL
                if size>4096:raise ValueError('Mach auxiliary send exceeds4096-byte budget')
                aux=bytes(self.read(address,size))
            sent=self.exchange([vector[0],plain&~2,(vector[2]<<32)|(bits_size&0xffffffff),names,voucher_id,descriptors_name,sizes,timeout],pc,event,aux_send=aux)
            if sent!=SUCCESS:return sent
        if receiving:
            if not rc:return 0x10004013
            aux=None
            if rc==2:
                a=vectors[1];address=a[1] or a[0]
                if not address or a[3]<8:return 0x10004013
                aux=(address,a[3])
            return self.exchange([vector[1] or vector[0],plain&~1,bits_size,names,voucher_id,descriptors_name,(sizes&0xffffffff00000000)|vector[3],timeout],pc,event,receive_aux=aux)
        return SUCCESS
    def exchange(self,args,pc,event,aux_send=b'',receive_aux=None):
        data,options,bits_size,names,voucher_id,descriptors_name,sizes,timeout=args
        if options&0x100000000:return self.vector_exchange(args,pc,event)
        if (options>>28)&15 or (options>>24)&15 not in (0,1,2,3,4,7,8):raise ValueError('Requested Mach trailer format/elements are not implemented')
        send=bool(options&1);receive=bool(options&2)
        if not send and not receive:raise ValueError('mach_msg2 without send or receive is not implemented')
        destination=names&0xffffffff
        port=self._port(destination) if send else None
        if send and port and port['kind'] not in ('guest','service','dead'):
            return self.mach_msg2(args,event) # Preserve the existing kernel RPCs and optional adapters.
        if send:
            if port is None or port['kind']=='dead':return SEND_INVALID_DEST
            disposition=bits_size&0xff
            if disposition==18:
                if not port.get('send_once',0):return SEND_INVALID_RIGHT
            elif disposition in (17,19):
                if not self._has_send(port):return SEND_INVALID_RIGHT
            elif disposition==20:
                if not port.get('receive'):return SEND_INVALID_RIGHT
            else:raise ValueError(f'IPC destination disposition {disposition} is not implemented')
            if bits_size>>32<24:return SEND_TOO_SMALL
            state=self.ipc_ports[destination]
            if len(state['queue'])>=state['qlimit']:
                # MACH_SEND_NOTIFY on a full queue arms this name's send-possible request, ipc_kmsg.c ipc_port_request_sparm. Not for a send-once destination.
                request=port.get('request') if options&0x80 and disposition not in (18,21) else None
                if request and request['possible']:request['armed']=True
                if options&0x10 and timeout==0:return SEND_TIMED_OUT
                # A Mac makes this sender wait for room. Here the message goes in over the limit, noted: nothing is lost or reordered, and only the sender's pace differs.
                event.update(queueOverLimit=len(state['queue']))
            try:message=self._parse(args)
            except InvalidDescriptorRight:return SEND_INVALID_RIGHT
            message.destination_type=18 if disposition==18 else 17;message.auxiliary=aux_send
            port_descriptors=list(_message_ports(message))
            transfers=[Right(destination,message.destination_type,disposition),message.reply,message.voucher]+[d['right'] for d in port_descriptors]
            for source in (16,17,18):
                needs=collections.Counter(r.name for r in transfers if r and r.source==source)
                for name,amount in needs.items():
                    item=self.ports[name];available=int(bool(item.get('receive'))) if source==16 else item['urefs'] if source==17 else item.get('send_once',0)
                    if amount>available:return SEND_INVALID_RIGHT
            dead_moves=collections.Counter(d['name'] for d in port_descriptors if d.get('move_dead'))
            if any(amount>self.ports[name]['urefs'] for name,amount in dead_moves.items()):return SEND_INVALID_RIGHT
            self._consume(Right(destination,message.destination_type,disposition),transfer=False)
            for right in transfers[1:]:self._consume(right)
            for name,amount in dead_moves.items():
                dead=self.ports[name];dead['urefs']-=amount
                if not dead['urefs'] and not dead.get('transit_refs'):self.remove_port(name,dead)
            for descriptor in message.descriptors:
                if descriptor.get('deallocate'): # A sent OOL region with deallocate set leaves the sender.
                    self.deallocate(self.SELF,*descriptor['deallocate'])
            for right in transfers:
                if right:self._check_no_senders(right.name)
            if port.get('link') is not None:port['link'].forward(destination,port,message) # Its receive right is in another task: arm64_task_link.
            elif port['kind']=='service':self._service(port,destination,message)
            else:self._enqueue(destination,message)
            event.update(destination=hex(destination),message=message.id,sendBytes=bits_size>>32)
        if receive:
            name=descriptors_name>>32;capacity=sizes&0xffffffff
            target=self._port(name)
            if target is None or target['kind']=='dead' or not (target.get('receive') or target['kind']=='portset'):return RCV_INVALID_NAME
            event.update(receiveName=hex(name),receiveBytes=capacity,timeoutMs=timeout,options=hex(options))
            state=self.ipc_ports[name]
            if self._ready(name) is not None:
                status,message,size,actual=self._take(name,capacity,options,receive_aux)
                return self._copyout(data,actual,options,status,message,capacity,receive_aux)
            if options&0x100 and timeout==0:return RCV_TIMED_OUT
            deadline=guest_time.monotonic_ns()+timeout*1000000 if options&0x100 else None
            waiter=dict(thread=self.current,buffer=data,capacity=capacity,options=options,deadline=deadline,aux=receive_aux)
            state['waiters'].append(waiter)
            def expired(thread):
                if waiter in state['waiters']:state['waiters'].remove(waiter);self.wake(thread,RCV_TIMED_OUT)
            self.active_event=event
            self.block(pc,dict(on='mach_receive',port=hex(name)),deadline,expired)
            return BLOCKED
        return SUCCESS
    def _call_handler(self,handler,received):
        """Live runs only: a service that stops pauses here and is called again on the same message, so a WindowServer stop need not end the run. The trap
        itself cannot be retried, because its rights are already consumed, but this call can. The handler is looked up again each time, since a reload replaces
        class functions and a bound method would keep the old one. Not a result: a handler that changed its state before stopping keeps that change."""
        live=self.__dict__.get('live_session')
        if live is None:return handler(received)
        owner=getattr(handler,'__self__',None)
        return live.run(lambda:getattr(owner,handler.__name__)(received) if owner is not None else handler(received))
    def _service(self,port,name,message):
        handler=port.get('handler')
        if not callable(handler):raise ValueError('Virtual service has no message handler')
        # This handler is the receiver. Deliver its descriptor rights just as
        # _write does for a guest receive; retaining a registered bootstrap port
        # in transit left it impossible to COPY_SEND in a later lookup reply.
        for descriptor in message.descriptors:
            if descriptor.get('kind')=='ool_ports':
                descriptor['names']=[self._copyout_descriptor_port(port) for port in descriptor.pop('ports')]
            elif descriptor.get('right') is not None:
                descriptor['name']=self._copyout_right(descriptor['right'])
        received=dict(bits=(message.reply.kind if message.reply else 0)|(message.destination_type<<8)|(message.bits&0x80000000),
                      remote=message.local,local=name,voucher=message.voucher.name if message.voucher else 0,id=message.id,body=message.body,auxiliary=message.auxiliary,sender_audit=message.sender_audit,
                      descriptors=[{k:v for k,v in d.items() if k!='right'} for d in message.descriptors])
        try:reply=self._call_handler(handler,received)
        finally:
            if message.voucher:self.ports[message.voucher.name]['transit_refs']-=1
        if reply is None:return
        if not message.reply:raise ValueError('Service returned a reply without owning a reply right')
        descriptors=[]
        for descriptor in reply.get('descriptors',[]):
            if descriptor.get('kind')=='ool':
                data=bytes(descriptor['data'])
                if len(data)>16*1024*1024:raise ValueError('Service OOL reply exceeds16MiB budget')
                descriptors.append(dict(kind='ool',data=data,right=None));continue
            disposition=descriptor['disposition']
            if descriptor['name']==0:
                if disposition not in PORT_DISPOSITIONS:raise ValueError('Invalid null service-reply port disposition')
                descriptors.append(dict(kind='port',name=0,disposition=PORT_DISPOSITIONS[disposition],right=None))
                continue
            right=self._right(descriptor['name'],disposition)
            self._consume(right)
            descriptors.append(dict(kind='port',name=descriptor['name'],disposition=right.kind,right=right))
        destination=message.reply.name;target=self._port(destination)
        if target:target['transit_refs']-=1
        if target is None or target['kind']=='dead':return
        outgoing=Message(0x80000000 if descriptors else 0,destination,0,0,reply['id'],bytes(reply['body']),descriptors=descriptors,destination_type=message.reply.kind,sender_audit=port.get('audit') or self._audit())
        if target.get('link') is not None:target['link'].forward(destination,target,outgoing)
        else:self._enqueue(destination,outgoing)
    def _port_operation(self,number,args):
        task,name,other=args[0]&0xffffffff,args[1]&0xffffffff,args[2]&0xffffffff
        if task!=self.SELF:return 16
        if number==-16:
            if not self.writable_pointer(args[2],4):return 1
            if name==1:new=self.new_port('guest',receive=True,send=False)
            elif name==3:new=self.new_port('portset',members=set())
            elif name==4:new=self.new_port('dead')
            else:raise ValueError(f'mach_port_allocate right {name} is not implemented')
            self._port(new);self.machine.mem_write(args[2],struct.pack('<I',new));return 0
        port=self._port(name)
        if port is None:return 15
        if number==-21:
            if name!=other:raise ValueError('mach_port_insert_right under a different name is not implemented')
            disposition=args[3]&0xffffffff
            if disposition==20:
                if not port.get('receive'):return 17
                port['urefs']+=1;port['send']=True;port['make_send_count']=port.get('make_send_count',0)+1;return 0
            if disposition==21:
                if not port.get('receive'):return 17
                port['send_once']=port.get('send_once',0)+1;return 0
            if disposition==19:
                if not self._has_send(port):return 17
                port['urefs']+=1;return 0
            raise ValueError(f'mach_port_insert_right disposition {disposition} is not implemented')
        if number==-20: # mach_port_move_member(task,member,after): xnu mach_port.c. Leaves every set it is in, then joins after; a null after only leaves.
            if not port.get('receive'):return 17
            target=self._port(other) if other else None
            if other and target is None:return 15
            if other and target['kind']!='portset':return 17
            for old in list(port.get('sets',())):
                if old in self.ports:self.ports[old]['members'].discard(name)
            port['sets']=set()
            if other:target['members'].add(name);port['sets'].add(other);self._pump(other)
            return 0
        pset=self._port(other)
        if pset is None:return 15
        if not port.get('receive') or pset['kind']!='portset':return 17
        if number==-22:
            if name in pset['members']:return 11
            pset['members'].add(name);port.setdefault('sets',set()).add(other);self._pump(other);return 0
        if name not in pset['members']:return 12
        pset['members'].remove(name);port.get('sets',set()).discard(other);return 0
    def trap(self,number,pc):
        self._expire()
        if number==-45: # task_for_pid
            from arm64_debug_task import obtain
            target,pid,pointer=read_x(self.machine,3)
            pid&=0xffffffff
            event=dict(kind='mach',number=number,pc=hex(pc),pid=pid);self.record(event)
            if not self.writable_pointer(pointer,4):return self.mach_return(pc,event,14)
            name=obtain(self,pid) if target&0xffffffff==self.SELF else 0
            self.machine.mem_write(pointer,struct.pack('<I',name))
            event['debugTask']=hex(name)
            return self.mach_return(pc,event,0 if name else 5)
        if number==-46: # pid_for_task(task,*pid): this task's own process id. Measured asker: real code on r71, for its own task. From memory of xnu: anything else writes -1 and is KERN_FAILURE.
            task,pointer=read_x(self.machine,2);task&=0xffffffff
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(task),hex(pointer)]);self.record(event)
            if not self.writable_pointer(pointer,4):return self.mach_return(pc,event,14)
            if self.ports.get(task,{}).get('kind')=='debug_task':
                self.machine.mem_write(pointer,struct.pack('<i',self.ports[task]['pid']))
                return self.mach_return(pc,event,0)
            own=task==self.SELF
            self.machine.mem_write(pointer,struct.pack('<i',self.guest_pid if own else -1))
            return self.mach_return(pc,event,0 if own else 5)
        if number==-44: # task_name_for_pid, xnu bsd/vm/vm_unix.c1030..1126.
            args=read_x(self.machine,3)
            target,pid,pointer=args;target&=0xffffffff;pid&=0xffffffff
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            name=0;value=5 # KERN_FAILURE: no such guest process or invalid target task.
            if target==self.SELF and pid!=self.guest_pid:
                # Another task of this run, alive, same user: xnu hands out its name port. One per task here. First needed 2026-11-30: real runningboardd, which takes a
                # process without one for dead.
                from arm64_codesign import executable_of
                from arm64_process import ProcessSupport
                if executable_of(pid) is not None and not ProcessSupport.task_ended(pid):
                    names=self.__dict__.setdefault('foreign_task_names',{});name=names.get(pid)
                    if name is None or (self.ports.get(name) or {}).get('kind')!='task_name':names[pid]=name=self.new_port('task_name',pid=pid)
                    else:self.send_right(name)
                    value=0
            if target==self.SELF and pid==self.guest_pid:
                name=getattr(self,'task_name_port',None)
                if name not in self.ports:
                    name=self.new_port('task_name',pid=pid,task=self.SELF);self.task_name_port=name
                else:self.send_right(name)
                value=0
            if name and self.__dict__.get('task_metrics_store') is not None:
                from arm64_task_measure import bind;bind(self,name,pid)
            # xnu ignores copyout's return here, including on the success path.
            if self.writable_pointer(pointer,4):self.machine.mem_write(pointer,struct.pack('<I',name))
            event['taskNamePort']=hex(name)
            return self.mach_return(pc,event,value)
        if number==-100: # iokit_user_client_trap: IOConnectTrap6, eight arm64 args (XNU syscall_sw.c).
            args=read_x(self.machine,8)
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            port=self.ports.get(args[0]&0xffffffff)
            from arm64_iosurface import BAD_ARGUMENT
            if port is None or port['kind']!='iokit_connect':value=BAD_ARGUMENT
            elif port['client']['cls']=='IOSurfaceRootUserClient' and getattr(self,'iosurfaces',None) is not None:
                value=self.iosurfaces.user_trap(port['client'],args[1],args[2:])
            else:raise ValueError(f'IOKit fast trap{args[1]} on {port["client"]["cls"]} is not implemented')
            return self.mach_return(pc,event,value)
        if number in (-41,-42): # mach_port_guard / mach_port_unguard
            args=read_x(self.machine,4)
            task,name,guard,strict=args;name&=0xffffffff
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            port=self.ports.get(name);value=0
            if task!=self.SELF:value=16
            elif name in (0,0xffffffff):value=15
            elif port is None:raise ValueError(f'mach_port_guard exception: invalid name {name:#x}')
            elif not port.get('receive'):raise ValueError(f'mach_port_guard exception: no receive right for {name:#x}')
            elif number==-41:
                if port.get('context',0):raise ValueError(f'mach_port_guard exception: existing context for {name:#x}')
                port.update(context=guard,guard=guard,strict_guard=bool(strict))
            else:
                if port.get('guard') is None:raise ValueError(f'mach_port_unguard exception: unguarded port {name:#x}')
                if port['guard']!=guard:raise ValueError(f'mach_port_unguard exception: incorrect guard for {name:#x}')
                port.update(context=0,guard=None,strict_guard=False)
            return self.mach_return(pc,event,value)
        if number==-25: # mach_port_destruct: release receive right and signed send urefs delta.
            args=read_x(self.machine,4)
            task,name,delta,guard=args;delta&=0xffffffff;delta-=1<<32 if delta&0x80000000 else 0
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            port=self.ports.get(name);value=0
            if task!=self.SELF:value=16
            elif not port:value=15
            elif not port.get('receive'):value=17
            elif port.get('guard') is not None and port['guard']!=guard:
                # xnu mach_port_destruct: a wrong guard raises a guard exception (not fatal unless the guard is strict) and answers
                # KERN_INVALID_ARGUMENT, leaving the port. Measured 2026-11-30 with real tccd: held 0x10000046f6a0, given 0x7480c7c280 on a
                # connection port; how the held guard went stale here is not found yet, so each case is recorded.
                if port.get('strict_guard'):raise ValueError(f"mach_port_destruct strict guard mismatch for {name:#x}: held {port['guard']:#x}, given {guard:#x}")
                event.update(guardMismatch=dict(held=hex(port['guard']),given=hex(guard),flags=hex(port.get('flags',0))));value=4
            elif delta>0 or port['urefs']+delta<0:value=18
            else:
                port['urefs']+=delta
                if not port['urefs']:port['send']=False
                self.remove_port(name,port)
            return self.mach_return(pc,event,value)
        if number==-76: # _kernelrpc_mach_port_type_trap(task,name,*type): xnu osfmk/ipc/mach_port.c mach_port_type.
            args=read_x(self.machine,3)
            task,name,pointer=args[0],args[1]&0xffffffff,args[2]
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            port=self._port(name) if name not in (0,0xffffffff) else None;value=0
            if task!=self.SELF:value=16 # KERN_INVALID_TASK
            elif name==0:value=15 # KERN_INVALID_NAME
            elif name!=0xffffffff and port is None:value=15
            elif not self.writable_pointer(pointer,4):value=14
            else:
                # MACH_PORT_TYPE_SEND 1<<16, RECEIVE 1<<17, SEND_ONCE 1<<18, PORT_SET 1<<19, DEAD_NAME 1<<20.
                # ipc_port_request_type: DNREQUEST 0x80000000, SPREQUEST 0x40000000, and SPREQUEST_DELAYED 0x20000000 until armed.
                if name==0xffffffff or port['kind']=='dead':kind=1<<20
                elif port['kind']=='portset':kind=1<<19
                else:kind=((1<<16) if self._has_send(port) else 0)|((1<<17) if port.get('receive') else 0)|((1<<18) if port.get('send_once',0) else 0)
                if not kind:raise ValueError(f'mach_port_type of {name:#x}: the name holds no right this kernel can describe')
                request=port.get('request') if name!=0xffffffff else None
                if request:kind|=0x80000000|((0x40000000|(0 if request['armed'] else 0x20000000)) if request['possible'] else 0)
                self.machine.mem_write(pointer,struct.pack('<I',kind));event.update(type=hex(kind))
            return self.mach_return(pc,event,value)
        if number==-40: # _kernelrpc_mach_port_get_attributes_trap(task,name,flavor,info,*count): xnu osfmk/ipc/mach_port.c
            args=read_x(self.machine,5)
            task,name,flavor,info,count_pointer=args;name&=0xffffffff;flavor&=0xffffffff
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            if task&0xffffffff!=self.SELF:return self.mach_return(pc,event,16)
            if flavor==2:
                if not self.writable_pointer(count_pointer,4):return self.mach_return(pc,event,1)
                count=struct.unpack('<I',bytes(self.read(count_pointer,4)))[0]
                if count<10:return self.mach_return(pc,event,5)
                if name in (0,0xffffffff):return self.mach_return(pc,event,17)
                port=self._port(name)
                if port is None:return self.mach_return(pc,event,15)
                if not port.get('receive') or port['kind']=='portset':return self.mach_return(pc,event,17)
                if not self.writable_pointer(info,40):return self.mach_return(pc,event,1)
                state=self.ipc_ports[name]
                once=port.get('send_once',0)+port.get('transit_refs',0)-port.get('send_transit',0)
                flags=(2 if port.get('guard') is not None else 0)|(4 if port.get('strict_guard') else 0)
                values=(bool(port.get('sets')),state['seqno'],port.get('make_send_count',0),state['qlimit'],len(state['queue']),once,
                        bool(self._has_send(port) or port.get('send_transit',0)),bool(port.get('pdrequest')),bool(port.get('nsrequest')),flags)
                self.machine.mem_write(info,struct.pack('<10I',*values));self.machine.mem_write(count_pointer,struct.pack('<I',10))
                return self.mach_return(pc,event,0)
            if flavor!=1:raise ValueError(f'mach_port_get_attributes flavor {flavor} is not implemented; no reply was synthesized')
            if not self.writable_pointer(count_pointer,4) or not self.writable_pointer(info,4):return self.mach_return(pc,event,1)
            count=struct.unpack('<I',bytes(self.read(count_pointer,4)))[0]
            if count<1:return self.mach_return(pc,event,5) # MACH_PORT_LIMITS_INFO_COUNT: KERN_FAILURE
            self.machine.mem_write(count_pointer,struct.pack('<I',1))
            if name in (0,0xffffffff):return self.mach_return(pc,event,17) # not valid: KERN_INVALID_RIGHT, count already set
            port=self.ports.get(name)
            if port is None:return self.mach_return(pc,event,15)
            if not port.get('receive') or port['kind']=='portset':return self.mach_return(pc,event,17)
            self._port(name);self.machine.mem_write(info,struct.pack('<I',self.ipc_ports[name]['qlimit']))
            return self.mach_return(pc,event,0)
        if number==-77:
            args=read_x(self.machine,7)
            task,name,kind,sync,notify,disposition,previous=args
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            value=0;port=self._port(name)
            if task!=self.SELF:value=16
            elif name in (0,0xffffffff):value=4
            elif kind in (66,72):value=self.port_request(name,port,kind,sync,notify,disposition,previous)
            elif kind not in (69,70):raise ValueError(f'Mach notification {kind} is not implemented')
            elif kind==69 and sync:value=18
            elif port is None:value=15
            elif not port.get('receive'):value=17
            elif not self.writable_pointer(previous,4):value=14
            else:
                if kind==69 and port.get('pdrequest'):raise ValueError('Replacing a port-destroyed notification is not implemented')
                if disposition not in (18,21):return self.mach_return(pc,event,4)
                right=self._right(notify,disposition) if notify else None
                self._consume(right)
                key='pdrequest' if kind==69 else 'nsrequest';old=port.get(key);port[key]=right
                self.machine.mem_write(previous,struct.pack('<I',self._copyout_right(old) if old else 0))
                if kind==70:port['nssync']=sync;self._check_no_senders(name)
            return self.mach_return(pc,event,value)
        if number in (-91,-92,-93,-94):
            args=read_x(self.machine,2)
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            return self.mach_return(pc,event,self.timers.call(number,args))
        if number==-95:
            # XNU mk_timer_arm_trap_internal tests MK_TIMER_CRITICAL (bit 0)
            # and accepts the other flag bits. Leeway permits a later firing,
            # so the existing deadline scheduler satisfies that allowance.
            args=read_x(self.machine,4)
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            return self.mach_return(pc,event,self.timers.call(-93,[args[0],args[2]]))
        if number in (-43,-70):
            args=read_x(self.machine,4)
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            return self.mach_return(pc,event,self.vouchers.activity(args) if number==-43 else self.vouchers.create(args))
        if number in (-16,-20,-21,-22,-23):
            args=read_x(self.machine,4)
            event=dict(kind='mach',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            return self.mach_return(pc,event,self._port_operation(number,args))
        if number==-50:
            name=self.new_port('guest',receive=True,send=True,specialReply=True)
            self._port(name);event=dict(kind='mach',number=number,pc=hex(pc));self.record(event)
            return self.mach_return(pc,event,name)
        if number!=-47:return super().trap(number,pc)
        args=read_x(self.machine,8)
        event=dict(kind='mach',number=-47,pc=hex(pc),arguments=[hex(v) for v in args],thread=self.current.ident)
        self.record(event);self.active_event=event
        try:value=self.exchange(args,pc,event)
        except UcError:value=SEND_INVALID_DATA if args[1]&1 else RCV_INVALID_DATA
        if value is not BLOCKED:self.mach_return(pc,event,value)
    def attribute_payload(self,path,host,info,common,volume,directory,options,name=None,fork=0,file=0,descriptor=None,*,listing_parent=None):
        """The attributes after the length word, for getattrlist and getattrlistbulk; an errno if the host cannot give one. xnu bsd/vfs/vfs_attrlist.c."""
        import stat
        from arm64_file_identity import capabilities,object_id
        import arm64_file_metadata as metadata
        if file&~metadata.FILE:return 22
        if descriptor is None and (not path.startswith('/') or
                '/.' in path and any(p in ('.','..') for p in path.split('/'))):
            path,_,current=metadata.lookup(self,path,options&1)
            if not os.path.samestat(info,current):return 70
        payload=b'';known=0x2|0x4|0x100|0x200;references=[]
        if volume&0x20000:known|=capabilities(host,info,descriptor)
        # Layout and order from xnu bsd/vfs/vfs_attrlist.c attr_pack_common. Directory attributes are packed for directories only;
        # ATTR_CMN_ERROR only without RETURNED_ATTRS or with PACK_INVAL. The returned set names what was packed. PACK_INVAL zero-fills
        # attributes a filesystem lacks, and everything accepted here has a real value, so the error word is all it changes.
        directory=directory if stat.S_ISDIR(info.st_mode) else 0
        file=0 if stat.S_ISDIR(info.st_mode) else file # File attributes are packed for non-directories only.
        error_packed=bool(common&0x20000000) and (not common&0x80000000 or bool(options&8))
        if common&0x80000000:payload+=struct.pack('<5I',(common if error_packed else common&~0x20000000)&~0x40000000,volume&~0x80000000,directory,file,fork) # ATTR_VOL_INFO only selects volume mode: xnu never returns it.
        if error_packed:payload+=bytes(4)
        if common&1:
            # The object's own name: the link itself with NOFOLLOW, else what the path resolves to. The root's vnode has no name here, so "/".
            if name is None:name=os.path.basename(path.rstrip('/')) or '/'
            references.append((len(payload),os.fsencode(name)+b'\0'));payload+=bytes(8)
        if common&2:payload+=struct.pack('<I',info.st_dev&0xffffffff)
        if common&4:payload+=struct.pack('<II',info.st_dev&0x7fffffff,0) # fsid_t, as this view's statfs64 and stat report it. Inferred: val[1], the filesystem type on a Mac, has no Darwin number here.
        if common&8:
            mode=stat.S_IFMT(info.st_mode)
            vtype={stat.S_IFREG:1,stat.S_IFDIR:2,stat.S_IFBLK:3,stat.S_IFCHR:4,stat.S_IFLNK:5,stat.S_IFSOCK:6,stat.S_IFIFO:7}.get(mode,0)
            payload+=struct.pack('<I',vtype)
        if common&0x20:payload+=struct.pack('<Q',object_id(host,info,not bool(options&1),descriptor))
        if common&0x40:
            if not capabilities(host,info,descriptor):return 45
            payload+=struct.pack('<Q',object_id(host,info,not bool(options&1),descriptor)) # ATTR_CMN_OBJPERMANENTID
        attributes=None
        if common&(0x200|0x40000) or volume&0x40000000:
            attributes=metadata.statx(host,options&1,descriptor)
        if common&0x200:
            birth=attributes
            if volume and path!='/':
                birth=metadata.statx(metadata.admitted(self,'/'),False,None)
            if not birth or not struct.unpack_from('<I',birth)[0]&0x800:return 45
            seconds,nanoseconds=struct.unpack_from('<qI',birth,0x50)
            payload+=struct.pack('<qq',seconds,nanoseconds)
        if common&0x400:payload+=struct.pack('<qq',*divmod(info.st_mtime_ns,1000000000))
        if common&0x800:payload+=struct.pack('<qq',*divmod(info.st_ctime_ns,1000000000)) # ATTR_CMN_CHGTIME
        if common&0x1000:payload+=struct.pack('<qq',*divmod(info.st_atime_ns,1000000000)) # ATTR_CMN_ACCTIME
        # ATTR_CMN_FNDRINFO: no Finder info is kept in this view, and xnu zero-fills when a file has none. Real CoreServicesInternal's isHidden, hasHiddenExtension and isAliasFile getters answer false, failing the whole lookup, unless it came back: measured, r75.
        if common&0x4000:payload+=bytes(32)
        if common&0x8000:payload+=struct.pack('<I',info.st_uid) # ATTR_CMN_OWNERID
        if common&0x10000:payload+=struct.pack('<I',info.st_gid) # ATTR_CMN_GRPID
        if common&0x20000:payload+=struct.pack('<I',info.st_mode&0xffff) # With S_IFMT: vfs_attr_pack_internal adds the type bits.
        if common&0x40000:
            if not attributes:return 45
            linux_flags=struct.unpack_from('<Q',attributes,8)[0]
            darwin_flags=sum(target for source,target in ((4,0x20),(0x10,2),(0x20,4),(0x40,1)) if linux_flags&source)
            payload+=struct.pack('<I',darwin_flags)
        if common&0x200000:
            # ATTR_CMN_USERACCESS, as this view's root really may: reads all, runs what has an execute bit, writes only in the writable home. Real isReadable, isWritable and isExecutable getters need it: measured, r75.
            payload+=struct.pack('<I',4|(1 if stat.S_ISDIR(info.st_mode) or info.st_mode&0o111 else 0)|(2 if self.writable_host(path) is not None else 0))
        if common&0x02000000:payload+=struct.pack('<Q',object_id(host,info,not bool(options&1),descriptor)) # ATTR_CMN_FILEID
        if common&0x04000000: # ATTR_CMN_PARENTID: the root's parent is id 1, as on a Mac.
            payload+=struct.pack('<Q',metadata.parent_id(self,path) if listing_parent is None else listing_parent)
        if common&0x08000000:
            references.append((len(payload),os.fsencode(path)+b'\0'));payload+=bytes(8)
        if common&0x40000000 and options&8:payload+=bytes(4) # Lacking, so zero under PACK_INVAL, and not in the returned set above. Without it: dropped, with no gap (getattrlist_fixupattrs).
        # xnu getvolattrlist's order. Every value is what this view's statfs64 reports: one virtual view mounted at "/".
        volume_info=(os.fstatvfs(descriptor) if descriptor is not None else os.statvfs(host)) if volume&0x008400fc else None
        volume_block=(volume_info.f_frsize or volume_info.f_bsize) if volume_info else 0
        if volume&1:payload+=struct.pack('<I',0) # ATTR_VOL_FSTYPE: no Darwin filesystem number.
        if volume&2:payload+=struct.pack('<I',0x4244) # XNU's generic filesystem signature when no native signature exists.
        if volume&4:payload+=struct.pack('<q',volume_block*volume_info.f_blocks)
        if volume&8:payload+=struct.pack('<q',volume_block*volume_info.f_bfree)
        if volume&0x10:payload+=struct.pack('<q',volume_block*volume_info.f_bavail)
        # XNU packs SPACEUSED here, before MINALLOCATION, rather than in bit order.
        if volume&0x800000:payload+=struct.pack('<q',volume_block*(volume_info.f_blocks-volume_info.f_bfree))
        if volume&0x20:payload+=struct.pack('<q',volume_block)
        if volume&0x40:payload+=struct.pack('<q',volume_block) # Same generic allocation-clump fallback as XNU.
        if volume&0x80:payload+=struct.pack('<I',volume_info.f_bsize)
        if volume&0x1000:
            references.append((len(payload),b'/\0'));payload+=bytes(8) # ATTR_VOL_MOUNTPOINT
        if volume&0x2000:
            references.append((len(payload),b'macrun-view\0'));payload+=bytes(8)
        if volume&0x4000:payload+=struct.pack('<I',self.mount_flags(host)) # MNT_LOCAL, and MNT_RDONLY outside the writable home.
        if volume&0x8000:
            references.append((len(payload),b'macrun-view\0'));payload+=bytes(8) # ATTR_VOL_MOUNTEDDEVICE
        if volume&0x20000:payload+=struct.pack('<8I',known,0,0,0,known,0,0,0)
        if volume&0x40000:
            import uuid
            # UUID of the virtual view's backing volume, not an APFS identity.
            payload+=uuid.uuid5(uuid.NAMESPACE_OID,f'macrun-view:{info.st_dev}:{volume_info.f_fsid}').bytes
        if volume&0x80000:payload+=struct.pack('<I',0) # ATTR_VOL_MOUNTEXTFLAGS: none.
        # The virtual mount imposes no per-volume quota or reserved allocation.
        if volume&0x10000000:payload+=struct.pack('<q',0)
        if volume&0x20000000:payload+=struct.pack('<q',0)
        if volume&0x40000000:
            # Supported virtual attributes / no native Darwin driver attributes. Must say all this kernel can answer: real CoreServicesInternal filters its whole request table by this, once per process, and real parseAttributeBuffer only marks a file's attributes valid if name, FSID, type, modify, change, access times, owner, group, mode and flags (0x79c0d) came back. Measured, r74: an answer without the last few made real TFSInfo::Initialize give -43 for "/", and real NSLocalSavePanel crash in real FinderKit.
            common_attributes=0xae27de2f|(0x40 if capabilities(host,info,descriptor) else 0)
            if not attributes:common_attributes&=~0x40000
            if not attributes or not struct.unpack_from('<I',attributes)[0]&0x800:common_attributes&=~0x200
            payload+=struct.pack('<10I',common_attributes,metadata.VOLUME,4,metadata.FILE&~2,0,0,0,0,0,0)
        if volume&0x100000:
            references.append((len(payload),b'macrun\0'));payload+=bytes(8) # ATTR_VOL_FSTYPENAME
        if volume&0x200000:payload+=struct.pack('<I',0) # ATTR_VOL_FSSUBTYPE
        if volume&0x400000:payload+=struct.pack('<I',0) # ATTR_VOL_OWNER: root.
        if directory&1:payload+=struct.pack('<I',info.st_nlink) # ATTR_DIR_LINKCOUNT, first in xnu attr_pack_dir. Measured asker: real code on r75, once ATTR_VOL_ATTRIBUTES says so.
        if directory&2:payload+=struct.pack('<I',max(0,len(self.directory_listing(dict(path=path,host=host,directory=True)))-2)) # ATTR_DIR_ENTRYCOUNT: children excluding "." and "..", r91.
        if directory&4:payload+=struct.pack('<I',1 if os.path.normpath(path)=='/' else 0)
        if directory&8:payload+=struct.pack('<q',info.st_blocks*512) # ATTR_DIR_ALLOCSIZE
        if directory&0x10:payload+=struct.pack('<I',info.st_blksize) # ATTR_DIR_IOBLOCKSIZE
        if directory&0x20:payload+=struct.pack('<q',info.st_size) # ATTR_DIR_DATALENGTH
        # xnu attr_pack_file's order: LINKCOUNT, TOTALSIZE, ALLOCSIZE, IOBLOCKSIZE, DEVTYPE, DATALENGTH, DATAALLOCSIZE, RSRCLENGTH, RSRCALLOCSIZE.
        if file&1:payload+=struct.pack('<I',info.st_nlink)
        if file&2:payload+=struct.pack('<q',info.st_size) # ATTR_FILE_TOTALSIZE
        if file&4:payload+=struct.pack('<q',info.st_blocks*512)
        if file&8:payload+=struct.pack('<I',info.st_blksize)
        if file&0x20:payload+=struct.pack('<I',info.st_rdev&0xffffffff if stat.S_ISBLK(info.st_mode) or stat.S_ISCHR(info.st_mode) else 0)
        if file&0x200:payload+=struct.pack('<q',info.st_size)
        if file&0x400:payload+=struct.pack('<q',info.st_blocks*512) # ATTR_FILE_DATAALLOCSIZE
        if file&0x1000:payload+=struct.pack('<q',0) # ATTR_FILE_RSRCLENGTH: no file here has a resource fork.
        if file&0x2000:payload+=struct.pack('<q',0) # ATTR_FILE_RSRCALLOCSIZE
        if fork&0x20:references.append((len(payload),os.fsencode(path)+b'\0'));payload+=bytes(8) # ATTR_CMNEXT_NOFIRMLINKPATH: this view has no firmlinks, so the path itself.
        # The fixed size always counts ATTR_CMN_ERROR (getattrlist_common_tab), packed or not, and the variable part starts after it: a 4-byte gap.
        if common&0x20000000 and not error_packed:payload+=bytes(4)
        for position,text in references:
            ref=struct.pack('<iI',len(payload)-position,len(text))
            payload=payload[:position]+ref+payload[position+8:]+text
            payload+=bytes((-len(payload))%4)
        return payload
    def answer_getattrlist(self,pc):
        """Reloadable path entry, also called by the bound MachVM dispatcher."""
        args=read_x(self.machine,5)
        import arm64_file_metadata as metadata
        event=dict(kind='bsd',number=220,pc=hex(pc))
        self.record(event)
        error=metadata.answer(self,args,event)
        self.bsd_return(pc,event,0,error)
        return True
    def bsd_trap(self,number,pc):
        engine=self.__dict__.get('exceptions')
        if engine is not None and engine.software_signal(number,pc):return
        if number in (93,407):
            from arm64_select import call
            args=read_x(self.machine,8);event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args],thread=self.current.ident)
            self.record(event)
            return call(self,args,pc,event)
        if number==53: # sigaltstack(ss, oss), xnu kern_sig.c: per thread. stack_t (LP64, 24 bytes): ss_sp, ss_size, int ss_flags. First needed 2026-12-06: dash.
            # A new stack: flags only SS_DISABLE (4), else EINVAL; enabled with ss_size < MINSIGSTKSZ (32768) is ENOMEM; changing it while on it (SS_ONSTACK) is EPERM,
            # never the case here as no handler runs on an alternate stack. The old one: as last set, else {0, 0, SS_DISABLE}.
            new,old=read_x(self.machine,2);thread=self.current
            event=dict(kind='bsd',number=53,pc=hex(pc),new=hex(new),old=hex(old));self.record(event)
            current=getattr(thread,'sigaltstack',(0,0,4))
            if new:
                try:sp,size,flags=struct.unpack('<QQi4x',bytes(self.read(new,24)))
                except (ValueError,UcError):return self.bsd_return(pc,event,0,14)
                if flags&~4:return self.bsd_return(pc,event,0,22)
                if not flags&4 and size<32768:return self.bsd_return(pc,event,0,12)
            if old:
                if not self.writable_pointer(old,24):return self.bsd_return(pc,event,0,14)
                self.machine.mem_write(old,struct.pack('<QQi4x',*current))
            if new:thread.sigaltstack=(sp,size,flags) if not flags&4 else (0,0,4)
            return self.bsd_return(pc,event,0,0)
        if number==184: # sigreturn(uctx, infostyle, token), xnu bsd/dev/arm/unix_signal.c. Infostyles UC_SET_ALT_STACK (0x40000000) and UC_RESET_ALT_STACK
            # (0x80000000) only set or clear the thread's SS_ONSTACK and return 0, before anything is read: real libsystem longjmp sends the reset
            # (first needed 2026-12-06: dash). Any other form returns from a signal handler, and BSD signals are not delivered here: stop by name.
            uctx,style=read_x(self.machine,2);style&=0xffffffff;thread=self.current
            event=dict(kind='bsd',number=184,pc=hex(pc),uctx=hex(uctx),infostyle=hex(style));self.record(event)
            if style in (1,30): # UC_TRAD, UC_FLAVOR: the return from a handler arm64_signals.sendsig started. It sets every register, pc included.
                from arm64_signals import sigreturn
                token=self.machine.reg_read(regs.UC_ARM64_REG_X2);event.update(token=hex(token));return sigreturn(self,uctx,style,token)
            if style not in (0x40000000,0x80000000):raise ValueError(f'sigreturn with infostyle {style:#x} (a return from a signal handler) is not implemented')
            sp,size,flags=getattr(thread,'sigaltstack',(0,0,4))
            thread.sigaltstack=(sp,size,flags|1 if style==0x40000000 else flags&~1)
            return self.bsd_return(pc,event,0,0)
        if number==117: # getrusage(who, struct rusage *), xnu kern_resource.c. First needed 2026-12-05: real clang-stat-cache timing itself.
            # RUSAGE_SELF 0 / RUSAGE_CHILDREN -1, else EINVAL. The values are this task's host process's (and its reaped children's): the real CPU time
            # it spent, which includes the emulator's own work. Layout (Darwin sys/resource.h, LP64, 144 bytes): ru_utime, ru_stime (timeval:
            # i64 seconds, i32 microseconds, 4 pad), then 14 longs. ru_maxrss is bytes on Darwin, kilobytes on Linux.
            import resource
            who,buffer=read_x(self.machine,2);who=struct.unpack('<i',struct.pack('<I',who&0xffffffff))[0]
            event=dict(kind='bsd',number=117,pc=hex(pc),who=who);self.record(event)
            if who not in (0,-1):return self.bsd_return(pc,event,0,22)
            if not self.writable_pointer(buffer,144):return self.bsd_return(pc,event,0,14)
            usage=resource.getrusage(resource.RUSAGE_SELF if who==0 else resource.RUSAGE_CHILDREN)
            def timeval(seconds):whole=int(seconds);return struct.pack('<qi4x',whole,int((seconds-whole)*1_000_000))
            longs=(usage.ru_maxrss*1024,usage.ru_ixrss,usage.ru_idrss,usage.ru_isrss,usage.ru_minflt,usage.ru_majflt,usage.ru_nswap,usage.ru_inblock,
                   usage.ru_oublock,usage.ru_msgsnd,usage.ru_msgrcv,usage.ru_nsignals,usage.ru_nvcsw,usage.ru_nivcsw)
            self.machine.mem_write(buffer,timeval(usage.ru_utime)+timeval(usage.ru_stime)+struct.pack('<14q',*longs))
            return self.bsd_return(pc,event,0,0)
        if number in (230,417): # poll, poll_nocancel. First needed 2026-12-05: real SWBBuildService waiting on a build tool's output pipes.
            from arm64_select import poll_call
            args=read_x(self.machine,8);event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args],thread=self.current.ident)
            self.record(event)
            return poll_call(self,args,pc,event)
        if number==410: # __sigsuspend_nocancel(mask): waits for a signal. No signal is ever delivered in this guest, so the thread stays parked: how a real XPC service's main thread ends xpc_main, its work done on other threads.
            event=dict(kind='bsd',number=number,pc=hex(pc));self.record(event);self.active_event=event
            self.block(pc,dict(on='sigsuspend'))
            return
        if number in (334,423): # __semwait_signal(cond,mutex,timeout,relative,sec,nsec) and its _nocancel twin, as real nanosleep, usleep and sleep use them: xnu kern_sig.c, returning ETIMEDOUT at the deadline. Its semaphore is the
            # thread's own and nothing here signals it; any other form stops by name.
            args=read_x(self.machine,6)
            event=dict(kind='bsd',number=number,pc=hex(pc),arguments=[hex(v) for v in args]);self.record(event)
            if args[1]&0xffffffff or args[2]&0xffffffff!=1 or args[3]&0xffffffff!=1:raise ValueError(f'__semwait_signal form {[hex(v) for v in args[:4]]} is not implemented')
            self.active_event=event
            self.block(pc,dict(on='semwait_signal'),guest_time.monotonic_ns()+args[4]*1000000000+(args[5]&0xffffffff),lambda thread:self.wake(thread,60,True))
            return
        self._expire()
        if number==336:
            args=read_x(self.machine,6)
            if args[0]==2 and (args[2]==18 or args[2] in (3,13,17,20) and args[1]!=self.guest_pid):
                # PROC_PIDT_BSDINFOWITHUNIQID, and the same questions about another task of the run (its real host pid, so /proc says whose child it is and
                # whether it has ended). First needed 2026-11-30: real launchd_sim, about itself and the jobs it starts. Unknown pid: ESRCH.
                from arm64_codesign import executable_of
                pid=args[1]&0xffffffff;flavor=args[2];needed={3:136,13:64,17:56,18:192,20:40}[flavor]
                event=dict(kind='bsd',number=number,pc=hex(pc),call=2,pid=pid,flavor=flavor);self.record(event)
                path=self.main_path if pid==self.guest_pid else executable_of(pid);parent=self.guest_ppid;group=self.guest_pgid;status=2
                if path is not None and pid!=self.guest_pid:
                    try:
                        with open(f'/proc/{pid}/stat') as stream:fields=stream.read().rsplit(')',1)[1].split()
                        parent,group=int(fields[1]),int(fields[2]);status=5 if fields[0] in 'ZX' else 2
                    except OSError:path=None
                if path is None:return self.bsd_return(pc,event,0,3)
                if args[5]<needed:return self.bsd_return(pc,event,0,22)
                if not self.writable_pointer(args[4],needed):return self.bsd_return(pc,event,0,14)
                name=os.path.basename(path).encode();ids=(os.geteuid(),os.getegid(),os.getuid(),os.getgid(),os.geteuid(),os.getegid())
                bsd=struct.pack('<12I16s32s5Ii2Q',0x10,status,0,pid,parent,*ids,0,name[:15],name[:31],3,group,0,0xffffffff,0,0,int(self.task_start_ns//1000000000),0)
                unique=(self.main_uuid() if pid==self.guest_pid else bytes(16))+struct.pack('<QQiiQQ',pid,parent,1,1,0,0)
                data={3:bsd,13:struct.pack('<IIII16s8I',pid,parent,group,status,name[:15],0,*ids,0),17:unique,18:bsd+unique,20:bytes(40)}[flavor]
                self.machine.mem_write(args[4],data);return self.bsd_return(pc,event,needed,0)
            if args[0]==2 and args[2] in (2,3): # PROC_PIDTBSDINFO, and PROC_PIDTASKALLINFO, which is that then proc_taskinfo; this virtual task only.
                needed=136 if args[2]==3 else 232
                event=dict(kind='bsd',number=number,pc=hex(pc),call=2,pid=args[1],flavor=args[2]);self.record(event)
                if args[1]!=self.guest_pid:return self.bsd_return(pc,event,0,3)
                if args[5]<needed:return self.bsd_return(pc,event,0,22)
                if not self.writable_pointer(args[4],needed):return self.bsd_return(pc,event,0,14)
                name=os.path.basename(self.main_path or '').encode()
                start_sec,start_ns=divmod(self.task_start_ns,1000000000)
                # LP64, runnable, no virtual controlling tty or application role assigned.
                data=struct.pack('<12I16s32s5Ii2Q',0x10,2,0,self.guest_pid,self.guest_ppid,os.geteuid(),os.getegid(),os.getuid(),os.getgid(),os.geteuid(),os.getegid(),0,name[:15],name[:31],2+len(self.files),self.guest_pgid,0,0xffffffff,0,os.getpriority(os.PRIO_PROCESS,0),start_sec,start_ns//1000)
                if args[2]==2: # proc_taskinfo: sizes and thread counts this kernel really knows; times, faults and message counts are not kept, so they read 0, and virtual size stands in for resident.
                    live=sum(1 for t in self.threads.values() if t.state!='exited')
                    running=sum(1 for t in self.threads.values() if t.state in ('running','runnable'))
                    data+=struct.pack('<6Q12i',self.mapped_bytes,self.mapped_bytes,0,0,0,0,0,0,0,0,0,0,0,0,0,live,running,31)
                self.machine.mem_write(args[4],data)
                return self.bsd_return(pc,event,needed,0)
        if number in (0,180):
            args=read_x(self.machine,8)
            indirect=number==0
            if indirect:
                number=args.pop(0)&0xffffffff
                if number!=180:raise ValueError(f'Indirect Darwin syscall {number} is not implemented')
            # XNU kdebug_trace64 returns immediately when kdebug_enable==0,
            # consistent with this kernel's disabled kdebug commpage field.
            event=dict(kind='bsd',number=number,pc=hex(pc),indirect=indirect,arguments=[hex(v) for v in args]);self.record(event)
            return self.bsd_return(pc,event,0,0)
        if number==347: # getfsstat64: this view exposes one local mount at /.
            buffer,size,flags=read_x(self.machine,3)
            event=dict(kind='bsd',number=347,pc=hex(pc),capacity=size,flags=flags);self.record(event)
            if size&0x80000000:return self.bsd_return(pc,event,0,22)
            if not buffer:return self.bsd_return(pc,event,1,0)
            if size<2168:return self.bsd_return(pc,event,0,0)
            if not self.writable_pointer(buffer,2168):return self.bsd_return(pc,event,0,14)
            import arm64_file_metadata as metadata
            try:
                host=metadata.admitted(self,'/')
                volume=os.statvfs(host);info=os.stat(host)
            except OSError as exc:return self.bsd_return(pc,event,0,metadata.error_code(self,exc))
            data=bytearray(2168)
            struct.pack_into('<IiQQQQQiiIIII',data,0,volume.f_frsize,volume.f_bsize,volume.f_blocks,volume.f_bfree,volume.f_bavail,volume.f_files,volume.f_ffree,info.st_dev&0x7fffffff,0,0,0,self.mount_flags(host),0)
            data[72:78]=b'macrun';data[88:89]=b'/';data[1112:1124]=b'macrun-view\0'
            self.machine.mem_write(buffer,bytes(data));return self.bsd_return(pc,event,1,0)
        if number==191:
            path=self.c_string(self.machine.reg_read(regs.UC_ARM64_REG_X0));which=self.machine.reg_read(regs.UC_ARM64_REG_X1)&0xffffffff
            event=dict(kind='bsd',number=191,pc=hex(pc),path=path,query=which);self.record(event)
            host=self.host_path(path)
            if host is None:return self.bsd_return(pc,event,0,2)
            if which in (11,12): # _PC_CASE_SENSITIVE, _PC_CASE_PRESERVING (Darwin unistd.h): 1, as this view's volume capabilities say (VOL_CAP_FMT_CASE_SENSITIVE|CASE_PRESERVING, arm64_mach fgetattrlist). First asked 2026-12-05 by real clang-stat-cache of the SDK.
                return self.bsd_return(pc,event,1,0)
            query={4:'PC_NAME_MAX',18:'PC_FILESIZEBITS'}.get(which)
            if query is None:raise ValueError(f'pathconf query{which} is not implemented: {path}')
            return self.bsd_return(pc,event,os.pathconf(host,query),0)
        if number==220 and self.answer_getattrlist(pc):return
        if number==461: # getattrlistbulk(dirfd,alist,buffer,size,options). xnu vfs_attrlist.c getattrlistbulk, readdirattr.
            args=read_x(self.machine,5)
            descriptor,buffer,size,options=args[0]&0xffffffff,args[2],args[3],args[4]&0xffffffff
            event=dict(kind='bsd',number=461,pc=hex(pc),descriptor=descriptor,options=hex(options));self.record(event)
            entry=self.files.get(descriptor)
            if entry is None:return self.bsd_return(pc,event,0,9)
            if not entry['directory']:return self.bsd_return(pc,event,0,20) # ENOTDIR
            import arm64_file_metadata as metadata
            request=metadata.read_request(self,args[1])
            if request is None:return self.bsd_return(pc,event,0,14)
            if not metadata.valid(request,options,bulk=True):return self.bsd_return(pc,event,0,22)
            _,_,common,volume,directory,file,fork=request
            event.update(path=entry['path'],common=hex(common),directory=hex(directory),file=hex(file),fork=hex(fork))
            try:names=self.directory_listing(entry)
            except OSError as exc:return self.bsd_return(pc,event,0,metadata.error_code(self,exc))
            index=max(entry['position'],2);data=bytearray();packed=0
            while index<len(names):
                name=names[index][0]
                try:
                    guest=os.path.join(entry['listing_path'],name)
                    child=entry['children'][name]
                    info=os.lstat(child)
                    # A directory stream is a snapshot. Never report a replacement
                    # under the old ID or reach a hidden lower entry on resume.
                    if entry['position'] and index>=entry['position']:
                        _,visible,current=metadata.lookup(self,guest,True)
                        if visible!=child or not os.path.samestat(info,current):
                            return self.bsd_return(pc,event,0,70)
                    from arm64_file_identity import object_id
                    if object_id(child,info,False)!=names[index][1]:return self.bsd_return(pc,event,0,70)
                    payload=self.attribute_payload(guest,child,info,common,0,directory,options|0x21,name=name,fork=fork,file=file,listing_parent=names[0][1])
                except OSError as exc:return self.bsd_return(pc,event,0,metadata.error_code(self,exc))
                if isinstance(payload,int):return self.bsd_return(pc,event,0,payload)
                # Each entry starts with its own length, aligned to 8 only if that still fits. An entry that does not fit waits for the next call.
                length=4+len(payload);aligned=(length+7)&~7
                if aligned<=size-len(data):length=aligned
                if length>size-len(data):break
                data+=(struct.pack('<I',length)+payload).ljust(length,bytes(1));packed+=1;index+=1
            if not packed and index<len(names):return self.bsd_return(pc,event,0,34) # ERANGE: not even one entry fits.
            if data and not self.writable_pointer(buffer,len(data)):return self.bsd_return(pc,event,0,14)
            if data:self.machine.mem_write(buffer,bytes(data))
            entry['position']=index;event.update(returned=packed)
            return self.bsd_return(pc,event,packed,0)
        if number in (48,329): # sigprocmask / __pthread_sigmask, per calling thread.
            how,pointer,old_pointer=read_x(self.machine,3)
            old=getattr(self.current,'signal_mask',0);new=old;error=0
            if pointer:
                try:mask=struct.unpack('<I',bytes(self.read(pointer,4)))[0]&~((1<<8)|(1<<16))
                except (ValueError,UcError):error=14
                if not error:
                    if how==1:new=old|mask
                    elif how==2:new=old&~mask
                    elif how==3:new=mask
                    else:error=22
            if not error and old_pointer and not self.writable_pointer(old_pointer,4):error=14
            if not error:
                if old_pointer:self.machine.mem_write(old_pointer,struct.pack('<I',old))
                self.current.signal_mask=new
            event=dict(kind='bsd',number=number,pc=hex(pc),oldMask=old,newMask=new);self.record(event)
            return self.bsd_return(pc,event,0,error)
        if number==499:
            # work_interval_ctl(operation, id, arg, length), read from real libsystem_kernel: work_interval_create 0x180550b98 (4, id 0, {u64 id,u32 port,u32 flags}, 16; reads the id back),
            # work_interval_notify 0x180564a28 (3, id, arg, 40), work_interval_destroy 0x180564d24 (2, id, NULL, 0). Measured on r58: real AppKit's PerfRegulatorStart, as a scroll begins.
            # work_interval_instance_start 0x180564bfc (6, id, instance, 96), _update 0x180564c4c (7) and _finish 0x180564ca4 (8): the instance is {u64 interval id, u64 instance id at +8, ...}; update and finish do
            # nothing in the library while +8 is zero, so start assigns it, which is inferred to be the kernel's part. Nothing here measures work, so the instance's telemetry stays as the library left it.
            # A work interval is a hint to the scheduler, and this one has no such scheduling: the ids are real and checked, and a notify changes nothing. Operation 5 and joinable intervals stop by name.
            operation,ident,argument,length=read_x(self.machine,4);operation&=0xffffffff
            event=dict(kind='bsd',number=number,pc=hex(pc),operation=operation,id=ident,length=length);self.record(event)
            known=self.__dict__.setdefault('work_intervals',set())
            if operation==4:
                if length!=16 or not self.writable_pointer(argument,16):return self.bsd_return(pc,event,-1,22)
                flags=struct.unpack('<I',bytes(self.machine.mem_read(argument+12,4)))[0]
                if flags&1:raise ValueError(f'work_interval_ctl create with the joinable flag is not implemented: flags {flags:#x}')
                self.next_work_interval=getattr(self,'next_work_interval',0)+1;known.add(self.next_work_interval)
                self.machine.mem_write(argument,struct.pack('<Q',self.next_work_interval))
                return self.bsd_return(pc,event,0,0)
            if operation not in (2,3,6,7,8):raise ValueError(f'work_interval_ctl operation {operation} is not implemented')
            if ident not in known:return self.bsd_return(pc,event,-1,22)
            if operation==2:known.discard(ident)
            if operation in (6,7,8) and (length!=96 or not self.writable_pointer(argument,96)):return self.bsd_return(pc,event,-1,22)
            if operation==6:
                self.next_work_instance=getattr(self,'next_work_instance',0)+1
                self.machine.mem_write(argument+8,struct.pack('<Q',self.next_work_instance))
            return self.bsd_return(pc,event,0,0)
        if number==357: # getaudit_addr: the same unauthenticated session as task_info's audit token.
            address=self.machine.reg_read(regs.UC_ARM64_REG_X0);length=self.machine.reg_read(regs.UC_ARM64_REG_X1)&0xffffffff
            data=struct.pack('<10IQ',self.audit_session['auid'],0,0,0,4,0,0,0,0,self.audit_session['asid'],self.audit_session['flags'])[:min(length,48)]
            event=dict(kind='bsd',number=number,pc=hex(pc),length=length);self.record(event)
            error=0 if not data or self.writable_pointer(address,len(data)) else 14
            if not error and data:self.machine.mem_write(address,data)
            return self.bsd_return(pc,event,0,error)
        return super().bsd_trap(number,pc)
    idle_budget_end=None
    def expire_due(self,now):
        awakened=super().expire_due(now)
        # A thread that a timer makes runnable is always added at the end of
        # the run queue, so the new entries are the ones it woke.
        queued=len(self.run_queue)
        self.timers.expire()
        if len(self.run_queue)>queued:awakened.extend((now,t) for t in list(self.run_queue)[queued:] if t.runnable())
        world=self.__dict__.get('task_world') # A busy thread must not stop this task hearing from its children: idle waits are the only other place that polls.
        if world is not None:world.poll()
        return awakened
    def expire_earliest_deadline(self):
        if os.environ.get('LUMENWING_INPUT_DIR'):
            from arm64_window_input import poll_input
            from arm64_window_input_fast import wait_for_input
            if poll_input(self):return
            waits=[t.deadline for t in self.threads.values() if t.state=='blocked' and t.deadline is not None]
            deadlines=[*waits,*([self.timers.next_deadline()] if self.timers.next_deadline() is not None else [])]
            now=guest_time.monotonic_ns()
            if self.idle_budget_end is not None and now>self.idle_budget_end:raise ValueError('Run time budget ended while every thread was idle, waiting for input')
            remaining=(min(deadlines)-now)/1e9 if deadlines else .1
            if remaining>0:
                # A real input notification interrupts the wait. A timer is
                # expired only once its actual deadline has arrived below.
                wait_for_input(self,min(.1,remaining))
                if poll_input(self):return
                if not deadlines or guest_time.monotonic_ns()<min(deadlines):return
        timer=self.timers.next_deadline()
        if timer is None:return super().expire_earliest_deadline()
        waits=[t.deadline for t in self.threads.values() if t.state=='blocked' and t.deadline is not None]
        if waits and min(waits)<timer:return super().expire_earliest_deadline()
        # A real kernel just sleeps, however far away the timer is, so an idle app stays alive. Only this run's own time budget ends the wait.
        now=guest_time.monotonic_ns();remaining=timer-now;budget=self.idle_budget_end
        if budget is not None and min(timer,now+60_000_000_000)>budget:
            raise ValueError(f'Run time budget ended while every thread was idle; the next timer was {remaining/1e9:.1f} s away')
        if remaining>0:guest_time.sleep(min(remaining,60_000_000_000)/1e9)
        self.timers.expire()
    def remove_port(self,name,port):
        # Match _port()'s normalization when a receive-only name is destroyed
        # before any queue operation: its allocation placeholder is not a
        # user send reference. Notification credits are added after this.
        if port.get('receive') and not port.get('send') and name not in self.ipc_ports:
            port['urefs']=0
        if port.get('server_held'):
            # A port a built-in server owns (its memory objects) shares the guest's name space, so the client's last send right going away
            # used to delete the server's own object; measured 2026-11-29: the next client was handed a dead name. Only the send right goes.
            port['urefs']=0;port['send']=False;return
        request=port.pop('pdrequest',None)
        if request and port.get('receive') and port['kind']=='guest':
            # xnu ipc_port_destroy, ipc_notify_port_destroyed: a port with a port-destroyed request is not destroyed. Its receive right, with the messages queued in it, goes to the request's send-once right, in MACH_NOTIFY_PORT_DESTROYED. Measured asker: real libdispatch, once real LaunchServices connected, in the save panel rehearsal.
            target=self._port(request.name)
            if target is not None and (target.get('receive') or target.get('link')):
                target['transit_refs']-=1
                state=self.ipc_ports.get(name)
                if state:
                    while state['waiters']:self.wake(state['waiters'].popleft()['thread'],RCV_PORT_DIED)
                for psname in list(port.get('sets',())):
                    if psname in self.ports:self.ports[psname]['members'].discard(name)
                port['sets']=set()
                right=Right(name,16,16);port['receive']=False;port['in_transit']=True;port['transit_refs']=port.get('transit_refs',0)+1
                notice=Message(0x80000000|18,request.name,0,0,69,b'',[dict(kind='port',name=name,disposition=16,right=right)],destination_type=18,sender_audit=bytes(32))
                if target.get('link'):target['link'].forward(request.name,target,notice) # The request came with a right moved from another task, and it goes home.
                else:self._enqueue(request.name,notice)
                return
        elif request:raise ValueError(f'Port-destroyed notification on a {port["kind"]} port without its receive right is not implemented, for {name:#x}: '+str({key:(str(value)[:40]) for key,value in port.items() if key!='pdrequest'}))
        # xnu ipc_right_delta: a receive right dying under a send right leaves a dead name, and ipc_port_dnnotify says dead name; an entry going away says port deleted.
        request=port.pop('request',None)
        if request:
            if port.get('receive') and ((port.get('send') and port['urefs']) or port.get('send_once',0)):self._fire_dead_name(request['right'],name)
            else:self._fire_request(request['right'],65,name)
        state=self.ipc_ports.get(name)
        if port['kind']=='portset':
            for member in port['members']:
                if member in self.ports:self.ports[member].get('sets',set()).discard(name)
            if state:
                while state['waiters']:self.wake(state['waiters'].popleft()['thread'],RCV_PORT_DIED)
            return super().remove_port(name,port)
        discarded=()
        if state and port.get('receive'):
            while state['waiters']:self.wake(state['waiters'].popleft()['thread'],RCV_PORT_DIED)
            discarded=state['queue'];state['queue']=collections.deque()
            for psname in list(port.get('sets',())):
                if psname in self.ports:self.ports[psname]['members'].discard(name)
            port['sets']=set()
        if port.get('receive') and ((port.get('send') and port['urefs']) or port.get('send_once',0) or port.get('transit_refs',0)):
            # Receive-right destruction conserves outstanding rights even
            # when the queue has never been materialized by _port().
            self._mark_dead_name(port)
            for message in discarded:self._discard_message(message)
            return
        result=super().remove_port(name,port)
        for message in discarded:self._discard_message(message)
        return result
    def port_mod_refs(self,task,name,right,delta):
        if task!=self.SELF:return 16
        port=self.ports.get(name)
        if port and port['kind']=='guest' and right==2:
            # ipc_right_delta: a send-once right may be inspected (delta 0)
            # or destroyed (-1), but cannot acquire additional user refs.
            if not port.get('send_once',0):return 17
            signed=delta-(1<<32) if delta&(1<<31) else delta
            if signed==0:return 0
            if signed!=-1:return 18
            self._consume(Right(name,18,18))
            self._discard_message(Message(0,0,0,0,0,b'',reply=Right(name,18,18)))
            return 0
        if port and port['kind']=='portset':
            if right!=3:return 17
            signed=delta-(1<<32) if delta&(1<<31) else delta
            if signed==0:return 0
            if signed!=-1:return 18
            self.remove_port(name,port);return 0
        if port and port['kind']=='dead':
            if right!=4:return 17
            signed=delta-(1<<32) if delta&(1<<31) else delta
            if port['urefs']+signed<0:return 18
            port['urefs']+=signed
            if not port['urefs'] and not port.get('transit_refs',0):super().remove_port(name,port)
            return 0
        if port and port['kind']=='guest' and right==0:
            self._port(name)
            if not self._has_send(port):return 17
            signed=delta-(1<<32) if delta&(1<<31) else delta
            if port['urefs']+signed<0:return 18
            if port['urefs']+signed>65535:return 19
            port['urefs']+=signed
            if not port['urefs']:port['send']=False
            self._check_no_senders(name)
            return 0
        return super().port_mod_refs(task,name,right,delta)
    def port_deallocate(self,task,name):
        port=self.ports.get(name)
        if task==self.SELF and port and port['kind']=='dead':return self.port_mod_refs(task,name,4,0xffffffff)
        if task==self.SELF and port and port['kind']=='guest' and not self._has_send(port) and port.get('send_once',0):
            # ipc_right_dealloc sends MACH_NOTIFY_SEND_ONCE for an unused
            # reply right. The ordinary send-right path would return 17 and
            # leave both the reply right and its waiting client stranded.
            return self.port_mod_refs(task,name,2,0xffffffff)
        if task==self.SELF and port and port['kind']=='guest':return self.port_mod_refs(task,name,0,0xffffffff)
        return super().port_deallocate(task,name)
    def kernel_rpc(self,port,name,message,bits,body):
        import arm64_scout
        if not arm64_scout.enabled():return self._kernel_rpc(port,name,message,bits,body)
        try:return self._kernel_rpc(port,name,message,bits,body)
        except Exception as error:
            if not (arm64_scout.is_named_stop(error) or arm64_scout.skips(error)):raise
            arm64_scout.note(self,'kernel rpc',f'{message} to a {port["kind"]} port: {arm64_scout.described(error)}',f'MIG {arm64_scout.MIG_BAD_ID}')
            return False,bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',arm64_scout.MIG_BAD_ID)
    def _kernel_rpc(self,port,name,message,bits,body):
        if port['kind'] in ('debug_task','debug_thread'):
            from arm64_debug_task import rpc
            return rpc(self,port,message,bits,body)
        engine=self.__dict__.get('exceptions')
        if engine is not None:
            reply=engine.rpc(port,name,message,bits,body)
            if reply is not None:return reply
        if message==3405 and self.__dict__.get('task_metrics_store') is not None: # LUMENWING_TASK_METRICS=1
            from arm64_task_measure import answer
            reply=answer(self,port,name,message,body)
            if reply is not None:return reply
        if port['kind'] in ('task','task_name') and message==3405 and len(body)==16 and struct.unpack_from('<I',body,8)[0] in (22,23):
            # TASK_VM_INFO and TASK_VM_INFO_PURGEABLE (IDEFoundation's live
            # memory gauge) need resident/compressed/footprint ledgers which
            # this kernel does not keep. Refuse that data explicitly, with
            # XNU's short-count validation for the oldest 36-word revision.
            count=struct.unpack_from('<I',body,12)[0];ndr=bytes((0,0,0,0,1,0,0,0))
            return False,ndr+struct.pack('<i',4 if count<36 else 46)
        if port['kind']=='thread' and message==3613:
            # There is no Mach exception-delivery engine in this runtime.
            # Refuse installing a handler explicitly rather than registering
            # one which would never receive exceptions. Clearing the absent
            # per-thread table is a real no-op.
            if (len(body)!=36 or struct.unpack_from('<I',body)[0]!=1 or
                    body[14]!=19 or body[15]!=0):raise ValueError('Malformed thread_set_exception_ports request')
            ndr=bytes((0,0,0,0,1,0,0,0));handler=struct.unpack_from('<I',body,4)[0];mask=struct.unpack_from('<I',body,24)[0]
            thread=next((t for t in self.threads.values() if t.port==name),None)
            if thread is None or mask&~0x3ffe:return False,ndr+struct.pack('<i',4)
            if thread.state=='exited':return False,ndr+struct.pack('<i',5)
            return False,ndr+struct.pack('<i',46 if handler else 0)
        if port['kind']=='thread' and message==3614:
            # thread_get_exception_ports, ipc_tt.c: a live thread whose
            # exception-action table has never been installed returns zero
            # handlers. Setting/swapping handlers is still unsupported.
            if len(body)!=12:raise ValueError('Malformed thread_get_exception_ports request')
            ndr=bytes((0,0,0,0,1,0,0,0));mask=struct.unpack_from('<I',body,8)[0]
            thread=next((t for t in self.threads.values() if t.port==name),None)
            if thread is None or mask&~0x3ffe:return False,ndr+struct.pack('<i',4)
            if thread.state=='exited':return False,ndr+struct.pack('<i',5)
            if getattr(thread,'exception_actions',None) is not None:raise ValueError('Reading installed thread exception actions is not implemented')
            # MIG's handler array is fixed at 32 descriptors even when the
            # SameCount scalar arrays are empty. The native client validates
            # all descriptor types before reading masksCnt.
            null_port=struct.pack('<IIHBB',0,0,0,17,0)
            return True,struct.pack('<I',32)+null_port*32+ndr+struct.pack('<I',0)
        if port['kind'] in ('task','task_name') and message==3405 and len(body)==16 and struct.unpack_from('<I',body,8)[0] in (1,3,18):
            # TASK_ABSOLUTETIME_INFO (1, eight words) needs separate total
            # and live thread CPU clocks. Host worker times include emulation.
            # TASK_BASIC_INFO_64_2 (task_info.h): ten words, including the task's
            # resident-memory ledger and terminated-thread user/system times.
            # This kernel does not maintain those ledgers. Return an explicit
            # KERN_NOT_SUPPORTED instead of claiming mapped bytes are resident
            # or inventing CPU times. TASK_THREAD_TIMES_INFO (3, four words)
            # needs per-thread user/system accounting, also absent. XNU permits
            # task_info on a name port.
            ndr=bytes((0,0,0,0,1,0,0,0));flavor,count=struct.unpack_from('<II',body,8)
            if count<{1:8,3:4,18:10}[flavor]:return False,ndr+struct.pack('<i',4)
            return False,ndr+struct.pack('<i',46)
        if port['kind']=='task' and message==4817:
            from arm64_memory_entry import make_entry
            return make_entry(self,bits,body)
        if port['kind']=='task_name' and message==3405 and len(body)==16: # task_info on a name port: only TASK_AUDIT_TOKEN (15), which xnu allows there. The token this
            # kernel gives that task's own messages, since every task of a run has one user and session here.
            flavor,count=struct.unpack_from('<II',body,8);ndr=bytes((0,0,0,0,1,0,0,0))
            if flavor==15:
                if count<8:return False,ndr+struct.pack('<i',4)
                return False,ndr+struct.pack('<iI',0,8)+self._audit()[:20]+struct.pack('<i',port['pid'])+self._audit()[24:]
        if port['kind']=='task' and message==3402: # task_threads(task,&list,&count): every live thread's port, one send right each, out of line. First asked 2026-11-30: objc4 of the
            # iOS simulator runtime, before it frees old method caches.
            ports=[t.port for t in self.threads.values() if t.state!='exited']
            error,address=self.map_anonymous(0,(4*len(ports)+self.PAGE-1)&~(self.PAGE-1),1,0,3);ndr=bytes((0,0,0,0,1,0,0,0))
            if error:return False,ndr+struct.pack('<i',error)
            for value in ports:self.ports[value]['urefs']+=1;self.ports[value]['send']=True
            self.machine.mem_write(address,struct.pack(f'<{len(ports)}I',*ports))
            return True,struct.pack('<I',1)+struct.pack('<QBBBBI',address,0,1,17,2,len(ports))+ndr+struct.pack('<I',len(ports))
        if port['kind']=='thread' and message==3603: # thread_get_state(thread,flavor,&state,&count). ARM_THREAD_STATE64 (6): x0-x28, fp, lr, sp, pc, cpsr, flags.
            from arm64_threads import CONTEXT
            from unicorn import arm64_const as regs
            if len(body)!=16:raise ValueError('Malformed thread_get_state request')
            flavor,count=struct.unpack_from('<II',body,8);ndr=bytes((0,0,0,0,1,0,0,0))
            thread=next((t for t in self.threads.values() if t.port==name and t.state!='exited'),None)
            if thread is None:return False,ndr+struct.pack('<i',4)
            if flavor!=6:raise ValueError(f'thread_get_state flavor {flavor} is not implemented')
            if count<68:return False,ndr+struct.pack('<i',4)
            values=[thread.context[i] if thread.context is not None else self.machine.reg_read(register) for i,register in enumerate(CONTEXT[:34])]
            return False,ndr+struct.pack('<iI33Q2I',0,68,*values[:33],values[33]&0xffffffff,0)
        if port['kind']=='task' and message==3403: # mach_ports_register(task,ports,count), xnu ipc_tt.c: up to three send rights a task's children inherit.
            # 27.2's routine carries three port descriptors, COPY_SEND, and nothing else (measured 2026-11-30: real launchd_sim, its own service port in slot 0).
            if len(body)!=40 or struct.unpack_from('<I',body)[0]!=3 or any(body[4+12*i+10]!=19 or body[4+12*i+11] for i in range(3)):raise ValueError(f'Malformed mach_ports_register request: {body.hex()}')
            ndr=bytes((0,0,0,0,1,0,0,0));names=[struct.unpack_from('<I',body,4+12*i)[0] for i in range(3)]
            for value in names:
                if value and not self._has_send(self._port(value)):return False,ndr+struct.pack('<i',17)
            for value in self.__dict__.get('registered_ports',()):
                if value and value in self.ports and self.ports[value].get('special_refs'):self.ports[value]['special_refs']-=1
            for value in names:
                if value:self.ports[value]['special_refs']=self.ports[value].get('special_refs',0)+1
            self.registered_ports=names;return False,ndr+struct.pack('<i',0)
        if port['kind']=='task' and message==3404: # mach_ports_lookup(task,&ports,&count): all three slots, null where none is registered.
            ndr=bytes((0,0,0,0,1,0,0,0));names=[]
            for value in (list(self.__dict__.get('registered_ports',()))+[0,0,0])[:3]:
                item=self.ports.get(value)
                if item is None or item['kind']=='dead':names.append(0);continue
                item['urefs']+=1;item['send']=True;names.append(value)
            return True,struct.pack('<I',3)+b''.join(struct.pack('<IIHBB',value,0,0,17,0) for value in names) # INFERENCE: the same three port descriptors as 3403
        if port['kind']=='task' and message==3457: # task_create_identity_token(task,&token), xnu osfmk/mach/task.defs
            if len(body)>8:raise ValueError('Malformed task_create_identity_token request')
            # Each call makes a new token naming this task. Using a token stops by name until something implements it.
            token=self.new_port('task_id_token',task=name)
            return True,struct.pack('<IIIHBB',1,token,0,0,17,0) # mach_msg_body_t, then a port descriptor delivering a send right.
        if port['kind']=='task' and message==4811 and len(body)==76:
            object_name=struct.unpack_from('<I',body,4)[0];obj=self.ports.get(object_name)
            if obj and obj['kind']=='memory_object':
                if 'shared_address' in obj and 'region' not in obj:
                    # A MAP_MEM_VM_SHARE entry mapped in its own task: the new mapping uses the same host pages, so writes show on both sides.
                    for base,length in self.allocations.items():
                        if base<=obj['shared_address'] and obj['shared_address']+obj['size']<=base+length and base in self.hosts:
                            host,start=self.hosts[base];obj=dict(obj,region=host,region_shift=start+obj['shared_address']-base);break
                    else:raise ValueError(f"Shared memory entry at {obj['shared_address']:#x} is not over host memory this kernel owns")
                requested,size,mask,flags,offset,copy,current,maximum,inheritance=struct.unpack_from('<QQQiQiiii',body,24)
                ndr=bytes((0,0,0,0,1,0,0,0));page_mask=self.PAGE-1
                return_data_address=bool(flags&0x100000)
                if not return_data_address and offset&page_mask:return False,ndr+struct.pack('<i',4)
                # vm_map_enter_mem_object adds the named entry's data offset
                # before choosing the backing pages and the returned address.
                data_offset=(offset+obj.get('data_offset',0))&page_mask if return_data_address else 0
                offset=(offset+obj.get('data_offset',0))&~page_mask if return_data_address else offset
                span=(size+data_offset+page_mask)&~page_mask
                if not size or offset+span>obj['size'] or inheritance not in (0,1,2):return False,ndr+struct.pack('<i',4)
                if 'snapshot' in obj and (offset or span!=obj['size']):return False,ndr+struct.pack('<i',4) # A copied named entry maps whole.
                if (current|maximum)&~0x47:return False,ndr+struct.pack('<i',4)
                # vm_map_enter_mem_object: IS_MASK requests the intersection
                # with the named entry's protections, not an extra permission.
                if current&0x40:current=(current&7)&obj['protection']
                if maximum&0x40:maximum=(maximum&7)&obj['protection']
                if (current|maximum)&~obj['protection']:return False,ndr+struct.pack('<i',17) # KERN_INVALID_RIGHT, named-entry permission mismatch.
                if current&~maximum:return False,ndr+struct.pack('<i',2)
                if flags&~(self.VM_MAP_FLAGS|0x100000):raise ValueError(f'Unsupported memory-object map flags {flags:#x}')
                source=None if 'snapshot' in obj else obj['region']
                shift=obj.get('region_shift',0)+offset;alias_installed=False
                # Reserve a real backing reference before an OVERWRITE can
                # remove its source mapping. An installed alias owns it; a
                # private copy or a failed map releases the reservation.
                if source is not None:source.retain(shift,span)
                try:
                    error,address=self.map_anonymous(requested,span,flags&~0x100000,mask,current,maximum)
                    if error:return False,ndr+struct.pack('<i',error)
                    if 'snapshot' in obj:
                        self.machine.mem_write(address,obj['snapshot'][offset:offset+span])
                    elif copy:
                        import ctypes
                        self.machine.mem_write(address,ctypes.string_at(source.address+shift,span))
                    else:
                        provisional,provisional_shift=self.hosts[address]
                        self.machine.mem_unmap(address,span)
                        self.machine.mem_map_ptr(address,span,current,source.address+shift)
                        self.hosts[address]=(source,shift);alias_installed=True
                        provisional.release(provisional_shift,span)
                finally:
                    if source is not None and not alias_installed:source.release(shift,span)
                data_address=address+data_offset
                self.record(dict(kind='memory_object',action='map',name=hex(object_name),address=hex(data_address),bytes=size,copy=bool(copy),
                                 role=obj.get('role'),returnDataAddress=return_data_address,mappingBase=hex(address),dataOffset=data_offset))
                return False,ndr+struct.pack('<iQ',0,data_address)
        if port['kind']=='task' and message==3218: # mach_port_set_attributes(task,name,flavor,info[],count), xnu osfmk/ipc/mach_port.c
            if len(body)<20:raise ValueError('Malformed mach_port_set_attributes request')
            target,flavor,count=struct.unpack_from('<IiI',body,8)
            if count>17 or len(body)!=20+4*count:raise ValueError('Malformed mach_port_set_attributes request') # MACH_PORT_INFO_MAX 17
            ndr=bytes((0,0,0,0,1,0,0,0));item=self.ports.get(target)
            # Both flavors below: invalid name KERN_INVALID_RIGHT(17); ipc_port_translate_receive: no entry 15, no receive 17.
            translate=17 if target in (0,0xffffffff) else 15 if item is None else 17 if not item.get('receive') or item['kind']=='portset' else 0
            if flavor==4:
                # Current XNU mach_port.c MACH_PORT_DNREQUESTS_SIZE only
                # checks count and translates the receive right. The old
                # request-table preallocation argument is no longer used.
                return False,ndr+struct.pack('<i',5 if count<1 else translate)
            if flavor==1: # MACH_PORT_LIMITS_INFO: count<1 KERN_FAILURE(5); qlimit>MACH_PORT_QLIMIT_MAX(1024) KERN_INVALID_VALUE(18).
                if count<1:return False,ndr+struct.pack('<i',5)
                qlimit=struct.unpack_from('<I',body,20)[0];error=18 if qlimit>1024 else translate
                if not error:self._port(target);self.ipc_ports[target]['qlimit']=qlimit
                return False,ndr+struct.pack('<i',error)
            if flavor in (5,6): # MACH_PORT_IMPORTANCE_RECEIVER / DENAP_RECEIVER: set ip_impdonation; kobject or special reply
                error=translate # port -> KERN_INVALID_ARGUMENT(4). This kernel stores the flag; it implements no importance donation.
                if not error and (item['kind'] not in ('guest',) or item.get('specialReply')):error=4
                if not error:item['impdonation']=True
                return False,ndr+struct.pack('<i',error)
            raise ValueError(f'mach_port_set_attributes flavor {flavor} is not implemented; no reply was synthesized')
        if port['kind']=='task' and message==3215: # mach_port_extract_right(task,name,msgt,&right,&type). Measured asker: real CA::Render::encode_sync_request, r72, with MACH_MSG_TYPE_MAKE_SEND_ONCE, 21, on its own receive right; real code checks the type comes back 18, send-once, and that the right is a real name.
            # As mach_port_insert_right 21 above: this kernel keeps send-once rights as a count on the port, under the port's own name. Other dispositions stop by name.
            if len(body)!=16:raise ValueError('Malformed mach_port_extract_right request')
            target,kind=struct.unpack_from('<II',body,8)
            item=self.ports.get(target)
            if kind!=21:raise ValueError(f'mach_port_extract_right disposition {kind} is not implemented')
            if item is None:return False,bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',15) # KERN_INVALID_NAME
            if not item.get('receive'):return False,bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',17) # KERN_INVALID_RIGHT
            item['send_once']=item.get('send_once',0)+1
            return True,struct.pack('<IIIHBB',1,target,0,0,18,0)
        if port['kind']=='task' and message==3200: # mach_port_names(task,&names[],&count,&types[],&count), by real libsystem_kernel's _kernelrpc_mach_port_names. Measured asker: real DVTFoundation, r71.
            # Two out-of-line arrays in new guest memory, which the caller frees, then NDR and their counts. Each name this kernel holds a right for, with the same type bits as mach_port_type above. Requests on names are left out: the type here says only which rights.
            if len(body)!=0:raise ValueError('Malformed mach_port_names request')
            names=[];types=[]
            for number,item in sorted(self.ports.items()):
                if item.get('kind')=='dead':kind=1<<20
                elif item.get('kind')=='portset':kind=1<<19
                else:kind=((1<<16) if self._has_send(item) else 0)|((1<<17) if item.get('receive') else 0)|((1<<18) if item.get('send_once',0) else 0)
                if kind:names.append(number);types.append(kind)
            def out_of_line(values):
                data=struct.pack(f'<{len(values)}I',*values)
                if not data:return struct.pack('<QBBBBI',0,0,1,0,1,0)
                result,address=self.map_anonymous(0,len(data),1,0,3)
                if result:raise ValueError(f'mach_port_names could not allocate {len(data)} bytes: {result}')
                self.machine.mem_write(address,data)
                return struct.pack('<QBBBBI',address,0,1,0,1,len(data))
            return True,struct.pack('<I',2)+out_of_line(names)+out_of_line(types)+bytes((0,0,0,0,1,0,0,0))+struct.pack('<II',len(names),len(types))
        if port['kind']=='task' and message==3207: # mach_port_get_refs(task,name,right,*refs), xnu osfmk/ipc/mach_port.c
            if len(body)!=16:raise ValueError('Malformed mach_port_get_refs request')
            target,right=struct.unpack_from('<II',body,8);ndr=bytes((0,0,0,0,1,0,0,0))
            if right>=6:return False,ndr+struct.pack('<i',18) # MACH_PORT_RIGHT_NUMBER: KERN_INVALID_VALUE
            if target in (0,0xffffffff): # A non-valid name holds no send rights and no other kind of right.
                return False,ndr+(struct.pack('<iI',0,0) if right in (0,2) else struct.pack('<i',17))
            item=self.ports.get(target)
            if item is None:return False,ndr+struct.pack('<i',15) # KERN_INVALID_NAME
            dead=item['kind']=='dead';portset=item['kind']=='portset'
            # SEND and DEAD_NAME count user references; RECEIVE, SEND_ONCE and PORT_SET are one each; a right not held is 0.
            refs=(item['urefs'] if not dead and not portset and self._has_send(item) else 0) if right==0 else \
                 (1 if item.get('receive') and not portset else 0) if right==1 else \
                 (1 if item.get('send_once',0) else 0) if right==2 else \
                 (1 if portset else 0) if right==3 else \
                 (item['urefs'] if dead else 0) if right==4 else 0
            return False,ndr+struct.pack('<iI',0,refs)
        if port['kind']=='task' and message==3240: # mach_port_is_connection_for_service(task,connection,service,*filter_policy): xnu mach_port.c. No filter policy is configured, so 0.
            if len(body)!=16:raise ValueError('Malformed mach_port_is_connection_for_service request')
            connection,service=struct.unpack_from('<II',body,8);ndr=bytes((0,0,0,0,1,0,0,0));item=self.ports.get(connection)
            if item is None or not item.get('receive') or item.get('service_parent')!=service:return False,ndr+struct.pack('<i',4) # KERN_INVALID_ARGUMENT
            return False,ndr+struct.pack('<iQ',0,0)
        if port['kind']=='task' and message==3229: # mach_port_set_context(task,name,context): xnu mach_port.c. First asked 2026-11-30 by a real CoreSimulator service
            # booting a device, which ended at "Failed to set port context" without it. The value is read back by mach_port_get_context and in receive trailers.
            if len(body) not in (20,24):raise ValueError(f'Malformed mach_port_set_context request: {body.hex()}')
            target=struct.unpack_from('<I',body,8)[0];context=struct.unpack_from('<Q',body,len(body)-8)[0];item=self.ports.get(target)
            error=17 if target in (0,0xffffffff) else 15 if item is None else 17 if not item.get('receive') else 4 if item.get('strict_guard') else 0
            ndr=bytes((0,0,0,0,1,0,0,0))
            if not error:
                item['context']=context
                # In xnu a guard is the port's context (ip_context): setting the context of a non-strict guarded port moves its guard too. Measured
                # 2026-11-30: real tccd set the context of a guarded connection port, then destructed it with that new value as the guard.
                if item.get('guard') is not None:item['guard']=context
            return False,ndr+struct.pack('<i',error)
        if port['kind']=='task' and message==3228: # mach_port_get_context
            if len(body)!=12:raise ValueError('Malformed mach_port_get_context request')
            target=struct.unpack_from('<I',body,8)[0];item=self.ports.get(target)
            error=17 if target in (0,0xffffffff) else 15 if item is None else 17 if not item.get('receive') else 0
            ndr=bytes((0,0,0,0,1,0,0,0))
            if error:return False,ndr+struct.pack('<i',error)
            context=0 if item.get('strict_guard') else item.get('context',0)
            return False,ndr+struct.pack('<iQ',0,context)
        if port['kind']=='task' and message==3420: # task_policy_set
            if len(body)<16:raise ValueError('Malformed task_policy_set request')
            flavor,count=struct.unpack_from('<II',body,8)
            if len(body)!=16+4*count:raise ValueError('Malformed task_policy_set policy count')
            if flavor!=8:raise ValueError(f'task_policy_set flavor {flavor} is not implemented')
            # TASK_BASE_QOS_POLICY, xnu task_policy.c: fewer than 2 values or a tier outside its range is KERN_INVALID_ARGUMENT, else the tiers are stored and it succeeds.
            # A tier is a scheduling hint with no promise to keep, so storing it is true on this FIFO scheduler too, which acts on none. Was KERN_NOT_SUPPORTED, which real CF logged as a failure.
            values=struct.unpack_from('<'+str(count)+'I',body,16)
            def tier_valid(tier,top):return tier==0 or (top<<16)|1<=tier<=(top<<16)|6 # UNSPECIFIED, or TIER_0..TIER_5 in mach/task_policy.h, as read from the 27.2 SDK.
            valid=count>=2 and tier_valid(values[0],0xff) and tier_valid(values[1],0xfe)
            self.record(dict(kind='task',action='policy',flavor=flavor,policy=list(values),valid=valid))
            if not valid:return False,bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',4)
            self.__dict__['task_base_qos']=values[:2]
            return False,bytes((0,0,0,0,1,0,0,0))+struct.pack('<i',0)
        if port['kind']=='task' and message==3405 and len(body)==16 and struct.unpack_from('<I',body,8)[0]==15:
            ndr=bytes((0,0,0,0,1,0,0,0));count=struct.unpack_from('<I',body,12)[0]
            if count<8:return False,ndr+struct.pack('<i',4)
            token=struct.pack('<8I',self.audit_session['auid'],os.geteuid(),os.getegid(),os.getuid(),os.getgid(),self.guest_pid,self.audit_session['asid'],1)
            return False,ndr+struct.pack('<iI',0,8)+token
        if port['kind']=='voucher':return self.vouchers.rpc(port,message,body)
        return super().kernel_rpc(port,name,message,bits,body)

import arm64_port_lifetime_audit as _port_audit
_port_audit.install_kernel(IPCKernel)
