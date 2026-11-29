#ifndef LUMENWING_ASSERTIONSERVICES_ADDITIONS_H
#define LUMENWING_ASSERTIONSERVICES_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct BKSWatchdogAssertion *BKSWatchdogAssertionRef;
typedef struct BKSProcessAssertionObj *BKSProcessAssertionRef;
typedef struct BKSApplicationStateMonitorObj *BKSApplicationStateMonitorRef;
typedef struct RBSProcessHandleObj *RBSProcessHandleRef;

/* Application states matching BKSApplicationStateMonitor.h */
enum {
    BKSApplicationStateUnknown           = 0,
    BKSApplicationStateTerminated        = 1,
    BKSApplicationStateBackgroundTask    = 2,
    BKSApplicationStateBackgroundRunning = 4,
    BKSApplicationStateForegroundRunning = 8
};

/* Exported Objective-C class symbols */
extern struct ASObjCClassStub OBJC_CLASS_$_BKSProcessAssertion;
extern struct ASObjCClassStub OBJC_METACLASS_$_BKSProcessAssertion;
extern struct ASObjCClassStub OBJC_CLASS_$_BKSApplication;
extern struct ASObjCClassStub OBJC_METACLASS_$_BKSApplication;
extern struct ASObjCClassStub OBJC_CLASS_$_BKSApplicationStateMonitor;
extern struct ASObjCClassStub OBJC_METACLASS_$_BKSApplicationStateMonitor;
extern struct ASObjCClassStub OBJC_CLASS_$_RBSProcessHandle;
extern struct ASObjCClassStub OBJC_METACLASS_$_RBSProcessHandle;

/* 1. BKSWatchdogAssertionCreateForPID (Audit Rank #13 Xcode symbol) */
BKSWatchdogAssertionRef BKSWatchdogAssertionCreateForPID(pid_t pid);
bool BKSWatchdogAssertionIsValid(BKSWatchdogAssertionRef assertion);
pid_t BKSWatchdogAssertionGetPID(BKSWatchdogAssertionRef assertion);
void BKSWatchdogAssertionInvalidate(BKSWatchdogAssertionRef assertion);
void BKSWatchdogAssertionRelease(BKSWatchdogAssertionRef assertion);

/* 2. BKSProcessAssertion (Simulator & companion process lifetime assertions) */
BKSProcessAssertionRef BKSProcessAssertion_initWithPID(
    pid_t pid,
    uint32_t flags,
    uint32_t reason,
    const char *name,
    void (*acquisition_handler)(bool acquired)
);
BKSProcessAssertionRef BKSProcessAssertion_initWithBundleID(
    const char *bundle_id,
    uint32_t flags,
    uint32_t reason,
    const char *name,
    void (*acquisition_handler)(bool acquired)
);
bool BKSProcessAssertion_acquire(BKSProcessAssertionRef assertion);
void BKSProcessAssertion_invalidate(BKSProcessAssertionRef assertion);
bool BKSProcessAssertion_isValid(BKSProcessAssertionRef assertion);
uint32_t BKSProcessAssertion_flags(BKSProcessAssertionRef assertion);
uint32_t BKSProcessAssertion_reason(BKSProcessAssertionRef assertion);
const char *BKSProcessAssertion_name(BKSProcessAssertionRef assertion);
void BKSProcessAssertion_release(BKSProcessAssertionRef assertion);

/* 3. BKSApplication / BKSApplicationStateMonitor */
BKSApplicationStateMonitorRef BKSApplicationStateMonitor_create(void);
uint32_t BKSApplicationStateMonitor_applicationStateForBundleID(
    BKSApplicationStateMonitorRef mon,
    const char *bundle_id
);
uint32_t BKSApplicationStateMonitor_mostElevatedStateForPID(
    BKSApplicationStateMonitorRef mon,
    pid_t pid
);
void BKSApplicationStateMonitor_setApplicationState(
    BKSApplicationStateMonitorRef mon,
    const char *bundle_id,
    pid_t pid,
    uint32_t state
);
void BKSApplicationStateMonitor_invalidate(BKSApplicationStateMonitorRef mon);
void BKSApplicationStateMonitor_release(BKSApplicationStateMonitorRef mon);

/* 4. RBSProcessHandle (RunningBoardServices / AssertionServices bridge) */
RBSProcessHandleRef RBSProcessHandle_currentProcess(void);
RBSProcessHandleRef RBSProcessHandle_handleForPID(pid_t pid, const char *bundle_id);
pid_t RBSProcessHandle_pid(RBSProcessHandleRef handle);
const char *RBSProcessHandle_name(RBSProcessHandleRef handle);
const char *RBSProcessHandle_bundleIdentifier(RBSProcessHandleRef handle);
bool RBSProcessHandle_isValid(RBSProcessHandleRef handle);
bool RBSProcessHandle_isDaemon(RBSProcessHandleRef handle);
void RBSProcessHandle_release(RBSProcessHandleRef handle);

uint64_t as_stub_logged_calls(void);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_ASSERTIONSERVICES_ADDITIONS_H */
