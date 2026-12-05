"""A real child can use bootstrap after its launcher guest has returned."""
import importlib.util,os,pathlib,signal,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('spawn_fixture',ROOT/'tests/arm64-spawn-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture);base=fixture.base
base.SYMBOLS+=['_usleep']

class Lifetime(unittest.TestCase):
    def test_post_exit_replaces_only_the_cli_boot_timer(self):
        support=base.ProcessSupport(spawn_children=True)
        timers=[]
        def stop_polling():
            timers.append(signal.getitimer(signal.ITIMER_REAL))
            support.world.links.clear()
        support.world=SimpleNamespace(links=[object()],poll=stop_polling)
        previous=signal.setitimer(signal.ITIMER_REAL,2)
        try:
            with patch.dict(os.environ,{'LUMENWING_LIVE_DIR':''}):
                support.serve_after_exit(20,{'exitCode':0},replace_boot_timer=True)
            self.assertGreater(timers[0][0],20)
            self.assertEqual(timers[0][1],0)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL),(0,0))
        finally:
            signal.setitimer(signal.ITIMER_REAL,*previous)

    def test_bootstrap_stays_live_after_successful_launcher_exit(self):
        with tempfile.TemporaryDirectory() as temporary,patch.dict(os.environ,{'LUMENWING_KEEP_SERVICES_SECONDS':'20'}):
            root=pathlib.Path(temporary)/'Test.app/Contents/MacOS';root.mkdir(parents=True)
            child=base.compile_guest(root,'Child',r'''
int main(){
 ((int(*)(unsigned))N_usleep)(100000);
 unsigned p=port_with_send(),found=0;if(!p)return 71;
 if(REGISTER(BOOT,"test.after-launcher-exit",p))return 72;
 if(LOOKUP(BOOT,"test.after-launcher-exit",&found)||!found)return 73;
 return 23;
}''')
            parent=base.compile_guest(root,'Parent',r'''
int main(){int pid=-1;char*argv[]={"child",0},*env[]={0};
 if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 81;
 return 0;
}'''.replace('CHILD',str(child)))
            result=base.run(parent,root,base.ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],0,result.get('error'))
            self.assertTrue(result['serviceHost']['guestExited'])
            self.assertEqual([c['waitStatus'] for c in result['serviceHost']['children']],[23<<8])

if __name__=='__main__':unittest.main(verbosity=2)
