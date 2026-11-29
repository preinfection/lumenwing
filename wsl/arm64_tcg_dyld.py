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
    kinds={'_dyld_get_base_platform':1,'_dyld_version_token_get_platform':1,
        '_dyld_is_simulator_platform':2,'_dyld_version_token_at_least':4}
    comparisons={'_dyld_program_sdk_at_least':sdk,'_dyld_program_minos_at_least':minimum}
    records=[];names=[]
    for address,name in bridge.calls.items():
        # Bridge-owned thunks share a range hook; leave those on their old path.
        if bridge.CODE<=address<bridge.CODE+bridge.CODE_SIZE: continue
        if name in constants: value,auxiliary,kind=constants[name],0,0
        elif name in kinds: value,auxiliary,kind=0,0,kinds[name]
        elif name in comparisons and platform==1:
            version=comparisons[name]
            value,auxiliary,kind=platform|(version<<32),bridge.macos_fall_set(version),3
        else: continue
        word=struct.unpack('<I',bridge.read(address,4))[0]
        records.append(Record(address,value,auxiliary,word,kind));names.append(name)
    if len(records)>32: raise ValueError('Pure dyld metadata intrinsic table exceeds 32 entries')
    table=(Record*len(records))(*records)
    status=configure(bridge.machine._uch,table,len(records))
    if status: raise ValueError(f'Cannot configure pure dyld metadata: Unicorn error {status}')
    bridge.tcg_dyld_names=names
    bridge.tcg_dyld_counts=lambda:{name:int(counter(bridge.machine._uch,i)) for i,name in enumerate(names)}
    return {record.address for record in records}
