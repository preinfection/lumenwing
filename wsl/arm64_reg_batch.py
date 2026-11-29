"""X0..X(n-1) in one uc_reg_read_batch call instead of n uc_reg_read calls (the kernel's trap entries read up to eight
argument registers per system call, thousands of times a second). Values are exactly what uc_reg_read returns; the
helper owns its ctypes prototype, so the binding's own declaration of the function is untouched."""
import ctypes as c
from unicorn import arm64_const as regs

_XREG = tuple(getattr(regs, f'UC_ARM64_REG_X{i}') for i in range(29)) + (regs.UC_ARM64_REG_X29, regs.UC_ARM64_REG_X30)
_prototype = c.CFUNCTYPE(c.c_int, c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_void_p), c.c_int)
_batch = None


class _Reader:
    __slots__ = ('machine', 'count', 'ids', 'values', 'pointers')

    def __init__(self, machine, count):
        self.machine = machine; self.count = count
        self.ids = (c.c_int * count)(*_XREG[:count])
        self.values = (c.c_uint64 * count)()
        base = c.addressof(self.values)
        self.pointers = (c.c_void_p * count)(*[base + 8 * i for i in range(count)])

    def read(self):
        status = _batch(self.machine._uch, self.ids, self.pointers, self.count)
        if status:
            from unicorn import UcError
            raise UcError(status)
        return list(self.values)


_readers = {}


def read_x(machine, count):
    """[X0, ..., X(count-1)] of the current guest thread."""
    global _batch
    if _batch is None:
        try:
            from unicorn.unicorn_py3.unicorn import uclib
            _batch = _prototype(c.cast(uclib.uc_reg_read_batch, c.c_void_p).value)
        except (ImportError, AttributeError):
            _batch = False
    if _batch is False or getattr(machine, '_uch', None) is None:  # no batch export or no raw handle: read one by one
        return [machine.reg_read(_XREG[i]) for i in range(count)]
    reader = _readers.get(count)
    if reader is None or reader.machine is not machine:
        reader = _readers[count] = _Reader(machine, count)
    return reader.read()
