"""A failed optional load must report dlerror without publishing partial images."""
from pathlib import Path
from types import SimpleNamespace as N
import importlib.util,subprocess,sys,tempfile,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_dyld import Loader


class DependencyPreflight(unittest.TestCase):
    def setUp(self):
        self.main=self.image('/main');system=self.image(Loader.SYSTEM)
        self.loader=Loader.__new__(Loader);l=self.loader
        self.proxies={};self.files={};self.catalog={};self.mapped=[]
        l.main=self.main;l.images=[self.main,system];l.cached_images={Loader.SYSTEM:system}
        l.initialized={system.path};l.fixed={system.path};l.cache={};l.delayed=set()
        l.shared_cache=N(images=self.catalog,active_images=set(),canonical=lambda n:n,image=self.catalog.get)
        l.bridge=N(library=self.proxies.get,recent=[{}]);l.allow_arm64e=True
        l.translation_cache=None;l.image_pager=N(register=self.mapped.append)
        l.resolve=lambda name,owner:Path(name) if name in self.files else None
        l.check_registration=lambda image:None;l.partition_delay_loads=lambda *args:None
        l.fix_new_images=lambda:l.fixed.update(x.path for x in l.images)
        l.handles={};l.hidden_from_flat=[];l.failed_opens=[];l.last_error=None;l.unavailable_weak_libraries=[]
        self.parsing=patch('arm64_dyld.Image',side_effect=lambda path,*args:self.files[str(path)])
        self.parsing.start();self.addCleanup(self.parsing.stop)
    @staticmethod
    def image(path,*dependencies):
        return N(path=Path(path),sections=[],dependencies=[],info={'libraries':[
            dict(path=(d[0] if isinstance(d,tuple) else d),weak=(d[1] if isinstance(d,tuple) else False)) for d in dependencies]})
    def add(self,path,*dependencies):
        image=self.image(path,*dependencies);self.files[path]=image;return image
    def test_missing_direct_dependency_is_a_clean_failed_open(self):
        self.add('/parent','/missing');before=list(self.loader.images)
        self.assertEqual(self.loader.open_native('/parent',0,1),(0,None))
        self.assertIn('/missing',self.loader.last_error);self.assertIn('/parent',self.loader.last_error)
        self.assertEqual(self.loader.images,before);self.assertEqual(self.loader.cache,{})
        self.assertEqual(self.mapped,[]);self.assertEqual(self.loader.handles,{})
        self.assertEqual(self.loader.__dict__.get('load_chain',[]),[])
    def test_transitive_missing_dependency_and_retry_do_not_leak_images(self):
        self.add('/parent','/child');self.add('/child','/missing')
        self.assertEqual(self.loader.open_native('/parent',0,1),(0,None))
        self.assertEqual(self.mapped,[])
        self.add('/missing')
        handle,image=self.loader.open_native('/parent',0,1)
        self.assertTrue(handle);self.assertIs(image,self.files['/parent'])
        self.assertEqual(len(self.mapped),3)
        self.assertEqual(self.loader.__dict__.get('load_chain',[]),[])
    def test_weak_absence_is_allowed_but_its_present_parents_required_child_is_not(self):
        self.add('/parent',('/weak',True))
        self.assertTrue(self.loader.open_native('/parent',0,1)[0])
        self.assertEqual(self.files['/parent'].dependencies,[None])
        self.add('/other',('/weak',True));self.add('/weak','/missing')
        before=list(self.loader.images)
        self.assertEqual(self.loader.open_native('/other',0,1),(0,None))
        self.assertEqual(self.loader.images,before)
    def test_cycles_keep_the_real_load_chain_and_proxy_precedence(self):
        self.add('/a','/b','/proxy');self.add('/b','/a')
        proxy=self.image('/proxy-implementation');self.proxies['/proxy']=proxy
        self.assertTrue(self.loader.open_native('/a',0,1)[0])
        self.assertIs(self.files['/a'].dependencies[1],proxy)
        self.assertEqual(self.loader.__dict__.get('load_chain',[]),[])
    def test_missing_required_descendant_of_an_unloaded_cached_image_also_fails(self):
        cached=self.image('/cached','/missing');self.catalog['/cached']=cached
        self.add('/parent','/cached')
        self.assertEqual(self.loader.open_native('/parent',0,1),(0,None))
        self.assertEqual(self.loader.shared_cache.active_images,set())
        self.assertNotIn('/cached',self.loader.cached_images)
        self.assertEqual(self.mapped,[])
    def test_noload_does_not_preflight_and_unsupported_operations_are_not_hidden(self):
        self.add('/parent','/missing')
        self.assertEqual(self.loader.open_native('/parent',0,0x11),(0,None))
        self.assertIn('not already loaded',self.loader.last_error)
        self.add('/valid')
        def unsupported(image):raise ValueError('Unimplemented runtime feature')
        self.loader.check_registration=unsupported
        with self.assertRaisesRegex(ValueError,'Unimplemented runtime feature'):
            self.loader.open_native('/valid',0,1)


CACHE=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
@unittest.skipUnless(CACHE.exists(),'Apple shared cache not provisioned')
class NativeFailure(unittest.TestCase):
    def test_missing_required_child_returns_null_and_an_unrelated_library_still_initializes(self):
        from dyld_cache import Cache
        with Cache(CACHE) as cache:
            defines=''.join(f'#define N{name} {cache.lookup(Loader.SYSTEM,name):#x}ULL\n' for name in ('_dlopen','_dlsym','_dlerror'))
        base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-stack-protector']
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            def library(name,text,needs=()):
                source=root/(name+'.c');source.write_text(text);binary=root/(name+'.dylib')
                subprocess.run([*base,'-dynamiclib','-Wl,-install_name,/'+name+'.dylib',
                    *(f'-Wl,-needed_library,{p}' for p in needs),str(source),'-o',str(binary)],check=True,capture_output=True)
                return binary
            missing=library('missing','int dependency_value(void){return 1;}')
            parent=library('parent','int parent_value(void){return 1;}',[missing])
            library('good','static int count; __attribute__((constructor)) static void init(void){count++;} int good_value(void){return count+42;}')
            missing.unlink() # This test fixture deliberately omits a required runtime dependency.
            main=root/'main.c';main.write_text(defines+r'''
static int has(const char*s,const char*t){for(;*s;s++){const char*a=s,*b=t;while(*b&&*a==*b){a++;b++;}if(!*b)return 1;}return 0;}
int main(void){
 void*(*open_)(const char*,int)=(void*)N_dlopen;void*(*sym)(void*,const char*)=(void*)N_dlsym;char*(*error)(void)=(void*)N_dlerror;
 for(int i=0;i<2;i++){if(open_("/parent.dylib",1))return 90;char*e=error();if(!e||!has(e,"/missing.dylib")||!has(e,"/parent.dylib")||error())return 91;}
 if(sym((void*)-2,"parent_value"))return 92;error();
 void*h=open_("/good.dylib",1);if(!h)return 93;int(*value)(void)=sym(h,"good_value");
 if(!value||value()!=43||open_("/good.dylib",0x11)!=h||open_("/good.dylib",1)!=h||value()!=43)return 94;
 return 42;
}
''')
            subprocess.run([*base,'-Wl,-e,_main',str(main),'-o',str(root/'main')],check=True,capture_output=True)
            spec=importlib.util.spec_from_file_location('dlopen_native_fixture',ROOT/'wsl/arm64-experiment.py')
            runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
            result=runtime.run_image(root/'main',library_root=root,host_bridge=True,shared_cache=str(CACHE),unsigned_pac=True,
                native_runtime=True,instructions=10**9,timeout_us=60000000,memory_mb=2048)
            self.assertEqual(result['exitCode'],42)
            self.assertFalse(any(path.endswith('/parent.dylib') for path in result['libraries']))
            self.assertEqual([entry['path'] for entry in result['failedDlopens']],['/parent.dylib','/parent.dylib'])


if __name__=='__main__':unittest.main(verbosity=2)
