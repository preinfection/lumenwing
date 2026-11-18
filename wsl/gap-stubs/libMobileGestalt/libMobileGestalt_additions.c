/*
 * libMobileGestalt_additions.c — Substantive MobileGestalt query engine
 *
 * Implements all 11 Xcode 27.2 missing `MobileGestalt_*` symbols plus all 4
 * `MG*` stub symbols (`MGCopyAnswer`, `MGCopyAnswerWithError`, `MGGetBoolAnswer`,
 * `MGGetSInt32Answer`, `MGGetSInt64Answer`, `MGGetFloat32Answer`,
 * `MGGetStringAnswer`, `MGGetProductType`, `MGIsQuestionValid`).
 */

#define _GNU_SOURCE
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MG_EXPORT __attribute__((visibility("default")))

enum mg_val_kind {
    MG_KIND_STRING = 1,
    MG_KIND_BOOL   = 2,
    MG_KIND_INT64  = 3,
    MG_KIND_FLOAT  = 4,
};

struct mg_entry {
    const char      *key;
    enum mg_val_kind kind;
    const char      *str_val;
    int64_t          int_val;
    float            flt_val;
};

static const struct mg_entry g_builtin_answers[] = {
    { "BuildVersion",               MG_KIND_STRING, "26A380",                       0, 0.0f },
    { "SupplementalBuildVersion",   MG_KIND_STRING, "26A380a",                      0, 0.0f },
    { "ProductVersion",             MG_KIND_STRING, "27.2",                         0, 0.0f },
    { "ProductType",                MG_KIND_STRING, "Mac15,6",                      0, 0.0f },
    { "ProductName",                MG_KIND_STRING, "macOS",                        0, 0.0f },
    { "HWModelStr",                 MG_KIND_STRING, "Mac15,6",                      0, 0.0f },
    { "DeviceClass",                MG_KIND_STRING, "Mac",                          0, 0.0f },
    { "UniqueDeviceID",             MG_KIND_STRING, "00006030-001A2B3C4D5E001E",    0, 0.0f },
    { "UserAssignedDeviceName",     MG_KIND_STRING, "MacRun-Development-Host",      0, 0.0f },
    { "CpuArchitecture",            MG_KIND_STRING, "arm64e",                       0, 0.0f },
    { "RunnableArchitectures",      MG_KIND_STRING, "arm64e,arm64,x86_64",          0, 0.0f },
    { "ReleaseType",                MG_KIND_STRING, "GM",                           0, 0.0f },
    { "HasInternalDiagnostics",     MG_KIND_BOOL,   NULL,                           0, 0.0f },
    { "InternalBuild",              MG_KIND_BOOL,   NULL,                           0, 0.0f },
    { "AppleInternalInstallCapability", MG_KIND_BOOL, NULL,                         0, 0.0f },
    { "SigningFuse",                MG_KIND_BOOL,   NULL,                           1, 0.0f },
    { "DeviceSupportsMetal",        MG_KIND_BOOL,   NULL,                           1, 0.0f },
    { "DeviceSupports64Bit",        MG_KIND_BOOL,   NULL,                           1, 0.0f },
    { "PhysicalMemorySize",         MG_KIND_INT64,  NULL,         17179869184LL,       0.0f },
    { "LogicalCpuCount",            MG_KIND_INT64,  NULL,                       8LL,   0.0f },
    { "MainScreenScale",            MG_KIND_FLOAT,  NULL,                       0LL,   2.0f },
};

/* Dynamic override table for tests & runtime customization */
#define MG_OVERRIDE_CAP 32
struct mg_override_slot {
    bool             in_use;
    char             key[64];
    enum mg_val_kind kind;
    char             str_val[128];
    int64_t          int_val;
};

static volatile uint32_t       g_mg_lock = 0;
static struct mg_override_slot g_overrides[MG_OVERRIDE_CAP];
static uint64_t                g_current_device_handle = 0x4d47444556303031ULL;

static void mg_lock(void) {
    while (__atomic_exchange_n(&g_mg_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {}
}

static void mg_unlock(void) {
    __atomic_store_n(&g_mg_lock, 0u, __ATOMIC_RELEASE);
}

/*
 * Key normalization: supports both raw C strings AND simple CFString-like
 * wrappers whose C-string payload pointer sits at offset +16 (matching
 * HostBridge / CFConstantString layout `{isa, flags, cstr, len}`) when the
 * pointer does not start with printable ASCII!
 */
static const char *mg_extract_key_cstr(const void *key_or_cfstr) {
    if (key_or_cfstr == NULL) return NULL;
    const unsigned char *bytes = (const unsigned char *)key_or_cfstr;
    bool looks_ascii = (bytes[0] >= 'A' && bytes[0] <= 'Z') ||
                       (bytes[0] >= 'a' && bytes[0] <= 'z');
    if (looks_ascii) {
        return (const char *)key_or_cfstr;
    }
    const void *const *fields = (const void *const *)key_or_cfstr;
    if (fields[2] != NULL) {
        return (const char *)fields[2];
    }
    return NULL;
}

static bool mg_lookup(const char *key, enum mg_val_kind *kind_out, const char **str_out, int64_t *i64_out, float *flt_out) {
    if (key == NULL || key[0] == '\0') return false;

    mg_lock();
    for (size_t i = 0; i < MG_OVERRIDE_CAP; i++) {
        if (g_overrides[i].in_use && strcmp(g_overrides[i].key, key) == 0) {
            if (kind_out) *kind_out = g_overrides[i].kind;
            if (str_out)  *str_out  = g_overrides[i].str_val;
            if (i64_out)  *i64_out  = g_overrides[i].int_val;
            if (flt_out)  *flt_out  = (float)g_overrides[i].int_val;
            mg_unlock();
            return true;
        }
    }
    mg_unlock();

    for (size_t i = 0; i < sizeof(g_builtin_answers) / sizeof(g_builtin_answers[0]); i++) {
        if (strcmp(g_builtin_answers[i].key, key) == 0) {
            if (kind_out) *kind_out = g_builtin_answers[i].kind;
            if (str_out)  *str_out  = g_builtin_answers[i].str_val;
            if (i64_out)  *i64_out  = g_builtin_answers[i].int_val;
            if (flt_out)  *flt_out  = g_builtin_answers[i].flt_val;
            return true;
        }
    }
    return false;
}

static char *mg_strdup(const char *s) {
    if (s == NULL) return NULL;
    size_t n = strlen(s) + 1;
    char *p = (char *)malloc(n);
    if (p != NULL) memcpy(p, s, n);
    return p;
}

MG_EXPORT void MGSetStringOverride_4test(const char *key, const char *value) {
    if (key == NULL || value == NULL) return;
    mg_lock();
    int slot = -1;
    for (int i = 0; i < MG_OVERRIDE_CAP; i++) {
        if (g_overrides[i].in_use && strcmp(g_overrides[i].key, key) == 0) {
            slot = i;
            break;
        }
        if (!g_overrides[i].in_use && slot < 0) slot = i;
    }
    if (slot >= 0) {
        g_overrides[slot].in_use = true;
        strncpy(g_overrides[slot].key, key, sizeof(g_overrides[slot].key) - 1);
        g_overrides[slot].kind = MG_KIND_STRING;
        strncpy(g_overrides[slot].str_val, value, sizeof(g_overrides[slot].str_val) - 1);
    }
    mg_unlock();
}

/* =========================================================================
 * 1. Core `MG*` Query Functions
 * ========================================================================= */
MG_EXPORT bool MGIsQuestionValid(const void *question) {
    const char *k = mg_extract_key_cstr(question);
    return mg_lookup(k, NULL, NULL, NULL, NULL);
}

MG_EXPORT void *MGCopyAnswerWithError(const void *question, const void *options, int *error_out) {
    (void)options;
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    const char *sval = NULL;
    int64_t ival = 0;
    if (!mg_lookup(k, &kind, &sval, &ival, NULL)) {
        if (error_out != NULL) *error_out = -2; /* kMGInvalidQuestionError */
        return NULL;
    }
    if (error_out != NULL) *error_out = 0;
    if (kind == MG_KIND_STRING && sval != NULL) {
        return mg_strdup(sval);
    }
    int64_t *boxed = (int64_t *)malloc(sizeof(int64_t));
    if (boxed != NULL) *boxed = ival;
    return boxed;
}

MG_EXPORT void *MGCopyAnswer(const void *question, const void *options) {
    return MGCopyAnswerWithError(question, options, NULL);
}

MG_EXPORT bool MGGetBoolAnswer(const void *question) {
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    int64_t ival = 0;
    if (!mg_lookup(k, &kind, NULL, &ival, NULL)) return false;
    return ival != 0;
}

MG_EXPORT int32_t MGGetSInt32Answer(const void *question, int32_t default_val) {
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    int64_t ival = 0;
    if (!mg_lookup(k, &kind, NULL, &ival, NULL) || kind != MG_KIND_INT64) {
        return default_val;
    }
    return (int32_t)ival;
}

MG_EXPORT int64_t MGGetSInt64Answer(const void *question, int64_t default_val) {
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    int64_t ival = 0;
    if (!mg_lookup(k, &kind, NULL, &ival, NULL) || kind != MG_KIND_INT64) {
        return default_val;
    }
    return ival;
}

MG_EXPORT float MGGetFloat32Answer(const void *question, float default_val) {
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    float fval = 0.0f;
    if (!mg_lookup(k, &kind, NULL, NULL, &fval) || kind != MG_KIND_FLOAT) {
        return default_val;
    }
    return fval;
}

MG_EXPORT char *MGGetStringAnswer(const void *question) {
    const char *k = mg_extract_key_cstr(question);
    enum mg_val_kind kind = 0;
    const char *sval = NULL;
    if (!mg_lookup(k, &kind, &sval, NULL, NULL) || kind != MG_KIND_STRING || sval == NULL) {
        return NULL;
    }
    return mg_strdup(sval);
}

MG_EXPORT int64_t MGGetProductType(void) {
    /* Deterministic FNV hash of ProductType ("Mac15,6") matching Darwin MGGetProductType */
    const char *pt = "Mac15,6";
    enum mg_val_kind kind = 0;
    mg_lookup("ProductType", &kind, &pt, NULL, NULL);
    uint64_t h = 0xcbf29ce484222325ULL;
    for (const char *p = pt; p && *p; p++) {
        h ^= (uint8_t)(*p);
        h *= 0x100000001b3ULL;
    }
    return (int64_t)(h & 0x7fffffffffffffffULL);
}

/* =========================================================================
 * 2. All 11 Xcode 27.2 Missing `MobileGestalt_*` Typed Accessors
 * ========================================================================= */
MG_EXPORT void *MobileGestalt_get_current_device(void) {
    return &g_current_device_handle;
}

MG_EXPORT char *MobileGestalt_copy_buildVersion_obj(void) {
    return MGGetStringAnswer("BuildVersion");
}

MG_EXPORT char *MobileGestalt_copy_supplementalBuildVersion_obj(void) {
    return MGGetStringAnswer("SupplementalBuildVersion");
}

MG_EXPORT char *MobileGestalt_copy_productVersion_obj(void) {
    return MGGetStringAnswer("ProductVersion");
}

MG_EXPORT char *MobileGestalt_copy_productType_obj(void) {
    return MGGetStringAnswer("ProductType");
}

MG_EXPORT char *MobileGestalt_copy_hwModelStr_obj(void) {
    return MGGetStringAnswer("HWModelStr");
}

MG_EXPORT char *MobileGestalt_copy_uniqueDeviceID_obj(void) {
    return MGGetStringAnswer("UniqueDeviceID");
}

MG_EXPORT char *MobileGestalt_copy_userAssignedDeviceName_obj(void) {
    return MGGetStringAnswer("UserAssignedDeviceName");
}

MG_EXPORT char *MobileGestalt_copy_runnableArchitectures_obj(void) {
    return MGGetStringAnswer("RunnableArchitectures");
}

MG_EXPORT int32_t MobileGestalt_get_cpuType(void) {
    return 0x0100000c; /* CPU_TYPE_ARM64 */
}

MG_EXPORT int32_t MobileGestalt_get_cpuSubType(void) {
    return 2; /* CPU_SUBTYPE_ARM64E */
}
