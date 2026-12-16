"""Local WSL checks for the Xcode desktop launcher. JSON on stdout only."""
import sysconfig, hashlib, json, os, plistlib, re, shutil, signal, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path('/root/macrun-tools')
PROF = Path('/root/macrun-prof')
APP = Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents')
CACHE = TOOLS/'runtime-assets/dyld-cache'
OS = TOOLS/'os-files-27.2'
FIRST = TOOLS/'first-launch-27.2'
NOTIFY = FIRST/'Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/usr/sbin/notifyd'
BUNDLE = Path('/root/.local/share/lumenwing/native-27.2-v002')
NATIVE_ROOT = BUNDLE if BUNDLE.is_dir() else TOOLS
BRIDGE = NATIVE_ROOT/'metal/cross-plugin'
if NATIVE_ROOT == TOOLS and not (BRIDGE/'functions.json').is_file():
    BRIDGE = PROF/'metal-scout.aLdEY5/cross-plugin'
PLUGIN = BRIDGE/'guest/usr/local/lib'
SYS = [OS/'System/Library/CoreServices/SystemVersion.plist', OS/'System/Library/Fonts/Helvetica.ttc',
       OS/'usr/libexec/lsd', OS/'usr/libexec/trustd', OS/'usr/bin/codesign', OS/'usr/bin/derq',
       OS/'usr/bin/codesign_allocate', TOOLS/'xcode-services-27.2/usr/libexec/testmanagerd',
       TOOLS/'xcode-system-resources-27.2/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator',
       TOOLS/'mobiledevice-27.2/root/Library/Apple/System/Library/PrivateFrameworks/MobileDevice.framework/Versions/A/MobileDevice', NOTIFY]
XFILES = [APP/p for p in ('MacOS/Xcode','Info.plist','Resources/LicenseInfo.plist','Resources/en.lproj/License.pdf',
          'Developer/usr/bin/xcodebuild','Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/swift-frontend',
          'Resources/Packages/XcodeSystemResources.pkg')]
NATIVE = [NATIVE_ROOT/'unicorn-fast'/('libmacrun_'+n+'.so') for n in
          ('metal_batch_abi4_remote2','metal_remote_queue_v3','metal_batch_abi6_dirty','metal_dirty','tlv_v1','pac_service')]
EMULATOR = NATIVE + [TOOLS/'arm64-deps/unicorn/__init__.py']
GFX = [BRIDGE/'functions.json', PLUGIN/'libmacrun_xnu_cpu_metal.dylib',PLUGIN/'libmacrun_sim_metal_device.dylib']
def plist(p):
    try: return plistlib.loads(p.read_bytes())
    except (OSError,ValueError,plistlib.InvalidFileException): return {}

def cache_files():
    return json.loads((Path(__file__).parent/'dyld-27.2.json').read_text())

def missing(paths):
    return [str(p) for p in paths if not p.is_file() or not p.stat().st_size]

def macos_missing():
    return not any(os.path.lexists(p) for p in (OS, TOOLS/'xcode-services-27.2', CACHE))


def probe():
    from importlib.util import spec_from_file_location, module_from_spec
    spec=spec_from_file_location('choices', ROOT/'tools/simulator/kernel_options.py')
    choices=module_from_spec(spec)
    spec.loader.exec_module(choices)
    x, system = missing(XFILES),missing(SYS)
    info=plist(APP/'Info.plist')
    if (info.get('CFBundleIdentifier'),info.get('CFBundleShortVersionString'),info.get('DTXcodeBuild'))!=('com.apple.dt.Xcode','27.2','27B51'):
        x.append('Xcode 27.2 (27B51)')
    if plist(NOTIFY.parents[2]/'System/Library/CoreServices/SystemVersion.plist').get('ProductBuildVersion')!='24B8117':
        system.append('iOS 27.2 simulator (24B8117)')
    if plist(SYS[0]).get('ProductBuildVersion')!='26B123': system.append('macOS 27.2 (26B123)')
    for item in cache_files():
        f=CACHE/item['name']
        if not f.is_file() or f.stat().st_size!=item['bytes']:system.append(str(f))
    lic=plist(APP/'Resources/LicenseInfo.plist')
    saved=plist(FIRST/'Library/Preferences/com.apple.dt.Xcode.plist')
    license_id=lic.get('licenseID')
    accepted=bool(license_id and saved.get('IDELastGMLicenseAgreedTo')==license_id and saved.get('IDEXcodeVersionForAgreedToGMLicense')=='27.2')
    config=Path('/root/.config/lumenwing/runtime.json')
    local=json.loads(config.read_text()) if config.is_file() else {}
    cpu=BUNDLE/'dynarmic-unicorn' if BUNDLE.is_dir() else Path(local.get('cpu',TOOLS/'dynarmic-unicorn'))
    packaged_kernel=BUNDLE.parent/'kernel-27.2-v002'
    compiled=local.get('kernel')
    if packaged_kernel.is_dir():
        hashes=json.loads((Path(__file__).parent/'kernel-27.2.json').read_text())
        if all((packaged_kernel/n).is_file() and hashlib.sha256((packaged_kernel/n).read_bytes()).hexdigest()==v for n,v in hashes.items()):
            compiled=str(packaged_kernel)
        else:
            compiled=None
    quantum=NATIVE_ROOT/'unicorn-fast/libmacrun_quantum.so'
    em=missing(EMULATOR)
    if BUNDLE.is_dir():
        for name,digest in json.loads((Path(__file__).parent/'native-27.2.json').read_text()).items():
            if name.startswith('linux/'):
                f=BUNDLE/Path(name).relative_to('linux')
                if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=digest:
                    em.append(f'Runtime checksum mismatch for {name}')
    try:
        if em: raise ValueError('Native runtime incomplete. Skipping CPU load.')
        if BUNDLE.is_dir():
            os.environ['LUMENWING_DYNARMIC_FALLBACK']=str(BUNDLE/'fallback/libunicorn.so.2')
            choices.validate_cpu_backend(BUNDLE/'fallback')
        choices.validate_cpu_backend(cpu)
        import ctypes
        lib=ctypes.CDLL(str(cpu/'libunicorn.so.2'))
        if not hasattr(lib,'uc_macrun_set_dyld'): em.append('Dynarmic with the dyld extension')
    except (OSError,ValueError) as e: em.append(str(e))
    if compiled:
        try: choices.validate_compiled_kernel(compiled)
        except (OSError,ValueError): compiled=None
    try:
        if em: raise ValueError('No verified CPU')
        choices.validate_native_quantum(cpu,quantum)
    except (OSError,ValueError,AttributeError): quantum=None
    needed=[p for p in ['clang-15','ld64.lld-15','x86_64-w64-mingw32-g++','pdftotext','ip'] if not shutil.which(p)]
    suffix=sysconfig.get_config_var('EXT_SUFFIX')
    if not all((ROOT/'wsl'/(stem+suffix)).is_file() for stem in ('arm64_task_link_native_v2','arm64_dict_watch')):
        needed.append('Run python3 tools/simulator/build_task_link_native.py in this extracted folder from Ubuntu')
    size_file=config.with_name('inventory.json')
    sizes=json.loads(size_file.read_text()) if size_file.exists() and size_file.stat().st_size else {}
    package_roots=[FIRST,TOOLS/'xcode-system-resources-27.2',TOOLS/'mobiledevice-27.2']
    packages_missing=not any(os.path.lexists(p) for p in package_roots)
    active=[]
    for group in Path('/sys/fs/cgroup').glob('lumenwing-xcode-lw-*'):
        try:
            if (group/'cgroup.procs').read_text().strip():
                active.append(group.name.removeprefix('lumenwing-xcode-'))
        except FileNotFoundError: pass
    try:
        choices.validate_cached_sweeps()
        cached=True
    except (ImportError,OSError,ValueError,RuntimeError):
        cached=False
    return dict(active=active, xcodeMissing=not os.path.lexists(APP.parents[1]),
                depsMissing=bool(missing([EMULATOR[-1]])), macOSMissing=macos_missing(),cachedSweep=cached,packagesMissing=packages_missing,bundle=BUNDLE.is_dir(),sizes=sizes,xcode=x,system=system,emulator=em,presenter=missing(GFX),wsl=needed,build=info.get('DTXcodeBuild'),
                license=license_id,accepted=accepted,cpu=str(cpu),kernel=compiled,quantum=str(quantum) if quantum else None,
                index=local.get('index'),free=shutil.disk_usage('/').free, cacheBytes=sum(f['bytes'] for f in cache_files()))

def verify():
    state=probe()
    errors=sum((state[k] for k in ('xcode','system','emulator','presenter','wsl')),[])
    if errors: return dict(ok=False,files=0,errors=errors)
    for f in cache_files():
        with (CACHE/f['name']).open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=f['sha256']:errors.append(f['name'])
    return dict(ok=not errors, files=len(cache_files())+len(XFILES+SYS+EMULATOR+GFX),errors=errors)

def install_xip(source):
    if APP.parents[1].exists(): raise ValueError('Xcode27_2 already exists. Existing files were left intact.')
    if not source.is_file() or source.suffix.lower()!='.xip': raise FileNotFoundError(source)
    if shutil.disk_usage('/').free<12*1024**3: raise ValueError('At least 12 GiB of WSL space is needed to extract Xcode.')
    parent=APP.parents[2]
    parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.lw-xip-',dir=parent) as tmp:
        dest=Path(tmp)/'expanded'
        # Compare the pinned Content digest before expanding an archive under root.
        import runpy
        xar_content=runpy.run_path(str(ROOT/'wsl/xip-unpack.py'))['xar_content']
        with source.open('rb') as stream:
            offset,remaining,expected=xar_content(stream,'Content')
            if expected!='5313027edde966008140c5c540a60cfeb07606de':
                raise ValueError('Wrong Xcode archive. Expected 27.2 (27B51).')
            stream.seek(offset)
            digest=hashlib.sha1()
            while remaining:
                chunk=stream.read(min(remaining,2**20))
                if not chunk:raise ValueError('Truncated XIP')
                digest.update(chunk)
                remaining-=len(chunk)
            if digest.hexdigest()!=expected:raise ValueError('XIP Content checksum mismatch.')
            fd=stream.fileno()
            subprocess.run([sys.executable,str(ROOT/'wsl/xip-unpack.py'),f'/proc/self/fd/{fd}',str(dest)],pass_fds=(fd,),stdout=sys.stderr,check=True)
        rec=json.loads((dest/'.macrun-xip-extraction.json').read_text())
        info=plist(dest/'Xcode.app/Contents/Info.plist')
        if not rec['contentChecksumVerified'] or rec['contentSHA1']!='5313027edde966008140c5c540a60cfeb07606de' or info.get('DTXcodeBuild')!='27B51':
            raise ValueError('Unexpected archive. Use Apple Xcode 27.2 build 27B51.')
        dest.rename(APP.parents[1])
    return dict(ok=True)

def session(name,action,source=None):
    if not re.fullmatch(r'lw-[a-z0-9-]{10,60}',name): raise ValueError('Invalid session name')
    group=Path('/sys/fs/cgroup')/('lumenwing-xcode-'+name)
    if not (group/'cgroup.procs').is_file():return dict(alive=False)
    pids=(group/'cgroup.procs').read_text().split()
    for pid in pids:
        try: argv=(Path('/proc')/pid/'cmdline').read_bytes().decode(errors='replace').split('\0')
        except OSError: continue
        if len(argv)>4 and argv[2].endswith('/tools/live/launch-labelled-live.py') and argv[3]=='xcode-'+name:
            if argv[2]!=str(ROOT/'tools/live/launch-labelled-live.py'):
                return dict(alive=False,foreign=True)
            if action=='stop':
                fd=os.pidfd_open(int(pid))
                try:
                    if pid in (group/'cgroup.procs').read_text().split():signal.pidfd_send_signal(fd,signal.SIGTERM)
                finally:os.close(fd)
            elif action=='kill':(group/'cgroup.kill').write_text('1')
            phases=[]
            if source and re.fullmatch(r'/root/macrun-prof/macrun-xcode-scroll-trace-[a-zA-Z0-9_-]+',source):
                try:
                    with (Path(source)/'boot-phases.jsonl').open() as stream:
                        for row in stream.read(4096).splitlines():
                            entry=json.loads(row)
                            if entry.get('path')==str(XFILES[0]):
                                phases.append(entry['phase'])
                except (OSError,ValueError,KeyError): pass
            return dict(alive=True,phases=phases,memory=int((group/'memory.current').read_text()),threads=len((group/'cgroup.threads').read_text().split()),
                        cpu=int((group/'cpu.stat').read_text().splitlines()[0].split()[1]))
    return dict(alive=False)

def run_sizes(sources):
    total=derived=0
    for source in set(sources):
        if not re.fullmatch(r'/root/macrun-prof/macrun-xcode-scroll-trace-[a-zA-Z0-9_-]+',source):
            raise ValueError('Unexpected run path')
        folder=Path(source)
        if not folder.is_dir() or folder.is_symlink(): continue
        for d, dirs, files in os.walk(folder):
            for name in files:
                try: n=(Path(d)/name).lstat().st_size
                except FileNotFoundError: continue
                total+=n
                if '/Developer/Xcode/DerivedData/' in d+'/':derived+=n
    return dict(runs=total,derived=derived)

def inventory(output):
    roots=[APP.parent, TOOLS/'os-files-27.2',TOOLS/'xcode-services-27.2',TOOLS/'xcode-system-resources-27.2',
           TOOLS/'mobiledevice-27.2',FIRST,CACHE,BRIDGE/'guest',TOOLS/'arm64-deps']
    import gzip
    totals={}
    with gzip.open(output,'xt',encoding='utf8') as stream:
        for base in roots:
            count=size=0
            for folder,dirs,files in os.walk(base):
                for name in files+dirs:
                    p=Path(folder)/name
                    if p.is_dir() and not p.is_symlink():continue
                    info=p.lstat()
                    stream.write(json.dumps([str(p),info.st_size,os.readlink(p) if p.is_symlink() else None])+'\n')
                    count+=1;size+=info.st_size
            totals[str(base)]=dict(files=count,logicalBytes=size)
    return totals

if __name__=='__main__':
    args=sys.argv[1:]
    try:
        if args==['probe']: result=probe()
        elif args==['verify']: result=verify()
        elif args==['license']:
            result=subprocess.check_output(['pdftotext','-layout',str(XFILES[3]),'-'],text=True)
        elif args==['packages']:
            from provision import packages
            packages()
            result=dict(ok=True)
        elif args[0]=='install': result=install_xip(Path(args[1]))
        elif args[0]=='sizes':result=run_sizes(args[1:])
        elif args[0]=='export':
            from project_export import export_project
            result=export_project(*args[1:])
        elif args[0]=='inventory': result=inventory(args[1])
        elif args[0] in ('stats','stop','kill'):result=session(args[1],args[0],*args[2:])
        else:raise ValueError('Unknown operation')
        print(json.dumps(result))
    except Exception as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(1)
