#define _GNU_SOURCE
#include "assertion_additions.h"

#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static uint64_t g_as_calls = 0;

static void as_log(const char *fn, const char *fmt, ...) {
    __atomic_add_fetch(&g_as_calls, 1, __ATOMIC_RELAXED);
    const char *quiet = getenv("LUMENWING_ASSERTION_LOG");
    if (quiet && strcmp(quiet, "0") == 0) return;
    char buf[384];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    fprintf(stderr, "[AssertionServices-stub] %s(%s)\n", fn, buf);
}

uint64_t as_stub_logged_calls(void) {
    return __atomic_load_n(&g_as_calls, __ATOMIC_RELAXED);
}

struct ASObjCClassStub {
    void *isa;
    void *superclass;
    void *cache_buckets;
    uint64_t cache_mask;
    uintptr_t data_bits;
    const char *class_name;
};

#define DEFINE_AS_OBJC_CLASS(cls)                                                \
    struct ASObjCClassStub OBJC_METACLASS_$_##cls = {                            \
        &OBJC_METACLASS_$_##cls, NULL, NULL, 0, 0, #cls                          \
    };                                                                           \
    struct ASObjCClassStub OBJC_CLASS_$_##cls = {                                \
        &OBJC_METACLASS_$_##cls, NULL, NULL, 0, 0, #cls                          \
    }

DEFINE_AS_OBJC_CLASS(BKSProcessAssertion);
DEFINE_AS_OBJC_CLASS(BKSApplication);
DEFINE_AS_OBJC_CLASS(BKSApplicationStateMonitor);
DEFINE_AS_OBJC_CLASS(RBSProcessHandle);

__attribute__((constructor))
static void as_register_objc_classes_if_present(void) {
    typedef void *(*pfn_getClass)(const char *);
    typedef void *(*pfn_allocPair)(void *, const char *, size_t);
    typedef void (*pfn_regPair)(void *);
    pfn_getClass get_cls = (pfn_getClass)dlsym(RTLD_DEFAULT, "objc_getClass");
    pfn_allocPair alloc_pair = (pfn_allocPair)dlsym(RTLD_DEFAULT, "objc_allocateClassPair");
    pfn_regPair reg_pair = (pfn_regPair)dlsym(RTLD_DEFAULT, "objc_registerClassPair");
    if (!get_cls || !alloc_pair || !reg_pair) return;

    void *ns_object = get_cls("NSObject");
    if (!ns_object) return;
    const char *names[4] = {
        "BKSProcessAssertion",
        "BKSApplication",
        "BKSApplicationStateMonitor",
        "RBSProcessHandle",
    };
    for (int i = 0; i < 4; i++) {
        if (!get_cls(names[i])) {
            void *pair = alloc_pair(ns_object, names[i], 0);
            if (pair) reg_pair(pair);
        }
    }
}

/* ==========================================================================
 * 1. BKSWatchdogAssertionCreateForPID
 * ========================================================================== */

struct BKSWatchdogAssertion {
    int32_t rc;
    pid_t pid;
    bool valid;
    uint64_t id;
};

BKSWatchdogAssertionRef BKSWatchdogAssertionCreateForPID(pid_t pid) {
    static uint64_t g_wd_seq = 1000;
    as_log("BKSWatchdogAssertionCreateForPID", "pid=%d", (int)pid);
    if (pid <= 0) return NULL;
    BKSWatchdogAssertionRef a = (BKSWatchdogAssertionRef)calloc(1, sizeof(struct BKSWatchdogAssertion));
    if (!a) return NULL;
    a->rc = 1;
    a->pid = pid;
    a->valid = true;
    a->id = __atomic_add_fetch(&g_wd_seq, 1, __ATOMIC_RELAXED);
    return a;
}

bool BKSWatchdogAssertionIsValid(BKSWatchdogAssertionRef assertion) {
    return assertion ? assertion->valid : false;
}

pid_t BKSWatchdogAssertionGetPID(BKSWatchdogAssertionRef assertion) {
    return assertion ? assertion->pid : -1;
}

void BKSWatchdogAssertionInvalidate(BKSWatchdogAssertionRef assertion) {
    as_log("BKSWatchdogAssertionInvalidate", "assertion=%p", (const void *)assertion);
    if (assertion) assertion->valid = false;
}

void BKSWatchdogAssertionRelease(BKSWatchdogAssertionRef assertion) {
    if (!assertion) return;
    if (__atomic_sub_fetch(&assertion->rc, 1, __ATOMIC_ACQ_REL) <= 0) {
        free(assertion);
    }
}

/* ==========================================================================
 * 2. BKSProcessAssertion
 * ========================================================================== */

struct BKSProcessAssertionObj {
    pid_t pid;
    char bundle_id[128];
    uint32_t flags;
    uint32_t reason;
    char name[128];
    bool acquired;
    bool invalidated;
    void (*handler)(bool);
};

BKSProcessAssertionRef BKSProcessAssertion_initWithPID(
    pid_t pid,
    uint32_t flags,
    uint32_t reason,
    const char *name,
    void (*acquisition_handler)(bool acquired)
) {
    as_log("BKSProcessAssertion_initWithPID", "pid=%d flags=0x%x reason=%u name=%s",
           (int)pid, flags, reason, name ? name : "NULL");
    if (pid <= 0) return NULL;
    BKSProcessAssertionRef a = (BKSProcessAssertionRef)calloc(1, sizeof(struct BKSProcessAssertionObj));
    if (!a) return NULL;
    a->pid = pid;
    a->flags = flags;
    a->reason = reason;
    snprintf(a->name, sizeof(a->name), "%s", name ? name : "XcodeProcessAssertion");
    a->handler = acquisition_handler;
    a->acquired = true;
    if (a->handler) a->handler(true);
    return a;
}

BKSProcessAssertionRef BKSProcessAssertion_initWithBundleID(
    const char *bundle_id,
    uint32_t flags,
    uint32_t reason,
    const char *name,
    void (*acquisition_handler)(bool acquired)
) {
    as_log("BKSProcessAssertion_initWithBundleID", "bundle=%s flags=0x%x reason=%u",
           bundle_id ? bundle_id : "NULL", flags, reason);
    if (!bundle_id || !*bundle_id) return NULL;
    BKSProcessAssertionRef a = (BKSProcessAssertionRef)calloc(1, sizeof(struct BKSProcessAssertionObj));
    if (!a) return NULL;
    snprintf(a->bundle_id, sizeof(a->bundle_id), "%s", bundle_id);
    a->flags = flags;
    a->reason = reason;
    snprintf(a->name, sizeof(a->name), "%s", name ? name : bundle_id);
    a->handler = acquisition_handler;
    a->acquired = true;
    if (a->handler) a->handler(true);
    return a;
}

bool BKSProcessAssertion_acquire(BKSProcessAssertionRef assertion) {
    as_log("BKSProcessAssertion_acquire", "assertion=%p", (const void *)assertion);
    if (!assertion || assertion->invalidated) return false;
    assertion->acquired = true;
    if (assertion->handler) assertion->handler(true);
    return true;
}

void BKSProcessAssertion_invalidate(BKSProcessAssertionRef assertion) {
    as_log("BKSProcessAssertion_invalidate", "assertion=%p", (const void *)assertion);
    if (!assertion) return;
    assertion->acquired = false;
    assertion->invalidated = true;
}

bool BKSProcessAssertion_isValid(BKSProcessAssertionRef assertion) {
    return assertion ? (assertion->acquired && !assertion->invalidated) : false;
}

uint32_t BKSProcessAssertion_flags(BKSProcessAssertionRef assertion) {
    return assertion ? assertion->flags : 0;
}

uint32_t BKSProcessAssertion_reason(BKSProcessAssertionRef assertion) {
    return assertion ? assertion->reason : 0;
}

const char *BKSProcessAssertion_name(BKSProcessAssertionRef assertion) {
    return assertion ? assertion->name : NULL;
}

void BKSProcessAssertion_release(BKSProcessAssertionRef assertion) {
    free(assertion);
}

/* ==========================================================================
 * 3. BKSApplication / BKSApplicationStateMonitor
 * ========================================================================== */

typedef struct ASAppEntry {
    char bundle_id[128];
    pid_t pid;
    uint32_t state;
} ASAppEntry;

struct BKSApplicationStateMonitorObj {
    bool active;
    size_t count;
    ASAppEntry entries[32];
};

BKSApplicationStateMonitorRef BKSApplicationStateMonitor_create(void) {
    as_log("BKSApplicationStateMonitor_create", "init");
    BKSApplicationStateMonitorRef m = (BKSApplicationStateMonitorRef)calloc(
        1, sizeof(struct BKSApplicationStateMonitorObj));
    if (m) m->active = true;
    return m;
}

void BKSApplicationStateMonitor_setApplicationState(
    BKSApplicationStateMonitorRef mon,
    const char *bundle_id,
    pid_t pid,
    uint32_t state
) {
    as_log("BKSApplicationStateMonitor_setApplicationState", "bundle=%s pid=%d state=%u",
           bundle_id ? bundle_id : "NULL", (int)pid, state);
    if (!mon || !mon->active || !bundle_id) return;
    for (size_t i = 0; i < mon->count; i++) {
        if (strcmp(mon->entries[i].bundle_id, bundle_id) == 0) {
            mon->entries[i].pid = pid;
            mon->entries[i].state = state;
            return;
        }
    }
    if (mon->count < 32) {
        snprintf(mon->entries[mon->count].bundle_id, sizeof(mon->entries[0].bundle_id), "%s", bundle_id);
        mon->entries[mon->count].pid = pid;
        mon->entries[mon->count].state = state;
        mon->count++;
    }
}

uint32_t BKSApplicationStateMonitor_applicationStateForBundleID(
    BKSApplicationStateMonitorRef mon,
    const char *bundle_id
) {
    as_log("BKSApplicationStateMonitor_applicationStateForBundleID", "bundle=%s",
           bundle_id ? bundle_id : "NULL");
    if (!mon || !mon->active || !bundle_id) return BKSApplicationStateUnknown;
    for (size_t i = 0; i < mon->count; i++) {
        if (strcmp(mon->entries[i].bundle_id, bundle_id) == 0) {
            return mon->entries[i].state;
        }
    }
    return BKSApplicationStateForegroundRunning;
}

uint32_t BKSApplicationStateMonitor_mostElevatedStateForPID(
    BKSApplicationStateMonitorRef mon,
    pid_t pid
) {
    as_log("BKSApplicationStateMonitor_mostElevatedStateForPID", "pid=%d", (int)pid);
    if (!mon || !mon->active || pid <= 0) return BKSApplicationStateUnknown;
    for (size_t i = 0; i < mon->count; i++) {
        if (mon->entries[i].pid == pid) return mon->entries[i].state;
    }
    return BKSApplicationStateForegroundRunning;
}

void BKSApplicationStateMonitor_invalidate(BKSApplicationStateMonitorRef mon) {
    as_log("BKSApplicationStateMonitor_invalidate", "mon=%p", (const void *)mon);
    if (mon) mon->active = false;
}

void BKSApplicationStateMonitor_release(BKSApplicationStateMonitorRef mon) {
    free(mon);
}

/* ==========================================================================
 * 4. RBSProcessHandle
 * ========================================================================== */

struct RBSProcessHandleObj {
    int32_t rc;
    pid_t pid;
    char name[128];
    char bundle_id[128];
    bool is_daemon;
    bool valid;
};

RBSProcessHandleRef RBSProcessHandle_handleForPID(pid_t pid, const char *bundle_id) {
    as_log("RBSProcessHandle_handleForPID", "pid=%d bundle=%s",
           (int)pid, bundle_id ? bundle_id : "NULL");
    if (pid <= 0) return NULL;
    RBSProcessHandleRef h = (RBSProcessHandleRef)calloc(1, sizeof(struct RBSProcessHandleObj));
    if (!h) return NULL;
    h->rc = 1;
    h->pid = pid;
    snprintf(h->bundle_id, sizeof(h->bundle_id), "%s",
             bundle_id ? bundle_id : "com.apple.dt.Xcode");
    const char *dot = strrchr(h->bundle_id, '.');
    snprintf(h->name, sizeof(h->name), "%s", dot ? (dot + 1) : h->bundle_id);
    h->is_daemon = (pid == 1);
    h->valid = true;
    return h;
}

RBSProcessHandleRef RBSProcessHandle_currentProcess(void) {
    pid_t self_pid = getpid();
    as_log("RBSProcessHandle_currentProcess", "pid=%d", (int)self_pid);
    return RBSProcessHandle_handleForPID(self_pid, "com.apple.dt.Xcode");
}

pid_t RBSProcessHandle_pid(RBSProcessHandleRef handle) {
    return handle ? handle->pid : -1;
}

const char *RBSProcessHandle_name(RBSProcessHandleRef handle) {
    return handle ? handle->name : NULL;
}

const char *RBSProcessHandle_bundleIdentifier(RBSProcessHandleRef handle) {
    return handle ? handle->bundle_id : NULL;
}

bool RBSProcessHandle_isValid(RBSProcessHandleRef handle) {
    return handle ? handle->valid : false;
}

bool RBSProcessHandle_isDaemon(RBSProcessHandleRef handle) {
    return handle ? handle->is_daemon : false;
}

void RBSProcessHandle_release(RBSProcessHandleRef handle) {
    if (!handle) return;
    if (__atomic_sub_fetch(&handle->rc, 1, __ATOMIC_ACQ_REL) <= 0) {
        free(handle);
    }
}
