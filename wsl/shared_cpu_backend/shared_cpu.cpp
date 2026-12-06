#include "shared_selector.hpp"
#include "shared_cpu.hpp"
#include "guest_clock.hpp"
#include "file_atomic_guard.hpp"
#include "shared_arm64_isa.hpp"
#include <algorithm>
#include <atomic>
#include <bit>
#include <bitset>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <string_view>
#include <limits>
#include <map>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <unordered_map>
#include <vector>
#include <set>
#include <tuple>
#include <compare>
#include <cerrno>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/uio.h>
#include <unistd.h>
#include <dynarmic/interface/A64/a64.h>
#include <dynarmic/interface/A64/config.h>
#include <dynarmic/interface/exclusive_monitor.h>

namespace macrun::shared {
static_assert(std::endian::native == std::endian::little);
namespace {
using Page = std::array<std::byte,page_size>;
struct CodePage { Page bytes; };
using HookBits=std::array<std::uint64_t,page_size/4/64>;
constexpr std::uint32_t hook_brk=0xd4200000U|(0x7ffdU<<5);
struct SharedKey {
    std::uint64_t device{},inode{},offset{};
    auto operator<=>(const SharedKey&) const = default;
};
struct Mapping {
    std::uint64_t region_id{};
    std::shared_ptr<const CodePage> code;
    std::shared_ptr<const HookBits> hooks;
    std::shared_ptr<const HookBits> steps;
    std::unique_ptr<Page> data;
    std::shared_ptr<void> shared_owner;
    std::byte* shared_bytes{};
    std::optional<SharedKey> shared_key;
    bool physical_writable{},file_backed{},shared_file{};
    bool readable{true},executable{};
    bool writable{},code_unavailable{};
    const std::byte* bytes() const { return shared_bytes ? shared_bytes : data ? data->data() : code->bytes.data(); }
    std::byte* mutable_bytes() const {return shared_bytes ? shared_bytes : data ? data->data() : nullptr;}
};
struct Context { std::uint64_t mutable_block{};std::uint32_t mutable_images{};std::vector<DyldMetadata> metadata;std::vector<std::uint64_t> metadata_hits; bool native_clock{},clock_resume_pending{};std::uint64_t clock_deadline{},clock_poll_ns{1000000}; ContextId id{};std::bitset<8> validated_banks;std::uint64_t next_region{1};bool keys_off{},cache_affinity{};unsigned code_domain{};CpuState state;std::map<std::uint64_t,Mapping> pages;std::set<std::uint64_t> executable_pages;std::vector<CodeHookRange> hook_ranges;std::vector<CodeHookRange> observer_ranges;std::set<std::uint64_t> step_pcs;
    // std::map nodes remain stable across insertion, protection and backing
    // changes. Cache only the node, never permissions or backing pointers.
    // Erasure clears all entries before any node is released. Absent pages
    // are never cached, so a later demand map cannot inherit a stale miss.
    struct Lookup {std::uint64_t base{};const Mapping* mapping{};};
    mutable std::array<Lookup,64> lookup_cache{};
    const Mapping* lookup(std::uint64_t base) const {
        auto& slot=lookup_cache[(base/page_size)%lookup_cache.size()];
        if(slot.mapping && slot.base==base)return slot.mapping;
        auto found=pages.find(base);if(found==pages.end())return nullptr;
        slot={base,&found->second};return slot.mapping;
    }
    void forget_lookups(){lookup_cache={};}
};
void commit_pages(Context& context,std::map<std::uint64_t,Mapping>& pending) {
    // Allocate the index first. A failed allocation must not partially map VA.
    std::set<std::uint64_t> executable;
    for(auto& [address,mapping]:pending)if(mapping.executable)executable.insert(address);
    context.validated_banks.reset();
    context.pages.merge(pending);context.executable_pages.merge(executable);
}
std::atomic<ContextId> next_id{1};
bool valid_range(std::uint64_t address, std::size_t bytes) {
    return bytes && bytes-1 <= std::numeric_limits<std::uint64_t>::max()-address;
}
void page_range(std::uint64_t address, std::size_t bytes) {
    if (address%page_size || bytes%page_size || !valid_range(address,bytes))
        throw std::invalid_argument("Mapping must be a nonempty aligned, nonwrapping page range");
}
std::uint64_t new_region(Context& context) {if(context.next_region==UINT64_MAX)throw std::overflow_error("Region IDs exhausted");return context.next_region++;}
bool accessible(const Context& c, std::uint64_t address, std::size_t bytes, bool write,bool host=false) {
    if (!valid_range(address,bytes)) return false;
    std::size_t offset=0;
    while (offset<bytes) {
        auto at=address+offset, base=at & ~(std::uint64_t(page_size)-1);
        auto* mapping=c.lookup(base);
        if(!mapping)return false;
        if(!host && (write?(!mapping->mutable_bytes() || !mapping->writable):!mapping->readable))return false;
        offset+=std::min(bytes-offset,page_size-std::size_t(at-base));
    }
    return true;
}
bool transfer(Context& c, std::uint64_t address, void* buffer, std::size_t bytes, bool write) {
    auto* out=static_cast<std::byte*>(buffer);std::size_t offset=0;
    while (offset<bytes) {
        auto at=address+offset,base=at & ~(std::uint64_t(page_size)-1);
        const auto* mapped=c.lookup(base);if(!mapped)return false;
        const auto& map=*mapped;auto count=std::min(bytes-offset,page_size-std::size_t(at-base));
        if(map.file_backed){
            // A concurrently truncated file must stop this VM, never SIGBUS
            // the shared CPU process. These self-process transfers return
            // EFAULT/short counts rather than dereferencing an invalid VMA.
            iovec local{out+offset,count};
            iovec remote{const_cast<std::byte*>(map.bytes())+(at-base),count};
            ssize_t copied;
            do{copied=write ? process_vm_writev(getpid(),&local,1,&remote,1,0) : process_vm_readv(getpid(),&local,1,&remote,1,0);}while(copied<0 && errno==EINTR);
            if(copied!=ssize_t(count))return false;
        }else if (write) std::memcpy(map.mutable_bytes()+(at-base),out+offset,count);
        else std::memcpy(out+offset,map.bytes()+(at-base),count);
        offset+=count;
    }
    return true;
}
}
struct Runtime::Impl final : Dynarmic::A64::UserCallbacks {
    GuestClock guest_clock;
    file_atomic::Owner file_fault_owner;
    mutable std::mutex mutex;
    std::unordered_map<ContextId,std::unique_ptr<Context>> contexts;
    std::unordered_map<std::uint64_t,std::vector<std::weak_ptr<const CodePage>>> interned;
    std::unordered_map<std::uint64_t,std::vector<std::weak_ptr<const HookBits>>> interned_hooks;
    using TranslationPage=std::tuple<std::shared_ptr<const CodePage>,std::shared_ptr<const HookBits>,std::shared_ptr<const HookBits>,bool>;
    struct Bank {
        std::unique_ptr<Dynarmic::A64::Jit> jit;
        std::map<std::uint64_t,TranslationPage> code_view;
        Dynarmic::HaltReason last_halt{};
        ContextId owner{},validated_context{};
        unsigned slot{};
        std::uint64_t last_use{};
        unsigned family{};
    };
    using PageOwner=std::pair<ContextId,std::uint64_t>;
    std::map<SharedKey,std::set<PageOwner>> executable_aliases;
    std::set<PageOwner> dirty_code;
    std::unique_ptr<Dynarmic::ExclusiveMonitor> monitor;
    std::array<std::unique_ptr<Bank>,8> banks;
    std::uint64_t bank_clock{};
    Bank* bank{};
    Dynarmic::A64::Jit* jit{};
    Dynarmic::A64::UserConfig jit_config{};
    Context* active{};
    ContextId last_context{};
    bool stepping{};
    std::uint64_t tpidr{},tpidrro{},remaining{},code_reads{},invalidations{},switches{};
    std::optional<StopReason> reason;
    std::uint64_t fault_address{};
    std::uint32_t detail{};
    FaultAccess fault_access{};
    std::uint32_t fault_size{};
    std::uint64_t fault_value{};
    explicit Impl(std::size_t cache_bytes) {
        if (cache_bytes<32*1024*1024 || cache_bytes>1024ULL*1024*1024) throw std::invalid_argument("JIT cache outside reviewed prototype bounds");
        monitor=std::make_unique<Dynarmic::ExclusiveMonitor>(1);
        Dynarmic::A64::UserConfig config{};
        config.callbacks=this;config.global_monitor=monitor.get();config.processor_id=0;
        config.tpidr_el0=&tpidr;config.tpidrro_el0=&tpidrro;
        config.code_cache_size=cache_bytes;config.enable_cycle_counting=true;
        config.check_halt_on_memory_access=true;config.cntfrq_el0=62500000;
        // The initial worker uses checked callbacks. A shared fast page table is a later integration step.
        config.page_table=nullptr;
        jit_config=config;select_bank(0);
    }
    void select_bank(unsigned domain) {
        if(domain>=banks.size())throw std::invalid_argument("Code domain outside bounded cache pool");
        if(!banks[domain]){
            auto pending=std::make_unique<Bank>();pending->slot=domain;
            pending->jit=std::make_unique<Dynarmic::A64::Jit>(jit_config);
            banks[domain]=std::move(pending);
        }
        bank=banks[domain].get();jit=bank->jit.get();
    }
    void select_context_bank(const Context& c) {
        unsigned selected=c.code_domain;
        if(c.cache_affinity){
            selected=unsigned(banks.size());
            for(unsigned i=2;i<banks.size();++i)if(banks[i] && banks[i]->owner==c.id){selected=i;break;}
            if(selected==banks.size())for(unsigned i=2;i<banks.size();++i)if(banks[i] && !banks[i]->owner && banks[i]->family==c.code_domain){selected=i;break;}
            if(selected==banks.size())for(unsigned i=2;i<banks.size();++i)if(!banks[i]){selected=i;break;}
            if(selected==banks.size())for(unsigned i=2;i<banks.size();++i)if(!banks[i]->owner){selected=i;break;}
            if(selected==banks.size()){
                selected=2;
                for(unsigned i=3;i<banks.size();++i)if(banks[i]->last_use<banks[selected]->last_use)selected=i;
            }
        }
        select_bank(selected);
        if(c.cache_affinity){bank->owner=c.id;bank->family=c.code_domain;bank->last_use=++bank_clock;}
    }
    Context& context(ContextId id) const {
        auto it=contexts.find(id);if (it==contexts.end()) throw std::invalid_argument("Unknown or retired context");return *it->second;
    }
    std::shared_ptr<const CodePage> intern(const Page& bytes) {
        std::uint64_t hash=1469598103934665603ULL;
        for (auto byte:bytes) { hash^=std::to_integer<unsigned char>(byte);hash*=1099511628211ULL; }
        auto& bucket=interned[hash];
        for (auto it=bucket.begin();it!=bucket.end();) {
            auto page=it->lock();if (!page) {it=bucket.erase(it);continue;}
            // Hashes only select a bucket. Exact bytes decide whether code may be shared.
            if (page->bytes==bytes) return page;
            ++it;
        }
        auto page=std::make_shared<const CodePage>(CodePage{bytes});bucket.push_back(page);return page;
    }
    std::shared_ptr<const HookBits> hooks_for_page(const Context& context,std::uint64_t address) {
        HookBits bits{};bool any=false;const auto end=address+page_size-4;
        auto first=std::lower_bound(context.hook_ranges.begin(),context.hook_ranges.end(),address,[](const CodeHookRange& range,std::uint64_t at){return range.end<at;});
        for(auto it=first;it!=context.hook_ranges.end() && it->begin<=end;++it) {
            auto low=(std::max(address,it->begin)-address)/4,high=(std::min(end,it->end)-address)/4;
            for(auto index=low;index<=high;++index) bits[index/64]|=std::uint64_t(1)<<(index%64);
            any=true;
        }
        if(!any)return {};
        return intern_bits(bits);
    }
    std::shared_ptr<const HookBits> intern_bits(const HookBits& bits) {
        if(std::all_of(bits.begin(),bits.end(),[](auto word){return word==0;}))return {};
        std::uint64_t hash=1469598103934665603ULL;
        for(auto word:bits){hash^=word;hash*=1099511628211ULL;}
        auto& bucket=interned_hooks[hash];
        for(auto it=bucket.begin();it!=bucket.end();) {
            auto policy=it->lock();if(!policy){it=bucket.erase(it);continue;}
            if(*policy==bits)return policy;
            ++it;
        }
        auto policy=std::make_shared<const HookBits>(bits);bucket.push_back(policy);return policy;
    }
    std::shared_ptr<const HookBits> steps_for_page(const Context& context,std::uint64_t address) {
        HookBits bits{};
        for(auto it=context.step_pcs.lower_bound(address);it!=context.step_pcs.end() && *it-address<page_size;++it){auto index=(*it-address)/4;bits[index/64]|=std::uint64_t(1)<<(index%64);}
        return intern_bits(bits);
    }
    static bool bit_at(const std::shared_ptr<const HookBits>& bits,std::uint64_t address) {
        auto index=(address%page_size)/4;return bits && ((*bits)[index/64]&(std::uint64_t(1)<<(index%64)));
    }
    static bool hooked(const Mapping& mapping,std::uint64_t address) {
        return bit_at(mapping.hooks,address);
    }
    void add_alias(const Context& c,std::uint64_t address,const Mapping& mapping) {
        if(mapping.shared_key && mapping.executable && mapping.code)executable_aliases[*mapping.shared_key].emplace(c.id,address);
    }
    void remove_alias(const Context& c,std::uint64_t address,const Mapping& mapping) {
        if(mapping.shared_key){auto found=executable_aliases.find(*mapping.shared_key);if(found!=executable_aliases.end()){found->second.erase({c.id,address});if(found->second.empty())executable_aliases.erase(found);}}
        dirty_code.erase({c.id,address});
    }
    TranslationPage translation_page(Context& c,std::uint64_t address) {
        auto found=c.pages.find(address);
        // A failed instruction fetch is also cached by Dynarmic. Keep its
        // sentinel until a mapping/execute-permission change invalidates it.
        if(found==c.pages.end() || !found->second.executable)return {};
        auto& mapping=found->second;
        if(!mapping.code){
            Page bytes;
            if(!transfer(c,address,bytes.data(),page_size,false)){
                mapping.code_unavailable=true;return {};
            }
            mapping.code_unavailable=false;mapping.code=intern(bytes);add_alias(c,address,mapping);
        }
        return {mapping.code,mapping.hooks,mapping.steps,c.keys_off};
    }
    bool translated_target(const Context& c,std::uint64_t address,std::size_t bytes) const {
        const auto last=(address+bytes-1)&~std::uint64_t(page_size-1);
        for(auto base=address&~std::uint64_t(page_size-1);;base+=page_size){const auto* checked=c.lookup(base);if(!checked)throw std::out_of_range("Validated write page disappeared");const auto& mapping=*checked;
            if(mapping.executable && mapping.code)return true;
            if(mapping.shared_key){auto aliases=executable_aliases.find(*mapping.shared_key);if(aliases!=executable_aliases.end() && !aliases->second.empty())return true;}
            if(base==last)break;
        }
        return false;
    }
    void note_write(const Context& c,std::uint64_t address,std::size_t bytes) {
        const auto last=(address+bytes-1)&~std::uint64_t(page_size-1);
        for(auto base=address&~std::uint64_t(page_size-1);;base+=page_size){const auto* checked=c.lookup(base);if(!checked)throw std::out_of_range("Validated write page disappeared");const auto& mapping=*checked;
            if(mapping.code || mapping.code_unavailable)dirty_code.emplace(c.id,base);
            if(mapping.shared_key){auto aliases=executable_aliases.find(*mapping.shared_key);if(aliases!=executable_aliases.end())dirty_code.insert(aliases->second.begin(),aliases->second.end());}
            if(base==last)break;
        }
    }
    void refresh_dirty() {
        for(auto [id,address]:dirty_code){auto owner=contexts.find(id);if(owner==contexts.end())continue;auto found=owner->second->pages.find(address);if(found==owner->second->pages.end() || (!found->second.code && !found->second.code_unavailable))continue;
            owner->second->validated_banks.reset();
            Page bytes;
            if(transfer(*owner->second,address,bytes.data(),page_size,false)){
                found->second.code=intern(bytes);found->second.code_unavailable=false;
            }else{
                // Keep the real unavailable-code state on this mapping. Other
                // VMs must not inherit its fault through the global dirty set.
                found->second.code.reset();found->second.code_unavailable=true;
            }
        }
        dirty_code.clear();
    }
    void host_writable(Mapping& mapping) {
        if(!mapping.mutable_bytes()){mapping.data=std::make_unique<Page>();std::memcpy(mapping.data->data(),mapping.code->bytes.data(),page_size);}
        if(mapping.file_backed && !mapping.physical_writable)throw std::invalid_argument("Regular-file backing is not writable");
        if(mapping.shared_bytes && !mapping.physical_writable){if(mprotect(mapping.shared_bytes,page_size,PROT_READ|PROT_WRITE))throw std::invalid_argument("Shared backing is not host-writable");mapping.physical_writable=true;}
    }
    void host_write_boundary() {jit->ClearExclusiveState();last_context=0;}
    void halt(StopReason value,std::uint64_t address=0,std::uint32_t info=0,FaultAccess access=FaultAccess::none,std::uint32_t width=0,std::uint64_t stored=0) {
        if (!reason) { reason=value;fault_address=address;detail=info;fault_access=access;fault_size=width;fault_value=stored; }
        // Dynarmic's precise memory-access exit is keyed to MemoryAbort.
        // A generic user halt can commit the callback's placeholder result.
        jit->HaltExecution(value==StopReason::memory_fault || (value==StopReason::self_modifying_step && access==FaultAccess::write) ? Dynarmic::HaltReason::MemoryAbort : Dynarmic::HaltReason::UserDefined1);
    }
    static std::uint64_t data_address(std::uint64_t address) {
        // XNU sets TBI0 for user data. Bit 55 selects the translation regime;
        // retain upper-regime addresses and leave the fetch path alone.
        constexpr auto regime_bit=std::uint64_t{1}<<55;
        constexpr auto data_mask=(regime_bit<<1)-1;
        return address & regime_bit ? address : address & data_mask;
    }
    template<class T> T load(std::uint64_t address) {
        address=data_address(address);
        T value{};
        if (!active || !accessible(*active,address,sizeof(T),false)) {halt(StopReason::memory_fault,address,active&&accessible(*active,address,sizeof(T),false,true)?1:0,FaultAccess::read,sizeof(T));return value;}
        if(!transfer(*active,address,&value,sizeof(T),false))halt(StopReason::memory_fault,address,2,FaultAccess::read,sizeof(T));
        return value;
    }
    template<class T> void store(std::uint64_t address,T value) {
        address=data_address(address);
        std::uint64_t bits=0;std::memcpy(&bits,&value,std::min(sizeof(T),sizeof(bits)));
        if (!active || !accessible(*active,address,sizeof(T),true)) {halt(StopReason::memory_fault,address,active&&accessible(*active,address,sizeof(T),false,true)?1:0,FaultAccess::write,sizeof(T),bits);return;}
        if(!stepping && translated_target(*active,address,sizeof(T))){halt(StopReason::self_modifying_step,address,0,FaultAccess::write,sizeof(T),bits);return;}
        note_write(*active,address,sizeof(T));
        if(!transfer(*active,address,&value,sizeof(T),true))halt(StopReason::memory_fault,address,2,FaultAccess::write,sizeof(T),bits);
    }
    template<class T> bool exclusive(std::uint64_t address,T value,T expected) {
        address=data_address(address);
        std::uint64_t bits=0;std::memcpy(&bits,&value,std::min(sizeof(T),sizeof(bits)));
        if (!active || !accessible(*active,address,sizeof(T),true)) {halt(StopReason::memory_fault,address,active&&accessible(*active,address,sizeof(T),false,true)?1:0,FaultAccess::write,sizeof(T),bits);return false;}
        if(address%sizeof(T)){halt(StopReason::unsupported_instruction,address,0xa1100000U|sizeof(T));return false;}
        auto& mapping=active->pages.at(address&~std::uint64_t(page_size-1));
        if(mapping.file_backed){
            // A library fallback may hold an internal lock across its memory
            // access. Never longjmp out of that lock on a file fault.
            if constexpr(sizeof(T)>8){if(!__atomic_is_lock_free(sizeof(T),mapping.mutable_bytes()+address%page_size)){halt(StopReason::unsupported_instruction,address,0xa1100000U|sizeof(T));return false;}}
            bool exchanged=false;
            auto* pointer=reinterpret_cast<T*>(mapping.mutable_bytes()+address%page_size);
            if(!file_atomic::compare_exchange(pointer,value,expected,exchanged)){
                halt(StopReason::memory_fault,address,2,FaultAccess::write,sizeof(T),bits);return false;
            }
            if(exchanged)note_write(*active,address,sizeof(T));
            return exchanged;
        }
        auto* pointer=reinterpret_cast<T*>(mapping.mutable_bytes()+address%page_size);
        T actual{};__atomic_load(pointer,&actual,__ATOMIC_SEQ_CST);if(actual!=expected)return false;
        if(!stepping && translated_target(*active,address,sizeof(T))){halt(StopReason::self_modifying_step,address,0,FaultAccess::write,sizeof(T),bits);return false;}
        note_write(*active,address,sizeof(T));
        return __atomic_compare_exchange(pointer,&expected,&value,false,__ATOMIC_SEQ_CST,__ATOMIC_SEQ_CST);
    }
    std::optional<std::uint32_t> MemoryReadCode(std::uint64_t address) override {
        ++code_reads;
        if(active){const auto base=address&~std::uint64_t(page_size-1);bank->code_view[base]=translation_page(*active,base);}
        auto page=active ? active->pages.find(address & ~(std::uint64_t(page_size)-1)) : std::map<std::uint64_t,Mapping>::iterator{};
        if (!active || page==active->pages.end() || !page->second.executable || address%4) return std::nullopt;
        if(!page->second.code)return std::nullopt;
        if(!stepping && (hooked(page->second,address)||bit_at(page->second.steps,address))) return hook_brk;
        std::uint32_t word;std::memcpy(&word,page->second.code->bytes.data()+(address%page_size),4);return active->keys_off?isa::keys_off(word):word;
    }
    std::uint8_t MemoryRead8(std::uint64_t a) override {return load<std::uint8_t>(a);}
    std::uint16_t MemoryRead16(std::uint64_t a) override {return load<std::uint16_t>(a);}
    std::uint32_t MemoryRead32(std::uint64_t a) override {return load<std::uint32_t>(a);}
    std::uint64_t MemoryRead64(std::uint64_t a) override {return load<std::uint64_t>(a);}
    Dynarmic::A64::Vector MemoryRead128(std::uint64_t a) override {return load<Vector>(a);}
    void MemoryWrite8(std::uint64_t a,std::uint8_t v) override {store(a,v);}
    void MemoryWrite16(std::uint64_t a,std::uint16_t v) override {store(a,v);}
    void MemoryWrite32(std::uint64_t a,std::uint32_t v) override {store(a,v);}
    void MemoryWrite64(std::uint64_t a,std::uint64_t v) override {store(a,v);}
    void MemoryWrite128(std::uint64_t a,Dynarmic::A64::Vector v) override {store(a,v);}
    bool MemoryWriteExclusive8(std::uint64_t a,std::uint8_t v,std::uint8_t e) override {return exclusive(a,v,e);}
    bool MemoryWriteExclusive16(std::uint64_t a,std::uint16_t v,std::uint16_t e) override {return exclusive(a,v,e);}
    bool MemoryWriteExclusive32(std::uint64_t a,std::uint32_t v,std::uint32_t e) override {return exclusive(a,v,e);}
    bool MemoryWriteExclusive64(std::uint64_t a,std::uint64_t v,std::uint64_t e) override {return exclusive(a,v,e);}
    bool MemoryWriteExclusive128(std::uint64_t a,Dynarmic::A64::Vector v,Dynarmic::A64::Vector e) override {return exclusive(a,v,e);}
    bool IsReadOnlyMemory(std::uint64_t) override {return false;}
    void InterpreterFallback(std::uint64_t pc,std::size_t) override {
        // Large signed LDRA offsets cannot be represented by a single normal
        // LDR rewrite. Execute the same keys-off load with precise fault and
        // writeback ordering, leaving every other unknown instruction guarded.
        if(active && active->keys_off && accessible(*active,pc,4,false,true)){
            std::uint32_t word{};transfer(*active,pc,&word,4,false);
            if((word&0xff200400U)==0xf8200400U){
                auto target=word&31,base=(word>>5)&31,writeback=(word>>11)&1;
                if(!writeback || base!=target || base==31){
                    std::int64_t immediate=(((word>>22)&1)<<9)|((word>>12)&0x1ff);if(immediate&0x200)immediate-=0x400;
                    auto address=(base==31?jit->GetSP():jit->GetRegister(base))+std::uint64_t(immediate*8);
                    jit->SetPC(pc);auto value=load<std::uint64_t>(address);
                    if(reason)return;
                    if(writeback){if(base==31)jit->SetSP(address);else jit->SetRegister(base,address);}
                    if(target!=31)jit->SetRegister(target,value);
                    jit->SetPC(pc+4);halt(StopReason::interpreted_instruction,pc);return;
                }
            }
        }
        halt(StopReason::unsupported_instruction,pc);
    }
    void CallSVC(std::uint32_t immediate) override {
        // This translator reserves values above the architectural SVC range
        // for PACGA, and has already executed its architectural PC advance.
        if(immediate>=0x10000U && immediate<=0x17fffU){
            auto target=(immediate>>10)&31,left=(immediate>>5)&31,right=immediate&31;
            if(target!=31)jit->SetRegister(target,isa::pacga(left==31?0:jit->GetRegister(left),right==31?jit->GetSP():jit->GetRegister(right)));
            return;
        }
        // Same two machine-dependent clocks as the existing native helper.
        // Return the run clock; explicit debugger pauses freeze it for all tasks.
        // The first/expired read goes to the unchanged host kernel/poll path.
        if(active && active->native_clock && !stepping && immediate==0x80U &&
                (jit->GetRegister(16)==0xfffffffdULL || jit->GetRegister(16)==0xfffffffcULL)){
            const auto now=guest_clock.now();
            if(active->clock_deadline && now<active->clock_deadline){
                // Mach ticks as guest_clock.py gives them: Apple silicon's 24 MHz (ns*3/125) unless LUMENWING_NS_MACH_TICKS=1.
                static const bool ns_ticks=[]{const char* v=std::getenv("LUMENWING_NS_MACH_TICKS");return v && std::string_view(v)=="1";}();
                jit->SetRegister(0,ns_ticks?now:now/125*3+now%125*3/125);return;
            }
            active->clock_resume_pending=true;
        }
        halt(StopReason::supervisor_call,0,immediate);
    }
    bool metadata_answer(std::uint64_t pc) {
        if(!active || stepping)return false;
        const auto found=std::find_if(active->metadata.begin(),active->metadata.end(),[pc](const auto& record){return record.address==pc;});
        if(found==active->metadata.end() || !found->enabled)return false;
        // Never consume an added observer or an emu_start until boundary.
        std::size_t observers=0;
        for(const auto& range:active->observer_ranges)if(range.begin>range.end || (range.begin<=pc && pc<=range.end))++observers;
        if(observers!=1 || !accessible(*active,pc,4,false,true))return false;
        std::uint32_t actual{};
        if(!transfer(*active,pc,&actual,4,false) || actual!=found->instruction)return false;
        const auto a=jit->GetRegister(0),b=jit->GetRegister(1);auto result=found->value;
        switch(found->kind){
            case 0:break;
            case 1:result=std::uint32_t(a);break;
            case 2:{const auto platform=std::uint32_t(a);result=platform==7 || platform==8 || platform==9 || platform==12;break;}
            case 3:result=std::uint32_t(a)==0xffffffffU ? found->auxiliary>=a>>32 : std::uint32_t(found->value)==std::uint32_t(a) && found->value>>32>=a>>32;break;
            case 4:result=std::uint32_t(a)==std::uint32_t(b) && a>>32>=b>>32;break;
            case 6:{
                if(!active->mutable_block || a!=active->mutable_block || std::uint32_t(b)>=active->mutable_images)return false;
                result=0;break;
            }
            case 5:{
                auto read=[&](std::uint64_t at,void* out,std::size_t bytes){at=data_address(at);return accessible(*active,at,bytes,false) && transfer(*active,at,out,bytes,false);};
                if(!macrun_selector::lookup(read,found->value,a,result))return false;
                break;
            }
            default:return false;
        }
        ++active->metadata_hits[std::size_t(found-active->metadata.begin())];
        jit->SetRegister(0,result);jit->SetPC(jit->GetRegister(30));return true;
    }
    void ExceptionRaised(std::uint64_t pc,Dynarmic::A64::Exception exception) override {
        jit->SetPC(pc);
        if(exception==Dynarmic::A64::Exception::Breakpoint && active && !stepping) {
            auto page=active->pages.find(pc&~std::uint64_t(page_size-1));
            if(page!=active->pages.end() && page->second.code && hooked(page->second,pc)){if(metadata_answer(pc))return;halt(StopReason::code_hook,pc);return;}
            if(page!=active->pages.end() && page->second.code && bit_at(page->second.steps,pc)){halt(StopReason::self_modifying_step,pc);return;}
        }
        if(exception==Dynarmic::A64::Exception::NoExecuteFault){
            std::uint32_t detail=active&&accessible(*active,pc,4,false,true)?1:0;
            if(active){auto page=active->pages.find(pc&~std::uint64_t(page_size-1));
                if(page!=active->pages.end() && page->second.executable && page->second.code_unavailable)detail=2;}
            halt(StopReason::memory_fault,pc,detail,FaultAccess::execute,4);
        }
        else halt(StopReason::cpu_exception,pc,static_cast<std::uint32_t>(exception));
    }
    void AddTicks(std::uint64_t ticks) override {remaining=ticks>=remaining ? 0 : remaining-ticks;}
    std::uint64_t GetTicksRemaining() override {return remaining;}
    std::uint64_t GetCNTPCT() override {
        const auto ns=guest_clock.now();
        return std::uint64_t(ns/16); // 62.5 MHz, matching the advertised counter frequency.
    }
    void load_state(const CpuState& s) {
        jit->SetRegisters(s.x);jit->SetVectors(s.q);jit->SetSP(s.sp);jit->SetPC(s.pc);
        jit->SetPstate(s.pstate);jit->SetFpcr(s.fpcr);jit->SetFpsr(s.fpsr);tpidr=s.tpidr;tpidrro=s.tpidrro;
    }
    CpuState save_state() const {
        CpuState s;s.x=jit->GetRegisters();s.q=jit->GetVectors();s.sp=jit->GetSP();s.pc=jit->GetPC();
        s.pstate=jit->GetPstate();s.fpcr=jit->GetFpcr();s.fpsr=jit->GetFpsr();s.tpidr=tpidr;s.tpidrro=tpidrro;return s;
    }
    void select_code(Context& c) {
        // A bank can retain a validation only for the same live context and
        // unchanged code/policy. Every mapping, alias write, hook, keys-off
        // and self-modifying-step mutation clears that context's bank bits.
        // Switching contexts always performs the original exact comparison.
        if(bank->validated_context==c.id && c.validated_banks.test(bank->slot))return;
        // Only pages read by the translator can have cached instructions.
        // Unvisited executable VA must not cause range invalidations or a
        // complete executable-map rebuild on every syscall/context entry.
        // Compare exact interned bytes and every translation policy before
        // reusing a cached block in another private address space.
        for(auto it=bank->code_view.begin();it!=bank->code_view.end();){
            if(translation_page(c,it->first)!=it->second){
                jit->InvalidateCacheRange(it->first,page_size);++invalidations;
                it=bank->code_view.erase(it);
            }else ++it;
        }
        bank->validated_context=c.id;c.validated_banks.set(bank->slot);
    }
};
Runtime::Runtime(std::size_t bytes):impl_(std::make_unique<Impl>(bytes)) {}
Runtime::~Runtime()=default;
void Runtime::attach_guest_clock(int fd){std::lock_guard lock(impl_->mutex);if(!impl_->contexts.empty())throw std::invalid_argument("Attach debugger clock before creating contexts");impl_->guest_clock.attach(fd);}
ContextId Runtime::create_context() {
    std::lock_guard lock(impl_->mutex);auto id=next_id.load();
    do {if (id==std::numeric_limits<ContextId>::max()) throw std::overflow_error("Context IDs exhausted");}
    while (!next_id.compare_exchange_weak(id,id+1));
    auto context=std::make_unique<Context>();context->id=id;impl_->contexts.emplace(id,std::move(context));return id;
}
void Runtime::destroy_context(ContextId id) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);for(auto& [address,mapping]:c.pages)impl_->remove_alias(c,address,mapping);
    for(unsigned i=2;i<impl_->banks.size();++i)if(impl_->banks[i] && impl_->banks[i]->owner==id)impl_->banks[i]->owner=0;
    impl_->contexts.erase(id);
}
void Runtime::map_code(ContextId id,std::uint64_t address,std::span<const std::byte> bytes) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes.size());auto& c=impl_->context(id);
    for (std::size_t i=0;i<bytes.size();i+=page_size) if (c.pages.contains(address+i)) throw std::invalid_argument("Mapping overlaps an existing page");
    std::map<std::uint64_t,Mapping> pending;
    auto region=new_region(c);
    for (std::size_t i=0;i<bytes.size();i+=page_size) {Page p;std::memcpy(p.data(),bytes.data()+i,page_size);Mapping m;m.region_id=region;m.code=impl_->intern(p);m.executable=true;m.hooks=impl_->hooks_for_page(c,address+i);m.steps=impl_->steps_for_page(c,address+i);pending.emplace(address+i,std::move(m));}
    commit_pages(c,pending);
}
void Runtime::replace_code_page(ContextId id,std::uint64_t address,std::span<const std::byte> bytes) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes.size());if (bytes.size()!=page_size) throw std::invalid_argument("Replace exactly one executable page");
    auto& c=impl_->context(id);auto it=c.pages.find(address);if (it==c.pages.end() || !it->second.code || !it->second.executable) throw std::invalid_argument("No executable page to replace");
    impl_->host_write_boundary();c.validated_banks.reset();
    if(it->second.mutable_bytes()){impl_->host_writable(it->second);impl_->note_write(c,address,page_size);if(!transfer(c,address,const_cast<std::byte*>(bytes.data()),page_size,true))throw std::runtime_error("Shared file page is unavailable; guest SIGBUS delivery is not implemented");impl_->refresh_dirty();}
    else {Page page;std::memcpy(page.data(),bytes.data(),page_size);it->second.code=impl_->intern(page);}
}
void Runtime::map_data(ContextId id,std::uint64_t address,std::span<const std::byte> bytes,bool writable) {
    map_memory(id,address,bytes,writable?3:1);
}
void Runtime::map_memory(ContextId id,std::uint64_t address,std::span<const std::byte> bytes,std::uint32_t protection) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes.size());auto& c=impl_->context(id);
    if(protection&~7U)throw std::invalid_argument("Invalid guest page protection");
    for (std::size_t i=0;i<bytes.size();i+=page_size) if (c.pages.contains(address+i)) throw std::invalid_argument("Mapping overlaps an existing page");
    std::map<std::uint64_t,Mapping> pending;
    auto region=new_region(c);
    for (std::size_t i=0;i<bytes.size();i+=page_size) {Mapping m;m.region_id=region;m.data=std::make_unique<Page>();m.readable=protection&1;m.writable=protection&2;m.executable=protection&4;m.hooks=impl_->hooks_for_page(c,address+i);m.steps=impl_->steps_for_page(c,address+i);std::memcpy(m.data->data(),bytes.data()+i,page_size);pending.emplace(address+i,std::move(m));}
    commit_pages(c,pending);
}
void Runtime::map_shared_data(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,bool writable) {
    map_shared_memory(id,address,fd,offset,bytes,writable?3:1);
}
void Runtime::map_shared_memory(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes);auto& c=impl_->context(id);
    if(protection&~7U)throw std::invalid_argument("Invalid guest page protection");
    if(offset%page_size || offset>std::uint64_t(std::numeric_limits<off_t>::max()) || bytes>std::uint64_t(std::numeric_limits<off_t>::max())-offset)
        throw std::invalid_argument("Invalid shared-file offset or length");
    // Pin a descriptor before validation. Size seals prevent a client from
    // truncating memory underneath native execution and causing host SIGBUS.
    int owned=fcntl(fd,F_DUPFD_CLOEXEC,0);
    if(owned<0) throw std::invalid_argument("Invalid shared memory descriptor");
    struct CloseFd {int fd;~CloseFd(){close(fd);}} close_fd{owned};
    struct stat info{};int seals=fcntl(owned,F_GET_SEALS);
    if(fstat(owned,&info) || !S_ISREG(info.st_mode) || info.st_size<0 || seals<0 ||
       (seals&(F_SEAL_SHRINK|F_SEAL_GROW))!=(F_SEAL_SHRINK|F_SEAL_GROW) || offset+bytes>std::uint64_t(info.st_size))
        throw std::invalid_argument("Shared memory requires a size-sealed memfd and in-file bounds");
    for(std::size_t i=0;i<bytes;i+=page_size) if(c.pages.contains(address+i)) throw std::invalid_argument("Mapping overlaps an existing page");
    bool physical_writable=(fcntl(owned,F_GETFL)&O_ACCMODE)!=O_RDONLY && !(seals&F_SEAL_WRITE);
    void* mapped=mmap(nullptr,bytes,PROT_READ|(physical_writable?PROT_WRITE:0),MAP_SHARED,owned,static_cast<off_t>(offset));
    if(mapped==MAP_FAILED && physical_writable && !(protection&2)){physical_writable=false;mapped=mmap(nullptr,bytes,PROT_READ,MAP_SHARED,owned,static_cast<off_t>(offset));}
    if(mapped==MAP_FAILED) throw std::runtime_error("Shared memory mmap failed");
    std::shared_ptr<void> owner(mapped,[bytes](void* p){munmap(p,bytes);});
    if((protection&2) && !physical_writable)throw std::invalid_argument("Guest writable mapping requires a writable backing");
    std::map<std::uint64_t,Mapping> pending;
    auto region=new_region(c);
    for(std::size_t i=0;i<bytes;i+=page_size) {Mapping mapping;mapping.region_id=region;mapping.shared_owner=owner;mapping.shared_bytes=static_cast<std::byte*>(mapped)+i;mapping.shared_key=SharedKey{std::uint64_t(info.st_dev),std::uint64_t(info.st_ino),offset+i};mapping.physical_writable=physical_writable;mapping.readable=protection&1;mapping.writable=protection&2;mapping.executable=protection&4;mapping.hooks=impl_->hooks_for_page(c,address+i);mapping.steps=impl_->steps_for_page(c,address+i);pending.emplace(address+i,std::move(mapping));}
    commit_pages(c,pending);
}
void Runtime::map_shared_file(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes);auto& c=impl_->context(id);
    if(protection&~3U)throw std::invalid_argument("Shared regular-file executable pages are not implemented");
    if(offset%page_size || offset>std::uint64_t(INT64_MAX) || bytes>std::uint64_t(INT64_MAX)-offset)throw std::invalid_argument("Shared file offset overflow/alignment");
    int owned=fcntl(fd,F_DUPFD_CLOEXEC,0);if(owned<0)throw std::invalid_argument("Invalid shared file descriptor");
    struct Close{int fd;~Close(){close(fd);}} close_fd{owned};struct stat info{};
    int access=fcntl(owned,F_GETFL);bool writable=access>=0 && (access&O_ACCMODE)==O_RDWR;
    if(fstat(owned,&info) || !S_ISREG(info.st_mode) || info.st_size<=0 || access<0 || (access&O_ACCMODE)==O_WRONLY || offset>=std::uint64_t(info.st_size) || offset+bytes>((std::uint64_t(info.st_size)+page_size-1)&~std::uint64_t(page_size-1)))throw std::invalid_argument("Shared regular-file bounds/type/access are invalid");
    if((protection&2) && !writable)throw std::invalid_argument("Writable shared file requires a read-write descriptor");
    for(std::size_t i=0;i<bytes;i+=page_size)if(c.pages.contains(address+i))throw std::invalid_argument("Mapping overlaps an existing page");
    void* mapped=mmap(nullptr,bytes,PROT_READ|(writable?PROT_WRITE:0),MAP_SHARED,owned,static_cast<off_t>(offset));
    if(mapped==MAP_FAILED)throw std::runtime_error("Cannot map shared regular file");
    std::shared_ptr<void> owner(mapped,[bytes](void* pointer){munmap(pointer,bytes);});
    std::map<std::uint64_t,Mapping> pending;auto region=new_region(c);
    for(std::size_t i=0;i<bytes;i+=page_size){Mapping mapping;mapping.region_id=region;mapping.shared_owner=owner;mapping.shared_bytes=static_cast<std::byte*>(mapped)+i;mapping.file_backed=true;mapping.shared_file=true;mapping.shared_key=SharedKey{std::uint64_t(info.st_dev),std::uint64_t(info.st_ino),offset+i};mapping.physical_writable=writable;mapping.readable=protection&1;mapping.writable=protection&2;pending.emplace(address+i,std::move(mapping));}
    commit_pages(c,pending);
}
void Runtime::map_private_file(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes);auto& c=impl_->context(id);
    if(protection&~7U)throw std::invalid_argument("Invalid guest page protection");
    if(offset%page_size || offset>std::uint64_t(std::numeric_limits<off_t>::max()) || bytes>std::uint64_t(std::numeric_limits<off_t>::max())-offset)
        throw std::invalid_argument("Invalid private file range");
    struct stat info{};
    if(fstat(fd,&info) || !S_ISREG(info.st_mode) || info.st_size<0 || offset>std::uint64_t(info.st_size) || bytes>std::uint64_t(info.st_size)-offset)
        throw std::invalid_argument("Private file mapping exceeds a regular file");
    for(std::size_t i=0;i<bytes;i+=page_size)if(c.pages.contains(address+i))throw std::invalid_argument("Mapping overlaps an existing page");
    // The sender's descriptor may close after this call: mmap owns its reference.
    // Physical host writes are COW even when the guest mapping is read-only.
    auto* mapped=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_NORESERVE,fd,offset);
    if(mapped==MAP_FAILED)throw std::runtime_error("Cannot map private file backing");
    std::shared_ptr<void> owner(mapped,[bytes](void* pointer){munmap(pointer,bytes);});
    std::map<std::uint64_t,Mapping> pending;auto region=new_region(c);
    for(std::size_t i=0;i<bytes;i+=page_size){Mapping mapping;mapping.region_id=region;mapping.shared_owner=owner;mapping.shared_bytes=static_cast<std::byte*>(mapped)+i;mapping.file_backed=true;mapping.physical_writable=true;mapping.readable=protection&1;mapping.writable=protection&2;mapping.executable=protection&4;mapping.hooks=impl_->hooks_for_page(c,address+i);mapping.steps=impl_->steps_for_page(c,address+i);pending.emplace(address+i,std::move(mapping));}
    // No shared-key alias: separate MAP_PRIVATE views must never share COW writes.
    commit_pages(c,pending);
}
void Runtime::unmap(ContextId id,std::uint64_t address,std::size_t bytes) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes);auto& c=impl_->context(id);
    for (std::size_t i=0;i<bytes;i+=page_size) if (!c.pages.contains(address+i)) throw std::invalid_argument("Unmap includes an absent page");
    impl_->host_write_boundary();c.validated_banks.reset();c.forget_lookups();
    for (std::size_t i=0;i<bytes;i+=page_size){impl_->remove_alias(c,address+i,c.pages.at(address+i));c.executable_pages.erase(address+i);c.pages.erase(address+i);}
    auto first=c.step_pcs.lower_bound(address);while(first!=c.step_pcs.end() && *first-address<bytes)first=c.step_pcs.erase(first);
}
void Runtime::protect_memory(ContextId id,std::uint64_t address,std::size_t bytes,std::uint32_t protection) {
    std::lock_guard lock(impl_->mutex);page_range(address,bytes);auto& c=impl_->context(id);
    if(protection&~7U)throw std::invalid_argument("Invalid guest page protection");
    if(!accessible(c,address,bytes,false,true))throw std::invalid_argument("Protect includes an absent page");
    for(std::size_t i=0;i<bytes;i+=page_size){auto& mapping=c.pages.at(address+i);if(mapping.shared_file && ((protection&4) || ((protection&2) && !mapping.physical_writable)))throw std::invalid_argument("Shared regular-file requested protection is unavailable");}
    std::set<std::uint64_t> executable;
    if(protection&4)for(std::size_t i=0;i<bytes;i+=page_size)if(!c.executable_pages.contains(address+i))executable.insert(address+i);
    impl_->host_write_boundary();c.validated_banks.reset();
    if(protection&2)for(std::size_t i=0;i<bytes;i+=page_size)impl_->host_writable(c.pages.at(address+i));
    c.executable_pages.merge(executable);
    std::uint64_t previous_region=0,current_region=0;
    for(std::size_t i=0;i<bytes;i+=page_size){auto& mapping=c.pages.at(address+i);auto original_region=mapping.region_id;if(original_region!=previous_region){previous_region=original_region;current_region=new_region(c);}mapping.region_id=current_region;impl_->remove_alias(c,address+i,mapping);mapping.readable=protection&1;mapping.writable=protection&2;mapping.executable=protection&4;
        if(mapping.code && mapping.mutable_bytes()){
            Page page;
            if(transfer(c,address+i,page.data(),page_size,false)){
                mapping.code=impl_->intern(page);mapping.code_unavailable=false;
            }else{mapping.code.reset();mapping.code_unavailable=true;}
        }
        if(!mapping.executable)c.executable_pages.erase(address+i);
        mapping.hooks=impl_->hooks_for_page(c,address+i);mapping.steps=impl_->steps_for_page(c,address+i);impl_->add_alias(c,address+i,mapping);
    }
}
void Runtime::write_data(ContextId id,std::uint64_t address,std::span<const std::byte> bytes) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if (!accessible(c,address,bytes.size(),true)) throw std::invalid_argument("Host write outside writable guest data");
    impl_->host_write_boundary();
    impl_->note_write(c,address,bytes.size());if(!transfer(c,address,const_cast<std::byte*>(bytes.data()),bytes.size(),true))throw std::runtime_error("Shared file page is unavailable; guest SIGBUS delivery is not implemented");impl_->refresh_dirty();
}
void Runtime::write_memory(ContextId id,std::uint64_t address,std::span<const std::byte> bytes) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if(!accessible(c,address,bytes.size(),false,true))throw std::invalid_argument("Host write outside mapped guest memory");
    impl_->host_write_boundary();
    const auto last=(address+bytes.size()-1)&~std::uint64_t(page_size-1);
    for(auto base=address&~std::uint64_t(page_size-1);;base+=page_size){impl_->host_writable(c.pages.at(base));if(base==last)break;}
    impl_->note_write(c,address,bytes.size());if(!transfer(c,address,const_cast<std::byte*>(bytes.data()),bytes.size(),true))throw std::runtime_error("Shared file page is unavailable; guest SIGBUS delivery is not implemented");impl_->refresh_dirty();
}
void Runtime::write_memory_fd(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes) {
    if(!bytes || bytes>16*1024*1024 || offset>std::uint64_t(INT64_MAX) || bytes>std::uint64_t(INT64_MAX)-offset)throw std::invalid_argument("Immutable write-source bounds exceeded");
    int owned=fcntl(fd,F_DUPFD_CLOEXEC,0);if(owned<0)throw std::invalid_argument("Invalid write-source descriptor");
    struct Close {int fd;~Close(){close(fd);}} close_fd{owned};struct stat info{};int seals=fcntl(owned,F_GET_SEALS);
    constexpr int required=F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK;
    if(fstat(owned,&info) || !S_ISREG(info.st_mode) || info.st_size<0 || seals<0 || (seals&required)!=required || offset+bytes>std::uint64_t(info.st_size))throw std::invalid_argument("Write source requires an immutable, size-sealed memfd");
    auto first=offset&~std::uint64_t(page_size-1);auto prefix=offset-first;auto size=bytes+prefix;
    void* mapped=mmap(nullptr,size,PROT_READ,MAP_PRIVATE,owned,static_cast<off_t>(first));if(mapped==MAP_FAILED)throw std::runtime_error("Immutable write-source mmap failed");
    struct Unmap {void* p;std::size_t n;~Unmap(){munmap(p,n);}} unmap{mapped,size};
    write_memory(id,address,std::span(static_cast<const std::byte*>(mapped)+prefix,bytes));
}
void Runtime::notify_memory_write(ContextId id,std::uint64_t address,std::size_t bytes) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if(!accessible(c,address,bytes,false,true))throw std::invalid_argument("Write notification outside mapped guest memory");
    impl_->host_write_boundary();
    impl_->note_write(c,address,bytes);impl_->refresh_dirty();
}
void Runtime::read_data(ContextId id,std::uint64_t address,std::span<std::byte> bytes) const {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if (!accessible(c,address,bytes.size(),false,true)) throw std::invalid_argument("Host read outside mapped guest memory");
    if(!transfer(c,address,bytes.data(),bytes.size(),false))throw std::runtime_error("Shared file page is unavailable; guest SIGBUS delivery is not implemented");
}
std::vector<MemoryRegion> Runtime::memory_regions(ContextId id) const {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);std::vector<MemoryRegion> regions;std::uint64_t previous_region=0;
    for(auto& [address,mapping]:c.pages){std::uint32_t protection=(mapping.readable?1:0)|(mapping.writable?2:0)|(mapping.executable?4:0);
        if(!regions.empty() && previous_region==mapping.region_id && regions.back().end!=UINT64_MAX && regions.back().end+1==address && regions.back().protection==protection)regions.back().end=address+page_size-1;
        else regions.push_back({address,address+page_size-1,protection});
        previous_region=mapping.region_id;
    }
    return regions;
}
void Runtime::notify_file_write(int fd,std::uint64_t offset,std::size_t bytes) {
    std::lock_guard lock(impl_->mutex);struct stat info{};
    if(!bytes || offset>UINT64_MAX-bytes || fstat(fd,&info) || !S_ISREG(info.st_mode) || info.st_size<=0 || offset+bytes>((std::uint64_t(info.st_size)+page_size-1)&~std::uint64_t(page_size-1)))throw std::invalid_argument("Invalid shared-file mutation notification");
    impl_->host_write_boundary();
}
void Runtime::notify_backing_write(int fd,std::uint64_t offset,std::size_t bytes) {
    std::lock_guard lock(impl_->mutex);struct stat info{};int seals=fcntl(fd,F_GET_SEALS);
    if(!bytes || offset>UINT64_MAX-bytes || fstat(fd,&info) || !S_ISREG(info.st_mode) || info.st_size<0 || offset+bytes>std::uint64_t(info.st_size) || seals<0 || (seals&(F_SEAL_GROW|F_SEAL_SHRINK))!=(F_SEAL_GROW|F_SEAL_SHRINK))throw std::invalid_argument("Invalid shared-backing mutation notification");
    impl_->host_write_boundary();auto first=offset&~std::uint64_t(page_size-1);auto last=(offset+bytes-1)&~std::uint64_t(page_size-1);
    SharedKey lower{std::uint64_t(info.st_dev),std::uint64_t(info.st_ino),first};
    for(auto it=impl_->executable_aliases.lower_bound(lower);it!=impl_->executable_aliases.end() && it->first.device==lower.device && it->first.inode==lower.inode && it->first.offset<=last;++it)impl_->dirty_code.insert(it->second.begin(),it->second.end());
    impl_->refresh_dirty();
}
CpuState Runtime::get_state(ContextId id) const {std::lock_guard lock(impl_->mutex);return impl_->context(id).state;}
void Runtime::set_state(ContextId id,const CpuState& state) {std::lock_guard lock(impl_->mutex);impl_->context(id).state=state;}
void Runtime::set_code_hooks(ContextId id,std::span<const CodeHookRange> ranges) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if(ranges.size()>4096)throw std::invalid_argument("Code-hook range budget exceeded");
    std::vector<CodeHookRange> observers(ranges.begin(),ranges.end());
    std::vector<CodeHookRange> normalized;
    for(auto range:ranges) {
        if(range.begin>range.end){normalized={{0,UINT64_MAX&~std::uint64_t(3)}};break;}
        if(range.begin>UINT64_MAX-3)continue;
        range.begin=(range.begin+3)&~std::uint64_t(3);range.end&=~std::uint64_t(3);
        if(range.begin<=range.end)normalized.push_back(range);
    }
    std::sort(normalized.begin(),normalized.end(),[](auto a,auto b){return a.begin<b.begin;});
    std::vector<CodeHookRange> merged;
    for(auto range:normalized) {
        if(!merged.empty() && (merged.back().end>UINT64_MAX-4 || range.begin<=merged.back().end+4)) merged.back().end=std::max(merged.back().end,range.end);
        else merged.push_back(range);
    }
    if(std::equal(c.hook_ranges.begin(),c.hook_ranges.end(),merged.begin(),merged.end(),[](auto a,auto b){return a.begin==b.begin && a.end==b.end;})){c.observer_ranges=std::move(observers);return;}
    // Only pages intersecting the old or new policy can change their bits.
    // Allocate this index before committing the new normalized policy.
    std::set<std::uint64_t> affected;
    auto collect=[&](const auto& ranges){for(auto range:ranges){
        const auto first=range.begin&~std::uint64_t(page_size-1),last=range.end&~std::uint64_t(page_size-1);
        for(auto it=c.executable_pages.lower_bound(first);it!=c.executable_pages.end() && *it<=last;++it)affected.insert(*it);
    }};
    collect(c.hook_ranges);collect(merged);
    c.validated_banks.reset();
    c.observer_ranges=std::move(observers);c.hook_ranges=std::move(merged);
    for(auto address:affected)c.pages.at(address).hooks=impl_->hooks_for_page(c,address);
}
void Runtime::clear_exclusive(ContextId id) {
    std::lock_guard lock(impl_->mutex);impl_->context(id);
    if(impl_->last_context==id){impl_->jit->ClearExclusiveState();impl_->last_context=0;}
}
void Runtime::set_keys_off(ContextId id,bool enabled) {
    std::lock_guard lock(impl_->mutex);auto& context=impl_->context(id);
    if(context.keys_off!=enabled){impl_->host_write_boundary();context.validated_banks.reset();context.keys_off=enabled;}
}
void Runtime::set_code_domain(ContextId id,unsigned domain) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if(domain>=2)throw std::invalid_argument("Code domain outside bounded cache pool");
    if(c.code_domain!=domain){impl_->host_write_boundary();c.validated_banks.reset();c.code_domain=domain;}
}
void Runtime::set_cache_affinity(ContextId id,bool enabled) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if(enabled && impl_->jit_config.code_cache_size!=32*1024*1024)throw std::invalid_argument("Cache affinity requires the reviewed 32 MiB cache size");
    if(c.cache_affinity!=enabled){
        impl_->host_write_boundary();c.validated_banks.reset();c.cache_affinity=enabled;
        if(!enabled)for(unsigned i=2;i<impl_->banks.size();++i)if(impl_->banks[i] && impl_->banks[i]->owner==id)impl_->banks[i]->owner=0;
    }
}
void Runtime::set_mutable_image_scope(ContextId id,std::uint64_t block,std::uint32_t images) {
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    if((!block)!=(!images) || block%8 || images>65536)throw std::invalid_argument("Invalid granted mutable-image scope");
    c.mutable_block=block;c.mutable_images=images;
}
void Runtime::set_dyld_metadata(ContextId id,std::span<const DyldMetadata> records) {
    if(records.size()>32)throw std::invalid_argument("Pure dyld metadata table exceeds 32 entries");
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);std::set<std::uint64_t> seen;
    std::vector<DyldMetadata> checked(records.begin(),records.end());
    for(const auto& record:checked){
        if(record.address%4 || record.kind>6 || !seen.insert(record.address).second)throw std::invalid_argument("Invalid dyld metadata address/kind");
        if(record.enabled){
            std::size_t covering=0;bool exact=false;
            for(const auto& range:c.observer_ranges)if(range.begin>range.end || (range.begin<=record.address && record.address<=range.end)){++covering;exact|=range.begin==record.address && range.end==record.address;}
            if(covering!=1 || !exact)throw std::invalid_argument("Native metadata requires its sole exact code hook");
        }
    }
    bool same=c.metadata.size()==checked.size();
    for(std::size_t i=0;same && i<checked.size();++i){const auto& a=c.metadata[i];const auto& b=checked[i];same=a.address==b.address && a.value==b.value && a.auxiliary==b.auxiliary && a.instruction==b.instruction && a.kind==b.kind;}
    auto hits=same?c.metadata_hits:std::vector<std::uint64_t>(checked.size());
    c.metadata.swap(checked);c.metadata_hits.swap(hits);
}
std::vector<std::uint64_t> Runtime::dyld_metadata_counts(ContextId id) const {
    std::lock_guard lock(impl_->mutex);return impl_->context(id).metadata_hits;
}
void Runtime::set_native_clock(ContextId id,bool enabled,std::uint64_t poll_ns) {
    if(poll_ns<100000 || poll_ns>20000000)throw std::invalid_argument("Native clock host-poll interval outside bounds");
    std::lock_guard lock(impl_->mutex);auto& c=impl_->context(id);
    c.native_clock=enabled;c.clock_deadline=0;c.clock_resume_pending=false;c.clock_poll_ns=poll_ns;
}
RunResult Runtime::run(ContextId id,std::uint64_t budget) {return execute(id,budget,false);}
RunResult Runtime::step_instruction(ContextId id) {return execute(id,1,true);}
RunResult Runtime::execute(ContextId id,std::uint64_t budget,bool stepping) {
    std::lock_guard lock(impl_->mutex);if (!budget || budget>1000000000ULL) throw std::invalid_argument("Invalid instruction budget");
    if(impl_->guest_clock.paused())throw std::runtime_error("Guest execution is debugger-paused");
    auto& c=impl_->context(id);impl_->select_context_bank(c);impl_->refresh_dirty();impl_->select_code(c);impl_->active=&c;impl_->remaining=budget;impl_->stepping=stepping;
    impl_->reason.reset();impl_->detail=0;impl_->fault_address=0;impl_->fault_access=FaultAccess::none;impl_->fault_size=0;impl_->fault_value=0;++impl_->switches;
    impl_->jit->ClearHalt(impl_->bank->last_halt);
    if(impl_->last_context!=id){impl_->jit->ClearExclusiveState();impl_->last_context=id;}
    impl_->load_state(c.state);
    // Start the next interval after the host serviced the preceding trap.
    // Transport/poll time must not consume the whole next guest interval.
    if(c.native_clock && c.clock_resume_pending){
        const auto now=impl_->guest_clock.now();
        c.clock_deadline=now+c.clock_poll_ns;c.clock_resume_pending=false;
    }
    try {impl_->bank->last_halt=stepping?impl_->jit->Step():impl_->jit->Run();c.state=impl_->save_state();
        if(impl_->reason==StopReason::self_modifying_step && !stepping && c.step_pcs.insert(c.state.pc).second){c.validated_banks.reset();auto page=c.pages.find(c.state.pc&~std::uint64_t(page_size-1));if(page!=c.pages.end())page->second.steps=impl_->steps_for_page(c,page->first);}
        impl_->refresh_dirty();
    }
    catch (...) {impl_->active=nullptr;impl_->stepping=false;throw;}
    impl_->active=nullptr;impl_->stepping=false;
    bool stepped=stepping && impl_->bank->last_halt==Dynarmic::HaltReason::Step;
    auto reason=impl_->reason.value_or(stepped?StopReason::single_step:impl_->remaining ? StopReason::backend_halt : StopReason::instruction_budget);
    auto detail=reason==StopReason::backend_halt ? static_cast<std::uint32_t>(impl_->bank->last_halt) : impl_->detail;
    return {reason,c.state,impl_->fault_address,detail,impl_->fault_access,impl_->fault_size,impl_->fault_value};
}
Statistics Runtime::statistics() const {
    std::lock_guard lock(impl_->mutex);std::uint64_t count=0;
    for (auto& [hash,bucket]:impl_->interned) for (auto& page:bucket) if (!page.expired()) ++count;
    const auto jit_count=std::count_if(impl_->banks.begin(),impl_->banks.end(),[](const auto& bank){return bool(bank);});
    return {impl_->contexts.size(),impl_->switches,impl_->code_reads,impl_->invalidations,count,std::uint64_t(jit_count)};
}
} // namespace macrun::shared
