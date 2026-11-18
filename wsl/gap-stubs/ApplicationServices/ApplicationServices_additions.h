#ifndef APPLICATIONSERVICES_ADDITIONS_H
#define APPLICATIONSERVICES_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * ApplicationServices / HIServices / Accessibility Core ABI Types
 * ============================================================================ */

typedef int32_t OSStatus;
typedef int32_t AXError;
typedef uint32_t AXValueType;
typedef uint32_t AXCopyMultipleAttributeOptions;
typedef unsigned long CFTypeID;
typedef long CFIndex;
typedef uint8_t Boolean;

enum {
    kAXErrorSuccess                         = 0,
    kAXErrorFailure                         = -25200,
    kAXErrorIllegalArgument                 = -25201,
    kAXErrorInvalidUIElement                = -25202,
    kAXErrorInvalidUIElementObserver        = -25203,
    kAXErrorCannotComplete                  = -25204,
    kAXErrorAttributeUnsupported            = -25205,
    kAXErrorActionUnsupported               = -25206,
    kAXErrorNotificationUnsupported         = -25207,
    kAXErrorNotImplemented                  = -25208,
    kAXErrorNotificationAlreadyRegistered   = -25209,
    kAXErrorNotificationNotRegistered       = -25210,
    kAXErrorAPIDisabled                     = -25211,
    kAXErrorNoValue                         = -25212,
    kAXErrorParameterizedAttributeUnsupported = -25213
};

enum {
    kAXValueTypeIllegal  = 0,
    kAXValueTypeCGPoint  = 1,
    kAXValueTypeCGSize   = 2,
    kAXValueTypeCGRect   = 3,
    kAXValueTypeCFRange  = 4,
    kAXValueTypeAXError  = 5
};

enum {
    kAXCopyMultipleAttributeOptionStopOnError = 0x1U
};

enum {
    kUAZoomFocusTypeOther         = 0,
    kUAZoomFocusTypeInsertionPoint = 1
};

typedef struct AXPoint {
    double x;
    double y;
} AXPoint;

typedef struct AXSize {
    double width;
    double height;
} AXSize;

typedef struct AXRect {
    AXPoint origin;
    AXSize size;
} AXRect;

typedef struct AXRange {
    long location;
    long length;
} AXRange;

typedef struct ProcessSerialNumber {
    uint32_t highLongOfPSN;
    uint32_t lowLongOfPSN;
} ProcessSerialNumber;

typedef struct __AXValue *AXValueRef;
typedef struct __AXUIElement *AXUIElementRef;
typedef struct __AXObserver *AXObserverRef;
typedef struct __AXRemoteToken *AXRemoteTokenRef;
typedef struct __CoreDrag *CoreDragRef;

typedef void (*AXObserverCallback)(AXObserverRef observer,
                                   AXUIElementRef element,
                                   const char *notification,
                                   void *refcon);

/* ============================================================================
 * Diagnostic Call Logger
 * ============================================================================ */

void ASAdditionsSetLogStderr(bool enabled);
uint64_t ASAdditionsGetLoggedCallCount(void);
const char *ASAdditionsGetLastLoggedFunction(void);
void ASAdditionsLogCall(const char *func, const char *fmt, ...);

/* ============================================================================
 * Exported Accessibility Notification & Hierarchy Constants
 * ============================================================================ */

extern const char * const kAXInterfaceDifferentiateWithoutColorStatusDidChangeNotification;
extern const char * const kAXInterfaceIncreaseContrastStatusDidChangeNotification;
extern const char * const kAXInterfaceReduceMotionStatusDidChangeNotification;
extern const char * const kAXInterfaceReduceTransparencyStatusDidChangeNotification;

extern const char * const kAXUIElementCopyHierarchyArrayAttributesKey;
extern const char * const kAXUIElementCopyHierarchyMaxArrayCountKey;
extern const char * const kAXUIElementCopyHierarchyResultValueKey;
extern const char * const kAXUIElementCopyHierarchyReturnAttributeErrorsKey;
extern const char * const kAXUIElementCopyHierarchySkipInspectionForAttributesKey;
extern const char * const kAXUIElementCopyHierarchyTruncateStringsKey;

extern const char * const kAXRoleAttribute;
extern const char * const kAXTitleAttribute;
extern const char * const kAXValueAttribute;
extern const char * const kAXPositionAttribute;
extern const char * const kAXSizeAttribute;
extern const char * const kAXEnabledAttribute;
extern const char * const kAXFocusedAttribute;
extern const char * const kAXParentAttribute;
extern const char * const kAXChildrenAttribute;
extern const char * const kAXWindowAttribute;

/* ============================================================================
 * 1. AXValue Typed Geometry/Range Boxing
 * ============================================================================ */

CFTypeID AXValueGetTypeID(void);
AXValueRef AXValueCreate(AXValueType theType, const void *valuePtr);
AXValueType AXValueGetType(AXValueRef value);
Boolean AXValueGetValue(AXValueRef value, AXValueType theType, void *valuePtr);
AXValueRef AXValueRetain(AXValueRef value);
void AXValueRelease(AXValueRef value);

/* ============================================================================
 * 2. AXUIElement Hierarchy, Hit-Testing & Remote Tokens
 * ============================================================================ */

CFTypeID AXUIElementGetTypeID(void);
Boolean AXIsProcessTrusted(void);
Boolean AXIsProcessTrustedWithOptions(const void *options);
uint32_t _AXGetClientForCurrentRequestUntrusted(void);

AXUIElementRef AXUIElementCreateSystemWide(void);
AXUIElementRef AXUIElementCreateApplication(pid_t pid);
AXUIElementRef AXUIElementCreateChild(AXUIElementRef parent,
                                      const char *role,
                                      const char *title,
                                      AXRect frame,
                                      Boolean ignored);
AXUIElementRef AXUIElementRetain(AXUIElementRef element);
void AXUIElementRelease(AXUIElementRef element);

AXError AXUIElementSetAttributeValue(AXUIElementRef element, const char *attribute, const void *value);
AXError AXUIElementCopyAttributeValue(AXUIElementRef element, const char *attribute, const void **valueOut);
AXError AXUIElementCopyMultipleAttributeValues(AXUIElementRef element,
                                               const char * const *attributes,
                                               size_t count,
                                               AXCopyMultipleAttributeOptions options,
                                               const void **valuesOut);
AXError AXUIElementCopyParameterizedAttributeValue(AXUIElementRef element,
                                                   const char *parameterizedAttribute,
                                                   const void *parameter,
                                                   const void **resultOut);
AXError AXUIElementCopyHierarchy(AXUIElementRef element,
                                 const void *options,
                                 void **hierarchyOut);

AXError _AXUIElementCopyElementAtPositionIncludeIgnored(AXUIElementRef context,
                                                        float x,
                                                        float y,
                                                        Boolean includeIgnored,
                                                        AXUIElementRef *elementOut);
AXError _AXUIElementGetActualPid(AXUIElementRef element, pid_t *pidOut);
AXError _AXUIElementGetWindow(AXUIElementRef element, uint32_t *windowIdOut);
void AXUIElementSetWindowId(AXUIElementRef element, uint32_t windowId);
const void *_AXUIElementGetData(AXUIElementRef element);

AXRemoteTokenRef _AXUIElementRemoteTokenCreate(pid_t pid, uint32_t windowId, uint64_t elementUid);
AXUIElementRef _AXUIElementCreateWithRemoteToken(AXRemoteTokenRef token);
void AXRemoteTokenRelease(AXRemoteTokenRef token);

/* ============================================================================
 * 3. AXObserver Notification Center
 * ============================================================================ */

CFTypeID AXObserverGetTypeID(void);
AXError AXObserverCreate(pid_t application, AXObserverCallback callback, AXObserverRef *outObserver);
void *AXObserverGetRunLoopSource(AXObserverRef observer);
AXError AXObserverAddNotification(AXObserverRef observer,
                                  AXUIElementRef element,
                                  const char *notification,
                                  void *refcon);
AXError AXObserverRemoveNotification(AXObserverRef observer,
                                     AXUIElementRef element,
                                     const char *notification);
size_t AXNotifyElement(AXUIElementRef element, const char *notification);
void AXObserverRelease(AXObserverRef observer);

/* ============================================================================
 * 4. _AXInterface Accessibility Display Settings
 * ============================================================================ */

Boolean _AXInterfaceGetDifferentiateWithoutColorEnabled(void);
void _AXInterfaceSetDifferentiateWithoutColorEnabled(Boolean enabled);
Boolean _AXInterfaceGetIncreaseContrastEnabled(void);
void _AXInterfaceSetIncreaseContrastEnabled(Boolean enabled);
Boolean _AXInterfaceGetReduceMotionEnabled(void);
void _AXInterfaceSetReduceMotionEnabled(Boolean enabled);
Boolean _AXInterfaceGetReduceTransparencyEnabled(void);
void _AXInterfaceSetReduceTransparencyEnabled(Boolean enabled);

/* ============================================================================
 * 5. Process Manager (PSN <-> PID), CoreDrag & Universal Access Zoom
 * ============================================================================ */

OSStatus _RegisterApplication(const void *infoDict, ProcessSerialNumber *outPSN);
OSStatus GetCurrentProcess(ProcessSerialNumber *outPSN);
OSStatus GetFrontProcess(ProcessSerialNumber *outPSN);
OSStatus GetProcessPID(const ProcessSerialNumber *psn, pid_t *outPID);
OSStatus _SetFrontProcessWithOptions(const ProcessSerialNumber *psn, uint32_t options);
Boolean GetApplicationIsDaemon(void);
void SetApplicationIsDaemon(Boolean isDaemon);

CoreDragRef CoreDragCreate(uint32_t dragId);
CoreDragRef CoreDragGetCurrentDrag(void);
OSStatus CoreDragChangeBehaviors(CoreDragRef drag, uint32_t setBehaviors, uint32_t clearBehaviors);
uint32_t CoreDragGetBehaviors(CoreDragRef drag);
void CoreDragDispose(CoreDragRef drag);

Boolean UAZoomEnabled(void);
void UAZoomSetEnabled(Boolean enabled);
OSStatus UAZoomChangeFocus(const AXRect *inRect, const AXRect *inHighlightRect, uint32_t inType);
AXRect UAZoomGetLastFocusRect(void);

#ifdef __cplusplus
}
#endif

#endif /* APPLICATIONSERVICES_ADDITIONS_H */
