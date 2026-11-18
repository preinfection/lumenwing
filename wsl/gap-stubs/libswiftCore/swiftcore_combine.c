/*
 * swiftcore_combine.c — Combine Reactive Streams Runtime Glue
 *
 * Implements atomic CombineIdentifier generation, CustomCombineIdentifierConvertible,
 * stateful PassthroughSubject / CurrentValueSubject / AnyCancellable pub-sub
 * delivery, and Publishers.CombineLatest / CombineLatest3 metadata & initializers.
 */
#include "swiftcore_common.h"
#include <pthread.h>

/* -------------------------------------------------------------------------
 * 1. CombineIdentifier (globally unique monotonically increasing 64-bit ID)
 * ------------------------------------------------------------------------- */
static uint64_t g_next_combine_id = 0x1000ULL;

SC_VISIBLE uint64_t sc_CombineIdentifier_init(void) {
    return __atomic_add_fetch(&g_next_combine_id, 1ULL, __ATOMIC_RELAXED);
}
SC_EXPORT_FUNC(
    sc_CombineIdentifier_init,
    "_$s7Combine0A10IdentifierVACycfC",
    "$s7Combine0A10IdentifierVACycfC"
);

SC_VISIBLE uint64_t sc_CombineIdentifier_forObject(const void *obj) {
    if (!obj) return sc_CombineIdentifier_init();
    return (uint64_t)(uintptr_t)obj;
}
SC_EXPORT_FUNC(
    sc_CombineIdentifier_forObject,
    "_$s7Combine06CustomA21IdentifierConvertiblePAARlzCrlE07combineC0AA0aC0Vvg",
    "$s7Combine06CustomA21IdentifierConvertiblePAARlzCrlE07combineC0AA0aC0Vvg"
);

SC_VISIBLE const SwiftContextDescriptor sc_CombineIdentifier_Mn = {
    .flags = 0x00000051U, .parent = 0, .name = "CombineIdentifier", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_CombineIdentifier_Mn, "_$s7Combine0A10IdentifierVMn", "$s7Combine0A10IdentifierVMn");

static const uintptr_t g_combine_id_meta[2] = { 0x200U, (uintptr_t)&sc_CombineIdentifier_Mn };
SC_VISIBLE SwiftMetadataResponse sc_CombineIdentifier_Ma(uintptr_t req) {
    (void)req;
    SwiftMetadataResponse r = { g_combine_id_meta, 0 };
    return r;
}
SC_EXPORT_FUNC(sc_CombineIdentifier_Ma, "_$s7Combine0A10IdentifierVMa", "$s7Combine0A10IdentifierVMa");

SC_VISIBLE const SwiftContextDescriptor sc_CustomCombineId_Mp = {
    .flags = 0x00000043U, .parent = 0, .name = "CustomCombineIdentifierConvertible", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(
    sc_CustomCombineId_Mp,
    "_$s7Combine06CustomA21IdentifierConvertibleMp",
    "$s7Combine06CustomA21IdentifierConvertibleMp"
);

SC_VISIBLE const uint64_t sc_CustomCombineId_Tq[2] = { 0x11U, 0 };
SC_EXPORT_DATA(
    sc_CustomCombineId_Tq,
    "_$s7Combine06CustomA21IdentifierConvertibleP07combineC0AA0aC0VvgTq",
    "$s7Combine06CustomA21IdentifierConvertibleP07combineC0AA0aC0VvgTq"
);

/* -------------------------------------------------------------------------
 * 2. Stateful Subject & AnyCancellable Pub/Sub Engine
 * ------------------------------------------------------------------------- */
typedef void (*sc_combine_sink_fn)(const void *value, void *user_ctx);
typedef void (*sc_combine_cancel_fn)(void *user_ctx);

typedef struct SwiftCombineSubscription {
    uint64_t combine_id;
    sc_combine_sink_fn on_value;
    void *user_ctx;
    bool active;
} SwiftCombineSubscription;

typedef struct SwiftCombineSubject {
    SwiftHeapObject header;
    pthread_mutex_t lock;
    bool has_current_value;
    uint64_t current_bits;
    bool completed;
    SwiftCombineSubscription subs[16];
    size_t sub_count;
} SwiftCombineSubject;

typedef struct SwiftAnyCancellable {
    SwiftHeapObject header;
    SwiftCombineSubject *subject;
    uint64_t sub_id;
    sc_combine_cancel_fn custom_cancel;
    void *cancel_ctx;
    bool cancelled;
} SwiftAnyCancellable;

SC_VISIBLE SwiftCombineSubject *sc_combine_passthrough_create(void) {
    SwiftCombineSubject *s = (SwiftCombineSubject *)sc_heap_alloc(NULL, sizeof(SwiftCombineSubject));
    if (!s) return NULL;
    pthread_mutex_init(&s->lock, NULL);
    s->has_current_value = false;
    s->completed = false;
    s->sub_count = 0;
    return s;
}

SC_VISIBLE SwiftCombineSubject *sc_combine_current_value_create(uint64_t initial_value) {
    SwiftCombineSubject *s = sc_combine_passthrough_create();
    if (!s) return NULL;
    s->has_current_value = true;
    s->current_bits = initial_value;
    return s;
}

SC_VISIBLE SwiftAnyCancellable *sc_combine_subscribe(
    SwiftCombineSubject *subject,
    sc_combine_sink_fn sink_fn,
    void *user_ctx
) {
    if (!subject || !sink_fn) return NULL;
    SwiftAnyCancellable *canc = (SwiftAnyCancellable *)sc_heap_alloc(NULL, sizeof(SwiftAnyCancellable));
    if (!canc) return NULL;

    uint64_t sid = sc_CombineIdentifier_init();
    bool replay_initial = false;
    uint64_t initial_val = 0;

    pthread_mutex_lock(&subject->lock);
    if (!subject->completed && subject->sub_count < 16) {
        SwiftCombineSubscription *slot = &subject->subs[subject->sub_count++];
        slot->combine_id = sid;
        slot->on_value = sink_fn;
        slot->user_ctx = user_ctx;
        slot->active = true;
        if (subject->has_current_value) {
            replay_initial = true;
            initial_val = subject->current_bits;
        }
    }
    pthread_mutex_unlock(&subject->lock);

    canc->subject = subject;
    canc->sub_id = sid;
    canc->cancelled = false;
    if (replay_initial) {
        sink_fn(&initial_val, user_ctx);
    }
    return canc;
}

SC_VISIBLE void sc_combine_send(SwiftCombineSubject *subject, uint64_t value) {
    if (!subject) return;
    SwiftCombineSubscription snapshot[16];
    size_t n = 0;
    pthread_mutex_lock(&subject->lock);
    if (!subject->completed) {
        if (subject->has_current_value) {
            subject->current_bits = value;
        }
        for (size_t i = 0; i < subject->sub_count; ++i) {
            if (subject->subs[i].active) {
                snapshot[n++] = subject->subs[i];
            }
        }
    }
    pthread_mutex_unlock(&subject->lock);

    for (size_t i = 0; i < n; ++i) {
        snapshot[i].on_value(&value, snapshot[i].user_ctx);
    }
}

SC_VISIBLE void sc_combine_cancel(SwiftAnyCancellable *canc) {
    if (!canc || canc->cancelled) return;
    canc->cancelled = true;
    if (canc->subject) {
        pthread_mutex_lock(&canc->subject->lock);
        for (size_t i = 0; i < canc->subject->sub_count; ++i) {
            if (canc->subject->subs[i].combine_id == canc->sub_id) {
                canc->subject->subs[i].active = false;
            }
        }
        pthread_mutex_unlock(&canc->subject->lock);
    }
    if (canc->custom_cancel) {
        canc->custom_cancel(canc->cancel_ctx);
    }
}

/* -------------------------------------------------------------------------
 * 3. Publishers.CombineLatest & CombineLatest3 Descriptors / Initializers
 * ------------------------------------------------------------------------- */
SC_VISIBLE const SwiftContextDescriptor sc_CombineLatest_Mn = {
    .flags = 0x000000D1U, .parent = 0, .name = "CombineLatest", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_CombineLatest_Mn, "_$s7Combine10PublishersO0A6LatestVMn", "$s7Combine10PublishersO0A6LatestVMn");

SC_VISIBLE const SwiftContextDescriptor sc_CombineLatest3_Mn = {
    .flags = 0x000000D1U, .parent = 0, .name = "CombineLatest3", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_CombineLatest3_Mn, "_$s7Combine10PublishersO0A7Latest3VMn", "$s7Combine10PublishersO0A7Latest3VMn");

static const uintptr_t g_combine_latest_meta[2] = { 0x200U, (uintptr_t)&sc_CombineLatest_Mn };
SC_VISIBLE SwiftMetadataResponse sc_CombineLatest_Ma(uintptr_t req, const void *p_a, const void *p_b) {
    (void)req; (void)p_a; (void)p_b;
    SwiftMetadataResponse r = { g_combine_latest_meta, 0 };
    return r;
}
SC_EXPORT_FUNC(sc_CombineLatest_Ma, "_$s7Combine10PublishersO0A6LatestVMa", "$s7Combine10PublishersO0A6LatestVMa");

typedef struct SwiftCombineLatestPair {
    void *a;
    void *b;
} SwiftCombineLatestPair;

SC_VISIBLE SwiftCombineLatestPair sc_CombineLatest_init(void *pub_a, void *pub_b) {
    SwiftCombineLatestPair p = { pub_a, pub_b };
    return p;
}
SC_EXPORT_FUNC(
    sc_CombineLatest_init,
    "_$s7Combine10PublishersO0A6LatestVyAEy_xq_Gx_q_tcfC",
    "$s7Combine10PublishersO0A6LatestVyAEy_xq_Gx_q_tcfC"
);

typedef struct SwiftCombineLatestTriple {
    void *a;
    void *b;
    void *c;
} SwiftCombineLatestTriple;

SC_VISIBLE SwiftCombineLatestTriple sc_CombineLatest3_init(void *pub_a, void *pub_b, void *pub_c) {
    SwiftCombineLatestTriple t = { pub_a, pub_b, pub_c };
    return t;
}
SC_EXPORT_FUNC(
    sc_CombineLatest3_init,
    "_$s7Combine10PublishersO0A7Latest3VyAEy_xq_q0_Gx_q_q0_tcfC",
    "$s7Combine10PublishersO0A7Latest3VyAEy_xq_q0_Gx_q_q0_tcfC"
);

SC_VISIBLE const SwiftProtocolConformanceDescriptor sc_CombineLatest_Publisher_Mc = { 0, 0, 0, 0 };
SC_EXPORT_DATA(
    sc_CombineLatest_Publisher_Mc,
    "_$s7Combine10PublishersO0A6LatestVy_xq_GAA9PublisherAAMc",
    "$s7Combine10PublishersO0A6LatestVy_xq_GAA9PublisherAAMc"
);
