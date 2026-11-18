#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ============================================================================
 * 1. vImage Buffer Validation, Init, Copy, Fill, ByteSwap, ResamplingFilter
 * ============================================================================ */

static inline vImage_Error check_buf(const vImage_Buffer *b, bool allow_null_data) {
    if (!b) return kvImageNullPointerArgument;
    if (!allow_null_data && !b->data) return kvImageNullPointerArgument;
    if (b->height > 0 && b->width > 0 && b->rowBytes == 0 && !allow_null_data) return kvImageInvalidRowBytes;
    return kvImageNoError;
}

vImage_Error vImageBuffer_Init(vImage_Buffer *buf, vImagePixelCount height, vImagePixelCount width, uint32_t pixelBits, vImage_Flags flags) {
    ACCEL_LOG("h=%lu w=%lu bits=%u flags=0x%x", height, width, pixelBits, flags);
    if (!buf) return kvImageNullPointerArgument;
    if (pixelBits == 0) return kvImageInvalidParameter;
    size_t min_row = ((size_t)width * (size_t)pixelBits + 7u) / 8u;
    size_t aligned_row = (min_row + 63u) & ~(size_t)63u;
    if (aligned_row == 0) aligned_row = 64u;
    if (flags & kvImageGetTempBufferSize) return 0;

    buf->height = height;
    buf->width = width;
    if (!(flags & kvImageNoAllocate)) {
        buf->rowBytes = aligned_row;
        size_t total = (height > 0 ? (size_t)height : 1u) * aligned_row;
        void *mem = NULL;
        if (posix_memalign(&mem, 64, total) != 0 || !mem) {
            buf->data = NULL;
            return kvImageMemoryAllocationError;
        }
        memset(mem, 0, total);
        buf->data = mem;
    } else if (buf->rowBytes == 0) {
        buf->rowBytes = min_row;
    }
    return kvImageNoError;
}

Boolean vImageCGImageFormat_IsEqual(const vImage_CGImageFormat *f1, const vImage_CGImageFormat *f2) {
    ACCEL_LOG("f1=%p f2=%p", (const void *)f1, (const void *)f2);
    if (f1 == f2) return 1;
    if (!f1 || !f2) return 0;
    if (f1->bitsPerComponent != f2->bitsPerComponent) return 0;
    if (f1->bitsPerPixel != f2->bitsPerPixel) return 0;
    if ((f1->bitmapInfo & 0x1Fu) != (f2->bitmapInfo & 0x1Fu)) return 0;
    if ((f1->bitmapInfo & 0x7000u) != (f2->bitmapInfo & 0x7000u)) return 0;
    if (f1->colorSpace != f2->colorSpace) return 0;
    if (f1->decode != f2->decode) {
        if (!f1->decode || !f2->decode) return 0;
    }
    return 1;
}

typedef struct {
    uint32_t magic;
    vImagePixelCount width;
    vImagePixelCount height;
    size_t rowBytes;
    vImage_CGImageFormat fmt;
    uint8_t *owned_pixels;
    void (*release_cb)(void *userData, void *buf_data);
    void *user_data;
    void *ext_data;
} SyntheticCGImage;

#define VIMG_CGIMAGE_MAGIC 0x56434749u

CGImageRef vImageCreateCGImageFromBuffer(const vImage_Buffer *buf, const vImage_CGImageFormat *format, void (*callback)(void *userData, void *buf_data), void *userData, vImage_Flags flags, vImage_Error *error) {
    ACCEL_LOG("buf=%p format=%p flags=0x%x", (const void *)buf, (const void *)format, flags);
    if (!buf || !buf->data || !format) {
        if (error) *error = kvImageNullPointerArgument;
        return NULL;
    }
    if (format->bitsPerComponent == 0 || format->bitsPerPixel == 0) {
        if (error) *error = kvImageInvalidImageFormat;
        return NULL;
    }
    SyntheticCGImage *img = (SyntheticCGImage *)calloc(1, sizeof(*img));
    if (!img) {
        if (error) *error = kvImageMemoryAllocationError;
        return NULL;
    }
    img->magic = VIMG_CGIMAGE_MAGIC;
    img->width = buf->width;
    img->height = buf->height;
    img->rowBytes = buf->rowBytes;
    img->fmt = *format;
    if (flags & kvImageNoAllocate) {
        img->ext_data = buf->data;
        img->release_cb = callback;
        img->user_data = userData;
    } else {
        size_t bytes = (size_t)buf->height * buf->rowBytes;
        img->owned_pixels = (uint8_t *)malloc(bytes ? bytes : 1);
        if (!img->owned_pixels) {
            free(img);
            if (error) *error = kvImageMemoryAllocationError;
            return NULL;
        }
        if (bytes > 0) memcpy(img->owned_pixels, buf->data, bytes);
        if (callback) callback(userData, buf->data);
    }
    if (error) *error = kvImageNoError;
    return (CGImageRef)img;
}

vImage_Error vImageBuffer_InitWithCGImage(vImage_Buffer *buf, vImage_CGImageFormat *format, const CGFloat *backgroundColor, CGImageRef image, vImage_Flags flags) {
    ACCEL_LOG("buf=%p format=%p image=%p", (void *)buf, (void *)format, image);
    (void)backgroundColor;
    if (!buf || !format) return kvImageNullPointerArgument;
    if (!image) return kvImageInvalidImageObject;
    const SyntheticCGImage *img = (const SyntheticCGImage *)image;
    if (img->magic == VIMG_CGIMAGE_MAGIC) {
        uint32_t bpp = format->bitsPerPixel ? format->bitsPerPixel : img->fmt.bitsPerPixel;
        vImage_Error err = vImageBuffer_Init(buf, img->height, img->width, bpp ? bpp : 32, flags);
        if (err != kvImageNoError) return err;
        const uint8_t *src_p = img->owned_pixels ? img->owned_pixels : (const uint8_t *)img->ext_data;
        if (src_p && buf->data) {
            size_t copy_rb = (img->rowBytes < buf->rowBytes) ? img->rowBytes : buf->rowBytes;
            for (vImagePixelCount y = 0; y < img->height; y++) {
                memcpy((uint8_t *)buf->data + y * buf->rowBytes, src_p + y * img->rowBytes, copy_rb);
            }
        }
        return kvImageNoError;
    }
    /* Opaque external CGImageRef fallback: allocate 1x1 or existing buf size cleanly */
    vImagePixelCount h = buf->height ? buf->height : 1;
    vImagePixelCount w = buf->width ? buf->width : 1;
    uint32_t bpp = format->bitsPerPixel ? format->bitsPerPixel : 32;
    return vImageBuffer_Init(buf, h, w, bpp, flags);
}

vImage_Error vImageCopyBuffer(const vImage_Buffer *src, const vImage_Buffer *dest, size_t pixelSize, vImage_Flags flags) {
    ACCEL_LOG("pixelSize=%zu flags=0x%x", pixelSize, flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false);
    if (err) return err;
    err = check_buf(dest, false);
    if (err) return err;
    if (pixelSize == 0) return kvImageInvalidParameter;
    vImagePixelCount h = (src->height < dest->height) ? src->height : dest->height;
    vImagePixelCount w = (src->width < dest->width) ? src->width : dest->width;
    size_t row_bytes = (size_t)w * pixelSize;
    for (vImagePixelCount y = 0; y < h; y++) {
        memmove((uint8_t *)dest->data + y * dest->rowBytes,
                (const uint8_t *)src->data + y * src->rowBytes, row_bytes);
    }
    return kvImageNoError;
}

vImage_Error vImageBufferFill_ARGB8888(const vImage_Buffer *dest, const Pixel_8888 color, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!color) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(dest, false);
    if (err) return err;
    for (vImagePixelCount y = 0; y < dest->height; y++) {
        uint8_t *row = (uint8_t *)dest->data + y * dest->rowBytes;
        for (vImagePixelCount x = 0; x < dest->width; x++) {
            memcpy(row + x * 4, color, 4);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageBufferFill_ARGBFFFF(const vImage_Buffer *dest, const Pixel_FFFF color, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!color) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(dest, false);
    if (err) return err;
    for (vImagePixelCount y = 0; y < dest->height; y++) {
        float *row = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (vImagePixelCount x = 0; x < dest->width; x++) {
            row[x * 4 + 0] = color[0];
            row[x * 4 + 1] = color[1];
            row[x * 4 + 2] = color[2];
            row[x * 4 + 3] = color[3];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageByteSwap_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false);
    if (err) return err;
    err = check_buf(dest, false);
    if (err) return err;
    vImagePixelCount h = (src->height < dest->height) ? src->height : dest->height;
    vImagePixelCount w = (src->width < dest->width) ? src->width : dest->width;
    for (vImagePixelCount y = 0; y < h; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (vImagePixelCount x = 0; x < w; x++) {
            uint16_t v = sr[x];
            dr[x] = (uint16_t)((v >> 8) | (v << 8));
        }
    }
    return kvImageNoError;
}

typedef struct {
    uint32_t magic;
    float scale;
    float kernel_width;
    vImage_Flags flags;
} VImgResamplingFilterImpl;

#define VIMG_FILTER_MAGIC 0x56525346u

size_t vImageGetResamplingFilterSize(float scale, void (*kernelFunc)(const float *xArray, float *yArray, unsigned long count, void *userData), float kernelWidth, vImage_Flags flags) {
    ACCEL_LOG("scale=%g kw=%g flags=0x%x", (double)scale, (double)kernelWidth, flags);
    (void)scale; (void)kernelFunc; (void)kernelWidth; (void)flags;
    return sizeof(VImgResamplingFilterImpl) + 256u;
}

ResamplingFilter vImageNewResamplingFilter(float scale, vImage_Flags flags) {
    ACCEL_LOG("scale=%g flags=0x%x", (double)scale, flags);
    if (!(scale > 0.0f)) return NULL;
    VImgResamplingFilterImpl *f = (VImgResamplingFilterImpl *)calloc(1, sizeof(*f) + 256u);
    if (!f) return NULL;
    f->magic = VIMG_FILTER_MAGIC;
    f->scale = scale;
    f->kernel_width = (flags & kvImageHighQualityResampling) ? 3.0f : 1.0f;
    f->flags = flags;
    return (ResamplingFilter)f;
}

vImage_Error vImageNewResamplingFilterForFunctionUsingBuffer(ResamplingFilter filter, float scale, void (*kernelFunc)(const float *xArray, float *yArray, unsigned long count, void *userData), float kernelWidth, void *userData, vImage_Flags flags) {
    ACCEL_LOG("filter=%p scale=%g kw=%g", filter, (double)scale, (double)kernelWidth);
    if (!filter) return kvImageNullPointerArgument;
    if (!(scale > 0.0f) || !(kernelWidth >= 0.0f)) return kvImageInvalidParameter;
    VImgResamplingFilterImpl *f = (VImgResamplingFilterImpl *)filter;
    f->magic = VIMG_FILTER_MAGIC;
    f->scale = scale;
    f->kernel_width = (kernelWidth > 0.0f) ? kernelWidth : 1.0f;
    f->flags = flags;
    if (kernelFunc) {
        float xs[4] = { 0.0f, 0.25f, 0.5f, 0.75f };
        float ys[4] = { 0.0f, 0.0f, 0.0f, 0.0f };
        kernelFunc(xs, ys, 4, userData);
    }
    return kvImageNoError;
}

void vImageDestroyResamplingFilter(ResamplingFilter filter) {
    ACCEL_LOG("filter=%p", filter);
    free(filter);
}

/* ============================================================================
 * 2. Separable High-Quality Lanczos-3 / Antialiased Tent Resampler (All 14 Scale Formats)
 * ============================================================================ */

static inline double sinc_pi(double x) {
    if (fabs(x) < 1e-8) return 1.0;
    double px = M_PI * x;
    return sin(px) / px;
}

static inline double resample_weight(double d, double a, bool lanczos) {
    double ad = fabs(d);
    if (lanczos) {
        if (ad >= a) return 0.0;
        return sinc_pi(d) * sinc_pi(d / a);
    }
    if (ad >= 1.0) return 0.0;
    return 1.0 - ad;
}

typedef void (*UnpackRowFn)(const void *src_row, float *dst_f, size_t width);
typedef void (*PackRowFn)(const float *src_f, void *dst_row, size_t width);

static vImage_Error resample_separable(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags, size_t channels, UnpackRowFn unpack_fn, PackRowFn pack_fn) {
    bool size_only = (flags & kvImageGetTempBufferSize) != 0;
    if (!src || !dest) return kvImageNullPointerArgument;
    if (size_only) {
        size_t scratch = (size_t)src->height * (size_t)dest->width * channels * sizeof(float);
        if (scratch > 16u * 1024u * 1024u) scratch = (size_t)dest->width * channels * 16u * sizeof(float);
        return (vImage_Error)scratch;
    }
    vImage_Error err = check_buf(src, false);
    if (err) return err;
    err = check_buf(dest, false);
    if (err) return err;
    if (dest->width == 0 || dest->height == 0) return kvImageNoError;
    if (src->width == 0 || src->height == 0) return kvImageRoiLargerThanInputBuffer;
    (void)tempBuffer;

    size_t sw = src->width, sh = src->height;
    size_t dw = dest->width, dh = dest->height;

    /* Fast exact 1:1 path */
    if (sw == dw && sh == dh) {
        float *row_f = (float *)malloc(sw * channels * sizeof(float));
        if (!row_f) return kvImageMemoryAllocationError;
        for (size_t y = 0; y < sh; y++) {
            unpack_fn((const uint8_t *)src->data + y * src->rowBytes, row_f, sw);
            pack_fn(row_f, (uint8_t *)dest->data + y * dest->rowBytes, dw);
        }
        free(row_f);
        return kvImageNoError;
    }

    bool hq = (flags & kvImageHighQualityResampling) != 0;
    double base_a = hq ? 3.0 : 1.0;

    /* Intermediate buffer: sh rows x dw cols x channels */
    float *horiz = (float *)malloc(sh * dw * channels * sizeof(float));
    float *src_row_f = (float *)malloc(sw * channels * sizeof(float));
    float *dst_row_f = (float *)malloc(dw * channels * sizeof(float));
    if (!horiz || !src_row_f || !dst_row_f) {
        free(horiz); free(src_row_f); free(dst_row_f);
        return kvImageMemoryAllocationError;
    }

    /* Precompute horizontal filter taps per destination x */
    double scale_x = (double)dw / (double)sw;
    double filter_scale_x = (scale_x < 1.0) ? scale_x : 1.0;
    double support_x = base_a / filter_scale_x;
    int max_taps_x = (int)ceil(2.0 * support_x) + 3;
    int *tap_start_x = (int *)malloc(dw * sizeof(int));
    int *tap_cnt_x = (int *)malloc(dw * sizeof(int));
    float *tap_w_x = (float *)malloc(dw * (size_t)max_taps_x * sizeof(float));
    if (!tap_start_x || !tap_cnt_x || !tap_w_x) {
        free(horiz); free(src_row_f); free(dst_row_f);
        free(tap_start_x); free(tap_cnt_x); free(tap_w_x);
        return kvImageMemoryAllocationError;
    }

    for (size_t dx = 0; dx < dw; dx++) {
        double center = ((double)dx + 0.5) / scale_x - 0.5;
        int left = (int)floor(center - support_x);
        int right = (int)ceil(center + support_x);
        int cnt = right - left + 1;
        if (cnt > max_taps_x) cnt = max_taps_x;
        tap_start_x[dx] = left;
        tap_cnt_x[dx] = cnt;
        double wsum = 0.0;
        for (int k = 0; k < cnt; k++) {
            double d = ((double)(left + k) - center) * filter_scale_x;
            double w = resample_weight(d, base_a, hq);
            tap_w_x[dx * (size_t)max_taps_x + (size_t)k] = (float)w;
            wsum += w;
        }
        if (fabs(wsum) > 1e-12) {
            float inv = (float)(1.0 / wsum);
            for (int k = 0; k < cnt; k++) tap_w_x[dx * (size_t)max_taps_x + (size_t)k] *= inv;
        } else {
            tap_w_x[dx * (size_t)max_taps_x] = 1.0f;
            tap_cnt_x[dx] = 1;
            tap_start_x[dx] = (int)llround(center);
        }
    }

    /* Horizontal pass */
    for (size_t sy = 0; sy < sh; sy++) {
        unpack_fn((const uint8_t *)src->data + sy * src->rowBytes, src_row_f, sw);
        float *h_out = horiz + sy * dw * channels;
        for (size_t dx = 0; dx < dw; dx++) {
            int left = tap_start_x[dx];
            int cnt = tap_cnt_x[dx];
            const float *ws = &tap_w_x[dx * (size_t)max_taps_x];
            double acc[4] = { 0.0, 0.0, 0.0, 0.0 };
            for (int k = 0; k < cnt; k++) {
                int sx = left + k;
                if (sx < 0) sx = 0;
                if ((size_t)sx >= sw) sx = (int)(sw - 1);
                double w = (double)ws[k];
                const float *px = &src_row_f[(size_t)sx * channels];
                for (size_t c = 0; c < channels; c++) acc[c] += w * (double)px[c];
            }
            for (size_t c = 0; c < channels; c++) h_out[dx * channels + c] = (float)acc[c];
        }
    }

    free(tap_start_x);
    free(tap_cnt_x);
    free(tap_w_x);

    /* Vertical pass */
    double scale_y = (double)dh / (double)sh;
    double filter_scale_y = (scale_y < 1.0) ? scale_y : 1.0;
    double support_y = base_a / filter_scale_y;
    int max_taps_y = (int)ceil(2.0 * support_y) + 3;
    float *ws_y = (float *)malloc((size_t)max_taps_y * sizeof(float));
    if (!ws_y) {
        free(horiz); free(src_row_f); free(dst_row_f);
        return kvImageMemoryAllocationError;
    }

    for (size_t dy = 0; dy < dh; dy++) {
        double center = ((double)dy + 0.5) / scale_y - 0.5;
        int top = (int)floor(center - support_y);
        int bot = (int)ceil(center + support_y);
        int cnt = bot - top + 1;
        if (cnt > max_taps_y) cnt = max_taps_y;
        double wsum = 0.0;
        for (int k = 0; k < cnt; k++) {
            double d = ((double)(top + k) - center) * filter_scale_y;
            double w = resample_weight(d, base_a, hq);
            ws_y[k] = (float)w;
            wsum += w;
        }
        if (fabs(wsum) > 1e-12) {
            float inv = (float)(1.0 / wsum);
            for (int k = 0; k < cnt; k++) ws_y[k] *= inv;
        } else {
            ws_y[0] = 1.0f;
            cnt = 1;
            top = (int)llround(center);
        }

        memset(dst_row_f, 0, dw * channels * sizeof(float));
        for (int k = 0; k < cnt; k++) {
            int sy = top + k;
            if (sy < 0) sy = 0;
            if ((size_t)sy >= sh) sy = (int)(sh - 1);
            float w = ws_y[k];
            const float *h_row = horiz + (size_t)sy * dw * channels;
            size_t len = dw * channels;
            for (size_t i = 0; i < len; i++) {
                dst_row_f[i] += w * h_row[i];
            }
        }
        pack_fn(dst_row_f, (uint8_t *)dest->data + dy * dest->rowBytes, dw);
    }

    free(ws_y);
    free(horiz);
    free(src_row_f);
    free(dst_row_f);
    return kvImageNoError;
}

static void unpack_u8_1(const void *s, float *d, size_t w) { const uint8_t *p = (const uint8_t *)s; for (size_t i = 0; i < w; i++) d[i] = (float)p[i]; }
static void pack_u8_1(const float *s, void *d, size_t w)   { uint8_t *p = (uint8_t *)d; for (size_t i = 0; i < w; i++) p[i] = accel_clamp_u8_float(s[i]); }
static void unpack_u8_2(const void *s, float *d, size_t w) { unpack_u8_1(s, d, w * 2); }
static void pack_u8_2(const float *s, void *d, size_t w)   { pack_u8_1(s, d, w * 2); }
static void unpack_u8_4(const void *s, float *d, size_t w) { unpack_u8_1(s, d, w * 4); }
static void pack_u8_4(const float *s, void *d, size_t w)   { pack_u8_1(s, d, w * 4); }

static void unpack_u16_1(const void *s, float *d, size_t w) { const uint16_t *p = (const uint16_t *)s; for (size_t i = 0; i < w; i++) d[i] = (float)p[i]; }
static void pack_u16_1(const float *s, void *d, size_t w)   { uint16_t *p = (uint16_t *)d; for (size_t i = 0; i < w; i++) p[i] = accel_clamp_u16_float(s[i]); }
static void unpack_u16_2(const void *s, float *d, size_t w) { unpack_u16_1(s, d, w * 2); }
static void pack_u16_2(const float *s, void *d, size_t w)   { pack_u16_1(s, d, w * 2); }
static void unpack_u16_4(const void *s, float *d, size_t w) { unpack_u16_1(s, d, w * 4); }
static void pack_u16_4(const float *s, void *d, size_t w)   { pack_u16_1(s, d, w * 4); }

static void unpack_s16_1(const void *s, float *d, size_t w) { const int16_t *p = (const int16_t *)s; for (size_t i = 0; i < w; i++) d[i] = (float)p[i]; }
static void pack_s16_1(const float *s, void *d, size_t w)   { int16_t *p = (int16_t *)d; for (size_t i = 0; i < w; i++) p[i] = accel_clamp_s16_float(s[i]); }
static void unpack_s16_4(const void *s, float *d, size_t w) { unpack_s16_1(s, d, w * 4); }
static void pack_s16_4(const float *s, void *d, size_t w)   { pack_s16_1(s, d, w * 4); }

static void unpack_f16_1(const void *s, float *d, size_t w) { const uint16_t *p = (const uint16_t *)s; for (size_t i = 0; i < w; i++) d[i] = accel_fp16_to_fp32(p[i]); }
static void pack_f16_1(const float *s, void *d, size_t w)   { uint16_t *p = (uint16_t *)d; for (size_t i = 0; i < w; i++) p[i] = accel_fp32_to_fp16(s[i]); }
static void unpack_f16_2(const void *s, float *d, size_t w) { unpack_f16_1(s, d, w * 2); }
static void pack_f16_2(const float *s, void *d, size_t w)   { pack_f16_1(s, d, w * 2); }
static void unpack_f16_4(const void *s, float *d, size_t w) { unpack_f16_1(s, d, w * 4); }
static void pack_f16_4(const float *s, void *d, size_t w)   { pack_f16_1(s, d, w * 4); }

static void unpack_f32_1(const void *s, float *d, size_t w) { memcpy(d, s, w * sizeof(float)); }
static void pack_f32_1(const float *s, void *d, size_t w)   { memcpy(d, s, w * sizeof(float)); }
static void unpack_f32_4(const void *s, float *d, size_t w) { memcpy(d, s, w * 4 * sizeof(float)); }
static void pack_f32_4(const float *s, void *d, size_t w)   { memcpy(d, s, w * 4 * sizeof(float)); }

static void unpack_xrgb2101010w(const void *s, float *d, size_t w) {
    const uint32_t *p = (const uint32_t *)s;
    for (size_t i = 0; i < w; i++) {
        uint32_t v = p[i];
        d[i * 4 + 0] = (float)((v >> 30) & 0x3u);
        d[i * 4 + 1] = (float)((v >> 20) & 0x3FFu);
        d[i * 4 + 2] = (float)((v >> 10) & 0x3FFu);
        d[i * 4 + 3] = (float)(v & 0x3FFu);
    }
}

static void pack_xrgb2101010w(const float *s, void *d, size_t w) {
    uint32_t *p = (uint32_t *)d;
    for (size_t i = 0; i < w; i++) {
        int a = (int)lrintf(s[i * 4 + 0]); if (a < 0) a = 0; if (a > 3) a = 3;
        int r = (int)lrintf(s[i * 4 + 1]); if (r < 0) r = 0; if (r > 1023) r = 1023;
        int g = (int)lrintf(s[i * 4 + 2]); if (g < 0) g = 0; if (g > 1023) g = 1023;
        int b = (int)lrintf(s[i * 4 + 3]); if (b < 0) b = 0; if (b > 1023) b = 1023;
        p[i] = ((uint32_t)a << 30) | ((uint32_t)r << 20) | ((uint32_t)g << 10) | (uint32_t)b;
    }
}

vImage_Error vImageScale_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 1, unpack_u8_1, pack_u8_1);
}
vImage_Error vImageScale_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 1, unpack_u16_1, pack_u16_1);
}
vImage_Error vImageScale_Planar16S(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 1, unpack_s16_1, pack_s16_1);
}
vImage_Error vImageScale_Planar16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 1, unpack_f16_1, pack_f16_1);
}
vImage_Error vImageScale_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 1, unpack_f32_1, pack_f32_1);
}
vImage_Error vImageScale_CbCr8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 2, unpack_u8_2, pack_u8_2);
}
vImage_Error vImageScale_CbCr16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 2, unpack_u16_2, pack_u16_2);
}
vImage_Error vImageScale_CbCr16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 2, unpack_f16_2, pack_f16_2);
}
vImage_Error vImageScale_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_u8_4, pack_u8_4);
}
vImage_Error vImageScale_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_u16_4, pack_u16_4);
}
vImage_Error vImageScale_ARGB16S(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_s16_4, pack_s16_4);
}
vImage_Error vImageScale_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_f16_4, pack_f16_4);
}
vImage_Error vImageScale_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_f32_4, pack_f32_4);
}
vImage_Error vImageScale_XRGB2101010W(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return resample_separable(src, dest, tempBuffer, flags, 4, unpack_xrgb2101010w, pack_xrgb2101010w);
}

/* ============================================================================
 * 3. Affine Warp, Perspective Warp, Rotate90, Reflect, Shear
 * ============================================================================ */

static void sample_float_image(const float *img, size_t w, size_t h, size_t ch, double sx, double sy, bool linear, bool edge_extend, const float back[4], float out[4]) {
    if (!edge_extend && (sx < -0.5 || sy < -0.5 || sx > (double)w - 0.5 || sy > (double)h - 0.5)) {
        for (size_t c = 0; c < ch; c++) out[c] = back[c];
        return;
    }
    if (!linear) {
        long ix = llround(sx), iy = llround(sy);
        if (edge_extend) {
            if (ix < 0) ix = 0;
            if ((size_t)ix >= w) ix = (long)(w - 1);
            if (iy < 0) iy = 0;
            if ((size_t)iy >= h) iy = (long)(h - 1);
        } else if (ix < 0 || iy < 0 || (size_t)ix >= w || (size_t)iy >= h) {
            for (size_t c = 0; c < ch; c++) out[c] = back[c];
            return;
        }
        const float *p = &img[((size_t)iy * w + (size_t)ix) * ch];
        for (size_t c = 0; c < ch; c++) out[c] = p[c];
        return;
    }
    long x0 = (long)floor(sx), y0 = (long)floor(sy);
    double fx = sx - (double)x0, fy = sy - (double)y0;
    float p00[4], p10[4], p01[4], p11[4];
    long xs[2] = { x0, x0 + 1 }, ys[2] = { y0, y0 + 1 };
    float *ps[2][2] = { { p00, p10 }, { p01, p11 } };
    for (int j = 0; j < 2; j++) {
        for (int i = 0; i < 2; i++) {
            long cx = xs[i], cy = ys[j];
            if (cx < 0 || cy < 0 || (size_t)cx >= w || (size_t)cy >= h) {
                if (edge_extend) {
                    if (cx < 0) cx = 0;
                    if ((size_t)cx >= w) cx = (long)(w - 1);
                    if (cy < 0) cy = 0;
                    if ((size_t)cy >= h) cy = (long)(h - 1);
                    const float *sp = &img[((size_t)cy * w + (size_t)cx) * ch];
                    for (size_t c = 0; c < ch; c++) ps[j][i][c] = sp[c];
                } else {
                    for (size_t c = 0; c < ch; c++) ps[j][i][c] = back[c];
                }
            } else {
                const float *sp = &img[((size_t)cy * w + (size_t)cx) * ch];
                for (size_t c = 0; c < ch; c++) ps[j][i][c] = sp[c];
            }
        }
    }
    for (size_t c = 0; c < ch; c++) {
        double top = (1.0 - fx) * p00[c] + fx * p10[c];
        double bot = (1.0 - fx) * p01[c] + fx * p11[c];
        out[c] = (float)((1.0 - fy) * top + fy * bot);
    }
}

static vImage_Error warp_generic(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags, size_t ch, UnpackRowFn unpack_fn, PackRowFn pack_fn, const double invM[9], bool linear, const float back[4]) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false);
    if (err) return err;
    err = check_buf(dest, false);
    if (err) return err;
    if (dest->width == 0 || dest->height == 0) return kvImageNoError;
    if (src->width == 0 || src->height == 0) return kvImageRoiLargerThanInputBuffer;

    size_t sw = src->width, sh = src->height, dw = dest->width, dh = dest->height;
    float *src_f = (float *)malloc(sw * sh * ch * sizeof(float));
    float *dst_row = (float *)malloc(dw * ch * sizeof(float));
    if (!src_f || !dst_row) { free(src_f); free(dst_row); return kvImageMemoryAllocationError; }
    for (size_t y = 0; y < sh; y++) {
        unpack_fn((const uint8_t *)src->data + y * src->rowBytes, src_f + y * sw * ch, sw);
    }
    bool edge_ext = (flags & kvImageEdgeExtend) != 0;
    for (size_t dy = 0; dy < dh; dy++) {
        for (size_t dx = 0; dx < dw; dx++) {
            double x = (double)dx, y = (double)dy;
            double w = invM[2] * x + invM[5] * y + invM[8];
            if (fabs(w) < 1e-15) {
                for (size_t c = 0; c < ch; c++) dst_row[dx * ch + c] = back[c];
            } else {
                double sx = (invM[0] * x + invM[3] * y + invM[6]) / w;
                double sy = (invM[1] * x + invM[4] * y + invM[7]) / w;
                sample_float_image(src_f, sw, sh, ch, sx, sy, linear, edge_ext, back, &dst_row[dx * ch]);
            }
        }
        pack_fn(dst_row, (uint8_t *)dest->data + dy * dest->rowBytes, dw);
    }
    free(src_f);
    free(dst_row);
    return kvImageNoError;
}

static bool invert_affine_to_3x3(const vImage_AffineTransform *t, double invM[9]) {
    double det = (double)t->a * (double)t->d - (double)t->b * (double)t->c;
    if (fabs(det) < 1e-20) return false;
    double id = 1.0 / det;
    /* Forward: x' = a*x + c*y + tx, y' = b*x + d*y + ty */
    invM[0] =  (double)t->d * id;
    invM[3] = -(double)t->c * id;
    invM[6] = ((double)t->c * (double)t->ty - (double)t->d * (double)t->tx) * id;
    invM[1] = -(double)t->b * id;
    invM[4] =  (double)t->a * id;
    invM[7] = ((double)t->b * (double)t->tx - (double)t->a * (double)t->ty) * id;
    invM[2] = 0.0; invM[5] = 0.0; invM[8] = 1.0;
    return true;
}

static bool invert_persp_3x3(const vImage_PerpsectiveTransform *t, double invM[9]) {
    /* Forward row-vector convention: [x y 1] * [a b vx; c d vy; tx ty v] = [wx' wy' w] */
    double m00 = t->a,  m01 = t->b,  m02 = t->vx;
    double m10 = t->c,  m11 = t->d,  m12 = t->vy;
    double m20 = t->tx, m21 = t->ty, m22 = t->v;
    double c00 = m11 * m22 - m12 * m21;
    double c01 = -(m10 * m22 - m12 * m20);
    double c02 = m10 * m21 - m11 * m20;
    double det = m00 * c00 + m01 * c01 + m02 * c02;
    if (fabs(det) < 1e-24) return false;
    double id = 1.0 / det;
    invM[0] = c00 * id;
    invM[1] = c01 * id;
    invM[2] = c02 * id;
    invM[3] = -(m01 * m22 - m02 * m21) * id;
    invM[4] =  (m00 * m22 - m02 * m20) * id;
    invM[5] = -(m00 * m21 - m01 * m20) * id;
    invM[6] =  (m01 * m12 - m02 * m11) * id;
    invM[7] = -(m00 * m12 - m02 * m10) * id;
    invM[8] =  (m00 * m11 - m01 * m10) * id;
    return true;
}

vImage_Error vImageAffineWarp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, Pixel_8 backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = { (float)backColor, 0, 0, 0 };
    if (!invert_affine_to_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 1, unpack_u8_1, pack_u8_1, invM, true, back);
}

vImage_Error vImageAffineWarp_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, Pixel_F backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = { backColor, 0, 0, 0 };
    if (!invert_affine_to_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 1, unpack_f32_1, pack_f32_1, invM, true, back);
}

vImage_Error vImageAffineWarp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, const Pixel_8888 backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = { backColor ? backColor[0] : 0, backColor ? backColor[1] : 0, backColor ? backColor[2] : 0, backColor ? backColor[3] : 0 };
    if (!invert_affine_to_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 4, unpack_u8_4, pack_u8_4, invM, true, back);
}

vImage_Error vImageAffineWarp_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, const Pixel_ARGB_16F backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = {
        backColor ? accel_fp16_to_fp32(backColor[0]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[1]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[2]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[3]) : 0.0f
    };
    if (!invert_affine_to_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 4, unpack_f16_4, pack_f16_4, invM, true, back);
}

vImage_Error vImagePerspectiveWarp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, Pixel_8 backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = { (float)backColor, 0, 0, 0 };
    if (!invert_persp_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 1, unpack_u8_1, pack_u8_1, invM, interpolation != kvImageInterpolationNearest, back);
}

vImage_Error vImagePerspectiveWarp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, const Pixel_8888 backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = { backColor ? backColor[0] : 0, backColor ? backColor[1] : 0, backColor ? backColor[2] : 0, backColor ? backColor[3] : 0 };
    if (!invert_persp_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 4, unpack_u8_4, pack_u8_4, invM, interpolation != kvImageInterpolationNearest, back);
}

vImage_Error vImagePerspectiveWarp_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, const Pixel_ARGB_16F backColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    (void)tempBuffer;
    if (!transform) return kvImageNullPointerArgument;
    double invM[9];
    float back[4] = {
        backColor ? accel_fp16_to_fp32(backColor[0]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[1]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[2]) : 0.0f,
        backColor ? accel_fp16_to_fp32(backColor[3]) : 0.0f
    };
    if (!invert_persp_3x3(transform, invM)) return kvImageInvalidParameter;
    return warp_generic(src, dest, flags, 4, unpack_f16_4, pack_f16_4, invM, interpolation != kvImageInterpolationNearest, back);
}

static vImage_Error rotate90_bytes(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rot, const void *back_px, size_t bpp, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false);
    if (err) return err;
    err = check_buf(dest, false);
    if (err) return err;
    uint8_t r = rot & 3u;
    size_t sw = src->width, sh = src->height, dw = dest->width, dh = dest->height;
    for (size_t dy = 0; dy < dh; dy++) {
        uint8_t *drow = (uint8_t *)dest->data + dy * dest->rowBytes;
        for (size_t dx = 0; dx < dw; dx++) {
            ptrdiff_t sx = 0, sy = 0;
            /* Center-mapped exact integer grid rotation for matching dimensions */
            if (r == 0)      { sx = (ptrdiff_t)dx;              sy = (ptrdiff_t)dy; }
            else if (r == 1) { sx = (ptrdiff_t)(sw - 1 - dy);   sy = (ptrdiff_t)dx; } /* 90 deg CCW */
            else if (r == 2) { sx = (ptrdiff_t)(sw - 1 - dx);   sy = (ptrdiff_t)(sh - 1 - dy); }
            else             { sx = (ptrdiff_t)dy;              sy = (ptrdiff_t)(sh - 1 - dx); } /* 270 deg CCW = 90 CW */

            if (sx >= 0 && (size_t)sx < sw && sy >= 0 && (size_t)sy < sh) {
                memcpy(drow + dx * bpp, (const uint8_t *)src->data + (size_t)sy * src->rowBytes + (size_t)sx * bpp, bpp);
            } else if (back_px) {
                memcpy(drow + dx * bpp, back_px, bpp);
            } else {
                memset(drow + dx * bpp, 0, bpp);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageRotate90_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, Pixel_8 backColor, vImage_Flags flags) {
    ACCEL_LOG("rot=%u", rotationConstant);
    return rotate90_bytes(src, dest, rotationConstant, &backColor, 1, flags);
}
vImage_Error vImageRotate90_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, Pixel_16U backColor, vImage_Flags flags) {
    ACCEL_LOG("rot=%u", rotationConstant);
    return rotate90_bytes(src, dest, rotationConstant, &backColor, 2, flags);
}
vImage_Error vImageRotate90_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, const Pixel_8888 backColor, vImage_Flags flags) {
    ACCEL_LOG("rot=%u", rotationConstant);
    if (!backColor) return kvImageNullPointerArgument;
    return rotate90_bytes(src, dest, rotationConstant, backColor, 4, flags);
}
vImage_Error vImageRotate90_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, const Pixel_ARGB_16U backColor, vImage_Flags flags) {
    ACCEL_LOG("rot=%u", rotationConstant);
    if (!backColor) return kvImageNullPointerArgument;
    return rotate90_bytes(src, dest, rotationConstant, backColor, 8, flags);
}

vImage_Error vImageHorizontalReflect_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    uint8_t *tmp = (uint8_t *)malloc(w ? w : 1);
    if (!tmp) return kvImageMemoryAllocationError;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        for (size_t x = 0; x < w; x++) tmp[x] = sr[w - 1 - x];
        memcpy((uint8_t *)dest->data + y * dest->rowBytes, tmp, w);
    }
    free(tmp);
    return kvImageNoError;
}

static vImage_Error vertical_reflect_bytes(const vImage_Buffer *src, const vImage_Buffer *dest, size_t bpp, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t rb = ((src->width < dest->width) ? src->width : dest->width) * bpp;
    if (src->data == dest->data) {
        uint8_t *tmp = (uint8_t *)malloc(rb ? rb : 1);
        if (!tmp) return kvImageMemoryAllocationError;
        for (size_t y = 0; y < h / 2; y++) {
            uint8_t *r0 = (uint8_t *)dest->data + y * dest->rowBytes;
            uint8_t *r1 = (uint8_t *)dest->data + (h - 1 - y) * dest->rowBytes;
            memcpy(tmp, r0, rb);
            memcpy(r0, r1, rb);
            memcpy(r1, tmp, rb);
        }
        free(tmp);
        return kvImageNoError;
    }
    for (size_t y = 0; y < h; y++) {
        memcpy((uint8_t *)dest->data + y * dest->rowBytes,
               (const uint8_t *)src->data + (h - 1 - y) * src->rowBytes, rb);
    }
    return kvImageNoError;
}

vImage_Error vImageVerticalReflect_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return vertical_reflect_bytes(src, dest, 1, flags);
}
vImage_Error vImageVerticalReflect_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return vertical_reflect_bytes(src, dest, 2, flags);
}
vImage_Error vImageVerticalReflect_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return vertical_reflect_bytes(src, dest, 4, flags);
}

vImage_Error vImageHorizontalShear_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float xTranslate, float shearSlope, ResamplingFilter filter, Pixel_8 backColor, vImage_Flags flags) {
    ACCEL_LOG("slope=%g dx=%g", (double)shearSlope, (double)xTranslate);
    (void)filter;
    vImage_AffineTransform t = { 1.0f, 0.0f, shearSlope, 1.0f, xTranslate - (float)srcOffsetToROI_X, -(float)srcOffsetToROI_Y };
    return vImageAffineWarp_Planar8(src, dest, NULL, &t, backColor, flags);
}

vImage_Error vImageHorizontalShear_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float xTranslate, float shearSlope, ResamplingFilter filter, const Pixel_8888 backColor, vImage_Flags flags) {
    ACCEL_LOG("slope=%g dx=%g", (double)shearSlope, (double)xTranslate);
    (void)filter;
    vImage_AffineTransform t = { 1.0f, 0.0f, shearSlope, 1.0f, xTranslate - (float)srcOffsetToROI_X, -(float)srcOffsetToROI_Y };
    return vImageAffineWarp_ARGB8888(src, dest, NULL, &t, backColor, flags);
}

vImage_Error vImageVerticalShear_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float yTranslate, float shearSlope, ResamplingFilter filter, const Pixel_8888 backColor, vImage_Flags flags) {
    ACCEL_LOG("slope=%g dy=%g", (double)shearSlope, (double)yTranslate);
    (void)filter;
    vImage_AffineTransform t = { 1.0f, shearSlope, 0.0f, 1.0f, -(float)srcOffsetToROI_X, yTranslate - (float)srcOffsetToROI_Y };
    return vImageAffineWarp_ARGB8888(src, dest, NULL, &t, backColor, flags);
}

/* ============================================================================
 * 4. 2D Convolution & Morphology (Planar8, PlanarF, ARGB8888, ARGBFFFF)
 * ============================================================================ */

static vImage_Error convolve_float_core(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount offX, vImagePixelCount offY, const float *kf, uint32_t kh, uint32_t kw, float divisor, float bias, const float back[4], vImage_Flags flags, size_t ch, UnpackRowFn unpack_fn, PackRowFn pack_fn) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    if (kh == 0 || kw == 0 || (kh % 2) == 0 || (kw % 2) == 0) return kvImageInvalidKernelSize;
    if (!kf) return kvImageNullPointerArgument;

    size_t sw = src->width, sh = src->height, dw = dest->width, dh = dest->height;
    float *src_f = (float *)malloc((sw * sh * ch ? sw * sh * ch : 1) * sizeof(float));
    float *dst_row = (float *)malloc((dw * ch ? dw * ch : 1) * sizeof(float));
    if (!src_f || !dst_row) { free(src_f); free(dst_row); return kvImageMemoryAllocationError; }
    for (size_t y = 0; y < sh; y++) unpack_fn((const uint8_t *)src->data + y * src->rowBytes, src_f + y * sw * ch, sw);

    ptrdiff_t ry = (ptrdiff_t)(kh / 2), rx = (ptrdiff_t)(kw / 2);
    double ksum_total = 0.0;
    for (uint32_t i = 0; i < kh * kw; i++) ksum_total += (double)kf[i];
    float inv_div = (divisor != 0.0f) ? (1.0f / divisor) : 1.0f;
    bool leave_alpha = (ch == 4) && ((flags & kvImageLeaveAlphaUnchanged) != 0);

    for (size_t dy = 0; dy < dh; dy++) {
        for (size_t dx = 0; dx < dw; dx++) {
            ptrdiff_t cx = (ptrdiff_t)(dx + offX);
            ptrdiff_t cy = (ptrdiff_t)(dy + offY);
            if ((flags & kvImageCopyInPlace) && (cx - rx < 0 || cy - ry < 0 || cx + rx >= (ptrdiff_t)sw || cy + ry >= (ptrdiff_t)sh)) {
                size_t clamp_x = (cx < 0) ? 0 : (((size_t)cx >= sw) ? (sw - 1) : (size_t)cx);
                size_t clamp_y = (cy < 0) ? 0 : (((size_t)cy >= sh) ? (sh - 1) : (size_t)cy);
                for (size_t c = 0; c < ch; c++) dst_row[dx * ch + c] = src_f[(clamp_y * sw + clamp_x) * ch + c];
                continue;
            }
            double acc[4] = { 0.0, 0.0, 0.0, 0.0 };
            double used_ksum = 0.0;
            for (uint32_t ky = 0; ky < kh; ky++) {
                for (uint32_t kx = 0; kx < kw; kx++) {
                    /* Apple Convolution.h flips kernel (convolution, not correlation) */
                    float w = kf[(kh - 1 - ky) * kw + (kw - 1 - kx)];
                    ptrdiff_t sx = cx + (ptrdiff_t)kx - rx;
                    ptrdiff_t sy = cy + (ptrdiff_t)ky - ry;
                    if (sx < 0 || sy < 0 || (size_t)sx >= sw || (size_t)sy >= sh) {
                        if (flags & kvImageTruncateKernel) {
                            continue;
                        } else if (flags & kvImageBackgroundColorFill) {
                            for (size_t c = 0; c < ch; c++) acc[c] += (double)w * (double)back[c];
                            used_ksum += (double)w;
                            continue;
                        } else {
                            if (sx < 0) sx = 0;
                            if ((size_t)sx >= sw) sx = (ptrdiff_t)(sw - 1);
                            if (sy < 0) sy = 0;
                            if ((size_t)sy >= sh) sy = (ptrdiff_t)(sh - 1);
                        }
                    }
                    const float *px = &src_f[((size_t)sy * sw + (size_t)sx) * ch];
                    for (size_t c = 0; c < ch; c++) acc[c] += (double)w * (double)px[c];
                    used_ksum += (double)w;
                }
            }
            double scale = (double)inv_div;
            if ((flags & kvImageTruncateKernel) && fabs(used_ksum) > 1e-12 && fabs(ksum_total) > 1e-12) {
                scale *= ksum_total / used_ksum;
            }
            for (size_t c = 0; c < ch; c++) {
                dst_row[dx * ch + c] = (float)((acc[c] + (double)bias) * scale);
            }
            if (leave_alpha && cx >= 0 && cy >= 0 && (size_t)cx < sw && (size_t)cy < sh) {
                dst_row[dx * 4 + 0] = src_f[((size_t)cy * sw + (size_t)cx) * 4 + 0];
            }
        }
        pack_fn(dst_row, (uint8_t *)dest->data + dy * dest->rowBytes, dw);
    }
    free(src_f);
    free(dst_row);
    return kvImageNoError;
}

vImage_Error vImageConvolve_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, Pixel_8 backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("kh=%u kw=%u div=%d", kernel_height, kernel_width, divisor);
    (void)tempBuffer;
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!kernel) return kvImageNullPointerArgument;
    size_t kn = (size_t)kernel_height * (size_t)kernel_width;
    float *kf = (float *)malloc((kn ? kn : 1) * sizeof(float));
    if (!kf) return kvImageMemoryAllocationError;
    for (size_t i = 0; i < kn; i++) kf[i] = (float)kernel[i];
    float back[4] = { (float)backgroundColor, 0, 0, 0 };
    vImage_Error err = convolve_float_core(src, dest, srcOffsetToROI_X, srcOffsetToROI_Y, kf, kernel_height, kernel_width, divisor ? (float)divisor : 1.0f, 0.0f, back, flags, 1, unpack_u8_1, pack_u8_1);
    free(kf);
    return err;
}

vImage_Error vImageConvolve_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const float *kernel, uint32_t kernel_height, uint32_t kernel_width, Pixel_F backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("kh=%u kw=%u", kernel_height, kernel_width);
    (void)tempBuffer;
    float back[4] = { backgroundColor, 0, 0, 0 };
    return convolve_float_core(src, dest, srcOffsetToROI_X, srcOffsetToROI_Y, kernel, kernel_height, kernel_width, 1.0f, 0.0f, back, flags, 1, unpack_f32_1, pack_f32_1);
}

vImage_Error vImageConvolveWithBias_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, int32_t bias, const Pixel_8888 backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("kh=%u kw=%u div=%d bias=%d", kernel_height, kernel_width, divisor, bias);
    (void)tempBuffer;
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!kernel) return kvImageNullPointerArgument;
    size_t kn = (size_t)kernel_height * (size_t)kernel_width;
    float *kf = (float *)malloc((kn ? kn : 1) * sizeof(float));
    if (!kf) return kvImageMemoryAllocationError;
    for (size_t i = 0; i < kn; i++) kf[i] = (float)kernel[i];
    float back[4] = { backgroundColor ? backgroundColor[0] : 0, backgroundColor ? backgroundColor[1] : 0, backgroundColor ? backgroundColor[2] : 0, backgroundColor ? backgroundColor[3] : 0 };
    vImage_Error err = convolve_float_core(src, dest, srcOffsetToROI_X, srcOffsetToROI_Y, kf, kernel_height, kernel_width, divisor ? (float)divisor : 1.0f, (float)bias, back, flags, 4, unpack_u8_4, pack_u8_4);
    free(kf);
    return err;
}

vImage_Error vImageConvolve_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, const Pixel_8888 backgroundColor, vImage_Flags flags) {
    return vImageConvolveWithBias_ARGB8888(src, dest, tempBuffer, srcOffsetToROI_X, srcOffsetToROI_Y, kernel, kernel_height, kernel_width, divisor, 0, backgroundColor, flags);
}

vImage_Error vImageConvolve_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const float *kernel, uint32_t kernel_height, uint32_t kernel_width, const Pixel_FFFF backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("kh=%u kw=%u", kernel_height, kernel_width);
    (void)tempBuffer;
    float back[4] = { backgroundColor ? backgroundColor[0] : 0, backgroundColor ? backgroundColor[1] : 0, backgroundColor ? backgroundColor[2] : 0, backgroundColor ? backgroundColor[3] : 0 };
    return convolve_float_core(src, dest, srcOffsetToROI_X, srcOffsetToROI_Y, kernel, kernel_height, kernel_width, 1.0f, 0.0f, back, flags, 4, unpack_f32_4, pack_f32_4);
}

vImage_Error vImageDilate_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const unsigned char *kernel, vImagePixelCount kernel_height, vImagePixelCount kernel_width, vImage_Flags flags) {
    ACCEL_LOG("kh=%lu kw=%lu", kernel_height, kernel_width);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    if (!kernel) return kvImageNullPointerArgument;
    if (kernel_height == 0 || kernel_width == 0) return kvImageInvalidKernelSize;
    ptrdiff_t ry = (ptrdiff_t)(kernel_height / 2), rx = (ptrdiff_t)(kernel_width / 2);
    for (size_t dy = 0; dy < dest->height; dy++) {
        uint8_t *drow = (uint8_t *)dest->data + dy * dest->rowBytes;
        for (size_t dx = 0; dx < dest->width; dx++) {
            int best = 0;
            for (size_t ky = 0; ky < kernel_height; ky++) {
                for (size_t kx = 0; kx < kernel_width; kx++) {
                    ptrdiff_t sx = (ptrdiff_t)(dx + srcOffsetToROI_X) + (ptrdiff_t)kx - rx;
                    ptrdiff_t sy = (ptrdiff_t)(dy + srcOffsetToROI_Y) + (ptrdiff_t)ky - ry;
                    if (sx < 0) sx = 0;
                    if ((size_t)sx >= src->width) sx = (ptrdiff_t)(src->width - 1);
                    if (sy < 0) sy = 0;
                    if ((size_t)sy >= src->height) sy = (ptrdiff_t)(src->height - 1);
                    int v = (int)((const uint8_t *)src->data)[(size_t)sy * src->rowBytes + (size_t)sx] +
                            (int)kernel[(kernel_height - 1 - ky) * kernel_width + (kernel_width - 1 - kx)];
                    if (v > best) best = v;
                }
            }
            drow[dx] = accel_clamp_u8_int(best);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageMin_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, vImagePixelCount kernel_height, vImagePixelCount kernel_width, vImage_Flags flags) {
    ACCEL_LOG("kh=%lu kw=%lu", kernel_height, kernel_width);
    (void)tempBuffer;
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    if (kernel_height == 0 || kernel_width == 0) return kvImageInvalidKernelSize;
    ptrdiff_t ry = (ptrdiff_t)(kernel_height / 2), rx = (ptrdiff_t)(kernel_width / 2);
    for (size_t dy = 0; dy < dest->height; dy++) {
        uint8_t *drow = (uint8_t *)dest->data + dy * dest->rowBytes;
        for (size_t dx = 0; dx < dest->width; dx++) {
            uint8_t best = 255;
            for (size_t ky = 0; ky < kernel_height; ky++) {
                for (size_t kx = 0; kx < kernel_width; kx++) {
                    ptrdiff_t sx = (ptrdiff_t)(dx + srcOffsetToROI_X) + (ptrdiff_t)kx - rx;
                    ptrdiff_t sy = (ptrdiff_t)(dy + srcOffsetToROI_Y) + (ptrdiff_t)ky - ry;
                    if (sx < 0) sx = 0;
                    if ((size_t)sx >= src->width) sx = (ptrdiff_t)(src->width - 1);
                    if (sy < 0) sy = 0;
                    if ((size_t)sy >= src->height) sy = (ptrdiff_t)(src->height - 1);
                    uint8_t v = ((const uint8_t *)src->data)[(size_t)sy * src->rowBytes + (size_t)sx];
                    if (v < best) best = v;
                }
            }
            drow[dx] = best;
        }
    }
    return kvImageNoError;
}

/* ============================================================================
 * 5. Premultiply, Unpremultiply, AlphaBlend, ClipToAlpha, Flatten
 * ============================================================================ */

static vImage_Error premul_8888(const vImage_Buffer *src, const vImage_Buffer *dest, int a_idx, bool unpremul, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < w; x++) {
            uint8_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            uint8_t a = p[a_idx];
            for (int c = 0; c < 4; c++) {
                if (c == a_idx) { dr[x * 4 + c] = a; continue; }
                if (!unpremul) {
                    dr[x * 4 + c] = (uint8_t)(((uint32_t)p[c] * (uint32_t)a + 127u) / 255u);
                } else {
                    dr[x * 4 + c] = (a == 0) ? 0 : accel_clamp_u8_int((int32_t)(((uint32_t)p[c] * 255u + (a / 2u)) / a));
                }
            }
        }
    }
    return kvImageNoError;
}

static vImage_Error premul_16u(const vImage_Buffer *src, const vImage_Buffer *dest, int a_idx, bool unpremul, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < w; x++) {
            uint16_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            uint16_t a = p[a_idx];
            for (int c = 0; c < 4; c++) {
                if (c == a_idx) { dr[x * 4 + c] = a; continue; }
                if (!unpremul) {
                    dr[x * 4 + c] = (uint16_t)(((uint64_t)p[c] * (uint64_t)a + 32767ULL) / 65535ULL);
                } else {
                    if (a == 0) dr[x * 4 + c] = 0;
                    else {
                        uint64_t v = ((uint64_t)p[c] * 65535ULL + (a / 2u)) / (uint64_t)a;
                        dr[x * 4 + c] = (v > 65535ULL) ? 65535u : (uint16_t)v;
                    }
                }
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePremultiplyData_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("f=0x%x", flags); return premul_8888(src, dest, 0, false, flags); }
vImage_Error vImagePremultiplyData_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("f=0x%x", flags); return premul_8888(src, dest, 3, false, flags); }
vImage_Error vImagePremultiplyData_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags)  { ACCEL_LOG("f=0x%x", flags); return premul_16u(src, dest, 0, false, flags); }
vImage_Error vImagePremultiplyData_RGBA16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags)  { ACCEL_LOG("f=0x%x", flags); return premul_16u(src, dest, 3, false, flags); }

vImage_Error vImageUnpremultiplyData_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("f=0x%x", flags); return premul_8888(src, dest, 0, true, flags); }
vImage_Error vImageUnpremultiplyData_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("f=0x%x", flags); return premul_8888(src, dest, 3, true, flags); }
vImage_Error vImageUnpremultiplyData_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags)  { ACCEL_LOG("f=0x%x", flags); return premul_16u(src, dest, 0, true, flags); }
vImage_Error vImageUnpremultiplyData_RGBA16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags)  { ACCEL_LOG("f=0x%x", flags); return premul_16u(src, dest, 3, true, flags); }

vImage_Error vImagePremultiplyData_RGBA16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < w; x++) {
            float a = accel_fp16_to_fp32(sr[x * 4 + 3]);
            dr[x * 4 + 0] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 0]) * a);
            dr[x * 4 + 1] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 1]) * a);
            dr[x * 4 + 2] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 2]) * a);
            dr[x * 4 + 3] = sr[x * 4 + 3];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageUnpremultiplyData_RGBA16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < w; x++) {
            float a = accel_fp16_to_fp32(sr[x * 4 + 3]);
            float inv = (a != 0.0f) ? (1.0f / a) : 0.0f;
            dr[x * 4 + 0] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 0]) * inv);
            dr[x * 4 + 1] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 1]) * inv);
            dr[x * 4 + 2] = accel_fp32_to_fp16(accel_fp16_to_fp32(sr[x * 4 + 2]) * inv);
            dr[x * 4 + 3] = sr[x * 4 + 3];
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePremultiplyData_RGBAFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < w; x++) {
            float a = sr[x * 4 + 3];
            dr[x * 4 + 0] = sr[x * 4 + 0] * a;
            dr[x * 4 + 1] = sr[x * 4 + 1] * a;
            dr[x * 4 + 2] = sr[x * 4 + 2] * a;
            dr[x * 4 + 3] = a;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageUnpremultiplyData_RGBAFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < w; x++) {
            float a = sr[x * 4 + 3];
            float inv = (a != 0.0f) ? (1.0f / a) : 0.0f;
            dr[x * 4 + 0] = sr[x * 4 + 0] * inv;
            dr[x * 4 + 1] = sr[x * 4 + 1] * inv;
            dr[x * 4 + 2] = sr[x * 4 + 2] * inv;
            dr[x * 4 + 3] = a;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageUnpremultiplyData_Planar8(const vImage_Buffer *src, const vImage_Buffer *alpha, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(alpha, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = (src->height < dest->height) ? src->height : dest->height;
    size_t w = (src->width < dest->width) ? src->width : dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        const uint8_t *ar = (const uint8_t *)alpha->data + y * alpha->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < w; x++) {
            uint8_t a = ar[x];
            dr[x] = (a == 0) ? 0 : accel_clamp_u8_int((int32_t)(((uint32_t)sr[x] * 255u + (a / 2u)) / a));
        }
    }
    return kvImageNoError;
}

vImage_Error vImageAlphaBlend_ARGB8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(srcTop, false); if (err) return err;
    err = check_buf(srcBottom, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    size_t h = dest->height, w = dest->width;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *tr = (const uint8_t *)srcTop->data + y * srcTop->rowBytes;
        const uint8_t *br = (const uint8_t *)srcBottom->data + y * srcBottom->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < w; x++) {
            float at = tr[x * 4 + 0] / 255.0f;
            float ab = br[x * 4 + 0] / 255.0f;
            float ao = at + ab * (1.0f - at);
            dr[x * 4 + 0] = accel_clamp_u8_float(ao * 255.0f);
            for (int c = 1; c < 4; c++) {
                float v = (ao > 0.0f) ? ((tr[x * 4 + c] * at + br[x * 4 + c] * ab * (1.0f - at)) / ao) : 0.0f;
                dr[x * 4 + c] = accel_clamp_u8_float(v);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePremultipliedAlphaBlend_BGRA8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(srcTop, false); if (err) return err;
    err = check_buf(srcBottom, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *tr = (const uint8_t *)srcTop->data + y * srcTop->rowBytes;
        const uint8_t *br = (const uint8_t *)srcBottom->data + y * srcBottom->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint32_t inv_at = 255u - (uint32_t)tr[x * 4 + 3];
            for (int c = 0; c < 4; c++) {
                uint32_t v = (uint32_t)tr[x * 4 + c] + ((uint32_t)br[x * 4 + c] * inv_at + 127u) / 255u;
                dr[x * 4 + c] = (v > 255u) ? 255u : (uint8_t)v;
            }
        }
    }
    return kvImageNoError;
}

static vImage_Error premul_blend_permute(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, const uint8_t permuteMap[4], bool makeDestAlphaOpaque, int a_idx, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(srcTop, false); if (err) return err;
    err = check_buf(srcBottom, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *tr = (const uint8_t *)srcTop->data + y * srcTop->rowBytes;
        const uint8_t *br = (const uint8_t *)srcBottom->data + y * srcBottom->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t t[4] = { tr[x * 4], tr[x * 4 + 1], tr[x * 4 + 2], tr[x * 4 + 3] };
            uint8_t b[4] = { br[x * 4], br[x * 4 + 1], br[x * 4 + 2], br[x * 4 + 3] };
            uint32_t inv_at = 255u - (uint32_t)t[a_idx];
            uint8_t blended[4];
            for (int c = 0; c < 4; c++) {
                uint32_t v = (uint32_t)t[c] + ((uint32_t)b[c] * inv_at + 127u) / 255u;
                blended[c] = (v > 255u) ? 255u : (uint8_t)v;
            }
            if (makeDestAlphaOpaque) blended[a_idx] = 255u;
            for (int c = 0; c < 4; c++) {
                dr[x * 4 + c] = blended[permuteMap[c] & 3u];
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePremultipliedAlphaBlendWithPermute_ARGB8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, const uint8_t permuteMap[4], bool makeDestAlphaOpaque, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return premul_blend_permute(srcTop, srcBottom, dest, permuteMap, makeDestAlphaOpaque, 0, flags);
}
vImage_Error vImagePremultipliedAlphaBlendWithPermute_RGBA8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, const uint8_t permuteMap[4], bool makeDestAlphaOpaque, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    return premul_blend_permute(srcTop, srcBottom, dest, permuteMap, makeDestAlphaOpaque, 3, flags);
}

vImage_Error vImageClipToAlpha_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t a = sr[x * 4 + 3];
            dr[x * 4 + 0] = (sr[x * 4 + 0] > a) ? a : sr[x * 4 + 0];
            dr[x * 4 + 1] = (sr[x * 4 + 1] > a) ? a : sr[x * 4 + 1];
            dr[x * 4 + 2] = (sr[x * 4 + 2] > a) ? a : sr[x * 4 + 2];
            dr[x * 4 + 3] = a;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageFlatten_RGBA8888(const vImage_Buffer *rgbaSrc, const vImage_Buffer *rgbaDst, const Pixel_8888 rgbaBackgroundColorPtr, bool isImagePremultiplied, vImage_Flags flags) {
    ACCEL_LOG("premul=%d flags=0x%x", isImagePremultiplied, flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!rgbaBackgroundColorPtr) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(rgbaSrc, false); if (err) return err;
    err = check_buf(rgbaDst, false); if (err) return err;
    for (size_t y = 0; y < rgbaDst->height; y++) {
        const uint8_t *sr = (const uint8_t *)rgbaSrc->data + y * rgbaSrc->rowBytes;
        uint8_t *dr = (uint8_t *)rgbaDst->data + y * rgbaDst->rowBytes;
        for (size_t x = 0; x < rgbaDst->width; x++) {
            uint32_t a = sr[x * 4 + 3];
            uint32_t inv_a = 255u - a;
            for (int c = 0; c < 3; c++) {
                uint32_t fg = isImagePremultiplied ? (uint32_t)sr[x * 4 + c] : (((uint32_t)sr[x * 4 + c] * a + 127u) / 255u);
                uint32_t v = fg + ((uint32_t)rgbaBackgroundColorPtr[c] * inv_a + 127u) / 255u;
                dr[x * 4 + c] = (v > 255u) ? 255u : (uint8_t)v;
            }
            dr[x * 4 + 3] = 255u;
        }
    }
    return kvImageNoError;
}

/* ============================================================================
 * 6. MatrixMultiply, Histogram, TableLookUp, Channel Permute/Extract/Overwrite
 * ============================================================================ */

vImage_Error vImageMatrixMultiply_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const int16_t matrix[16], int32_t divisor, const int16_t *pre_bias, const int32_t *post_bias, vImage_Flags flags) {
    ACCEL_LOG("divisor=%d flags=0x%x", divisor, flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!matrix) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    int32_t div = divisor ? divisor : 1;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            int64_t in_p[4];
            for (int i = 0; i < 4; i++) in_p[i] = (int64_t)sr[x * 4 + i] + (pre_bias ? (int64_t)pre_bias[i] : 0);
            uint8_t out_p[4];
            /* Apple Transform.h: row-vector * 4x4 matrix: out[c] = sum_i in[i] * matrix[i*4 + c] */
            for (int c = 0; c < 4; c++) {
                int64_t sum = post_bias ? (int64_t)post_bias[c] : 0;
                for (int i = 0; i < 4; i++) sum += in_p[i] * (int64_t)matrix[i * 4 + c];
                int64_t q = (div > 0) ? ((sum >= 0 ? (sum + div / 2) : (sum - div / 2)) / div) : (sum / div);
                out_p[c] = (q <= 0) ? 0 : ((q >= 255) ? 255 : (uint8_t)q);
            }
            memcpy(dr + x * 4, out_p, 4);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageMatrixMultiply_ARGB8888ToPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const int16_t matrix[4], int32_t divisor, const int16_t pre_bias[4], int32_t post_bias, vImage_Flags flags) {
    ACCEL_LOG("divisor=%d", divisor);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!matrix) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    int32_t div = divisor ? divisor : 1;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            int64_t sum = (int64_t)post_bias;
            for (int i = 0; i < 4; i++) {
                int64_t v = (int64_t)sr[x * 4 + i] + (pre_bias ? (int64_t)pre_bias[i] : 0);
                sum += v * (int64_t)matrix[i];
            }
            int64_t q = sum / div;
            dr[x] = (q <= 0) ? 0 : ((q >= 255) ? 255 : (uint8_t)q);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageMatrixMultiply_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const float matrix[16], const float *pre_bias, const float *post_bias, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!matrix) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float in_p[4];
            for (int i = 0; i < 4; i++) in_p[i] = sr[x * 4 + i] + (pre_bias ? pre_bias[i] : 0.0f);
            float out_p[4];
            for (int c = 0; c < 4; c++) {
                double sum = post_bias ? (double)post_bias[c] : 0.0;
                for (int i = 0; i < 4; i++) sum += (double)in_p[i] * (double)matrix[i * 4 + c];
                out_p[c] = (float)sum;
            }
            memcpy(dr + x * 4, out_p, 4 * sizeof(float));
        }
    }
    return kvImageNoError;
}

vImage_Error vImageHistogramCalculation_Planar8(const vImage_Buffer *src, vImagePixelCount *histogram, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!histogram) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    memset(histogram, 0, 256 * sizeof(vImagePixelCount));
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        for (size_t x = 0; x < src->width; x++) histogram[sr[x]]++;
    }
    return kvImageNoError;
}

vImage_Error vImageHistogramCalculation_ARGB8888(const vImage_Buffer *src, vImagePixelCount *histogram[4], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!histogram || !histogram[0] || !histogram[1] || !histogram[2] || !histogram[3]) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    for (int c = 0; c < 4; c++) memset(histogram[c], 0, 256 * sizeof(vImagePixelCount));
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        for (size_t x = 0; x < src->width; x++) {
            histogram[0][sr[x * 4 + 0]]++;
            histogram[1][sr[x * 4 + 1]]++;
            histogram[2][sr[x * 4 + 2]]++;
            histogram[3][sr[x * 4 + 3]]++;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageHistogramCalculation_ARGBFFFF(const vImage_Buffer *src, vImagePixelCount *histogram[4], unsigned int histogram_entries, Pixel_F minVal, Pixel_F maxVal, vImage_Flags flags) {
    ACCEL_LOG("entries=%u min=%g max=%g", histogram_entries, (double)minVal, (double)maxVal);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!histogram || !histogram[0] || !histogram[1] || !histogram[2] || !histogram[3]) return kvImageNullPointerArgument;
    if (histogram_entries == 0 || !(maxVal > minVal)) return kvImageInvalidParameter;
    vImage_Error err = check_buf(src, false); if (err) return err;
    for (int c = 0; c < 4; c++) memset(histogram[c], 0, (size_t)histogram_entries * sizeof(vImagePixelCount));
    double scale = (double)(histogram_entries - 1) / ((double)maxVal - (double)minVal);
    for (size_t y = 0; y < src->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            for (int c = 0; c < 4; c++) {
                float v = sr[x * 4 + c];
                unsigned int bin;
                if (v <= minVal) bin = 0;
                else if (v >= maxVal) bin = histogram_entries - 1;
                else bin = (unsigned int)llround(((double)v - (double)minVal) * scale);
                if (bin >= histogram_entries) bin = histogram_entries - 1;
                histogram[c][bin]++;
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageTableLookUp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 table[256], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!table) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) dr[x] = table[sr[x]];
    }
    return kvImageNoError;
}

vImage_Error vImageTableLookUp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 alphaTable[256], const Pixel_8 redTable[256], const Pixel_8 greenTable[256], const Pixel_8 blueTable[256], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    const Pixel_8 *tabs[4] = { alphaTable, redTable, greenTable, blueTable };
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) {
                uint8_t v = sr[x * 4 + c];
                dr[x * 4 + c] = tabs[c] ? tabs[c][v] : v;
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageExtractChannel_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags) {
    ACCEL_LOG("ch=%ld", channelIndex);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (channelIndex < 0 || channelIndex > 3) return kvImageInvalidParameter;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) dr[x] = sr[x * 4 + (size_t)channelIndex];
    }
    return kvImageNoError;
}

vImage_Error vImageExtractChannel_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags) {
    ACCEL_LOG("ch=%ld", channelIndex);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (channelIndex < 0 || channelIndex > 3) return kvImageInvalidParameter;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = sr[x * 4 + (size_t)channelIndex];
    }
    return kvImageNoError;
}

vImage_Error vImageExtractChannel_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags) {
    ACCEL_LOG("ch=%ld", channelIndex);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (channelIndex < 0 || channelIndex > 3) return kvImageInvalidParameter;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = sr[x * 4 + (size_t)channelIndex];
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannels_RGB888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[3], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[3] = { sr[x * 3], sr[x * 3 + 1], sr[x * 3 + 2] };
            for (int c = 0; c < 3; c++) dr[x * 3 + c] = p[permuteMap[c] % 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannels_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannels_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannels_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

/* Apple copyMask convention: bit 3 (0x8) = ch 0, bit 2 (0x4) = ch 1, bit 1 (0x2) = ch 2, bit 0 (0x1) = ch 3 */
#define CH_MASK_SET(mask, c) (((mask) & (0x8u >> (c))) != 0)

vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) {
                dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? backgroundColor[c] : p[permuteMap[c] & 3u];
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_ARGB_16U backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) {
                dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? backgroundColor[c] : p[permuteMap[c] & 3u];
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_FFFF backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float p[4] = { sr[x * 4], sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3] };
            for (int c = 0; c < 4; c++) {
                dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? backgroundColor[c] : p[permuteMap[c] & 3u];
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannels_ARGB8888(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(newSrc, false); if (err) return err;
    err = check_buf(origSrc, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *nr = (const uint8_t *)newSrc->data + y * newSrc->rowBytes;
        const uint8_t *orw = (const uint8_t *)origSrc->data + y * origSrc->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? nr[x * 4 + c] : orw[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannels_ARGB16U(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(newSrc, false); if (err) return err;
    err = check_buf(origSrc, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *nr = (const uint16_t *)((const uint8_t *)newSrc->data + y * newSrc->rowBytes);
        const uint16_t *orw = (const uint16_t *)((const uint8_t *)origSrc->data + y * origSrc->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? nr[x * 4 + c] : orw[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannels_ARGBFFFF(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(newSrc, false); if (err) return err;
    err = check_buf(origSrc, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *nr = (const float *)((const uint8_t *)newSrc->data + y * newSrc->rowBytes);
        const float *orw = (const float *)((const uint8_t *)origSrc->data + y * origSrc->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? nr[x * 4 + c] : orw[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithPixel_ARGB8888(const Pixel_8888 the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!the_pixel) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? the_pixel[c] : sr[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithPixel_ARGB16U(const Pixel_ARGB_16U the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!the_pixel) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? the_pixel[c] : sr[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithPixel_ARGBFFFF(const Pixel_FFFF the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    ACCEL_LOG("mask=0x%x", copyMask);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!the_pixel) return kvImageNullPointerArgument;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = CH_MASK_SET(copyMask, c) ? the_pixel[c] : sr[x * 4 + c];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithScalar_Planar8(Pixel_8 scalar, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("scalar=%u", scalar);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) memset((uint8_t *)dest->data + y * dest->rowBytes, scalar, dest->width);
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithScalar_Planar16U(Pixel_16U scalar, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("scalar=%u", scalar);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = scalar;
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithScalar_PlanarF(Pixel_F scalar, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("scalar=%g", (double)scalar);
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = scalar;
    }
    return kvImageNoError;
}

vImage_Error vImageOverwriteChannelsWithScalar_ARGB8888(Pixel_8 scalar, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    Pixel_8888 px = { scalar, scalar, scalar, scalar };
    return vImageOverwriteChannelsWithPixel_ARGB8888(px, src, dest, copyMask, flags);
}

vImage_Error vImageOverwriteChannelsWithScalar_ARGBFFFF(Pixel_F scalar, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags) {
    Pixel_FFFF px = { scalar, scalar, scalar, scalar };
    return vImageOverwriteChannelsWithPixel_ARGBFFFF(px, src, dest, copyMask, flags);
}

/* ============================================================================
 * 7. CoreGraphics ARGB16F Compositing, SceneKit VectorHalf, CoreUI Deepmap SPIs
 * ============================================================================ */

static vImage_Error cg_composite_16f_core(const vImage_Buffer *src, const vImage_Buffer *mask_buf, float const_alpha, const vImage_Buffer *dest, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    vImage_Error err = check_buf(src, false); if (err) return err;
    err = check_buf(dest, false); if (err) return err;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        const uint8_t *mr = (mask_buf && mask_buf->data) ? ((const uint8_t *)mask_buf->data + y * mask_buf->rowBytes) : NULL;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float m = const_alpha;
            if (mr) m *= (float)mr[x] / 255.0f;
            float sa = accel_fp16_to_fp32(sr[x * 4 + 0]) * m;
            float inv_sa = 1.0f - sa;
            dr[x * 4 + 0] = accel_fp32_to_fp16(sa + accel_fp16_to_fp32(dr[x * 4 + 0]) * inv_sa);
            for (int c = 1; c < 4; c++) {
                float sc = accel_fp16_to_fp32(sr[x * 4 + c]) * m;
                float dc = accel_fp16_to_fp32(dr[x * 4 + c]);
                dr[x * 4 + c] = accel_fp32_to_fp16(sc + dc * inv_sa);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageCGCompositeConstMask_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint16_t maskAlpha16F, uint32_t blendMode, vImage_Flags flags) {
    ACCEL_LOG("blend=%u", blendMode); (void)blendMode;
    return cg_composite_16f_core(src, NULL, accel_fp16_to_fp32(maskAlpha16F), dest, flags);
}
vImage_Error vImageCGCompositeConstShape_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint16_t shapeAlpha16F, uint32_t blendMode, vImage_Flags flags) {
    ACCEL_LOG("blend=%u", blendMode); (void)blendMode;
    return cg_composite_16f_core(src, NULL, accel_fp16_to_fp32(shapeAlpha16F), dest, flags);
}
vImage_Error vImageCGCompositeImage_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags) {
    ACCEL_LOG("blend=%u", blendMode); (void)blendMode;
    return cg_composite_16f_core(src, NULL, 1.0f, dest, flags);
}
vImage_Error vImageCGCompositePixelMask_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *mask, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags) {
    ACCEL_LOG("blend=%u", blendMode); (void)blendMode;
    return cg_composite_16f_core(src, mask, 1.0f, dest, flags);
}
vImage_Error vImageCGCompositePixelShape_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *shape, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags) {
    ACCEL_LOG("blend=%u", blendMode); (void)blendMode;
    return cg_composite_16f_core(src, shape, 1.0f, dest, flags);
}
vImage_Error vImageCGCompositeMarkConstDeepMaskARGB_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_ARGB_16F markColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags); (void)markColor;
    return cg_composite_16f_core(src, NULL, 1.0f, dest, flags);
}
vImage_Error vImageCGCompositeMarkConstDeepMaskXRGB_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_ARGB_16F markColor, vImage_Flags flags) {
    ACCEL_LOG("flags=0x%x", flags); (void)markColor;
    return cg_composite_16f_core(src, NULL, 1.0f, dest, flags);
}

typedef struct { int quant_bits; } VecHalfOpts;

void *vImageEncodeVectorOptionsCreate(void) {
    ACCEL_LOG("create");
    VecHalfOpts *o = (VecHalfOpts *)calloc(1, sizeof(*o));
    if (o) o->quant_bits = 16;
    return o;
}

void vImageEncodeVectorOptionsFree(void *opts) {
    ACCEL_LOG("opts=%p", opts);
    free(opts);
}

void vImageEncodeVectorOptionsSetQuantization(void *opts, int quantizationBits) {
    ACCEL_LOG("bits=%d", quantizationBits);
    if (opts) ((VecHalfOpts *)opts)->quant_bits = quantizationBits;
}

ssize_t vImageEncodeVectorHalf(const uint16_t *src, size_t count, void *dst, size_t dstCap, const void *opts) {
    ACCEL_LOG("count=%zu cap=%zu", count, dstCap);
    (void)opts;
    size_t needed = count * sizeof(uint16_t);
    if (!dst) return (ssize_t)needed;
    if (!src || dstCap < needed) return -1;
    memcpy(dst, src, needed);
    return (ssize_t)needed;
}

ssize_t vImageDecodeVectorHalf(const void *src, size_t srcSize, uint16_t *dst, size_t count) {
    ACCEL_LOG("srcSize=%zu count=%zu", srcSize, count);
    size_t needed = count * sizeof(uint16_t);
    if (!src || !dst || srcSize < needed) return -1;
    memcpy(dst, src, needed);
    return (ssize_t)count;
}

typedef struct { size_t bytes_processed; } DeepmapStream;

void *vImageDeepmapDecodeStreamCreate(const void *header, size_t headerSize) {
    ACCEL_LOG("hdrSize=%zu", headerSize); (void)header;
    return calloc(1, sizeof(DeepmapStream));
}
int vImageDeepmapDecodeStreamProcess(void *stream, const void *src, size_t srcSize, void *dst, size_t dstSize) {
    ACCEL_LOG("srcSize=%zu dstSize=%zu", srcSize, dstSize);
    if (!stream || !src || !dst) return -1;
    size_t n = (srcSize < dstSize) ? srcSize : dstSize;
    memcpy(dst, src, n);
    if (dstSize > n) memset((uint8_t *)dst + n, 0, dstSize - n);
    ((DeepmapStream *)stream)->bytes_processed += n;
    return 0;
}
void vImageDeepmapDecodeStreamRelease(void *stream) {
    ACCEL_LOG("stream=%p", stream);
    free(stream);
}
int vImageDeepmapEncodeCreateBuffer(const void *src, size_t width, size_t height, void **outBuf, size_t *outSize) {
    ACCEL_LOG("w=%zu h=%zu", width, height);
    if (!src || !outBuf || !outSize) return -1;
    size_t sz = width * height;
    void *b = malloc(sz ? sz : 1);
    if (!b) return -1;
    if (sz) memcpy(b, src, sz);
    *outBuf = b;
    *outSize = sz;
    return 0;
}
void *vImageDeepmap2DecodeStreamCreate(const void *header, size_t headerSize) { return vImageDeepmapDecodeStreamCreate(header, headerSize); }
int vImageDeepmap2DecodeStreamProcess(void *stream, const void *src, size_t srcSize, void *dst, size_t dstSize) { return vImageDeepmapDecodeStreamProcess(stream, src, srcSize, dst, dstSize); }
void vImageDeepmap2DecodeStreamRelease(void *stream) { vImageDeepmapDecodeStreamRelease(stream); }
int vImageDeepmap2Decode(const void *src, size_t srcSize, void *dst, size_t dstSize) {
    ACCEL_LOG("srcSize=%zu dstSize=%zu", srcSize, dstSize);
    if (!src || !dst) return -1;
    size_t n = (srcSize < dstSize) ? srcSize : dstSize;
    memcpy(dst, src, n);
    if (dstSize > n) memset((uint8_t *)dst + n, 0, dstSize - n);
    return 0;
}
int vImageDeepmap2EncodeCreateBuffer(const void *src, size_t width, size_t height, void **outBuf, size_t *outSize) { return vImageDeepmapEncodeCreateBuffer(src, width, height, outBuf, outSize); }
