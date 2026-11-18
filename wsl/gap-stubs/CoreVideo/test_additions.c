#include "CoreVideo_additions.h"

#include <math.h>
#include <stdint.h>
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
        printf("[PASS] %-50s (%d assertions)\n", #fn, g_total_checks - before); \
    } else { \
        printf("[FAIL] %-50s\n", #fn); \
    } \
} while (0)

/* ============================================================================
 * Suite 1: Constants, Host Clock & Structured Call Logging
 * ============================================================================ */
static int test_constants_and_host_clock(void) {
    CHECK(kCVZeroTime.timeValue == 0 && kCVZeroTime.timeScale == 1 && kCVZeroTime.flags == 0, "kCVZeroTime");
    CHECK((kCVIndefiniteTime.flags & kCVTimeIsIndefinite) != 0, "kCVIndefiniteTime");

    CHECK(strcmp(kCVImageBufferColorPrimaries_P3_D65, "P3_D65") == 0, "P3_D65");
    CHECK(strcmp(kCVImageBufferColorPrimaries_ITU_R_2020, "ITU_R_2020") == 0, "ITU_R_2020");
    CHECK(strcmp(kCVImageBufferICCProfileKey, "CVImageBufferICCProfile") == 0, "ICCProfileKey");
    CHECK(strcmp(kCVImageBufferHorizontalDisparityAdjustmentKey, "CVImageBufferHorizontalDisparityAdjustment") == 0, "HorizontalDisparity");
    CHECK(strcmp(kCVPixelBufferPlaneAlignmentKey, "PlaneAlignment") == 0, "PlaneAlignmentKey");
    CHECK(strcmp(kCVPixelBufferCGImageCompatibilityKey, "CGImageCompatibility") == 0, "CGImageCompatibilityKey");
    CHECK(strcmp(kCVPixelBufferIOSurfacePurgeableKey, "IOSurfacePurgeable") == 0, "IOSurfacePurgeableKey");
    CHECK(strcmp(kCVPixelBufferPoolAllocationThresholdKey, "AllocationThreshold") == 0, "AllocationThresholdKey");
    CHECK(strcmp(kCVPixelBufferPoolScanFreeIOSurfaces, "ScanFreeIOSurfaces") == 0, "ScanFreeIOSurfaces");
    CHECK(strcmp(kCVPixelBufferPoolScanUsedIOSurfaces, "ScanUsedIOSurfaces") == 0, "ScanUsedIOSurfaces");
    CHECK(strcmp(kCVMetalTextureUsage, "MetalTextureUsage") == 0, "kCVMetalTextureUsage");
    CHECK(strcmp(kCVPixelFormatComponentRange_VideoRange, "VideoRange") == 0, "VideoRange");
    CHECK(strcmp(kCVPixelFormatComponentRange_FullRange, "FullRange") == 0, "FullRange");
    CHECK(strcmp(kCVPixelFormatComponentRange_WideRange, "WideRange") == 0, "WideRange");
    CHECK(strcmp(kCVPixelFormatContainsAlpha, "ContainsAlpha") == 0, "ContainsAlpha");

    uint64_t c0 = CVAdditionsGetLoggedCallCount();
    uint64_t ht0 = CVGetCurrentHostTime();
    uint64_t ht1 = CVGetCurrentHostTime();
    CHECK(ht0 > 0ULL && ht1 >= ht0, "CVGetCurrentHostTime monotonic");
    CHECK_NEAR(CVGetHostClockFrequency(), 1e9, 1.0, "CVGetHostClockFrequency 1GHz");
    CHECK(CVGetHostClockMinimumTimeDelta() == 1U, "CVGetHostClockMinimumTimeDelta == 1");
    CHECK(CVAdditionsGetLoggedCallCount() >= c0 + 4ULL, "API calls recorded by logger");
    CHECK(strcmp(CVAdditionsGetLastLoggedFunction(), "CVGetHostClockMinimumTimeDelta") == 0, "last logged function name");
    return 1;
}

/* ============================================================================
 * Suite 2: CVPixelFormatDescription Registry
 * ============================================================================ */
static int test_pixel_format_descriptions(void) {
    CVDictionary *bgra = CVPixelFormatDescriptionCreateWithPixelFormatType(NULL, kCVPixelFormatType_32BGRA);
    CHECK(bgra != NULL, "32BGRA format description");
    bool hasAlpha = false, isRGB = false;
    int64_t bpp = 0, planes = -1;
    CHECK(CVDictionaryGetBool(bgra, kCVPixelFormatContainsAlpha, &hasAlpha) && hasAlpha, "BGRA hasAlpha");
    CHECK(CVDictionaryGetBool(bgra, kCVPixelFormatContainsRGB, &isRGB) && isRGB, "BGRA isRGB");
    CHECK(CVDictionaryGetInt(bgra, kCVPixelFormatBitsPerBlock, &bpp) && bpp == 32, "BGRA 32 bpp");
    CHECK(CVDictionaryGetInt(bgra, kCVPixelFormatPlanes, &planes) && planes == 0, "BGRA non-planar");
    CHECK(strcmp(CVDictionaryGetString(bgra, kCVPixelFormatComponentRange), "FullRange") == 0, "BGRA FullRange");
    CVDictionaryDestroy(bgra);

    CVDictionary *nv12 = CVPixelFormatDescriptionCreateWithPixelFormatType(NULL, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange);
    CHECK(nv12 != NULL, "420v format description");
    bool isYuv = false;
    CHECK(CVDictionaryGetBool(nv12, kCVPixelFormatContainsYCbCr, &isYuv) && isYuv, "420v isYCbCr");
    CHECK(CVDictionaryGetInt(nv12, kCVPixelFormatPlanes, &planes) && planes == 2, "420v 2 planes");
    CHECK(strcmp(CVDictionaryGetString(nv12, kCVPixelFormatComponentRange), "VideoRange") == 0, "420v VideoRange");
    CVDictionaryDestroy(nv12);

    CVDictionary *half64 = CVPixelFormatDescriptionCreateWithPixelFormatType(NULL, kCVPixelFormatType_64RGBAHalf);
    CHECK(half64 != NULL && strcmp(CVDictionaryGetString(half64, kCVPixelFormatComponentRange), "WideRange") == 0, "64RGBAHalf WideRange");
    CVDictionaryDestroy(half64);

    /* Custom format registration */
    CVDictionary *custom = CVDictionaryCreateMutable();
    CVDictionarySetString(custom, kCVPixelFormatName, "CustomBayer12");
    CVDictionarySetInt(custom, kCVPixelFormatBitsPerBlock, 16);
    CVPixelFormatDescriptionRegisterDescriptionWithPixelFormatType(custom, 0x42595232U);
    CVDictionaryDestroy(custom);

    CVDictionary *lookedUp = CVPixelFormatDescriptionCreateWithPixelFormatType(NULL, 0x42595232U);
    CHECK(lookedUp != NULL && strcmp(CVDictionaryGetString(lookedUp, kCVPixelFormatName), "CustomBayer12") == 0, "custom format roundtrip");
    CVDictionaryDestroy(lookedUp);
    return 1;
}

/* ============================================================================
 * Suite 3: Chunky CVPixelBuffer Allocation, Alignment, Extended Pixels & Locks
 * ============================================================================ */
static int test_pixel_buffer_chunky_bgra(void) {
    CHECK(CVPixelBufferGetTypeID() != 0UL, "CVPixelBufferGetTypeID");
    CVPixelBufferRef bad = NULL;
    CHECK(CVPixelBufferCreate(NULL, 0, 100, kCVPixelFormatType_32BGRA, NULL, &bad) == kCVReturnInvalidSize, "zero width rejected");
    CHECK(CVPixelBufferCreate(NULL, 100, 100, 0xDEADBEEFU, NULL, &bad) == kCVReturnInvalidPixelFormat, "invalid format rejected");

    CVDictionary *attrs = CVDictionaryCreateMutable();
    CVDictionarySetInt(attrs, kCVPixelBufferBytesPerRowAlignmentKey, 128);
    CVDictionarySetInt(attrs, kCVPixelBufferExtendedPixelsLeftKey, 8);
    CVDictionarySetInt(attrs, kCVPixelBufferExtendedPixelsRightKey, 8);
    CVDictionarySetInt(attrs, kCVPixelBufferExtendedPixelsTopKey, 4);
    CVDictionarySetInt(attrs, kCVPixelBufferExtendedPixelsBottomKey, 4);

    CVPixelBufferRef pb = NULL;
    CVReturn rc = CVPixelBufferCreate(NULL, 300, 200, kCVPixelFormatType_32BGRA, attrs, &pb);
    CVDictionaryDestroy(attrs);
    CHECK(rc == kCVReturnSuccess && pb != NULL, "CVPixelBufferCreate 300x200 BGRA");
    CHECK(CVPixelBufferGetWidth(pb) == 300U && CVPixelBufferGetHeight(pb) == 200U, "width & height");
    CHECK(CVPixelBufferGetPixelFormatType(pb) == kCVPixelFormatType_32BGRA, "pixelFormatType");
    CHECK(!CVPixelBufferIsPlanar(pb) && CVPixelBufferGetPlaneCount(pb) == 0U, "non-planar");
    CHECK((CVPixelBufferGetBytesPerRow(pb) % 128U) == 0U, "128-byte row stride alignment");
    CHECK(CVPixelBufferGetDataSize(pb) >= CVPixelBufferGetBytesPerRow(pb) * 208U, "dataSize accounts for extended rows");

    size_t el = 0, er = 0, et = 0, eb = 0;
    CVPixelBufferGetExtendedPixels(pb, &el, &er, &et, &eb);
    CHECK(el == 8U && er == 8U && et == 4U && eb == 4U, "extended pixel margins");

    /* BaseAddress must be NULL while unlocked */
    CHECK(CVPixelBufferGetBaseAddress(pb) == NULL, "unlocked baseAddress returns NULL");
    CHECK(CVPixelBufferLockBaseAddress(pb, 0) == kCVReturnSuccess, "lock baseAddress");
    uint32_t *px = (uint32_t *)CVPixelBufferGetBaseAddress(pb);
    CHECK(px != NULL, "locked baseAddress non-NULL");
    px[0] = 0xFFAABBCCU;
    px[299] = 0xFF112233U;
    CHECK(px[0] == 0xFFAABBCCU && px[299] == 0xFF112233U, "pixel write/readback");
    CHECK(CVPixelBufferFillExtendedPixels(pb) == kCVReturnSuccess, "fillExtendedPixels");

    CHECK(CVPixelBufferUnlockBaseAddress(pb, 0) == kCVReturnSuccess, "unlock baseAddress");
    CHECK(CVPixelBufferUnlockBaseAddress(pb, 0) == kCVReturnInvalidArgument, "extra unlock rejected");

    CVPixelBufferRetain(pb);
    CVPixelBufferRelease(pb);
    CVPixelBufferRelease(pb);
    return 1;
}

/* ============================================================================
 * Suite 4: Multi-Planar YUV Buffers (Bi-Planar NV12 '420v' & Tri-Planar 'y420')
 * ============================================================================ */
static int test_pixel_buffer_biplanar_nv12_and_triplanar_i420(void) {
    CVPixelBufferRef nv12 = NULL;
    CHECK(CVPixelBufferCreate(NULL, 1280, 720, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, NULL, &nv12) == kCVReturnSuccess, "create 1280x720 NV12");
    CHECK(CVPixelBufferIsPlanar(nv12) == 1 && CVPixelBufferGetPlaneCount(nv12) == 2U, "NV12 has 2 planes");
    CHECK(CVPixelBufferGetWidthOfPlane(nv12, 0) == 1280U && CVPixelBufferGetHeightOfPlane(nv12, 0) == 720U, "NV12 Y plane 1280x720");
    CHECK(CVPixelBufferGetWidthOfPlane(nv12, 1) == 640U && CVPixelBufferGetHeightOfPlane(nv12, 1) == 360U, "NV12 UV plane 640x360");
    CHECK(CVPixelBufferGetBytesPerRowOfPlane(nv12, 0) >= 1280U, "NV12 Y stride");
    CHECK(CVPixelBufferGetBytesPerRowOfPlane(nv12, 1) >= 1280U, "NV12 UV interleaved stride (640*2)");

    CVPixelBufferLockBaseAddress(nv12, 0);
    uint8_t *yPlane = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(nv12, 0);
    uint8_t *uvPlane = (uint8_t *)CVPixelBufferGetBaseAddressOfPlane(nv12, 1);
    CHECK(yPlane != NULL && uvPlane != NULL && uvPlane >= yPlane + 1280U * 720U, "non-overlapping Y and UV planes");
    memset(yPlane, 0xEB, 1280);
    memset(uvPlane, 0x80, 1280);
    CHECK(yPlane[1279] == 0xEB && uvPlane[0] == 0x80, "independent Y and UV plane memory");
    CVPixelBufferUnlockBaseAddress(nv12, 0);
    CVPixelBufferRelease(nv12);

    /* Odd dimensions 641x481 in tri-planar I420 -> chroma planes ceil(641/2)=321 x ceil(481/2)=241 */
    CVPixelBufferRef i420 = NULL;
    CHECK(CVPixelBufferCreate(NULL, 641, 481, kCVPixelFormatType_420YpCbCr8Planar, NULL, &i420) == kCVReturnSuccess, "create odd 641x481 I420");
    CHECK(CVPixelBufferGetPlaneCount(i420) == 3U, "I420 has 3 planes");
    CHECK(CVPixelBufferGetWidthOfPlane(i420, 1) == 321U && CVPixelBufferGetHeightOfPlane(i420, 1) == 241U, "ceil subsampled U plane 321x241");
    CHECK(CVPixelBufferGetWidthOfPlane(i420, 2) == 321U && CVPixelBufferGetHeightOfPlane(i420, 2) == 241U, "ceil subsampled V plane 321x241");
    CVPixelBufferRelease(i420);
    return 1;
}

/* ============================================================================
 * Suite 5: External Memory Wrappers & Release Callbacks
 * ============================================================================ */
typedef struct ReleaseTracker {
    int count;
    const void *last_ptr;
    size_t last_planes;
} ReleaseTracker;

static void on_chunky_release(void *refcon, const void *base) {
    ReleaseTracker *t = (ReleaseTracker *)refcon;
    t->count++;
    t->last_ptr = base;
}

static void on_planar_release(void *refcon, const void *dataPtr, size_t dataSize, size_t numPlanes, const void *planes[]) {
    (void)dataPtr;
    (void)dataSize;
    ReleaseTracker *t = (ReleaseTracker *)refcon;
    t->count++;
    t->last_planes = numPlanes;
    t->last_ptr = planes ? planes[0] : NULL;
}

static int test_pixel_buffer_external_bytes_and_planar_callbacks(void) {
    uint8_t *raw = (uint8_t *)calloc(64 * 64, 4);
    ReleaseTracker trk = {0, NULL, 0};
    CVPixelBufferRef pb = NULL;
    CHECK(CVPixelBufferCreateWithBytes(NULL, 64, 64, kCVPixelFormatType_32RGBA, raw, 256, on_chunky_release, &trk, NULL, &pb) == kCVReturnSuccess, "CreateWithBytes");
    CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    CHECK(CVPixelBufferGetBaseAddress(pb) == raw, "wraps caller pointer directly");
    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    CHECK(trk.count == 0, "not released while alive");
    CVPixelBufferRelease(pb);
    CHECK(trk.count == 1 && trk.last_ptr == raw, "release callback invoked with exact pointer");
    free(raw);

    uint8_t p0[64 * 64], p1[32 * 32 * 2];
    void *bases[2] = { p0, p1 };
    size_t widths[2] = { 64, 32 };
    size_t heights[2] = { 64, 32 };
    size_t strides[2] = { 64, 64 };
    ReleaseTracker ptrk = {0, NULL, 0};
    CVPixelBufferRef ppb = NULL;
    CHECK(CVPixelBufferCreateWithPlanarBytes(NULL, 64, 64, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
                                             NULL, 0, 2, bases, widths, heights, strides,
                                             on_planar_release, &ptrk, NULL, &ppb) == kCVReturnSuccess, "CreateWithPlanarBytes");
    CVPixelBufferLockBaseAddress(ppb, 0);
    CHECK(CVPixelBufferGetBaseAddressOfPlane(ppb, 0) == p0 && CVPixelBufferGetBaseAddressOfPlane(ppb, 1) == p1, "planar addresses preserved");
    CVPixelBufferUnlockBaseAddress(ppb, 0);
    CVPixelBufferRelease(ppb);
    CHECK(ptrk.count == 1 && ptrk.last_planes == 2U && ptrk.last_ptr == p0, "planar release callback invoked");
    return 1;
}

/* ============================================================================
 * Suite 6: IOSurface Wrapping & Resolved Attributes Dictionary
 * ============================================================================ */
static int test_pixel_buffer_iosurface_and_resolved_attrs(void) {
    int fakeSurface = 0x55AA;
    CVDictionary *attrs = CVDictionaryCreateMutable();
    CVDictionarySetInt(attrs, kCVPixelBufferWidthKey, 512);
    CVDictionarySetInt(attrs, kCVPixelBufferHeightKey, 256);
    CVPixelBufferRef pb = NULL;
    CHECK(CVPixelBufferCreateWithIOSurface(NULL, &fakeSurface, attrs, &pb) == kCVReturnSuccess, "CreateWithIOSurface");
    CHECK(CVPixelBufferGetIOSurface(pb) == &fakeSurface, "GetIOSurface returns caller surface");
    CHECK(CVPixelBufferGetWidth(pb) == 512U && CVPixelBufferGetHeight(pb) == 256U, "IOSurface dimensions");
    CVPixelBufferRelease(pb);

    CVDictionary *a2 = CVDictionaryCreateMutable();
    CVDictionarySetInt(a2, kCVPixelBufferBytesPerRowAlignmentKey, 256);
    CVDictionarySetBool(a2, kCVPixelBufferMetalCompatibilityKey, true);
    const CVDictionary *list[2] = { attrs, a2 };
    CVDictionary *merged = NULL;
    CHECK(CVPixelBufferCreateResolvedAttributesDictionary(NULL, list, 2, &merged) == kCVReturnSuccess && merged != NULL, "ResolvedAttributes");
    int64_t mw = 0, align = 0;
    bool mtl = false;
    CHECK(CVDictionaryGetInt(merged, kCVPixelBufferWidthKey, &mw) && mw == 512, "merged width");
    CHECK(CVDictionaryGetInt(merged, kCVPixelBufferBytesPerRowAlignmentKey, &align) && align == 256, "merged alignment");
    CHECK(CVDictionaryGetBool(merged, kCVPixelBufferMetalCompatibilityKey, &mtl) && mtl, "merged metal flag");
    CVDictionaryDestroy(merged);
    CVDictionaryDestroy(a2);
    CVDictionaryDestroy(attrs);
    return 1;
}

/* ============================================================================
 * Suite 7: CVBuffer Attachments & Selective Propagation
 * ============================================================================ */
static int test_cvbuffer_attachments_and_propagation(void) {
    CVPixelBufferRef src = NULL, dst = NULL;
    CVPixelBufferCreate(NULL, 64, 64, kCVPixelFormatType_32BGRA, NULL, &src);
    CVPixelBufferCreate(NULL, 64, 64, kCVPixelFormatType_32BGRA, NULL, &dst);

    CVBufferSetAttachment(src, kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_P3_D65, kCVAttachmentMode_ShouldPropagate);
    CVBufferSetAttachment(src, kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_2100_HLG, kCVAttachmentMode_ShouldPropagate);
    CVBufferSetAttachment(src, "ScratchFrameTag", "Frame#99", kCVAttachmentMode_ShouldNotPropagate);

    CVAttachmentMode modeOut = kCVAttachmentMode_ShouldNotPropagate;
    CHECK(CVBufferCopyAttachment(src, kCVImageBufferColorPrimariesKey, &modeOut) == kCVImageBufferColorPrimaries_P3_D65, "CopyAttachment value");
    CHECK(modeOut == kCVAttachmentMode_ShouldPropagate, "CopyAttachment modeOut");
    CHECK(CVBufferHasAttachment(src, "ScratchFrameTag") == 1, "HasAttachment non-propagating");

    CVDictionary *propDict = CVBufferCopyAttachments(src, kCVAttachmentMode_ShouldPropagate);
    CVDictionary *nonPropDict = CVBufferCopyAttachments(src, kCVAttachmentMode_ShouldNotPropagate);
    CHECK(CVDictionaryGetCount(propDict) == 2U, "2 propagating attachments");
    CHECK(CVDictionaryGetCount(nonPropDict) == 1U, "1 non-propagating attachment");
    CVDictionaryDestroy(propDict);
    CVDictionaryDestroy(nonPropDict);

    CVBufferPropagateAttachments(src, dst);
    CHECK(CVBufferCopyAttachment(dst, kCVImageBufferColorPrimariesKey, NULL) == kCVImageBufferColorPrimaries_P3_D65, "propagated primaries");
    CHECK(CVBufferCopyAttachment(dst, kCVImageBufferTransferFunctionKey, NULL) == kCVImageBufferTransferFunction_ITU_R_2100_HLG, "propagated transfer fn");
    CHECK(CVBufferCopyAttachment(dst, "ScratchFrameTag", NULL) == NULL, "did NOT propagate ShouldNotPropagate key");

    CVBufferRemoveAttachment(dst, kCVImageBufferTransferFunctionKey);
    CHECK(!CVBufferHasAttachment(dst, kCVImageBufferTransferFunctionKey), "RemoveAttachment");
    CVBufferRemoveAllAttachments(src);
    CHECK(!CVBufferHasAttachment(src, kCVImageBufferColorPrimariesKey), "RemoveAllAttachments");

    CVBufferRelease(src);
    CVBufferRelease(dst);
    return 1;
}

/* ============================================================================
 * Suite 8: CVImageBuffer Clean Aperture, Display Dimensions & ColorSpace
 * ============================================================================ */
static int test_cvimagebuffer_geometry_and_colorspace(void) {
    CVPixelBufferRef img = NULL;
    CVPixelBufferCreate(NULL, 1920, 1080, kCVPixelFormatType_32BGRA, NULL, &img);

    CVSize enc = CVImageBufferGetEncodedSize(img);
    CHECK_NEAR(enc.width, 1920.0, 1e-9, "encoded width 1920");
    CHECK_NEAR(enc.height, 1080.0, 1e-9, "encoded height 1080");

    CHECK(CVImageBufferSetCleanAperture(img, 1800.0, 1000.0, 10.0, -5.0) == kCVReturnSuccess, "SetCleanAperture");
    CVRect clean = CVImageBufferGetCleanRect(img);
    /* (1920 - 1800)/2 + 10 = 70; (1080 - 1000)/2 - 5 = 35 */
    CHECK_NEAR(clean.origin.x, 70.0, 1e-9, "cleanRect origin.x == 70");
    CHECK_NEAR(clean.origin.y, 35.0, 1e-9, "cleanRect origin.y == 35");
    CHECK_NEAR(clean.size.width, 1800.0, 1e-9, "cleanRect width == 1800");

    CHECK(CVImageBufferSetDisplayDimensions(img, 2560.0, 1440.0) == kCVReturnSuccess, "SetDisplayDimensions");
    CVSize disp = CVImageBufferGetDisplaySize(img);
    CHECK_NEAR(disp.width, 2560.0, 1e-9, "displaySize width 2560");

    void *csDefault = CVImageBufferGetColorSpace(img);
    CVBufferSetAttachment(img, kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_P3_D65, kCVAttachmentMode_ShouldPropagate);
    void *csP3 = CVImageBufferGetColorSpace(img);
    CHECK(csDefault != NULL && csP3 != NULL && csDefault != csP3, "P3 attachment switches resolved ColorSpace");
    CHECK(strstr((const char *)csP3, "DisplayP3") != NULL, "resolved DisplayP3 colorspace");

    CVDictionary *att = CVDictionaryCreateMutable();
    CVDictionarySetString(att, kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_2020);
    void *cs2020 = CVImageBufferCreateColorSpaceFromAttachments(att);
    CHECK(cs2020 != NULL && strstr((const char *)cs2020, "ITU_R_2020") != NULL, "CreateColorSpaceFromAttachments Rec.2020");
    CVDictionaryDestroy(att);
    CVPixelBufferRelease(img);
    return 1;
}

/* ============================================================================
 * Suite 9: CVPixelBufferPool Recycling, Allocation Threshold & IOSurface Scan
 * ============================================================================ */
static void count_surface_visitor(void *iosurface, void *ctx) {
    if (iosurface && ctx) (*(int *)ctx)++;
}

static int test_pixel_buffer_pool_recycling_and_threshold(void) {
    CHECK(CVPixelBufferPoolGetTypeID() != 0UL, "CVPixelBufferPoolGetTypeID");

    CVDictionary *poolAttrs = CVDictionaryCreateMutable();
    CVDictionarySetInt(poolAttrs, kCVPixelBufferPoolMinimumBufferCountKey, 2);
    CVDictionarySetInt(poolAttrs, kCVPixelBufferPoolAllocationThresholdKey, 3);

    int ioMarker = 1;
    CVDictionary *pbAttrs = CVDictionaryCreateMutable();
    CVDictionarySetInt(pbAttrs, kCVPixelBufferWidthKey, 320);
    CVDictionarySetInt(pbAttrs, kCVPixelBufferHeightKey, 240);
    CVDictionarySetInt(pbAttrs, kCVPixelBufferPixelFormatTypeKey, kCVPixelFormatType_32BGRA);
    CVDictionarySetPointer(pbAttrs, kCVPixelBufferIOSurfacePropertiesKey, &ioMarker);

    CVPixelBufferPoolRef pool = NULL;
    CHECK(CVPixelBufferPoolCreate(NULL, poolAttrs, pbAttrs, &pool) == kCVReturnSuccess && pool != NULL, "CVPixelBufferPoolCreate");
    CVDictionaryDestroy(poolAttrs);
    CVDictionaryDestroy(pbAttrs);

    int visitedFree = 0;
    CHECK(CVPixelBufferPoolScanIOSurfacesWithOptions(pool, kCVPixelBufferPoolScanFreeIOSurfaces, count_surface_visitor, &visitedFree) == 2U, "2 pre-warmed free IOSurfaces");
    CHECK(visitedFree == 2, "visitor saw 2 free IOSurfaces");

    CVPixelBufferRef b1 = NULL, b2 = NULL, b3 = NULL, b4 = NULL;
    CHECK(CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &b1) == kCVReturnSuccess && b1 != NULL, "acquire b1");
    CHECK(CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &b2) == kCVReturnSuccess && b2 != NULL, "acquire b2");
    CHECK(CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &b3) == kCVReturnSuccess && b3 != NULL, "acquire b3");
    /* 4th exceeds threshold 3 */
    CHECK(CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(NULL, pool, NULL, &b4) == kCVReturnWouldExceedAllocationThreshold, "4th blocked by threshold=3");

    CHECK(CVPixelBufferPoolScanIOSurfacesWithOptions(pool, kCVPixelBufferPoolScanUsedIOSurfaces, NULL, NULL) == 3U, "3 used IOSurfaces");

    /* Attach transient data to b1, release back to pool, re-acquire -> must recycle b1 with clean attachments */
    CVBufferSetAttachment(b1, "TempTag", "123", kCVAttachmentMode_ShouldPropagate);
    CVPixelBufferRef expectedPtr = b1;
    CVPixelBufferRelease(b1);

    CVPixelBufferRef recycled = NULL;
    CHECK(CVPixelBufferPoolCreatePixelBuffer(NULL, pool, &recycled) == kCVReturnSuccess, "re-acquire after release");
    CHECK(recycled == expectedPtr, "pool recycled exact CVPixelBufferRef without malloc churn");
    CHECK(!CVBufferHasAttachment(recycled, "TempTag"), "recycled buffer attachments scrubbed");

    CVPixelBufferRelease(recycled);
    CVPixelBufferRelease(b2);
    CVPixelBufferRelease(b3);
    CHECK(CVPixelBufferPoolScanIOSurfacesWithOptions(pool, kCVPixelBufferPoolScanFreeIOSurfaces, NULL, NULL) == 3U, "3 buffers returned to free list");

    CVPixelBufferPoolFlush(pool, kCVPixelBufferPoolFlushExcessBuffers);
    CHECK(CVPixelBufferPoolScanIOSurfacesWithOptions(pool, kCVPixelBufferPoolScanFreeIOSurfaces, NULL, NULL) == 0U, "Flush freed idle buffers");
    CVPixelBufferPoolRelease(pool);
    return 1;
}

/* ============================================================================
 * Suite 10: CVMetalTextureCache Bi-Planar Wrapping & Clean UV Coordinates
 * ============================================================================ */
static int test_metal_texture_cache_biplanar_and_uvs(void) {
    int fakeMtlDevice = 0x4D544C;
    CVMetalTextureCacheRef cache = NULL;
    CHECK(CVMetalTextureCacheCreate(NULL, NULL, &fakeMtlDevice, NULL, &cache) == kCVReturnSuccess && cache != NULL, "CVMetalTextureCacheCreate");

    CVPixelBufferRef nv12 = NULL;
    CVPixelBufferCreate(NULL, 1280, 720, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, NULL, &nv12);

    CVMetalTextureRef yTex = NULL, uvTex = NULL, badPlane = NULL;
    CHECK(CVMetalTextureCacheCreateTextureFromImage(NULL, cache, nv12, NULL, 10U, 1280, 720, 0, &yTex) == kCVReturnSuccess, "Metal texture plane 0");
    CHECK(CVMetalTextureCacheCreateTextureFromImage(NULL, cache, nv12, NULL, 30U, 640, 360, 1, &uvTex) == kCVReturnSuccess, "Metal texture plane 1");
    CHECK(CVMetalTextureCacheCreateTextureFromImage(NULL, cache, nv12, NULL, 30U, 640, 360, 2, &badPlane) == kCVReturnInvalidArgument, "plane 2 rejected on 2-plane NV12");

    CHECK(CVMetalTextureGetTexture(yTex) != NULL && CVMetalTextureGetTexture(uvTex) != NULL, "CVMetalTextureGetTexture non-NULL");
    CHECK(CVMetalTextureGetTexture(yTex) != CVMetalTextureGetTexture(uvTex), "distinct Metal textures per plane");

    /* Release nv12 early; yTex retains backing image safely */
    CVPixelBufferRelease(nv12);

    CVImageBufferSetCleanAperture(yTex, 640.0, 360.0, 0.0, 0.0);
    float ll[2], lr[2], ur[2], ul[2];
    CVMetalTextureGetCleanTexCoords(yTex, ll, lr, ur, ul);
    CHECK_NEAR(ul[0], 0.25f, 1e-5, "clean UV u0 == 0.25");
    CHECK_NEAR(lr[0], 0.75f, 1e-5, "clean UV u1 == 0.75");
    CHECK_NEAR(ul[1], 0.25f, 1e-5, "clean UV v0 == 0.25");
    CHECK_NEAR(ll[1], 0.75f, 1e-5, "clean UV v1 == 0.75");

    CVBufferRelease(yTex);
    CVBufferRelease(uvTex);
    CVMetalTextureCacheFlush(cache, 0);
    CVMetalTextureCacheRelease(cache);
    return 1;
}

/* ============================================================================
 * Suite 11: CVDisplayLink C Callback, State Machine & Time Translation
 * ============================================================================ */
typedef struct DLProbe {
    int ticks;
    uint64_t last_now_host;
    uint64_t last_out_host;
} DLProbe;

static CVReturn on_dl_tick(CVDisplayLinkRef dl,
                           const CVTimeStamp *inNow,
                           const CVTimeStamp *inOut,
                           CVOptionFlags flagsIn,
                           CVOptionFlags *flagsOut,
                           void *ctx) {
    (void)dl;
    (void)flagsIn;
    *flagsOut = 0;
    DLProbe *p = (DLProbe *)ctx;
    p->ticks++;
    p->last_now_host = inNow->hostTime;
    p->last_out_host = inOut->hostTime;
    return kCVReturnSuccess;
}

static int test_display_link_c_callback_and_state_machine(void) {
    CGDirectDisplayID displays[2] = { 1U, 2U };
    CVDisplayLinkRef dl = NULL;
    CHECK(CVDisplayLinkCreateWithCGDisplays(displays, 2, &dl) == kCVReturnSuccess && dl != NULL, "CreateWithCGDisplays");
    CHECK(CVDisplayLinkGetCurrentCGDisplay(dl) == 1U, "initial display == 1");
    CHECK_NEAR(CVDisplayLinkGetActualOutputVideoRefreshPeriod(dl), 1.0 / 120.0, 1e-6, "display 1 -> 120Hz");

    CHECK(CVDisplayLinkSetCurrentCGDisplay(dl, 2U) == kCVReturnSuccess, "switch to display 2");
    CHECK_NEAR(CVDisplayLinkGetActualOutputVideoRefreshPeriod(dl), 1.0 / 60.0, 1e-6, "display 2 -> 60Hz");
    CVTime nom = CVDisplayLinkGetNominalOutputVideoRefreshPeriod(dl);
    CHECK(nom.timeValue == 1000 && nom.timeScale == 60000, "nominal 1000/60000 period");

    /* Starting before setting callback must return kCVReturnDisplayLinkCallbacksNotSet */
    CHECK(CVDisplayLinkStart(dl) == kCVReturnDisplayLinkCallbacksNotSet, "start without callback rejected");

    DLProbe probe = {0, 0, 0};
    CHECK(CVDisplayLinkSetOutputCallback(dl, on_dl_tick, &probe) == kCVReturnSuccess, "SetOutputCallback");
    CHECK(CVDisplayLinkStart(dl) == kCVReturnSuccess && CVDisplayLinkIsRunning(dl) == 1, "Start succeeds");
    CHECK(CVDisplayLinkStart(dl) == kCVReturnDisplayLinkAlreadyRunning, "double Start rejected");

    CHECK(CVDisplayLinkStep(dl) == kCVReturnSuccess, "step 1");
    CHECK(CVDisplayLinkStep(dl) == kCVReturnSuccess, "step 2");
    CHECK(probe.ticks == 2 && probe.last_out_host > probe.last_now_host, "2 VSync callbacks with future output timestamp");

    /* Pause suppresses ticks while remaining running */
    CHECK(CVDisplayLinkSetPaused(dl, 1) == kCVReturnSuccess, "SetPaused(1)");
    CHECK(CVDisplayLinkIsRunning(dl) == 1 && CVDisplayLinkIsPaused(dl) == 1, "running but paused");
    CVDisplayLinkStep(dl);
    CHECK(probe.ticks == 2, "paused step skipped callback");

    CHECK(CVDisplayLinkStop(dl) == kCVReturnSuccess && CVDisplayLinkIsRunning(dl) == 0, "Stop succeeds");
    CHECK(CVDisplayLinkStop(dl) == kCVReturnDisplayLinkNotRunning, "double Stop rejected");

    /* TranslateTime hostTime -> videoTime -> hostTime */
    CVTimeStamp inTs, midTs, backTs;
    memset(&inTs, 0, sizeof(inTs));
    inTs.hostTime = 2000000000ULL; /* 2.0 seconds */
    inTs.videoTimeScale = 60000;
    inTs.flags = kCVTimeStampHostTimeValid;
    CHECK(CVDisplayLinkTranslateTime(dl, &inTs, &midTs) == kCVReturnSuccess, "TranslateTime host->video");
    CHECK(midTs.videoTime == 120000, "2.0s * 60000 == 120000 ticks");

    memset(&inTs, 0, sizeof(inTs));
    inTs.videoTime = 120000;
    inTs.videoTimeScale = 60000;
    inTs.flags = kCVTimeStampVideoTimeValid;
    CHECK(CVDisplayLinkTranslateTime(dl, &inTs, &backTs) == kCVReturnSuccess, "TranslateTime video->host");
    CHECK(backTs.hostTime == 2000000000ULL, "120000 / 60000 == 2.0e9 ns");

    CVDisplayLinkRelease(dl);
    return 1;
}

/* ============================================================================
 * Suite 12: CVDisplayLink Clang Block ABI Output Handler
 * ============================================================================ */
typedef struct CustomDisplayLinkBlock {
    CVBlockLiteral header;
    int captured_hits;
    CVDisplayLinkRef captured_dl;
} CustomDisplayLinkBlock;

static CVReturn block_invoke_fn(void *block_self,
                                CVDisplayLinkRef dl,
                                const CVTimeStamp *inNow,
                                const CVTimeStamp *inOut,
                                CVOptionFlags flagsIn,
                                CVOptionFlags *flagsOut) {
    (void)inNow;
    (void)inOut;
    (void)flagsIn;
    *flagsOut = 0;
    CustomDisplayLinkBlock *b = (CustomDisplayLinkBlock *)block_self;
    b->captured_hits++;
    b->captured_dl = dl;
    return kCVReturnSuccess;
}

static int test_display_link_clang_block_output_handler(void) {
    CVDisplayLinkRef dl = NULL;
    CHECK(CVDisplayLinkCreateWithActiveCGDisplays(&dl) == kCVReturnSuccess, "CreateWithActiveCGDisplays");

    CustomDisplayLinkBlock blk;
    memset(&blk, 0, sizeof(blk));
    blk.header.invoke = block_invoke_fn;

    CHECK(CVDisplayLinkSetOutputHandler(dl, &blk) == kCVReturnSuccess, "CVDisplayLinkSetOutputHandler");
    CHECK(CVDisplayLinkStart(dl) == kCVReturnSuccess, "Start with block output handler without C callback");
    CHECK(CVDisplayLinkStep(dl) == kCVReturnSuccess, "step 1 via block");
    CHECK(CVDisplayLinkStep(dl) == kCVReturnSuccess, "step 2 via block");
    CHECK(CVDisplayLinkStep(dl) == kCVReturnSuccess, "step 3 via block");
    CHECK(blk.captured_hits == 3 && blk.captured_dl == dl, "Clang block handler invoked 3 times");

    CVDisplayLinkStop(dl);
    CVDisplayLinkRelease(dl);
    return 1;
}

int main(void) {
    printf("=== CoreVideo Substantive Additions Test Suite ===\n");
    RUN_SUITE(test_constants_and_host_clock);
    RUN_SUITE(test_pixel_format_descriptions);
    RUN_SUITE(test_pixel_buffer_chunky_bgra);
    RUN_SUITE(test_pixel_buffer_biplanar_nv12_and_triplanar_i420);
    RUN_SUITE(test_pixel_buffer_external_bytes_and_planar_callbacks);
    RUN_SUITE(test_pixel_buffer_iosurface_and_resolved_attrs);
    RUN_SUITE(test_cvbuffer_attachments_and_propagation);
    RUN_SUITE(test_cvimagebuffer_geometry_and_colorspace);
    RUN_SUITE(test_pixel_buffer_pool_recycling_and_threshold);
    RUN_SUITE(test_metal_texture_cache_biplanar_and_uvs);
    RUN_SUITE(test_display_link_c_callback_and_state_machine);
    RUN_SUITE(test_display_link_clang_block_output_handler);

    printf("--------------------------------------------------\n");
    printf("Summary: %d/12 suites passed, %d/%d assertions passed (logged API calls: %llu)\n",
           g_suites_passed,
           g_total_checks - g_failed_checks,
           g_total_checks,
           (unsigned long long)CVAdditionsGetLoggedCallCount());
    return (g_failed_checks == 0 && g_suites_passed == 12) ? 0 : 1;
}
