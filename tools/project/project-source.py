"""Real Xcode 27.2, source process only, for driving the UI past the agreement window towards a new project.
Captures every window context (no lean/context filter). Writes <run>/ready.json once the agreement window is up, then
stays alive for LUMENWING_PROJECT_WALL seconds; clicks go in through dyn/click.py (the input folder, never the user's mouse).
Prints the run folder first."""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
repo = Path('/mnt/c/Users/ekfb2/projects/macrun'); tools = Path('/root/macrun-tools')
run = Path(tempfile.mkdtemp(prefix='macrun-xcode-project-', dir='/root/macrun-prof'))
wall = int(os.environ.get('LUMENWING_PROJECT_WALL', '3600'))
print(run, flush=True)
for name in ('input', 'live'): (run / name).mkdir()
if os.environ.get('LUMENWING_PROJECT_WATCH') == '1': (run / 'watch-on').touch()  # guest os_log/XPC/exception watch from the first instruction
env = dict(os.environ)
for key in ('LUMENWING_EXTRA_ROOT', 'LUMENWING_CHECKPOINT', 'LUMENWING_WRITABLE_ROOT_SHARED', 'LUMENWING_SCOUT', 'LUMENWING_GUEST_ARGS'): env.pop(key, None)
if os.environ.get('LUMENWING_PROJECT_GUEST_ARGS'): env['LUMENWING_GUEST_ARGS'] = os.environ['LUMENWING_PROJECT_GUEST_ARGS']  # e.g. -NSUseRemoteSavePanel NO
env.update(LUMENWING_WRITABLE_ROOT=env.get('LUMENWING_PROJECT_HOME', str(run / 'home')), LUMENWING_CA_CAPTURE_DIR=str(run / 'capture'),
           LUMENWING_LIVE_DIR=str(run / 'live'), LUMENWING_PROGRESS='0', LUMENWING_INPUT_DIR=str(run / 'input'))
command = [sys.executable, '-u', str(repo / 'wsl/arm64-experiment.py'), '/root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode',
           '--native-runtime', '--host-bridge', '--unsigned-pac', '--memory-mb', '4096', '--wall-seconds', str(wall),
           '--timeout-us', str(wall * 1000000), '--shared-cache', str(tools / 'runtime-assets/dyld-cache/dyld_shared_cache_arm64e'),
           '--trace', str(run / 'trace.json')]
if os.environ.get('LUMENWING_PROJECT_EXTRA_ROOT'): command.extend(('--library-root', os.environ['LUMENWING_PROJECT_EXTRA_ROOT']))
for root in ('xcode-system-resources-27.2', 'mobiledevice-27.2/root', 'os-files-27.2'): command.extend(('--library-root', str(tools / root)))
with (run / 'launch.log').open('w') as log:
    proc = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    started = time.time()
    try:
        while proc.poll() is None:
            try:
                m = json.loads((run / 'capture/1-commit.json').read_text()); w = m.get('window_mapping') or {}
                if m.get('source_epoch') == proc.pid and w.get('ordered'):
                    (run / 'ready.json').write_text(json.dumps(dict(pid=proc.pid, source_token=m['source_token'], window=w['window'],
                                                                    width=w['width'], height=w['height'], after_s=round(time.time() - started, 1))))
                    print('ready', w['window'], w['width'], w['height'], round(time.time() - started, 1), flush=True); break
            except (OSError, ValueError, KeyError): pass
            time.sleep(1)
        print('exit', proc.wait(), flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
