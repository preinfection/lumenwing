/*
 * libsystem_pthread.c — Darwin libsystem_pthread.dylib gap implementations
 *
 * Covers Xcode 27.2 missing symbol `_pthread_yield_np` plus modern Darwin
 * pthread workgroup, workinterval, JIT write-protect, thread-ID, and cluster
 * scheduling SPIs missing from Darling's libsystem_pthread.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <pthread.h>
#include <sched.h>
#if defined(__linux__)
#include <sys/syscall.h>
#endif
#endif

/* =========================================================================
 * Thread ID & Process Helpers
 * ========================================================================= */
#if defined(SL_STANDALONE_MACHO)
static uint32_t g_standalone_tid = 0x101u;
static char g_standalone_thread_name[64] = "com.apple.main-thread";

uint32_t sl_tid32(void) {
    return g_standalone_tid;
}

int32_t sl_pid(void) {
    return 1001;
}
#else
uint32_t sl_tid32(void) {
#if defined(__linux__)
    static __thread uint32_t cached_tid = 0;
    if (__builtin_expect(cached_tid == 0, 0)) {
        long sys_tid = syscall(SYS_gettid);
        cached_tid = (sys_tid > 0) ? (uint32_t)sys_tid : 1u;
    }
    return cached_tid;
#else
    uintptr_t raw = (uintptr_t)pthread_self();
    uint32_t folded = (uint32_t)(raw ^ (raw >> 32));
    return folded ? folded : 1u;
#endif
}
#endif

/* =========================================================================
 * Per-Thread Darwin Extension State
 * ========================================================================= */
#if defined(SL_STANDALONE_MACHO)
#define SL_TLS
#else
#define SL_TLS __thread
#endif

static SL_TLS int      g_jit_write_protected = 1;
static SL_TLS int      g_prefer_alt_cluster  = 0;
static SL_TLS void    *g_thread_workgroup    = NULL;

/* Registered workgroup lifecycle callbacks (`pthread_install_workgroup_functions_np`) */
typedef int (*sl_wg_join_fn_t)(void *wg, void *token_out);
typedef int (*sl_wg_leave_fn_t)(void *wg, void *token);

static sl_spinlock_t    g_wg_lock = 0;
static sl_wg_join_fn_t  g_wg_join_fn = NULL;
static sl_wg_leave_fn_t g_wg_leave_fn = NULL;

/* Registered JIT write-freeze callbacks (`pthread_jit_write_freeze_callbacks_np`) */
static int           g_jit_callbacks_frozen = 0;
static void         *g_jit_allow_cb_table   = NULL;

/* Side-table mapping pthread_attr_t* -> work_interval_port/handle */
#define SL_ATTR_TABLE_CAP 64
struct sl_attr_wi_entry {
    const void *attr;
    uint32_t    workinterval_port;
    int         in_use;
};
static sl_spinlock_t           g_attr_lock = 0;
static struct sl_attr_wi_entry g_attr_wi_table[SL_ATTR_TABLE_CAP];

/* =========================================================================
 * 1. Xcode 27.2 Missing Symbol: _pthread_yield_np
 * ========================================================================= */
SL_EXPORT void pthread_yield_np(void) {
#if defined(SL_STANDALONE_MACHO)
#if defined(__aarch64__)
    __asm__ volatile("yield" ::: "memory");
#endif
#else
    sched_yield();
#endif
}

/* =========================================================================
 * 2. Workinterval & Workgroup SPIs (dyld_shared_cache missing symbols)
 * ========================================================================= */
SL_EXPORT int pthread_attr_setworkinterval_np(void *attr, uint32_t workinterval_port) {
    if (attr == NULL) {
        return 22; /* EINVAL */
    }
    sl_spin_lock(&g_attr_lock);
    int free_slot = -1;
    for (int i = 0; i < SL_ATTR_TABLE_CAP; i++) {
        if (g_attr_wi_table[i].in_use && g_attr_wi_table[i].attr == attr) {
            g_attr_wi_table[i].workinterval_port = workinterval_port;
            sl_spin_unlock(&g_attr_lock);
            return 0;
        }
        if (!g_attr_wi_table[i].in_use && free_slot < 0) {
            free_slot = i;
        }
    }
    if (free_slot >= 0) {
        g_attr_wi_table[free_slot].in_use = 1;
        g_attr_wi_table[free_slot].attr = attr;
        g_attr_wi_table[free_slot].workinterval_port = workinterval_port;
    }
    sl_spin_unlock(&g_attr_lock);
    return 0;
}

SL_EXPORT int pthread_attr_getworkinterval_np(const void *attr, uint32_t *out_port) {
    if (attr == NULL || out_port == NULL) {
        return 22; /* EINVAL */
    }
    uint32_t found = 0;
    sl_spin_lock(&g_attr_lock);
    for (int i = 0; i < SL_ATTR_TABLE_CAP; i++) {
        if (g_attr_wi_table[i].in_use && g_attr_wi_table[i].attr == attr) {
            found = g_attr_wi_table[i].workinterval_port;
            break;
        }
    }
    sl_spin_unlock(&g_attr_lock);
    *out_port = found;
    return 0;
}

SL_EXPORT int pthread_install_workgroup_functions_np(
    sl_wg_join_fn_t join_fn,
    sl_wg_leave_fn_t leave_fn
) {
    sl_spin_lock(&g_wg_lock);
    g_wg_join_fn = join_fn;
    g_wg_leave_fn = leave_fn;
    sl_spin_unlock(&g_wg_lock);
    return 0;
}

#if !defined(SL_STANDALONE_MACHO)
struct sl_wg_start_trampoline {
    void *(*start_routine)(void *);
    void *arg;
    void *workgroup;
};

static void *sl_pthread_wg_entry(void *raw) {
    struct sl_wg_start_trampoline *ctx = (struct sl_wg_start_trampoline *)raw;
    void *(*fn)(void *) = ctx->start_routine;
    void *arg = ctx->arg;
    void *wg = ctx->workgroup;
    sl_free(ctx);

    void *wg_token = NULL;
    sl_wg_join_fn_t join_cb = NULL;
    sl_wg_leave_fn_t leave_cb = NULL;
    sl_spin_lock(&g_wg_lock);
    join_cb = g_wg_join_fn;
    leave_cb = g_wg_leave_fn;
    sl_spin_unlock(&g_wg_lock);

    g_thread_workgroup = wg;
    if (wg != NULL && join_cb != NULL) {
        (void)join_cb(wg, &wg_token);
    }
    void *ret = fn(arg);
    if (wg != NULL && leave_cb != NULL) {
        (void)leave_cb(wg, wg_token);
    }
    g_thread_workgroup = NULL;
    return ret;
}
#endif

SL_EXPORT int pthread_create_with_workgroup_np(
    void *thread_out,
    const void *attr,
    void *workgroup,
    void *(*start_routine)(void *),
    void *arg
) {
    if (thread_out == NULL || start_routine == NULL) {
        return 22; /* EINVAL */
    }
#if defined(SL_STANDALONE_MACHO)
    (void)attr;
    void *prev_wg = g_thread_workgroup;
    void *wg_token = NULL;
    g_thread_workgroup = workgroup;
    if (workgroup != NULL && g_wg_join_fn != NULL) {
        (void)g_wg_join_fn(workgroup, &wg_token);
    }
    (void)start_routine(arg);
    if (workgroup != NULL && g_wg_leave_fn != NULL) {
        (void)g_wg_leave_fn(workgroup, wg_token);
    }
    g_thread_workgroup = prev_wg;
    *(uintptr_t *)thread_out = (uintptr_t)0x7001u;
    return 0;
#else
    struct sl_wg_start_trampoline *ctx =
        (struct sl_wg_start_trampoline *)sl_malloc(sizeof(*ctx));
    if (ctx == NULL) {
        return 12; /* ENOMEM */
    }
    ctx->start_routine = start_routine;
    ctx->arg = arg;
    ctx->workgroup = workgroup;
    int rc = pthread_create((pthread_t *)thread_out, (const pthread_attr_t *)attr, sl_pthread_wg_entry, ctx);
    if (rc != 0) {
        sl_free(ctx);
    }
    return rc;
#endif
}

SL_EXPORT void *pthread_current_workgroup_np(void) {
    return g_thread_workgroup;
}

/* =========================================================================
 * 3. Apple Silicon JIT Write-Protect & Cluster Affinity SPIs
 * ========================================================================= */
SL_EXPORT int pthread_jit_write_protect_supported_np(void) {
    return 1;
}

SL_EXPORT void pthread_jit_write_protect_np(int enabled) {
    g_jit_write_protected = enabled ? 1 : 0;
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
}

SL_EXPORT int pthread_jit_write_protect_status_np(void) {
    return g_jit_write_protected;
}

SL_EXPORT void pthread_jit_write_freeze_callbacks_np(void *allow_table) {
    if (!__atomic_exchange_n(&g_jit_callbacks_frozen, 1, __ATOMIC_ACQ_REL)) {
        g_jit_allow_cb_table = allow_table;
    }
}

SL_EXPORT int pthread_prefer_alternate_cluster_self(int prefer_alternate) {
    g_prefer_alt_cluster = prefer_alternate ? 1 : 0;
    return 0;
}

/* =========================================================================
 * 4. Darwin Thread Introspection Helpers (`_np` family)
 * ========================================================================= */
SL_EXPORT int pthread_threadid_np(void *thread, uint64_t *thread_id) {
    if (thread_id == NULL) {
        return 22; /* EINVAL */
    }
    if (thread == NULL) {
        *thread_id = (uint64_t)sl_tid32();
        return 0;
    }
#if defined(SL_STANDALONE_MACHO)
    *thread_id = (uint64_t)(uintptr_t)thread;
#else
    if ((pthread_t)(uintptr_t)thread == pthread_self()) {
        *thread_id = (uint64_t)sl_tid32();
    } else {
        *thread_id = (uint64_t)(uintptr_t)thread;
    }
#endif
    return 0;
}

SL_EXPORT int pthread_main_np(void) {
#if defined(SL_STANDALONE_MACHO)
    return 1;
#elif defined(__linux__)
    return ((pid_t)syscall(SYS_gettid) == getpid()) ? 1 : 0;
#else
    return 1;
#endif
}

SL_EXPORT int pthread_cpu_number_np(size_t *cpu_num_out) {
    if (cpu_num_out == NULL) {
        return 22; /* EINVAL */
    }
#if defined(__linux__) && !defined(SL_STANDALONE_MACHO)
    int c = sched_getcpu();
    *cpu_num_out = (c >= 0) ? (size_t)c : 0u;
#else
    *cpu_num_out = 0u;
#endif
    return 0;
}

SL_EXPORT int darwin_pthread_setname_np(const char *name) {
    if (name == NULL) {
        return 22;
    }
#if defined(SL_STANDALONE_MACHO)
    strlcpy(g_standalone_thread_name, name, sizeof(g_standalone_thread_name));
    return 0;
#elif defined(__linux__)
    char truncated[16];
    size_t len = strlen(name);
    if (len >= sizeof(truncated)) len = sizeof(truncated) - 1;
    memcpy(truncated, name, len);
    truncated[len] = '\0';
    return pthread_setname_np(pthread_self(), truncated);
#else
    return 0;
#endif
}

SL_EXPORT int darwin_pthread_getname_np(void *thread, char *buf, size_t len) {
    if (buf == NULL || len == 0) {
        return 22;
    }
#if defined(SL_STANDALONE_MACHO)
    (void)thread;
    strlcpy(buf, g_standalone_thread_name, len);
    return 0;
#elif defined(__linux__)
    pthread_t target = thread ? (pthread_t)(uintptr_t)thread : pthread_self();
    char tmp[16] = {0};
    int rc = pthread_getname_np(target, tmp, sizeof(tmp));
    if (rc != 0) {
        buf[0] = '\0';
        return rc;
    }
    size_t tlen = strlen(tmp);
    if (tlen >= len) tlen = len - 1;
    memcpy(buf, tmp, tlen);
    buf[tlen] = '\0';
    return 0;
#else
    (void)thread;
    buf[0] = '\0';
    return 0;
#endif
}
