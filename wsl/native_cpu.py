"""Version-checked Python binding; no simulator paths or service replies."""
import ctypes as C

U64=C.c_uint64
ABI_VERSION=2
class State(C.Structure):
    _fields_=[('x',U64*31),('q',(U64*2)*32),('sp',U64),('pc',U64),('tpidr',U64),('tpidrro',U64),('pstate',C.c_uint32),('fpcr',C.c_uint32),('fpsr',C.c_uint32),('reserved',C.c_uint32)]
class Result(C.Structure):
    _fields_=[('state',State),('fault_address',U64),('reason',C.c_uint32),('detail',C.c_uint32),('fault_access',C.c_uint32),('fault_size',C.c_uint32),('fault_value',U64)]
class Statistics(C.Structure):
    _fields_=[(s,U64) for s in ('contexts','context_switches','code_reads','invalidated_pages','live_code_pages','jit_instances')]
class HookRange(C.Structure):
    _fields_=[('begin',U64),('end',U64)]
class MemoryRegion(C.Structure):
    _fields_=[('begin',U64),('end',U64),('protection',C.c_uint32),('reserved',C.c_uint32)]

def unsigned(value,bits=64):
    if type(value) is not int or not 0<=value<1<<bits:raise ValueError('Integer outside ABI range')
    return value

class NativeCpu:
    def __init__(self,library,cache_bytes=32*1024*1024):
        self.lib=C.CDLL(str(library));self.runtime=None
        signatures={
            'open':[C.c_size_t,C.POINTER(U64)],'close':[U64],'create':[U64,C.POINTER(U64)],'destroy':[U64,U64],
            'map':[U64,U64,U64,C.c_void_p,C.c_size_t,C.c_uint32],'unmap':[U64,U64,U64,C.c_size_t],
            'map_shared':[U64,U64,U64,C.c_int,U64,C.c_size_t,C.c_uint32],
            'read':[U64,U64,U64,C.c_void_p,C.c_size_t],'write':[U64,U64,U64,C.c_void_p,C.c_size_t],
            'get':[U64,U64,C.POINTER(State)],'set':[U64,U64,C.POINTER(State)],
            'run':[U64,U64,U64,C.POINTER(Result)],'stats':[U64,C.POINTER(Statistics)]}
        signatures.update(step=[U64,U64,C.POINTER(Result)],hooks=[U64,U64,C.POINTER(HookRange),C.c_size_t],clear_exclusive=[U64,U64])
        signatures.update(map_memory=[U64,U64,U64,C.c_void_p,C.c_size_t,C.c_uint32],shared_memory=[U64,U64,U64,C.c_int,U64,C.c_size_t,C.c_uint32],protect=[U64,U64,U64,C.c_size_t,C.c_uint32],host_write=[U64,U64,U64,C.c_void_p,C.c_size_t],notify_write=[U64,U64,U64,C.c_size_t])
        signatures['regions']=[U64,U64,C.POINTER(MemoryRegion),C.c_size_t,C.POINTER(C.c_size_t)]
        signatures['host_write_fd']=[U64,U64,U64,C.c_int,U64,C.c_size_t]
        signatures['notify_file']=[U64,C.c_int,U64,C.c_size_t]
        signatures['notify_backing']=[U64,C.c_int,U64,C.c_size_t]
        signatures['shared_file']=[U64,U64,U64,C.c_int,U64,C.c_size_t,C.c_uint32]
        signatures['private_file']=[U64,U64,U64,C.c_int,U64,C.c_size_t,C.c_uint32]
        signatures['keys_off']=[U64,U64,C.c_uint32]
        signatures['code_domain']=[U64,U64,C.c_uint32]
        signatures['cache_affinity']=[U64,U64,C.c_uint32]
        self.guest_clock_available=hasattr(self.lib,'mr_cpu_guest_clock_abi') and hasattr(self.lib,'mr_cpu_guest_clock')
        if self.guest_clock_available:signatures['guest_clock']=[U64,C.c_int]
        self.native_clock_available=hasattr(self.lib,'mr_cpu_native_clock')
        if self.native_clock_available:signatures['native_clock']=[U64,U64,C.c_uint32,U64]
        self.native_dyld_metadata_available=hasattr(self.lib,'mr_cpu_dyld_metadata') and hasattr(self.lib,'mr_cpu_dyld_metadata_counts')
        if self.native_dyld_metadata_available:
            signatures['dyld_metadata']=[U64,U64,C.POINTER(U64),C.c_size_t]
            signatures['dyld_metadata_counts']=[U64,U64,C.POINTER(U64),C.c_size_t,C.POINTER(C.c_size_t)]
        self.native_mutable_image_available=hasattr(self.lib,'mr_cpu_mutable_image_abi') and hasattr(self.lib,'mr_cpu_mutable_image_scope')
        if self.native_mutable_image_available:signatures['mutable_image_scope']=[U64,U64,U64,C.c_uint32]
        for name,args in signatures.items():
            f=getattr(self.lib,'mr_cpu_'+name);f.argtypes=args;f.restype=C.c_int
        self.lib.mr_cpu_last_error.restype=C.c_char_p
        self.lib.mr_cpu_abi_version.restype=C.c_uint32
        self.lib.mr_cpu_state_size.restype=C.c_size_t;self.lib.mr_cpu_result_size.restype=C.c_size_t
        if (self.lib.mr_cpu_abi_version(),self.lib.mr_cpu_state_size(),self.lib.mr_cpu_result_size())!=(ABI_VERSION,C.sizeof(State),C.sizeof(Result)):
            raise RuntimeError('Native CPU ABI mismatch')
        feature=getattr(self.lib,'mr_cpu_selector_abi',None)
        if feature is not None:feature.argtypes=[];feature.restype=C.c_uint32
        self.native_selector_available=feature is not None and feature()==1
        if self.native_mutable_image_available:
            self.lib.mr_cpu_mutable_image_abi.argtypes=[];self.lib.mr_cpu_mutable_image_abi.restype=C.c_uint32
            self.native_mutable_image_available=self.lib.mr_cpu_mutable_image_abi()==1
        handle=U64();self.check(self.lib.mr_cpu_open(unsigned(cache_bytes),C.byref(handle)));self.runtime=handle.value
    def check(self,status):
        if status:raise RuntimeError(self.lib.mr_cpu_last_error().decode('utf8','replace'))
    def call(self,name,*args):
        if self.runtime is None:raise RuntimeError('Closed native CPU')
        self.check(getattr(self.lib,'mr_cpu_'+name)(self.runtime,*args))
    def close(self):
        if self.runtime is not None:self.call('close');self.runtime=None
    def create(self):
        context=U64();self.call('create',C.byref(context));return context.value
    def destroy(self,context):self.call('destroy',unsigned(context))
    def code_domain(self,context,domain):self.call('code_domain',unsigned(context),unsigned(domain,32))
    def cache_affinity(self,context,enabled):
        if type(enabled) is not bool:raise ValueError('Expected cache affinity boolean')
        self.call('cache_affinity',unsigned(context),int(enabled))
    def attach_guest_clock(self,fd):
        if not self.guest_clock_available:raise RuntimeError('Backend cannot freeze guest clocks')
        feature=self.lib.mr_cpu_guest_clock_abi;feature.argtypes=[];feature.restype=C.c_uint32
        if feature()!=1:raise RuntimeError('Guest clock ABI mismatch')
        self.call('guest_clock',fd)
    def native_clock(self,context,enabled,poll_ns):
        if not self.native_clock_available:raise RuntimeError('Native worker clock capability is unavailable')
        if type(enabled) is not bool:raise ValueError('Expected native clock boolean')
        self.call('native_clock',unsigned(context),int(enabled),unsigned(poll_ns))
    def mutable_image_scope(self,context,block,images):
        if not self.native_mutable_image_available:raise RuntimeError('Compiled mutable-image scope unavailable')
        unsigned(block);unsigned(images,32)
        if (not block)!=(not images) or block%8 or images>65536:raise ValueError('Invalid granted mutable-image scope')
        self.call('mutable_image_scope',unsigned(context),block,images)
    def dyld_metadata(self,context,records):
        if not self.native_dyld_metadata_available:raise RuntimeError('Compiled dyld metadata unavailable')
        if type(records) is not list or len(records)>32:raise ValueError('Pure dyld metadata table exceeds 32 entries')
        words=[];seen=set()
        for record in records:
            if type(record) not in (list,tuple) or len(record)!=6:raise ValueError('Invalid dyld metadata record')
            address,value,auxiliary,instruction,kind,enabled=record
            unsigned(address);unsigned(value);unsigned(auxiliary);unsigned(instruction,32);unsigned(kind,32)
            if address%4 or kind>6 or address in seen or type(enabled) is not bool:raise ValueError('Invalid dyld metadata record')
            seen.add(address);words.extend([address,value,auxiliary,instruction,kind,int(enabled)])
        array=(U64*len(words))(*words);self.call('dyld_metadata',unsigned(context),array,len(records))
    def dyld_metadata_counts(self,context):
        if not self.native_dyld_metadata_available:raise RuntimeError('Compiled dyld metadata unavailable')
        values=(U64*32)();needed=C.c_size_t();self.call('dyld_metadata_counts',unsigned(context),values,32,C.byref(needed))
        if needed.value>32:raise RuntimeError('Invalid compiled metadata counter count')
        return list(values[:needed.value])
    def map(self,context,address,data,kind):
        if not isinstance(data,bytes):raise TypeError('Expected immutable bytes')
        self.call('map',unsigned(context),unsigned(address),data,len(data),unsigned(kind,32))
    def unmap(self,context,address,size):self.call('unmap',unsigned(context),unsigned(address),unsigned(size))
    def protect(self,context,address,size,protection):self.call('protect',unsigned(context),unsigned(address),unsigned(size),unsigned(protection,32))
    def map_memory(self,context,address,data,protection):self.call('map_memory',unsigned(context),unsigned(address),data,len(data),unsigned(protection,32))
    def shared_memory(self,context,address,fd,offset,size,protection):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid descriptor')
        self.call('shared_memory',unsigned(context),unsigned(address),fd,unsigned(offset),unsigned(size),unsigned(protection,32))
    def host_write(self,context,address,data):self.call('host_write',unsigned(context),unsigned(address),data,len(data))
    def shared_file(self,context,address,fd,offset,size,protection):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid file descriptor')
        self.call('shared_file',unsigned(context),unsigned(address),fd,unsigned(offset),unsigned(size),unsigned(protection,32))
    def private_file(self,context,address,fd,offset,size,protection):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid file descriptor')
        self.call('private_file',unsigned(context),unsigned(address),fd,unsigned(offset),unsigned(size),unsigned(protection,32))
    def host_write_fd(self,context,address,fd,offset,size):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid source descriptor')
        self.call('host_write_fd',unsigned(context),unsigned(address),fd,unsigned(offset),unsigned(size))
    def notify_write(self,context,address,size):self.call('notify_write',unsigned(context),unsigned(address),unsigned(size))
    def notify_file(self,fd,offset,size):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid file descriptor')
        self.call('notify_file',fd,unsigned(offset),unsigned(size))
    def notify_backing(self,fd,offset,size):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid backing descriptor')
        self.call('notify_backing',fd,unsigned(offset),unsigned(size))
    def regions(self,context):
        context=unsigned(context);needed=C.c_size_t();self.call('regions',context,None,0,C.byref(needed))
        if needed.value>65536:raise ValueError('Region reporting budget exceeded')
        values=(MemoryRegion*needed.value)();self.call('regions',context,values,len(values),C.byref(needed));return [[value.begin,value.end,value.protection] for value in values]
    def map_shared(self,context,address,fd,offset,size,writable):
        if type(fd) is not int or not 0<=fd<1<<31:raise ValueError('Invalid descriptor')
        if type(writable) is not bool:raise ValueError('Expected writable boolean')
        self.call('map_shared',unsigned(context),unsigned(address),fd,unsigned(offset),unsigned(size),int(writable))
    def read(self,context,address,size):
        unsigned(size)
        if size>16*1024*1024:raise ValueError('Bounded read exceeded')
        buf=C.create_string_buffer(size);self.call('read',unsigned(context),unsigned(address),buf,size);return buf.raw
    def write(self,context,address,data):self.call('write',unsigned(context),unsigned(address),data,len(data))
    def get(self,context):
        state=State();self.call('get',unsigned(context),C.byref(state));return state
    def set(self,context,state):self.call('set',unsigned(context),C.byref(state))
    def run(self,context,budget):
        result=Result();self.call('run',unsigned(context),unsigned(budget),C.byref(result));return result
    def step(self,context):
        result=Result();self.call('step',unsigned(context),C.byref(result));return result
    def clear_exclusive(self,context):self.call('clear_exclusive',unsigned(context))
    def keys_off(self,context,enabled):
        if type(enabled) is not bool:raise ValueError('Expected explicit keys-off CPU mode')
        self.call('keys_off',unsigned(context),int(enabled))
    def hooks(self,context,ranges):
        if type(ranges) is not list or len(ranges)>4096:raise ValueError('Code-hook range budget exceeded')
        values=[]
        for pair in ranges:
            if type(pair) not in (list,tuple) or len(pair)!=2:raise ValueError('Invalid code-hook range')
            values.append(HookRange(unsigned(pair[0]),unsigned(pair[1])))
        array=(HookRange*len(values))(*values);self.call('hooks',unsigned(context),array,len(values))
    def stats(self):
        result=Statistics();self.call('stats',C.byref(result));return {name:getattr(result,name) for name,_ in result._fields_}
