"""Opt-in guest file IDs backed by real Linux inode-generation handles.

The supported host handle is FILEID_INO32_GEN (eight bytes). It survives a
rename and becomes stale after unlink, so fsgetpath needs no reverse database.
Unsupported filesystems retain their existing inode IDs and volume features.
"""
import ctypes
import errno
from functools import lru_cache
import os
import stat
import struct

PATH_FROM_ID=0x4000
PERSISTENT_IDS=1
IDS_64BIT=0x20000
_capabilities={}
_mounts={}


class _Handle(ctypes.Structure):
    _fields_=[('bytes',ctypes.c_uint),('kind',ctypes.c_int),('data',ctypes.c_ubyte*128)]


@lru_cache(maxsize=1)
def _libc():
    library=ctypes.CDLL(None,use_errno=True)
    library.name_to_handle_at.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_int),ctypes.c_int]
    library.name_to_handle_at.restype=ctypes.c_int
    library.open_by_handle_at.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_int]
    library.open_by_handle_at.restype=ctypes.c_int
    return library


def enabled():
    return os.environ.get('LUMENWING_SIM_PROCESSES')=='1' or os.environ.get('LUMENWING_FILE_IDENTITIES')=='1'


def _error():
    value=ctypes.get_errno()
    return OSError(value,os.strerror(value))


def _read_handle(path,follow=True,descriptor=None):
    handle=_Handle();handle.bytes=128;mount=ctypes.c_int()
    flags=(0x400 if follow else 0) if descriptor is None else 0x1000 # AT_SYMLINK_FOLLOW / AT_EMPTY_PATH
    if _libc().name_to_handle_at(-100 if descriptor is None else descriptor,
            os.fsencode(path) if descriptor is None else b'',ctypes.byref(handle),ctypes.byref(mount),flags):raise _error()
    if handle.kind!=1 or handle.bytes!=8:raise OSError(errno.EOPNOTSUPP,'Host file handle is not FILEID_INO32_GEN')
    return bytes(handle.data[:8])


@lru_cache(maxsize=8192)
def _named_handle(path,device,inode,ctime,follow):
    return _read_handle(path,follow)


def _mount(path,device,descriptor=None):
    key=(device,os.geteuid())
    if key in _mounts:return _mounts[key]
    if descriptor is None:
        folder=path if not os.path.islink(path) and os.path.isdir(path) else os.path.dirname(path)
        descriptor=os.open(folder or '.',os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    else:
        # Mount lookup must use the live vnode, even after its name was removed.
        import fcntl
        descriptor=(os.open(f'/proc/self/fd/{descriptor}',os.O_RDONLY|os.O_CLOEXEC)
                    if fcntl.fcntl(descriptor,fcntl.F_GETFL)&os.O_PATH else os.dup(descriptor))
    if os.fstat(descriptor).st_dev!=device:
        os.close(descriptor);raise OSError(errno.EXDEV,'Host mount differs from object device')
    _mounts[key]=descriptor
    return descriptor


def _open(mount,identity):
    handle=_Handle();handle.bytes=8;handle.kind=1
    handle.data[:8]=struct.pack('<Q',identity)
    descriptor=_libc().open_by_handle_at(mount,ctypes.byref(handle),os.O_PATH|os.O_CLOEXEC)
    if descriptor<0:raise _error()
    return descriptor


def supported(path,info=None,descriptor=None):
    if not enabled() or path is None and descriptor is None:return False
    try:
        info=info or (os.fstat(descriptor) if descriptor is not None else os.stat(path))
        key=(info.st_dev,os.geteuid())
        if key not in _capabilities:
            data=(_read_handle(path,descriptor=descriptor) if descriptor is not None else
                  _named_handle(os.fspath(path),info.st_dev,info.st_ino,info.st_ctime_ns,not stat.S_ISLNK(info.st_mode)))
            retained=key in _mounts
            mount=_mount(path,info.st_dev,descriptor)
            # An unlinked, open vnode has a valid identity but is intentionally
            # no longer reachable by handle. Probe the mount's retained vnode.
            try:probe=_open(mount,struct.unpack('<Q',data)[0])
            except OSError as error:
                if not info.st_nlink and error.errno==errno.ESTALE:
                    # ESTALE is the real handle lookup result after the host
                    # has accepted the mount, handle type, and permissions.
                    _capabilities[key]=True
                    return True
                if not retained:os.close(_mounts.pop(key))
                raise
            try:_capabilities[key]=os.fstat(probe).st_dev==info.st_dev
            finally:os.close(probe)
        return _capabilities[key]
    except (OSError,AttributeError):
        return False


def object_id(path,info,follow=True,descriptor=None):
    if not supported(path,info,descriptor):return info.st_ino
    data=(_read_handle(path,follow,descriptor) if descriptor is not None else
          _named_handle(os.fspath(path),info.st_dev,info.st_ino,info.st_ctime_ns,follow))
    return struct.unpack('<Q',data)[0]


def capabilities(path,info=None,descriptor=None):
    return PATH_FROM_ID|PERSISTENT_IDS|IDS_64BIT if supported(path,info,descriptor) else 0


def _roots(kernel):
    roots=list(kernel.file_roots[0]) if getattr(kernel,'file_roots',None) else []
    roots.extend(getattr(kernel,'inherited_bundles',()))
    if getattr(kernel,'file_roots',None) and kernel.file_roots[1]:roots.append(kernel.file_roots[1])
    if getattr(kernel,'writable_root',None):roots.insert(0,kernel.writable_root)
    if getattr(kernel,'main_path',None):roots.append(os.path.dirname(kernel.main_path))
    return tuple(dict.fromkeys(os.path.realpath(root) for root in roots))


def guest_path(kernel,host,symlink=False):
    """Reverse only admitted roots, then recheck overlays and symlink policy."""
    from arm64_file_metadata import lookup
    # Never retry a hidden layer entry under its physical loader alias.
    # Only explicitly admitted bundles/executable names have literal paths.
    roots=list(kernel.file_roots[0]) if kernel.file_roots else []
    if getattr(kernel,'writable_root',None):roots.insert(0,kernel.writable_root)
    candidates=[]
    for folder in roots:
        root=os.path.realpath(folder)
        if host==root:candidates.append('/')
        elif host.startswith(root.rstrip('/')+'/'):candidates.append('/'+os.path.relpath(host,root))
    if (any(host==b or host.startswith(b+'/') for b in kernel.view_bundles()) or
            host==getattr(kernel,'main_path',None)):
        candidates.append(host)
    for guest in dict.fromkeys(candidates):
        try:path,visible,info=lookup(kernel,guest,symlink)
        except OSError:continue
        if visible==host and stat.S_ISLNK(info.st_mode)==symlink:return path
    raise OSError(errno.EACCES,'File ID resolves outside this guest view')


def resolve(kernel,fsid,identity):
    if not enabled():raise OSError(errno.EOPNOTSUPP,'Generational file identities are not enabled')
    if len(fsid)!=2 or fsid[1]:raise OSError(errno.ENOENT,'Unknown guest filesystem')
    # CoreServices uses the reserved volume root ID even when the backing
    # directory has its own generation handle. Never open host inode 2.
    if identity==2:
        root=kernel.host_path('/')
        if not root:raise OSError(errno.EACCES,'No admitted volume root')
        info=os.stat(root)
        if not stat.S_ISDIR(info.st_mode) or info.st_dev&0x7fffffff!=fsid[0]:
            raise OSError(errno.ENOENT,'Unknown guest filesystem')
        if not supported(root,info):raise OSError(errno.EOPNOTSUPP,'File IDs unavailable')
        return '/',root
    for root in _roots(kernel):
        try:
            info=os.stat(root)
            if info.st_dev&0x7fffffff!=fsid[0] or not supported(root,info):continue
            descriptor=_open(_mount(root,info.st_dev),identity)
            try:
                actual=os.fstat(descriptor)
                if actual.st_dev!=info.st_dev or not actual.st_nlink:raise OSError(errno.ESTALE,'Stale file handle')
                named=os.readlink(f'/proc/self/fd/{descriptor}')
                symlink=stat.S_ISLNK(actual.st_mode)
                host=os.path.join(os.path.realpath(os.path.dirname(named)),os.path.basename(named)) if symlink else os.path.realpath(named)
                path=guest_path(kernel,host,symlink)
                # Admission must still name the same generation after resolving the path.
                current=os.stat(host,follow_symlinks=False)
                if object_id(host,current,False)!=identity:raise OSError(errno.ESTALE,'File changed during ID lookup')
                return path,host
            finally:os.close(descriptor)
        except FileNotFoundError:continue
    raise OSError(errno.ENOENT,'Unknown guest filesystem')


def syscall(kernel,number,args,event):
    if number not in (217,427) or not enabled():return None
    if number==217 and args[4]&~0x280:return 0,22 # FSOPT_NOFIRMLINKPATH / FSOPT_ISREALFSID
    buffer,size,fsid_pointer,identity=args[:4]
    if not 0<size<=8192:return 0,22 # XNU MAXLONGPATHLEN.
    try:
        try:fsid=struct.unpack('<2I',bytes(kernel.read(fsid_pointer,8)))
        except Exception as error:
            if type(error).__name__=='UcError' or isinstance(error,struct.error) or isinstance(error,ValueError) and str(error).startswith('Unmapped guest memory read'):return 0,14
            raise
        event.update(fsid=list(fsid),objid=identity)
        path,_=resolve(kernel,fsid,identity)
        data=os.fsencode(path)+b'\0'
        if len(data)>size:return 0,63 # ENAMETOOLONG
        if not kernel.writable_pointer(buffer,len(data)):return 0,14
        kernel.machine.mem_write(buffer,data)
        event['path']=path
        return len(data),0 # XNU fsgetpath copies/returns the length including the terminator.
    except OSError as error:
        return 0,{errno.ESTALE:70,errno.EOPNOTSUPP:45,errno.ENAMETOOLONG:63}.get(error.errno,error.errno)
