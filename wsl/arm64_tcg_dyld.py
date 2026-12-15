"""Opt-in pure loader metadata intrinsics; all dynamic dyld APIs retain their bridge."""
import ctypes as c
import os
import struct
from unicorn.unicorn_py3.unicorn import uclib


class Record(c.Structure):
    _fields_=[('address',c.c_uint64),('value',c.c_uint64),('auxiliary',c.c_uint64),
              ('instruction',c.c_uint32),('kind',c.c_uint32)]


def install(bridge):
    if os.environ.get('LUMENWING_TCG_DYLD')!='1': return set()
    shared=getattr(bridge.machine,'macrun_shared_backend',False)
    if not shared:
        configure=uclib.uc_macrun_set_dyld
        configure.argtypes=[c.c_void_p,c.POINTER(Record),c.c_uint32]
        configure.restype=c.c_int
        counter=uclib.uc_macrun_dyld_count
        counter.argtypes=[c.c_void_p,c.c_uint32];counter.restype=c.c_uint64
    header=bridge.main_header()
    # Capture only immutable, loaded metadata. Writable or incomplete headers
    # keep the Python implementation, which reads their bytes on each query.
    size=struct.unpack('<I',bridge.read(header+20,4))[0]+32
    position=header
    for start,last,protection in sorted(bridge.machine.mem_regions()):
        if start<=position<=last:
            if protection&2: return set()
            position=min(last+1,header+size)
            if position==header+size: break
    if position!=header+size: return set()
    platform,minimum,sdk=bridge.build_version(header)
    constants={'_dyld_get_active_platform':platform,
        '_dyld_get_program_sdk_version':sdk,'_dyld_get_program_min_os_version':minimum,
        '_dyld_get_program_sdk_version_token':platform|(sdk<<32),
        '_dyld_get_program_minos_version_token':platform|(minimum<<32),
        '__dyld_get_prog_image_header':header}
    cache=getattr(bridge,'cache',None)
    if cache is not None:
        constants['__dyld_objc_class_count']=cache.objc_class_count()
    # The backend's kind 1 is a raw low-word accessor, and kind 4 compares
    # raw platform numbers. Base-platform conversion and version-set tokens
    # require the full dyld implementation; keep their normal bridge hooks.
    kinds={'_dyld_version_token_get_platform':1,'_dyld_is_simulator_platform':2}
    comparisons={'_dyld_program_sdk_at_least':sdk,'_dyld_program_minos_at_least':minimum}
    # This loader has no prebuilt Swift closure. Match swift_api's two
    # return registers for on-disk requests only. Live table lookups still run.
    pair = (not shared and os.environ.get('LUMENWING_DYLD_PAIR') == '1'
            and hasattr(uclib, 'uc_macrun_dyld_pair') and uclib.uc_macrun_dyld_pair() == 1)
    selector_table=0
    if shared and cache is not None and os.environ.get('LUMENWING_NATIVE_SELECTOR')=='1' and getattr(bridge.machine.client,'native_selector',False) and getattr(bridge.machine.client,'native_dyld_metadata',False):
        selector_table=cache.objc_tables.get('selectors') or 0
        if selector_table:
            from arm64_objc_dyld import StringHashTable
            header=StringHashTable(cache.read,selector_table)
            if header.shift>64:raise ValueError('Native selector table shift exceeds 64 bits')
            span=32+1024+header.mask+1+5*header.capacity
            if span>128*1024**2:raise ValueError('Native selector index exceeds bounded mapping')
            # Cache metadata belongs to the shared-cache pager, while
            # memory_pager owns only ordinary Mach-O segments.
            pager=getattr(bridge,'pager',None)
            if pager is None:raise ValueError('Native selector needs the checked shared-cache pager')
            pager.ensure(selector_table,span)
    mutable=bool(shared and os.environ.get('LUMENWING_NATIVE_MUTABLE_IMAGES')=='1' and getattr(bridge.machine.client,'native_mutable_image',False) and getattr(bridge.machine.client,'native_dyld_metadata',False))
    records=[];names=[]
    for address,name in bridge.calls.items():
        # Bridge-owned thunks share a range hook; leave those on their old path.
        selector=bool(selector_table and name=='__dyld_get_objc_selector')
        mutable_entry=mutable and name=='@dyld_mark_image_mutable'
        if bridge.CODE<=address<bridge.CODE+bridge.CODE_SIZE and not (selector or mutable_entry): continue
        if mutable_entry:value,auxiliary,kind=0,0,6
        elif selector: value,auxiliary,kind=selector_table,0,5
        elif pair and name in ('__dyld_find_protocol_conformance_on_disk',
                               '__dyld_find_foreign_type_protocol_conformance_on_disk'):
            value,auxiliary,kind=2,0,7
        elif name in constants: value,auxiliary,kind=constants[name],0,0
        elif name in kinds: value,auxiliary,kind=0,0,kinds[name]
        elif name in comparisons and platform==1:
            version=comparisons[name]
            value,auxiliary,kind=platform|(version<<32),bridge.macos_fall_set(version),3
        else: continue
        word=struct.unpack('<I',bridge.read(address,4))[0]
        records.append(Record(address,value,auxiliary,word,kind));names.append(name)
    if len(records)>32: raise ValueError('Pure dyld metadata intrinsic table exceeds 32 entries')
    table=(Record*len(records))(*records)
    if shared:
        fallback=None
        if selector_table:
            def fallback(pointer):
                name=bridge.cstring(pointer)
                result=cache.objc_selector(name) or 0
                # The intrinsic reads the canonical cache bytes to verify a
                # hash hit. Map that checked string after a genuine fallback
                # lookup so later calls can use the compiled path.
                if result:bridge.pager.ensure(result,len(name)+1)
                return result
        options={}
        if selector_table:options['selector_fallback']=fallback
        if mutable:options['mutable_image_fallback']=lambda a,b:bridge.invoke('@dyld_mark_image_mutable',a,b,0,{})
        bridge.machine.install_dyld_metadata([(r.address,r.value,r.auxiliary,r.instruction,r.kind) for r in records],**options)
        if mutable:
            current=[(0,0)]
            def update_mutable_scope(block,images):
                desired=(block,images)
                if current[0]!=desired:
                    bridge.machine.mutable_image_scope(block,images)
                    current[0]=desired  # A cancelled/failed update is never acknowledged.
            bridge.native_mutable_scope=update_mutable_scope
            indices_mutable=[i for i,record in enumerate(records) if record.kind==6]
            def mutable_counts():
                native=bridge.machine.client.op('dyld_metadata_counts',bridge.machine.context)
                if len(native)!=len(records):raise RuntimeError('Mutable-image counter shape mismatch')
                return dict(native=sum(native[i] for i in indices_mutable),bridge=sum(bridge.machine._dyld_counts[i] for i in indices_mutable))
            bridge.native_mutable_counts=mutable_counts

        bridge.tcg_dyld_counts=lambda:dict(zip(names,bridge.machine.dyld_metadata_counts()))
        if selector_table:
            indices=[i for i,record in enumerate(records) if record.kind==5]
            def selector_counts():
                native=bridge.machine.client.op('dyld_metadata_counts',bridge.machine.context)
                if len(native)!=len(records):raise RuntimeError('Native selector counter shape mismatch')
                return dict(native=sum(native[i] for i in indices),bridge=sum(bridge.machine._dyld_counts[i] for i in indices))
            bridge.native_selector_counts=selector_counts
    else:
        status=configure(bridge.machine._uch,table,len(records))
        if status: raise ValueError(f'Cannot configure pure dyld metadata: Unicorn error {status}')
        bridge.tcg_dyld_counts=lambda:{name:int(counter(bridge.machine._uch,i)) for i,name in enumerate(names)}
    bridge.tcg_dyld_names=names
    return {record.address for record in records}
