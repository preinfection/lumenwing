#ifndef LUMENWING_LIBSYSTEM_STUB_H
#define LUMENWING_LIBSYSTEM_STUB_H

#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Export visibility macro */
#define SL_EXPORT __attribute__((visibility("default")))

/* =========================================================================
 * Dual-Target Runtime Primitives (Hosted Linux/Darwin vs Standalone Mach-O)
 * ========================================================================= */
#if defined(SL_STANDALONE_MACHO)

void *sl_malloc(size_t size);
void *sl_calloc(size_t count, size_t size);
void *sl_realloc(void *ptr, size_t new_size);
void  sl_free(void *ptr);
char *sl_strdup(const char *s);
uint64_t sl_monotonic_ns(void);
uint32_t sl_tid32(void);
int32_t  sl_pid(void);

/* Standard memory/string functions implemented in libsystem_os.c */
void  *memcpy(void *dst, const void *src, size_t n);
void  *memmove(void *dst, const void *src, size_t n);
void  *memset(void *dst, int c, size_t n);
int    memcmp(const void *a, const void *b, size_t n);
void  *memchr(const void *s, int c, size_t n);
size_t strlen(const char *s);
size_t strnlen(const char *s, size_t maxlen);
int    strcmp(const char *a, const char *b);
int    strncmp(const char *a, const char *b, size_t n);
char  *strcpy(char *dst, const char *src);
char  *strncpy(char *dst, const char *src, size_t n);
char  *strchr(const char *s, int c);
char  *strstr(const char *haystack, const char *needle);
size_t strlcpy(char *dst, const char *src, size_t siz);
size_t strlcat(char *dst, const char *src, size_t siz);
void   bzero(void *s, size_t n);

#else /* Hosted Linux or Hosted Darwin */

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static inline void *sl_malloc(size_t size) { return malloc(size ? size : 1); }
static inline void *sl_calloc(size_t count, size_t size) { return calloc(count ? count : 1, size ? size : 1); }
static inline void *sl_realloc(void *ptr, size_t new_size) { return realloc(ptr, new_size ? new_size : 1); }
static inline void  sl_free(void *ptr) { free(ptr); }
static inline char *sl_strdup(const char *s) {
    if (!s) return NULL;
    size_t len = strlen(s) + 1;
    char *copy = (char *)malloc(len);
    if (copy) memcpy(copy, s, len);
    return copy;
}
static inline uint64_t sl_monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}
uint32_t sl_tid32(void);
static inline int32_t sl_pid(void) { return (int32_t)getpid(); }

#endif /* SL_STANDALONE_MACHO */

/* Lightweight spinlock portable across x86-64 and ARM64 */
typedef volatile uint32_t sl_spinlock_t;

static inline void sl_spin_lock(sl_spinlock_t *lk) {
    while (__atomic_exchange_n(lk, 1u, __ATOMIC_ACQUIRE) != 0u) {
#if defined(__x86_64__)
        __asm__ volatile("pause" ::: "memory");
#elif defined(__aarch64__)
        __asm__ volatile("yield" ::: "memory");
#endif
    }
}

static inline void sl_spin_unlock(sl_spinlock_t *lk) {
    __atomic_store_n(lk, 0u, __ATOMIC_RELEASE);
}

/* =========================================================================
 * Apple Blocks ABI Layout (for macho_for_each_slice & dyld_*_for_each_*)
 * ========================================================================= */
struct sl_darwin_block {
    void *isa;
    int32_t flags;
    int32_t reserved;
    void *invoke;
    void *descriptor;
};

#define SL_BLOCK_INVOKE(blk, fn_type, ...) \
    do { \
        if ((blk) != NULL) { \
            const struct sl_darwin_block *_b = (const struct sl_darwin_block *)(const void *)(blk); \
            if (_b->invoke != NULL) { \
                ((fn_type)(_b->invoke))((void *)(uintptr_t)(blk), __VA_ARGS__); \
            } \
        } \
    } while (0)

/* =========================================================================
 * Common Darwin / Mach / SIMD Types
 * ========================================================================= */
typedef int32_t  sl_kern_return_t;
typedef uint32_t sl_mach_port_t;
typedef int32_t  sl_cpu_type_t;
typedef int32_t  sl_cpu_subtype_t;
typedef uint64_t sl_mach_vm_address_t;
typedef uint64_t sl_mach_vm_size_t;
typedef uint8_t  sl_uuid_t[16];

#define SL_KERN_SUCCESS           0
#define SL_KERN_INVALID_ADDRESS   1
#define SL_KERN_PROTECTION_FAILURE 2
#define SL_KERN_NO_SPACE          3
#define SL_KERN_INVALID_ARGUMENT  4
#define SL_KERN_FAILURE           5
#define SL_KERN_NOT_SUPPORTED     46

/* Apple SIMD vector/matrix ABI types (matches <simd/matrix_types.h> on x86-64 & ARM64) */
#if defined(__clang__)
typedef float  sl_simd_float3  __attribute__((__ext_vector_type__(3)));
typedef float  sl_simd_float4  __attribute__((__ext_vector_type__(4)));
typedef double sl_simd_double2 __attribute__((__ext_vector_type__(2)));
typedef double sl_simd_double3 __attribute__((__ext_vector_type__(3)));
typedef double sl_simd_double4 __attribute__((__ext_vector_type__(4)));
#else
typedef float  sl_simd_float3  __attribute__((__vector_size__(16)));
typedef float  sl_simd_float4  __attribute__((__vector_size__(16)));
typedef double sl_simd_double2 __attribute__((__vector_size__(16)));
typedef double sl_simd_double3 __attribute__((__vector_size__(32)));
typedef double sl_simd_double4 __attribute__((__vector_size__(32)));
#endif

typedef struct { sl_simd_float3  columns[3]; } sl_simd_float3x3;
typedef struct { sl_simd_float4  columns[4]; } sl_simd_float4x4;
typedef struct { sl_simd_double2 columns[2]; } sl_simd_double2x2;
typedef struct { sl_simd_double3 columns[3]; } sl_simd_double3x3;
typedef struct { sl_simd_double4 columns[4]; } sl_simd_double4x4;

/* Darwin os_unfair_lock types */
typedef struct sl_os_unfair_lock_s {
    uint32_t _os_unfair_lock_opaque;
} sl_os_unfair_lock, *sl_os_unfair_lock_t;

typedef struct sl_os_unfair_recursive_lock_s {
    sl_os_unfair_lock ourl_lock;
    uint32_t ourl_count;
} sl_os_unfair_recursive_lock, *sl_os_unfair_recursive_lock_t;

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_LIBSYSTEM_STUB_H */
