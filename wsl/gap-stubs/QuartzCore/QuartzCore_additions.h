#ifndef QUARTZCORE_ADDITIONS_H
#define QUARTZCORE_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * Core Geometry, Color Matrix, Transform3D & Frame Rate Types
 * ============================================================================ */

typedef struct QCPoint {
    double x;
    double y;
} QCPoint;

typedef struct QCSize {
    double width;
    double height;
} QCSize;

typedef struct QCRect {
    QCPoint origin;
    QCSize size;
} QCRect;

typedef struct CAColorMatrix {
    float m11, m12, m13, m14, m15;
    float m21, m22, m23, m24, m25;
    float m31, m32, m33, m34, m35;
    float m41, m42, m43, m44, m45;
} CAColorMatrix;

typedef struct CATransform3D {
    double m11, m12, m13, m14;
    double m21, m22, m23, m24;
    double m31, m32, m33, m34;
    double m41, m42, m43, m44;
} CATransform3D;

typedef struct CAFrameRateRange {
    float minimum;
    float maximum;
    float preferred;
} CAFrameRateRange;

typedef struct CAMeshVertex {
    QCPoint from;
    double toX, toY, toZ;
} CAMeshVertex;

typedef struct CAMeshFace {
    uint32_t indices[4];
    float w[4];
} CAMeshFace;

extern const CAColorMatrix CAColorMatrixIdentity;
extern const CAFrameRateRange CAFrameRateRangeDefault;
extern const uint64_t CAInvalidRenderId;

/* ============================================================================
 * Exported QuartzCore String Constants Required by Xcode 27.2
 * ============================================================================ */

extern const char * const CADynamicRangeStandard;
extern const char * const CADynamicRangeConstrainedHigh;
extern const char * const CADynamicRangeHigh;

extern const char * const kCACornerCurveCircular;
extern const char * const kCACornerCurveContinuous;
extern const char * const kCADepthNormalizationNone;
extern const char * const kCAContextPortName;
extern const char * const kCAContextPortNumber;
extern const char * const kCALayerContentsSwizzleAAAA;
extern const char * const kCALayerSeparatedOptionMarkerId;

extern const char * const kCALayerRegisterSeparatedCallbacksKeyAddedToNewSuperlayer;
extern const char * const kCALayerRegisterSeparatedCallbacksKeyRemoveFromSuperlayer;
extern const char * const kCALayerRegisterSeparatedCallbacksKeyReplaceSublayerWith;
extern const char * const kCALayerRegisterSeparatedCallbacksKeySetHidden;
extern const char * const kCALayerRegisterSeparatedCallbacksKeySetSeparatedState;
extern const char * const kCALayerRegisterSeparatedCallbacksKeySetSublayers;
extern const char * const kCALayerRegisterSeparatedCallbacksKeyTransformRelatedPropertyModified;

extern const char * const kCAFilterAlphaThreshold;
extern const char * const kCAFilterColorAdd;
extern const char * const kCAFilterColorContrast;
extern const char * const kCAFilterColorInvert;
extern const char * const kCAFilterColorMonochrome;
extern const char * const kCAFilterColorSaturate;
extern const char * const kCAFilterColorSubtract;
extern const char * const kCAFilterCurves;
extern const char * const kCAFilterGaussianBlur;
extern const char * const kCAFilterInputAlphaValues;
extern const char * const kCAFilterInputAmount;
extern const char * const kCAFilterInputAngle;
extern const char * const kCAFilterInputBias;
extern const char * const kCAFilterInputBlueValues;
extern const char * const kCAFilterInputBounds;
extern const char * const kCAFilterInputColor;
extern const char * const kCAFilterInputColorMap;
extern const char * const kCAFilterInputColorMatrix;
extern const char * const kCAFilterInputDither;
extern const char * const kCAFilterInputGreenValues;
extern const char * const kCAFilterInputHardEdges;
extern const char * const kCAFilterInputLinear;
extern const char * const kCAFilterInputNormalizeEdges;
extern const char * const kCAFilterInputPremultipliedValues;
extern const char * const kCAFilterInputRadius;
extern const char * const kCAFilterInputRedValues;
extern const char * const kCAFilterInputValues;
extern const char * const kCAFilterLuminanceCurveMap;
extern const char * const kCAFilterLuminanceMap;
extern const char * const kCAFilterLuminanceToAlpha;
extern const char * const kCAFilterMultiplyColor;
extern const char * const kCAFilterPlusD;
extern const char * const kCAFilterPlusL;
extern const char * const kCAFilterScreenBlendMode;
extern const char * const kCAFilterVariableBlur;
extern const char * const kCAFilterVibrantColorMatrix;

extern const char * const kCAPackageTypeArchive;
extern const char * const kCAPackageTypeCAMLBundle;
extern const char * const kCAPackageTypeCAMLFile;

extern const char * const kCARenderMetalCallbacksRef;
extern const char * const kCARendererClearsDestination;
extern const char * const kCARendererMetalCommandQueue;
extern const char * const kCAWindowServerDisableUpdatesOnMainDisplay;
extern const char * const kCAWindowServerLocal;

/* ============================================================================
 * C Functions: Atoms, ColorMatrix, FrameRate, Transform3D, BackingStore,
 *              ImageQueue, MachPort, RenderServer, RenderContext, RenderUpdate
 * ============================================================================ */

uint32_t CAInternAtom(const char *name);
const char *CAAtomGetString(uint32_t atom);

CAColorMatrix CAColorMatrixMakeColorSourceOver(float r, float g, float b, float a);
CAColorMatrix CAColorMatrixConcat(CAColorMatrix a, CAColorMatrix b);

CAFrameRateRange CAFrameRateRangeMake(float minimum, float maximum, float preferred);
bool CAFrameRateRangeIsEqualToRange(CAFrameRateRange a, CAFrameRateRange b);

void CATransform3DMakeTranslation_(CATransform3D *out, double tx, double ty, double tz);
void CATransform3DTranslate_(CATransform3D *out, const CATransform3D *t, double tx, double ty, double tz);
void CATransform3DTranslateRight_(CATransform3D *out, const CATransform3D *t, double tx, double ty, double tz);
void CATransform3DScale_(CATransform3D *out, const CATransform3D *t, double sx, double sy, double sz);
void CATransform3DRotate_(CATransform3D *out, const CATransform3D *t, double angle_rad, double x, double y, double z);
void CATransform3DConcat_(CATransform3D *out, const CATransform3D *a, const CATransform3D *b);

/* CABackingStore */
typedef struct CABackingStore CABackingStore;
CABackingStore *CABackingStoreCreate(void);
void CABackingStoreDestroy(CABackingStore *store);
bool CABackingStoreBeginUpdate(CABackingStore *store, uint32_t width, uint32_t height, uint32_t flags);
bool CABackingStoreBeginUpdateWithFormat(CABackingStore *store, uint32_t width, uint32_t height, uint32_t pixel_format, uint32_t flags);
void CABackingStoreEndUpdate(CABackingStore *store);
void CABackingStoreCollect(double timestamp);
void CABackingStoreCollectBlocking(void);
void *CABackingStoreCopyCGImage(CABackingStore *store);
void *CABackingStoreCopyColorSpace(CABackingStore *store);
void CABackingStoreSetColorSpace(CABackingStore *store, void *colorspace);
void *CABackingStoreCopyTintColor(CABackingStore *store);
uint32_t CABackingStoreGetUpdateCount(const CABackingStore *store);

/* CAImageQueue */
typedef struct CAImageQueue CAImageQueue;
CAImageQueue *CAImageQueueCreate(uint32_t width, uint32_t height, uint32_t capacity);
void CAImageQueueInvalidate(CAImageQueue *iq);
void CAImageQueueDestroy(CAImageQueue *iq);
void CAImageQueueSetSize(CAImageQueue *iq, uint32_t width, uint32_t height);
void CAImageQueueGetSize(const CAImageQueue *iq, uint32_t *out_w, uint32_t *out_h);
void CAImageQueueSetFlags(CAImageQueue *iq, uint32_t mask, uint32_t flags);
uint32_t CAImageQueueGetFlags(const CAImageQueue *iq);
uint32_t CAImageQueueGetRotationFlags(const CAImageQueue *iq);
uint64_t CAImageQueueGetLastUpdateHostTime(const CAImageQueue *iq);
uint64_t CAImageQueueRegisterIOSurfaceBuffer(CAImageQueue *iq, void *iosurface);
uint64_t CAImageQueueRegisterCVImageBuffer(CAImageQueue *iq, void *pixel_buffer);
void CAImageQueueUnregisterBuffer(CAImageQueue *iq, uint64_t buffer_id);
void CAImageQueueDeleteBuffer(CAImageQueue *iq, uint64_t buffer_id);
bool CAImageQueueInsertImage(CAImageQueue *iq, int type, uint64_t buffer_id, uint32_t flags, void (*release_cb)(void *), void *info, double timestamp);
bool CAImageQueueInsertImageWithRotation(CAImageQueue *iq, int type, uint64_t buffer_id, uint32_t flags, uint32_t rotation_flags, void (*release_cb)(void *), void *info, double timestamp);
size_t CAImageQueueCollect(CAImageQueue *iq);
size_t CAImageQueueConsumeUnconsumedInRange(CAImageQueue *iq, double min_time, double max_time);
bool CAImageQueueGetReleasedImageInfo(CAImageQueue *iq, uint64_t *out_buffer_id, double *out_timestamp);

/* CAMachPort */
typedef struct CAMachPort CAMachPort;
CAMachPort *CAMachPortCreate(uint32_t mach_port);
uint32_t CAMachPortGetPort(const CAMachPort *mp);
unsigned long CAMachPortGetTypeID(void);
void CAMachPortDestroy(CAMachPort *mp);

/* CARenderServer & CARenderContext */
typedef struct CARenderContext CARenderContext;
bool CARenderServerStart(const char *name);
void CARenderServerShutdown(void);
bool CARenderServerIsRunning(void);
uint32_t CARenderServerGetServerPort(const char *name);
bool CARenderServerRegister(const char *name, uint32_t port);
uint64_t CARenderServerGetFrameCounter(uint32_t display_id);
uint64_t CARenderServerAdvanceFrameCounter(uint32_t display_id);
bool CARenderServerGetDebugOption(uint32_t option_index);
void CARenderServerSetDebugOption(uint32_t option_index, bool enabled);

void *CARenderRetain(void *obj);
void CARenderRelease(void *obj);
void *CARenderCopyStatistics(void);

CARenderContext *CARenderContextNew(uint32_t context_id, uint32_t options);
CARenderContext *CARenderContextById(uint32_t context_id);
void CARenderContextDestroy(CARenderContext *ctx);
uint32_t CARenderContextGetId(const CARenderContext *ctx);
uint32_t CARenderContextGetOptions(const CARenderContext *ctx);
int32_t CARenderContextGetProcessId(const CARenderContext *ctx);
float CARenderContextGetLevel(const CARenderContext *ctx);
void CARenderContextSetLevel(CARenderContext *ctx, float level);
uint32_t CARenderContextGetRootContextId(const CARenderContext *ctx);
uint32_t CARenderContextGetChangedSeed(const CARenderContext *ctx);
double CARenderContextGetBeginTime(const CARenderContext *ctx);
bool CARenderContextIsHosted(const CARenderContext *ctx);
void CARenderContextLock(CARenderContext *ctx);
void CARenderContextUnlock(CARenderContext *ctx);
void *CARenderContextCopyPayload(const CARenderContext *ctx);
bool CARenderContextGetAuditToken(const CARenderContext *ctx, uint32_t out_token[8]);
uint32_t CARenderContextGetTaskIdToken(const CARenderContext *ctx);
void CARenderContextSetBeginTimeThreshold(CARenderContext *ctx, double threshold);
void CARenderContextSetSWSActive(CARenderContext *ctx, bool active);
void CARenderContextSetSeparationEnabled(CARenderContext *ctx, bool enabled);
void CARenderContextSetSeparatedShadowDirection(CARenderContext *ctx, float dx, float dy, float dz);
void CARenderContextSetEscapedLayerBlock(CARenderContext *ctx, void *block);
void CARenderContextSetReportFramingLayerBlock(CARenderContext *ctx, void *block);
void CARenderContextSetReportFramingPortsBlock(CARenderContext *ctx, void *block);

/* CARenderUpdate, CARenderOGL, HitTestTree & Notifications */
typedef struct CARenderUpdate CARenderUpdate;
typedef struct CARenderOGLContext CARenderOGLContext;
typedef struct CARenderHitTestTree CARenderHitTestTree;

CARenderUpdate *CARenderUpdateBegin2(void *buffer, size_t buffer_size, double timestamp, uint64_t host_time, uint32_t flags, const QCRect *bounds);
void CARenderUpdateAddContext3(CARenderUpdate *upd, CARenderContext *ctx, uint32_t flags);
void CARenderUpdateAddedAllContexts2(CARenderUpdate *upd);
void CARenderUpdateAddedAllContextsWithOptions(CARenderUpdate *upd, uint32_t options);
void CARenderUpdateRemoveContextNode(CARenderUpdate *upd, CARenderContext *ctx);
uint32_t CARenderUpdateGetSeed(const CARenderUpdate *upd);
double CARenderUpdateGetNextTime(const CARenderUpdate *upd);
void CARenderUpdateResetNextTime(CARenderUpdate *upd);
void CARenderUpdateSetAllowsHostedContexts(CARenderUpdate *upd, bool allows);
void CARenderUpdateSetDisplayAttributes(CARenderUpdate *upd, uint32_t display_id, float scale);
void CARenderUpdateSetCurrentRenderSeparatedId(CARenderUpdate *upd, uint64_t sep_id);
void CARenderUpdateSetActiveRemoteEffectLayersForContext(CARenderUpdate *upd, CARenderContext *ctx, void *layers);
void CARenderUpdateSetRegionAndInvalidateBackdrops(CARenderUpdate *upd, void *region);
void CARenderUpdateSetRegionAndInvalidateBackdropsWithForceOption(CARenderUpdate *upd, void *region, bool force);
CARenderHitTestTree *CARenderUpdateBuildHitTestTree(CARenderUpdate *upd);
void *CARenderUpdateCopyRegionForLayer(CARenderUpdate *upd, uint64_t layer_id);
void CARenderUpdateFetchRemoteEffectsInHierarchy(CARenderUpdate *upd, void *out_effects);
size_t CARenderUpdateGetPortalLayerCount(const CARenderUpdate *upd);
uint64_t CARenderUpdateGetPortalLayerAtIndex(const CARenderUpdate *upd, size_t index);
void CARenderUpdateFinish(CARenderUpdate *upd);

CARenderOGLContext *CARenderOGLNew_(uint32_t feature_flags);
void CARenderOGLDestroy(CARenderOGLContext *ogl);
bool CARenderOGLBeginRendering(CARenderOGLContext *ogl, CARenderUpdate *upd);
void CARenderOGLEndRendering(CARenderOGLContext *ogl);
void CARenderOGLFlush(CARenderOGLContext *ogl);
void CARenderOGLWarmup(CARenderOGLContext *ogl);
uint64_t CARenderOGLGetFeatureFlags(const CARenderOGLContext *ogl);
void CARenderOGLSetFeatureFlags(CARenderOGLContext *ogl, uint64_t flags);
void CARenderOGLSetColorSpace(CARenderOGLContext *ogl, void *colorspace);
void CARenderOGLSetDestinationOffset(CARenderOGLContext *ogl, int32_t x, int32_t y);
void CARenderOGLSetDestinationTexture(CARenderOGLContext *ogl, uint32_t tex_id);
void CARenderOGLSetEDRScalingFactor(CARenderOGLContext *ogl, float scale);
void CARenderOGLSetSlice(CARenderOGLContext *ogl, uint32_t slice);
void CARenderOGLRenderSeparatedWithOptions(CARenderOGLContext *ogl, CARenderUpdate *upd, uint32_t opts);
void CARenderMTLSetDestinationTextures(void *mtl_ctx, void *color_tex, void *depth_tex);

void CARenderHitTestTreeDestroy(CARenderHitTestTree *tree);
void CARenderHitTestTreeFetchRemoteEffectsInHierarchy(CARenderHitTestTree *tree, void *out_effects);
bool CARenderHitTestTreeGetLayerGeometryParams(const CARenderHitTestTree *tree, uint64_t layer_id, QCRect *out_bounds);
bool CARenderHitTestTreeGetLayerGeometryProperties(const CARenderHitTestTree *tree, uint64_t layer_id, uint32_t *out_props);
uint64_t CARenderHitTestTreeGetLayerSeparatedAncestorId(const CARenderHitTestTree *tree, uint64_t layer_id);
uint64_t CARenderHitTestTreeSeparatedHitTest(const CARenderHitTestTree *tree, double x, double y);
size_t CARenderHitTestTreeSeparatedBatchHitTest(const CARenderHitTestTree *tree, const QCPoint *pts, uint64_t *out_ids, size_t count);

typedef void (*CARenderNotificationCallback)(const char *name, void *object, void *user_info);
void CARenderNotificationAddObserver(const char *name, void *object, CARenderNotificationCallback cb, void *user_info);
void CARenderNotificationRemoveObserver(const char *name, void *object, CARenderNotificationCallback cb, void *user_info);
void CARenderNotificationRemoveEveryObserver(void *user_info);
void CARenderNotificationPost(const char *name, void *object);

/* Misc CoreAnimation Runtime C Helpers */
void CAFenceBatchWaitLockAcquire(void);
void CAFenceBatchWaitLockRelease(void);
void *CAIOSurfaceCreate(uint32_t width, uint32_t height, uint32_t pixel_format);
void *CAIOSurfaceCreateDefault(uint32_t width, uint32_t height);
uint32_t CAGetRuntimeSeparatedVersion(void);
void *CALayerGetDelegate(void *layer);
uint64_t CALayerGetRenderId(void *layer);
void *CALayerGetSuperlayer(void *layer);
void CALayerRegisterSeparatedCallbacks(void *callbacks_dict);
void CAPrepareTrace(void);
uint64_t CATraceAddTrace(const char *name);
void CATraceRemoveTrace(uint64_t trace_id);
void CATraceDiscoverLateLayer(void *layer);
const char *CASeparatedOptionMetadataGetName(uint32_t option_id);
double CASeparatedOptionMetadataGetDefaultValue(uint32_t option_id);
void CASeparatedProxySetValidID(void *proxy, uint64_t valid_id);
bool CASupportsFeature(uint32_t feature_id);
bool CASupportsFullyOpaqueIgnoringEscapement(void);
void CARenderSetRemoteEffectChangedBlock(void *block);
void CARenderSetRemoteEffectTickedBlock(void *block);
void CARenderSetSeparatedLayerBlock(void *block);
void CARenderSetSeparatedLayerCulledBlock(void *block);
void CARenderSetSeparatedLayerUnchangedBlock(void *block);
void CARenderSetSeparatedOptionsDefaults(void *defaults);

/* ============================================================================
 * Phase 2 Extension: Public CoreAnimation Media Clock, CATransform3D Value API,
 * Affine Transform Bridge, and Standard CoreAnimation Constants
 * ============================================================================ */

typedef struct QCAffineTransform {
    double a, b, c, d;
    double tx, ty;
} QCAffineTransform;

extern const CATransform3D CATransform3DIdentity;

double CACurrentMediaTime(void);

bool CATransform3DIsIdentity(CATransform3D t);
bool CATransform3DEqualToTransform(CATransform3D a, CATransform3D b);
CATransform3D CATransform3DMakeTranslation(double tx, double ty, double tz);
CATransform3D CATransform3DMakeScale(double sx, double sy, double sz);
CATransform3D CATransform3DMakeRotation(double angle, double x, double y, double z);
CATransform3D CATransform3DTranslate(CATransform3D t, double tx, double ty, double tz);
CATransform3D CATransform3DScale(CATransform3D t, double sx, double sy, double sz);
CATransform3D CATransform3DRotate(CATransform3D t, double angle, double x, double y, double z);
CATransform3D CATransform3DConcat(CATransform3D a, CATransform3D b);
CATransform3D CATransform3DInvert(CATransform3D t);
CATransform3D CATransform3DMakeAffineTransform(QCAffineTransform m);
bool CATransform3DIsAffine(CATransform3D t);
QCAffineTransform CATransform3DGetAffineTransform(CATransform3D t);

/* Text Alignment & Truncation */
extern const char * const kCAAlignmentNatural;
extern const char * const kCAAlignmentLeft;
extern const char * const kCAAlignmentRight;
extern const char * const kCAAlignmentCenter;
extern const char * const kCAAlignmentJustified;
extern const char * const kCATruncationNone;
extern const char * const kCATruncationStart;
extern const char * const kCATruncationEnd;
extern const char * const kCATruncationMiddle;

/* Keyframe Calculation & Rotation Modes */
extern const char * const kCAAnimationLinear;
extern const char * const kCAAnimationDiscrete;
extern const char * const kCAAnimationPaced;
extern const char * const kCAAnimationCubic;
extern const char * const kCAAnimationCubicPaced;
extern const char * const kCAAnimationRotateAuto;
extern const char * const kCAAnimationRotateAutoReverse;

/* Fill Modes */
extern const char * const kCAFillModeForwards;
extern const char * const kCAFillModeBackwards;
extern const char * const kCAFillModeBoth;
extern const char * const kCAFillModeRemoved;

/* Shape Layer Rules, Line Caps & Joins */
extern const char * const kCAFillRuleNonZero;
extern const char * const kCAFillRuleEvenOdd;
extern const char * const kCALineCapButt;
extern const char * const kCALineCapRound;
extern const char * const kCALineCapSquare;
extern const char * const kCALineJoinMiter;
extern const char * const kCALineJoinRound;
extern const char * const kCALineJoinBevel;

/* Layer Magnification/Minification & Additional Color Filters */
extern const char * const kCAFilterNearest;
extern const char * const kCAFilterLinear;
extern const char * const kCAFilterTrilinear;
extern const char * const kCAFilterColorBrightness;
extern const char * const kCAFilterColorHueRotate;
extern const char * const kCAFilterColorMatrix;
extern const char * const kCAFilterMultiplyBlendMode;

/* Gradient Layer Types */
extern const char * const kCAGradientLayerAxial;
extern const char * const kCAGradientLayerRadial;
extern const char * const kCAGradientLayerConic;

/* Layer Contents Gravity */
extern const char * const kCAGravityCenter;
extern const char * const kCAGravityTop;
extern const char * const kCAGravityBottom;
extern const char * const kCAGravityLeft;
extern const char * const kCAGravityRight;
extern const char * const kCAGravityTopLeft;
extern const char * const kCAGravityTopRight;
extern const char * const kCAGravityBottomLeft;
extern const char * const kCAGravityBottomRight;
extern const char * const kCAGravityResize;
extern const char * const kCAGravityResizeAspect;
extern const char * const kCAGravityResizeAspectFill;

/* Media Timing Function Names */
extern const char * const kCAMediaTimingFunctionLinear;
extern const char * const kCAMediaTimingFunctionEaseIn;
extern const char * const kCAMediaTimingFunctionEaseOut;
extern const char * const kCAMediaTimingFunctionEaseInEaseOut;
extern const char * const kCAMediaTimingFunctionDefault;

/* Renderer & Transaction Keys */
extern const char * const kCARendererColorSpace;
extern const char * const kCATransactionAnimationDuration;
extern const char * const kCATransactionDisableActions;
extern const char * const kCATransactionAnimationTimingFunction;
extern const char * const kCATransactionCompletionBlock;

/* Transition Types & Subtypes */
extern const char * const kCATransitionFade;
extern const char * const kCATransitionMoveIn;
extern const char * const kCATransitionPush;
extern const char * const kCATransitionReveal;
extern const char * const kCATransitionFromRight;
extern const char * const kCATransitionFromLeft;
extern const char * const kCATransitionFromTop;
extern const char * const kCATransitionFromBottom;

/* Scroll Modes */
extern const char * const kCAScrollNone;
extern const char * const kCAScrollVertically;
extern const char * const kCAScrollHorizontally;
extern const char * const kCAScrollBoth;

/* Value Function Names */
extern const char * const kCAValueFunctionTranslate;
extern const char * const kCAValueFunctionTranslateX;
extern const char * const kCAValueFunctionTranslateY;
extern const char * const kCAValueFunctionTranslateZ;
extern const char * const kCAValueFunctionScale;
extern const char * const kCAValueFunctionScaleX;
extern const char * const kCAValueFunctionScaleY;
extern const char * const kCAValueFunctionScaleZ;
extern const char * const kCAValueFunctionRotateX;
extern const char * const kCAValueFunctionRotateY;
extern const char * const kCAValueFunctionRotateZ;

/* Emitter Layer Shapes & Modes */
extern const char * const kCAEmitterLayerPoint;
extern const char * const kCAEmitterLayerLine;
extern const char * const kCAEmitterLayerRectangle;
extern const char * const kCAEmitterLayerAdditive;
extern const char * const kCAEmitterLayerUnordered;

#ifdef __cplusplus
}
#endif

#endif /* QUARTZCORE_ADDITIONS_H */
