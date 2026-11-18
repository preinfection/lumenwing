/*
 * libsystem_voucher.c — Darwin ContainerManager, Sandbox Extensions,
 *                       Responsibility, Spawn Sec-Transition, and Voucher APIs.
 *
 * Covers 20 of Xcode 27.2's 86 missing libSystem imports:
 *   - `_CONTAINER_PERSONA_PRIMARY` + 12 `_container_*` query/result/error APIs
 *   - 4 `_sandbox_extension_*` token issuance, verification & handle lifecycle APIs
 *   - 2 `_responsibility_*` process attribution APIs
 *   - 1 `_posix_spawnattr_set_use_sec_transition_shims_np`
 * plus 11 modern Darwin `voucher_*` activity & persona voucher SPIs.
 */

#define _GNU_SOURCE
#include "libsystem_stub.h"

/* External helper from libsystem_xpc.c to inspect XPC string/array identifiers */
extern const void *xpc_get_type_stub(const void *raw);

/* =========================================================================
 * 1. FNV-1a Token Signing & Hex Formatting Helpers (No <stdio.h> dependency)
 * ========================================================================= */
static uint64_t sl_fnv1a64(const char *s, uint64_t seed) {
    uint64_t h = seed ? seed : 0xcbf29ce484222325ULL;
    if (s == NULL) return h;
    while (*s != '\0') {
        h ^= (uint8_t)(*s++);
        h *= 0x100000001b3ULL;
    }
    return h;
}

static void sl_u64_to_hex16(uint64_t val, char out[17]) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 15; i >= 0; i--) {
        out[i] = hex[val & 0xfu];
        val >>= 4;
    }
    out[16] = '\0';
}

/* =========================================================================
 * 2. Darwin Sandbox Extensions (`_sandbox_extension_*` — 4 Xcode symbols)
 * ========================================================================= */
#define SL_SBX_TABLE_CAP 128
struct sl_sbx_slot {
    bool     active;
    int64_t  handle;
    uint64_t sig;
    char     ext_class[64];
    char     path[256];
};

static sl_spinlock_t      g_sbx_lock = 0;
static int64_t            g_sbx_next_handle = 100;
static struct sl_sbx_slot g_sbx_table[SL_SBX_TABLE_CAP];

static char *sl_issue_sandbox_token_internal(
    const char *extension_class,
    const char *path,
    uint32_t flags,
    uint32_t target_pid
) {
    if (extension_class == NULL || path == NULL || path[0] == '\0') {
        return NULL;
    }
    uint64_t sig = sl_fnv1a64(extension_class, 0xcbf29ce484222325ULL);
    sig = sl_fnv1a64(":", sig);
    sig = sl_fnv1a64(path, sig);
    sig ^= ((uint64_t)flags << 32) | (uint64_t)target_pid;

    char sig_hex[17];
    char flg_hex[17];
    sl_u64_to_hex16(sig, sig_hex);
    sl_u64_to_hex16(((uint64_t)flags << 32) | (uint64_t)target_pid, flg_hex);

    size_t clen = strlen(extension_class);
    size_t plen = strlen(path);
    /* Format: "<16-hex-sig>;<16-hex-meta>;<extension_class>;<path>" */
    size_t total = 16u + 1u + 16u + 1u + clen + 1u + plen + 1u;
    char *tok = (char *)sl_malloc(total);
    if (tok == NULL) return NULL;

    size_t pos = 0;
    memcpy(tok + pos, sig_hex, 16); pos += 16;
    tok[pos++] = ';';
    memcpy(tok + pos, flg_hex, 16); pos += 16;
    tok[pos++] = ';';
    memcpy(tok + pos, extension_class, clen); pos += clen;
    tok[pos++] = ';';
    memcpy(tok + pos, path, plen); pos += plen;
    tok[pos] = '\0';
    return tok;
}

SL_EXPORT char *sandbox_extension_issue_file(
    const char *extension_class,
    const char *path,
    uint32_t flags
) {
    return sl_issue_sandbox_token_internal(extension_class, path, flags, 0u);
}

SL_EXPORT char *sandbox_extension_issue_file_to_process(
    const char *extension_class,
    const char *path,
    uint32_t flags,
    const void *audit_token_ptr
) {
    uint32_t pid = 0u;
    if (audit_token_ptr != NULL) {
        /* Darwin audit_token_t word[5] holds the target PID */
        const uint32_t *words = (const uint32_t *)audit_token_ptr;
        pid = words[5];
    }
    return sl_issue_sandbox_token_internal(extension_class, path, flags, pid);
}

static bool sl_parse_hex16(const char *s, uint64_t *out) {
    uint64_t v = 0;
    for (int i = 0; i < 16; i++) {
        char c = s[i];
        uint64_t d;
        if (c >= '0' && c <= '9') d = (uint64_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint64_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint64_t)(c - 'A' + 10);
        else return false;
        v = (v << 4) | d;
    }
    *out = v;
    return true;
}

SL_EXPORT int64_t sandbox_extension_consume(const char *extension_token) {
    if (extension_token == NULL || strlen(extension_token) < 36) {
        return -1;
    }
    if (extension_token[16] != ';' || extension_token[33] != ';') {
        return -1;
    }
    uint64_t claimed_sig = 0;
    uint64_t meta = 0;
    if (!sl_parse_hex16(extension_token, &claimed_sig) ||
        !sl_parse_hex16(extension_token + 17, &meta)) {
        return -1;
    }
    const char *cls_start = extension_token + 34;
    const char *sep = strchr(cls_start, ';');
    if (sep == NULL || sep == cls_start || sep[1] == '\0') {
        return -1;
    }
    char ext_cls[64];
    size_t clen = (size_t)(sep - cls_start);
    if (clen >= sizeof(ext_cls)) clen = sizeof(ext_cls) - 1;
    memcpy(ext_cls, cls_start, clen);
    ext_cls[clen] = '\0';
    const char *path = sep + 1;

    uint64_t expected_sig = sl_fnv1a64(ext_cls, 0xcbf29ce484222325ULL);
    expected_sig = sl_fnv1a64(":", expected_sig);
    expected_sig = sl_fnv1a64(path, expected_sig);
    expected_sig ^= meta;
    if (claimed_sig != expected_sig) {
        return -1;
    }

    sl_spin_lock(&g_sbx_lock);
    int slot_idx = -1;
    for (int i = 0; i < SL_SBX_TABLE_CAP; i++) {
        if (!g_sbx_table[i].active) {
            slot_idx = i;
            break;
        }
    }
    if (slot_idx < 0) {
        sl_spin_unlock(&g_sbx_lock);
        return -1;
    }
    int64_t handle = ++g_sbx_next_handle;
    g_sbx_table[slot_idx].active = true;
    g_sbx_table[slot_idx].handle = handle;
    g_sbx_table[slot_idx].sig = claimed_sig;
    strlcpy(g_sbx_table[slot_idx].ext_class, ext_cls, sizeof(g_sbx_table[slot_idx].ext_class));
    strlcpy(g_sbx_table[slot_idx].path, path, sizeof(g_sbx_table[slot_idx].path));
    sl_spin_unlock(&g_sbx_lock);
    return handle;
}

SL_EXPORT int sandbox_extension_release(int64_t extension_handle) {
    if (extension_handle <= 0) {
        return -1;
    }
    sl_spin_lock(&g_sbx_lock);
    for (int i = 0; i < SL_SBX_TABLE_CAP; i++) {
        if (g_sbx_table[i].active && g_sbx_table[i].handle == extension_handle) {
            g_sbx_table[i].active = false;
            g_sbx_table[i].handle = 0;
            sl_spin_unlock(&g_sbx_lock);
            return 0;
        }
    }
    sl_spin_unlock(&g_sbx_lock);
    return -1;
}

/* =========================================================================
 * 3. ContainerManager (`_CONTAINER_PERSONA_PRIMARY` + 12 `_container_*` APIs)
 * ========================================================================= */
SL_EXPORT const char *CONTAINER_PERSONA_PRIMARY = "__DEFAULT_PERSONA_PRIMARY__";

struct sl_container_error_s {
    int32_t code;
    char    message[256];
};

struct sl_container_object_s {
    uint64_t container_class;
    char     identifier[128];
    char     persona[64];
    char     path[384];
};

struct sl_container_query_s {
    uint64_t                      container_class;
    uint64_t                      op_flags;
    uint32_t                      platform;
    char                          identifier[128];
    char                          persona[64];
    struct sl_container_object_s *cached_result;
    struct sl_container_error_s  *last_error;
};

/* Mirror minimal prefix of sl_xpc_obj from libsystem_xpc.c to extract XPC strings/arrays */
struct sl_xpc_peek {
    uint32_t magic;
    uint32_t kind;
    int32_t  refcnt;
    const void *isa_type;
    union {
        struct {
            size_t count;
            size_t cap;
            struct sl_xpc_peek **items;
        } arr;
        char *str_val;
    } u;
};

static void sl_set_container_error(struct sl_container_query_s *q, int32_t code, const char *msg) {
    if (q == NULL) return;
    if (q->last_error == NULL) {
        q->last_error = (struct sl_container_error_s *)sl_calloc(1, sizeof(*q->last_error));
    }
    if (q->last_error != NULL) {
        q->last_error->code = code;
        strlcpy(q->last_error->message, msg ? msg : "container error", sizeof(q->last_error->message));
    }
}

SL_EXPORT void *container_query_create(void) {
    struct sl_container_query_s *q =
        (struct sl_container_query_s *)sl_calloc(1, sizeof(*q));
    if (q != NULL) {
        q->container_class = 2ULL; /* CONTAINER_CLASS_APPLICATION */
        q->platform = 1u;          /* PLATFORM_MACOS */
        strlcpy(q->identifier, "com.apple.default.container", sizeof(q->identifier));
        strlcpy(q->persona, CONTAINER_PERSONA_PRIMARY, sizeof(q->persona));
    }
    return q;
}

SL_EXPORT void container_query_free(void *raw_query) {
    if (raw_query == NULL) return;
    struct sl_container_query_s *q = (struct sl_container_query_s *)raw_query;
    sl_free(q->cached_result);
    sl_free(q->last_error);
    sl_free(q);
}

SL_EXPORT void container_query_set_class(void *raw_query, uint64_t container_class) {
    if (raw_query == NULL) return;
    ((struct sl_container_query_s *)raw_query)->container_class = container_class;
}

SL_EXPORT void container_query_set_identifiers(void *raw_query, const void *identifiers) {
    if (raw_query == NULL) return;
    struct sl_container_query_s *q = (struct sl_container_query_s *)raw_query;
    if (identifiers == NULL) {
        q->identifier[0] = '\0';
        return;
    }
    const struct sl_xpc_peek *xp = (const struct sl_xpc_peek *)identifiers;
    if (xp->magic == 0x58504335u) {
        if (xp->kind == 3u && xp->u.str_val != NULL) { /* SL_XPC_STRING */
            strlcpy(q->identifier, xp->u.str_val, sizeof(q->identifier));
            return;
        }
        if (xp->kind == 2u && xp->u.arr.count > 0 && xp->u.arr.items[0] != NULL) { /* SL_XPC_ARRAY */
            const struct sl_xpc_peek *first = xp->u.arr.items[0];
            if (first->magic == 0x58504335u && first->kind == 3u && first->u.str_val != NULL) {
                strlcpy(q->identifier, first->u.str_val, sizeof(q->identifier));
                return;
            }
        }
        q->identifier[0] = '\0';
        return;
    }
    /* Plain C string fallback */
    strlcpy(q->identifier, (const char *)identifiers, sizeof(q->identifier));
}

SL_EXPORT void container_query_set_persona_unique_string(void *raw_query, const char *persona) {
    if (raw_query == NULL) return;
    struct sl_container_query_s *q = (struct sl_container_query_s *)raw_query;
    strlcpy(q->persona, persona ? persona : CONTAINER_PERSONA_PRIMARY, sizeof(q->persona));
}

SL_EXPORT void container_query_operation_set_flags(void *raw_query, uint64_t flags) {
    if (raw_query == NULL) return;
    ((struct sl_container_query_s *)raw_query)->op_flags = flags;
}

SL_EXPORT void container_query_operation_set_platform(void *raw_query, uint32_t platform) {
    if (raw_query == NULL) return;
    ((struct sl_container_query_s *)raw_query)->platform = platform;
}

SL_EXPORT void *container_query_get_single_result(void *raw_query) {
    if (raw_query == NULL) return NULL;
    struct sl_container_query_s *q = (struct sl_container_query_s *)raw_query;
    if (q->identifier[0] == '\0' || q->container_class == 0ULL) {
        sl_set_container_error(q, 21, "CONTAINER_ERROR_NOT_FOUND: empty identifier or invalid class");
        return NULL;
    }
    sl_free(q->cached_result);
    q->cached_result = (struct sl_container_object_s *)sl_calloc(1, sizeof(*q->cached_result));
    if (q->cached_result == NULL) {
        sl_set_container_error(q, 12, "CONTAINER_ERROR_OUT_OF_MEMORY");
        return NULL;
    }
    q->cached_result->container_class = q->container_class;
    strlcpy(q->cached_result->identifier, q->identifier, sizeof(q->cached_result->identifier));
    strlcpy(q->cached_result->persona, q->persona, sizeof(q->cached_result->persona));

    const char *prefix = "/Users/Shared/Containers/Data/Application/";
    if (q->container_class == 7ULL) {
        prefix = "/Users/Shared/Containers/Shared/AppGroup/";
    } else if (q->container_class == 4ULL) {
        prefix = "/Users/Shared/Containers/Data/PluginKitPlugin/";
    } else if (q->container_class == 12ULL) {
        prefix = "/Users/Shared/Containers/Shared/SystemGroup/";
    }
    strlcpy(q->cached_result->path, prefix, sizeof(q->cached_result->path));
    strlcat(q->cached_result->path, q->identifier, sizeof(q->cached_result->path));
    return q->cached_result;
}

SL_EXPORT void *container_query_get_last_error(const void *raw_query) {
    if (raw_query == NULL) return NULL;
    return ((const struct sl_container_query_s *)raw_query)->last_error;
}

SL_EXPORT const char *container_get_path(const void *raw_container) {
    if (raw_container == NULL) return NULL;
    const struct sl_container_object_s *c = (const struct sl_container_object_s *)raw_container;
    return c->path[0] ? c->path : NULL;
}

SL_EXPORT char *container_copy_sandbox_token(const void *raw_container) {
    if (raw_container == NULL) return NULL;
    const struct sl_container_object_s *c = (const struct sl_container_object_s *)raw_container;
    if (c->path[0] == '\0') return NULL;
    return sandbox_extension_issue_file("com.apple.app-sandbox.read-write", c->path, 0u);
}

SL_EXPORT char *container_error_copy_unlocalized_description(const void *raw_error) {
    if (raw_error == NULL) {
        return sl_strdup("CONTAINER_ERROR_NONE");
    }
    const struct sl_container_error_s *e = (const struct sl_container_error_s *)raw_error;
    return sl_strdup(e->message[0] ? e->message : "CONTAINER_ERROR_UNKNOWN");
}

/* =========================================================================
 * 4. Process Responsibility & Spawn Sec-Transition Shims (3 Xcode symbols)
 * ========================================================================= */
static sl_spinlock_t g_spawn_lock = 0;
static const void   *g_last_disclaimed_attr = NULL;
static int           g_last_disclaim_val = 0;
static uint32_t      g_last_sec_shim_flags = 0;

SL_EXPORT int responsibility_get_responsible_for_pid(
    int32_t pid,
    int32_t *responsible_pid_out,
    sl_uuid_t unique_id_out,
    size_t *path_len_inout,
    char *path_buf
) {
    int32_t rpid = (pid > 0) ? pid : sl_pid();
    if (responsible_pid_out != NULL) {
        *responsible_pid_out = rpid;
    }
    if (unique_id_out != NULL) {
        memset(unique_id_out, 0, 16);
        unique_id_out[0] = 0x52;
        unique_id_out[1] = 0x50;
        unique_id_out[15] = (uint8_t)(rpid & 0xff);
    }
    const char *exe = "/Applications/Xcode.app/Contents/MacOS/Xcode";
    size_t req = strlen(exe) + 1;
    if (path_len_inout != NULL) {
        size_t avail = *path_len_inout;
        *path_len_inout = req;
        if (path_buf != NULL && avail > 0) {
            strlcpy(path_buf, exe, avail);
        }
    }
    return 0;
}

SL_EXPORT int responsibility_spawnattrs_setdisclaim(void *attr, int disclaim) {
    if (attr == NULL) return 22; /* EINVAL */
    sl_spin_lock(&g_spawn_lock);
    g_last_disclaimed_attr = attr;
    g_last_disclaim_val = disclaim;
    sl_spin_unlock(&g_spawn_lock);
    return 0;
}

SL_EXPORT int posix_spawnattr_set_use_sec_transition_shims_np(void *attr, uint32_t flags) {
    if (attr == NULL) return 22; /* EINVAL */
    sl_spin_lock(&g_spawn_lock);
    g_last_sec_shim_flags = flags;
    sl_spin_unlock(&g_spawn_lock);
    return 0;
}

/* =========================================================================
 * 5. Darwin Voucher & Activity Tracing SPIs (11 dyld_shared_cache symbols)
 * ========================================================================= */
struct sl_voucher_s {
    uint64_t       activity_id;
    uint32_t       persona_id;
    sl_mach_port_t mach_voucher;
    size_t         data_len;
    uint8_t        data[128];
};

static volatile uint64_t g_next_activity_id = 0x8000000000000100ULL;
static volatile uint64_t g_activity_trace_events = 0;

SL_EXPORT uint64_t voucher_activity_id_allocate(uint64_t flags) {
    (void)flags;
    return __atomic_add_fetch(&g_next_activity_id, 16ULL, __ATOMIC_RELAXED);
}

SL_EXPORT void *voucher_activity_create_with_data(
    uint64_t trace_id,
    void *base_voucher,
    uint64_t flags,
    const uint8_t *pubdata,
    size_t pubdata_len
) {
    (void)trace_id;
    (void)base_voucher;
    struct sl_voucher_s *v = (struct sl_voucher_s *)sl_calloc(1, sizeof(*v));
    if (v == NULL) return NULL;
    v->activity_id = voucher_activity_id_allocate(flags);
    v->persona_id = 501u;
    if (pubdata != NULL && pubdata_len > 0) {
        size_t copy = pubdata_len < sizeof(v->data) ? pubdata_len : sizeof(v->data);
        memcpy(v->data, pubdata, copy);
        v->data_len = copy;
    }
    return v;
}

SL_EXPORT void *voucher_activity_create_with_data_2(
    uint64_t trace_id,
    void *base_voucher,
    uint64_t flags,
    const uint8_t *pubdata,
    size_t pubdata_len,
    bool *created_new_out
) {
    if (created_new_out != NULL) *created_new_out = true;
    return voucher_activity_create_with_data(trace_id, base_voucher, flags, pubdata, pubdata_len);
}

SL_EXPORT uint64_t voucher_activity_get_logging_preferences(void) {
    return 0ULL;
}

SL_EXPORT uint64_t voucher_activity_get_logging_preferences_with_port(sl_mach_port_t port) {
    (void)port;
    return 0ULL;
}

SL_EXPORT bool voucher_activity_should_send_strings(void) {
    return true;
}

SL_EXPORT void voucher_activity_trace_v_2(
    uint64_t activity_id,
    uint64_t trace_id,
    uint64_t timestamp,
    const void *pubdata,
    size_t pubdata_len,
    const void *privdata,
    size_t privdata_len
) {
    (void)activity_id;
    (void)trace_id;
    (void)timestamp;
    (void)pubdata;
    (void)pubdata_len;
    (void)privdata;
    (void)privdata_len;
    __atomic_add_fetch(&g_activity_trace_events, 1ULL, __ATOMIC_RELAXED);
}

SL_EXPORT void *voucher_copy_with_persona_mach_voucher_and_error(
    sl_mach_port_t persona_mach_voucher,
    int *err_out
) {
    struct sl_voucher_s *v = (struct sl_voucher_s *)sl_calloc(1, sizeof(*v));
    if (v == NULL) {
        if (err_out != NULL) *err_out = 12;
        return NULL;
    }
    v->activity_id = voucher_activity_id_allocate(0ULL);
    v->persona_id = 501u;
    v->mach_voucher = persona_mach_voucher;
    if (err_out != NULL) *err_out = 0;
    return v;
}

SL_EXPORT void voucher_kvoucher_debug(int op, sl_mach_port_t target, void *buf, size_t *size_inout) {
    (void)op;
    (void)target;
    if (buf != NULL && size_inout != NULL && *size_inout > 0) {
        memset(buf, 0, *size_inout);
    }
    if (size_inout != NULL) {
        *size_inout = 0u;
    }
}

/* Clears MACH_MSGH_BITS_VOUCHER_MASK (0x001f0000) and msgh_voucher_port at offset 16 */
struct sl_mach_msg_hdr_min {
    uint32_t msgh_bits;
    uint32_t msgh_size;
    uint32_t msgh_remote_port;
    uint32_t msgh_local_port;
    uint32_t msgh_voucher_port;
    int32_t  msgh_id;
};

SL_EXPORT void voucher_mach_msg_clear(void *mach_msg_hdr) {
    if (mach_msg_hdr == NULL) return;
    struct sl_mach_msg_hdr_min *mh = (struct sl_mach_msg_hdr_min *)mach_msg_hdr;
    mh->msgh_bits &= ~0x001f0000u;
    mh->msgh_voucher_port = 0u;
}

SL_EXPORT bool voucher_process_can_use_arbitrary_personas(void) {
    return false;
}
