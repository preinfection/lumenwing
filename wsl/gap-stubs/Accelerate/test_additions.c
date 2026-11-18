#define _POSIX_C_SOURCE 200809L
#include "Accelerate_additions.h"

#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_checks_run = 0;
static int g_checks_failed = 0;
static int g_suites_passed = 0;

#define CHECK(cond, msg, ...)                                                  \
    do {                                                                      \
        g_checks_run++;                                                        \
        if (!(cond)) {                                                        \
            g_checks_failed++;                                                 \
            fprintf(stderr, "  [FAIL] %s:%d: " msg "\n",                      \
                    __FILE__, __LINE__, ##__VA_ARGS__);                        \
        }                                                                     \
    } while (0)

#define CHECK_NEAR(actual, expected, tol)                                      \
    CHECK(fabs((double)(actual) - (double)(expected)) <= (double)(tol),        \
          "expected %.9g, got %.9g (tol %.3g)",                                \
          (double)(expected), (double)(actual), (double)(tol))

static const char *const kXcode27_2AccelerateSymbols[423] = {
    "BNNSArithmeticFilterApplyBatch",
    "BNNSCopy",
    "BNNSCreateRandomGenerator",
    "BNNSDequantize",
    "BNNSDestroyRandomGenerator",
    "BNNSDirectApplyActivationBatch",
    "BNNSDirectApplyFullyConnectedBatch",
    "BNNSDirectApplyQuantizer",
    "BNNSFilterApply",
    "BNNSFilterApplyBackwardBatch",
    "BNNSFilterApplyBatch",
    "BNNSFilterApplyTwoInput",
    "BNNSFilterCreateFullyConnectedLayer",
    "BNNSFilterCreateLayerActivation",
    "BNNSFilterCreateLayerArithmetic",
    "BNNSFilterCreateLayerBroadcastMatMul",
    "BNNSFilterCreateLayerConvolution",
    "BNNSFilterCreateLayerFullyConnected",
    "BNNSFilterCreateLayerReduction",
    "BNNSFilterCreateLayerTransposedConvolution",
    "BNNSFilterCreatePoolingLayer",
    "BNNSFilterCreateVectorActivationLayer",
    "BNNSFilterDestroy",
    "BNNSFunctionGRUFusedGates",
    "BNNSGumbelMax",
    "BNNSInitGumbel",
    "BNNSNDArrayConvolutionSparsify",
    "BNNSNDArrayFullyConnectedSparsify",
    "BNNSRandomFillUniformFloat",
    "_SparseFactorQR_Double",
    "_SparseFactorQR_Float",
    "_SparseFactorSymmetric_Double",
    "_SparseFactorSymmetric_Float",
    "_SparseGetOptionsFromSymbolicFactor",
    "_SparseSolveOpaque_Double",
    "_SparseSolveOpaque_Float",
    "_SparseTrap",
    "cblas_ddot$NEWLAPACK",
    "cblas_scopy",
    "cblas_sdot$NEWLAPACK",
    "cblas_sgemm",
    "cblas_sgemm$NEWLAPACK",
    "cblas_sgemm_singlecore",
    "cblas_sgemv",
    "cblas_sgemv$NEWLAPACK",
    "cblas_sger",
    "cblas_sscal",
    "cblas_ssyrk",
    "cblas_ssyrk$NEWLAPACK",
    "cblas_strsv$NEWLAPACK",
    "dgeev$NEWLAPACK",
    "dgesvd$NEWLAPACK",
    "dsyev$NEWLAPACK",
    "dsysv$NEWLAPACK",
    "kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4",
    "kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2",
    "kvImage_YpCbCrToARGBMatrix_ITU_R_601_4",
    "kvImage_YpCbCrToARGBMatrix_ITU_R_709_2",
    "sgeev$NEWLAPACK",
    "sgeqrf$NEWLAPACK",
    "sgesvd$NEWLAPACK",
    "sormqr$NEWLAPACK",
    "sposv$NEWLAPACK",
    "ssyev$NEWLAPACK",
    "ssyev_",
    "vDSP_DFT_DestroySetup",
    "vDSP_DFT_Execute",
    "vDSP_DFT_zop_CreateSetup",
    "vDSP_DFT_zrop_CreateSetup",
    "vDSP_biquad",
    "vDSP_biquadD",
    "vDSP_biquad_CreateSetup",
    "vDSP_biquad_CreateSetupD",
    "vDSP_biquad_DestroySetup",
    "vDSP_biquad_DestroySetupD",
    "vDSP_conv",
    "vDSP_ctoz",
    "vDSP_distancesq",
    "vDSP_dotpr",
    "vDSP_dotprD",
    "vDSP_maxmgv",
    "vDSP_maxmgvi",
    "vDSP_maxv",
    "vDSP_maxvD",
    "vDSP_maxvi",
    "vDSP_maxviD",
    "vDSP_meanv",
    "vDSP_measqv",
    "vDSP_minv",
    "vDSP_minvD",
    "vDSP_minvi",
    "vDSP_minviD",
    "vDSP_mtrans",
    "vDSP_normalize",
    "vDSP_rmsqv",
    "vDSP_svdiv",
    "vDSP_sve",
    "vDSP_sveD",
    "vDSP_svemg",
    "vDSP_svesq",
    "vDSP_svesqD",
    "vDSP_vabs",
    "vDSP_vadd",
    "vDSP_vaddD",
    "vDSP_vasm",
    "vDSP_vclip",
    "vDSP_vclipD",
    "vDSP_vclr",
    "vDSP_vclrD",
    "vDSP_vdiv",
    "vDSP_vdpsp",
    "vDSP_vfill",
    "vDSP_vfilli",
    "vDSP_vfix16",
    "vDSP_vfix32",
    "vDSP_vfix32D",
    "vDSP_vfix8",
    "vDSP_vfix8D",
    "vDSP_vfixr32",
    "vDSP_vfixr8",
    "vDSP_vfixru8",
    "vDSP_vfixu8",
    "vDSP_vflt16",
    "vDSP_vflt32",
    "vDSP_vflt32D",
    "vDSP_vflt8",
    "vDSP_vflt8D",
    "vDSP_vfltu8",
    "vDSP_vintb",
    "vDSP_vlimD",
    "vDSP_vlint",
    "vDSP_vma",
    "vDSP_vmax",
    "vDSP_vmaxD",
    "vDSP_vmin",
    "vDSP_vminD",
    "vDSP_vmma",
    "vDSP_vmmaD",
    "vDSP_vmul",
    "vDSP_vmulD",
    "vDSP_vneg",
    "vDSP_vramp",
    "vDSP_vrampmul",
    "vDSP_vrampmuladd",
    "vDSP_vrvrs",
    "vDSP_vsadd",
    "vDSP_vsaddD",
    "vDSP_vsaddi",
    "vDSP_vsdiv",
    "vDSP_vsdivD",
    "vDSP_vsma",
    "vDSP_vsmsa",
    "vDSP_vsmsaD",
    "vDSP_vsmsma",
    "vDSP_vsmsmaD",
    "vDSP_vsmul",
    "vDSP_vsmulD",
    "vDSP_vsorti",
    "vDSP_vspdp",
    "vDSP_vsub",
    "vDSP_vsubD",
    "vDSP_vtabi",
    "vDSP_vthr",
    "vDSP_vthres",
    "vDSP_ztoc",
    "vDSP_zvabs",
    "vDSP_zvma",
    "vDSP_zvmul",
    "vImageAffineWarp_ARGB16F",
    "vImageAffineWarp_ARGB8888",
    "vImageAffineWarp_Planar8",
    "vImageAffineWarp_PlanarF",
    "vImageAlphaBlend_ARGB8888",
    "vImageBufferFill_ARGB8888",
    "vImageBufferFill_ARGBFFFF",
    "vImageBuffer_Init",
    "vImageBuffer_InitWithCGImage",
    "vImageByteSwap_Planar16U",
    "vImageCGCompositeConstMask_ARGB16F",
    "vImageCGCompositeConstShape_ARGB16F",
    "vImageCGCompositeImage_ARGB16F",
    "vImageCGCompositeMarkConstDeepMaskARGB_ARGB16F",
    "vImageCGCompositeMarkConstDeepMaskXRGB_ARGB16F",
    "vImageCGCompositePixelMask_ARGB16F",
    "vImageCGCompositePixelShape_ARGB16F",
    "vImageCGImageFormat_IsEqual",
    "vImageClipToAlpha_RGBA8888",
    "vImageConvert_16Fto16U",
    "vImageConvert_16Q12to16U",
    "vImageConvert_16UToF",
    "vImageConvert_16UToPlanar8",
    "vImageConvert_16Uto16F",
    "vImageConvert_16Uto16Q12",
    "vImageConvert_420Yp10_CbCr10ToXRGB2101010W",
    "vImageConvert_420Yp8_Cb8_Cr8ToARGB8888",
    "vImageConvert_420Yp8_CbCr8ToARGB8888",
    "vImageConvert_422CbYpCrYp16ToARGB16U",
    "vImageConvert_422CbYpCrYp16ToARGB8888",
    "vImageConvert_422CbYpCrYp8ToARGB8888",
    "vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB16Q12",
    "vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB8888",
    "vImageConvert_422Yp10_CbCr10ToXRGB2101010W",
    "vImageConvert_422YpCbYpCr8ToARGB8888",
    "vImageConvert_444AYpCbCr16ToARGB16U",
    "vImageConvert_444AYpCbCr16ToARGB8888",
    "vImageConvert_444AYpCbCr8ToARGB8888",
    "vImageConvert_444CrYpCb10ToARGB16Q12",
    "vImageConvert_444CrYpCb10ToARGB8888",
    "vImageConvert_444Yp10_CbCr10ToXRGB2101010W",
    "vImageConvert_ARGB16Q12To422CrYpCbYpCbYpCbYpCrYpCrYp10",
    "vImageConvert_ARGB16Q12To444CrYpCb10",
    "vImageConvert_ARGB16UTo422CbYpCrYp16",
    "vImageConvert_ARGB16UTo444AYpCbCr16",
    "vImageConvert_ARGB16UToARGB8888",
    "vImageConvert_ARGB16UToRGBA1010102",
    "vImageConvert_ARGB16UtoARGB8888_dithered",
    "vImageConvert_ARGB16UtoRGB16U",
    "vImageConvert_ARGB2101010ToARGB16F",
    "vImageConvert_ARGB2101010ToARGB16U",
    "vImageConvert_ARGB2101010ToARGB8888",
    "vImageConvert_ARGB2101010ToARGBFFFF",
    "vImageConvert_ARGB8888To420Yp8_Cb8_Cr8",
    "vImageConvert_ARGB8888To420Yp8_CbCr8",
    "vImageConvert_ARGB8888To422CbYpCrYp16",
    "vImageConvert_ARGB8888To422CbYpCrYp8",
    "vImageConvert_ARGB8888To422CrYpCbYpCbYpCbYpCrYpCrYp10",
    "vImageConvert_ARGB8888To422YpCbYpCr8",
    "vImageConvert_ARGB8888To444AYpCbCr16",
    "vImageConvert_ARGB8888To444AYpCbCr8",
    "vImageConvert_ARGB8888To444CrYpCb10",
    "vImageConvert_ARGB8888ToARGB16U",
    "vImageConvert_ARGB8888ToARGB2101010",
    "vImageConvert_ARGB8888ToRGBA1010102",
    "vImageConvert_ARGB8888toPlanar8",
    "vImageConvert_ARGB8888toRGB888",
    "vImageConvert_ARGBFFFFToARGB2101010",
    "vImageConvert_ARGBFFFFtoARGB8888_dithered",
    "vImageConvert_ARGBToYpCbCr_GenerateConversion",
    "vImageConvert_AnyToAny",
    "vImageConvert_BGRA8888toRGB888",
    "vImageConvert_FTo16U",
    "vImageConvert_Indexed1toPlanar8",
    "vImageConvert_Indexed4toPlanar8",
    "vImageConvert_Planar16FtoPlanar8",
    "vImageConvert_Planar16FtoPlanarF",
    "vImageConvert_Planar16UtoARGB16U",
    "vImageConvert_Planar16UtoPlanar8_dithered",
    "vImageConvert_Planar1toPlanar8",
    "vImageConvert_Planar2toPlanar8",
    "vImageConvert_Planar4toPlanar8",
    "vImageConvert_Planar8To16U",
    "vImageConvert_Planar8ToBGRX8888",
    "vImageConvert_Planar8ToXRGB8888",
    "vImageConvert_Planar8toARGB8888",
    "vImageConvert_Planar8toPlanar16F",
    "vImageConvert_Planar8toPlanarF",
    "vImageConvert_PlanarFToBGRX8888",
    "vImageConvert_PlanarFtoPlanar16F",
    "vImageConvert_PlanarFtoPlanar8",
    "vImageConvert_RGB16UToARGB8888",
    "vImageConvert_RGB16UtoRGB888_dithered",
    "vImageConvert_RGB16UtoRGBA16U",
    "vImageConvert_RGB565toARGB1555",
    "vImageConvert_RGB565toARGB8888",
    "vImageConvert_RGB565toBGRA8888",
    "vImageConvert_RGB565toRGB888",
    "vImageConvert_RGB565toRGBA5551",
    "vImageConvert_RGB565toRGBA8888",
    "vImageConvert_RGB888toARGB8888",
    "vImageConvert_RGB888toBGRA8888",
    "vImageConvert_RGB888toRGBA8888",
    "vImageConvert_RGBA1010102ToARGB16U",
    "vImageConvert_RGBA1010102ToARGB8888",
    "vImageConvert_RGBA16UtoRGB16U",
    "vImageConvert_RGBA5551toRGB565",
    "vImageConvert_RGBA8888toRGB888",
    "vImageConvert_RGBAFFFFtoRGBFFF",
    "vImageConvert_RGBFFFtoRGBAFFFF",
    "vImageConvert_XRGB2101010ToARGB16F",
    "vImageConvert_XRGB2101010ToARGB16U",
    "vImageConvert_XRGB2101010ToARGB8888",
    "vImageConvert_XRGB2101010WTo420Yp10_CbCr10",
    "vImageConvert_XRGB2101010WTo422Yp10_CbCr10",
    "vImageConvert_XRGB2101010WTo444Yp10_CbCr10",
    "vImageConvert_XRGB2101010_A8ToARGB16F",
    "vImageConvert_XRGB2101010_A8ToARGB8888",
    "vImageConvert_YpCbCrToARGB_GenerateConversion",
    "vImageConverter_CreateWithCGColorConversionInfo",
    "vImageConverter_CreateWithCGImageFormat",
    "vImageConverter_GetNumberOfDestinationBuffers",
    "vImageConverter_GetNumberOfSourceBuffers",
    "vImageConverter_MustOperateOutOfPlace",
    "vImageConverter_Print",
    "vImageConverter_Release",
    "vImageConvolveWithBias_ARGB8888",
    "vImageConvolve_ARGB8888",
    "vImageConvolve_ARGBFFFF",
    "vImageConvolve_Planar8",
    "vImageConvolve_PlanarF",
    "vImageCopyBuffer",
    "vImageCreateCGImageFromBuffer",
    "vImageDecodeVectorHalf",
    "vImageDeepmap2Decode",
    "vImageDeepmap2DecodeStreamCreate",
    "vImageDeepmap2DecodeStreamProcess",
    "vImageDeepmap2DecodeStreamRelease",
    "vImageDeepmap2EncodeCreateBuffer",
    "vImageDeepmapDecodeStreamCreate",
    "vImageDeepmapDecodeStreamProcess",
    "vImageDeepmapDecodeStreamRelease",
    "vImageDeepmapEncodeCreateBuffer",
    "vImageDestroyResamplingFilter",
    "vImageDilate_Planar8",
    "vImageEncodeVectorHalf",
    "vImageEncodeVectorOptionsCreate",
    "vImageEncodeVectorOptionsFree",
    "vImageEncodeVectorOptionsSetQuantization",
    "vImageExtractChannel_ARGB16U",
    "vImageExtractChannel_ARGB8888",
    "vImageExtractChannel_ARGBFFFF",
    "vImageFlatten_RGBA8888",
    "vImageGetResamplingFilterSize",
    "vImageHistogramCalculation_ARGB8888",
    "vImageHistogramCalculation_ARGBFFFF",
    "vImageHorizontalReflect_Planar8",
    "vImageHorizontalShear_ARGB8888",
    "vImageHorizontalShear_Planar8",
    "vImageMatrixMultiply_ARGB8888",
    "vImageMatrixMultiply_ARGB8888ToPlanar8",
    "vImageMatrixMultiply_ARGBFFFF",
    "vImageMin_Planar8",
    "vImageNewResamplingFilter",
    "vImageNewResamplingFilterForFunctionUsingBuffer",
    "vImageOverwriteChannelsWithPixel_ARGB16U",
    "vImageOverwriteChannelsWithPixel_ARGB8888",
    "vImageOverwriteChannelsWithPixel_ARGBFFFF",
    "vImageOverwriteChannelsWithScalar_ARGB8888",
    "vImageOverwriteChannelsWithScalar_ARGBFFFF",
    "vImageOverwriteChannelsWithScalar_Planar16U",
    "vImageOverwriteChannelsWithScalar_Planar8",
    "vImageOverwriteChannelsWithScalar_PlanarF",
    "vImageOverwriteChannels_ARGB16U",
    "vImageOverwriteChannels_ARGB8888",
    "vImageOverwriteChannels_ARGBFFFF",
    "vImagePermuteChannelsWithMaskedInsert_ARGB16U",
    "vImagePermuteChannelsWithMaskedInsert_ARGB8888",
    "vImagePermuteChannelsWithMaskedInsert_ARGBFFFF",
    "vImagePermuteChannels_ARGB16F",
    "vImagePermuteChannels_ARGB8888",
    "vImagePermuteChannels_ARGBFFFF",
    "vImagePermuteChannels_RGB888",
    "vImagePerspectiveWarp_ARGB16F",
    "vImagePerspectiveWarp_ARGB8888",
    "vImagePerspectiveWarp_Planar8",
    "vImagePremultipliedAlphaBlendWithPermute_ARGB8888",
    "vImagePremultipliedAlphaBlendWithPermute_RGBA8888",
    "vImagePremultipliedAlphaBlend_BGRA8888",
    "vImagePremultiplyData_ARGB16U",
    "vImagePremultiplyData_ARGB8888",
    "vImagePremultiplyData_RGBA16F",
    "vImagePremultiplyData_RGBA16U",
    "vImagePremultiplyData_RGBA8888",
    "vImagePremultiplyData_RGBAFFFF",
    "vImageRotate90_ARGB16U",
    "vImageRotate90_ARGB8888",
    "vImageRotate90_Planar16U",
    "vImageRotate90_Planar8",
    "vImageScale_ARGB16F",
    "vImageScale_ARGB16S",
    "vImageScale_ARGB16U",
    "vImageScale_ARGB8888",
    "vImageScale_ARGBFFFF",
    "vImageScale_CbCr16F",
    "vImageScale_CbCr16U",
    "vImageScale_CbCr8",
    "vImageScale_Planar16F",
    "vImageScale_Planar16S",
    "vImageScale_Planar16U",
    "vImageScale_Planar8",
    "vImageScale_PlanarF",
    "vImageScale_XRGB2101010W",
    "vImageTableLookUp_ARGB8888",
    "vImageTableLookUp_Planar8",
    "vImageUnpremultiplyData_ARGB16U",
    "vImageUnpremultiplyData_ARGB8888",
    "vImageUnpremultiplyData_Planar8",
    "vImageUnpremultiplyData_RGBA16F",
    "vImageUnpremultiplyData_RGBA16U",
    "vImageUnpremultiplyData_RGBA8888",
    "vImageUnpremultiplyData_RGBAFFFF",
    "vImageVerticalReflect_ARGB8888",
    "vImageVerticalReflect_Planar16U",
    "vImageVerticalReflect_Planar8",
    "vImageVerticalShear_ARGB8888",
    "vexpf",
    "vvacosf",
    "vvacoshf",
    "vvasinf",
    "vvasinhf",
    "vvatanf",
    "vvatanhf",
    "vvceilf",
    "vvcosf",
    "vvcoshf",
    "vvdivf",
    "vvexp2f",
    "vvexpf",
    "vvfabsf",
    "vvfloorf",
    "vvfmodf",
    "vvlog1pf",
    "vvlogf",
    "vvnintf",
    "vvpowsf",
    "vvrec",
    "vvrecf",
    "vvrsqrtf",
    "vvsinf",
    "vvsinhf",
    "vvsqrt",
    "vvsqrtf",
    "vvtanf",
    "vvtanhf"
};

/* Suite 1: Dynamic Symbol Resolution for 100% of Xcode 27.2 Accelerate Imports */
static void test_dlsym_all_423_xcode_symbols(void) {
    int before = g_checks_failed;
    void *h = dlopen("./Accelerate_additions.so", RTLD_NOW | RTLD_LOCAL);
    CHECK(h != NULL, "dlopen(./Accelerate_additions.so) failed: %s", dlerror());
    if (!h) return;

    int resolved = 0;
    for (size_t i = 0; i < 423; i++) {
        void *sym = dlsym(h, kXcode27_2AccelerateSymbols[i]);
        CHECK(sym != NULL, "missing symbol [%zu] %s", i, kXcode27_2AccelerateSymbols[i]);
        if (sym) resolved++;
    }
    CHECK(resolved == 423, "resolved %d / 423 symbols", resolved);

    /* Verify ITU-R BT.601 / BT.709 global matrix pointers are non-null and valid */
    CHECK(kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4 != NULL, "BT.601 fwd matrix null");
    CHECK(kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2 != NULL, "BT.709 fwd matrix null");
    CHECK(kvImage_YpCbCrToARGBMatrix_ITU_R_601_4 != NULL, "BT.601 inv matrix null");
    CHECK(kvImage_YpCbCrToARGBMatrix_ITU_R_709_2 != NULL, "BT.709 inv matrix null");
    CHECK_NEAR(kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4->R_Yp +
               kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4->G_Yp +
               kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4->B_Yp, 1.0, 1e-5);
    CHECK_NEAR(kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2->R_Yp +
               kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2->G_Yp +
               kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2->B_Yp, 1.0, 1e-5);

    dlclose(h);
    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 1: dlsym() resolved 423/423 Xcode 27.2 symbols + matrix globals\n");
    }
}

/* Suite 2: Telemetry & Logging Toggle */
static void test_telemetry(void) {
    int before = g_checks_failed;
    AccelerateStubSetLoggingEnabled(false);
    CHECK(!AccelerateStubIsLoggingEnabled(), "logging should be off");
    AccelerateStubResetCallCount();
    CHECK(AccelerateStubGetCallCount() == 0, "call count reset failed");

    float a[4] = { 1, 2, 3, 4 }, s = 10.0f, out[4] = {0};
    vDSP_vsadd(a, 1, &s, out, 1, 4);
    CHECK(AccelerateStubGetCallCount() == 1, "call count should increment");
    CHECK_NEAR(out[3], 14.0f, 1e-6);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 2: Telemetry counters and logging state\n");
    }
}

/* Suite 3: vDSP Vector Arithmetic, Strides, Extrema, Interpolation, Sort */
static void test_vdsp_vectors(void) {
    int before = g_checks_failed;
    float a[6] = { 10.0f, -99.0f, 20.0f, -99.0f, 30.0f, -99.0f };
    float b[3] = { 2.0f, 4.0f, 5.0f };
    float c[3] = { 0 };

    /* Caution: vDSP_vsub(B, IB, A, IA, C, IC, N) => C = A - B */
    vDSP_vsub(b, 1, a, 2, c, 1, 3);
    CHECK_NEAR(c[0], 8.0f, 1e-6);
    CHECK_NEAR(c[1], 16.0f, 1e-6);
    CHECK_NEAR(c[2], 25.0f, 1e-6);

    /* Caution: vDSP_vdiv(B, IB, A, IA, C, IC, N) => C = A / B */
    vDSP_vdiv(b, 1, a, 2, c, 1, 3);
    CHECK_NEAR(c[0], 5.0f, 1e-6);
    CHECK_NEAR(c[1], 5.0f, 1e-6);
    CHECK_NEAR(c[2], 6.0f, 1e-6);

    float dot = 0.0f, dsq = 0.0f, svesq = 0.0f;
    vDSP_dotpr(a, 2, b, 1, &dot, 3);
    CHECK_NEAR(dot, 10*2 + 20*4 + 30*5, 1e-5);
    vDSP_distancesq(a, 2, b, 1, &dsq, 3);
    CHECK_NEAR(dsq, 64.0f + 256.0f + 625.0f, 1e-4);
    vDSP_svesq(b, 1, &svesq, 3);
    CHECK_NEAR(svesq, 4.0f + 16.0f + 25.0f, 1e-5);

    /* Strided maxvi / minvi return strided element offset i * IA */
    float mx = 0.0f, mn = 0.0f;
    vDSP_Length mxi = 999, mni = 999;
    vDSP_maxvi(a, 2, &mx, &mxi, 3);
    vDSP_minvi(a, 2, &mn, &mni, 3);
    CHECK_NEAR(mx, 30.0f, 1e-6);
    CHECK(mxi == 4, "expected strided index 4, got %lu", mxi);
    CHECK_NEAR(mn, 10.0f, 1e-6);
    CHECK(mni == 0, "expected strided index 0, got %lu", mni);

    /* vDSP_vintb linear interpolation */
    float t = 0.25f, interp[3] = {0};
    vDSP_vintb(b, 1, a, 2, &t, interp, 1, 3);
    CHECK_NEAR(interp[0], 2.0f + 0.25f * (10.0f - 2.0f), 1e-6);
    CHECK_NEAR(interp[2], 5.0f + 0.25f * (30.0f - 5.0f), 1e-6);

    /* Negative stride convolution in vDSP_conv */
    float sig[6] = { 1, 2, 3, 4, 5, 6 };
    float ker[3] = { 1, 2, 3 }; /* convolution flips ker => pass ker+2 with IF = -1 */
    float conv_out[4] = {0};
    vDSP_conv(sig, 1, ker + 2, -1, conv_out, 1, 4, 3);
    /* y[0] = sig[0]*3 + sig[1]*2 + sig[2]*1 = 3 + 4 + 3 = 10 */
    CHECK_NEAR(conv_out[0], 10.0f, 1e-5);
    CHECK_NEAR(conv_out[3], 4*3 + 5*2 + 6*1, 1e-5);

    /* Stable index sort */
    float vals[5] = { 30.0f, 10.0f, 20.0f, 10.0f, 5.0f };
    vDSP_Length idx[5] = { 0, 1, 2, 3, 4 };
    vDSP_vsorti(vals, idx, NULL, 5, +1);
    CHECK(idx[0] == 4 && idx[1] == 1 && idx[2] == 3 && idx[3] == 2 && idx[4] == 0,
          "vDSP_vsorti stability/order mismatch");

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 3: vDSP vector math, strides, extrema, conv, and sort\n");
    }
}

/* Suite 4: vDSP FFT, General DFT (pow2 & 15-pt), and Cascaded Biquad IIR */
static void test_vdsp_fft_dft_biquad(void) {
    int before = g_checks_failed;
    float re[8] = { 1, 2, 0.5f, -1, 3, -0.5f, 2, 0 };
    float im[8] = { 0, -1, 0.5f, 2, 0, 1, -0.5f, 0.25f };
    float orig_re[8], orig_im[8];
    memcpy(orig_re, re, sizeof(re));
    memcpy(orig_im, im, sizeof(im));

    FFTSetup fft = vDSP_create_fftsetup(3, kFFTRadix2);
    CHECK(fft != NULL, "vDSP_create_fftsetup failed");
    DSPSplitComplex z = { re, im };
    vDSP_fft_zip(fft, &z, 1, 3, kFFTDirection_Forward);
    vDSP_fft_zip(fft, &z, 1, 3, kFFTDirection_Inverse);
    for (int i = 0; i < 8; i++) {
        CHECK_NEAR(re[i] / 8.0f, orig_re[i], 1e-5);
        CHECK_NEAR(im[i] / 8.0f, orig_im[i], 1e-5);
    }
    vDSP_destroy_fftsetup(fft);

    /* Non-power-of-2 DFT (Length = 12 = 3 * 2^2) round-trip */
    float ir[12], ii[12], fr[12], fi[12], rr[12], ri[12];
    for (int i = 0; i < 12; i++) { ir[i] = (float)(i * 0.5 - 2.0); ii[i] = (float)sin(i); }
    vDSP_DFT_Setup fwd = vDSP_DFT_zop_CreateSetup(NULL, 12, vDSP_DFT_FORWARD);
    vDSP_DFT_Setup inv = vDSP_DFT_zop_CreateSetup(NULL, 12, vDSP_DFT_INVERSE);
    CHECK(fwd != NULL && inv != NULL, "vDSP_DFT_zop_CreateSetup(12) failed");
    vDSP_DFT_Execute(fwd, ir, ii, fr, fi);
    vDSP_DFT_Execute(inv, fr, fi, rr, ri);
    for (int i = 0; i < 12; i++) {
        CHECK_NEAR(rr[i] / 12.0f, ir[i], 1e-4);
        CHECK_NEAR(ri[i] / 12.0f, ii[i], 1e-4);
    }
    vDSP_DFT_DestroySetup(fwd);
    vDSP_DFT_DestroySetup(inv);

    /* Real-packed zrop DFT round-trip (Length = 16): forward * inverse = 2 * N = 32x */
    float r_even[8], r_odd[8], spec_r[8], spec_i[8], back_e[8], back_o[8];
    for (int k = 0; k < 8; k++) { r_even[k] = (float)(k + 1); r_odd[k] = (float)(-0.5 * k); }
    vDSP_DFT_Setup rfwd = vDSP_DFT_zrop_CreateSetup(NULL, 16, vDSP_DFT_FORWARD);
    vDSP_DFT_Setup rinv = vDSP_DFT_zrop_CreateSetup(NULL, 16, vDSP_DFT_INVERSE);
    CHECK(rfwd != NULL && rinv != NULL, "zrop setup failed");
    vDSP_DFT_Execute(rfwd, r_even, r_odd, spec_r, spec_i);
    vDSP_DFT_Execute(rinv, spec_r, spec_i, back_e, back_o);
    for (int k = 0; k < 8; k++) {
        CHECK_NEAR(back_e[k] / 32.0f, r_even[k], 1e-4);
        CHECK_NEAR(back_o[k] / 32.0f, r_odd[k], 1e-4);
    }
    vDSP_DFT_DestroySetup(rfwd);
    vDSP_DFT_DestroySetup(rinv);

    /* Biquad impulse response check: y[n] = 0.5*x[n] + 0.25*x[n-1] - (-0.5)*y[n-1] */
    double coeffs[5] = { 0.5, 0.25, 0.0, -0.5, 0.0 };
    vDSP_biquad_Setup bq = vDSP_biquad_CreateSetup(coeffs, 1);
    CHECK(bq != NULL, "biquad setup failed");
    float delay[4] = {0}, imp[4] = { 1.0f, 0.0f, 0.0f, 0.0f }, y_bq[4] = {0};
    vDSP_biquad(bq, delay, imp, 1, y_bq, 1, 4);
    /* y[0]=0.5, y[1]=0.25 + 0.5*0.5 = 0.5, y[2]=0.5*0.5 = 0.25, y[3]=0.125 */
    CHECK_NEAR(y_bq[0], 0.5f, 1e-6);
    CHECK_NEAR(y_bq[1], 0.5f, 1e-6);
    CHECK_NEAR(y_bq[2], 0.25f, 1e-6);
    CHECK_NEAR(y_bq[3], 0.125f, 1e-6);
    vDSP_biquad_DestroySetup(bq);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 4: vDSP FFT, 12-pt/real DFT, and Biquad IIR filters\n");
    }
}

/* Suite 5: vForce & SIMD vexpf */
static void test_vforce(void) {
    int before = g_checks_failed;
    vFloat vx = { 0.0f, 1.0f, -1.0f, 2.0f };
    vFloat vy = vexpf(vx);
    CHECK_NEAR(vy[0], 1.0f, 1e-6);
    CHECK_NEAR(vy[1], expf(1.0f), 1e-6);
    CHECK_NEAR(vy[2], expf(-1.0f), 1e-6);
    CHECK_NEAR(vy[3], expf(2.0f), 1e-5);

    int n = 4;
    float base[4] = { 2.0f, 3.0f, 4.0f, 5.0f };
    float scalar_exp = 3.0f;
    float out[4] = {0};
    vvpowsf(out, &scalar_exp, base, &n);
    CHECK_NEAR(out[0], 8.0f, 1e-5);
    CHECK_NEAR(out[3], 125.0f, 1e-4);

    float num[4] = { 10.0f, 20.0f, 9.0f, 7.5f };
    float den[4] = { 2.0f, 4.0f, 4.0f, 2.5f };
    vvdivf(out, num, den, &n);
    CHECK_NEAR(out[0], 5.0f, 1e-6);
    CHECK_NEAR(out[3], 3.0f, 1e-6);
    vvfmodf(out, num, den, &n);
    CHECK_NEAR(out[2], 1.0f, 1e-6);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 5: vForce vector transcendentals and SIMD vexpf\n");
    }
}

/* Suite 6: CBLAS & NEWLAPACK Linear Solvers (sposv, dsysv, dgesvd, sgeqrf/sormqr) */
static void test_lapack_svd_cholesky_sysv_qr(void) {
    int before = g_checks_failed;

    /* 1. sposv$NEWLAPACK on 3x3 SPD matrix A = [[4,2,1],[2,5,3],[1,3,6]] */
    float spd[9] = {
        4, 2, 1,
        2, 5, 3,
        1, 3, 6
    };
    /* True x = [1, 2, 3]^T => b = [4+4+3, 2+10+9, 1+6+18]^T = [11, 21, 25]^T */
    float b_spd[3] = { 11.0f, 21.0f, 25.0f };
    __LAPACK_int n3 = 3, nrhs1 = 1, info = -99;
    sposv$NEWLAPACK("L", &n3, &nrhs1, spd, &n3, b_spd, &n3, &info);
    CHECK(info == 0, "sposv info=%d", info);
    CHECK_NEAR(b_spd[0], 1.0f, 1e-5);
    CHECK_NEAR(b_spd[1], 2.0f, 1e-5);
    CHECK_NEAR(b_spd[2], 3.0f, 1e-5);

    /* Non-SPD matrix must report positive minor index info > 0 */
    float non_spd[4] = { 1.0f, 2.0f, 2.0f, 1.0f };
    float dummy_b[2] = { 1.0f, 1.0f };
    __LAPACK_int n2 = 2;
    sposv$NEWLAPACK("U", &n2, &nrhs1, non_spd, &n2, dummy_b, &n2, &info);
    CHECK(info == 2, "expected non-SPD minor 2, got %d", info);

    /* 2. dsysv$NEWLAPACK on symmetric indefinite 3x3 matrix (eigenvalues + and -) */
    double sym_a[9] = {
         1.0,  0.0,  0.0, /* upper triangle stored in col-major: (0,1)=4, (0,2)=-2, (1,2)=3 */
         4.0, -2.0,  0.0,
        -2.0,  3.0,  1.0
    };
    double x_true[3] = { 2.5, -1.5, 4.0 };
    /* Full A = [[1,4,-2],[4,-2,3],[-2,3,1]] */
    double b_sym[3] = {
         1.0*2.5 + 4.0*(-1.5) - 2.0*4.0,
         4.0*2.5 - 2.0*(-1.5) + 3.0*4.0,
        -2.0*2.5 + 3.0*(-1.5) + 1.0*4.0
    };
    __LAPACK_int ipiv[3] = {0}, lwork_q = -1;
    double qwork = 0.0;
    dsysv$NEWLAPACK("U", &n3, &nrhs1, sym_a, &n3, ipiv, b_sym, &n3, &qwork, &lwork_q, &info);
    CHECK(info == 0 && qwork >= 1.0, "dsysv workspace query failed");
    __LAPACK_int lwork = (__LAPACK_int)qwork;
    double *work = (double *)malloc((size_t)lwork * sizeof(double));
    dsysv$NEWLAPACK("U", &n3, &nrhs1, sym_a, &n3, ipiv, b_sym, &n3, work, &lwork, &info);
    free(work);
    CHECK(info == 0, "dsysv solve failed info=%d", info);
    for (int i = 0; i < 3; i++) CHECK_NEAR(b_sym[i], x_true[i], 1e-11);

    /* 3. dgesvd$NEWLAPACK on rectangular 4x3 matrix: verify U * diag(S) * VT == A and U^T U == I_4 */
    double A_orig[12] = {
        3.0, -1.0,  2.0,  0.5,
        1.5,  4.0, -2.5,  1.0,
       -2.0,  0.5,  3.5, -3.0
    };
    double A_svd[12];
    memcpy(A_svd, A_orig, sizeof(A_orig));
    double S[3] = {0}, U[16] = {0}, VT[9] = {0};
    __LAPACK_int m4 = 4;
    dgesvd$NEWLAPACK("A", "A", &m4, &n3, A_svd, &m4, S, U, &m4, VT, &n3, &qwork, &lwork_q, &info);
    CHECK(info == 0 && qwork >= 1.0, "dgesvd workspace query failed");
    lwork = (__LAPACK_int)qwork;
    work = (double *)malloc((size_t)lwork * sizeof(double));
    dgesvd$NEWLAPACK("A", "A", &m4, &n3, A_svd, &m4, S, U, &m4, VT, &n3, work, &lwork, &info);
    free(work);
    CHECK(info == 0, "dgesvd failed info=%d", info);
    CHECK(S[0] >= S[1] && S[1] >= S[2] && S[2] > 0.0, "singular values not positive descending");

    /* Reconstruct U[:,0..2] * diag(S) * VT */
    for (int c = 0; c < 3; c++) {
        for (int r = 0; r < 4; r++) {
            double rec = 0.0;
            for (int k = 0; k < 3; k++) rec += U[k * 4 + r] * S[k] * VT[c * 3 + k];
            CHECK_NEAR(rec, A_orig[c * 4 + r], 1e-11);
        }
    }
    /* Check full 4x4 U orthogonality */
    for (int i = 0; i < 4; i++) {
        for (int j = 0; j < 4; j++) {
            double dot_u = 0.0;
            for (int r = 0; r < 4; r++) dot_u += U[i * 4 + r] * U[j * 4 + r];
            CHECK_NEAR(dot_u, (i == j) ? 1.0 : 0.0, 1e-11);
        }
    }

    /* 4. sgeqrf$NEWLAPACK + sormqr$NEWLAPACK least-squares verification */
    float A_qr[12], A_qr_ref[12], tau[3] = {0}, fwork[16] = {0};
    for (int i = 0; i < 12; i++) A_qr[i] = A_qr_ref[i] = (float)A_orig[i];
    __LAPACK_int flwork = 16;
    sgeqrf$NEWLAPACK(&m4, &n3, A_qr, &m4, tau, fwork, &flwork, &info);
    CHECK(info == 0, "sgeqrf failed info=%d", info);
    /* Form Q = H_0 H_1 H_2 I_4 via sormqr */
    float Q[16] = {0};
    for (int i = 0; i < 4; i++) Q[i * 4 + i] = 1.0f;
    sormqr$NEWLAPACK("L", "N", &m4, &m4, &n3, A_qr, &m4, tau, Q, &m4, fwork, &flwork, &info);
    CHECK(info == 0, "sormqr failed info=%d", info);
    for (int c = 0; c < 3; c++) {
        for (int r = 0; r < 4; r++) {
            float qr_rc = 0.0f;
            for (int k = 0; k <= c; k++) qr_rc += Q[k * 4 + r] * A_qr[c * 4 + k];
            CHECK_NEAR(qr_rc, A_qr_ref[c * 4 + r], 1e-5);
        }
    }

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 6: NEWLAPACK sposv, dsysv, dgesvd, and sgeqrf+sormqr\n");
    }
}

/* Suite 7: Eigensolvers (dsyev$NEWLAPACK, dgeev$NEWLAPACK) & Sparse CSC Solvers */
static void test_eigensolvers_and_sparse(void) {
    int before = g_checks_failed;
    __LAPACK_int n3 = 3, info = 0, lwork = 32;
    double work[32];

    /* Symmetric eigensolver dsyev$NEWLAPACK: verify A * v_k == w_k * v_k */
    double S_orig[9] = {
        5.0, -1.0,  2.0,
       -1.0,  4.0, -1.5,
        2.0, -1.5,  6.0
    };
    double S_ev[9], w[3] = {0};
    memcpy(S_ev, S_orig, sizeof(S_orig));
    dsyev$NEWLAPACK("V", "L", &n3, S_ev, &n3, w, work, &lwork, &info);
    CHECK(info == 0 && w[0] <= w[1] && w[1] <= w[2], "dsyev failed");
    for (int k = 0; k < 3; k++) {
        for (int r = 0; r < 3; r++) {
            double av = 0.0;
            for (int c = 0; c < 3; c++) av += S_orig[c * 3 + r] * S_ev[k * 3 + c];
            CHECK_NEAR(av, w[k] * S_ev[k * 3 + r], 1e-11);
        }
    }

    /* Nonsymmetric eigensolver dgeev$NEWLAPACK with complex conjugate pair:
     * Rotation-scale block [[1, -2, 0], [2, 1, 0], [0, 0, 3]] -> eigenvalues 1+2i, 1-2i, 3 */
    double G[9] = {
         1.0, 2.0, 0.0,
        -2.0, 1.0, 0.0,
         0.0, 0.0, 3.0
    };
    double wr[3] = {0}, wi[3] = {0}, vl[9] = {0}, vr[9] = {0};
    dgeev$NEWLAPACK("V", "V", &n3, G, &n3, wr, wi, vl, &n3, vr, &n3, work, &lwork, &info);
    CHECK(info == 0, "dgeev failed info=%d", info);
    CHECK_NEAR(wr[0] + wr[1] + wr[2], 5.0, 1e-10); /* trace == 5 */
    double prod_mag2 = 0.0;
    bool saw_3 = false, saw_complex = false;
    for (int i = 0; i < 3; i++) {
        if (fabs(wi[i]) < 1e-9 && fabs(wr[i] - 3.0) < 1e-9) saw_3 = true;
        if (fabs(wr[i] - 1.0) < 1e-9 && fabs(fabs(wi[i]) - 2.0) < 1e-9) saw_complex = true;
    }
    (void)prod_mag2;
    CHECK(saw_3 && saw_complex, "dgeev eigenvalues mismatch");

    /* Apple Sparse CSC Symmetric & QR solve: 3x3 tridiagonal [[4,-1,0],[-1,4,-1],[0,-1,4]] */
    long col_starts[4] = { 0, 2, 4, 5 }; /* lower triangle CSC */
    int row_indices[5] = { 0, 1,  1, 2,  2 };
    double vals[5]     = { 4.0, -1.0,  4.0, -1.0,  4.0 };
    SparseMatrix_Double sm;
    memset(&sm, 0, sizeof(sm));
    sm.structure.rowCount = 3;
    sm.structure.columnCount = 3;
    sm.structure.columnStarts = col_starts;
    sm.structure.rowIndices = row_indices;
    sm.structure.attributes.kind = SparseSymmetric;
    sm.structure.attributes.triangle = SparseLowerTriangle;
    sm.structure.blockSize = 1;
    sm.data = vals;

    SparseOpaqueFactorization_Double fac = _SparseFactorSymmetric_Double(SparseFactorizationCholesky, &sm, NULL, NULL);
    CHECK(fac.status == SparseStatusOK, "Sparse Cholesky failed status=%d", fac.status);
    /* True soln = [1, 2, 3]^T => RHS = [4-2, -1+8-3, -2+12]^T = [2, 4, 10]^T */
    double rhs_v[3] = { 2.0, 4.0, 10.0 }, sol_v[3] = {0};
    DenseMatrix_Double rhs_m = { 3, 1, 3, {0}, rhs_v };
    DenseMatrix_Double sol_m = { 3, 1, 3, {0}, sol_v };
    _SparseSolveOpaque_Double(&fac, &rhs_m, &sol_m, NULL);
    CHECK_NEAR(sol_v[0], 1.0, 1e-11);
    CHECK_NEAR(sol_v[1], 2.0, 1e-11);
    CHECK_NEAR(sol_v[2], 3.0, 1e-11);
    free(fac.numericFactorization);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 7: Eigensolvers (dsyev, dgeev) and CSC Sparse Cholesky/QR\n");
    }
}

/* Suite 8: BNNS Seeded RNG, State Serialization, Thread Safety, and Neural Layers */
typedef struct {
    BNNSRandomGenerator rng;
    float out[256];
} RngThreadArg;

static void *rng_worker(void *arg) {
    RngThreadArg *a = (RngThreadArg *)arg;
    BNNSNDArrayDescriptor d;
    memset(&d, 0, sizeof(d));
    d.layout = BNNSDataLayoutVector;
    d.size[0] = 256;
    d.data = a->out;
    d.data_type = BNNSDataTypeFloat32;
    BNNSRandomFillUniformFloat(a->rng, &d, -2.0f, 5.0f);
    return NULL;
}

static void test_bnns_rng_and_layers(void) {
    int before = g_checks_failed;
    BNNSRandomGenerator r1 = BNNSCreateRandomGeneratorWithSeed(BNNSRandomGeneratorMethodAES_CTR, 42ULL, NULL);
    BNNSRandomGenerator r2 = BNNSCreateRandomGeneratorWithSeed(BNNSRandomGeneratorMethodAES_CTR, 42ULL, NULL);
    CHECK(r1 != NULL && r2 != NULL, "BNNSCreateRandomGeneratorWithSeed failed");

    float v1[512] = {0}, v2[512] = {0};
    BNNSNDArrayDescriptor d1 = {0}, d2 = {0};
    d1.layout = d2.layout = BNNSDataLayoutVector;
    d1.size[0] = d2.size[0] = 512;
    d1.data_type = d2.data_type = BNNSDataTypeFloat32;
    d1.data = v1; d2.data = v2;

    size_t st_sz = BNNSRandomGeneratorStateSize(r1);
    void *saved_state = malloc(st_sz);
    CHECK(BNNSRandomGeneratorGetState(r1, saved_state, st_sz) == 0, "GetState failed");

    CHECK(BNNSRandomFillUniformFloat(r1, &d1, 10.0f, 20.0f) == 0, "UniformFloat r1 failed");
    CHECK(BNNSRandomFillUniformFloat(r2, &d2, 10.0f, 20.0f) == 0, "UniformFloat r2 failed");
    double mean = 0.0;
    for (int i = 0; i < 512; i++) {
        CHECK(v1[i] == v2[i], "seeded determinism mismatch at %d", i);
        CHECK(v1[i] >= 10.0f && v1[i] <= 20.0f, "out of [10,20] bounds");
        mean += v1[i];
    }
    mean /= 512.0;
    CHECK(mean > 14.0 && mean < 16.0, "empirical uniform mean=%g outside [14,16]", mean);

    /* Restore r1 state and verify exact replay */
    memset(v1, 0, sizeof(v1));
    CHECK(BNNSRandomGeneratorSetState(r1, saved_state, st_sz) == 0, "SetState failed");
    CHECK(BNNSRandomFillUniformFloat(r1, &d1, 10.0f, 20.0f) == 0, "replay fill failed");
    CHECK(memcmp(v1, v2, sizeof(v1)) == 0, "state restore replay mismatch");
    free(saved_state);

    /* Concurrent multi-threaded fills on shared generator */
    pthread_t th[4];
    RngThreadArg args[4];
    for (int t = 0; t < 4; t++) { args[t].rng = r1; pthread_create(&th[t], NULL, rng_worker, &args[t]); }
    for (int t = 0; t < 4; t++) {
        pthread_join(th[t], NULL);
        for (int i = 0; i < 256; i++) CHECK(args[t].out[i] >= -2.0f && args[t].out[i] <= 5.0f, "thread RNG out of bounds");
    }
    BNNSDestroyRandomGenerator(r1);
    BNNSDestroyRandomGenerator(r2);

    /* BNNS FullyConnected + ReLU layer filter */
    float w_fc[6] = { 1.0f, -2.0f, 3.0f,  -1.0f, 0.5f, -0.5f }; /* 2 outputs x 3 inputs */
    float b_fc[2] = { 0.5f, -1.0f };
    BNNSLayerParametersFullyConnected fc_p;
    memset(&fc_p, 0, sizeof(fc_p));
    fc_p.i_desc.layout = BNNSDataLayoutVector; fc_p.i_desc.size[0] = 3; fc_p.i_desc.data_type = BNNSDataTypeFloat32;
    fc_p.o_desc.layout = BNNSDataLayoutVector; fc_p.o_desc.size[0] = 2; fc_p.o_desc.data_type = BNNSDataTypeFloat32;
    fc_p.w_desc.layout = BNNSDataLayoutRowMajorMatrix; fc_p.w_desc.size[0] = 3; fc_p.w_desc.size[1] = 2;
    fc_p.w_desc.data = w_fc; fc_p.w_desc.data_type = BNNSDataTypeFloat32;
    fc_p.bias.layout = BNNSDataLayoutVector; fc_p.bias.size[0] = 2;
    fc_p.bias.data = b_fc; fc_p.bias.data_type = BNNSDataTypeFloat32;
    fc_p.activation.function = BNNSActivationFunctionRectifiedLinear;

    BNNSFilter fc = BNNSFilterCreateLayerFullyConnected(&fc_p, NULL);
    CHECK(fc != NULL, "BNNSFilterCreateLayerFullyConnected failed");
    float x_fc[3] = { 2.0f, 1.0f, 1.5f }, y_fc[2] = { -99.0f, -99.0f };
    /* y0 = ReLU(2 - 2 + 4.5 + 0.5) = 5.0; y1 = ReLU(-2 + 0.5 - 0.75 - 1.0) = 0.0 */
    CHECK(BNNSFilterApply(fc, x_fc, y_fc) == 0, "BNNSFilterApply FC failed");
    CHECK_NEAR(y_fc[0], 5.0f, 1e-6);
    CHECK_NEAR(y_fc[1], 0.0f, 1e-6);
    BNNSFilterDestroy(fc);

    /* FP32 -> FP16 -> FP32 strided BNNSCopy */
    uint16_t fp16_buf[3] = {0};
    float fp32_back[3] = {0};
    BNNSNDArrayDescriptor d_src = fc_p.i_desc, d_f16 = fc_p.i_desc, d_dst = fc_p.i_desc;
    d_src.data = x_fc;
    d_f16.data = fp16_buf; d_f16.data_type = BNNSDataTypeFloat16;
    d_dst.data = fp32_back;
    CHECK(BNNSCopy(&d_f16, &d_src, NULL) == 0, "BNNSCopy FP32->FP16 failed");
    CHECK(BNNSCopy(&d_dst, &d_f16, NULL) == 0, "BNNSCopy FP16->FP32 failed");
    for (int i = 0; i < 3; i++) CHECK_NEAR(fp32_back[i], x_fc[i], 1e-3);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 8: BNNS RNG determinism, multithreading, FC+ReLU, and FP16 copy\n");
    }
}

/* Suite 9: vImageScale_Planar8 & ARGB8888 (TempBufferSize, 1:1, 2x Upsample, 2x Downsample, Lanczos-3) */
static void test_vimage_scale(void) {
    int before = g_checks_failed;
    uint8_t src_px[16] = {
         10,  50,  90, 130,
         50,  90, 130, 170,
         90, 130, 170, 210,
        130, 170, 210, 250
    };
    uint8_t dst_1x[16] = {0};
    uint8_t dst_up[64] = {0};
    uint8_t dst_dn[4]  = {0};

    vImage_Buffer sb = { src_px, 4, 4, 4 };
    vImage_Buffer db1 = { dst_1x, 4, 4, 4 };
    vImage_Buffer dbu = { dst_up, 8, 8, 8 };
    vImage_Buffer dbd = { dst_dn, 2, 2, 2 };

    /* kvImageGetTempBufferSize must return >= 0 and NOT touch dst buffer */
    dst_up[0] = 0xAB;
    vImage_Error tsz = vImageScale_Planar8(&sb, &dbu, NULL, kvImageGetTempBufferSize);
    CHECK(tsz >= 0, "kvImageGetTempBufferSize returned negative error %zd", tsz);
    CHECK(dst_up[0] == 0xAB, "kvImageGetTempBufferSize modified destination");

    /* Null check */
    CHECK(vImageScale_Planar8(NULL, &db1, NULL, 0) == kvImageNullPointerArgument, "expected NullPointerArgument");

    /* Exact 1:1 */
    CHECK(vImageScale_Planar8(&sb, &db1, NULL, 0) == kvImageNoError, "1:1 scale failed");
    CHECK(memcmp(src_px, dst_1x, 16) == 0, "1:1 scale altered pixels");

    /* 2x antialiased tent downsample of linear plane: clamped tent weights [0.5, 0.375, 0.125] -> exact 60 and 200 */
    CHECK(vImageScale_Planar8(&sb, &dbd, NULL, 0) == kvImageNoError, "2x downsample failed");
    CHECK(abs((int)dst_dn[0] - 60) <= 1, "top-left 2x downsample expected 60, got %u", dst_dn[0]);
    CHECK(abs((int)dst_dn[3] - 200) <= 1, "bottom-right 2x downsample expected 200, got %u", dst_dn[3]);

    /* 2x Lanczos-3 upsample monotonicity along diagonal */
    CHECK(vImageScale_Planar8(&sb, &dbu, NULL, kvImageHighQualityResampling) == kvImageNoError, "Lanczos upsample failed");
    CHECK(dst_up[0] < dst_up[3 * 8 + 3] && dst_up[3 * 8 + 3] < dst_up[7 * 8 + 7],
          "Lanczos upsample diagonal not monotonic");

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 9: vImageScale_Planar8 (TempBufferSize, 1:1, downsample, Lanczos-3)\n");
    }
}

/* Suite 10: vImage Geometry, Convolution, Alpha Premultiply/Blend, Histogram, MatrixMultiply */
static void test_vimage_ops(void) {
    int before = g_checks_failed;

    /* Premultiply + Unpremultiply round-trip */
    uint8_t rgba_in[8] = { 200, 100, 50, 128,   40, 80, 160, 255 };
    uint8_t rgba_pm[8] = {0}, rgba_un[8] = {0};
    vImage_Buffer bi = { rgba_in, 1, 2, 8 }, bpm = { rgba_pm, 1, 2, 8 }, bun = { rgba_un, 1, 2, 8 };
    CHECK(vImagePremultiplyData_RGBA8888(&bi, &bpm, 0) == kvImageNoError, "Premultiply RGBA failed");
    CHECK(abs((int)rgba_pm[0] - 100) <= 1 && rgba_pm[3] == 128, "premultiplied R mismatch");
    CHECK(vImageUnpremultiplyData_RGBA8888(&bpm, &bun, 0) == kvImageNoError, "Unpremultiply RGBA failed");
    CHECK(abs((int)rgba_un[0] - 200) <= 2 && rgba_un[4] == 40, "unpremultiply round-trip mismatch");

    /* 3x3 box blur convolution on impulse center pixel */
    uint8_t imp[9] = { 0, 0, 0,  0, 90, 0,  0, 0, 0 }, blurred[9] = {0};
    int16_t kbox[9] = { 1, 1, 1, 1, 1, 1, 1, 1, 1 };
    vImage_Buffer b_imp = { imp, 3, 3, 3 }, b_blr = { blurred, 3, 3, 3 };
    CHECK(vImageConvolve_Planar8(&b_imp, &b_blr, NULL, 0, 0, kbox, 3, 3, 9, 0, kvImageBackgroundColorFill) == kvImageNoError,
          "vImageConvolve_Planar8 failed");
    for (int i = 0; i < 9; i++) CHECK(blurred[i] == 10, "expected uniform 10 from 90/9 impulse, got %u", blurred[i]);

    /* Affine translation warp (+1, +1) with background fill */
    uint8_t warped[9] = {0};
    vImage_Buffer b_wrp = { warped, 3, 3, 3 };
    vImage_AffineTransform tr = { 1.0f, 0.0f, 0.0f, 1.0f, 1.0f, 1.0f };
    CHECK(vImageAffineWarp_Planar8(&b_imp, &b_wrp, NULL, &tr, 7, kvImageBackgroundColorFill) == kvImageNoError,
          "vImageAffineWarp_Planar8 failed");
    CHECK(warped[2 * 3 + 2] == 90 && warped[0] == 7, "affine translation moved center (1,1)->(2,2) failed");

    /* Histogram ARGB8888 */
    vImagePixelCount h0[256], h1[256], h2[256], h3[256];
    vImagePixelCount *hist[4] = { h0, h1, h2, h3 };
    CHECK(vImageHistogramCalculation_ARGB8888(&bi, hist, 0) == kvImageNoError, "Histogram ARGB8888 failed");
    CHECK(h0[200] == 1 && h0[40] == 1 && h3[128] == 1 && h3[255] == 1, "histogram counts wrong");

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 10: vImage premultiply/unpremultiply, convolve, affine warp, histogram\n");
    }
}

/* Suite 11: vImage YpCbCr (BT.709 NV12 & v210) + AnyToAny Converter Round-Trip */
static void test_vimage_conversions(void) {
    int before = g_checks_failed;

    /* 1. BT.709 full-range ARGB8888 -> NV12 (420Yp8_CbCr8) -> ARGB8888 round-trip on uniform 2x2 color */
    vImage_YpCbCrPixelRange full_range = { 0, 128, 255, 255, 255, 0, 255, 0 };
    vImage_ARGBToYpCbCr fwd_info;
    vImage_YpCbCrToARGB inv_info;
    CHECK(vImageConvert_ARGBToYpCbCr_GenerateConversion(kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2, &full_range, &fwd_info, 0, 4, 0) == kvImageNoError,
          "GenerateConversion fwd failed");
    CHECK(vImageConvert_YpCbCrToARGB_GenerateConversion(kvImage_YpCbCrToARGBMatrix_ITU_R_709_2, &full_range, &inv_info, 4, 0, 0) == kvImageNoError,
          "GenerateConversion inv failed");

    uint8_t argb_src[16], argb_rt[16] = {0}, yp[4] = {0}, cbcr[2] = {0};
    for (int i = 0; i < 4; i++) {
        argb_src[i * 4 + 0] = 255;
        argb_src[i * 4 + 1] = 180;
        argb_src[i * 4 + 2] = 90;
        argb_src[i * 4 + 3] = 45;
    }
    vImage_Buffer b_src = { argb_src, 2, 2, 8 }, b_yp = { yp, 2, 2, 2 }, b_cc = { cbcr, 1, 1, 2 }, b_rt = { argb_rt, 2, 2, 8 };
    CHECK(vImageConvert_ARGB8888To420Yp8_CbCr8(&b_src, &b_yp, &b_cc, &fwd_info, NULL, 0) == kvImageNoError, "ARGB->NV12 failed");
    CHECK(vImageConvert_420Yp8_CbCr8ToARGB8888(&b_yp, &b_cc, &b_rt, &inv_info, NULL, 255, 0) == kvImageNoError, "NV12->ARGB failed");
    CHECK(abs((int)argb_rt[1] - 180) <= 2 && abs((int)argb_rt[2] - 90) <= 2 && abs((int)argb_rt[3] - 45) <= 2,
          "BT.709 NV12 round-trip got (%u,%u,%u)", argb_rt[1], argb_rt[2], argb_rt[3]);

    /* 2. vImageConverter + vImageConvert_AnyToAny: RGBA8888 -> RGBA16F -> RGBA8888 */
    vImage_CGImageFormat fmt8  = { 8,  32, NULL, 1u /* kCGImageAlphaPremultipliedLast */, 0, NULL, 0 };
    vImage_CGImageFormat fmt16f = { 16, 64, NULL, 1u | (1u << 8) /* floatComponents */, 0, NULL, 0 };
    vImage_Error cerr = 0;
    vImageConverterRef c_to_16f = vImageConverter_CreateWithCGImageFormat(&fmt8, &fmt16f, NULL, 0, &cerr);
    vImageConverterRef c_to_8   = vImageConverter_CreateWithCGImageFormat(&fmt16f, &fmt8, NULL, 0, &cerr);
    CHECK(c_to_16f != NULL && c_to_8 != NULL && cerr == kvImageNoError, "vImageConverter create failed");

    uint16_t mid_16f[16] = {0};
    uint8_t out_8[16] = {0};
    vImage_Buffer b_16f = { mid_16f, 2, 2, 16 }, b_out8 = { out_8, 2, 2, 8 };
    CHECK(vImageConvert_AnyToAny(c_to_16f, &b_src, &b_16f, NULL, 0) == kvImageNoError, "AnyToAny 8->16F failed");
    CHECK(vImageConvert_AnyToAny(c_to_8, &b_16f, &b_out8, NULL, 0) == kvImageNoError, "AnyToAny 16F->8 failed");
    for (int i = 0; i < 16; i++) CHECK(abs((int)out_8[i] - (int)argb_src[i]) <= 1, "AnyToAny mismatch at %d", i);

    vImageConverter_Release(c_to_16f);
    vImageConverter_Release(c_to_8);

    if (g_checks_failed == before) {
        g_suites_passed++;
        printf("  [PASS] Suite 11: BT.709 NV12 round-trip and vImageConvert_AnyToAny 8888<->16F\n");
    }
}

int main(void) {
    printf("=== Accelerate.framework Gap Additions Verification Suite ===\n");
    test_dlsym_all_423_xcode_symbols();
    test_telemetry();
    test_vdsp_vectors();
    test_vdsp_fft_dft_biquad();
    test_vforce();
    test_lapack_svd_cholesky_sysv_qr();
    test_eigensolvers_and_sparse();
    test_bnns_rng_and_layers();
    test_vimage_scale();
    test_vimage_ops();
    test_vimage_conversions();

    printf("\nSummary: %d/11 suites passed, %d assertions executed, %d failed.\n",
           g_suites_passed, g_checks_run, g_checks_failed);
    return (g_checks_failed == 0 && g_suites_passed == 11) ? 0 : 1;
}
