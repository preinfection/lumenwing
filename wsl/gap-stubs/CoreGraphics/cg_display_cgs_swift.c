#include "cg_internal.h"
#include <unistd.h>

/* ============================================================================
 * 1. Stateful WindowServer (CGS), Display, Cursor, Space, Window & HotKey State
 * ============================================================================ */

typedef struct CGSCursorEntry {
    bool    active;
    char    name[64];
    CGSize  size;
    CGPoint hot_spot;
    size_t  frame_count;
    CGFloat frame_duration;
    int32_t seed;
} CGSCursorEntry;

typedef struct CGSSpaceEntry {
    bool       active;
    bool       visible;
    CGSSpaceID space_id;
    int32_t    options;
    int32_t    abs_level;
    char       name[64];
} CGSSpaceEntry;

typedef struct CGSWindowEntry {
    bool              active;
    bool              is_opaque;
    CGWindowID        wid;
    CGSConnectionID   owner_cid;
    int32_t           level;
    CGRect            bounds;
    CGAffineTransform transform;
    float             alpha;
} CGSWindowEntry;

typedef struct CGSHotKeyEntry {
    bool     active;
    bool     enabled;
    int32_t  uid;
    uint16_t options;
    uint16_t key_code;
    uint64_t modifiers;
} CGSHotKeyEntry;

typedef struct CGSEventTapImpl {
    CGObjectHeader hdr;
    bool           enabled;
    double         timeout_sec;
    uint64_t       events_mask;
    void          *callback;
    void          *user_info;
} CGSEventTapImpl;

typedef struct CGSBoundingShapeImpl {
    CGObjectHeader hdr;
    bool           has_rect;
    CGRect         bounds;
} CGSBoundingShapeImpl;

static pthread_mutex_t g_cgs_mu = PTHREAD_MUTEX_INITIALIZER;
static bool            g_cgs_inited = false;
static int             g_cursor_visible = 1;
static CGFloat         g_cursor_scale = 1.0;
static int32_t         g_cursor_seed = 1;
static CGPoint         g_cursor_pos = { 640.0, 400.0 };
static int             g_mouse_associated = 1;
static bool            g_dock_cursor_override = false;
static uint32_t        g_global_hotkey_mode = 0; /* 0 = normal, 1 = disabled */
static CGRect          g_zoom_rect = { { 0, 0 }, { 1920, 1080 } };
static CGFloat         g_zoom_factor = 1.0;
static uint32_t        g_zoom_smooth = 1;
static CGWindowID      g_magic_zoom_wid = 0;
static uint64_t        g_perf_update_count = 42;
static CGSSpaceID      g_next_space_id = 100;

static CGSCursorEntry  g_cursors[32];
static CGSSpaceEntry   g_spaces[32];
static CGSWindowEntry  g_windows[64];
static CGSHotKeyEntry  g_hotkeys[64];

static CGRect cg_default_display_rect(void) {
    CGFloat w = 1920.0, h = 1080.0;
    const char *ew = getenv("LUMENWING_DISPLAY_WIDTH");
    const char *eh = getenv("LUMENWING_DISPLAY_HEIGHT");
    if (ew && atof(ew) >= 320.0) w = atof(ew);
    if (eh && atof(eh) >= 200.0) h = atof(eh);
    return (CGRect){ { 0.0, 0.0 }, { w, h } };
}

static void cg_cgs_ensure_init_locked(void) {
    if (g_cgs_inited) return;
    g_cgs_inited = true;
    /* Default desktop space #1 */
    g_spaces[0].active = true;
    g_spaces[0].visible = true;
    g_spaces[0].space_id = 1;
    g_spaces[0].abs_level = 0;
    snprintf(g_spaces[0].name, sizeof(g_spaces[0].name), "Desktop 1");

    /* Default primary workspace window #9 (1280x776) */
    g_windows[0].active = true;
    g_windows[0].is_opaque = true;
    g_windows[0].wid = 9;
    g_windows[0].owner_cid = 1;
    g_windows[0].level = 0;
    g_windows[0].bounds = (CGRect){ { 120.0, 80.0 }, { 1280.0, 776.0 } };
    g_windows[0].transform = cg_affine_identity();
    g_windows[0].alpha = 1.0f;
}

static CGSWindowEntry *cg_cgs_get_or_create_window_locked(CGSConnectionID cid, CGWindowID wid) {
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 64; ++i) {
        if (g_windows[i].active && g_windows[i].wid == wid) {
            return &g_windows[i];
        }
    }
    for (size_t i = 0; i < 64; ++i) {
        if (!g_windows[i].active) {
            g_windows[i].active = true;
            g_windows[i].is_opaque = true;
            g_windows[i].wid = wid;
            g_windows[i].owner_cid = cid ? cid : 1;
            g_windows[i].level = 0;
            g_windows[i].bounds = (CGRect){ { 0.0, 0.0 }, { 1280.0, 800.0 } };
            g_windows[i].transform = cg_affine_identity();
            g_windows[i].alpha = 1.0f;
            return &g_windows[i];
        }
    }
    return &g_windows[0];
}

/* ============================================================================
 * 2. Public Display, Cursor, Mouse & Event / EventTap (9 Symbols)
 * ============================================================================ */

CGError CGAssociateMouseAndMouseCursorPosition(int connected) {
    cg_stub_log("CGAssociateMouseAndMouseCursorPosition", "connected=%d", connected);
    pthread_mutex_lock(&g_cgs_mu);
    g_mouse_associated = connected ? 1 : 0;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGAssociateMouseAndMouseCursorPosition);

int CGCursorIsVisible(void) {
    cg_stub_log("CGCursorIsVisible", "");
    pthread_mutex_lock(&g_cgs_mu);
    int vis = g_cursor_visible;
    pthread_mutex_unlock(&g_cgs_mu);
    return vis;
}
CG_EXPORT(CGCursorIsVisible);

void *CGDirectDisplayCopyCurrentMetalDevice(CGDirectDisplayID display) {
    cg_stub_log("CGDirectDisplayCopyCurrentMetalDevice", "display=%u", display);
    return cg_obj_alloc(sizeof(CGObjectHeader) + 16, CG_OBJ_METAL_DEVICE, NULL);
}
CG_EXPORT(CGDirectDisplayCopyCurrentMetalDevice);

CGImageRef CGDisplayCreateImageForRect(CGDirectDisplayID display, CGRect rect) {
    cg_stub_log("CGDisplayCreateImageForRect", "display=%u rect=(%g,%g,%g,%g)",
                display, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    CGRect r = CGRectStandardize(rect);
    size_t w = (r.size.width >= 1.0) ? (size_t)lrint(r.size.width) : 1;
    size_t h = (r.size.height >= 1.0) ? (size_t)lrint(r.size.height) : 1;
    if (w > 4096) w = 4096;
    if (h > 4096) h = 4096;
    return cg_image_create_rgba8(w, h, cg_colorspace_srgb_singleton());
}
CG_EXPORT(CGDisplayCreateImageForRect);

CGImageRef CGDisplayCreateImage(CGDirectDisplayID displayID) {
    cg_stub_log("CGDisplayCreateImage", "display=%u", displayID);
    return CGDisplayCreateImageForRect(displayID, cg_default_display_rect());
}
CG_EXPORT(CGDisplayCreateImage);

void *CGEventCopyIOHIDEvent(CGEventRef event) {
    cg_stub_log("CGEventCopyIOHIDEvent", "event=%p", (void *)event);
    if (!event) return NULL;
    return cg_obj_alloc(sizeof(CGObjectHeader) + 32, CG_OBJ_EVENT, NULL);
}
CG_EXPORT(CGEventCopyIOHIDEvent);

CGEventRef CGEventCreateNextEvent(CGEventTapProxy proxy) {
    cg_stub_log("CGEventCreateNextEvent", "proxy=%p", (void *)proxy);
    /* No queued hardware event pending */
    return NULL;
}
CG_EXPORT(CGEventCreateNextEvent);

CGError CGEventSourceSetLocalEventsFilterDuringSuppressionState(
    void *source, CGEventFilterMask filter, CGEventSuppressionState state)
{
    cg_stub_log("CGEventSourceSetLocalEventsFilterDuringSuppressionState",
                "src=%p filter=0x%x state=%u", source, filter, state);
    return kCGErrorSuccess;
}
CG_EXPORT(CGEventSourceSetLocalEventsFilterDuringSuppressionState);

bool CGEventTapIsEnabled(CFMachPortRef tap) {
    cg_stub_log("CGEventTapIsEnabled", "tap=%p", (void *)tap);
    if (cg_obj_is_kind(tap, CG_OBJ_EVENT_TAP)) {
        return ((const CGSEventTapImpl *)tap)->enabled;
    }
    return tap != NULL;
}
CG_EXPORT(CGEventTapIsEnabled);

/* ============================================================================
 * 3. CoreGraphicsServices (CGS*) & CPSGetKeyFocusProcess (79 Symbols)
 * ============================================================================ */

CGError CGSAcceleratorForDisplayNumber(
    CGDirectDisplayID display, void **accelerator, uint32_t *index)
{
    cg_stub_log("CGSAcceleratorForDisplayNumber", "display=%u", display);
    if (accelerator) *accelerator = NULL;
    if (index) *index = 0;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSAcceleratorForDisplayNumber);

CGError CGSAddWindowFilter(CGSConnectionID cid, CGWindowID wid, void *filter, uint32_t flags) {
    cg_stub_log("CGSAddWindowFilter", "cid=%u wid=%u filter=%p flags=0x%x", cid, wid, filter, flags);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSAddWindowFilter);

CGError CGSRemoveWindowFilter(CGSConnectionID cid, CGWindowID wid, void *filter) {
    cg_stub_log("CGSRemoveWindowFilter", "cid=%u wid=%u filter=%p", cid, wid, filter);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRemoveWindowFilter);

CGError CGSAddWindowsToSpaces(CGSConnectionID cid, CFArrayRef windows, CFArrayRef spaces) {
    cg_stub_log("CGSAddWindowsToSpaces", "cid=%u wins=%p spaces=%p",
                cid, (const void *)windows, (const void *)spaces);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSAddWindowsToSpaces);

CGError CGSRemoveWindowsFromSpaces(CGSConnectionID cid, CFArrayRef windows, CFArrayRef spaces) {
    cg_stub_log("CGSRemoveWindowsFromSpaces", "cid=%u wins=%p spaces=%p",
                cid, (const void *)windows, (const void *)spaces);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRemoveWindowsFromSpaces);

CGSBoundingShapeRef CGSBoundingShapeCreate(void) {
    cg_stub_log("CGSBoundingShapeCreate", "");
    return (CGSBoundingShapeRef)cg_obj_alloc(
        sizeof(CGSBoundingShapeImpl), CG_OBJ_BOUNDING_SHAPE, NULL);
}
CG_EXPORT(CGSBoundingShapeCreate);

void CGSBoundingShapeAddRect(CGSBoundingShapeRef shape, CGRect rect) {
    cg_stub_log("CGSBoundingShapeAddRect", "shape=%p rect=(%g,%g,%g,%g)",
                (void *)shape, rect.origin.x, rect.origin.y, rect.size.width, rect.size.height);
    if (!cg_obj_is_kind(shape, CG_OBJ_BOUNDING_SHAPE)) return;
    CGSBoundingShapeImpl *s = (CGSBoundingShapeImpl *)shape;
    CGRect r = CGRectStandardize(rect);
    if (!s->has_rect) {
        s->bounds = r;
        s->has_rect = true;
    } else {
        CGFloat minx = fmin(s->bounds.origin.x, r.origin.x);
        CGFloat miny = fmin(s->bounds.origin.y, r.origin.y);
        CGFloat maxx = fmax(s->bounds.origin.x + s->bounds.size.width,  r.origin.x + r.size.width);
        CGFloat maxy = fmax(s->bounds.origin.y + s->bounds.size.height, r.origin.y + r.size.height);
        s->bounds = (CGRect){ { minx, miny }, { maxx - minx, maxy - miny } };
    }
}
CG_EXPORT(CGSBoundingShapeAddRect);

void CGSBoundingShapeGetBounds(CGSBoundingShapeRef shape, CGRect *outBounds) {
    cg_stub_log("CGSBoundingShapeGetBounds", "shape=%p", (void *)shape);
    if (!outBounds) return;
    if (cg_obj_is_kind(shape, CG_OBJ_BOUNDING_SHAPE)) {
        *outBounds = ((const CGSBoundingShapeImpl *)shape)->bounds;
    } else {
        *outBounds = (CGRect){ { 0, 0 }, { 0, 0 } };
    }
}
CG_EXPORT(CGSBoundingShapeGetBounds);

void CGSBoundingShapeRelease(CGSBoundingShapeRef shape) {
    cg_stub_log("CGSBoundingShapeRelease", "shape=%p", (void *)shape);
    cg_obj_release(shape);
}
CG_EXPORT(CGSBoundingShapeRelease);

CGError CGSConnectionGetPID(CGSConnectionID cid, pid_t *outPid) {
    cg_stub_log("CGSConnectionGetPID", "cid=%u", cid);
    if (!outPid) return kCGErrorIllegalArgument;
    *outPid = getpid();
    return kCGErrorSuccess;
}
CG_EXPORT(CGSConnectionGetPID);

CGColorSpaceRef CGSCopyDisplayColorSpace(CGDirectDisplayID display) {
    cg_stub_log("CGSCopyDisplayColorSpace", "display=%u", display);
    return CGAdditionsColorSpaceCreateNamed("kCGColorSpaceSRGB");
}
CG_EXPORT(CGSCopyDisplayColorSpace);

CFArrayRef CGSCopyManagedDisplays(CGSConnectionID cid) {
    cg_stub_log("CGSCopyManagedDisplays", "cid=%u", cid);
    CFStringRef main_uuid = cg_bridge_string_create("00000001-0000-0000-0000-000000000001");
    const void *items[1] = { main_uuid };
    return cg_bridge_array_create(items, 1);
}
CG_EXPORT(CGSCopyManagedDisplays);

CFArrayRef CGSCopySpaces(CGSConnectionID cid, uint32_t mask) {
    cg_stub_log("CGSCopySpaces", "cid=%u mask=0x%x", cid, mask);
    const void *items[32];
    size_t n = 0;
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 32; ++i) {
        if (g_spaces[i].active) {
            items[n++] = (const void *)(uintptr_t)g_spaces[i].space_id;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return cg_bridge_array_create(items, n);
}
CG_EXPORT(CGSCopySpaces);

int32_t CGSCurrentCursorSeed(void) {
    cg_stub_log("CGSCurrentCursorSeed", "");
    pthread_mutex_lock(&g_cgs_mu);
    int32_t s = g_cursor_seed;
    pthread_mutex_unlock(&g_cgs_mu);
    return s;
}
CG_EXPORT(CGSCurrentCursorSeed);

CGPoint CGSCurrentInputPointerPosition(void) {
    cg_stub_log("CGSCurrentInputPointerPosition", "");
    pthread_mutex_lock(&g_cgs_mu);
    CGPoint p = g_cursor_pos;
    pthread_mutex_unlock(&g_cgs_mu);
    return p;
}
CG_EXPORT(CGSCurrentInputPointerPosition);

CFStringRef CGSCursorNameForSystemCursor(uint32_t cursorType) {
    cg_stub_log("CGSCursorNameForSystemCursor", "type=%u", cursorType);
    const char *name = "arrow";
    switch (cursorType) {
    case 0: name = "arrow"; break;
    case 1: name = "IBeam"; break;
    case 2: name = "crosshair"; break;
    case 3: name = "closedHand"; break;
    case 4: name = "openHand"; break;
    case 5: name = "pointingHand"; break;
    default: name = "arrow"; break;
    }
    return cg_bridge_string_create(name);
}
CG_EXPORT(CGSCursorNameForSystemCursor);

bool CGSEventAppUnresponsiveStatus(CGSConnectionID cid, const void *psn) {
    (void)psn;
    cg_stub_log("CGSEventAppUnresponsiveStatus", "cid=%u", cid);
    return false;
}
CG_EXPORT(CGSEventAppUnresponsiveStatus);

CFMachPortRef CGSEventTapCreate(
    CGSConnectionID cid, uint32_t place, uint32_t options,
    uint64_t eventsOfInterest, void *callback, void *userInfo)
{
    (void)cid; (void)place; (void)options;
    cg_stub_log("CGSEventTapCreate", "cid=%u events=0x%llx",
                cid, (unsigned long long)eventsOfInterest);
    CGSEventTapImpl *tap = (CGSEventTapImpl *)cg_obj_alloc(
        sizeof(CGSEventTapImpl), CG_OBJ_EVENT_TAP, NULL);
    if (!tap) return NULL;
    tap->enabled = true;
    tap->timeout_sec = 5.0;
    tap->events_mask = eventsOfInterest;
    tap->callback = callback;
    tap->user_info = userInfo;
    return (CFMachPortRef)tap;
}
CG_EXPORT(CGSEventTapCreate);

void CGSSetEventTapTimeout(CFMachPortRef tap, double timeoutSeconds) {
    cg_stub_log("CGSSetEventTapTimeout", "tap=%p timeout=%g", (void *)tap, timeoutSeconds);
    if (cg_obj_is_kind(tap, CG_OBJ_EVENT_TAP)) {
        ((CGSEventTapImpl *)tap)->timeout_sec = timeoutSeconds;
    }
}
CG_EXPORT(CGSSetEventTapTimeout);

CGError CGSFindWindowAndOwner(
    CGSConnectionID cid, CGWindowID startWid, int32_t dir, int32_t options,
    const CGPoint *pt, CGPoint *outWindowPt, CGWindowID *outWid, CGSConnectionID *outOwnerCid)
{
    (void)startWid; (void)dir; (void)options;
    cg_stub_log("CGSFindWindowAndOwner", "cid=%u pt=%p", cid, (const void *)pt);
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    CGSWindowEntry *hit = &g_windows[0];
    if (pt) {
        for (size_t i = 0; i < 64; ++i) {
            if (!g_windows[i].active) continue;
            CGRect b = g_windows[i].bounds;
            if (pt->x >= b.origin.x && pt->x <= b.origin.x + b.size.width &&
                pt->y >= b.origin.y && pt->y <= b.origin.y + b.size.height) {
                hit = &g_windows[i];
                break;
            }
        }
    }
    if (outWid) *outWid = hit->wid;
    if (outOwnerCid) *outOwnerCid = hit->owner_cid;
    if (outWindowPt && pt) {
        outWindowPt->x = pt->x - hit->bounds.origin.x;
        outWindowPt->y = pt->y - hit->bounds.origin.y;
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSFindWindowAndOwner);

CGError CGSForceShowCursor(CGSConnectionID cid) {
    cg_stub_log("CGSForceShowCursor", "cid=%u", cid);
    pthread_mutex_lock(&g_cgs_mu);
    g_cursor_visible = 1;
    g_cursor_seed++;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSForceShowCursor);

CGError CGSHideCursor(CGSConnectionID cid) {
    cg_stub_log("CGSHideCursor", "cid=%u", cid);
    pthread_mutex_lock(&g_cgs_mu);
    g_cursor_visible = 0;
    g_cursor_seed++;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSHideCursor);

CGError CGSGetCurrentCursorLocation(CGSConnectionID cid, CGPoint *outPt) {
    cg_stub_log("CGSGetCurrentCursorLocation", "cid=%u", cid);
    if (!outPt) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    *outPt = g_cursor_pos;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetCurrentCursorLocation);

CGError CGSGetCurrentDisplayMode(CGDirectDisplayID display, int32_t *modeNum) {
    cg_stub_log("CGSGetCurrentDisplayMode", "display=%u", display);
    if (!modeNum) return kCGErrorIllegalArgument;
    *modeNum = 1;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetCurrentDisplayMode);

CGError CGSGetDisplayModeDescriptionOfLength(
    CGDirectDisplayID display, int32_t index, void *modeDesc, int32_t length)
{
    cg_stub_log("CGSGetDisplayModeDescriptionOfLength", "display=%u idx=%d len=%d",
                display, index, length);
    if (!modeDesc || length <= 0) return kCGErrorIllegalArgument;
    memset(modeDesc, 0, (size_t)length);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetDisplayModeDescriptionOfLength);

CGError CGSGetCursorScale(CGSConnectionID cid, CGFloat *outScale) {
    cg_stub_log("CGSGetCursorScale", "cid=%u", cid);
    if (!outScale) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    *outScale = g_cursor_scale;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetCursorScale);

CGError CGSSetCursorScale(CGSConnectionID cid, CGFloat scale) {
    cg_stub_log("CGSSetCursorScale", "cid=%u scale=%g", cid, scale);
    if (scale <= 0.0) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    g_cursor_scale = scale;
    g_cursor_seed++;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetCursorScale);

CGError CGSGetDisplayBounds(CGDirectDisplayID display, CGRect *outRect) {
    cg_stub_log("CGSGetDisplayBounds", "display=%u", display);
    if (!outRect) return kCGErrorIllegalArgument;
    *outRect = cg_default_display_rect();
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetDisplayBounds);

CGError CGSGetEventPort(CGSConnectionID cid, uint32_t *outPort) {
    cg_stub_log("CGSGetEventPort", "cid=%u", cid);
    if (!outPort) return kCGErrorIllegalArgument;
    *outPort = 0x1103U;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetEventPort);

CGError CGSGetGlobalHotKeyOperatingMode(CGSConnectionID cid, uint32_t *outMode) {
    cg_stub_log("CGSGetGlobalHotKeyOperatingMode", "cid=%u", cid);
    if (!outMode) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    *outMode = g_global_hotkey_mode;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetGlobalHotKeyOperatingMode);

CGError CGSSetGlobalHotKeyOperatingMode(CGSConnectionID cid, uint32_t mode) {
    cg_stub_log("CGSSetGlobalHotKeyOperatingMode", "cid=%u mode=%u", cid, mode);
    pthread_mutex_lock(&g_cgs_mu);
    g_global_hotkey_mode = mode;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetGlobalHotKeyOperatingMode);

void CGSGetKeys(uint8_t keyMap[16]) {
    cg_stub_log("CGSGetKeys", "");
    if (keyMap) memset(keyMap, 0, 16);
}
CG_EXPORT(CGSGetKeys);

CGError CGSGetMagicZoomWindowID(CGSConnectionID cid, CGWindowID *outWid) {
    cg_stub_log("CGSGetMagicZoomWindowID", "cid=%u", cid);
    if (!outWid) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    *outWid = g_magic_zoom_wid;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetMagicZoomWindowID);

CGError CGSSetMagicZoom(CGSConnectionID cid, CGWindowID wid, bool enabled, CGRect rect) {
    (void)rect;
    cg_stub_log("CGSSetMagicZoom", "cid=%u wid=%u enabled=%d", cid, wid, (int)enabled);
    pthread_mutex_lock(&g_cgs_mu);
    g_magic_zoom_wid = enabled ? wid : 0;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetMagicZoom);

uint64_t CGSGetPerformanceTotalUpdateCount(CGSConnectionID cid) {
    cg_stub_log("CGSGetPerformanceTotalUpdateCount", "cid=%u", cid);
    pthread_mutex_lock(&g_cgs_mu);
    uint64_t n = ++g_perf_update_count;
    pthread_mutex_unlock(&g_cgs_mu);
    return n;
}
CG_EXPORT(CGSGetPerformanceTotalUpdateCount);

CGError CGSRegisterCursorWithImages(
    CGSConnectionID cid, const char *name, bool setGlobally, bool instantly,
    CGSize size, CGPoint hotSpot, size_t frameCount, CGFloat frameDuration,
    CFArrayRef images, int32_t *outSeed)
{
    (void)cid; (void)setGlobally; (void)instantly; (void)images;
    cg_stub_log("CGSRegisterCursorWithImages", "name=%s frames=%zu", name ? name : "(null)", frameCount);
    if (!name || !name[0]) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSCursorEntry *slot = NULL;
    for (size_t i = 0; i < 32; ++i) {
        if (g_cursors[i].active && strcmp(g_cursors[i].name, name) == 0) {
            slot = &g_cursors[i];
            break;
        }
        if (!slot && !g_cursors[i].active) slot = &g_cursors[i];
    }
    int32_t seed = ++g_cursor_seed;
    if (slot) {
        slot->active = true;
        snprintf(slot->name, sizeof(slot->name), "%s", name);
        slot->size = size;
        slot->hot_spot = hotSpot;
        slot->frame_count = frameCount ? frameCount : 1;
        slot->frame_duration = frameDuration;
        slot->seed = seed;
    }
    if (outSeed) *outSeed = seed;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRegisterCursorWithImages);

CGError CGSCopyRegisteredCursorImages(
    CGSConnectionID cid, const char *name, CGSize *size, CGPoint *hotSpot,
    size_t *frameCount, CGFloat *frameDuration, CFArrayRef *images)
{
    (void)cid;
    cg_stub_log("CGSCopyRegisteredCursorImages", "name=%s", name ? name : "(null)");
    if (!name) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 32; ++i) {
        if (g_cursors[i].active && strcmp(g_cursors[i].name, name) == 0) {
            if (size) *size = g_cursors[i].size;
            if (hotSpot) *hotSpot = g_cursors[i].hot_spot;
            if (frameCount) *frameCount = g_cursors[i].frame_count;
            if (frameDuration) *frameDuration = g_cursors[i].frame_duration;
            pthread_mutex_unlock(&g_cgs_mu);
            if (images) {
                CGImageRef im = cg_image_create_rgba8(16, 16, NULL);
                const void *arr[1] = { im };
                *images = cg_bridge_array_create(arr, 1);
            }
            return kCGErrorSuccess;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorNoneAvailable;
}
CG_EXPORT(CGSCopyRegisteredCursorImages);

CGError CGSGetRegisteredCursorDataSize(CGSConnectionID cid, const char *name, size_t *outSize) {
    (void)cid;
    cg_stub_log("CGSGetRegisteredCursorDataSize", "name=%s", name ? name : "(null)");
    if (!outSize || !name) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 32; ++i) {
        if (g_cursors[i].active && strcmp(g_cursors[i].name, name) == 0) {
            size_t w = (size_t)fmax(1.0, g_cursors[i].size.width);
            size_t h = (size_t)fmax(1.0, g_cursors[i].size.height);
            *outSize = w * h * 4 * g_cursors[i].frame_count;
            pthread_mutex_unlock(&g_cgs_mu);
            return kCGErrorSuccess;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    *outSize = 16 * 16 * 4;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetRegisteredCursorDataSize);

CGError CGSSetRegisteredCursor(CGSConnectionID cid, const char *name, int32_t *outSeed) {
    (void)cid;
    cg_stub_log("CGSSetRegisteredCursor", "name=%s", name ? name : "(null)");
    pthread_mutex_lock(&g_cgs_mu);
    int32_t s = ++g_cursor_seed;
    if (outSeed) *outSeed = s;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetRegisteredCursor);

CGError CGSRemoveRegisteredCursor(CGSConnectionID cid, const char *name) {
    (void)cid;
    cg_stub_log("CGSRemoveRegisteredCursor", "name=%s", name ? name : "(null)");
    if (!name) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 32; ++i) {
        if (g_cursors[i].active && strcmp(g_cursors[i].name, name) == 0) {
            g_cursors[i].active = false;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRemoveRegisteredCursor);

CGError CGSSetSystemDefinedCursorWithSeed(
    CGSConnectionID cid, uint32_t cursorType, int32_t *outSeed)
{
    cg_stub_log("CGSSetSystemDefinedCursorWithSeed", "cid=%u type=%u", cid, cursorType);
    pthread_mutex_lock(&g_cgs_mu);
    int32_t s = ++g_cursor_seed;
    if (outSeed) *outSeed = s;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetSystemDefinedCursorWithSeed);

CGError CGSSetDockCursorOverride(CGSConnectionID cid, bool enabled) {
    cg_stub_log("CGSSetDockCursorOverride", "cid=%u enabled=%d", cid, (int)enabled);
    pthread_mutex_lock(&g_cgs_mu);
    g_dock_cursor_override = enabled;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetDockCursorOverride);

/* Window Bounds / Owner / Transform / Alpha */
CGError CGSGetWindowBounds(CGSConnectionID cid, CGWindowID wid, CGRect *outBounds) {
    cg_stub_log("CGSGetWindowBounds", "cid=%u wid=%u", cid, wid);
    if (!outBounds) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    *outBounds = w->bounds;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetWindowBounds);

CGError CGSGetScreenRectForWindow(CGSConnectionID cid, CGWindowID wid, CGRect *outRect) {
    cg_stub_log("CGSGetScreenRectForWindow", "cid=%u wid=%u", cid, wid);
    return CGSGetWindowBounds(cid, wid, outRect);
}
CG_EXPORT(CGSGetScreenRectForWindow);

CGError CGSGetWindowOwner(CGSConnectionID cid, CGWindowID wid, CGSConnectionID *outOwner) {
    cg_stub_log("CGSGetWindowOwner", "cid=%u wid=%u", cid, wid);
    if (!outOwner) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    *outOwner = w->owner_cid;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetWindowOwner);

CGError CGSGetWindowTransformAtPlacement(
    CGSConnectionID cid, CGWindowID wid, CGAffineTransform *outTransform)
{
    cg_stub_log("CGSGetWindowTransformAtPlacement", "cid=%u wid=%u", cid, wid);
    if (!outTransform) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    *outTransform = w->transform;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetWindowTransformAtPlacement);

CGError CGSSetWindowTransformAtPlacement(
    CGSConnectionID cid, CGWindowID wid, CGAffineTransform transform)
{
    cg_stub_log("CGSSetWindowTransformAtPlacement", "cid=%u wid=%u", cid, wid);
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    w->transform = transform;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetWindowTransformAtPlacement);

CGError CGSSetWindowAlpha(CGSConnectionID cid, CGWindowID wid, float alpha) {
    cg_stub_log("CGSSetWindowAlpha", "cid=%u wid=%u alpha=%g", cid, wid, alpha);
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    w->alpha = alpha;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetWindowAlpha);

CGError CGSRequestNotificationsForWindows(
    CGSConnectionID cid, const CGWindowID *windowList, int32_t count)
{
    (void)windowList;
    cg_stub_log("CGSRequestNotificationsForWindows", "cid=%u count=%d", cid, count);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRequestNotificationsForWindows);

/* HotKeys */
CGError CGSSetHotKeyWithExclusion(
    CGSConnectionID cid, int32_t uid, uint16_t options, uint16_t key,
    uint64_t modifierFlags, int32_t exclusion)
{
    (void)cid; (void)exclusion;
    cg_stub_log("CGSSetHotKeyWithExclusion", "uid=%d key=%u mods=0x%llx",
                uid, key, (unsigned long long)modifierFlags);
    pthread_mutex_lock(&g_cgs_mu);
    CGSHotKeyEntry *slot = NULL;
    for (size_t i = 0; i < 64; ++i) {
        if (g_hotkeys[i].active && g_hotkeys[i].uid == uid) { slot = &g_hotkeys[i]; break; }
        if (!slot && !g_hotkeys[i].active) slot = &g_hotkeys[i];
    }
    if (slot) {
        slot->active = true;
        slot->enabled = true;
        slot->uid = uid;
        slot->options = options;
        slot->key_code = key;
        slot->modifiers = modifierFlags;
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetHotKeyWithExclusion);

CGError CGSSetHotKeyEnabled(CGSConnectionID cid, int32_t uid, bool enabled) {
    (void)cid;
    cg_stub_log("CGSSetHotKeyEnabled", "uid=%d enabled=%d", uid, (int)enabled);
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 64; ++i) {
        if (g_hotkeys[i].active && g_hotkeys[i].uid == uid) {
            g_hotkeys[i].enabled = enabled;
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetHotKeyEnabled);

bool CGSIsHotKeyEnabled(CGSConnectionID cid, int32_t uid) {
    (void)cid;
    cg_stub_log("CGSIsHotKeyEnabled", "uid=%d", uid);
    bool en = false;
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 64; ++i) {
        if (g_hotkeys[i].active && g_hotkeys[i].uid == uid) {
            en = g_hotkeys[i].enabled;
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return en;
}
CG_EXPORT(CGSIsHotKeyEnabled);

CGError CGSRemoveHotKey(CGSConnectionID cid, int32_t uid) {
    (void)cid;
    cg_stub_log("CGSRemoveHotKey", "uid=%d", uid);
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 0; i < 64; ++i) {
        if (g_hotkeys[i].active && g_hotkeys[i].uid == uid) {
            g_hotkeys[i].active = false;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRemoveHotKey);

CGError CGSGetSymbolicHotKeyValue(
    int32_t hotKey, uint16_t *outKeyEquivalent, uint16_t *outVirtualKeyCode, uint32_t *outModifiers)
{
    cg_stub_log("CGSGetSymbolicHotKeyValue", "hotKey=%d", hotKey);
    if (outKeyEquivalent) *outKeyEquivalent = 0xFFFFU;
    if (outVirtualKeyCode) *outVirtualKeyCode = 49U; /* Space */
    if (outModifiers) *outModifiers = 0x100000U;     /* Command */
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetSymbolicHotKeyValue);

bool CGSIsSymbolicHotKeyEnabled(int32_t hotKey) {
    cg_stub_log("CGSIsSymbolicHotKeyEnabled", "hotKey=%d", hotKey);
    return false;
}
CG_EXPORT(CGSIsSymbolicHotKeyEnabled);

/* Zoom, Capture, Spaces, Filters, Regions, Session */
CGError CGSGetZoomParameters(
    CGSConnectionID cid, CGRect *outRect, CGFloat *outFactor, uint32_t *outSmooth)
{
    cg_stub_log("CGSGetZoomParameters", "cid=%u", cid);
    pthread_mutex_lock(&g_cgs_mu);
    if (outRect) *outRect = g_zoom_rect;
    if (outFactor) *outFactor = g_zoom_factor;
    if (outSmooth) *outSmooth = g_zoom_smooth;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetZoomParameters);

CGError CGSSetZoomParameters(
    CGSConnectionID cid, const CGRect *rect, CGFloat factor, uint32_t smooth)
{
    cg_stub_log("CGSSetZoomParameters", "cid=%u factor=%g", cid, factor);
    pthread_mutex_lock(&g_cgs_mu);
    if (rect) g_zoom_rect = *rect;
    g_zoom_factor = factor > 0.0 ? factor : 1.0;
    g_zoom_smooth = smooth;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetZoomParameters);

CFArrayRef CGSHWCaptureDesktop(CGSConnectionID cid, CGDirectDisplayID display, uint32_t options) {
    (void)cid; (void)options;
    cg_stub_log("CGSHWCaptureDesktop", "display=%u", display);
    CGImageRef shot = CGDisplayCreateImage(display);
    const void *items[1] = { shot };
    return cg_bridge_array_create(items, shot ? 1 : 0);
}
CG_EXPORT(CGSHWCaptureDesktop);

bool CGSInputButtonState(uint32_t button) {
    cg_stub_log("CGSInputButtonState", "button=%u", button);
    return false;
}
CG_EXPORT(CGSInputButtonState);

bool CGSIsScreenWatcherPresent(void) {
    cg_stub_log("CGSIsScreenWatcherPresent", "");
    return false;
}
CG_EXPORT(CGSIsScreenWatcherPresent);

CGSSpaceID CGSManagedDisplayGetCurrentSpace(CGSConnectionID cid, CFStringRef displayUUID) {
    (void)displayUUID;
    cg_stub_log("CGSManagedDisplayGetCurrentSpace", "cid=%u", cid);
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    CGSSpaceID id = g_spaces[0].space_id;
    pthread_mutex_unlock(&g_cgs_mu);
    return id;
}
CG_EXPORT(CGSManagedDisplayGetCurrentSpace);

CGSSpaceID CGSSpaceCreate(CGSConnectionID cid, int32_t options, CFDictionaryRef props) {
    (void)props;
    cg_stub_log("CGSSpaceCreate", "cid=%u options=%d", cid, options);
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    CGSSpaceID sid = g_next_space_id++;
    for (size_t i = 0; i < 32; ++i) {
        if (!g_spaces[i].active) {
            g_spaces[i].active = true;
            g_spaces[i].visible = true;
            g_spaces[i].space_id = sid;
            g_spaces[i].options = options;
            g_spaces[i].abs_level = 0;
            snprintf(g_spaces[i].name, sizeof(g_spaces[i].name), "Space %llu", (unsigned long long)sid);
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return sid;
}
CG_EXPORT(CGSSpaceCreate);

void CGSSpaceDestroy(CGSConnectionID cid, CGSSpaceID spaceId) {
    cg_stub_log("CGSSpaceDestroy", "cid=%u space=%llu", cid, (unsigned long long)spaceId);
    pthread_mutex_lock(&g_cgs_mu);
    for (size_t i = 1; i < 32; ++i) { /* keep primary space 0 */
        if (g_spaces[i].active && g_spaces[i].space_id == spaceId) {
            g_spaces[i].active = false;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
}
CG_EXPORT(CGSSpaceDestroy);

CFStringRef CGSSpaceCopyName(CGSConnectionID cid, CGSSpaceID spaceId) {
    cg_stub_log("CGSSpaceCopyName", "cid=%u space=%llu", cid, (unsigned long long)spaceId);
    char buf[64] = "Desktop 1";
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 32; ++i) {
        if (g_spaces[i].active && g_spaces[i].space_id == spaceId) {
            snprintf(buf, sizeof(buf), "%s", g_spaces[i].name);
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return cg_bridge_string_create(buf);
}
CG_EXPORT(CGSSpaceCopyName);

int32_t CGSSpaceGetAbsoluteLevel(CGSConnectionID cid, CGSSpaceID spaceId) {
    cg_stub_log("CGSSpaceGetAbsoluteLevel", "cid=%u space=%llu", cid, (unsigned long long)spaceId);
    int32_t lvl = 0;
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 32; ++i) {
        if (g_spaces[i].active && g_spaces[i].space_id == spaceId) {
            lvl = g_spaces[i].abs_level;
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return lvl;
}
CG_EXPORT(CGSSpaceGetAbsoluteLevel);

void CGSSpaceSetAbsoluteLevel(CGSConnectionID cid, CGSSpaceID spaceId, int32_t level) {
    cg_stub_log("CGSSpaceSetAbsoluteLevel", "cid=%u space=%llu level=%d",
                cid, (unsigned long long)spaceId, level);
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 32; ++i) {
        if (g_spaces[i].active && g_spaces[i].space_id == spaceId) {
            g_spaces[i].abs_level = level;
            break;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
}
CG_EXPORT(CGSSpaceSetAbsoluteLevel);

CGError CGSShowSpaces(CGSConnectionID cid, CFArrayRef spaces) {
    (void)spaces;
    cg_stub_log("CGSShowSpaces", "cid=%u", cid);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSShowSpaces);

CGError CGSHideSpaces(CGSConnectionID cid, CFArrayRef spaces) {
    (void)spaces;
    cg_stub_log("CGSHideSpaces", "cid=%u", cid);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSHideSpaces);

CGError CGSNewCIFilterByName(CGSConnectionID cid, CFStringRef filterName, void **outFilter) {
    (void)filterName;
    cg_stub_log("CGSNewCIFilterByName", "cid=%u", cid);
    if (!outFilter) return kCGErrorIllegalArgument;
    *outFilter = cg_obj_alloc(sizeof(CGObjectHeader) + 16, CG_OBJ_CIFILTER, NULL);
    return *outFilter ? kCGErrorSuccess : kCGErrorFailure;
}
CG_EXPORT(CGSNewCIFilterByName);

CGError CGSReleaseCIFilter(CGSConnectionID cid, void *filter) {
    cg_stub_log("CGSReleaseCIFilter", "cid=%u filter=%p", cid, filter);
    cg_obj_release(filter);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSReleaseCIFilter);

CGRegionEnumeratorRef CGSRegionEnumerator(CGRegionRef region) {
    cg_stub_log("CGSRegionEnumerator", "region=%p", (void *)region);
    return CGRegionEnumeratorCreate(region, 0);
}
CG_EXPORT(CGSRegionEnumerator);

CGRect *CGSNextRect(CGRegionEnumeratorRef enumerator) {
    cg_stub_log("CGSNextRect", "enum=%p", (void *)enumerator);
    return (CGRect *)CGRegionEnumeratorGetNextRect(enumerator);
}
CG_EXPORT(CGSNextRect);

void CGSReleaseRegion(CGRegionRef region) {
    cg_stub_log("CGSReleaseRegion", "region=%p", (void *)region);
    CGRegionRelease(region);
}
CG_EXPORT(CGSReleaseRegion);

CGError CGSXorRegion(CGRegionRef r1, CGRegionRef r2, CGRegionRef *outRegion) {
    cg_stub_log("CGSXorRegion", "r1=%p r2=%p", (void *)r1, (void *)r2);
    if (!outRegion) return kCGErrorIllegalArgument;
    *outRegion = CGRegionCreateUnionWithRegion(r1, r2);
    return *outRegion ? kCGErrorSuccess : kCGErrorFailure;
}
CG_EXPORT(CGSXorRegion);

CGError CGSRegisterUpdateInformationHandler(CGSConnectionID cid, void *handler, void *userInfo) {
    (void)userInfo;
    cg_stub_log("CGSRegisterUpdateInformationHandler", "cid=%u handler=%p", cid, handler);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSRegisterUpdateInformationHandler);

CGError CGSUnregisterUpdateInformationHandler(CGSConnectionID cid, void *handler, void *userInfo) {
    (void)userInfo;
    cg_stub_log("CGSUnregisterUpdateInformationHandler", "cid=%u handler=%p", cid, handler);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSUnregisterUpdateInformationHandler);

CFDictionaryRef CGSSessionCopyCurrentSessionProperties(void) {
    cg_stub_log("CGSSessionCopyCurrentSessionProperties", "");
    const char *keys[2] = { "kCGSSessionOnConsoleKey", "kCGSSessionUserIDKey" };
    const void *vals[2] = { (const void *)1, (const void *)501 };
    return cg_bridge_dict_create_simple(keys, vals, 2);
}
CG_EXPORT(CGSSessionCopyCurrentSessionProperties);

CGError CGSSetConnectionProperty(
    CGSConnectionID cid, CGSConnectionID targetCid, CFStringRef key, CFTypeRef value)
{
    (void)key; (void)value;
    cg_stub_log("CGSSetConnectionProperty", "cid=%u target=%u", cid, targetCid);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetConnectionProperty);

CGError CPSGetKeyFocusProcess(void *outPsn) {
    cg_stub_log("CPSGetKeyFocusProcess", "outPsn=%p", outPsn);
    if (!outPsn) return kCGErrorIllegalArgument;
    /* ProcessSerialNumber { uint32_t highLongOfPSN = 0, lowLongOfPSN = 2 (kCurrentProcess) } */
    uint32_t *psn = (uint32_t *)outPsn;
    psn[0] = 0U;
    psn[1] = 2U;
    return kCGErrorSuccess;
}
CG_EXPORT(CPSGetKeyFocusProcess);

/* ============================================================================
 * 4. Swift CoreGraphics Overlay Functions & Protocol Conformances (11 Symbols)
 * ============================================================================ */

/* 1. static CGColor.clear: CGColor */
CGColorRef cg_swift_CGColor_clear(void) {
    cg_stub_log("Swift:CGColor.clear", "");
    return cg_color_clear_singleton();
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGColor_clear,
    "$sSo10CGColorRefa12CoreGraphicsE5clearABvgZ",
    "_$sSo10CGColorRefa12CoreGraphicsE5clearABvgZ");

/* 2. CGContext.draw(_:in:by:options:) -> Bool */
bool cg_swift_CGContext_draw_tone_mapped(
    CGImageRef image, CGFloat x, CGFloat y, CGFloat w, CGFloat h,
    uint32_t toneMapping, CFDictionaryRef options, CGContextRef self_ctx)
{
    (void)options;
    cg_stub_log("Swift:CGContext.draw(toneMapping)", "ctx=%p img=%p rect=(%g,%g,%g,%g) tm=%u",
                (void *)self_ctx, (void *)image, x, y, w, h, toneMapping);
    return (self_ctx != NULL && image != NULL);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGContext_draw_tone_mapped,
    "$sSo12CGContextRefa12CoreGraphicsE4draw_2in2by7optionsSbSo07CGImageB0a_So6CGRectVSo13CGToneMappingVSo012CFDictionaryB0aSgtF",
    "_$sSo12CGContextRefa12CoreGraphicsE4draw_2in2by7optionsSbSo07CGImageB0a_So6CGRectVSo13CGToneMappingVSo012CFDictionaryB0aSgtF");

/* 3. CGContext.draw(_:in:byTiling:) */
void cg_swift_CGContext_draw_by_tiling(
    CGImageRef image, CGFloat x, CGFloat y, CGFloat w, CGFloat h,
    bool byTiling, CGContextRef self_ctx)
{
    cg_stub_log("Swift:CGContext.draw(byTiling)", "ctx=%p img=%p rect=(%g,%g,%g,%g) tile=%d",
                (void *)self_ctx, (void *)image, x, y, w, h, (int)byTiling);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGContext_draw_by_tiling,
    "$sSo12CGContextRefa12CoreGraphicsE4draw_2in8byTilingySo07CGImageB0a_So6CGRectVSbtF",
    "_$sSo12CGContextRefa12CoreGraphicsE4draw_2in8byTilingySo07CGImageB0a_So6CGRectVSbtF");

/* 4. CGContext.addArc(center:radius:startAngle:endAngle:clockwise:) */
void cg_swift_CGContext_addArc(
    CGFloat cx, CGFloat cy, CGFloat radius, CGFloat startAngle, CGFloat endAngle,
    bool clockwise, CGContextRef self_ctx)
{
    cg_stub_log("Swift:CGContext.addArc", "ctx=%p center=(%g,%g) r=%g [%g..%g] cw=%d",
                (void *)self_ctx, cx, cy, radius, startAngle, endAngle, (int)clockwise);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGContext_addArc,
    "$sSo12CGContextRefa12CoreGraphicsE6addArc6center6radius10startAngle03endJ09clockwiseySo7CGPointV_AC7CGFloatVA2MSbtF",
    "_$sSo12CGContextRefa12CoreGraphicsE6addArc6center6radius10startAngle03endJ09clockwiseySo7CGPointV_AC7CGFloatVA2MSbtF");

/* 5. CGMutablePath.addEllipse(in:transform:) */
void cg_swift_CGMutablePath_addEllipse(
    CGRect rect, CGAffineTransform transform, CGMutablePathRef self_path)
{
    cg_stub_log("Swift:CGMutablePath.addEllipse", "path=%p", (void *)self_path);
    CGRect r = CGRectStandardize(rect);
    CGPathAddRoundedRect(self_path, &transform, r, r.size.width * 0.5, r.size.height * 0.5);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGMutablePath_addEllipse,
    "$sSo16CGMutablePathRefa12CoreGraphicsE10addEllipse2in9transformySo6CGRectV_So17CGAffineTransformVtF",
    "_$sSo16CGMutablePathRefa12CoreGraphicsE10addEllipse2in9transformySo6CGRectV_So17CGAffineTransformVtF");

static void cg_append_arc_polyline(
    CGMutablePathRef path, CGPoint center, CGFloat radius,
    CGFloat a0, CGFloat a1, const CGAffineTransform *xf)
{
    CGPathImpl *p = cg_path_get_or_wrap(path);
    if (!p) return;
    const int segs = 8;
    for (int i = 0; i <= segs; ++i) {
        CGFloat t = (CGFloat)i / (CGFloat)segs;
        CGFloat ang = a0 + (a1 - a0) * t;
        CGPoint pt = { center.x + radius * cos(ang), center.y + radius * sin(ang) };
        if (xf) pt = CGPointApplyAffineTransform(pt, *xf);
        cg_path_append_cmd(p, (i == 0 && !p->has_current) ? kCGPathElementMoveToPoint
                                                          : kCGPathElementAddLineToPoint,
                           &pt, 1);
    }
}

/* 6. CGMutablePath.addRelativeArc(center:radius:startAngle:delta:transform:) */
void cg_swift_CGMutablePath_addRelativeArc(
    CGPoint center, CGFloat radius, CGFloat startAngle, CGFloat delta,
    CGAffineTransform transform, CGMutablePathRef self_path)
{
    cg_stub_log("Swift:CGMutablePath.addRelativeArc", "path=%p r=%g", (void *)self_path, radius);
    cg_append_arc_polyline(self_path, center, radius, startAngle, startAngle + delta, &transform);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGMutablePath_addRelativeArc,
    "$sSo16CGMutablePathRefa12CoreGraphicsE14addRelativeArc6center6radius10startAngle5delta9transformySo7CGPointV_AC7CGFloatVA2MSo17CGAffineTransformVtF",
    "_$sSo16CGMutablePathRefa12CoreGraphicsE14addRelativeArc6center6radius10startAngle5delta9transformySo7CGPointV_AC7CGFloatVA2MSo17CGAffineTransformVtF");

/* 7. CGMutablePath.addArc(center:radius:startAngle:endAngle:clockwise:transform:) */
void cg_swift_CGMutablePath_addArc(
    CGPoint center, CGFloat radius, CGFloat startAngle, CGFloat endAngle,
    bool clockwise, CGAffineTransform transform, CGMutablePathRef self_path)
{
    (void)clockwise;
    cg_stub_log("Swift:CGMutablePath.addArc", "path=%p r=%g", (void *)self_path, radius);
    cg_append_arc_polyline(self_path, center, radius, startAngle, endAngle, &transform);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGMutablePath_addArc,
    "$sSo16CGMutablePathRefa12CoreGraphicsE6addArc6center6radius10startAngle03endK09clockwise9transformySo7CGPointV_AC7CGFloatVA2NSbSo17CGAffineTransformVtF",
    "_$sSo16CGMutablePathRefa12CoreGraphicsE6addArc6center6radius10startAngle03endK09clockwise9transformySo7CGPointV_AC7CGFloatVA2NSbSo17CGAffineTransformVtF");

/* 8. CGMutablePath.addRect(_:transform:) */
void cg_swift_CGMutablePath_addRect(
    CGRect rect, CGAffineTransform transform, CGMutablePathRef self_path)
{
    cg_stub_log("Swift:CGMutablePath.addRect", "path=%p", (void *)self_path);
    CGPathAddRoundedRect(self_path, &transform, rect, 0.0, 0.0);
}
CG_EXPORT_SWIFT_FUNC(
    cg_swift_CGMutablePath_addRect,
    "$sSo16CGMutablePathRefa12CoreGraphicsE7addRect_9transformySo6CGRectV_So17CGAffineTransformVtF",
    "_$sSo16CGMutablePathRefa12CoreGraphicsE7addRect_9transformySo6CGRectV_So17CGAffineTransformVtF");

/* 9..11. Swift TargetProtocolConformanceDescriptor tables (16-byte ABI layout) */
const int32_t cg_swift_mc_CGRect_Equatable[4] = { 0, 0, 0, 0 };
CG_EXPORT_SWIFT_DATA(
    cg_swift_mc_CGRect_Equatable,
    "$sSo6CGRectVSQ12CoreGraphicsMc",
    "_$sSo6CGRectVSQ12CoreGraphicsMc");

const int32_t cg_swift_mc_CGSize_Encodable[4] = { 0, 0, 0, 0 };
CG_EXPORT_SWIFT_DATA(
    cg_swift_mc_CGSize_Encodable,
    "$sSo6CGSizeVSE12CoreGraphicsMc",
    "_$sSo6CGSizeVSE12CoreGraphicsMc");

const int32_t cg_swift_mc_CGSize_Decodable[4] = { 0, 0, 0, 0 };
CG_EXPORT_SWIFT_DATA(
    cg_swift_mc_CGSize_Decodable,
    "$sSo6CGSizeVSe12CoreGraphicsMc",
    "_$sSo6CGSizeVSe12CoreGraphicsMc");

/* ============================================================================
 * 5. Phase 5 Extended Scope: TCC Access, WindowList & Display Queries (16 Syms)
 * ============================================================================ */

bool CGPreflightScreenCaptureAccess(void) {
    cg_stub_log("CGPreflightScreenCaptureAccess", "granted=true");
    return true;
}
CG_EXPORT(CGPreflightScreenCaptureAccess);

bool CGRequestScreenCaptureAccess(void) {
    cg_stub_log("CGRequestScreenCaptureAccess", "granted=true");
    return true;
}
CG_EXPORT(CGRequestScreenCaptureAccess);

bool CGPreflightListenEventAccess(void) {
    cg_stub_log("CGPreflightListenEventAccess", "granted=true");
    return true;
}
CG_EXPORT(CGPreflightListenEventAccess);

bool CGRequestListenEventAccess(void) {
    cg_stub_log("CGRequestListenEventAccess", "granted=true");
    return true;
}
CG_EXPORT(CGRequestListenEventAccess);

bool CGPreflightPostEventAccess(void) {
    cg_stub_log("CGPreflightPostEventAccess", "granted=true");
    return true;
}
CG_EXPORT(CGPreflightPostEventAccess);

bool CGRequestPostEventAccess(void) {
    cg_stub_log("CGRequestPostEventAccess", "granted=true");
    return true;
}
CG_EXPORT(CGRequestPostEventAccess);

CFArrayRef CGWindowListCopyWindowInfo(uint32_t option, CGWindowID relativeToWindow) {
    cg_stub_log("CGWindowListCopyWindowInfo", "option=0x%x relWid=%u", option, relativeToWindow);
    const void *dicts[64];
    size_t n = 0;
    pid_t self_pid = getpid();
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 64; ++i) {
        if (!g_windows[i].active) continue;
        const char *keys[4] = {
            "kCGWindowNumber",
            "kCGWindowOwnerPID",
            "kCGWindowLayer",
            "kCGWindowIsOnscreen"
        };
        const void *vals[4] = {
            (const void *)(uintptr_t)g_windows[i].wid,
            (const void *)(uintptr_t)self_pid,
            (const void *)0,
            (const void *)1
        };
        dicts[n++] = cg_bridge_dict_create_simple(keys, vals, 4);
    }
    pthread_mutex_unlock(&g_cgs_mu);
    return cg_bridge_array_create(dicts, n);
}
CG_EXPORT(CGWindowListCopyWindowInfo);

CFArrayRef CGWindowListCreateDescriptionFromArray(CFArrayRef windowArray) {
    cg_stub_log("CGWindowListCreateDescriptionFromArray", "arr=%p", (const void *)windowArray);
    if (!windowArray) return cg_bridge_array_create(NULL, 0);
    return CGWindowListCopyWindowInfo(0, 0);
}
CG_EXPORT(CGWindowListCreateDescriptionFromArray);

CGImageRef CGWindowListCreateImageFromArray(
    CGRect screenBounds, CFArrayRef windowArray, uint32_t imageOption)
{
    (void)windowArray;
    cg_stub_log("CGWindowListCreateImageFromArray", "option=0x%x", imageOption);
    CGRect b = CGRectStandardize(screenBounds);
    if (b.size.width <= 0.0 || b.size.height <= 0.0 || !isfinite(b.size.width)) {
        b = cg_default_display_rect();
    }
    return CGDisplayCreateImageForRect(1, b);
}
CG_EXPORT(CGWindowListCreateImageFromArray);

CGWindowID CGShieldingWindowID(CGDirectDisplayID display) {
    cg_stub_log("CGShieldingWindowID", "display=%u", display);
    return 0;
}
CG_EXPORT(CGShieldingWindowID);

double CGDisplayRotation(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayRotation", "display=%u", display);
    return 0.0;
}
CG_EXPORT(CGDisplayRotation);

uint32_t CGDisplayUnitNumber(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayUnitNumber", "display=%u", display);
    return display > 0 ? (display - 1U) : 0U;
}
CG_EXPORT(CGDisplayUnitNumber);

int CGDisplayIsActive(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayIsActive", "display=%u", display);
    return 1;
}
CG_EXPORT(CGDisplayIsActive);

int CGDisplayIsOnline(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayIsOnline", "display=%u", display);
    return 1;
}
CG_EXPORT(CGDisplayIsOnline);

int CGDisplayIsBuiltin(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayIsBuiltin", "display=%u", display);
    return (display <= 1U) ? 1 : 0;
}
CG_EXPORT(CGDisplayIsBuiltin);

int CGDisplayUsesOpenGLAcceleration(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayUsesOpenGLAcceleration", "display=%u", display);
    return 1;
}
CG_EXPORT(CGDisplayUsesOpenGLAcceleration);

/* ============================================================================
 * 6. Phase 7: CoreDeviceUtilities DisplayMode/UUID, ScrollWheel2 & CGS Windows
 * ============================================================================ */

typedef struct CGDisplayModeImpl {
    CGObjectHeader hdr;
    size_t         width;
    size_t         height;
    size_t         pixel_width;
    size_t         pixel_height;
    double         refresh_rate;
    uint32_t       io_flags;
    int32_t        io_mode_id;
} CGDisplayModeImpl;

typedef struct CGUUIDImpl {
    CGObjectHeader    hdr;
    CGDirectDisplayID display_id;
    uint8_t           uuid_bytes[16];
} CGUUIDImpl;

typedef struct CGScrollEventImpl {
    CGObjectHeader hdr;
    uint32_t       units;
    uint32_t       wheel_count;
    int32_t        wheels[3];
} CGScrollEventImpl;

CGDisplayModeRef CGAdditionsDisplayModeCreate(
    size_t width, size_t height, size_t pixelWidth, size_t pixelHeight, double refreshRate)
{
    CGDisplayModeImpl *m = (CGDisplayModeImpl *)cg_obj_alloc(
        sizeof(CGDisplayModeImpl), CG_OBJ_DISPLAY_MODE, NULL);
    if (!m) return NULL;
    m->width = width ? width : 1920;
    m->height = height ? height : 1080;
    m->pixel_width = pixelWidth ? pixelWidth : (m->width * 2);
    m->pixel_height = pixelHeight ? pixelHeight : (m->height * 2);
    m->refresh_rate = refreshRate > 0.0 ? refreshRate : 60.0;
    m->io_flags = 0x07U; /* kDisplayModeValidFlag | kDisplayModeSafeFlag | kDisplayModeDefaultFlag */
    m->io_mode_id = 1;
    return (CGDisplayModeRef)m;
}

int CGDisplayIsAsleep(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayIsAsleep", "display=%u", display);
    return 0;
}
CG_EXPORT(CGDisplayIsAsleep);

CFTypeID CGDisplayModeGetTypeID(void) {
    cg_stub_log("CGDisplayModeGetTypeID", "");
    return (CFTypeID)0x4347444DULL; /* 'CGDM' */
}
CG_EXPORT(CGDisplayModeGetTypeID);

size_t CGDisplayModeGetPixelHeight(CGDisplayModeRef mode) {
    cg_stub_log("CGDisplayModeGetPixelHeight", "mode=%p", (void *)mode);
    if (cg_obj_is_kind(mode, CG_OBJ_DISPLAY_MODE)) {
        return ((const CGDisplayModeImpl *)mode)->pixel_height;
    }
    return mode ? (size_t)lrint(cg_default_display_rect().size.height * 2.0) : 0;
}
CG_EXPORT(CGDisplayModeGetPixelHeight);

uint32_t CGDisplayModeGetIOFlags(CGDisplayModeRef mode) {
    cg_stub_log("CGDisplayModeGetIOFlags", "mode=%p", (void *)mode);
    if (cg_obj_is_kind(mode, CG_OBJ_DISPLAY_MODE)) {
        return ((const CGDisplayModeImpl *)mode)->io_flags;
    }
    return mode ? 0x07U : 0U;
}
CG_EXPORT(CGDisplayModeGetIOFlags);

int32_t CGDisplayModeGetIODisplayModeID(CGDisplayModeRef mode) {
    cg_stub_log("CGDisplayModeGetIODisplayModeID", "mode=%p", (void *)mode);
    if (cg_obj_is_kind(mode, CG_OBJ_DISPLAY_MODE)) {
        return ((const CGDisplayModeImpl *)mode)->io_mode_id;
    }
    return mode ? 1 : 0;
}
CG_EXPORT(CGDisplayModeGetIODisplayModeID);

bool CGDisplayModeIsUsableForDesktopGUI(CGDisplayModeRef mode) {
    cg_stub_log("CGDisplayModeIsUsableForDesktopGUI", "mode=%p", (void *)mode);
    return mode != NULL;
}
CG_EXPORT(CGDisplayModeIsUsableForDesktopGUI);

CFUUIDRef CGDisplayCreateUUIDFromDisplayID(CGDirectDisplayID display) {
    cg_stub_log("CGDisplayCreateUUIDFromDisplayID", "display=%u", display);
    CGUUIDImpl *u = (CGUUIDImpl *)cg_obj_alloc(sizeof(CGUUIDImpl), CG_OBJ_UUID, NULL);
    if (!u) return NULL;
    CGDirectDisplayID did = display ? display : 1U;
    u->display_id = did;
    memset(u->uuid_bytes, 0, sizeof(u->uuid_bytes));
    u->uuid_bytes[6] = 0x40; /* UUID v4 */
    u->uuid_bytes[8] = 0x80; /* RFC 4122 variant */
    u->uuid_bytes[12] = (uint8_t)((did >> 24) & 0xFFU);
    u->uuid_bytes[13] = (uint8_t)((did >> 16) & 0xFFU);
    u->uuid_bytes[14] = (uint8_t)((did >> 8) & 0xFFU);
    u->uuid_bytes[15] = (uint8_t)(did & 0xFFU);
    return (CFUUIDRef)u;
}
CG_EXPORT(CGDisplayCreateUUIDFromDisplayID);

CGDirectDisplayID CGDisplayGetDisplayIDFromUUID(CFUUIDRef uuid) {
    cg_stub_log("CGDisplayGetDisplayIDFromUUID", "uuid=%p", (const void *)uuid);
    if (!uuid) return 0U;
    if (cg_obj_is_kind(uuid, CG_OBJ_UUID)) {
        return ((const CGUUIDImpl *)uuid)->display_id;
    }
    return 1U;
}
CG_EXPORT(CGDisplayGetDisplayIDFromUUID);

CFUUIDRef CGSCopyDisplayUUID(CGDirectDisplayID display) {
    cg_stub_log("CGSCopyDisplayUUID", "display=%u", display);
    return CGDisplayCreateUUIDFromDisplayID(display);
}
CG_EXPORT(CGSCopyDisplayUUID);

CFDictionaryRef CGSCopyDisplayInfoDictionary(CGDirectDisplayID display) {
    cg_stub_log("CGSCopyDisplayInfoDictionary", "display=%u", display);
    CGRect r = cg_default_display_rect();
    const char *keys[4] = {
        "DisplayProductID",
        "DisplayVendorID",
        "PixelsWide",
        "PixelsHigh"
    };
    const void *vals[4] = {
        (const void *)0xA001,
        (const void *)0x0610, /* Apple */
        (const void *)(uintptr_t)lrint(r.size.width),
        (const void *)(uintptr_t)lrint(r.size.height)
    };
    return cg_bridge_dict_create_simple(keys, vals, 4);
}
CG_EXPORT(CGSCopyDisplayInfoDictionary);

CGEventRef CGEventCreateScrollWheelEvent2(
    void *source, uint32_t units, uint32_t wheelCount,
    int32_t wheel1, int32_t wheel2, int32_t wheel3)
{
    (void)source;
    cg_stub_log("CGEventCreateScrollWheelEvent2", "units=%u count=%u w=(%d,%d,%d)",
                units, wheelCount, wheel1, wheel2, wheel3);
    if (wheelCount == 0 || wheelCount > 3) return NULL;
    CGScrollEventImpl *ev = (CGScrollEventImpl *)cg_obj_alloc(
        sizeof(CGScrollEventImpl), CG_OBJ_EVENT, NULL);
    if (!ev) return NULL;
    ev->units = units;
    ev->wheel_count = wheelCount;
    ev->wheels[0] = wheel1;
    ev->wheels[1] = wheel2;
    ev->wheels[2] = wheel3;
    return (CGEventRef)ev;
}
CG_EXPORT(CGEventCreateScrollWheelEvent2);

CGError CGSGetNumberOfDisplays(uint32_t *outCount) {
    cg_stub_log("CGSGetNumberOfDisplays", "");
    if (!outCount) return kCGErrorIllegalArgument;
    *outCount = 1U;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetNumberOfDisplays);

CGError CGSGetActiveDisplayList(
    uint32_t maxDisplays, CGDirectDisplayID *outDisplays, uint32_t *outCount)
{
    cg_stub_log("CGSGetActiveDisplayList", "max=%u", maxDisplays);
    if (outCount) *outCount = 1U;
    if (outDisplays && maxDisplays >= 1U) {
        outDisplays[0] = 1U;
    }
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetActiveDisplayList);

CGError CGSGetWindowLevel(CGSConnectionID cid, CGWindowID wid, int32_t *outLevel) {
    cg_stub_log("CGSGetWindowLevel", "cid=%u wid=%u", cid, wid);
    if (!outLevel) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    *outLevel = w->level;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetWindowLevel);

CGError CGSSetWindowLevel(CGSConnectionID cid, CGWindowID wid, int32_t level) {
    cg_stub_log("CGSSetWindowLevel", "cid=%u wid=%u level=%d", cid, wid, level);
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    w->level = level;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetWindowLevel);

CGError CGSGetWindowAlpha(CGSConnectionID cid, CGWindowID wid, float *outAlpha) {
    cg_stub_log("CGSGetWindowAlpha", "cid=%u wid=%u", cid, wid);
    if (!outAlpha) return kCGErrorIllegalArgument;
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    *outAlpha = w->alpha;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetWindowAlpha);

CGError CGSSetWindowOpacity(CGSConnectionID cid, CGWindowID wid, bool isOpaque) {
    cg_stub_log("CGSSetWindowOpacity", "cid=%u wid=%u opaque=%d", cid, wid, (int)isOpaque);
    pthread_mutex_lock(&g_cgs_mu);
    CGSWindowEntry *w = cg_cgs_get_or_create_window_locked(cid, wid);
    w->is_opaque = isOpaque;
    pthread_mutex_unlock(&g_cgs_mu);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetWindowOpacity);

CGError CGSFlushWindowContentRegion(CGSConnectionID cid, CGWindowID wid, CGRegionRef region) {
    (void)region;
    cg_stub_log("CGSFlushWindowContentRegion", "cid=%u wid=%u", cid, wid);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSFlushWindowContentRegion);

CGError CGSGetOnScreenWindowCount(
    CGSConnectionID cid, CGSConnectionID targetCid, int32_t *outCount)
{
    (void)cid;
    cg_stub_log("CGSGetOnScreenWindowCount", "targetCid=%u", targetCid);
    if (!outCount) return kCGErrorIllegalArgument;
    int32_t n = 0;
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 64; ++i) {
        if (g_windows[i].active && (targetCid == 0 || g_windows[i].owner_cid == targetCid)) {
            n++;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    *outCount = n;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetOnScreenWindowCount);

CGError CGSGetOnScreenWindowList(
    CGSConnectionID cid, CGSConnectionID targetCid, int32_t maxCount,
    CGWindowID *outList, int32_t *outCount)
{
    (void)cid;
    cg_stub_log("CGSGetOnScreenWindowList", "targetCid=%u max=%d", targetCid, maxCount);
    int32_t n = 0;
    pthread_mutex_lock(&g_cgs_mu);
    cg_cgs_ensure_init_locked();
    for (size_t i = 0; i < 64; ++i) {
        if (g_windows[i].active && (targetCid == 0 || g_windows[i].owner_cid == targetCid)) {
            if (outList && n < maxCount) {
                outList[n] = g_windows[i].wid;
            }
            n++;
        }
    }
    pthread_mutex_unlock(&g_cgs_mu);
    if (outCount) *outCount = (outList && n > maxCount) ? maxCount : n;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetOnScreenWindowList);

CGError CGSGetWorkspaceWindowCount(CGSConnectionID cid, int32_t workspace, int32_t *outCount) {
    (void)workspace;
    cg_stub_log("CGSGetWorkspaceWindowCount", "cid=%u ws=%d", cid, workspace);
    return CGSGetOnScreenWindowCount(cid, 0, outCount);
}
CG_EXPORT(CGSGetWorkspaceWindowCount);

CGError CGSGetWorkspaceWindowList(
    CGSConnectionID cid, int32_t workspace, int32_t maxCount,
    CGWindowID *outList, int32_t *outCount)
{
    (void)workspace;
    cg_stub_log("CGSGetWorkspaceWindowList", "cid=%u ws=%d max=%d", cid, workspace, maxCount);
    return CGSGetOnScreenWindowList(cid, 0, maxCount, outList, outCount);
}
CG_EXPORT(CGSGetWorkspaceWindowList);

/* ============================================================================
 * 7. Phase 9: Stateful CGDisplayStream, Update Merging & CGS Window Properties
 * ============================================================================ */

typedef struct CGDisplayStreamImpl {
    CGObjectHeader     hdr;
    CGDirectDisplayID  display;
    size_t             out_width;
    size_t             out_height;
    int32_t            pixel_format;
    bool               running;
    void              *queue;
    void              *handler;
    CFRunLoopSourceRef rl_source;
} CGDisplayStreamImpl;

typedef struct CGDisplayStreamUpdateImpl {
    CGObjectHeader hdr;
    CGRect         rects[16];
    size_t         rect_count;
    CGFloat        move_dx;
    CGFloat        move_dy;
    size_t         drop_count;
} CGDisplayStreamUpdateImpl;

static void cg_display_stream_dtor(void *p) {
    CGDisplayStreamImpl *ds = (CGDisplayStreamImpl *)p;
    if (ds->rl_source) cg_obj_release((void *)ds->rl_source);
}

CFTypeID CGDisplayStreamGetTypeID(void) {
    cg_stub_log("CGDisplayStreamGetTypeID", "");
    return (CFTypeID)0x43474453ULL; /* 'CGDS' */
}
CG_EXPORT(CGDisplayStreamGetTypeID);

CFTypeID CGDisplayStreamUpdateGetTypeID(void) {
    cg_stub_log("CGDisplayStreamUpdateGetTypeID", "");
    return (CFTypeID)0x43474455ULL; /* 'CGDU' */
}
CG_EXPORT(CGDisplayStreamUpdateGetTypeID);

CGDisplayStreamRef CGDisplayStreamCreateWithDispatchQueue(
    CGDirectDisplayID display, size_t outputWidth, size_t outputHeight,
    int32_t pixelFormat, CFDictionaryRef properties, void *queue, void *handler)
{
    (void)properties;
    cg_stub_log("CGDisplayStreamCreateWithDispatchQueue", "disp=%u %zux%zu fmt=0x%x",
                display, outputWidth, outputHeight, pixelFormat);
    if (outputWidth == 0 || outputHeight == 0) return NULL;
    CGDisplayStreamImpl *ds = (CGDisplayStreamImpl *)cg_obj_alloc(
        sizeof(CGDisplayStreamImpl), CG_OBJ_DISPLAY_STREAM, cg_display_stream_dtor);
    if (!ds) return NULL;
    ds->display = display ? display : 1U;
    ds->out_width = outputWidth;
    ds->out_height = outputHeight;
    ds->pixel_format = pixelFormat;
    ds->queue = queue;
    ds->handler = handler;
    ds->rl_source = (CFRunLoopSourceRef)cg_obj_alloc(
        sizeof(CGObjectHeader) + 8, CG_OBJ_RUNLOOP_SOURCE, NULL);
    return (CGDisplayStreamRef)ds;
}
CG_EXPORT(CGDisplayStreamCreateWithDispatchQueue);

CGDisplayStreamRef CGDisplayStreamCreate(
    CGDirectDisplayID display, size_t outputWidth, size_t outputHeight,
    int32_t pixelFormat, CFDictionaryRef properties, void *handler)
{
    cg_stub_log("CGDisplayStreamCreate", "disp=%u %zux%zu", display, outputWidth, outputHeight);
    return CGDisplayStreamCreateWithDispatchQueue(
        display, outputWidth, outputHeight, pixelFormat, properties, NULL, handler);
}
CG_EXPORT(CGDisplayStreamCreate);

CGError CGDisplayStreamStart(CGDisplayStreamRef displayStream) {
    cg_stub_log("CGDisplayStreamStart", "ds=%p", (void *)displayStream);
    if (!cg_obj_is_kind(displayStream, CG_OBJ_DISPLAY_STREAM)) return kCGErrorIllegalArgument;
    CGDisplayStreamImpl *ds = (CGDisplayStreamImpl *)displayStream;
    if (ds->running) return kCGErrorInvalidOperation;
    ds->running = true;
    return kCGErrorSuccess;
}
CG_EXPORT(CGDisplayStreamStart);

CGError CGDisplayStreamStop(CGDisplayStreamRef displayStream) {
    cg_stub_log("CGDisplayStreamStop", "ds=%p", (void *)displayStream);
    if (!cg_obj_is_kind(displayStream, CG_OBJ_DISPLAY_STREAM)) return kCGErrorIllegalArgument;
    CGDisplayStreamImpl *ds = (CGDisplayStreamImpl *)displayStream;
    if (!ds->running) return kCGErrorInvalidOperation;
    ds->running = false;
    return kCGErrorSuccess;
}
CG_EXPORT(CGDisplayStreamStop);

CFRunLoopSourceRef CGDisplayStreamGetRunLoopSource(CGDisplayStreamRef displayStream) {
    cg_stub_log("CGDisplayStreamGetRunLoopSource", "ds=%p", (void *)displayStream);
    if (!cg_obj_is_kind(displayStream, CG_OBJ_DISPLAY_STREAM)) return NULL;
    return ((const CGDisplayStreamImpl *)displayStream)->rl_source;
}
CG_EXPORT(CGDisplayStreamGetRunLoopSource);

CGDisplayStreamUpdateRef CGAdditionsDisplayStreamUpdateCreate(
    CGRect dirtyRect, CGFloat moveDx, CGFloat moveDy, size_t dropCount)
{
    CGDisplayStreamUpdateImpl *up = (CGDisplayStreamUpdateImpl *)cg_obj_alloc(
        sizeof(CGDisplayStreamUpdateImpl), CG_OBJ_DISPLAY_STREAM_UPDATE, NULL);
    if (!up) return NULL;
    CGRect r = CGRectStandardize(dirtyRect);
    if (r.size.width > 0.0 && r.size.height > 0.0) {
        up->rects[0] = r;
        up->rect_count = 1;
    }
    up->move_dx = moveDx;
    up->move_dy = moveDy;
    up->drop_count = dropCount;
    return (CGDisplayStreamUpdateRef)up;
}

const CGRect *CGDisplayStreamUpdateGetRects(
    CGDisplayStreamUpdateRef updateRef,
    CGDisplayStreamUpdateRectType rectType,
    size_t *rectCount)
{
    cg_stub_log("CGDisplayStreamUpdateGetRects", "up=%p type=%d",
                (const void *)updateRef, (int)rectType);
    if (rectCount) *rectCount = 0;
    if (!cg_obj_is_kind(updateRef, CG_OBJ_DISPLAY_STREAM_UPDATE)) return NULL;
    const CGDisplayStreamUpdateImpl *up = (const CGDisplayStreamUpdateImpl *)updateRef;
    if (rectType == kCGDisplayStreamUpdateMovedRects &&
        fabs(up->move_dx) < 1e-9 && fabs(up->move_dy) < 1e-9) {
        return NULL;
    }
    if (rectCount) *rectCount = up->rect_count;
    return up->rect_count > 0 ? up->rects : NULL;
}
CG_EXPORT(CGDisplayStreamUpdateGetRects);

void CGDisplayStreamUpdateGetMovedRectsDelta(
    CGDisplayStreamUpdateRef updateRef, CGFloat *dx, CGFloat *dy)
{
    cg_stub_log("CGDisplayStreamUpdateGetMovedRectsDelta", "up=%p", (const void *)updateRef);
    if (dx) *dx = 0.0;
    if (dy) *dy = 0.0;
    if (cg_obj_is_kind(updateRef, CG_OBJ_DISPLAY_STREAM_UPDATE)) {
        const CGDisplayStreamUpdateImpl *up = (const CGDisplayStreamUpdateImpl *)updateRef;
        if (dx) *dx = up->move_dx;
        if (dy) *dy = up->move_dy;
    }
}
CG_EXPORT(CGDisplayStreamUpdateGetMovedRectsDelta);

size_t CGDisplayStreamUpdateGetDropCount(CGDisplayStreamUpdateRef updateRef) {
    cg_stub_log("CGDisplayStreamUpdateGetDropCount", "up=%p", (const void *)updateRef);
    if (cg_obj_is_kind(updateRef, CG_OBJ_DISPLAY_STREAM_UPDATE)) {
        return ((const CGDisplayStreamUpdateImpl *)updateRef)->drop_count;
    }
    return 0;
}
CG_EXPORT(CGDisplayStreamUpdateGetDropCount);

CGDisplayStreamUpdateRef CGDisplayStreamUpdateCreateMergedUpdate(
    CGDisplayStreamUpdateRef firstUpdate, CGDisplayStreamUpdateRef secondUpdate)
{
    cg_stub_log("CGDisplayStreamUpdateCreateMergedUpdate", "u1=%p u2=%p",
                (const void *)firstUpdate, (const void *)secondUpdate);
    if (!firstUpdate && !secondUpdate) return NULL;
    if (!firstUpdate) return (CGDisplayStreamUpdateRef)cg_obj_retain((void *)secondUpdate);
    if (!secondUpdate) return (CGDisplayStreamUpdateRef)cg_obj_retain((void *)firstUpdate);

    CGDisplayStreamUpdateImpl *m = (CGDisplayStreamUpdateImpl *)cg_obj_alloc(
        sizeof(CGDisplayStreamUpdateImpl), CG_OBJ_DISPLAY_STREAM_UPDATE, NULL);
    if (!m) return NULL;

    const CGDisplayStreamUpdateImpl *u1 = cg_obj_is_kind(firstUpdate, CG_OBJ_DISPLAY_STREAM_UPDATE)
        ? (const CGDisplayStreamUpdateImpl *)firstUpdate : NULL;
    const CGDisplayStreamUpdateImpl *u2 = cg_obj_is_kind(secondUpdate, CG_OBJ_DISPLAY_STREAM_UPDATE)
        ? (const CGDisplayStreamUpdateImpl *)secondUpdate : NULL;

    if (u1) {
        for (size_t i = 0; i < u1->rect_count && m->rect_count < 16; ++i) {
            m->rects[m->rect_count++] = u1->rects[i];
        }
        m->move_dx += u1->move_dx;
        m->move_dy += u1->move_dy;
        m->drop_count += u1->drop_count;
    }
    if (u2) {
        for (size_t i = 0; i < u2->rect_count && m->rect_count < 16; ++i) {
            m->rects[m->rect_count++] = u2->rects[i];
        }
        m->move_dx += u2->move_dx;
        m->move_dy += u2->move_dy;
        m->drop_count += u2->drop_count;
    }
    return (CGDisplayStreamUpdateRef)m;
}
CG_EXPORT(CGDisplayStreamUpdateCreateMergedUpdate);

/* EventTap for PSN + CGS Window/Connection Queries */
CFMachPortRef CGEventTapCreateForPSN(
    void *processSerialNumber, uint32_t place, uint32_t options,
    uint64_t eventsOfInterest, void *callback, void *userInfo)
{
    (void)processSerialNumber;
    cg_stub_log("CGEventTapCreateForPSN", "psn=%p events=0x%llx",
                processSerialNumber, (unsigned long long)eventsOfInterest);
    return CGSEventTapCreate(1, place, options, eventsOfInterest, callback, userInfo);
}
CG_EXPORT(CGEventTapCreateForPSN);

CGError CGSGetConnectionIDForPSN(
    CGSConnectionID cid, const void *psn, CGSConnectionID *outTargetCid)
{
    (void)cid; (void)psn;
    cg_stub_log("CGSGetConnectionIDForPSN", "cid=%u psn=%p", cid, psn);
    if (!outTargetCid) return kCGErrorIllegalArgument;
    *outTargetCid = 1U;
    return kCGErrorSuccess;
}
CG_EXPORT(CGSGetConnectionIDForPSN);

CGError CGSGetWindowCount(CGSConnectionID cid, CGSConnectionID targetCid, int32_t *outCount) {
    cg_stub_log("CGSGetWindowCount", "cid=%u target=%u", cid, targetCid);
    return CGSGetOnScreenWindowCount(cid, targetCid, outCount);
}
CG_EXPORT(CGSGetWindowCount);

CGError CGSGetWindowList(
    CGSConnectionID cid, CGSConnectionID targetCid, int32_t maxCount,
    CGWindowID *outList, int32_t *outCount)
{
    cg_stub_log("CGSGetWindowList", "cid=%u target=%u max=%d", cid, targetCid, maxCount);
    return CGSGetOnScreenWindowList(cid, targetCid, maxCount, outList, outCount);
}
CG_EXPORT(CGSGetWindowList);

CGError CGSCopyWindowProperty(
    CGSConnectionID cid, CGWindowID wid, CFStringRef key, CFTypeRef *outValue)
{
    cg_stub_log("CGSCopyWindowProperty", "cid=%u wid=%u", cid, wid);
    if (!outValue) return kCGErrorIllegalArgument;
    char kbuf[64] = { 0 };
    const char *ks = cg_bridge_string_get_cstr(key, kbuf, sizeof(kbuf));
    if (ks && strstr(ks, "Title")) {
        *outValue = (CFTypeRef)cg_bridge_string_create("Xcode Workspace");
    } else {
        *outValue = (CFTypeRef)cg_bridge_string_create("");
    }
    return kCGErrorSuccess;
}
CG_EXPORT(CGSCopyWindowProperty);

CGError CGSSetWindowShadowAndRimParameters(
    CGSConnectionID cid, CGWindowID wid, float stdDev, float density,
    int32_t offsetX, int32_t offsetY, uint32_t flags)
{
    cg_stub_log("CGSSetWindowShadowAndRimParameters",
                "cid=%u wid=%u stdDev=%g density=%g off=(%d,%d) flags=0x%x",
                cid, wid, stdDev, density, offsetX, offsetY, flags);
    return kCGErrorSuccess;
}
CG_EXPORT(CGSSetWindowShadowAndRimParameters);
