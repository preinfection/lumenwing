#include "CoreGraphics_additions.h"
#include "cg_expected_symbols.inc"

#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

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

typedef struct PathWalkBlock {
    void *isa;
    int flags;
    int reserved;
    void (*invoke)(const void *blk, const CGPathElement *elem);
    void *descriptor;
    int moves;
    int lines;
    int curves;
    int closes;
} PathWalkBlock;

static void path_walk_invoke(const void *blk_raw, const CGPathElement *elem) {
    PathWalkBlock *b = (PathWalkBlock *)blk_raw;
    switch (elem->type) {
    case kCGPathElementMoveToPoint:      b->moves++;  break;
    case kCGPathElementAddLineToPoint:   b->lines++;  break;
    case kCGPathElementAddCurveToPoint:  b->curves++; break;
    case kCGPathElementCloseSubpath:     b->closes++; break;
    default: break;
    }
}

static size_t seq_get_bytes(void *info, void *buffer, size_t count) {
    int *called = (int *)info;
    if (*called) return 0;
    *called = 1;
    const char *msg = "SequentialCGData";
    size_t n = strlen(msg);
    if (n > count) n = count;
    memcpy(buffer, msg, n);
    return n;
}

static int test_image_path_font_region_shape(void) {
    /* DataProvider */
    int seq_state = 0;
    CGDataProviderSequentialCallbacks cbs = { 0, seq_get_bytes, NULL, NULL, NULL };
    CGDataProviderRef dp = CGDataProviderCreateSequential(&seq_state, &cbs);
    CHECK(dp != NULL && seq_state == 1, "sequential data provider streamed");
    CGAdditionsRelease(dp);

    /* Image, ImageProvider, ImageBlockSet, Properties, File Export */
    CHECK(CGImageGetTypeID() != 0, "CGImageGetTypeID");
    CGImageRef img = CGAdditionsImageCreate(32, 24, kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big, NULL);
    CHECK(img != NULL && CGImageGetData(img) != NULL, "image data non-null");
    CHECK(CGImageGetByteOrderInfo(img) == kCGBitmapByteOrder32Big, "image byte order 32Big");
    CFStringRef uti = CGImageGetUTType(img);
    CHECK(uti != NULL && strcmp(CGAdditionsStringGetCString(uti), "public.png") == 0, "image UTType public.png");
    CGAdditionsRelease((void *)uti);

    CFStringRef pkey = CGAdditionsStringCreate("Author");
    CFStringRef pval = CGAdditionsStringCreate("macrun");
    CGImageSetProperty(img, pkey, pval);
    CHECK(CGImageGetProperty(img, pkey) == pval, "image property round-trip");
    CGAdditionsRelease((void *)pkey);
    CGAdditionsRelease((void *)pval);

    const char *tmp_img = "/tmp/cg_gap_stub_test_image.pam";
    CHECK(CGImageWriteToFile(img, tmp_img) == true, "CGImageWriteToFile");
    CFStringRef url_str = CGAdditionsStringCreate(tmp_img);
    CGDataProviderRef url_dp = CGDataProviderCreateWithURL((CFURLRef)url_str);
    CHECK(url_dp != NULL, "CGDataProviderCreateWithURL reads written file");
    CGAdditionsRelease(url_dp);
    CGAdditionsRelease((void *)url_str);

    CGImageProviderRef prov = CGImageGetImageProvider(img);
    CHECK(prov != NULL, "image provider");
    CGImageBlockSetRef bset = CGImageProviderCopyImageBlockSetWithOptions(prov, NULL);
    CHECK(bset != NULL && CGImageBlockSetGetCount(bset) == 1, "image block set count 1");
    CHECK_NEAR(CGImageBlockSetGetSize(bset).width, 32.0, 1e-6, "block set width 32");
    CGImageBlockRef blk0 = CGImageBlockSetGetImageBlock(bset, 0);
    CHECK(blk0 != NULL && CGImageBlockGetData(blk0) != NULL, "image block 0 data");
    CHECK(CGImageBlockGetBytesPerRow(blk0) == 128, "aligned 32*4 -> 128 bpr");
    CGImageBlockSetRelease(bset);
    CGAdditionsRelease(img);

    /* Path RoundedRect + Block Walk + Binary Encode/Decode */
    CHECK(CGPathGetTypeID() != 0, "CGPathGetTypeID");
    CGPathRef rrect = CGPathCreateWithRoundedRect((CGRect){ { 10, 20 }, { 100, 60 } }, 8.0, 8.0, NULL);
    CHECK(rrect != NULL && CGAdditionsPathGetElementCount(rrect) == 10, "rounded rect 10 path cmds");

    PathWalkBlock pwb = { NULL, 0, 0, path_walk_invoke, NULL, 0, 0, 0, 0 };
    CGPathApplyWithBlock(rrect, &pwb);
    CHECK(pwb.moves == 1 && pwb.lines == 4 && pwb.curves == 4 && pwb.closes == 1,
          "rounded rect: 1 move, 4 lines, 4 cubic corners, 1 close");

    CFDataRef encoded = CGPathCreateEncodedData(rrect);
    CHECK(encoded != NULL && CGAdditionsDataGetLength(encoded) > 8, "encoded path data");
    CGPathRef decoded = CGPathCreateWithData(encoded);
    CHECK(decoded != NULL && CGAdditionsPathGetElementCount(decoded) == 10, "decoded path round-trip");

    CGAffineTransform scale2 = { 2.0, 0.0, 0.0, 2.0, 5.0, 5.0 };
    CGMutablePathRef xformed = CGPathCreateMutableCopyByTransformingPath(decoded, &scale2);
    CHECK(xformed != NULL && CGAdditionsPathGetElementCount(xformed) == 10, "transformed path");
    CGAdditionsRelease(xformed);
    CGAdditionsRelease((void *)decoded);
    CGAdditionsRelease((void *)encoded);
    CGAdditionsRelease((void *)rrect);

    /* Font & GlyphBuilder */
    CGFontRef font = CGAdditionsFontCreate("SFPro-Regular");
    CHECK(font != NULL && CGFontGetIdentifier(font) >= 1000, "font identifier");
    CGGlyph glyphs[2] = { 42, 43 };
    uint32_t gids[2] = { 0, 0 };
    CGFontGetGlyphIdentifiers(font, glyphs, 2, gids);
    CHECK(gids[0] != 0 && gids[0] != gids[1], "distinct glyph identifiers");
    CGPathRef gpath = CGFontCreateGlyphPath(font, NULL, 42);
    CHECK(gpath != NULL && CGAdditionsPathGetElementCount(gpath) > 0, "glyph outline path");
    CGAdditionsRelease((void *)gpath);

    CGGlyphBuilderRef gb = CGGlyphBuilderCreate(font, NULL, 1);
    const void *bitmaps[2] = { NULL, NULL };
    CHECK(CGGlyphBuilderLockBitmaps(gb, glyphs, 2, bitmaps) && bitmaps[0] != NULL && bitmaps[1] != NULL,
          "glyph builder lock bitmaps");
    CGGlyphBuilderUnlockBitmaps(gb, bitmaps, 2);
    CGGlyphBuilderRelease(gb);
    CGAdditionsRelease(font);

    /* CGRegion, Enumerator & shape_* algebra */
    CGRegionRef reg_a = CGRegionCreateWithRect((CGRect){ { 0, 0 }, { 50, 50 } });
    CGRegionRef reg_b = CGRegionCreateUnionWithRect(reg_a, (CGRect){ { 25, 25 }, { 75, 75 } });
    CHECK(!CGRegionIsEmpty(reg_b) && CGRegionIsValid(reg_b), "region union valid");
    CHECK_NEAR(CGRegionGetBoundingBox(reg_b).size.width, 100.0, 1e-6, "region bbox 0..100");
    CHECK(CGRegionContainsRect(reg_b, (CGRect){ { 30, 30 }, { 40, 40 } }), "region contains inner rect");

    CGRegionRef reg_inter = CGRegionCreateIntersectionWithRect(reg_b, (CGRect){ { 10, 10 }, { 30, 30 } });
    CHECK(!CGRegionIsEmpty(reg_inter), "region intersection non-empty");

    CGRegionEnumeratorRef ren = CGRegionEnumeratorCreate(reg_b, 0);
    int rect_cnt = 0;
    while (CGRegionEnumeratorGetNextRect(ren) != NULL) rect_cnt++;
    CHECK(rect_cnt == 2, "enumerator yields 2 constituent rects");
    CGRegionEnumeratorRelease(ren);
    CGRegionRelease(reg_inter);
    CGRegionRelease(reg_b);
    CGRegionRelease(reg_a);

    void *sh0 = shape_empty();
    CHECK(shape_is_empty(sh0), "shape_empty");
    void *sh1 = shape_alloc_bounds((CGRect){ { 0, 0 }, { 20, 30 } });
    void *sh2 = shape_alloc_bounds((CGRect){ { 10, 10 }, { 40, 50 } });
    void *shu = shape_union(sh1, sh2);
    CHECK(!shape_is_empty(shu) && fabs(shape_bounds(shu).size.width - 50.0) < 1e-6, "shape_union bounds");
    shape_free(shu);
    shape_free(sh2);
    shape_free(sh1);
    shape_free(sh0);
    return 1;
}

static int test_display_cgs_windowserver(void) {
    /* Display & Screenshots */
    CGRect disp_bounds = { { 0, 0 }, { 0, 0 } };
    CHECK(CGSGetDisplayBounds(1, &disp_bounds) == kCGErrorSuccess, "CGSGetDisplayBounds");
    CHECK(disp_bounds.size.width >= 320.0 && disp_bounds.size.height >= 200.0, "display size plausible");

    CGImageRef sub_shot = CGDisplayCreateImageForRect(1, (CGRect){ { 10, 10 }, { 64, 48 } });
    CHECK(sub_shot != NULL && CGImageGetData(sub_shot) != NULL, "CGDisplayCreateImageForRect");
    CGAdditionsRelease(sub_shot);

    void *mtl = CGDirectDisplayCopyCurrentMetalDevice(1);
    CHECK(mtl != NULL, "CGDirectDisplayCopyCurrentMetalDevice");
    CGAdditionsRelease(mtl);

    /* Cursor visibility, scale, seed & custom cursor registration */
    CHECK(CGCursorIsVisible() == 1, "cursor initially visible");
    int32_t seed0 = CGSCurrentCursorSeed();
    CHECK(CGSHideCursor(1) == kCGErrorSuccess && CGCursorIsVisible() == 0, "CGSHideCursor hides cursor");
    CHECK(CGSForceShowCursor(1) == kCGErrorSuccess && CGCursorIsVisible() == 1, "CGSForceShowCursor restores cursor");
    CHECK(CGSCurrentCursorSeed() > seed0, "cursor seed incremented");

    CHECK(CGSSetCursorScale(1, 2.5) == kCGErrorSuccess, "CGSSetCursorScale");
    CGFloat cscale = 0.0;
    CHECK(CGSGetCursorScale(1, &cscale) == kCGErrorSuccess && fabs(cscale - 2.5) < 1e-6, "CGSGetCursorScale 2.5");

    int32_t reg_seed = 0;
    CHECK(CGSRegisterCursorWithImages(1, "xcode.ibeam", true, true,
                                      (CGSize){ 16, 24 }, (CGPoint){ 8, 12 }, 2, 0.05, NULL, &reg_seed) == kCGErrorSuccess,
          "CGSRegisterCursorWithImages");
    size_t cdata_sz = 0;
    CHECK(CGSGetRegisteredCursorDataSize(1, "xcode.ibeam", &cdata_sz) == kCGErrorSuccess && cdata_sz == 16 * 24 * 4 * 2,
          "CGSGetRegisteredCursorDataSize exact");
    CGSize out_csz = { 0, 0 };
    CFArrayRef out_imgs = NULL;
    CHECK(CGSCopyRegisteredCursorImages(1, "xcode.ibeam", &out_csz, NULL, NULL, NULL, &out_imgs) == kCGErrorSuccess,
          "CGSCopyRegisteredCursorImages");
    CHECK_NEAR(out_csz.height, 24.0, 1e-6, "registered cursor height 24");
    CGAdditionsRelease((void *)out_imgs);
    CHECK(CGSRemoveRegisteredCursor(1, "xcode.ibeam") == kCGErrorSuccess, "CGSRemoveRegisteredCursor");

    /* Spaces lifecycle */
    CGSSpaceID sp = CGSSpaceCreate(1, 0, NULL);
    CHECK(sp >= 100, "CGSSpaceCreate");
    CGSSpaceSetAbsoluteLevel(1, sp, 7);
    CHECK(CGSSpaceGetAbsoluteLevel(1, sp) == 7, "CGSSpaceGetAbsoluteLevel 7");
    CFStringRef sp_name = CGSSpaceCopyName(1, sp);
    CHECK(sp_name != NULL && strstr(CGAdditionsStringGetCString(sp_name), "Space") != NULL, "CGSSpaceCopyName");
    CGAdditionsRelease((void *)sp_name);
    CGSSpaceDestroy(1, sp);

    /* Windows, hit-testing, transform & hotkeys */
    CGWindowID hit_wid = 0;
    CGSConnectionID hit_cid = 0;
    CGPoint local_pt = { 0, 0 };
    CGPoint probe_pt = { 200.0, 200.0 };
    CHECK(CGSFindWindowAndOwner(1, 0, 0, 0, &probe_pt, &local_pt, &hit_wid, &hit_cid) == kCGErrorSuccess,
          "CGSFindWindowAndOwner");
    CHECK(hit_wid == 9 && hit_cid == 1, "hit default workspace window 9");

    CGAffineTransform win_xf = { 1.0, 0.0, 0.0, 1.0, 50.0, 75.0 };
    CHECK(CGSSetWindowTransformAtPlacement(1, 9, win_xf) == kCGErrorSuccess, "CGSSetWindowTransformAtPlacement");
    CGAffineTransform got_xf = { 0 };
    CHECK(CGSGetWindowTransformAtPlacement(1, 9, &got_xf) == kCGErrorSuccess &&
          CGAffineTransformEqualToTransform(win_xf, got_xf), "CGSGetWindowTransformAtPlacement");

    CHECK(CGSSetGlobalHotKeyOperatingMode(1, 1) == kCGErrorSuccess, "CGSSetGlobalHotKeyOperatingMode");
    uint32_t hk_mode = 0;
    CHECK(CGSGetGlobalHotKeyOperatingMode(1, &hk_mode) == kCGErrorSuccess && hk_mode == 1,
          "CGSGetGlobalHotKeyOperatingMode");
    CHECK(CGSSetHotKeyWithExclusion(1, 77, 0, 36, 0x100000ULL, 0) == kCGErrorSuccess, "CGSSetHotKeyWithExclusion");
    CHECK(CGSIsHotKeyEnabled(1, 77) == true, "hotkey 77 enabled");
    CHECK(CGSSetHotKeyEnabled(1, 77, false) == kCGErrorSuccess && !CGSIsHotKeyEnabled(1, 77), "hotkey 77 disabled");
    CHECK(CGSRemoveHotKey(1, 77) == kCGErrorSuccess, "hotkey 77 removed");

    /* BoundingShape, EventTap & CPS */
    CGSBoundingShapeRef bsh = CGSBoundingShapeCreate();
    CGSBoundingShapeAddRect(bsh, (CGRect){ { 0, 0 }, { 10, 20 } });
    CGSBoundingShapeAddRect(bsh, (CGRect){ { 10, 20 }, { 30, 40 } });
    CGRect bsh_r = { { 0, 0 }, { 0, 0 } };
    CGSBoundingShapeGetBounds(bsh, &bsh_r);
    CHECK_NEAR(bsh_r.size.width, 40.0, 1e-6, "CGSBoundingShape union width 40");
    CHECK_NEAR(bsh_r.size.height, 60.0, 1e-6, "CGSBoundingShape union height 60");
    CGSBoundingShapeRelease(bsh);

    CFMachPortRef tap = CGSEventTapCreate(1, 0, 0, 0xFFULL, NULL, NULL);
    CHECK(tap != NULL && CGEventTapIsEnabled(tap) == true, "CGSEventTapCreate enabled");
    CGSSetEventTapTimeout(tap, 2.0);
    CGAdditionsRelease(tap);

    pid_t pid = 0;
    CHECK(CGSConnectionGetPID(1, &pid) == kCGErrorSuccess && pid == getpid(), "CGSConnectionGetPID");

    uint32_t psn[2] = { 99, 99 };
    CHECK(CPSGetKeyFocusProcess(psn) == kCGErrorSuccess && psn[0] == 0 && psn[1] == 2, "CPSGetKeyFocusProcess");
    return 1;
}

static int test_swift_overlay_abi(void) {
    void *lib = dlopen("./libCoreGraphics_additions.so", RTLD_NOW);
    CHECK(lib != NULL, "dlopen libCoreGraphics_additions.so");

    typedef CGColorRef (*fn_clear_t)(void);
    fn_clear_t fn_clear = (fn_clear_t)dlsym(lib, "_$sSo10CGColorRefa12CoreGraphicsE5clearABvgZ");
    CHECK(fn_clear != NULL, "resolve _$sSo10CGColorRefa12CoreGraphicsE5clearABvgZ");
    CGColorRef clr = fn_clear();
    CHECK(clr != NULL && CGAdditionsColorGetNumberOfComponents(clr) == 4, "Swift CGColor.clear 4 components");
    CHECK_NEAR(CGAdditionsColorGetComponents(clr)[3], 0.0, 1e-9, "Swift CGColor.clear alpha == 0");

    typedef void (*fn_add_rect_t)(CGRect, CGAffineTransform, CGMutablePathRef);
    fn_add_rect_t fn_add_rect = (fn_add_rect_t)dlsym(
        lib, "_$sSo16CGMutablePathRefa12CoreGraphicsE7addRect_9transformySo6CGRectV_So17CGAffineTransformVtF");
    CHECK(fn_add_rect != NULL, "resolve CGMutablePath.addRect");
    CGMutablePathRef mp = CGAdditionsPathCreateMutable();
    CGAffineTransform id_xf = { 1, 0, 0, 1, 0, 0 };
    fn_add_rect((CGRect){ { 0, 0 }, { 50, 40 } }, id_xf, mp);
    CHECK(CGAdditionsPathGetElementCount(mp) == 5, "Swift CGMutablePath.addRect appended 5 cmds");

    typedef void (*fn_add_ellipse_t)(CGRect, CGAffineTransform, CGMutablePathRef);
    fn_add_ellipse_t fn_add_ellipse = (fn_add_ellipse_t)dlsym(
        lib, "_$sSo16CGMutablePathRefa12CoreGraphicsE10addEllipse2in9transformySo6CGRectV_So17CGAffineTransformVtF");
    CHECK(fn_add_ellipse != NULL, "resolve CGMutablePath.addEllipse");
    fn_add_ellipse((CGRect){ { 0, 0 }, { 20, 20 } }, id_xf, mp);
    CHECK(CGAdditionsPathGetElementCount(mp) == 15, "Swift CGMutablePath.addEllipse appended 10 cmds");
    CGAdditionsRelease(mp);

    CHECK(dlsym(lib, "_$sSo6CGRectVSQ12CoreGraphicsMc") != NULL, "CGRect: Equatable Mc");
    CHECK(dlsym(lib, "_$sSo6CGSizeVSE12CoreGraphicsMc") != NULL, "CGSize: Encodable Mc");
    CHECK(dlsym(lib, "_$sSo6CGSizeVSe12CoreGraphicsMc") != NULL, "CGSize: Decodable Mc");
    dlclose(lib);
    return 1;
}

static void *stress_worker(void *arg) {
    int tid = (int)(intptr_t)arg;
    for (int i = 0; i < 100; ++i) {
        CGColorSpaceRef sp = CGColorSpaceCreateWithID((uint32_t)((tid + i) % 12));
        CGColorRef c = CGColorCreateSRGB(0.2, 0.4, 0.6, 1.0);
        CGColorRef m = CGColorCreateCopyByMatchingToColorSpace(sp, kCGRenderingIntentDefault, c, NULL);
        CGPathRef p = CGPathCreateWithRoundedRect((CGRect){ { i, tid }, { 40, 30 } }, 4.0, 4.0, NULL);
        CGRegionRef r = CGRegionCreateWithRect((CGRect){ { 0, 0 }, { 20 + i, 20 + tid } });
        CGSSpaceID sid = CGSSpaceCreate(1, 0, NULL);
        CGSSpaceDestroy(1, sid);
        CGRegionRelease(r);
        CGAdditionsRelease((void *)p);
        CGAdditionsRelease(m);
        CGAdditionsRelease(c);
        CGAdditionsRelease(sp);
    }
    return NULL;
}

static int test_multithreaded_stress(void) {
    pthread_t threads[8];
    for (int i = 0; i < 8; ++i) {
        CHECK(pthread_create(&threads[i], NULL, stress_worker, (void *)(intptr_t)i) == 0, "spawn worker");
    }
    for (int i = 0; i < 8; ++i) {
        CHECK(pthread_join(threads[i], NULL) == 0, "join worker");
    }
    return 1;
}

static int test_all_348_xcode_symbols_dlsym(void) {
    void *lib = dlopen("./libCoreGraphics_additions.so", RTLD_NOW);
    CHECK(lib != NULL, "dlopen ./libCoreGraphics_additions.so");

    size_t count = sizeof(kExpectedMachOSymbols) / sizeof(kExpectedMachOSymbols[0]);
    CHECK(count == 348, "exact 348 Xcode + Developer + SystemResources CoreGraphics gap symbols");

    for (size_t i = 0; i < count; ++i) {
        const char *macho_sym = kExpectedMachOSymbols[i];
        void *addr_macho = dlsym(lib, macho_sym);
        if (!addr_macho) {
            fprintf(stderr, "  [MISSING MACHO SYM] %s\n", macho_sym);
        }
        CHECK(addr_macho != NULL, macho_sym);

        if (macho_sym[0] == '_') {
            const char *elf_sym = macho_sym + 1;
            void *addr_elf = dlsym(lib, elf_sym);
            if (!addr_elf) {
                fprintf(stderr, "  [MISSING ELF SYM] %s\n", elf_sym);
            }
            CHECK(addr_elf != NULL, elf_sym);
        }
    }
    dlclose(lib);
    return 1;
}

static int test_tcc_permissions_and_window_list(void) {
    CHECK(CGPreflightScreenCaptureAccess() == true, "ScreenCapture preflight");
    CHECK(CGRequestScreenCaptureAccess() == true, "ScreenCapture request");
    CHECK(CGPreflightListenEventAccess() == true, "ListenEvent preflight");
    CHECK(CGRequestListenEventAccess() == true, "ListenEvent request");
    CHECK(CGPreflightPostEventAccess() == true, "PostEvent preflight");
    CHECK(CGRequestPostEventAccess() == true, "PostEvent request");

    CFArrayRef winfo = CGWindowListCopyWindowInfo(0, 0);
    CHECK(winfo != NULL, "CGWindowListCopyWindowInfo non-null");
    CFArrayRef wdesc = CGWindowListCreateDescriptionFromArray(winfo);
    CHECK(wdesc != NULL, "CGWindowListCreateDescriptionFromArray");
    CGImageRef comp = CGWindowListCreateImageFromArray((CGRect){ { 0, 0 }, { 128, 96 } }, winfo, 0);
    CHECK(comp != NULL && CGImageGetData(comp) != NULL, "CGWindowListCreateImageFromArray");
    CHECK(CGShieldingWindowID(1) == 0, "CGShieldingWindowID == 0");

    CGAdditionsRelease(comp);
    CGAdditionsRelease((void *)wdesc);
    CGAdditionsRelease((void *)winfo);
    return 1;
}

static int test_display_queries_and_colorspace_caps(void) {
    CHECK_NEAR(CGDisplayRotation(1), 0.0, 1e-9, "CGDisplayRotation == 0");
    CHECK(CGDisplayUnitNumber(1) == 0U && CGDisplayUnitNumber(2) == 1U, "CGDisplayUnitNumber");
    CHECK(CGDisplayIsActive(1) == 1 && CGDisplayIsOnline(1) == 1, "display active & online");
    CHECK(CGDisplayIsBuiltin(1) == 1 && CGDisplayIsBuiltin(2) == 0, "builtin primary display");
    CHECK(CGDisplayUsesOpenGLAcceleration(1) == 1, "OpenGL/GPU acceleration flag");

    CGColorSpaceRef p3 = CGColorSpaceCreateWithID(5);
    unsigned char tbl[3] = { 10, 20, 30 };
    CGColorSpaceRef idx = CGColorSpaceCreateIndexed(p3, 0, tbl);
    CHECK(CGColorSpaceSupportsOutput(p3) == true, "RGB supports output");
    CHECK(CGColorSpaceIsICCCompatible(p3) == true, "RGB ICC compatible");
    CHECK(CGColorSpaceSupportsOutput(idx) == false, "Indexed does not support output");
    CHECK(CGColorSpaceIsICCCompatible(idx) == false, "Indexed not ICC compatible");

    CGColorConversionInfoRef ci = CGColorConversionInfoCreateWithOptions(p3, p3, NULL);
    CHECK(ci != NULL, "CGColorConversionInfoCreateWithOptions");
    CGAdditionsRelease(ci);
    CGAdditionsRelease(idx);
    CGAdditionsRelease(p3);
    return 1;
}

static int test_pdf_tagged_structure_and_context_reset(void) {
    CHECK(strcmp(CGPDFTagTypeGetName(100), "Document") == 0, "tag 100 Document");
    CHECK(strcmp(CGPDFTagTypeGetName(200), "P") == 0, "tag 200 P");
    CHECK(strcmp(CGPDFTagTypeGetName(202), "H1") == 0, "tag 202 H1");
    CHECK(strcmp(CGPDFTagTypeGetName(700), "Figure") == 0, "tag 700 Figure");

    CGRect box = { { 0, 0 }, { 400, 300 } };
    CGContextRef pdf = CGPDFContextCreateWithURL(NULL, &box, NULL);
    const uint8_t xmp[] = "<x:xmpmeta/>";
    CFDataRef meta = CGAdditionsDataCreate(xmp, sizeof(xmp) - 1);
    CGPDFContextAddDocumentMetadata(pdf, meta);
    CGPDFContextBeginPage(pdf, NULL);
    CGPDFContextBeginTag(pdf, 100, NULL);
    CGPDFContextBeginTag(pdf, 200, NULL);
    CGPDFContextEndTag(pdf);
    CGPDFContextEndTag(pdf);
    CGPDFContextEndPage(pdf);
    CGAdditionsRelease((void *)meta);

    /* Context state mutation + CGContextResetState */
    CGContextSetFontSmoothingStyle(pdf, 99U);
    CHECK(CGContextGetFontSmoothingStyle(pdf) == 99U, "mutated smoothing style 99");
    CGContextResetState(pdf);
    CHECK(CGContextGetFontSmoothingStyle(pdf) == 16U, "CGContextResetState restored default 16");
    CGAdditionsRelease(pdf);
    return 1;
}

static int test_stderr_diagnostic_logging(void) {
    /* Capture stderr through pipe while logging is enabled */
    int pfd[2];
    CHECK(pipe(pfd) == 0, "create stderr capture pipe");
    fflush(stderr);
    int saved_err = dup(STDERR_FILENO);
    CHECK(saved_err >= 0, "dup stderr");
    CHECK(dup2(pfd[1], STDERR_FILENO) >= 0, "redirect stderr");
    close(pfd[1]);

    CGStubSetLoggingEnabled(true);
    CHECK(CGStubIsLoggingEnabled() == true, "logging enabled");
    (void)CGFloatIsValid(3.14);
    fflush(stderr);
    CGStubSetLoggingEnabled(false);

    CHECK(dup2(saved_err, STDERR_FILENO) >= 0, "restore stderr");
    close(saved_err);

    char buf[256] = { 0 };
    ssize_t n = read(pfd[0], buf, sizeof(buf) - 1);
    close(pfd[0]);
    CHECK(n > 0 && strstr(buf, "[CoreGraphics-gap] CGFloatIsValid:") != NULL,
          "structured diagnostic emitted to stderr");
    return 1;
}

static int test_colorspace_hdr_linear_and_headroom(void) {
    CGColorSpaceRef p3 = CGColorSpaceCreateWithID(5);
    CGColorSpaceRef lin_p3 = CGColorSpaceCreateLinearized(p3);
    CGColorSpaceRef ext_lin_p3 = CGColorSpaceCreateExtendedLinearized(p3);
    CGColorSpaceRef hlg_p3 = CGColorSpaceCreateHLGBased(p3);
    CGColorSpaceRef pq_p3 = CGColorSpaceCreatePQBased(p3);
    CGColorSpaceRef cloned = CGColorSpaceClone(p3);

    CHECK(lin_p3 != NULL && !CGColorSpaceUsesExtendedRange(lin_p3), "linearized P3");
    CHECK(ext_lin_p3 != NULL && CGColorSpaceUsesExtendedRange(ext_lin_p3), "extended linearized P3");
    CHECK(hlg_p3 != NULL && CGColorSpaceIsHLGBased(hlg_p3) && CGColorSpaceUsesITUR_2100TF(hlg_p3), "HLG P3 + 2100TF");
    CHECK(pq_p3 != NULL && CGColorSpaceIsPQBased(pq_p3) && CGColorSpaceUsesITUR_2100TF(pq_p3), "PQ P3 + 2100TF");
    CHECK(!CGColorSpaceUsesITUR_2100TF(p3) && !CGColorSpaceIsLabBased(p3), "SDR P3 not 2100TF or Lab");
    CHECK(cloned != NULL && CGColorSpaceEqualToColorSpace(p3, cloned), "CGColorSpaceClone equal");

    CFDictionaryRef gtc = CGColorSpaceCopyFlexGTCInfo(pq_p3);
    CHECK(gtc != NULL && CGColorSpaceCopyFlexGTCInfo(p3) == NULL, "FlexGTCInfo only on HDR");
    CGAdditionsRelease((void *)gtc);

    CGColorRef def_col = CGColorSpaceCopyDefaultColor(p3);
    CHECK(def_col != NULL && fabs(CGColorGetContentHeadroom(def_col) - 1.0f) < 1e-5, "SDR default color headroom 1.0");
    CGColorRef hdr_col = CGColorCreateWithContentHeadroom(6.5f, ext_lin_p3, 2.0, 1.5, 0.5, 1.0);
    CHECK(hdr_col != NULL && fabs(CGColorGetContentHeadroom(hdr_col) - 6.5f) < 1e-5, "HDR content headroom 6.5");

    CGAdditionsRelease(hdr_col);
    CGAdditionsRelease(def_col);
    CGAdditionsRelease(cloned);
    CGAdditionsRelease(pq_p3);
    CGAdditionsRelease(hlg_p3);
    CGAdditionsRelease(ext_lin_p3);
    CGAdditionsRelease(lin_p3);
    CGAdditionsRelease(p3);
    return 1;
}

static int test_context_edr_tonemapping_and_pdf_doc(void) {
    CGContextRef ctx = CGAdditionsBitmapContextCreate(64, 64, NULL);
    CHECK_NEAR(CGContextGetEDRTargetHeadroom(ctx), 1.0, 1e-6, "default EDR headroom 1.0");
    CGContextSetEDRTargetHeadroom(ctx, 2.0f);
    CHECK_NEAR(CGContextGetEDRTargetHeadroom(ctx), 2.0, 1e-6, "updated EDR headroom 2.0");

    CGImageRef sdr_img = CGAdditionsImageCreate(16, 16, kCGImageAlphaPremultipliedLast, NULL);
    CGImageRef hdr_img = CGImageCreateWithContentHeadroom(4.0f, sdr_img);
    CHECK(hdr_img != NULL && fabs(CGImageGetContentHeadroom(hdr_img) - 4.0f) < 1e-5, "HDR image headroom 4.0");
    CHECK(CGImageShouldToneMap(hdr_img) && !CGImageShouldToneMap(sdr_img), "CGImageShouldToneMap");
    CHECK(CGImageContainsImageSpecificToneMappingMetadata(hdr_img), "tone mapping metadata flag");
    CHECK(CGImageGetContentAverageLightLevel(hdr_img) > 100.0f, "average light level");
    CHECK(CGContextDrawImageApplyingToneMapping(ctx, (CGRect){ { 0, 0 }, { 64, 64 } }, hdr_img, 1, NULL),
          "CGContextDrawImageApplyingToneMapping");

    CHECK(CGPDFDocumentGetOutline(NULL) == NULL, "PDF outline null safe");
    CHECK(CGPDFDocumentGetAccessPermissions((CGPDFDocumentRef)0x1) == 0xFFFFFFFFU, "PDF permissions");
    CHECK(CGPDFDocumentIsLinearized(NULL) == false, "PDF linearized false");

    CGAdditionsRelease(hdr_img);
    CGAdditionsRelease(sdr_img);
    CGAdditionsRelease(ctx);
    return 1;
}

static int test_image_hdr_and_path_decasteljau_boolean(void) {
    CGImageRef rgba = CGAdditionsImageCreate(8, 8, kCGImageAlphaPremultipliedLast, NULL);
    CGImageRef rgbx = CGAdditionsImageCreate(8, 8, kCGImageAlphaNoneSkipLast, NULL);
    CHECK(CGImageHasAlpha(rgba) == true && CGImageHasAlpha(rgbx) == false, "CGImageHasAlpha");
    CHECK(CGImageBackedByIOSurface(rgba) == false, "CGImageBackedByIOSurface default false");
    CFStringRef ut = CGImageGetUtType(rgba);
    CHECK(ut != NULL, "CGImageGetUtType");
    CGAdditionsRelease((void *)ut);
    CGAdditionsRelease(rgbx);
    CGAdditionsRelease(rgba);

    /* Rounded rect has 4 cubic Bezier corners -> De Casteljau flattening converts curves into >10 line segments */
    CGPathRef rrect = CGPathCreateWithRoundedRect((CGRect){ { 0, 0 }, { 100, 80 } }, 20.0, 20.0, NULL);
    CGPathRef flat = CGPathCreateCopyByFlattening(rrect, 0.25);
    CHECK(flat != NULL && CGAdditionsPathGetElementCount(flat) > 20, "De Casteljau flattening subdivided curves");

    CGPathRef rrect2 = CGPathCreateWithRoundedRect((CGRect){ { 200, 200 }, { 40, 40 } }, 0.0, 0.0, NULL);
    CGPathRef united = CGPathCreateCopyByUnioningPath(rrect, rrect2, false);
    CHECK(united != NULL && CGAdditionsPathGetElementCount(united) == 15, "unioned 2 subpaths (10 + 5)");

    CFArrayRef comps = CGPathCreateSeparateComponents(united, false);
    CHECK(comps != NULL, "CGPathCreateSeparateComponents");

    CGMutablePathRef arc_p = CGAdditionsPathCreateMutable();
    CGPathAddRelativeArc(arc_p, NULL, 50.0, 50.0, 25.0, 0.0, 3.14159265);
    CHECK(CGAdditionsPathGetElementCount(arc_p) >= 5, "CGPathAddRelativeArc segments");

    CGAdditionsRelease(arc_p);
    CGAdditionsRelease((void *)comps);
    CGAdditionsRelease((void *)united);
    CGAdditionsRelease((void *)rrect2);
    CGAdditionsRelease((void *)flat);
    CGAdditionsRelease((void *)rrect);
    return 1;
}

static int test_coredevice_displaymode_uuid_and_scroll(void) {
    CHECK(kCGDisplayShowDuplicateLowResolutionModes != NULL, "kCGDisplayShowDuplicateLowResolutionModes");
    CHECK(CGDisplayIsAsleep(1) == 0, "CGDisplayIsAsleep == 0");
    CHECK(CGDisplayModeGetTypeID() != 0, "CGDisplayModeGetTypeID");

    CGDisplayModeRef mode = CGAdditionsDisplayModeCreate(1512, 982, 3024, 1964, 120.0);
    CHECK(mode != NULL, "CGAdditionsDisplayModeCreate");
    CHECK(CGDisplayModeGetPixelHeight(mode) == 1964, "CGDisplayModeGetPixelHeight 1964");
    CHECK(CGDisplayModeGetIOFlags(mode) == 0x07U, "CGDisplayModeGetIOFlags");
    CHECK(CGDisplayModeGetIODisplayModeID(mode) == 1, "CGDisplayModeGetIODisplayModeID");
    CHECK(CGDisplayModeIsUsableForDesktopGUI(mode) == true, "CGDisplayModeIsUsableForDesktopGUI");
    CGAdditionsRelease(mode);

    CFUUIDRef uuid = CGSCopyDisplayUUID(7);
    CHECK(uuid != NULL && CGDisplayGetDisplayIDFromUUID(uuid) == 7U, "DisplayID <-> UUID lossless round-trip");
    CGAdditionsRelease((void *)uuid);

    CFDictionaryRef info = CGSCopyDisplayInfoDictionary(1);
    CHECK(info != NULL, "CGSCopyDisplayInfoDictionary");
    CGAdditionsRelease((void *)info);

    CGEventRef scroll = CGEventCreateScrollWheelEvent2(NULL, 0, 2, -12, 4, 0);
    CHECK(scroll != NULL, "CGEventCreateScrollWheelEvent2");
    CGAdditionsRelease(scroll);
    return 1;
}

static int test_cgs_window_levels_alpha_and_onscreen_lists(void) {
    uint32_t ndisp = 0;
    CGDirectDisplayID dlist[4] = { 0 };
    CHECK(CGSGetNumberOfDisplays(&ndisp) == kCGErrorSuccess && ndisp == 1U, "CGSGetNumberOfDisplays == 1");
    CHECK(CGSGetActiveDisplayList(4, dlist, &ndisp) == kCGErrorSuccess && dlist[0] == 1U, "CGSGetActiveDisplayList");

    CHECK(CGSSetWindowLevel(1, 9, 25) == kCGErrorSuccess, "CGSSetWindowLevel 25");
    int32_t wlvl = 0;
    CHECK(CGSGetWindowLevel(1, 9, &wlvl) == kCGErrorSuccess && wlvl == 25, "CGSGetWindowLevel == 25");

    CHECK(CGSSetWindowAlpha(1, 9, 0.75f) == kCGErrorSuccess, "CGSSetWindowAlpha 0.75");
    float walpha = 0.0f;
    CHECK(CGSGetWindowAlpha(1, 9, &walpha) == kCGErrorSuccess && fabs(walpha - 0.75f) < 1e-5,
          "CGSGetWindowAlpha == 0.75");
    CHECK(CGSSetWindowOpacity(1, 9, false) == kCGErrorSuccess, "CGSSetWindowOpacity");
    CHECK(CGSFlushWindowContentRegion(1, 9, NULL) == kCGErrorSuccess, "CGSFlushWindowContentRegion");

    int32_t wcnt = 0;
    CGWindowID wids[16] = { 0 };
    CHECK(CGSGetOnScreenWindowCount(1, 0, &wcnt) == kCGErrorSuccess && wcnt >= 1, "CGSGetOnScreenWindowCount");
    CHECK(CGSGetOnScreenWindowList(1, 0, 16, wids, &wcnt) == kCGErrorSuccess && wids[0] == 9U,
          "CGSGetOnScreenWindowList includes workspace window 9");
    CHECK(CGSGetWorkspaceWindowList(1, 1, 16, wids, &wcnt) == kCGErrorSuccess && wcnt >= 1,
          "CGSGetWorkspaceWindowList");
    return 1;
}

typedef struct PDFScanCapture {
    CGPDFBoolean got_bool;
    CGPDFInteger got_int;
    CGPDFReal    got_real;
    char         got_name[32];
    char         got_str[32];
    int          ops_fired;
} PDFScanCapture;

static void pdf_op_rg_cb(CGPDFScannerRef sc, void *info) {
    PDFScanCapture *cap = (PDFScanCapture *)info;
    CGPDFArrayRef arr = NULL;
    CGPDFStringRef sref = NULL;
    const char *nm = NULL;
    if (CGPDFScannerPopArray(sc, &arr) &&
        CGPDFScannerPopString(sc, &sref) &&
        CGPDFScannerPopName(sc, &nm) &&
        CGPDFScannerPopNumber(sc, &cap->got_real) &&
        CGPDFScannerPopInteger(sc, &cap->got_int) &&
        CGPDFScannerPopBoolean(sc, &cap->got_bool)) {
        snprintf(cap->got_name, sizeof(cap->got_name), "%s", nm ? nm : "");
        snprintf(cap->got_str, sizeof(cap->got_str), "%s", sref ? (const char *)sref : "");
        cap->ops_fired++;
    }
}

static int test_calibrated_lab_devicen_and_typeids(void) {
    CHECK(CGColorSpaceGetTypeID() != 0 && CGContextGetTypeID() != 0 && CGDataConsumerGetTypeID() != 0,
          "ColorSpace/Context/DataConsumer TypeIDs");

    CGFloat wp[3] = { 0.9505, 1.0, 1.0890 };
    CGFloat bp[3] = { 0.0, 0.0, 0.0 };
    CGFloat lab_range[4] = { -128.0, 127.0, -128.0, 127.0 };
    CGFloat rgb_gamma[3] = { 1.0, 1.0, 1.0 };

    CGColorSpaceRef lab = CGColorSpaceCreateLab(wp, bp, lab_range);
    CHECK(lab != NULL && CGColorSpaceIsLabBased(lab) == true, "Lab color space created & IsLabBased");

    CGColorSpaceRef cgray = CGColorSpaceCreateCalibratedGray(wp, bp, 2.2);
    CHECK(cgray != NULL && CGColorSpaceGetProcessColorModel(cgray) == kCGColorSpaceModelMonochrome,
          "CalibratedGray monochrome");

    CGColorSpaceRef crgb = CGColorSpaceCreateCalibratedRGB(wp, bp, rgb_gamma, NULL);
    CHECK(crgb != NULL && CGColorSpaceGetProcessColorModel(crgb) == kCGColorSpaceModelRGB,
          "CalibratedRGB");

    CGColorSpaceRef devn = CGColorSpaceCreateDeviceN(5, crgb, NULL);
    CHECK(devn != NULL && CGAdditionsColorSpaceGetNumberOfComponents(devn) == 5, "DeviceN 5-channel");
    CHECK(CGColorSpaceGetAlternateColorSpace(devn) == crgb, "DeviceN alternate space");

    CGColorSpaceRef pq = CGColorSpaceCreateWithID(11);
    CHECK(CGColorSpaceSupportsHighDynamicRange(pq) && !CGColorSpaceSupportsHighDynamicRange(cgray),
          "CGColorSpaceSupportsHighDynamicRange");

    CGAdditionsRelease(pq);
    CGAdditionsRelease(devn);
    CGAdditionsRelease(crgb);
    CGAdditionsRelease(cgray);
    CGAdditionsRelease(lab);
    return 1;
}

static int test_pdf_rpn_scanner_and_operator_table(void) {
    CGPDFOperatorTableRef tbl = CGPDFOperatorTableCreate();
    CHECK(tbl != NULL, "CGPDFOperatorTableCreate");
    CGPDFOperatorTableSetCallback(tbl, "TEST_OP", pdf_op_rg_cb);

    CGPDFContentStreamRef cs = CGAdditionsPDFContentStreamCreateWithCommands(
        "% PDF comment line\ntrue 42 3.25 /DeviceRGB (Hello PDF) [ 10 20 ] TEST_OP\n");
    CHECK(cs != NULL, "CGAdditionsPDFContentStreamCreateWithCommands");
    CFArrayRef streams = CGPDFContentStreamGetStreams(cs);
    CHECK(streams != NULL, "CGPDFContentStreamGetStreams");
    CGAdditionsRelease((void *)streams);

    PDFScanCapture cap;
    memset(&cap, 0, sizeof(cap));
    CGPDFScannerRef sc = CGPDFScannerCreate(cs, tbl, &cap);
    CHECK(sc != NULL && CGPDFScannerGetContentStream(sc) == cs, "CGPDFScannerCreate & GetContentStream");
    CHECK(CGPDFScannerScan(sc) == true, "CGPDFScannerScan succeeded");
    CHECK(cap.ops_fired == 1, "PDF operator callback fired once");
    CHECK(cap.got_bool == 1 && cap.got_int == 42, "popped bool=true and int=42");
    CHECK_NEAR(cap.got_real, 3.25, 1e-6, "popped real=3.25");
    CHECK(strcmp(cap.got_name, "DeviceRGB") == 0, "popped /DeviceRGB");
    CHECK(strcmp(cap.got_str, "Hello PDF") == 0, "popped (Hello PDF)");

    CGPDFScannerRelease(sc);
    CGPDFContentStreamRelease(cs);
    CGPDFOperatorTableRelease(tbl);
    return 1;
}

static int test_display_stream_lifecycle_and_constants(void) {
    CHECK(kCGDisplayStreamSourceRect != NULL && kCGDisplayStreamDestinationRect != NULL &&
          kCGDisplayStreamMinimumFrameTime != NULL && kCGDisplayStreamYCbCrMatrix != NULL,
          "kCGDisplayStream* constants");
    CHECK(CGDisplayStreamGetTypeID() != 0 && CGDisplayStreamUpdateGetTypeID() != 0,
          "DisplayStream TypeIDs");

    CGDisplayStreamRef ds = CGDisplayStreamCreate(1, 1280, 720, 0x42475241 /* 'BGRA' */, NULL, NULL);
    CHECK(ds != NULL && CGDisplayStreamGetRunLoopSource(ds) != NULL, "CGDisplayStreamCreate + RunLoopSource");
    CHECK(CGDisplayStreamStart(ds) == kCGErrorSuccess, "CGDisplayStreamStart");
    CHECK(CGDisplayStreamStart(ds) == kCGErrorInvalidOperation, "double start rejected");
    CHECK(CGDisplayStreamStop(ds) == kCGErrorSuccess, "CGDisplayStreamStop");
    CHECK(CGDisplayStreamStop(ds) == kCGErrorInvalidOperation, "double stop rejected");
    CGAdditionsRelease(ds);
    return 1;
}

static int test_display_stream_update_merge_and_rects(void) {
    CGDisplayStreamUpdateRef u1 = CGAdditionsDisplayStreamUpdateCreate(
        (CGRect){ { 0, 0 }, { 100, 100 } }, 4.0, -2.0, 1);
    CGDisplayStreamUpdateRef u2 = CGAdditionsDisplayStreamUpdateCreate(
        (CGRect){ { 100, 100 }, { 50, 60 } }, 2.0, 5.0, 2);

    CGDisplayStreamUpdateRef merged = CGDisplayStreamUpdateCreateMergedUpdate(u1, u2);
    CHECK(merged != NULL, "CGDisplayStreamUpdateCreateMergedUpdate");
    size_t rcnt = 0;
    const CGRect *rects = CGDisplayStreamUpdateGetRects(merged, kCGDisplayStreamUpdateDirtyRects, &rcnt);
    CHECK(rects != NULL && rcnt == 2, "merged update has 2 dirty rects");
    CGFloat dx = 0.0, dy = 0.0;
    CGDisplayStreamUpdateGetMovedRectsDelta(merged, &dx, &dy);
    CHECK_NEAR(dx, 6.0, 1e-6, "merged move dx = 4 + 2 = 6");
    CHECK_NEAR(dy, 3.0, 1e-6, "merged move dy = -2 + 5 = 3");
    CHECK(CGDisplayStreamUpdateGetDropCount(merged) == 3, "merged drop count = 1 + 2 = 3");

    CGAdditionsRelease((void *)merged);
    CGAdditionsRelease((void *)u2);
    CGAdditionsRelease((void *)u1);
    return 1;
}

static int test_cgs_psn_window_properties_and_shadow(void) {
    uint32_t psn[2] = { 0, 2 };
    CGSConnectionID tcid = 0;
    CHECK(CGSGetConnectionIDForPSN(1, psn, &tcid) == kCGErrorSuccess && tcid == 1U,
          "CGSGetConnectionIDForPSN");

    CFMachPortRef tap = CGEventTapCreateForPSN(psn, 0, 0, 0xFFULL, NULL, NULL);
    CHECK(tap != NULL && CGEventTapIsEnabled(tap), "CGEventTapCreateForPSN");
    CGAdditionsRelease(tap);

    int32_t wcnt = 0;
    CGWindowID wlist[8] = { 0 };
    CHECK(CGSGetWindowCount(1, 0, &wcnt) == kCGErrorSuccess && wcnt >= 1, "CGSGetWindowCount");
    CHECK(CGSGetWindowList(1, 0, 8, wlist, &wcnt) == kCGErrorSuccess && wlist[0] == 9U, "CGSGetWindowList");

    CFStringRef title_key = CGAdditionsStringCreate("kCGSWindowTitle");
    CFTypeRef title_val = NULL;
    CHECK(CGSCopyWindowProperty(1, 9, title_key, &title_val) == kCGErrorSuccess && title_val != NULL,
          "CGSCopyWindowProperty");
    CHECK(strcmp(CGAdditionsStringGetCString((CFStringRef)title_val), "Xcode Workspace") == 0,
          "window title property");
    CGAdditionsRelease((void *)title_val);
    CGAdditionsRelease((void *)title_key);

    CHECK(CGSSetWindowShadowAndRimParameters(1, 9, 12.0f, 0.5f, 0, 4, 1U) == kCGErrorSuccess,
          "CGSSetWindowShadowAndRimParameters");
    return 1;
}

int main(void) {
    printf("=== CoreGraphics Gap-Stub Test Suite ===\n");
    RUN_SUITE(test_logging_and_constants);
    RUN_SUITE(test_geometry_and_alignment);
    RUN_SUITE(test_colorspace_and_color_transforms);
    RUN_SUITE(test_context_gstate_clip_style_gradient_pdf);
    RUN_SUITE(test_image_path_font_region_shape);
    RUN_SUITE(test_display_cgs_windowserver);
    RUN_SUITE(test_swift_overlay_abi);
    RUN_SUITE(test_multithreaded_stress);
    RUN_SUITE(test_all_348_xcode_symbols_dlsym);
    RUN_SUITE(test_tcc_permissions_and_window_list);
    RUN_SUITE(test_display_queries_and_colorspace_caps);
    RUN_SUITE(test_pdf_tagged_structure_and_context_reset);
    RUN_SUITE(test_stderr_diagnostic_logging);
    RUN_SUITE(test_colorspace_hdr_linear_and_headroom);
    RUN_SUITE(test_context_edr_tonemapping_and_pdf_doc);
    RUN_SUITE(test_image_hdr_and_path_decasteljau_boolean);
    RUN_SUITE(test_coredevice_displaymode_uuid_and_scroll);
    RUN_SUITE(test_cgs_window_levels_alpha_and_onscreen_lists);
    RUN_SUITE(test_calibrated_lab_devicen_and_typeids);
    RUN_SUITE(test_pdf_rpn_scanner_and_operator_table);
    RUN_SUITE(test_display_stream_lifecycle_and_constants);
    RUN_SUITE(test_display_stream_update_merge_and_rects);
    RUN_SUITE(test_cgs_psn_window_properties_and_shadow);
    printf("----------------------------------------\n");
    printf("Suites passed: %d | Checks: %d total, %d failed\n",
           g_suites_passed, g_total_checks, g_failed_checks);
    return g_failed_checks == 0 ? 0 : 1;
}
