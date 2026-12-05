#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>
#include <string>
#include <vector>

namespace macrun::shared {
inline constexpr std::size_t page_size = 4096;
using ContextId = std::uint64_t;
using Vector = std::array<std::uint64_t, 2>;

struct CpuState {
    std::array<std::uint64_t,31> x{};
    std::array<Vector,32> q{};
    std::uint64_t sp{}, pc{}, tpidr{}, tpidrro{};
    std::uint32_t pstate{}, fpcr{}, fpsr{};
};
enum class StopReason { supervisor_call, instruction_budget, memory_fault, cpu_exception, unsupported_instruction, backend_halt, code_hook, single_step, self_modifying_step, interpreted_instruction };
struct CodeHookRange {std::uint64_t begin{},end{};}; // Inclusive instruction addresses; begin>end means global.
struct DyldMetadata {std::uint64_t address{},value{},auxiliary{};std::uint32_t instruction{},kind{};bool enabled{};};
struct MemoryRegion {std::uint64_t begin{},end{};std::uint32_t protection{};}; // Inclusive end, as in Unicorn.
enum class FaultAccess : std::uint32_t { none, read, write, execute };
struct RunResult {
    StopReason reason{};
    CpuState state{};
    std::uint64_t fault_address{};
    std::uint32_t detail{}; // SVC immediate, Dynarmic exception, or memory fault: 0 unmapped / 1 protection.
    FaultAccess fault_access{};
    std::uint32_t fault_size{};
    std::uint64_t fault_value{}; // Actual low 64 bits for a faulting store.
};
struct Statistics {
    std::uint64_t contexts{}, context_switches{}, code_reads{}, invalidated_pages{}, live_code_pages{};
    std::uint64_t jit_instances{1};
};

// One serialized CPU worker and one JIT cache; each context has private CPU/data state.
// This prototype is not connected to the simulator or its original data directory.
class Runtime final {
public:
    explicit Runtime(std::size_t cache_bytes = 32*1024*1024);
    ~Runtime();
    Runtime(const Runtime&) = delete;
    Runtime& operator=(const Runtime&) = delete;
    ContextId create_context();
    void destroy_context(ContextId id);
    void map_code(ContextId id, std::uint64_t address, std::span<const std::byte> bytes);
    void replace_code_page(ContextId id, std::uint64_t address, std::span<const std::byte> bytes);
    void map_data(ContextId id, std::uint64_t address, std::span<const std::byte> bytes, bool writable = true);
    void map_memory(ContextId id,std::uint64_t address,std::span<const std::byte> bytes,std::uint32_t protection);
    // Sealed memfd backing only. The runtime owns its mmap until all pages retire.
    void map_shared_data(ContextId id, std::uint64_t address, int fd, std::uint64_t offset, std::size_t bytes, bool writable);
    void map_shared_memory(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection);
    // Live regular-file data; separately validated from sealed anonymous memory.
    void map_shared_file(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection);
    // Worker-owned private file view. Writes remain COW and never reach the source.
    void map_private_file(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes,std::uint32_t protection);
    void unmap(ContextId id, std::uint64_t address, std::size_t bytes);
    void protect_memory(ContextId id,std::uint64_t address,std::size_t bytes,std::uint32_t protection);
    void write_memory(ContextId id,std::uint64_t address,std::span<const std::byte> bytes); // Host loader write; does not grant guest rights.
    void write_memory_fd(ContextId id,std::uint64_t address,int fd,std::uint64_t offset,std::size_t bytes);
    void notify_memory_write(ContextId id,std::uint64_t address,std::size_t bytes); // A client wrote an explicitly shared backing.
    void notify_file_write(int fd,std::uint64_t offset,std::size_t bytes);
    void notify_backing_write(int fd,std::uint64_t offset,std::size_t bytes);
    std::vector<MemoryRegion> memory_regions(ContextId id) const;
    void set_code_hooks(ContextId id, std::span<const CodeHookRange> ranges);
    void clear_exclusive(ContextId id);
    void set_keys_off(ContextId id,bool enabled);
    // Performance hint only; exact code/policy and all memory guards still apply.
    // Two default cache families retain macOS/iOS code at overlapping VA.
    void set_code_domain(ContextId id,unsigned domain);
    // Optional per-VM affinity within six LRU slots; all VM/code guards remain.
    void set_cache_affinity(ContextId id,bool enabled);
    void set_mutable_image_scope(ContextId id,std::uint64_t block,std::uint32_t images);
    void set_dyld_metadata(ContextId id,std::span<const DyldMetadata> records);
    std::vector<std::uint64_t> dyld_metadata_counts(ContextId id) const;
    void attach_guest_clock(int fd);
    void set_native_clock(ContextId id,bool enabled,std::uint64_t poll_ns);
    void write_data(ContextId id, std::uint64_t address, std::span<const std::byte> bytes);
    void read_data(ContextId id, std::uint64_t address, std::span<std::byte> bytes) const;
    CpuState get_state(ContextId id) const;
    void set_state(ContextId id, const CpuState& state);
    RunResult run(ContextId id, std::uint64_t instruction_budget);
    RunResult step_instruction(ContextId id); // Execute actual bytes once, including genuine BRKs.
    Statistics statistics() const;
private:
    RunResult execute(ContextId id,std::uint64_t budget,bool stepping);
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
} // namespace macrun::shared
