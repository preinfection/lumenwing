"""XNU knote_process's ONESHOT/DISPATCH2 end-of-life protocol."""
import pathlib,sys,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_kqueue import *

class DeferredDelete(unittest.TestCase):
    def queue(self,flags=EV_ONESHOT|EV_DISPATCH2):
        kernel=types.SimpleNamespace(_ready=lambda name:name,_port=lambda name:None,record=lambda row:None,
            workloop_wakeup=lambda queue:None,kevent_wakeup=lambda queue:None)
        queue=KQueue(kernel,123);change=[71,EVFILT_MACHPORT,EV_ADD|flags,0,991,0,0,0,0,0,0,0]
        kn=Knote(change);kn.active=True;queue.knotes[queue.key(71,EVFILT_MACHPORT,flags,991)]=kn
        return queue,kn
    def change(self,flags):return [71,EVFILT_MACHPORT,flags|EV_UDATA_SPECIFIC,0,991,0,0,0,0,0,0,0]
    def test_oneshot_dispatch2_survives_until_explicit_enabled_delete(self):
        queue,kn=self.queue();self.assertIsNotNone(queue.machport_event(kn))
        self.assertTrue(kn.disabled);self.assertTrue(kn.deferdelete);self.assertEqual(len(queue.knotes),1)
        queue.kernel._ready=lambda name:self.fail('a deleted event must not touch its old port')
        change=self.change(EV_DELETE|EV_ENABLE);queue.register(change)
        self.assertFalse(change[2]&EV_ERROR);self.assertEqual(len(queue.knotes),0)
    def test_reenable_emits_one_final_delete_without_receiving_again(self):
        queue,kn=self.queue();queue.machport_event(kn)
        queue.kernel._ready=lambda name:self.fail('a deferred delete must not receive another message')
        change=self.change(EV_ENABLE);queue.register(change);self.assertFalse(change[2]&EV_ERROR)
        events=queue.workloop_events();self.assertEqual(len(events),1)
        row=KEVENT_QOS.unpack(events[0]);self.assertEqual((row[0],row[1],row[2],row[4]),(71,EVFILT_MACHPORT,EV_DISPATCH2|EV_ONESHOT|EV_DELETE,991))
        self.assertEqual(queue.workloop_events(),[]);self.assertEqual(len(queue.knotes),0)
    def test_disabled_dispatch_delete_defers_but_missing_plain_delete_still_errors(self):
        queue,kn=self.queue(EV_DISPATCH2);queue.machport_event(kn)
        change=self.change(EV_DELETE);queue.register(change)
        self.assertTrue(change[2]&EV_ERROR);self.assertEqual(change[7],EINPROGRESS);self.assertTrue(kn.deferdelete)
        queue.register(self.change(EV_ENABLE));self.assertEqual(len(queue.workloop_events()),1)
        missing=self.change(EV_DELETE);queue.register(missing)
        self.assertTrue(missing[2]&EV_ERROR);self.assertEqual(missing[7],ENOENT)
    def test_plain_oneshot_drops_immediately(self):
        queue,kn=self.queue(EV_ONESHOT);queue.machport_event(kn);self.assertEqual(len(queue.knotes),0)

if __name__=='__main__':unittest.main(verbosity=2)
