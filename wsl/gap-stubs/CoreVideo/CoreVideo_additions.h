#ifndef COREVIDEO_ADDITIONS_H
#define COREVIDEO_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * CoreVideo Return Codes, Option Flags, Pixel Format FourCCs & Time Types
 * ============================================================================ */

typedef int32_t CVReturn;
typedef uint64_t CVOptionFlags;
typedef uint64_t CVPixelBufferLockFlags;
typedef uint32_t OSType;
typedef unsigned long CFTypeID;
typedef long CFIndex;
typedef uint8_t Boolean;
typedef uint32_t CGDirectDisplayID;
typedef uint32_t CGOpenGLDisplayMask;

enum {
    kCVReturnSuccess                         = 0,
    kCVReturnFirst                           = -6660,
    kCVReturnError                           = -6660,
    kCVReturnInvalidArgument                 = -6661,
    kCVReturnAllocationFailed                = -6662,
    kCVReturnUnsupported                     = -6663,
    kCVReturnInvalidDisplay                  = -6670,
    kCVReturnDisplayLinkAlreadyRunning       = -6671,
    kCVReturnDisplayLinkNotRunning           = -6672,
    kCVReturnDisplayLinkCallbacksNotSet      = -6673,
    kCVReturnInvalidPixelFormat              = -6680,
    kCVReturnInvalidSize                     = -6681,
    kCVReturnInvalidPixelBufferAttributes    = -6682,
    kCVReturnPixelBufferNotOpenGLCompatible  = -6683,
    kCVReturnPixelBufferNotMetalCompatible   = -6684,
    kCVReturnWouldExceedAllocationThreshold  = -6689,
    kCVReturnPoolAllocationFailed            = -6690,
    kCVReturnInvalidPoolAttributes           = -6691,
    kCVReturnLast                            = -6699
};

enum {
    kCVPixelBufferLock_ReadOnly = 0x00000001ULL
};

enum {
    kCVPixelBufferPoolFlushExcessBuffers = 0x00000001ULL
};

typedef enum CVAttachmentMode {
    kCVAttachmentMode_ShouldNotPropagate = 0,
    kCVAttachmentMode_ShouldPropagate    = 1
} CVAttachmentMode;

/* Standard CoreVideo Pixel Format FourCC Constants */
enum {
    kCVPixelFormatType_32ARGB                        = 0x00000020U,
    kCVPixelFormatType_32BGRA                        = 0x42475241U, /* 'BGRA' */
    kCVPixelFormatType_32RGBA                        = 0x52474241U, /* 'RGBA' */
    kCVPixelFormatType_64RGBAHalf                    = 0x52476841U, /* 'RGhA' */
    kCVPixelFormatType_OneComponent8                 = 0x4C303038U, /* 'L008' */
    kCVPixelFormatType_OneComponent16Half            = 0x4C303068U, /* 'L00h' */
    kCVPixelFormatType_TwoComponent8                 = 0x32433038U, /* '2C08' */
    kCVPixelFormatType_DepthFloat32                  = 0x66646570U, /* 'fdep' */
    kCVPixelFormatType_420YpCbCr8Planar              = 0x79343230U, /* 'y420' */
    kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange  = 0x34323076U, /* '420v' */
    kCVPixelFormatType_420YpCbCr8BiPlanarFullRange   = 0x34323066U, /* '420f' */
    kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange = 0x78343230U  /* 'x420' */
};

enum {
    kCVTimeIsIndefinite = (1 << 0)
};

enum {
    kCVTimeStampVideoTimeValid          = (1ULL << 0),
    kCVTimeStampHostTimeValid           = (1ULL << 1),
    kCVTimeStampSMPTETimeValid          = (1ULL << 2),
    kCVTimeStampVideoRefreshPeriodValid = (1ULL << 3),
    kCVTimeStampRateScalarValid         = (1ULL << 4),
    kCVTimeStampVideoHostTimeValid      = (kCVTimeStampVideoTimeValid | kCVTimeStampHostTimeValid)
};

typedef struct CVSize {
    double width;
    double height;
} CVSize;

typedef struct CVPoint {
    double x;
    double y;
} CVPoint;

typedef struct CVRect {
    CVPoint origin;
    CVSize size;
} CVRect;

typedef struct CVTime {
    int64_t timeValue;
    int32_t timeScale;
    int32_t flags;
} CVTime;

typedef struct CVSMPTETime {
    int16_t subframes;
    int16_t subframeDivisor;
    uint32_t counter;
    uint32_t type;
    uint32_t flags;
    int16_t hours;
    int16_t minutes;
    int16_t seconds;
    int16_t frames;
} CVSMPTETime;

typedef struct CVTimeStamp {
    uint32_t version;
    int32_t videoTimeScale;
    int64_t videoTime;
    uint64_t hostTime;
    double rateScalar;
    int64_t videoRefreshPeriod;
    CVSMPTETime smpteTime;
    uint64_t flags;
    uint64_t reserved;
} CVTimeStamp;

/* Opaque CoreVideo Reference Types */
typedef struct __CVBuffer *CVBufferRef;
typedef CVBufferRef CVImageBufferRef;
typedef CVImageBufferRef CVPixelBufferRef;
typedef CVImageBufferRef CVMetalTextureRef;
typedef struct __CVPixelBufferPool *CVPixelBufferPoolRef;
typedef struct __CVMetalTextureCache *CVMetalTextureCacheRef;
typedef struct __CVDisplayLink *CVDisplayLinkRef;
typedef struct CVDictionary CVDictionary;

/* Clang Block ABI layout for CVDisplayLinkOutputHandler */
typedef struct CVBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    CVReturn (*invoke)(void *block_self,
                       CVDisplayLinkRef displayLink,
                       const CVTimeStamp *inNow,
                       const CVTimeStamp *inOutputTime,
                       CVOptionFlags flagsIn,
                       CVOptionFlags *flagsOut);
    void *descriptor;
} CVBlockLiteral;

typedef void (*CVPixelBufferReleaseBytesCallback)(void *releaseRefCon, const void *baseAddress);
typedef void (*CVPixelBufferReleasePlanarBytesCallback)(void *releaseRefCon,
                                                        const void *dataPtr,
                                                        size_t dataSize,
                                                        size_t numberOfPlanes,
                                                        const void *planeAddresses[]);

typedef CVReturn (*CVDisplayLinkOutputCallback)(CVDisplayLinkRef displayLink,
                                                const CVTimeStamp *inNow,
                                                const CVTimeStamp *inOutputTime,
                                                CVOptionFlags flagsIn,
                                                CVOptionFlags *flagsOut,
                                                void *displayLinkContext);

/* ============================================================================
 * Diagnostic Call Logger & Lightweight Attribute Dictionary Helpers
 * ============================================================================ */

void CVAdditionsSetLogStderr(bool enabled);
uint64_t CVAdditionsGetLoggedCallCount(void);
const char *CVAdditionsGetLastLoggedFunction(void);
void CVAdditionsLogCall(const char *func, const char *fmt, ...);

CVDictionary *CVDictionaryCreateMutable(void);
void CVDictionaryDestroy(CVDictionary *dict);
void CVDictionarySetInt(CVDictionary *dict, const char *key, int64_t val);
void CVDictionarySetBool(CVDictionary *dict, const char *key, bool val);
void CVDictionarySetString(CVDictionary *dict, const char *key, const char *val);
void CVDictionarySetPointer(CVDictionary *dict, const char *key, const void *ptr);
bool CVDictionaryGetInt(const CVDictionary *dict, const char *key, int64_t *out_val);
bool CVDictionaryGetBool(const CVDictionary *dict, const char *key, bool *out_val);
const char *CVDictionaryGetString(const CVDictionary *dict, const char *key);
const void *CVDictionaryGetPointer(const CVDictionary *dict, const char *key);
size_t CVDictionaryGetCount(const CVDictionary *dict);

/* ============================================================================
 * Exported CoreVideo Time & String Key Constants (Xcode 27.2 + Darling Superset)
 * ============================================================================ */

extern const CVTime kCVZeroTime;
extern const CVTime kCVIndefiniteTime;

/* ImageBuffer Keys & Values */
extern const char * const kCVImageBufferCGColorSpaceKey;
extern const char * const kCVImageBufferCleanApertureKey;
extern const char * const kCVImageBufferCleanApertureWidthKey;
extern const char * const kCVImageBufferCleanApertureHeightKey;
extern const char * const kCVImageBufferCleanApertureHorizontalOffsetKey;
extern const char * const kCVImageBufferCleanApertureVerticalOffsetKey;
extern const char * const kCVImageBufferPreferredCleanApertureKey;
extern const char * const kCVImageBufferDisplayDimensionsKey;
extern const char * const kCVImageBufferDisplayWidthKey;
extern const char * const kCVImageBufferDisplayHeightKey;
extern const char * const kCVImageBufferPixelAspectRatioKey;
extern const char * const kCVImageBufferPixelAspectRatioHorizontalSpacingKey;
extern const char * const kCVImageBufferPixelAspectRatioVerticalSpacingKey;
extern const char * const kCVImageBufferGammaLevelKey;
extern const char * const kCVImageBufferICCProfileKey;
extern const char * const kCVImageBufferHorizontalDisparityAdjustmentKey;

extern const char * const kCVImageBufferYCbCrMatrixKey;
extern const char * const kCVImageBufferYCbCrMatrix_ITU_R_709_2;
extern const char * const kCVImageBufferYCbCrMatrix_ITU_R_601_4;
extern const char * const kCVImageBufferYCbCrMatrix_SMPTE_240M_1995;
extern const char * const kCVImageBufferYCbCrMatrix_ITU_R_2020;

extern const char * const kCVImageBufferColorPrimariesKey;
extern const char * const kCVImageBufferColorPrimaries_ITU_R_709_2;
extern const char * const kCVImageBufferColorPrimaries_EBU_3213;
extern const char * const kCVImageBufferColorPrimaries_SMPTE_C;
extern const char * const kCVImageBufferColorPrimaries_ITU_R_2020;
extern const char * const kCVImageBufferColorPrimaries_P3_D65;

extern const char * const kCVImageBufferTransferFunctionKey;
extern const char * const kCVImageBufferTransferFunction_ITU_R_709_2;
extern const char * const kCVImageBufferTransferFunction_SMPTE_240M_1995;
extern const char * const kCVImageBufferTransferFunction_UseGamma;
extern const char * const kCVImageBufferTransferFunction_ITU_R_2020;
extern const char * const kCVImageBufferTransferFunction_ITU_R_2100_HLG;
extern const char * const kCVImageBufferTransferFunction_Linear;
extern const char * const kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ;
extern const char * const kCVImageBufferTransferFunction_SMPTE_ST_428_1;
extern const char * const kCVImageBufferTransferFunction_SMPTE_C;
extern const char * const kCVImageBufferTransferFunction_sRGB;

extern const char * const kCVImageBufferChromaLocationBottomFieldKey;
extern const char * const kCVImageBufferChromaLocationTopFieldKey;
extern const char * const kCVImageBufferChromaLocation_Left;
extern const char * const kCVImageBufferChromaLocation_Center;
extern const char * const kCVImageBufferChromaLocation_TopLeft;
extern const char * const kCVImageBufferChromaLocation_Top;
extern const char * const kCVImageBufferChromaLocation_BottomLeft;
extern const char * const kCVImageBufferChromaLocation_Bottom;
extern const char * const kCVImageBufferChromaLocation_DV420;

/* PixelBuffer & Pool Keys */
extern const char * const kCVPixelBufferPixelFormatTypeKey;
extern const char * const kCVPixelBufferMemoryAllocatorKey;
extern const char * const kCVPixelBufferWidthKey;
extern const char * const kCVPixelBufferHeightKey;
extern const char * const kCVPixelBufferExtendedPixelsLeftKey;
extern const char * const kCVPixelBufferExtendedPixelsTopKey;
extern const char * const kCVPixelBufferExtendedPixelsRightKey;
extern const char * const kCVPixelBufferExtendedPixelsBottomKey;
extern const char * const kCVPixelBufferBytesPerRowAlignmentKey;
extern const char * const kCVPixelBufferPlaneAlignmentKey;
extern const char * const kCVPixelBufferCGBitmapContextCompatibilityKey;
extern const char * const kCVPixelBufferCGImageCompatibilityKey;
extern const char * const kCVPixelBufferOpenGLCompatibilityKey;
extern const char * const kCVPixelBufferMetalCompatibilityKey;
extern const char * const kCVPixelBufferIOSurfacePropertiesKey;
extern const char * const kCVPixelBufferIOSurfaceOpenGLTextureCompatibilityKey;
extern const char * const kCVPixelBufferIOSurfacePurgeableKey;

extern const char * const kCVPixelBufferPoolMinimumBufferCountKey;
extern const char * const kCVPixelBufferPoolMaximumBufferAgeKey;
extern const char * const kCVPixelBufferPoolAllocationThresholdKey;
extern const char * const kCVPixelBufferPoolScanFreeIOSurfaces;
extern const char * const kCVPixelBufferPoolScanUsedIOSurfaces;

/* Metal Texture & Pixel Format Description Keys */
extern const char * const kCVMetalTextureUsage;
extern const char * const kCVMetalTextureCacheMaximumTextureAgeKey;

extern const char * const kCVPixelFormatName;
extern const char * const kCVPixelFormatConstant;
extern const char * const kCVPixelFormatFourCC;
extern const char * const kCVPixelFormatContainsAlpha;
extern const char * const kCVPixelFormatContainsYCbCr;
extern const char * const kCVPixelFormatContainsRGB;
extern const char * const kCVPixelFormatPlanes;
extern const char * const kCVPixelFormatBitsPerBlock;
extern const char * const kCVPixelFormatBlockWidth;
extern const char * const kCVPixelFormatBlockHeight;
extern const char * const kCVPixelFormatOpenGLCompatibility;
extern const char * const kCVPixelFormatMetalCompatibility;
extern const char * const kCVPixelFormatComponentRange;
extern const char * const kCVPixelFormatComponentRange_VideoRange;
extern const char * const kCVPixelFormatComponentRange_FullRange;
extern const char * const kCVPixelFormatComponentRange_WideRange;

/* ============================================================================
 * Host Time, CVBuffer, CVImageBuffer, CVPixelFormatDescription & CVPixelBuffer
 * ============================================================================ */

uint64_t CVGetCurrentHostTime(void);
double CVGetHostClockFrequency(void);
uint32_t CVGetHostClockMinimumTimeDelta(void);

/* CVBuffer */
CVBufferRef CVBufferRetain(CVBufferRef buffer);
void CVBufferRelease(CVBufferRef buffer);
void CVBufferSetAttachment(CVBufferRef buffer, const char *key, const void *value, CVAttachmentMode attachmentMode);
const void *CVBufferGetAttachment(CVBufferRef buffer, const char *key, CVAttachmentMode *attachmentModeOut);
const void *CVBufferCopyAttachment(CVBufferRef buffer, const char *key, CVAttachmentMode *attachmentModeOut);
void CVBufferRemoveAttachment(CVBufferRef buffer, const char *key);
void CVBufferRemoveAllAttachments(CVBufferRef buffer);
CVDictionary *CVBufferGetAttachments(CVBufferRef buffer, CVAttachmentMode attachmentMode);
CVDictionary *CVBufferCopyAttachments(CVBufferRef buffer, CVAttachmentMode attachmentMode);
void CVBufferSetAttachments(CVBufferRef buffer, const CVDictionary *theAttachments, CVAttachmentMode attachmentMode);
void CVBufferPropagateAttachments(CVBufferRef sourceBuffer, CVBufferRef destinationBuffer);
Boolean CVBufferHasAttachment(CVBufferRef buffer, const char *key);

/* CVImageBuffer */
CVSize CVImageBufferGetEncodedSize(CVImageBufferRef imageBuffer);
CVSize CVImageBufferGetDisplaySize(CVImageBufferRef imageBuffer);
CVRect CVImageBufferGetCleanRect(CVImageBufferRef imageBuffer);
Boolean CVImageBufferIsFlipped(CVImageBufferRef imageBuffer);
void *CVImageBufferGetColorSpace(CVImageBufferRef imageBuffer);
void *CVImageBufferCreateColorSpaceFromAttachments(const CVDictionary *attachments);
CVReturn CVImageBufferSetCleanAperture(CVImageBufferRef imageBuffer, double width, double height, double hOffset, double vOffset);
CVReturn CVImageBufferSetDisplayDimensions(CVImageBufferRef imageBuffer, double width, double height);

/* CVPixelFormatDescription */
CVDictionary *CVPixelFormatDescriptionCreateWithPixelFormatType(const void *allocator, OSType pixelFormat);
void CVPixelFormatDescriptionRegisterDescriptionWithPixelFormatType(const CVDictionary *description, OSType pixelFormat);

/* CVPixelBuffer */
CFTypeID CVPixelBufferGetTypeID(void);
CVPixelBufferRef CVPixelBufferRetain(CVPixelBufferRef texture);
void CVPixelBufferRelease(CVPixelBufferRef texture);
CVReturn CVPixelBufferCreate(const void *allocator,
                             size_t width,
                             size_t height,
                             OSType pixelFormatType,
                             const CVDictionary *pixelBufferAttributes,
                             CVPixelBufferRef *pixelBufferOut);
CVReturn CVPixelBufferCreateWithBytes(const void *allocator,
                                      size_t width,
                                      size_t height,
                                      OSType pixelFormatType,
                                      void *baseAddress,
                                      size_t bytesPerRow,
                                      CVPixelBufferReleaseBytesCallback releaseCallback,
                                      void *releaseRefCon,
                                      const CVDictionary *pixelBufferAttributes,
                                      CVPixelBufferRef *pixelBufferOut);
CVReturn CVPixelBufferCreateWithPlanarBytes(const void *allocator,
                                            size_t width,
                                            size_t height,
                                            OSType pixelFormatType,
                                            void *dataPtr,
                                            size_t dataSize,
                                            size_t numberOfPlanes,
                                            void *planeBaseAddress[],
                                            size_t planeWidth[],
                                            size_t planeHeight[],
                                            size_t planeBytesPerRow[],
                                            CVPixelBufferReleasePlanarBytesCallback releaseCallback,
                                            void *releaseRefCon,
                                            const CVDictionary *pixelBufferAttributes,
                                            CVPixelBufferRef *pixelBufferOut);
CVReturn CVPixelBufferCreateWithIOSurface(const void *allocator,
                                          void *surface,
                                          const CVDictionary *pixelBufferAttributes,
                                          CVPixelBufferRef *pixelBufferOut);
CVReturn CVPixelBufferCreateResolvedAttributesDictionary(const void *allocator,
                                                         const CVDictionary * const *attributes,
                                                         size_t count,
                                                         CVDictionary **resolvedDictionaryOut);
CVReturn CVPixelBufferLockBaseAddress(CVPixelBufferRef pixelBuffer, CVPixelBufferLockFlags lockFlags);
CVReturn CVPixelBufferUnlockBaseAddress(CVPixelBufferRef pixelBuffer, CVPixelBufferLockFlags unlockFlags);
size_t CVPixelBufferGetWidth(CVPixelBufferRef pixelBuffer);
size_t CVPixelBufferGetHeight(CVPixelBufferRef pixelBuffer);
OSType CVPixelBufferGetPixelFormatType(CVPixelBufferRef pixelBuffer);
void *CVPixelBufferGetBaseAddress(CVPixelBufferRef pixelBuffer);
size_t CVPixelBufferGetBytesPerRow(CVPixelBufferRef pixelBuffer);
size_t CVPixelBufferGetDataSize(CVPixelBufferRef pixelBuffer);
Boolean CVPixelBufferIsPlanar(CVPixelBufferRef pixelBuffer);
size_t CVPixelBufferGetPlaneCount(CVPixelBufferRef pixelBuffer);
size_t CVPixelBufferGetWidthOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex);
size_t CVPixelBufferGetHeightOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex);
void *CVPixelBufferGetBaseAddressOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex);
size_t CVPixelBufferGetBytesPerRowOfPlane(CVPixelBufferRef pixelBuffer, size_t planeIndex);
void CVPixelBufferGetExtendedPixels(CVPixelBufferRef pixelBuffer,
                                    size_t *extraColumnsOnLeft,
                                    size_t *extraColumnsOnRight,
                                    size_t *extraRowsOnTop,
                                    size_t *extraRowsOnBottom);
CVReturn CVPixelBufferFillExtendedPixels(CVPixelBufferRef pixelBuffer);
void *CVPixelBufferGetIOSurface(CVPixelBufferRef pixelBuffer);

/* ============================================================================
 * CVPixelBufferPool, CVMetalTextureCache, CVMetalTexture & CVDisplayLink
 * ============================================================================ */

CFTypeID CVPixelBufferPoolGetTypeID(void);
CVPixelBufferPoolRef CVPixelBufferPoolRetain(CVPixelBufferPoolRef pixelBufferPool);
void CVPixelBufferPoolRelease(CVPixelBufferPoolRef pixelBufferPool);
CVReturn CVPixelBufferPoolCreate(const void *allocator,
                                 const CVDictionary *poolAttributes,
                                 const CVDictionary *pixelBufferAttributes,
                                 CVPixelBufferPoolRef *poolOut);
const CVDictionary *CVPixelBufferPoolGetAttributes(CVPixelBufferPoolRef pool);
const CVDictionary *CVPixelBufferPoolGetPixelBufferAttributes(CVPixelBufferPoolRef pool);
CVReturn CVPixelBufferPoolCreatePixelBuffer(const void *allocator,
                                            CVPixelBufferPoolRef pixelBufferPool,
                                            CVPixelBufferRef *pixelBufferOut);
CVReturn CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(const void *allocator,
                                                             CVPixelBufferPoolRef pixelBufferPool,
                                                             const CVDictionary *auxAttributes,
                                                             CVPixelBufferRef *pixelBufferOut);
void CVPixelBufferPoolFlush(CVPixelBufferPoolRef pool, CVOptionFlags options);
size_t CVPixelBufferPoolScanIOSurfacesWithOptions(CVPixelBufferPoolRef pool,
                                                  const char *scanOption,
                                                  void (*visitor)(void *iosurface, void *ctx),
                                                  void *ctx);

/* CVMetalTexture & CVMetalTextureCache */
CFTypeID CVMetalTextureGetTypeID(void);
void *CVMetalTextureGetTexture(CVMetalTextureRef image);
Boolean CVMetalTextureIsFlipped(CVMetalTextureRef image);
void CVMetalTextureGetCleanTexCoords(CVMetalTextureRef image,
                                     float lowerLeft[2],
                                     float lowerRight[2],
                                     float upperRight[2],
                                     float upperLeft[2]);

CFTypeID CVMetalTextureCacheGetTypeID(void);
CVReturn CVMetalTextureCacheCreate(const void *allocator,
                                   const CVDictionary *cacheAttributes,
                                   void *metalDevice,
                                   const CVDictionary *textureAttributes,
                                   CVMetalTextureCacheRef *cacheOut);
CVReturn CVMetalTextureCacheCreateTextureFromImage(const void *allocator,
                                                   CVMetalTextureCacheRef textureCache,
                                                   CVImageBufferRef sourceImage,
                                                   const CVDictionary *textureAttributes,
                                                   uint32_t pixelFormat,
                                                   size_t width,
                                                   size_t height,
                                                   size_t planeIndex,
                                                   CVMetalTextureRef *textureOut);
void CVMetalTextureCacheFlush(CVMetalTextureCacheRef textureCache, CVOptionFlags options);
void CVMetalTextureCacheRelease(CVMetalTextureCacheRef textureCache);

/* CVDisplayLink */
CFTypeID CVDisplayLinkGetTypeID(void);
CVReturn CVDisplayLinkCreateWithCGDisplays(const CGDirectDisplayID *displayArray,
                                           CFIndex count,
                                           CVDisplayLinkRef *displayLinkOut);
CVReturn CVDisplayLinkCreateWithOpenGLDisplayMask(CGOpenGLDisplayMask mask,
                                                  CVDisplayLinkRef *displayLinkOut);
CVReturn CVDisplayLinkCreateWithCGDisplay(CGDirectDisplayID displayID,
                                          CVDisplayLinkRef *displayLinkOut);
CVReturn CVDisplayLinkCreateWithActiveCGDisplays(CVDisplayLinkRef *displayLinkOut);
CVReturn CVDisplayLinkSetCurrentCGDisplay(CVDisplayLinkRef displayLink, CGDirectDisplayID displayID);
CVReturn CVDisplayLinkSetCurrentCGDisplayFromOpenGLContext(CVDisplayLinkRef displayLink,
                                                           void *cglContext,
                                                           void *cglPixelFormat);
CGDirectDisplayID CVDisplayLinkGetCurrentCGDisplay(CVDisplayLinkRef displayLink);
CVReturn CVDisplayLinkSetOutputCallback(CVDisplayLinkRef displayLink,
                                        CVDisplayLinkOutputCallback callback,
                                        void *userInfo);
CVReturn CVDisplayLinkSetOutputHandler(CVDisplayLinkRef displayLink, void *handlerBlock);
CVReturn CVDisplayLinkStart(CVDisplayLinkRef displayLink);
CVReturn CVDisplayLinkStop(CVDisplayLinkRef displayLink);
CVReturn CVDisplayLinkSetPaused(CVDisplayLinkRef displayLink, Boolean paused);
Boolean CVDisplayLinkIsPaused(CVDisplayLinkRef displayLink);
Boolean CVDisplayLinkIsRunning(CVDisplayLinkRef displayLink);
CVTime CVDisplayLinkGetNominalOutputVideoRefreshPeriod(CVDisplayLinkRef displayLink);
CVTime CVDisplayLinkGetOutputVideoLatency(CVDisplayLinkRef displayLink);
double CVDisplayLinkGetActualOutputVideoRefreshPeriod(CVDisplayLinkRef displayLink);
CVReturn CVDisplayLinkGetCurrentTime(CVDisplayLinkRef displayLink, CVTimeStamp *outTime);
CVReturn CVDisplayLinkTranslateTime(CVDisplayLinkRef displayLink,
                                    const CVTimeStamp *inTime,
                                    CVTimeStamp *outTime);
CVDisplayLinkRef CVDisplayLinkRetain(CVDisplayLinkRef displayLink);
void CVDisplayLinkRelease(CVDisplayLinkRef displayLink);
CVReturn CVDisplayLinkStep(CVDisplayLinkRef displayLink);

#ifdef __cplusplus
}
#endif

#endif /* COREVIDEO_ADDITIONS_H */
