"""Bounded C memory operations for direct shared-cache function experiments."""
import os,struct
from unicorn import UcError
from arm64_bridge import HostBridge
from arm64_heap import GuestHeap,EINVAL,ENOMEM,QUANTUM

from bisect import bisect_right

class _SegmentIndex:
    """Read-only Mach-O segments in loader order. Unlike mappings they never move.

    The loader appends images after parsing their load commands. Rebuild lazily
    after a load. A page boundary can match two segments for a zero-byte
    range, so keep the first fully covering segment in original load order.
    """
    def __init__(self, images):
        self.images = images
        self.count = len(images)
        entries = []
        for image in images:
            slide = getattr(image, 'slide', 0)
            for vm, size, _, _, prot in getattr(image, 'segments', ()):
                start = vm + slide
                entries.append((start, start + size, len(entries), int(not prot & 2)))
        entries.sort()
        self.entries = entries
        self.starts = []
        self.max_end = []
        high = -1
        for start, end, _, _ in entries:
            high = max(high, end)
            self.starts.append(start)
            self.max_end.append(high)

    def immutable(self, address, length):
        end = address + length
        i = bisect_right(self.starts, address) - 1
        answer = 0
        best = len(self.entries)
        while i >= 0 and self.max_end[i] >= end:
            _, limit, order, value = self.entries[i]
            if limit >= end and order < best:
                best, answer = order, value
            i -= 1
        return answer

class CoreExports:
    """Unknown core functions are explicit traps; data comes from the real cache.

    Resolving a function import does not claim it is implemented. This permits
    lazy API failure at invocation while retaining the real library's namespace.
    """
    def __init__(self,bridge,library,known): self.bridge=bridge; self.library=library; self.known=known; self.resolved={}
    def get(self,name,default=None):
        if name in self.known: return self.known[name]
        if name in self.resolved: return self.resolved[name]
        resolved=self.bridge.cache.resolve(self.library,name)
        if resolved is None: return default
        image,record=resolved; address=record['address']
        section=next((s for s in image.sections if s[1]<=address<s[1]+s[2]),None)
        is_function=record.get('resolver') is not None or (section is not None and section[3]&0x80000400)
        if is_function:
            address=self.bridge.add_unimplemented(name,self.library)
        elif name.startswith(('_OBJC_CLASS_$_','_OBJC_METACLASS_$_')):
            class_name=name.split('$_',1)[1]; known=self.bridge.objc.names.get(class_name)
            if known is not None and self.bridge.objc.records[known]['host']:
                address=self.bridge.objc.records[known]['meta'] if name.startswith('_OBJC_METACLASS_') else known
            else: self.bridge.objc.register_class(address)
        else: address=self.bridge.pager.pointer_aliases.get(address,address)
        self.resolved[name]=address; return address
    def __contains__(self,name): return self.get(name) is not None
    def __getitem__(self,name):
        value=self.get(name)
        if value is None: raise KeyError(name)
        return value

class AllCalls:
    """Native runtime mode counts every bridge call; failures and a recent window stay traced."""
    def __contains__(self,name): return True

class NativeObjC:
    """objc4 itself runs in native mode, so the bridged runtime registers and dispatches nothing."""
    def __init__(self): self.images={}; self.names={}; self.ignored_categories=[]; self.duplicate_classes=[]
    def register_image(self,image): pass
    def take_load_calls(self,image): return []

_writable_probe=[]
def _native_writable():
    if not _writable_probe:
        import ctypes
        from unicorn.unicorn_py3.unicorn import uclib
        function=getattr(uclib,'uc_macrun_writable',None)
        if function is not None:function.argtypes=[ctypes.c_void_p,ctypes.c_uint64,ctypes.c_uint64];function.restype=ctypes.c_int
        _writable_probe.append(function)
    return _writable_probe[0]

class CacheBridge(HostBridge):
    # Guest malloc family backed by arm64_heap.GuestHeap. This is the default
    # malloc zone's C entry points only; malloc_zone_*/introspection imports
    # stay unimplemented diagnostic traps. The aligned variants are present
    # because the real Xcode 27.2 bundle imports them.
    ALLOCATOR=('_malloc','_calloc','_realloc','_reallocf','_free','_malloc_size','_malloc_good_size',
               '_malloc_type_malloc','_malloc_type_calloc','_malloc_type_realloc',
               '_posix_memalign','_aligned_alloc','_valloc','_malloc_type_aligned_alloc')
    FUNCTIONS=ALLOCATOR+('___error',
               '_memcpy','_memmove','_memset','_memcmp','_bzero','_strlen','_strcmp','_toupper','_tolower','___toupper','___tolower')
    native_objc_callbacks=None
    # enum _dyld_section_location_kind, in dyld_priv.h's order, as section names.
    SECTION_KINDS=('__swift5_protos','__swift5_proto','__swift5_types','__swift5_replace','__swift5_replac2','__swift5_acfuncs',
                   '__objc_imageinfo','__objc_selrefs','__objc_msgrefs','__objc_classrefs','__objc_superrefs','__objc_protorefs',
                   '__objc_classlist','__objc_nlclslist','__objc_stublist','__objc_catlist','__objc_catlist2','__objc_nlcatlist',
                   '__objc_protolist','__objc_fork_ok','__objc_rawisa')
    DYLD_API=frozenset(('_dyld_shared_cache_file_path','_dyld_shared_cache_for_file','_dyld_for_each_installed_shared_cache','_dyld_shared_cache_iterate_text','_dyld_has_inserted_or_interposing_libraries','__dyld_get_shared_cache_uuid','__dyld_get_image_uuid','__dyld_shared_cache_real_path','__dyld_register_func_for_add_image','__dyld_register_for_image_loads','__dyld_register_for_bulk_image_loads','__dyld_register_func_for_remove_image',
        '__dyld_image_count','__dyld_get_image_header','__dyld_get_image_name','__dyld_get_image_vmaddr_slide','__NSGetExecutablePath','__dyld_objc_class_count','__dyld_for_each_objc_class','__dyld_for_each_objc_protocol','_dyld_shared_cache_some_image_overridden','_dyld_image_path_containing_address','__dyld_lookup_section_info','__dyld_get_prog_image_header','__dyld_get_shared_cache_range','__dyld_for_objc_header_opt_ro','__dyld_for_objc_header_opt_rw','__dyld_is_preoptimized_objc_image_loaded',
        '__dyld_objc_register_callbacks','__dyld_get_lib_msg_send_offsets','__dyld_get_objc_selector','__dyld_initializer','__dyld_is_memory_immutable','_NSVersionOfLinkTimeLibrary','_dyld_get_program_sdk_version_token','_dyld_get_program_minos_version_token','_dyld_version_token_get_platform','_dyld_version_token_at_least',
        '_dyld_get_active_platform','_dyld_get_base_platform','_dyld_is_simulator_platform','_dyld_process_is_restricted','_dyld_sdk_at_least','_dyld_minos_at_least',
        '_dyld_program_sdk_at_least','_dyld_program_minos_at_least','_dyld_get_sdk_version','_dyld_get_min_os_version','_dyld_get_program_sdk_version',
        '_dyld_get_program_min_os_version','__dyld_call_with_writable_tpro_memory','__dyld_get_image_slide','__dyld_lazy_load','__dyld_stack_range','__dyld_images_for_addresses','__dyld_find_unwind_sections','__dyld_shared_cache_contains_path','_dlopen_preflight','__dyld_get_dlopen_image_header','_NSVersionOfRunTimeLibrary','_dlclose','_dladdr','_dyld_image_header_containing_address','_dyld_get_image_versions',
        '__dyld_get_swift_prespecialized_data','__dyld_find_pointer_hash_table_entry','__dyld_find_protocol_conformance','__dyld_find_foreign_type_protocol_conformance',
        '__dyld_swift_optimizations_version','__dyld_has_preoptimized_swift_protocol_conformances','__dyld_find_protocol_conformance_on_disk','__dyld_find_foreign_type_protocol_conformance_on_disk','__dyld_launch_mode',
        '__dyld_atfork_prepare','__dyld_atfork_parent','__dyld_fork_child','__dyld_dlopen_atfork_prepare','__dyld_dlopen_atfork_parent','__dyld_dlopen_atfork_child'))
    HEAP_LIMIT=1024*1024 # Upper bound on the heap's share of the bridge data mapping.
    VM_PAGE_SIZE=16384 # Darwin arm64 vm_page_size; valloc alignment.
    def __init__(self,machine,streams,cache,pager,environment=None,heap_region=None,native_runtime=False):
        super().__init__(machine,streams,environment)
        self.cache=cache; self.pager=pager; self.errno=self.alloc(bytes(4)); self.aliases=[]
        self.native_runtime=native_runtime
        if heap_region is None:
            # Self-contained default: the heap grows down from the end of the
            # bridge data mapping while permanent bridge objects (class tokens,
            # strings, TLS, errno) grow up from its start; neither can cross.
            self.heap=GuestHeap(machine,self.DATA+self.DATA_SIZE,min(self.HEAP_LIMIT,self.DATA_SIZE),lambda:self.next_data)
            self.heap_region=None
        else:
            # Opt-in: a caller-owned region that the caller has already mapped
            # read/write and charged to its mapped-memory budget.
            base,size=heap_region
            if base%16384 or size%16384 or size<65536: raise ValueError('Guest heap region must be 16 KiB aligned and at least 64 KiB')
            if self.DATA<base+size and base<self.DATA+self.DATA_SIZE: raise ValueError('Guest heap region overlaps bridge data')
            covered=base
            for start,last,protection in sorted(machine.mem_regions()):
                if start<=covered<=last:
                    if protection&3!=3: raise ValueError('Guest heap region must be mapped read/write')
                    covered=last+1
                    if covered>=base+size: break
            if covered<base+size: raise ValueError('Guest heap region is not fully mapped')
            self.heap=GuestHeap(machine,base+size,size,lambda:base); self.heap_region=(base,size)
        for name in self.FUNCTIONS:
            address=self.CODE+len(self.calls)*16
            if address+4>self.CODE+self.CODE_SIZE: raise ValueError('Bridge thunk budget exceeded')
            machine.mem_write(address,b'\xc0\x03\x5f\xd6'); self.calls[address]=name; self.exports['system'][name]=address
        if native_runtime:
            self.install_native_runtime(); return
        # Cached code uses prebound native addresses, so intercept the actual
        # core function entries as well as the experiment's own import thunks.
        names=set(self.calls.values())
        libraries={name:group for name,group in __import__('arm64_bridge').CORE_LIBRARIES.items()}
        for library,group in libraries.items():
            image=cache.image(library)
            if image is not None: cache.active_images.add(image.address)
            for name in names:
                if name not in self.exports[group]: continue
                try: address=cache.lookup(library,name)
                except ValueError: continue # Resolver bodies stay unsupported, not fabricated.
                if address is not None:
                    self.calls[address]=name; self.aliases.append(dict(library=library,symbol=name,address=hex(address)))
            for name,target in self.exports[group].items():
                if name in names: continue
                try: address=cache.lookup(library,name)
                except ValueError: continue
                if address is not None: pager.pointer_aliases[address]=target
        self.trap_dyld_functions(cache,names)
        for library,proxy in self.proxies.items(): proxy.exports=CoreExports(self,library,proxy.exports)
        # A Cocoa class may be exported from CoreFoundation while Foundation
        # supplies its public header. Every import must retain one class identity.
        for pointer,class_name in self.classes.items():
            for prefix,target in (('_OBJC_CLASS_$_',pointer),('_OBJC_METACLASS_$_',self.objc.records[pointer]['meta'])):
                for library in libraries:
                    try: address=cache.lookup(library,prefix+class_name)
                    except ValueError: continue
                    if address is not None: pager.pointer_aliases[address]=target
    def install_native_runtime(self):
        """Apple's own libSystem, libobjc and frameworks run as ordinary cached images. The
        bridge only stands in for dyld, which is the one component absent from this process:
        its functions are bridged and everything else is native code on the virtual kernel,
        apart from explicitly enabled ABI acceleration such as native memmove."""
        self.proxies={}; self.objc=NativeObjC(); self.quiet_calls=AllCalls()
        from arm64_native_memmove import install
        self.native_memmove=install(self.machine,self.cache)
        self.objc_mapped=self.objc_init=None; self.mutable_requests=[]
        self.image_notifiers=[]; self.path_strings={}
        kept=('_dlopen','_dlsym','_dlerror','__tlv_bootstrap')
        for name in kept:
            address=self.cache.lookup('/usr/lib/libSystem.B.dylib',name)
            if address is not None: self.calls[address]=name; self.aliases.append(dict(library='/usr/lib/libSystem.B.dylib',symbol=name,address=hex(address)))
        self.trap_dyld_functions(self.cache,kept)
        thunk=self.CODE+len(self.calls)*16
        self.machine.mem_write(thunk,b'\xc0\x03\x5f\xd6'); self.calls[thunk]='@dyld_mark_image_mutable'
        # A global block for _dyld_objc_mark_image_mutable: isa, flags, reserved, invoke, descriptor.
        self.mutable_block=self.alloc(struct.pack('<QIIQQ',0,0x50000000,0,thunk,0))
    def objc_cache_objects(self,kind,name):
        """[(object, ObjC image index)] from the cache's real class or protocol table. Per dyld's _dyld_for_each_objc_class these tables
        and a prebuilt closure are all that is searched. This Loader has no closure, so an on-disk image's class is never found here."""
        from arm64_objc_dyld import ObjectHashTable
        tables=self.__dict__.setdefault('objc_cache_tables',{})
        if kind not in tables:
            address=self.cache.objc_tables.get(kind)
            tables[kind]=ObjectHashTable(self.cache.read,address,self.cache.base) if address else None
        if tables[kind] is None: return []
        # The cache's tables never change, and objc4 asks about the same names many times, so each answer is read once.
        found=self.__dict__.setdefault('objc_cache_answers',{})
        key=(kind,name)
        if key not in found: found[key]=tables[kind].objects(name)
        return found[key]
    def objc_image_loaded(self,index):
        """objc_headeropt_rw_t.isLoaded(index), bit 0 of that header, which objc4 itself sets as it maps each image."""
        table=self.cache.objc_tables.get('headerInfoRW')
        if table is None: return False
        entry_size=self.__dict__.get('objc_header_entry_size')
        if entry_size is None: entry_size=self.objc_header_entry_size=struct.unpack('<I',self.read(table+4,4))[0]
        # The loaded bit itself changes as objc4 maps images, so it is always read from guest memory.
        return bool(struct.unpack('<Q',self.read(table+8+index*entry_size,8))[0]&1)
    def image_at_header(self,header):
        for image in (self.loader.images if self.loader is not None else ()):
            if not hasattr(image,'sections'): continue
            base=image.address if hasattr(image,'cache') else min(vm for vm,size,off,length,prot in image.segments if off==0 and prot)+image.slide
            if base==header: return image
        # objc4's preoptimized tables can name cached images this process did not load.
        name=next((label for label,address in self.cache.images.items() if address==header),None)
        return self.cache.image(name) if name is not None else None
    @staticmethod
    def image_header(image):
        if hasattr(image,'cache'): return image.address
        return min(vm for vm,size,off,length,prot in image.segments if off==0 and prot)+image.slide
    def image_path(self,image):
        """A permanent guest copy of an image's path; each image's string is allocated once."""
        key=str(image.path)
        if os.environ.get('LUMENWING_SIM_ROOT'):
            from sim_cache import guest_path
            key=guest_path(image)
        if key not in self.path_strings: self.path_strings[key]=self.alloc(key.encode('utf8')+b'\0')
        return self.path_strings[key]
    def objc_info(self,image):
        """struct _dyld_objc_notify_mapped_info. Cached images carry dyld's ObjC fixups.

        dyld's RuntimeState::notifyLoad sets dyldObjCRefsOptimized from dyldDoesObjCFixups() and
        adds 2 to flags in that same case; bit 0 of flags (TPRO enabled) stays clear on this CPU.
        """
        header=self.image_header(image)
        return struct.pack('<QQQII',header,self.image_path(image),header,(1|(2<<1)) if hasattr(image,'cache') else 0,0)
    def image_notifier_calls(self,notifiers,images):
        """Guest calls telling load observers about images, per each registration API's signature."""
        from arm64_callbacks import Invocation
        calls=[]
        if not images: return calls
        for name,function in notifiers:
            if name=='__dyld_register_func_for_add_image': # (mh, slide) per image
                calls+=[Invocation(function,(self.image_header(i),getattr(i,'slide',0)),label=name) for i in images]
            elif name=='__dyld_register_for_image_loads': # (mh, path, unloadable) per image
                calls+=[Invocation(function,(self.image_header(i),self.image_path(i),0),label=name) for i in images]
            else: # (count, mhs[], paths[]) once
                headers=self.alloc(struct.pack(f'<{len(images)}Q',*(self.image_header(i) for i in images)))
                paths=self.alloc(struct.pack(f'<{len(images)}Q',*(self.image_path(i) for i in images)))
                calls.append(Invocation(function,(len(images),headers,paths),label=f'{name} ({len(images)} images)'))
        return calls
    def sync_native_mutable_scope(self):
        update=getattr(self,'native_mutable_scope',None)
        if update is None:return
        scopes=self.__dict__.get('objc_mutable_batches',{})
        active=next(((block,len(scope['images'])) for block,scope in reversed(scopes.items()) if scope['writable']), (0,0))
        update(*active)
    def objc_mapped_call(self,images):
        from arm64_callbacks import Invocation
        if self.objc_mapped is None or not images: return None
        infos=self.alloc(b''.join(self.objc_info(image) for image in images))
        # A distinct block identifies this notification even when callbacks
        # nest or another guest thread loads an image before this one returns.
        block=self.alloc(bytes(self.read(self.mutable_block,32)))
        scope=dict(images=tuple(images),writable=False)
        def begin():self.__dict__.setdefault('objc_mutable_batches',{})[block]=scope
        def complete():
            self.objc_mutable_batches.pop(block)
            try:
                if scope['writable']:self.pager.data_const_writer(-1)
            finally:self.sync_native_mutable_scope()
        return Invocation(self.objc_mapped,(len(images),infos,block),label=f'objc map_images ({len(images)} images)',begin=begin,complete=complete)
    def objc_init_call(self,image):
        from arm64_callbacks import Invocation
        if self.objc_init is None: return None
        return Invocation(self.objc_init,(self.alloc(self.objc_info(image)),),label=str(image.path)+' objc load_images')
    def trap_dyld_functions(self,cache,bridged):
        """Native libdyld forwards to an API table inside dyld, which does not exist in this
        process; the Loader stands in for dyld. Each libdyld function therefore becomes a named
        bridge call: those in DYLD_API have real behaviour, the rest fail with their own name
        rather than as a NULL dereference inside libdyld."""
        image=cache.image('/usr/lib/system/libdyld.dylib')
        if image is None: return
        for name,record in image.own_exports.items():
            address=record.get('address')
            if address is None or address in self.calls or name in bridged: continue
            if self.native_runtime and name.startswith('_macho_'): continue # Static Mach-O utilities: native code.
            if any(vm<=address<vm+size and prot&4 for vm,size,_,_,prot in image.segments):
                self.calls[address]=name; self.aliases.append(dict(library=image.name,symbol=name,address=hex(address)))
        host=getattr(cache,'host',None)
        if host is not None:
            # A simulator process (sim_cache.SimHostCache) also holds the host Mac's own libdyld, slid: the host libraries it uses call it directly
            # (measured 2026-11-30: host libsystem_platform -> host libdyld __dyld_call_with_writable_tpro_memory read dyld's API table, NULL here).
            # Its functions become the same named bridge calls as the simulator's own libdyld.
            from sim_cache import HOST_SLIDE
            host_image=host.image('/usr/lib/system/libdyld.dylib')
            for name,record in (host_image.own_exports.items() if host_image else ()):
                address=record.get('address')
                if address is None or name in bridged or (self.native_runtime and name.startswith('_macho_')):continue
                if any(vm<=address<vm+size and prot&4 for vm,size,_,_,prot in host_image.segments) and address+HOST_SLIDE not in self.calls:
                    self.calls[address+HOST_SLIDE]=name; self.aliases.append(dict(library='host '+host_image.name,symbol=name,address=hex(address+HOST_SLIDE)))
    def tlv_pthread_call(self,symbol,args,complete=None):
        from arm64_callbacks import Invocation
        registers=self.callbacks.regs
        address=self.cache.lookup('/usr/lib/libSystem.B.dylib',symbol)
        if address is None:raise ValueError('Missing TLV pthread function '+symbol)
        def checked():
            error=self.machine.reg_read(registers.UC_ARM64_REG_X0)&0xffffffff
            if error:raise ValueError(f'{symbol} failed for the TLV terminator key: {error}')
            if complete is not None:complete()
        return Invocation(address,args,label=symbol+' for TLV terminators',complete=checked)
    def initialize_tlv_terminators(self,after=None):
        from arm64_callbacks import Sequence
        if self.__dict__.get('tlv_terminator_key') is not None:return after() if after is not None else 0
        slot=self.alloc(bytes(8))
        finalize=self.cache.lookup('/usr/lib/libSystem.B.dylib','__tlv_exit')
        if finalize is None:raise ValueError('Missing libdyld TLV exit entry point')
        def registered():
            key=struct.unpack('<Q',self.read(slot,8))[0]
            if self.__dict__.get('tlv_terminator_key') is None:
                self.tlv_terminator_key=key
                return after() if after is not None else 0
            # A live reload can see its first registration after libSystem
            # startup. A thread that raced the first call releases its extra key.
            return Sequence([self.tlv_pthread_call('_pthread_key_delete',(key,))],result=after or 0)
        return Sequence([self.tlv_pthread_call('_pthread_key_create',(slot,finalize))],result=registered)
    def register_tlv_terminator(self,function,object_address):
        from arm64_callbacks import Sequence
        registers=self.callbacks.regs
        thread=self.machine.reg_read(registers.UC_ARM64_REG_TPIDRRO_EL0)&~7
        if not thread:raise ValueError('TLV terminator registration before pthread TLS setup')
        pending=self.__dict__.setdefault('tlv_terminators',{}).setdefault(thread,[])
        pending.append((function,object_address))
        if len(pending)>1 or thread in self.__dict__.get('tlv_finalizing',()):return 0
        def install():
            return Sequence([self.tlv_pthread_call('_pthread_setspecific',(self.tlv_terminator_key,thread))],result=0)
        return self.initialize_tlv_terminators(install)
    def exit_tlv_terminators(self):
        from arm64_callbacks import Invocation,Sequence
        registers=self.callbacks.regs
        thread=self.machine.reg_read(registers.UC_ARM64_REG_TPIDRRO_EL0)&~7
        pending=self.__dict__.get('tlv_terminators',{}).get(thread)
        if not pending:return 0
        finalizing=self.__dict__.setdefault('tlv_finalizing',set())
        def drain():
            while pending:
                function,object_address=pending.pop()
                if function:
                    return Sequence([Invocation(function,(object_address,),label='TLV terminator')],result=drain)
            self.tlv_terminators.pop(thread,None)
            finalizing.discard(thread)
            return 0
        if thread in finalizing:return drain()
        finalizing.add(thread)
        # pthread cleanup already clears its key. The explicit libc exit path
        # must do the same before draining, including registrations from a destructor.
        clear=self.tlv_pthread_call('_pthread_setspecific',(self.tlv_terminator_key,0))
        return Sequence([clear],result=drain)
    def build_version(self,header):
        """(platform, minimum OS, SDK) from a loaded image's own load commands."""
        magic,_,_,_,count,size=struct.unpack('<6I',self.read(header,24))
        if magic!=0xfeedfacf or size>1024*1024: raise ValueError(f'No 64-bit Mach-O header at {header:#x}')
        commands=self.read(header+32,size); offset=0
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==0x32: return struct.unpack_from('<III',commands,offset+8)
            if command==0x24: return (1,)+struct.unpack_from('<II',commands,offset+8)
            offset+=length
        raise ValueError(f'Image {header:#x} has no platform load command')
    def program_build_version(self):
        # dyld ProcessConfig records the executable's versions once at launch.
        # UIKit asks these gates tens of thousands of times; retain the actual
        # parsed values instead of walking the same load commands each time.
        known=self.__dict__.get('_program_build_version_record')
        if known is None:
            known=self.build_version(self.main_header())
            self._program_build_version_record=known
        return known
    def all_build_versions(self,header):
        """[(platform, SDK, minimum OS)] from each LC_BUILD_VERSION or LC_VERSION_MIN_MACOSX; empty if not a 64-bit Mach-O."""
        magic,_,_,_,count,size=struct.unpack('<6I',self.read(header,24))
        if magic!=0xfeedfacf or size>1024*1024: return []
        commands=self.read(header+32,size); offset=0; found=[]
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==0x32:
                platform,minimum,sdk=struct.unpack_from('<III',commands,offset+8); found.append((platform,sdk,minimum))
            elif command==0x24:
                minimum,sdk=struct.unpack_from('<II',commands,offset+8); found.append((1,sdk,minimum))
            offset+=length
        return found
    def main_header(self):
        if self.loader is None: raise ValueError('dyld program query requires a loaded main image')
        return self.loader.main_header()
    @staticmethod
    def library_name_match(install,name):
        """dyld DyldAPIs.cpp nameMatch: the leaf exactly (the -framework case), or lib<name>.<anything>.dylib (the -l case)."""
        leaf=install.rsplit('/',1)[-1]
        if leaf==name: return True
        if len(leaf)<len(name)+9 or not leaf.startswith('lib') or not leaf.endswith('.dylib') or not leaf[3:].startswith(name): return False
        return leaf[len(name)+3]=='.'
    def installed_version(self,image):
        """An image's LC_ID_DYLIB (install name, current version), or None. Cached images are read from the cache file, so asking maps no guest pages."""
        known=getattr(self,'install_names',None)
        if known is None: known=self.install_names={}
        key=str(image.path)
        if key not in known:
            read=image.cache.read if hasattr(image,'cache') else lambda address,size:bytes(self.read(address,size))
            header=self.image_header(image); count,size=struct.unpack('<II',bytes(read(header+16,8))); commands=bytes(read(header+32,size)); offset=0; known[key]=None
            for _ in range(count):
                command,length=struct.unpack_from('<II',commands,offset)
                if command==0xd:
                    start,_,current=struct.unpack_from('<III',commands,offset+8)
                    known[key]=(commands[offset+start:offset+length].split(b'\0',1)[0].decode('utf8','replace'),current); break
                offset+=length
        return known[key]
    def linked_library_version(self,name):
        """dyld APIs::NSVersionOfLinkTimeLibrary: current_version recorded in the main image for the last dependent matching, or -1."""
        header=self.main_header()
        magic,_,_,_,count,size=struct.unpack('<6I',self.read(header,24))
        commands=self.read(header+32,size); offset=0; found=0xffffffff
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command in (0xc,0x20,0x80000018,0x8000001f,0x80000023):
                start,_,current=struct.unpack_from('<III',commands,offset+8)
                if self.library_name_match(commands[offset+start:offset+length].split(b'\0',1)[0].decode('utf8'),name): found=current
            offset+=length
        return found
    def version_at_least(self,header,packed,field,event):
        # dyld_build_version_t passed in a register: platform in the low word, version above.
        platform=packed&0xffffffff; version=packed>>32
        details=self.program_build_version() if header==self.main_header() else self.build_version(header)
        event.update(platform=platform,version=hex(version),imageVersion=hex(details[field]))
        if platform==0xffffffff:
            # A version set names a calendar release, 0xYYYYMMDD-style: fall 2020 is 0x07e40901.
            if self.base_platform(details[0])==1: return int(self.macos_fall_set(details[field])>=version)
            if self.base_platform(details[0])==2: return int(self.ios_fall_set(details[field])>=version) # iOS, Catalyst and the iOS Simulator.
            raise ValueError(f'dyld version-set comparison for platform {details[0]} is not implemented')
        return int(self.base_platform(details[0])==self.base_platform(platform) and details[field]>=version)
    @staticmethod
    def base_platform(platform):
        # dyld mach_o/Platform.cpp: simulator and Catalyst variants compare
        # versions in their base platform's version space.
        platform&=0xffffffff
        return {6:2,7:2,8:3,9:4,12:11}.get(platform,platform)
    def cache_build_version(self):
        platform=struct.unpack('<I',self.cache.read(self.cache.base+216,4))[0]
        version,alternate,alt_version=struct.unpack('<III',self.cache.read(self.cache.base+364,12))
        if self.program_build_version()[0]==alternate and alternate:
            platform,version=alternate,alt_version
        return platform,version,version
    @staticmethod
    def ios_fall_set(version):
        """Fall release set of an iOS version, as macos_fall_set: by major version only. iOS 14 shipped in 2020; after iOS 18 (2024), iOS 26 (2025)."""
        major=version>>16
        year=major+1999 if major>=26 else major+2006
        return year<<16|0x0901
    @staticmethod
    def macos_fall_set(version):
        """Fall release set of a macOS version. By major version only, so it never overstates."""
        major=version>>16
        if major>=26: year=major+1999  # macOS 26 shipped in 2025.
        elif major>=11: year=major+2009 # macOS 11 shipped in 2020.
        else: year=2004+((version>>8)&255) # 10.15 shipped in 2019.
        return year<<16|0x0901
    def dyld_api(self,name,a,b,c,event):
        # Every answer here comes from the queried image's own load commands.
        if name in ('_dyld_get_active_platform','_dyld_get_base_platform'):
            return self.program_build_version()[0] if name=='_dyld_get_active_platform' else self.base_platform(a)
        if name=='_dyld_is_simulator_platform': return int(a&0xffffffff in (7,8,9,12))
        if name=='__dyld_get_lib_msg_send_offsets':
            # Returns (pointer, count) in x0 and x1. Native objc skips a count below 2: no ranges offered.
            from unicorn.arm64_const import UC_ARM64_REG_X1
            self.machine.reg_write(UC_ARM64_REG_X1,0); return 0
        if name=='__dyld_objc_register_callbacks':
            version,mapped,init,unmapped,patches=struct.unpack('<5Q',self.read(a,40))
            if version!=4: raise ValueError(f'ObjC callback table version {version} is not implemented') # dyld halts on it too.
            if not self.native_runtime:
                # Recorded and NOT delivered: images stay registered with the bridged ObjC runtime,
                # so native objc4 is initialized but has seen no image. Results report this state.
                self.native_objc_callbacks=dict(table=hex(a),delivered=False); event.update(delivered=False); return 0
            self.objc_mapped,self.objc_init=mapped,init
            self.native_objc_callbacks=dict(table=hex(a),delivered=True,mapped=hex(mapped),init=hex(init),unmapped=hex(unmapped),patches=hex(patches))
            # As in dyld, registering delivers every ObjC image that is already loaded.
            call=self.objc_mapped_call(self.loader.take_unmapped_objc_images())
            if call is None: return 0
            from arm64_callbacks import Sequence
            return Sequence([call],result=0)
        if name=='__dyld_lookup_section_info':
            # Returns { buffer, size } in x0 and x1, per dyld_priv.h: found { start, size };
            # unknown kind { NULL, -1 }; not in this image { NULL, 0 }.
            from unicorn.arm64_const import UC_ARM64_REG_X1
            kind=c&0xffffffff; event.update(kind=kind)
            if kind>=len(self.SECTION_KINDS): self.machine.reg_write(UC_ARM64_REG_X1,(1<<64)-1); return 0
            image=self.image_at_header(a)
            if image is None: raise ValueError(f'Section lookup for an unknown image header {a:#x}')
            found=next(((address,size) for label,address,size,flags in image.sections if label==self.SECTION_KINDS[kind] and size),(0,0))
            self.machine.reg_write(UC_ARM64_REG_X1,found[1]); return found[0]
        if name in ('__dyld_register_func_for_add_image','__dyld_register_for_image_loads','__dyld_register_for_bulk_image_loads'):
            # As in dyld, a new observer first hears about everything already loaded.
            from arm64_callbacks import Sequence
            notifier=(name,a); self.image_notifiers.append(notifier)
            calls=self.image_notifier_calls([notifier],self.loader.bottom_up())
            return Sequence(calls,result=0) if calls else 0
        if name=='__dyld_register_func_for_remove_image': return 0 # Nothing here ever unloads, so it never fires.
        if name=='__dyld_shared_cache_real_path':
            canonical=self.cache.canonical(self.cstring(a).decode('utf8','replace'))
            if canonical not in self.cache.images: return 0
            if canonical not in self.path_strings: self.path_strings[canonical]=self.alloc(canonical.encode('utf8')+b'\0')
            return self.path_strings[canonical]
        if name=='_dyld_shared_cache_file_path':
            # DyldAPIs.cpp returns config.dyldCache.path: the exact file
            # configured for this process, with stable process lifetime.
            path=str(self.cache.path)
            if path not in self.path_strings:self.path_strings[path]=self.alloc(path.encode('utf8')+b'\0')
            event['sharedCacheFile']=path
            return self.path_strings[path]
        if name=='__dyld_get_image_uuid':
            uuid=self.image_uuid(a)
            if uuid is None: return 0
            self.write(b,uuid); return 1
        if name=='__dyld_images_for_addresses':
            # (count, addresses, infos): dyld_image_uuid_offset { uuid, offsetInImage, image }, all zero for an unknown address.
            # dyld strips each pointer first; keys are off here, so only the top bits can differ.
            count=a&0xffffffff; event.update(count=count)
            if count>65536: raise ValueError(f'_dyld_images_for_addresses count {count} exceeds budget')
            addresses=struct.unpack(f'<{count}Q',self.read(b,count*8)) if count else ()
            for index,address in enumerate(addresses):
                address&=(1<<48)-1; image=self.loader.image_containing(address); entry=bytes(32)
                if image is not None:
                    header=self.image_header(image)
                    entry=(self.image_uuid(header) or bytes(16))+struct.pack('<QQ',address-header,header)
                self.write(c+index*32,entry)
            return 0
        if name=='__dyld_lazy_load': return self.loader.lazy_load(a,b)
        if name=='_dladdr': return self.dladdr(a,b,event)
        if name=='_dlclose':
            # dyld DyldAPIs.cpp APIs::dlclose: the magic main and default handles are accepted, a handle naming no loader is an error, else the reference count drops.
            # Known difference: dyld unloads at zero, and this loader never unloads, so a closed image stays mapped and a later RTLD_NOLOAD open still finds it.
            if a in (self.loader.RTLD_MAIN_ONLY,self.loader.RTLD_DEFAULT): return 0
            if (a&~1) not in self.loader.handles:
                self.loader.last_error=f'dlclose({a:#x}): invalid handle'; return 0xffffffff
            self.loader.last_error=None; return 0
        if name=='__dyld_get_dlopen_image_header':
            # dyld DyldAPIs.cpp:181: RTLD_SELF is the caller's image, RTLD_MAIN_ONLY the main one, a dlopen handle its image, and anything else NULL. That
            # includes a Mach header: real Foundation passes one to objc_enumerateClasses, and objc4 accepts it itself when this says NULL.
            from unicorn.arm64_const import UC_ARM64_REG_LR
            if a==self.loader.RTLD_SELF:
                image=self.loader.image_containing(self.machine.reg_read(UC_ARM64_REG_LR)&((1<<48)-1))
                if image is not None: return self.image_header(image)
            if a==self.loader.RTLD_MAIN_ONLY: return self.image_header(self.loader.main)
            image=self.loader.handles.get(a&~1)
            return self.image_header(image) if image is not None else 0
        if name=='_dlopen_preflight':
            # dyld DyldAPIs.cpp APIs::dlopen_preflight: in the cache, or through a link to it, or a file with a compatible slice. Nothing is loaded.
            # The real function does not expand @ paths, and takes a relative path against the working directory, which this view does not model.
            path=self.cstring(a).decode('utf8','replace'); event['path']=path
            if self.cache.canonical(path) in self.cache.images: return 1
            from arm64_dyld import audit
            found=self.loader.resolve(path,self.loader.main) if path.startswith('/') else None
            try: slices=audit.read_macho(found) if found is not None else None
            except (OSError,ValueError): slices=None
            if slices and any(item['arch']=='arm64' for item in slices): return 1
            self.loader.last_error=f"dlopen_preflight({path}) => false, {'not a compatible Mach-O' if found is not None else 'no such file'}"; return 0
        if name=='__dyld_shared_cache_contains_path': # DyldAPIs.cpp: true when canonicalDylibPathInCache finds it, as _dyld_shared_cache_real_path uses.
            return int(self.cache.canonical(self.cstring(a).decode('utf8','replace')) in self.cache.images)
        if name=='__dyld_find_unwind_sections':
            # dyld DyldAPIs.cpp APIs::_dyld_find_unwind_sections, which libunwind calls for every frame: the image containing the stripped
            # address, then __TEXT __eh_frame and __TEXT __unwind_info. Struct: mh, dwarf, dwarf length, compact, compact length.
            image=self.loader.image_containing(a&((1<<48)-1))
            if image is None:return 0
            def section(wanted): # Section records keep the section's name, not its segment. Inferred: these two names are only ever in __TEXT.
                return next(((address,size) for label,address,size,flags in image.sections if label==wanted),(0,0)) # Records already hold the slid address (arm64_dyld Image); r49 died adding the slide again.
            self.write(b,struct.pack('<5Q',self.image_header(image),*section('__eh_frame'),*section('__unwind_info'))); return 1
        if name=='__dyld_stack_range':
            # dyld reports its own protected stack (protectedStack().getRange). No dyld runs in this process, so that stack
            # does not exist and the range is empty: no frame can be inside it.
            self.write(a,bytes(8)); self.write(b,bytes(8)); return 0
        swift=self.swift_api(name,a,b,c,event)
        if swift is not None: return swift
        if name=='_dyld_has_inserted_or_interposing_libraries': return 0 # This Loader never inserts or interposes anything.
        if name=='__dyld_get_shared_cache_uuid':
            self.write(a,self.cache.read(self.cache.base+88,16)); return 1
        if name=='__dyld_image_count': return len(self.loader.listed_images())
        if name in ('__dyld_get_image_header','__dyld_get_image_name','__dyld_get_image_vmaddr_slide'):
            index=a&0xffffffff; loader=self.loader
            # A loop over the images asks by index, three calls each. While it stays on or steps past the last index, and nothing was loaded, the list is the one
            # it just had: checking every image's dependencies each time was 17% of a starting iOS process (py-spy, 2026-11-30).
            mark=(len(loader.images),len(loader.delayed),loader.__dict__.get('delayed_changes',0),len(loader.fixed)); last=self.__dict__.get('image_loop')
            images=last[2] if last is not None and last[0]==mark and 0<=index-last[1]<=1 and index else loader.listed_images()
            self.image_loop=(mark,index,images)
            if index>=len(images): return 0
            if name.endswith('header'): return self.image_header(images[index])
            if name.endswith('name'): return self.image_path(images[index])
            return getattr(images[index],'slide',0)
        if name=='_dyld_image_path_containing_address': # Path of the image in this process with a mapped segment here, or NULL. A delayed image is mapped.
            image=self.loader.image_containing(a&((1<<48)-1)) # stripPointer, as in dyld.
            return self.image_path(image) if image is not None else 0
        if name=='_dyld_get_image_versions':
            # (mh, void (^)(platform, sdk, minOS)), per dyld's getImagePlatformAndVersions.
            from arm64_callbacks import Invocation,Sequence
            invoke=struct.unpack('<Q',self.read(b+16,8))[0]; label=name
            if a==self.main_header():
                platform,minimum,sdk=self.program_build_version(); versions=[(platform,sdk,minimum)]
            elif any(mapping.address<=a<mapping.address+mapping.size and getattr(mapping,'host_mapping',None) is None for mapping in self.cache.mappings):
                # Use the cache's recorded platform and OS version, including
                # simulator caches and the alternate Catalyst version.
                platform,minimum,sdk=self.cache_build_version();versions=[(platform,sdk,minimum)]
            else: versions=self.all_build_versions(a) # A zippered image has two, and dyld calls back for each.
            return Sequence([Invocation(invoke,(b,platform,sdk,minimum),label=label) for platform,sdk,minimum in versions],result=0) if versions else 0
        if name=='_dyld_image_header_containing_address':
            image=self.loader.image_containing(a&((1<<48)-1))
            return self.image_header(image) if image is not None else 0
        if name=='__NSGetExecutablePath':
            path=str(self.loader.main.path)
            if os.environ.get('LUMENWING_SIM_ROOT'):
                from sim_cache import guest_path
                path=guest_path(self.loader.main)
            path=path.encode('utf8')+b'\0'
            capacity=struct.unpack('<I',self.read(b,4))[0]
            self.write(b,struct.pack('<I',len(path)))
            if capacity<len(path): return 0xffffffff
            self.write(a,path); return 0
        if name=='__dyld_objc_class_count':
            # ClassHashTable::classCount in dyld: occupied entries plus the duplicate count stored after the entries.
            return self.cache.objc_class_count()
        if name in ('__dyld_for_each_objc_class','__dyld_for_each_objc_protocol'):
            label=self.cstring(a); kind='classes' if name.endswith('class') else 'protocols'; event.update(lookup=label.decode('utf8','replace'))
            found=self.objc_cache_objects(kind,label)
            if not found: return 0
            from arm64_callbacks import Invocation,LazyCalls,Sequence
            # The walk's bool *stop. A ring of 256 permanent slots, reused and cleared per walk: a fresh permanent slot per call filled the bridge's
            # data area during real Xcode's save panel (2026-11-29, ~25k commits). Walks nest only through their own callbacks, never 256 deep.
            ring=self.__dict__.get('objc_walk_stops')
            if ring is None: ring=self.objc_walk_stops=[self.alloc(bytes(256*8)),0]  # reserved once, on the first walk
            stop=ring[0]+8*(ring[1]%256); ring[1]+=1
            client=getattr(self.machine,'client',None)
            if os.environ.get('LUMENWING_NATIVE_MEMORY_BATCH')=='1' and getattr(client,'memory_batch',False):
                self.pager.ensure(stop,8); self.pager.ensure(b+16,8)
                # The native checked write enforces writable mappings. The
                # invoke pointer is read afterward, preserving alias ordering.
                values=client.checked_memory_batch(self.machine.context,[('write',stop,bytes(8)),('read',b+16,8)])
                invoke=struct.unpack('<Q',values[1])[0]
            else:
                self.write(stop,bytes(8)); invoke=struct.unpack('<Q',self.read(b+16,8))[0]
            sequence=Sequence([],result=0)
            def halt_if_stopped():
                if self.read(stop,1)!=b'\0': sequence.calls.clear()
            title=f'{name} {label.decode("utf8","replace")}'
            # void (^)(void* object, bool isLoaded, bool* stop). Each object's isLoaded is read only when the walk reaches it. Real objc4's getProtocol stops at the first loaded one, and a common name is in hundreds of images: read up front, this was 51% of real Xcode's time under its first typed keys (py-spy, r76).
            def reached(position):
                address,index=found[position]
                return Invocation(invoke,(b,address,int(self.objc_image_loaded(index)),stop),label=title,complete=halt_if_stopped)
            sequence.calls=LazyCalls(len(found),reached)
            return sequence
        if name=='_dyld_shared_cache_for_file':
            event.update(note='no shared-cache handles here'); return 0 # dyld_shared_cache_for_file: NULL, as for a file that is not a cache it can open
        if name=='_dyld_for_each_installed_shared_cache':
            # dyld_for_each_installed_shared_cache(block): caches found on disk. None is reported: a dyld_shared_cache_t handle would need that whole API here. Noted in the trace.
            event.update(note='no installed cache enumerated'); return 0
        if name=='_dyld_shared_cache_iterate_text':
            # dyld_shared_cache_iterate_text(uuid, block): the block once per image of this process's cache, from the header's text-image table (offset 136: uuid, load
            # address, size, path offset). Another uuid: no other cache is on this disk, -1. struct dyld_shared_cache_dylib_text_info, mach-o/dyld_priv.h. Asked by real iOS logd's clients.
            from arm64_callbacks import Invocation,LazyCalls,Sequence
            if self.read(a,16)!=bytes(self.cache.read(self.cache.base+88,16)): return -1
            offset,count=struct.unpack('<QQ',bytes(self.cache.read(self.cache.base+136,16)))
            if count>32768: raise ValueError('Cache text-image table exceeds budget')
            rows=bytes(self.cache.read(self.cache.base+offset,32*count)); invoke=struct.unpack('<Q',self.read(b+16,8))[0]
            info=self.__dict__.get('text_info')
            if info is None: info=self.text_info=self.alloc(bytes(56))
            def reached(position):
                uuid,address,size,path=struct.unpack_from('<16sQII',rows,32*position)
                self.write(info,struct.pack('<QQQ16sQQ',2,address,size,uuid,self.cache.base+path,address-self.cache.base))
                return Invocation(invoke,(b,info),label=name)
            sequence=Sequence([],result=0); sequence.calls=LazyCalls(count,reached); return sequence
        if name=='__dyld_launch_mode':
            # dyld-1330 APIs::_dyld_launch_mode: no prebuilt main loader,
            # saved closure or interposing in this loader. Its cache bit is
            # specifically header.cacheType == production(1), not cache presence.
            cache_type=struct.unpack('<Q',self.cache.read(self.cache.base+104,8))[0]
            event.update(cacheType=cache_type,prebuiltMain=False,savedClosure=False,interposing=False)
            return 0x40 if cache_type==1 else 0
        if name=='_dyld_shared_cache_some_image_overridden': return 0 # The Loader always prefers the cache's own image.
        if name=='__dyld_get_prog_image_header': return self.main_header()
        if name=='__dyld_get_shared_cache_range':
            if a: self.write(a,struct.pack('<Q',self.cache.region_size))
            return self.cache.base
        if name=='__dyld_for_objc_header_opt_ro': return self.cache.objc_tables.get('headerInfoRO',0)
        if name=='__dyld_for_objc_header_opt_rw': return self.cache.objc_tables.get('headerInfoRW',0)
        if name=='__dyld_is_preoptimized_objc_image_loaded': # DyldAPIs.cpp: false without the table or past its count, else isLoaded(imageID).
            table=self.cache.objc_tables.get('headerInfoRW')
            if table is None or a&0xffff>=struct.unpack('<I',self.read(table,4))[0]: return 0
            return int(self.objc_image_loaded(a&0xffff))
        if name=='__dyld_initializer':
            return self.initialize_tlv_terminators() if self.native_runtime else 0
        # The cache's unique selector for a name, from its real table. Cached method lists refer
        # to these exact strings, so returning anything else would silently break dispatch.
        if name=='__dyld_get_objc_selector':
            label=self.cstring(a); event.update(selector=label.decode('utf8','replace'))
            return self.cache.objc_selector(label) or 0
        if name=='_dyld_process_is_restricted': return 0 # Consistent with issetugid and csops here.
        if name=='__dyld_is_memory_immutable':
            # True only inside one mapping that the guest can never write.
            try: mapping=self.cache.mapping(a)
            except ValueError: mapping=None
            if mapping is not None: return int(a+b<=mapping.address+mapping.size and not mapping.protection&2)
            if self.loader is None: return 0
            images=self.loader.images
            segments=getattr(self,'_immutable_segments',None)
            if segments is None or segments.images is not images or segments.count!=len(images):
                segments=self._immutable_segments=_SegmentIndex(images)
            return segments.immutable(a,b)
        if name=='_NSVersionOfRunTimeLibrary':
            # dyld APIs::NSVersionOfRunTimeLibrary: the first loaded image whose install name matches, else -1. An image waiting to load is not loaded.
            label=self.cstring(a).decode('utf8'); event.update(library=label)
            for image in self.loader.images:
                if not hasattr(image,'segments') or getattr(image,'path',None) in self.loader.delayed: continue
                installed=self.installed_version(image)
                if installed is not None and self.library_name_match(installed[0],label): return installed[1]
            return 0xffffffff
        if name=='_NSVersionOfLinkTimeLibrary':
            label=self.cstring(a).decode('utf8'); event.update(library=label)
            return self.linked_library_version(label)
        # Tokens are opaque to callers and read back only through these accessors. This
        # encoding keeps the real platform and version, in dyld_build_version_t's layout.
        if name in ('_dyld_get_program_sdk_version_token','_dyld_get_program_minos_version_token'):
            details=self.program_build_version()
            return details[0]|details[2 if 'sdk' in name else 1]<<32
        if name=='_dyld_version_token_get_platform': return a&0xffffffff
        if name=='_dyld_version_token_at_least':
            platform=self.base_platform(a&0xffffffff);wanted=b&0xffffffff
            if wanted==0xffffffff:
                if platform==1:return int(self.macos_fall_set(a>>32)>=b>>32)
                if platform==2:return int(self.ios_fall_set(a>>32)>=b>>32)
                raise ValueError(f'dyld token version-set comparison for platform {platform} is not implemented')
            return int(bool(platform) and platform==wanted and a>>32>=b>>32)
        if name=='_dyld_sdk_at_least': return self.version_at_least(a,b,2,event)
        if name=='_dyld_minos_at_least': return self.version_at_least(a,b,1,event)
        if name=='_dyld_program_sdk_at_least': return self.version_at_least(self.main_header(),a,2,event)
        if name=='_dyld_program_minos_at_least': return self.version_at_least(self.main_header(),a,1,event)
        if name=='_dyld_get_sdk_version': return self.build_version(a)[2]
        if name=='_dyld_get_min_os_version': return self.build_version(a)[1]
        if name=='_dyld_get_program_sdk_version': return self.program_build_version()[2]
        if name=='_dyld_get_program_min_os_version': return self.program_build_version()[1]
        if name=='__dyld_get_image_slide':
            # The cache runs unslid in this emulator; bundled images use their real load slide.
            if self.loader is not None:
                for image in self.loader.images:
                    if getattr(image,'slide',0) and any(off==0 and vm+image.slide==a for vm,size,off,length,prot in getattr(image,'segments',())):
                        return image.slide
            return 0
        if name in ('__dyld_atfork_prepare','__dyld_atfork_parent','__dyld_fork_child','__dyld_dlopen_atfork_prepare','__dyld_dlopen_atfork_parent','__dyld_dlopen_atfork_child'):
            # libSystem's fork() brackets __fork with these (Libc fork.c, libSystem init.c). Real dyld takes its loader and dlopen locks in prepare and
            # drops or resets them in parent and child. Here the Loader stands in for dyld and holds its state only inside one bridge call, never across
            # guest code, so no lock is held at a fork; the child's Loader is the parent's, copied by the host fork. Nothing is left to do.
            # Measured asker 2026-12-12: real git's run-command (fork, then exec) after every commit and merge.
            return 0
        if name=='__dyld_call_with_writable_tpro_memory':
            # Unlocks hardware-protected memory around fn(ctx). This CPU has no such
            # protection to lift, so this is a tail call; its result passes through.
            from arm64_objc import GuestCall
            from unicorn.arm64_const import UC_ARM64_REG_X0
            self.machine.reg_write(UC_ARM64_REG_X0,b); return GuestCall(a)
        raise ValueError(f'Darwin bridge function is not implemented: {name}')
    def conformance_result(self,found):
        """struct _dyld_protocol_conformance_result in x0,x1. Per dyld, the first entry from a loaded image, else not found."""
        from unicorn.arm64_const import UC_ARM64_REG_X1
        for offset,index in found:
            if self.objc_image_loaded(index):
                self.machine.reg_write(UC_ARM64_REG_X1,self.cache.base+offset); return 0 # found_descriptor
        self.machine.reg_write(UC_ARM64_REG_X1,0); return 2 # not_found
    def swift_api(self,name,a,b,c,event):
        """dyld's Swift entry points over the cache's real tables, per DyldAPIs.cpp and common/OptimizerSwift.h. None if not one of them."""
        if not name.startswith(('__dyld_get_swift','__dyld_find_','__dyld_swift','__dyld_has_preoptimized')): return None
        from unicorn.arm64_const import UC_ARM64_REG_X1,UC_ARM64_REG_X3
        if name=='__dyld_swift_optimizations_version': return 1
        # These two consult a prebuilt closure, and this Loader never has one.
        if name=='__dyld_has_preoptimized_swift_protocol_conformances': return 0
        if name in ('__dyld_find_protocol_conformance_on_disk','__dyld_find_foreign_type_protocol_conformance_on_disk'):
            self.machine.reg_write(UC_ARM64_REG_X1,0); return 2
        swift=self.cache.swift_optimizations(); base=self.cache.base
        inside=lambda pointer:base<=pointer<base+self.cache.region_size
        if name=='__dyld_get_swift_prespecialized_data':
            return base+swift.data if swift is not None and swift.version>=2 and swift.data else 0
        if name=='__dyld_find_pointer_hash_table_entry':
            count=c; rest=self.machine.reg_read(UC_ARM64_REG_X3)
            table=swift.pointer_tables.get(a) if swift is not None and swift.version>=3 else None
            if table is None or not swift.data or count>=64: return 0 # PointerHashTableKeyMaxPointers.
            keys=[b]+(list(struct.unpack(f'<{count}Q',self.read(rest,count*8))) if count else [])
            if not all(inside(key) for key in keys): return 0
            found=table.find_pointers([key-base for key in keys])
            return base+found if found is not None else 0
        if name=='__dyld_find_protocol_conformance': # (protocol, metadata type, type descriptor)
            found=[]
            if swift is not None and inside(a):
                # These tables contain cache offsets only. Dynamic types
                # and protocols cannot match and should fall back to the
                # native Swift runtime, without hashing negative offsets.
                if inside(c) and swift.types is not None: found=swift.types.find_conformances(c-base,a-base)
                if not any(self.objc_image_loaded(index) for offset,index in found) and inside(b) and swift.metadata is not None: found=swift.metadata.find_conformances(b-base,a-base)
            return self.conformance_result(found)
        if name=='__dyld_find_foreign_type_protocol_conformance': # (protocol, identity start, identity length)
            found=swift.foreign.find_foreign(self.read(b,c),a-base) if swift is not None and swift.foreign is not None and c and inside(a) else []
            return self.conformance_result(found)
        raise ValueError(f'Darwin bridge function is not implemented: {name}')
    def dladdr(self,address,info,event):
        """dyld's APIs::dladdr: fills Dl_info { fname, fbase, sname, saddr }. Returns 1 if an image holds the address, else 0."""
        if not info: return 0
        address&=(1<<48)-1 # stripPointer. Keys are off here, so only the top bits can differ.
        image=self.loader.image_containing(address)
        if image is None: return 0
        base=self.image_header(image); name=saddr=0
        if address==base:
            # dyld's special case for the header.
            if '__dso_handle' not in self.path_strings: self.path_strings['__dso_handle']=self.alloc(b'__dso_handle\0')
            name,saddr=self.path_strings['__dso_handle'],base
        else:
            found=self.closest_symbol(image,address)
            if found is not None and found[0]!=base: # dyld never returns the mach_header symbol.
                saddr,name=found
                if name and self.read(name,1)==b'_': name+=1 # dyld strips the leading underscore.
                elif not name: saddr=0
        self.write(info,struct.pack('<QQQQ',self.image_path(image),base,name,saddr))
        event.update(symbolAddress=hex(saddr)); return 1
    def closest_symbol(self,image,address):
        """MachOLoaded::findClosestSymbol: within the address's own section, globals then locals, the nearest at or below it wins,
        and an earlier symbol keeps a tie. (address, guest pointer to its name) or None. Indexed once per image."""
        import bisect
        slide=0 if hasattr(image,'cache') else getattr(image,'slide',0)
        tables=self.__dict__.setdefault('symbol_indexes',{})
        if image.path not in tables: tables[image.path]=self.symbol_index(image,slide)
        index=tables[image.path]
        if index is None: return None
        section=0 # dyld counts sections until it finds the address, so an address in none compares against the last.
        for label,start,size,flags in image.sections:
            section+=1
            if start<=address<start+size: break
        values,names=index.get(section,((),()))
        at=bisect.bisect_right(values,address-slide)-1
        return None if at<0 else (values[at]+slide,names[at])
    def symbol_index(self,image,slide):
        """{section number: (sorted n_values, name pointers)} from LC_SYMTAB and LC_DYSYMTAB, or None without them."""
        header=self.image_header(image); count,size=struct.unpack('<II',self.read(header+16,8))
        commands=self.read(header+32,size); offset=0; symtab=dysymtab=None
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==2: symtab=struct.unpack_from('<4I',commands,offset+8)
            if command==0xb: dysymtab=struct.unpack_from('<6I',commands,offset+8)
            offset+=length
        if symtab is None or dysymtab is None: return None
        symoff,nsyms,stroff,strsize=symtab; local_start,local_count,global_start,global_count,*_=dysymtab
        def linkedit(position):
            vm,span,fileoff,filesize,prot=getattr(image,'linkedit',None) or next(s for s in image.segments if s[2]<=position<s[2]+s[3]) # a cached image's segments lie in several files
            return vm+slide+position-fileoff
        table=linkedit(symoff); pool=linkedit(stroff); best={}
        for first,number,allow_stabs in ((global_start,global_count,True),(local_start,local_count,False)):
            if not number:data=b''
            else:
                try:data=self.read(table+first*16,number*16)
                except ValueError:
                    if not hasattr(image,'cache'):raise
                    data=image.cache.read(table+first*16,number*16) # a simulator's host library: its symbol table is only in the host cache's file, not in guest memory
            for strx,kind,section,desc,value in struct.iter_unpack('<IBBHQ',data):
                if kind&0xe!=0xe or (not allow_stabs and kind&0xe0): continue # N_SECT; only locals exclude stabs, as dyld's code does.
                per=best.setdefault(section,{})
                if value not in per: per[value]=pool+strx if strx<strsize else 0 # The first seen keeps a tie: globals come first.
        return {section:(sorted(per),[per[value] for value in sorted(per)]) for section,per in best.items()}
    def image_uuid(self,header):
        """An image's LC_UUID bytes, or None if it has none or this is not a 64-bit Mach-O header."""
        magic,_,_,_,count,size=struct.unpack('<6I',self.read(header,24))
        if magic!=0xfeedfacf: return None
        commands=self.read(header+32,size); offset=0
        for _ in range(count):
            command,length=struct.unpack_from('<II',commands,offset)
            if command==0x1b: return commands[offset+8:offset+24]
            offset+=length
        return None
    def add_unimplemented(self,name,library):
        address=self.CODE+len(self.calls)*16
        if address+4>=self.callbacks.address: raise ValueError('Core import trap table exceeds budget')
        self.machine.mem_write(address,b'\xc0\x03\x5f\xd6'); self.calls[address]=name
        self.aliases.append(dict(library=library,symbol=name,address=hex(address),implementation='unimplemented diagnostic trap'))
        return address
    def constant_string(self,pointer):
        self.pager.ensure(pointer,32)
        isa,flags,characters,length=struct.unpack('<QQQQ',bytes(self.machine.mem_read(pointer,32)))
        if length<=65536 and flags in (0x7c8,0x7d0): self.pager.ensure(characters,length*(2 if flags==0x7d0 else 1))
        return super().constant_string(pointer)
    def read(self,address,size):
        if not size: return b''
        self.pager.ensure(address,size)
        try: return bytes(self.machine.mem_read(address,size))
        except UcError as exc: raise ValueError(f'Unmapped guest memory read at {address:#x}, size={size}') from exc
    def write(self,address,data):
        if not data: return
        self.pager.ensure(address,len(data)); position=address; end=address+len(data)
        writable=_native_writable() if getattr(self.machine,'_uch',None) is not None else None
        if writable is not None:  # the Dynarmic-backed libunicorn answers from its region map (same rule, no region listing)
            if not writable(self.machine._uch,address,len(data)):
                for start,last,protection in self.machine.mem_regions():
                    if start<=address<=last and not protection&2: raise ValueError('C memory operation targets read-only guest memory')
                raise ValueError('C memory write exceeds guest mappings')
            self.machine.mem_write(address,data); return
        for start,last,protection in sorted(self.machine.mem_regions()):
            if start<=position<=last:
                if not protection&2: raise ValueError('C memory operation targets read-only guest memory')
                position=min(last+1,end)
                if position==end: break
        if position!=end: raise ValueError('C memory write exceeds guest mappings')
        self.machine.mem_write(address,data)
    def cstring(self,pointer,limit=65536):
        if not pointer: raise ValueError('Unexpected NULL C string')
        result=bytearray(); offset=0
        while offset<limit:
            # Never speculatively cross a VM page just to find a terminator.
            # Byte-wise reads repeatedly enumerated Unicorn's page mappings.
            length=min(256,4096-((pointer+offset)&4095),limit-offset)
            data=self.read(pointer+offset,length); end=data.find(b'\0')
            if end>=0: return bytes(result)+data[:end]
            result.extend(data); offset+=length
        raise ValueError('Guest C string exceeds bridge budget')
    def alloc(self,data):
        """Permanent bridge data: never freed and never reused by the guest heap."""
        heap=getattr(self,'heap',None)
        if heap is None or self.heap_region is not None: return super().alloc(data)
        address=(self.next_data+7)&~7
        if address+len(data)>heap.floor:
            raise ValueError('Bridge guest-data budget exceeded (permanent data reached the live guest heap)')
        self.machine.mem_write(address,data); self.next_data=address+max(1,len(data)); return address
    @property
    def allocations(self):
        """Live guest heap allocations as {pointer: block size}."""
        return {pointer:block.size for pointer,block in self.heap.blocks()}
    def set_errno(self,value): self.machine.mem_write(self.errno,struct.pack('<i',value))
    def malloc(self,size,api='malloc',type_id=None):
        return self.heap.allocate(size,api,type_id) or self.allocation_failed(ENOMEM)
    def free(self,pointer,api='free'):
        if pointer: self.heap.release(pointer,api)
    def allocation_failed(self,code,event=None,set_errno=True):
        if set_errno: self.set_errno(code)
        if event is not None: event['allocatorError']='ENOMEM' if code==ENOMEM else 'EINVAL'
        return 0
    def allocator(self,name,a,b,c,event):
        """Darwin default-zone semantics as observed in the 27.2 libsystem_malloc.

        Failures return NULL with errno=ENOMEM (or EINVAL for bad aligned_alloc
        arguments); posix_memalign reports its error as the return value
        without touching errno or *memptr. Invalid, interior and double frees
        raise (Darwin aborts) rather than silently succeeding.
        """
        heap=self.heap; api=name[1:]
        fail=lambda code=ENOMEM:self.allocation_failed(code,event)
        if name in ('_malloc','_malloc_type_malloc'):
            return heap.allocate(a,api,b if name=='_malloc_type_malloc' else None) or fail()
        if name in ('_calloc','_malloc_type_calloc'):
            total=a*b
            if total>=1<<64: return fail() # count*size overflow, as libmalloc's umulh check.
            return heap.allocate(total,api,c if name=='_malloc_type_calloc' else None,zero=True) or fail()
        if name=='_free':
            self.free(a); return 0
        if name=='_malloc_size': return heap.size_of(a) if a else 0 # Darwin: 0 for pointers it does not own.
        if name=='_malloc_good_size':
            span=heap.block_size(a); return a if span is None else span
        if name in ('_realloc','_reallocf','_malloc_type_realloc'):
            type_id=c if name=='_malloc_type_realloc' else None
            if not a: return heap.allocate(b,api,type_id) or fail()
            if not b:
                # realloc(p, 0) returns a new minimum object and frees p only
                # after that allocation succeeds; reallocf never frees on this path.
                heap.require_live(a,'realloc')
                pointer=heap.allocate(0,api,type_id)
                if not pointer: return fail()
                heap.release(a,api); return pointer
            pointer=heap.resize(a,b,api,type_id)
            if pointer: return pointer
            fail()
            if name=='_reallocf': heap.release(a,api) # errno is unaffected by this release.
            return 0
        if name=='_posix_memalign':
            alignment,size=b,c
            if alignment<8 or alignment&(alignment-1): event['allocatorError']='EINVAL'; return EINVAL
            pointer=heap.allocate(size,api,alignment=max(QUANTUM,alignment))
            if not pointer: event['allocatorError']='ENOMEM'; return ENOMEM
            try: self.write(a,struct.pack('<Q',pointer))
            except ValueError: heap.release(pointer,api); raise
            return 0
        if name in ('_aligned_alloc','_malloc_type_aligned_alloc'):
            alignment,size=a,b; type_id=c if name=='_malloc_type_aligned_alloc' else None
            if heap.block_size(size) is None: return fail()
            if alignment<8 or alignment&(alignment-1) or size&(alignment-1): return fail(EINVAL)
            return heap.allocate(size,api,type_id,alignment=max(QUANTUM,alignment)) or fail()
        if name=='_valloc':
            return heap.allocate(a,api,alignment=self.VM_PAGE_SIZE) or fail()
        raise ValueError(f'Allocator entry point is not implemented: {name}')
    def invoke(self,name,a,b,c,event):
        if hasattr(self,'debug_kernel') and (name.startswith('__dyld_process_info_') or name.startswith('_dyld_process_')):
            foreign=self.__dict__.setdefault('foreign_snapshots',{})
            if name in ('_dyld_process_create_for_task','__dyld_process_info_create'):
                from arm64_debug_task import images_for_task
                info=images_for_task(self,a)
                error=b if name=='_dyld_process_create_for_task' else c
                if error:self.write(error,struct.pack('<i',0 if info else 46))
                if not info:return 0
                handle=self.alloc(bytes(8));foreign[handle]=info
                return handle
            if a in foreign:
                images,running=foreign[a]
                if name=='_dyld_process_snapshot_create_for_process':
                    handle=self.alloc(bytes(8));foreign[handle]=foreign[a]
                    if b:self.write(b,bytes(4))
                    return handle
                if name in ('_dyld_process_dispose','_dyld_process_snapshot_dispose','__dyld_process_info_release'):
                    del foreign[a]
                    return 0
                if name=='__dyld_process_info_get_state':
                    self.write(b,struct.pack('<QIIB7x',len(images),len(images),len(images),0x50 if running else 0x10))
                    return 0
                if name=='__dyld_process_info_get_platform':return 1
                if name=='__dyld_process_info_get_cache':
                    self.write(b,struct.pack('<16sQ8x',bytes(self.cache.read(self.cache.base+88,16)),self.cache.base))
                    return 0
                if name=='_dyld_process_snapshot_get_shared_cache':return self.cache.base
                if name in ('_dyld_process_snapshot_for_each_image','__dyld_process_info_for_each_image'):
                    from arm64_callbacks import Invocation,Sequence
                    invoke=struct.unpack('<Q',self.read(b+16,8))[0]
                    calls=[]
                    for address,uuid,path in images:
                        if name=='_dyld_process_snapshot_for_each_image':
                            self.__dict__.setdefault('introspection_images',{})[address]=(bytes(self.read(uuid,16)),path)
                            args=(b,address)
                        else:args=(b,address,uuid,path)
                        calls.append(Invocation(invoke,args,label=name))
                    return Sequence(calls,result=0)
        if name=='_dyld_process_create_for_task':
            # A foreign process has no published dyld_all_image_infos yet.
            if b:self.write(b,struct.pack('<i',46))
            return 0
        if name in ('_dyld_process_create_for_current_task','_dyld_process_snapshot_create_for_process',
                    '_dyld_process_dispose','_dyld_process_snapshot_dispose','_dyld_process_snapshot_get_shared_cache'):
            # The cache mapping is immutable over the lifetime of the current task.
            handles=self.__dict__.setdefault('introspection_handles',{})
            if name=='_dyld_process_create_for_current_task':
                handle=self.alloc(bytes(8))
                handles[handle]='process'
                return handle
            expected='snapshot' if name in ('_dyld_process_snapshot_dispose','_dyld_process_snapshot_get_shared_cache') else 'process'
            if handles.get(a)!=expected:raise ValueError('Invalid dyld '+expected+' handle')
            if name.endswith('_dispose'):
                del handles[a]
                return 0
            if name=='_dyld_process_snapshot_get_shared_cache':return self.cache.base
            handle=self.alloc(bytes(8))
            handles[handle]='snapshot'
            if b:self.write(b,bytes(4))
            return handle
        if name=='_dyld_shared_cache_get_mapped_size' and a==self.cache.base:return self.cache.region_size
        if name=='_dyld_shared_cache_get_base_address' and a==self.cache.base:return a
        if name=='_dyld_shared_cache_is_mapped_private' and a==self.cache.base:return 0
        if name=='_dyld_shared_cache_for_each_file' and a==self.cache.base:
            from arm64_callbacks import Invocation,Sequence
            invoke=struct.unpack('<Q',self.read(b+16,8))[0]
            calls=[]
            for file in self.cache.files:
                path=os.fsdecode(file.name)
                if path not in self.path_strings:self.path_strings[path]=self.alloc(path.encode()+b'\0')
                calls.append(Invocation(invoke,(b,self.path_strings[path]),label=name))
            return Sequence(calls,result=0)
        if name=='_dyld_image_get_file_path' and a in getattr(self,'introspection_images',{}):
            return self.introspection_images[a][1]
        if name=='_dyld_shared_cache_copy_uuid' and a==self.cache.base:
            self.write(b,self.cache.read(a+88,16))
            return 0
        if name=='_dyld_shared_cache_for_each_image' and a==self.cache.base:
            from arm64_callbacks import Invocation,LazyCalls,Sequence
            offset,count=struct.unpack('<QQ',self.cache.read(a+136,16))
            if count>32768:raise ValueError('Cache text-image table exceeds budget')
            rows=self.cache.read(a+offset,32*count)
            invoke=struct.unpack('<Q',self.read(b+16,8))[0]
            images=self.__dict__.setdefault('introspection_images',{})
            def reached(index):
                uuid,address,size,path=struct.unpack_from('<16sQII',rows,32*index)
                images[address]=(uuid,a+path)
                return Invocation(invoke,(b,address),label=name)
            sequence=Sequence([],result=0)
            sequence.calls=LazyCalls(count,reached)
            return sequence
        if name in ('_dyld_image_copy_uuid','_dyld_image_get_installname','_dyld_image_for_each_segment_info'):
            from arm64_callbacks import Invocation,Sequence
            uuid,path=self.introspection_images[a]
            if name=='_dyld_image_get_installname':return path
            if name=='_dyld_image_copy_uuid':
                self.write(b,uuid)
                return 1
            invoke=struct.unpack('<Q',self.read(b+16,8))[0]
            count,size=struct.unpack('<II',self.cache.read(a+16,8))
            if size>16777216 or count>size//8:return 0
            commands=self.cache.read(a+32,size)
            pos=0
            calls=[]
            names=self.__dict__.setdefault('segment_names',{})
            for _ in range(count):
                cmd,length=struct.unpack_from('<II',commands,pos)
                if length<8 or pos+length>size:return 0
                if cmd==0x19:
                    if length<72:return 0
                    segment,vmaddr,vmsize,prot=struct.unpack_from('<16sQQ20xI',commands,pos+8)
                    if segment not in names:names[segment]=self.alloc(segment+b'\0')
                    calls.append(Invocation(invoke,(b,names[segment],vmaddr,vmsize,prot),label=name))
                pos+=length
            return Sequence(calls,result=1) if calls else 1
        if name=='_NSModuleForSymbol':
            image=self.loader.image_containing(a&((1<<48)-1))
            return self.image_header(image) if image is not None else 0
        if name=='_NSLibraryNameForModule':
            image=self.image_at_header(a)
            return self.image_path(image) if image is not None else 0
        if name=='@dyld_mark_image_mutable':
            scope=self.__dict__.get('objc_mutable_batches',{}).get(a);index=b&0xffffffff
            if scope is None or index>=len(scope['images']):raise ValueError('ObjC mutable-image request outside its notification')
            if hasattr(scope['images'][index],'cache') and not scope['writable']:
                self.pager.data_const_writer(1);scope['writable']=True
            # Compiled repeats are allowed only after this actual grant.
            self.sync_native_mutable_scope()
            self.mutable_requests.append(index)
            if len(self.mutable_requests)>4096:del self.mutable_requests[:2048]
            return 0 # Block ABI: x0 is the block, x1 the image index.
        if name in ('_toupper','_tolower','___toupper','___tolower'):
            value=a&0xffffffff
            if value==0xffffffff: return value
            if value>255: raise ValueError('C-locale character conversion received an invalid value')
            if name.endswith('toupper') and 97<=value<=122: return value-32
            if name.endswith('tolower') and 65<=value<=90: return value+32
            return value
        if name=='___error': return self.errno
        if name in self.ALLOCATOR: return self.allocator(name,a,b,c,event)
        if name in ('_memcpy','_memmove','_memset','_memcmp','_bzero'):
            count=b if name=='_bzero' else c
            if count>1024*1024: raise ValueError('C memory operation exceeds buffer budget')
            if name=='_memcmp':
                left,right=self.read(a,count),self.read(b,count)
                return next((x-y for x,y in zip(left,right) if x!=y),0)
            data=bytes(count) if name=='_bzero' else bytes([b&255])*count if name=='_memset' else self.read(b,count)
            if count: self.write(a,data)
            return 0 if name=='_bzero' else a
        if name=='__tlv_atexit' and self.native_runtime:return self.register_tlv_terminator(a,b)
        if name=='__tlv_exit' and self.native_runtime:return self.exit_tlv_terminators()
        if name in self.DYLD_API: return self.dyld_api(name,a,b,c,event)
        if name=='_strlen': return len(self.cstring(a))
        if name=='_strcmp':
            left,right=self.cstring(a),self.cstring(b)
            for x,y in zip(left+b'\0',right+b'\0'):
                if x!=y: return x-y
            return 0
        return super().invoke(name,a,b,c,event)
