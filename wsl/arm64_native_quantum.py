"""Opt-in native block-boundary yield; guest registers stay untouched."""
import ctypes as c
import os
import time
from unicorn import UC_HOOK_BLOCK
from unicorn.unicorn_py3.unicorn import uclib

DEFAULT_QUANTUM_NS = 4_000_000


class State(c.Structure):
    _fields_ = [('stop', c.c_void_p), ('deadline', c.c_uint64),
                ('blocks', c.c_uint64), ('checks', c.c_uint64),
                ('yields', c.c_uint64), ('countdown', c.c_uint32),
                ('expired', c.c_uint32), ('error', c.c_int)]


class NativeQuantum:
    def __init__(self, machine, path, service, quantum_ns=DEFAULT_QUANTUM_NS):
        if not 1_000 <= quantum_ns <= 1_000_000_000:
            raise ValueError('Invalid native scheduling quantum')
        self.machine, self.service, self.quantum_ns = machine, service, quantum_ns
        self.library = c.CDLL(path)
        if self.library.macrun_quantum_abi() != 1:
            raise ValueError('Unsupported native quantum ABI')
        self.state = State(stop=c.cast(uclib.uc_emu_stop, c.c_void_p).value,
                           countdown=1)
        self.handle = c.c_size_t()
        self.configure = None
        if hasattr(uclib,'uc_macrun_set_quantum') and os.environ.get('LUMENWING_QUANTUM_FORCE_HOOK')!='1':
            self.configure = uclib.uc_macrun_set_quantum
            self.configure.argtypes = [c.c_void_p,c.c_void_p,c.c_void_p]
            self.configure.restype = c.c_int
            status=self.configure(machine._uch,c.cast(self.library.macrun_quantum_poll,c.c_void_p),c.byref(self.state))
            if status:raise ValueError('Cannot install translated scheduling checkpoint: '+str(status))
            return
        status = uclib.uc_hook_add(machine._uch, c.byref(self.handle), UC_HOOK_BLOCK,
            c.cast(self.library.macrun_quantum_block, c.c_void_p), c.byref(self.state),
            c.c_uint64(1), c.c_uint64(0))
        if status:
            raise ValueError('Cannot install native scheduling quantum: ' + str(status))

    def arm(self):
        self.state.deadline = time.monotonic_ns() + self.quantum_ns
        self.state.countdown = 1
        self.state.expired = 0

    def expired(self):
        if self.state.error:
            raise ValueError('Native scheduling checkpoint failed: ' + str(self.state.error))
        return bool(self.state.expired)

    def report(self):
        return dict(blocks=self.state.blocks if self.configure is None else None, clock_checks=self.state.checks,
                    yields=self.state.yields, quantum_ns=self.quantum_ns,
                    translated_counter=self.configure is not None,
                    synchronous_block_boundary=True)

    def close(self):
        if self.configure is not None:
            status=self.configure(self.machine._uch,None,None)
            if status:raise ValueError('Cannot remove translated scheduling checkpoint')
            self.configure=None
            return
        if self.handle.value:
            status = uclib.uc_hook_del(self.machine._uch, self.handle)
            if status:
                raise ValueError('Cannot remove native scheduling checkpoint')
            self.handle.value = 0
