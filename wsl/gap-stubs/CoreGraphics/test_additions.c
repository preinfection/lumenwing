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

int main(void) {
    printf("=== CoreGraphics Gap-Stub Test Suite ===\n");
    RUN_SUITE(test_logging_and_constants);
    RUN_SUITE(test_geometry_and_alignment);
    RUN_SUITE(test_colorspace_and_color_transforms);
    printf("----------------------------------------\n");
    printf("Suites passed: %d | Checks: %d total, %d failed\n",
           g_suites_passed, g_total_checks, g_failed_checks);
    return g_failed_checks == 0 ? 0 : 1;
}
