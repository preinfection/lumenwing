#!/usr/bin/env bash
# Build script for the macrun Dynarmic ARM64->x86-64 JIT spike.
#
# Fork comparison (checked 2026-11-17):
#   - lioncash/dynarmic:   archived=true,  last commit 2024-03-03 (a41c3802)
#   - azahar-emu/dynarmic: archived=false, last commit 2026-09-26 (a4660158)  <-- SELECTED
#
# Sandbox directory (isolated from /root/macrun-tools/unicorn-fast and unicorn-src):
#   /root/macrun-tools/dynarmic-spike/

set -euo pipefail

SPIKE_DIR="${DYNARMIC_SPIKE_DIR:-/root/macrun-tools/dynarmic-spike}"
DYNARMIC_REPO="https://github.com/azahar-emu/dynarmic.git"
JOBS="${JOBS:-$(nproc)}"

mkdir -p "${SPIKE_DIR}/shim"

echo "[1/4] Preparing azahar-emu/dynarmic in ${SPIKE_DIR}/dynarmic ..."
if [ ! -d "${SPIKE_DIR}/dynarmic/.git" ]; then
    git clone --depth 1 "${DYNARMIC_REPO}" "${SPIKE_DIR}/dynarmic"
fi

cd "${SPIKE_DIR}/dynarmic"
git submodule update --init --depth 1 \
    externals/fmt \
    externals/mcl \
    externals/robin-map \
    externals/xbyak \
    externals/zycore \
    externals/zydis

echo "[2/4] Configuring & building Dynarmic (A64 frontend, Release, PIC) ..."
cmake -S "${SPIKE_DIR}/dynarmic" -B "${SPIKE_DIR}/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    -DCMAKE_INSTALL_PREFIX="${SPIKE_DIR}/install" \
    -DDYNARMIC_TESTS=OFF \
    -DDYNARMIC_FRONTENDS=A64 \
    -DDYNARMIC_USE_BUNDLED_EXTERNALS=ON \
    -DDYNARMIC_WARNINGS_AS_ERRORS=OFF

ninja -C "${SPIKE_DIR}/build" -j"${JOBS}" install

echo "[3/4] Writing C ABI shim ${SPIKE_DIR}/shim/dynarmic_c_api.cpp ..."
cat > "${SPIKE_DIR}/shim/dynarmic_c_api.cpp" <<'EOF'
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>

#include <sys/mman.h>
#include <unistd.h>

#include "dynarmic/interface/A64/a64.h"
#include "dynarmic/interface/A64/config.h"
#include "dynarmic/interface/halt_reason.h"

namespace {

constexpr size_t FASTMEM_BITS = 36;                 // 64 GiB virtual fastmem arena
constexpr uint64_t FASTMEM_SIZE = 1ULL << FASTMEM_BITS;
constexpr uint64_t HOST_PAGE_SIZE = 4096ULL;
constexpr uint64_t HOST_PAGE_MASK = ~(HOST_PAGE_SIZE - 1ULL);

struct SpikeJit final : public Dynarmic::A64::UserCallbacks {
    uint8_t* fastmem_base = nullptr;
    std::unordered_set<uint64_t> mapped_pages;      // 4 KiB page numbers mapped in fastmem
    std::unordered_set<uint64_t> code_pages;        // 4 KiB page numbers translated as code
    std::unordered_map<uint64_t, std::unique_ptr<uint8_t[]>> high_pages; // fallback >= 64 GiB

    uint64_t tpidr_el0 = 0;
    uint64_t tpidrro_el0 = 0;
    uint64_t ticks = 0;

    bool faulted = false;
    uint64_t fault_addr = 0;
    bool bad_exception = false;
    uint64_t exception_pc = 0;
    int exception_kind = 0;
    std::string last_error;

    std::unique_ptr<Dynarmic::A64::Jit> jit;

    SpikeJit() = default;

    ~SpikeJit() override {
        jit.reset();
        if (fastmem_base && fastmem_base != MAP_FAILED) {
            munmap(fastmem_base, FASTMEM_SIZE);
            fastmem_base = nullptr;
        }
    }

    bool Init() {
        void* region = mmap(
            nullptr,
            FASTMEM_SIZE,
            PROT_NONE,
            MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE,
            -1,
            0
        );
        if (region == MAP_FAILED) {
            last_error = "mmap(64 GiB fastmem) failed";
            return false;
        }
        fastmem_base = static_cast<uint8_t*>(region);

        Dynarmic::A64::UserConfig conf{};
        conf.callbacks = this;
        conf.tpidr_el0 = &tpidr_el0;
        conf.tpidrro_el0 = &tpidrro_el0;
        conf.fastmem_pointer = reinterpret_cast<uintptr_t>(fastmem_base);
        conf.fastmem_address_space_bits = FASTMEM_BITS;
        conf.silently_mirror_fastmem = false;
        conf.recompile_on_fastmem_failure = true;
        conf.enable_cycle_counting = false;

        jit = std::make_unique<Dynarmic::A64::Jit>(conf);
        return true;
    }

    uint8_t* LookupPtr(uint64_t vaddr) {
        const uint64_t page = vaddr >> 12;
        if (vaddr < FASTMEM_SIZE) {
            if (mapped_pages.find(page) != mapped_pages.end()) {
                return fastmem_base + vaddr;
            }
            return nullptr;
        }
        auto it = high_pages.find(page);
        if (it != high_pages.end()) {
            return it->second.get() + (vaddr & 0xFFFULL);
        }
        return nullptr;
    }

    int SetMemory(uint64_t addr, const uint8_t* data, size_t len) {
        if (len == 0) {
            return 0;
        }
        if (addr + len < addr) {
            last_error = "address overflow in set_memory";
            return -1;
        }

        bool touched_compiled_code = false;

        if (addr + len <= FASTMEM_SIZE) {
            const uint64_t start_page = (addr & HOST_PAGE_MASK) >> 12;
            const uint64_t end_page = ((addr + len + HOST_PAGE_SIZE - 1ULL) & HOST_PAGE_MASK) >> 12;
            uint64_t run_start = UINT64_MAX;

            for (uint64_t p = start_page; p < end_page; ++p) {
                if (code_pages.find(p) != code_pages.end()) {
                    touched_compiled_code = true;
                }
                if (mapped_pages.find(p) == mapped_pages.end()) {
                    if (run_start == UINT64_MAX) {
                        run_start = p;
                    }
                } else if (run_start != UINT64_MAX) {
                    if (mprotect(fastmem_base + (run_start << 12), (p - run_start) << 12, PROT_READ | PROT_WRITE) != 0) {
                        last_error = "mprotect(PROT_READ|PROT_WRITE) failed";
                        return -2;
                    }
                    for (uint64_t q = run_start; q < p; ++q) {
                        mapped_pages.insert(q);
                    }
                    run_start = UINT64_MAX;
                }
            }
            if (run_start != UINT64_MAX) {
                if (mprotect(fastmem_base + (run_start << 12), (end_page - run_start) << 12, PROT_READ | PROT_WRITE) != 0) {
                    last_error = "mprotect(PROT_READ|PROT_WRITE) failed";
                    return -2;
                }
                for (uint64_t q = run_start; q < end_page; ++q) {
                    mapped_pages.insert(q);
                }
            }
            std::memcpy(fastmem_base + addr, data, len);
        } else {
            size_t offset = 0;
            while (offset < len) {
                const uint64_t cur = addr + offset;
                const uint64_t page = cur >> 12;
                const size_t page_off = static_cast<size_t>(cur & 0xFFFULL);
                const size_t chunk = std::min(len - offset, static_cast<size_t>(HOST_PAGE_SIZE - page_off));
                if (code_pages.find(page) != code_pages.end()) {
                    touched_compiled_code = true;
                }
                if (cur + chunk <= FASTMEM_SIZE) {
                    if (mapped_pages.find(page) == mapped_pages.end()) {
                        if (mprotect(fastmem_base + (page << 12), HOST_PAGE_SIZE, PROT_READ | PROT_WRITE) != 0) {
                            last_error = "mprotect failed";
                            return -2;
                        }
                        mapped_pages.insert(page);
                    }
                    std::memcpy(fastmem_base + cur, data + offset, chunk);
                } else {
                    auto& buf = high_pages[page];
                    if (!buf) {
                        buf = std::make_unique<uint8_t[]>(HOST_PAGE_SIZE);
                        std::memset(buf.get(), 0, HOST_PAGE_SIZE);
                    }
                    std::memcpy(buf.get() + page_off, data + offset, chunk);
                }
                offset += chunk;
            }
        }

        if (touched_compiled_code && jit) {
            jit->InvalidateCacheRange(addr, len);
        }
        return 0;
    }

    void RecordFault(uint64_t vaddr, const char* kind) {
        if (!faulted) {
            faulted = true;
            fault_addr = vaddr;
            char buf[128];
            std::snprintf(buf, sizeof(buf), "unmapped %s at %#llx", kind, static_cast<unsigned long long>(vaddr));
            last_error = buf;
        }
        jit->HaltExecution(Dynarmic::HaltReason::MemoryAbort);
    }

    template <typename T>
    T FallbackRead(uint64_t vaddr) {
        if (sizeof(T) == 1) {
            uint8_t* p = LookupPtr(vaddr);
            if (!p) {
                RecordFault(vaddr, "read");
                return 0;
            }
            return *p;
        }
        // Handle same-page fast case or cross-page read
        if ((vaddr & 0xFFFULL) + sizeof(T) <= HOST_PAGE_SIZE) {
            uint8_t* p = LookupPtr(vaddr);
            if (!p) {
                RecordFault(vaddr, "read");
                return 0;
            }
            T val{};
            std::memcpy(&val, p, sizeof(T));
            return val;
        }
        uint8_t bytes[sizeof(T)]{};
        for (size_t i = 0; i < sizeof(T); ++i) {
            uint8_t* p = LookupPtr(vaddr + i);
            if (!p) {
                RecordFault(vaddr + i, "read");
                return 0;
            }
            bytes[i] = *p;
        }
        T val{};
        std::memcpy(&val, bytes, sizeof(T));
        return val;
    }

    template <typename T>
    void FallbackWrite(uint64_t vaddr, T val) {
        if ((vaddr & 0xFFFULL) + sizeof(T) <= HOST_PAGE_SIZE) {
            uint8_t* p = LookupPtr(vaddr);
            if (!p) {
                RecordFault(vaddr, "write");
                return;
            }
            std::memcpy(p, &val, sizeof(T));
            return;
        }
        uint8_t bytes[sizeof(T)]{};
        std::memcpy(bytes, &val, sizeof(T));
        for (size_t i = 0; i < sizeof(T); ++i) {
            uint8_t* p = LookupPtr(vaddr + i);
            if (!p) {
                RecordFault(vaddr + i, "write");
                return;
            }
            *p = bytes[i];
        }
    }

    std::optional<std::uint32_t> MemoryReadCode(Dynarmic::A64::VAddr vaddr) override {
        uint8_t* p = LookupPtr(vaddr);
        if (!p) {
            return std::nullopt;
        }
        code_pages.insert(vaddr >> 12);
        std::uint32_t insn = 0;
        std::memcpy(&insn, p, sizeof(insn));
        return insn;
    }

    std::uint8_t MemoryRead8(Dynarmic::A64::VAddr vaddr) override { return FallbackRead<uint8_t>(vaddr); }
    std::uint16_t MemoryRead16(Dynarmic::A64::VAddr vaddr) override { return FallbackRead<uint16_t>(vaddr); }
    std::uint32_t MemoryRead32(Dynarmic::A64::VAddr vaddr) override { return FallbackRead<uint32_t>(vaddr); }
    std::uint64_t MemoryRead64(Dynarmic::A64::VAddr vaddr) override { return FallbackRead<uint64_t>(vaddr); }

    Dynarmic::A64::Vector MemoryRead128(Dynarmic::A64::VAddr vaddr) override {
        Dynarmic::A64::Vector v{};
        v[0] = FallbackRead<uint64_t>(vaddr);
        v[1] = FallbackRead<uint64_t>(vaddr + 8);
        return v;
    }

    void MemoryWrite8(Dynarmic::A64::VAddr vaddr, std::uint8_t value) override { FallbackWrite<uint8_t>(vaddr, value); }
    void MemoryWrite16(Dynarmic::A64::VAddr vaddr, std::uint16_t value) override { FallbackWrite<uint16_t>(vaddr, value); }
    void MemoryWrite32(Dynarmic::A64::VAddr vaddr, std::uint32_t value) override { FallbackWrite<uint32_t>(vaddr, value); }
    void MemoryWrite64(Dynarmic::A64::VAddr vaddr, std::uint64_t value) override { FallbackWrite<uint64_t>(vaddr, value); }

    void MemoryWrite128(Dynarmic::A64::VAddr vaddr, Dynarmic::A64::Vector value) override {
        FallbackWrite<uint64_t>(vaddr, value[0]);
        FallbackWrite<uint64_t>(vaddr + 8, value[1]);
    }

    void InterpreterFallback(Dynarmic::A64::VAddr pc, size_t /*num_instructions*/) override {
        bad_exception = true;
        exception_pc = pc;
        char buf[128];
        std::snprintf(buf, sizeof(buf), "InterpreterFallback triggered at pc=%#llx", static_cast<unsigned long long>(pc));
        last_error = buf;
        jit->HaltExecution(Dynarmic::HaltReason::UserDefined2);
    }

    void CallSVC(std::uint32_t /*swi*/) override {
        jit->HaltExecution(Dynarmic::HaltReason::UserDefined1);
    }

    void ExceptionRaised(Dynarmic::A64::VAddr pc, Dynarmic::A64::Exception exception) override {
        using Ex = Dynarmic::A64::Exception;
        switch (exception) {
        case Ex::Breakpoint:
            jit->HaltExecution(Dynarmic::HaltReason::UserDefined1);
            return;
        case Ex::Yield:
        case Ex::WaitForEvent:
        case Ex::WaitForInterrupt:
        case Ex::SendEvent:
        case Ex::SendEventLocal:
            return;
        default: {
            bad_exception = true;
            exception_pc = pc;
            exception_kind = static_cast<int>(exception);
            char buf[128];
            std::snprintf(
                buf,
                sizeof(buf),
                "A64 exception %d at pc=%#llx",
                exception_kind,
                static_cast<unsigned long long>(pc)
            );
            last_error = buf;
            jit->HaltExecution(Dynarmic::HaltReason::UserDefined2);
            return;
        }
        }
    }

    void AddTicks(std::uint64_t t) override { ticks += t; }
    std::uint64_t GetTicksRemaining() override { return 0x10000000ULL; }
    std::uint64_t GetCNTPCT() override { return ticks; }
};

} // namespace

extern "C" {

void* dyn_create_jit() {
    auto s = std::make_unique<SpikeJit>();
    if (!s->Init()) {
        return nullptr;
    }
    return s.release();
}

void dyn_destroy_jit(void* handle) {
    delete static_cast<SpikeJit*>(handle);
}

int dyn_set_memory(void* handle, uint64_t addr, const char* data, size_t len) {
    if (!handle || (!data && len > 0)) {
        return -1;
    }
    return static_cast<SpikeJit*>(handle)->SetMemory(addr, reinterpret_cast<const uint8_t*>(data), len);
}

int dyn_write_register(void* handle, int reg_id, uint64_t value) {
    if (!handle) {
        return -1;
    }
    auto* s = static_cast<SpikeJit*>(handle);
    if (reg_id >= 0 && reg_id <= 30) {
        s->jit->SetRegister(static_cast<size_t>(reg_id), value);
        return 0;
    }
    switch (reg_id) {
    case 31: s->jit->SetSP(value); return 0;
    case 32: s->jit->SetPC(value); return 0;
    case 33: s->jit->SetPstate(static_cast<uint32_t>(value)); return 0;
    case 34: s->tpidr_el0 = value; return 0;
    case 35: s->tpidrro_el0 = value; return 0;
    case 36: s->jit->SetFpcr(static_cast<uint32_t>(value)); return 0;
    case 37: s->jit->SetFpsr(static_cast<uint32_t>(value)); return 0;
    default: return -2;
    }
}

int dyn_read_register(void* handle, int reg_id, uint64_t* out_value) {
    if (!handle || !out_value) {
        return -1;
    }
    auto* s = static_cast<SpikeJit*>(handle);
    if (reg_id >= 0 && reg_id <= 30) {
        *out_value = s->jit->GetRegister(static_cast<size_t>(reg_id));
        return 0;
    }
    switch (reg_id) {
    case 31: *out_value = s->jit->GetSP(); return 0;
    case 32: *out_value = s->jit->GetPC(); return 0;
    case 33: *out_value = s->jit->GetPstate(); return 0;
    case 34: *out_value = s->tpidr_el0; return 0;
    case 35: *out_value = s->tpidrro_el0; return 0;
    case 36: *out_value = s->jit->GetFpcr(); return 0;
    case 37: *out_value = s->jit->GetFpsr(); return 0;
    default: return -2;
    }
}

int dyn_run(void* handle) {
    if (!handle) {
        return -1;
    }
    auto* s = static_cast<SpikeJit*>(handle);
    s->faulted = false;
    s->bad_exception = false;
    s->last_error.clear();
    s->jit->ClearHalt(
        Dynarmic::HaltReason::UserDefined1 |
        Dynarmic::HaltReason::UserDefined2 |
        Dynarmic::HaltReason::MemoryAbort
    );

    Dynarmic::HaltReason hr = s->jit->Run();
    while (hr == Dynarmic::HaltReason::CacheInvalidation) {
        s->jit->ClearHalt(Dynarmic::HaltReason::CacheInvalidation);
        hr = s->jit->Run();
    }

    if (s->faulted || Dynarmic::Has(hr, Dynarmic::HaltReason::MemoryAbort)) {
        if (s->last_error.empty()) {
            s->last_error = "MemoryAbort halt";
        }
        return -2;
    }
    if (s->bad_exception || Dynarmic::Has(hr, Dynarmic::HaltReason::UserDefined2)) {
        if (s->last_error.empty()) {
            s->last_error = "Guest exception halt";
        }
        return -3;
    }
    return static_cast<int>(static_cast<uint32_t>(hr) & 0x7FFFFFFFU);
}

void dyn_stop(void* handle) {
    if (!handle) {
        return;
    }
    static_cast<SpikeJit*>(handle)->jit->HaltExecution(Dynarmic::HaltReason::UserDefined1);
}

const char* dyn_last_error(void* handle) {
    if (!handle) {
        return "null JIT handle";
    }
    return static_cast<SpikeJit*>(handle)->last_error.c_str();
}

} // extern "C"
EOF

echo "[4/4] Linking ${SPIKE_DIR}/libdynarmic_spike.so ..."
g++ -O3 -std=c++20 -shared -fPIC \
    -I"${SPIKE_DIR}/install/include" \
    "${SPIKE_DIR}/shim/dynarmic_c_api.cpp" \
    "${SPIKE_DIR}/install/lib/libdynarmic.a" \
    "${SPIKE_DIR}/install/lib/libZydis.a" \
    "${SPIKE_DIR}/build/externals/zydis/zycore/libZycore.a" \
    "${SPIKE_DIR}/install/lib/libfmt.a" \
    "${SPIKE_DIR}/install/lib/libmcl.a" \
    -lpthread \
    -o "${SPIKE_DIR}/libdynarmic_spike.so"

echo "Build complete: ${SPIKE_DIR}/libdynarmic_spike.so"
ls -lh "${SPIKE_DIR}/libdynarmic_spike.so"
