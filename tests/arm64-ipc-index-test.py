"""Sparse receiver expiry and knote lookup preserve legacy delivery ordering."""
import collections,random,sys,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ipc import IPCKernel,RCV_TIMED_OUT
from arm64_kqueue import _Knotes,EVFILT_MACHPORT,EVFILT_USER

class Kernel:
    _ensure_waiter_index=IPCKernel._ensure_waiter_index
    _expire=IPCKernel._expire
    def __init__(self):
        self.ipc_ports={};self.woken=[];self.timers=SimpleNamespace(expire=lambda:None)
    def wake(self,thread,status):self.woken.append((thread,status))

class Checks(unittest.TestCase):
    def test_receiver_expiry_matches_port_and_waiter_order_with_sparse_activity(self):
        kernel=Kernel();expected=[];now=1000
        for name in range(3000):kernel.ipc_ports[name]={'waiters':collections.deque()}
        # Active insertion order deliberately differs from port creation order.
        for name in (2999,400,2,702):
            for slot,deadline in enumerate((1200,900,None,800)):
                kernel.ipc_ports[name]['waiters'].append(dict(thread=(name,slot),deadline=deadline))
        for state in kernel.ipc_ports.values():
            for waiter in state['waiters']:
                if waiter['deadline'] is not None and waiter['deadline']<=now:expected.append((waiter['thread'],RCV_TIMED_OUT))
        with patch('arm64_ipc.time.monotonic_ns',return_value=now):kernel._expire()
        self.assertEqual(kernel.woken,expected)
        self.assertEqual(len(kernel.ipc_waiter_states),4)
        # Removing a receiver because a message arrived cancels its timeout.
        queue=kernel.ipc_ports[2]['waiters'];cancelled=queue.popleft()['thread'];queue.clear()
        self.assertNotIn(queue.ordinal,kernel.ipc_waiter_states)
        previous=len(kernel.woken)
        with patch('arm64_ipc.time.monotonic_ns',return_value=2000):kernel._expire()
        self.assertNotIn((cancelled,RCV_TIMED_OUT),kernel.woken[previous:])
        self.assertEqual(len(kernel.ipc_waiter_states),3) # untimed receivers remain.
        for state in kernel.ipc_ports.values():state['waiters'].clear()
        self.assertFalse(kernel.ipc_waiter_states)

    def test_expiry_does_not_walk_idle_ports_after_checkpoint_migration(self):
        class Ports(dict):
            def values(self):
                if getattr(self,'observed',False):raise AssertionError('Idle ports were scanned again')
                self.observed=True;return super().values()
        kernel=Kernel();kernel.ipc_ports=Ports({name:{'waiters':collections.deque()} for name in range(3000)})
        kernel._expire()
        for _ in range(100):kernel._expire()

    def test_indexed_knote_candidates_match_full_scan_after_replacement_and_delete(self):
        indexed=_Knotes();reference={};randomizer=random.Random(144)
        for turn in range(5000):
            key=randomizer.randrange(1200)
            if key in reference and turn%3==0:
                indexed.pop(key);reference.pop(key)
            else:
                ident=randomizer.randrange(13);kind=EVFILT_MACHPORT if turn%4 else EVFILT_USER
                note=SimpleNamespace(ident=ident,filter=kind,udata=turn,disabled=False)
                indexed[key]=note;reference[key]=note
            name=randomizer.randrange(13)
            self.assertEqual([kn.udata for kn in indexed.for_port(name)],
                             [kn.udata for kn in reference.values() if kn.filter==EVFILT_MACHPORT and kn.ident==name])
        indexed.clear();self.assertEqual(list(indexed.for_port(1)),[])

if __name__=='__main__':unittest.main(verbosity=2)
