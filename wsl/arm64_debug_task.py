"""Debug a suspended sibling over an inherited guest-only socket.

There is no listener or host PID lookup. A task port requires a live
reply from the guest before it can be published to the debugserver.
"""
import socket
import struct
import time
import weakref

NDR=bytes.fromhex('0000000001000000')

def image_info(kernel):
    """Publish the guest's dyld image table for a suspended debugger."""
    bridge=kernel.debug_bridge
    images=bridge.loader.listed_images()
    process=kernel.process_support
    if not hasattr(kernel,'debug_infos'):
        kernel.debug_infos=bridge.alloc(bytes(256))
        kernel.debug_path=bridge.alloc(process.transitions[-1]['path'].encode()+b'\0')
    entries=b''.join(struct.pack('<QQQ',bridge.image_header(image),
                    kernel.debug_path if i==0 else bridge.image_path(image),0)
                    for i,image in enumerate(images))
    resumed=getattr(process,'debug_resumed',False)
    if entries!=getattr(kernel,'debug_image_bytes',None):
        kernel.debug_array=bridge.alloc(entries)
        kernel.debug_image_bytes=entries
    snapshot=(kernel.debug_array,resumed)
    if snapshot!=getattr(kernel,'debug_snapshot',None):
        info=bytearray(256)
        struct.pack_into('<IIQQBB',info,0,15,len(images),kernel.debug_array,0,0,int(resumed))
        struct.pack_into('<QQ',info,104,kernel.debug_infos,len(images))
        info[160:176]=bridge.cache.read(bridge.cache.base+88,16)
        struct.pack_into('<QQ',info,176,bridge.cache.base,len(images))
        bridge.write(kernel.debug_infos,bytes(info))
        kernel.debug_snapshot=snapshot
    return kernel.debug_infos

def code_stop(machine,address,size,kernel):
    from arm64_runner import Runner
    if address not in kernel.debug_breakpoints:return
    Runner.active.defer(lambda:stop_at(kernel,address))

def stop_at(kernel,address,stepped=False):
    from unicorn.arm64_const import UC_ARM64_REG_PC
    kernel.machine.reg_write(UC_ARM64_REG_PC,address)
    process=kernel.process_support
    process.start_gate=process.debug_exit
    del process.debug_exit
    # Mach ARM single-step reports subcode zero. BRK reports its address.
    process.start_gate.sendall(b'B'+struct.pack('<IQ',kernel.current.port,0 if stepped else address))
    process.wait_for_launch()

def breakpoint_site(kernel,address):
    if not address or address&3:return False
    if any(start<=address and address+4<=end for start,end in kernel.debug_code):return True
    # LLDB steps through a stub by planting a temporary breakpoint at its
    # target (often libswiftCore). Query this stopped task's current image
    # list so neither unloaded libraries nor arbitrary cache pages qualify.
    bridge=getattr(kernel,'debug_bridge',None)
    if bridge is None:return False
    for image in bridge.loader.listed_images():
        for vm,size,off,length,prot in image.segments:
            if not prot&4:continue
            start=vm+image.slide
            if start<=address and address+4<=start+min(size,length):return True
    return False

def breakpoint_request(kernel,request):
    # Keep the original instruction intact. Only the guest CPU hook traps.
    from unicorn import UC_HOOK_CODE
    address,word=struct.unpack_from('<QI',request,1)
    if not getattr(kernel,'debug_attached',False) or not breakpoint_site(kernel,address):return b'E'
    table=kernel.__dict__.setdefault('debug_breakpoints',{})
    if word&0xffe0001f==0xd4200000:
        if address not in table:
            hook=kernel.machine.hook_add(UC_HOOK_CODE,code_stop,kernel,begin=address,end=address)
            table[address]=(word,hook)
    elif address in table and bytes(kernel.read(address,4))==request[9:]:
        kernel.machine.hook_del(table.pop(address)[1])
    else:return b'E'
    if not getattr(kernel.machine,'macrun_shared_backend',False):
        kernel.machine.ctl_remove_cache(address,address+4)
    return b'K'

def serve(kernel,request):
    if request.startswith(b'images:') and len(request)==11:
        bridge=kernel.debug_bridge
        first=struct.unpack_from('<I',request,7)[0]
        images=bridge.loader.listed_images()
        resumed=getattr(kernel.process_support,'debug_resumed',False)
        chunk=bytearray(struct.pack('<II',len(images),int(resumed)))
        for index in range(first,len(images)):
            image=images[index]
            path=str(image.path) if index else kernel.process_support.transitions[-1]['path']
            path=path.encode()
            if len(chunk)+28+len(path)>8000:break
            header=bridge.image_header(image)
            uuid=bridge.image_uuid(header) or bytes(16)
            chunk.extend(struct.pack('<Q16sI',header,uuid,len(path))+path)
        return bytes(chunk)
    if request[:1]==b'W' and len(request)==13:return breakpoint_request(kernel,request)
    if request[:1]==b'M' and len(request)==17:
        from unicorn import UcError
        address,size=struct.unpack_from('<QQ',request,1)
        if size>4096 or address+size>1<<48:return b'E'
        try:data=bytes(kernel.read(address,size))
        except (ValueError,UcError):return b'E'
        for pc,(word,hook) in getattr(kernel,'debug_breakpoints',{}).items():
            if address<=pc and pc+4<=address+size:
                i=pc-address
                data=data[:i]+struct.pack('<I',word)+data[i+4:]
        cursor=address
        for lo,hi,prot in kernel._overlapping_regions(address,address+size):
            if lo<=cursor<=hi and prot&1:cursor=hi+1
            if cursor>=address+size:return b'M'+data
        return b'E'
    if request==b'pid':
        return struct.pack('<I',kernel.guest_pid)
    if request==b'attach':
        if kernel.__dict__.get('debug_attached'):return b'Ealready attached'
        kernel.debug_attached=True
        # Attach converts launch suspension to a pending SIGSTOP exception.
        # debugserver takes its own task_suspend before replying to that stop.
        kernel.debug_suspend_count=0
        return b'S'+struct.pack('<I',kernel.current.port)
    if request in (b'suspend',b'resume') and getattr(kernel,'debug_attached',False):
        if request==b'resume' and not kernel.debug_suspend_count:return b'Einconsistent resume'
        kernel.debug_suspend_count+=1 if request==b'suspend' else -1
        return b'N'+struct.pack('<I',kernel.debug_suspend_count)
    if request==b'threads':
        ports=[t.port for t in kernel.threads.values() if t.state!='exited']
        return b'T'+struct.pack(f'<{len(ports)}I',*ports)
    if len(request)==549 and request[:1]==b't':
        name,message,bits=struct.unpack_from('<III',request,1)
        flavor,count=struct.unpack_from('<II',request,21)
        if (name,message,flavor,count)==(kernel.current.port,3604,15,130):
            control=struct.unpack_from('<Q',request,541)[0]
            if any(request[29:541]) or control&~1:return b'R'+NDR+struct.pack('<i',46)
            kernel.machine.debug_step=kernel if control else None
            return b'R'+NDR+bytes(4)
    if len(request)==13 and request[:1]==b't':
        name,message,bits=struct.unpack_from('<III',request,1)
        if message in (3605,3606) and name in kernel.threads:
            _,reply=kernel.kernel_rpc(kernel.ports[name],name,message,bits,b'')
            return b'R'+reply
    if len(request)==29 and request[:1]==b't':
        name,message,bits=struct.unpack_from('<III',request,1)
        if message in (3603,3612) and any(t.port==name and t.state!='exited' for t in kernel.threads.values()):
            if message==3603 and name==kernel.current.port:
                flavor,capacity=struct.unpack_from('<II',request,21)
                state=None
                if flavor==7:
                    # A software attach has no address fault, ESR or hardware exception.
                    state=getattr(kernel,'debug_exception_state',bytes(16))
                elif flavor==17:
                    from unicorn import arm64_const as regs
                    read=kernel.machine.reg_read
                    state=b''.join(read(getattr(regs,f'UC_ARM64_REG_Q{i}')).to_bytes(16,'little') for i in range(32))
                    state+=struct.pack('<II8x',read(regs.UC_ARM64_REG_FPSR),read(regs.UC_ARM64_REG_FPCR))
                elif flavor==15:
                    state=bytes(512)+struct.pack('<Q',int(bool(getattr(kernel.machine,'debug_step',None))))
                if state is not None:
                    if len(state)>capacity*4:return b'R'+NDR+struct.pack('<i',4)
                    return b'R'+NDR+struct.pack('<iI',0,len(state)//4)+state
            try:
                complex_reply,data=kernel.kernel_rpc(kernel.ports[name],name,message,bits,request[13:])
                if not complex_reply:return b'R'+data
            except ValueError as error:
                return b'E'+str(error).encode()[:512]
    if len(request)>=8:
        message,bits=struct.unpack_from('<II',request)
        if message==4815 and len(request)==32:
            address,depth,count=struct.unpack_from('<QII',request,16)
            if count!=12:return b'Eunsupported submap info count'
            # Flat guest VM, no nested submaps. Return the containing
            # mapping or the next higher one when querying a hole.
            for start,end,prot in kernel._regions():
                if end<address:continue
                info=struct.pack('<IIIQIIHBBIIIHH',prot,prot,1,0,0,1,0,0,2,0,0,0,0,0)
                return b'R'+NDR+struct.pack('<iQQII',0,start,end+1-start,0,12)+info
            return b'R'+NDR+struct.pack('<i',1)
        if message==3405 and len(request)==24: # task_info
            flavor,count=struct.unpack_from('<II',request,16)
            if flavor==17 and count>=4 and hasattr(kernel,'debug_bridge'):
                words=min(count,5)
                return b'R'+NDR+struct.pack('<iI',0,words)+struct.pack('<QQI',image_info(kernel),256,1)[:4*words]
            if flavor==18:
                # At the initial stop no guest thread has run or terminated.
                # As in guest mincore, mapped guest pages are resident. The
                # virtual size additionally includes unbacked reservations.
                if count<10:return b'R'+NDR+struct.pack('<i',4)
                mapped=sum(end+1-start for start,end,_ in kernel.machine.mem_regions())
                virtual=mapped+sum(end-start for start,end in kernel.unbacked)
                return b'R'+NDR+struct.pack('<iIiQQ4ii',0,10,getattr(kernel,'debug_suspend_count',1),virtual,mapped,0,0,0,0,1)
            try:
                complex_reply,data=kernel.kernel_rpc(kernel.ports[kernel.SELF],kernel.SELF,message,bits,request[8:])
                if not complex_reply:return b'R'+data
            except ValueError as error:
                return b'E'+str(error).encode()[:512]
    return b'Eunsupported guest task request'

REPLY_SECONDS=10
# Replies not read yet, by channel. A request that timed out is still answered later, and that answer must not pass for the next request's.
OWED=weakref.WeakKeyDictionary()

def exchange(channel,data):
    """One request and its own reply. Dropping a late reply first counts towards the same REPLY_SECONDS."""
    import select
    deadline=time.monotonic()+REPLY_SECONDS
    def receive(flags=0):
        if not select.select([channel],[],[],max(0,deadline-time.monotonic()))[0]:raise TimeoutError('Guest task stopped replying')
        return channel.recv(8192,flags)
    while OWED.get(channel):
        late=receive(socket.MSG_PEEK)
        if not late:raise ConnectionResetError('Guest task closed its debug channel')
        # A breakpoint (B) or exit (X) belongs to arm64_descriptor_kqueue. Leave it there, and ask nothing until it has been collected.
        if (late[:1],len(late)) in ((b'B',13),(b'X',5)):raise TimeoutError('Guest task has an event to collect before its late reply')
        channel.recv(8192);OWED[channel]-=1
    channel.sendall(data);OWED[channel]=1
    answer=receive()
    OWED[channel]=0
    return answer

def images_for_task(bridge,task):
    port=bridge.debug_kernel.ports.get(task,{})
    if port.get('kind')!='debug_task':return None
    entries=[]
    strings=bridge.__dict__.setdefault('debug_strings',{})
    while True:
        data=exchange(port['channel'],b'images:'+struct.pack('<I',len(entries)))
        if len(data)<=8:raise ValueError('Invalid debug image list')
        count,running=struct.unpack_from('<II',data)
        if count>32768:raise ValueError('Invalid debug image count')
        offset=8
        while offset<len(data):
            if offset+28>len(data) or len(entries)>=count:
                raise ValueError('Invalid debug image record')
            header,uuid,length=struct.unpack_from('<Q16sI',data,offset)
            offset+=28
            if offset+length>len(data):raise ValueError('Truncated debug image path')
            path=data[offset:offset+length]
            offset+=length
            key=(uuid,path)
            if key not in strings:strings[key]=bridge.alloc(uuid+path+b'\0')
            entries.append((header,strings[key],strings[key]+16))
        if len(entries)==count:return entries,running

def obtain(kernel,pid):
    process=kernel.__dict__.get('process_support')
    channel=getattr(process,'debug_targets',{}).get(pid)
    if channel is None:return 0
    try:
        if exchange(channel,b'pid')!=struct.pack('<I',pid):return 0
    except OSError:return 0
    for name,port in kernel.ports.items():
        if port['kind']=='debug_task' and port['channel'] is channel:
            return kernel.send_right(name)
    return kernel.new_port('debug_task',pid=pid,channel=channel)

def thread_right(kernel,channel,thread):
    for name,port in kernel.ports.items():
        if port['kind']=='debug_thread' and port['channel'] is channel and port['remote_thread']==thread:
            return kernel.send_right(name)
    return kernel.new_port('debug_thread',remote_thread=thread,channel=channel)

def attach(kernel,pid,hit=None):
    # Darwin PT_ATTACHEXC, restricted to a suspended guest already opened
    # through task_for_pid. Never issue a host ptrace or process signal.
    from arm64_ipc import Message
    for task,port in list(kernel.ports.items()):
        if port['kind']!='debug_task' or port['pid']!=pid:continue
        kind=6 if hit else 5
        action=port.get('exception_actions',{}).get(1<<kind)
        if not action or action[1]!=0x80000001:return 45
        channel=port['channel']
        stopped=b'S'+hit[:4] if hit else exchange(channel,b'attach')
        if stopped[:1]!=b'S':return 1
        port['attached']=True
        port['attach_acknowledged']=False
        thread=thread_right(kernel,channel,struct.unpack('<I',stopped[1:])[0])
        handler=action[0]
        reply=kernel.new_port('service',receive=True,send=False)
        kernel._port(reply)
        def answered(message):
            if message['id']!=2505 or message['body']!=NDR+bytes(4):
                raise ValueError('Guest debugger declined the attach exception')
            port['attach_acknowledged']=True
            kernel.remove_port(reply,kernel.ports[reply])
        kernel.ports[reply]['handler']=answered
        descriptors=[]
        for name,source in ((thread,17),(task,19)):
            right=kernel._right(name,source)
            kernel._consume(right)
            descriptors.append(dict(kind='port',name=name,disposition=17,right=right))
        response=kernel._right(reply,21)
        kernel._consume(response)
        # EXC_SOFTWARE, EXC_SOFT_SIGNAL, Darwin SIGSTOP.
        body=NDR+struct.pack('<iI2q',kind,2,1 if hit else 0x10003,struct.unpack_from('<Q',hit,4)[0] if hit else 17)
        kernel._enqueue(handler,Message(0x80000000,handler,reply,0,2405,body,
            descriptors=descriptors,reply=response,destination_type=17,sender_audit=bytes(32)))
        return 0
    return 3

def rpc(kernel,port,message,bits,body):
    channel=port['channel']
    if port['kind']=='debug_task' and message==4812 and len(body)==32:
        address,size,attribute,value=struct.unpack_from('<QQII',body,8)
        if (size,attribute,value)==(4,1,6):
            # Emulator hooks are active synchronously. No guest instruction bytes changed.
            return False,NDR+struct.pack('<iI',0,value)
        return False,NDR+struct.pack('<i',46)
    if port['kind']=='debug_task' and message==4806 and len(body)==40:
        pointer=struct.unpack_from('<Q',body,4)[0]
        address,count=struct.unpack_from('<QI',body,28)
        if count!=4 or port.pop('breakpoint_address',None)!=address:
            return False,NDR+struct.pack('<i',2)
        reply=exchange(channel,b'W'+struct.pack('<Q',address)+bytes(kernel.read(pointer,4)))
        return False,NDR+struct.pack('<i',0 if reply==b'K' else 2)
    if port['kind']=='debug_task' and message==4820 and len(body)==40:
        source,size,output,capacity=struct.unpack_from('<QQQQ',body,8)
        page=kernel.PAGE
        base=source&-page
        count=min(capacity,(source+size-base+page-1)//page)
        if count>4096 or source+size>1<<48:return False,NDR+struct.pack('<i',4)
        if count and not kernel.writable_pointer(output,count*4):return False,NDR+struct.pack('<i',1)
        values=[]
        for i in range(count):
            address=base+i*page
            # Guest mincore treats mapped pages as present.
            reply=exchange(channel,struct.pack('<II',4815,0)+NDR+struct.pack('<QII',address,0,12))
            if reply[:1]!=b'R':raise ValueError('Unable to query debug task mapping')
            error=struct.unpack_from('<i',reply,9)[0]
            values.append(int(not error and struct.unpack_from('<Q',reply,13)[0]<=address))
        if count:kernel.machine.mem_write(output,struct.pack(f'<{count}I',*values))
        return False,NDR+struct.pack('<iQ',0,count)
    if port['kind']=='debug_thread' and message==3628:
        # Both guests use the same unsigned ARM64 thread-state representation.
        if len(body)!=296:return False,NDR+struct.pack('<i',4)
        direction,flavor,count=struct.unpack_from('<III',body,8)
        if direction not in (1,2) or flavor!=6 or count!=68 or struct.unpack_from('<I',body,292)[0]<68:
            return False,NDR+struct.pack('<i',4)
        return False,NDR+struct.pack('<iI',0,68)+body[20:292]
    if port['kind']=='debug_task' and message==4804 and len(body)==24:
        source,size=struct.unpack_from('<QQ',body,8)
        if size>16*1024*1024 or source+size>1<<48:return False,NDR+struct.pack('<i',1)
        contents=bytearray()
        for offset in range(0,size,4096):
            amount=min(4096,size-offset)
            chunk=exchange(channel,b'M'+struct.pack('<QQ',source+offset,amount))
            if chunk[:1]!=b'M' or len(chunk)!=amount+1:return False,NDR+struct.pack('<i',1)
            contents.extend(chunk[1:])
        address=0
        if size:
            error,address=kernel.map_anonymous(0,size,1,0,3)
            if error:return False,NDR+struct.pack('<i',error)
            kernel.machine.mem_write(address,bytes(contents))
        return True,struct.pack('<IQBBBBI',1,address,0,1,0,1,size)+NDR+struct.pack('<I',size)
    if port['kind']=='debug_task' and message in (3407,3408) and not body:
        response=exchange(channel,b'suspend' if message==3407 else b'resume')
        if response[:1]!=b'N':return False,NDR+struct.pack('<i',5)
        port['suspend_count']=struct.unpack_from('<I',response,1)[0]
        if not port['suspend_count'] and port.get('attach_acknowledged'):channel.sendall(b'C')
        return False,NDR+bytes(4)
    if port['kind']=='debug_task' and message==3414 and len(body)==12:
        mask=struct.unpack_from('<I',body,8)[0]
        if mask&~0x3ffe:return False,NDR+struct.pack('<i',4)
        actions=port.get('exception_actions',{})
        groups={}
        for bit,action in actions.items():
            if mask&bit:groups[action]=groups.get(action,0)|bit
        descriptors=[]
        for handler,behavior,flavor in groups:
            kernel.send_right(handler)
            descriptors.append(struct.pack('<IIHBB',handler,0,0,17,0))
        empty=struct.pack('<IIHBB',0,0,0,17,0)
        fields=list(groups.values())+[key[1] for key in groups]+[key[2] for key in groups]
        return True,struct.pack('<I',32)+b''.join(descriptors)+empty*(32-len(groups))+NDR+struct.pack('<I',len(groups))+struct.pack(f'<{len(fields)}I',*fields)
    if port['kind']=='debug_task' and message==3413 and len(body)==36:
        count,handler=struct.unpack_from('<II',body)
        mask,behavior,flavor=struct.unpack_from('<III',body,24)
        if count!=1 or mask&~0x3ffe or (handler and not kernel._has_send(kernel._port(handler))):
            return False,NDR+struct.pack('<i',4)
        actions=port.setdefault('exception_actions',{})
        for kind in range(1,14):
            bit=1<<kind
            if mask&bit:
                old=actions.pop(bit,None)
                if old:kernel.port_deallocate(kernel.SELF,old[0])
                if handler:
                    kernel.send_right(handler)
                    actions[bit]=(handler,behavior,flavor)
        return False,NDR+struct.pack('<i',0)
    if port['kind']=='debug_task' and message==3402 and not body:
        reply=exchange(channel,b'threads')
        if reply[:1]!=b'T' or len(reply)%4!=1:raise ValueError('Invalid suspended thread list')
        threads=[item[0] for item in struct.iter_unpack('<I',reply[1:])]
        count=len(threads)
        error,address=kernel.map_anonymous(0,(4*count+kernel.PAGE-1)&~(kernel.PAGE-1),1,0,3)
        if error:return False,NDR+struct.pack('<i',error)
        names=[]
        for thread in threads:
            names.append(thread_right(kernel,channel,thread))
        kernel.machine.mem_write(address,struct.pack(f'<{count}I',*names))
        return True,struct.pack('<IQBBBBI',1,address,0,1,17,2,count)+NDR+struct.pack('<I',count)
    prefix=b't'+struct.pack('<I',port['remote_thread']) if port['kind']=='debug_thread' else b''
    result=exchange(channel,prefix+struct.pack('<II',message,bits)+body)
    if result[:1]==b'R':return False,result[1:]
    raise ValueError(f'Guest task RPC {message} ({body[:48].hex()}): {result[1:].decode(errors="replace")}')
