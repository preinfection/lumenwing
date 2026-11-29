#include "cg_internal.h"
#include <dlfcn.h>

/* ============================================================================
 * 1. Logging & Telemetry
 * ============================================================================ */

static _Atomic uint64_t g_stub_call_count = 0;
static _Atomic int g_log_state = -1; /* -1 = uninit, 0 = off, 1 = on */

bool CGStubIsLoggingEnabled(void) {
    int st = atomic_load_explicit(&g_log_state, memory_order_relaxed);
    if (st < 0) {
        const char *env = getenv("LUMENWING_CG_LOG");
        st = (env && env[0] != '\0' && strcmp(env, "0") != 0) ? 1 : 0;
        atomic_store_explicit(&g_log_state, st, memory_order_relaxed);
    }
    return st != 0;
}

void CGStubSetLoggingEnabled(bool enabled) {
    atomic_store_explicit(&g_log_state, enabled ? 1 : 0, memory_order_relaxed);
}

uint64_t CGStubGetCallCount(void) {
    return atomic_load_explicit(&g_stub_call_count, memory_order_relaxed);
}

void CGStubResetCallCount(void) {
    atomic_store_explicit(&g_stub_call_count, 0, memory_order_relaxed);
}

void cg_stub_log(const char *func, const char *fmt, ...) {
    atomic_fetch_add_explicit(&g_stub_call_count, 1, memory_order_relaxed);
    if (!CGStubIsLoggingEnabled()) {
        return;
    }
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "[CoreGraphics-gap] %s: ", func ? func : "?");
    if (fmt) {
        vfprintf(stderr, fmt, ap);
    }
    fputc('\n', stderr);
    va_end(ap);
}

/* ============================================================================
 * 2. Safe Object Registry (Never Dereferences Unknown Foreign Pointers)
 * ============================================================================ */

#define CG_PTR_SET_CAP 16384U /* power of two */
static pthread_mutex_t g_obj_mutex = PTHREAD_MUTEX_INITIALIZER;
static const void *g_live_ptrs[CG_PTR_SET_CAP]; /* NULL = empty, (void*)1 = tombstone */
#define CG_TOMBSTONE ((const void *)(uintptr_t)1ULL)

static inline uint32_t cg_hash_ptr(const void *p) {
    uintptr_t v = (uintptr_t)p;
    v ^= (v >> 33);
    v *= 0xff51afd7ed558ccdULL;
    v ^= (v >> 33);
    return (uint32_t)v;
}

static void cg_register_ptr_locked(const void *p) {
    uint32_t mask = CG_PTR_SET_CAP - 1U;
    uint32_t idx = cg_hash_ptr(p) & mask;
    int32_t first_tomb = -1;
    for (uint32_t n = 0; n < CG_PTR_SET_CAP; ++n) {
        const void *cur = g_live_ptrs[idx];
        if (cur == p) return;
        if (cur == NULL) {
            g_live_ptrs[(first_tomb >= 0) ? (uint32_t)first_tomb : idx] = p;
            return;
        }
        if (cur == CG_TOMBSTONE && first_tomb < 0) {
            first_tomb = (int32_t)idx;
        }
        idx = (idx + 1U) & mask;
    }
}

static void cg_unregister_ptr_locked(const void *p) {
    uint32_t mask = CG_PTR_SET_CAP - 1U;
    uint32_t idx = cg_hash_ptr(p) & mask;
    for (uint32_t n = 0; n < CG_PTR_SET_CAP; ++n) {
        const void *cur = g_live_ptrs[idx];
        if (cur == NULL) return;
        if (cur == p) {
            g_live_ptrs[idx] = CG_TOMBSTONE;
            return;
        }
        idx = (idx + 1U) & mask;
    }
}

static bool cg_is_registered_locked(const void *p) {
    if (!p || p == CG_TOMBSTONE) return false;
    uint32_t mask = CG_PTR_SET_CAP - 1U;
    uint32_t idx = cg_hash_ptr(p) & mask;
    for (uint32_t n = 0; n < CG_PTR_SET_CAP; ++n) {
        const void *cur = g_live_ptrs[idx];
        if (cur == NULL) return false;
        if (cur == p) return true;
        idx = (idx + 1U) & mask;
    }
    return false;
}

void *cg_obj_alloc(size_t total_size, CGObjectKind kind, CGObjectDestructor dtor) {
    if (total_size < sizeof(CGObjectHeader)) {
        total_size = sizeof(CGObjectHeader);
    }
    CGObjectHeader *hdr = (CGObjectHeader *)calloc(1, total_size);
    if (!hdr) return NULL;
    hdr->magic = CG_OBJECT_MAGIC;
    hdr->kind = kind;
    atomic_init(&hdr->ref_count, 1);
    hdr->immortal = false;
    hdr->dtor = dtor;

    pthread_mutex_lock(&g_obj_mutex);
    cg_register_ptr_locked(hdr);
    pthread_mutex_unlock(&g_obj_mutex);
    return hdr;
}

bool cg_obj_is_ours(const void *ptr) {
    if (!ptr) return false;
    pthread_mutex_lock(&g_obj_mutex);
    bool ok = cg_is_registered_locked(ptr);
    pthread_mutex_unlock(&g_obj_mutex);
    return ok && ((const CGObjectHeader *)ptr)->magic == CG_OBJECT_MAGIC;
}

bool cg_obj_is_kind(const void *ptr, CGObjectKind kind) {
    return cg_obj_is_ours(ptr) && ((const CGObjectHeader *)ptr)->kind == kind;
}

void *cg_obj_retain(void *ptr) {
    if (!ptr) return NULL;
    if (cg_obj_is_ours(ptr)) {
        CGObjectHeader *hdr = (CGObjectHeader *)ptr;
        if (!hdr->immortal) {
            atomic_fetch_add_explicit(&hdr->ref_count, 1, memory_order_relaxed);
        }
    }
    return ptr;
}

void cg_obj_release(void *ptr) {
    if (!ptr || !cg_obj_is_ours(ptr)) return;
    CGObjectHeader *hdr = (CGObjectHeader *)ptr;
    if (hdr->immortal) return;
    int32_t prev = atomic_fetch_sub_explicit(&hdr->ref_count, 1, memory_order_acq_rel);
    if (prev == 1) {
        pthread_mutex_lock(&g_obj_mutex);
        cg_unregister_ptr_locked(ptr);
        pthread_mutex_unlock(&g_obj_mutex);
        if (hdr->dtor) {
            hdr->dtor(ptr);
        }
        hdr->magic = 0;
        free(ptr);
    }
}

int32_t cg_obj_retain_count(const void *ptr) {
    if (!ptr || !cg_obj_is_ours(ptr)) return 0;
    return atomic_load_explicit(&((const CGObjectHeader *)ptr)->ref_count, memory_order_relaxed);
}

void *CGAdditionsRetain(void *obj) { return cg_obj_retain(obj); }
void  CGAdditionsRelease(void *obj) { cg_obj_release(obj); }
int32_t CGAdditionsGetRetainCount(const void *obj) { return cg_obj_retain_count(obj); }

/* ============================================================================
 * 3. CoreFoundation Dynamic Bridge + Standalone Containers
 * ============================================================================ */

typedef struct CGStringObj {
    CGObjectHeader hdr;
    char          *cstr;
    const char    *static_cstr;
} CGStringObj;

typedef struct CGDataObj {
    CGObjectHeader hdr;
    uint8_t       *bytes;
    size_t         len;
} CGDataObj;

typedef struct CGArrayObj {
    CGObjectHeader hdr;
    const void   **items;
    size_t         count;
} CGArrayObj;

typedef struct CGDictObj {
    CGObjectHeader hdr;
    char         **keys;
    const void   **vals;
    size_t         count;
} CGDictObj;

static void cg_string_dtor(void *p) { free(((CGStringObj *)p)->cstr); }
static void cg_data_dtor(void *p)   { free(((CGDataObj *)p)->bytes); }
static void cg_array_dtor(void *p)  { free(((CGArrayObj *)p)->items); }
static void cg_dict_dtor(void *p) {
    CGDictObj *d = (CGDictObj *)p;
    for (size_t i = 0; i < d->count; ++i) free(d->keys[i]);
    free(d->keys);
    free(d->vals);
}

typedef CFStringRef (*pfn_CFStringCreateWithCString)(const void *, const char *, uint32_t);
typedef bool        (*pfn_CFStringGetCString)(CFStringRef, char *, CFIndex, uint32_t);
typedef CFDataRef   (*pfn_CFDataCreate)(const void *, const uint8_t *, CFIndex);
typedef const uint8_t *(*pfn_CFDataGetBytePtr)(CFDataRef);
typedef CFIndex     (*pfn_CFDataGetLength)(CFDataRef);

static pthread_once_t g_cf_once = PTHREAD_ONCE_INIT;
static pfn_CFStringCreateWithCString g_fn_cfstr_create = NULL;
static pfn_CFStringGetCString        g_fn_cfstr_getc   = NULL;
static pfn_CFDataCreate              g_fn_cfdata_create = NULL;
static pfn_CFDataGetBytePtr          g_fn_cfdata_ptr    = NULL;
static pfn_CFDataGetLength           g_fn_cfdata_len    = NULL;

static void cg_init_cf_bridge(void) {
    g_fn_cfstr_create  = (pfn_CFStringCreateWithCString)dlsym(RTLD_DEFAULT, "CFStringCreateWithCString");
    g_fn_cfstr_getc    = (pfn_CFStringGetCString)dlsym(RTLD_DEFAULT, "CFStringGetCString");
    g_fn_cfdata_create = (pfn_CFDataCreate)dlsym(RTLD_DEFAULT, "CFDataCreate");
    g_fn_cfdata_ptr    = (pfn_CFDataGetBytePtr)dlsym(RTLD_DEFAULT, "CFDataGetBytePtr");
    g_fn_cfdata_len    = (pfn_CFDataGetLength)dlsym(RTLD_DEFAULT, "CFDataGetLength");
}

CFStringRef cg_bridge_string_create(const char *cstr) {
    if (!cstr) cstr = "";
    pthread_once(&g_cf_once, cg_init_cf_bridge);
    if (g_fn_cfstr_create) {
        return g_fn_cfstr_create(NULL, cstr, 0x08000100U /* kCFStringEncodingUTF8 */);
    }
    CGStringObj *s = (CGStringObj *)cg_obj_alloc(sizeof(CGStringObj), CG_OBJ_STRING, cg_string_dtor);
    if (!s) return NULL;
    s->cstr = strdup(cstr);
    return (CFStringRef)s;
}

const char *cg_bridge_string_get_cstr(CFStringRef str, char *buf, size_t buf_sz) {
    if (!str) return NULL;
    if (cg_obj_is_kind(str, CG_OBJ_STRING)) {
        const CGStringObj *s = (const CGStringObj *)str;
        const char *src = s->cstr ? s->cstr : s->static_cstr;
        if (buf && buf_sz > 0 && src) {
            snprintf(buf, buf_sz, "%s", src);
        }
        return src;
    }
    pthread_once(&g_cf_once, cg_init_cf_bridge);
    if (g_fn_cfstr_getc && buf && buf_sz > 0) {
        if (g_fn_cfstr_getc(str, buf, (CFIndex)buf_sz, 0x08000100U)) {
            return buf;
        }
    }
    return NULL;
}

CFDataRef cg_bridge_data_create(const uint8_t *bytes, size_t len) {
    pthread_once(&g_cf_once, cg_init_cf_bridge);
    if (g_fn_cfdata_create) {
        return g_fn_cfdata_create(NULL, bytes, (CFIndex)len);
    }
    CGDataObj *d = (CGDataObj *)cg_obj_alloc(sizeof(CGDataObj), CG_OBJ_DATA, cg_data_dtor);
    if (!d) return NULL;
    if (len > 0) {
        d->bytes = (uint8_t *)malloc(len);
        if (!d->bytes) {
            cg_obj_release(d);
            return NULL;
        }
        if (bytes) memcpy(d->bytes, bytes, len);
        else memset(d->bytes, 0, len);
    }
    d->len = len;
    return (CFDataRef)d;
}

const uint8_t *cg_bridge_data_get_bytes(CFDataRef data, size_t *out_len) {
    if (out_len) *out_len = 0;
    if (!data) return NULL;
    if (cg_obj_is_kind(data, CG_OBJ_DATA)) {
        const CGDataObj *d = (const CGDataObj *)data;
        if (out_len) *out_len = d->len;
        return d->bytes;
    }
    pthread_once(&g_cf_once, cg_init_cf_bridge);
    if (g_fn_cfdata_ptr && g_fn_cfdata_len) {
        if (out_len) *out_len = (size_t)g_fn_cfdata_len(data);
        return g_fn_cfdata_ptr(data);
    }
    return NULL;
}

CFArrayRef cg_bridge_array_create(const void **values, size_t count) {
    CGArrayObj *a = (CGArrayObj *)cg_obj_alloc(sizeof(CGArrayObj), CG_OBJ_ARRAY, cg_array_dtor);
    if (!a) return NULL;
    if (count > 0) {
        a->items = (const void **)calloc(count, sizeof(void *));
        if (a->items && values) {
            memcpy(a->items, values, count * sizeof(void *));
        }
        a->count = count;
    }
    return (CFArrayRef)a;
}

size_t cg_bridge_array_get_count(CFArrayRef arr) {
    if (cg_obj_is_kind(arr, CG_OBJ_ARRAY)) {
        return ((const CGArrayObj *)arr)->count;
    }
    return 0;
}

const void *cg_bridge_array_get_value(CFArrayRef arr, size_t idx) {
    if (cg_obj_is_kind(arr, CG_OBJ_ARRAY)) {
        const CGArrayObj *a = (const CGArrayObj *)arr;
        if (idx < a->count) return a->items[idx];
    }
    return NULL;
}

CFDictionaryRef cg_bridge_dict_create_simple(const char **keys, const void **vals, size_t count) {
    CGDictObj *d = (CGDictObj *)cg_obj_alloc(sizeof(CGDictObj), CG_OBJ_DICT, cg_dict_dtor);
    if (!d) return NULL;
    if (count > 0) {
        d->keys = (char **)calloc(count, sizeof(char *));
        d->vals = (const void **)calloc(count, sizeof(void *));
        for (size_t i = 0; i < count; ++i) {
            d->keys[i] = strdup(keys && keys[i] ? keys[i] : "");
            d->vals[i] = vals ? vals[i] : NULL;
        }
        d->count = count;
    }
    return (CFDictionaryRef)d;
}

const char *CGAdditionsStringGetCString(CFStringRef str) {
    if (cg_obj_is_kind(str, CG_OBJ_STRING)) {
        const CGStringObj *s = (const CGStringObj *)str;
        return s->cstr ? s->cstr : s->static_cstr;
    }
    return NULL;
}

CFStringRef CGAdditionsStringCreate(const char *cstr) { return cg_bridge_string_create(cstr); }
CFDataRef   CGAdditionsDataCreate(const uint8_t *bytes, size_t len) { return cg_bridge_data_create(bytes, len); }
const uint8_t *CGAdditionsDataGetBytePtr(CFDataRef data) { return cg_bridge_data_get_bytes(data, NULL); }
size_t      CGAdditionsDataGetLength(CFDataRef data) {
    size_t n = 0;
    (void)cg_bridge_data_get_bytes(data, &n);
    return n;
}

/* ============================================================================
 * 4. Exported Global Constants (22 Xcode 27.2 Symbols)
 * ============================================================================ */

const CGFontQuantum CGFontQuantumZero = { 0.0, 0.0 };
CG_EXPORT_VAR(CGFontQuantumZero);

#define DEFINE_CG_CONST_STRING(sym_name, literal_val) \
    static CGStringObj s_obj_##sym_name = { \
        { CG_OBJECT_MAGIC, CG_OBJ_STRING, 1, true, NULL }, \
        NULL, \
        literal_val \
    }; \
    CFStringRef sym_name = (CFStringRef)&s_obj_##sym_name; \
    CG_EXPORT_VAR(sym_name)

DEFINE_CG_CONST_STRING(kCGColorSpaceDisplayP3_HLG,              "kCGColorSpaceDisplayP3_HLG");
DEFINE_CG_CONST_STRING(kCGColorSpaceDisplayP3_PQ,               "kCGColorSpaceDisplayP3_PQ");
DEFINE_CG_CONST_STRING(kCGColorSpaceExtendedDisplayP3,          "kCGColorSpaceExtendedDisplayP3");
DEFINE_CG_CONST_STRING(kCGColorSpaceExtendedITUR_2020,          "kCGColorSpaceExtendedITUR_2020");
DEFINE_CG_CONST_STRING(kCGColorSpaceExtendedLinearDisplayP3,    "kCGColorSpaceExtendedLinearDisplayP3");
DEFINE_CG_CONST_STRING(kCGColorSpaceExtendedLinearITUR_2020,    "kCGColorSpaceExtendedLinearITUR_2020");
DEFINE_CG_CONST_STRING(kCGColorSpaceITUR_2020_sRGBGamma,        "kCGColorSpaceITUR_2020_sRGBGamma");
DEFINE_CG_CONST_STRING(kCGColorSpaceITUR_2100_HLG,              "kCGColorSpaceITUR_2100_HLG");
DEFINE_CG_CONST_STRING(kCGColorSpaceITUR_2100_PQ,               "kCGColorSpaceITUR_2100_PQ");
DEFINE_CG_CONST_STRING(kCGColorSpaceITUR_709_HLG,               "kCGColorSpaceITUR_709_HLG");
DEFINE_CG_CONST_STRING(kCGColorSpaceITUR_709_PQ,                "kCGColorSpaceITUR_709_PQ");
DEFINE_CG_CONST_STRING(kCGColorSpaceLinearDisplayP3,            "kCGColorSpaceLinearDisplayP3");
DEFINE_CG_CONST_STRING(kCGColorSpaceLinearITUR_2020,            "kCGColorSpaceLinearITUR_2020");
DEFINE_CG_CONST_STRING(kCGGradientInterpolatesPremultiplied,    "kCGGradientInterpolatesPremultiplied");
DEFINE_CG_CONST_STRING(kCGImageBlockSingletonRequest,           "kCGImageBlockSingletonRequest");
DEFINE_CG_CONST_STRING(kCGImageWillDeallocate,                  "kCGImageWillDeallocate");
DEFINE_CG_CONST_STRING(kCGPDFContextCreator,                    "kCGPDFContextCreator");
DEFINE_CG_CONST_STRING(kCGSSessionOnConsoleKey,                 "kCGSSessionOnConsoleKey");
DEFINE_CG_CONST_STRING(kCGSUpdateIntervals,                     "kCGSUpdateIntervals");
DEFINE_CG_CONST_STRING(kCGSUpdatePreparationInterval,           "kCGSUpdatePreparationInterval");
DEFINE_CG_CONST_STRING(kCGSUpdateRenderInterval,                "kCGSUpdateRenderInterval");
DEFINE_CG_CONST_STRING(kCGDisplayShowDuplicateLowResolutionModes, "kCGDisplayShowDuplicateLowResolutionModes");
DEFINE_CG_CONST_STRING(kCGDisplayStreamSourceRect,              "SourceRect");
DEFINE_CG_CONST_STRING(kCGDisplayStreamDestinationRect,         "DestinationRect");
DEFINE_CG_CONST_STRING(kCGDisplayStreamPreserveAspectRatio,     "PreserveAspectRatio");
DEFINE_CG_CONST_STRING(kCGDisplayStreamColorSpace,              "ColorSpace");
DEFINE_CG_CONST_STRING(kCGDisplayStreamMinimumFrameTime,        "MinimumFrameTime");
DEFINE_CG_CONST_STRING(kCGDisplayStreamQueueDepth,              "QueueDepth");
DEFINE_CG_CONST_STRING(kCGDisplayStreamYCbCrMatrix,             "YCbCrMatrix");

__attribute__((constructor))
static void cg_register_static_constants(void) {
    CGStringObj *statics[] = {
        &s_obj_kCGColorSpaceDisplayP3_HLG,
        &s_obj_kCGColorSpaceDisplayP3_PQ,
        &s_obj_kCGColorSpaceExtendedDisplayP3,
        &s_obj_kCGColorSpaceExtendedITUR_2020,
        &s_obj_kCGColorSpaceExtendedLinearDisplayP3,
        &s_obj_kCGColorSpaceExtendedLinearITUR_2020,
        &s_obj_kCGColorSpaceITUR_2020_sRGBGamma,
        &s_obj_kCGColorSpaceITUR_2100_HLG,
        &s_obj_kCGColorSpaceITUR_2100_PQ,
        &s_obj_kCGColorSpaceITUR_709_HLG,
        &s_obj_kCGColorSpaceITUR_709_PQ,
        &s_obj_kCGColorSpaceLinearDisplayP3,
        &s_obj_kCGColorSpaceLinearITUR_2020,
        &s_obj_kCGGradientInterpolatesPremultiplied,
        &s_obj_kCGImageBlockSingletonRequest,
        &s_obj_kCGImageWillDeallocate,
        &s_obj_kCGPDFContextCreator,
        &s_obj_kCGSSessionOnConsoleKey,
        &s_obj_kCGSUpdateIntervals,
        &s_obj_kCGSUpdatePreparationInterval,
        &s_obj_kCGSUpdateRenderInterval,
        &s_obj_kCGDisplayShowDuplicateLowResolutionModes,
        &s_obj_kCGDisplayStreamSourceRect,
        &s_obj_kCGDisplayStreamDestinationRect,
        &s_obj_kCGDisplayStreamPreserveAspectRatio,
        &s_obj_kCGDisplayStreamColorSpace,
        &s_obj_kCGDisplayStreamMinimumFrameTime,
        &s_obj_kCGDisplayStreamQueueDepth,
        &s_obj_kCGDisplayStreamYCbCrMatrix
    };
    pthread_mutex_lock(&g_obj_mutex);
    for (size_t i = 0; i < sizeof(statics) / sizeof(statics[0]); ++i) {
        cg_register_ptr_locked(statics[i]);
    }
    pthread_mutex_unlock(&g_obj_mutex);
}

/* ============================================================================
 * 5. Geometry, Math & Bitmap Alignment (7 Xcode 27.2 Symbols)
 * ============================================================================ */

bool CGFloatIsValid(CGFloat value) {
    cg_stub_log("CGFloatIsValid", "value=%g", value);
    return isfinite(value) != 0;
}
CG_EXPORT(CGFloatIsValid);

bool CGAffineTransformEqualToTransform(CGAffineTransform t1, CGAffineTransform t2) {
    cg_stub_log("CGAffineTransformEqualToTransform", "[%g %g %g %g %g %g]",
                t1.a, t1.b, t1.c, t1.d, t1.tx, t1.ty);
    return t1.a == t2.a && t1.b == t2.b &&
           t1.c == t2.c && t1.d == t2.d &&
           t1.tx == t2.tx && t1.ty == t2.ty;
}
CG_EXPORT(CGAffineTransformEqualToTransform);

CGPoint CGPointApplyAffineTransform(CGPoint point, CGAffineTransform t) {
    cg_stub_log("CGPointApplyAffineTransform", "pt=(%g,%g)", point.x, point.y);
    CGPoint p;
    p.x = t.a * point.x + t.c * point.y + t.tx;
    p.y = t.b * point.x + t.d * point.y + t.ty;
    return p;
}
CG_EXPORT(CGPointApplyAffineTransform);

CGSize CGSizeApplyAffineTransform(CGSize size, CGAffineTransform t) {
    cg_stub_log("CGSizeApplyAffineTransform", "sz=(%g,%g)", size.width, size.height);
    CGSize s;
    s.width  = t.a * size.width + t.c * size.height;
    s.height = t.b * size.width + t.d * size.height;
    return s;
}
CG_EXPORT(CGSizeApplyAffineTransform);

CGRect CGRectStandardize(CGRect rect) {
    cg_stub_log("CGRectStandardize", "r=(%g,%g,%g,%g)",
                rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    if (rect.size.width < 0.0) {
        rect.origin.x += rect.size.width;
        rect.size.width = -rect.size.width;
    }
    if (rect.size.height < 0.0) {
        rect.origin.y += rect.size.height;
        rect.size.height = -rect.size.height;
    }
    return rect;
}
CG_EXPORT(CGRectStandardize);

void CGRectDivide(CGRect rect, CGRect *slice, CGRect *remainder, CGFloat amount, CGRectEdge edge) {
    cg_stub_log("CGRectDivide", "amount=%g edge=%d", amount, (int)edge);
    CGRect r = CGRectStandardize(rect);
    if (amount < 0.0) amount = 0.0;

    CGRect sl = r;
    CGRect rem = r;

    switch (edge) {
    case CGRectMinXEdge:
        if (amount > r.size.width) amount = r.size.width;
        sl.size.width = amount;
        rem.origin.x += amount;
        rem.size.width -= amount;
        break;
    case CGRectMaxXEdge:
        if (amount > r.size.width) amount = r.size.width;
        sl.origin.x = r.origin.x + r.size.width - amount;
        sl.size.width = amount;
        rem.size.width -= amount;
        break;
    case CGRectMinYEdge:
        if (amount > r.size.height) amount = r.size.height;
        sl.size.height = amount;
        rem.origin.y += amount;
        rem.size.height -= amount;
        break;
    case CGRectMaxYEdge:
    default:
        if (amount > r.size.height) amount = r.size.height;
        sl.origin.y = r.origin.y + r.size.height - amount;
        sl.size.height = amount;
        rem.size.height -= amount;
        break;
    }
    if (slice) *slice = sl;
    if (remainder) *remainder = rem;
}
CG_EXPORT(CGRectDivide);

size_t CGBitmapGetAlignedBytesPerRow(size_t bytesPerRow) {
    cg_stub_log("CGBitmapGetAlignedBytesPerRow", "in=%zu", bytesPerRow);
    if (bytesPerRow == 0) return 64;
    return (bytesPerRow + 63U) & ~(size_t)63U;
}
CG_EXPORT(CGBitmapGetAlignedBytesPerRow);

/* ============================================================================
 * 6. Stateful ColorSpace, Color, ColorCurve, Matrix, TRC, Transform (39 Syms)
 * ============================================================================ */

typedef struct CGColorCurveImpl {
    CGObjectHeader hdr;
    float          gamma;
} CGColorCurveImpl;

typedef struct CGColorMatrixImpl {
    CGObjectHeader hdr;
    float          m[9];
} CGColorMatrixImpl;

typedef struct CGColorTRCImpl {
    CGObjectHeader hdr;
    uint32_t       gamma_id;
    CGFunctionRef  fn;
} CGColorTRCImpl;

typedef struct CGColorConvInfoImpl {
    CGObjectHeader  hdr;
    CGColorSpaceRef src;
    CGColorSpaceRef dst;
    CGFunctionRef   transfer_fn;
} CGColorConvInfoImpl;

typedef struct CGColorTransformImpl {
    CGObjectHeader  hdr;
    CGColorSpaceRef dst_space;
} CGColorTransformImpl;

static void cg_colorspace_dtor(void *p) {
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)p;
    free(cs->color_table);
    free(cs->icc_bytes);
    if (cs->base_space) cg_obj_release(cs->base_space);
    if (cs->alt_space)  cg_obj_release(cs->alt_space);
}

static void cg_color_dtor(void *p) {
    CGColorImpl *c = (CGColorImpl *)p;
    if (c->space) cg_obj_release(c->space);
}

static void cg_trc_dtor(void *p) {
    CGColorTRCImpl *t = (CGColorTRCImpl *)p;
    if (t->fn) cg_obj_release(t->fn);
}

CGColorTRCRef CGAdditionsColorTRCCreate(uint32_t gamma_id, CGFunctionRef fn) {
    CGColorTRCImpl *t = (CGColorTRCImpl *)cg_obj_alloc(sizeof(CGColorTRCImpl), CG_OBJ_COLOR_TRC, cg_trc_dtor);
    if (!t) return NULL;
    t->gamma_id = gamma_id;
    t->fn = fn ? (CGFunctionRef)cg_obj_retain(fn) : CGAdditionsFunctionCreateLinear(1.0, 0.0, true);
    return (CGColorTRCRef)t;
}

static void cg_conv_dtor(void *p) {
    CGColorConvInfoImpl *ci = (CGColorConvInfoImpl *)p;
    if (ci->src) cg_obj_release(ci->src);
    if (ci->dst) cg_obj_release(ci->dst);
    if (ci->transfer_fn) cg_obj_release(ci->transfer_fn);
}

static void cg_xform_dtor(void *p) {
    CGColorTransformImpl *xf = (CGColorTransformImpl *)p;
    if (xf->dst_space) cg_obj_release(xf->dst_space);
}

static void cg_configure_colorspace_by_name(CGColorSpaceImpl *cs, const char *name) {
    if (!name || !name[0]) name = "kCGColorSpaceSRGB";
    snprintf(cs->name, sizeof(cs->name), "%s", name);
    cs->model = kCGColorSpaceModelRGB;
    cs->num_components = 3;
    cs->gamma = 2.2f;

    if (strstr(name, "Gray") || strstr(name, "Monochrome")) {
        cs->model = kCGColorSpaceModelMonochrome;
        cs->num_components = 1;
        snprintf(cs->family, sizeof(cs->family), "Gray");
    } else if (strstr(name, "CMYK")) {
        cs->model = kCGColorSpaceModelCMYK;
        cs->num_components = 4;
        snprintf(cs->family, sizeof(cs->family), "CMYK");
    } else if (strstr(name, "DisplayP3")) {
        cs->is_wide_gamut = true;
        snprintf(cs->family, sizeof(cs->family), "DisplayP3");
    } else if (strstr(name, "2020") || strstr(name, "2100")) {
        cs->is_wide_gamut = true;
        snprintf(cs->family, sizeof(cs->family), "ITUR_2020");
    } else if (strstr(name, "709")) {
        snprintf(cs->family, sizeof(cs->family), "ITUR_709");
    } else {
        snprintf(cs->family, sizeof(cs->family), "sRGB");
    }

    if (strstr(name, "HLG")) {
        cs->is_hlg = true;
        cs->is_hdr = true;
        cs->is_extended = true;
        cs->gamma = 1.2f;
    }
    if (strstr(name, "PQ")) {
        cs->is_pq = true;
        cs->is_hdr = true;
        cs->is_extended = true;
        cs->gamma = 1.0f;
    }
    if (strstr(name, "Extended")) {
        cs->is_extended = true;
    }
    if (strstr(name, "Linear")) {
        cs->is_linear = true;
        cs->gamma = 1.0f;
    }
}

CGColorSpaceRef CGAdditionsColorSpaceCreateNamed(const char *name) {
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)cg_obj_alloc(
        sizeof(CGColorSpaceImpl), CG_OBJ_COLOR_SPACE, cg_colorspace_dtor);
    if (!cs) return NULL;
    cg_configure_colorspace_by_name(cs, name);
    return (CGColorSpaceRef)cs;
}

static pthread_once_t g_srgb_once = PTHREAD_ONCE_INIT;
static CGColorSpaceImpl *g_srgb_singleton = NULL;
static CGColorImpl *g_clear_color_singleton = NULL;

static void cg_init_color_singletons(void) {
    g_srgb_singleton = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed("kCGColorSpaceSRGB");
    if (g_srgb_singleton) {
        g_srgb_singleton->hdr.immortal = true;
    }
    g_clear_color_singleton = (CGColorImpl *)cg_obj_alloc(sizeof(CGColorImpl), CG_OBJ_COLOR, cg_color_dtor);
    if (g_clear_color_singleton) {
        g_clear_color_singleton->hdr.immortal = true;
        g_clear_color_singleton->space = (CGColorSpaceRef)g_srgb_singleton;
        g_clear_color_singleton->num_components = 3;
        g_clear_color_singleton->components[0] = 0.0;
        g_clear_color_singleton->components[1] = 0.0;
        g_clear_color_singleton->components[2] = 0.0;
        g_clear_color_singleton->components[3] = 0.0;
    }
}

CGColorSpaceRef cg_colorspace_srgb_singleton(void) {
    pthread_once(&g_srgb_once, cg_init_color_singletons);
    return (CGColorSpaceRef)g_srgb_singleton;
}

CGColorRef cg_color_clear_singleton(void) {
    pthread_once(&g_srgb_once, cg_init_color_singletons);
    return (CGColorRef)g_clear_color_singleton;
}

CGColorSpaceImpl *cg_colorspace_get_or_wrap(CGColorSpaceRef space) {
    if (!space) return NULL;
    if (cg_obj_is_kind(space, CG_OBJ_COLOR_SPACE)) {
        return (CGColorSpaceImpl *)space;
    }
    /* Foreign Darling/Cocotron CGColorSpaceRef -> treat safely as sRGB */
    return (CGColorSpaceImpl *)cg_colorspace_srgb_singleton();
}

CGColorImpl *cg_color_get_or_wrap(CGColorRef color) {
    if (!color) return NULL;
    if (cg_obj_is_kind(color, CG_OBJ_COLOR)) {
        return (CGColorImpl *)color;
    }
    return (CGColorImpl *)cg_color_clear_singleton();
}

size_t CGAdditionsColorSpaceGetNumberOfComponents(CGColorSpaceRef space) {
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->num_components : 0;
}

CGColorRef CGAdditionsColorCreate(CGColorSpaceRef space, const CGFloat *components) {
    if (!space) space = cg_colorspace_srgb_singleton();
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    CGColorImpl *c = (CGColorImpl *)cg_obj_alloc(sizeof(CGColorImpl), CG_OBJ_COLOR, cg_color_dtor);
    if (!c) return NULL;
    c->space = (CGColorSpaceRef)cg_obj_retain(space);
    c->num_components = cs->num_components;
    c->content_headroom = cs->is_hdr ? 4.0f : 1.0f;
    size_t total = cs->num_components + 1;
    if (total > 8) total = 8;
    for (size_t i = 0; i < total; ++i) {
        c->components[i] = components ? components[i] : (i == cs->num_components ? 1.0 : 0.0);
    }
    return (CGColorRef)c;
}

size_t CGAdditionsColorGetNumberOfComponents(CGColorRef color) {
    CGColorImpl *c = cg_color_get_or_wrap(color);
    return c ? (c->num_components + 1) : 0;
}

const CGFloat *CGAdditionsColorGetComponents(CGColorRef color) {
    CGColorImpl *c = cg_color_get_or_wrap(color);
    return c ? c->components : NULL;
}

CGColorSpaceRef CGAdditionsColorGetColorSpace(CGColorRef color) {
    CGColorImpl *c = cg_color_get_or_wrap(color);
    return c ? c->space : NULL;
}

CFTypeID CGColorGetTypeID(void) {
    cg_stub_log("CGColorGetTypeID", "");
    return (CFTypeID)0x4347434FULL; /* 'CGCO' */
}
CG_EXPORT(CGColorGetTypeID);

CGColorRef CGColorCreateSRGB(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha) {
    cg_stub_log("CGColorCreateSRGB", "rgba=(%g,%g,%g,%g)", red, green, blue, alpha);
    CGFloat comps[4] = { red, green, blue, alpha };
    return CGAdditionsColorCreate(cg_colorspace_srgb_singleton(), comps);
}
CG_EXPORT(CGColorCreateSRGB);

static inline CGFloat cg_srgb_to_linear(CGFloat c) {
    CGFloat a = fabs(c);
    CGFloat lin = (a <= 0.04045) ? (a / 12.92) : pow((a + 0.055) / 1.055, 2.4);
    return (c < 0.0) ? -lin : lin;
}

static inline CGFloat cg_linear_to_srgb(CGFloat c) {
    CGFloat a = fabs(c);
    CGFloat sr = (a <= 0.0031308) ? (12.92 * a) : (1.055 * pow(a, 1.0 / 2.4) - 0.055);
    return (c < 0.0) ? -sr : sr;
}

static void cg_convert_components_impl(
    const CGColorSpaceImpl *src_cs,
    const CGColorSpaceImpl *dst_cs,
    const CGFloat *src,
    CGFloat *dst)
{
    /* Convert src to linear RGB intermediate */
    CGFloat r = 0.0, g = 0.0, b = 0.0;
    if (!src_cs || src_cs->model == kCGColorSpaceModelRGB) {
        r = src[0]; g = src[1]; b = src[2];
        if (src_cs && !src_cs->is_linear) {
            r = cg_srgb_to_linear(r);
            g = cg_srgb_to_linear(g);
            b = cg_srgb_to_linear(b);
        }
    } else if (src_cs->model == kCGColorSpaceModelMonochrome) {
        CGFloat lum = src_cs->is_linear ? src[0] : cg_srgb_to_linear(src[0]);
        r = g = b = lum;
    } else if (src_cs->model == kCGColorSpaceModelCMYK) {
        CGFloat k = src[3];
        r = (1.0 - src[0]) * (1.0 - k);
        g = (1.0 - src[1]) * (1.0 - k);
        b = (1.0 - src[2]) * (1.0 - k);
    }

    /* Convert linear RGB intermediate to dst */
    if (!dst_cs || dst_cs->model == kCGColorSpaceModelRGB) {
        CGFloat dr = r, dg = g, db = b;
        if (dst_cs && !dst_cs->is_linear) {
            dr = cg_linear_to_srgb(dr);
            dg = cg_linear_to_srgb(dg);
            db = cg_linear_to_srgb(db);
        }
        if (dst_cs && !dst_cs->is_extended) {
            dr = dr < 0.0 ? 0.0 : (dr > 1.0 ? 1.0 : dr);
            dg = dg < 0.0 ? 0.0 : (dg > 1.0 ? 1.0 : dg);
            db = db < 0.0 ? 0.0 : (db > 1.0 ? 1.0 : db);
        }
        dst[0] = dr; dst[1] = dg; dst[2] = db;
    } else if (dst_cs->model == kCGColorSpaceModelMonochrome) {
        CGFloat y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        dst[0] = dst_cs->is_linear ? y : cg_linear_to_srgb(y);
    } else if (dst_cs->model == kCGColorSpaceModelCMYK) {
        CGFloat sr = cg_linear_to_srgb(r);
        CGFloat sg = cg_linear_to_srgb(g);
        CGFloat sb = cg_linear_to_srgb(b);
        CGFloat maxc = fmax(sr, fmax(sg, sb));
        CGFloat k = 1.0 - maxc;
        if (maxc <= 1e-6) {
            dst[0] = dst[1] = dst[2] = 0.0; dst[3] = 1.0;
        } else {
            dst[0] = (maxc - sr) / maxc;
            dst[1] = (maxc - sg) / maxc;
            dst[2] = (maxc - sb) / maxc;
            dst[3] = k;
        }
    } else {
        dst[0] = r;
    }
}

CGColorRef CGColorCreateCopyByMatchingToColorSpace(
    CGColorSpaceRef space,
    CGColorRenderingIntent intent,
    CGColorRef color,
    CFDictionaryRef options)
{
    (void)options;
    cg_stub_log("CGColorCreateCopyByMatchingToColorSpace", "space=%p color=%p intent=%d",
                (void *)space, (void *)color, (int)intent);
    if (!space || !color) return NULL;
    CGColorImpl *src = cg_color_get_or_wrap(color);
    CGColorSpaceImpl *src_cs = cg_colorspace_get_or_wrap(src->space);
    CGColorSpaceImpl *dst_cs = cg_colorspace_get_or_wrap(space);
    if (!src || !dst_cs) return NULL;

    CGFloat out_comps[8] = { 0 };
    cg_convert_components_impl(src_cs, dst_cs, src->components, out_comps);
    out_comps[dst_cs->num_components] = src->components[src->num_components]; /* preserve alpha */
    return CGAdditionsColorCreate(space, out_comps);
}
CG_EXPORT(CGColorCreateCopyByMatchingToColorSpace);

CFDataRef CGColorSpaceCopyICCData(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCopyICCData", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    if (cs->icc_bytes && cs->icc_len > 0) {
        return cg_bridge_data_create(cs->icc_bytes, cs->icc_len);
    }
    /* Synthesize a valid 128-byte ICC v4.3 profile header */
    uint8_t icc[128];
    memset(icc, 0, sizeof(icc));
    icc[3] = 128; /* big-endian size = 128 */
    memcpy(&icc[4], "appl", 4);
    icc[8] = 0x04; icc[9] = 0x30; /* version 4.3 */
    memcpy(&icc[12], "mntr", 4);  /* display device profile */
    if (cs->model == kCGColorSpaceModelMonochrome) memcpy(&icc[16], "GRAY", 4);
    else if (cs->model == kCGColorSpaceModelCMYK)  memcpy(&icc[16], "CMYK", 4);
    else                                           memcpy(&icc[16], "RGB ", 4);
    memcpy(&icc[20], "XYZ ", 4);
    memcpy(&icc[36], "acsp", 4);  /* ICC profile file signature */
    memcpy(&icc[40], "APPL", 4);
    /* Embed space name in creator/reserved area [84..127] for lossless round-trip */
    snprintf((char *)&icc[84], 44, "%s", cs->name);
    return cg_bridge_data_create(icc, sizeof(icc));
}
CG_EXPORT(CGColorSpaceCopyICCData);

CFStringRef CGColorSpaceCopyName(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCopyName", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model == kCGColorSpaceModelIndexed || cs->model == kCGColorSpaceModelPattern) {
        return NULL;
    }
    return cg_bridge_string_create(cs->name);
}
CG_EXPORT(CGColorSpaceCopyName);

CFStringRef CGColorSpaceGetName(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceGetName", "space=%p", (void *)space);
    return CGColorSpaceCopyName(space);
}
CG_EXPORT(CGColorSpaceGetName);

CFPropertyListRef CGColorSpaceCopyPropertyList(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCopyPropertyList", "space=%p", (void *)space);
    return (CFPropertyListRef)CGColorSpaceCopyName(space);
}
CG_EXPORT(CGColorSpaceCopyPropertyList);

CGColorCurveRef CGColorSpaceCreateConversionCurve(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreateConversionCurve", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    CGColorCurveImpl *curve = (CGColorCurveImpl *)cg_obj_alloc(
        sizeof(CGColorCurveImpl), CG_OBJ_COLOR_CURVE, NULL);
    if (!curve) return NULL;
    curve->gamma = cs->gamma;
    return (CGColorCurveRef)curve;
}
CG_EXPORT(CGColorSpaceCreateConversionCurve);

CGColorSpaceRef CGColorSpaceCreateExtended(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreateExtended", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || (cs->model != kCGColorSpaceModelRGB && cs->model != kCGColorSpaceModelMonochrome)) {
        return NULL;
    }
    char ext_name[96];
    if (strstr(cs->name, "Extended")) {
        snprintf(ext_name, sizeof(ext_name), "%s", cs->name);
    } else if (strcmp(cs->family, "DisplayP3") == 0) {
        snprintf(ext_name, sizeof(ext_name), "%s",
                 cs->is_linear ? "kCGColorSpaceExtendedLinearDisplayP3" : "kCGColorSpaceExtendedDisplayP3");
    } else if (strcmp(cs->family, "ITUR_2020") == 0) {
        snprintf(ext_name, sizeof(ext_name), "%s",
                 cs->is_linear ? "kCGColorSpaceExtendedLinearITUR_2020" : "kCGColorSpaceExtendedITUR_2020");
    } else if (cs->model == kCGColorSpaceModelMonochrome) {
        snprintf(ext_name, sizeof(ext_name), "%s",
                 cs->is_linear ? "kCGColorSpaceExtendedLinearGray" : "kCGColorSpaceExtendedGray");
    } else {
        snprintf(ext_name, sizeof(ext_name), "%s",
                 cs->is_linear ? "kCGColorSpaceExtendedLinearSRGB" : "kCGColorSpaceExtendedSRGB");
    }
    CGColorSpaceImpl *ext = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed(ext_name);
    if (ext) ext->is_extended = true;
    return (CGColorSpaceRef)ext;
}
CG_EXPORT(CGColorSpaceCreateExtended);

CGColorSpaceRef CGColorSpaceCreateIndexed(
    CGColorSpaceRef baseSpace,
    size_t lastIndex,
    const unsigned char *colorTable)
{
    cg_stub_log("CGColorSpaceCreateIndexed", "base=%p lastIndex=%zu", (void *)baseSpace, lastIndex);
    if (!baseSpace || lastIndex > 255 || !colorTable) return NULL;
    CGColorSpaceImpl *base = cg_colorspace_get_or_wrap(baseSpace);
    if (!base) return NULL;

    CGColorSpaceImpl *idx = (CGColorSpaceImpl *)cg_obj_alloc(
        sizeof(CGColorSpaceImpl), CG_OBJ_COLOR_SPACE, cg_colorspace_dtor);
    if (!idx) return NULL;
    snprintf(idx->name, sizeof(idx->name), "Indexed");
    snprintf(idx->family, sizeof(idx->family), "Indexed");
    idx->model = kCGColorSpaceModelIndexed;
    idx->num_components = 1;
    idx->gamma = base->gamma;
    idx->base_space = (CGColorSpaceRef)cg_obj_retain(baseSpace);
    idx->table_count = lastIndex + 1;
    size_t byte_len = idx->table_count * base->num_components;
    idx->color_table = (uint8_t *)malloc(byte_len);
    if (!idx->color_table) {
        cg_obj_release(idx);
        return NULL;
    }
    memcpy(idx->color_table, colorTable, byte_len);
    return (CGColorSpaceRef)idx;
}
CG_EXPORT(CGColorSpaceCreateIndexed);

CGColorSpaceRef CGColorSpaceCreateWithICCData(CFTypeRef data) {
    cg_stub_log("CGColorSpaceCreateWithICCData", "data=%p", data);
    if (!data) return NULL;
    size_t len = 0;
    const uint8_t *bytes = cg_bridge_data_get_bytes((CFDataRef)data, &len);
    const char *inferred = "kCGColorSpaceSRGB";
    char embedded[48] = { 0 };
    if (bytes && len >= 128 && memcmp(&bytes[36], "acsp", 4) == 0) {
        if (bytes[84] != 0) {
            memcpy(embedded, &bytes[84], 43);
            embedded[43] = '\0';
            inferred = embedded;
        } else if (memcmp(&bytes[16], "GRAY", 4) == 0) {
            inferred = "kCGColorSpaceGenericGrayGamma2_2";
        } else if (memcmp(&bytes[16], "CMYK", 4) == 0) {
            inferred = "kCGColorSpaceGenericCMYK";
        }
    }
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed(inferred);
    if (cs && bytes && len > 0) {
        cs->icc_bytes = (uint8_t *)malloc(len);
        if (cs->icc_bytes) {
            memcpy(cs->icc_bytes, bytes, len);
            cs->icc_len = len;
        }
    }
    return (CGColorSpaceRef)cs;
}
CG_EXPORT(CGColorSpaceCreateWithICCData);

CGColorSpaceRef CGColorSpaceCreateWithID(uint32_t spaceID) {
    cg_stub_log("CGColorSpaceCreateWithID", "id=%u", spaceID);
    switch (spaceID) {
    case 0:
    case 1:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceSRGB");
    case 2:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceLinearSRGB");
    case 3:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceExtendedSRGB");
    case 4:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceExtendedLinearSRGB");
    case 5:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceDisplayP3");
    case 6:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceExtendedDisplayP3");
    case 7:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceLinearDisplayP3");
    case 8:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceGenericGrayGamma2_2");
    case 9:  return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceGenericCMYK");
    case 10: return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_2020");
    case 11: return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_2100_PQ");
    case 12: return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_2100_HLG");
    default: return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceSRGB");
    }
}
CG_EXPORT(CGColorSpaceCreateWithID);

CGColorSpaceRef CGColorSpaceCreateWithPropertyList(CFPropertyListRef plist) {
    cg_stub_log("CGColorSpaceCreateWithPropertyList", "plist=%p", plist);
    if (!plist) return NULL;
    char buf[96] = { 0 };
    const char *name = cg_bridge_string_get_cstr((CFStringRef)plist, buf, sizeof(buf));
    return CGAdditionsColorSpaceCreateNamed(name ? name : "kCGColorSpaceSRGB");
}
CG_EXPORT(CGColorSpaceCreateWithPropertyList);

bool CGColorSpaceEqualToColorSpace(CGColorSpaceRef s1, CGColorSpaceRef s2) {
    cg_stub_log("CGColorSpaceEqualToColorSpace", "s1=%p s2=%p", (void *)s1, (void *)s2);
    if (s1 == s2) return s1 != NULL;
    if (!s1 || !s2) return false;
    CGColorSpaceImpl *c1 = cg_colorspace_get_or_wrap(s1);
    CGColorSpaceImpl *c2 = cg_colorspace_get_or_wrap(s2);
    return c1 && c2 && c1->model == c2->model && strcmp(c1->name, c2->name) == 0;
}
CG_EXPORT(CGColorSpaceEqualToColorSpace);

bool CGColorSpaceEqualToColorSpaceIgnoringRange(CGColorSpaceRef s1, CGColorSpaceRef s2) {
    cg_stub_log("CGColorSpaceEqualToColorSpaceIgnoringRange", "s1=%p s2=%p", (void *)s1, (void *)s2);
    if (s1 == s2) return s1 != NULL;
    if (!s1 || !s2) return false;
    CGColorSpaceImpl *c1 = cg_colorspace_get_or_wrap(s1);
    CGColorSpaceImpl *c2 = cg_colorspace_get_or_wrap(s2);
    if (!c1 || !c2) return false;
    return c1->model == c2->model &&
           c1->is_linear == c2->is_linear &&
           c1->is_hlg == c2->is_hlg &&
           c1->is_pq == c2->is_pq &&
           strcmp(c1->family, c2->family) == 0;
}
CG_EXPORT(CGColorSpaceEqualToColorSpaceIgnoringRange);

CGColorSpaceRef CGColorSpaceGetAlternateColorSpace(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceGetAlternateColorSpace", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    return cs->alt_space ? cs->alt_space : cs->base_space;
}
CG_EXPORT(CGColorSpaceGetAlternateColorSpace);

CGColorSpaceRef CGColorSpaceGetBaseColorSpace(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceGetBaseColorSpace", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->base_space : NULL;
}
CG_EXPORT(CGColorSpaceGetBaseColorSpace);

size_t CGColorSpaceGetColorTableCount(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceGetColorTableCount", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model != kCGColorSpaceModelIndexed) return 0;
    return cs->table_count;
}
CG_EXPORT(CGColorSpaceGetColorTableCount);

void CGColorSpaceGetColorTable(CGColorSpaceRef space, uint8_t *table) {
    cg_stub_log("CGColorSpaceGetColorTable", "space=%p table=%p", (void *)space, (void *)table);
    if (!table) return;
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model != kCGColorSpaceModelIndexed || !cs->color_table) return;
    CGColorSpaceImpl *base = cg_colorspace_get_or_wrap(cs->base_space);
    size_t bpp = base ? base->num_components : 3;
    memcpy(table, cs->color_table, cs->table_count * bpp);
}
CG_EXPORT(CGColorSpaceGetColorTable);

CGColorSpaceModel CGColorSpaceGetProcessColorModel(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceGetProcessColorModel", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return kCGColorSpaceModelUnknown;
    if (cs->model == kCGColorSpaceModelIndexed && cs->base_space) {
        CGColorSpaceImpl *b = cg_colorspace_get_or_wrap(cs->base_space);
        return b ? b->model : kCGColorSpaceModelRGB;
    }
    return cs->model;
}
CG_EXPORT(CGColorSpaceGetProcessColorModel);

bool CGColorSpaceIsHDR(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsHDR", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->is_hdr : false;
}
CG_EXPORT(CGColorSpaceIsHDR);

bool CGColorSpaceIsHLGBased(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsHLGBased", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->is_hlg : false;
}
CG_EXPORT(CGColorSpaceIsHLGBased);

bool CGColorSpaceIsPQBased(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsPQBased", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->is_pq : false;
}
CG_EXPORT(CGColorSpaceIsPQBased);

bool CGColorSpaceIsWideGamutRGB(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsWideGamutRGB", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? (cs->model == kCGColorSpaceModelRGB && cs->is_wide_gamut) : false;
}
CG_EXPORT(CGColorSpaceIsWideGamutRGB);

bool CGColorSpaceUsesExtendedRange(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceUsesExtendedRange", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? cs->is_extended : false;
}
CG_EXPORT(CGColorSpaceUsesExtendedRange);

bool CGColorSpaceSupportsOutput(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceSupportsOutput", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return false;
    return cs->model == kCGColorSpaceModelRGB ||
           cs->model == kCGColorSpaceModelMonochrome ||
           cs->model == kCGColorSpaceModelCMYK;
}
CG_EXPORT(CGColorSpaceSupportsOutput);

bool CGColorSpaceIsICCCompatible(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsICCCompatible", "space=%p", (void *)space);
    return CGColorSpaceSupportsOutput(space);
}
CG_EXPORT(CGColorSpaceIsICCCompatible);

CGColorConversionInfoRef CGColorConversionInfoCreateWithOptions(
    CGColorSpaceRef src, CGColorSpaceRef dst, CFDictionaryRef options)
{
    (void)options;
    cg_stub_log("CGColorConversionInfoCreateWithOptions", "src=%p dst=%p opts=%p",
                (void *)src, (void *)dst, (const void *)options);
    return CGColorConversionInfoCreate(src, dst);
}
CG_EXPORT(CGColorConversionInfoCreateWithOptions);

CGColorRef CGColorSpaceCopyDefaultColor(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCopyDefaultColor", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    CGFloat comps[8] = { 0, 0, 0, 0, 0, 0, 0, 0 };
    comps[cs->num_components] = 1.0; /* opaque alpha */
    return CGAdditionsColorCreate(space, comps);
}
CG_EXPORT(CGColorSpaceCopyDefaultColor);

bool CGColorSpaceIsLabBased(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceIsLabBased", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? (cs->model == kCGColorSpaceModelLab) : false;
}
CG_EXPORT(CGColorSpaceIsLabBased);

bool CGColorSpaceUsesITUR_2100TF(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceUsesITUR_2100TF", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? (cs->is_hlg || cs->is_pq) : false;
}
CG_EXPORT(CGColorSpaceUsesITUR_2100TF);

CGColorSpaceRef CGColorSpaceCreateLinearized(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreateLinearized", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || (cs->model != kCGColorSpaceModelRGB && cs->model != kCGColorSpaceModelMonochrome)) {
        return NULL;
    }
    if (strcmp(cs->family, "DisplayP3") == 0) {
        return CGAdditionsColorSpaceCreateNamed(
            cs->is_extended ? "kCGColorSpaceExtendedLinearDisplayP3" : "kCGColorSpaceLinearDisplayP3");
    }
    if (strcmp(cs->family, "ITUR_2020") == 0) {
        return CGAdditionsColorSpaceCreateNamed(
            cs->is_extended ? "kCGColorSpaceExtendedLinearITUR_2020" : "kCGColorSpaceLinearITUR_2020");
    }
    if (cs->model == kCGColorSpaceModelMonochrome) {
        return CGAdditionsColorSpaceCreateNamed(
            cs->is_extended ? "kCGColorSpaceExtendedLinearGray" : "kCGColorSpaceLinearGray");
    }
    return CGAdditionsColorSpaceCreateNamed(
        cs->is_extended ? "kCGColorSpaceExtendedLinearSRGB" : "kCGColorSpaceLinearSRGB");
}
CG_EXPORT(CGColorSpaceCreateLinearized);

CGColorSpaceRef CGColorSpaceCreateExtendedLinearized(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreateExtendedLinearized", "space=%p", (void *)space);
    CGColorSpaceRef lin = CGColorSpaceCreateLinearized(space);
    if (!lin) return NULL;
    CGColorSpaceRef ext = CGColorSpaceCreateExtended(lin);
    cg_obj_release(lin);
    return ext;
}
CG_EXPORT(CGColorSpaceCreateExtendedLinearized);

CGColorSpaceRef CGColorSpaceCreateHLGBased(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreateHLGBased", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model != kCGColorSpaceModelRGB) return NULL;
    if (strcmp(cs->family, "DisplayP3") == 0) {
        return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceDisplayP3_HLG");
    }
    if (strcmp(cs->family, "ITUR_709") == 0) {
        return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_709_HLG");
    }
    return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_2100_HLG");
}
CG_EXPORT(CGColorSpaceCreateHLGBased);

CGColorSpaceRef CGColorSpaceCreatePQBased(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCreatePQBased", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model != kCGColorSpaceModelRGB) return NULL;
    if (strcmp(cs->family, "DisplayP3") == 0) {
        return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceDisplayP3_PQ");
    }
    if (strcmp(cs->family, "ITUR_709") == 0) {
        return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_709_PQ");
    }
    return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceITUR_2100_PQ");
}
CG_EXPORT(CGColorSpaceCreatePQBased);

CGColorSpaceRef CGColorSpaceClone(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceClone", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;
    if (cs->model == kCGColorSpaceModelIndexed && cs->base_space && cs->color_table && cs->table_count > 0) {
        return CGColorSpaceCreateIndexed(cs->base_space, cs->table_count - 1, cs->color_table);
    }
    return CGAdditionsColorSpaceCreateNamed(cs->name);
}
CG_EXPORT(CGColorSpaceClone);

CFDictionaryRef CGColorSpaceCopyFlexGTCInfo(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceCopyFlexGTCInfo", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || !cs->is_hdr) return NULL;
    const char *keys[1] = { "Headroom" };
    const void *vals[1] = { (const void *)4 };
    return cg_bridge_dict_create_simple(keys, vals, 1);
}
CG_EXPORT(CGColorSpaceCopyFlexGTCInfo);

CGColorRef CGColorCreateWithContentHeadroom(
    float headroom, CGColorSpaceRef space,
    CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha)
{
    cg_stub_log("CGColorCreateWithContentHeadroom", "headroom=%g space=%p rgba=(%g,%g,%g,%g)",
                headroom, (void *)space, red, green, blue, alpha);
    if (!space || headroom < 1.0f) return NULL;
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs || cs->model != kCGColorSpaceModelRGB) return NULL;
    CGFloat comps[4] = { red, green, blue, alpha };
    CGColorRef col = CGAdditionsColorCreate(space, comps);
    if (col) {
        ((CGColorImpl *)col)->content_headroom = headroom;
    }
    return col;
}
CG_EXPORT(CGColorCreateWithContentHeadroom);

float CGColorGetContentHeadroom(CGColorRef color) {
    cg_stub_log("CGColorGetContentHeadroom", "color=%p", (void *)color);
    CGColorImpl *c = cg_color_get_or_wrap(color);
    if (!c) return 0.0f;
    return c->content_headroom >= 1.0f ? c->content_headroom : 1.0f;
}
CG_EXPORT(CGColorGetContentHeadroom);

float CGColorCurveGetGamma(CGColorCurveRef curve) {
    cg_stub_log("CGColorCurveGetGamma", "curve=%p", (void *)curve);
    if (cg_obj_is_kind(curve, CG_OBJ_COLOR_CURVE)) {
        return ((const CGColorCurveImpl *)curve)->gamma;
    }
    return curve ? 2.2f : 1.0f;
}
CG_EXPORT(CGColorCurveGetGamma);

void CGColorCurveRelease(CGColorCurveRef curve) {
    cg_stub_log("CGColorCurveRelease", "curve=%p", (void *)curve);
    cg_obj_release(curve);
}
CG_EXPORT(CGColorCurveRelease);

bool CGColorMatrixGetMatrix(CGColorMatrixRef matrixObj, float outMatrix[9]) {
    cg_stub_log("CGColorMatrixGetMatrix", "obj=%p", (void *)matrixObj);
    if (!outMatrix) return false;
    if (cg_obj_is_kind(matrixObj, CG_OBJ_COLOR_MATRIX)) {
        memcpy(outMatrix, ((const CGColorMatrixImpl *)matrixObj)->m, 9 * sizeof(float));
        return true;
    }
    /* Plausible 3x3 identity XYZ/RGB matrix */
    static const float s_ident[9] = {
        1.0f, 0.0f, 0.0f,
        0.0f, 1.0f, 0.0f,
        0.0f, 0.0f, 1.0f
    };
    memcpy(outMatrix, s_ident, sizeof(s_ident));
    return matrixObj != NULL;
}
CG_EXPORT(CGColorMatrixGetMatrix);

CGFunctionRef CGColorTRCGetFunction(CGColorTRCRef trc) {
    cg_stub_log("CGColorTRCGetFunction", "trc=%p", (void *)trc);
    if (cg_obj_is_kind(trc, CG_OBJ_COLOR_TRC)) {
        return ((const CGColorTRCImpl *)trc)->fn;
    }
    return trc ? CGAdditionsFunctionCreateLinear(1.0, 0.0, true) : NULL;
}
CG_EXPORT(CGColorTRCGetFunction);

uint32_t CGColorTRCGetGammaID(CGColorTRCRef trc) {
    cg_stub_log("CGColorTRCGetGammaID", "trc=%p", (void *)trc);
    if (cg_obj_is_kind(trc, CG_OBJ_COLOR_TRC)) {
        return ((const CGColorTRCImpl *)trc)->gamma_id;
    }
    return trc ? 1U /* sRGB parametric TRC */ : 0U;
}
CG_EXPORT(CGColorTRCGetGammaID);

CGColorConversionInfoRef CGColorConversionInfoCreate(CGColorSpaceRef src, CGColorSpaceRef dst) {
    cg_stub_log("CGColorConversionInfoCreate", "src=%p dst=%p", (void *)src, (void *)dst);
    if (!src || !dst) return NULL;
    CGColorConvInfoImpl *ci = (CGColorConvInfoImpl *)cg_obj_alloc(
        sizeof(CGColorConvInfoImpl), CG_OBJ_COLOR_CONV_INFO, cg_conv_dtor);
    if (!ci) return NULL;
    ci->src = (CGColorSpaceRef)cg_obj_retain(src);
    ci->dst = (CGColorSpaceRef)cg_obj_retain(dst);
    return (CGColorConversionInfoRef)ci;
}
CG_EXPORT(CGColorConversionInfoCreate);

CGColorConversionInfoRef CGColorConversionInfoCreateFromList(CFDictionaryRef options, ...) {
    cg_stub_log("CGColorConversionInfoCreateFromList", "options=%p", (void *)options);
    va_list ap;
    va_start(ap, options);
    CGColorSpaceRef first_space = va_arg(ap, CGColorSpaceRef);
    va_end(ap);
    if (!first_space) first_space = cg_colorspace_srgb_singleton();
    return CGColorConversionInfoCreate(first_space, cg_colorspace_srgb_singleton());
}
CG_EXPORT(CGColorConversionInfoCreateFromList);

bool CGColorConversionInfoIterateFunctionsWithCallbacks(
    CGColorConversionInfoRef info,
    void *callbacks,
    void *userInfo)
{
    (void)callbacks;
    (void)userInfo;
    cg_stub_log("CGColorConversionInfoIterateFunctionsWithCallbacks", "info=%p", (void *)info);
    return info != NULL;
}
CG_EXPORT(CGColorConversionInfoIterateFunctionsWithCallbacks);

CGColorTransformRef CGColorTransformCreate(CGColorSpaceRef space, CFDictionaryRef options) {
    (void)options;
    cg_stub_log("CGColorTransformCreate", "space=%p", (void *)space);
    if (!space) return NULL;
    CGColorTransformImpl *xf = (CGColorTransformImpl *)cg_obj_alloc(
        sizeof(CGColorTransformImpl), CG_OBJ_COLOR_TRANSFORM, cg_xform_dtor);
    if (!xf) return NULL;
    xf->dst_space = (CGColorSpaceRef)cg_obj_retain(space);
    return (CGColorTransformRef)xf;
}
CG_EXPORT(CGColorTransformCreate);

void CGColorTransformRelease(CGColorTransformRef transform) {
    cg_stub_log("CGColorTransformRelease", "xf=%p", (void *)transform);
    cg_obj_release(transform);
}
CG_EXPORT(CGColorTransformRelease);

CGColorSpaceRef CGColorTransformGetColorSpace(CGColorTransformRef transform) {
    cg_stub_log("CGColorTransformGetColorSpace", "xf=%p", (void *)transform);
    if (cg_obj_is_kind(transform, CG_OBJ_COLOR_TRANSFORM)) {
        return ((const CGColorTransformImpl *)transform)->dst_space;
    }
    return transform ? cg_colorspace_srgb_singleton() : NULL;
}
CG_EXPORT(CGColorTransformGetColorSpace);

CGColorRef CGColorTransformConvertColor(
    CGColorTransformRef transform,
    CGColorRef color,
    CGColorRenderingIntent intent)
{
    cg_stub_log("CGColorTransformConvertColor", "xf=%p color=%p", (void *)transform, (void *)color);
    CGColorSpaceRef dst = CGColorTransformGetColorSpace(transform);
    if (!dst || !color) return NULL;
    return CGColorCreateCopyByMatchingToColorSpace(dst, intent, color, NULL);
}
CG_EXPORT(CGColorTransformConvertColor);

bool CGColorTransformConvertColorComponents(
    CGColorTransformRef transform,
    CGColorSpaceRef srcSpace,
    CGColorRenderingIntent intent,
    const CGFloat *srcComponents,
    CGFloat *dstComponents)
{
    (void)intent;
    cg_stub_log("CGColorTransformConvertColorComponents", "xf=%p srcSpace=%p",
                (void *)transform, (void *)srcSpace);
    if (!transform || !srcSpace || !srcComponents || !dstComponents) return false;
    CGColorSpaceRef dstSpace = CGColorTransformGetColorSpace(transform);
    CGColorSpaceImpl *src_cs = cg_colorspace_get_or_wrap(srcSpace);
    CGColorSpaceImpl *dst_cs = cg_colorspace_get_or_wrap(dstSpace);
    if (!src_cs || !dst_cs) return false;
    cg_convert_components_impl(src_cs, dst_cs, srcComponents, dstComponents);
    return true;
}
CG_EXPORT(CGColorTransformConvertColorComponents);

bool CGColorTransformConvertData(
    CGColorTransformRef transform,
    size_t width,
    size_t height,
    void *dstData,
    size_t dstBpc,
    size_t dstBpr,
    CGBitmapInfo dstInfo,
    const void *srcData,
    size_t srcBpc,
    size_t srcBpr,
    CGBitmapInfo srcInfo,
    CGColorSpaceRef srcSpace,
    CGColorRenderingIntent intent)
{
    (void)dstInfo;
    (void)srcInfo;
    cg_stub_log("CGColorTransformConvertData", "w=%zu h=%zu srcBpc=%zu dstBpc=%zu",
                width, height, srcBpc, dstBpc);
    if (!transform || !dstData || !srcData || !srcSpace || width == 0 || height == 0) {
        return false;
    }
    CGColorSpaceImpl *src_cs = cg_colorspace_get_or_wrap(srcSpace);
    CGColorSpaceImpl *dst_cs = cg_colorspace_get_or_wrap(CGColorTransformGetColorSpace(transform));
    if (!src_cs || !dst_cs) return false;

    size_t src_ch = src_cs->num_components;
    size_t dst_ch = dst_cs->num_components;

    for (size_t y = 0; y < height; ++y) {
        const uint8_t *srow = (const uint8_t *)srcData + y * srcBpr;
        uint8_t *drow = (uint8_t *)dstData + y * dstBpr;
        for (size_t x = 0; x < width; ++x) {
            CGFloat sc[8] = { 0 };
            CGFloat dc[8] = { 0 };
            if (srcBpc == 32) {
                const float *sf = (const float *)srow + x * src_ch;
                for (size_t c = 0; c < src_ch; ++c) sc[c] = sf[c];
            } else {
                const uint8_t *sb = srow + x * src_ch;
                for (size_t c = 0; c < src_ch; ++c) sc[c] = (CGFloat)sb[c] / 255.0;
            }
            CGColorTransformConvertColorComponents(transform, srcSpace, intent, sc, dc);
            if (dstBpc == 32) {
                float *df = (float *)drow + x * dst_ch;
                for (size_t c = 0; c < dst_ch; ++c) df[c] = (float)dc[c];
            } else {
                uint8_t *db = drow + x * dst_ch;
                for (size_t c = 0; c < dst_ch; ++c) {
                    CGFloat v = dc[c] < 0.0 ? 0.0 : (dc[c] > 1.0 ? 1.0 : dc[c]);
                    db[c] = (uint8_t)lrint(v * 255.0);
                }
            }
        }
    }
    return true;
}
CG_EXPORT(CGColorTransformConvertData);

/* ============================================================================
 * 7. CGFunction Evaluation (2 Xcode 27.2 Symbols + TRC Helper)
 * ============================================================================ */

typedef struct CGFunctionImpl {
    CGObjectHeader hdr;
    CGFloat        scale;
    CGFloat        bias;
    bool           is_identity;
} CGFunctionImpl;

CGFunctionRef CGAdditionsFunctionCreateLinear(CGFloat scale, CGFloat bias, bool isIdentity) {
    CGFunctionImpl *fn = (CGFunctionImpl *)cg_obj_alloc(sizeof(CGFunctionImpl), CG_OBJ_FUNCTION, NULL);
    if (!fn) return NULL;
    fn->scale = scale;
    fn->bias = bias;
    fn->is_identity = isIdentity;
    return (CGFunctionRef)fn;
}

void CGFunctionEvaluate(CGFunctionRef fn, const CGFloat *inVals, CGFloat *outVals) {
    cg_stub_log("CGFunctionEvaluate", "fn=%p", (void *)fn);
    if (!inVals || !outVals) return;
    if (cg_obj_is_kind(fn, CG_OBJ_FUNCTION)) {
        const CGFunctionImpl *f = (const CGFunctionImpl *)fn;
        outVals[0] = f->is_identity ? inVals[0] : (inVals[0] * f->scale + f->bias);
        return;
    }
    outVals[0] = inVals[0];
}
CG_EXPORT(CGFunctionEvaluate);

bool CGFunctionIsIdentity(CGFunctionRef fn) {
    cg_stub_log("CGFunctionIsIdentity", "fn=%p", (void *)fn);
    if (cg_obj_is_kind(fn, CG_OBJ_FUNCTION)) {
        return ((const CGFunctionImpl *)fn)->is_identity;
    }
    return fn != NULL;
}
CG_EXPORT(CGFunctionIsIdentity);

/* ============================================================================
 * 8. Shared Path & Image Core Allocators (Used Across Subsystems)
 * ============================================================================ */

static void cg_path_dtor(void *p) {
    CGPathImpl *path = (CGPathImpl *)p;
    free(path->cmds);
}

CGMutablePathRef cg_path_create_empty(void) {
    return (CGMutablePathRef)cg_obj_alloc(sizeof(CGPathImpl), CG_OBJ_PATH, cg_path_dtor);
}

CGMutablePathRef CGAdditionsPathCreateMutable(void) {
    return cg_path_create_empty();
}

size_t CGAdditionsPathGetElementCount(CGPathRef path) {
    if (cg_obj_is_kind(path, CG_OBJ_PATH)) {
        return ((const CGPathImpl *)path)->count;
    }
    return 0;
}

void cg_path_append_cmd(CGPathImpl *p, CGPathElementType type, const CGPoint *pts, size_t npts) {
    if (!p) return;
    if (p->count >= p->capacity) {
        size_t new_cap = p->capacity ? p->capacity * 2 : 16;
        CGPathCmd *nc = (CGPathCmd *)realloc(p->cmds, new_cap * sizeof(CGPathCmd));
        if (!nc) return;
        p->cmds = nc;
        p->capacity = new_cap;
    }
    CGPathCmd *cmd = &p->cmds[p->count++];
    memset(cmd, 0, sizeof(*cmd));
    cmd->type = type;
    for (size_t i = 0; i < npts && i < 3; ++i) {
        cmd->pts[i] = pts[i];
    }
    if (npts > 0) {
        p->current_pt = pts[npts - 1];
        p->has_current = true;
    }
}

CGPathImpl *cg_path_get_or_wrap(CGPathRef path) {
    if (cg_obj_is_kind(path, CG_OBJ_PATH)) {
        return (CGPathImpl *)path;
    }
    return NULL;
}

static void cg_image_dtor(void *p) {
    CGImageImpl *im = (CGImageImpl *)p;
    if (im->owns_pixels) free(im->pixels);
    if (im->space) cg_obj_release(im->space);
    if (im->mask_image) cg_obj_release(im->mask_image);
    if (im->provider) cg_obj_release(im->provider);
    for (size_t i = 0; i < im->prop_count; ++i) {
        if (im->prop_vals[i]) cg_obj_release((void *)im->prop_vals[i]);
    }
}

CGImageRef cg_image_create_rgba8(size_t width, size_t height, CGColorSpaceRef space) {
    if (width == 0) width = 1;
    if (height == 0) height = 1;
    CGImageImpl *im = (CGImageImpl *)cg_obj_alloc(sizeof(CGImageImpl), CG_OBJ_IMAGE, cg_image_dtor);
    if (!im) return NULL;
    im->width = width;
    im->height = height;
    im->bpc = 8;
    im->bpp = 32;
    im->bpr = CGBitmapGetAlignedBytesPerRow(width * 4);
    im->bitmap_info = (CGBitmapInfo)kCGImageAlphaPremultipliedLast | (CGBitmapInfo)kCGBitmapByteOrder32Big;
    im->space = space ? (CGColorSpaceRef)cg_obj_retain(space) : cg_colorspace_srgb_singleton();
    im->pixels = (uint8_t *)calloc(height, im->bpr);
    im->owns_pixels = true;
    im->content_headroom = 1.0f;
    im->avg_light_level = 100.0f;
    snprintf(im->ut_type, sizeof(im->ut_type), "public.png");
    return (CGImageRef)im;
}

CGImageRef CGAdditionsImageCreate(size_t width, size_t height, CGBitmapInfo bitmapInfo, CGColorSpaceRef space) {
    CGImageRef ref = cg_image_create_rgba8(width, height, space);
    if (ref) ((CGImageImpl *)ref)->bitmap_info = bitmapInfo;
    return ref;
}

CGImageImpl *cg_image_get_or_wrap(CGImageRef image) {
    if (cg_obj_is_kind(image, CG_OBJ_IMAGE)) {
        return (CGImageImpl *)image;
    }
    return NULL;
}

