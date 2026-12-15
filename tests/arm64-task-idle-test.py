"""Real socket wakeups and timer bounds with reduced background idle polling."""
import os
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_task_link import TaskWorld

class IdleTests(unittest.TestCase):
    def world(self,deadline=None,name='backgroundd'):
        kernel=SimpleNamespace(main_path='/usr/libexec/'+name,_expire=lambda:None,
            expire_earliest_deadline=lambda:None,remove_port=lambda *args:None,
            threads={},timers=SimpleNamespace(next_deadline=lambda:deadline),idle_budget_end=None)
        return kernel,TaskWorld(kernel)

    def test_real_socket_message_wakes_before_background_poll_interval(self):
        import arm64_sockets
        left,right=socket.socketpair()
        try:
            kernel,world=self.world()
            world.links=[SimpleNamespace(closed=False,sock=left,outbox=[])]
            # TaskWorld polls both before and after select. The real poll
            # drains available data without blocking in the initial probe.
            left.setblocking(False)
            received=bytearray()
            def drain():
                try:received.extend(left.recv(1))
                except BlockingIOError:pass
            world.poll=drain
            sender=threading.Timer(0.02,lambda:right.sendall(b'x'))
            with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1','LUMENWING_INPUT_DIR':''}),patch.object(arm64_sockets,'descriptors',return_value=[]):
                sender.start();started=time.monotonic()
                kernel.expire_earliest_deadline()
                elapsed=time.monotonic()-started
            sender.join()
            self.assertEqual(received,b'x')
            self.assertLess(elapsed,0.2)
        finally:left.close();right.close()

    def test_actual_wait_honors_nearer_timer_deadline(self):
        import arm64_sockets
        left,right=socket.socketpair()
        try:
            kernel,world=self.world(time.monotonic_ns()+20_000_000)
            world.links=[SimpleNamespace(closed=False,sock=left,outbox=[])]
            world.poll=lambda:None
            with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1','LUMENWING_INPUT_DIR':''}),patch.object(arm64_sockets,'descriptors',return_value=[]):
                started=time.monotonic();kernel.expire_earliest_deadline();elapsed=time.monotonic()-started
            self.assertLess(elapsed,0.2)
        finally:left.close();right.close()

    def test_ui_and_input_keep_original_cadence(self):
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1','LUMENWING_INPUT_DIR':''}):
            for name in ('SpringBoard','backboardd','SimRenderServer','macrun-hid-client','launchd_sim'):
                self.assertEqual(self.world(name=name)[1].idle_slice(),0.02)
            world=self.world()[1];self.assertEqual(world.idle_slice(),0.25)
            with patch.dict(os.environ,{'LUMENWING_INPUT_DIR':'/owned/input'}):
                self.assertEqual(world.idle_slice(),0.02)

if __name__=='__main__':unittest.main(verbosity=2)
