/* Fixed-signature Metal encoder calls. Indexed draws read the guest stack;
 * buffer bindings copy the same validated CPU mirrors as the Python path.
 * No submission, texture upload or resource ownership changes occur here. */
#include <stdint.h>
#include <stddef.h>

typedef int (*reg_fn)(void *, int, void *);
typedef int (*mem_fn)(void *, uint64_t, void *, size_t);
typedef int (*batch_fn)(void *, int *, void **, int);
typedef struct {
    void *handle; uint32_t kind;
    const void *mirror; void *contents; uint64_t length;
} resource;
typedef struct { void *function; uint32_t operation; } operation;
typedef struct {
    reg_fn read, write;
    int x[17], pc, nzcv, q[6];
    resource *resources;
    operation *operations;
    uint32_t resource_count, operation_count;
    uint64_t calls;
    int error;
    mem_fn read_memory;
    int sp;
    batch_fn read_batch, write_batch;
    int (*stage_buffer)(uint64_t,const void *,void *,size_t);
    /* ABI 6: copy only a mirror's changed pages (the Dynarmic-backed libunicorn's uc_macrun_mirror_sync). */
    int (*mirror_sync)(void *,const void *,void *,size_t);
} metal_state;
enum { ENCODER=1, DEPTH=2, SAMPLER=3, BUFFER=4, PIPELINE=5, TEXTURE=6 };
enum { SCISSOR=1, VIEWPORT, STENCIL, BLEND, CULL, WINDING, DEPTH_STATE, VERTEX_SAMPLER, FRAGMENT_SAMPLER,
       VERTEX_BUFFER, FRAGMENT_BUFFER, DRAW_PRIMITIVES, DRAW_INDEXED, SET_PIPELINE,
       VERTEX_TEXTURE, FRAGMENT_TEXTURE };
int macrun_metal_setter_abi(void) { return 6; }

int macrun_metal_setter_interrupt(void *engine, void *opaque) {
    metal_state *s=opaque;
    uint64_t trap=0,index=0,a[5]={0},flags=0;
    if(s->error || s->read(engine,s->x[16],&trap) || trap!=32752) return 0;
    if(s->read(engine,s->x[15],&index) || index>=s->operation_count) return 0;
    operation op=s->operations[index];
    if(!op.function || !op.operation) return 0;
    if(s->read(engine,s->x[0],a) || a[0]>=s->resource_count) return 0;
    resource encoder=s->resources[a[0]];
    if(!encoder.handle || encoder.kind!=ENCODER) return 0;
    /* Read before invoking, so a register error never repeats a setter. */
    int argument_ids[5]={s->x[1],s->x[2],s->x[3],s->x[4],s->nzcv};
    void *arguments[5]={a+1,a+2,a+3,a+4,&flags};
    if(s->read_batch(engine,argument_ids,arguments,5))return 0;
    int ok=0;
    switch(op.operation) {
    case SET_PIPELINE: {
        if(a[1]>=s->resource_count)return 0;
        resource pipeline=s->resources[a[1]];
        if(!pipeline.handle || pipeline.kind!=PIPELINE)return 0;
        ok=((_Bool(*)(void*,void*))op.function)(encoder.handle,pipeline.handle);
        break;
    }
    case SCISSOR:
        ok=((_Bool(*)(void*,uint64_t,uint64_t,uint64_t,uint64_t))op.function)(encoder.handle,a[1],a[2],a[3],a[4]);break;
    case VIEWPORT: {
        double d[6]; uint64_t bits[6][2]={{0}};
        void *values[6]={bits[0],bits[1],bits[2],bits[3],bits[4],bits[5]};
        if(s->read_batch(engine,s->q,values,6))return 0;
        /* Six independent SIMD arguments, all 128-bit reads. */
        for(unsigned i=0;i<6;i++) {
            __builtin_memcpy(d+i,bits[i],8);
        }
        ok=((_Bool(*)(void*,double,double,double,double,double,double))op.function)(encoder.handle,d[0],d[1],d[2],d[3],d[4],d[5]);break;
    }
    case STENCIL:
        ok=((_Bool(*)(void*,uint32_t,uint32_t))op.function)(encoder.handle,(uint32_t)a[1],(uint32_t)a[2]);break;
    case BLEND: {
        float f[4]; uint64_t bits[4][2]={{0}};
        void *values[4]={bits[0],bits[1],bits[2],bits[3]};
        if(s->read_batch(engine,s->q,values,4))return 0;
        for(unsigned i=0;i<4;i++) {
            __builtin_memcpy(f+i,bits[i],4);
        }
        ok=((_Bool(*)(void*,float,float,float,float))op.function)(encoder.handle,f[0],f[1],f[2],f[3]);break;
    }
    case CULL: case WINDING:
        ok=((_Bool(*)(void*,uint64_t))op.function)(encoder.handle,a[1]);break;
    case DEPTH_STATE: case VERTEX_SAMPLER: case FRAGMENT_SAMPLER:
    case VERTEX_TEXTURE: case FRAGMENT_TEXTURE: {
        void *value=NULL;
        if(a[1]) {
            if(a[1]>=s->resource_count) return 0;
            resource r=s->resources[a[1]];
            uint32_t expected=op.operation==DEPTH_STATE?DEPTH:
                (op.operation==VERTEX_TEXTURE || op.operation==FRAGMENT_TEXTURE)?TEXTURE:SAMPLER;
            if(!r.handle || r.kind!=expected) return 0;
            value=r.handle;
        }
        if(op.operation==DEPTH_STATE) ok=((_Bool(*)(void*,void*))op.function)(encoder.handle,value);
        else ok=((_Bool(*)(void*,void*,uint32_t))op.function)(encoder.handle,value,(uint32_t)a[2]);
        break;
    }
    case VERTEX_BUFFER: case FRAGMENT_BUFFER: {
        void *value=NULL;
        if(a[1]) {
            if(a[1]>=s->resource_count)return 0;
            resource r=s->resources[a[1]];
            if(!r.handle || r.kind!=BUFFER)return 0;
            if(r.mirror) {
                if(!r.contents || !r.length || r.length>64*1024*1024)return 0;
                if(s->mirror_sync){if(!s->mirror_sync(engine,r.mirror,r.contents,(size_t)r.length))return 0;}
                else if(s->stage_buffer){if(!s->stage_buffer((uint64_t)(uintptr_t)r.handle,r.mirror,r.contents,(size_t)r.length))return 0;}
                else __builtin_memcpy(r.contents,r.mirror,(size_t)r.length);
            }
            value=r.handle;
        }
        ok=((_Bool(*)(void*,void*,uint64_t,uint32_t))op.function)(encoder.handle,value,a[2],(uint32_t)a[3]);
        break;
    }
    case DRAW_PRIMITIVES: {
        uint64_t last=0;
        if(s->read(engine,s->x[5],&last))return 0;
        ok=((_Bool(*)(void*,uint64_t,uint64_t,uint64_t,uint64_t,uint64_t))op.function)(encoder.handle,a[1],a[2],a[3],a[4],last);
        break;
    }
    case DRAW_INDEXED: {
        uint64_t offset=0,instances=0,base_vertex=0,sp=0,base_instance=0;
        if(a[4]>=s->resource_count)return 0;
        resource buffer=s->resources[a[4]];
        if(!buffer.handle || buffer.kind!=BUFFER)return 0;
        int ids[4]={s->x[5],s->x[6],s->x[7],s->sp};
        void *values[4]={&offset,&instances,&base_vertex,&sp};
        if(s->read_batch(engine,ids,values,4) || !s->read_memory
           || s->read_memory(engine,sp,&base_instance,8))return 0;
        if(buffer.mirror) {
            if(!buffer.contents || !buffer.length || buffer.length>64*1024*1024)return 0;
            if(s->mirror_sync){if(!s->mirror_sync(engine,buffer.mirror,buffer.contents,(size_t)buffer.length))return 0;}
            else if(s->stage_buffer){if(!s->stage_buffer((uint64_t)(uintptr_t)buffer.handle,buffer.mirror,buffer.contents,(size_t)buffer.length))return 0;}
            else __builtin_memcpy(buffer.contents,buffer.mirror,(size_t)buffer.length);
        }
        ok=((_Bool(*)(void*,uint64_t,uint64_t,uint64_t,void*,uint64_t,uint64_t,int64_t,uint64_t))op.function)(
            encoder.handle,a[1],a[2],a[3],buffer.handle,offset,instances,(int64_t)base_vertex,base_instance);
        break;
    }
    default:return 0;
    }
    if(!ok)return 0; /* The normal guarded Python path reports the bridge error. */
    uint64_t result=1;
    flags&=~(1ULL<<29);
    int result_ids[2]={s->x[0],s->nzcv};
    void *results[2]={&result,&flags};
    if((s->error=s->write_batch(engine,result_ids,results,2)))return 0;
    /* SVC interrupt PC already names the next instruction. */
    s->calls++;
    return 1;
}
