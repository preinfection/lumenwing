"""Real inotify interrupts an idle wait; scheduler timer deadlines remain real."""
import os,sys,tempfile,threading,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_window_input_fast import InotifyInputWatcher,wait_for_input

@unittest.skipUnless(sys.platform.startswith('linux'),'Linux guest input watch')
class Checks(unittest.TestCase):
    def test_atomic_input_interrupts_a_long_idle_wait(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)/'input';folder.mkdir();watcher=InotifyInputWatcher(folder)
            kernel=SimpleNamespace(_input_watcher_binding=(None,None,watcher))
            watcher.drain(force_sync=True)
            def write():
                time.sleep(.02);path=folder/'one.tmp';path.write_text('{}');os.replace(path,folder/'one.json')
            worker=threading.Thread(target=write);worker.start();started=time.monotonic()
            try:
                wait_for_input(kernel,1)
                self.assertLess(time.monotonic()-started,.25)
                worker.join();watcher.drain(force_sync=False)
                self.assertTrue(watcher.take_input_paths())
            finally:worker.join();watcher.close()

    def test_earliest_deadline_is_not_synthesized_by_an_unrelated_notification(self):
        import arm64_ipc
        deadline=time.monotonic_ns()+500_000_000
        timer=SimpleNamespace(next_deadline=lambda:deadline,expire=lambda:self.fail('timer expired early'))
        kernel=SimpleNamespace(threads={},timers=timer,idle_budget_end=None)
        calls=[]
        with patch.dict(os.environ,LUMENWING_INPUT_DIR='/owned/input'), \
             patch('arm64_window_input.poll_input',return_value=0), \
             patch('arm64_window_input_fast.wait_for_input',side_effect=lambda k,s:calls.append(s)):
            arm64_ipc.IPCKernel.expire_earliest_deadline(kernel)
        self.assertEqual(calls,[.1])

if __name__=='__main__':unittest.main(verbosity=2)
