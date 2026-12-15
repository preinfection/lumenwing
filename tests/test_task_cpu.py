"""Host-only tests of opt-in single-worker CPU accounting."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_guest_processes as registry
import arm64_task_cpu as cpu
import arm64_task_measure as vm
import arm64_task_metrics_store as ipc

NDR = bytes.fromhex('0000000001000000')

def request(flavor, count):
    return NDR + struct.pack('<II', flavor, count)


class CpuTests(unittest.TestCase):
    def setUp(self):
        self.main = NS(state='running')
        self.second = NS(state='runnable')
        self.k = NS(current=self.main, threads={1:self.main, 2:self.second}, guest_pid=265,
                    guest_ppid=1, guest_pgid=1, SELF=4, ports={4:dict(kind='task'), 5:dict(kind='task_name', pid=265)})
        self.ns = 0
        self.cpu = cpu.CpuMeter(self.k, lambda: self.ns)

    def registry(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        mock = patch.dict(os.environ, LUMENWING_PROC_REGISTRY=folder.name)
        mock.start()
        self.addCleanup(mock.stop)
        registry.register_task(self.k)
        vm.attach(self.k, None)
        vm.bind(self.k, 5, self.k.guest_pid)
        self.k.task_cpu_store = cpu.CpuStore(self.k)
        return Path(folder.name)

    def work(self, elapsed):
        self.cpu.boundary(True)
        self.ns += elapsed
        self.cpu.boundary(False)

    def test_cumulative_and_live_threads(self):
        self.work(5000000)
        self.ns += 60
        self.main.state='exited'
        self.k.current = self.second
        self.work(1234567890)
        self.ns += 8000
        self.assertEqual(self.cpu.snapshot(), dict(total_user=1239567890, total_system=8060,
                                                   threads_user=1234567890, threads_system=8000))
        self.assertEqual(self.cpu.snapshot()['total_system'], 8060)

    def test_cpu_disabled_does_not_change_existing_rpc(self):
        with patch.dict(os.environ, LUMENWING_TASK_CPU=''):
            vm.attach(self.k, None)
            self.assertIsNone(vm.answer(self.k, self.k.ports[4], 4, 3405, request(1,8)))

    def test_clock_rollback_or_reentrancy_fails_closed(self):
        for nested in (True, False):
            counter = cpu.CpuMeter(self.k, lambda: self.ns)
            counter.boundary(True)
            self.ns -= 0 if nested else 1
            counter.boundary(nested)
            with self.assertRaises(ValueError): counter.snapshot()

    def test_absolute_and_live_times_wire(self):
        self.registry()
        self.work(1000000000)
        self.main.state='exited'
        self.ns += 1000000
        self.k.current = self.second
        self.work(500000000)
        self.ns += 4000000
        self.assertTrue(self.k.task_cpu_store.publish(self.cpu))
        for name in (4,5):
            with patch.object(cpu.guest_clock, 'NS_TICKS', False):
                reply=vm.answer(self.k, self.k.ports[name], name,3405,request(1,8))
                self.assertEqual(reply,(False,NDR+struct.pack('<ii4Q',0,8,36000000,120000,12000000,96000)))
            reply=vm.answer(self.k, self.k.ports[name], name,3405,request(3,93))
            self.assertEqual(reply,(False,NDR+struct.pack('<ii4i',0,4,0,500000,0,4000)))

    def test_rebinding_and_stale_port_cannot_read_new_task(self):
        self.registry()
        old=self.k.ports[5]['metrics_binding']
        registry.register_task(self.k)
        vm.bind(self.k,5,self.k.guest_pid)
        self.assertEqual(self.k.ports[5]['metrics_binding'],old)
        self.work(4500)
        self.assertTrue(self.k.task_cpu_store.publish(self.cpu))
        self.assertIsNone(self.k.task_cpu_store.read(265,old))
        self.assertEqual(cpu.answer(self.k,self.k.ports[5],request(1,8)),(False,NDR+struct.pack('<i',46)))

    def test_cpu_store_expiry_and_independence(self):
        root=self.registry()
        self.work(8000)
        store=cpu.CpuStore(self.k, lambda:self.ns)
        self.assertTrue(store.publish(self.cpu))
        self.assertFalse((root/ipc.DIR).exists())
        pin=store.bind(265)
        self.assertEqual(store.read(265,pin)['total_user'],8000)
        self.ns += ipc.TTL+1
        self.assertIsNone(store.read(265,pin))
        self.assertTrue(store.withdraw())

    def test_cpu_schema_rejections_and_short_requests(self):
        self.registry()
        for key,value in [('total_system', True), ('threads_user',1), ('threads_system',-1), ('unknown',0)]:
            data=dict.fromkeys(cpu.KEYS,0)
            data[key]=value
            with self.assertRaises(ValueError): cpu.validate_cpu(data)
        for body in (request(1,7),request(3,3),request(1,8)[:-1],bytes(8)+request(1,8)[8:]):
            self.assertEqual(cpu.answer(self.k,self.k.ports[5],body),(False,NDR+struct.pack('<i',4)))
        self.assertIsNone(cpu.answer(self.k,self.k.ports[5],request(22,93)))

    def test_actual_thread_clock_and_error_propagation(self):
        self.registry()
        def fake_dispatch(value):
            start=time.thread_time_ns()
            while time.thread_time_ns()-start < 3000000: pass
            if value: raise RuntimeError('engine')
            return 17
        meter=NS(machine=NS(emu_start=fake_dispatch))
        cpu.attach(self.k,meter)
        self.assertEqual(meter.machine.emu_start(False),17)
        with self.assertRaisesRegex(RuntimeError,'engine'): meter.machine.emu_start(True)
        values=meter.task_cpu.snapshot()
        self.assertGreaterEqual(values['total_user'],6000000)
        self.assertEqual(values['threads_user'],values['total_user'])
        meter.task_cpu.tick(time.monotonic_ns())
        self.assertIsNotNone(self.k.task_cpu_store.read(265,self.k.task_metrics_store.own))

if __name__=='__main__': unittest.main()
