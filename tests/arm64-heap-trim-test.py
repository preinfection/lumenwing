"""Actual glibc page reclamation and the idle/pressure timing guards."""
import ctypes
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import mock_open,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_heap_trim as trim

class HeapTrim(unittest.TestCase):
    def test_actual_freed_pages_are_reclaimed_and_live_memory_is_preserved(self):
        libc=ctypes.CDLL(None)
        libc.mallopt.argtypes=[ctypes.c_int,ctypes.c_int]
        libc.malloc.argtypes=[ctypes.c_size_t];libc.malloc.restype=ctypes.c_void_p
        libc.free.argtypes=[ctypes.c_void_p]
        # Keep allocations in an arena and prevent free() from trimming it
        # automatically, so this measures explicit reclamation.
        libc.mallopt(-1,-1);libc.mallopt(-3,1024*1024)
        blocks=[]
        try:
            for _ in range(1024):
                pointer=libc.malloc(65536);self.assertTrue(pointer)
                ctypes.memset(pointer,0x5a,65536);blocks.append(pointer)
            for pointer in blocks[:-1]:libc.free(pointer)
            survivor=blocks[-1];blocks=[survivor]
            result=trim.reclaim()
            self.assertGreater(result['released_bytes'],32*1024*1024,result)
            self.assertEqual(ctypes.string_at(survivor,65536),b'Z'*65536)
            print('Measured allocator reclamation:',result,flush=True)
        finally:
            for pointer in blocks:libc.free(pointer)
            libc.mallopt(-1,128*1024);libc.mallopt(-3,128*1024)

    def test_runnable_tasks_do_not_trim_and_idle_trim_is_rate_limited(self):
        kernel=SimpleNamespace(main_path='/usr/libexec/backgroundd',threads={1:SimpleNamespace(state='running')},record=lambda event:None,host_heap_trim_due=0)
        memory='MemTotal: 100000 kB\nMemAvailable: 100 kB\n'
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1'}),patch.object(trim.time,'monotonic',return_value=100),patch.object(trim,'reclaim',return_value={}) as reclaim,patch('builtins.open',mock_open(read_data=memory)):
            trim.poll_idle(kernel);reclaim.assert_not_called()
            kernel.threads[1].state='blocked';kernel.host_heap_trim_due=0
            trim.poll_idle(kernel);trim.poll_idle(kernel)
            self.assertEqual(reclaim.call_count,1)

    def test_sufficient_memory_does_not_trim(self):
        kernel=SimpleNamespace(main_path='/usr/libexec/backgroundd',threads={},record=lambda event:None,host_heap_trim_due=0)
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1'}),patch.object(trim.time,'monotonic',return_value=100),patch.object(trim,'reclaim') as reclaim,patch('builtins.open',mock_open(read_data='MemTotal: 100000 kB\nMemAvailable: 50000 kB\n')):
            trim.poll_idle(kernel);reclaim.assert_not_called()

    def test_rendering_and_input_tasks_are_excluded(self):
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1'}),patch.object(trim,'reclaim') as reclaim:
            for name in ('SpringBoard','backboardd','SimRenderServer','SimMetalHost','macrun-frame-observer','macrun-hid-client','simctl'):
                kernel=SimpleNamespace(main_path='/'+name,threads={},host_heap_trim_due=0)
                trim.poll_idle(kernel)
            reclaim.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
