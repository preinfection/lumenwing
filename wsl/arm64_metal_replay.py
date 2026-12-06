"""Execute recorded real Metal bridge work on an explicitly selected native backend."""
import ctypes as c
import hashlib,json,mmap,re,struct,time
from collections import OrderedDict
from pathlib import Path
from arm64_metal_recording import ENCODER_ENDS,RETURNS,MAX_BLOB,MAX_TOTAL

TYPES={'void':None,'ptr':c.c_void_p,'string':c.c_char_p,'bool':c.c_bool,
       'u64':c.c_uint64,'i64':c.c_int64,'u32':c.c_uint32,'i32':c.c_int32,
       'f32':c.c_float,'f64':c.c_double}
SETTERS={'pipeline','depth_stencil','stencil_reference_values','blend_color','viewport','scissor',
    'cull_mode','front_facing_winding','vertex_texture','fragment_texture','vertex_sampler',
    'fragment_sampler','vertex_buffer','fragment_buffer','vertex_bytes','fragment_bytes'}
ALLOWED=set(RETURNS)|{kind+'_release' for kind in set(RETURNS.values()) if kind+'_end' not in ENCODER_ENDS}|ENCODER_ENDS
ALLOWED.update('render_encoder_set_'+name for name in SETTERS)
ALLOWED.update({'render_encoder_draw_primitives','render_encoder_draw_indexed_primitives',
    'device_name','device_max_buffer_length','device_supports_family','device_max_threads_per_threadgroup',
    'buffer_contents','buffer_length','buffer_did_modify_range','function_type','texture_replace_region',
    'texture_get_bytes','command_buffer_commit','command_buffer_wait_until_completed','command_buffer_status',
    'command_buffer_error','pixel_format_is_ycbcr',
    'library_function_count','library_extern_function_count','library_function_name_at','library_extern_function_name_at',
    'blit_encoder_copy_texture_to_texture','blit_encoder_generate_mipmaps','blit_encoder_synchronize_texture',
    'blit_encoder_update_fence','blit_encoder_wait_fence',
    'compute_encoder_set_pipeline','compute_encoder_set_buffer','compute_encoder_set_texture',
    'compute_encoder_set_sampler','compute_encoder_set_bytes','compute_encoder_set_threadgroup_memory_length',
    'compute_encoder_use_buffer','compute_encoder_use_texture','compute_encoder_update_fence','compute_encoder_wait_fence',
    'compute_encoder_dispatch_threads','compute_encoder_dispatch_threadgroups',
    'compute_pipeline_max_threads','compute_pipeline_thread_width','compute_pipeline_static_tg_mem'})


class Replay:
    def __init__(self,folder,native,loader,cache,save_readbacks=None,allow_incomplete=False):
        self.allow_incomplete=allow_incomplete # a recording cut off by its task's end (a simulator boot stopped by signal) has no closing record
        self.root=Path(folder);self.native=native;self.loader=loader;self.cache=str(cache)
        self.handles={};self.kinds={};self.functions={};self.blobs=OrderedDict();self.total=0
        self.seen={};self.cached_bytes=0
        self.readbacks=[];self.uploaded=0;self.calls=0;self.times={}
        self.save_readbacks=Path(save_readbacks) if save_readbacks else None
        self.gpu_times=[]
        self.contents=self.function('buffer_contents',['ptr',['ptr']])
        self.length=self.function('buffer_length',['u64',['ptr']])
        self.error=getattr(native,'xm2v_last_error');self.error.restype=c.c_char_p;self.error.argtypes=[]

    def function(self,name,abi):
        if name not in ALLOWED:raise ValueError(f'Unsupported recorded Metal operation {name}')
        prototype=(abi[0],tuple(abi[1]))
        if prototype[0] not in TYPES or any(t not in TYPES or t=='void' for t in prototype[1]):raise ValueError('Invalid recorded C ABI')
        if name in self.functions:
            old,fn=self.functions[name]
            if old!=prototype:raise ValueError('Recorded C ABI changed within the stream')
            return fn
        fn=getattr(self.native,'xm2v_'+name)
        fn.restype=TYPES[abi[0]];fn.argtypes=[TYPES[tag] for tag in abi[1]]
        self.functions[name]=(prototype,fn)
        return fn

    def blob(self,node):
        digest=node['blob'];size=node['size']
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('Invalid Metal payload identity')
        if not isinstance(size,int) or not 0<=size<=MAX_BLOB:raise ValueError('Invalid Metal payload size')
        if digest in self.seen and self.seen[digest]!=size:raise ValueError('Recorded Metal payload has conflicting sizes')
        if digest not in self.blobs:
            if digest not in self.seen and self.total+size>MAX_TOTAL:raise ValueError('Recorded Metal payloads exceed 512 MiB')
            path=self.root/'blobs'/digest
            if path.stat().st_size!=size:raise ValueError('Recorded Metal payload size changed')
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('Recorded Metal payload hash changed')
            if digest not in self.seen:self.seen[digest]=size;self.total+=size
            if size>64*1024*1024:return data
            self.blobs[digest]=data;self.cached_bytes+=size
            while self.cached_bytes>64*1024*1024:
                _,old=self.blobs.popitem(last=False);self.cached_bytes-=len(old)
        data=self.blobs[digest];self.blobs.move_to_end(digest)
        if len(data)!=size:raise ValueError('Recorded Metal payload has conflicting sizes')
        return data

    def argument(self,node,tag,keep,depth=0):
        if depth>4:raise ValueError('Recorded Metal pointer nesting exceeds four levels')
        if 'value' in node:
            if tag in ('ptr','string'):raise ValueError('A recorded raw pointer is not relocatable')
            return node['value']
        if tag not in ('ptr','string'):raise ValueError('Recorded pointer supplied for a scalar argument')
        if node.get('null'):return None
        if 'handle' in node:
            return self.handles[node['handle']]
        if 'out' in node:
            size=node['out']
            if not isinstance(size,int) or not 0<=size<=MAX_BLOB:raise ValueError('Recorded output size is invalid')
            buffer=c.create_string_buffer(size);keep.append(buffer);return buffer
        if 'blob' in node:
            if node['size']>8*1024*1024:
                if node.get('patches'):raise ValueError('Recorded pointer tables exceed 8 MiB')
                digest=node['blob'];size=node['size']
                if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or not 0<size<=MAX_BLOB:
                    raise ValueError('Invalid large Metal payload')
                if digest not in self.seen and self.total+size>MAX_TOTAL:raise ValueError('Recorded Metal payloads exceed 512 MiB')
                with (self.root/'blobs'/digest).open('rb') as file:
                    if file.seek(0,2)!=size:raise ValueError('Recorded Metal payload size changed')
                    mapped=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_COPY)
                if hashlib.sha256(mapped).hexdigest()!=digest:
                    mapped.close();raise ValueError('Recorded Metal payload hash changed')
                if digest not in self.seen:self.seen[digest]=size;self.total+=size
                keep.append(mapped)
                address=c.addressof(c.c_ubyte.from_buffer(mapped))
                return c.cast(c.c_void_p(address),c.c_char_p) if tag=='string' else c.c_void_p(address)
            data=bytearray(self.blob(node))
            for offset,child in node.get('patches',[]):
                if not isinstance(offset,int) or offset<0 or offset+8>len(data):raise ValueError('Recorded pointer patch is out of bounds')
                value=self.argument(child,'ptr',keep,depth+1)
                address=value if isinstance(value,int) else c.cast(value,c.c_void_p).value if value is not None else 0
                struct.pack_into('<Q',data,offset,address or 0)
            buffer=c.create_string_buffer(bytes(data));keep.append(buffer)
            return c.cast(buffer,c.c_char_p) if tag=='string' else buffer
        raise ValueError('Unknown recorded Metal argument')

    def run(self):
        path=self.root/'calls.jsonl'
        if path.stat().st_size>64*1024*1024:raise ValueError('Recorded Metal metadata exceeds 64 MiB')
        lines=path.read_text().splitlines();rows=[]
        for index,line in enumerate(lines):
            try:rows.append(json.loads(line))
            except ValueError:
                if self.allow_incomplete and index==len(lines)-1:break # a last line cut mid-write
                raise
        complete=bool(rows) and rows[-1].get('completed') is True
        if (not rows or rows[0].get('format')!='macrun-metal-calls' or rows[0].get('version')!=1
                or rows[0].get('pointer_bits')!=64 or not (complete or self.allow_incomplete)):
            raise ValueError('Metal recording is unsupported or incomplete')
        if not complete:rows.append(dict(completed=False)) # replay every recorded call; the loop below stops before the last row
        started=time.perf_counter_ns();previous_readback=started
        for row in rows[1:-1]:
            if 'buffer_write' in row:
                buffer=self.handles[row['buffer_write']];data=self.blob(row['data'])
                size=self.length(buffer);destination=self.contents(buffer)
                offset=row.get('offset',0)
                if (not isinstance(offset,int) or offset<0 or offset+len(data)>size
                        or row.get('total_size',size)!=size or not destination):
                    raise ValueError('Recorded upload does not fit a CPU-mapped buffer')
                c.memmove(destination+offset,data,len(data));self.uploaded+=len(data)
                continue
            name=row['call'];abi=row['abi'];fn=self.function(name,abi)
            if len(row['args'])!=len(abi[1]):raise ValueError('Recorded Metal argument count changed')
            keep=[];args=[self.argument(n,tag,keep) for n,tag in zip(row['args'],abi[1])]
            if name=='device_open_direct':args=[self.loader.encode(),None,None,self.cache.encode()]
            if name=='command_buffer_release' and hasattr(self.native,'xm2v_command_buffer_times'):
                timing=self.native.xm2v_command_buffer_times
                timing.argtypes=[c.c_void_p,c.POINTER(c.c_double)];timing.restype=c.c_bool
                values=(c.c_double*4)();available=bool(timing(args[0],values))
                self.gpu_times.append(dict(readbacks_seen=len(self.readbacks),available=available,
                    gpu_duration_ms=(values[1]-values[0])*1000 if available and values[1]>=values[0]>0 else None))
            if name=='command_buffer_wait_until_completed':
                # A simulator task's bridge polls (arm64_metal_wait) and records the guest's own timeout, which may be 1 ms;
                # replay waits as long as a frame can take instead (measured 2026-12-06: replay timed out at the recorded 1).
                args[1]=max(int(args[1] or 0),60000)
            before=time.perf_counter_ns();answer=fn(*args);after=time.perf_counter_ns()
            count,elapsed=self.times.get(name,(0,0));self.times[name]=(count+1,elapsed+after-before);self.calls+=1
            if name.endswith('_release') or name in ENCODER_ENDS:
                identity=row['args'][0].get('handle')
                if identity is not None:
                    self.handles.pop(identity);self.kinds.pop(identity,None)
            if 'result_handle' in row:
                if not answer:raise RuntimeError(f'{name}: {self.error()!r}')
                identity=row['result_handle']
                if identity in self.handles:raise ValueError('Recorded resource identity was reused')
                self.handles[identity]=answer
                self.kinds[identity]=RETURNS[name]
            elif abi[0]=='bool' and row.get('result') and not answer:
                raise RuntimeError(f'{name}: {self.error()!r}')
            if name=='texture_get_bytes' and answer:
                expected=self.blob(row['readback']);actual=c.string_at(args[1],len(expected))
                digest=hashlib.sha256(actual).hexdigest()
                differing=sum(a!=b for a,b in zip(actual,expected))
                delta=max((abs(a-b) for a,b in zip(actual,expected)),default=0)
                self.readbacks.append(dict(sequence=len(self.readbacks)+1,sha256=digest,
                    expected_sha256=row['readback']['blob'],differing_bytes=differing,maximum_channel_delta=delta,
                    interval_ms=(after-previous_readback)/1e6,recorded_graphics_only=True))
                previous_readback=time.perf_counter_ns()
                if self.save_readbacks is not None:
                    self.save_readbacks.mkdir(parents=True,exist_ok=True)
                    from PIL import Image
                    width,height=int(args[7]),int(args[8])
                    image=Image.frombytes('RGBA',(width,height),actual,'raw','BGRA',int(args[2]),1)
                    image=image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                    if len(self.readbacks)==1:image.save(self.save_readbacks/'first.png')
                    image.save(self.save_readbacks/'last.png')
        return dict(calls=self.calls,elapsed_ms=(time.perf_counter_ns()-started)/1e6,
            buffer_upload_bytes=self.uploaded,readbacks=self.readbacks,
            gpu_times=self.gpu_times,
            call_totals_ms={name:dict(count=count,total_ms=elapsed/1e6) for name,(count,elapsed) in self.times.items()},
            live_fps_evidence=False,sustained_60_fps_verified=False)

    def close(self):
        """Release owned native objects after an interrupted or refused recording."""
        for identity in sorted(self.handles,reverse=True):
            kind=self.kinds[identity]
            name='render_encoder_end' if kind=='render_encoder' else kind+'_release'
            fn=self.function(name,['bool' if kind=='render_encoder' else 'void',['ptr']])
            handle=self.handles.pop(identity);self.kinds.pop(identity)
            fn(handle)
