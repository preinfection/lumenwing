"""Bounded reader/pager for modern ARM64e dyld shared caches.

Layouts follow Apple's dyld_cache_format.h and fixup-chains.h. Files stay on
disk; only requested pages are copied to the CPU emulator. This does not provide
Darwin services, execute image initializers, or authenticate PAC signatures.
Unsigned authentication-pointer decoding is an explicit experiment option.
"""
import bisect,os,struct,sys
from types import SimpleNamespace

MAX_READ=16*1024*1024
CATALOG_LIMIT=8*1024*1024
DISK_CATALOG_MIN_IMAGES=1024

def read_at(file,position,length,file_size=None):
    if file_size is None:file_size=os.fstat(file.fileno()).st_size
    if position<0 or length<0 or length>MAX_READ or position+length>file_size:
        raise ValueError('Shared-cache read exceeds file/buffer bounds')
    data=os.pread(file.fileno(),length,position) # no shared file offset: forked tasks hold the same open files
    if len(data)!=length: raise ValueError('Truncated shared-cache read')
    return data

VIEWS={}
def map_view(file):
    import mmap

    view=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ)
    VIEWS[file]=view
    return view

def view_at(file,position,length):
    """read_at through a read-only memory map of the whole file: millions of small reads avoid a stat, a seek and a read each."""
    view=VIEWS.get(file)
    if view is None: view=map_view(file)
    if position<0 or length<0 or length>MAX_READ or position+length>len(view):
        raise ValueError('Shared-cache read exceeds file/buffer bounds')
    return view[position:position+length]

def cstring(view,position):
    if position<0 or position>len(view):
        raise ValueError('Shared-cache read exceeds file/buffer bounds')
    end=view.find(b'\0',position,position+4096)
    if end<0: raise ValueError('Unterminated shared-cache string')
    return view[position:end].decode('utf8')


def alias_integer(data,position,end):
    if position<end:
        first=data[position]
        if first<128:return first,position+1
        if position+1<end:
            second=data[position+1]
            if second<128:return (first&127)|(second<<7),position+2
            if position+2<end:
                third=data[position+2]
                if third<128:return (first&127)|((second&127)<<7)|(third<<14),position+3
    value=0
    for shift in range(0,70,7):
        if position>=end:raise ValueError('Truncated dylibs trie integer')
        byte=data[position]; position+=1
        value|=(byte&127)<<shift
        if byte<128:
            if value>=1<<64:break
            return value,position
    raise ValueError('Oversized dylibs trie integer')


# The open files and mapping ranges remain task-local. Reuse catalog data only
# for the same file identities, with separate dictionaries for each caller.
_CATALOG_INDEX={}


def file_identity(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

def export_trie(data,base):
    """Return own exports plus named reexports; reject cycles and bad ranges."""
    from arm64_dyld import Cursor

    exports={}; reexports={}; pending=[(0,'',frozenset())]; visits=0
    while pending:
        offset,prefix,ancestors=pending.pop(); visits+=1
        if visits>131072 or len(prefix)>4096: raise ValueError('Export trie exceeds traversal budget')
        if offset in ancestors or offset>=len(data): raise ValueError('Cyclic/out-of-range export trie node')
        cursor=Cursor(data); cursor.pos=offset; size=cursor.leb(); terminal_end=cursor.pos+size
        if terminal_end>=len(data): raise ValueError('Export trie terminal exceeds bounds')
        if size:
            terminal=Cursor(data[cursor.pos:terminal_end]); flags=terminal.leb()
            if flags&8:
                ordinal=terminal.leb(); alias=terminal.string()
                reexports[prefix]=(ordinal,alias or prefix)
            else:
                value=terminal.leb(); kind=flags&3
                if kind not in (0,1,2): raise ValueError('Unknown export kind')
                resolver=terminal.leb() if flags&16 else None
                exports[prefix]=dict(address=value if kind==2 else base+value,flags=flags,resolver=resolver)
            if terminal.pos!=len(terminal.data): raise ValueError('Unexpected export terminal payload')
        cursor.pos=terminal_end; children=cursor.byte()
        for _ in range(children):
            edge=cursor.string(); child=cursor.leb()
            if not edge: raise ValueError('Empty export trie edge')
            pending.append((child,prefix+edge,ancestors|{offset}))
    return exports,reexports

def lookup8(key,level):
    """Bob Jenkins' lookup8, the hash behind dyld's ObjC selector tables."""
    MASK=(1<<64)-1
    def mix(a,b,c):
        a=(a-b-c)&MASK; a^=c>>43
        b=(b-c-a)&MASK; b^=(a<<9)&MASK
        c=(c-a-b)&MASK; c^=b>>8
        a=(a-b-c)&MASK; a^=c>>38
        b=(b-c-a)&MASK; b^=(a<<23)&MASK
        c=(c-a-b)&MASK; c^=b>>5
        a=(a-b-c)&MASK; a^=c>>35
        b=(b-c-a)&MASK; b^=(a<<49)&MASK
        c=(c-a-b)&MASK; c^=b>>11
        a=(a-b-c)&MASK; a^=c>>12
        b=(b-c-a)&MASK; b^=(a<<18)&MASK
        c=(c-a-b)&MASK; c^=b>>22
        return a,b,c
    a=b=level; c=0x9e3779b97f4a7c13; position=0; remaining=len(key)
    while remaining>=24:
        x,y,z=struct.unpack_from('<QQQ',key,position)
        a,b,c=mix((a+x)&MASK,(b+y)&MASK,(c+z)&MASK); position+=24; remaining-=24
    c=(c+len(key))&MASK
    tail=key[position:]
    # The low byte of c is reserved for the length, so its bytes start one position up.
    a=(a+int.from_bytes(tail[:8],'little'))&MASK
    b=(b+int.from_bytes(tail[8:16],'little'))&MASK
    c=(c+(int.from_bytes(tail[16:23],'little')<<8))&MASK
    return mix(a,b,c)[2]

class _NativeTrie:
    """wsl/native_trie (Rust, C ABI): the same walk as ExportTrie.walk_python, answer for answer and error for error. Opt-in with
    LUMENWING_NATIVE_TRIE=1 (library: LUMENWING_NATIVE_TRIE_LIB, else native_trie/target/release/liblumenwing_trie.so); a missing or
    wrong-version library leaves the Python walk in place. Measured need 2026-12-06: trie walks were ~7% of a whole Hello xcodebuild."""
    ERRORS={-1:'Symbol name exceeds lookup budget',-2:'Cyclic/out-of-range export trie node',-3:'Export lookup exceeds traversal budget',
            -4:'Export terminal exceeds bounds',-5:'Unknown export kind',-6:'Unexpected export terminal payload',-7:'Empty export edge',
            -8:'Ambiguous export trie edges',-9:'Truncated fixup opcode',-10:'Oversized fixup integer',-11:'Unterminated binding symbol',
            -12:'Invalid UTF-8 in export trie string',-13:'Invalid native trie arguments'}
    library=None;checked=False
    @classmethod
    def load(cls):
        if cls.checked:return cls.library
        cls.checked=True
        if os.environ.get('LUMENWING_NATIVE_TRIE')!='1':return None
        import ctypes
        path=os.environ.get('LUMENWING_NATIVE_TRIE_LIB') or os.path.join(os.environ.get('LUMENWING_SOURCE_DIR') or os.path.dirname(os.path.abspath(__file__)),'native_trie','target','release','liblumenwing_trie.so')
        try:library=ctypes.CDLL(path)
        except OSError:return None
        library.lw_trie_abi.restype=ctypes.c_uint32
        if library.lw_trie_abi()!=1:return None
        class Terminal(ctypes.Structure):
            _fields_=[('flags',ctypes.c_uint64),('value',ctypes.c_uint64),('has_resolver',ctypes.c_uint8),('resolver',ctypes.c_uint64),
                      ('reexport_ordinal',ctypes.c_uint64),('alias_offset',ctypes.c_uint64),('alias_length',ctypes.c_uint64)]
        library.lw_trie_lookup.argtypes=[ctypes.c_char_p,ctypes.c_size_t,ctypes.c_char_p,ctypes.c_size_t,ctypes.POINTER(Terminal)]
        library.lw_trie_lookup.restype=ctypes.c_int32
        library.Terminal=Terminal;cls.library=library
        return library

class ExportTrie:
    """Look up one symbol without expanding a large C++/Swift export table."""
    def __init__(self,data,base): self.data=data; self.base=base; self.answers={}
    def get(self,name):
        """An export table never changes, so each answer, including "absent", is walked once. Linking a large framework
        asks the same table the same names thousands of times. Callers only read the returned record."""
        try: return self.answers[name]
        except KeyError: pass
        record=self.answers[name]=self.walk(name)
        return record
    def walk(self,name):
        library=_NativeTrie.load()
        if library is None:return self.walk_python(name)
        data=self.__dict__.get('native_bytes')
        if data is None:data=self.native_bytes=bytes(self.data) # one copy per table (a memoryview otherwise), read in place by Rust
        encoded=name.encode('utf8');out=library.Terminal()
        code=library.lw_trie_lookup(data,len(data),encoded,len(encoded),out)
        if code==0:return None
        if code<0:raise ValueError(_NativeTrie.ERRORS.get(code,f'Native export trie error {code}')) # Python's walk raises ValueError (or its UnicodeDecodeError subclass) here too
        if out.flags&8:
            alias=data[out.alias_offset:out.alias_offset+out.alias_length].decode('utf8') if out.alias_length else ''
            return dict(flags=out.flags,reexport=(out.reexport_ordinal,alias or name))
        return dict(flags=out.flags,address=out.value if out.flags&3==2 else self.base+out.value,resolver=out.resolver if out.has_resolver else None)
    def walk_python(self,name):
        from arm64_dyld import Cursor

        offset=0; consumed=0; seen=set()
        if len(name)>65536: raise ValueError('Symbol name exceeds lookup budget')
        while True:
            if offset in seen or offset>=len(self.data): raise ValueError('Cyclic/out-of-range export trie node')
            seen.add(offset)
            if len(seen)>65536: raise ValueError('Export lookup exceeds traversal budget')
            cursor=Cursor(self.data); cursor.pos=offset; size=cursor.leb(); end=cursor.pos+size
            if end>=len(self.data): raise ValueError('Export terminal exceeds bounds')
            if consumed==len(name) and size:
                terminal=Cursor(self.data[cursor.pos:end]); flags=terminal.leb()
                if flags&8:
                    ordinal=terminal.leb(); alias=terminal.string(); record=dict(flags=flags,reexport=(ordinal,alias or name))
                else:
                    value=terminal.leb(); kind=flags&3
                    if kind not in (0,1,2): raise ValueError('Unknown export kind')
                    resolver=terminal.leb() if flags&16 else None
                    record=dict(flags=flags,address=value if kind==2 else self.base+value,resolver=resolver)
                if terminal.pos!=len(terminal.data): raise ValueError('Unexpected export terminal payload')
                return record
            cursor.pos=end; count=cursor.byte(); match=None
            for _ in range(count):
                edge=cursor.string(); child=cursor.leb()
                if not edge: raise ValueError('Empty export edge')
                if name.startswith(edge,consumed):
                    if match is not None: raise ValueError('Ambiguous export trie edges')
                    match=(child,consumed+len(edge))
            if match is None: return None
            offset,consumed=match

class DeferredExportTrie(ExportTrie):
    """Validate an immutable cache span now; copy its bytes on first lookup."""
    def __init__(self,cache,address,size,base):
        self.base=base;self.answers={};self._data=None;self._parts=[]
        def collect(file,position,length):
            view=VIEWS.get(file)
            if view is None:view=map_view(file)
            if position<0 or length<0 or length>MAX_READ or position+length>len(view):
                raise ValueError('Shared-cache read exceeds file/buffer bounds')
            self._parts.append((file,view,position,length,file_identity(os.fstat(file.fileno()))))
            return b''
        try:Cache.read(cache,address,size,reader=collect)
        except ValueError as error:
            host=getattr(cache,'host',None)
            if host is None or 'outside shared-cache mappings' not in str(error):raise
            # SimHostCache.read uses the host cache for unslid __LINKEDIT.
            self._parts=[];Cache.read(host,address,size,reader=collect)
    @property
    def data(self):
        if self._data is None:
            try:
                for file,view,position,length,identity in self._parts:
                    if file_identity(os.fstat(file.fileno()))!=identity:raise ValueError('Cached export source changed before lookup')
                data=b''.join(view[position:position+length] for file,view,position,length,identity in self._parts)
                for file,view,position,length,identity in self._parts:
                    if file_identity(os.fstat(file.fileno()))!=identity:raise ValueError('Cached export source changed during lookup')
            except OSError as error:
                raise ValueError('Cached export source is unavailable') from error
            self._data=data;self._parts=[]
        return self._data


class SwiftHashTable:
    """dyld's common/OptimizerSwift.h SwiftHashTable: a perfect hash over two key parts, in the cache's read-only data."""
    # LUMENWING_SWIFT_ANSWERS=1: conformance answers already read from this table, which cannot change. Whether an answer's image is loaded can
    # change, so the bridge still asks that every time. Measured 2026-12-13: SWBBuildService asks 215,313 times in one unchanged Hello build.
    answers=None
    def __init__(self,cache,address):
        self.cache=cache; self.address=address
        self.capacity,self.occupied,self.shift,self.mask,self.sentinel_target,self.rounded,self.salt=struct.unpack('<6IQ',cache.read(address,32))
        self.tab=address+32+1024; self.checks=self.tab+self.rounded; self.targets=self.checks+self.capacity
        if os.environ.get('LUMENWING_SWIFT_ANSWERS')=='1': self.answers={}
    def index(self,first,second):
        value=lookup8(first,self.salt)^lookup8(second,self.salt)
        low=0 if self.shift==64 else (value>>self.shift)&0xffffffff
        tab=self.cache.read(self.tab+(value&self.mask),1)[0]
        return low^struct.unpack('<I',self.cache.read(self.address+32+tab*4,4))[0]
    def target(self,index):
        return struct.unpack('<I',self.cache.read(self.targets+index*4,4))[0]
    def check(self,index): return self.cache.read(self.checks+index,1)[0]
    def find(self,first,second,check,matches):
        """The entry address for this key, or None. Same order as getIndex: check byte, sentinel, then the full comparison."""
        index=self.index(first,second)
        if index>=self.capacity or self.check(index)!=check: return None
        target=self.target(index)
        if target==0xffffffff: return None
        entry=self.address+target
        return entry if matches(entry) else None
    def find_pointers(self,offsets):
        """PointerHashTableBuilderKey: the cache offset stored for this list of cache offsets, or None."""
        count=len(offsets); keys=struct.pack(f'<{count}Q',*offsets)
        def matches(entry):
            where,stored=struct.unpack('<II',self.cache.read(entry,8))
            return stored==count and self.cache.read(self.address+where,count*8)==keys
        entry=self.find(struct.pack('<I',count),keys,((offsets[0]&7)<<5)|(count&0x1f),matches)
        return None if entry is None else struct.unpack('<Q',self.cache.read(entry+8,8))[0]&((1<<63)-1)
    def find_conformances(self,key,protocol):
        """Type and metadata keys: (cache offset, ObjC image index) for this conformance and any duplicates after it."""
        # A type or protocol outside the shared cache has a negative cache offset: the cache's
        # precomputed table cannot hold it, so there is nothing to find (asker: familycircled).
        if not (0<=key<1<<64 and 0<=protocol<1<<64):return []
        packed=struct.pack('<QQ',key,protocol)
        if self.answers is not None and packed in self.answers: return list(self.answers[packed]) # a copy: the caller may change its list
        entry=self.find(packed[:8],packed[8:],((key&7)<<5)|16,lambda at:self.cache.read(at,16)==packed)
        found=self.conformance_entries(entry)
        if self.answers is not None:
            if len(self.answers)>=65536: self.answers.clear() # bounded: a forgotten answer is only read again
            self.answers[packed]=tuple(found)
        return found
    def find_foreign(self,name,protocol):
        def matches(entry):
            raw,stored=struct.unpack('<QQ',self.cache.read(entry,16))
            return stored==protocol and raw>>48==len(name) and self.cache.read(self.cache.base+(raw&((1<<48)-1)),len(name))==name
        entry=self.find(name,struct.pack('<Q',protocol),((name[0]&7)<<5)|(len(name)&0x1f),matches) if name else None
        return self.conformance_entries(entry)
    def conformance_entries(self,entry):
        found=[]
        while entry is not None:
            raw=struct.unpack('<Q',self.cache.read(entry+16,8))[0] # nextIsDuplicate:1, offset:47, ObjC index:16.
            found.append(((raw>>1)&((1<<47)-1),raw>>48))
            entry=entry+24 if raw&1 else None
        return found

class Cache:
    def __init__(self,path,*,persistent_index=True):
        self._path=os.path.realpath(os.fsdecode(path)); self.files=[]; self.mappings=[]; self.images={}; self.loaded_images={}
        self._file_identities=[]
        try:
            main,header=self.open_file(self._path)
            if len(header)<456: raise ValueError('Only modern shared-cache headers are supported')
            self.base,self.region_size=struct.unpack_from('<QQ',header,224)
            self.new_format_tlvs=bool(struct.unpack_from('<I',header,220)[0]&(1<<12))
            version=struct.unpack_from('<I',header,364)[0]
            self.os_version=f'{version>>16}.{(version>>8)&255}.{version&255}'
            sub_offset,sub_count=struct.unpack_from('<II',header,392)
            if sub_count>256: raise ValueError('Too many shared-cache subfiles')
            entries=read_at(main,sub_offset,sub_count*56)
            for index in range(sub_count):
                uuid=entries[index*56:index*56+16]
                suffix=entries[index*56+24:index*56+56].split(b'\0',1)[0].decode('ascii')
                if not suffix.startswith('.') or not suffix or any(c not in '.-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ' for c in suffix):
                    raise ValueError('Unsafe shared-cache subfile suffix')
                file,h=self.open_file(self._path+suffix)
                if h[88:104]!=uuid: raise ValueError('Shared-cache subfile UUID mismatch')
            self.mappings.sort(key=lambda item:item.address); self.starts=[item.address for item in self.mappings]
            for first,second in zip(self.mappings,self.mappings[1:]):
                if first.address+first.size>second.address: raise ValueError('Shared-cache mappings overlap')
            self.selector_base=None; self.objc_opt_version=0; self.objc_images=[]; self.active_images=set(); self.objc_tables={}
            if len(header)>=480:
                objc_offset,objc_size=struct.unpack_from('<QQ',header,464)
                if objc_offset and objc_size>=56:
                    opts=Cache.read(self,self.base+objc_offset,56,reader=read_at); version=struct.unpack_from('<I',opts)[0]
                    self.objc_opt_version=version
                    self.objc_tables={label:self.base+value for label,value in zip(('headerInfoRO','headerInfoRW','selectors','classes','protocols'),struct.unpack_from('<5Q',opts,8)) if value}
                    if version not in (1,2,3,4): raise ValueError('Unknown cache Objective-C optimization header version')
                    relative=struct.unpack_from('<Q',opts,48)[0]
                    if relative: self.selector_base=self.base+relative
                    ro_offset=struct.unpack_from('<Q',opts,8)[0]
                    if ro_offset:
                        ro=self.base+ro_offset; count,stride=struct.unpack('<II',Cache.read(self,ro,8,reader=read_at))
                        if count>32768 or stride not in (16,24): raise ValueError('Unknown Objective-C image-index table layout')
                        table=Cache.read(self,ro+8,count*stride,reader=read_at)
                        self.objc_images=[ro+8+i*stride+struct.unpack_from('<q',table,i*stride)[0] for i in range(count)]
            self.load_catalog(main,header,persistent_index)
        except Exception:
            self.close(); raise

    @property
    def path(self):
        if '_path' not in self.__dict__:return self.__dict__['path'] # An instance inherited before a live source reload.
        from pathlib import Path
        return Path(self._path)

    def load_catalog(self,file,header,persistent_index):
        key=tuple(self._file_identities)
        cached=_CATALOG_INDEX.get(key)
        if cached is None:
            image_count=struct.unpack_from('<I',header,452)[0]
            path=self.catalog_path(key[0]) if persistent_index and image_count>=DISK_CATALOG_MIN_IMAGES else None
            cached=self.read_catalog(path,key) if path else None
            if cached is None:
                self.images=self.read_images(file,header)
                cached=(self.images,self.read_aliases(header,tuple(self.images)))
                if path and key==tuple(file_identity(os.fstat(f.fileno())) for f in self.files):
                    self.write_catalog(path,key,cached)
            if len(_CATALOG_INDEX)>=4:_CATALOG_INDEX.clear()
            _CATALOG_INDEX[key]=cached
        self.images,self.aliases=(entries.copy() for entries in cached)

    @staticmethod
    def catalog_path(identity):
        if not sys.platform.startswith('linux'):return None
        import stat
        directory=os.path.join(os.environ.get('TMPDIR') or '/tmp',f'macrun-cache-catalog-{os.getuid()}')
        try:
            os.makedirs(directory,mode=0o700,exist_ok=True)
            info=os.lstat(directory)
        except OSError:
            return None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:return None
        return os.path.join(directory,f'catalog-v1-{identity[0]}-{identity[1]}')

    @staticmethod
    def read_catalog(path,key):
        import marshal
        try:
            with open(path,'rb') as stream:
                data=stream.read(CATALOG_LIMIT+1)
            if len(data)<=CATALOG_LIMIT:
                identity,images,aliases=marshal.loads(data)
                if identity==key and isinstance(images,dict) and isinstance(aliases,dict):
                    return images,aliases
        except (OSError,EOFError,ValueError,TypeError,RecursionError):
            pass
        return None

    @staticmethod
    def write_catalog(path,key,catalog):
        import marshal
        data=marshal.dumps((key,*catalog))
        if len(data)>CATALOG_LIMIT:return
        partial=f'{path}.{os.getpid()}.tmp'
        try:
            descriptor=os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except OSError:
            return
        try:
            with os.fdopen(descriptor,'wb') as stream:stream.write(data)
            os.replace(partial,path)
        except OSError:
            try:os.unlink(partial)
            except OSError:pass

    def read_images(self,file,header):
        image_offset,image_count=struct.unpack_from('<II',header,448)
        if image_count>32768:raise ValueError('Shared-cache image count exceeds budget')
        entries=read_at(file,image_offset,image_count*32)
        names=VIEWS.get(file) or map_view(file)
        images={}; low=high=0
        for address,_,_,path_offset,_ in struct.iter_unpack('<QQQII',entries):
            name=cstring(names,path_offset)
            if not name.startswith('/'):raise ValueError('Cached image path is not absolute')
            if not low<=address<high:
                mapping=self.mapping(address)
                low,high=mapping.address,mapping.address+mapping.size
            images[name]=address
        return images

    def open_file(self,path):
        file=open(path,'rb'); self.files.append(file)
        info=os.fstat(file.fileno()); file_size=info.st_size
        self._file_identities.append(file_identity(info))
        initial=read_at(file,0,min(file_size,4096),file_size)
        if len(initial)<24:raise ValueError('Shared-cache read exceeds file/buffer bounds')
        prefix=initial[:24]
        # arm64e: the Mac's cache. Plain arm64: a simulator runtime's prebuilt dyld_sim_shared_cache_arm64 (iOS 27.2, read 2026-11-30), which has
        # no slide info at all, so its pages are the file's bytes and need no pointer decoding.
        if not (prefix[:16].startswith(b'dyld_v1  arm64e') or prefix[:16]==b'dyld_v1   arm64'+bytes(1)): raise ValueError('Expected an ARM64e or ARM64 dyld shared cache')
        header_size=struct.unpack_from('<I',prefix,16)[0]
        if header_size<456 or header_size>65536: raise ValueError('Unsupported shared-cache header size')
        header=initial[:header_size] if header_size<=len(initial) else read_at(file,0,header_size,file_size)
        offset,count=struct.unpack_from('<II',header,312)
        if count>128: raise ValueError('Too many mappings in shared-cache subfile')
        end=offset+count*56
        entries=initial[offset:end] if end<=len(initial) else read_at(file,offset,count*56,file_size)
        for address,size,file_offset,slide_offset,slide_size,flags,maxprot,prot in struct.iter_unpack('<QQQQQQII',entries):
            if address%4096 or size%4096 or file_offset%4096 or file_offset+size>file_size:
                raise ValueError('Invalid shared-cache mapping range')
            mapping=SimpleNamespace(address=address,size=size,file_offset=file_offset,file=file,flags=flags,protection=prot,slide=None)
            if slide_size:
                if slide_size>8*1024*1024: raise ValueError('Slide metadata exceeds budget')
                data=read_at(file,slide_offset,slide_size,file_size)
                if len(data)<24: raise ValueError('Truncated cache slide-info header')
                version,page_size,pages,value_add=struct.unpack_from('<III4xQ',data)
                if version!=5 or page_size not in (4096,16384): raise ValueError('Only cache slide-info version 5 is implemented')
                if pages*page_size!=size or 24+pages*2>len(data): raise ValueError('Invalid cache slide-info page count')
                starts=memoryview(data)[24:24+pages*2].cast('H') if sys.byteorder=='little' else struct.unpack_from(f'<{pages}H',data,24)
                mapping.slide=SimpleNamespace(page_size=page_size,value_add=value_add,starts=starts)
            self.mappings.append(mapping)
        return file,header
    def close(self):
        for file in self.files:
            # mmap keeps a duplicate descriptor even after the file closes.
            # Release the reader's view when this image retires across exec.
            view=VIEWS.pop(file,None)
            if view is not None:view.close()
            file.close()
        self.files=[]
    def __enter__(self): return self
    def __exit__(self,*_): self.close()
    def mapping(self,address):
        index=bisect.bisect_right(self.starts,address)-1
        if index<0: raise ValueError(f'Address is outside shared-cache mappings: {address:#x}')
        mapping=self.mappings[index]
        if address>=mapping.address+mapping.size: raise ValueError(f'Address is outside shared-cache mappings: {address:#x}')
        return mapping
    def read(self,address,size,*,reader=view_at):
        if size<0 or size>MAX_READ: raise ValueError('Shared-cache VM read exceeds buffer budget')
        if not size:return b''
        mapping=self.mapping(address); length=min(size,mapping.address+mapping.size-address)
        first=reader(mapping.file,mapping.file_offset+address-mapping.address,length)
        if length==size:return first
        result=bytearray(first); address+=length; size-=length
        while size:
            mapping=self.mapping(address); length=min(size,mapping.address+mapping.size-address)
            result+=reader(mapping.file,mapping.file_offset+address-mapping.address,length)
            address+=length; size-=length
        return bytes(result)
    def page(self,mapping,index,unsigned_auth=False,aliases=None):
        slide=mapping.slide
        unit=slide.page_size if slide else 4096
        if index<0 or (index+1)*unit>mapping.size: raise ValueError('Cache page exceeds mapping')
        data=self.read(mapping.address+index*unit,unit)
        if slide is None:return data
        offset=slide.starts[index]
        if offset==65535:return data
        if offset&7:raise ValueError('Invalid slide-info chain')
        data=bytearray(data)
        words=memoryview(data).cast('Q') if sys.byteorder=='little' else None
        slot=offset//8; limit=unit//8; value_add=slide.value_add
        translate=aliases if callable(aliases) else None
        while slot<limit:
            raw=words[slot] if words is not None else struct.unpack_from('<Q',data,slot*8)[0]
            delta=(raw>>52)&2047
            if raw>>63 and not unsigned_auth:raise ValueError('Authenticated cache pointers require explicit unsigned-emulation mode')
            target=value_add+(raw&((1<<34)-1))
            if not raw>>63:target|=((raw>>34)&255)<<56
            if translate:target=translate(target) # A simulator's host-library translation (sim_cache).
            elif aliases:target=aliases.get(target,target)
            if words is not None:
                try:words[slot]=target
                except (TypeError,ValueError) as error:raise struct.error(str(error)) from error
            else:struct.pack_into('<Q',data,slot*8,target)
            if not delta:return bytes(data)
            slot+=delta
        raise ValueError('Invalid slide-info chain')
    def read_aliases(self,header,names):
        # dyld resolves install names through header.dylibsTrie (offset 264), which also
        # holds alias paths (e.g. /usr/lib/libimg4.dylib -> /usr/lib/libimage4.dylib)
        # that are absent from images[]. Returns {alias: canonical image path}.
        aliases={}
        trie_address,trie_size=struct.unpack_from('<QQ',header,264)
        if not trie_address and not trie_size: return aliases
        if not trie_address or not trie_size: raise ValueError('Incomplete shared-cache dylibs trie range')
        if trie_size>16*1024*1024: raise ValueError('Shared-cache dylibs trie exceeds budget')
        data=self.read(trie_address,trie_size)
        records=None
        if 4096<=trie_size<=2*1024*1024:
            from arm64_cache_trie import records as native_records
            records=native_records(data,len(names))
        if records is None:
            records=self.alias_records(data,len(names))
        for prefix,index in records:
            canonical=names[index]
            if prefix==canonical:continue
            if prefix in self.images:raise ValueError('Dylibs trie conflicts with canonical image')
            if aliases.setdefault(prefix,canonical)!=canonical:raise ValueError('Conflicting dylibs trie aliases')
        return aliases

    @staticmethod
    def alias_records(data,names_count):
        data_end=len(data)
        stack=[(0,'',frozenset())]; visits=0
        while stack:
            offset,prefix,ancestors=stack.pop(); visits+=1
            if visits>131072 or len(prefix)>4096: raise ValueError('Dylibs trie exceeds traversal budget')
            if offset in ancestors or offset>=data_end:
                raise ValueError('Cyclic/out-of-range dylibs trie node')
            size=data[offset]; position=offset+1
            if size>=128:size,position=alias_integer(data,offset,data_end)
            end=position+size
            if end>=data_end: raise ValueError('Dylibs trie terminal exceeds bounds')
            if size:
                index=data[position]; position+=1
                if index>=128:index,position=alias_integer(data,position-1,end)
                if position!=end: raise ValueError('Unexpected dylibs trie terminal payload')
                if index>=names_count:raise ValueError('Dylibs trie index out of range')
                if prefix.startswith('/'):yield prefix,index
            count=data[end]; position=end+1
            if count:
                ancestors=ancestors|{offset}
                for _ in range(count):
                    edge_end=data.find(b'\0',position)
                    if edge_end<0:raise ValueError('Unterminated dylibs trie edge')
                    if edge_end==position:raise ValueError('Empty dylibs trie edge')
                    edge=data[position:edge_end].decode('utf8')
                    child,position=alias_integer(data,edge_end+1,data_end)
                    stack.append((child,prefix+edge,ancestors))
    def objc_class_count(self):
        """Immutable shared-cache class count, including duplicate entries."""
        table=self.objc_tables.get('classes')
        if not table:return 0
        _,capacity,occupied,_,mask=struct.unpack('<5I',self.read(table,20))
        return occupied+struct.unpack('<I',self.read(table+32+1024+mask+1+capacity+capacity*4+capacity*8,4))[0]
    def objc_selector(self,name):
        """Bounded memoization of immutable selector-table lookups only."""
        name=bytes(name);table=self.objc_tables.get('selectors');key=(table,name)
        if not hasattr(self,'selector_cache'):
            self.selector_cache={};self.selector_cache_bytes=0;self.selector_cache_stats=dict(hits=0,misses=0,clears=0)
        if key in self.selector_cache:
            self.selector_cache_stats['hits']+=1;return self.selector_cache[key]
        self.selector_cache_stats['misses']+=1;result=self._objc_selector_uncached(name,table)
        cost=len(name)
        if cost<=4096:
            if len(self.selector_cache)>=65536 or self.selector_cache_bytes+cost>8*1024*1024:
                self.selector_cache.clear();self.selector_cache_bytes=0;self.selector_cache_stats['clears']+=1
            self.selector_cache[key]=result;self.selector_cache_bytes+=cost
        return result
    def _objc_selector_uncached(self,name,table):
        """The cache's unique selector string for a name, or None, via its perfect hash table.

        Table layout per dyld's objc-shared-cache.h, checked against this cache by tests: a zero
        word, capacity, occupied, shift, mask, unused, salt, scramble[256], tab[mask+1],
        checkbytes[capacity], offsets[capacity]. The final comparison rejects any non-member.
        """
        if table is None: return None
        _,capacity,occupied,shift,mask,_,salt=struct.unpack('<6IQ',self.read(table,32))
        value=lookup8(name,salt)
        tab=self.read(table+32+1024+(value&mask),1)[0]
        scramble=struct.unpack('<I',self.read(table+32+tab*4,4))[0]
        index=((value>>shift)&0xffffffff)^scramble
        if index>=capacity: return None
        offset=struct.unpack('<i',self.read(table+32+1024+mask+1+capacity+index*4,4))[0]
        address=table+offset
        try: candidate=self.read(address,len(name)+1)
        except ValueError: return None
        return address if candidate==name+b'\0' else None
    def canonical(self,name):
        if name in self.images: return name
        return self.aliases.get(name) or self.through_framework_links(name) or name
    def through_framework_links(self,name):
        """A framework's Versions/Current and top-level entries are symlinks to its one real version, and the cache's alias table holds
        only some of the spellings. A version named outright must still be the real one: Versions/B of an A-only framework is absent."""
        if '.framework/' not in name: return None
        import re
        strip=lambda path:re.sub(r'/Versions/[^/]+(?=/)','',path)
        if not hasattr(self,'_framework_paths'):
            self._framework_paths={}
            for image in self.images:
                if '.framework/' in image: self._framework_paths.setdefault(strip(image),[]).append(image)
        named=[version for version in re.findall(r'/Versions/([^/]+)/',name) if version!='Current']
        found=[image for image in self._framework_paths.get(strip(name),()) if all(f'/Versions/{version}/' in image for version in named)]
        return found[0] if len(found)==1 else None
    def function_variants(self):
        """Entries of header.functionVariantInfoAddr (offset 520), per dyld_cache_format.h and mach_o/FunctionVariants.h."""
        address,size=struct.unpack('<QQ',self.read(self.base+520,16))
        if not address or size<8: return []
        version,count=struct.unpack('<II',self.read(address,8))
        if version!=1: raise ValueError(f'Function variant info version {version} is not implemented')
        if 8+count*32>size: raise ValueError('Function variant table exceeds its declared size')
        entries=[]; data=self.read(address+8,count*32)
        for index in range(count):
            location,table,header,bits,target,size_div4=struct.unpack_from('<3QIHH',data,index*32)
            blob=self.read(table,size_div4*4)
            offset=struct.unpack_from('<I',blob,4+4*(bits&0xfff))[0]
            kind,variants=struct.unpack_from('<II',blob,offset); rows=[]
            for item in range(variants):
                implementation,*flags=struct.unpack_from('<I4B',blob,offset+8+8*item)
                rows.append((implementation&0x7fffffff,implementation>>31,[flag for flag in flags if flag]))
            entries.append(dict(location=location,header=header,kind=kind,rows=rows))
        return entries
    def swift_optimizations(self):
        """struct SwiftOptimizationHeader through header.swiftOptsOffset, or None. Tables are built once."""
        if not hasattr(self,'_swift'):
            self._swift=None
            offset,size=struct.unpack('<QQ',self.read(self.base+376,16))
            if offset and size>=48:
                version,_,types,metadata,foreign,data=struct.unpack('<IIQQQQ',self.read(self.base+offset,40))
                pointers=struct.unpack('<8Q',self.read(self.base+offset+40,64)) if version>=3 and size>=104 else ()
                table=lambda value:SwiftHashTable(self,self.base+value) if value else None
                self._swift=SimpleNamespace(version=version,types=table(types),metadata=table(metadata),foreign=table(foreign),data=data,
                    pointer_tables={self.base+value:SwiftHashTable(self,self.base+value) for value in pointers if value})
        return self._swift
    def image(self,name):
        name=self.canonical(name)
        if name not in self.images: return None
        if name not in self.loaded_images: self.loaded_images[name]=CachedImage(self,name,self.images[name])
        return self.loaded_images[name]
    def resolve(self,name,symbol,visited=None):
        visited=set() if visited is None else visited
        if (name,symbol) in visited: return None
        visited.add((name,symbol)); image=self.image(name)
        if image is None: return None
        record=image.export_trie.get(symbol) if image.export_trie is not None else None
        if record is not None and not record['flags']&8:
            return image,record
        if record is not None and record['flags']&8:
            ordinal,alias=record['reexport']
            if not 1<=ordinal<=len(image.info['libraries']): raise ValueError('Invalid cached reexport ordinal')
            return self.resolve(image.info['libraries'][ordinal-1]['path'],alias,visited)
        for ordinal in image.reexport_ordinals:
            target=image.info['libraries'][ordinal-1]['path']; value=self.resolve(target,symbol,visited)
            if value is not None: return value
        return None
    def lookup(self,name,symbol,visited=None):
        resolved=self.resolve(name,symbol,visited)
        if resolved is None: return None
        image,record=resolved
        if record['resolver'] is not None: raise ValueError('Cached export resolver execution is not implemented')
        return record['address']

class ExportView:
    def __init__(self,image): self.image=image
    def get(self,name,default=None):
        value=self.image.cache.lookup(self.image.name,name)
        return default if value is None else value
    def __contains__(self,name): return self.get(name) is not None
    def __getitem__(self,name):
        value=self.get(name)
        if value is None: raise KeyError(name)
        return value

class CachedImage:
    def __init__(self,cache,name,address):
        import io
        from pathlib import Path
        from arm64_dyld import audit

        self.cache=cache; self.name=name; self.path=Path(name); self.slide=0; self.address=address; self.dependencies=[]
        from arm64_cache_headers import read_header
        header,commands=read_header(cache,address);count,length=struct.unpack_from('<II',header,16)
        self.info=audit.thin(io.BytesIO(header+commands),0,32+length)
        self.segments=[]; self.sections=[]; self.reexport_ordinals=[]; self.routines=0; export_info=None; linkedit=None; ordinal=0; offset=0
        for _ in range(count):
            command,size=struct.unpack_from('<II',commands,offset)
            if command==0x19:
                vm,span,file_offset,file_size,maxprot,prot,sections=struct.unpack_from('<QQQQIII',commands,offset+24)
                if size<72+sections*80: raise ValueError('Truncated cached Mach-O sections')
                self.segments.append((vm,span,file_offset,file_size,prot))
                if commands[offset+8:offset+24].split(b'\x00',1)[0]==b'__LINKEDIT': linkedit=self.segments[-1]
                for index in range(sections):
                    section=offset+72+index*80
                    label=commands[section:section+16].split(b'\0',1)[0].decode('ascii')
                    vm,span=struct.unpack_from('<QQ',commands,section+32); flags=struct.unpack_from('<I',commands,section+64)[0]
                    self.sections.append((label,vm,span,flags))
            elif command in audit.LOADS:
                ordinal+=1
                if self.info['libraries'][ordinal-1]['reexport']: self.reexport_ordinals.append(ordinal)
            elif command==0x80000033: export_info=struct.unpack_from('<II',commands,offset+8)
            elif command in (0x22,0x80000022) and export_info is None: export_info=struct.unpack_from('<II',commands,offset+40)
            elif command==0x1a: self.routines=struct.unpack_from('<Q',commands,offset+8)[0]
            offset+=size
        self.linkedit=linkedit; self.export_trie=None; self._flat_exports=None
        if export_info and export_info[1]:
            file_offset,size=export_info
            # Segments of one image lie in different files of a split cache, so their file offsets overlap: the trie is __LINKEDIT's. Found 2026-11-30:
            # the iOS 27.2 simulator cache's SiriInstrumentation, whose trie was read out of another segment.
            segment=linkedit if linkedit is not None and linkedit[2]<=file_offset and file_offset+size<=linkedit[2]+linkedit[3] else None
            if segment is None: raise ValueError('Cached export trie is outside its file segments')
            export_address=segment[0]+file_offset-segment[2]
            if _raw_cache_decoder(cache):
                self.export_trie=DeferredExportTrie(cache,export_address,size,address)
            else:
                self.export_trie=ExportTrie(cache.read(export_address,size),address)
        self.exports=ExportView(self)
    @property
    def own_exports(self):
        if self._flat_exports is None:
            self._flat_exports=export_trie(self.export_trie.data,self.address)[0] if self.export_trie else {}
        return self._flat_exports

def _raw_cache_decoder(cache):
    """Only these reviewed, unmodified decoders return raw nonslide file bytes."""
    if type(cache) is Cache:
        return (getattr(cache.page,'__func__',None) is Cache.page and
                getattr(cache.read,'__func__',None) is Cache.read)
    if type(cache).__module__=='sim_cache':
        from sim_cache import SimHostCache
        return (type(cache) is SimHostCache and
                getattr(cache.page,'__func__',None) is SimHostCache.page and
                getattr(cache.read,'__func__',None) is SimHostCache.read and
                type(cache.host) is Cache and
                getattr(cache.host.read,'__func__',None) is Cache.read)
    return False


class Pager:
    def __init__(self,cache,machine,max_bytes=64*1024*1024,unsigned_auth=False):
        from unicorn import UC_HOOK_MEM_UNMAPPED
        self.map_chunk=int(os.environ.get('LUMENWING_CACHE_MAP_CHUNK','65536'),0)
        if self.map_chunk<65536 or self.map_chunk>1048576 or self.map_chunk&(self.map_chunk-1):
            raise ValueError('LUMENWING_CACHE_MAP_CHUNK must be a power of two from 65536 through 1048576')
        private_mode=os.environ.get('LUMENWING_CACHE_PRIVATE_CHUNKS','')
        if private_mode not in ('','0','1'):raise ValueError('Invalid private raw-cache chunk mode')
        self.private_raw_chunks=private_mode=='1'
        self.private_raw_views=[]
        self.cache=cache; self.machine=machine; self.max_bytes=max_bytes; self.unsigned_auth=unsigned_auth
        from arm64_memory import Budget
        self.budget=Budget(max_bytes); self.fallback=None
        self.pages={}; self.mapped_bytes=0; self.last_fault=None; self.error=None; self.pointer_aliases={}
        self.hook=machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.fault)
        self.whole_views=[]
        self.decoded_views=[];self.decoded_backing=None
        decoded_root=os.environ.get('LUMENWING_DECODED_CACHE_ROOT')
        if decoded_root:
            from arm64_decoded_cache import Backing
            self.decoded_backing=Backing(cache,decoded_root,unsigned_auth)
        if os.environ.get('LUMENWING_CACHE_MAP_WHOLE'):self.map_whole()
    def map_whole(self):
        """Opt-in. A mapping with no slide info holds exactly the file's bytes, so map it once, whole, from the file: one region and no faults, with the host paging it in lazily. Measured on r70: 85.9% of its time was mem_map under these faults. Copy-on-write, so nothing reaches the file; a slid mapping still decodes page by page."""
        from arm64_memory import PrivateFileMapping
        for mapping in self.cache.mappings:
            if mapping.slide:continue
            if hasattr(self.machine,'mem_map_private_file'):
                view=self.machine.mem_map_private_file(mapping.address,mapping.size,mapping.protection&7,mapping.file.fileno(),mapping.file_offset)
            else:
                view=PrivateFileMapping(mapping.file.fileno(),mapping.size,mapping.file_offset)
                self.machine.mem_map_ptr(mapping.address,mapping.size,mapping.protection&7,view.address)
            self.whole_views.append(view) # Must outlive the guest mapping.
    def ensure(self,address,size):
        if size<0 or size>MAX_READ: raise ValueError('Pager request exceeds buffer budget')
        current=address
        while current<address+size:
            removed=next((last for first,last in self.__dict__.get('detached',()) if first<=current<last),None)
            if removed is not None:
                current=min(removed,address+size);continue
            try: mapping=self.cache.mapping(current)
            except ValueError:
                if self.fallback is not None: self.fallback.ensure(current,address+size-current)
                return # Ordinary stack/heap mappings are owned by the caller.
            unit=mapping.slide.page_size if mapping.slide else 4096
            base=mapping.address+((current-mapping.address)//unit)*unit
            if self.__dict__.get('whole_views') and not mapping.slide:
                current=mapping.address+mapping.size;continue # Already mapped whole.
            if base not in self.pages:
                if not self.fault(self.machine,0,current,1,0,None) and self.error is not None: raise self.error
            current=base+unit
    def data_const_protection(self,mapping):
        if (self.__dict__.get('data_const_writers',0) and mapping.flags&4
                and not mapping.flags&64 and not mapping.protection&4):return mapping.protection|2
        return mapping.protection&7
    def data_const_writer(self,delta):
        """dyld's scoped, private DATA_CONST writer for native ObjC fixups.
        Unfaulted pages use the same policy when paged in. The final writer
        restores protection, including pages faulted during the callback.
        Executable, TPRO and explicitly replaced VM mappings stay untouched.
        """
        before=self.__dict__.get('data_const_writers',0);after=before+delta
        if delta not in (-1,1) or after<0:raise ValueError('Unbalanced DATA_CONST writer')
        self.data_const_writers=after
        if bool(before)==bool(after):return
        detached=self.__dict__.get('detached',())
        for mapping in self.cache.mappings:
            if not mapping.flags&4 or mapping.flags&64 or mapping.protection&4:continue
            for low,last,protection in list(self.machine.mem_regions()):
                first,end=max(low,mapping.address),min(last+1,mapping.address+mapping.size)
                pieces=[(first,end)] if first<end else []
                for a,b in detached:
                    pieces=[part for l,h in pieces for part in ((l,min(h,a)),(max(l,b),h)) if part[0]<part[1]]
                for first,end in pieces:self.machine.mem_protect(first,end-first,self.data_const_protection(mapping))
    def detach_charge(self,start,end):
        """Bytes charged to this pager that replacing [start,end) releases."""
        return sum(size for page,size in self.pages.items() if start<=page and page+size<=end)
    def detach(self,start,end):
        """A real fixed VM replacement retires these cache pages for this task.
        The file mapping stays private and alive for its remaining neighbors.
        Later lazy faults must never restore the retired backing."""
        charged=self.detach_charge(start,end)
        for first,last,protection in list(self.machine.mem_regions()):
            low,high=max(first,start),min(last+1,end)
            if low<high:self.machine.mem_unmap(low,high-low)
        for page in [page for page in self.pages if start<=page<end]:del self.pages[page]
        if charged:self.budget.release(charged);self.mapped_bytes-=charged
        self.__dict__.setdefault('detached',[]).append((start,end))
    def fault(self,machine,access,address,size,value,user):
        try: return self.map_fault(machine,access,address,size,value,user)
        except (ValueError,OSError,struct.error) as exc:
            # Unicorn reports a memory fault when a paging callback fails.
            # Retain its precise cause for the execution wrapper to surface.
            self.error=exc; return False
    def map_fault(self,machine,access,address,size,value,user):
        self.last_fault=dict(address=hex(address),size=size,access=access,mapped=False)
        if any(first<=address<last for first,last in self.__dict__.get('detached',())):return False
        try: mapping=self.cache.mapping(address)
        except ValueError: return False
        unit=mapping.slide.page_size if mapping.slide else 4096
        index=(address-mapping.address)//unit; base=mapping.address+index*unit
        if base in self.pages: return False
        # Group large cache mappings to avoid one expensive emulator mapping
        # operation for every small page. Slide decoding remains page-specific.
        # Opt-in larger groups change only mapping granularity, not bytes,
        # slide decoding, protection or the existing mapped-memory budget.
        # Keep old live instances at their original granularity.
        chunk=getattr(self,'map_chunk',65536) if mapping.size>=65536 else unit
        first=(index*unit//chunk)*chunk; base=mapping.address+first
        span=min(chunk,mapping.size-first)
        end=base+span
        for low,high in self.__dict__.get('detached',()):
            if high<=address:base=max(base,high)
            elif low>address:end=min(end,low)
        first=base-mapping.address;span=end-base
        backing=getattr(self,'decoded_backing',None)
        # Base Cache.page returns exactly these file bytes when slide is None.
        # Subclasses/instance overrides and aliases keep their existing decoder.
        # Preserve lazy chunk sizes and budgets; never map the cache wholesale.
        raw_private=(getattr(self,'private_raw_chunks',False) and mapping.slide is None
                     and not getattr(mapping,'patched',False) and not self.pointer_aliases
                     and _raw_cache_decoder(self.cache)
                     and (mapping.file_offset+first)%4096==0)
        if raw_private:
            self.budget.claim(span)
            try:
                if hasattr(machine,'mem_map_private_file'):
                    view=machine.mem_map_private_file(base,span,self.data_const_protection(mapping),mapping.file.fileno(),mapping.file_offset+first)
                else:
                    from arm64_memory import PrivateFileMapping
                    view=PrivateFileMapping(mapping.file.fileno(),span,mapping.file_offset+first)
                    machine.mem_map_ptr(base,span,self.data_const_protection(mapping),view.address)
            except BaseException:
                self.budget.release(span);raise
            self.private_raw_views.append(view)
        elif backing is not None and mapping.slide and not self.pointer_aliases:
            self.budget.claim(span)
            try:
                if hasattr(machine,'mem_map_private_file'):
                    view=machine.mem_map_private_file(base,span,self.data_const_protection(mapping),backing.descriptor(mapping,first,span),first)
                else:
                    view=backing.map(mapping,first,span)
                    machine.mem_map_ptr(base,span,self.data_const_protection(mapping),view.address)
            except Exception:
                self.budget.release(span);raise
            self.decoded_views.append(view)
        else:
            data=b''.join(self.cache.page(mapping,(first+offset)//unit,self.unsigned_auth,self.pointer_aliases)
                          for offset in range(0,span,unit))
            self.budget.claim(span)
            machine.mem_map(base,span); machine.mem_write(base,data); machine.mem_protect(base,span,self.data_const_protection(mapping))
        for offset in range(0,span,unit): self.pages[base+offset]=unit
        self.mapped_bytes+=span
        self.last_fault['mapped']=True
        return True

def main():
    import argparse,json
    from pathlib import Path

    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('cache'); parser.add_argument('--image'); parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    with Cache(args.cache) as cache:
        result=dict(cache=str(cache.path),osVersion=cache.os_version,images=len(cache.images),files=len(cache.files),mappings=len(cache.mappings),base=hex(cache.base),regionBytes=cache.region_size,relativeSelectorBase=hex(cache.selector_base) if cache.selector_base else None)
        if args.image:
            image=cache.image(args.image)
            if image is None: raise ValueError('Requested image is absent from the shared cache')
            result['image']=dict(path=image.name,address=hex(image.address),architecture=image.info['arch'],arm64e=image.info['arm64e'],libraries=image.info['libraries'],exports={k:hex(v['address']) for k,v in image.own_exports.items()},sections=[(n,hex(a),s,f) for n,a,s,f in image.sections])
        data=json.dumps(result,indent=2)+'\n'
        if args.output: args.output.write_text(data)
        else: print(data)

if __name__=='__main__': main()
