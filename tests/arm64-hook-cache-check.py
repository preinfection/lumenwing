"""Differential checks for the isolated bounded Unicorn hook-dispatch cache.

Run with --baseline and --candidate pointing to separate libunicorn directories.
The cache stays off unless LUMENWING_HOOK_CACHE=1 is explicitly selected.
"""
import argparse
import ctypes
import json
import os
import struct
import subprocess
import sys
import time


def observe():
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_BLOCK
    from unicorn import arm64_const as r
    from unicorn.unicorn_py3.unicorn import uclib
    results = []
    total_hits = total_misses = 0
    for mode in ('sparse', 'overlap', 'stop', 'redirect', 'add', 'delete',
                 'replace', 'count', 'block', 'overflow', 'rewrite'):
        machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        machine.mem_map(0x1000, 0x10000)
        machine.mem_write(0x1000, struct.pack('<IIII', 0x91000400, 0xf1000421,
                                            0x54ffffc1, 0xd65f03c0))
        machine.reg_write(r.UC_ARM64_REG_X1, 12)
        machine.reg_write(r.UC_ARM64_REG_LR, 0x1010)
        events = []
        handles = []
        def note(label):
            def callback(uc, address, size, data):
                events.append((label, address, size, uc.reg_read(r.UC_ARM64_REG_X0)))
            return callback
        # Hundreds of irrelevant hooks make dispatch-list work observable.
        for i in range(300):
            handles.append(machine.hook_add(UC_HOOK_CODE, note('unused'),
                                            begin=0x2000+i*4, end=0x2000+i*4))
        calls = 0
        victim = None
        def first(uc, address, size, data):
            nonlocal calls
            calls += 1
            events.append(('first', address, size, uc.reg_read(r.UC_ARM64_REG_X0)))
            if calls != 2:
                return
            if mode == 'stop': uc.emu_stop()
            if mode == 'redirect': uc.reg_write(r.UC_ARM64_REG_PC, 0x100c)
            if mode == 'add':
                handles.append(uc.hook_add(UC_HOOK_CODE, note('added'), begin=0x1000, end=0x1000))
            if mode == 'delete': uc.hook_del(victim)
        handles.append(machine.hook_add(UC_HOOK_CODE, first, begin=0x1000, end=0x1000))
        if mode in ('overlap', 'delete', 'overflow'):
            victim = machine.hook_add(UC_HOOK_CODE, note('second'), begin=0x1000, end=0x1004)
            handles.append(victim)
        if mode == 'overflow':
            for i in range(10):
                handles.append(machine.hook_add(UC_HOOK_CODE, note(str(i)), begin=0x1000, end=0x1000))
        if mode == 'block':
            handles.append(machine.hook_add(UC_HOOK_BLOCK, note('block'), begin=0x1000, end=0x100f))
            handles.append(machine.hook_add(UC_HOOK_BLOCK, note('other-block'), begin=0x5000, end=0x5000))
        machine.emu_start(0x1000, 0x1010, count=17 if mode == 'count' else 0)
        if mode in ('replace', 'rewrite'):
            machine.hook_del(handles[-1])
            handles.append(machine.hook_add(UC_HOOK_CODE, note('replacement'), begin=0x1000, end=0x1000))
            if mode == 'rewrite':
                machine.mem_write(0x1000, struct.pack('<I', 0x91000800)) # add x0,#2
            machine.reg_write(r.UC_ARM64_REG_X1, 4)
            machine.emu_start(0x1000, 0x1010)
        state = {str(reg): machine.reg_read(reg) for reg in (
            r.UC_ARM64_REG_X0, r.UC_ARM64_REG_X1, r.UC_ARM64_REG_PC,
            r.UC_ARM64_REG_SP, r.UC_ARM64_REG_NZCV)}
        results.append(dict(mode=mode, events=events, state=state))
        if hasattr(uclib, 'uc_macrun_hook_cache_counts'):
            fn = uclib.uc_macrun_hook_cache_counts
            fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64)]
            fn.restype = None
            hits, misses = ctypes.c_uint64(), ctypes.c_uint64()
            fn(machine._uch, ctypes.byref(hits), ctypes.byref(misses))
            total_hits += hits.value; total_misses += misses.value
    print(json.dumps(dict(results=results, hits=total_hits, misses=total_misses)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline')
    parser.add_argument('--candidate')
    parser.add_argument('--child', action='store_true')
    args = parser.parse_args()
    if args.child:
        observe(); return
    observations = []
    for library, enabled in [(args.baseline, '0'), (args.candidate, '0'), (args.candidate, '1')]:
        env = dict(os.environ, LIBUNICORN_PATH=library, LUMENWING_HOOK_CACHE=enabled)
        process = subprocess.run([sys.executable, __file__, '--child'], env=env,
                                 capture_output=True, text=True, timeout=30)
        if process.returncode:
            raise RuntimeError(process.stdout + process.stderr)
        observations.append(json.loads(process.stdout))
    expected = observations[0]['results']
    for index, observation in enumerate(observations[1:], 1):
        for left, right in zip(expected, observation['results'], strict=True):
            assert left == right, (index, left, right)
    assert observations[-1]['hits'] > 0
    assert observations[-1]['misses'] > 0
    assert observations[1]['hits'] == observations[1]['misses'] == 0
    print(json.dumps(dict(cases=len(expected), all_states_and_callbacks_match=True,
                          cache_hits=observations[-1]['hits'], cache_misses=observations[-1]['misses'])))


if __name__ == '__main__': main()
