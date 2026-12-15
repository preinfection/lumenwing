"""Real task-link sockets; host-only FIFO, timeout, forwarding and death tests."""
import collections
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parents[1]/'wsl'), '/root/macrun-tools/arm64-deps']
from arm64_ipc import IPCKernel, Right
from arm64_task_link import TaskWorld
from arm64_semaphore_link import for_kernel


class Kernel(IPCKernel):
    @property
    def guest_pid(self): return self.identity


class SemaphoreLinks(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'LUMENWING_SIM_PROCESSES':'0'})
        self.env.start(); self.worlds = []; self.sockets = []

    def tearDown(self):
        for world in self.worlds:
            for link in world.links: link.close_descriptors()
        for sock in self.sockets: sock.close()
        self.env.stop()

    def kernel(self):
        k = Kernel.__new__(Kernel)
        k.ports = {}; k.next_port = 0x1003; k.identity = len(self.worlds)+100
        k.threads = {}; k.run_queue = []; k.ipc_ports = {}
        k._expire = lambda: None; k.idle_calls=[]
        k.expire_earliest_deadline = lambda:k.idle_calls.append(bool(for_kernel(k).outgoing))
        k._port = k.ports.get; k._check_no_senders = lambda name: None
        k.record = lambda event: None; k.remove_port = lambda name, port: k.ports.pop(name)
        k.timers = SimpleNamespace(next_deadline=lambda:None); k.idle_budget_end = None
        world = TaskWorld(k); self.worlds.append(world)
        return k

    def connect(self, a, b):
        left, right = socket.socketpair(); self.sockets.extend((left,right))
        return a.task_world.add(left,'peer'), b.task_world.add(right,'peer')

    def semaphore(self, k, value=0):
        return k.new_port('semaphore',value=value,active=True,waiters=collections.deque())

    def transfer(self, sender, receiver, name, links):
        right = Right(name,17,19); sender._consume(right)
        token = links[0].export(right)
        return receiver._copyout_right(links[1].bring(token))

    def pump(self):
        for _ in range(8):
            for world in self.worlds: world.poll()

    def request(self, k, name, operation='wait', fields=None):
        results = []; ready = []
        if fields is None: fields = ((k.guest_pid,1),None,False)
        cancel = for_kernel(k).request(k.ports[name],operation,fields,
                                       lambda:ready.append(True),results.append)
        return results,ready,cancel

    def pair(self, value=0):
        a,b = self.kernel(),self.kernel(); links = self.connect(a,b)
        name = self.semaphore(a,value); remote = self.transfer(a,b,name,links)
        return a,b,name,remote,links

    def test_fifo_wake_and_count_conservation(self):
        a,b,name,remote,_ = self.pair()
        first = self.request(b,remote); second = self.request(b,remote)
        self.pump(); self.assertEqual(len(a.ports[name]['waiters']),2)
        a.signal_port(a.ports[name],None,False); self.pump()
        self.assertEqual(first[0],[0]); self.assertEqual(second[0],[])
        a.signal_port(a.ports[name],None,False); self.pump()
        self.assertEqual(second[0],[0]); self.assertEqual(a.ports[name]['value'],0)

    def test_multi_hop_uses_the_original_owner_and_cleans_relays(self):
        a,b,name,remote,_ = self.pair(); c = self.kernel(); links = self.connect(b,c)
        distant = self.transfer(b,c,remote,links)
        results,ready,_ = self.request(c,distant); self.pump()
        self.assertEqual(ready,[True]); self.assertEqual(results,[])
        self.assertEqual(len(a.ports[name]['waiters']),1)
        a.signal_port(a.ports[name],None,False); self.pump()
        self.assertEqual(results,[0])
        for k in (a,b,c):
            manager = for_kernel(k)
            self.assertFalse(manager.incoming or manager.outgoing or manager.waits)

    def test_cancel_removes_the_owner_wait_without_consuming_a_later_signal(self):
        a,b,name,remote,_ = self.pair(); results,_,cancel = self.request(b,remote)
        self.pump(); cancel(); self.pump()
        self.assertFalse(a.ports[name]['waiters']); self.assertEqual(results,[])
        a.signal_port(a.ports[name],None,False)
        result,_,_ = self.request(b,remote,fields=((b.guest_pid,1),None,True))
        self.pump(); self.assertEqual(result,[0]); self.assertEqual(a.ports[name]['value'],0)

    def test_timeout_and_signal_race_has_one_result(self):
        a,b,name,remote,_ = self.pair()
        with patch('guest_clock.monotonic_ns',return_value=100):
            results,_,_ = self.request(b,remote,fields=((b.guest_pid,1),200,False)); self.pump()
        with patch('guest_clock.monotonic_ns',return_value=200):
            self.pump(); a.signal_port(a.ports[name],None,False); self.pump()
        self.assertEqual(results,[49]); self.assertEqual(a.ports[name]['value'],1)

    def test_signal_before_timeout_cannot_be_changed_by_later_expiry(self):
        a,b,name,remote,_ = self.pair()
        with patch('guest_clock.monotonic_ns',return_value=100):
            results,_,_ = self.request(b,remote,fields=((b.guest_pid,1),200,False)); self.pump()
            a.signal_port(a.ports[name],None,False); self.pump()
        with patch('guest_clock.monotonic_ns',return_value=300): self.pump()
        self.assertEqual(results,[0]); self.assertEqual(a.ports[name]['value'],0)

    def test_signal_all_wakes_existing_waiters_without_preposting(self):
        a,b,name,remote,_ = self.pair()
        waits = [self.request(b,remote) for _ in range(3)]; self.pump()
        a.signal_port(a.ports[name],None,True,prepost=False); self.pump()
        self.assertEqual([item[0] for item in waits],[[0],[0],[0]])
        a.signal_port(a.ports[name],None,True,prepost=False)
        self.assertEqual(a.ports[name]['value'],0)

    def test_targeted_signal_selects_the_named_remote_thread(self):
        a,b,name,remote,_ = self.pair()
        first = self.request(b,remote,fields=((b.guest_pid,1),None,False))
        second = self.request(b,remote,fields=((b.guest_pid,2),None,False)); self.pump()
        self.assertEqual(a.signal_port(a.ports[name],(b.guest_pid,2),False,prepost=False),0)
        self.pump(); self.assertEqual(first[0],[]); self.assertEqual(second[0],[0])
        self.assertEqual(a.signal_port(a.ports[name],(b.guest_pid,2),False,prepost=False),24)

    def test_owner_destroy_wakes_pending_requests_and_turns_rights_dead(self):
        a,b,name,remote,_ = self.pair(); results,_,_ = self.request(b,remote); self.pump()
        a.destroy_semaphore(a.ports[name]); a.remove_port(name,a.ports[name]); self.pump()
        self.assertEqual(results,[37]); self.assertEqual(b.ports[remote]['kind'],'dead')

    def test_caller_eof_removes_an_asserted_wait(self):
        a,b,name,remote,links = self.pair(); self.request(b,remote); self.pump()
        links[1].sock.close(); links[1].closed=True
        a.task_world.poll()
        self.assertFalse(a.ports[name]['waiters']); self.assertFalse(for_kernel(a).incoming)

    def test_owner_eof_terminates_a_wait_even_if_a_send_already_observed_eof(self):
        a,b,name,remote,links = self.pair(); results,_,_ = self.request(b,remote); self.pump()
        links[0].sock.close(); links[0].closed=True
        links[1].fill()  # Observes EOF outside the normal poll path.
        self.assertTrue(links[1].closed)
        b.task_world.poll()
        self.assertEqual(results,[37]); self.assertFalse(for_kernel(b).outgoing)

    def test_idle_path_drains_closed_peers_before_falling_back_to_an_untimed_wait(self):
        a,b,name,remote,links = self.pair(); results,_,_ = self.request(b,remote); self.pump()
        links[0].sock.close(); links[0].closed=True; links[1].fill()
        b.expire_earliest_deadline()
        self.assertEqual(results,[37]); self.assertEqual(b.idle_calls,[False])

    def test_repeated_send_rights_reuse_the_same_name_and_release_all_credits(self):
        a,b,name,remote,links = self.pair()
        again = self.transfer(a,b,name,links)
        self.assertEqual(again,remote); self.assertEqual(b.ports[remote]['urefs'],2)
        b.ports[remote]['urefs']=0; self.pump()
        self.assertNotIn(remote,b.ports); self.assertEqual(a.ports[name]['transit_refs'],0)

    def test_cancellation_result_cannot_override_an_already_granted_wakeup(self):
        a,b,name,remote,_ = self.pair(); results,_,cancel = self.request(b,remote); self.pump()
        a.signal_port(a.ports[name],None,False)  # Real success is queued, not received yet.
        cancel(37); self.pump()
        self.assertEqual(results,[0]); self.assertEqual(a.ports[name]['value'],0)

    def test_cancellation_result_is_acknowledged_by_the_owner_before_returning(self):
        a,b,name,remote,_ = self.pair(); results,_,cancel = self.request(b,remote); self.pump()
        cancel(37); self.assertEqual(results,[]); self.pump()
        self.assertEqual(results,[37]); self.assertFalse(a.ports[name]['waiters'])
        a.signal_port(a.ports[name],None,False); self.assertEqual(a.ports[name]['value'],1)

    def test_failed_remote_signal_cancels_a_registered_local_wait(self):
        a,b,name,remote,links = self.pair(); local = self.semaphore(b)
        links[1].closed=True
        b.current=SimpleNamespace(ident=1); results=[]
        b.mach_return=lambda pc,event,value:results.append(value)
        b.block=lambda *args: self.fail('Synchronous failure must not block')
        for_kernel(b).wait(0,{},b.ports[local],b.ports[remote],None,False)
        self.assertEqual(results,[37]); self.assertFalse(b.ports[local]['waiters'])

    def test_owner_destruction_reaches_rights_forwarded_through_another_task(self):
        a,b,name,remote,_ = self.pair(); c=self.kernel(); links=self.connect(b,c)
        distant=self.transfer(b,c,remote,links)
        a.destroy_semaphore(a.ports[name]); a.remove_port(name,a.ports[name]); self.pump()
        self.assertEqual(b.ports[remote]['kind'],'dead')
        self.assertEqual(c.ports[distant]['kind'],'dead')

    def test_last_exported_send_right_retires_the_unreferenced_owner_object(self):
        a,b,name,remote,_ = self.pair(); a.ports[name]['urefs']=0
        b.ports[remote]['urefs']=0; self.pump()
        self.assertNotIn(name,a.ports);self.assertNotIn(remote,b.ports)

    def test_an_asserted_wait_holds_the_object_after_the_last_send_right_is_dropped(self):
        a,b,name,remote,_ = self.pair(); results,_,cancel=self.request(b,remote);self.pump()
        a.ports[name]['urefs']=0;b.ports[remote]['urefs']=0;self.pump()
        self.assertIn(name,a.ports);self.assertEqual(results,[])
        cancel();self.pump();self.assertNotIn(name,a.ports)


if __name__ == '__main__': unittest.main()
