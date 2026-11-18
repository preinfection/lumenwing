"""Minimal ctypes wrapper around Dynarmic A64 JIT for the macrun spike.

Public surface (strictly six functions):
    create_jit, set_memory, write_register, read_register, run, stop
"""

import ctypes as _ctypes
import os as _os
import weakref as _weakref

__all__ = [
    "create_jit",
    "set_memory",
    "write_register",
    "read_register",
    "run",
    "stop",
]

_DEFAULT_SO_PATH = "/root/macrun-tools/dynarmic-spike/libdynarmic_spike.so"
_LIB = None

_REG_MAP = {
    **{f"x{i}": i for i in range(31)},
    **{f"w{i}": i for i in range(31)},
    "fp": 29,
    "lr": 30,
    "sp": 31,
    "pc": 32,
    "nzcv": 33,
    "pstate": 33,
    "tpidr_el0": 34,
    "tpidrro_el0": 35,
    "fpcr": 36,
    "fpsr": 37,
}


def _load_lib():
    global _LIB
    if _LIB is not None:
        return _LIB
    so_path = _os.environ.get("DYNARMIC_SPIKE_LIB", _DEFAULT_SO_PATH)
    if not _os.path.isfile(so_path):
        raise FileNotFoundError(
            f"Dynarmic spike shared library not found at {so_path!r}. "
            "Run wsl/dynarmic_spike/build.sh first."
        )
    lib = _ctypes.CDLL(so_path)

    lib.dyn_create_jit.argtypes = []
    lib.dyn_create_jit.restype = _ctypes.c_void_p

    lib.dyn_destroy_jit.argtypes = [_ctypes.c_void_p]
    lib.dyn_destroy_jit.restype = None

    lib.dyn_set_memory.argtypes = [
        _ctypes.c_void_p,
        _ctypes.c_uint64,
        _ctypes.c_char_p,
        _ctypes.c_size_t,
    ]
    lib.dyn_set_memory.restype = _ctypes.c_int

    lib.dyn_write_register.argtypes = [
        _ctypes.c_void_p,
        _ctypes.c_int,
        _ctypes.c_uint64,
    ]
    lib.dyn_write_register.restype = _ctypes.c_int

    lib.dyn_read_register.argtypes = [
        _ctypes.c_void_p,
        _ctypes.c_int,
        _ctypes.POINTER(_ctypes.c_uint64),
    ]
    lib.dyn_read_register.restype = _ctypes.c_int

    lib.dyn_run.argtypes = [_ctypes.c_void_p]
    lib.dyn_run.restype = _ctypes.c_int

    lib.dyn_stop.argtypes = [_ctypes.c_void_p]
    lib.dyn_stop.restype = None

    lib.dyn_last_error.argtypes = [_ctypes.c_void_p]
    lib.dyn_last_error.restype = _ctypes.c_char_p

    _LIB = lib
    return lib


def _resolve_reg(reg) -> int:
    if isinstance(reg, int):
        if 0 <= reg <= 37:
            return reg
        raise ValueError(f"Register index out of range (0..37): {reg}")
    if isinstance(reg, str):
        key = reg.strip().lower()
        if key in _REG_MAP:
            return _REG_MAP[key]
    raise ValueError(f"Unknown ARM64 register {reg!r}")


class _JitHandle:
    __slots__ = ("_ptr", "_lib", "__weakref__")

    def __init__(self, lib, ptr: int):
        self._lib = lib
        self._ptr = ptr
        _weakref.finalize(self, lib.dyn_destroy_jit, ptr)


def _unwrap(jit) -> tuple:
    if not isinstance(jit, _JitHandle) or not jit._ptr:
        raise TypeError("Expected a JIT handle created by create_jit()")
    return jit._lib, jit._ptr


def create_jit():
    """Create and return a new Dynarmic A64 JIT instance with 64 GiB fastmem."""
    lib = _load_lib()
    ptr = lib.dyn_create_jit()
    if not ptr:
        raise RuntimeError("dyn_create_jit() failed to allocate JIT or fastmem arena")
    return _JitHandle(lib, ptr)


def set_memory(jit, address: int, data: bytes) -> None:
    """Copy `data` into guest memory at `address`, mapping 4 KiB pages on demand."""
    lib, ptr = _unwrap(jit)
    raw = bytes(data)
    rc = lib.dyn_set_memory(ptr, int(address) & 0xFFFFFFFFFFFFFFFF, raw, len(raw))
    if rc != 0:
        err = lib.dyn_last_error(ptr)
        msg = err.decode("utf-8", "replace") if err else f"code {rc}"
        raise RuntimeError(f"set_memory({address:#x}, {len(raw)} bytes) failed: {msg}")


def write_register(jit, reg, value: int) -> None:
    """Write a 64-bit value to an ARM64 register ('x0'..'x30', 'sp', 'pc', 'nzcv', etc.)."""
    lib, ptr = _unwrap(jit)
    reg_id = _resolve_reg(reg)
    rc = lib.dyn_write_register(ptr, reg_id, int(value) & 0xFFFFFFFFFFFFFFFF)
    if rc != 0:
        raise ValueError(f"write_register({reg!r}) failed with status {rc}")


def read_register(jit, reg) -> int:
    """Read a 64-bit value from an ARM64 register ('x0'..'x30', 'sp', 'pc', 'nzcv', etc.)."""
    lib, ptr = _unwrap(jit)
    reg_id = _resolve_reg(reg)
    out = _ctypes.c_uint64(0)
    rc = lib.dyn_read_register(ptr, reg_id, _ctypes.byref(out))
    if rc != 0:
        raise ValueError(f"read_register({reg!r}) failed with status {rc}")
    return int(out.value)


def run(jit) -> int:
    """Execute guest code from current PC until SVC, BRK, or stop(). Returns HaltReason bits."""
    lib, ptr = _unwrap(jit)
    rc = lib.dyn_run(ptr)
    if rc < 0:
        err = lib.dyn_last_error(ptr)
        msg = err.decode("utf-8", "replace") if err else f"status {rc}"
        raise RuntimeError(f"Dynarmic execution fault: {msg}")
    return rc


def stop(jit) -> None:
    """Request immediate halt of a running Dynarmic JIT instance."""
    lib, ptr = _unwrap(jit)
    lib.dyn_stop(ptr)
