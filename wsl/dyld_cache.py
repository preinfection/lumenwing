"""Bounded reader/pager for modern ARM64e dyld shared caches.

Layouts follow Apple's dyld_cache_format.h and fixup-chains.h. Files stay on
disk; only requested pages are copied to the CPU emulator. This does not provide
Darwin services, execute image initializers, or authenticate PAC signatures.
Unsigned authentication-pointer decoding is an explicit experiment option.
"""
import mmap
import argparse,bisect,io,json,os,struct
from pathlib import Path
from types import SimpleNamespace
from arm64_dyld import Cursor,audit

MAX_READ=16*1024*1024

def read_at(file,position,length):
    if position<0 or length<0 or length>MAX_READ or position+length>os.fstat(file.fileno()).st_size:
        raise ValueError('Shared-cache read exceeds file/buffer bounds')
    data=os.pread(file.fileno(),length,position) # no shared file offset: forked tasks hold the same open files
    if len(data)!=length: raise ValueError('Truncated shared-cache read')
    return data

VIEWS={}
def view_at(file,position,length):
    """read_at through a read-only memory map of the whole file: millions of small reads avoid a stat, a seek and a read each."""
    view=VIEWS.get(file)
    if view is None: view=VIEWS[file]=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ)
    if position<0 or length<0 or length>MAX_READ or position+length>len(view):
        raise ValueError('Shared-cache read exceeds file/buffer bounds')
    return view[position:position+length]

def cstring(file,position,limit=4096):
    size=min(limit,os.fstat(file.fileno()).st_size-position)
    data=read_at(file,position,size); end=data.find(b'\0')
    if end<0: raise ValueError('Unterminated shared-cache string')
    return data[:end].decode('utf8')

def export_trie(data,base):
    """Return own exports plus named reexports; reject cycles and bad ranges."""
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

class SwiftHashTable:
    """dyld's common/OptimizerSwift.h SwiftHashTable: a perfect hash over two key parts, in the cache's read-only data."""
    def __init__(self,cache,address):
        self.cache=cache; self.address=address
        self.capacity,self.occupied,self.shift,self.mask,self.sentinel_target,self.rounded,self.salt=struct.unpack('<6IQ',cache.read(address,32))
        self.tab=address+32+1024; self.checks=self.tab+self.rounded; self.targets=self.checks+self.capacity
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
        packed=struct.pack('<QQ',key,protocol)
        entry=self.find(packed[:8],packed[8:],((key&7)<<5)|16,lambda at:self.cache.read(at,16)==packed)
        return self.conformance_entries(entry)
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
    def __init__(self,path):
        self.path=Path(path).resolve(); self.files=[]; self.mappings=[]; self.images={}; self.loaded_images={}
        try:
            main,header=self.open_file(self.path)
            if len(header)<456: raise ValueError('Only modern shared-cache headers are supported')
            self.base,self.region_size=struct.unpack_from('<QQ',header,224)
            self.new_format_tlvs=bool(struct.unpack_from('<I',header,220)[0]&(1<<12))
            self.os_version=audit.version(struct.unpack_from('<I',header,364)[0])
            sub_offset,sub_count=struct.unpack_from('<II',header,392)
            if sub_count>256: raise ValueError('Too many shared-cache subfiles')
            entries=read_at(main,sub_offset,sub_count*56)
            for index in range(sub_count):
                uuid=entries[index*56:index*56+16]
                suffix=entries[index*56+24:index*56+56].split(b'\0',1)[0].decode('ascii')
                if not suffix.startswith('.') or not suffix or any(c not in '.-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ' for c in suffix):
                    raise ValueError('Unsafe shared-cache subfile suffix')
                file,h=self.open_file(self.path.with_name(self.path.name+suffix))
                if h[88:104]!=uuid: raise ValueError('Shared-cache subfile UUID mismatch')
            self.mappings.sort(key=lambda item:item.address); self.starts=[item.address for item in self.mappings]
            for first,second in zip(self.mappings,self.mappings[1:]):
                if first.address+first.size>second.address: raise ValueError('Shared-cache mappings overlap')
            self.selector_base=None; self.objc_opt_version=0; self.objc_images=[]; self.active_images=set(); self.objc_tables={}
            if len(header)>=480:
                objc_offset,objc_size=struct.unpack_from('<QQ',header,464)
                if objc_offset and objc_size>=56:
                    opts=self.read(self.base+objc_offset,56); version=struct.unpack_from('<I',opts)[0]
                    self.objc_opt_version=version
                    self.objc_tables={label:self.base+value for label,value in zip(('headerInfoRO','headerInfoRW','selectors','classes','protocols'),struct.unpack_from('<5Q',opts,8)) if value}
                    if version not in (1,2,3,4): raise ValueError('Unknown cache Objective-C optimization header version')
                    relative=struct.unpack_from('<Q',opts,48)[0]
                    if relative: self.selector_base=self.base+relative
                    ro_offset=struct.unpack_from('<Q',opts,8)[0]
                    if ro_offset:
                        ro=self.base+ro_offset; count,stride=struct.unpack('<II',self.read(ro,8))
                        if count>32768 or stride not in (16,24): raise ValueError('Unknown Objective-C image-index table layout')
                        table=self.read(ro+8,count*stride)
                        self.objc_images=[ro+8+i*stride+struct.unpack_from('<q',table,i*stride)[0] for i in range(count)]
            image_offset,image_count=struct.unpack_from('<II',header,448)
            if image_count>32768: raise ValueError('Shared-cache image count exceeds budget')
            entries=read_at(main,image_offset,image_count*32)
            for index in range(image_count):
                address,mtime,inode,path_offset,pad=struct.unpack_from('<QQQII',entries,index*32)
                name=cstring(main,path_offset)
                if not name.startswith('/'): raise ValueError('Cached image path is not absolute')
                self.mapping(address)
                self.images[name]=address
            self.aliases=self.read_aliases(header,list(self.images))
        except Exception:
            self.close(); raise
    def open_file(self,path):
        file=path.open('rb'); self.files.append(file)
        prefix=read_at(file,0,24)
        # arm64e: the Mac's cache. Plain arm64: a simulator runtime's prebuilt dyld_sim_shared_cache_arm64 (iOS 27.2, read 2026-11-30), which has
        # no slide info at all, so its pages are the file's bytes and need no pointer decoding.
        if not (prefix[:16].startswith(b'dyld_v1  arm64e') or prefix[:16]==b'dyld_v1   arm64'+bytes(1)): raise ValueError('Expected an ARM64e or ARM64 dyld shared cache')
        header_size=struct.unpack_from('<I',prefix,16)[0]
        if header_size<456 or header_size>65536: raise ValueError('Unsupported shared-cache header size')
        header=read_at(file,0,header_size)
        offset,count=struct.unpack_from('<II',header,312)
        if count>128: raise ValueError('Too many mappings in shared-cache subfile')
        entries=read_at(file,offset,count*56)
        for index in range(count):
            address,size,file_offset,slide_offset,slide_size,flags,maxprot,prot=struct.unpack_from('<QQQQQQII',entries,index*56)
            if address%4096 or size%4096 or file_offset%4096 or file_offset+size>os.fstat(file.fileno()).st_size:
                raise ValueError('Invalid shared-cache mapping range')
            mapping=SimpleNamespace(address=address,size=size,file_offset=file_offset,file=file,flags=flags,protection=prot,slide=None)
            if slide_size:
                if slide_size>8*1024*1024: raise ValueError('Slide metadata exceeds budget')
                data=read_at(file,slide_offset,slide_size)
                if len(data)<24: raise ValueError('Truncated cache slide-info header')
                version,page_size,pages,value_add=struct.unpack_from('<III4xQ',data)
                if version!=5 or page_size not in (4096,16384): raise ValueError('Only cache slide-info version 5 is implemented')
                if pages*page_size!=size or 24+pages*2>len(data): raise ValueError('Invalid cache slide-info page count')
                mapping.slide=SimpleNamespace(page_size=page_size,value_add=value_add,starts=struct.unpack_from('<'+'H'*pages,data,24))
            self.mappings.append(mapping)
        return file,header
    def close(self):
        for file in self.files: file.close()
        self.files=[]
    def __enter__(self): return self
    def __exit__(self,*_): self.close()
    def mapping(self,address):
        index=bisect.bisect_right(self.starts,address)-1
        if index<0: raise ValueError(f'Address is outside shared-cache mappings: {address:#x}')
        mapping=self.mappings[index]
        if address>=mapping.address+mapping.size: raise ValueError(f'Address is outside shared-cache mappings: {address:#x}')
        return mapping
    def read(self,address,size):
        if size<0 or size>MAX_READ: raise ValueError('Shared-cache VM read exceeds buffer budget')
        result=bytearray()
        while size:
            mapping=self.mapping(address); length=min(size,mapping.address+mapping.size-address)
            result+=view_at(mapping.file,mapping.file_offset+address-mapping.address,length)
            address+=length; size-=length
        return bytes(result)
    def page(self,mapping,index,unsigned_auth=False,aliases=None):
        unit=mapping.slide.page_size if mapping.slide else 4096
        if index<0 or (index+1)*unit>mapping.size: raise ValueError('Cache page exceeds mapping')
        data=bytearray(self.read(mapping.address+index*unit,unit))
        if mapping.slide:
            offset=mapping.slide.starts[index]; steps=0
            if offset!=65535:
                while True:
                    steps+=1
                    if offset%8 or offset+8>unit or steps>unit//8: raise ValueError('Invalid slide-info chain')
                    raw=struct.unpack_from('<Q',data,offset)[0]; next_delta=(raw>>52)&2047
                    if raw>>63 and not unsigned_auth: raise ValueError('Authenticated cache pointers require explicit unsigned-emulation mode')
                    target=mapping.slide.value_add+(raw&((1<<34)-1))
                    if not raw>>63: target|=((raw>>34)&255)<<56
                    if aliases: target=aliases(target) if callable(aliases) else aliases.get(target,target) # callable: a simulator process's host-library translation (sim_cache)
                    struct.pack_into('<Q',data,offset,target)
                    if not next_delta: break
                    offset+=next_delta*8
        return bytes(data)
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
        stack=[(0,'',frozenset())]; visits=0
        while stack:
            offset,prefix,ancestors=stack.pop(); visits+=1
            if visits>131072 or len(prefix)>4096: raise ValueError('Dylibs trie exceeds traversal budget')
            if offset in ancestors or offset>=len(data):
                raise ValueError('Cyclic/out-of-range dylibs trie node')
            cursor=Cursor(data); cursor.pos=offset; size=cursor.leb(); end=cursor.pos+size
            if end>=len(data): raise ValueError('Dylibs trie terminal exceeds bounds')
            if size:
                terminal=Cursor(data[cursor.pos:end]); index=terminal.leb()
                if terminal.pos!=len(terminal.data): raise ValueError('Unexpected dylibs trie terminal payload')
                if index>=len(names): raise ValueError('Dylibs trie index out of range')
                if prefix in self.images and prefix!=names[index]: raise ValueError('Dylibs trie conflicts with canonical image')
                if prefix!=names[index] and prefix.startswith('/'):
                    if prefix in aliases and aliases[prefix]!=names[index]: raise ValueError('Conflicting dylibs trie aliases')
                    aliases[prefix]=names[index]
            cursor.pos=end; count=cursor.byte()
            for _ in range(count):
                edge=cursor.string(); child=cursor.leb()
                if not edge: raise ValueError('Empty dylibs trie edge')
                stack.append((child,prefix+edge,ancestors|{offset}))
        return aliases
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
        self.cache=cache; self.name=name; self.path=Path(name); self.slide=0; self.address=address; self.dependencies=[]
        header=cache.read(address,32); count,length=struct.unpack_from('<II',header,16)
        if length>1024*1024: raise ValueError('Cached Mach-O commands exceed budget')
        commands=cache.read(address+32,length); self.info=audit.thin(io.BytesIO(header+commands),0,32+length)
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
            data=cache.read(segment[0]+file_offset-segment[2],size)
            self.export_trie=ExportTrie(data,address)
        self.exports=ExportView(self)
    @property
    def own_exports(self):
        if self._flat_exports is None:
            self._flat_exports=export_trie(self.export_trie.data,self.address)[0] if self.export_trie else {}
        return self._flat_exports

class Pager:
    def __init__(self,cache,machine,max_bytes=64*1024*1024,unsigned_auth=False):
        from unicorn import UC_HOOK_MEM_UNMAPPED
        self.map_chunk=int(os.environ.get('LUMENWING_CACHE_MAP_CHUNK','65536'),0)
        if self.map_chunk<65536 or self.map_chunk>1048576 or self.map_chunk&(self.map_chunk-1):
            raise ValueError('LUMENWING_CACHE_MAP_CHUNK must be a power of two from 65536 through 1048576')
        self.cache=cache; self.machine=machine; self.max_bytes=max_bytes; self.unsigned_auth=unsigned_auth
        from arm64_memory import Budget
        self.budget=Budget(max_bytes); self.fallback=None
        self.pages={}; self.mapped_bytes=0; self.last_fault=None; self.error=None; self.pointer_aliases={}
        self.hook=machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.fault)
        self.whole_views=[]
        if os.environ.get('LUMENWING_CACHE_MAP_WHOLE'):self.map_whole()
    def map_whole(self):
        """Opt-in. A mapping with no slide info holds exactly the file's bytes, so map it once, whole, from the file: one region and no faults, with the host paging it in lazily. Measured on r70: 85.9% of its time was mem_map under these faults. Copy-on-write, so nothing reaches the file; a slid mapping still decodes page by page."""
        import ctypes,mmap
        for mapping in self.cache.mappings:
            if mapping.slide:continue
            view=mmap.mmap(mapping.file.fileno(),mapping.size,flags=mmap.MAP_PRIVATE,prot=mmap.PROT_READ|mmap.PROT_WRITE,offset=mapping.file_offset)
            self.whole_views.append(view) # Must outlive the guest mapping.
            self.machine.mem_map_ptr(mapping.address,mapping.size,mapping.protection&7,ctypes.addressof(ctypes.c_char.from_buffer(view)))
    def ensure(self,address,size):
        if size<0 or size>MAX_READ: raise ValueError('Pager request exceeds buffer budget')
        current=address
        while current<address+size:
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
    def fault(self,machine,access,address,size,value,user):
        try: return self.map_fault(machine,access,address,size,value,user)
        except (ValueError,OSError,struct.error) as exc:
            # Unicorn reports a memory fault when a paging callback fails.
            # Retain its precise cause for the execution wrapper to surface.
            self.error=exc; return False
    def map_fault(self,machine,access,address,size,value,user):
        self.last_fault=dict(address=hex(address),size=size,access=access,mapped=False)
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
        data=b''.join(self.cache.page(mapping,(first+offset)//unit,self.unsigned_auth,self.pointer_aliases)
                      for offset in range(0,span,unit))
        self.budget.claim(span)
        machine.mem_map(base,span); machine.mem_write(base,data); machine.mem_protect(base,span,mapping.protection&7)
        for offset in range(0,span,unit): self.pages[base+offset]=unit
        self.mapped_bytes+=span
        self.last_fault['mapped']=True
        return True

def main():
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
