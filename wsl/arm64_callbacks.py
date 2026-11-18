"""Cooperative guest callbacks; no recursive Unicorn execution from a hook."""

class Invocation:
    def __init__(self,address,arguments=(),label='',complete=None,begin=None):
        self.address=address; self.arguments=tuple(arguments); self.label=label; self.complete=complete
        self.begin=begin; self.claimed=False # A claimed call was moved to a nested sequence: skipped here.
    def claim(self):
        """Move this not-yet-started call out of its sequence, returning the copy to run instead."""
        self.claimed=True
        return Invocation(self.address,self.arguments,self.label,self.complete,self.begin)

class Sequence:
    def __init__(self,calls,result=None,complete=None):
        self.calls=list(calls); self.result=result; self.complete=complete

class LazyCalls:
    """A sequence's calls, each made only when reached and then kept. For a walk that usually stops early and whose arguments must be read as it gets there. clear() ends it, as a list's would."""
    def __init__(self,count,make):
        self.count=count; self.make=make; self.made={}
    def __len__(self): return self.count
    def __getitem__(self,index):
        if index not in self.made: self.made[index]=self.make(index)
        return self.made[index]
    def clear(self): self.count=0

class Callbacks:
    # One per emulated CPU. Guest threads (arm64_threads) swap `frames` so each thread unwinds only its own calls.
    live={}
    @classmethod
    def for_machine(cls,machine):
        reference=cls.live.get(id(machine))
        callbacks=reference() if reference is not None else None
        return callbacks if callbacks is not None and callbacks.machine is machine else None
    def __init__(self,bridge,address):
        from unicorn import arm64_const as regs
        import weakref
        self.regs=regs
        self.X=[getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)]
        self.Q=[getattr(regs,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]
        self.bridge=bridge; self.machine=bridge.machine; self.address=address; self.frames=[]; self.events=[]; self.events_dropped=0
        self.machine.mem_write(address,b'\xc0\x03\x5f\xd6')
        Callbacks.live[id(self.machine)]=weakref.ref(self)
    def schedule(self,sequence,return_pc):
        regs=self.regs
        if len(self.frames)>=64: raise ValueError('Guest callback nesting exceeds budget')
        uc=self.machine
        frame=dict(sequence=sequence,index=0,current=None,return_pc=return_pc,sp=uc.reg_read(regs.UC_ARM64_REG_SP),
                   registers={r:uc.reg_read(r) for r in self.X+self.Q})
        self.frames.append(frame); self.advance(frame)
    def advance(self,frame):
        regs=self.regs
        uc=self.machine; sequence=frame['sequence']
        while frame['index']<len(sequence.calls) and sequence.calls[frame['index']].claimed: frame['index']+=1
        if frame['index']>=len(sequence.calls):
            self.frames.pop()
            if sequence.complete is not None: sequence.complete()
            for reg,value in frame['registers'].items(): uc.reg_write(reg,value)
            uc.reg_write(regs.UC_ARM64_REG_SP,frame['sp'])
            value=sequence.result() if callable(sequence.result) else sequence.result
            from arm64_objc import GuestCall
            if isinstance(value,Sequence): self.schedule(value,frame['return_pc'])
            elif isinstance(value,GuestCall): uc.reg_write(regs.UC_ARM64_REG_PC,value.address)
            else:
                if value is not None: uc.reg_write(regs.UC_ARM64_REG_X0,value&((1<<64)-1))
                uc.reg_write(regs.UC_ARM64_REG_PC,frame['return_pc'])
            return
        call=sequence.calls[frame['index']]; frame['index']+=1; frame['current']=call
        if len(self.events)>=8192:
            # Keep the newest, plus any still running: a busy guest must not fail because its trace is full.
            old=self.events[:4096]; kept=[item for item in old if item['status']=='running']
            self.events_dropped+=len(old)-len(kept); self.events[:4096]=kept
        event=dict(label=call.label,address=hex(call.address),status='running'); self.events.append(event); frame['event']=event
        if call.begin is not None: call.begin()
        for index,value in enumerate(call.arguments):
            if index>=8: raise ValueError('Too many register arguments for guest callback')
            uc.reg_write(self.X[index],value)
        uc.reg_write(regs.UC_ARM64_REG_LR,self.address); uc.reg_write(regs.UC_ARM64_REG_PC,call.address)
    def handle(self,address):
        regs=self.regs
        if address!=self.address: return False
        if not self.frames: raise ValueError('Guest callback returned without an active frame')
        frame=self.frames[-1]
        if self.machine.reg_read(regs.UC_ARM64_REG_SP)!=frame['sp']: raise ValueError('Guest callback did not restore the stack pointer')
        frame['event']['status']='completed'
        if frame['current'].complete is not None: frame['current'].complete()
        self.advance(frame); return True
