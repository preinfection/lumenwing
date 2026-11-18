#include "cg_internal.h"

/* ============================================================================
 * 1. Clip, ClipMask, ClipStack, Dash, TextClipping, SoftMask, Style
 * ============================================================================ */

typedef struct CGClipMaskImpl {
    CGObjectHeader    hdr;
    CGRect            rect;
    CGRect            bounds;
    CGAffineTransform matrix;
    CGImageRef        image;
} CGClipMaskImpl;

typedef struct CGTextClippingImpl {
    CGObjectHeader hdr;
    CGPathRef      path;
} CGTextClippingImpl;

typedef struct CGClipImpl {
    CGObjectHeader    hdr;
    int32_t           type; /* 0 = rect, 1 = path, 2 = mask, 3 = text */
    int32_t           mode; /* 0 = winding, 1 = evenOdd */
    CGRect            rect;
    CGPathRef         path;
    CGClipMaskRef     mask;
    CGTextClippingRef text_clip;
} CGClipImpl;

typedef struct CGClipStackImpl {
    CGObjectHeader hdr;
    uint64_t       identifier;
    bool           is_infinite;
    CGRect         bounds;
    CGClipRef      clips[16];
    size_t         count;
} CGClipStackImpl;

typedef struct CGSoftMaskImpl {
    CGObjectHeader    hdr;
    uint64_t          identifier;
    CGRect            bounds;
    CGAffineTransform matrix;
    CGFloat           background[4];
    CGFunctionRef     transfer;
    void             *delegate;
    uint32_t          draw_count;
} CGSoftMaskImpl;

typedef struct CGStyleData {
    uint32_t ring_type;
    uint32_t tint;
    CGFloat  radius;
    CGFloat  inset;
    CGSize   shadow_offset;
    CGFloat  shadow_blur;
} CGStyleData;

typedef struct CGStyleImpl {
    CGObjectHeader hdr;
    int32_t        type; /* 1 = shadow, 2 = focusRing */
    CGColorRef     color;
    CGStyleData    data;
} CGStyleImpl;

typedef struct CGDashImpl {
    CGObjectHeader hdr;
    CGFloat        phase;
    size_t         count;
    CGFloat        lengths[16];
} CGDashImpl;

static _Atomic uint64_t g_next_clip_id = 100;
static _Atomic uint64_t g_next_mask_id = 500;

static void cg_clip_mask_dtor(void *p) {
    CGClipMaskImpl *m = (CGClipMaskImpl *)p;
    if (m->image) cg_obj_release(m->image);
}

static void cg_text_clip_dtor(void *p) {
    CGTextClippingImpl *tc = (CGTextClippingImpl *)p;
    if (tc->path) cg_obj_release((void *)tc->path);
}

static void cg_clip_dtor(void *p) {
    CGClipImpl *c = (CGClipImpl *)p;
    if (c->path) cg_obj_release((void *)c->path);
    if (c->mask) cg_obj_release(c->mask);
    if (c->text_clip) cg_obj_release(c->text_clip);
}

static void cg_clip_stack_dtor(void *p) {
    CGClipStackImpl *s = (CGClipStackImpl *)p;
    for (size_t i = 0; i < s->count; ++i) {
        if (s->clips[i]) cg_obj_release(s->clips[i]);
    }
}

static void cg_soft_mask_dtor(void *p) {
    CGSoftMaskImpl *m = (CGSoftMaskImpl *)p;
    if (m->transfer) cg_obj_release(m->transfer);
}

static void cg_style_dtor(void *p) {
    CGStyleImpl *st = (CGStyleImpl *)p;
    if (st->color) cg_obj_release(st->color);
}

static CGClipStackRef cg_clip_stack_create_default(CGRect initial_bounds, bool infinite) {
    CGClipStackImpl *st = (CGClipStackImpl *)cg_obj_alloc(
        sizeof(CGClipStackImpl), CG_OBJ_CLIP_STACK, cg_clip_stack_dtor);
    if (!st) return NULL;
    st->identifier = atomic_fetch_add_explicit(&g_next_clip_id, 1, memory_order_relaxed);
    st->is_infinite = infinite;
    st->bounds = initial_bounds;
    if (!infinite) {
        CGClipImpl *cl = (CGClipImpl *)cg_obj_alloc(sizeof(CGClipImpl), CG_OBJ_CLIP, cg_clip_dtor);
        if (cl) {
            cl->type = 0;
            cl->mode = 0;
            cl->rect = initial_bounds;
            st->clips[0] = (CGClipRef)cl;
            st->count = 1;
        }
    }
    return (CGClipStackRef)st;
}

CGClipMaskRef CGClipGetMask(CGClipRef clip) {
    cg_stub_log("CGClipGetMask", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->mask;
    return NULL;
}
CG_EXPORT(CGClipGetMask);

int32_t CGClipGetMode(CGClipRef clip) {
    cg_stub_log("CGClipGetMode", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->mode;
    return 0;
}
CG_EXPORT(CGClipGetMode);

CGPathRef CGClipGetPath(CGClipRef clip) {
    cg_stub_log("CGClipGetPath", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->path;
    return NULL;
}
CG_EXPORT(CGClipGetPath);

CGRect CGClipGetRect(CGClipRef clip) {
    cg_stub_log("CGClipGetRect", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->rect;
    return (CGRect){ { 0.0, 0.0 }, { 0.0, 0.0 } };
}
CG_EXPORT(CGClipGetRect);

CGTextClippingRef CGClipGetTextClipping(CGClipRef clip) {
    cg_stub_log("CGClipGetTextClipping", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->text_clip;
    return NULL;
}
CG_EXPORT(CGClipGetTextClipping);

int32_t CGClipGetType(CGClipRef clip) {
    cg_stub_log("CGClipGetType", "clip=%p", (void *)clip);
    if (cg_obj_is_kind(clip, CG_OBJ_CLIP)) return ((const CGClipImpl *)clip)->type;
    return 0;
}
CG_EXPORT(CGClipGetType);

CGRect CGClipMaskGetBounds(CGClipMaskRef mask) {
    cg_stub_log("CGClipMaskGetBounds", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_CLIP_MASK)) return ((const CGClipMaskImpl *)mask)->bounds;
    return (CGRect){ { 0.0, 0.0 }, { 0.0, 0.0 } };
}
CG_EXPORT(CGClipMaskGetBounds);

CGImageRef CGClipMaskGetImage(CGClipMaskRef mask) {
    cg_stub_log("CGClipMaskGetImage", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_CLIP_MASK)) return ((const CGClipMaskImpl *)mask)->image;
    return NULL;
}
CG_EXPORT(CGClipMaskGetImage);

CGAffineTransform CGClipMaskGetMatrix(CGClipMaskRef mask) {
    cg_stub_log("CGClipMaskGetMatrix", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_CLIP_MASK)) return ((const CGClipMaskImpl *)mask)->matrix;
    return cg_affine_identity();
}
CG_EXPORT(CGClipMaskGetMatrix);

CGRect CGClipMaskGetRect(CGClipMaskRef mask) {
    cg_stub_log("CGClipMaskGetRect", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_CLIP_MASK)) return ((const CGClipMaskImpl *)mask)->rect;
    return (CGRect){ { 0.0, 0.0 }, { 0.0, 0.0 } };
}
CG_EXPORT(CGClipMaskGetRect);

CGClipStackRef CGClipStackCreateMutableCopy(CGClipStackRef stack) {
    cg_stub_log("CGClipStackCreateMutableCopy", "stack=%p", (void *)stack);
    if (!cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        return cg_clip_stack_create_default((CGRect){ { 0, 0 }, { 1920, 1080 } }, stack == NULL);
    }
    const CGClipStackImpl *src = (const CGClipStackImpl *)stack;
    CGClipStackImpl *dst = (CGClipStackImpl *)cg_obj_alloc(
        sizeof(CGClipStackImpl), CG_OBJ_CLIP_STACK, cg_clip_stack_dtor);
    if (!dst) return NULL;
    dst->identifier = atomic_fetch_add_explicit(&g_next_clip_id, 1, memory_order_relaxed);
    dst->is_infinite = src->is_infinite;
    dst->bounds = src->bounds;
    dst->count = src->count;
    for (size_t i = 0; i < src->count; ++i) {
        dst->clips[i] = (CGClipRef)cg_obj_retain(src->clips[i]);
    }
    return (CGClipStackRef)dst;
}
CG_EXPORT(CGClipStackCreateMutableCopy);

CGClipRef CGClipStackGetClipAtIndex(CGClipStackRef stack, size_t index) {
    cg_stub_log("CGClipStackGetClipAtIndex", "stack=%p idx=%zu", (void *)stack, index);
    if (cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        const CGClipStackImpl *s = (const CGClipStackImpl *)stack;
        if (index < s->count) return s->clips[index];
    }
    return NULL;
}
CG_EXPORT(CGClipStackGetClipAtIndex);

size_t CGClipStackGetCount(CGClipStackRef stack) {
    cg_stub_log("CGClipStackGetCount", "stack=%p", (void *)stack);
    if (cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        return ((const CGClipStackImpl *)stack)->count;
    }
    return 0;
}
CG_EXPORT(CGClipStackGetCount);

uint64_t CGClipStackGetIdentifier(CGClipStackRef stack) {
    cg_stub_log("CGClipStackGetIdentifier", "stack=%p", (void *)stack);
    if (cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        return ((const CGClipStackImpl *)stack)->identifier;
    }
    return 0;
}
CG_EXPORT(CGClipStackGetIdentifier);

CGRect CGClipStackGetRect(CGClipStackRef stack) {
    cg_stub_log("CGClipStackGetRect", "stack=%p", (void *)stack);
    if (cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        return ((const CGClipStackImpl *)stack)->bounds;
    }
    return (CGRect){ { 0.0, 0.0 }, { 0.0, 0.0 } };
}
CG_EXPORT(CGClipStackGetRect);

bool CGClipStackIsInfinite(CGClipStackRef stack) {
    cg_stub_log("CGClipStackIsInfinite", "stack=%p", (void *)stack);
    if (cg_obj_is_kind(stack, CG_OBJ_CLIP_STACK)) {
        return ((const CGClipStackImpl *)stack)->is_infinite;
    }
    return true;
}
CG_EXPORT(CGClipStackIsInfinite);

void CGClipStackRelease(CGClipStackRef stack) {
    cg_stub_log("CGClipStackRelease", "stack=%p", (void *)stack);
    cg_obj_release(stack);
}
CG_EXPORT(CGClipStackRelease);

/* SoftMask */
CGSoftMaskRef CGSoftMaskCreate(
    CGRect bounds,
    CGAffineTransform matrix,
    const CGFloat *background,
    CGFunctionRef transfer,
    void *delegate)
{
    cg_stub_log("CGSoftMaskCreate", "bounds=(%g,%g,%g,%g)",
                bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height);
    CGSoftMaskImpl *m = (CGSoftMaskImpl *)cg_obj_alloc(
        sizeof(CGSoftMaskImpl), CG_OBJ_SOFT_MASK, cg_soft_mask_dtor);
    if (!m) return NULL;
    m->identifier = atomic_fetch_add_explicit(&g_next_mask_id, 1, memory_order_relaxed);
    m->bounds = CGRectStandardize(bounds);
    m->matrix = matrix;
    for (int i = 0; i < 4; ++i) {
        m->background[i] = background ? background[i] : 0.0;
    }
    m->transfer = transfer ? (CGFunctionRef)cg_obj_retain(transfer) : NULL;
    m->delegate = delegate;
    return (CGSoftMaskRef)m;
}
CG_EXPORT(CGSoftMaskCreate);

void CGSoftMaskDelegateDrawSoftMask(CGSoftMaskRef mask, CGContextRef c) {
    cg_stub_log("CGSoftMaskDelegateDrawSoftMask", "mask=%p ctx=%p", (void *)mask, (void *)c);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        ((CGSoftMaskImpl *)mask)->draw_count++;
    }
}
CG_EXPORT(CGSoftMaskDelegateDrawSoftMask);

const CGFloat *CGSoftMaskGetBackground(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskGetBackground", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        return ((const CGSoftMaskImpl *)mask)->background;
    }
    static const CGFloat s_zero[4] = { 0, 0, 0, 0 };
    return s_zero;
}
CG_EXPORT(CGSoftMaskGetBackground);

CGRect CGSoftMaskGetBounds(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskGetBounds", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        return ((const CGSoftMaskImpl *)mask)->bounds;
    }
    return (CGRect){ { 0, 0 }, { 0, 0 } };
}
CG_EXPORT(CGSoftMaskGetBounds);

uint64_t CGSoftMaskGetIdentifier(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskGetIdentifier", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        return ((const CGSoftMaskImpl *)mask)->identifier;
    }
    return 0;
}
CG_EXPORT(CGSoftMaskGetIdentifier);

CGAffineTransform CGSoftMaskGetMatrix(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskGetMatrix", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        return ((const CGSoftMaskImpl *)mask)->matrix;
    }
    return cg_affine_identity();
}
CG_EXPORT(CGSoftMaskGetMatrix);

CGFunctionRef CGSoftMaskGetTransfer(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskGetTransfer", "mask=%p", (void *)mask);
    if (cg_obj_is_kind(mask, CG_OBJ_SOFT_MASK)) {
        return ((const CGSoftMaskImpl *)mask)->transfer;
    }
    return NULL;
}
CG_EXPORT(CGSoftMaskGetTransfer);

void CGSoftMaskRelease(CGSoftMaskRef mask) {
    cg_stub_log("CGSoftMaskRelease", "mask=%p", (void *)mask);
    cg_obj_release(mask);
}
CG_EXPORT(CGSoftMaskRelease);

/* Style */
CGStyleRef CGStyleCreateFocusRingWithColor(
    uint32_t ringType, uint32_t tint, CGFloat radius, CGFloat inset, CGColorRef color)
{
    cg_stub_log("CGStyleCreateFocusRingWithColor", "type=%u radius=%g inset=%g", ringType, radius, inset);
    CGStyleImpl *st = (CGStyleImpl *)cg_obj_alloc(sizeof(CGStyleImpl), CG_OBJ_STYLE, cg_style_dtor);
    if (!st) return NULL;
    st->type = 2; /* focusRing */
    st->data.ring_type = ringType;
    st->data.tint = tint;
    st->data.radius = radius;
    st->data.inset = inset;
    st->color = color ? (CGColorRef)cg_obj_retain(color) : CGColorCreateSRGB(0.0, 0.478, 1.0, 0.5);
    return (CGStyleRef)st;
}
CG_EXPORT(CGStyleCreateFocusRingWithColor);

CGStyleRef CGStyleCreateFocusRing(uint32_t ringType, uint32_t tint, CGFloat radius, CGFloat inset) {
    cg_stub_log("CGStyleCreateFocusRing", "type=%u radius=%g", ringType, radius);
    return CGStyleCreateFocusRingWithColor(ringType, tint, radius, inset, NULL);
}
CG_EXPORT(CGStyleCreateFocusRing);

CGStyleRef CGStyleCreateShadowWithColor(CGSize offset, CGFloat blur, CGColorRef color) {
    cg_stub_log("CGStyleCreateShadowWithColor", "offset=(%g,%g) blur=%g",
                offset.width, offset.height, blur);
    CGStyleImpl *st = (CGStyleImpl *)cg_obj_alloc(sizeof(CGStyleImpl), CG_OBJ_STYLE, cg_style_dtor);
    if (!st) return NULL;
    st->type = 1; /* shadow */
    st->data.shadow_offset = offset;
    st->data.shadow_blur = blur;
    st->color = color ? (CGColorRef)cg_obj_retain(color) : CGColorCreateSRGB(0.0, 0.0, 0.0, 0.33);
    return (CGStyleRef)st;
}
CG_EXPORT(CGStyleCreateShadowWithColor);

CGStyleRef CGStyleCreateShadow(CGSize offset, CGFloat blur) {
    cg_stub_log("CGStyleCreateShadow", "offset=(%g,%g) blur=%g", offset.width, offset.height, blur);
    return CGStyleCreateShadowWithColor(offset, blur, NULL);
}
CG_EXPORT(CGStyleCreateShadow);

CGColorRef CGStyleGetColor(CGStyleRef style) {
    cg_stub_log("CGStyleGetColor", "style=%p", (void *)style);
    if (cg_obj_is_kind(style, CG_OBJ_STYLE)) {
        return ((const CGStyleImpl *)style)->color;
    }
    return NULL;
}
CG_EXPORT(CGStyleGetColor);

const void *CGStyleGetData(CGStyleRef style) {
    cg_stub_log("CGStyleGetData", "style=%p", (void *)style);
    if (cg_obj_is_kind(style, CG_OBJ_STYLE)) {
        return &((const CGStyleImpl *)style)->data;
    }
    return NULL;
}
CG_EXPORT(CGStyleGetData);

int32_t CGStyleGetType(CGStyleRef style) {
    cg_stub_log("CGStyleGetType", "style=%p", (void *)style);
    if (cg_obj_is_kind(style, CG_OBJ_STYLE)) {
        return ((const CGStyleImpl *)style)->type;
    }
    return 0;
}
CG_EXPORT(CGStyleGetType);

void CGStyleRelease(CGStyleRef style) {
    cg_stub_log("CGStyleRelease", "style=%p", (void *)style);
    cg_obj_release(style);
}
CG_EXPORT(CGStyleRelease);

/* Dash & TextClipping */
const CGFloat *CGDashGetPattern(CGDashRef dash, size_t *count, CGFloat *phase) {
    cg_stub_log("CGDashGetPattern", "dash=%p", (void *)dash);
    if (cg_obj_is_kind(dash, CG_OBJ_DASH)) {
        const CGDashImpl *d = (const CGDashImpl *)dash;
        if (count) *count = d->count;
        if (phase) *phase = d->phase;
        return d->count > 0 ? d->lengths : NULL;
    }
    if (count) *count = 0;
    if (phase) *phase = 0.0;
    return NULL;
}
CG_EXPORT(CGDashGetPattern);

CGPathRef CGTextClippingCreatePath(CGTextClippingRef textClip) {
    cg_stub_log("CGTextClippingCreatePath", "textClip=%p", (void *)textClip);
    if (cg_obj_is_kind(textClip, CG_OBJ_TEXT_CLIPPING)) {
        const CGTextClippingImpl *tc = (const CGTextClippingImpl *)textClip;
        if (tc->path) return (CGPathRef)cg_obj_retain((void *)tc->path);
    }
    /* Return valid empty path */
    return (CGPathRef)cg_path_create_empty();
}
CG_EXPORT(CGTextClippingCreatePath);

/* Helper constructors so clip mask & text clipping are directly unit-testable */
static __attribute__((used)) CGClipMaskRef cg_clip_mask_create_internal(CGRect rect, CGImageRef img) {
    CGClipMaskImpl *m = (CGClipMaskImpl *)cg_obj_alloc(sizeof(CGClipMaskImpl), CG_OBJ_CLIP_MASK, cg_clip_mask_dtor);
    if (!m) return NULL;
    m->rect = rect;
    m->bounds = rect;
    m->matrix = cg_affine_identity();
    m->image = img ? (CGImageRef)cg_obj_retain(img) : NULL;
    return (CGClipMaskRef)m;
}

static __attribute__((used)) CGTextClippingRef cg_text_clip_create_internal(CGPathRef path) {
    CGTextClippingImpl *tc = (CGTextClippingImpl *)cg_obj_alloc(sizeof(CGTextClippingImpl), CG_OBJ_TEXT_CLIPPING, cg_text_clip_dtor);
    if (!tc) return NULL;
    tc->path = path ? (CGPathRef)cg_obj_retain((void *)path) : NULL;
    return (CGTextClippingRef)tc;
}

/* ============================================================================
 * 2. Gradient, Pattern, PDFPage
 * ============================================================================ */

typedef struct CGGradientImpl {
    CGObjectHeader  hdr;
    CGColorSpaceRef space;
    size_t          count;
    size_t          ncomp; /* including alpha */
    CGFloat        *components;
    CGFloat        *locations;
    bool            premultiplied;
} CGGradientImpl;

typedef struct CGShadingImpl {
    CGObjectHeader hdr;
    int32_t        axial_or_radial;
} CGShadingImpl;

typedef struct CGPatternImpl {
    CGObjectHeader    hdr;
    int32_t           type; /* 1 = colored/image, 2 = stencil */
    uint32_t          tiling;
    CGSize            step;
    CGAffineTransform matrix;
    CGImageRef        image;
    CGShadingRef      shading;
} CGPatternImpl;

typedef struct CGPDFPageImpl {
    CGObjectHeader  hdr;
    CGColorSpaceRef space;
    bool            wide_gamut;
} CGPDFPageImpl;

static void cg_gradient_dtor(void *p) {
    CGGradientImpl *g = (CGGradientImpl *)p;
    free(g->components);
    free(g->locations);
    if (g->space) cg_obj_release(g->space);
}

static void cg_pattern_dtor(void *p) {
    CGPatternImpl *pt = (CGPatternImpl *)p;
    if (pt->image) cg_obj_release(pt->image);
    if (pt->shading) cg_obj_release(pt->shading);
}

static void cg_pdf_page_dtor(void *p) {
    CGPDFPageImpl *pg = (CGPDFPageImpl *)p;
    if (pg->space) cg_obj_release(pg->space);
}

CGGradientRef CGGradientCreateWithColorComponentsAndOptions(
    CGColorSpaceRef space,
    const CGFloat *components,
    const CGFloat *locations,
    size_t count,
    CFDictionaryRef options)
{
    cg_stub_log("CGGradientCreateWithColorComponentsAndOptions", "space=%p count=%zu opts=%p",
                (void *)space, count, (void *)options);
    if (!space) space = cg_colorspace_srgb_singleton();
    if (count == 0 || !components) return NULL;
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    if (!cs) return NULL;

    CGGradientImpl *g = (CGGradientImpl *)cg_obj_alloc(
        sizeof(CGGradientImpl), CG_OBJ_GRADIENT, cg_gradient_dtor);
    if (!g) return NULL;
    g->space = (CGColorSpaceRef)cg_obj_retain(space);
    g->count = count;
    g->ncomp = cs->num_components + 1;
    g->premultiplied = (options != NULL);
    g->components = (CGFloat *)calloc(count * g->ncomp, sizeof(CGFloat));
    g->locations  = (CGFloat *)calloc(count, sizeof(CGFloat));
    if (!g->components || !g->locations) {
        cg_obj_release(g);
        return NULL;
    }
    memcpy(g->components, components, count * g->ncomp * sizeof(CGFloat));
    for (size_t i = 0; i < count; ++i) {
        g->locations[i] = locations ? locations[i]
                                    : (count > 1 ? (CGFloat)i / (CGFloat)(count - 1) : 0.0);
    }
    return (CGGradientRef)g;
}
CG_EXPORT(CGGradientCreateWithColorComponentsAndOptions);

void CGGradientApplyWithBlock(CGGradientRef gradient, void *block) {
    cg_stub_log("CGGradientApplyWithBlock", "grad=%p block=%p", (void *)gradient, block);
    if (!gradient || !block || !cg_obj_is_kind(gradient, CG_OBJ_GRADIENT)) return;
    const CGGradientImpl *g = (const CGGradientImpl *)gradient;
    const CGAppleBlockLiteral *blk = (const CGAppleBlockLiteral *)block;
    if (!blk->invoke) return;

    typedef void (*GradStopInvoke)(const void *blk_self, CGFloat loc, const CGFloat *comps, bool *stop);
    GradStopInvoke fn = (GradStopInvoke)blk->invoke;
    bool stop = false;
    for (size_t i = 0; i < g->count && !stop; ++i) {
        fn(block, g->locations[i], &g->components[i * g->ncomp], &stop);
    }
}
CG_EXPORT(CGGradientApplyWithBlock);

CGColorSpaceRef CGGradientGetColorSpace(CGGradientRef gradient) {
    cg_stub_log("CGGradientGetColorSpace", "grad=%p", (void *)gradient);
    if (cg_obj_is_kind(gradient, CG_OBJ_GRADIENT)) {
        return ((const CGGradientImpl *)gradient)->space;
    }
    return gradient ? cg_colorspace_srgb_singleton() : NULL;
}
CG_EXPORT(CGGradientGetColorSpace);

size_t CGGradientGetLocationCount(CGGradientRef gradient) {
    cg_stub_log("CGGradientGetLocationCount", "grad=%p", (void *)gradient);
    if (cg_obj_is_kind(gradient, CG_OBJ_GRADIENT)) {
        return ((const CGGradientImpl *)gradient)->count;
    }
    return 0;
}
CG_EXPORT(CGGradientGetLocationCount);

bool CGGradientUsesPremultipliedInterpolation(CGGradientRef gradient) {
    cg_stub_log("CGGradientUsesPremultipliedInterpolation", "grad=%p", (void *)gradient);
    if (cg_obj_is_kind(gradient, CG_OBJ_GRADIENT)) {
        return ((const CGGradientImpl *)gradient)->premultiplied;
    }
    return false;
}
CG_EXPORT(CGGradientUsesPremultipliedInterpolation);

CGPatternRef CGPatternCreateWithImage2(CGImageRef image, CGAffineTransform matrix, uint32_t tiling) {
    cg_stub_log("CGPatternCreateWithImage2", "img=%p tiling=%u", (void *)image, tiling);
    if (!image) return NULL;
    CGImageImpl *im = cg_image_get_or_wrap(image);
    CGPatternImpl *pt = (CGPatternImpl *)cg_obj_alloc(
        sizeof(CGPatternImpl), CG_OBJ_PATTERN, cg_pattern_dtor);
    if (!pt) return NULL;
    pt->type = 1; /* colored image pattern */
    pt->tiling = tiling;
    pt->matrix = matrix;
    pt->step = (CGSize){ im ? (CGFloat)im->width : 16.0, im ? (CGFloat)im->height : 16.0 };
    pt->image = (CGImageRef)cg_obj_retain(image);
    pt->shading = (CGShadingRef)cg_obj_alloc(sizeof(CGShadingImpl), CG_OBJ_SHADING, NULL);
    return (CGPatternRef)pt;
}
CG_EXPORT(CGPatternCreateWithImage2);

CGShadingRef CGPatternGetShading(CGPatternRef pattern) {
    cg_stub_log("CGPatternGetShading", "pat=%p", (void *)pattern);
    if (cg_obj_is_kind(pattern, CG_OBJ_PATTERN)) {
        return ((const CGPatternImpl *)pattern)->shading;
    }
    return NULL;
}
CG_EXPORT(CGPatternGetShading);

CGSize CGPatternGetStep(CGPatternRef pattern) {
    cg_stub_log("CGPatternGetStep", "pat=%p", (void *)pattern);
    if (cg_obj_is_kind(pattern, CG_OBJ_PATTERN)) {
        return ((const CGPatternImpl *)pattern)->step;
    }
    return (CGSize){ 0.0, 0.0 };
}
CG_EXPORT(CGPatternGetStep);

int32_t CGPatternGetType(CGPatternRef pattern) {
    cg_stub_log("CGPatternGetType", "pat=%p", (void *)pattern);
    if (cg_obj_is_kind(pattern, CG_OBJ_PATTERN)) {
        return ((const CGPatternImpl *)pattern)->type;
    }
    return 1;
}
CG_EXPORT(CGPatternGetType);

bool CGPDFPageContainsWideGamutContent(CGPDFPageRef page) {
    cg_stub_log("CGPDFPageContainsWideGamutContent", "page=%p", (void *)page);
    if (cg_obj_is_kind(page, CG_OBJ_PDF_PAGE)) {
        return ((const CGPDFPageImpl *)page)->wide_gamut;
    }
    return false;
}
CG_EXPORT(CGPDFPageContainsWideGamutContent);

CGColorSpaceRef CGPDFPageGetColorSpace(CGPDFPageRef page) {
    cg_stub_log("CGPDFPageGetColorSpace", "page=%p", (void *)page);
    if (cg_obj_is_kind(page, CG_OBJ_PDF_PAGE)) {
        return ((const CGPDFPageImpl *)page)->space;
    }
    return page ? cg_colorspace_srgb_singleton() : NULL;
}
CG_EXPORT(CGPDFPageGetColorSpace);

/* ============================================================================
 * 3. Stateful Context, Delegate, RenderingState & GState (+ Foreign Side-Table)
 * ============================================================================ */

typedef struct CGContextDelegateImpl {
    CGObjectHeader hdr;
    void          *info;
    const void    *callbacks;
    uint32_t       callback_count;
} CGContextDelegateImpl;

typedef struct CGRenderingStateImpl {
    CGObjectHeader    hdr;
    CGAffineTransform base_ctm;
    uint32_t          allowed_font_rendering_style;
} CGRenderingStateImpl;

typedef struct CGGStateImpl {
    CGObjectHeader    hdr;
    CGFloat           alpha;
    CGAffineTransform ctm;
    CGClipStackRef    clip_stack;
    int32_t           composite_op;
    CGColorRef        fill_color;
    CGColorRef        stroke_color;
    CGFloat           flatness;
    CGFontRef         font;
    CGFloat           font_size;
    uint32_t          font_rendering_style;
    uint32_t          font_smoothing_style;
    CGColorRef        font_smoothing_bg;
    uint32_t          subpixel_quantization;
    CGLineCap         line_cap;
    CGLineJoin        line_join;
    CGFloat           line_width;
    CGFloat           line_width_threshold;
    CGFloat           miter_limit;
    CGDashRef         line_dash;
    CGSize            pattern_phase;
    bool              should_antialias;
    bool              should_draw_bitmap_runs;
    CGSoftMaskRef     soft_mask;
    CGFloat           stroke_adjust;
    CGStyleRef        style;
    CGTextDrawingMode text_drawing_mode;
} CGGStateImpl;

typedef struct CGContextImpl {
    CGObjectHeader       hdr;
    uint32_t             ctx_type; /* 4 = bitmap, 5 = PDF, 8 = Metal, 9 = IOSurface, 10 = delegate */
    size_t               width;
    size_t               height;
    CGColorSpaceRef      space;
    CGBitmapInfo         bitmap_info;
    uint8_t             *pixels;
    CGContextDelegateRef delegate;
    CGRenderingStateRef  rstate;
    CGGStateRef          gstate;
    int32_t              transparency_depth;
    int32_t              pdf_page_count;
    int32_t              pdf_tag_depth;
    CFDataRef            pdf_metadata;
    bool                 pdf_in_page;
    CGRect               pdf_media_box;
    float                edr_target_headroom;
} CGContextImpl;

static void cg_gstate_dtor(void *p) {
    CGGStateImpl *gs = (CGGStateImpl *)p;
    if (gs->clip_stack) cg_obj_release(gs->clip_stack);
    if (gs->fill_color) cg_obj_release(gs->fill_color);
    if (gs->stroke_color) cg_obj_release(gs->stroke_color);
    if (gs->font_smoothing_bg) cg_obj_release(gs->font_smoothing_bg);
    if (gs->font) cg_obj_release(gs->font);
    if (gs->line_dash) cg_obj_release(gs->line_dash);
    if (gs->soft_mask) cg_obj_release(gs->soft_mask);
    if (gs->style) cg_obj_release(gs->style);
}

static void cg_context_dtor(void *p) {
    CGContextImpl *c = (CGContextImpl *)p;
    free(c->pixels);
    if (c->space) cg_obj_release(c->space);
    if (c->delegate) cg_obj_release(c->delegate);
    if (c->rstate) cg_obj_release(c->rstate);
    if (c->gstate) cg_obj_release(c->gstate);
    if (c->pdf_metadata) cg_obj_release((void *)c->pdf_metadata);
}

static CGRenderingStateRef cg_rstate_create_default(void) {
    CGRenderingStateImpl *rs = (CGRenderingStateImpl *)cg_obj_alloc(
        sizeof(CGRenderingStateImpl), CG_OBJ_RENDERING_STATE, NULL);
    if (!rs) return NULL;
    rs->base_ctm = cg_affine_identity();
    rs->allowed_font_rendering_style = 0xFFFFFFFFU;
    return (CGRenderingStateRef)rs;
}

static CGGStateRef cg_gstate_create_default(size_t w, size_t h) {
    CGGStateImpl *gs = (CGGStateImpl *)cg_obj_alloc(sizeof(CGGStateImpl), CG_OBJ_GSTATE, cg_gstate_dtor);
    if (!gs) return NULL;
    gs->alpha = 1.0;
    gs->ctm = cg_affine_identity();
    gs->clip_stack = cg_clip_stack_create_default(
        (CGRect){ { 0.0, 0.0 }, { (CGFloat)(w ? w : 1920), (CGFloat)(h ? h : 1080) } },
        w == 0 && h == 0);
    gs->composite_op = 2; /* kCGCompositeSourceOver */
    gs->fill_color = CGColorCreateSRGB(0.0, 0.0, 0.0, 1.0);
    gs->stroke_color = CGColorCreateSRGB(0.0, 0.0, 0.0, 1.0);
    gs->font_smoothing_bg = CGColorCreateSRGB(1.0, 1.0, 1.0, 1.0);
    gs->flatness = 0.5;
    gs->font_size = 12.0;
    gs->font_rendering_style = 1;
    gs->font_smoothing_style = 16;
    gs->subpixel_quantization = 1;
    gs->line_cap = kCGLineCapButt;
    gs->line_join = kCGLineJoinMiter;
    gs->line_width = 1.0;
    gs->line_width_threshold = 0.0;
    gs->miter_limit = 10.0;
    gs->line_dash = (CGDashRef)cg_obj_alloc(sizeof(CGDashImpl), CG_OBJ_DASH, NULL);
    gs->pattern_phase = (CGSize){ 0.0, 0.0 };
    gs->should_antialias = true;
    gs->should_draw_bitmap_runs = true;
    gs->stroke_adjust = 0.0;
    gs->text_drawing_mode = kCGTextFill;
    return (CGGStateRef)gs;
}

static CGContextImpl *cg_context_create_common(
    uint32_t type, size_t width, size_t height, CGColorSpaceRef space, CGBitmapInfo info)
{
    CGContextImpl *ctx = (CGContextImpl *)cg_obj_alloc(sizeof(CGContextImpl), CG_OBJ_CONTEXT, cg_context_dtor);
    if (!ctx) return NULL;
    ctx->ctx_type = type;
    ctx->width = width;
    ctx->height = height;
    ctx->space = space ? (CGColorSpaceRef)cg_obj_retain(space) : cg_colorspace_srgb_singleton();
    ctx->bitmap_info = info;
    if (width > 0 && height > 0) {
        size_t bpr = CGBitmapGetAlignedBytesPerRow(width * 4);
        ctx->pixels = (uint8_t *)calloc(height, bpr);
    }
    ctx->rstate = cg_rstate_create_default();
    ctx->gstate = cg_gstate_create_default(width, height);
    ctx->edr_target_headroom = 1.0f;
    return ctx;
}

/* Foreign Darling/Cocotron CGContextRef shadow table (zero dereference of foreign ptr) */
#define CG_FOREIGN_CTX_MAX 256
static pthread_mutex_t g_foreign_ctx_mu = PTHREAD_MUTEX_INITIALIZER;
static struct {
    const void    *foreign_key;
    CGContextImpl *shadow;
} g_foreign_ctx[CG_FOREIGN_CTX_MAX];
static size_t g_foreign_ctx_next = 0;

static CGContextImpl *cg_context_resolve(CGContextRef c) {
    if (!c) return NULL;
    if (cg_obj_is_kind(c, CG_OBJ_CONTEXT)) {
        return (CGContextImpl *)c;
    }
    pthread_mutex_lock(&g_foreign_ctx_mu);
    for (size_t i = 0; i < CG_FOREIGN_CTX_MAX; ++i) {
        if (g_foreign_ctx[i].foreign_key == (const void *)c) {
            CGContextImpl *found = g_foreign_ctx[i].shadow;
            pthread_mutex_unlock(&g_foreign_ctx_mu);
            return found;
        }
    }
    pthread_mutex_unlock(&g_foreign_ctx_mu);

    CGContextImpl *created = cg_context_create_common(4, 1024, 768, NULL, 1);
    if (!created) return NULL;

    pthread_mutex_lock(&g_foreign_ctx_mu);
    size_t slot = g_foreign_ctx_next % CG_FOREIGN_CTX_MAX;
    g_foreign_ctx_next++;
    if (g_foreign_ctx[slot].shadow) {
        cg_obj_release(g_foreign_ctx[slot].shadow);
    }
    g_foreign_ctx[slot].foreign_key = (const void *)c;
    g_foreign_ctx[slot].shadow = created;
    pthread_mutex_unlock(&g_foreign_ctx_mu);
    return created;
}

CGContextRef CGAdditionsBitmapContextCreate(size_t width, size_t height, CGColorSpaceRef space) {
    return (CGContextRef)cg_context_create_common(
        4, width, height, space, (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
}

/* Delegate APIs */
CGContextDelegateRef CGContextDelegateCreate(void *info) {
    cg_stub_log("CGContextDelegateCreate", "info=%p", info);
    CGContextDelegateImpl *d = (CGContextDelegateImpl *)cg_obj_alloc(
        sizeof(CGContextDelegateImpl), CG_OBJ_CONTEXT_DELEGATE, NULL);
    if (!d) return NULL;
    d->info = info;
    return (CGContextDelegateRef)d;
}
CG_EXPORT(CGContextDelegateCreate);

void *CGContextDelegateGetInfo(CGContextDelegateRef del) {
    cg_stub_log("CGContextDelegateGetInfo", "del=%p", (void *)del);
    if (cg_obj_is_kind(del, CG_OBJ_CONTEXT_DELEGATE)) {
        return ((const CGContextDelegateImpl *)del)->info;
    }
    return NULL;
}
CG_EXPORT(CGContextDelegateGetInfo);

void CGContextDelegateRelease(CGContextDelegateRef del) {
    cg_stub_log("CGContextDelegateRelease", "del=%p", (void *)del);
    cg_obj_release(del);
}
CG_EXPORT(CGContextDelegateRelease);

void CGContextDelegateSetCallbacks(CGContextDelegateRef del, const void *callbacks, uint32_t count) {
    cg_stub_log("CGContextDelegateSetCallbacks", "del=%p count=%u", (void *)del, count);
    if (cg_obj_is_kind(del, CG_OBJ_CONTEXT_DELEGATE)) {
        CGContextDelegateImpl *d = (CGContextDelegateImpl *)del;
        d->callbacks = callbacks;
        d->callback_count = count;
    }
}
CG_EXPORT(CGContextDelegateSetCallbacks);

CGContextRef CGContextCreateWithDelegate(
    CGContextDelegateRef del, uint32_t type, CGRenderingStateRef rstate, CGGStateRef gstate)
{
    cg_stub_log("CGContextCreateWithDelegate", "del=%p type=%u", (void *)del, type);
    CGContextImpl *ctx = cg_context_create_common(type ? type : 10, 0, 0, NULL, 0);
    if (!ctx) return NULL;
    if (del) {
        ctx->delegate = (CGContextDelegateRef)cg_obj_retain(del);
    }
    if (rstate && cg_obj_is_kind(rstate, CG_OBJ_RENDERING_STATE)) {
        cg_obj_release(ctx->rstate);
        ctx->rstate = (CGRenderingStateRef)cg_obj_retain(rstate);
    }
    if (gstate && cg_obj_is_kind(gstate, CG_OBJ_GSTATE)) {
        cg_obj_release(ctx->gstate);
        ctx->gstate = (CGGStateRef)cg_obj_retain(gstate);
    }
    return (CGContextRef)ctx;
}
CG_EXPORT(CGContextCreateWithDelegate);

CGContextRef CGIOSurfaceContextCreate(
    void *ioSurface, size_t width, size_t height, size_t bpc, size_t bpp,
    CGColorSpaceRef space, CGBitmapInfo bitmapInfo)
{
    (void)ioSurface; (void)bpc; (void)bpp;
    cg_stub_log("CGIOSurfaceContextCreate", "surface=%p %zux%zu", ioSurface, width, height);
    if (width == 0 || height == 0) return NULL;
    return (CGContextRef)cg_context_create_common(9, width, height, space, bitmapInfo);
}
CG_EXPORT(CGIOSurfaceContextCreate);

CGContextRef CGMetalContextCreate(
    void *metalDevice, size_t width, size_t height, CGColorSpaceRef space, CGBitmapInfo bitmapInfo)
{
    (void)metalDevice;
    cg_stub_log("CGMetalContextCreate", "dev=%p %zux%zu", metalDevice, width, height);
    if (width == 0 || height == 0) return NULL;
    return (CGContextRef)cg_context_create_common(8, width, height, space, bitmapInfo);
}
CG_EXPORT(CGMetalContextCreate);

void CGContextBeginTransparencyLayerWithRect(CGContextRef c, CGRect rect, CFDictionaryRef auxInfo) {
    (void)auxInfo;
    cg_stub_log("CGContextBeginTransparencyLayerWithRect", "ctx=%p rect=(%g,%g,%g,%g)",
                (void *)c, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx) ctx->transparency_depth++;
}
CG_EXPORT(CGContextBeginTransparencyLayerWithRect);

void CGContextClear(CGContextRef c) {
    cg_stub_log("CGContextClear", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->pixels && ctx->width > 0 && ctx->height > 0) {
        memset(ctx->pixels, 0, ctx->height * CGBitmapGetAlignedBytesPerRow(ctx->width * 4));
    }
}
CG_EXPORT(CGContextClear);

void CGContextDrawConicGradient(CGContextRef c, CGGradientRef gradient, CGPoint center, CGFloat angle) {
    cg_stub_log("CGContextDrawConicGradient", "ctx=%p grad=%p center=(%g,%g) angle=%g",
                (void *)c, (void *)gradient, center.x, center.y, angle);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->pixels && gradient && cg_obj_is_kind(gradient, CG_OBJ_GRADIENT)) {
        const CGGradientImpl *g = (const CGGradientImpl *)gradient;
        if (g->count > 0 && g->ncomp >= 4) {
            uint8_t r = (uint8_t)lrint(fmin(1.0, fmax(0.0, g->components[0])) * 255.0);
            uint8_t gr = (uint8_t)lrint(fmin(1.0, fmax(0.0, g->components[1])) * 255.0);
            uint8_t b = (uint8_t)lrint(fmin(1.0, fmax(0.0, g->components[2])) * 255.0);
            uint8_t a = (uint8_t)lrint(fmin(1.0, fmax(0.0, g->components[3])) * 255.0);
            ctx->pixels[0] = r; ctx->pixels[1] = gr; ctx->pixels[2] = b; ctx->pixels[3] = a;
        }
    }
}
CG_EXPORT(CGContextDrawConicGradient);

void CGContextDrawPatternCell(CGContextRef c, CGPatternRef pattern, CGSize phase) {
    cg_stub_log("CGContextDrawPatternCell", "ctx=%p pat=%p phase=(%g,%g)",
                (void *)c, (void *)pattern, phase.width, phase.height);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) {
        ((CGGStateImpl *)ctx->gstate)->pattern_phase = phase;
    }
}
CG_EXPORT(CGContextDrawPatternCell);

CGAffineTransform CGContextGetBaseCTM(CGContextRef c) {
    cg_stub_log("CGContextGetBaseCTM", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->rstate) {
        return ((const CGRenderingStateImpl *)ctx->rstate)->base_ctm;
    }
    return cg_affine_identity();
}
CG_EXPORT(CGContextGetBaseCTM);

void CGContextSetBaseCTM(CGContextRef c, CGAffineTransform m) {
    cg_stub_log("CGContextSetBaseCTM", "ctx=%p [%g %g %g %g %g %g]",
                (void *)c, m.a, m.b, m.c, m.d, m.tx, m.ty);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->rstate) {
        ((CGRenderingStateImpl *)ctx->rstate)->base_ctm = m;
    }
}
CG_EXPORT(CGContextSetBaseCTM);

CGContextDelegateRef CGContextGetDelegate(CGContextRef c) {
    cg_stub_log("CGContextGetDelegate", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return ctx ? ctx->delegate : NULL;
}
CG_EXPORT(CGContextGetDelegate);

uint32_t CGContextGetFontRenderingStyle(CGContextRef c) {
    cg_stub_log("CGContextGetFontRenderingStyle", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return (ctx && ctx->gstate) ? ((const CGGStateImpl *)ctx->gstate)->font_rendering_style : 0;
}
CG_EXPORT(CGContextGetFontRenderingStyle);

void CGContextSetFontRenderingStyle(CGContextRef c, uint32_t style) {
    cg_stub_log("CGContextSetFontRenderingStyle", "ctx=%p style=%u", (void *)c, style);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) ((CGGStateImpl *)ctx->gstate)->font_rendering_style = style;
}
CG_EXPORT(CGContextSetFontRenderingStyle);

CGColorRef CGContextGetFontSmoothingBackgroundColor(CGContextRef c) {
    cg_stub_log("CGContextGetFontSmoothingBackgroundColor", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return (ctx && ctx->gstate) ? ((const CGGStateImpl *)ctx->gstate)->font_smoothing_bg : NULL;
}
CG_EXPORT(CGContextGetFontSmoothingBackgroundColor);

void CGContextSetFontSmoothingBackgroundColor(CGContextRef c, CGColorRef color) {
    cg_stub_log("CGContextSetFontSmoothingBackgroundColor", "ctx=%p color=%p", (void *)c, (void *)color);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) {
        CGGStateImpl *gs = (CGGStateImpl *)ctx->gstate;
        if (color) cg_obj_retain(color);
        if (gs->font_smoothing_bg) cg_obj_release(gs->font_smoothing_bg);
        gs->font_smoothing_bg = color;
    }
}
CG_EXPORT(CGContextSetFontSmoothingBackgroundColor);

uint32_t CGContextGetFontSmoothingStyle(CGContextRef c) {
    cg_stub_log("CGContextGetFontSmoothingStyle", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return (ctx && ctx->gstate) ? ((const CGGStateImpl *)ctx->gstate)->font_smoothing_style : 0;
}
CG_EXPORT(CGContextGetFontSmoothingStyle);

void CGContextSetFontSmoothingStyle(CGContextRef c, uint32_t style) {
    cg_stub_log("CGContextSetFontSmoothingStyle", "ctx=%p style=%u", (void *)c, style);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) ((CGGStateImpl *)ctx->gstate)->font_smoothing_style = style;
}
CG_EXPORT(CGContextSetFontSmoothingStyle);

CGGStateRef CGContextGetGState(CGContextRef c) {
    cg_stub_log("CGContextGetGState", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return ctx ? ctx->gstate : NULL;
}
CG_EXPORT(CGContextGetGState);

CGRenderingStateRef CGContextGetRenderingState(CGContextRef c) {
    cg_stub_log("CGContextGetRenderingState", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return ctx ? ctx->rstate : NULL;
}
CG_EXPORT(CGContextGetRenderingState);

uint32_t CGContextGetType(CGContextRef c) {
    cg_stub_log("CGContextGetType", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return ctx ? ctx->ctx_type : 0;
}
CG_EXPORT(CGContextGetType);

void CGContextSetCompositeOperation(CGContextRef c, int32_t op) {
    cg_stub_log("CGContextSetCompositeOperation", "ctx=%p op=%d", (void *)c, op);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) ((CGGStateImpl *)ctx->gstate)->composite_op = op;
}
CG_EXPORT(CGContextSetCompositeOperation);

void CGContextSetLineWidthThreshold(CGContextRef c, CGFloat threshold) {
    cg_stub_log("CGContextSetLineWidthThreshold", "ctx=%p thresh=%g", (void *)c, threshold);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) ((CGGStateImpl *)ctx->gstate)->line_width_threshold = threshold;
}
CG_EXPORT(CGContextSetLineWidthThreshold);

void CGContextSetSoftMask(CGContextRef c, CGSoftMaskRef mask) {
    cg_stub_log("CGContextSetSoftMask", "ctx=%p mask=%p", (void *)c, (void *)mask);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) {
        CGGStateImpl *gs = (CGGStateImpl *)ctx->gstate;
        if (mask) cg_obj_retain(mask);
        if (gs->soft_mask) cg_obj_release(gs->soft_mask);
        gs->soft_mask = mask;
    }
}
CG_EXPORT(CGContextSetSoftMask);

void CGContextSetStrokeAdjust(CGContextRef c, CGFloat adjust) {
    cg_stub_log("CGContextSetStrokeAdjust", "ctx=%p adj=%g", (void *)c, adjust);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) ((CGGStateImpl *)ctx->gstate)->stroke_adjust = adjust;
}
CG_EXPORT(CGContextSetStrokeAdjust);

void CGContextSetStyle(CGContextRef c, CGStyleRef style) {
    cg_stub_log("CGContextSetStyle", "ctx=%p style=%p", (void *)c, (void *)style);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->gstate) {
        CGGStateImpl *gs = (CGGStateImpl *)ctx->gstate;
        if (style) cg_obj_retain(style);
        if (gs->style) cg_obj_release(gs->style);
        gs->style = style;
    }
}
CG_EXPORT(CGContextSetStyle);

/* GState Getters (24 symbols) */
CGFloat CGGStateGetAlpha(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetAlpha", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->alpha : 1.0;
}
CG_EXPORT(CGGStateGetAlpha);

CGAffineTransform CGGStateGetCTM(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetCTM", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->ctm : cg_affine_identity();
}
CG_EXPORT(CGGStateGetCTM);

CGClipStackRef CGGStateGetClipStack(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetClipStack", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->clip_stack : NULL;
}
CG_EXPORT(CGGStateGetClipStack);

int32_t CGGStateGetCompositeOperation(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetCompositeOperation", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->composite_op : 2;
}
CG_EXPORT(CGGStateGetCompositeOperation);

CGColorRef CGGStateGetFillColor(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFillColor", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->fill_color : NULL;
}
CG_EXPORT(CGGStateGetFillColor);

CGFloat CGGStateGetFlatness(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFlatness", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->flatness : 0.5;
}
CG_EXPORT(CGGStateGetFlatness);

CGFontRef CGGStateGetFont(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFont", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->font : NULL;
}
CG_EXPORT(CGGStateGetFont);

uint32_t CGGStateGetFontRenderingStyle(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFontRenderingStyle", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->font_rendering_style : 0;
}
CG_EXPORT(CGGStateGetFontRenderingStyle);

CGFloat CGGStateGetFontSize(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFontSize", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->font_size : 12.0;
}
CG_EXPORT(CGGStateGetFontSize);

uint32_t CGGStateGetFontSubpixelQuantizationLevel(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetFontSubpixelQuantizationLevel", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->subpixel_quantization : 1;
}
CG_EXPORT(CGGStateGetFontSubpixelQuantizationLevel);

CGLineCap CGGStateGetLineCap(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetLineCap", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->line_cap : kCGLineCapButt;
}
CG_EXPORT(CGGStateGetLineCap);

CGDashRef CGGStateGetLineDash(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetLineDash", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->line_dash : NULL;
}
CG_EXPORT(CGGStateGetLineDash);

CGLineJoin CGGStateGetLineJoin(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetLineJoin", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->line_join : kCGLineJoinMiter;
}
CG_EXPORT(CGGStateGetLineJoin);

CGFloat CGGStateGetLineWidth(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetLineWidth", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->line_width : 1.0;
}
CG_EXPORT(CGGStateGetLineWidth);

CGFloat CGGStateGetLineWidthThreshold(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetLineWidthThreshold", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->line_width_threshold : 0.0;
}
CG_EXPORT(CGGStateGetLineWidthThreshold);

CGFloat CGGStateGetMiterLimit(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetMiterLimit", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->miter_limit : 10.0;
}
CG_EXPORT(CGGStateGetMiterLimit);

CGSize CGGStateGetPatternPhase(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetPatternPhase", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->pattern_phase : (CGSize){ 0, 0 };
}
CG_EXPORT(CGGStateGetPatternPhase);

bool CGGStateGetShouldAntialias(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetShouldAntialias", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->should_antialias : true;
}
CG_EXPORT(CGGStateGetShouldAntialias);

bool CGGStateGetShouldDrawBitmapRuns(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetShouldDrawBitmapRuns", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->should_draw_bitmap_runs : true;
}
CG_EXPORT(CGGStateGetShouldDrawBitmapRuns);

CGSoftMaskRef CGGStateGetSoftMask(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetSoftMask", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->soft_mask : NULL;
}
CG_EXPORT(CGGStateGetSoftMask);

CGFloat CGGStateGetStrokeAdjust(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetStrokeAdjust", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->stroke_adjust : 0.0;
}
CG_EXPORT(CGGStateGetStrokeAdjust);

CGColorRef CGGStateGetStrokeColor(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetStrokeColor", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->stroke_color : NULL;
}
CG_EXPORT(CGGStateGetStrokeColor);

CGStyleRef CGGStateGetStyle(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetStyle", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->style : NULL;
}
CG_EXPORT(CGGStateGetStyle);

CGTextDrawingMode CGGStateGetTextDrawingMode(CGGStateRef gstate) {
    cg_stub_log("CGGStateGetTextDrawingMode", "gs=%p", (void *)gstate);
    return cg_obj_is_kind(gstate, CG_OBJ_GSTATE) ? ((const CGGStateImpl *)gstate)->text_drawing_mode : kCGTextFill;
}
CG_EXPORT(CGGStateGetTextDrawingMode);

/* RenderingState Getters */
uint32_t CGRenderingStateGetAllowedFontRenderingStyle(CGRenderingStateRef rstate) {
    cg_stub_log("CGRenderingStateGetAllowedFontRenderingStyle", "rs=%p", (void *)rstate);
    return cg_obj_is_kind(rstate, CG_OBJ_RENDERING_STATE)
        ? ((const CGRenderingStateImpl *)rstate)->allowed_font_rendering_style
        : 0xFFFFFFFFU;
}
CG_EXPORT(CGRenderingStateGetAllowedFontRenderingStyle);

CGAffineTransform CGRenderingStateGetBaseCTM(CGRenderingStateRef rstate) {
    cg_stub_log("CGRenderingStateGetBaseCTM", "rs=%p", (void *)rstate);
    return cg_obj_is_kind(rstate, CG_OBJ_RENDERING_STATE)
        ? ((const CGRenderingStateImpl *)rstate)->base_ctm
        : cg_affine_identity();
}
CG_EXPORT(CGRenderingStateGetBaseCTM);

/* PDF Context Operations */
CGContextRef CGPDFContextCreateWithURL(CFURLRef url, const CGRect *mediaBox, CFDictionaryRef auxiliaryInfo) {
    (void)url; (void)auxiliaryInfo;
    CGRect mb = mediaBox ? CGRectStandardize(*mediaBox) : (CGRect){ { 0, 0 }, { 612.0, 792.0 } };
    cg_stub_log("CGPDFContextCreateWithURL", "url=%p box=(%g,%g)", (void *)url, mb.size.width, mb.size.height);
    CGContextImpl *ctx = cg_context_create_common(
        5, (size_t)lrint(mb.size.width), (size_t)lrint(mb.size.height), NULL, 0);
    if (ctx) ctx->pdf_media_box = mb;
    return (CGContextRef)ctx;
}
CG_EXPORT(CGPDFContextCreateWithURL);

void CGPDFContextBeginPage(CGContextRef c, CFDictionaryRef pageInfo) {
    (void)pageInfo;
    cg_stub_log("CGPDFContextBeginPage", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx) {
        ctx->pdf_in_page = true;
        ctx->pdf_page_count++;
    }
}
CG_EXPORT(CGPDFContextBeginPage);

void CGPDFContextEndPage(CGContextRef c) {
    cg_stub_log("CGPDFContextEndPage", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx) ctx->pdf_in_page = false;
}
CG_EXPORT(CGPDFContextEndPage);

void CGPDFContextAddDestinationAtPoint(CGContextRef c, CFStringRef name, CGPoint point) {
    (void)name;
    cg_stub_log("CGPDFContextAddDestinationAtPoint", "ctx=%p pt=(%g,%g)", (void *)c, point.x, point.y);
}
CG_EXPORT(CGPDFContextAddDestinationAtPoint);

void CGPDFContextSetDestinationForRect(CGContextRef c, CFStringRef name, CGRect rect) {
    (void)name;
    cg_stub_log("CGPDFContextSetDestinationForRect", "ctx=%p rect=(%g,%g,%g,%g)",
                (void *)c, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
}
CG_EXPORT(CGPDFContextSetDestinationForRect);

void CGPDFContextSetURLForRect(CGContextRef c, CFURLRef url, CGRect rect) {
    (void)url;
    cg_stub_log("CGPDFContextSetURLForRect", "ctx=%p rect=(%g,%g,%g,%g)",
                (void *)c, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
}
CG_EXPORT(CGPDFContextSetURLForRect);

void CGPDFContextAddDocumentMetadata(CGContextRef c, CFDataRef metadata) {
    cg_stub_log("CGPDFContextAddDocumentMetadata", "ctx=%p meta=%p", (void *)c, (const void *)metadata);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx) {
        if (metadata) cg_obj_retain((void *)metadata);
        if (ctx->pdf_metadata) cg_obj_release((void *)ctx->pdf_metadata);
        ctx->pdf_metadata = metadata;
    }
}
CG_EXPORT(CGPDFContextAddDocumentMetadata);

const char *CGPDFTagTypeGetName(int32_t tagType) {
    cg_stub_log("CGPDFTagTypeGetName", "tagType=%d", tagType);
    switch (tagType) {
    case 100: return "Document";
    case 101: return "Part";
    case 102: return "Art";
    case 103: return "Sect";
    case 104: return "Div";
    case 200: return "P";
    case 201: return "H";
    case 202: return "H1";
    case 203: return "H2";
    case 204: return "H3";
    case 205: return "H4";
    case 206: return "H5";
    case 207: return "H6";
    case 300: return "L";
    case 301: return "LI";
    case 400: return "Table";
    case 500: return "Span";
    case 505: return "Link";
    case 508: return "Code";
    case 700: return "Figure";
    default:  return "Span";
    }
}
CG_EXPORT(CGPDFTagTypeGetName);

void CGPDFContextBeginTag(CGContextRef c, int32_t tagType, CFDictionaryRef tagProperties) {
    (void)tagProperties;
    cg_stub_log("CGPDFContextBeginTag", "ctx=%p tag=%s", (void *)c, CGPDFTagTypeGetName(tagType));
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx) ctx->pdf_tag_depth++;
}
CG_EXPORT(CGPDFContextBeginTag);

void CGPDFContextEndTag(CGContextRef c) {
    cg_stub_log("CGPDFContextEndTag", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && ctx->pdf_tag_depth > 0) ctx->pdf_tag_depth--;
}
CG_EXPORT(CGPDFContextEndTag);

void CGContextResetState(CGContextRef c) {
    cg_stub_log("CGContextResetState", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (!ctx) return;
    if (ctx->gstate) cg_obj_release(ctx->gstate);
    if (ctx->rstate) cg_obj_release(ctx->rstate);
    ctx->rstate = cg_rstate_create_default();
    ctx->gstate = cg_gstate_create_default(ctx->width, ctx->height);
    ctx->transparency_depth = 0;
}
CG_EXPORT(CGContextResetState);

void CGContextSetEDRTargetHeadroom(CGContextRef c, float headroom) {
    cg_stub_log("CGContextSetEDRTargetHeadroom", "ctx=%p headroom=%g", (void *)c, headroom);
    CGContextImpl *ctx = cg_context_resolve(c);
    if (ctx && headroom >= 1.0f) {
        ctx->edr_target_headroom = headroom;
    }
}
CG_EXPORT(CGContextSetEDRTargetHeadroom);

float CGContextGetEDRTargetHeadroom(CGContextRef c) {
    cg_stub_log("CGContextGetEDRTargetHeadroom", "ctx=%p", (void *)c);
    CGContextImpl *ctx = cg_context_resolve(c);
    return ctx ? ctx->edr_target_headroom : 1.0f;
}
CG_EXPORT(CGContextGetEDRTargetHeadroom);

bool CGContextDrawImageApplyingToneMapping(
    CGContextRef c, CGRect r, CGImageRef image, uint32_t mode, CFDictionaryRef options)
{
    (void)options;
    cg_stub_log("CGContextDrawImageApplyingToneMapping", "ctx=%p img=%p mode=%u rect=(%g,%g,%g,%g)",
                (void *)c, (void *)image, mode, r.origin.x, r.origin.y, r.size.width, r.size.height);
    if (!c || !image) return false;
    CGContextImpl *ctx = cg_context_resolve(c);
    CGImageImpl *im = cg_image_get_or_wrap(image);
    if (ctx && ctx->pixels && im && im->pixels && ctx->width > 0 && ctx->height > 0) {
        /* Tone-clamp first pixel sample into target headroom */
        float scale = (im->content_headroom > ctx->edr_target_headroom && im->content_headroom > 0.0f)
            ? (ctx->edr_target_headroom / im->content_headroom)
            : 1.0f;
        for (int ch = 0; ch < 3; ++ch) {
            ctx->pixels[ch] = (uint8_t)lrint(fmin(255.0f, (float)im->pixels[ch] * scale));
        }
        ctx->pixels[3] = im->pixels[3];
    }
    return true;
}
CG_EXPORT(CGContextDrawImageApplyingToneMapping);

CFDictionaryRef CGPDFDocumentGetOutline(CGPDFDocumentRef doc) {
    cg_stub_log("CGPDFDocumentGetOutline", "doc=%p", (void *)doc);
    return NULL;
}
CG_EXPORT(CGPDFDocumentGetOutline);

uint32_t CGPDFDocumentGetAccessPermissions(CGPDFDocumentRef doc) {
    cg_stub_log("CGPDFDocumentGetAccessPermissions", "doc=%p", (void *)doc);
    return doc ? 0xFFFFFFFFU : 0U;
}
CG_EXPORT(CGPDFDocumentGetAccessPermissions);

bool CGPDFDocumentIsLinearized(CGPDFDocumentRef doc) {
    cg_stub_log("CGPDFDocumentIsLinearized", "doc=%p", (void *)doc);
    return false;
}
CG_EXPORT(CGPDFDocumentIsLinearized);

static __attribute__((used)) CGPDFPageRef cg_pdf_page_create_internal(CGColorSpaceRef space, bool wide) {
    CGPDFPageImpl *pg = (CGPDFPageImpl *)cg_obj_alloc(sizeof(CGPDFPageImpl), CG_OBJ_PDF_PAGE, cg_pdf_page_dtor);
    if (!pg) return NULL;
    pg->space = space ? (CGColorSpaceRef)cg_obj_retain(space) : cg_colorspace_srgb_singleton();
    pg->wide_gamut = wide;
    return (CGPDFPageRef)pg;
}
