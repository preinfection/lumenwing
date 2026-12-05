"""Opt-in (LUMENWING_NATIVE_SELECTOR=1): _dyld_get_objc_selector answered inside the emulator library.

Only the Dynarmic-backed libunicorn (wsl/dynarmic_unicorn) exports uc_macrun_set_selector; with any other library this
is a no-op. The library walks the shared cache's own selector perfect-hash table exactly as dyld_cache.objc_selector does
and returns to the caller; any case it cannot read falls through to the existing Python bridge, which stays installed."""
import ctypes as c
import os
import struct


def install(bridge):
    if os.environ.get('LUMENWING_NATIVE_SELECTOR') != '1': return False
    # This CPU has no selector-table intrinsic yet; retain the existing bridge.
    if getattr(bridge.machine,'macrun_shared_backend',False):return False
    from unicorn.unicorn_py3.unicorn import uclib
    configure = getattr(uclib, 'uc_macrun_set_selector', None)
    cache = getattr(bridge, 'cache', None)
    if configure is None or cache is None: return False
    table = cache.objc_tables.get('selectors')
    # Every entry the guest may call, cache-image bindings and macrun's own bridge stubs alike: each is a plain
    # function entry with the name in x0 that returns to lr.
    calls = [address for address, name in bridge.calls.items() if name == '__dyld_get_objc_selector']
    if os.environ.get('LUMENWING_NATIVE_SELECTOR_DEBUG'):
        import sys; print(f'native selector: table={table} calls={[hex(a) for a in calls]}', file=sys.stderr, flush=True)
    if not table or not calls: return False
    configure.argtypes = [c.c_void_p, c.c_uint64, c.c_uint64, c.c_uint32]; configure.restype = c.c_int
    for call in calls:
        if configure(bridge.machine._uch, call, table, struct.unpack('<I', bridge.read(call, 4))[0]): return False
    counts = uclib.uc_macrun_selector_counts
    counts.argtypes = [c.c_void_p, c.POINTER(c.c_uint64)]; counts.restype = None
    def report():
        v = (c.c_uint64 * 2)(); counts(bridge.machine._uch, v)
        return dict(native=int(v[0]), bridge=int(v[1]))
    bridge.native_selector_counts = report
    return True
