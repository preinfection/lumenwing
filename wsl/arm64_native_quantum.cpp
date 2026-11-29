// Cooperative ARM64 scheduling at Unicorn's synchronous block-hook boundary.
// No worker thread stops the CPU; the interrupted block has not executed yet.
#include <cstdint>
#include <ctime>

extern "C" {
struct Quantum {
    int (*stop)(void *);
    uint64_t deadline, blocks, checks, yields;
    uint32_t countdown, expired;
    int error;
};
uint32_t macrun_quantum_abi() { return 1; }
void macrun_quantum_poll(void *engine, uint64_t, uint32_t, void *opaque) {
    auto *q = static_cast<Quantum *>(opaque);
    ++q->checks;
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now)) {
        q->error = 1;
    } else if (uint64_t(now.tv_sec) * 1000000000ULL + uint64_t(now.tv_nsec) < q->deadline) {
        return;
    }
    q->expired = 1;
    ++q->yields;
    if (q->stop(engine)) q->error = 2;
}
void macrun_quantum_block(void *engine, uint64_t address, uint32_t size, void *opaque) {
    auto *q = static_cast<Quantum *>(opaque);
    ++q->blocks;
    if (--q->countdown) return;
    q->countdown = 64;
    macrun_quantum_poll(engine, address, size, opaque);
}
}
