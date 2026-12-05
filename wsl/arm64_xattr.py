"""Darwin extended attributes persisted on real files in the writable guest tree.

Linux requires an xattr namespace, so Darwin names are stored under a private
user namespace. Names and values are otherwise unchanged; inode identity,
rename, unlink, open descriptors and cross-process visibility are real Linux
filesystem operations, rather than a per-process attribute dictionary.
"""
import os
from unicorn import UcError

PREFIX='user.macrun.darwin.'
ERRORS={61:93,95:45,39:66,40:62,36:63}

def call(kernel,number,args,event):
    descriptor=number in (235,237,239,241)
    listing=number in (240,241)
    setting=number in (236,237)
    removing=number in (238,239)
    options=args[3 if listing else 5 if not removing else 2]&0xffffffff
    event['options']=hex(options)
    if options&0x18 or descriptor and options&1:return 0,22
    allowed=0x27 if setting else 0x21
    if options&~allowed:raise ValueError(f'extended attribute call {number} options {options:#x} are not implemented')
    if setting and options&6==6:return 0,22
    follow=not bool(options&1)
    entry=None
    if descriptor:
        entry=kernel.files.get(args[0]&0xffffffff)
        if entry is None:return 0,9
        path=entry['path'];host=entry.get('host')
        handle=entry.get('handle')
        if handle is not None and hasattr(handle,'fileno') and not entry.get('pipe') and not entry.get('kqueue'):host=handle.fileno()
        if host is None or entry.get('pipe') or entry.get('kqueue'):return 0,45
    else:
        path=kernel.c_string(args[0]);event['path']=path
        host=kernel.link_at(path) if not follow else None
        host=host or kernel.host_path(path)
        if host is None:return 0,2
    if setting or removing:
        root=kernel.__dict__.get('writable_root')
        candidate=entry.get('host') if entry is not None else host
        # The actual resolved object must be in the writable mount, including
        # after a guest absolute symlink has been resolved by host_path.
        if not root or kernel.writable_host(path) is None:return 0,30
        real=os.path.realpath(candidate) if follow else os.path.join(os.path.realpath(os.path.dirname(candidate)),os.path.basename(candidate))
        if real!=root and not real.startswith(root+os.sep):return 0,30
    kwargs={} if isinstance(host,int) else dict(follow_symlinks=follow)
    try:
        if listing:
            names=os.listxattr(host,**kwargs)
            data=b''.join(os.fsencode(name[len(PREFIX):])+b'\0' for name in names if name.startswith(PREFIX))
            pointer,capacity=args[1:3]
        else:
            name=kernel.c_string(args[1]);event['attribute']=name
            if not name:return 0,22
            if len(name.encode())>127:return 0,63
            native_name=PREFIX+name
            if not removing and args[4]&0xffffffff:
                if name=='com.apple.ResourceFork':return 0,45 # Positional resource fork I/O is not provided by Linux xattrs.
                return 0,22
            if setting:
                if args[3]>65536:return 0,7
                try:data=bytes(kernel.read(args[2],args[3])) if args[3] else b''
                except (ValueError,UcError):return 0,14
                flags=(os.XATTR_CREATE if options&2 else 0)|(os.XATTR_REPLACE if options&4 else 0)
                os.setxattr(host,native_name,data,flags,**kwargs);return 0,0
            if removing:os.removexattr(host,native_name,**kwargs);return 0,0
            data=os.getxattr(host,native_name,**kwargs);pointer,capacity=args[2:4]
        if not pointer:return len(data),0
        if capacity<len(data):return 0,34
        if data and not kernel.writable_pointer(pointer,len(data)):return 0,14
        if data:kernel.machine.mem_write(pointer,data)
        return len(data),0
    except OSError as error:return 0,ERRORS.get(error.errno,error.errno)
