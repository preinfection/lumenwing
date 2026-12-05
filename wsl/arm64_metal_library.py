"""Give each emulated Metal host its own native driver state after fork/exec."""
import ctypes
import os
from pathlib import Path


def load_isolated_library(path):
    """A fresh glibc namespace keeps inherited Vulkan worker pools out of a child.

    macrun implements guest exec within the forked Python process. Reopening the
    same dlopen handle would reuse the parent's native singleton state, whose
    worker threads did not survive fork. Each actual Metal task needs a fresh
    library and its dependencies, just as it would get from a host exec.
    """
    loader = ctypes.CDLL(None)
    loader.dlmopen.argtypes = [ctypes.c_long, ctypes.c_char_p, ctypes.c_int]
    loader.dlmopen.restype = ctypes.c_void_p
    loader.dlerror.restype = ctypes.c_char_p
    loader.dlerror()
    handle = loader.dlmopen(-1, os.fsencode(Path(path).resolve()), os.RTLD_NOW | os.RTLD_LOCAL)
    if not handle:
        raise OSError(f'Cannot load isolated Metal driver: {loader.dlerror()!r}')
    return ctypes.CDLL(None, handle=handle)
