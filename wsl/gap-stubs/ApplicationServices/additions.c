#define _POSIX_C_SOURCE 200809L

#include "ApplicationServices_additions.h"

#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* ============================================================================
 * 0. Structured Diagnostic Call Logger & Exported Constants
 * ============================================================================ */

static atomic_uint_fast64_t g_as_call_count = 0;
static int g_as_log_stderr = -1;
static pthread_mutex_t g_as_log_mutex = PTHREAD_MUTEX_INITIALIZER;
static char g_as_last_func[96] = "";

void ASAdditionsSetLogStderr(bool enabled) {
    pthread_mutex_lock(&g_as_log_mutex);
    g_as_log_stderr = enabled ? 1 : 0;
    pthread_mutex_unlock(&g_as_log_mutex);
}

uint64_t ASAdditionsGetLoggedCallCount(void) {
    return atomic_load(&g_as_call_count);
}

const char *ASAdditionsGetLastLoggedFunction(void) {
    return g_as_last_func;
}

void ASAdditionsLogCall(const char *func, const char *fmt, ...) {
    atomic_fetch_add(&g_as_call_count, 1);
    pthread_mutex_lock(&g_as_log_mutex);
    if (g_as_log_stderr < 0) {
        const char *env = getenv("LUMENWING_AS_LOG");
        g_as_log_stderr = (env && *env && strcmp(env, "0") != 0) ? 1 : 0;
    }
    if (func) snprintf(g_as_last_func, sizeof(g_as_last_func), "%s", func);
    if (g_as_log_stderr > 0) {
        fprintf(stderr, "[ApplicationServices] %s(", func ? func : "unknown");
        if (fmt && *fmt) {
            va_list ap;
            va_start(ap, fmt);
            vfprintf(stderr, fmt, ap);
            va_end(ap);
        }
        fprintf(stderr, ")\n");
    }
    pthread_mutex_unlock(&g_as_log_mutex);
}

const char * const kAXInterfaceDifferentiateWithoutColorStatusDidChangeNotification =
    "AXInterfaceDifferentiateWithoutColorStatusDidChangeNotification";
const char * const kAXInterfaceIncreaseContrastStatusDidChangeNotification =
    "AXInterfaceIncreaseContrastStatusDidChangeNotification";
const char * const kAXInterfaceReduceMotionStatusDidChangeNotification =
    "AXInterfaceReduceMotionStatusDidChangeNotification";
const char * const kAXInterfaceReduceTransparencyStatusDidChangeNotification =
    "AXInterfaceReduceTransparencyStatusDidChangeNotification";

const char * const kAXUIElementCopyHierarchyArrayAttributesKey = "AXCopyHierarchyArrayAttributes";
const char * const kAXUIElementCopyHierarchyMaxArrayCountKey = "AXCopyHierarchyMaxArrayCount";
const char * const kAXUIElementCopyHierarchyResultValueKey = "AXCopyHierarchyResultValue";
const char * const kAXUIElementCopyHierarchyReturnAttributeErrorsKey = "AXCopyHierarchyReturnAttributeErrors";
const char * const kAXUIElementCopyHierarchySkipInspectionForAttributesKey = "AXCopyHierarchySkipInspectionForAttributes";
const char * const kAXUIElementCopyHierarchyTruncateStringsKey = "AXCopyHierarchyTruncateStrings";

const char * const kAXRoleAttribute = "AXRole";
const char * const kAXTitleAttribute = "AXTitle";
const char * const kAXValueAttribute = "AXValue";
const char * const kAXPositionAttribute = "AXPosition";
const char * const kAXSizeAttribute = "AXSize";
const char * const kAXEnabledAttribute = "AXEnabled";
const char * const kAXFocusedAttribute = "AXFocused";
const char * const kAXParentAttribute = "AXParent";
const char * const kAXChildrenAttribute = "AXChildren";
const char * const kAXWindowAttribute = "AXWindow";

/* ============================================================================
 * 1. AXValue Typed Geometry/Range Boxing
 * ============================================================================ */

#define AS_MAGIC_AXVALUE    0x4158564CU /* 'AXVL' */
#define AS_MAGIC_AXELEMENT  0x4158454CU /* 'AXEL' */
#define AS_MAGIC_AXOBSERVER 0x41584F42U /* 'AXOB' */
#define AS_MAGIC_AXTOKEN    0x4158544BU /* 'AXTK' */
#define AS_MAGIC_COREDRAG   0x43445247U /* 'CDRG' */

struct __AXValue {
    uint32_t magic;
    atomic_int refcount;
    AXValueType type;
    union {
        AXPoint pt;
        AXSize sz;
        AXRect rect;
        AXRange range;
        AXError err;
    } u;
};

static size_t ax_value_type_size(AXValueType t) {
    switch (t) {
    case kAXValueTypeCGPoint: return sizeof(AXPoint);
    case kAXValueTypeCGSize:  return sizeof(AXSize);
    case kAXValueTypeCGRect:  return sizeof(AXRect);
    case kAXValueTypeCFRange: return sizeof(AXRange);
    case kAXValueTypeAXError: return sizeof(AXError);
    default: return 0U;
    }
}

CFTypeID AXValueGetTypeID(void) {
    ASAdditionsLogCall("AXValueGetTypeID", "");
    return 0x41580001UL;
}

AXValueRef AXValueCreate(AXValueType theType, const void *valuePtr) {
    ASAdditionsLogCall("AXValueCreate", "type=%u ptr=%p", theType, valuePtr);
    size_t sz = ax_value_type_size(theType);
    if (sz == 0 || !valuePtr) return NULL;
    struct __AXValue *v = (struct __AXValue *)calloc(1, sizeof(struct __AXValue));
    if (!v) return NULL;
    v->magic = AS_MAGIC_AXVALUE;
    atomic_init(&v->refcount, 1);
    v->type = theType;
    memcpy(&v->u, valuePtr, sz);
    return v;
}

AXValueType AXValueGetType(AXValueRef value) {
    ASAdditionsLogCall("AXValueGetType", "%p", (void *)value);
    if (!value || value->magic != AS_MAGIC_AXVALUE) return kAXValueTypeIllegal;
    return value->type;
}

Boolean AXValueGetValue(AXValueRef value, AXValueType theType, void *valuePtr) {
    ASAdditionsLogCall("AXValueGetValue", "%p, reqType=%u", (void *)value, theType);
    if (!value || value->magic != AS_MAGIC_AXVALUE || !valuePtr) return 0;
    if (value->type != theType) return 0;
    size_t sz = ax_value_type_size(theType);
    if (sz == 0) return 0;
    memcpy(valuePtr, &value->u, sz);
    return 1;
}

AXValueRef AXValueRetain(AXValueRef value) {
    if (!value || value->magic != AS_MAGIC_AXVALUE) return NULL;
    atomic_fetch_add(&value->refcount, 1);
    return value;
}

void AXValueRelease(AXValueRef value) {
    if (!value || value->magic != AS_MAGIC_AXVALUE) return;
    if (atomic_fetch_sub(&value->refcount, 1) == 1) {
        value->magic = 0;
        free(value);
    }
}

/* ============================================================================
 * 2. AXUIElement Hierarchy, Attributes, Hit-Testing & Remote Tokens
 * ============================================================================ */

#define AX_MAX_ATTRS    24
#define AX_MAX_CHILDREN 32

typedef struct AXAttrEntry {
    bool used;
    char key[64];
    const void *value;
} AXAttrEntry;

struct __AXUIElement {
    uint32_t magic;
    atomic_int refcount;
    uint64_t element_uid;
    pid_t pid;
    uint32_t window_id;
    Boolean is_system_wide;
    Boolean ignored;
    char role[64];
    char title[128];
    AXRect frame;
    struct __AXUIElement *parent;
    struct __AXUIElement *children[AX_MAX_CHILDREN];
    size_t child_count;
    AXAttrEntry attrs[AX_MAX_ATTRS];
    pthread_mutex_t lock;
};

struct __AXRemoteToken {
    uint32_t magic;
    pid_t pid;
    uint32_t window_id;
    uint64_t element_uid;
};

typedef struct AXHierarchySnapshot {
    uint64_t root_uid;
    size_t total_nodes;
    AXUIElementRef root_element;
} AXHierarchySnapshot;

static atomic_uint_fast64_t g_next_ax_uid = 1000;

CFTypeID AXUIElementGetTypeID(void) {
    ASAdditionsLogCall("AXUIElementGetTypeID", "");
    return 0x41580002UL;
}

Boolean AXIsProcessTrusted(void) {
    ASAdditionsLogCall("AXIsProcessTrusted", "");
    return 1;
}

Boolean AXIsProcessTrustedWithOptions(const void *options) {
    (void)options;
    ASAdditionsLogCall("AXIsProcessTrustedWithOptions", "");
    return 1;
}

uint32_t _AXGetClientForCurrentRequestUntrusted(void) {
    ASAdditionsLogCall("_AXGetClientForCurrentRequestUntrusted", "");
    return 0U;
}

static AXUIElementRef ax_element_alloc(pid_t pid, const char *role, const char *title) {
    struct __AXUIElement *el = (struct __AXUIElement *)calloc(1, sizeof(struct __AXUIElement));
    if (!el) return NULL;
    el->magic = AS_MAGIC_AXELEMENT;
    atomic_init(&el->refcount, 1);
    el->element_uid = atomic_fetch_add(&g_next_ax_uid, 1);
    el->pid = pid;
    el->window_id = 1U;
    snprintf(el->role, sizeof(el->role), "%s", role ? role : "AXUnknown");
    snprintf(el->title, sizeof(el->title), "%s", title ? title : "");
    pthread_mutex_init(&el->lock, NULL);
    return el;
}

AXUIElementRef AXUIElementCreateSystemWide(void) {
    ASAdditionsLogCall("AXUIElementCreateSystemWide", "");
    AXUIElementRef el = ax_element_alloc(0, "AXSystemWide", "SystemWide");
    if (el) el->is_system_wide = 1;
    return el;
}

AXUIElementRef AXUIElementCreateApplication(pid_t pid) {
    ASAdditionsLogCall("AXUIElementCreateApplication", "pid=%d", (int)pid);
    return ax_element_alloc(pid > 0 ? pid : getpid(), "AXApplication", "Application");
}

AXUIElementRef AXUIElementCreateChild(AXUIElementRef parent,
                                      const char *role,
                                      const char *title,
                                      AXRect frame,
                                      Boolean ignored) {
    ASAdditionsLogCall("AXUIElementCreateChild", "parent=%p role=%s", (void *)parent, role ? role : "NULL");
    pid_t pid = (parent && parent->magic == AS_MAGIC_AXELEMENT) ? parent->pid : getpid();
    AXUIElementRef child = ax_element_alloc(pid, role, title);
    if (!child) return NULL;
    child->frame = frame;
    child->ignored = ignored;
    if (parent && parent->magic == AS_MAGIC_AXELEMENT) {
        pthread_mutex_lock(&parent->lock);
        if (parent->child_count < AX_MAX_CHILDREN) {
            child->parent = parent;
            child->window_id = parent->window_id;
            parent->children[parent->child_count++] = AXUIElementRetain(child);
        }
        pthread_mutex_unlock(&parent->lock);
    }
    return child;
}

AXUIElementRef AXUIElementRetain(AXUIElementRef element) {
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return NULL;
    atomic_fetch_add(&element->refcount, 1);
    return element;
}

void AXUIElementRelease(AXUIElementRef element) {
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return;
    if (atomic_fetch_sub(&element->refcount, 1) == 1) {
        for (size_t i = 0; i < element->child_count; ++i) {
            element->children[i]->parent = NULL;
            AXUIElementRelease(element->children[i]);
        }
        element->magic = 0;
        pthread_mutex_destroy(&element->lock);
        free(element);
    }
}

AXError AXUIElementSetAttributeValue(AXUIElementRef element, const char *attribute, const void *value) {
    ASAdditionsLogCall("AXUIElementSetAttributeValue", "el=%p attr=%s", (void *)element, attribute ? attribute : "NULL");
    if (!element || element->magic != AS_MAGIC_AXELEMENT || !attribute || !*attribute) {
        return kAXErrorIllegalArgument;
    }
    pthread_mutex_lock(&element->lock);
    if (strcmp(attribute, kAXRoleAttribute) == 0 && value) {
        snprintf(element->role, sizeof(element->role), "%s", (const char *)value);
        pthread_mutex_unlock(&element->lock);
        return kAXErrorSuccess;
    }
    if (strcmp(attribute, kAXTitleAttribute) == 0 && value) {
        snprintf(element->title, sizeof(element->title), "%s", (const char *)value);
        pthread_mutex_unlock(&element->lock);
        return kAXErrorSuccess;
    }
    int free_idx = -1;
    for (int i = 0; i < AX_MAX_ATTRS; ++i) {
        if (element->attrs[i].used && strcmp(element->attrs[i].key, attribute) == 0) {
            element->attrs[i].value = value;
            pthread_mutex_unlock(&element->lock);
            return kAXErrorSuccess;
        }
        if (!element->attrs[i].used && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        element->attrs[free_idx].used = true;
        snprintf(element->attrs[free_idx].key, sizeof(element->attrs[free_idx].key), "%s", attribute);
        element->attrs[free_idx].value = value;
    }
    pthread_mutex_unlock(&element->lock);
    return kAXErrorSuccess;
}

AXError AXUIElementCopyAttributeValue(AXUIElementRef element, const char *attribute, const void **valueOut) {
    ASAdditionsLogCall("AXUIElementCopyAttributeValue", "el=%p attr=%s", (void *)element, attribute ? attribute : "NULL");
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!attribute || !valueOut) return kAXErrorIllegalArgument;
    *valueOut = NULL;

    pthread_mutex_lock(&element->lock);
    if (strcmp(attribute, kAXRoleAttribute) == 0) {
        *valueOut = element->role;
        pthread_mutex_unlock(&element->lock);
        return kAXErrorSuccess;
    }
    if (strcmp(attribute, kAXTitleAttribute) == 0) {
        *valueOut = element->title;
        pthread_mutex_unlock(&element->lock);
        return kAXErrorSuccess;
    }
    if (strcmp(attribute, kAXParentAttribute) == 0) {
        if (!element->parent) {
            pthread_mutex_unlock(&element->lock);
            return kAXErrorNoValue;
        }
        *valueOut = element->parent;
        pthread_mutex_unlock(&element->lock);
        return kAXErrorSuccess;
    }
    for (int i = 0; i < AX_MAX_ATTRS; ++i) {
        if (element->attrs[i].used && strcmp(element->attrs[i].key, attribute) == 0) {
            *valueOut = element->attrs[i].value;
            pthread_mutex_unlock(&element->lock);
            return (*valueOut != NULL) ? kAXErrorSuccess : kAXErrorNoValue;
        }
    }
    pthread_mutex_unlock(&element->lock);
    return kAXErrorAttributeUnsupported;
}

AXError AXUIElementCopyMultipleAttributeValues(AXUIElementRef element,
                                               const char * const *attributes,
                                               size_t count,
                                               AXCopyMultipleAttributeOptions options,
                                               const void **valuesOut) {
    ASAdditionsLogCall("AXUIElementCopyMultipleAttributeValues", "el=%p count=%zu", (void *)element, count);
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!attributes || !valuesOut) return kAXErrorIllegalArgument;
    for (size_t i = 0; i < count; ++i) {
        const void *val = NULL;
        AXError err = AXUIElementCopyAttributeValue(element, attributes[i], &val);
        valuesOut[i] = (err == kAXErrorSuccess) ? val : NULL;
        if (err != kAXErrorSuccess && (options & kAXCopyMultipleAttributeOptionStopOnError)) {
            return err;
        }
    }
    return kAXErrorSuccess;
}

AXError AXUIElementCopyParameterizedAttributeValue(AXUIElementRef element,
                                                   const char *parameterizedAttribute,
                                                   const void *parameter,
                                                   const void **resultOut) {
    ASAdditionsLogCall("AXUIElementCopyParameterizedAttributeValue", "el=%p attr=%s",
                       (void *)element, parameterizedAttribute ? parameterizedAttribute : "NULL");
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!parameterizedAttribute || !resultOut) return kAXErrorIllegalArgument;
    *resultOut = NULL;
    if (strcmp(parameterizedAttribute, "AXStringForRange") == 0) {
        *resultOut = element->title;
        return kAXErrorSuccess;
    }
    (void)parameter;
    return AXUIElementCopyAttributeValue(element, parameterizedAttribute, resultOut);
}

static size_t ax_count_subtree(AXUIElementRef el) {
    if (!el || el->magic != AS_MAGIC_AXELEMENT) return 0U;
    size_t total = 1U;
    for (size_t i = 0; i < el->child_count; ++i) {
        total += ax_count_subtree(el->children[i]);
    }
    return total;
}

AXError AXUIElementCopyHierarchy(AXUIElementRef element,
                                 const void *options,
                                 void **hierarchyOut) {
    (void)options;
    ASAdditionsLogCall("AXUIElementCopyHierarchy", "el=%p", (void *)element);
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!hierarchyOut) return kAXErrorIllegalArgument;
    AXHierarchySnapshot *snap = (AXHierarchySnapshot *)calloc(1, sizeof(AXHierarchySnapshot));
    if (!snap) return kAXErrorFailure;
    snap->root_uid = element->element_uid;
    snap->total_nodes = ax_count_subtree(element);
    snap->root_element = element;
    *hierarchyOut = snap;
    return kAXErrorSuccess;
}

static AXUIElementRef ax_hit_test_recursive(AXUIElementRef el, double x, double y, bool include_ignored) {
    if (!el || el->magic != AS_MAGIC_AXELEMENT) return NULL;
    for (size_t i = el->child_count; i > 0; --i) {
        AXUIElementRef hit = ax_hit_test_recursive(el->children[i - 1], x, y, include_ignored);
        if (hit) return hit;
    }
    if (!include_ignored && el->ignored) return NULL;
    if (el->frame.size.width > 0.0 && el->frame.size.height > 0.0) {
        if (x >= el->frame.origin.x && x <= el->frame.origin.x + el->frame.size.width &&
            y >= el->frame.origin.y && y <= el->frame.origin.y + el->frame.size.height) {
            return el;
        }
    }
    return NULL;
}

AXError _AXUIElementCopyElementAtPositionIncludeIgnored(AXUIElementRef context,
                                                        float x,
                                                        float y,
                                                        Boolean includeIgnored,
                                                        AXUIElementRef *elementOut) {
    ASAdditionsLogCall("_AXUIElementCopyElementAtPositionIncludeIgnored",
                       "ctx=%p (%.1f, %.1f) inclIgnored=%u", (void *)context, x, y, (unsigned)includeIgnored);
    if (!context || context->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!elementOut) return kAXErrorIllegalArgument;
    *elementOut = NULL;
    AXUIElementRef hit = ax_hit_test_recursive(context, (double)x, (double)y, includeIgnored != 0);
    if (!hit) return kAXErrorNoValue;
    *elementOut = AXUIElementRetain(hit);
    return kAXErrorSuccess;
}

AXError _AXUIElementGetActualPid(AXUIElementRef element, pid_t *pidOut) {
    ASAdditionsLogCall("_AXUIElementGetActualPid", "el=%p", (void *)element);
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!pidOut) return kAXErrorIllegalArgument;
    *pidOut = element->pid;
    return kAXErrorSuccess;
}

AXError _AXUIElementGetWindow(AXUIElementRef element, uint32_t *windowIdOut) {
    ASAdditionsLogCall("_AXUIElementGetWindow", "el=%p", (void *)element);
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!windowIdOut) return kAXErrorIllegalArgument;
    *windowIdOut = element->window_id;
    return kAXErrorSuccess;
}

void AXUIElementSetWindowId(AXUIElementRef element, uint32_t windowId) {
    if (element && element->magic == AS_MAGIC_AXELEMENT) element->window_id = windowId;
}

const void *_AXUIElementGetData(AXUIElementRef element) {
    ASAdditionsLogCall("_AXUIElementGetData", "el=%p", (void *)element);
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return NULL;
    return &element->element_uid;
}

AXRemoteTokenRef _AXUIElementRemoteTokenCreate(pid_t pid, uint32_t windowId, uint64_t elementUid) {
    ASAdditionsLogCall("_AXUIElementRemoteTokenCreate", "pid=%d win=%u uid=%llu",
                       (int)pid, windowId, (unsigned long long)elementUid);
    struct __AXRemoteToken *tok = (struct __AXRemoteToken *)calloc(1, sizeof(struct __AXRemoteToken));
    if (!tok) return NULL;
    tok->magic = AS_MAGIC_AXTOKEN;
    tok->pid = pid > 0 ? pid : getpid();
    tok->window_id = windowId;
    tok->element_uid = elementUid;
    return tok;
}

AXUIElementRef _AXUIElementCreateWithRemoteToken(AXRemoteTokenRef token) {
    ASAdditionsLogCall("_AXUIElementCreateWithRemoteToken", "tok=%p", (void *)token);
    if (!token || token->magic != AS_MAGIC_AXTOKEN) return NULL;
    AXUIElementRef el = ax_element_alloc(token->pid, "AXRemoteElement", "RemoteElement");
    if (el) {
        el->window_id = token->window_id;
        if (token->element_uid != 0ULL) el->element_uid = token->element_uid;
    }
    return el;
}

void AXRemoteTokenRelease(AXRemoteTokenRef token) {
    if (token && token->magic == AS_MAGIC_AXTOKEN) {
        token->magic = 0;
        free(token);
    }
}

/* ============================================================================
 * 3. AXObserver Notification Center
 * ============================================================================ */

#define AX_MAX_SUBS      32
#define AX_MAX_OBSERVERS 32

typedef struct AXObserverSub {
    bool active;
    AXUIElementRef element;
    char notification[96];
    void *refcon;
} AXObserverSub;

struct __AXObserver {
    uint32_t magic;
    pid_t pid;
    AXObserverCallback callback;
    uint64_t runloop_source_token;
    AXObserverSub subs[AX_MAX_SUBS];
};

static AXObserverRef g_observers[AX_MAX_OBSERVERS];
static pthread_mutex_t g_obs_mutex = PTHREAD_MUTEX_INITIALIZER;

CFTypeID AXObserverGetTypeID(void) {
    ASAdditionsLogCall("AXObserverGetTypeID", "");
    return 0x41580003UL;
}

AXError AXObserverCreate(pid_t application, AXObserverCallback callback, AXObserverRef *outObserver) {
    ASAdditionsLogCall("AXObserverCreate", "pid=%d cb=%p", (int)application, (void *)(uintptr_t)callback);
    if (application <= 0 || !callback || !outObserver) return kAXErrorIllegalArgument;
    *outObserver = NULL;

    struct __AXObserver *obs = (struct __AXObserver *)calloc(1, sizeof(struct __AXObserver));
    if (!obs) return kAXErrorFailure;
    obs->magic = AS_MAGIC_AXOBSERVER;
    obs->pid = application;
    obs->callback = callback;
    obs->runloop_source_token = 0x524C53524300ULL | (uint64_t)(uint32_t)application;

    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < AX_MAX_OBSERVERS; ++i) {
        if (!g_observers[i]) {
            g_observers[i] = obs;
            break;
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);

    *outObserver = obs;
    return kAXErrorSuccess;
}

void *AXObserverGetRunLoopSource(AXObserverRef observer) {
    ASAdditionsLogCall("AXObserverGetRunLoopSource", "%p", (void *)observer);
    if (!observer || observer->magic != AS_MAGIC_AXOBSERVER) return NULL;
    return &observer->runloop_source_token;
}

AXError AXObserverAddNotification(AXObserverRef observer,
                                  AXUIElementRef element,
                                  const char *notification,
                                  void *refcon) {
    ASAdditionsLogCall("AXObserverAddNotification", "obs=%p el=%p notif=%s",
                       (void *)observer, (void *)element, notification ? notification : "NULL");
    if (!observer || observer->magic != AS_MAGIC_AXOBSERVER) return kAXErrorInvalidUIElementObserver;
    if (!element || element->magic != AS_MAGIC_AXELEMENT) return kAXErrorInvalidUIElement;
    if (!notification || !*notification) return kAXErrorIllegalArgument;

    pthread_mutex_lock(&g_obs_mutex);
    int free_idx = -1;
    for (int i = 0; i < AX_MAX_SUBS; ++i) {
        if (observer->subs[i].active &&
            observer->subs[i].element == element &&
            strcmp(observer->subs[i].notification, notification) == 0) {
            pthread_mutex_unlock(&g_obs_mutex);
            return kAXErrorNotificationAlreadyRegistered;
        }
        if (!observer->subs[i].active && free_idx < 0) free_idx = i;
    }
    if (free_idx < 0) {
        pthread_mutex_unlock(&g_obs_mutex);
        return kAXErrorFailure;
    }
    observer->subs[free_idx].active = true;
    observer->subs[free_idx].element = element;
    snprintf(observer->subs[free_idx].notification, sizeof(observer->subs[free_idx].notification), "%s", notification);
    observer->subs[free_idx].refcon = refcon;
    pthread_mutex_unlock(&g_obs_mutex);
    return kAXErrorSuccess;
}

AXError AXObserverRemoveNotification(AXObserverRef observer,
                                     AXUIElementRef element,
                                     const char *notification) {
    ASAdditionsLogCall("AXObserverRemoveNotification", "obs=%p el=%p notif=%s",
                       (void *)observer, (void *)element, notification ? notification : "NULL");
    if (!observer || observer->magic != AS_MAGIC_AXOBSERVER) return kAXErrorInvalidUIElementObserver;
    if (!element || !notification) return kAXErrorIllegalArgument;

    pthread_mutex_lock(&g_obs_mutex);
    for (int i = 0; i < AX_MAX_SUBS; ++i) {
        if (observer->subs[i].active &&
            observer->subs[i].element == element &&
            strcmp(observer->subs[i].notification, notification) == 0) {
            memset(&observer->subs[i], 0, sizeof(observer->subs[i]));
            pthread_mutex_unlock(&g_obs_mutex);
            return kAXErrorSuccess;
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);
    return kAXErrorNotificationNotRegistered;
}

size_t AXNotifyElement(AXUIElementRef element, const char *notification) {
    if (!element || !notification) return 0U;
    typedef struct PendingHit {
        AXObserverRef obs;
        AXObserverCallback cb;
        void *refcon;
    } PendingHit;
    PendingHit hits[AX_MAX_OBSERVERS];
    size_t count = 0;

    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < AX_MAX_OBSERVERS; ++i) {
        AXObserverRef obs = g_observers[i];
        if (!obs || obs->magic != AS_MAGIC_AXOBSERVER) continue;
        for (int j = 0; j < AX_MAX_SUBS; ++j) {
            if (obs->subs[j].active &&
                obs->subs[j].element == element &&
                strcmp(obs->subs[j].notification, notification) == 0) {
                if (count < AX_MAX_OBSERVERS) {
                    hits[count++] = (PendingHit){ obs, obs->callback, obs->subs[j].refcon };
                }
            }
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);

    for (size_t i = 0; i < count; ++i) {
        hits[i].cb(hits[i].obs, element, notification, hits[i].refcon);
    }
    return count;
}

void AXObserverRelease(AXObserverRef observer) {
    if (!observer || observer->magic != AS_MAGIC_AXOBSERVER) return;
    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < AX_MAX_OBSERVERS; ++i) {
        if (g_observers[i] == observer) g_observers[i] = NULL;
    }
    observer->magic = 0;
    pthread_mutex_unlock(&g_obs_mutex);
    free(observer);
}

/* ============================================================================
 * 4. _AXInterface Accessibility Display Flags
 * ============================================================================ */

static atomic_bool g_ax_diff_without_color = false;
static atomic_bool g_ax_increase_contrast = false;
static atomic_bool g_ax_reduce_motion = false;
static atomic_bool g_ax_reduce_transparency = false;

Boolean _AXInterfaceGetDifferentiateWithoutColorEnabled(void) {
    ASAdditionsLogCall("_AXInterfaceGetDifferentiateWithoutColorEnabled", "");
    return atomic_load(&g_ax_diff_without_color) ? 1 : 0;
}
void _AXInterfaceSetDifferentiateWithoutColorEnabled(Boolean enabled) {
    ASAdditionsLogCall("_AXInterfaceSetDifferentiateWithoutColorEnabled", "%u", (unsigned)enabled);
    atomic_store(&g_ax_diff_without_color, enabled != 0);
}

Boolean _AXInterfaceGetIncreaseContrastEnabled(void) {
    ASAdditionsLogCall("_AXInterfaceGetIncreaseContrastEnabled", "");
    return atomic_load(&g_ax_increase_contrast) ? 1 : 0;
}
void _AXInterfaceSetIncreaseContrastEnabled(Boolean enabled) {
    ASAdditionsLogCall("_AXInterfaceSetIncreaseContrastEnabled", "%u", (unsigned)enabled);
    atomic_store(&g_ax_increase_contrast, enabled != 0);
}

Boolean _AXInterfaceGetReduceMotionEnabled(void) {
    ASAdditionsLogCall("_AXInterfaceGetReduceMotionEnabled", "");
    return atomic_load(&g_ax_reduce_motion) ? 1 : 0;
}
void _AXInterfaceSetReduceMotionEnabled(Boolean enabled) {
    ASAdditionsLogCall("_AXInterfaceSetReduceMotionEnabled", "%u", (unsigned)enabled);
    atomic_store(&g_ax_reduce_motion, enabled != 0);
}

Boolean _AXInterfaceGetReduceTransparencyEnabled(void) {
    ASAdditionsLogCall("_AXInterfaceGetReduceTransparencyEnabled", "");
    return atomic_load(&g_ax_reduce_transparency) ? 1 : 0;
}
void _AXInterfaceSetReduceTransparencyEnabled(Boolean enabled) {
    ASAdditionsLogCall("_AXInterfaceSetReduceTransparencyEnabled", "%u", (unsigned)enabled);
    atomic_store(&g_ax_reduce_transparency, enabled != 0);
}

/* ============================================================================
 * 5. Process Manager (PSN <-> PID), CoreDrag & Universal Access Zoom
 * ============================================================================ */

#define AS_MAX_PROCS 32

typedef struct ASProcEntry {
    bool used;
    ProcessSerialNumber psn;
    pid_t pid;
} ASProcEntry;

static ASProcEntry g_procs[AS_MAX_PROCS];
static uint32_t g_next_low_psn = 2U;
static ProcessSerialNumber g_front_psn = { 0U, 2U };
static Boolean g_is_daemon = 0;
static pthread_mutex_t g_proc_mutex = PTHREAD_MUTEX_INITIALIZER;

static void as_ensure_self_registered_locked(void) {
    if (!g_procs[0].used) {
        g_procs[0].used = true;
        g_procs[0].psn = (ProcessSerialNumber){ 0U, 2U };
        g_procs[0].pid = getpid();
        g_front_psn = g_procs[0].psn;
    }
}

OSStatus _RegisterApplication(const void *infoDict, ProcessSerialNumber *outPSN) {
    (void)infoDict;
    ASAdditionsLogCall("_RegisterApplication", "");
    pthread_mutex_lock(&g_proc_mutex);
    as_ensure_self_registered_locked();
    ProcessSerialNumber psn = g_procs[0].psn;
    if (outPSN) *outPSN = psn;
    pthread_mutex_unlock(&g_proc_mutex);
    return 0;
}

OSStatus GetCurrentProcess(ProcessSerialNumber *outPSN) {
    ASAdditionsLogCall("GetCurrentProcess", "");
    if (!outPSN) return -50;
    pthread_mutex_lock(&g_proc_mutex);
    as_ensure_self_registered_locked();
    *outPSN = g_procs[0].psn;
    pthread_mutex_unlock(&g_proc_mutex);
    return 0;
}

OSStatus GetFrontProcess(ProcessSerialNumber *outPSN) {
    ASAdditionsLogCall("GetFrontProcess", "");
    if (!outPSN) return -50;
    pthread_mutex_lock(&g_proc_mutex);
    as_ensure_self_registered_locked();
    *outPSN = g_front_psn;
    pthread_mutex_unlock(&g_proc_mutex);
    return 0;
}

OSStatus GetProcessPID(const ProcessSerialNumber *psn, pid_t *outPID) {
    ASAdditionsLogCall("GetProcessPID", "psn=(%u,%u)",
                       psn ? psn->highLongOfPSN : 0U, psn ? psn->lowLongOfPSN : 0U);
    if (!psn || !outPID) return -50;
    pthread_mutex_lock(&g_proc_mutex);
    as_ensure_self_registered_locked();
    if (psn->highLongOfPSN == 0U && psn->lowLongOfPSN == 2U) {
        *outPID = g_procs[0].pid;
        pthread_mutex_unlock(&g_proc_mutex);
        return 0;
    }
    for (size_t i = 0; i < AS_MAX_PROCS; ++i) {
        if (g_procs[i].used &&
            g_procs[i].psn.highLongOfPSN == psn->highLongOfPSN &&
            g_procs[i].psn.lowLongOfPSN == psn->lowLongOfPSN) {
            *outPID = g_procs[i].pid;
            pthread_mutex_unlock(&g_proc_mutex);
            return 0;
        }
    }
    pthread_mutex_unlock(&g_proc_mutex);
    (void)g_next_low_psn;
    return -600; /* procNotFound */
}

OSStatus _SetFrontProcessWithOptions(const ProcessSerialNumber *psn, uint32_t options) {
    ASAdditionsLogCall("_SetFrontProcessWithOptions", "opts=0x%x", options);
    if (!psn) return -50;
    pthread_mutex_lock(&g_proc_mutex);
    as_ensure_self_registered_locked();
    g_front_psn = *psn;
    pthread_mutex_unlock(&g_proc_mutex);
    return 0;
}

Boolean GetApplicationIsDaemon(void) {
    ASAdditionsLogCall("GetApplicationIsDaemon", "");
    return g_is_daemon;
}

void SetApplicationIsDaemon(Boolean isDaemon) {
    g_is_daemon = isDaemon ? 1 : 0;
}

/* CoreDrag */
struct __CoreDrag {
    uint32_t magic;
    uint32_t drag_id;
    uint32_t behaviors;
};

static CoreDragRef g_current_drag = NULL;
static pthread_mutex_t g_drag_mutex = PTHREAD_MUTEX_INITIALIZER;

CoreDragRef CoreDragCreate(uint32_t dragId) {
    ASAdditionsLogCall("CoreDragCreate", "id=%u", dragId);
    struct __CoreDrag *d = (struct __CoreDrag *)calloc(1, sizeof(struct __CoreDrag));
    if (!d) return NULL;
    d->magic = AS_MAGIC_COREDRAG;
    d->drag_id = dragId ? dragId : 1U;
    d->behaviors = 0U;
    pthread_mutex_lock(&g_drag_mutex);
    g_current_drag = d;
    pthread_mutex_unlock(&g_drag_mutex);
    return d;
}

CoreDragRef CoreDragGetCurrentDrag(void) {
    ASAdditionsLogCall("CoreDragGetCurrentDrag", "");
    pthread_mutex_lock(&g_drag_mutex);
    CoreDragRef d = g_current_drag;
    pthread_mutex_unlock(&g_drag_mutex);
    return d;
}

OSStatus CoreDragChangeBehaviors(CoreDragRef drag, uint32_t setBehaviors, uint32_t clearBehaviors) {
    ASAdditionsLogCall("CoreDragChangeBehaviors", "drag=%p +0x%x -0x%x", (void *)drag, setBehaviors, clearBehaviors);
    pthread_mutex_lock(&g_drag_mutex);
    CoreDragRef target = drag ? drag : g_current_drag;
    if (!target || target->magic != AS_MAGIC_COREDRAG) {
        pthread_mutex_unlock(&g_drag_mutex);
        return -50;
    }
    target->behaviors = (target->behaviors | setBehaviors) & ~clearBehaviors;
    pthread_mutex_unlock(&g_drag_mutex);
    return 0;
}

uint32_t CoreDragGetBehaviors(CoreDragRef drag) {
    return (drag && drag->magic == AS_MAGIC_COREDRAG) ? drag->behaviors : 0U;
}

void CoreDragDispose(CoreDragRef drag) {
    if (!drag || drag->magic != AS_MAGIC_COREDRAG) return;
    pthread_mutex_lock(&g_drag_mutex);
    if (g_current_drag == drag) g_current_drag = NULL;
    drag->magic = 0;
    pthread_mutex_unlock(&g_drag_mutex);
    free(drag);
}

/* Universal Access Zoom */
static atomic_bool g_ua_zoom_enabled = false;
static AXRect g_ua_last_focus = {{0.0, 0.0}, {0.0, 0.0}};
static pthread_mutex_t g_ua_mutex = PTHREAD_MUTEX_INITIALIZER;

Boolean UAZoomEnabled(void) {
    ASAdditionsLogCall("UAZoomEnabled", "");
    return atomic_load(&g_ua_zoom_enabled) ? 1 : 0;
}

void UAZoomSetEnabled(Boolean enabled) {
    atomic_store(&g_ua_zoom_enabled, enabled != 0);
}

OSStatus UAZoomChangeFocus(const AXRect *inRect, const AXRect *inHighlightRect, uint32_t inType) {
    (void)inHighlightRect;
    ASAdditionsLogCall("UAZoomChangeFocus", "type=%u", inType);
    if (!inRect) return -50;
    pthread_mutex_lock(&g_ua_mutex);
    g_ua_last_focus = *inRect;
    pthread_mutex_unlock(&g_ua_mutex);
    return 0;
}

AXRect UAZoomGetLastFocusRect(void) {
    pthread_mutex_lock(&g_ua_mutex);
    AXRect r = g_ua_last_focus;
    pthread_mutex_unlock(&g_ua_mutex);
    return r;
}
