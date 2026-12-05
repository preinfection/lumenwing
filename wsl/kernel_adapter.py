"""First existing-kernel adapter: registers, mapped memory and real SVC traps.

Full Unicorn hook, mapping and CPU-fallback support is deliberately unavailable:
unsupported interfaces must raise before this adapter can be used for a boot.
"""
import guest_clock as guest_time
from unicorn import (arm64_const as regs,UC_HOOK_CODE,UC_HOOK_MEM_UNMAPPED,UC_HOOK_MEM_PROT,
    UC_HOOK_MEM_READ_UNMAPPED,UC_HOOK_MEM_WRITE_UNMAPPED,UC_HOOK_MEM_FETCH_UNMAPPED,
    UC_HOOK_MEM_READ_PROT,UC_HOOK_MEM_WRITE_PROT,UC_HOOK_MEM_FETCH_PROT,
    UC_MEM_READ_UNMAPPED,UC_MEM_WRITE_UNMAPPED,UC_MEM_FETCH_UNMAPPED,
    UC_MEM_READ_PROT,UC_MEM_WRITE_PROT,UC_MEM_FETCH_PROT,UC_ERR_ARG,UC_ERR_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED,UcError,
    UC_HOOK_INTR,UC_ERR_FETCH_UNMAPPED,UC_ERR_READ_PROT,UC_ERR_WRITE_PROT,UC_ERR_FETCH_PROT,UC_ERR_INSN_INVALID,UC_ERR_EXCEPTION)
import copy,ctypes,sys,time,os
from native_cpu import State
from native_worker import state_dict
from native_cpu import unsigned
from shared_memory import SharedBacking,Segment,find_backing

class CpuSnapshot:
    """Detached CPU state for the existing native scheduler, never VM memory."""
    reg_read=lambda self,register:KernelCpu.reg_read(self,register)
    reg_write=lambda self,register,value:KernelCpu.reg_write(self,register,value)
    def __init__(self,machine):
        self.owner=machine._snapshot_owner;self.state=copy.deepcopy(machine.state);self.registers=machine.registers
    def width(self,register):
        if register==regs.UC_ARM64_REG_XZR:return 8
        if register==regs.UC_ARM64_REG_WZR:return 4
        return self.registers[register][2]//8
    def _do_reg_read(self,register,pointer):
        if not ctypes.cast(pointer,ctypes.c_void_p).value:return UC_ERR_ARG
        try:size=self.width(register);value=self.reg_read(register)
        except (KeyError,ValueError):return UC_ERR_ARG
        ctypes.memmove(pointer,value.to_bytes(size,'little'),size);return 0
    def _do_reg_write(self,register,pointer):
        if not ctypes.cast(pointer,ctypes.c_void_p).value:return UC_ERR_ARG
        try:size=self.width(register)
        except KeyError:return UC_ERR_ARG
        self.reg_write(register,int.from_bytes(ctypes.string_at(pointer,size),'little'));return 0

class KernelCpu:
    macrun_shared_backend=True
    def __init__(self,client,code_domain=0):
        if type(code_domain) is not int or code_domain not in (0,1):raise ValueError('Invalid native code domain')
        self.client=client;self.context=client.op('create')['context'];self.state=state_dict(State());self.hooks={};self.code_hooks={};self.next_hook=1;self._stop_requested=False;self._snapshot_owner=object();self._memory_segments=[]
        if code_domain:
            try:client.op('code_domain',self.context,domain=code_domain)
            except BaseException as error:
                try:client.op('destroy',self.context)
                except BaseException as cleanup:error.add_note('CPU retirement after domain refusal also failed: '+str(cleanup))
                self.context=None;raise
        self.state['pstate']=0x40000000 # Match the existing Unicorn/QEMU reset state.
        self.interrupt_hooks={};self._until=0;self._emu_running=False
        self._installed_code_ranges=None
        self._installed_code_hook_key=None
        self._native_helpers=None
        self._native_clock_config=None;self._native_clock_active=(False,1000000)
        self._owns_client=False;self._dyld_handles=[];self._dyld_counts=[];self._dyld_records=[];self._native_dyld_active=();self._code_hook_generation=0;self._dyld_config_generation=0;self._native_dyld_generation=None
        self.registers={getattr(regs,'UC_ARM64_REG_X'+str(i)):('x',i,64) for i in range(31)}
        self.registers.update({getattr(regs,'UC_ARM64_REG_W'+str(i)):('x',i,32) for i in range(31)})
        for kind,bits in [('Q',128),('V',128),('D',64),('S',32),('H',16),('B',8)]:
            for i in range(32):self.registers[getattr(regs,'UC_ARM64_REG_'+kind+str(i))]=('q',i,bits)
        for key,field,bits in [('PC','pc',64),('SP','sp',64),('NZCV','pstate',32),('FPCR','fpcr',32),('FPSR','fpsr',32),('TPIDR_EL0','tpidr',64),('TPIDRRO_EL0','tpidrro',64)]:
            self.registers[getattr(regs,'UC_ARM64_REG_'+key)]=(field,None,bits)
    def configure_native_clock(self,handle,poll_ns):
        helper=getattr(self,'native_pac_interrupt',None)
        if type(handle) is not int or helper is None or helper[-1]!=handle or helper[0].native_clock!=1 or handle not in self.interrupt_hooks:
            raise ValueError('Worker clocks require the installed native PAC interrupt helper')
        poll_ns=unsigned(poll_ns)
        if not 100000<=poll_ns<=20000000:raise ValueError('Native clock host-poll interval outside bounds')
        if not getattr(self.client,'native_clock',False):return False
        previous=self._native_clock_config;self._native_clock_config=(handle,poll_ns)
        try:self._sync_native_clock()
        except BaseException:self._native_clock_config=previous;raise
        return True
    def _sync_native_clock(self):
        if not getattr(self.client,'native_clock',False):return
        config=self._native_clock_config
        desired=(bool(config and set(self.interrupt_hooks)=={config[0]}),config[1] if config else 1000000)
        if desired==self._native_clock_active:return
        # A transport cancellation may follow worker commitment. Resynchronize
        # before the next execution rather than assume an unacknowledged state.
        self._native_clock_active=None
        self.client.op('native_clock',self.context,enabled=desired[0],poll_ns=desired[1])
        self._native_clock_active=desired
    def close(self):
        if self.context is not None:
            if self.client.owner_pid==os.getpid():self.client.op('destroy',self.context)
            self.context=None;self._memory_segments.clear()
    @property
    def native_helpers(self):
        if self._native_helpers is None:
            from shared_native_helpers import RegisterCallbacks
            self._native_helpers=RegisterCallbacks(self)
        return self._native_helpers
    width=CpuSnapshot.width
    def _do_reg_read(self,register,pointer):
        if not ctypes.cast(pointer,ctypes.c_void_p).value:return UC_ERR_ARG
        try:size=self.width(register);value=KernelCpu.reg_read(self,register)
        except (KeyError,ValueError):return UC_ERR_ARG
        ctypes.memmove(pointer,value.to_bytes(size,'little'),size);return 0
    def _do_reg_write(self,register,pointer):
        if not ctypes.cast(pointer,ctypes.c_void_p).value:return UC_ERR_ARG
        try:size=self.width(register)
        except KeyError:return UC_ERR_ARG
        KernelCpu.reg_write(self,register,int.from_bytes(ctypes.string_at(pointer,size),'little'));return 0
    def ctl_set_cpu_model(self,model):
        if model!=regs.UC_CPU_ARM64_MAX:raise ValueError('Shared backend requires the reviewed ARM64 MAX CPU model')
        self.client.op('keys_off',self.context,enabled=True)
    def ctl_set_page_size(self,size):
        if size!=4096:raise ValueError('Shared backend requires 4096-byte pages')
    def ctl_get_page_size(self):return 4096
    def retire_for_exec(self):
        try:self.close()
        finally:
            if self._owns_client:self.client.close()
    def enable_checked_memory(self):
        if getattr(self,'fast_memory',None) is None:
            from shared_loader_cpu import CheckedMemory
            self.fast_memory=CheckedMemory(self)
        return self.fast_memory
    def install_dyld_metadata(self,records,*,selector_fallback=None,mutable_image_fallback=None):
        if len(records)>32:raise ValueError('Pure dyld metadata table exceeds 32 entries')
        checked=[];addresses=set()
        for record in records:
            if len(record)!=5:raise ValueError('Invalid dyld metadata record')
            address,value,auxiliary,word,kind=record
            unsigned(address);unsigned(value);unsigned(auxiliary);unsigned(word,32);unsigned(kind,32)
            if address%4 or address in addresses or kind>6:raise ValueError('Invalid dyld metadata address/kind')
            if kind==5 and (not getattr(self.client,'native_selector',False) or not callable(selector_fallback)):raise ValueError('Native selector requires a negotiated backend and a real fallback')
            if kind==6 and (not getattr(self.client,'native_mutable_image',False) or not callable(mutable_image_fallback)):raise ValueError('Mutable images require a negotiated backend and a real fallback')
            addresses.add(address);checked.append(record)
        counts=[0]*len(checked);handles=[]
        try:
            for index,(address,value,auxiliary,word,kind) in enumerate(checked):
                def invoke(machine,pc,size,user,index=index,value=value,auxiliary=auxiliary,word=word,kind=kind):
                    if int.from_bytes(machine.mem_read(pc,4),'little')!=word:return
                    a=machine.reg_read(regs.UC_ARM64_REG_X0);b=machine.reg_read(regs.UC_ARM64_REG_X1);result=value
                    if kind==1:result=a&0xffffffff
                    elif kind==2:result=int((a&0xffffffff) in (7,8,9,12))
                    elif kind==3:result=int(auxiliary>=a>>32 if a&0xffffffff==0xffffffff else (value&0xffffffff)==(a&0xffffffff) and value>>32>=a>>32)
                    elif kind==4:result=int((a&0xffffffff)==(b&0xffffffff) and a>>32>=b>>32)
                    elif kind==5:result=selector_fallback(a)
                    elif kind==6:result=mutable_image_fallback(a,b)
                    machine.reg_write(regs.UC_ARM64_REG_X0,result);machine.reg_write(regs.UC_ARM64_REG_PC,machine.reg_read(regs.UC_ARM64_REG_LR));counts[index]+=1
                handles.append(self.hook_add(UC_HOOK_CODE,invoke,begin=address,end=address))
        except BaseException:
            for handle in handles:self.hook_del(handle)
            raise
        for handle in self._dyld_handles:self.hook_del(handle)
        self._dyld_handles=handles;self._dyld_counts=counts;self._dyld_records=list(checked);self._dyld_config_generation+=1
        self._sync_native_metadata()
    def mutable_image_scope(self,block,images):
        if not getattr(self.client,'native_mutable_image',False):raise RuntimeError('Compiled mutable-image scope unavailable')
        unsigned(block);unsigned(images,32)
        if (not block)!=(not images) or block%8 or images>65536:raise ValueError('Invalid granted mutable-image scope')
        self.client.op('mutable_image_scope',self.context,block=block,images=images)
    def _sync_native_metadata(self):
        if not getattr(self.client,'native_dyld_metadata',False):return
        generation=(self._code_hook_generation,self._dyld_config_generation,self._until)
        if self._native_dyld_active is not None and generation==self._native_dyld_generation:return
        desired=[]
        for record,handle in zip(self._dyld_records,self._dyld_handles):
            address=record[0];observers=[h for h,(callback,user,begin,end) in self.code_hooks.items() if begin>end or begin<=address<=end]
            enabled=handle in self.code_hooks and observers==[handle] and self._until!=address
            desired.append(tuple(record)+(enabled,))
        desired=tuple(desired)
        if desired==self._native_dyld_active:self._native_dyld_generation=generation;return
        self._native_dyld_active=None;self._native_dyld_generation=None
        self.client.op('dyld_metadata',self.context,records=desired)
        self._native_dyld_active=desired;self._native_dyld_generation=generation
    def dyld_metadata_counts(self):
        if not getattr(self.client,'native_dyld_metadata',False):return list(self._dyld_counts)
        native=self.client.op('dyld_metadata_counts',self.context)
        if len(native)!=len(self._dyld_counts):raise RuntimeError('Compiled metadata counter shape mismatch')
        return [a+b for a,b in zip(native,self._dyld_counts)]
    def context_save(self):
        if self.context is None:raise ValueError('Closed CPU context')
        return CpuSnapshot(self)
    def _check_snapshot(self,snapshot):
        if self.context is None or not isinstance(snapshot,CpuSnapshot) or snapshot.owner is not self._snapshot_owner:raise ValueError('Foreign or closed CPU snapshot')
    def context_restore(self,snapshot):
        self._check_snapshot(snapshot);self.client.op('clear_exclusive',self.context);self.state=copy.deepcopy(snapshot.state)
    def context_update(self,snapshot):
        self._check_snapshot(snapshot);snapshot.state=copy.deepcopy(self.state)
    def reg_read(self,register):
        if register in (regs.UC_ARM64_REG_XZR,regs.UC_ARM64_REG_WZR):return 0
        if register not in self.registers:raise ValueError('Shared adapter register unsupported')
        field,index,bits=self.registers[register]
        value=self.state[field] if index is None else self.state[field][index]
        if field=='q':value=value[0]|(value[1]<<64)
        return value&((1<<bits)-1)
    def reg_write(self,register,value):
        if register in (regs.UC_ARM64_REG_XZR,regs.UC_ARM64_REG_WZR):return
        if register not in self.registers:raise ValueError('Shared adapter register unsupported')
        field,index,bits=self.registers[register]
        if type(value) is not int:raise TypeError('Expected integer register')
        value&=(1<<bits)-1
        if field=='q':self.state[field][index]=[value&((1<<64)-1),value>>64]
        elif index is None:self.state[field]=value
        else:self.state[field][index]=value
    def mem_read(self,address,size):
        unsigned(address);unsigned(size)
        if not size:return b''
        try:return self.client.read(self.context,address,size)
        except RuntimeError as error:
            if str(error)=='Host read outside mapped guest memory':raise UcError(UC_ERR_READ_UNMAPPED) from error
            raise
    def mem_write(self,address,data):
        unsigned(address);data=memoryview(data).tobytes()
        if not data:return
        # Mach-O segments can exceed one bounded transport packet (locationd
        # has a 25.4 MiB __TEXT). Keep each worker transfer bounded without
        # imposing that packet limit on an already-mapped image segment.
        if len(data)>(1<<64)-address:raise ValueError('Host write address wraps')
        try:
            for offset in range(0,len(data),16*1024*1024):
                self.client.host_write(self.context,address+offset,data[offset:offset+16*1024*1024])
        except RuntimeError as error:
            if str(error)=='Host write outside mapped guest memory':raise UcError(UC_ERR_WRITE_UNMAPPED) from error
            raise
    @staticmethod
    def _page_range(address,size,protection=7):
        unsigned(address);unsigned(size);unsigned(protection,32)
        if address%4096 or not size or size%4096 or address+size>1<<64 or protection&~7:raise ValueError('Invalid native mapping range/protection')
    def _map_backing(self,address,size,protection,backing,offset):
        if getattr(backing,'is_shared_file',False):
            backing.check_protection(offset,size,protection);mapped=[]
            try:
                for piece in backing.pieces(offset,size):
                    target=address+piece['relative']
                    self.client.call(dict(op=piece['op'],context=self.context,address=target,size=piece['size'],offset=piece['offset'],protection=protection),fd=piece['fd'])
                    mapped.append((target,piece['size']))
            except BaseException as error:
                for target,count in reversed(mapped):
                    try:self.client.op('unmap',self.context,address=target,size=count)
                    except BaseException as failure:error.add_note('Partial shared-file map cleanup failed: '+str(failure))
                raise
        else:self.client.call(dict(op='map_shared_memory',context=self.context,address=address,size=size,offset=offset,protection=protection),fd=backing.fd)
        backing._users.add(self)
        self._memory_segments.append(Segment(address,address+size,protection,backing,offset));self._memory_segments.sort(key=lambda segment:segment.begin)
    def mem_map(self,address,size,perms=7):
        self._page_range(address,size,perms);backing=SharedBacking(size);self._map_backing(address,size,perms,backing,0)
    def mem_map_ptr(self,address,size,perms,pointer):
        self._page_range(address,size,perms);unsigned(pointer)
        backing,offset=find_backing(pointer,size)
        if offset%4096:raise ValueError('Host alias offset is not page aligned')
        self._map_backing(address,size,perms,backing,offset)
    def mem_map_private_file(self,address,size,perms,descriptor,offset=0):
        self._page_range(address,size,perms);unsigned(offset)
        if offset%4096:raise ValueError('Private file offset is not page aligned')
        self.client.call(dict(op='map_private_file',context=self.context,address=address,size=size,offset=offset,protection=perms),fd=descriptor)
        # This is a worker-owned COW view, with no raw client pointer to alias.
        return ('private-file',address,size)
    def mem_unmap(self,address,size):
        self._page_range(address,size);self.client.op('unmap',self.context,address=address,size=size)
        remaining=[];end=address+size
        for segment in self._memory_segments:
            if segment.end<=address or segment.begin>=end:remaining.append(segment);continue
            if segment.begin<address:remaining.append(segment.slice(segment.begin,address))
            if segment.end>end:remaining.append(segment.slice(end,segment.end))
        self._memory_segments=remaining
    def mem_protect(self,address,size,perms):
        self._page_range(address,size,perms)
        for segment in self._memory_segments:
            low=max(address,segment.begin);high=min(address+size,segment.end)
            if low<high and getattr(segment.backing,'is_shared_file',False):segment.backing.check_protection(segment.offset+low-segment.begin,high-low,perms)
        self.client.op('protect',self.context,address=address,size=size,protection=perms)
        remaining=[];end=address+size
        for segment in self._memory_segments:
            if segment.end<=address or segment.begin>=end:remaining.append(segment);continue
            low=max(segment.begin,address);high=min(segment.end,end)
            if segment.begin<low:remaining.append(segment.slice(segment.begin,low))
            remaining.append(segment.slice(low,high,perms))
            if high<segment.end:remaining.append(segment.slice(high,segment.end))
        self._memory_segments=remaining
    def mem_regions(self):return iter(self.client.regions(self.context))
    def notify_memory_write(self,address,size):self.client.op('notify_write',self.context,address=address,size=size)
    def hook_add(self,kind,callback,user_data=None,begin=1,end=0):
        if not callable(callback):raise TypeError('Expected callable hook')
        handle=self.next_hook;self.next_hook+=1
        if kind==UC_HOOK_CODE:
            self.code_hooks[handle]=(callback,user_data,begin,end);self._code_hook_generation+=1
            try:self._sync_code_hooks()
            except BaseException:del self.code_hooks[handle];self._code_hook_generation+=1;raise
        elif kind and not kind&~(UC_HOOK_MEM_UNMAPPED|UC_HOOK_MEM_PROT):self.hooks[handle]=(kind,callback,user_data,begin,end)
        elif kind==UC_HOOK_INTR:
            self.interrupt_hooks[handle]=(callback,user_data)
            try:self._sync_native_clock()
            except BaseException:del self.interrupt_hooks[handle];raise
        else:raise ValueError('Shared adapter hook not implemented; boot is unavailable')
        return handle
    def _ensure_code_hooks(self):
        # The scheduler reuses this policy for many execution slices. Public
        # hook changes advance the generation before syncing with the worker.
        until=unsigned(self._until) if self._until else 0
        if self._installed_code_hook_key!=(self._code_hook_generation,until):
            self._sync_code_hooks()
            return
        self._sync_native_metadata()

    def _sync_code_hooks(self):
        # Validate before comparing: bool/float equality must never hide an
        # invalid request that the native ABI would have refused.
        until=unsigned(self._until) if self._until else 0
        ranges=tuple((unsigned(begin),unsigned(end)) for callback,user,begin,end in self.code_hooks.values())
        if until:ranges+=((until,until),)
        if ranges!=self._installed_code_ranges:
            # Cancellation can occur after the worker committed the request.
            # Reinstall the desired policy if that reply was never acknowledged.
            self._installed_code_hook_key=None
            self._installed_code_ranges=None
            self.client.op('hooks',self.context,ranges=ranges)
            self._installed_code_ranges=ranges
        self._installed_code_hook_key=(self._code_hook_generation,until)
        self._sync_native_metadata()
    def hook_del(self,handle):
        if handle in self.hooks:del self.hooks[handle];return
        if handle in self.interrupt_hooks:
            previous=self.interrupt_hooks.copy();del self.interrupt_hooks[handle]
            try:self._sync_native_clock()
            except BaseException:self.interrupt_hooks=previous;raise
            return
        if handle not in self.code_hooks:raise ValueError('Unknown or retired hook')
        previous=self.code_hooks.copy();del self.code_hooks[handle];self._code_hook_generation+=1
        try:self._sync_code_hooks()
        except BaseException:self.code_hooks=previous;self._code_hook_generation+=1;raise
    def emu_stop(self):self._stop_requested=True
    def dispatch_code_hook(self,result):
        if result['reason']!=6 or result['state']!=self.state or result['fault_address']!=self.state['pc']:raise ValueError('Expected current native code-hook boundary')
        pc=self.state['pc'];handled=False
        if self._until and pc==self._until:self.emu_stop();return None
        for callback,user,begin,end in list(self.code_hooks.values()):
            if begin>end or begin<=pc<=end:callback(self,pc,4,user);handled=True
            if self._stop_requested:return None
        if not handled:raise ValueError('A native hook boundary has no matching registered callback')
        if self.state['pc']!=pc:return None
        return self.step_instruction()
    def handle_fault(self,result):
        if result['reason']!=2:return False
        access=result['fault_access'];size=result['fault_size'];address=result['fault_address'];protection=result['detail']
        if access not in (1,2,3) or size not in (1,2,4,8,16) or protection not in (0,1):raise ValueError('Invalid native fault metadata')
        if protection:
            kind,wanted={1:(UC_MEM_READ_PROT,UC_HOOK_MEM_READ_PROT),2:(UC_MEM_WRITE_PROT,UC_HOOK_MEM_WRITE_PROT),3:(UC_MEM_FETCH_PROT,UC_HOOK_MEM_FETCH_PROT)}[access]
        else:
            kind,wanted={1:(UC_MEM_READ_UNMAPPED,UC_HOOK_MEM_READ_UNMAPPED),2:(UC_MEM_WRITE_UNMAPPED,UC_HOOK_MEM_WRITE_UNMAPPED),3:(UC_MEM_FETCH_UNMAPPED,UC_HOOK_MEM_FETCH_UNMAPPED)}[access]
        value=result['fault_value']
        if value&(1<<63):value-=1<<64
        for mask,callback,user,begin,end in list(self.hooks.values()):
            if mask&wanted and (begin>end or begin<=address<=end):
                # Exceptions and cancellations propagate unchanged; they must
                # never become a fabricated zero read or a successful syscall.
                if callback(self,kind,address,size,value,user):return True
        return False
    def run_slice(self,budget=100000):
        self._sync_native_clock()
        self._ensure_code_hooks() # Commit a deferred return policy before any execution.
        if getattr(self.client,'combined_execution',False):result=self.client.execute_state(self.context,self.state,budget)
        else:
            self.client.op('set',self.context,state=self.state)
            result=self.client.op('run',self.context,budget=budget)
        self.state=result['state'];return result
    def step_instruction(self):
        self._sync_native_clock()
        self._ensure_code_hooks() # Commit a deferred return policy before any execution.
        if getattr(self.client,'combined_execution',False):result=self.client.execute_state(self.context,self.state,single_step=True)
        else:
            self.client.op('set',self.context,state=self.state)
            result=self.client.op('step',self.context)
        self.state=result['state'];return result
    def _interrupt(self,number):
        if not self.interrupt_hooks:raise UcError(UC_ERR_EXCEPTION)
        for callback,user in list(self.interrupt_hooks.values()):
            callback(self,number,user)
            if self._stop_requested:break
    def _execution_event(self,event):
        # Callbacks run only after the worker has returned an architectural state.
        # No exception or callback cancellation becomes a fabricated guest reply.
        while event is not None:
            reason=event['reason']
            # Unicorn's end address need not be mapped. Reaching it via the
            # preceding real branch ends execution before an instruction fetch.
            if (self._until and reason==2 and event['fault_access']==3
                    and event['fault_address']==self._until==self.state['pc']):
                self.emu_stop();return True
            if reason in (1,7,9):return True
            if reason==6:event=self.dispatch_code_hook(event);continue
            if reason==8:event=self.step_instruction();continue
            if reason==2:
                if event['detail']==2:raise ValueError(f"Shared file page unavailable at {event['fault_address']:#x}; guest SIGBUS delivery is not implemented")
                if self.handle_fault(event):return False
                errors=((UC_ERR_READ_UNMAPPED,UC_ERR_WRITE_UNMAPPED,UC_ERR_FETCH_UNMAPPED),
                        (UC_ERR_READ_PROT,UC_ERR_WRITE_PROT,UC_ERR_FETCH_PROT))
                raise UcError(errors[event['detail']][event['fault_access']-1])
            if reason==0:self._interrupt(2);return True
            if reason==4:self._interrupt(1);return True
            if reason==3:
                if event['detail'] in (0,1):self._interrupt(1);return True
                if event['detail']==8:self._interrupt(7);return True
            raise RuntimeError(f"Unhandled native CPU stop: reason={reason} detail={event['detail']} pc={self.state['pc']:#x}")
        return True
    def emu_start(self,begin,until,timeout=0,count=0):
        unsigned(begin);unsigned(until);unsigned(timeout);unsigned(count)
        if self._emu_running:raise RuntimeError('Recursive native execution is refused')
        self.reg_write(regs.UC_ARM64_REG_PC,begin);self._stop_requested=False
        old_until=self._until;self._until=until
        try:
            self._sync_code_hooks();self._emu_running=True
            deadline=guest_time.monotonic()+timeout/1000000 if timeout else None;executed=0
            while not self._stop_requested and (not until or self.state['pc']!=until):
                if deadline is not None and guest_time.monotonic()>=deadline:return
                if count:
                    if executed>=count:return
                    # Finite-count callers get exact architectural stepping;
                    # ordinary native execution uses bounded translated slices.
                    pc=self.state['pc'];hooked=False
                    for callback,user,low,high in list(self.code_hooks.values()):
                        if low>high or low<=pc<=high:callback(self,pc,4,user);hooked=True
                        if self._stop_requested:break
                    if self._stop_requested:return
                    if hooked and self.state['pc']!=pc:executed+=1;continue
                    event=self.step_instruction()
                else:event=self.run_slice(100000)
                completed=self._execution_event(event)
                if count and completed:executed+=1
        finally:
            self._emu_running=False;self._until=old_until
            # No execution occurs after this point. Keep the installed native
            # policy until the next execution or explicit hook update, where
            # _sync_code_hooks validates and acknowledges the current policy.
            # Repeated calls with the same return address avoid removing and
            # reinstalling it at every host bridge boundary.
    def dispatch_svc(self,kernel,result):
        if result['reason']!=0 or result['detail']!=0x80:raise ValueError(f"Expected actual Darwin SVC #0x80: reason={result['reason']} detail={result['detail']} pc={self.state['pc']:#x} fault={result['fault_address']:#x}")
        pc=self.state['pc']-4
        if pc<0 or self.mem_read(pc,4)!=(0xd4000001|(0x80<<5)).to_bytes(4,'little'):raise ValueError('Native trap instruction/state mismatch')
        number=self.reg_read(regs.UC_ARM64_REG_X16)
        # Existing handlers execute in the original client process, preserving
        # its real PID, audit identity, descriptors and virtual Mach namespace.
        if number&(1<<63):kernel.trap(number-(1<<64),pc)
        elif number in kernel.BSD_SYSCALLS:kernel.bsd_trap(number,pc)
        else:raise ValueError('Unsupported native trap; no reply was synthesized')
