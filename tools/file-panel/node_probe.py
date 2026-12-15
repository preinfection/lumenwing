"""Exercise the real ARM64 DesktopServicesPriv initialization used by FinderKit.

WSL only. Uses the installed Lumenwing runtime. No Apple files are distributed.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from analyze import inspect

ROOT = Path(__file__).resolve().parents[2]
SOURCE = r'''
extern int printf(const char *, ...);
extern int fflush(void *);
extern void NodeContextOpen(void);
int main(void) {
    @autoreleasepool {
        printf("opening node context\n");
        fflush(0);
        NodeContextOpen();
        printf("opened context\n");
        fflush(0);
    }
    return 0;
}
'''


def build(work):
    # Link declarations only. The guest loader supplies the real implementations.
    libraries = {
        '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation': '_OBJC_CLASS_$_NSURL',
        '/System/Library/PrivateFrameworks/DesktopServicesPriv.framework/Versions/A/DesktopServicesPriv': '_NodeContextOpen',
        '/usr/lib/libobjc.A.dylib': '_objc_autoreleasePoolPush, _objc_autoreleasePoolPop',
        '/usr/lib/libSystem.B.dylib': '_printf, _fflush, dyld_stub_binder',
    }
    stubs = []
    for name, symbols in libraries.items():
        stub = Path(name).name + '.tbd'
        (work/stub).write_text('--- !tapi-tbd-v3\narchs: [ arm64 ]\nplatform: macosx\n'
                               f'install-name: {name}\nexports:\n  - archs: [ arm64 ]\n'
                               f'    symbols: [ {symbols} ]\n...\n')
        stubs.append(stub)
    (work/'node.m').write_text(SOURCE)
    subprocess.run(['clang-15', '-target', 'arm64-apple-macos14', '-fuse-ld=lld',
                    '-fno-stack-protector', '-nostdlib', *stubs, '-o', 'node', 'node.m'],
                   cwd=work, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, default=Path('/root/macrun-prof'))
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix='panel-node-', dir=args.runs)).resolve()
    print(work, flush=True)
    build(work)
    env = dict(os.environ, LUMENWING_FILE_IDENTITIES='1', LUMENWING_FILE_METADATA_TRACE='1')
    result = subprocess.run([sys.executable, str(ROOT/'tools/cli/run_tool.py'), '--seconds', '100',
                             '--cores', '1', '--runtime', '/root/macrun-tools/first-launch-27.2',
                             '--extra-library-root', '/root/macrun-tools/os-files-27.2',
                             '--run-directory', str(work), '--', str(work/'node')], env=env)
    run, = work.glob('node-*')
    trace = json.loads((run/'trace.json').read_text())
    events = [x for x in trace['machTraps'] if x.get('number') in (217, 427) and x.get('objid') == 2]
    rows = [inspect(json.loads(line)) for line in (run/'live/file-metadata.jsonl').read_text().splitlines()]
    resolved = sum(e.get('path') == '/' and e.get('returnValue') == 2 for e in events)
    print(f'Root path lookups retained: {resolved}/{len(events)}. Coherent records: {rows.count("root coherent")}.')
    if (result.returncode or trace.get('exitCode') != 0 or trace.get('error') or
            'opened context' not in trace.get('stdout', '') or not resolved or
            resolved != len(events) or 'root coherent' not in rows):
        raise SystemExit(f'Node initialization failed or missing evidence. Inspect {run}/trace.json')


if __name__ == '__main__':
    main()
