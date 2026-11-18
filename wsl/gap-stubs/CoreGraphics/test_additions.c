#include "CoreGraphics_additions.h"

#include <dlfcn.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_total_checks = 0;
static int g_failed_checks = 0;
static int g_suites_passed = 0;

#define CHECK(cond, msg) do { \
    g_total_checks++; \
    if (!(cond)) { \
        g_failed_checks++; \
        fprintf(stderr, "  [FAIL] %s:%d: %s\n", __FILE__, __LINE__, (msg)); \
        return 0; \
    } \
} while (0)

#define CHECK_NEAR(a, b, tol, msg) CHECK(fabs((double)(a) - (double)(b)) <= (tol), (msg))

#define RUN_SUITE(fn) do { \
    int before = g_total_checks; \
    if ((fn)()) { \
        g_suites_passed++; \
        printf("[PASS] %-46s (%d assertions)\n", #fn, g_total_checks - before); \
    } else { \
        printf("[FAIL] %-46s\n", #fn); \
    } \
} while (0)

static int test_logging_and_constants(void) {
    CGStubResetCallCount();
    CHECK(CGStubGetCallCount() == 0, "call count reset");
    CHECK(CGFloatIsValid(42.5) == true, "finite float valid");
    CHECK(CGFloatIsValid(NAN) == false, "NaN invalid");
    CHECK(CGFloatIsValid(INFINITY) == false, "INF invalid");
    CHECK(CGStubGetCallCount() >= 3, "call telemetry increments");

    CHECK_NEAR(CGFontQuantumZero.position, 0.0, 1e-9, "CGFontQuantumZero.position");
    CHECK_NEAR(CGFontQuantumZero.size, 0.0, 1e-9, "CGFontQuantumZero.size");

    CHECK(kCGColorSpaceDisplayP3_HLG != NULL, "kCGColorSpaceDisplayP3_HLG");
    CHECK(strcmp(CGAdditionsStringGetCString(kCGColorSpaceDisplayP3_HLG), "kCGColorSpaceDisplayP3_HLG") == 0, "P3_HLG string");
    CHECK(kCGColorSpaceITUR_2100_PQ != NULL, "kCGColorSpaceITUR_2100_PQ");
    CHECK(kCGColorSpaceExtendedLinearDisplayP3 != NULL, "kCGColorSpaceExtendedLinearDisplayP3");
    CHECK(kCGGradientInterpolatesPremultiplied != NULL, "kCGGradientInterpolatesPremultiplied");
    CHECK(kCGImageBlockSingletonRequest != NULL, "kCGImageBlockSingletonRequest");
    CHECK(kCGPDFContextCreator != NULL, "kCGPDFContextCreator");
    CHECK(kCGSSessionOnConsoleKey != NULL, "kCGSSessionOnConsoleKey");
    CHECK(kCGSUpdateIntervals != NULL, "kCGSUpdateIntervals");
    return 1;
}

static int test_geometry_and_alignment(void) {
    CGAffineTransform t1 = { 2.0, 0.0, 0.0, 3.0, 10.0, -5.0 };
    CGAffineTransform t2 = { 2.0, 0.0, 0.0, 3.0, 10.0, -5.0 };
    CGAffineTransform t3 = { 1.0, 0.0, 0.0, 1.0, 0.0, 0.0 };
    CHECK(CGAffineTransformEqualToTransform(t1, t2), "transforms equal");
    CHECK(!CGAffineTransformEqualToTransform(t1, t3), "transforms unequal");

    CGPoint pt = CGPointApplyAffineTransform((CGPoint){ 4.0, 5.0 }, t1);
    CHECK_NEAR(pt.x, 18.0, 1e-9, "point transform x");
    CHECK_NEAR(pt.y, 10.0, 1e-9, "point transform y");

    CGSize sz = CGSizeApplyAffineTransform((CGSize){ 4.0, 5.0 }, t1);
    CHECK_NEAR(sz.width, 8.0, 1e-9, "size transform w");
    CHECK_NEAR(sz.height, 15.0, 1e-9, "size transform h");

    CGRect neg = { { 100.0, 200.0 }, { -30.0, -50.0 } };
    CGRect std = CGRectStandardize(neg);
    CHECK_NEAR(std.origin.x, 70.0, 1e-9, "standardize x");
    CHECK_NEAR(std.origin.y, 150.0, 1e-9, "standardize y");
    CHECK_NEAR(std.size.width, 30.0, 1e-9, "standardize w");
    CHECK_NEAR(std.size.height, 50.0, 1e-9, "standardize h");

    CGRect slice, rem;
    CGRectDivide(std, &slice, &rem, 12.0, CGRectMinXEdge);
    CHECK_NEAR(slice.origin.x, 70.0, 1e-9, "divide slice x");
    CHECK_NEAR(slice.size.width, 12.0, 1e-9, "divide slice w");
    CHECK_NEAR(rem.origin.x, 82.0, 1e-9, "divide rem x");
    CHECK_NEAR(rem.size.width, 18.0, 1e-9, "divide rem w");

    CHECK(CGBitmapGetAlignedBytesPerRow(1) == 64, "align 1 -> 64");
    CHECK(CGBitmapGetAlignedBytesPerRow(64) == 64, "align 64 -> 64");
    CHECK(CGBitmapGetAlignedBytesPerRow(65) == 128, "align 65 -> 128");
    return 1;
}

static int test_colorspace_and_color_transforms(void) {
    CHECK(CGColorGetTypeID() != 0, "CGColorGetTypeID non-zero");

    CGColorSpaceRef p3 = CGColorSpaceCreateWithID(5); /* DisplayP3 */
    CGColorSpaceRef ext_p3 = CGColorSpaceCreateExtended(p3);
    CGColorSpaceRef hlg = CGColorSpaceCreateWithID(12); /* ITUR_2100_HLG */
    CGColorSpaceRef pq = CGColorSpaceCreateWithID(11);  /* ITUR_2100_PQ */
    CGColorSpaceRef gray = CGColorSpaceCreateWithID(8); /* Gray */

    CHECK(p3 != NULL && ext_p3 != NULL, "DisplayP3 & ExtendedDisplayP3");
    CHECK(CGColorSpaceIsWideGamutRGB(p3) == true, "P3 wide gamut");
    CHECK(CGColorSpaceUsesExtendedRange(p3) == false, "P3 standard range");
    CHECK(CGColorSpaceUsesExtendedRange(ext_p3) == true, "ExtendedP3 extended range");
    CHECK(!CGColorSpaceEqualToColorSpace(p3, ext_p3), "P3 != ExtendedP3 exact");
    CHECK(CGColorSpaceEqualToColorSpaceIgnoringRange(p3, ext_p3), "P3 == ExtendedP3 ignoring range");

    CHECK(CGColorSpaceIsHDR(hlg) && CGColorSpaceIsHLGBased(hlg) && !CGColorSpaceIsPQBased(hlg), "HLG flags");
    CHECK(CGColorSpaceIsHDR(pq) && CGColorSpaceIsPQBased(pq) && !CGColorSpaceIsHLGBased(pq), "PQ flags");

    /* ICC round-trip */
    CFDataRef icc = CGColorSpaceCopyICCData(p3);
    CHECK(icc != NULL && CGAdditionsDataGetLength(icc) == 128, "ICC 128-byte header");
    CGColorSpaceRef from_icc = CGColorSpaceCreateWithICCData(icc);
    CHECK(CGColorSpaceEqualToColorSpace(p3, from_icc), "ICC round-trip preserves space");
    CGAdditionsRelease((void *)icc);
    CGAdditionsRelease(from_icc);

    /* Indexed color space */
    unsigned char table[9] = { 255, 0, 0,  0, 255, 0,  0, 0, 255 };
    CGColorSpaceRef indexed = CGColorSpaceCreateIndexed(p3, 2, table);
    CHECK(indexed != NULL, "indexed colorspace");
    CHECK(CGColorSpaceGetColorTableCount(indexed) == 3, "indexed table count 3");
    CHECK(CGColorSpaceGetBaseColorSpace(indexed) == p3, "indexed base space");
    CHECK(CGColorSpaceGetProcessColorModel(indexed) == kCGColorSpaceModelRGB, "indexed process model");
    uint8_t out_tbl[9] = { 0 };
    CGColorSpaceGetColorTable(indexed, out_tbl);
    CHECK(memcmp(table, out_tbl, 9) == 0, "indexed color table round-trip");
    CGAdditionsRelease(indexed);

    /* Color conversion & transform */
    CGColorRef red = CGColorCreateSRGB(1.0, 0.0, 0.0, 0.8);
    CGColorRef matched_gray = CGColorCreateCopyByMatchingToColorSpace(gray, kCGRenderingIntentDefault, red, NULL);
    CHECK(matched_gray != NULL, "matched to gray");
    CHECK(CGAdditionsColorGetNumberOfComponents(matched_gray) == 2, "gray + alpha = 2");
    const CGFloat *gc = CGAdditionsColorGetComponents(matched_gray);
    CHECK(gc[0] > 0.45 && gc[0] < 0.55, "sRGB red luminance gamma-encoded ~0.50");
    CHECK_NEAR(gc[1], 0.8, 1e-6, "alpha preserved");

    CGColorTransformRef xf = CGColorTransformCreate(gray, NULL);
    CHECK(xf != NULL && CGColorTransformGetColorSpace(xf) == gray, "color transform");
    uint8_t src_rgb[6] = { 255, 255, 255,  0, 0, 0 };
    uint8_t dst_gray[2] = { 123, 123 };
    CHECK(CGColorTransformConvertData(xf, 2, 1, dst_gray, 8, 2, 0, src_rgb, 8, 6, 0, p3, kCGRenderingIntentDefault),
          "CGColorTransformConvertData");
    CHECK(dst_gray[0] >= 254 && dst_gray[1] == 0, "white->255, black->0");

    CGColorCurveRef curve = CGColorSpaceCreateConversionCurve(p3);
    CHECK_NEAR(CGColorCurveGetGamma(curve), 2.2, 1e-3, "curve gamma 2.2");
    CGColorCurveRelease(curve);

    CGFunctionRef fn = CGAdditionsFunctionCreateLinear(2.0, 1.0, false);
    CGFloat in_v = 3.0, out_v = 0.0;
    CGFunctionEvaluate(fn, &in_v, &out_v);
    CHECK_NEAR(out_v, 7.0, 1e-6, "CGFunctionEvaluate 2*3+1=7");
    CHECK(!CGFunctionIsIdentity(fn), "non-identity function");
    CGAdditionsRelease(fn);

    CGColorTransformRelease(xf);
    CGAdditionsRelease(red);
    CGAdditionsRelease(matched_gray);
    CGAdditionsRelease(p3);
    CGAdditionsRelease(ext_p3);
    CGAdditionsRelease(hlg);
    CGAdditionsRelease(pq);
    CGAdditionsRelease(gray);
    return 1;
}

typedef struct TestBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    void (*invoke)(const void *blk, CGFloat loc, const CGFloat *comps, bool *stop);
    void *descriptor;
    int count;
    CGFloat sum_locs;
} TestBlockLiteral;

static void grad_block_invoke(const void *blk_raw, CGFloat loc, const CGFloat *comps, bool *stop) {
    TestBlockLiteral *b = (TestBlockLiteral *)blk_raw;
    (void)comps;
    (void)stop;
    b->count++;
    b->sum_locs += loc;
}

static int test_context_gstate_clip_style_gradient_pdf(void) {
    CGContextRef ctx = CGAdditionsBitmapContextCreate(320, 240, NULL);
    CHECK(ctx != NULL, "bitmap context created");
    CHECK(CGContextGetType(ctx) == 4, "bitmap context type == 4");

    CGAffineTransform custom_ctm = { 2.0, 0.0, 0.0, -2.0, 0.0, 480.0 };
    CGContextSetBaseCTM(ctx, custom_ctm);
    CHECK(CGAffineTransformEqualToTransform(CGContextGetBaseCTM(ctx), custom_ctm), "BaseCTM round-trip");

    /* Verify foreign-pointer shadow table round-tripping without dereferencing foreign ptr */
    CGContextRef foreign_ctx = (CGContextRef)(uintptr_t)0xDEADBEEF12340000ULL;
    CGContextSetFontSmoothingStyle(foreign_ctx, 24U);
    CGContextSetFontRenderingStyle(foreign_ctx, 7U);
    CHECK(CGContextGetFontSmoothingStyle(foreign_ctx) == 24U, "foreign ctx smoothing style");
    CHECK(CGContextGetFontRenderingStyle(foreign_ctx) == 7U, "foreign ctx rendering style");

    CGColorRef bg = CGColorCreateSRGB(0.1, 0.2, 0.3, 1.0);
    CGContextSetFontSmoothingBackgroundColor(ctx, bg);
    CHECK(CGContextGetFontSmoothingBackgroundColor(ctx) == bg, "font smoothing bg color");

    CGContextSetCompositeOperation(ctx, 5);
    CGContextSetLineWidthThreshold(ctx, 0.25);
    CGContextSetStrokeAdjust(ctx, 0.5);

    CGStyleRef focus = CGStyleCreateFocusRing(1, 2, 4.0, -1.0);
    CHECK(focus != NULL && CGStyleGetType(focus) == 2 && CGStyleGetData(focus) != NULL, "focus ring style");
    CGContextSetStyle(ctx, focus);

    CGFloat mask_bg[4] = { 0.0, 0.0, 0.0, 1.0 };
    CGSoftMaskRef smask = CGSoftMaskCreate(
        (CGRect){ { 0, 0 }, { 100, 80 } }, custom_ctm, mask_bg, NULL, NULL);
    CHECK(smask != NULL && CGSoftMaskGetIdentifier(smask) > 0, "soft mask created");
    CHECK_NEAR(CGSoftMaskGetBounds(smask).size.width, 100.0, 1e-6, "soft mask bounds");
    CGContextSetSoftMask(ctx, smask);

    CGGStateRef gs = CGContextGetGState(ctx);
    CGRenderingStateRef rs = CGContextGetRenderingState(ctx);
    CHECK(gs != NULL && rs != NULL, "GState & RenderingState");
    CHECK(CGGStateGetCompositeOperation(gs) == 5, "GState composite op");
    CHECK_NEAR(CGGStateGetLineWidthThreshold(gs), 0.25, 1e-6, "GState line width threshold");
    CHECK_NEAR(CGGStateGetStrokeAdjust(gs), 0.5, 1e-6, "GState stroke adjust");
    CHECK(CGGStateGetStyle(gs) == focus, "GState style");
    CHECK(CGGStateGetSoftMask(gs) == smask, "GState soft mask");
    CHECK(CGGStateGetShouldAntialias(gs) == true, "GState should antialias");
    CHECK(CGAffineTransformEqualToTransform(CGRenderingStateGetBaseCTM(rs), custom_ctm), "RenderingState BaseCTM");

    CGClipStackRef cs = CGGStateGetClipStack(gs);
    CHECK(cs != NULL && !CGClipStackIsInfinite(cs), "clip stack finite");
    CHECK(CGClipStackGetCount(cs) == 1, "clip stack count == 1");
    CGClipRef clip0 = CGClipStackGetClipAtIndex(cs, 0);
    CHECK(clip0 != NULL && CGClipGetType(clip0) == 0, "rect clip");
    CHECK_NEAR(CGClipGetRect(clip0).size.width, 320.0, 1e-6, "clip rect width");
    CGClipStackRef cs_copy = CGClipStackCreateMutableCopy(cs);
    CHECK(cs_copy != NULL && CGClipStackGetCount(cs_copy) == 1, "clip stack copy");
    CGClipStackRelease(cs_copy);

    /* Gradient + Apple ABI Block */
    CGFloat g_comps[12] = { 1,0,0,1,  0,1,0,1,  0,0,1,1 };
    CGFloat g_locs[3] = { 0.0, 0.5, 1.0 };
    CGGradientRef grad = CGGradientCreateWithColorComponentsAndOptions(NULL, g_comps, g_locs, 3, (CFDictionaryRef)1);
    CHECK(grad != NULL && CGGradientGetLocationCount(grad) == 3, "gradient count 3");
    CHECK(CGGradientUsesPremultipliedInterpolation(grad) == true, "gradient premultiplied");

    TestBlockLiteral blk = { NULL, 0, 0, grad_block_invoke, NULL, 0, 0.0 };
    CGGradientApplyWithBlock(grad, &blk);
    CHECK(blk.count == 3, "gradient block invoked 3 times");
    CHECK_NEAR(blk.sum_locs, 1.5, 1e-6, "gradient locations 0 + 0.5 + 1.0 = 1.5");
    CGContextDrawConicGradient(ctx, grad, (CGPoint){ 160, 120 }, 0.0);

    /* Pattern & PDF & Metal/IOSurface contexts */
    CGImageRef pat_img = CGAdditionsImageCreate(16, 16, 1, NULL);
    CGPatternRef pat = CGPatternCreateWithImage2(pat_img, custom_ctm, 1);
    CHECK(pat != NULL && CGPatternGetType(pat) == 1 && CGPatternGetShading(pat) != NULL, "pattern with image2");
    CHECK_NEAR(CGPatternGetStep(pat).width, 16.0, 1e-6, "pattern step 16");
    CGContextDrawPatternCell(ctx, pat, (CGSize){ 4.0, 8.0 });
    CHECK_NEAR(CGGStateGetPatternPhase(gs).height, 8.0, 1e-6, "pattern phase updated");

    CGRect pdf_box = { { 0, 0 }, { 612, 792 } };
    CGContextRef pdf = CGPDFContextCreateWithURL(NULL, &pdf_box, NULL);
    CHECK(pdf != NULL && CGContextGetType(pdf) == 5, "PDF context type == 5");
    CGPDFContextBeginPage(pdf, NULL);
    CGPDFContextAddDestinationAtPoint(pdf, kCGPDFContextCreator, (CGPoint){ 72, 720 });
    CGPDFContextEndPage(pdf);

    CGContextRef mtl_ctx = CGMetalContextCreate((void *)0x1, 64, 64, NULL, 1);
    CGContextRef ios_ctx = CGIOSurfaceContextCreate((void *)0x2, 64, 64, 8, 32, NULL, 1);
    CHECK(mtl_ctx != NULL && CGContextGetType(mtl_ctx) == 8, "Metal context");
    CHECK(ios_ctx != NULL && CGContextGetType(ios_ctx) == 9, "IOSurface context");

    CGContextDelegateRef del = CGContextDelegateCreate((void *)0xCAFEBABEULL);
    CHECK(CGContextDelegateGetInfo(del) == (void *)0xCAFEBABEULL, "delegate info");
    CGContextRef del_ctx = CGContextCreateWithDelegate(del, 10, rs, gs);
    CHECK(CGContextGetDelegate(del_ctx) == del, "context delegate round-trip");

    CGAdditionsRelease(del_ctx);
    CGContextDelegateRelease(del);
    CGAdditionsRelease(mtl_ctx);
    CGAdditionsRelease(ios_ctx);
    CGAdditionsRelease(pdf);
    CGAdditionsRelease(pat);
    CGAdditionsRelease(pat_img);
    CGAdditionsRelease(grad);
    CGSoftMaskRelease(smask);
    CGStyleRelease(focus);
    CGAdditionsRelease(bg);
    CGAdditionsRelease(ctx);
    return 1;
}

int main(void) {
    printf("=== CoreGraphics Gap-Stub Test Suite ===\n");
    RUN_SUITE(test_logging_and_constants);
    RUN_SUITE(test_geometry_and_alignment);
    RUN_SUITE(test_colorspace_and_color_transforms);
    RUN_SUITE(test_context_gstate_clip_style_gradient_pdf);
    printf("----------------------------------------\n");
    printf("Suites passed: %d | Checks: %d total, %d failed\n",
           g_suites_passed, g_total_checks, g_failed_checks);
    return g_failed_checks == 0 ? 0 : 1;
}
