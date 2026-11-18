#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct os_log_s *os_log_t;
typedef struct os_log_store_s os_log_store_t;
typedef struct os_log_entry_s os_log_entry_t;

extern os_log_t _os_log_create(const char *subsystem, const char *category);
extern void     os_log_set_enabled_mask(os_log_t log, uint32_t mask);
extern bool     _os_log_type_enabled(os_log_t log, uint8_t type);
extern void     _os_log_impl(void *dso, os_log_t log, uint8_t type, const char *fmt, ...);
extern void     _os_log_error_impl(void *dso, os_log_t log, uint8_t type, const char *fmt, ...);
extern void     _os_log_debug_impl(void *dso, os_log_t log, uint8_t type, const char *fmt, ...);
extern uint64_t os_signpost_id_generate(os_log_t log);
extern uint64_t os_signpost_id_make_with_pointer(os_log_t log, const void *ptr);
extern bool     os_signpost_enabled(os_log_t log);
extern void     _os_signpost_emit_with_name_impl(void *dso, os_log_t log, uint8_t t, uint64_t id, const char *name, const char *fmt, ...);
extern os_log_store_t       *OSLogStore_create_local(void);
extern void                  OSLogStore_destroy(os_log_store_t *st);
extern void                  OSLogStore_reset_ring(void);
extern size_t                OSLogStore_count(const os_log_store_t *st);
extern const os_log_entry_t *OSLogStore_get_entry(const os_log_store_t *st, size_t idx);
extern const char           *OSLogEntryLog_get_composed_message(const os_log_entry_t *e);
extern const char           *OSLogEntryLog_get_subsystem(const os_log_entry_t *e);
extern const char           *OSLogEntryLog_get_category(const os_log_entry_t *e);
extern uint8_t               OSLogEntryLog_get_level(const os_log_entry_t *e);

#define CHECK(cond)                                                      \
    do {                                                                 \
        if (!(cond)) {                                                   \
            fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                    \
        }                                                                \
    } while (0)

int main(void) {
    printf("=== Running OSLog Additions Test Suite (7 test cases) ===\n");
    OSLogStore_reset_ring();

    /* 1. Handle deduplication */
    os_log_t h1 = _os_log_create("com.apple.dt.Xcode", "BuildSystem");
    os_log_t h2 = _os_log_create("com.apple.dt.Xcode", "BuildSystem");
    os_log_t h3 = _os_log_create("com.apple.dt.Xcode", "Indexer");
    CHECK(h1 != NULL && h1 == h2 && h1 != h3);
    printf("  [PASS 1] _os_log_create subsystem/category handle interning\n");

    /* 2. Default level mask (DEBUG disabled by default, ERROR/DEFAULT enabled) */
    CHECK(_os_log_type_enabled(h1, 0x00) == true);
    CHECK(_os_log_type_enabled(h1, 0x10) == true);
    CHECK(_os_log_type_enabled(h1, 0x02) == false);
    printf("  [PASS 2] _os_log_type_enabled default severity filtering\n");

    /* 3. Suppressed DEBUG vs recorded DEFAULT & ERROR messages */
    _os_log_debug_impl(NULL, h1, 0x02, "debug-ignored %d", 1);
    _os_log_impl(NULL, h1, 0x00, "Target %s compiled in %d ms", "AppCore", 42);
    _os_log_error_impl(NULL, h3, 0x10, "Missing header %s", "Foo.h");
    os_log_store_t *store = OSLogStore_create_local();
    CHECK(store != NULL && OSLogStore_count(store) == 2u);
    printf("  [PASS 3] _os_log_impl / _os_log_error_impl capture & DEBUG filtering\n");

    /* 4. OSLogEntryLog inspection */
    const os_log_entry_t *e0 = OSLogStore_get_entry(store, 0);
    const os_log_entry_t *e1 = OSLogStore_get_entry(store, 1);
    CHECK(strcmp(OSLogEntryLog_get_composed_message(e0), "Target AppCore compiled in 42 ms") == 0);
    CHECK(strcmp(OSLogEntryLog_get_category(e0), "BuildSystem") == 0);
    CHECK(OSLogEntryLog_get_level(e1) == 0x10);
    CHECK(strcmp(OSLogEntryLog_get_subsystem(e1), "com.apple.dt.Xcode") == 0);
    OSLogStore_destroy(store);
    printf("  [PASS 4] OSLogStore & OSLogEntryLog message/subsystem/level queries\n");

    /* 5. Dynamic DEBUG enablement */
    os_log_set_enabled_mask(h1, 0xffu);
    CHECK(_os_log_type_enabled(h1, 0x02) == true);
    _os_log_debug_impl(NULL, h1, 0x02, "debug-captured %d", 99);
    store = OSLogStore_create_local();
    CHECK(OSLogStore_count(store) == 3u);
    OSLogStore_destroy(store);
    printf("  [PASS 5] Dynamic os_log_set_enabled_mask enables DEBUG capture\n");

    /* 6. Signpost ID generation & pointer IDs */
    uint64_t sp1 = os_signpost_id_generate(h1);
    uint64_t sp2 = os_signpost_id_generate(h1);
    CHECK(sp2 > sp1 && os_signpost_enabled(h1));
    uint64_t sp_ptr = os_signpost_id_make_with_pointer(h1, h1);
    CHECK(sp_ptr == (uint64_t)(uintptr_t)h1);
    printf("  [PASS 6] os_signpost_id_generate & os_signpost_id_make_with_pointer\n");

    /* 7. Signpost emission into OSLogStore */
    _os_signpost_emit_with_name_impl(NULL, h1, 1, sp1, "LinkBinary", "objs=%d", 17);
    store = OSLogStore_create_local();
    CHECK(OSLogStore_count(store) == 4u);
    const os_log_entry_t *sp_entry = OSLogStore_get_entry(store, 3);
    CHECK(strstr(OSLogEntryLog_get_composed_message(sp_entry), "LinkBinary") != NULL);
    OSLogStore_destroy(store);
    printf("  [PASS 7] _os_signpost_emit_with_name_impl structured signpost logging\n");

    printf("=== ALL 7 / 7 OSLOG TESTS PASSED ===\n");
    return 0;
}
