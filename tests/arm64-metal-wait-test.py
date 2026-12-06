"""Real Apple pthreads can progress while another thread waits on native Metal."""
import ctypes as c
import importlib.util
import os
from pathlib import Path
import signal
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('native_fixture', ROOT/'tests/arm64-native-runtime-test.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
from arm64_ipc import IPCKernel
from arm64_metal_wait import wait_for_completion
from arm64_metal_library import load_isolated_library
from unicorn import arm64_const as regs

LIBRARY = Path(os.environ.get('LUMENWING_METAL_WAIT_TEST_LIBRARY',
    '/root/macrun-prof/metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so'))


@unittest.skipUnless(LIBRARY.is_file() and fixture.CACHE.exists(), 'native Metal and Apple cache required')
class NativeMetalWaitTests(unittest.TestCase):
    guest = fixture.NativeRuntimeTests.guest
    def setUp(self):
        os.environ.setdefault('VK_DRIVER_FILES', '/usr/share/vulkan/icd.d/lvp_icd.json')
        os.environ.setdefault('LP_NUM_THREADS', '2')
        lib = c.CDLL(str(LIBRARY))
        self.library = lib
        def fn(name, result, *args):
            value = getattr(lib, 'xm2v_'+name)
            value.restype, value.argtypes = result, args
            return value
        ptr = c.c_void_p
        self.device = fn('device_open_direct', ptr, c.c_char_p, ptr, c.c_char_p, c.c_char_p)(
            b'libvulkan.so.1', None, None, None)
        self.assertTrue(self.device)
        self.addCleanup(fn('device_release', None, ptr), self.device)
        self.queue = fn('queue_new', ptr, ptr)(self.device)
        self.assertTrue(self.queue)
        self.addCleanup(fn('queue_release', None, ptr), self.queue)
        self.command = fn('command_buffer_new', ptr, ptr)(self.queue)
        self.assertTrue(self.command)
        self.addCleanup(fn('command_buffer_release', None, ptr), self.command)
        self.commit = fn('command_buffer_commit', c.c_bool, ptr)
        self.wait = fn('command_buffer_wait_until_completed', c.c_bool, ptr, c.c_uint64)
        self.status = fn('command_buffer_status', c.c_uint32, ptr)

    def run_wait_guest(self, source):
        original = IPCKernel.bsd_trap
        def trap(kernel, number, pc):
            if number != 32750:
                return original(kernel, number, pc)
            op = kernel.machine.reg_read(regs.UC_ARM64_REG_X0)
            if op == 0:
                timeout = kernel.machine.reg_read(regs.UC_ARM64_REG_X1)
                return wait_for_completion(kernel, pc, self.command, timeout, self.wait, self.status)
            if op == 1:
                return kernel.bsd_finish(pc, int(self.commit(self.command)), False)
            raise AssertionError(op)
        symbols = ('_pthread_create', '_pthread_join', '_usleep', '_mach_absolute_time')
        with patch.object(IPCKernel, 'BSD_SYSCALLS', IPCKernel.BSD_SYSCALLS | {32750}), \
             patch.object(IPCKernel, 'bsd_trap', trap):
            return self.guest(fixture.RAW + source, symbols, memory_mb=512)

    def test_native_wait_allows_another_guest_pthread_to_commit(self):
        result = self.run_wait_guest(r'''
static volatile int waiting, committed;
static void *worker(void *unused) {
    int failed=0; waiting=1;
    long done=sys(32750,0,0,0,0,0,0,&failed);
    return (void*)(long)(!failed && done==1 && committed ? 42:90);
}
int main(void) {
    void *thread=0,*value=0;int failed=0;
    if(((int(*)(void**,void*,void*(*)(void*),void*))N_pthread_create)(&thread,0,worker,0))return 91;
    while(!waiting)((int(*)(unsigned))N_usleep)(1000);
    ((int(*)(unsigned))N_usleep)(20000);
    committed=1;
    if(sys(32750,1,0,0,0,0,0,&failed)!=1||failed)return 92;
    if(((int(*)(void*,void**))N_pthread_join)(thread,&value))return 93;
    return (int)(long)value;
}''')
        self.assertEqual(result['exitCode'], 42, result.get('error'))
        self.assertEqual(self.status(self.command), 4)

    def test_native_timeout_does_not_claim_completion(self):
        result = self.run_wait_guest(r'''
int main(void) {
    int failed=0;unsigned long long start=((unsigned long long(*)(void))N_mach_absolute_time)();
    long done=sys(32750,0,25,0,0,0,0,&failed);
    unsigned long long elapsed=((unsigned long long(*)(void))N_mach_absolute_time)()-start;
    return !failed && done==0 && elapsed>=480000 && elapsed<48000000 ? 42:90; /* 20 ms .. 2 s in 24 MHz mach ticks */
}''')
        self.assertEqual(result['exitCode'], 42, result.get('error'))
        self.assertEqual(self.status(self.command), 0)

    def test_native_driver_state_is_fresh_after_emulator_fork(self):
        def fill(library):
            def fn(name, result, *args):
                f = getattr(library, 'xm2v_'+name)
                f.restype, f.argtypes = result, args
                return f
            p, u = c.c_void_p, c.c_uint64
            device = fn('device_open_direct', p, c.c_char_p, p, c.c_char_p, c.c_char_p)(b'libvulkan.so.1', None, None, None)
            queue = fn('queue_new', p, p)(device)
            command = fn('command_buffer_new', p, p)(queue)
            buffer = fn('buffer_new', p, p, u, u, p)(device, 64, 0, None)
            encoder = fn('blit_encoder_new', p, p)(command)
            assert fn('blit_encoder_fill_buffer', c.c_bool, p, p, u, u, c.c_uint8)(encoder, buffer, 0, 64, 0x5a)
            assert fn('blit_encoder_end', c.c_bool, p)(encoder)
            assert fn('command_buffer_commit', c.c_bool, p)(command)
            done = fn('command_buffer_wait_until_completed', c.c_bool, p, u)(command, 2000)
            status = fn('command_buffer_status', c.c_uint32, p)(command)
            address = fn('buffer_contents', p, p)(buffer)
            correct = done and status == 4 and c.string_at(address, 64) == b'\x5a'*64
            if done:
                for kind, handle in (('command_buffer', command), ('buffer', buffer), ('queue', queue), ('device', device)):
                    fn(kind+'_release', None, p)(handle)
            return correct
        self.assertTrue(fill(self.library))
        child = os.fork()
        if child == 0:
            try:
                success = fill(load_isolated_library(LIBRARY))
                os._exit(0 if success else 1)
            except BaseException:
                os._exit(2)
        deadline = time.monotonic()+20
        while time.monotonic() < deadline:
            pid, result = os.waitpid(child, os.WNOHANG)
            if pid:
                self.assertEqual(os.waitstatus_to_exitcode(result), 0)
                return
            time.sleep(.05)
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        self.fail('Owned native Vulkan child failed to finish after fork')


if __name__ == '__main__':
    unittest.main(verbosity=2)
