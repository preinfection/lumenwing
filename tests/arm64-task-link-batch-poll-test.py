"""Batched readiness retains real stream frames, FD rights and deferred work."""
import array
import fcntl
import os
from pathlib import Path
import pickle
import socket
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_task_link as transport

class BatchPoll(unittest.TestCase):
    def setUp(self):
        self.world=transport.TaskWorld.__new__(transport.TaskWorld)
        self.world.kernel=SimpleNamespace(ports={},record=lambda event:None)
        self.world.links=[];self.world.batch_poll=True;self.sockets=[]
        self.env=patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'0'})
        self.env.start()

    def tearDown(self):
        for link in self.world.links:link.close_descriptors()
        for sock in self.sockets:sock.close()
        self.env.stop()

    def peer(self):
        local,remote=socket.socketpair();self.sockets.extend((local,remote))
        return self.world.add(local,'fixture'),remote

    @staticmethod
    def frame(*args):
        payload=pickle.dumps(args)
        return struct.pack('<II',len(payload),0)+payload

    def test_idle_peers_use_one_readiness_query(self):
        for _ in range(64):self.peer()
        original=transport._macrun_host_select
        with patch.object(transport,'_macrun_host_select',wraps=original) as readiness:
            self.world.poll()
            self.assertEqual(readiness.call_count,1)
        self.world.batch_poll=False
        with patch.object(transport,'_macrun_host_select',wraps=original) as readiness:
            self.world.poll()
            self.assertEqual(readiness.call_count,64)

    def test_partial_frames_remain_ordered(self):
        link,remote=self.peer();received=[];link.on_probe=received.append
        packet=self.frame('probe','first')+self.frame('probe','second')
        remote.sendall(packet[:3]);self.world.poll();self.assertEqual(received,[])
        remote.sendall(packet[3:]);self.world.poll()
        self.assertEqual(received,['first','second'])

    def test_buffered_complete_frame_dispatches_without_new_readiness(self):
        link,_=self.peer();received=[];link.on_probe=received.append
        link.inbox=self.frame('probe','buffered');self.world.poll()
        self.assertEqual(received,['buffered'])

    def test_descriptor_rights_are_delivered_and_closed(self):
        link,remote=self.peer();received=[];descriptors=[]
        def probe():
            descriptors.extend(link.current_fds)
            received.extend(os.pread(fd,32,0) for fd in link.current_fds)
        link.on_probe=probe;fd=os.memfd_create('batch-poll-test',os.MFD_CLOEXEC)
        try:
            os.write(fd,b'actual shared bytes')
            payload=pickle.dumps(('probe',))
            remote.sendmsg([struct.pack('<II',len(payload),1)+payload],
                           [(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
            self.world.poll();self.assertEqual(received,[b'actual shared bytes'])
            for received_fd in descriptors:
                with self.assertRaises(OSError):os.fstat(received_fd)
        finally:os.close(fd)

    def test_retry_bind_runs_without_socket_readiness(self):
        link,_=self.peer();link.retry_binds=[11];calls=[]
        self.world.kernel.ports[11]=dict(link=link,remote=22)
        link.on_bind=lambda name,remote:calls.append((name,remote))
        self.world.poll();self.assertEqual(calls,[(11,22)])

    def test_queued_write_flushes_without_readable_socket(self):
        link,remote=self.peer();packet=self.frame('probe','queued')
        link.outbox.append([packet,[]]);self.world.poll()
        self.assertEqual(remote.recv(4096),packet);self.assertEqual(link.outbox,[])

    def test_eof_removes_the_actual_link(self):
        link,remote=self.peer();remote.close();self.world.poll()
        self.assertTrue(link.closed);self.assertNotIn(link,self.world.links)

    def test_arrival_after_snapshot_is_delivered_on_next_poll(self):
        link,remote=self.peer();received=[];link.on_probe=received.append
        original=transport._macrun_host_select
        def late_arrival(*args):
            result=original(*args)
            remote.sendall(self.frame('probe','late'))
            return result
        with patch.object(transport,'_macrun_host_select',side_effect=late_arrival):
            self.world.poll()
        self.assertEqual(received,[])
        self.world.poll();self.assertEqual(received,['late'])

    def test_peer_above_linux_select_limit_remains_readable(self):
        local,remote=socket.socketpair();self.sockets.extend((local,remote))
        high=socket.socket(fileno=fcntl.fcntl(local.fileno(),fcntl.F_DUPFD_CLOEXEC,1100))
        self.sockets.append(high)
        link=self.world.add(high,'high-fd');received=[];link.on_probe=received.append
        remote.sendall(self.frame('probe','high descriptor'));self.world.poll()
        self.assertEqual(received,['high descriptor'])

if __name__=='__main__':unittest.main()
