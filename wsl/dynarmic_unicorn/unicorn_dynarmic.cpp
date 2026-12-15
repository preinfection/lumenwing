// macrun: a Unicorn-2.1.4-compatible libunicorn.so.2 whose CPU is Dynarmic's ARM64 -> x86-64 JIT.
//
// Selected exactly like any other Unicorn build: LIBUNICORN_PATH=<folder with this libunicorn.so.2>. The Python binding
// and macrun are unchanged. The real Unicorn stays installed and is what every run uses unless this folder is chosen.
//
// Design
// - Memory: Unicorn-style regions (map/map_ptr/unmap/protect, splitting like Unicorn) backed by a 48-bit Dynarmic page
//   table (one host pointer per 4 KiB guest page), so guest pages may sit on any host memory (macrun's shared surfaces,
//   file mappings, cross-process pages). The table is reserved PROT_NONE|NORESERVE; only touched parts get memory.
//   silently_mirror_page_table masks the top byte, which is ARM64 top-byte-ignore for data.
// - Faults: an access to an unmapped page reaches a memory callback. The callback runs Unicorn's unmapped-access hooks
//   (a handler that maps the page lets the access finish), then the TLB-fill hooks (macrun's fast-memory record), then
//   halts with MemoryAbort: check_halt_on_memory_access stops at the faulting instruction, as Unicorn does, and
//   emu_start returns UC_ERR_EXCEPTION (TLB-fill mode) or the matching UC_ERR_*_UNMAPPED.
// - Hooks: a code hook on an address range, and emu_start's `until`, are implemented by handing the translator a BRK
//   (MemoryReadCode) at those addresses: guest memory is unchanged. The BRK calls the hooks with pc on the instruction;
//   a hook that neither stops nor moves pc gets the original instruction executed (by the fallback below). A hook over
//   every address, or an instruction count, runs single-stepped.
// - ARM64e: macrun runs Apple's arm64e code with pointer authentication keys off (unsigned pointers, arm64_pac.py).
//   Under keys-off the register forms of PAC*/AUT* return their input, BRA*/BLRA* branch to the register and RETA*
//   returns; those are handed to the translator as NOP / BR / BLR / RET. LDRAA/LDRAB become plain LDR when the offset
//   encodes. Everything else Dynarmic does not decode (LSE atomics, PACGA, XPAC*, FP16, ...) is executed by the real
//   Unicorn, one instruction at a time, on the same host memory: compatibility first, and each such instruction is
//   counted (LUMENWING_DYNARMIC_STATS=1) so the frequent ones can be translated natively.
// - SVC reaches UC_HOOK_INTR as interrupt 2 with pc past the svc; an undefined instruction as interrupt 1 with pc on it.
// - CNTVCT/CNTPCT: host CLOCK_MONOTONIC / 16 at 62.5 MHz, as Unicorn's QEMU timer.
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include <dlfcn.h>
#include <signal.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include <unicorn/unicorn.h>

#include "dynarmic/interface/A64/a64.h"
#include "dynarmic/interface/A64/config.h"
#include "dynarmic/interface/exclusive_monitor.h"
#include "dynarmic/interface/halt_reason.h"

using Dynarmic::HaltReason;
using Vec = Dynarmic::A64::Vector;

namespace {

constexpr uint64_t PAGE = 4096, PAGE_MASK = ~(PAGE - 1);
constexpr unsigned VA_BITS = 48;
constexpr uint32_t BRK_TRAP = 0xd4200000u | (0xC0DEu << 5);  // BRK #0xC0DE
constexpr uint32_t BRK_INTRINSIC = 0xd4200000u | (0xC0DFu << 5);  // BRK #0xC0DF: a native loader-metadata answer
constexpr uint32_t NOP = 0xd503201fu, RET = 0xd65f03c0u;
constexpr HaltReason HR_STOP = HaltReason::UserDefined1, HR_UNTIL = HaltReason::UserDefined2, HR_ERROR = HaltReason::UserDefined3,
                     HR_TIMEOUT = HaltReason::UserDefined4, HR_SMC = HaltReason::UserDefined5;

// ---------------------------------------------------------------- fallback: the real Unicorn, one instruction at a time
struct Fallback {
    void* lib = nullptr;
    uc_err (*open)(uc_arch, uc_mode, uc_engine**) = nullptr;
    uc_err (*close)(uc_engine*) = nullptr;
    uc_err (*ctl)(uc_engine*, uc_control_type, ...) = nullptr;
    uc_err (*map_ptr)(uc_engine*, uint64_t, size_t, uint32_t, void*) = nullptr;
    uc_err (*unmap)(uc_engine*, uint64_t, size_t) = nullptr;
    uc_err (*read_batch)(uc_engine*, int const*, void**, int) = nullptr;
    uc_err (*write_batch)(uc_engine*, int const*, void* const*, int) = nullptr;
    uc_err (*emu_start)(uc_engine*, uint64_t, uint64_t, uint64_t, size_t) = nullptr;
    uc_err (*emu_stop)(uc_engine*) = nullptr;
    uc_err (*hook_add)(uc_engine*, uc_hook*, int, void*, void*, uint64_t, uint64_t, ...) = nullptr;
    const char* (*strerror)(uc_err) = nullptr;
    bool ok = false;
};
Fallback& fallback() {
    static Fallback f;
    static std::once_flag once;
    std::call_once(once, [] {
        const char* path = getenv("LUMENWING_DYNARMIC_FALLBACK");
        if (!path) path = "/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-macrun/libunicorn.so.2";
        f.lib = dlopen(path, RTLD_NOW | RTLD_LOCAL | RTLD_DEEPBIND);
        if (!f.lib) { fprintf(stderr, "unicorn-dynarmic: cannot load fallback %s: %s\n", path, dlerror()); return; }
#define R(field, name) f.field = reinterpret_cast<decltype(f.field)>(dlsym(f.lib, name))
        R(open, "uc_open"); R(close, "uc_close"); R(ctl, "uc_ctl"); R(map_ptr, "uc_mem_map_ptr"); R(unmap, "uc_mem_unmap");
        R(read_batch, "uc_reg_read_batch"); R(write_batch, "uc_reg_write_batch"); R(emu_start, "uc_emu_start");
        R(emu_stop, "uc_emu_stop"); R(hook_add, "uc_hook_add"); R(strerror, "uc_strerror");
#undef R
        f.ok = f.open && f.close && f.ctl && f.map_ptr && f.unmap && f.read_batch && f.write_batch && f.emu_start && f.emu_stop && f.hook_add;
    });
    return f;
}


// ---------------------------------------------------------------- self-modifying code
// A writable guest page that code was translated from is made read-only on the host. Any store to it (the guest's own,
// macrun's Python through a shared buffer, the fallback Unicorn) faults; the handler makes it writable again and queues
// its guest pages for invalidation, which the owning CPU applies at its next halt check (HR_SMC) or emu_start.
// The handler never allocates: entries are only marked inactive in it, and erased outside it.
struct SmcEntry { void* owner; uint64_t guest_page; bool active; };
std::unordered_map<uintptr_t, std::vector<SmcEntry>>& smc_pages() { static std::unordered_map<uintptr_t, std::vector<SmcEntry>> m; return m; }
std::atomic_flag smc_lock = ATOMIC_FLAG_INIT;
struct SmcGuard { SmcGuard() { while (smc_lock.test_and_set(std::memory_order_acquire)) {} } ~SmcGuard() { smc_lock.clear(std::memory_order_release); } };
struct sigaction smc_previous;
void (*smc_notify)(void* owner, uint64_t guest_page) = nullptr;
void smc_handler(int sig, siginfo_t* info, void* context) {
    uintptr_t page = reinterpret_cast<uintptr_t>(info->si_addr) & ~uintptr_t(PAGE - 1);
    bool ours = false;
    {
        SmcGuard g;
        auto it = smc_pages().find(page);
        if (it != smc_pages().end()) {
            for (auto& e : it->second)
                if (e.active) { e.active = false; ours = true; if (smc_notify) smc_notify(e.owner, e.guest_page); }
            if (ours) mprotect(reinterpret_cast<void*>(page), PAGE, PROT_READ | PROT_WRITE);
        }
    }
    if (ours) return;  // the store retries and succeeds
    if (smc_previous.sa_flags & SA_SIGINFO) { smc_previous.sa_sigaction(sig, info, context); return; }
    if (smc_previous.sa_handler == SIG_IGN) return;
    if (smc_previous.sa_handler != SIG_DFL) { smc_previous.sa_handler(sig); return; }
    signal(sig, SIG_DFL);
    raise(sig);
}
void smc_install() {
    static std::once_flag once;
    std::call_once(once, [] {
        struct sigaction sa{};
        sa.sa_sigaction = smc_handler;
        sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
        sigemptyset(&sa.sa_mask);
        sigaction(SIGSEGV, &sa, &smc_previous);
    });
}


// PACGA's keyed MAC: SipHash-2-4 of (Xn, Xm|SP) under a fixed 128-bit key, in the top 32 bits. PACGA's contract is a MAC
// whose key is private to the system; one fixed key keeps results equal across macrun's guest processes, as Unicorn's
// own PACGA (QARMA under the default key registers) is.
uint64_t rotl(uint64_t x, int b) { return (x << b) | (x >> (64 - b)); }
uint64_t siphash24(uint64_t k0, uint64_t k1, uint64_t m0, uint64_t m1) {
    uint64_t v0 = 0x736f6d6570736575ull ^ k0, v1 = 0x646f72616e646f6dull ^ k1, v2 = 0x6c7967656e657261ull ^ k0, v3 = 0x7465646279746573ull ^ k1;
    auto round = [&] {
        v0 += v1; v1 = rotl(v1, 13); v1 ^= v0; v0 = rotl(v0, 32);
        v2 += v3; v3 = rotl(v3, 16); v3 ^= v2;
        v0 += v3; v3 = rotl(v3, 21); v3 ^= v0;
        v2 += v1; v1 = rotl(v1, 17); v1 ^= v2; v2 = rotl(v2, 32);
    };
    for (uint64_t m : {m0, m1}) { v3 ^= m; round(); round(); v0 ^= m; }
    uint64_t b = uint64_t(16) << 56;
    v3 ^= b; round(); round(); v0 ^= b;
    v2 ^= 0xff; round(); round(); round(); round();
    return v0 ^ v1 ^ v2 ^ v3;
}

// Bob Jenkins' lookup8: the hash behind dyld's ObjC selector tables (same as dyld_cache.lookup8).
uint64_t jenkins_lookup8(const uint8_t* k, size_t length, uint64_t level) {
    uint64_t a = level, b = level, c = 0x9e3779b97f4a7c13ull;
    auto mix = [&] {
        a -= b; a -= c; a ^= c >> 43;  b -= c; b -= a; b ^= a << 9;   c -= a; c -= b; c ^= b >> 8;
        a -= b; a -= c; a ^= c >> 38;  b -= c; b -= a; b ^= a << 23;  c -= a; c -= b; c ^= b >> 5;
        a -= b; a -= c; a ^= c >> 35;  b -= c; b -= a; b ^= a << 49;  c -= a; c -= b; c ^= b >> 11;
        a -= b; a -= c; a ^= c >> 12;  b -= c; b -= a; b ^= a << 18;  c -= a; c -= b; c ^= b >> 22;
    };
    size_t pos = 0, rem = length;
    auto le = [&](size_t at, size_t n) { uint64_t v = 0; for (size_t i = 0; i < n; i++) v |= uint64_t(k[at + i]) << (8 * i); return v; };
    while (rem >= 24) { a += le(pos, 8); b += le(pos + 8, 8); c += le(pos + 16, 8); mix(); pos += 24; rem -= 24; }
    c += length;
    a += le(pos, std::min<size_t>(rem, 8));
    if (rem > 8) b += le(pos + 8, std::min<size_t>(rem - 8, 8));
    if (rem > 16) c += le(pos + 16, std::min<size_t>(rem - 16, 7)) << 8;
    mix();
    return c;
}

uint64_t monotonic_ns() {
    timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return uint64_t(ts.tv_sec) * 1000000000ull + uint64_t(ts.tv_nsec);
}

struct Backing {
    uint8_t* base; size_t size; bool owned;
    Backing(uint8_t* b, size_t s, bool o) : base(b), size(s), owned(o) {}
    Backing(const Backing&) = delete;
    Backing& operator=(const Backing&) = delete;
    ~Backing() { if (owned) munmap(base, size); }
};
struct Region {
    uint64_t begin, end;  // [begin, end)
    uint32_t perms;
    uint8_t* host;        // host address of `begin`
    std::shared_ptr<Backing> backing;
    bool lazy_table = false;
};
struct Hook {
    int type; void* callback; void* user; uint64_t begin, end; bool deleted = false; uint64_t seq = 0;
    bool covers(uint64_t a) const { return begin > end || (begin <= a && a <= end); }
};

// The full CPU state, for contexts and the fallback.
struct State {
    uint64_t x[31]{}, sp = 0, pc = 0, tpidr = 0, tpidrro = 0;
    uint32_t pstate = 0, fpcr = 0, fpsr = 0;
    Vec v[32]{};
};

}  // namespace

// macrun's pure dyld metadata intrinsics (arm64_tcg_dyld.py), same record layout and rules as the Unicorn build.
struct DyldRecord { uint64_t address, value, auxiliary; uint32_t instruction, kind; };

struct uc_context {
    size_t size;
    State state;
};

struct uc_struct final : Dynarmic::A64::UserCallbacks {
    // configuration
    uc_mode mode;
    uint32_t page_size = 4096;
    int cpu_model = 0;
    int tlb_type = 0;
    // memory
    void** page_table = nullptr;
    size_t page_table_bytes = 0;
    bool lazy_external_tables = false;
    std::map<uint64_t, Region> regions;
    std::set<uint64_t> code_pages;
    std::set<uint64_t> smc_guarded;  // guest pages whose host page is write-protected
    // GPU buffer mirrors (macrun's Metal bridge): guest stores to a watched page mark it dirty, so a bind copies only
    // changed pages. A watched clean page carries the read-only bit; its first store takes the write callback.
    struct Mirror { uint64_t guest; size_t length; };
    std::unordered_map<uintptr_t, Mirror> mirrors;
    std::set<uint64_t> watch_pages, dirty_pages, always_dirty;
    uint64_t mirror_bytes_copied = 0, mirror_bytes_skipped = 0;
    std::atomic<uint32_t> smc_count{0};
    uint64_t smc_queue[256];
    std::atomic<bool> smc_overflow{false};
    uint64_t smc_faults = 0;
    // cpu
    uint64_t tpidr = 0, tpidrro = 0;
    std::unique_ptr<Dynarmic::ExclusiveMonitor> monitor;
    std::unique_ptr<Dynarmic::A64::Jit> jit;
    // hooks
    std::vector<std::unique_ptr<Hook>> hooks;
    int code_hooks_global = 0;
    std::map<uint64_t, uint64_t> code_hook_ranges;  // merged [begin,end] of ranged code hooks
    // run state
    uint64_t until = 0;
    bool running = false, slow_mode = false;
    std::atomic<bool> stop_requested{false};
    uc_err pending = UC_ERR_OK;
    uc_err last_error = UC_ERR_OK;
    // native loader intrinsics
    std::unordered_map<uint64_t, uint32_t> dyld_index;
    std::vector<DyldRecord> dyld;
    std::vector<uint64_t> dyld_calls;
    std::unordered_map<uint64_t, uint32_t> selector_calls;  // entry address -> its first instruction word
    uint64_t selector_table = 0;
    uint64_t selector_native = 0, selector_fallback = 0;
    // fallback
    uc_engine* fb = nullptr;
    std::set<uint64_t> fb_pages;
    int fb_intno = -1;
    uint64_t fb_fault_addr = 0;
    int fb_fault_type = 0;
    // statistics
    bool stats = false;
    uint64_t fallback_steps = 0, hook_traps = 0, faults = 0, svcs = 0, slow_loads = 0, slow_stores = 0, pacgas = 0, zva_fast = 0, code_reads = 0, cache_clears = 0, range_invalidations = 0, until_moves = 0, ic_ops = 0;
    uint64_t pac_k0 = 0x6d616372756e2d70ull, pac_k1 = 0x616367612d6b6579ull;
    std::unordered_map<uint32_t, uint64_t> fallback_by_class;
    std::unordered_map<uint32_t, uint32_t> fallback_example;
    std::unordered_map<int64_t, uint64_t> svc_by_number;
    // LUMENWING_DYNARMIC_STATS_MARK=<path>: counters between <path>.begin and <path>.end appearing (checked every 1024 events)
    std::unordered_map<uint64_t, uint64_t> trap_by_pc;
    std::unordered_map<int64_t, uint64_t> win_svc_begin, win_svc_end; std::unordered_map<uint64_t, uint64_t> win_trap_begin, win_trap_end;
    int win_state = 0; uint64_t win_events = 0; double win_begin_s = 0, win_end_s = 0; uint64_t win_code_begin = 0, win_code_end = 0;
    void window_tick() {
        if (!stats || win_state >= 2 || (++win_events & 1023)) return;
        const char* mark = getenv("LUMENWING_DYNARMIC_STATS_MARK");
        if (!mark) return;
        std::string path = std::string(mark) + (win_state == 0 ? ".begin" : ".end");
        if (FILE* f = fopen(path.c_str(), "r")) {
            fclose(f);
            if (win_state == 0) { win_svc_begin = svc_by_number; win_trap_begin = trap_by_pc; win_begin_s = monotonic_ns() / 1e9; win_code_begin = code_reads; }
            else { win_svc_end = svc_by_number; win_trap_end = trap_by_pc; win_end_s = monotonic_ns() / 1e9; win_code_end = code_reads; }
            win_state++;
        }
    }


    explicit uc_struct(uc_mode m) : mode(m) {}
    ~uc_struct() override {
        smc_unguard_all();
        jit.reset();
        if (fb) fallback().close(fb);
        if (page_table) munmap(page_table, page_table_bytes);
    }

    bool init() {
        page_table_bytes = (size_t(1) << (VA_BITS - 12)) * sizeof(void*);
        void* t = mmap(nullptr, page_table_bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
        if (t == MAP_FAILED) return false;
        page_table = static_cast<void**>(t);
        const char* lazy_tables = getenv("LUMENWING_DYNARMIC_LAZY_TABLE");
        lazy_external_tables = lazy_tables && !strcmp(lazy_tables, "1");
        stats = getenv("LUMENWING_DYNARMIC_STATS") && !strcmp(getenv("LUMENWING_DYNARMIC_STATS"), "1");
        keep_mode = getenv("LUMENWING_DYNARMIC_KEEP") && !strcmp(getenv("LUMENWING_DYNARMIC_KEEP"), "1");
        study_setup();
        monitor = std::make_unique<Dynarmic::ExclusiveMonitor>(1);
        Dynarmic::A64::UserConfig c{};
        c.callbacks = this;
        c.global_monitor = monitor.get();
        c.processor_id = 0;
        c.tpidr_el0 = &tpidr;
        c.tpidrro_el0 = &tpidrro;
        c.page_table = page_table;
        c.page_table_address_space_bits = VA_BITS;
        c.silently_mirror_page_table = true;
        c.absolute_offset_page_table = false;
        c.page_table_pointer_mask_bits = 1;  // bit 0 = read-only page
        c.detect_misaligned_access_via_page_table = getenv("LUMENWING_DYNARMIC_NO_MISALIGN") ? 0 : (16 | 32 | 64 | 128);
        c.only_detect_misalignment_via_page_table_on_page_boundary = true;
        c.check_halt_on_memory_access = !getenv("LUMENWING_DYNARMIC_NO_HALTCHECK");
        // Native scheduling uses the JIT's bounded tick dispatcher, leaving
        // ordinary runs at their historical no-counter cost.
        const char* quantum_library = getenv("LUMENWING_NATIVE_QUANTUM");
        quantum_counting = quantum_library && *quantum_library;
        c.enable_cycle_counting = quantum_counting;
        // CNTPCT remains backed by CLOCK_MONOTONIC. Counter reads do not
        // need to flush virtual ticks or create scheduling checkpoints.
        c.wall_clock_cntpct = quantum_counting;
        c.define_unpredictable_behaviour = true;
        c.hook_data_cache_operations = true;
        c.cntfrq_el0 = 62500000;
        c.dczid_el0 = 4;
        // Dynarmic clears its whole code cache when it fills. Xcode's code footprint thrashed the 128 MiB default (measured:
        // 267k instructions recompiled in 7.7 s of scrolling, 17k with 1 GiB). Pages are committed only as code is emitted.
        c.code_cache_size = size_t(1024) * 1024 * 1024;
        if (const char* mb = getenv("LUMENWING_DYNARMIC_CODE_CACHE_MB")) {
            long v = strtol(mb, nullptr, 10);
            if (v >= 16 && v <= 2000) c.code_cache_size = size_t(v) * 1024 * 1024;
        }
        if (getenv("LUMENWING_DYNARMIC_UNSAFE") && !strcmp(getenv("LUMENWING_DYNARMIC_UNSAFE"), "1")) c.unsafe_optimizations = true;
        // LUMENWING_DYNARMIC_UNSAFE_FLAGS=<hex OptimizationFlag bits>, e.g. 0x40000 Unsafe_InaccurateNaN: the flag above alone
        // enables nothing, Dynarmic also needs the unsafe bits in `optimizations`.
        if (const char* bits = getenv("LUMENWING_DYNARMIC_UNSAFE_FLAGS")) {
            unsigned long v = strtoul(bits, nullptr, 0) & 0x001F0000u;
            if (v) { c.unsafe_optimizations = true; c.optimizations |= Dynarmic::OptimizationFlag(v); }
        }
        jit = std::make_unique<Dynarmic::A64::Jit>(c);
        jit->SetPstate(0x40000000u);  // Unicorn/QEMU reset state: Z set (QEMU keeps Z inverted, zeroed at reset)
        smc_install();
        smc_notify = [](void* owner, uint64_t gp) { static_cast<uc_struct*>(owner)->smc_queued(gp); };
        return true;
    }

    // ------------------------------------------------------------------ regions
    Region* find(uint64_t a) {
        auto it = regions.upper_bound(a);
        if (it == regions.begin()) return nullptr;
        --it;
        return a < it->second.end ? &it->second : nullptr;
    }
    uint8_t* host(uint64_t a) {
        void* p = page_table[(a >> 12) & ((uint64_t(1) << (VA_BITS - 12)) - 1)];
        return p ? reinterpret_cast<uint8_t*>(reinterpret_cast<uintptr_t>(p) & ~uintptr_t(1)) + (a & (PAGE - 1)) : nullptr;
    }
    void set_pages(const Region& r) {
        for (uint64_t gp = r.begin >> 12; gp < r.end >> 12; ++gp) {
            if (!r.lazy_table || page_table[gp]) set_pages_one(r, gp);
        }
    }
    void warm_page(const Region& r, uint64_t address) {
        const uint64_t gp = address >> 12;
        if (r.lazy_table && !page_table[gp]) set_pages_one(r, gp);
    }
    // Memory hooks (Unicorn UC_HOOK_MEM_READ/READ_AFTER/WRITE): their pages leave the inline path.
    static constexpr int READ_HOOKS = UC_HOOK_MEM_READ | UC_HOOK_MEM_READ_AFTER, WRITE_HOOKS = UC_HOOK_MEM_WRITE;
    int watched(uint64_t page_addr) const {
        int w = 0;
        for (Hook* h : mem_hook_list) {  // usually empty: the per-page check costs nothing without memory hooks
            if (h->deleted) continue;
            bool covers = h->begin > h->end || (h->begin <= page_addr + PAGE - 1 && page_addr <= h->end);
            if (!covers) continue;
            if (h->type & READ_HOOKS) w |= 1;
            if (h->type & WRITE_HOOKS) w |= 2;
        }
        return w;
    }
    bool any_mem_hooks = false;
    void refresh_watch(uint64_t b, uint64_t e) {  // [b, e] inclusive; begin > end means everything
        rebuild_hook_index();
        any_mem_hooks = !mem_hook_list.empty();
        for (auto& [k, r] : regions)
            if (b > e || (r.begin <= e && b < r.end)) set_pages(r);
    }
    void mem_hooks(int kind, uint64_t a, size_t size, int64_t value) {
        std::vector<Hook*> list(mem_hook_list);  // copied: a callback may change the hooks
        for (Hook* h : list) {
            if (h->deleted || !(h->type & kind) || !h->covers(a)) continue;
            int type = kind == UC_HOOK_MEM_WRITE ? UC_MEM_WRITE : kind == UC_HOOK_MEM_READ_AFTER ? UC_MEM_READ_AFTER : UC_MEM_READ;
            reinterpret_cast<uc_cb_hookmem_t>(h->callback)(this, uc_mem_type(type), a, int(size), value, h->user);
        }
    }
    void clear_pages(uint64_t b, uint64_t e) {
        for (uint64_t gp = b >> 12; gp < e >> 12; ++gp) {
            if (page_table[gp]) page_table[gp] = nullptr;
        }
    }
    void invalidate(uint64_t b, uint64_t e) {
        auto it = code_pages.lower_bound(b >> 12);
        bool any = false;
        while (it != code_pages.end() && *it < ((e + PAGE - 1) >> 12)) { code_hash.erase(*it); unverified.erase(*it); it = code_pages.erase(it); any = true; }
        if (any) { range_invalidations++; jit->InvalidateCacheRange(b, e - b); }
    }
    // ------------------------------------------------------------------ translations kept across exec (LUMENWING_DYNARMIC_KEEP=1)
    // A task that execs (a spawned child is a fork of its parent, then an exec) parks this engine instead of dropping it: every
    // translation outside the kept range (the dyld shared cache, at the same address in every task) is invalidated, all memory,
    // hooks and loader intrinsics go, and the next uc_open in the process takes the engine back. A kept page keeps its translation
    // only when it is mapped again with the bytes it was translated from (lookup8 of the page, recorded at translation); pages not
    // mapped again by the first run are dropped then. So a kept translation always matches the bytes now at its address.
    std::unordered_map<uint64_t, uint64_t> code_hash;  // guest page -> hash of its bytes when first translated
    std::set<uint64_t> unverified;                      // kept pages not yet mapped again with the same bytes
    bool keep_mode = false, parked = false, ever_parked = false, keep_report_due = false;
    uint64_t kept_pages = 0, kept_verified = 0, kept_dropped = 0;
    static uint64_t page_hash(const uint8_t* p) { return jenkins_lookup8(p, PAGE, 0x6b656570746c6264ull); }
    void invalidate_mapped(uint64_t b, uint64_t e, const Region& r) {
        if (!keep_mode) { invalidate(b, e); return; }
        auto it = code_pages.lower_bound(b >> 12);
        while (it != code_pages.end() && *it < ((e + PAGE - 1) >> 12)) {
            const uint64_t gp = *it;
            auto h = code_hash.find(gp);
            if (h != code_hash.end() && (r.perms & UC_PROT_READ) && page_hash(r.host + ((gp << 12) - r.begin)) == h->second) {
                if (unverified.erase(gp)) kept_verified++;
                ++it;
                continue;
            }
            if (unverified.erase(gp)) kept_dropped++;
            code_hash.erase(gp);
            it = code_pages.erase(it);
            range_invalidations++;
            jit->InvalidateCacheRange(gp << 12, PAGE);
        }
    }
    void drop_unverified() {
        for (uint64_t gp : unverified) {
            code_pages.erase(gp); code_hash.erase(gp); kept_dropped++;
            jit->InvalidateCacheRange(gp << 12, PAGE);
        }
        unverified.clear();
    }
    void fb_drop(uint64_t b, uint64_t e) {
        if (!fb) return;
        auto it = fb_pages.lower_bound(b >> 12);
        while (it != fb_pages.end() && *it < ((e + PAGE - 1) >> 12)) { fallback().unmap(fb, *it << 12, PAGE); it = fb_pages.erase(it); }
    }
    bool aligned(uint64_t a, size_t s) const { return (a & (PAGE - 1)) == 0 && (s & (PAGE - 1)) == 0 && s != 0; }
    bool overlaps(uint64_t b, uint64_t e) {
        auto it = regions.lower_bound(b);
        if (it != regions.end() && it->first < e) return true;
        if (it != regions.begin() && std::prev(it)->second.end > b) return true;
        return false;
    }
    uc_err map(uint64_t b, size_t s, uint32_t perms, uint8_t* p, bool owned) {
        if (!aligned(b, s) || (perms & ~UC_PROT_ALL)) return UC_ERR_ARG;
        if (b + s < b || (b + s) > (uint64_t(1) << VA_BITS)) return UC_ERR_ARG;
        if (overlaps(b, b + s)) return UC_ERR_MAP;
        if (!p) {
            void* m = mmap(nullptr, s, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
            if (m == MAP_FAILED) return UC_ERR_NOMEM;
            p = static_cast<uint8_t*>(m);
            owned = true;
        } else if (reinterpret_cast<uintptr_t>(p) & (PAGE - 1)) {
            return UC_ERR_ARG;
        }
        // File-backed shared cache views can cover gigabytes of untouched addresses.
        // Leave their table entries zero until a guest data access reaches the fallback.
        const bool lazy_table = lazy_external_tables && !owned && s >= 64 * 1024 * 1024;
        Region r{b, b + s, perms, p, std::make_shared<Backing>(p, s, owned), lazy_table};
        regions.emplace(b, r);
        if (!lazy_table) set_pages(r);
        invalidate_mapped(b, b + s, r);  // without keep mode: invalidate(b, b + s), as before
        fb_drop(b, b + s);
        return UC_ERR_OK;
    }
    // Split so that a region boundary falls at `a` (if a region spans it).
    void split(uint64_t a) {
        Region* r = find(a);
        if (!r || r->begin == a) return;
        Region right{a, r->end, r->perms, r->host + (a - r->begin), r->backing, r->lazy_table};
        r->end = a;
        regions.emplace(a, right);
    }
    bool covered(uint64_t b, uint64_t e) {
        uint64_t a = b;
        while (a < e) {
            Region* r = find(a);
            if (!r) return false;
            a = r->end;
        }
        return true;
    }
    uc_err unmap(uint64_t b, size_t s) {
        if (!aligned(b, s)) return UC_ERR_ARG;
        uint64_t e = b + s;
        if (!covered(b, e)) return UC_ERR_NOMEM;
        smc_unguard(b, e);
        for (auto it = mirrors.begin(); it != mirrors.end();) {
            if (it->second.guest < e && b < it->second.guest + it->second.length) it = unwatch(it); else ++it;
        }
        split(b); split(e);
        for (auto it = regions.lower_bound(b); it != regions.end() && it->first < e;) it = regions.erase(it);
        clear_pages(b, e);
        invalidate(b, e);
        fb_drop(b, e);
        return UC_ERR_OK;
    }
    uc_err protect(uint64_t b, size_t s, uint32_t perms) {
        if (!aligned(b, s) || (perms & ~UC_PROT_ALL)) return UC_ERR_ARG;
        uint64_t e = b + s;
        if (!covered(b, e)) return UC_ERR_NOMEM;
        smc_unguard(b, e);
        split(b); split(e);
        for (auto it = regions.lower_bound(b); it != regions.end() && it->first < e; ++it) {
            it->second.perms = perms;
            set_pages(it->second);
        }
        invalidate(b, e);
        return UC_ERR_OK;
    }
    // Byte copy for uc_mem_read/write: ignores permissions, as Unicorn does.
    uc_err copy(uint64_t a, void* buf, size_t n, bool write) {
        auto* p = static_cast<uint8_t*>(buf);
        uint64_t start = a;
        while (n) {
            Region* r = find(a);
            if (!r) return write ? UC_ERR_WRITE_UNMAPPED : UC_ERR_READ_UNMAPPED;
            size_t chunk = std::min<uint64_t>(n, r->end - a);
            if (write) memcpy(r->host + (a - r->begin), p, chunk);
            else memcpy(p, r->host + (a - r->begin), chunk);
            a += chunk; p += chunk; n -= chunk;
        }
        if (write) { invalidate(start & PAGE_MASK, a); note_write(start, a); }
        return UC_ERR_OK;
    }


    // ------------------------------------------------------------------ buffer-mirror dirty pages
    void note_write(uint64_t b, uint64_t e) {  // [b, e)
        if (watch_pages.empty()) return;
        for (auto it = watch_pages.lower_bound(b >> 12); it != watch_pages.end() && *it < ((e + PAGE - 1) >> 12); ++it) {
            if (dirty_pages.insert(*it).second)
                if (Region* r = find(*it << 12)) {  // stores to it are inline again until the next sync re-arms it
                    int w = watched(*it << 12);
                    if ((r->perms & UC_PROT_READ) && (r->perms & UC_PROT_WRITE) && !(w & 3))
                        page_table[*it] = r->host + ((*it << 12) - r->begin);
                }
        }
    }
    void rearm(uint64_t gp) {
        dirty_pages.erase(gp);
        if (Region* r = find(gp << 12)) {
            int w = watched(gp << 12);
            if ((r->perms & UC_PROT_READ) && !(w & 1)) page_table[gp] = r->host + ((gp << 12) - r->begin) + 1;
        }
    }

    std::unordered_map<uintptr_t, Mirror>::iterator unwatch(std::unordered_map<uintptr_t, Mirror>::iterator it) {
        uint64_t first = it->second.guest >> 12, last = (it->second.guest + it->second.length + PAGE - 1) >> 12;
        for (uint64_t gp = first; gp < last; gp++) { watch_pages.erase(gp); dirty_pages.erase(gp); always_dirty.erase(gp);
            if (Region* r = find(gp << 12)) set_pages_one(*r, gp); }
        return mirrors.erase(it);
    }
    void set_pages_one(const Region& r, uint64_t gp) {
        int w = watched(gp << 12);
        // Bit 0 routes stores through the write callback for protected or watched pages.
        bool ro = !(r.perms & UC_PROT_WRITE) || (w & 2) || (watch_pages.count(gp) && !dirty_pages.count(gp));
        void* entry = ((r.perms & UC_PROT_READ) && !(w & 1)) ? r.host + ((gp << 12) - r.begin) + (ro ? 1 : 0) : nullptr;
        if (page_table[gp] != entry) page_table[gp] = entry;
    }
    // Copies the changed pages of a watched mirror into `contents` and re-arms them; an unwatched mirror is copied whole.
    void mirror_sync(const uint8_t* mirror, uint8_t* contents, size_t length) {
        auto it = mirrors.find(reinterpret_cast<uintptr_t>(mirror));
        if (it == mirrors.end() || it->second.length != length) { memcpy(contents, mirror, length); mirror_bytes_copied += length; return; }
        uint64_t first = it->second.guest >> 12;
        size_t pages = (length + PAGE - 1) / PAGE;
        for (size_t i = 0; i < pages; i++) {
            uint64_t gp = first + i;
            size_t n = std::min<size_t>(PAGE, length - i * PAGE);
            if (dirty_pages.count(gp) || always_dirty.count(gp)) {
                memcpy(contents + i * PAGE, mirror + i * PAGE, n);
                mirror_bytes_copied += n;
                if (!always_dirty.count(gp)) rearm(gp);
            } else mirror_bytes_skipped += n;
        }
    }

    // ------------------------------------------------------------------ self-modifying code
    void smc_queued(uint64_t guest_page) {  // signal context: no allocation
        uint32_t i = smc_count.fetch_add(1);
        if (i < 256) smc_queue[i] = guest_page; else smc_overflow = true;
        jit->HaltExecution(HR_SMC);
    }
    void smc_drain() {
        uint32_t n = smc_count.exchange(0);
        if (smc_overflow.exchange(false) || n > 256) {
            jit->ClearCache(); code_pages.clear(); code_hash.clear(); unverified.clear(); smc_unguard_all(); smc_faults += n; return;
        }
        for (uint32_t i = 0; i < n; i++) {
            uint64_t gp = smc_queue[i];
            smc_faults++;
            smc_guarded.erase(gp);
            code_pages.erase(gp); code_hash.erase(gp); unverified.erase(gp);
            jit->InvalidateCacheRange(gp << 12, PAGE);
        }
    }
    uint8_t* host_any(uint64_t a) { Region* r = find(a); return r ? r->host + (a - r->begin) : nullptr; }
    void smc_guard(const Region& r, uint64_t guest_page) {
        if (!(r.perms & UC_PROT_WRITE) || smc_guarded.count(guest_page) || smc_guarded.size() >= 4096) return;
        uintptr_t hp = reinterpret_cast<uintptr_t>(r.host + ((guest_page << 12) - r.begin));
        SmcGuard g;
        auto& v = smc_pages()[hp];
        bool found = false;
        for (auto& e : v) if (e.owner == this && e.guest_page == guest_page) { e.active = true; found = true; }
        if (!found) v.push_back(SmcEntry{this, guest_page, true});
        mprotect(reinterpret_cast<void*>(hp), PAGE, PROT_READ);
        smc_guarded.insert(guest_page);
    }
    // Before the host memory behind [b, e) changes mapping or permission: give it back its write access.
    void smc_unguard(uint64_t b, uint64_t e) {
        auto it = smc_guarded.lower_bound(b >> 12);
        while (it != smc_guarded.end() && *it < ((e + PAGE - 1) >> 12)) {
            uint64_t gp = *it;
            if (uint8_t* h = host_any(gp << 12)) {
                uintptr_t hp = reinterpret_cast<uintptr_t>(h);
                SmcGuard g;
                auto f = smc_pages().find(hp);
                if (f != smc_pages().end()) {
                    auto& v = f->second;
                    v.erase(std::remove_if(v.begin(), v.end(), [&](const SmcEntry& x) { return x.owner == this && x.guest_page == gp; }), v.end());
                    bool still = std::any_of(v.begin(), v.end(), [](const SmcEntry& x) { return x.active; });
                    if (!still) mprotect(reinterpret_cast<void*>(hp), PAGE, PROT_READ | PROT_WRITE);
                    if (v.empty()) smc_pages().erase(f);
                }
            }
            it = smc_guarded.erase(it);
        }
    }
    void smc_unguard_all() { smc_unguard(0, uint64_t(1) << VA_BITS); }

    // ------------------------------------------------------------------ hook index
    std::vector<Hook*> intr_hooks, unmapped_hooks, tlb_hooks, mem_hook_list, code_range_hooks;
    std::unordered_map<uint64_t, std::vector<Hook*>> code_exact;
    uint64_t hook_seq = 0;
    bool hooks_have_deleted = false;
    void rebuild_hook_index() {
        intr_hooks.clear(); unmapped_hooks.clear(); tlb_hooks.clear(); mem_hook_list.clear(); code_range_hooks.clear(); code_exact.clear();
        for (auto& owned : hooks) {
            Hook* h = owned.get();
            if (h->deleted) continue;
            if (h->type & UC_HOOK_INTR) intr_hooks.push_back(h);
            if (h->type & UC_HOOK_MEM_UNMAPPED) unmapped_hooks.push_back(h);
            if (h->type & UC_HOOK_TLB_FILL) tlb_hooks.push_back(h);
            if (h->type & (UC_HOOK_MEM_READ | UC_HOOK_MEM_READ_AFTER | UC_HOOK_MEM_WRITE)) mem_hook_list.push_back(h);
            if (h->type & UC_HOOK_CODE) {
                if (h->begin == h->end) code_exact[h->begin].push_back(h);
                else code_range_hooks.push_back(h);
            }
        }
    }

    // ------------------------------------------------------------------ code hooks
    void rebuild_code_hook_ranges() {
        std::vector<std::pair<uint64_t, uint64_t>> v;
        code_hooks_global = 0;
        for (auto& h : hooks)
            if (!h->deleted && (h->type & UC_HOOK_CODE)) {
                if (h->begin > h->end) code_hooks_global++;
                else v.emplace_back(h->begin, h->end);
            }
        std::sort(v.begin(), v.end());
        code_hook_ranges.clear();
        for (auto& [b, e] : v) {
            if (!code_hook_ranges.empty()) {
                auto last = std::prev(code_hook_ranges.end());
                if (b <= last->second + 1) { last->second = std::max(last->second, e); continue; }
            }
            code_hook_ranges.emplace(b, e);
        }
    }
    bool code_hooked(uint64_t a) const {
        auto it = code_hook_ranges.upper_bound(a);
        if (it == code_hook_ranges.begin()) return false;
        --it;
        return a <= it->second;
    }
    // Run the code hooks for `pc` in insertion order. Returns true if one stopped the run.
    bool run_code_hooks(uint64_t pc) {
        Hook* local[8]; size_t n = 0; std::vector<Hook*> spill;  // candidates copied: callbacks may change the index
        auto add = [&](Hook* h) { if (n < 8) local[n++] = h; else spill.push_back(h); };
        auto exact = code_exact.find(pc);
        if (exact != code_exact.end()) for (Hook* h : exact->second) add(h);
        for (Hook* h : code_range_hooks) if (h->covers(pc)) add(h);
        if (!spill.empty()) { spill.insert(spill.begin(), local, local + n); n = 0; }
        Hook** list = spill.empty() ? local : spill.data();
        size_t count = spill.empty() ? n : spill.size();
        if (exact != code_exact.end() && !code_range_hooks.empty())  // two sources: restore insertion order
            std::sort(list, list + count, [](Hook* a, Hook* b) { return a->seq < b->seq; });
        for (size_t i = 0; i < count; i++) {
            Hook* h = list[i];
            if (h->deleted) continue;
            reinterpret_cast<uc_cb_hookcode_t>(h->callback)(this, pc, 4, h->user);
            if (stop_requested || pending != UC_ERR_OK) return true;
        }
        return false;
    }

    // ------------------------------------------------------------------ instruction substitution
    static uint32_t rewrite(uint32_t w) {
        if ((w & 0xffffc000u) == 0xdac10000u) {  // PACIA..AUTDB: keys off -> Xd unchanged
            bool z = (w >> 13) & 1;
            if (!z || ((w >> 5) & 31) == 31) return NOP;  // a Z form with Rn != 31 is unallocated: leave it to Unicorn
        }
        // XPACI / XPACD: Unicorn 2.1.4 (macrun's CPU model) returns the input unchanged for every pointer shape (measured:
        // tagged, top-bit, bit-55 and all-ones inputs), so the identity is exactly its behaviour.
        if ((w & 0xfffffbe0u) == 0xdac143e0u) return NOP;
        switch (w) {  // hint-space PAC: PACIASP/PACIBSP/AUTIASP/AUTIBSP, *1716, *Z, XPACLRI (identity as above)
        case 0xd503211fu: case 0xd503215fu: case 0xd503219fu: case 0xd50321dfu: case 0xd503231fu: case 0xd503235fu:
        case 0xd503239fu: case 0xd50323dfu: case 0xd503233fu: case 0xd503237fu: case 0xd50323bfu: case 0xd50323ffu:
        case 0xd50320ffu: return NOP;
        }
        if (w == 0xd65f0bffu || w == 0xd65f0fffu) return RET;  // RETAA / RETAB
        if ((w & 0xffdff800u) == 0xd71f0800u || (w & 0xffdff81fu) == 0xd61f081fu) {  // BRA* / BLRA* (incl. Z)
            uint32_t n = (w >> 5) & 31;
            if (n != 31) return ((w & (1u << 21)) ? 0xd63f0000u : 0xd61f0000u) | (n << 5);
        }
        if ((w & 0xff200400u) == 0xf8200400u) {  // LDRAA / LDRAB (keys off: a plain load from Xn + offset)
            uint32_t t = w & 31, n = (w >> 5) & 31, wb = (w >> 11) & 1;
            int64_t imm = int64_t((((w >> 22) & 1) << 9) | ((w >> 12) & 0x1ff));
            if (imm & 0x200) imm -= 0x400;
            int64_t off = imm * 8;
            if (!wb) {
                if (off >= 0 && off <= 32760) return 0xf9400000u | (uint32_t(off / 8) << 10) | (n << 5) | t;
                if (off >= -256 && off <= 255) return 0xf8400000u | ((uint32_t(off) & 0x1ff) << 12) | (n << 5) | t;
            } else if (off >= -256 && off <= 255 && n != t) {
                return 0xf8400c00u | ((uint32_t(off) & 0x1ff) << 12) | (n << 5) | t;  // LDR pre-index
            }
        }
        return w;
    }

    // ------------------------------------------------------------------ Dynarmic callbacks
    // Translation study (LUMENWING_DYNARMIC_CODE_LOG=<folder>, LUMENWING_DYNARMIC_CODE_RANGE=<begin>:<end> hex): instructions this
    // process translated inside the range (the dyld shared cache, identical in every task) and outside it, written to
    // <folder>/code-<pid>.txt every 16384 translated instructions. Measures what a translation cache shared between tasks could save.
    uint64_t study_b = 0, study_e = 0, study_in = 0, study_out = 0;
    std::string study_path;
    void study_setup() {
        const char* folder = getenv("LUMENWING_DYNARMIC_CODE_LOG");
        const char* range = getenv("LUMENWING_DYNARMIC_CODE_RANGE");
        if (!folder || !range) return;
        char* end = nullptr;
        study_b = strtoull(range, &end, 16);
        if (end && *end == ':') study_e = strtoull(end + 1, nullptr, 16);
        if (study_e > study_b) study_path = std::string(folder) + "/code-" + std::to_string(getpid()) + ".txt";
    }
    void study(uint64_t a) {
        if (study_path.empty()) return;
        if (a >= study_b && a < study_e) study_in++; else study_out++;
        if (((study_in + study_out) & 16383) == 0)
            if (FILE* f = fopen(study_path.c_str(), "w")) { fprintf(f, "%llu %llu\n", (unsigned long long)study_in, (unsigned long long)study_out); fclose(f); }
    }
    std::optional<uint32_t> MemoryReadCode(uint64_t a) override {
        code_reads++;
        study(a);
        const uint64_t gp = a >> 12;
        const bool fresh = code_pages.insert(gp).second;  // also a refused fetch: mapping the page later must drop the cached fault
        // `until` is an exclusive execution boundary, not an instruction
        // fetch. Match Unicorn even when that address has no executable page.
        if (!slow_mode && a == until) return BRK_TRAP;
        Region* r = find(a);
        if (!r || !(r->perms & UC_PROT_EXEC)) {
            // This translation records a fetch fault, not the bytes hashed
            // before exec. A later identical mapping must invalidate the
            // fault block rather than preserve it as verified native code.
            code_hash.erase(gp);
            if (unverified.erase(gp)) kept_dropped++;
            return std::nullopt;
        }
        if (keep_mode && (fresh || !code_hash.count(gp)) && (r->perms & UC_PROT_READ))
            code_hash[gp] = page_hash(r->host + ((gp << 12) - r->begin));  // what a later mapping must hold for this page's code to stay
        smc_guard(*r, a >> 12);
        uint32_t w;
        memcpy(&w, r->host + (a - r->begin), 4);
        if (!slow_mode && !selector_calls.empty() && a != until) {
            auto sc = selector_calls.find(a);
            if (sc != selector_calls.end() && sc->second == w) return BRK_INTRINSIC;
        }
        if (!slow_mode && (a == until || code_hooked(a))) return BRK_TRAP;
        if (!slow_mode && !dyld_index.empty()) {
            auto it = dyld_index.find(a);
            if (it != dyld_index.end() && dyld[it->second].instruction == w) return BRK_INTRINSIC;
        }
        return rewrite(w);
    }

    // An access the inline page-table path did not take: unmapped, unreadable, or straddling two pages.
    bool fault(uint64_t a, int access, size_t size, int64_t value) {
        faults++;
        Region* r = find(a);
        int unmapped = access == UC_MEM_WRITE ? UC_MEM_WRITE_UNMAPPED : access == UC_MEM_FETCH ? UC_MEM_FETCH_UNMAPPED : UC_MEM_READ_UNMAPPED;
        int want = access == UC_MEM_WRITE ? UC_HOOK_MEM_WRITE_UNMAPPED : access == UC_MEM_FETCH ? UC_HOOK_MEM_FETCH_UNMAPPED : UC_HOOK_MEM_READ_UNMAPPED;
        if (!r) {
            std::vector<Hook*> unmapped_list(unmapped_hooks);  // copied: a mapping handler may change the hooks
            for (Hook* h : unmapped_list) {
                if (h->deleted || !(h->type & want) || !h->covers(a)) continue;
                if (reinterpret_cast<uc_cb_eventmem_t>(h->callback)(this, uc_mem_type(unmapped), a, int(size), value, h->user) && find(a)) return true;
            }
            bool tlb = false;
            std::vector<Hook*> tlb_list(tlb_hooks);
            for (Hook* h : tlb_list) {
                if (h->deleted || !h->covers(a)) continue;
                uc_tlb_entry e{};
                tlb = true;
                reinterpret_cast<uc_cb_tlbevent_t>(h->callback)(this, a & PAGE_MASK, uc_mem_type(access), &e, h->user);
            }
            pending = tlb ? UC_ERR_EXCEPTION
                          : access == UC_MEM_WRITE ? UC_ERR_WRITE_UNMAPPED : access == UC_MEM_FETCH ? UC_ERR_FETCH_UNMAPPED : UC_ERR_READ_UNMAPPED;
        } else {
            pending = access == UC_MEM_WRITE ? UC_ERR_WRITE_PROT : access == UC_MEM_FETCH ? UC_ERR_FETCH_PROT : UC_ERR_READ_PROT;
        }
        jit->HaltExecution(HaltReason::MemoryAbort);
        return false;
    }
    template<typename T> T load(uint64_t a) {
        slow_loads++;
        if (any_mem_hooks) mem_hooks(UC_HOOK_MEM_READ, a, sizeof(T), 0);
        T v = load_raw<T>(a);
        if (any_mem_hooks && pending == UC_ERR_OK) {
            int64_t x = 0;
            memcpy(&x, &v, std::min<size_t>(sizeof(T), 8));
            mem_hooks(UC_HOOK_MEM_READ_AFTER, a, sizeof(T), x);
        }
        return v;
    }
    template<typename T> T load_raw(uint64_t a) {
        T v{};
        auto* p = reinterpret_cast<uint8_t*>(&v);
        for (size_t i = 0; i < sizeof(T);) {
            uint64_t x = a + i;
            Region* r = find(x);
            if (!r || !(r->perms & UC_PROT_READ)) {
                if (!fault(x, UC_MEM_READ, sizeof(T), 0)) return T{};
                continue;  // a hook mapped it: retry this byte
            }
            warm_page(*r, x);
            size_t chunk = std::min<uint64_t>(sizeof(T) - i, r->end - x);
            memcpy(p + i, r->host + (x - r->begin), chunk);
            i += chunk;
        }
        return v;
    }
    template<typename T> void store(uint64_t a, T v) {
        slow_stores++;
        if (any_mem_hooks) {
            int64_t x = 0;
            memcpy(&x, &v, std::min<size_t>(sizeof(T), 8));
            mem_hooks(UC_HOOK_MEM_WRITE, a, sizeof(T), x);
        }
        auto* p = reinterpret_cast<const uint8_t*>(&v);
        note_write(a, a + sizeof(T));
        for (size_t i = 0; i < sizeof(T);) {
            uint64_t x = a + i;
            Region* r = find(x);
            if (!r || !(r->perms & UC_PROT_WRITE)) {
                if (!fault(x, UC_MEM_WRITE, sizeof(T), 0)) return;
                continue;
            }
            warm_page(*r, x);
            size_t chunk = std::min<uint64_t>(sizeof(T) - i, r->end - x);
            memcpy(r->host + (x - r->begin), p + i, chunk);
            i += chunk;
        }
    }
    template<typename T> bool store_exclusive(uint64_t a, T v, T expected) {
        Region* r = find(a);
        if (!r || !(r->perms & UC_PROT_WRITE) || a + sizeof(T) > r->end) {
            if (!fault(a, UC_MEM_WRITE, sizeof(T), 0)) return false;
            r = find(a);
            if (!r || a + sizeof(T) > r->end) return false;
        }
        note_write(a, a + sizeof(T));
        T* p = reinterpret_cast<T*>(r->host + (a - r->begin));
        return __atomic_compare_exchange_n(p, &expected, v, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    }

    uint8_t MemoryRead8(uint64_t a) override { return load<uint8_t>(a); }
    uint16_t MemoryRead16(uint64_t a) override { return load<uint16_t>(a); }
    uint32_t MemoryRead32(uint64_t a) override { return load<uint32_t>(a); }
    uint64_t MemoryRead64(uint64_t a) override { return load<uint64_t>(a); }
    Vec MemoryRead128(uint64_t a) override { return load<Vec>(a); }
    void MemoryWrite8(uint64_t a, uint8_t v) override { store(a, v); }
    void MemoryWrite16(uint64_t a, uint16_t v) override { store(a, v); }
    void MemoryWrite32(uint64_t a, uint32_t v) override { store(a, v); }
    void MemoryWrite64(uint64_t a, uint64_t v) override { store(a, v); }
    void MemoryWrite128(uint64_t a, Vec v) override { store(a, v); }
    bool MemoryWriteExclusive8(uint64_t a, uint8_t v, uint8_t e) override { return store_exclusive(a, v, e); }
    bool MemoryWriteExclusive16(uint64_t a, uint16_t v, uint16_t e) override { return store_exclusive(a, v, e); }
    bool MemoryWriteExclusive32(uint64_t a, uint32_t v, uint32_t e) override { return store_exclusive(a, v, e); }
    bool MemoryWriteExclusive64(uint64_t a, uint64_t v, uint64_t e) override { return store_exclusive(a, v, e); }
    bool MemoryWriteExclusive128(uint64_t a, Vec v, Vec e) override {
        Region* r = find(a);
        if (!r || !(r->perms & UC_PROT_WRITE) || a + 16 > r->end) { fault(a, UC_MEM_WRITE, 16, 0); return false; }
        auto* p = reinterpret_cast<unsigned __int128*>(r->host + (a - r->begin));
        unsigned __int128 ev, nv;
        memcpy(&ev, &e, 16); memcpy(&nv, &v, 16);
        if (*p != ev) return false;  // the guest is single-threaded per Jit: compare then write
        *p = nv;
        return true;
    }

    void dispatch_interrupt(uint32_t intno) {
        bool any = false;
        Hook* local[8]; size_t n = std::min<size_t>(intr_hooks.size(), 8);
        std::vector<Hook*> many;
        if (intr_hooks.size() > 8) many = intr_hooks; else std::copy(intr_hooks.begin(), intr_hooks.begin() + n, local);
        Hook** list = many.empty() ? local : many.data(); size_t count = many.empty() ? n : many.size();
        for (size_t i = 0; i < count; i++) {
            Hook* h = list[i];
            if (h->deleted) continue;
            any = true;
            reinterpret_cast<uc_cb_hookintr_t>(h->callback)(this, intno, h->user);
            if (stop_requested || pending != UC_ERR_OK) break;
        }
        if (!any) { pending = UC_ERR_EXCEPTION; jit->HaltExecution(HR_ERROR); }
    }
    void CallSVC(uint32_t imm) override {  // pc is already past the svc, as Unicorn's EXCP_SWI
        if (imm >= 0x10000u) {  // PACGA from the macrun Dynarmic fork: 0x10000 | Rd << 10 | Rn << 5 | Rm
            pacgas++;
            unsigned rd = (imm >> 10) & 31, rn = (imm >> 5) & 31, rm = imm & 31;
            uint64_t left = rn == 31 ? 0 : jit->GetRegister(rn);
            uint64_t right = rm == 31 ? jit->GetSP() : jit->GetRegister(rm);
            if (rd != 31) jit->SetRegister(rd, siphash24(pac_k0, pac_k1, left, right) & 0xffffffff00000000ull);
            return;
        }
        svcs++;
        if (stats) { svc_by_number[int64_t(jit->GetRegister(16))]++; window_tick(); }
        dispatch_interrupt(2);
    }
    void ExceptionRaised(uint64_t pc, Dynarmic::A64::Exception e) override {
        using E = Dynarmic::A64::Exception;
        switch (e) {
        case E::Breakpoint:
            if (!slow_mode && pc != until) {  // native answers first: their addresses may also carry the Python fallback hook
                if (selector_calls.count(pc)) {
                    if (selector_answer()) return;
                    selector_fallback++;
                    if (code_hooked(pc)) { trap(pc); return; }  // the Python bridge answers the unusual case
                    jit->SetPC(pc); step_fallback(pc); return;
                }
                auto it = dyld_index.find(pc);
                if (it != dyld_index.end()) { dyld_answer(it->second); return; }
            }
            if (!slow_mode && (pc == until || code_hooked(pc))) { trap(pc); return; }
            jit->SetPC(pc);
            dispatch_interrupt(7);  // EXCP_BKPT
            return;
        case E::NoExecuteFault:
            jit->SetPC(pc);
            if (!find(pc)) {
                std::vector<Hook*> fetch_list(unmapped_hooks);  // copied: a mapping handler may change the hooks
                for (Hook* h : fetch_list) {
                    if (h->deleted || !(h->type & UC_HOOK_MEM_FETCH_UNMAPPED) || !h->covers(pc)) continue;
                    if (reinterpret_cast<uc_cb_eventmem_t>(h->callback)(this, UC_MEM_FETCH_UNMAPPED, pc, 4, 0, h->user) && find(pc)) return;
                }
                pending = UC_ERR_FETCH_UNMAPPED;
            } else {
                pending = UC_ERR_FETCH_PROT;
            }
            jit->HaltExecution(HR_ERROR);
            return;
        case E::WaitForInterrupt: case E::WaitForEvent: case E::SendEvent: case E::SendEventLocal: case E::Yield:
            return;  // pc is past the hint
        default:  // UnallocatedEncoding, ReservedValue, UnpredictableInstruction: let Unicorn decide
            step_fallback(pc);
            return;
        }
    }
    void InterpreterFallback(uint64_t pc, size_t n) override {
        for (size_t i = 0; i < n && pending == UC_ERR_OK && !stop_requested; i++) {
            uint64_t at = i ? jit->GetPC() : pc;
            if (!step_fallback(at)) break;
        }
    }
    void DataCacheOperationRaised(Dynarmic::A64::DataCacheOperation op, uint64_t a) override {
        if (op == Dynarmic::A64::DataCacheOperation::ZeroByVA) {  // DC ZVA, 64-byte blocks (DCZID_EL0 = 4)
            uint64_t b = a & ~uint64_t(63);
            Region* r = find(b);
            if (r && (r->perms & UC_PROT_WRITE) && b + 64 <= r->end) { note_write(b, b + 64); memset(r->host + (b - r->begin), 0, 64); zva_fast++; return; }
            for (int i = 0; i < 8 && pending == UC_ERR_OK; i++) store<uint64_t>(b + 8 * i, 0);
        }
    }
    void InstructionCacheOperationRaised(Dynarmic::A64::InstructionCacheOperation op, uint64_t a) override {
        ic_ops++;
        if (op == Dynarmic::A64::InstructionCacheOperation::InvalidateByVAToPoU) jit->InvalidateCacheRange(a & ~uint64_t(63), 64);
        else { cache_clears++; jit->ClearCache(); }
        code_pages.clear();
    }
    bool quantum_counting = false;
    uc_cb_hookcode_t quantum_poll = nullptr;
    void* quantum_state = nullptr;
    void AddTicks(uint64_t) override {
        if (quantum_poll && !stop_requested && pending == UC_ERR_OK) {
            const uint64_t pc = jit->GetPC();
            // A completed endpoint, trap or fault already returned control.
            // Do not replace that event with a synthetic scheduler stop.
            if (pc != until) quantum_poll(this, pc, 0, quantum_state);
        }
    }
    uint64_t GetTicksRemaining() override {
        return quantum_poll ? 32768 : uint64_t(1) << 62;
    }
    uint64_t GetCNTPCT() override { return monotonic_ns() / 16; }

    // x0 = answer, then return to the caller: exactly the Unicorn build's HELPER(macrun_dyld).
    void dyld_answer(uint32_t index) {
        dyld_calls[index]++;
        const DyldRecord& r = dyld[index];
        uint64_t a = jit->GetRegister(0), b = jit->GetRegister(1), v = r.value;
        if (r.kind == 1) v = uint32_t(a);
        else if (r.kind == 2) { uint32_t p = uint32_t(a); v = p == 7 || p == 8 || p == 9 || p == 12; }
        else if (r.kind == 3) {
            uint32_t platform = uint32_t(a);
            v = platform == UINT32_MAX ? r.auxiliary >= (a >> 32) : (uint32_t(r.value) == platform && (r.value >> 32) >= (a >> 32));
        } else if (r.kind == 4) v = uint32_t(a) == uint32_t(b) && (a >> 32) >= (b >> 32);
        else if (r.kind == 7) jit->SetRegister(1, r.auxiliary);
        jit->SetRegister(0, v);
        jit->SetPC(jit->GetRegister(30));
    }

    // _dyld_get_objc_selector(const char*): the shared cache's unique selector string for the name, or 0
    // (dyld_cache.objc_selector / _objc_selector_uncached, same table walk). False: let the bridge answer.
    bool selector_answer() {
        uint8_t name[4097];
        uint64_t p = jit->GetRegister(0);
        size_t n = 0;
        for (; n < sizeof name; n++) {
            Region* r = find(p + n);
            if (!r) return false;
            name[n] = r->host[p + n - r->begin];
            if (!name[n]) break;
        }
        if (n == sizeof name) return false;
        uint32_t h[6]; uint64_t salt;
        if (copy(selector_table, h, 24, false) || copy(selector_table + 24, &salt, 8, false)) return false;
        uint32_t capacity = h[1], shift = h[3], mask = h[4];
        uint64_t value = jenkins_lookup8(name, n, salt);
        uint8_t tab; uint32_t scramble; int32_t offset;
        if (copy(selector_table + 32 + 1024 + (value & mask), &tab, 1, false)) return false;
        if (copy(selector_table + 32 + uint64_t(tab) * 4, &scramble, 4, false)) return false;
        uint64_t index = ((value >> shift) & 0xffffffffull) ^ scramble;
        uint64_t answer = 0;
        if (index < capacity) {
            if (copy(selector_table + 32 + 1024 + uint64_t(mask) + 1 + capacity + index * 4, &offset, 4, false)) return false;
            uint64_t address = selector_table + int64_t(offset);
            std::vector<uint8_t> candidate(n + 1);
            if (!copy(address, candidate.data(), n + 1, false) && !memcmp(candidate.data(), name, n) && candidate[n] == 0) answer = address;
        }
        selector_native++;
        jit->SetRegister(0, answer);
        jit->SetPC(jit->GetRegister(30));
        return true;
    }

    // A code-hook or `until` BRK at pc.
    void trap(uint64_t pc) {
        hook_traps++;
        if (stats) { trap_by_pc[pc]++; window_tick(); }
        jit->SetPC(pc);
        if (pc == until) { jit->HaltExecution(HR_UNTIL); return; }
        if (run_code_hooks(pc)) return;
        if (jit->GetPC() != pc) return;  // a hook redirected the guest
        step_fallback(pc);               // run the instruction the BRK stands for
    }

    // ------------------------------------------------------------------ state
    State save() const {
        State s;
        auto x = jit->GetRegisters();
        std::copy(x.begin(), x.end(), s.x);
        s.sp = jit->GetSP(); s.pc = jit->GetPC();
        s.pstate = jit->GetPstate(); s.fpcr = jit->GetFpcr(); s.fpsr = jit->GetFpsr();
        s.tpidr = tpidr; s.tpidrro = tpidrro;
        auto v = jit->GetVectors();
        std::copy(v.begin(), v.end(), s.v);
        return s;
    }
    void restore(const State& s) {
        std::array<uint64_t, 31> x;
        std::copy(s.x, s.x + 31, x.begin());
        jit->SetRegisters(x);
        jit->SetSP(s.sp); jit->SetPC(s.pc);
        jit->SetPstate(s.pstate); jit->SetFpcr(s.fpcr); jit->SetFpsr(s.fpsr);
        tpidr = s.tpidr; tpidrro = s.tpidrro;
        std::array<Vec, 32> v;
        std::copy(s.v, s.v + 32, v.begin());
        jit->SetVectors(v);
    }

    // ------------------------------------------------------------------ fallback single step
    static bool fb_unmapped(uc_engine*, uc_mem_type type, uint64_t a, int, int64_t, void* user) {
        auto* self = static_cast<uc_struct*>(user);
        Region* r = self->find(a);
        if (!r) { self->fb_fault_addr = a; self->fb_fault_type = type; return false; }
        uint64_t page = a & PAGE_MASK;
        if (fallback().map_ptr(self->fb, page, PAGE, UC_PROT_ALL, r->host + (page - r->begin)) != UC_ERR_OK) return false;
        self->fb_pages.insert(page >> 12);
        if (self->watch_pages.count(page >> 12)) self->always_dirty.insert(page >> 12);
        return true;
    }
    static void fb_interrupt(uc_engine* fb, uint32_t intno, void* user) {
        static_cast<uc_struct*>(user)->fb_intno = int(intno);
        fallback().emu_stop(fb);
    }
    bool fb_open() {
        if (fb) return true;
        Fallback& f = fallback();
        if (!f.ok || f.open(UC_ARCH_ARM64, UC_MODE_ARM, &fb) != UC_ERR_OK) { fb = nullptr; return false; }
        f.ctl(fb, uc_control_type(UC_CTL_WRITE(UC_CTL_CPU_MODEL, 1)), int(UC_CPU_ARM64_MAX));
        f.ctl(fb, uc_control_type(UC_CTL_WRITE(UC_CTL_UC_PAGE_SIZE, 1)), uint32_t(PAGE));
        uc_hook h;
        f.hook_add(fb, &h, UC_HOOK_MEM_UNMAPPED, reinterpret_cast<void*>(&fb_unmapped), this, 1, 0);
        f.hook_add(fb, &h, UC_HOOK_INTR, reinterpret_cast<void*>(&fb_interrupt), this, 1, 0);
        return true;
    }
    static const std::vector<int>& fb_ids() {
        static std::vector<int> ids = [] {
            std::vector<int> v;
            for (int i = UC_ARM64_REG_X0; i <= UC_ARM64_REG_X28; i++) v.push_back(i);
            for (int i : {UC_ARM64_REG_X29, UC_ARM64_REG_X30, UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_NZCV, UC_ARM64_REG_FPCR,
                          UC_ARM64_REG_FPSR, UC_ARM64_REG_TPIDR_EL0, UC_ARM64_REG_TPIDRRO_EL0}) v.push_back(i);
            for (int i = UC_ARM64_REG_Q0; i <= UC_ARM64_REG_Q31; i++) v.push_back(i);
            return v;
        }();
        return ids;
    }
    // Executes the guest instruction at pc on the real Unicorn. Returns false if the run must stop.
    bool step_fallback(uint64_t pc) {
        fallback_steps++;
        if (stats) {
            uint32_t w = 0;
            if (Region* r = find(pc)) memcpy(&w, r->host + (pc - r->begin), 4);
            fallback_by_class[w & 0xffc00000u]++;
            fallback_example.emplace(w & 0xffc00000u, w);
        }
        if (!fb_open()) { pending = UC_ERR_EXCEPTION; jit->HaltExecution(HR_ERROR); return false; }
        Fallback& f = fallback();
        State s = save();
        s.pc = pc;
        const auto& ids = fb_ids();
        std::vector<uint64_t> scalars(ids.size() * 2);
        std::vector<void*> vals(ids.size());
        uint32_t nzcv = s.pstate & 0xf0000000u, fpcr = s.fpcr, fpsr = s.fpsr;
        size_t k = 0;
        for (int i = 0; i < 31; i++) vals[k++] = &s.x[i < 29 ? i : i];
        // ids order: X0..X28, X29, X30, SP, PC, NZCV, FPCR, FPSR, TPIDR, TPIDRRO, Q0..Q31
        vals[31] = &s.sp; vals[32] = &s.pc; vals[33] = &nzcv; vals[34] = &fpcr; vals[35] = &fpsr; vals[36] = &s.tpidr; vals[37] = &s.tpidrro;
        for (int i = 0; i < 32; i++) vals[38 + i] = &s.v[i];
        f.write_batch(fb, ids.data(), vals.data(), int(ids.size()));
        fb_intno = -1; fb_fault_addr = 0;
        uc_err e = f.emu_start(fb, pc, 0, 0, 1);
        f.read_batch(fb, ids.data(), vals.data(), int(ids.size()));
        s.pstate = (s.pstate & 0x0fffffffu) | (nzcv & 0xf0000000u);
        s.fpcr = fpcr; s.fpsr = fpsr;
        if (e == UC_ERR_READ_UNMAPPED || e == UC_ERR_WRITE_UNMAPPED || e == UC_ERR_FETCH_UNMAPPED) {
            jit->SetPC(pc);  // nothing retired
            fault(fb_fault_addr ? fb_fault_addr : pc, e == UC_ERR_WRITE_UNMAPPED ? UC_MEM_WRITE : e == UC_ERR_FETCH_UNMAPPED ? UC_MEM_FETCH : UC_MEM_READ, 1, 0);
            return false;
        }
        restore(s);
        if (fb_intno >= 0) { dispatch_interrupt(uint32_t(fb_intno)); return pending == UC_ERR_OK && !stop_requested; }
        if (e != UC_ERR_OK) { pending = e; jit->HaltExecution(HR_ERROR); return false; }
        return true;
    }

    // ------------------------------------------------------------------ emu_start
    uc_err run(uint64_t begin, uint64_t until_addr, uint64_t timeout_us, size_t count) {
        if (until_addr != until) {
            until_moves++;
            uint64_t old = until;
            until = until_addr;
            if (old) jit->InvalidateCacheRange(old, 4);
            jit->InvalidateCacheRange(until, 4);
        }
        smc_drain();
        jit->ClearHalt(HR_SMC);
        jit->SetPC(begin);
        stop_requested = false;
        pending = UC_ERR_OK;
        jit->ClearHalt(HR_STOP); jit->ClearHalt(HR_UNTIL); jit->ClearHalt(HR_ERROR); jit->ClearHalt(HR_TIMEOUT);
        jit->ClearHalt(HaltReason::MemoryAbort);
        running = true;

        std::mutex m; std::condition_variable cv; bool done = false;
        std::thread timer;
        if (timeout_us) timer = std::thread([&] {
            std::unique_lock<std::mutex> l(m);
            if (!cv.wait_for(l, std::chrono::microseconds(timeout_us), [&] { return done; })) { stop_requested = true; jit->HaltExecution(HR_TIMEOUT); }
        });

        if (count || code_hooks_global) run_stepped(count);
        else {
            for (;;) {
                HaltReason hr = jit->Run();
                if (Dynarmic::Has(hr, HR_SMC)) { jit->ClearHalt(HR_SMC); smc_drain(); }
                if (pending != UC_ERR_OK || stop_requested) break;
                if (Dynarmic::Has(hr, HR_UNTIL) || Dynarmic::Has(hr, HR_STOP) || Dynarmic::Has(hr, HR_ERROR) || Dynarmic::Has(hr, HR_TIMEOUT)) break;
                if (Dynarmic::Has(hr, HaltReason::MemoryAbort)) { if (pending == UC_ERR_OK) jit->ClearHalt(HaltReason::MemoryAbort); else break; }
            }
        }
        if (timer.joinable()) { { std::lock_guard<std::mutex> l(m); done = true; } cv.notify_all(); timer.join(); }
        running = false;
        jit->ClearHalt(HR_STOP); jit->ClearHalt(HR_UNTIL); jit->ClearHalt(HR_ERROR); jit->ClearHalt(HR_TIMEOUT);
        jit->ClearHalt(HaltReason::MemoryAbort);
        return pending;
    }
    void run_stepped(size_t count) {
        slow_mode = true;
        size_t n = 0;
        while (!stop_requested && pending == UC_ERR_OK) {
            uint64_t pc = jit->GetPC();
            if (pc == until) break;
            if (count && n >= count) break;
            if (!find(pc)) {  // as Unicorn: the fetch faults (and may be mapped by a handler) before any code hook runs
                bool mapped = false;
                for (size_t i = 0; i < hooks.size() && !mapped; i++) {
                    Hook* h = hooks[i].get();
                    if (h->deleted || !(h->type & UC_HOOK_MEM_FETCH_UNMAPPED) || !h->covers(pc)) continue;
                    mapped = reinterpret_cast<uc_cb_eventmem_t>(h->callback)(this, UC_MEM_FETCH_UNMAPPED, pc, 4, 0, h->user) && find(pc);
                }
                if (!mapped) { pending = UC_ERR_FETCH_UNMAPPED; break; }
            }
            if (code_hooks_global || code_hooked(pc)) {
                if (run_code_hooks(pc)) break;
                if (jit->GetPC() != pc) continue;
            }
            HaltReason hr = jit->Step();
            n++;
            if (Dynarmic::Has(hr, HR_SMC)) { jit->ClearHalt(HR_SMC); smc_drain(); }
            if (Dynarmic::Has(hr, HR_STOP) || Dynarmic::Has(hr, HR_ERROR) || Dynarmic::Has(hr, HR_TIMEOUT)) break;
        }
        slow_mode = false;
    }
};

// ====================================================================== registers
namespace {
bool vec_reg(int id, int& index, size_t& bytes) {
    if (id >= UC_ARM64_REG_Q0 && id <= UC_ARM64_REG_Q31) { index = id - UC_ARM64_REG_Q0; bytes = 16; return true; }
    if (id >= UC_ARM64_REG_V0 && id <= UC_ARM64_REG_V31) { index = id - UC_ARM64_REG_V0; bytes = 16; return true; }
    if (id >= UC_ARM64_REG_D0 && id <= UC_ARM64_REG_D31) { index = id - UC_ARM64_REG_D0; bytes = 8; return true; }
    if (id >= UC_ARM64_REG_S0 && id <= UC_ARM64_REG_S31) { index = id - UC_ARM64_REG_S0; bytes = 4; return true; }
    if (id >= UC_ARM64_REG_H0 && id <= UC_ARM64_REG_H31) { index = id - UC_ARM64_REG_H0; bytes = 2; return true; }
    if (id >= UC_ARM64_REG_B0 && id <= UC_ARM64_REG_B31) { index = id - UC_ARM64_REG_B0; bytes = 1; return true; }
    return false;
}
int gpr(int id) {
    if (id >= UC_ARM64_REG_X0 && id <= UC_ARM64_REG_X28) return id - UC_ARM64_REG_X0;
    if (id == UC_ARM64_REG_X29) return 29;
    if (id == UC_ARM64_REG_X30) return 30;
    return -1;
}
int wreg(int id) { return (id >= UC_ARM64_REG_W0 && id <= UC_ARM64_REG_W30) ? id - UC_ARM64_REG_W0 : -1; }
bool cp_thread_reg(const uc_arm64_cp_reg* c, bool& ro) {
    if (c->op0 == 3 && c->op1 == 3 && c->crn == 13 && c->crm == 0 && (c->op2 == 2 || c->op2 == 3)) { ro = c->op2 == 3; return true; }
    return false;
}

// Register access on a State (contexts) or on the live CPU, through one accessor.
struct Access {
    virtual uint64_t x(int) = 0; virtual void x(int, uint64_t) = 0;
    virtual uint64_t sp() = 0; virtual void sp(uint64_t) = 0;
    virtual uint64_t pc() = 0; virtual void pc(uint64_t) = 0;
    virtual uint32_t pstate() = 0; virtual void pstate(uint32_t) = 0;
    virtual uint32_t fpcr() = 0; virtual void fpcr(uint32_t) = 0;
    virtual uint32_t fpsr() = 0; virtual void fpsr(uint32_t) = 0;
    virtual uint64_t& tpidr() = 0; virtual uint64_t& tpidrro() = 0;
    virtual Vec v(int) = 0; virtual void v(int, Vec) = 0;
    virtual ~Access() = default;
};
struct Live final : Access {
    uc_struct* u;
    explicit Live(uc_struct* u) : u(u) {}
    uint64_t x(int i) override { return u->jit->GetRegister(i); }
    void x(int i, uint64_t v) override { u->jit->SetRegister(i, v); }
    uint64_t sp() override { return u->jit->GetSP(); }
    void sp(uint64_t v) override { u->jit->SetSP(v); }
    uint64_t pc() override { return u->jit->GetPC(); }
    void pc(uint64_t v) override { u->jit->SetPC(v); }
    uint32_t pstate() override { return u->jit->GetPstate(); }
    void pstate(uint32_t v) override { u->jit->SetPstate(v); }
    uint32_t fpcr() override { return u->jit->GetFpcr(); }
    void fpcr(uint32_t v) override { u->jit->SetFpcr(v); }
    uint32_t fpsr() override { return u->jit->GetFpsr(); }
    void fpsr(uint32_t v) override { u->jit->SetFpsr(v); }
    uint64_t& tpidr() override { return u->tpidr; }
    uint64_t& tpidrro() override { return u->tpidrro; }
    Vec v(int i) override { return u->jit->GetVector(i); }
    void v(int i, Vec x) override { u->jit->SetVector(i, x); }
};
struct Saved final : Access {
    State* s;
    explicit Saved(State* s) : s(s) {}
    uint64_t x(int i) override { return s->x[i]; }
    void x(int i, uint64_t v) override { s->x[i] = v; }
    uint64_t sp() override { return s->sp; }
    void sp(uint64_t v) override { s->sp = v; }
    uint64_t pc() override { return s->pc; }
    void pc(uint64_t v) override { s->pc = v; }
    uint32_t pstate() override { return s->pstate; }
    void pstate(uint32_t v) override { s->pstate = v; }
    uint32_t fpcr() override { return s->fpcr; }
    void fpcr(uint32_t v) override { s->fpcr = v; }
    uint32_t fpsr() override { return s->fpsr; }
    void fpsr(uint32_t v) override { s->fpsr = v; }
    uint64_t& tpidr() override { return s->tpidr; }
    uint64_t& tpidrro() override { return s->tpidrro; }
    Vec v(int i) override { return s->v[i]; }
    void v(int i, Vec x) override { s->v[i] = x; }
};

uc_err reg_read(Access& a, int id, void* out) {
    int i = gpr(id);
    if (i >= 0) { *static_cast<uint64_t*>(out) = a.x(i); return UC_ERR_OK; }
    if ((i = wreg(id)) >= 0) { *static_cast<uint32_t*>(out) = uint32_t(a.x(i)); return UC_ERR_OK; }
    size_t bytes;
    if (vec_reg(id, i, bytes)) { Vec v = a.v(i); memcpy(out, v.data(), bytes); return UC_ERR_OK; }
    switch (id) {
    case UC_ARM64_REG_SP: *static_cast<uint64_t*>(out) = a.sp(); return UC_ERR_OK;
    case UC_ARM64_REG_PC: *static_cast<uint64_t*>(out) = a.pc(); return UC_ERR_OK;
    case UC_ARM64_REG_NZCV: *static_cast<uint32_t*>(out) = a.pstate() & 0xf0000000u; return UC_ERR_OK;
    case UC_ARM64_REG_PSTATE: *static_cast<uint32_t*>(out) = a.pstate() & 0xf0000000u; return UC_ERR_OK;
    case UC_ARM64_REG_FPCR: *static_cast<uint32_t*>(out) = a.fpcr(); return UC_ERR_OK;
    case UC_ARM64_REG_FPSR: *static_cast<uint32_t*>(out) = a.fpsr(); return UC_ERR_OK;
    case UC_ARM64_REG_TPIDR_EL0: *static_cast<uint64_t*>(out) = a.tpidr(); return UC_ERR_OK;
    case UC_ARM64_REG_TPIDRRO_EL0: *static_cast<uint64_t*>(out) = a.tpidrro(); return UC_ERR_OK;
    case UC_ARM64_REG_XZR: *static_cast<uint64_t*>(out) = 0; return UC_ERR_OK;
    case UC_ARM64_REG_WZR: *static_cast<uint32_t*>(out) = 0; return UC_ERR_OK;
    case UC_ARM64_REG_CP_REG: {
        auto* c = static_cast<uc_arm64_cp_reg*>(out);
        bool ro;
        if (!cp_thread_reg(c, ro)) return UC_ERR_ARG;
        c->val = ro ? a.tpidrro() : a.tpidr();
        return UC_ERR_OK;
    }
    default: return UC_ERR_ARG;
    }
}
uc_err reg_write(Access& a, int id, const void* in) {
    int i = gpr(id);
    if (i >= 0) { a.x(i, *static_cast<const uint64_t*>(in)); return UC_ERR_OK; }
    if ((i = wreg(id)) >= 0) { a.x(i, *static_cast<const uint32_t*>(in)); return UC_ERR_OK; }
    size_t bytes;
    if (vec_reg(id, i, bytes)) { Vec v = a.v(i); memcpy(v.data(), in, bytes); a.v(i, v); return UC_ERR_OK; }
    switch (id) {
    case UC_ARM64_REG_SP: a.sp(*static_cast<const uint64_t*>(in)); return UC_ERR_OK;
    case UC_ARM64_REG_PC: a.pc(*static_cast<const uint64_t*>(in)); return UC_ERR_OK;
    case UC_ARM64_REG_NZCV: case UC_ARM64_REG_PSTATE:
        a.pstate((a.pstate() & 0x0fffffffu) | (*static_cast<const uint32_t*>(in) & 0xf0000000u)); return UC_ERR_OK;
    case UC_ARM64_REG_FPCR: a.fpcr(*static_cast<const uint32_t*>(in)); return UC_ERR_OK;
    case UC_ARM64_REG_FPSR: a.fpsr(*static_cast<const uint32_t*>(in)); return UC_ERR_OK;
    case UC_ARM64_REG_TPIDR_EL0: a.tpidr() = *static_cast<const uint64_t*>(in); return UC_ERR_OK;
    case UC_ARM64_REG_TPIDRRO_EL0: a.tpidrro() = *static_cast<const uint64_t*>(in); return UC_ERR_OK;
    case UC_ARM64_REG_XZR: case UC_ARM64_REG_WZR: return UC_ERR_OK;
    case UC_ARM64_REG_CP_REG: {
        auto* c = static_cast<const uc_arm64_cp_reg*>(in);
        bool ro;
        if (!cp_thread_reg(c, ro)) return UC_ERR_ARG;
        (ro ? a.tpidrro() : a.tpidr()) = c->val;
        return UC_ERR_OK;
    }
    default: return UC_ERR_ARG;
    }
}
}  // namespace

// ====================================================================== C API
extern "C" {

UNICORN_EXPORT unsigned int uc_version(unsigned int* major, unsigned int* minor) {
    if (major) *major = UC_API_MAJOR;
    if (minor) *minor = UC_API_MINOR;
    return (UC_API_MAJOR << 24) + (UC_API_MINOR << 16) + (UC_API_PATCH << 8) + UC_API_EXTRA;
}
UNICORN_EXPORT bool uc_arch_supported(uc_arch arch) { return arch == UC_ARCH_ARM64; }

static uc_struct* g_parked = nullptr;  // LUMENWING_DYNARMIC_KEEP=1: the engine an exec parked, for this process's next uc_open

UNICORN_EXPORT uc_err uc_open(uc_arch arch, uc_mode mode, uc_engine** out) {
    if (arch != UC_ARCH_ARM64) return UC_ERR_ARCH;
    if (mode & UC_MODE_BIG_ENDIAN) return UC_ERR_MODE;
    if (g_parked && g_parked->mode == mode) {  // the new image after an exec: same translations of the kept range
        auto* u = g_parked; g_parked = nullptr; u->parked = false;
        *out = u;
        return UC_ERR_OK;
    }
    auto* u = new (std::nothrow) uc_struct(mode);
    if (!u) return UC_ERR_NOMEM;
    if (!u->init()) { delete u; return UC_ERR_NOMEM; }
    *out = u;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_close(uc_engine* uc) {
    // A parked engine, or one taken back after parking, may still be closed by the old image's Python wrapper: never free it (the
    // process ends with os._exit anyway).
    if (uc && uc->ever_parked) return UC_ERR_OK;
    if (uc && (uc->mirror_bytes_copied || uc->mirror_bytes_skipped))
        fprintf(stderr, "unicorn-dynarmic: mirror bytes copied=%llu skipped=%llu\n",(unsigned long long)uc->mirror_bytes_copied, (unsigned long long)uc->mirror_bytes_skipped);
    if (uc && uc->stats) {
        fprintf(stderr, "unicorn-dynarmic: code_reads=%llu cache_clears=%llu range_invalidations=%llu until_moves=%llu ic_ops=%llu\n", (unsigned long long)uc->code_reads, (unsigned long long)uc->cache_clears, (unsigned long long)uc->range_invalidations, (unsigned long long)uc->until_moves, (unsigned long long)uc->ic_ops);
        fprintf(stderr, "unicorn-dynarmic: fallback_steps=%llu hook_traps=%llu faults=%llu svcs=%llu pacga=%llu slow_loads=%llu slow_stores=%llu smc=%llu\n",
                (unsigned long long)uc->fallback_steps, (unsigned long long)uc->hook_traps, (unsigned long long)uc->faults, (unsigned long long)uc->svcs,
                (unsigned long long)uc->pacgas, (unsigned long long)uc->slow_loads, (unsigned long long)uc->slow_stores, (unsigned long long)uc->smc_faults);
        std::vector<std::pair<uint64_t, uint32_t>> v;
        for (auto& [k, n] : uc->fallback_by_class) v.emplace_back(n, k);
        std::sort(v.rbegin(), v.rend());
        if (uc->win_state == 2) {
            double secs = uc->win_end_s - uc->win_begin_s;
            std::vector<std::pair<uint64_t, int64_t>> ws; std::vector<std::pair<uint64_t, uint64_t>> wt;
            for (auto& [k, n] : uc->win_svc_end) { uint64_t d = n - (uc->win_svc_begin.count(k) ? uc->win_svc_begin[k] : 0); if (d) ws.emplace_back(d, k); }
            for (auto& [k, n] : uc->win_trap_end) { uint64_t d = n - (uc->win_trap_begin.count(k) ? uc->win_trap_begin[k] : 0); if (d) wt.emplace_back(d, k); }
            std::sort(ws.rbegin(), ws.rend()); std::sort(wt.rbegin(), wt.rend());
            uint64_t ts = 0, tt = 0; for (auto& x : ws) ts += x.first; for (auto& x : wt) tt += x.first;
            fprintf(stderr, "unicorn-dynarmic: window %.1f s: svcs %llu (%.0f/s) traps %llu (%.0f/s) translated instructions %llu\n", secs, (unsigned long long)ts, ts / secs, (unsigned long long)tt, tt / secs, (unsigned long long)(uc->win_code_end - uc->win_code_begin));
            for (size_t i = 0; i < ws.size() && i < 15; i++) fprintf(stderr, "unicorn-dynarmic: window svc x16=%lld %llu\n", (long long)ws[i].second, (unsigned long long)ws[i].first);
            for (size_t i = 0; i < wt.size() && i < 15; i++) fprintf(stderr, "unicorn-dynarmic: window trap pc=%#llx %llu\n", (unsigned long long)wt[i].second, (unsigned long long)wt[i].first);
        }
        std::vector<std::pair<uint64_t, int64_t>> sv;
        for (auto& [k, n] : uc->svc_by_number) sv.emplace_back(n, k);
        std::sort(sv.rbegin(), sv.rend());
        for (size_t i = 0; i < sv.size() && i < 20; i++) fprintf(stderr, "unicorn-dynarmic: svc x16=%lld count %llu\n", (long long)sv[i].second, (unsigned long long)sv[i].first);
        for (size_t i = 0; i < v.size() && i < 25; i++)
            fprintf(stderr, "unicorn-dynarmic: fallback class %08x count %llu example %08x\n", v[i].second, (unsigned long long)v[i].first, uc->fallback_example[v[i].second]);
    }
    delete uc;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_query(uc_engine* uc, uc_query_type type, size_t* result) {
    switch (type) {
    case UC_QUERY_MODE: *result = uc->mode; return UC_ERR_OK;
    case UC_QUERY_PAGE_SIZE: *result = uc->page_size; return UC_ERR_OK;
    case UC_QUERY_ARCH: *result = UC_ARCH_ARM64; return UC_ERR_OK;
    case UC_QUERY_TIMEOUT: *result = 0; return UC_ERR_OK;
    default: return UC_ERR_ARG;
    }
}
UNICORN_EXPORT uc_err uc_errno(uc_engine* uc) { return uc->last_error; }
UNICORN_EXPORT const char* uc_strerror(uc_err code) {
    if (fallback().strerror) return fallback().strerror(code);
    return "Unicorn (Dynarmic) error";
}

UNICORN_EXPORT uc_err uc_reg_write(uc_engine* uc, int regid, const void* value) { Live a(uc); return reg_write(a, regid, value); }
UNICORN_EXPORT uc_err uc_reg_read(uc_engine* uc, int regid, void* value) { Live a(uc); return reg_read(a, regid, value); }
UNICORN_EXPORT uc_err uc_reg_write_batch(uc_engine* uc, int const* regs, void* const* vals, int count) {
    Live a(uc);
    for (int i = 0; i < count; i++) if (uc_err e = reg_write(a, regs[i], vals[i])) return e;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_reg_read_batch(uc_engine* uc, int const* regs, void** vals, int count) {
    Live a(uc);
    for (int i = 0; i < count; i++) if (uc_err e = reg_read(a, regs[i], vals[i])) return e;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_reg_write2(uc_engine* uc, int regid, const void* value, size_t*) { return uc_reg_write(uc, regid, value); }
UNICORN_EXPORT uc_err uc_reg_read2(uc_engine* uc, int regid, void* value, size_t*) { return uc_reg_read(uc, regid, value); }

UNICORN_EXPORT uc_err uc_mem_write(uc_engine* uc, uint64_t address, const void* bytes, uint64_t size) {
    return uc->copy(address, const_cast<void*>(bytes), size_t(size), true);
}
UNICORN_EXPORT uc_err uc_mem_read(uc_engine* uc, uint64_t address, void* bytes, uint64_t size) {
    return uc->copy(address, bytes, size_t(size), false);
}
UNICORN_EXPORT uc_err uc_mem_map(uc_engine* uc, uint64_t address, size_t size, uint32_t perms) {
    return uc->map(address, size, perms, nullptr, true);
}
UNICORN_EXPORT uc_err uc_mem_map_ptr(uc_engine* uc, uint64_t address, size_t size, uint32_t perms, void* ptr) {
    if (!ptr) return UC_ERR_ARG;
    return uc->map(address, size, perms, static_cast<uint8_t*>(ptr), false);
}
UNICORN_EXPORT uc_err uc_mmio_map(uc_engine*, uint64_t, size_t, uc_cb_mmio_read_t, void*, uc_cb_mmio_write_t, void*) { return UC_ERR_ARG; }
UNICORN_EXPORT uc_err uc_mem_unmap(uc_engine* uc, uint64_t address, size_t size) { return uc->unmap(address, size); }
UNICORN_EXPORT uc_err uc_mem_protect(uc_engine* uc, uint64_t address, size_t size, uint32_t perms) { return uc->protect(address, size, perms); }
UNICORN_EXPORT uc_err uc_mem_regions(uc_engine* uc, uc_mem_region** regions, uint32_t* count) {
    *count = uint32_t(uc->regions.size());
    *regions = static_cast<uc_mem_region*>(calloc(uc->regions.size() ? uc->regions.size() : 1, sizeof(uc_mem_region)));
    size_t i = 0;
    for (auto& [b, r] : uc->regions) (*regions)[i++] = uc_mem_region{r.begin, r.end - 1, r.perms};
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_free(void* mem) { free(mem); return UC_ERR_OK; }

UNICORN_EXPORT uc_err uc_hook_add(uc_engine* uc, uc_hook* hh, int type, void* callback, void* user_data, uint64_t begin, uint64_t end, ...) {
    const int supported = UC_HOOK_INTR | UC_HOOK_CODE | UC_HOOK_MEM_UNMAPPED | UC_HOOK_TLB_FILL | UC_HOOK_MEM_READ | UC_HOOK_MEM_READ_AFTER | UC_HOOK_MEM_WRITE;
    if (type & ~supported) {  // block, slow memory and instruction hooks: not on this CPU
        if (getenv("LUMENWING_DYNARMIC_HOOK_LOG")) fprintf(stderr, "unicorn-dynarmic: refused hook type %#x range %#llx-%#llx\n", type, (unsigned long long)begin, (unsigned long long)end);
        return UC_ERR_HOOK;
    }
    auto h = std::make_unique<Hook>(Hook{type, callback, user_data, begin, end});
    h->seq = ++uc->hook_seq;
    *hh = reinterpret_cast<uc_hook>(h.get());
    uc->hooks.push_back(std::move(h));
    uc->rebuild_hook_index();
    if (type & UC_HOOK_CODE) {
        uc->rebuild_code_hook_ranges();
        if (begin > end) uc->jit->ClearCache();
        else uc->jit->InvalidateCacheRange(begin, end - begin + 4);
    }
    if (type & (uc_struct::READ_HOOKS | uc_struct::WRITE_HOOKS)) uc->refresh_watch(begin, end);
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_hook_del(uc_engine* uc, uc_hook hh) {
    for (auto& h : uc->hooks)
        if (reinterpret_cast<uc_hook>(h.get()) == hh && !h->deleted) {
            h->deleted = true;
            uc->hooks_have_deleted = true;
            uc->rebuild_hook_index();
            if (h->type & UC_HOOK_CODE) {
                uc->rebuild_code_hook_ranges();
                if (h->begin > h->end) uc->jit->ClearCache();
                else uc->jit->InvalidateCacheRange(h->begin, h->end - h->begin + 4);
            }
            if (h->type & (uc_struct::READ_HOOKS | uc_struct::WRITE_HOOKS)) uc->refresh_watch(h->begin, h->end);
            if (!uc->running) {  // never free a hook while a callback chain may be walking the list
                uc->hooks.erase(std::remove_if(uc->hooks.begin(), uc->hooks.end(), [](auto& x) { return x->deleted; }), uc->hooks.end());
                uc->hooks_have_deleted = false;
                uc->rebuild_hook_index();
            }
            return UC_ERR_OK;
        }
    return UC_ERR_OK;
}

UNICORN_EXPORT uc_err uc_emu_start(uc_engine* uc, uint64_t begin, uint64_t until, uint64_t timeout, size_t count) {
    if (!uc->unverified.empty() || uc->keep_report_due) {
        uc->drop_unverified();  // kept pages this image did not map again with the same bytes
        if (uc->keep_report_due) {
            uc->keep_report_due = false;
            if (const char* log = getenv("LUMENWING_DYNARMIC_KEEP_LOG"))
                if (FILE* f = fopen(log, "a")) {
                    fprintf(f, "%d kept %llu verified %llu dropped %llu\n", getpid(), (unsigned long long)uc->kept_pages,
                            (unsigned long long)uc->kept_verified, (unsigned long long)uc->kept_dropped);
                    fclose(f);
                }
        }
    }
    uc_err e = uc->run(begin, until, timeout, count);
    uc->last_error = e;
    if (!uc->running && uc->hooks_have_deleted) {  // only after a deletion during the run
        uc->hooks.erase(std::remove_if(uc->hooks.begin(), uc->hooks.end(), [](auto& x) { return x->deleted; }), uc->hooks.end());
        uc->hooks_have_deleted = false;
        uc->rebuild_hook_index();
    }
    return e;
}
UNICORN_EXPORT uc_err uc_emu_stop(uc_engine* uc) {
    if (!uc->running) return UC_ERR_OK;
    uc->stop_requested = true;
    uc->jit->HaltExecution(HR_STOP);
    return UC_ERR_OK;
}

UNICORN_EXPORT uc_err uc_ctl(uc_engine* uc, uc_control_type control, ...) {
    va_list args;
    va_start(args, control);
    const int type = int(control) & ((1 << 26) - 1);
    const int rw = int(uint32_t(control) >> 30);
    uc_err err = UC_ERR_OK;
    switch (type) {
    case UC_CTL_UC_MODE:
        if (rw & UC_CTL_IO_READ) *va_arg(args, int*) = uc->mode; else err = UC_ERR_ARG;
        break;
    case UC_CTL_UC_ARCH:
        if (rw & UC_CTL_IO_READ) *va_arg(args, int*) = UC_ARCH_ARM64; else err = UC_ERR_ARG;
        break;
    case UC_CTL_UC_PAGE_SIZE:
        if (rw & UC_CTL_IO_READ) *va_arg(args, uint32_t*) = uc->page_size;
        else {
            uint32_t s = va_arg(args, uint32_t);
            if (s != 4096 && s != 1024) err = UC_ERR_ARG; else uc->page_size = s;
        }
        break;
    case UC_CTL_UC_TIMEOUT:
        if (rw & UC_CTL_IO_READ) *va_arg(args, uint64_t*) = 0; else err = UC_ERR_ARG;
        break;
    case UC_CTL_CPU_MODEL:
        if (rw & UC_CTL_IO_READ) *va_arg(args, int*) = uc->cpu_model; else uc->cpu_model = va_arg(args, int);
        break;
    case UC_CTL_TB_REMOVE_CACHE: {
        uint64_t b = va_arg(args, uint64_t), e = va_arg(args, uint64_t);
        if (e > b) uc->jit->InvalidateCacheRange(b, e - b);
        break;
    }
    case UC_CTL_TB_FLUSH: uc->jit->ClearCache(); uc->code_pages.clear(); break;
    case UC_CTL_TLB_FLUSH: break;
    case UC_CTL_TLB_TYPE: uc->tlb_type = va_arg(args, int); break;
    default: err = UC_ERR_ARG; break;
    }
    va_end(args);
    return err;
}

UNICORN_EXPORT size_t uc_context_size(uc_engine*) { return sizeof(uc_context); }
UNICORN_EXPORT uc_err uc_context_alloc(uc_engine*, uc_context** context) {
    auto* c = static_cast<uc_context*>(calloc(1, sizeof(uc_context)));
    if (!c) return UC_ERR_NOMEM;
    c->size = sizeof(uc_context);
    *context = c;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_context_free(uc_context* context) { free(context); return UC_ERR_OK; }
UNICORN_EXPORT uc_err uc_context_save(uc_engine* uc, uc_context* context) { context->state = uc->save(); return UC_ERR_OK; }
UNICORN_EXPORT uc_err uc_context_restore(uc_engine* uc, uc_context* context) { uc->restore(context->state); return UC_ERR_OK; }
UNICORN_EXPORT uc_err uc_context_reg_write(uc_context* ctx, int regid, const void* value) { Saved a(&ctx->state); return reg_write(a, regid, value); }
UNICORN_EXPORT uc_err uc_context_reg_read(uc_context* ctx, int regid, void* value) { Saved a(&ctx->state); return reg_read(a, regid, value); }
UNICORN_EXPORT uc_err uc_context_reg_write_batch(uc_context* ctx, int const* regs, void* const* vals, int count) {
    Saved a(&ctx->state);
    for (int i = 0; i < count; i++) if (uc_err e = reg_write(a, regs[i], vals[i])) return e;
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_context_reg_read_batch(uc_context* ctx, int const* regs, void** vals, int count) {
    Saved a(&ctx->state);
    for (int i = 0; i < count; i++) if (uc_err e = reg_read(a, regs[i], vals[i])) return e;
    return UC_ERR_OK;
}

// Capability for paired integer returns. Older backends only write X0.
UNICORN_EXPORT int uc_macrun_dyld_pair() { return 1; }
UNICORN_EXPORT int uc_macrun_set_dyld(uc_engine* uc, const DyldRecord* records, uint32_t count) {
    if (!uc || count > 32 || (count && !records)) return UC_ERR_ARG;
    for (uint32_t i = 0; i < count; i++) {
        if (!records[i].address || (records[i].address & 3) || (records[i].kind > 4 && records[i].kind != 7)) return UC_ERR_ARG;
        for (uint32_t j = 0; j < i; j++) {
            if (records[i].address == records[j].address) return UC_ERR_ARG;
        }
    }
    for (auto& [a, i] : uc->dyld_index) uc->jit->InvalidateCacheRange(a, 4);
    uc->dyld.clear();
    if (count) uc->dyld.assign(records, records + count);
    uc->dyld_calls.assign(count, 0);
    uc->dyld_index.clear();
    for (uint32_t i = 0; i < count; i++) { uc->dyld_index[records[i].address] = i; uc->jit->InvalidateCacheRange(records[i].address, 4); }
    return UC_ERR_OK;
}
// LUMENWING_DYNARMIC_KEEP=1, at exec: park this engine for the process's next uc_open, keeping only translations of pages inside
// [keep_begin, keep_end) (the dyld shared cache). Everything per-image goes: hooks, loader intrinsics, memory, the fallback CPU,
// registers. Returns 0, or UC_ERR_ARG when keep mode is off or the engine is running.
UNICORN_EXPORT int uc_macrun_set_selector(uc_engine* uc, uint64_t call, uint64_t table, uint32_t word);
UNICORN_EXPORT int uc_macrun_park(uc_engine* uc, uint64_t keep_begin, uint64_t keep_end) {
    if (!uc || !uc->keep_mode || uc->running || keep_end <= keep_begin) return UC_ERR_ARG;
    std::vector<uc_hook> handles;
    for (auto& h : uc->hooks) if (!h->deleted) handles.push_back(reinterpret_cast<uc_hook>(h.get()));
    for (uc_hook h : handles) uc_hook_del(uc, h);  // invalidates each code hook's range
    uc_macrun_set_dyld(uc, nullptr, 0);
    uc_macrun_set_selector(uc, 0, 0, 0);
    uc->selector_table = 0;
    uc->quantum_poll = nullptr;
    uc->quantum_state = nullptr;
    if (uc->until) { uc->jit->InvalidateCacheRange(uc->until, 4); uc->until = 0; }
    for (auto it = uc->code_pages.begin(); it != uc->code_pages.end();) {
        const uint64_t a = *it << 12;
        if (a >= keep_begin && a + PAGE <= keep_end && uc->code_hash.count(*it)) { ++it; continue; }
        uc->jit->InvalidateCacheRange(a, PAGE);
        uc->code_hash.erase(*it);
        it = uc->code_pages.erase(it);
    }
    uc->smc_unguard_all();
    while (!uc->mirrors.empty()) uc->unwatch(uc->mirrors.begin());
    for (auto& [b, r] : uc->regions) uc->clear_pages(r.begin, r.end);
    uc->fb_drop(0, uint64_t(1) << VA_BITS);
    uc->regions.clear();
    if (uc->fb) { fallback().close(uc->fb); uc->fb = nullptr; uc->fb_pages.clear(); }
    State s{}; s.pstate = 0x40000000u;  // Unicorn/QEMU reset state, as init()
    uc->restore(s);
    uc->jit->ClearExclusiveState();
    uc->stop_requested = false; uc->pending = UC_ERR_OK; uc->last_error = UC_ERR_OK; uc->slow_mode = false;
    uc->smc_count = 0; uc->smc_overflow = false;
    uc->unverified.clear();
    for (uint64_t gp : uc->code_pages) uc->unverified.insert(gp);
    uc->kept_pages = uc->code_pages.size(); uc->kept_verified = uc->kept_dropped = 0;
    uc->parked = uc->ever_parked = uc->keep_report_due = true;
    g_parked = uc;
    return UC_ERR_OK;
}
// [pages kept at the last park, of them mapped again with the same bytes, dropped]
UNICORN_EXPORT void uc_macrun_keep_counts(uc_engine* uc, uint64_t* v) { v[0] = uc->kept_pages; v[1] = uc->kept_verified; v[2] = uc->kept_dropped; }
// ABI used by arm64_native_quantum.NativeQuantum. The callback observes only
// complete native blocks and asks uc_emu_stop to return to the host scheduler.
UNICORN_EXPORT int uc_macrun_set_quantum(uc_engine* uc, void* callback, void* state) {
    if (!uc || uc->running || ((callback == nullptr) != (state == nullptr))) return UC_ERR_ARG;
    if (callback && !uc->quantum_counting) return UC_ERR_ARG;
    uc->quantum_poll = reinterpret_cast<uc_cb_hookcode_t>(callback);
    uc->quantum_state = state;
    return UC_ERR_OK;
}
// Loader-only snapshot of pages still awaiting byte verification after exec.
// Mapping them through the ordinary pager verifies the old code hash; this
// never authorizes execution or preserves an unverified translation.
UNICORN_EXPORT uint64_t uc_macrun_keep_pages(uc_engine* uc, uint64_t* pages, uint64_t capacity) {
    if (!uc || uc->running) return 0;
    uint64_t written = 0;
    for (uint64_t page : uc->unverified) {
        if (pages && written < capacity) pages[written] = page << 12;
        ++written;
    }
    return written;
}
// Native _dyld_get_objc_selector at `call` (whose first word is `word`) over the cache's selector table.
UNICORN_EXPORT int uc_macrun_set_selector(uc_engine* uc, uint64_t call, uint64_t table, uint32_t word) {
    if (!call) {  // clear
        for (auto& [a, w] : uc->selector_calls) uc->jit->InvalidateCacheRange(a, 4);
        uc->selector_calls.clear();
        return UC_ERR_OK;
    }
    if (uc->selector_table && uc->selector_table != table) return UC_ERR_ARG;
    uc->selector_table = table;
    uc->selector_calls[call] = word;
    uc->jit->InvalidateCacheRange(call, 4);
    return UC_ERR_OK;
}
UNICORN_EXPORT void uc_macrun_selector_counts(uc_engine* uc, uint64_t* v) { v[0] = uc->selector_native; v[1] = uc->selector_fallback; }
UNICORN_EXPORT uint64_t uc_macrun_dyld_count(uc_engine* uc, uint32_t index) {
    return index < uc->dyld_calls.size() ? uc->dyld_calls[index] : 0;
}

// GPU buffer mirror at guest [guest, guest+length), host `host` (page aligned): track its dirty pages (all dirty now).
UNICORN_EXPORT int uc_macrun_watch_mirror(uc_engine* uc, uint64_t guest, size_t length, const void* host) {
    if ((guest & (PAGE - 1)) || (reinterpret_cast<uintptr_t>(host) & (PAGE - 1)) || !length) return UC_ERR_ARG;
    for (uint64_t a = guest; a < guest + length; a += PAGE) {
        Region* r = uc->find(a);
        if (!r || r->host + (a - r->begin) != static_cast<const uint8_t*>(host) + (a - guest)) return UC_ERR_ARG;
    }
    uc->mirrors[reinterpret_cast<uintptr_t>(host)] = uc_struct::Mirror{guest, length};
    for (uint64_t a = guest; a < guest + length; a += PAGE) { uc->watch_pages.insert(a >> 12); uc->dirty_pages.insert(a >> 12);
        if (uc->fb_pages.count(a >> 12)) uc->always_dirty.insert(a >> 12); }
    return UC_ERR_OK;
}
UNICORN_EXPORT int uc_macrun_unwatch_mirror(uc_engine* uc, const void* host) {
    auto it = uc->mirrors.find(reinterpret_cast<uintptr_t>(host));
    if (it != uc->mirrors.end()) uc->unwatch(it);
    return UC_ERR_OK;
}
// The Metal setter's mirror copy (arm64_metal_interrupt.c ABI 6): 1 = done.
UNICORN_EXPORT int uc_macrun_mirror_sync(uc_engine* uc, const void* mirror, void* contents, size_t length) {
    uc->mirror_sync(static_cast<const uint8_t*>(mirror), static_cast<uint8_t*>(contents), length);
    return 1;
}
// 1 when [address, address+size) is mapped and writable throughout (a write check without listing every region).
UNICORN_EXPORT int uc_macrun_writable(uc_engine* uc, uint64_t address, uint64_t size) {
    uint64_t a = address, e = address + size;
    while (a < e) {
        Region* r = uc->find(a);
        if (!r || !(r->perms & UC_PROT_WRITE)) return 0;
        a = r->end;
    }
    return 1;
}
// Marker: unmapped-access hooks run inside the faulting access (a handler that maps the page lets it complete), so a
// fast-memory caller can hand them over instead of handling the fault after emu_start returns.
UNICORN_EXPORT int uc_macrun_sync_faults(void) { return 1; }
UNICORN_EXPORT void uc_macrun_mirror_counts(uc_engine* uc, uint64_t* v) { v[0] = uc->mirror_bytes_copied; v[1] = uc->mirror_bytes_skipped; }

// macrun diagnostics: [fallback steps, hook traps, slow-path memory accesses, svcs]
UNICORN_EXPORT void uc_macrun_dynarmic_counts(uc_engine* uc, uint64_t* v) {
    v[0] = uc->fallback_steps; v[1] = uc->hook_traps; v[2] = uc->faults; v[3] = uc->svcs; v[4] = uc->slow_loads; v[5] = uc->slow_stores; v[6] = uc->pacgas;
}
// Top fallback instruction classes (word & 0xffc00000), for LUMENWING_DYNARMIC_STATS=1. Returns how many were written.
UNICORN_EXPORT int uc_macrun_dynarmic_fallback_classes(uc_engine* uc, uint32_t* classes, uint64_t* counts, int max) {
    std::vector<std::pair<uint64_t, uint32_t>> v;
    for (auto& [k, n] : uc->fallback_by_class) v.emplace_back(n, k);
    std::sort(v.rbegin(), v.rend());
    int n = std::min<int>(max, int(v.size()));
    for (int i = 0; i < n; i++) { classes[i] = v[i].second; counts[i] = v[i].first; }
    return n;
}

}  // extern "C"

extern "C" UNICORN_EXPORT uint64_t uc_macrun_test_lookup8(const uint8_t* key, size_t length, uint64_t level) {
    return jenkins_lookup8(key, length, level);
}
