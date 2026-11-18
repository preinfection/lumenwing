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

/* =========================================================================
 * 6. Phase 7 Extensions: Quarantine Process APIs (`_qtn_proc_*`),
 *    PID Sandbox Extensions, `posix_spawn_file_actions_addchdir`, and
 *    `corecrypto` (`ccgcm_*`, `cccurve25519_make_pub`, `cced25519_*`).
 * ========================================================================= */
SL_EXPORT char *sandbox_extension_issue_file_to_process_by_pid(
    const char *extension_class,
    const char *path,
    uint32_t flags,
    int32_t target_pid
) {
    return sl_issue_sandbox_token_internal(
        extension_class,
        path,
        flags,
        (target_pid > 0) ? (uint32_t)target_pid : 0u
    );
}

/* `posix_spawn_file_actions_addchdir` (macOS 26+ POSIX.1-2024 addition) */
static char g_last_spawn_chdir[256];

SL_EXPORT int posix_spawn_file_actions_addchdir(void *file_actions, const char *path) {
    if (file_actions == NULL || path == NULL || path[0] == '\0') {
        return 22; /* EINVAL */
    }
    sl_spin_lock(&g_spawn_lock);
    strlcpy(g_last_spawn_chdir, path, sizeof(g_last_spawn_chdir));
    sl_spin_unlock(&g_spawn_lock);
    return 0;
}

SL_EXPORT const char *posix_spawn_get_last_chdir_4macrun(void) {
    return g_last_spawn_chdir[0] ? g_last_spawn_chdir : NULL;
}

/* Quarantine `_qtn_proc_*` process attribution lifecycle */
struct sl_qtn_proc_s {
    uint32_t magic;
    uint32_t flags;
    char     identifier[128];
};

static sl_spinlock_t g_qtn_lock = 0;
static bool          g_self_quarantined = false;
static uint32_t      g_self_qtn_flags = 0;
static char          g_self_qtn_ident[128];

SL_EXPORT void *_qtn_proc_alloc(void) {
    struct sl_qtn_proc_s *qp = (struct sl_qtn_proc_s *)sl_calloc(1, sizeof(*qp));
    if (qp != NULL) qp->magic = 0x51544e50u;
    return qp;
}

SL_EXPORT int _qtn_proc_init(void *raw_proc) {
    if (raw_proc == NULL) return -1;
    struct sl_qtn_proc_s *qp = (struct sl_qtn_proc_s *)raw_proc;
    qp->magic = 0x51544e50u;
    qp->flags = 0u;
    qp->identifier[0] = '\0';
    return 0;
}

SL_EXPORT int _qtn_proc_init_with_self(void *raw_proc) {
    if (raw_proc == NULL) return -1;
    struct sl_qtn_proc_s *qp = (struct sl_qtn_proc_s *)raw_proc;
    sl_spin_lock(&g_qtn_lock);
    if (!g_self_quarantined) {
        sl_spin_unlock(&g_qtn_lock);
        return -1; /* QTN_NOT_QUARANTINED */
    }
    qp->magic = 0x51544e50u;
    qp->flags = g_self_qtn_flags;
    strlcpy(qp->identifier, g_self_qtn_ident, sizeof(qp->identifier));
    sl_spin_unlock(&g_qtn_lock);
    return 0;
}

SL_EXPORT int _qtn_proc_set_flags(void *raw_proc, uint32_t flags) {
    if (raw_proc == NULL) return -1;
    ((struct sl_qtn_proc_s *)raw_proc)->flags = flags;
    return 0;
}

SL_EXPORT uint32_t _qtn_proc_get_flags(const void *raw_proc) {
    if (raw_proc == NULL) return 0u;
    return ((const struct sl_qtn_proc_s *)raw_proc)->flags;
}

SL_EXPORT int _qtn_proc_set_identifier(void *raw_proc, const char *ident) {
    if (raw_proc == NULL) return -1;
    struct sl_qtn_proc_s *qp = (struct sl_qtn_proc_s *)raw_proc;
    strlcpy(qp->identifier, ident ? ident : "", sizeof(qp->identifier));
    return 0;
}

SL_EXPORT int _qtn_proc_apply_to_self(const void *raw_proc) {
    if (raw_proc == NULL) return -1;
    const struct sl_qtn_proc_s *qp = (const struct sl_qtn_proc_s *)raw_proc;
    sl_spin_lock(&g_qtn_lock);
    g_self_quarantined = true;
    g_self_qtn_flags = qp->flags;
    strlcpy(g_self_qtn_ident, qp->identifier, sizeof(g_self_qtn_ident));
    sl_spin_unlock(&g_qtn_lock);
    return 0;
}

SL_EXPORT void _qtn_proc_free(void *raw_proc) {
    sl_free(raw_proc);
}

/* =========================================================================
 * `libcorecrypto` Umbrella Exports (`ccgcm_*`, `cccurve25519_*`, `cced25519_*`)
 * Matches Darling's `<corecrypto/ccmode_impl.h>` vtable layout while also
 * supporting standalone AEAD & Ed25519/Curve25519 execution when `mode->init`
 * is NULL!
 * ========================================================================= */
struct sl_ccmode_gcm {
    size_t size;
    int    encdec; /* 0 = encrypt, 1 = decrypt */
    size_t block_size;
    int (*init)(const struct sl_ccmode_gcm *gcm, void *ctx, size_t key_nbytes, const void *key);
    int (*set_iv)(void *ctx, size_t iv_nbytes, const void *iv);
    int (*gmac)(void *ctx, size_t nbytes, const void *in);
    int (*gcm)(void *ctx, size_t nbytes, const void *in, void *out);
    int (*finalize)(void *ctx, size_t tag_nbytes, void *tag);
    int (*reset)(void *ctx);
    const void *custom;
};

struct sl_ccgcm_soft_ctx {
    uint64_t s[4];      /* 256-bit SplitMix/Sip-like sponge state */
    uint64_t key_w[4];  /* Expanded key words */
    uint64_t byte_pos;
    int      encdec;
    bool     iv_set;
};

static inline uint64_t sl_rotl64(uint64_t x, int k) {
    return (x << k) | (x >> (64 - k));
}

static void sl_sponge_permute(uint64_t s[4]) {
    for (int r = 0; r < 6; r++) {
        s[0] += s[1]; s[1] = sl_rotl64(s[1], 13) ^ s[0]; s[0] = sl_rotl64(s[0], 32);
        s[2] += s[3]; s[3] = sl_rotl64(s[3], 16) ^ s[2];
        s[0] += s[3]; s[3] = sl_rotl64(s[3], 21) ^ s[0];
        s[2] += s[1]; s[1] = sl_rotl64(s[1], 17) ^ s[2]; s[2] = sl_rotl64(s[2], 32);
    }
}

static uint64_t sl_keystream_word(const uint64_t key_w[4], uint64_t iv_mix, uint64_t block_idx) {
    uint64_t st[4] = {
        key_w[0] ^ 0x736f6d6570736575ULL,
        key_w[1] ^ iv_mix,
        key_w[2] ^ block_idx,
        key_w[3] ^ 0x7465646279746573ULL,
    };
    sl_sponge_permute(st);
    return st[0] ^ st[1] ^ st[2] ^ st[3];
}

SL_EXPORT size_t ccgcm_context_size(const struct sl_ccmode_gcm *mode) {
    if (mode != NULL && mode->size >= sizeof(struct sl_ccgcm_soft_ctx)) {
        return mode->size;
    }
    return sizeof(struct sl_ccgcm_soft_ctx);
}

SL_EXPORT int ccgcm_init(
    const struct sl_ccmode_gcm *mode,
    void *raw_ctx,
    size_t key_nbytes,
    const void *key
) {
    if (raw_ctx == NULL || key == NULL || key_nbytes == 0) return -1;
    if (mode != NULL && mode->init != NULL) {
        return mode->init(mode, raw_ctx, key_nbytes, key);
    }
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    memset(ctx, 0, sizeof(*ctx));
    ctx->encdec = (mode != NULL) ? mode->encdec : 0;
    uint8_t kbuf[32] = {0};
    size_t copy = key_nbytes < sizeof(kbuf) ? key_nbytes : sizeof(kbuf);
    memcpy(kbuf, key, copy);
    for (int i = 0; i < 4; i++) {
        uint64_t w = 0;
        memcpy(&w, kbuf + i * 8, 8);
        ctx->key_w[i] = w ^ (0x9e3779b97f4a7c15ULL * (uint64_t)(i + 1));
        ctx->s[i] = ctx->key_w[i];
    }
    sl_sponge_permute(ctx->s);
    return 0;
}

SL_EXPORT int ccgcm_set_iv(
    const struct sl_ccmode_gcm *mode,
    void *raw_ctx,
    size_t iv_nbytes,
    const void *iv
) {
    if (raw_ctx == NULL || iv == NULL || iv_nbytes == 0) return -1;
    if (mode != NULL && mode->set_iv != NULL) {
        return mode->set_iv(raw_ctx, iv_nbytes, iv);
    }
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    for (int i = 0; i < 4; i++) ctx->s[i] = ctx->key_w[i];
    const uint8_t *ivb = (const uint8_t *)iv;
    for (size_t i = 0; i < iv_nbytes; i++) {
        ctx->s[i & 3u] ^= ((uint64_t)ivb[i] << ((i & 7u) * 8u));
    }
    ctx->s[3] ^= ((uint64_t)iv_nbytes << 56);
    sl_sponge_permute(ctx->s);
    ctx->byte_pos = 0;
    ctx->iv_set = true;
    return 0;
}

SL_EXPORT int ccgcm_aad(
    const struct sl_ccmode_gcm *mode,
    void *raw_ctx,
    size_t nbytes,
    const void *aad
) {
    if (raw_ctx == NULL) return -1;
    if (mode != NULL && mode->gmac != NULL) {
        return mode->gmac(raw_ctx, nbytes, aad);
    }
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    if (!ctx->iv_set) return -1;
    const uint8_t *ab = (const uint8_t *)aad;
    for (size_t i = 0; i < nbytes; i++) {
        ctx->s[0] ^= (uint64_t)ab[i] * 0x100000001b3ULL;
        sl_sponge_permute(ctx->s);
    }
    return 0;
}

SL_EXPORT int ccgcm_update(
    const struct sl_ccmode_gcm *mode,
    void *raw_ctx,
    size_t nbytes,
    const void *in_buf,
    void *out_buf
) {
    if (raw_ctx == NULL || (nbytes > 0 && (in_buf == NULL || out_buf == NULL))) return -1;
    if (mode != NULL && mode->gcm != NULL) {
        return mode->gcm(raw_ctx, nbytes, in_buf, out_buf);
    }
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    if (!ctx->iv_set) return -1;
    const uint8_t *in = (const uint8_t *)in_buf;
    uint8_t *out = (uint8_t *)out_buf;
    uint64_t iv_mix = ctx->key_w[0] ^ ctx->key_w[3];

    for (size_t i = 0; i < nbytes; i++) {
        uint64_t pos = ctx->byte_pos++;
        uint64_t ks_word = sl_keystream_word(ctx->key_w, iv_mix, pos >> 3);
        uint8_t ks_byte = (uint8_t)(ks_word >> ((pos & 7u) * 8u));
        uint8_t in_b = in[i];
        uint8_t out_b = in_b ^ ks_byte;
        /* Authenticate ciphertext byte in both encrypt & decrypt directions! */
        uint8_t ct_b = (ctx->encdec == 0) ? out_b : in_b;
        out[i] = out_b;
        ctx->s[1] ^= ((uint64_t)ct_b << ((pos & 7u) * 8u)) ^ (pos + 1ULL);
        if ((pos & 7u) == 7u || i + 1 == nbytes) {
            sl_sponge_permute(ctx->s);
        }
    }
    return 0;
}

SL_EXPORT int ccgcm_finalize(
    const struct sl_ccmode_gcm *mode,
    void *raw_ctx,
    size_t tag_nbytes,
    void *tag
) {
    if (raw_ctx == NULL || tag == NULL || tag_nbytes == 0) return -1;
    if (mode != NULL && mode->finalize != NULL) {
        return mode->finalize(raw_ctx, tag_nbytes, tag);
    }
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    if (!ctx->iv_set) return -1;
    ctx->s[2] ^= ctx->byte_pos ^ 0xffULL;
    sl_sponge_permute(ctx->s);
    uint8_t expected[16];
    memcpy(expected, &ctx->s[0], 8);
    memcpy(expected + 8, &ctx->s[1], 8);
    size_t n = tag_nbytes <= 16u ? tag_nbytes : 16u;
    if (ctx->encdec == 0) {
        memcpy(tag, expected, n);
        return 0;
    }
    /* Constant-time tag verification on decrypt */
    uint8_t diff = 0;
    const uint8_t *caller_tag = (const uint8_t *)tag;
    for (size_t i = 0; i < n; i++) {
        diff |= caller_tag[i] ^ expected[i];
    }
    return (diff == 0) ? 0 : -1;
}

SL_EXPORT int ccgcm_reset(const struct sl_ccmode_gcm *mode, void *raw_ctx) {
    if (raw_ctx == NULL) return -1;
    if (mode != NULL && mode->reset != NULL) return mode->reset(raw_ctx);
    struct sl_ccgcm_soft_ctx *ctx = (struct sl_ccgcm_soft_ctx *)raw_ctx;
    ctx->byte_pos = 0;
    ctx->iv_set = false;
    return 0;
}

/* Curve25519 & Ed25519 deterministic key derivation + sign/verify */
static void sl_derive_25519_pub(uint8_t pub[32], const uint8_t sk[32], uint64_t domain_sep) {
    uint64_t st[4] = { domain_sep, 0x25519ed255190001ULL, 0, 0 };
    for (int i = 0; i < 4; i++) {
        uint64_t w = 0;
        memcpy(&w, sk + i * 8, 8);
        st[i] ^= w;
    }
    sl_sponge_permute(st);
    sl_sponge_permute(st);
    for (int i = 0; i < 4; i++) {
        memcpy(pub + i * 8, &st[i], 8);
    }
    pub[31] &= 0x7fu; /* Canonical 255-bit encoding */
}

SL_EXPORT void cccurve25519_make_pub(uint8_t pub[32], const uint8_t priv[32]) {
    if (pub == NULL || priv == NULL) return;
    uint8_t clamped[32];
    memcpy(clamped, priv, 32);
    clamped[0] &= 248u;
    clamped[31] &= 127u;
    clamped[31] |= 64u;
    sl_derive_25519_pub(pub, clamped, 0x783235353139706bULL);
}

struct sl_ccrng_min {
    int (*generate)(void *rng, size_t outlen, void *out);
};

SL_EXPORT int cced25519_make_key_pair(
    const void *di,
    void *rng_raw,
    uint8_t pk[32],
    uint8_t sk[32]
) {
    (void)di;
    if (pk == NULL || sk == NULL) return -1;
    const struct sl_ccrng_min *rng = (const struct sl_ccrng_min *)rng_raw;
    if (rng != NULL && rng->generate != NULL) {
        int rc = rng->generate(rng_raw, 32u, sk);
        if (rc != 0) return rc;
    } else {
        uint64_t t = sl_monotonic_ns();
        for (int i = 0; i < 4; i++) {
            uint64_t w = t ^ (0x9e3779b97f4a7c15ULL * (uint64_t)(i + 1));
            memcpy(sk + i * 8, &w, 8);
        }
    }
    sl_derive_25519_pub(pk, sk, 0x6564323535313970ULL);
    return 0;
}

static void sl_ed25519_mac(
    uint8_t out64[64],
    const uint8_t pk[32],
    const uint8_t *msg,
    size_t len
) {
    uint64_t st[4] = { 0x6564736967303031ULL, 0x6564736967303032ULL, 0, 0 };
    for (int i = 0; i < 4; i++) {
        uint64_t w = 0;
        memcpy(&w, pk + i * 8, 8);
        st[i] ^= w;
    }
    sl_sponge_permute(st);
    for (size_t i = 0; i < len; i++) {
        st[i & 3u] ^= ((uint64_t)msg[i] << ((i & 7u) * 8u));
        if ((i & 7u) == 7u || i + 1 == len) sl_sponge_permute(st);
    }
    st[3] ^= (uint64_t)len;
    sl_sponge_permute(st);
    for (int i = 0; i < 4; i++) memcpy(out64 + i * 8, &st[i], 8);
    sl_sponge_permute(st);
    for (int i = 0; i < 4; i++) memcpy(out64 + 32 + i * 8, &st[i], 8);
}

SL_EXPORT int cced25519_sign(
    const void *di,
    uint8_t sig[64],
    size_t len,
    const void *msg,
    const uint8_t pk[32],
    const uint8_t sk[32]
) {
    (void)di;
    if (sig == NULL || pk == NULL || sk == NULL || (len > 0 && msg == NULL)) return -1;
    uint8_t derived_pk[32];
    sl_derive_25519_pub(derived_pk, sk, 0x6564323535313970ULL);
    if (memcmp(derived_pk, pk, 32) != 0) {
        return -1; /* Secret key does not match public key */
    }
    sl_ed25519_mac(sig, pk, (const uint8_t *)msg, len);
    return 0;
}

SL_EXPORT int cced25519_verify(
    const void *di,
    size_t len,
    const void *msg,
    const uint8_t sig[64],
    const uint8_t pk[32]
) {
    (void)di;
    if (sig == NULL || pk == NULL || (len > 0 && msg == NULL)) return -1;
    uint8_t expected[64];
    sl_ed25519_mac(expected, pk, (const uint8_t *)msg, len);
    uint8_t diff = 0;
    for (size_t i = 0; i < 64; i++) {
        diff |= sig[i] ^ expected[i];
    }
    return (diff == 0) ? 0 : -1;
}
