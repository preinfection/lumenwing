"""Build a private Windows evaluation ZIP from a local checkout and pinned binaries."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def entries(bundle, executable):
    with executable.open('rb') as stream:
        header = stream.read(2)
    if executable.name.lower() != 'lumenwing.exe' or header != b'MZ':
        raise ValueError('Expected the built Lumenwing.exe')
    yield 'Lumenwing.exe', executable, None
    for file, prefix in [('native-27.2.json',''), ('kernel-27.2.json','kernel/')]:
        pinned = json.loads((HERE/file).read_bytes())
        for name, digest in pinned.items():
            yield 'runtime/'+prefix+name, bundle/prefix/name, digest
    tracked = subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split(chr(0))
    for name in sorted(tracked):
        p=Path(name)
        if (name in {'LICENSE','assets/header.svg','docs/testing-status.md','tools/project/ios_runtime.py',
                     'tools/project/install-ios-runtime.sh','tools/cli/macos-tools/stage_xcode_services.py',
                     'tools/simulator/build_task_link_native.py','tools/simulator/kernel_options.py',
                     'scripts/probe-quartzcore-metal.py'}
            or (name.startswith('windows/') and p.suffix in {'.py','.cpp'})
            or (name.startswith('tools/live/') and p.name in {
                'xcode-live.ps1','capture-profiled-source.py','implicit_module_cache.py',
                'launch-labelled-live.py','launch-native-window-server.py','probe-native-endpoint.py',
                'render-native-window-live.py','runtime_options.py','sdk_module_cache.py','zstd_options.py'})
            or (name.startswith('wsl/') and p.suffix in {'.py','.cpp','.c','.h','.txt','.tsv'}
                and (len(p.parts)==2 or p.parts[1] in {'cython_build','air'}))
            or name.startswith('tools/cli/fixtures/Hello/')):
            if name!='windows/wsl_input.py':
                yield name, ROOT/name, None
    yield 'windows/wsl_input.py',ROOT/'windows/wsl_input.py',None
    yield 'launcher/install-runtime.ps1',HERE.parent/'install-runtime.ps1',None
    for name in ('Cargo.lock','Cargo.toml','README.md','build.ps1','build.rs',
                 'assets/app.rc','assets/lumenwing.ico','tools/fxc.cmd','tools/fxc.py',
                 'assets/fonts/Geist-Regular.ttf','assets/fonts/Geist-Medium.ttf',
                 'assets/fonts/Geist-SemiBold.ttf','assets/fonts/GeistMono-Medium.ttf',
                 'assets/fonts/LICENSE.txt','assets/fonts/OFL-Geist.txt'):
        yield 'launcher/app/'+name, HERE.parent/'app'/name, None
    for p in sorted((HERE.parent/'app/src').rglob('*.rs')):
        yield p.relative_to(ROOT).as_posix(),p,None
    for p in sorted(HERE.iterdir()):
        if p.name in BACKEND_FILES:
            yield p.relative_to(ROOT).as_posix(),p,None


BACKEND_FILES=set("""
backend.test.mjs bootstrap.sh check_cpu.sh cli.mjs dyld-27.2.json dynarmic.patch index.mjs
kernel-27.2.json macos-layout.json.gz native-27.2.json project_export.py PROTOCOL.md
provision.py real.mjs restore.py restore_ranges.py test_restore_ranges.py runtime.py SETUP.md setup.ps1 simulator.sh
sources.json stdio.mjs package_preview.py test_input_pipe.py test_provision.py
""".split())


def package(bundle,executable,out):
    selected={}
    for name,p,expected in entries(bundle,executable):
        if p.is_symlink() or not p.is_file() or name in selected:
            raise ValueError('Missing, duplicate or linked file '+name)
        selected[name]=(p,expected)
    if not all('launcher/backend/'+f in selected for f in BACKEND_FILES):
        raise ValueError('Missing launcher backend file')
    hashes={}
    with ZipFile(out,'x',compression=ZIP_DEFLATED,compresslevel=2) as z:
        for name,(p,expected) in selected.items():
            data=p.read_bytes()
            digest=hashlib.sha256(data).hexdigest()
            if expected and expected!=digest:
                raise ValueError('Unverified runtime file '+name)
            hashes[name]=digest
            z.writestr(name,data)
        z.writestr('SHA256SUMS.txt',''.join(v+'  '+k+'\n' for k,v in sorted(hashes.items())))
        z.writestr('START-HERE.txt',
            'Lumenwing private Xcode 27.2 preview for Windows x64. Testing is incomplete.\r\n'
            'Extract the entire ZIP to a writable local folder. Review launcher/backend/SETUP.md.\r\n'
            'Already configured PC: open Lumenwing.exe and use Set Up if prompted. For first install, follow SETUP.md.\r\n'
            'Use the runtime folder here for -Bundle. Supply Xcode_27.2.xip. Setup fetches the required macOS images directly from Apple.\r\n'
            'Only open trusted test projects. Save and export edits before the session ends.\r\n'
            'Do not distribute this test bundle. See docs/testing-status.md for gaps.\r\n')
    with ZipFile(out) as z:
        if z.testzip():
            raise ValueError('ZIP verification failed')
        for name,digest in hashes.items():
            if hashlib.sha256(z.read(name)).hexdigest()!=digest:
                raise ValueError(name)
    print(out,len(hashes),'verified payload files',out.stat().st_size,'bytes')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('bundle','exe','output'):
        parser.add_argument('--'+option,required=True,type=Path)
    args=parser.parse_args()
    package(args.bundle,args.exe,args.output)
