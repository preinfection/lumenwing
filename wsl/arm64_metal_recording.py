"""Bounded, relocatable Metal bridge recordings for native-backend comparisons.

Recordings contain real shader/data payloads and belong in private scratch space.
They measure graphics execution separately from guest emulation and live delivery.
"""
import ctypes as c
import hashlib
import json
from pathlib import Path
import struct

MAX_BLOB=256*1024*1024
MAX_TOTAL=512*1024*1024
SKIP={'last_error','device_work_counts_text','work_counts_release','command_buffer_times'}
RETURNS={
    'device_open_direct':'device','queue_new':'queue','command_buffer_new':'command_buffer',
    'render_encoder_new':'render_encoder','texture_new':'texture',
    'buffer_new_linear_texture':'texture','buffer_new':'buffer',
    'buffer_new_page_aligned':'buffer','buffer_clone':'buffer',
    'library_new_with_data':'library','render_pipeline_new':'render_pipeline',
    'depth_stencil_new':'depth_stencil','sampler_new':'sampler','event_new':'event','fence_new':'fence',
    'texture_new_view':'texture','blit_encoder_new':'blit_encoder',
    'compute_encoder_new':'compute_encoder','compute_pipeline_new':'compute_pipeline',
    'compute_pipeline_new_with_linked':'compute_pipeline',
}
ENCODER_ENDS={'render_encoder_end','blit_encoder_end','compute_encoder_end'}
FUNCTIONS={'library_new_function_with_descriptor','library_new_function',
    'library_new_extern_function','library_new_function_specialized',
    'library_new_function_specialized_zero_rest'}
RETURNS.update({name:'function' for name in FUNCTIONS})


def type_tag(kind):
    if kind is None:return 'void'
    if kind is c.c_void_p:return 'ptr'
    if kind is c.c_char_p:return 'string'
    if isinstance(kind,type) and issubclass(kind,c._Pointer):return 'ptr'
    if kind is c.c_bool:return 'bool'
    if kind is c.c_float:return 'f32'
    if kind is c.c_double:return 'f64'
    for tag,ctype in [('u64',c.c_uint64),('i64',c.c_int64),('u32',c.c_uint32),('i32',c.c_int32)]:
        if kind is ctype:return tag
    raise ValueError(f'Unsupported recording ABI type {kind}')


def pointer(value):
    if value is None:return 0
    if isinstance(value,int):return value
    if isinstance(value,bytes):return c.cast(c.c_char_p(value),c.c_void_p).value
    return c.cast(value,c.c_void_p).value or 0


class Recording:
    def __init__(self,folder,native):
        self.root=Path(folder);self.root.mkdir(parents=True,exist_ok=False)
        (self.root/'blobs').mkdir()
        # Line-buffered: a simulator task ends by signal or exit without closing this, and a buffered log was found empty (2026-12-06).
        self.log=(self.root/'calls.jsonl').open('w',encoding='utf8',buffering=1)
        self.native=native;self.functions={};self.handles={};self.kinds={}
        self.dependencies={};self.buffers={};self.snapshots={};self.next_handle=1
        self.retained=0;self.records=0;self.closed=False
        self.write(dict(format='macrun-metal-calls',version=1,pointer_bits=64,
            live_fps_evidence=False,description='Exact C ABI inputs; shader/data blobs are private guest assets'))

    def write(self,record):
        if self.records>=100000:raise ValueError('Metal recording exceeds 100000 records')
        self.log.write(json.dumps(record,separators=(',',':'))+'\n');self.records+=1

    def blob(self,data,patches=()):
        data=bytes(data)
        if len(data)>MAX_BLOB:raise ValueError('Metal recording blob exceeds 256 MiB')
        digest=hashlib.sha256(data).hexdigest();path=self.root/'blobs'/digest
        if not path.exists():
            if self.retained+len(data)>MAX_TOTAL:raise ValueError('Metal recording exceeds 512 MiB of payloads')
            path.write_bytes(data);self.retained+=len(data)
        node=dict(blob=digest,size=len(data))
        if patches:node['patches']=list(patches)
        return node

    def memory(self,value,size,patches=()):
        if not 0<=size<=MAX_BLOB:raise ValueError('Metal recording memory size is invalid')
        return self.blob(c.string_at(pointer(value),size),patches) if pointer(value) else dict(null=True)

    def handle(self,value):
        address=pointer(value)
        if not address:return dict(null=True)
        if address not in self.handles:raise ValueError('Metal recording encountered an unowned resource handle')
        return dict(handle=self.handles[address])

    def descriptor(self,value,size,handle_offsets=(),arrays=()):
        data=bytearray(c.string_at(pointer(value),size));patches=[]
        for offset in handle_offsets:
            handle,=struct.unpack_from('<Q',data,offset)
            patches.append([offset,self.handle(handle)]);struct.pack_into('<Q',data,offset,0)
        for offset,item_size,handles in arrays:
            address,count=struct.unpack_from('<QI',data,offset)
            if count>1024:raise ValueError('Metal descriptor recording count exceeds 1024')
            if not address and count:raise ValueError('Metal descriptor recording has a null array')
            node=self.descriptor(address,count*item_size,range(0,count*item_size,8) if handles else ()) if count else dict(null=True)
            patches.append([offset,node]);struct.pack_into('<Q',data,offset,0)
        return self.blob(data,patches)

    def constants(self,value,count):
        if not 0<=count<=1024:raise ValueError('Metal constant recording count is invalid')
        if not count:return dict(null=True)
        data=bytearray(c.string_at(pointer(value),count*40));patches=[]
        for offset in range(0,len(data),40):
            label,address,length=struct.unpack_from('<QQQ',data,offset+16)
            if length>4096:raise ValueError('Metal recorded constant exceeds 4096 bytes')
            patches.append([offset+16,self.blob(c.string_at(label)+b'\0') if label else dict(null=True)])
            patches.append([offset+24,self.memory(address,length)])
            struct.pack_into('<QQ',data,offset+16,0,0)
        return self.blob(data,patches)

    def argument(self,name,index,kind,value,args):
        tag=type_tag(kind)
        if tag=='string':return self.blob(value+b'\0') if value is not None else dict(null=True)
        if tag!='ptr':return dict(value=value)
        if not pointer(value):return dict(null=True)
        if pointer(value) in self.handles:return self.handle(value)
        if name=='device_open_direct':
            if index==1:raise ValueError('Direct driver function pointers cannot be recorded')
        if name=='device_name' and index==1:return dict(out=int(args[2]))
        if name=='command_buffer_error' and index==1:return dict(out=int(args[2]))
        if name in ('library_function_name_at','library_extern_function_name_at') and index==2:
            return dict(out=int(args[3]))
        if name=='device_max_threads_per_threadgroup' and index==1:return dict(out=24)
        if name=='texture_get_bytes' and index==1:
            size=(int(args[3]) or int(args[2])*max(1,int(args[8])))*max(1,int(args[9]))
            return dict(out=size)
        if name in ('buffer_new','buffer_new_page_aligned') and index==3:return self.memory(value,int(args[1]))
        if name=='library_new_with_data' and index==1:return self.memory(value,int(args[2]))
        if name=='texture_new' and index==1:return self.descriptor(value,80)
        if name=='buffer_new_linear_texture' and index==1:return self.descriptor(value,80)
        if name=='sampler_new' and index==1:return self.descriptor(value,80)
        if name=='depth_stencil_new' and index==1:return self.descriptor(value,112)
        if name=='render_encoder_new' and index==1:
            count,=struct.unpack('<I',c.string_at(pointer(value),4))
            if count>8:raise ValueError('Recorded render pass exceeds eight attachments')
            return self.descriptor(value,648,[*(8+72*i for i in range(count)),584,616])
        if name=='render_pipeline_new' and index==1:
            return self.descriptor(value,720,(0,8),[(o,s,o<688) for o,s in zip(range(624,720,16),(8,8,8,8,24,32))])
        if name=='compute_pipeline_new_with_linked' and index in (2,4):
            count=int(args[index+1])
            if not 0<=count<=1024:raise ValueError('Metal linked function count exceeds 1024')
            return self.descriptor(value,count*8,range(0,count*8,8)) if count else dict(null=True)
        if name in FUNCTIONS:
            if index in (1,2) and kind is c.c_char_p:return self.blob(value+b'\0') if value else dict(null=True)
            if name.endswith('with_descriptor') and index==3:return self.constants(value,int(args[4]))
            if '_specialized' in name and index==2:return self.constants(value,int(args[3]))
        if name=='texture_replace_region' and index==9:
            size=(int(args[11]) or int(args[10])*max(1,int(args[5])))*max(1,int(args[6]))
            return self.memory(value,size)
        if name in ('render_encoder_set_vertex_bytes','render_encoder_set_fragment_bytes','compute_encoder_set_bytes') and index==1:
            return self.memory(value,int(args[2]))
        raise ValueError(f'Metal recording does not yet describe {name} pointer argument {index}')

    def sync_inputs(self,name,args):
        if not (name.startswith(('render_encoder_','compute_encoder_','blit_encoder_')) or
                name in ('buffer_did_modify_range','buffer_new_linear_texture')):return
        wanted=set()
        for arg in args:
            if isinstance(arg,int) and arg in self.handles:
                handle=self.handles[arg]
                if self.kinds.get(handle)=='buffer':wanted.add(handle)
                wanted.update(self.dependencies.get(handle,()))
        for handle in sorted(wanted):
            entry=self.buffers.get(handle)
            if entry is None:continue
            address,length=entry
            if not address or not length:continue
            data=c.string_at(address,length)
            previous=self.snapshots.setdefault(handle,{})
            # Large uniform arenas change in small regions. Preserve exact bytes
            # while retaining only changed 64-KiB chunks, never another arena copy.
            for offset in range(0,length,65536):
                chunk=memoryview(data)[offset:offset+65536]
                digest=hashlib.sha256(chunk).hexdigest()
                if previous.get(offset)==digest:continue
                self.write(dict(buffer_write=handle,offset=offset,total_size=length,data=self.blob(chunk)))
                previous[offset]=digest

    def wrap(self,name,fn,result,arguments):
        if name in SKIP:return fn
        prototype=(type_tag(result),tuple(map(type_tag,arguments)))
        previous=self.functions.get(name)
        if previous:
            if previous[0]!=prototype:raise ValueError(f'Metal recording ABI changed for {name}')
            return previous[1]
        def call(*args):
            self.sync_inputs(name,args)
            encoded=[self.argument(name,i,kind,value,args) for i,(kind,value) in enumerate(zip(arguments,args))]
            answer=fn(*args)
            row=dict(call=name,abi=[prototype[0],list(prototype[1])],args=encoded)
            if name in RETURNS and answer:
                handle=self.next_handle;self.next_handle+=1
                address=pointer(answer)
                if address in self.handles:raise ValueError('Metal constructor returned a live handle address twice')
                self.handles[address]=handle;self.kinds[handle]=RETURNS[name]
                row['result_handle']=handle
                if RETURNS[name]=='buffer':
                    contents=self.native.xm2v_buffer_contents;contents.restype=c.c_void_p;contents.argtypes=[c.c_void_p]
                    length=self.native.xm2v_buffer_length;length.restype=c.c_uint64;length.argtypes=[c.c_void_p]
                    self.buffers[handle]=(contents(answer),int(length(answer)))
                    if self.buffers[handle][1]>64*1024*1024:raise ValueError('Recorded GPU buffer exceeds 64 MiB')
                if name=='buffer_new_linear_texture':self.dependencies[handle]={self.handles[pointer(args[0])]}
                if name=='texture_new_view':
                    self.dependencies[handle]=self.dependencies.get(self.handles[pointer(args[0])],set())
            elif name=='buffer_contents':row['memory_result']=self.handles[pointer(args[0])]
            elif prototype[0]!='void':row['result']=answer
            if name=='texture_get_bytes' and answer:
                size=encoded[1]['out'];row['readback']=self.blob(c.string_at(pointer(args[1]),size))
            self.write(row)
            if name.endswith('_release') or name in ENCODER_ENDS:
                address=pointer(args[0]);handle=self.handles.pop(address,None)
                if handle is not None:
                    self.buffers.pop(handle,None);self.snapshots.pop(handle,None);self.dependencies.pop(handle,None)
            return answer
        self.functions[name]=(prototype,call)
        return call

    def close(self,completed=False):
        if self.closed:return
        try:self.write(dict(completed=bool(completed),retained_bytes=self.retained,records=self.records))
        finally:self.log.close();self.closed=True
