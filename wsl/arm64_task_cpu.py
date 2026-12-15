"""Optional CPU attribution for Lumenwing's single local emulation worker.

User time is worker CPU spent in emu_start (including translation and inline
hooks). System time is worker CPU between dispatches (including the kernel
and bridge). Neither wall time blocked in a syscall nor other host threads
are charged. This is the cost of this emulation, not an estimate of CPU on
Apple hardware. A worker change or nested dispatch makes the sample invalid.
"""
import os
import struct
import threading
import time

import guest_clock
from arm64_task_metrics_store import Store, INTERVAL
from arm64_task_metrics_rpc import NDR, INVALID, UNAVAILABLE, _error

KEYS = ('total_user', 'total_system', 'threads_user', 'threads_system')


def validate_cpu(sample):
    if (type(sample) is not dict or sample.keys() != set(KEYS)
            or any(type(v) is not int or not 0 <= v < 2**63 for v in sample.values())
            or sample['threads_user'] > sample['total_user']
            or sample['threads_system'] > sample['total_system']):
        raise ValueError('invalid CPU counters')
    return sample


class CpuStore(Store):
    directory = '.task-cpu'
    validator = staticmethod(validate_cpu)


class CpuMeter:
    def __init__(self, kernel, clock=time.thread_time_ns):
        self.kernel = kernel
        self.clock = clock
        self.owner = (os.getpid(), threading.get_ident())
        self.previous = self.start = None
        self.active = False
        self.failed = False
        self.total = [0, 0]
        self.due = 0

    def boundary(self, entering):
        """The last dispatched thread owns the kernel work until the next dispatch."""
        if self.failed:
            return
        try:
            now = self.clock()
            if self.active == entering or (os.getpid(), threading.get_ident()) != self.owner:
                raise ValueError('nested dispatch or worker changed')
            if self.start is not None:
                if now < self.start:
                    raise ValueError('CPU clock went backwards')
                self.charge(now - self.start)
            self.active = entering
            if entering:
                self.previous = self.kernel.current
            self.start = now
        except Exception:
            self.failed = True

    def charge(self, elapsed):
        index = 0 if self.active else 1
        thread = self.previous
        if not hasattr(thread, 'task_cpu_times'):
            thread.task_cpu_times = [0, 0]
        thread.task_cpu_times[index] += elapsed
        self.total[index] += elapsed

    def snapshot(self):
        if (self.failed or self.active or self.start is None
                or (os.getpid(), threading.get_ident()) != self.owner):
            raise ValueError('CPU accounting unavailable')
        now = self.clock()
        if now < self.start:
            self.failed = True
            raise ValueError('CPU clock went backwards')
        self.charge(now - self.start)
        self.start = now
        live = [0, 0]
        for thread in self.kernel.threads.values():
            if thread.state != 'exited':
                user, system = getattr(thread, 'task_cpu_times', (0, 0))
                live[0] += user
                live[1] += system
        return validate_cpu(dict(zip(KEYS, self.total + live)))

    def tick(self, now):
        if self.failed or self.start is None or now < self.due:
            return
        self.due = now + INTERVAL
        self.kernel.task_cpu_store.publish(self)


def attach(kernel, meter):
    kernel.task_cpu_store = CpuStore(kernel)
    if meter is None:
        return  # A reader only. Shared workers have no single local dispatch clock.
    cpu = CpuMeter(kernel)
    start = meter.machine.emu_start

    def dispatch(*args, **kwargs):
        cpu.boundary(True)
        try:
            return start(*args, **kwargs)
        finally:
            cpu.boundary(False)

    meter.machine.emu_start = dispatch
    meter.task_cpu = cpu


def answer(kernel, port, body):
    if len(body) < 12:
        return None
    flavor, = struct.unpack_from('<I', body, 8)
    if flavor not in (1, 3):
        return None
    count = 8 if flavor == 1 else 4
    if len(body) != 16 or body[:8] != NDR or struct.unpack_from('<I', body, 12)[0] < count:
        return _error(INVALID)
    pid, binding = port.get('pid'), port.get('metrics_binding')
    if type(pid) is not int or pid < 1 or binding is None:
        return _error(UNAVAILABLE)
    try:
        sample = validate_cpu(kernel.task_cpu_store.read(pid, binding))
        values = [sample[key] for key in KEYS]
        if flavor == 1:
            data = struct.pack('<4Q', *map(guest_clock.ticks_from_ns, values))
        else:
            # task_thread_times_info consists of two signed 32-bit time_value_t pairs.
            data = b''.join(struct.pack('<ii', *divmod(ns // 1000, 1000000)) for ns in values[2:])
    except (OSError, TypeError, ValueError, OverflowError, struct.error):
        return _error(UNAVAILABLE)
    return False, NDR + struct.pack('<iI', 0, count) + data
