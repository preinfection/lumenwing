"""Opt-in private copy of Clang's implicit module cache for a trusted Xcode project.

This is the compiler's cache for a project, including modules built from its
headers. It is distinct from SDKExplicitPrecompiledModules. Preserve the
context names and PCM modification times. Omit validation sidecars, session
files, locks, index data and products. The compiler must validate the imports
again, just as after restarting Xcode on the same machine.
"""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from sdk_module_cache import ROOT, CACHE, RECEIPT, NAME, identity

MODULES = CACHE.parent / 'ModuleCache.noindex'
CONTEXT = re.compile('[A-Z0-9]{6,32}')
MAX_BYTES = 512 * 1024 * 1024
MAX_FILES = 2048
MAX_CONTEXTS = 32
MAX_ENTRIES = 16384


@contextmanager
def opened(parent, name, directory=False):
    """Pin each component under the trusted run, refuse links and detect changes."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    fd = os.open(name, flags, dir_fd=parent)
    try:
        before = os.fstat(fd)
        correct = stat.S_ISDIR if directory else stat.S_ISREG
        if (not correct(before.st_mode) or before.st_uid != os.geteuid()
                or (not directory and before.st_nlink != 1)):
            raise ValueError('Expected a private file or owned directory')
        yield fd, before
        after = os.fstat(fd)
        if before.st_ctime_ns != after.st_ctime_ns or before.st_size != after.st_size:
            raise ValueError('Source changed during copy')
    finally:
        os.close(fd)


def descend(stack, parent, parts):
    for component in parts:
        if component in ('', '.', '..') or '/' in component:
            raise ValueError('Invalid cache component')
        parent, _ = stack.enter_context(opened(parent, component, True))
    return parent


def read(parent, name, limit):
    with opened(parent, name) as (fd, info):
        if info.st_size > limit:
            raise ValueError('Receipt or project exceeds size limit')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError('Short read')
        return data, info


def validate(root, expected, project, native):
    record, recorded = read(root, RECEIPT, 16384)
    if json.loads(record) != expected:
        raise ValueError('Different Xcode, SDK or Apple compiler')
    # Only accept a recorded successful invocation using this installed Swift
    # compiler and absolute path. A replacement after the old run invalidates it.
    if native.stat().st_ctime_ns > recorded.st_mtime_ns:
        raise ValueError('Native Swift installation changed')
    jobs, _ = read(root, 'native-tools.jsonl', 8 * 1024 * 1024)
    matches = False
    for line in jobs.splitlines():
        job = json.loads(line)
        if not isinstance(job, dict):
            raise ValueError('Invalid native job')
        if job.get('tool') != 'swift-frontend' or 'native' not in job:
            continue
        if job['native'] != str(native):
            raise ValueError('Different native Swift compiler')
        if job.get('exitCode') == 0 and '-frontend' in job.get('argv', []):
            matches = True
    if not matches:
        raise ValueError('No successful native compile recorded')
    relative = ('home','private','var','root','dev',project.parent.name,project.name)
    with ExitStack() as stack:
        src = descend(stack, root, relative)
        old, _ = read(src, 'project.pbxproj', 16 * 1024 * 1024)
        with opened(None, project, True) as (dst, _):
            new, _ = read(dst, 'project.pbxproj', 16 * 1024 * 1024)
        if not old or old != new:
            raise ValueError('Different project')


def stage_cache(source, stage):
    contexts = count = total = entries = 0
    with os.scandir(source) as buckets:
        for bucket in buckets:
            entries += 1
            if entries > MAX_ENTRIES:
                raise ValueError('Too many cache entries')
            if not CONTEXT.fullmatch(bucket.name):
                continue
            contexts += 1
            if contexts > MAX_CONTEXTS:
                raise ValueError('Too many module contexts')
            folder = stage / bucket.name
            folder.mkdir()
            with opened(source, bucket.name, True) as (context, _), os.scandir(context) as files:
                for entry in files:
                    entries += 1
                    if entries > MAX_ENTRIES:
                        raise ValueError('Too many cache entries')
                    if not entry.name.endswith('.pcm') or not NAME.fullmatch(entry.name):
                        continue
                    target = folder / entry.name
                    with opened(context, entry.name) as (fd, info):
                        count += 1
                        total += info.st_size
                        if count > MAX_FILES or total > MAX_BYTES:
                            raise ValueError('Module handoff exceeds limits')
                        # Never treat a file stamped in the future as validated for
                        # a newly started compiler session.
                        if info.st_mtime_ns >= time.time_ns():
                            raise ValueError('Future-dated module')
                        with os.fdopen(fd, 'rb', closefd=False) as f, target.open('xb') as out:
                            prefix = f.read(min(4096, info.st_size))
                            if b'CPCH' not in prefix:
                                raise ValueError('Unrecognized PCM container')
                            out.write(prefix)
                            remaining = info.st_size - len(prefix)
                            while remaining:
                                chunk = f.read(min(remaining, 1024 * 1024))
                                if not chunk:
                                    raise ValueError('Truncated module')
                                out.write(chunk)
                                remaining -= len(chunk)
                        if target.stat().st_size != info.st_size:
                            raise ValueError('Short module copy')
                        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    if not count:
        raise ValueError('No implicit modules')
    return dict(files=count, bytes=total, contexts=contexts)


def reuse(previous, run, expected, project, native):
    previous = Path(previous)
    if (previous.parent != ROOT or previous == run
            or not previous.name.startswith('macrun-xcode-scroll-trace-')):
        raise ValueError('Expected a different local Xcode run')
    dest = run / MODULES
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / 'cache'
        stage.mkdir()
        with ExitStack() as stack:
            base, _ = stack.enter_context(opened(None, ROOT, True))
            root = descend(stack, base, [previous.name])
            validate(root, expected, project, native)
            source = descend(stack, root, MODULES.parts)
            result = stage_cache(source, stage)
        if os.path.lexists(dest):
            raise ValueError('Module cache already present')
        stage.rename(dest)
        return dict(result, source=str(previous))


def prepare(previous, run, contents, project, env):
    started = time.monotonic()
    try:
        if env.get('LUMENWING_NATIVE_TOOLS') != '1':
            raise ValueError('Requires a trusted native Swift project')
        native = Path(env.get('LUMENWING_NATIVE_SWIFT') or '/root/macrun-tools/swift-6.4.2') / 'usr/bin/swift-frontend'
        result = reuse(previous, run, identity(contents), project, native)
    except (OSError, ValueError, TypeError, KeyError) as error:
        result = dict(files=0, reason=str(error))
    result['seconds'] = time.monotonic() - started
    (run/'implicit-module-import.json').write_text(json.dumps(result, indent=2))
    return result
