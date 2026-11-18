"""Small guest Objective-C metadata/dispatch engine, not an Apple runtime.

Reads the LP64 class_ro_t and big/small method layouts documented in Darling's
objc4/runtime/objc-runtime-new.h. Supports ordinary class registration and guest
IMPs, ordinary categories and cooperative +load/+initialize callbacks.
Registration, realization and +initialize are separate states. Realization of
Swift classes with a class_ro_t metadata initializer calls the real guest
initializer (arm64_swift_metadata); Swift allocation, runtime-constructed
classes and nonpointer isa remain explicit failures. Imported Cocoa class tokens
are not Cocoa objects.
"""
import struct
from arm64_swift_metadata import SwiftRealization,is_stub_isa,MAX_REMAP_CHAIN,RO_HAS_SWIFT_INITIALIZER
MAX_CLASS_RECORDS=262144
MAX_METHOD_ENTRIES=1000000
MAX_CLASS_DEPTH=128

class GuestCall:
    def __init__(self,address): self.address=address

class MethodTable:
    """Decode immutable class methods on first use; retain category overrides."""
    def __init__(self,runtime=None,pointer=0,base=None):
        self.runtime=runtime;self.pointer=pointer;self.base=base;self.decoded=None;self.overrides={}
    def get(self,name,default=None):
        if name in self.overrides:return self.overrides[name]
        if self.base is not None:return self.base.get(name,default)
        if self.decoded is None:self.decoded=self.runtime.methods(self.pointer)
        return self.decoded.get(name,default)
    def __contains__(self,name):
        marker=object();return self.get(name,marker) is not marker
    def __getitem__(self,name):
        marker=object();value=self.get(name,marker)
        if value is marker:raise KeyError(name)
        return value
    def update(self,methods):self.overrides.update(methods)

class ObjCRuntime:
    def __init__(self,bridge):
        self.bridge=bridge; self.machine=bridge.machine; self.records={}; self.names={}; self.selectors={}; self.instances={}
        self.images=[]
        self.nonlazy_classes={}; self.nonlazy_categories={}; self.loads_scheduled=set()
        # States: registered (records) -> realized -> initializing -> initialized.
        self.initialized=set(); self.initializing=set(); self.realized=set(); self.remapped={}
        self.swift=SwiftRealization(self)
        self.method_list_counts={}; self.method_entry_count=0
        self.ignored_categories=[]
        self.duplicate_classes=[]
    def read(self,address,fmt):
        read=getattr(self.bridge,'read',self.machine.mem_read)
        return struct.unpack(fmt,bytes(read(address,struct.calcsize(fmt))))
    def return_register(self):
        from unicorn.arm64_const import UC_ARM64_REG_X0
        return self.machine.reg_read(UC_ARM64_REG_X0)
    def host_class(self,address,meta,name,superclass=0):
        self.records[address]=dict(name=name,meta=meta,superclass=superclass,methods={},original_methods={},size=8,host=True,is_meta=False)
        self.records[meta]=dict(name=name,meta=meta,superclass=0,methods={},original_methods={},size=40,host=True,is_meta=True)
        self.realized.update((address,meta)) # Host tokens have no guest class_ro_t.
        self.names[name]=address
        self.machine.mem_write(address,struct.pack('<QQQQQ',meta,superclass,0,0,0))
        self.machine.mem_write(meta,struct.pack('<QQQQQ',meta,0,0,0,0))
    def intern(self,pointer):
        name=self.bridge.cstring(pointer).decode('utf8')
        if name not in self.selectors: self.selectors[name]=pointer
        return self.selectors[name]
    def methods(self,pointer,seen=None,exclude=None):
        if not pointer: return {}
        seen=set() if seen is None else seen
        if pointer in seen or len(seen)>128: raise ValueError('Cyclic/oversized Objective-C method-list graph')
        seen=seen|{pointer}
        if pointer&1:
            cache=getattr(self.bridge,'cache',None)
            if cache is None: raise ValueError('Relative method list-of-lists requires a shared cache')
            start=pointer&~1; stride,count=self.read(start,'<II')
            if stride!=8 or count>4096: raise ValueError('Unknown relative method-list array layout')
            result={}
            for index in reversed(range(count)):
                entry=start+8+index*8; raw=self.read(entry,'<Q')[0]; image_index=raw&65535
                if image_index>=len(cache.objc_images): raise ValueError('Relative method-list image index is out of range')
                if cache.objc_images[image_index] not in cache.active_images: continue
                relative=raw>>16
                if relative&(1<<47): relative-=1<<48
                target=entry+relative
                if exclude and target in exclude: continue
                result.update(self.methods(target,seen))
            return result
        flags,count=self.read(pointer,'<II'); small=bool(flags&0x80000000); direct=bool(flags&0x40000000)
        size=flags&0xfffc
        # The shared cache's fixed-up empty list has flags=3, count=0 and
        # no entry stride. There are no entries whose layout needs decoding.
        if count==0: return {}
        if count>4096 or size!=(12 if small else 24): raise ValueError(f'Unsupported Objective-C method-list layout: pointer={pointer:#x}, flags={flags:#x}, count={count}')
        if pointer not in self.method_list_counts:
            if self.method_entry_count+count>MAX_METHOD_ENTRIES: raise ValueError('Objective-C method metadata exceeds budget')
            self.method_list_counts[pointer]=count; self.method_entry_count+=count
        elif self.method_list_counts[pointer]!=count: raise ValueError('Objective-C method-list size changed after registration')
        result={}
        for index in range(count):
            start=pointer+8+size*index
            if small:
                name,types,imp=self.read(start,'<iii'); type_offset=types; imp+=start+8
                cache=getattr(self.bridge,'cache',None)
                cached=cache is not None and cache.selector_base is not None
                if cached:
                    try: cache.mapping(start)
                    except ValueError: cached=False
                if cached:
                    name+=cache.selector_base
                    # Verified in macOS 27 libobjc's method_t::types: v4 cache
                    # type offsets share the selector pool base, not the field.
                    types=(cache.selector_base if cache.objc_opt_version>=4 else start+4)+type_offset if type_offset else 0
                else:
                    name+=start
                    if not direct: name=self.read(name,'<Q')[0]
                    types=start+4+type_offset if type_offset else 0
            else: name,types,imp=self.read(start,'<QQQ')
            selector=self.bridge.cstring(name).decode('utf8'); self.intern(name)
            try:
                if types: self.bridge.cstring(types)
            except (ValueError,UnicodeError) as exc:
                raise ValueError(f'Invalid Objective-C type encoding: selector={selector!r}, list={pointer:#x}, method={start:#x}, types={types:#x}, imp={imp:#x}') from exc
            result[selector]=imp
        return result
    def class_metadata(self,pointer):
        meta,superclass,cache1,cache2,bits=self.read(pointer,'<QQQQQ')
        if is_stub_isa(meta): raise ValueError(f'Swift resilient class stub {pointer:#x} is not a realizable class (objc_loadClassref is not implemented)')
        swift=bits&3
        if swift==3: raise ValueError('Objective-C class has conflicting Swift ABI flags')
        ro=bits&0x00007ffffffffff8
        if not ro: raise ValueError('Objective-C class has no read-only metadata')
        flags,start,size,reserved,layout,name,methods,protocols,ivars,weak,properties=self.read(ro,'<IIIIQQQQQQQ')
        if flags&~0x7ff: raise ValueError(f'Unsupported Objective-C class flags {flags:#x}')
        name=self.bridge.cstring(name).decode('utf8')
        # objc4: metaclasses never have a Swift initializer.
        if flags&RO_HAS_SWIFT_INITIALIZER and flags&1: raise ValueError(f'Objective-C metaclass {name} has a Swift metadata initializer')
        initializer=self.read(ro+72,'<Q')[0] if flags&RO_HAS_SWIFT_INITIALIZER else 0
        if flags&RO_HAS_SWIFT_INITIALIZER and not initializer: raise ValueError('Swift class has a NULL metadata initializer')
        # Registration only reads metadata. Some Apple classes legitimately
        # describe multi-megabyte inline storage; allocation is budgeted later.
        return dict(name=name,meta=meta,superclass=superclass,size=max(size,8),is_meta=bool(flags&1),layout=layout,weak=weak,flags=flags,swift=swift,
                    ro=ro,metadata_initializer=initializer,method_pointer=methods)
    def register_class(self,pointer,depth=0,replacing=None):
        if not pointer or pointer in self.records: return
        if depth>MAX_CLASS_DEPTH or len(self.records)>=MAX_CLASS_RECORDS: raise ValueError('Objective-C class graph exceeds budget')
        record=self.class_metadata(pointer)
        # Loading an image and binding class references does not realize every
        # Swift class. Its initializer is retained for the first actual class use.
        original=MethodTable(self,record['method_pointer'])
        record.update(methods=MethodTable(base=original),original_methods=original,host=False)
        self.records[pointer]=record; name=record['name']
        if not record['is_meta']:
            if name in self.names and self.names[name] not in (pointer,replacing):
                self.duplicate_classes.append(dict(name=name,first=hex(self.names[name]),duplicate=hex(pointer)))
            else: self.names[name]=pointer
        self.register_class(record['meta'],depth+1); self.register_class(record['superclass'],depth+1)
    def resolve(self,cls):
        """objc4 remapClass: follow relocations recorded by Swift realization."""
        steps=0
        while cls in self.remapped:
            cls=self.remapped[cls]; steps+=1
            if steps>MAX_REMAP_CHAIN: raise ValueError('Objective-C class remapping is cyclic or exceeds budget')
        return cls
    def adopt_methods(self,old,new):
        if old==new or old not in self.records: return
        source=self.records[old]['methods']; target=self.records[new]['methods']
        overrides=getattr(source,'overrides',None)
        if overrides: target.overrides.update({k:v for k,v in overrides.items() if k not in target.overrides})
    def adopt_identity(self,old,new):
        """Make `new` stand for `old`: remapping, name, categories, metaclass."""
        if old==new: return
        self.register_class(new,replacing=old)
        record=self.records[new]
        if record['is_meta']: raise ValueError(f'Objective-C class {old:#x} cannot be replaced by metaclass {new:#x}')
        if old in self.records:
            previous=self.records[old]
            if previous['is_meta']: raise ValueError('An Objective-C metaclass cannot be remapped')
            if previous['name']!=record['name']: raise ValueError(f'Replacement class changes its name: {previous["name"]!r} -> {record["name"]!r}')
        self.remapped[old]=new; self.resolve(old)
        if self.names.get(record['name'])==old: self.names[record['name']]=new
        if old in self.records:
            self.adopt_methods(old,new); self.adopt_methods(self.records[old]['meta'],record['meta'])
        for label,instance_methods,class_methods in self.swift.stub_categories.pop(old,[]):
            record['methods'].update(self.methods(instance_methods)); self.records[record['meta']]['methods'].update(self.methods(class_methods))
    def refresh_class(self,cls):
        """Re-read guest metadata a Swift initializer may have completed."""
        record=self.records[cls]; current=self.class_metadata(cls)
        if current['name']!=record['name'] or current['is_meta']!=record['is_meta']:
            raise ValueError(f'Objective-C class identity changed during realization: {record["name"]!r} -> {current["name"]!r}')
        if current['meta']!=record['meta']:
            self.register_class(current['meta']); self.adopt_methods(record['meta'],current['meta'])
        if current['method_pointer']!=record['method_pointer']:
            original=MethodTable(self,current['method_pointer']); table=MethodTable(base=original)
            table.overrides.update(record['methods'].overrides)
            record.update(original_methods=original,methods=table)
        record.update(current)
    def realize(self,cls,continuation,depth=0):
        """Realize cls, superclasses first; Swift initializers run cooperatively."""
        cls=self.resolve(cls)
        if cls in self.swift.failures: raise ValueError(self.swift.failures[cls])
        if cls in self.realized: return continuation()
        if depth>MAX_CLASS_DEPTH: raise ValueError('Objective-C realization chain exceeds budget')
        if cls not in self.records: raise ValueError(f'Unregistered Objective-C class {cls:#x} cannot be realized')
        record=self.records[cls]
        if cls in self.swift.running:
            raise ValueError(f'Recursive realization of Swift class {record["name"]} before its metadata initializer realized it')
        parent=self.resolve(record['superclass'])
        if parent and parent not in self.realized:
            self.register_class(parent)
            return self.realize(parent,lambda:self.realize(cls,continuation,depth+1),depth+1)
        if self.swift.needs_initializer(record): return self.swift.invoke(cls,continuation)
        self.realize_without_swift(cls); return continuation()
    def realize_without_swift(self,cls,previously=None,from_swift=False,depth=0):
        """objc4 realizeClassWithoutSwift, without materializing class_rw_t.

        objc4's methodizeClass(cls, previously) attaches the categories of a
        relocated class; adopt_identity has already moved them, so `previously`
        only documents the relocation here.
        """
        if cls in self.realized: return cls
        if depth>MAX_CLASS_DEPTH: raise ValueError('Objective-C realization chain exceeds budget')
        record=self.records[cls]
        if self.swift.needs_initializer(record) and not from_swift and not record['is_meta']:
            raise ValueError(f'Swift class {record["name"]} with a metadata initializer is unrealized; it cannot be realized without its initializer')
        if not record['host']: self.refresh_class(cls)
        self.realized.add(cls) # objc4 marks RW_REALIZED before realizing dependencies.
        try:
            for field in ('superclass','meta'):
                related=record[field]
                if not related: continue
                self.register_class(related); resolved=self.resolve(related)
                if resolved!=related:
                    # objc4 stores remapClass(superclass/isa) back into cls.
                    self.read(cls,'<QQ'); self.machine.mem_write(cls+(8 if field=='superclass' else 0),struct.pack('<Q',resolved)); record[field]=resolved
                self.realize_without_swift(resolved,depth=depth+1)
        except Exception:
            self.realized.discard(cls); raise
        return cls
    def register_image(self,image):
        if str(image.path) in self.images: return
        cache=getattr(image,'cache',None)
        if cache is not None: cache.active_images.add(image.address)
        for name,address,size,flags in image.sections:
            if name=='__objc_selrefs':
                if size%8 or size//8>65536: raise ValueError('Invalid Objective-C selector-reference section')
                data=bytearray(self.bridge.read(address,size)); changed=False
                for offset in range(0,size,8):
                    old=struct.unpack_from('<Q',data,offset)[0]; canonical=self.intern(old)
                    if canonical!=old: struct.pack_into('<Q',data,offset,canonical); changed=True
                if changed: self.machine.mem_write(address,bytes(data))
        names=[]
        for name,address,size,flags in image.sections:
            if name=='__objc_classlist':
                if size%8 or size//8>4096: raise ValueError('Invalid Objective-C class-list section')
                for offset in range(0,size,8):
                    cls=self.read(address+offset,'<Q')[0]; self.register_class(cls); names.append(self.records[cls]['name'])
        categories=[]
        for name,address,size,flags in image.sections:
            if name=='__objc_catlist':
                if size%8 or size//8>4096: raise ValueError('Invalid Objective-C category-list section')
                for offset in range(0,size,8):
                    pointer=self.read(address+offset,'<Q')[0]
                    label,cls,instance_methods,class_methods=self.read(pointer,'<QQQQ')
                    if not cls:
                        self.ignored_categories.append(dict(image=str(image.path),category=self.bridge.cstring(label).decode('utf8'),reason='missing weak-linked target'))
                        continue
                    category=self.bridge.cstring(label).decode('utf8')
                    if cls not in self.records and is_stub_isa(self.read(cls,'<Q')[0]):
                        # A category on a Swift resilient class stub attaches
                        # when Swift realizes the class with previously=stub.
                        self.swift.defer_stub_category(cls,category,instance_methods,class_methods)
                        categories.append(f'{cls:#x}<stub>('+category+')'); continue
                    self.register_class(cls)
                    if cls not in self.records: raise ValueError('Unregistered Objective-C category target')
                    record=self.records[self.resolve(cls)]; meta=self.records[record['meta']]
                    record['methods'].update(self.methods(instance_methods)); meta['methods'].update(self.methods(class_methods))
                    categories.append(record['name']+'('+category+')')
        self.images.append(str(image.path))
        if names or categories: self.bridge.registrations.append(dict(image=str(image.path),classes=names,categories=categories))
        classes=[]; load_categories=[]
        for name,address,size,flags in image.sections:
            if name not in ('__objc_nlclslist','__objc_nlcatlist') or not size: continue
            if size%8 or size//8>4096: raise ValueError('Invalid Objective-C nonlazy list')
            for offset in range(0,size,8):
                pointer=self.read(address+offset,'<Q')[0]
                if name=='__objc_nlclslist':
                    self.register_class(pointer); classes.append(pointer); record=self.records[pointer]
                    if record['swift']&2 and record['metadata_initializer']:
                        raise ValueError(f'Swift class {record["name"]} with a metadata initializer is not allowed to be non-lazy')
                else:
                    label,cls,instance_methods,class_methods=self.read(pointer,'<QQQQ')
                    if not cls: continue
                    # objc4 prepare_load_methods rejects +load on Swift classes and stubs.
                    stub=cls not in self.records and is_stub_isa(self.read(cls,'<Q')[0])
                    if not stub: self.register_class(cls)
                    if stub or self.records[cls].get('swift',0)&2:
                        raise ValueError('Swift class extensions and categories on Swift classes are not allowed to have +load methods')
                    imp=self.methods(class_methods).get('load')
                    if imp: load_categories.append((cls,imp,self.bridge.cstring(label).decode('utf8')))
        self.nonlazy_classes[image.path]=classes; self.nonlazy_categories[image.path]=load_categories
    def take_load_calls(self,image):
        from arm64_callbacks import Invocation
        result=[]; selector=self.intern(self.bridge.alloc(b'load\0'))
        candidates={cls for classes in self.nonlazy_classes.values() for cls in classes}
        def load_class(cls,ancestors=None):
            if not cls or cls in self.loads_scheduled: return
            ancestors=set() if ancestors is None else ancestors
            if cls in ancestors: raise ValueError('Cyclic superclass chain during +load')
            record=self.records[cls]
            load_class(record['superclass'],ancestors|{cls})
            self.loads_scheduled.add(cls)
            if cls not in candidates: return
            meta_record=self.records[record['meta']]
            pointer=meta_record.get('method_pointer',0)
            if pointer&1:
                # objc4's getLoadMethod uses the final list: preceding lists
                # belong to categories and must receive their own +load calls.
                start=pointer&~1; stride,count=self.read(start,'<II')
                if stride!=8 or not 1<=count<=4096: raise ValueError('Invalid optimized +load method-list array')
                entry=start+8+(count-1)*8; raw=self.read(entry,'<Q')[0]
                cache=getattr(self.bridge,'cache',None); index=raw&65535
                if cache is None or index>=len(cache.objc_images): raise ValueError('Invalid optimized +load owner index')
                if cache.objc_images[index] not in cache.active_images: raise ValueError('Optimized +load owner image is not loaded')
                relative=raw>>16
                if relative&(1<<47): relative-=1<<48
                imp=self.methods(entry+relative).get('load')
            else: imp=meta_record['original_methods'].get('load')
            if imp: result.append(Invocation(imp,(cls,selector),label=record['name']+' +load'))
        for cls in self.nonlazy_classes.get(image.path,[]): load_class(cls)
        for cls,imp,label in self.nonlazy_categories.get(image.path,[]):
            key=('category',imp)
            if key in self.loads_scheduled: continue
            self.loads_scheduled.add(key); result.append(Invocation(imp,(cls,selector),label=self.records[cls]['name']+'('+label+') +load'))
        return result
    def lookup(self,cls,selector):
        seen=set()
        while cls:
            if cls in seen: raise ValueError('Cyclic Objective-C superclass chain')
            seen.add(cls)
            if cls not in self.records: raise ValueError('Unregistered Objective-C superclass')
            record=self.records[cls]
            if selector in record['methods']: return record['methods'][selector]
            cls=self.resolve(record['superclass'])
        return None
    def object_class(self,receiver):
        if receiver in self.remapped: return self.resolve(receiver)
        if receiver in self.records: return receiver
        if receiver in self.instances and self.instances[receiver]['alive']: return self.instances[receiver]['class']
        return None
    def ensure_initialized(self,cls,continuation):
        # This experimental CPU has one guest thread. Reentrant messages on
        # that thread may use a class while its +initialize is executing.
        # +initialize follows realization (objc4 realizeAndInitializeIfNeeded).
        from arm64_callbacks import Invocation,Sequence
        cls=self.resolve(cls)
        if cls in self.initialized or cls in self.initializing: return continuation()
        # A rejected metadata initializer leaves the class unusable, even if a
        # callback had already realized it; nothing retries it silently.
        if cls in self.swift.failures: raise ValueError(self.swift.failures[cls])
        if cls not in self.realized: return self.realize(cls,lambda:self.ensure_initialized(cls,continuation))
        record=self.records[cls]; parent=self.resolve(record['superclass'])
        if parent and parent not in self.initialized and parent not in self.initializing:
            return self.ensure_initialized(parent,lambda:self.ensure_initialized(cls,continuation))
        imp=self.lookup(record['meta'],'initialize')
        if imp is None:
            self.initialized.add(cls); return continuation()
        self.initializing.add(cls)
        def complete():
            self.initializing.remove(cls); self.initialized.add(cls)
        selector=self.intern(self.bridge.alloc(b'initialize\0'))
        return Sequence([Invocation(imp,(cls,selector),label=record['name']+' +initialize',complete=complete)],result=continuation)
    def dispatch(self,receiver,selector):
        cls=self.object_class(receiver)
        if cls is None: return None
        record=self.records[cls]
        target=record['meta'] if receiver in self.records or receiver in self.remapped else cls
        imp=self.lookup(target,selector)
        if imp is not None: return GuestCall(imp)
        # Only plain NSObject/guest objects have these base operations. No
        # allocation of imported NSString/NSApplication/etc. is synthesized.
        plain=not record['host'] or record['name']=='NSObject'
        if selector=='class': return cls
        if selector=='self': return receiver
        if plain and receiver in self.records and selector=='alloc':
            if record['size']>1024*1024: raise ValueError('Objective-C instance allocation exceeds budget')
            ancestor=cls
            while ancestor:
                parent=self.records[ancestor]
                if parent.get('swift'): raise ValueError('Swift Objective-C instance allocation is not implemented')
                if parent['host'] and parent['name']!='NSObject': raise ValueError('Imported Cocoa subclass allocation is unsupported')
                if parent.get('layout') or parent.get('weak'): raise ValueError('Objective-C ivar ownership layout is unsupported')
                if parent.get('flags',0)&4 and not parent.get('flags',0)&256: raise ValueError('Objective-C C++ instance construction is unsupported')
                ancestor=self.resolve(parent['superclass'])
            pointer=self.bridge.alloc(struct.pack('<Q',cls)+bytes(record['size']-8))
            self.instances[pointer]={'class':cls,'alive':True}
            return pointer
        if plain and receiver in self.instances and selector=='init': return receiver
        return None
