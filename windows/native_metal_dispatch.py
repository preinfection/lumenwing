"""Owned-handle adapter to the C++ drawing dispatcher."""
import ctypes as c
from arm64_metal_remote_queue import SPECS

KINDS={'render_encoder':1,'buffer':2,'render_pipeline':3,'texture':4,'sampler':5,'depth_stencil':6}

class NativeDispatch:
    def __init__(self,path,native):
        self.library=c.CDLL(str(path));self.anchor=None
        if self.library.macrun_dispatch_abi()!=1:raise ValueError('Native dispatcher ABI mismatch')
        new=self.library.macrun_dispatch_new;new.argtypes=[c.POINTER(c.c_void_p)];new.restype=c.c_void_p
        self.register=self.library.macrun_dispatch_resource;self.register.argtypes=[c.c_void_p,c.c_uint64,c.c_void_p,c.c_uint32];self.register.restype=c.c_int
        self.forget=self.library.macrun_dispatch_forget;self.forget.argtypes=[c.c_void_p,c.c_uint64];self.forget.restype=c.c_int
        self.execute=self.library.macrun_dispatch_run;self.execute.argtypes=[c.c_void_p,c.c_void_p,c.c_uint64,c.c_void_p,c.c_uint64];self.execute.restype=c.c_int
        self.free=self.library.macrun_dispatch_free;self.free.argtypes=[c.c_void_p];self.free.restype=None
        functions=[getattr(native,'xm2v_render_encoder_'+SPECS[i][0]) for i in range(1,17)]
        functions += [native.xm2v_buffer_length,native.xm2v_buffer_contents]
        self.functions=functions
        pointers=(c.c_void_p*18)(*[c.cast(f,c.c_void_p).value for f in functions])
        self.anchor=new(pointers)
        if not self.anchor:raise RuntimeError('Native drawing dispatcher creation failed')

    def add(self,identity,pointer,kind):
        code=KINDS.get(kind)
        if code is not None and not self.register(self.anchor,identity,pointer,code):
            raise ValueError('Native dispatcher refused an owned '+kind)

    def remove(self,identity,kind):
        if kind in KINDS and not self.forget(self.anchor,identity):
            raise ValueError('Native dispatcher resource was not owned')

    def run(self,commands,payload,count):
        if type(count) is not int or not 1<=count<=8192 or len(commands)!=count*80 or len(payload)>16*1024*1024:
            raise ValueError('Native drawing batch size is invalid')
        a=c.create_string_buffer(commands);b=c.create_string_buffer(payload)
        if not self.execute(self.anchor,a,count,b,len(payload)):
            raise RuntimeError('Native drawing batch refused; no frame completion inferred')

    def close(self):
        if self.anchor:self.free(self.anchor);self.anchor=None
