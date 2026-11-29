/* Single-session, bounded queue for fixed-signature drawing state operations.
 * No Python callback, resource construction, guest memory access or GPU work.
 * A full queue declines BEFORE mutation so the guarded Python path can drain it.
 */
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdbool.h>

enum { CAPACITY=8192, PAYLOAD_CAPACITY=16*1024*1024, BUFFER_CAPACITY=65536 };
typedef struct { uint64_t operation, arguments[9]; } command;
typedef struct { uint64_t identity; unsigned char *bytes,*shadow; size_t length; } buffer_mapping;
static command commands[CAPACITY];
static unsigned char payload[PAYLOAD_CAPACITY];
static buffer_mapping buffers[BUFFER_CAPACITY];
static size_t count,payload_count,buffer_high;
static bool owned;
struct staged_source { uint64_t identity; const unsigned char *bytes; unsigned char *destination; size_t length; };
static staged_source staged;
static uint32_t upload_pages[16384],local_pages[16384];
static uint64_t stage_counts[5];
extern "C" {
int macrun_remote_queue_abi(void) { return 2; }
int macrun_remote_queue_acquire(void) {
    if (owned) return 0;
    owned=true; count=0;payload_count=0;buffer_high=0;
    staged={};memset(stage_counts,0,sizeof(stage_counts));
    memset(buffers,0,sizeof(buffers));return 1;
}
void macrun_remote_queue_release(void) { count=0;payload_count=0;buffer_high=0;owned=false; }
size_t macrun_remote_queue_count(void) { return count; }
const command *macrun_remote_queue_data(void) { return commands; }
const unsigned char *macrun_remote_queue_payload(void) { return payload; }
size_t macrun_remote_queue_payload_size(void) { return payload_count; }
void macrun_remote_queue_clear(void) { count=0;payload_count=0;staged={}; }
void macrun_remote_queue_stage_counts(uint64_t *out) { if(out)memcpy(out,stage_counts,sizeof(stage_counts)); }
int macrun_remote_queue_stage_buffer(uint64_t identity,const void *source,void *destination,size_t length) {
    if(!owned||staged.identity||!identity||!source||!destination||!length||length>64*1024*1024){stage_counts[4]++;return 0;}
    for(size_t i=0;i<buffer_high;i++)if(buffers[i].identity==identity){
        if(buffers[i].bytes!=destination||buffers[i].length!=length){stage_counts[4]++;return 0;}
        staged={identity,static_cast<const unsigned char *>(source),static_cast<unsigned char *>(destination),length};return 1;
    }
    stage_counts[4]++;return 0;
}
int macrun_remote_queue_buffer(uint64_t identity,void *bytes,void *shadow,size_t length) {
    if (!owned || !identity || !bytes || !shadow || !length || length>64*1024*1024) return 0;
    size_t free_slot=BUFFER_CAPACITY;
    for(size_t i=0;i<buffer_high;i++) {
        if(buffers[i].identity==identity) { free_slot=i;break; }
        if(!buffers[i].identity && free_slot==BUFFER_CAPACITY)free_slot=i;
    }
    if(free_slot==BUFFER_CAPACITY) {
        if(buffer_high==BUFFER_CAPACITY)return 0;
        free_slot=buffer_high++;
    }
    buffers[free_slot]={identity,static_cast<unsigned char *>(bytes),static_cast<unsigned char *>(shadow),length};
    return 1;
}
void macrun_remote_queue_forget_buffer(uint64_t identity) {
    if(staged.identity==identity)staged={};
    for(size_t i=0;i<buffer_high;i++)if(buffers[i].identity==identity)buffers[i]={};
}
static bool push(uint64_t operation, const uint64_t *arguments, size_t length) {
    if (!owned || count==CAPACITY || length>9) return false;
    command *item=&commands[count++];
    memset(item,0,sizeof(*item));item->operation=operation;
    memcpy(item->arguments,arguments,length*sizeof(*arguments));
    return true;
}
static bool push_buffer(uint64_t operation,const uint64_t *arguments,size_t length,uint64_t identity) {
    // The borrowed source lives only through this one binding, including every
    // refusal path. Queue-capacity refusal leaves mirrors and shadows intact.
    const staged_source source=staged;staged={};
    if(!owned || count==CAPACITY || length>9)return false;
    buffer_mapping *mapping=nullptr;
    for(size_t i=0;i<buffer_high;i++)if(buffers[i].identity==identity) { mapping=&buffers[i];break; }
    if(source.identity&&(!mapping||source.identity!=identity||source.destination!=mapping->bytes||source.length!=mapping->length))return false;
    if(!mapping)return push(operation,arguments,length); // No CPU contents have been exposed.
    const unsigned char *current=source.identity?source.bytes:mapping->bytes;
    size_t pages=0,bytes=0,locals=0;
    for(size_t off=0;off<mapping->length;off+=4096) {
        size_t size=mapping->length-off;if(size>4096)size=4096;
        if(memcmp(current+off,mapping->shadow+off,size)) { upload_pages[pages++]=uint32_t(off);bytes+=size; }
        if(source.identity&&memcmp(current+off,mapping->bytes+off,size))local_pages[locals++]=uint32_t(off);
    }
    // Reserve every upload and the setter BEFORE modifying either queue or shadow.
    if(pages+1>CAPACITY-count || bytes>PAYLOAD_CAPACITY-payload_count)return false;
    size_t local_bytes=0;
    for(size_t index=0;index<locals;index++){
        size_t off=local_pages[index],size=mapping->length-off;if(size>4096)size=4096;
        memcpy(mapping->bytes+off,current+off,size);local_bytes+=size;
    }
    for(size_t index=0;index<pages;index++) {
        size_t off=upload_pages[index];
        size_t size=mapping->length-off;if(size>4096)size=4096;
        uint64_t upload[]={identity,off,size,payload_count,mapping->length};
        push(17,upload,5);
        memcpy(payload+payload_count,current+off,size);
        memcpy(mapping->shadow+off,payload+payload_count,size);payload_count+=size;
    }
    if(source.identity){stage_counts[0]++;stage_counts[1]+=mapping->length;stage_counts[2]+=local_bytes;stage_counts[3]+=bytes;}
    return push(operation,arguments,length);
}
static uint64_t handle(void *value) { return (uint64_t)(uintptr_t)value; }
static uint64_t f64(double value) { uint64_t bits;memcpy(&bits,&value,8);return bits; }
static uint64_t f32(float value) { uint32_t bits;memcpy(&bits,&value,4);return bits; }
bool xm2v_render_encoder_set_scissor(void *e,uint64_t x,uint64_t y,uint64_t w,uint64_t h) {
    uint64_t a[]={handle(e),x,y,w,h};return push(1,a,5);
}
bool xm2v_render_encoder_set_viewport(void *e,double x,double y,double w,double h,double n,double f) {
    uint64_t a[]={handle(e),f64(x),f64(y),f64(w),f64(h),f64(n),f64(f)};return push(2,a,7);
}
bool xm2v_render_encoder_set_stencil_reference_values(void *e,uint32_t a,uint32_t b) {
    uint64_t v[]={handle(e),a,b};return push(3,v,3);
}
bool xm2v_render_encoder_set_blend_color(void *e,float r,float g,float b,float a) {
    uint64_t v[]={handle(e),f32(r),f32(g),f32(b),f32(a)};return push(4,v,5);
}
bool xm2v_render_encoder_set_cull_mode(void *e,uint64_t mode) {
    uint64_t v[]={handle(e),mode};return push(5,v,2);
}
bool xm2v_render_encoder_set_front_facing_winding(void *e,uint64_t mode) {
    uint64_t v[]={handle(e),mode};return push(6,v,2);
}
bool xm2v_render_encoder_set_depth_stencil(void *e,void *state) {
    uint64_t v[]={handle(e),handle(state)};return push(7,v,2);
}
bool xm2v_render_encoder_set_vertex_sampler(void *e,void *sampler,uint32_t index) {
    uint64_t v[]={handle(e),handle(sampler),index};return push(8,v,3);
}
bool xm2v_render_encoder_set_fragment_sampler(void *e,void *sampler,uint32_t index) {
    uint64_t v[]={handle(e),handle(sampler),index};return push(9,v,3);
}
bool xm2v_render_encoder_set_vertex_buffer(void *e,void *buffer,uint64_t offset,uint32_t index) {
    uint64_t v[]={handle(e),handle(buffer),offset,index};return push_buffer(10,v,4,handle(buffer));
}
bool xm2v_render_encoder_set_fragment_buffer(void *e,void *buffer,uint64_t offset,uint32_t index) {
    uint64_t v[]={handle(e),handle(buffer),offset,index};return push_buffer(11,v,4,handle(buffer));
}
bool xm2v_render_encoder_draw_primitives(void *e,uint64_t kind,uint64_t first,uint64_t count_,uint64_t instances,uint64_t base) {
    uint64_t v[]={handle(e),kind,first,count_,instances,base};return push(12,v,6);
}
bool xm2v_render_encoder_draw_indexed_primitives(void *e,uint64_t kind,uint64_t count_,uint64_t type,void *buffer,uint64_t offset,uint64_t instances,int64_t vertex,uint64_t base) {
    uint64_t v[]={handle(e),kind,count_,type,handle(buffer),offset,instances,static_cast<uint64_t>(vertex),base};
    return push_buffer(13,v,9,handle(buffer));
}
bool xm2v_render_encoder_set_pipeline(void *e,void *pipeline) {
    uint64_t v[]={handle(e),handle(pipeline)};return push(14,v,2);
}
bool xm2v_render_encoder_set_vertex_texture(void *e,void *texture,uint32_t index) {
    uint64_t v[]={handle(e),handle(texture),index};return push(15,v,3);
}
bool xm2v_render_encoder_set_fragment_texture(void *e,void *texture,uint32_t index) {
    uint64_t v[]={handle(e),handle(texture),index};return push(16,v,3);
}
} // extern "C"
