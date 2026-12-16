"""Export the session's project copy to a new ZIP. No symlinks or special files."""
from pathlib import Path
import os
import re
import stat
import zipfile


def export_project(source, destination, project):
    if not re.fullmatch(r'/root/macrun-prof/macrun-xcode-scroll-trace-[A-Za-z0-9_-]+',source):
        raise ValueError('Invalid session folder')
    if not re.fullmatch(r'/mnt/[a-z]/.+/live/lw-[a-f0-9-]{36}/project-[a-f0-9-]{36}\.zip',destination):
        raise ValueError('Invalid export folder')
    if not project or '/' in project or '\\' in project:
        raise ValueError('Invalid project')
    dev = Path(source)/'home/private/var/root/dev'
    if dev.resolve(strict=True) != dev:
        raise ValueError('Unsafe session directory')
    matches = [p for p in dev.iterdir() if not p.is_symlink() and (p/(project+'.xcodeproj')/'project.pbxproj').is_file()]
    if len(matches) != 1:
        raise ValueError('Expected one matching guest project')
    target = Path(destination)
    if target.parent.resolve(strict=True) != target.parent:
        raise ValueError('Unexpected output link')
    count=0
    total=0
    with target.open('xb') as raw:
        try:
            with zipfile.ZipFile(raw,mode='w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as archive:
                for p in sorted(matches[0].rglob('*')):
                    name=p.relative_to(dev)
                    if any(re.search(r'[<>:"\\|?*\x00-\x1f]|[. ]$',part) or
                           re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)',part,re.I)
                           for part in name.parts):
                        raise ValueError(f'Cannot export Windows-incompatible name {name}')
                    info=p.lstat()
                    if stat.S_ISDIR(info.st_mode):
                        archive.mkdir(str(name))
                        continue
                    if not stat.S_ISREG(info.st_mode) or p.resolve(strict=True)!=p:
                        raise ValueError(f'Review non-regular project entry {name}')
                    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
                        opened=os.fstat(stream.fileno())
                        if not os.path.samestat(info,opened):
                            raise RuntimeError('Project changed during export. Retry after saving.')
                        with archive.open(str(name),'w',force_zip64=True) as out:
                            while chunk := stream.read(1024*1024):
                                out.write(chunk)
                        if os.fstat(stream.fileno()).st_ctime_ns!=info.st_ctime_ns:
                            raise RuntimeError('Project changed during export. Retry after saving.')
                    count+=1
                    total+=info.st_size
            raw.flush()
            os.fsync(raw.fileno())
        except Exception:
            raw.close()
            target.unlink(missing_ok=True)
            raise
    with zipfile.ZipFile(target) as archive:
        if not count or archive.testzip() is not None:
            raise ValueError('Incomplete ZIP export')
    return dict(files=count,bytes=total)

