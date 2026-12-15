"""Optional offline-packed copies of actual cache Mach-O headers and commands.

No guest memory or metadata is invented. Cache inputs and artifacts must remain
immutable. The ordinary parser consumes exactly the original byte strings.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys

MAX_DATA=256*1024*1024
MAX_MANIFEST=4*1024*1024
_OPEN={}

def identity(info):return [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns]
def digest(data):return hashlib.sha256(data).hexdigest()
def sources(cache):return list(cache.files)+list(getattr(getattr(cache,'host',None),'files',()))
def implementation_source(module):
    """Use the same parser source for offline and source-verified Cython runs."""
    path=Path(module.__file__)
    if path.suffix=='.py':return path
    from arm64_cython import source_dir
    return Path(source_dir())/(module.__name__+'.py')
def signature(cache):
    import dyld_cache
    implementation=[implementation_source(sys.modules[__name__]),implementation_source(dyld_cache)]
    if type(cache).__module__!='dyld_cache':implementation.append(implementation_source(sys.modules[type(cache).__module__]))
    return dict(version=1,kind=type(cache).__name__,implementation=[digest(path.read_bytes()) for path in implementation],
        inputs=[dict(path=os.path.realpath(file.name),identity=identity(os.fstat(file.fileno()))) for file in sources(cache)])
def key_for(value):return digest(json.dumps(value,sort_keys=True,separators=(',',':')).encode())
def owned_directory(path):
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError('Header-cache directory ownership/mode is invalid')
def open_immutable(path,size=None):
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    info=os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o222
            or size is not None and info.st_size!=size):
        os.close(fd);raise ValueError('Header-cache file ownership/mode/size is invalid')
    return fd
def original_header(cache,address):
    header=cache.read(address,32)
    if len(header)!=32 or struct.unpack_from('<I',header)[0]!=0xfeedfacf:raise ValueError('Invalid cached Mach-O header')
    length=struct.unpack_from('<I',header,20)[0]
    if length>1024*1024:raise ValueError('Cached Mach-O commands exceed budget')
    return header,cache.read(address+32,length)


class Backing:
    def __init__(self,root,sig):
        self.sig=sig;self.key=key_for(sig);self._data=None;self._records={}
        root=Path(root)
        if not root.is_absolute():raise ValueError('Header-cache root must be absolute')
        owned_directory(root);folder=root/self.key;owned_directory(folder)
        fd=open_immutable(folder/'manifest.json')
        try:
            size=os.fstat(fd).st_size
            if not 0<size<=MAX_MANIFEST:raise ValueError('Header-cache manifest exceeds bounds')
            meta=json.loads(os.pread(fd,size,0))
        finally:os.close(fd)
        if meta.get('signature')!=sig:raise ValueError('Header-cache signature does not match current inputs')
        size=meta.get('size');entries=meta.get('entries')
        if type(size) is not int or not 0<size<=MAX_DATA or not isinstance(entries,dict) or len(entries)>65536:
            raise ValueError('Header-cache inventory exceeds bounds')
        for address,entry in entries.items():
            if (not address.isdecimal() or not isinstance(entry,list) or len(entry)!=2 or
                    any(type(value) is not int for value in entry)):
                raise ValueError('Invalid header-cache record')
            offset,length=entry
            if offset<0 or not 32<=length<=1024*1024+32 or offset+length>size:
                raise ValueError('Header-cache record exceeds bounds')
        fd=open_immutable(folder/'headers.bin',size)
        try:
            before=identity(os.fstat(fd));data=os.pread(fd,size,0)
            if len(data)!=size or digest(data)!=meta.get('sha256') or identity(os.fstat(fd))!=before:
                raise ValueError('Header-cache data hash/identity changed')
            # A Python bytes snapshot cannot be changed by later file writes.
            # Forked children inherit these exact verified bytes and records.
            self._data=data;self.entries=entries
        finally:os.close(fd)
    def verify_inputs(self,cache):
        current=[identity(os.fstat(file.fileno())) for file in sources(cache)]
        if current!=[entry['identity'] for entry in self.sig['inputs']]:raise ValueError('Header-cache input changed after verification')
    def read(self,cache,address):
        if cache.__dict__.get('_checked_header_backing') is not self:self.verify_inputs(cache)
        if address in self._records:return self._records[address]
        entry=self.entries.get(str(address))
        if entry is None:return None
        offset,length=entry;header=self._data[offset:offset+32];commands=self._data[offset+32:offset+length]
        if struct.unpack_from('<II',header,16)[1]!=length-32:raise ValueError('Packed header command size disagrees with record')
        result=self._records[address]=header,commands
        return result
    def close(self):
        self._records.clear();self._data=None


def _backing(cache):
    root=os.environ.get('LUMENWING_CACHE_HEADERS_ROOT')
    if root and cache is not None:
        from dyld_cache import _raw_cache_decoder
        if _raw_cache_decoder(cache):
            if cache.__dict__.get('_header_backing_root')!=root:
                sig=signature(cache);key=(root,key_for(sig))
                if key not in _OPEN:
                    if len(_OPEN)>=8:raise ValueError('Header-cache open inventory exceeds bounds')
                    _OPEN[key]=Backing(root,sig)
                cache._header_backing_root=root;cache._header_backing=_OPEN[key]
            return cache._header_backing
    return None


@contextmanager
def checked_headers(cache):
    """Validate a static loading pass before any guest execution can begin."""
    backing=_backing(cache)
    if backing is None:yield;return
    backing.verify_inputs(cache);previous=cache.__dict__.get('_checked_header_backing')
    cache._checked_header_backing=backing
    try:yield
    finally:
        cache._checked_header_backing=previous
        backing.verify_inputs(cache)


def read_header(cache,address):
    backing=_backing(cache)
    if backing is not None:
        result=backing.read(cache,address)
        stats=cache.__dict__.setdefault('header_cache_stats',dict(hits=0,misses=0))
        stats['hits' if result is not None else 'misses']+=1
        if result is not None:return result
    return original_header(cache,address)


def build(cache,root):
    """Pack original bytes offline into a fresh, atomically published namespace."""
    import tempfile
    root=Path(root)
    if not root.is_absolute():raise ValueError('Header-cache root must be absolute')
    root.mkdir(mode=0o700,parents=True,exist_ok=True);owned_directory(root)
    sig=signature(cache);key=key_for(sig);final=root/key
    if final.exists():return dict(key=key,folder=str(final),reused=True)
    folder=Path(tempfile.mkdtemp(prefix=key+'.building-',dir=root));entries={};total=0;h=hashlib.sha256()
    with (folder/'headers.bin').open('xb') as file:
        for address in sorted(set(cache.images.values())):
            header,commands=original_header(cache,address);data=header+commands
            if total+len(data)>MAX_DATA:raise ValueError('Header-cache output exceeds storage bound')
            entries[str(address)]=[total,len(data)];file.write(data);h.update(data);total+=len(data)
        file.flush();os.fsync(file.fileno())
    if signature(cache)!=sig:raise ValueError('Header-cache inputs changed during build')
    meta=json.dumps(dict(signature=sig,size=total,sha256=h.hexdigest(),entries=entries),sort_keys=True)
    if len(meta.encode())>MAX_MANIFEST:raise ValueError('Header-cache manifest exceeds bounds')
    (folder/'headers.bin').chmod(0o444);(folder/'manifest.json').write_text(meta);(folder/'manifest.json').chmod(0o444)
    folder.rename(final)
    return dict(key=key,folder=str(final),reused=False,images=len(entries),bytes=total)
