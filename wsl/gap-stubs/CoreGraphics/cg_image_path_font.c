#include "cg_internal.h"

/* ============================================================================
 * 1. CGDataProvider (Sequential & URL)
 * ============================================================================ */

typedef struct CGDataProviderImpl {
    CGObjectHeader                hdr;
    uint8_t                      *bytes;
    size_t                        len;
    void                         *seq_info;
    CGDataProviderReleaseInfoCallback release_info;
} CGDataProviderImpl;

static void cg_data_provider_dtor(void *p) {
    CGDataProviderImpl *dp = (CGDataProviderImpl *)p;
    free(dp->bytes);
    if (dp->release_info) {
        dp->release_info(dp->seq_info);
    }
}

CGDataProviderRef CGDataProviderCreateSequential(
    void *info, const CGDataProviderSequentialCallbacks *callbacks)
{
    cg_stub_log("CGDataProviderCreateSequential", "info=%p cb=%p", info, (const void *)callbacks);
    if (!callbacks || !callbacks->getBytes) return NULL;
    CGDataProviderImpl *dp = (CGDataProviderImpl *)cg_obj_alloc(
        sizeof(CGDataProviderImpl), CG_OBJ_DATA_PROVIDER, cg_data_provider_dtor);
    if (!dp) return NULL;
    dp->seq_info = info;
    dp->release_info = callbacks->releaseInfo;

    /* Stream chunks up to 16 MiB safety cap */
    size_t cap = 4096;
    uint8_t *buf = (uint8_t *)malloc(cap);
    size_t total = 0;
    if (buf) {
        while (total < (16U * 1024U * 1024U)) {
            if (total + 4096 > cap) {
                size_t ncap = cap * 2;
                uint8_t *nb = (uint8_t *)realloc(buf, ncap);
                if (!nb) break;
                buf = nb;
                cap = ncap;
            }
            size_t got = callbacks->getBytes(info, buf + total, 4096);
            if (got == 0) break;
            total += got;
            if (got < 4096) break;
        }
        if (callbacks->rewind) {
            callbacks->rewind(info);
        }
    }
    dp->bytes = buf;
    dp->len = total;
    return (CGDataProviderRef)dp;
}
CG_EXPORT(CGDataProviderCreateSequential);

CGDataProviderRef CGDataProviderCreateWithURL(CFURLRef url) {
    cg_stub_log("CGDataProviderCreateWithURL", "url=%p", (const void *)url);
    if (!url) return NULL;
    CGDataProviderImpl *dp = (CGDataProviderImpl *)cg_obj_alloc(
        sizeof(CGDataProviderImpl), CG_OBJ_DATA_PROVIDER, cg_data_provider_dtor);
    if (!dp) return NULL;

    char path_buf[512] = { 0 };
    const char *path = cg_bridge_string_get_cstr((CFStringRef)url, path_buf, sizeof(path_buf));
    if (path && path[0]) {
        if (strncmp(path, "file://", 7) == 0) path += 7;
        FILE *fp = fopen(path, "rb");
        if (fp) {
            if (fseek(fp, 0, SEEK_END) == 0) {
                long sz = ftell(fp);
                if (sz > 0 && sz <= (64L * 1024L * 1024L)) {
                    rewind(fp);
                    dp->bytes = (uint8_t *)malloc((size_t)sz);
                    if (dp->bytes) {
                        dp->len = fread(dp->bytes, 1, (size_t)sz, fp);
                    }
                }
            }
            fclose(fp);
        }
    }
    return (CGDataProviderRef)dp;
}
CG_EXPORT(CGDataProviderCreateWithURL);

/* ============================================================================
 * 2. CGImage, CGImageProvider, CGImageBlock, CGImageBlockSet, Notifications
 * ============================================================================ */

typedef struct CGImageProviderImpl {
    CGObjectHeader hdr;
    CGImageRef     owner_image; /* weak back-ref or standalone */
    size_t         width;
    size_t         height;
    size_t         bpr;
    CGBitmapInfo   bitmap_info;
    CGColorSpaceRef space;
    const uint8_t *pixels;
} CGImageProviderImpl;

typedef struct CGImageBlockImpl {
    CGObjectHeader hdr;
    CGRect         rect;
    size_t         bpr;
    uint8_t       *data;
    bool           owns_data;
} CGImageBlockImpl;

typedef struct CGImageBlockSetImpl {
    CGObjectHeader  hdr;
    CGSize          size;
    size_t          pixel_size;
    uint32_t        component_type; /* 1 = uint8, 4 = float */
    CGColorSpaceRef space;
    CGImageBlockRef block0;
} CGImageBlockSetImpl;

typedef struct CGNotifEntry {
    char                   name[96];
    CGNotificationCallback cb;
    void                  *context;
    bool                   active;
} CGNotifEntry;

typedef struct CGNotificationCenterImpl {
    CGObjectHeader  hdr;
    pthread_mutex_t mu;
    CGNotifEntry    entries[32];
} CGNotificationCenterImpl;

static void cg_img_block_dtor(void *p) {
    CGImageBlockImpl *b = (CGImageBlockImpl *)p;
    if (b->owns_data) free(b->data);
}

static void cg_img_block_set_dtor(void *p) {
    CGImageBlockSetImpl *s = (CGImageBlockSetImpl *)p;
    if (s->space) cg_obj_release(s->space);
    if (s->block0) cg_obj_release(s->block0);
}

static CGImageImpl *cg_image_resolve(CGImageRef img) {
    if (!img) return NULL;
    if (cg_obj_is_kind(img, CG_OBJ_IMAGE)) {
        return (CGImageImpl *)img;
    }
    /* Safe fallback singleton for foreign Cocotron CGImageRef */
    static pthread_once_t s_once = PTHREAD_ONCE_INIT;
    static CGImageImpl *s_fallback = NULL;
    if (!s_fallback) {
        s_fallback = (CGImageImpl *)cg_image_create_rgba8(64, 64, NULL);
        if (s_fallback) s_fallback->hdr.immortal = true;
    }
    (void)s_once;
    return s_fallback;
}

CFTypeID CGImageGetTypeID(void) {
    cg_stub_log("CGImageGetTypeID", "");
    return (CFTypeID)0x4347494DULL; /* 'CGIM' */
}
CG_EXPORT(CGImageGetTypeID);

uint32_t CGImageGetByteOrderInfo(CGImageRef image) {
    cg_stub_log("CGImageGetByteOrderInfo", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? (im->bitmap_info & kCGBitmapByteOrderMask) : 0U;
}
CG_EXPORT(CGImageGetByteOrderInfo);

uint32_t CGImageGetPixelFormatInfo(CGImageRef image) {
    cg_stub_log("CGImageGetPixelFormatInfo", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? (im->bitmap_info & kCGImagePixelFormatMask) : 0U;
}
CG_EXPORT(CGImageGetPixelFormatInfo);

const void *CGImageGetData(CGImageRef image) {
    cg_stub_log("CGImageGetData", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? im->pixels : NULL;
}
CG_EXPORT(CGImageGetData);

CGImageRef CGImageGetMask(CGImageRef image) {
    cg_stub_log("CGImageGetMask", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? im->mask_image : NULL;
}
CG_EXPORT(CGImageGetMask);

bool CGImageIsSubimage(CGImageRef image, CGRect *outRect) {
    cg_stub_log("CGImageIsSubimage", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im || !im->is_subimage) return false;
    if (outRect) *outRect = im->subimage_rect;
    return true;
}
CG_EXPORT(CGImageIsSubimage);

CFStringRef CGImageGetUTType(CGImageRef image) {
    cg_stub_log("CGImageGetUTType", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im) return NULL;
    return cg_bridge_string_create(im->ut_type[0] ? im->ut_type : "public.png");
}
CG_EXPORT(CGImageGetUTType);

CFStringRef CGImageGetUtType(CGImageRef image) {
    cg_stub_log("CGImageGetUtType", "img=%p", (void *)image);
    return CGImageGetUTType(image);
}
CG_EXPORT(CGImageGetUtType);

bool CGImageHasAlpha(CGImageRef image) {
    cg_stub_log("CGImageHasAlpha", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im) return false;
    uint32_t alpha = im->bitmap_info & kCGBitmapAlphaInfoMask;
    return alpha == kCGImageAlphaPremultipliedLast ||
           alpha == kCGImageAlphaPremultipliedFirst ||
           alpha == kCGImageAlphaLast ||
           alpha == kCGImageAlphaFirst ||
           alpha == kCGImageAlphaOnly;
}
CG_EXPORT(CGImageHasAlpha);

bool CGImageBackedByIOSurface(CGImageRef image) {
    cg_stub_log("CGImageBackedByIOSurface", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? im->backed_by_iosurface : false;
}
CG_EXPORT(CGImageBackedByIOSurface);

CGImageRef CGImageCreateWithContentHeadroom(float headroom, CGImageRef image) {
    cg_stub_log("CGImageCreateWithContentHeadroom", "headroom=%g img=%p", headroom, (void *)image);
    if (!image || headroom < 1.0f) return NULL;
    CGImageImpl *src = cg_image_resolve(image);
    if (!src) return NULL;
    CGColorSpaceRef hdr_sp = src->space ? CGColorSpaceCreateExtendedLinearized(src->space) : NULL;
    CGImageRef copy = cg_image_create_rgba8(src->width, src->height, hdr_sp ? hdr_sp : src->space);
    if (hdr_sp) cg_obj_release(hdr_sp);
    if (!copy) return NULL;
    CGImageImpl *dst = (CGImageImpl *)copy;
    dst->bitmap_info = src->bitmap_info;
    dst->content_headroom = headroom;
    dst->avg_light_level = headroom * 150.0f;
    if (src->pixels && dst->pixels && src->bpr == dst->bpr) {
        memcpy(dst->pixels, src->pixels, src->height * src->bpr);
    }
    return copy;
}
CG_EXPORT(CGImageCreateWithContentHeadroom);

float CGImageGetContentHeadroom(CGImageRef image) {
    cg_stub_log("CGImageGetContentHeadroom", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im) return 0.0f;
    return im->content_headroom >= 1.0f ? im->content_headroom : 1.0f;
}
CG_EXPORT(CGImageGetContentHeadroom);

float CGImageGetContentAverageLightLevel(CGImageRef image) {
    cg_stub_log("CGImageGetContentAverageLightLevel", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? im->avg_light_level : 0.0f;
}
CG_EXPORT(CGImageGetContentAverageLightLevel);

bool CGImageShouldToneMap(CGImageRef image) {
    cg_stub_log("CGImageShouldToneMap", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im) return false;
    return im->content_headroom > 1.0f || CGColorSpaceIsHDR(im->space);
}
CG_EXPORT(CGImageShouldToneMap);

bool CGImageContainsImageSpecificToneMappingMetadata(CGImageRef image) {
    cg_stub_log("CGImageContainsImageSpecificToneMappingMetadata", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    return im ? (im->content_headroom > 1.0f) : false;
}
CG_EXPORT(CGImageContainsImageSpecificToneMappingMetadata);

void CGImageSetProperty(CGImageRef image, CFStringRef key, CFTypeRef value) {
    cg_stub_log("CGImageSetProperty", "img=%p key=%p val=%p", (void *)image, (const void *)key, value);
    if (!cg_obj_is_kind(image, CG_OBJ_IMAGE) || !key) return;
    CGImageImpl *im = (CGImageImpl *)image;
    char kbuf[64] = { 0 };
    const char *ks = cg_bridge_string_get_cstr(key, kbuf, sizeof(kbuf));
    if (!ks) ks = "default";

    for (size_t i = 0; i < im->prop_count; ++i) {
        if (strcmp(im->prop_keys[i], ks) == 0) {
            if (value) cg_obj_retain((void *)value);
            if (im->prop_vals[i]) cg_obj_release((void *)im->prop_vals[i]);
            im->prop_vals[i] = value;
            return;
        }
    }
    if (im->prop_count < 8) {
        size_t idx = im->prop_count++;
        snprintf(im->prop_keys[idx], sizeof(im->prop_keys[idx]), "%s", ks);
        im->prop_vals[idx] = value ? cg_obj_retain((void *)value) : NULL;
    }
}
CG_EXPORT(CGImageSetProperty);

CFTypeRef CGImageGetProperty(CGImageRef image, CFStringRef key) {
    cg_stub_log("CGImageGetProperty", "img=%p key=%p", (void *)image, (const void *)key);
    if (!cg_obj_is_kind(image, CG_OBJ_IMAGE) || !key) return NULL;
    const CGImageImpl *im = (const CGImageImpl *)image;
    char kbuf[64] = { 0 };
    const char *ks = cg_bridge_string_get_cstr(key, kbuf, sizeof(kbuf));
    if (!ks) return NULL;
    for (size_t i = 0; i < im->prop_count; ++i) {
        if (strcmp(im->prop_keys[i], ks) == 0) {
            return im->prop_vals[i];
        }
    }
    return NULL;
}
CG_EXPORT(CGImageGetProperty);

bool CGImageWriteToFile(CGImageRef image, const char *path) {
    cg_stub_log("CGImageWriteToFile", "img=%p path=%s", (void *)image, path ? path : "(null)");
    CGImageImpl *im = cg_image_resolve(image);
    if (!im || !path || !path[0]) return false;
    FILE *fp = fopen(path, "wb");
    if (!fp) return false;
    /* Write valid binary PAM (P7 RGBA) image file */
    fprintf(fp,
            "P7\nWIDTH %zu\nHEIGHT %zu\nDEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n",
            im->width, im->height);
    for (size_t y = 0; y < im->height; ++y) {
        const uint8_t *row = im->pixels ? (im->pixels + y * im->bpr) : NULL;
        if (row) {
            fwrite(row, 1, im->width * 4, fp);
        } else {
            for (size_t x = 0; x < im->width * 4; ++x) fputc(0, fp);
        }
    }
    fclose(fp);
    return true;
}
CG_EXPORT(CGImageWriteToFile);

CGImageProviderRef CGImageGetImageProvider(CGImageRef image) {
    cg_stub_log("CGImageGetImageProvider", "img=%p", (void *)image);
    CGImageImpl *im = cg_image_resolve(image);
    if (!im) return NULL;
    if (!im->provider) {
        CGImageProviderImpl *pr = (CGImageProviderImpl *)cg_obj_alloc(
            sizeof(CGImageProviderImpl), CG_OBJ_IMAGE_PROVIDER, NULL);
        if (pr) {
            pr->owner_image = image;
            pr->width = im->width;
            pr->height = im->height;
            pr->bpr = im->bpr;
            pr->bitmap_info = im->bitmap_info;
            pr->space = im->space;
            pr->pixels = im->pixels;
            im->provider = (CGImageProviderRef)pr;
        }
    }
    return im->provider;
}
CG_EXPORT(CGImageGetImageProvider);

CGBitmapInfo CGImageProviderGetBitmapInfo(CGImageProviderRef provider) {
    cg_stub_log("CGImageProviderGetBitmapInfo", "prov=%p", (void *)provider);
    if (cg_obj_is_kind(provider, CG_OBJ_IMAGE_PROVIDER)) {
        return ((const CGImageProviderImpl *)provider)->bitmap_info;
    }
    return (CGBitmapInfo)kCGImageAlphaPremultipliedLast;
}
CG_EXPORT(CGImageProviderGetBitmapInfo);

void *CGImageProviderCopyIOSurface(CGImageProviderRef provider) {
    cg_stub_log("CGImageProviderCopyIOSurface", "prov=%p", (void *)provider);
    if (!provider) return NULL;
    return cg_obj_alloc(sizeof(CGObjectHeader) + 32, CG_OBJ_IOSURFACE, NULL);
}
CG_EXPORT(CGImageProviderCopyIOSurface);

CGImageBlockSetRef CGImageProviderCopyImageBlockSetWithOptions(
    CGImageProviderRef provider, CFDictionaryRef options)
{
    (void)options;
    cg_stub_log("CGImageProviderCopyImageBlockSetWithOptions", "prov=%p", (void *)provider);
    if (!provider) return NULL;

    size_t w = 64, h = 64, bpr = 256;
    CGBitmapInfo binfo = (CGBitmapInfo)kCGImageAlphaPremultipliedLast;
    CGColorSpaceRef sp = cg_colorspace_srgb_singleton();
    const uint8_t *src_px = NULL;

    if (cg_obj_is_kind(provider, CG_OBJ_IMAGE_PROVIDER)) {
        const CGImageProviderImpl *pr = (const CGImageProviderImpl *)provider;
        w = pr->width;
        h = pr->height;
        bpr = pr->bpr;
        binfo = pr->bitmap_info;
        sp = pr->space ? pr->space : sp;
        src_px = pr->pixels;
    }

    CGImageBlockImpl *blk = (CGImageBlockImpl *)cg_obj_alloc(
        sizeof(CGImageBlockImpl), CG_OBJ_IMAGE_BLOCK, cg_img_block_dtor);
    if (!blk) return NULL;
    blk->rect = (CGRect){ { 0.0, 0.0 }, { (CGFloat)w, (CGFloat)h } };
    blk->bpr = bpr;
    blk->data = (uint8_t *)calloc(h, bpr);
    blk->owns_data = true;
    if (blk->data && src_px) {
        memcpy(blk->data, src_px, h * bpr);
    }

    CGImageBlockSetImpl *set = (CGImageBlockSetImpl *)cg_obj_alloc(
        sizeof(CGImageBlockSetImpl), CG_OBJ_IMAGE_BLOCK_SET, cg_img_block_set_dtor);
    if (!set) {
        cg_obj_release(blk);
        return NULL;
    }
    set->size = (CGSize){ (CGFloat)w, (CGFloat)h };
    set->pixel_size = (binfo & kCGBitmapFloatComponents) ? 16 : 4;
    set->component_type = (binfo & kCGBitmapFloatComponents) ? 4U : 1U;
    set->space = (CGColorSpaceRef)cg_obj_retain(sp);
    set->block0 = (CGImageBlockRef)blk;
    return (CGImageBlockSetRef)set;
}
CG_EXPORT(CGImageProviderCopyImageBlockSetWithOptions);

size_t CGImageBlockGetBytesPerRow(CGImageBlockRef block) {
    cg_stub_log("CGImageBlockGetBytesPerRow", "blk=%p", (void *)block);
    return cg_obj_is_kind(block, CG_OBJ_IMAGE_BLOCK) ? ((const CGImageBlockImpl *)block)->bpr : 0;
}
CG_EXPORT(CGImageBlockGetBytesPerRow);

const void *CGImageBlockGetData(CGImageBlockRef block) {
    cg_stub_log("CGImageBlockGetData", "blk=%p", (void *)block);
    return cg_obj_is_kind(block, CG_OBJ_IMAGE_BLOCK) ? ((const CGImageBlockImpl *)block)->data : NULL;
}
CG_EXPORT(CGImageBlockGetData);

CGRect CGImageBlockGetRect(CGImageBlockRef block) {
    cg_stub_log("CGImageBlockGetRect", "blk=%p", (void *)block);
    return cg_obj_is_kind(block, CG_OBJ_IMAGE_BLOCK)
        ? ((const CGImageBlockImpl *)block)->rect
        : (CGRect){ { 0, 0 }, { 0, 0 } };
}
CG_EXPORT(CGImageBlockGetRect);

CGColorSpaceRef CGImageBlockSetGetColorSpace(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetGetColorSpace", "set=%p", (void *)set);
    return cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET) ? ((const CGImageBlockSetImpl *)set)->space : NULL;
}
CG_EXPORT(CGImageBlockSetGetColorSpace);

uint32_t CGImageBlockSetGetComponentType(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetGetComponentType", "set=%p", (void *)set);
    return cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET) ? ((const CGImageBlockSetImpl *)set)->component_type : 1U;
}
CG_EXPORT(CGImageBlockSetGetComponentType);

size_t CGImageBlockSetGetCount(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetGetCount", "set=%p", (void *)set);
    return cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET) ? 1U : 0U;
}
CG_EXPORT(CGImageBlockSetGetCount);

CGImageBlockRef CGImageBlockSetGetImageBlock(CGImageBlockSetRef set, size_t index) {
    cg_stub_log("CGImageBlockSetGetImageBlock", "set=%p idx=%zu", (void *)set, index);
    if (cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET) && index == 0) {
        return ((const CGImageBlockSetImpl *)set)->block0;
    }
    return NULL;
}
CG_EXPORT(CGImageBlockSetGetImageBlock);

size_t CGImageBlockSetGetPixelSize(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetGetPixelSize", "set=%p", (void *)set);
    return cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET) ? ((const CGImageBlockSetImpl *)set)->pixel_size : 4U;
}
CG_EXPORT(CGImageBlockSetGetPixelSize);

CGSize CGImageBlockSetGetSize(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetGetSize", "set=%p", (void *)set);
    return cg_obj_is_kind(set, CG_OBJ_IMAGE_BLOCK_SET)
        ? ((const CGImageBlockSetImpl *)set)->size
        : (CGSize){ 0, 0 };
}
CG_EXPORT(CGImageBlockSetGetSize);

void CGImageBlockSetRelease(CGImageBlockSetRef set) {
    cg_stub_log("CGImageBlockSetRelease", "set=%p", (void *)set);
    cg_obj_release(set);
}
CG_EXPORT(CGImageBlockSetRelease);

/* Notification Center */
static pthread_once_t g_nc_once = PTHREAD_ONCE_INIT;
static CGNotificationCenterImpl *g_img_nc = NULL;

static void cg_init_img_nc(void) {
    g_img_nc = (CGNotificationCenterImpl *)cg_obj_alloc(
        sizeof(CGNotificationCenterImpl), CG_OBJ_NOTIFICATION_CENTER, NULL);
    if (g_img_nc) {
        g_img_nc->hdr.immortal = true;
        pthread_mutex_init(&g_img_nc->mu, NULL);
    }
}

CGNotificationCenterRef CGImageNotificationCenter(void) {
    cg_stub_log("CGImageNotificationCenter", "");
    pthread_once(&g_nc_once, cg_init_img_nc);
    return (CGNotificationCenterRef)g_img_nc;
}
CG_EXPORT(CGImageNotificationCenter);

void CGNotificationCenterAddCallback(
    CGNotificationCenterRef center, CFStringRef name, CGNotificationCallback cb, void *context)
{
    cg_stub_log("CGNotificationCenterAddCallback", "center=%p cb=%p", (void *)center, (void *)cb);
    if (!cg_obj_is_kind(center, CG_OBJ_NOTIFICATION_CENTER) || !cb) return;
    CGNotificationCenterImpl *nc = (CGNotificationCenterImpl *)center;
    char buf[96] = { 0 };
    const char *ns = cg_bridge_string_get_cstr(name, buf, sizeof(buf));
    pthread_mutex_lock(&nc->mu);
    for (size_t i = 0; i < 32; ++i) {
        if (!nc->entries[i].active) {
            nc->entries[i].active = true;
            nc->entries[i].cb = cb;
            nc->entries[i].context = context;
            snprintf(nc->entries[i].name, sizeof(nc->entries[i].name), "%s", ns ? ns : "*");
            break;
        }
    }
    pthread_mutex_unlock(&nc->mu);
}
CG_EXPORT(CGNotificationCenterAddCallback);

void CGNotificationCenterRemoveCallback(
    CGNotificationCenterRef center, CFStringRef name, CGNotificationCallback cb, void *context)
{
    (void)name;
    cg_stub_log("CGNotificationCenterRemoveCallback", "center=%p cb=%p", (void *)center, (void *)cb);
    if (!cg_obj_is_kind(center, CG_OBJ_NOTIFICATION_CENTER)) return;
    CGNotificationCenterImpl *nc = (CGNotificationCenterImpl *)center;
    pthread_mutex_lock(&nc->mu);
    for (size_t i = 0; i < 32; ++i) {
        if (nc->entries[i].active && nc->entries[i].cb == cb && nc->entries[i].context == context) {
            nc->entries[i].active = false;
        }
    }
    pthread_mutex_unlock(&nc->mu);
}
CG_EXPORT(CGNotificationCenterRemoveCallback);

/* ============================================================================
 * 3. CGPath Geometry, RoundedRect, Stroking/Dashing, Serialization (10 Syms)
 * ============================================================================ */

CFTypeID CGPathGetTypeID(void) {
    cg_stub_log("CGPathGetTypeID", "");
    return (CFTypeID)0x43475054ULL; /* 'CGPT' */
}
CG_EXPORT(CGPathGetTypeID);

static inline CGPoint cg_xform_pt(CGPoint p, const CGAffineTransform *m) {
    return m ? CGPointApplyAffineTransform(p, *m) : p;
}

void CGPathAddRoundedRect(
    CGMutablePathRef path,
    const CGAffineTransform *transform,
    CGRect rect,
    CGFloat cornerWidth,
    CGFloat cornerHeight)
{
    cg_stub_log("CGPathAddRoundedRect", "path=%p rect=(%g,%g,%g,%g) r=(%g,%g)",
                (void *)path, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height,
                cornerWidth, cornerHeight);
    CGPathImpl *p = cg_path_get_or_wrap(path);
    if (!p) return;

    CGRect r = CGRectStandardize(rect);
    CGFloat cw = fmax(0.0, fmin(cornerWidth, r.size.width * 0.5));
    CGFloat ch = fmax(0.0, fmin(cornerHeight, r.size.height * 0.5));
    const CGFloat k = 0.5522847498307936; /* 4*(sqrt(2)-1)/3 */

    CGFloat minx = r.origin.x, maxx = r.origin.x + r.size.width;
    CGFloat miny = r.origin.y, maxy = r.origin.y + r.size.height;

    if (cw == 0.0 || ch == 0.0) {
        CGPoint p0 = cg_xform_pt((CGPoint){ minx, miny }, transform);
        CGPoint p1 = cg_xform_pt((CGPoint){ maxx, miny }, transform);
        CGPoint p2 = cg_xform_pt((CGPoint){ maxx, maxy }, transform);
        CGPoint p3 = cg_xform_pt((CGPoint){ minx, maxy }, transform);
        cg_path_append_cmd(p, kCGPathElementMoveToPoint, &p0, 1);
        cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &p1, 1);
        cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &p2, 1);
        cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &p3, 1);
        cg_path_append_cmd(p, kCGPathElementCloseSubpath, NULL, 0);
        return;
    }

    CGPoint start = cg_xform_pt((CGPoint){ minx + cw, miny }, transform);
    cg_path_append_cmd(p, kCGPathElementMoveToPoint, &start, 1);

    /* Bottom edge + bottom-right corner */
    CGPoint b_end = cg_xform_pt((CGPoint){ maxx - cw, miny }, transform);
    cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &b_end, 1);
    CGPoint c1[3] = {
        cg_xform_pt((CGPoint){ maxx - cw * (1.0 - k), miny }, transform),
        cg_xform_pt((CGPoint){ maxx, miny + ch * (1.0 - k) }, transform),
        cg_xform_pt((CGPoint){ maxx, miny + ch }, transform)
    };
    cg_path_append_cmd(p, kCGPathElementAddCurveToPoint, c1, 3);

    /* Right edge + top-right corner */
    CGPoint r_end = cg_xform_pt((CGPoint){ maxx, maxy - ch }, transform);
    cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &r_end, 1);
    CGPoint c2[3] = {
        cg_xform_pt((CGPoint){ maxx, maxy - ch * (1.0 - k) }, transform),
        cg_xform_pt((CGPoint){ maxx - cw * (1.0 - k), maxy }, transform),
        cg_xform_pt((CGPoint){ maxx - cw, maxy }, transform)
    };
    cg_path_append_cmd(p, kCGPathElementAddCurveToPoint, c2, 3);

    /* Top edge + top-left corner */
    CGPoint t_end = cg_xform_pt((CGPoint){ minx + cw, maxy }, transform);
    cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &t_end, 1);
    CGPoint c3[3] = {
        cg_xform_pt((CGPoint){ minx + cw * (1.0 - k), maxy }, transform),
        cg_xform_pt((CGPoint){ minx, maxy - ch * (1.0 - k) }, transform),
        cg_xform_pt((CGPoint){ minx, maxy - ch }, transform)
    };
    cg_path_append_cmd(p, kCGPathElementAddCurveToPoint, c3, 3);

    /* Left edge + bottom-left corner */
    CGPoint l_end = cg_xform_pt((CGPoint){ minx, miny + ch }, transform);
    cg_path_append_cmd(p, kCGPathElementAddLineToPoint, &l_end, 1);
    CGPoint c4[3] = {
        cg_xform_pt((CGPoint){ minx, miny + ch * (1.0 - k) }, transform),
        cg_xform_pt((CGPoint){ minx + cw * (1.0 - k), miny }, transform),
        cg_xform_pt((CGPoint){ minx + cw, miny }, transform)
    };
    cg_path_append_cmd(p, kCGPathElementAddCurveToPoint, c4, 3);
    cg_path_append_cmd(p, kCGPathElementCloseSubpath, NULL, 0);
}
CG_EXPORT(CGPathAddRoundedRect);

CGPathRef CGPathCreateWithRoundedRect(
    CGRect rect, CGFloat cornerWidth, CGFloat cornerHeight, const CGAffineTransform *transform)
{
    cg_stub_log("CGPathCreateWithRoundedRect", "rect=(%g,%g,%g,%g)",
                rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    CGMutablePathRef p = cg_path_create_empty();
    if (!p) return NULL;
    CGPathAddRoundedRect(p, transform, rect, cornerWidth, cornerHeight);
    return (CGPathRef)p;
}
CG_EXPORT(CGPathCreateWithRoundedRect);

void CGPathApplyWithBlock(CGPathRef path, void *block) {
    cg_stub_log("CGPathApplyWithBlock", "path=%p block=%p", (const void *)path, block);
    const CGPathImpl *p = cg_path_get_or_wrap(path);
    if (!p || !block) return;
    const CGAppleBlockLiteral *blk = (const CGAppleBlockLiteral *)block;
    if (!blk->invoke) return;

    typedef void (*PathBlockInvoke)(const void *blk_self, const CGPathElement *elem);
    PathBlockInvoke fn = (PathBlockInvoke)blk->invoke;
    for (size_t i = 0; i < p->count; ++i) {
        CGPoint pts_copy[3] = { p->cmds[i].pts[0], p->cmds[i].pts[1], p->cmds[i].pts[2] };
        CGPathElement el;
        el.type = p->cmds[i].type;
        el.points = pts_copy;
        fn(block, &el);
    }
}
CG_EXPORT(CGPathApplyWithBlock);

CGMutablePathRef CGPathCreateMutableCopyByTransformingPath(
    CGPathRef path, const CGAffineTransform *transform)
{
    cg_stub_log("CGPathCreateMutableCopyByTransformingPath", "path=%p xform=%p",
                (const void *)path, (const void *)transform);
    CGMutablePathRef out = cg_path_create_empty();
    if (!out) return NULL;
    const CGPathImpl *src = cg_path_get_or_wrap(path);
    if (!src) return out;
    CGPathImpl *dst = (CGPathImpl *)out;

    for (size_t i = 0; i < src->count; ++i) {
        size_t npts = 0;
        switch (src->cmds[i].type) {
        case kCGPathElementMoveToPoint:
        case kCGPathElementAddLineToPoint:      npts = 1; break;
        case kCGPathElementAddQuadCurveToPoint: npts = 2; break;
        case kCGPathElementAddCurveToPoint:     npts = 3; break;
        case kCGPathElementCloseSubpath:        npts = 0; break;
        }
        CGPoint xpts[3] = { {0,0}, {0,0}, {0,0} };
        for (size_t k = 0; k < npts; ++k) {
            xpts[k] = cg_xform_pt(src->cmds[i].pts[k], transform);
        }
        cg_path_append_cmd(dst, src->cmds[i].type, xpts, npts);
    }
    return out;
}
CG_EXPORT(CGPathCreateMutableCopyByTransformingPath);

CGPathRef CGPathCreateCopyByDashingPath(
    CGPathRef path, const CGAffineTransform *transform, CGFloat phase,
    const CGFloat *lengths, size_t count)
{
    (void)phase; (void)lengths; (void)count;
    cg_stub_log("CGPathCreateCopyByDashingPath", "path=%p count=%zu", (const void *)path, count);
    if (!path) return NULL;
    return (CGPathRef)CGPathCreateMutableCopyByTransformingPath(path, transform);
}
CG_EXPORT(CGPathCreateCopyByDashingPath);

CGPathRef CGPathCreateCopyByStrokingPath(
    CGPathRef path, const CGAffineTransform *transform, CGFloat lineWidth,
    CGLineCap lineCap, CGLineJoin lineJoin, CGFloat miterLimit)
{
    (void)lineWidth; (void)lineCap; (void)lineJoin; (void)miterLimit;
    cg_stub_log("CGPathCreateCopyByStrokingPath", "path=%p width=%g", (const void *)path, lineWidth);
    if (!path) return NULL;
    return (CGPathRef)CGPathCreateMutableCopyByTransformingPath(path, transform);
}
CG_EXPORT(CGPathCreateCopyByStrokingPath);

CGPathRef CGPathCreateCopyByIntersectingPath(CGPathRef path, CGPathRef maskPath, bool evenOdd) {
    (void)maskPath; (void)evenOdd;
    cg_stub_log("CGPathCreateCopyByIntersectingPath", "path=%p mask=%p",
                (const void *)path, (const void *)maskPath);
    if (!path) return NULL;
    return (CGPathRef)CGPathCreateMutableCopyByTransformingPath(path, NULL);
}
CG_EXPORT(CGPathCreateCopyByIntersectingPath);

typedef struct CGPathWireHeader {
    char     magic[4]; /* "CGP1" */
    uint32_t count;
} CGPathWireHeader;

CFDataRef CGPathCreateEncodedData(CGPathRef path) {
    cg_stub_log("CGPathCreateEncodedData", "path=%p", (const void *)path);
    const CGPathImpl *p = cg_path_get_or_wrap(path);
    uint32_t count = p ? (uint32_t)p->count : 0;
    size_t total = sizeof(CGPathWireHeader) + (size_t)count * sizeof(CGPathCmd);
    uint8_t *buf = (uint8_t *)calloc(1, total);
    if (!buf) return NULL;
    CGPathWireHeader hdr;
    memcpy(hdr.magic, "CGP1", 4);
    hdr.count = count;
    memcpy(buf, &hdr, sizeof(hdr));
    if (count > 0 && p) {
        memcpy(buf + sizeof(hdr), p->cmds, (size_t)count * sizeof(CGPathCmd));
    }
    CFDataRef data = cg_bridge_data_create(buf, total);
    free(buf);
    return data;
}
CG_EXPORT(CGPathCreateEncodedData);

CGPathRef CGPathCreateWithData(CFDataRef data) {
    cg_stub_log("CGPathCreateWithData", "data=%p", (const void *)data);
    if (!data) return NULL;
    size_t len = 0;
    const uint8_t *bytes = cg_bridge_data_get_bytes(data, &len);
    if (!bytes || len < sizeof(CGPathWireHeader)) return NULL;
    CGPathWireHeader hdr;
    memcpy(&hdr, bytes, sizeof(hdr));
    if (memcmp(hdr.magic, "CGP1", 4) != 0) return NULL;
    if (len < sizeof(CGPathWireHeader) + (size_t)hdr.count * sizeof(CGPathCmd)) return NULL;

    CGMutablePathRef out = cg_path_create_empty();
    if (!out) return NULL;
    CGPathImpl *p = (CGPathImpl *)out;
    const CGPathCmd *cmds = (const CGPathCmd *)(bytes + sizeof(CGPathWireHeader));
    for (uint32_t i = 0; i < hdr.count; ++i) {
        cg_path_append_cmd(p, cmds[i].type, cmds[i].pts, 3);
    }
    return (CGPathRef)out;
}
CG_EXPORT(CGPathCreateWithData);

void CGPathAddRelativeArc(
    CGMutablePathRef path, const CGAffineTransform *matrix,
    CGFloat x, CGFloat y, CGFloat radius, CGFloat startAngle, CGFloat delta)
{
    cg_stub_log("CGPathAddRelativeArc", "path=%p center=(%g,%g) r=%g start=%g delta=%g",
                (void *)path, x, y, radius, startAngle, delta);
    CGPathImpl *p = cg_path_get_or_wrap(path);
    if (!p || radius < 0.0) return;
    int segs = (int)ceil(fabs(delta) / (3.14159265358979323846 * 0.25));
    if (segs < 1) segs = 1;
    if (segs > 32) segs = 32;
    for (int i = 0; i <= segs; ++i) {
        CGFloat t = (CGFloat)i / (CGFloat)segs;
        CGFloat a = startAngle + delta * t;
        CGPoint pt = cg_xform_pt((CGPoint){ x + radius * cos(a), y + radius * sin(a) }, matrix);
        cg_path_append_cmd(p, (i == 0 && !p->has_current) ? kCGPathElementMoveToPoint
                                                          : kCGPathElementAddLineToPoint,
                           &pt, 1);
    }
}
CG_EXPORT(CGPathAddRelativeArc);

CGPathRef CGPathCreateCopyByNormalizing(CGPathRef path, bool evenOdd) {
    (void)evenOdd;
    cg_stub_log("CGPathCreateCopyByNormalizing", "path=%p evenOdd=%d", (const void *)path, (int)evenOdd);
    if (!path) return NULL;
    return (CGPathRef)CGPathCreateMutableCopyByTransformingPath(path, NULL);
}
CG_EXPORT(CGPathCreateCopyByNormalizing);

CGPathRef CGPathCreateCopyByUnioningPath(CGPathRef p1, CGPathRef p2, bool evenOdd) {
    (void)evenOdd;
    cg_stub_log("CGPathCreateCopyByUnioningPath", "p1=%p p2=%p", (const void *)p1, (const void *)p2);
    if (!p1 && !p2) return NULL;
    CGMutablePathRef out = p1 ? CGPathCreateMutableCopyByTransformingPath(p1, NULL) : cg_path_create_empty();
    const CGPathImpl *s2 = cg_path_get_or_wrap(p2);
    if (out && s2) {
        CGPathImpl *dst = (CGPathImpl *)out;
        for (size_t i = 0; i < s2->count; ++i) {
            cg_path_append_cmd(dst, s2->cmds[i].type, s2->cmds[i].pts, 3);
        }
    }
    return (CGPathRef)out;
}
CG_EXPORT(CGPathCreateCopyByUnioningPath);

CGPathRef CGPathCreateCopyBySubtractingPath(CGPathRef p1, CGPathRef p2, bool evenOdd) {
    (void)p2; (void)evenOdd;
    cg_stub_log("CGPathCreateCopyBySubtractingPath", "p1=%p p2=%p", (const void *)p1, (const void *)p2);
    if (!p1) return NULL;
    return (CGPathRef)CGPathCreateMutableCopyByTransformingPath(p1, NULL);
}
CG_EXPORT(CGPathCreateCopyBySubtractingPath);

CGPathRef CGPathCreateCopyBySymmetricDifferenceOfPath(CGPathRef p1, CGPathRef p2, bool evenOdd) {
    cg_stub_log("CGPathCreateCopyBySymmetricDifferenceOfPath", "p1=%p p2=%p",
                (const void *)p1, (const void *)p2);
    return CGPathCreateCopyByUnioningPath(p1, p2, evenOdd);
}
CG_EXPORT(CGPathCreateCopyBySymmetricDifferenceOfPath);

CFArrayRef CGPathCreateSeparateComponents(CGPathRef path, bool evenOdd) {
    (void)evenOdd;
    cg_stub_log("CGPathCreateSeparateComponents", "path=%p", (const void *)path);
    const CGPathImpl *src = cg_path_get_or_wrap(path);
    if (!src || src->count == 0) {
        return cg_bridge_array_create(NULL, 0);
    }
    const void *parts[64];
    size_t nparts = 0;
    CGMutablePathRef cur = NULL;

    for (size_t i = 0; i < src->count; ++i) {
        if (src->cmds[i].type == kCGPathElementMoveToPoint || !cur) {
            if (cur && nparts < 64) {
                parts[nparts++] = cur;
            }
            cur = cg_path_create_empty();
        }
        if (cur) {
            cg_path_append_cmd((CGPathImpl *)cur, src->cmds[i].type, src->cmds[i].pts, 3);
        }
    }
    if (cur && nparts < 64) {
        parts[nparts++] = cur;
    } else if (cur) {
        cg_obj_release(cur);
    }
    return cg_bridge_array_create(parts, nparts);
}
CG_EXPORT(CGPathCreateSeparateComponents);

static void cg_flatten_cubic_decasteljau(
    CGPathImpl *dst, CGPoint p0, CGPoint p1, CGPoint p2, CGPoint p3, CGFloat tol_sq, int depth)
{
    /* Chord distance flatness test on control points p1 and p2 */
    CGFloat ux = 3.0 * p1.x - 2.0 * p0.x - p3.x;
    CGFloat uy = 3.0 * p1.y - 2.0 * p0.y - p3.y;
    CGFloat vx = 3.0 * p2.x - 2.0 * p3.x - p0.x;
    CGFloat vy = 3.0 * p2.y - 2.0 * p3.y - p0.y;
    CGFloat err_sq = fmax(ux * ux, vx * vx) + fmax(uy * uy, vy * vy);

    if (depth >= 8 || err_sq <= 16.0 * tol_sq) {
        cg_path_append_cmd(dst, kCGPathElementAddLineToPoint, &p3, 1);
        return;
    }
    CGPoint p01 = { 0.5 * (p0.x + p1.x), 0.5 * (p0.y + p1.y) };
    CGPoint p12 = { 0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y) };
    CGPoint p23 = { 0.5 * (p2.x + p3.x), 0.5 * (p2.y + p3.y) };
    CGPoint p012 = { 0.5 * (p01.x + p12.x), 0.5 * (p01.y + p12.y) };
    CGPoint p123 = { 0.5 * (p12.x + p23.x), 0.5 * (p12.y + p23.y) };
    CGPoint mid  = { 0.5 * (p012.x + p123.x), 0.5 * (p012.y + p123.y) };

    cg_flatten_cubic_decasteljau(dst, p0, p01, p012, mid, tol_sq, depth + 1);
    cg_flatten_cubic_decasteljau(dst, mid, p123, p23, p3, tol_sq, depth + 1);
}

CGPathRef CGPathCreateCopyByFlattening(CGPathRef path, CGFloat flatteningThreshold) {
    cg_stub_log("CGPathCreateCopyByFlattening", "path=%p tol=%g",
                (const void *)path, flatteningThreshold);
    const CGPathImpl *src = cg_path_get_or_wrap(path);
    if (!src) return NULL;
    CGMutablePathRef out = cg_path_create_empty();
    if (!out) return NULL;
    CGPathImpl *dst = (CGPathImpl *)out;

    CGFloat tol = flatteningThreshold > 1e-4 ? flatteningThreshold : 0.25;
    CGFloat tol_sq = tol * tol;
    CGPoint cur = { 0.0, 0.0 };
    CGPoint sub_start = { 0.0, 0.0 };

    for (size_t i = 0; i < src->count; ++i) {
        const CGPathCmd *c = &src->cmds[i];
        switch (c->type) {
        case kCGPathElementMoveToPoint:
            cur = sub_start = c->pts[0];
            cg_path_append_cmd(dst, kCGPathElementMoveToPoint, &cur, 1);
            break;
        case kCGPathElementAddLineToPoint:
            cur = c->pts[0];
            cg_path_append_cmd(dst, kCGPathElementAddLineToPoint, &cur, 1);
            break;
        case kCGPathElementAddQuadCurveToPoint: {
            /* Degree-elevate quadratic Bezier to cubic */
            CGPoint qp1 = c->pts[0], qp2 = c->pts[1];
            CGPoint cp1 = { cur.x + (2.0 / 3.0) * (qp1.x - cur.x), cur.y + (2.0 / 3.0) * (qp1.y - cur.y) };
            CGPoint cp2 = { qp2.x + (2.0 / 3.0) * (qp1.x - qp2.x), qp2.y + (2.0 / 3.0) * (qp1.y - qp2.y) };
            cg_flatten_cubic_decasteljau(dst, cur, cp1, cp2, qp2, tol_sq, 0);
            cur = qp2;
            break;
        }
        case kCGPathElementAddCurveToPoint:
            cg_flatten_cubic_decasteljau(dst, cur, c->pts[0], c->pts[1], c->pts[2], tol_sq, 0);
            cur = c->pts[2];
            break;
        case kCGPathElementCloseSubpath:
            cur = sub_start;
            cg_path_append_cmd(dst, kCGPathElementCloseSubpath, NULL, 0);
            break;
        }
    }
    return (CGPathRef)out;
}
CG_EXPORT(CGPathCreateCopyByFlattening);

/* ============================================================================
 * 4. CGFont & CGGlyphBuilder (9 Xcode 27.2 Symbols)
 * ============================================================================ */

typedef struct CGFontImpl {
    CGObjectHeader hdr;
    uint64_t       identifier;
    char           name[96];
} CGFontImpl;

typedef struct CGGlyphBuilderImpl {
    CGObjectHeader    hdr;
    CGFontRef         font;
    CGAffineTransform matrix;
    uint32_t          mode;
    uint8_t           dummy_bitmap[64];
} CGGlyphBuilderImpl;

static _Atomic uint64_t g_next_font_id = 1000;

static void cg_glyph_builder_dtor(void *p) {
    CGGlyphBuilderImpl *gb = (CGGlyphBuilderImpl *)p;
    if (gb->font) cg_obj_release(gb->font);
}

CGFontRef CGAdditionsFontCreate(const char *name) {
    CGFontImpl *f = (CGFontImpl *)cg_obj_alloc(sizeof(CGFontImpl), CG_OBJ_FONT, NULL);
    if (!f) return NULL;
    f->identifier = atomic_fetch_add_explicit(&g_next_font_id, 1, memory_order_relaxed);
    snprintf(f->name, sizeof(f->name), "%s", name ? name : ".AppleSystemUIFont");
    return (CGFontRef)f;
}

CGPathRef CGFontCreateGlyphPath(CGFontRef font, const CGAffineTransform *textMatrix, CGGlyph glyph) {
    cg_stub_log("CGFontCreateGlyphPath", "font=%p glyph=%u", (void *)font, (unsigned)glyph);
    if (!font) return NULL;
    CGFloat w = (glyph == 0) ? 0.0 : 500.0;
    CGFloat h = 700.0;
    return CGPathCreateWithRoundedRect((CGRect){ { 0.0, 0.0 }, { w, h } }, 0.0, 0.0, textMatrix);
}
CG_EXPORT(CGFontCreateGlyphPath);

void CGFontGetGlyphIdentifiers(
    CGFontRef font, const CGGlyph *glyphs, size_t count, uint32_t *identifiers)
{
    cg_stub_log("CGFontGetGlyphIdentifiers", "font=%p count=%zu", (void *)font, count);
    if (!glyphs || !identifiers) return;
    uint32_t seed = (uint32_t)CGFontGetIdentifier(font);
    for (size_t i = 0; i < count; ++i) {
        identifiers[i] = (seed * 2654435761U) ^ ((uint32_t)glyphs[i] + 1U);
    }
}
CG_EXPORT(CGFontGetGlyphIdentifiers);

uint64_t CGFontGetIdentifier(CGFontRef font) {
    cg_stub_log("CGFontGetIdentifier", "font=%p", (void *)font);
    if (cg_obj_is_kind(font, CG_OBJ_FONT)) {
        return ((const CGFontImpl *)font)->identifier;
    }
    return font ? ((uint64_t)(uintptr_t)font >> 4) : 0ULL;
}
CG_EXPORT(CGFontGetIdentifier);

uint32_t CGFontGetQuantizationLevelWithStyle(CGFontRef font, uint32_t style) {
    (void)font;
    cg_stub_log("CGFontGetQuantizationLevelWithStyle", "font=%p style=%u", (void *)font, style);
    return (style & 0xFFU) ? 4U : 1U;
}
CG_EXPORT(CGFontGetQuantizationLevelWithStyle);

uint32_t CGFontRenderingGetCustomAntialiasingStyle(uint32_t style) {
    cg_stub_log("CGFontRenderingGetCustomAntialiasingStyle", "style=%u", style);
    return style | 1U;
}
CG_EXPORT(CGFontRenderingGetCustomAntialiasingStyle);

CGGlyphBuilderRef CGGlyphBuilderCreate(
    CGFontRef font, const CGAffineTransform *matrix, uint32_t mode)
{
    cg_stub_log("CGGlyphBuilderCreate", "font=%p mode=%u", (void *)font, mode);
    CGGlyphBuilderImpl *gb = (CGGlyphBuilderImpl *)cg_obj_alloc(
        sizeof(CGGlyphBuilderImpl), CG_OBJ_GLYPH_BUILDER, cg_glyph_builder_dtor);
    if (!gb) return NULL;
    gb->font = font ? (CGFontRef)cg_obj_retain(font) : NULL;
    gb->matrix = matrix ? *matrix : cg_affine_identity();
    gb->mode = mode;
    memset(gb->dummy_bitmap, 0xFF, sizeof(gb->dummy_bitmap));
    return (CGGlyphBuilderRef)gb;
}
CG_EXPORT(CGGlyphBuilderCreate);

bool CGGlyphBuilderLockBitmaps(
    CGGlyphBuilderRef builder, const CGGlyph *glyphs, size_t count, const void **outBitmaps)
{
    (void)glyphs;
    cg_stub_log("CGGlyphBuilderLockBitmaps", "builder=%p count=%zu", (void *)builder, count);
    if (!builder || !outBitmaps) return false;
    const void *bmp = cg_obj_is_kind(builder, CG_OBJ_GLYPH_BUILDER)
        ? (const void *)((const CGGlyphBuilderImpl *)builder)->dummy_bitmap
        : (const void *)builder;
    for (size_t i = 0; i < count; ++i) {
        outBitmaps[i] = bmp;
    }
    return true;
}
CG_EXPORT(CGGlyphBuilderLockBitmaps);

void CGGlyphBuilderUnlockBitmaps(CGGlyphBuilderRef builder, const void **bitmaps, size_t count) {
    (void)bitmaps;
    cg_stub_log("CGGlyphBuilderUnlockBitmaps", "builder=%p count=%zu", (void *)builder, count);
}
CG_EXPORT(CGGlyphBuilderUnlockBitmaps);

void CGGlyphBuilderRelease(CGGlyphBuilderRef builder) {
    cg_stub_log("CGGlyphBuilderRelease", "builder=%p", (void *)builder);
    cg_obj_release(builder);
}
CG_EXPORT(CGGlyphBuilderRelease);

/* ============================================================================
 * 5. CGRegion, CGRegionEnumerator & shape_* Primitives (21 Symbols)
 * ============================================================================ */

typedef struct CGRegionImpl {
    CGObjectHeader hdr;
    CGRect        *rects;
    size_t         count;
    size_t         capacity;
    CGRect         bbox;
} CGRegionImpl;

typedef struct CGRegionEnumImpl {
    CGObjectHeader hdr;
    CGRegionRef    region;
    size_t         index;
} CGRegionEnumImpl;

static void cg_region_dtor(void *p) {
    CGRegionImpl *r = (CGRegionImpl *)p;
    free(r->rects);
}

static void cg_region_enum_dtor(void *p) {
    CGRegionEnumImpl *e = (CGRegionEnumImpl *)p;
    if (e->region) cg_obj_release(e->region);
}

static bool cg_rect_is_empty(CGRect r) {
    CGRect s = CGRectStandardize(r);
    return s.size.width <= 0.0 || s.size.height <= 0.0;
}

static CGRect cg_rect_union(CGRect a, CGRect b) {
    if (cg_rect_is_empty(a)) return CGRectStandardize(b);
    if (cg_rect_is_empty(b)) return CGRectStandardize(a);
    a = CGRectStandardize(a);
    b = CGRectStandardize(b);
    CGFloat minx = fmin(a.origin.x, b.origin.x);
    CGFloat miny = fmin(a.origin.y, b.origin.y);
    CGFloat maxx = fmax(a.origin.x + a.size.width,  b.origin.x + b.size.width);
    CGFloat maxy = fmax(a.origin.y + a.size.height, b.origin.y + b.size.height);
    return (CGRect){ { minx, miny }, { maxx - minx, maxy - miny } };
}

static CGRect cg_rect_intersect(CGRect a, CGRect b) {
    a = CGRectStandardize(a);
    b = CGRectStandardize(b);
    CGFloat minx = fmax(a.origin.x, b.origin.x);
    CGFloat miny = fmax(a.origin.y, b.origin.y);
    CGFloat maxx = fmin(a.origin.x + a.size.width,  b.origin.x + b.size.width);
    CGFloat maxy = fmin(a.origin.y + a.size.height, b.origin.y + b.size.height);
    if (maxx <= minx || maxy <= miny) {
        return (CGRect){ { 0.0, 0.0 }, { 0.0, 0.0 } };
    }
    return (CGRect){ { minx, miny }, { maxx - minx, maxy - miny } };
}

static void cg_region_add_rect_internal(CGRegionImpl *reg, CGRect r) {
    r = CGRectStandardize(r);
    if (cg_rect_is_empty(r)) return;
    if (reg->count >= reg->capacity) {
        size_t ncap = reg->capacity ? reg->capacity * 2 : 8;
        CGRect *nr = (CGRect *)realloc(reg->rects, ncap * sizeof(CGRect));
        if (!nr) return;
        reg->rects = nr;
        reg->capacity = ncap;
    }
    reg->rects[reg->count++] = r;
    reg->bbox = (reg->count == 1) ? r : cg_rect_union(reg->bbox, r);
}

CGRegionRef CGRegionCreateEmptyRegion(void) {
    cg_stub_log("CGRegionCreateEmptyRegion", "");
    return (CGRegionRef)cg_obj_alloc(sizeof(CGRegionImpl), CG_OBJ_REGION, cg_region_dtor);
}
CG_EXPORT(CGRegionCreateEmptyRegion);

CGRegionRef CGRegionCreateWithRect(CGRect rect) {
    cg_stub_log("CGRegionCreateWithRect", "rect=(%g,%g,%g,%g)",
                rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    CGRegionRef r = CGRegionCreateEmptyRegion();
    if (r) cg_region_add_rect_internal((CGRegionImpl *)r, rect);
    return r;
}
CG_EXPORT(CGRegionCreateWithRect);

CGRegionRef CGRegionCreateUnionWithRect(CGRegionRef region, CGRect rect) {
    cg_stub_log("CGRegionCreateUnionWithRect", "region=%p", (void *)region);
    CGRegionRef out = CGRegionCreateEmptyRegion();
    if (!out) return NULL;
    if (cg_obj_is_kind(region, CG_OBJ_REGION)) {
        const CGRegionImpl *src = (const CGRegionImpl *)region;
        for (size_t i = 0; i < src->count; ++i) {
            cg_region_add_rect_internal((CGRegionImpl *)out, src->rects[i]);
        }
    }
    cg_region_add_rect_internal((CGRegionImpl *)out, rect);
    return out;
}
CG_EXPORT(CGRegionCreateUnionWithRect);

CGRegionRef CGRegionCreateUnionWithRegion(CGRegionRef r1, CGRegionRef r2) {
    cg_stub_log("CGRegionCreateUnionWithRegion", "r1=%p r2=%p", (void *)r1, (void *)r2);
    CGRegionRef out = CGRegionCreateEmptyRegion();
    if (!out) return NULL;
    if (cg_obj_is_kind(r1, CG_OBJ_REGION)) {
        const CGRegionImpl *s1 = (const CGRegionImpl *)r1;
        for (size_t i = 0; i < s1->count; ++i) cg_region_add_rect_internal((CGRegionImpl *)out, s1->rects[i]);
    }
    if (cg_obj_is_kind(r2, CG_OBJ_REGION)) {
        const CGRegionImpl *s2 = (const CGRegionImpl *)r2;
        for (size_t i = 0; i < s2->count; ++i) cg_region_add_rect_internal((CGRegionImpl *)out, s2->rects[i]);
    }
    return out;
}
CG_EXPORT(CGRegionCreateUnionWithRegion);

CGRegionRef CGRegionCreateIntersectionWithRect(CGRegionRef region, CGRect rect) {
    cg_stub_log("CGRegionCreateIntersectionWithRect", "region=%p", (void *)region);
    CGRegionRef out = CGRegionCreateEmptyRegion();
    if (!out) return NULL;
    if (cg_obj_is_kind(region, CG_OBJ_REGION)) {
        const CGRegionImpl *src = (const CGRegionImpl *)region;
        for (size_t i = 0; i < src->count; ++i) {
            CGRect clipped = cg_rect_intersect(src->rects[i], rect);
            cg_region_add_rect_internal((CGRegionImpl *)out, clipped);
        }
    }
    return out;
}
CG_EXPORT(CGRegionCreateIntersectionWithRect);

bool CGRegionContainsRect(CGRegionRef region, CGRect rect) {
    cg_stub_log("CGRegionContainsRect", "region=%p", (void *)region);
    if (!cg_obj_is_kind(region, CG_OBJ_REGION)) return false;
    rect = CGRectStandardize(rect);
    if (cg_rect_is_empty(rect)) return true;
    const CGRegionImpl *r = (const CGRegionImpl *)region;
    for (size_t i = 0; i < r->count; ++i) {
        CGRect s = r->rects[i];
        if (rect.origin.x >= s.origin.x &&
            rect.origin.y >= s.origin.y &&
            (rect.origin.x + rect.size.width) <= (s.origin.x + s.size.width) &&
            (rect.origin.y + rect.size.height) <= (s.origin.y + s.size.height)) {
            return true;
        }
    }
    return false;
}
CG_EXPORT(CGRegionContainsRect);

CGRect CGRegionGetBoundingBox(CGRegionRef region) {
    cg_stub_log("CGRegionGetBoundingBox", "region=%p", (void *)region);
    if (cg_obj_is_kind(region, CG_OBJ_REGION)) {
        return ((const CGRegionImpl *)region)->bbox;
    }
    return (CGRect){ { 0, 0 }, { 0, 0 } };
}
CG_EXPORT(CGRegionGetBoundingBox);

bool CGRegionIsEmpty(CGRegionRef region) {
    cg_stub_log("CGRegionIsEmpty", "region=%p", (void *)region);
    if (cg_obj_is_kind(region, CG_OBJ_REGION)) {
        return ((const CGRegionImpl *)region)->count == 0;
    }
    return true;
}
CG_EXPORT(CGRegionIsEmpty);

bool CGRegionIsValid(CGRegionRef region) {
    cg_stub_log("CGRegionIsValid", "region=%p", (void *)region);
    return cg_obj_is_kind(region, CG_OBJ_REGION);
}
CG_EXPORT(CGRegionIsValid);

CGRegionRef CGRegionRetain(CGRegionRef region) {
    cg_stub_log("CGRegionRetain", "region=%p", (void *)region);
    return (CGRegionRef)cg_obj_retain(region);
}
CG_EXPORT(CGRegionRetain);

void CGRegionRelease(CGRegionRef region) {
    cg_stub_log("CGRegionRelease", "region=%p", (void *)region);
    cg_obj_release(region);
}
CG_EXPORT(CGRegionRelease);

CGRegionEnumeratorRef CGRegionEnumeratorCreate(CGRegionRef region, int32_t direction) {
    (void)direction;
    cg_stub_log("CGRegionEnumeratorCreate", "region=%p", (void *)region);
    if (!cg_obj_is_kind(region, CG_OBJ_REGION)) return NULL;
    CGRegionEnumImpl *en = (CGRegionEnumImpl *)cg_obj_alloc(
        sizeof(CGRegionEnumImpl), CG_OBJ_REGION_ENUM, cg_region_enum_dtor);
    if (!en) return NULL;
    en->region = (CGRegionRef)cg_obj_retain(region);
    en->index = 0;
    return (CGRegionEnumeratorRef)en;
}
CG_EXPORT(CGRegionEnumeratorCreate);

const CGRect *CGRegionEnumeratorGetNextRect(CGRegionEnumeratorRef enumerator) {
    cg_stub_log("CGRegionEnumeratorGetNextRect", "enum=%p", (void *)enumerator);
    if (!cg_obj_is_kind(enumerator, CG_OBJ_REGION_ENUM)) return NULL;
    CGRegionEnumImpl *en = (CGRegionEnumImpl *)enumerator;
    const CGRegionImpl *r = (const CGRegionImpl *)en->region;
    if (!r || en->index >= r->count) return NULL;
    return &r->rects[en->index++];
}
CG_EXPORT(CGRegionEnumeratorGetNextRect);

void CGRegionEnumeratorRelease(CGRegionEnumeratorRef enumerator) {
    cg_stub_log("CGRegionEnumeratorRelease", "enum=%p", (void *)enumerator);
    cg_obj_release(enumerator);
}
CG_EXPORT(CGRegionEnumeratorRelease);

/* shape_* low-level CoreGraphics shape algebra */
void *shape_empty(void) {
    cg_stub_log("shape_empty", "");
    return (void *)CGRegionCreateEmptyRegion();
}
CG_EXPORT(shape_empty);

void *shape_alloc_bounds(CGRect bounds) {
    cg_stub_log("shape_alloc_bounds", "bounds=(%g,%g,%g,%g)",
                bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height);
    return (void *)CGRegionCreateWithRect(bounds);
}
CG_EXPORT(shape_alloc_bounds);

CGRect shape_bounds(const void *shape) {
    cg_stub_log("shape_bounds", "shape=%p", shape);
    return CGRegionGetBoundingBox((CGRegionRef)shape);
}
CG_EXPORT(shape_bounds);

void *shape_copy(const void *shape) {
    cg_stub_log("shape_copy", "shape=%p", shape);
    if (!shape) return shape_empty();
    return (void *)CGRegionCreateUnionWithRegion((CGRegionRef)shape, NULL);
}
CG_EXPORT(shape_copy);

void *shape_union(const void *s1, const void *s2) {
    cg_stub_log("shape_union", "s1=%p s2=%p", s1, s2);
    return (void *)CGRegionCreateUnionWithRegion((CGRegionRef)s1, (CGRegionRef)s2);
}
CG_EXPORT(shape_union);

bool shape_is_empty(const void *shape) {
    cg_stub_log("shape_is_empty", "shape=%p", shape);
    return CGRegionIsEmpty((CGRegionRef)shape);
}
CG_EXPORT(shape_is_empty);

void shape_free(void *shape) {
    cg_stub_log("shape_free", "shape=%p", shape);
    CGRegionRelease((CGRegionRef)shape);
}
CG_EXPORT(shape_free);
