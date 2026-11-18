/*
 * libsystem_os.c — Darwin os_unfair_lock, os_sync, os_log, featureflags,
 *                  eligibility, SIMD matrix math, backtrace_async, and
 *                  libsystem_platform memory/string/stack-probe symbols.
 *
 * Covers 30 of Xcode 27.2's 86 missing libSystem imports (including the
 * highest-refcount symbols: `___chkstk_darwin` [168 refs], `_memmove` [167],
 * `_memcpy` [166], `_bzero` [142], `_strlen` [65], `_memcmp` [49],
 * `_strcmp` [38], `___invert_f4`, `_matrix_identity_*`, `__os_feature_enabled_impl`,
 * `_os_log_*`, `_os_eligibility_get_domain_answer`, and `_backtrace_async`)
 * plus modern `os_unfair_lock` and `os_sync_wait_on_address` primitives.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <dirent.h>
#include <execinfo.h>
#include <stdio.h>
#if defined(__linux__)
#include <linux/futex.h>
#include <sys/syscall.h>
#endif
#endif

/* =========================================================================
 * 0. Standalone Freestanding Heap & Clock (used when SL_STANDALONE_MACHO=1)
 * ========================================================================= */
#if defined(SL_STANDALONE_MACHO)

#define SL_ARENA_BYTES (4u * 1024u * 1024u)
struct sl_chunk_hdr {
    size_t size;
    size_t in_use;
};

static uint8_t       g_standalone_arena[SL_ARENA_BYTES] __attribute__((aligned(16)));
static size_t        g_standalone_off = 0;
static sl_spinlock_t g_standalone_heap_lock = 0;
static uint64_t      g_standalone_clock_ns = 1000000000ULL;

void *sl_malloc(size_t size) {
    size_t aligned = (size == 0 ? 16u : ((size + 15u) & ~15u));
    sl_spin_lock(&g_standalone_heap_lock);
    /* First-fit reuse of freed chunks */
    size_t scan = 0;
    while (scan + sizeof(struct sl_chunk_hdr) <= g_standalone_off) {
        struct sl_chunk_hdr *hdr = (struct sl_chunk_hdr *)(void *)(g_standalone_arena + scan);
        if (hdr->size == 0) break;
        if (!hdr->in_use && hdr->size >= aligned) {
            hdr->in_use = 1;
            sl_spin_unlock(&g_standalone_heap_lock);
            return (void *)(hdr + 1);
        }
        scan += sizeof(struct sl_chunk_hdr) + hdr->size;
    }
    if (g_standalone_off + sizeof(struct sl_chunk_hdr) + aligned > SL_ARENA_BYTES) {
        sl_spin_unlock(&g_standalone_heap_lock);
        return NULL;
    }
    struct sl_chunk_hdr *hdr = (struct sl_chunk_hdr *)(void *)(g_standalone_arena + g_standalone_off);
    hdr->size = aligned;
    hdr->in_use = 1;
    g_standalone_off += sizeof(struct sl_chunk_hdr) + aligned;
    sl_spin_unlock(&g_standalone_heap_lock);
    return (void *)(hdr + 1);
}

void sl_free(void *ptr) {
    if (ptr == NULL) return;
    uintptr_t p = (uintptr_t)ptr;
    uintptr_t base = (uintptr_t)g_standalone_arena;
    if (p >= base + sizeof(struct sl_chunk_hdr) && p < base + SL_ARENA_BYTES) {
        sl_spin_lock(&g_standalone_heap_lock);
        struct sl_chunk_hdr *hdr = ((struct sl_chunk_hdr *)ptr) - 1;
        hdr->in_use = 0;
        sl_spin_unlock(&g_standalone_heap_lock);
    }
}

void *sl_calloc(size_t count, size_t size) {
    if (count != 0 && size > ((size_t)-1) / count) return NULL;
    size_t total = count * size;
    if (total == 0) total = 16;
    void *p = sl_malloc(total);
    if (p != NULL) memset(p, 0, total);
    return p;
}

void *sl_realloc(void *ptr, size_t new_size) {
    if (ptr == NULL) return sl_malloc(new_size);
    if (new_size == 0) {
        sl_free(ptr);
        return sl_malloc(16);
    }
    struct sl_chunk_hdr *hdr = ((struct sl_chunk_hdr *)ptr) - 1;
    if (hdr->size >= new_size) return ptr;
    void *np = sl_malloc(new_size);
    if (np != NULL) {
        memcpy(np, ptr, hdr->size);
        sl_free(ptr);
    }
    return np;
}

char *sl_strdup(const char *s) {
    if (s == NULL) return NULL;
    size_t len = strlen(s) + 1;
    char *d = (char *)sl_malloc(len);
    if (d != NULL) memcpy(d, s, len);
    return d;
}

uint64_t sl_monotonic_ns(void) {
    return __atomic_add_fetch(&g_standalone_clock_ns, 1000ULL, __ATOMIC_RELAXED);
}

#endif /* SL_STANDALONE_MACHO */

/* =========================================================================
 * 1. Compiler Stack Probe: `___chkstk_darwin` (168 Xcode binary refs!)
 *    Must preserve ALL argument & scratch registers except flags:
 *    - ARM64: requested byte size in X9; probes stack downward in 4 KiB steps.
 *    - x86-64: requested byte size in RAX; probes stack downward in 4 KiB steps.
 * ========================================================================= */
#if defined(__aarch64__)
#if defined(__APPLE__)
__asm__(
    ".text\n"
    ".globl ___chkstk_darwin\n"
    ".p2align 2\n"
    "___chkstk_darwin:\n"
    "    stp x10, x11, [sp, #-16]!\n"
    "    mov x10, sp\n"
    "    add x10, x10, #16\n"
    "    mov x11, x9\n"
    "1:\n"
    "    cmp x11, #4096\n"
    "    b.lo 2f\n"
    "    sub x10, x10, #4096\n"
    "    ldr xzr, [x10]\n"
    "    sub x11, x11, #4096\n"
    "    b 1b\n"
    "2:\n"
    "    ldp x10, x11, [sp], #16\n"
    "    ret\n"
);
#else
SL_EXPORT void __chkstk_darwin(void) {}
#endif
#elif defined(__x86_64__)
__asm__(
    ".text\n"
#if defined(__APPLE__)
    ".globl ___chkstk_darwin\n"
    ".p2align 4\n"
    "___chkstk_darwin:\n"
#else
    ".globl __chkstk_darwin\n"
    ".globl ___chkstk_darwin\n"
    ".type __chkstk_darwin, @function\n"
    ".type ___chkstk_darwin, @function\n"
    ".p2align 4\n"
    "__chkstk_darwin:\n"
    "___chkstk_darwin:\n"
#endif
    "    pushq %rcx\n"
    "    pushq %rax\n"
    "    cmpq $4096, %rax\n"
    "    leaq 24(%rsp), %rcx\n"
    "    jb 2f\n"
    "1:\n"
    "    subq $4096, %rcx\n"
    "    testb $0, (%rcx)\n"
    "    subq $4096, %rax\n"
    "    cmpq $4096, %rax\n"
    "    jae 1b\n"
    "2:\n"
    "    subq %rax, %rcx\n"
    "    testb $0, (%rcx)\n"
    "    popq %rax\n"
    "    popq %rcx\n"
    "    retq\n"
);
#else
SL_EXPORT void __chkstk_darwin(void) {}
#endif

/* =========================================================================
 * 2. Darwin `libsystem_platform` Memory & String Functions
 *    Covers 19 Xcode missing symbols (`_bzero`, `_memset_pattern4`,
 *    `_memset_pattern16`, `_strlcpy`, `_strlcat`, `_memcpy`, `_memmove`,
 *    `_memset`, `_memcmp`, `_memchr`, `_strlen`, `_strnlen`, `_strcmp`,
 *    `_strncmp`, `_strcpy`, `_strncpy`, `_strchr`, `_strstr`).
 * ========================================================================= */
SL_EXPORT void memset_pattern4(void *b, const void *pattern4, size_t len) {
    if (b == NULL || pattern4 == NULL || len == 0) return;
    uint8_t *dst = (uint8_t *)b;
    const uint8_t *pat = (const uint8_t *)pattern4;
    while (len >= 4) {
        dst[0] = pat[0];
        dst[1] = pat[1];
        dst[2] = pat[2];
        dst[3] = pat[3];
        dst += 4;
        len -= 4;
    }
    for (size_t i = 0; i < len; i++) {
        dst[i] = pat[i];
    }
}

SL_EXPORT void memset_pattern16(void *b, const void *pattern16, size_t len) {
    if (b == NULL || pattern16 == NULL || len == 0) return;
    uint8_t *dst = (uint8_t *)b;
    const uint8_t *pat = (const uint8_t *)pattern16;
    while (len >= 16) {
        for (size_t k = 0; k < 16; k++) {
            dst[k] = pat[k];
        }
        dst += 16;
        len -= 16;
    }
    for (size_t i = 0; i < len; i++) {
        dst[i] = pat[i];
    }
}

SL_EXPORT size_t darwin_strlcpy(char *dst, const char *src, size_t siz) {
    const char *s = src;
    size_t left = siz;
    if (left != 0) {
        while (--left != 0) {
            if ((*dst++ = *s++) == '\0') break;
        }
    }
    if (left == 0) {
        if (siz != 0) *dst = '\0';
        while (*s++) {}
    }
    return (size_t)(s - src - 1);
}

SL_EXPORT size_t darwin_strlcat(char *dst, const char *src, size_t siz) {
    char *d = dst;
    const char *s = src;
    size_t n = siz;
    while (n-- != 0 && *d != '\0') d++;
    size_t dlen = (size_t)(d - dst);
    n = siz - dlen;
    if (n == 0) {
        while (*s != '\0') s++;
        return dlen + (size_t)(s - src);
    }
    while (*s != '\0') {
        if (n != 1) {
            *d++ = *s;
            n--;
        }
        s++;
    }
    *d = '\0';
    return dlen + (size_t)(s - src);
}

#if defined(SL_STANDALONE_MACHO) || !defined(__GLIBC__) || (__GLIBC__ < 2) || (__GLIBC__ == 2 && __GLIBC_MINOR__ < 38)
SL_EXPORT size_t strlcpy(char *dst, const char *src, size_t siz) {
    return darwin_strlcpy(dst, src, siz);
}
SL_EXPORT size_t strlcat(char *dst, const char *src, size_t siz) {
    return darwin_strlcat(dst, src, siz);
}
#endif

#if defined(SL_STANDALONE_MACHO)
SL_EXPORT void *memcpy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; i++) {
        d[i] = s[i];
        __asm__ volatile("" ::: "memory");
    }
    return dst;
}

SL_EXPORT void *memmove(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    if (d == s || n == 0) return dst;
    if (d < s) {
        for (size_t i = 0; i < n; i++) {
            d[i] = s[i];
            __asm__ volatile("" ::: "memory");
        }
    } else {
        for (size_t i = n; i > 0; i--) {
            d[i - 1] = s[i - 1];
            __asm__ volatile("" ::: "memory");
        }
    }
    return dst;
}

SL_EXPORT void *memset(void *dst, int c, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    uint8_t v = (uint8_t)c;
    for (size_t i = 0; i < n; i++) {
        d[i] = v;
        __asm__ volatile("" ::: "memory");
    }
    return dst;
}

SL_EXPORT void bzero(void *s, size_t n) {
    (void)memset(s, 0, n);
}

SL_EXPORT int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *pa = (const uint8_t *)a;
    const uint8_t *pb = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) {
        if (pa[i] != pb[i]) return (int)pa[i] - (int)pb[i];
    }
    return 0;
}

SL_EXPORT void *memchr(const void *s, int c, size_t n) {
    const uint8_t *p = (const uint8_t *)s;
    uint8_t target = (uint8_t)c;
    for (size_t i = 0; i < n; i++) {
        if (p[i] == target) return (void *)(uintptr_t)(p + i);
    }
    return NULL;
}

SL_EXPORT size_t strlen(const char *s) {
    size_t n = 0;
    while (s[n] != '\0') n++;
    return n;
}

SL_EXPORT size_t strnlen(const char *s, size_t maxlen) {
    size_t n = 0;
    while (n < maxlen && s[n] != '\0') n++;
    return n;
}

SL_EXPORT int strcmp(const char *a, const char *b) {
    while (*a && (*a == *b)) { a++; b++; }
    return (int)(unsigned char)*a - (int)(unsigned char)*b;
}

SL_EXPORT int strncmp(const char *a, const char *b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned char ca = (unsigned char)a[i];
        unsigned char cb = (unsigned char)b[i];
        if (ca != cb) return (int)ca - (int)cb;
        if (ca == '\0') return 0;
    }
    return 0;
}

SL_EXPORT char *strcpy(char *dst, const char *src) {
    char *out = dst;
    while ((*dst++ = *src++) != '\0') {}
    return out;
}

SL_EXPORT char *strncpy(char *dst, const char *src, size_t n) {
    size_t i = 0;
    for (; i < n && src[i] != '\0'; i++) dst[i] = src[i];
    for (; i < n; i++) dst[i] = '\0';
    return dst;
}

SL_EXPORT char *strchr(const char *s, int c) {
    char ch = (char)c;
    for (;; s++) {
        if (*s == ch) return (char *)(uintptr_t)s;
        if (*s == '\0') return NULL;
    }
}

SL_EXPORT char *strstr(const char *haystack, const char *needle) {
    if (*needle == '\0') return (char *)(uintptr_t)haystack;
    size_t nlen = strlen(needle);
    for (; *haystack != '\0'; haystack++) {
        if (*haystack == *needle && strncmp(haystack, needle, nlen) == 0) {
            return (char *)(uintptr_t)haystack;
        }
    }
    return NULL;
}
#endif /* SL_STANDALONE_MACHO */

/* =========================================================================
 * 3. Apple SIMD Identity Matrices & 4x4 Matrix Inverse (`___invert_f4`)
 *    Matches <simd/matrix.h> and <simd/extern.h> ABI (HVA vector columns).
 * ========================================================================= */
SL_EXPORT const sl_simd_double2x2 matrix_identity_double2x2 = {{
    { 1.0, 0.0 },
    { 0.0, 1.0 },
}};

SL_EXPORT const sl_simd_double3x3 matrix_identity_double3x3 = {{
    { 1.0, 0.0, 0.0 },
    { 0.0, 1.0, 0.0 },
    { 0.0, 0.0, 1.0 },
}};

SL_EXPORT const sl_simd_double4x4 matrix_identity_double4x4 = {{
    { 1.0, 0.0, 0.0, 0.0 },
    { 0.0, 1.0, 0.0, 0.0 },
    { 0.0, 0.0, 1.0, 0.0 },
    { 0.0, 0.0, 0.0, 1.0 },
}};

SL_EXPORT const sl_simd_float3x3 matrix_identity_float3x3 = {{
    { 1.0f, 0.0f, 0.0f },
    { 0.0f, 1.0f, 0.0f },
    { 0.0f, 0.0f, 1.0f },
}};

SL_EXPORT sl_simd_float4x4 __invert_f4(sl_simd_float4x4 src) {
    /* Column-major flatten: m[col * 4 + row] */
    float m[16];
    for (int c = 0; c < 4; c++) {
        m[c * 4 + 0] = src.columns[c][0];
        m[c * 4 + 1] = src.columns[c][1];
        m[c * 4 + 2] = src.columns[c][2];
        m[c * 4 + 3] = src.columns[c][3];
    }

    float inv[16];
    inv[0] =   m[5]  * m[10] * m[15] - m[5]  * m[11] * m[14] - m[9]  * m[6]  * m[15]
             + m[9]  * m[7]  * m[14] + m[13] * m[6]  * m[11] - m[13] * m[7]  * m[10];
    inv[4] =  -m[4]  * m[10] * m[15] + m[4]  * m[11] * m[14] + m[8]  * m[6]  * m[15]
             - m[8]  * m[7]  * m[14] - m[12] * m[6]  * m[11] + m[12] * m[7]  * m[10];
    inv[8] =   m[4]  * m[9]  * m[15] - m[4]  * m[11] * m[13] - m[8]  * m[5]  * m[15]
             + m[8]  * m[7]  * m[13] + m[12] * m[5]  * m[11] - m[12] * m[7]  * m[9];
    inv[12] = -m[4]  * m[9]  * m[14] + m[4]  * m[10] * m[13] + m[8]  * m[5]  * m[14]
             - m[8]  * m[6]  * m[13] - m[12] * m[5]  * m[10] + m[12] * m[6]  * m[9];

    inv[1] =  -m[1]  * m[10] * m[15] + m[1]  * m[11] * m[14] + m[9]  * m[2]  * m[15]
             - m[9]  * m[3]  * m[14] - m[13] * m[2]  * m[11] + m[13] * m[3]  * m[10];
    inv[5] =   m[0]  * m[10] * m[15] - m[0]  * m[11] * m[14] - m[8]  * m[2]  * m[15]
             + m[8]  * m[3]  * m[14] + m[12] * m[2]  * m[11] - m[12] * m[3]  * m[10];
    inv[9] =  -m[0]  * m[9]  * m[15] + m[0]  * m[11] * m[13] + m[8]  * m[1]  * m[15]
             - m[8]  * m[3]  * m[13] - m[12] * m[1]  * m[11] + m[12] * m[3]  * m[9];
    inv[13] =  m[0]  * m[9]  * m[14] - m[0]  * m[10] * m[13] - m[8]  * m[1]  * m[14]
             + m[8]  * m[2]  * m[13] + m[12] * m[1]  * m[10] - m[12] * m[2]  * m[9];

    inv[2] =   m[1]  * m[6] * m[15] - m[1]  * m[7] * m[14] - m[5]  * m[2] * m[15]
             + m[5]  * m[3] * m[14] + m[13] * m[2] * m[7]  - m[13] * m[3] * m[6];
    inv[6] =  -m[0]  * m[6] * m[15] + m[0]  * m[7] * m[14] + m[4]  * m[2] * m[15]
             - m[4]  * m[3] * m[14] - m[12] * m[2] * m[7]  + m[12] * m[3] * m[6];
    inv[10] =  m[0]  * m[5] * m[15] - m[0]  * m[7] * m[13] - m[4]  * m[1] * m[15]
             + m[4]  * m[3] * m[13] + m[12] * m[1] * m[7]  - m[12] * m[3] * m[5];
    inv[14] = -m[0]  * m[5] * m[14] + m[0]  * m[6] * m[13] + m[4]  * m[1] * m[14]
             - m[4]  * m[2] * m[13] - m[12] * m[1] * m[6]  + m[12] * m[2] * m[5];

    inv[3] =  -m[1] * m[6] * m[11] + m[1] * m[7] * m[10] + m[5] * m[2] * m[11]
             - m[5] * m[3] * m[10] - m[9] * m[2] * m[7]  + m[9] * m[3] * m[6];
    inv[7] =   m[0] * m[6] * m[11] - m[0] * m[7] * m[10] - m[4] * m[2] * m[11]
             + m[4] * m[3] * m[10] + m[8] * m[2] * m[7]  - m[8] * m[3] * m[6];
    inv[11] = -m[0] * m[5] * m[11] + m[0] * m[7] * m[9]  + m[4] * m[1] * m[11]
             - m[4] * m[3] * m[9]  - m[8] * m[1] * m[7]  + m[8] * m[3] * m[5];
    inv[15] =  m[0] * m[5] * m[10] - m[0] * m[6] * m[9]  - m[4] * m[1] * m[10]
             + m[4] * m[2] * m[9]  + m[8] * m[1] * m[6]  - m[8] * m[2] * m[5];

    float det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
    sl_simd_float4x4 out;
    if (det > -1e-30f && det < 1e-30f) {
        for (int c = 0; c < 4; c++) {
            out.columns[c] = (sl_simd_float4){ 0.0f, 0.0f, 0.0f, 0.0f };
        }
        return out;
    }
    float inv_det = 1.0f / det;
    for (int c = 0; c < 4; c++) {
        out.columns[c] = (sl_simd_float4){
            inv[c * 4 + 0] * inv_det,
            inv[c * 4 + 1] * inv_det,
            inv[c * 4 + 2] * inv_det,
            inv[c * 4 + 3] * inv_det,
        };
    }
    return out;
}

/* =========================================================================
 * 4. FeatureFlags, Eligibility, os_log & backtrace_async
 * ========================================================================= */
#define SL_FEATURE_TABLE_CAP 128
struct sl_feature_override {
    char domain[64];
    char feature[64];
    bool enabled;
    bool in_use;
};

static sl_spinlock_t              g_ff_lock = 0;
static struct sl_feature_override g_ff_table[SL_FEATURE_TABLE_CAP];

SL_EXPORT void os_feature_set_override_for_testing(const char *domain, const char *feature, bool enabled) {
    if (domain == NULL || feature == NULL) return;
    sl_spin_lock(&g_ff_lock);
    int free_idx = -1;
    for (int i = 0; i < SL_FEATURE_TABLE_CAP; i++) {
        if (g_ff_table[i].in_use &&
            strcmp(g_ff_table[i].domain, domain) == 0 &&
            strcmp(g_ff_table[i].feature, feature) == 0) {
            g_ff_table[i].enabled = enabled;
            sl_spin_unlock(&g_ff_lock);
            return;
        }
        if (!g_ff_table[i].in_use && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        g_ff_table[free_idx].in_use = true;
        darwin_strlcpy(g_ff_table[free_idx].domain, domain, sizeof(g_ff_table[free_idx].domain));
        darwin_strlcpy(g_ff_table[free_idx].feature, feature, sizeof(g_ff_table[free_idx].feature));
        g_ff_table[free_idx].enabled = enabled;
    }
    sl_spin_unlock(&g_ff_lock);
}

SL_EXPORT bool _os_feature_enabled_impl(const char *domain, const char *feature) {
    if (domain == NULL || feature == NULL) return false;
    sl_spin_lock(&g_ff_lock);
    for (int i = 0; i < SL_FEATURE_TABLE_CAP; i++) {
        if (g_ff_table[i].in_use &&
            strcmp(g_ff_table[i].domain, domain) == 0 &&
            strcmp(g_ff_table[i].feature, feature) == 0) {
            bool v = g_ff_table[i].enabled;
            sl_spin_unlock(&g_ff_lock);
            return v;
        }
    }
    sl_spin_unlock(&g_ff_lock);
    return false;
}

SL_EXPORT bool _os_feature_enabled_simple_impl(const char *domain, const char *feature, bool default_value) {
    if (domain == NULL || feature == NULL) return default_value;
    sl_spin_lock(&g_ff_lock);
    for (int i = 0; i < SL_FEATURE_TABLE_CAP; i++) {
        if (g_ff_table[i].in_use &&
            strcmp(g_ff_table[i].domain, domain) == 0 &&
            strcmp(g_ff_table[i].feature, feature) == 0) {
            bool v = g_ff_table[i].enabled;
            sl_spin_unlock(&g_ff_lock);
            return v;
        }
    }
    sl_spin_unlock(&g_ff_lock);
    return default_value;
}

/* OS_ELIGIBILITY_ANSWER_ELIGIBLE = 4 on macOS 14.4+ / 15+ */
SL_EXPORT int os_eligibility_get_domain_answer(
    uint64_t domain,
    uint64_t *answer_out,
    uint64_t *source_out,
    void **status_out,
    void **context_out
) {
    (void)domain;
    if (answer_out != NULL) *answer_out = 4ULL; /* Eligible */
    if (source_out != NULL) *source_out = 1ULL; /* Computed */
    if (status_out != NULL) *status_out = NULL;
    if (context_out != NULL) *context_out = NULL;
    return 0;
}

/* os_log hook & message helpers */
static void * volatile g_os_log_hook_block = NULL;

SL_EXPORT void *os_log_set_hook(uint8_t type, void *hook_block) {
    (void)type;
    return __atomic_exchange_n(&g_os_log_hook_block, hook_block, __ATOMIC_ACQ_REL);
}

SL_EXPORT int os_log_compare_enablement(const void *lhs_log, const void *rhs_log) {
    if (lhs_log == rhs_log) return 0;
    if (lhs_log == NULL) return -1;
    if (rhs_log == NULL) return 1;
    uintptr_t a = (uintptr_t)lhs_log;
    uintptr_t b = (uintptr_t)rhs_log;
    return (a < b) ? -1 : (a > b ? 1 : 0);
}

struct sl_os_log_message_lite {
    const char *format_or_message;
    const char *subsystem;
    const char *category;
};

SL_EXPORT char *os_log_copy_message_string(const void *log_msg) {
    if (log_msg == NULL) {
        return sl_strdup("");
    }
    const struct sl_os_log_message_lite *m = (const struct sl_os_log_message_lite *)log_msg;
    if (m->format_or_message != NULL) {
        return sl_strdup(m->format_or_message);
    }
    return sl_strdup("");
}

SL_EXPORT size_t backtrace_async(void **array, size_t length, uint32_t *task_id) {
    if (task_id != NULL) {
        *task_id = 0u;
    }
    if (array == NULL || length == 0) {
        return 0u;
    }
#if !defined(SL_STANDALONE_MACHO) && defined(__linux__)
    int count = backtrace(array, (int)(length > 1024 ? 1024 : length));
    return (count > 0) ? (size_t)count : 0u;
#else
    array[0] = __builtin_return_address(0);
    return (array[0] != NULL) ? 1u : 0u;
#endif
}

/* =========================================================================
 * 5. `os_unfair_lock` & `os_sync_wait_on_address` Synchronization Suite
 * ========================================================================= */
static void sl_futex_wait32(volatile uint32_t *addr, uint32_t expected, uint64_t timeout_ns, bool has_timeout) {
#if defined(__linux__) && !defined(SL_STANDALONE_MACHO)
    struct timespec ts;
    struct timespec *tsp = NULL;
    if (has_timeout) {
        ts.tv_sec = (time_t)(timeout_ns / 1000000000ULL);
        ts.tv_nsec = (long)(timeout_ns % 1000000000ULL);
        tsp = &ts;
    }
    (void)syscall(SYS_futex, (uint32_t *)(uintptr_t)addr, FUTEX_WAIT_PRIVATE, expected, tsp, NULL, 0);
#else
    (void)addr;
    (void)expected;
    (void)timeout_ns;
    (void)has_timeout;
#if defined(__aarch64__)
    __asm__ volatile("yield" ::: "memory");
#endif
#endif
}

static int sl_futex_wake32(volatile uint32_t *addr, int count) {
#if defined(__linux__) && !defined(SL_STANDALONE_MACHO)
    long woken = syscall(SYS_futex, (uint32_t *)(uintptr_t)addr, FUTEX_WAKE_PRIVATE, count, NULL, NULL, 0);
    return (woken >= 0) ? (int)woken : 0;
#else
    (void)addr;
    (void)count;
    return 0;
#endif
}

SL_EXPORT bool os_unfair_lock_trylock(sl_os_unfair_lock_t lock) {
    if (lock == NULL) return false;
    uint32_t tid = sl_tid32();
    uint32_t expected = 0u;
    return __atomic_compare_exchange_n(
        &lock->_os_unfair_lock_opaque,
        &expected,
        tid,
        false,
        __ATOMIC_ACQUIRE,
        __ATOMIC_RELAXED
    );
}

SL_EXPORT void os_unfair_lock_lock_with_options(sl_os_unfair_lock_t lock, uint32_t options) {
    (void)options;
    if (lock == NULL) return;
    uint32_t tid = sl_tid32();
    for (;;) {
        uint32_t cur = 0u;
        if (__atomic_compare_exchange_n(
                &lock->_os_unfair_lock_opaque,
                &cur,
                tid,
                false,
                __ATOMIC_ACQUIRE,
                __ATOMIC_RELAXED)) {
            return;
        }
        sl_futex_wait32(&lock->_os_unfair_lock_opaque, cur, 1000000ULL, true);
    }
}

SL_EXPORT void os_unfair_lock_lock_with_flags(sl_os_unfair_lock_t lock, uint32_t flags) {
    os_unfair_lock_lock_with_options(lock, flags);
}

SL_EXPORT void os_unfair_lock_lock(sl_os_unfair_lock_t lock) {
    os_unfair_lock_lock_with_options(lock, 0u);
}

SL_EXPORT void os_unfair_lock_unlock(sl_os_unfair_lock_t lock) {
    if (lock == NULL) return;
    __atomic_store_n(&lock->_os_unfair_lock_opaque, 0u, __ATOMIC_RELEASE);
    (void)sl_futex_wake32(&lock->_os_unfair_lock_opaque, 1);
}

SL_EXPORT void os_unfair_lock_assert_owner(const sl_os_unfair_lock *lock) {
    if (lock == NULL) __builtin_trap();
    uint32_t owner = __atomic_load_n(&lock->_os_unfair_lock_opaque, __ATOMIC_RELAXED);
    if (owner != sl_tid32()) {
        __builtin_trap();
    }
}

SL_EXPORT void os_unfair_lock_assert_not_owner(const sl_os_unfair_lock *lock) {
    if (lock == NULL) return;
    uint32_t owner = __atomic_load_n(&lock->_os_unfair_lock_opaque, __ATOMIC_RELAXED);
    if (owner == sl_tid32()) {
        __builtin_trap();
    }
}

SL_EXPORT void os_unfair_recursive_lock_lock_with_options(sl_os_unfair_recursive_lock_t rlock, uint32_t options) {
    if (rlock == NULL) return;
    uint32_t tid = sl_tid32();
    if (__atomic_load_n(&rlock->ourl_lock._os_unfair_lock_opaque, __ATOMIC_RELAXED) == tid) {
        rlock->ourl_count++;
        return;
    }
    os_unfair_lock_lock_with_options(&rlock->ourl_lock, options);
    rlock->ourl_count = 0;
}

SL_EXPORT bool os_unfair_recursive_lock_trylock(sl_os_unfair_recursive_lock_t rlock) {
    if (rlock == NULL) return false;
    uint32_t tid = sl_tid32();
    if (__atomic_load_n(&rlock->ourl_lock._os_unfair_lock_opaque, __ATOMIC_RELAXED) == tid) {
        rlock->ourl_count++;
        return true;
    }
    if (os_unfair_lock_trylock(&rlock->ourl_lock)) {
        rlock->ourl_count = 0;
        return true;
    }
    return false;
}

SL_EXPORT void os_unfair_recursive_lock_unlock(sl_os_unfair_recursive_lock_t rlock) {
    if (rlock == NULL) return;
    if (rlock->ourl_count > 0) {
        rlock->ourl_count--;
        return;
    }
    os_unfair_lock_unlock(&rlock->ourl_lock);
}

SL_EXPORT int os_sync_wait_on_address(void *addr, uint64_t value, size_t size, uint32_t flags) {
    (void)flags;
    if (addr == NULL || (size != 4 && size != 8)) return -1;
    volatile uint32_t *word = (volatile uint32_t *)addr;
    uint32_t cur32 = (uint32_t)value;
    if (size == 8) {
        if (__atomic_load_n((uint64_t *)addr, __ATOMIC_ACQUIRE) != value) return 0;
    } else {
        if (__atomic_load_n(word, __ATOMIC_ACQUIRE) != cur32) return 0;
    }
    sl_futex_wait32(word, cur32, 0, false);
    return 0;
}

SL_EXPORT int os_sync_wait_on_address_with_timeout(
    void *addr,
    uint64_t value,
    size_t size,
    uint32_t flags,
    uint32_t clockid_flag,
    uint64_t timeout_ns
) {
    (void)flags;
    (void)clockid_flag;
    if (addr == NULL || (size != 4 && size != 8)) return -1;
    volatile uint32_t *word = (volatile uint32_t *)addr;
    uint32_t cur32 = (uint32_t)value;
    if (size == 8) {
        if (__atomic_load_n((uint64_t *)addr, __ATOMIC_ACQUIRE) != value) return 0;
    } else {
        if (__atomic_load_n(word, __ATOMIC_ACQUIRE) != cur32) return 0;
    }
    sl_futex_wait32(word, cur32, timeout_ns, true);
    return 0;
}

SL_EXPORT int os_sync_wait_on_address_with_deadline(
    void *addr,
    uint64_t value,
    size_t size,
    uint32_t flags,
    uint32_t clockid_flag,
    uint64_t deadline_ns
) {
    uint64_t now = sl_monotonic_ns();
    uint64_t delta = (deadline_ns > now) ? (deadline_ns - now) : 0ULL;
    return os_sync_wait_on_address_with_timeout(addr, value, size, flags, clockid_flag, delta);
}

SL_EXPORT int os_sync_wake_by_address_any(void *addr, size_t size, uint32_t flags) {
    (void)flags;
    if (addr == NULL || (size != 4 && size != 8)) return -1;
    return sl_futex_wake32((volatile uint32_t *)addr, 1);
}

SL_EXPORT int os_sync_wake_by_address_all(void *addr, size_t size, uint32_t flags) {
    (void)flags;
    if (addr == NULL || (size != 4 && size != 8)) return -1;
    return sl_futex_wake32((volatile uint32_t *)addr, 0x7fffffff);
}

/* =========================================================================
 * 6. Phase 6 Extensions: `memset_pattern8`, `malloc_type_*` Typed Allocator
 *    Suite, Double-Precision SIMD (`_simd_sin_d2`, `_simd_cos_d2`,
 *    `__invert_d3`, `__invert_d4`), `_os_crash_msg`, `_os_log_send_and_compose_impl`,
 *    `environ_lock_np`, `scandir_b`, and `libsystem_darwin` Boot-Arg / Variant SPIs.
 * ========================================================================= */
SL_EXPORT void memset_pattern8(void *b, const void *pattern8, size_t len) {
    if (b == NULL || pattern8 == NULL || len == 0) return;
    uint8_t *dst = (uint8_t *)b;
    const uint8_t *pat = (const uint8_t *)pattern8;
    while (len >= 8) {
        for (size_t k = 0; k < 8; k++) dst[k] = pat[k];
        dst += 8;
        len -= 8;
    }
    for (size_t i = 0; i < len; i++) dst[i] = pat[i];
}

/* Complete C23 / Apple `-ftyped-memory-operations` `malloc_type_*` family */
typedef unsigned long long sl_malloc_type_id_t;

static void *sl_aligned_alloc_impl(size_t alignment, size_t size) {
    if (alignment < sizeof(void *)) alignment = sizeof(void *);
    if ((alignment & (alignment - 1u)) != 0u) return NULL;
#if defined(SL_STANDALONE_MACHO)
    size_t pad = alignment + sizeof(void *);
    uint8_t *raw = (uint8_t *)sl_malloc(size + pad);
    if (raw == NULL) return NULL;
    uintptr_t aligned = ((uintptr_t)raw + sizeof(void *) + alignment - 1u) & ~(uintptr_t)(alignment - 1u);
    ((void **)aligned)[-1] = raw;
    return (void *)aligned;
#else
    void *out = NULL;
    if (posix_memalign(&out, alignment, size ? size : alignment) != 0) return NULL;
    return out;
#endif
}

SL_EXPORT void *malloc_type_malloc(size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    return sl_malloc(size);
}

SL_EXPORT void *malloc_type_calloc(size_t count, size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    return sl_calloc(count, size);
}

SL_EXPORT void malloc_type_free(void *ptr, sl_malloc_type_id_t type_id) {
    (void)type_id;
    sl_free(ptr);
}

SL_EXPORT void *malloc_type_realloc(void *ptr, size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    return sl_realloc(ptr, size);
}

SL_EXPORT void *malloc_type_valloc(size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    return sl_aligned_alloc_impl(4096u, size);
}

SL_EXPORT void *malloc_type_aligned_alloc(size_t alignment, size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    return sl_aligned_alloc_impl(alignment, size);
}

SL_EXPORT int malloc_type_posix_memalign(void **memptr, size_t alignment, size_t size, sl_malloc_type_id_t type_id) {
    (void)type_id;
    if (memptr == NULL || alignment < sizeof(void *) || (alignment & (alignment - 1u)) != 0u) {
        return 22; /* EINVAL */
    }
    void *p = sl_aligned_alloc_impl(alignment, size);
    if (p == NULL) return 12; /* ENOMEM */
    *memptr = p;
    return 0;
}

SL_EXPORT void *malloc_type_zone_malloc(void *zone, size_t size, sl_malloc_type_id_t type_id) {
    (void)zone;
    return malloc_type_malloc(size, type_id);
}

SL_EXPORT void *malloc_type_zone_calloc(void *zone, size_t count, size_t size, sl_malloc_type_id_t type_id) {
    (void)zone;
    return malloc_type_calloc(count, size, type_id);
}

SL_EXPORT void malloc_type_zone_free(void *zone, void *ptr, sl_malloc_type_id_t type_id) {
    (void)zone;
    malloc_type_free(ptr, type_id);
}

SL_EXPORT void *malloc_type_zone_realloc(void *zone, void *ptr, size_t size, sl_malloc_type_id_t type_id) {
    (void)zone;
    return malloc_type_realloc(ptr, size, type_id);
}

SL_EXPORT void *malloc_type_zone_valloc(void *zone, size_t size, sl_malloc_type_id_t type_id) {
    (void)zone;
    return malloc_type_valloc(size, type_id);
}

SL_EXPORT void *malloc_type_zone_memalign(void *zone, size_t alignment, size_t size, sl_malloc_type_id_t type_id) {
    (void)zone;
    return malloc_type_aligned_alloc(alignment, size, type_id);
}

/* =========================================================================
 * Double-Precision SIMD Vector Trig & 3x3 / 4x4 Matrix Inverse
 * Pure IEEE-754 freestanding Cody-Waite reduction + degree-15 Taylor kernels
 * ========================================================================= */
static double sl_sin_kernel(double r) {
    double r2 = r * r;
    /* Degree-15 Taylor polynomial on [-pi/4, pi/4]: error < 2e-17 */
    return r * (1.0 + r2 * (-1.0 / 6.0 + r2 * (1.0 / 120.0 + r2 * (-1.0 / 5040.0 +
           r2 * (1.0 / 362880.0 + r2 * (-1.0 / 39916800.0 +
           r2 * (1.0 / 6227020800.0 - r2 / 1307674368000.0)))))));
}

static double sl_cos_kernel(double r) {
    double r2 = r * r;
    /* Degree-14 Taylor polynomial on [-pi/4, pi/4]: error < 2e-17 */
    return 1.0 + r2 * (-0.5 + r2 * (1.0 / 24.0 + r2 * (-1.0 / 720.0 +
           r2 * (1.0 / 40320.0 + r2 * (-1.0 / 3628800.0 +
           r2 * (1.0 / 479001600.0 - r2 / 87178291200.0))))));
}

static void sl_sincos_scalar(double x, double *s_out, double *c_out) {
    const double inv_pio2 = 0.63661977236758134308;  /* 2 / pi */
    const double pio2_hi  = 1.57079632679489655800;
    const double pio2_lo  = 6.12323399573676603587e-17;

    double kf = x * inv_pio2;
    int64_t k = (kf >= 0.0) ? (int64_t)(kf + 0.5) : (int64_t)(kf - 0.5);
    double r = (x - (double)k * pio2_hi) - (double)k * pio2_lo;

    double sr = sl_sin_kernel(r);
    double cr = sl_cos_kernel(r);
    switch ((uint64_t)k & 3ULL) {
        case 0: *s_out =  sr; *c_out =  cr; break;
        case 1: *s_out =  cr; *c_out = -sr; break;
        case 2: *s_out = -sr; *c_out = -cr; break;
        default:*s_out = -cr; *c_out =  sr; break;
    }
}

SL_EXPORT sl_simd_double2 _simd_sin_d2(sl_simd_double2 x) {
    double s0, c0, s1, c1;
    sl_sincos_scalar(x[0], &s0, &c0);
    sl_sincos_scalar(x[1], &s1, &c1);
    sl_simd_double2 out = { s0, s1 };
    return out;
}

SL_EXPORT sl_simd_double2 _simd_cos_d2(sl_simd_double2 x) {
    double s0, c0, s1, c1;
    sl_sincos_scalar(x[0], &s0, &c0);
    sl_sincos_scalar(x[1], &s1, &c1);
    sl_simd_double2 out = { c0, c1 };
    return out;
}

SL_EXPORT sl_simd_double3x3 __invert_d3(sl_simd_double3x3 src) {
    /* Column-major 3x3: a_rc = src.columns[c][r] */
    double a00 = src.columns[0][0], a10 = src.columns[0][1], a20 = src.columns[0][2];
    double a01 = src.columns[1][0], a11 = src.columns[1][1], a21 = src.columns[1][2];
    double a02 = src.columns[2][0], a12 = src.columns[2][1], a22 = src.columns[2][2];

    double c00 =  (a11 * a22 - a12 * a21);
    double c01 = -(a10 * a22 - a12 * a20);
    double c02 =  (a10 * a21 - a11 * a20);

    double c10 = -(a01 * a22 - a02 * a21);
    double c11 =  (a00 * a22 - a02 * a20);
    double c12 = -(a00 * a21 - a01 * a20);

    double c20 =  (a01 * a12 - a02 * a11);
    double c21 = -(a00 * a12 - a02 * a10);
    double c22 =  (a00 * a11 - a01 * a10);

    double det = a00 * c00 + a01 * c01 + a02 * c02;
    sl_simd_double3x3 out;
    if (det > -1e-300 && det < 1e-300) {
        for (int c = 0; c < 3; c++) out.columns[c] = (sl_simd_double3){ 0.0, 0.0, 0.0 };
        return out;
    }
    double inv_det = 1.0 / det;
    /* Adjugate is transpose of cofactor matrix */
    out.columns[0] = (sl_simd_double3){ c00 * inv_det, c01 * inv_det, c02 * inv_det };
    out.columns[1] = (sl_simd_double3){ c10 * inv_det, c11 * inv_det, c12 * inv_det };
    out.columns[2] = (sl_simd_double3){ c20 * inv_det, c21 * inv_det, c22 * inv_det };
    return out;
}

SL_EXPORT sl_simd_double4x4 __invert_d4(sl_simd_double4x4 src) {
    double m[16];
    for (int c = 0; c < 4; c++) {
        m[c * 4 + 0] = src.columns[c][0];
        m[c * 4 + 1] = src.columns[c][1];
        m[c * 4 + 2] = src.columns[c][2];
        m[c * 4 + 3] = src.columns[c][3];
    }
    double inv[16];
    inv[0] =   m[5]  * m[10] * m[15] - m[5]  * m[11] * m[14] - m[9]  * m[6]  * m[15]
             + m[9]  * m[7]  * m[14] + m[13] * m[6]  * m[11] - m[13] * m[7]  * m[10];
    inv[4] =  -m[4]  * m[10] * m[15] + m[4]  * m[11] * m[14] + m[8]  * m[6]  * m[15]
             - m[8]  * m[7]  * m[14] - m[12] * m[6]  * m[11] + m[12] * m[7]  * m[10];
    inv[8] =   m[4]  * m[9]  * m[15] - m[4]  * m[11] * m[13] - m[8]  * m[5]  * m[15]
             + m[8]  * m[7]  * m[13] + m[12] * m[5]  * m[11] - m[12] * m[7]  * m[9];
    inv[12] = -m[4]  * m[9]  * m[14] + m[4]  * m[10] * m[13] + m[8]  * m[5]  * m[14]
             - m[8]  * m[6]  * m[13] - m[12] * m[5]  * m[10] + m[12] * m[6]  * m[9];

    inv[1] =  -m[1]  * m[10] * m[15] + m[1]  * m[11] * m[14] + m[9]  * m[2]  * m[15]
             - m[9]  * m[3]  * m[14] - m[13] * m[2]  * m[11] + m[13] * m[3]  * m[10];
    inv[5] =   m[0]  * m[10] * m[15] - m[0]  * m[11] * m[14] - m[8]  * m[2]  * m[15]
             + m[8]  * m[3]  * m[14] + m[12] * m[2]  * m[11] - m[12] * m[3]  * m[10];
    inv[9] =  -m[0]  * m[9]  * m[15] + m[0]  * m[11] * m[13] + m[8]  * m[1]  * m[15]
             - m[8]  * m[3]  * m[13] - m[12] * m[1]  * m[11] + m[12] * m[3]  * m[9];
    inv[13] =  m[0]  * m[9]  * m[14] - m[0]  * m[10] * m[13] - m[8]  * m[1]  * m[14]
             + m[8]  * m[2]  * m[13] + m[12] * m[1]  * m[10] - m[12] * m[2]  * m[9];

    inv[2] =   m[1]  * m[6] * m[15] - m[1]  * m[7] * m[14] - m[5]  * m[2] * m[15]
             + m[5]  * m[3] * m[14] + m[13] * m[2] * m[7]  - m[13] * m[3] * m[6];
    inv[6] =  -m[0]  * m[6] * m[15] + m[0]  * m[7] * m[14] + m[4]  * m[2] * m[15]
             - m[4]  * m[3] * m[14] - m[12] * m[2] * m[7]  + m[12] * m[3] * m[6];
    inv[10] =  m[0]  * m[5] * m[15] - m[0]  * m[7] * m[13] - m[4]  * m[1] * m[15]
             + m[4]  * m[3] * m[13] + m[12] * m[1] * m[7]  - m[12] * m[3] * m[5];
    inv[14] = -m[0]  * m[5] * m[14] + m[0]  * m[6] * m[13] + m[4]  * m[1] * m[14]
             - m[4]  * m[2] * m[13] - m[12] * m[1] * m[6]  + m[12] * m[2] * m[5];

    inv[3] =  -m[1] * m[6] * m[11] + m[1] * m[7] * m[10] + m[5] * m[2] * m[11]
             - m[5] * m[3] * m[10] - m[9] * m[2] * m[7]  + m[9] * m[3] * m[6];
    inv[7] =   m[0] * m[6] * m[11] - m[0] * m[7] * m[10] - m[4] * m[2] * m[11]
             + m[4] * m[3] * m[10] + m[8] * m[2] * m[7]  - m[8] * m[3] * m[6];
    inv[11] = -m[0] * m[5] * m[11] + m[0] * m[7] * m[9]  + m[4] * m[1] * m[11]
             - m[4] * m[3] * m[9]  - m[8] * m[1] * m[7]  + m[8] * m[3] * m[5];
    inv[15] =  m[0] * m[5] * m[10] - m[0] * m[6] * m[9]  - m[4] * m[1] * m[10]
             + m[4] * m[2] * m[9]  + m[8] * m[1] * m[6]  - m[8] * m[2] * m[5];

    double det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
    sl_simd_double4x4 out;
    if (det > -1e-300 && det < 1e-300) {
        for (int c = 0; c < 4; c++) out.columns[c] = (sl_simd_double4){ 0.0, 0.0, 0.0, 0.0 };
        return out;
    }
    double inv_det = 1.0 / det;
    for (int c = 0; c < 4; c++) {
        out.columns[c] = (sl_simd_double4){
            inv[c * 4 + 0] * inv_det,
            inv[c * 4 + 1] * inv_det,
            inv[c * 4 + 2] * inv_det,
            inv[c * 4 + 3] * inv_det,
        };
    }
    return out;
}

/* =========================================================================
 * CrashReporter `__os_crash_msg`, `__os_log_send_and_compose_impl`,
 * `environ_lock_np`, `scandir_b`, and `libsystem_darwin` Boot-Arg SPIs
 * ========================================================================= */
/* Darwin `crashreporter_annotations_t` layout (`__DATA,__crash_info`) */
struct sl_crashreporter_annotations {
    uint64_t version;
    const char *message;
    const char *signature_string;
    const char *backtrace;
    const char *message2;
    uint64_t thread;
    uint64_t dialog_mode;
    uint64_t abort_cause;
};

SL_EXPORT struct sl_crashreporter_annotations _os_crash_msg = {
    .version = 5ULL,
    .message = NULL,
    .signature_string = NULL,
    .backtrace = NULL,
    .message2 = NULL,
    .thread = 0ULL,
    .dialog_mode = 0ULL,
    .abort_cause = 0ULL,
};

SL_EXPORT void * _os_log_send_and_compose_impl(
    uint32_t flags,
    void *oslog,
    uint8_t type,
    const char * message,
    void *ret_buf,
    uint32_t ret_buf_size
) {
    (void)flags;
    (void)oslog;
    (void)type;
    if (ret_buf != NULL && ret_buf_size > 0) {
        darwin_strlcpy((char *)ret_buf, message ? message : "", ret_buf_size);
        return ret_buf;
    }
    return sl_strdup(message ? message : "");
}

/* Reentrant environment lock (`_environ_lock_np` / `_environ_unlock_np`) */
static sl_os_unfair_recursive_lock g_environ_rlock = {{0}, 0};

SL_EXPORT void environ_lock_np(void) {
    os_unfair_recursive_lock_lock_with_options(&g_environ_rlock, 0u);
}

SL_EXPORT void environ_unlock_np(void) {
    os_unfair_recursive_lock_unlock(&g_environ_rlock);
}

/* Block-based directory scan (`_scandir_b`) */
struct sl_dirent_synth {
    uint64_t d_ino;
    uint64_t d_seekoff;
    uint16_t d_reclen;
    uint16_t d_namlen;
    uint8_t  d_type;
    char     d_name[256];
};

typedef int (*sl_scandir_sel_fn)(void *blk, const void *ent);
typedef int (*sl_scandir_cmp_fn)(void *blk, const void **a, const void **b);

static void sl_insertion_sort_ptrs(void **arr, int n, void *compar_block) {
    if (compar_block == NULL || n <= 1) return;
    const struct sl_darwin_block *b = (const struct sl_darwin_block *)compar_block;
    if (b->invoke == NULL) return;
    sl_scandir_cmp_fn cmp = (sl_scandir_cmp_fn)b->invoke;
    for (int i = 1; i < n; i++) {
        void *key = arr[i];
        int j = i - 1;
        while (j >= 0 && cmp(compar_block, (const void **)&arr[j], (const void **)&key) > 0) {
            arr[j + 1] = arr[j];
            j--;
        }
        arr[j + 1] = key;
    }
}

SL_EXPORT int scandir_b(
    const char *dirname,
    void ***namelist_out,
    void *select_block,
    void *compar_block
) {
    if (dirname == NULL || namelist_out == NULL) return -1;
    const struct sl_darwin_block *sb = (const struct sl_darwin_block *)select_block;
    sl_scandir_sel_fn sel_fn = (sb != NULL && sb->invoke != NULL) ? (sl_scandir_sel_fn)sb->invoke : NULL;

#if defined(SL_STANDALONE_MACHO)
    const char *synth_names[3] = { ".", "..", "Info.plist" };
    void **list = (void **)sl_calloc(3, sizeof(void *));
    if (list == NULL) return -1;
    int count = 0;
    for (int i = 0; i < 3; i++) {
        struct sl_dirent_synth *de = (struct sl_dirent_synth *)sl_calloc(1, sizeof(*de));
        if (de == NULL) break;
        de->d_ino = (uint64_t)(i + 1);
        de->d_reclen = (uint16_t)sizeof(*de);
        de->d_namlen = (uint16_t)strlen(synth_names[i]);
        de->d_type = (i < 2) ? 4u : 8u;
        darwin_strlcpy(de->d_name, synth_names[i], sizeof(de->d_name));
        if (sel_fn != NULL && sel_fn(select_block, de) == 0) {
            sl_free(de);
            continue;
        }
        list[count++] = de;
    }
    sl_insertion_sort_ptrs(list, count, compar_block);
    *namelist_out = list;
    return count;
#else
    DIR *dirp = opendir(dirname);
    if (dirp == NULL) return -1;
    int cap = 16, count = 0;
    void **list = (void **)sl_malloc((size_t)cap * sizeof(void *));
    if (list == NULL) { closedir(dirp); return -1; }
    struct dirent *ent;
    while ((ent = readdir(dirp)) != NULL) {
        if (sel_fn != NULL && sel_fn(select_block, ent) == 0) {
            continue;
        }
        if (count == cap) {
            cap *= 2;
            void **nlist = (void **)sl_realloc(list, (size_t)cap * sizeof(void *));
            if (nlist == NULL) break;
            list = nlist;
        }
        struct dirent *copy = (struct dirent *)sl_malloc(sizeof(*copy));
        if (copy == NULL) break;
        memcpy(copy, ent, sizeof(*copy));
        list[count++] = copy;
    }
    closedir(dirp);
    sl_insertion_sort_ptrs(list, count, compar_block);
    *namelist_out = list;
    return count;
#endif
}

/* `libsystem_darwin` boot-arg & OS variant helpers */
SL_EXPORT bool os_boot_arg_string_to_int(const char *str, int64_t *val_out) {
    if (str == NULL || str[0] == '\0' || val_out == NULL) return false;
    const char *p = str;
    bool neg = false;
    if (*p == '-') { neg = true; p++; }
    else if (*p == '+') { p++; }
    uint64_t base = 10;
    if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) {
        base = 16;
        p += 2;
    }
    if (*p == '\0') return false;
    uint64_t acc = 0;
    while (*p != '\0') {
        char c = *p++;
        uint64_t d;
        if (c >= '0' && c <= '9') d = (uint64_t)(c - '0');
        else if (base == 16 && c >= 'a' && c <= 'f') d = (uint64_t)(c - 'a' + 10);
        else if (base == 16 && c >= 'A' && c <= 'F') d = (uint64_t)(c - 'A' + 10);
        else return false;
        acc = acc * base + d;
    }
    *val_out = neg ? -(int64_t)acc : (int64_t)acc;
    return true;
}

SL_EXPORT bool os_parse_boot_arg_from_buffer_string(
    const char *buffer,
    const char *arg_name,
    char *val_buf,
    size_t max_len
) {
    if (buffer == NULL || arg_name == NULL) return false;
    size_t nlen = strlen(arg_name);
    const char *p = buffer;
    while (*p != '\0') {
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '\0') break;
        const char *tok = p;
        while (*p != '\0' && *p != ' ' && *p != '\t') p++;
        size_t tlen = (size_t)(p - tok);
        if (tlen >= nlen && strncmp(tok, arg_name, nlen) == 0) {
            if (tlen == nlen) {
                if (val_buf && max_len > 0) val_buf[0] = '\0';
                return true;
            }
            if (tok[nlen] == '=') {
                size_t vlen = tlen - nlen - 1u;
                if (val_buf != NULL && max_len > 0) {
                    size_t copy = (vlen < max_len - 1u) ? vlen : (max_len - 1u);
                    memcpy(val_buf, tok + nlen + 1u, copy);
                    val_buf[copy] = '\0';
                }
                return true;
            }
        }
    }
    return false;
}

SL_EXPORT bool os_parse_boot_arg_from_buffer_int(const char *buffer, const char *arg_name, int64_t *val_out) {
    char tmp[64];
    if (!os_parse_boot_arg_from_buffer_string(buffer, arg_name, tmp, sizeof(tmp))) {
        return false;
    }
    if (tmp[0] == '\0') {
        if (val_out != NULL) *val_out = 1;
        return true;
    }
    return os_boot_arg_string_to_int(tmp, val_out);
}

typedef void (*sl_boot_arg_block_fn)(void *blk, const char *key, const char *val, bool *stop);

SL_EXPORT void os_enumerate_boot_args_from_buffer_b(const char *buffer, void *block) {
    if (buffer == NULL || block == NULL) return;
    const char *p = buffer;
    while (*p != '\0') {
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '\0') break;
        const char *tok = p;
        while (*p != '\0' && *p != ' ' && *p != '\t') p++;
        size_t tlen = (size_t)(p - tok);
        char key[64] = {0};
        char val[128] = {0};
        const char *eq = NULL;
        for (size_t i = 0; i < tlen; i++) {
            if (tok[i] == '=') { eq = tok + i; break; }
        }
        if (eq != NULL) {
            size_t klen = (size_t)(eq - tok);
            if (klen >= sizeof(key)) klen = sizeof(key) - 1;
            memcpy(key, tok, klen);
            size_t vlen = tlen - (size_t)(eq - tok) - 1u;
            if (vlen >= sizeof(val)) vlen = sizeof(val) - 1;
            memcpy(val, eq + 1, vlen);
        } else {
            size_t klen = tlen < sizeof(key) - 1 ? tlen : sizeof(key) - 1;
            memcpy(key, tok, klen);
        }
        bool stop = false;
        SL_BLOCK_INVOKE(block, sl_boot_arg_block_fn, key, val, &stop);
        if (stop) break;
    }
}

SL_EXPORT bool os_lockdown_mode_enabled(void) { return false; }
SL_EXPORT bool os_variant_allows_security_research(const char *subsystem) { (void)subsystem; return false; }
SL_EXPORT bool os_variant_has_internal_content(const char *subsystem) { (void)subsystem; return false; }
SL_EXPORT bool os_variant_has_internal_diagnostics(const char *subsystem) { (void)subsystem; return false; }
