/*
 * swiftcore_testing.c — Swift Diagnostics, Typed-Throw Hook, Never Codable
 * Witnesses, & Swift `Testing` Framework (`#expect` / `Attachment`) Runtime
 */
#include "swiftcore_common.h"
#include <pthread.h>
#include <setjmp.h>
#include <stdio.h>

/* -------------------------------------------------------------------------
 * 1. Diagnostics, Trap Recovery Hook, & Typed Throws
 * ------------------------------------------------------------------------- */
static __thread sigjmp_buf *g_trap_jmp_buf = NULL;
static uint64_t g_unavailable_trap_count = 0;
static uint64_t g_unimplemented_init_count = 0;
static char g_last_diagnostic[256];

static const void *g_last_typed_error_val = NULL;
static const void *g_last_typed_error_type = NULL;
static const void *g_last_typed_error_wtable = NULL;
static uint64_t g_typed_throw_count = 0;

SC_VISIBLE void sc_testing_set_trap_recovery(void *sigjmp_ptr) {
    g_trap_jmp_buf = (sigjmp_buf *)sigjmp_ptr;
}

SC_VISIBLE uint64_t sc_testing_get_unavailable_count(void) {
    return __atomic_load_n(&g_unavailable_trap_count, __ATOMIC_ACQUIRE);
}

SC_VISIBLE uint64_t sc_testing_get_typed_throw_count(void) {
    return __atomic_load_n(&g_typed_throw_count, __ATOMIC_ACQUIRE);
}

SC_VISIBLE const char *sc_testing_get_last_diagnostic(void) {
    return g_last_diagnostic;
}

/* _diagnoseUnavailableCodeReached() -> Never */
SC_VISIBLE void sc_diagnoseUnavailableCodeReached(void) {
    __atomic_add_fetch(&g_unavailable_trap_count, 1ULL, __ATOMIC_RELAXED);
    snprintf(g_last_diagnostic, sizeof(g_last_diagnostic),
             "Fatal error: Unavailable code reached");
    if (g_trap_jmp_buf) {
        siglongjmp(*g_trap_jmp_buf, 1);
    }
    abort();
}
SC_EXPORT_FUNC(
    sc_diagnoseUnavailableCodeReached,
    "_$ss31_diagnoseUnavailableCodeReacheds5NeverOyF",
    "$ss31_diagnoseUnavailableCodeReacheds5NeverOyF"
);

/* _swift_stdlib_reportUnimplementedInitializer (Apple OutputStubs.cpp signature) */
SC_VISIBLE void sc_swift_stdlib_reportUnimplementedInitializer(
    const unsigned char *class_name,
    intptr_t class_name_len,
    const unsigned char *init_name,
    intptr_t init_name_len,
    uint32_t flags
) {
    (void)flags;
    __atomic_add_fetch(&g_unimplemented_init_count, 1ULL, __ATOMIC_RELAXED);
    int c_len = (class_name && class_name_len > 0) ? (int)class_name_len : 7;
    int i_len = (init_name && init_name_len > 0) ? (int)init_name_len : 6;
    snprintf(
        g_last_diagnostic,
        sizeof(g_last_diagnostic),
        "Fatal error: Use of unimplemented initializer '%.*s' for class '%.*s'",
        i_len, init_name ? (const char *)init_name : "init()",
        c_len, class_name ? (const char *)class_name : "Unknown"
    );
}
SC_EXPORT_FUNC(
    sc_swift_stdlib_reportUnimplementedInitializer,
    "_swift_stdlib_reportUnimplementedInitializer",
    "swift_stdlib_reportUnimplementedInitializer"
);

/* Swift 6 typed throws debugger hook (`_swift_willThrowTypedImpl` & `__swift_willThrowTypedImpl`) */
SC_VISIBLE void sc_swift_willThrowTypedImpl(
    void *error_value,
    const void *error_type_meta,
    const void *error_witness_table
) {
    g_last_typed_error_val = error_value;
    g_last_typed_error_type = error_type_meta;
    g_last_typed_error_wtable = error_witness_table;
    __atomic_add_fetch(&g_typed_throw_count, 1ULL, __ATOMIC_RELAXED);
}
SC_EXPORT_FUNC(
    sc_swift_willThrowTypedImpl,
    "_swift_willThrowTypedImpl",
    "swift_willThrowTypedImpl"
);
#ifndef __APPLE__
SC_EXPORT_FUNC_SINGLE(sc_swift_willThrowTypedImpl, "__swift_willThrowTypedImpl");
#endif

/* `Never: Encodable` and `Never: Decodable` witness tables */
SC_VISIBLE const void *sc_Never_Encodable_WP[2] = { NULL, NULL };
SC_EXPORT_DATA(sc_Never_Encodable_WP, "_$ss5NeverOSEsWP", "$ss5NeverOSEsWP");

SC_VISIBLE const void *sc_Never_Decodable_WP[2] = { NULL, NULL };
SC_EXPORT_DATA(sc_Never_Decodable_WP, "_$ss5NeverOSesWP", "$ss5NeverOSesWP");

/* -------------------------------------------------------------------------
 * 2. Swift `Testing` Framework (`Expectation`, `Attachment`, `Attachable`) Glue
 * ------------------------------------------------------------------------- */
typedef struct ScTestingState {
    uint64_t total_expectations;
    uint64_t passed_expectations;
    uint64_t failed_expectations;
    char last_failure_expr[192];
} ScTestingState;

static ScTestingState g_testing_state;
static pthread_mutex_t g_testing_lock = PTHREAD_MUTEX_INITIALIZER;

SC_VISIBLE void sc_testing_reset(void) {
    pthread_mutex_lock(&g_testing_lock);
    memset(&g_testing_state, 0, sizeof(g_testing_state));
    pthread_mutex_unlock(&g_testing_lock);
}

SC_VISIBLE bool sc_testing_record_expectation(bool condition, const char *expr_cstr) {
    pthread_mutex_lock(&g_testing_lock);
    g_testing_state.total_expectations++;
    if (condition) {
        g_testing_state.passed_expectations++;
    } else {
        g_testing_state.failed_expectations++;
        snprintf(g_testing_state.last_failure_expr,
                 sizeof(g_testing_state.last_failure_expr),
                 "%s", expr_cstr ? expr_cstr : "false");
    }
    pthread_mutex_unlock(&g_testing_lock);
    return condition;
}

SC_VISIBLE uint64_t sc_testing_failed_count(void) {
    pthread_mutex_lock(&g_testing_lock);
    uint64_t f = g_testing_state.failed_expectations;
    pthread_mutex_unlock(&g_testing_lock);
    return f;
}

SC_VISIBLE const SwiftContextDescriptor sc_Testing_Attachable_Mp = {
    .flags = 0x00000043U, .parent = 0, .name = "Attachable", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_Testing_Attachable_Mp, "_$s7Testing10AttachableMp", "$s7Testing10AttachableMp");

static const uintptr_t g_testing_attachment_meta[2] = { 0x200U, (uintptr_t)&sc_Testing_Attachable_Mp };
SC_VISIBLE SwiftMetadataResponse sc_Testing_Attachment_Ma(uintptr_t req, const void *val_meta) {
    (void)req; (void)val_meta;
    SwiftMetadataResponse r = { g_testing_attachment_meta, 0 };
    return r;
}
SC_EXPORT_FUNC(sc_Testing_Attachment_Ma, "_$s7Testing10AttachmentVMa", "$s7Testing10AttachmentVMa");

SC_VISIBLE SwiftString sc_Testing_Attachment_preferredName(const void *attachment_ptr) {
    (void)attachment_ptr;
    return sc_string_from_cstr("attachment.bin");
}
SC_EXPORT_FUNC(
    sc_Testing_Attachment_preferredName,
    "_$s7Testing10AttachmentVAARi_zrlE13preferredNameSSvg",
    "$s7Testing10AttachmentVAARi_zrlE13preferredNameSSvg"
);

SC_VISIBLE SwiftString sc_Testing_Expectation_mismatchedErrorDescription(const void *snapshot_ptr) {
    (void)snapshot_ptr;
    pthread_mutex_lock(&g_testing_lock);
    bool has_fail = g_testing_state.failed_expectations > 0;
    char msg[224];
    if (has_fail) {
        snprintf(msg, sizeof(msg), "Expectation failed: %s", g_testing_state.last_failure_expr);
    }
    pthread_mutex_unlock(&g_testing_lock);
    if (!has_fail) {
        SwiftString nil_str;
        memset(&nil_str, 0, sizeof(nil_str));
        return nil_str;
    }
    return sc_string_from_cstr(msg);
}
SC_EXPORT_FUNC(
    sc_Testing_Expectation_mismatchedErrorDescription,
    "_$s7Testing11ExpectationV8SnapshotV26mismatchedErrorDescriptionSSSgvg",
    "$s7Testing11ExpectationV8SnapshotV26mismatchedErrorDescriptionSSSgvg"
);
