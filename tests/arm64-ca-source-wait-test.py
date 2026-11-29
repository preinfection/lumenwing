import os,sys,tempfile,threading,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ca_source_wait import SourceWait

class Checks(unittest.TestCase):
    def test_atomic_publication_wakes_and_ready_feed_never_sleeps(self):
        with tempfile.TemporaryDirectory() as folder:
            waiter=SourceWait(folder);path=Path(folder)/'commit.json'
            try:
                if waiter.fd is None:self.skipTest('Linux inotify not available')
                def publish():
                    time.sleep(.015);temporary=Path(folder)/'commit.tmp';temporary.write_bytes(b'complete');temporary.replace(path)
                writer=threading.Thread(target=publish);writer.start()
                deadline=time.monotonic()+1
                while not path.exists() and time.monotonic()<deadline:waiter.wait(.2,path.exists)
                writer.join();self.assertEqual(path.read_bytes(),b'complete')
                self.assertGreater(waiter.events,0)
                before=time.monotonic();waiter.wait(.2,lambda:True)
                self.assertLess(time.monotonic()-before,.1)
            finally:fd=waiter.fd;waiter.close()
            with self.assertRaises(OSError):os.fstat(fd)
    def test_events_do_not_claim_an_incomplete_commit_is_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            waiter=SourceWait(folder)
            try:
                (Path(folder)/'partial.bin').write_bytes(b'part')
                observations=[]
                waiter.wait(0,lambda:observations.append(False) or False)
                self.assertEqual(observations,[False])
            finally:waiter.close()

if __name__=='__main__':unittest.main()
