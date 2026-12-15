"""Stage the selected simulator device's mobile-home alias in its run home."""
import os
import plistlib
from pathlib import Path
import stat
import uuid


def stage_mobile_home(home, device):
    home=Path(home).resolve(strict=True)
    if str(uuid.UUID(device)).upper()!=device:
        raise ValueError('Mobile-home alias requires the canonical device UUID')
    data=home/'private/var/root/Library/Developer/CoreSimulator/Devices'/device/'data'
    if data.resolve(strict=True)!=data:
        raise ValueError('Simulator data directory must not traverse symlinks')
    for folder in (data,*data.parents):
        info=folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid():
            raise ValueError('Simulator home must contain owned directory parents')
        if folder==home:break
    if plistlib.loads((data.parent/'device.plist').read_bytes()).get('UDID')!=device:
        raise ValueError('Simulator device metadata disagrees with mobile-home alias')
    alias=home/'private/var/mobile'
    target='/'+data.relative_to(home).as_posix()
    if alias.is_symlink() and os.readlink(alias)==target:return alias
    if os.path.lexists(alias):
        raise ValueError('Refusing to replace an existing simulator mobile home')
    alias.symlink_to(target,target_is_directory=True)
    return alias
