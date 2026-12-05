#include "shared_cpu_c.h"
#include "shared_cpu.hpp"
#include <algorithm>
#include <atomic>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <unordered_map>
#include <vector>
using namespace macrun::shared;
namespace {
std::mutex registry_mutex;
std::unordered_map<uint64_t,std::shared_ptr<Runtime>> registry;
uint64_t next_runtime=1;
thread_local std::string last_error;
template<class F> int checked(F&& f) noexcept {
    try {f();last_error.clear();return 0;}
    catch(const std::exception& e) {last_error=e.what();return -1;}
    catch(...) {last_error="Unknown native backend failure";return -1;}
}
std::shared_ptr<Runtime> lookup(uint64_t id) {
    std::lock_guard lock(registry_mutex);auto it=registry.find(id);
    if(it==registry.end()) throw std::invalid_argument("Unknown or closed runtime");
    return it->second;
}
void pointer(const void* p) {if(!p) throw std::invalid_argument("Null ABI buffer");}
CpuState decode(const mr_cpu_state& s) {
    if(s.reserved) throw std::invalid_argument("Unsupported state extension");
    CpuState out;std::copy_n(s.x,31,out.x.begin());
    for(size_t i=0;i<32;++i) std::copy_n(s.q[i],2,out.q[i].begin());
    out.sp=s.sp;out.pc=s.pc;out.tpidr=s.tpidr;out.tpidrro=s.tpidrro;
    out.pstate=s.pstate;out.fpcr=s.fpcr;out.fpsr=s.fpsr;return out;
}
mr_cpu_state encode(const CpuState& s) {
    mr_cpu_state out{};std::copy(s.x.begin(),s.x.end(),out.x);
    for(size_t i=0;i<32;++i) std::copy(s.q[i].begin(),s.q[i].end(),out.q[i]);
    out.sp=s.sp;out.pc=s.pc;out.tpidr=s.tpidr;out.tpidrro=s.tpidrro;
    out.pstate=s.pstate;out.fpcr=s.fpcr;out.fpsr=s.fpsr;return out;
}
}
extern "C" {
uint32_t mr_cpu_mutable_image_abi(void) {return 1;}
int mr_cpu_mutable_image_scope(uint64_t r,uint64_t c,uint64_t block,uint32_t images) {return checked([&]{lookup(r)->set_mutable_image_scope(c,block,images);});}
uint32_t mr_cpu_selector_abi(void) {return 1;}
uint32_t mr_cpu_abi_version() {return MR_CPU_ABI_VERSION;}
size_t mr_cpu_state_size() {return sizeof(mr_cpu_state);}
size_t mr_cpu_result_size() {return sizeof(mr_cpu_result);}
const char* mr_cpu_last_error() {return last_error.c_str();}
int mr_cpu_open(size_t bytes,uint64_t* output) {return checked([&]{pointer(output);auto runtime=std::make_shared<Runtime>(bytes);std::lock_guard lock(registry_mutex);if(next_runtime==UINT64_MAX) throw std::overflow_error("Runtime IDs exhausted");auto id=next_runtime++;registry.emplace(id,std::move(runtime));*output=id;});}
int mr_cpu_close(uint64_t id) {return checked([&]{std::lock_guard lock(registry_mutex);if(!registry.erase(id)) throw std::invalid_argument("Unknown or closed runtime");});}
int mr_cpu_create(uint64_t r,uint64_t* c) {return checked([&]{pointer(c);*c=lookup(r)->create_context();});}
int mr_cpu_destroy(uint64_t r,uint64_t c) {return checked([&]{lookup(r)->destroy_context(c);});}
int mr_cpu_map(uint64_t r,uint64_t c,uint64_t a,const void* p,size_t n,uint32_t kind) {return checked([&]{pointer(p);if(kind>2) throw std::invalid_argument("Unknown mapping kind");auto runtime=lookup(r);auto bytes=std::span(static_cast<const std::byte*>(p),n);if(kind==0) runtime->map_code(c,a,bytes);else runtime->map_data(c,a,bytes,kind==2);});}
int mr_cpu_map_memory(uint64_t r,uint64_t c,uint64_t a,const void* p,size_t n,uint32_t protection) {return checked([&]{pointer(p);lookup(r)->map_memory(c,a,std::span(static_cast<const std::byte*>(p),n),protection);});}
int mr_cpu_shared_memory(uint64_t r,uint64_t c,uint64_t a,int fd,uint64_t offset,size_t n,uint32_t protection) {return checked([&]{lookup(r)->map_shared_memory(c,a,fd,offset,n,protection);});}
int mr_cpu_shared_file(uint64_t r,uint64_t c,uint64_t a,int fd,uint64_t offset,size_t n,uint32_t protection) {return checked([&]{lookup(r)->map_shared_file(c,a,fd,offset,n,protection);});}
int mr_cpu_private_file(uint64_t r,uint64_t c,uint64_t a,int fd,uint64_t offset,size_t n,uint32_t protection) {return checked([&]{lookup(r)->map_private_file(c,a,fd,offset,n,protection);});}
int mr_cpu_protect(uint64_t r,uint64_t c,uint64_t a,size_t n,uint32_t protection) {return checked([&]{lookup(r)->protect_memory(c,a,n,protection);});}
int mr_cpu_host_write(uint64_t r,uint64_t c,uint64_t a,const void* p,size_t n) {return checked([&]{pointer(p);lookup(r)->write_memory(c,a,std::span(static_cast<const std::byte*>(p),n));});}
int mr_cpu_host_write_fd(uint64_t r,uint64_t c,uint64_t a,int fd,uint64_t offset,size_t n) {return checked([&]{lookup(r)->write_memory_fd(c,a,fd,offset,n);});}
int mr_cpu_notify_write(uint64_t r,uint64_t c,uint64_t a,size_t n) {return checked([&]{lookup(r)->notify_memory_write(c,a,n);});}
int mr_cpu_notify_file(uint64_t r,int fd,uint64_t offset,size_t n) {return checked([&]{lookup(r)->notify_file_write(fd,offset,n);});}
int mr_cpu_notify_backing(uint64_t r,int fd,uint64_t offset,size_t n) {return checked([&]{lookup(r)->notify_backing_write(fd,offset,n);});}
int mr_cpu_regions(uint64_t r,uint64_t c,mr_cpu_memory_region* output,size_t capacity,size_t* needed) {return checked([&]{pointer(needed);auto regions=lookup(r)->memory_regions(c);*needed=regions.size();if(!capacity)return;pointer(output);if(capacity<regions.size())throw std::invalid_argument("Region output capacity too small");for(size_t i=0;i<regions.size();++i)output[i]={regions[i].begin,regions[i].end,regions[i].protection,0};});}
int mr_cpu_unmap(uint64_t r,uint64_t c,uint64_t a,size_t n) {return checked([&]{lookup(r)->unmap(c,a,n);});}
int mr_cpu_map_shared(uint64_t r,uint64_t c,uint64_t a,int fd,uint64_t offset,size_t n,uint32_t writable) {return checked([&]{if(writable>1) throw std::invalid_argument("Invalid writable flag");lookup(r)->map_shared_data(c,a,fd,offset,n,writable);});}
int mr_cpu_read(uint64_t r,uint64_t c,uint64_t a,void* p,size_t n) {return checked([&]{pointer(p);lookup(r)->read_data(c,a,std::span(static_cast<std::byte*>(p),n));});}
int mr_cpu_write(uint64_t r,uint64_t c,uint64_t a,const void* p,size_t n) {return checked([&]{pointer(p);lookup(r)->write_data(c,a,std::span(static_cast<const std::byte*>(p),n));});}
int mr_cpu_get(uint64_t r,uint64_t c,mr_cpu_state* s) {return checked([&]{pointer(s);*s=encode(lookup(r)->get_state(c));});}
int mr_cpu_set(uint64_t r,uint64_t c,const mr_cpu_state* s) {return checked([&]{pointer(s);lookup(r)->set_state(c,decode(*s));});}
int mr_cpu_run(uint64_t r,uint64_t c,uint64_t b,mr_cpu_result* output) {return checked([&]{pointer(output);auto result=lookup(r)->run(c,b);*output={encode(result.state),result.fault_address,static_cast<uint32_t>(result.reason),result.detail,static_cast<uint32_t>(result.fault_access),result.fault_size,result.fault_value};});}
int mr_cpu_step(uint64_t r,uint64_t c,mr_cpu_result* output) {return checked([&]{pointer(output);auto result=lookup(r)->step_instruction(c);*output={encode(result.state),result.fault_address,static_cast<uint32_t>(result.reason),result.detail,static_cast<uint32_t>(result.fault_access),result.fault_size,result.fault_value};});}
int mr_cpu_hooks(uint64_t r,uint64_t c,const mr_cpu_hook_range* ranges,size_t count) {return checked([&]{if(count>4096)throw std::invalid_argument("Code-hook range budget exceeded");if(count)pointer(ranges);std::vector<CodeHookRange> converted;converted.reserve(count);for(size_t i=0;i<count;++i)converted.push_back({ranges[i].begin,ranges[i].end});lookup(r)->set_code_hooks(c,converted);});}
int mr_cpu_clear_exclusive(uint64_t r,uint64_t c) {return checked([&]{lookup(r)->clear_exclusive(c);});}
int mr_cpu_keys_off(uint64_t r,uint64_t c,uint32_t enabled) {return checked([&]{if(enabled>1)throw std::invalid_argument("Invalid keys-off CPU mode");lookup(r)->set_keys_off(c,enabled);});}
int mr_cpu_code_domain(uint64_t r,uint64_t c,uint32_t domain) {return checked([&]{lookup(r)->set_code_domain(c,domain);});}
int mr_cpu_cache_affinity(uint64_t r,uint64_t c,uint32_t enabled) {return checked([&]{if(enabled>1)throw std::invalid_argument("Invalid cache affinity flag");lookup(r)->set_cache_affinity(c,enabled);});}
int mr_cpu_dyld_metadata(uint64_t r,uint64_t c,const uint64_t* words,size_t count) {return checked([&]{
    if(count>32)throw std::invalid_argument("Pure dyld metadata table exceeds 32 entries");if(count)pointer(words);
    std::vector<DyldMetadata> records;records.reserve(count);
    for(size_t i=0;i<count;++i){const auto* a=words+6*i;if(a[3]>UINT32_MAX || a[4]>6 || a[5]>1)throw std::invalid_argument("Invalid dyld metadata record");records.push_back({a[0],a[1],a[2],uint32_t(a[3]),uint32_t(a[4]),bool(a[5])});}
    lookup(r)->set_dyld_metadata(c,records);
});}
int mr_cpu_dyld_metadata_counts(uint64_t r,uint64_t c,uint64_t* output,size_t capacity,size_t* needed) {return checked([&]{
    pointer(needed);auto values=lookup(r)->dyld_metadata_counts(c);*needed=values.size();if(capacity<values.size())throw std::invalid_argument("Metadata count output capacity too small");if(!values.empty()){pointer(output);std::copy(values.begin(),values.end(),output);}
});}
uint32_t mr_cpu_guest_clock_abi(void){return 1;}
int mr_cpu_guest_clock(uint64_t r,int fd){return checked([&]{lookup(r)->attach_guest_clock(fd);});}
int mr_cpu_native_clock(uint64_t r,uint64_t c,uint32_t enabled,uint64_t poll_ns) {return checked([&]{if(enabled>1)throw std::invalid_argument("Invalid native clock flag");lookup(r)->set_native_clock(c,enabled,poll_ns);});}
int mr_cpu_stats(uint64_t r,mr_cpu_statistics* output) {return checked([&]{pointer(output);auto s=lookup(r)->statistics();*output={s.contexts,s.context_switches,s.code_reads,s.invalidated_pages,s.live_code_pages,s.jit_instances};});}
}
