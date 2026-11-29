/* Optional ABI intrinsic for a verified platform memmove entry on RAM only. */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
typedef int (*reg_fn)(void*,int,void*);
typedef int (*mem_fn)(void*,uint64_t,void*,size_t);
typedef struct { uint64_t begin,end; uint32_t permissions; } region;
typedef int (*regions_fn)(void*,region**,uint32_t*);
typedef int (*free_fn)(void*);
typedef int (*range_fn)(void*,uint64_t,uint64_t,uint32_t,int);
typedef struct {
    reg_fn read,write;
    mem_fn read_memory,write_memory;
    regions_fn regions;
    free_fn release;
    int x0,x1,x2,lr,pc;
    uint64_t calls,bytes,fallbacks;
    void *scratch;
    size_t capacity;
    uint64_t minimum_bytes;
    range_fn data_range;
    uint64_t range_calls;
} state;
static int covered(region *regions,uint32_t count,uint64_t address,uint64_t size,uint32_t permissions,int data_only) {
    if(size>UINT64_MAX-address)return 0;
    uint64_t end=address+size;
    while(address<end) {
        uint64_t next=address;
        for(uint32_t i=0;i<count;i++) {
            region r=regions[i];
            if(r.begin<=address && address<=r.end && (r.permissions&permissions)==permissions
               && (!data_only || !(r.permissions&4))) {
                next=r.end==UINT64_MAX?end:r.end+1;
                break;
            }
        }
        if(next<=address)return 0;
        address=next;
    }
    return 1;
}
int macrun_memmove_abi(void) { return 3; }
void macrun_memmove_release(state *s) { free(s->scratch);s->scratch=NULL;s->capacity=0; }
void macrun_memmove(void *engine,uint64_t address,uint32_t size,state *s) {
    (void)address;(void)size;
    uint64_t dst=0,src=0,length=0,lr=0;
    if(s->read(engine,s->x2,&length))goto fallback;
    if(length>32*1024*1024 || length<s->minimum_bytes)goto fallback;
    if(s->read(engine,s->x0,&dst) || s->read(engine,s->x1,&src)
       || s->read(engine,s->lr,&lr))goto fallback;
    if(length) {
        int valid;
        if(s->data_range) {
            s->range_calls++;
            valid=s->data_range(engine,src,length,1,0) && s->data_range(engine,dst,length,2,1);
        } else {
            region *regions=NULL;uint32_t count=0;
            if(s->regions(engine,&regions,&count))goto fallback;
            valid=covered(regions,count,src,length,1,0) && covered(regions,count,dst,length,2,1);
            s->release(regions);
        }
        if(!valid)goto fallback;
        if(s->capacity<length) {
            void *scratch=realloc(s->scratch,(size_t)length);
            if(!scratch)goto fallback;
            s->scratch=scratch;s->capacity=(size_t)length;
        }
        if(s->read_memory(engine,src,s->scratch,(size_t)length))goto fallback;
        if(s->write_memory(engine,dst,s->scratch,(size_t)length))goto fallback;
    }
    if(s->write(engine,s->pc,&lr))goto fallback;
    s->calls++;s->bytes+=length;return;
fallback:
    s->fallbacks++;
}
