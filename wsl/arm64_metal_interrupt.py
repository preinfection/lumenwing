"""Default-off native dispatch for fixed-signature Metal encoder calls."""
import ctypes as c
import os
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib


class Resource(c.Structure):
    _fields_=[('handle',c.c_void_p),('kind',c.c_uint32),('mirror',c.c_void_p),
              ('contents',c.c_void_p),('length',c.c_uint64)]
class Operation(c.Structure):
    _fields_=[('function',c.c_void_p),('operation',c.c_uint32)]
class State(c.Structure):
    _fields_=[('read',c.c_void_p),('write',c.c_void_p),('x',c.c_int*17),
              ('pc',c.c_int),('nzcv',c.c_int),('q',c.c_int*6),
              ('resources',c.POINTER(Resource)),('operations',c.POINTER(Operation)),
              ('resource_count',c.c_uint32),('operation_count',c.c_uint32),
              ('calls',c.c_uint64),('error',c.c_int),('read_memory',c.c_void_p),('sp',c.c_int),
              ('read_batch',c.c_void_p),('write_batch',c.c_void_p),('stage_buffer',c.c_void_p),
              ('mirror_sync',c.c_void_p)]


class NativeSetters:
    def __init__(self,machine,library_path,native,symbols,remote_queue=None):
        symbols=dict(enumerate(symbols)) if isinstance(symbols,list) else symbols
        self.library=c.CDLL(library_path)
        self.abi=self.library.macrun_metal_setter_abi()
        if self.abi not in (3,4,5,6):raise ValueError('Native Metal dispatch layout requires ABI 3 to 6')
        self.resources=(Resource*65536)()
        self.operations=(Operation*(max(map(int,symbols))+1))()
        self.state=State()
        self.state.read=c.cast(uclib.uc_reg_read,c.c_void_p).value
        self.state.write=c.cast(uclib.uc_reg_write,c.c_void_p).value
        self.state.read_batch=c.cast(uclib.uc_reg_read_batch,c.c_void_p).value
        self.state.write_batch=c.cast(uclib.uc_reg_write_batch,c.c_void_p).value
        self.state.read_memory=c.cast(uclib.uc_mem_read,c.c_void_p).value
        self.state.sp=r.UC_ARM64_REG_SP
        self.state.x[:]=[getattr(r,f'UC_ARM64_REG_X{i}') for i in range(17)]
        self.state.q[:]=[getattr(r,f'UC_ARM64_REG_Q{i}') for i in range(6)]
        self.state.pc,self.state.nzcv=r.UC_ARM64_REG_PC,r.UC_ARM64_REG_NZCV
        self.state.resources,self.state.operations=self.resources,self.operations
        self.state.resource_count,self.state.operation_count=len(self.resources),len(self.operations)
        if self.abi>=5 and os.environ.get('LUMENWING_METAL_SPARSE_STAGE')=='1' and remote_queue is not None and getattr(remote_queue,'stage_buffer',None) is not None:
            self.state.stage_buffer=c.cast(remote_queue.stage_buffer,c.c_void_p).value
        # ABI 6 + LUMENWING_METAL_MIRROR_DIRTY=1 + an emulator exporting it (wsl/dynarmic_unicorn): copy only changed mirror pages.
        self.dirty_mirrors=None
        if self.abi>=6 and os.environ.get('LUMENWING_METAL_MIRROR_DIRTY')=='1' and getattr(uclib,'uc_macrun_mirror_sync',None) is not None:
            self.state.mirror_sync=c.cast(uclib.uc_macrun_mirror_sync,c.c_void_p).value
            self.dirty_mirrors=uclib
            uclib.uc_macrun_watch_mirror.argtypes=[c.c_void_p,c.c_uint64,c.c_size_t,c.c_void_p]
            uclib.uc_macrun_unwatch_mirror.argtypes=[c.c_void_p,c.c_void_p]
        names=('scissor','viewport','stencil_reference_values','blend_color','cull_mode',
               'front_facing_winding','depth_stencil','vertex_sampler','fragment_sampler',
               'vertex_buffer','fragment_buffer')
        by_name={'_xm2v_render_encoder_set_'+name:i+1 for i,name in enumerate(names)}
        by_name.update(_xm2v_render_encoder_draw_primitives=12,_xm2v_render_encoder_draw_indexed_primitives=13)
        by_name['_xm2v_render_encoder_set_pipeline']=14
        if remote_queue is not None:
            by_name.update(_xm2v_render_encoder_set_vertex_texture=15,
                           _xm2v_render_encoder_set_fragment_texture=16)
        selected=os.environ.get('LUMENWING_METAL_NATIVE_OPERATIONS')
        if selected is not None:
            wanted=set(selected.split(',')) if selected else set()
            unknown=wanted-by_name.keys()
            if unknown:raise ValueError('Unknown native Metal operations: '+', '.join(sorted(unknown)))
            by_name={name:operation for name,operation in by_name.items() if name in wanted}
        self.functions=[]
        for index,name in symbols.items():
            operation=by_name.get(name)
            if remote_queue is not None and name not in remote_queue.names:continue
            if operation:
                function=remote_queue.function(name[1:]) if remote_queue is not None else getattr(native,name[1:])
                self.functions.append(function)
                self.operations[int(index)]=Operation(c.cast(function,c.c_void_p).value,operation)
        self.machine=machine
        self.remote_queue=remote_queue
        self.remote_backend=native if remote_queue is not None else None

    def attach(self):
        installed=getattr(self.machine,'native_pac_interrupt',None)
        if installed is None or installed[1].macrun_interrupt_abi()!=3:
            raise ValueError('Native Metal setters require native interrupt ABI 3')
        installed[0].service=c.cast(self.library.macrun_metal_setter_interrupt,c.c_void_p).value
        installed[0].service_state=c.addressof(self.state)

    def set(self,token,handle,kind):
        if not 0<=token<len(self.resources):raise ValueError('Native Metal resource token exceeds bound')
        if kind==6 and self.remote_backend is not None and handle in self.remote_backend.dependencies:
            kind=0 # Linear textures retain the guarded CPU-mirror upload path.
        self.resources[token]=Resource(handle,kind)

    def remove(self,token):
        if 0<=token<len(self.resources):self.resources[token]=Resource()

    def watch_mirror(self,guest,length,host):
        if self.dirty_mirrors is not None and self.dirty_mirrors.uc_macrun_watch_mirror(self.machine._uch,guest,length,host):
            raise ValueError('Mirror dirty tracking refused the guest mapping')
    def unwatch_mirror(self,host):
        if self.dirty_mirrors is not None:self.dirty_mirrors.uc_macrun_unwatch_mirror(self.machine._uch,host)
    def mirror(self,token,source,destination,length):
        if not 0<=token<len(self.resources):raise ValueError('Native Metal resource token exceeds bound')
        resource=self.resources[token]
        if resource.kind!=4:raise ValueError('Native mirror requires a buffer')
        resource.mirror,resource.contents,resource.length=source,destination,length

    def disable_buffer(self,token):
        if 0<=token<len(self.resources):self.resources[token].kind=0

    def close(self):
        installed=getattr(self.machine,'native_pac_interrupt',None)
        if installed is not None:
            installed[0].service=None
            installed[0].service_state=None


class Resources(dict):
    def __init__(self):super().__init__();self.dispatch=None;self.kinds={}
    def __setitem__(self,token,value):
        super().__setitem__(token,value)
        if self.dispatch:self.dispatch.set(token,value[0],self.kinds.get(id(value[1]),0))
    def pop(self,token,*default):
        value=super().pop(token,*default)
        if self.dispatch:self.dispatch.remove(token)
        return value
