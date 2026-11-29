"""CPU-only Unicorn snapshots with the scheduler's existing register interface.

Saving and restoring use Unicorn's bulk context API. Occasional kernel edits
read/write that detached context directly; SIMD accesses use 128-bit storage.
No guest memory snapshot or mapping restore is requested.
"""
import ctypes as c
from unicorn import UcError
from unicorn import arm64_const as regs
VECTORS=frozenset(getattr(regs,f'UC_ARM64_REG_Q{i}') for i in range(32))


class SavedContext:
    def __init__(self,machine,registers):
        self.native=machine.context_save()
        self.registers=tuple(registers)
        self.vector_ids=VECTORS
        self.scalar=c.c_uint64()
        self.vector=(c.c_uint64*2)()
        self.scalar_pointer,self.vector_pointer=c.byref(self.scalar),c.byref(self.vector)

    def __len__(self):return len(self.registers)

    def __getitem__(self,index):
        if isinstance(index,slice):return [self[i] for i in range(*index.indices(len(self)))]
        register=self.registers[index]
        vector=register in self.vector_ids
        if not vector:self.scalar.value=0
        status=self.native._do_reg_read(register,self.vector_pointer if vector else self.scalar_pointer)
        if status:raise UcError(status)
        return self.vector[0]|self.vector[1]<<64 if vector else self.scalar.value

    def __setitem__(self,index,value):
        register=self.registers[index]
        vector=register in self.vector_ids
        if vector:
            self.vector[0]=value&((1<<64)-1)
            self.vector[1]=(value>>64)&((1<<64)-1)
        else:self.scalar.value=value
        status=self.native._do_reg_write(register,self.vector_pointer if vector else self.scalar_pointer)
        if status:raise UcError(status)

    def __iter__(self):
        for i in range(len(self)):yield self[i]

    def restore(self,machine):machine.context_restore(self.native)

    def update(self,machine):machine.context_update(self.native)
