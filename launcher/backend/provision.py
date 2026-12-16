"""Stage Lumenwing 27.2 into fresh directories. Never replace an installed root."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import shutil
import subprocess
import sys
import tempfile

from runtime import ROOT, APP, TOOLS, FIRST, OS, CACHE, plist, cache_files

HERE = Path(__file__).resolve().parent
NATIVE_HOME = Path('/root/.local/share/lumenwing/native-27.2-v002')
PKGS = {
    'CoreTypes': 'd3cef3a03f63910ee76351bf8499aec2a39f64a2',
    'MobileDevice': 'c79950ca1b58b92e25e4839052704f2a38911614',
    'MobileDeviceDevelopment': '688ba206bda5c7c72bef46ebe1fdfebb778692d1',
    'XcodeSystemResources': '16e7d5a76d84a8eb5e8e95b5aec9eacf1dcdb445',
}

def fresh(path):
    if os.path.lexists(path):
        raise FileExistsError(f'Existing installation preserved at {path}')
    path.parent.mkdir(parents=True, exist_ok=True)

def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def stage_native(bundle, dest=NATIVE_HOME):
    manifest = json.loads((HERE/'native-27.2.json').read_text())
    for name, digest in manifest.items():
        if sha(bundle/name) != digest:
            raise ValueError(f'Runtime checksum mismatch for {name}')
    if dest.exists():
        # Earlier preview installs lacked the fallback. Only add that directory
        # after validating every installed file. Never replace an existing file.
        if dest.is_symlink() or not dest.is_dir():
            raise ValueError('Unsafe native installation directory')
        extra = 'linux/fallback/libunicorn.so.2'
        add = extra in manifest and not os.path.lexists(dest/'fallback')
        for name, digest in manifest.items():
            if not name.startswith('linux/') or (add and name == extra):
                continue
            target = dest/Path(name).relative_to('linux')
            if target.resolve()!=target.absolute() or not target.is_file() or sha(target)!=digest:
                raise ValueError('Existing runtime differs. No files replaced.')
        if add:
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                stage = Path(tmp)/'fallback'
                stage.mkdir()
                copy = stage/'libunicorn.so.2'
                shutil.copyfile(bundle/extra,copy)
                if sha(copy)!=manifest[extra]:
                    raise ValueError('Fallback copy failed')
                copy.chmod(0o755)
                stage.rename(dest/'fallback')
        return dest
    fresh(dest)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staging = Path(tmp)/'linux'
        for name, digest in manifest.items():
            if not name.startswith('linux/'):
                continue
            out = Path(tmp)/name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle/name, out)
            if sha(out) != digest:
                raise ValueError(f'Copy failed for {name}')
            out.chmod(0o644 if out.suffix == '.json' else 0o755)
        (staging/'dynarmic-unicorn/libunicorn.so').symlink_to('libunicorn.so.2')
        staging.rename(dest)
    return dest

def stage_kernel(bundle, dest=NATIVE_HOME.parent/'kernel-27.2-v002'):
    # Optional Python 3.12 accelerator. The original sources remain the fallback.
    if not (bundle/'kernel').exists():
        return
    manifest = json.loads((HERE/'kernel-27.2.json').read_text())
    def check(folder):
        for name, digest in manifest.items():
            if sha(folder/name) != digest:
                raise ValueError(f'Compiled module checksum mismatch for {name}')
    check(bundle/'kernel')
    if dest.exists():
        check(dest)
        return
    fresh(dest)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staging = Path(tmp)/'kernel'
        staging.mkdir()
        for name in manifest:
            shutil.copyfile(bundle/'kernel'/name,staging/name)
        check(staging)
        staging.rename(dest)

def packages(tools=TOOLS):
    targets = ['first-launch-27.2','xcode-system-resources-27.2','mobiledevice-27.2']
    for name in targets:
        fresh(tools/name)
    with tempfile.TemporaryDirectory(dir=tools) as tmp:
        base = Path(tmp)
        first, resources, mobile = [base/name for name in targets]
        for name, digest in PKGS.items():
            dest = base/name
            subprocess.run([sys.executable,'-B',str(ROOT/'wsl/xip-unpack.py'),
                            str(APP/'Resources/Packages'/f'{name}.pkg'),str(dest),'--entry','Payload'],
                           stdout=subprocess.DEVNULL, check=True)
            rec = json.loads((dest/'.macrun-xip-extraction.json').read_text())
            if not rec['contentChecksumVerified'] or rec['contentSHA1'] != digest:
                raise ValueError('Unexpected package '+name)
            # Both the main guest and the renderer mount this package as a
            # separate root. Keep first-launch free of duplicate frameworks
            # and device profiles, matching the verified installation.
            if name == 'XcodeSystemResources':
                continue
            sub = first/'Library/Apple' if name.startswith('Mobile') else first
            sub.mkdir(parents=True, exist_ok=True)
            for tree in dest.iterdir():
                if tree.name in ('Library','System','usr') and tree.is_dir() and not tree.is_symlink():
                    subprocess.run(['cp','-a','-l',str(tree),str(sub)],check=True)
        (base/'XcodeSystemResources').rename(resources)
        (first/'Library/Developer/CoreSimulator/Profiles').mkdir(parents=True,exist_ok=True)
        mobile.mkdir()
        (base/'MobileDevice').rename(mobile/'payload')
        for rel,link in [('Library/Apple/System','../../../payload/System'),
                         ('System/Library/PrivateFrameworks/MobileDevice.framework',
                          '../../../Library/Apple/System/Library/PrivateFrameworks/MobileDevice.framework')]:
            p = mobile/'root'/rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.symlink_to(link)
        label = 'com.apple.CoreSimulator.simdiskimaged'
        daemon = first/f'Library/LaunchDaemons/{label}.plist'
        daemon.parent.mkdir(parents=True,exist_ok=True)
        daemon.write_bytes(plistlib.dumps(dict(Label=label, MachServices={label:True}, RunAtLoad=False,
            ProgramArguments=['/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Resources/bin/simdiskimaged'])))
        required = [first/'System/Library/CoreServices/CoreTypes.bundle', resources/'Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator',
                    mobile/'root/System/Library/PrivateFrameworks/MobileDevice.framework/Versions/A/MobileDevice']
        if not all(p.exists() for p in required):
            raise ValueError('Incomplete package roots')
        for name in targets:
            (base/name).rename(tools/name)

def source_file(root, name, size):
    file = root/name
    if not file.is_symlink() and file.is_file() and file.resolve().is_relative_to(root) and file.stat().st_size == size:
        return file
    return None

def system_files(base, system, cryptex, tools=TOOLS, check=False):
    roots = [p.resolve(strict=True) for p in (system,base,cryptex)]
    layout = json.loads(gzip.decompress((HERE/'macos-layout.json.gz').read_bytes()))
    selected = {}
    missing = []
    for name, size in layout.items():
        if isinstance(size,str):
            continue
        for root in roots:
            src = source_file(root,name,size)
            if src:
                selected[name] = src
                break
        else:
            missing.append(name)
    if missing:
        raise ValueError(f'{len(missing)} missing or wrong-sized macOS files including {missing[:4]}')
    if plist(selected['System/Library/CoreServices/SystemVersion.plist']).get('ProductBuildVersion') != '26B123':
        raise ValueError('Expected macOS build 26B123')
    for item in cache_files():
        src = source_file(roots[2],'System/Library/dyld/'+item['name'],item['bytes'])
        if not src or sha(src) != item['sha256']:
            raise ValueError('Wrong dyld cache '+item['name'])
    if check:
        return
    out = tools/OS.name
    services = tools/'xcode-services-27.2'
    cache = tools/CACHE.relative_to(TOOLS)
    for dest in (out, services, cache):
        fresh(dest)
    with tempfile.TemporaryDirectory(dir=tools) as tmp:
        staging = Path(tmp)
        runpy.run_path(str(ROOT/'tools/cli/macos-tools/stage_xcode_services.py'))['stage'](roots[0],staging/'services')
        for name, src in selected.items():
            target = staging/'os'/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy(src,target)
        for name, link in layout.items():
            if isinstance(link,str):
                target = staging/'os'/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.symlink_to(link)
        (staging/'cache').mkdir()
        for item in cache_files():
            file = staging/'cache'/item['name']
            shutil.copyfile(roots[2]/'System/Library/dyld'/item['name'], file)
            if sha(file) != item['sha256']:
                raise ValueError('Cache copy failed')
        (staging/'cache/manifest.json').write_text(json.dumps(dict(files=cache_files())))
        for name, dest in [('os',out),('services',services),('cache',cache)]:
            (staging/name).rename(dest)

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest='action',required=True)
    sub.add_parser('native').add_argument('bundle',type=Path)
    sub.add_parser('packages')
    system=sub.add_parser('system')
    for name in ('base','system','cryptex'):
        system.add_argument(name,type=Path)
    system.add_argument('--check',action='store_true')
    args=cli.parse_args()
    if args.action=='native':
        stage_native(args.bundle)
        stage_kernel(args.bundle)
    elif args.action=='packages':packages()
    else:system_files(args.base,args.system,args.cryptex,check=args.check)
    print(json.dumps({'ok':True,'step':args.action}))

