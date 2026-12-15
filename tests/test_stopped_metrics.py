"""Exercise the real suspended-launch loop and task metrics IPC. No guest is started."""
from pathlib import Path
import os
import struct
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_guest_processes as registry
import arm64_process
import arm64_task_metrics_store as ipc
import arm64_task_measure as measure
from arm64_task_metrics import Ledger
from arm64_task_metrics_rpc import try_task_info


class StoppedMetricsTests(unittest.TestCase):
    def test_stopped_task_keeps_its_meter_fresh(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,LUMENWING_PROC_REGISTRY=folder):
            guest = NS(guest_pid=342, guest_ppid=271, guest_pgid=271, debug_attached=False)
            registry.register_task(guest)
            stamp = 0
            store = ipc.Store(guest,lambda:stamp)
            reader = NS(task_metrics_store=ipc.Store(guest,lambda:stamp))
            pin = reader.task_metrics_store.bind(guest.guest_pid)
            port=dict(kind='task_name',pid=guest.guest_pid,metrics_binding=pin)
            body=bytes.fromhex('0000000001000000170000005d000000')
            ledger = Ledger(page_events=True,purge_events=True)
            ledger.map(0x4000,0x4000)
            ledger.resident(0x4000,1)
            ledger.totals(purgeable_volatile_pmap=0, purgeable_volatile_resident=0,
                          reusable=0,reusable_peak=0,compressed=0,compressed_peak=0,
                          compressed_lifetime=0,phys_footprint=4096)
            meter = guest.task_meter = measure.Meter(NS(),clock=lambda:stamp)
            meter.snapshot = ledger.snapshot
            meter.store = store
            meter.tick()
            def status():
                result=try_task_info(reader,port,3405,body)
                return struct.unpack_from('<i',result[1],8)[0]
            self.assertEqual(status(),0)
            calls = []
            class Gate:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def settimeout(self,t):calls.append(t)
                def recv(self,size):
                    nonlocal stamp
                    stamp += 100_000_000
                    if stamp <= 3*ipc.TTL:raise TimeoutError
                    calls.append(status())
                    return b'C'
            proc=NS(start_gate=Gate(),kernel=guest,_audit=None,poll_kill_request=lambda pid:None)
            arm64_process.ProcessSupport.wait_for_launch(proc)
            self.assertEqual(calls,[.1,0])
            stamp += ipc.TTL+1
            self.assertEqual(status(),46)  # No more heartbeats. Expiration must still work.

    def test_gate_without_meter_still_closes_on_eof(self):
        from socket import socketpair
        left,right=socketpair()
        right.close()
        proc=NS(start_gate=left,kernel=NS(),_audit=None,poll_kill_request=lambda pid:None)
        with self.assertRaisesRegex(ValueError,'closed suspended launch'):
            arm64_process.ProcessSupport.wait_for_launch(proc)
        self.assertEqual(left.fileno(),-1)

if __name__=='__main__':unittest.main()
