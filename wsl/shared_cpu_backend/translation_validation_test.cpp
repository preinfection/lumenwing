#include "shared_cpu.hpp"
#include <chrono>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <unistd.h>
using namespace macrun::shared;
using Page=std::array<std::byte,page_size>;
static constexpr std::uint64_t address=0x4000;
static void check(bool value,const char* why){if(!value)throw std::runtime_error(why);}
static Page program(unsigned value){Page p{};std::uint32_t words[]={0xd2800000U|(value<<5),0xd4000001U};std::memcpy(p.data(),words,sizeof(words));return p;}
static RunResult run(Runtime& r,ContextId id,std::uint64_t pc=address){auto s=r.get_state(id);s.pc=pc;r.set_state(id,s);return r.run(id,100);}
static void value(Runtime& r,ContextId id,unsigned expected){auto result=run(r,id);check(result.reason==StopReason::supervisor_call && result.state.x[0]==expected,"Stale or incorrect actual instruction stream");}
static void guards(){
 Runtime r;auto a=r.create_context();r.map_code(a,address,program(42));
 value(r,a,42);value(r,a,42);r.replace_code_page(a,address,program(77));value(r,a,77);
 CodeHookRange hook{address,address};r.set_code_hooks(a,{&hook,1});check(run(r,a).reason==StopReason::code_hook,"Same-context hook policy stayed stale");
 r.set_code_hooks(a,{});value(r,a,77);
 r.protect_memory(a,address,page_size,1);check(run(r,a).reason==StopReason::memory_fault,"Removed execute permission was ignored");
 r.protect_memory(a,address,page_size,5);value(r,a,77);
 r.unmap(a,address,page_size);check(run(r,a).reason==StopReason::memory_fault,"Unmapped code executed");
 r.map_code(a,address,program(99));value(r,a,99);
 r.set_code_domain(a,1);value(r,a,99);r.replace_code_page(a,address,program(11));value(r,a,11);
 r.set_code_domain(a,0);value(r,a,11);
 auto b=r.create_context();r.map_code(b,address,program(23));value(r,b,23);value(r,a,11);value(r,b,23);
 // Mutate A's actual executable shared alias from B without executing B.
 int fd=int(syscall(SYS_memfd_create,"translation-validation-alias",MFD_CLOEXEC|MFD_ALLOW_SEALING));check(fd>=0,"memfd failed");
 check(ftruncate(fd,page_size)==0,"ftruncate failed");auto p=program(7);check(pwrite(fd,p.data(),p.size(),0)==ssize_t(p.size()),"pwrite failed");
 check(fcntl(fd,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK)==0,"seals failed");
 auto c=r.create_context(),d=r.create_context();r.map_shared_memory(c,address,fd,0,page_size,5);r.map_shared_memory(d,0x10000,fd,0,page_size,3);close(fd);
 value(r,c,7);value(r,c,7);auto changed=program(8);r.write_memory(d,0x10000,changed);value(r,c,8);
 // Both cached banks must be invalidated by one aliased host write.
 r.set_code_domain(c,1);value(r,c,8);r.set_code_domain(c,0);value(r,c,8);
 changed=program(9);r.write_memory(d,0x10000,changed);value(r,c,9);r.set_code_domain(c,1);value(r,c,9);
 std::cout<<"same-context mapping, policy, permission, bank and cross-context executable-alias guards passed\n";
}
static void benchmark(){
 Runtime r;auto a=r.create_context();constexpr unsigned pages=1024,entries=20000;std::vector<std::byte> code(pages*page_size);
 for(unsigned i=0;i<pages;++i){auto p=program(i%100+1);std::memcpy(code.data()+i*page_size,p.data(),page_size);}
 r.map_code(a,address,code);Page data{};r.map_data(a,0x1000000,data);
 for(unsigned i=0;i<pages;++i)check(run(r,a,address+i*page_size).state.x[0]==i%100+1,"Warm-up failed");
 auto stats=r.statistics();auto begin=std::chrono::steady_clock::now();std::uint64_t sum=0;
 for(unsigned i=0;i<entries;++i){r.write_data(a,0x1000000,{reinterpret_cast<const std::byte*>(&i),sizeof(i)});auto result=run(r,a,address+(i%pages)*page_size);check(result.reason==StopReason::supervisor_call,"Benchmark lost native SVC");sum+=result.state.x[0];}
 double seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count();auto after=r.statistics();
 check(after.code_reads==stats.code_reads && after.invalidated_pages==stats.invalidated_pages,"Benchmark retranslated or invalidated unchanged code");
 std::cout<<"{\"seconds\":"<<seconds<<",\"entries\":"<<entries<<",\"cached_pages\":"<<pages<<",\"checksum\":"<<sum<<",\"code_reads_during_measurement\":"<<after.code_reads-stats.code_reads<<"}\n";
}
int main(int argc,char**){try{if(argc>1)benchmark();else guards();return 0;}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
