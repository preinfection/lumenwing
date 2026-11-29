"""Drain native encoder state calls into the existing checked remote protocol."""
import ctypes as c
import struct

SPECS={
    1:('set_scissor',['ptr','u64','u64','u64','u64']),
    2:('set_viewport',['ptr']+['f64']*6),
    3:('set_stencil_reference_values',['ptr','u32','u32']),
    4:('set_blend_color',['ptr']+['f32']*4),
    5:('set_cull_mode',['ptr','u64']),
    6:('set_front_facing_winding',['ptr','u64']),
    7:('set_depth_stencil',['ptr','ptr']),
    8:('set_vertex_sampler',['ptr','ptr','u32']),
    9:('set_fragment_sampler',['ptr','ptr','u32']),
    10:('set_vertex_buffer',['ptr','ptr','u64','u32']),
    11:('set_fragment_buffer',['ptr','ptr','u64','u32']),
    12:('draw_primitives',['ptr']+['u64']*5),
    13:('draw_indexed_primitives',['ptr','u64','u64','u64','ptr','u64','u64','i64','u64']),
    14:('set_pipeline',['ptr','ptr']),
    15:('set_vertex_texture',['ptr','ptr','u32']),
    16:('set_fragment_texture',['ptr','ptr','u32']),
}

class Command(c.Structure):
    _fields_=[('operation',c.c_uint64),('arguments',c.c_uint64*7)]
class CommandV2(c.Structure):
    _fields_=[('operation',c.c_uint64),('arguments',c.c_uint64*9)]

class NativeQueue:
    def __init__(self,path):
        self.library=c.CDLL(path);self.closed=True
        abi=getattr(self.library,'macrun_remote_queue_abi',None)
        self.abi=abi() if abi else 1
        if self.abi not in (1,2):raise ValueError('Unsupported native remote queue ABI')
        acquire=self.library.macrun_remote_queue_acquire;acquire.restype=c.c_int;acquire.argtypes=[]
        if not acquire():raise RuntimeError('Native remote queue already belongs to another session')
        self.closed=False
        self.count=self.library.macrun_remote_queue_count;self.count.restype=c.c_size_t;self.count.argtypes=[]
        self.data=self.library.macrun_remote_queue_data;self.data.restype=c.POINTER(CommandV2 if self.abi==2 else Command);self.data.argtypes=[]
        self.clear=self.library.macrun_remote_queue_clear;self.clear.restype=None;self.clear.argtypes=[]
        self.release=self.library.macrun_remote_queue_release;self.release.restype=None;self.release.argtypes=[]
        self.names={'_xm2v_render_encoder_'+name for name,_ in SPECS.values()
                    if hasattr(self.library,'xm2v_render_encoder_'+name)}
        self.calls=0
        self.stage_buffer=getattr(self.library,'macrun_remote_queue_stage_buffer',None)
        if self.stage_buffer is not None:
            self.stage_buffer.argtypes=[c.c_uint64,c.c_void_p,c.c_void_p,c.c_size_t];self.stage_buffer.restype=c.c_int
            self.stage_counts=self.library.macrun_remote_queue_stage_counts
            self.stage_counts.argtypes=[c.POINTER(c.c_uint64)];self.stage_counts.restype=None
        if self.abi==2:
            self.payload=self.library.macrun_remote_queue_payload;self.payload.restype=c.c_void_p;self.payload.argtypes=[]
            self.payload_size=self.library.macrun_remote_queue_payload_size;self.payload_size.restype=c.c_size_t;self.payload_size.argtypes=[]
            self.register=self.library.macrun_remote_queue_buffer;self.register.restype=c.c_int
            self.register.argtypes=[c.c_uint64,c.c_void_p,c.c_void_p,c.c_size_t]
            self.forget=self.library.macrun_remote_queue_forget_buffer;self.forget.restype=None;self.forget.argtypes=[c.c_uint64]

    def buffer(self,identity,backing):
        if self.abi==2 and not self.register(identity,backing.address,c.addressof(backing.old),len(backing.data)):
            raise ValueError('Native remote buffer registry refused an owned mapping')

    def forget_buffer(self,identity):
        if self.abi==2:self.forget(identity)

    def function(self,name):return getattr(self.library,name)

    def snapshot_stats(self):
        if self.stage_buffer is None:return None
        counts=(c.c_uint64*5)();self.stage_counts(counts)
        return dict(zip(('bindings','source_bytes','local_copy_bytes','upload_bytes','stage_refusals'),counts))

    def drain(self,backend):
        size=self.count()
        if not 0<=size<=8192:raise ValueError('Native remote queue length is invalid')
        rows=self.data()
        payload_size=self.payload_size() if self.abi==2 else 0
        if payload_size>16*1024*1024:raise ValueError('Native upload queue exceeded 16 MiB')
        if size and self.abi==2 and getattr(backend,'binary_queue',False):
            commands=c.string_at(rows,size*c.sizeof(CommandV2))
            payload=c.string_at(self.payload(),payload_size)
            backend.write(dict(native_queue=dict(version=2,count=size,
                commands=backend.blob(commands),payload=backend.blob(payload))))
            backend.binary_batches+=1;backend.binary_commands+=size
            self.calls+=sum(rows[index].operation!=17 for index in range(size))
            backend.uploaded+=sum(rows[index].arguments[2] for index in range(size) if rows[index].operation==17)
            self.clear();return
        for index in range(size):
            row=rows[index]
            if row.operation==17 and self.abi==2:
                identity,offset,length,start,total=row.arguments[:5]
                if identity not in backend.handles or start>payload_size or length>payload_size-start:
                    raise ValueError('Native queued buffer upload is invalid')
                backend.write(dict(buffer_write=identity,offset=offset,total_size=total,
                    data=backend.blob(c.string_at(self.payload()+start,length))))
                backend.uploaded+=length
                continue
            name,kinds=SPECS[row.operation];arguments=[]
            for kind,value in zip(kinds,row.arguments):
                if kind=='ptr':arguments.append(backend.handle(value))
                elif kind=='f64':arguments.append(dict(value=struct.unpack('<d',struct.pack('<Q',value))[0]))
                elif kind=='f32':arguments.append(dict(value=struct.unpack('<f',struct.pack('<I',value))[0]))
                elif kind=='i64':arguments.append(dict(value=c.c_int64(value).value))
                else:arguments.append(dict(value=value))
            backend.write(dict(call='render_encoder_'+name,abi=['bool',kinds],args=arguments))
        self.calls+=sum(rows[index].operation!=17 for index in range(size));self.clear()

    def close(self):
        if not self.closed:self.release();self.closed=True
