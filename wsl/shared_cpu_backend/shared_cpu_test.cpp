#include "shared_cpu.hpp"
#include <atomic>
#include <chrono>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <fcntl.h>
#include <unistd.h>
using namespace macrun::shared;
namespace {
using Page=std::array<std::byte,page_size>;
constexpr std::uint64_t code_address=0x4000,data_address=0x10000;
void check(bool value,const char* message) {if (!value) throw std::runtime_error(message);}
Page code(std::initializer_list<std::uint32_t> words) {
    Page page{};std::size_t i=0;for (auto word:words) {std::memcpy(page.data()+i,&word,4);i+=4;}return page;
}
std::uint32_t svc(std::uint32_t immediate=0x1234) {return 0xd4000001U | (immediate<<5);}
CpuState start(Runtime& r,ContextId id,std::uint64_t pc=code_address) {
    auto state=r.get_state(id);state.pc=pc;r.set_state(id,state);return state;
}
void expect_invalid(auto&& operation) {
    bool rejected=false;try {operation();} catch (const std::invalid_argument&) {rejected=true;}
    check(rejected,"Expected a checked mapping/context rejection");
}
void private_data_and_cache() {
    Runtime r;auto a=r.create_context(),b=r.create_context();
    auto program=code({0xf9400020,0x91000400,0xf9000020,svc()}); // ldr/add/str/SVC
    Page da{},db{};std::uint64_t av=11,bv=77;std::memcpy(da.data(),&av,8);std::memcpy(db.data(),&bv,8);
    r.map_code(a,code_address,program);r.map_code(b,code_address,program);
    r.map_data(a,data_address,da);r.map_data(b,data_address,db);
    CpuState sa{},sb{};sa.pc=sb.pc=code_address;sa.x[1]=sb.x[1]=data_address;
    sa.x[2]=0xabcdef;sb.x[2]=0x123456;sa.pstate=0xa0000000;sb.pstate=0x50000000;
    sa.fpcr=0x400000;sb.fpcr=0x800000;sa.fpsr=1;sb.fpsr=2;
    for (std::size_t i=0;i<sa.q.size();++i) {sa.q[i]={100+i,1000+i};sb.q[i]={200+i,2000+i};}
    r.set_state(a,sa);r.set_state(b,sb);
    auto ar=r.run(a,1000);auto br=r.run(b,1000);
    check(ar.reason==StopReason::supervisor_call && br.reason==StopReason::supervisor_call,"Native SVC boundary missing");
    check(ar.detail==0x1234 && ar.state.x[0]==12 && br.state.x[0]==78,"Private data mixed between contexts");
    check(ar.state.x[2]==sa.x[2] && br.state.x[2]==sb.x[2],"General register state leaked");
    check(ar.state.q==sa.q && br.state.q==sb.q,"SIMD state leaked");
    check(ar.state.fpcr==sa.fpcr && br.state.fpcr==sb.fpcr && ar.state.fpsr==1 && br.state.fpsr==2,"FP state leaked");
    check(ar.state.pstate==sa.pstate && br.state.pstate==sb.pstate,"PSTATE leaked");
    // FPCR is part of Dynarmic's compilation key. Warm both valid variants,
    // then require reuse while preserving each context's distinct FP state.
    auto before=r.statistics();start(r,a);check(r.run(a,1000).state.x[0]==13,"First context data was not private");
    start(r,b);check(r.run(b,1000).state.x[0]==79,"Second context data was not private");auto after=r.statistics();
    check(after.code_reads==before.code_reads,"Warmed identical code/FPCR variants were retranslated on a context switch");
    check(after.live_code_pages==1 && after.jit_instances==1 && after.contexts==2,"Contexts did not share one code pool and JIT");
}
void thread_pointer_isolation() {
    Runtime r;auto p=code({0xd53bd040,0xd53bd062,svc()}); // mrs x0,TPIDR_EL0; mrs x2,TPIDRRO_EL0
    for (unsigned i=1;i<=8;++i) {
        auto id=r.create_context();r.map_code(id,code_address,p);CpuState s{};s.pc=code_address;s.tpidr=i*0x1000;s.tpidrro=i*0x2000;r.set_state(id,s);
        auto result=r.run(id,100);check(result.reason==StopReason::supervisor_call && result.state.x[0]==s.tpidr && result.state.x[2]==s.tpidrro,"Thread pointer slot leaked between contexts");
    }
}
void private_code_and_replacement() {
    Runtime r;auto a=r.create_context(),b=r.create_context();
    r.map_code(a,code_address,code({0xd2800160,svc()}));r.map_code(b,code_address,code({0xd28002c0,svc()}));
    for (int i=0;i<64;++i) for (auto id:{a,b}) {start(r,id);auto result=r.run(id,100);check(result.state.x[0]==(id==a?11U:22U),"Same-address private code executed another context's cached block");}
    r.replace_code_page(a,code_address,code({0xd2800420,svc()}));start(r,a);check(r.run(a,100).state.x[0]==33,"Replaced code stayed stale");
    start(r,b);check(r.run(b,100).state.x[0]==22,"Replacing one context changed another");
}
void crossing_page_invalidation() {
    Runtime r;auto a=r.create_context(),b=r.create_context();Page first{};std::uint32_t mov=0xd2800020;std::memcpy(first.data()+page_size-4,&mov,4);
    r.map_code(a,code_address,first);r.map_code(b,code_address,first);
    r.map_code(a,code_address+page_size,code({0x91000400,svc()}));r.map_code(b,code_address+page_size,code({0x91000800,svc()}));
    for (int i=0;i<32;++i) for (auto id:{a,b}) {start(r,id,code_address+page_size-4);check(r.run(id,100).state.x[0]==(id==a?2U:3U),"A block spanning a changed code page remained cached");}
}
void unused_executable_pages(bool require_reuse=true) {
    int fd=int(syscall(SYS_memfd_create,"unused-executable-va",MFD_CLOEXEC));
    check(fd>=0,"Unused-VA memfd failed");struct Close{int fd;~Close(){close(fd);}} close_fd{fd};
    constexpr std::size_t bytes=8192*page_size;
    check(ftruncate(fd,bytes)==0,"Unused-VA size failed");
    Runtime r;auto a=r.create_context(),b=r.create_context();auto program=code({0xd2800540,svc()});
    for(auto id:{a,b})r.map_code(id,code_address,program);
    r.map_private_file(a,0x10000000,fd,0,bytes,5);
    r.map_private_file(b,0x20000000,fd,0,bytes,5);
    for(auto id:{a,b}){start(r,id);check(r.run(id,100).state.x[0]==42,"Unused-VA warmup failed");}
    const auto before=r.statistics();const auto begin=std::chrono::steady_clock::now();
    for(int i=0;i<64;++i)for(auto id:{a,b}){start(r,id);check(r.run(id,100).state.x[0]==42,"Unused executable mappings changed execution");}
    const auto after=r.statistics();
    if(require_reuse){check(after.invalidated_pages==before.invalidated_pages,"Unvisited executable VA invalidated warmed code");check(after.code_reads==before.code_reads,"Unvisited executable VA retranslated warmed code");}
    std::cout<<"{\"kind\":\"unused-executable-va\",\"mapped_pages_per_context\":8193,\"calls\":128,\"invalidated_pages\":"<<after.invalidated_pages-before.invalidated_pages<<",\"code_reads\":"<<after.code_reads-before.code_reads<<",\"seconds\":"<<std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()<<"}\n";
}
void lazy_private_code_and_fault_cache() {
    int fd=int(syscall(SYS_memfd_create,"lazy-private-code",MFD_CLOEXEC));
    check(fd>=0,"Lazy-code memfd failed");struct Close{int fd;~Close(){close(fd);}} close_fd{fd};
    auto first=code({0xd2800160,svc()}),second=code({0xd28002c0,svc()});
    check(ftruncate(fd,2*page_size)==0 && pwrite(fd,first.data(),page_size,0)==ssize_t(page_size) && pwrite(fd,second.data(),page_size,page_size)==ssize_t(page_size),"Lazy-code source failed");
    Runtime r;auto a=r.create_context(),b=r.create_context(),c=r.create_context(),missing=r.create_context();
    for(auto id:{a,b})r.map_private_file(id,code_address,fd,0,page_size,5);
    r.map_private_file(c,code_address,fd,page_size,page_size,5);
    start(r,a);check(r.run(a,100).state.x[0]==11,"Lazy-code first context failed");auto warm=r.statistics();
    start(r,b);check(r.run(b,100).state.x[0]==11,"Lazy identical code changed result");check(r.statistics().code_reads==warm.code_reads,"Lazy identical private code was retranslated");
    start(r,c);check(r.run(c,100).state.x[0]==22,"Lazy different private code reused another context");
    start(r,missing);check(r.run(missing,100).reason==StopReason::memory_fault,"Cached executable code bypassed missing mapping");
    r.map_private_file(missing,code_address,fd,0,page_size,1);start(r,missing);check(r.run(missing,100).reason==StopReason::memory_fault,"Cached fetch fault bypassed protection");
    r.protect_memory(missing,code_address,page_size,5);start(r,missing);check(r.run(missing,100).state.x[0]==11,"Granting execute retained a cached fetch fault");
    r.unmap(missing,code_address,page_size);start(r,missing);check(r.run(missing,100).reason==StopReason::memory_fault,"Unmapping lazy code retained execution");
    r.map_private_file(missing,code_address,fd,page_size,page_size,5);start(r,missing);check(r.run(missing,100).state.x[0]==22,"Remapping a different lazy page retained the fault or old code");
}
void unchanged_hook_policy(bool benchmark=false) {
    Runtime r;auto id=r.create_context();auto program=code({0xd2800540,svc()});r.map_code(id,code_address,program);r.map_code(id,0x8000,program);
    int fd=int(syscall(SYS_memfd_create,"hook-policy-unused-va",MFD_CLOEXEC));check(fd>=0,"Hook-policy memfd failed");struct Close{int fd;~Close(){close(fd);}} close_fd{fd};
    constexpr std::size_t bytes=8192*page_size;check(ftruncate(fd,bytes)==0,"Hook-policy file size failed");r.map_private_file(id,0x10000000,fd,0,bytes,5);
    CodeHookRange first{code_address,code_address};r.set_code_hooks(id,std::span(&first,1));auto begin=std::chrono::steady_clock::now();
    for(int i=0;i<512;++i)r.set_code_hooks(id,std::span(&first,1));
    auto unchanged_seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count();
    std::cout<<"{\"kind\":\"unchanged-hook-policy\",\"calls\":512,\"unvisited_executable_pages\":8192,\"seconds\":"<<unchanged_seconds<<"}\n";
    if(benchmark)return;
    std::vector<CodeHookRange> oversized(4097,first);expect_invalid([&]{r.set_code_hooks(id,oversized);});
    start(r,id);check(r.run(id,100).reason==StopReason::code_hook,"Unchanged hook policy disappeared");
    check(r.step_instruction(id).state.x[0]==42,"Unchanged-hook original instruction changed");
    CodeHookRange second{0x8000,0xc000};r.set_code_hooks(id,std::span(&second,1));start(r,id);check(r.run(id,100).reason==StopReason::supervisor_call,"Removing an old hook range left stale bits");
    start(r,id,0x8000);check(r.run(id,100).reason==StopReason::code_hook,"Adding a disjoint hook range missed its page");
    r.map_code(id,0xc000,program);r.set_code_hooks(id,std::span(&second,1));start(r,id,0xc000);check(r.run(id,100).reason==StopReason::code_hook,"New executable mapping missed an unchanged hook policy");
    r.protect_memory(id,0xc000,page_size,1);start(r,id,0xc000);check(r.run(id,100).reason==StopReason::memory_fault,"Hook changes bypassed execute protection");
    r.protect_memory(id,0xc000,page_size,5);start(r,id,0xc000);check(r.run(id,100).reason==StopReason::code_hook,"Execute grant missed the retained hook policy");
    CodeHookRange global{1,0};r.set_code_hooks(id,std::span(&global,1));start(r,id);check(r.run(id,100).reason==StopReason::code_hook,"Global hook policy missed an existing page");
    r.set_code_hooks(id,{});for(auto pc:{code_address,std::uint64_t(0x8000),std::uint64_t(0xc000)}){start(r,id,pc);check(r.run(id,100).reason==StopReason::supervisor_call,"Removing a global policy retained a hook");}
}
void checked_faults_and_lifetimes() {
    Runtime r;auto a=r.create_context();r.map_code(a,code_address,code({0xf9400020,svc()}));CpuState s{};s.pc=code_address;s.x[1]=0x33000;s.x[0]=0xfeedface;r.set_state(a,s);
    auto fault=r.run(a,100);check(fault.reason==StopReason::memory_fault && fault.fault_address==0x33000,"Unmapped read was not a real fault boundary");
    check(fault.state.x[0]==s.x[0],"Faulting read committed a fabricated zero into a guest register");
    check(fault.state.pc==code_address,"Memory abort lost the faulting instruction PC");
    check(fault.fault_access==FaultAccess::read && fault.fault_size==8 && fault.detail==0,"Read fault metadata was not precise");
    Page repaired{};std::uint64_t actual=0x12345678;std::memcpy(repaired.data(),&actual,8);r.map_data(a,0x33000,repaired);
    auto resumed=r.run(a,100);check(resumed.reason==StopReason::supervisor_call && resumed.state.x[0]==actual,"Fault repair did not resume with the actual mapped bytes");
    Page data{};r.map_data(a,data_address,data,false);s.pc=code_address;s.x[1]=data_address;r.set_state(a,s);
    r.replace_code_page(a,code_address,code({0xf9000020,svc()}));auto write_fault=r.run(a,100);check(write_fault.reason==StopReason::memory_fault,"Read-only guest memory was writable");
    check(write_fault.fault_access==FaultAccess::write && write_fault.fault_size==8 && write_fault.fault_value==s.x[0] && write_fault.detail==1,"Write fault lost its value, width or protection status");
    expect_invalid([&]{r.write_data(a,code_address,std::span<const std::byte>(data).first(8));});
    expect_invalid([&]{r.map_data(a,data_address,data);});
    expect_invalid([&]{r.map_code(a,std::numeric_limits<std::uint64_t>::max()-1023,data);});
    Runtime other;expect_invalid([&]{other.run(a,100);});r.destroy_context(a);expect_invalid([&]{r.run(a,100);});
    auto fetch=r.create_context();CpuState fs{};fs.pc=0x8000;fs.x[0]=0xabcdef;r.set_state(fetch,fs);
    auto missing=r.run(fetch,100);check(missing.reason==StopReason::memory_fault && missing.fault_access==FaultAccess::execute && missing.fault_size==4 && missing.detail==0 && missing.state.pc==fs.pc && missing.state.x[0]==fs.x[0],"Unmapped instruction fetch lost precise fault state");
    r.map_code(fetch,0x8000,code({0xd2800540,svc()}));auto fetch_resume=r.run(fetch,100);check(fetch_resume.reason==StopReason::supervisor_call && fetch_resume.state.x[0]==42,"New code mapping did not invalidate a cached fetch fault");
    r.unmap(fetch,0x8000,page_size);r.map_data(fetch,0x8000,data);start(r,fetch,0x8000);auto protection=r.run(fetch,100);
    check(protection.reason==StopReason::memory_fault && protection.fault_access==FaultAccess::execute && protection.detail==1 && protection.state.pc==0x8000,"Nonexecutable data was executed or reported as absent");
}
void budget_and_serialized_callers() {
    Runtime r;auto loop=r.create_context();r.map_code(loop,code_address,code({0x14000000}));start(r,loop);
    check(r.run(loop,32).reason==StopReason::instruction_budget,"Compute-only loop did not yield at its instruction budget");
    std::atomic<unsigned> completed{0};std::vector<std::thread> callers;
    auto program=code({0xd2800540,svc()}); // mov x0,42
    for (int i=0;i<4;++i) {
        auto id=r.create_context();r.map_code(id,code_address,program);
        callers.emplace_back([&,id]{for (int j=0;j<64;++j) {start(r,id);auto result=r.run(id,100);if (result.reason==StopReason::supervisor_call && result.state.x[0]==42) ++completed;}});
    }
    for (auto& t:callers) t.join();check(completed==256,"Concurrent callers lost context isolation");
}
void code_hook_policy_and_original_step() {
    Runtime r;auto a=r.create_context(),b=r.create_context(),c=r.create_context();
    auto program=code({0xd28000e0,0x91000400,svc()}); // mov x0,7; add x0,1
    CodeHookRange first{code_address,code_address};
    r.set_code_hooks(a,std::span(&first,1));
    for(auto id:{a,b,c})r.map_code(id,code_address,program);
    r.set_code_hooks(c,std::span(&first,1));
    auto sa=start(r,a);sa.x[0]=0xfeed;r.set_state(a,sa);
    auto hook=r.run(a,100);check(hook.reason==StopReason::code_hook && hook.state.pc==code_address && hook.state.x[0]==0xfeed,"A code hook did not stop before the original instruction");
    Page original{};r.read_data(a,code_address,original);check(original==program,"A code hook changed native guest bytes");
    start(r,b);auto plain=r.run(b,100);check(plain.reason==StopReason::supervisor_call && plain.state.x[0]==8,"A private hook policy leaked to an unhooked context");
    auto stepped=r.step_instruction(a);check(stepped.reason==StopReason::single_step && stepped.state.pc==code_address+4 && stepped.state.x[0]==7,"Step did not execute exactly the original instruction");
    auto finish=r.run(a,100);check(finish.reason==StopReason::supervisor_call && finish.state.x[0]==8,"Execution did not resume after an original instruction step");
    start(r,a);check(r.run(a,100).reason==StopReason::code_hook,"Single-step code contaminated the regular hook cache");
    start(r,c);check(r.run(c,100).reason==StopReason::code_hook,"Identical policy did not hook another context");
    auto warm=r.statistics();
    for(int i=0;i<32;++i)for(auto id:{a,c}){start(r,id);check(r.run(id,100).reason==StopReason::code_hook,"Shared hook translation disappeared");}
    check(r.statistics().code_reads==warm.code_reads,"Identical code/hook policies were retranslated after warming");
    r.set_code_hooks(a,{});start(r,a);check(r.run(a,100).reason==StopReason::supervisor_call,"Removing a code hook left a stale trap");
    start(r,c);check(r.run(c,100).reason==StopReason::code_hook,"Removing one context's hook affected another context");
    CodeHookRange second{code_address+4,code_address+4};r.set_code_hooks(c,std::span(&second,1));start(r,c);
    auto later=r.run(c,100);check(later.reason==StopReason::code_hook && later.state.pc==code_address+4 && later.state.x[0]==7,"Moving a hook left stale policy in a translated block");
    check(r.step_instruction(c).state.x[0]==8 && r.run(c,100).reason==StopReason::supervisor_call,"A moved hook could not execute the original instruction");
    auto d=r.create_context();const std::uint32_t native_brk=0xd4200000U|(0x7ffdU<<5);r.map_code(d,code_address,code({native_brk,svc()}));start(r,d);
    auto native=r.run(d,100);check(native.reason==StopReason::cpu_exception && native.state.pc==code_address,"A genuine native breakpoint was treated as a bridge hook");
    r.set_code_hooks(d,std::span(&first,1));start(r,d);check(r.run(d,100).reason==StopReason::code_hook,"Hook before a native breakpoint was not delivered");
    check(r.step_instruction(d).reason==StopReason::cpu_exception,"Original-instruction stepping bypassed a genuine native breakpoint");
    CodeHookRange global{1,0};r.set_code_hooks(b,std::span(&global,1));start(r,b);
    for(int i=0;i<3;++i){check(r.run(b,100).reason==StopReason::code_hook,"A global code hook skipped an instruction");auto step=r.step_instruction(b);check(step.reason==(i==2?StopReason::supervisor_call:StopReason::single_step),"Original SVC or one-instruction step changed meaning");}
}
void code_hooks_preserve_exclusive_sequence() {
    Runtime r;auto id=r.create_context();Page data{};std::uint64_t value=41;std::memcpy(data.data(),&value,8);
    r.map_data(id,data_address,data);r.map_code(id,code_address,code({0xc85f7c20,0x91000400,0xc8027c20,svc()}));
    CodeHookRange global{1,0};r.set_code_hooks(id,std::span(&global,1));CpuState state{};state.pc=code_address;state.x[1]=data_address;r.set_state(id,state);
    for(int i=0;i<4;++i){check(r.run(id,100).reason==StopReason::code_hook,"Exclusive fixture lost a code hook");auto step=r.step_instruction(id);check(step.reason==(i==3?StopReason::supervisor_call:StopReason::single_step),"Exclusive fixture instruction failed");}
    auto final=r.get_state(id);std::array<std::byte,8> bytes{};r.read_data(id,data_address,bytes);std::memcpy(&value,bytes.data(),8);
    check(final.x[2]==0 && value==42,"Stopping at same-context hooks destroyed the native exclusive reservation");
    start(r,id);check(r.run(id,100).reason==StopReason::code_hook,"Exclusive reset fixture lost its first hook");
    check(r.step_instruction(id).reason==StopReason::single_step,"Exclusive reset fixture did not load a reservation");
    r.clear_exclusive(id);
    for(int i=0;i<2;++i){check(r.run(id,100).reason==StopReason::code_hook,"Exclusive reset fixture lost a later hook");check(r.step_instruction(id).reason==StopReason::single_step,"Exclusive reset fixture did not step");}
    check(r.get_state(id).x[2]!=0,"Explicit thread-context restore retained another thread's exclusive reservation");
    r.read_data(id,data_address,bytes);std::memcpy(&value,bytes.data(),8);check(value==42,"Failed store-exclusive modified memory after a context reset");
    start(r,id);check(r.run(id,100).reason==StopReason::code_hook,"Host-write reset fixture lost its first hook");check(r.step_instruction(id).reason==StopReason::single_step,"Host-write reset fixture did not load a reservation");
    value=99;r.write_memory(id,data_address,std::as_bytes(std::span(&value,1)));value=42;r.write_memory(id,data_address,std::as_bytes(std::span(&value,1)));
    for(int i=0;i<2;++i){check(r.run(id,100).reason==StopReason::code_hook,"Host-write reset fixture lost a later hook");check(r.step_instruction(id).reason==StopReason::single_step,"Host-write reset fixture did not step");}
    check(r.get_state(id).x[2]!=0,"An ABA host write retained an obsolete native exclusive reservation");
}
void native_memory_protection_and_loader_writes() {
    Runtime r;auto id=r.create_context();Page data{};std::uint64_t value=7;std::memcpy(data.data(),&value,8);
    r.map_memory(id,data_address,data,1);r.map_code(id,code_address,code({0xf9400020,svc()}));CpuState state{};state.pc=code_address;state.x[1]=data_address;r.set_state(id,state);
    check(r.run(id,100).state.x[0]==7,"Read-only data could not be loaded");
    value=19;r.write_memory(id,data_address,std::as_bytes(std::span(&value,1)));start(r,id);check(r.run(id,100).state.x[0]==19,"Host initialization did not update actual protected bytes");
    r.replace_code_page(id,code_address,code({0xf9000020,svc()}));start(r,id);auto write=r.run(id,100);check(write.reason==StopReason::memory_fault && write.detail==1 && write.fault_access==FaultAccess::write,"Host initialization accidentally granted guest write permission");
    r.protect_memory(id,data_address,page_size,0);r.replace_code_page(id,code_address,code({0xf9400020,svc()}));start(r,id);auto none=r.run(id,100);check(none.reason==StopReason::memory_fault && none.detail==1 && none.fault_access==FaultAccess::read,"A protection-zero page was readable");
    std::array<std::byte,8> actual{};r.read_data(id,data_address,actual);std::memcpy(&value,actual.data(),8);check(value==19,"Host read incorrectly obeyed guest page protection");
    expect_invalid([&]{r.protect_memory(id,data_address,page_size*2,3);});start(r,id);check(r.run(id,100).reason==StopReason::memory_fault,"Failed protect changed an earlier page's rights");
    auto target=std::uint64_t(0x8000);auto function=code({0xd2800540,svc()});r.map_memory(id,target,function,3);
    start(r,id,target);auto nx=r.run(id,100);check(nx.reason==StopReason::memory_fault && nx.fault_access==FaultAccess::execute && nx.detail==1,"Nonexecutable writable memory executed");
    r.protect_memory(id,target,page_size,4);start(r,id,target);check(r.run(id,100).state.x[0]==42,"Execute-only memory did not execute actual bytes");
    auto other=r.create_context();r.map_code(other,target,function);
    state.pc=code_address;state.x[1]=target;r.set_state(id,state);auto xo=r.run(id,100);check(xo.reason==StopReason::memory_fault && xo.fault_access==FaultAccess::read && xo.detail==1,"Execute-only memory also granted read permission");
    const std::uint32_t replacement=0xd2800560;r.write_memory(id,target,std::as_bytes(std::span(&replacement,1)));start(r,id,target);auto changed=r.run(id,100);check(changed.reason==StopReason::supervisor_call && changed.state.x[0]==43,"Host code write left a stale translated instruction");
    start(r,other,target);check(r.run(other,100).state.x[0]==42,"A private host code write changed another context");
}
RunResult finish_smc(Runtime& r,ContextId id,unsigned limit=8) {
    for(unsigned i=0;i<limit;++i){auto result=r.run(id,1000);if(result.reason!=StopReason::self_modifying_step)return result;auto step=r.step_instruction(id);if(step.reason!=StopReason::single_step)return step;}
    throw std::runtime_error("Self-modifying native instructions stopped making progress");
}
void native_self_modifying_stores() {
    Runtime r;auto id=r.create_context();constexpr std::uint64_t target=0x8000;
    r.map_memory(id,target,code({0xd2800020,svc()}),7);start(r,id,target);check(r.run(id,100).state.x[0]==1,"Initial writable code did not execute");
    r.map_code(id,code_address,code({0xb9000022,0xd61f0020})); // str w2,[x1]; br x1
    CpuState state{};state.pc=code_address;state.x[1]=target;state.x[2]=0xd2800040;r.set_state(id,state);
    auto boundary=r.run(id,100);check(boundary.reason==StopReason::self_modifying_step && boundary.state.pc==code_address && boundary.fault_address==target,"A code write did not stop at the real store instruction");
    std::array<std::byte,4> before{};r.read_data(id,target,before);std::uint32_t word;std::memcpy(&word,before.data(),4);check(word==0xd2800020,"The store was partially committed before its original-instruction step");
    check(r.step_instruction(id).reason==StopReason::single_step,"Original self-modifying store could not execute");
    auto final=r.run(id,100);check(final.reason==StopReason::supervisor_call && final.state.x[0]==2,"Native code write did not invalidate its old translation");
    state.x[2]=0xd2800060;r.set_state(id,state);check(finish_smc(r,id).state.x[0]==3,"Learned store boundary did not execute a later actual code write");
    // One real STP post-index instruction must perform both stores and its
    // address writeback once. No synthesized register or PC advancement.
    r.replace_code_page(id,code_address,code({0xa8810c22,0xd61f0080})); // stp x2,x3,[x1],#16; br x4
    state.pc=code_address;state.x[1]=target;state.x[4]=target;state.x[2]=std::uint64_t(0x91000c00)<<32|0xd2800040;state.x[3]=std::uint64_t(0xd503201f)<<32|svc();r.set_state(id,state);
    auto pair=finish_smc(r,id);check(pair.reason==StopReason::supervisor_call && pair.state.x[0]==5 && pair.state.x[1]==target+16,"Self-modifying STP lost a store or repeated writeback");
}
void self_modifying_exclusive_progress() {
    Runtime r;auto id=r.create_context();constexpr std::uint64_t target=0x8000;
    r.map_memory(id,target,code({0xd2800020,svc()}),7);start(r,id,target);check(r.run(id,100).state.x[0]==1,"Exclusive fixture initial code failed");
    r.map_code(id,code_address,code({0x885f7c22,0x5280a802,0x72ba5002,0x88037c22,0x35ffff83,0xd61f0020}));
    CpuState state{};state.pc=code_address;state.x[1]=target;r.set_state(id,state);auto result=finish_smc(r,id,8);
    check(result.reason==StopReason::supervisor_call && result.state.x[0]==42 && result.state.x[3]==0,"A native exclusive code-store retry never completed");
}
void shared_executable_alias_invalidation(bool separate_domains=false,bool affine=false) {
    int fd=int(syscall(SYS_memfd_create,"offline-executable-alias",MFD_CLOEXEC|MFD_ALLOW_SEALING));check(fd>=0,"memfd_create failed");
    struct Close {int fd;~Close(){close(fd);}} close_fd{fd};check(ftruncate(fd,page_size)==0,"memfd size failed");
    auto initial=code({0xd2800020,svc()});check(pwrite(fd,initial.data(),page_size,0)==ssize_t(page_size),"memfd initial bytes failed");check(fcntl(fd,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK)==0,"memfd seal failed");
    Runtime r;auto a=r.create_context(),b=r.create_context();if(separate_domains)r.set_code_domain(b,1);if(affine){r.set_cache_affinity(a,true);r.set_cache_affinity(b,true);}r.map_shared_memory(a,data_address,fd,0,page_size,3);r.map_shared_memory(b,0x8000,fd,0,page_size,5);start(r,b,0x8000);check(r.run(b,100).state.x[0]==1,"Shared alias initial code failed");
    r.map_code(a,code_address,code({0xb9000022,svc()}));CpuState state{};state.pc=code_address;state.x[1]=data_address;state.x[2]=0xd2800540;r.set_state(a,state);
    check(finish_smc(r,a).reason==StopReason::supervisor_call,"A write through a nonexecutable alias could not finish");start(r,b,0x8000);check(r.run(b,100).state.x[0]==42,"A cross-context executable alias retained stale native code");
    const std::uint32_t replacement=0xd2800560;check(pwrite(fd,&replacement,4,0)==4,"External backing write failed");r.notify_memory_write(a,data_address,4);start(r,b,0x8000);check(r.run(b,100).state.x[0]==43,"Notified external backing write did not invalidate an executable alias");
    r.protect_memory(b,0x8000,page_size,1);start(r,b,0x8000);check(r.run(b,100).reason==StopReason::memory_fault,"Removing execute permission left stale executable code");r.unmap(b,0x8000,page_size);r.destroy_context(b);
    r.write_memory(a,data_address,std::as_bytes(std::span(&replacement,1))); // Retired alias owners must not be dereferenced.
}
void exclusive_shared_host_writer() {
    int fd=int(syscall(SYS_memfd_create,"offline-atomic-host-peer",MFD_CLOEXEC|MFD_ALLOW_SEALING));check(fd>=0,"Atomic memfd_create failed");
    struct Close {int fd;~Close(){close(fd);}} close_fd{fd};check(ftruncate(fd,page_size)==0,"Atomic memfd size failed");check(fcntl(fd,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK)==0,"Atomic memfd seal failed");
    void* mapped=mmap(nullptr,page_size,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);check(mapped!=MAP_FAILED,"Atomic host mmap failed");
    struct Unmap {void* p;~Unmap(){munmap(p,page_size);}} unmap{mapped};auto* counter=static_cast<std::uint64_t*>(mapped);
    Runtime r;auto id=r.create_context();r.map_shared_memory(id,data_address,fd,0,page_size,3);r.map_code(id,code_address,code({0xc85f7c20,0x91000400,0xc8027c20,0x35ffffa2,0xf1000484,0x54ffff61,svc()}));
    CpuState state{};state.pc=code_address;state.x[1]=data_address;state.x[4]=10000;r.set_state(id,state);std::atomic<bool> ready{false};
    std::thread host([&]{while(!ready.load(std::memory_order_acquire))std::this_thread::yield();for(unsigned i=0;i<10000;++i)__atomic_fetch_add(counter,1,__ATOMIC_SEQ_CST);});
    ready.store(true,std::memory_order_release);auto result=r.run(id,10000000);host.join();
    check(result.reason==StopReason::supervisor_call && __atomic_load_n(counter,__ATOMIC_SEQ_CST)==20000,"Guest exclusives lost a concurrent host increment");
}
void shared_regular_file_atomic_and_faults() {
    char pattern[]="/tmp/mr-file-atomic-XXXXXX";int fd=mkstemp(pattern);check(fd>=0,"Regular-file fixture creation failed");unlink(pattern);
    struct Close {int fd;~Close(){close(fd);}} close_fd{fd};check(ftruncate(fd,page_size)==0,"Regular file size failed");
    void* mapped=mmap(nullptr,page_size,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);check(mapped!=MAP_FAILED,"Regular-file host map failed");
    struct Unmap {void* p;~Unmap(){munmap(p,page_size);}} unmap{mapped};auto* counter=static_cast<std::uint64_t*>(mapped);
    Runtime r;auto id=r.create_context(),other=r.create_context();r.map_shared_file(id,data_address,fd,0,page_size,3);
    r.map_code(id,code_address,code({0xc85f7c20,0x91000400,0xc8027c20,0x35ffffa2,0xf1000484,0x54ffff61,svc()}));
    CpuState state{};state.pc=code_address;state.x[1]=data_address;state.x[4]=10000;r.set_state(id,state);std::atomic<bool> ready{false};
    std::thread host([&]{while(!ready.load(std::memory_order_acquire))std::this_thread::yield();for(unsigned i=0;i<10000;++i)__atomic_fetch_add(counter,1,__ATOMIC_SEQ_CST);});
    ready.store(true,std::memory_order_release);auto result=r.run(id,10000000);host.join();
    check(result.reason==StopReason::supervisor_call && __atomic_load_n(counter,__ATOMIC_SEQ_CST)==20000,"Shared-file atomic lost a concurrent host increment");
    r.unmap(id,code_address,page_size);r.map_code(id,code_address,code({0xc85f7c20,0x91000400,0xc8027c20,svc()}));
    CodeHookRange after_load{code_address+4,code_address+4};r.set_code_hooks(id,std::span(&after_load,1));
    state.pc=code_address;state.x[1]=data_address;r.set_state(id,state);check(r.run(id,100).reason==StopReason::code_hook,"Regular-file reservation hook failed");
    *counter=99;r.notify_file_write(fd,0,8);*counter=20000;r.notify_file_write(fd,0,8);
    check(r.step_instruction(id).reason==StopReason::single_step,"Regular-file ADD step failed");
    result=r.run(id,100);check(result.reason==StopReason::supervisor_call && result.state.x[2]!=0 && *counter==20000,"File host ABA retained an obsolete reservation");
    state.pc=code_address;r.set_state(id,state);check(r.run(id,100).reason==StopReason::code_hook,"File truncation fixture lost reservation boundary");
    check(ftruncate(fd,0)==0,"Real file truncation failed");check(r.step_instruction(id).reason==StopReason::single_step,"File fault ADD step failed");
    result=r.run(id,100);check(result.reason==StopReason::memory_fault && result.detail==2 && result.state.pc==code_address+8,"Truncated-file atomic did not become a precise VM stop");
    r.map_code(other,code_address,code({0xd2800540,svc()}));start(r,other);check(r.run(other,100).state.x[0]==42,"Unrelated VM failed after shared-file atomic fault");
}
void code_domain_cache_and_guards(bool separate=true,bool enforce=true) {
    Runtime r;auto a=r.create_context(),b=r.create_context();
    if(separate)r.set_code_domain(b,1);
    expect_invalid([&]{r.set_code_domain(a,2);});
    r.map_code(a,code_address,code({0xd2800540,svc()}));r.map_code(b,code_address,code({0xd2800560,svc()}));
    for(auto id:{a,b}){start(r,id);check(r.run(id,100).state.x[0]==(id==a?42:43),"Code-domain initial result failed");}
    auto before=r.statistics();auto begin=std::chrono::steady_clock::now();
    for(int i=0;i<512;++i)for(auto id:{a,b}){start(r,id);check(r.run(id,100).state.x[0]==(id==a?42:43),"Code-domain cache leaked private code");}
    auto after=r.statistics();
    if(enforce){check(after.jit_instances==2,"Bounded second cache was not retained");check(after.code_reads==before.code_reads && after.invalidated_pages==before.invalidated_pages,"Independent warmed code families evicted each other");}
    std::cout<<"{\"kind\":\"code-domain-cache\",\"separate\":"<<(separate?"true":"false")<<",\"calls\":1024,\"invalidated_pages\":"<<after.invalidated_pages-before.invalidated_pages<<",\"code_reads\":"<<after.code_reads-before.code_reads<<",\"jit_instances\":"<<after.jit_instances<<",\"seconds\":"<<std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()<<"}\n";
    if(!enforce)return;
    // Deliberately wrong hints must still compare exact private instruction bytes.
    r.set_code_domain(b,0);start(r,b);check(r.run(b,100).state.x[0]==43,"A conflicting hint bypassed code identity");start(r,a);check(r.run(a,100).state.x[0]==42,"A conflicting hint contaminated another context");
    r.set_code_domain(b,1);CodeHookRange first{code_address,code_address};r.set_code_hooks(b,std::span(&first,1));start(r,b);
    check(r.run(b,100).reason==StopReason::code_hook,"A second cache bypassed a changed hook policy");check(r.step_instruction(b).state.x[0]==43,"Second-cache original step failed");
    r.set_code_hooks(b,{});start(r,b);check(r.run(b,100).state.x[0]==43,"Second-cache hook removal stayed stale");
    r.protect_memory(b,code_address,page_size,1);start(r,b);check(r.run(b,100).reason==StopReason::memory_fault,"Second-cache code bypassed execute protection");
    r.protect_memory(b,code_address,page_size,5);start(r,b);check(r.run(b,100).state.x[0]==43,"Second-cache fetch fault did not invalidate after execute grant");
}
void code_domains_clear_exclusive_on_switch(bool affine=false) {
    Runtime r;auto a=r.create_context(),b=r.create_context();r.set_code_domain(b,1);
    if(affine){r.set_cache_affinity(a,true);r.set_cache_affinity(b,true);}
    int fd=int(syscall(SYS_memfd_create,"cross-domain-exclusive",MFD_CLOEXEC|MFD_ALLOW_SEALING));check(fd>=0,"Cross-domain atomic memfd failed");struct Close{int fd;~Close(){close(fd);}} close_fd{fd};
    check(ftruncate(fd,page_size)==0 && fcntl(fd,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK)==0,"Cross-domain atomic backing failed");
    for(auto id:{a,b})r.map_shared_memory(id,data_address,fd,0,page_size,3);
    r.map_code(a,code_address,code({0xc85f7c20,0x91000400,0xc8027c20,svc()}));
    // A debugger hook preserves a reservation; a real SVC exception need not.
    CodeHookRange after_load{code_address+4,code_address+4};r.set_code_hooks(a,std::span(&after_load,1));
    r.map_code(b,code_address,code({0xd2800120,0xf9000020,0xf900003f,svc()})); // ABA: 0 -> 9 -> 0
    for(auto id:{a,b}){auto state=start(r,id);state.x[1]=data_address;r.set_state(id,state);}
    check(r.run(a,100).reason==StopReason::code_hook,"Cross-domain LDXR boundary failed");
    check(r.run(b,100).reason==StopReason::supervisor_call,"Cross-domain ABA writer failed");
    check(r.step_instruction(a).reason==StopReason::single_step,"Cross-domain ADD step failed");
    auto failed=r.run(a,100);check(failed.reason==StopReason::supervisor_call && failed.state.x[2]==1,"A cache switch retained a stale exclusive reservation after ABA");
    start(r,a);check(r.run(a,100).reason==StopReason::code_hook,"Same-context LDXR boundary failed");
    check(r.step_instruction(a).reason==StopReason::single_step,"Same-context ADD step failed");
    auto success=r.run(a,100);check(success.state.x[2]==0,"A cache bank lost a same-context reservation without a switch");
}
void private_cache_affinity(bool enable=true,bool benchmark=false) {
    Runtime r;std::vector<ContextId> ids;std::vector<std::uint64_t> values;
    for(unsigned i=0;i<6;++i){
        auto id=r.create_context();ids.push_back(id);r.set_code_domain(id,i%2);r.set_cache_affinity(id,enable);
        auto program=code({0xd2800002U|((i+1)<<5),0xf9400020,0x91000400,0xf9000020,svc()});
        r.map_code(id,code_address,program);Page data{};std::uint64_t value=i*100;values.push_back(value);std::memcpy(data.data(),&value,8);r.map_data(id,data_address,data);
        CpuState state{};state.pc=code_address;state.x[1]=data_address;state.x[5]=0x100+i;state.q[31]={0x1000+i,0x2000+i};r.set_state(id,state);
    }
    auto call=[&](unsigned i){start(r,ids[i]);auto result=r.run(ids[i],100);++values[i];check(result.reason==StopReason::supervisor_call && result.state.x[0]==values[i] && result.state.x[2]==i+1 && result.state.x[5]==0x100+i && result.state.q[31]==Vector{0x1000+i,0x2000+i},"Affine cache mixed private instructions, data or CPU banks");};
    for(unsigned i=0;i<ids.size();++i)call(i);auto before=r.statistics();auto begin=std::chrono::steady_clock::now();
    for(unsigned pass=0;pass<64;++pass)for(unsigned i=0;i<ids.size();++i)call(i);
    auto after=r.statistics();
    if(enable)check(after.code_reads==before.code_reads && after.invalidated_pages==before.invalidated_pages && after.jit_instances==7,"Six active private VMs did not retain warmed translations");
    std::cout<<"{\"kind\":\"private-cache-affinity\",\"enabled\":"<<(enable?"true":"false")<<",\"contexts\":6,\"calls\":384,\"code_reads\":"<<after.code_reads-before.code_reads<<",\"invalidated_pages\":"<<after.invalidated_pages-before.invalidated_pages<<",\"jit_instances\":"<<after.jit_instances<<",\"seconds\":"<<std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()<<"}\n";
    if(benchmark)return;
    // Overflow the six retained slots, then return to every evicted VM.
    std::vector<ContextId> extras;
    for(unsigned i=0;i<9;++i){auto id=r.create_context();extras.push_back(id);r.set_cache_affinity(id,true);r.map_code(id,code_address,code({0xd2800000U|((100+i)<<5),svc()}));auto state=start(r,id);state.x[7]=0xabc+i;r.set_state(id,state);auto result=r.run(id,100);check(result.state.x[0]==100+i && result.state.x[7]==0xabc+i,"Reused cache slot leaked another VM's code or registers");}
    for(unsigned i=0;i<ids.size();++i)call(i);
    check(r.statistics().jit_instances<=8,"Private cache pool exceeded its eight-cache bound");
    for(auto id:extras)r.destroy_context(id);for(auto id:ids)r.destroy_context(id);check(r.statistics().contexts==0,"Retired affine context remained live");
    auto last=r.create_context();r.set_code_domain(last,1);r.map_code(last,code_address,code({0xd2800540,svc()}));r.set_cache_affinity(last,true);start(r,last);check(r.run(last,100).state.x[0]==42,"Retired affine cache reused stale native bytes");
    r.set_cache_affinity(last,false);start(r,last);check(r.run(last,100).state.x[0]==42 && r.statistics().jit_instances<=8,"Disabling affinity lost native state or exceeded cache capacity");
    Runtime custom(64*1024*1024);auto guarded=custom.create_context();expect_invalid([&]{custom.set_cache_affinity(guarded,true);});check(custom.statistics().jit_instances==1,"Refused affinity allocated unreviewed cache memory");
}
std::uint64_t resident_kib() {
    std::ifstream file("/proc/self/smaps_rollup");std::string line;
    while (std::getline(file,line)) if (line.starts_with("Pss:")) return std::stoull(line.substr(4));return 0;
}
int memory_case(bool shared,unsigned count) {
    if (count<1 || count>8) throw std::invalid_argument("Use 1..8 bounded memory contexts");
    std::vector<std::unique_ptr<Runtime>> workers;
    auto program=code({0xd2800540,svc()});
    for (unsigned i=0;i<(shared?1:count);++i) workers.push_back(std::make_unique<Runtime>());
    for (unsigned i=0;i<count;++i) {auto& r=*workers[shared?0:i];auto id=r.create_context();r.map_code(id,code_address,program);start(r,id);check(r.run(id,100).state.x[0]==42,"Memory fixture did not execute");}
    std::cout<<"{\"kind\":\"backend-only-memory\",\"shared\":"<<(shared?"true":"false")<<",\"contexts\":"<<count<<",\"jit_instances\":"<<workers.size()<<",\"pss_kib\":"<<resident_kib()<<"}\n";return 0;
}
template<class T> T read(std::ifstream& file) {T value{};file.read(reinterpret_cast<char*>(&value),sizeof value);if (!file) throw std::runtime_error("Truncated Apple fixture");return value;}
int apple_case(const std::string& path) {
    std::ifstream file(path,std::ios::binary);char magic[8];file.read(magic,8);check(file && std::memcmp(magic,"MRCODE1\0",8)==0,"Invalid Apple code fixture");
    auto entry=read<std::uint64_t>(file);auto count=read<std::uint32_t>(file);read<std::uint32_t>(file);check(count && count<=1024,"Apple code page budget");
    std::vector<std::pair<std::uint64_t,Page>> pages;
    for (unsigned i=0;i<count;++i) {auto address=read<std::uint64_t>(file);Page page{};file.read(reinterpret_cast<char*>(page.data()),page.size());check(bool(file),"Truncated Apple page");pages.emplace_back(address,page);}
    check(file.peek()==std::ifstream::traits_type::eof(),"Trailing Apple fixture bytes");
    Runtime r;std::vector<ContextId> ids;auto trap=code({svc(0xfffe)});
    for (unsigned i=0;i<8;++i) {
        auto id=r.create_context();ids.push_back(id);for (auto& [address,page]:pages) r.map_code(id,address,page);
        r.map_code(id,code_address,trap);Page input{},stack{};for (unsigned j=0;j<i*13+1;++j) input[j]=std::byte{'a'};
        r.map_data(id,data_address,input);r.map_data(id,0x20000,stack);
        CpuState s{};s.pc=entry;s.x[0]=data_address;s.x[30]=code_address;s.sp=0x21000;r.set_state(id,s);
        auto result=r.run(id,100000);
        if (result.reason!=StopReason::supervisor_call || result.detail!=0xfffe || result.state.x[0]!=i*13+1) {
            std::cerr<<"Apple stop reason="<<int(result.reason)<<" pc="<<std::hex<<result.state.pc<<" address="<<result.fault_address<<" detail="<<result.detail<<" x0="<<result.state.x[0]<<'\n';throw std::runtime_error("Unmodified Apple strlen failed");
        }
    }
    auto warm=r.statistics();
    for (unsigned pass=0;pass<16;++pass) for (unsigned i=0;i<ids.size();++i) {auto s=r.get_state(ids[i]);s.pc=entry;s.x[0]=data_address;s.x[30]=code_address;r.set_state(ids[i],s);check(r.run(ids[i],100000).state.x[0]==i*13+1,"Apple result changed across context switches");}
    auto final=r.statistics();check(final.code_reads==warm.code_reads,"Identical Apple code was retranslated across contexts");
    std::cout<<"{\"kind\":\"unmodified-apple-code\",\"contexts\":8,\"calls\":136,\"jit_instances\":1,\"additional_code_reads_after_warmup\":"<<final.code_reads-warm.code_reads<<",\"passed\":true}\n";return 0;
}
}
int main(int argc,char** argv) {
    try {
        if (argc==4 && std::string(argv[1])=="--memory") return memory_case(std::string(argv[2])=="shared",std::stoul(argv[3]));
        if (argc==3 && std::string(argv[1])=="--apple") return apple_case(argv[2]);
        if (argc==2 && std::string(argv[1])=="--unused-exec-benchmark"){unused_executable_pages(false);return 0;}
        if (argc==2 && std::string(argv[1])=="--code-domain-benchmark"){code_domain_cache_and_guards(false,false);code_domain_cache_and_guards(true,false);return 0;}
        if (argc==2 && std::string(argv[1])=="--unchanged-hooks-benchmark"){unchanged_hook_policy(true);return 0;}
        if (argc==2 && std::string(argv[1])=="--affinity-benchmark"){private_cache_affinity(false,true);private_cache_affinity(true,true);return 0;}
        if (argc!=1) throw std::invalid_argument("Unknown test arguments");
        private_data_and_cache();thread_pointer_isolation();private_code_and_replacement();crossing_page_invalidation();checked_faults_and_lifetimes();budget_and_serialized_callers();code_hook_policy_and_original_step();code_hooks_preserve_exclusive_sequence();native_memory_protection_and_loader_writes();native_self_modifying_stores();self_modifying_exclusive_progress();shared_executable_alias_invalidation();exclusive_shared_host_writer();
        unused_executable_pages();lazy_private_code_and_fault_cache();
        shared_regular_file_atomic_and_faults();
        code_domain_cache_and_guards();shared_executable_alias_invalidation(true);code_domains_clear_exclusive_on_switch();
        unchanged_hook_policy();
        private_cache_affinity();shared_executable_alias_invalidation(true,true);code_domains_clear_exclusive_on_switch(true);
        std::cout<<"{\"kind\":\"cpu-context-harness\",\"groups\":23,\"passed\":true,\"simulator_display_verified\":false}\n";return 0;
    } catch (const std::exception& error) {std::cerr<<error.what()<<'\n';return 1;}
}
