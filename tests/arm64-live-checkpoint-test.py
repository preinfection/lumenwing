"""A live run's checkpoint: a real guest under real libSystem is forked at a stop, the runner dies later, and the frozen copy carries on with its own memory."""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))


def run_guest(folder):
    """The run under test, in its own process so the test can kill it as a crash would."""
    spec = importlib.util.spec_from_file_location('native_checkpoint', ROOT / 'tests/arm64-native-runtime-test.py')
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    import arm64_live
    from unicorn.arm64_const import UC_ARM64_REG_X0
    start = arm64_live.LiveSession.__init__

    def recording(session, *args, **kwargs):
        start(session, *args, **kwargs)
        kernel = session.kernel
        real = kernel.bsd_trap  # On the instance: a live reload re-runs the kernel's modules, and instance attributes survive it.
        kernel.BSD_SYSCALLS = kernel.BSD_SYSCALLS | {55}

        def trap(number, pc):
            if number != 55:
                return real(number, pc)
            if kernel.machine.reg_read(UC_ARM64_REG_X0) == 1:   # The first call: the stop the run pauses at, until it is fixed.
                if not os.path.exists(os.path.join(folder, 'fixed')):
                    raise ValueError('Unsupported Darwin syscall 55')
            else:                                               # The second call: the first runner stays here until it is killed.
                open(os.path.join(folder, f'reached-{os.getpid()}'), 'w').close()
                if not os.path.exists(os.path.join(folder, 'restored.json')):
                    time.sleep(1000)
            kernel.bsd_finish(pc, 7, False)
        kernel.bsd_trap = trap
    arm64_live.LiveSession.__init__ = recording
    result = native.NativeRuntimeTests().guest(native.RAW + r'''
static volatile long value=41;
int main(void){
    int failed=0;
    if(sys(55,1,0,0,0,0,0,&failed)!=7||failed)return 90;
    value+=1;                                   /* Shared memory would make this 43 in the copy. */
    if(sys(55,2,0,0,0,0,0,&failed)!=7||failed)return 91;
    return value==42?42:92;
}''')
    with open(os.path.join(folder, 'result.json'), 'w') as stream:
        json.dump(dict(exitCode=result['exitCode'], pid=os.getpid(), reloads=[r['error'][:60] for r in result['liveReloads']]), stream)


class LiveCheckpoint(unittest.TestCase):
    def wait_for(self, path, seconds=40):
        for _ in range(seconds * 10):
            if os.path.exists(path):
                return
            time.sleep(0.1)
        folder = os.path.dirname(path)
        self.fail(f'{path} never appeared; files {sorted(os.listdir(folder))}; log: ' + open(os.path.join(folder, 'log'), errors='replace').read()[-1200:] + ' stop: ' + open(os.path.join(folder, 'stop.json'), errors='replace').read()[:500])

    def test_the_copy_carries_on_with_its_own_memory_after_the_runner_dies(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = dict(os.environ, LUMENWING_LIVE_DIR=folder, LUMENWING_CHECKPOINT='1', LUMENWING_CHECKPOINT_WALL='120')
            with open(os.path.join(folder, 'log'), 'wb') as log:
                process = subprocess.Popen([sys.executable, '-W', 'ignore', __file__, '--guest', folder], env=environment, stdout=log, stderr=subprocess.STDOUT)
            copy = None
            try:
                self.wait_for(os.path.join(folder, 'stop.json'))
                self.wait_for(os.path.join(folder, 'checkpoint.json'))
                time.sleep(0.3)
                checkpoint = json.load(open(os.path.join(folder, 'checkpoint.json')))
                copy = checkpoint['pid']
                self.assertEqual(checkpoint['runner'], process.pid)
                self.assertNotEqual(copy, process.pid)
                open(os.path.join(folder, 'fixed'), 'w').close()
                open(os.path.join(folder, 'go'), 'w').close()
                self.wait_for(os.path.join(folder, f'reached-{process.pid}'))    # The runner moved on past the checkpoint.
                process.kill()                                                     # The crash.
                process.wait()
                self.assertFalse(os.path.exists(os.path.join(folder, 'result.json')))
                open(os.path.join(folder, 'restore'), 'w').close()
                self.wait_for(os.path.join(folder, 'restored.json'))
                open(os.path.join(folder, 'go'), 'w').close()
                self.wait_for(os.path.join(folder, 'result.json'))
                result = json.load(open(os.path.join(folder, 'result.json')))
                self.assertEqual(result['exitCode'], 42, open(os.path.join(folder, 'log'), errors='replace').read()[-800:])
                self.assertEqual(result['pid'], copy)
                self.assertTrue(any('Restored from a checkpoint' in reload for reload in result['reloads']))   # The trace says so.
            finally:
                for pid in (process.pid, copy):
                    if pid:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError:
                            pass

    def test_a_long_run_with_no_stops_still_saves_a_copy_and_the_copy_lists_itself(self):
        import arm64_live
        with tempfile.TemporaryDirectory() as folder:
            os.environ['LUMENWING_CHECKPOINT'] = '1'
            os.environ['LUMENWING_CHECKPOINT_EVERY'] = '0'
            copy = None
            try:
                session = arm64_live.LiveSession(folder, dict, {})
                self.assertEqual(session.run(lambda: 42), 42)                                  # No stop happened.
                checkpoint = json.load(open(os.path.join(folder, 'checkpoint.json')))
                copy = checkpoint['pid']
                self.assertEqual(checkpoint['runner'], os.getpid())
                for _ in range(50):
                    if os.path.exists(f'/tmp/macrun-checkpoint-keep/{copy}'):
                        break
                    time.sleep(0.1)
                self.assertTrue(os.path.exists(f'/tmp/macrun-checkpoint-keep/{copy}'))         # So a memory guard leaves it.
                os.environ['LUMENWING_CHECKPOINT_EVERY'] = '3600'
                self.assertEqual(session.run(lambda: 43), 43)                                  # Not yet due: the same copy stays.
                self.assertEqual(json.load(open(os.path.join(folder, 'checkpoint.json')))['pid'], copy)
            finally:
                os.environ.pop('LUMENWING_CHECKPOINT', None)
                os.environ.pop('LUMENWING_CHECKPOINT_EVERY', None)
                if copy:
                    try:
                        os.kill(copy, signal.SIGKILL)
                        os.waitpid(copy, 0)
                    except OSError:
                        pass
                    try:
                        os.remove(f'/tmp/macrun-checkpoint-keep/{copy}')
                    except OSError:
                        pass

    def test_without_the_setting_there_is_no_copy(self):
        import arm64_live
        with tempfile.TemporaryDirectory() as folder:
            environment = os.environ.pop('LUMENWING_CHECKPOINT', None)
            try:
                session = arm64_live.LiveSession(folder, dict, {})
                session.checkpoint()
                self.assertFalse(os.path.exists(os.path.join(folder, 'checkpoint.json')))
            finally:
                if environment:
                    os.environ['LUMENWING_CHECKPOINT'] = environment


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--guest':
        run_guest(sys.argv[2])
    else:
        unittest.main(verbosity=2)
