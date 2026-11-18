#define _POSIX_C_SOURCE 200809L

#include "cv_internal.h"

#include <stdlib.h>
#include <string.h>

/* ============================================================================
 * 1. Recycling CVPixelBufferPool Implementation
 * ============================================================================ */

#define CV_POOL_MAX_FREE   64
#define CV_POOL_MAX_ACTIVE 128

struct __CVPixelBufferPool {
    uint32_t magic;
    CFTypeID type_id;
    atomic_int refcount;
    pthread_mutex_t lock;
    bool destroyed;

    CVDictionary pool_attrs;
    CVDictionary pb_attrs;
    size_t width;
    size_t height;
    OSType pixel_format;

    CVPixelBufferRef free_list[CV_POOL_MAX_FREE];
    size_t free_count;

    CVPixelBufferRef active_list[CV_POOL_MAX_ACTIVE];
    size_t active_count;
};

CFTypeID CVPixelBufferPoolGetTypeID(void) {
    CVAdditionsLogCall("CVPixelBufferPoolGetTypeID", "");
    return CV_TYPEID_PIXELBUFFERPOOL;
}

CVPixelBufferPoolRef CVPixelBufferPoolRetain(CVPixelBufferPoolRef pool) {
    if (!pool || pool->magic != CV_MAGIC_POOL) return NULL;
    atomic_fetch_add(&pool->refcount, 1);
    CVAdditionsLogCall("CVPixelBufferPoolRetain", "%p", (void *)pool);
    return pool;
}

static void cv_pool_destroy_if_idle_locked(CVPixelBufferPoolRef pool) {
    /* Caller holds pool->lock; unlocks and frees if destroyed && active_count == 0 */
    if (!pool->destroyed || pool->active_count != 0) {
        pthread_mutex_unlock(&pool->lock);
        return;
    }
    for (size_t i = 0; i < pool->free_count; ++i) {
        CVPixelBufferRef b = pool->free_list[i];
        b->owning_pool = NULL;
        cv_buffer_destroy_now(b);
    }
    pool->free_count = 0;
    pool->magic = 0;
    pthread_mutex_unlock(&pool->lock);
    pthread_mutex_destroy(&pool->lock);
    free(pool);
}

void CVPixelBufferPoolRelease(CVPixelBufferPoolRef pool) {
    if (!pool || pool->magic != CV_MAGIC_POOL) return;
    CVAdditionsLogCall("CVPixelBufferPoolRelease", "%p", (void *)pool);
    int prev = atomic_fetch_sub(&pool->refcount, 1);
    if (prev == 1) {
        pthread_mutex_lock(&pool->lock);
        pool->destroyed = true;
        for (size_t i = 0; i < pool->free_count; ++i) {
            CVPixelBufferRef b = pool->free_list[i];
            b->owning_pool = NULL;
            cv_buffer_destroy_now(b);
        }
        pool->free_count = 0;
        cv_pool_destroy_if_idle_locked(pool);
    }
}

bool cv_pool_try_recycle_buffer(CVPixelBufferRef buf) {
    CVPixelBufferPoolRef pool = buf ? buf->owning_pool : NULL;
    if (!pool || pool->magic != CV_MAGIC_POOL) return false;

    pthread_mutex_lock(&pool->lock);
    for (size_t i = 0; i < pool->active_count; ++i) {
        if (pool->active_list[i] == buf) {
            pool->active_list[i] = pool->active_list[--pool->active_count];
            break;
        }
    }

    if (pool->destroyed || pool->free_count >= CV_POOL_MAX_FREE) {
        buf->owning_pool = NULL;
        cv_pool_destroy_if_idle_locked(pool);
        return false;
    }

    memset(buf->attachments, 0, sizeof(buf->attachments));
    buf->lock_count = 0;
    buf->lock_flags = 0;
    pool->free_list[pool->free_count++] = buf;
    pthread_mutex_unlock(&pool->lock);
    return true;
}

CVReturn CVPixelBufferPoolCreate(const void *allocator,
                                 const CVDictionary *poolAttributes,
                                 const CVDictionary *pixelBufferAttributes,
                                 CVPixelBufferPoolRef *poolOut) {
    (void)allocator;
    CVAdditionsLogCall("CVPixelBufferPoolCreate", "pbAttrs=%p", (const void *)pixelBufferAttributes);
    if (!poolOut || !pixelBufferAttributes) return kCVReturnInvalidArgument;
    *poolOut = NULL;

    int64_t w = 0, h = 0, fmt = (int64_t)kCVPixelFormatType_32BGRA;
    if (!CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferWidthKey, &w) || w <= 0 ||
        !CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferHeightKey, &h) || h <= 0) {
        return kCVReturnInvalidPixelBufferAttributes;
    }
    CVDictionaryGetInt(pixelBufferAttributes, kCVPixelBufferPixelFormatTypeKey, &fmt);

    struct __CVPixelBufferPool *pool = (struct __CVPixelBufferPool *)calloc(1, sizeof(struct __CVPixelBufferPool));
    if (!pool) return kCVReturnPoolAllocationFailed;
    pool->magic = CV_MAGIC_POOL;
    pool->type_id = CV_TYPEID_PIXELBUFFERPOOL;
    atomic_init(&pool->refcount, 1);
    pthread_mutex_init(&pool->lock, NULL);
    if (poolAttributes) pool->pool_attrs = *poolAttributes;
    pool->pb_attrs = *pixelBufferAttributes;
    pool->width = (size_t)w;
    pool->height = (size_t)h;
    pool->pixel_format = (OSType)fmt;

    /* Pre-warm minimum buffer count if requested */
    int64_t min_count = 0;
    if (poolAttributes && CVDictionaryGetInt(poolAttributes, kCVPixelBufferPoolMinimumBufferCountKey, &min_count)) {
        if (min_count > (int64_t)CV_POOL_MAX_FREE) min_count = (int64_t)CV_POOL_MAX_FREE;
        for (int64_t i = 0; i < min_count; ++i) {
            CVPixelBufferRef pre = NULL;
            if (CVPixelBufferCreate(NULL, pool->width, pool->height, pool->pixel_format, &pool->pb_attrs, &pre) == kCVReturnSuccess && pre) {
                atomic_store(&pre->refcount, 0);
                pre->owning_pool = pool;
                pool->free_list[pool->free_count++] = pre;
            }
        }
    }

    *poolOut = pool;
    return kCVReturnSuccess;
}

const CVDictionary *CVPixelBufferPoolGetAttributes(CVPixelBufferPoolRef pool) {
    CVAdditionsLogCall("CVPixelBufferPoolGetAttributes", "%p", (void *)pool);
    return (pool && pool->magic == CV_MAGIC_POOL) ? &pool->pool_attrs : NULL;
}

const CVDictionary *CVPixelBufferPoolGetPixelBufferAttributes(CVPixelBufferPoolRef pool) {
    CVAdditionsLogCall("CVPixelBufferPoolGetPixelBufferAttributes", "%p", (void *)pool);
    return (pool && pool->magic == CV_MAGIC_POOL) ? &pool->pb_attrs : NULL;
}

CVReturn CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(const void *allocator,
                                                             CVPixelBufferPoolRef pool,
                                                             const CVDictionary *auxAttributes,
                                                             CVPixelBufferRef *pixelBufferOut) {
    (void)allocator;
    CVAdditionsLogCall("CVPixelBufferPoolCreatePixelBufferWithAuxAttributes", "pool=%p", (void *)pool);
    if (!pool || pool->magic != CV_MAGIC_POOL || !pixelBufferOut) return kCVReturnInvalidArgument;
    *pixelBufferOut = NULL;

    pthread_mutex_lock(&pool->lock);
    int64_t threshold = 0;
    if ((auxAttributes && CVDictionaryGetInt(auxAttributes, kCVPixelBufferPoolAllocationThresholdKey, &threshold) && threshold > 0) ||
        CVDictionaryGetInt(&pool->pool_attrs, kCVPixelBufferPoolAllocationThresholdKey, &threshold)) {
        if (threshold > 0 && (int64_t)pool->active_count >= threshold) {
            pthread_mutex_unlock(&pool->lock);
            return kCVReturnWouldExceedAllocationThreshold;
        }
    }

    CVPixelBufferRef buf = NULL;
    if (pool->free_count > 0) {
        buf = pool->free_list[--pool->free_count];
        atomic_store(&buf->refcount, 1);
        if (pool->active_count < CV_POOL_MAX_ACTIVE) {
            pool->active_list[pool->active_count++] = buf;
        }
        pthread_mutex_unlock(&pool->lock);
        *pixelBufferOut = buf;
        return kCVReturnSuccess;
    }
    pthread_mutex_unlock(&pool->lock);

    CVReturn rc = CVPixelBufferCreate(NULL, pool->width, pool->height, pool->pixel_format, &pool->pb_attrs, &buf);
    if (rc != kCVReturnSuccess || !buf) return rc;

    pthread_mutex_lock(&pool->lock);
    buf->owning_pool = pool;
    if (pool->active_count < CV_POOL_MAX_ACTIVE) {
        pool->active_list[pool->active_count++] = buf;
    }
    pthread_mutex_unlock(&pool->lock);

    *pixelBufferOut = buf;
    return kCVReturnSuccess;
}

CVReturn CVPixelBufferPoolCreatePixelBuffer(const void *allocator,
                                            CVPixelBufferPoolRef pixelBufferPool,
                                            CVPixelBufferRef *pixelBufferOut) {
    CVAdditionsLogCall("CVPixelBufferPoolCreatePixelBuffer", "pool=%p", (void *)pixelBufferPool);
    return CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(allocator, pixelBufferPool, NULL, pixelBufferOut);
}

void CVPixelBufferPoolFlush(CVPixelBufferPoolRef pool, CVOptionFlags options) {
    (void)options;
    CVAdditionsLogCall("CVPixelBufferPoolFlush", "pool=%p, opts=0x%llx", (void *)pool, (unsigned long long)options);
    if (!pool || pool->magic != CV_MAGIC_POOL) return;

    CVPixelBufferRef to_free[CV_POOL_MAX_FREE];
    size_t n = 0;
    pthread_mutex_lock(&pool->lock);
    n = pool->free_count;
    for (size_t i = 0; i < n; ++i) {
        to_free[i] = pool->free_list[i];
        to_free[i]->owning_pool = NULL;
    }
    pool->free_count = 0;
    pthread_mutex_unlock(&pool->lock);

    for (size_t i = 0; i < n; ++i) {
        cv_buffer_destroy_now(to_free[i]);
    }
}

size_t CVPixelBufferPoolScanIOSurfacesWithOptions(CVPixelBufferPoolRef pool,
                                                  const char *scanOption,
                                                  void (*visitor)(void *iosurface, void *ctx),
                                                  void *ctx) {
    CVAdditionsLogCall("CVPixelBufferPoolScanIOSurfacesWithOptions", "pool=%p, opt=%s",
                       (void *)pool, scanOption ? scanOption : "all");
    if (!pool || pool->magic != CV_MAGIC_POOL) return 0U;

    bool scan_free = !scanOption || strcmp(scanOption, kCVPixelBufferPoolScanFreeIOSurfaces) == 0;
    bool scan_used = !scanOption || strcmp(scanOption, kCVPixelBufferPoolScanUsedIOSurfaces) == 0;
    void *surfaces[CV_POOL_MAX_FREE + CV_POOL_MAX_ACTIVE];
    size_t count = 0;

    pthread_mutex_lock(&pool->lock);
    if (scan_free) {
        for (size_t i = 0; i < pool->free_count; ++i) {
            if (pool->free_list[i]->iosurface) surfaces[count++] = pool->free_list[i]->iosurface;
        }
    }
    if (scan_used) {
        for (size_t i = 0; i < pool->active_count; ++i) {
            if (pool->active_list[i]->iosurface) surfaces[count++] = pool->active_list[i]->iosurface;
        }
    }
    pthread_mutex_unlock(&pool->lock);

    if (visitor) {
        for (size_t i = 0; i < count; ++i) visitor(surfaces[i], ctx);
    }
    return count;
}

/* ============================================================================
 * 2. CVMetalTexture & CVMetalTextureCache Implementation
 * ============================================================================ */

typedef struct CVMetalTextureDescriptorStub {
    uint64_t magic;
    void *metal_device;
    uint32_t mtl_pixel_format;
    size_t width;
    size_t height;
    size_t plane_index;
    size_t bytes_per_row;
    void *base_address;
} CVMetalTextureDescriptorStub;

#define CV_MTLCACHE_MAX_TEXTURES 64

struct __CVMetalTextureCache {
    uint32_t magic;
    CFTypeID type_id;
    atomic_int refcount;
    pthread_mutex_t lock;
    void *metal_device;
    CVMetalTextureRef cached[CV_MTLCACHE_MAX_TEXTURES];
    size_t cached_count;
};

CFTypeID CVMetalTextureGetTypeID(void) {
    CVAdditionsLogCall("CVMetalTextureGetTypeID", "");
    return CV_TYPEID_METALTEXTURE;
}

CFTypeID CVMetalTextureCacheGetTypeID(void) {
    CVAdditionsLogCall("CVMetalTextureCacheGetTypeID", "");
    return CV_TYPEID_MTLTEXCACHE;
}

void *CVMetalTextureGetTexture(CVMetalTextureRef image) {
    CVAdditionsLogCall("CVMetalTextureGetTexture", "%p", (void *)image);
    if (!image || image->magic != CV_MAGIC_BUFFER || image->type_id != CV_TYPEID_METALTEXTURE) return NULL;
    return image->metal_texture_handle;
}

Boolean CVMetalTextureIsFlipped(CVMetalTextureRef image) {
    if (!image || image->magic != CV_MAGIC_BUFFER) return 0;
    return image->is_flipped ? 1 : 0;
}

void CVMetalTextureGetCleanTexCoords(CVMetalTextureRef image,
                                     float lowerLeft[2],
                                     float lowerRight[2],
                                     float upperRight[2],
                                     float upperLeft[2]) {
    CVAdditionsLogCall("CVMetalTextureGetCleanTexCoords", "%p", (void *)image);
    float u0 = 0.0f, v0 = 0.0f, u1 = 1.0f, v1 = 1.0f;
    if (image && image->magic == CV_MAGIC_BUFFER && image->width > 0 && image->height > 0) {
        u0 = (float)(image->clean_rect.origin.x / (double)image->width);
        v0 = (float)(image->clean_rect.origin.y / (double)image->height);
        u1 = (float)((image->clean_rect.origin.x + image->clean_rect.size.width) / (double)image->width);
        v1 = (float)((image->clean_rect.origin.y + image->clean_rect.size.height) / (double)image->height);
    }
    if (lowerLeft)  { lowerLeft[0]  = u0; lowerLeft[1]  = v1; }
    if (lowerRight) { lowerRight[0] = u1; lowerRight[1] = v1; }
    if (upperRight) { upperRight[0] = u1; upperRight[1] = v0; }
    if (upperLeft)  { upperLeft[0]  = u0; upperLeft[1]  = v0; }
}

CVReturn CVMetalTextureCacheCreate(const void *allocator,
                                   const CVDictionary *cacheAttributes,
                                   void *metalDevice,
                                   const CVDictionary *textureAttributes,
                                   CVMetalTextureCacheRef *cacheOut) {
    (void)allocator;
    (void)cacheAttributes;
    (void)textureAttributes;
    CVAdditionsLogCall("CVMetalTextureCacheCreate", "device=%p", metalDevice);
    if (!cacheOut) return kCVReturnInvalidArgument;
    *cacheOut = NULL;

    struct __CVMetalTextureCache *cache =
        (struct __CVMetalTextureCache *)calloc(1, sizeof(struct __CVMetalTextureCache));
    if (!cache) return kCVReturnAllocationFailed;
    cache->magic = CV_MAGIC_MTLCACHE;
    cache->type_id = CV_TYPEID_MTLTEXCACHE;
    atomic_init(&cache->refcount, 1);
    pthread_mutex_init(&cache->lock, NULL);
    cache->metal_device = metalDevice ? metalDevice : (void *)(uintptr_t)0x4D544C44ULL;
    *cacheOut = cache;
    return kCVReturnSuccess;
}

CVReturn CVMetalTextureCacheCreateTextureFromImage(const void *allocator,
                                                   CVMetalTextureCacheRef textureCache,
                                                   CVImageBufferRef sourceImage,
                                                   const CVDictionary *textureAttributes,
                                                   uint32_t pixelFormat,
                                                   size_t width,
                                                   size_t height,
                                                   size_t planeIndex,
                                                   CVMetalTextureRef *textureOut) {
    (void)allocator;
    (void)textureAttributes;
    CVAdditionsLogCall("CVMetalTextureCacheCreateTextureFromImage",
                       "cache=%p img=%p fmt=%u %zux%zu plane=%zu",
                       (void *)textureCache, (void *)sourceImage, pixelFormat, width, height, planeIndex);
    if (!textureCache || textureCache->magic != CV_MAGIC_MTLCACHE ||
        !sourceImage || sourceImage->magic != CV_MAGIC_BUFFER || !textureOut) {
        return kCVReturnInvalidArgument;
    }
    *textureOut = NULL;
    if (width == 0 || height == 0) return kCVReturnInvalidSize;
    if (sourceImage->is_planar && planeIndex >= sourceImage->plane_count) return kCVReturnInvalidArgument;
    if (!sourceImage->is_planar && planeIndex != 0) return kCVReturnInvalidArgument;

    struct __CVBuffer *tex = (struct __CVBuffer *)calloc(1, sizeof(struct __CVBuffer));
    if (!tex) return kCVReturnAllocationFailed;
    CVMetalTextureDescriptorStub *mtl =
        (CVMetalTextureDescriptorStub *)calloc(1, sizeof(CVMetalTextureDescriptorStub));
    if (!mtl) {
        free(tex);
        return kCVReturnAllocationFailed;
    }

    mtl->magic = 0x4D544C5445583031ULL; /* 'MTLTEX01' */
    mtl->metal_device = textureCache->metal_device;
    mtl->mtl_pixel_format = pixelFormat;
    mtl->width = width;
    mtl->height = height;
    mtl->plane_index = planeIndex;
    mtl->bytes_per_row = sourceImage->is_planar ? sourceImage->planes[planeIndex].bytes_per_row : sourceImage->bytes_per_row;
    mtl->base_address = sourceImage->is_planar ? sourceImage->planes[planeIndex].base_address : sourceImage->base_address;

    tex->magic = CV_MAGIC_BUFFER;
    tex->type_id = CV_TYPEID_METALTEXTURE;
    atomic_init(&tex->refcount, 1);
    pthread_mutex_init(&tex->lock, NULL);
    tex->width = width;
    tex->height = height;
    tex->pixel_format = (OSType)pixelFormat;
    tex->clean_rect = (CVRect){{0.0, 0.0}, {(double)width, (double)height}};
    tex->display_size = (CVSize){(double)width, (double)height};
    tex->metal_texture_handle = mtl;
    tex->backing_image = CVBufferRetain(sourceImage);
    tex->metal_plane_index = planeIndex;

    pthread_mutex_lock(&textureCache->lock);
    if (textureCache->cached_count < CV_MTLCACHE_MAX_TEXTURES) {
        textureCache->cached[textureCache->cached_count++] = (CVMetalTextureRef)CVBufferRetain(tex);
    }
    pthread_mutex_unlock(&textureCache->lock);

    *textureOut = tex;
    return kCVReturnSuccess;
}

void CVMetalTextureCacheFlush(CVMetalTextureCacheRef textureCache, CVOptionFlags options) {
    (void)options;
    CVAdditionsLogCall("CVMetalTextureCacheFlush", "%p", (void *)textureCache);
    if (!textureCache || textureCache->magic != CV_MAGIC_MTLCACHE) return;

    CVMetalTextureRef to_rel[CV_MTLCACHE_MAX_TEXTURES];
    size_t n = 0;
    pthread_mutex_lock(&textureCache->lock);
    n = textureCache->cached_count;
    for (size_t i = 0; i < n; ++i) {
        to_rel[i] = textureCache->cached[i];
        textureCache->cached[i] = NULL;
    }
    textureCache->cached_count = 0;
    pthread_mutex_unlock(&textureCache->lock);

    for (size_t i = 0; i < n; ++i) {
        CVBufferRelease(to_rel[i]);
    }
}

void CVMetalTextureCacheRelease(CVMetalTextureCacheRef textureCache) {
    CVAdditionsLogCall("CVMetalTextureCacheRelease", "%p", (void *)textureCache);
    if (!textureCache || textureCache->magic != CV_MAGIC_MTLCACHE) return;
    int prev = atomic_fetch_sub(&textureCache->refcount, 1);
    if (prev == 1) {
        CVMetalTextureCacheFlush(textureCache, 0);
        textureCache->magic = 0;
        pthread_mutex_destroy(&textureCache->lock);
        free(textureCache);
    }
}

/* ============================================================================
 * 3. CVDisplayLink Implementation (C Callback + Clang Block ABI)
 * ============================================================================ */

struct __CVDisplayLink {
    uint32_t magic;
    CFTypeID type_id;
    atomic_int refcount;
    pthread_mutex_t lock;

    CGDirectDisplayID current_display;
    double refresh_hz;
    bool running;
    bool paused;
    uint64_t tick_index;

    CVDisplayLinkOutputCallback callback;
    void *callback_userinfo;
    CVBlockLiteral *output_handler_block;
};

CFTypeID CVDisplayLinkGetTypeID(void) {
    CVAdditionsLogCall("CVDisplayLinkGetTypeID", "");
    return CV_TYPEID_DISPLAYLINK;
}

static CVReturn cv_displaylink_alloc(CGDirectDisplayID display_id, CVDisplayLinkRef *out) {
    if (!out) return kCVReturnInvalidArgument;
    *out = NULL;
    struct __CVDisplayLink *dl = (struct __CVDisplayLink *)calloc(1, sizeof(struct __CVDisplayLink));
    if (!dl) return kCVReturnAllocationFailed;
    dl->magic = CV_MAGIC_DISPLAYLINK;
    dl->type_id = CV_TYPEID_DISPLAYLINK;
    atomic_init(&dl->refcount, 1);
    pthread_mutex_init(&dl->lock, NULL);
    dl->current_display = display_id ? display_id : 1U;
    dl->refresh_hz = (dl->current_display == 1U) ? 120.0 : 60.0;
    *out = dl;
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkCreateWithActiveCGDisplays(CVDisplayLinkRef *displayLinkOut) {
    CVAdditionsLogCall("CVDisplayLinkCreateWithActiveCGDisplays", "");
    return cv_displaylink_alloc(1U, displayLinkOut);
}

CVReturn CVDisplayLinkCreateWithCGDisplay(CGDirectDisplayID displayID, CVDisplayLinkRef *displayLinkOut) {
    CVAdditionsLogCall("CVDisplayLinkCreateWithCGDisplay", "display=%u", displayID);
    if (displayID == 0U) return kCVReturnInvalidDisplay;
    return cv_displaylink_alloc(displayID, displayLinkOut);
}

CVReturn CVDisplayLinkCreateWithCGDisplays(const CGDirectDisplayID *displayArray,
                                           CFIndex count,
                                           CVDisplayLinkRef *displayLinkOut) {
    CVAdditionsLogCall("CVDisplayLinkCreateWithCGDisplays", "count=%ld", count);
    if (!displayArray || count <= 0 || !displayLinkOut) return kCVReturnInvalidArgument;
    if (displayArray[0] == 0U) return kCVReturnInvalidDisplay;
    return cv_displaylink_alloc(displayArray[0], displayLinkOut);
}

CVReturn CVDisplayLinkCreateWithOpenGLDisplayMask(CGOpenGLDisplayMask mask, CVDisplayLinkRef *displayLinkOut) {
    CVAdditionsLogCall("CVDisplayLinkCreateWithOpenGLDisplayMask", "mask=0x%x", mask);
    if (mask == 0U) return kCVReturnInvalidDisplay;
    return cv_displaylink_alloc(1U, displayLinkOut);
}

CVDisplayLinkRef CVDisplayLinkRetain(CVDisplayLinkRef displayLink) {
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return NULL;
    atomic_fetch_add(&displayLink->refcount, 1);
    CVAdditionsLogCall("CVDisplayLinkRetain", "%p", (void *)displayLink);
    return displayLink;
}

void CVDisplayLinkRelease(CVDisplayLinkRef displayLink) {
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return;
    CVAdditionsLogCall("CVDisplayLinkRelease", "%p", (void *)displayLink);
    int prev = atomic_fetch_sub(&displayLink->refcount, 1);
    if (prev == 1) {
        displayLink->magic = 0;
        pthread_mutex_destroy(&displayLink->lock);
        free(displayLink);
    }
}

CVReturn CVDisplayLinkSetCurrentCGDisplay(CVDisplayLinkRef displayLink, CGDirectDisplayID displayID) {
    CVAdditionsLogCall("CVDisplayLinkSetCurrentCGDisplay", "%p, display=%u", (void *)displayLink, displayID);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    if (displayID == 0U) return kCVReturnInvalidDisplay;
    pthread_mutex_lock(&displayLink->lock);
    displayLink->current_display = displayID;
    displayLink->refresh_hz = (displayID == 1U) ? 120.0 : 60.0;
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkSetCurrentCGDisplayFromOpenGLContext(CVDisplayLinkRef displayLink,
                                                           void *cglContext,
                                                           void *cglPixelFormat) {
    (void)cglContext;
    (void)cglPixelFormat;
    CVAdditionsLogCall("CVDisplayLinkSetCurrentCGDisplayFromOpenGLContext", "%p", (void *)displayLink);
    return CVDisplayLinkSetCurrentCGDisplay(displayLink, 1U);
}

CGDirectDisplayID CVDisplayLinkGetCurrentCGDisplay(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkGetCurrentCGDisplay", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return 0U;
    return displayLink->current_display;
}

CVReturn CVDisplayLinkSetOutputCallback(CVDisplayLinkRef displayLink,
                                        CVDisplayLinkOutputCallback callback,
                                        void *userInfo) {
    CVAdditionsLogCall("CVDisplayLinkSetOutputCallback", "%p, cb=%p", (void *)displayLink, (void *)(uintptr_t)callback);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    displayLink->callback = callback;
    displayLink->callback_userinfo = userInfo;
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkSetOutputHandler(CVDisplayLinkRef displayLink, void *handlerBlock) {
    CVAdditionsLogCall("CVDisplayLinkSetOutputHandler", "%p, block=%p", (void *)displayLink, handlerBlock);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK || !handlerBlock) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    displayLink->output_handler_block = (CVBlockLiteral *)handlerBlock;
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkStart(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkStart", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    if (!displayLink->callback && !displayLink->output_handler_block) {
        pthread_mutex_unlock(&displayLink->lock);
        return kCVReturnDisplayLinkCallbacksNotSet;
    }
    if (displayLink->running) {
        pthread_mutex_unlock(&displayLink->lock);
        return kCVReturnDisplayLinkAlreadyRunning;
    }
    displayLink->running = true;
    displayLink->paused = false;
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkStop(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkStop", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    if (!displayLink->running) {
        pthread_mutex_unlock(&displayLink->lock);
        return kCVReturnDisplayLinkNotRunning;
    }
    displayLink->running = false;
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkSetPaused(CVDisplayLinkRef displayLink, Boolean paused) {
    CVAdditionsLogCall("CVDisplayLinkSetPaused", "%p, paused=%u", (void *)displayLink, (unsigned)paused);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    displayLink->paused = (paused != 0);
    pthread_mutex_unlock(&displayLink->lock);
    return kCVReturnSuccess;
}

Boolean CVDisplayLinkIsPaused(CVDisplayLinkRef displayLink) {
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return 0;
    return displayLink->paused ? 1 : 0;
}

Boolean CVDisplayLinkIsRunning(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkIsRunning", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return 0;
    return displayLink->running ? 1 : 0;
}

CVTime CVDisplayLinkGetNominalOutputVideoRefreshPeriod(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkGetNominalOutputVideoRefreshPeriod", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVIndefiniteTime;
    int32_t scale = (int32_t)(displayLink->refresh_hz * 1000.0);
    return (CVTime){ 1000, scale > 0 ? scale : 60000, 0 };
}

CVTime CVDisplayLinkGetOutputVideoLatency(CVDisplayLinkRef displayLink) {
    return CVDisplayLinkGetNominalOutputVideoRefreshPeriod(displayLink);
}

double CVDisplayLinkGetActualOutputVideoRefreshPeriod(CVDisplayLinkRef displayLink) {
    CVAdditionsLogCall("CVDisplayLinkGetActualOutputVideoRefreshPeriod", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK || displayLink->refresh_hz <= 0.0) return 0.0;
    return 1.0 / displayLink->refresh_hz;
}

CVReturn CVDisplayLinkGetCurrentTime(CVDisplayLinkRef displayLink, CVTimeStamp *outTime) {
    CVAdditionsLogCall("CVDisplayLinkGetCurrentTime", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK || !outTime) return kCVReturnInvalidArgument;
    memset(outTime, 0, sizeof(*outTime));
    uint64_t ns = cv_monotonic_ns();
    int32_t scale = (int32_t)(displayLink->refresh_hz * 1000.0);
    outTime->version = 0;
    outTime->videoTimeScale = scale;
    outTime->hostTime = ns;
    outTime->videoTime = (int64_t)((double)ns * 1e-9 * (double)scale);
    outTime->rateScalar = 1.0;
    outTime->videoRefreshPeriod = 1000;
    outTime->flags = kCVTimeStampVideoHostTimeValid | kCVTimeStampVideoRefreshPeriodValid | kCVTimeStampRateScalarValid;
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkTranslateTime(CVDisplayLinkRef displayLink,
                                    const CVTimeStamp *inTime,
                                    CVTimeStamp *outTime) {
    CVAdditionsLogCall("CVDisplayLinkTranslateTime", "%p", (void *)displayLink);
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK || !inTime || !outTime) {
        return kCVReturnInvalidArgument;
    }
    *outTime = *inTime;
    int32_t scale = outTime->videoTimeScale > 0 ? outTime->videoTimeScale : (int32_t)(displayLink->refresh_hz * 1000.0);
    outTime->videoTimeScale = scale;
    double rate = (inTime->flags & kCVTimeStampRateScalarValid) && inTime->rateScalar > 0.0 ? inTime->rateScalar : 1.0;

    if ((inTime->flags & kCVTimeStampHostTimeValid) && !(inTime->flags & kCVTimeStampVideoTimeValid)) {
        outTime->videoTime = (int64_t)(((double)inTime->hostTime * 1e-9) * (double)scale * rate);
        outTime->flags |= kCVTimeStampVideoTimeValid;
    } else if ((inTime->flags & kCVTimeStampVideoTimeValid) && !(inTime->flags & kCVTimeStampHostTimeValid)) {
        outTime->hostTime = (uint64_t)(((double)inTime->videoTime / ((double)scale * rate)) * 1e9);
        outTime->flags |= kCVTimeStampHostTimeValid;
    }
    return kCVReturnSuccess;
}

CVReturn CVDisplayLinkStep(CVDisplayLinkRef displayLink) {
    if (!displayLink || displayLink->magic != CV_MAGIC_DISPLAYLINK) return kCVReturnInvalidArgument;
    pthread_mutex_lock(&displayLink->lock);
    if (!displayLink->running) {
        pthread_mutex_unlock(&displayLink->lock);
        return kCVReturnDisplayLinkNotRunning;
    }
    if (displayLink->paused) {
        pthread_mutex_unlock(&displayLink->lock);
        return kCVReturnSuccess;
    }
    CVDisplayLinkOutputCallback cb = displayLink->callback;
    void *uinfo = displayLink->callback_userinfo;
    CVBlockLiteral *blk = displayLink->output_handler_block;
    double hz = displayLink->refresh_hz > 0.0 ? displayLink->refresh_hz : 60.0;
    displayLink->tick_index++;
    pthread_mutex_unlock(&displayLink->lock);

    CVTimeStamp nowTs, outTs;
    CVDisplayLinkGetCurrentTime(displayLink, &nowTs);
    outTs = nowTs;
    outTs.hostTime += (uint64_t)(1e9 / hz);
    outTs.videoTime += outTs.videoRefreshPeriod;
    CVOptionFlags flagsOut = 0;

    if (blk && blk->invoke) {
        return blk->invoke(blk, displayLink, &nowTs, &outTs, 0ULL, &flagsOut);
    }
    if (cb) {
        return cb(displayLink, &nowTs, &outTs, 0ULL, &flagsOut, uinfo);
    }
    return kCVReturnDisplayLinkCallbacksNotSet;
}
