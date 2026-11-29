#define _POSIX_C_SOURCE 200809L
#include "cm_internal.h"

#include <dlfcn.h>
#include <inttypes.h>
#include <math.h>

/* =========================================================================
 * 1. Diagnostic Logging & Telemetry
 * ========================================================================= */
static volatile int g_cm_log_enabled = -1;
static volatile uint64_t g_cm_log_count = 0;

static bool cm_should_log(void) {
    int st = __atomic_load_n(&g_cm_log_enabled, __ATOMIC_ACQUIRE);
    if (st < 0) {
        const char *e1 = getenv("LUMENWING_CM_LOG");
        const char *e2 = getenv("STUB_VERBOSE");
        st = ((e1 && e1[0] && strcmp(e1, "0") != 0) ||
              (e2 && e2[0] && strcmp(e2, "0") != 0)) ? 1 : 0;
        __atomic_store_n(&g_cm_log_enabled, st, __ATOMIC_RELEASE);
    }
    return st != 0;
}

void cm_log_call(const char *func, const char *fmt, ...) {
    __atomic_add_fetch(&g_cm_log_count, 1, __ATOMIC_RELAXED);
    if (!cm_should_log()) return;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt ? fmt : "", ap);
    va_end(ap);
    fprintf(stderr, "[CoreMedia-stub] %s(%s)\n", func, buf);
}

void CMStubSetLoggingEnabled(bool enabled) {
    __atomic_store_n(&g_cm_log_enabled, enabled ? 1 : 0, __ATOMIC_SEQ_CST);
}

bool CMStubIsLoggingEnabled(void) {
    return cm_should_log();
}

uint64_t CMStubGetLogCount(void) {
    return __atomic_load_n(&g_cm_log_count, __ATOMIC_SEQ_CST);
}

void CMStubResetLogCount(void) {
    __atomic_store_n(&g_cm_log_count, 0, __ATOMIC_SEQ_CST);
}

uint64_t cm_monotonic_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

/* =========================================================================
 * 2. Safe Object Pointer Hash-Set Registry & CF Value Store
 * ========================================================================= */
static pthread_rwlock_t g_reg_lock = PTHREAD_RWLOCK_INITIALIZER;
static const void **g_reg_slots = NULL;
static size_t g_reg_cap = 0;
static size_t g_reg_used = 0;

static size_t cm_ptr_hash(const void *p) {
    uintptr_t x = (uintptr_t)p >> 3;
    x ^= x >> 33;
    x *= 0xff51afd7ed558ccdULL;
    x ^= x >> 33;
    return (size_t)x;
}

static const void *const CM_TOMBSTONE = (const void *)(uintptr_t)1;

static void cm_reg_rehash_locked(size_t new_cap) {
    const void **ns = (const void **)calloc(new_cap, sizeof(void *));
    if (!ns) return;
    size_t cnt = 0;
    for (size_t i = 0; i < g_reg_cap; i++) {
        const void *p = g_reg_slots[i];
        if (p && p != CM_TOMBSTONE) {
            size_t idx = cm_ptr_hash(p) & (new_cap - 1);
            while (ns[idx] != NULL) idx = (idx + 1) & (new_cap - 1);
            ns[idx] = p;
            cnt++;
        }
    }
    free(g_reg_slots);
    g_reg_slots = ns;
    g_reg_cap = new_cap;
    g_reg_used = cnt;
}

static void cm_reg_insert(const void *p) {
    if (!p) return;
    pthread_rwlock_wrlock(&g_reg_lock);
    if (g_reg_cap == 0 || (g_reg_used + 1) * 10 >= g_reg_cap * 7) {
        cm_reg_rehash_locked(g_reg_cap == 0 ? 512 : g_reg_cap * 2);
    }
    if (g_reg_cap > 0) {
        size_t mask = g_reg_cap - 1;
        size_t idx = cm_ptr_hash(p) & mask;
        ssize_t first_tomb = -1;
        while (g_reg_slots[idx] != NULL) {
            if (g_reg_slots[idx] == p) {
                pthread_rwlock_unlock(&g_reg_lock);
                return;
            }
            if (g_reg_slots[idx] == CM_TOMBSTONE && first_tomb < 0) {
                first_tomb = (ssize_t)idx;
            }
            idx = (idx + 1) & mask;
        }
        size_t target = (first_tomb >= 0) ? (size_t)first_tomb : idx;
        if (g_reg_slots[target] == NULL) g_reg_used++;
        g_reg_slots[target] = p;
    }
    pthread_rwlock_unlock(&g_reg_lock);
}

static void cm_reg_remove(const void *p) {
    if (!p) return;
    pthread_rwlock_wrlock(&g_reg_lock);
    if (g_reg_cap > 0) {
        size_t mask = g_reg_cap - 1;
        size_t idx = cm_ptr_hash(p) & mask;
        while (g_reg_slots[idx] != NULL) {
            if (g_reg_slots[idx] == p) {
                g_reg_slots[idx] = CM_TOMBSTONE;
                break;
            }
            idx = (idx + 1) & mask;
        }
    }
    pthread_rwlock_unlock(&g_reg_lock);
}

static bool cm_reg_contains(const void *p) {
    if (!p || ((uintptr_t)p & 0x7) != 0) return false;
    bool found = false;
    pthread_rwlock_rdlock(&g_reg_lock);
    if (g_reg_cap > 0) {
        size_t mask = g_reg_cap - 1;
        size_t idx = cm_ptr_hash(p) & mask;
        while (g_reg_slots[idx] != NULL) {
            if (g_reg_slots[idx] == p) {
                found = true;
                break;
            }
            idx = (idx + 1) & mask;
        }
    }
    pthread_rwlock_unlock(&g_reg_lock);
    return found;
}

void *cm_obj_alloc(size_t total_size, uint32_t kind, void (*destroy_fn)(void *)) {
    CMObjHeader *h = (CMObjHeader *)calloc(1, total_size);
    if (!h) return NULL;
    h->magic = CM_OBJ_MAGIC;
    h->kind = kind;
    h->refcount = 1;
    h->immortal = false;
    h->destroy_fn = destroy_fn;
    cm_reg_insert(h);
    return h;
}

uint32_t cm_obj_get_kind(const void *ptr) {
    if (!cm_reg_contains(ptr)) return 0;
    const CMObjHeader *h = (const CMObjHeader *)ptr;
    return (h->magic == CM_OBJ_MAGIC) ? h->kind : 0;
}

bool cm_obj_is_kind(const void *ptr, uint32_t kind) {
    return cm_obj_get_kind(ptr) == kind;
}

const void *cm_obj_retain(const void *ptr) {
    if (!ptr) return NULL;
    if (cm_reg_contains(ptr)) {
        CMObjHeader *h = (CMObjHeader *)ptr;
        if (!h->immortal) {
            __atomic_add_fetch(&h->refcount, 1, __ATOMIC_SEQ_CST);
        }
    }
    return ptr;
}

static void cm_attachments_remove_bearer(const void *target);

void cm_obj_release(const void *ptr) {
    if (!ptr || !cm_reg_contains(ptr)) return;
    CMObjHeader *h = (CMObjHeader *)ptr;
    if (h->immortal) return;
    if (__atomic_sub_fetch(&h->refcount, 1, __ATOMIC_SEQ_CST) <= 0) {
        cm_reg_remove(ptr);
        cm_attachments_remove_bearer(ptr);
        if (h->destroy_fn) h->destroy_fn((void *)ptr);
        h->magic = 0;
        free((void *)ptr);
    }
}

CFTypeRef CMCFRetain(CFTypeRef cf) { return cm_obj_retain(cf); }
void CMCFRelease(CFTypeRef cf) { cm_obj_release(cf); }

/* String / Number / Data / Dict / Array implementations */
static void cm_str_destroy(void *p) {
    CMCFStringObj *s = (CMCFStringObj *)p;
    free(s->utf8);
}

CFStringRef cm_str_create(const char *cstr) {
    CMCFStringObj *s = (CMCFStringObj *)cm_obj_alloc(sizeof(CMCFStringObj), CM_KIND_STRING, cm_str_destroy);
    if (!s) return NULL;
    const char *src = cstr ? cstr : "";
    s->len = strlen(src);
    s->utf8 = (char *)malloc(s->len + 1);
    if (s->utf8) memcpy(s->utf8, src, s->len + 1);
    return (CFStringRef)s;
}

CFStringRef cm_str_const(const char *lit) {
    CMCFStringObj *s = (CMCFStringObj *)cm_obj_alloc(sizeof(CMCFStringObj), CM_KIND_STRING, NULL);
    if (!s) return NULL;
    s->hdr.immortal = true;
    s->len = lit ? strlen(lit) : 0;
    s->utf8 = (char *)(uintptr_t)(lit ? lit : "");
    return (CFStringRef)s;
}

const char *cm_str_cstr(CFTypeRef cf) {
    if (!cf) return NULL;
    if (cm_obj_is_kind(cf, CM_KIND_STRING)) {
        return ((const CMCFStringObj *)cf)->utf8;
    }
    /* Optional Darling CoreFoundation bridge via dlsym */
    typedef const char *(*cf_cstr_fn)(CFTypeRef, uint32_t);
    static cf_cstr_fn fn = NULL;
    static int resolved = 0;
    if (!resolved) {
        fn = (cf_cstr_fn)dlsym(RTLD_DEFAULT, "CFStringGetCStringPtr");
        resolved = 1;
    }
    if (fn) {
        const char *res = fn(cf, 0x08000100u /* kCFStringEncodingUTF8 */);
        if (res) return res;
    }
    return NULL;
}

CFStringRef CMCFStringCreate(const char *cstr) { return cm_str_create(cstr); }
const char *CMCFStringGetCStringPtr(CFStringRef str) { return cm_str_cstr(str); }

bool cm_key_equal(const void *a, const void *b) {
    if (a == b) return true;
    if (!a || !b) return false;
    const char *sa = cm_str_cstr(a);
    const char *sb = cm_str_cstr(b);
    if (sa && sb) return strcmp(sa, sb) == 0;
    return false;
}

CFNumberRef cm_num_create_i64(int64_t v) {
    CMCFNumberObj *n = (CMCFNumberObj *)cm_obj_alloc(sizeof(CMCFNumberObj), CM_KIND_NUMBER, NULL);
    if (!n) return NULL;
    n->i64 = v;
    n->f64 = (double)v;
    n->is_float = false;
    return (CFNumberRef)n;
}

CFNumberRef cm_num_create_f64(double v) {
    CMCFNumberObj *n = (CMCFNumberObj *)cm_obj_alloc(sizeof(CMCFNumberObj), CM_KIND_NUMBER, NULL);
    if (!n) return NULL;
    n->i64 = (int64_t)v;
    n->f64 = v;
    n->is_float = true;
    return (CFNumberRef)n;
}

bool cm_num_get_i64(CFTypeRef cf, int64_t *out) {
    if (!cf || !cm_obj_is_kind(cf, CM_KIND_NUMBER)) return false;
    const CMCFNumberObj *n = (const CMCFNumberObj *)cf;
    if (out) *out = n->is_float ? (int64_t)n->f64 : n->i64;
    return true;
}

bool cm_num_get_f64(CFTypeRef cf, double *out) {
    if (!cf || !cm_obj_is_kind(cf, CM_KIND_NUMBER)) return false;
    const CMCFNumberObj *n = (const CMCFNumberObj *)cf;
    if (out) *out = n->is_float ? n->f64 : (double)n->i64;
    return true;
}

static void cm_data_destroy(void *p) {
    free(((CMCFDataObj *)p)->bytes);
}

CFMutableDataRef cm_data_create(const uint8_t *bytes, size_t len) {
    CMCFDataObj *d = (CMCFDataObj *)cm_obj_alloc(sizeof(CMCFDataObj), CM_KIND_DATA, cm_data_destroy);
    if (!d) return NULL;
    d->cap = len > 0 ? len : 16;
    d->bytes = (uint8_t *)calloc(1, d->cap);
    if (d->bytes && bytes && len > 0) {
        memcpy(d->bytes, bytes, len);
        d->len = len;
    }
    return (CFMutableDataRef)d;
}

const uint8_t *cm_data_bytes(CFTypeRef cf, size_t *len_out) {
    if (!cf || !cm_obj_is_kind(cf, CM_KIND_DATA)) {
        if (len_out) *len_out = 0;
        return NULL;
    }
    const CMCFDataObj *d = (const CMCFDataObj *)cf;
    if (len_out) *len_out = d->len;
    return d->bytes;
}

static void cm_dict_destroy(void *p) {
    CMCFDictObj *d = (CMCFDictObj *)p;
    for (size_t i = 0; i < d->count; i++) {
        cm_obj_release(d->entries[i].key);
        cm_obj_release(d->entries[i].value);
    }
    free(d->entries);
    pthread_mutex_destroy(&d->lock);
}

CFMutableDictionaryRef cm_dict_create(void) {
    CMCFDictObj *d = (CMCFDictObj *)cm_obj_alloc(sizeof(CMCFDictObj), CM_KIND_DICT, cm_dict_destroy);
    if (!d) return NULL;
    pthread_mutex_init(&d->lock, NULL);
    return (CFMutableDictionaryRef)d;
}

CFMutableDictionaryRef CMCFDictionaryCreateMutable(void) { return cm_dict_create(); }

void cm_dict_set(CFMutableDictionaryRef dict, const void *key, const void *val) {
    if (!dict || !key || !cm_obj_is_kind(dict, CM_KIND_DICT)) return;
    CMCFDictObj *d = (CMCFDictObj *)dict;
    pthread_mutex_lock(&d->lock);
    for (size_t i = 0; i < d->count; i++) {
        if (cm_key_equal(d->entries[i].key, key)) {
            if (!val) {
                cm_obj_release(d->entries[i].key);
                cm_obj_release(d->entries[i].value);
                d->entries[i] = d->entries[--d->count];
            } else {
                const void *nv = cm_obj_retain(val);
                cm_obj_release(d->entries[i].value);
                d->entries[i].value = nv;
            }
            pthread_mutex_unlock(&d->lock);
            return;
        }
    }
    if (val) {
        if (d->count == d->cap) {
            size_t ncap = d->cap == 0 ? 8 : d->cap * 2;
            CMCFDictEntry *ne = (CMCFDictEntry *)realloc(d->entries, ncap * sizeof(CMCFDictEntry));
            if (!ne) {
                pthread_mutex_unlock(&d->lock);
                return;
            }
            d->entries = ne;
            d->cap = ncap;
        }
        d->entries[d->count].key = cm_obj_retain(key);
        d->entries[d->count].value = cm_obj_retain(val);
        d->count++;
    }
    pthread_mutex_unlock(&d->lock);
}

const void *cm_dict_get(CFDictionaryRef dict, const void *key) {
    if (!dict || !key || !cm_obj_is_kind(dict, CM_KIND_DICT)) return NULL;
    CMCFDictObj *d = (CMCFDictObj *)dict;
    const void *res = NULL;
    pthread_mutex_lock(&d->lock);
    for (size_t i = 0; i < d->count; i++) {
        if (cm_key_equal(d->entries[i].key, key)) {
            res = d->entries[i].value;
            break;
        }
    }
    pthread_mutex_unlock(&d->lock);
    return res;
}

size_t cm_dict_count(CFDictionaryRef dict) {
    if (!dict || !cm_obj_is_kind(dict, CM_KIND_DICT)) return 0;
    CMCFDictObj *d = (CMCFDictObj *)dict;
    pthread_mutex_lock(&d->lock);
    size_t c = d->count;
    pthread_mutex_unlock(&d->lock);
    return c;
}

bool cm_dict_get_entry_at(CFDictionaryRef dict, size_t idx, const void **k_out, const void **v_out) {
    if (!dict || !cm_obj_is_kind(dict, CM_KIND_DICT)) return false;
    CMCFDictObj *d = (CMCFDictObj *)dict;
    bool ok = false;
    pthread_mutex_lock(&d->lock);
    if (idx < d->count) {
        if (k_out) *k_out = d->entries[idx].key;
        if (v_out) *v_out = d->entries[idx].value;
        ok = true;
    }
    pthread_mutex_unlock(&d->lock);
    return ok;
}

CFMutableDictionaryRef cm_dict_copy(CFDictionaryRef src) {
    CFMutableDictionaryRef cp = cm_dict_create();
    if (!cp || !src || !cm_obj_is_kind(src, CM_KIND_DICT)) return cp;
    CMCFDictObj *s = (CMCFDictObj *)src;
    pthread_mutex_lock(&s->lock);
    for (size_t i = 0; i < s->count; i++) {
        cm_dict_set(cp, s->entries[i].key, s->entries[i].value);
    }
    pthread_mutex_unlock(&s->lock);
    return cp;
}

static void cm_array_destroy(void *p) {
    CMCFArrayObj *a = (CMCFArrayObj *)p;
    for (size_t i = 0; i < a->count; i++) cm_obj_release(a->items[i]);
    free(a->items);
    pthread_mutex_destroy(&a->lock);
}

CFMutableArrayRef cm_array_create(void) {
    CMCFArrayObj *a = (CMCFArrayObj *)cm_obj_alloc(sizeof(CMCFArrayObj), CM_KIND_ARRAY, cm_array_destroy);
    if (!a) return NULL;
    pthread_mutex_init(&a->lock, NULL);
    return (CFMutableArrayRef)a;
}

CFMutableArrayRef CMCFArrayCreateMutable(void) { return cm_array_create(); }

void cm_array_append(CFMutableArrayRef arr, const void *val) {
    if (!arr || !cm_obj_is_kind(arr, CM_KIND_ARRAY)) return;
    CMCFArrayObj *a = (CMCFArrayObj *)arr;
    pthread_mutex_lock(&a->lock);
    if (a->count == a->cap) {
        size_t ncap = a->cap == 0 ? 8 : a->cap * 2;
        const void **ni = (const void **)realloc(a->items, ncap * sizeof(void *));
        if (!ni) {
            pthread_mutex_unlock(&a->lock);
            return;
        }
        a->items = ni;
        a->cap = ncap;
    }
    a->items[a->count++] = cm_obj_retain(val);
    pthread_mutex_unlock(&a->lock);
}

size_t cm_array_count(CFArrayRef arr) {
    if (!arr || !cm_obj_is_kind(arr, CM_KIND_ARRAY)) return 0;
    CMCFArrayObj *a = (CMCFArrayObj *)arr;
    pthread_mutex_lock(&a->lock);
    size_t c = a->count;
    pthread_mutex_unlock(&a->lock);
    return c;
}

const void *cm_array_get(CFArrayRef arr, size_t idx) {
    if (!arr || !cm_obj_is_kind(arr, CM_KIND_ARRAY)) return NULL;
    CMCFArrayObj *a = (CMCFArrayObj *)arr;
    const void *res = NULL;
    pthread_mutex_lock(&a->lock);
    if (idx < a->count) res = a->items[idx];
    pthread_mutex_unlock(&a->lock);
    return res;
}

CFMutableArrayRef cm_array_copy(CFArrayRef src) {
    CFMutableArrayRef cp = cm_array_create();
    if (!cp || !src || !cm_obj_is_kind(src, CM_KIND_ARRAY)) return cp;
    size_t n = cm_array_count(src);
    for (size_t i = 0; i < n; i++) cm_array_append(cp, cm_array_get(src, i));
    return cp;
}

/* =========================================================================
 * 3. All 198 Exported Constants (24 Struct/Scalar + 174 CFStringRef)
 * ========================================================================= */
__attribute__((weak)) const CMTime kCMTimeInvalid = { 0, 0, 0, 0 };
CM_EXPORT_ALIAS_WEAK(kCMTimeInvalid)

__attribute__((weak)) const CMTime kCMTimeIndefinite = { 0, 0, kCMTimeFlags_Valid | kCMTimeFlags_Indefinite, 0 };
CM_EXPORT_ALIAS_WEAK(kCMTimeIndefinite)

__attribute__((weak)) const CMTime kCMTimePositiveInfinity = { 0, 0, kCMTimeFlags_Valid | kCMTimeFlags_PositiveInfinity, 0 };
CM_EXPORT_ALIAS_WEAK(kCMTimePositiveInfinity)

__attribute__((weak)) const CMTime kCMTimeNegativeInfinity = { 0, 0, kCMTimeFlags_Valid | kCMTimeFlags_NegativeInfinity, 0 };
CM_EXPORT_ALIAS_WEAK(kCMTimeNegativeInfinity)

__attribute__((weak)) const CMTime kCMTimeZero = { 0, 1, kCMTimeFlags_Valid, 0 };
CM_EXPORT_ALIAS_WEAK(kCMTimeZero)

const CMTimeRange kCMTimeRangeInvalid = { { 0, 0, 0, 0 }, { 0, 0, 0, 0 } };
CM_EXPORT_ALIAS(const CMTimeRange, kCMTimeRangeInvalid)

const CMTag kCMTagInvalid = { kCMTagCategory_Undefined, kCMTagDataType_Invalid, 0 };
CM_EXPORT_ALIAS(const CMTag, kCMTagInvalid)
const CMTag kCMTagStereoLeftEye = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 1ULL };
CM_EXPORT_ALIAS(const CMTag, kCMTagStereoLeftEye)
const CMTag kCMTagStereoRightEye = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 2ULL };
CM_EXPORT_ALIAS(const CMTag, kCMTagStereoRightEye)

const CMTag kFigTagInvalid = { kCMTagCategory_Undefined, kCMTagDataType_Invalid, 0 };
CM_EXPORT_ALIAS(const CMTag, kFigTagInvalid)
const CMTag kFigTagMediaSubTypeMebx = { kCMTagCategory_MediaSubType, kCMTagDataType_OSType, 0x6d656278ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagMediaSubTypeMebx)
const CMTag kFigTagMediaTypeMetadata = { kCMTagCategory_MediaType, kCMTagDataType_OSType, kCMMediaType_Metadata };
CM_EXPORT_ALIAS(const CMTag, kFigTagMediaTypeMetadata)
const CMTag kFigTagMediaTypeVideo = { kCMTagCategory_MediaType, kCMTagDataType_OSType, kCMMediaType_Video };
CM_EXPORT_ALIAS(const CMTag, kFigTagMediaTypeVideo)
const CMTag kFigTagPackingTypeNone = { kCMTagCategory_PackingType, kCMTagDataType_OSType, 0x6e6f6e65ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagPackingTypeNone)
const CMTag kFigTagPackingTypeOverUnder = { kCMTagCategory_PackingType, kCMTagDataType_OSType, 0x6f766572ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagPackingTypeOverUnder)
const CMTag kFigTagPackingTypeSideBySide = { kCMTagCategory_PackingType, kCMTagDataType_OSType, 0x73696465ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagPackingTypeSideBySide)
const CMTag kFigTagProjectionTypeFisheye = { kCMTagCategory_ProjectionType, kCMTagDataType_OSType, 0x66697368ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagProjectionTypeFisheye)
const CMTag kFigTagProjectionTypeRectangular = { kCMTagCategory_ProjectionType, kCMTagDataType_OSType, 0x72656374ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagProjectionTypeRectangular)
const CMTag kFigTagResourceTypeVenueDescription = { 0x72737263u, kCMTagDataType_OSType, 0x76656e75ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagResourceTypeVenueDescription)
const CMTag kFigTagStereoLeftAndRightEye = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 3ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagStereoLeftAndRightEye)
const CMTag kFigTagStereoLeftEye = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 1ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagStereoLeftEye)
const CMTag kFigTagStereoNone = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 0ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagStereoNone)
const CMTag kFigTagStereoRightEye = { kCMTagCategory_StereoView, kCMTagDataType_Flags, 2ULL };
CM_EXPORT_ALIAS(const CMTag, kFigTagStereoRightEye)

uint32_t gGMFigKTraceEnabled = 0;
CM_EXPORT_ALIAS(uint32_t, gGMFigKTraceEnabled)

/* Compile-time initialized CMCFStringObj table for all 174 string constants */
#define CM_STR_CONST(SYM, VAL) \
    static CMCFStringObj _cm_s_##SYM = { \
        { CM_OBJ_MAGIC, CM_KIND_STRING, 1, true, NULL }, \
        sizeof(VAL) - 1, (char *)(uintptr_t)(VAL) \
    }; \
    CFStringRef SYM = (CFStringRef)&_cm_s_##SYM; \
    CM_EXPORT_ALIAS(CFStringRef, SYM)

#define CM_STR_CONST_WEAK(SYM, VAL) \
    static CMCFStringObj _cm_s_##SYM = { \
        { CM_OBJ_MAGIC, CM_KIND_STRING, 1, true, NULL }, \
        sizeof(VAL) - 1, (char *)(uintptr_t)(VAL) \
    }; \
    __attribute__((weak)) CFStringRef SYM = (CFStringRef)&_cm_s_##SYM; \
    CM_EXPORT_ALIAS_WEAK(SYM)

CM_STR_CONST(kCMByteStreamProperty_AvailableLength, "AvailableLength")
CM_STR_CONST(kCMByteStreamProperty_WriteSupported, "WriteSupported")
CM_STR_CONST(kCMFormatDescriptionColorPrimaries_DCI_P3, "DCI_P3")
CM_STR_CONST(kCMFormatDescriptionColorPrimaries_ITU_R_2020, "ITU_R_2020")
CM_STR_CONST(kCMFormatDescriptionColorPrimaries_P22, "P22")
CM_STR_CONST(kCMFormatDescriptionColorPrimaries_P3_D65, "P3_D65")
CM_STR_CONST(kCMFormatDescriptionExtensionAtom_ReencryptedSkipPattern, "ReencryptedSkipPattern")
CM_STR_CONST(kCMFormatDescriptionExtensionKey_MetadataKeyTable, "MetadataKeyTable")
CM_STR_CONST(kCMFormatDescriptionExtension_AlphaChannelMode, "AlphaChannelMode")
CM_STR_CONST(kCMFormatDescriptionExtension_AmbientViewingEnvironment, "AmbientViewingEnvironment")
CM_STR_CONST(kCMFormatDescriptionExtension_AuxiliaryTypeInfo, "AuxiliaryTypeInfo")
CM_STR_CONST(kCMFormatDescriptionExtension_BitsPerComponent, "BitsPerComponent")
CM_STR_CONST(kCMFormatDescriptionExtension_BytesPerRow, "BytesPerRow")
CM_STR_CONST(kCMFormatDescriptionExtension_ContentColorVolume, "ContentColorVolume")
CM_STR_CONST(kCMFormatDescriptionExtension_ContentLightLevelInfo, "ContentLightLevelInfo")
CM_STR_CONST(kCMFormatDescriptionExtension_Depth, "Depth")
CM_STR_CONST(kCMFormatDescriptionExtension_FormatName, "FormatName")
CM_STR_CONST(kCMFormatDescriptionExtension_FullRangeVideo, "FullRangeVideo")
CM_STR_CONST(kCMFormatDescriptionExtension_HasLeftStereoEyeView, "HasLeftStereoEyeView")
CM_STR_CONST(kCMFormatDescriptionExtension_HasRightStereoEyeView, "HasRightStereoEyeView")
CM_STR_CONST(kCMFormatDescriptionExtension_HorizontalDisparityAdjustment, "HorizontalDisparityAdjustment")
CM_STR_CONST(kCMFormatDescriptionExtension_HorizontalFieldOfView, "HorizontalFieldOfView")
CM_STR_CONST(kCMFormatDescriptionExtension_ICCProfile, "ICCProfile")
CM_STR_CONST(kCMFormatDescriptionExtension_LogTransferFunction, "LogTransferFunction")
CM_STR_CONST(kCMFormatDescriptionExtension_MasteringDisplayColorVolume, "MasteringDisplayColorVolume")
CM_STR_CONST(kCMFormatDescriptionExtension_OriginalCompressionSettings, "OriginalCompressionSettings")
CM_STR_CONST(kCMFormatDescriptionExtension_RevisionLevel, "RevisionLevel")
CM_STR_CONST_WEAK(kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms, "SampleDescriptionExtensionAtoms")
CM_STR_CONST(kCMFormatDescriptionExtension_SpatialQuality, "SpatialQuality")
CM_STR_CONST(kCMFormatDescriptionExtension_TemporalQuality, "TemporalQuality")
CM_STR_CONST(kCMFormatDescriptionExtension_Vendor, "Vendor")
CM_STR_CONST(kCMFormatDescriptionExtension_VerbatimISOSampleEntry, "VerbatimISOSampleEntry")
CM_STR_CONST(kCMFormatDescriptionExtension_VerbatimSampleDescription, "VerbatimSampleDescription")
CM_STR_CONST(kCMFormatDescriptionExtension_Version, "Version")
CM_STR_CONST(kCMFormatDescriptionExtension_ViewPackingKind, "ViewPackingKind")
CM_STR_CONST(kCMFormatDescriptionKey_CleanApertureHeightRational, "CleanApertureHeightRational")
CM_STR_CONST(kCMFormatDescriptionKey_CleanApertureHorizontalOffsetRational, "CleanApertureHorizontalOffsetRational")
CM_STR_CONST(kCMFormatDescriptionKey_CleanApertureVerticalOffsetRational, "CleanApertureVerticalOffsetRational")
CM_STR_CONST(kCMFormatDescriptionKey_CleanApertureWidthRational, "CleanApertureWidthRational")
CM_STR_CONST(kCMFormatDescriptionLogTransferFunction_AppleLog2, "AppleLog2")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_ITU_R_2020, "ITU_R_2020")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG, "ITU_R_2100_HLG")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_Linear, "Linear")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ, "SMPTE_ST_2084_PQ")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_SMPTE_ST_428_1, "SMPTE_ST_428_1")
CM_STR_CONST(kCMFormatDescriptionTransferFunction_sRGB, "sRGB")
CM_STR_CONST(kCMFormatDescriptionVendor_Apple, "appl")
CM_STR_CONST(kCMFormatDescriptionViewPackingKind_OverUnder, "OverUnder")
CM_STR_CONST(kCMFormatDescriptionViewPackingKind_SideBySide, "SideBySide")
CM_STR_CONST(kCMFormatDescriptionYCbCrMatrix_ITU_R_2020, "ITU_R_2020")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_ConstraintIndicatorFlags, "ConstraintIndicatorFlags")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_LevelIndex, "LevelIndex")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_ProfileCompatibilityFlags, "ProfileCompatibilityFlags")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_ProfileIndex, "ProfileIndex")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_ProfileSpace, "ProfileSpace")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_TemporalLevel, "TemporalLevel")
CM_STR_CONST(kCMHEVCTemporalLevelInfoKey_TierFlag, "TierFlag")
CM_STR_CONST(kCMImageDescriptionFlavor_ISOFamily, "ISOFamily")
CM_STR_CONST(kCMMetadataBaseDataType_RawData, "com.apple.metadata.datatype.raw-data")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_ConformingDataTypes, "ConformingDataTypes")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_DataType, "DataType")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_DataTypeNamespace, "DataTypeNamespace")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_LocalID, "LocalID")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_Namespace, "Namespace")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_SetupData, "SetupData")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_StructuralDependency, "StructuralDependency")
CM_STR_CONST(kCMMetadataFormatDescriptionKey_Value, "Value")
CM_STR_CONST(kCMMetadataFormatDescriptionMetadataSpecificationKey_DataType, "DataType")
CM_STR_CONST(kCMMetadataFormatDescriptionMetadataSpecificationKey_Identifier, "Identifier")
CM_STR_CONST(kCMMetadataFormatDescription_StructuralDependencyKey_DependencyIsInvalidFlag, "DependencyIsInvalidFlag")
CM_STR_CONST(kCMSampleAttachmentKey_AudioIndependentSampleDecoderRefreshCount, "AudioIndependentSampleDecoderRefreshCount")
CM_STR_CONST(kCMSampleAttachmentKey_BytesOfClearDataCount, "BytesOfClearDataCount")
CM_STR_CONST(kCMSampleAttachmentKey_CryptorInitializationVector, "CryptorInitializationVector")
CM_STR_CONST(kCMSampleAttachmentKey_CryptorSubsampleAuxiliaryData, "CryptorSubsampleAuxiliaryData")
CM_STR_CONST(kCMSampleAttachmentKey_DependsOnOthers, "DependsOnOthers")
CM_STR_CONST_WEAK(kCMSampleAttachmentKey_DisplayImmediately, "DisplayImmediately")
CM_STR_CONST(kCMSampleAttachmentKey_DoNotDisplay, "DoNotDisplay")
CM_STR_CONST(kCMSampleAttachmentKey_EarlierDisplayTimesAllowed, "EarlierDisplayTimesAllowed")
CM_STR_CONST(kCMSampleAttachmentKey_HDR10PlusPerFrameData, "HDR10PlusPerFrameData")
CM_STR_CONST(kCMSampleAttachmentKey_HEVCStepwiseTemporalSubLayerAccess, "HEVCStepwiseTemporalSubLayerAccess")
CM_STR_CONST(kCMSampleAttachmentKey_HEVCSyncSampleNALUnitType, "HEVCSyncSampleNALUnitType")
CM_STR_CONST(kCMSampleAttachmentKey_HEVCTemporalLevelInfo, "HEVCTemporalLevelInfo")
CM_STR_CONST(kCMSampleAttachmentKey_HEVCTemporalSubLayerAccess, "HEVCTemporalSubLayerAccess")
CM_STR_CONST(kCMSampleAttachmentKey_HasRedundantCoding, "HasRedundantCoding")
CM_STR_CONST(kCMSampleAttachmentKey_IsDependedOnByOthers, "IsDependedOnByOthers")
CM_STR_CONST_WEAK(kCMSampleAttachmentKey_NotSync, "NotSync")
CM_STR_CONST(kCMSampleAttachmentKey_PartialSync, "PartialSync")
CM_STR_CONST(kCMSampleBufferAttachmentKey_CameraIntrinsicMatrix, "CameraIntrinsicMatrix")
CM_STR_CONST(kCMSampleBufferAttachmentKey_ClientTimingInfo, "ClientTimingInfo")
CM_STR_CONST(kCMSampleBufferAttachmentKey_DisplayEmptyMediaImmediately, "DisplayEmptyMediaImmediately")
CM_STR_CONST(kCMSampleBufferAttachmentKey_DrainAfterDecoding, "DrainAfterDecoding")
CM_STR_CONST(kCMSampleBufferAttachmentKey_DroppedFrameReason, "DroppedFrameReason")
CM_STR_CONST(kCMSampleBufferAttachmentKey_DroppedFrameReasonInfo, "DroppedFrameReasonInfo")
CM_STR_CONST(kCMSampleBufferAttachmentKey_EditBoundary, "EditBoundary")
CM_STR_CONST(kCMSampleBufferAttachmentKey_EmptyMedia, "EmptyMedia")
CM_STR_CONST(kCMSampleBufferAttachmentKey_EmptyMediaBeforeBeginning, "EmptyMediaBeforeBeginning")
CM_STR_CONST(kCMSampleBufferAttachmentKey_EndOfSiriTTSUtterance, "EndOfSiriTTSUtterance")
CM_STR_CONST(kCMSampleBufferAttachmentKey_EndsPreviousSampleDuration, "EndsPreviousSampleDuration")
CM_STR_CONST(kCMSampleBufferAttachmentKey_FillDiscontinuitiesWithSilence, "FillDiscontinuitiesWithSilence")
CM_STR_CONST(kCMSampleBufferAttachmentKey_GradualDecoderRefresh, "GradualDecoderRefresh")
CM_STR_CONST(kCMSampleBufferAttachmentKey_IsGradualDecoderRefreshAuthoritative, "IsGradualDecoderRefreshAuthoritative")
CM_STR_CONST(kCMSampleBufferAttachmentKey_PermanentEmptyMedia, "PermanentEmptyMedia")
CM_STR_CONST(kCMSampleBufferAttachmentKey_PostNotificationWhenConsumed, "PostNotificationWhenConsumed")
CM_STR_CONST(kCMSampleBufferAttachmentKey_ResetDecoderBeforeDecoding, "ResetDecoderBeforeDecoding")
CM_STR_CONST(kCMSampleBufferAttachmentKey_ResumeOutput, "ResumeOutput")
CM_STR_CONST(kCMSampleBufferAttachmentKey_Reverse, "Reverse")
CM_STR_CONST(kCMSampleBufferAttachmentKey_SampleReferenceByteOffset, "SampleReferenceByteOffset")
CM_STR_CONST(kCMSampleBufferAttachmentKey_SampleReferenceURL, "SampleReferenceURL")
CM_STR_CONST(kCMSampleBufferAttachmentKey_SpeedMultiplier, "SpeedMultiplier")
CM_STR_CONST(kCMSampleBufferAttachmentKey_StillImageLensStabilizationInfo, "StillImageLensStabilizationInfo")
CM_STR_CONST(kCMSampleBufferAttachmentKey_TransitionID, "TransitionID")
CM_STR_CONST(kCMSampleBufferAttachmentKey_TrimDurationAtEnd, "TrimDurationAtEnd")
CM_STR_CONST(kCMSampleBufferAttachmentKey_TrimDurationAtStart, "TrimDurationAtStart")
CM_STR_CONST(kCMSampleBufferConduitNotificationParameter_EndPresentationTimeStamp, "EndPresentationTimeStamp")
CM_STR_CONST(kCMSampleBufferConduitNotificationParameter_StartPresentationTimeStamp, "StartPresentationTimeStamp")
CM_STR_CONST(kCMTextFormatDescriptionColor_Alpha, "Alpha")
CM_STR_CONST(kCMTextFormatDescriptionColor_Blue, "Blue")
CM_STR_CONST(kCMTextFormatDescriptionColor_Green, "Green")
CM_STR_CONST(kCMTextFormatDescriptionColor_Red, "Red")
CM_STR_CONST(kCMTextFormatDescriptionExtension_BackgroundColor, "BackgroundColor")
CM_STR_CONST(kCMTextFormatDescriptionExtension_DefaultFontName, "DefaultFontName")
CM_STR_CONST(kCMTextFormatDescriptionExtension_DefaultStyle, "DefaultStyle")
CM_STR_CONST(kCMTextFormatDescriptionExtension_DefaultTextBox, "DefaultTextBox")
CM_STR_CONST(kCMTextFormatDescriptionExtension_DisplayFlags, "DisplayFlags")
CM_STR_CONST(kCMTextFormatDescriptionExtension_FontTable, "FontTable")
CM_STR_CONST(kCMTextFormatDescriptionExtension_HorizontalJustification, "HorizontalJustification")
CM_STR_CONST(kCMTextFormatDescriptionExtension_TextJustification, "TextJustification")
CM_STR_CONST(kCMTextFormatDescriptionExtension_VerticalJustification, "VerticalJustification")
CM_STR_CONST(kCMTextFormatDescriptionRect_Bottom, "Bottom")
CM_STR_CONST(kCMTextFormatDescriptionRect_Left, "Left")
CM_STR_CONST(kCMTextFormatDescriptionRect_Right, "Right")
CM_STR_CONST(kCMTextFormatDescriptionRect_Top, "Top")
CM_STR_CONST(kCMTextFormatDescriptionStyle_Ascent, "Ascent")
CM_STR_CONST(kCMTextFormatDescriptionStyle_EndChar, "EndChar")
CM_STR_CONST(kCMTextFormatDescriptionStyle_Font, "Font")
CM_STR_CONST(kCMTextFormatDescriptionStyle_FontFace, "FontFace")
CM_STR_CONST(kCMTextFormatDescriptionStyle_FontSize, "FontSize")
CM_STR_CONST(kCMTextFormatDescriptionStyle_ForegroundColor, "ForegroundColor")
CM_STR_CONST(kCMTextFormatDescriptionStyle_Height, "Height")
CM_STR_CONST(kCMTextFormatDescriptionStyle_StartChar, "StartChar")
CM_STR_CONST(kCMTimeCodeFormatDescriptionExtension_SourceReferenceName, "SourceReferenceName")
CM_STR_CONST(kCMTimeCodeFormatDescriptionKey_LangCode, "LangCode")
CM_STR_CONST(kCMTimeCodeFormatDescriptionKey_Value, "Value")
CM_STR_CONST(kCMTimeEpochKey, "epoch")
CM_STR_CONST(kCMTimeFlagsKey, "flags")
CM_STR_CONST(kCMTimeScaleKey, "timescale")
CM_STR_CONST(kCMTimeValueKey, "value")
CM_STR_CONST(kCMTimebaseNotificationKey_EventTime, "EventTime")
CM_STR_CONST(kCMTimebaseNotification_EffectiveRateChanged, "CMTimebaseEffectiveRateChangedNotification")
CM_STR_CONST(kCMTimebaseNotification_MasterDidChange, "CMTimebaseMasterDidChangeNotification")
CM_STR_CONST(kCMTimebaseNotification_SourceDidChange, "CMTimebaseSourceDidChangeNotification")
CM_STR_CONST(kCMTimebaseNotification_TimeJumped, "CMTimebaseTimeJumpedNotification")
CM_STR_CONST(kFigFormatDescriptionExtensionKey_MetadataLocalIDDependencyLists, "MetadataLocalIDDependencyLists")
CM_STR_CONST(kFigFormatDescriptionExtensionKey_MetadataPrimaryLocalIDs, "MetadataPrimaryLocalIDs")
CM_STR_CONST(kFigFormatDescriptionExtension_BitsPerComponent, "BitsPerComponent")
CM_STR_CONST(kFigFormatDescriptionExtension_CommonEncryptionOriginalFormat, "CommonEncryptionOriginalFormat")
CM_STR_CONST(kFigFormatDescriptionExtension_CommonEncryptionProtected, "CommonEncryptionProtected")
CM_STR_CONST(kFigFormatDescriptionExtension_CommonEncryptionTrackEncryptionBox, "CommonEncryptionTrackEncryptionBox")
CM_STR_CONST(kFigFormatDescriptionExtension_FieldsPerSample, "FieldsPerSample")
CM_STR_CONST(kFigFormatDescriptionExtension_HasLeftStereoEyeView, "HasLeftStereoEyeView")
CM_STR_CONST(kFigFormatDescriptionExtension_HasRightStereoEyeView, "HasRightStereoEyeView")
CM_STR_CONST(kFigFormatDescriptionExtension_RequiredButUnrecognizedFormatAtoms, "RequiredButUnrecognizedFormatAtoms")
CM_STR_CONST(kFigFormatDescriptionExtension_ViewPackingKind, "ViewPackingKind")
CM_STR_CONST(kFigFormatDescriptionViewPackingKind_OverUnder, "OverUnder")
CM_STR_CONST(kFigFormatDescriptionViewPackingKind_SideBySide, "SideBySide")
CM_STR_CONST(kFigSampleBufferAttachmentKey_DestRect, "DestRect")
CM_STR_CONST(kFigSampleBufferAttachmentKey_LoudnessInfo, "LoudnessInfo")
CM_STR_CONST(kFigSampleBufferAttachmentKey_SourceRect, "SourceRect")
CM_STR_CONST(kFigSampleBufferAttachmentKey_SourceTrackID, "SourceTrackID")
CM_STR_CONST(kFigSampleBufferAttachmentKey_SymmetricTransform, "SymmetricTransform")
CM_STR_CONST(kFigSampleBufferAttachmentKey_VirtualDisplaySizeForDestRect, "VirtualDisplaySizeForDestRect")
CM_STR_CONST(kFigThreadCreateKey_Identifier, "Identifier")
CM_STR_CONST(kFigThreadPropertyKey_ClientPID, "ClientPID")
CM_STR_CONST(kFigThreadPropertyKey_Priority, "Priority")

__attribute__((constructor))
static void cm_register_static_strings(void) {
    static CMCFStringObj *const s_list[] = {
        &_cm_s_kCMByteStreamProperty_AvailableLength, &_cm_s_kCMByteStreamProperty_WriteSupported,
        &_cm_s_kCMFormatDescriptionColorPrimaries_DCI_P3, &_cm_s_kCMFormatDescriptionColorPrimaries_ITU_R_2020,
        &_cm_s_kCMFormatDescriptionColorPrimaries_P22, &_cm_s_kCMFormatDescriptionColorPrimaries_P3_D65,
        &_cm_s_kCMFormatDescriptionExtensionAtom_ReencryptedSkipPattern, &_cm_s_kCMFormatDescriptionExtensionKey_MetadataKeyTable,
        &_cm_s_kCMFormatDescriptionExtension_AlphaChannelMode, &_cm_s_kCMFormatDescriptionExtension_AmbientViewingEnvironment,
        &_cm_s_kCMFormatDescriptionExtension_AuxiliaryTypeInfo, &_cm_s_kCMFormatDescriptionExtension_BitsPerComponent,
        &_cm_s_kCMFormatDescriptionExtension_BytesPerRow, &_cm_s_kCMFormatDescriptionExtension_ContentColorVolume,
        &_cm_s_kCMFormatDescriptionExtension_ContentLightLevelInfo, &_cm_s_kCMFormatDescriptionExtension_Depth,
        &_cm_s_kCMFormatDescriptionExtension_FormatName, &_cm_s_kCMFormatDescriptionExtension_FullRangeVideo,
        &_cm_s_kCMFormatDescriptionExtension_HasLeftStereoEyeView, &_cm_s_kCMFormatDescriptionExtension_HasRightStereoEyeView,
        &_cm_s_kCMFormatDescriptionExtension_HorizontalDisparityAdjustment, &_cm_s_kCMFormatDescriptionExtension_HorizontalFieldOfView,
        &_cm_s_kCMFormatDescriptionExtension_ICCProfile, &_cm_s_kCMFormatDescriptionExtension_LogTransferFunction,
        &_cm_s_kCMFormatDescriptionExtension_MasteringDisplayColorVolume, &_cm_s_kCMFormatDescriptionExtension_OriginalCompressionSettings,
        &_cm_s_kCMFormatDescriptionExtension_RevisionLevel, &_cm_s_kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms,
        &_cm_s_kCMFormatDescriptionExtension_SpatialQuality, &_cm_s_kCMFormatDescriptionExtension_TemporalQuality,
        &_cm_s_kCMFormatDescriptionExtension_Vendor, &_cm_s_kCMFormatDescriptionExtension_VerbatimISOSampleEntry,
        &_cm_s_kCMFormatDescriptionExtension_VerbatimSampleDescription, &_cm_s_kCMFormatDescriptionExtension_Version,
        &_cm_s_kCMFormatDescriptionExtension_ViewPackingKind, &_cm_s_kCMFormatDescriptionKey_CleanApertureHeightRational,
        &_cm_s_kCMFormatDescriptionKey_CleanApertureHorizontalOffsetRational, &_cm_s_kCMFormatDescriptionKey_CleanApertureVerticalOffsetRational,
        &_cm_s_kCMFormatDescriptionKey_CleanApertureWidthRational, &_cm_s_kCMFormatDescriptionLogTransferFunction_AppleLog2,
        &_cm_s_kCMFormatDescriptionTransferFunction_ITU_R_2020, &_cm_s_kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG,
        &_cm_s_kCMFormatDescriptionTransferFunction_Linear, &_cm_s_kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ,
        &_cm_s_kCMFormatDescriptionTransferFunction_SMPTE_ST_428_1, &_cm_s_kCMFormatDescriptionTransferFunction_sRGB,
        &_cm_s_kCMFormatDescriptionVendor_Apple, &_cm_s_kCMFormatDescriptionViewPackingKind_OverUnder,
        &_cm_s_kCMFormatDescriptionViewPackingKind_SideBySide, &_cm_s_kCMFormatDescriptionYCbCrMatrix_ITU_R_2020,
        &_cm_s_kCMHEVCTemporalLevelInfoKey_ConstraintIndicatorFlags, &_cm_s_kCMHEVCTemporalLevelInfoKey_LevelIndex,
        &_cm_s_kCMHEVCTemporalLevelInfoKey_ProfileCompatibilityFlags, &_cm_s_kCMHEVCTemporalLevelInfoKey_ProfileIndex,
        &_cm_s_kCMHEVCTemporalLevelInfoKey_ProfileSpace, &_cm_s_kCMHEVCTemporalLevelInfoKey_TemporalLevel,
        &_cm_s_kCMHEVCTemporalLevelInfoKey_TierFlag, &_cm_s_kCMImageDescriptionFlavor_ISOFamily,
        &_cm_s_kCMMetadataBaseDataType_RawData, &_cm_s_kCMMetadataFormatDescriptionKey_ConformingDataTypes,
        &_cm_s_kCMMetadataFormatDescriptionKey_DataType, &_cm_s_kCMMetadataFormatDescriptionKey_DataTypeNamespace,
        &_cm_s_kCMMetadataFormatDescriptionKey_LocalID, &_cm_s_kCMMetadataFormatDescriptionKey_Namespace,
        &_cm_s_kCMMetadataFormatDescriptionKey_SetupData, &_cm_s_kCMMetadataFormatDescriptionKey_StructuralDependency,
        &_cm_s_kCMMetadataFormatDescriptionKey_Value, &_cm_s_kCMMetadataFormatDescriptionMetadataSpecificationKey_DataType,
        &_cm_s_kCMMetadataFormatDescriptionMetadataSpecificationKey_Identifier, &_cm_s_kCMMetadataFormatDescription_StructuralDependencyKey_DependencyIsInvalidFlag,
        &_cm_s_kCMSampleAttachmentKey_AudioIndependentSampleDecoderRefreshCount, &_cm_s_kCMSampleAttachmentKey_BytesOfClearDataCount,
        &_cm_s_kCMSampleAttachmentKey_CryptorInitializationVector, &_cm_s_kCMSampleAttachmentKey_CryptorSubsampleAuxiliaryData,
        &_cm_s_kCMSampleAttachmentKey_DependsOnOthers, &_cm_s_kCMSampleAttachmentKey_DisplayImmediately,
        &_cm_s_kCMSampleAttachmentKey_DoNotDisplay, &_cm_s_kCMSampleAttachmentKey_EarlierDisplayTimesAllowed,
        &_cm_s_kCMSampleAttachmentKey_HDR10PlusPerFrameData, &_cm_s_kCMSampleAttachmentKey_HEVCStepwiseTemporalSubLayerAccess,
        &_cm_s_kCMSampleAttachmentKey_HEVCSyncSampleNALUnitType, &_cm_s_kCMSampleAttachmentKey_HEVCTemporalLevelInfo,
        &_cm_s_kCMSampleAttachmentKey_HEVCTemporalSubLayerAccess, &_cm_s_kCMSampleAttachmentKey_HasRedundantCoding,
        &_cm_s_kCMSampleAttachmentKey_IsDependedOnByOthers, &_cm_s_kCMSampleAttachmentKey_NotSync,
        &_cm_s_kCMSampleAttachmentKey_PartialSync, &_cm_s_kCMSampleBufferAttachmentKey_CameraIntrinsicMatrix,
        &_cm_s_kCMSampleBufferAttachmentKey_ClientTimingInfo, &_cm_s_kCMSampleBufferAttachmentKey_DisplayEmptyMediaImmediately,
        &_cm_s_kCMSampleBufferAttachmentKey_DrainAfterDecoding, &_cm_s_kCMSampleBufferAttachmentKey_DroppedFrameReason,
        &_cm_s_kCMSampleBufferAttachmentKey_DroppedFrameReasonInfo, &_cm_s_kCMSampleBufferAttachmentKey_EditBoundary,
        &_cm_s_kCMSampleBufferAttachmentKey_EmptyMedia, &_cm_s_kCMSampleBufferAttachmentKey_EmptyMediaBeforeBeginning,
        &_cm_s_kCMSampleBufferAttachmentKey_EndOfSiriTTSUtterance, &_cm_s_kCMSampleBufferAttachmentKey_EndsPreviousSampleDuration,
        &_cm_s_kCMSampleBufferAttachmentKey_FillDiscontinuitiesWithSilence, &_cm_s_kCMSampleBufferAttachmentKey_GradualDecoderRefresh,
        &_cm_s_kCMSampleBufferAttachmentKey_IsGradualDecoderRefreshAuthoritative, &_cm_s_kCMSampleBufferAttachmentKey_PermanentEmptyMedia,
        &_cm_s_kCMSampleBufferAttachmentKey_PostNotificationWhenConsumed, &_cm_s_kCMSampleBufferAttachmentKey_ResetDecoderBeforeDecoding,
        &_cm_s_kCMSampleBufferAttachmentKey_ResumeOutput, &_cm_s_kCMSampleBufferAttachmentKey_Reverse,
        &_cm_s_kCMSampleBufferAttachmentKey_SampleReferenceByteOffset, &_cm_s_kCMSampleBufferAttachmentKey_SampleReferenceURL,
        &_cm_s_kCMSampleBufferAttachmentKey_SpeedMultiplier, &_cm_s_kCMSampleBufferAttachmentKey_StillImageLensStabilizationInfo,
        &_cm_s_kCMSampleBufferAttachmentKey_TransitionID, &_cm_s_kCMSampleBufferAttachmentKey_TrimDurationAtEnd,
        &_cm_s_kCMSampleBufferAttachmentKey_TrimDurationAtStart, &_cm_s_kCMSampleBufferConduitNotificationParameter_EndPresentationTimeStamp,
        &_cm_s_kCMSampleBufferConduitNotificationParameter_StartPresentationTimeStamp, &_cm_s_kCMTextFormatDescriptionColor_Alpha,
        &_cm_s_kCMTextFormatDescriptionColor_Blue, &_cm_s_kCMTextFormatDescriptionColor_Green,
        &_cm_s_kCMTextFormatDescriptionColor_Red, &_cm_s_kCMTextFormatDescriptionExtension_BackgroundColor,
        &_cm_s_kCMTextFormatDescriptionExtension_DefaultFontName, &_cm_s_kCMTextFormatDescriptionExtension_DefaultStyle,
        &_cm_s_kCMTextFormatDescriptionExtension_DefaultTextBox, &_cm_s_kCMTextFormatDescriptionExtension_DisplayFlags,
        &_cm_s_kCMTextFormatDescriptionExtension_FontTable, &_cm_s_kCMTextFormatDescriptionExtension_HorizontalJustification,
        &_cm_s_kCMTextFormatDescriptionExtension_TextJustification, &_cm_s_kCMTextFormatDescriptionExtension_VerticalJustification,
        &_cm_s_kCMTextFormatDescriptionRect_Bottom, &_cm_s_kCMTextFormatDescriptionRect_Left,
        &_cm_s_kCMTextFormatDescriptionRect_Right, &_cm_s_kCMTextFormatDescriptionRect_Top,
        &_cm_s_kCMTextFormatDescriptionStyle_Ascent, &_cm_s_kCMTextFormatDescriptionStyle_EndChar,
        &_cm_s_kCMTextFormatDescriptionStyle_Font, &_cm_s_kCMTextFormatDescriptionStyle_FontFace,
        &_cm_s_kCMTextFormatDescriptionStyle_FontSize, &_cm_s_kCMTextFormatDescriptionStyle_ForegroundColor,
        &_cm_s_kCMTextFormatDescriptionStyle_Height, &_cm_s_kCMTextFormatDescriptionStyle_StartChar,
        &_cm_s_kCMTimeCodeFormatDescriptionExtension_SourceReferenceName, &_cm_s_kCMTimeCodeFormatDescriptionKey_LangCode,
        &_cm_s_kCMTimeCodeFormatDescriptionKey_Value, &_cm_s_kCMTimeEpochKey,
        &_cm_s_kCMTimeFlagsKey, &_cm_s_kCMTimeScaleKey,
        &_cm_s_kCMTimeValueKey, &_cm_s_kCMTimebaseNotificationKey_EventTime,
        &_cm_s_kCMTimebaseNotification_EffectiveRateChanged, &_cm_s_kCMTimebaseNotification_MasterDidChange,
        &_cm_s_kCMTimebaseNotification_SourceDidChange, &_cm_s_kCMTimebaseNotification_TimeJumped,
        &_cm_s_kFigFormatDescriptionExtensionKey_MetadataLocalIDDependencyLists, &_cm_s_kFigFormatDescriptionExtensionKey_MetadataPrimaryLocalIDs,
        &_cm_s_kFigFormatDescriptionExtension_BitsPerComponent, &_cm_s_kFigFormatDescriptionExtension_CommonEncryptionOriginalFormat,
        &_cm_s_kFigFormatDescriptionExtension_CommonEncryptionProtected, &_cm_s_kFigFormatDescriptionExtension_CommonEncryptionTrackEncryptionBox,
        &_cm_s_kFigFormatDescriptionExtension_FieldsPerSample, &_cm_s_kFigFormatDescriptionExtension_HasLeftStereoEyeView,
        &_cm_s_kFigFormatDescriptionExtension_HasRightStereoEyeView, &_cm_s_kFigFormatDescriptionExtension_RequiredButUnrecognizedFormatAtoms,
        &_cm_s_kFigFormatDescriptionExtension_ViewPackingKind, &_cm_s_kFigFormatDescriptionViewPackingKind_OverUnder,
        &_cm_s_kFigFormatDescriptionViewPackingKind_SideBySide, &_cm_s_kFigSampleBufferAttachmentKey_DestRect,
        &_cm_s_kFigSampleBufferAttachmentKey_LoudnessInfo, &_cm_s_kFigSampleBufferAttachmentKey_SourceRect,
        &_cm_s_kFigSampleBufferAttachmentKey_SourceTrackID, &_cm_s_kFigSampleBufferAttachmentKey_SymmetricTransform,
        &_cm_s_kFigSampleBufferAttachmentKey_VirtualDisplaySizeForDestRect, &_cm_s_kFigThreadCreateKey_Identifier,
        &_cm_s_kFigThreadPropertyKey_ClientPID, &_cm_s_kFigThreadPropertyKey_Priority
    };
    for (size_t i = 0; i < sizeof(s_list) / sizeof(s_list[0]); i++) {
        cm_reg_insert(s_list[i]);
    }
}

/* =========================================================================
 * 4. CMTime & CMTimeRange Exact 128-bit Rational Arithmetic
 * ========================================================================= */
static inline bool cm_time_is_valid(CMTime t) {
    return (t.flags & kCMTimeFlags_Valid) != 0;
}

static inline bool cm_time_is_numeric(CMTime t) {
    return (t.flags & (kCMTimeFlags_Valid | kCMTimeFlags_ImpliedValueFlagsMask)) == kCMTimeFlags_Valid &&
           t.timescale > 0;
}

static int64_t cm_gcd64(int64_t a, int64_t b) {
    if (a < 0) a = -a;
    if (b < 0) b = -b;
    while (b != 0) {
        int64_t t = a % b;
        a = b;
        b = t;
    }
    return a == 0 ? 1 : a;
}

CMTime CMTimeMake(int64_t value, int32_t timescale) {
    CM_LOG("value=%" PRId64 ", timescale=%d", value, timescale);
    if (timescale <= 0) return kCMTimeInvalid;
    CMTime t = { value, timescale, kCMTimeFlags_Valid, 0 };
    return t;
}
CM_EXPORT_ALIAS(CMTime, CMTimeMake)

CMTime CMTimeMakeWithSeconds(Float64 seconds, int32_t preferredTimescale) {
    CM_LOG("seconds=%f, scale=%d", seconds, preferredTimescale);
    if (preferredTimescale <= 0 || isnan(seconds)) return kCMTimeInvalid;
    if (isinf(seconds)) return seconds > 0.0 ? kCMTimePositiveInfinity : kCMTimeNegativeInfinity;
    double scaled = seconds * (double)preferredTimescale;
    int64_t val = (int64_t)llround(scaled);
    CMTimeFlags flags = kCMTimeFlags_Valid;
    if (fabs(scaled - (double)val) > 1e-12) flags |= kCMTimeFlags_HasBeenRounded;
    CMTime t = { val, preferredTimescale, flags, 0 };
    return t;
}
CM_EXPORT_ALIAS(CMTime, CMTimeMakeWithSeconds)

Float64 CMTimeGetSeconds(CMTime time) {
    CM_LOG("val=%" PRId64 "/%d flags=0x%x", time.value, time.timescale, time.flags);
    if (!cm_time_is_valid(time)) return NAN;
    if (time.flags & kCMTimeFlags_PositiveInfinity) return INFINITY;
    if (time.flags & kCMTimeFlags_NegativeInfinity) return -INFINITY;
    if ((time.flags & kCMTimeFlags_Indefinite) || time.timescale <= 0) return NAN;
    return (Float64)time.value / (Float64)time.timescale;
}
CM_EXPORT_ALIAS(Float64, CMTimeGetSeconds)

int32_t CMTimeCompare(CMTime time1, CMTime time2) {
    CM_LOG("t1=%" PRId64 "/%d, t2=%" PRId64 "/%d", time1.value, time1.timescale, time2.value, time2.timescale);
    bool v1 = cm_time_is_valid(time1), v2 = cm_time_is_valid(time2);
    if (!v1 && !v2) return 0;
    if (!v1) return 1;
    if (!v2) return -1;
    if ((time1.flags & kCMTimeFlags_Indefinite) && (time2.flags & kCMTimeFlags_Indefinite)) return 0;
    if (time1.flags & kCMTimeFlags_Indefinite) return 1;
    if (time2.flags & kCMTimeFlags_Indefinite) return -1;
    if (time1.epoch != time2.epoch) return (time1.epoch < time2.epoch) ? -1 : 1;
    if (time1.flags & kCMTimeFlags_PositiveInfinity) return (time2.flags & kCMTimeFlags_PositiveInfinity) ? 0 : 1;
    if (time2.flags & kCMTimeFlags_PositiveInfinity) return -1;
    if (time1.flags & kCMTimeFlags_NegativeInfinity) return (time2.flags & kCMTimeFlags_NegativeInfinity) ? 0 : -1;
    if (time2.flags & kCMTimeFlags_NegativeInfinity) return 1;
    if (time1.timescale <= 0 || time2.timescale <= 0) return 0;
    __int128 lhs = (__int128)time1.value * (__int128)time2.timescale;
    __int128 rhs = (__int128)time2.value * (__int128)time1.timescale;
    return (lhs < rhs) ? -1 : (lhs > rhs ? 1 : 0);
}
CM_EXPORT_ALIAS(int32_t, CMTimeCompare)

CMTime CMTimeConvertScale(CMTime time, int32_t newTimescale, CMTimeRoundingMethod method) {
    CM_LOG("val=%" PRId64 "/%d -> %d (method=%u)", time.value, time.timescale, newTimescale, method);
    if (newTimescale <= 0 || !cm_time_is_valid(time)) return kCMTimeInvalid;
    if (!cm_time_is_numeric(time)) return time;
    if (time.timescale == newTimescale) return time;

    __int128 num = (__int128)time.value * (__int128)newTimescale;
    int64_t den = (int64_t)time.timescale;
    __int128 q = num / den;
    __int128 r = num % den;
    CMTimeFlags flags = time.flags;
    if (r != 0) {
        flags |= kCMTimeFlags_HasBeenRounded;
        __int128 abs_r2 = (r < 0 ? -r : r) * 2;
        switch (method) {
            case kCMTimeRoundingMethod_RoundTowardZero:
                break;
            case kCMTimeRoundingMethod_RoundAwayFromZero:
                q += (num > 0) ? 1 : -1;
                break;
            case kCMTimeRoundingMethod_RoundTowardPositiveInfinity:
                if (num > 0) q += 1;
                break;
            case kCMTimeRoundingMethod_RoundTowardNegativeInfinity:
                if (num < 0) q -= 1;
                break;
            case kCMTimeRoundingMethod_QuickTime:
            case kCMTimeRoundingMethod_RoundHalfAwayFromZero:
            default:
                if (abs_r2 >= den) q += (num > 0) ? 1 : -1;
                break;
        }
    }
    CMTime out = { (int64_t)q, newTimescale, flags, time.epoch };
    return out;
}
CM_EXPORT_ALIAS(CMTime, CMTimeConvertScale)

CMTime CMTimeAdd(CMTime lhs, CMTime rhs) {
    CM_LOG("lhs=%" PRId64 "/%d, rhs=%" PRId64 "/%d", lhs.value, lhs.timescale, rhs.value, rhs.timescale);
    if (!cm_time_is_valid(lhs) || !cm_time_is_valid(rhs)) return kCMTimeInvalid;
    if ((lhs.flags & kCMTimeFlags_Indefinite) || (rhs.flags & kCMTimeFlags_Indefinite)) return kCMTimeIndefinite;
    if ((lhs.flags & kCMTimeFlags_PositiveInfinity) && (rhs.flags & kCMTimeFlags_NegativeInfinity)) return kCMTimeInvalid;
    if ((lhs.flags & kCMTimeFlags_NegativeInfinity) && (rhs.flags & kCMTimeFlags_PositiveInfinity)) return kCMTimeInvalid;
    if ((lhs.flags & kCMTimeFlags_PositiveInfinity) || (rhs.flags & kCMTimeFlags_PositiveInfinity)) return kCMTimePositiveInfinity;
    if ((lhs.flags & kCMTimeFlags_NegativeInfinity) || (rhs.flags & kCMTimeFlags_NegativeInfinity)) return kCMTimeNegativeInfinity;
    if (!cm_time_is_numeric(lhs) || !cm_time_is_numeric(rhs)) return kCMTimeInvalid;

    int64_t g = cm_gcd64(lhs.timescale, rhs.timescale);
    __int128 lcm = ((__int128)lhs.timescale / g) * (__int128)rhs.timescale;
    CMTimeFlags flags = kCMTimeFlags_Valid | ((lhs.flags | rhs.flags) & kCMTimeFlags_HasBeenRounded);
    if (lcm <= 0x7fffffff) {
        int32_t ts = (int32_t)lcm;
        __int128 v = (__int128)lhs.value * (ts / lhs.timescale) + (__int128)rhs.value * (ts / rhs.timescale);
        CMTime out = { (int64_t)v, ts, flags, lhs.epoch };
        return out;
    }
    int32_t ts = lhs.timescale > rhs.timescale ? lhs.timescale : rhs.timescale;
    CMTime c1 = CMTimeConvertScale(lhs, ts, kCMTimeRoundingMethod_Default);
    CMTime c2 = CMTimeConvertScale(rhs, ts, kCMTimeRoundingMethod_Default);
    CMTime out = { c1.value + c2.value, ts, flags | ((c1.flags | c2.flags) & kCMTimeFlags_HasBeenRounded), lhs.epoch };
    return out;
}
CM_EXPORT_ALIAS(CMTime, CMTimeAdd)

CMTime CMTimeSubtract(CMTime lhs, CMTime rhs) {
    CM_LOG("lhs=%" PRId64 "/%d, rhs=%" PRId64 "/%d", lhs.value, lhs.timescale, rhs.value, rhs.timescale);
    if (!cm_time_is_valid(rhs)) return kCMTimeInvalid;
    CMTime neg = rhs;
    if (rhs.flags & kCMTimeFlags_PositiveInfinity) {
        neg = kCMTimeNegativeInfinity;
    } else if (rhs.flags & kCMTimeFlags_NegativeInfinity) {
        neg = kCMTimePositiveInfinity;
    } else if (cm_time_is_numeric(rhs)) {
        neg.value = -rhs.value;
    }
    return CMTimeAdd(lhs, neg);
}
CM_EXPORT_ALIAS(CMTime, CMTimeSubtract)

CMTime CMTimeMultiplyByFloat64(CMTime time, Float64 multiplier) {
    CM_LOG("val=%" PRId64 "/%d * %f", time.value, time.timescale, multiplier);
    if (!cm_time_is_valid(time) || isnan(multiplier)) return kCMTimeInvalid;
    if (!cm_time_is_numeric(time)) return time;
    double sec = CMTimeGetSeconds(time) * multiplier;
    return CMTimeMakeWithSeconds(sec, time.timescale);
}
CM_EXPORT_ALIAS(CMTime, CMTimeMultiplyByFloat64)

CMTime CMTimeMinimum(CMTime time1, CMTime time2) {
    CM_LOG("");
    if (!cm_time_is_valid(time1)) return time1;
    if (!cm_time_is_valid(time2)) return time2;
    return CMTimeCompare(time1, time2) <= 0 ? time1 : time2;
}
CM_EXPORT_ALIAS(CMTime, CMTimeMinimum)

CMTime CMTimeMaximum(CMTime time1, CMTime time2) {
    CM_LOG("");
    if (!cm_time_is_valid(time1)) return time2;
    if (!cm_time_is_valid(time2)) return time1;
    return CMTimeCompare(time1, time2) >= 0 ? time1 : time2;
}
CM_EXPORT_ALIAS(CMTime, CMTimeMaximum)

CFDictionaryRef CMTimeCopyAsDictionary(CMTime time, CFAllocatorRef allocator) {
    (void)allocator;
    CM_LOG("val=%" PRId64 "/%d", time.value, time.timescale);
    CFMutableDictionaryRef d = cm_dict_create();
    if (!d) return NULL;
    CFNumberRef nv = cm_num_create_i64(time.value);
    CFNumberRef ns = cm_num_create_i64(time.timescale);
    CFNumberRef nf = cm_num_create_i64(time.flags);
    CFNumberRef ne = cm_num_create_i64(time.epoch);
    cm_dict_set(d, kCMTimeValueKey, nv);
    cm_dict_set(d, kCMTimeScaleKey, ns);
    cm_dict_set(d, kCMTimeFlagsKey, nf);
    cm_dict_set(d, kCMTimeEpochKey, ne);
    cm_obj_release(nv); cm_obj_release(ns); cm_obj_release(nf); cm_obj_release(ne);
    return d;
}
CM_EXPORT_ALIAS(CFDictionaryRef, CMTimeCopyAsDictionary)

CMTime CMTimeMakeFromDictionary(CFDictionaryRef dictionaryRepresentation) {
    CM_LOG("dict=%p", (const void *)dictionaryRepresentation);
    if (!dictionaryRepresentation) return kCMTimeInvalid;
    int64_t v = 0, s = 0, f = kCMTimeFlags_Valid, e = 0;
    if (!cm_num_get_i64(cm_dict_get(dictionaryRepresentation, kCMTimeValueKey), &v)) return kCMTimeInvalid;
    if (!cm_num_get_i64(cm_dict_get(dictionaryRepresentation, kCMTimeScaleKey), &s)) return kCMTimeInvalid;
    (void)cm_num_get_i64(cm_dict_get(dictionaryRepresentation, kCMTimeFlagsKey), &f);
    (void)cm_num_get_i64(cm_dict_get(dictionaryRepresentation, kCMTimeEpochKey), &e);
    CMTime t = { v, (int32_t)s, (CMTimeFlags)f, e };
    return t;
}
CM_EXPORT_ALIAS(CMTime, CMTimeMakeFromDictionary)

CFStringRef CMTimeCopyDescription(CFAllocatorRef allocator, CMTime time) {
    (void)allocator;
    CM_LOG("val=%" PRId64 "/%d", time.value, time.timescale);
    char buf[128];
    if (!cm_time_is_valid(time)) {
        snprintf(buf, sizeof(buf), "{INVALID}");
    } else if (time.flags & kCMTimeFlags_PositiveInfinity) {
        snprintf(buf, sizeof(buf), "{+INFINITY}");
    } else if (time.flags & kCMTimeFlags_NegativeInfinity) {
        snprintf(buf, sizeof(buf), "{-INFINITY}");
    } else if (time.flags & kCMTimeFlags_Indefinite) {
        snprintf(buf, sizeof(buf), "{INDEFINITE}");
    } else {
        snprintf(buf, sizeof(buf), "{%" PRId64 "/%d = %.6f}", time.value, time.timescale, CMTimeGetSeconds(time));
    }
    return cm_str_create(buf);
}
CM_EXPORT_ALIAS(CFStringRef, CMTimeCopyDescription)

static inline bool cm_range_is_valid(CMTimeRange r) {
    return cm_time_is_valid(r.start) && cm_time_is_valid(r.duration) &&
           r.start.epoch == 0 && r.duration.epoch == 0 &&
           !(r.duration.flags & kCMTimeFlags_NegativeInfinity) &&
           (!cm_time_is_numeric(r.duration) || r.duration.value >= 0);
}

CMTimeRange CMTimeRangeMake(CMTime start, CMTime duration) {
    CM_LOG("start=%" PRId64 "/%d, dur=%" PRId64 "/%d", start.value, start.timescale, duration.value, duration.timescale);
    CMTimeRange r = { start, duration };
    if (!cm_range_is_valid(r)) return kCMTimeRangeInvalid;
    return r;
}
CM_EXPORT_ALIAS(CMTimeRange, CMTimeRangeMake)

CMTimeRange CMTimeRangeFromTimeToTime(CMTime start, CMTime end) {
    CM_LOG("");
    CMTime dur = CMTimeSubtract(end, start);
    return CMTimeRangeMake(start, dur);
}
CM_EXPORT_ALIAS(CMTimeRange, CMTimeRangeFromTimeToTime)

CMTime CMTimeRangeGetEnd(CMTimeRange range) {
    CM_LOG("");
    if (!cm_range_is_valid(range)) return kCMTimeInvalid;
    return CMTimeAdd(range.start, range.duration);
}
CM_EXPORT_ALIAS(CMTime, CMTimeRangeGetEnd)

Boolean CMTimeRangeEqual(CMTimeRange range1, CMTimeRange range2) {
    CM_LOG("");
    bool v1 = cm_range_is_valid(range1), v2 = cm_range_is_valid(range2);
    if (!v1 && !v2) return 1;
    if (!v1 || !v2) return 0;
    return (CMTimeCompare(range1.start, range2.start) == 0 &&
            CMTimeCompare(range1.duration, range2.duration) == 0) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMTimeRangeEqual)

Boolean CMTimeRangeContainsTime(CMTimeRange range, CMTime time) {
    CM_LOG("");
    if (!cm_range_is_valid(range) || !cm_time_is_valid(time)) return 0;
    if (CMTimeCompare(time, range.start) < 0) return 0;
    CMTime end = CMTimeRangeGetEnd(range);
    return (CMTimeCompare(time, end) < 0) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMTimeRangeContainsTime)

Boolean CMTimeRangeContainsTimeRange(CMTimeRange range, CMTimeRange otherRange) {
    CM_LOG("");
    if (!cm_range_is_valid(range) || !cm_range_is_valid(otherRange)) return 0;
    if (CMTimeCompare(otherRange.start, range.start) < 0) return 0;
    return (CMTimeCompare(CMTimeRangeGetEnd(otherRange), CMTimeRangeGetEnd(range)) <= 0) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMTimeRangeContainsTimeRange)

CMTimeRange CMTimeRangeGetIntersection(CMTimeRange range, CMTimeRange otherRange) {
    CM_LOG("");
    if (!cm_range_is_valid(range) || !cm_range_is_valid(otherRange)) return kCMTimeRangeInvalid;
    CMTime s = CMTimeMaximum(range.start, otherRange.start);
    CMTime e = CMTimeMinimum(CMTimeRangeGetEnd(range), CMTimeRangeGetEnd(otherRange));
    if (CMTimeCompare(e, s) < 0) {
        return CMTimeRangeMake(s, kCMTimeZero);
    }
    return CMTimeRangeFromTimeToTime(s, e);
}
CM_EXPORT_ALIAS(CMTimeRange, CMTimeRangeGetIntersection)

CMTimeRange CMTimeRangeGetUnion(CMTimeRange range, CMTimeRange otherRange) {
    CM_LOG("");
    bool v1 = cm_range_is_valid(range), v2 = cm_range_is_valid(otherRange);
    if (!v1 && !v2) return kCMTimeRangeInvalid;
    if (!v1) return otherRange;
    if (!v2) return range;
    CMTime s = CMTimeMinimum(range.start, otherRange.start);
    CMTime e = CMTimeMaximum(CMTimeRangeGetEnd(range), CMTimeRangeGetEnd(otherRange));
    return CMTimeRangeFromTimeToTime(s, e);
}
CM_EXPORT_ALIAS(CMTimeRange, CMTimeRangeGetUnion)

/* =========================================================================
 * 5. CMAttachment Bearer Table
 * ========================================================================= */
typedef struct CMAttEntry {
    const void *bearer;
    CFMutableDictionaryRef prop;
    CFMutableDictionaryRef nonprop;
} CMAttEntry;

static pthread_mutex_t g_att_lock = PTHREAD_MUTEX_INITIALIZER;
static CMAttEntry *g_att_entries = NULL;
static size_t g_att_count = 0;
static size_t g_att_cap = 0;

static CMAttEntry *cm_att_find_or_create_locked(const void *bearer, bool create) {
    for (size_t i = 0; i < g_att_count; i++) {
        if (g_att_entries[i].bearer == bearer) return &g_att_entries[i];
    }
    if (!create) return NULL;
    if (g_att_count == g_att_cap) {
        size_t ncap = g_att_cap == 0 ? 16 : g_att_cap * 2;
        CMAttEntry *ne = (CMAttEntry *)realloc(g_att_entries, ncap * sizeof(CMAttEntry));
        if (!ne) return NULL;
        g_att_entries = ne;
        g_att_cap = ncap;
    }
    CMAttEntry *e = &g_att_entries[g_att_count++];
    e->bearer = bearer;
    e->prop = cm_dict_create();
    e->nonprop = cm_dict_create();
    return e;
}

static void cm_attachments_remove_bearer(const void *target) {
    CFMutableDictionaryRef prop = NULL;
    CFMutableDictionaryRef nonprop = NULL;
    pthread_mutex_lock(&g_att_lock);
    for (size_t i = 0; i < g_att_count; i++) {
        if (g_att_entries[i].bearer == target) {
            prop = g_att_entries[i].prop;
            nonprop = g_att_entries[i].nonprop;
            g_att_entries[i] = g_att_entries[--g_att_count];
            break;
        }
    }
    pthread_mutex_unlock(&g_att_lock);
    cm_obj_release(prop);
    cm_obj_release(nonprop);
}

void CMSetAttachment(CMAttachmentBearerRef target, CFStringRef key, CFTypeRef value, CMAttachmentMode attachmentMode) {
    CM_LOG("target=%p, mode=%u", target, attachmentMode);
    if (!target || !key) return;
    pthread_mutex_lock(&g_att_lock);
    CMAttEntry *e = cm_att_find_or_create_locked(target, true);
    if (e) {
        cm_dict_set(e->prop, key, NULL);
        cm_dict_set(e->nonprop, key, NULL);
        CFMutableDictionaryRef dst = (attachmentMode == kCMAttachmentMode_ShouldPropagate) ? e->prop : e->nonprop;
        cm_dict_set(dst, key, value);
    }
    pthread_mutex_unlock(&g_att_lock);
}
CM_EXPORT_ALIAS(void, CMSetAttachment)

CFTypeRef CMGetAttachment(CMAttachmentBearerRef target, CFStringRef key, CMAttachmentMode *attachmentModeOut) {
    CM_LOG("target=%p", target);
    if (!target || !key) return NULL;
    CFTypeRef val = NULL;
    pthread_mutex_lock(&g_att_lock);
    CMAttEntry *e = cm_att_find_or_create_locked(target, false);
    if (e) {
        val = cm_dict_get(e->prop, key);
        if (val) {
            if (attachmentModeOut) *attachmentModeOut = kCMAttachmentMode_ShouldPropagate;
        } else {
            val = cm_dict_get(e->nonprop, key);
            if (val && attachmentModeOut) *attachmentModeOut = kCMAttachmentMode_ShouldNotPropagate;
        }
    }
    pthread_mutex_unlock(&g_att_lock);
    return val;
}
CM_EXPORT_ALIAS(CFTypeRef, CMGetAttachment)

void CMSetAttachments(CMAttachmentBearerRef target, CFDictionaryRef theAttachments, CMAttachmentMode attachmentMode) {
    CM_LOG("target=%p, mode=%u", target, attachmentMode);
    if (!target || !theAttachments) return;
    size_t n = cm_dict_count(theAttachments);
    for (size_t i = 0; i < n; i++) {
        const void *k = NULL, *v = NULL;
        if (cm_dict_get_entry_at(theAttachments, i, &k, &v)) {
            CMSetAttachment(target, (CFStringRef)k, v, attachmentMode);
        }
    }
}
CM_EXPORT_ALIAS(void, CMSetAttachments)

CFDictionaryRef CMCopyDictionaryOfAttachments(CFAllocatorRef allocator, CMAttachmentBearerRef target, CMAttachmentMode attachmentMode) {
    (void)allocator;
    CM_LOG("target=%p, mode=%u", target, attachmentMode);
    if (!target) return NULL;
    CFDictionaryRef res = NULL;
    pthread_mutex_lock(&g_att_lock);
    CMAttEntry *e = cm_att_find_or_create_locked(target, false);
    if (e) {
        CFDictionaryRef src = (attachmentMode == kCMAttachmentMode_ShouldPropagate) ? e->prop : e->nonprop;
        if (cm_dict_count(src) > 0) res = cm_dict_copy(src);
    }
    pthread_mutex_unlock(&g_att_lock);
    return res;
}
CM_EXPORT_ALIAS(CFDictionaryRef, CMCopyDictionaryOfAttachments)

void CMPropagateAttachments(CMAttachmentBearerRef source, CMAttachmentBearerRef destination) {
    CM_LOG("src=%p -> dst=%p", source, destination);
    if (!source || !destination || source == destination) return;
    CFDictionaryRef prop = CMCopyDictionaryOfAttachments(NULL, source, kCMAttachmentMode_ShouldPropagate);
    if (prop) {
        CMSetAttachments(destination, prop, kCMAttachmentMode_ShouldPropagate);
        cm_obj_release(prop);
    }
}
CM_EXPORT_ALIAS(void, CMPropagateAttachments)

/* =========================================================================
 * 6. CMBlockBuffer & CMMemoryPool
 * ========================================================================= */
struct OpaqueCMBlockBuffer {
    CMObjHeader hdr;
    pthread_mutex_t lock;
    uint8_t *data;
    size_t len;
    size_t cap;
    bool owns_data;
    CMBlockBufferCustomBlockSource custom_src;
    bool has_custom_src;
    size_t custom_alloc_size;
    void *custom_base;
};

static void cm_bbuf_destroy(void *p) {
    struct OpaqueCMBlockBuffer *b = (struct OpaqueCMBlockBuffer *)p;
    if (b->has_custom_src && b->custom_src.FreeBlock && b->custom_base) {
        b->custom_src.FreeBlock(b->custom_src.refCon, b->custom_base, b->custom_alloc_size);
    } else if (b->owns_data && b->data) {
        free(b->data);
    }
    pthread_mutex_destroy(&b->lock);
}

static OSStatus cm_bbuf_ensure_owned_cap(struct OpaqueCMBlockBuffer *b, size_t needed) {
    if (b->owns_data && needed <= b->cap && b->data) return noErr;
    size_t ncap = b->cap == 0 ? 64 : b->cap;
    while (ncap < needed) ncap *= 2;
    uint8_t *nd = (uint8_t *)calloc(1, ncap);
    if (!nd) return kCMBlockBufferBlockAllocationFailedErr;
    if (b->data && b->len > 0) memcpy(nd, b->data, b->len);
    if (b->has_custom_src && b->custom_src.FreeBlock && b->custom_base) {
        b->custom_src.FreeBlock(b->custom_src.refCon, b->custom_base, b->custom_alloc_size);
        b->has_custom_src = false;
        b->custom_base = NULL;
    } else if (b->owns_data && b->data) {
        free(b->data);
    }
    b->data = nd;
    b->cap = ncap;
    b->owns_data = true;
    return noErr;
}

CFTypeID CMBlockBufferGetTypeID(void) {
    CM_LOG("");
    return 0x434D4242UL;
}
CM_EXPORT_ALIAS(CFTypeID, CMBlockBufferGetTypeID)

OSStatus CMBlockBufferCreateEmpty(CFAllocatorRef structureAllocator, uint32_t subBlockCapacity, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut) {
    (void)structureAllocator; (void)subBlockCapacity; (void)flags;
    CM_LOG("cap=%u, flags=0x%x", subBlockCapacity, flags);
    if (!blockBufferOut) return kCMBlockBufferBadPointerParameterErr;
    struct OpaqueCMBlockBuffer *b = (struct OpaqueCMBlockBuffer *)cm_obj_alloc(sizeof(*b), CM_KIND_BLOCK_BUFFER, cm_bbuf_destroy);
    if (!b) return kCMBlockBufferStructureAllocationFailedErr;
    pthread_mutex_init(&b->lock, NULL);
    b->owns_data = true;
    *blockBufferOut = b;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferCreateEmpty)

OSStatus CMBlockBufferCreateWithMemoryBlock(CFAllocatorRef structureAllocator, void *memoryBlock, size_t blockLength, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut) {
    (void)structureAllocator; (void)blockAllocator;
    CM_LOG("mem=%p, blockLen=%zu, off=%zu, dataLen=%zu", memoryBlock, blockLength, offsetToData, dataLength);
    if (!blockBufferOut) return kCMBlockBufferBadPointerParameterErr;
    if (offsetToData + dataLength > blockLength) return kCMBlockBufferBadOffsetParameterErr;

    CMBlockBufferRef b = NULL;
    OSStatus st = CMBlockBufferCreateEmpty(NULL, 0, flags, &b);
    if (st != noErr) return st;

    if (!memoryBlock) {
        if (customBlockSource && customBlockSource->AllocateBlock) {
            void * base = customBlockSource->AllocateBlock(customBlockSource->refCon, blockLength > 0 ? blockLength : 1);
            if (!base) { cm_obj_release(b); return kCMBlockBufferBlockAllocationFailedErr; }
            b->data = (uint8_t *)base + offsetToData;
            b->len = dataLength;
            b->cap = dataLength;
            b->owns_data = false;
            b->has_custom_src = true;
            b->custom_src = *customBlockSource;
            b->custom_base = base;
            b->custom_alloc_size = blockLength;
        } else {
            st = cm_bbuf_ensure_owned_cap(b, dataLength > 0 ? dataLength : 1);
            if (st != noErr) { cm_obj_release(b); return st; }
            b->len = dataLength;
        }
    } else if (flags & kCMBlockBufferAlwaysCopyDataFlag) {
        st = cm_bbuf_ensure_owned_cap(b, dataLength > 0 ? dataLength : 1);
        if (st != noErr) { cm_obj_release(b); return st; }
        if (dataLength > 0) memcpy(b->data, (const uint8_t *)memoryBlock + offsetToData, dataLength);
        b->len = dataLength;
    } else {
        b->data = (uint8_t *)memoryBlock + offsetToData;
        b->len = dataLength;
        b->cap = blockLength - offsetToData;
        b->owns_data = false;
        if (customBlockSource) {
            b->has_custom_src = true;
            b->custom_src = *customBlockSource;
            b->custom_base = memoryBlock;
            b->custom_alloc_size = blockLength;
        }
    }
    *blockBufferOut = b;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferCreateWithMemoryBlock)

OSStatus CMBlockBufferCreateWithBufferReference(CFAllocatorRef structureAllocator, CMBlockBufferRef bufferReference, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut) {
    CM_LOG("ref=%p, off=%zu, len=%zu", (const void *)bufferReference, offsetToData, dataLength);
    if (!blockBufferOut) return kCMBlockBufferBadPointerParameterErr;
    if (!bufferReference && !(flags & kCMBlockBufferPermitEmptyReferenceFlag)) return kCMBlockBufferBadPointerParameterErr;
    if (!bufferReference) return CMBlockBufferCreateEmpty(structureAllocator, 0, flags, blockBufferOut);
    return CMBlockBufferCreateContiguous(structureAllocator, bufferReference, NULL, NULL, offsetToData, dataLength, flags, blockBufferOut);
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferCreateWithBufferReference)

OSStatus CMBlockBufferCreateContiguous(CFAllocatorRef structureAllocator, CMBlockBufferRef sourceBuffer, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut) {
    (void)blockAllocator; (void)customBlockSource;
    CM_LOG("src=%p, off=%zu, len=%zu", (const void *)sourceBuffer, offsetToData, dataLength);
    if (!blockBufferOut || !sourceBuffer || !cm_obj_is_kind(sourceBuffer, CM_KIND_BLOCK_BUFFER)) {
        return kCMBlockBufferBadPointerParameterErr;
    }
    size_t total = CMBlockBufferGetDataLength(sourceBuffer);
    if (offsetToData + dataLength > total) return kCMBlockBufferBadOffsetParameterErr;
    CMBlockBufferRef out = NULL;
    OSStatus st = CMBlockBufferCreateEmpty(structureAllocator, 0, flags, &out);
    if (st != noErr) return st;
    st = cm_bbuf_ensure_owned_cap(out, dataLength > 0 ? dataLength : 1);
    if (st != noErr) { cm_obj_release(out); return st; }
    if (dataLength > 0) {
        st = CMBlockBufferCopyDataBytes(sourceBuffer, offsetToData, dataLength, out->data);
        if (st != noErr) { cm_obj_release(out); return st; }
    }
    out->len = dataLength;
    *blockBufferOut = out;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferCreateContiguous)

OSStatus CMBlockBufferAppendMemoryBlock(CMBlockBufferRef theBuffer, void *memoryBlock, size_t blockLength, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags) {
    (void)blockAllocator; (void)flags;
    CM_LOG("buf=%p, dataLen=%zu", (const void *)theBuffer, dataLength);
    if (!theBuffer || !cm_obj_is_kind(theBuffer, CM_KIND_BLOCK_BUFFER)) return kCMBlockBufferBadPointerParameterErr;
    if (offsetToData + dataLength > blockLength) return kCMBlockBufferBadOffsetParameterErr;

    void *tmp_alloc = NULL;
    if (!memoryBlock && customBlockSource && customBlockSource->AllocateBlock) {
        tmp_alloc = customBlockSource->AllocateBlock(customBlockSource->refCon, blockLength > 0 ? blockLength : 1);
        if (!tmp_alloc) return kCMBlockBufferBlockAllocationFailedErr;
    }

    pthread_mutex_lock(&theBuffer->lock);
    OSStatus st = cm_bbuf_ensure_owned_cap(theBuffer, theBuffer->len + dataLength);
    if (st == noErr && dataLength > 0) {
        const void *src = memoryBlock ? ((const uint8_t *)memoryBlock + offsetToData)
                                      : (tmp_alloc ? ((const uint8_t *)tmp_alloc + offsetToData) : NULL);
        if (src) {
            memcpy(theBuffer->data + theBuffer->len, src, dataLength);
        } else {
            memset(theBuffer->data + theBuffer->len, 0, dataLength);
        }
        theBuffer->len += dataLength;
    }
    pthread_mutex_unlock(&theBuffer->lock);
    if (tmp_alloc && customBlockSource && customBlockSource->FreeBlock) {
        customBlockSource->FreeBlock(customBlockSource->refCon, tmp_alloc, blockLength);
    }
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferAppendMemoryBlock)

OSStatus CMBlockBufferAppendBufferReference(CMBlockBufferRef theBuffer, CMBlockBufferRef targetBBuf, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags) {
    (void)flags;
    CM_LOG("buf=%p <- target=%p (%zu B)", (const void *)theBuffer, (const void *)targetBBuf, dataLength);
    if (!theBuffer || !targetBBuf || !cm_obj_is_kind(theBuffer, CM_KIND_BLOCK_BUFFER) || !cm_obj_is_kind(targetBBuf, CM_KIND_BLOCK_BUFFER)) {
        return kCMBlockBufferBadPointerParameterErr;
    }
    if (dataLength == 0) dataLength = CMBlockBufferGetDataLength(targetBBuf) - offsetToData;
    uint8_t *tmp = dataLength > 0 ? (uint8_t *)malloc(dataLength) : NULL;
    if (dataLength > 0 && !tmp) return kCMBlockBufferBlockAllocationFailedErr;
    OSStatus st = dataLength > 0 ? CMBlockBufferCopyDataBytes(targetBBuf, offsetToData, dataLength, tmp) : noErr;
    if (st == noErr) {
        st = CMBlockBufferAppendMemoryBlock(theBuffer, tmp, dataLength, NULL, NULL, 0, dataLength, kCMBlockBufferAlwaysCopyDataFlag);
    }
    free(tmp);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferAppendBufferReference)

OSStatus CMBlockBufferCopyDataBytes(CMBlockBufferRef theSourceBuffer, size_t offsetToData, size_t dataLength, void *destination) {
    CM_LOG("src=%p, off=%zu, len=%zu", (const void *)theSourceBuffer, offsetToData, dataLength);
    if (!theSourceBuffer || !destination || !cm_obj_is_kind(theSourceBuffer, CM_KIND_BLOCK_BUFFER)) {
        return kCMBlockBufferBadPointerParameterErr;
    }
    OSStatus st = noErr;
    pthread_mutex_lock(&theSourceBuffer->lock);
    if (offsetToData + dataLength > theSourceBuffer->len) {
        st = kCMBlockBufferBadOffsetParameterErr;
    } else if (dataLength > 0 && theSourceBuffer->data) {
        memcpy(destination, theSourceBuffer->data + offsetToData, dataLength);
    }
    pthread_mutex_unlock(&theSourceBuffer->lock);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferCopyDataBytes)

OSStatus CMBlockBufferReplaceDataBytes(const void *sourceBytes, CMBlockBufferRef destinationBuffer, size_t offsetIntoDestination, size_t dataLength) {
    CM_LOG("dst=%p, off=%zu, len=%zu", (const void *)destinationBuffer, offsetIntoDestination, dataLength);
    if (!sourceBytes || !destinationBuffer || !cm_obj_is_kind(destinationBuffer, CM_KIND_BLOCK_BUFFER)) {
        return kCMBlockBufferBadPointerParameterErr;
    }
    OSStatus st = noErr;
    pthread_mutex_lock(&destinationBuffer->lock);
    if (offsetIntoDestination + dataLength > destinationBuffer->len) {
        st = kCMBlockBufferBadOffsetParameterErr;
    } else if (dataLength > 0 && destinationBuffer->data) {
        memcpy(destinationBuffer->data + offsetIntoDestination, sourceBytes, dataLength);
    }
    pthread_mutex_unlock(&destinationBuffer->lock);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferReplaceDataBytes)

OSStatus CMBlockBufferFillDataBytes(char fillByte, CMBlockBufferRef destinationBuffer, size_t offsetIntoDestination, size_t dataLength) {
    CM_LOG("dst=%p, byte=0x%02x, len=%zu", (const void *)destinationBuffer, (unsigned char)fillByte, dataLength);
    if (!destinationBuffer || !cm_obj_is_kind(destinationBuffer, CM_KIND_BLOCK_BUFFER)) {
        return kCMBlockBufferBadPointerParameterErr;
    }
    OSStatus st = noErr;
    pthread_mutex_lock(&destinationBuffer->lock);
    if (offsetIntoDestination + dataLength > destinationBuffer->len) {
        st = kCMBlockBufferBadOffsetParameterErr;
    } else if (dataLength > 0 && destinationBuffer->data) {
        memset(destinationBuffer->data + offsetIntoDestination, (unsigned char)fillByte, dataLength);
    }
    pthread_mutex_unlock(&destinationBuffer->lock);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferFillDataBytes)

OSStatus CMBlockBufferGetDataPointer(CMBlockBufferRef theBuffer, size_t offset, size_t *lengthAtOffsetOut, size_t *totalLengthOut, char **dataPointerOut) {
    CM_LOG("buf=%p, off=%zu", (const void *)theBuffer, offset);
    if (!theBuffer || !cm_obj_is_kind(theBuffer, CM_KIND_BLOCK_BUFFER)) return kCMBlockBufferBadPointerParameterErr;
    OSStatus st = noErr;
    pthread_mutex_lock(&theBuffer->lock);
    if (theBuffer->len == 0 && offset == 0) {
        if (lengthAtOffsetOut) *lengthAtOffsetOut = 0;
        if (totalLengthOut) *totalLengthOut = 0;
        if (dataPointerOut) *dataPointerOut = (char *)theBuffer->data;
    } else if (offset >= theBuffer->len) {
        st = kCMBlockBufferBadOffsetParameterErr;
    } else {
        if (lengthAtOffsetOut) *lengthAtOffsetOut = theBuffer->len - offset;
        if (totalLengthOut) *totalLengthOut = theBuffer->len;
        if (dataPointerOut) *dataPointerOut = (char *)(theBuffer->data + offset);
    }
    pthread_mutex_unlock(&theBuffer->lock);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMBlockBufferGetDataPointer)

size_t CMBlockBufferGetDataLength(CMBlockBufferRef theBuffer) {
    CM_LOG("buf=%p", (const void *)theBuffer);
    if (!theBuffer || !cm_obj_is_kind(theBuffer, CM_KIND_BLOCK_BUFFER)) return 0;
    pthread_mutex_lock(&theBuffer->lock);
    size_t n = theBuffer->len;
    pthread_mutex_unlock(&theBuffer->lock);
    return n;
}
CM_EXPORT_ALIAS(size_t, CMBlockBufferGetDataLength)

Boolean CMBlockBufferIsRangeContiguous(CMBlockBufferRef theBuffer, size_t offset, size_t length) {
    CM_LOG("buf=%p, off=%zu, len=%zu", (const void *)theBuffer, offset, length);
    if (!theBuffer || !cm_obj_is_kind(theBuffer, CM_KIND_BLOCK_BUFFER)) return 0;
    size_t total = CMBlockBufferGetDataLength(theBuffer);
    return (offset + length <= total) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMBlockBufferIsRangeContiguous)

struct OpaqueCMMemoryPool {
    CMObjHeader hdr;
    CFDictionaryRef options;
};

static void cm_mempool_destroy(void *p) {
    cm_obj_release(((struct OpaqueCMMemoryPool *)p)->options);
}

CMMemoryPoolRef CMMemoryPoolCreate(CFDictionaryRef options) {
    CM_LOG("options=%p", (const void *)options);
    struct OpaqueCMMemoryPool *mp = (struct OpaqueCMMemoryPool *)cm_obj_alloc(sizeof(*mp), CM_KIND_MEMORY_POOL, cm_mempool_destroy);
    if (mp && options) mp->options = cm_dict_copy(options);
    return mp;
}
CM_EXPORT_ALIAS(CMMemoryPoolRef, CMMemoryPoolCreate)

/* =========================================================================
 * 7. CMFormatDescription, CMVideoFormatDescription & CMMetadataFormatDescription
 * ========================================================================= */
#define CM_MAX_PARAM_SETS 8

struct opaqueCMFormatDescription {
    CMObjHeader hdr;
    CMMediaType mediaType;
    FourCharCode mediaSubType;
    CMVideoDimensions dims;
    CFMutableDictionaryRef extensions;
    int nalHeaderLen;
    size_t paramSetCount;
    uint8_t *paramSets[CM_MAX_PARAM_SETS];
    size_t paramSetSizes[CM_MAX_PARAM_SETS];
};

static void cm_fdesc_destroy(void *p) {
    struct opaqueCMFormatDescription *fd = (struct opaqueCMFormatDescription *)p;
    cm_obj_release(fd->extensions);
    for (size_t i = 0; i < fd->paramSetCount; i++) free(fd->paramSets[i]);
}

CFTypeID CMFormatDescriptionGetTypeID(void) {
    CM_LOG("");
    return 0x434D4644UL;
}
CM_EXPORT_ALIAS(CFTypeID, CMFormatDescriptionGetTypeID)

CMMediaType CMFormatDescriptionGetMediaType(CMFormatDescriptionRef desc) {
    CM_LOG("desc=%p", (const void *)desc);
    if (!desc || !cm_obj_is_kind(desc, CM_KIND_FORMAT_DESC)) return 0;
    return desc->mediaType;
}
CM_EXPORT_ALIAS(CMMediaType, CMFormatDescriptionGetMediaType)

FourCharCode CMFormatDescriptionGetMediaSubType(CMFormatDescriptionRef desc) {
    CM_LOG("desc=%p", (const void *)desc);
    if (!desc || !cm_obj_is_kind(desc, CM_KIND_FORMAT_DESC)) return 0;
    return desc->mediaSubType;
}
CM_EXPORT_ALIAS(FourCharCode, CMFormatDescriptionGetMediaSubType)

CFDictionaryRef CMFormatDescriptionGetExtensions(CMFormatDescriptionRef desc) {
    CM_LOG("desc=%p", (const void *)desc);
    if (!desc || !cm_obj_is_kind(desc, CM_KIND_FORMAT_DESC)) return NULL;
    return desc->extensions;
}
CM_EXPORT_ALIAS(CFDictionaryRef, CMFormatDescriptionGetExtensions)

CFPropertyListRef CMFormatDescriptionGetExtension(CMFormatDescriptionRef desc, CFStringRef extensionKey) {
    CM_LOG("desc=%p", (const void *)desc);
    if (!desc || !extensionKey || !cm_obj_is_kind(desc, CM_KIND_FORMAT_DESC)) return NULL;
    return cm_dict_get(desc->extensions, extensionKey);
}
CM_EXPORT_ALIAS(CFPropertyListRef, CMFormatDescriptionGetExtension)

Boolean CMFormatDescriptionEqualIgnoringExtensionKeys(CMFormatDescriptionRef fd1, CMFormatDescriptionRef fd2, CFTypeRef ignoreExt, CFTypeRef ignoreAtoms) {
    (void)ignoreExt; (void)ignoreAtoms;
    CM_LOG("fd1=%p, fd2=%p", (const void *)fd1, (const void *)fd2);
    if (fd1 == fd2) return 1;
    if (!fd1 || !fd2 || !cm_obj_is_kind(fd1, CM_KIND_FORMAT_DESC) || !cm_obj_is_kind(fd2, CM_KIND_FORMAT_DESC)) return 0;
    return (fd1->mediaType == fd2->mediaType &&
            fd1->mediaSubType == fd2->mediaSubType &&
            fd1->dims.width == fd2->dims.width &&
            fd1->dims.height == fd2->dims.height) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMFormatDescriptionEqualIgnoringExtensionKeys)

OSStatus CMVideoFormatDescriptionCreate(CFAllocatorRef allocator, CMVideoCodecType codecType, int32_t width, int32_t height, CFDictionaryRef extensions, CMVideoFormatDescriptionRef *formatDescriptionOut) {
    (void)allocator;
    CM_LOG("codec=0x%08x, %dx%d", codecType, width, height);
    if (!formatDescriptionOut || width <= 0 || height <= 0) return kCMFormatDescriptionError_InvalidParameter;
    struct opaqueCMFormatDescription *fd = (struct opaqueCMFormatDescription *)cm_obj_alloc(sizeof(*fd), CM_KIND_FORMAT_DESC, cm_fdesc_destroy);
    if (!fd) return kCMFormatDescriptionError_AllocationFailed;
    fd->mediaType = kCMMediaType_Video;
    fd->mediaSubType = codecType;
    fd->dims.width = width;
    fd->dims.height = height;
    fd->nalHeaderLen = 4;
    fd->extensions = extensions ? cm_dict_copy(extensions) : cm_dict_create();
    *formatDescriptionOut = fd;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCreate)

OSStatus CMVideoFormatDescriptionCreateForImageBuffer(CFAllocatorRef allocator, CVImageBufferRef imageBuffer, CMVideoFormatDescriptionRef *formatDescriptionOut) {
    CM_LOG("img=%p", imageBuffer);
    if (!imageBuffer || !formatDescriptionOut) return kCMFormatDescriptionError_InvalidParameter;
    return CMVideoFormatDescriptionCreate(allocator, 0x34323076u /* '420v' */, 1920, 1080, NULL, formatDescriptionOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCreateForImageBuffer)

OSStatus CMVideoFormatDescriptionCreateFromHEVCParameterSets(CFAllocatorRef allocator, size_t parameterSetCount, const uint8_t *const *parameterSetPointers, const size_t *parameterSetSizes, int NALUnitHeaderLength, CFDictionaryRef extensions, CMFormatDescriptionRef *formatDescriptionOut) {
    CM_LOG("count=%zu, nalLen=%d", parameterSetCount, NALUnitHeaderLength);
    if (!formatDescriptionOut || parameterSetCount == 0 || !parameterSetPointers || !parameterSetSizes) {
        return kCMFormatDescriptionError_InvalidParameter;
    }
    if (NALUnitHeaderLength != 1 && NALUnitHeaderLength != 2 && NALUnitHeaderLength != 4) {
        return kCMFormatDescriptionError_InvalidParameter;
    }
    CMVideoFormatDescriptionRef fd = NULL;
    OSStatus st = CMVideoFormatDescriptionCreate(allocator, 0x68766331u /* 'hvc1' */, 1920, 1080, extensions, &fd);
    if (st != noErr) return st;
    fd->nalHeaderLen = NALUnitHeaderLength;
    size_t n = parameterSetCount < CM_MAX_PARAM_SETS ? parameterSetCount : CM_MAX_PARAM_SETS;
    for (size_t i = 0; i < n; i++) {
        fd->paramSets[i] = (uint8_t *)malloc(parameterSetSizes[i] > 0 ? parameterSetSizes[i] : 1);
        if (fd->paramSets[i] && parameterSetSizes[i] > 0) {
            memcpy(fd->paramSets[i], parameterSetPointers[i], parameterSetSizes[i]);
        }
        fd->paramSetSizes[i] = parameterSetSizes[i];
    }
    fd->paramSetCount = n;
    *formatDescriptionOut = fd;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCreateFromHEVCParameterSets)

OSStatus CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionData(CFAllocatorRef allocator, const uint8_t *imageDescriptionData, size_t size, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMVideoFormatDescriptionRef *formatDescriptionOut) {
    (void)stringEncoding; (void)flavor;
    CM_LOG("size=%zu", size);
    if (!imageDescriptionData || size < 36 || !formatDescriptionOut) return kCMFormatDescriptionError_InvalidParameter;
    uint32_t codec = ((uint32_t)imageDescriptionData[4] << 24) | ((uint32_t)imageDescriptionData[5] << 16) |
                     ((uint32_t)imageDescriptionData[6] << 8)  | (uint32_t)imageDescriptionData[7];
    int32_t w = ((int32_t)imageDescriptionData[32] << 8) | (int32_t)imageDescriptionData[33];
    int32_t h = ((int32_t)imageDescriptionData[34] << 8) | (int32_t)imageDescriptionData[35];
    if (w <= 0) w = 1920;
    if (h <= 0) h = 1080;
    if (codec == 0) codec = 0x61766331u; /* 'avc1' */
    return CMVideoFormatDescriptionCreate(allocator, codec, w, h, NULL, formatDescriptionOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionData)

OSStatus CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef imageDescriptionBlockBuffer, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMVideoFormatDescriptionRef *formatDescriptionOut) {
    CM_LOG("bbuf=%p", (const void *)imageDescriptionBlockBuffer);
    if (!imageDescriptionBlockBuffer || !formatDescriptionOut) return kCMFormatDescriptionError_InvalidParameter;
    size_t sz = CMBlockBufferGetDataLength(imageDescriptionBlockBuffer);
    if (sz < 36) return kCMFormatDescriptionError_InvalidParameter;
    uint8_t hdr[86];
    size_t cp = sz < sizeof(hdr) ? sz : sizeof(hdr);
    memset(hdr, 0, sizeof(hdr));
    OSStatus st = CMBlockBufferCopyDataBytes(imageDescriptionBlockBuffer, 0, cp, hdr);
    if (st != noErr) return st;
    return CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionData(allocator, hdr, cp, stringEncoding, flavor, formatDescriptionOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionBlockBuffer)

OSStatus CMVideoFormatDescriptionCopyAsBigEndianImageDescriptionBlockBuffer(CFAllocatorRef allocator, CMVideoFormatDescriptionRef videoFormatDescription, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMBlockBufferRef *blockBufferOut) {
    (void)stringEncoding; (void)flavor;
    CM_LOG("desc=%p", (const void *)videoFormatDescription);
    if (!videoFormatDescription || !blockBufferOut || !cm_obj_is_kind(videoFormatDescription, CM_KIND_FORMAT_DESC)) {
        return kCMFormatDescriptionError_InvalidParameter;
    }
    uint8_t idesc[86];
    memset(idesc, 0, sizeof(idesc));
    idesc[3] = 86;
    uint32_t c = videoFormatDescription->mediaSubType;
    idesc[4] = (uint8_t)(c >> 24); idesc[5] = (uint8_t)(c >> 16); idesc[6] = (uint8_t)(c >> 8); idesc[7] = (uint8_t)c;
    uint16_t w = (uint16_t)videoFormatDescription->dims.width;
    uint16_t h = (uint16_t)videoFormatDescription->dims.height;
    idesc[32] = (uint8_t)(w >> 8); idesc[33] = (uint8_t)w;
    idesc[34] = (uint8_t)(h >> 8); idesc[35] = (uint8_t)h;
    idesc[38] = 0x00; idesc[39] = 0x48; /* 72 dpi */
    idesc[42] = 0x00; idesc[43] = 0x48;
    idesc[49] = 1; /* frame count */
    idesc[82] = 24; /* depth */
    idesc[84] = 0xFF; idesc[85] = 0xFF; /* clutID = -1 */
    return CMBlockBufferCreateWithMemoryBlock(allocator, idesc, sizeof(idesc), NULL, NULL, 0, sizeof(idesc), kCMBlockBufferAlwaysCopyDataFlag, blockBufferOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionCopyAsBigEndianImageDescriptionBlockBuffer)

CMVideoDimensions CMVideoFormatDescriptionGetDimensions(CMVideoFormatDescriptionRef videoDesc) {
    CM_LOG("desc=%p", (const void *)videoDesc);
    CMVideoDimensions d = { 0, 0 };
    if (videoDesc && cm_obj_is_kind(videoDesc, CM_KIND_FORMAT_DESC)) d = videoDesc->dims;
    return d;
}
CM_EXPORT_ALIAS(CMVideoDimensions, CMVideoFormatDescriptionGetDimensions)

CGRect CMVideoFormatDescriptionGetCleanAperture(CMVideoFormatDescriptionRef videoDesc, Boolean originIsAtTopLeft) {
    (void)originIsAtTopLeft;
    CM_LOG("desc=%p", (const void *)videoDesc);
    CMVideoDimensions d = CMVideoFormatDescriptionGetDimensions(videoDesc);
    CGRect r = { { 0.0, 0.0 }, { (CGFloat)d.width, (CGFloat)d.height } };
    return r;
}
CM_EXPORT_ALIAS(CGRect, CMVideoFormatDescriptionGetCleanAperture)

static OSStatus cm_get_param_set_common(CMFormatDescriptionRef videoDesc, size_t idx, const uint8_t **ptrOut, size_t *szOut, size_t *cntOut, int *nalOut) {
    if (!videoDesc || !cm_obj_is_kind(videoDesc, CM_KIND_FORMAT_DESC)) return kCMFormatDescriptionError_InvalidParameter;
    if (cntOut) *cntOut = videoDesc->paramSetCount;
    if (nalOut) *nalOut = videoDesc->nalHeaderLen;
    if (!ptrOut && !szOut) return noErr;
    if (idx >= videoDesc->paramSetCount) return kCMFormatDescriptionError_ValueNotAvailable;
    if (ptrOut) *ptrOut = videoDesc->paramSets[idx];
    if (szOut) *szOut = videoDesc->paramSetSizes[idx];
    return noErr;
}

OSStatus CMVideoFormatDescriptionGetH264ParameterSetAtIndex(CMFormatDescriptionRef videoDesc, size_t parameterSetIndex, const uint8_t **parameterSetPointerOut, size_t *parameterSetSizeOut, size_t *parameterSetCountOut, int *NALUnitHeaderLengthOut) {
    CM_LOG("desc=%p, idx=%zu", (const void *)videoDesc, parameterSetIndex);
    return cm_get_param_set_common(videoDesc, parameterSetIndex, parameterSetPointerOut, parameterSetSizeOut, parameterSetCountOut, NALUnitHeaderLengthOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionGetH264ParameterSetAtIndex)

OSStatus CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(CMFormatDescriptionRef videoDesc, size_t parameterSetIndex, const uint8_t **parameterSetPointerOut, size_t *parameterSetSizeOut, size_t *parameterSetCountOut, int *NALUnitHeaderLengthOut) {
    CM_LOG("desc=%p, idx=%zu", (const void *)videoDesc, parameterSetIndex);
    return cm_get_param_set_common(videoDesc, parameterSetIndex, parameterSetPointerOut, parameterSetSizeOut, parameterSetCountOut, NALUnitHeaderLengthOut);
}
CM_EXPORT_ALIAS(OSStatus, CMVideoFormatDescriptionGetHEVCParameterSetAtIndex)

OSStatus CMMetadataFormatDescriptionCreateWithMetadataSpecifications(CFAllocatorRef allocator, CMMetadataFormatType metadataType, CFArrayRef metadataSpecifications, CMMetadataFormatDescriptionRef *formatDescriptionOut) {
    (void)allocator;
    CM_LOG("metaType=0x%08x", metadataType);
    if (!formatDescriptionOut) return kCMFormatDescriptionError_InvalidParameter;
    struct opaqueCMFormatDescription *fd = (struct opaqueCMFormatDescription *)cm_obj_alloc(sizeof(*fd), CM_KIND_FORMAT_DESC, cm_fdesc_destroy);
    if (!fd) return kCMFormatDescriptionError_AllocationFailed;
    fd->mediaType = kCMMediaType_Metadata;
    fd->mediaSubType = metadataType ? metadataType : 0x6d656278u; /* 'mebx' */
    fd->extensions = cm_dict_create();
    if (metadataSpecifications) {
        cm_dict_set(fd->extensions, kCMFormatDescriptionExtensionKey_MetadataKeyTable, metadataSpecifications);
    }
    *formatDescriptionOut = fd;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMMetadataFormatDescriptionCreateWithMetadataSpecifications)

/* =========================================================================
 * 8. CMSampleBuffer
 * ========================================================================= */
struct opaqueCMSampleBuffer {
    CMObjHeader hdr;
    CMBlockBufferRef dataBuffer;
    CVImageBufferRef imageBuffer;
    CMFormatDescriptionRef formatDesc;
    Boolean dataReady;
    Boolean valid;
    CMSampleBufferMakeDataReadyCallback makeReadyCb;
    void *makeReadyRefcon;
    CMItemCount numSamples;
    CMItemCount numTimingEntries;
    CMSampleTimingInfo *timings;
    CMItemCount numSizeEntries;
    size_t *sizes;
    CMTime outputPTSOverride;
    bool hasOutputPTSOverride;
    CFMutableArrayRef sampleAttachments;
};

static void cm_sbuf_destroy(void *p) {
    struct opaqueCMSampleBuffer *sb = (struct opaqueCMSampleBuffer *)p;
    cm_obj_release(sb->dataBuffer);
    cm_obj_release(sb->formatDesc);
    cm_obj_release(sb->sampleAttachments);
    free(sb->timings);
    free(sb->sizes);
}

CFTypeID CMSampleBufferGetTypeID(void) {
    CM_LOG("");
    return 0x434D5342UL;
}
CM_EXPORT_ALIAS(CFTypeID, CMSampleBufferGetTypeID)

OSStatus CMSampleBufferCreate(CFAllocatorRef allocator, CMBlockBufferRef dataBuffer, Boolean dataReady, CMSampleBufferMakeDataReadyCallback makeDataReadyCallback, void *makeDataReadyRefcon, CMFormatDescriptionRef formatDescription, CMItemCount numSamples, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMItemCount numSampleSizeEntries, const size_t *sampleSizeArray, CMSampleBufferRef *sampleBufferOut) {
    (void)allocator;
    CM_LOG("data=%p, ready=%u, samples=%ld", (const void *)dataBuffer, dataReady, numSamples);
    if (!sampleBufferOut || numSamples < 0) return kCMSampleBufferError_RequiredParameterMissing;
    struct opaqueCMSampleBuffer *sb = (struct opaqueCMSampleBuffer *)cm_obj_alloc(sizeof(*sb), CM_KIND_SAMPLE_BUFFER, cm_sbuf_destroy);
    if (!sb) return kCMSampleBufferError_AllocationFailed;
    sb->dataBuffer = (CMBlockBufferRef)cm_obj_retain(dataBuffer);
    sb->formatDesc = (CMFormatDescriptionRef)cm_obj_retain(formatDescription);
    sb->dataReady = dataReady;
    sb->valid = 1;
    sb->makeReadyCb = makeDataReadyCallback;
    sb->makeReadyRefcon = makeDataReadyRefcon;
    sb->numSamples = numSamples;
    if (numSampleTimingEntries > 0 && sampleTimingArray) {
        sb->timings = (CMSampleTimingInfo *)calloc((size_t)numSampleTimingEntries, sizeof(CMSampleTimingInfo));
        if (sb->timings) {
            memcpy(sb->timings, sampleTimingArray, (size_t)numSampleTimingEntries * sizeof(CMSampleTimingInfo));
            sb->numTimingEntries = numSampleTimingEntries;
        }
    }
    if (numSampleSizeEntries > 0 && sampleSizeArray) {
        sb->sizes = (size_t *)calloc((size_t)numSampleSizeEntries, sizeof(size_t));
        if (sb->sizes) {
            memcpy(sb->sizes, sampleSizeArray, (size_t)numSampleSizeEntries * sizeof(size_t));
            sb->numSizeEntries = numSampleSizeEntries;
        }
    }
    *sampleBufferOut = sb;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferCreate)

OSStatus CMSampleBufferCreateReady(CFAllocatorRef allocator, CMBlockBufferRef dataBuffer, CMFormatDescriptionRef formatDescription, CMItemCount numSamples, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMItemCount numSampleSizeEntries, const size_t *sampleSizeArray, CMSampleBufferRef *sampleBufferOut) {
    CM_LOG("data=%p, samples=%ld", (const void *)dataBuffer, numSamples);
    return CMSampleBufferCreate(allocator, dataBuffer, 1, NULL, NULL, formatDescription, numSamples, numSampleTimingEntries, sampleTimingArray, numSampleSizeEntries, sampleSizeArray, sampleBufferOut);
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferCreateReady)

OSStatus CMSampleBufferCreateForImageBuffer(CFAllocatorRef allocator, CVImageBufferRef imageBuffer, Boolean dataReady, CMSampleBufferMakeDataReadyCallback makeDataReadyCallback, void *makeDataReadyRefcon, CMVideoFormatDescriptionRef formatDescription, const CMSampleTimingInfo *sampleTiming, CMSampleBufferRef *sampleBufferOut) {
    CM_LOG("img=%p, ready=%u", imageBuffer, dataReady);
    if (!imageBuffer || !formatDescription || !sampleTiming || !sampleBufferOut) {
        return kCMSampleBufferError_RequiredParameterMissing;
    }
    CMSampleBufferRef sb = NULL;
    OSStatus st = CMSampleBufferCreate(allocator, NULL, dataReady, makeDataReadyCallback, makeDataReadyRefcon, formatDescription, 1, 1, sampleTiming, 0, NULL, &sb);
    if (st != noErr) return st;
    sb->imageBuffer = imageBuffer;
    *sampleBufferOut = sb;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferCreateForImageBuffer)

OSStatus CMSampleBufferCreateCopyWithNewTiming(CFAllocatorRef allocator, CMSampleBufferRef originalSBuf, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMSampleBufferRef *sampleBufferOut) {
    CM_LOG("orig=%p, numTimings=%ld", (const void *)originalSBuf, numSampleTimingEntries);
    if (!originalSBuf || !sampleBufferOut || !cm_obj_is_kind(originalSBuf, CM_KIND_SAMPLE_BUFFER)) {
        return kCMSampleBufferError_RequiredParameterMissing;
    }
    CMSampleBufferRef cp = NULL;
    OSStatus st = CMSampleBufferCreate(allocator, originalSBuf->dataBuffer, originalSBuf->dataReady, originalSBuf->makeReadyCb, originalSBuf->makeReadyRefcon, originalSBuf->formatDesc, originalSBuf->numSamples, numSampleTimingEntries, sampleTimingArray, originalSBuf->numSizeEntries, originalSBuf->sizes, &cp);
    if (st != noErr) return st;
    cp->imageBuffer = originalSBuf->imageBuffer;
    CMPropagateAttachments(originalSBuf, cp);
    *sampleBufferOut = cp;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferCreateCopyWithNewTiming)

Boolean CMSampleBufferIsValid(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    return (sbuf && cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) && sbuf->valid) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMSampleBufferIsValid)

Boolean CMSampleBufferDataIsReady(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    return (sbuf && cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) && sbuf->dataReady) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, CMSampleBufferDataIsReady)

OSStatus CMSampleBufferSetDataReady(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    sbuf->dataReady = 1;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferSetDataReady)

CMBlockBufferRef CMSampleBufferGetDataBuffer(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return NULL;
    return sbuf->dataBuffer;
}
CM_EXPORT_ALIAS(CMBlockBufferRef, CMSampleBufferGetDataBuffer)

OSStatus CMSampleBufferSetDataBuffer(CMSampleBufferRef sbuf, CMBlockBufferRef dataBuffer) {
    CM_LOG("sbuf=%p, data=%p", (const void *)sbuf, (const void *)dataBuffer);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    CMBlockBufferRef nb = (CMBlockBufferRef)cm_obj_retain(dataBuffer);
    cm_obj_release(sbuf->dataBuffer);
    sbuf->dataBuffer = nb;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferSetDataBuffer)

CVImageBufferRef CMSampleBufferGetImageBuffer(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return NULL;
    return sbuf->imageBuffer;
}
CM_EXPORT_ALIAS(CVImageBufferRef, CMSampleBufferGetImageBuffer)

CMFormatDescriptionRef CMSampleBufferGetFormatDescription(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return NULL;
    return sbuf->formatDesc;
}
CM_EXPORT_ALIAS(CMFormatDescriptionRef, CMSampleBufferGetFormatDescription)

CMItemCount CMSampleBufferGetNumSamples(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return 0;
    return sbuf->numSamples;
}
CM_EXPORT_ALIAS(CMItemCount, CMSampleBufferGetNumSamples)

OSStatus CMSampleBufferGetSampleTimingInfo(CMSampleBufferRef sbuf, CMItemIndex sampleIndex, CMSampleTimingInfo *timingInfoOut) {
    CM_LOG("sbuf=%p, idx=%ld", (const void *)sbuf, sampleIndex);
    if (!sbuf || !timingInfoOut || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    if (sampleIndex < 0 || (sbuf->numSamples > 0 && sampleIndex >= sbuf->numSamples) || sbuf->numTimingEntries == 0) {
        return kCMSampleBufferError_SampleIndexOutOfRange;
    }
    if (sbuf->numTimingEntries == 1) {
        CMSampleTimingInfo ti = sbuf->timings[0];
        if (sampleIndex > 0 && cm_time_is_numeric(ti.duration)) {
            CMTime step = { ti.duration.value * sampleIndex, ti.duration.timescale, ti.duration.flags, 0 };
            if (cm_time_is_valid(ti.presentationTimeStamp)) ti.presentationTimeStamp = CMTimeAdd(ti.presentationTimeStamp, step);
            if (cm_time_is_valid(ti.decodeTimeStamp)) ti.decodeTimeStamp = CMTimeAdd(ti.decodeTimeStamp, step);
        }
        *timingInfoOut = ti;
        return noErr;
    }
    if (sampleIndex >= sbuf->numTimingEntries) return kCMSampleBufferError_SampleIndexOutOfRange;
    *timingInfoOut = sbuf->timings[sampleIndex];
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferGetSampleTimingInfo)

OSStatus CMSampleBufferGetSampleTimingInfoArray(CMSampleBufferRef sbuf, CMItemCount numSampleTimingEntries, CMSampleTimingInfo *timingArrayOut, CMItemCount *timingArrayEntriesNeededOut) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    if (timingArrayEntriesNeededOut) *timingArrayEntriesNeededOut = sbuf->numTimingEntries;
    if (timingArrayOut && numSampleTimingEntries > 0) {
        CMItemCount cp = numSampleTimingEntries < sbuf->numTimingEntries ? numSampleTimingEntries : sbuf->numTimingEntries;
        if (cp > 0) memcpy(timingArrayOut, sbuf->timings, (size_t)cp * sizeof(CMSampleTimingInfo));
    }
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferGetSampleTimingInfoArray)

CMTime CMSampleBufferGetPresentationTimeStamp(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) || sbuf->numTimingEntries == 0) return kCMTimeInvalid;
    return sbuf->timings[0].presentationTimeStamp;
}
CM_EXPORT_ALIAS(CMTime, CMSampleBufferGetPresentationTimeStamp)

CMTime CMSampleBufferGetOutputPresentationTimeStamp(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMTimeInvalid;
    if (sbuf->hasOutputPTSOverride) return sbuf->outputPTSOverride;
    return CMSampleBufferGetPresentationTimeStamp(sbuf);
}
CM_EXPORT_ALIAS(CMTime, CMSampleBufferGetOutputPresentationTimeStamp)

OSStatus CMSampleBufferSetOutputPresentationTimeStamp(CMSampleBufferRef sbuf, CMTime outputPresentationTimeStamp) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    sbuf->outputPTSOverride = outputPresentationTimeStamp;
    sbuf->hasOutputPTSOverride = true;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferSetOutputPresentationTimeStamp)

CMTime CMSampleBufferGetDecodeTimeStamp(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) || sbuf->numTimingEntries == 0) return kCMTimeInvalid;
    return sbuf->timings[0].decodeTimeStamp;
}
CM_EXPORT_ALIAS(CMTime, CMSampleBufferGetDecodeTimeStamp)

CMTime CMSampleBufferGetOutputDuration(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) || sbuf->numTimingEntries == 0) return kCMTimeInvalid;
    if (sbuf->numTimingEntries == 1 && cm_time_is_numeric(sbuf->timings[0].duration)) {
        CMTime d = sbuf->timings[0].duration;
        d.value *= (sbuf->numSamples > 0 ? sbuf->numSamples : 1);
        return d;
    }
    CMTime total = kCMTimeZero;
    for (CMItemCount i = 0; i < sbuf->numTimingEntries; i++) {
        total = CMTimeAdd(total, sbuf->timings[i].duration);
    }
    return total;
}
CM_EXPORT_ALIAS(CMTime, CMSampleBufferGetOutputDuration)

size_t CMSampleBufferGetSampleSize(CMSampleBufferRef sbuf, CMItemIndex sampleIndex) {
    CM_LOG("sbuf=%p, idx=%ld", (const void *)sbuf, sampleIndex);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER) || sampleIndex < 0) return 0;
    if (sbuf->numSizeEntries == 0) {
        return (sampleIndex == 0 && sbuf->dataBuffer) ? CMBlockBufferGetDataLength(sbuf->dataBuffer) : 0;
    }
    if (sbuf->numSizeEntries == 1) {
        return (sampleIndex < sbuf->numSamples || sbuf->numSamples == 0) ? sbuf->sizes[0] : 0;
    }
    return (sampleIndex < sbuf->numSizeEntries) ? sbuf->sizes[sampleIndex] : 0;
}
CM_EXPORT_ALIAS(size_t, CMSampleBufferGetSampleSize)

OSStatus CMSampleBufferGetSampleSizeArray(CMSampleBufferRef sbuf, CMItemCount sizeArrayEntries, size_t *sizeArrayOut, CMItemCount *sizeArrayEntriesNeededOut) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    if (sizeArrayEntriesNeededOut) *sizeArrayEntriesNeededOut = sbuf->numSizeEntries;
    if (sizeArrayOut && sizeArrayEntries > 0) {
        CMItemCount cp = sizeArrayEntries < sbuf->numSizeEntries ? sizeArrayEntries : sbuf->numSizeEntries;
        if (cp > 0) memcpy(sizeArrayOut, sbuf->sizes, (size_t)cp * sizeof(size_t));
    }
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferGetSampleSizeArray)

size_t CMSampleBufferGetTotalSampleSize(CMSampleBufferRef sbuf) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return 0;
    if (sbuf->numSizeEntries == 0) {
        return sbuf->dataBuffer ? CMBlockBufferGetDataLength(sbuf->dataBuffer) : 0;
    }
    if (sbuf->numSizeEntries == 1) {
        return sbuf->sizes[0] * (size_t)(sbuf->numSamples > 0 ? sbuf->numSamples : 1);
    }
    size_t sum = 0;
    for (CMItemCount i = 0; i < sbuf->numSizeEntries; i++) sum += sbuf->sizes[i];
    return sum;
}
CM_EXPORT_ALIAS(size_t, CMSampleBufferGetTotalSampleSize)

CFArrayRef CMSampleBufferGetSampleAttachmentsArray(CMSampleBufferRef sbuf, Boolean createIfNecessary) {
    CM_LOG("sbuf=%p, create=%u", (const void *)sbuf, createIfNecessary);
    if (!sbuf || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return NULL;
    if (!sbuf->sampleAttachments && createIfNecessary) {
        sbuf->sampleAttachments = cm_array_create();
        CMItemCount cnt = sbuf->numSamples > 0 ? sbuf->numSamples : 1;
        for (CMItemCount i = 0; i < cnt; i++) {
            CFMutableDictionaryRef d = cm_dict_create();
            cm_array_append(sbuf->sampleAttachments, d);
            cm_obj_release(d);
        }
    }
    return sbuf->sampleAttachments;
}
CM_EXPORT_ALIAS(CFArrayRef, CMSampleBufferGetSampleAttachmentsArray)

OSStatus CMSampleBufferCallForEachSample(CMSampleBufferRef sbuf, CMSampleBufferForEachCallback callback, void *refcon) {
    CM_LOG("sbuf=%p", (const void *)sbuf);
    if (!sbuf || !callback || !cm_obj_is_kind(sbuf, CM_KIND_SAMPLE_BUFFER)) return kCMSampleBufferError_RequiredParameterMissing;
    for (CMItemCount i = 0; i < sbuf->numSamples; i++) {
        OSStatus st = callback(sbuf, i, refcon);
        if (st != noErr) return st;
    }
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSampleBufferCallForEachSample)

/* =========================================================================
 * 9. CMSimpleQueue
 * ========================================================================= */
struct opaqueCMSimpleQueue {
    CMObjHeader hdr;
    pthread_mutex_t lock;
    const void **ring;
    int32_t cap;
    int32_t head;
    int32_t count;
};

static void cm_squeue_destroy(void *p) {
    struct opaqueCMSimpleQueue *q = (struct opaqueCMSimpleQueue *)p;
    free(q->ring);
    pthread_mutex_destroy(&q->lock);
}

OSStatus CMSimpleQueueCreate(CFAllocatorRef allocator, int32_t capacity, CMSimpleQueueRef *queueOut) {
    (void)allocator;
    CM_LOG("cap=%d", capacity);
    if (!queueOut) return kCMSimpleQueueError_RequiredParameterMissing;
    if (capacity <= 0) return kCMSimpleQueueError_ParameterOutOfRange;
    struct opaqueCMSimpleQueue *q = (struct opaqueCMSimpleQueue *)cm_obj_alloc(sizeof(*q), CM_KIND_SIMPLE_QUEUE, cm_squeue_destroy);
    if (!q) return kCMSimpleQueueError_AllocationFailed;
    q->ring = (const void **)calloc((size_t)capacity, sizeof(void *));
    if (!q->ring) { cm_obj_release(q); return kCMSimpleQueueError_AllocationFailed; }
    pthread_mutex_init(&q->lock, NULL);
    q->cap = capacity;
    *queueOut = q;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSimpleQueueCreate)

OSStatus CMSimpleQueueEnqueue(CMSimpleQueueRef queue, const void *element) {
    CM_LOG("q=%p, elem=%p", (const void *)queue, element);
    if (!queue || !element || !cm_obj_is_kind(queue, CM_KIND_SIMPLE_QUEUE)) return kCMSimpleQueueError_RequiredParameterMissing;
    OSStatus st = noErr;
    pthread_mutex_lock(&queue->lock);
    if (queue->count >= queue->cap) {
        st = kCMSimpleQueueError_QueueIsFull;
    } else {
        int32_t tail = (queue->head + queue->count) % queue->cap;
        queue->ring[tail] = element;
        queue->count++;
    }
    pthread_mutex_unlock(&queue->lock);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMSimpleQueueEnqueue)

const void *CMSimpleQueueDequeue(CMSimpleQueueRef queue) {
    CM_LOG("q=%p", (const void *)queue);
    if (!queue || !cm_obj_is_kind(queue, CM_KIND_SIMPLE_QUEUE)) return NULL;
    const void *elem = NULL;
    pthread_mutex_lock(&queue->lock);
    if (queue->count > 0) {
        elem = queue->ring[queue->head];
        queue->head = (queue->head + 1) % queue->cap;
        queue->count--;
    }
    pthread_mutex_unlock(&queue->lock);
    return elem;
}
CM_EXPORT_ALIAS(const void *, CMSimpleQueueDequeue)

/* =========================================================================
 * 10. CMClock, CMAudioClock, CMTimebase & CMSync
 * ========================================================================= */
struct OpaqueCMClock {
    CMObjHeader hdr;
    int32_t timescale;
    CMTime (*custom_get_time)(void *storage);
    void *derived_storage;
};

struct OpaqueCMTimebase {
    CMObjHeader hdr;
    pthread_mutex_t lock;
    CMClockOrTimebaseRef source;
    bool read_only;
    Float64 rate;
    CMTime anchorTime;
    CMTime anchorSourceTime;
};

static pthread_once_t g_host_clock_once = PTHREAD_ONCE_INIT;
static CMClockRef g_host_clock = NULL;

static void cm_init_host_clock(void) {
    struct OpaqueCMClock *c = (struct OpaqueCMClock *)cm_obj_alloc(sizeof(*c), CM_KIND_CLOCK, NULL);
    if (c) {
        c->hdr.immortal = true;
        c->timescale = 1000000000;
        g_host_clock = c;
    }
}

CFTypeID CMClockGetTypeID(void) {
    CM_LOG("");
    return 0x434D434CUL;
}
CM_EXPORT_ALIAS(CFTypeID, CMClockGetTypeID)

CMClockRef CMClockGetHostTimeClock(void) {
    CM_LOG("");
    pthread_once(&g_host_clock_once, cm_init_host_clock);
    return g_host_clock;
}
CM_EXPORT_ALIAS(CMClockRef, CMClockGetHostTimeClock)

OSStatus CMAudioClockCreate(CFAllocatorRef allocator, CMClockRef *clockOut) {
    (void)allocator;
    CM_LOG("");
    if (!clockOut) return kCMTimebaseError_MissingRequiredParameter;
    struct OpaqueCMClock *c = (struct OpaqueCMClock *)cm_obj_alloc(sizeof(*c), CM_KIND_CLOCK, NULL);
    if (!c) return -12747;
    c->timescale = 48000;
    *clockOut = c;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMAudioClockCreate)

CMTime CMClockGetTime(CMClockRef clock) {
    CM_LOG("clock=%p", (const void *)clock);
    if (!clock || !cm_obj_is_kind(clock, CM_KIND_CLOCK)) return kCMTimeInvalid;
    if (clock->custom_get_time) return clock->custom_get_time(clock->derived_storage);
    uint64_t ns = cm_monotonic_ns();
    if (clock->timescale == 1000000000 || clock->timescale <= 0) {
        CMTime t = { (int64_t)ns, 1000000000, kCMTimeFlags_Valid, 0 };
        return t;
    }
    __int128 ticks = ((__int128)ns * clock->timescale) / 1000000000ULL;
    CMTime t = { (int64_t)ticks, clock->timescale, kCMTimeFlags_Valid, 0 };
    return t;
}
CM_EXPORT_ALIAS(CMTime, CMClockGetTime)

uint64_t CMClockConvertHostTimeToSystemUnits(CMTime hostTime) {
    CM_LOG("val=%" PRId64 "/%d", hostTime.value, hostTime.timescale);
    if (!cm_time_is_numeric(hostTime)) return 0;
    if (hostTime.timescale == 1000000000) return (uint64_t)hostTime.value;
    CMTime ns = CMTimeConvertScale(hostTime, 1000000000, kCMTimeRoundingMethod_Default);
    return ns.value > 0 ? (uint64_t)ns.value : 0;
}
CM_EXPORT_ALIAS(uint64_t, CMClockConvertHostTimeToSystemUnits)

CMTime CMClockMakeHostTimeFromSystemUnits(uint64_t hostTime) {
    CM_LOG("units=%" PRIu64, hostTime);
    CMTime t = { (int64_t)hostTime, 1000000000, kCMTimeFlags_Valid, 0 };
    return t;
}
CM_EXPORT_ALIAS(CMTime, CMClockMakeHostTimeFromSystemUnits)

static void cm_timebase_destroy(void *p) {
    struct OpaqueCMTimebase *tb = (struct OpaqueCMTimebase *)p;
    cm_obj_release(tb->source);
    pthread_mutex_destroy(&tb->lock);
}

CFTypeID CMTimebaseGetTypeID(void) {
    CM_LOG("");
    return 0x434D5442UL;
}
CM_EXPORT_ALIAS(CFTypeID, CMTimebaseGetTypeID)

static OSStatus cm_timebase_create_internal(CMClockOrTimebaseRef src, bool ro, CMTimebaseRef *out) {
    if (!src || !out) return kCMTimebaseError_MissingRequiredParameter;
    struct OpaqueCMTimebase *tb = (struct OpaqueCMTimebase *)cm_obj_alloc(sizeof(*tb), CM_KIND_TIMEBASE, cm_timebase_destroy);
    if (!tb) return -12747;
    pthread_mutex_init(&tb->lock, NULL);
    tb->source = cm_obj_retain(src);
    tb->read_only = ro;
    tb->rate = 0.0;
    tb->anchorTime = CMTimeMake(0, 1000000000);
    tb->anchorSourceTime = CMSyncGetTime(src);
    *out = tb;
    return noErr;
}

OSStatus CMTimebaseCreateWithSourceClock(CFAllocatorRef allocator, CMClockRef sourceClock, CMTimebaseRef *timebaseOut) {
    (void)allocator;
    CM_LOG("srcClock=%p", (const void *)sourceClock);
    return cm_timebase_create_internal(sourceClock, false, timebaseOut);
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseCreateWithSourceClock)

OSStatus CMTimebaseCreateWithSourceTimebase(CFAllocatorRef allocator, CMTimebaseRef sourceTimebase, CMTimebaseRef *timebaseOut) {
    (void)allocator;
    CM_LOG("srcTB=%p", (const void *)sourceTimebase);
    return cm_timebase_create_internal(sourceTimebase, false, timebaseOut);
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseCreateWithSourceTimebase)

OSStatus CMTimebaseCreateReadOnlyTimebase(CFAllocatorRef allocator, CMTimebaseRef sourceTimebase, CMTimebaseRef *timebaseOut) {
    (void)allocator;
    CM_LOG("srcTB=%p", (const void *)sourceTimebase);
    if (!sourceTimebase || !cm_obj_is_kind(sourceTimebase, CM_KIND_TIMEBASE) || !timebaseOut) {
        return kCMTimebaseError_MissingRequiredParameter;
    }
    struct OpaqueCMTimebase *tb = (struct OpaqueCMTimebase *)cm_obj_alloc(sizeof(*tb), CM_KIND_TIMEBASE, cm_timebase_destroy);
    if (!tb) return -12747;
    pthread_mutex_init(&tb->lock, NULL);
    tb->source = cm_obj_retain(sourceTimebase);
    tb->read_only = true;
    tb->rate = 1.0;
    tb->anchorTime = CMTimebaseGetTime(sourceTimebase);
    tb->anchorSourceTime = tb->anchorTime;
    *timebaseOut = tb;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseCreateReadOnlyTimebase)

CMClockOrTimebaseRef CMTimebaseCopySource(CMTimebaseRef timebase) {
    CM_LOG("tb=%p", (const void *)timebase);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return NULL;
    pthread_mutex_lock(&timebase->lock);
    CMClockOrTimebaseRef src = cm_obj_retain(timebase->source);
    pthread_mutex_unlock(&timebase->lock);
    return src;
}
CM_EXPORT_ALIAS(CMClockOrTimebaseRef, CMTimebaseCopySource)

OSStatus CMTimebaseSetSourceClock(CMTimebaseRef timebase, CMClockRef newSourceClock) {
    CM_LOG("tb=%p, clock=%p", (const void *)timebase, (const void *)newSourceClock);
    if (!timebase || !newSourceClock || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimebaseError_MissingRequiredParameter;
    if (timebase->read_only) return kCMTimebaseError_ReadOnly;
    CMTime cur = CMTimebaseGetTime(timebase);
    pthread_mutex_lock(&timebase->lock);
    cm_obj_release(timebase->source);
    timebase->source = cm_obj_retain(newSourceClock);
    timebase->anchorTime = cur;
    timebase->anchorSourceTime = CMClockGetTime(newSourceClock);
    pthread_mutex_unlock(&timebase->lock);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetSourceClock)

OSStatus CMTimebaseSetSourceTimebase(CMTimebaseRef timebase, CMTimebaseRef newSourceTimebase) {
    CM_LOG("tb=%p, srcTB=%p", (const void *)timebase, (const void *)newSourceTimebase);
    if (!timebase || !newSourceTimebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimebaseError_MissingRequiredParameter;
    if (timebase->read_only) return kCMTimebaseError_ReadOnly;
    CMTime cur = CMTimebaseGetTime(timebase);
    pthread_mutex_lock(&timebase->lock);
    cm_obj_release(timebase->source);
    timebase->source = cm_obj_retain(newSourceTimebase);
    timebase->anchorTime = cur;
    timebase->anchorSourceTime = CMTimebaseGetTime(newSourceTimebase);
    pthread_mutex_unlock(&timebase->lock);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetSourceTimebase)

CMTime CMTimebaseGetTime(CMTimebaseRef timebase) {
    CM_LOG("tb=%p", (const void *)timebase);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimeInvalid;
    pthread_mutex_lock(&timebase->lock);
    CMClockOrTimebaseRef src = timebase->source;
    Float64 rate = timebase->rate;
    CMTime anchor = timebase->anchorTime;
    CMTime anchorSrc = timebase->anchorSourceTime;
    pthread_mutex_unlock(&timebase->lock);
    if (rate == 0.0 || !src) return anchor;
    CMTime srcNow = CMSyncGetTime(src);
    CMTime delta = CMTimeSubtract(srcNow, anchorSrc);
    CMTime scaled = CMTimeMultiplyByFloat64(delta, rate);
    return CMTimeAdd(anchor, scaled);
}
CM_EXPORT_ALIAS(CMTime, CMTimebaseGetTime)

OSStatus CMTimebaseSetTime(CMTimebaseRef timebase, CMTime time) {
    CM_LOG("tb=%p, val=%" PRId64 "/%d", (const void *)timebase, time.value, time.timescale);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimebaseError_MissingRequiredParameter;
    if (timebase->read_only) return kCMTimebaseError_ReadOnly;
    if (!cm_time_is_numeric(time)) return kCMTimebaseError_InvalidParameter;
    pthread_mutex_lock(&timebase->lock);
    timebase->anchorTime = time;
    timebase->anchorSourceTime = timebase->source ? CMSyncGetTime(timebase->source) : kCMTimeZero;
    pthread_mutex_unlock(&timebase->lock);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetTime)

Float64 CMTimebaseGetRate(CMTimebaseRef timebase) {
    CM_LOG("tb=%p", (const void *)timebase);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return 0.0;
    pthread_mutex_lock(&timebase->lock);
    Float64 r = timebase->rate;
    pthread_mutex_unlock(&timebase->lock);
    return r;
}
CM_EXPORT_ALIAS(Float64, CMTimebaseGetRate)

OSStatus CMTimebaseSetRate(CMTimebaseRef timebase, Float64 rate) {
    CM_LOG("tb=%p, rate=%f", (const void *)timebase, rate);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimebaseError_MissingRequiredParameter;
    if (timebase->read_only) return kCMTimebaseError_ReadOnly;
    if (isnan(rate) || isinf(rate)) return kCMTimebaseError_InvalidParameter;
    CMTime cur = CMTimebaseGetTime(timebase);
    pthread_mutex_lock(&timebase->lock);
    timebase->anchorTime = cur;
    timebase->anchorSourceTime = timebase->source ? CMSyncGetTime(timebase->source) : kCMTimeZero;
    timebase->rate = rate;
    pthread_mutex_unlock(&timebase->lock);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetRate)

OSStatus CMTimebaseSetRateAndAnchorTime(CMTimebaseRef timebase, Float64 rate, CMTime timebaseTime, CMTime immediateSourceTime) {
    CM_LOG("tb=%p, rate=%f", (const void *)timebase, rate);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return kCMTimebaseError_MissingRequiredParameter;
    if (timebase->read_only) return kCMTimebaseError_ReadOnly;
    if (!cm_time_is_numeric(timebaseTime) || !cm_time_is_numeric(immediateSourceTime)) return kCMTimebaseError_InvalidParameter;
    pthread_mutex_lock(&timebase->lock);
    timebase->rate = rate;
    timebase->anchorTime = timebaseTime;
    timebase->anchorSourceTime = immediateSourceTime;
    pthread_mutex_unlock(&timebase->lock);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetRateAndAnchorTime)

Float64 CMTimebaseGetEffectiveRate(CMTimebaseRef timebase) {
    CM_LOG("tb=%p", (const void *)timebase);
    if (!timebase || !cm_obj_is_kind(timebase, CM_KIND_TIMEBASE)) return 0.0;
    pthread_mutex_lock(&timebase->lock);
    Float64 r = timebase->rate;
    CMClockOrTimebaseRef src = timebase->source;
    pthread_mutex_unlock(&timebase->lock);
    if (src && cm_obj_is_kind(src, CM_KIND_TIMEBASE)) {
        return r * CMTimebaseGetEffectiveRate((CMTimebaseRef)src);
    }
    return r;
}
CM_EXPORT_ALIAS(Float64, CMTimebaseGetEffectiveRate)

OSStatus CMTimebaseAddTimerDispatchSource(CMTimebaseRef timebase, dispatch_source_t timerSource) {
    CM_LOG("tb=%p, timer=%p", (const void *)timebase, timerSource);
    if (!timebase || !timerSource) return kCMTimebaseError_MissingRequiredParameter;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseAddTimerDispatchSource)

OSStatus CMTimebaseRemoveTimerDispatchSource(CMTimebaseRef timebase, dispatch_source_t timerSource) {
    CM_LOG("tb=%p, timer=%p", (const void *)timebase, timerSource);
    if (!timebase || !timerSource) return kCMTimebaseError_MissingRequiredParameter;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseRemoveTimerDispatchSource)

OSStatus CMTimebaseSetTimerDispatchSourceNextFireTime(CMTimebaseRef timebase, dispatch_source_t timerSource, CMTime fireTime, uint32_t flags) {
    (void)fireTime; (void)flags;
    CM_LOG("tb=%p, timer=%p", (const void *)timebase, timerSource);
    if (!timebase || !timerSource) return kCMTimebaseError_MissingRequiredParameter;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTimebaseSetTimerDispatchSourceNextFireTime)

CMTime CMSyncGetTime(CMClockOrTimebaseRef clockOrTimebase) {
    CM_LOG("ref=%p", clockOrTimebase);
    uint32_t k = cm_obj_get_kind(clockOrTimebase);
    if (k == CM_KIND_CLOCK) return CMClockGetTime((CMClockRef)clockOrTimebase);
    if (k == CM_KIND_TIMEBASE) return CMTimebaseGetTime((CMTimebaseRef)clockOrTimebase);
    return kCMTimeInvalid;
}
CM_EXPORT_ALIAS(CMTime, CMSyncGetTime)

static Float64 cm_rate_vs_host(CMClockOrTimebaseRef x) {
    uint32_t k = cm_obj_get_kind(x);
    if (k == CM_KIND_CLOCK) return 1.0;
    if (k == CM_KIND_TIMEBASE) return CMTimebaseGetEffectiveRate((CMTimebaseRef)x);
    return 0.0;
}

Float64 CMSyncGetRelativeRate(CMClockOrTimebaseRef ofClockOrTimebase, CMClockOrTimebaseRef relativeToClockOrTimebase) {
    CM_LOG("of=%p, rel=%p", ofClockOrTimebase, relativeToClockOrTimebase);
    if (!ofClockOrTimebase || !relativeToClockOrTimebase) return NAN;
    Float64 r_num = cm_rate_vs_host(ofClockOrTimebase);
    Float64 r_den = cm_rate_vs_host(relativeToClockOrTimebase);
    if (r_den == 0.0) return NAN;
    return r_num / r_den;
}
CM_EXPORT_ALIAS(Float64, CMSyncGetRelativeRate)

OSStatus CMSyncGetRelativeRateAndAnchorTime(CMClockOrTimebaseRef ofClockOrTimebase, CMClockOrTimebaseRef relativeToClockOrTimebase, Float64 *outRelativeRate, CMTime *outOfClockOrTimebaseAnchorTime, CMTime *outRelativeToClockOrTimebaseAnchorTime) {
    CM_LOG("of=%p, rel=%p", ofClockOrTimebase, relativeToClockOrTimebase);
    if (!ofClockOrTimebase || !relativeToClockOrTimebase) return kCMTimebaseError_MissingRequiredParameter;
    Float64 rr = CMSyncGetRelativeRate(ofClockOrTimebase, relativeToClockOrTimebase);
    if (outRelativeRate) *outRelativeRate = isnan(rr) ? 0.0 : rr;
    if (outOfClockOrTimebaseAnchorTime) *outOfClockOrTimebaseAnchorTime = CMSyncGetTime(ofClockOrTimebase);
    if (outRelativeToClockOrTimebaseAnchorTime) *outRelativeToClockOrTimebaseAnchorTime = CMSyncGetTime(relativeToClockOrTimebase);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMSyncGetRelativeRateAndAnchorTime)

CMTime CMSyncConvertTime(CMTime time, CMClockOrTimebaseRef fromClockOrTimebase, CMClockOrTimebaseRef toClockOrTimebase) {
    CM_LOG("from=%p -> to=%p", fromClockOrTimebase, toClockOrTimebase);
    if (!cm_time_is_valid(time) || !fromClockOrTimebase || !toClockOrTimebase) return kCMTimeInvalid;
    if (fromClockOrTimebase == toClockOrTimebase) return time;
    CMTime a_from = CMSyncGetTime(fromClockOrTimebase);
    CMTime a_to = CMSyncGetTime(toClockOrTimebase);
    Float64 rr = CMSyncGetRelativeRate(toClockOrTimebase, fromClockOrTimebase);
    if (isnan(rr)) {
        Float64 inv = CMSyncGetRelativeRate(fromClockOrTimebase, toClockOrTimebase);
        if (isnan(inv) || inv == 0.0) return a_to;
        rr = 1.0 / inv;
    }
    CMTime delta = CMTimeSubtract(time, a_from);
    return CMTimeAdd(a_to, CMTimeMultiplyByFloat64(delta, rr));
}
CM_EXPORT_ALIAS(CMTime, CMSyncConvertTime)

Boolean CMSyncMightDrift(CMClockOrTimebaseRef clockOrTimebase1, CMClockOrTimebaseRef clockOrTimebase2) {
    CM_LOG("c1=%p, c2=%p", clockOrTimebase1, clockOrTimebase2);
    if (clockOrTimebase1 == clockOrTimebase2) return 0;
    return 0; /* All clocks share monotonic host clock in WSL2 */
}
CM_EXPORT_ALIAS(Boolean, CMSyncMightDrift)

/* Helper for FigDerivedClockCreateWithGetTimeCallback in cm_fig_private.c */
CMClockRef cm_create_derived_clock(CMTime (*cb)(void *), size_t storage_size) {
    struct OpaqueCMClock *c = (struct OpaqueCMClock *)cm_obj_alloc(sizeof(*c) + storage_size, CM_KIND_CLOCK, NULL);
    if (!c) return NULL;
    c->timescale = 1000000000;
    c->custom_get_time = cb;
    c->derived_storage = (uint8_t *)c + sizeof(*c);
    return c;
}

void *cm_get_derived_clock_storage(CMClockRef clock) {
    if (!clock || !cm_obj_is_kind(clock, CM_KIND_CLOCK)) return NULL;
    return clock->derived_storage;
}

/* =========================================================================
 * 11. CMTag, CMTagCollection & CMTaggedBufferGroup
 * ========================================================================= */
struct OpaqueCMTagCollection {
    CMObjHeader hdr;
    CMItemCount count;
    CMTag *tags;
};

struct OpaqueCMTaggedBufferGroup {
    CMObjHeader hdr;
    CFMutableArrayRef tagCollections;
    CFMutableArrayRef buffers;
};

static void cm_tagcoll_destroy(void *p) {
    free(((struct OpaqueCMTagCollection *)p)->tags);
}

static void cm_taggrp_destroy(void *p) {
    struct OpaqueCMTaggedBufferGroup *g = (struct OpaqueCMTaggedBufferGroup *)p;
    cm_obj_release(g->tagCollections);
    cm_obj_release(g->buffers);
}

CMTag CMTagMakeWithSInt64Value(CMTagCategory category, int64_t value) {
    CM_LOG("cat=0x%08x, val=%" PRId64, category, value);
    CMTag t = { category, kCMTagDataType_SInt64, (uint64_t)value };
    return t;
}
CM_EXPORT_ALIAS(CMTag, CMTagMakeWithSInt64Value)

int64_t CMTagGetSInt64Value(CMTag tag) {
    CM_LOG("cat=0x%08x", tag.category);
    return (int64_t)tag.value;
}
CM_EXPORT_ALIAS(int64_t, CMTagGetSInt64Value)

OSStatus CMTagCollectionCreate(CFAllocatorRef allocator, const CMTag *tags, CMItemCount tagCount, CMTagCollectionRef *newCollectionOut) {
    (void)allocator;
    CM_LOG("tagCount=%ld", tagCount);
    if (!newCollectionOut || tagCount < 0 || (tagCount > 0 && !tags)) return kCMTagError_ParamErr;
    struct OpaqueCMTagCollection *tc = (struct OpaqueCMTagCollection *)cm_obj_alloc(sizeof(*tc), CM_KIND_TAG_COLLECTION, cm_tagcoll_destroy);
    if (!tc) return kCMTagError_AllocationFailed;
    if (tagCount > 0) {
        tc->tags = (CMTag *)calloc((size_t)tagCount, sizeof(CMTag));
        if (!tc->tags) { cm_obj_release(tc); return kCMTagError_AllocationFailed; }
        memcpy(tc->tags, tags, (size_t)tagCount * sizeof(CMTag));
        tc->count = tagCount;
    }
    *newCollectionOut = tc;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTagCollectionCreate)

OSStatus CMTagCollectionGetTagsWithCategory(CMTagCollectionRef tagCollection, CMTagCategory category, CMTag *tagBuffer, CMItemCount tagBufferCount, CMItemCount *numberOfTagsCopied) {
    CM_LOG("tc=%p, cat=0x%08x", (const void *)tagCollection, category);
    if (!tagCollection || !cm_obj_is_kind(tagCollection, CM_KIND_TAG_COLLECTION)) return kCMTagError_ParamErr;
    CMItemCount copied = 0;
    for (CMItemCount i = 0; i < tagCollection->count; i++) {
        if (tagCollection->tags[i].category == category) {
            if (tagBuffer && copied < tagBufferCount) {
                tagBuffer[copied] = tagCollection->tags[i];
            }
            copied++;
        }
    }
    if (numberOfTagsCopied) {
        *numberOfTagsCopied = (tagBuffer && copied > tagBufferCount) ? tagBufferCount : copied;
    }
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTagCollectionGetTagsWithCategory)

CMItemCount cm_tagcoll_get_count(CMTagCollectionRef tc) {
    return (tc && cm_obj_is_kind(tc, CM_KIND_TAG_COLLECTION)) ? tc->count : 0;
}

const CMTag *cm_tagcoll_get_ptr(CMTagCollectionRef tc) {
    return (tc && cm_obj_is_kind(tc, CM_KIND_TAG_COLLECTION)) ? tc->tags : NULL;
}

OSStatus CMTaggedBufferGroupCreate(CFAllocatorRef allocator, CFArrayRef tagCollections, CFArrayRef buffers, CMTaggedBufferGroupRef *groupOut) {
    (void)allocator;
    CM_LOG("tcs=%p, bufs=%p", (const void *)tagCollections, (const void *)buffers);
    if (!tagCollections || !buffers || !groupOut) return kCMTagError_ParamErr;
    struct OpaqueCMTaggedBufferGroup *g = (struct OpaqueCMTaggedBufferGroup *)cm_obj_alloc(sizeof(*g), CM_KIND_TAGGED_GROUP, cm_taggrp_destroy);
    if (!g) return kCMTagError_AllocationFailed;
    g->tagCollections = cm_array_copy(tagCollections);
    g->buffers = cm_array_copy(buffers);
    *groupOut = g;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMTaggedBufferGroupCreate)

CMItemCount CMTaggedBufferGroupGetCount(CMTaggedBufferGroupRef group) {
    CM_LOG("grp=%p", (const void *)group);
    if (!group || !cm_obj_is_kind(group, CM_KIND_TAGGED_GROUP)) return 0;
    return (CMItemCount)cm_array_count(group->buffers);
}
CM_EXPORT_ALIAS(CMItemCount, CMTaggedBufferGroupGetCount)

CMTagCollectionRef CMTaggedBufferGroupGetTagCollectionAtIndex(CMTaggedBufferGroupRef group, CFIndex index) {
    CM_LOG("grp=%p, idx=%ld", (const void *)group, index);
    if (!group || index < 0 || !cm_obj_is_kind(group, CM_KIND_TAGGED_GROUP)) return NULL;
    return (CMTagCollectionRef)cm_array_get(group->tagCollections, (size_t)index);
}
CM_EXPORT_ALIAS(CMTagCollectionRef, CMTaggedBufferGroupGetTagCollectionAtIndex)

CVPixelBufferRef CMTaggedBufferGroupGetCVPixelBufferAtIndex(CMTaggedBufferGroupRef group, CFIndex index) {
    CM_LOG("grp=%p, idx=%ld", (const void *)group, index);
    if (!group || index < 0 || !cm_obj_is_kind(group, CM_KIND_TAGGED_GROUP)) return NULL;
    const void *item = cm_array_get(group->buffers, (size_t)index);
    if (cm_obj_is_kind(item, CM_KIND_SAMPLE_BUFFER)) {
        return CMSampleBufferGetImageBuffer((CMSampleBufferRef)item);
    }
    return (CVPixelBufferRef)item;
}
CM_EXPORT_ALIAS(CVPixelBufferRef, CMTaggedBufferGroupGetCVPixelBufferAtIndex)

CMSampleBufferRef CMTaggedBufferGroupGetCMSampleBufferAtIndex(CMTaggedBufferGroupRef group, CFIndex index) {
    CM_LOG("grp=%p, idx=%ld", (const void *)group, index);
    if (!group || index < 0 || !cm_obj_is_kind(group, CM_KIND_TAGGED_GROUP)) return NULL;
    const void *item = cm_array_get(group->buffers, (size_t)index);
    return cm_obj_is_kind(item, CM_KIND_SAMPLE_BUFFER) ? (CMSampleBufferRef)item : NULL;
}
CM_EXPORT_ALIAS(CMSampleBufferRef, CMTaggedBufferGroupGetCMSampleBufferAtIndex)
