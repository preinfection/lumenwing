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
