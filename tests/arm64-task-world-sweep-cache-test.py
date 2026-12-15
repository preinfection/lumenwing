"""Actual host sockets and transport polling, without executing guest code."""
import gc
import importlib.util
import itertools
import random
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import weakref
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
try:
    import arm64_dict_watch as native
    from arm64_task_world_sweep_cache import SweepCache
except ImportError:native=SweepCache=None
import arm64_task_link as transport

spec=importlib.util.spec_from_file_location('batch_tests',ROOT/'tests/arm64-task-link-batch-poll-test.py')
batch=importlib.util.module_from_spec(spec);spec.loader.exec_module(batch)


@unittest.skipIf(SweepCache is None,'optional CPython dictionary scan helper not built')
class CachedPolling(batch.BatchPoll):
    def setUp(self):
        super().setUp();self.world.sweep_cache=SweepCache()

    def tearDown(self):
        self.world.sweep_cache.close();super().tearDown()

    def test_unchanged_world_skips_per_link_sweeps(self):
        for _ in range(30):self.peer()
        self.world.poll()
        with patch.object(transport.Link,'sweep',side_effect=AssertionError('No rights changed')):
            for _ in range(10):self.world.poll()

    def test_delivery_invalidates_the_negative_proof_before_disposal(self):
        link,remote=self.peer();events=[];ports=self.world.kernel.ports
        ports[10]=dict(link=link,urefs=1,link_sends=1);link.proxies[20]=10
        self.world.kernel.remove_port=lambda name,port:ports.pop(name)
        link.send=lambda *args:events.append(args)
        link.on_probe=lambda:ports[10].update(urefs=0)
        self.world.poll();remote.sendall(self.frame('probe'));self.world.poll()
        self.assertEqual(events,[('release',20,1,0)]);self.assertEqual(ports,{})

    def test_cross_link_disposal_cascade_keeps_original_order(self):
        first,remote=self.peer();second,_=self.peer();ports=self.world.kernel.ports;events=[]
        first.proxies[100]=10;second.proxies[200]=20
        ports[10]=dict(link=first,urefs=1,link_sends=1)
        ports[20]=dict(link=second,urefs=0,transit_refs=1,link_sends=1)
        def remove(name,port):
            ports.pop(name);events.append(('remove',name))
            if name==10:ports[20]['transit_refs']=0
        self.world.kernel.remove_port=remove
        first.send=lambda *args:events.append(args);second.send=lambda *args:events.append(args)
        first.on_probe=lambda:ports[10].update(urefs=0)
        self.world.poll();remote.sendall(self.frame('probe'));self.world.poll()
        self.assertEqual(events,[('remove',10),('release',100,1,0),('remove',20),('release',200,1,0)])

    def test_replacement_proxy_dictionary_is_observed(self):
        link,_=self.peer();ports=self.world.kernel.ports;events=[]
        link.proxies[100]=10;ports[10]=dict(link=link,urefs=1)
        ports[20]=dict(link=link,urefs=0,link_sends=2)
        self.world.kernel.remove_port=lambda name,port:ports.pop(name)
        link.send=lambda *args:events.append(args)
        self.world.poll();link.proxies={200:20};self.world.poll()
        self.assertEqual(events,[('release',200,2,0)])

    def test_group_holds_tokens_but_never_the_watched_dictionary(self):
        first,second,third=native.Token(),native.Token(),native.Token();dictionary={}
        for token in (first,second,third):token.reset((dictionary,))
        del token
        group=native.Group(first,second,third);del first,second,third
        self.assertTrue(group.unchanged);dictionary['x']=1;self.assertFalse(group.unchanged)
        del dictionary;gc.collect();self.assertFalse(group.unchanged)

    def test_world_cache_does_not_retain_a_discarded_world_cycle(self):
        gc.collect();baseline=native.stats()['dictionaries']
        def make():
            world=transport.TaskWorld.__new__(transport.TaskWorld);world.links=[]
            class Kernel:pass
            world.kernel=Kernel();world.kernel.ports={};world.sweep_cache=SweepCache()
            link=transport.Link.__new__(transport.Link);link.world=world;link.proxies={};world.links=[link]
            world.sweep_cache.prepare(world.links,world.kernel.ports)
            return weakref.ref(world)
        reference=make();gc.collect();self.assertIsNone(reference())
        self.assertEqual(native.stats()['dictionaries'],baseline)

    def test_whole_world_proof_checks_every_right_count_combination(self):
        link,_=self.peer();link.proxies={100:10};ports=self.world.kernel.ports
        for refs,once,transit in itertools.product((-1,0,1,4),repeat=3):
            ports[10]=dict(link=link,urefs=refs,send_once=once,transit_refs=transit)
            self.assertEqual(native.all_held([link],ports),max(refs,once,transit)>0)
        ports[10]=dict(link=None,urefs=10)
        self.assertFalse(native.all_held([link],ports))

    def test_link_inbox_changes_do_not_invalidate_a_rights_proof(self):
        link,_=self.peer();cache=self.world.sweep_cache
        self.assertTrue(cache.prepare(self.world.links,self.world.kernel.ports).unchanged)
        link.inbox=b'buffered transport bytes'
        self.assertTrue(cache.guard.unchanged)
        link.proxies={1:2};self.assertFalse(cache.guard.unchanged)

    def test_repeated_rights_changes_back_off_from_redundant_world_scans(self):
        link,_=self.peer();ports=self.world.kernel.ports
        link.proxies[1]=2;ports[2]=dict(link=link,urefs=1)
        cache=self.world.sweep_cache;self.assertIsNotNone(cache.prepare(self.world.links,ports))
        ports[2]['urefs']=2;self.assertIsNone(cache.prepare(self.world.links,ports))
        self.assertGreater(cache.backoff,0)

    def test_randomized_world_mutations_match_original_ordered_sweeps(self):
        rng=random.Random(20261209)
        slow=transport.TaskWorld.__new__(transport.TaskWorld);slow.links=[];slow.batch_poll=False
        from types import SimpleNamespace
        slow.kernel=SimpleNamespace(ports={},record=lambda event:None)
        events=[[],[]]
        for index,world in enumerate((self.world,slow)):
            world.kernel.remove_port=lambda name,port,world=world,index=index:(world.kernel.ports.pop(name),events[index].append(('remove',name)))
            for _ in range(6):
                import socket
                local,remote=socket.socketpair();self.sockets.extend((local,remote))
                link=world.add(local,'random');link.send=lambda *args,index=index:events[index].append(args)
        try:
            for _ in range(3000):
                number=rng.randrange(1,40);slot=rng.randrange(6);action=rng.randrange(7);value=rng.randrange(-1,4)
                for world in (self.world,slow):
                    link=world.links[slot];ports=world.kernel.ports
                    if action==0:link.proxies[number]=number;ports[number]=dict(link=link,urefs=value,link_sends=1)
                    elif action==1:ports.pop(number,None)
                    elif action==2:link.proxies=dict(link.proxies)
                    elif action==3:world.links.reverse()
                    elif number in ports:ports[number][('urefs','send_once','transit_refs')[action-4]]=value
                self.world.poll()
                with patch.object(transport,'_sweep_candidates',None):slow.poll()
                self.assertEqual(events[0],events[1])
                self.assertEqual([link.proxies for link in self.world.links],[link.proxies for link in slow.links])
        finally:slow.close_sockets()


if __name__=='__main__':unittest.main()
