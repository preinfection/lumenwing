"""Native lsd startup regression; macOS service fixtures, never an iOS boot.

Opt in with LUMENWING_LSD_STARTUP_TEST=1 and select the native backend through
LIBUNICORN_PATH. The test runs `simctl list devices`, rejects device launchers,
and stops when the real lsd image reaches LC_MAIN after its initializers.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path('/root/macrun-tools')
SIMCTL = TOOLS / 'xcode-system-resources-27.2/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/Resources/bin/simctl'
LSD = TOOLS / 'os-files-27.2/usr/libexec/lsd'


def worker():
    import importlib.util
    import signal
    import struct
    import time

    os.environ.update(LUMENWING_WARM_FRAMEWORKS='0', LUMENWING_SIM_PROCESSES='1',
        LUMENWING_CODESIGN='1', LUMENWING_FILE_EXTENSIONS='1',
        LUMENWING_DISKARBITRATION='1', LUMENWING_START_SLOTS='4',
        LUMENWING_RESERVED_BOOT_SLOT='1', LUMENWING_BATCH_TASK_LINK_POLL='1',
        LUMENWING_CACHED_TASK_LINK_SWEEP='1')
    sys.path[:0] = [str(ROOT/'wsl'), str(TOOLS/'arm64-deps')]
    spec = importlib.util.spec_from_file_location('lsd_test_runtime', ROOT/'wsl/arm64-experiment.py')
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    from arm64_dyld import Image
    from arm64_process import ProcessSupport, run_exec_chain
    from unicorn import UC_HOOK_CODE

    image = Image(LSD, 0, True)
    ncmds = struct.unpack_from('<I', image.data, 16)[0]
    cursor = 32
    entryoff = None
    for _ in range(ncmds):
        command, size = struct.unpack_from('<II', image.data, cursor)
        if command == 0x80000028:
            entryoff = struct.unpack_from('<Q', image.data, cursor+8)[0]
        cursor += size
    assert entryoff is not None
    entry = next(vm+entryoff-off for vm, span, off, length, prot in image.segments
                 if prot&4 and off <= entryoff < off+length)
    image.close()

    class TestBoundary(ValueError):
        pass

    with tempfile.TemporaryDirectory(prefix='lsd-native-regression-') as folder:
        directory = Path(folder)
        live = directory/'live'
        marker = directory/'main-reached.json'
        os.environ.update(LUMENWING_WRITABLE_ROOT=str(directory/'home'),
            LUMENWING_LIVE_DIR=str(live), LUMENWING_CHILD_WATCH=str(live),
            LUMENWING_PROC_REGISTRY=str(directory/'procs'),
            LUMENWING_RUNTIME_DAEMONS='/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot',
            LUMENWING_LAUNCH_SERVICES=','.join(('com.apple.lsd.mapdb', 'com.apple.lsd.modifydb',
                'com.apple.CoreSimulator.CoreSimulatorService', 'com.apple.CoreSimulator.simdiskimaged',
                'com.apple.CoreSimulator.SimulatorTrampoline', 'com.apple.CoreSimulator.SimLaunchHost-arm64',
                'com.apple.trustd', 'com.apple.tccd.system')))
        original_cpu = runtime.Uc
        original_spawn = ProcessSupport.spawn_child
        launched = []

        def cpu(*args, **kwargs):
            machine = original_cpu(*args, **kwargs)
            # run_image supplies the actual executable path at CPU creation.
            if Path(sys._getframe(1).f_locals['path']) == LSD:
                def main_reached(*_):
                    marker.write_text(json.dumps(dict(pid=os.getpid(), entry=hex(entry))))
                    raise TestBoundary('Test stopped at the real lsd entry point')
                machine.hook_add(UC_HOOK_CODE, main_reached, begin=entry, end=entry)
            return machine

        def spawn(self, flags, request, event):
            if any(name in request.host_path for name in ('launchd_sim', 'simulator-trampoline')):
                raise AssertionError('An iOS device boot is forbidden in this test')
            launched.append(request.host_path)
            return original_spawn(self, flags, request, event)

        runtime.Uc = cpu
        ProcessSupport.spawn_child = spawn
        started = time.monotonic()
        deadline = started+85
        failure = None

        def observe(*_):
            nonlocal failure
            if marker.exists():
                raise TestBoundary('Real lsd initialization completed')
            for report in live.rglob('child-report.json'):
                try:
                    saved = json.loads(report.read_text())
                except (OSError, ValueError):
                    continue
                if saved.get('error'):
                    failure = dict(error=saved['error'], pc=saved.get('pc'))
                    raise TestBoundary('Native service failed')
            if time.monotonic() >= deadline:
                raise TestBoundary('Native service startup exceeded the test deadline')
            signal.alarm(1)

        original_poll = ProcessSupport.poll_children
        def poll(self):
            nonlocal failure
            result = original_poll(self)
            if marker.exists():
                raise TestBoundary('Real lsd initialization completed')
            for child in self.children.values():
                try:
                    saved = json.loads(child.get('data') or b'{}')
                except ValueError:
                    continue
                if saved.get('error'):
                    failure = dict(error=saved['error'], pc=saved.get('pc'))
                    raise TestBoundary('Native service failed')
            return result
        ProcessSupport.poll_children = poll

        process = ProcessSupport(spawn_children=True)
        signal.signal(signal.SIGALRM, observe)
        signal.alarm(1)
        try:
            run_exec_chain(runtime.run_image, SIMCTL, process=process,
                arguments=['list', 'devices', '--json'],
                environment={'DEVELOPER_DIR':'/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer'},
                library_root=[TOOLS/'first-launch-27.2-slim', TOOLS/'xcode-system-resources-27.2',
                              TOOLS/'mobiledevice-27.2/root', TOOLS/'os-files-27.2'],
                host_bridge=True, shared_cache=str(TOOLS/'runtime-assets/dyld-cache/dyld_shared_cache_arm64e'),
                unsigned_pac=True, native_runtime=True, memory_mb=4096,
                instructions=10**12, timeout_us=75_000_000)
        except (TestBoundary, runtime.ExecutionBlocked):
            pass
        finally:
            signal.alarm(0)
        cleanup = getattr(process, 'host_child_cleanup', {})
        output = dict(reached_lsd_main=marker.exists(), failure=failure,
            entry=hex(entry), seconds=time.monotonic()-started, full_boots=0,
            children_retired='remaining' in cleanup and not cleanup['remaining'] and not cleanup.get('refused'),
            launched_images=launched)
        print(json.dumps(output), flush=True)
        return 0 if output['reached_lsd_main'] and output['children_retired'] and failure is None else 1


@unittest.skipUnless(os.environ.get('LUMENWING_LSD_STARTUP_TEST') == '1' and LSD.is_file() and SIMCTL.is_file(),
                     'requires explicitly enabled native macOS service assets')
class NativeLsdStartup(unittest.TestCase):
    def test_lsd_initializers_after_real_core_simulator_service_forks(self):
        import signal
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=100)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                stdout, stderr = process.communicate()
            self.fail('Native startup test timed out; owned process group retired. '+stdout+stderr)
        self.assertEqual(process.returncode, 0, stdout+stderr)
        result = json.loads(stdout.strip().splitlines()[-1])
        self.assertTrue(result['reached_lsd_main'])
        self.assertTrue(result['children_retired'])
        self.assertIsNone(result['failure'])
        self.assertEqual(result['full_boots'], 0)
        self.assertIn(str(LSD), result['launched_images'])


if __name__ == '__main__':
    if '--worker' in sys.argv:
        raise SystemExit(worker())
    unittest.main()
