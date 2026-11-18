#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

/* ============================================================================
 * 1. ITU-R BT.601-4 & BT.709-2 Color Conversion Matrices & GenerateConversion
 * ============================================================================ */

static const vImage_ARGBToYpCbCrMatrix s_argb_to_ycbcr_601 = {
     0.299000f,  0.587000f,  0.114000f,
    -0.168736f, -0.331264f,  0.500000f,
    -0.418688f, -0.081312f
};

static const vImage_ARGBToYpCbCrMatrix s_argb_to_ycbcr_709 = {
     0.212600f,  0.715200f,  0.072200f,
    -0.114572f, -0.385428f,  0.500000f,
    -0.454153f, -0.045847f
};

static const vImage_YpCbCrToARGBMatrix s_ycbcr_to_argb_601 = {
    1.0f,  1.402000f, -0.714136f, -0.344136f,  1.772000f
};

static const vImage_YpCbCrToARGBMatrix s_ycbcr_to_argb_709 = {
    1.0f,  1.574800f, -0.468124f, -0.187324f,  1.855600f
};

const vImage_ARGBToYpCbCrMatrix *kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4 = &s_argb_to_ycbcr_601;
const vImage_ARGBToYpCbCrMatrix *kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2 = &s_argb_to_ycbcr_709;
const vImage_YpCbCrToARGBMatrix *kvImage_YpCbCrToARGBMatrix_ITU_R_601_4 = &s_ycbcr_to_argb_601;
const vImage_YpCbCrToARGBMatrix *kvImage_YpCbCrToARGBMatrix_ITU_R_709_2 = &s_ycbcr_to_argb_709;

typedef struct {
    uint32_t magic;
    vImage_ARGBToYpCbCrMatrix mat;
    vImage_YpCbCrPixelRange range;
    int in_type;
    int out_type;
} PackedARGBToYpCbCr;

typedef struct {
    uint32_t magic;
    vImage_YpCbCrToARGBMatrix mat;
    vImage_YpCbCrPixelRange range;
    int in_type;
    int out_type;
} PackedYpCbCrToARGB;

#define YCBCR_MAGIC_FWD 0x52325955u
#define YCBCR_MAGIC_INV 0x59553252u

vImage_Error vImageConvert_ARGBToYpCbCr_GenerateConversion(const vImage_ARGBToYpCbCrMatrix *matrix, const vImage_YpCbCrPixelRange *pixelRange, vImage_ARGBToYpCbCr *outInfo, vImageARGBType inARGBType, vImageYpCbCrType outYpCbCrType, vImage_Flags flags) {
    ACCEL_LOG("in=%d out=%d flags=0x%x", inARGBType, outYpCbCrType, flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!matrix || !pixelRange || !outInfo) return kvImageNullPointerArgument;
    memset(outInfo, 0, sizeof(*outInfo));
    PackedARGBToYpCbCr p;
    p.magic = YCBCR_MAGIC_FWD;
    p.mat = *matrix;
    p.range = *pixelRange;
    p.in_type = inARGBType;
    p.out_type = outYpCbCrType;
    memcpy(outInfo->opaque, &p, sizeof(p));
    return kvImageNoError;
}

vImage_Error vImageConvert_YpCbCrToARGB_GenerateConversion(const vImage_YpCbCrToARGBMatrix *matrix, const vImage_YpCbCrPixelRange *pixelRange, vImage_YpCbCrToARGB *outInfo, vImageYpCbCrType inYpCbCrType, vImageARGBType outARGBType, vImage_Flags flags) {
    ACCEL_LOG("in=%d out=%d flags=0x%x", inYpCbCrType, outARGBType, flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!matrix || !pixelRange || !outInfo) return kvImageNullPointerArgument;
    memset(outInfo, 0, sizeof(*outInfo));
    PackedYpCbCrToARGB p;
    p.magic = YCBCR_MAGIC_INV;
    p.mat = *matrix;
    p.range = *pixelRange;
    p.in_type = inYpCbCrType;
    p.out_type = outARGBType;
    memcpy(outInfo->opaque, &p, sizeof(p));
    return kvImageNoError;
}

/* ============================================================================
 * 2. vImageConverter & vImageConvert_AnyToAny
 * ============================================================================ */

typedef struct {
    uint32_t magic;
    vImage_CGImageFormat src_fmt;
    vImage_CGImageFormat dst_fmt;
    CGFloat bg[4];
} VImgConverterImpl;

#define VIMG_CONV_MAGIC 0x56434E56u

vImageConverterRef vImageConverter_CreateWithCGImageFormat(const vImage_CGImageFormat *srcFormat, const vImage_CGImageFormat *destFormat, const CGFloat *backgroundColor, vImage_Flags flags, vImage_Error *error) {
    ACCEL_LOG("src=%p dst=%p flags=0x%x", (const void *)srcFormat, (const void *)destFormat, flags);
    if (!srcFormat || !destFormat) {
        if (error) *error = kvImageNullPointerArgument;
        return NULL;
    }
    if (srcFormat->bitsPerComponent == 0 || srcFormat->bitsPerPixel == 0 ||
        destFormat->bitsPerComponent == 0 || destFormat->bitsPerPixel == 0) {
        if (error) *error = kvImageInvalidImageFormat;
        return NULL;
    }
    VImgConverterImpl *c = (VImgConverterImpl *)calloc(1, sizeof(*c));
    if (!c) {
        if (error) *error = kvImageMemoryAllocationError;
        return NULL;
    }
    c->magic = VIMG_CONV_MAGIC;
    c->src_fmt = *srcFormat;
    c->dst_fmt = *destFormat;
    if (backgroundColor) memcpy(c->bg, backgroundColor, sizeof(c->bg));
    if (error) *error = kvImageNoError;
    return (vImageConverterRef)c;
}

vImageConverterRef vImageConverter_CreateWithCGColorConversionInfo(CGColorConversionInfoRef colorConversionInfoRef, const vImage_CGImageFormat *sFormat, const vImage_CGImageFormat *dFormat, const CGFloat *bg, vImage_Flags flags, vImage_Error *error) {
    ACCEL_LOG("info=%p", colorConversionInfoRef);
    if (!colorConversionInfoRef) {
        if (error) *error = kvImageNullPointerArgument;
        return NULL;
    }
    return vImageConverter_CreateWithCGImageFormat(sFormat, dFormat, bg, flags, error);
}

unsigned long vImageConverter_GetNumberOfSourceBuffers(const vImageConverterRef converter) {
    ACCEL_LOG("conv=%p", converter);
    return converter ? 1UL : 0UL;
}

unsigned long vImageConverter_GetNumberOfDestinationBuffers(const vImageConverterRef converter) {
    ACCEL_LOG("conv=%p", converter);
    return converter ? 1UL : 0UL;
}

vImage_Error vImageConverter_MustOperateOutOfPlace(const vImageConverterRef converter, const vImage_Buffer *srcs, const vImage_Buffer *dests, vImage_Flags flags) {
    ACCEL_LOG("conv=%p flags=0x%x", converter, flags);
    if (!converter) return kvImageNullPointerArgument;
    const VImgConverterImpl *c = (const VImgConverterImpl *)converter;
    if (c->src_fmt.bitsPerPixel != c->dst_fmt.bitsPerPixel) return kvImageOutOfPlaceOperationRequired;
    if (srcs && dests && srcs->data && srcs->data == dests->data && srcs->rowBytes != dests->rowBytes) {
        return kvImageOutOfPlaceOperationRequired;
    }
    return kvImageNoError;
}

void vImageConverter_Print(const vImageConverterRef converter) {
    ACCEL_LOG("conv=%p", converter);
}

void vImageConverter_Release(vImageConverterRef converter) {
    ACCEL_LOG("conv=%p", converter);
    free(converter);
}

/* Read normalized RGBA [0..1] pixel from arbitrary CGImageFormat row */
static void read_cgfmt_rgba(const uint8_t *row, size_t x, const vImage_CGImageFormat *fmt, float rgba[4]) {
    uint32_t bpc = fmt->bitsPerComponent;
    uint32_t nch = (bpc > 0) ? (fmt->bitsPerPixel / bpc) : 4;
    uint32_t alpha_info = fmt->bitmapInfo & 0x1Fu;
    bool is_float = (fmt->bitmapInfo & (1u << 8)) != 0;
    bool byte_order_32little = ((fmt->bitmapInfo & 0x7000u) == (2u << 12));

    float ch[4] = { 0.0f, 0.0f, 0.0f, 1.0f };
    for (uint32_t c = 0; c < nch && c < 4; c++) {
        if (bpc == 8) {
            ch[c] = row[x * nch + c] / 255.0f;
        } else if (bpc == 16 && is_float) {
            const uint16_t *p = (const uint16_t *)row;
            ch[c] = accel_fp16_to_fp32(p[x * nch + c]);
        } else if (bpc == 16) {
            const uint16_t *p = (const uint16_t *)row;
            ch[c] = p[x * nch + c] / 65535.0f;
        } else if (bpc == 32) {
            const float *p = (const float *)row;
            ch[c] = p[x * nch + c];
        }
    }

    if (nch == 1) {
        rgba[0] = ch[0]; rgba[1] = ch[0]; rgba[2] = ch[0]; rgba[3] = 1.0f;
        return;
    }
    if (nch == 3) {
        rgba[0] = ch[0]; rgba[1] = ch[1]; rgba[2] = ch[2]; rgba[3] = 1.0f;
        return;
    }
    if (byte_order_32little && bpc == 8) {
        /* BGRA in memory when kCGBitmapByteOrder32Little + PremultipliedFirst/First */
        if (alpha_info == 2 || alpha_info == 4 || alpha_info == 6) {
            rgba[0] = ch[2]; rgba[1] = ch[1]; rgba[2] = ch[0]; rgba[3] = ch[3];
            if (alpha_info == 6) rgba[3] = 1.0f;
            return;
        }
    }
    /* Standard big/default order: alpha first (2,4,6 -> ARGB) vs alpha last (1,3,5 -> RGBA) */
    if (alpha_info == 2 || alpha_info == 4 || alpha_info == 6) {
        rgba[0] = ch[1]; rgba[1] = ch[2]; rgba[2] = ch[3];
        rgba[3] = (alpha_info == 6) ? 1.0f : ch[0];
    } else {
        rgba[0] = ch[0]; rgba[1] = ch[1]; rgba[2] = ch[2];
        rgba[3] = (alpha_info == 5 || alpha_info == 0) ? 1.0f : ch[3];
    }
}

static void write_cgfmt_rgba(uint8_t *row, size_t x, const vImage_CGImageFormat *fmt, const float rgba[4]) {
    uint32_t bpc = fmt->bitsPerComponent;
    uint32_t nch = (bpc > 0) ? (fmt->bitsPerPixel / bpc) : 4;
    uint32_t alpha_info = fmt->bitmapInfo & 0x1Fu;
    bool is_float = (fmt->bitmapInfo & (1u << 8)) != 0;
    bool byte_order_32little = ((fmt->bitmapInfo & 0x7000u) == (2u << 12));

    float ch[4] = { rgba[0], rgba[1], rgba[2], rgba[3] };
    if (nch == 1) {
        ch[0] = 0.2126f * rgba[0] + 0.7152f * rgba[1] + 0.0722f * rgba[2];
    } else if (nch == 4) {
        if (byte_order_32little && bpc == 8 && (alpha_info == 2 || alpha_info == 4 || alpha_info == 6)) {
            ch[0] = rgba[2]; ch[1] = rgba[1]; ch[2] = rgba[0]; ch[3] = (alpha_info == 6) ? 1.0f : rgba[3];
        } else if (alpha_info == 2 || alpha_info == 4 || alpha_info == 6) {
            ch[0] = (alpha_info == 6) ? 1.0f : rgba[3];
            ch[1] = rgba[0]; ch[2] = rgba[1]; ch[3] = rgba[2];
        } else {
            ch[0] = rgba[0]; ch[1] = rgba[1]; ch[2] = rgba[2];
            ch[3] = (alpha_info == 5 || alpha_info == 0) ? 1.0f : rgba[3];
        }
    }

    for (uint32_t c = 0; c < nch && c < 4; c++) {
        if (bpc == 8) {
            row[x * nch + c] = accel_clamp_u8_float(ch[c] * 255.0f);
        } else if (bpc == 16 && is_float) {
            uint16_t *p = (uint16_t *)row;
            p[x * nch + c] = accel_fp32_to_fp16(ch[c]);
        } else if (bpc == 16) {
            uint16_t *p = (uint16_t *)row;
            p[x * nch + c] = accel_clamp_u16_float(ch[c] * 65535.0f);
        } else if (bpc == 32) {
            float *p = (float *)row;
            p[x * nch + c] = ch[c];
        }
    }
}

vImage_Error vImageConvert_AnyToAny(const vImageConverterRef converter, const vImage_Buffer *srcs, const vImage_Buffer *dests, void *tempBuffer, vImage_Flags flags) {
    ACCEL_LOG("conv=%p flags=0x%x", converter, flags);
    (void)tempBuffer;
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!converter || !srcs || !dests || !srcs->data || !dests->data) return kvImageNullPointerArgument;
    const VImgConverterImpl *c = (const VImgConverterImpl *)converter;
    if (c->magic != VIMG_CONV_MAGIC) return kvImageInvalidParameter;
    size_t h = (srcs->height < dests->height) ? srcs->height : dests->height;
    size_t w = (srcs->width < dests->width) ? srcs->width : dests->width;
    float *tmp_row = (float *)malloc((w ? w : 1) * 4 * sizeof(float));
    if (!tmp_row) return kvImageMemoryAllocationError;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *sr = (const uint8_t *)srcs->data + y * srcs->rowBytes;
        uint8_t *dr = (uint8_t *)dests->data + y * dests->rowBytes;
        for (size_t x = 0; x < w; x++) read_cgfmt_rgba(sr, x, &c->src_fmt, &tmp_row[x * 4]);
        for (size_t x = 0; x < w; x++) write_cgfmt_rgba(dr, x, &c->dst_fmt, &tmp_row[x * 4]);
    }
    free(tmp_row);
    return kvImageNoError;
}

/* ============================================================================
 * 3. Planar Depth, Bit-Unpack, Indexed, and Planar <-> Interleaved Conversions
 * ============================================================================ */

static inline vImage_Error chk2(const vImage_Buffer *s, const vImage_Buffer *d, vImage_Flags f) {
    if (f & kvImageGetTempBufferSize) return 1;
    if (!s || !d || !s->data || !d->data) return kvImageNullPointerArgument;
    return kvImageNoError;
}

vImage_Error vImageConvert_16Fto16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_clamp_u16_float(accel_fp16_to_fp32(sr[x]) * 65535.0f);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_16Uto16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_fp32_to_fp16((float)sr[x] / 65535.0f);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_16Q12to16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const int16_t *sr = (const int16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float v = ((float)sr[x] / 4096.0f) * 65535.0f;
            dr[x] = accel_clamp_u16_float(v);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_16Uto16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        int16_t *dr = (int16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            dr[x] = (int16_t)(((uint32_t)sr[x] * 4096u + 32767u) / 65535u);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_16UToF(const vImage_Buffer *src, const vImage_Buffer *dest, float offset, float scale, vImage_Flags flags) {
    ACCEL_LOG("off=%g sc=%g", (double)offset, (double)scale);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = (float)sr[x] * scale + offset;
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_FTo16U(const vImage_Buffer *src, const vImage_Buffer *dest, float offset, float scale, vImage_Flags flags) {
    ACCEL_LOG("off=%g sc=%g", (double)offset, (double)scale);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    float inv = (scale != 0.0f) ? (1.0f / scale) : 0.0f;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_clamp_u16_float((sr[x] - offset) * inv);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_16UToPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) dr[x] = (uint8_t)(((uint32_t)sr[x] * 255u + 32767u) / 65535u);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar16UtoPlanar8_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags) {
    (void)dither;
    return vImageConvert_16UToPlanar8(src, dest, flags);
}

vImage_Error vImageConvert_Planar8To16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = (uint16_t)((uint16_t)sr[x] * 257u);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar8toPlanar16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_fp32_to_fp16((float)sr[x] / 255.0f);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar16FtoPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_clamp_u8_float(accel_fp16_to_fp32(sr[x]) * 255.0f);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar16FtoPlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_fp16_to_fp32(sr[x]);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_PlanarFtoPlanar16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_fp32_to_fp16(sr[x]);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar8toPlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, Pixel_F maxFloat, Pixel_F minFloat, vImage_Flags flags) {
    ACCEL_LOG("min=%g max=%g", (double)minFloat, (double)maxFloat);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    float span = (maxFloat - minFloat) / 255.0f;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) dr[x] = minFloat + (float)sr[x] * span;
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_PlanarFtoPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, Pixel_F maxFloat, Pixel_F minFloat, vImage_Flags flags) {
    ACCEL_LOG("min=%g max=%g", (double)minFloat, (double)maxFloat);
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    float denom = maxFloat - minFloat;
    float scale = (denom != 0.0f) ? (255.0f / denom) : 0.0f;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) dr[x] = accel_clamp_u8_float((sr[x] - minFloat) * scale);
    }
    return kvImageNoError;
}

static vImage_Error unpack_bits_planar8(const vImage_Buffer *src, const vImage_Buffer *dest, unsigned int bits, const Pixel_8 *lut, vImage_Flags flags) {
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    unsigned int max_v = (1u << bits) - 1u;
    unsigned int ppb = 8u / bits;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t byte = sr[x / ppb];
            unsigned int shift = (ppb - 1u - (unsigned int)(x % ppb)) * bits;
            unsigned int idx = (byte >> shift) & max_v;
            dr[x] = lut ? lut[idx] : (uint8_t)((idx * 255u + max_v / 2u) / max_v);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar1toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("1->8"); return unpack_bits_planar8(src, dest, 1, NULL, flags); }
vImage_Error vImageConvert_Planar2toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("2->8"); return unpack_bits_planar8(src, dest, 2, NULL, flags); }
vImage_Error vImageConvert_Planar4toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("4->8"); return unpack_bits_planar8(src, dest, 4, NULL, flags); }
vImage_Error vImageConvert_Indexed1toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 colors[2], vImage_Flags flags) {
    ACCEL_LOG("idx1->8");
    if (!colors && !(flags & kvImageGetTempBufferSize)) return kvImageNullPointerArgument;
    return unpack_bits_planar8(src, dest, 1, colors, flags);
}
vImage_Error vImageConvert_Indexed4toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 colors[16], vImage_Flags flags) {
    ACCEL_LOG("idx4->8");
    if (!colors && !(flags & kvImageGetTempBufferSize)) return kvImageNullPointerArgument;
    return unpack_bits_planar8(src, dest, 4, colors, flags);
}

vImage_Error vImageConvert_Planar8toARGB8888(const vImage_Buffer *srcA, const vImage_Buffer *srcR, const vImage_Buffer *srcG, const vImage_Buffer *srcB, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!srcA || !srcR || !srcG || !srcB || !dest || !srcA->data || !srcR->data || !srcG->data || !srcB->data || !dest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *pa = (const uint8_t *)srcA->data + y * srcA->rowBytes;
        const uint8_t *pr = (const uint8_t *)srcR->data + y * srcR->rowBytes;
        const uint8_t *pg = (const uint8_t *)srcG->data + y * srcG->rowBytes;
        const uint8_t *pb = (const uint8_t *)srcB->data + y * srcB->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            dr[x * 4 + 0] = pa[x];
            dr[x * 4 + 1] = pr[x];
            dr[x * 4 + 2] = pg[x];
            dr[x * 4 + 3] = pb[x];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar8ToXRGB8888(Pixel_8 alpha, const vImage_Buffer *red, const vImage_Buffer *green, const vImage_Buffer *blue, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("alpha=%u", alpha);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!red || !green || !blue || !dest || !red->data || !green->data || !blue->data || !dest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *pr = (const uint8_t *)red->data + y * red->rowBytes;
        const uint8_t *pg = (const uint8_t *)green->data + y * green->rowBytes;
        const uint8_t *pb = (const uint8_t *)blue->data + y * blue->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            dr[x * 4 + 0] = alpha;
            dr[x * 4 + 1] = pr[x];
            dr[x * 4 + 2] = pg[x];
            dr[x * 4 + 3] = pb[x];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar8ToBGRX8888(const vImage_Buffer *blue, const vImage_Buffer *green, const vImage_Buffer *red, Pixel_8 alpha, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("alpha=%u", alpha);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!blue || !green || !red || !dest || !blue->data || !green->data || !red->data || !dest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *pb = (const uint8_t *)blue->data + y * blue->rowBytes;
        const uint8_t *pg = (const uint8_t *)green->data + y * green->rowBytes;
        const uint8_t *pr = (const uint8_t *)red->data + y * red->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            dr[x * 4 + 0] = pb[x];
            dr[x * 4 + 1] = pg[x];
            dr[x * 4 + 2] = pr[x];
            dr[x * 4 + 3] = alpha;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_PlanarFToBGRX8888(const vImage_Buffer *blue, const vImage_Buffer *green, const vImage_Buffer *red, Pixel_8 alpha, const vImage_Buffer *dest, const Pixel_FFFF maxFloat, const Pixel_FFFF minFloat, vImage_Flags flags) {
    ACCEL_LOG("alpha=%u", alpha);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!blue || !green || !red || !dest || !maxFloat || !minFloat || !blue->data || !green->data || !red->data || !dest->data) return kvImageNullPointerArgument;
    float sb = (maxFloat[0] != minFloat[0]) ? (255.0f / (maxFloat[0] - minFloat[0])) : 0.0f;
    float sg = (maxFloat[1] != minFloat[1]) ? (255.0f / (maxFloat[1] - minFloat[1])) : 0.0f;
    float sr_sc = (maxFloat[2] != minFloat[2]) ? (255.0f / (maxFloat[2] - minFloat[2])) : 0.0f;
    for (size_t y = 0; y < dest->height; y++) {
        const float *pb = (const float *)((const uint8_t *)blue->data + y * blue->rowBytes);
        const float *pg = (const float *)((const uint8_t *)green->data + y * green->rowBytes);
        const float *pr = (const float *)((const uint8_t *)red->data + y * red->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            dr[x * 4 + 0] = accel_clamp_u8_float((pb[x] - minFloat[0]) * sb);
            dr[x * 4 + 1] = accel_clamp_u8_float((pg[x] - minFloat[1]) * sg);
            dr[x * 4 + 2] = accel_clamp_u8_float((pr[x] - minFloat[2]) * sr_sc);
            dr[x * 4 + 3] = alpha;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888toPlanar8(const vImage_Buffer *srcARGB, const vImage_Buffer *destA, const vImage_Buffer *destR, const vImage_Buffer *destG, const vImage_Buffer *destB, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!srcARGB || !destA || !destR || !destG || !destB || !srcARGB->data || !destA->data || !destR->data || !destG->data || !destB->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < srcARGB->height; y++) {
        const uint8_t *sr = (const uint8_t *)srcARGB->data + y * srcARGB->rowBytes;
        uint8_t *pa = (uint8_t *)destA->data + y * destA->rowBytes;
        uint8_t *pr = (uint8_t *)destR->data + y * destR->rowBytes;
        uint8_t *pg = (uint8_t *)destG->data + y * destG->rowBytes;
        uint8_t *pb = (uint8_t *)destB->data + y * destB->rowBytes;
        for (size_t x = 0; x < srcARGB->width; x++) {
            pa[x] = sr[x * 4 + 0];
            pr[x] = sr[x * 4 + 1];
            pg[x] = sr[x * 4 + 2];
            pb[x] = sr[x * 4 + 3];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_Planar16UtoARGB16U(const vImage_Buffer *aSrc, const vImage_Buffer *rSrc, const vImage_Buffer *gSrc, const vImage_Buffer *bSrc, const vImage_Buffer *argbDest, vImage_Flags flags) {
    ACCEL_LOG("f=0x%x", flags);
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!aSrc || !rSrc || !gSrc || !bSrc || !argbDest || !aSrc->data || !rSrc->data || !gSrc->data || !bSrc->data || !argbDest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < argbDest->height; y++) {
        const uint16_t *pa = (const uint16_t *)((const uint8_t *)aSrc->data + y * aSrc->rowBytes);
        const uint16_t *pr = (const uint16_t *)((const uint8_t *)rSrc->data + y * rSrc->rowBytes);
        const uint16_t *pg = (const uint16_t *)((const uint8_t *)gSrc->data + y * gSrc->rowBytes);
        const uint16_t *pb = (const uint16_t *)((const uint8_t *)bSrc->data + y * bSrc->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)argbDest->data + y * argbDest->rowBytes);
        for (size_t x = 0; x < argbDest->width; x++) {
            dr[x * 4 + 0] = pa[x];
            dr[x * 4 + 1] = pr[x];
            dr[x * 4 + 2] = pg[x];
            dr[x * 4 + 3] = pb[x];
        }
    }
    return kvImageNoError;
}

/* ============================================================================
 * 4. 3-Channel <-> 4-Channel, RGB565, 16U/8888, and 2101010 Conversions
 * ============================================================================ */

static vImage_Error conv_4to3_u8(const vImage_Buffer *src, const vImage_Buffer *dest, int i0, int i1, int i2, vImage_Flags flags) {
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t c0 = sr[x * 4 + i0], c1 = sr[x * 4 + i1], c2 = sr[x * 4 + i2];
            dr[x * 3 + 0] = c0; dr[x * 3 + 1] = c1; dr[x * 3 + 2] = c2;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("ARGB->RGB"); return conv_4to3_u8(src, dest, 1, 2, 3, flags); }
vImage_Error vImageConvert_BGRA8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("BGRA->RGB"); return conv_4to3_u8(src, dest, 2, 1, 0, flags); }
vImage_Error vImageConvert_RGBA8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("RGBA->RGB"); return conv_4to3_u8(src, dest, 0, 1, 2, flags); }

static vImage_Error conv_3to4_u8(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *dst, bool premul, int oR, int oG, int oB, int oA, vImage_Flags flags) {
    vImage_Error st = chk2(rgbSrc, dst, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dst->height; y++) {
        const uint8_t *sr = (const uint8_t *)rgbSrc->data + y * rgbSrc->rowBytes;
        const uint8_t *ar = (aSrc && aSrc->data) ? ((const uint8_t *)aSrc->data + y * aSrc->rowBytes) : NULL;
        uint8_t *dr = (uint8_t *)dst->data + y * dst->rowBytes;
        for (size_t x = 0; x < dst->width; x++) {
            uint8_t r = sr[x * 3 + 0], g = sr[x * 3 + 1], b = sr[x * 3 + 2];
            uint8_t a = ar ? ar[x] : alpha;
            if (premul) {
                r = (uint8_t)(((uint32_t)r * a + 127u) / 255u);
                g = (uint8_t)(((uint32_t)g * a + 127u) / 255u);
                b = (uint8_t)(((uint32_t)b * a + 127u) / 255u);
            }
            dr[x * 4 + oR] = r; dr[x * 4 + oG] = g; dr[x * 4 + oB] = b; dr[x * 4 + oA] = a;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB888toARGB8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *argbDest, bool premultiply, vImage_Flags flags) { ACCEL_LOG("RGB->ARGB"); return conv_3to4_u8(rgbSrc, aSrc, alpha, argbDest, premultiply, 1, 2, 3, 0, flags); }
vImage_Error vImageConvert_RGB888toBGRA8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *bgraDest, bool premultiply, vImage_Flags flags) { ACCEL_LOG("RGB->BGRA"); return conv_3to4_u8(rgbSrc, aSrc, alpha, bgraDest, premultiply, 2, 1, 0, 3, flags); }
vImage_Error vImageConvert_RGB888toRGBA8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags) { ACCEL_LOG("RGB->RGBA"); return conv_3to4_u8(rgbSrc, aSrc, alpha, rgbaDest, premultiply, 0, 1, 2, 3, flags); }

vImage_Error vImageConvert_ARGB16UtoRGB16U(const vImage_Buffer *argbSrc, const vImage_Buffer *rgbDest, vImage_Flags flags) {
    ACCEL_LOG("ARGB16U->RGB16U");
    vImage_Error st = chk2(argbSrc, rgbDest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < rgbDest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)argbSrc->data + y * argbSrc->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)rgbDest->data + y * rgbDest->rowBytes);
        for (size_t x = 0; x < rgbDest->width; x++) {
            dr[x * 3 + 0] = sr[x * 4 + 1]; dr[x * 3 + 1] = sr[x * 4 + 2]; dr[x * 3 + 2] = sr[x * 4 + 3];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGBA16UtoRGB16U(const vImage_Buffer *rgbaSrc, const vImage_Buffer *rgbDest, vImage_Flags flags) {
    ACCEL_LOG("RGBA16U->RGB16U");
    vImage_Error st = chk2(rgbaSrc, rgbDest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < rgbDest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)rgbaSrc->data + y * rgbaSrc->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)rgbDest->data + y * rgbDest->rowBytes);
        for (size_t x = 0; x < rgbDest->width; x++) {
            dr[x * 3 + 0] = sr[x * 4 + 0]; dr[x * 3 + 1] = sr[x * 4 + 1]; dr[x * 3 + 2] = sr[x * 4 + 2];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB16UtoRGBA16U(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_16U alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags) {
    ACCEL_LOG("RGB16U->RGBA16U");
    vImage_Error st = chk2(rgbSrc, rgbaDest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < rgbaDest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)rgbSrc->data + y * rgbSrc->rowBytes);
        const uint16_t *ar = (aSrc && aSrc->data) ? (const uint16_t *)((const uint8_t *)aSrc->data + y * aSrc->rowBytes) : NULL;
        uint16_t *dr = (uint16_t *)((uint8_t *)rgbaDest->data + y * rgbaDest->rowBytes);
        for (size_t x = 0; x < rgbaDest->width; x++) {
            uint16_t r = sr[x * 3 + 0], g = sr[x * 3 + 1], b = sr[x * 3 + 2];
            uint16_t a = ar ? ar[x] : alpha;
            if (premultiply) {
                r = (uint16_t)(((uint64_t)r * a + 32767ULL) / 65535ULL);
                g = (uint16_t)(((uint64_t)g * a + 32767ULL) / 65535ULL);
                b = (uint16_t)(((uint64_t)b * a + 32767ULL) / 65535ULL);
            }
            dr[x * 4 + 0] = r; dr[x * 4 + 1] = g; dr[x * 4 + 2] = b; dr[x * 4 + 3] = a;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB16UToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("RGB16U->ARGB8888");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[4] = {
                255u,
                (uint8_t)(((uint32_t)sr[x * 3 + 0] * 255u + 32767u) / 65535u),
                (uint8_t)(((uint32_t)sr[x * 3 + 1] * 255u + 32767u) / 65535u),
                (uint8_t)(((uint32_t)sr[x * 3 + 2] * 255u + 32767u) / 65535u)
            };
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = ((copyMask & (0x8u >> c)) != 0) ? backgroundColor[c] : p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB16UtoRGB888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags) {
    ACCEL_LOG("RGB16U->RGB888"); (void)dither;
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width * 3; x++) dr[x] = (uint8_t)(((uint32_t)sr[x] * 255u + 32767u) / 65535u);
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGBAFFFFtoRGBFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("RGBAFFFF->RGBFFF");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        float *dr = (float *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            dr[x * 3 + 0] = sr[x * 4 + 0]; dr[x * 3 + 1] = sr[x * 4 + 1]; dr[x * 3 + 2] = sr[x * 4 + 2];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGBFFFtoRGBAFFFF(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_F alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags) {
    ACCEL_LOG("RGBFFF->RGBAFFFF");
    vImage_Error st = chk2(rgbSrc, rgbaDest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < rgbaDest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)rgbSrc->data + y * rgbSrc->rowBytes);
        const float *ar = (aSrc && aSrc->data) ? (const float *)((const uint8_t *)aSrc->data + y * aSrc->rowBytes) : NULL;
        float *dr = (float *)((uint8_t *)rgbaDest->data + y * rgbaDest->rowBytes);
        for (size_t x = 0; x < rgbaDest->width; x++) {
            float a = ar ? ar[x] : alpha;
            float m = premultiply ? a : 1.0f;
            dr[x * 4 + 0] = sr[x * 3 + 0] * m;
            dr[x * 4 + 1] = sr[x * 3 + 1] * m;
            dr[x * 4 + 2] = sr[x * 3 + 2] * m;
            dr[x * 4 + 3] = a;
        }
    }
    return kvImageNoError;
}

/* RGB565 conversions */
static inline void unpack_565(uint16_t p, uint8_t *r, uint8_t *g, uint8_t *b) {
    uint32_t r5 = (p >> 11) & 0x1Fu;
    uint32_t g6 = (p >> 5) & 0x3Fu;
    uint32_t b5 = p & 0x1Fu;
    *r = (uint8_t)((r5 * 255u + 15u) / 31u);
    *g = (uint8_t)((g6 * 255u + 31u) / 63u);
    *b = (uint8_t)((b5 * 255u + 15u) / 31u);
}

vImage_Error vImageConvert_RGB565toARGB1555(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags) {
    ACCEL_LOG("565->1555"); (void)dither;
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p = sr[x];
            uint16_t r5 = (p >> 11) & 0x1Fu, g5 = (p >> 6) & 0x1Fu, b5 = p & 0x1Fu;
            dr[x] = (uint16_t)(0x8000u | (r5 << 10) | (g5 << 5) | b5);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB565toRGBA5551(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags) {
    ACCEL_LOG("565->5551"); (void)dither;
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p = sr[x];
            uint16_t r5 = (p >> 11) & 0x1Fu, g5 = (p >> 6) & 0x1Fu, b5 = p & 0x1Fu;
            dr[x] = (uint16_t)((r5 << 11) | (g5 << 6) | (b5 << 1) | 1u);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGBA5551toRGB565(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("5551->565");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p = sr[x];
            uint16_t r5 = (p >> 11) & 0x1Fu, g5 = (p >> 6) & 0x1Fu, b5 = (p >> 1) & 0x1Fu;
            uint16_t g6 = (uint16_t)((g5 << 1) | (g5 >> 4));
            dr[x] = (uint16_t)((r5 << 11) | (g6 << 5) | b5);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB565toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) {
    ACCEL_LOG("565->888");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) unpack_565(sr[x], &dr[x * 3], &dr[x * 3 + 1], &dr[x * 3 + 2]);
    }
    return kvImageNoError;
}

static vImage_Error conv_565_to_4u8(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, int oR, int oG, int oB, int oA, vImage_Flags flags) {
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t r, g, b;
            unpack_565(sr[x], &r, &g, &b);
            dr[x * 4 + oR] = r; dr[x * 4 + oG] = g; dr[x * 4 + oB] = b; dr[x * 4 + oA] = alpha;
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_RGB565toARGB8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("565->ARGB"); return conv_565_to_4u8(alpha, src, dest, 1, 2, 3, 0, flags); }
vImage_Error vImageConvert_RGB565toBGRA8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("565->BGRA"); return conv_565_to_4u8(alpha, src, dest, 2, 1, 0, 3, flags); }
vImage_Error vImageConvert_RGB565toRGBA8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags) { ACCEL_LOG("565->RGBA"); return conv_565_to_4u8(alpha, src, dest, 0, 1, 2, 3, flags); }

/* 16U / FFFF <-> 8888 */
vImage_Error vImageConvert_ARGB16UToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("ARGB16U->ARGB8888");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[4];
            for (int c = 0; c < 4; c++) p[c] = (uint8_t)(((uint32_t)sr[x * 4 + c] * 255u + 32767u) / 65535u);
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = ((copyMask & (0x8u >> c)) != 0) ? backgroundColor[c] : p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB16UtoARGB8888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, const uint8_t permuteMap[4], vImage_Flags flags) {
    (void)dither;
    static const uint8_t def_perm[4] = { 0, 1, 2, 3 };
    static const Pixel_8888 zero_bg = { 0, 0, 0, 0 };
    return vImageConvert_ARGB16UToARGB8888(src, dest, permuteMap ? permuteMap : def_perm, 0, zero_bg, flags);
}

vImage_Error vImageConvert_ARGB8888ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_ARGB_16U backgroundColor, vImage_Flags flags) {
    ACCEL_LOG("ARGB8888->ARGB16U");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!permuteMap || !backgroundColor) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint16_t p[4] = { sr[x * 4] * 257u, sr[x * 4 + 1] * 257u, sr[x * 4 + 2] * 257u, sr[x * 4 + 3] * 257u };
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = ((copyMask & (0x8u >> c)) != 0) ? backgroundColor[c] : p[permuteMap[c] & 3u];
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGBFFFFtoARGB8888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_FFFF maxFloat, const Pixel_FFFF minFloat, int dither, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("FFFF->8888"); (void)dither;
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!maxFloat || !minFloat) return kvImageNullPointerArgument;
    static const uint8_t def_perm[4] = { 0, 1, 2, 3 };
    const uint8_t *pm = permuteMap ? permuteMap : def_perm;
    for (size_t y = 0; y < dest->height; y++) {
        const float *sr = (const float *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint8_t p[4];
            for (int c = 0; c < 4; c++) {
                float denom = maxFloat[c] - minFloat[c];
                float u = (denom != 0.0f) ? ((sr[x * 4 + c] - minFloat[c]) * 255.0f / denom) : 0.0f;
                p[c] = accel_clamp_u8_float(u);
            }
            for (int c = 0; c < 4; c++) dr[x * 4 + c] = p[pm[c] & 3u];
        }
    }
    return kvImageNoError;
}

/* 10-bit 2101010 / 1010102 helpers */
static inline float norm_10bit(uint32_t v10, int32_t rmin, int32_t rmax) {
    float denom = (float)(rmax - rmin);
    if (denom == 0.0f) denom = 1023.0f;
    return ((float)(int32_t)v10 - (float)rmin) / denom;
}

static inline uint32_t pack_10bit(float unit, int32_t rmin, int32_t rmax) {
    float v = (float)rmin + unit * (float)(rmax - rmin);
    long iv = lrintf(v);
    if (iv < 0) iv = 0;
    if (iv > 1023) iv = 1023;
    return (uint32_t)iv;
}

static vImage_Error unpack_2101010_common(const vImage_Buffer *src, const vImage_Buffer *srcA, bool rgba_order, bool override_alpha, float const_alpha, const vImage_Buffer *dest, int out_fmt, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) {
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    static const uint8_t def_perm[4] = { 0, 1, 2, 3 };
    const uint8_t *pm = permuteMap ? permuteMap : def_perm;
    for (size_t y = 0; y < dest->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        const uint8_t *ar = (srcA && srcA->data) ? ((const uint8_t *)srcA->data + y * srcA->rowBytes) : NULL;
        uint8_t *dr_bytes = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint32_t w = sr[x];
            float a, r, g, b;
            if (!rgba_order) {
                a = ar ? (ar[x] / 255.0f) : (override_alpha ? const_alpha : ((float)((w >> 30) & 3u) / 3.0f));
                r = norm_10bit((w >> 20) & 0x3FFu, rmin, rmax);
                g = norm_10bit((w >> 10) & 0x3FFu, rmin, rmax);
                b = norm_10bit(w & 0x3FFu, rmin, rmax);
            } else {
                r = norm_10bit((w >> 22) & 0x3FFu, rmin, rmax);
                g = norm_10bit((w >> 12) & 0x3FFu, rmin, rmax);
                b = norm_10bit((w >> 2) & 0x3FFu, rmin, rmax);
                a = (float)(w & 3u) / 3.0f;
            }
            float argb[4] = { a, r, g, b };
            if (out_fmt == 0) { /* 8888 */
                for (int c = 0; c < 4; c++) dr_bytes[x * 4 + c] = accel_clamp_u8_float(argb[pm[c] & 3u] * 255.0f);
            } else if (out_fmt == 1) { /* 16U */
                uint16_t *d16 = (uint16_t *)dr_bytes;
                for (int c = 0; c < 4; c++) d16[x * 4 + c] = accel_clamp_u16_float(argb[pm[c] & 3u] * 65535.0f);
            } else if (out_fmt == 2) { /* 16F */
                uint16_t *d16 = (uint16_t *)dr_bytes;
                for (int c = 0; c < 4; c++) d16[x * 4 + c] = accel_fp32_to_fp16(argb[pm[c] & 3u]);
            } else { /* FFFF */
                float *df = (float *)dr_bytes;
                for (int c = 0; c < 4; c++) df[x * 4 + c] = argb[pm[c] & 3u];
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB2101010ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("2101010->8888"); return unpack_2101010_common(src, NULL, false, false, 1.0f, dest, 0, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGB2101010ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("2101010->16U");  return unpack_2101010_common(src, NULL, false, false, 1.0f, dest, 1, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGB2101010ToARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("2101010->16F");  return unpack_2101010_common(src, NULL, false, false, 1.0f, dest, 2, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGB2101010ToARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("2101010->FFFF"); return unpack_2101010_common(src, NULL, false, false, 1.0f, dest, 3, rmin, rmax, permuteMap, flags); }

vImage_Error vImageConvert_XRGB2101010ToARGB8888(const vImage_Buffer *src, Pixel_8 alpha, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("XRGB2101010->8888"); return unpack_2101010_common(src, NULL, false, true, alpha / 255.0f, dest, 0, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_XRGB2101010ToARGB16U(const vImage_Buffer *src, uint16_t alpha, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("XRGB2101010->16U");  return unpack_2101010_common(src, NULL, false, true, alpha / 65535.0f, dest, 1, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_XRGB2101010ToARGB16F(const vImage_Buffer *src, Pixel_F alpha, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)   { ACCEL_LOG("XRGB2101010->16F");  return unpack_2101010_common(src, NULL, false, true, alpha, dest, 2, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_XRGB2101010_A8ToARGB8888(const vImage_Buffer *srcRGB, const vImage_Buffer *srcA, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("XRGB2101010_A8->8888"); return unpack_2101010_common(srcRGB, srcA, false, false, 1.0f, dest, 0, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_XRGB2101010_A8ToARGB16F(const vImage_Buffer *srcRGB, const vImage_Buffer *srcA, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("XRGB2101010_A8->16F");  return unpack_2101010_common(srcRGB, srcA, false, false, 1.0f, dest, 2, rmin, rmax, permuteMap, flags); }

vImage_Error vImageConvert_RGBA1010102ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("1010102->8888"); return unpack_2101010_common(src, NULL, true, false, 1.0f, dest, 0, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_RGBA1010102ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("1010102->16U");  return unpack_2101010_common(src, NULL, true, false, 1.0f, dest, 1, rmin, rmax, permuteMap, flags); }

static vImage_Error pack_to_2101010_common(const vImage_Buffer *src, int in_fmt, bool rgba_out, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) {
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    static const uint8_t def_perm[4] = { 0, 1, 2, 3 };
    const uint8_t *pm = permuteMap ? permuteMap : def_perm;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr_bytes = (const uint8_t *)src->data + y * src->rowBytes;
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float raw[4];
            if (in_fmt == 0) {
                for (int c = 0; c < 4; c++) raw[c] = sr_bytes[x * 4 + c] / 255.0f;
            } else if (in_fmt == 1) {
                const uint16_t *s16 = (const uint16_t *)sr_bytes;
                for (int c = 0; c < 4; c++) raw[c] = s16[x * 4 + c] / 65535.0f;
            } else {
                const float *sf = (const float *)sr_bytes;
                for (int c = 0; c < 4; c++) raw[c] = sf[x * 4 + c];
            }
            float a = raw[pm[0] & 3u], r = raw[pm[1] & 3u], g = raw[pm[2] & 3u], b = raw[pm[3] & 3u];
            long a2 = lrintf(a * 3.0f); if (a2 < 0) a2 = 0; if (a2 > 3) a2 = 3;
            uint32_t r10 = pack_10bit(r, rmin, rmax);
            uint32_t g10 = pack_10bit(g, rmin, rmax);
            uint32_t b10 = pack_10bit(b, rmin, rmax);
            dr[x] = !rgba_out ? (((uint32_t)a2 << 30) | (r10 << 20) | (g10 << 10) | b10)
                              : ((r10 << 22) | (g10 << 12) | (b10 << 2) | (uint32_t)a2);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888ToARGB2101010(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("8888->2101010"); return pack_to_2101010_common(src, 0, false, dest, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGB8888ToRGBA1010102(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("8888->1010102"); return pack_to_2101010_common(src, 0, true,  dest, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGB16UToRGBA1010102(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags)  { ACCEL_LOG("16U->1010102");  return pack_to_2101010_common(src, 1, true,  dest, rmin, rmax, permuteMap, flags); }
vImage_Error vImageConvert_ARGBFFFFToARGB2101010(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t rmin, int32_t rmax, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("FFFF->2101010"); return pack_to_2101010_common(src, 2, false, dest, rmin, rmax, permuteMap, flags); }

/* ============================================================================
 * 5. YpCbCr <-> RGB (4:2:0, 4:2:2, 4:4:4, 8-bit, 10-bit v210/v410/P010, 16-bit)
 * ============================================================================ */

static void ycbcr_to_rgb_unit(const vImage_YpCbCrToARGB *info, float y_raw, float cb_raw, float cr_raw, float default_ymax, float default_cbias, float default_cspan, float *r_out, float *g_out, float *b_out) {
    vImage_YpCbCrToARGBMatrix m = s_ycbcr_to_argb_601;
    float y_bias = 16.0f * (default_ymax / 255.0f), y_span = 219.0f * (default_ymax / 255.0f);
    float c_bias = default_cbias, c_span = default_cspan;
    if (info) {
        PackedYpCbCrToARGB p;
        memcpy(&p, info->opaque, sizeof(p));
        if (p.magic == YCBCR_MAGIC_INV) {
            m = p.mat;
            y_bias = (float)p.range.Yp_bias;
            y_span = (float)(p.range.YpRangeMax - p.range.Yp_bias);
            c_bias = (float)p.range.CbCr_bias;
            c_span = 2.0f * (float)(p.range.CbCrRangeMax - p.range.CbCr_bias);
        }
    }
    if (y_span == 0.0f) y_span = default_ymax;
    if (c_span == 0.0f) c_span = default_ymax;
    float yn = (y_raw - y_bias) / y_span;
    float cbn = (cb_raw - c_bias) / c_span;
    float crn = (cr_raw - c_bias) / c_span;
    *r_out = m.Yp * yn + m.Cr_R * crn;
    *g_out = m.Yp * yn + m.Cb_G * cbn + m.Cr_G * crn;
    *b_out = m.Yp * yn + m.Cb_B * cbn;
}

static void rgb_unit_to_ycbcr(const vImage_ARGBToYpCbCr *info, float r, float g, float b, float default_ymax, float default_cbias, float default_cspan, float *y_out, float *cb_out, float *cr_out) {
    vImage_ARGBToYpCbCrMatrix m = s_argb_to_ycbcr_601;
    float y_bias = 16.0f * (default_ymax / 255.0f), y_span = 219.0f * (default_ymax / 255.0f);
    float c_bias = default_cbias, c_span = default_cspan;
    float y_min = 0.0f, y_max = default_ymax, c_min = 0.0f, c_max = default_ymax;
    if (info) {
        PackedARGBToYpCbCr p;
        memcpy(&p, info->opaque, sizeof(p));
        if (p.magic == YCBCR_MAGIC_FWD) {
            m = p.mat;
            y_bias = (float)p.range.Yp_bias;
            y_span = (float)(p.range.YpRangeMax - p.range.Yp_bias);
            c_bias = (float)p.range.CbCr_bias;
            c_span = 2.0f * (float)(p.range.CbCrRangeMax - p.range.CbCr_bias);
            y_min = (float)p.range.YpMin; y_max = (float)p.range.YpMax;
            c_min = (float)p.range.CbCrMin; c_max = (float)p.range.CbCrMax;
        }
    }
    float yn  = m.R_Yp * r + m.G_Yp * g + m.B_Yp * b;
    float cbn = m.R_Cb * r + m.G_Cb * g + m.B_Cb_R_Cr * b;
    float crn = m.B_Cb_R_Cr * r + m.G_Cr * g + m.B_Cr * b;
    float yv  = y_bias + yn * y_span;
    float cbv = c_bias + cbn * c_span;
    float crv = c_bias + crn * c_span;
    if (yv < y_min) yv = y_min; if (yv > y_max) yv = y_max;
    if (cbv < c_min) cbv = c_min; if (cbv > c_max) cbv = c_max;
    if (crv < c_min) crv = c_min; if (crv > c_max) crv = c_max;
    *y_out = yv; *cb_out = cbv; *cr_out = crv;
}

static inline void store_argb8(uint8_t *dst, const uint8_t *pm, uint8_t a, float r, float g, float b) {
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = pm ? pm : def;
    uint8_t argb[4] = { a, accel_clamp_u8_float(r * 255.0f), accel_clamp_u8_float(g * 255.0f), accel_clamp_u8_float(b * 255.0f) };
    for (int c = 0; c < 4; c++) dst[c] = argb[p[c] & 3u];
}

static inline void store_argb16u(uint16_t *dst, const uint8_t *pm, uint16_t a, float r, float g, float b) {
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = pm ? pm : def;
    uint16_t argb[4] = { a, accel_clamp_u16_float(r * 65535.0f), accel_clamp_u16_float(g * 65535.0f), accel_clamp_u16_float(b * 65535.0f) };
    for (int c = 0; c < 4; c++) dst[c] = argb[p[c] & 3u];
}

static inline void store_argb16q12(int16_t *dst, const uint8_t *pm, Pixel_16Q12 a, float r, float g, float b) {
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = pm ? pm : def;
    int16_t argb[4] = { a, accel_clamp_s16_float(r * 4096.0f), accel_clamp_s16_float(g * 4096.0f), accel_clamp_s16_float(b * 4096.0f) };
    for (int c = 0; c < 4; c++) dst[c] = argb[p[c] & 3u];
}

vImage_Error vImageConvert_420Yp8_Cb8_Cr8ToARGB8888(const vImage_Buffer *srcYp, const vImage_Buffer *srcCb, const vImage_Buffer *srcCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("420p->ARGB");
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!srcYp || !srcCb || !srcCr || !dest || !info || !srcYp->data || !srcCb->data || !srcCr->data || !dest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *yr = (const uint8_t *)srcYp->data + y * srcYp->rowBytes;
        const uint8_t *cbr = (const uint8_t *)srcCb->data + (y / 2) * srcCb->rowBytes;
        const uint8_t *crr = (const uint8_t *)srcCr->data + (y / 2) * srcCr->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            float r, g, b;
            ycbcr_to_rgb_unit(info, yr[x], cbr[x / 2], crr[x / 2], 255.0f, 128.0f, 224.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_420Yp8_CbCr8ToARGB8888(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("NV12->ARGB");
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!srcYp || !srcCbCr || !dest || !info || !srcYp->data || !srcCbCr->data || !dest->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *yr = (const uint8_t *)srcYp->data + y * srcYp->rowBytes;
        const uint8_t *cr_row = (const uint8_t *)srcCbCr->data + (y / 2) * srcCbCr->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            float r, g, b;
            ycbcr_to_rgb_unit(info, yr[x], cr_row[(x / 2) * 2], cr_row[(x / 2) * 2 + 1], 255.0f, 128.0f, 224.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_422CbYpCrYp8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("UYVY->ARGB");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            size_t base = (x / 2) * 4;
            float yv = sr[base + ((x & 1u) ? 3 : 1)], cb = sr[base + 0], cr = sr[base + 2];
            float r, g, b;
            ycbcr_to_rgb_unit(info, yv, cb, cr, 255.0f, 128.0f, 224.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_422YpCbYpCr8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("YUY2->ARGB");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            size_t base = (x / 2) * 4;
            float yv = sr[base + ((x & 1u) ? 2 : 0)], cb = sr[base + 1], cr = sr[base + 3];
            float r, g, b;
            ycbcr_to_rgb_unit(info, yv, cb, cr, 255.0f, 128.0f, 224.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_422CbYpCrYp16ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("v216->ARGB8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            size_t base = (x / 2) * 4;
            float r, g, b;
            ycbcr_to_rgb_unit(info, sr[base + ((x & 1u) ? 3 : 1)], sr[base + 0], sr[base + 2], 65535.0f, 32768.0f, 57344.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_422CbYpCrYp16ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags) {
    ACCEL_LOG("v216->ARGB16U");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            size_t base = (x / 2) * 4;
            float r, g, b;
            ycbcr_to_rgb_unit(info, sr[base + ((x & 1u) ? 3 : 1)], sr[base + 0], sr[base + 2], 65535.0f, 32768.0f, 57344.0f, &r, &g, &b);
            store_argb16u(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_444AYpCbCr8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("444A8->ARGB8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            float r, g, b;
            ycbcr_to_rgb_unit(info, sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3], 255.0f, 128.0f, 224.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, sr[x * 4 + 0], r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_444AYpCbCr16ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("444A16->ARGB8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            float r, g, b;
            ycbcr_to_rgb_unit(info, sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3], 65535.0f, 32768.0f, 57344.0f, &r, &g, &b);
            uint8_t a8 = (uint8_t)(((uint32_t)sr[x * 4 + 0] * 255u + 32767u) / 65535u);
            store_argb8(dr + x * 4, permuteMap, a8, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_444AYpCbCr16ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("444A16->ARGB16U");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float r, g, b;
            ycbcr_to_rgb_unit(info, sr[x * 4 + 1], sr[x * 4 + 2], sr[x * 4 + 3], 65535.0f, 32768.0f, 57344.0f, &r, &g, &b);
            store_argb16u(dr + x * 4, permuteMap, sr[x * 4 + 0], r, g, b);
        }
    }
    return kvImageNoError;
}

/* v410: packed 32-bit word: bits [31:22]=Cr, [21:12]=Yp, [11:2]=Cb */
vImage_Error vImageConvert_444CrYpCb10ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("v410->ARGB8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x++) {
            uint32_t w = sr[x];
            float cr = (float)((w >> 22) & 0x3FFu), yv = (float)((w >> 12) & 0x3FFu), cb = (float)((w >> 2) & 0x3FFu);
            float r, g, b;
            ycbcr_to_rgb_unit(info, yv, cb, cr, 1023.0f, 512.0f, 896.0f, &r, &g, &b);
            store_argb8(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_444CrYpCb10ToARGB16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], Pixel_16Q12 alpha, vImage_Flags flags) {
    ACCEL_LOG("v410->ARGB16Q12");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        int16_t *dr = (int16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            uint32_t w = sr[x];
            float cr = (float)((w >> 22) & 0x3FFu), yv = (float)((w >> 12) & 0x3FFu), cb = (float)((w >> 2) & 0x3FFu);
            float r, g, b;
            ycbcr_to_rgb_unit(info, yv, cb, cr, 1023.0f, 512.0f, 896.0f, &r, &g, &b);
            store_argb16q12(dr + x * 4, permuteMap, alpha, r, g, b);
        }
    }
    return kvImageNoError;
}

/* v210: 4x 32-bit words encode 6 pixels (Cb0 Y0 Cr0 | Y1 Cb2 Y2 | Cr2 Y3 Cb4 | Y4 Cr4 Y5) */
static void unpack_v210_group(const uint32_t w[4], float yv[6], float cb[3], float cr[3]) {
    cb[0] = (float)(w[0] & 0x3FFu);         yv[0] = (float)((w[0] >> 10) & 0x3FFu); cr[0] = (float)((w[0] >> 20) & 0x3FFu);
    yv[1] = (float)(w[1] & 0x3FFu);         cb[1] = (float)((w[1] >> 10) & 0x3FFu); yv[2] = (float)((w[1] >> 20) & 0x3FFu);
    cr[1] = (float)(w[2] & 0x3FFu);         yv[3] = (float)((w[2] >> 10) & 0x3FFu); cb[2] = (float)((w[2] >> 20) & 0x3FFu);
    yv[4] = (float)(w[3] & 0x3FFu);         cr[2] = (float)((w[3] >> 10) & 0x3FFu); yv[5] = (float)((w[3] >> 20) & 0x3FFu);
}

vImage_Error vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags) {
    ACCEL_LOG("v210->ARGB8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < dest->width; x += 6) {
            float yv[6], cb[3], cr[3];
            unpack_v210_group(&sr[(x / 6) * 4], yv, cb, cr);
            for (size_t k = 0; k < 6 && x + k < dest->width; k++) {
                float r, g, b;
                ycbcr_to_rgb_unit(info, yv[k], cb[k / 2], cr[k / 2], 1023.0f, 512.0f, 896.0f, &r, &g, &b);
                store_argb8(dr + (x + k) * 4, permuteMap, alpha, r, g, b);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], Pixel_16Q12 alpha, vImage_Flags flags) {
    ACCEL_LOG("v210->ARGB16Q12");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < dest->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        int16_t *dr = (int16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x += 6) {
            float yv[6], cb[3], cr[3];
            unpack_v210_group(&sr[(x / 6) * 4], yv, cb, cr);
            for (size_t k = 0; k < 6 && x + k < dest->width; k++) {
                float r, g, b;
                ycbcr_to_rgb_unit(info, yv[k], cb[k / 2], cr[k / 2], 1023.0f, 512.0f, 896.0f, &r, &g, &b);
                store_argb16q12(dr + (x + k) * 4, permuteMap, alpha, r, g, b);
            }
        }
    }
    return kvImageNoError;
}

/* RGB -> YpCbCr */
static inline void load_argb8_unit(const uint8_t *px, const uint8_t *pm, float *a, float *r, float *g, float *b) {
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = pm ? pm : def;
    *a = px[p[0] & 3u] / 255.0f;
    *r = px[p[1] & 3u] / 255.0f;
    *g = px[p[2] & 3u] / 255.0f;
    *b = px[p[3] & 3u] / 255.0f;
}

vImage_Error vImageConvert_ARGB8888To420Yp8_Cb8_Cr8(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCb, const vImage_Buffer *destCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB->420p");
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!src || !destYp || !destCb || !destCr || !info || !src->data || !destYp->data || !destCb->data || !destCr->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *yr = (uint8_t *)destYp->data + y * destYp->rowBytes;
        uint8_t *cbr = (uint8_t *)destCb->data + (y / 2) * destCb->rowBytes;
        uint8_t *crr = (uint8_t *)destCr->data + (y / 2) * destCr->rowBytes;
        for (size_t x = 0; x < src->width; x++) {
            float a, r, g, b, yv, cb, cr;
            load_argb8_unit(sr + x * 4, permuteMap, &a, &r, &g, &b);
            rgb_unit_to_ycbcr(info, r, g, b, 255.0f, 128.0f, 224.0f, &yv, &cb, &cr);
            yr[x] = accel_clamp_u8_float(yv);
            if (((x | y) & 1u) == 0) {
                cbr[x / 2] = accel_clamp_u8_float(cb);
                crr[x / 2] = accel_clamp_u8_float(cr);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To420Yp8_CbCr8(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB->NV12");
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!src || !destYp || !destCbCr || !info || !src->data || !destYp->data || !destCbCr->data) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *yr = (uint8_t *)destYp->data + y * destYp->rowBytes;
        uint8_t *cr_row = (uint8_t *)destCbCr->data + (y / 2) * destCbCr->rowBytes;
        for (size_t x = 0; x < src->width; x++) {
            float a, r, g, b, yv, cb, cr;
            load_argb8_unit(sr + x * 4, permuteMap, &a, &r, &g, &b);
            rgb_unit_to_ycbcr(info, r, g, b, 255.0f, 128.0f, 224.0f, &yv, &cb, &cr);
            yr[x] = accel_clamp_u8_float(yv);
            if (((x | y) & 1u) == 0) {
                cr_row[(x / 2) * 2 + 0] = accel_clamp_u8_float(cb);
                cr_row[(x / 2) * 2 + 1] = accel_clamp_u8_float(cr);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To422CbYpCrYp8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB->UYVY");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < src->width; x += 2) {
            float a0, r0, g0, b0, y0, cb0, cr0;
            load_argb8_unit(sr + x * 4, permuteMap, &a0, &r0, &g0, &b0);
            rgb_unit_to_ycbcr(info, r0, g0, b0, 255.0f, 128.0f, 224.0f, &y0, &cb0, &cr0);
            float y1 = y0;
            if (x + 1 < src->width) {
                float a1, r1, g1, b1, cb1, cr1;
                load_argb8_unit(sr + (x + 1) * 4, permuteMap, &a1, &r1, &g1, &b1);
                rgb_unit_to_ycbcr(info, r1, g1, b1, 255.0f, 128.0f, 224.0f, &y1, &cb1, &cr1);
                cb0 = 0.5f * (cb0 + cb1); cr0 = 0.5f * (cr0 + cr1);
            }
            size_t base = (x / 2) * 4;
            dr[base + 0] = accel_clamp_u8_float(cb0);
            dr[base + 1] = accel_clamp_u8_float(y0);
            dr[base + 2] = accel_clamp_u8_float(cr0);
            dr[base + 3] = accel_clamp_u8_float(y1);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To422YpCbYpCr8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB->YUY2");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < src->width; x += 2) {
            float a0, r0, g0, b0, y0, cb0, cr0;
            load_argb8_unit(sr + x * 4, permuteMap, &a0, &r0, &g0, &b0);
            rgb_unit_to_ycbcr(info, r0, g0, b0, 255.0f, 128.0f, 224.0f, &y0, &cb0, &cr0);
            float y1 = y0;
            if (x + 1 < src->width) {
                float a1, r1, g1, b1, cb1, cr1;
                load_argb8_unit(sr + (x + 1) * 4, permuteMap, &a1, &r1, &g1, &b1);
                rgb_unit_to_ycbcr(info, r1, g1, b1, 255.0f, 128.0f, 224.0f, &y1, &cb1, &cr1);
                cb0 = 0.5f * (cb0 + cb1); cr0 = 0.5f * (cr0 + cr1);
            }
            size_t base = (x / 2) * 4;
            dr[base + 0] = accel_clamp_u8_float(y0);
            dr[base + 1] = accel_clamp_u8_float(cb0);
            dr[base + 2] = accel_clamp_u8_float(y1);
            dr[base + 3] = accel_clamp_u8_float(cr0);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To422CbYpCrYp16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB8->v216");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x += 2) {
            float a0, r0, g0, b0, y0, cb0, cr0;
            load_argb8_unit(sr + x * 4, permuteMap, &a0, &r0, &g0, &b0);
            rgb_unit_to_ycbcr(info, r0, g0, b0, 65535.0f, 32768.0f, 57344.0f, &y0, &cb0, &cr0);
            float y1 = y0;
            if (x + 1 < src->width) {
                float a1, r1, g1, b1, cb1, cr1;
                load_argb8_unit(sr + (x + 1) * 4, permuteMap, &a1, &r1, &g1, &b1);
                rgb_unit_to_ycbcr(info, r1, g1, b1, 65535.0f, 32768.0f, 57344.0f, &y1, &cb1, &cr1);
                cb0 = 0.5f * (cb0 + cb1); cr0 = 0.5f * (cr0 + cr1);
            }
            size_t base = (x / 2) * 4;
            dr[base + 0] = accel_clamp_u16_float(cb0);
            dr[base + 1] = accel_clamp_u16_float(y0);
            dr[base + 2] = accel_clamp_u16_float(cr0);
            dr[base + 3] = accel_clamp_u16_float(y1);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To444AYpCbCr8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB8->444A8");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint8_t *dr = (uint8_t *)dest->data + y * dest->rowBytes;
        for (size_t x = 0; x < src->width; x++) {
            float a, r, g, b, yv, cb, cr;
            load_argb8_unit(sr + x * 4, permuteMap, &a, &r, &g, &b);
            rgb_unit_to_ycbcr(info, r, g, b, 255.0f, 128.0f, 224.0f, &yv, &cb, &cr);
            dr[x * 4 + 0] = accel_clamp_u8_float(a * 255.0f);
            dr[x * 4 + 1] = accel_clamp_u8_float(yv);
            dr[x * 4 + 2] = accel_clamp_u8_float(cb);
            dr[x * 4 + 3] = accel_clamp_u8_float(cr);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB8888To444AYpCbCr16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB8->444A16");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            float a, r, g, b, yv, cb, cr;
            load_argb8_unit(sr + x * 4, permuteMap, &a, &r, &g, &b);
            rgb_unit_to_ycbcr(info, r, g, b, 65535.0f, 32768.0f, 57344.0f, &yv, &cb, &cr);
            dr[x * 4 + 0] = accel_clamp_u16_float(a * 65535.0f);
            dr[x * 4 + 1] = accel_clamp_u16_float(yv);
            dr[x * 4 + 2] = accel_clamp_u16_float(cb);
            dr[x * 4 + 3] = accel_clamp_u16_float(cr);
        }
    }
    return kvImageNoError;
}

static inline uint32_t clamp10(float v) { long i = lrintf(v); if (i < 0) return 0; if (i > 1023) return 1023; return (uint32_t)i; }

vImage_Error vImageConvert_ARGB8888To444CrYpCb10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB8->v410");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            float a, r, g, b, yv, cb, cr;
            load_argb8_unit(sr + x * 4, permuteMap, &a, &r, &g, &b);
            rgb_unit_to_ycbcr(info, r, g, b, 1023.0f, 512.0f, 896.0f, &yv, &cb, &cr);
            dr[x] = (clamp10(cr) << 22) | (clamp10(yv) << 12) | (clamp10(cb) << 2);
        }
    }
    return kvImageNoError;
}

static void pack_v210_group(const float yv[6], const float cb[3], const float cr[3], uint32_t w[4]) {
    w[0] = clamp10(cb[0]) | (clamp10(yv[0]) << 10) | (clamp10(cr[0]) << 20);
    w[1] = clamp10(yv[1]) | (clamp10(cb[1]) << 10) | (clamp10(yv[2]) << 20);
    w[2] = clamp10(cr[1]) | (clamp10(yv[3]) << 10) | (clamp10(cb[2]) << 20);
    w[3] = clamp10(yv[4]) | (clamp10(cr[2]) << 10) | (clamp10(yv[5]) << 20);
}

vImage_Error vImageConvert_ARGB8888To422CrYpCbYpCbYpCbYpCrYpCrYp10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB8->v210");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    for (size_t y = 0; y < src->height; y++) {
        const uint8_t *sr = (const uint8_t *)src->data + y * src->rowBytes;
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x += 6) {
            float yv[6] = {0}, cb[3] = {512,512,512}, cr[3] = {512,512,512};
            for (size_t k = 0; k < 6; k++) {
                size_t sx = (x + k < src->width) ? (x + k) : (src->width - 1);
                float a, r, g, b, cbi, cri;
                load_argb8_unit(sr + sx * 4, permuteMap, &a, &r, &g, &b);
                rgb_unit_to_ycbcr(info, r, g, b, 1023.0f, 512.0f, 896.0f, &yv[k], &cbi, &cri);
                if ((k & 1u) == 0) { cb[k / 2] = cbi; cr[k / 2] = cri; }
                else { cb[k / 2] = 0.5f * (cb[k / 2] + cbi); cr[k / 2] = 0.5f * (cr[k / 2] + cri); }
            }
            pack_v210_group(yv, cb, cr, &dr[(x / 6) * 4]);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB16UTo422CbYpCrYp16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB16U->v216");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = permuteMap ? permuteMap : def;
    for (size_t y = 0; y < src->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x += 2) {
            float y0, cb0, cr0, y1;
            rgb_unit_to_ycbcr(info, sr[x * 4 + (p[1]&3u)] / 65535.0f, sr[x * 4 + (p[2]&3u)] / 65535.0f, sr[x * 4 + (p[3]&3u)] / 65535.0f, 65535.0f, 32768.0f, 57344.0f, &y0, &cb0, &cr0);
            y1 = y0;
            if (x + 1 < src->width) {
                float cb1, cr1;
                rgb_unit_to_ycbcr(info, sr[(x+1)*4 + (p[1]&3u)] / 65535.0f, sr[(x+1)*4 + (p[2]&3u)] / 65535.0f, sr[(x+1)*4 + (p[3]&3u)] / 65535.0f, 65535.0f, 32768.0f, 57344.0f, &y1, &cb1, &cr1);
                cb0 = 0.5f * (cb0 + cb1); cr0 = 0.5f * (cr0 + cr1);
            }
            size_t base = (x / 2) * 4;
            dr[base + 0] = accel_clamp_u16_float(cb0);
            dr[base + 1] = accel_clamp_u16_float(y0);
            dr[base + 2] = accel_clamp_u16_float(cr0);
            dr[base + 3] = accel_clamp_u16_float(y1);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB16UTo444AYpCbCr16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB16U->444A16");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = permuteMap ? permuteMap : def;
    for (size_t y = 0; y < src->height; y++) {
        const uint16_t *sr = (const uint16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *dr = (uint16_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            float yv, cb, cr;
            rgb_unit_to_ycbcr(info, sr[x * 4 + (p[1]&3u)] / 65535.0f, sr[x * 4 + (p[2]&3u)] / 65535.0f, sr[x * 4 + (p[3]&3u)] / 65535.0f, 65535.0f, 32768.0f, 57344.0f, &yv, &cb, &cr);
            dr[x * 4 + 0] = sr[x * 4 + (p[0]&3u)];
            dr[x * 4 + 1] = accel_clamp_u16_float(yv);
            dr[x * 4 + 2] = accel_clamp_u16_float(cb);
            dr[x * 4 + 3] = accel_clamp_u16_float(cr);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB16Q12To444CrYpCb10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB16Q12->v410");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = permuteMap ? permuteMap : def;
    for (size_t y = 0; y < src->height; y++) {
        const int16_t *sr = (const int16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            float yv, cb, cr;
            rgb_unit_to_ycbcr(info, sr[x * 4 + (p[1]&3u)] / 4096.0f, sr[x * 4 + (p[2]&3u)] / 4096.0f, sr[x * 4 + (p[3]&3u)] / 4096.0f, 1023.0f, 512.0f, 896.0f, &yv, &cb, &cr);
            dr[x] = (clamp10(cr) << 22) | (clamp10(yv) << 12) | (clamp10(cb) << 2);
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_ARGB16Q12To422CrYpCbYpCbYpCbYpCrYpCrYp10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) {
    ACCEL_LOG("ARGB16Q12->v210");
    vImage_Error st = chk2(src, dest, flags); if (st) return (st == 1) ? 0 : st;
    if (!info) return kvImageNullPointerArgument;
    static const uint8_t def[4] = { 0, 1, 2, 3 };
    const uint8_t *p = permuteMap ? permuteMap : def;
    for (size_t y = 0; y < src->height; y++) {
        const int16_t *sr = (const int16_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < src->width; x += 6) {
            float yv[6] = {0}, cb[3] = {512,512,512}, cr[3] = {512,512,512};
            for (size_t k = 0; k < 6; k++) {
                size_t sx = (x + k < src->width) ? (x + k) : (src->width - 1);
                float cbi, cri;
                rgb_unit_to_ycbcr(info, sr[sx * 4 + (p[1]&3u)] / 4096.0f, sr[sx * 4 + (p[2]&3u)] / 4096.0f, sr[sx * 4 + (p[3]&3u)] / 4096.0f, 1023.0f, 512.0f, 896.0f, &yv[k], &cbi, &cri);
                if ((k & 1u) == 0) { cb[k / 2] = cbi; cr[k / 2] = cri; }
                else { cb[k / 2] = 0.5f * (cb[k / 2] + cbi); cr[k / 2] = 0.5f * (cr[k / 2] + cri); }
            }
            pack_v210_group(yv, cb, cr, &dr[(x / 6) * 4]);
        }
    }
    return kvImageNoError;
}

/* VideoToolbox 10-bit bi-planar P010 / P210 / P410 <-> XRGB2101010W (high 10 bits of uint16_t) */
static vImage_Error p10_to_xrgb2101010w(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, size_t sub_x, size_t sub_y, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!srcYp || !srcCbCr || !dest || !srcYp->data || !srcCbCr->data || !dest->data) return kvImageNullPointerArgument;
    (void)permuteMap;
    uint32_t a2 = (alpha > 3u) ? 3u : alpha;
    for (size_t y = 0; y < dest->height; y++) {
        const uint16_t *yr = (const uint16_t *)((const uint8_t *)srcYp->data + y * srcYp->rowBytes);
        const uint16_t *cr_row = (const uint16_t *)((const uint8_t *)srcCbCr->data + (y / sub_y) * srcCbCr->rowBytes);
        uint32_t *dr = (uint32_t *)((uint8_t *)dest->data + y * dest->rowBytes);
        for (size_t x = 0; x < dest->width; x++) {
            float yv = (float)(yr[x] >> 6);
            float cb = (float)(cr_row[(x / sub_x) * 2] >> 6);
            float cr = (float)(cr_row[(x / sub_x) * 2 + 1] >> 6);
            float r, g, b;
            ycbcr_to_rgb_unit(info, yv, cb, cr, 1023.0f, 512.0f, 896.0f, &r, &g, &b);
            dr[x] = (a2 << 30) | (clamp10(r * 1023.0f) << 20) | (clamp10(g * 1023.0f) << 10) | clamp10(b * 1023.0f);
        }
    }
    return kvImageNoError;
}

static vImage_Error xrgb2101010w_to_p10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], size_t sub_x, size_t sub_y, vImage_Flags flags) {
    if (flags & kvImageGetTempBufferSize) return 0;
    if (!src || !destYp || !destCbCr || !src->data || !destYp->data || !destCbCr->data) return kvImageNullPointerArgument;
    (void)permuteMap;
    for (size_t y = 0; y < src->height; y++) {
        const uint32_t *sr = (const uint32_t *)((const uint8_t *)src->data + y * src->rowBytes);
        uint16_t *yr = (uint16_t *)((uint8_t *)destYp->data + y * destYp->rowBytes);
        uint16_t *cr_row = (uint16_t *)((uint8_t *)destCbCr->data + (y / sub_y) * destCbCr->rowBytes);
        for (size_t x = 0; x < src->width; x++) {
            uint32_t w = sr[x];
            float r = ((w >> 20) & 0x3FFu) / 1023.0f;
            float g = ((w >> 10) & 0x3FFu) / 1023.0f;
            float b = (w & 0x3FFu) / 1023.0f;
            float yv, cb, cr;
            rgb_unit_to_ycbcr(info, r, g, b, 1023.0f, 512.0f, 896.0f, &yv, &cb, &cr);
            yr[x] = (uint16_t)(clamp10(yv) << 6);
            if ((x % sub_x) == 0 && (y % sub_y) == 0) {
                cr_row[(x / sub_x) * 2 + 0] = (uint16_t)(clamp10(cb) << 6);
                cr_row[(x / sub_x) * 2 + 1] = (uint16_t)(clamp10(cr) << 6);
            }
        }
    }
    return kvImageNoError;
}

vImage_Error vImageConvert_420Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags) { ACCEL_LOG("P010->XRGB10"); return p10_to_xrgb2101010w(srcYp, srcCbCr, dest, info, permuteMap, alpha, 2, 2, flags); }
vImage_Error vImageConvert_422Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags) { ACCEL_LOG("P210->XRGB10"); return p10_to_xrgb2101010w(srcYp, srcCbCr, dest, info, permuteMap, alpha, 2, 1, flags); }
vImage_Error vImageConvert_444Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags) { ACCEL_LOG("P410->XRGB10"); return p10_to_xrgb2101010w(srcYp, srcCbCr, dest, info, permuteMap, alpha, 1, 1, flags); }

vImage_Error vImageConvert_XRGB2101010WTo420Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("XRGB10->P010"); return xrgb2101010w_to_p10(src, destYp, destCbCr, info, permuteMap, 2, 2, flags); }
vImage_Error vImageConvert_XRGB2101010WTo422Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("XRGB10->P210"); return xrgb2101010w_to_p10(src, destYp, destCbCr, info, permuteMap, 2, 1, flags); }
vImage_Error vImageConvert_XRGB2101010WTo444Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags) { ACCEL_LOG("XRGB10->P410"); return xrgb2101010w_to_p10(src, destYp, destCbCr, info, permuteMap, 1, 1, flags); }
