#define _POSIX_C_SOURCE 200809L

#include "cv_internal.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* ============================================================================
 * 1. Structured Diagnostic Call Logger
 * ============================================================================ */

static atomic_uint_fast64_t g_cv_call_count = 0;
static int g_cv_log_stderr = -1; /* -1 = uninitialized, check LUMENWING_CV_LOG */
static pthread_mutex_t g_cv_log_mutex = PTHREAD_MUTEX_INITIALIZER;
static char g_cv_last_func[96] = "";

uint64_t cv_monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

void CVAdditionsSetLogStderr(bool enabled) {
    pthread_mutex_lock(&g_cv_log_mutex);
    g_cv_log_stderr = enabled ? 1 : 0;
    pthread_mutex_unlock(&g_cv_log_mutex);
}

uint64_t CVAdditionsGetLoggedCallCount(void) {
    return atomic_load(&g_cv_call_count);
}

const char *CVAdditionsGetLastLoggedFunction(void) {
    return g_cv_last_func;
}

void CVAdditionsLogCall(const char *func, const char *fmt, ...) {
    atomic_fetch_add(&g_cv_call_count, 1);
    pthread_mutex_lock(&g_cv_log_mutex);
    if (g_cv_log_stderr < 0) {
        const char *env = getenv("LUMENWING_CV_LOG");
        g_cv_log_stderr = (env && *env && strcmp(env, "0") != 0) ? 1 : 0;
    }
    if (func) {
        snprintf(g_cv_last_func, sizeof(g_cv_last_func), "%s", func);
    }
    if (g_cv_log_stderr > 0) {
        fprintf(stderr, "[CoreVideo] %s(", func ? func : "unknown");
        if (fmt && *fmt) {
            va_list ap;
            va_start(ap, fmt);
            vfprintf(stderr, fmt, ap);
            va_end(ap);
        }
        fprintf(stderr, ")\n");
    }
    pthread_mutex_unlock(&g_cv_log_mutex);
}

/* ============================================================================
 * 2. Exported CoreVideo Time & String Constants
 * ============================================================================ */

const CVTime kCVZeroTime = { 0, 1, 0 };
const CVTime kCVIndefiniteTime = { 0, 0, kCVTimeIsIndefinite };

const char * const kCVImageBufferCGColorSpaceKey = "CGColorSpace";
const char * const kCVImageBufferCleanApertureKey = "CVImageBufferCleanAperture";
const char * const kCVImageBufferCleanApertureWidthKey = "Width";
const char * const kCVImageBufferCleanApertureHeightKey = "Height";
const char * const kCVImageBufferCleanApertureHorizontalOffsetKey = "HorizontalOffset";
const char * const kCVImageBufferCleanApertureVerticalOffsetKey = "VerticalOffset";
const char * const kCVImageBufferPreferredCleanApertureKey = "CVImageBufferPreferredCleanAperture";
const char * const kCVImageBufferDisplayDimensionsKey = "CVImageBufferDisplayDimensions";
const char * const kCVImageBufferDisplayWidthKey = "Width";
const char * const kCVImageBufferDisplayHeightKey = "Height";
const char * const kCVImageBufferPixelAspectRatioKey = "CVPixelAspectRatio";
const char * const kCVImageBufferPixelAspectRatioHorizontalSpacingKey = "CVImageBufferPixelAspectRatioHorizontalSpacing";
const char * const kCVImageBufferPixelAspectRatioVerticalSpacingKey = "CVImageBufferPixelAspectRatioVerticalSpacing";
const char * const kCVImageBufferGammaLevelKey = "CVImageBufferGammaLevel";
const char * const kCVImageBufferICCProfileKey = "CVImageBufferICCProfile";
const char * const kCVImageBufferHorizontalDisparityAdjustmentKey = "CVImageBufferHorizontalDisparityAdjustment";

const char * const kCVImageBufferYCbCrMatrixKey = "CVImageBufferYCbCrMatrix";
const char * const kCVImageBufferYCbCrMatrix_ITU_R_709_2 = "ITU_R_709_2";
const char * const kCVImageBufferYCbCrMatrix_ITU_R_601_4 = "ITU_R_601_4";
const char * const kCVImageBufferYCbCrMatrix_SMPTE_240M_1995 = "SMPTE_240M_1995";
const char * const kCVImageBufferYCbCrMatrix_ITU_R_2020 = "ITU_R_2020";

const char * const kCVImageBufferColorPrimariesKey = "CVImageBufferColorPrimaries";
const char * const kCVImageBufferColorPrimaries_ITU_R_709_2 = "ITU_R_709_2";
const char * const kCVImageBufferColorPrimaries_EBU_3213 = "EBU_3213";
const char * const kCVImageBufferColorPrimaries_SMPTE_C = "SMPTE_C";
const char * const kCVImageBufferColorPrimaries_ITU_R_2020 = "ITU_R_2020";
const char * const kCVImageBufferColorPrimaries_P3_D65 = "P3_D65";

const char * const kCVImageBufferTransferFunctionKey = "CVImageBufferTransferFunction";
const char * const kCVImageBufferTransferFunction_ITU_R_709_2 = "ITU_R_709_2";
const char * const kCVImageBufferTransferFunction_SMPTE_240M_1995 = "SMPTE_240M_1995";
const char * const kCVImageBufferTransferFunction_UseGamma = "UseGamma";
const char * const kCVImageBufferTransferFunction_ITU_R_2020 = "ITU_R_2020";
const char * const kCVImageBufferTransferFunction_ITU_R_2100_HLG = "ITU_R_2100_HLG";
const char * const kCVImageBufferTransferFunction_Linear = "Linear";
const char * const kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ = "SMPTE_ST_2084_PQ";
const char * const kCVImageBufferTransferFunction_SMPTE_ST_428_1 = "SMPTE_ST_428_1";
const char * const kCVImageBufferTransferFunction_SMPTE_C = "SMPTE_C";
const char * const kCVImageBufferTransferFunction_sRGB = "IEC_sRGB";

const char * const kCVImageBufferChromaLocationBottomFieldKey = "CVImageBufferChromaLocationBottomField";
const char * const kCVImageBufferChromaLocationTopFieldKey = "CVImageBufferChromaLocationTopField";
const char * const kCVImageBufferChromaLocation_Left = "Left";
const char * const kCVImageBufferChromaLocation_Center = "Center";
const char * const kCVImageBufferChromaLocation_TopLeft = "TopLeft";
const char * const kCVImageBufferChromaLocation_Top = "Top";
const char * const kCVImageBufferChromaLocation_BottomLeft = "BottomLeft";
const char * const kCVImageBufferChromaLocation_Bottom = "Bottom";
const char * const kCVImageBufferChromaLocation_DV420 = "DV 4:2:0";

const char * const kCVPixelBufferPixelFormatTypeKey = "PixelFormatType";
const char * const kCVPixelBufferMemoryAllocatorKey = "MemoryAllocator";
const char * const kCVPixelBufferWidthKey = "Width";
const char * const kCVPixelBufferHeightKey = "Height";
const char * const kCVPixelBufferExtendedPixelsLeftKey = "ExtendedPixelsLeft";
const char * const kCVPixelBufferExtendedPixelsTopKey = "ExtendedPixelsTop";
const char * const kCVPixelBufferExtendedPixelsRightKey = "ExtendedPixelsRight";
const char * const kCVPixelBufferExtendedPixelsBottomKey = "ExtendedPixelsBottom";
const char * const kCVPixelBufferBytesPerRowAlignmentKey = "BytesPerRowAlignment";
const char * const kCVPixelBufferPlaneAlignmentKey = "PlaneAlignment";
const char * const kCVPixelBufferCGBitmapContextCompatibilityKey = "CGBitmapContextCompatibility";
const char * const kCVPixelBufferCGImageCompatibilityKey = "CGImageCompatibility";
const char * const kCVPixelBufferOpenGLCompatibilityKey = "OpenGLCompatibility";
const char * const kCVPixelBufferMetalCompatibilityKey = "MetalCompatibility";
const char * const kCVPixelBufferIOSurfacePropertiesKey = "IOSurfaceProperties";
const char * const kCVPixelBufferIOSurfaceOpenGLTextureCompatibilityKey = "IOSurfaceOpenGLTextureCompatibility";
const char * const kCVPixelBufferIOSurfacePurgeableKey = "IOSurfacePurgeable";

const char * const kCVPixelBufferPoolMinimumBufferCountKey = "MinimumBufferCount";
const char * const kCVPixelBufferPoolMaximumBufferAgeKey = "MaximumBufferAge";
const char * const kCVPixelBufferPoolAllocationThresholdKey = "AllocationThreshold";
const char * const kCVPixelBufferPoolScanFreeIOSurfaces = "ScanFreeIOSurfaces";
const char * const kCVPixelBufferPoolScanUsedIOSurfaces = "ScanUsedIOSurfaces";

const char * const kCVMetalTextureUsage = "MetalTextureUsage";
const char * const kCVMetalTextureCacheMaximumTextureAgeKey = "MaximumTextureAge";

const char * const kCVPixelFormatName = "Name";
const char * const kCVPixelFormatConstant = "PixelFormatConstant";
const char * const kCVPixelFormatFourCC = "FourCC";
const char * const kCVPixelFormatContainsAlpha = "ContainsAlpha";
const char * const kCVPixelFormatContainsYCbCr = "ContainsYCbCr";
const char * const kCVPixelFormatContainsRGB = "ContainsRGB";
const char * const kCVPixelFormatPlanes = "Planes";
const char * const kCVPixelFormatBitsPerBlock = "BitsPerBlock";
const char * const kCVPixelFormatBlockWidth = "BlockWidth";
const char * const kCVPixelFormatBlockHeight = "BlockHeight";
const char * const kCVPixelFormatOpenGLCompatibility = "OpenGLCompatibility";
const char * const kCVPixelFormatMetalCompatibility = "MetalCompatibility";
const char * const kCVPixelFormatComponentRange = "ComponentRange";
const char * const kCVPixelFormatComponentRange_VideoRange = "VideoRange";
const char * const kCVPixelFormatComponentRange_FullRange = "FullRange";
const char * const kCVPixelFormatComponentRange_WideRange = "WideRange";

/* ============================================================================
 * 3. CVDictionary Helper Implementation
 * ============================================================================ */

CVDictionary *CVDictionaryCreateMutable(void) {
    return (CVDictionary *)calloc(1, sizeof(CVDictionary));
}

void CVDictionaryDestroy(CVDictionary *dict) {
    free(dict);
}

static CVDictEntry *cv_dict_slot(CVDictionary *dict, const char *key, bool create) {
    if (!dict || !key || !*key) return NULL;
    for (size_t i = 0; i < dict->count; ++i) {
        if (strcmp(dict->items[i].key, key) == 0) return &dict->items[i];
    }
    if (create && dict->count < CV_DICT_MAX_ITEMS) {
        CVDictEntry *e = &dict->items[dict->count++];
        memset(e, 0, sizeof(*e));
        snprintf(e->key, sizeof(e->key), "%s", key);
        return e;
    }
    return NULL;
}

static const CVDictEntry *cv_dict_find(const CVDictionary *dict, const char *key) {
    if (!dict || !key || !*key) return NULL;
    for (size_t i = 0; i < dict->count; ++i) {
        if (strcmp(dict->items[i].key, key) == 0) return &dict->items[i];
    }
    return NULL;
}

void CVDictionarySetInt(CVDictionary *dict, const char *key, int64_t val) {
    CVDictEntry *e = cv_dict_slot(dict, key, true);
    if (e) { e->kind = CV_VAL_INT; e->int_val = val; e->bool_val = (val != 0); }
}

void CVDictionarySetBool(CVDictionary *dict, const char *key, bool val) {
    CVDictEntry *e = cv_dict_slot(dict, key, true);
    if (e) { e->kind = CV_VAL_BOOL; e->bool_val = val; e->int_val = val ? 1 : 0; }
}

void CVDictionarySetString(CVDictionary *dict, const char *key, const char *val) {
    CVDictEntry *e = cv_dict_slot(dict, key, true);
    if (e) {
        e->kind = CV_VAL_STR;
        snprintf(e->str_val, sizeof(e->str_val), "%s", val ? val : "");
        e->ptr_val = e->str_val;
    }
}

void CVDictionarySetPointer(CVDictionary *dict, const char *key, const void *ptr) {
    CVDictEntry *e = cv_dict_slot(dict, key, true);
    if (e) { e->kind = CV_VAL_PTR; e->ptr_val = ptr; }
}

bool CVDictionaryGetInt(const CVDictionary *dict, const char *key, int64_t *out_val) {
    const CVDictEntry *e = cv_dict_find(dict, key);
    if (!e || (e->kind != CV_VAL_INT && e->kind != CV_VAL_BOOL)) return false;
    if (out_val) *out_val = e->int_val;
    return true;
}

bool CVDictionaryGetBool(const CVDictionary *dict, const char *key, bool *out_val) {
    const CVDictEntry *e = cv_dict_find(dict, key);
    if (!e || (e->kind != CV_VAL_BOOL && e->kind != CV_VAL_INT)) return false;
    if (out_val) *out_val = e->bool_val;
    return true;
}

const char *CVDictionaryGetString(const CVDictionary *dict, const char *key) {
    const CVDictEntry *e = cv_dict_find(dict, key);
    if (!e) return NULL;
    if (e->kind == CV_VAL_STR) return e->str_val;
    if (e->kind == CV_VAL_PTR) return (const char *)e->ptr_val;
    return NULL;
}

const void *CVDictionaryGetPointer(const CVDictionary *dict, const char *key) {
    const CVDictEntry *e = cv_dict_find(dict, key);
    if (!e) return NULL;
    if (e->kind == CV_VAL_PTR || e->kind == CV_VAL_STR) return e->ptr_val;
    return NULL;
}

size_t CVDictionaryGetCount(const CVDictionary *dict) {
    return dict ? dict->count : 0U;
}

/* ============================================================================
 * 4. Host Clock Functions
 * ============================================================================ */

uint64_t CVGetCurrentHostTime(void) {
    uint64_t t = cv_monotonic_ns();
    CVAdditionsLogCall("CVGetCurrentHostTime", "-> %llu", (unsigned long long)t);
    return t;
}

double CVGetHostClockFrequency(void) {
    CVAdditionsLogCall("CVGetHostClockFrequency", "-> 1e9");
    return 1000000000.0;
}

uint32_t CVGetHostClockMinimumTimeDelta(void) {
    CVAdditionsLogCall("CVGetHostClockMinimumTimeDelta", "-> 1");
    return 1U;
}

/* ============================================================================
 * 5. CVBuffer Lifecycle & Attachment Management
 * ============================================================================ */

void cv_buffer_destroy_now(struct __CVBuffer *buf) {
    if (!buf || buf->magic != CV_MAGIC_BUFFER) return;
    if (buf->release_bytes_cb) {
        buf->release_bytes_cb(buf->release_refcon, buf->base_address);
    }
    if (buf->release_planar_cb) {
        buf->release_planar_cb(buf->release_refcon,
                               buf->base_address,
                               buf->data_size,
                               buf->plane_count,
                               buf->planar_ptrs);
    }
    if (buf->owns_memory && buf->owned_allocation) {
        free(buf->owned_allocation);
        buf->owned_allocation = NULL;
    }
    if (buf->owns_iosurface && buf->iosurface) {
        free(buf->iosurface);
        buf->iosurface = NULL;
    }
    if (buf->metal_texture_handle) {
        free(buf->metal_texture_handle);
        buf->metal_texture_handle = NULL;
    }
    if (buf->backing_image) {
        CVBufferRelease(buf->backing_image);
        buf->backing_image = NULL;
    }
    buf->magic = 0;
    pthread_mutex_destroy(&buf->lock);
    free(buf);
}

CVBufferRef CVBufferRetain(CVBufferRef buffer) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER) return NULL;
    atomic_fetch_add(&buffer->refcount, 1);
    CVAdditionsLogCall("CVBufferRetain", "%p", (void *)buffer);
    return buffer;
}

void CVBufferRelease(CVBufferRef buffer) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER) return;
    CVAdditionsLogCall("CVBufferRelease", "%p", (void *)buffer);
    int prev = atomic_fetch_sub(&buffer->refcount, 1);
    if (prev == 1) {
        if (buffer->owning_pool && cv_pool_try_recycle_buffer(buffer)) {
            return;
        }
        cv_buffer_destroy_now(buffer);
    }
}

void CVBufferSetAttachment(CVBufferRef buffer, const char *key, const void *value, CVAttachmentMode attachmentMode) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER || !key || !*key) return;
    CVAdditionsLogCall("CVBufferSetAttachment", "%p, key=%s, mode=%d", (void *)buffer, key, (int)attachmentMode);
    if (!value) {
        CVBufferRemoveAttachment(buffer, key);
        return;
    }
    pthread_mutex_lock(&buffer->lock);
    int free_idx = -1;
    for (int i = 0; i < CV_MAX_ATTACHMENTS; ++i) {
        if (buffer->attachments[i].used && strcmp(buffer->attachments[i].key, key) == 0) {
            buffer->attachments[i].value = value;
            buffer->attachments[i].mode = attachmentMode;
            pthread_mutex_unlock(&buffer->lock);
            return;
        }
        if (!buffer->attachments[i].used && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        buffer->attachments[free_idx].used = true;
        snprintf(buffer->attachments[free_idx].key, sizeof(buffer->attachments[free_idx].key), "%s", key);
        buffer->attachments[free_idx].value = value;
        buffer->attachments[free_idx].mode = attachmentMode;
    }
    pthread_mutex_unlock(&buffer->lock);
}

const void *CVBufferGetAttachment(CVBufferRef buffer, const char *key, CVAttachmentMode *attachmentModeOut) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER || !key || !*key) return NULL;
    CVAdditionsLogCall("CVBufferGetAttachment", "%p, key=%s", (void *)buffer, key);
    const void *found = NULL;
    pthread_mutex_lock(&buffer->lock);
    for (int i = 0; i < CV_MAX_ATTACHMENTS; ++i) {
        if (buffer->attachments[i].used && strcmp(buffer->attachments[i].key, key) == 0) {
            found = buffer->attachments[i].value;
            if (attachmentModeOut) *attachmentModeOut = buffer->attachments[i].mode;
            break;
        }
    }
    pthread_mutex_unlock(&buffer->lock);
    return found;
}

const void *CVBufferCopyAttachment(CVBufferRef buffer, const char *key, CVAttachmentMode *attachmentModeOut) {
    CVAdditionsLogCall("CVBufferCopyAttachment", "%p, key=%s", (void *)buffer, key ? key : "NULL");
    return CVBufferGetAttachment(buffer, key, attachmentModeOut);
}

void CVBufferRemoveAttachment(CVBufferRef buffer, const char *key) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER || !key) return;
    CVAdditionsLogCall("CVBufferRemoveAttachment", "%p, key=%s", (void *)buffer, key);
    pthread_mutex_lock(&buffer->lock);
    for (int i = 0; i < CV_MAX_ATTACHMENTS; ++i) {
        if (buffer->attachments[i].used && strcmp(buffer->attachments[i].key, key) == 0) {
            memset(&buffer->attachments[i], 0, sizeof(buffer->attachments[i]));
            break;
        }
    }
    pthread_mutex_unlock(&buffer->lock);
}

void CVBufferRemoveAllAttachments(CVBufferRef buffer) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER) return;
    CVAdditionsLogCall("CVBufferRemoveAllAttachments", "%p", (void *)buffer);
    pthread_mutex_lock(&buffer->lock);
    memset(buffer->attachments, 0, sizeof(buffer->attachments));
    pthread_mutex_unlock(&buffer->lock);
}

CVDictionary *CVBufferCopyAttachments(CVBufferRef buffer, CVAttachmentMode attachmentMode) {
    CVAdditionsLogCall("CVBufferCopyAttachments", "%p, mode=%d", (void *)buffer, (int)attachmentMode);
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER) return NULL;
    CVDictionary *dict = CVDictionaryCreateMutable();
    if (!dict) return NULL;
    pthread_mutex_lock(&buffer->lock);
    for (int i = 0; i < CV_MAX_ATTACHMENTS; ++i) {
        if (buffer->attachments[i].used && buffer->attachments[i].mode == attachmentMode) {
            CVDictionarySetPointer(dict, buffer->attachments[i].key, buffer->attachments[i].value);
        }
    }
    pthread_mutex_unlock(&buffer->lock);
    return dict;
}

CVDictionary *CVBufferGetAttachments(CVBufferRef buffer, CVAttachmentMode attachmentMode) {
    return CVBufferCopyAttachments(buffer, attachmentMode);
}

void CVBufferSetAttachments(CVBufferRef buffer, const CVDictionary *theAttachments, CVAttachmentMode attachmentMode) {
    if (!buffer || buffer->magic != CV_MAGIC_BUFFER || !theAttachments) return;
    CVAdditionsLogCall("CVBufferSetAttachments", "%p, count=%zu", (void *)buffer, theAttachments->count);
    for (size_t i = 0; i < theAttachments->count; ++i) {
        const CVDictEntry *e = &theAttachments->items[i];
        const void *val = (e->kind == CV_VAL_STR) ? (const void *)e->str_val : e->ptr_val;
        if (val) {
            CVBufferSetAttachment(buffer, e->key, val, attachmentMode);
        }
    }
}

void CVBufferPropagateAttachments(CVBufferRef sourceBuffer, CVBufferRef destinationBuffer) {
    CVAdditionsLogCall("CVBufferPropagateAttachments", "%p -> %p", (void *)sourceBuffer, (void *)destinationBuffer);
    if (!sourceBuffer || !destinationBuffer || sourceBuffer == destinationBuffer) return;
    if (sourceBuffer->magic != CV_MAGIC_BUFFER || destinationBuffer->magic != CV_MAGIC_BUFFER) return;

    CVAttachmentSlot snap[CV_MAX_ATTACHMENTS];
    size_t n = 0;
    pthread_mutex_lock(&sourceBuffer->lock);
    for (int i = 0; i < CV_MAX_ATTACHMENTS; ++i) {
        if (sourceBuffer->attachments[i].used &&
            sourceBuffer->attachments[i].mode == kCVAttachmentMode_ShouldPropagate) {
            snap[n++] = sourceBuffer->attachments[i];
        }
    }
    pthread_mutex_unlock(&sourceBuffer->lock);

    for (size_t i = 0; i < n; ++i) {
        CVBufferSetAttachment(destinationBuffer, snap[i].key, snap[i].value, kCVAttachmentMode_ShouldPropagate);
    }
}

Boolean CVBufferHasAttachment(CVBufferRef buffer, const char *key) {
    return CVBufferGetAttachment(buffer, key, NULL) != NULL ? 1 : 0;
}

/* ============================================================================
 * 6. CVImageBuffer Geometry & ColorSpace Resolution
 * ============================================================================ */

static const char g_cs_srgb[]     = "CGColorSpace:sRGB";
static const char g_cs_rec709[]   = "CGColorSpace:ITU_R_709_2";
static const char g_cs_rec2020[]  = "CGColorSpace:ITU_R_2020";
static const char g_cs_displayp3[] = "CGColorSpace:DisplayP3";

CVSize CVImageBufferGetEncodedSize(CVImageBufferRef imageBuffer) {
    CVAdditionsLogCall("CVImageBufferGetEncodedSize", "%p", (void *)imageBuffer);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER) return (CVSize){0.0, 0.0};
    return (CVSize){(double)imageBuffer->width, (double)imageBuffer->height};
}

CVSize CVImageBufferGetDisplaySize(CVImageBufferRef imageBuffer) {
    CVAdditionsLogCall("CVImageBufferGetDisplaySize", "%p", (void *)imageBuffer);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER) return (CVSize){0.0, 0.0};
    return imageBuffer->display_size;
}

CVRect CVImageBufferGetCleanRect(CVImageBufferRef imageBuffer) {
    CVAdditionsLogCall("CVImageBufferGetCleanRect", "%p", (void *)imageBuffer);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER) return (CVRect){{0.0, 0.0}, {0.0, 0.0}};
    return imageBuffer->clean_rect;
}

Boolean CVImageBufferIsFlipped(CVImageBufferRef imageBuffer) {
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER) return 0;
    return imageBuffer->is_flipped ? 1 : 0;
}

CVReturn CVImageBufferSetCleanAperture(CVImageBufferRef imageBuffer, double width, double height, double hOffset, double vOffset) {
    CVAdditionsLogCall("CVImageBufferSetCleanAperture", "%p, %.1fx%.1f+(%.1f,%.1f)",
                       (void *)imageBuffer, width, height, hOffset, vOffset);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER || width <= 0.0 || height <= 0.0) {
        return kCVReturnInvalidArgument;
    }
    double cx = ((double)imageBuffer->width - width) * 0.5 + hOffset;
    double cy = ((double)imageBuffer->height - height) * 0.5 + vOffset;
    imageBuffer->clean_rect = (CVRect){{cx, cy}, {width, height}};
    return kCVReturnSuccess;
}

CVReturn CVImageBufferSetDisplayDimensions(CVImageBufferRef imageBuffer, double width, double height) {
    CVAdditionsLogCall("CVImageBufferSetDisplayDimensions", "%p, %.1fx%.1f", (void *)imageBuffer, width, height);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER || width <= 0.0 || height <= 0.0) {
        return kCVReturnInvalidArgument;
    }
    imageBuffer->display_size = (CVSize){width, height};
    return kCVReturnSuccess;
}

void *CVImageBufferCreateColorSpaceFromAttachments(const CVDictionary *attachments) {
    CVAdditionsLogCall("CVImageBufferCreateColorSpaceFromAttachments", "%p", (const void *)attachments);
    if (!attachments) return (void *)g_cs_srgb;
    const void *explicit_cs = CVDictionaryGetPointer(attachments, kCVImageBufferCGColorSpaceKey);
    if (explicit_cs) return (void *)explicit_cs;
    const char *prim = CVDictionaryGetString(attachments, kCVImageBufferColorPrimariesKey);
    if (prim) {
        if (strcmp(prim, kCVImageBufferColorPrimaries_P3_D65) == 0) return (void *)g_cs_displayp3;
        if (strcmp(prim, kCVImageBufferColorPrimaries_ITU_R_2020) == 0) return (void *)g_cs_rec2020;
        if (strcmp(prim, kCVImageBufferColorPrimaries_ITU_R_709_2) == 0) return (void *)g_cs_rec709;
    }
    return (void *)g_cs_srgb;
}

void *CVImageBufferGetColorSpace(CVImageBufferRef imageBuffer) {
    CVAdditionsLogCall("CVImageBufferGetColorSpace", "%p", (void *)imageBuffer);
    if (!imageBuffer || imageBuffer->magic != CV_MAGIC_BUFFER) return NULL;
    const void *cs = CVBufferGetAttachment(imageBuffer, kCVImageBufferCGColorSpaceKey, NULL);
    if (cs) return (void *)cs;
    const char *prim = (const char *)CVBufferGetAttachment(imageBuffer, kCVImageBufferColorPrimariesKey, NULL);
    if (prim) {
        if (strcmp(prim, kCVImageBufferColorPrimaries_P3_D65) == 0) return (void *)g_cs_displayp3;
        if (strcmp(prim, kCVImageBufferColorPrimaries_ITU_R_2020) == 0) return (void *)g_cs_rec2020;
        if (strcmp(prim, kCVImageBufferColorPrimaries_ITU_R_709_2) == 0) return (void *)g_cs_rec709;
    }
    return (void *)g_cs_srgb;
}

/* ============================================================================
 * 7. CVPixelFormatDescription Registry & Layout Engine
 * ============================================================================ */

typedef struct CVFormatSpec {
    OSType format;
    const char *name;
    bool is_planar;
    size_t planes;
    size_t plane_bpp[CV_MAX_PLANES];
    size_t plane_h_sub[CV_MAX_PLANES];
    size_t plane_v_sub[CV_MAX_PLANES];
    bool has_alpha;
    bool is_ycbcr;
    const char *range;
} CVFormatSpec;

static const CVFormatSpec g_builtin_formats[] = {
    { kCVPixelFormatType_32BGRA, "BGRA8Unorm", false, 1, {4,0,0,0}, {1,1,1,1}, {1,1,1,1}, true,  false, "FullRange" },
    { kCVPixelFormatType_32ARGB, "ARGB8Unorm", false, 1, {4,0,0,0}, {1,1,1,1}, {1,1,1,1}, true,  false, "FullRange" },
    { kCVPixelFormatType_32RGBA, "RGBA8Unorm", false, 1, {4,0,0,0}, {1,1,1,1}, {1,1,1,1}, true,  false, "FullRange" },
    { kCVPixelFormatType_64RGBAHalf, "RGBA16Float", false, 1, {8,0,0,0}, {1,1,1,1}, {1,1,1,1}, true, false, "WideRange" },
    { kCVPixelFormatType_OneComponent8, "R8Unorm", false, 1, {1,0,0,0}, {1,1,1,1}, {1,1,1,1}, false, false, "FullRange" },
    { kCVPixelFormatType_OneComponent16Half, "R16Float", false, 1, {2,0,0,0}, {1,1,1,1}, {1,1,1,1}, false, false, "WideRange" },
    { kCVPixelFormatType_TwoComponent8, "RG8Unorm", false, 1, {2,0,0,0}, {1,1,1,1}, {1,1,1,1}, false, false, "FullRange" },
    { kCVPixelFormatType_DepthFloat32, "Depth32Float", false, 1, {4,0,0,0}, {1,1,1,1}, {1,1,1,1}, false, false, "FullRange" },
    { kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, "NV12Video", true, 2, {1,2,0,0}, {1,2,1,1}, {1,2,1,1}, false, true, "VideoRange" },
    { kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, "NV12Full", true, 2, {1,2,0,0}, {1,2,1,1}, {1,2,1,1}, false, true, "FullRange" },
    { kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange, "P010Video", true, 2, {2,4,0,0}, {1,2,1,1}, {1,2,1,1}, false, true, "VideoRange" },
    { kCVPixelFormatType_420YpCbCr8Planar, "I420Planar", true, 3, {1,1,1,0}, {1,2,2,1}, {1,2,2,1}, false, true, "VideoRange" }
};

#define CV_MAX_CUSTOM_FORMATS 16
static OSType g_custom_fmt_codes[CV_MAX_CUSTOM_FORMATS];
static CVDictionary g_custom_fmt_dicts[CV_MAX_CUSTOM_FORMATS];
static size_t g_custom_fmt_count = 0;
static pthread_mutex_t g_fmt_mutex = PTHREAD_MUTEX_INITIALIZER;

static const CVFormatSpec *cv_lookup_format(OSType fmt) {
    for (size_t i = 0; i < sizeof(g_builtin_formats) / sizeof(g_builtin_formats[0]); ++i) {
        if (g_builtin_formats[i].format == fmt) return &g_builtin_formats[i];
    }
    return NULL;
}

CVDictionary *CVPixelFormatDescriptionCreateWithPixelFormatType(const void *allocator, OSType pixelFormat) {
    (void)allocator;
    CVAdditionsLogCall("CVPixelFormatDescriptionCreateWithPixelFormatType", "0x%08x", pixelFormat);

    pthread_mutex_lock(&g_fmt_mutex);
    for (size_t i = 0; i < g_custom_fmt_count; ++i) {
        if (g_custom_fmt_codes[i] == pixelFormat) {
            CVDictionary *copy = CVDictionaryCreateMutable();
            if (copy) *copy = g_custom_fmt_dicts[i];
            pthread_mutex_unlock(&g_fmt_mutex);
            return copy;
        }
    }
    pthread_mutex_unlock(&g_fmt_mutex);

    const CVFormatSpec *spec = cv_lookup_format(pixelFormat);
    if (!spec) return NULL;

    CVDictionary *d = CVDictionaryCreateMutable();
    if (!d) return NULL;
    CVDictionarySetString(d, kCVPixelFormatName, spec->name);
    CVDictionarySetInt(d, kCVPixelFormatConstant, (int64_t)spec->format);
    CVDictionarySetInt(d, kCVPixelFormatFourCC, (int64_t)spec->format);
    CVDictionarySetBool(d, kCVPixelFormatContainsAlpha, spec->has_alpha);
    CVDictionarySetBool(d, kCVPixelFormatContainsYCbCr, spec->is_ycbcr);
    CVDictionarySetBool(d, kCVPixelFormatContainsRGB, !spec->is_ycbcr);
    CVDictionarySetInt(d, kCVPixelFormatPlanes, spec->is_planar ? (int64_t)spec->planes : 0);
    CVDictionarySetInt(d, kCVPixelFormatBitsPerBlock, (int64_t)(spec->plane_bpp[0] * 8U));
    CVDictionarySetInt(d, kCVPixelFormatBlockWidth, 1);
    CVDictionarySetInt(d, kCVPixelFormatBlockHeight, 1);
    CVDictionarySetBool(d, kCVPixelFormatOpenGLCompatibility, true);
    CVDictionarySetBool(d, kCVPixelFormatMetalCompatibility, true);
    CVDictionarySetString(d, kCVPixelFormatComponentRange, spec->range);
    return d;
}

void CVPixelFormatDescriptionRegisterDescriptionWithPixelFormatType(const CVDictionary *description, OSType pixelFormat) {
    CVAdditionsLogCall("CVPixelFormatDescriptionRegisterDescriptionWithPixelFormatType", "0x%08x", pixelFormat);
    if (!description) return;
    pthread_mutex_lock(&g_fmt_mutex);
    for (size_t i = 0; i < g_custom_fmt_count; ++i) {
        if (g_custom_fmt_codes[i] == pixelFormat) {
            g_custom_fmt_dicts[i] = *description;
            pthread_mutex_unlock(&g_fmt_mutex);
            return;
        }
    }
    if (g_custom_fmt_count < CV_MAX_CUSTOM_FORMATS) {
        g_custom_fmt_codes[g_custom_fmt_count] = pixelFormat;
        g_custom_fmt_dicts[g_custom_fmt_count] = *description;
        g_custom_fmt_count++;
    }
    pthread_mutex_unlock(&g_fmt_mutex);
}

/* ============================================================================
 * 8. CVPixelBuffer Implementation (Chunky, Planar, External Bytes & IOSurface)
 * ============================================================================ */

static size_t cv_align_up(size_t val, size_t align) {
    if (align <= 1) return val;
    return ((val + align - 1U) / align) * align;
}

static struct __CVBuffer *cv_alloc_empty_buffer(CFTypeID type_id) {
    struct __CVBuffer *b = (struct __CVBuffer *)calloc(1, sizeof(struct __CVBuffer));
    if (!b) return NULL;
    b->magic = CV_MAGIC_BUFFER;
    b->type_id = type_id;
    atomic_init(&b->refcount, 1);
    pthread_mutex_init(&b->lock, NULL);
    return b;
}

CFTypeID CVPixelBufferGetTypeID(void) {
    CVAdditionsLogCall("CVPixelBufferGetTypeID", "");
    return CV_TYPEID_PIXELBUFFER;
}

CVPixelBufferRef CVPixelBufferRetain(CVPixelBufferRef texture) {
    CVAdditionsLogCall("CVPixelBufferRetain", "%p", (void *)texture);
    return CVBufferRetain(texture);
}

void CVPixelBufferRelease(CVPixelBufferRef texture) {
    CVAdditionsLogCall("CVPixelBufferRelease", "%p", (void *)texture);
    CVBufferRelease(texture);
}

CVReturn CVPixelBufferCreate(const void *allocator,
                             size_t width,
                             size_t height,
                             OSType pixelFormatType,
                             const CVDictionary *pixelBufferAttributes,
                             CVPixelBufferRef *pixelBufferOut) {
    (void)allocator;
    CVAdditionsLogCall("CVPixelBufferCreate", "%zux%zu fmt=0x%08x", width, height, pixelFormatType);
    if (!pixelBufferOut) return kCVReturnInvalidArgument;
    *pixelBufferOut = NULL;
    if (width == 0 || height == 0) return kCVReturnInvalidSize;

    const CVFormatSpec *spec = cv_lookup_format(pixelFormatType);
    if (!spec) return kCVReturnInvalidPixelFormat;

    size_t row_align = 64U;
    size_t plane_align = 64U;
    size_t ext_l = 0, ext_r = 0, ext_t = 0, ext_b = 0;
    int64_t tmp = 0;
    if (pixelBufferAttributes) {
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferBytesPerRowAlignmentKey, &tmp) && tmp > 0)
            row_align = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferPlaneAlignmentKey, &tmp) && tmp > 0)
            plane_align = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferExtendedPixelsLeftKey, &tmp) && tmp > 0)
            ext_l = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferExtendedPixelsRightKey, &tmp) && tmp > 0)
            ext_r = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferExtendedPixelsTopKey, &tmp) && tmp > 0)
            ext_t = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferExtendedPixelsBottomKey, &tmp) && tmp > 0)
            ext_b = (size_t)tmp;
    }

    struct __CVBuffer *pb = cv_alloc_empty_buffer(CV_TYPEID_PIXELBUFFER);
    if (!pb) return kCVReturnAllocationFailed;

    pb->width = width;
    pb->height = height;
    pb->pixel_format = pixelFormatType;
    pb->is_planar = spec->is_planar;
    pb->plane_count = spec->is_planar ? spec->planes : 0U;
    pb->ext_left = ext_l; pb->ext_right = ext_r;
    pb->ext_top = ext_t;  pb->ext_bottom = ext_b;
    pb->clean_rect = (CVRect){{0.0, 0.0}, {(double)width, (double)height}};
    pb->display_size = (CVSize){(double)width, (double)height};

    size_t padded_w = width + ext_l + ext_r;
    size_t padded_h = height + ext_t + ext_b;
    size_t plane_offsets[CV_MAX_PLANES] = {0};
    size_t total_bytes = 0;

    if (!spec->is_planar) {
        size_t bpr = cv_align_up(padded_w * spec->plane_bpp[0], row_align);
        total_bytes = bpr * padded_h;
        pb->bytes_per_row = bpr;
    } else {
        for (size_t p = 0; p < spec->planes; ++p) {
            total_bytes = cv_align_up(total_bytes, plane_align);
            plane_offsets[p] = total_bytes;
            size_t pw = (padded_w + spec->plane_h_sub[p] - 1U) / spec->plane_h_sub[p];
            size_t ph = (padded_h + spec->plane_v_sub[p] - 1U) / spec->plane_v_sub[p];
            size_t bpr = cv_align_up(pw * spec->plane_bpp[p], row_align);
            pb->planes[p].width = (width + spec->plane_h_sub[p] - 1U) / spec->plane_h_sub[p];
            pb->planes[p].height = (height + spec->plane_v_sub[p] - 1U) / spec->plane_v_sub[p];
            pb->planes[p].bytes_per_row = bpr;
            total_bytes += bpr * ph;
        }
        pb->bytes_per_row = pb->planes[0].bytes_per_row;
    }

    void *mem = NULL;
    size_t alloc_sz = cv_align_up(total_bytes ? total_bytes : 64U, 64U);
    if (posix_memalign(&mem, 64U, alloc_sz) != 0 || !mem) {
        cv_buffer_destroy_now(pb);
        return kCVReturnAllocationFailed;
    }
    memset(mem, 0, alloc_sz);
    pb->owned_allocation = mem;
    pb->owns_memory = true;
    pb->data_size = total_bytes;

    if (!spec->is_planar) {
        pb->base_address = (uint8_t *)mem + ext_t * pb->bytes_per_row + ext_l * spec->plane_bpp[0];
    } else {
        pb->base_address = mem;
        for (size_t p = 0; p < spec->planes; ++p) {
            pb->planes[p].base_address = (uint8_t *)mem + plane_offsets[p];
        }
    }

    if (pixelBufferAttributes && CVDictionaryGetPointer(pixelBufferAttributes, kCVPixelBufferIOSurfacePropertiesKey) != NULL) {
        uint64_t *surf_stub = (uint64_t *)calloc(4, sizeof(uint64_t));
        if (surf_stub) {
            surf_stub[0] = 0x494F5346554C4C00ULL; /* 'IOSFULL\0' */
            surf_stub[1] = width;
            surf_stub[2] = height;
            surf_stub[3] = pixelFormatType;
            pb->iosurface = surf_stub;
            pb->owns_iosurface = true;
        }
    }

    *pixelBufferOut = pb;
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferCreateWithBytes(const void *allocator,
                                      size_t width,
                                      size_t height,
                                      OSType pixelFormatType,
                                      void *baseAddress,
                                      size_t bytesPerRow,
                                      CVPixelBufferReleaseBytesCallback releaseCallback,
                                      void *releaseRefCon,
                                      const CVDictionary *pixelBufferAttributes,
                                      CVPixelBufferRef *pixelBufferOut) {
    (void)allocator;
    (void)pixelBufferAttributes;
    CVAdditionsLogCall("CVPixelBufferCreateWithBytes", "%zux%zu base=%p bpr=%zu", width, height, baseAddress, bytesPerRow);
    if (!pixelBufferOut || !baseAddress) return kCVReturnInvalidArgument;
    *pixelBufferOut = NULL;
    if (width == 0 || height == 0 || bytesPerRow == 0) return kCVReturnInvalidSize;
    const CVFormatSpec *spec = cv_lookup_format(pixelFormatType);
    if (!spec || spec->is_planar) return kCVReturnInvalidPixelFormat;

    struct __CVBuffer *pb = cv_alloc_empty_buffer(CV_TYPEID_PIXELBUFFER);
    if (!pb) return kCVReturnAllocationFailed;
    pb->width = width;
    pb->height = height;
    pb->pixel_format = pixelFormatType;
    pb->is_planar = false;
    pb->plane_count = 0;
    pb->base_address = baseAddress;
    pb->bytes_per_row = bytesPerRow;
    pb->data_size = bytesPerRow * height;
    pb->owns_memory = false;
    pb->release_bytes_cb = releaseCallback;
    pb->release_refcon = releaseRefCon;
    pb->clean_rect = (CVRect){{0.0, 0.0}, {(double)width, (double)height}};
    pb->display_size = (CVSize){(double)width, (double)height};
    *pixelBufferOut = pb;
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferCreateWithPlanarBytes(const void *allocator,
                                            size_t width,
                                            size_t height,
                                            OSType pixelFormatType,
                                            void *dataPtr,
                                            size_t dataSize,
                                            size_t numberOfPlanes,
                                            void *planeBaseAddress[],
                                            size_t planeWidth[],
                                            size_t planeHeight[],
                                            size_t planeBytesPerRow[],
                                            CVPixelBufferReleasePlanarBytesCallback releaseCallback,
                                            void *releaseRefCon,
                                            const CVDictionary *pixelBufferAttributes,
                                            CVPixelBufferRef *pixelBufferOut) {
    (void)allocator;
    (void)pixelBufferAttributes;
    CVAdditionsLogCall("CVPixelBufferCreateWithPlanarBytes", "%zux%zu planes=%zu", width, height, numberOfPlanes);
    if (!pixelBufferOut || numberOfPlanes == 0 || numberOfPlanes > CV_MAX_PLANES) return kCVReturnInvalidArgument;
    if (!planeBaseAddress || !planeWidth || !planeHeight || !planeBytesPerRow) return kCVReturnInvalidArgument;
    if (width == 0 || height == 0) return kCVReturnInvalidSize;

    struct __CVBuffer *pb = cv_alloc_empty_buffer(CV_TYPEID_PIXELBUFFER);
    if (!pb) return kCVReturnAllocationFailed;
    pb->width = width;
    pb->height = height;
    pb->pixel_format = pixelFormatType;
    pb->is_planar = true;
    pb->plane_count = numberOfPlanes;
    pb->base_address = dataPtr ? dataPtr : planeBaseAddress[0];
    pb->bytes_per_row = planeBytesPerRow[0];
    size_t computed_sz = 0;
    for (size_t p = 0; p < numberOfPlanes; ++p) {
        pb->planes[p].width = planeWidth[p];
        pb->planes[p].height = planeHeight[p];
        pb->planes[p].bytes_per_row = planeBytesPerRow[p];
        pb->planes[p].base_address = planeBaseAddress[p];
        pb->planar_ptrs[p] = planeBaseAddress[p];
        computed_sz += planeBytesPerRow[p] * planeHeight[p];
    }
    pb->data_size = dataSize ? dataSize : computed_sz;
    pb->owns_memory = false;
    pb->release_planar_cb = releaseCallback;
    pb->release_refcon = releaseRefCon;
    pb->clean_rect = (CVRect){{0.0, 0.0}, {(double)width, (double)height}};
    pb->display_size = (CVSize){(double)width, (double)height};
    *pixelBufferOut = pb;
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferCreateWithIOSurface(const void *allocator,
                                          void *surface,
                                          const CVDictionary *pixelBufferAttributes,
                                          CVPixelBufferRef *pixelBufferOut) {
    CVAdditionsLogCall("CVPixelBufferCreateWithIOSurface", "surface=%p", surface);
    if (!pixelBufferOut || !surface) return kCVReturnInvalidArgument;
    size_t w = 256, h = 256;
    OSType fmt = kCVPixelFormatType_32BGRA;
    int64_t tmp = 0;
    if (pixelBufferAttributes) {
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferWidthKey, &tmp) && tmp > 0) w = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferHeightKey, &tmp) && tmp > 0) h = (size_t)tmp;
        if (CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferPixelFormatTypeKey, &tmp) && tmp > 0) fmt = (OSType)tmp;
    }
    CVReturn rc = CVPixelBufferCreate(allocator, w, h, fmt, pixelBufferAttributes, pixelBufferOut);
    if (rc == kCVReturnSuccess && *pixelBufferOut) {
        if ((*pixelBufferOut)->owns_iosurface && (*pixelBufferOut)->iosurface) {
            free((*pixelBufferOut)->iosurface);
        }
        (*pixelBufferOut)->iosurface = surface;
        (*pixelBufferOut)->owns_iosurface = false;
    }
    return rc;
}

CVReturn CVPixelBufferCreateResolvedAttributesDictionary(const void *allocator,
                                                         const CVDictionary * const *attributes,
                                                         size_t count,
                                                         CVDictionary **resolvedDictionaryOut) {
    (void)allocator;
    CVAdditionsLogCall("CVPixelBufferCreateResolvedAttributesDictionary", "count=%zu", count);
    if (!resolvedDictionaryOut) return kCVReturnInvalidArgument;
    CVDictionary *merged = CVDictionaryCreateMutable();
    if (!merged) return kCVReturnAllocationFailed;
    for (size_t i = 0; i < count && attributes; ++i) {
        const CVDictionary *src = attributes[i];
        if (!src) continue;
        for (size_t j = 0; j < src->count; ++j) {
            const CVDictEntry *e = &src->items[j];
            if (e->kind == CV_VAL_INT) CVDictionarySetInt(merged, e->key, e->int_val);
            else if (e->kind == CV_VAL_BOOL) CVDictionarySetBool(merged, e->key, e->bool_val);
            else if (e->kind == CV_VAL_STR) CVDictionarySetString(merged, e->key, e->str_val);
            else if (e->kind == CV_VAL_PTR) CVDictionarySetPointer(merged, e->key, e->ptr_val);
        }
    }
    *resolvedDictionaryOut = merged;
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferLockBaseAddress(CVPixelBufferRef pixelBuffer, CVPixelBufferLockFlags lockFlags) {
    CVAdditionsLogCall("CVPixelBufferLockBaseAddress", "%p, flags=0x%llx", (void *)pixelBuffer, (unsigned long long)lockFlags);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&pixelBuffer->lock);
    pixelBuffer->lock_count++;
    pixelBuffer->lock_flags = lockFlags;
    pthread_mutex_unlock(&pixelBuffer->lock);
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferUnlockBaseAddress(CVPixelBufferRef pixelBuffer, CVPixelBufferLockFlags unlockFlags) {
    (void)unlockFlags;
    CVAdditionsLogCall("CVPixelBufferUnlockBaseAddress", "%p", (void *)pixelBuffer);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&pixelBuffer->lock);
    if (pixelBuffer->lock_count <= 0) {
        pthread_mutex_unlock(&pixelBuffer->lock);
        return kCVReturnInvalidArgument;
    }
    pixelBuffer->lock_count--;
    pthread_mutex_unlock(&pixelBuffer->lock);
    return kCVReturnSuccess;
}

size_t CVPixelBufferGetWidth(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetWidth", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->width : 0U;
}

size_t CVPixelBufferGetHeight(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetHeight", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->height : 0U;
}

OSType CVPixelBufferGetPixelFormatType(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetPixelFormatType", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->pixel_format : 0U;
}

void *CVPixelBufferGetBaseAddress(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetBaseAddress", "%p", (void *)pixelBuffer);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return NULL;
    return (pixelBuffer->lock_count > 0) ? pixelBuffer->base_address : NULL;
}

size_t CVPixelBufferGetBytesPerRow(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetBytesPerRow", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->bytes_per_row : 0U;
}

size_t CVPixelBufferGetDataSize(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetDataSize", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->data_size : 0U;
}

Boolean CVPixelBufferIsPlanar(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferIsPlanar", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER && pixelBuffer->is_planar) ? 1 : 0;
}

size_t CVPixelBufferGetPlaneCount(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetPlaneCount", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->plane_count : 0U;
}

size_t CVPixelBufferGetWidthOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex) {
    CVAdditionsLogCall("CVPixelBufferGetWidthOfPlane", "%p, plane=%zu", (void *)pixelBuffer, planeIndex);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return 0U;
    if (!pixelBuffer->is_planar) return (planeIndex == 0) ? pixelBuffer->width : 0U;
    return (planeIndex < pixelBuffer->plane_count) ? pixelBuffer->planes[planeIndex].width : 0U;
}

size_t CVPixelBufferGetHeightOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex) {
    CVAdditionsLogCall("CVPixelBufferGetHeightOfPlane", "%p, plane=%zu", (void *)pixelBuffer, planeIndex);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return 0U;
    if (!pixelBuffer->is_planar) return (planeIndex == 0) ? pixelBuffer->height : 0U;
    return (planeIndex < pixelBuffer->plane_count) ? pixelBuffer->planes[planeIndex].height : 0U;
}

void *CVPixelBufferGetBaseAddressOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex) {
    CVAdditionsLogCall("CVPixelBufferGetBaseAddressOfPlane", "%p, plane=%zu", (void *)pixelBuffer, planeIndex);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER || pixelBuffer->lock_count <= 0) return NULL;
    if (!pixelBuffer->is_planar) return (planeIndex == 0) ? pixelBuffer->base_address : NULL;
    return (planeIndex < pixelBuffer->plane_count) ? pixelBuffer->planes[planeIndex].base_address : NULL;
}

size_t CVPixelBufferGetBytesPerRowOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex) {
    CVAdditionsLogCall("CVPixelBufferGetBytesPerRowOfPlane", "%p, plane=%zu", (void *)pixelBuffer, planeIndex);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return 0U;
    if (!pixelBuffer->is_planar) return (planeIndex == 0) ? pixelBuffer->bytes_per_row : 0U;
    return (planeIndex < pixelBuffer->plane_count) ? pixelBuffer->planes[planeIndex].bytes_per_row : 0U;
}

void CVPixelBufferGetExtendedPixels(CVPixelBufferRef pixelBuffer,
                                    size_t *extraColumnsOnLeft,
                                    size_t *extraColumnsOnRight,
                                    size_t *extraRowsOnTop,
                                    size_t *extraRowsOnBottom) {
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return;
    if (extraColumnsOnLeft) *extraColumnsOnLeft = pixelBuffer->ext_left;
    if (extraColumnsOnRight) *extraColumnsOnRight = pixelBuffer->ext_right;
    if (extraRowsOnTop) *extraRowsOnTop = pixelBuffer->ext_top;
    if (extraRowsOnBottom) *extraRowsOnBottom = pixelBuffer->ext_bottom;
}

CVReturn CVPixelBufferFillExtendedPixels(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferFillExtendedPixels", "%p", (void *)pixelBuffer);
    if (!pixelBuffer || pixelBuffer->magic != CV_MAGIC_BUFFER) return kCVReturnInvalidArgument;
    return kCVReturnSuccess;
}

void *CVPixelBufferGetIOSurface(CVPixelBufferRef pixelBuffer) {
    CVAdditionsLogCall("CVPixelBufferGetIOSurface", "%p", (void *)pixelBuffer);
    return (pixelBuffer && pixelBuffer->magic == CV_MAGIC_BUFFER) ? pixelBuffer->iosurface : NULL;
}
