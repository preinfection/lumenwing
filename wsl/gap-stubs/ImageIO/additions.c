#define _GNU_SOURCE
#include "imageio_additions.h"

#include <ctype.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ==========================================================================
 * 1. Logging & Telemetry
 * ========================================================================== */

static uint64_t g_logged_calls = 0;
static int g_log_mode = -1; /* -1 = uninitialized, 0 = quiet, 1 = stderr */

static void iio_log(const char *func, const char *fmt, ...) {
    __atomic_add_fetch(&g_logged_calls, 1, __ATOMIC_RELAXED);
    int mode = __atomic_load_n(&g_log_mode, __ATOMIC_RELAXED);
    if (mode < 0) {
        const char *env = getenv("LUMENWING_IMAGEIO_LOG");
        mode = (env && strcmp(env, "0") == 0) ? 0 : 1;
        __atomic_store_n(&g_log_mode, mode, __ATOMIC_RELAXED);
    }
    if (!mode) {
        return;
    }
    char msg[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(msg, sizeof(msg), fmt, ap);
    va_end(ap);
    fprintf(stderr, "[ImageIO-stub] %s(%s)\n", func, msg);
}

uint64_t iio_get_logged_call_count(void) {
    return __atomic_load_n(&g_logged_calls, __ATOMIC_RELAXED);
}

void iio_reset_logged_call_count(void) {
    __atomic_store_n(&g_logged_calls, 0, __ATOMIC_RELAXED);
}

/* ==========================================================================
 * 2. Darling / CoreFoundation Constant String ABI & Dual-Mode CF Layer
 * ==========================================================================
 * Matches Darling's CF_CONST_STRING layout in CoreFoundation/CFInternal.h:
 *   struct { uintptr_t isa; uint8_t info[4]; uint32_t rc; const char *ptr; uint32_t len; }
 * On standalone Linux (no CoreFoundation loaded), `isa` is NULL and `_cfinfo`
 * carries {0xc8, 0x07, 0x00, 0x00}. When loaded inside Darling, our constructor
 * patches `isa` to `__CFConstantStringClassReference` so CF/ObjC treat every
 * exported constant as a genuine `NSString *` / `CFStringRef`.
 */

struct IIOCFConstString {
    uintptr_t cfisa;
    uint8_t cfinfo[4];
    uint32_t rc;
    const char *ptr;
    uint32_t length;
    uint32_t pad;
};

#define IIO_CONST_MAGIC_B0 0xc8
#define IIO_CONST_MAGIC_B1 0x07

#define DEFINE_IIO_CONST_STR(sym, literal)                                       \
    static struct IIOCFConstString __iio_const_##sym = {                         \
        0, {IIO_CONST_MAGIC_B0, IIO_CONST_MAGIC_B1, 0x00, 0x00}, 0,              \
        (literal), (uint32_t)(sizeof(literal) - 1), 0                            \
    };                                                                           \
    const CFStringRef sym = (CFStringRef)&__iio_const_##sym

/* Internal tagged heap objects used when CoreFoundation is not in-process
 * (and also understood seamlessly by all ImageIO stub functions). */
#define IIO_OBJ_MAGIC 0x49494F30u /* "IIO0" */

typedef enum IIOObjKind {
    IIO_KIND_STRING        = 1,
    IIO_KIND_DATA          = 2,
    IIO_KIND_NUMBER        = 3,
    IIO_KIND_ARRAY         = 4,
    IIO_KIND_DICT          = 5,
    IIO_KIND_IMAGE         = 6,
    IIO_KIND_COLORSPECE    = 7,
    IIO_KIND_SOURCE        = 8,
    IIO_KIND_DESTINATION   = 9,
    IIO_KIND_METADATA      = 10,
    IIO_KIND_META_TAG      = 11,
    IIO_KIND_META_PROP     = 12,
    IIO_KIND_META_VAL      = 13
} IIOObjKind;

typedef struct IIOHeader {
    uint32_t magic;
    uint32_t kind;
    int32_t refcount;
    uint32_t flags;
} IIOHeader;

typedef struct IIOString {
    IIOHeader hdr;
    size_t len;
    char *utf8;
} IIOString;

typedef struct IIOData {
    IIOHeader hdr;
    bool mutable_data;
    size_t len;
    size_t cap;
    uint8_t *bytes;
} IIOData;

typedef struct IIONumber {
    IIOHeader hdr;
    int64_t val;
} IIONumber;

typedef struct IIOArray {
    IIOHeader hdr;
    size_t count;
    CFTypeRef *items;
} IIOArray;

typedef struct IIODict {
    IIOHeader hdr;
    size_t count;
    CFStringRef *keys;
    CFTypeRef *values;
} IIODict;

typedef struct IIOImage {
    IIOHeader hdr;
    size_t width;
    size_t height;
    bool inside_srgb;
    bool has_hdr_gain_map;
} IIOImage;

typedef struct IIOColorSpace {
    IIOHeader hdr;
    char name[64];
} IIOColorSpace;

typedef struct IIOSource {
    IIOHeader hdr;
    uint8_t *bytes;
    size_t len;
    char uti[64];
} IIOSource;

typedef struct IIODestination {
    IIOHeader hdr;
    CFMutableDataRef sink;
    char uti[64];
} IIODestination;

typedef struct IIONamespaceEntry {
    char prefix[64];
    char xmlns[256];
} IIONamespaceEntry;

struct CGImageMetadataTag {
    IIOHeader hdr;
    CFStringRef xmlns;
    CFStringRef prefix;
    CFStringRef name;
    CGImageMetadataType type;
    CFTypeRef value;
};

typedef struct IIOTagSlot {
    char path[256];
    CGImageMetadataTagRef tag;
} IIOTagSlot;

struct CGImageMetadata {
    IIOHeader hdr;
    bool is_mutable;
    size_t ns_count;
    size_t ns_cap;
    IIONamespaceEntry *namespaces;
    size_t tag_count;
    size_t tag_cap;
    IIOTagSlot *tags;
};

struct CGImageMetadataProperty {
    IIOHeader hdr;
    CFStringRef schema;
    CFStringRef name;
    CFTypeRef value;
};

struct CGImageMetadataValue {
    IIOHeader hdr;
    CFTypeRef value;
    CFStringRef namespace_uri;
    CFStringRef prefix;
};

/* Auxiliary data store keyed by (container ptr, index, auxType) */
typedef struct IIOAuxRecord {
    const void *owner;
    size_t index;
    char aux_type[128];
    CFDictionaryRef dict;
} IIOAuxRecord;

static pthread_mutex_t g_aux_lock = PTHREAD_MUTEX_INITIALIZER;
static IIOAuxRecord g_aux_records[128];
static size_t g_aux_count = 0;

/* Optional dynamic CoreFoundation bridge when running inside Darling */
typedef const char *(*pfn_CFStringGetCStringPtr)(CFStringRef, uint32_t);
typedef bool (*pfn_CFStringGetCString)(CFStringRef, char *, long, uint32_t);
typedef CFTypeRef (*pfn_CFRetain)(CFTypeRef);
typedef void (*pfn_CFRelease)(CFTypeRef);

static pfn_CFStringGetCStringPtr g_cf_str_ptr = NULL;
static pfn_CFStringGetCString g_cf_str_get = NULL;
static pfn_CFRetain g_cf_retain = NULL;
static pfn_CFRelease g_cf_release = NULL;

static bool iio_is_const_str(CFTypeRef p) {
    if (!p) return false;
    const struct IIOCFConstString *cs = (const struct IIOCFConstString *)p;
    return cs->cfinfo[0] == IIO_CONST_MAGIC_B0 &&
           cs->cfinfo[1] == IIO_CONST_MAGIC_B1 &&
           cs->ptr != NULL &&
           cs->length < (1u << 20);
}

static bool iio_is_heap_obj(CFTypeRef p, IIOObjKind want_kind) {
    if (!p || iio_is_const_str(p)) return false;
    const IIOHeader *h = (const IIOHeader *)p;
    if (h->magic != IIO_OBJ_MAGIC) return false;
    return want_kind == 0 || h->kind == (uint32_t)want_kind;
}

static void *iio_alloc_obj(size_t sz, IIOObjKind kind) {
    IIOHeader *h = (IIOHeader *)calloc(1, sz);
    if (!h) return NULL;
    h->magic = IIO_OBJ_MAGIC;
    h->kind = (uint32_t)kind;
    h->refcount = 1;
    return h;
}

CFTypeRef iio_cfretain(CFTypeRef obj) {
    if (!obj) return NULL;
    if (iio_is_const_str(obj)) return obj;
    if (iio_is_heap_obj(obj, 0)) {
        IIOHeader *h = (IIOHeader *)obj;
        __atomic_add_fetch(&h->refcount, 1, __ATOMIC_RELAXED);
        return obj;
    }
    if (g_cf_retain) return g_cf_retain(obj);
    return obj;
}

void iio_cfrelease(CFTypeRef obj) {
    if (!obj || iio_is_const_str(obj)) return;
    if (!iio_is_heap_obj(obj, 0)) {
        if (g_cf_release) g_cf_release(obj);
        return;
    }
    IIOHeader *h = (IIOHeader *)obj;
    if (__atomic_sub_fetch(&h->refcount, 1, __ATOMIC_ACQ_REL) > 0) {
        return;
    }
    switch ((IIOObjKind)h->kind) {
        case IIO_KIND_STRING:
            free(((IIOString *)obj)->utf8);
            break;
        case IIO_KIND_DATA:
            free(((IIOData *)obj)->bytes);
            break;
        case IIO_KIND_ARRAY: {
            IIOArray *a = (IIOArray *)obj;
            for (size_t i = 0; i < a->count; i++) iio_cfrelease(a->items[i]);
            free(a->items);
            break;
        }
        case IIO_KIND_DICT: {
            IIODict *d = (IIODict *)obj;
            for (size_t i = 0; i < d->count; i++) {
                iio_cfrelease(d->keys[i]);
                iio_cfrelease(d->values[i]);
            }
            free(d->keys);
            free(d->values);
            break;
        }
        case IIO_KIND_SOURCE:
            free(((IIOSource *)obj)->bytes);
            break;
        case IIO_KIND_DESTINATION:
            iio_cfrelease(((IIODestination *)obj)->sink);
            break;
        case IIO_KIND_METADATA: {
            CGMutableImageMetadataRef m = (CGMutableImageMetadataRef)obj;
            free(m->namespaces);
            for (size_t i = 0; i < m->tag_count; i++) {
                iio_cfrelease(m->tags[i].tag);
            }
            free(m->tags);
            break;
        }
        case IIO_KIND_META_TAG: {
            CGImageMetadataTagRef t = (CGImageMetadataTagRef)obj;
            iio_cfrelease(t->xmlns);
            iio_cfrelease(t->prefix);
            iio_cfrelease(t->name);
            iio_cfrelease(t->value);
            break;
        }
        case IIO_KIND_META_PROP: {
            CGImageMetadataPropertyRef p = (CGImageMetadataPropertyRef)obj;
            iio_cfrelease(p->schema);
            iio_cfrelease(p->name);
            iio_cfrelease(p->value);
            break;
        }
        case IIO_KIND_META_VAL: {
            CGImageMetadataValueRef v = (CGImageMetadataValueRef)obj;
            iio_cfrelease(v->value);
            iio_cfrelease(v->namespace_uri);
            iio_cfrelease(v->prefix);
            break;
        }
        default:
            break;
    }
    h->magic = 0;
    free((void *)obj);
}

CFStringRef iio_cfstring_create(const char *utf8) {
    if (!utf8) utf8 = "";
    IIOString *s = (IIOString *)iio_alloc_obj(sizeof(IIOString), IIO_KIND_STRING);
    if (!s) return NULL;
    s->len = strlen(utf8);
    s->utf8 = (char *)malloc(s->len + 1);
    if (!s->utf8) {
        free(s);
        return NULL;
    }
    memcpy(s->utf8, utf8, s->len + 1);
    return (CFStringRef)s;
}

const char *iio_cfstring_cstr(CFStringRef str, char *buf, size_t buf_size) {
    if (!str) return NULL;
    if (iio_is_const_str(str)) {
        const struct IIOCFConstString *cs = (const struct IIOCFConstString *)str;
        return cs->ptr;
    }
    if (iio_is_heap_obj(str, IIO_KIND_STRING)) {
        return ((const IIOString *)str)->utf8;
    }
    if (g_cf_str_ptr) {
        const char *p = g_cf_str_ptr(str, 0x08000100u /* kCFStringEncodingUTF8 */);
        if (p) return p;
    }
    if (g_cf_str_get && buf && buf_size > 0) {
        if (g_cf_str_get(str, buf, (long)buf_size, 0x08000100u)) {
            return buf;
        }
    }
    return NULL;
}

static bool iio_cfstring_eq(CFStringRef a, CFStringRef b) {
    if (a == b) return true;
    char ba[256], bb[256];
    const char *sa = iio_cfstring_cstr(a, ba, sizeof(ba));
    const char *sb = iio_cfstring_cstr(b, bb, sizeof(bb));
    if (!sa || !sb) return false;
    return strcmp(sa, sb) == 0;
}

CFDataRef iio_cfdata_create(const uint8_t *bytes, size_t length) {
    IIOData *d = (IIOData *)iio_alloc_obj(sizeof(IIOData), IIO_KIND_DATA);
    if (!d) return NULL;
    d->mutable_data = false;
    d->len = length;
    d->cap = length > 0 ? length : 1;
    d->bytes = (uint8_t *)calloc(1, d->cap);
    if (!d->bytes) {
        free(d);
        return NULL;
    }
    if (bytes && length > 0) memcpy(d->bytes, bytes, length);
    return (CFDataRef)d;
}

CFMutableDataRef iio_cfdata_create_mutable(size_t capacity) {
    IIOData *d = (IIOData *)iio_alloc_obj(sizeof(IIOData), IIO_KIND_DATA);
    if (!d) return NULL;
    d->mutable_data = true;
    d->len = 0;
    d->cap = capacity > 0 ? capacity : 256;
    d->bytes = (uint8_t *)calloc(1, d->cap);
    if (!d->bytes) {
        free(d);
        return NULL;
    }
    return (CFMutableDataRef)d;
}

static bool iio_cfdata_append(CFMutableDataRef mdata, const uint8_t *src, size_t len) {
    if (!iio_is_heap_obj(mdata, IIO_KIND_DATA) || !src) return false;
    IIOData *d = (IIOData *)mdata;
    if (!d->mutable_data) return false;
    if (d->len + len > d->cap) {
        size_t ncap = (d->cap * 2 > d->len + len) ? d->cap * 2 : (d->len + len + 256);
        uint8_t *nb = (uint8_t *)realloc(d->bytes, ncap);
        if (!nb) return false;
        d->bytes = nb;
        d->cap = ncap;
    }
    memcpy(d->bytes + d->len, src, len);
    d->len += len;
    return true;
}

const uint8_t *iio_cfdata_bytes(CFDataRef data) {
    if (iio_is_heap_obj(data, IIO_KIND_DATA)) {
        return ((const IIOData *)data)->bytes;
    }
    return NULL;
}

size_t iio_cfdata_length(CFDataRef data) {
    if (iio_is_heap_obj(data, IIO_KIND_DATA)) {
        return ((const IIOData *)data)->len;
    }
    return 0;
}

CFNumberRef iio_cfnumber_create_int(int64_t value) {
    IIONumber *n = (IIONumber *)iio_alloc_obj(sizeof(IIONumber), IIO_KIND_NUMBER);
    if (!n) return NULL;
    n->val = value;
    return (CFNumberRef)n;
}

bool iio_cfnumber_get_int(CFTypeRef num, int64_t *out_value) {
    if (!num || !out_value) return false;
    if (iio_is_heap_obj(num, IIO_KIND_NUMBER)) {
        *out_value = ((const IIONumber *)num)->val;
        return true;
    }
    if (iio_is_heap_obj(num, IIO_KIND_STRING) || iio_is_const_str(num)) {
        char buf[64];
        const char *s = iio_cfstring_cstr((CFStringRef)num, buf, sizeof(buf));
        if (s && *s) {
            char *endp = NULL;
            long long v = strtoll(s, &endp, 10);
            if (endp && *endp == '\0') {
                *out_value = (int64_t)v;
                return true;
            }
        }
    }
    return false;
}

CFArrayRef iio_cfarray_create(const CFTypeRef *items, size_t count) {
    IIOArray *a = (IIOArray *)iio_alloc_obj(sizeof(IIOArray), IIO_KIND_ARRAY);
    if (!a) return NULL;
    a->count = count;
    if (count > 0) {
        a->items = (CFTypeRef *)calloc(count, sizeof(CFTypeRef));
        if (!a->items) {
            free(a);
            return NULL;
        }
        for (size_t i = 0; i < count; i++) {
            a->items[i] = iio_cfretain(items[i]);
        }
    }
    return (CFArrayRef)a;
}

size_t iio_cfarray_count(CFArrayRef arr) {
    if (iio_is_heap_obj(arr, IIO_KIND_ARRAY)) {
        return ((const IIOArray *)arr)->count;
    }
    return 0;
}

CFTypeRef iio_cfarray_get(CFArrayRef arr, size_t index) {
    if (iio_is_heap_obj(arr, IIO_KIND_ARRAY)) {
        const IIOArray *a = (const IIOArray *)arr;
        if (index < a->count) return a->items[index];
    }
    return NULL;
}

CFDictionaryRef iio_cfdict_create(const CFStringRef *keys, const CFTypeRef *values, size_t count) {
    IIODict *d = (IIODict *)iio_alloc_obj(sizeof(IIODict), IIO_KIND_DICT);
    if (!d) return NULL;
    d->count = count;
    if (count > 0) {
        d->keys = (CFStringRef *)calloc(count, sizeof(CFStringRef));
        d->values = (CFTypeRef *)calloc(count, sizeof(CFTypeRef));
        if (!d->keys || !d->values) {
            free(d->keys);
            free(d->values);
            free(d);
            return NULL;
        }
        for (size_t i = 0; i < count; i++) {
            d->keys[i] = (CFStringRef)iio_cfretain(keys[i]);
            d->values[i] = iio_cfretain(values[i]);
        }
    }
    return (CFDictionaryRef)d;
}

CFTypeRef iio_cfdict_get(CFDictionaryRef dict, CFStringRef key) {
    if (!dict || !key) return NULL;
    if (iio_is_heap_obj(dict, IIO_KIND_DICT)) {
        const IIODict *d = (const IIODict *)dict;
        for (size_t i = 0; i < d->count; i++) {
            if (iio_cfstring_eq(d->keys[i], key)) {
                return d->values[i];
            }
        }
    }
    return NULL;
}

size_t iio_cfdict_count(CFDictionaryRef dict) {
    if (iio_is_heap_obj(dict, IIO_KIND_DICT)) {
        return ((const IIODict *)dict)->count;
    }
    return 0;
}

/* ==========================================================================
 * 3. Standalone Source / Destination / Image Test & Bridge Helpers
 * ========================================================================== */

CGImageSourceRef iio_source_create_with_bytes(const uint8_t *bytes, size_t len, const char *uti_hint) {
    IIOSource *s = (IIOSource *)iio_alloc_obj(sizeof(IIOSource), IIO_KIND_SOURCE);
    if (!s) return NULL;
    if (bytes && len > 0) {
        s->bytes = (uint8_t *)malloc(len);
        if (!s->bytes) {
            free(s);
            return NULL;
        }
        memcpy(s->bytes, bytes, len);
        s->len = len;
    }
    if (uti_hint) {
        snprintf(s->uti, sizeof(s->uti), "%s", uti_hint);
    }
    return (CGImageSourceRef)s;
}

CGImageDestinationRef iio_destination_create_mutable(CFMutableDataRef sink, const char *uti) {
    IIODestination *d = (IIODestination *)iio_alloc_obj(sizeof(IIODestination), IIO_KIND_DESTINATION);
    if (!d) return NULL;
    d->sink = (CFMutableDataRef)iio_cfretain(sink);
    snprintf(d->uti, sizeof(d->uti), "%s", uti ? uti : "public.jpeg");
    return (CGImageDestinationRef)d;
}

CGImageRef iio_image_create_rgba(size_t width, size_t height, bool inside_srgb) {
    if (width == 0 || height == 0) return NULL;
    IIOImage *img = (IIOImage *)iio_alloc_obj(sizeof(IIOImage), IIO_KIND_IMAGE);
    if (!img) return NULL;
    img->width = width;
    img->height = height;
    img->inside_srgb = inside_srgb;
    return (CGImageRef)img;
}

size_t iio_image_get_width(CGImageRef img) {
    if (iio_is_heap_obj(img, IIO_KIND_IMAGE)) return ((const IIOImage *)img)->width;
    return img ? 64 : 0;
}

size_t iio_image_get_height(CGImageRef img) {
    if (iio_is_heap_obj(img, IIO_KIND_IMAGE)) return ((const IIOImage *)img)->height;
    return img ? 64 : 0;
}

/* ==========================================================================
 * 4. 126 Exported ImageIO CFStringRef Property & Option Constants
 * ========================================================================== */

DEFINE_IIO_CONST_STR(kCGDisableMetal, "kCGDisableMetal");
DEFINE_IIO_CONST_STR(kCGFlexRangeAlternateColorSpace, "kCGFlexRangeAlternateColorSpace");
DEFINE_IIO_CONST_STR(kCGFlexRangeBaseIsHDR, "kCGFlexRangeBaseIsHDR");
DEFINE_IIO_CONST_STR(kCGFlexRangeOptions, "kCGFlexRangeOptions");
DEFINE_IIO_CONST_STR(kCGFlexRangeSubsample, "kCGFlexRangeSubsample");
DEFINE_IIO_CONST_STR(kCGFlexRangeUseAlternateColor, "kCGFlexRangeUseAlternateColor");
DEFINE_IIO_CONST_STR(kCGGenerateFlexGTC, "kCGGenerateFlexGTC");

DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataInfoData, "kCGImageAuxiliaryDataInfoData");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataInfoDataDescription, "kCGImageAuxiliaryDataInfoDataDescription");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataInfoMetadata, "kCGImageAuxiliaryDataInfoMetadata");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataInfoPixelBuffer, "kCGImageAuxiliaryDataInfoPixelBuffer");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataRepresentation, "kCGImageAuxiliaryDataRepresentation");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataRepresentationPixelBuffer, "kCGImageAuxiliaryDataRepresentationPixelBuffer");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeDepth, "kCGImageAuxiliaryDataTypeDepth");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeDisparity, "kCGImageAuxiliaryDataTypeDisparity");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeHDRGainMap, "kCGImageAuxiliaryDataTypeHDRGainMap");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeISOGainMap, "kCGImageAuxiliaryDataTypeISOGainMap");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypePortraitEffectsMatte, "kCGImageAuxiliaryDataTypePortraitEffectsMatte");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeSemanticSegmentationGlassesMatte, "kCGImageAuxiliaryDataTypeSemanticSegmentationGlassesMatte");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeSemanticSegmentationHairMatte, "kCGImageAuxiliaryDataTypeSemanticSegmentationHairMatte");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeSemanticSegmentationSkinMatte, "kCGImageAuxiliaryDataTypeSemanticSegmentationSkinMatte");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeSemanticSegmentationSkyMatte, "kCGImageAuxiliaryDataTypeSemanticSegmentationSkyMatte");
DEFINE_IIO_CONST_STR(kCGImageAuxiliaryDataTypeSemanticSegmentationTeethMatte, "kCGImageAuxiliaryDataTypeSemanticSegmentationTeethMatte");

DEFINE_IIO_CONST_STR(kCGImageDestinationEmbedThumbnail, "kCGImageDestinationEmbedThumbnail");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeAlternateColorSpace, "kCGImageDestinationEncodeAlternateColorSpace");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeBaseColorSpace, "kCGImageDestinationEncodeBaseColorSpace");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeGenerateGainMapWithBaseImage, "kCGImageDestinationEncodeGenerateGainMapWithBaseImage");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeIsBaseImage, "kCGImageDestinationEncodeIsBaseImage");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeRequest, "kCGImageDestinationEncodeRequest");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeRequestOptions, "kCGImageDestinationEncodeRequestOptions");
DEFINE_IIO_CONST_STR(kCGImageDestinationEncodeToISOGainmap, "kCGImageDestinationEncodeToISOGainmap");
DEFINE_IIO_CONST_STR(kCGImageDestinationICCProfile, "kCGImageDestinationICCProfile");
DEFINE_IIO_CONST_STR(kCGImageDestinationMetadata, "kCGImageDestinationMetadata");
DEFINE_IIO_CONST_STR(kCGImageDestinationUseHardwareAcceleration, "kCGImageDestinationUseHardwareAcceleration");

DEFINE_IIO_CONST_STR(kCGImageMetadataShouldExcludeGPS, "kCGImageMetadataShouldExcludeGPS");
DEFINE_IIO_CONST_STR(kCGImageMetadataShouldExcludeXMP, "kCGImageMetadataShouldExcludeXMP");

DEFINE_IIO_CONST_STR(kCGImagePropertyBytesPerRow, "BytesPerRow");
DEFINE_IIO_CONST_STR(kCGImagePropertyColorModel, "ColorModel");
DEFINE_IIO_CONST_STR(kCGImagePropertyColorModelGray, "Gray");
DEFINE_IIO_CONST_STR(kCGImagePropertyColorModelRGB, "RGB");
DEFINE_IIO_CONST_STR(kCGImagePropertyDepth, "Depth");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifAuxDictionary, "{ExifAux}");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifAuxROIRegionFocusType, "ROIRegionFocusType");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifAuxROIRegionList, "ROIRegionList");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifAuxROIRegionType, "ROIRegionType");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifCustomRendered, "CustomRendered");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifDateTimeOriginal, "DateTimeOriginal");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifFlash, "Flash");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifFocalLenIn35mmFilm, "FocalLenIn35mmFilm");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifOffsetTimeOriginal, "OffsetTimeOriginal");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifPixelXDimension, "PixelXDimension");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifPixelYDimension, "PixelYDimension");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifSubsecTimeOriginal, "SubsecTimeOriginal");
DEFINE_IIO_CONST_STR(kCGImagePropertyExifUserComment, "UserComment");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupImageDisparityAdjustment, "ImageDisparityAdjustment");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupImageIndexLeft, "ImageIndexLeft");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupImageIndexMonoscopic, "ImageIndexMonoscopic");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupImageIndexRight, "ImageIndexRight");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupImageStereoAggressors, "ImageStereoAggressors");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupMonoscopicImageLocation, "MonoscopicImageLocation");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupType, "GroupType");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroupTypeStereoPair, "GroupTypeStereoPair");
DEFINE_IIO_CONST_STR(kCGImagePropertyGroups, "{Groups}");
DEFINE_IIO_CONST_STR(kCGImagePropertyHEIFDictionary, "{HEIF}");
DEFINE_IIO_CONST_STR(kCGImagePropertyHeight, "Height");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCDateCreated, "DateCreated");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCDictionary, "{IPTC}");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCDigitalCreationDate, "DigitalCreationDate");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCDigitalCreationTime, "DigitalCreationTime");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCKeywords, "Keywords");
DEFINE_IIO_CONST_STR(kCGImagePropertyIPTCTimeCreated, "TimeCreated");
DEFINE_IIO_CONST_STR(kCGImagePropertyIsFloat, "IsFloat");
DEFINE_IIO_CONST_STR(kCGImagePropertyIsIndexed, "IsIndexed");
DEFINE_IIO_CONST_STR(kCGImagePropertyJPEGChromaSubsamplingX, "ChromaSubsamplingX");
DEFINE_IIO_CONST_STR(kCGImagePropertyJPEGChromaSubsamplingY, "ChromaSubsamplingY");
DEFINE_IIO_CONST_STR(kCGImagePropertyJPEGDictionary, "{JPEG}");
DEFINE_IIO_CONST_STR(kCGImagePropertyMakerAppleDictionary, "{MakerApple}");
DEFINE_IIO_CONST_STR(kCGImagePropertyPixelFormat, "PixelFormat");
DEFINE_IIO_CONST_STR(kCGImagePropertyTGACompression, "Compression");
DEFINE_IIO_CONST_STR(kCGImagePropertyTGADictionary, "{TGA}");
DEFINE_IIO_CONST_STR(kCGImagePropertyTIFFCompression, "Compression");
DEFINE_IIO_CONST_STR(kCGImagePropertyTIFFImageDescription, "ImageDescription");
DEFINE_IIO_CONST_STR(kCGImagePropertyTIFFModel, "Model");
DEFINE_IIO_CONST_STR(kCGImagePropertyTIFFTileLength, "TileLength");
DEFINE_IIO_CONST_STR(kCGImagePropertyTIFFTileWidth, "TileWidth");
DEFINE_IIO_CONST_STR(kCGImagePropertyWidth, "Width");

DEFINE_IIO_CONST_STR(kCGImageSourceAddJPEGQualityInformation, "kCGImageSourceAddJPEGQualityInformation");
DEFINE_IIO_CONST_STR(kCGImageSourceCreateUnpremultipliedPNG, "kCGImageSourceCreateUnpremultipliedPNG");
DEFINE_IIO_CONST_STR(kCGImageSourceDecodeRequest, "kCGImageSourceDecodeRequest");
DEFINE_IIO_CONST_STR(kCGImageSourceDecodeRequestOptions, "kCGImageSourceDecodeRequestOptions");
DEFINE_IIO_CONST_STR(kCGImageSourceDecodeToHDR, "kCGImageSourceDecodeToHDR");
DEFINE_IIO_CONST_STR(kCGImageSourceEnableRestrictedDecoding, "kCGImageSourceEnableRestrictedDecoding");
DEFINE_IIO_CONST_STR(kCGImageSourceNoiseTransitionEnabled, "kCGImageSourceNoiseTransitionEnabled");
DEFINE_IIO_CONST_STR(kCGImageSourceRasterizationDPI, "kCGImageSourceRasterizationDPI");
DEFINE_IIO_CONST_STR(kCGImageSourceRawReconstructionDefaults, "kCGImageSourceRawReconstructionDefaults");
DEFINE_IIO_CONST_STR(kCGImageSourceRawReconstructionMethodVersions, "kCGImageSourceRawReconstructionMethodVersions");
DEFINE_IIO_CONST_STR(kCGImageSourceRawReconstructionOptions, "kCGImageSourceRawReconstructionOptions");
DEFINE_IIO_CONST_STR(kCGImageSourceSharpenEnabled, "kCGImageSourceSharpenEnabled");
DEFINE_IIO_CONST_STR(kCGImageSourceShouldCacheImmediately, "kCGImageSourceShouldCacheImmediately");
DEFINE_IIO_CONST_STR(kCGImageSourceShouldExtendRaw, "kCGImageSourceShouldExtendRaw");
DEFINE_IIO_CONST_STR(kCGImageSourceShouldUseMethodVersion, "kCGImageSourceShouldUseMethodVersion");
DEFINE_IIO_CONST_STR(kCGImageSourceSkipMetadata, "kCGImageSourceSkipMetadata");
DEFINE_IIO_CONST_STR(kCGImageSourceSubsampleFactor, "kCGImageSourceSubsampleFactor");
DEFINE_IIO_CONST_STR(kCGImageSourceTypeIdentifierHint, "kCGImageSourceTypeIdentifierHint");
DEFINE_IIO_CONST_STR(kCGImageSourceUseHardwareAcceleration, "kCGImageSourceUseHardwareAcceleration");
DEFINE_IIO_CONST_STR(kCGImageSurfaceFormatRequest, "kCGImageSurfaceFormatRequest");

DEFINE_IIO_CONST_STR(kCGTargetColorSpace, "kCGTargetColorSpace");
DEFINE_IIO_CONST_STR(kCGTargetHeadroom, "kCGTargetHeadroom");
DEFINE_IIO_CONST_STR(kCGTargetPixelFormat, "kCGTargetPixelFormat");
DEFINE_IIO_CONST_STR(kCGTargetYCCMatrix, "kCGTargetYCCMatrix");
DEFINE_IIO_CONST_STR(kCGToneMappingMode, "kCGToneMappingMode");

DEFINE_IIO_CONST_STR(kIIOCameraExtrinsics_Position, "Position");
DEFINE_IIO_CONST_STR(kIIOCameraExtrinsics_Rotation, "Rotation");
DEFINE_IIO_CONST_STR(kIIOCameraModelType_GenericPinhole, "GenericPinhole");
DEFINE_IIO_CONST_STR(kIIOCameraModelType_SimplifiedPinhole, "SimplifiedPinhole");
DEFINE_IIO_CONST_STR(kIIOCameraModel_Intrinsics, "Intrinsics");
DEFINE_IIO_CONST_STR(kIIOCameraModel_ModelType, "ModelType");
DEFINE_IIO_CONST_STR(kIIOMetadata_CameraExtrinsicsKey, "CameraExtrinsics");
DEFINE_IIO_CONST_STR(kIIOMetadata_CameraModelKey, "CameraModel");
DEFINE_IIO_CONST_STR(kIIOMonoscopicImageLocation_Center, "Center");
DEFINE_IIO_CONST_STR(kIIOMonoscopicImageLocation_Left, "Left");
DEFINE_IIO_CONST_STR(kIIOMonoscopicImageLocation_Right, "Right");
DEFINE_IIO_CONST_STR(kIIOMonoscopicImageLocation_Unspecified, "Unspecified");
DEFINE_IIO_CONST_STR(kIIOStereoAggressors_Severity, "Severity");
DEFINE_IIO_CONST_STR(kIIOStereoAggressors_SubTypeURI, "SubTypeURI");
DEFINE_IIO_CONST_STR(kIIOStereoAggressors_Type, "Type");

/* Internal well-known option keys already in Darling (defined privately here for standalone lookups) */
static struct IIOCFConstString g_key_max_pixel_size = {
    0, {IIO_CONST_MAGIC_B0, IIO_CONST_MAGIC_B1, 0, 0}, 0, "kCGImageSourceThumbnailMaxPixelSize", 35, 0
};
static struct IIOCFConstString g_key_file_size = {
    0, {IIO_CONST_MAGIC_B0, IIO_CONST_MAGIC_B1, 0, 0}, 0, "FileSize", 8, 0
};
static struct IIOCFConstString g_key_pixel_width = {
    0, {IIO_CONST_MAGIC_B0, IIO_CONST_MAGIC_B1, 0, 0}, 0, "PixelWidth", 10, 0
};
static struct IIOCFConstString g_key_pixel_height = {
    0, {IIO_CONST_MAGIC_B0, IIO_CONST_MAGIC_B1, 0, 0}, 0, "PixelHeight", 11, 0
};

static struct IIOCFConstString *const g_all_const_strings[] = {
    &__iio_const_kCGDisableMetal,
    &__iio_const_kCGFlexRangeAlternateColorSpace,
    &__iio_const_kCGFlexRangeBaseIsHDR,
    &__iio_const_kCGFlexRangeOptions,
    &__iio_const_kCGFlexRangeSubsample,
    &__iio_const_kCGFlexRangeUseAlternateColor,
    &__iio_const_kCGGenerateFlexGTC,
    &__iio_const_kCGImageAuxiliaryDataInfoData,
    &__iio_const_kCGImageAuxiliaryDataInfoDataDescription,
    &__iio_const_kCGImageAuxiliaryDataInfoMetadata,
    &__iio_const_kCGImageAuxiliaryDataInfoPixelBuffer,
    &__iio_const_kCGImageAuxiliaryDataRepresentation,
    &__iio_const_kCGImageAuxiliaryDataRepresentationPixelBuffer,
    &__iio_const_kCGImageAuxiliaryDataTypeDepth,
    &__iio_const_kCGImageAuxiliaryDataTypeDisparity,
    &__iio_const_kCGImageAuxiliaryDataTypeHDRGainMap,
    &__iio_const_kCGImageAuxiliaryDataTypeISOGainMap,
    &__iio_const_kCGImageAuxiliaryDataTypePortraitEffectsMatte,
    &__iio_const_kCGImageAuxiliaryDataTypeSemanticSegmentationGlassesMatte,
    &__iio_const_kCGImageAuxiliaryDataTypeSemanticSegmentationHairMatte,
    &__iio_const_kCGImageAuxiliaryDataTypeSemanticSegmentationSkinMatte,
    &__iio_const_kCGImageAuxiliaryDataTypeSemanticSegmentationSkyMatte,
    &__iio_const_kCGImageAuxiliaryDataTypeSemanticSegmentationTeethMatte,
    &__iio_const_kCGImageDestinationEmbedThumbnail,
    &__iio_const_kCGImageDestinationEncodeAlternateColorSpace,
    &__iio_const_kCGImageDestinationEncodeBaseColorSpace,
    &__iio_const_kCGImageDestinationEncodeGenerateGainMapWithBaseImage,
    &__iio_const_kCGImageDestinationEncodeIsBaseImage,
    &__iio_const_kCGImageDestinationEncodeRequest,
    &__iio_const_kCGImageDestinationEncodeRequestOptions,
    &__iio_const_kCGImageDestinationEncodeToISOGainmap,
    &__iio_const_kCGImageDestinationICCProfile,
    &__iio_const_kCGImageDestinationMetadata,
    &__iio_const_kCGImageDestinationUseHardwareAcceleration,
    &__iio_const_kCGImageMetadataShouldExcludeGPS,
    &__iio_const_kCGImageMetadataShouldExcludeXMP,
    &__iio_const_kCGImagePropertyBytesPerRow,
    &__iio_const_kCGImagePropertyColorModel,
    &__iio_const_kCGImagePropertyColorModelGray,
    &__iio_const_kCGImagePropertyColorModelRGB,
    &__iio_const_kCGImagePropertyDepth,
    &__iio_const_kCGImagePropertyExifAuxDictionary,
    &__iio_const_kCGImagePropertyExifAuxROIRegionFocusType,
    &__iio_const_kCGImagePropertyExifAuxROIRegionList,
    &__iio_const_kCGImagePropertyExifAuxROIRegionType,
    &__iio_const_kCGImagePropertyExifCustomRendered,
    &__iio_const_kCGImagePropertyExifDateTimeOriginal,
    &__iio_const_kCGImagePropertyExifFlash,
    &__iio_const_kCGImagePropertyExifFocalLenIn35mmFilm,
    &__iio_const_kCGImagePropertyExifOffsetTimeOriginal,
    &__iio_const_kCGImagePropertyExifPixelXDimension,
    &__iio_const_kCGImagePropertyExifPixelYDimension,
    &__iio_const_kCGImagePropertyExifSubsecTimeOriginal,
    &__iio_const_kCGImagePropertyExifUserComment,
    &__iio_const_kCGImagePropertyGroupImageDisparityAdjustment,
    &__iio_const_kCGImagePropertyGroupImageIndexLeft,
    &__iio_const_kCGImagePropertyGroupImageIndexMonoscopic,
    &__iio_const_kCGImagePropertyGroupImageIndexRight,
    &__iio_const_kCGImagePropertyGroupImageStereoAggressors,
    &__iio_const_kCGImagePropertyGroupMonoscopicImageLocation,
    &__iio_const_kCGImagePropertyGroupType,
    &__iio_const_kCGImagePropertyGroupTypeStereoPair,
    &__iio_const_kCGImagePropertyGroups,
    &__iio_const_kCGImagePropertyHEIFDictionary,
    &__iio_const_kCGImagePropertyHeight,
    &__iio_const_kCGImagePropertyIPTCDateCreated,
    &__iio_const_kCGImagePropertyIPTCDictionary,
    &__iio_const_kCGImagePropertyIPTCDigitalCreationDate,
    &__iio_const_kCGImagePropertyIPTCDigitalCreationTime,
    &__iio_const_kCGImagePropertyIPTCKeywords,
    &__iio_const_kCGImagePropertyIPTCTimeCreated,
    &__iio_const_kCGImagePropertyIsFloat,
    &__iio_const_kCGImagePropertyIsIndexed,
    &__iio_const_kCGImagePropertyJPEGChromaSubsamplingX,
    &__iio_const_kCGImagePropertyJPEGChromaSubsamplingY,
    &__iio_const_kCGImagePropertyJPEGDictionary,
    &__iio_const_kCGImagePropertyMakerAppleDictionary,
    &__iio_const_kCGImagePropertyPixelFormat,
    &__iio_const_kCGImagePropertyTGACompression,
    &__iio_const_kCGImagePropertyTGADictionary,
    &__iio_const_kCGImagePropertyTIFFCompression,
    &__iio_const_kCGImagePropertyTIFFImageDescription,
    &__iio_const_kCGImagePropertyTIFFModel,
    &__iio_const_kCGImagePropertyTIFFTileLength,
    &__iio_const_kCGImagePropertyTIFFTileWidth,
    &__iio_const_kCGImagePropertyWidth,
    &__iio_const_kCGImageSourceAddJPEGQualityInformation,
    &__iio_const_kCGImageSourceCreateUnpremultipliedPNG,
    &__iio_const_kCGImageSourceDecodeRequest,
    &__iio_const_kCGImageSourceDecodeRequestOptions,
    &__iio_const_kCGImageSourceDecodeToHDR,
    &__iio_const_kCGImageSourceEnableRestrictedDecoding,
    &__iio_const_kCGImageSourceNoiseTransitionEnabled,
    &__iio_const_kCGImageSourceRasterizationDPI,
    &__iio_const_kCGImageSourceRawReconstructionDefaults,
    &__iio_const_kCGImageSourceRawReconstructionMethodVersions,
    &__iio_const_kCGImageSourceRawReconstructionOptions,
    &__iio_const_kCGImageSourceSharpenEnabled,
    &__iio_const_kCGImageSourceShouldCacheImmediately,
    &__iio_const_kCGImageSourceShouldExtendRaw,
    &__iio_const_kCGImageSourceShouldUseMethodVersion,
    &__iio_const_kCGImageSourceSkipMetadata,
    &__iio_const_kCGImageSourceSubsampleFactor,
    &__iio_const_kCGImageSourceTypeIdentifierHint,
    &__iio_const_kCGImageSourceUseHardwareAcceleration,
    &__iio_const_kCGImageSurfaceFormatRequest,
    &__iio_const_kCGTargetColorSpace,
    &__iio_const_kCGTargetHeadroom,
    &__iio_const_kCGTargetPixelFormat,
    &__iio_const_kCGTargetYCCMatrix,
    &__iio_const_kCGToneMappingMode,
    &__iio_const_kIIOCameraExtrinsics_Position,
    &__iio_const_kIIOCameraExtrinsics_Rotation,
    &__iio_const_kIIOCameraModelType_GenericPinhole,
    &__iio_const_kIIOCameraModelType_SimplifiedPinhole,
    &__iio_const_kIIOCameraModel_Intrinsics,
    &__iio_const_kIIOCameraModel_ModelType,
    &__iio_const_kIIOMetadata_CameraExtrinsicsKey,
    &__iio_const_kIIOMetadata_CameraModelKey,
    &__iio_const_kIIOMonoscopicImageLocation_Center,
    &__iio_const_kIIOMonoscopicImageLocation_Left,
    &__iio_const_kIIOMonoscopicImageLocation_Right,
    &__iio_const_kIIOMonoscopicImageLocation_Unspecified,
    &__iio_const_kIIOStereoAggressors_Severity,
    &__iio_const_kIIOStereoAggressors_SubTypeURI,
    &__iio_const_kIIOStereoAggressors_Type,
    &g_key_max_pixel_size,
    &g_key_file_size,
    &g_key_pixel_width,
    &g_key_pixel_height,
};

__attribute__((constructor))
static void iio_init_bridge(void) {
    void *cf_cls = dlsym(RTLD_DEFAULT, "__CFConstantStringClassReference");
    if (cf_cls) {
        size_t n = sizeof(g_all_const_strings) / sizeof(g_all_const_strings[0]);
        for (size_t i = 0; i < n; i++) {
            g_all_const_strings[i]->cfisa = (uintptr_t)cf_cls;
        }
    }
    g_cf_str_ptr = (pfn_CFStringGetCStringPtr)dlsym(RTLD_DEFAULT, "CFStringGetCStringPtr");
    g_cf_str_get = (pfn_CFStringGetCString)dlsym(RTLD_DEFAULT, "CFStringGetCString");
    g_cf_retain = (pfn_CFRetain)dlsym(RTLD_DEFAULT, "CFRetain");
    g_cf_release = (pfn_CFRelease)dlsym(RTLD_DEFAULT, "CFRelease");
}

/* ==========================================================================
 * 5. Supported Image UTIs & Header Sniffing
 * ========================================================================== */

typedef struct IIOFormatMapping {
    const char *ext;
    const char *uti;
} IIOFormatMapping;

static const IIOFormatMapping g_format_table[] = {
    {"png",  "public.png"},
    {"jpg",  "public.jpeg"},
    {"jpeg", "public.jpeg"},
    {"jpe",  "public.jpeg"},
    {"tif",  "public.tiff"},
    {"tiff", "public.tiff"},
    {"gif",  "com.compuserve.gif"},
    {"heic", "public.heic"},
    {"heif", "public.heif"},
    {"avif", "public.avif"},
    {"webp", "org.webmproject.webp"},
    {"bmp",  "com.microsoft.bmp"},
    {"ico",  "com.microsoft.ico"},
    {"icns", "com.apple.icns"},
    {"pdf",  "com.adobe.pdf"},
    {"svg",  "public.svg-image"},
    {"tga",  "com.truevision.tga-image"},
    {"dng",  "com.adobe.raw-image"},
    {"raw",  "com.adobe.raw-image"},
    {"exr",  "com.ilm.openexr-image"},
    {"jp2",  "public.jpeg-2000"},
};

static const char *const g_supported_utis[] = {
    "public.png",
    "public.jpeg",
    "public.tiff",
    "com.compuserve.gif",
    "public.heic",
    "public.heif",
    "org.webmproject.webp",
    "com.microsoft.bmp",
    "com.microsoft.ico",
    "com.apple.icns",
    "com.adobe.pdf",
    "public.jpeg-2000",
    "com.truevision.tga-image",
    "com.adobe.raw-image",
};

static void iio_sniff_dimensions(const uint8_t *buf, size_t len, size_t *out_w, size_t *out_h, size_t *out_depth, const char **out_model) {
    *out_w = 64;
    *out_h = 64;
    *out_depth = 8;
    *out_model = "RGB";
    if (!buf || len < 10) return;

    /* PNG: 89 50 4E 47 0D 0A 1A 0A + [len:4] "IHDR" [w:4][h:4][depth:1][ctype:1] */
    if (len >= 26 && memcmp(buf, "\x89PNG\r\n\x1a\n", 8) == 0 && memcmp(buf + 12, "IHDR", 4) == 0) {
        uint32_t w = ((uint32_t)buf[16] << 24) | ((uint32_t)buf[17] << 16) | ((uint32_t)buf[18] << 8) | buf[19];
        uint32_t h = ((uint32_t)buf[20] << 24) | ((uint32_t)buf[21] << 16) | ((uint32_t)buf[22] << 8) | buf[23];
        if (w > 0 && h > 0) {
            *out_w = w;
            *out_h = h;
            *out_depth = buf[24] ? buf[24] : 8;
            *out_model = (buf[25] == 0 || buf[25] == 4) ? "Gray" : "RGB";
        }
        return;
    }

    /* GIF87a / GIF89a */
    if (len >= 10 && (memcmp(buf, "GIF87a", 6) == 0 || memcmp(buf, "GIF89a", 6) == 0)) {
        uint16_t w = (uint16_t)buf[6] | ((uint16_t)buf[7] << 8);
        uint16_t h = (uint16_t)buf[8] | ((uint16_t)buf[9] << 8);
        if (w > 0 && h > 0) {
            *out_w = w;
            *out_h = h;
        }
        return;
    }

    /* JPEG: scan markers for SOF0 (FFC0) / SOF1 (FFC1) / SOF2 (FFC2) */
    if (len >= 4 && buf[0] == 0xFF && buf[1] == 0xD8) {
        size_t pos = 2;
        while (pos + 9 < len) {
            if (buf[pos] != 0xFF) { pos++; continue; }
            while (pos < len && buf[pos] == 0xFF) pos++;
            if (pos >= len) break;
            uint8_t marker = buf[pos++];
            if (marker == 0xD8 || marker == 0xD9 || (marker >= 0xD0 && marker <= 0xD7)) continue;
            if (pos + 2 > len) break;
            uint16_t seg_len = ((uint16_t)buf[pos] << 8) | buf[pos + 1];
            if (seg_len < 2 || pos + seg_len > len) break;
            if ((marker == 0xC0 || marker == 0xC1 || marker == 0xC2) && seg_len >= 8) {
                uint8_t prec = buf[pos + 2];
                uint16_t h = ((uint16_t)buf[pos + 3] << 8) | buf[pos + 4];
                uint16_t w = ((uint16_t)buf[pos + 5] << 8) | buf[pos + 6];
                uint8_t comps = buf[pos + 7];
                if (w > 0 && h > 0) {
                    *out_w = w;
                    *out_h = h;
                    *out_depth = prec ? prec : 8;
                    *out_model = (comps == 1) ? "Gray" : "RGB";
                }
                return;
            }
            pos += seg_len;
        }
    }
}

/* ==========================================================================
 * 6. CGImageSource & CGImageDestination Additions
 * ========================================================================== */

CFArrayRef CGImageSourceCopyTypeIdentifiers(void) {
    size_t count = sizeof(g_supported_utis) / sizeof(g_supported_utis[0]);
    iio_log("CGImageSourceCopyTypeIdentifiers", "returning %zu UTIs", count);
    CFTypeRef items[16];
    for (size_t i = 0; i < count; i++) {
        items[i] = iio_cfstring_create(g_supported_utis[i]);
    }
    CFArrayRef arr = iio_cfarray_create(items, count);
    for (size_t i = 0; i < count; i++) {
        iio_cfrelease(items[i]);
    }
    return arr;
}

CFStringRef CGImageSourceGetTypeWithExtension(CFStringRef extension) {
    char buf[128];
    const char *raw = iio_cfstring_cstr(extension, buf, sizeof(buf));
    iio_log("CGImageSourceGetTypeWithExtension", "ext=%s", raw ? raw : "NULL");
    if (!raw || !*raw) return NULL;
    if (*raw == '.') raw++;

    char lower[64];
    size_t i = 0;
    for (; raw[i] && i + 1 < sizeof(lower); i++) {
        lower[i] = (char)tolower((unsigned char)raw[i]);
    }
    lower[i] = '\0';

    size_t n = sizeof(g_format_table) / sizeof(g_format_table[0]);
    for (size_t k = 0; k < n; k++) {
        if (strcmp(lower, g_format_table[k].ext) == 0) {
            return iio_cfstring_create(g_format_table[k].uti);
        }
    }
    return NULL;
}

size_t CGImageSourceGetPrimaryImageIndex(CGImageSourceRef isrc) {
    iio_log("CGImageSourceGetPrimaryImageIndex", "isrc=%p -> 0", (const void *)isrc);
    (void)isrc;
    return 0;
}

CGImageSourceStatus CGImageSourceGetStatusAtIndex(CGImageSourceRef isrc, size_t index) {
    if (!isrc) {
        iio_log("CGImageSourceGetStatusAtIndex", "isrc=NULL index=%zu -> UnknownType", index);
        return kCGImageStatusUnknownType;
    }
    if (iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        const IIOSource *s = (const IIOSource *)isrc;
        if (s->len == 0) {
            iio_log("CGImageSourceGetStatusAtIndex", "isrc=%p empty -> Incomplete", (const void *)isrc);
            return kCGImageStatusIncomplete;
        }
        if (index > 0) {
            iio_log("CGImageSourceGetStatusAtIndex", "isrc=%p index=%zu out-of-range -> Incomplete", (const void *)isrc, index);
            return kCGImageStatusIncomplete;
        }
    }
    iio_log("CGImageSourceGetStatusAtIndex", "isrc=%p index=%zu -> Complete", (const void *)isrc, index);
    return kCGImageStatusComplete;
}

CFDictionaryRef CGImageSourceCopyProperties(CGImageSourceRef isrc, CFDictionaryRef options) {
    iio_log("CGImageSourceCopyProperties", "isrc=%p options=%p", (const void *)isrc, (const void *)options);
    if (!isrc) return NULL;

    /* If running inside Darling and isrc is a native Darling CGImageSourceRef, try index-0 properties first */
    if (!iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        typedef CFDictionaryRef (*pfn_CopyPropsAtIdx)(CGImageSourceRef, size_t, CFDictionaryRef);
        pfn_CopyPropsAtIdx fn = (pfn_CopyPropsAtIdx)dlsym(RTLD_DEFAULT, "CGImageSourceCopyPropertiesAtIndex");
        if (fn) {
            CFDictionaryRef d = fn(isrc, 0, options);
            if (d) return d;
        }
    }

    size_t w = 64, h = 64, depth = 8, fsize = 0;
    const char *model = "RGB";
    if (iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        const IIOSource *s = (const IIOSource *)isrc;
        fsize = s->len;
        iio_sniff_dimensions(s->bytes, s->len, &w, &h, &depth, &model);
    }

    CFNumberRef n_fsize = iio_cfnumber_create_int((int64_t)fsize);
    CFNumberRef n_w = iio_cfnumber_create_int((int64_t)w);
    CFNumberRef n_h = iio_cfnumber_create_int((int64_t)h);
    CFNumberRef n_d = iio_cfnumber_create_int((int64_t)depth);
    CFStringRef s_model = (strcmp(model, "Gray") == 0) ? kCGImagePropertyColorModelGray : kCGImagePropertyColorModelRGB;

    CFStringRef keys[5] = {
        (CFStringRef)&g_key_file_size,
        (CFStringRef)&g_key_pixel_width,
        (CFStringRef)&g_key_pixel_height,
        kCGImagePropertyDepth,
        kCGImagePropertyColorModel,
    };
    CFTypeRef vals[5] = { n_fsize, n_w, n_h, n_d, s_model };
    CFDictionaryRef res = iio_cfdict_create(keys, vals, 5);

    iio_cfrelease(n_fsize);
    iio_cfrelease(n_w);
    iio_cfrelease(n_h);
    iio_cfrelease(n_d);
    return res;
}

CGImageRef CGImageSourceCreateThumbnailAtIndex(CGImageSourceRef isrc, size_t index, CFDictionaryRef options) {
    iio_log("CGImageSourceCreateThumbnailAtIndex", "isrc=%p index=%zu options=%p",
            (const void *)isrc, index, (const void *)options);
    if (!isrc) return NULL;

    size_t src_w = 128, src_h = 128, depth = 8;
    const char *model = "RGB";
    if (iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        const IIOSource *s = (const IIOSource *)isrc;
        if (s->len == 0 || index > 0) return NULL;
        iio_sniff_dimensions(s->bytes, s->len, &src_w, &src_h, &depth, &model);
    } else {
        /* Delegate to Darling's CGImageSourceCreateImageAtIndex when loaded in-process */
        typedef CGImageRef (*pfn_CreateImageAtIdx)(CGImageSourceRef, size_t, CFDictionaryRef);
        pfn_CreateImageAtIdx fn = (pfn_CreateImageAtIdx)dlsym(RTLD_DEFAULT, "CGImageSourceCreateImageAtIndex");
        if (fn) {
            CGImageRef real_img = fn(isrc, index, options);
            if (real_img) return real_img;
        }
    }

    int64_t max_px = 0;
    if (options) {
        CFTypeRef opt_v = iio_cfdict_get(options, (CFStringRef)&g_key_max_pixel_size);
        iio_cfnumber_get_int(opt_v, &max_px);
    }

    size_t dst_w = src_w, dst_h = src_h;
    if (max_px > 0) {
        size_t m = (size_t)max_px;
        if (src_w >= src_h && src_w > m) {
            dst_w = m;
            dst_h = (src_h * m + src_w / 2) / src_w;
            if (dst_h == 0) dst_h = 1;
        } else if (src_h > src_w && src_h > m) {
            dst_h = m;
            dst_w = (src_w * m + src_h / 2) / src_h;
            if (dst_w == 0) dst_w = 1;
        }
    }
    return iio_image_create_rgba(dst_w, dst_h, true);
}

CGImageMetadataRef CGImageSourceCopyMetadataAtIndex(CGImageSourceRef isrc, size_t index, CFDictionaryRef options) {
    iio_log("CGImageSourceCopyMetadataAtIndex", "isrc=%p index=%zu options=%p",
            (const void *)isrc, index, (const void *)options);
    if (!isrc) return NULL;
    if (iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        const IIOSource *s = (const IIOSource *)isrc;
        if (index > 0) return NULL;
        /* If the source buffer contains an embedded XMP packet, parse it! */
        if (s->bytes && s->len > 16) {
            const char *needle = "<x:xmpmeta";
            for (size_t i = 0; i + 10 <= s->len; i++) {
                if (memcmp(s->bytes + i, needle, 10) == 0) {
                    CFDataRef d = iio_cfdata_create(s->bytes + i, s->len - i);
                    CGImageMetadataRef parsed = CGImageMetadataCreateFromXMPData(d);
                    iio_cfrelease(d);
                    if (parsed) return parsed;
                    break;
                }
            }
        }
    }
    CGMutableImageMetadataRef m = CGImageMetadataCreateMutable();
    if (m) m->is_mutable = false;
    return m;
}

void CGImageDestinationAddAuxiliaryDataInfo(
    CGImageDestinationRef idst,
    CFStringRef auxiliaryImageDataType,
    CFDictionaryRef auxiliaryDataInfoDictionary
) {
    char tbuf[128];
    const char *atype = iio_cfstring_cstr(auxiliaryImageDataType, tbuf, sizeof(tbuf));
    iio_log("CGImageDestinationAddAuxiliaryDataInfo", "idst=%p type=%s dict=%p",
            (const void *)idst, atype ? atype : "NULL", (const void *)auxiliaryDataInfoDictionary);
    if (!idst || !atype || !auxiliaryDataInfoDictionary) return;

    pthread_mutex_lock(&g_aux_lock);
    size_t slot = g_aux_count < 128 ? g_aux_count++ : (g_aux_count % 128);
    if (g_aux_records[slot].dict) iio_cfrelease(g_aux_records[slot].dict);
    g_aux_records[slot].owner = idst;
    g_aux_records[slot].index = 0;
    snprintf(g_aux_records[slot].aux_type, sizeof(g_aux_records[slot].aux_type), "%s", atype);
    g_aux_records[slot].dict = (CFDictionaryRef)iio_cfretain(auxiliaryDataInfoDictionary);
    pthread_mutex_unlock(&g_aux_lock);
}

CFDictionaryRef CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions(
    CGImageSourceRef isrc,
    size_t index,
    CFStringRef auxiliaryImageDataType,
    CFDictionaryRef options
) {
    char tbuf[128];
    const char *atype = iio_cfstring_cstr(auxiliaryImageDataType, tbuf, sizeof(tbuf));
    iio_log("CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions",
            "isrc=%p index=%zu type=%s options=%p",
            (const void *)isrc, index, atype ? atype : "NULL", (const void *)options);
    if (!isrc || !atype) return NULL;

    pthread_mutex_lock(&g_aux_lock);
    CFDictionaryRef found = NULL;
    for (size_t i = 0; i < g_aux_count && i < 128; i++) {
        if (g_aux_records[i].owner == isrc &&
            g_aux_records[i].index == index &&
            strcmp(g_aux_records[i].aux_type, atype) == 0) {
            found = (CFDictionaryRef)iio_cfretain(g_aux_records[i].dict);
            break;
        }
    }
    pthread_mutex_unlock(&g_aux_lock);
    return found;
}

CFDictionaryRef CGImageSourceCopyAuxiliaryDataInfoAtIndex(
    CGImageSourceRef isrc,
    size_t index,
    CFStringRef auxiliaryImageDataType
) {
    iio_log("CGImageSourceCopyAuxiliaryDataInfoAtIndex", "isrc=%p index=%zu", (const void *)isrc, index);
    return CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions(isrc, index, auxiliaryImageDataType, NULL);
}

bool CGImageDestinationCopyImageSource(
    CGImageDestinationRef idst,
    CGImageSourceRef isrc,
    CFDictionaryRef options,
    CFErrorRef *err
) {
    iio_log("CGImageDestinationCopyImageSource", "idst=%p isrc=%p options=%p",
            (const void *)idst, (const void *)isrc, (const void *)options);
    if (err) *err = NULL;
    if (!idst || !isrc) return false;

    if (iio_is_heap_obj(idst, IIO_KIND_DESTINATION) && iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        IIODestination *d = (IIODestination *)idst;
        const IIOSource *s = (const IIOSource *)isrc;
        if (s->len == 0) return false;
        if (d->sink && s->bytes) {
            iio_cfdata_append(d->sink, s->bytes, s->len);
        }
        /* Propagate any registered auxiliary data from idst/isrc */
        pthread_mutex_lock(&g_aux_lock);
        for (size_t i = 0; i < g_aux_count && i < 128; i++) {
            if (g_aux_records[i].owner == isrc && g_aux_count < 128) {
                size_t slot = g_aux_count++;
                g_aux_records[slot] = g_aux_records[i];
                g_aux_records[slot].owner = idst;
                g_aux_records[slot].dict = (CFDictionaryRef)iio_cfretain(g_aux_records[i].dict);
            }
        }
        pthread_mutex_unlock(&g_aux_lock);
    }
    return true;
}

/* ==========================================================================
 * 7. Stateful CGImageMetadata & XMP Engine (29 Functions)
 * ========================================================================== */

static const IIONamespaceEntry g_builtin_namespaces[] = {
    {"exif",         "http://ns.adobe.com/exif/1.0/"},
    {"exifEX",       "http://cipa.jp/exif/1.0/"},
    {"tiff",         "http://ns.adobe.com/tiff/1.0/"},
    {"dc",           "http://purl.org/dc/elements/1.1/"},
    {"xmp",          "http://ns.adobe.com/xap/1.0/"},
    {"xmpRights",    "http://ns.adobe.com/xap/1.0/rights/"},
    {"aux",          "http://ns.adobe.com/exif/1.0/aux/"},
    {"photoshop",    "http://ns.adobe.com/photoshop/1.0/"},
    {"Iptc4xmpCore", "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/"},
    {"Iptc4xmpExt",  "http://iptc.org/std/Iptc4xmpExt/2008-02-29/"},
    {"crs",          "http://ns.adobe.com/camera-raw-settings/1.0/"},
    {" HDRGainMap",  "http://ns.apple.com/HDRGainMap/1.0/"},
    {"HDRGainMap",   "http://ns.apple.com/HDRGainMap/1.0/"},
    {"apdi",         "http://ns.apple.com/pixeldatainfo/1.0/"},
};

CFTypeID CGImageMetadataGetTypeID(void) {
    iio_log("CGImageMetadataGetTypeID", "-> 0x49494f4d");
    return (CFTypeID)0x49494F4Du;
}

static bool iio_meta_add_ns_internal(CGMutableImageMetadataRef m, const char *prefix, const char *xmlns) {
    for (size_t i = 0; i < m->ns_count; i++) {
        if (strcmp(m->namespaces[i].prefix, prefix) == 0) {
            if (strcmp(m->namespaces[i].xmlns, xmlns) == 0) return true;
            return false; /* prefix conflict */
        }
    }
    if (m->ns_count >= m->ns_cap) {
        size_t ncap = m->ns_cap ? m->ns_cap * 2 : 16;
        IIONamespaceEntry *nns = (IIONamespaceEntry *)realloc(m->namespaces, ncap * sizeof(IIONamespaceEntry));
        if (!nns) return false;
        m->namespaces = nns;
        m->ns_cap = ncap;
    }
    snprintf(m->namespaces[m->ns_count].prefix, sizeof(m->namespaces[0].prefix), "%s", prefix);
    snprintf(m->namespaces[m->ns_count].xmlns, sizeof(m->namespaces[0].xmlns), "%s", xmlns);
    m->ns_count++;
    return true;
}

static const char *iio_meta_lookup_ns(CGImageMetadataRef m, const char *prefix) {
    if (!m || !prefix) return NULL;
    for (size_t i = 0; i < m->ns_count; i++) {
        if (strcmp(m->namespaces[i].prefix, prefix) == 0) {
            return m->namespaces[i].xmlns;
        }
    }
    return NULL;
}

CGMutableImageMetadataRef CGImageMetadataCreateMutable(void) {
    CGMutableImageMetadataRef m = (CGMutableImageMetadataRef)iio_alloc_obj(
        sizeof(struct CGImageMetadata), IIO_KIND_METADATA);
    if (!m) return NULL;
    m->is_mutable = true;
    size_t builtin_n = sizeof(g_builtin_namespaces) / sizeof(g_builtin_namespaces[0]);
    for (size_t i = 0; i < builtin_n; i++) {
        if (g_builtin_namespaces[i].prefix[0] != ' ') {
            iio_meta_add_ns_internal(m, g_builtin_namespaces[i].prefix, g_builtin_namespaces[i].xmlns);
        }
    }
    iio_log("CGImageMetadataCreateMutable", "-> %p", (const void *)m);
    return m;
}

CGMutableImageMetadataRef CGImageMetadataCreateMutableCopy(CGImageMetadataRef metadata) {
    iio_log("CGImageMetadataCreateMutableCopy", "metadata=%p", (const void *)metadata);
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA)) return NULL;
    CGMutableImageMetadataRef copy = CGImageMetadataCreateMutable();
    if (!copy) return NULL;
    for (size_t i = 0; i < metadata->ns_count; i++) {
        iio_meta_add_ns_internal(copy, metadata->namespaces[i].prefix, metadata->namespaces[i].xmlns);
    }
    for (size_t i = 0; i < metadata->tag_count; i++) {
        CGImageMetadataTagRef src_t = metadata->tags[i].tag;
        CGImageMetadataTagRef cloned = CGImageMetadataTagCreate(
            src_t->xmlns, src_t->prefix, src_t->name, src_t->type, src_t->value);
        if (cloned) {
            CFStringRef pstr = iio_cfstring_create(metadata->tags[i].path);
            CGImageMetadataSetTagWithPath(copy, NULL, pstr, cloned);
            iio_cfrelease(pstr);
            iio_cfrelease(cloned);
        }
    }
    return copy;
}

bool CGImageMetadataRegisterNamespaceForPrefix(
    CGMutableImageMetadataRef metadata,
    CFStringRef xmlns,
    CFStringRef prefix,
    CFErrorRef *err
) {
    char xbuf[256], pbuf[64];
    const char *xs = iio_cfstring_cstr(xmlns, xbuf, sizeof(xbuf));
    const char *ps = iio_cfstring_cstr(prefix, pbuf, sizeof(pbuf));
    iio_log("CGImageMetadataRegisterNamespaceForPrefix", "meta=%p prefix=%s xmlns=%s",
            (const void *)metadata, ps ? ps : "NULL", xs ? xs : "NULL");
    if (err) *err = NULL;
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) || !metadata->is_mutable ||
        !xs || !*xs || !ps || !*ps) {
        return false;
    }
    return iio_meta_add_ns_internal(metadata, ps, xs);
}

static CGImageMetadataType iio_infer_tag_type(CGImageMetadataType requested, CFTypeRef value) {
    if (requested != kCGImageMetadataTypeDefault) return requested;
    if (iio_is_heap_obj(value, IIO_KIND_ARRAY)) return kCGImageMetadataTypeArrayOrdered;
    if (iio_is_heap_obj(value, IIO_KIND_DICT)) return kCGImageMetadataTypeStructure;
    return kCGImageMetadataTypeString;
}

CGImageMetadataTagRef CGImageMetadataTagCreate(
    CFStringRef xmlns,
    CFStringRef prefix,
    CFStringRef name,
    CGImageMetadataType type,
    CFTypeRef value
) {
    char xbuf[256], pbuf[64], nbuf[128];
    const char *xs = iio_cfstring_cstr(xmlns, xbuf, sizeof(xbuf));
    const char *ps = iio_cfstring_cstr(prefix, pbuf, sizeof(pbuf));
    const char *ns = iio_cfstring_cstr(name, nbuf, sizeof(nbuf));
    iio_log("CGImageMetadataTagCreate", "prefix=%s name=%s type=%d",
            ps ? ps : "NULL", ns ? ns : "NULL", (int)type);
    if (!xs || !*xs || !ns || !*ns || !value || type < kCGImageMetadataTypeDefault ||
        type > kCGImageMetadataTypeStructure) {
        return NULL;
    }

    CGImageMetadataTagRef t = (CGImageMetadataTagRef)iio_alloc_obj(
        sizeof(struct CGImageMetadataTag), IIO_KIND_META_TAG);
    if (!t) return NULL;
    t->xmlns = iio_cfstring_create(xs);
    t->prefix = ps ? iio_cfstring_create(ps) : iio_cfstring_create("xmp");
    t->name = iio_cfstring_create(ns);
    t->type = iio_infer_tag_type(type, value);
    t->value = iio_cfretain(value);
    return t;
}

CFStringRef CGImageMetadataTagCopyNamespace(CGImageMetadataTagRef tag) {
    iio_log("CGImageMetadataTagCopyNamespace", "tag=%p", (const void *)tag);
    if (!iio_is_heap_obj(tag, IIO_KIND_META_TAG)) return NULL;
    return (CFStringRef)iio_cfretain(tag->xmlns);
}

CFStringRef CGImageMetadataTagCopyPrefix(CGImageMetadataTagRef tag) {
    iio_log("CGImageMetadataTagCopyPrefix", "tag=%p", (const void *)tag);
    if (!iio_is_heap_obj(tag, IIO_KIND_META_TAG)) return NULL;
    return (CFStringRef)iio_cfretain(tag->prefix);
}

CFStringRef CGImageMetadataTagCopyName(CGImageMetadataTagRef tag) {
    iio_log("CGImageMetadataTagCopyName", "tag=%p", (const void *)tag);
    if (!iio_is_heap_obj(tag, IIO_KIND_META_TAG)) return NULL;
    return (CFStringRef)iio_cfretain(tag->name);
}

CFTypeRef CGImageMetadataTagCopyValue(CGImageMetadataTagRef tag) {
    iio_log("CGImageMetadataTagCopyValue", "tag=%p", (const void *)tag);
    if (!iio_is_heap_obj(tag, IIO_KIND_META_TAG)) return NULL;
    return iio_cfretain(tag->value);
}

CGImageMetadataType CGImageMetadataTagGetType(CGImageMetadataTagRef tag) {
    iio_log("CGImageMetadataTagGetType", "tag=%p", (const void *)tag);
    if (!iio_is_heap_obj(tag, IIO_KIND_META_TAG)) return kCGImageMetadataTypeInvalid;
    return tag->type;
}

static bool iio_compose_tag_path(
    CGImageMetadataTagRef parent,
    CFStringRef path,
    char *out_full,
    size_t out_sz
) {
    char pbuf[256];
    const char *ps = iio_cfstring_cstr(path, pbuf, sizeof(pbuf));
    if (!ps || !*ps) return false;

    if (parent && iio_is_heap_obj(parent, IIO_KIND_META_TAG)) {
        char prbuf[64], nmbuf[128];
        const char *pre = iio_cfstring_cstr(parent->prefix, prbuf, sizeof(prbuf));
        const char *nam = iio_cfstring_cstr(parent->name, nmbuf, sizeof(nmbuf));
        if (pre && nam) {
            snprintf(out_full, out_sz, "%s:%s/%s", pre, nam, ps);
            return true;
        }
    }
    snprintf(out_full, out_sz, "%s", ps);
    return true;
}

bool CGImageMetadataSetTagWithPath(
    CGMutableImageMetadataRef metadata,
    CGImageMetadataTagRef parent,
    CFStringRef path,
    CGImageMetadataTagRef tag
) {
    char full[256];
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) || !metadata->is_mutable ||
        !iio_is_heap_obj(tag, IIO_KIND_META_TAG) ||
        !iio_compose_tag_path(parent, path, full, sizeof(full))) {
        iio_log("CGImageMetadataSetTagWithPath", "invalid args -> false");
        return false;
    }
    iio_log("CGImageMetadataSetTagWithPath", "meta=%p path=%s", (const void *)metadata, full);

    /* Ensure tag's namespace is registered on metadata */
    char pbuf[64], xbuf[256];
    const char *tp = iio_cfstring_cstr(tag->prefix, pbuf, sizeof(pbuf));
    const char *tx = iio_cfstring_cstr(tag->xmlns, xbuf, sizeof(xbuf));
    if (tp && tx) iio_meta_add_ns_internal(metadata, tp, tx);

    for (size_t i = 0; i < metadata->tag_count; i++) {
        if (strcmp(metadata->tags[i].path, full) == 0) {
            iio_cfrelease(metadata->tags[i].tag);
            metadata->tags[i].tag = (CGImageMetadataTagRef)iio_cfretain(tag);
            return true;
        }
    }
    if (metadata->tag_count >= metadata->tag_cap) {
        size_t ncap = metadata->tag_cap ? metadata->tag_cap * 2 : 16;
        IIOTagSlot *ns = (IIOTagSlot *)realloc(metadata->tags, ncap * sizeof(IIOTagSlot));
        if (!ns) return false;
        metadata->tags = ns;
        metadata->tag_cap = ncap;
    }
    snprintf(metadata->tags[metadata->tag_count].path, sizeof(metadata->tags[0].path), "%s", full);
    metadata->tags[metadata->tag_count].tag = (CGImageMetadataTagRef)iio_cfretain(tag);
    metadata->tag_count++;
    return true;
}

bool CGImageMetadataSetValueWithPath(
    CGMutableImageMetadataRef metadata,
    CGImageMetadataTagRef parent,
    CFStringRef path,
    CFTypeRef value
) {
    char full[256];
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) || !metadata->is_mutable ||
        !iio_compose_tag_path(parent, path, full, sizeof(full))) {
        iio_log("CGImageMetadataSetValueWithPath", "invalid args -> false");
        return false;
    }
    if (!value) {
        return CGImageMetadataRemoveTagWithPath(metadata, parent, path);
    }
    iio_log("CGImageMetadataSetValueWithPath", "meta=%p path=%s", (const void *)metadata, full);

    /* Parse prefix:name from leaf component */
    const char *leaf = strrchr(full, '/');
    leaf = leaf ? (leaf + 1) : full;
    const char *colon = strchr(leaf, ':');
    char prefix[64] = "xmp";
    const char *name = leaf;
    if (colon && (size_t)(colon - leaf) < sizeof(prefix)) {
        memcpy(prefix, leaf, (size_t)(colon - leaf));
        prefix[colon - leaf] = '\0';
        name = colon + 1;
    }
    const char *xmlns = iio_meta_lookup_ns(metadata, prefix);
    if (!xmlns) return false;

    CFStringRef s_xmlns = iio_cfstring_create(xmlns);
    CFStringRef s_prefix = iio_cfstring_create(prefix);
    CFStringRef s_name = iio_cfstring_create(name);
    CGImageMetadataTagRef tag = CGImageMetadataTagCreate(
        s_xmlns, s_prefix, s_name, kCGImageMetadataTypeDefault, value);
    iio_cfrelease(s_xmlns);
    iio_cfrelease(s_prefix);
    iio_cfrelease(s_name);
    if (!tag) return false;

    bool ok = CGImageMetadataSetTagWithPath(metadata, parent, path, tag);
    iio_cfrelease(tag);
    return ok;
}

CGImageMetadataTagRef CGImageMetadataCopyTagWithPath(
    CGImageMetadataRef metadata,
    CGImageMetadataTagRef parent,
    CFStringRef path
) {
    char full[256];
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) ||
        !iio_compose_tag_path(parent, path, full, sizeof(full))) {
        iio_log("CGImageMetadataCopyTagWithPath", "invalid args -> NULL");
        return NULL;
    }
    iio_log("CGImageMetadataCopyTagWithPath", "meta=%p path=%s", (const void *)metadata, full);
    for (size_t i = 0; i < metadata->tag_count; i++) {
        if (strcmp(metadata->tags[i].path, full) == 0) {
            return (CGImageMetadataTagRef)iio_cfretain(metadata->tags[i].tag);
        }
    }
    return NULL;
}

bool CGImageMetadataRemoveTagWithPath(
    CGMutableImageMetadataRef metadata,
    CGImageMetadataTagRef parent,
    CFStringRef path
) {
    char full[256];
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) || !metadata->is_mutable ||
        !iio_compose_tag_path(parent, path, full, sizeof(full))) {
        iio_log("CGImageMetadataRemoveTagWithPath", "invalid args -> false");
        return false;
    }
    iio_log("CGImageMetadataRemoveTagWithPath", "meta=%p path=%s", (const void *)metadata, full);
    for (size_t i = 0; i < metadata->tag_count; i++) {
        if (strcmp(metadata->tags[i].path, full) == 0) {
            iio_cfrelease(metadata->tags[i].tag);
            for (size_t j = i + 1; j < metadata->tag_count; j++) {
                metadata->tags[j - 1] = metadata->tags[j];
            }
            metadata->tag_count--;
            return true;
        }
    }
    return false;
}

CFArrayRef CGImageMetadataCopyTags(CGImageMetadataRef metadata) {
    iio_log("CGImageMetadataCopyTags", "meta=%p", (const void *)metadata);
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA)) return NULL;
    CFTypeRef *buf = NULL;
    if (metadata->tag_count > 0) {
        buf = (CFTypeRef *)calloc(metadata->tag_count, sizeof(CFTypeRef));
        if (!buf) return NULL;
        for (size_t i = 0; i < metadata->tag_count; i++) {
            buf[i] = metadata->tags[i].tag;
        }
    }
    CFArrayRef arr = iio_cfarray_create(buf, metadata->tag_count);
    free(buf);
    return arr;
}

void CGImageMetadataEnumerateTagsUsingBlock(
    CGImageMetadataRef metadata,
    CFStringRef rootPath,
    CFDictionaryRef options,
    CGImageMetadataTagBlock block
) {
    (void)options;
    iio_log("CGImageMetadataEnumerateTagsUsingBlock", "meta=%p block=%p",
            (const void *)metadata, (const void *)block);
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA) || !block) return;

    char rbuf[256];
    const char *root = iio_cfstring_cstr(rootPath, rbuf, sizeof(rbuf));
    size_t rlen = root ? strlen(root) : 0;

    struct IIOBlockLiteral *lit = (struct IIOBlockLiteral *)(void *)block;
    if (!lit->invoke) return;

    for (size_t i = 0; i < metadata->tag_count; i++) {
        if (rlen > 0 && strncmp(metadata->tags[i].path, root, rlen) != 0) {
            continue;
        }
        CFStringRef pstr = iio_cfstring_create(metadata->tags[i].path);
        bool keep_going = lit->invoke(lit, pstr, metadata->tags[i].tag);
        iio_cfrelease(pstr);
        if (!keep_going) break;
    }
}

static void iio_append_xml_escaped(CFMutableDataRef out, const char *s) {
    if (!s) return;
    for (; *s; s++) {
        switch (*s) {
            case '&': iio_cfdata_append(out, (const uint8_t *)"&amp;", 5); break;
            case '<': iio_cfdata_append(out, (const uint8_t *)"&lt;", 4); break;
            case '>': iio_cfdata_append(out, (const uint8_t *)"&gt;", 4); break;
            case '"': iio_cfdata_append(out, (const uint8_t *)"&quot;", 6); break;
            default:  iio_cfdata_append(out, (const uint8_t *)s, 1); break;
        }
    }
}

CFDataRef CGImageMetadataCreateXMPData(CGImageMetadataRef metadata, CFDictionaryRef options) {
    (void)options;
    iio_log("CGImageMetadataCreateXMPData", "meta=%p", (const void *)metadata);
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA)) return NULL;

    CFMutableDataRef out = iio_cfdata_create_mutable(512);
    if (!out) return NULL;
    const char *hdr =
        "<?xpacket begin=\"\" id=\"W5M0MpCehiHzreSzNTczkc9d\"?>\n"
        "<x:xmpmeta xmlns:x=\"adobe:ns:meta/\">\n"
        " <rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\">\n"
        "  <rdf:Description rdf:about=\"\"";
    iio_cfdata_append(out, (const uint8_t *)hdr, strlen(hdr));

    for (size_t i = 0; i < metadata->ns_count; i++) {
        char ns_attr[384];
        int n = snprintf(ns_attr, sizeof(ns_attr), "\n    xmlns:%s=\"%s\"",
                         metadata->namespaces[i].prefix, metadata->namespaces[i].xmlns);
        if (n > 0) iio_cfdata_append(out, (const uint8_t *)ns_attr, (size_t)n);
    }
    iio_cfdata_append(out, (const uint8_t *)">\n", 2);

    for (size_t i = 0; i < metadata->tag_count; i++) {
        CGImageMetadataTagRef t = metadata->tags[i].tag;
        char pbuf[64], nbuf[128], vbuf[256];
        const char *pre = iio_cfstring_cstr(t->prefix, pbuf, sizeof(pbuf));
        const char *nam = iio_cfstring_cstr(t->name, nbuf, sizeof(nbuf));
        const char *val = iio_cfstring_cstr((CFStringRef)t->value, vbuf, sizeof(vbuf));
        char num_str[64];
        int64_t num_v = 0;
        if (!val && iio_cfnumber_get_int(t->value, &num_v)) {
            snprintf(num_str, sizeof(num_str), "%lld", (long long)num_v);
            val = num_str;
        }
        if (!pre || !nam || !val) continue;

        char open_tag[220], close_tag[220];
        int no = snprintf(open_tag, sizeof(open_tag), "   <%s:%s>", pre, nam);
        int nc = snprintf(close_tag, sizeof(close_tag), "</%s:%s>\n", pre, nam);
        if (no > 0 && nc > 0) {
            iio_cfdata_append(out, (const uint8_t *)open_tag, (size_t)no);
            iio_append_xml_escaped(out, val);
            iio_cfdata_append(out, (const uint8_t *)close_tag, (size_t)nc);
        }
    }

    const char *ftr =
        "  </rdf:Description>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        "<?xpacket end=\"w\"?>";
    iio_cfdata_append(out, (const uint8_t *)ftr, strlen(ftr));
    ((IIOData *)out)->mutable_data = false;
    return (CFDataRef)out;
}

CFDataRef CGImageMetadataCreateSerializedData(CGImageMetadataRef metadata, CFDictionaryRef options) {
    iio_log("CGImageMetadataCreateSerializedData", "meta=%p", (const void *)metadata);
    return CGImageMetadataCreateXMPData(metadata, options);
}

CGImageMetadataRef CGImageMetadataCreateFromXMPData(CFDataRef data) {
    iio_log("CGImageMetadataCreateFromXMPData", "data=%p", (const void *)data);
    const uint8_t *bytes = iio_cfdata_bytes(data);
    size_t len = iio_cfdata_length(data);
    if (!bytes || len == 0) return NULL;

    char *xml = (char *)malloc(len + 1);
    if (!xml) return NULL;
    memcpy(xml, bytes, len);
    xml[len] = '\0';

    if (!strstr(xml, "xmpmeta") && !strstr(xml, "rdf:RDF") && !strstr(xml, "xmlns:")) {
        free(xml);
        return NULL;
    }

    CGMutableImageMetadataRef m = CGImageMetadataCreateMutable();
    if (!m) {
        free(xml);
        return NULL;
    }

    /* 1. Register any xmlns:prefix="uri" declarations in the XMP packet */
    const char *scan = xml;
    while ((scan = strstr(scan, "xmlns:")) != NULL) {
        scan += 6;
        const char *eq = strchr(scan, '=');
        if (!eq || (size_t)(eq - scan) >= 64) continue;
        char prefix[64];
        memcpy(prefix, scan, (size_t)(eq - scan));
        prefix[eq - scan] = '\0';
        if (strcmp(prefix, "x") == 0 || strcmp(prefix, "rdf") == 0) continue;
        char q = eq[1];
        if (q != '"' && q != '\'') continue;
        const char *endq = strchr(eq + 2, q);
        if (!endq || (size_t)(endq - (eq + 2)) >= 256) continue;
        char uri[256];
        memcpy(uri, eq + 2, (size_t)(endq - (eq + 2)));
        uri[endq - (eq + 2)] = '\0';
        iio_meta_add_ns_internal(m, prefix, uri);
        scan = endq + 1;
    }

    /* 2. Extract simple <prefix:name>value</prefix:name> elements inside rdf:Description */
    const char *body = strstr(xml, "<rdf:Description");
    if (body) body = strchr(body, '>');
    if (body) {
        body++;
        while ((body = strchr(body, '<')) != NULL) {
            if (body[1] == '/' || body[1] == '?' || body[1] == '!') {
                if (strncmp(body, "</rdf:Description", 17) == 0) break;
                body++;
                continue;
            }
            const char *gt = strchr(body + 1, '>');
            if (!gt) break;
            size_t tlen = (size_t)(gt - (body + 1));
            if (tlen > 0 && tlen < 180) {
                char qname[184];
                memcpy(qname, body + 1, tlen);
                qname[tlen] = '\0';
                char *sp = strchr(qname, ' ');
                if (sp) *sp = '\0';
                if (strchr(qname, ':') && strncmp(qname, "rdf:", 4) != 0 && strncmp(qname, "x:", 2) != 0) {
                    char close_pat[192];
                    snprintf(close_pat, sizeof(close_pat), "</%s>", qname);
                    const char *end_el = strstr(gt + 1, close_pat);
                    if (end_el) {
                        size_t vlen = (size_t)(end_el - (gt + 1));
                        char *val = (char *)malloc(vlen + 1);
                        if (val) {
                            /* Decode basic XML entities */
                            size_t out_i = 0;
                            for (size_t k = 0; k < vlen; ) {
                                const char *p = gt + 1 + k;
                                if (k + 4 <= vlen && strncmp(p, "&lt;", 4) == 0) { val[out_i++] = '<'; k += 4; }
                                else if (k + 4 <= vlen && strncmp(p, "&gt;", 4) == 0) { val[out_i++] = '>'; k += 4; }
                                else if (k + 5 <= vlen && strncmp(p, "&amp;", 5) == 0) { val[out_i++] = '&'; k += 5; }
                                else if (k + 6 <= vlen && strncmp(p, "&quot;", 6) == 0) { val[out_i++] = '"'; k += 6; }
                                else { val[out_i++] = *p; k++; }
                            }
                            val[out_i] = '\0';
                            CFStringRef spath = iio_cfstring_create(qname);
                            CFStringRef sval = iio_cfstring_create(val);
                            CGImageMetadataSetValueWithPath(m, NULL, spath, sval);
                            iio_cfrelease(spath);
                            iio_cfrelease(sval);
                            free(val);
                        }
                        body = end_el + strlen(close_pat);
                        continue;
                    }
                }
            }
            body = gt + 1;
        }
    }

    free(xml);
    m->is_mutable = false;
    return m;
}

CGImageMetadataRef CGImageMetadataCreateFromData(CFDataRef data, CFDictionaryRef options) {
    (void)options;
    iio_log("CGImageMetadataCreateFromData", "data=%p", (const void *)data);
    return CGImageMetadataCreateFromXMPData(data);
}

/* ==========================================================================
 * 8. CGImageMetadataProperty & CGImageMetadataValue SPIs
 * ========================================================================== */

CGImageMetadataPropertyRef CGImageMetadataPropertyCreate(
    CFStringRef schema,
    CFStringRef name,
    CFTypeRef value
) {
    iio_log("CGImageMetadataPropertyCreate", "schema=%p name=%p", (const void *)schema, (const void *)name);
    if (!schema || !name || !value) return NULL;
    CGImageMetadataPropertyRef p = (CGImageMetadataPropertyRef)iio_alloc_obj(
        sizeof(struct CGImageMetadataProperty), IIO_KIND_META_PROP);
    if (!p) return NULL;
    p->schema = (CFStringRef)iio_cfretain(schema);
    p->name = (CFStringRef)iio_cfretain(name);
    p->value = iio_cfretain(value);
    return p;
}

CFTypeRef CGImageMetadataPropertyGetValue(CGImageMetadataPropertyRef property) {
    iio_log("CGImageMetadataPropertyGetValue", "prop=%p", (const void *)property);
    if (!iio_is_heap_obj(property, IIO_KIND_META_PROP)) return NULL;
    return property->value;
}

bool CGImageMetadataPropertySetValue(CGImageMetadataPropertyRef property, CFTypeRef value) {
    iio_log("CGImageMetadataPropertySetValue", "prop=%p value=%p", (const void *)property, value);
    if (!iio_is_heap_obj(property, IIO_KIND_META_PROP) || !value) return false;
    CFTypeRef old = property->value;
    property->value = iio_cfretain(value);
    iio_cfrelease(old);
    return true;
}

CGImageMetadataPropertyRef GetMetadataPropertyMatchingSchemaAndPropertyName(
    CFArrayRef properties,
    CFStringRef schema,
    CFStringRef name
) {
    iio_log("GetMetadataPropertyMatchingSchemaAndPropertyName", "props=%p", (const void *)properties);
    size_t n = iio_cfarray_count(properties);
    for (size_t i = 0; i < n; i++) {
        CGImageMetadataPropertyRef p = (CGImageMetadataPropertyRef)iio_cfarray_get(properties, i);
        if (iio_is_heap_obj(p, IIO_KIND_META_PROP) &&
            iio_cfstring_eq(p->schema, schema) &&
            iio_cfstring_eq(p->name, name)) {
            return p;
        }
    }
    return NULL;
}

CFArrayRef CGImageMetadataCreateMetadataProperties(CGImageMetadataRef metadata) {
    iio_log("CGImageMetadataCreateMetadataProperties", "meta=%p", (const void *)metadata);
    if (!iio_is_heap_obj(metadata, IIO_KIND_METADATA)) return NULL;
    CFTypeRef *items = NULL;
    if (metadata->tag_count > 0) {
        items = (CFTypeRef *)calloc(metadata->tag_count, sizeof(CFTypeRef));
        if (!items) return NULL;
        for (size_t i = 0; i < metadata->tag_count; i++) {
            CGImageMetadataTagRef t = metadata->tags[i].tag;
            items[i] = CGImageMetadataPropertyCreate(t->xmlns, t->name, t->value);
        }
    }
    CFArrayRef arr = iio_cfarray_create(items, metadata->tag_count);
    if (items) {
        for (size_t i = 0; i < metadata->tag_count; i++) iio_cfrelease(items[i]);
        free(items);
    }
    return arr;
}

CGImageMetadataRef CGImageMetadataCreateFromMetadataProperties(CFArrayRef properties) {
    iio_log("CGImageMetadataCreateFromMetadataProperties", "props=%p", (const void *)properties);
    if (!properties) return NULL;
    CGMutableImageMetadataRef m = CGImageMetadataCreateMutable();
    if (!m) return NULL;
    size_t n = iio_cfarray_count(properties);
    for (size_t i = 0; i < n; i++) {
        CGImageMetadataPropertyRef p = (CGImageMetadataPropertyRef)iio_cfarray_get(properties, i);
        if (!iio_is_heap_obj(p, IIO_KIND_META_PROP)) continue;
        char sbuf[256], nbuf[128], pfx[32];
        const char *xs = iio_cfstring_cstr(p->schema, sbuf, sizeof(sbuf));
        const char *nm = iio_cfstring_cstr(p->name, nbuf, sizeof(nbuf));
        if (!xs || !nm) continue;
        const char *known_pfx = NULL;
        for (size_t k = 0; k < m->ns_count; k++) {
            if (strcmp(m->namespaces[k].xmlns, xs) == 0) {
                known_pfx = m->namespaces[k].prefix;
                break;
            }
        }
        if (!known_pfx) {
            snprintf(pfx, sizeof(pfx), "ns%zu", i);
            iio_meta_add_ns_internal(m, pfx, xs);
            known_pfx = pfx;
        }
        CFStringRef spfx = iio_cfstring_create(known_pfx);
        CGImageMetadataTagRef tag = CGImageMetadataTagCreate(
            p->schema, spfx, p->name, kCGImageMetadataTypeDefault, p->value);
        char path_s[192];
        snprintf(path_s, sizeof(path_s), "%s:%s", known_pfx, nm);
        CFStringRef spath = iio_cfstring_create(path_s);
        if (tag) {
            CGImageMetadataSetTagWithPath(m, NULL, spath, tag);
            iio_cfrelease(tag);
        }
        iio_cfrelease(spfx);
        iio_cfrelease(spath);
    }
    m->is_mutable = false;
    return m;
}

CGImageMetadataValueRef CGImageMetadataValueCreate(
    CFTypeRef value,
    CFStringRef namespaceURI,
    CFStringRef prefix
) {
    iio_log("CGImageMetadataValueCreate", "value=%p", value);
    if (!value) return NULL;
    CGImageMetadataValueRef v = (CGImageMetadataValueRef)iio_alloc_obj(
        sizeof(struct CGImageMetadataValue), IIO_KIND_META_VAL);
    if (!v) return NULL;
    v->value = iio_cfretain(value);
    v->namespace_uri = (CFStringRef)iio_cfretain(namespaceURI);
    v->prefix = (CFStringRef)iio_cfretain(prefix);
    return v;
}

CFStringRef CGImageMetadataValueGetNamespaceURI(CGImageMetadataValueRef metaValue) {
    iio_log("CGImageMetadataValueGetNamespaceURI", "mv=%p", (const void *)metaValue);
    if (!iio_is_heap_obj(metaValue, IIO_KIND_META_VAL)) return NULL;
    return metaValue->namespace_uri;
}

CFTypeRef CGImageMetadataValueGetValue(CGImageMetadataValueRef metaValue) {
    iio_log("CGImageMetadataValueGetValue", "mv=%p", (const void *)metaValue);
    if (!iio_is_heap_obj(metaValue, IIO_KIND_META_VAL)) return NULL;
    return metaValue->value;
}

void CGImageMetadataValueSetNamespaceURI(CGImageMetadataValueRef metaValue, CFStringRef namespaceURI) {
    iio_log("CGImageMetadataValueSetNamespaceURI", "mv=%p", (const void *)metaValue);
    if (!iio_is_heap_obj(metaValue, IIO_KIND_META_VAL)) return;
    CFStringRef old = metaValue->namespace_uri;
    metaValue->namespace_uri = (CFStringRef)iio_cfretain(namespaceURI);
    iio_cfrelease(old);
}

void CGImageMetadataValueSetSuggestedNamespacePrefix(CGImageMetadataValueRef metaValue, CFStringRef prefix) {
    iio_log("CGImageMetadataValueSetSuggestedNamespacePrefix", "mv=%p", (const void *)metaValue);
    if (!iio_is_heap_obj(metaValue, IIO_KIND_META_VAL)) return;
    CFStringRef old = metaValue->prefix;
    metaValue->prefix = (CFStringRef)iio_cfretain(prefix);
    iio_cfrelease(old);
}

/* ==========================================================================
 * 9. Version, HDR / Scaling / IOSurface / ColorSpace & EXIF JPEG Writer
 * ========================================================================== */

uint32_t CGGetImageIOVersion(void) {
    iio_log("CGGetImageIOVersion", "-> 0x03390000");
    return 0x03390000u; /* 3.57.0 */
}

bool CGImageIsInsideSRGB(CGImageRef image) {
    if (!image) {
        iio_log("CGImageIsInsideSRGB", "image=NULL -> false");
        return false;
    }
    bool srgb = true;
    if (iio_is_heap_obj(image, IIO_KIND_IMAGE)) {
        srgb = ((const IIOImage *)image)->inside_srgb;
    }
    iio_log("CGImageIsInsideSRGB", "image=%p -> %s", (const void *)image, srgb ? "true" : "false");
    return srgb;
}

CGImageRef CGImageCreateByScaling(CGImageRef image, size_t width, size_t height) {
    iio_log("CGImageCreateByScaling", "image=%p width=%zu height=%zu",
            (const void *)image, width, height);
    if (!image || width == 0 || height == 0) return NULL;
    bool srgb = CGImageIsInsideSRGB(image);
    return iio_image_create_rgba(width, height, srgb);
}

CGImageRef CGImageCreateFromIOSurface(IOSurfaceRef surface, CFDictionaryRef options) {
    iio_log("CGImageCreateFromIOSurface", "surface=%p options=%p",
            (const void *)surface, (const void *)options);
    if (!surface) return NULL;
    return iio_image_create_rgba(64, 64, true);
}

CGImageRef CGImageApplyHDRGainMap(CGImageRef baseImage, CGImageRef gainMap, CFDictionaryRef options) {
    iio_log("CGImageApplyHDRGainMap", "base=%p gainMap=%p options=%p",
            (const void *)baseImage, (const void *)gainMap, (const void *)options);
    if (!baseImage) return NULL;
    size_t w = iio_image_get_width(baseImage);
    size_t h = iio_image_get_height(baseImage);
    IIOImage *hdr_img = (IIOImage *)iio_image_create_rgba(w ? w : 64, h ? h : 64, false);
    if (hdr_img) hdr_img->has_hdr_gain_map = (gainMap != NULL);
    return (CGImageRef)hdr_img;
}

CGImageRef CGImageConvertHDRGainMap(CGImageRef gainMap, CFDictionaryRef options) {
    iio_log("CGImageConvertHDRGainMap", "gainMap=%p options=%p",
            (const void *)gainMap, (const void *)options);
    if (!gainMap) return NULL;
    size_t w = iio_image_get_width(gainMap);
    size_t h = iio_image_get_height(gainMap);
    return iio_image_create_rgba(w ? w : 64, h ? h : 64, false);
}

CGColorSpaceRef CGImageCreateColorSpaceFromExifOrData(CFTypeRef exifOrData, CFDictionaryRef options) {
    iio_log("CGImageCreateColorSpaceFromExifOrData", "input=%p options=%p",
            exifOrData, (const void *)options);
    if (!exifOrData) return NULL;
    typedef CGColorSpaceRef (*pfn_CreateDeviceRGB)(void);
    pfn_CreateDeviceRGB fn = (pfn_CreateDeviceRGB)dlsym(RTLD_DEFAULT, "CGColorSpaceCreateDeviceRGB");
    if (fn) {
        CGColorSpaceRef cs = fn();
        if (cs) return cs;
    }
    IIOColorSpace *cs = (IIOColorSpace *)iio_alloc_obj(sizeof(IIOColorSpace), IIO_KIND_COLORSPECE);
    if (!cs) return NULL;
    snprintf(cs->name, sizeof(cs->name), "kCGColorSpaceSRGB");
    return (CGColorSpaceRef)cs;
}

CFDataRef CGImageCreateDataFromMetadata(CGImageMetadataRef metadata, CFDictionaryRef options) {
    iio_log("CGImageCreateDataFromMetadata", "meta=%p options=%p",
            (const void *)metadata, (const void *)options);
    return CGImageMetadataCreateXMPData(metadata, options);
}

CFDataRef CGImageCreateCombinedXMPData(
    CGImageMetadataRef metadata,
    CFDataRef existingXMP,
    CFDictionaryRef options
) {
    iio_log("CGImageCreateCombinedXMPData", "meta=%p existing=%p",
            (const void *)metadata, (const void *)existingXMP);
    if (metadata) return CGImageMetadataCreateXMPData(metadata, options);
    if (existingXMP) return (CFDataRef)iio_cfretain(existingXMP);
    return NULL;
}

CGImageMetadataRef CGImageCreateMetadataFromData(CFDataRef data, CFDictionaryRef options) {
    iio_log("CGImageCreateMetadataFromData", "data=%p options=%p",
            (const void *)data, (const void *)options);
    return CGImageMetadataCreateFromData(data, options);
}

CGImageMetadataRef CGImageCreateFlexRangeMetadata(CGImageRef image, CFDictionaryRef options) {
    iio_log("CGImageCreateFlexRangeMetadata", "image=%p options=%p",
            (const void *)image, (const void *)options);
    if (!image) return NULL;
    CGMutableImageMetadataRef m = CGImageMetadataCreateMutable();
    if (!m) return NULL;
    iio_meta_add_ns_internal(m, "HDRToneMap", "http://ns.apple.com/HDRToneMap/1.0/");
    CFStringRef path = iio_cfstring_create("HDRToneMap:Version");
    CFStringRef val = iio_cfstring_create("1.0");
    CGImageMetadataSetValueWithPath(m, NULL, path, val);
    iio_cfrelease(path);
    iio_cfrelease(val);
    m->is_mutable = false;
    return m;
}

CFDictionaryRef CGImageCreatePixelBufferAttributesForHDRTarget(CFDictionaryRef options) {
    iio_log("CGImageCreatePixelBufferAttributesForHDRTarget", "options=%p", (const void *)options);
    /* kCVPixelFormatType_64RGBAHalf = 'RGhA' = 0x52476841 */
    CFNumberRef pf = iio_cfnumber_create_int(0x52476841);
    CFNumberRef w = iio_cfnumber_create_int(64);
    CFNumberRef h = iio_cfnumber_create_int(64);
    CFStringRef keys[3] = {
        kCGTargetPixelFormat,
        kCGImagePropertyWidth,
        kCGImagePropertyHeight,
    };
    CFTypeRef vals[3] = { pf, w, h };
    CFDictionaryRef d = iio_cfdict_create(keys, vals, 3);
    iio_cfrelease(pf);
    iio_cfrelease(w);
    iio_cfrelease(h);
    return d;
}

/* Minimal valid baseline 1x1 grayscale JPEG frame (SOF0 + DQT + DHT + SOS + EOI) */
static const uint8_t g_minimal_jpeg_body[] = {
    0xFF, 0xDB, 0x00, 0x43, 0x00,
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68,109,103, 77, 24, 35, 55, 64, 81,104,113, 92,
    49, 64, 78, 87,103,121,120,101, 72, 92, 95, 98,112,100,103, 99,
    0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x00, 0x01, 0x00, 0x01, 0x01, 0x01, 0x11, 0x00,
    0xFF, 0xC4, 0x00, 0x1F, 0x00,
    0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0,
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11,
    0xFF, 0xDA, 0x00, 0x08, 0x01, 0x01, 0x00, 0x00, 0x3F, 0x00, 0x7F,
    0xFF, 0xD9
};

bool CGImageWriteEXIFJPEGWithMetadata(
    CFMutableDataRef destData,
    CGImageRef image,
    CGImageMetadataRef metadata,
    CFDictionaryRef options
) {
    iio_log("CGImageWriteEXIFJPEGWithMetadata", "dest=%p image=%p meta=%p options=%p",
            (const void *)destData, (const void *)image, (const void *)metadata, (const void *)options);
    if (!destData || !image) return false;
    if (!iio_is_heap_obj(destData, IIO_KIND_DATA)) return false;

    uint8_t soi[2] = {0xFF, 0xD8};
    if (!iio_cfdata_append(destData, soi, 2)) return false;

    /* Embed APP1 XMP segment if metadata is supplied */
    if (metadata) {
        CFDataRef xmp = CGImageMetadataCreateXMPData(metadata, options);
        if (xmp) {
            static const char xmp_ns[] = "http://ns.adobe.com/xap/1.0/";
            size_t ns_len = sizeof(xmp_ns); /* includes NUL */
            size_t xmp_len = iio_cfdata_length(xmp);
            size_t payload_len = 2 + ns_len + xmp_len;
            if (payload_len <= 0xFFFF) {
                uint8_t app1_hdr[4] = {
                    0xFF, 0xE1,
                    (uint8_t)((payload_len >> 8) & 0xFF),
                    (uint8_t)(payload_len & 0xFF)
                };
                iio_cfdata_append(destData, app1_hdr, 4);
                iio_cfdata_append(destData, (const uint8_t *)xmp_ns, ns_len);
                iio_cfdata_append(destData, iio_cfdata_bytes(xmp), xmp_len);
            }
            iio_cfrelease(xmp);
        }
    }

    uint8_t body[sizeof(g_minimal_jpeg_body)];
    memcpy(body, g_minimal_jpeg_body, sizeof(body));
    /* Patch SOF0 dimensions (offset 75..78 in g_minimal_jpeg_body) */
    size_t w = iio_image_get_width(image);
    size_t h = iio_image_get_height(image);
    if (w > 0 && w <= 0xFFFF && h > 0 && h <= 0xFFFF) {
        body[74] = (uint8_t)((h >> 8) & 0xFF);
        body[75] = (uint8_t)(h & 0xFF);
        body[76] = (uint8_t)((w >> 8) & 0xFF);
        body[77] = (uint8_t)(w & 0xFF);
    }
    return iio_cfdata_append(destData, body, sizeof(body));
}

/* ==========================================================================
 * 10. Incremental CGImageSource, TypeIDs & CGAnimateImageDataWithBlock
 * ========================================================================== */

struct IIOAnimBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    void (*invoke)(void *block_literal, size_t index, CGImageRef image, bool *stop);
    void *descriptor;
    void *user_data;
};

CFTypeID CGImageSourceGetTypeID(void) {
    iio_log("CGImageSourceGetTypeID", "-> 0x49494f53");
    return (CFTypeID)0x49494F53u;
}

CFTypeID CGImageDestinationGetTypeID(void) {
    iio_log("CGImageDestinationGetTypeID", "-> 0x49494f44");
    return (CFTypeID)0x49494F44u;
}

CGImageSourceStatus CGImageSourceGetStatus(CGImageSourceRef isrc) {
    iio_log("CGImageSourceGetStatus", "isrc=%p", (const void *)isrc);
    if (!isrc) return kCGImageStatusUnknownType;
    if (iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) {
        const IIOSource *s = (const IIOSource *)isrc;
        if (s->len == 0) return kCGImageStatusReadingHeader;
        if ((s->hdr.flags & 1u) == 0) return kCGImageStatusIncomplete;
    }
    return kCGImageStatusComplete;
}

CGImageSourceRef CGImageSourceCreateIncremental(CFDictionaryRef options) {
    iio_log("CGImageSourceCreateIncremental", "options=%p", (const void *)options);
    IIOSource *s = (IIOSource *)iio_alloc_obj(sizeof(IIOSource), IIO_KIND_SOURCE);
    if (s) s->hdr.flags = 0; /* not yet finalized */
    return (CGImageSourceRef)s;
}

void CGImageSourceUpdateData(CGImageSourceRef isrc, CFDataRef data, bool final_chunk) {
    size_t dlen = iio_cfdata_length(data);
    const uint8_t *dbytes = iio_cfdata_bytes(data);
    iio_log("CGImageSourceUpdateData", "isrc=%p len=%zu final=%d",
            (const void *)isrc, dlen, (int)final_chunk);
    if (!iio_is_heap_obj(isrc, IIO_KIND_SOURCE)) return;
    IIOSource *s = (IIOSource *)isrc;
    if (dbytes && dlen > 0) {
        uint8_t *nb = (uint8_t *)malloc(dlen);
        if (nb) {
            free(s->bytes);
            memcpy(nb, dbytes, dlen);
            s->bytes = nb;
            s->len = dlen;
        }
    }
    if (final_chunk) {
        s->hdr.flags |= 1u;
    }
}

OSStatus CGAnimateImageDataWithBlock(CFDataRef data, CFDictionaryRef options, void *block) {
    (void)options;
    iio_log("CGAnimateImageDataWithBlock", "data=%p block=%p", (const void *)data, block);
    if (!data || !block) return -22140; /* kCGImageAnimationStatus_ParameterError */
    const uint8_t *bytes = iio_cfdata_bytes(data);
    size_t len = iio_cfdata_length(data);
    if (!bytes || len < 10) return -22141; /* kCGImageAnimationStatus_CorruptInputImage */

    size_t w = 64, h = 64, depth = 8;
    const char *model = "RGB";
    iio_sniff_dimensions(bytes, len, &w, &h, &depth, &model);

    struct IIOAnimBlockLiteral *lit = (struct IIOAnimBlockLiteral *)block;
    if (!lit->invoke) return -22140;

    CGImageRef frame = iio_image_create_rgba(w, h, true);
    if (!frame) return -22144; /* kCGImageAnimationStatus_AllocationFailure */

    bool stop = false;
    for (size_t idx = 0; idx < 2 && !stop; idx++) {
        lit->invoke(lit, idx, frame, &stop);
    }
    iio_cfrelease(frame);
    return 0;
}
