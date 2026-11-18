#include "ApplicationServices_additions.h"

#include <math.h>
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

/* ============================================================================
 * Suite 1: AXValue Typed Geometry/Range Boxing & Type Enforcement
 * ============================================================================ */
static int test_axvalue_boxing(void) {
    CHECK(AXValueGetTypeID() != 0UL, "AXValueGetTypeID");
    AXRect rIn = {{12.5, 34.0}, {640.0, 480.0}};
    AXValueRef rv = AXValueCreate(kAXValueTypeCGRect, &rIn);
    CHECK(rv != NULL && AXValueGetType(rv) == kAXValueTypeCGRect, "AXValueCreate CGRect");

    AXPoint wrongPt;
    CHECK(AXValueGetValue(rv, kAXValueTypeCGPoint, &wrongPt) == 0, "mismatched AXValueType rejected");

    AXRect rOut = {{0, 0}, {0, 0}};
    CHECK(AXValueGetValue(rv, kAXValueTypeCGRect, &rOut) == 1, "matching AXValueType unpacked");
    CHECK_NEAR(rOut.origin.x, 12.5, 1e-9, "rect origin.x");
    CHECK_NEAR(rOut.size.width, 640.0, 1e-9, "rect width");
    AXValueRetain(rv);
    AXValueRelease(rv);
    AXValueRelease(rv);

    AXRange rngIn = { 42L, 108L }, rngOut = { 0L, 0L };
    AXValueRef rngVal = AXValueCreate(kAXValueTypeCFRange, &rngIn);
    CHECK(AXValueGetValue(rngVal, kAXValueTypeCFRange, &rngOut) == 1 && rngOut.location == 42L && rngOut.length == 108L, "CFRange roundtrip");
    AXValueRelease(rngVal);
    return 1;
}

/* ============================================================================
 * Suite 2: AXUIElement Hierarchy, Attributes & Spatial Hit-Testing
 * ============================================================================ */
static int test_axuielement_hierarchy_and_hittest(void) {
    CHECK(AXUIElementGetTypeID() != 0UL, "AXUIElementGetTypeID");
    CHECK(AXIsProcessTrusted() == 1, "AXIsProcessTrusted");
    CHECK(_AXGetClientForCurrentRequestUntrusted() == 0U, "_AXGetClientForCurrentRequestUntrusted");

    AXUIElementRef sys = AXUIElementCreateSystemWide();
    CHECK(sys != NULL, "AXUIElementCreateSystemWide");
    AXUIElementRelease(sys);

    AXUIElementRef app = AXUIElementCreateApplication(1234);
    AXUIElementSetWindowId(app, 77U);
    pid_t pid = 0;
    uint32_t win = 0;
    CHECK(_AXUIElementGetActualPid(app, &pid) == kAXErrorSuccess && pid == 1234, "GetActualPid");
    CHECK(_AXUIElementGetWindow(app, &win) == kAXErrorSuccess && win == 77U, "GetWindow");
    CHECK(_AXUIElementGetData(app) != NULL, "_AXUIElementGetData");

    AXRect toolbarFrame = {{0.0, 0.0}, {800.0, 40.0}};
    AXRect hiddenOverlayFrame = {{10.0, 5.0}, {100.0, 30.0}};
    AXUIElementRef toolbar = AXUIElementCreateChild(app, "AXToolbar", "Xcode Workspace Toolbar", toolbarFrame, 0);
    AXUIElementRef ignoredOverlay = AXUIElementCreateChild(toolbar, "AXGroup", "IgnoredBadge", hiddenOverlayFrame, 1);

    AXUIElementSetAttributeValue(toolbar, kAXValueAttribute, "ActiveScheme:macrun");
    const char *attrs[3] = { kAXRoleAttribute, kAXTitleAttribute, kAXValueAttribute };
    const void *vals[3] = { NULL, NULL, NULL };
    CHECK(AXUIElementCopyMultipleAttributeValues(toolbar, attrs, 3, 0, vals) == kAXErrorSuccess, "CopyMultipleAttributeValues");
    CHECK(strcmp((const char *)vals[0], "AXToolbar") == 0, "AXRole == AXToolbar");
    CHECK(strcmp((const char *)vals[1], "Xcode Workspace Toolbar") == 0, "AXTitle");
    CHECK(strcmp((const char *)vals[2], "ActiveScheme:macrun") == 0, "AXValue");

    const void *paramRes = NULL;
    CHECK(AXUIElementCopyParameterizedAttributeValue(toolbar, "AXStringForRange", NULL, &paramRes) == kAXErrorSuccess &&
          strcmp((const char *)paramRes, "Xcode Workspace Toolbar") == 0, "CopyParameterizedAttributeValue");

    /* Hit test at (20, 15): includeIgnored=0 hits toolbar; includeIgnored=1 hits ignoredOverlay */
    AXUIElementRef hitVisible = NULL, hitAll = NULL;
    CHECK(_AXUIElementCopyElementAtPositionIncludeIgnored(app, 20.0f, 15.0f, 0, &hitVisible) == kAXErrorSuccess, "hitTest visible");
    CHECK(hitVisible == toolbar, "ignored child skipped when includeIgnored=0");
    CHECK(_AXUIElementCopyElementAtPositionIncludeIgnored(app, 20.0f, 15.0f, 1, &hitAll) == kAXErrorSuccess, "hitTest includeIgnored=1");
    CHECK(hitAll == ignoredOverlay, "ignored child returned when includeIgnored=1");
    AXUIElementRelease(hitVisible);
    AXUIElementRelease(hitAll);

    void *hier = NULL;
    CHECK(AXUIElementCopyHierarchy(app, NULL, &hier) == kAXErrorSuccess && hier != NULL, "AXUIElementCopyHierarchy");
    free(hier);

    AXUIElementRelease(ignoredOverlay);
    AXUIElementRelease(toolbar);
    AXUIElementRelease(app);
    return 1;
}

/* ============================================================================
 * Suite 3: AXUIElement Remote Token Serialization
 * ============================================================================ */
static int test_ax_remote_tokens(void) {
    AXRemoteTokenRef tok = _AXUIElementRemoteTokenCreate(4321, 99U, 0xCAFEBABEULL);
    CHECK(tok != NULL, "_AXUIElementRemoteTokenCreate");
    AXUIElementRef remote = _AXUIElementCreateWithRemoteToken(tok);
    CHECK(remote != NULL, "_AXUIElementCreateWithRemoteToken");

    pid_t rpid = 0;
    uint32_t rwin = 0;
    CHECK(_AXUIElementGetActualPid(remote, &rpid) == kAXErrorSuccess && rpid == 4321, "remote token preserved PID");
    CHECK(_AXUIElementGetWindow(remote, &rwin) == kAXErrorSuccess && rwin == 99U, "remote token preserved windowId");
    CHECK(*(const uint64_t *)_AXUIElementGetData(remote) == 0xCAFEBABEULL, "remote token preserved UID");

    AXUIElementRelease(remote);
    AXRemoteTokenRelease(tok);
    return 1;
}

/* ============================================================================
 * Suite 4: AXObserver Notification Registration & Live Delivery
 * ============================================================================ */
typedef struct ObsCounter {
    int count;
    char last_notif[64];
} ObsCounter;

static void on_ax_notif(AXObserverRef obs, AXUIElementRef el, const char *notif, void *refcon) {
    (void)obs;
    (void)el;
    ObsCounter *c = (ObsCounter *)refcon;
    c->count++;
    snprintf(c->last_notif, sizeof(c->last_notif), "%s", notif);
}

static int test_axobserver_notifications(void) {
    CHECK(AXObserverGetTypeID() != 0UL, "AXObserverGetTypeID");
    AXUIElementRef app = AXUIElementCreateApplication(getpid());
    AXObserverRef obs = NULL;
    CHECK(AXObserverCreate(getpid(), on_ax_notif, &obs) == kAXErrorSuccess && obs != NULL, "AXObserverCreate");
    CHECK(AXObserverGetRunLoopSource(obs) != NULL, "AXObserverGetRunLoopSource");

    ObsCounter ctr = {0, ""};
    CHECK(AXObserverAddNotification(obs, app, "AXFocusedUIElementChanged", &ctr) == kAXErrorSuccess, "AddNotification");
    CHECK(AXObserverAddNotification(obs, app, "AXFocusedUIElementChanged", &ctr) == kAXErrorNotificationAlreadyRegistered, "duplicate rejected");

    CHECK(AXNotifyElement(app, "AXFocusedUIElementChanged") == 1U, "AXNotifyElement delivered to 1 observer");
    CHECK(ctr.count == 1 && strcmp(ctr.last_notif, "AXFocusedUIElementChanged") == 0, "observer callback received notification");

    CHECK(AXObserverRemoveNotification(obs, app, "AXFocusedUIElementChanged") == kAXErrorSuccess, "RemoveNotification");
    CHECK(AXNotifyElement(app, "AXFocusedUIElementChanged") == 0U && ctr.count == 1, "unsubscribed observer not called");

    AXObserverRelease(obs);
    AXUIElementRelease(app);
    return 1;
}

/* ============================================================================
 * Suite 5: _AXInterface Display Preferences & Constants
 * ============================================================================ */
static int test_axinterface_preferences_and_constants(void) {
    CHECK(kAXInterfaceDifferentiateWithoutColorStatusDidChangeNotification != NULL, "diff color notif");
    CHECK(kAXInterfaceIncreaseContrastStatusDidChangeNotification != NULL, "contrast notif");
    CHECK(kAXInterfaceReduceMotionStatusDidChangeNotification != NULL, "reduce motion notif");
    CHECK(kAXInterfaceReduceTransparencyStatusDidChangeNotification != NULL, "reduce transparency notif");
    CHECK(kAXUIElementCopyHierarchyArrayAttributesKey != NULL, "hierarchy array key");
    CHECK(kAXUIElementCopyHierarchyMaxArrayCountKey != NULL, "hierarchy max count key");
    CHECK(kAXUIElementCopyHierarchyResultValueKey != NULL, "hierarchy result key");
    CHECK(kAXUIElementCopyHierarchyReturnAttributeErrorsKey != NULL, "hierarchy errors key");
    CHECK(kAXUIElementCopyHierarchySkipInspectionForAttributesKey != NULL, "hierarchy skip key");
    CHECK(kAXUIElementCopyHierarchyTruncateStringsKey != NULL, "hierarchy truncate key");

    _AXInterfaceSetDifferentiateWithoutColorEnabled(1);
    _AXInterfaceSetIncreaseContrastEnabled(1);
    _AXInterfaceSetReduceMotionEnabled(1);
    _AXInterfaceSetReduceTransparencyEnabled(1);
    CHECK(_AXInterfaceGetDifferentiateWithoutColorEnabled() == 1, "diff without color ON");
    CHECK(_AXInterfaceGetIncreaseContrastEnabled() == 1, "increase contrast ON");
    CHECK(_AXInterfaceGetReduceMotionEnabled() == 1, "reduce motion ON");
    CHECK(_AXInterfaceGetReduceTransparencyEnabled() == 1, "reduce transparency ON");

    _AXInterfaceSetReduceMotionEnabled(0);
    CHECK(_AXInterfaceGetReduceMotionEnabled() == 0, "reduce motion OFF");
    return 1;
}

/* ============================================================================
 * Suite 6: ProcessSerialNumber <-> PID, CoreDrag & UAZoom
 * ============================================================================ */
static int test_process_coredrag_and_uazoom(void) {
    ProcessSerialNumber psn = {0, 0};
    CHECK(_RegisterApplication(NULL, &psn) == 0 && psn.lowLongOfPSN == 2U, "_RegisterApplication");
    pid_t resolvedPid = 0;
    CHECK(GetProcessPID(&psn, &resolvedPid) == 0 && resolvedPid == getpid(), "GetProcessPID matches getpid()");
    CHECK(_SetFrontProcessWithOptions(&psn, 1U) == 0, "_SetFrontProcessWithOptions");
    CHECK(GetApplicationIsDaemon() == 0, "GetApplicationIsDaemon default 0");

    CoreDragRef drag = CoreDragCreate(10U);
    CHECK(drag != NULL && CoreDragGetCurrentDrag() == drag, "CoreDragGetCurrentDrag");
    CHECK(CoreDragChangeBehaviors(drag, 0x0FU, 0x03U) == 0, "CoreDragChangeBehaviors");
    CHECK(CoreDragGetBehaviors(drag) == 0x0CU, "behaviors (0x0F & ~0x03) == 0x0C");
    CoreDragDispose(drag);
    CHECK(CoreDragGetCurrentDrag() == NULL, "disposed drag cleared current");

    CHECK(UAZoomEnabled() == 0, "UAZoom default disabled");
    UAZoomSetEnabled(1);
    CHECK(UAZoomEnabled() == 1, "UAZoom enabled");
    AXRect focus = {{100.0, 200.0}, {320.0, 24.0}};
    CHECK(UAZoomChangeFocus(&focus, NULL, kUAZoomFocusTypeInsertionPoint) == 0, "UAZoomChangeFocus");
    AXRect gotFocus = UAZoomGetLastFocusRect();
    CHECK_NEAR(gotFocus.origin.x, 100.0, 1e-9, "UAZoom focus rect saved");
    return 1;
}

int main(void) {
    printf("=== ApplicationServices Substantive Additions Test Suite ===\n");
    RUN_SUITE(test_axvalue_boxing);
    RUN_SUITE(test_axuielement_hierarchy_and_hittest);
    RUN_SUITE(test_ax_remote_tokens);
    RUN_SUITE(test_axobserver_notifications);
    RUN_SUITE(test_axinterface_preferences_and_constants);
    RUN_SUITE(test_process_coredrag_and_uazoom);

    printf("------------------------------------------------------------\n");
    printf("Summary: %d/6 suites passed, %d/%d assertions passed (logged API calls: %llu)\n",
           g_suites_passed,
           g_total_checks - g_failed_checks,
           g_total_checks,
           (unsigned long long)ASAdditionsGetLoggedCallCount());
    return (g_failed_checks == 0 && g_suites_passed == 6) ? 0 : 1;
}
