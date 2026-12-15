"""Explicit, opt-in Darwin import bridge for ARM64 startup experiments.

Only the operations implemented below have behavior. Known but unimplemented
function imports bind to diagnostic traps, never empty success stubs. Class
tokens identify imports; they do not implement the corresponding Cocoa class.
Basic guest Objective-C registration/dispatch is separate from Cocoa behavior.
There is no general Foundation, Swift, or AppKit implementation here.
"""
import os, struct
from collections import deque
from types import SimpleNamespace
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_X2,UC_ARM64_REG_LR,UC_ARM64_REG_PC,UC_ARM64_REG_TPIDRRO_EL0,UC_ARM64_REG_Q0,UC_ARM64_REG_Q1,UC_ARM64_REG_Q2,UC_ARM64_REG_Q3

CORE_LIBRARIES={
    '/usr/lib/libSystem.B.dylib':'system',
    '/usr/lib/libobjc.A.dylib':'objc',
    '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit':'appkit',
    '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation':'foundation',
    '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation':'corefoundation',
}

class HostBridge:
    CODE=0x6000000000; DATA=0x6001000000; CODE_SIZE=65536; DATA_SIZE=2*1024*1024
    def __init__(self,machine,streams,environment=None):
        self.machine=machine; self.streams=streams; self.environment=dict(environment or {})
        self.events=[]; self.registrations=[]; self.tls_registrations=[]; self.tls_descriptors={}; self.tls_templates={}; self.tls_storage={}; self.tls_images=set()
        self.loader=None; self.exit_code=None; self.next_data=self.DATA; self.calls={}; self.classes={}; self.string_cache={}
        self.resolvers={}
        # Opt-in per run: these calls are counted rather than traced unless they
        # fail, so high-frequency malloc/free traffic cannot exhaust the bounded
        # trace. Rejections and allocator errors are always traced.
        self.quiet_calls=frozenset(); self.quiet_counts={}; self.recent=deque(maxlen=256)
        machine.mem_map(self.CODE,self.CODE_SIZE); machine.mem_map(self.DATA,self.DATA_SIZE)
        from arm64_callbacks import Callbacks
        self.callbacks=Callbacks(self,self.CODE+self.CODE_SIZE-4096)
        self.exports={group:{} for group in set(CORE_LIBRARIES.values())}
        self.proxies={name:SimpleNamespace(path=name,exports=self.exports[group]) for name,group in CORE_LIBRARIES.items()}
        from arm64_objc import ObjCRuntime
        self.objc=ObjCRuntime(self)
        self.constant_string_class=self.alloc(b'CFConstantString\0')
        # Export aliases share identity. None imply a general class implementation.
        for group in ('foundation','corefoundation'):
            self.exports[group]['___CFConstantStringClassReference']=self.constant_string_class
        for group,names in (
            ('appkit',('NSAlert','NSApplication','NSView','NSWindow')),
            ('foundation',('NSMutableArray','NSObject','NSString','NSUserDefaults','NSBundle','NSDateFormatter','NSFileManager','NSLocale','NSProcessInfo','NSTimeZone'))):
            for name in names:
                ptr=self.alloc(bytes(40)); meta=self.alloc(bytes(40)); self.classes[ptr]=name
                self.objc.host_class(ptr,meta,name)
                self.exports[group]['_OBJC_CLASS_$_'+name]=ptr
                if name=='NSObject':
                    self.exports['objc']['_OBJC_CLASS_$_NSObject']=ptr
                    self.exports['objc']['_OBJC_METACLASS_$_NSObject']=meta
                if name in ('NSMutableArray','NSUserDefaults'): self.exports['corefoundation']['_OBJC_CLASS_$_'+name]=ptr
        self.exports['objc']['__objc_empty_cache']=self.alloc(bytes(16))
        self.exports['system']['___stack_chk_guard']=self.alloc(os.urandom(8))
        self.stderr_handle=self.alloc(b'stderr\0')
        self.exports['system']['___stderrp']=self.alloc(struct.pack('<Q',self.stderr_handle))
        self.exports['system']['__os_log_default']=self.alloc(b'os_log_default\0')
        functions={
            'system':('_getenv','_dlopen','_dlsym','_dlerror','_exit','__exit','_fwrite','_fprintf','___stack_chk_fail',
                      '__os_log_error_impl','_abort_report_np','_os_log_type_enabled','_signal','_sleep','dyld_stub_binder','__tlv_bootstrap'),
            'objc':('_objc_msgSend','_objc_alloc_init','_objc_allocateClassPair','_objc_registerClassPair','_class_addMethod',
                    '_objc_autoreleaseReturnValue','_objc_claimAutoreleasedReturnValue','_objc_enumerationMutation',
                    '_objc_opt_class','_objc_release','_objc_retain','_objc_retainAutorelease','_objc_opt_self',
                    '_sel_registerName','_sel_getName','_sel_isEqual','__objc_realizeClassFromSwift'),
            'appkit':('_NSApplicationMain',),
        }
        for group,names in functions.items():
            for name in names:
                address=self.CODE+len(self.calls)*16
                if address+4>self.CODE+self.CODE_SIZE: raise ValueError('Bridge thunk budget exceeded')
                machine.mem_write(address,b'\xc0\x03\x5f\xd6') # ret; hook performs the ABI call
                self.calls[address]=name; self.exports[group][name]=address
        machine.mem_protect(self.CODE,self.CODE_SIZE,5)
    def alloc(self,data):
        address=(self.next_data+7)&~7
        if address+len(data)>self.DATA+self.DATA_SIZE: raise ValueError('Bridge guest-data budget exceeded')
        self.machine.mem_write(address,data); self.next_data=address+max(1,len(data)); return address
    def read(self,address,size):
        pager=getattr(self,'memory_pager',None)
        if pager is not None: pager.ensure(address,size)
        return bytes(self.machine.mem_read(address,size))
    def cstring(self,pointer,limit=65536):
        if not pointer: raise ValueError('Unexpected NULL C string')
        data=bytearray()
        for offset in range(limit):
            byte=self.read(pointer+offset,1)
            if byte==b'\0': return bytes(data)
            data.extend(byte)
        raise ValueError('Guest C string exceeds bridge budget')
    def library(self,name): return self.proxies.get(name)
    def register_resolver(self,image,symbol,record):
        name='@resolver:'+str(image.path)+':'+symbol
        if name in self.resolvers: return self.resolvers[name]['thunk']
        base=image.address if hasattr(image,'cache') else min(vm for vm,size,offset,length,prot in image.segments if offset==0 and prot)+image.slide
        function=base+record['resolver']
        if not any(vm+image.slide<=function<vm+image.slide+size and prot&4 for vm,size,off,length,prot in image.segments):
            raise ValueError('Export resolver is outside its executable image segments')
        thunk=self.CODE+len(self.calls)*16
        if thunk+4>=self.callbacks.address: raise ValueError('Resolver thunk budget exceeded')
        self.machine.mem_write(thunk,b'\xc0\x03\x5f\xd6'); self.calls[thunk]=name
        self.resolvers[name]=dict(thunk=thunk,function=function,target=None,running=False,symbol=symbol)
        return thunk
    def register_tls(self,image):
        # dyld's TLVDescriptor is { thunk, key, offset }. The offset addresses
        # the image's contiguous regular/zerofill TLS template. This backend
        # has one guest thread; thread creation remains unsupported.
        if image.path in self.tls_images: return
        templates=[(address,size) for name,address,size,flags in image.sections if flags&255 in (0x11,0x12) and size]
        descriptors=[(address,size) for name,address,size,flags in image.sections if flags&255==0x13 and size]
        if descriptors:
            if not templates: raise ValueError('TLS descriptors have no storage template')
            start=min(address for address,size in templates); end=max(address+size for address,size in templates)
            if end-start>1024*1024: raise ValueError('TLS image exceeds storage budget')
            read=getattr(self,'read',self.machine.mem_read)
            cached_formats=bool(getattr(getattr(image,'cache',None),'new_format_tlvs',False))
            bootstrap=image.cache.lookup('/usr/lib/libSystem.B.dylib','__tlv_bootstrap') if cached_formats else None
            if cached_formats and bootstrap is None: raise ValueError('Cached TLS bootstrap symbol is unavailable')
            entries=[]; initial=None; original_key=None; formats=set()
            for address,size in descriptors:
                if size%24 or size//24>4096: raise ValueError('Invalid Darwin TLS descriptor section')
                for position in range(address,address+size,24):
                    function=struct.unpack('<Q',bytes(read(position,8)))[0]
                    # Apple's threadLocalHelpers.s places the private v2 entry
                    # exactly eight bytes after the exported disk bootstrap.
                    cached_v2=cached_formats and function==bootstrap+8
                    if cached_formats and function not in (bootstrap,bootstrap+8): raise ValueError('Unrecognized cached TLS thunk function')
                    formats.add('cache-v2' if cached_v2 else 'disk-v1')
                    if cached_v2:
                        function,cache_key,offset,delta,content_size=struct.unpack('<QIIiI',bytes(read(position,24)))
                        if content_size!=end-start: raise ValueError(f'Cached TLS initial-content size disagrees with its template: image={image.path}, descriptor={position:#x}, encoded={content_size}, sections={end-start}, offset={offset}, delta={delta}')
                        if original_key is not None and cache_key!=original_key: raise ValueError('Cached TLS descriptors disagree on their key')
                        original_key=cache_key
                        if delta and position+16+delta!=start: raise ValueError('Cached TLS initial-content delta disagrees with its template')
                        content=bytes(read(start,content_size)) if delta else bytes(content_size)
                        if initial is not None and initial!=content: raise ValueError('Cached TLS descriptors disagree on initial content')
                        initial=content
                    else: offset=struct.unpack('<Q',bytes(read(position+16,8)))[0]
                    if offset>=end-start: raise ValueError('Darwin TLS descriptor exceeds template')
                    entries.append((position,offset))
            if initial is None: initial=bytes(read(start,end-start))
            key=len(self.tls_registrations)+1; self.tls_templates[key]=initial
            for position,offset in entries:
                native_tlv=getattr(self,'native_tlv',None)
                if native_tlv is not None:native_tlv.invalidate(position)
                self.tls_descriptors[position]=(key,offset)
                self.machine.mem_write(position,struct.pack('<QQ',self.exports['system']['__tlv_bootstrap'],key))
            self.tls_registrations.append(dict(image=str(image.path),descriptors=len(entries),bytes=end-start,guestThreads='per-tsd',sourceFormat=next(iter(formats)) if len(formats)==1 else 'mixed'))
        self.tls_images.add(image.path)
    def constant_string(self,pointer):
        isa,flags,characters,length=struct.unpack('<QQQQ',self.read(pointer,32))
        if isa!=self.constant_string_class: raise ValueError(f'Unsupported Objective-C receiver {pointer:#x}')
        if length>65536: raise ValueError('Constant string exceeds bridge budget')
        if flags==0x7c8: return self.read(characters,length).decode('ascii')
        if flags==0x7d0: return self.read(characters,length*2).decode('utf-16le')
        raise ValueError(f'Unsupported CFConstantString flags {flags:#x}')
    def handle(self,address):
        if self.callbacks.handle(address): return True
        name=self.calls.get(address)
        if name is None: return False
        uc=self.machine; a=uc.reg_read(UC_ARM64_REG_X0); b=uc.reg_read(UC_ARM64_REG_X1); c=uc.reg_read(UC_ARM64_REG_X2)
        event={'symbol':name,'caller':hex(uc.reg_read(UC_ARM64_REG_LR)),'arguments':[hex(a),hex(b),hex(c)]}
        self.recent.append(event)
        quiet=name in self.quiet_calls
        if not quiet: self.trace(event)
        try: value=self.invoke(name,a,b,c,event)
        except Exception as exc:
            event['blocked']=str(exc)
            if quiet: self.trace(event)
            raise
        if quiet:
            self.quiet_counts[name]=self.quiet_counts.get(name,0)+1
            if 'allocatorError' in event: self.trace(event)
        from arm64_objc import GuestCall
        from arm64_callbacks import Sequence
        if isinstance(value,Sequence):
            event['guestCallbacks']=len(value.calls)
            self.callbacks.schedule(value,uc.reg_read(UC_ARM64_REG_LR)); return True
        if isinstance(value,GuestCall):
            event['guestIMP']=hex(value.address); uc.reg_write(UC_ARM64_REG_PC,value.address); return True
        event['return']=hex(value&((1<<64)-1))
        uc.reg_write(UC_ARM64_REG_X0,value&((1<<64)-1)); uc.reg_write(UC_ARM64_REG_PC,uc.reg_read(UC_ARM64_REG_LR))
        return True
    def trace(self,event):
        if len(self.events)>=4096: raise ValueError('Bridge call trace exceeds budget')
        self.events.append(event)
    def resolver_invocation(self,state):
        from arm64_callbacks import Invocation
        state['running']=True
        def complete():
            target=self.machine.reg_read(UC_ARM64_REG_X0)
            if target==state['thunk']: raise ValueError('Export resolver returned its own unresolved thunk')
            executable=target in self.calls or any(vm+i.slide<=target<vm+i.slide+size and prot&4
                for i in self.loader.images if hasattr(i,'segments') for vm,size,off,length,prot in i.segments)
            if not executable: raise ValueError(f'Export resolver returned a non-executable address: {target:#x}')
            state['target']=target; state['running']=False
        return Invocation(state['function'],label=state['symbol']+' export resolver',complete=complete)
    def invoke(self,name,a,b,c,event):
        if name in self.resolvers:
            from arm64_callbacks import Invocation,Sequence
            from arm64_objc import GuestCall
            state=self.resolvers[name]
            if state['target'] is not None: return GuestCall(state['target'])
            if state['running']: raise ValueError('Recursive export resolver: '+state['symbol'])
            return Sequence([self.resolver_invocation(state)],result=lambda:GuestCall(state['target']))
        if name=='__tlv_bootstrap':
            if a not in self.tls_descriptors: raise ValueError('Unregistered Darwin TLS descriptor')
            entry=self.tls_descriptors[a]
            tsd=self.machine.reg_read(UC_ARM64_REG_TPIDRRO_EL0)&~7
            if isinstance(entry,int):target=entry
            else:
                key,offset=entry
                store=self.__dict__.setdefault('tls_storage',{}); base=store.get((tsd,key))
                if base is None: base=store[(tsd,key)]=self.alloc(self.tls_templates[key])
                target=base+offset
            native_tlv=getattr(self,'native_tlv',None)
            if native_tlv is not None:native_tlv.remember(a,tsd,target)
            return target
        if name in ('_exit','__exit'):
            self.exit_code=a&255; self.machine.emu_stop(); return 0
        if name=='_getenv':
            key=self.cstring(a).decode('utf8'); event['key']=key
            value=self.environment.get(key)
            if value is None: return 0
            if '\0' in value: raise ValueError('Environment values cannot contain NULL')
            if ('env',key,value) not in self.string_cache: self.string_cache['env',key,value]=self.alloc(value.encode()+b'\0')
            return self.string_cache['env',key,value]
        if name=='_objc_msgSend':
            selector=self.cstring(b).decode('utf8'); event['selector']=selector
            if a==0:
                # Match objc4's ARM64 nil-return path: x1 and d0..d3 are zero.
                self.machine.reg_write(UC_ARM64_REG_X1,0)
                for reg in (UC_ARM64_REG_Q0,UC_ARM64_REG_Q1,UC_ARM64_REG_Q2,UC_ARM64_REG_Q3): self.machine.reg_write(reg,0)
                return 0
            cls=self.objc.object_class(a)
            if cls is not None and cls not in self.objc.initialized and cls not in self.objc.initializing:
                return self.objc.ensure_initialized(cls,lambda:self.invoke(name,a,b,c,event))
            value=self.objc.dispatch(a,selector)
            if value is not None: return value
            if selector=='UTF8String':
                text=self.constant_string(a); event['string']=text
                if a not in self.string_cache: self.string_cache[a]=self.alloc(text.encode('utf8')+b'\0')
                return self.string_cache[a]
            receiver=self.classes.get(a,hex(a))
            raise ValueError(f'Objective-C method is not implemented: {receiver} {selector}')
        if name=='__objc_realizeClassFromSwift':
            # objc4 _objc_realizeClassFromSwift(cls, previously): see arm64_swift_metadata.
            return self.objc.swift.call(name,a,b)
        if name=='_sel_registerName': return self.objc.intern(a)
        if name=='_sel_getName': return self.objc.intern(a)
        if name=='_sel_isEqual': return int(self.cstring(a)==self.cstring(b))
        if name=='_objc_opt_class':
            cls=self.objc.object_class(a)
            if a and cls is None: raise ValueError('Unregistered Objective-C receiver in objc_opt_class')
            return cls or 0
        if name=='_objc_opt_self':
            if a and self.objc.object_class(a) is None: raise ValueError('Unregistered Objective-C receiver in objc_opt_self')
            return a
        if name in ('_objc_retain','_objc_retainAutorelease','_objc_autoreleaseReturnValue','_objc_claimAutoreleasedReturnValue','_objc_release'):
            if a and a not in self.classes:
                self.constant_string(a) # Only immutable class tokens/constant strings are supported.
            return 0 if name=='_objc_release' else a
        if name=='_dlopen' or (name=='_dlopen_from' and getattr(self,'native_runtime',False)):
            from arm64_callbacks import Sequence
            # dlopen_from(path,mode,addressInCaller) is dlopen on behalf of the image containing that address.
            caller=c if name=='_dlopen_from' else self.machine.reg_read(UC_ARM64_REG_LR); event['mode']=b
            if getattr(self,'native_runtime',False):
                # Binding is always eager, so LAZY and NOW behave alike. Nothing here unloads, so NODELETE already holds.
                # dyld APIs::dlopen_from does not validate the mode: it tests single bits, so naming neither LAZY nor NOW is a lazy open. Real vImage passes 0.
                # dyld would ignore an unknown bit; none has been seen from a real caller, so one stops by name here rather than be guessed at.
                if b&~0x19f: raise ValueError(f'Unsupported dlopen mode {b:#x}')
                if not a: return self.loader.RTLD_MAIN_ONLY if b&self.loader.RTLD_FIRST else self.loader.RTLD_DEFAULT # dyld's magic handles.
                path=self.cstring(a).decode('utf8'); event['path']=path
                handle,image=self.loader.open_native(path,caller,b)
                if not handle or b&self.loader.RTLD_NOLOAD: return handle # dyld runs no initializers for NOLOAD.
                pending=self.loader.take_initializers_for(image)
                return Sequence(pending,result=handle) if pending else handle
            path=self.cstring(a).decode('utf8'); event['path']=path
            # Bridged mode: LAZY or NOW, optionally LOCAL or GLOBAL. LOCAL is accepted but not enforced here. The rest stop by name.
            if b not in (1,2,5,6,9,10): raise ValueError(f'Unsupported dlopen mode {b:#x}')
            handle=self.loader.open(path,caller)
            pending=self.loader.take_initializers()
            return Sequence(pending,result=handle) if pending else handle
        if name=='_NSAddressOfSymbol':
            # The legacy NSSymbol handle is the resolved address.
            return a
        if name in ('_dlsym','_NSLookupAndBindSymbol'):
            if name=='_NSLookupAndBindSymbol':
                symbol=self.cstring(a).decode('utf8')
                if not symbol.startswith('_'): return 0
                symbol=symbol[1:]
                a=self.loader.RTLD_DEFAULT
            else:
                symbol=self.cstring(b).decode('utf8')
            event['lookup']=symbol
            address=self.loader.lookup(a,symbol,self.machine.reg_read(UC_ARM64_REG_LR))
            state=self.resolvers.get(self.calls.get(address))
            if state is None or not getattr(self,'native_runtime',False) or a==self.loader.RTLD_MAIN_ONLY: return address
            # dyld runs a resolver inside dlsym and returns its answer, except for RTLD_MAIN_ONLY (skipResolver), where the thunk stands for the stub.
            if state['target'] is not None: return state['target']
            if state['running']: raise ValueError('Recursive export resolver: '+state['symbol'])
            from arm64_callbacks import Sequence
            return Sequence([self.resolver_invocation(state)],result=lambda:state['target'])
        if name=='_dlerror':
            error=self.loader.last_error; self.loader.last_error=None
            return self.alloc(error.encode()+b'\0') if error else 0
        if name=='_fwrite':
            from unicorn.arm64_const import UC_ARM64_REG_X3
            stream=self.machine.reg_read(UC_ARM64_REG_X3)
            if stream!=self.stderr_handle: raise ValueError('Unsupported FILE stream in fwrite')
            length=b*c
            if not length: return 0
            if length>1024*1024 or len(self.streams[2])+length>4*1024*1024: raise ValueError('Bridge output exceeds budget')
            self.streams[2].extend(self.read(a,length)); return c
        if name=='___stack_chk_fail': raise ValueError('Guest stack protector reported corruption')
        if name=='__dyld_process_info_create': # (task, timestamp, *kernelError). This stand-in loader offers no process info, so NULL and a failure, which the real API can give. Measured asker: real CoreSymbolication under real DVTStackBacktrace, r71, which then has no symbols to name frames with. Nothing is invented for it.
            error=self.machine.reg_read(UC_ARM64_REG_X2)
            if error:self.machine.mem_write(error,struct.pack('<i',5)) # KERN_FAILURE
            return 0
        if name=='__tlv_exit': return 0 # Real exit() runs this thread's thread-local destructors. Registering one, _tlv_atexit, is not implemented and stops by name, so none can exist.
        raise ValueError(f'Darwin bridge function is not implemented: {name}')
