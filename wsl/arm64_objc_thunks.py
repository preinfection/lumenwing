"""Native x86-64 Objective-C runtime thunking for ARM64 Unicorn guests.

Intercepts Objective-C runtime hot-path entry points at the dyld symbol-binding
boundary (`arm64_dyld`) without modifying `arm64_dyld.py`, routing guest calls
directly to Darling's x86-64 `libobjc.A.dylib` (`/usr/local/libexec/darling/usr/lib/libobjc.A.dylib`)
on the host CPU:

  - `objc_msgSend`
  - `objc_msgSendSuper` (and `objc_msgSendSuper2`)
  - `objc_msgSend_stret`
  - `objc_retain`
  - `objc_release`
  - `objc_autorelease`
  - `objc_retainAutoreleaseReturnValue`
  - `objc_unsafeClaimAutoreleaseReturnValue` (`objc_unsafeClaimAutoreleasedReturnValue`)

Two zero-churn interception paths work together:
  1. Pre-Unicorn entry hook (`machine.emu_start` wrapper): catches direct guest
     calls to thunk addresses BEFORE entering `uc_emu_start`, executes selector
     lookup and native dispatch on x86-64, writes return values into guest
     registers per AAPCS64, and avoids entering Unicorn completely when returning
     to the stop sentinel.
  2. In-guest C `UC_HOOK_CODE` hook on dedicated `br x16` (`0xd61f0200`) stubs:
     catches `bl`/`blr` calls inside running ARM64 translation blocks BEFORE
     entering any ARM64 `libobjc` code, executes Darling's x86-64 `libobjc`
     in C, writes return registers, and branches directly back via `br x16`
     with ZERO Unicorn exit/re-entry (`emu_stop`/`emu_start`).
"""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import struct
import subprocess
from typing import Any
import weakref

from unicorn import UC_HOOK_CODE, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, UcError
from unicorn import arm64_const as regs
import unicorn.unicorn_py3.unicorn as uc_binding

import arm64_aapcs64 as aapcs64

DARLING_LIBOBJC_PATH = os.environ.get(
    "LUMENWING_DARLING_LIBOBJC",
    "/usr/local/libexec/darling/usr/lib/libobjc.A.dylib",
)

THUNKED_SYMBOLS = (
    "objc_msgSend",
    "objc_msgSendSuper",
    "objc_msgSend_stret",
    "objc_retain",
    "objc_release",
    "objc_autorelease",
    "objc_retainAutoreleaseReturnValue",
    "objc_unsafeClaimAutoreleaseReturnValue",
)

# Slot indices in the guest thunk page (16 bytes per slot).
SLOT_MSGSEND = 0
SLOT_MSGSEND_SUPER = 1
SLOT_MSGSEND_STRET = 2
SLOT_RETAIN = 3
SLOT_RELEASE = 4
SLOT_AUTORELEASE = 5
SLOT_RETAIN_AUTORELEASE_RV = 6
SLOT_UNSAFE_CLAIM_AUTORELEASE_RV = 7
SLOT_MSGSEND_SUPER2 = 8
NUM_SLOTS = 9

SYMBOL_TO_SLOT: dict[str, int] = {
    "objc_msgSend": SLOT_MSGSEND,
    "_objc_msgSend": SLOT_MSGSEND,
    "objc_msgSendSuper": SLOT_MSGSEND_SUPER,
    "_objc_msgSendSuper": SLOT_MSGSEND_SUPER,
    "objc_msgSendSuper2": SLOT_MSGSEND_SUPER2,
    "_objc_msgSendSuper2": SLOT_MSGSEND_SUPER2,
    "objc_msgSend_stret": SLOT_MSGSEND_STRET,
    "_objc_msgSend_stret": SLOT_MSGSEND_STRET,
    "objc_retain": SLOT_RETAIN,
    "_objc_retain": SLOT_RETAIN,
    "objc_release": SLOT_RELEASE,
    "_objc_release": SLOT_RELEASE,
    "objc_autorelease": SLOT_AUTORELEASE,
    "_objc_autorelease": SLOT_AUTORELEASE,
    "objc_retainAutoreleaseReturnValue": SLOT_RETAIN_AUTORELEASE_RV,
    "_objc_retainAutoreleaseReturnValue": SLOT_RETAIN_AUTORELEASE_RV,
    "objc_unsafeClaimAutoreleaseReturnValue": SLOT_UNSAFE_CLAIM_AUTORELEASE_RV,
    "_objc_unsafeClaimAutoreleaseReturnValue": SLOT_UNSAFE_CLAIM_AUTORELEASE_RV,
    "objc_unsafeClaimAutoreleasedReturnValue": SLOT_UNSAFE_CLAIM_AUTORELEASE_RV,
    "_objc_unsafeClaimAutoreleasedReturnValue": SLOT_UNSAFE_CLAIM_AUTORELEASE_RV,
}

SLOT_NAMES: dict[int, str] = {
    SLOT_MSGSEND: "objc_msgSend",
    SLOT_MSGSEND_SUPER: "objc_msgSendSuper",
    SLOT_MSGSEND_STRET: "objc_msgSend_stret",
    SLOT_RETAIN: "objc_retain",
    SLOT_RELEASE: "objc_release",
    SLOT_AUTORELEASE: "objc_autorelease",
    SLOT_RETAIN_AUTORELEASE_RV: "objc_retainAutoreleaseReturnValue",
    SLOT_UNSAFE_CLAIM_AUTORELEASE_RV: "objc_unsafeClaimAutoreleaseReturnValue",
    SLOT_MSGSEND_SUPER2: "objc_msgSendSuper2",
}

THUNK_PAGE_BASE = 0x6002000000
THUNK_PAGE_SIZE = 0x1000
BR_X16_RET = struct.pack("<II", 0xD61F0200, 0xD65F03C0)  # br x16; ret

_C_HELPER_SOURCE = r"""
#define _GNU_SOURCE
#include <asm/prctl.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <malloc.h>
#include <pthread.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

/* =========================================================================
 * 1. Darwin %gs Thread-Specific Data & Shared Arena Allocator
 * ========================================================================= */

static __thread uint64_t g_darwin_tsd[512];
static __thread bool g_gs_initialized = false;

static inline void ensure_darwin_gs(void) {
    if (__builtin_expect(!g_gs_initialized, 0)) {
        memset(g_darwin_tsd, 0, sizeof(g_darwin_tsd));
        g_darwin_tsd[0] = (uint64_t)(uintptr_t)g_darwin_tsd;
        uint32_t tid = (uint32_t)syscall(SYS_gettid);
        if (tid < 0x100) tid += 0x100;
        *(uint32_t *)((char *)g_darwin_tsd + 24) = tid; /* __TSD_MACH_THREAD_SELF */
        syscall(SYS_arch_prctl, ARCH_SET_GS, (unsigned long)g_darwin_tsd);
        g_gs_initialized = true;
    }
}

#define ARENA_HINT_ADDR  0x4800000000ULL
#define ARENA_TOTAL_SIZE (32ULL * 1024ULL * 1024ULL)
#define LIBOBJC_HINT_ADDR 0x47f0000000ULL
#define ARENA_MAGIC      0x4d43524e4f424a43ULL

struct arena_hdr {
    uint64_t size;
    uint64_t magic_or_next;
};

static uint8_t *g_arena_base = NULL;
static size_t g_arena_size = 0;
static size_t g_arena_cursor = 0;
static volatile int g_arena_lock = 0;
static struct arena_hdr *g_free_bins[129]; /* 16B .. 2048B in 16B steps */

static inline void arena_acquire(void) {
    while (__sync_lock_test_and_set(&g_arena_lock, 1)) sched_yield();
}
static inline void arena_release(void) {
    __sync_lock_release(&g_arena_lock);
}

static bool init_shared_arena(void) {
    if (g_arena_base) return true;
    void *p = mmap((void *)ARENA_HINT_ADDR, ARENA_TOTAL_SIZE,
                   PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return false;
    g_arena_base = (uint8_t *)p;
    g_arena_size = ARENA_TOTAL_SIZE;
    g_arena_cursor = 64; /* keep offset 0 non-allocatable; +0..63 holds empty cache */
    return true;
}

static void *arena_malloc(size_t req) {
    size_t qsize = req == 0 ? 16 : ((req + 15ULL) & ~15ULL);
    size_t bin = qsize >> 4;
    arena_acquire();
    if (bin >= 1 && bin <= 128 && g_free_bins[bin]) {
        struct arena_hdr *hdr = g_free_bins[bin];
        g_free_bins[bin] = (struct arena_hdr *)(uintptr_t)hdr->magic_or_next;
        hdr->magic_or_next = ARENA_MAGIC;
        arena_release();
        return (void *)(hdr + 1);
    }
    size_t total = sizeof(struct arena_hdr) + qsize;
    if (g_arena_cursor + total <= g_arena_size) {
        struct arena_hdr *hdr = (struct arena_hdr *)(g_arena_base + g_arena_cursor);
        g_arena_cursor += total;
        hdr->size = qsize;
        hdr->magic_or_next = ARENA_MAGIC;
        arena_release();
        return (void *)(hdr + 1);
    }
    arena_release();
    return malloc(qsize);
}

static void *arena_calloc(size_t count, size_t size) {
    size_t total = count * size;
    void *p = arena_malloc(total ? total : 16);
    if (p) {
        size_t qsize = total == 0 ? 16 : ((total + 15ULL) & ~15ULL);
        memset(p, 0, qsize);
    }
    return p;
}

static size_t arena_malloc_size(const void *ptr) {
    if (!ptr) return 0;
    uintptr_t a = (uintptr_t)ptr;
    uintptr_t base = (uintptr_t)g_arena_base;
    if (g_arena_base && a >= base + sizeof(struct arena_hdr) && a < base + g_arena_size) {
        const struct arena_hdr *hdr = ((const struct arena_hdr *)ptr) - 1;
        return (size_t)hdr->size;
    }
    size_t u = malloc_usable_size((void *)ptr);
    return (u >= 16) ? (u & ~15ULL) : u;
}

static void arena_free(void *ptr) {
    if (!ptr) return;
    uintptr_t a = (uintptr_t)ptr;
    uintptr_t base = (uintptr_t)g_arena_base;
    if (g_arena_base && a >= base + sizeof(struct arena_hdr) && a < base + g_arena_size) {
        struct arena_hdr *hdr = ((struct arena_hdr *)ptr) - 1;
        size_t bin = hdr->size >> 4;
        if (bin >= 1 && bin <= 128) {
            arena_acquire();
            hdr->magic_or_next = (uint64_t)(uintptr_t)g_free_bins[bin];
            g_free_bins[bin] = hdr;
            arena_release();
        }
        return;
    }
    free(ptr);
}

static void *arena_realloc(void *ptr, size_t new_size) {
    if (!ptr) return arena_malloc(new_size);
    if (new_size == 0) { arena_free(ptr); return arena_malloc(16); }
    size_t old_size = arena_malloc_size(ptr);
    size_t qnew = (new_size + 15ULL) & ~15ULL;
    if (qnew <= old_size) return ptr;
    void *np = arena_malloc(qnew);
    if (np) {
        memcpy(np, ptr, old_size);
        arena_free(ptr);
    }
    return np;
}

static int arena_posix_memalign(void **memptr, size_t alignment, size_t size) {
    if (!memptr) return EINVAL;
    if (alignment <= 16) {
        *memptr = arena_malloc(size);
        return *memptr ? 0 : ENOMEM;
    }
    size_t qsize = size == 0 ? alignment : ((size + 15ULL) & ~15ULL);
    arena_acquire();
    uintptr_t raw = (uintptr_t)g_arena_base + g_arena_cursor + sizeof(struct arena_hdr);
    uintptr_t aligned = (raw + alignment - 1ULL) & ~(alignment - 1ULL);
    size_t next_cursor = (size_t)(aligned - (uintptr_t)g_arena_base) + qsize;
    if (next_cursor <= g_arena_size) {
        struct arena_hdr *hdr = ((struct arena_hdr *)aligned) - 1;
        hdr->size = qsize;
        hdr->magic_or_next = ARENA_MAGIC;
        g_arena_cursor = next_cursor;
        arena_release();
        *memptr = (void *)aligned;
        return 0;
    }
    arena_release();
    return posix_memalign(memptr, alignment, qsize);
}

/* =========================================================================
 * 2. In-Process Loader for Darling's x86-64 Mach-O libobjc.A.dylib
 * ========================================================================= */

static uint64_t shim_default_rune_locale[512];
static uint64_t shim_stack_chk_guard = 0x595e9fbd94fda766ULL;
static const char *shim_progname = "macrun";
static char *shim_empty_environ[1] = { NULL };
static char **shim_environ_ptr = shim_empty_environ;
static void *shim_ns_concrete_stack_block[32];
static uint32_t shim_mach_task_self = 0x103;
static uint64_t shim_vm_page_size = 4096;
static uint64_t shim_default_zone = 0xdeadbeef00000001ULL;

typedef void (*dyld_mapped_fn)(unsigned count, const char *const paths[], const void *const mhdrs[]);
typedef void (*dyld_init_fn)(const char *path, const void *mhdr);
typedef void (*dyld_unmapped_fn)(const char *path, const void *mhdr);

static void *g_libobjc_base = NULL;
static size_t g_libobjc_span = 0;
static bool g_libobjc_loaded = false;

static void shim_dyld_objc_notify_register(dyld_mapped_fn mapped, dyld_init_fn init, dyld_unmapped_fn unmapped) {
    (void)unmapped;
    if (mapped && g_libobjc_base) {
        const char *path = "/usr/lib/libobjc.A.dylib";
        const void *mhdr = g_libobjc_base;
        mapped(1, &path, &mhdr);
        if (init) init(path, mhdr);
    }
}

struct mach_header_64_s {
    uint32_t magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved;
};
struct load_command_s { uint32_t cmd, cmdsize; };
struct segment_command_64_s {
    uint32_t cmd, cmdsize;
    char segname[16];
    uint64_t vmaddr, vmsize, fileoff, filesize;
    uint32_t maxprot, initprot, nsects, flags;
};
struct section_64_s {
    char sectname[16], segname[16];
    uint64_t addr, size;
    uint32_t offset, align, reloff, nreloc, flags, reserved1, reserved2, reserved3;
};

static intptr_t header_slide(const struct mach_header_64_s *mhdr) {
    const uint8_t *p = (const uint8_t *)(mhdr + 1);
    for (uint32_t i = 0; i < mhdr->ncmds; i++) {
        const struct load_command_s *lc = (const struct load_command_s *)p;
        if (lc->cmd == 0x19) {
            const struct segment_command_64_s *seg = (const struct segment_command_64_s *)p;
            if (seg->fileoff == 0 && seg->vmsize > 0) return (intptr_t)mhdr - (intptr_t)seg->vmaddr;
        }
        p += lc->cmdsize;
    }
    return 0;
}

static uint8_t *shim_getsectiondata(const struct mach_header_64_s *mhdr, const char *segname, const char *sectname, unsigned long *size) {
    if (size) *size = 0;
    if (!mhdr || mhdr->magic != 0xfeedfacf) return NULL;
    intptr_t slide = header_slide(mhdr);
    const uint8_t *p = (const uint8_t *)(mhdr + 1);
    for (uint32_t i = 0; i < mhdr->ncmds; i++) {
        const struct load_command_s *lc = (const struct load_command_s *)p;
        if (lc->cmd == 0x19) {
            const struct segment_command_64_s *seg = (const struct segment_command_64_s *)p;
            if (strncmp(seg->segname, segname, 16) == 0) {
                const struct section_64_s *sec = (const struct section_64_s *)(seg + 1);
                for (uint32_t j = 0; j < seg->nsects; j++) {
                    if (strncmp(sec[j].sectname, sectname, 16) == 0) {
                        if (size) *size = (unsigned long)sec[j].size;
                        return (uint8_t *)((intptr_t)sec[j].addr + slide);
                    }
                }
            }
        }
        p += lc->cmdsize;
    }
    return NULL;
}

static uint8_t *shim_getsegmentdata(const struct mach_header_64_s *mhdr, const char *segname, unsigned long *size) {
    if (size) *size = 0;
    if (!mhdr || mhdr->magic != 0xfeedfacf) return NULL;
    intptr_t slide = header_slide(mhdr);
    const uint8_t *p = (const uint8_t *)(mhdr + 1);
    for (uint32_t i = 0; i < mhdr->ncmds; i++) {
        const struct load_command_s *lc = (const struct load_command_s *)p;
        if (lc->cmd == 0x19) {
            const struct segment_command_64_s *seg = (const struct segment_command_64_s *)p;
            if (strncmp(seg->segname, segname, 16) == 0) {
                if (size) *size = (unsigned long)seg->vmsize;
                return (uint8_t *)((intptr_t)seg->vmaddr + slide);
            }
        }
        p += lc->cmdsize;
    }
    return NULL;
}

static void shim_bzero(void *p, size_t n) { memset(p, 0, n); }
static int shim_memset_s(void *s, size_t smax, int c, size_t n) {
    if (!s) return EINVAL;
    memset(s, c, n < smax ? n : smax);
    return n > smax ? EINVAL : 0;
}
static void *shim_reallocf(void *p, size_t n) {
    void *r = arena_realloc(p, n);
    if (!r && p) arena_free(p);
    return r;
}
static size_t shim_strlcpy(char *dst, const char *src, size_t siz) {
    size_t slen = strlen(src);
    if (siz > 0) {
        size_t copy = slen >= siz ? siz - 1 : slen;
        memcpy(dst, src, copy);
        dst[copy] = '\0';
    }
    return slen;
}
static char *shim_strdup(const char *s) {
    size_t len = strlen(s) + 1;
    char *d = (char *)arena_malloc(len);
    if (d) memcpy(d, s, len);
    return d;
}
static int shim_fls(int mask) { return mask ? (32 - __builtin_clz((unsigned int)mask)) : 0; }
static int *shim_error(void) { return __errno_location(); }
static int shim_issetugid(void) { return 0; }
static char ***shim_NSGetEnviron(void) { return &shim_environ_ptr; }
static void *shim_NSGetMachExecuteHeader(void) { return g_libobjc_base; }
static void shim_arc4random_buf(void *buf, size_t n) {
    if (getentropy(buf, n <= 256 ? n : 256) != 0) memset(buf, 0x42, n);
}
static uint64_t shim_clock_gettime_nsec_np(int clk) {
    (void)clk;
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}
static void *shim_malloc_default_zone(void) { return &shim_default_zone; }
static void *shim_malloc_zone_from_ptr(const void *p) { (void)p; return &shim_default_zone; }
static void *shim_malloc_zone_malloc(void *z, size_t size) { (void)z; return arena_malloc(size); }
static void *shim_malloc_zone_calloc(void *z, size_t n, size_t size) { (void)z; return arena_calloc(n, size); }
static void *shim_malloc_zone_memalign(void *z, size_t align, size_t size) {
    (void)z;
    void *p = NULL;
    return arena_posix_memalign(&p, align < sizeof(void *) ? sizeof(void *) : align, size) == 0 ? p : NULL;
}
static unsigned shim_malloc_zone_batch_malloc(void *z, size_t size, void **results, unsigned num) {
    (void)z;
    for (unsigned i = 0; i < num; i++) {
        results[i] = arena_malloc(size);
        if (!results[i]) return i;
    }
    return num;
}

static bool shim_OSAtomicCAS32(int32_t oldv, int32_t newv, volatile int32_t *p) { return __sync_bool_compare_and_swap(p, oldv, newv); }
static bool shim_OSAtomicCASPtr(void *oldv, void *newv, void *volatile *p) { return __sync_bool_compare_and_swap(p, oldv, newv); }
static int32_t shim_OSAtomicInc32(volatile int32_t *p) { return __sync_add_and_fetch(p, 1); }
static int32_t shim_OSAtomicDec32(volatile int32_t *p) { return __sync_sub_and_fetch(p, 1); }

static void shim_unfair_lock(uint32_t *lock, uint32_t opts) {
    (void)opts;
    ensure_darwin_gs();
    uint32_t tid = *(uint32_t *)((char *)g_darwin_tsd + 24);
    while (!__sync_bool_compare_and_swap(lock, 0, tid)) sched_yield();
}
static void shim_unfair_unlock(uint32_t *lock) { __atomic_store_n(lock, 0, __ATOMIC_RELEASE); }
struct unfair_rec_s { uint32_t lock; uint32_t count; };
static void shim_unfair_rec_lock(struct unfair_rec_s *r, uint32_t opts) {
    (void)opts;
    ensure_darwin_gs();
    uint32_t tid = *(uint32_t *)((char *)g_darwin_tsd + 24);
    if (__atomic_load_n(&r->lock, __ATOMIC_RELAXED) == tid) { r->count++; return; }
    while (!__sync_bool_compare_and_swap(&r->lock, 0, tid)) sched_yield();
    r->count = 0;
}
static bool shim_unfair_rec_trylock(struct unfair_rec_s *r) {
    ensure_darwin_gs();
    uint32_t tid = *(uint32_t *)((char *)g_darwin_tsd + 24);
    if (__atomic_load_n(&r->lock, __ATOMIC_RELAXED) == tid) { r->count++; return true; }
    if (__sync_bool_compare_and_swap(&r->lock, 0, tid)) { r->count = 0; return true; }
    return false;
}
static void shim_unfair_rec_unlock(struct unfair_rec_s *r) {
    if (r->count > 0) { r->count--; return; }
    __atomic_store_n(&r->lock, 0, __ATOMIC_RELEASE);
}
static bool shim_unfair_rec_tryunlock4objc(struct unfair_rec_s *r) {
    ensure_darwin_gs();
    uint32_t tid = *(uint32_t *)((char *)g_darwin_tsd + 24);
    if (__atomic_load_n(&r->lock, __ATOMIC_RELAXED) != tid) return false;
    shim_unfair_rec_unlock(r);
    return true;
}

static int g_next_darwin_key = 256;
static int shim_pthread_key_create(unsigned long *key_out, void (*dtor)(void *)) {
    (void)dtor;
    int k = __sync_fetch_and_add(&g_next_darwin_key, 1);
    if (k >= 512) return EAGAIN;
    *key_out = (unsigned long)k;
    return 0;
}
static void *shim_pthread_getspecific(unsigned long key) {
    ensure_darwin_gs();
    return key < 512 ? (void *)(uintptr_t)g_darwin_tsd[key] : NULL;
}
static int shim_pthread_setspecific(unsigned long key, const void *val) {
    ensure_darwin_gs();
    if (key >= 512) return EINVAL;
    g_darwin_tsd[key] = (uint64_t)(uintptr_t)val;
    return 0;
}
static int shim_pthread_mutex_lock(void *m) {
    uint32_t *word = (uint32_t *)((char *)m + 8);
    while (!__sync_bool_compare_and_swap(word, 0, 1)) sched_yield();
    return 0;
}
static int shim_pthread_mutex_unlock(void *m) {
    uint32_t *word = (uint32_t *)((char *)m + 8);
    __atomic_store_n(word, 0, __ATOMIC_RELEASE);
    return 0;
}
static int shim_pthread_cond_broadcast(void *c) { (void)c; return 0; }
static int shim_pthread_cond_wait(void *c, void *m) {
    (void)c;
    shim_pthread_mutex_unlock(m);
    sched_yield();
    shim_pthread_mutex_lock(m);
    return 0;
}
static int shim_pthread_key_init_np(int key, void (*dtor)(void *)) { (void)key; (void)dtor; return 0; }
static int shim_pthread_is_threaded_np(void) { return 1; }
static uint32_t shim_pthread_mach_thread_np(pthread_t t) {
    (void)t;
    ensure_darwin_gs();
    return *(uint32_t *)((char *)g_darwin_tsd + 24);
}
static int shim_pthread_getname_np(pthread_t t, char *buf, size_t len) { (void)t; if (len) buf[0] = 0; return 0; }

static int shim_vm_allocate(uint32_t task, uint64_t *addr, uint64_t size, int flags) {
    (void)task; (void)flags;
    size_t sz = (size + 4095ULL) & ~4095ULL;
    void *p = mmap(NULL, sz ? sz : 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return 3;
    *addr = (uint64_t)(uintptr_t)p;
    return 0;
}
static int shim_vm_deallocate(uint32_t task, uint64_t addr, uint64_t size) {
    (void)task;
    size_t sz = (size + 4095ULL) & ~4095ULL;
    munmap((void *)(uintptr_t)addr, sz ? sz : 4096);
    return 0;
}
static int shim_vm_remap(uint32_t task, uint64_t *dst, uint64_t size, uint64_t mask, int flags,
                         uint32_t src_task, uint64_t src, int copy, int *cur_prot, int *max_prot, int inh) {
    (void)task; (void)mask; (void)src_task; (void)copy; (void)inh;
    size_t sz = (size + 4095ULL) & ~4095ULL;
    void *p = mmap((flags & 1) ? NULL : (void *)(uintptr_t)*dst, sz, PROT_READ | PROT_WRITE | PROT_EXEC,
                   MAP_PRIVATE | MAP_ANONYMOUS | ((flags & 1) ? 0 : MAP_FIXED), -1, 0);
    if (p == MAP_FAILED) return 3;
    memcpy(p, (const void *)(uintptr_t)src, sz);
    mprotect(p, sz, PROT_READ | PROT_EXEC);
    *dst = (uint64_t)(uintptr_t)p;
    if (cur_prot) *cur_prot = 5;
    if (max_prot) *max_prot = 5;
    return 0;
}
static int shim_mach_port_deallocate(uint32_t task, uint32_t name) { (void)task; (void)name; return 0; }

static uint32_t shim_dyld_image_count(void) { return g_libobjc_base ? 1 : 0; }
static const void *shim_dyld_get_image_header(uint32_t idx) { return idx == 0 ? g_libobjc_base : NULL; }
static intptr_t shim_dyld_get_image_vmaddr_slide(uint32_t idx) { return idx == 0 ? (intptr_t)g_libobjc_base : 0; }
static const void *shim_dyld_image_header_containing_address(const void *addr) {
    uintptr_t a = (uintptr_t)addr, b = (uintptr_t)g_libobjc_base;
    return (b && a >= b && a < b + g_libobjc_span) ? g_libobjc_base : NULL;
}
static const char *shim_dyld_image_path_containing_address(const void *addr) {
    return shim_dyld_image_header_containing_address(addr) ? "/usr/lib/libobjc.A.dylib" : NULL;
}
static bool shim_dyld_is_memory_immutable(const void *addr, size_t len) { (void)addr; (void)len; return false; }
static const void *shim_dyld_get_shared_cache_range(size_t *len) { if (len) *len = 0; return NULL; }
static const char *shim_dyld_get_objc_selector(const char *name) { (void)name; return NULL; }
static void shim_dyld_for_each_objc_class(const char *name, void *cb) { (void)name; (void)cb; }
static void shim_dyld_for_each_objc_protocol(const char *name, void *cb) { (void)name; (void)cb; }
static bool shim_dyld_program_sdk_at_least(uint64_t v) { (void)v; return true; }
static bool shim_dyld_shared_cache_some_image_overridden(void) { return false; }
static const char *shim_dispatch_queue_get_label(void *q) { (void)q; return "main"; }
static void shim_simple_asl_log(int lvl, const char *fac, const char *msg) { (void)lvl; (void)fac; (void)msg; }
static void shim_assert_rtn(const char *fn, const char *file, int line, const char *expr) {
    fprintf(stderr, "Darling libobjc assertion failed: (%s) in %s (%s:%d)\n", expr, fn, file, line);
    abort();
}
static void shim_abort_with_reason(uint32_t ns, uint64_t code, const char *str, uint64_t flags) {
    (void)ns; (void)code; (void)flags;
    fprintf(stderr, "Darling libobjc abort: %s\n", str ? str : "");
    abort();
}
static unsigned long shim_next_prime(unsigned long n) {
    if (n <= 2) return 2;
    if ((n & 1) == 0) n++;
    for (;; n += 2) {
        bool ok = true;
        for (unsigned long d = 3; d * d <= n; d += 2) {
            if (n % d == 0) { ok = false; break; }
        }
        if (ok) return n;
    }
}
static void shim_noop(void) {}

static void *lookup_nlist(const uint8_t *x64, uint8_t *base, const char *wanted) {
    const struct mach_header_64_s *mh = (const struct mach_header_64_s *)x64;
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command_s *lc = (const struct load_command_s *)p;
        if (lc->cmd == 0x2) {
            uint32_t symoff = *(const uint32_t *)(p + 8);
            uint32_t nsyms  = *(const uint32_t *)(p + 12);
            uint32_t stroff = *(const uint32_t *)(p + 16);
            const char *strs = (const char *)(x64 + stroff);
            for (uint32_t j = 0; j < nsyms; j++) {
                const uint8_t *s = x64 + symoff + j * 16;
                uint32_t strx = *(const uint32_t *)s;
                uint8_t type = s[4];
                uint64_t val = *(const uint64_t *)(s + 8);
                if ((type & 0x0e) == 0x0e && strcmp(strs + strx, wanted) == 0) {
                    return base + val;
                }
            }
        }
        p += lc->cmdsize;
    }
    return NULL;
}

static void *resolve_darwin_symbol(const uint8_t *x64, const char *sym) {
    if (strcmp(sym, "_objc_release") == 0) return lookup_nlist(x64, (uint8_t *)g_libobjc_base, "_objc_release");
    if (strcmp(sym, "_malloc") == 0) return (void *)arena_malloc;
    if (strcmp(sym, "_calloc") == 0) return (void *)arena_calloc;
    if (strcmp(sym, "_realloc") == 0) return (void *)arena_realloc;
    if (strcmp(sym, "_free") == 0) return (void *)arena_free;
    if (strcmp(sym, "_posix_memalign") == 0) return (void *)arena_posix_memalign;
    if (strcmp(sym, "_malloc_size") == 0) return (void *)arena_malloc_size;
    if (strcmp(sym, "_strdup") == 0) return (void *)shim_strdup;
    if (strcmp(sym, "__DefaultRuneLocale") == 0) return shim_default_rune_locale;
    if (strcmp(sym, "___stack_chk_guard") == 0) return &shim_stack_chk_guard;
    if (strcmp(sym, "___stderrp") == 0) return &stderr;
    if (strcmp(sym, "___progname") == 0) return &shim_progname;
    if (strcmp(sym, "__NSConcreteStackBlock") == 0) return shim_ns_concrete_stack_block;
    if (strcmp(sym, "_mach_task_self_") == 0) return &shim_mach_task_self;
    if (strcmp(sym, "_vm_page_size") == 0) return &shim_vm_page_size;
    if (strcmp(sym, "dyld_stub_binder") == 0) return (void *)shim_noop;
    if (strcmp(sym, "__dyld_objc_notify_register") == 0) return (void *)shim_dyld_objc_notify_register;
    if (strcmp(sym, "_getsectiondata") == 0 || strcmp(sym, "_getsectdatafromheader_64") == 0) return (void *)shim_getsectiondata;
    if (strcmp(sym, "_getsegmentdata") == 0) return (void *)shim_getsegmentdata;
    if (strcmp(sym, "___bzero") == 0) return (void *)shim_bzero;
    if (strcmp(sym, "_memset_s") == 0) return (void *)shim_memset_s;
    if (strcmp(sym, "_reallocf") == 0) return (void *)shim_reallocf;
    if (strcmp(sym, "_strlcpy") == 0) return (void *)shim_strlcpy;
    if (strcmp(sym, "_fls") == 0) return (void *)shim_fls;
    if (strcmp(sym, "___error") == 0) return (void *)shim_error;
    if (strcmp(sym, "_issetugid") == 0) return (void *)shim_issetugid;
    if (strcmp(sym, "__NSGetEnviron") == 0) return (void *)shim_NSGetEnviron;
    if (strcmp(sym, "__NSGetMachExecuteHeader") == 0) return (void *)shim_NSGetMachExecuteHeader;
    if (strcmp(sym, "_arc4random_buf") == 0) return (void *)shim_arc4random_buf;
    if (strcmp(sym, "_clock_gettime_nsec_np") == 0) return (void *)shim_clock_gettime_nsec_np;
    if (strcmp(sym, "_malloc_default_zone") == 0) return (void *)shim_malloc_default_zone;
    if (strcmp(sym, "_malloc_zone_from_ptr") == 0) return (void *)shim_malloc_zone_from_ptr;
    if (strcmp(sym, "_malloc_zone_malloc") == 0) return (void *)shim_malloc_zone_malloc;
    if (strcmp(sym, "_malloc_zone_calloc") == 0) return (void *)shim_malloc_zone_calloc;
    if (strcmp(sym, "_malloc_zone_memalign") == 0) return (void *)shim_malloc_zone_memalign;
    if (strcmp(sym, "_malloc_zone_batch_malloc") == 0) return (void *)shim_malloc_zone_batch_malloc;
    if (strcmp(sym, "_OSAtomicCompareAndSwap32Barrier") == 0) return (void *)shim_OSAtomicCAS32;
    if (strcmp(sym, "_OSAtomicCompareAndSwapPtr") == 0 || strcmp(sym, "_OSAtomicCompareAndSwapPtrBarrier") == 0) return (void *)shim_OSAtomicCASPtr;
    if (strcmp(sym, "_OSAtomicIncrement32Barrier") == 0) return (void *)shim_OSAtomicInc32;
    if (strcmp(sym, "_OSAtomicDecrement32Barrier") == 0) return (void *)shim_OSAtomicDec32;
    if (strcmp(sym, "_os_unfair_lock_lock_with_options") == 0) return (void *)shim_unfair_lock;
    if (strcmp(sym, "_os_unfair_lock_unlock") == 0) return (void *)shim_unfair_unlock;
    if (strcmp(sym, "_os_unfair_recursive_lock_lock_with_options") == 0) return (void *)shim_unfair_rec_lock;
    if (strcmp(sym, "_os_unfair_recursive_lock_trylock") == 0) return (void *)shim_unfair_rec_trylock;
    if (strcmp(sym, "_os_unfair_recursive_lock_unlock") == 0) return (void *)shim_unfair_rec_unlock;
    if (strcmp(sym, "_os_unfair_recursive_lock_tryunlock4objc") == 0) return (void *)shim_unfair_rec_tryunlock4objc;
    if (strcmp(sym, "_pthread_key_create") == 0) return (void *)shim_pthread_key_create;
    if (strcmp(sym, "_pthread_getspecific") == 0) return (void *)shim_pthread_getspecific;
    if (strcmp(sym, "_pthread_setspecific") == 0) return (void *)shim_pthread_setspecific;
    if (strcmp(sym, "_pthread_mutex_lock") == 0) return (void *)shim_pthread_mutex_lock;
    if (strcmp(sym, "_pthread_mutex_unlock") == 0) return (void *)shim_pthread_mutex_unlock;
    if (strcmp(sym, "_pthread_cond_broadcast") == 0) return (void *)shim_pthread_cond_broadcast;
    if (strcmp(sym, "_pthread_cond_wait") == 0) return (void *)shim_pthread_cond_wait;
    if (strcmp(sym, "_pthread_key_init_np") == 0) return (void *)shim_pthread_key_init_np;
    if (strcmp(sym, "_pthread_is_threaded_np") == 0) return (void *)shim_pthread_is_threaded_np;
    if (strcmp(sym, "_pthread_mach_thread_np") == 0) return (void *)shim_pthread_mach_thread_np;
    if (strcmp(sym, "_pthread_getname_np") == 0) return (void *)shim_pthread_getname_np;
    if (strcmp(sym, "_vm_allocate") == 0) return (void *)shim_vm_allocate;
    if (strcmp(sym, "_vm_deallocate") == 0) return (void *)shim_vm_deallocate;
    if (strcmp(sym, "_vm_remap") == 0) return (void *)shim_vm_remap;
    if (strcmp(sym, "_mach_port_deallocate") == 0) return (void *)shim_mach_port_deallocate;
    if (strcmp(sym, "__dyld_image_count") == 0) return (void *)shim_dyld_image_count;
    if (strcmp(sym, "__dyld_get_image_header") == 0) return (void *)shim_dyld_get_image_header;
    if (strcmp(sym, "__dyld_get_image_vmaddr_slide") == 0) return (void *)shim_dyld_get_image_vmaddr_slide;
    if (strcmp(sym, "_dyld_image_header_containing_address") == 0) return (void *)shim_dyld_image_header_containing_address;
    if (strcmp(sym, "_dyld_image_path_containing_address") == 0) return (void *)shim_dyld_image_path_containing_address;
    if (strcmp(sym, "__dyld_is_memory_immutable") == 0) return (void *)shim_dyld_is_memory_immutable;
    if (strcmp(sym, "__dyld_get_shared_cache_range") == 0) return (void *)shim_dyld_get_shared_cache_range;
    if (strcmp(sym, "__dyld_get_objc_selector") == 0) return (void *)shim_dyld_get_objc_selector;
    if (strcmp(sym, "__dyld_for_each_objc_class") == 0) return (void *)shim_dyld_for_each_objc_class;
    if (strcmp(sym, "__dyld_for_each_objc_protocol") == 0) return (void *)shim_dyld_for_each_objc_protocol;
    if (strcmp(sym, "_dyld_program_sdk_at_least") == 0) return (void *)shim_dyld_program_sdk_at_least;
    if (strcmp(sym, "_dyld_shared_cache_some_image_overridden") == 0) return (void *)shim_dyld_shared_cache_some_image_overridden;
    if (strcmp(sym, "_dispatch_queue_get_label") == 0) return (void *)shim_dispatch_queue_get_label;
    if (strcmp(sym, "__simple_asl_log") == 0) return (void *)shim_simple_asl_log;
    if (strcmp(sym, "___assert_rtn") == 0) return (void *)shim_assert_rtn;
    if (strcmp(sym, "_abort_with_reason") == 0) return (void *)shim_abort_with_reason;
    if (strcmp(sym, "__ZNSt3__112__next_primeEm") == 0) return (void *)shim_next_prime;
    if (strcmp(sym, "_fstat$INODE64") == 0) return dlsym(RTLD_DEFAULT, "fstat");
    if (strcmp(sym, "_lstat$INODE64") == 0) return dlsym(RTLD_DEFAULT, "lstat");
    if (sym[0] == '_') {
        void *p = dlsym(RTLD_DEFAULT, sym + 1);
        if (p) return p;
    }
    void *p = dlsym(RTLD_DEFAULT, sym);
    if (p) return p;
    return (void *)shim_noop;
}

static uint64_t read_uleb(const uint8_t **p) {
    uint64_t val = 0; int shift = 0;
    while (1) {
        uint8_t b = *(*p)++;
        val |= (uint64_t)(b & 0x7f) << shift;
        if (!(b & 0x80)) return val;
        shift += 7;
    }
}
static int64_t read_sleb(const uint8_t **p) {
    int64_t val = 0; int shift = 0; uint8_t b;
    do {
        b = *(*p)++;
        val |= (int64_t)(b & 0x7f) << shift;
        shift += 7;
    } while (b & 0x80);
    if ((shift < 64) && (b & 0x40)) val |= -(1LL << shift);
    return val;
}

static void apply_rebase(uint8_t *base, struct segment_command_64_s **segs, const uint8_t *start, uint32_t size) {
    const uint8_t *p = start, *end = start + size;
    int seg = 0; uint64_t off = 0;
    uintptr_t slide = (uintptr_t)base;
    while (p < end) {
        uint8_t b = *p++, op = b & 0xf0, imm = b & 0x0f;
        if (op == 0x00) break;
        else if (op == 0x10) {}
        else if (op == 0x20) { seg = imm; off = read_uleb(&p); }
        else if (op == 0x30) { off += read_uleb(&p); }
        else if (op == 0x40) { off += imm * 8; }
        else if (op == 0x50 || op == 0x60 || op == 0x70 || op == 0x80) {
            uint64_t cnt = (op == 0x50) ? imm : (op == 0x60 || op == 0x80) ? read_uleb(&p) : 1;
            uint64_t skip = (op == 0x80) ? read_uleb(&p) : 0;
            for (uint64_t i = 0; i < cnt; i++) {
                uint64_t *slot = (uint64_t *)(base + segs[seg]->vmaddr + off);
                *slot += slide;
                off += 8 + skip;
            }
            if (op == 0x70) off += read_uleb(&p);
        }
    }
}

static void apply_bind(const uint8_t *x64, uint8_t *base, struct segment_command_64_s **segs, const uint8_t *start, uint32_t size) {
    const uint8_t *p = start, *end = start + size;
    int seg = 0; uint64_t off = 0; int64_t addend = 0; const char *name = "";
    while (p < end) {
        uint8_t b = *p++, op = b & 0xf0, imm = b & 0x0f;
        if (op == 0x00) { seg = 0; off = 0; addend = 0; name = ""; }
        else if (op == 0x10 || op == 0x30) {}
        else if (op == 0x20) { read_uleb(&p); }
        else if (op == 0x40) { name = (const char *)p; p += strlen(name) + 1; }
        else if (op == 0x50) {}
        else if (op == 0x60) { addend = read_sleb(&p); }
        else if (op == 0x70) { seg = imm; off = read_uleb(&p); }
        else if (op == 0x80) { off += read_uleb(&p); }
        else if (op == 0x90 || op == 0xa0 || op == 0xb0 || op == 0xc0) {
            uint64_t cnt = (op == 0xc0) ? read_uleb(&p) : 1;
            uint64_t skip = (op == 0xc0) ? read_uleb(&p) : 0;
            void *sym = resolve_darwin_symbol(x64, name);
            for (uint64_t i = 0; i < cnt; i++) {
                uint64_t *slot = (uint64_t *)(base + segs[seg]->vmaddr + off);
                *slot = (uint64_t)((uintptr_t)sym + addend);
                off += 8 + skip;
            }
            if (op == 0xa0) off += read_uleb(&p);
            if (op == 0xb0) off += imm * 8;
        }
    }
}

/* Bound function pointers into Darling's x86-64 libobjc.A.dylib */
static void (*fn_objc_init)(void);
static void *(*fn_objc_getClass)(const char *);
static void *(*fn_objc_lookUpClass)(const char *);
static void *(*fn_object_getClass)(void *);
static void *(*fn_class_getSuperclass)(void *);
static const char *(*fn_class_getName)(void *);
static void *(*fn_sel_registerName)(const char *);
static const char *(*fn_sel_getName)(void *);
static void *(*fn_class_getMethodImplementation)(void *, void *);
static void *(*fn_class_getInstanceMethod)(void *, void *);
static const char *(*fn_method_getTypeEncoding)(void *);
static void *(*fn_objc_allocateClassPair)(void *, const char *, size_t);
static void (*fn_objc_registerClassPair)(void *);
static bool (*fn_class_addMethod)(void *, void *, void *, const char *);
static void *(*fn_class_replaceMethod)(void *, void *, void *, const char *);
static void *(*fn_objc_retain)(void *);
static void (*fn_objc_release)(void *);
static void *(*fn_objc_autorelease)(void *);
static void *(*fn_objc_retainAutorelease)(void *);
static void *(*fn_objc_retainAutoreleaseRV)(void *);
static void *(*fn_objc_unsafeClaimAutoreleasedRV)(void *);
static void *(*fn_objc_autoreleasePoolPush)(void);
static void (*fn_objc_autoreleasePoolPop)(void *);
static void *g_nsobject_cls = NULL;
static void *g_nsobject_meta = NULL;
static void *g_empty_cache_ptr = NULL;
static void *fn_objc_msgSend = NULL;

int macrun_load_darling_libobjc(const char *dylib_path) {
    if (g_libobjc_loaded) return 0;
    ensure_darwin_gs();
    if (!init_shared_arena()) return -1;

    int fd = open(dylib_path, O_RDONLY);
    if (fd < 0) return -2;
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 4096) { close(fd); return -3; }
    uint8_t *file = (uint8_t *)mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (file == MAP_FAILED) return -4;

    const uint8_t *x64 = file;
    size_t x64_len = (size_t)st.st_size;
    uint32_t magic_be = __builtin_bswap32(*(const uint32_t *)file);
    if (magic_be == 0xcafebabeU) {
        uint32_t nfat = __builtin_bswap32(*(const uint32_t *)(file + 4));
        bool found = false;
        for (uint32_t i = 0; i < nfat && 8 + (i + 1) * 20 <= (size_t)st.st_size; i++) {
            uint32_t cputype = __builtin_bswap32(*(const uint32_t *)(file + 8 + i * 20));
            uint32_t off = __builtin_bswap32(*(const uint32_t *)(file + 8 + i * 20 + 8));
            uint32_t sz = __builtin_bswap32(*(const uint32_t *)(file + 8 + i * 20 + 12));
            if (cputype == 0x01000007U && off + sz <= (size_t)st.st_size) {
                x64 = file + off;
                x64_len = sz;
                found = true;
                break;
            }
        }
        if (!found) { munmap(file, (size_t)st.st_size); return -5; }
    }

    const struct mach_header_64_s *mh = (const struct mach_header_64_s *)x64;
    if (mh->magic != 0xfeedfacfU || mh->cputype != 0x01000007U) {
        munmap(file, (size_t)st.st_size);
        return -6;
    }

    struct segment_command_64_s *segs[16] = {0};
    int nsegs = 0;
    uint64_t max_vm = 0;
    uint32_t dyld_vals[10] = {0};
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command_s *lc = (const struct load_command_s *)p;
        if (lc->cmd == 0x19 && nsegs < 16) {
            struct segment_command_64_s *seg = (struct segment_command_64_s *)p;
            segs[nsegs++] = seg;
            if (seg->vmaddr + seg->vmsize > max_vm) max_vm = seg->vmaddr + seg->vmsize;
        } else if (lc->cmd == 0x80000022U || lc->cmd == 0x22U) {
            memcpy(dyld_vals, p + 8, sizeof(dyld_vals));
        }
        p += lc->cmdsize;
    }
    if (max_vm == 0 || max_vm > 64 * 1024 * 1024) {
        munmap(file, (size_t)st.st_size);
        return -7;
    }

    uint8_t *base = (uint8_t *)mmap((void *)LIBOBJC_HINT_ADDR, (size_t)max_vm,
                                    PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (base == MAP_FAILED) { munmap(file, (size_t)st.st_size); return -8; }
    g_libobjc_base = base;
    g_libobjc_span = (size_t)max_vm;

    for (int i = 0; i < nsegs; i++) {
        if (segs[i]->filesize > 0 && segs[i]->fileoff + segs[i]->filesize <= x64_len) {
            memcpy(base + segs[i]->vmaddr, x64 + segs[i]->fileoff, segs[i]->filesize);
        }
    }

    if (dyld_vals[1]) apply_rebase(base, segs, x64 + dyld_vals[0], dyld_vals[1]);
    if (dyld_vals[3]) apply_bind(x64, base, segs, x64 + dyld_vals[2], dyld_vals[3]);
    if (dyld_vals[7]) apply_bind(x64, base, segs, x64 + dyld_vals[6], dyld_vals[7]);

    for (int i = 0; i < nsegs; i++) {
        int prot = 0;
        if (segs[i]->initprot & 1) prot |= PROT_READ;
        if (segs[i]->initprot & 2) prot |= PROT_WRITE;
        if (segs[i]->initprot & 4) prot |= PROT_EXEC;
        mprotect(base + segs[i]->vmaddr, segs[i]->vmsize, prot);
    }

    fn_objc_init = lookup_nlist(x64, base, "__objc_init");
    fn_objc_getClass = lookup_nlist(x64, base, "_objc_getClass");
    fn_objc_lookUpClass = lookup_nlist(x64, base, "_objc_lookUpClass");
    fn_object_getClass = lookup_nlist(x64, base, "_object_getClass");
    fn_class_getSuperclass = lookup_nlist(x64, base, "_class_getSuperclass");
    fn_class_getName = lookup_nlist(x64, base, "_class_getName");
    fn_sel_registerName = lookup_nlist(x64, base, "_sel_registerName");
    fn_sel_getName = lookup_nlist(x64, base, "_sel_getName");
    fn_class_getMethodImplementation = lookup_nlist(x64, base, "_class_getMethodImplementation");
    fn_class_getInstanceMethod = lookup_nlist(x64, base, "_class_getInstanceMethod");
    fn_method_getTypeEncoding = lookup_nlist(x64, base, "_method_getTypeEncoding");
    fn_objc_allocateClassPair = lookup_nlist(x64, base, "_objc_allocateClassPair");
    fn_objc_registerClassPair = lookup_nlist(x64, base, "_objc_registerClassPair");
    fn_class_addMethod = lookup_nlist(x64, base, "_class_addMethod");
    fn_class_replaceMethod = lookup_nlist(x64, base, "_class_replaceMethod");
    fn_objc_retain = lookup_nlist(x64, base, "_objc_retain");
    fn_objc_release = lookup_nlist(x64, base, "_objc_release");
    fn_objc_autorelease = lookup_nlist(x64, base, "_objc_autorelease");
    fn_objc_retainAutorelease = lookup_nlist(x64, base, "_objc_retainAutorelease");
    fn_objc_retainAutoreleaseRV = lookup_nlist(x64, base, "_objc_retainAutoreleaseReturnValue");
    fn_objc_unsafeClaimAutoreleasedRV = lookup_nlist(x64, base, "_objc_unsafeClaimAutoreleasedReturnValue");
    fn_objc_autoreleasePoolPush = lookup_nlist(x64, base, "_objc_autoreleasePoolPush");
    fn_objc_autoreleasePoolPop = lookup_nlist(x64, base, "_objc_autoreleasePoolPop");
    fn_objc_msgSend = lookup_nlist(x64, base, "_objc_msgSend");
    g_empty_cache_ptr = lookup_nlist(x64, base, "__objc_empty_cache");

    munmap(file, (size_t)st.st_size);
    if (!fn_objc_init || !fn_sel_registerName || !fn_class_getMethodImplementation) return -9;

    fn_objc_init();
    g_nsobject_cls = fn_objc_getClass("NSObject");
    g_nsobject_meta = g_nsobject_cls ? fn_object_getClass(g_nsobject_cls) : NULL;
    if (!g_empty_cache_ptr) g_empty_cache_ptr = g_arena_base + 16;
    g_libobjc_loaded = true;
    return 0;
}

uint64_t macrun_darling_libobjc_base(void) { return (uint64_t)(uintptr_t)g_libobjc_base; }
uint64_t macrun_darling_libobjc_span(void) { return (uint64_t)g_libobjc_span; }
uint64_t macrun_darling_arena_base(void)   { return (uint64_t)(uintptr_t)g_arena_base; }
uint64_t macrun_darling_arena_size(void)   { return (uint64_t)g_arena_size; }
uint64_t macrun_darling_nsobject(void)     { return (uint64_t)(uintptr_t)g_nsobject_cls; }
uint64_t macrun_darling_nsobject_meta(void){ return (uint64_t)(uintptr_t)g_nsobject_meta; }
uint64_t macrun_darling_empty_cache(void)  { return (uint64_t)(uintptr_t)g_empty_cache_ptr; }
uint64_t macrun_darling_objc_msgsend(void) { return (uint64_t)(uintptr_t)fn_objc_msgSend; }

uint64_t macrun_sel_register_name(const char *name) {
    ensure_darwin_gs();
    /* Place a permanent copy inside the shared arena so guest code can read `(const char *)SEL` too */
    size_t len = strlen(name) + 1;
    char *copy = (char *)arena_malloc(len);
    memcpy(copy, name, len);
    return (uint64_t)(uintptr_t)fn_sel_registerName(copy);
}
const char *macrun_sel_get_name(uint64_t sel) {
    ensure_darwin_gs();
    return sel ? fn_sel_getName((void *)(uintptr_t)sel) : "";
}
uint64_t macrun_objc_get_class(const char *name) {
    ensure_darwin_gs();
    return (uint64_t)(uintptr_t)fn_objc_lookUpClass(name);
}
uint64_t macrun_objc_object_get_class(uint64_t obj) {
    ensure_darwin_gs();
    return obj ? (uint64_t)(uintptr_t)fn_object_getClass((void *)(uintptr_t)obj) : 0;
}
uint64_t macrun_objc_allocate_class_pair(uint64_t super_cls, const char *name, size_t extra_bytes) {
    ensure_darwin_gs();
    return (uint64_t)(uintptr_t)fn_objc_allocateClassPair((void *)(uintptr_t)super_cls, name, extra_bytes);
}
void macrun_objc_register_class_pair(uint64_t cls) {
    ensure_darwin_gs();
    fn_objc_registerClassPair((void *)(uintptr_t)cls);
}
uint64_t macrun_arena_alloc_bytes(const uint8_t *data, size_t len) {
    void *p = arena_malloc(len ? len : 16);
    if (p && len) memcpy(p, data, len);
    return (uint64_t)(uintptr_t)p;
}
uint64_t macrun_autorelease_pool_push(void) {
    ensure_darwin_gs();
    return (uint64_t)(uintptr_t)fn_objc_autoreleasePoolPush();
}
void macrun_autorelease_pool_pop(uint64_t pool) {
    ensure_darwin_gs();
    fn_objc_autoreleasePoolPop((void *)(uintptr_t)pool);
}

/* =========================================================================
 * 3. Guest-IMP Sentinel Table & Method Type-Encoding ABI Planner
 * ========================================================================= */

#define MAX_GUEST_IMPS 16384
static uint8_t g_guest_imp_tags[MAX_GUEST_IMPS * 8] __attribute__((aligned(16)));
static uint64_t g_guest_imp_targets[MAX_GUEST_IMPS];
static uint32_t g_guest_imp_count = 1; /* index 0 unused */

static inline bool is_guest_imp_tag(const void *imp, uint64_t *out_guest_addr) {
    uintptr_t a = (uintptr_t)imp;
    uintptr_t base = (uintptr_t)g_guest_imp_tags;
    if (a >= base + 8 && a < base + (uintptr_t)g_guest_imp_count * 8) {
        uint32_t idx = (uint32_t)((a - base) >> 3);
        *out_guest_addr = g_guest_imp_targets[idx];
        return true;
    }
    return false;
}

int macrun_add_method(uint64_t cls, uint64_t sel, uint64_t imp_addr, const char *types, int is_guest_imp, int replace) {
    ensure_darwin_gs();
    void *imp_ptr = (void *)(uintptr_t)imp_addr;
    if (is_guest_imp) {
        uint32_t idx = __sync_fetch_and_add(&g_guest_imp_count, 1);
        if (idx >= MAX_GUEST_IMPS) return 0;
        g_guest_imp_targets[idx] = imp_addr;
        imp_ptr = (void *)(g_guest_imp_tags + (size_t)idx * 8);
    }
    size_t tlen = strlen(types ? types : "v@:") + 1;
    char *tcopy = (char *)arena_malloc(tlen);
    memcpy(tcopy, types ? types : "v@:", tlen);
    if (replace) {
        fn_class_replaceMethod((void *)(uintptr_t)cls, (void *)(uintptr_t)sel, imp_ptr, tcopy);
        return 1;
    }
    return fn_class_addMethod((void *)(uintptr_t)cls, (void *)(uintptr_t)sel, imp_ptr, tcopy) ? 1 : 0;
}

static void shim_noop_initialize(void *self, void *cmd) { (void)self; (void)cmd; }

void macrun_install_noop_initialize(uint64_t meta_cls) {
    ensure_darwin_gs();
    void *sel = fn_sel_registerName("initialize");
    fn_class_addMethod((void *)(uintptr_t)meta_cls, sel, (void *)shim_noop_initialize, "v@:");
}

/* ABI descriptor kinds */
enum {
    ABI_VOID = 0,
    ABI_BOOL,
    ABI_I8, ABI_U8,
    ABI_I16, ABI_U16,
    ABI_I32, ABI_U32,
    ABI_I64, ABI_U64,
    ABI_ID, ABI_CLASS, ABI_SEL, ABI_CSTR, ABI_PTR,
    ABI_F32, ABI_F64,
    ABI_HFA_F32,     /* size = 4 * count, count = 1..4 */
    ABI_HFA_F64,     /* size = 8 * count, count = 1..4 */
    ABI_STRUCT_SMALL,/* 1..16B non-HFA; eb_sse bitmask for eightbytes 0,1 */
    ABI_STRUCT_LARGE /* >16B non-HFA */
};

struct abi_item {
    uint8_t kind;
    uint8_t count;      /* HFA count (1..4) or eb_sse mask for ABI_STRUCT_SMALL */
    uint8_t align;
    uint8_t pad;
    uint16_t size;
};

#define MAX_METHOD_ARGS 20
enum {
    FAST_GENERAL = 0,
    FAST_INT0 = 1, /* (id, SEL) -> int/ptr/bool */
    FAST_INT1 = 2, /* (id, SEL, int/ptr/cls/sel) -> int/ptr/bool */
    FAST_INT2 = 3  /* (id, SEL, int/ptr, int/ptr) -> int/ptr/bool */
};

struct method_plan {
    void *cls;
    void *sel;
    void *imp;
    uint8_t fast_kind;
    uint8_t argc; /* includes self and _cmd */
    struct abi_item ret;
    struct abi_item args[MAX_METHOD_ARGS];
};

static inline size_t align_up_sz(size_t v, size_t a) { return (v + a - 1) & ~(a - 1); }

static const char *skip_qualifiers(const char *s) {
    while (*s && strchr("rnNoORVAj", *s)) s++;
    return s;
}
static const char *skip_digits(const char *s) {
    if (*s == '+' || *s == '-') s++;
    while (*s >= '0' && *s <= '9') s++;
    return s;
}

struct flat_info {
    bool all_float;
    uint8_t float_elem_size; /* 4 or 8 */
    uint16_t float_count;
    bool eb_has_int[2];
    bool eb_has_flt[2];
};

static const char *parse_one_type(const char *s, struct abi_item *out, struct flat_info *fi, size_t base_off);

static const char *parse_struct_body(const char *s, struct abi_item *out, struct flat_info *parent_fi, size_t parent_off) {
    /* s points right after '{' */
    int depth = 1;
    const char *scan = s, *eq = NULL;
    while (*scan && depth > 0) {
        if (*scan == '{') depth++;
        else if (*scan == '}') { depth--; if (depth == 0) break; }
        else if (*scan == '=' && depth == 1 && !eq) eq = scan;
        scan++;
    }
    if (!eq) {
        out->kind = ABI_STRUCT_SMALL; out->size = 0; out->align = 1; out->count = 0;
        return *scan == '}' ? scan + 1 : scan;
    }
    struct flat_info local_fi = { true, 0, 0, {false, false}, {false, false} };
    size_t off = 0, max_align = 1;
    const char *cur = eq + 1;
    while (cur < scan) {
        if (*cur == '"') {
            const char *q = strchr(cur + 1, '"');
            if (!q || q >= scan) break;
            cur = q + 1;
        }
        struct abi_item field = {0};
        size_t aligned_field_off = 0;
        /* Peek alignment via temporary parse */
        struct flat_info sub_fi = { true, 0, 0, {false, false}, {false, false} };
        const char *next = parse_one_type(cur, &field, &sub_fi, 0);
        if (field.size > 0) {
            if (field.align > max_align) max_align = field.align;
            aligned_field_off = align_up_sz(off, field.align);
            /* Re-record eightbyte classification at actual offset */
            struct abi_item dummy = {0};
            parse_one_type(cur, &dummy, &local_fi, aligned_field_off);
            if (parent_fi) parse_one_type(cur, &dummy, parent_fi, parent_off + aligned_field_off);
            off = aligned_field_off + field.size;
        }
        cur = next;
    }
    size_t total = align_up_sz(off, max_align);
    out->align = (uint8_t)max_align;
    out->size = (uint16_t)total;
    if (local_fi.all_float && local_fi.float_count >= 1 && local_fi.float_count <= 4 &&
        total == (size_t)local_fi.float_elem_size * local_fi.float_count) {
        out->kind = (local_fi.float_elem_size == 4) ? ABI_HFA_F32 : ABI_HFA_F64;
        out->count = (uint8_t)local_fi.float_count;
    } else if (total <= 16) {
        uint8_t sse_mask = 0;
        for (int eb = 0; eb < 2; eb++) {
            if (local_fi.eb_has_flt[eb] && !local_fi.eb_has_int[eb]) sse_mask |= (1u << eb);
        }
        out->kind = ABI_STRUCT_SMALL;
        out->count = sse_mask;
    } else {
        out->kind = ABI_STRUCT_LARGE;
        out->count = 0;
    }
    return *scan == '}' ? scan + 1 : scan;
}

static void mark_fi_scalar(struct flat_info *fi, size_t off, size_t sz, bool is_flt) {
    if (!fi) return;
    if (is_flt) {
        if (fi->float_elem_size == 0) fi->float_elem_size = (uint8_t)sz;
        else if (fi->float_elem_size != sz) fi->all_float = false;
        fi->float_count++;
    } else {
        fi->all_float = false;
    }
    if (off < 16) {
        int eb = (int)(off >> 3);
        if (is_flt) fi->eb_has_flt[eb] = true;
        else fi->eb_has_int[eb] = true;
    }
}

static const char *parse_one_type(const char *s, struct abi_item *out, struct flat_info *fi, size_t base_off) {
    s = skip_qualifiers(s);
    if (!*s) { out->kind = ABI_VOID; out->size = 0; out->align = 1; return s; }
    char ch = *s++;
    switch (ch) {
        case 'v': out->kind = ABI_VOID; out->size = 0; out->align = 1; return s;
        case 'B': out->kind = ABI_BOOL; out->size = 1; out->align = 1; mark_fi_scalar(fi, base_off, 1, false); return s;
        case 'c': out->kind = ABI_I8;   out->size = 1; out->align = 1; mark_fi_scalar(fi, base_off, 1, false); return s;
        case 'C': out->kind = ABI_U8;   out->size = 1; out->align = 1; mark_fi_scalar(fi, base_off, 1, false); return s;
        case 's': out->kind = ABI_I16;  out->size = 2; out->align = 2; mark_fi_scalar(fi, base_off, 2, false); return s;
        case 'S': out->kind = ABI_U16;  out->size = 2; out->align = 2; mark_fi_scalar(fi, base_off, 2, false); return s;
        case 'i': out->kind = ABI_I32;  out->size = 4; out->align = 4; mark_fi_scalar(fi, base_off, 4, false); return s;
        case 'I': out->kind = ABI_U32;  out->size = 4; out->align = 4; mark_fi_scalar(fi, base_off, 4, false); return s;
        case 'l': case 'q': out->kind = ABI_I64; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false); return s;
        case 'L': case 'Q': out->kind = ABI_U64; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false); return s;
        case 'f': out->kind = ABI_F32;  out->size = 4; out->align = 4; mark_fi_scalar(fi, base_off, 4, true); return s;
        case 'd': case 'D': out->kind = ABI_F64; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, true); return s;
        case '#': out->kind = ABI_CLASS;out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false); return s;
        case ':': out->kind = ABI_SEL;  out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false); return s;
        case '*': out->kind = ABI_CSTR; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false); return s;
        case '@':
            if (*s == '?') s++;
            else if (*s == '"') { const char *q = strchr(s + 1, '"'); if (q) s = q + 1; }
            out->kind = ABI_ID; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false);
            return s;
        case '^':
            if (*s == '?') s++;
            else if (*s && !strchr(")}]=0123456789+-", *s)) {
                struct abi_item tmp = {0};
                s = parse_one_type(s, &tmp, NULL, 0);
            }
            out->kind = ABI_PTR; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false);
            return s;
        case '[': {
            uint32_t cnt = 0;
            while (*s >= '0' && *s <= '9') { cnt = cnt * 10 + (uint32_t)(*s - '0'); s++; }
            struct abi_item elem = {0};
            s = parse_one_type(s, &elem, NULL, 0);
            if (*s == ']') s++;
            size_t total = (size_t)elem.size * cnt;
            out->align = elem.align;
            out->size = (uint16_t)total;
            if ((elem.kind == ABI_F32 || elem.kind == ABI_F64) && cnt >= 1 && cnt <= 4) {
                out->kind = (elem.kind == ABI_F32) ? ABI_HFA_F32 : ABI_HFA_F64;
                out->count = (uint8_t)cnt;
                for (uint32_t i = 0; i < cnt; i++) mark_fi_scalar(fi, base_off + i * elem.size, elem.size, true);
            } else {
                if (fi) fi->all_float = false;
                out->kind = (total <= 16) ? ABI_STRUCT_SMALL : ABI_STRUCT_LARGE;
                out->count = 0;
            }
            return s;
        }
        case '{':
            return parse_struct_body(s, out, fi, base_off);
        case '(': {
            int depth = 1;
            while (*s && depth > 0) {
                if (*s == '(') depth++;
                else if (*s == ')') depth--;
                s++;
            }
            if (fi) fi->all_float = false;
            out->kind = ABI_STRUCT_SMALL; out->size = 8; out->align = 8; out->count = 0;
            return s;
        }
        default:
            out->kind = ABI_U64; out->size = 8; out->align = 8; mark_fi_scalar(fi, base_off, 8, false);
            return s;
    }
}

static inline bool is_int_gpr_kind(uint8_t k) {
    return k >= ABI_BOOL && k <= ABI_PTR;
}

static void build_method_plan(struct method_plan *plan, void *cls, void *sel, void *imp, const char *types) {
    memset(plan, 0, sizeof(*plan));
    plan->cls = cls;
    plan->sel = sel;
    plan->imp = imp;
    if (!types || !*types) types = "@@:@@@@@@";
    const char *p = parse_one_type(types, &plan->ret, NULL, 0);
    p = skip_digits(p);
    uint8_t argc = 0;
    while (*p && argc < MAX_METHOD_ARGS) {
        p = parse_one_type(p, &plan->args[argc], NULL, 0);
        p = skip_digits(p);
        argc++;
    }
    if (argc < 2) {
        plan->args[0].kind = ABI_ID; plan->args[0].size = 8; plan->args[0].align = 8;
        plan->args[1].kind = ABI_SEL; plan->args[1].size = 8; plan->args[1].align = 8;
        argc = 2;
    }
    plan->argc = argc;
    bool fast_ret = (plan->ret.kind == ABI_VOID || is_int_gpr_kind(plan->ret.kind));
    if (fast_ret && argc == 2) plan->fast_kind = FAST_INT0;
    else if (fast_ret && argc == 3 && is_int_gpr_kind(plan->args[2].kind)) plan->fast_kind = FAST_INT1;
    else if (fast_ret && argc == 4 && is_int_gpr_kind(plan->args[2].kind) && is_int_gpr_kind(plan->args[3].kind)) plan->fast_kind = FAST_INT2;
    else plan->fast_kind = FAST_GENERAL;
}

/* =========================================================================
 * 4. General System V AMD64 Native Invoker
 * ========================================================================= */

struct sysv_frame {
    uint64_t gpr[6];      /*   0 ..  47 */
    uint64_t xmm[8];      /*  48 .. 111 */
    uint64_t stack[32];   /* 112 .. 367 */
    uint64_t stack_bytes; /* 368 .. 375 */
};

struct sysv_ret {
    uint64_t rax;
    uint64_t rdx;
    uint64_t xmm0;
    uint64_t xmm1;
};

extern void invoke_sysv_x64(void *fn, const struct sysv_frame *f, struct sysv_ret *out);
__asm__(
    ".text\n"
    ".p2align 4\n"
    "invoke_sysv_x64:\n"
    "    pushq %rbp\n"
    "    movq %rsp, %rbp\n"
    "    pushq %rbx\n"
    "    pushq %r12\n"
    "    pushq %r13\n"
    "    pushq %r14\n"
    "    movq %rdi, %r14\n"      /* fn */
    "    movq %rsi, %r13\n"      /* frame */
    "    movq %rdx, %rbx\n"      /* out */
    "    movq 368(%r13), %rcx\n" /* stack_bytes */
    "    subq %rcx, %rsp\n"
    "    andq $-16, %rsp\n"
    "    testq %rcx, %rcx\n"
    "    jz .Linvoke_nostack\n"
    "    shrq $3, %rcx\n"
    "    leaq 112(%r13), %rsi\n"
    "    movq %rsp, %rdi\n"
    "    rep movsq\n"
    ".Linvoke_nostack:\n"
    "    movsd 48(%r13), %xmm0\n"
    "    movsd 56(%r13), %xmm1\n"
    "    movsd 64(%r13), %xmm2\n"
    "    movsd 72(%r13), %xmm3\n"
    "    movsd 80(%r13), %xmm4\n"
    "    movsd 88(%r13), %xmm5\n"
    "    movsd 96(%r13), %xmm6\n"
    "    movsd 104(%r13), %xmm7\n"
    "    movq 0(%r13), %rdi\n"
    "    movq 8(%r13), %rsi\n"
    "    movq 16(%r13), %rdx\n"
    "    movq 24(%r13), %rcx\n"
    "    movq 32(%r13), %r8\n"
    "    movq 40(%r13), %r9\n"
    "    callq *%r14\n"
    "    movq %rax, 0(%rbx)\n"
    "    movq %rdx, 8(%rbx)\n"
    "    movsd %xmm0, 16(%rbx)\n"
    "    movsd %xmm1, 24(%rbx)\n"
    "    leaq -32(%rbp), %rsp\n"
    "    popq %r14\n"
    "    popq %r13\n"
    "    popq %r12\n"
    "    popq %rbx\n"
    "    popq %rbp\n"
    "    retq\n"
);

/* =========================================================================
 * 5. Per-Machine Thunk Context & Hot-Path Dispatcher
 * ========================================================================= */

typedef int (*uc_reg_read_fn)(void *uc, int regid, void *value);
typedef int (*uc_reg_write_fn)(void *uc, int regid, const void *value);
typedef int (*uc_reg_read_batch_fn)(void *uc, int *regs, void **vals, int count);
typedef int (*uc_reg_write_batch_fn)(void *uc, int *regs, void *const *vals, int count);
typedef int (*uc_mem_read_fn)(void *uc, uint64_t address, void *bytes, size_t size);
typedef int (*uc_mem_write_fn)(void *uc, uint64_t address, const void *bytes, size_t size);

#define PLAN_CACHE_SIZE 1024
#define SEL_CACHE_SIZE  1024
#define CLS_MAP_MAX     512

struct sel_cache_entry {
    uint64_t guest_ptr;
    uint64_t darling_sel;
};

struct cls_map_entry {
    uint64_t guest_cls;
    uint64_t darling_cls;
    uint8_t needs_guest_init;
};

struct thunk_ctx {
    uc_reg_read_fn reg_read;
    uc_reg_write_fn reg_write;
    uc_reg_read_batch_fn reg_read_batch;
    uc_reg_write_batch_fn reg_write_batch;
    uc_mem_read_fn mem_read;
    uc_mem_write_fn mem_write;

    uint64_t thunk_base;
    int reg_x[9];  /* X0..X8 */
    int reg_q[8];  /* Q0..Q7 */
    int reg_sp;
    int reg_lr;
    int reg_x16;
    int reg_pc;

    uint64_t fallback_targets[16]; /* per-slot fallback ARM64/HostBridge addresses */
    uint64_t host_cfstring_isa;

    uint64_t slot_counts[16];
    uint64_t native_dispatches;
    uint64_t guest_imp_dispatches;
    uint64_t fallback_dispatches;

    uint32_t cls_map_count;
    struct cls_map_entry cls_map[CLS_MAP_MAX];
    struct sel_cache_entry sel_cache[SEL_CACHE_SIZE];
    struct method_plan plan_cache[PLAN_CACHE_SIZE];

    char cstr_ring[8][512];
    uint32_t cstr_ring_idx;
};

static inline bool in_shared_host_memory(uint64_t addr) {
    uintptr_t a = (uintptr_t)addr;
    uintptr_t ab = (uintptr_t)g_arena_base;
    uintptr_t lb = (uintptr_t)g_libobjc_base;
    return (ab && a >= ab && a < ab + g_arena_size) ||
           (lb && a >= lb && a < lb + g_libobjc_span);
}

static inline uint64_t map_guest_class(struct thunk_ctx *ctx, uint64_t ptr, bool *needs_init) {
    for (uint32_t i = 0; i < ctx->cls_map_count; i++) {
        if (ctx->cls_map[i].guest_cls == ptr) {
            if (needs_init && ctx->cls_map[i].needs_guest_init) *needs_init = true;
            return ctx->cls_map[i].darling_cls;
        }
        if (ctx->cls_map[i].darling_cls == ptr) {
            if (needs_init && ctx->cls_map[i].needs_guest_init) *needs_init = true;
            return ptr;
        }
    }
    return 0;
}

void macrun_ctx_add_class_map(struct thunk_ctx *ctx, uint64_t guest_cls, uint64_t darling_cls, int needs_guest_init) {
    for (uint32_t i = 0; i < ctx->cls_map_count; i++) {
        if (ctx->cls_map[i].guest_cls == guest_cls) {
            ctx->cls_map[i].darling_cls = darling_cls;
            ctx->cls_map[i].needs_guest_init = (uint8_t)needs_guest_init;
            return;
        }
    }
    if (ctx->cls_map_count < CLS_MAP_MAX) {
        uint32_t idx = ctx->cls_map_count++;
        ctx->cls_map[idx].guest_cls = guest_cls;
        ctx->cls_map[idx].darling_cls = darling_cls;
        ctx->cls_map[idx].needs_guest_init = (uint8_t)needs_guest_init;
    }
}

void macrun_ctx_mark_class_initialized(struct thunk_ctx *ctx, uint64_t cls_ptr) {
    for (uint32_t i = 0; i < ctx->cls_map_count; i++) {
        if (ctx->cls_map[i].guest_cls == cls_ptr || ctx->cls_map[i].darling_cls == cls_ptr) {
            ctx->cls_map[i].needs_guest_init = 0;
        }
    }
}

static uint64_t resolve_darling_sel(struct thunk_ctx *ctx, void *uc, uint64_t raw_sel) {
    if (!raw_sel) return 0;
    uint32_t slot = (uint32_t)((raw_sel >> 3) ^ (raw_sel >> 15)) & (SEL_CACHE_SIZE - 1);
    if (ctx->sel_cache[slot].guest_ptr == raw_sel && ctx->sel_cache[slot].darling_sel) {
        return ctx->sel_cache[slot].darling_sel;
    }
    char buf[512];
    if (in_shared_host_memory(raw_sel)) {
        /* May already be an interned Darling SEL; sel_registerName is idempotent and O(1) */
        uint64_t interned = (uint64_t)(uintptr_t)fn_sel_registerName((const char *)(uintptr_t)raw_sel);
        ctx->sel_cache[slot].guest_ptr = raw_sel;
        ctx->sel_cache[slot].darling_sel = interned;
        return interned;
    }
    /* Read guest C-string in chunks */
    size_t pos = 0;
    while (pos < sizeof(buf) - 1) {
        size_t chunk = 64;
        if (pos + chunk > sizeof(buf) - 1) chunk = sizeof(buf) - 1 - pos;
        if (ctx->mem_read(uc, raw_sel + pos, buf + pos, chunk) != 0) {
            if (ctx->mem_read(uc, raw_sel + pos, buf + pos, 1) != 0) break;
            chunk = 1;
        }
        bool nul = false;
        for (size_t i = 0; i < chunk; i++) {
            if (buf[pos + i] == '\0') { nul = true; break; }
        }
        if (nul) break;
        pos += chunk;
    }
    buf[sizeof(buf) - 1] = '\0';
    uint64_t interned = macrun_sel_register_name(buf);
    ctx->sel_cache[slot].guest_ptr = raw_sel;
    ctx->sel_cache[slot].darling_sel = interned;
    return interned;
}

static uint64_t translate_cstr_arg(struct thunk_ctx *ctx, void *uc, uint64_t ptr) {
    if (!ptr || in_shared_host_memory(ptr)) return ptr;
    char *dst = ctx->cstr_ring[ctx->cstr_ring_idx++ & 7];
    size_t pos = 0;
    while (pos < 511) {
        if (ctx->mem_read(uc, ptr + pos, dst + pos, 1) != 0 || dst[pos] == '\0') break;
        pos++;
    }
    dst[pos] = '\0';
    return (uint64_t)(uintptr_t)dst;
}

static inline uint64_t normalize_int_arg(uint8_t kind, uint64_t val, struct thunk_ctx *ctx, void *uc) {
    switch (kind) {
        case ABI_BOOL: return val & 0xffULL ? 1ULL : 0ULL;
        case ABI_I8:   return (uint64_t)(int64_t)(int8_t)(val & 0xffULL);
        case ABI_U8:   return val & 0xffULL;
        case ABI_I16:  return (uint64_t)(int64_t)(int16_t)(val & 0xffffULL);
        case ABI_U16:  return val & 0xffffULL;
        case ABI_I32:  return (uint64_t)(int64_t)(int32_t)(val & 0xffffffffULL);
        case ABI_U32:  return val & 0xffffffffULL;
        case ABI_CLASS:
        case ABI_ID: {
            uint64_t mapped = map_guest_class(ctx, val, NULL);
            return mapped ? mapped : val;
        }
        case ABI_SEL:  return resolve_darling_sel(ctx, uc, val);
        case ABI_CSTR: return translate_cstr_arg(ctx, uc, val);
        default:       return val;
    }
}

static inline uint64_t normalize_int_ret(uint8_t kind, uint64_t val) {
    switch (kind) {
        case ABI_BOOL: return val & 0xffULL ? 1ULL : 0ULL;
        case ABI_I8:   return (uint64_t)(int64_t)(int8_t)(val & 0xffULL);
        case ABI_U8:   return val & 0xffULL;
        case ABI_I16:  return (uint64_t)(int64_t)(int16_t)(val & 0xffffULL);
        case ABI_U16:  return val & 0xffffULL;
        case ABI_I32:  return (uint64_t)(int64_t)(int32_t)(val & 0xffffffffULL);
        case ABI_U32:  return val & 0xffffffffULL;
        default:       return val;
    }
}

static void write_nil_return_regs(struct thunk_ctx *ctx, void *uc, uint64_t lr, bool write_pc) {
    uint64_t zero128[2] = {0, 0};
    uint64_t z0 = 0;
    ctx->reg_write(uc, ctx->reg_x[0], &z0);
    ctx->reg_write(uc, ctx->reg_x[1], &z0);
    ctx->reg_write(uc, ctx->reg_q[0], zero128);
    ctx->reg_write(uc, ctx->reg_q[1], zero128);
    ctx->reg_write(uc, ctx->reg_q[2], zero128);
    ctx->reg_write(uc, ctx->reg_q[3], zero128);
    ctx->reg_write(uc, write_pc ? ctx->reg_pc : ctx->reg_x16, &lr);
}

static uint64_t dispatch_general_plan(
    struct thunk_ctx *ctx,
    void *uc,
    const struct method_plan *plan,
    void *recv,
    void *sel,
    uint64_t lr,
    bool stret_in_x0,
    bool write_pc
) {
    uint64_t xvals[9] = {0};
    uint64_t qvals[8][2] = {{0}};
    uint64_t sp = 0;
    for (int i = 0; i < 9; i++) ctx->reg_read(uc, ctx->reg_x[i], &xvals[i]);
    for (int i = 0; i < 8; i++) ctx->reg_read(uc, ctx->reg_q[i], qvals[i]);
    ctx->reg_read(uc, ctx->reg_sp, &sp);

    struct sysv_frame frame;
    memset(&frame, 0, sizeof(frame));
    uint8_t sret_buf[256];
    memset(sret_buf, 0, sizeof(sret_buf));

    bool sysv_uses_sret = (plan->ret.kind == ABI_STRUCT_LARGE) ||
                          (plan->ret.kind == ABI_HFA_F64 && plan->ret.count > 2);
    uint64_t guest_sret_addr = stret_in_x0 ? xvals[0] : xvals[8];

    int sysv_ngpr = 0, sysv_nxmm = 0;
    size_t sysv_stack_off = 0;

    if (sysv_uses_sret) {
        frame.gpr[sysv_ngpr++] = (uint64_t)(uintptr_t)sret_buf;
    }
    frame.gpr[sysv_ngpr++] = (uint64_t)(uintptr_t)recv;
    frame.gpr[sysv_ngpr++] = (uint64_t)(uintptr_t)sel;

    int arm_ngrn = stret_in_x0 ? 3 : 2;
    int arm_nsrn = 0;
    uint64_t arm_nsaa = sp;

    for (uint8_t i = 2; i < plan->argc; i++) {
        const struct abi_item *it = &plan->args[i];
        if (it->kind == ABI_VOID) continue;

        if (is_int_gpr_kind(it->kind)) {
            uint64_t v = 0;
            if (arm_ngrn < 8) {
                v = xvals[arm_ngrn++];
            } else {
                arm_nsaa = align_up_sz(arm_nsaa, it->align);
                ctx->mem_read(uc, arm_nsaa, &v, it->size);
                arm_nsaa += it->size;
            }
            v = normalize_int_arg(it->kind, v, ctx, uc);
            if (sysv_ngpr < 6) frame.gpr[sysv_ngpr++] = v;
            else {
                sysv_stack_off = align_up_sz(sysv_stack_off, 8);
                *(uint64_t *)((uint8_t *)frame.stack + sysv_stack_off) = v;
                sysv_stack_off += 8;
            }
        } else if (it->kind == ABI_F32 || it->kind == ABI_F64) {
            uint64_t raw_fp = 0;
            if (arm_nsrn < 8) {
                raw_fp = (it->kind == ABI_F32) ? (qvals[arm_nsrn][0] & 0xffffffffULL) : qvals[arm_nsrn][0];
                arm_nsrn++;
            } else {
                arm_nsaa = align_up_sz(arm_nsaa, it->align);
                ctx->mem_read(uc, arm_nsaa, &raw_fp, it->size);
                arm_nsaa += it->size;
            }
            if (sysv_nxmm < 8) frame.xmm[sysv_nxmm++] = raw_fp;
            else {
                sysv_stack_off = align_up_sz(sysv_stack_off, 8);
                *(uint64_t *)((uint8_t *)frame.stack + sysv_stack_off) = raw_fp;
                sysv_stack_off += 8;
            }
        } else if (it->kind == ABI_HFA_F64) {
            uint64_t elems[4] = {0};
            if (arm_nsrn + it->count <= 8) {
                for (uint8_t k = 0; k < it->count; k++) elems[k] = qvals[arm_nsrn++][0];
            } else {
                arm_nsrn = 8;
                arm_nsaa = align_up_sz(arm_nsaa, 8);
                ctx->mem_read(uc, arm_nsaa, elems, it->size);
                arm_nsaa += it->size;
            }
            if (it->count <= 2 && sysv_nxmm + it->count <= 8) {
                for (uint8_t k = 0; k < it->count; k++) frame.xmm[sysv_nxmm++] = elems[k];
            } else {
                sysv_stack_off = align_up_sz(sysv_stack_off, 8);
                memcpy((uint8_t *)frame.stack + sysv_stack_off, elems, it->size);
                sysv_stack_off += it->size;
            }
        } else if (it->kind == ABI_HFA_F32) {
            uint32_t elems[4] = {0};
            if (arm_nsrn + it->count <= 8) {
                for (uint8_t k = 0; k < it->count; k++) elems[k] = (uint32_t)(qvals[arm_nsrn++][0] & 0xffffffffULL);
            } else {
                arm_nsrn = 8;
                arm_nsaa = align_up_sz(arm_nsaa, 4);
                ctx->mem_read(uc, arm_nsaa, elems, it->size);
                arm_nsaa += it->size;
            }
            int xmm_needed = (it->count + 1) / 2;
            if (sysv_nxmm + xmm_needed <= 8) {
                uint64_t packed[2] = {0, 0};
                memcpy(packed, elems, it->size);
                for (int k = 0; k < xmm_needed; k++) frame.xmm[sysv_nxmm++] = packed[k];
            } else {
                sysv_stack_off = align_up_sz(sysv_stack_off, 8);
                memcpy((uint8_t *)frame.stack + sysv_stack_off, elems, it->size);
                sysv_stack_off += align_up_sz(it->size, 8);
            }
        } else if (it->kind == ABI_STRUCT_SMALL) {
            uint64_t words[2] = {0, 0};
            int nwords = (it->size + 7) / 8;
            if (it->align == 16 && (arm_ngrn & 1)) arm_ngrn++;
            if (arm_ngrn + nwords <= 8) {
                for (int w = 0; w < nwords; w++) words[w] = xvals[arm_ngrn++];
            } else {
                arm_ngrn = 8;
                arm_nsaa = align_up_sz(arm_nsaa, it->align < 8 ? 8 : it->align);
                ctx->mem_read(uc, arm_nsaa, words, it->size);
                arm_nsaa += align_up_sz(it->size, 8);
            }
            int need_gpr = 0, need_xmm = 0;
            for (int w = 0; w < nwords; w++) {
                if (it->count & (1u << w)) need_xmm++;
                else need_gpr++;
            }
            if (sysv_ngpr + need_gpr <= 6 && sysv_nxmm + need_xmm <= 8) {
                for (int w = 0; w < nwords; w++) {
                    if (it->count & (1u << w)) frame.xmm[sysv_nxmm++] = words[w];
                    else frame.gpr[sysv_ngpr++] = words[w];
                }
            } else {
                sysv_stack_off = align_up_sz(sysv_stack_off, 8);
                memcpy((uint8_t *)frame.stack + sysv_stack_off, words, (size_t)nwords * 8);
                sysv_stack_off += (size_t)nwords * 8;
            }
        } else if (it->kind == ABI_STRUCT_LARGE) {
            uint64_t ptr = 0;
            if (arm_ngrn < 8) ptr = xvals[arm_ngrn++];
            else {
                arm_nsaa = align_up_sz(arm_nsaa, 8);
                ctx->mem_read(uc, arm_nsaa, &ptr, 8);
                arm_nsaa += 8;
            }
            sysv_stack_off = align_up_sz(sysv_stack_off, it->align < 8 ? 8 : it->align);
            if (ptr && sysv_stack_off + it->size <= sizeof(frame.stack)) {
                ctx->mem_read(uc, ptr, (uint8_t *)frame.stack + sysv_stack_off, it->size);
            }
            sysv_stack_off += align_up_sz(it->size, 8);
        }
    }

    frame.stack_bytes = align_up_sz(sysv_stack_off, 16);
    struct sysv_ret sret = {0};
    invoke_sysv_x64(plan->imp, &frame, &sret);

    int next_reg = write_pc ? ctx->reg_pc : ctx->reg_x16;
    switch (plan->ret.kind) {
        case ABI_VOID:
            ctx->reg_write(uc, next_reg, &lr);
            break;
        case ABI_F32: {
            uint64_t q0[2] = { sret.xmm0 & 0xffffffffULL, 0 };
            ctx->reg_write(uc, ctx->reg_q[0], q0);
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        case ABI_F64: {
            uint64_t q0[2] = { sret.xmm0, 0 };
            ctx->reg_write(uc, ctx->reg_q[0], q0);
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        case ABI_HFA_F64: {
            uint64_t qout[4][2] = {{0}};
            if (plan->ret.count <= 2) {
                qout[0][0] = sret.xmm0;
                if (plan->ret.count == 2) qout[1][0] = sret.xmm1;
            } else {
                const uint64_t *d = (const uint64_t *)sret_buf;
                for (uint8_t k = 0; k < plan->ret.count; k++) qout[k][0] = d[k];
            }
            for (uint8_t k = 0; k < plan->ret.count; k++) ctx->reg_write(uc, ctx->reg_q[k], qout[k]);
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        case ABI_HFA_F32: {
            uint32_t raw_floats[4] = {0};
            uint64_t packed[2] = { sret.xmm0, sret.xmm1 };
            memcpy(raw_floats, packed, plan->ret.size);
            uint64_t qout[4][2] = {{0}};
            for (uint8_t k = 0; k < plan->ret.count; k++) {
                qout[k][0] = raw_floats[k];
                ctx->reg_write(uc, ctx->reg_q[k], qout[k]);
            }
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        case ABI_STRUCT_SMALL: {
            uint64_t out_words[2] = {0, 0};
            int nwords = (plan->ret.size + 7) / 8;
            int gi = 0, xi = 0;
            uint64_t gprs[2] = { sret.rax, sret.rdx };
            uint64_t xmms[2] = { sret.xmm0, sret.xmm1 };
            for (int w = 0; w < nwords; w++) {
                if (plan->ret.count & (1u << w)) out_words[w] = xmms[xi++];
                else out_words[w] = gprs[gi++];
            }
            ctx->reg_write(uc, ctx->reg_x[0], &out_words[0]);
            if (plan->ret.size > 8) ctx->reg_write(uc, ctx->reg_x[1], &out_words[1]);
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        case ABI_STRUCT_LARGE: {
            if (guest_sret_addr) {
                ctx->mem_write(uc, guest_sret_addr, sret_buf, plan->ret.size);
            }
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
        default: {
            uint64_t rv = normalize_int_ret(plan->ret.kind, sret.rax);
            ctx->reg_write(uc, ctx->reg_x[0], &rv);
            ctx->reg_write(uc, next_reg, &lr);
            break;
        }
    }
    return lr;
}

static bool is_valid_darling_or_mapped_obj(struct thunk_ctx *ctx, void *uc, uint64_t ptr, uint64_t *out_darling_obj, void **out_cls, bool *out_needs_init) {
    *out_needs_init = false;
    uint64_t mapped_cls = map_guest_class(ctx, ptr, out_needs_init);
    if (mapped_cls) {
        *out_darling_obj = mapped_cls;
        *out_cls = fn_object_getClass((void *)(uintptr_t)mapped_cls);
        return *out_cls != NULL;
    }
    if (in_shared_host_memory(ptr)) {
        *out_darling_obj = ptr;
        *out_cls = fn_object_getClass((void *)(uintptr_t)ptr);
        return *out_cls != NULL;
    }
    /* Check if guest object at ptr has an isa that maps to a Darling class (e.g. guest-allocated or constant string) */
    uint64_t raw_isa = 0;
    if (ptr >= 0x10000ULL && ctx->mem_read(uc, ptr, &raw_isa, 8) == 0 && raw_isa != 0) {
        if (ctx->host_cfstring_isa && raw_isa == ctx->host_cfstring_isa) {
            return false; /* Delegate HostBridge CFConstantString to HostBridge */
        }
        uint64_t isa_mapped = map_guest_class(ctx, raw_isa, out_needs_init);
        if (isa_mapped) {
            *out_darling_obj = ptr;
            *out_cls = (void *)(uintptr_t)isa_mapped;
            return true;
        }
        if (in_shared_host_memory(raw_isa)) {
            *out_darling_obj = ptr;
            *out_cls = (void *)(uintptr_t)raw_isa;
            return true;
        }
    }
    return false;
}

static uint64_t handle_thunk_slot(struct thunk_ctx *ctx, void *uc, uint32_t slot, bool write_pc) {
    ensure_darwin_gs();
    if (slot < 16) ctx->slot_counts[slot]++;
    int next_reg = write_pc ? ctx->reg_pc : ctx->reg_x16;

    /* Slots 3..7: ARC retain / release / autorelease / RV handoffs */
    if (slot >= 3 && slot <= 7) {
        uint64_t x0 = 0, lr = 0;
        ctx->reg_read(uc, ctx->reg_x[0], &x0);
        ctx->reg_read(uc, ctx->reg_lr, &lr);

        if (x0 == 0) {
            ctx->reg_write(uc, ctx->reg_x[0], &x0);
            ctx->reg_write(uc, next_reg, &lr);
            ctx->native_dispatches++;
            return lr;
        }

        uint64_t darling_obj = 0;
        void *cls = NULL;
        bool needs_init = false;
        if (!is_valid_darling_or_mapped_obj(ctx, uc, x0, &darling_obj, &cls, &needs_init) || !in_shared_host_memory(darling_obj)) {
            uint64_t fb = ctx->fallback_targets[slot];
            if (fb) {
                ctx->reg_write(uc, next_reg, &fb);
                ctx->fallback_dispatches++;
                return fb;
            }
            /* Immutable/static token outside arena: retain/autorelease/claim is identity, release returns 0 */
            uint64_t rv = (slot == 4) ? 0ULL : x0;
            ctx->reg_write(uc, ctx->reg_x[0], &rv);
            ctx->reg_write(uc, next_reg, &lr);
            ctx->native_dispatches++;
            return lr;
        }

        void *objp = (void *)(uintptr_t)darling_obj;
        uint64_t rv = darling_obj;
        switch (slot) {
            case 3: /* objc_retain */
                rv = (uint64_t)(uintptr_t)fn_objc_retain(objp);
                break;
            case 4: /* objc_release */
                fn_objc_release(objp);
                rv = 0;
                break;
            case 5: /* objc_autorelease */
                rv = (uint64_t)(uintptr_t)fn_objc_autorelease(objp);
                break;
            case 6: { /* objc_retainAutoreleaseReturnValue */
                uint32_t caller_insn = 0;
                if (lr && ctx->mem_read(uc, lr, &caller_insn, 4) == 0 && caller_insn == 0xaa1d03fdU) {
                    /* ARM64 `mov x29, x29` optimized return-value handoff marker at +0 */
                    g_darwin_tsd[44] = 0; /* ReturnAtPlus0 */
                    rv = darling_obj;
                } else {
                    rv = (uint64_t)(uintptr_t)fn_objc_retainAutorelease(objp);
                }
                break;
            }
            case 7: /* objc_unsafeClaimAutoreleaseReturnValue */
                rv = (uint64_t)(uintptr_t)fn_objc_unsafeClaimAutoreleasedRV(objp);
                break;
        }
        ctx->reg_write(uc, ctx->reg_x[0], &rv);
        ctx->reg_write(uc, next_reg, &lr);
        ctx->native_dispatches++;
        return lr;
    }

    /* Slots 0, 1, 2, 8: objc_msgSend, objc_msgSendSuper, objc_msgSend_stret, objc_msgSendSuper2 */
    uint64_t x0 = 0, x1 = 0, lr = 0;
    ctx->reg_read(uc, ctx->reg_x[0], &x0);
    ctx->reg_read(uc, ctx->reg_x[1], &x1);
    ctx->reg_read(uc, ctx->reg_lr, &lr);

    bool is_super = (slot == 1 || slot == 8);
    bool is_super2 = (slot == 8);
    bool is_stret = (slot == 2);
    bool stret_in_x0 = false;

    uint64_t raw_recv = x0;
    uint64_t raw_sel = x1;
    void *lookup_cls = NULL;
    uint64_t darling_recv = 0;
    bool needs_init = false;

    if (is_stret) {
        /* Detect whether caller passed stret buffer in X8 (AAPCS64 cast) or in X0 (explicit C prototype) */
        uint64_t x2 = 0, x8 = 0;
        ctx->reg_read(uc, ctx->reg_x[2], &x2);
        ctx->reg_read(uc, ctx->reg_x[8], &x8);
        void *probe_cls = NULL;
        uint64_t probe_obj = 0;
        bool probe_init = false;
        if (x0 == 0 && x8 != 0) {
            raw_recv = 0; raw_sel = x1; stret_in_x0 = false;
        } else if (x0 != 0 && is_valid_darling_or_mapped_obj(ctx, uc, x0, &probe_obj, &probe_cls, &probe_init)) {
            raw_recv = x0; raw_sel = x1; stret_in_x0 = false;
        } else {
            stret_in_x0 = true;
            raw_recv = x1;
            raw_sel = x2;
        }
    }

    if (is_super) {
        uint64_t sup_fields[2] = {0, 0};
        if (!x0 || ctx->mem_read(uc, x0, sup_fields, 16) != 0) {
            write_nil_return_regs(ctx, uc, lr, write_pc);
            ctx->native_dispatches++;
            return lr;
        }
        raw_recv = sup_fields[0];
        uint64_t sup_cls = sup_fields[1];
        uint64_t mapped_sup = map_guest_class(ctx, sup_cls, &needs_init);
        void *d_sup = (void *)(uintptr_t)(mapped_sup ? mapped_sup : sup_cls);
        if (is_super2 && d_sup && in_shared_host_memory((uint64_t)(uintptr_t)d_sup)) {
            lookup_cls = fn_class_getSuperclass(d_sup);
        } else {
            lookup_cls = d_sup;
        }
        uint64_t mapped_recv = map_guest_class(ctx, raw_recv, NULL);
        darling_recv = mapped_recv ? mapped_recv : raw_recv;
    } else {
        if (raw_recv == 0) {
            write_nil_return_regs(ctx, uc, lr, write_pc);
            ctx->native_dispatches++;
            return lr;
        }
        if (!is_valid_darling_or_mapped_obj(ctx, uc, raw_recv, &darling_recv, &lookup_cls, &needs_init)) {
            uint64_t fb = ctx->fallback_targets[slot];
            if (fb) {
                ctx->reg_write(uc, next_reg, &fb);
                ctx->fallback_dispatches++;
                return fb;
            }
            write_nil_return_regs(ctx, uc, lr, write_pc);
            return lr;
        }
    }

    if (raw_recv == 0 || !lookup_cls) {
        write_nil_return_regs(ctx, uc, lr, write_pc);
        ctx->native_dispatches++;
        return lr;
    }

    if (needs_init && ctx->fallback_targets[slot]) {
        uint64_t fb = ctx->fallback_targets[slot];
        ctx->reg_write(uc, next_reg, &fb);
        ctx->fallback_dispatches++;
        return fb;
    }

    uint64_t darling_sel = resolve_darling_sel(ctx, uc, raw_sel);
    void *sel_ptr = (void *)(uintptr_t)darling_sel;

    /* Native selector lookup in Darling's x86-64 libobjc.A.dylib! */
    void *imp = fn_class_getMethodImplementation(lookup_cls, sel_ptr);

    /* Check if the resolved IMP is a guest ARM64 method body */
    uint64_t guest_imp = 0;
    if (is_guest_imp_tag(imp, &guest_imp)) {
        /* Tail-jump directly to the guest ARM64 IMP with zero Unicorn exits! */
        ctx->reg_write(uc, ctx->reg_x[0], &darling_recv);
        ctx->reg_write(uc, ctx->reg_x[1], &darling_sel);
        ctx->reg_write(uc, next_reg, &guest_imp);
        ctx->guest_imp_dispatches++;
        return guest_imp;
    }

    /* Native x86-64 IMP: look up or build cached ABI plan */
    uint32_t pslot = (uint32_t)((((uintptr_t)lookup_cls >> 4) ^ ((uintptr_t)sel_ptr >> 3) ^ ((uintptr_t)imp >> 4)) & (PLAN_CACHE_SIZE - 1));
    struct method_plan *plan = &ctx->plan_cache[pslot];
    if (plan->cls != lookup_cls || plan->sel != sel_ptr || plan->imp != imp) {
        void *m = fn_class_getInstanceMethod(lookup_cls, sel_ptr);
        const char *types = m ? fn_method_getTypeEncoding(m) : NULL;
        build_method_plan(plan, lookup_cls, sel_ptr, imp, types);
    }

    ctx->native_dispatches++;
    if (!is_stret && plan->fast_kind != FAST_GENERAL) {
        uint64_t rv = 0;
        if (plan->fast_kind == FAST_INT0) {
            rv = ((uint64_t (*)(void *, void *))imp)((void *)(uintptr_t)darling_recv, sel_ptr);
        } else if (plan->fast_kind == FAST_INT1) {
            uint64_t x2 = 0;
            ctx->reg_read(uc, ctx->reg_x[2], &x2);
            uint64_t a2 = normalize_int_arg(plan->args[2].kind, x2, ctx, uc);
            rv = ((uint64_t (*)(void *, void *, uint64_t))imp)((void *)(uintptr_t)darling_recv, sel_ptr, a2);
        } else {
            uint64_t x2 = 0, x3 = 0;
            ctx->reg_read(uc, ctx->reg_x[2], &x2);
            ctx->reg_read(uc, ctx->reg_x[3], &x3);
            uint64_t a2 = normalize_int_arg(plan->args[2].kind, x2, ctx, uc);
            uint64_t a3 = normalize_int_arg(plan->args[3].kind, x3, ctx, uc);
            rv = ((uint64_t (*)(void *, void *, uint64_t, uint64_t))imp)((void *)(uintptr_t)darling_recv, sel_ptr, a2, a3);
        }
        if (plan->ret.kind == ABI_VOID) {
            ctx->reg_write(uc, next_reg, &lr);
        } else {
            rv = normalize_int_ret(plan->ret.kind, rv);
            ctx->reg_write(uc, ctx->reg_x[0], &rv);
            ctx->reg_write(uc, next_reg, &lr);
        }
        return lr;
    }

    return dispatch_general_plan(ctx, uc, plan, (void *)(uintptr_t)darling_recv, sel_ptr, lr, stret_in_x0, write_pc);
}

/* Unicorn UC_HOOK_CODE callback (invoked inside TCG before executing `br x16`) */
void macrun_objc_thunk_hook(void *uc, uint64_t address, uint32_t size, void *user_data) {
    (void)size;
    struct thunk_ctx *ctx = (struct thunk_ctx *)user_data;
    uint32_t slot = (uint32_t)((address - ctx->thunk_base) >> 4);
    handle_thunk_slot(ctx, uc, slot, false);
}

/* Direct host-side call BEFORE entering Unicorn execution (`emu_start` wrapper) */
uint64_t macrun_objc_dispatch_before_unicorn(struct thunk_ctx *ctx, void *uc, uint64_t address) {
    uint32_t slot = (uint32_t)((address - ctx->thunk_base) >> 4);
    return handle_thunk_slot(ctx, uc, slot, true);
}
""".lstrip()


class _SelCacheEntry(ctypes.Structure):
    _fields_ = [("guest_ptr", ctypes.c_uint64), ("darling_sel", ctypes.c_uint64)]


class _ClsMapEntry(ctypes.Structure):
    _fields_ = [
        ("guest_cls", ctypes.c_uint64),
        ("darling_cls", ctypes.c_uint64),
        ("needs_guest_init", ctypes.c_uint8),
    ]


class _AbiItem(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_uint8),
        ("count", ctypes.c_uint8),
        ("align", ctypes.c_uint8),
        ("pad", ctypes.c_uint8),
        ("size", ctypes.c_uint16),
    ]


class _MethodPlan(ctypes.Structure):
    _fields_ = [
        ("cls", ctypes.c_void_p),
        ("sel", ctypes.c_void_p),
        ("imp", ctypes.c_void_p),
        ("fast_kind", ctypes.c_uint8),
        ("argc", ctypes.c_uint8),
        ("ret", _AbiItem),
        ("args", _AbiItem * 20),
    ]


class ThunkContextStruct(ctypes.Structure):
    _fields_ = [
        ("reg_read", ctypes.c_void_p),
        ("reg_write", ctypes.c_void_p),
        ("reg_read_batch", ctypes.c_void_p),
        ("reg_write_batch", ctypes.c_void_p),
        ("mem_read", ctypes.c_void_p),
        ("mem_write", ctypes.c_void_p),
        ("thunk_base", ctypes.c_uint64),
        ("reg_x", ctypes.c_int * 9),
        ("reg_q", ctypes.c_int * 8),
        ("reg_sp", ctypes.c_int),
        ("reg_lr", ctypes.c_int),
        ("reg_x16", ctypes.c_int),
        ("reg_pc", ctypes.c_int),
        ("fallback_targets", ctypes.c_uint64 * 16),
        ("host_cfstring_isa", ctypes.c_uint64),
        ("slot_counts", ctypes.c_uint64 * 16),
        ("native_dispatches", ctypes.c_uint64),
        ("guest_imp_dispatches", ctypes.c_uint64),
        ("fallback_dispatches", ctypes.c_uint64),
        ("cls_map_count", ctypes.c_uint32),
        ("cls_map", _ClsMapEntry * 512),
        ("sel_cache", _SelCacheEntry * 1024),
        ("plan_cache", _MethodPlan * 1024),
        ("cstr_ring", (ctypes.c_char * 512) * 8),
        ("cstr_ring_idx", ctypes.c_uint32),
    ]


def _compile_helper_library() -> ctypes.CDLL:
    digest = hashlib.sha256(_C_HELPER_SOURCE.encode("utf-8")).hexdigest()[:16]
    folder = Path(os.environ.get("LUMENWING_HELPER_DIR") or (Path.home() / ".cache" / "macrun"))
    so_path = folder / f"objc-thunks-{digest}.so"
    if not so_path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        src_path = folder / f"objc-thunks-{digest}.{os.getpid()}.c"
        tmp_so = folder / f"objc-thunks-{digest}.{os.getpid()}.so"
        src_path.write_text(_C_HELPER_SOURCE, encoding="utf-8")
        try:
            subprocess.run(
                ["gcc", "-O3", "-shared", "-fPIC", "-Wall", "-Wno-unused-function", str(src_path), "-ldl", "-lpthread", "-lstdc++", "-o", str(tmp_so)],
                check=True,
                capture_output=True,
                text=True,
            )
            os.replace(tmp_so, so_path)
        finally:
            src_path.unlink(missing_ok=True)
            tmp_so.unlink(missing_ok=True)

    lib = ctypes.CDLL(str(so_path))
    lib.macrun_load_darling_libobjc.argtypes = [ctypes.c_char_p]
    lib.macrun_load_darling_libobjc.restype = ctypes.c_int
    for getter in (
        "macrun_darling_libobjc_base",
        "macrun_darling_libobjc_span",
        "macrun_darling_arena_base",
        "macrun_darling_arena_size",
        "macrun_darling_nsobject",
        "macrun_darling_nsobject_meta",
        "macrun_darling_empty_cache",
        "macrun_darling_objc_msgsend",
        "macrun_autorelease_pool_push",
    ):
        getattr(lib, getter).argtypes = []
        getattr(lib, getter).restype = ctypes.c_uint64
    lib.macrun_autorelease_pool_pop.argtypes = [ctypes.c_uint64]
    lib.macrun_autorelease_pool_pop.restype = None
    lib.macrun_sel_register_name.argtypes = [ctypes.c_char_p]
    lib.macrun_sel_register_name.restype = ctypes.c_uint64
    lib.macrun_sel_get_name.argtypes = [ctypes.c_uint64]
    lib.macrun_sel_get_name.restype = ctypes.c_char_p
    lib.macrun_objc_get_class.argtypes = [ctypes.c_char_p]
    lib.macrun_objc_get_class.restype = ctypes.c_uint64
    lib.macrun_objc_object_get_class.argtypes = [ctypes.c_uint64]
    lib.macrun_objc_object_get_class.restype = ctypes.c_uint64
    lib.macrun_objc_allocate_class_pair.argtypes = [ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t]
    lib.macrun_objc_allocate_class_pair.restype = ctypes.c_uint64
    lib.macrun_objc_register_class_pair.argtypes = [ctypes.c_uint64]
    lib.macrun_objc_register_class_pair.restype = None
    lib.macrun_arena_alloc_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    lib.macrun_arena_alloc_bytes.restype = ctypes.c_uint64
    lib.macrun_add_method.argtypes = [ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.macrun_add_method.restype = ctypes.c_int
    lib.macrun_install_noop_initialize.argtypes = [ctypes.c_uint64]
    lib.macrun_install_noop_initialize.restype = None
    lib.macrun_ctx_add_class_map.argtypes = [ctypes.POINTER(ThunkContextStruct), ctypes.c_uint64, ctypes.c_uint64, ctypes.c_int]
    lib.macrun_ctx_add_class_map.restype = None
    lib.macrun_ctx_mark_class_initialized.argtypes = [ctypes.POINTER(ThunkContextStruct), ctypes.c_uint64]
    lib.macrun_ctx_mark_class_initialized.restype = None
    lib.macrun_objc_dispatch_before_unicorn.argtypes = [ctypes.POINTER(ThunkContextStruct), ctypes.c_void_p, ctypes.c_uint64]
    lib.macrun_objc_dispatch_before_unicorn.restype = ctypes.c_uint64
    return lib


class DarlingLibObjC:
    """Process-wide handle to Darling's loaded x86-64 `libobjc.A.dylib`."""

    _instance: DarlingLibObjC | None = None
    _name_seq: int = 0

    def __init__(self, dylib_path: str = DARLING_LIBOBJC_PATH):
        self.dylib_path = str(dylib_path)
        if not os.path.isfile(self.dylib_path):
            raise FileNotFoundError(f"Darling x86-64 libobjc not found at {self.dylib_path}")
        self.lib = _compile_helper_library()
        rc = self.lib.macrun_load_darling_libobjc(self.dylib_path.encode("utf-8"))
        if rc != 0:
            raise RuntimeError(f"Failed to load Darling x86-64 libobjc ({self.dylib_path}): error {rc}")
        self.libobjc_base = self.lib.macrun_darling_libobjc_base()
        self.libobjc_span = self.lib.macrun_darling_libobjc_span()
        self.arena_base = self.lib.macrun_darling_arena_base()
        self.arena_size = self.lib.macrun_darling_arena_size()
        self.nsobject_class = self.lib.macrun_darling_nsobject()
        self.nsobject_metaclass = self.lib.macrun_darling_nsobject_meta()
        self.empty_cache = self.lib.macrun_darling_empty_cache()
        self.objc_msgsend_addr = self.lib.macrun_darling_objc_msgsend()

    @classmethod
    def get(cls, dylib_path: str = DARLING_LIBOBJC_PATH) -> DarlingLibObjC:
        if cls._instance is None:
            cls._instance = cls(dylib_path)
        return cls._instance

    def sel_registerName(self, name: str | bytes) -> int:
        raw = name.encode("utf-8") if isinstance(name, str) else bytes(name)
        return int(self.lib.macrun_sel_register_name(raw))

    def sel_getName(self, sel: int) -> str:
        raw = self.lib.macrun_sel_get_name(sel)
        return raw.decode("utf-8", "replace") if raw else ""

    def get_class(self, name: str | bytes) -> int:
        raw = name.encode("utf-8") if isinstance(name, str) else bytes(name)
        return int(self.lib.macrun_objc_get_class(raw))

    def object_getClass(self, obj: int) -> int:
        return int(self.lib.macrun_objc_object_get_class(obj))

    def allocate_class_pair(self, superclass: int, name: str, extra_bytes: int = 0, *, allow_suffix: bool = False) -> int:
        raw_name = name.encode("utf-8")
        cls = int(self.lib.macrun_objc_allocate_class_pair(superclass, raw_name, extra_bytes))
        if cls == 0 and allow_suffix:
            DarlingLibObjC._name_seq += 1
            suffixed = f"{name}#{DarlingLibObjC._name_seq}".encode("utf-8")
            cls = int(self.lib.macrun_objc_allocate_class_pair(superclass, suffixed, extra_bytes))
        if cls == 0:
            raise ValueError(f"objc_allocateClassPair failed for class {name!r}")
        return cls

    def register_class_pair(self, cls: int) -> None:
        self.lib.macrun_objc_register_class_pair(cls)

    def add_method(
        self,
        cls: int,
        sel: int | str | bytes,
        imp_addr: int,
        types: str | bytes = "v@:",
        *,
        is_guest_imp: bool = False,
        replace: bool = False,
    ) -> bool:
        sel_id = self.sel_registerName(sel) if isinstance(sel, (str, bytes)) else int(sel)
        raw_types = types.encode("utf-8") if isinstance(types, str) else bytes(types)
        return bool(self.lib.macrun_add_method(cls, sel_id, imp_addr, raw_types, int(is_guest_imp), int(replace)))

    def alloc_bytes(self, data: bytes) -> int:
        return int(self.lib.macrun_arena_alloc_bytes(data, len(data)))

    def push_autorelease_pool(self) -> int:
        return int(self.lib.macrun_autorelease_pool_push())

    def pop_autorelease_pool(self, pool: int) -> None:
        self.lib.macrun_autorelease_pool_pop(pool)


class ObjCThunkManager:
    """Per-Unicorn-machine Objective-C thunk table, shared memory mapping, and Mach-O class mirror."""

    _by_machine: dict[int, tuple[weakref.ref, ObjCThunkManager]] = {}

    def __init__(self, machine, runtime: DarlingLibObjC | None = None, thunk_base: int = THUNK_PAGE_BASE):
        self.machine = machine
        self.runtime = runtime or DarlingLibObjC.get()
        self.thunk_base = thunk_base
        self.thunk_end = thunk_base + NUM_SLOTS * 16
        self.mirrored_images: set[str] = set()
        self.guest_to_darling_class: dict[int, int] = {}
        self.classes_with_guest_init: set[int] = set()

        self.ctx = ThunkContextStruct()
        self.ctx.reg_read = ctypes.cast(uc_binding.uclib.uc_reg_read, ctypes.c_void_p).value
        self.ctx.reg_write = ctypes.cast(uc_binding.uclib.uc_reg_write, ctypes.c_void_p).value
        self.ctx.reg_read_batch = ctypes.cast(uc_binding.uclib.uc_reg_read_batch, ctypes.c_void_p).value
        self.ctx.reg_write_batch = ctypes.cast(uc_binding.uclib.uc_reg_write_batch, ctypes.c_void_p).value
        self.ctx.mem_read = ctypes.cast(uc_binding.uclib.uc_mem_read, ctypes.c_void_p).value
        self.ctx.mem_write = ctypes.cast(uc_binding.uclib.uc_mem_write, ctypes.c_void_p).value
        self.ctx.thunk_base = thunk_base
        for i in range(9):
            self.ctx.reg_x[i] = getattr(regs, f"UC_ARM64_REG_X{i}")
        for i in range(8):
            self.ctx.reg_q[i] = getattr(regs, f"UC_ARM64_REG_Q{i}")
        self.ctx.reg_sp = regs.UC_ARM64_REG_SP
        self.ctx.reg_lr = regs.UC_ARM64_REG_LR
        self.ctx.reg_x16 = regs.UC_ARM64_REG_X16
        self.ctx.reg_pc = regs.UC_ARM64_REG_PC

        self._ensure_mappings()
        self._install_hooks()

    @classmethod
    def for_machine(cls, machine, *, create: bool = True) -> ObjCThunkManager | None:
        entry = cls._by_machine.get(id(machine))
        if entry is not None and entry[0]() is machine:
            return entry[1]
        if not create:
            return None
        mgr = cls(machine)
        cls._by_machine[id(machine)] = (weakref.ref(machine), mgr)
        return mgr

    def _region_mapped(self, start: int) -> bool:
        for begin, end, _ in self.machine.mem_regions():
            if begin <= start <= end:
                return True
        return False

    def _ensure_mappings(self) -> None:
        rt = self.runtime
        if not self._region_mapped(rt.libobjc_base):
            self.machine.mem_map_ptr(rt.libobjc_base, rt.libobjc_span, UC_PROT_READ, rt.libobjc_base)
        if not self._region_mapped(rt.arena_base):
            self.machine.mem_map_ptr(rt.arena_base, rt.arena_size, UC_PROT_READ | UC_PROT_WRITE, rt.arena_base)
        if not self._region_mapped(self.thunk_base):
            self.machine.mem_map(self.thunk_base, THUNK_PAGE_SIZE, UC_PROT_READ | UC_PROT_WRITE)
            payload = bytearray(THUNK_PAGE_SIZE)
            for slot in range(NUM_SLOTS):
                payload[slot * 16 : slot * 16 + 8] = BR_X16_RET
            self.machine.mem_write(self.thunk_base, bytes(payload))
            self.machine.mem_protect(self.thunk_base, THUNK_PAGE_SIZE, UC_PROT_READ | UC_PROT_EXEC)

    def _install_hooks(self) -> None:
        # 1. C-level UC_HOOK_CODE on [thunk_base, thunk_end - 1] for zero-exit in-guest calls.
        self._hook_handle = ctypes.c_size_t()
        status = uc_binding.uclib.uc_hook_add(
            self.machine._uch,
            ctypes.byref(self._hook_handle),
            ctypes.c_int(UC_HOOK_CODE),
            ctypes.cast(self.runtime.lib.macrun_objc_thunk_hook, ctypes.c_void_p),
            ctypes.cast(ctypes.pointer(self.ctx), ctypes.c_void_p),
            ctypes.c_uint64(self.thunk_base),
            ctypes.c_uint64(self.thunk_end - 1),
        )
        if status != 0:
            raise RuntimeError(f"Failed to install native ObjC UC_HOOK_CODE: Unicorn status {status}")

        # 2. Wrap machine.emu_start to catch thunk targets BEFORE entering Unicorn execution.
        if not getattr(self.machine, "_objc_thunk_emu_wrapped", False):
            orig_emu_start = self.machine.emu_start
            mgr_ref = weakref.ref(self)

            def wrapped_emu_start(begin, until, timeout=0, count=0):
                mgr = mgr_ref()
                if mgr is not None and _ENABLED and mgr.thunk_base <= begin < mgr.thunk_end:
                    next_pc = mgr.dispatch_before_unicorn(begin)
                    if next_pc == until:
                        return
                    begin = next_pc
                return orig_emu_start(begin, until, timeout=timeout, count=count)

            self.machine.emu_start = wrapped_emu_start
            self.machine._objc_thunk_emu_wrapped = True

    def thunk_address(self, symbol: str) -> int | None:
        slot = SYMBOL_TO_SLOT.get(symbol)
        if slot is None:
            return None
        return self.thunk_base + slot * 16

    def set_fallback(self, symbol: str, target_addr: int) -> None:
        slot = SYMBOL_TO_SLOT.get(symbol)
        if slot is not None and target_addr and not (self.thunk_base <= target_addr < self.thunk_end):
            self.ctx.fallback_targets[slot] = target_addr

    def attach_bridge(self, bridge) -> None:
        if bridge is None:
            return
        cf_isa = getattr(bridge, "constant_string_class", 0)
        if cf_isa:
            self.ctx.host_cfstring_isa = cf_isa
        objc_exports = getattr(bridge, "exports", {}).get("objc", {})
        if isinstance(objc_exports, dict):
            for sym, slot in SYMBOL_TO_SLOT.items():
                if sym.startswith("_") and sym in objc_exports:
                    self.set_fallback(sym, objc_exports[sym])
        nsobj_host = getattr(getattr(bridge, "objc", None), "names", {}).get("NSObject")
        if nsobj_host:
            self.map_class(nsobj_host, self.runtime.nsobject_class)
            meta = getattr(bridge.objc, "records", {}).get(nsobj_host, {}).get("meta")
            if meta:
                self.map_class(meta, self.runtime.nsobject_metaclass)

    def map_class(self, guest_cls: int, darling_cls: int, *, needs_guest_init: bool = False) -> None:
        self.guest_to_darling_class[guest_cls] = darling_cls
        self.runtime.lib.macrun_ctx_add_class_map(
            ctypes.byref(self.ctx), guest_cls, darling_cls, int(needs_guest_init)
        )

    def dispatch_before_unicorn(self, address: int) -> int:
        return int(
            self.runtime.lib.macrun_objc_dispatch_before_unicorn(
                ctypes.byref(self.ctx), self.machine._uch, address
            )
        )

    def stats(self) -> dict[str, Any]:
        by_symbol = {name: int(self.ctx.slot_counts[slot]) for slot, name in SLOT_NAMES.items()}
        return {
            "bySymbol": by_symbol,
            "totalThunkHits": sum(by_symbol.values()),
            "nativeDispatches": int(self.ctx.native_dispatches),
            "guestImpDispatches": int(self.ctx.guest_imp_dispatches),
            "fallbackDispatches": int(self.ctx.fallback_dispatches),
        }

    def reset_stats(self) -> None:
        for i in range(16):
            self.ctx.slot_counts[i] = 0
        self.ctx.native_dispatches = 0
        self.ctx.guest_imp_dispatches = 0
        self.ctx.fallback_dispatches = 0

    # ------------------------------------------------------------------
    # Guest Mach-O Objective-C metadata mirroring into Darling libobjc
    # ------------------------------------------------------------------
    def _guest_read(self, bridge, address: int, size: int) -> bytes:
        if bridge is not None and hasattr(bridge, "read"):
            return bytes(bridge.read(address, size))
        return bytes(self.machine.mem_read(address, size))

    def _guest_cstring(self, bridge, pointer: int, limit: int = 4096) -> str:
        if not pointer:
            return ""
        buf = bytearray()
        for off in range(0, limit, 64):
            try:
                chunk = self._guest_read(bridge, pointer + off, min(64, limit - off))
            except (UcError, ValueError):
                chunk = b""
                for b_off in range(min(64, limit - off)):
                    try:
                        chunk += self._guest_read(bridge, pointer + off + b_off, 1)
                    except (UcError, ValueError):
                        break
            end = chunk.find(b"\x00")
            if end >= 0:
                buf.extend(chunk[:end])
                return buf.decode("utf-8", "replace")
            buf.extend(chunk)
        return buf.decode("utf-8", "replace")

    def _decode_guest_methods(self, bridge, list_ptr: int) -> list[tuple[str, str, int]]:
        if not list_ptr or (list_ptr & 1):
            return []
        flags, count = struct.unpack("<II", self._guest_read(bridge, list_ptr, 8))
        if count == 0 or count > 4096:
            return []
        small = bool(flags & 0x80000000)
        direct = bool(flags & 0x40000000)
        stride = flags & 0xFFFC
        if stride != (12 if small else 24):
            return []
        methods: list[tuple[str, str, int]] = []
        for idx in range(count):
            entry = list_ptr + 8 + idx * stride
            if small:
                name_rel, types_rel, imp_rel = struct.unpack("<iii", self._guest_read(bridge, entry, 12))
                name_ptr = entry + name_rel
                if not direct:
                    name_ptr = struct.unpack("<Q", self._guest_read(bridge, name_ptr, 8))[0]
                types_ptr = (entry + 4 + types_rel) if types_rel else 0
                imp_addr = entry + 8 + imp_rel
            else:
                name_ptr, types_ptr, imp_addr = struct.unpack("<QQQ", self._guest_read(bridge, entry, 24))
            sel_name = self._guest_cstring(bridge, name_ptr)
            type_enc = self._guest_cstring(bridge, types_ptr) if types_ptr else "@@:"
            if sel_name and imp_addr:
                methods.append((sel_name, type_enc or "@@:", imp_addr))
        return methods

    def _mirror_guest_class(self, bridge, cls_ptr: int, depth: int = 0) -> int:
        if not cls_ptr or depth > 64:
            return 0
        if cls_ptr in self.guest_to_darling_class:
            return self.guest_to_darling_class[cls_ptr]
        if (
            self.runtime.libobjc_base <= cls_ptr < self.runtime.libobjc_base + self.runtime.libobjc_span
            or self.runtime.arena_base <= cls_ptr < self.runtime.arena_base + self.runtime.arena_size
        ):
            return cls_ptr

        meta, superclass, _, _, bits = struct.unpack("<5Q", self._guest_read(bridge, cls_ptr, 40))
        if bits & 3:  # Swift class with metadata initializer: leave to bridge/native runtime
            return 0
        ro = bits & 0x00007FFFFFFFFFF8
        if not ro:
            return 0
        flags, start, instance_size, _, _, name_ptr, inst_methods_ptr, _, _, _, _ = struct.unpack(
            "<IIII7Q", self._guest_read(bridge, ro, 72)
        )
        if flags & 0x40:  # RO_HAS_SWIFT_INITIALIZER
            return 0
        cls_name = self._guest_cstring(bridge, name_ptr)
        if not cls_name:
            return 0

        darling_super = 0
        if superclass:
            darling_super = self._mirror_guest_class(bridge, superclass, depth + 1)
            if superclass and not darling_super:
                return 0

        super_size = 8 if darling_super else 0
        extra_bytes = max(0, int(instance_size) - super_size)
        darling_cls = self.runtime.allocate_class_pair(darling_super, cls_name, extra_bytes, allow_suffix=True)
        darling_meta = self.runtime.object_getClass(darling_cls)

        inst_methods = self._decode_guest_methods(bridge, inst_methods_ptr)
        cls_methods: list[tuple[str, str, int]] = []
        if meta:
            _, _, _, _, meta_bits = struct.unpack("<5Q", self._guest_read(bridge, meta, 40))
            meta_ro = meta_bits & 0x00007FFFFFFFFFF8
            if meta_ro:
                _, _, _, _, _, _, cls_methods_ptr, _, _, _, _ = struct.unpack(
                    "<IIII7Q", self._guest_read(bridge, meta_ro, 72)
                )
                cls_methods = self._decode_guest_methods(bridge, cls_methods_ptr)

        has_custom_initialize = (darling_super in self.classes_with_guest_init) or any(
            m[0] == "initialize" for m in cls_methods
        )
        if has_custom_initialize:
            self.classes_with_guest_init.add(darling_cls)
        for sel_name, type_enc, imp_addr in inst_methods:
            self.runtime.add_method(darling_cls, sel_name, imp_addr, type_enc, is_guest_imp=True)
        for sel_name, type_enc, imp_addr in cls_methods:
            if sel_name in ("load", "initialize"):
                continue
            self.runtime.add_method(darling_meta, sel_name, imp_addr, type_enc, is_guest_imp=True)
        if not darling_super:
            self.runtime.lib.macrun_install_noop_initialize(darling_meta)

        self.runtime.register_class_pair(darling_cls)
        # Keep guest class non-delegated unless a HostBridge is present to run +initialize.
        needs_init = bool(has_custom_initialize and bridge is not None)
        self.map_class(cls_ptr, darling_cls, needs_guest_init=needs_init)
        if meta:
            self.map_class(meta, darling_meta, needs_guest_init=needs_init)
        return darling_cls

    def register_macho_image(self, image, bridge=None) -> None:
        # Cached system images in dyld_shared_cache use Apple's shared-cache ObjC tables.
        if hasattr(image, "cache") or not hasattr(image, "sections"):
            return
        key = str(getattr(image, "path", id(image)))
        if key in self.mirrored_images:
            return
        self.mirrored_images.add(key)
        self.attach_bridge(bridge)

        # 1. Intern __objc_selrefs into Darling's shared selector table.
        for sect_name, addr, size, _ in image.sections:
            if sect_name == "__objc_selrefs" and size and size % 8 == 0 and size <= 512 * 1024:
                raw = bytearray(self._guest_read(bridge, addr, size))
                changed = False
                for off in range(0, size, 8):
                    ptr = struct.unpack_from("<Q", raw, off)[0]
                    name = self._guest_cstring(bridge, ptr)
                    if name:
                        darling_sel = self.runtime.sel_registerName(name)
                        if darling_sel != ptr:
                            struct.pack_into("<Q", raw, off, darling_sel)
                            changed = True
                        if bridge is not None and hasattr(getattr(bridge, "objc", None), "selectors"):
                            bridge.objc.selectors[name] = darling_sel
                if changed:
                    self.machine.mem_write(addr, bytes(raw))

        # 2. Mirror guest __objc_classlist into Darling's x86-64 libobjc.
        for sect_name, addr, size, _ in image.sections:
            if sect_name == "__objc_classlist" and size and size % 8 == 0 and size <= 32768:
                raw = self._guest_read(bridge, addr, size)
                for (cls_ptr,) in struct.iter_unpack("<Q", raw):
                    self._mirror_guest_class(bridge, cls_ptr)

        # 3. Mirror guest __objc_catlist overrides into Darling's x86-64 libobjc.
        for sect_name, addr, size, _ in image.sections:
            if sect_name == "__objc_catlist" and size and size % 8 == 0 and size <= 32768:
                raw = self._guest_read(bridge, addr, size)
                for (cat_ptr,) in struct.iter_unpack("<Q", raw):
                    if not cat_ptr:
                        continue
                    _, cls_ptr, inst_m, cls_m = struct.unpack("<4Q", self._guest_read(bridge, cat_ptr, 32))
                    if not cls_ptr:
                        continue
                    darling_cls = self._mirror_guest_class(bridge, cls_ptr)
                    if not darling_cls:
                        continue
                    darling_meta = self.runtime.object_getClass(darling_cls)
                    for sel_name, type_enc, imp_addr in self._decode_guest_methods(bridge, inst_m):
                        self.runtime.add_method(darling_cls, sel_name, imp_addr, type_enc, is_guest_imp=True, replace=True)
                    for sel_name, type_enc, imp_addr in self._decode_guest_methods(bridge, cls_m):
                        if sel_name in ("load", "initialize"):
                            continue
                        self.runtime.add_method(darling_meta, sel_name, imp_addr, type_enc, is_guest_imp=True, replace=True)


# =========================================================================
# 6. Auto-Registration with arm64_dyld (leaves wsl/arm64_dyld.py untouched)
# =========================================================================

_ENABLED = True
_ACTIVE_LOADERS: list[weakref.ref] = []


def is_enabled() -> bool:
    return _ENABLED


def set_enabled(enabled: bool) -> None:
    global _ENABLED
    _ENABLED = bool(enabled)


def _find_machine_for_images(image, images, main):
    for ref in reversed(_ACTIVE_LOADERS):
        loader = ref()
        if loader is None:
            continue
        if loader.main is main or image in loader.images or (images and images[0] in loader.images):
            return loader.machine, loader.bridge
    return None, None


def register_dyld_hooks(dyld_module=None) -> bool:
    """Attach symbol-resolution and image-load hooks to `arm64_dyld` without editing its file."""
    if dyld_module is None:
        import arm64_dyld as dyld_module  # type: ignore[no-redef]

    if getattr(dyld_module, "_objc_thunks_registered", False):
        return True

    # Coordinate via public hook API if c2 exposes one on arm64_dyld; otherwise wrap symbol_address/Loader in-memory.
    public_hook = getattr(dyld_module, "register_symbol_hook", None) or getattr(dyld_module, "add_symbol_hook", None)
    if callable(public_hook):
        def _public_resolver(image, name, address, loader=None):
            if not _ENABLED:
                return address
            machine = getattr(loader, "machine", None)
            if machine is None:
                return address
            mgr = ObjCThunkManager.for_machine(machine, create=True)
            mgr.attach_bridge(getattr(loader, "bridge", None))
            thunk = mgr.thunk_address(name)
            if thunk is not None:
                if address:
                    mgr.set_fallback(name, address)
                return thunk
            return address

        public_hook(_public_resolver)
        dyld_module._objc_thunks_registered = True
        return True

    orig_loader_init = dyld_module.Loader.__init__
    orig_fix_new_images = dyld_module.Loader.fix_new_images
    orig_lookup = dyld_module.Loader.lookup
    orig_symbol_address = dyld_module.symbol_address

    def wrapped_loader_init(self, machine, main_path, root, already_mapped, bridge=None, shared_cache=None):
        orig_loader_init(self, machine, main_path, root, already_mapped, bridge=bridge, shared_cache=shared_cache)
        _ACTIVE_LOADERS[:] = [r for r in _ACTIVE_LOADERS if r() is not None]
        _ACTIVE_LOADERS.append(weakref.ref(self))
        if _ENABLED:
            mgr = ObjCThunkManager.for_machine(machine, create=True)
            mgr.attach_bridge(bridge)

    def wrapped_symbol_address(image, ordinal, name, flags, images, main):
        if not _ENABLED:
            return orig_symbol_address(image, ordinal, name, flags, images, main)

        machine, bridge = _find_machine_for_images(image, images, main)
        if machine is not None:
            mgr = ObjCThunkManager.for_machine(machine, create=True)
            mgr.attach_bridge(bridge)
            thunk = mgr.thunk_address(name)
            if thunk is not None:
                try:
                    orig_addr = orig_symbol_address(image, ordinal, name, flags | 1, images, main)
                except Exception:
                    orig_addr = 0
                if orig_addr:
                    mgr.set_fallback(name, orig_addr)
                return thunk
            if name in ("_OBJC_CLASS_$_NSObject", "_OBJC_METACLASS_$_NSObject", "__objc_empty_cache") and bridge is None:
                rt = mgr.runtime
                if name == "_OBJC_CLASS_$_NSObject":
                    return rt.nsobject_class
                if name == "_OBJC_METACLASS_$_NSObject":
                    return rt.nsobject_metaclass
                return rt.empty_cache
            if name in ("_OBJC_CLASS_$_NSObject", "_OBJC_METACLASS_$_NSObject", "__objc_empty_cache"):
                try:
                    return orig_symbol_address(image, ordinal, name, flags, images, main)
                except ValueError:
                    rt = mgr.runtime
                    if name == "_OBJC_CLASS_$_NSObject":
                        return rt.nsobject_class
                    if name == "_OBJC_METACLASS_$_NSObject":
                        return rt.nsobject_metaclass
                    return rt.empty_cache

        return orig_symbol_address(image, ordinal, name, flags, images, main)

    def wrapped_fix_new_images(self):
        pending = [i for i in self.images if hasattr(i, "sections") and i.path not in self.fixed]
        orig_fix_new_images(self)
        if _ENABLED:
            mgr = ObjCThunkManager.for_machine(self.machine, create=True)
            mgr.attach_bridge(self.bridge)
            for img in pending:
                mgr.register_macho_image(img, self.bridge)
            # Track guest +initialize completion on HostBridge ObjCRuntime if present.
            objc_rt = getattr(self.bridge, "objc", None)
            if objc_rt is not None and hasattr(objc_rt, "initialized") and not getattr(objc_rt, "_thunk_init_wrapped", False):
                orig_ensure = getattr(objc_rt, "ensure_initialized", None)
                if callable(orig_ensure):
                    def wrapped_ensure(cls_ptr, continuation, _orig=orig_ensure, _mgr=mgr, _rt=objc_rt):
                        def after():
                            if cls_ptr in _rt.initialized:
                                _mgr.runtime.lib.macrun_ctx_mark_class_initialized(ctypes.byref(_mgr.ctx), cls_ptr)
                            return continuation()
                        return _orig(cls_ptr, after)
                    objc_rt.ensure_initialized = wrapped_ensure
                    objc_rt._thunk_init_wrapped = True

    def wrapped_lookup(self, handle, name, caller=0):
        addr = orig_lookup(self, handle, name, caller)
        if not _ENABLED:
            return addr
        mgr = ObjCThunkManager.for_machine(self.machine, create=True)
        mgr.attach_bridge(self.bridge)
        thunk = mgr.thunk_address(name)
        if thunk is not None:
            if addr:
                mgr.set_fallback(name, addr)
            self.last_error = None
            return thunk
        return addr

    dyld_module.Loader.__init__ = wrapped_loader_init
    dyld_module.Loader.fix_new_images = wrapped_fix_new_images
    dyld_module.Loader.lookup = wrapped_lookup
    dyld_module.symbol_address = wrapped_symbol_address
    dyld_module._objc_thunks_registered = True
    return True


try:
    import arm64_dyld as _arm64_dyld_mod
    register_dyld_hooks(_arm64_dyld_mod)
except ImportError:
    pass
