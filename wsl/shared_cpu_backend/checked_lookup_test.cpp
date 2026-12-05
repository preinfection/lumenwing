#include "shared_cpu.hpp"
#include <chrono>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>
using namespace macrun::shared;
using Page=std::array<std::byte,page_size>;
static constexpr std::uint64_t code=0x4000;
static void check(bool result,const char* why){if(!result)throw std::runtime_error(why);}
static Page words(std::initializer_list<std::uint32_t> source){Page p{};unsigned i=0;for(auto value:source){std::memcpy(p.data()+i,&value,4);i+=4;}return p;}
static Page datum(std::uint64_t value){Page p{};std::memcpy(p.data(),&value,8);return p;}
static RunResult load(Runtime& r,ContextId id,std::uint64_t address){CpuState s{};s.pc=code;s.x[1]=address;r.set_state(id,s);return r.run(id,100);}
static void expect(Runtime& r,ContextId id,std::uint64_t address,std::uint64_t value){auto result=load(r,id,address);check(result.reason==StopReason::supervisor_call && result.state.x[0]==value,"Wrong real LDR result");}
static void guards(){
 Runtime r;auto a=r.create_context(),b=r.create_context();auto program=words({0xf9400020,0xd4000001});
 r.map_code(a,code,program);r.map_code(b,code,program);
 r.map_data(a,0x10000,datum(11));r.map_data(a,0x50000,datum(22));r.map_data(b,0x10000,datum(99));
 // These addresses collide in the direct-mapped cache. Contexts also have
 // the same virtual address with genuinely different private contents.
 for(unsigned i=0;i<100;++i){expect(r,a,0x10000,11);expect(r,a,0x50000,22);expect(r,b,0x10000,99);}
 r.protect_memory(a,0x10000,page_size,0);auto fault=load(r,a,0x10000);check(fault.reason==StopReason::memory_fault && fault.detail==1 && fault.state.pc==code,"Cached page bypassed read permission");
 r.protect_memory(a,0x10000,page_size,3);expect(r,a,0x10000,11);
 r.unmap(a,0x10000,page_size);fault=load(r,a,0x10000);check(fault.reason==StopReason::memory_fault && fault.detail==0,"Erased mapping remained accessible");
 r.map_data(a,0x10000,datum(33));expect(r,a,0x10000,33);
 fault=load(r,a,0x90000);check(fault.reason==StopReason::memory_fault,"Missing-page control did not fault");r.map_data(a,0x90000,datum(44));expect(r,a,0x90000,44);
 // Backing replacement changes the Mapping's bytes without replacing its
 // std::map node. The cache must reread the actual current backing.
 auto replacement=datum(55);r.write_memory(a,0x10000,replacement);expect(r,a,0x10000,55);
 r.destroy_context(a);expect(r,b,0x10000,99);
 std::cout<<"cache collisions, private contexts, live permissions, erase/remap, demand mapping and backing writes passed\n";
}
static void benchmark(){
 Runtime r;auto a=r.create_context();r.map_code(a,code,words({0xf9400020,0x91000400,0xf9000020,0xf1000442,0x54000001U|(((-4)&0x7ffffU)<<5),0xd4000001}));
 std::vector<std::byte> heap(4096*page_size);r.map_data(a,0x10000,heap);constexpr std::uint64_t iterations=1000000;
 CpuState s{};s.pc=code;s.x[1]=0x217000;s.x[2]=iterations;r.set_state(a,s);
 auto started=std::chrono::steady_clock::now();auto result=r.run(a,iterations*8);double seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-started).count();
 check(result.reason==StopReason::supervisor_call && result.state.x[0]==iterations && result.state.x[2]==0,"Measured loop produced wrong architectural result");
 std::cout<<"{\"seconds\":"<<seconds<<",\"iterations\":"<<iterations<<",\"mapped_data_pages\":4096,\"actual_result\":"<<result.state.x[0]<<"}\n";
}
int main(int argc,char**){try{if(argc>1)benchmark();else guards();return 0;}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
