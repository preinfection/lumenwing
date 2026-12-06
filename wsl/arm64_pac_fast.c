#include <stdlib.h>
/* Optional register-only PACGA helper. Uses the same BLAKE2b parameters as
 * arm64_pac.py. Build: cc -O3 -shared -fPIC arm64_pac_fast.c -lcrypto -pthread -o libmacrun_pac.so
 * Add -DLUMENWING_PAC_FIXED_INPUT for the matching fixed-input implementation;
 * keep the OpenSSL build as a separate comparison/checkpoint library. */
#include <stdint.h>
#include <stddef.h>
#include <openssl/evp.h>
#include <openssl/core_names.h>
#include <openssl/params.h>
#include <pthread.h>
#include <time.h>
#ifdef LUMENWING_PAC_FIXED_INPUT
#include "arm64_pac_blake2b.h"
#endif

typedef int (*reg_access)(void *, int, void *);
typedef int (*mem_access)(void *, uint64_t, void *, size_t);
typedef void (*intr_callback)(void *, uint32_t, void *);
typedef int (*service_callback)(void *, void *);
typedef struct {
    reg_access read_reg, write_reg;
    mem_access read_mem;
    intr_callback fallback;
    int registers[31], sp, pc;
    unsigned char key[16];
    uint64_t calls;
    int error;
    int native_clock;
    uint64_t clock_deadline, clock_calls;
    service_callback service;
    void *service_state;
} pac_hook;
int macrun_interrupt_abi(void) { return 3; }
#ifndef LUMENWING_PAC_FIXED_INPUT
static pthread_key_t mac_context_key;
static pthread_once_t mac_context_once = PTHREAD_ONCE_INIT;
static int mac_context_key_error;
static void free_mac_context(void *context) { EVP_MAC_CTX_free(context); }
static void make_mac_context_key(void) {
    /* Store one reusable context per host thread. Guest machines can use
     * different keys because every operation reinitializes with its own key. */
    mac_context_key_error = pthread_key_create(&mac_context_key, free_mac_context);
}
static EVP_MAC_CTX *mac_context(void) {
    if (pthread_once(&mac_context_once, make_mac_context_key) || mac_context_key_error) return NULL;
    EVP_MAC_CTX *ctx = pthread_getspecific(mac_context_key);
    if (ctx) return ctx;
    EVP_MAC *mac = EVP_MAC_fetch(NULL, "BLAKE2BMAC", NULL);
    if (!mac) return NULL;
    ctx = EVP_MAC_CTX_new(mac);
    EVP_MAC_free(mac);
    if (ctx && pthread_setspecific(mac_context_key, ctx)) {
        EVP_MAC_CTX_free(ctx); return NULL;
    }
    return ctx;
}
#endif
int macrun_pacga(void *engine, reg_access read_reg, reg_access write_reg,
                 const int *registers, int sp, int pc, uint64_t address,
                 uint32_t instruction, const unsigned char *key) {
    uint64_t input[2] = {0, 0}, result, resume = address + 4;
    unsigned rd = instruction & 31, rn = (instruction >> 5) & 31;
    unsigned rm = (instruction >> 16) & 31;
    if (rn != 31 && read_reg(engine, registers[rn], &input[0])) return 1;
    if (read_reg(engine, rm == 31 ? sp : registers[rm], &input[1])) return 1;
#ifdef LUMENWING_PAC_FIXED_INPUT
    result = (uint64_t)pac_blake_fixed(key, input) << 32;
#else
    EVP_MAC_CTX *ctx = mac_context();
    if (!ctx) return 2;
    size_t bytes = 4, written = 0;
    unsigned char digest[4];
    OSSL_PARAM params[] = {OSSL_PARAM_size_t(OSSL_MAC_PARAM_SIZE, &bytes), OSSL_PARAM_END};
    int ok = EVP_MAC_init(ctx, key, 16, params)
          && EVP_MAC_update(ctx, (const unsigned char *)input, sizeof(input))
          && EVP_MAC_final(ctx, digest, &written, sizeof(digest));
    if (!ok || written != 4) return 2;
    result = ((uint64_t)digest[0] | (uint64_t)digest[1] << 8 |
              (uint64_t)digest[2] << 16 | (uint64_t)digest[3] << 24) << 32;
#endif
    if (rd != 31 && write_reg(engine, registers[rd], &result)) return 1;
    return write_reg(engine, pc, &resume);
}

/* Register-only undefined PACGA handling stays in C. Every other exception
 * goes through Unicorn's usual Python exception guard and kernel scheduler. */
void macrun_pac_interrupt(void *engine, uint32_t number, void *opaque) {
    pac_hook *hook = opaque;
    uint64_t pc = 0;
    uint32_t word = 0;
    if (number == 2 && hook->service && hook->service(engine, hook->service_state)) return;
    if (number == 2 && hook->native_clock) {
        uint64_t trap = 0;
        struct timespec stamp;
        if (!hook->read_reg(engine, hook->registers[16], &trap)
            && (trap == 0xfffffffdu || trap == 0xfffffffcu)
            && !clock_gettime(CLOCK_MONOTONIC, &stamp)) {
            uint64_t now = (uint64_t)stamp.tv_sec * 1000000000u + stamp.tv_nsec;
            if (now < hook->clock_deadline) {
                /* Mach ticks as guest_clock.py gives them: Apple silicon's 24 MHz (ns * 3 / 125) unless LUMENWING_NS_MACH_TICKS=1. */
                static int ns_ticks = -1;
                if (ns_ticks < 0) { const char *v = getenv("LUMENWING_NS_MACH_TICKS"); ns_ticks = v && v[0] == '1' && !v[1]; }
                uint64_t ticks = ns_ticks ? now : now / 125u * 3u + now % 125u * 3u / 125u;
                hook->error = hook->write_reg(engine, hook->registers[0], &ticks);
                if (!hook->error) { hook->clock_calls++; return; }
            }
            /* Force the existing kernel/poll/scheduler path at least every
             * millisecond of guest clock reads, including the first read. */
            static uint64_t poll_ns = 0;  /* LUMENWING_HOST_POLL_NS: how often guest clock reads take the kernel/poll path (default 1 ms) */
            if (!poll_ns) { const char *v = getenv("LUMENWING_HOST_POLL_NS"); poll_ns = v ? strtoull(v, 0, 10) : 1000000u; if (poll_ns < 100000u || poll_ns > 20000000u) poll_ns = 1000000u; }
            hook->clock_deadline = now + poll_ns;
        }
    }
    if (number == 1 && !hook->read_reg(engine, hook->pc, &pc)
        && !hook->read_mem(engine, pc, &word, sizeof(word))
        && (word & 0xffe0fc00u) == 0x9ac03000u) {
        hook->error = macrun_pacga(engine, hook->read_reg, hook->write_reg,
                                  hook->registers, hook->sp, hook->pc,
                                  pc, word, hook->key);
        if (!hook->error) { hook->calls++; return; }
    }
    hook->fallback(engine, number, NULL);
}
