"""The optional fast scan must preserve ordinary disposal, ordering and cascades."""
import itertools
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_task_link as transport
try:
    from arm64_task_link_native_v2 import sweep_iter as sweep_candidates
except ImportError:
    sweep_candidates=None

@unittest.skipIf(sweep_candidates is None,'optional native scan not built')
class SweepTests(unittest.TestCase):
    def run_sweep(self,fast,specs,cascade=False,add_proxy=False):
        link=transport.Link.__new__(transport.Link);events=[]
        link.proxies={100+i:200+i for i in range(len(specs))}
        ports={}
        for i,spec in enumerate(specs):
            if spec is None:continue
            fields=dict(spec);fields['link']=link if fields.pop('owned',True) else None
            ports[200+i]=fields
        def remove(name,port):
            events.append(('remove',name));ports.pop(name)
            if cascade and name==200:ports[201]['transit_refs']=0
            if add_proxy and name==200:
                link.proxies[999]=888;ports[888]=dict(link=link,urefs=0)
        link.kernel=SimpleNamespace(ports=ports,remove_port=remove)
        link.send=lambda *args:events.append(args)
        with patch.object(transport,'_sweep_candidates',fast):link.sweep()
        normalized={n:{k:v for k,v in p.items() if k!='link'} for n,p in ports.items()}
        return link.proxies,normalized,events

    def test_all_right_count_combinations_match_fallback(self):
        specs=[]
        owner=object()
        for refs,once,transit,owned in itertools.product((-1,0,1,5),(-1,0,1,5),(-1,0,1,5),(False,True)):
            specs.append(dict(urefs=refs,send_once=once,transit_refs=transit,owned=owned,link_sends=3,link_onces=2))
            port=dict(urefs=refs,send_once=once,transit_refs=transit,link=owner if owned else None)
            expected=[(1,2)] if not owned or max(refs,once,transit)<=0 else []
            self.assertEqual(list(sweep_candidates({1:2},SimpleNamespace(ports={2:port}),owner) or ()),expected)
        specs.extend((None,dict(urefs=0)))
        self.assertEqual(self.run_sweep(sweep_candidates,specs),self.run_sweep(None,specs))

    def test_disposal_can_make_a_later_proxy_unused(self):
        specs=[dict(urefs=0,transit_refs=0),dict(urefs=0,transit_refs=1)]
        expected=self.run_sweep(None,specs,cascade=True)
        actual=self.run_sweep(sweep_candidates,specs,cascade=True)
        self.assertEqual(actual,expected)
        self.assertEqual(actual[2],[('remove',200),('release',100,0,0),('remove',201),('release',101,0,0)])

    def test_live_rights_are_never_released(self):
        specs=[dict(urefs=1),dict(urefs=0,send_once=1),dict(urefs=0,transit_refs=1)]
        actual=self.run_sweep(sweep_candidates,specs)
        self.assertEqual(actual,self.run_sweep(None,specs))
        self.assertFalse(actual[2])

    def test_new_proxy_waits_for_the_next_snapshot(self):
        specs=[dict(urefs=0)]
        actual=self.run_sweep(sweep_candidates,specs,add_proxy=True)
        self.assertEqual(actual,self.run_sweep(None,specs,add_proxy=True))
        self.assertEqual(actual[0],{999:888})

    def test_unusual_mapping_or_value_uses_original_python(self):
        class Port(dict):pass
        owner=object()
        proxies={1:2};items=list(proxies.items())
        self.assertEqual(list(sweep_candidates(proxies,SimpleNamespace(ports={2:Port(link=owner,urefs=0)}),owner)),items)
        self.assertEqual(list(sweep_candidates(proxies,SimpleNamespace(ports={2:dict(link=owner,urefs=False)}),owner)),items)
        self.assertEqual(list(sweep_candidates(proxies,SimpleNamespace(ports=Port()),owner)),items)

if __name__=='__main__':unittest.main()
