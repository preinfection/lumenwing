/*
 * libsystem_dispatch.c — Darwin libdispatch.dylib gap implementations
 *
 * Implements the 20 modern Darwin libdispatch SPIs missing from Darling's
 * libSystem umbrella (`dispatch_time_from_nsec`, `dispatch_time_to_nsec`,
 * `dispatch_apply_attr_*`, `dispatch_apply_with_attr*`, Swift concurrency job
 * handoff, lock-override debounce, and thread QoS override floor tracking).
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

#if !defined(SL_STANDALONE_MACHO)
#include <pthread.h>
#include <sched.h>
#endif

#if defined(SL_STANDALONE_MACHO)
#define SL_TLS
#else
#define SL_TLS __thread
#endif

#define SL_DISPATCH_TIME_NOW     0ULL
#define SL_DISPATCH_TIME_FOREVER (~0ULL)
#define SL_DISPATCH_APPLY_MAGIC  0x44415041u /* 'DAPA' */

/* Layout for `dispatch_apply_attr_t` (64-byte opaque struct on Darwin) */
struct sl_dispatch_apply_attr_s {
    uint32_t magic;
    uint32_t parallelism;
    uint32_t max_workers;
    uint32_t flags;
    uint64_t reserved[6];
};

/* Per-thread QoS override & lock-override state */
static SL_TLS uint32_t g_qos_override_floor   = 0;
static SL_TLS uint64_t g_qos_override_base    = 0;
static SL_TLS uint32_t g_lock_override_depth  = 0;
static SL_TLS int      g_swift_should_yield   = 0;

static volatile int      g_allow_send_signals = 0;
static volatile uint64_t g_swift_jobs_run     = 0;

typedef void (*sl_swift_job_runner_fn)(void *job);
static volatile sl_swift_job_runner_fn g_swift_job_runner = NULL;

static uint32_t sl_hw_concurrency(void) {
#if !defined(SL_STANDALONE_MACHO) && defined(_SC_NPROCESSORS_ONLN)
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    if (n > 0 && n <= 1024) {
        return (uint32_t)n;
    }
#endif
    return 4u;
}

/* =========================================================================
 * 1. Dispatch Time Conversion SPIs
 * ========================================================================= */
SL_EXPORT uint64_t dispatch_time_from_nsec(uint64_t nsec) {
    if (nsec == 0ULL) {
        return 1ULL; /* Distinguish 0ns monotonic timestamp from DISPATCH_TIME_NOW */
    }
    if (nsec == SL_DISPATCH_TIME_FOREVER) {
        return SL_DISPATCH_TIME_FOREVER - 1ULL;
    }
    return nsec;
}

SL_EXPORT uint64_t dispatch_time_to_nsec(uint64_t dt) {
    if (dt == SL_DISPATCH_TIME_NOW) {
        return sl_monotonic_ns();
    }
    if (dt == SL_DISPATCH_TIME_FOREVER) {
        return UINT64_MAX;
    }
    /* Wall-clock dispatch_time values set top bit bits[63:62] == 0b11 (negative int64) */
    if ((int64_t)dt < 0) {
        return (uint64_t)(-(int64_t)dt);
    }
    return dt;
}

/* =========================================================================
 * 2. Parameterized Parallel Apply (`dispatch_apply_attr_*`)
 * ========================================================================= */
SL_EXPORT int dispatch_apply_attr_init(void *raw_attr) {
    if (raw_attr == NULL) {
        return 22; /* EINVAL */
    }
    struct sl_dispatch_apply_attr_s *attr = (struct sl_dispatch_apply_attr_s *)raw_attr;
    memset(attr, 0, sizeof(*attr));
    attr->magic = SL_DISPATCH_APPLY_MAGIC;
    attr->max_workers = sl_hw_concurrency();
    attr->parallelism = attr->max_workers;
    return 0;
}

SL_EXPORT int dispatch_apply_attr_destroy(void *raw_attr) {
    if (raw_attr == NULL) {
        return 22;
    }
    struct sl_dispatch_apply_attr_s *attr = (struct sl_dispatch_apply_attr_s *)raw_attr;
    if (attr->magic != SL_DISPATCH_APPLY_MAGIC) {
        return 22;
    }
    attr->magic = 0;
    return 0;
}

SL_EXPORT int dispatch_apply_attr_set_parallelism(void *raw_attr, uint32_t parallelism) {
    if (raw_attr == NULL) {
        return 22;
    }
    struct sl_dispatch_apply_attr_s *attr = (struct sl_dispatch_apply_attr_s *)raw_attr;
    if (attr->magic != SL_DISPATCH_APPLY_MAGIC) {
        dispatch_apply_attr_init(raw_attr);
    }
    uint32_t hw = attr->max_workers ? attr->max_workers : sl_hw_concurrency();
    if (parallelism == 0 || parallelism > hw * 4u) {
        attr->parallelism = hw;
    } else {
        attr->parallelism = parallelism;
    }
    return 0;
}

/* Query selector values: 0 = current parallelism, 1 = hardware max workers */
SL_EXPORT uint32_t dispatch_apply_attr_query(const void *raw_attr, uint32_t which) {
    uint32_t hw = sl_hw_concurrency();
    if (raw_attr == NULL) {
        return hw;
    }
    const struct sl_dispatch_apply_attr_s *attr =
        (const struct sl_dispatch_apply_attr_s *)raw_attr;
    if (attr->magic != SL_DISPATCH_APPLY_MAGIC) {
        return hw;
    }
    if (which == 1u) {
        return attr->max_workers ? attr->max_workers : hw;
    }
    return attr->parallelism ? attr->parallelism : hw;
}

#if !defined(SL_STANDALONE_MACHO)
struct sl_apply_worker_ctx {
    size_t iterations;
    volatile size_t next_idx;
    void *ctxt;
    void (*work)(void *, size_t);
};

static void *sl_apply_worker_main(void *arg) {
    struct sl_apply_worker_ctx *w = (struct sl_apply_worker_ctx *)arg;
    for (;;) {
        size_t idx = __atomic_fetch_add(&w->next_idx, 1u, __ATOMIC_RELAXED);
        if (idx >= w->iterations) {
            break;
        }
        w->work(w->ctxt, idx);
    }
    return NULL;
}
#endif

SL_EXPORT void dispatch_apply_with_attr_f(
    size_t iterations,
    const void *raw_attr,
    void *ctxt,
    void (*work)(void *, size_t)
) {
    if (work == NULL || iterations == 0) {
        return;
    }
    uint32_t par = dispatch_apply_attr_query(raw_attr, 0);
#if !defined(SL_STANDALONE_MACHO)
    if (par > 1u && iterations >= 4u) {
        uint32_t nthreads = par;
        if (nthreads > iterations) nthreads = (uint32_t)iterations;
        if (nthreads > 8u) nthreads = 8u;

        struct sl_apply_worker_ctx wctx;
        wctx.iterations = iterations;
        wctx.next_idx = 0;
        wctx.ctxt = ctxt;
        wctx.work = work;

        pthread_t tids[8];
        uint32_t spawned = 0;
        for (uint32_t i = 1; i < nthreads; i++) {
            if (pthread_create(&tids[spawned], NULL, sl_apply_worker_main, &wctx) == 0) {
                spawned++;
            }
        }
        (void)sl_apply_worker_main(&wctx);
        for (uint32_t i = 0; i < spawned; i++) {
            (void)pthread_join(tids[i], NULL);
        }
        return;
    }
#else
    (void)par;
#endif
    for (size_t i = 0; i < iterations; i++) {
        work(ctxt, i);
    }
}

typedef void (*sl_apply_block_invoke_t)(void *block, size_t idx);

static void sl_apply_block_thunk(void *raw_block, size_t idx) {
    SL_BLOCK_INVOKE(raw_block, sl_apply_block_invoke_t, idx);
}

SL_EXPORT void dispatch_apply_with_attr(
    size_t iterations,
    const void *raw_attr,
    void *block
) {
    if (block == NULL || iterations == 0) {
        return;
    }
    dispatch_apply_with_attr_f(iterations, raw_attr, block, sl_apply_block_thunk);
}

/* =========================================================================
 * 3. Swift Concurrency Job Handoff & Yield Hints
 * ========================================================================= */
/*
 * Minimal Swift HeapObject/AsyncJob header layout when no external
 * `swift_job_run` hook is registered: callers in unit/Mach-O tests can either
 * register an executor or pass a job with `run_fn` at offset 24 (standard
 * 64-bit Swift `Job` layout: metadata[0], refCounts[1], nextJob[2], runJob[3]).
 */
struct sl_swift_job_lite {
    void *metadata;
    uint64_t refcounts;
    void *scheduler_private[2];
    void (*run_fn)(void *job);
};

SL_EXPORT void dispatch_register_swift_job_executor_4macrun(sl_swift_job_runner_fn fn) {
    __atomic_store_n(&g_swift_job_runner, fn, __ATOMIC_RELEASE);
}

SL_EXPORT void dispatch_async_swift_job(void *queue, void *job, uint32_t qos) {
    (void)queue;
    if (qos > g_qos_override_floor) {
        g_qos_override_floor = qos;
    }
    if (job != NULL) {
        sl_swift_job_runner_fn runner = __atomic_load_n(&g_swift_job_runner, __ATOMIC_ACQUIRE);
        if (runner != NULL) {
            runner(job);
        } else {
            struct sl_swift_job_lite *jl = (struct sl_swift_job_lite *)job;
            if (jl->run_fn != NULL) {
                jl->run_fn(job);
            }
        }
        __atomic_fetch_add(&g_swift_jobs_run, 1ULL, __ATOMIC_RELAXED);
    }
}

SL_EXPORT bool dispatch_swift_job_should_yield(void) {
    return g_swift_should_yield != 0;
}

SL_EXPORT void dispatch_set_swift_job_should_yield_4macrun(int should_yield) {
    g_swift_should_yield = should_yield ? 1 : 0;
}

/* =========================================================================
 * 4. QoS Override, Lock-Override Debounce & Watchdog Helpers
 * ========================================================================= */
SL_EXPORT int dispatch_allow_send_signals(int signum) {
    __atomic_store_n(&g_allow_send_signals, signum, __ATOMIC_RELEASE);
    return 0;
}

SL_EXPORT int dispatch_lock_override_start_with_debounce(uint32_t lock_owner_tid, uint32_t qos) {
    (void)lock_owner_tid;
    g_lock_override_depth++;
    if (qos > g_qos_override_floor) {
        g_qos_override_floor = qos;
    }
    return 0;
}

SL_EXPORT int dispatch_lock_override_end(void) {
    if (g_lock_override_depth > 0) {
        g_lock_override_depth--;
    }
    return 0;
}

SL_EXPORT uint64_t dispatch_queue_get_threadid_4wdt(const void *queue) {
    if (queue == NULL) {
        return 0ULL;
    }
    return (uint64_t)sl_tid32();
}

SL_EXPORT int dispatch_thread_override_self(uint32_t qos) {
    if (qos > g_qos_override_floor) {
        g_qos_override_floor = qos;
    }
    return 0;
}

SL_EXPORT int dispatch_thread_override_self_with_base(uint32_t qos, uint64_t base_token) {
    g_qos_override_base = base_token;
    if (qos > g_qos_override_floor) {
        g_qos_override_floor = qos;
    }
    return 0;
}

SL_EXPORT int dispatch_thread_reset_override_self(void) {
    g_qos_override_floor = 0;
    g_qos_override_base = 0;
    return 0;
}

SL_EXPORT uint32_t dispatch_thread_get_current_override_qos_floor(void) {
    return g_qos_override_floor;
}

/* =========================================================================
 * 5. Workloop & Synchronous Handoff Extensions
 * ========================================================================= */
struct sl_dispatch_workloop_s {
    char label[64];
    int active;
    uint32_t owner_tid;
};

SL_EXPORT void *dispatch_workloop_create_inactive(const char *label) {
    struct sl_dispatch_workloop_s *wl =
        (struct sl_dispatch_workloop_s *)sl_calloc(1, sizeof(*wl));
    if (wl == NULL) {
        return NULL;
    }
    if (label != NULL) {
        size_t len = strlen(label);
        if (len >= sizeof(wl->label)) len = sizeof(wl->label) - 1;
        memcpy(wl->label, label, len);
        wl->label[len] = '\0';
    }
    wl->active = 0;
    wl->owner_tid = sl_tid32();
    return wl;
}

SL_EXPORT void dispatch_async_and_wait_f(void *queue, void *ctxt, void (*work)(void *)) {
    (void)queue;
    if (work != NULL) {
        work(ctxt);
    }
}
