"""Offline-built decoder output privately mapped from verified immutable artifacts.

No Apple input is modified. Files contain exactly Cache.page's existing output.
Every guest mapping remains MAP_PRIVATE; guest writes never change the artifact.
Artifacts must remain immutable, as must the existing raw shared-cache inputs.
"""
import fcntl,hashlib,json,os,stat,sys
from pathlib import Path

VERSION=2
MAX_BYTES=4*1024**3
CHUNK_BYTES=1024*1024
_FILE_BACKINGS={}
_VERIFIED_CHUNKS={}

def digest(data):return hashlib.sha256(data).hexdigest()
def file_id(info):return [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns]
def source_files(cache):
    files=list(cache.files)
    if getattr(cache,'host',None) is not None:files+=list(cache.host.files)
    return files
def signature(cache,unsigned_auth):
    import dyld_cache
    import arm64_cache_headers
    source=arm64_cache_headers.implementation_source
    sources=[source(sys.modules[__name__]),source(dyld_cache),source(arm64_cache_headers)]
    if type(cache).__module__!='dyld_cache':sources.append(source(sys.modules[type(cache).__module__]))
    return dict(version=VERSION,kind=type(cache).__name__,unsigned_auth=bool(unsigned_auth),
        implementation=[digest(p.read_bytes()) for p in sources],
        inputs=[dict(path=os.path.realpath(f.name),identity=file_id(os.fstat(f.fileno()))) for f in source_files(cache)],
        mappings=[dict(address=m.address,size=m.size,offset=m.file_offset,protection=m.protection,flags=m.flags,
                       unit=m.slide.page_size if m.slide else 4096,slid=bool(m.slide),host_start=getattr(m,'host_start',None)) for m in cache.mappings],
        patches=digest(json.dumps(getattr(cache,'sim_patches',{}),sort_keys=True,separators=(',',':')).encode()))
def key_for(sig):return digest(json.dumps(sig,sort_keys=True,separators=(',',':')).encode())
def secure_directory(path):
    value=path.lstat()
    if not stat.S_ISDIR(value.st_mode) or value.st_uid!=os.geteuid() or value.st_mode&0o077:raise ValueError('Decoded-cache directory ownership/mode is invalid')
def open_verified(path,expected_size=None):
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    value=os.fstat(fd)
    if not stat.S_ISREG(value.st_mode) or value.st_uid!=os.geteuid() or value.st_mode&0o222 or (expected_size is not None and value.st_size!=expected_size):
        os.close(fd);raise ValueError('Decoded-cache file ownership/mode/size is invalid')
    return fd

class Backing:
    def __init__(self,cache,root,unsigned_auth):
        self.cache=cache;self.sig=signature(cache,unsigned_auth);self.key=key_for(self.sig);root=Path(root)
        if not root.is_absolute():raise ValueError('Decoded-cache root must be absolute')
        secure_directory(root);self.folder=root/self.key;secure_directory(self.folder)
        fd=open_verified(self.folder/'manifest.json')
        try:
            size=os.fstat(fd).st_size
            if size>2*1024*1024:raise ValueError('Decoded-cache manifest exceeds bounds')
            meta=json.loads(os.pread(fd,size,0))
        finally:os.close(fd)
        if meta.get('signature')!=self.sig:raise ValueError('Decoded-cache signature does not match the current inputs')
        self.entries=meta['entries']
        expected={str(m.address):(m.size,m.slide.page_size) for m in cache.mappings if m.slide}
        if set(self.entries)!=set(expected):raise ValueError('Decoded-cache mapping inventory disagrees with cache')
        for name,(size,unit) in expected.items():
            e=self.entries[name]
            hashes=[e.get('sha256'),*e.get('chunks',[])]
            if (unit<=0 or CHUNK_BYTES%unit or e['size']!=size or e['unit']!=unit or e['file']!=f'{int(name):x}.bin'
                or e.get('chunk_bytes')!=CHUNK_BYTES or len(e.get('chunks',[]))!=(size+CHUNK_BYTES-1)//CHUNK_BYTES
                or any(not isinstance(h,str) or len(h)!=64 or any(c not in '0123456789abcdef' for c in h) for h in hashes)):
                raise ValueError('Decoded-cache mapping metadata is invalid')
        self.sources=source_files(cache)
    def unchanged(self):
        for f,e in zip(self.sources,self.sig['inputs']):
            if file_id(os.fstat(f.fileno()))!=e['identity']:raise ValueError('Decoded-cache source changed after verification')
    def descriptor(self,mapping,offset=0,size=None):
        """Verify every chunk covering a requested view; omitted size verifies the full file."""
        self.unchanged();e=self.entries.get(str(mapping.address))
        if e is None or e['size']!=mapping.size:raise ValueError('Decoded-cache mapping is unavailable')
        whole=size is None
        if whole:size=mapping.size
        if offset<0 or size<=0 or offset+size>mapping.size or (whole and offset):raise ValueError('Decoded-cache verification range exceeds mapping bounds')
        key=(self.key,mapping.address)
        existing=_FILE_BACKINGS.get(key)
        if existing is None and len(_FILE_BACKINGS)>=256:raise ValueError('Decoded-cache descriptor inventory exceeds bounds')
        source=existing[0] if existing is not None else open_verified(self.folder/e['file'],e['size'])
        publish=False
        try:
            before=file_id(os.fstat(source))
            if existing is not None and before!=existing[1]:raise ValueError('Decoded-cache data changed after verification')
            verified=_VERIFIED_CHUNKS.get(key,set()) if existing is not None else set()
            wanted=range(offset//CHUNK_BYTES,(offset+size-1)//CHUNK_BYTES+1)
            checked=set();h=hashlib.sha256() if whole else None
            for index in wanted:
                if not whole and index in verified:continue
                start=index*CHUNK_BYTES;length=min(CHUNK_BYTES,e['size']-start)
                block=os.pread(source,length,start)
                if len(block)!=length or digest(block)!=e['chunks'][index]:raise ValueError('Decoded-cache data hash/identity changed')
                if h is not None:h.update(block)
                checked.add(index)
            if (h is not None and h.hexdigest()!=e['sha256']) or file_id(os.fstat(source))!=before:
                raise ValueError('Decoded-cache data hash/identity changed')
            self.unchanged()
            if existing is None:_FILE_BACKINGS[key]=(source,before)
            _VERIFIED_CHUNKS[key]=verified|checked;publish=True
            return source
        finally:
            if existing is None and not publish:os.close(source)
    def map(self,mapping,offset,size):
        from arm64_memory import PrivateFileMapping
        if offset<0 or size<=0 or offset%4096 or size%4096 or offset+size>mapping.size:raise ValueError('Decoded-cache private view exceeds mapping bounds')
        return PrivateFileMapping(self.descriptor(mapping,offset,size),size,offset)

def build(cache,root,unsigned_auth=True):
    """Offline only. Build into a new namespace and publish after full completion."""
    import tempfile
    root=Path(root);root.mkdir(mode=0o700,parents=True,exist_ok=True);secure_directory(root);sig=signature(cache,unsigned_auth);key=key_for(sig);final=root/key
    if final.exists():return dict(key=key,folder=str(final),reused=True)
    mappings=[m for m in cache.mappings if m.slide]
    if sum(m.size for m in mappings)>MAX_BYTES:raise ValueError('Decoded-cache build exceeds the reviewed byte bound')
    folder=Path(tempfile.mkdtemp(prefix=key+'.building-',dir=root));entries={}
    for m in mappings:
        unit=m.slide.page_size
        if unit<=0 or CHUNK_BYTES%unit or m.size%unit:raise ValueError('Decoded-cache mapping is not page/chunk aligned')
        target=folder/f'{m.address:x}.bin';h=hashlib.sha256();chunks=[];chunk=hashlib.sha256();chunk_size=0
        with target.open('xb') as f:
            for index in range(m.size//unit):
                data=cache.page(m,index,unsigned_auth,{})
                if len(data)!=unit:raise ValueError('Cache decoder returned an unexpected page size')
                f.write(data);h.update(data);chunk.update(data);chunk_size+=len(data)
                if chunk_size==CHUNK_BYTES or (index+1)*unit==m.size:
                    chunks.append(chunk.hexdigest());chunk=hashlib.sha256();chunk_size=0
            f.flush();os.fsync(f.fileno())
        target.chmod(0o444);entries[str(m.address)]=dict(file=target.name,size=m.size,unit=unit,sha256=h.hexdigest(),chunk_bytes=CHUNK_BYTES,chunks=chunks)
    if signature(cache,unsigned_auth)!=sig:raise ValueError('Cache inputs changed during the offline build')
    meta=folder/'manifest.json';meta.write_text(json.dumps(dict(signature=sig,entries=entries),sort_keys=True));meta.chmod(0o444);folder.rename(final)
    return dict(key=key,folder=str(final),reused=False,mappings=len(mappings),bytes=sum(m.size for m in mappings))
