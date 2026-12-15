"""Bounded legacy Mach-O dyld fixups for the ARM64 experiment.
Supports nlist exports, pointer rebases, eager binding of legacy bind streams,
and chained pointer formats 2 and 6. Pointer authentication, reexports,
initializers, TLS and ObjC/Swift registration are not implemented.
This is a probe loader, not a replacement for macOS dyld.
"""
import importlib.util,mmap,os,struct
from pathlib import Path
spec=importlib.util.spec_from_file_location('arm64_audit',Path(__import__('os').environ.get('LUMENWING_SOURCE_DIR') or Path(__file__).parent)/'xcode-audit.py')
audit=importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)
PAGE=4096; MAX_BYTES=256*1024*1024; UINT64_MASK=(1<<64)-1

class UnavailableArchitecture(ValueError): pass

def select_arm64_slice(slices, allow_arm64e):
    choices = [image for image in slices or () if image['arch']=='arm64' and (allow_arm64e or not image['arm64e'])]
    return min(choices, key=lambda image: image['cpuSubtype'] & 0xffffff, default=None)

_VIEW_BASES={}
def view_bases(root,depth=5):
    """walk_bases, kept for this process and the tasks forked from it (it was 11% of an iOS process's start). The run's own writable home, which
    changes while it runs, is walked each time."""
    import os
    key=(str(root),depth);home=os.environ.get('LUMENWING_WRITABLE_ROOT')
    if os.environ.get('LUMENWING_SIM_PROCESSES')!='1' or home and os.path.realpath(key[0])==os.path.realpath(home):return walk_bases(root,depth)
    if key not in _VIEW_BASES:_VIEW_BASES[key]=walk_bases(root,depth)
    return list(_VIEW_BASES[key])
def directory_link_target(entry):
    """Resolve a directory symlink without re-statting every ancestor on Linux."""
    if not hasattr(os,'O_PATH'):
        return os.path.realpath(entry.path) if entry.is_dir() else None
    import errno
    try:fd=os.open(entry.path,os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC)
    except OSError as error:
        if error.errno not in (errno.EINVAL,errno.ENOSYS,errno.ENOTSUP):raise
        return os.path.realpath(entry.path) if entry.is_dir() else None
    try:
        try:return os.readlink(f'/proc/self/fd/{fd}')
        except OSError:return os.path.realpath(entry.path)
    finally:os.close(fd)

def walk_bases(root,depth=5):
    """Real directories a library root's view covers: the root, plus targets of symlinks staged inside it near the top, as
    MobileDevice's root has for /Library/Apple/System. Such a link is part of the view, so it may leave the root's own tree."""
    base=os.path.realpath(str(root)); bases=[base]
    pending=[(base,0)]
    while pending:
        folder,level=pending.pop()
        if level>=depth:continue
        directories=[]
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            target=directory_link_target(entry)
                            if target is not None and target!=base and not target.startswith(base+os.sep) and target not in bases:
                                bases.append(target)
                        elif entry.is_dir(follow_symlinks=False):
                            directories.append(entry.path)
                    except OSError:continue
        except OSError:continue
        pending.extend((directory,level+1) for directory in reversed(directories))
    return bases

class Image:
    def __init__(self,path,slide,allow_arm64e=False):
        self.path=Path(path).resolve(); self.slide=slide; self.dependencies=[]
        self.ensure=None; self._mapped_file=None; self.unsigned_auth=allow_arm64e
        slices=audit.read_macho(self.path)
        self.info=select_arm64_slice(slices,allow_arm64e)
        if self.info is None: raise UnavailableArchitecture(f'ARM64 library slice unavailable: {self.path}')
        if self.info['encrypted']: raise ValueError('Encrypted library is unsupported')
        with self.path.open('rb') as file:
            magic=file.read(4); base=0; length=self.path.stat().st_size
            if magic in audit.FATS:
                endian,wide=audit.FATS[magic]; count=struct.unpack(endian+'I',audit.read_at(file,4,4))[0]; stride=32 if wide else 20
                entries=audit.read_at(file,8,count*stride)
                for index in range(count):
                    values=struct.unpack_from(endian+('IIQQII' if wide else 'IIIII'),entries,index*stride)
                    if values[0]==0x100000c and ((values[1]&0xffffff)==(self.info['cpuSubtype']&0xffffff)): base,length=values[2:4]; break
                else: raise UnavailableArchitecture(f'ARM64 library slice unavailable: {self.path}')
            if length>4*1024*1024*1024: raise ValueError(f'Image exceeds file budget: {self.path}')
            self._mapped_file=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ)
            self.data=memoryview(self._mapped_file)[base:base+length]
            self.file_path=str(self.path);self.file_base=base # For the pager's LUMENWING_SEGMENT_MAP.
        if bytes(self.data[:4])!=b'\xcf\xfa\xed\xfe': raise ValueError('Only little-endian ARM64 Mach-O is implemented')
        self.segments=[]; self.sections=[]; self.exports={}; self.named_reexports={}; self.reexport_ordinals=[]; self.export_trie=None
        self.fixups=(0,)*10; self.chains=None; self.routines=0; self.uuid=None; self.uuid_source=None; export_info=None; ordinal=0
        ncmds,size=struct.unpack_from('<II',self.data,16); offset=32; symbol_table=None
        for _ in range(ncmds):
            cmd,size=struct.unpack_from('<II',self.data,offset)
            if cmd in audit.LOADS:
                ordinal+=1
                if self.info['libraries'][ordinal-1]['reexport']: self.reexport_ordinals.append(ordinal)
            if cmd==0x19:
                if size<72: raise ValueError('Truncated segment command')
                vm,length,fileoff,filesize,maxprot,prot=struct.unpack_from('<QQQQII',self.data,offset+24)
                if filesize>length or fileoff+filesize>len(self.data): raise ValueError('Invalid image segment')
                self.segments.append((vm,length,fileoff,filesize,prot))
                sections=struct.unpack_from('<I',self.data,offset+64)[0]
                if 72+sections*80>size: raise ValueError('Truncated segment sections')
                for index in range(sections):
                    start=offset+72+index*80
                    name=bytes(self.data[start:start+16]).split(b'\0',1)[0].decode('ascii')
                    addr,length=struct.unpack_from('<QQ',self.data,start+32)
                    flags=struct.unpack_from('<I',self.data,start+64)[0]
                    self.sections.append((name,addr+slide,length,flags))
            elif cmd==2:
                if size<24: raise ValueError('Truncated symbol table command')
                symoff,count,stroff,strsize=struct.unpack_from('<IIII',self.data,offset+8)
                if symoff+count*16>len(self.data) or stroff+strsize>len(self.data): raise ValueError('Invalid symbol table')
                symbol_table=(symoff,count,stroff,strsize)
            elif cmd in (0x22,0x80000022):
                if size<48: raise ValueError('Truncated dyld info')
                self.fixups=struct.unpack_from('<10I',self.data,offset+8)
            elif cmd==0x80000034:
                if size<16: raise ValueError('Truncated chained-fixups command')
                self.chains=struct.unpack_from('<II',self.data,offset+8)
            elif cmd==0x80000033: export_info=struct.unpack_from('<II',self.data,offset+8)
            elif cmd==0x1b:
                if size<24: raise ValueError('Truncated LC_UUID')
                raw_uuid=bytes(self.data[offset+8:offset+24])
                if any(raw_uuid): self.uuid=raw_uuid; self.uuid_source='LC_UUID'
            elif cmd==0x1a:
                if size<72: raise ValueError('Truncated LC_ROUTINES_64')
                address,module=struct.unpack_from('<QQ',self.data,offset+8)
                if module: raise ValueError('LC_ROUTINES_64 module tables are unsupported')
                self.routines=address+slide if address else 0
            offset+=size
        if self.uuid is None:
            import hashlib
            self.uuid=hashlib.sha256(b'macrun-macho-no-uuid:'+bytes(self.data)).digest()[:16]
            self.uuid_source='sha256-fallback'
        export_info=export_info or self.fixups[8:10]
        if export_info[1]:
            position,length=export_info
            if position+length>len(self.data) or length>16*1024*1024: raise ValueError('Export trie exceeds image bounds')
            from dyld_cache import ExportTrie
            base=min(vm for vm,size,off,span,prot in self.segments if off==0 and prot)+slide
            self.export_trie=ExportTrie(bytes(self.data[position:position+length]),base)
        elif symbol_table:
            symoff,count,stroff,strsize=symbol_table
            if strsize>16*1024*1024 or count>1000000: raise ValueError('Legacy symbol table exceeds metadata budget')
            strings=bytes(self.data[stroff:stroff+strsize])
            for index in range(count):
                name,kind,section,desc,value=struct.unpack_from('<IBBHQ',self.data,symoff+index*16)
                if kind&0xf0 or not kind&1 or kind&0xe not in (2,14): continue
                end=strings.find(b'\0',name)
                if name>=len(strings) or end<0: raise ValueError('Invalid exported symbol name')
                self.exports[strings[name:end].decode('utf8')]=value+(slide if kind&0xe==14 else 0)
    def close(self):
        if self._mapped_file is not None:
            if hasattr(self,'data'): self.data.release()
            self._mapped_file.close(); self._mapped_file=None
    def install_name(self):
        """MH_DYLIB's LC_ID_DYLIB install path, used by dyld2.cpp:3711 to match already-loaded @rpath dylibs."""
        if '_install_name' not in self.__dict__:
            name=None
            if hasattr(self,'data') and len(self.data)>=32 and struct.unpack_from('<I',self.data,12)[0]==6:
                ncmds=struct.unpack_from('<I',self.data,16)[0]; offset=32
                for _ in range(ncmds):
                    if offset+8>len(self.data): break
                    cmd,size=struct.unpack_from('<II',self.data,offset)
                    if size<8 or offset+size>len(self.data): break
                    if cmd==0xd and size>=12:
                        str_off=struct.unpack_from('<I',self.data,offset+8)[0]
                        if 12<=str_off<size:
                            name=bytes(self.data[offset+str_off:offset+size]).split(b'\0',1)[0].decode('utf8','replace')
                        break
                    offset+=size
            self._install_name=name
        return self._install_name
    def __del__(self):
        try: self.close()
        except Exception: pass
    def stream(self,offset,size):
        if offset+size>len(self.data): raise ValueError('Fixup stream exceeds file bounds')
        return Cursor(self.data[offset:offset+size])
    def address(self,segment,offset):
        if segment>=len(self.segments): raise ValueError('Invalid fixup segment')
        vm,size,_,_,prot=self.segments[segment]
        if offset<0 or offset+8>size or not prot: raise ValueError(f'Fixup address exceeds segment: {self.path.name}, segment={segment}, offset={offset:#x}, size={size:#x}')
        address=vm+self.slide+offset
        if self.ensure is not None: self.ensure(address,8)
        return address

class Cursor:
    def __init__(self,data): self.data=bytes(data); self.pos=0
    def byte(self):
        if self.pos>=len(self.data): raise ValueError('Truncated fixup opcode')
        value=self.data[self.pos]; self.pos+=1; return value
    def leb(self,signed=False):
        value=0; shift=0
        for _ in range(10):
            byte=self.byte(); value|=(byte&127)<<shift; shift+=7
            if not byte&128:
                if signed and byte&64: value-=1<<shift
                if value < -(1<<63) or value >= 1<<64: raise ValueError('Oversized fixup integer')
                return value
        raise ValueError('Oversized fixup integer')
    def string(self):
        end=self.data.find(b'\0',self.pos)
        if end<0: raise ValueError('Unterminated binding symbol')
        value=self.data[self.pos:end].decode('utf8'); self.pos=end+1; return value

def rebase(machine,image):
    cursor=image.stream(*image.fixups[:2]); segment=offset=0; kind=1
    def apply():
        if kind!=1: raise ValueError('Only pointer rebasing is supported')
        address=image.address(segment,offset)
        value=struct.unpack('<Q',bytes(machine.mem_read(address,8)))[0]
        machine.mem_write(address,struct.pack('<Q',(value+image.slide)&((1<<64)-1)))
    while cursor.pos<len(cursor.data):
        byte=cursor.byte(); op,imm=byte&240,byte&15
        if op==0: break
        if op==0x10: kind=imm
        elif op==0x20: segment=imm; offset=cursor.leb()
        elif op==0x30: offset=(offset+cursor.leb())&UINT64_MASK
        elif op==0x40: offset=(offset+imm*8)&UINT64_MASK
        elif op in (0x50,0x60,0x70,0x80):
            count=imm if op==0x50 else cursor.leb() if op in (0x60,0x80) else 1
            skip=cursor.leb() if op==0x80 else 0
            if count>MAX_BYTES//8: raise ValueError('Rebase repetition exceeds budget')
            for _ in range(count): apply(); offset=(offset+8+skip)&UINT64_MASK
            if op==0x70: offset=(offset+cursor.leb())&UINT64_MASK
        else: raise ValueError(f'Unsupported rebase opcode {op:#x}')

def image_slide(index):
    """Where the index-th disk image goes, 256 MB apart. The first 1280 stay below the stack (0x7000000000); later ones go to 2 TB and up, clear of the
    stack, the C heap and Mach VM (from 16 TB). Measured 2026-11-30: real SpringBoard loads over 1,500 images, and one landed on the stack."""
    return (0x1000000000 if index<1280 else 0x20000000000)+index*0x10000000

def find_export(image,name,visited=None):
    if image is None: return None
    visited=set() if visited is None else visited
    if (id(image),name) in visited: return None
    visited.add((id(image),name))
    trie=getattr(image,'export_trie',None)
    record=trie.get(name) if trie is not None else None
    if record is not None:
        if record['flags']&8:
            ordinal,label=record['reexport']
            if not 1<=ordinal<=len(image.dependencies): raise ValueError('Invalid reexport ordinal')
            return find_export(image.dependencies[ordinal-1],label,visited)
        if record['resolver'] is not None:
            bridge=getattr(image,'resolver_bridge',None)
            if bridge is None: raise ValueError(f'Export resolver execution is not implemented: {name} in {image.path}')
            return bridge.register_resolver(image,name,record)
        return record['address']
    value=image.exports.get(name) if trie is None else None
    if value is not None: return value
    alias=getattr(image,'named_reexports',{}).get(name)
    if alias:
        ordinal,label=alias
        if not 1<=ordinal<=len(image.dependencies): raise ValueError('Invalid reexport ordinal')
        return find_export(image.dependencies[ordinal-1],label,visited)
    for ordinal in getattr(image,'reexport_ordinals',[]):
        if not 1<=ordinal<=len(image.dependencies): raise ValueError('Invalid reexport dependency ordinal')
        value=find_export(image.dependencies[ordinal-1],name,visited)
        if value is not None: return value
    return None

def symbol_address(image,ordinal,name,flags,images,main):
    if ordinal>0:
        if ordinal>len(image.dependencies): raise ValueError('Invalid dylib ordinal')
        candidates=[image.dependencies[ordinal-1]]
    elif ordinal==0: candidates=[image]
    elif ordinal==-1: candidates=[main]
    elif ordinal in (-2,-3): candidates=images
    else: raise ValueError('Invalid special dylib ordinal')
    address=next((value for i in candidates if (value:=find_export(i,name)) is not None),None)
    if address is None:
        if flags&1: address=0
        else: raise ValueError(f'Unresolved ARM64 import {name} in {image.path.name}')
    return address

def bind(machine,image,offset,size,images,main):
    cursor=image.stream(offset,size); segment=position=0; kind=1; ordinal=0; name=''; addend=flags=0
    def apply():
        if kind!=1: raise ValueError('Only pointer binding is supported')
        address=symbol_address(image,ordinal,name,flags,images,main)
        machine.mem_write(image.address(segment,position),struct.pack('<Q',(address+addend)&((1<<64)-1)))
    while cursor.pos<len(cursor.data):
        byte=cursor.byte(); op,imm=byte&240,byte&15
        if op==0: segment=position=ordinal=addend=flags=0; kind=1; name=''
        elif op==0x10: ordinal=imm
        elif op==0x20: ordinal=cursor.leb()
        elif op==0x30: ordinal=imm-16 if imm else 0
        elif op==0x40: flags=imm; name=cursor.string()
        elif op==0x50: kind=imm
        elif op==0x60: addend=cursor.leb(True)
        elif op==0x70: segment=imm; position=cursor.leb()
        elif op==0x80: position=(position+cursor.leb())&UINT64_MASK
        elif op in (0x90,0xa0,0xb0,0xc0):
            count=cursor.leb() if op==0xc0 else 1; skip=cursor.leb() if op==0xc0 else 0
            if count>MAX_BYTES//8: raise ValueError('Binding repetition exceeds budget')
            for _ in range(count): apply(); position=(position+8+skip)&UINT64_MASK
            if op==0xa0: position=(position+cursor.leb())&UINT64_MASK
            if op==0xb0: position=(position+imm*8)&UINT64_MASK
        else: raise ValueError(f'Unsupported binding opcode {op:#x}')

def import_ordinal(value,bits):
    """A chained import's library ordinal. Only the top of the range is special, negative: above 0xF0 in 8 bits. From memory of real dyld's libOrdinalFromValue, not read here. Measured need, r70: a real Xcode plugin with so many libraries that treating 128 and up as negative stopped it by name."""
    return value-(1<<bits) if value>(1<<bits)-16 else value

def original_page(image,segment,offset,span):
    """A page's bytes as the real file has them. A load stopped by name partway is retried after a fix, and pages already fixed in memory no longer hold their chains: walking them again would silently write wrong pointers. Guest code has not run in an image still being fixed, so the file is what memory held."""
    vm,size,start,length,protection=image.segments[segment]
    return bytearray(bytes(image.data[start+offset:start+min(offset+span,length)]).ljust(span,b'\0'))

def chained_fixups(machine,image,images,main):
    if image.chains is None: return
    offset,length=image.chains
    if offset+length>len(image.data): raise ValueError('Chained fixups exceed image bounds')
    if length>16*1024*1024: raise ValueError(f'Chained-fixups metadata exceeds budget: {image.path}')
    data=bytes(image.data[offset:offset+length])
    def unpack(fmt,position):
        if position<0 or position+struct.calcsize(fmt)>len(data): raise ValueError('Truncated chained-fixups data')
        return struct.unpack_from(fmt,data,position)
    version,starts,imports,symbols,count,fmt,symbol_format=unpack('<7I',0)
    if version or symbol_format: raise ValueError('Unsupported chained-fixups version/symbol format')
    if count>65536 or symbols>len(data): raise ValueError('Invalid chained import table')
    table=[]
    for i in range(count):
        if fmt in (1,2):
            stride=4 if fmt==1 else 8; raw=unpack('<I',imports+i*stride)[0]
            ordinal=import_ordinal(raw&255,8)
            weak=(raw>>8)&1; name_offset=raw>>9
            addend=unpack('<i',imports+i*stride+4)[0] if fmt==2 else 0
        elif fmt==3:
            raw,addend=unpack('<Qq',imports+i*16)
            ordinal=import_ordinal(raw&65535,16)
            weak=(raw>>16)&1; name_offset=raw>>32
        else: raise ValueError('Unsupported chained import format')
        start=symbols+name_offset; end=data.find(b'\0',start)
        if start>=len(data) or end<0: raise ValueError('Invalid chained import name')
        table.append((ordinal,data[start:end].decode('utf8'),weak,addend))
    segment_count=unpack('<I',starts)[0]
    if segment_count>len(image.segments): raise ValueError('Invalid chained segment count')
    base=min(vm for vm,size,off,length,prot in image.segments if prot and off==0)+image.slide
    for segment in range(segment_count):
        relative=unpack('<I',starts+4+segment*4)[0]
        if not relative: continue
        position=starts+relative
        size,page_size,pointer_format,segment_offset,max_pointer,pages=unpack('<IHHQIH',position)
        if size<22+2*pages or position+size>len(data) or page_size not in (4096,16384): raise ValueError('Invalid chained page table')
        authenticated=pointer_format in (1,9,12)
        if pointer_format not in (1,2,6,9,12): raise ValueError(f'Unsupported chained pointer format {pointer_format}')
        if authenticated and not getattr(image,'unsigned_auth',False): raise ValueError('ARM64e chained pointers require explicit unsigned-pointer emulation')
        if base+segment_offset!=image.segments[segment][0]+image.slide: raise ValueError('Chained segment offset mismatch')
        for page in range(pages):
            first=unpack('<H',position+22+page*2)[0]
            if first==65535: continue
            if first&32768: raise ValueError('Multiple chains per page are not yet supported')
            page_base=base+segment_offset+page*page_size; address=page_base+first
            segment_start=image.segments[segment][0]+image.slide
            span=min(page_size,segment_start+image.segments[segment][1]-page_base)
            if span<=0 or first+8>span: raise ValueError('Chained page exceeds image segment')
            image.address(segment,page_base-segment_start)
            ensure=getattr(image,'ensure',None)
            if ensure is not None: ensure(page_base,span)
            page_data=original_page(image,segment,page_base-segment_start,span)
            while True:
                if address<page_base or address+8>page_base+span: raise ValueError('Chained pointer exceeds page bounds')
                raw=struct.unpack_from('<Q',page_data,address-page_base)[0]
                next_pointer=(raw>>51)&(2047 if authenticated else 4095)
                bound=bool(raw&(1<<62)) if authenticated else bool(raw>>63)
                auth=authenticated and bool(raw>>63)
                if bound:
                    ordinal=raw&((1<<24)-1 if not authenticated or pointer_format==12 else 65535)
                    if ordinal>=len(table): raise ValueError('Chained bind ordinal exceeds import table')
                    library,name,weak,addend=table[ordinal]
                    if authenticated:
                        pointer_addend=0 if auth else (raw>>32)&0x7ffff
                        if pointer_addend&0x40000: pointer_addend-=1<<19
                    else: pointer_addend=(raw>>24)&255
                    value=symbol_address(image,library,name,weak,images,main)+addend+pointer_addend
                elif authenticated:
                    if auth: value=base+(raw&0xffffffff)
                    else:
                        target=raw&((1<<43)-1); high8=(raw>>43)&255
                        value=(target+(image.slide if pointer_format==1 else base))|high8<<56
                else:
                    target=raw&((1<<36)-1); high8=(raw>>36)&255
                    value=((target|high8<<56)+base) if pointer_format==6 else ((target+image.slide)&((1<<56)-1))|high8<<56
                struct.pack_into('<Q',page_data,address-page_base,value&((1<<64)-1))
                if not next_pointer: break
                address+=next_pointer*(8 if authenticated else 4)
            machine.mem_write(page_base,bytes(page_data))

class Loader:
    """A per-execution loader; dlopen uses the same cache and memory budget.

    The optional bridge provides explicit host implementations for core imports.
    It never treats an installed x86 library as ARM64 executable code.
    """
    def __init__(self,machine,main_path,root,already_mapped,bridge=None,shared_cache=None):
        self.allow_arm64e=bridge is not None and hasattr(bridge,'pager') and bridge.pager.unsigned_auth
        # One or more ordered library roots (e.g. Darling prefix, extracted
        # Xcode first-launch payloads). Each is a containment bound like dyld's
        # search order: the first root holding a file wins.
        roots=[root] if isinstance(root,(str,Path)) else list(root)
        if not roots or len(roots)>16: raise ValueError('Library roots must contain 1 to 16 directories')
        self.roots=tuple(Path(r).resolve() for r in roots); self.root=self.roots[0]
        self.machine=machine; self.main=Image(main_path,0,self.allow_arm64e)
        self.images=[self.main]; self.cache={self.main.path:self.main}; self.budget=already_mapped; self.bridge=bridge
        self.main.resolver_bridge=bridge
        # A nested helper app (Xcode.app/Contents/Applications/DeviceHub.app)
        # reaches its container's frameworks through @loader_path rpaths, so the
        # containment bound is the OUTERMOST enclosing .app bundle.
        apps=[p for p in self.main.path.parents if p.suffix=='.app']
        bundle=apps[-1] if apps else self.main.path.parent
        admitted=tuple(Path(b).resolve() for b in os.environ.get('LUMENWING_VIEW_BUNDLES','').split(':') if b) # the run's admitted bundles, as the file view has them
        self.allowed_roots=(*(Path(base) for root in self.roots for base in view_bases(root)),bundle,*admitted)
        # Xcode builds bundles after the guest starts. Do not walk symlink
        # targets in the writable tree or overlay system install names.
        home=os.environ.get('LUMENWING_WRITABLE_ROOT')
        self.product_root=Path(home).resolve() if home else None
        self.shared_cache=shared_cache; self.cached_images={}
        self.translation_cache=getattr(machine,'translation_cache',None)
        if self.translation_cache is not None:
            self.translation_cache.register_macho_image(self.main)
            if shared_cache is not None: self.translation_cache.register_shared_cache(shared_cache)
        from arm64_memory import Budget,ImagePager
        if bridge is not None and hasattr(bridge,'pager'):
            self.memory_budget=bridge.pager.budget
        else: self.memory_budget=Budget(MAX_BYTES-already_mapped)
        self.image_pager=ImagePager(machine,self.memory_budget)
        if bridge is not None:
            bridge.memory_pager=self.image_pager
            if hasattr(bridge,'pager'): bridge.pager.fallback=self.image_pager
        self.fixed=set(); self.handles={}; self.last_error=None; self.unavailable_weak_libraries=[]
        self.operation={}
        self.initializers_scheduled=set(); self.initialized=set(); self.initializer_arguments=(); self.objc_delivered=set(); self.load_notified=set()
        # Native mode: an image's calls that have not started, so a dlopen can run them first as dyld does.
        self.pending_initializers={}
        self.hidden_from_flat=[]; self.failed_opens=[]; self.failed_lookups=[]
        self.delayed=set() # Paths of images in dyld's delayLoaded list: mapped and bound, otherwise unseen.
        if bridge is not None: bridge.loader=self
    @property
    def library_paths(self): return [str(i.path) for i in self.images[1:] if hasattr(i,'sections')]
    def main_header(self):
        """Address of the main executable's Mach-O header in guest memory."""
        return min(vm for vm,size,off,length,prot in self.main.segments if off==0 and prot)+self.main.slide
    def resolve(self,name,image):
        product_root=getattr(self,'product_root',None)
        if product_root and name.startswith(('/var/root/','/private/var/root/')):
            product=(product_root/name.lstrip('/')).resolve()
            if product.is_relative_to(product_root/'private/var/root') and product.is_file():
                return product
        if name.startswith('@loader_path/'): candidates=[image.path.parent/name[len('@loader_path/'):]]
        elif name.startswith('@executable_path/'): candidates=[self.main.path.parent/name[len('@executable_path/'):]]
        elif name.startswith('@rpath/'):
            # The rpaths of every image on the load chain, nearest first, then the main executable. Real dyld does this; only the requester and the main executable were read here. Measured, r70, by reading the real files, work/claude-2/rpath-chain.py: real XCBProjectModel's sixth rpath is the only one reaching real SWBLibc, for real SWBUtil three levels below it.
            # The rpaths of a dlopen's caller are not read here, though real dyld reads them too: a library they alone would find stops by name below.
            candidates=[];seen=[]
            for owner in (image,*reversed(self.__dict__.get('load_chain',[])),self.main):
                if any(owner is other for other in seen):continue
                seen.append(owner)
                for path in getattr(owner,'info',{}).get('rpaths',()):
                    expanded=audit.expand(path,owner.path,self.main.path)
                    if path.startswith('@'): candidates.append(Path(expanded)/name[len('@rpath/'):])
                    else: # under each root, then at its own absolute path, as an absolute install name is (below); the containment check still applies.
                        # Measured need 2026-12-06: a program linked with -rpath <Xcode toolchain>/usr/lib, to load the real sourcekitd.framework.
                        candidates.extend(r/expanded.lstrip('/')/name[len('@rpath/'):] for r in self.roots);candidates.append(Path(expanded)/name[len('@rpath/'):])
        elif name.startswith('/'):
            # In the view under each root, and at its own absolute path: the app bundle appears there, as the kernel's host_path shows it, so real
            # plugin loads by full path resolve. The containment check below keeps every other host path out.
            candidates=[*(r/name.lstrip('/') for r in self.roots),Path(name)]
        else: raise ValueError('Relative library install names are unsupported')
        resolved=[path.resolve() for path in candidates]
        cache=self.__dict__.get('cache')
        if cache:
            for path in resolved:
                if path in cache: return path
        if name.startswith('@rpath/'):
            # dyld2.cpp:3711 (loadPhase5check pass 1): "an install name starting with @rpath should match by install name, not just real path".
            # Measured need: IDESwiftPackageUI loads @rpath/SwiftBuild then @rpath/SWBProjectModel without SWBBuildService's Frameworks rpath (r91).
            for loaded in self.__dict__.get('images',()):
                ident=loaded.install_name() if callable(getattr(loaded,'install_name',None)) else getattr(loaded,'info',{}).get('install_name')
                if ident==name and getattr(loaded,'path',None) is not None: return loaded.path
        for path in resolved:
            if product_root and name.startswith(('@loader_path/','@executable_path/','@rpath/')) and path.is_relative_to(product_root/'private/var/root') and path.is_file():
                return path
            if any(path.is_relative_to(root) for root in self.allowed_roots) and path.is_file(): return path
        return None
    def check_registration(self,image):
        if getattr(image,'routines',False) and self.bridge is None: raise ValueError(f'Dylib initializers require a callback bridge: {image.path}')
        for name,address,size,flags in image.sections:
            if not size: continue
            if flags&255==10 or (flags&255 in (9,0x16) and self.bridge is None):
                raise ValueError(f'Dylib initializers/terminators are not implemented: {image.path} ({name})')
            if 0x11 <= flags&255 <= 0x15 and (self.bridge is None or flags&255 in (0x14,0x15)):
                raise ValueError(f'Darwin TLS registration is not implemented: {image.path} ({name})')
            if name in ('__objc_classlist','__objc_catlist','__objc_nlclslist','__objc_nlcatlist') and self.bridge is None:
                raise ValueError(f'Objective-C image registration is not implemented: {image.path} ({name})')
    def finish_incomplete(self,library):
        """An image whose dependencies were not all loaded: a load stopped by name partway, and is being retried after a fix. Without this the retry finds the image cached and carries on with some missing. An image still on the chain is a cycle, not incomplete."""
        if any(library is other for other in self.__dict__.get('load_chain',[])):return
        if not hasattr(library,'dependencies') or len(library.dependencies)>=len(getattr(library,'info',{}).get('libraries',())):return
        library.dependencies=[]
        self.load_dependencies(library)
    def map_library(self,path,parsed=None):
        if path in self.cache:
            self.finish_incomplete(self.cache[path])
            return self.cache[path]
        library=parsed if parsed is not None else Image(path,image_slide(len(self.images)),self.allow_arm64e)
        library.resolver_bridge=self.bridge
        self.check_registration(library)
        self.images.append(library); self.cache[path]=library
        self.image_pager.register(library)
        if self.translation_cache is not None: self.translation_cache.register_macho_image(library)
        self.load_dependencies(library)
        return library
    def load_cached(self,name):
        """A cached image by canonical name, brought into the process once with its dependencies."""
        if name not in self.cached_images:
            cached=self.shared_cache.image(name); self.check_registration(cached)
            cached.resolver_bridge=self.bridge
            self.shared_cache.active_images.add(cached.address)
            self.cached_images[name]=cached; self.images.append(cached)
            self.load_dependencies(cached)
        return self.cached_images[name]
    def load_dependencies(self,image):
        chain=self.__dict__.setdefault('load_chain',[]);chain.append(image)
        try:self.load_each_dependency(image)
        finally:chain.pop()
    def load_each_dependency(self,image):
        for dependency in image.info['libraries']:
            proxy=self.bridge.library(dependency['path']) if self.bridge is not None else None
            if proxy is not None:
                if proxy not in self.images: self.images.append(proxy)
                image.dependencies.append(proxy); continue
            if self.shared_cache is not None and dependency['path'].startswith('/'):
                # Most edges in a large framework graph name an image already
                # loaded by its canonical install name. Keep proxy precedence,
                # then reuse that exact image without resolving its name again.
                cached=self.cached_images.get(dependency['path'])
                if cached is not None:
                    image.dependencies.append(cached);continue
                canonical=self.shared_cache.canonical(dependency['path'])
                if canonical in self.shared_cache.images:
                    image.dependencies.append(self.load_cached(canonical));continue
            path=self.resolve(dependency['path'],image)
            if path is None:
                if dependency['weak']:
                    self.unavailable_weak_libraries.append(dict(image=str(image.path),library=dependency['path'],reason='not-found'))
                    image.dependencies.append(None); continue
                raise ValueError(f'ARM64 runtime library unavailable: {dependency["path"]} (required by {image.path})')
            if path in self.cache:
                self.finish_incomplete(self.cache[path])
                image.dependencies.append(self.cache[path]); continue
            try: library=Image(path,image_slide(len(self.images)),self.allow_arm64e)
            except UnavailableArchitecture as exc:
                if not dependency['weak']: raise
                self.unavailable_weak_libraries.append(dict(image=str(image.path),library=dependency['path'],reason=str(exc)))
                image.dependencies.append(None); continue
            # A weak edge only excuses an unavailable direct image. Missing
            # required descendants of a successfully loaded image still fail.
            image.dependencies.append(self.map_library(path,library))
    def fix_new_images(self):
        pending=[i for i in self.images if hasattr(i,'sections') and i.path not in self.fixed]
        for image in pending:
            if isinstance(image,Image): rebase(self.machine,image)
        for image in (i for i in pending if isinstance(i,Image)):
            self.operation=dict(phase='binding',image=str(image.path))
            flat=[i for i in self.images if i not in self.hidden_from_flat] # What flat-namespace binds can see.
            chained_fixups(self.machine,image,flat,self.main)
            if image.fixups[5]: raise ValueError('Weak-definition coalescing is not yet supported')
            bind(self.machine,image,*image.fixups[2:4],flat,self.main)
            bind(self.machine,image,*image.fixups[6:8],flat,self.main)
        # All class/superclass metadata pointers must be fixed before any
        # Objective-C image is registered, including across dylib boundaries.
        for image in pending:
            if self.bridge is not None:
                self.operation=dict(phase='registering-metadata',image=str(image.path))
                self.bridge.register_tls(image)
                self.bridge.objc.register_image(image)
        for image in pending:
            self.fixed.add(image.path)
    def close(self):
        for image in self.images:
            if isinstance(image,Image): image.close()
    SYSTEM='/usr/lib/libSystem.B.dylib'
    @property
    def native_runtime(self): return getattr(self.bridge,'native_runtime',False)
    def initialize(self):
        from arm64_cache_headers import checked_headers
        with checked_headers(self.shared_cache):return self._initialize()
    def _initialize(self):
        self.check_registration(self.main)
        self.load_dependencies(self.main)
        if self.native_runtime and self.SYSTEM not in self.cached_images:
            # dyld always brings libSystem into a process, even for an image that does not link it.
            self.load_cached(self.SYSTEM)
        if self.native_runtime: self.partition_delay_loads(self.images,[self.main,self.cached_images[self.SYSTEM]])
        self.fix_new_images()
        if self.native_runtime: self.apply_function_variants()
        return self
    def apply_function_variants(self):
        """dyld's launch step: "If dylibs in dyld cache have any function-variants, select which variant to use", writing each
        chosen implementation into the cache's slot, which is zero in the file. Rule from source: the first entry whose flags are
        all true wins, and the default is last. Per-process flag 2 is absent from public dyld and read as mte_enabled, from the
        order Xcode's own tools list the names, so inferred: this process has no memory tagging, so it is false. Anything else
        stops by name. Keys are off on this CPU, so the pointers stay unsigned."""
        self.function_variants=[]
        for entry in self.shared_cache.function_variants():
            chosen=None
            if entry['kind']!=1: raise ValueError(f"Function variant table kind {entry['kind']} at {entry['location']:#x} is not implemented")
            for implementation,another,flags in entry['rows']:
                if another: raise ValueError(f"Nested function variant table at {entry['location']:#x} is not implemented")
                unknown=[flag for flag in flags if flag!=2]
                if unknown: raise ValueError(f"Per-process function variant flags {unknown} at {entry['location']:#x} are not implemented")
                if not flags: chosen=entry['header']+implementation; break
            if chosen is None: raise ValueError(f"Function variant table at {entry['location']:#x} has no default")
            self.bridge.read(entry['location'],8) # Maps the page first, so the value is what the guest sees and it stays.
            self.machine.mem_write(entry['location'],struct.pack('<Q',chosen))
            self.function_variants.append(dict(slot=hex(entry['location']),implementation=hex(chosen)))
    def partition_delay_loads(self,new,roots):
        """dyld's RuntimeState::partitionDelayLoads. New images start delayed; whatever a root reaches without
        following a delay-init link is not. A delayed image is mapped and bound, but its initializers do not run, objc4
        and load observers are not told, and the image APIs and flat lookups do not see it. A client activates one by
        calling dlopen on it, which comes back here with that image as the root.
        dyld also follows dynamic references (weak-def and flat lookups). At launch this runs before fixups so there are
        none; a later flat bind from a disk image into a delayed image is not modelled."""
        self.delayed.update(i.path for i in new if hasattr(i,'sections'))
        self.delayed_changes=self.__dict__.get('delayed_changes',0)+1
        stack=list(roots)
        while stack:
            image=stack.pop()
            if image is None or not hasattr(image,'sections') or image.path not in self.delayed: continue
            self.delayed.discard(image.path)
            stack.extend(dependency for dependency,record in zip(image.dependencies,image.info['libraries']) if not record.get('delay'))
    def bottom_up(self,roots=None):
        """Images with dependencies before their dependents: all of them, or those reached from roots.

        As in dyld, upward links do not order anything: they exist to allow cycles such as
        CoreFoundation's link to Foundation. Their targets are visited once the walk is done.
        As in dyld's runInitializersBottomUp, a delayed image is walked through but not itself included.
        """
        ordered=[]; visited=set(); upward=[]
        def visit(image):
            if not hasattr(image,'sections') or image.path in visited: return
            visited.add(image.path)
            for dependency,record in zip(image.dependencies,image.info['libraries']):
                if record.get('upward'): upward.append(dependency)
                else: visit(dependency)
            ordered.append(image)
        for image in (self.images if roots is None else roots): visit(image)
        while upward: visit(upward.pop(0))
        return [image for image in ordered if image.path not in self.delayed]
    def listed_images(self):
        """The order dyld's image APIs report: the main executable first, then the others."""
        # Asked once per index when guest code loops over the images, so the walk is kept until a load or an activation changes its inputs.
        key=(len(self.images),len(self.delayed),self.__dict__.get('delayed_changes',0),sum(len(getattr(image,'dependencies',())) for image in self.images))
        kept=self.__dict__.get('listed_kept')
        if kept is None or kept[0]!=key:
            kept=self.listed_kept=(key,[self.main]+[image for image in self.bottom_up() if image is not self.main])
        return kept[1]
    @staticmethod
    def has_objc(image): return any(name=='__objc_imageinfo' for name,address,size,flags in image.sections)
    def take_unmapped_objc_images(self):
        """ObjC images not yet delivered to objc4's map_images, in bottom-up order as it requires."""
        images=[image for image in self.bottom_up() if self.has_objc(image) and image.path not in self.objc_delivered]
        self.objc_delivered.update(image.path for image in images)
        return images
    def initializer_jobs(self,image):
        jobs=[]; read=getattr(self.bridge,'read',self.machine.mem_read)
        if image.routines: jobs.append(image.routines)
        for name,address,size,flags in image.sections:
            kind=flags&255
            if kind not in (9,0x16) or not size: continue
            stride=8 if kind==9 else 4
            if size%stride or size//stride>4096: raise ValueError('Invalid initializer-array size')
            data=bytes(read(address,size))
            base=image.address if hasattr(image,'cache') else min(vm for vm,length,off,span,prot in image.segments if off==0 and prot)+image.slide
            for offset in range(0,size,stride):
                target=struct.unpack_from('<Q' if stride==8 else '<I',data,offset)[0]
                if kind==0x16: target+=base
                if not target: continue
                if not any(vm+image.slide<=target<vm+image.slide+length and prot&4 for vm,length,off,span,prot in image.segments):
                    raise ValueError('Initializer is outside its image executable segments')
                jobs.append(target)
        return jobs
    def take_initializers(self,roots=None):
        from arm64_callbacks import Invocation
        native=self.native_runtime; calls=[]
        if native:
            # dyld runs libSystem's initializer before any other, so objc4 exists by the time
            # the rest are scheduled. The caller asks again once this returns.
            system=self.cached_images.get(self.SYSTEM)
            if system is not None and system.path not in self.initializers_scheduled:
                self.initializers_scheduled.add(system.path)
                jobs=self.initializer_jobs(system)
                calls=[Invocation(target,self.initializer_arguments,label=str(system.path)+' initializer') for target in jobs]
                if calls: calls[-1].complete=lambda path=system.path:self.initialized.add(path)
                return calls
            # dyld's notifyLoad: load observers, then objc4, then each image's +load and initializers.
            fresh=[image for image in self.bottom_up(roots) if image.path not in self.initializers_scheduled]
            calls.extend(self.bridge.image_notifier_calls(self.bridge.image_notifiers,[i for i in fresh if i.path not in self.load_notified]))
            self.load_notified.update(i.path for i in self.bottom_up(roots))
            mapped=self.bridge.objc_mapped_call(self.take_unmapped_objc_images()) if self.bridge.objc_mapped is not None else None
            if mapped is not None: calls.append(mapped)
        for image in self.bottom_up(roots):
            if image.path in self.initializers_scheduled: continue
            self.operation=dict(phase='scheduling-initializers',image=str(image.path))
            start=len(calls)
            if self.bridge is not None: calls.extend(self.bridge.objc.take_load_calls(image))
            if native and self.has_objc(image):
                # dyld tells objc4 first so +load methods run before the image's own initializers.
                load=self.bridge.objc_init_call(image)
                if load is not None: calls.append(load)
            jobs=self.initializer_jobs(image)
            self.initializers_scheduled.add(image.path)
            if not jobs: self.initialized.add(image.path)
            for target in jobs: calls.append(Invocation(target,self.initializer_arguments,label=str(image.path)+' initializer'))
            if jobs: calls[-1].complete=lambda path=image.path:self.initialized.add(path)
            if native and len(calls)>start:
                # Starting an image claims all of it: a dlopen from inside its initializer must not run the rest early.
                own=calls[start:]; self.pending_initializers[image.path]=own
                begin=lambda path=image.path:self.pending_initializers.pop(path,None)
                for call in own: call.begin=begin
        return calls
    def take_initializers_for(self,image):
        """What dlopen runs before it returns, per dyld's runInitializersBottomUpPlusUpwardLinks: newly loaded
        images, then whatever in the opened image's closure has not started, even if already scheduled by an outer load."""
        # A nested dlopen initializes its own dependency closure. Scheduling the
        # entire launch graph here can run unrelated constructors during libSystem
        # initialization, before their C++ runtime has initialized.
        calls=self.take_initializers([image])
        for member in self.bottom_up([image]):
            for call in self.pending_initializers.pop(member.path,()): calls.append(call.claim())
        return calls
    def image_containing(self,address):
        hits = self.__dict__.setdefault('image_address_hits', {})
        image = hits.get(address)
        if image is not None:
            return image
        for image in self.images:
            if not any(prot and vm + image.slide <= address < vm + image.slide + size
                       for vm, size, _, _, prot in getattr(image, 'segments', ())):
                continue
            # Loaded images are appended in lookup order. A later image cannot
            # supersede a positive match, while a miss can change after dlopen.
            if len(hits) >= 8192:
                hits.clear()
            hits[address] = image
            return image
        return None
    # <dlfcn.h>. Darling's copy of Apple's header and dyld's DyldAPIs.cpp agree on these.
    RTLD_LOCAL=4; RTLD_NOLOAD=0x10; RTLD_FIRST=0x100
    RTLD_NEXT=(1<<64)-1; RTLD_DEFAULT=(1<<64)-2; RTLD_SELF=(1<<64)-3; RTLD_MAIN_ONLY=(1<<64)-5
    def open_failed(self,name,mode,caller,reason):
        # Recorded in the trace: a NULL here may be true, or may be a file this view lacks but a real Mac has.
        self.failed_opens.append(dict(path=name,mode=hex(mode),caller=hex(caller),reason=reason))
        self.last_error=f'dlopen({name}, 0x{mode:04X}): {reason}'; return 0
    def missing_open_dependency(self,image,seen=None):
        """Preflight a new dlopen closure before mapping or publishing any image.

        A missing required descendant is an ordinary dlopen failure. Discover it
        before map_library changes the image list, pager or Objective-C state;
        a later successful open must not bind against a failed partial load.
        Existing initialized/fixed images and explicit proxies retain precedence.
        Unsupported formats and runtime operations still raise normally.
        """
        if seen is None:seen=set()
        key=str(image.path)
        if key in seen:return None
        seen.add(key)
        chain=self.__dict__.setdefault('load_chain',[]);chain.append(image)
        try:
            for dependency in image.info['libraries']:
                name=dependency['path']
                if self.bridge is not None and self.bridge.library(name) is not None:continue
                canonical=self.shared_cache.canonical(name) if self.shared_cache is not None and name.startswith('/') else None
                if canonical is not None and canonical in self.shared_cache.images:
                    child=self.cached_images.get(canonical)
                    if child is not None and child.path in self.fixed and child.path not in self.delayed:continue
                    if child is None:child=self.shared_cache.image(canonical)
                else:
                    path=self.resolve(name,image)
                    if path is None:
                        if dependency['weak']:continue
                        return f'Library not loaded: {name} (required by {image.path}); Reason: library not found'
                    child=self.cache.get(path)
                    if child is not None and child.path in self.fixed and child.path not in self.delayed:continue
                    if child is None:
                        try:child=Image(path,image_slide(len(self.images)),self.allow_arm64e)
                        except UnavailableArchitecture:
                            if dependency['weak']:continue
                            raise
                missing=self.missing_open_dependency(child,seen)
                if missing:return missing
            return None
        finally:chain.pop()
    def open_native(self,name,caller,mode):
        """dyld's dlopen_from: cached images by install name or alias, then files in the view."""
        if (self.SYSTEM not in self.cached_images or self.cached_images[self.SYSTEM].path not in self.initialized) and not os.environ.get('LUMENWING_SIM_ROOT'):
            # A simulator process is exempt: the iOS 27.2 simulator's libSystem initializer itself dlopens /usr/lib/system/libsystem_notify.dylib,
            # which its cache does not link to libSystem (measured 2026-11-30); real dyld allows dlopen from an initializer.
            raise ValueError(f'dlopen of {name} while libSystem is initializing is not implemented')
        if '/' not in name:
            # A leaf name: Apple's dyld2.cpp searches the fallback paths, /usr/local/lib then /usr/lib. The current directory it tries first is / here, which holds no libraries. Measured asker: real diskarbitrationd's optional libCoreStorage.dylib; its code takes NULL.
            for folder in ('/usr/local/lib','/usr/lib'):
                full=f'{folder}/{name}'
                if self.shared_cache.canonical(full) in self.shared_cache.images or self.resolve(full,self.main) is not None:name=full;break
            else:return self.open_failed(name,mode,caller,'Library not found'),None
        cached=self.shared_cache.canonical(name) if name.startswith('/') else None
        before=len(self.images);preview=None
        if cached in self.shared_cache.images:
            present=self.cached_images.get(cached)
            load=lambda:self.load_cached(cached)
        else:
            path=self.resolve(name,self.image_containing(caller) or self.main)
            if path is None: return self.open_failed(name,mode,caller,'Library not found'),None
            present=self.cache.get(path)
            if present is not None and hasattr(present,'sections') and present.path not in self.fixed: present=None
            self.bridge.recent[-1]['resolvedPath']=str(path) # recent also holds quiet calls, which events omits.
            load=lambda:self.map_library(path,preview)
        # dyld's getLoader skips the delayed list for RTLD_NOLOAD, and NOLOAD never activates an image.
        if mode&self.RTLD_NOLOAD:
            if present is None or present.path in self.delayed: return self.open_failed(name,mode,caller,'image not already loaded'),None
            image=present
        else:
            if present is None or present.path in self.delayed:
                preview=self.shared_cache.image(cached) if cached in self.shared_cache.images else self.cache.get(path)
                if preview is None:preview=Image(path,image_slide(len(self.images)),self.allow_arm64e)
                missing=self.missing_open_dependency(preview)
                if missing:return self.open_failed(name,mode,caller,missing),None
            image=load()
            unfixed=[i for i in self.images if hasattr(i,'sections') and i.path not in self.fixed]
            self.partition_delay_loads(unfixed or self.images[before:],[image])
            self.fix_new_images()
        # RTLD_LOCAL only affects the top image, when it is the load that brought it in; a later global open unhides it.
        if mode&self.RTLD_LOCAL:
            if present is None: self.hidden_from_flat.append(image)
        elif image in self.hidden_from_flat: self.hidden_from_flat.remove(image)
        return self.handle_for(image)|(1 if mode&self.RTLD_FIRST else 0),image
    LC_LAZY_LOAD_DYLIB_INFO=0x3a
    def lazy_load_entries(self,image):
        """Each LazyLoadDylibLinkEdit of an image, per dyld's mach_o/LazyLoadDylib.h. Field offsets are from the image header."""
        base=image.address if hasattr(image,'cache') else min(vm for vm,size,off,length,prot in image.segments if off==0 and prot)+image.slide
        read=lambda address,size:bytes(self.bridge.read(address,size))
        count,size=struct.unpack('<II',read(base+16,8)); commands=read(base+32,size); offset=0; entries=[]
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==self.LC_LAZY_LOAD_DYLIB_INFO:
                dataoff,datasize=struct.unpack_from('<II',commands,offset+8)
                vm,span,fileoff,filesize,prot=getattr(image,'linkedit',None) or next(s for s in image.segments if s[2]<=dataoff and dataoff+datasize<=s[2]+s[3]) # a cached image's segments lie in several files
                blob=read(vm+image.slide+dataoff-fileoff,datasize)
                path,flag,flags,pointer_format,chain,symbols,table=struct.unpack_from('<IIHHIII',blob)
                entries.append(dict(path=blob[path:].split(b'\0',1)[0].decode('utf8'),flag=base+flag,weak=bool(flags&1),prebound=bool(flags&2),format=pointer_format,chain=base+chain,
                    symbols=[blob[o:].split(b'\0',1)[0].decode('utf8') for o in struct.unpack_from(f'<{symbols}I',blob,table)]))
            offset+=length
        return entries
    def lazy_load(self,flag,header):
        """dyld's APIs::_dyld_lazy_load(flag, mh): dlopen one lazy dependency with RTLD_FIRST, bind its pointers, set the flag.

        Flag bit 1 is absent from public dyld, whose code still says lazy linking is unsupported in the cache. In the 27.2
        cache that bit is on 93 of 95 entries and every slot of those already holds its export (470 of 470, work/claude-2/
        lazy-check.py), so it is read as prebound: nothing to bind. That reading is inferred from this data."""
        from arm64_callbacks import Sequence
        image=self.image_containing(header)
        if image is None: raise ValueError(f'_dyld_lazy_load for an unknown image header {header:#x}')
        entry=next((item for item in self.lazy_load_entries(image) if item['flag']==flag),None)
        if entry is None: return 0 # dyld's walk matches no entry, and so does nothing.
        handle,target=self.open_native(entry['path'],header,self.RTLD_FIRST)
        if not handle and not entry['weak']: raise ValueError(f"lazy load of '{entry['path']}' failed: {self.last_error}") # dyld halts.
        def finish():
            if struct.unpack('<I',bytes(self.bridge.read(flag,4)))[0]==0 and not entry['prebound']: self.bind_lazy(entry,target)
            self.bridge.read(flag,4); self.machine.mem_write(flag,struct.pack('<I',1))
        pending=self.take_initializers_for(target) if handle else []
        if pending: return Sequence(pending,result=lambda:(finish(),0)[1])
        finish(); return 0
    def bind_lazy(self,entry,target):
        """dyld's forEachLazyLoadDylibSymbol on DYLD_CHAINED_PTR_ARM64E_USERLAND, per the SDK's fixup-chains.h. A failed weak
        load leaves target None and writes 0. Keys are off on this CPU, so pointers stay unsigned."""
        # 6 is DYLD_CHAINED_PTR_64_OFFSET (simulator libraries): bit 63 bind, bits 51-62 next in 4-byte units, ordinal 24 bits, addend 8 bits; a chain may also
        # rebase (target 36 bits from the image's base, high8 8 bits), fixup-chains.h.
        plain=entry['format']==6
        if entry['format'] not in (6,9): raise ValueError(f"Lazy pointer format {entry['format']} is not implemented: {entry['path']}")
        position=entry['chain']; cache=self.shared_cache
        while True:
            # Slide processing rewrites what it covers, so a cached chain is read from the file, not from guest memory.
            cached=False
            if cache is not None:
                try: cache.mapping(position); cached=True
                except ValueError: pass
            raw=struct.unpack('<Q',cache.read(position,8) if cached else bytes(self.bridge.read(position,8)))[0]
            step=(raw>>51)&(4095 if plain else 2047)
            if plain and not raw>>63: raise ValueError(f"Lazy chain with a rebase is not implemented: {entry['path']}")
            if raw>>(63 if plain else 62)&1:
                ordinal=raw&(0xffffff if plain else 0xffff); value=0
                if ordinal>=len(entry['symbols']): raise ValueError(f"Lazy bind ordinal {ordinal} exceeds the symbol list of {entry['path']}")
                if target is not None:
                    value=find_export(target,entry['symbols'][ordinal])
                    if value is None:
                        if not entry['weak']: raise ValueError(f"lazy load of '{entry['path']}' failed to find symbol '{entry['symbols'][ordinal]}'") # dyld halts.
                        value=0
                if plain and value: value+=(raw>>24)&255
                self.bridge.read(position,8); self.machine.mem_write(position,struct.pack('<Q',value))
            if not step: return
            position+=step*(4 if plain else 8)
    def handle_for(self,image):
        handle=next((h for h,i in self.handles.items() if i is image),None)
        if handle is None:
            handle=0x6100000000+len(self.handles)*16; self.handles[handle]=image
        return handle
    def open(self,name,caller):
        owner=next((i for i in self.images if isinstance(i,Image) and any(vm+i.slide<=caller<vm+i.slide+size for vm,size,off,length,prot in i.segments if prot)),self.main)
        path=self.resolve(name,owner)
        if path is None:
            self.last_error=f'Library not found: {name}'; return 0
        if self.bridge is not None: self.bridge.recent[-1]['resolvedPath']=str(path) # recent also holds quiet calls, which events omits.
        image=self.map_library(path); self.fix_new_images()
        return self.handle_for(image)
    def search_closure(self,image,symbol,include_self,searched):
        """dyld's dlsymSelf and dlsymNext: the image, then what it links, depth first. Upward and delay-init links are not followed."""
        if image is None or not hasattr(image,'sections') or image.path in searched: return None
        searched.add(image.path)
        if include_self:
            address=find_export(image,symbol)
            if address is not None: return address
        for dependency,record in zip(image.dependencies,image.info['libraries']):
            if record.get('upward') or record.get('delay'): continue
            address=self.search_closure(dependency,symbol,True,searched)
            if address is not None: return address
        return None
    def lookup(self,handle,name,caller=0):
        if not self.native_runtime:
            if handle not in self.handles: raise ValueError('Unsupported/invalid dlopen handle')
            image=self.handles[handle]; address=find_export(image,'_'+name)
            if address is None: self.last_error=f'Symbol not found in {image.path.name}: {name}'; return 0
            return address
        symbol='_'+name; address=None
        if handle==self.RTLD_DEFAULT:
            # Every loaded image not delayed or hidden by RTLD_LOCAL. self.images is depth first, dyld's list is not, so
            # this order can differ from a Mac's when two images export one symbol.
            label='RTLD_DEFAULT'
            address=next((value for image in self.images if hasattr(image,'sections') and image.path not in self.delayed and image not in self.hidden_from_flat and (value:=find_export(image,symbol)) is not None),None)
        elif handle==self.RTLD_MAIN_ONLY: label='RTLD_MAIN_ONLY'; address=find_export(self.main,symbol)
        elif handle in (self.RTLD_NEXT,self.RTLD_SELF):
            label='RTLD_NEXT' if handle==self.RTLD_NEXT else 'RTLD_SELF'
            image=self.image_containing(caller)
            if image is None:
                self.last_error=f'dlsym({label}, {name}): called by unknown image (caller={caller:#x})'; return 0
            address=self.search_closure(image,symbol,handle==self.RTLD_SELF,set())
        else:
            label=f'{handle:#x}'
            if handle&~1 not in self.handles:
                # dyld DyldAPIs.cpp APIs::dlsym: a handle that names no loader (NULL included) sets
                # "dlsym(%p, %s): invalid handle" and returns NULL.
                self.failed_lookups.append(dict(handle=label,symbol=name,caller=hex(caller),reason='invalid handle'))
                self.last_error=f'dlsym({label}, {name}): invalid handle'; return 0
            image=self.handles[handle&~1] # The low bit is RTLD_FIRST: staticLink search, the image and its re-exports only.
            address=find_export(image,symbol) if handle&1 else self.search_closure(image,symbol,True,set())
        if address is None:
            self.failed_lookups.append(dict(handle=label,symbol=name,caller=hex(caller)))
            self.last_error=f'dlsym({label}, {name}): symbol not found'; return 0
        return address

def load_libraries(machine,main_path,root,already_mapped):
    return Loader(machine,main_path,root,already_mapped).initialize().library_paths
