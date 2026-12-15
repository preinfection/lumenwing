"""Creator release must preserve live workloop users, as KQ_WORKLOOP_DESTROY does."""
import struct,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_kqueue import KQueue,Knote,KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST,EVFILT_USER
from arm64_threads import ThreadedMachVM

class Lifetime(unittest.TestCase):
    def setUp(self):
        self.result=[];self.events=[]
        self.kernel=SimpleNamespace(read=lambda a,n:struct.pack('<IIQ5I',36,0,0x4180,0,0,0,0,0),
            bsd_return=lambda pc,event,value,error:self.result.append((value,error)))
        self.kernel.kqueue=KQueue(self.kernel)
    def call(self,command):
        ThreadedMachVM.kqueue_workloop_ctl(self.kernel,(command,0,0x1000,36),0,{})
        return self.result.pop()
    def create(self):
        self.assertEqual(self.call(1),(0,0));return self.kernel.kqueue.workloops[0x4180]
    def test_busy_knote_survives_release_then_final_delete_reaps_it(self):
        queue=self.create();kn=Knote((7,EVFILT_USER,1,0,0,0,0,0,0,0,0,0));queue.knotes[(7,EVFILT_USER)]=kn
        self.assertEqual(self.call(2),(0,0))
        self.assertIs(self.kernel.kqueue.workloops[0x4180],queue)
        self.assertIs(queue.knotes[(7,EVFILT_USER)],kn)
        self.assertEqual(self.call(2),(0,22))
        del queue.knotes[(7,EVFILT_USER)]
        self.assertNotIn(0x4180,self.kernel.kqueue.workloops)
        self.assertEqual(self.call(2),(0,2))
        self.assertEqual(self.kernel.kqueue.workloop(0x4180,KEVENT_FLAG_DYNAMIC_KQ_MUST_EXIST),(2,None))
        self.assertEqual(self.call(1),(0,0))
    def test_pending_servicer_and_owner_retain_a_released_queue(self):
        for field,value in [('request_pending',True),('servicer',object()),('owner',object())]:
            with self.subTest(field=field):
                queue=self.create();setattr(queue,field,value)
                self.assertEqual(self.call(2),(0,0));self.assertFalse(queue.reap_released_workloop())
                setattr(queue,field,False if field=='request_pending' else None)
                self.assertTrue(queue.reap_released_workloop())
    def test_an_implicit_workloop_has_no_creator_retain_to_release(self):
        _,queue=self.kernel.kqueue.workloop(0x4180,0)
        self.assertEqual(self.call(2),(0,22));self.assertIs(self.kernel.kqueue.workloops[0x4180],queue)
    def test_idle_explicit_release_reaps_immediately(self):
        self.create();self.assertEqual(self.call(2),(0,0));self.assertEqual(self.call(2),(0,2))

if __name__=='__main__':unittest.main()
