#define _GNU_SOURCE
#include "assertion_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static int g_cb_count = 0;
static void on_acquired(bool ok) {
    if (ok) g_cb_count++;
}

int main(void) {
    /* 1. BKSWatchdogAssertionCreateForPID (Audit Rank #13) */
    assert(BKSWatchdogAssertionCreateForPID(0) == NULL);
    BKSWatchdogAssertionRef wd = BKSWatchdogAssertionCreateForPID(4242);
    assert(wd != NULL);
    assert(BKSWatchdogAssertionIsValid(wd) == true);
    assert(BKSWatchdogAssertionGetPID(wd) == 4242);
    BKSWatchdogAssertionInvalidate(wd);
    assert(BKSWatchdogAssertionIsValid(wd) == false);
    BKSWatchdogAssertionRelease(wd);

    /* 2. BKSProcessAssertion PID & BundleID lifecycle */
    BKSProcessAssertionRef pa = BKSProcessAssertion_initWithPID(
        4242, 0xF, 4 /* FinishTask */, "XcodeBuildTask", on_acquired);
    assert(pa != NULL && g_cb_count == 1);
    assert(BKSProcessAssertion_isValid(pa) == true);
    assert(BKSProcessAssertion_flags(pa) == 0xF);
    assert(BKSProcessAssertion_reason(pa) == 4);
    assert(strcmp(BKSProcessAssertion_name(pa), "XcodeBuildTask") == 0);
    BKSProcessAssertion_invalidate(pa);
    assert(BKSProcessAssertion_isValid(pa) == false);
    assert(BKSProcessAssertion_acquire(pa) == false);
    BKSProcessAssertion_release(pa);

    BKSProcessAssertionRef ba = BKSProcessAssertion_initWithBundleID(
        "com.preinfection.SwiftUIApp", 0x3, 7, NULL, on_acquired);
    assert(ba != NULL && g_cb_count == 2);
    BKSProcessAssertion_release(ba);

    /* 3. BKSApplicationStateMonitor */
    BKSApplicationStateMonitorRef mon = BKSApplicationStateMonitor_create();
    assert(BKSApplicationStateMonitor_applicationStateForBundleID(mon, "com.apple.Preferences") ==
           BKSApplicationStateForegroundRunning);
    BKSApplicationStateMonitor_setApplicationState(
        mon, "com.preinfection.SwiftUIApp", 5150, BKSApplicationStateBackgroundRunning);
    assert(BKSApplicationStateMonitor_applicationStateForBundleID(mon, "com.preinfection.SwiftUIApp") ==
           BKSApplicationStateBackgroundRunning);
    assert(BKSApplicationStateMonitor_mostElevatedStateForPID(mon, 5150) ==
           BKSApplicationStateBackgroundRunning);
    BKSApplicationStateMonitor_invalidate(mon);
    assert(BKSApplicationStateMonitor_mostElevatedStateForPID(mon, 5150) ==
           BKSApplicationStateUnknown);
    BKSApplicationStateMonitor_release(mon);

    /* 4. RBSProcessHandle */
    RBSProcessHandleRef self_h = RBSProcessHandle_currentProcess();
    assert(self_h != NULL);
    assert(RBSProcessHandle_pid(self_h) == getpid());
    assert(strcmp(RBSProcessHandle_bundleIdentifier(self_h), "com.apple.dt.Xcode") == 0);
    assert(strcmp(RBSProcessHandle_name(self_h), "Xcode") == 0);
    assert(RBSProcessHandle_isValid(self_h) == true);
    assert(RBSProcessHandle_isDaemon(self_h) == false);
    RBSProcessHandle_release(self_h);

    /* 5. Verify exported C & ObjC symbols via dlsym */
    void *h = dlopen("./libAssertionServices_additions.so", RTLD_NOW);
    assert(h != NULL);
    const char *syms[5] = {
        "BKSWatchdogAssertionCreateForPID",
        "OBJC_CLASS_$_BKSProcessAssertion",
        "OBJC_CLASS_$_BKSApplication",
        "OBJC_CLASS_$_BKSApplicationStateMonitor",
        "OBJC_CLASS_$_RBSProcessHandle",
    };
    for (int i = 0; i < 5; i++) {
        assert(dlsym(h, syms[i]) != NULL);
    }
    dlclose(h);

    assert(as_stub_logged_calls() >= 8);
    printf("PASS: AssertionServices.framework gap-stubs verified (%llu logged calls, BKSWatchdog + 4 ObjC process classes).\n",
           (unsigned long long)as_stub_logged_calls());
    return 0;
}
