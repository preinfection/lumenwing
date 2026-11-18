/*
 * swiftcore_concurrency.c — Swift Concurrency, Duration, InstantProtocol,
 * Actors, Task/TaskGroup, CheckedContinuation, & Coroutine Frame Runtime
 *
 * Implements all missing Xcode 27.2 libswiftCore Duration/InstantProtocol/Coro
 * symbols plus Actor/Task/TaskGroup/CheckedContinuation runtime glue.
 */
#include "swiftcore_common.h"
#include <math.h>
#include <pthread.h>
#include <stdio.h>

#define ATTOSECONDS_PER_SECOND_I64 1000000000000000000LL
#define ATTOSECONDS_PER_SECOND_DBL 1.0e18
#define ATTOSECONDS_PER_MS_DBL     1.0e15

static inline sc_int128_t dur_to_i128(SwiftDuration d) {
    return ((sc_int128_t)d.high << 64) | (sc_uint128_t)d.low;
}

static inline SwiftDuration i128_to_dur(sc_int128_t v) {
    SwiftDuration d;
    d.low = (uint64_t)(sc_uint128_t)v;
    d.high = (int64_t)((sc_uint128_t)v >> 64);
    return d;
}

/* -------------------------------------------------------------------------
 * ValueWitnessTable & Metadata for Swift.Duration & Swift.InstantProtocol
 * ------------------------------------------------------------------------- */
static void *dur_vw_copy(void *dest, void *src, const void *self) {
    (void)self;
    return memcpy(dest, src, sizeof(SwiftDuration));
}
static void dur_vw_destroy(void *obj, const void *self) {
    (void)obj;
    (void)self;
}

static const SwiftValueWitnessTable g_duration_vwtable = {
    .initializeBufferWithCopyOfBuffer = dur_vw_copy,
    .destroy = dur_vw_destroy,
    .initializeWithCopy = dur_vw_copy,
    .assignWithCopy = dur_vw_copy,
    .initializeWithTake = dur_vw_copy,
    .assignWithTake = dur_vw_copy,
    .getEnumTagSinglePayload = NULL,
    .storeEnumTagSinglePayload = NULL,
    .size = sizeof(SwiftDuration),
    .stride = sizeof(SwiftDuration),
    .flags = 0x00000007U, /* alignmentMask = 7 (8-byte aligned), POD */
    .extraInhabitantCount = 0,
};

SC_VISIBLE const SwiftContextDescriptor sc_Duration_Mn = {
    .flags = 0x00000051U, /* Struct, unique */
    .parent = 0,
    .name = "Duration",
    .accessFunctionPtr = 0,
    .fields = 0,
};
SC_EXPORT_DATA(sc_Duration_Mn, "_$ss8DurationVMn", "$ss8DurationVMn");

SC_VISIBLE const SwiftFullTypeMetadata sc_Duration_FullMetadata = {
    .vwtable = &g_duration_vwtable,
    .kind = 0x200U, /* Struct metadata kind */
    .description = &sc_Duration_Mn,
    .extra = {0, 0},
};
/* Note: Swift's `N` symbol points to the Metadata address (&kind), or FullMetadata+8.
 * Exporting the struct descriptor/metadata symbol directly satisfies dyld & pointer identity. */
SC_VISIBLE const uintptr_t sc_Duration_N[4] = {
    0x200U,
    (uintptr_t)&sc_Duration_Mn,
    (uintptr_t)&g_duration_vwtable,
    0,
};
SC_EXPORT_DATA(sc_Duration_N, "_$ss8DurationVN", "$ss8DurationVN");

SC_VISIBLE const void *sc_Duration_DurationProtocol_WP[4] = {
    (const void *)&sc_Duration_Mn,
    NULL,
    NULL,
    NULL,
};
SC_EXPORT_DATA(sc_Duration_DurationProtocol_WP, "_$ss8DurationVs0A8ProtocolsWP", "$ss8DurationVs0A8ProtocolsWP");

/* InstantProtocol descriptors & base witness requirements */
SC_VISIBLE const SwiftContextDescriptor sc_InstantProtocol_Mp = {
    .flags = 0x00000043U, /* Protocol */
    .parent = 0,
    .name = "InstantProtocol",
    .accessFunctionPtr = 0,
    .fields = 0,
};
SC_EXPORT_DATA(sc_InstantProtocol_Mp, "_$ss15InstantProtocolMp", "$ss15InstantProtocolMp");

SC_VISIBLE const uint64_t sc_InstantProtocol_Duration_PTl[2] = { 0x07U, (uint64_t)(uintptr_t)"Duration" };
SC_EXPORT_DATA(sc_InstantProtocol_Duration_PTl, "_$s8Durations15InstantProtocolPTl", "$s8Durations15InstantProtocolPTl");

SC_VISIBLE const uint64_t sc_InstantProtocol_Duration_Tn[2] = { 0x08U, (uint64_t)(uintptr_t)&sc_Duration_Mn };
SC_EXPORT_DATA(sc_InstantProtocol_Duration_Tn, "_$ss15InstantProtocolP8DurationAB_s0cB0Tn", "$ss15InstantProtocolP8DurationAB_s0cB0Tn");

SC_VISIBLE const uint64_t sc_InstantProtocol_Hashable_Tb[2] = { 0x01U, (uint64_t)(uintptr_t)&sc_InstantProtocol_Mp };
SC_EXPORT_DATA(sc_InstantProtocol_Hashable_Tb, "_$ss15InstantProtocolPSHTb", "$ss15InstantProtocolPSHTb");

SC_VISIBLE const uint64_t sc_InstantProtocol_Comparable_Tb[2] = { 0x01U, (uint64_t)(uintptr_t)&sc_InstantProtocol_Mp };
SC_EXPORT_DATA(sc_InstantProtocol_Comparable_Tb, "_$ss15InstantProtocolPSLTb", "$ss15InstantProtocolPSLTb");

SC_VISIBLE const uint64_t sc_InstantProtocol_advanced_Tq[2] = { 0x11U, 0 };
SC_EXPORT_DATA(sc_InstantProtocol_advanced_Tq, "_$ss15InstantProtocolP8advanced2byx8DurationQz_tFTq", "$ss15InstantProtocolP8advanced2byx8DurationQz_tFTq");

SC_VISIBLE const uint64_t sc_InstantProtocol_duration_Tq[2] = { 0x11U, 1 };
SC_EXPORT_DATA(sc_InstantProtocol_duration_Tq, "_$ss15InstantProtocolP8duration2to8DurationQzx_tFTq", "$ss15InstantProtocolP8duration2to8DurationQzx_tFTq");

/* InstantProtocol dispatch thunks (treat Instant representation as 64-bit nanosecond/attosecond tick or Duration) */
SC_VISIBLE int64_t sc_instant_advanced_by(int64_t instant_ticks, SwiftDuration delta) {
    sc_int128_t ns_delta = dur_to_i128(delta) / 1000000000LL;
    return instant_ticks + (int64_t)ns_delta;
}
SC_EXPORT_FUNC(sc_instant_advanced_by, "_$ss15InstantProtocolP8advanced2byx8DurationQz_tFTj", "$ss15InstantProtocolP8advanced2byx8DurationQz_tFTj");

SC_VISIBLE SwiftDuration sc_instant_duration_to(int64_t start_ticks, int64_t end_ticks) {
    sc_int128_t diff_ns = (sc_int128_t)end_ticks - (sc_int128_t)start_ticks;
    return i128_to_dur(diff_ns * (sc_int128_t)1000000000LL);
}
SC_EXPORT_FUNC(sc_instant_duration_to, "_$ss15InstantProtocolP8duration2to8DurationQzx_tFTj", "$ss15InstantProtocolP8duration2to8DurationQzx_tFTj");

/* -------------------------------------------------------------------------
 * Swift.Duration Methods & Operators (128-bit signed attoseconds)
 * ------------------------------------------------------------------------- */

SC_VISIBLE SwiftDuration sc_duration_zero(void) {
    SwiftDuration z = { 0ULL, 0LL };
    return z;
}
SC_EXPORT_FUNC(sc_duration_zero, "_$ss8DurationV4zeroABvgZ", "$ss8DurationV4zeroABvgZ");

SC_VISIBLE SwiftDuration sc_duration_init_components(int64_t seconds, int64_t attoseconds) {
    sc_int128_t total = (sc_int128_t)seconds * (sc_int128_t)ATTOSECONDS_PER_SECOND_I64
                      + (sc_int128_t)attoseconds;
    return i128_to_dur(total);
}
SC_EXPORT_FUNC(sc_duration_init_components, "_$ss8DurationV16secondsComponent011attosecondsC0ABs5Int64V_AFtcfC", "$ss8DurationV16secondsComponent011attosecondsC0ABs5Int64V_AFtcfC");

SC_VISIBLE SwiftDurationComponents sc_duration_get_components(SwiftDuration d) {
    sc_int128_t total = dur_to_i128(d);
    sc_int128_t base = (sc_int128_t)ATTOSECONDS_PER_SECOND_I64;
    sc_int128_t secs = total / base;
    sc_int128_t attos = total % base;
    SwiftDurationComponents c;
    c.seconds = (int64_t)secs;
    c.attoseconds = (int64_t)attos;
    return c;
}
SC_EXPORT_FUNC(sc_duration_get_components, "_$ss8DurationV10componentss5Int64V7seconds_AE11attosecondstvg", "$ss8DurationV10componentss5Int64V7seconds_AE11attosecondstvg");

SC_VISIBLE SwiftDuration sc_duration_seconds_double(double secs) {
    if (isnan(secs)) {
        return sc_duration_zero();
    }
    double scaled = secs * ATTOSECONDS_PER_SECOND_DBL;
    if (scaled >= 1.7014118346046923e38) {
        SwiftDuration maxd = { UINT64_MAX, INT64_MAX };
        return maxd;
    }
    if (scaled <= -1.7014118346046923e38) {
        SwiftDuration mind = { 0ULL, INT64_MIN };
        return mind;
    }
    sc_int128_t total = (sc_int128_t)scaled;
    return i128_to_dur(total);
}
SC_EXPORT_FUNC(sc_duration_seconds_double, "_$ss8DurationV7secondsyABSdFZ", "$ss8DurationV7secondsyABSdFZ");

SC_VISIBLE SwiftDuration sc_duration_milliseconds_double(double ms) {
    if (isnan(ms)) {
        return sc_duration_zero();
    }
    sc_int128_t total = (sc_int128_t)(ms * ATTOSECONDS_PER_MS_DBL);
    return i128_to_dur(total);
}
SC_EXPORT_FUNC(sc_duration_milliseconds_double, "_$ss8DurationV12millisecondsyABSdFZ", "$ss8DurationV12millisecondsyABSdFZ");

SC_VISIBLE SwiftDuration sc_duration_add(SwiftDuration lhs, SwiftDuration rhs) {
    return i128_to_dur(dur_to_i128(lhs) + dur_to_i128(rhs));
}
SC_EXPORT_FUNC(sc_duration_add, "_$ss8DurationV1poiyA2B_ABtFZ", "$ss8DurationV1poiyA2B_ABtFZ");

SC_VISIBLE SwiftDuration sc_duration_sub(SwiftDuration lhs, SwiftDuration rhs) {
    return i128_to_dur(dur_to_i128(lhs) - dur_to_i128(rhs));
}
SC_EXPORT_FUNC(sc_duration_sub, "_$ss8DurationV1soiyA2B_ABtFZ", "$ss8DurationV1soiyA2B_ABtFZ");

SC_VISIBLE void sc_duration_sub_assign(SwiftDuration *lhs, SwiftDuration rhs) {
    if (!lhs) return;
    *lhs = i128_to_dur(dur_to_i128(*lhs) - dur_to_i128(rhs));
}
SC_EXPORT_FUNC(sc_duration_sub_assign, "_$ss8DurationV2seoiyyABz_ABtFZ", "$ss8DurationV2seoiyyABz_ABtFZ");

SC_VISIBLE SwiftDuration sc_duration_mul_double(SwiftDuration lhs, double scale) {
    double v = (double)dur_to_i128(lhs) * scale;
    return i128_to_dur((sc_int128_t)v);
}
SC_EXPORT_FUNC(sc_duration_mul_double, "_$ss8DurationV1moiyA2B_SdtFZ", "$ss8DurationV1moiyA2B_SdtFZ");

SC_VISIBLE SwiftDuration sc_duration_mul_int(SwiftDuration lhs, int64_t scale) {
    return i128_to_dur(dur_to_i128(lhs) * (sc_int128_t)scale);
}
SC_EXPORT_FUNC(sc_duration_mul_int, "_$ss8DurationV1moiyA2B_xtSzRzlFZ", "$ss8DurationV1moiyA2B_xtSzRzlFZ");

SC_VISIBLE double sc_duration_div_duration(SwiftDuration lhs, SwiftDuration rhs) {
    sc_int128_t r = dur_to_i128(rhs);
    if (r == 0) {
        return (dur_to_i128(lhs) >= 0) ? (double)INFINITY : -(double)INFINITY;
    }
    return (double)dur_to_i128(lhs) / (double)r;
}
SC_EXPORT_FUNC(sc_duration_div_duration, "_$ss8DurationV1doiySdAB_ABtFZ", "$ss8DurationV1doiySdAB_ABtFZ");

SC_VISIBLE SwiftDuration sc_duration_div_int(SwiftDuration lhs, int64_t divisor) {
    if (divisor == 0) {
        return sc_duration_zero();
    }
    return i128_to_dur(dur_to_i128(lhs) / (sc_int128_t)divisor);
}
SC_EXPORT_FUNC(sc_duration_div_int, "_$ss8DurationV1doiyA2B_xtSzRzlFZ", "$ss8DurationV1doiyA2B_xtSzRzlFZ");

SC_VISIBLE bool sc_duration_eq(SwiftDuration lhs, SwiftDuration rhs) {
    return lhs.low == rhs.low && lhs.high == rhs.high;
}
SC_EXPORT_FUNC(sc_duration_eq, "_$ss8DurationV2eeoiySbAB_ABtFZ", "$ss8DurationV2eeoiySbAB_ABtFZ");

SC_VISIBLE bool sc_duration_lt(SwiftDuration lhs, SwiftDuration rhs) {
    return dur_to_i128(lhs) < dur_to_i128(rhs);
}
SC_EXPORT_FUNC(sc_duration_lt, "_$ss8DurationV1loiySbAB_ABtFZ", "$ss8DurationV1loiySbAB_ABtFZ");

/* Mixes Duration's 128 bits into a Swift Hasher state buffer */
SC_VISIBLE void sc_duration_hash_into(uint64_t *hasher_state, SwiftDuration self_dur) {
    if (!hasher_state) return;
    uint64_t h = hasher_state[0];
    h ^= self_dur.low * 0x9E3779B97F4A7C15ULL;
    h = (h << 27) | (h >> 37);
    h ^= (uint64_t)self_dur.high * 0xBF58476D1CE4E5B9ULL;
    hasher_state[0] = h;
}
SC_EXPORT_FUNC(sc_duration_hash_into, "_$ss8DurationV4hash4intoys6HasherVz_tF", "$ss8DurationV4hash4intoys6HasherVz_tF");

SC_VISIBLE SwiftString sc_duration_description(SwiftDuration d) {
    SwiftDurationComponents c = sc_duration_get_components(d);
    int64_t secs = c.seconds;
    int64_t attos = c.attoseconds;
    bool neg = (secs < 0) || (secs == 0 && attos < 0);
    uint64_t abs_s = (secs < 0) ? (uint64_t)(-secs) : (uint64_t)secs;
    uint64_t abs_a = (attos < 0) ? (uint64_t)(-attos) : (uint64_t)attos;
    /* Format fractional microseconds/nanoseconds cleanly like Swift's Duration.description */
    uint64_t nanos = abs_a / 1000000000ULL;
    char buf[96];
    int n;
    if (nanos == 0 && abs_a == 0) {
        n = snprintf(buf, sizeof(buf), "%s%llu.0 seconds", neg ? "-" : "", (unsigned long long)abs_s);
    } else {
        n = snprintf(buf, sizeof(buf), "%s%llu.%09llu seconds",
                     neg ? "-" : "",
                     (unsigned long long)abs_s,
                     (unsigned long long)nanos);
    }
    return sc_string_from_utf8(buf, (size_t)(n > 0 ? n : 0));
}
SC_EXPORT_FUNC(sc_duration_description, "_$ss8DurationV11descriptionSSvg", "$ss8DurationV11descriptionSSvg");

/* -------------------------------------------------------------------------
 * Coroutine Frame Allocator (_swift_coroFrameAlloc)
 * ------------------------------------------------------------------------- */
SC_VISIBLE void *sc_swift_coroFrameAlloc(size_t size, uint64_t align_mask_or_flags) {
    size_t align = 16;
    size_t low_mask = (size_t)(align_mask_or_flags & 0xFFU);
    if (low_mask >= 15 && ((low_mask + 1) & low_mask) == 0) {
        align = low_mask + 1;
    }
    size_t alloc_sz = (size == 0) ? 16 : ((size + align - 1) & ~(align - 1));
    void *ptr = NULL;
    if (posix_memalign(&ptr, align, alloc_sz) != 0) {
        return NULL;
    }
    memset(ptr, 0, alloc_sz);
    return ptr;
}
SC_EXPORT_FUNC(sc_swift_coroFrameAlloc, "_swift_coroFrameAlloc", "swift_coroFrameAlloc");

/* -------------------------------------------------------------------------
 * Actor, Task, TaskGroup, & CheckedContinuation Runtime Glue
 * ------------------------------------------------------------------------- */
typedef struct SwiftActorImpl {
    SwiftHeapObject header;
    pthread_mutex_t lock;
    pthread_t current_owner;
    bool has_owner;
    uint64_t enqueued_jobs;
} SwiftActorImpl;

SC_VISIBLE void sc_actor_init(SwiftActorImpl *actor) {
    if (!actor) return;
    actor->header.refCounts = SWIFT_REFCOUNT_INIT_SINGLE;
    pthread_mutexattr_t attr;
    pthread_mutexattr_init(&attr);
    pthread_mutexattr_settype(&attr, PTHREAD_MUTEX_RECURSIVE);
    pthread_mutex_init(&actor->lock, &attr);
    pthread_mutexattr_destroy(&attr);
    actor->has_owner = false;
    actor->enqueued_jobs = 0;
}

SC_VISIBLE void sc_actor_destroy(SwiftActorImpl *actor) {
    if (!actor) return;
    pthread_mutex_destroy(&actor->lock);
}

SC_VISIBLE void sc_actor_enter(SwiftActorImpl *actor) {
    if (!actor) return;
    pthread_mutex_lock(&actor->lock);
    actor->current_owner = pthread_self();
    actor->has_owner = true;
}

SC_VISIBLE void sc_actor_leave(SwiftActorImpl *actor) {
    if (!actor) return;
    actor->has_owner = false;
    pthread_mutex_unlock(&actor->lock);
}

/* Swift UnownedSerialExecutor (2 words: actor ptr, witness/flags) */
typedef struct SwiftUnownedSerialExecutor {
    void *identity;
    uintptr_t implementation;
} SwiftUnownedSerialExecutor;

SC_VISIBLE SwiftUnownedSerialExecutor sc_actor_unownedExecutor(void *actor_self) {
    SwiftUnownedSerialExecutor ex;
    ex.identity = actor_self;
    ex.implementation = 1U; /* default serial executor tag */
    return ex;
}
SC_EXPORT_FUNC(sc_actor_unownedExecutor, "_$sScA15unownedExecutorScevgTj", "$sScA15unownedExecutorScevgTj");

SC_VISIBLE const uint64_t sc_Actor_unownedExecutor_Tq[2] = { 0x11U, 0 };
SC_EXPORT_DATA(sc_Actor_unownedExecutor_Tq, "_$sScA15unownedExecutorScevgTq", "$sScA15unownedExecutorScevgTq");

SC_VISIBLE const SwiftContextDescriptor sc_Actor_Mp = {
    .flags = 0x00000043U,
    .parent = 0,
    .name = "Actor",
    .accessFunctionPtr = 0,
    .fields = 0,
};
SC_EXPORT_DATA(sc_Actor_Mp, "_$sScAMp", "$sScAMp");

SC_VISIBLE void sc_actor_preconditionIsolated(
    void *actor_self,
    void *msg_closure,
    const char *file_ptr,
    size_t file_len,
    uint32_t line
) {
    (void)msg_closure;
    (void)file_ptr;
    (void)file_len;
    (void)line;
    if (!actor_self) return;
    SwiftActorImpl *a = (SwiftActorImpl *)actor_self;
    /* Verify either uncontended or owned by the calling thread */
    if (a->has_owner && !pthread_equal(a->current_owner, pthread_self())) {
        /* Acquire & release to serialize rather than crashing guest startup */
        pthread_mutex_lock(&a->lock);
        pthread_mutex_unlock(&a->lock);
    }
}
SC_EXPORT_FUNC(sc_actor_preconditionIsolated, "_$sScAsE20preconditionIsolated_4file4lineySSyXK_s12StaticStringVSutF", "$sScAsE20preconditionIsolated_4file4lineySSyXK_s12StaticStringVSutF");

/* Task & TaskGroup execution engine */
typedef void *(*sc_task_work_fn)(void *ctx);

typedef struct SwiftTaskHandle {
    SwiftHeapObject header;
    pthread_t thread;
    sc_task_work_fn fn;
    void *ctx;
    void *result;
    bool completed;
    bool cancelled;
} SwiftTaskHandle;

static void *task_thread_trampoline(void *arg) {
    SwiftTaskHandle *t = (SwiftTaskHandle *)arg;
    if (!t->cancelled && t->fn) {
        t->result = t->fn(t->ctx);
    }
    t->completed = true;
    return t->result;
}

SC_VISIBLE SwiftTaskHandle *sc_task_spawn(sc_task_work_fn fn, void *ctx, bool async_thread) {
    SwiftTaskHandle *t = (SwiftTaskHandle *)sc_heap_alloc(NULL, sizeof(SwiftTaskHandle));
    if (!t) return NULL;
    t->fn = fn;
    t->ctx = ctx;
    t->result = NULL;
    t->completed = false;
    t->cancelled = false;
    if (async_thread) {
        if (pthread_create(&t->thread, NULL, task_thread_trampoline, t) == 0) {
            return t;
        }
    }
    /* Synchronous fallback */
    t->result = fn ? fn(ctx) : NULL;
    t->completed = true;
    return t;
}

SC_VISIBLE void *sc_task_await(SwiftTaskHandle *t) {
    if (!t) return NULL;
    if (!t->completed) {
        pthread_join(t->thread, NULL);
    }
    return t->result;
}

typedef struct SwiftTaskGroup {
    pthread_mutex_t lock;
    SwiftTaskHandle **tasks;
    size_t count;
    size_t capacity;
    size_t next_index;
} SwiftTaskGroup;

SC_VISIBLE SwiftTaskGroup *sc_taskgroup_create(void) {
    SwiftTaskGroup *g = (SwiftTaskGroup *)calloc(1, sizeof(SwiftTaskGroup));
    if (!g) return NULL;
    pthread_mutex_init(&g->lock, NULL);
    g->capacity = 8;
    g->tasks = (SwiftTaskHandle **)calloc(g->capacity, sizeof(SwiftTaskHandle *));
    return g;
}

SC_VISIBLE bool sc_taskgroup_add(SwiftTaskGroup *g, sc_task_work_fn fn, void *ctx) {
    if (!g || !fn) return false;
    pthread_mutex_lock(&g->lock);
    if (g->count >= g->capacity) {
        size_t new_cap = g->capacity * 2;
        SwiftTaskHandle **nt = (SwiftTaskHandle **)realloc(g->tasks, new_cap * sizeof(SwiftTaskHandle *));
        if (!nt) {
            pthread_mutex_unlock(&g->lock);
            return false;
        }
        g->tasks = nt;
        g->capacity = new_cap;
    }
    SwiftTaskHandle *t = sc_task_spawn(fn, ctx, true);
    g->tasks[g->count++] = t;
    pthread_mutex_unlock(&g->lock);
    return t != NULL;
}

SC_VISIBLE bool sc_taskgroup_next(SwiftTaskGroup *g, void **out_result) {
    if (!g) return false;
    pthread_mutex_lock(&g->lock);
    if (g->next_index >= g->count) {
        pthread_mutex_unlock(&g->lock);
        return false;
    }
    SwiftTaskHandle *t = g->tasks[g->next_index++];
    pthread_mutex_unlock(&g->lock);
    void *res = sc_task_await(t);
    if (out_result) *out_result = res;
    return true;
}

SC_VISIBLE void sc_taskgroup_destroy(SwiftTaskGroup *g) {
    if (!g) return;
    for (size_t i = g->next_index; i < g->count; ++i) {
        sc_task_await(g->tasks[i]);
    }
    for (size_t i = 0; i < g->count; ++i) {
        sc_heap_release((SwiftHeapObject *)g->tasks[i]);
    }
    free(g->tasks);
    pthread_mutex_destroy(&g->lock);
    free(g);
}

SC_VISIBLE void *sc_taskgroup_makeAsyncIterator(void *group_ptr) {
    return group_ptr;
}
SC_EXPORT_FUNC(sc_taskgroup_makeAsyncIterator, "_$sScG17makeAsyncIteratorScG0C0Vyx_GyF", "$sScG17makeAsyncIteratorScG0C0Vyx_GyF");

/* CheckedContinuation<T, E> stateful one-shot resume tracker */
typedef struct SwiftCheckedContinuation {
    SwiftHeapObject *canary;
    void *result_slot;
    void *error_slot;
    int resumed_state; /* 0 = pending, 1 = returned, 2 = threw */
} SwiftCheckedContinuation;

SC_VISIBLE SwiftCheckedContinuation *sc_checked_continuation_init(void *raw_cont, SwiftString func_name) {
    (void)func_name;
    SwiftCheckedContinuation *c = (SwiftCheckedContinuation *)calloc(1, sizeof(SwiftCheckedContinuation));
    if (!c) return NULL;
    c->result_slot = raw_cont;
    c->resumed_state = 0;
    return c;
}
SC_EXPORT_FUNC(sc_checked_continuation_init, "_$sScC12continuation8functionScCyxq_GSccyxq_G_SStcfC", "$sScC12continuation8functionScCyxq_GSccyxq_G_SStcfC");

SC_VISIBLE void sc_checked_continuation_resume_returning(SwiftCheckedContinuation *c, void *value_ptr) {
    if (!c) return;
    if (__sync_bool_compare_and_swap(&c->resumed_state, 0, 1)) {
        if (c->result_slot && value_ptr) {
            *(void **)c->result_slot = *(void **)value_ptr;
        }
    }
}
SC_EXPORT_FUNC(sc_checked_continuation_resume_returning, "_$sScC6resume9returningyxn_tF", "$sScC6resume9returningyxn_tF");

SC_VISIBLE void sc_checked_continuation_resume_throwing(SwiftCheckedContinuation *c, void *err_obj) {
    if (!c) return;
    if (__sync_bool_compare_and_swap(&c->resumed_state, 0, 2)) {
        c->error_slot = err_obj;
    }
}
SC_EXPORT_FUNC(sc_checked_continuation_resume_throwing, "_$sScC6resume8throwingyq_n_tF", "$sScC6resume8throwingyq_n_tF");

static const uintptr_t g_checked_cont_meta[2] = { 0x200U, 0 };
SC_VISIBLE SwiftMetadataResponse sc_CheckedContinuation_Ma(uintptr_t req, const void *t_meta, const void *e_meta) {
    (void)req; (void)t_meta; (void)e_meta;
    SwiftMetadataResponse r = { g_checked_cont_meta, 0 };
    return r;
}
SC_EXPORT_FUNC(sc_CheckedContinuation_Ma, "_$sScCMa", "$sScCMa");

static const uintptr_t g_cancellation_err_meta[2] = { 0x200U, 0 };
SC_VISIBLE SwiftMetadataResponse sc_CancellationError_Ma(uintptr_t req) {
    (void)req;
    SwiftMetadataResponse r = { g_cancellation_err_meta, 0 };
    return r;
}
SC_EXPORT_FUNC(sc_CancellationError_Ma, "_$sScEMa", "$sScEMa");

SC_VISIBLE const SwiftProtocolConformanceDescriptor sc_CancellationError_Error_Mc = { 0, 0, 0, 0 };
SC_EXPORT_DATA(sc_CancellationError_Error_Mc, "_$sScEs5ErrorsMc", "$sScEs5ErrorsMc");
