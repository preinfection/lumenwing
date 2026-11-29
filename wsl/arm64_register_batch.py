"""Reusable, fixed-width ARM64 register batches for hot bridge callbacks."""
import ctypes as c
from unicorn import UcError


class IntegerBatch:
    def __init__(self,machine,registers):
        self.machine=machine
        self.count=len(registers)
        self.registers=(c.c_int*self.count)(*registers)
        self.values=(c.c_uint64*self.count)()
        self.pointers=(c.c_void_p*self.count)(*(c.addressof(self.values)+i*8 for i in range(self.count)))

    def read(self):
        # Several architectural registers (NZCV in particular) write only
        # their low 32 bits through Unicorn's API.
        c.memset(c.addressof(self.values),0,c.sizeof(self.values))
        status=self.machine._do_reg_read_batch(self.registers,self.pointers,self.count)
        if status:raise UcError(status)
        return tuple(self.values)

    def write(self,values):
        if len(values)!=self.count:raise ValueError('Register batch length differs')
        self.values[:]=values
        status=self.machine._do_reg_write_batch(self.registers,self.pointers,self.count)
        if status:raise UcError(status)
