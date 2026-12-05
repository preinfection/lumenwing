#!/usr/bin/env python3
"""Measure a bounded real Apple libSystem spawn workload, independent of iOS boot."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import soak


ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path('/root/macrun-tools')
PARENT = r'''
static volatile char dirty[BENCH_SIZE + 4096];
int main(){
  int pids[CHILDREN];
  char*argv[]={"child",0},*env[]={0};
  for(unsigned i=0;i<BENCH_SIZE;i+=4096)dirty[i]=(char)(i/4096);
  for(int i=0;i<CHILDREN;i++)if(PSPAWN(&pids[i],CHILD_PATH,0,0,argv,env))return 71;
  for(int i=0;i<CHILDREN;i++){
    int status=-1;
    if(WAIT(pids[i],&status,0)!=pids[i]||status!=23<<8)return 72;
  }
  return 0;
}
'''


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def guest(directory, dirty_mib, children, reference):
    sys.path[:0] = [str(ROOT / 'wsl'), str(ASSETS / 'arm64-deps')]
    if reference:
        load_module('dyld_cache', reference)
    spawn = load_module('spawn_fixture', ROOT / 'tests/arm64-spawn-test.py')
    spawn.base.SYMBOLS += ['_usleep']
    root = directory / 'Test.app' / 'Contents' / 'MacOS'
    root.mkdir(parents=True)
    child = spawn.compile_guest(root, 'Child', 'int main(){((int(*)(unsigned))N_usleep)(12000000);return 23;}')
    source = PARENT.replace('CHILD_PATH', json.dumps(str(child), ensure_ascii=False))
    source = source.replace('BENCH_SIZE', str(dirty_mib * 1024 * 1024))
    parent = spawn.compile_guest(root, 'Parent', source.replace('CHILDREN', str(children)))
    result = spawn.run(parent, root, spawn.ProcessSupport(spawn_children=True))
    print(json.dumps({key: result.get(key) for key in ('exitCode', 'childProcesses', 'emulatedMicroseconds',
                                                        'hostMicroseconds', 'memoryBudget')}))
    return result['exitCode']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('--dirty-mib', type=int, default=32)
    parser.add_argument('--children', type=int, default=6)
    parser.add_argument('--cache-reference', type=Path, help='run against a saved dyld_cache.py baseline')
    parser.add_argument('--backend', type=Path, default=ASSETS / 'dynarmic-unicorn',
                        help='directory containing the Dynarmic libunicorn build to measure')
    parser.add_argument('--guest', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.children <= 8 or not 0 <= args.dirty_mib <= 128:
        parser.error('choose 1–8 children and 0–128 MiB of dirty memory')
    directory = args.output_dir.resolve()
    reference = args.cache_reference.resolve() if args.cache_reference else None
    if args.guest:
        return guest(directory, args.dirty_mib, args.children, reference)
    directory.mkdir()
    command = [sys.executable, str(Path(__file__).resolve()), str(directory), '--guest',
               '--dirty-mib', str(args.dirty_mib), '--children', str(args.children)]
    if reference:
        command += ['--cache-reference', str(reference)]
    environment = dict(os.environ, LUMENWING_PROC_REGISTRY=str(directory / 'procs'),
                       LIBUNICORN_PATH=str(args.backend.resolve()), PYTHONDONTWRITEBYTECODE='1',
                       LUMENWING_FAST_MEMORY='1', LUMENWING_CACHE_MAP_WHOLE='1', LUMENWING_FAST_REGISTERS='1',
                       LUMENWING_NATIVE_THREAD_CONTEXT='1', LUMENWING_TCG_DYLD='1')
    with (directory / 'guest.log').open('x') as log:
        child = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        timed_out = False
        try:
            (directory / 'session.json').write_text(json.dumps(dict(pid=child.pid, command=command)))
            identity = soak.open_session(directory)
            with (directory / 'resources.jsonl').open('x') as observation:
                soak.monitor(identity, observation, 90, 2, 6, [], pss_every=2)
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
    survivors = [vars(process) for process in soak.members(identity)]
    with (directory / 'resources.jsonl').open() as observation:
        observed_children = max((sum(task['guest'] == 'Child' and task['state'] not in 'ZX'
                                     for task in sample.get('tasks', []))
                                 for sample in map(json.loads, observation)), default=0)
    print(json.dumps(dict(exit_code=child.returncode, timed_out=timed_out, survivors=survivors,
                          directory=str(directory), observed_children=observed_children,
                          expected_children=args.children)))
    return 1 if timed_out or survivors or observed_children != args.children else child.returncode


if __name__ == '__main__':
    sys.exit(main())
