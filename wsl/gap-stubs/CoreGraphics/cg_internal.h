#ifndef CG_INTERNAL_H
#define CG_INTERNAL_H

#define _GNU_SOURCE
#include "CoreGraphics_additions.h"

#include <pthread.h>
#include <stdatomic.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

/* ============================================================================
 * Dual ELF + Mach-O Symbol Export Macros
 *
 * On Linux ELF (`clang -shared`), `CG_EXPORT(sym)` emits `_sym` as a dynamic
 * symbol alias to `sym`, so BOTH `sym` (C linkage) and `_sym` (Mach-O symbol
 * name in Xcode's two-level namespace imports) resolve directly via dlsym.
 * On macOS/Darling Mach-O (`__APPLE__`), the C compiler automatically prepends
 * `_` to every C symbol.
 * ============================================================================ */

#define CG_VISIBLE __attribute__((visibility("default")))

#ifdef __APPLE__
#define CG_EXPORT(sym)
#define CG_EXPORT_VAR(var)
#define CG_EXPORT_SWIFT_FUNC(fn_impl, elf_sym, macho_sym) \
    extern __typeof__(fn_impl) fn_impl##_macho __asm__(macho_sym) CG_VISIBLE
#define CG_EXPORT_SWIFT_DATA(var_impl, elf_sym, macho_sym) \
    extern __typeof__(var_impl) var_impl##_macho __asm__(macho_sym) CG_VISIBLE
#else
#define CG_EXPORT(sym) \
    extern __typeof__(sym) sym##_macho_alias __asm__("_" #sym) \
        __attribute__((alias(#sym), visibility("default")))
#define CG_EXPORT_VAR(var) \
    extern __typeof__(var) var##_macho_alias __asm__("_" #var) \
        __attribute__((alias(#var), visibility("default")))
#define CG_EXPORT_SWIFT_FUNC(fn_impl, elf_sym, macho_sym) \
    extern __typeof__(fn_impl) fn_impl##_elf __asm__(elf_sym) \
        __attribute__((alias(#fn_impl), visibility("default"))); \
    extern __typeof__(fn_impl) fn_impl##_macho __asm__(macho_sym) \
        __attribute__((alias(#fn_impl), visibility("default")))
#define CG_EXPORT_SWIFT_DATA(var_impl, elf_sym, macho_sym) \
    extern __typeof__(var_impl) var_impl##_elf __asm__(elf_sym) \
        __attribute__((alias(#var_impl), visibility("default"))); \
    extern __typeof__(var_impl) var_impl##_macho __asm__(macho_sym) \
        __attribute__((alias(#var_impl), visibility("default")))
#endif

/* ============================================================================
 * Apple Block ABI Layout (portable without -lBlocksRuntime)
 * ============================================================================ */

typedef struct CGAppleBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    void (*invoke)(void *block_literal, ...);
    void *descriptor;
} CGAppleBlockLiteral;

/* ============================================================================
 * Reference-Counted Object Header & Safe Pointer Registry
 * ============================================================================ */

typedef enum CGObjectKind {
    CG_OBJ_UNKNOWN = 0,
    CG_OBJ_STRING,
    CG_OBJ_DATA,
    CG_OBJ_ARRAY,
    CG_OBJ_DICT,
    CG_OBJ_COLOR_SPACE,
    CG_OBJ_COLOR,
    CG_OBJ_COLOR_CURVE,
    CG_OBJ_COLOR_MATRIX,
    CG_OBJ_COLOR_TRC,
    CG_OBJ_COLOR_CONV_INFO,
    CG_OBJ_COLOR_TRANSFORM,
    CG_OBJ_CONTEXT,
    CG_OBJ_CONTEXT_DELEGATE,
    CG_OBJ_GSTATE,
    CG_OBJ_RENDERING_STATE,
    CG_OBJ_CLIP,
    CG_OBJ_CLIP_MASK,
    CG_OBJ_CLIP_STACK,
    CG_OBJ_SOFT_MASK,
    CG_OBJ_STYLE,
    CG_OBJ_DASH,
    CG_OBJ_TEXT_CLIPPING,
    CG_OBJ_FUNCTION,
    CG_OBJ_GRADIENT,
    CG_OBJ_PATTERN,
    CG_OBJ_SHADING,
    CG_OBJ_PDF_PAGE,
    CG_OBJ_DATA_PROVIDER,
    CG_OBJ_IMAGE,
    CG_OBJ_IMAGE_PROVIDER,
    CG_OBJ_IMAGE_BLOCK,
    CG_OBJ_IMAGE_BLOCK_SET,
    CG_OBJ_NOTIFICATION_CENTER,
    CG_OBJ_PATH,
    CG_OBJ_FONT,
    CG_OBJ_GLYPH_BUILDER,
    CG_OBJ_REGION,
    CG_OBJ_REGION_ENUM,
    CG_OBJ_BOUNDING_SHAPE,
    CG_OBJ_EVENT,
    CG_OBJ_EVENT_TAP,
    CG_OBJ_METAL_DEVICE,
    CG_OBJ_IOSURFACE,
    CG_OBJ_CIFILTER,
    CG_OBJ_DISPLAY_MODE,
    CG_OBJ_UUID,
    CG_OBJ_PDF_OP_TABLE,
    CG_OBJ_PDF_CONTENT_STREAM,
    CG_OBJ_PDF_SCANNER,
    CG_OBJ_DISPLAY_STREAM,
    CG_OBJ_DISPLAY_STREAM_UPDATE,
    CG_OBJ_RUNLOOP_SOURCE
} CGObjectKind;

typedef void (*CGObjectDestructor)(void *obj);

typedef struct CGObjectHeader {
    uint64_t           magic;
    CGObjectKind       kind;
    _Atomic int32_t    ref_count;
    bool               immortal;
    CGObjectDestructor dtor;
} CGObjectHeader;

#define CG_OBJECT_MAGIC 0x4D43524E5F434731ULL /* "MCRN_CG1" */

/* Logging & Telemetry */
void cg_stub_log(const char *func, const char *fmt, ...);

/* Safe Object Allocation & Lookup (never dereferences unknown foreign pointers) */
void *cg_obj_alloc(size_t total_size, CGObjectKind kind, CGObjectDestructor dtor);
bool  cg_obj_is_ours(const void *ptr);
bool  cg_obj_is_kind(const void *ptr, CGObjectKind kind);
void *cg_obj_retain(void *ptr);
void  cg_obj_release(void *ptr);
int32_t cg_obj_retain_count(const void *ptr);

/* Bridge Helpers for CFString / CFData / CFArray / CFDictionary */
CFStringRef     cg_bridge_string_create(const char *cstr);
const char     *cg_bridge_string_get_cstr(CFStringRef str, char *buf, size_t buf_sz);
CFDataRef       cg_bridge_data_create(const uint8_t *bytes, size_t len);
const uint8_t  *cg_bridge_data_get_bytes(CFDataRef data, size_t *out_len);
CFArrayRef      cg_bridge_array_create(const void **values, size_t count);
size_t          cg_bridge_array_get_count(CFArrayRef arr);
const void     *cg_bridge_array_get_value(CFArrayRef arr, size_t idx);
CFDictionaryRef cg_bridge_dict_create_simple(const char **keys, const void **vals, size_t count);

/* Shared ColorSpace / Color / Path / Image Internal Constructors */
typedef struct CGColorSpaceImpl {
    CGObjectHeader    hdr;
    char              name[96];
    char              family[64];
    CGColorSpaceModel model;
    size_t            num_components;
    bool              is_wide_gamut;
    bool              is_hdr;
    bool              is_hlg;
    bool              is_pq;
    bool              is_extended;
    bool              is_linear;
    float             gamma;
    CGColorSpaceRef   base_space;
    CGColorSpaceRef   alt_space;
    size_t            table_count;
    uint8_t          *color_table; /* table_count * base_components */
    uint8_t          *icc_bytes;
    size_t            icc_len;
} CGColorSpaceImpl;

typedef struct CGColorImpl {
    CGObjectHeader  hdr;
    CGColorSpaceRef space;
    size_t          num_components; /* excluding alpha; total = num_components + 1 */
    CGFloat         components[8];  /* components[num_components] = alpha */
    float           content_headroom;
} CGColorImpl;

CGColorSpaceImpl *cg_colorspace_get_or_wrap(CGColorSpaceRef space);
CGColorImpl      *cg_color_get_or_wrap(CGColorRef color);
CGColorSpaceRef   cg_colorspace_srgb_singleton(void);
CGColorRef        cg_color_clear_singleton(void);

typedef struct CGPathCmd {
    CGPathElementType type;
    CGPoint           pts[3];
} CGPathCmd;

typedef struct CGPathImpl {
    CGObjectHeader hdr;
    CGPathCmd     *cmds;
    size_t         count;
    size_t         capacity;
    CGPoint        current_pt;
    bool           has_current;
} CGPathImpl;

CGMutablePathRef cg_path_create_empty(void);
void             cg_path_append_cmd(CGPathImpl *p, CGPathElementType type, const CGPoint *pts, size_t npts);
CGPathImpl      *cg_path_get_or_wrap(CGPathRef path);

typedef struct CGImageImpl {
    CGObjectHeader     hdr;
    size_t             width;
    size_t             height;
    size_t             bpc;
    size_t             bpp;
    size_t             bpr;
    CGBitmapInfo       bitmap_info;
    CGColorSpaceRef    space;
    uint8_t           *pixels;
    bool               owns_pixels;
    bool               is_subimage;
    bool               backed_by_iosurface;
    float              content_headroom;
    float              avg_light_level;
    CGRect             subimage_rect;
    CGImageRef         mask_image;
    CGImageProviderRef provider;
    char               ut_type[64];
    char               prop_keys[8][64];
    CFTypeRef          prop_vals[8];
    size_t             prop_count;
} CGImageImpl;

CGImageRef   cg_image_create_rgba8(size_t width, size_t height, CGColorSpaceRef space);
CGImageImpl *cg_image_get_or_wrap(CGImageRef image);

static inline CGAffineTransform cg_affine_identity(void) {
    CGAffineTransform t = { 1.0, 0.0, 0.0, 1.0, 0.0, 0.0 };
    return t;
}

static inline CGAffineTransform cg_affine_concat(CGAffineTransform t1, CGAffineTransform t2) {
    CGAffineTransform r;
    r.a  = t1.a * t2.a + t1.b * t2.c;
    r.b  = t1.a * t2.b + t1.b * t2.d;
    r.c  = t1.c * t2.a + t1.d * t2.c;
    r.d  = t1.c * t2.b + t1.d * t2.d;
    r.tx = t1.tx * t2.a + t1.ty * t2.c + t2.tx;
    r.ty = t1.tx * t2.b + t1.ty * t2.d + t2.ty;
    return r;
}

#endif /* CG_INTERNAL_H */
