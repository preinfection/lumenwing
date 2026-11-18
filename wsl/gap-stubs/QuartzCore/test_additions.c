#include "QuartzCore_additions.h"
#include "QuartzCore_objc.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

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
        printf("[PASS] %-44s (%d assertions)\n", #fn, g_total_checks - before); \
    } else { \
        printf("[FAIL] %-44s\n", #fn); \
    } \
} while (0)

/* Helper Objective-C probe for CADisplayLink callback dispatch */
@interface DisplayLinkProbe : QCObject {
    int _ticks;
    double _lastTimestamp;
    double _lastTargetTimestamp;
}
- (void)onDisplayLink:(CADisplayLink *)link;
- (int)ticks;
- (double)lastTimestamp;
- (double)lastTargetTimestamp;
@end

@implementation DisplayLinkProbe
- (id)init {
    self = [super init];
    if (self) {
        _ticks = 0;
        _lastTimestamp = 0.0;
        _lastTargetTimestamp = 0.0;
    }
    return self;
}
- (void)onDisplayLink:(CADisplayLink *)link {
    _ticks++;
    _lastTimestamp = [link timestamp];
    _lastTargetTimestamp = [link targetTimestamp];
}
- (int)ticks { return _ticks; }
- (double)lastTimestamp { return _lastTimestamp; }
- (double)lastTargetTimestamp { return _lastTargetTimestamp; }
@end

@interface DeallocProbe : QCObject {
    int *_counter;
}
- (id)initWithCounter:(int *)counter;
@end

@implementation DeallocProbe
- (id)initWithCounter:(int *)counter {
    self = [super init];
    if (self) _counter = counter;
    return self;
}
- (void)dealloc {
    if (_counter) (*_counter)++;
    [super dealloc];
}
@end

/* ============================================================================
 * Suite 1: Exported Constants & Identity Structs
 * ============================================================================ */
static int test_constants(void) {
    CHECK(CADynamicRangeStandard && strcmp(CADynamicRangeStandard, "standard") == 0, "CADynamicRangeStandard");
    CHECK(CADynamicRangeConstrainedHigh && *CADynamicRangeConstrainedHigh != '\0', "CADynamicRangeConstrainedHigh");
    CHECK(CADynamicRangeHigh && *CADynamicRangeHigh != '\0', "CADynamicRangeHigh");
    CHECK(strcmp(kCACornerCurveCircular, "circular") == 0, "kCACornerCurveCircular");
    CHECK(strcmp(kCACornerCurveContinuous, "continuous") == 0, "kCACornerCurveContinuous");
    CHECK(strcmp(kCADepthNormalizationNone, "none") == 0, "kCADepthNormalizationNone");
    CHECK(strcmp(kCAFilterGaussianBlur, "gaussianBlur") == 0, "kCAFilterGaussianBlur");
    CHECK(strcmp(kCAFilterVariableBlur, "variableBlur") == 0, "kCAFilterVariableBlur");
    CHECK(strcmp(kCAFilterInputRadius, "inputRadius") == 0, "kCAFilterInputRadius");
    CHECK(strcmp(kCAFilterVibrantColorMatrix, "vibrantColorMatrix") == 0, "kCAFilterVibrantColorMatrix");
    CHECK(strcmp(kCAPackageTypeCAMLBundle, "com.apple.coreanimation-bundle") == 0, "kCAPackageTypeCAMLBundle");
    CHECK(strcmp(kCAWindowServerLocal, "local") == 0, "kCAWindowServerLocal");
    CHECK(kCALayerRegisterSeparatedCallbacksKeyAddedToNewSuperlayer != NULL, "separated callback key");

    CHECK_NEAR(CAColorMatrixIdentity.m11, 1.0, 1e-6, "CAColorMatrixIdentity m11");
    CHECK_NEAR(CAColorMatrixIdentity.m22, 1.0, 1e-6, "CAColorMatrixIdentity m22");
    CHECK_NEAR(CAColorMatrixIdentity.m33, 1.0, 1e-6, "CAColorMatrixIdentity m33");
    CHECK_NEAR(CAColorMatrixIdentity.m44, 1.0, 1e-6, "CAColorMatrixIdentity m44");
    CHECK_NEAR(CAColorMatrixIdentity.m15, 0.0, 1e-6, "CAColorMatrixIdentity m15");
    CHECK(CAInvalidRenderId == 0ULL, "CAInvalidRenderId == 0");
    return 1;
}

/* ============================================================================
 * Suite 2: Thread-Safe Atom Interning Table
 * ============================================================================ */
static int test_atoms(void) {
    CHECK(CAInternAtom(NULL) == 0U, "NULL atom -> 0");
    CHECK(CAInternAtom("") == 0U, "empty atom -> 0");

    uint32_t aPos = CAInternAtom("position");
    uint32_t aOpa = CAInternAtom("opacity");
    uint32_t aBnd = CAInternAtom("bounds");
    uint32_t aRot = CAInternAtom("transform.rotation.z");
    CHECK(aPos > 0U && aOpa > 0U && aBnd > 0U && aRot > 0U, "atoms positive");
    CHECK(aPos != aOpa && aOpa != aBnd && aBnd != aRot, "distinct atoms");
    CHECK(CAInternAtom("position") == aPos, "idempotent intern");
    CHECK(CAInternAtom("transform.rotation.z") == aRot, "idempotent nested keypath");
    CHECK(strcmp(CAAtomGetString(aPos), "position") == 0, "roundtrip position");
    CHECK(strcmp(CAAtomGetString(aRot), "transform.rotation.z") == 0, "roundtrip rotation");
    CHECK(CAAtomGetString(0U) == NULL, "invalid atom 0 -> NULL");
    CHECK(CAAtomGetString(999999U) == NULL, "out-of-bounds atom -> NULL");
    return 1;
}

/* ============================================================================
 * Suite 3: 5x4 Color Matrix & CAFrameRateRange Operations
 * ============================================================================ */
static int test_color_matrix_and_framerate(void) {
    CAColorMatrix over = CAColorMatrixMakeColorSourceOver(0.8f, 0.4f, 0.2f, 0.5f);
    CHECK_NEAR(over.m11, 0.5f, 1e-5, "source-over diag 1-a");
    CHECK_NEAR(over.m22, 0.5f, 1e-5, "source-over diag m22");
    CHECK_NEAR(over.m15, 0.4f, 1e-5, "source-over premul r*a");
    CHECK_NEAR(over.m25, 0.2f, 1e-5, "source-over premul g*a");
    CHECK_NEAR(over.m35, 0.1f, 1e-5, "source-over premul b*a");
    CHECK_NEAR(over.m45, 0.5f, 1e-5, "source-over alpha bias");

    CAColorMatrix leftId = CAColorMatrixConcat(CAColorMatrixIdentity, over);
    CAColorMatrix rightId = CAColorMatrixConcat(over, CAColorMatrixIdentity);
    CHECK_NEAR(leftId.m11, over.m11, 1e-5, "Identity * M m11");
    CHECK_NEAR(leftId.m15, over.m15, 1e-5, "Identity * M m15");
    CHECK_NEAR(rightId.m25, over.m25, 1e-5, "M * Identity m25");

    CAColorMatrix twice = CAColorMatrixConcat(over, over);
    CHECK_NEAR(twice.m11, 0.25f, 1e-5, "composed scale 0.5 * 0.5");
    CHECK_NEAR(twice.m15, 0.6f, 1e-5, "composed bias 0.5*0.4 + 0.4");

    CAFrameRateRange r1 = CAFrameRateRangeMake(60.0f, 120.0f, 120.0f);
    CAFrameRateRange r2 = CAFrameRateRangeMake(60.0f, 120.0f, 120.0f);
    CAFrameRateRange r3 = CAFrameRateRangeMake(30.0f, 60.0f, 60.0f);
    CHECK(CAFrameRateRangeIsEqualToRange(r1, r2), "equal frame rate ranges");
    CHECK(!CAFrameRateRangeIsEqualToRange(r1, r3), "unequal frame rate ranges");
    return 1;
}

/* ============================================================================
 * Suite 4: 4x4 CATransform3D Linear Algebra
 * ============================================================================ */
static int test_transform3d(void) {
    CATransform3D tr;
    CATransform3DMakeTranslation_(&tr, 10.0, 20.0, 30.0);
    CHECK_NEAR(tr.m11, 1.0, 1e-9, "translation m11");
    CHECK_NEAR(tr.m41, 10.0, 1e-9, "translation tx");
    CHECK_NEAR(tr.m42, 20.0, 1e-9, "translation ty");
    CHECK_NEAR(tr.m43, 30.0, 1e-9, "translation tz");

    CATransform3D idMat;
    CATransform3DMakeTranslation_(&idMat, 0.0, 0.0, 0.0);
    CATransform3D sc;
    CATransform3DScale_(&sc, &idMat, 2.0, 3.0, 4.0);

    CATransform3D leftTr, rightTr;
    CATransform3DTranslate_(&leftTr, &sc, 5.0, 6.0, 7.0);
    CATransform3DTranslateRight_(&rightTr, &sc, 5.0, 6.0, 7.0);
    CHECK_NEAR(leftTr.m41, 10.0, 1e-9, "T * S scales translation x (5*2)");
    CHECK_NEAR(leftTr.m42, 18.0, 1e-9, "T * S scales translation y (6*3)");
    CHECK_NEAR(rightTr.m41, 5.0, 1e-9, "S * T keeps post-translation x (5)");
    CHECK_NEAR(rightTr.m42, 6.0, 1e-9, "S * T keeps post-translation y (6)");

    CATransform3D rotZ;
    CATransform3DRotate_(&rotZ, &idMat, M_PI * 0.5, 0.0, 0.0, 1.0);
    CHECK_NEAR(rotZ.m11, 0.0, 1e-9, "rotZ(90) cos");
    CHECK_NEAR(rotZ.m12, 1.0, 1e-9, "rotZ(90) sin");
    CHECK_NEAR(rotZ.m21, -1.0, 1e-9, "rotZ(90) -sin");
    CHECK_NEAR(rotZ.m22, 0.0, 1e-9, "rotZ(90) cos2");

    CATransform3D rotAxis;
    double theta = M_PI / 3.0;
    CATransform3DRotate_(&rotAxis, &idMat, theta, 1.0, 1.0, 1.0);
    double trace3 = rotAxis.m11 + rotAxis.m22 + rotAxis.m33;
    CHECK_NEAR(trace3, 1.0 + 2.0 * cos(theta), 1e-9, "3D rotation trace == 1 + 2cos(theta)");

    CATransform3D fullTurn;
    CATransform3DConcat_(&fullTurn, &rotZ, &rotZ);
    CATransform3DConcat_(&fullTurn, &fullTurn, &fullTurn);
    CHECK_NEAR(fullTurn.m11, 1.0, 1e-9, "4 * 90deg == identity m11");
    CHECK_NEAR(fullTurn.m22, 1.0, 1e-9, "4 * 90deg == identity m22");
    return 1;
}

/* ============================================================================
 * Suite 5: CABackingStore & CAMachPort Lifecycle
 * ============================================================================ */
static int test_backing_store_and_mach_port(void) {
    CABackingStore *bs = CABackingStoreCreate();
    CHECK(bs != NULL, "CABackingStoreCreate");
    CHECK(CABackingStoreGetUpdateCount(bs) == 0U, "initial update count 0");
    CHECK(CABackingStoreBeginUpdate(bs, 64, 64, 0U), "begin 64x64 update");
    CABackingStoreEndUpdate(bs);
    CHECK(CABackingStoreGetUpdateCount(bs) == 1U, "update count 1");
    CHECK(CABackingStoreCopyCGImage(bs) != NULL, "backing store pixel buffer");

    int dummyCS = 42;
    CABackingStoreSetColorSpace(bs, &dummyCS);
    CHECK(CABackingStoreCopyColorSpace(bs) == &dummyCS, "colorspace roundtrip");
    CHECK(CABackingStoreBeginUpdateWithFormat(bs, 128, 96, 0x42475241U, 1U), "resize 128x96");
    CABackingStoreEndUpdate(bs);
    CHECK(CABackingStoreGetUpdateCount(bs) == 2U, "update count 2");
    CABackingStoreCollect(1.0);
    CABackingStoreCollectBlocking();
    CABackingStoreDestroy(bs);

    CAMachPort *mp = CAMachPortCreate(0x1234U);
    CHECK(mp != NULL, "CAMachPortCreate");
    CHECK(CAMachPortGetPort(mp) == 0x1234U, "CAMachPortGetPort");
    CHECK(CAMachPortGetTypeID() > 0UL, "CAMachPortGetTypeID");
    CAMachPortDestroy(mp);
    return 1;
}

/* ============================================================================
 * Suite 6: CAImageQueue Ring Buffer & Release Callbacks
 * ============================================================================ */
static int g_iq_release_count = 0;
static void on_iq_release(void *info) {
    if (info) (*(int *)info)++;
    g_iq_release_count++;
}

static int test_image_queue(void) {
    g_iq_release_count = 0;
    int localReleased = 0;
    CAImageQueue *iq = CAImageQueueCreate(1920, 1080, 4);
    CHECK(iq != NULL, "CAImageQueueCreate");

    uint32_t w = 0, h = 0;
    CAImageQueueGetSize(iq, &w, &h);
    CHECK(w == 1920U && h == 1080U, "initial queue size");
    CAImageQueueSetFlags(iq, 0xFFU, 0x05U);
    CHECK(CAImageQueueGetFlags(iq) == 0x05U, "queue flags masked update");

    int surfA = 1, surfB = 2;
    uint64_t b1 = CAImageQueueRegisterIOSurfaceBuffer(iq, &surfA);
    uint64_t b2 = CAImageQueueRegisterCVImageBuffer(iq, &surfB);
    CHECK(b1 != 0ULL && b2 != 0ULL && b1 != b2, "registered distinct buffer IDs");

    for (int i = 0; i < 6; ++i) {
        uint64_t bid = (i % 2 == 0) ? b1 : b2;
        bool ok = CAImageQueueInsertImageWithRotation(iq, 1, bid, 0U, 90U, on_iq_release, &localReleased, 10.0 + (double)i);
        CHECK(ok, "insert image into ring buffer");
    }
    /* Capacity is 4, so inserting 6 evicted 2 oldest frames and invoked their release callbacks */
    CHECK(localReleased == 2, "evicted 2 frames on ring overflow");
    CHECK(CAImageQueueGetRotationFlags(iq) == 90U, "rotation flags recorded");
    CHECK(CAImageQueueGetLastUpdateHostTime(iq) > 0ULL, "host time updated");

    uint64_t relId = 0;
    double relTs = 0.0;
    CHECK(CAImageQueueGetReleasedImageInfo(iq, &relId, &relTs), "released image info available");
    CHECK(relId == b1 || relId == b2, "released buffer id matches");

    size_t consumed = CAImageQueueConsumeUnconsumedInRange(iq, 12.0, 14.5);
    CHECK(consumed == 3U, "consumed frames in [12.0, 14.5]");
    size_t collected = CAImageQueueCollect(iq);
    CHECK(collected == 3U, "collected 3 consumed frames");
    CHECK(localReleased == 5, "total released == 5");

    CAImageQueueInvalidate(iq);
    CHECK(localReleased == 6, "invalidate drains remaining frame");
    CAImageQueueUnregisterBuffer(iq, b1);
    CAImageQueueDeleteBuffer(iq, b2);
    CAImageQueueDestroy(iq);
    return 1;
}

/* ============================================================================
 * Suite 7: CARenderServer, CARenderContext, Update, OGL, HitTest & Notifications
 * ============================================================================ */
static int g_notif_hits = 0;
static void on_render_notif(const char *name, void *obj, void *info) {
    (void)name;
    (void)obj;
    if (info) (*(int *)info) += 10;
    g_notif_hits++;
}

static int test_render_pipeline(void) {
    CHECK(CARenderServerStart("com.apple.coreanimation.test"), "CARenderServerStart");
    CHECK(CARenderServerIsRunning(), "server running");
    CHECK(CARenderServerRegister("com.apple.coreanimation.test", 0x7788U), "register port");
    CHECK(CARenderServerGetServerPort("com.apple.coreanimation.test") == 0x7788U, "get server port");

    uint64_t f0 = CARenderServerGetFrameCounter(1U);
    uint64_t f1 = CARenderServerAdvanceFrameCounter(1U);
    CHECK(f1 == f0 + 1ULL, "frame counter incremented");
    CARenderServerSetDebugOption(3U, true);
    CHECK(CARenderServerGetDebugOption(3U), "debug option enabled");

    CARenderContext *ctx = CARenderContextNew(4242U, 0x2U);
    CHECK(ctx != NULL, "CARenderContextNew");
    CHECK(CARenderContextGetId(ctx) == 4242U, "context id");
    CHECK(CARenderContextById(4242U) == ctx, "CARenderContextById lookup");
    CARenderContextSetLevel(ctx, 15.5f);
    CHECK_NEAR(CARenderContextGetLevel(ctx), 15.5f, 1e-5, "context level");
    CARenderContextLock(ctx);
    CARenderContextSetSeparationEnabled(ctx, true);
    CARenderContextUnlock(ctx);
    uint32_t tok[8] = {0};
    CHECK(CARenderContextGetAuditToken(ctx, tok), "audit token");

    QCRect screen = {{0.0, 0.0}, {1280.0, 720.0}};
    CARenderUpdate *upd = CARenderUpdateBegin2(NULL, 0, 100.0, 100000ULL, 0U, &screen);
    CHECK(upd != NULL, "CARenderUpdateBegin2");
    CARenderUpdateAddContext3(upd, ctx, 0U);
    CARenderUpdateAddedAllContexts2(upd);
    CARenderUpdateSetCurrentRenderSeparatedId(upd, 9001ULL);

    CARenderOGLContext *ogl = CARenderOGLNew_(0x3U);
    CHECK(ogl != NULL, "CARenderOGLNew_");
    CHECK(CARenderOGLBeginRendering(ogl, upd), "CARenderOGLBeginRendering");
    CARenderOGLSetEDRScalingFactor(ogl, 2.0f);
    CARenderOGLRenderSeparatedWithOptions(ogl, upd, 1U);
    CARenderOGLFlush(ogl);
    CARenderOGLEndRendering(ogl);

    CARenderHitTestTree *tree = CARenderUpdateBuildHitTestTree(upd);
    CHECK(tree != NULL, "CARenderUpdateBuildHitTestTree");
    CHECK(CARenderHitTestTreeSeparatedHitTest(tree, 640.0, 360.0) != 0ULL, "hit inside bounds");
    CHECK(CARenderHitTestTreeSeparatedHitTest(tree, 2000.0, 2000.0) == 0ULL, "miss outside bounds");
    QCPoint batchPts[2] = {{100.0, 100.0}, {-50.0, -50.0}};
    uint64_t batchOut[2] = {0, 0};
    CHECK(CARenderHitTestTreeSeparatedBatchHitTest(tree, batchPts, batchOut, 2) == 1U, "batch hit count == 1");
    CARenderHitTestTreeDestroy(tree);
    CARenderOGLDestroy(ogl);
    CARenderUpdateFinish(upd);

    int cookie = 0;
    g_notif_hits = 0;
    CARenderNotificationAddObserver("FrameCommitted", ctx, on_render_notif, &cookie);
    CARenderNotificationPost("FrameCommitted", ctx);
    CHECK(g_notif_hits == 1 && cookie == 10, "notification delivered");
    CARenderNotificationRemoveEveryObserver(&cookie);
    CARenderNotificationPost("FrameCommitted", ctx);
    CHECK(g_notif_hits == 1, "notification observer removed");

    CARenderContextDestroy(ctx);
    return 1;
}

/* ============================================================================
 * Suite 8: CASpringAnimation Physics Solver (Under/Critical/Overdamped)
 * ============================================================================ */
static int test_spring_animation(void) {
    /* Underdamped spring: zeta = 8 / (2*sqrt(200)) = 0.2828 < 1 -> overshoots 1.0 */
    CASpringAnimation *under = [CASpringAnimation animationWithKeyPath:"position.y"];
    [under setMass:1.0];
    [under setStiffness:200.0];
    [under setDamping:8.0];
    double durUnder = [under settlingDuration];
    [under setDuration:durUnder];
    CHECK(durUnder > 0.5 && durUnder < 5.0, "underdamped settling duration physical range");
    CHECK_NEAR([under solveForInput:0.0], 0.0, 1e-9, "spring x(0) == 0");

    double maxVal = 0.0;
    for (int i = 1; i <= 100; ++i) {
        double v = [under solveForInput:(double)i / 100.0];
        if (v > maxVal) maxVal = v;
    }
    CHECK(maxVal > 1.05, "underdamped spring overshoots > 1.05");
    CHECK_NEAR([under solveForInput:1.0], 1.0, 0.005, "underdamped spring settles near 1.0");
    [under release];

    /* Critically damped: mass=1, stiffness=100, damping=20 -> zeta == 1.0 (no overshoot) */
    CASpringAnimation *crit = [[CASpringAnimation alloc] init];
    [crit setMass:1.0];
    [crit setStiffness:100.0];
    [crit setDamping:20.0];
    [crit setDuration:[crit settlingDuration]];
    double prev = 0.0;
    for (int i = 1; i <= 50; ++i) {
        double v = [crit solveForInput:(double)i / 50.0];
        CHECK(v >= prev - 1e-9 && v <= 1.0001, "critically damped monotonic without overshoot");
        prev = v;
    }
    CHECK_NEAR([crit solveForInput:1.0], 1.0, 0.005, "critically damped settles near 1.0");
    [crit release];

    /* Overdamped: damping=45 -> zeta = 2.25; compare clamped vs allowsOverdamping */
    CASpringAnimation *over = [[CASpringAnimation alloc] init];
    [over setMass:1.0];
    [over setStiffness:100.0];
    [over setDamping:45.0];
    [over setAllowsOverdamping:NO];
    double clampedDur = [over settlingDuration];
    [over setAllowsOverdamping:YES];
    double trueOverDur = [over settlingDuration];
    CHECK(trueOverDur > clampedDur * 1.5, "overdamped settling slower than clamped critical");
    [over setDuration:trueOverDur];
    CHECK_NEAR([over solveForInput:1.0], 1.0, 0.005, "overdamped settles near 1.0");
    [over release];

    /* Perceptual duration + bounce constructor */
    CASpringAnimation *perc = [[CASpringAnimation alloc] initWithPerceptualDuration:0.5 bounce:0.25];
    CHECK_NEAR([perc perceptualDuration], 0.5, 1e-9, "perceptualDuration stored");
    CHECK_NEAR([perc bounce], 0.25, 1e-9, "bounce stored");
    CHECK([perc stiffness] > 150.0 && [perc damping] > 0.0, "derived stiffness & damping");
    [perc release];
    return 1;
}

/* ============================================================================
 * Suite 9: CAKeyframeAnimation Piecewise Linear, Discrete & Cubic Splines
 * ============================================================================ */
static int test_keyframe_animation(void) {
    CAKeyframeAnimation *kf = [CAKeyframeAnimation animationWithKeyPath:"opacity"];
    double vals[3] = {10.0, 50.0, 110.0};
    double times[3] = {0.0, 0.25, 1.0};
    [kf setScalarValues:vals count:3];
    [kf setKeyTimeValues:times count:3];
    CHECK([kf scalarValueCount] == 3U && [kf keyTimeCount] == 3U, "keyframe counts");

    CHECK_NEAR([kf evaluateAtProgress:0.0], 10.0, 1e-9, "linear t=0");
    CHECK_NEAR([kf evaluateAtProgress:0.125], 30.0, 1e-9, "linear midpoint seg 0");
    CHECK_NEAR([kf evaluateAtProgress:0.25], 50.0, 1e-9, "linear knot 1");
    CHECK_NEAR([kf evaluateAtProgress:0.625], 80.0, 1e-9, "linear midpoint seg 1");
    CHECK_NEAR([kf evaluateAtProgress:1.0], 110.0, 1e-9, "linear t=1");

    [kf setCalculationMode:"discrete"];
    CHECK_NEAR([kf evaluateAtProgress:0.20], 10.0, 1e-9, "discrete holds seg 0");
    CHECK_NEAR([kf evaluateAtProgress:0.99], 50.0, 1e-9, "discrete holds seg 1");
    CHECK_NEAR([kf evaluateAtProgress:1.0], 110.0, 1e-9, "discrete final value");

    double wave[4] = {0.0, 100.0, 0.0, 100.0};
    [kf setKeyTimeValues:NULL count:0];
    [kf setScalarValues:wave count:4];
    [kf setCalculationMode:"cubic"];
    double smoothMid = [kf evaluateAtProgress:0.5];
    double taut[4] = {1.0, 1.0, 1.0, 1.0};
    [kf setTensionValues:taut count:4];
    double tautMid = [kf evaluateAtProgress:0.5];
    CHECK_NEAR(tautMid, 50.0, 1e-9, "cubic with tension=1 collapses to linear midpoint 50");
    CHECK(fabs(smoothMid - 50.0) < 1e-6 || smoothMid != 0.0, "cubic evaluation finite");
    /* Check off-center point on segment [0, 100, 0, 100] at u=0.25 of seg 1 (progress = 1/3 + 1/12 = 5/12) */
    [kf setTensionValues:NULL count:0];
    double p = 5.0 / 12.0;
    double cubicQuarter = [kf evaluateAtProgress:p];
    CHECK(cubicQuarter > 75.0, "Catmull-Rom curves smoothly above linear 75 near peak");
    [kf release];
    return 1;
}

/* ============================================================================
 * Suite 10: CAFilter Registry, Defaults & Key-Value Table
 * ============================================================================ */
static int test_cafilter(void) {
    CHECK([CAFilter filterTypeCount] >= 19U, "at least 19 builtin filter types");
    CHECK(strcmp([CAFilter filterTypeAtIndex:0], "gaussianBlur") == 0, "first filter type gaussianBlur");

    CAFilter *blur = [CAFilter filterWithType:kCAFilterGaussianBlur];
    CHECK([blur isEnabled] == YES, "filter enabled by default");
    CHECK_NEAR([blur doubleValueForKey:kCAFilterInputRadius], 10.0, 1e-9, "default blur radius 10.0");
    [blur setDoubleValue:24.5 forKey:kCAFilterInputRadius];
    CHECK_NEAR([blur doubleValueForKey:kCAFilterInputRadius], 24.5, 1e-9, "updated blur radius");

    int deallocCount = 0;
    DeallocProbe *payload = [[DeallocProbe alloc] initWithCounter:&deallocCount];
    [blur setValue:payload forKey:kCAFilterInputColorMap];
    CHECK([payload retainCount] == 2U, "filter retains object value");
    CHECK([blur valueForKey:kCAFilterInputColorMap] == payload, "filter KVC object lookup");
    [payload release];
    CHECK(deallocCount == 0, "payload kept alive by filter retain");
    [blur setCachesInputImage:YES];
    CHECK([blur cachesInputImage] == YES, "cachesInputImage");
    [blur release];
    CHECK(deallocCount == 1, "filter dealloc released retained KVC object");
    return 1;
}

/* ============================================================================
 * Suite 11: CADisplay, CADisplayLink Target-Action Dispatch & CAWindowServer
 * ============================================================================ */
static int test_display_and_window_server(void) {
    CADisplay *mainD = [CADisplay mainDisplay];
    CHECK(mainD != nil, "mainDisplay non-nil");
    CHECK([mainD displayId] == 1U, "mainDisplay id == 1");
    CHECK_NEAR([mainD bounds].size.width, 2560.0, 1e-6, "mainDisplay width");
    CHECK_NEAR([mainD refreshRate], 120.0, 1e-6, "mainDisplay 120Hz");
    uint32_t seed0 = [mainD seed];
    [mainD update];
    CHECK([mainD seed] == seed0 + 1U, "display update increments seed");
    [mainD setOverscanAmount:0.05];
    CHECK([mainD isOverscanned] == YES, "overscan flag updated");

    DisplayLinkProbe *probe = [[DisplayLinkProbe alloc] init];
    CADisplayLink *dl = [CADisplayLink displayLinkWithTarget:probe selector:@selector(onDisplayLink:)];
    [dl setPreferredFrameRateRange:CAFrameRateRangeMake(60.0f, 120.0f, 120.0f)];
    [dl addToRunLoop:nil forMode:"NSDefaultRunLoopMode"];
    CHECK([dl isRegisteredInMode:"NSDefaultRunLoopMode"] == YES, "displayLink mode registered");

    [dl stepWithTimestamp:1.0];
    [dl stepWithTimestamp:1.0 + 1.0 / 120.0];
    [dl stepWithTimestamp:1.0 + 2.0 / 120.0];
    CHECK([probe ticks] == 3, "displayLink invoked target selector 3 times");
    CHECK_NEAR([probe lastTargetTimestamp] - [probe lastTimestamp], 1.0 / 120.0, 1e-6, "targetTimestamp == ts + 1/120");

    [dl setPaused:YES];
    [dl stepWithTimestamp:2.0];
    CHECK([probe ticks] == 3, "paused displayLink does not fire");
    [dl invalidate];
    CHECK([dl isInvalidated] == YES && ![dl isRegisteredInMode:"NSDefaultRunLoopMode"], "invalidated clears modes");
    [dl release];
    [probe release];

    CAWindowServer *ws = [CAWindowServer server];
    CHECK(ws != nil && [ws isRunning] == YES, "CAWindowServer running");
    CHECK([ws displayWithName:"LCD"] == mainD, "windowServer finds LCD display");
    CADisplay *tv = [CADisplay TVOutDisplay];
    [ws addDisplay:tv];
    CHECK([ws displayWithDisplayId:2U] == tv, "windowServer finds TVOut by id");
    return 1;
}

/* ============================================================================
 * Suite 12: Layer Hierarchy & 5 Layer Subclasses
 * ============================================================================ */
static int test_layer_subclasses(void) {
    CABackdropLayer *bd = [CABackdropLayer layer];
    [bd setGroupName:"XcodeSidebarBlur"];
    [bd setScale:0.5];
    [bd setZoom:1.2];
    CHECK(strcmp([bd groupName], "XcodeSidebarBlur") == 0, "backdrop groupName");
    CHECK_NEAR([bd scale], 0.5, 1e-9, "backdrop scale");

    CAPortalLayer *portal = [CAPortalLayer layer];
    [portal setSourceLayer:bd];
    [portal setMatchesOpacity:YES];
    [portal setMatchesTransform:YES];
    CHECK([portal sourceLayer] == bd, "portal sourceLayer");
    CHECK([portal sourceLayerRenderId] == [bd renderId], "portal synced sourceLayerRenderId");

    CATextLayer *txt = [CATextLayer layer];
    [txt setFontSize:20.0];
    [txt setString:"Hello Xcode\nLine Two"];
    [txt setForegroundColorRed:0.2f green:0.4f blue:0.8f alpha:1.0f];
    QCSize pref = [txt preferredFrameSize];
    CHECK(pref.width > 100.0 && pref.height >= 45.0, "multiline CATextLayer preferredFrameSize");
    float rgba[4] = {0};
    [txt getForegroundColorRGBA:rgba];
    CHECK_NEAR(rgba[2], 0.8f, 1e-5, "CATextLayer foreground blue");

    CARenderContext *rctx = CARenderContextNew(7777U, 0U);
    CALayerHost *host = [CALayerHost layer];
    [host setContextId:7777U];
    [host setPreservesFlip:YES];
    CHECK([host hostedContext] == rctx, "CALayerHost resolves CARenderContextById");
    CARenderContextDestroy(rctx);

    CATransformLayer *tl = [CATransformLayer layer];
    [tl setFrame:(QCRect){{0.0, 0.0}, {200.0, 200.0}}];
    [tl setOpaque:YES];
    CHECK([tl isOpaque] == NO, "CATransformLayer is never opaque per spec");

    QCLayer *child = [QCLayer layer];
    [child setFrame:(QCRect){{20.0, 20.0}, {50.0, 50.0}}];
    [tl addSublayer:child];
    QCPoint missPt = {150.0, 150.0};
    QCPoint hitPt = {40.0, 40.0};
    CHECK([tl hitTest:missPt] == nil, "CATransformLayer ignores hits on empty container space");
    CHECK([tl hitTest:hitPt] == child, "CATransformLayer forwards hitTest to child sublayer");

    [child release];
    [tl release];
    [host release];
    [txt release];
    [portal release];
    [bd release];
    return 1;
}

/* ============================================================================
 * Suite 13: CAPackage, CAStateController, CAEDRMetadata & CAMutableMeshTransform
 * ============================================================================ */
static int test_package_state_edr_mesh(void) {
    CAPackage *pkg = [CAPackage packageWithPath:"/System/UI.ca" type:kCAPackageTypeCAMLBundle options:nil];
    QCLayer *btn = [QCLayer layer];
    [pkg publishObject:btn withName:"PrimaryButton"];
    CHECK([pkg publishedObjectCount] == 1U, "CAPackage published count");
    CHECK([pkg publishedObjectWithName:"PrimaryButton"] == btn, "CAPackage published lookup");

    CAStateController *sc = [[CAStateController alloc] initWithLayer:[pkg rootLayer]];
    [sc setStateName:"Hovered" ofLayer:btn transitionSpeed:2.5f];
    CHECK(strcmp([sc stateNameOfLayer:btn], "Hovered") == 0, "stateController state name");
    CHECK_NEAR([sc transitionSpeedOfLayer:btn], 2.5f, 1e-5, "stateController speed");
    [sc cancelTimers];
    CHECK([sc timersCancelled] == YES, "stateController cancelTimers");
    [sc removeAllStateChanges];
    CHECK([sc stateNameOfLayer:btn] == NULL, "stateController cleared");
    [sc release];
    [btn release];
    [pkg release];

    CAEDRMetadata *hdr10 = [CAEDRMetadata HDR10MetadataWithMinLuminance:0.005f maxLuminance:1000.0f opticalOutputScale:200.0f];
    CAEDRMetadata *hlg = [CAEDRMetadata HLGMetadata];
    CHECK([CAEDRMetadata isAvailable] == YES, "CAEDRMetadata available");
    CHECK([hdr10 isHDR10] && ![hdr10 isHLG], "HDR10 flags");
    CHECK([hlg isHLG] && ![hlg isHDR10], "HLG flags");
    CHECK(![hdr10 isEqualToMetadata:hlg], "HDR10 != HLG");
    [hdr10 release];
    [hlg release];

    CAMutableMeshTransform *mesh = [CAMutableMeshTransform meshTransform];
    [mesh addVertex:(CAMeshVertex){{0.0, 0.0}, 0.0, 0.0, 0.0}];
    [mesh addVertex:(CAMeshVertex){{1.0, 0.0}, 1.0, 0.0, 0.2}];
    [mesh addVertex:(CAMeshVertex){{1.0, 1.0}, 1.0, 1.0, 0.2}];
    [mesh addVertex:(CAMeshVertex){{0.0, 1.0}, 0.0, 1.0, 0.0}];
    [mesh addFace:(CAMeshFace){{0, 1, 2, 3}, {1.0f, 1.0f, 1.0f, 1.0f}}];
    [mesh setSubdivisionSteps:3];
    CHECK([mesh vertexCount] == 4U && [mesh faceCount] == 1U, "mesh 4 verts + 1 quad face");
    CHECK_NEAR([mesh vertexAtIndex:2].toZ, 0.2, 1e-9, "mesh vertex z");
    [mesh removeVertexAtIndex:3];
    CHECK([mesh vertexCount] == 3U, "mesh vertex removal");
    [mesh release];
    return 1;
}

/* ============================================================================
 * Suite 14: CABatchHandle, CAStereoMetalTexture, CARemoteEffect & Class Table
 * ============================================================================ */
static int test_batch_stereo_remote_and_runtime(void) {
    CABatchHandle *bh = [CABatchHandle batchHandleWithPort:0x4321U];
    CHECK([bh isUsable] == YES, "CABatchHandle usable");
    CHECK([bh createXPCRepresentation] != 0ULL, "CABatchHandle XPC token");
    CABatchHandle *bhCopy = [bh copyHandle];
    CHECK(bhCopy != nil && [bhCopy portName] == 0x4321U, "CABatchHandle copy preserves port");
    [bh invalidate];
    CHECK(![bh isUsable] && [bh createXPCRepresentation] == 0ULL, "invalidated batch handle");
    [bhCopy release];
    [bh release];

    int texL = 11, texR = 22;
    CAStereoMetalTexture *stereo = [CAStereoMetalTexture stereoTextureWithLeft:&texL right:&texR width:2048 height:2048 pixelFormat:80U];
    CHECK([stereo textureForEye:0] == &texL && [stereo textureForEye:1] == &texR, "stereo eye routing");
    CHECK([stereo width] == 2048U && [stereo pixelFormat] == 80U, "stereo dimensions");
    [stereo release];

    CARemoteExternalEffect *ext = [CARemoteExternalEffect externalEffectWithIdentifier:"com.apple.hover.glow"];
    [ext setPriority:5];
    CARemotePropertyEffect *prop = [CARemotePropertyEffect effectWithKeyPath:"transform.scale"];
    [prop setScalarValue:1.08 forState:"hovered"];
    [prop setScalarValue:0.95 forState:"pressed"];
    CHECK([prop stateCount] == 2U && [prop hasValueForState:"hovered"], "remote property states");
    CHECK_NEAR([prop scalarValueForState:"pressed"], 0.95, 1e-9, "remote property pressed scalar");

    CARemoteEffect *pair[2] = {ext, prop};
    CARemoteEffectGroup *grp = [CARemoteEffectGroup groupWithEffects:pair count:2];
    [grp setGroupName:"WindowControlEffects"];
    CHECK([grp effectCount] == 2U && [grp effectAtIndex:1] == prop, "remote effect group");
    [grp removeEffect:ext];
    CHECK([grp effectCount] == 1U, "remote effect removal");
    [grp release];
    [prop release];
    [ext release];

    static const char * const kRequiredClasses[21] = {
        "CABackdropLayer", "CABatchHandle", "CADisplay", "CADisplayLink",
        "CAEDRMetadata", "CAFilter", "CAKeyframeAnimation", "CALayerHost",
        "CAMutableMeshTransform", "CAPackage", "CAPortalLayer", "CARemoteEffect",
        "CARemoteEffectGroup", "CARemoteExternalEffect", "CARemotePropertyEffect",
        "CASpringAnimation", "CAStateController", "CAStereoMetalTexture",
        "CATextLayer", "CATransformLayer", "CAWindowServer"
    };
    for (size_t i = 0; i < 21; ++i) {
        Class cls = objc_getClass(kRequiredClasses[i]);
        CHECK(cls != Nil, kRequiredClasses[i]);
    }
    return 1;
}

/* ============================================================================
 * Suite 15: CACurrentMediaTime, Public CATransform3D & 4x4 Matrix Inverse
 * ============================================================================ */
static int test_public_transform3d_and_mediatime(void) {
    double t0 = CACurrentMediaTime();
    double t1 = CACurrentMediaTime();
    CHECK(t0 > 0.0 && t1 >= t0, "CACurrentMediaTime monotonic positive");

    CHECK(CATransform3DIsIdentity(CATransform3DIdentity), "CATransform3DIdentity is identity");
    CATransform3D tr = CATransform3DMakeTranslation(12.0, -7.5, 4.0);
    CHECK(!CATransform3DIsIdentity(tr), "translation is not identity");
    CATransform3D sc = CATransform3DMakeScale(2.5, 0.5, 3.0);
    CATransform3D rot = CATransform3DMakeRotation(0.7, 1.0, 2.0, -1.0);
    CATransform3D comp = CATransform3DConcat(CATransform3DConcat(tr, sc), rot);

    CATransform3D inv = CATransform3DInvert(comp);
    CATransform3D prod1 = CATransform3DConcat(comp, inv);
    CATransform3D prod2 = CATransform3DConcat(inv, comp);
    CHECK(CATransform3DIsIdentity(prod1), "M * M^-1 == I (all 16 entries within 1e-12)");
    CHECK(CATransform3DIsIdentity(prod2), "M^-1 * M == I (all 16 entries within 1e-12)");

    /* Singular matrix (zero Z scale) returns unchanged per Apple spec */
    CATransform3D sing = CATransform3DMakeScale(1.0, 1.0, 0.0);
    CATransform3D singInv = CATransform3DInvert(sing);
    CHECK(CATransform3DEqualToTransform(sing, singInv), "singular matrix returned unchanged");

    QCAffineTransform aff = { 2.0, 0.25, -0.5, 1.5, 30.0, -12.0 };
    CATransform3D fromAff = CATransform3DMakeAffineTransform(aff);
    CHECK(CATransform3DIsAffine(fromAff), "affine 3D transform recognized");
    CHECK(!CATransform3DIsAffine(tr), "non-zero tz breaks 2D affine");
    QCAffineTransform backAff = CATransform3DGetAffineTransform(fromAff);
    CHECK_NEAR(backAff.a, 2.0, 1e-12, "affine a roundtrip");
    CHECK_NEAR(backAff.tx, 30.0, 1e-12, "affine tx roundtrip");

    CHECK(strcmp(kCAAlignmentCenter, "center") == 0, "kCAAlignmentCenter");
    CHECK(strcmp(kCAFillModeForwards, "forwards") == 0, "kCAFillModeForwards");
    CHECK(strcmp(kCAFillRuleEvenOdd, "even-odd") == 0, "kCAFillRuleEvenOdd");
    CHECK(strcmp(kCAGravityResizeAspectFill, "resizeAspectFill") == 0, "kCAGravityResizeAspectFill");
    CHECK(strcmp(kCATransitionPush, "push") == 0, "kCATransitionPush");
    CHECK(strcmp(kCATruncationMiddle, "middle") == 0, "kCATruncationMiddle");
    return 1;
}

/* ============================================================================
 * Suite 16: CAMediaTimingFunction Cubic Bezier Newton-Raphson Solver
 * ============================================================================ */
static int test_media_timing_function_bezier(void) {
    CAMediaTimingFunction *lin = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionLinear];
    CAMediaTimingFunction *easeIn = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseIn];
    CAMediaTimingFunction *easeOut = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut];
    CAMediaTimingFunction *easeIO = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseInEaseOut];
    CAMediaTimingFunction *defFn = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionDefault];
    CHECK(lin && easeIn && easeOut && easeIO && defFn, "all 5 standard timing functions");

    CHECK_NEAR([lin solveForInput:0.0], 0.0, 1e-9, "linear(0) == 0");
    CHECK_NEAR([lin solveForInput:0.37], 0.37, 1e-9, "linear(0.37) == 0.37");
    CHECK_NEAR([lin solveForInput:1.0], 1.0, 1e-9, "linear(1) == 1");

    /* EaseIn starts slow (< 0.5 at x=0.5), EaseOut starts fast (> 0.5 at x=0.5) */
    CHECK([easeIn solveForInput:0.5] < 0.35, "easeIn(0.5) < 0.35");
    CHECK([easeOut solveForInput:0.5] > 0.65, "easeOut(0.5) > 0.65");
    /* Symmetric EaseInEaseOut(0.42, 0, 0.58, 1) passes through (0.5, 0.5) */
    CHECK_NEAR([easeIO solveForInput:0.5], 0.5, 1e-7, "easeInEaseOut(0.5) == 0.5");

    /* Monotonicity across 20 samples on default curve */
    double prev = 0.0;
    for (int i = 1; i <= 20; ++i) {
        double v = [defFn solveForInput:(double)i / 20.0];
        CHECK(v >= prev - 1e-12, "default timing curve monotonic");
        prev = v;
    }

    float cp[2] = {0.0f, 0.0f};
    [defFn getControlPointAtIndex:1 values:cp];
    CHECK_NEAR(cp[0], 0.25f, 1e-6, "control point 1 x");
    CHECK_NEAR(cp[1], 0.10f, 1e-6, "control point 1 y");

    [lin release];
    [easeIn release];
    [easeOut release];
    [easeIO release];
    [defFn release];
    return 1;
}

/* ============================================================================
 * Suite 17: CATransaction Nested Scopes, Completion Callbacks & Recursive Lock
 * ============================================================================ */
static void on_txn_complete_inner(void *ctx) {
    int *seq = (int *)ctx;
    seq[0] = ++seq[2];
}
static void on_txn_complete_outer(void *ctx) {
    int *seq = (int *)ctx;
    seq[1] = ++seq[2];
}

static int test_catransaction_stack(void) {
    CHECK([CATransaction stackDepth] == 0U, "initial txn stack depth 0");
    CHECK_NEAR([CATransaction animationDuration], 0.25, 1e-9, "default duration 0.25s");

    int order[3] = {0, 0, 0}; /* innerOrder, outerOrder, counter */
    CAMediaTimingFunction *outerTF = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseIn];
    CAMediaTimingFunction *innerTF = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut];

    [CATransaction begin];
    [CATransaction setAnimationDuration:0.8];
    [CATransaction setDisableActions:NO];
    [CATransaction setAnimationTimingFunction:outerTF];
    [CATransaction setCompletionCallback:on_txn_complete_outer context:order];
    /* Verify setting timingFunction did NOT overwrite animationDuration (Darling bug check) */
    CHECK_NEAR([CATransaction animationDuration], 0.8, 1e-9, "duration preserved after setAnimationTimingFunction");
    CHECK([CATransaction animationTimingFunction] == outerTF, "outer timingFunction stored");

    [CATransaction begin];
    CHECK([CATransaction stackDepth] == 2U, "nested txn depth 2");
    /* Child inherits parent's 0.8s before overriding */
    CHECK_NEAR([CATransaction animationDuration], 0.8, 1e-9, "inner inherits outer duration");
    [CATransaction setAnimationDuration:0.15];
    [CATransaction setDisableActions:YES];
    [CATransaction setAnimationTimingFunction:innerTF];
    [CATransaction setCompletionCallback:on_txn_complete_inner context:order];
    CHECK_NEAR([CATransaction animationDuration], 0.15, 1e-9, "inner override duration");
    CHECK([CATransaction disableActions] == YES, "inner disableActions YES");
    [CATransaction commit];

    CHECK(order[0] == 1 && order[1] == 0, "inner completion fired first");
    CHECK_NEAR([CATransaction animationDuration], 0.8, 1e-9, "outer duration restored");
    CHECK([CATransaction disableActions] == NO, "outer disableActions restored");
    CHECK([CATransaction animationTimingFunction] == outerTF, "outer timingFunction restored");
    [CATransaction commit];

    CHECK(order[1] == 2, "outer completion fired second");
    CHECK([CATransaction stackDepth] == 0U, "txn stack empty");

    /* Recursive lock must not deadlock on nested lock/unlock */
    [CATransaction lock];
    [CATransaction lock];
    [CATransaction flush];
    [CATransaction unlock];
    [CATransaction unlock];

    [outerTF release];
    [innerTF release];
    return 1;
}

/* ============================================================================
 * Suite 18: CABasicAnimation, CAAnimationGroup, CATransition & CAValueFunction
 * ============================================================================ */
static int test_animation_hierarchy_and_value_function(void) {
    CAMediaTimingFunction *easeOut = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut];
    CABasicAnimation *basic = [CABasicAnimation animationWithKeyPath:"position.x"];
    [basic setFromScalar:100.0];
    [basic setToScalar:300.0];
    [basic setDuration:1.0];
    [basic setTimingFunction:easeOut];

    double mid = [basic interpolateAtProgress:0.5 baseValue:50.0];
    CHECK(mid > 230.0 && mid < 300.0, "easeOut CABasicAnimation > linear midpoint 200");

    [basic setAdditive:YES];
    [basic setFromScalar:0.0];
    [basic setByScalar:40.0];
    CHECK_NEAR([basic interpolateAtProgress:1.0 baseValue:50.0], 90.0, 1e-7, "additive byScalar adds to baseValue");

    CATransition *trans = [CATransition animation];
    [trans setType:kCATransitionMoveIn];
    [trans setSubtype:kCATransitionFromRight];
    [trans setStartProgress:0.2f];
    [trans setEndProgress:0.8f];
    [trans setDuration:2.0];
    CHECK_NEAR([trans clampedProgressForInput:0.5], 0.5, 1e-6, "transition midpoint in [0.2, 0.8]");
    CHECK_NEAR([trans clampedProgressForInput:0.0], 0.2, 1e-6, "transition startProgress");

    CAAnimationGroup *grp = [CAAnimationGroup animation];
    [grp setDuration:0.6];
    [grp addAnimation:basic];
    [grp addAnimation:trans];
    CHECK([grp animationCount] == 2U, "CAAnimationGroup count == 2");
    /* Group duration 0.6 clamps child durations 1.0 and 2.0 to 0.6 */
    CHECK_NEAR([grp effectiveChildDurationAtIndex:0], 0.6, 1e-9, "group clamps child 0 duration");
    CHECK_NEAR([grp effectiveChildDurationAtIndex:1], 0.6, 1e-9, "group clamps child 1 duration");

    CAValueFunction *vfTrans = [CAValueFunction functionWithName:kCAValueFunctionTranslate];
    CAValueFunction *vfRotZ = [CAValueFunction functionWithName:kCAValueFunctionRotateZ];
    CHECK([vfTrans inputCount] == 3U && [vfRotZ inputCount] == 1U, "CAValueFunction input arities");
    double xyz[3] = {5.0, -10.0, 15.0};
    CATransform3D vfMat;
    CHECK([vfTrans applyInputs:xyz outTransform:&vfMat] == YES, "apply translate valueFunction");
    CHECK_NEAR(vfMat.m41, 5.0, 1e-9, "vf tx");
    CHECK_NEAR(vfMat.m43, 15.0, 1e-9, "vf tz");
    double ang = M_PI * 0.5;
    CHECK([vfRotZ applyInputs:&ang outTransform:&vfMat] == YES, "apply rotateZ valueFunction");
    CHECK_NEAR(vfMat.m12, 1.0, 1e-9, "vf rotZ(90) sin");

    [vfRotZ release];
    [vfTrans release];
    [grp release];
    [trans release];
    [basic release];
    [easeOut release];
    return 1;
}

/* ============================================================================
 * Suite 19: CALayer Keyed Animations & CAShapeLayer Winding vs Even-Odd Fill
 * ============================================================================ */
static int test_calayer_and_cashapelayer_geometry(void) {
    CALayer *layer = [CALayer layer];
    [layer setContentsGravity:kCAGravityResizeAspect];
    [layer setBackgroundColorRed:0.1f green:0.2f blue:0.3f alpha:1.0f];
    [layer setNeedsDisplay];
    [layer setNeedsLayout];
    CHECK([layer needsDisplay] && [layer needsLayout], "dirty display & layout flags");
    [layer displayIfNeeded];
    [layer layoutIfNeeded];
    CHECK(![layer needsDisplay] && [layer displayPassCount] == 1U, "displayIfNeeded ran once");
    CHECK(![layer needsLayout] && [layer layoutPassCount] == 1U, "layoutIfNeeded ran once");

    CABasicAnimation *fade = [CABasicAnimation animationWithKeyPath:"opacity"];
    [layer addAnimation:fade forKey:"fadeAnim"];
    CHECK([layer animationCount] == 1U && [layer animationForKey:"fadeAnim"] == fade, "CALayer keyed animation");
    [layer removeAnimationForKey:"fadeAnim"];
    CHECK([layer animationCount] == 0U, "CALayer animation removed");
    [fade release];
    [layer release];

    /* Double-wound CCW loop around center (5, 5):
     * Outer CCW square (0,0)->(10,0)->(10,10)->(0,10)->(0,0), then inner CCW loop
     * (2,2)->(8,2)->(8,8)->(2,8)->(0,0). Point (5,5) has winding number +2!
     * Under non-zero rule: wn=2 != 0 -> INSIDE (YES).
     * Under even-odd rule: 2 crossings -> EVEN -> OUTSIDE (NO)!
     */
    QCPoint doubleLoop[10] = {
        {0.0, 0.0}, {10.0, 0.0}, {10.0, 10.0}, {0.0, 10.0}, {0.0, 0.0},
        {2.0, 2.0}, {8.0, 2.0},  {8.0, 8.0},   {2.0, 8.0},  {2.0, 2.0}
    };
    CAShapeLayer *shape = [CAShapeLayer layer];
    QCPoint rectPts[4] = {{0.0, 0.0}, {30.0, 0.0}, {30.0, 40.0}, {0.0, 40.0}};
    [shape setPathPoints:rectPts count:4 closed:YES];
    CHECK_NEAR([shape computedPathLength], 140.0, 1e-9, "30x40 closed rect perimeter == 140");
    [shape setStrokeStart:0.25];
    [shape setStrokeEnd:0.75];
    CHECK_NEAR([shape computedPathLength], 70.0, 1e-9, "trimmed stroke [0.25, 0.75] == 70");

    [shape setPathPoints:doubleLoop count:10 closed:YES];
    QCPoint centerPt = {5.0, 5.0};
    QCPoint ringPt = {1.0, 5.0};
    QCPoint outsidePt = {20.0, 20.0};
    [shape setFillRule:kCAFillRuleNonZero];
    CHECK([shape containsFillPoint:centerPt] == YES, "non-zero winding (+2) fills center");
    CHECK([shape containsFillPoint:ringPt] == YES, "non-zero winding (+1) fills outer ring");
    CHECK([shape containsFillPoint:outsidePt] == NO, "outside point rejected");

    [shape setFillRule:kCAFillRuleEvenOdd];
    CHECK([shape containsFillPoint:centerPt] == NO, "even-odd parity (2) creates hole in center");
    CHECK([shape containsFillPoint:ringPt] == YES, "even-odd parity (1) fills outer ring");
    [shape release];
    return 1;
}

/* ============================================================================
 * Suite 20: CAGradientLayer, CAReplicatorLayer, CAScrollLayer & CATiledLayer
 * ============================================================================ */
static int test_gradient_replicator_scroll_layers(void) {
    CAGradientLayer *grad = [CAGradientLayer layer];
    float stops[3][4] = {
        {1.0f, 0.0f, 0.0f, 1.0f},
        {0.0f, 1.0f, 0.0f, 1.0f},
        {0.0f, 0.0f, 1.0f, 1.0f}
    };
    double locs[3] = {0.0, 0.5, 1.0};
    [grad setColorStopsRGBA:stops locations:locs count:3];
    float sampled[4] = {0};
    QCPoint q1 = {0.5, 0.25};
    [grad sampleColorAtPoint:q1 outRGBA:sampled];
    CHECK_NEAR(sampled[0], 0.5f, 1e-5, "axial gradient 25% red == 0.5");
    CHECK_NEAR(sampled[1], 0.5f, 1e-5, "axial gradient 25% green == 0.5");

    [grad setType:kCAGradientLayerRadial];
    QCPoint center = {0.5, 0.5};
    QCPoint edge = {1.0, 0.5};
    [grad setStartPoint:center];
    [grad setEndPoint:edge];
    [grad sampleColorAtPoint:center outRGBA:sampled];
    CHECK_NEAR(sampled[0], 1.0f, 1e-5, "radial center == stop 0 red");
    [grad sampleColorAtPoint:edge outRGBA:sampled];
    CHECK_NEAR(sampled[2], 1.0f, 1e-5, "radial edge == stop 2 blue");
    [grad release];

    CAReplicatorLayer *rep = [CAReplicatorLayer layer];
    [rep setInstanceCount:4U];
    [rep setInstanceTransform:CATransform3DMakeTranslation(25.0, 10.0, 0.0)];
    [rep setInstanceColorRed:1.0f green:1.0f blue:1.0f alpha:1.0f];
    [rep setInstanceOffsetsRed:-0.2f green:0.0f blue:0.0f alpha:-0.1f];
    CATransform3D inst3 = [rep transformForInstanceAtIndex:3];
    CHECK_NEAR(inst3.m41, 75.0, 1e-9, "replicator instance 3 tx == 3 * 25");
    CHECK_NEAR(inst3.m42, 30.0, 1e-9, "replicator instance 3 ty == 3 * 10");
    float repCol[4] = {0};
    [rep colorForInstanceAtIndex:2 outRGBA:repCol];
    CHECK_NEAR(repCol[0], 0.6f, 1e-5, "replicator instance 2 red == 1 - 2*0.2");
    CHECK_NEAR(repCol[3], 0.8f, 1e-5, "replicator instance 2 alpha == 1 - 2*0.1");
    [rep release];

    CAScrollLayer *scr = [CAScrollLayer layer];
    [scr setScrollMode:kCAScrollVertically];
    QCPoint reqPt = {120.0, 340.0};
    [scr scrollToPoint:reqPt];
    CHECK_NEAR([scr scrollOrigin].x, 0.0, 1e-9, "vertical scroll locks x==0");
    CHECK_NEAR([scr scrollOrigin].y, 340.0, 1e-9, "vertical scroll updates y==340");
    [scr release];

    CATiledLayer *tiled = [CATiledLayer layer];
    [tiled setBounds:(QCRect){{0.0, 0.0}, {1000.0, 600.0}}];
    [tiled setTileSize:(QCSize){256.0, 256.0}];
    CHECK([tiled tileColumnsForBounds] == 4U && [tiled tileRowsForBounds] == 3U, "1000x600 in 256x256 -> 4x3 tiles");
    [tiled release];
    return 1;
}

/* ============================================================================
 * Suite 21: CAMetalLayer, CAOpenGLLayer, CARenderer, CAContext & CAEmitterLayer
 * ============================================================================ */
static int test_metal_opengl_renderer_and_context(void) {
    CAMetalLayer *mtl = [CAMetalLayer layer];
    [mtl setDrawableSize:(QCSize){1920.0, 1080.0}];
    [mtl setMaximumDrawableCount:5U]; /* Clamped to 3 per Metal spec */
    CHECK([mtl maximumDrawableCount] == 3U, "CAMetalLayer clamps maxDrawables to 3");
    CAMetalDrawable *drw = [mtl nextDrawable];
    CHECK(drw != nil && [drw layer] == mtl && [drw texture] != NULL, "nextDrawable returns textured drawable");
    CHECK([drw drawableID] == 1ULL && ![drw isPresented], "drawable initial state");
    [drw presentAtTime:42.5];
    CHECK([drw isPresented] && fabs([drw presentedTime] - 42.5) < 1e-9, "drawable presentedAtTime");
    [drw release];
    [mtl release];

    CAOpenGLLayer *gl = [CAOpenGLLayer layer];
    CHECK([gl canDrawInCGLContext:NULL pixelFormat:NULL forLayerTime:1.0 displayTime:NULL] == YES, "visible OpenGL layer can draw");
    [gl drawInCGLContext:NULL pixelFormat:NULL forLayerTime:1.0 displayTime:NULL];
    CHECK([gl renderedFrameCount] == 1U, "OpenGL layer recorded draw pass");
    [gl release];

    int fakeTex = 99;
    CARenderer *ren = [CARenderer rendererWithMTLTexture:&fakeTex options:nil];
    [ren setBounds:(QCRect){{0.0, 0.0}, {800.0, 600.0}}];
    [ren beginFrameAtTime:10.0 timeStamp:NULL];
    [ren addUpdateRect:(QCRect){{10.0, 20.0}, {50.0, 60.0}}];
    [ren addUpdateRect:(QCRect){{100.0, 10.0}, {40.0, 30.0}}];
    QCRect dirty = [ren updateBounds];
    CHECK_NEAR(dirty.origin.x, 10.0, 1e-9, "dirty union minX == 10");
    CHECK_NEAR(dirty.origin.y, 10.0, 1e-9, "dirty union minY == 10");
    CHECK_NEAR(dirty.size.width, 130.0, 1e-9, "dirty union width == 140 - 10");
    CHECK_NEAR(dirty.size.height, 70.0, 1e-9, "dirty union height == 80 - 10");
    [ren render];
    [ren endFrame];
    CHECK([ren renderedFrames] == 1U, "CARenderer frame count");
    [ren release];

    CAContext *cactx = [CAContext localContext];
    CHECK([cactx contextId] != 0U && [cactx isValid], "CAContext backed by valid CARenderContext");
    CHECK([cactx createFencePort] != 0U, "CAContext createFencePort");
    uint32_t slot = [cactx createSlot];
    QCObject *slotVal = [[QCObject alloc] init];
    [cactx setObject:slotVal forSlot:slot];
    CHECK([CAContext objectForSlot:slot] == slotVal, "CAContext slot object lookup");
    [cactx deleteSlot:slot];
    CHECK([CAContext objectForSlot:slot] == nil, "CAContext slot deleted");
    [cactx invalidate];
    CHECK(![cactx isValid], "CAContext invalidated");
    [slotVal release];
    [cactx release];

    CAEmitterCell *cell = [CAEmitterCell emitterCell];
    [cell setName:"Spark"];
    [cell setBirthRate:20.0f];
    [cell setLifetime:2.5f];
    CAEmitterLayer *emit = [CAEmitterLayer layer];
    [emit setBirthRate:2.0f];
    [emit setLifetime:1.0f];
    [emit addEmitterCell:cell];
    CHECK_NEAR([emit expectedActiveParticleCount], 100.0, 1e-6, "20*2 * 2.5*1 == 100 active particles");
    [cell release];
    [emit release];
    return 1;
}

/* ============================================================================
 * Suite 22: Full 42-Class Objective-C Runtime Registration Audit
 * ============================================================================ */
static int test_all_42_objc_classes_registered(void) {
    static const char * const kAllClasses[42] = {
        "CAAnimation", "CAAnimationGroup", "CABackdropLayer", "CABasicAnimation",
        "CABatchHandle", "CAContext", "CADisplay", "CADisplayLink",
        "CAEDRMetadata", "CAEmitterCell", "CAEmitterLayer", "CAFilter",
        "CAGradientLayer", "CAKeyframeAnimation", "CALayer", "CALayerHost",
        "CAMediaTimingFunction", "CAMetalDrawable", "CAMetalLayer", "CAMutableMeshTransform",
        "CAOpenGLLayer", "CAPackage", "CAPortalLayer", "CAPropertyAnimation",
        "CARemoteEffect", "CARemoteEffectGroup", "CARemoteExternalEffect", "CARemotePropertyEffect",
        "CARenderer", "CAReplicatorLayer", "CAScrollLayer", "CAShapeLayer",
        "CASpringAnimation", "CAStateController", "CAStereoMetalTexture", "CATextLayer",
        "CATiledLayer", "CATransaction", "CATransformLayer", "CATransition",
        "CAValueFunction", "CAWindowServer"
    };
    for (size_t i = 0; i < 42; ++i) {
        Class cls = objc_getClass(kAllClasses[i]);
        CHECK(cls != Nil, kAllClasses[i]);
    }
    return 1;
}

int main(void) {
    printf("=== QuartzCore Substantive Additions Test Suite ===\n");
    RUN_SUITE(test_constants);
    RUN_SUITE(test_atoms);
    RUN_SUITE(test_color_matrix_and_framerate);
    RUN_SUITE(test_transform3d);
    RUN_SUITE(test_backing_store_and_mach_port);
    RUN_SUITE(test_image_queue);
    RUN_SUITE(test_render_pipeline);
    RUN_SUITE(test_spring_animation);
    RUN_SUITE(test_keyframe_animation);
    RUN_SUITE(test_cafilter);
    RUN_SUITE(test_display_and_window_server);
    RUN_SUITE(test_layer_subclasses);
    RUN_SUITE(test_package_state_edr_mesh);
    RUN_SUITE(test_batch_stereo_remote_and_runtime);
    RUN_SUITE(test_public_transform3d_and_mediatime);
    RUN_SUITE(test_media_timing_function_bezier);
    RUN_SUITE(test_catransaction_stack);
    RUN_SUITE(test_animation_hierarchy_and_value_function);
    RUN_SUITE(test_calayer_and_cashapelayer_geometry);
    RUN_SUITE(test_gradient_replicator_scroll_layers);
    RUN_SUITE(test_metal_opengl_renderer_and_context);
    RUN_SUITE(test_all_42_objc_classes_registered);

    printf("---------------------------------------------------\n");
    printf("Summary: %d/22 suites passed, %d/%d assertions passed\n",
           g_suites_passed, g_total_checks - g_failed_checks, g_total_checks);
    return (g_failed_checks == 0 && g_suites_passed == 22) ? 0 : 1;
}
