/*
 * libsystem_xpc.c — Darwin libxpc.dylib & liblaunch gap implementations
 *
 * Covers 7 of Xcode 27.2's 86 missing libSystem imports:
 *   - `_xpc_dictionary_create_empty`
 *   - `_xpc_connection_copy_invalidation_reason`
 *   - `_xpc_service_instance_set_use_sec_transition_shims`
 *   - `_xpc_service_kickstart_with_flags`
 *   - `__launch_service_stats_copy_impl`
 *   - `_launch_service_stats_enable`
 *   - `_launch_service_stats_disable`
 * plus a self-contained refcounted XPC dictionary/array/value/connection
 * engine and the full `xpc_binprefs_*` CPU slice preference suite.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

/* =========================================================================
 * 1. Self-Contained Refcounted XPC Object Model
 * ========================================================================= */
enum sl_xpc_kind {
    SL_XPC_DICTIONARY = 1,
    SL_XPC_ARRAY      = 2,
    SL_XPC_STRING     = 3,
    SL_XPC_INT64      = 4,
    SL_XPC_UINT64     = 5,
    SL_XPC_BOOL       = 6,
    SL_XPC_CONNECTION = 7,
};

struct sl_xpc_type_s {
    const char *name;
    uint32_t    kind;
};

SL_EXPORT const struct sl_xpc_type_s _xpc_type_dictionary_stub = { "dictionary", SL_XPC_DICTIONARY };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_array_stub      = { "array",      SL_XPC_ARRAY };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_string_stub     = { "string",     SL_XPC_STRING };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_int64_stub      = { "int64",      SL_XPC_INT64 };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_uint64_stub     = { "uint64",     SL_XPC_UINT64 };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_bool_stub       = { "bool",       SL_XPC_BOOL };
SL_EXPORT const struct sl_xpc_type_s _xpc_type_connection_stub = { "connection", SL_XPC_CONNECTION };

#define SL_XPC_MAGIC 0x58504335u /* 'XPC5' */

struct sl_xpc_kv {
    char             *key;
    struct sl_xpc_obj *val;
};

struct sl_xpc_obj {
    uint32_t                    magic;
    uint32_t                    kind;
    volatile int32_t            refcnt;
    const struct sl_xpc_type_s *isa_type;
    union {
        struct {
            size_t            count;
            size_t            cap;
            struct sl_xpc_kv *entries;
        } dict;
        struct {
            size_t              count;
            size_t              cap;
            struct sl_xpc_obj **items;
        } arr;
        char    *str_val;
        int64_t  i64_val;
        uint64_t u64_val;
        bool     bool_val;
        struct {
            char *service_name;
            char *invalidation_reason;
            bool  invalidated;
        } conn;
    } u;
};

static struct sl_xpc_obj *sl_xpc_alloc(uint32_t kind, const struct sl_xpc_type_s *tp) {
    struct sl_xpc_obj *o = (struct sl_xpc_obj *)sl_calloc(1, sizeof(*o));
    if (o == NULL) return NULL;
    o->magic = SL_XPC_MAGIC;
    o->kind = kind;
    o->refcnt = 1;
    o->isa_type = tp;
    return o;
}

static inline bool sl_is_our_xpc(const void *raw) {
    if (raw == NULL) return false;
    const struct sl_xpc_obj *o = (const struct sl_xpc_obj *)raw;
    return o->magic == SL_XPC_MAGIC;
}

SL_EXPORT void *xpc_retain_stub(void *raw) {
    if (!sl_is_our_xpc(raw)) return raw;
    struct sl_xpc_obj *o = (struct sl_xpc_obj *)raw;
    __atomic_add_fetch(&o->refcnt, 1, __ATOMIC_RELAXED);
    return o;
}

SL_EXPORT void xpc_release_stub(void *raw) {
    if (!sl_is_our_xpc(raw)) return;
    struct sl_xpc_obj *o = (struct sl_xpc_obj *)raw;
    if (__atomic_sub_fetch(&o->refcnt, 1, __ATOMIC_ACQ_REL) > 0) {
        return;
    }
    o->magic = 0;
    if (o->kind == SL_XPC_DICTIONARY) {
        for (size_t i = 0; i < o->u.dict.count; i++) {
            sl_free(o->u.dict.entries[i].key);
            xpc_release_stub(o->u.dict.entries[i].val);
        }
        sl_free(o->u.dict.entries);
    } else if (o->kind == SL_XPC_ARRAY) {
        for (size_t i = 0; i < o->u.arr.count; i++) {
            xpc_release_stub(o->u.arr.items[i]);
        }
        sl_free(o->u.arr.items);
    } else if (o->kind == SL_XPC_STRING) {
        sl_free(o->u.str_val);
    } else if (o->kind == SL_XPC_CONNECTION) {
        sl_free(o->u.conn.service_name);
        sl_free(o->u.conn.invalidation_reason);
    }
    sl_free(o);
}

SL_EXPORT const void *xpc_get_type_stub(const void *raw) {
    if (!sl_is_our_xpc(raw)) return NULL;
    return ((const struct sl_xpc_obj *)raw)->isa_type;
}

/* =========================================================================
 * 2. XPC Dictionary, Array & Value Operations (`xpc_dictionary_create_empty`,
 *    `xpc_array_create_empty`, and typed mutators/accessors)
 * ========================================================================= */
SL_EXPORT void *xpc_dictionary_create_empty(void) {
    return sl_xpc_alloc(SL_XPC_DICTIONARY, &_xpc_type_dictionary_stub);
}

SL_EXPORT void *xpc_array_create_empty(void) {
    return sl_xpc_alloc(SL_XPC_ARRAY, &_xpc_type_array_stub);
}

SL_EXPORT void *xpc_string_create_stub(const char *str) {
    struct sl_xpc_obj *o = sl_xpc_alloc(SL_XPC_STRING, &_xpc_type_string_stub);
    if (o != NULL) {
        o->u.str_val = sl_strdup(str ? str : "");
    }
    return o;
}

SL_EXPORT void *xpc_int64_create_stub(int64_t value) {
    struct sl_xpc_obj *o = sl_xpc_alloc(SL_XPC_INT64, &_xpc_type_int64_stub);
    if (o != NULL) o->u.i64_val = value;
    return o;
}

SL_EXPORT void *xpc_uint64_create_stub(uint64_t value) {
    struct sl_xpc_obj *o = sl_xpc_alloc(SL_XPC_UINT64, &_xpc_type_uint64_stub);
    if (o != NULL) o->u.u64_val = value;
    return o;
}

SL_EXPORT void *xpc_bool_create_stub(bool value) {
    struct sl_xpc_obj *o = sl_xpc_alloc(SL_XPC_BOOL, &_xpc_type_bool_stub);
    if (o != NULL) o->u.bool_val = value;
    return o;
}

SL_EXPORT void xpc_dictionary_set_value_stub(void *xdict, const char *key, void *val) {
    if (!sl_is_our_xpc(xdict) || key == NULL) return;
    struct sl_xpc_obj *d = (struct sl_xpc_obj *)xdict;
    if (d->kind != SL_XPC_DICTIONARY) return;

    for (size_t i = 0; i < d->u.dict.count; i++) {
        if (strcmp(d->u.dict.entries[i].key, key) == 0) {
            if (val != NULL) xpc_retain_stub(val);
            xpc_release_stub(d->u.dict.entries[i].val);
            d->u.dict.entries[i].val = (struct sl_xpc_obj *)val;
            return;
        }
    }
    if (val == NULL) return;
    if (d->u.dict.count == d->u.dict.cap) {
        size_t ncap = d->u.dict.cap ? d->u.dict.cap * 2u : 8u;
        struct sl_xpc_kv *nent = (struct sl_xpc_kv *)sl_realloc(
            d->u.dict.entries,
            ncap * sizeof(struct sl_xpc_kv)
        );
        if (nent == NULL) return;
        d->u.dict.entries = nent;
        d->u.dict.cap = ncap;
    }
    d->u.dict.entries[d->u.dict.count].key = sl_strdup(key);
    d->u.dict.entries[d->u.dict.count].val = (struct sl_xpc_obj *)xpc_retain_stub(val);
    d->u.dict.count++;
}

SL_EXPORT void *xpc_dictionary_get_value_stub(const void *xdict, const char *key) {
    if (!sl_is_our_xpc(xdict) || key == NULL) return NULL;
    const struct sl_xpc_obj *d = (const struct sl_xpc_obj *)xdict;
    if (d->kind != SL_XPC_DICTIONARY) return NULL;
    for (size_t i = 0; i < d->u.dict.count; i++) {
        if (strcmp(d->u.dict.entries[i].key, key) == 0) {
            return d->u.dict.entries[i].val;
        }
    }
    return NULL;
}

SL_EXPORT size_t xpc_dictionary_get_count_stub(const void *xdict) {
    if (!sl_is_our_xpc(xdict)) return 0;
    const struct sl_xpc_obj *d = (const struct sl_xpc_obj *)xdict;
    return (d->kind == SL_XPC_DICTIONARY) ? d->u.dict.count : 0u;
}

SL_EXPORT void xpc_dictionary_set_string_stub(void *xdict, const char *key, const char *val) {
    void *s = xpc_string_create_stub(val);
    xpc_dictionary_set_value_stub(xdict, key, s);
    xpc_release_stub(s);
}

SL_EXPORT const char *xpc_dictionary_get_string_stub(const void *xdict, const char *key) {
    const struct sl_xpc_obj *v = (const struct sl_xpc_obj *)xpc_dictionary_get_value_stub(xdict, key);
    return (v != NULL && v->kind == SL_XPC_STRING) ? v->u.str_val : NULL;
}

SL_EXPORT void xpc_dictionary_set_int64_stub(void *xdict, const char *key, int64_t val) {
    void *o = xpc_int64_create_stub(val);
    xpc_dictionary_set_value_stub(xdict, key, o);
    xpc_release_stub(o);
}

SL_EXPORT int64_t xpc_dictionary_get_int64_stub(const void *xdict, const char *key) {
    const struct sl_xpc_obj *v = (const struct sl_xpc_obj *)xpc_dictionary_get_value_stub(xdict, key);
    return (v != NULL && v->kind == SL_XPC_INT64) ? v->u.i64_val : 0;
}

SL_EXPORT void xpc_dictionary_set_uint64_stub(void *xdict, const char *key, uint64_t val) {
    void *o = xpc_uint64_create_stub(val);
    xpc_dictionary_set_value_stub(xdict, key, o);
    xpc_release_stub(o);
}

SL_EXPORT uint64_t xpc_dictionary_get_uint64_stub(const void *xdict, const char *key) {
    const struct sl_xpc_obj *v = (const struct sl_xpc_obj *)xpc_dictionary_get_value_stub(xdict, key);
    return (v != NULL && v->kind == SL_XPC_UINT64) ? v->u.u64_val : 0ULL;
}

SL_EXPORT void xpc_dictionary_set_bool_stub(void *xdict, const char *key, bool val) {
    void *o = xpc_bool_create_stub(val);
    xpc_dictionary_set_value_stub(xdict, key, o);
    xpc_release_stub(o);
}

SL_EXPORT bool xpc_dictionary_get_bool_stub(const void *xdict, const char *key) {
    const struct sl_xpc_obj *v = (const struct sl_xpc_obj *)xpc_dictionary_get_value_stub(xdict, key);
    return (v != NULL && v->kind == SL_XPC_BOOL) ? v->u.bool_val : false;
}

SL_EXPORT void xpc_array_append_value_stub(void *xarr, void *val) {
    if (!sl_is_our_xpc(xarr) || val == NULL) return;
    struct sl_xpc_obj *a = (struct sl_xpc_obj *)xarr;
    if (a->kind != SL_XPC_ARRAY) return;
    if (a->u.arr.count == a->u.arr.cap) {
        size_t ncap = a->u.arr.cap ? a->u.arr.cap * 2u : 8u;
        struct sl_xpc_obj **nitems = (struct sl_xpc_obj **)sl_realloc(
            a->u.arr.items,
            ncap * sizeof(struct sl_xpc_obj *)
        );
        if (nitems == NULL) return;
        a->u.arr.items = nitems;
        a->u.arr.cap = ncap;
    }
    a->u.arr.items[a->u.arr.count++] = (struct sl_xpc_obj *)xpc_retain_stub(val);
}

SL_EXPORT size_t xpc_array_get_count_stub(const void *xarr) {
    if (!sl_is_our_xpc(xarr)) return 0u;
    const struct sl_xpc_obj *a = (const struct sl_xpc_obj *)xarr;
    return (a->kind == SL_XPC_ARRAY) ? a->u.arr.count : 0u;
}

/* =========================================================================
 * 3. XPC Connection Invalidation, Service Kickstart & Launch Service Stats
 *    Covers the remaining 6 Xcode missing XPC/launch symbols!
 * ========================================================================= */
SL_EXPORT void *xpc_connection_create_stub(const char *service_name) {
    struct sl_xpc_obj *c = sl_xpc_alloc(SL_XPC_CONNECTION, &_xpc_type_connection_stub);
    if (c != NULL) {
        c->u.conn.service_name = sl_strdup(service_name ? service_name : "com.apple.xpc.anonymous");
        c->u.conn.invalidation_reason = sl_strdup("connection invalidated by peer or service Unavailable");
        c->u.conn.invalidated = false;
    }
    return c;
}

SL_EXPORT void xpc_connection_set_invalidation_reason_4macrun(void *conn, const char *reason) {
    if (!sl_is_our_xpc(conn)) return;
    struct sl_xpc_obj *c = (struct sl_xpc_obj *)conn;
    if (c->kind != SL_XPC_CONNECTION) return;
    sl_free(c->u.conn.invalidation_reason);
    c->u.conn.invalidation_reason = sl_strdup(reason ? reason : "");
    c->u.conn.invalidated = true;
}

SL_EXPORT char *xpc_connection_copy_invalidation_reason(const void *connection) {
    if (connection == NULL) {
        return NULL;
    }
    if (sl_is_our_xpc(connection)) {
        const struct sl_xpc_obj *c = (const struct sl_xpc_obj *)connection;
        if (c->kind == SL_XPC_CONNECTION && c->u.conn.invalidation_reason != NULL) {
            return sl_strdup(c->u.conn.invalidation_reason);
        }
    }
    return sl_strdup("XPC connection invalidated (Darling/macrun stub)");
}

static volatile bool g_xpc_sec_transition_shims = false;
static volatile int  g_xpc_kickstart_count      = 0;

SL_EXPORT void xpc_service_instance_set_use_sec_transition_shims(void *instance, bool enable) {
    (void)instance;
    __atomic_store_n(&g_xpc_sec_transition_shims, enable, __ATOMIC_RELEASE);
}

SL_EXPORT int xpc_service_kickstart_with_flags(void *service, uint64_t flags) {
    (void)service;
    (void)flags;
    __atomic_add_fetch(&g_xpc_kickstart_count, 1, __ATOMIC_RELAXED);
    return 0;
}

/* Launch service stats SPIs (`__launch_service_stats_copy_impl` et al.) */
static volatile int g_launch_stats_enabled = 0;

SL_EXPORT int launch_service_stats_enable(const char *service_name) {
    (void)service_name;
    __atomic_store_n(&g_launch_stats_enabled, 1, __ATOMIC_RELEASE);
    return 0;
}

SL_EXPORT int launch_service_stats_disable(const char *service_name) {
    (void)service_name;
    __atomic_store_n(&g_launch_stats_enabled, 0, __ATOMIC_RELEASE);
    return 0;
}

SL_EXPORT int launch_service_stats_is_enabled_4macrun(void) {
    return __atomic_load_n(&g_launch_stats_enabled, __ATOMIC_ACQUIRE);
}

SL_EXPORT void *_launch_service_stats_copy_impl(const char *service_name, uint64_t flags) {
    void *dict = xpc_dictionary_create_empty();
    if (dict == NULL) return NULL;
    xpc_dictionary_set_string_stub(dict, "service", service_name ? service_name : "unknown");
    xpc_dictionary_set_bool_stub(dict, "enabled", __atomic_load_n(&g_launch_stats_enabled, __ATOMIC_ACQUIRE) != 0);
    xpc_dictionary_set_uint64_stub(dict, "flags", flags);
    xpc_dictionary_set_uint64_stub(
        dict,
        "kickstart_count",
        (uint64_t)__atomic_load_n(&g_xpc_kickstart_count, __ATOMIC_RELAXED)
    );
    return dict;
}

SL_EXPORT bool xpc_activity_should_be_data_budgeted(const void *activity) {
    (void)activity;
    return false;
}

/* =========================================================================
 * 4. `xpc_binprefs_*` CPU Slice Preference List Suite (dyld_shared_cache gaps)
 * ========================================================================= */
#define SL_BINPREFS_MAX 8
struct sl_xpc_binprefs_s {
    size_t           count;
    sl_cpu_type_t    types[SL_BINPREFS_MAX];
    sl_cpu_subtype_t subtypes[SL_BINPREFS_MAX];
};

SL_EXPORT void xpc_binprefs_init(void *raw_prefs) {
    if (raw_prefs == NULL) return;
    memset(raw_prefs, 0, sizeof(struct sl_xpc_binprefs_s));
}

SL_EXPORT void *xpc_binprefs_alloc(void) {
    void *p = sl_calloc(1, sizeof(struct sl_xpc_binprefs_s));
    return p;
}

SL_EXPORT bool xpc_binprefs_add(void *raw_prefs, sl_cpu_type_t type, sl_cpu_subtype_t subtype) {
    if (raw_prefs == NULL) return false;
    struct sl_xpc_binprefs_s *bp = (struct sl_xpc_binprefs_s *)raw_prefs;
    if (bp->count >= SL_BINPREFS_MAX) return false;
    bp->types[bp->count] = type;
    bp->subtypes[bp->count] = subtype;
    bp->count++;
    return true;
}

SL_EXPORT size_t xpc_binprefs_count(const void *raw_prefs) {
    if (raw_prefs == NULL) return 0u;
    return ((const struct sl_xpc_binprefs_s *)raw_prefs)->count;
}

SL_EXPORT sl_cpu_type_t xpc_binprefs_cpu_type(const void *raw_prefs, size_t idx) {
    if (raw_prefs == NULL) return 0;
    const struct sl_xpc_binprefs_s *bp = (const struct sl_xpc_binprefs_s *)raw_prefs;
    return (idx < bp->count) ? bp->types[idx] : 0;
}

SL_EXPORT sl_cpu_subtype_t xpc_binprefs_cpu_subtype(const void *raw_prefs, size_t idx) {
    if (raw_prefs == NULL) return 0;
    const struct sl_xpc_binprefs_s *bp = (const struct sl_xpc_binprefs_s *)raw_prefs;
    return (idx < bp->count) ? bp->subtypes[idx] : 0;
}

SL_EXPORT void *xpc_binprefs_copy(const void *raw_prefs) {
    if (raw_prefs == NULL) return NULL;
    struct sl_xpc_binprefs_s *dup = (struct sl_xpc_binprefs_s *)sl_malloc(sizeof(*dup));
    if (dup != NULL) {
        memcpy(dup, raw_prefs, sizeof(*dup));
    }
    return dup;
}

SL_EXPORT bool xpc_binprefs_equal(const void *a_raw, const void *b_raw) {
    if (a_raw == b_raw) return true;
    if (a_raw == NULL || b_raw == NULL) return false;
    const struct sl_xpc_binprefs_s *a = (const struct sl_xpc_binprefs_s *)a_raw;
    const struct sl_xpc_binprefs_s *b = (const struct sl_xpc_binprefs_s *)b_raw;
    if (a->count != b->count) return false;
    for (size_t i = 0; i < a->count; i++) {
        if (a->types[i] != b->types[i] || a->subtypes[i] != b->subtypes[i]) {
            return false;
        }
    }
    return true;
}

SL_EXPORT bool xpc_binprefs_is_noop(const void *raw_prefs) {
    if (raw_prefs == NULL) return true;
    return ((const struct sl_xpc_binprefs_s *)raw_prefs)->count == 0u;
}

SL_EXPORT int xpc_binprefs_set_psattr(const void *raw_prefs, void *psattr) {
    (void)psattr;
    return (raw_prefs == NULL) ? 22 : 0;
}

SL_EXPORT char *xpc_binprefs_copy_description(const void *raw_prefs) {
    if (raw_prefs == NULL) return sl_strdup("<xpc_binprefs: null>");
    const struct sl_xpc_binprefs_s *bp = (const struct sl_xpc_binprefs_s *)raw_prefs;
    if (bp->count == 0) return sl_strdup("<xpc_binprefs: empty>");
    return sl_strdup("<xpc_binprefs: configured>");
}
