"""Swift-to-Objective-C class realization for the experimental ARM64 runtime.

This is the libobjc side of Swift's ObjC interop handshake, not a Swift
runtime. Semantics follow objc4's realizeSwiftClass/_objc_realizeClassFromSwift
(objc4 runtime/objc-runtime-new.mm) and were checked against the macOS 27.2
(26B123) arm64e shared cache:

* libobjc __objc_realizeClassFromSwift (0x18041ecb8) fatals for cls=nil,
  remaps+names+realizes for previously!=cls, readClass()es for previously=nil
  and otherwise realizes in place.
* libswiftCore calls it as (self, self) at 0x1806a9578 and 0x1806a9718 (class
  metadata update/initialization) and with a descriptor-derived `previously`
  at 0x1806a9384 (ObjC resilient class stubs).
* Cached ObjC metadata update callbacks (class_ro_t+72), e.g. AppIntents
  _TtC10AppIntents14PreparedIntent initializer 0x18ce1eb84, are
  `mov x0,#0; b <type metadata accessor>`: they ignore (cls, arg) and return
  the accessor's metadata, whose initialization calls back into libobjc.

The initializer is invoked as Class init(Class cls, void *arg) with arg=nil,
cooperatively (arm64_callbacks), never by recursively entering Unicorn.
Runtime-constructed (generic) classes, disavowal, stub classref loading,
Swift allocation and nonpointer isa remain explicit failures. No class_rw_t is
materialized in guest memory: native code inspecting objc4-private realized
state is unsupported.
"""
import struct

RO_META=1
RO_HAS_SWIFT_INITIALIZER=0x40
FAST_IS_SWIFT_LEGACY=1
FAST_IS_SWIFT_STABLE=2
MAX_REMAP_CHAIN=64
MAX_REALIZATION_EVENTS=4096
# Mach-O names of the libobjc entry points this module implements. A bridge
# exposing them must route each to SwiftRealization.call (see the patch).
BRIDGE_FUNCTIONS=(('objc','__objc_realizeClassFromSwift'),)

def is_stub_isa(value):
    """objc4 objc_class::isStubClass: a Swift class stub's isa is 1..15."""
    return 1<=value<16

class SwiftRealization:
    def __init__(self,runtime):
        self.runtime=runtime; self.running={}; self.failures={}; self.events=[]
        self.stub_categories={}
    def needs_initializer(self,record):
        # realizeClassMaybeSwift only takes the Swift path for Swift-flagged
        # classes; an initializer field on a non-Swift class is not called.
        return bool(record.get('swift')) and bool(record.get('metadata_initializer'))
    def event(self,**fields):
        if len(self.events)>=MAX_REALIZATION_EVENTS: raise ValueError('Swift class realization trace exceeds budget')
        self.events.append(fields); return fields
    def invoke(self,cls,continuation):
        """Call the class_ro_t metadata initializer; continue after validation."""
        from arm64_callbacks import Invocation,Sequence
        record=self.runtime.records[cls]; initializer=record['metadata_initializer']
        self.running[cls]=self.event(cls=hex(cls),name=record['name'],initializer=hex(initializer),status='running')
        def complete(): self.finish(cls,self.runtime.return_register())
        return Sequence([Invocation(initializer,(cls,0),label=record['name']+' Swift metadata initializer',complete=complete)],result=continuation)
    def finish(self,cls,returned):
        runtime=self.runtime; event=self.running.pop(cls); name=runtime.records[cls]['name']
        event['returned']=hex(returned)
        try:
            if not returned: raise ValueError('returned nil')
            if returned in runtime.records and runtime.records[returned]['is_meta']: raise ValueError(f'returned metaclass {returned:#x}')
            target=runtime.resolve(returned)
            if target not in runtime.records: raise ValueError(f'returned unregistered class pointer {returned:#x}')
            if target not in runtime.realized:
                raise ValueError(f'returned {returned:#x} without realizing it through _objc_realizeClassFromSwift')
            if runtime.resolve(cls)!=target:
                # objc4 realizeSwiftClass: a different result remaps the old class.
                runtime.adopt_identity(cls,target)
                event['remapped']=hex(target)
        except ValueError as exc:
            message=f'Swift metadata initializer for {name} {exc}'
            self.failures[cls]=message; event.update(status='failed',error=message)
            raise ValueError(message) from None
        event['status']='realized'
    def call(self,name,a,b):
        if name=='__objc_realizeClassFromSwift': return self.realize_from_swift(a,b)
        raise ValueError(f'Unknown Swift realization entry point: {name}')
    def realize_from_swift(self,cls,previously):
        """objc4 _objc_realizeClassFromSwift(Class cls, void *previously)."""
        runtime=self.runtime
        if not cls:
            raise ValueError(f'Swift requested that class {previously:#x} be ignored, but libobjc does not support that.')
        if previously and previously!=cls:
            if previously not in runtime.records and previously not in runtime.remapped:
                isa=runtime.read(previously,'<Q')[0]
                if not is_stub_isa(isa): raise ValueError(f'_objc_realizeClassFromSwift relocation source {previously:#x} is neither a registered class nor a Swift class stub')
            runtime.adopt_identity(previously,cls)
            self.event(cls=hex(cls),name=runtime.records[cls]['name'],previously=hex(previously),status='relocated')
            return runtime.realize_without_swift(cls,previously=previously,from_swift=True)
        if not previously:
            raise ValueError(f'Runtime-constructed Swift class registration (_objc_realizeClassFromSwift({cls:#x}, nil), objc4 readClass) is not implemented')
        if cls not in runtime.records:
            raise ValueError(f'In-place Swift realization of class {cls:#x} that no loaded image registered is not implemented')
        return runtime.realize_without_swift(cls,from_swift=True)
    def defer_stub_category(self,stub,label,instance_methods,class_methods):
        # objc4 load_categories_nolock keeps categories on stubs unattached
        # until _objc_realizeClassFromSwift(cls, stub) realizes the class.
        self.stub_categories.setdefault(stub,[]).append((label,instance_methods,class_methods))
