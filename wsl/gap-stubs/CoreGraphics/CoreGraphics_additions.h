#ifndef COREGRAPHICS_ADDITIONS_H
#define COREGRAPHICS_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * 1. Fundamental CoreGraphics & CoreFoundation Bridge Types
 * ============================================================================ */

typedef double CGFloat;
typedef unsigned long CFTypeID;
typedef signed long CFIndex;
typedef uint32_t CFStringEncoding;

typedef const void *CFTypeRef;
typedef const struct __CFString *CFStringRef;
typedef const struct __CFData *CFDataRef;
typedef const struct __CFDictionary *CFDictionaryRef;
typedef const struct __CFArray *CFArrayRef;
typedef const struct __CFURL *CFURLRef;
typedef CFTypeRef CFPropertyListRef;

typedef struct CGPoint {
    CGFloat x;
    CGFloat y;
} CGPoint;

typedef struct CGSize {
    CGFloat width;
    CGFloat height;
} CGSize;

typedef struct CGRect {
    CGPoint origin;
    CGSize size;
} CGRect;

typedef enum CGRectEdge {
    CGRectMinXEdge = 0,
    CGRectMinYEdge = 1,
    CGRectMaxXEdge = 2,
    CGRectMaxYEdge = 3
} CGRectEdge;

typedef struct CGAffineTransform {
    CGFloat a, b, c, d;
    CGFloat tx, ty;
} CGAffineTransform;

typedef struct CGFontQuantum {
    CGFloat position;
    CGFloat size;
} CGFontQuantum;

typedef int32_t CGError;
enum {
    kCGErrorSuccess           = 0,
    kCGErrorFailure           = 1000,
    kCGErrorIllegalArgument   = 1001,
    kCGErrorInvalidConnection = 1002,
    kCGErrorInvalidContext    = 1003,
    kCGErrorCannotComplete    = 1004,
    kCGErrorNotImplemented    = 1006,
    kCGErrorRangeCheck        = 1007,
    kCGErrorTypeCheck         = 1008,
    kCGErrorInvalidOperation  = 1010,
    kCGErrorNoneAvailable     = 1011
};

typedef enum CGColorRenderingIntent {
    kCGRenderingIntentDefault              = 0,
    kCGRenderingIntentAbsoluteColorimetric = 1,
    kCGRenderingIntentRelativeColorimetric = 2,
    kCGRenderingIntentPerceptual           = 3,
    kCGRenderingIntentSaturation           = 4
} CGColorRenderingIntent;

typedef enum CGColorSpaceModel {
    kCGColorSpaceModelUnknown    = -1,
    kCGColorSpaceModelMonochrome = 0,
    kCGColorSpaceModelRGB        = 1,
    kCGColorSpaceModelCMYK       = 2,
    kCGColorSpaceModelLab        = 3,
    kCGColorSpaceModelDeviceN    = 4,
    kCGColorSpaceModelIndexed    = 5,
    kCGColorSpaceModelPattern    = 6,
    kCGColorSpaceModelXYZ        = 7
} CGColorSpaceModel;

typedef uint32_t CGBitmapInfo;
enum {
    kCGBitmapAlphaInfoMask     = 0x1F,
    kCGBitmapFloatInfoMask     = 0xF00,
    kCGBitmapFloatComponents   = (1 << 8),
    kCGBitmapByteOrderMask     = 0x7000,
    kCGBitmapByteOrderDefault  = (0 << 12),
    kCGBitmapByteOrder16Little = (1 << 12),
    kCGBitmapByteOrder32Little = (2 << 12),
    kCGBitmapByteOrder16Big    = (3 << 12),
    kCGBitmapByteOrder32Big    = (4 << 12),
    kCGImagePixelFormatMask    = 0xF0000,
    kCGImagePixelFormatPacked  = (0 << 16)
};

typedef enum CGImageAlphaInfo {
    kCGImageAlphaNone               = 0,
    kCGImageAlphaPremultipliedLast  = 1,
    kCGImageAlphaPremultipliedFirst = 2,
    kCGImageAlphaLast               = 3,
    kCGImageAlphaFirst              = 4,
    kCGImageAlphaNoneSkipLast       = 5,
    kCGImageAlphaNoneSkipFirst      = 6,
    kCGImageAlphaOnly               = 7
} CGImageAlphaInfo;

typedef enum CGLineCap {
    kCGLineCapButt   = 0,
    kCGLineCapRound  = 1,
    kCGLineCapSquare = 2
} CGLineCap;

typedef enum CGLineJoin {
    kCGLineJoinMiter = 0,
    kCGLineJoinRound = 1,
    kCGLineJoinBevel = 2
} CGLineJoin;

typedef enum CGTextDrawingMode {
    kCGTextFill           = 0,
    kCGTextStroke         = 1,
    kCGTextFillStroke     = 2,
    kCGTextInvisible      = 3,
    kCGTextFillClip       = 4,
    kCGTextStrokeClip     = 5,
    kCGTextFillStrokeClip = 6,
    kCGTextClip           = 7
} CGTextDrawingMode;

typedef enum CGPathElementType {
    kCGPathElementMoveToPoint         = 0,
    kCGPathElementAddLineToPoint      = 1,
    kCGPathElementAddQuadCurveToPoint = 2,
    kCGPathElementAddCurveToPoint     = 3,
    kCGPathElementCloseSubpath        = 4
} CGPathElementType;

typedef struct CGPathElement {
    CGPathElementType type;
    CGPoint *points;
} CGPathElement;

typedef uint16_t CGGlyph;
typedef uint32_t CGDirectDisplayID;
typedef uint32_t CGWindowID;
typedef uint32_t CGSConnectionID;
typedef uint64_t CGSSpaceID;
typedef uint32_t CGEventTapLocation;
typedef uint32_t CGEventSourceStateID;
typedef uint32_t CGEventFilterMask;
typedef uint32_t CGEventSuppressionState;
typedef uint32_t CGGradientDrawingOptions;

/* Opaque CoreGraphics Handles */
typedef struct CGColorSpace *CGColorSpaceRef;
typedef struct CGColor *CGColorRef;
typedef struct CGColorConversionInfo *CGColorConversionInfoRef;
typedef struct CGColorTransform *CGColorTransformRef;
typedef struct CGColorCurve *CGColorCurveRef;
typedef struct CGColorMatrix *CGColorMatrixRef;
typedef struct CGColorTRC *CGColorTRCRef;

typedef struct CGContext *CGContextRef;
typedef struct CGContextDelegate *CGContextDelegateRef;
typedef struct CGGState *CGGStateRef;
typedef struct CGRenderingState *CGRenderingStateRef;
typedef struct CGClip *CGClipRef;
typedef struct CGClipMask *CGClipMaskRef;
typedef struct CGClipStack *CGClipStackRef;
typedef struct CGSoftMask *CGSoftMaskRef;
typedef struct CGStyle *CGStyleRef;
typedef struct CGDash *CGDashRef;
typedef struct CGTextClipping *CGTextClippingRef;
typedef struct CGFunction *CGFunctionRef;
typedef struct CGGradient *CGGradientRef;
typedef struct CGPattern *CGPatternRef;
typedef struct CGShading *CGShadingRef;
typedef struct CGPDFPage *CGPDFPageRef;

typedef struct CGDataProvider *CGDataProviderRef;
typedef struct CGImage *CGImageRef;
typedef struct CGImageProvider *CGImageProviderRef;
typedef struct CGImageBlock *CGImageBlockRef;
typedef struct CGImageBlockSet *CGImageBlockSetRef;
typedef struct CGNotificationCenter *CGNotificationCenterRef;
typedef const struct CGPath *CGPathRef;
typedef struct CGPath *CGMutablePathRef;
typedef struct CGFont *CGFontRef;
typedef struct CGGlyphBuilder *CGGlyphBuilderRef;
typedef struct CGRegion *CGRegionRef;
typedef struct CGRegionEnumerator *CGRegionEnumeratorRef;
typedef struct CGRegion *CGSRegionObj;
typedef struct CGSBoundingShape *CGSBoundingShapeRef;

typedef struct __CGEvent *CGEventRef;
typedef struct __CGEventTapProxy *CGEventTapProxy;
typedef struct __CFMachPort *CFMachPortRef;
typedef struct CGDisplayMode *CGDisplayModeRef;
typedef struct CGPDFDocument *CGPDFDocumentRef;
typedef const struct __CFUUID *CFUUIDRef;
typedef struct CGPDFOperatorTable *CGPDFOperatorTableRef;
typedef struct CGPDFContentStream *CGPDFContentStreamRef;
typedef struct CGPDFScanner *CGPDFScannerRef;
typedef struct CGPDFStream *CGPDFStreamRef;
typedef struct CGPDFDictionary *CGPDFDictionaryRef;
typedef struct CGPDFArray *CGPDFArrayRef;
typedef struct CGPDFString *CGPDFStringRef;
typedef union CGPDFObject *CGPDFObjectRef;
typedef unsigned char CGPDFBoolean;
typedef long int CGPDFInteger;
typedef CGFloat CGPDFReal;
typedef void (*CGPDFOperatorCallback)(CGPDFScannerRef scanner, void *info);

typedef struct CGDisplayStream *CGDisplayStreamRef;
typedef const struct CGDisplayStreamUpdate *CGDisplayStreamUpdateRef;
typedef struct __CFRunLoopSource *CFRunLoopSourceRef;

typedef enum CGDisplayStreamUpdateRectType {
    kCGDisplayStreamUpdateRefreshedRects    = 0,
    kCGDisplayStreamUpdateMovedRects        = 1,
    kCGDisplayStreamUpdateDirtyRects        = 2,
    kCGDisplayStreamUpdateReducedDirtyRects = 3
} CGDisplayStreamUpdateRectType;

/* Sequential CGDataProvider Callbacks */
typedef size_t (*CGDataProviderGetBytesCallback)(void *info, void *buffer, size_t count);
typedef off_t  (*CGDataProviderSkipForwardCallback)(void *info, off_t count);
typedef void   (*CGDataProviderRewindCallback)(void *info);
typedef void   (*CGDataProviderReleaseInfoCallback)(void *info);

typedef struct CGDataProviderSequentialCallbacks {
    unsigned int version;
    CGDataProviderGetBytesCallback getBytes;
    CGDataProviderSkipForwardCallback skipForward;
    CGDataProviderRewindCallback rewind;
    CGDataProviderReleaseInfoCallback releaseInfo;
} CGDataProviderSequentialCallbacks;

typedef void (*CGNotificationCallback)(CFStringRef name, const void *object, CFDictionaryRef userInfo, void *context);

/* ============================================================================
 * 2. Logging, Diagnostics & Standalone Test Bridge Helpers
 * ============================================================================ */

void     CGStubSetLoggingEnabled(bool enabled);
bool     CGStubIsLoggingEnabled(void);
uint64_t CGStubGetCallCount(void);
void     CGStubResetCallCount(void);

/* Standalone constructors/inspectors for unit testing on Linux without Darling */
const char *CGAdditionsStringGetCString(CFStringRef str);
CFStringRef CGAdditionsStringCreate(const char *cstr);
CFDataRef   CGAdditionsDataCreate(const uint8_t *bytes, size_t len);
const uint8_t *CGAdditionsDataGetBytePtr(CFDataRef data);
size_t      CGAdditionsDataGetLength(CFDataRef data);
void       *CGAdditionsRetain(void *obj);
void        CGAdditionsRelease(void *obj);
int32_t     CGAdditionsGetRetainCount(const void *obj);

CGColorSpaceRef  CGAdditionsColorSpaceCreateNamed(const char *name);
CGColorRef       CGAdditionsColorCreate(CGColorSpaceRef space, const CGFloat *components);
size_t           CGAdditionsColorGetNumberOfComponents(CGColorRef color);
const CGFloat   *CGAdditionsColorGetComponents(CGColorRef color);
CGColorSpaceRef  CGAdditionsColorGetColorSpace(CGColorRef color);
size_t           CGAdditionsColorSpaceGetNumberOfComponents(CGColorSpaceRef space);

CGContextRef     CGAdditionsBitmapContextCreate(size_t width, size_t height, CGColorSpaceRef space);
CGImageRef       CGAdditionsImageCreate(size_t width, size_t height, CGBitmapInfo bitmapInfo, CGColorSpaceRef space);
CGMutablePathRef CGAdditionsPathCreateMutable(void);
size_t           CGAdditionsPathGetElementCount(CGPathRef path);
CGFontRef        CGAdditionsFontCreate(const char *name);
CGFunctionRef    CGAdditionsFunctionCreateLinear(CGFloat scale, CGFloat bias, bool isIdentity);
CGDisplayModeRef CGAdditionsDisplayModeCreate(size_t width, size_t height, size_t pixelWidth, size_t pixelHeight, double refreshRate);
CGPDFContentStreamRef    CGAdditionsPDFContentStreamCreateWithCommands(const char *commands);
CGDisplayStreamUpdateRef CGAdditionsDisplayStreamUpdateCreate(CGRect dirtyRect, CGFloat moveDx, CGFloat moveDy, size_t dropCount);

/* ============================================================================
 * 3. Exported Global Constants (22 Xcode 27.2 Symbols)
 * ============================================================================ */

extern const CGFontQuantum CGFontQuantumZero;

extern CFStringRef kCGColorSpaceDisplayP3_HLG;
extern CFStringRef kCGColorSpaceDisplayP3_PQ;
extern CFStringRef kCGColorSpaceExtendedDisplayP3;
extern CFStringRef kCGColorSpaceExtendedITUR_2020;
extern CFStringRef kCGColorSpaceExtendedLinearDisplayP3;
extern CFStringRef kCGColorSpaceExtendedLinearITUR_2020;
extern CFStringRef kCGColorSpaceITUR_2020_sRGBGamma;
extern CFStringRef kCGColorSpaceITUR_2100_HLG;
extern CFStringRef kCGColorSpaceITUR_2100_PQ;
extern CFStringRef kCGColorSpaceITUR_709_HLG;
extern CFStringRef kCGColorSpaceITUR_709_PQ;
extern CFStringRef kCGColorSpaceLinearDisplayP3;
extern CFStringRef kCGColorSpaceLinearITUR_2020;

extern CFStringRef kCGGradientInterpolatesPremultiplied;
extern CFStringRef kCGImageBlockSingletonRequest;
extern CFStringRef kCGImageWillDeallocate;
extern CFStringRef kCGPDFContextCreator;
extern CFStringRef kCGSSessionOnConsoleKey;
extern CFStringRef kCGSUpdateIntervals;
extern CFStringRef kCGSUpdatePreparationInterval;
extern CFStringRef kCGSUpdateRenderInterval;

/* ============================================================================
 * 4. Geometry, Math & Bitmap Alignment (7 Xcode 27.2 Symbols)
 * ============================================================================ */

bool              CGFloatIsValid(CGFloat value);
bool              CGAffineTransformEqualToTransform(CGAffineTransform t1, CGAffineTransform t2);
CGPoint           CGPointApplyAffineTransform(CGPoint point, CGAffineTransform t);
CGSize            CGSizeApplyAffineTransform(CGSize size, CGAffineTransform t);
CGRect            CGRectStandardize(CGRect rect);
void              CGRectDivide(CGRect rect, CGRect *slice, CGRect *remainder, CGFloat amount, CGRectEdge edge);
size_t            CGBitmapGetAlignedBytesPerRow(size_t bytesPerRow);

/* ============================================================================
 * 5. ColorSpace, Color, ColorConversionInfo & ColorTransform (39 Symbols)
 * ============================================================================ */

CFTypeID                 CGColorGetTypeID(void);
CGColorRef               CGColorCreateSRGB(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha);
CGColorRef               CGColorCreateCopyByMatchingToColorSpace(CGColorSpaceRef space, CGColorRenderingIntent intent, CGColorRef color, CFDictionaryRef options);

CFDataRef                CGColorSpaceCopyICCData(CGColorSpaceRef space);
CFStringRef              CGColorSpaceCopyName(CGColorSpaceRef space);
CFStringRef              CGColorSpaceGetName(CGColorSpaceRef space);
CFPropertyListRef        CGColorSpaceCopyPropertyList(CGColorSpaceRef space);
CGColorCurveRef          CGColorSpaceCreateConversionCurve(CGColorSpaceRef space);
CGColorSpaceRef          CGColorSpaceCreateExtended(CGColorSpaceRef space);
CGColorSpaceRef          CGColorSpaceCreateIndexed(CGColorSpaceRef baseSpace, size_t lastIndex, const unsigned char *colorTable);
CGColorSpaceRef          CGColorSpaceCreateWithICCData(CFTypeRef data);
CGColorSpaceRef          CGColorSpaceCreateWithID(uint32_t spaceID);
CGColorSpaceRef          CGColorSpaceCreateWithPropertyList(CFPropertyListRef plist);
bool                     CGColorSpaceEqualToColorSpace(CGColorSpaceRef s1, CGColorSpaceRef s2);
bool                     CGColorSpaceEqualToColorSpaceIgnoringRange(CGColorSpaceRef s1, CGColorSpaceRef s2);
CGColorSpaceRef          CGColorSpaceGetAlternateColorSpace(CGColorSpaceRef space);
CGColorSpaceRef          CGColorSpaceGetBaseColorSpace(CGColorSpaceRef space);
void                     CGColorSpaceGetColorTable(CGColorSpaceRef space, uint8_t *table);
size_t                   CGColorSpaceGetColorTableCount(CGColorSpaceRef space);
CGColorSpaceModel        CGColorSpaceGetProcessColorModel(CGColorSpaceRef space);
bool                     CGColorSpaceIsHDR(CGColorSpaceRef space);
bool                     CGColorSpaceIsHLGBased(CGColorSpaceRef space);
bool                     CGColorSpaceIsPQBased(CGColorSpaceRef space);
bool                     CGColorSpaceIsWideGamutRGB(CGColorSpaceRef space);
bool                     CGColorSpaceUsesExtendedRange(CGColorSpaceRef space);

float                    CGColorCurveGetGamma(CGColorCurveRef curve);
void                     CGColorCurveRelease(CGColorCurveRef curve);
bool                     CGColorMatrixGetMatrix(CGColorMatrixRef matrixObj, float outMatrix[9]);
CGFunctionRef            CGColorTRCGetFunction(CGColorTRCRef trc);
uint32_t                 CGColorTRCGetGammaID(CGColorTRCRef trc);

CGColorConversionInfoRef CGColorConversionInfoCreate(CGColorSpaceRef src, CGColorSpaceRef dst);
CGColorConversionInfoRef CGColorConversionInfoCreateFromList(CFDictionaryRef options, ...);
bool                     CGColorConversionInfoIterateFunctionsWithCallbacks(CGColorConversionInfoRef info, void *callbacks, void *userInfo);

CGColorTransformRef      CGColorTransformCreate(CGColorSpaceRef space, CFDictionaryRef options);
void                     CGColorTransformRelease(CGColorTransformRef transform);
CGColorSpaceRef          CGColorTransformGetColorSpace(CGColorTransformRef transform);
CGColorRef               CGColorTransformConvertColor(CGColorTransformRef transform, CGColorRef color, CGColorRenderingIntent intent);
bool                     CGColorTransformConvertColorComponents(CGColorTransformRef transform, CGColorSpaceRef srcSpace, CGColorRenderingIntent intent, const CGFloat *srcComponents, CGFloat *dstComponents);
bool                     CGColorTransformConvertData(CGColorTransformRef transform, size_t width, size_t height, void *dstData, size_t dstBpc, size_t dstBpr, CGBitmapInfo dstInfo, const void *srcData, size_t srcBpc, size_t srcBpr, CGBitmapInfo srcInfo, CGColorSpaceRef srcSpace, CGColorRenderingIntent intent);

/* ============================================================================
 * 6. Context, GState, Clip, SoftMask, Style, Gradient, Pattern, PDF (104 Syms)
 * ============================================================================ */

void                  CGContextBeginTransparencyLayerWithRect(CGContextRef c, CGRect rect, CFDictionaryRef auxInfo);
void                  CGContextClear(CGContextRef c);
CGContextRef          CGContextCreateWithDelegate(CGContextDelegateRef del, uint32_t type, CGRenderingStateRef rstate, CGGStateRef gstate);
CGContextDelegateRef  CGContextDelegateCreate(void *info);
void                 *CGContextDelegateGetInfo(CGContextDelegateRef del);
void                  CGContextDelegateRelease(CGContextDelegateRef del);
void                  CGContextDelegateSetCallbacks(CGContextDelegateRef del, const void *callbacks, uint32_t count);
void                  CGContextDrawConicGradient(CGContextRef c, CGGradientRef gradient, CGPoint center, CGFloat angle);
void                  CGContextDrawPatternCell(CGContextRef c, CGPatternRef pattern, CGSize phase);
CGAffineTransform     CGContextGetBaseCTM(CGContextRef c);
CGContextDelegateRef  CGContextGetDelegate(CGContextRef c);
uint32_t              CGContextGetFontRenderingStyle(CGContextRef c);
CGColorRef            CGContextGetFontSmoothingBackgroundColor(CGContextRef c);
uint32_t              CGContextGetFontSmoothingStyle(CGContextRef c);
CGGStateRef           CGContextGetGState(CGContextRef c);
CGRenderingStateRef   CGContextGetRenderingState(CGContextRef c);
uint32_t              CGContextGetType(CGContextRef c);
void                  CGContextSetBaseCTM(CGContextRef c, CGAffineTransform m);
void                  CGContextSetCompositeOperation(CGContextRef c, int32_t op);
void                  CGContextSetFontRenderingStyle(CGContextRef c, uint32_t style);
void                  CGContextSetFontSmoothingBackgroundColor(CGContextRef c, CGColorRef color);
void                  CGContextSetFontSmoothingStyle(CGContextRef c, uint32_t style);
void                  CGContextSetLineWidthThreshold(CGContextRef c, CGFloat threshold);
void                  CGContextSetSoftMask(CGContextRef c, CGSoftMaskRef mask);
void                  CGContextSetStrokeAdjust(CGContextRef c, CGFloat adjust);
void                  CGContextSetStyle(CGContextRef c, CGStyleRef style);
CGContextRef          CGIOSurfaceContextCreate(void *ioSurface, size_t width, size_t height, size_t bpc, size_t bpp, CGColorSpaceRef space, CGBitmapInfo bitmapInfo);
CGContextRef          CGMetalContextCreate(void *metalDevice, size_t width, size_t height, CGColorSpaceRef space, CGBitmapInfo bitmapInfo);

CGFloat               CGGStateGetAlpha(CGGStateRef gstate);
CGAffineTransform     CGGStateGetCTM(CGGStateRef gstate);
CGClipStackRef        CGGStateGetClipStack(CGGStateRef gstate);
int32_t               CGGStateGetCompositeOperation(CGGStateRef gstate);
CGColorRef            CGGStateGetFillColor(CGGStateRef gstate);
CGFloat               CGGStateGetFlatness(CGGStateRef gstate);
CGFontRef             CGGStateGetFont(CGGStateRef gstate);
uint32_t              CGGStateGetFontRenderingStyle(CGGStateRef gstate);
CGFloat               CGGStateGetFontSize(CGGStateRef gstate);
uint32_t              CGGStateGetFontSubpixelQuantizationLevel(CGGStateRef gstate);
CGLineCap             CGGStateGetLineCap(CGGStateRef gstate);
CGDashRef             CGGStateGetLineDash(CGGStateRef gstate);
CGLineJoin            CGGStateGetLineJoin(CGGStateRef gstate);
CGFloat               CGGStateGetLineWidth(CGGStateRef gstate);
CGFloat               CGGStateGetLineWidthThreshold(CGGStateRef gstate);
CGFloat               CGGStateGetMiterLimit(CGGStateRef gstate);
CGSize                CGGStateGetPatternPhase(CGGStateRef gstate);
bool                  CGGStateGetShouldAntialias(CGGStateRef gstate);
bool                  CGGStateGetShouldDrawBitmapRuns(CGGStateRef gstate);
CGSoftMaskRef         CGGStateGetSoftMask(CGGStateRef gstate);
CGFloat               CGGStateGetStrokeAdjust(CGGStateRef gstate);
CGColorRef            CGGStateGetStrokeColor(CGGStateRef gstate);
CGStyleRef            CGGStateGetStyle(CGGStateRef gstate);
CGTextDrawingMode     CGGStateGetTextDrawingMode(CGGStateRef gstate);

uint32_t              CGRenderingStateGetAllowedFontRenderingStyle(CGRenderingStateRef rstate);
CGAffineTransform     CGRenderingStateGetBaseCTM(CGRenderingStateRef rstate);

CGClipMaskRef         CGClipGetMask(CGClipRef clip);
int32_t               CGClipGetMode(CGClipRef clip);
CGPathRef             CGClipGetPath(CGClipRef clip);
CGRect                CGClipGetRect(CGClipRef clip);
CGTextClippingRef     CGClipGetTextClipping(CGClipRef clip);
int32_t               CGClipGetType(CGClipRef clip);
CGRect                CGClipMaskGetBounds(CGClipMaskRef mask);
CGImageRef            CGClipMaskGetImage(CGClipMaskRef mask);
CGAffineTransform     CGClipMaskGetMatrix(CGClipMaskRef mask);
CGRect                CGClipMaskGetRect(CGClipMaskRef mask);
CGClipStackRef        CGClipStackCreateMutableCopy(CGClipStackRef stack);
CGClipRef             CGClipStackGetClipAtIndex(CGClipStackRef stack, size_t index);
size_t                CGClipStackGetCount(CGClipStackRef stack);
uint64_t              CGClipStackGetIdentifier(CGClipStackRef stack);
CGRect                CGClipStackGetRect(CGClipStackRef stack);
bool                  CGClipStackIsInfinite(CGClipStackRef stack);
void                  CGClipStackRelease(CGClipStackRef stack);

CGSoftMaskRef         CGSoftMaskCreate(CGRect bounds, CGAffineTransform matrix, const CGFloat *background, CGFunctionRef transfer, void *delegate);
void                  CGSoftMaskDelegateDrawSoftMask(CGSoftMaskRef mask, CGContextRef c);
const CGFloat        *CGSoftMaskGetBackground(CGSoftMaskRef mask);
CGRect                CGSoftMaskGetBounds(CGSoftMaskRef mask);
uint64_t              CGSoftMaskGetIdentifier(CGSoftMaskRef mask);
CGAffineTransform     CGSoftMaskGetMatrix(CGSoftMaskRef mask);
CGFunctionRef         CGSoftMaskGetTransfer(CGSoftMaskRef mask);
void                  CGSoftMaskRelease(CGSoftMaskRef mask);

CGStyleRef            CGStyleCreateFocusRing(uint32_t ringType, uint32_t tint, CGFloat radius, CGFloat inset);
CGStyleRef            CGStyleCreateFocusRingWithColor(uint32_t ringType, uint32_t tint, CGFloat radius, CGFloat inset, CGColorRef color);
CGStyleRef            CGStyleCreateShadow(CGSize offset, CGFloat blur);
CGStyleRef            CGStyleCreateShadowWithColor(CGSize offset, CGFloat blur, CGColorRef color);
CGColorRef            CGStyleGetColor(CGStyleRef style);
const void           *CGStyleGetData(CGStyleRef style);
int32_t               CGStyleGetType(CGStyleRef style);
void                  CGStyleRelease(CGStyleRef style);

const CGFloat        *CGDashGetPattern(CGDashRef dash, size_t *count, CGFloat *phase);
CGPathRef             CGTextClippingCreatePath(CGTextClippingRef textClip);

void                  CGFunctionEvaluate(CGFunctionRef fn, const CGFloat *inVals, CGFloat *outVals);
bool                  CGFunctionIsIdentity(CGFunctionRef fn);

void                  CGGradientApplyWithBlock(CGGradientRef gradient, void *block);
CGGradientRef         CGGradientCreateWithColorComponentsAndOptions(CGColorSpaceRef space, const CGFloat *components, const CGFloat *locations, size_t count, CFDictionaryRef options);
CGColorSpaceRef       CGGradientGetColorSpace(CGGradientRef gradient);
size_t                CGGradientGetLocationCount(CGGradientRef gradient);
bool                  CGGradientUsesPremultipliedInterpolation(CGGradientRef gradient);

CGPatternRef          CGPatternCreateWithImage2(CGImageRef image, CGAffineTransform matrix, uint32_t tiling);
CGShadingRef          CGPatternGetShading(CGPatternRef pattern);
CGSize                CGPatternGetStep(CGPatternRef pattern);
int32_t               CGPatternGetType(CGPatternRef pattern);

void                  CGPDFContextAddDestinationAtPoint(CGContextRef c, CFStringRef name, CGPoint point);
void                  CGPDFContextBeginPage(CGContextRef c, CFDictionaryRef pageInfo);
CGContextRef          CGPDFContextCreateWithURL(CFURLRef url, const CGRect *mediaBox, CFDictionaryRef auxiliaryInfo);
void                  CGPDFContextEndPage(CGContextRef c);
void                  CGPDFContextSetDestinationForRect(CGContextRef c, CFStringRef name, CGRect rect);
void                  CGPDFContextSetURLForRect(CGContextRef c, CFURLRef url, CGRect rect);
bool                  CGPDFPageContainsWideGamutContent(CGPDFPageRef page);
CGColorSpaceRef       CGPDFPageGetColorSpace(CGPDFPageRef page);

/* ============================================================================
 * 7. DataProvider, Image, Path, Font, Region & shape_* (69 Symbols)
 * ============================================================================ */

CGDataProviderRef     CGDataProviderCreateSequential(void *info, const CGDataProviderSequentialCallbacks *callbacks);
CGDataProviderRef     CGDataProviderCreateWithURL(CFURLRef url);

size_t                CGImageBlockGetBytesPerRow(CGImageBlockRef block);
const void           *CGImageBlockGetData(CGImageBlockRef block);
CGRect                CGImageBlockGetRect(CGImageBlockRef block);
CGColorSpaceRef       CGImageBlockSetGetColorSpace(CGImageBlockSetRef set);
uint32_t              CGImageBlockSetGetComponentType(CGImageBlockSetRef set);
size_t                CGImageBlockSetGetCount(CGImageBlockSetRef set);
CGImageBlockRef       CGImageBlockSetGetImageBlock(CGImageBlockSetRef set, size_t index);
size_t                CGImageBlockSetGetPixelSize(CGImageBlockSetRef set);
CGSize                CGImageBlockSetGetSize(CGImageBlockSetRef set);
void                  CGImageBlockSetRelease(CGImageBlockSetRef set);

uint32_t              CGImageGetByteOrderInfo(CGImageRef image);
const void           *CGImageGetData(CGImageRef image);
CGImageProviderRef    CGImageGetImageProvider(CGImageRef image);
CGImageRef            CGImageGetMask(CGImageRef image);
uint32_t              CGImageGetPixelFormatInfo(CGImageRef image);
CFTypeRef             CGImageGetProperty(CGImageRef image, CFStringRef key);
CFTypeID              CGImageGetTypeID(void);
CFStringRef           CGImageGetUTType(CGImageRef image);
bool                  CGImageIsSubimage(CGImageRef image, CGRect *outRect);
CGNotificationCenterRef CGImageNotificationCenter(void);
void                 *CGImageProviderCopyIOSurface(CGImageProviderRef provider);
CGImageBlockSetRef    CGImageProviderCopyImageBlockSetWithOptions(CGImageProviderRef provider, CFDictionaryRef options);
CGBitmapInfo          CGImageProviderGetBitmapInfo(CGImageProviderRef provider);
void                  CGImageSetProperty(CGImageRef image, CFStringRef key, CFTypeRef value);
bool                  CGImageWriteToFile(CGImageRef image, const char *path);

void                  CGNotificationCenterAddCallback(CGNotificationCenterRef center, CFStringRef name, CGNotificationCallback cb, void *context);
void                  CGNotificationCenterRemoveCallback(CGNotificationCenterRef center, CFStringRef name, CGNotificationCallback cb, void *context);

void                  CGPathAddRoundedRect(CGMutablePathRef path, const CGAffineTransform *transform, CGRect rect, CGFloat cornerWidth, CGFloat cornerHeight);
void                  CGPathApplyWithBlock(CGPathRef path, void *block);
CGPathRef             CGPathCreateCopyByDashingPath(CGPathRef path, const CGAffineTransform *transform, CGFloat phase, const CGFloat *lengths, size_t count);
CGPathRef             CGPathCreateCopyByIntersectingPath(CGPathRef path, CGPathRef maskPath, bool evenOdd);
CGPathRef             CGPathCreateCopyByStrokingPath(CGPathRef path, const CGAffineTransform *transform, CGFloat lineWidth, CGLineCap lineCap, CGLineJoin lineJoin, CGFloat miterLimit);
CFDataRef             CGPathCreateEncodedData(CGPathRef path);
CGMutablePathRef      CGPathCreateMutableCopyByTransformingPath(CGPathRef path, const CGAffineTransform *transform);
CGPathRef             CGPathCreateWithData(CFDataRef data);
CGPathRef             CGPathCreateWithRoundedRect(CGRect rect, CGFloat cornerWidth, CGFloat cornerHeight, const CGAffineTransform *transform);
CFTypeID              CGPathGetTypeID(void);

CGPathRef             CGFontCreateGlyphPath(CGFontRef font, const CGAffineTransform *textMatrix, CGGlyph glyph);
void                  CGFontGetGlyphIdentifiers(CGFontRef font, const CGGlyph *glyphs, size_t count, uint32_t *identifiers);
uint64_t              CGFontGetIdentifier(CGFontRef font);
uint32_t              CGFontGetQuantizationLevelWithStyle(CGFontRef font, uint32_t style);
uint32_t              CGFontRenderingGetCustomAntialiasingStyle(uint32_t style);

CGGlyphBuilderRef     CGGlyphBuilderCreate(CGFontRef font, const CGAffineTransform *matrix, uint32_t mode);
bool                  CGGlyphBuilderLockBitmaps(CGGlyphBuilderRef builder, const CGGlyph *glyphs, size_t count, const void **outBitmaps);
void                  CGGlyphBuilderRelease(CGGlyphBuilderRef builder);
void                  CGGlyphBuilderUnlockBitmaps(CGGlyphBuilderRef builder, const void **bitmaps, size_t count);

bool                  CGRegionContainsRect(CGRegionRef region, CGRect rect);
CGRegionRef           CGRegionCreateEmptyRegion(void);
CGRegionRef           CGRegionCreateIntersectionWithRect(CGRegionRef region, CGRect rect);
CGRegionRef           CGRegionCreateUnionWithRect(CGRegionRef region, CGRect rect);
CGRegionRef           CGRegionCreateUnionWithRegion(CGRegionRef r1, CGRegionRef r2);
CGRegionRef           CGRegionCreateWithRect(CGRect rect);
CGRegionEnumeratorRef CGRegionEnumeratorCreate(CGRegionRef region, int32_t direction);
const CGRect         *CGRegionEnumeratorGetNextRect(CGRegionEnumeratorRef enumerator);
void                  CGRegionEnumeratorRelease(CGRegionEnumeratorRef enumerator);
CGRect                CGRegionGetBoundingBox(CGRegionRef region);
bool                  CGRegionIsEmpty(CGRegionRef region);
bool                  CGRegionIsValid(CGRegionRef region);
void                  CGRegionRelease(CGRegionRef region);
CGRegionRef           CGRegionRetain(CGRegionRef region);

void                 *shape_alloc_bounds(CGRect bounds);
CGRect                shape_bounds(const void *shape);
void                 *shape_copy(const void *shape);
void                 *shape_empty(void);
void                  shape_free(void *shape);
bool                  shape_is_empty(const void *shape);
void                 *shape_union(const void *s1, const void *s2);

/* ============================================================================
 * 8. Display, Event, CGS WindowServer & Swift Overlay (99 Symbols)
 * ============================================================================ */

CGError               CGAssociateMouseAndMouseCursorPosition(int connected);
int                   CGCursorIsVisible(void);
void                 *CGDirectDisplayCopyCurrentMetalDevice(CGDirectDisplayID display);
CGImageRef            CGDisplayCreateImage(CGDirectDisplayID displayID);
CGImageRef            CGDisplayCreateImageForRect(CGDirectDisplayID display, CGRect rect);
void                 *CGEventCopyIOHIDEvent(CGEventRef event);
CGEventRef            CGEventCreateNextEvent(CGEventTapProxy proxy);
CGError               CGEventSourceSetLocalEventsFilterDuringSuppressionState(void *source, CGEventFilterMask filter, CGEventSuppressionState state);
bool                  CGEventTapIsEnabled(CFMachPortRef tap);

CGError               CGSAcceleratorForDisplayNumber(CGDirectDisplayID display, void **accelerator, uint32_t *index);
CGError               CGSAddWindowFilter(CGSConnectionID cid, CGWindowID wid, void *filter, uint32_t flags);
CGError               CGSAddWindowsToSpaces(CGSConnectionID cid, CFArrayRef windows, CFArrayRef spaces);
void                  CGSBoundingShapeAddRect(CGSBoundingShapeRef shape, CGRect rect);
CGSBoundingShapeRef   CGSBoundingShapeCreate(void);
void                  CGSBoundingShapeGetBounds(CGSBoundingShapeRef shape, CGRect *outBounds);
void                  CGSBoundingShapeRelease(CGSBoundingShapeRef shape);
CGError               CGSConnectionGetPID(CGSConnectionID cid, pid_t *outPid);
CGColorSpaceRef       CGSCopyDisplayColorSpace(CGDirectDisplayID display);
CFArrayRef            CGSCopyManagedDisplays(CGSConnectionID cid);
CGError               CGSCopyRegisteredCursorImages(CGSConnectionID cid, const char *name, CGSize *size, CGPoint *hotSpot, size_t *frameCount, CGFloat *frameDuration, CFArrayRef *images);
CFArrayRef            CGSCopySpaces(CGSConnectionID cid, uint32_t mask);
int32_t               CGSCurrentCursorSeed(void);
CGPoint               CGSCurrentInputPointerPosition(void);
CFStringRef           CGSCursorNameForSystemCursor(uint32_t cursorType);
bool                  CGSEventAppUnresponsiveStatus(CGSConnectionID cid, const void *psn);
CFMachPortRef         CGSEventTapCreate(CGSConnectionID cid, uint32_t place, uint32_t options, uint64_t eventsOfInterest, void *callback, void *userInfo);
CGError               CGSFindWindowAndOwner(CGSConnectionID cid, CGWindowID startWid, int32_t dir, int32_t options, const CGPoint *pt, CGPoint *outWindowPt, CGWindowID *outWid, CGSConnectionID *outOwnerCid);
CGError               CGSForceShowCursor(CGSConnectionID cid);
CGError               CGSGetCurrentCursorLocation(CGSConnectionID cid, CGPoint *outPt);
CGError               CGSGetCurrentDisplayMode(CGDirectDisplayID display, int32_t *modeNum);
CGError               CGSGetCursorScale(CGSConnectionID cid, CGFloat *outScale);
CGError               CGSGetDisplayBounds(CGDirectDisplayID display, CGRect *outRect);
CGError               CGSGetDisplayModeDescriptionOfLength(CGDirectDisplayID display, int32_t index, void *modeDesc, int32_t length);
CGError               CGSGetEventPort(CGSConnectionID cid, uint32_t *outPort);
CGError               CGSGetGlobalHotKeyOperatingMode(CGSConnectionID cid, uint32_t *outMode);
void                  CGSGetKeys(uint8_t keyMap[16]);
CGError               CGSGetMagicZoomWindowID(CGSConnectionID cid, CGWindowID *outWid);
uint64_t              CGSGetPerformanceTotalUpdateCount(CGSConnectionID cid);
CGError               CGSGetRegisteredCursorDataSize(CGSConnectionID cid, const char *name, size_t *outSize);
CGError               CGSGetScreenRectForWindow(CGSConnectionID cid, CGWindowID wid, CGRect *outRect);
CGError               CGSGetSymbolicHotKeyValue(int32_t hotKey, uint16_t *outKeyEquivalent, uint16_t *outVirtualKeyCode, uint32_t *outModifiers);
CGError               CGSGetWindowBounds(CGSConnectionID cid, CGWindowID wid, CGRect *outBounds);
CGError               CGSGetWindowOwner(CGSConnectionID cid, CGWindowID wid, CGSConnectionID *outOwner);
CGError               CGSGetWindowTransformAtPlacement(CGSConnectionID cid, CGWindowID wid, CGAffineTransform *outTransform);
CGError               CGSGetZoomParameters(CGSConnectionID cid, CGRect *outRect, CGFloat *outFactor, uint32_t *outSmooth);
CFArrayRef            CGSHWCaptureDesktop(CGSConnectionID cid, CGDirectDisplayID display, uint32_t options);
CGError               CGSHideCursor(CGSConnectionID cid);
CGError               CGSHideSpaces(CGSConnectionID cid, CFArrayRef spaces);
bool                  CGSInputButtonState(uint32_t button);
bool                  CGSIsHotKeyEnabled(CGSConnectionID cid, int32_t uid);
bool                  CGSIsScreenWatcherPresent(void);
bool                  CGSIsSymbolicHotKeyEnabled(int32_t hotKey);
CGSSpaceID            CGSManagedDisplayGetCurrentSpace(CGSConnectionID cid, CFStringRef displayUUID);
CGError               CGSNewCIFilterByName(CGSConnectionID cid, CFStringRef filterName, void **outFilter);
CGRect               *CGSNextRect(CGRegionEnumeratorRef enumerator);
CGRegionEnumeratorRef CGSRegionEnumerator(CGRegionRef region);
CGError               CGSRegisterCursorWithImages(CGSConnectionID cid, const char *name, bool setGlobally, bool instantly, CGSize size, CGPoint hotSpot, size_t frameCount, CGFloat frameDuration, CFArrayRef images, int32_t *outSeed);
CGError               CGSRegisterUpdateInformationHandler(CGSConnectionID cid, void *handler, void *userInfo);
CGError               CGSReleaseCIFilter(CGSConnectionID cid, void *filter);
void                  CGSReleaseRegion(CGRegionRef region);
CGError               CGSRemoveHotKey(CGSConnectionID cid, int32_t uid);
CGError               CGSRemoveRegisteredCursor(CGSConnectionID cid, const char *name);
CGError               CGSRemoveWindowFilter(CGSConnectionID cid, CGWindowID wid, void *filter);
CGError               CGSRemoveWindowsFromSpaces(CGSConnectionID cid, CFArrayRef windows, CFArrayRef spaces);
CGError               CGSRequestNotificationsForWindows(CGSConnectionID cid, const CGWindowID *windowList, int32_t count);
CFDictionaryRef       CGSSessionCopyCurrentSessionProperties(void);
CGError               CGSSetConnectionProperty(CGSConnectionID cid, CGSConnectionID targetCid, CFStringRef key, CFTypeRef value);
CGError               CGSSetCursorScale(CGSConnectionID cid, CGFloat scale);
CGError               CGSSetDockCursorOverride(CGSConnectionID cid, bool enabled);
void                  CGSSetEventTapTimeout(CFMachPortRef tap, double timeoutSeconds);
CGError               CGSSetGlobalHotKeyOperatingMode(CGSConnectionID cid, uint32_t mode);
CGError               CGSSetHotKeyEnabled(CGSConnectionID cid, int32_t uid, bool enabled);
CGError               CGSSetHotKeyWithExclusion(CGSConnectionID cid, int32_t uid, uint16_t options, uint16_t key, uint64_t modifierFlags, int32_t exclusion);
CGError               CGSSetMagicZoom(CGSConnectionID cid, CGWindowID wid, bool enabled, CGRect rect);
CGError               CGSSetRegisteredCursor(CGSConnectionID cid, const char *name, int32_t *outSeed);
CGError               CGSSetSystemDefinedCursorWithSeed(CGSConnectionID cid, uint32_t cursorType, int32_t *outSeed);
CGError               CGSSetWindowAlpha(CGSConnectionID cid, CGWindowID wid, float alpha);
CGError               CGSSetWindowTransformAtPlacement(CGSConnectionID cid, CGWindowID wid, CGAffineTransform transform);
CGError               CGSSetZoomParameters(CGSConnectionID cid, const CGRect *rect, CGFloat factor, uint32_t smooth);
CGError               CGSShowSpaces(CGSConnectionID cid, CFArrayRef spaces);
CFStringRef           CGSSpaceCopyName(CGSConnectionID cid, CGSSpaceID spaceId);
CGSSpaceID            CGSSpaceCreate(CGSConnectionID cid, int32_t options, CFDictionaryRef props);
void                  CGSSpaceDestroy(CGSConnectionID cid, CGSSpaceID spaceId);
int32_t               CGSSpaceGetAbsoluteLevel(CGSConnectionID cid, CGSSpaceID spaceId);
void                  CGSSpaceSetAbsoluteLevel(CGSConnectionID cid, CGSSpaceID spaceId, int32_t level);
CGError               CGSUnregisterUpdateInformationHandler(CGSConnectionID cid, void *handler, void *userInfo);
CGError               CGSXorRegion(CGRegionRef r1, CGRegionRef r2, CGRegionRef *outRegion);
CGError               CPSGetKeyFocusProcess(void *outPsn);

/* ============================================================================
 * 9. Phase 5 Extended Scope: TCC Access, WindowList, Display, Tagged PDF (24 Syms)
 * ============================================================================ */

bool                     CGPreflightScreenCaptureAccess(void);
bool                     CGRequestScreenCaptureAccess(void);
bool                     CGPreflightListenEventAccess(void);
bool                     CGRequestListenEventAccess(void);
bool                     CGPreflightPostEventAccess(void);
bool                     CGRequestPostEventAccess(void);

CFArrayRef               CGWindowListCopyWindowInfo(uint32_t option, CGWindowID relativeToWindow);
CFArrayRef               CGWindowListCreateDescriptionFromArray(CFArrayRef windowArray);
CGImageRef               CGWindowListCreateImageFromArray(CGRect screenBounds, CFArrayRef windowArray, uint32_t imageOption);
CGWindowID               CGShieldingWindowID(CGDirectDisplayID display);

double                   CGDisplayRotation(CGDirectDisplayID display);
uint32_t                 CGDisplayUnitNumber(CGDirectDisplayID display);
int                      CGDisplayIsActive(CGDirectDisplayID display);
int                      CGDisplayIsOnline(CGDirectDisplayID display);
int                      CGDisplayIsBuiltin(CGDirectDisplayID display);
int                      CGDisplayUsesOpenGLAcceleration(CGDirectDisplayID display);

bool                     CGColorSpaceSupportsOutput(CGColorSpaceRef space);
bool                     CGColorSpaceIsICCCompatible(CGColorSpaceRef space);
CGColorConversionInfoRef CGColorConversionInfoCreateWithOptions(CGColorSpaceRef src, CGColorSpaceRef dst, CFDictionaryRef options);

void                     CGPDFContextAddDocumentMetadata(CGContextRef c, CFDataRef metadata);
const char              *CGPDFTagTypeGetName(int32_t tagType);
void                     CGPDFContextBeginTag(CGContextRef c, int32_t tagType, CFDictionaryRef tagProperties);
void                     CGPDFContextEndTag(CGContextRef c);
void                     CGContextResetState(CGContextRef c);

/* ============================================================================
 * 10. Phase 6 & 7 Deep Extensions: HDR/EDR, Path Boolean/DeCasteljau,
 *     CoreDeviceUtilities DisplayMode/UUID & Extended CGS Window APIs (55 Syms)
 * ============================================================================ */

extern CFStringRef kCGDisplayShowDuplicateLowResolutionModes;

/* ColorSpace & Color HDR / Linear / Headroom Extensions */
CGColorRef        CGColorSpaceCopyDefaultColor(CGColorSpaceRef space);
bool              CGColorSpaceIsLabBased(CGColorSpaceRef space);
bool              CGColorSpaceUsesITUR_2100TF(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceCreateLinearized(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceCreateExtendedLinearized(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceCreateHLGBased(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceCreatePQBased(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceClone(CGColorSpaceRef space);
CFDictionaryRef   CGColorSpaceCopyFlexGTCInfo(CGColorSpaceRef space);
CGColorRef        CGColorCreateWithContentHeadroom(float headroom, CGColorSpaceRef space, CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha);
float             CGColorGetContentHeadroom(CGColorRef color);

/* Context EDR, Tone Mapping & PDFDocument Queries */
void              CGContextSetEDRTargetHeadroom(CGContextRef c, float headroom);
float             CGContextGetEDRTargetHeadroom(CGContextRef c);
bool              CGContextDrawImageApplyingToneMapping(CGContextRef c, CGRect r, CGImageRef image, uint32_t mode, CFDictionaryRef options);
CFDictionaryRef   CGPDFDocumentGetOutline(CGPDFDocumentRef doc);
uint32_t          CGPDFDocumentGetAccessPermissions(CGPDFDocumentRef doc);
bool              CGPDFDocumentIsLinearized(CGPDFDocumentRef doc);

/* Image HDR / Alpha / IOSurface & Path Boolean / De Casteljau Extensions */
CFStringRef       CGImageGetUtType(CGImageRef image);
bool              CGImageHasAlpha(CGImageRef image);
bool              CGImageBackedByIOSurface(CGImageRef image);
CGImageRef        CGImageCreateWithContentHeadroom(float headroom, CGImageRef image);
float             CGImageGetContentHeadroom(CGImageRef image);
float             CGImageGetContentAverageLightLevel(CGImageRef image);
bool              CGImageShouldToneMap(CGImageRef image);
bool              CGImageContainsImageSpecificToneMappingMetadata(CGImageRef image);

void              CGPathAddRelativeArc(CGMutablePathRef path, const CGAffineTransform *matrix, CGFloat x, CGFloat y, CGFloat radius, CGFloat startAngle, CGFloat delta);
CGPathRef         CGPathCreateCopyByNormalizing(CGPathRef path, bool evenOdd);
CGPathRef         CGPathCreateCopyByUnioningPath(CGPathRef p1, CGPathRef p2, bool evenOdd);
CGPathRef         CGPathCreateCopyBySubtractingPath(CGPathRef p1, CGPathRef p2, bool evenOdd);
CGPathRef         CGPathCreateCopyBySymmetricDifferenceOfPath(CGPathRef p1, CGPathRef p2, bool evenOdd);
CFArrayRef        CGPathCreateSeparateComponents(CGPathRef path, bool evenOdd);
CGPathRef         CGPathCreateCopyByFlattening(CGPathRef path, CGFloat flatteningThreshold);

/* CoreDeviceUtilities DisplayMode, UUID, ScrollWheel2 & Extended CGS Window APIs */
int               CGDisplayIsAsleep(CGDirectDisplayID display);
size_t            CGDisplayModeGetPixelHeight(CGDisplayModeRef mode);
uint32_t          CGDisplayModeGetIOFlags(CGDisplayModeRef mode);
int32_t           CGDisplayModeGetIODisplayModeID(CGDisplayModeRef mode);
bool              CGDisplayModeIsUsableForDesktopGUI(CGDisplayModeRef mode);
CFTypeID          CGDisplayModeGetTypeID(void);
CFUUIDRef         CGDisplayCreateUUIDFromDisplayID(CGDirectDisplayID display);
CGDirectDisplayID CGDisplayGetDisplayIDFromUUID(CFUUIDRef uuid);
CFDictionaryRef   CGSCopyDisplayInfoDictionary(CGDirectDisplayID display);
CFUUIDRef         CGSCopyDisplayUUID(CGDirectDisplayID display);

CGEventRef        CGEventCreateScrollWheelEvent2(void *source, uint32_t units, uint32_t wheelCount, int32_t wheel1, int32_t wheel2, int32_t wheel3);

CGError           CGSGetNumberOfDisplays(uint32_t *outCount);
CGError           CGSGetActiveDisplayList(uint32_t maxDisplays, CGDirectDisplayID *outDisplays, uint32_t *outCount);
CGError           CGSGetWindowLevel(CGSConnectionID cid, CGWindowID wid, int32_t *outLevel);
CGError           CGSSetWindowLevel(CGSConnectionID cid, CGWindowID wid, int32_t level);
CGError           CGSGetWindowAlpha(CGSConnectionID cid, CGWindowID wid, float *outAlpha);
CGError           CGSSetWindowOpacity(CGSConnectionID cid, CGWindowID wid, bool isOpaque);
CGError           CGSFlushWindowContentRegion(CGSConnectionID cid, CGWindowID wid, CGRegionRef region);
CGError           CGSGetOnScreenWindowCount(CGSConnectionID cid, CGSConnectionID targetCid, int32_t *outCount);
CGError           CGSGetOnScreenWindowList(CGSConnectionID cid, CGSConnectionID targetCid, int32_t maxCount, CGWindowID *outList, int32_t *outCount);
CGError           CGSGetWorkspaceWindowCount(CGSConnectionID cid, int32_t workspace, int32_t *outCount);
CGError           CGSGetWorkspaceWindowList(CGSConnectionID cid, int32_t workspace, int32_t maxCount, CGWindowID *outList, int32_t *outCount);

/* ============================================================================
 * 11. Phase 8 & 9 Extensions: PDF Content-Stream RPN Scanner, Calibrated/Lab/
 *     DeviceN ColorSpaces, CGDisplayStream & CGS Window Properties (56 Syms)
 * ============================================================================ */

/* TypeIDs & Calibrated / Lab / DeviceN ColorSpaces */
CFTypeID          CGColorSpaceGetTypeID(void);
CFTypeID          CGContextGetTypeID(void);
CFTypeID          CGDataConsumerGetTypeID(void);
bool              CGColorSpaceSupportsHighDynamicRange(CGColorSpaceRef space);
CGColorSpaceRef   CGColorSpaceCreateLab(const CGFloat whitePoint[3], const CGFloat blackPoint[3], const CGFloat range[4]);
CGColorSpaceRef   CGColorSpaceCreateCalibratedGray(const CGFloat whitePoint[3], const CGFloat blackPoint[3], CGFloat gamma);
CGColorSpaceRef   CGColorSpaceCreateCalibratedRGB(const CGFloat whitePoint[3], const CGFloat blackPoint[3], const CGFloat gamma[3], const CGFloat matrix[9]);
CGColorSpaceRef   CGColorSpaceCreateDeviceN(size_t numComponents, CGColorSpaceRef alternate, void *tintTransform);

/* CGPDFOperatorTable, CGPDFContentStream & Stack-Based RPN CGPDFScanner */
CGPDFOperatorTableRef CGPDFOperatorTableCreate(void);
CGPDFOperatorTableRef CGPDFOperatorTableRetain(CGPDFOperatorTableRef table);
void                  CGPDFOperatorTableRelease(CGPDFOperatorTableRef table);
void                  CGPDFOperatorTableSetCallback(CGPDFOperatorTableRef table, const char *name, CGPDFOperatorCallback callback);

CGPDFContentStreamRef CGPDFContentStreamCreateWithPage(CGPDFPageRef page);
CGPDFContentStreamRef CGPDFContentStreamCreateWithStream(CGPDFStreamRef stream, CGPDFDictionaryRef streamResources, CGPDFContentStreamRef parent);
CGPDFContentStreamRef CGPDFContentStreamRetain(CGPDFContentStreamRef cs);
void                  CGPDFContentStreamRelease(CGPDFContentStreamRef cs);
CFArrayRef            CGPDFContentStreamGetStreams(CGPDFContentStreamRef cs);
CGPDFObjectRef        CGPDFContentStreamGetResource(CGPDFContentStreamRef cs, const char *category, const char *name);

CGPDFScannerRef       CGPDFScannerCreate(CGPDFContentStreamRef cs, CGPDFOperatorTableRef table, void *info);
CGPDFScannerRef       CGPDFScannerRetain(CGPDFScannerRef scanner);
void                  CGPDFScannerRelease(CGPDFScannerRef scanner);
bool                  CGPDFScannerScan(CGPDFScannerRef scanner);
CGPDFContentStreamRef CGPDFScannerGetContentStream(CGPDFScannerRef scanner);
bool                  CGPDFScannerPopObject(CGPDFScannerRef scanner, CGPDFObjectRef *value);
bool                  CGPDFScannerPopBoolean(CGPDFScannerRef scanner, CGPDFBoolean *value);
bool                  CGPDFScannerPopInteger(CGPDFScannerRef scanner, CGPDFInteger *value);
bool                  CGPDFScannerPopNumber(CGPDFScannerRef scanner, CGPDFReal *value);
bool                  CGPDFScannerPopName(CGPDFScannerRef scanner, const char **value);
bool                  CGPDFScannerPopString(CGPDFScannerRef scanner, CGPDFStringRef *value);
bool                  CGPDFScannerPopArray(CGPDFScannerRef scanner, CGPDFArrayRef *value);
bool                  CGPDFScannerPopDictionary(CGPDFScannerRef scanner, CGPDFDictionaryRef *value);
bool                  CGPDFScannerPopStream(CGPDFScannerRef scanner, CGPDFStreamRef *value);

/* CGDisplayStream & CGDisplayStreamUpdate */
extern CFStringRef kCGDisplayStreamSourceRect;
extern CFStringRef kCGDisplayStreamDestinationRect;
extern CFStringRef kCGDisplayStreamPreserveAspectRatio;
extern CFStringRef kCGDisplayStreamColorSpace;
extern CFStringRef kCGDisplayStreamMinimumFrameTime;
extern CFStringRef kCGDisplayStreamQueueDepth;
extern CFStringRef kCGDisplayStreamYCbCrMatrix;

CFTypeID                 CGDisplayStreamGetTypeID(void);
CFTypeID                 CGDisplayStreamUpdateGetTypeID(void);
CGDisplayStreamRef       CGDisplayStreamCreate(CGDirectDisplayID display, size_t outputWidth, size_t outputHeight, int32_t pixelFormat, CFDictionaryRef properties, void *handler);
CGDisplayStreamRef       CGDisplayStreamCreateWithDispatchQueue(CGDirectDisplayID display, size_t outputWidth, size_t outputHeight, int32_t pixelFormat, CFDictionaryRef properties, void *queue, void *handler);
CGError                  CGDisplayStreamStart(CGDisplayStreamRef displayStream);
CGError                  CGDisplayStreamStop(CGDisplayStreamRef displayStream);
CFRunLoopSourceRef       CGDisplayStreamGetRunLoopSource(CGDisplayStreamRef displayStream);
const CGRect            *CGDisplayStreamUpdateGetRects(CGDisplayStreamUpdateRef updateRef, CGDisplayStreamUpdateRectType rectType, size_t *rectCount);
CGDisplayStreamUpdateRef CGDisplayStreamUpdateCreateMergedUpdate(CGDisplayStreamUpdateRef firstUpdate, CGDisplayStreamUpdateRef secondUpdate);
void                     CGDisplayStreamUpdateGetMovedRectsDelta(CGDisplayStreamUpdateRef updateRef, CGFloat *dx, CGFloat *dy);
size_t                   CGDisplayStreamUpdateGetDropCount(CGDisplayStreamUpdateRef updateRef);

/* Extended EventTap & CGS Window/PSN Properties */
CFMachPortRef            CGEventTapCreateForPSN(void *processSerialNumber, uint32_t place, uint32_t options, uint64_t eventsOfInterest, void *callback, void *userInfo);
CGError                  CGSGetConnectionIDForPSN(CGSConnectionID cid, const void *psn, CGSConnectionID *outTargetCid);
CGError                  CGSGetWindowCount(CGSConnectionID cid, CGSConnectionID targetCid, int32_t *outCount);
CGError                  CGSGetWindowList(CGSConnectionID cid, CGSConnectionID targetCid, int32_t maxCount, CGWindowID *outList, int32_t *outCount);
CGError                  CGSCopyWindowProperty(CGSConnectionID cid, CGWindowID wid, CFStringRef key, CFTypeRef *outValue);
CGError                  CGSSetWindowShadowAndRimParameters(CGSConnectionID cid, CGWindowID wid, float stdDev, float density, int32_t offsetX, int32_t offsetY, uint32_t flags);

#ifdef __cplusplus
}
#endif

#endif /* COREGRAPHICS_ADDITIONS_H */
