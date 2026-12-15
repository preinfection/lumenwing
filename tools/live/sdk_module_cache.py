"""Opt-in handoff of compiler-keyed SDK outputs between local Xcode runs."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import tempfile

ROOT = Path('/root/macrun-prof')
CACHE = Path('home/private/var/root/Library/Developer/Xcode/DerivedData/SDKExplicitPrecompiledModules')
RECEIPT = 'sdk-module-identity.json'
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_.+-]*-[0-9A-Za-z]{8,64}\.(pcm|swiftmodule)')
LIMIT = 2 * 1024**3


def identity(contents):
    sdk = contents / 'Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk'
    tools = contents / 'Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin'
    def key(path):
        info = path.stat()
        return [str(path.resolve()), info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size]
    app = (contents / 'Info.plist').read_bytes()
    system = (sdk / 'System/Library/CoreServices/SystemVersion.plist').read_bytes()
    return dict(version=1, xcode=plistlib.loads(app)['DTXcodeBuild'],
                sdk=plistlib.loads(system)['ProductBuildVersion'],
                metadata=hashlib.sha256(app + system).hexdigest(),
                clang=key(tools / 'clang'), swift=key(tools / 'swift-frontend'))


def owned(path, directory=False):
    st = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(st.st_mode) or st.st_uid != os.geteuid() or (not directory and st.st_nlink != 1):
        raise ValueError('Expected an owned directory or private regular file')
    return st


def reuse(previous, run, expected):
    previous = Path(previous)
    if (previous.parent != ROOT or not previous.name.startswith('macrun-xcode-scroll-trace-')
            or previous == run):
        raise ValueError('Expected a separate local Xcode source run')
    owned(previous, True)
    receipt = previous / RECEIPT
    if not receipt.exists():
        return dict(reason='missing toolchain receipt', files=0)
    if owned(receipt).st_size > 16384 or json.loads(receipt.read_bytes()) != expected:
        return dict(reason='different toolchain or SDK', files=0)
    source = previous
    for part in CACHE.parts:
        source = source / part
        if not source.exists():
            return dict(reason='no SDK modules', files=0)
        owned(source, True)
    dest = run / CACHE
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    count = 0
    # Publish a complete private copy. Never share writable files with the prior run.
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        stage = Path(folder) / 'sdk'
        stage.mkdir()
        for p in source.iterdir():
            if not NAME.fullmatch(p.name):
                continue
            st = owned(p)
            if not st.st_size:
                continue
            total += st.st_size
            if total > LIMIT or count >= 8192:
                raise ValueError('SDK cache copy exceeds size limit')
            with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
                def stable():
                    now = os.fstat(f.fileno())
                    return os.path.samestat(st, now) and st.st_ctime_ns == now.st_ctime_ns
                if not stable():
                    raise ValueError('SDK module changed before copy')
                target = stage / p.name
                with target.open('xb') as out:
                    shutil.copyfileobj(f, out, 1024 * 1024)
                if not stable() or target.stat().st_size != st.st_size:
                    raise ValueError('SDK module changed during copy')
                os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
                count += 1
        if dest.exists():
            raise ValueError('SDK module destination already exists')
        stage.rename(dest)
    return dict(files=count, bytes=total, source=str(previous))


def prepare(run, contents, previous=None):
    try:
        expected = identity(contents)
        (run / RECEIPT).write_text(json.dumps(expected, indent=2))
        result = reuse(previous, run, expected) if previous else dict(files=0, reason='cold run')
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException) as error:
        result = dict(files=0, reason=str(error))
    (run / 'sdk-module-import.json').write_text(json.dumps(result, indent=2))
    return result
