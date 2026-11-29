// Native cache for resolved bridge TLV lookups. Cold allocation stays in Python.
#include <cstdint>
#include <cstddef>
#include <new>
#include <unordered_map>
using Read=int(*)(void*,int,void*);
using Write=int(*)(void*,int,const void*);
using Fallback=void(*)(void*,uint64_t,uint32_t,void*);
struct Cache {
    std::unordered_map<uint64_t,std::unordered_map<uint64_t,uint64_t>> descriptors;
    size_t count=0;
};
struct State {
    Read read;
    Write write;
    Fallback fallback;
    int x0,tsd,lr,pc;
    uint64_t hits,misses,updates,clears,error;
    Cache *cache;
};
extern "C" {
int macrun_tlv_abi(){return 1;}
int macrun_tlv_init(State *s){
    if(!s||s->cache)return 0;
    s->cache=new(std::nothrow) Cache;
    return s->cache!=nullptr;
}
void macrun_tlv_release(State *s){
    delete s->cache;
    s->cache=nullptr;
}
int macrun_tlv_remember(State *s,uint64_t descriptor,uint64_t tsd,uint64_t target){
    if(!s||!s->cache)return 0;
    try {
        auto &entries=s->cache->descriptors;
        auto found=entries.find(descriptor);
        bool existing=found!=entries.end()&&found->second.find(tsd&~uint64_t(7))!=found->second.end();
        if(!existing&&s->cache->count>=65536){
            entries.clear();s->cache->count=0;s->clears++;
        }
        auto &threads=entries[descriptor];
        if(threads.find(tsd&~uint64_t(7))==threads.end())s->cache->count++;
        threads[tsd&~uint64_t(7)]=target;s->updates++;
        return 1;
    } catch(const std::bad_alloc&) {return 0;}
}
void macrun_tlv_invalidate(State *s,uint64_t descriptor){
    auto found=s->cache->descriptors.find(descriptor);
    if(found==s->cache->descriptors.end())return;
    s->cache->count-=found->second.size();s->cache->descriptors.erase(found);
}
void macrun_tlv_hook(void *engine,uint64_t address,uint32_t size,void *opaque){
    auto *s=static_cast<State*>(opaque);uint64_t descriptor=0,tsd=0,lr=0;
    if(s->read(engine,s->x0,&descriptor)||s->read(engine,s->tsd,&tsd)||s->read(engine,s->lr,&lr)){
        s->error=1;s->fallback(engine,address,size,nullptr);return;
    }
    auto found=s->cache->descriptors.find(descriptor);
    if(found!=s->cache->descriptors.end()){
        auto thread=found->second.find(tsd&~uint64_t(7));
        if(thread!=found->second.end()){
            uint64_t target=thread->second;
            if(s->write(engine,s->x0,&target)){
                s->error=2;s->fallback(engine,address,size,nullptr);return;
            }
            if(s->write(engine,s->pc,&lr)){
                s->write(engine,s->x0,&descriptor);
                s->error=3;s->fallback(engine,address,size,nullptr);return;
            }
            s->hits++;return;
        }
    }
    s->misses++;s->fallback(engine,address,size,nullptr);
}
}
