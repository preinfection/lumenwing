#!/usr/bin/env python3
"""@rpath through the whole load chain, as real dyld does, and a load stopped partway that is retried. Measured need: real Xcode 27.2's XCBProjectModel, SWBUtil and SWBLibc, on r70."""
import pathlib,sys,tempfile,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_dyld import Loader

def image(path,rpaths=(),libraries=()):
    return types.SimpleNamespace(path=pathlib.Path(path),info=dict(rpaths=list(rpaths),libraries=[dict(path=name,weak=False) for name in libraries]),dependencies=[])

class Initializers(unittest.TestCase):
    def test_nested_dlopen_does_not_initialize_unrelated_launch_images(self):
        def item(name,deps=()):
            return types.SimpleNamespace(path=pathlib.Path('/'+name),sections=[],
                dependencies=list(deps),info={'libraries':[{} for _ in deps]})
        system=item('libSystem');cpp=item('libc++',[system]);notify=item('notify',[system])
        unrelated=item('MLAssetIO',[cpp]);main=item('main',[notify,unrelated])
        loader=Loader.__new__(Loader)
        loader.bridge=types.SimpleNamespace(native_runtime=True,image_notifiers=[],objc_mapped=None,
            image_notifier_calls=lambda *a:[],objc=types.SimpleNamespace(take_load_calls=lambda i:[]))
        loader.images=[main,notify,system,unrelated,cpp];loader.cached_images={loader.SYSTEM:system}
        loader.delayed=set();loader.initializers_scheduled={system.path};loader.initialized=set()
        loader.load_notified=set();loader.pending_initializers={};loader.initializer_arguments=()
        loader.initializer_jobs=lambda i:[100+loader.images.index(i)]
        calls=loader.take_initializers_for(notify)
        self.assertEqual([c.label for c in calls if not c.claimed],['/notify initializer'])
        self.assertNotIn(cpp.path,loader.initializers_scheduled)
        self.assertNotIn(unrelated.path,loader.initializers_scheduled)
        later=loader.take_initializers()
        labels=[c.label for c in later if not c.claimed]
        self.assertLess(labels.index('/libc++ initializer'),labels.index('/MLAssetIO initializer'))

class Ordinals(unittest.TestCase):
    def test_only_the_top_of_the_range_is_special(self):
        from arm64_dyld import import_ordinal
        for value,expected in ((1,1),(127,127),(128,128),(200,200),(0xf0,0xf0),(0xfe,-2),(0xfd,-3),(0xff,-1)):
            self.assertEqual(import_ordinal(value,8),expected,value)
        for value,expected in ((300,300),(0x8000,0x8000),(0xfffe,-2),(0xfffd,-3)):
            self.assertEqual(import_ordinal(value,16),expected,value)
class Pages(unittest.TestCase):
    def test_a_page_comes_from_the_file_with_zeros_past_its_end(self):
        from arm64_dyld import original_page
        item=types.SimpleNamespace(data=b'0123456789abcdef',segments=[(0x1000,0x8000,8,6,3)])
        self.assertEqual(original_page(item,0,0,4),bytearray(b'89ab'))
        self.assertEqual(original_page(item,0,4,4),bytearray(b'cd\0\0'))
        self.assertEqual(original_page(item,0,6,2),bytearray(2))
class Listed(unittest.TestCase):
    """The image APIs are asked once per index, so the walk is kept; it must still see every change. Measured need: 30% of r72's startup."""
    def setUp(self):
        self.loader=Loader.__new__(Loader);self.main=self.make('main',[]);self.low=self.make('low',[])
        self.main.dependencies=[self.low];self.main.info['libraries']=[dict(path='low')]
        self.loader.main=self.main;self.loader.images=[self.main,self.low];self.loader.delayed=set()
    def make(self,name,dependencies):
        return types.SimpleNamespace(path=pathlib.Path('/'+name),sections=[],info=dict(libraries=[dict(path=d.path) for d in dependencies]),dependencies=list(dependencies))
    def test_the_walk_runs_once_for_a_loop_over_the_images(self):
        calls=[];walk=Loader.bottom_up
        self.loader.bottom_up=lambda:(calls.append(1),walk(self.loader))[1]
        for _ in range(5):self.assertEqual(self.loader.listed_images(),[self.main,self.low])
        self.assertEqual(len(calls),1)
    def test_a_new_image_is_seen(self):
        self.loader.listed_images();late=self.make('late',[self.low]);self.loader.images.append(late)
        self.assertEqual(self.loader.listed_images(),[self.main,self.low,late])
    def test_a_finished_dependency_is_seen(self):
        late=self.make('late',[]);self.loader.images.append(late);self.loader.listed_images()
        late.dependencies=[self.low];late.info['libraries']=[dict(path='low')]
        extra=self.make('extra',[]);self.low.dependencies=[extra];self.low.info['libraries']=[dict(path='extra')]
        self.assertIn(extra,self.loader.listed_images())
    def test_a_delayed_image_leaves_and_an_activated_one_returns(self):
        self.assertIn(self.low,self.loader.listed_images())
        self.loader.delayed.add(self.low.path);self.assertNotIn(self.low,self.loader.listed_images())
        self.loader.delayed.discard(self.low.path);self.assertIn(self.low,self.loader.listed_images())
    def test_a_swap_within_the_delayed_set_is_seen(self):
        late=self.make('late',[]);self.loader.images.append(late);self.loader.delayed.add(late.path)
        self.assertEqual(self.loader.listed_images(),[self.main,self.low])
        self.loader.delayed.clear();self.loader.delayed.add(self.low.path);self.loader.delayed_changes=1
        self.assertEqual(self.loader.listed_images(),[self.main,late])
    def test_address_lookup_retains_first_image_and_sees_new_mappings(self):
        self.main.slide = 0x1000
        self.main.segments = [(0x2000, 0x100, 0, 0, 1)]
        self.assertIs(self.loader.image_containing(0x3000), self.main)
        self.assertIsNone(self.loader.image_containing(0x3100))
        late = types.SimpleNamespace(slide=0, segments=[(0x3000, 0x200, 0, 0, 1)])
        self.loader.images.append(late)
        self.assertIs(self.loader.image_containing(0x3000), self.main)
        self.assertIs(self.loader.image_containing(0x3100), late)

class Chain(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name).resolve()
        (self.root/'other/Lib.framework').mkdir(parents=True);self.target=self.root/'other/Lib.framework/Lib';self.target.write_bytes(b'x')
        (self.root/'main').mkdir();(self.root/'near').mkdir();(self.root/'far').mkdir()
        self.loader=Loader.__new__(Loader)
        self.loader.main=image(self.root/'main/App',['@executable_path/nothing']);self.loader.roots=[];self.loader.allowed_roots=(self.root,)
        self.near=image(self.root/'near/Near',['@loader_path/nothing'])
        self.far=image(self.root/'far/Far',['@loader_path/../other'])
    def test_an_rpath_up_the_chain_is_found(self):
        self.loader.load_chain=[self.far,self.near]
        self.assertEqual(self.loader.resolve('@rpath/Lib.framework/Lib',self.near),self.target)
    def test_off_the_chain_it_is_not_found(self):
        self.loader.load_chain=[self.near]
        self.assertIsNone(self.loader.resolve('@rpath/Lib.framework/Lib',self.near))
    def test_a_load_stopped_partway_is_finished_on_retry_and_a_finished_one_is_left_alone(self):
        calls=[]
        self.loader.load_each_dependency=lambda item:(calls.append(item),item.dependencies.append('done'))
        partial=image(self.root/'near/Partial',libraries=['@rpath/A','@rpath/B']);partial.dependencies=['a']
        self.loader.finish_incomplete(partial)
        self.assertEqual((calls,partial.dependencies),([partial],['done']))
        calls.clear();whole=image(self.root/'near/Whole',libraries=['@rpath/A']);whole.dependencies=['a']
        self.loader.finish_incomplete(whole);self.assertEqual(calls,[])
    def test_an_image_on_the_chain_is_a_cycle_and_not_reloaded(self):
        calls=[];self.loader.load_each_dependency=calls.append
        partial=image(self.root/'near/Partial',libraries=['@rpath/A']);self.loader.load_chain=[partial]
        self.loader.finish_incomplete(partial);self.assertEqual(calls,[])
    def test_already_loaded_rpath_dylib_matches_by_install_name_before_disk(self):
        loaded_path=(self.root/'far/SWBProjectModel.framework/SWBProjectModel').resolve()
        loaded_path.parent.mkdir(parents=True);loaded_path.write_bytes(b'x')
        dup_path=(self.root/'other/SWBProjectModel.framework/SWBProjectModel').resolve()
        dup_path.parent.mkdir(parents=True);dup_path.write_bytes(b'y')
        loaded=image(loaded_path);loaded.info['install_name']='@rpath/SWBProjectModel.framework/SWBProjectModel'
        self.loader.images=[self.loader.main,loaded];self.loader.cache={loaded_path:loaded}
        self.loader.load_chain=[self.near]
        self.assertEqual(self.loader.resolve('@rpath/SWBProjectModel.framework/SWBProjectModel',self.near),loaded_path)
        self.loader.load_chain=[self.far]
        self.assertEqual(self.loader.resolve('@rpath/SWBProjectModel.framework/SWBProjectModel',self.far),loaded_path)
if __name__=='__main__':unittest.main(verbosity=2)
