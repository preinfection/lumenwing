"""Opt-in local EXCEPTION_IDENTITY_PROTECTED delivery through actual guest IPC.

XNU mach_exc.defs (2408), thread_act.defs (3613/3614), task.defs (3458).
Only local current-thread BAD_ACCESS/SOFTWARE registrations are admitted.
Guard exceptions, foreign handlers and unsupported behaviors remain refused.
"""
import guest_clock as guest_time
import os,struct,time
from unicorn import UcError,UC_HOOK_MEM_UNMAPPED,UC_ERR_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED,UC_ERR_FETCH_UNMAPPED,UC_MEM_READ_UNMAPPED,UC_MEM_WRITE_UNMAPPED,UC_MEM_FETCH_UNMAPPED,arm64_const as regs

NDR=bytes((0,0,0,0,1,0,0,0))
SUPPORTED_MASK=0x22
BEHAVIOR=0x80000004

class ExceptionDelivery:
    def __init__(self,kernel):
        self.k=kernel;self.last_fault=None;self.pending={};self.attempts={};self.emulation_epoch=0
        kernel.machine.exception_delivery=self
        self.hook=kernel.machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.note_fault)
    def note_fault(self,machine,access,address,size,value,user):
        self.last_fault=dict(address=address,size=size,access=access,epoch=self.emulation_epoch)
        return False
    def begin_emulation(self):
        # Dynarmic's PC inside a memory hook can be the block-entry PC. Bind
        # the actual failed address/access to this emu_start, not that stale PC.
        self.emulation_epoch+=1;self.last_fault=None
    @staticmethod
    def error(code):return False,NDR+struct.pack('<i',code)
    def rpc(self,port,name,message,bits,body):
        if port['kind']=='task_id_token' and message==3458:
            if len(body)!=12 or body[:8]!=NDR:raise ValueError('Malformed task identity-token conversion')
            flavor=struct.unpack_from('<I',body,8)[0]
            if flavor>3 or port.get('task')!=self.k.SELF:return self.error(4)
            if flavor==3:
                target=self.k.__dict__.get('task_name_port')
                if target not in self.k.ports or self.k.ports[target]['kind']=='dead':
                    target=self.k.new_port('task_name',pid=self.k.guest_pid);self.k.task_name_port=target
                else:self.k.ports[target]['urefs']+=1
            else:
                target=self.k.SELF;self.k.ports[target]['urefs']+=1
            self.k.ports[target]['send']=True
            return True,struct.pack('<IIIHBB',1,target,0,0,17,0)
        if port['kind']!='thread' or message not in (3613,3614):return None
        thread=next((t for t in self.k.threads.values() if t.port==name),None)
        if thread is None:return self.error(4)
        if thread.state=='exited':return self.error(5)
        if message==3614:
            if len(body)!=12 or body[:8]!=NDR:raise ValueError('Malformed exception-table query')
            mask=struct.unpack_from('<I',body,8)[0]
            if mask&~0x3ffe:return self.error(4)
            grouped={}
            for kind,action in (getattr(thread,'exception_actions',None) or {}).items():
                if mask&(1<<kind):grouped[action]=grouped.get(action,0)|(1<<kind)
            values=[]
            for action,bitsmask in grouped.items():
                handler,behavior,flavor=action;target=self.k._port(handler)
                if target is None or target['kind']=='dead':handler=0xffffffff
                else:target['urefs']+=1;target['send']=True
                values.append((handler,bitsmask,behavior,flavor))
            descriptors=b''.join(struct.pack('<IIHBB',v[0],0,0,17,0) for v in values)
            descriptors+=struct.pack('<IIHBB',0,0,0,17,0)*(32-len(values))
            return True,struct.pack('<I',32)+descriptors+NDR+struct.pack('<I',len(values))+b''.join(struct.pack('<I',v[column]) for column in (1,2,3) for v in values)
        if (len(body)!=36 or struct.unpack_from('<I',body)[0]!=1 or body[8:14]!=bytes(6) or body[14:16]!=bytes((19,0)) or body[16:24]!=NDR):
            raise ValueError('Malformed exception-port registration')
        handler=struct.unpack_from('<I',body,4)[0];mask,behavior,flavor=struct.unpack_from('<III',body,24)
        if mask&~0x3ffe:return self.error(4)
        if handler:
            if mask&~SUPPORTED_MASK or behavior!=BEHAVIOR or flavor!=7 or thread is not self.k.current:return self.error(46)
            target=self.k._port(handler)
            if target is None or target['kind']=='dead' or not self.k._has_send(target):return self.error(4)
            if target['kind']!='guest' or not target.get('receive') or target.get('link'):return self.error(46)
        actions=dict(getattr(thread,'exception_actions',None) or {})
        for kind in range(1,14):
            if not mask&(1<<kind):continue
            old=actions.pop(kind,None)
            if old:
                target=self.k.ports.get(old[0])
                if target:
                    target['transit_refs']-=1;target['send_transit']-=1;self.k._check_no_senders(old[0])
            if handler:
                target=self.k.ports[handler];target['transit_refs']=target.get('transit_refs',0)+1;target['send_transit']=target.get('send_transit',0)+1
                actions[kind]=(handler,behavior,flavor)
        thread.exception_actions=actions or None
        return self.error(0)
    def prepare_fault(self,fault):
        access={UC_ERR_READ_UNMAPPED:UC_MEM_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED:UC_MEM_WRITE_UNMAPPED,UC_ERR_FETCH_UNMAPPED:UC_MEM_FETCH_UNMAPPED}
        if not isinstance(fault,UcError) or fault.errno not in access:return False
        pc=self.k.machine.reg_read(regs.UC_ARM64_REG_PC);record=self.last_fault
        if not record or record['epoch']!=self.emulation_epoch or record['access']!=access[fault.errno]:return False
        if not (getattr(self.k.current,'exception_actions',None) or {}).get(1):return False
        self.prepared=(1,(1,record['address']),pc,fault)
        return True
    def deliver_prepared(self):
        kind,codes,pc,fault=self.prepared;self.prepared=None
        return self.deliver(kind,codes,pc,fault)
    def accepts_software_signal(self,number):
        if number not in (328,37):return False
        k=self.k;target=k.machine.reg_read(regs.UC_ARM64_REG_X0)&0xffffffff;signal=k.machine.reg_read(regs.UC_ARM64_REG_X1)&0xffffffff
        expected=k.current.port if number==328 else k.guest_pid
        return target==expected and signal==6 and bool((getattr(k.current,'exception_actions',None) or {}).get(5))
    def software_signal(self,number,pc):
        if not self.accepts_software_signal(number):return False
        k=self.k;target=k.machine.reg_read(regs.UC_ARM64_REG_X0)&0xffffffff;signal=k.machine.reg_read(regs.UC_ARM64_REG_X1)&0xffffffff
        event=dict(kind='bsd',number=number,pc=hex(pc),signal=signal,target=target)
        k.record(event);k.bsd_return(pc,event,0)
        self.deliver(5,(0x10003,signal),pc+4,ValueError('Native SIGABRT was not handled'))
        return True
    def deliver(self,kind,codes,pc,original):
        from arm64_ipc import Message,Right
        k=self.k;thread=k.current
        action=(getattr(thread,'exception_actions',None) or {}).get(kind)
        if action is None:raise original
        handler,behavior,flavor=action;target=k._port(handler)
        if target is None or target['kind']=='dead' or not target.get('receive') or target.get('link'):raise original
        if thread.ident in self.pending:raise ValueError('Nested exception on an already faulted thread')
        key=(thread.ident,pc,kind,tuple(codes));self.attempts[key]=self.attempts.get(key,0)+1
        if self.attempts[key]>64:raise ValueError('Native exception repeatedly recurred without recovery')
        reply=k.new_port('service',receive=True,send=False);k._port(reply)
        original_x0=k.machine.reg_read(regs.UC_ARM64_REG_X0)
        def answered(message):
            if message['id']!=2508 or message['descriptors'] or len(message['body'])!=12 or message['body'][:8]!=NDR:
                raise ValueError('Malformed protected exception reply; no recovery applied')
            result=struct.unpack_from('<i',message['body'],8)[0]
            if result:raise ValueError(f'Native exception handler declined ({result}); no task/host fallback is implemented') from original
            if self.pending.pop(thread.ident,None)!=reply or thread.state!='blocked' or (thread.wait or {}).get('on')!='mach exception':
                raise ValueError('Exception reply does not match the blocked thread')
            k.wake(thread,original_x0);k.remove_port(reply,k.ports[reply])
            return None
        k.ports[reply]['handler']=answered
        token=k.new_port('task_id_token',task=k.SELF);k.ports[token]['urefs']=0
        token_right=Right(token,17,19);k._consume(token_right)
        reply_right=k._right(reply,21);k._consume(reply_right)
        body=NDR+struct.pack('<QiI2q',thread.ident,kind,2,*codes)
        message=Message(0x80000000,handler,reply,0,2408,body,
            descriptors=[dict(kind='port',name=token,disposition=17,right=token_right)],reply=reply_right,destination_type=17,sender_audit=bytes(32))
        self.pending[thread.ident]=reply;k._enqueue(handler,message)
        event=dict(kind='exception',exception=kind,thread=thread.ident,pc=hex(pc),codes=list(codes),handler=hex(handler),reply=hex(reply))
        k.record(event);k.active_event=event
        def expired(waiter):raise ValueError('Native exception handler did not reply within the supported wait bound') from original
        k.block(pc-4,dict(on='mach exception',reply=hex(reply)),guest_time.monotonic_ns()+30_000_000_000,expired)

def attach(kernel):
    if os.environ.get('LUMENWING_NATIVE_EXCEPTION_PORTS')!='1':return
    kernel.exceptions=ExceptionDelivery(kernel)
    # Unhandled SIGABRT must retain arm64-experiment's existing fatal guard.
