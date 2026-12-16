"""Import three Apple restore images from a local archive or HTTPS byte ranges. Requires ipsw and apfs-fuse."""
import argparse
from contextlib import ExitStack
import time
import restore_ranges
from runtime import macos_missing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from provision import HERE, system_files


def extract(archive, spec, dest):
    name = spec['component']
    info = archive.getinfo(name)
    if info.file_size != spec['bytes'] or ('crc32' in spec and f'{info.CRC:08x}' != spec['crc32']):
        raise ValueError('Wrong restore member size or CRC for '+name)
    algorithm = next((algo for algo in ('sha256','sha384') if algo in spec),None)
    digest = hashlib.new(algorithm) if algorithm else None
    with archive.open(info) as source, dest.open('xb') as out:
        while chunk := source.read(2**20):
            out.write(chunk)
            if digest:
                digest.update(chunk)
    if digest and digest.hexdigest() != spec[algorithm]:
        raise ValueError('Unexpected restore member '+name)


def mount(encrypted, temp, mounts):
    name = encrypted.name
    decoded = temp/(name+'-output')
    decoded.mkdir()
    subprocess.run(['ipsw','fw','aea',str(encrypted),'-o',str(decoded)], check=True)
    images = list(decoded.glob('*.dmg'))
    if len(images) != 1:
        raise ValueError('Expected one decoded disk image for '+name)
    point = temp/(name+'-mount')
    point.mkdir()
    mounts.append(point)
    subprocess.run(['apfs-fuse','-o','ro',str(images[0]),str(point)],check=True)
    if not os.path.ismount(point):
        raise RuntimeError('Could not mount '+name)
    return point/'root' if (point/'root').is_dir() else point


def restore(ipsw,work,check,cancel=None):
    if not check and not macos_missing():
        raise FileExistsError('Existing macOS files detected. Refusing to overwrite or download.')
    for tool in ('ipsw','apfs-fuse','umount'):
        if not shutil.which(tool):
            raise FileNotFoundError(tool)
    spec = json.loads((HERE/'sources.json').read_text())['macOS']
    if shutil.disk_usage(work).free < 40*1024**3:
        raise ValueError('Select a WSL workspace with at least 40 GiB available for temporary images.')
    temp = Path(tempfile.mkdtemp(dir=work,prefix='lw-restore-')).resolve()
    mounts = []
    try:
        with ExitStack() as stack:
            if ipsw is None:
                cache = stack.enter_context(restore_ranges.workspace(work, spec))
                if not check and not macos_missing():
                    raise FileExistsError('macOS already installed')
            else:
                archive = stack.enter_context(zipfile.ZipFile(ipsw))
            total = sum(m['bytes'] for m in spec['members'])
            done = 0
            last, previous = 0, None
            cached = 0
            def report(count, phase, force=False):
                nonlocal last, previous, cached
                if phase == 'cache':
                    cached = prior_cache + count
                now = time.monotonic()
                if force or phase != previous or now - last >= 0.25:
                    if cancel and cancel.exists():
                        raise InterruptedError('Setup cancelled. Kept downloaded images for resume.')
                    # Cache reads advance overall progress but never the network counter.
                    if ipsw is None:
                        print('LW_RANGE', done + count, total, done + count - cached, phase, flush=True)
                    else:
                        print('LW_RANGE', done + count, total, flush=True)
                    last, previous = now, phase

            roots, encrypted = [], []
            for m in spec['members']:
                prior_cache = cached
                report(0, 'prepare', True)
                if ipsw is None:
                    image = restore_ranges.download(spec, m, cache, report)
                else:
                    image = temp/m['component']
                    extract(archive, m, image)
                done += m['bytes']
                report(0, 'mount', True)
                encrypted.append(image)
                roots.append(mount(image, temp, mounts))
            # Free the input bytes before staging. Only remove our private image copies.
            report(0, 'stage', True)
            for image in encrypted:
                image.unlink()
            base,cryptex,system = roots
            system_files(base,system,cryptex,check=check)
    finally:
        for point in reversed(mounts):
            if os.path.ismount(point):
                subprocess.run(['umount',str(point)],check=True)
        # Only the unique directory created here can be removed, after all mounts are gone.
        if any(os.path.ismount(p) for p in mounts):
            raise RuntimeError(f'Image still mounted in {temp}')
        shutil.rmtree(temp)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('ipsw', nargs='?', type=Path)
    source.add_argument('--download', action='store_true')
    source.add_argument('--probe', action='store_true')
    parser.add_argument('--cancel', type=Path)
    parser.add_argument('--work',type=Path,default=Path('/root'))
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    if args.probe:
        restore_ranges.probe(json.loads((HERE/'sources.json').read_text())['macOS'])
    else:
        restore(args.ipsw,args.work,args.check,args.cancel)

