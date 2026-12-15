"""Concurrent socket clients retain independent ownership, failure and cleanup."""
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'windows'),str(Path(__file__).resolve().parents[1]/'wsl')]
from arm64_metal_rpc import receive_packet,send_packet
from native_metal_sessions import OwnedSession,serve_sessions


class Executor:
    def __init__(self):self.values={};self.closed=threading.Event()
    def execute(self,request,payloads):
        if request['op']=='fail':raise ValueError('actual executor refusal')
        if request['op']=='put':self.values[request['id']]=request['value']
        return dict(result=self.values.get(request.get('id'))),payloads
    def close(self):self.closed.set()


class Sessions(unittest.TestCase):
    def setUp(self):
        self.listener=socket.socket();self.listener.bind(('127.0.0.1',0));self.listener.listen(8)
        self.token=os.urandom(32);self.stop=threading.Event();self.executors=[];self.errors=[]
        def factory():
            executor=Executor();self.executors.append(executor);return executor
        self.worker=threading.Thread(target=serve_sessions,args=(self.listener,self.token,factory),
            kwargs=dict(stop=self.stop,on_error=self.errors.append,max_clients=4))
        self.worker.start();self.peers=[]
    def tearDown(self):
        for peer in self.peers:peer.close()
        self.stop.set();self.worker.join(3);self.listener.close()
        self.assertFalse(self.worker.is_alive(),'Server did not retire')
        self.assertTrue(all(executor.closed.is_set() for executor in self.executors))
    def peer(self,token=None):
        peer=socket.create_connection(self.listener.getsockname(),timeout=2);peer.settimeout(2)
        peer.sendall(self.token if token is None else token);self.peers.append(peer);return peer
    def request(self,peer,**request):
        send_packet(peer,request,[b'payload']);reply,payloads=receive_packet(peer)
        if 'fatal' not in reply:self.assertEqual(payloads,[b'payload'])
        return reply
    def test_overlapping_resource_ids_are_isolated_while_both_peers_remain_open(self):
        first=self.peer();second=self.peer()
        self.assertEqual(self.request(first,op='put',id=1,value='first')['result'],'first')
        self.assertEqual(self.request(second,op='put',id=1,value='second')['result'],'second')
        self.assertEqual(self.request(first,op='get',id=1)['result'],'first')
        self.assertEqual(self.request(second,op='get',id=1)['result'],'second')
    def test_one_executor_refusal_does_not_stop_the_other_peer(self):
        first=self.peer();second=self.peer()
        self.request(second,op='put',id=1,value='survives')
        self.assertEqual(self.request(first,op='fail')['fatal'],'actual executor refusal')
        self.assertEqual(self.request(second,op='get',id=1)['result'],'survives')
        self.assertTrue(any(isinstance(error,ValueError) for error in self.errors))
    def test_closed_client_does_not_end_the_endpoint_and_a_new_client_is_empty(self):
        first=self.peer();self.request(first,op='put',id=1,value='old');first.close()
        self.assertTrue(self.executors[0].closed.wait(2))
        second=self.peer();self.assertIsNone(self.request(second,op='get',id=1)['result'])
    def test_wrong_authentication_cannot_create_an_executor(self):
        peer=self.peer(bytes(32));self.assertEqual(peer.recv(1),b'')
        self.assertEqual(self.executors,[])
    def test_connection_bound_includes_peers_that_have_not_authenticated(self):
        occupied=[]
        for _ in range(4):
            peer=socket.create_connection(self.listener.getsockname(),timeout=2);peer.settimeout(2)
            self.peers.append(peer);occupied.append(peer)
        # The fifth accept is refused before allocating an executor or thread.
        fifth=socket.create_connection(self.listener.getsockname(),timeout=2);fifth.settimeout(2);self.peers.append(fifth)
        self.assertEqual(fifth.recv(1),b'');self.assertEqual(self.executors,[])


class Ownership(unittest.TestCase):
    def test_cleanup_is_once_and_dispatcher_survives_until_native_objects_are_released(self):
        events=[]
        class Native:
            def close(self):events.append('objects')
        class Drawing:
            def close(self):events.append('dispatcher')
        session=OwnedSession(Native(),Drawing(),lambda ex:events.append('receipt'))
        session.close();session.close();self.assertEqual(events,['objects','dispatcher','receipt'])
    def test_native_cleanup_failure_still_retires_dispatcher(self):
        events=[]
        class Native:
            def close(self):raise ValueError('native cleanup failed')
        class Drawing:
            def close(self):events.append('dispatcher')
        with self.assertRaisesRegex(ValueError,'native cleanup failed'):OwnedSession(Native(),Drawing()).close()
        self.assertEqual(events,['dispatcher'])


if __name__=='__main__':unittest.main()
