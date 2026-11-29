"""Optional ARM64 register access with per-machine ctypes storage.

Integer general registers and SIMD registers use fixed-width storage. Special
register types and non-integer writes retain Unicorn's original public methods.
"""
import ctypes
import os
from unicorn import UcError
from unicorn import arm64_const as regs


def install(machine):
    if os.environ.get('LUMENWING_FAST_REGISTERS')!='1':return False
    if getattr(machine,'macrun_fast_registers',False):return True
    scalar=frozenset([getattr(regs,f'UC_ARM64_REG_X{i}') for i in range(31)] +
                     [getattr(regs,f'UC_ARM64_REG_{kind}{i}') for kind in ('W','S','D') for i in range(31 if kind=='W' else 32)] +
                     [regs.UC_ARM64_REG_PC,regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_NZCV])
    vectors=frozenset(getattr(regs,f'UC_ARM64_REG_{kind}{i}') for kind in ('Q','V') for i in range(32))
    original_read,original_write=machine.reg_read,machine.reg_write
    read_value,write_value=ctypes.c_uint64(),ctypes.c_uint64()
    read_pointer,write_pointer=ctypes.byref(read_value),ctypes.byref(write_value)
    vector_read,vector_write=(ctypes.c_uint64*2)(),(ctypes.c_uint64*2)()
    vector_read_pointer,vector_write_pointer=ctypes.byref(vector_read),ctypes.byref(vector_write)
    raw_read,raw_write=machine._do_reg_read,machine._do_reg_write

    def read(register,*args,**kwargs):
        if register in vectors and not args and not kwargs:
            status=raw_read(register,vector_read_pointer)
            if status:raise UcError(status)
            return vector_read[0] | vector_read[1]<<64
        if register not in scalar or args or kwargs:return original_read(register,*args,**kwargs)
        read_value.value=0
        status=raw_read(register,read_pointer)
        if status:raise UcError(status)
        return read_value.value

    def write(register,value,*args,**kwargs):
        if register in vectors and isinstance(value,int) and not args and not kwargs:
            vector_write[0]=value&((1<<64)-1)
            vector_write[1]=(value>>64)&((1<<64)-1)
            status=raw_write(register,vector_write_pointer)
            if status:raise UcError(status)
            return
        if register not in scalar or not isinstance(value,int) or args or kwargs:
            return original_write(register,value,*args,**kwargs)
        write_value.value=value
        status=raw_write(register,write_pointer)
        if status:raise UcError(status)

    machine.reg_read,machine.reg_write=read,write
    machine.macrun_fast_registers=True
    return True
