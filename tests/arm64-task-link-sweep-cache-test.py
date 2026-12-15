"""Host-only mutation, disposal and lifetime checks; no guest is executed."""
import gc
import importlib.util
from pathlib import Path
import random
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
try:
    import arm64_dict_watch as native
    import arm64_task_link_sweep_cache as cached
    from arm64_task_link_native_v2 import sweep_iter as ordinary
except ImportError:native=cached=ordinary=None
import arm64_task_link as transport

spec=importlib.util.spec_from_file_location('sweep_semantics',ROOT/'tests/arm64-task-link-sweep-test.py')
semantics=importlib.util.module_from_spec(spec);spec.loader.exec_module(semantics)
semantics.sweep_candidates=cached.sweep_iter if cached is not None else None


@unittest.skipIf(cached is None,'optional CPython dictionary scan helper not built')
class CachedSemantics(semantics.SweepTests):
    """Run the original exhaustive rights/cascade contracts on this provider."""


class Owner:pass


@unittest.skipIf(cached is None,'optional CPython dictionary scan helper not built')
class CacheTests(unittest.TestCase):
    def tearDown(self):
        cached._states.clear();gc.collect()

    def fixture(self):
        owner=Owner();ports={2:dict(link=owner,urefs=1,send_once=0,transit_refs=0)}
        return owner,{1:2},SimpleNamespace(ports=ports)

    def test_unchanged_rights_skip_the_scan(self):
        owner,proxies,kernel=self.fixture()
        self.assertIsNone(cached.sweep_iter(proxies,kernel,owner))
        with patch.object(cached,'_scan',side_effect=AssertionError('unchanged scan must be skipped')):
            self.assertIsNone(cached.sweep_iter(proxies,kernel,owner))

    def test_unrelated_port_table_changes_do_not_restart_a_links_scan(self):
        owner,proxies,kernel=self.fixture();cached.sweep_iter(proxies,kernel,owner)
        kernel.ports[999]=dict(urefs=0);del kernel.ports[999]
        with patch.object(cached,'_scan',side_effect=AssertionError('unrelated port invalidation')):
            self.assertIsNone(cached.sweep_iter(proxies,kernel,owner))

    def test_repeated_proxy_layout_changes_back_off_to_the_ordinary_scan(self):
        owner,proxies,kernel=self.fixture();cached.sweep_iter(proxies,kernel,owner)
        proxies[3]=4;kernel.ports[4]=dict(link=owner,urefs=1)
        self.assertIsNone(cached.sweep_iter(proxies,kernel,owner))
        self.assertGreater(cached._states[owner][4][0],0)
        kernel.ports[4]['urefs']=0
        self.assertEqual(list(cached.sweep_iter(proxies,kernel,owner)),[(3,4)])

    def test_filtered_keys_compare_integer_values_not_object_addresses(self):
        token=native.Token();dictionary={};key=int('100000')
        token.reset_keys(dictionary,(key,));dictionary[int('100000')]='value'
        self.assertFalse(token.unchanged)
        token.reset_keys(dictionary,(key,));dictionary[1<<100]='unusual key'
        self.assertFalse(token.unchanged)

    def test_added_proxy_during_subscription_cannot_create_a_stale_cache(self):
        owner,proxies,kernel=self.fixture();original=cached.Token;injected=[False]
        class Inject:
            def __init__(self):self.token=original()
            def __getattr__(self,name):return getattr(self.token,name)
            def extend(self,values):
                if not injected[0]:
                    injected[0]=True;proxies[3]=4;kernel.ports[4]=dict(link=owner,urefs=1)
                return self.token.extend(values)
        with patch.object(cached,'Token',Inject):self.assertIsNone(cached.sweep_iter(proxies,kernel,owner))
        kernel.ports[4]['urefs']=0
        self.assertEqual(list(cached.sweep_iter(proxies,kernel,owner)),[(3,4)])

    def test_every_counter_and_owner_change_invalidates_cached_live_rights(self):
        for field,value in (('urefs',0),('send_once',1),('transit_refs',1),('link',None)):
            owner,proxies,kernel=self.fixture();cached.sweep_iter(proxies,kernel,owner)
            kernel.ports[2][field]=value
            with patch.object(cached,'_scan',wraps=ordinary) as scan:
                actual=list(cached.sweep_iter(proxies,kernel,owner) or ())
            self.assertEqual(scan.call_count,1)
            self.assertEqual(actual,list(ordinary(proxies,kernel,owner) or ()))

    def test_port_and_proxy_table_replacements_are_not_reused(self):
        owner,proxies,kernel=self.fixture();cached.sweep_iter(proxies,kernel,owner)
        kernel.ports={2:dict(link=owner,urefs=0)}
        self.assertEqual(list(cached.sweep_iter(proxies,kernel,owner)),[(1,2)])
        kernel.ports[2]['urefs']=1;cached.sweep_iter(proxies,kernel,owner)
        proxies={3:999}
        self.assertEqual(list(cached.sweep_iter(proxies,kernel,owner)),[(3,999)])

    def test_add_delete_clear_and_clone_invalidate_container_snapshots(self):
        for operation in ('add','delete','clear','clone'):
            owner,proxies,kernel=self.fixture();cached.sweep_iter(proxies,kernel,owner)
            if operation=='add':proxies[3]=999
            elif operation=='delete':del kernel.ports[2]
            elif operation=='clear':kernel.ports.clear()
            else:kernel.ports.clear();kernel.ports.update({2:dict(link=owner,urefs=0)})
            self.assertEqual(list(cached.sweep_iter(proxies,kernel,owner) or ()),list(ordinary(proxies,kernel,owner) or ()))

    def test_extend_cannot_erase_an_invalidation_during_subscription(self):
        token=native.Token();container={};port={}
        token.reset((container,));container['new']='entry';token.extend((port,))
        self.assertFalse(token.unchanged)

    def test_dead_dictionaries_are_not_retained_or_dereferenced(self):
        gc.collect();baseline=native.stats()['dictionaries'];events=[]
        class Sentinel:
            def __del__(self):events.append('released')
        token=native.Token();dictionary={'sentinel':Sentinel()};token.reset((dictionary,))
        del dictionary;gc.collect()
        self.assertEqual(events,['released']);self.assertFalse(token.unchanged)
        self.assertEqual(native.stats()['dictionaries'],baseline)

    def test_cache_does_not_keep_owner_or_kernel_cycles_alive(self):
        gc.collect();baseline=native.stats()['dictionaries']
        def make():
            owner,proxies,kernel=self.fixture();owner.kernel=kernel;owner.proxies=proxies
            cached.sweep_iter(proxies,kernel,owner)
            return weakref.ref(owner)
        reference=make();gc.collect()
        self.assertIsNone(reference());self.assertEqual(native.stats()['dictionaries'],baseline)

    def test_multiple_tokens_can_watch_the_same_dictionary_independently(self):
        first=native.Token();second=native.Token();dictionary={}
        first.reset((dictionary,));second.reset((dictionary,));first.clear()
        dictionary['x']=1;self.assertFalse(second.unchanged)
        second.reset((dictionary,));self.assertTrue(second.unchanged)

    def test_custom_identity_or_mapping_keeps_original_behavior(self):
        class EqualOwner:
            def __hash__(self):return 1
            def __eq__(self,other):return True
        owner=EqualOwner();proxies={1:2};kernel=SimpleNamespace(ports={2:dict(link=owner,urefs=1)})
        with patch.object(cached,'_scan',wraps=ordinary) as scan:
            cached.sweep_iter(proxies,kernel,owner);cached.sweep_iter(proxies,kernel,owner)
        self.assertEqual(scan.call_count,2)

    def test_randomized_mutations_match_uncached_disposal_exactly(self):
        rng=random.Random(20261208)
        def fixture():
            link=transport.Link.__new__(transport.Link);link.proxies={};ports={};events=[]
            link.kernel=SimpleNamespace(ports=ports,remove_port=lambda name,port:(ports.pop(name),events.append(('remove',name))))
            link.send=lambda *args:events.append(args)
            return link,events
        fast,fast_events=fixture();slow,slow_events=fixture()
        for _ in range(4000):
            name=rng.randrange(1,50);remote=1000+name;action=rng.randrange(7);value=rng.randrange(-1,4)
            for link in (fast,slow):
                if action==0:
                    link.proxies[remote]=name;link.kernel.ports[name]=dict(link=link,urefs=value,link_sends=1)
                elif action==1:link.kernel.ports.pop(name,None)
                elif name in link.kernel.ports:
                    field=('urefs','send_once','transit_refs','link','extra')[action-2]
                    link.kernel.ports[name][field]=None if field=='link' else value
            with patch.object(transport,'_sweep_candidates',cached.sweep_iter):fast.sweep()
            with patch.object(transport,'_sweep_candidates',None):slow.sweep()
            self.assertEqual(fast.proxies,slow.proxies);self.assertEqual(fast_events,slow_events)
            normalized=lambda link:{name:{k:v for k,v in port.items() if k!='link'} for name,port in link.kernel.ports.items()}
            self.assertEqual(normalized(fast),normalized(slow))


if __name__=='__main__':unittest.main()
