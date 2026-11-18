/*
 * additions.c — Network.framework C runtime & Swift resilient overlay for macrun / Darling
 *
 * Provides stateful, reference-counted implementations of Network.framework's C API
 * (nw_object, nw_array, nw_frame, nw_endpoint, nw_interface, nw_parameters,
 * nw_protocol_definition/options/metadata/stack, nw_context, nw_content_context,
 * nw_framer, nw_path, nw_path_monitor, nw_error, nw_connection, nw_listener,
 * nw_data_transfer_report, nw_browse_descriptor, nw_browser) and the Swift
 * Network overlay imported by Xcode 27.2.
 */

#include "network_additions.h"

#if !defined(NW_STANDALONE_MACHO)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#endif

/* =========================================================================
 * Section 1: Freestanding / Hosted Memory, String & Logging Primitives
 * ========================================================================= */

static volatile uint64_t g_nw_log_count = 0;

#if defined(NW_STANDALONE_MACHO)

static uint8_t  g_nw_arena[2 * 1024 * 1024] __attribute__((aligned(16)));
static uint64_t g_nw_arena_off = 0;

static void *nw_memset(void *dst, int c, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0; i < n; i++) {
        p[i] = (uint8_t)c;
        __asm__ volatile("" ::: "memory");
    }
    return dst;
}

static void *nw_memcpy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; i++) {
        d[i] = s[i];
        __asm__ volatile("" ::: "memory");
    }
    return dst;
}

static size_t nw_strlen(const char *s) {
    if (!s) return 0;
    size_t n = 0;
    while (s[n] != '\0') n++;
    return n;
}

static int nw_strcmp(const char *a, const char *b) {
    if (a == b) return 0;
    if (!a) return -1;
    if (!b) return 1;
    while (*a && (*a == *b)) {
        a++;
        b++;
    }
    return (int)(uint8_t)(*a) - (int)(uint8_t)(*b);
}

static void *nw_zalloc(size_t size) {
    size_t aligned = (size + 15u) & ~(size_t)15u;
    if (aligned == 0) aligned = 16u;
    uint64_t off = __atomic_fetch_add(&g_nw_arena_off, (uint64_t)aligned, __ATOMIC_RELAXED);
    if (off + aligned > sizeof(g_nw_arena)) {
        return NULL;
    }
    void *ptr = &g_nw_arena[off];
    nw_memset(ptr, 0, aligned);
    return ptr;
}

static void nw_free_mem(void *ptr) {
    (void)ptr;
}

static void nw_log_msg(const char *api, const char *detail) {
    (void)api;
    (void)detail;
    __atomic_fetch_add(&g_nw_log_count, 1, __ATOMIC_RELAXED);
}

#else /* Hosted build */

static int g_nw_log_enabled = -1;

static void *nw_memset(void *dst, int c, size_t n) { return memset(dst, c, n); }
static void *nw_memcpy(void *dst, const void *src, size_t n) { return memcpy(dst, src, n); }
static size_t nw_strlen(const char *s) { return s ? strlen(s) : 0; }
static int nw_strcmp(const char *a, const char *b) {
    if (a == b) return 0;
    if (!a) return -1;
    if (!b) return 1;
    return strcmp(a, b);
}

static void *nw_zalloc(size_t size) {
    return calloc(1, size ? size : 1);
}

static void nw_free_mem(void *ptr) {
    free(ptr);
}

static void nw_log_msg(const char *api, const char *detail) {
    __atomic_fetch_add(&g_nw_log_count, 1, __ATOMIC_RELAXED);
    if (g_nw_log_enabled < 0) {
        const char *env = getenv("MACRUN_NW_LOG");
        g_nw_log_enabled = (env && env[0] != '\0' && env[0] != '0') ? 1 : 0;
    }
    if (g_nw_log_enabled) {
        fprintf(stderr, "[Network.framework] %s(%s)\n", api ? api : "nw", detail ? detail : "");
    }
}

#endif

static void nw_strlcpy(char *dst, const char *src, size_t cap) {
    if (!dst || cap == 0) return;
    if (!src) {
        dst[0] = '\0';
        return;
    }
    size_t i = 0;
    while (i + 1 < cap && src[i] != '\0') {
        dst[i] = src[i];
        i++;
    }
    dst[i] = '\0';
}

static char *nw_strdup_heap(const char *src) {
    if (!src) return NULL;
    size_t len = nw_strlen(src);
    char *copy = (char *)nw_zalloc(len + 1);
    if (copy) {
        nw_memcpy(copy, src, len + 1);
    }
    return copy;
}

static size_t nw_u32_to_dec(uint32_t val, char *buf, size_t cap) {
    if (!buf || cap == 0) return 0;
    char tmp[16];
    size_t n = 0;
    if (val == 0) {
        tmp[n++] = '0';
    } else {
        while (val > 0 && n < sizeof(tmp)) {
            tmp[n++] = (char)('0' + (val % 10u));
            val /= 10u;
        }
    }
    size_t out = 0;
    while (n > 0 && out + 1 < cap) {
        buf[out++] = tmp[--n];
    }
    buf[out] = '\0';
    return out;
}

static uint16_t nw_parse_port_str(const char *port_str) {
    if (!port_str || port_str[0] == '\0') return 0;
    if (nw_strcmp(port_str, "http") == 0) return 80;
    if (nw_strcmp(port_str, "https") == 0) return 443;
    if (nw_strcmp(port_str, "ssh") == 0) return 22;
    if (nw_strcmp(port_str, "dns") == 0 || nw_strcmp(port_str, "domain") == 0) return 53;
    uint32_t acc = 0;
    for (size_t i = 0; port_str[i] != '\0'; i++) {
        char c = port_str[i];
        if (c < '0' || c > '9') return 0;
        acc = acc * 10u + (uint32_t)(c - '0');
        if (acc > 65535u) return 0;
    }
    return (uint16_t)acc;
}

/* =========================================================================
 * Section 2: Base Reference-Counted nw_object Runtime
 * ========================================================================= */

#define NW_OBJ_MAGIC 0x4E574F42u /* 'NWOB' */

typedef enum {
    NW_KIND_GENERIC          = 1,
    NW_KIND_ARRAY            = 2,
    NW_KIND_FRAME            = 3,
    NW_KIND_ENDPOINT         = 4,
    NW_KIND_INTERFACE        = 5,
    NW_KIND_PROTOCOL_DEF     = 6,
    NW_KIND_PROTOCOL_OPTS    = 7,
    NW_KIND_PROTOCOL_META    = 8,
    NW_KIND_PROTOCOL_STACK   = 9,
    NW_KIND_CONTEXT          = 10,
    NW_KIND_PARAMETERS       = 11,
    NW_KIND_CONTENT_CONTEXT  = 12,
    NW_KIND_FRAMER           = 13,
    NW_KIND_FRAMER_MESSAGE   = 14,
    NW_KIND_PATH             = 15,
    NW_KIND_PATH_MONITOR     = 16,
    NW_KIND_ERROR            = 17,
    NW_KIND_CONNECTION       = 18,
    NW_KIND_TRANSFER_REPORT  = 19,
    NW_KIND_LISTENER         = 20,
    NW_KIND_BROWSE_DESC      = 21,
    NW_KIND_BROWSER          = 22,
} nw_obj_kind_t;

typedef void (*nw_obj_dtor_fn)(void *obj);

typedef struct nw_obj_hdr {
    uint32_t       magic;
    uint16_t       kind;
    uint16_t       immortal;
    uint32_t       refcount;
    uint32_t       reserved;
    nw_obj_dtor_fn dtor;
} nw_obj_hdr_t;

struct nw_object_s {
    nw_obj_hdr_t hdr;
};

static void *nw_obj_alloc(nw_obj_kind_t kind, size_t size, nw_obj_dtor_fn dtor) {
    if (size < sizeof(nw_obj_hdr_t)) {
        size = sizeof(nw_obj_hdr_t);
    }
    nw_obj_hdr_t *hdr = (nw_obj_hdr_t *)nw_zalloc(size);
    if (!hdr) return NULL;
    hdr->magic    = NW_OBJ_MAGIC;
    hdr->kind     = (uint16_t)kind;
    hdr->immortal = 0;
    hdr->refcount = 1;
    hdr->dtor     = dtor;
    return hdr;
}

static bool nw_obj_is_valid(const void *obj, nw_obj_kind_t expected_kind) {
    if (!obj || (uintptr_t)obj < 0x1000u) return false;
    const nw_obj_hdr_t *hdr = (const nw_obj_hdr_t *)obj;
    if (hdr->magic != NW_OBJ_MAGIC) return false;
    if (expected_kind != 0 && hdr->kind != (uint16_t)expected_kind) return false;
    return true;
}

NW_EXPORT void *nw_retain(void *obj) {
    nw_log_msg("nw_retain", "");
    if (!obj || (uintptr_t)obj < 0x1000u) return obj;
    nw_obj_hdr_t *hdr = (nw_obj_hdr_t *)obj;
    if (hdr->magic == NW_OBJ_MAGIC && !hdr->immortal) {
        __atomic_fetch_add(&hdr->refcount, 1u, __ATOMIC_RELAXED);
    }
    return obj;
}

NW_EXPORT void nw_release(void *obj) {
    nw_log_msg("nw_release", "");
    if (!obj || (uintptr_t)obj < 0x1000u) return;
    nw_obj_hdr_t *hdr = (nw_obj_hdr_t *)obj;
    if (hdr->magic != NW_OBJ_MAGIC || hdr->immortal) return;
    uint32_t prev = __atomic_fetch_sub(&hdr->refcount, 1u, __ATOMIC_ACQ_REL);
    if (prev == 1u) {
        hdr->magic = 0;
        if (hdr->dtor) {
            hdr->dtor(obj);
        }
        nw_free_mem(obj);
    }
}

NW_EXPORT uint32_t nw_stub_get_refcount(const void *obj) {
    if (!obj || (uintptr_t)obj < 0x1000u) return 0;
    const nw_obj_hdr_t *hdr = (const nw_obj_hdr_t *)obj;
    if (hdr->magic != NW_OBJ_MAGIC) return 0;
    return __atomic_load_n(&hdr->refcount, __ATOMIC_RELAXED);
}

/* =========================================================================
 * Section 3: Global Constants Imported by Xcode / CoreRE / RESync
 * ========================================================================= */

struct nw_content_context_s {
    nw_obj_hdr_t           hdr;
    char                   identifier[64];
    bool                   is_final;
    double                 expiration_ms;
    double                 relative_priority;
    nw_protocol_metadata_t metadata[8];
    size_t                 metadata_count;
};

static struct nw_content_context_s g_ctx_default_message = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_CONTENT_CONTEXT, 1, 0x7fffffffu, 0, NULL },
    .identifier = "defaultMessage",
    .is_final = false,
    .expiration_ms = 0.0,
    .relative_priority = 0.5,
};

static struct nw_content_context_s g_ctx_default_stream = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_CONTENT_CONTEXT, 1, 0x7fffffffu, 0, NULL },
    .identifier = "defaultStream",
    .is_final = false,
    .expiration_ms = 0.0,
    .relative_priority = 0.5,
};

static struct nw_content_context_s g_ctx_final_send = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_CONTENT_CONTEXT, 1, 0x7fffffffu, 0, NULL },
    .identifier = "finalMessage",
    .is_final = true,
    .expiration_ms = 0.0,
    .relative_priority = 0.5,
};

static const uint64_t g_idempotent_sentinel = 0x4E574944454D5031ULL;
static const uint64_t g_default_cfg_sentinel = 0x4E57444546434647ULL;
static const uint64_t g_disable_cfg_sentinel = 0x4E57444953434647ULL;

NW_EXPORT const nw_connection_send_completion_t _nw_connection_send_idempotent_content =
    (const nw_connection_send_completion_t)&g_idempotent_sentinel;

NW_EXPORT const nw_content_context_t _nw_content_context_final_send = &g_ctx_final_send;
NW_EXPORT const nw_content_context_t _nw_content_context_default_message = &g_ctx_default_message;
NW_EXPORT const nw_content_context_t _nw_content_context_default_stream = &g_ctx_default_stream;

NW_EXPORT const uint32_t _nw_data_transfer_report_all_paths = 0xFFFFFFFFu;

NW_EXPORT const nw_parameters_configure_protocol_block_t _nw_parameters_configure_protocol_default_configuration =
    (const nw_parameters_configure_protocol_block_t)&g_default_cfg_sentinel;
NW_EXPORT const nw_parameters_configure_protocol_block_t _nw_parameters_configure_protocol_disable =
    (const nw_parameters_configure_protocol_block_t)&g_disable_cfg_sentinel;

NW_EXPORT const nw_content_context_t NW_CONNECTION_DEFAULT_MESSAGE_CONTEXT = &g_ctx_default_message;
NW_EXPORT const nw_content_context_t NW_CONNECTION_DEFAULT_STREAM_CONTEXT  = &g_ctx_default_stream;
NW_EXPORT const nw_content_context_t NW_CONNECTION_FINAL_MESSAGE_CONTEXT   = &g_ctx_final_send;

/* =========================================================================
 * Section 4: nw_array & nw_frame (Core Xcode Missing C Gaps)
 * ========================================================================= */

#define NW_ARRAY_INLINE_CAP 64

struct nw_array_s {
    nw_obj_hdr_t hdr;
    nw_object_t *items;
    size_t       count;
    size_t       capacity;
    nw_object_t  inline_items[NW_ARRAY_INLINE_CAP];
};

static void nw_array_dtor(void *ptr) {
    nw_array_t arr = (nw_array_t)ptr;
    for (size_t i = 0; i < arr->count; i++) {
        nw_release(arr->items[i]);
    }
    if (arr->items != arr->inline_items) {
        nw_free_mem(arr->items);
    }
}

NW_EXPORT nw_array_t nw_array_create(void) {
    nw_log_msg("nw_array_create", "");
    nw_array_t arr = (nw_array_t)nw_obj_alloc(NW_KIND_ARRAY, sizeof(struct nw_array_s), nw_array_dtor);
    if (!arr) return NULL;
    arr->items    = arr->inline_items;
    arr->count    = 0;
    arr->capacity = NW_ARRAY_INLINE_CAP;
    return arr;
}

NW_EXPORT void nw_array_append(nw_array_t array, nw_object_t object) {
    nw_log_msg("nw_array_append", "");
    if (!nw_obj_is_valid(array, NW_KIND_ARRAY) || !object) return;
    if (array->count >= array->capacity) {
        size_t new_cap = array->capacity * 2u;
        nw_object_t *new_buf = (nw_object_t *)nw_zalloc(new_cap * sizeof(nw_object_t));
        if (!new_buf) return;
        nw_memcpy(new_buf, array->items, array->count * sizeof(nw_object_t));
        if (array->items != array->inline_items) {
            nw_free_mem(array->items);
        }
        array->items    = new_buf;
        array->capacity = new_cap;
    }
    array->items[array->count++] = (nw_object_t)nw_retain(object);
}

NW_EXPORT size_t nw_array_get_count(nw_array_t array) {
    if (!nw_obj_is_valid(array, NW_KIND_ARRAY)) return 0;
    return array->count;
}

NW_EXPORT nw_object_t nw_array_get_object_at_index(nw_array_t array, size_t index) {
    if (!nw_obj_is_valid(array, NW_KIND_ARRAY) || index >= array->count) return NULL;
    return array->items[index];
}

NW_EXPORT bool nw_array_contains_object(nw_array_t array, nw_object_t object) {
    if (!nw_obj_is_valid(array, NW_KIND_ARRAY) || !object) return false;
    for (size_t i = 0; i < array->count; i++) {
        if (array->items[i] == object) return true;
    }
    return false;
}

NW_EXPORT void nw_array_apply_c(nw_array_t array, nw_array_applier_fn_t applier) {
    if (!nw_obj_is_valid(array, NW_KIND_ARRAY) || !applier) return;
    for (size_t i = 0; i < array->count; i++) {
        if (!applier(i, array->items[i])) break;
    }
}

struct nw_frame_s {
    nw_obj_hdr_t hdr;
    uint8_t     *buffer;
    size_t       total_length;
    uint32_t     claimed_offset;
    bool         owns_buffer;
    bool         finalized;
};

static void nw_frame_dtor(void *ptr) {
    nw_frame_t frame = (nw_frame_t)ptr;
    if (frame->owns_buffer && frame->buffer) {
        nw_free_mem(frame->buffer);
        frame->buffer = NULL;
    }
}

NW_EXPORT nw_frame_t nw_frame_create(size_t length) {
    nw_log_msg("nw_frame_create", "");
    nw_frame_t frame = (nw_frame_t)nw_obj_alloc(NW_KIND_FRAME, sizeof(struct nw_frame_s), nw_frame_dtor);
    if (!frame) return NULL;
    size_t alloc_len = (length == 0 || length > (64u * 1024u * 1024u)) ? 2048u : length;
    frame->buffer = (uint8_t *)nw_zalloc(alloc_len);
    if (!frame->buffer) {
        nw_release(frame);
        return NULL;
    }
    frame->total_length   = alloc_len;
    frame->claimed_offset = 0;
    frame->owns_buffer    = true;
    frame->finalized      = false;
    return frame;
}

NW_EXPORT nw_frame_t nw_frame_create_external(const void *buffer, size_t length) {
    nw_log_msg("nw_frame_create_external", "");
    nw_frame_t frame = (nw_frame_t)nw_obj_alloc(NW_KIND_FRAME, sizeof(struct nw_frame_s), nw_frame_dtor);
    if (!frame) return NULL;
    if (buffer && length > 0) {
        frame->buffer = (uint8_t *)nw_zalloc(length);
        if (frame->buffer) {
            nw_memcpy(frame->buffer, buffer, length);
            frame->total_length = length;
            frame->owns_buffer  = true;
        }
    }
    return frame;
}

NW_EXPORT uint8_t *nw_frame_get_buffer(nw_frame_t frame, size_t *out_length) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) {
        if (out_length) *out_length = 0;
        return NULL;
    }
    if (out_length) *out_length = frame->total_length;
    return frame->buffer;
}

NW_EXPORT const void *nw_frame_unclaimed_bytes(nw_frame_t frame, size_t *out_length) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME) || !frame->buffer) {
        if (out_length) *out_length = 0;
        return NULL;
    }
    size_t rem = (frame->claimed_offset < frame->total_length)
                     ? (frame->total_length - frame->claimed_offset)
                     : 0;
    if (out_length) *out_length = rem;
    return frame->buffer + frame->claimed_offset;
}

NW_EXPORT uint32_t nw_frame_unclaimed_length(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return 0;
    return (frame->claimed_offset < frame->total_length)
               ? (uint32_t)(frame->total_length - frame->claimed_offset)
               : 0u;
}

NW_EXPORT uint32_t nw_frame_effective_length(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return 0;
    return (uint32_t)frame->total_length;
}

NW_EXPORT bool nw_frame_claim(nw_frame_t frame, uint32_t length) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return false;
    if ((size_t)frame->claimed_offset + (size_t)length > frame->total_length) {
        return false;
    }
    frame->claimed_offset += length;
    return true;
}

NW_EXPORT void nw_frame_unclaim(nw_frame_t frame, uint32_t length) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return;
    if (length >= frame->claimed_offset) {
        frame->claimed_offset = 0;
    } else {
        frame->claimed_offset -= length;
    }
}

NW_EXPORT void nw_frame_reset(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return;
    frame->claimed_offset = 0;
    frame->finalized      = false;
    if (frame->buffer && frame->total_length > 0) {
        nw_memset(frame->buffer, 0, frame->total_length);
    }
}

NW_EXPORT bool nw_frame_check_validity(nw_frame_t frame) {
    return nw_obj_is_valid(frame, NW_KIND_FRAME) && frame->buffer != NULL;
}

NW_EXPORT void nw_frame_collapse(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return;
    if (frame->claimed_offset > 0 && frame->claimed_offset < frame->total_length) {
        size_t rem = frame->total_length - frame->claimed_offset;
        for (size_t i = 0; i < rem; i++) {
            frame->buffer[i] = frame->buffer[frame->claimed_offset + i];
        }
        frame->total_length   = rem;
        frame->claimed_offset = 0;
    }
}

NW_EXPORT void nw_frame_finalize(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return;
    frame->finalized = true;
}

NW_EXPORT void nw_frame_free_buffer(nw_frame_t frame) {
    if (!nw_obj_is_valid(frame, NW_KIND_FRAME)) return;
    if (frame->owns_buffer && frame->buffer) {
        nw_free_mem(frame->buffer);
    }
    frame->buffer         = NULL;
    frame->total_length   = 0;
    frame->claimed_offset = 0;
    frame->owns_buffer    = false;
}

/* =========================================================================
 * Section 5: nw_endpoint & nw_interface
 * ========================================================================= */

struct nw_endpoint_s {
    nw_obj_hdr_t       hdr;
    nw_endpoint_type_t type;
    char               hostname[256];
    char               port_str[16];
    uint16_t           port;
    char               url[256];
    char               service_name[128];
    char               service_type[64];
    char               service_domain[64];
    char               description[320];
};

static void nw_endpoint_refresh_desc(nw_endpoint_t ep) {
    if (!ep) return;
    if (ep->type == nw_endpoint_type_url) {
        nw_strlcpy(ep->description, ep->url, sizeof(ep->description));
    } else if (ep->type == nw_endpoint_type_bonjour_service) {
        size_t pos = 0;
        nw_strlcpy(ep->description, ep->service_name, sizeof(ep->description));
        pos = nw_strlen(ep->description);
        if (pos + 1 < sizeof(ep->description)) ep->description[pos++] = '.';
        nw_strlcpy(ep->description + pos, ep->service_type, sizeof(ep->description) - pos);
        pos = nw_strlen(ep->description);
        if (pos + 1 < sizeof(ep->description)) ep->description[pos++] = '.';
        nw_strlcpy(ep->description + pos, ep->service_domain, sizeof(ep->description) - pos);
    } else {
        nw_strlcpy(ep->description, ep->hostname[0] ? ep->hostname : "0.0.0.0", sizeof(ep->description));
        size_t pos = nw_strlen(ep->description);
        if (pos + 2 < sizeof(ep->description)) {
            ep->description[pos++] = ':';
            nw_strlcpy(ep->description + pos, ep->port_str[0] ? ep->port_str : "0", sizeof(ep->description) - pos);
        }
    }
}

NW_EXPORT nw_endpoint_t nw_endpoint_create_host(const char *hostname, const char *port) {
    nw_log_msg("nw_endpoint_create_host", hostname ? hostname : "");
    nw_endpoint_t ep = (nw_endpoint_t)nw_obj_alloc(NW_KIND_ENDPOINT, sizeof(struct nw_endpoint_s), NULL);
    if (!ep) return NULL;
    ep->type = nw_endpoint_type_host;
    nw_strlcpy(ep->hostname, hostname ? hostname : "localhost", sizeof(ep->hostname));
    ep->port = nw_parse_port_str(port);
    if (port && port[0] != '\0') {
        nw_strlcpy(ep->port_str, port, sizeof(ep->port_str));
    } else {
        nw_u32_to_dec(ep->port, ep->port_str, sizeof(ep->port_str));
    }
    nw_endpoint_refresh_desc(ep);
    return ep;
}

NW_EXPORT nw_endpoint_t nw_endpoint_create_host_with_numeric_port(const char *hostname, uint16_t port_host_order) {
    nw_log_msg("nw_endpoint_create_host_with_numeric_port", hostname ? hostname : "");
    nw_endpoint_t ep = (nw_endpoint_t)nw_obj_alloc(NW_KIND_ENDPOINT, sizeof(struct nw_endpoint_s), NULL);
    if (!ep) return NULL;
    ep->type = nw_endpoint_type_host;
    nw_strlcpy(ep->hostname, hostname ? hostname : "localhost", sizeof(ep->hostname));
    ep->port = port_host_order;
    nw_u32_to_dec(port_host_order, ep->port_str, sizeof(ep->port_str));
    nw_endpoint_refresh_desc(ep);
    return ep;
}

NW_EXPORT nw_endpoint_t nw_endpoint_create_url(const char *url) {
    nw_log_msg("nw_endpoint_create_url", url ? url : "");
    if (!url) return NULL;
    nw_endpoint_t ep = (nw_endpoint_t)nw_obj_alloc(NW_KIND_ENDPOINT, sizeof(struct nw_endpoint_s), NULL);
    if (!ep) return NULL;
    ep->type = nw_endpoint_type_url;
    nw_strlcpy(ep->url, url, sizeof(ep->url));
    /* Parse scheme/host/port best-effort */
    const char *p = url;
    uint16_t default_port = 80;
    if (p[0] == 'h' && p[1] == 't' && p[2] == 't' && p[3] == 'p' && p[4] == 's' && p[5] == ':') {
        default_port = 443;
        p += 6;
    } else if (p[0] == 'h' && p[1] == 't' && p[2] == 't' && p[3] == 'p' && p[4] == ':') {
        default_port = 80;
        p += 5;
    }
    while (*p == '/') p++;
    size_t hlen = 0;
    while (p[hlen] != '\0' && p[hlen] != '/' && p[hlen] != ':' && hlen + 1 < sizeof(ep->hostname)) {
        ep->hostname[hlen] = p[hlen];
        hlen++;
    }
    ep->hostname[hlen] = '\0';
    if (p[hlen] == ':') {
        ep->port = nw_parse_port_str(p + hlen + 1);
    } else {
        ep->port = default_port;
    }
    nw_u32_to_dec(ep->port, ep->port_str, sizeof(ep->port_str));
    nw_endpoint_refresh_desc(ep);
    return ep;
}

NW_EXPORT nw_endpoint_t nw_endpoint_create_bonjour_service(const char *name, const char *type, const char *domain) {
    nw_log_msg("nw_endpoint_create_bonjour_service", name ? name : "");
    nw_endpoint_t ep = (nw_endpoint_t)nw_obj_alloc(NW_KIND_ENDPOINT, sizeof(struct nw_endpoint_s), NULL);
    if (!ep) return NULL;
    ep->type = nw_endpoint_type_bonjour_service;
    nw_strlcpy(ep->service_name, name ? name : "MacrunService", sizeof(ep->service_name));
    nw_strlcpy(ep->service_type, type ? type : "_http._tcp", sizeof(ep->service_type));
    nw_strlcpy(ep->service_domain, domain ? domain : "local.", sizeof(ep->service_domain));
    nw_endpoint_refresh_desc(ep);
    return ep;
}

NW_EXPORT nw_endpoint_type_t nw_endpoint_get_type(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return nw_endpoint_type_invalid;
    return endpoint->type;
}

NW_EXPORT const char *nw_endpoint_get_hostname(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return endpoint->hostname;
}

NW_EXPORT uint16_t nw_endpoint_get_port(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return 0;
    return endpoint->port;
}

NW_EXPORT const char *nw_endpoint_get_url(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return endpoint->type == nw_endpoint_type_url ? endpoint->url : NULL;
}

NW_EXPORT const char *nw_endpoint_get_bonjour_service_name(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return endpoint->service_name;
}

NW_EXPORT const char *nw_endpoint_get_bonjour_service_type(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return endpoint->service_type;
}

NW_EXPORT const char *nw_endpoint_get_bonjour_service_domain(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return endpoint->service_domain;
}

NW_EXPORT char *nw_endpoint_copy_address_string(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return nw_strdup_heap(endpoint->hostname[0] ? endpoint->hostname : "127.0.0.1");
}

NW_EXPORT char *nw_endpoint_copy_port_string(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return NULL;
    return nw_strdup_heap(endpoint->port_str[0] ? endpoint->port_str : "0");
}

NW_EXPORT const char *nw_endpoint_get_description(nw_endpoint_t endpoint) {
    if (!nw_obj_is_valid(endpoint, NW_KIND_ENDPOINT)) return "<invalid-endpoint>";
    return endpoint->description;
}

struct nw_interface_s {
    nw_obj_hdr_t        hdr;
    nw_interface_type_t type;
    uint32_t            index;
    char                name[32];
};

NW_EXPORT nw_interface_t nw_interface_create_with_name(const char *name, nw_interface_type_t type, uint32_t index) {
    nw_interface_t iface = (nw_interface_t)nw_obj_alloc(NW_KIND_INTERFACE, sizeof(struct nw_interface_s), NULL);
    if (!iface) return NULL;
    iface->type  = type;
    iface->index = index ? index : 1u;
    nw_strlcpy(iface->name, name ? name : "lo0", sizeof(iface->name));
    return iface;
}

NW_EXPORT nw_interface_type_t nw_interface_get_type(nw_interface_t interface) {
    if (!nw_obj_is_valid(interface, NW_KIND_INTERFACE)) return nw_interface_type_other;
    return interface->type;
}

NW_EXPORT const char *nw_interface_get_name(nw_interface_t interface) {
    if (!nw_obj_is_valid(interface, NW_KIND_INTERFACE)) return "en0";
    return interface->name;
}

NW_EXPORT uint32_t nw_interface_get_index(nw_interface_t interface) {
    if (!nw_obj_is_valid(interface, NW_KIND_INTERFACE)) return 1u;
    return interface->index;
}

/* =========================================================================
 * Section 6: Protocol Definitions, Options, Metadata, Stack & Parameters
 * ========================================================================= */

typedef enum {
    NW_PROTO_TCP    = 1,
    NW_PROTO_UDP    = 2,
    NW_PROTO_TLS    = 3,
    NW_PROTO_IP     = 4,
    NW_PROTO_FRAMER = 5,
} nw_proto_id_t;

struct nw_protocol_definition_s {
    nw_obj_hdr_t            hdr;
    nw_proto_id_t           proto_id;
    uint32_t                flags;
    char                    identifier[64];
    nw_framer_start_handler_t start_handler;
};

static struct nw_protocol_definition_s g_proto_def_tcp = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_PROTOCOL_DEF, 1, 0x7fffffffu, 0, NULL },
    .proto_id = NW_PROTO_TCP,
    .identifier = "tcp",
};
static struct nw_protocol_definition_s g_proto_def_udp = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_PROTOCOL_DEF, 1, 0x7fffffffu, 0, NULL },
    .proto_id = NW_PROTO_UDP,
    .identifier = "udp",
};
static struct nw_protocol_definition_s g_proto_def_tls = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_PROTOCOL_DEF, 1, 0x7fffffffu, 0, NULL },
    .proto_id = NW_PROTO_TLS,
    .identifier = "tls",
};
static struct nw_protocol_definition_s g_proto_def_ip = {
    .hdr = { NW_OBJ_MAGIC, NW_KIND_PROTOCOL_DEF, 1, 0x7fffffffu, 0, NULL },
    .proto_id = NW_PROTO_IP,
    .identifier = "ip",
};

NW_EXPORT nw_protocol_definition_t nw_protocol_copy_tcp_definition(void) { return &g_proto_def_tcp; }
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_udp_definition(void) { return &g_proto_def_udp; }
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_tls_definition(void) { return &g_proto_def_tls; }
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_ip_definition(void)  { return &g_proto_def_ip; }

NW_EXPORT bool nw_protocol_definition_is_equal(nw_protocol_definition_t def1, nw_protocol_definition_t def2) {
    if (def1 == def2) return true;
    if (!nw_obj_is_valid(def1, NW_KIND_PROTOCOL_DEF) || !nw_obj_is_valid(def2, NW_KIND_PROTOCOL_DEF)) {
        return false;
    }
    return def1->proto_id == def2->proto_id && nw_strcmp(def1->identifier, def2->identifier) == 0;
}

struct nw_protocol_options_s {
    nw_obj_hdr_t             hdr;
    nw_protocol_definition_t definition;
    bool                     no_delay;
    bool                     no_push;
    bool                     no_options;
    bool                     enable_keepalive;
    bool                     retransmit_fin_drop;
    bool                     disable_ack_stretching;
    uint32_t                 keepalive_count;
    uint32_t                 keepalive_idle_time;
    uint32_t                 keepalive_interval;
    uint32_t                 connection_timeout;
    uint32_t                 connection_drop_time;
    uint32_t                 maximum_segment_size;
    void                    *sec_protocol_options;
};

static void nw_protocol_options_dtor(void *ptr) {
    nw_protocol_options_t opts = (nw_protocol_options_t)ptr;
    nw_release(opts->definition);
}

NW_EXPORT nw_protocol_options_t nw_tcp_create_options(void) {
    nw_log_msg("nw_tcp_create_options", "");
    nw_protocol_options_t opts = (nw_protocol_options_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_OPTS, sizeof(struct nw_protocol_options_s), nw_protocol_options_dtor);
    if (!opts) return NULL;
    opts->definition           = (nw_protocol_definition_t)nw_retain(&g_proto_def_tcp);
    opts->keepalive_idle_time  = 7200u;
    opts->keepalive_interval   = 75u;
    opts->keepalive_count      = 8u;
    opts->connection_timeout   = 60u;
    opts->maximum_segment_size = 1460u;
    return opts;
}

NW_EXPORT void nw_tcp_options_set_no_delay(nw_protocol_options_t options, bool no_delay) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->no_delay = no_delay;
}
NW_EXPORT void nw_tcp_options_set_no_push(nw_protocol_options_t options, bool no_push) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->no_push = no_push;
}
NW_EXPORT void nw_tcp_options_set_no_options(nw_protocol_options_t options, bool no_options) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->no_options = no_options;
}
NW_EXPORT void nw_tcp_options_set_enable_keepalive(nw_protocol_options_t options, bool enable_keepalive) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->enable_keepalive = enable_keepalive;
}
NW_EXPORT void nw_tcp_options_set_keepalive_count(nw_protocol_options_t options, uint32_t keepalive_count) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->keepalive_count = keepalive_count;
}
NW_EXPORT void nw_tcp_options_set_keepalive_idle_time(nw_protocol_options_t options, uint32_t keepalive_idle_time) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->keepalive_idle_time = keepalive_idle_time;
}
NW_EXPORT void nw_tcp_options_set_keepalive_interval(nw_protocol_options_t options, uint32_t keepalive_interval) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->keepalive_interval = keepalive_interval;
}
NW_EXPORT void nw_tcp_options_set_connection_timeout(nw_protocol_options_t options, uint32_t connection_timeout) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->connection_timeout = connection_timeout;
}
NW_EXPORT void nw_tcp_options_set_maximum_segment_size(nw_protocol_options_t options, uint32_t maximum_segment_size) {
    if (nw_obj_is_valid(options, NW_KIND_PROTOCOL_OPTS)) options->maximum_segment_size = maximum_segment_size;
}

NW_EXPORT nw_protocol_options_t nw_tls_create_options(void) {
    nw_log_msg("nw_tls_create_options", "");
    nw_protocol_options_t opts = (nw_protocol_options_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_OPTS, sizeof(struct nw_protocol_options_s), nw_protocol_options_dtor);
    if (!opts) return NULL;
    opts->definition           = (nw_protocol_definition_t)nw_retain(&g_proto_def_tls);
    opts->sec_protocol_options = opts; /* non-null opaque handle */
    return opts;
}

NW_EXPORT nw_protocol_options_t nw_udp_create_options(void) {
    nw_log_msg("nw_udp_create_options", "");
    nw_protocol_options_t opts = (nw_protocol_options_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_OPTS, sizeof(struct nw_protocol_options_s), nw_protocol_options_dtor);
    if (!opts) return NULL;
    opts->definition = (nw_protocol_definition_t)nw_retain(&g_proto_def_udp);
    return opts;
}

typedef struct nw_kv_entry {
    char                              key[64];
    void                             *value;
    nw_framer_message_dispose_value_t dispose;
    bool                              used;
} nw_kv_entry_t;

struct nw_protocol_metadata_s {
    nw_obj_hdr_t             hdr;
    nw_protocol_definition_t definition;
    bool                     is_framer_message;
    nw_kv_entry_t            kv[16];
    void                    *sec_protocol_metadata;
};

/* nw_framer_message_t is a subtype of nw_protocol_metadata_t in Network.framework */
struct nw_framer_message_s {
    struct nw_protocol_metadata_s meta;
};

static void nw_protocol_metadata_dtor(void *ptr) {
    nw_protocol_metadata_t meta = (nw_protocol_metadata_t)ptr;
    for (size_t i = 0; i < 16; i++) {
        if (meta->kv[i].used && meta->kv[i].dispose && meta->kv[i].value) {
            meta->kv[i].dispose(meta->kv[i].value);
        }
    }
    nw_release(meta->definition);
}

static nw_protocol_metadata_t nw_protocol_metadata_create_internal(nw_protocol_definition_t def, bool is_framer) {
    nw_protocol_metadata_t meta = (nw_protocol_metadata_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_META, sizeof(struct nw_protocol_metadata_s), nw_protocol_metadata_dtor);
    if (!meta) return NULL;
    meta->definition            = (nw_protocol_definition_t)nw_retain(def ? def : &g_proto_def_tcp);
    meta->is_framer_message     = is_framer;
    meta->sec_protocol_metadata = meta;
    return meta;
}

NW_EXPORT bool nw_protocol_metadata_is_framer_message(nw_protocol_metadata_t metadata) {
    if (!nw_obj_is_valid(metadata, NW_KIND_PROTOCOL_META)) return false;
    return metadata->is_framer_message;
}

struct nw_protocol_stack_s {
    nw_obj_hdr_t          hdr;
    nw_protocol_options_t transport_protocol;
    nw_protocol_options_t app_protocols[8];
    size_t                app_protocol_count;
};

static void nw_protocol_stack_dtor(void *ptr) {
    nw_protocol_stack_t st = (nw_protocol_stack_t)ptr;
    nw_release(st->transport_protocol);
    for (size_t i = 0; i < st->app_protocol_count; i++) {
        nw_release(st->app_protocols[i]);
    }
}

static nw_protocol_stack_t nw_protocol_stack_create_internal(nw_protocol_options_t transport) {
    nw_protocol_stack_t st = (nw_protocol_stack_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_STACK, sizeof(struct nw_protocol_stack_s), nw_protocol_stack_dtor);
    if (!st) return NULL;
    st->transport_protocol = transport ? (nw_protocol_options_t)nw_retain(transport) : nw_tcp_create_options();
    return st;
}

NW_EXPORT void nw_protocol_stack_prepend_application_protocol(nw_protocol_stack_t stack, nw_protocol_options_t protocol) {
    nw_log_msg("nw_protocol_stack_prepend_application_protocol", "");
    if (!nw_obj_is_valid(stack, NW_KIND_PROTOCOL_STACK) || !protocol) return;
    if (stack->app_protocol_count >= 8) return;
    for (size_t i = stack->app_protocol_count; i > 0; i--) {
        stack->app_protocols[i] = stack->app_protocols[i - 1];
    }
    stack->app_protocols[0] = (nw_protocol_options_t)nw_retain(protocol);
    stack->app_protocol_count++;
}

NW_EXPORT void nw_protocol_stack_set_transport_protocol(nw_protocol_stack_t stack, nw_protocol_options_t protocol) {
    nw_log_msg("nw_protocol_stack_set_transport_protocol", "");
    if (!nw_obj_is_valid(stack, NW_KIND_PROTOCOL_STACK)) return;
    nw_protocol_options_t old = stack->transport_protocol;
    stack->transport_protocol = (nw_protocol_options_t)nw_retain(protocol);
    nw_release(old);
}

NW_EXPORT nw_protocol_options_t nw_protocol_stack_copy_transport_protocol(nw_protocol_stack_t stack) {
    if (!nw_obj_is_valid(stack, NW_KIND_PROTOCOL_STACK)) return NULL;
    return (nw_protocol_options_t)nw_retain(stack->transport_protocol);
}

struct nw_context_s {
    nw_obj_hdr_t hdr;
    char         identifier[64];
    bool         isolate_protocol_stack;
    uint32_t     scheduling_mode;
};

NW_EXPORT nw_context_t nw_context_create(const char *identifier) {
    nw_log_msg("nw_context_create", identifier ? identifier : "");
    nw_context_t ctx = (nw_context_t)nw_obj_alloc(NW_KIND_CONTEXT, sizeof(struct nw_context_s), NULL);
    if (!ctx) return NULL;
    nw_strlcpy(ctx->identifier, identifier ? identifier : "com.apple.network.default", sizeof(ctx->identifier));
    return ctx;
}

NW_EXPORT void nw_context_set_isolate_protocol_stack(nw_context_t context, bool isolate) {
    if (nw_obj_is_valid(context, NW_KIND_CONTEXT)) context->isolate_protocol_stack = isolate;
}

NW_EXPORT void nw_context_set_scheduling_mode(nw_context_t context, uint32_t mode) {
    if (nw_obj_is_valid(context, NW_KIND_CONTEXT)) context->scheduling_mode = mode;
}

struct nw_parameters_s {
    nw_obj_hdr_t        hdr;
    nw_protocol_stack_t default_stack;
    nw_endpoint_t       local_endpoint;
    nw_interface_t      required_interface;
    nw_context_t        context;
    bool                reuse_local_address;
    bool                include_peer_to_peer;
    bool                no_delay;
    bool                tls_enabled;
    char                account_id[64];
    uint8_t             parent_uuid[16];
};

static void nw_parameters_dtor(void *ptr) {
    nw_parameters_t p = (nw_parameters_t)ptr;
    nw_release(p->default_stack);
    nw_release(p->local_endpoint);
    nw_release(p->required_interface);
    nw_release(p->context);
}

NW_EXPORT nw_parameters_t nw_parameters_create(void) {
    nw_log_msg("nw_parameters_create", "");
    nw_parameters_t p = (nw_parameters_t)nw_obj_alloc(
        NW_KIND_PARAMETERS, sizeof(struct nw_parameters_s), nw_parameters_dtor);
    if (!p) return NULL;
    p->default_stack = nw_protocol_stack_create_internal(NULL);
    return p;
}

NW_EXPORT nw_parameters_t nw_parameters_create_secure_tcp(
    nw_parameters_configure_protocol_block_t configure_tls,
    nw_parameters_configure_protocol_block_t configure_tcp)
{
    nw_log_msg("nw_parameters_create_secure_tcp", "");
    nw_parameters_t p = nw_parameters_create();
    if (!p) return NULL;
    if (configure_tcp != NW_PARAMETERS_DISABLE_PROTOCOL) {
        nw_protocol_options_t tcp = nw_tcp_create_options();
        nw_protocol_stack_set_transport_protocol(p->default_stack, tcp);
        nw_release(tcp);
    }
    if (configure_tls != NULL && configure_tls != NW_PARAMETERS_DISABLE_PROTOCOL) {
        nw_protocol_options_t tls = nw_tls_create_options();
        nw_protocol_stack_prepend_application_protocol(p->default_stack, tls);
        nw_release(tls);
        p->tls_enabled = true;
    }
    return p;
}

NW_EXPORT nw_parameters_t nw_parameters_create_secure_udp(
    nw_parameters_configure_protocol_block_t configure_dtls,
    nw_parameters_configure_protocol_block_t configure_udp)
{
    nw_log_msg("nw_parameters_create_secure_udp", "");
    (void)configure_dtls;
    nw_parameters_t p = nw_parameters_create();
    if (!p) return NULL;
    if (configure_udp != NW_PARAMETERS_DISABLE_PROTOCOL) {
        nw_protocol_options_t udp = nw_udp_create_options();
        nw_protocol_stack_set_transport_protocol(p->default_stack, udp);
        nw_release(udp);
    }
    return p;
}

NW_EXPORT nw_parameters_t nw_parameters_copy(nw_parameters_t parameters) {
    nw_log_msg("nw_parameters_copy", "");
    nw_parameters_t copy = nw_parameters_create();
    if (!copy || !nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return copy;
    copy->reuse_local_address  = parameters->reuse_local_address;
    copy->include_peer_to_peer = parameters->include_peer_to_peer;
    copy->no_delay             = parameters->no_delay;
    copy->tls_enabled          = parameters->tls_enabled;
    nw_strlcpy(copy->account_id, parameters->account_id, sizeof(copy->account_id));
    nw_memcpy(copy->parent_uuid, parameters->parent_uuid, sizeof(copy->parent_uuid));
    if (parameters->local_endpoint) {
        copy->local_endpoint = (nw_endpoint_t)nw_retain(parameters->local_endpoint);
    }
    if (parameters->required_interface) {
        copy->required_interface = (nw_interface_t)nw_retain(parameters->required_interface);
    }
    if (parameters->context) {
        copy->context = (nw_context_t)nw_retain(parameters->context);
    }
    return copy;
}

NW_EXPORT nw_protocol_stack_t nw_parameters_copy_default_protocol_stack(nw_parameters_t parameters) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return NULL;
    return (nw_protocol_stack_t)nw_retain(parameters->default_stack);
}

NW_EXPORT void nw_parameters_set_local_endpoint(nw_parameters_t parameters, nw_endpoint_t local_endpoint) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return;
    nw_endpoint_t old = parameters->local_endpoint;
    parameters->local_endpoint = (nw_endpoint_t)nw_retain(local_endpoint);
    nw_release(old);
}

NW_EXPORT nw_endpoint_t nw_parameters_copy_local_endpoint(nw_parameters_t parameters) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return NULL;
    return (nw_endpoint_t)nw_retain(parameters->local_endpoint);
}

NW_EXPORT void nw_parameters_set_reuse_local_address(nw_parameters_t parameters, bool reuse_local_address) {
    if (nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) parameters->reuse_local_address = reuse_local_address;
}

NW_EXPORT bool nw_parameters_get_reuse_local_address(nw_parameters_t parameters) {
    return nw_obj_is_valid(parameters, NW_KIND_PARAMETERS) ? parameters->reuse_local_address : false;
}

NW_EXPORT void nw_parameters_set_include_peer_to_peer(nw_parameters_t parameters, bool include_p2p) {
    if (nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) parameters->include_peer_to_peer = include_p2p;
}

NW_EXPORT bool nw_parameters_get_include_peer_to_peer(nw_parameters_t parameters) {
    return nw_obj_is_valid(parameters, NW_KIND_PARAMETERS) ? parameters->include_peer_to_peer : false;
}

NW_EXPORT void nw_parameters_require_interface(nw_parameters_t parameters, nw_interface_t interface) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return;
    nw_interface_t old = parameters->required_interface;
    parameters->required_interface = (nw_interface_t)nw_retain(interface);
    nw_release(old);
}

NW_EXPORT nw_interface_t nw_parameters_copy_required_interface(nw_parameters_t parameters) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return NULL;
    return (nw_interface_t)nw_retain(parameters->required_interface);
}

NW_EXPORT void nw_parameters_set_no_delay(nw_parameters_t parameters, bool no_delay) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return;
    parameters->no_delay = no_delay;
    if (parameters->default_stack && parameters->default_stack->transport_protocol) {
        parameters->default_stack->transport_protocol->no_delay = no_delay;
    }
}

NW_EXPORT bool nw_parameters_get_no_delay(nw_parameters_t parameters) {
    return nw_obj_is_valid(parameters, NW_KIND_PARAMETERS) ? parameters->no_delay : false;
}

NW_EXPORT void nw_parameters_set_context(nw_parameters_t parameters, nw_context_t context) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return;
    nw_context_t old = parameters->context;
    parameters->context = (nw_context_t)nw_retain(context);
    nw_release(old);
}

NW_EXPORT const char *nw_parameters_get_account_id(nw_parameters_t parameters) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return NULL;
    return parameters->account_id[0] ? parameters->account_id : NULL;
}

NW_EXPORT void nw_parameters_set_account_id(nw_parameters_t parameters, const char *account_id) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return;
    nw_strlcpy(parameters->account_id, account_id ? account_id : "", sizeof(parameters->account_id));
}

NW_EXPORT const uint8_t *nw_parameters_get_parent_id(nw_parameters_t parameters) {
    if (!nw_obj_is_valid(parameters, NW_KIND_PARAMETERS)) return NULL;
    return parameters->parent_uuid;
}

/* =========================================================================
 * Section 7: nw_content_context & nw_framer
 * ========================================================================= */

static void nw_content_context_dtor(void *ptr) {
    nw_content_context_t ctx = (nw_content_context_t)ptr;
    for (size_t i = 0; i < ctx->metadata_count; i++) {
        nw_release(ctx->metadata[i]);
    }
}

NW_EXPORT nw_content_context_t nw_content_context_create(const char *context_identifier) {
    nw_log_msg("nw_content_context_create", context_identifier ? context_identifier : "");
    nw_content_context_t ctx = (nw_content_context_t)nw_obj_alloc(
        NW_KIND_CONTENT_CONTEXT, sizeof(struct nw_content_context_s), nw_content_context_dtor);
    if (!ctx) return NULL;
    nw_strlcpy(ctx->identifier, context_identifier ? context_identifier : "context", sizeof(ctx->identifier));
    ctx->relative_priority = 0.5;
    return ctx;
}

NW_EXPORT const char *nw_content_context_get_identifier(nw_content_context_t context) {
    if (!nw_obj_is_valid(context, NW_KIND_CONTENT_CONTEXT)) return NULL;
    return context->identifier;
}

NW_EXPORT bool nw_content_context_get_is_final(nw_content_context_t context) {
    if (!nw_obj_is_valid(context, NW_KIND_CONTENT_CONTEXT)) return false;
    return context->is_final;
}

NW_EXPORT void nw_content_context_set_is_final(nw_content_context_t context, bool is_final) {
    if (nw_obj_is_valid(context, NW_KIND_CONTENT_CONTEXT) && !context->hdr.immortal) {
        context->is_final = is_final;
    }
}

NW_EXPORT void nw_content_context_set_metadata_for_protocol(nw_content_context_t context,
                                                            nw_protocol_metadata_t protocol_metadata)
{
    if (!nw_obj_is_valid(context, NW_KIND_CONTENT_CONTEXT) || context->hdr.immortal) return;
    if (!nw_obj_is_valid(protocol_metadata, NW_KIND_PROTOCOL_META)) return;
    for (size_t i = 0; i < context->metadata_count; i++) {
        if (nw_protocol_definition_is_equal(context->metadata[i]->definition, protocol_metadata->definition)) {
            nw_protocol_metadata_t old = context->metadata[i];
            context->metadata[i] = (nw_protocol_metadata_t)nw_retain(protocol_metadata);
            nw_release(old);
            return;
        }
    }
    if (context->metadata_count < 8) {
        context->metadata[context->metadata_count++] = (nw_protocol_metadata_t)nw_retain(protocol_metadata);
    }
}

NW_EXPORT nw_protocol_metadata_t nw_content_context_copy_protocol_metadata(nw_content_context_t context,
                                                                           nw_protocol_definition_t protocol)
{
    if (!nw_obj_is_valid(context, NW_KIND_CONTENT_CONTEXT) || !protocol) return NULL;
    for (size_t i = 0; i < context->metadata_count; i++) {
        if (nw_protocol_definition_is_equal(context->metadata[i]->definition, protocol)) {
            return (nw_protocol_metadata_t)nw_retain(context->metadata[i]);
        }
    }
    return NULL;
}

struct nw_framer_s {
    nw_obj_hdr_t             hdr;
    nw_protocol_definition_t definition;
    nw_framer_input_handler_t  input_handler;
    nw_framer_output_handler_t output_handler;
    uint8_t                  output_buf[4096];
    size_t                   output_len;
    size_t                   delivered_input_bytes;
};

static void nw_framer_dtor(void *ptr) {
    nw_framer_t f = (nw_framer_t)ptr;
    nw_release(f->definition);
}

NW_EXPORT nw_protocol_definition_t nw_framer_create_definition(const char *identifier,
                                                               uint32_t flags,
                                                               nw_framer_start_handler_t start_handler)
{
    nw_log_msg("nw_framer_create_definition", identifier ? identifier : "");
    nw_protocol_definition_t def = (nw_protocol_definition_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_DEF, sizeof(struct nw_protocol_definition_s), NULL);
    if (!def) return NULL;
    def->proto_id      = NW_PROTO_FRAMER;
    def->flags         = flags;
    def->start_handler = start_handler;
    nw_strlcpy(def->identifier, identifier ? identifier : "framer", sizeof(def->identifier));
    return def;
}

NW_EXPORT nw_protocol_options_t nw_framer_create_options(nw_protocol_definition_t framer_definition) {
    nw_log_msg("nw_framer_create_options", "");
    if (!nw_obj_is_valid(framer_definition, NW_KIND_PROTOCOL_DEF)) return NULL;
    nw_protocol_options_t opts = (nw_protocol_options_t)nw_obj_alloc(
        NW_KIND_PROTOCOL_OPTS, sizeof(struct nw_protocol_options_s), nw_protocol_options_dtor);
    if (!opts) return NULL;
    opts->definition = (nw_protocol_definition_t)nw_retain(framer_definition);
    return opts;
}

NW_EXPORT nw_framer_t nw_framer_create_instance(nw_protocol_definition_t framer_definition) {
    nw_framer_t framer = (nw_framer_t)nw_obj_alloc(NW_KIND_FRAMER, sizeof(struct nw_framer_s), nw_framer_dtor);
    if (!framer) return NULL;
    framer->definition = (nw_protocol_definition_t)nw_retain(framer_definition ? framer_definition : &g_proto_def_tcp);
    return framer;
}

NW_EXPORT nw_framer_message_t nw_framer_protocol_create_message(nw_protocol_definition_t definition) {
    nw_log_msg("nw_framer_protocol_create_message", "");
    return (nw_framer_message_t)nw_protocol_metadata_create_internal(definition, true);
}

NW_EXPORT nw_framer_message_t nw_framer_message_create(nw_framer_t framer) {
    nw_log_msg("nw_framer_message_create", "");
    nw_protocol_definition_t def = nw_obj_is_valid(framer, NW_KIND_FRAMER) ? framer->definition : &g_proto_def_tcp;
    return nw_framer_protocol_create_message(def);
}

NW_EXPORT void nw_framer_message_set_value(nw_framer_message_t message,
                                           const char *key,
                                           void *value,
                                           nw_framer_message_dispose_value_t dispose_value)
{
    nw_protocol_metadata_t meta = (nw_protocol_metadata_t)message;
    if (!nw_obj_is_valid(meta, NW_KIND_PROTOCOL_META) || !key) return;
    int free_slot = -1;
    for (size_t i = 0; i < 16; i++) {
        if (meta->kv[i].used && nw_strcmp(meta->kv[i].key, key) == 0) {
            if (meta->kv[i].dispose && meta->kv[i].value) {
                meta->kv[i].dispose(meta->kv[i].value);
            }
            meta->kv[i].value   = value;
            meta->kv[i].dispose = dispose_value;
            return;
        }
        if (!meta->kv[i].used && free_slot < 0) {
            free_slot = (int)i;
        }
    }
    if (free_slot >= 0) {
        meta->kv[free_slot].used    = true;
        nw_strlcpy(meta->kv[free_slot].key, key, sizeof(meta->kv[free_slot].key));
        meta->kv[free_slot].value   = value;
        meta->kv[free_slot].dispose = dispose_value;
    }
}

NW_EXPORT void *nw_framer_message_get_value_ptr(nw_framer_message_t message, const char *key) {
    nw_protocol_metadata_t meta = (nw_protocol_metadata_t)message;
    if (!nw_obj_is_valid(meta, NW_KIND_PROTOCOL_META) || !key) return NULL;
    for (size_t i = 0; i < 16; i++) {
        if (meta->kv[i].used && nw_strcmp(meta->kv[i].key, key) == 0) {
            return meta->kv[i].value;
        }
    }
    return NULL;
}

/* Compatible with Apple's Objective-C block layout `{ isa, flags, reserved, invoke, desc }` */
typedef struct nw_objc_block_literal {
    void *isa;
    int   flags;
    int   reserved;
    void *invoke;
    void *descriptor;
} nw_objc_block_literal_t;

NW_EXPORT bool nw_framer_message_access_value(nw_framer_message_t message,
                                              const char *key,
                                              void *access_block)
{
    nw_protocol_metadata_t meta = (nw_protocol_metadata_t)message;
    if (!nw_obj_is_valid(meta, NW_KIND_PROTOCOL_META) || !key) return false;
    bool found = false;
    const void *val = NULL;
    for (size_t i = 0; i < 16; i++) {
        if (meta->kv[i].used && nw_strcmp(meta->kv[i].key, key) == 0) {
            found = true;
            val   = meta->kv[i].value;
            break;
        }
    }
    if (!found) return false;
    if (access_block) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)access_block;
        if (blk->invoke) {
            bool (*fn)(void *, const void *) = (bool (*)(void *, const void *))blk->invoke;
            return fn(access_block, val);
        }
    }
    return true;
}

NW_EXPORT void nw_framer_set_input_handler(nw_framer_t framer, nw_framer_input_handler_t input_handler) {
    if (nw_obj_is_valid(framer, NW_KIND_FRAMER)) framer->input_handler = input_handler;
}

NW_EXPORT void nw_framer_set_output_handler(nw_framer_t framer, nw_framer_output_handler_t output_handler) {
    if (nw_obj_is_valid(framer, NW_KIND_FRAMER)) framer->output_handler = output_handler;
}

NW_EXPORT bool nw_framer_parse_input(nw_framer_t framer,
                                     size_t minimum_incomplete_length,
                                     size_t maximum_length,
                                     uint8_t *temp_buffer,
                                     nw_framer_parse_completion_t parse)
{
    (void)minimum_incomplete_length;
    (void)maximum_length;
    (void)temp_buffer;
    (void)parse;
    return nw_obj_is_valid(framer, NW_KIND_FRAMER);
}

NW_EXPORT bool nw_framer_deliver_input_no_copy(nw_framer_t framer,
                                               size_t input_length,
                                               nw_framer_message_t message,
                                               bool is_complete)
{
    (void)message;
    (void)is_complete;
    if (!nw_obj_is_valid(framer, NW_KIND_FRAMER)) return false;
    framer->delivered_input_bytes += input_length;
    return true;
}

NW_EXPORT void nw_framer_write_output(nw_framer_t framer,
                                      const uint8_t *output_buffer,
                                      size_t output_length)
{
    if (!nw_obj_is_valid(framer, NW_KIND_FRAMER) || !output_buffer || output_length == 0) return;
    size_t space = sizeof(framer->output_buf) - framer->output_len;
    size_t to_copy = output_length < space ? output_length : space;
    if (to_copy > 0) {
        nw_memcpy(framer->output_buf + framer->output_len, output_buffer, to_copy);
        framer->output_len += to_copy;
    }
}

NW_EXPORT bool nw_framer_write_output_no_copy(nw_framer_t framer, size_t output_length) {
    if (!nw_obj_is_valid(framer, NW_KIND_FRAMER)) return false;
    framer->output_len += output_length;
    return true;
}

NW_EXPORT size_t nw_framer_get_output_bytes_written(nw_framer_t framer) {
    if (!nw_obj_is_valid(framer, NW_KIND_FRAMER)) return 0;
    return framer->output_len;
}

/* =========================================================================
 * Section 8: nw_path, nw_path_monitor & nw_error
 * ========================================================================= */

struct nw_path_s {
    nw_obj_hdr_t        hdr;
    nw_path_status_t    status;
    nw_interface_type_t active_iface_type;
    bool                has_ipv4;
    bool                has_ipv6;
    bool                has_dns;
    bool                is_expensive;
    bool                is_constrained;
    nw_endpoint_t       local_endpoint;
    nw_endpoint_t       remote_endpoint;
    nw_parameters_t     parameters;
};

static void nw_path_dtor(void *ptr) {
    nw_path_t p = (nw_path_t)ptr;
    nw_release(p->local_endpoint);
    nw_release(p->remote_endpoint);
    nw_release(p->parameters);
}

NW_EXPORT nw_path_t nw_path_create_default(void) {
    nw_path_t path = (nw_path_t)nw_obj_alloc(NW_KIND_PATH, sizeof(struct nw_path_s), nw_path_dtor);
    if (!path) return NULL;
    path->status            = nw_path_status_satisfied;
    path->active_iface_type = nw_interface_type_wired;
    path->has_ipv4          = true;
    path->has_ipv6          = true;
    path->has_dns           = true;
    path->local_endpoint    = nw_endpoint_create_host_with_numeric_port("127.0.0.1", 0);
    path->parameters        = nw_parameters_create();
    return path;
}

NW_EXPORT nw_path_status_t nw_path_get_status(nw_path_t path) {
    if (!nw_obj_is_valid(path, NW_KIND_PATH)) return nw_path_status_invalid;
    return path->status;
}

NW_EXPORT bool nw_path_uses_interface_type(nw_path_t path, nw_interface_type_t interface_type) {
    if (!nw_obj_is_valid(path, NW_KIND_PATH)) return false;
    if (interface_type == nw_interface_type_loopback || interface_type == nw_interface_type_wired ||
        interface_type == nw_interface_type_wifi) {
        return path->status == nw_path_status_satisfied;
    }
    return path->active_iface_type == interface_type;
}

NW_EXPORT bool nw_path_has_ipv4(nw_path_t path) {
    return nw_obj_is_valid(path, NW_KIND_PATH) ? path->has_ipv4 : false;
}
NW_EXPORT bool nw_path_has_ipv6(nw_path_t path) {
    return nw_obj_is_valid(path, NW_KIND_PATH) ? path->has_ipv6 : false;
}
NW_EXPORT bool nw_path_has_dns(nw_path_t path) {
    return nw_obj_is_valid(path, NW_KIND_PATH) ? path->has_dns : false;
}
NW_EXPORT bool nw_path_is_expensive(nw_path_t path) {
    return nw_obj_is_valid(path, NW_KIND_PATH) ? path->is_expensive : false;
}
NW_EXPORT bool nw_path_is_constrained(nw_path_t path) {
    return nw_obj_is_valid(path, NW_KIND_PATH) ? path->is_constrained : false;
}

NW_EXPORT nw_endpoint_t nw_path_copy_effective_local_endpoint(nw_path_t path) {
    if (!nw_obj_is_valid(path, NW_KIND_PATH)) return NULL;
    return (nw_endpoint_t)nw_retain(path->local_endpoint);
}

NW_EXPORT nw_endpoint_t nw_path_copy_effective_remote_endpoint(nw_path_t path) {
    if (!nw_obj_is_valid(path, NW_KIND_PATH)) return NULL;
    return (nw_endpoint_t)nw_retain(path->remote_endpoint);
}

NW_EXPORT nw_parameters_t nw_path_copy_parameters(nw_path_t path) {
    if (!nw_obj_is_valid(path, NW_KIND_PATH)) return NULL;
    return (nw_parameters_t)nw_retain(path->parameters);
}

NW_EXPORT nw_path_t nw_path_copy_path_for_client(const uint8_t *client_uuid) {
    (void)client_uuid;
    nw_log_msg("nw_path_copy_path_for_client", "");
    return nw_path_create_default();
}

struct nw_path_monitor_s {
    nw_obj_hdr_t                    hdr;
    nw_interface_type_t             required_type;
    dispatch_queue_t                queue;
    nw_path_monitor_update_handler_t update_handler;
    nw_path_t                       current_path;
    bool                            started;
    bool                            cancelled;
};

static void nw_path_monitor_dtor(void *ptr) {
    nw_path_monitor_t m = (nw_path_monitor_t)ptr;
    nw_release(m->current_path);
}

NW_EXPORT nw_path_monitor_t nw_path_monitor_create(void) {
    nw_log_msg("nw_path_monitor_create", "");
    nw_path_monitor_t m = (nw_path_monitor_t)nw_obj_alloc(
        NW_KIND_PATH_MONITOR, sizeof(struct nw_path_monitor_s), nw_path_monitor_dtor);
    if (!m) return NULL;
    m->current_path = nw_path_create_default();
    return m;
}

NW_EXPORT nw_path_monitor_t nw_path_monitor_create_with_type(nw_interface_type_t required_interface_type) {
    nw_path_monitor_t m = nw_path_monitor_create();
    if (m) {
        m->required_type = required_interface_type;
        if (m->current_path) {
            m->current_path->active_iface_type = required_interface_type;
        }
    }
    return m;
}

NW_EXPORT void nw_path_monitor_set_queue(nw_path_monitor_t monitor, dispatch_queue_t queue) {
    if (nw_obj_is_valid(monitor, NW_KIND_PATH_MONITOR)) monitor->queue = queue;
}

NW_EXPORT void nw_path_monitor_set_update_handler(nw_path_monitor_t monitor,
                                                  nw_path_monitor_update_handler_t update_handler)
{
    if (nw_obj_is_valid(monitor, NW_KIND_PATH_MONITOR)) monitor->update_handler = update_handler;
}

NW_EXPORT void nw_path_monitor_start(nw_path_monitor_t monitor) {
    nw_log_msg("nw_path_monitor_start", "");
    if (!nw_obj_is_valid(monitor, NW_KIND_PATH_MONITOR) || monitor->cancelled) return;
    monitor->started = true;
}

NW_EXPORT void nw_path_monitor_cancel(nw_path_monitor_t monitor) {
    nw_log_msg("nw_path_monitor_cancel", "");
    if (!nw_obj_is_valid(monitor, NW_KIND_PATH_MONITOR)) return;
    monitor->cancelled = true;
    monitor->started   = false;
}

NW_EXPORT nw_path_t nw_path_monitor_copy_current_path(nw_path_monitor_t monitor) {
    if (!nw_obj_is_valid(monitor, NW_KIND_PATH_MONITOR)) return NULL;
    return (nw_path_t)nw_retain(monitor->current_path);
}

struct nw_error_s {
    nw_obj_hdr_t      hdr;
    nw_error_domain_t domain;
    int               code;
};

NW_EXPORT nw_error_t nw_error_create_posix(int code) {
    nw_error_t err = (nw_error_t)nw_obj_alloc(NW_KIND_ERROR, sizeof(struct nw_error_s), NULL);
    if (!err) return NULL;
    err->domain = nw_error_domain_posix;
    err->code   = code;
    return err;
}

NW_EXPORT nw_error_t nw_error_create_dns(int code) {
    nw_error_t err = (nw_error_t)nw_obj_alloc(NW_KIND_ERROR, sizeof(struct nw_error_s), NULL);
    if (!err) return NULL;
    err->domain = nw_error_domain_dns;
    err->code   = code;
    return err;
}

NW_EXPORT nw_error_t nw_error_create_tls(int code) {
    nw_error_t err = (nw_error_t)nw_obj_alloc(NW_KIND_ERROR, sizeof(struct nw_error_s), NULL);
    if (!err) return NULL;
    err->domain = nw_error_domain_tls;
    err->code   = code;
    return err;
}

NW_EXPORT nw_error_domain_t nw_error_get_error_domain(nw_error_t error) {
    if (!nw_obj_is_valid(error, NW_KIND_ERROR)) return nw_error_domain_invalid;
    return error->domain;
}

NW_EXPORT int nw_error_get_error_code(nw_error_t error) {
    if (!nw_obj_is_valid(error, NW_KIND_ERROR)) return 0;
    return error->code;
}

/* =========================================================================
 * Section 9: nw_connection, nw_data_transfer_report, nw_listener & nw_browser
 * ========================================================================= */

#define NW_CONN_RING_SIZE 16384u

struct nw_connection_s {
    nw_obj_hdr_t                         hdr;
    nw_endpoint_t                        endpoint;
    nw_parameters_t                      parameters;
    nw_path_t                            current_path;
    dispatch_queue_t                     queue;
    nw_connection_state_changed_handler_t state_handler;
    nw_connection_state_t                state;
    int                                  connected_socket;
    uint64_t                             sent_bytes;
    uint64_t                             sent_packets;
    uint64_t                             received_bytes;
    uint64_t                             received_packets;
    uint64_t                             retransmitted_bytes;
    uint8_t                              loopback_buf[NW_CONN_RING_SIZE];
    size_t                               loopback_head;
    size_t                               loopback_len;
};

static void nw_connection_dtor(void *ptr) {
    nw_connection_t c = (nw_connection_t)ptr;
    nw_release(c->endpoint);
    nw_release(c->parameters);
    nw_release(c->current_path);
}

static void nw_connection_notify_state(nw_connection_t conn, nw_connection_state_t new_state, nw_error_t err) {
    conn->state = new_state;
    if (conn->state_handler) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)conn->state_handler;
        if (blk->invoke) {
            void (*fn)(void *, int, nw_error_t) = (void (*)(void *, int, nw_error_t))blk->invoke;
            fn(conn->state_handler, (int)new_state, err);
        }
    }
}

NW_EXPORT nw_connection_t nw_connection_create(nw_endpoint_t endpoint, nw_parameters_t parameters) {
    nw_log_msg("nw_connection_create", endpoint ? nw_endpoint_get_description(endpoint) : "");
    nw_connection_t c = (nw_connection_t)nw_obj_alloc(
        NW_KIND_CONNECTION, sizeof(struct nw_connection_s), nw_connection_dtor);
    if (!c) return NULL;
    c->endpoint         = endpoint ? (nw_endpoint_t)nw_retain(endpoint)
                                   : nw_endpoint_create_host_with_numeric_port("127.0.0.1", 80);
    c->parameters       = parameters ? (nw_parameters_t)nw_retain(parameters) : nw_parameters_create();
    c->current_path     = nw_path_create_default();
    if (c->current_path && c->endpoint) {
        c->current_path->remote_endpoint = (nw_endpoint_t)nw_retain(c->endpoint);
    }
    c->state            = nw_connection_state_invalid;
    c->connected_socket = -1;
    return c;
}

NW_EXPORT nw_connection_t nw_connection_create_with_connected_socket_and_parameters(int connected_socket,
                                                                                    nw_parameters_t parameters)
{
    nw_log_msg("nw_connection_create_with_connected_socket_and_parameters", "");
    nw_endpoint_t ep = nw_endpoint_create_host_with_numeric_port("127.0.0.1", 0);
    nw_connection_t c = nw_connection_create(ep, parameters);
    nw_release(ep);
    if (c) {
        c->connected_socket = connected_socket;
        c->state            = nw_connection_state_ready;
    }
    return c;
}

NW_EXPORT nw_endpoint_t nw_connection_copy_endpoint(nw_connection_t connection) {
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return NULL;
    return (nw_endpoint_t)nw_retain(connection->endpoint);
}

NW_EXPORT nw_parameters_t nw_connection_copy_parameters(nw_connection_t connection) {
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return NULL;
    return (nw_parameters_t)nw_retain(connection->parameters);
}

NW_EXPORT nw_path_t nw_connection_copy_current_path(nw_connection_t connection) {
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return NULL;
    return (nw_path_t)nw_retain(connection->current_path);
}

NW_EXPORT void nw_connection_set_queue(nw_connection_t connection, dispatch_queue_t queue) {
    if (nw_obj_is_valid(connection, NW_KIND_CONNECTION)) connection->queue = queue;
}

NW_EXPORT void nw_connection_set_state_changed_handler(nw_connection_t connection,
                                                       nw_connection_state_changed_handler_t handler)
{
    if (nw_obj_is_valid(connection, NW_KIND_CONNECTION)) connection->state_handler = handler;
}

NW_EXPORT void nw_connection_start(nw_connection_t connection) {
    nw_log_msg("nw_connection_start", "");
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    if (connection->state == nw_connection_state_cancelled) return;
    nw_connection_notify_state(connection, nw_connection_state_preparing, NULL);
    nw_connection_notify_state(connection, nw_connection_state_ready, NULL);
}

NW_EXPORT void nw_connection_cancel(nw_connection_t connection) {
    nw_log_msg("nw_connection_cancel", "");
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    nw_connection_notify_state(connection, nw_connection_state_cancelled, NULL);
}

NW_EXPORT void nw_connection_force_cancel(nw_connection_t connection) {
    nw_log_msg("nw_connection_force_cancel", "");
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    connection->loopback_len  = 0;
    connection->loopback_head = 0;
    nw_connection_notify_state(connection, nw_connection_state_cancelled, NULL);
}

NW_EXPORT nw_connection_state_t nw_connection_get_state(nw_connection_t connection) {
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return nw_connection_state_invalid;
    return connection->state;
}

NW_EXPORT const char *nw_connection_state_to_string(nw_connection_state_t state) {
    switch (state) {
        case nw_connection_state_invalid:   return "invalid";
        case nw_connection_state_waiting:   return "waiting";
        case nw_connection_state_preparing: return "preparing";
        case nw_connection_state_ready:     return "ready";
        case nw_connection_state_failed:    return "failed";
        case nw_connection_state_cancelled: return "cancelled";
        default:                            return "unknown";
    }
}

NW_EXPORT void nw_connection_batch(nw_connection_t connection, dispatch_block_t batch_block) {
    nw_log_msg("nw_connection_batch", "");
    (void)connection;
    if (batch_block) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)batch_block;
        if (blk->invoke) {
            void (*fn)(void *) = (void (*)(void *))blk->invoke;
            fn(batch_block);
        }
    }
}

NW_EXPORT void nw_connection_send_bytes(nw_connection_t connection,
                                        const void *bytes,
                                        size_t length,
                                        nw_content_context_t context,
                                        bool is_complete)
{
    (void)is_complete;
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    if (bytes && length > 0) {
        size_t avail = NW_CONN_RING_SIZE - connection->loopback_len;
        size_t to_write = length < avail ? length : avail;
        for (size_t i = 0; i < to_write; i++) {
            size_t idx = (connection->loopback_head + connection->loopback_len + i) % NW_CONN_RING_SIZE;
            connection->loopback_buf[idx] = ((const uint8_t *)bytes)[i];
        }
        connection->loopback_len += to_write;
        connection->sent_bytes   += length;
        connection->sent_packets += 1u;
    } else if (length == 0) {
        connection->sent_packets += 1u;
    }
    if (context && nw_content_context_get_is_final(context)) {
        /* Final context marks half-close on stream */
        nw_log_msg("nw_connection_send_bytes", "final_send");
    }
}

NW_EXPORT size_t nw_connection_read_loopback(nw_connection_t connection,
                                             void *out_buf,
                                             size_t max_len)
{
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION) || !out_buf || max_len == 0) return 0;
    size_t to_read = max_len < connection->loopback_len ? max_len : connection->loopback_len;
    for (size_t i = 0; i < to_read; i++) {
        size_t idx = (connection->loopback_head + i) % NW_CONN_RING_SIZE;
        ((uint8_t *)out_buf)[i] = connection->loopback_buf[idx];
    }
    connection->loopback_head   = (connection->loopback_head + to_read) % NW_CONN_RING_SIZE;
    connection->loopback_len   -= to_read;
    if (to_read > 0) {
        connection->received_bytes   += to_read;
        connection->received_packets += 1u;
    }
    return to_read;
}

NW_EXPORT void nw_connection_send(nw_connection_t connection,
                                  dispatch_data_t content,
                                  nw_content_context_t context,
                                  bool is_complete,
                                  nw_connection_send_completion_t completion)
{
    nw_log_msg("nw_connection_send", "");
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    if (content) {
        connection->sent_bytes   += 64u;
        connection->sent_packets += 1u;
    } else {
        connection->sent_packets += 1u;
    }
    (void)context;
    (void)is_complete;
    if (completion && completion != _nw_connection_send_idempotent_content) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)completion;
        if (blk->invoke) {
            void (*fn)(void *, nw_error_t) = (void (*)(void *, nw_error_t))blk->invoke;
            fn(completion, NULL);
        }
    }
}

NW_EXPORT void nw_connection_receive(nw_connection_t connection,
                                     uint32_t minimum_incomplete_length,
                                     uint32_t maximum_length,
                                     nw_connection_receive_completion_t completion)
{
    nw_log_msg("nw_connection_receive", "");
    (void)minimum_incomplete_length;
    (void)maximum_length;
    if (!nw_obj_is_valid(connection, NW_KIND_CONNECTION)) return;
    if (completion) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)completion;
        if (blk->invoke) {
            void (*fn)(void *, dispatch_data_t, nw_content_context_t, bool, nw_error_t) =
                (void (*)(void *, dispatch_data_t, nw_content_context_t, bool, nw_error_t))blk->invoke;
            fn(completion, NULL, NW_CONNECTION_DEFAULT_MESSAGE_CONTEXT, true, NULL);
        }
    }
}

NW_EXPORT void nw_connection_receive_message(nw_connection_t connection,
                                             nw_connection_receive_completion_t completion)
{
    nw_connection_receive(connection, 1u, 65536u, completion);
}

struct nw_data_transfer_report_s {
    nw_obj_hdr_t    hdr;
    nw_connection_t connection;
    bool            collected;
    uint64_t        sent_bytes;
    uint64_t        sent_packets;
    uint64_t        received_bytes;
    uint64_t        received_packets;
    uint64_t        retransmitted_bytes;
};

static void nw_transfer_report_dtor(void *ptr) {
    nw_data_transfer_report_t r = (nw_data_transfer_report_t)ptr;
    nw_release(r->connection);
}

NW_EXPORT nw_data_transfer_report_t nw_connection_create_new_data_transfer_report(nw_connection_t connection) {
    nw_log_msg("nw_connection_create_new_data_transfer_report", "");
    nw_data_transfer_report_t r = (nw_data_transfer_report_t)nw_obj_alloc(
        NW_KIND_TRANSFER_REPORT, sizeof(struct nw_data_transfer_report_s), nw_transfer_report_dtor);
    if (!r) return NULL;
    if (nw_obj_is_valid(connection, NW_KIND_CONNECTION)) {
        r->connection          = (nw_connection_t)nw_retain(connection);
        r->sent_bytes          = connection->sent_bytes;
        r->sent_packets        = connection->sent_packets;
        r->received_bytes      = connection->received_bytes;
        r->received_packets    = connection->received_packets;
        r->retransmitted_bytes = connection->retransmitted_bytes;
    }
    return r;
}

NW_EXPORT void nw_data_transfer_report_collect(nw_data_transfer_report_t report,
                                               dispatch_queue_t queue,
                                               nw_data_transfer_report_collect_block_t collect_block)
{
    nw_log_msg("nw_data_transfer_report_collect", "");
    (void)queue;
    if (!nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT)) return;
    if (report->connection) {
        report->sent_bytes          = report->connection->sent_bytes;
        report->sent_packets        = report->connection->sent_packets;
        report->received_bytes      = report->connection->received_bytes;
        report->received_packets    = report->connection->received_packets;
        report->retransmitted_bytes = report->connection->retransmitted_bytes;
    }
    report->collected = true;
    if (collect_block) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)collect_block;
        if (blk->invoke) {
            void (*fn)(void *, nw_data_transfer_report_t) =
                (void (*)(void *, nw_data_transfer_report_t))blk->invoke;
            fn(collect_block, report);
        }
    }
}

NW_EXPORT uint64_t nw_data_transfer_report_get_sent_ip_packet_count(nw_data_transfer_report_t report, uint32_t path_index) {
    (void)path_index;
    return nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT) ? report->sent_packets : 0u;
}

NW_EXPORT uint64_t nw_data_transfer_report_get_received_ip_packet_count(nw_data_transfer_report_t report, uint32_t path_index) {
    (void)path_index;
    return nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT) ? report->received_packets : 0u;
}

NW_EXPORT uint64_t nw_data_transfer_report_get_sent_transport_byte_count(nw_data_transfer_report_t report, uint32_t path_index) {
    (void)path_index;
    return nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT) ? report->sent_bytes : 0u;
}

NW_EXPORT uint64_t nw_data_transfer_report_get_received_transport_byte_count(nw_data_transfer_report_t report, uint32_t path_index) {
    (void)path_index;
    return nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT) ? report->received_bytes : 0u;
}

NW_EXPORT uint64_t nw_data_transfer_report_get_sent_transport_retransmitted_byte_count(nw_data_transfer_report_t report, uint32_t path_index) {
    (void)path_index;
    return nw_obj_is_valid(report, NW_KIND_TRANSFER_REPORT) ? report->retransmitted_bytes : 0u;
}

static volatile uint32_t g_ephemeral_port_seq = 49152u;

struct nw_listener_s {
    nw_obj_hdr_t                        hdr;
    nw_parameters_t                     parameters;
    dispatch_queue_t                    queue;
    nw_listener_state_changed_handler_t state_handler;
    nw_listener_new_connection_handler_t new_conn_handler;
    nw_listener_state_t                 state;
    uint16_t                            port;
};

static void nw_listener_dtor(void *ptr) {
    nw_listener_t l = (nw_listener_t)ptr;
    nw_release(l->parameters);
}

static void nw_listener_notify_state(nw_listener_t listener, nw_listener_state_t state, nw_error_t err) {
    listener->state = state;
    if (listener->state_handler) {
        const nw_objc_block_literal_t *blk = (const nw_objc_block_literal_t *)listener->state_handler;
        if (blk->invoke) {
            void (*fn)(void *, int, nw_error_t) = (void (*)(void *, int, nw_error_t))blk->invoke;
            fn(listener->state_handler, (int)state, err);
        }
    }
}

NW_EXPORT nw_listener_t nw_listener_create_with_port(const char *port, nw_parameters_t parameters) {
    nw_log_msg("nw_listener_create_with_port", port ? port : "0");
    nw_listener_t l = (nw_listener_t)nw_obj_alloc(
        NW_KIND_LISTENER, sizeof(struct nw_listener_s), nw_listener_dtor);
    if (!l) return NULL;
    l->parameters = parameters ? (nw_parameters_t)nw_retain(parameters) : nw_parameters_create();
    l->port       = nw_parse_port_str(port);
    if (l->port == 0 && l->parameters && l->parameters->local_endpoint) {
        l->port = l->parameters->local_endpoint->port;
    }
    l->state = nw_listener_state_invalid;
    return l;
}

NW_EXPORT nw_listener_t nw_listener_create(nw_parameters_t parameters) {
    return nw_listener_create_with_port(NULL, parameters);
}

NW_EXPORT void nw_listener_set_queue(nw_listener_t listener, dispatch_queue_t queue) {
    if (nw_obj_is_valid(listener, NW_KIND_LISTENER)) listener->queue = queue;
}

NW_EXPORT void nw_listener_set_state_changed_handler(nw_listener_t listener,
                                                     nw_listener_state_changed_handler_t handler)
{
    if (nw_obj_is_valid(listener, NW_KIND_LISTENER)) listener->state_handler = handler;
}

NW_EXPORT void nw_listener_set_new_connection_handler(nw_listener_t listener,
                                                      nw_listener_new_connection_handler_t handler)
{
    if (nw_obj_is_valid(listener, NW_KIND_LISTENER)) listener->new_conn_handler = handler;
}

NW_EXPORT uint16_t nw_listener_get_port(nw_listener_t listener) {
    if (!nw_obj_is_valid(listener, NW_KIND_LISTENER)) return 0;
    return listener->port;
}

NW_EXPORT nw_listener_state_t nw_listener_get_state(nw_listener_t listener) {
    if (!nw_obj_is_valid(listener, NW_KIND_LISTENER)) return nw_listener_state_invalid;
    return listener->state;
}

NW_EXPORT void nw_listener_start(nw_listener_t listener) {
    nw_log_msg("nw_listener_start", "");
    if (!nw_obj_is_valid(listener, NW_KIND_LISTENER)) return;
    if (listener->state == nw_listener_state_cancelled) return;
    if (listener->port == 0) {
        uint32_t p = __atomic_fetch_add(&g_ephemeral_port_seq, 1u, __ATOMIC_RELAXED);
        listener->port = (uint16_t)(49152u + (p % 16000u));
    }
    nw_listener_notify_state(listener, nw_listener_state_ready, NULL);
}

NW_EXPORT void nw_listener_cancel(nw_listener_t listener) {
    nw_log_msg("nw_listener_cancel", "");
    if (!nw_obj_is_valid(listener, NW_KIND_LISTENER)) return;
    nw_listener_notify_state(listener, nw_listener_state_cancelled, NULL);
}

struct nw_browse_descriptor_s {
    nw_obj_hdr_t hdr;
    char         type[64];
    char         domain[64];
};

NW_EXPORT nw_browse_descriptor_t nw_browse_descriptor_create_bonjour_service(const char *type, const char *domain) {
    nw_log_msg("nw_browse_descriptor_create_bonjour_service", type ? type : "");
    nw_browse_descriptor_t d = (nw_browse_descriptor_t)nw_obj_alloc(
        NW_KIND_BROWSE_DESC, sizeof(struct nw_browse_descriptor_s), NULL);
    if (!d) return NULL;
    nw_strlcpy(d->type, type ? type : "_http._tcp", sizeof(d->type));
    nw_strlcpy(d->domain, domain ? domain : "local.", sizeof(d->domain));
    return d;
}

struct nw_browser_s {
    nw_obj_hdr_t           hdr;
    nw_browse_descriptor_t descriptor;
    nw_parameters_t        parameters;
    dispatch_queue_t       queue;
    bool                   started;
    bool                   cancelled;
};

static void nw_browser_dtor(void *ptr) {
    nw_browser_t b = (nw_browser_t)ptr;
    nw_release(b->descriptor);
    nw_release(b->parameters);
}

NW_EXPORT nw_browser_t nw_browser_create(nw_browse_descriptor_t descriptor, nw_parameters_t parameters) {
    nw_log_msg("nw_browser_create", "");
    nw_browser_t b = (nw_browser_t)nw_obj_alloc(
        NW_KIND_BROWSER, sizeof(struct nw_browser_s), nw_browser_dtor);
    if (!b) return NULL;
    b->descriptor = (nw_browse_descriptor_t)nw_retain(descriptor);
    b->parameters = parameters ? (nw_parameters_t)nw_retain(parameters) : nw_parameters_create();
    return b;
}

NW_EXPORT void nw_browser_set_queue(nw_browser_t browser, dispatch_queue_t queue) {
    if (nw_obj_is_valid(browser, NW_KIND_BROWSER)) browser->queue = queue;
}

NW_EXPORT void nw_browser_start(nw_browser_t browser) {
    if (nw_obj_is_valid(browser, NW_KIND_BROWSER) && !browser->cancelled) browser->started = true;
}

NW_EXPORT void nw_browser_cancel(nw_browser_t browser) {
    if (nw_obj_is_valid(browser, NW_KIND_BROWSER)) {
        browser->cancelled = true;
        browser->started   = false;
    }
}

