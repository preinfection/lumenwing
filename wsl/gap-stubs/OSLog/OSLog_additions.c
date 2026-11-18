/*
 * OSLog_additions.c — Substantive OSLog.framework & os_log/signpost engine
 *
 * Implements `_os_log_create`, `_os_log_impl`, `_os_log_error_impl`,
 * `_os_log_fault_impl`, `_os_log_debug_impl`, `_os_log_type_enabled`,
 * `os_signpost_*`, and an in-memory circular `OSLogStore` / `OSLogEntryLog`
 * store (including exported class symbols `_OBJC_CLASS_$_OSLogStore` and
 * `_OBJC_CLASS_$_OSLogEntryLog` required by Xcode 27.2).
 */

#define _GNU_SOURCE
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define OSLOG_EXPORT __attribute__((visibility("default")))

/* Darwin os_log_type_t levels */
#define OS_LOG_TYPE_DEFAULT 0x00
#define OS_LOG_TYPE_INFO    0x01
#define OS_LOG_TYPE_DEBUG   0x02
#define OS_LOG_TYPE_ERROR   0x10
#define OS_LOG_TYPE_FAULT   0x11

struct os_log_s {
    uint32_t magic;
    uint32_t enabled_mask;
    char     subsystem[64];
    char     category[64];
};

struct os_log_entry_s {
    uint64_t timestamp_ns;
    uint8_t  level;
    char     subsystem[64];
    char     category[64];
    char     composed_message[256];
};

#define OSLOG_HANDLE_CAP 128
#define OSLOG_RING_CAP   256
#define OSLOG_MAGIC      0x4f534c47u /* 'OSLG' */

static volatile uint32_t     g_oslog_lock = 0;
static struct os_log_s       g_handles[OSLOG_HANDLE_CAP];
static size_t                g_handle_count = 0;
static struct os_log_entry_s g_ring[OSLOG_RING_CAP];
static size_t                g_ring_write_idx = 0;
static size_t                g_ring_total = 0;
static volatile uint64_t     g_next_signpost_id = 0x1000ULL;

OSLOG_EXPORT struct os_log_s _os_log_default = {
    .magic = OSLOG_MAGIC,
    .enabled_mask = 0xffu,
    .subsystem = "com.apple.default",
    .category = "default",
};

/* Export Objective-C class anchor symbols imported by Xcode 27.2 */
struct oslog_objc_class_stub {
    void *isa;
    void *superclass;
    void *cache_buckets;
    void *cache_mask;
    uintptr_t data;
};

#if defined(__APPLE__)
OSLOG_EXPORT struct oslog_objc_class_stub OBJC_CLASS_OSLogStore
    __asm__("_OBJC_CLASS_$_OSLogStore") = {0};
OSLOG_EXPORT struct oslog_objc_class_stub OBJC_METACLASS_OSLogStore
    __asm__("_OBJC_METACLASS_$_OSLogStore") = {0};
OSLOG_EXPORT struct oslog_objc_class_stub OBJC_CLASS_OSLogEntryLog
    __asm__("_OBJC_CLASS_$_OSLogEntryLog") = {0};
OSLOG_EXPORT struct oslog_objc_class_stub OBJC_METACLASS_OSLogEntryLog
    __asm__("_OBJC_METACLASS_$_OSLogEntryLog") = {0};
#else
OSLOG_EXPORT struct oslog_objc_class_stub _OBJC_CLASS_$_OSLogStore = {0};
OSLOG_EXPORT struct oslog_objc_class_stub _OBJC_METACLASS_$_OSLogStore = {0};
OSLOG_EXPORT struct oslog_objc_class_stub _OBJC_CLASS_$_OSLogEntryLog = {0};
OSLOG_EXPORT struct oslog_objc_class_stub _OBJC_METACLASS_$_OSLogEntryLog = {0};
#endif

static void oslog_lock(void) {
    while (__atomic_exchange_n(&g_oslog_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {}
}

static void oslog_unlock(void) {
    __atomic_store_n(&g_oslog_lock, 0u, __ATOMIC_RELEASE);
}

static uint32_t level_to_bit(uint8_t type) {
    switch (type) {
        case OS_LOG_TYPE_DEFAULT: return 1u << 0;
        case OS_LOG_TYPE_INFO:    return 1u << 1;
        case OS_LOG_TYPE_DEBUG:   return 1u << 2;
        case OS_LOG_TYPE_ERROR:   return 1u << 3;
        case OS_LOG_TYPE_FAULT:   return 1u << 4;
        default:                  return 1u << 0;
    }
}

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

OSLOG_EXPORT struct os_log_s *_os_log_create(const char *subsystem, const char *category) {
    const char *sub = subsystem ? subsystem : "com.apple.anonymous";
    const char *cat = category ? category : "default";

    oslog_lock();
    for (size_t i = 0; i < g_handle_count; i++) {
        if (strcmp(g_handles[i].subsystem, sub) == 0 &&
            strcmp(g_handles[i].category, cat) == 0) {
            struct os_log_s *existing = &g_handles[i];
            oslog_unlock();
            return existing;
        }
    }
    if (g_handle_count >= OSLOG_HANDLE_CAP) {
        oslog_unlock();
        return &_os_log_default;
    }
    struct os_log_s *h = &g_handles[g_handle_count++];
    h->magic = OSLOG_MAGIC;
    /* Default enables DEFAULT, INFO, ERROR, FAULT (bits 0,1,3,4 = 0x1b); DEBUG opt-in */
    h->enabled_mask = 0x1bu;
    snprintf(h->subsystem, sizeof(h->subsystem), "%s", sub);
    snprintf(h->category, sizeof(h->category), "%s", cat);
    oslog_unlock();
    return h;
}

OSLOG_EXPORT void os_log_set_enabled_mask(struct os_log_s *log, uint32_t mask) {
    struct os_log_s *target = (log && log->magic == OSLOG_MAGIC) ? log : &_os_log_default;
    __atomic_store_n(&target->enabled_mask, mask, __ATOMIC_RELEASE);
}

OSLOG_EXPORT bool _os_log_type_enabled(struct os_log_s *log, uint8_t type) {
    const struct os_log_s *target = (log && log->magic == OSLOG_MAGIC) ? log : &_os_log_default;
    uint32_t mask = __atomic_load_n(&target->enabled_mask, __ATOMIC_ACQUIRE);
    return (mask & level_to_bit(type)) != 0u;
}

static void record_log_entry(struct os_log_s *log, uint8_t type, const char *fmt, va_list ap) {
    const struct os_log_s *target = (log && log->magic == OSLOG_MAGIC) ? log : &_os_log_default;
    if (!_os_log_type_enabled((struct os_log_s *)(uintptr_t)target, type)) {
        return;
    }
    char rendered[256];
    if (fmt != NULL) {
        vsnprintf(rendered, sizeof(rendered), fmt, ap);
    } else {
        rendered[0] = '\0';
    }

    oslog_lock();
    struct os_log_entry_s *slot = &g_ring[g_ring_write_idx % OSLOG_RING_CAP];
    slot->timestamp_ns = now_ns();
    slot->level = type;
    snprintf(slot->subsystem, sizeof(slot->subsystem), "%s", target->subsystem);
    snprintf(slot->category, sizeof(slot->category), "%s", target->category);
    snprintf(slot->composed_message, sizeof(slot->composed_message), "%s", rendered);
    g_ring_write_idx++;
    if (g_ring_total < OSLOG_RING_CAP) g_ring_total++;
    oslog_unlock();
}

OSLOG_EXPORT void _os_log_impl(void *dso, struct os_log_s *log, uint8_t type, const char *format, ...) {
    (void)dso;
    va_list ap;
    va_start(ap, format);
    record_log_entry(log, type, format, ap);
    va_end(ap);
}

OSLOG_EXPORT void _os_log_error_impl(void *dso, struct os_log_s *log, uint8_t type, const char *format, ...) {
    (void)dso;
    (void)type;
    va_list ap;
    va_start(ap, format);
    record_log_entry(log, OS_LOG_TYPE_ERROR, format, ap);
    va_end(ap);
}

OSLOG_EXPORT void _os_log_fault_impl(void *dso, struct os_log_s *log, uint8_t type, const char *format, ...) {
    (void)dso;
    (void)type;
    va_list ap;
    va_start(ap, format);
    record_log_entry(log, OS_LOG_TYPE_FAULT, format, ap);
    va_end(ap);
}

OSLOG_EXPORT void _os_log_debug_impl(void *dso, struct os_log_s *log, uint8_t type, const char *format, ...) {
    (void)dso;
    (void)type;
    va_list ap;
    va_start(ap, format);
    record_log_entry(log, OS_LOG_TYPE_DEBUG, format, ap);
    va_end(ap);
}

/* =========================================================================
 * Signpost Support (`os_signpost_*`)
 * ========================================================================= */
OSLOG_EXPORT uint64_t os_signpost_id_generate(struct os_log_s *log) {
    (void)log;
    return __atomic_add_fetch(&g_next_signpost_id, 1ULL, __ATOMIC_RELAXED);
}

OSLOG_EXPORT uint64_t os_signpost_id_make_with_pointer(struct os_log_s *log, const void *ptr) {
    (void)log;
    if (ptr == NULL) return 0ULL;
    uintptr_t v = (uintptr_t)ptr;
    return (v == ~0ULL) ? (~0ULL - 1ULL) : (uint64_t)v;
}

OSLOG_EXPORT bool os_signpost_enabled(struct os_log_s *log) {
    return _os_log_type_enabled(log, OS_LOG_TYPE_INFO);
}

OSLOG_EXPORT void _os_signpost_emit_with_name_impl(
    void *dso,
    struct os_log_s *log,
    uint8_t sp_type,
    uint64_t spid,
    const char *name,
    const char *format,
    ...
) {
    (void)dso;
    (void)sp_type;
    char msg[256];
    char body[160] = {0};
    if (format != NULL) {
        va_list ap;
        va_start(ap, format);
        vsnprintf(body, sizeof(body), format, ap);
        va_end(ap);
    }
    snprintf(msg, sizeof(msg), "[signpost:%s id=0x%llx] %s",
             name ? name : "unnamed", (unsigned long long)spid, body);
    _os_log_impl(NULL, log, OS_LOG_TYPE_INFO, "%s", msg);
}

/* =========================================================================
 * `OSLogStore` & `OSLogEntryLog` Query Helpers
 * ========================================================================= */
struct os_log_store_s {
    size_t snapshot_count;
    struct os_log_entry_s entries[OSLOG_RING_CAP];
};

OSLOG_EXPORT struct os_log_store_s *OSLogStore_create_local(void) {
    struct os_log_store_s *st = (struct os_log_store_s *)calloc(1, sizeof(*st));
    if (st == NULL) return NULL;
    oslog_lock();
    st->snapshot_count = g_ring_total;
    size_t start = (g_ring_write_idx >= g_ring_total) ? (g_ring_write_idx - g_ring_total) : 0u;
    for (size_t i = 0; i < g_ring_total; i++) {
        st->entries[i] = g_ring[(start + i) % OSLOG_RING_CAP];
    }
    oslog_unlock();
    return st;
}

OSLOG_EXPORT void OSLogStore_destroy(struct os_log_store_s *st) {
    free(st);
}

OSLOG_EXPORT void OSLogStore_reset_ring(void) {
    oslog_lock();
    g_ring_write_idx = 0;
    g_ring_total = 0;
    oslog_unlock();
}

OSLOG_EXPORT size_t OSLogStore_count(const struct os_log_store_s *st) {
    return st ? st->snapshot_count : 0u;
}

OSLOG_EXPORT const struct os_log_entry_s *OSLogStore_get_entry(const struct os_log_store_s *st, size_t idx) {
    if (st == NULL || idx >= st->snapshot_count) return NULL;
    return &st->entries[idx];
}

OSLOG_EXPORT const char *OSLogEntryLog_get_composed_message(const struct os_log_entry_s *e) {
    return e ? e->composed_message : NULL;
}

OSLOG_EXPORT const char *OSLogEntryLog_get_subsystem(const struct os_log_entry_s *e) {
    return e ? e->subsystem : NULL;
}

OSLOG_EXPORT const char *OSLogEntryLog_get_category(const struct os_log_entry_s *e) {
    return e ? e->category : NULL;
}

OSLOG_EXPORT uint8_t OSLogEntryLog_get_level(const struct os_log_entry_s *e) {
    return e ? e->level : 0u;
}
