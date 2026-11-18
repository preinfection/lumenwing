#define _POSIX_C_SOURCE 200809L
#include "cm_internal.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>

/* Helpers from additions.c */
extern CMClockRef cm_create_derived_clock(CMTime (*cb)(void *), size_t storage_size);
extern void *cm_get_derived_clock_storage(CMClockRef clock);
extern CMItemCount cm_tagcoll_get_count(CMTagCollectionRef tc);
extern const CMTag *cm_tagcoll_get_ptr(CMTagCollectionRef tc);

/* Apple Block ABI layout for FigCFArrayApplyBlock / FigCFDictionaryApplyBlock */
struct CMBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    void *invoke;
    void *descriptor;
};

/* =========================================================================
 * 1. Fig Atomic, Memory Barrier, Sleep & Monotonic Time
 * ========================================================================= */
int32_t FigAtomicIncrement32(volatile int32_t *val) {
    CM_LOG("ptr=%p", (const void *)val);
    return val ? __atomic_add_fetch(val, 1, __ATOMIC_SEQ_CST) : 0;
}
CM_EXPORT_ALIAS(int32_t, FigAtomicIncrement32)

int32_t FigAtomicDecrement32(volatile int32_t *val) {
    CM_LOG("ptr=%p", (const void *)val);
    return val ? __atomic_sub_fetch(val, 1, __ATOMIC_SEQ_CST) : 0;
}
CM_EXPORT_ALIAS(int32_t, FigAtomicDecrement32)

int64_t FigAtomicIncrement64(volatile int64_t *val) {
    CM_LOG("ptr=%p", (const void *)val);
    return val ? __atomic_add_fetch(val, 1, __ATOMIC_SEQ_CST) : 0;
}
CM_EXPORT_ALIAS(int64_t, FigAtomicIncrement64)

void FigMemoryBarrier(void) {
    CM_LOG("");
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
}
CM_EXPORT_ALIAS(void, FigMemoryBarrier)

uint64_t FigGetUpTimeNanoseconds(void) {
    CM_LOG("");
    return cm_monotonic_ns();
}
CM_EXPORT_ALIAS(uint64_t, FigGetUpTimeNanoseconds)

OSStatus FigUSleep(uint32_t microseconds) {
    CM_LOG("us=%u", microseconds);
    struct timespec req = { (time_t)(microseconds / 1000000u), (long)(microseconds % 1000000u) * 1000L };
    nanosleep(&req, NULL);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigUSleep)

/* =========================================================================
 * 2. FigSemaphore, FigSimpleMutex, FigReentrantMutex, FigReadWriteLock, FigThread
 * ========================================================================= */
struct OpaqueFigSemaphore {
    pthread_mutex_t mtx;
    pthread_cond_t cv;
    int32_t count;
};

OSStatus FigSemaphoreCreate(FigSemaphoreRef *outSemaphore) {
    CM_LOG("");
    if (!outSemaphore) return -12780;
    struct OpaqueFigSemaphore *s = (struct OpaqueFigSemaphore *)calloc(1, sizeof(*s));
    if (!s) return -12781;
    pthread_mutex_init(&s->mtx, NULL);
    pthread_condattr_t ca;
    pthread_condattr_init(&ca);
    pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
    pthread_cond_init(&s->cv, &ca);
    pthread_condattr_destroy(&ca);
    *outSemaphore = s;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigSemaphoreCreate)

void FigSemaphoreDestroy(FigSemaphoreRef sem) {
    CM_LOG("sem=%p", (const void *)sem);
    if (!sem) return;
    pthread_cond_destroy(&sem->cv);
    pthread_mutex_destroy(&sem->mtx);
    free(sem);
}
CM_EXPORT_ALIAS(void, FigSemaphoreDestroy)

OSStatus FigSemaphoreSignal(FigSemaphoreRef sem) {
    CM_LOG("sem=%p", (const void *)sem);
    if (!sem) return -12780;
    pthread_mutex_lock(&sem->mtx);
    sem->count++;
    pthread_cond_signal(&sem->cv);
    pthread_mutex_unlock(&sem->mtx);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigSemaphoreSignal)

OSStatus FigSemaphoreWaitRelative(FigSemaphoreRef sem, CMTime relativeTimeout) {
    CM_LOG("sem=%p", (const void *)sem);
    if (!sem) return -12780;
    pthread_mutex_lock(&sem->mtx);
    if (sem->count > 0) {
        sem->count--;
        pthread_mutex_unlock(&sem->mtx);
        return noErr;
    }
    if ((relativeTimeout.flags & kCMTimeFlags_PositiveInfinity) ||
        (relativeTimeout.flags & kCMTimeFlags_Indefinite)) {
        while (sem->count <= 0) pthread_cond_wait(&sem->cv, &sem->mtx);
        sem->count--;
        pthread_mutex_unlock(&sem->mtx);
        return noErr;
    }
    double sec = CMTimeGetSeconds(relativeTimeout);
    if (!(sec > 0.0)) {
        pthread_mutex_unlock(&sem->mtx);
        return -12785; /* timeout */
    }
    struct timespec deadline;
    clock_gettime(CLOCK_MONOTONIC, &deadline);
    uint64_t add_ns = (uint64_t)(sec * 1e9);
    deadline.tv_sec += (time_t)(add_ns / 1000000000ULL);
    deadline.tv_nsec += (long)(add_ns % 1000000000ULL);
    if (deadline.tv_nsec >= 1000000000L) {
        deadline.tv_sec += 1;
        deadline.tv_nsec -= 1000000000L;
    }
    int rc = 0;
    while (sem->count <= 0 && rc == 0) {
        rc = pthread_cond_timedwait(&sem->cv, &sem->mtx, &deadline);
    }
    OSStatus st = noErr;
    if (sem->count > 0) {
        sem->count--;
    } else {
        st = -12785;
    }
    pthread_mutex_unlock(&sem->mtx);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, FigSemaphoreWaitRelative)

struct OpaqueFigSimpleMutex { pthread_mutex_t mtx; };
struct OpaqueFigReentrantMutex { pthread_mutex_t mtx; };
struct OpaqueFigReadWriteLock { pthread_rwlock_t rwl; };

FigSimpleMutexRef FigSimpleMutexCreate(void) {
    CM_LOG("");
    struct OpaqueFigSimpleMutex *m = (struct OpaqueFigSimpleMutex *)calloc(1, sizeof(*m));
    if (m) pthread_mutex_init(&m->mtx, NULL);
    return m;
}
CM_EXPORT_ALIAS(FigSimpleMutexRef, FigSimpleMutexCreate)

void FigSimpleMutexDestroy(FigSimpleMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (!mtx) return;
    pthread_mutex_destroy(&mtx->mtx);
    free(mtx);
}
CM_EXPORT_ALIAS(void, FigSimpleMutexDestroy)

void FigSimpleMutexLock(FigSimpleMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (mtx) pthread_mutex_lock(&mtx->mtx);
}
CM_EXPORT_ALIAS(void, FigSimpleMutexLock)

void FigSimpleMutexUnlock(FigSimpleMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (mtx) pthread_mutex_unlock(&mtx->mtx);
}
CM_EXPORT_ALIAS(void, FigSimpleMutexUnlock)

FigReentrantMutexRef FigReentrantMutexCreate(void) {
    CM_LOG("");
    struct OpaqueFigReentrantMutex *m = (struct OpaqueFigReentrantMutex *)calloc(1, sizeof(*m));
    if (m) {
        pthread_mutexattr_t ma;
        pthread_mutexattr_init(&ma);
        pthread_mutexattr_settype(&ma, PTHREAD_MUTEX_RECURSIVE);
        pthread_mutex_init(&m->mtx, &ma);
        pthread_mutexattr_destroy(&ma);
    }
    return m;
}
CM_EXPORT_ALIAS(FigReentrantMutexRef, FigReentrantMutexCreate)

void FigReentrantMutexDestroy(FigReentrantMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (!mtx) return;
    pthread_mutex_destroy(&mtx->mtx);
    free(mtx);
}
CM_EXPORT_ALIAS(void, FigReentrantMutexDestroy)

void FigReentrantMutexLock(FigReentrantMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (mtx) pthread_mutex_lock(&mtx->mtx);
}
CM_EXPORT_ALIAS(void, FigReentrantMutexLock)

void FigReentrantMutexUnlock(FigReentrantMutexRef mtx) {
    CM_LOG("mtx=%p", (const void *)mtx);
    if (mtx) pthread_mutex_unlock(&mtx->mtx);
}
CM_EXPORT_ALIAS(void, FigReentrantMutexUnlock)

FigReadWriteLockRef FigReadWriteLockCreate(void) {
    CM_LOG("");
    struct OpaqueFigReadWriteLock *r = (struct OpaqueFigReadWriteLock *)calloc(1, sizeof(*r));
    if (r) pthread_rwlock_init(&r->rwl, NULL);
    return r;
}
CM_EXPORT_ALIAS(FigReadWriteLockRef, FigReadWriteLockCreate)

void FigReadWriteLockDestroy(FigReadWriteLockRef rwl) {
    CM_LOG("rwl=%p", (const void *)rwl);
    if (!rwl) return;
    pthread_rwlock_destroy(&rwl->rwl);
    free(rwl);
}
CM_EXPORT_ALIAS(void, FigReadWriteLockDestroy)

void FigReadWriteLockLockForRead(FigReadWriteLockRef rwl) {
    CM_LOG("rwl=%p", (const void *)rwl);
    if (rwl) pthread_rwlock_rdlock(&rwl->rwl);
}
CM_EXPORT_ALIAS(void, FigReadWriteLockLockForRead)

void FigReadWriteLockLockForWrite(FigReadWriteLockRef rwl) {
    CM_LOG("rwl=%p", (const void *)rwl);
    if (rwl) pthread_rwlock_wrlock(&rwl->rwl);
}
CM_EXPORT_ALIAS(void, FigReadWriteLockLockForWrite)

void FigReadWriteLockUnlockForRead(FigReadWriteLockRef rwl) {
    CM_LOG("rwl=%p", (const void *)rwl);
    if (rwl) pthread_rwlock_unlock(&rwl->rwl);
}
CM_EXPORT_ALIAS(void, FigReadWriteLockUnlockForRead)

void FigReadWriteLockUnlockForWrite(FigReadWriteLockRef rwl) {
    CM_LOG("rwl=%p", (const void *)rwl);
    if (rwl) pthread_rwlock_unlock(&rwl->rwl);
}
CM_EXPORT_ALIAS(void, FigReadWriteLockUnlockForWrite)

typedef struct FigThreadObj {
    pthread_t tid;
    bool joined;
} FigThreadObj;

OSStatus FigThreadCreate(void *(*startFn)(void *), void *arg, uint32_t priority, CFDictionaryRef opts, FigThreadObj **threadOut) {
    (void)priority; (void)opts;
    CM_LOG("fn=%p", (void *)(uintptr_t)startFn);
    if (!startFn || !threadOut) return -12780;
    FigThreadObj *t = (FigThreadObj *)calloc(1, sizeof(*t));
    if (!t) return -12781;
    if (pthread_create(&t->tid, NULL, startFn, arg) != 0) {
        free(t);
        return -12782;
    }
    *threadOut = t;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigThreadCreate)

OSStatus FigThreadJoin(FigThreadObj *thread, void **retOut) {
    CM_LOG("thread=%p", (const void *)thread);
    if (!thread) return -12780;
    if (!thread->joined) {
        pthread_join(thread->tid, retOut);
        thread->joined = true;
    }
    free(thread);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigThreadJoin)

void FigThreadRunOnce(volatile int32_t *onceToken, void (*initFn)(void *), void *ctx) {
    CM_LOG("tok=%p", (const void *)onceToken);
    if (!onceToken || !initFn) return;
    int32_t expected = 0;
    if (__atomic_compare_exchange_n(onceToken, &expected, 1, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
        initFn(ctx);
        __atomic_store_n(onceToken, 2, __ATOMIC_SEQ_CST);
    } else {
        while (__atomic_load_n(onceToken, __ATOMIC_SEQ_CST) != 2) {
            struct timespec ts = { 0, 100000L };
            nanosleep(&ts, NULL);
        }
    }
}
CM_EXPORT_ALIAS(void, FigThreadRunOnce)

int32_t FigThreadGetMachThreadPriorityValue(int32_t figPriority) {
    CM_LOG("prio=%d", figPriority);
    return figPriority > 0 ? figPriority : 31;
}
CM_EXPORT_ALIAS(int32_t, FigThreadGetMachThreadPriorityValue)

int32_t FigThreadGetMaxLogicalCoreCount(void) {
    CM_LOG("");
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    return (n > 0) ? (int32_t)n : 4;
}
CM_EXPORT_ALIAS(int32_t, FigThreadGetMaxLogicalCoreCount)

OSStatus FigThreadSetProperty(FigThreadObj *thread, CFStringRef key, CFTypeRef val) {
    (void)thread; (void)key; (void)val;
    CM_LOG("");
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigThreadSetProperty)

/* =========================================================================
 * 3. CMBaseObject & CMByteStream / FigByteStream
 * ========================================================================= */
static OSStatus cm_noop_vtable_fn(void) { return noErr; }
static void *g_safe_vtable[32] = {
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn,
    (void *)(uintptr_t)cm_noop_vtable_fn, (void *)(uintptr_t)cm_noop_vtable_fn
};

struct OpaqueCMBaseObject {
    CMObjHeader hdr;
    const void *vtable;
    CFTypeID classID;
    void *derivedStorage;
};

CFTypeID CMBaseGetClassID(void) {
    CM_LOG("");
    return 0x434D424FUL;
}
CM_EXPORT_ALIAS(CFTypeID, CMBaseGetClassID)

CFTypeID CMBaseClassGetCFTypeID(CFTypeID classID) {
    CM_LOG("cls=0x%lx", (unsigned long)classID);
    return classID ? classID : 0x434D424FUL;
}
CM_EXPORT_ALIAS(CFTypeID, CMBaseClassGetCFTypeID)

OSStatus FigBaseClassRegisterClass(const void *clsDesc, CFTypeID parentClassID, void *vtableOut, CFTypeID *classIDOut) {
    (void)clsDesc; (void)parentClassID; (void)vtableOut;
    static volatile CFTypeID next_cls = 0x434D5000UL;
    CFTypeID cid = __atomic_add_fetch(&next_cls, 1, __ATOMIC_SEQ_CST);
    CM_LOG("registered=0x%lx", (unsigned long)cid);
    if (classIDOut) *classIDOut = cid;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigBaseClassRegisterClass)

void FigBaseObjectStandardNotificationBarrier(CMBaseObjectRef obj) {
    (void)obj;
    CM_LOG("");
}
CM_EXPORT_ALIAS(void, FigBaseObjectStandardNotificationBarrier)

OSStatus CMDerivedObjectCreate(CFAllocatorRef allocator, const void *vtable, CFTypeID classID, size_t derivedStorageSize, CMBaseObjectRef *objectOut) {
    (void)allocator;
    CM_LOG("cls=0x%lx, storage=%zu", (unsigned long)classID, derivedStorageSize);
    if (!objectOut) return -12780;
    struct OpaqueCMBaseObject *o = (struct OpaqueCMBaseObject *)cm_obj_alloc(sizeof(*o) + derivedStorageSize + 64, CM_KIND_BASE_OBJECT, NULL);
    if (!o) return -12781;
    o->vtable = vtable ? vtable : (const void *)g_safe_vtable;
    o->classID = classID ? classID : CMBaseGetClassID();
    o->derivedStorage = (uint8_t *)o + sizeof(*o);
    *objectOut = o;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMDerivedObjectCreate)

const void *CMBaseObjectGetVTable(CMBaseObjectRef obj) {
    CM_LOG("obj=%p", (const void *)obj);
    if (obj && cm_obj_is_kind(obj, CM_KIND_BASE_OBJECT) && obj->vtable) return obj->vtable;
    return (const void *)g_safe_vtable;
}
CM_EXPORT_ALIAS(const void *, CMBaseObjectGetVTable)

void *CMBaseObjectGetDerivedStorage(CMBaseObjectRef obj) {
    CM_LOG("obj=%p", (const void *)obj);
    if (obj && cm_obj_is_kind(obj, CM_KIND_BASE_OBJECT)) return obj->derivedStorage;
    return NULL;
}
CM_EXPORT_ALIAS(void *, CMBaseObjectGetDerivedStorage)

struct OpaqueCMByteStream {
    CMObjHeader hdr;
    CMBlockBufferRef bbuf;
    bool writable;
    CMBaseObjectRef baseObj;
};

static void cm_bstream_destroy(void *p) {
    struct OpaqueCMByteStream *s = (struct OpaqueCMByteStream *)p;
    cm_obj_release(s->bbuf);
    cm_obj_release(s->baseObj);
}

CFTypeID CMByteStreamBaseGetTypeID(void) {
    CM_LOG("");
    return 0x434D4253UL;
}
CM_EXPORT_ALIAS(CFTypeID, CMByteStreamBaseGetTypeID)

static OSStatus cm_bstream_create_internal(CMBlockBufferRef bbuf, bool writable, CMByteStreamRef *out) {
    if (!out) return -12780;
    struct OpaqueCMByteStream *s = (struct OpaqueCMByteStream *)cm_obj_alloc(sizeof(*s), CM_KIND_BYTE_STREAM, cm_bstream_destroy);
    if (!s) return -12781;
    if (bbuf) {
        s->bbuf = (CMBlockBufferRef)cm_obj_retain(bbuf);
    } else {
        CMBlockBufferCreateEmpty(NULL, 0, 0, &s->bbuf);
    }
    s->writable = writable;
    CMDerivedObjectCreate(NULL, NULL, CMByteStreamBaseGetTypeID(), 16, &s->baseObj);
    *out = s;
    return noErr;
}

OSStatus CMByteStreamCreateForBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef bbuf, CFDictionaryRef options, CMByteStreamRef *streamOut) {
    (void)allocator; (void)options;
    CM_LOG("bbuf=%p", (const void *)bbuf);
    return cm_bstream_create_internal(bbuf, false, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamCreateForBlockBuffer)

OSStatus CMByteStreamCreateWritableForBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef bbuf, CFDictionaryRef options, CMByteStreamRef *streamOut) {
    (void)allocator; (void)options;
    CM_LOG("bbuf=%p", (const void *)bbuf);
    return cm_bstream_create_internal(bbuf, true, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamCreateWritableForBlockBuffer)

OSStatus CMByteStreamCreateForFileURL(CFAllocatorRef allocator, CFURLRef url, int openFlags, CFDictionaryRef options, CMByteStreamRef *streamOut) {
    (void)allocator; (void)openFlags; (void)options;
    CM_LOG("url=%p", (const void *)url);
    const char *path = cm_str_cstr(url);
    CMBlockBufferRef bbuf = NULL;
    CMBlockBufferCreateEmpty(NULL, 0, 0, &bbuf);
    if (path && path[0]) {
        FILE *fp = fopen(path, "rb");
        if (fp) {
            fseek(fp, 0, SEEK_END);
            long sz = ftell(fp);
            fseek(fp, 0, SEEK_SET);
            if (sz > 0 && sz <= (64L << 20)) {
                uint8_t *buf = (uint8_t *)malloc((size_t)sz);
                if (buf) {
                    size_t nr = fread(buf, 1, (size_t)sz, fp);
                    CMBlockBufferAppendMemoryBlock(bbuf, buf, nr, NULL, NULL, 0, nr, kCMBlockBufferAlwaysCopyDataFlag);
                    free(buf);
                }
            }
            fclose(fp);
        }
    }
    OSStatus st = cm_bstream_create_internal(bbuf, true, streamOut);
    cm_obj_release(bbuf);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamCreateForFileURL)

CMBaseObjectRef CMByteStreamGetCMBaseObject(CMByteStreamRef stream) {
    CM_LOG("stream=%p", (const void *)stream);
    if (!stream || !cm_obj_is_kind(stream, CM_KIND_BYTE_STREAM)) return NULL;
    return stream->baseObj;
}
CM_EXPORT_ALIAS(CMBaseObjectRef, CMByteStreamGetCMBaseObject)

OSStatus CMByteStreamAppend(CMByteStreamRef stream, const void *bytes, size_t length) {
    CM_LOG("stream=%p, len=%zu", (const void *)stream, length);
    if (!stream || !cm_obj_is_kind(stream, CM_KIND_BYTE_STREAM)) return -12780;
    return CMBlockBufferAppendMemoryBlock(stream->bbuf, (void *)(uintptr_t)bytes, length, NULL, NULL, 0, length, kCMBlockBufferAlwaysCopyDataFlag);
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamAppend)

OSStatus CMByteStreamAppendBlockBuffer(CMByteStreamRef stream, CMBlockBufferRef bbuf, size_t offset, size_t length) {
    CM_LOG("stream=%p, bbuf=%p, len=%zu", (const void *)stream, (const void *)bbuf, length);
    if (!stream || !bbuf || !cm_obj_is_kind(stream, CM_KIND_BYTE_STREAM)) return -12780;
    return CMBlockBufferAppendBufferReference(stream->bbuf, bbuf, offset, length, 0);
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamAppendBlockBuffer)

OSStatus CMByteStreamWriteBlockBuffer(CMByteStreamRef stream, int64_t streamOffset, CMBlockBufferRef bbuf, size_t bbufOffset, size_t length) {
    CM_LOG("stream=%p, streamOff=%" PRId64 ", len=%zu", (const void *)stream, streamOffset, length);
    if (!stream || !bbuf || streamOffset < 0 || !cm_obj_is_kind(stream, CM_KIND_BYTE_STREAM)) return -12780;
    if (length == 0) return noErr;
    size_t cur = CMBlockBufferGetDataLength(stream->bbuf);
    if ((size_t)streamOffset + length > cur) {
        size_t grow = (size_t)streamOffset + length - cur;
        CMBlockBufferAppendMemoryBlock(stream->bbuf, NULL, grow, NULL, NULL, 0, grow, kCMBlockBufferAssureMemoryNowFlag);
    }
    uint8_t *tmp = (uint8_t *)malloc(length);
    if (!tmp) return -12781;
    OSStatus st = CMBlockBufferCopyDataBytes(bbuf, bbufOffset, length, tmp);
    if (st == noErr) st = CMBlockBufferReplaceDataBytes(tmp, stream->bbuf, (size_t)streamOffset, length);
    free(tmp);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, CMByteStreamWriteBlockBuffer)

OSStatus CMCreateContiguousBlockBufferFromStream(CFAllocatorRef allocator, CMByteStreamRef stream, int64_t offset, size_t length, CMBlockBufferRef *bbufOut) {
    CM_LOG("stream=%p, off=%" PRId64 ", len=%zu", (const void *)stream, offset, length);
    if (!stream || offset < 0 || !bbufOut || !cm_obj_is_kind(stream, CM_KIND_BYTE_STREAM)) return -12780;
    size_t avail = CMBlockBufferGetDataLength(stream->bbuf);
    if (length == 0 && (size_t)offset <= avail) length = avail - (size_t)offset;
    return CMBlockBufferCreateContiguous(allocator, stream->bbuf, NULL, NULL, (size_t)offset, length, 0, bbufOut);
}
CM_EXPORT_ALIAS(OSStatus, CMCreateContiguousBlockBufferFromStream)

OSStatus FigByteStreamCreateWithCFData(CFDataRef data, CMByteStreamRef *streamOut) {
    CM_LOG("data=%p", (const void *)data);
    size_t len = 0;
    const uint8_t *ptr = cm_data_bytes(data, &len);
    CMBlockBufferRef bbuf = NULL;
    CMBlockBufferCreateWithMemoryBlock(NULL, (void *)(uintptr_t)ptr, len, NULL, NULL, 0, len, kCMBlockBufferAlwaysCopyDataFlag, &bbuf);
    OSStatus st = cm_bstream_create_internal(bbuf, false, streamOut);
    cm_obj_release(bbuf);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, FigByteStreamCreateWithCFData)

OSStatus FigByteStreamCreateWritableWithCFMutableData(CFMutableDataRef data, CMByteStreamRef *streamOut) {
    CM_LOG("data=%p", (const void *)data);
    return FigByteStreamCreateWithCFData(data, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, FigByteStreamCreateWritableWithCFMutableData)

OSStatus FigByteStreamCreateWithIOSurface(void *surface, CMByteStreamRef *streamOut) {
    CM_LOG("iosurface=%p", surface);
    return cm_bstream_create_internal(NULL, false, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, FigByteStreamCreateWithIOSurface)

OSStatus FigByteStreamCreateWritableWithIOSurface(void *surface, CMByteStreamRef *streamOut) {
    CM_LOG("iosurface=%p", surface);
    return cm_bstream_create_internal(NULL, true, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, FigByteStreamCreateWritableWithIOSurface)

/* =========================================================================
 * 4. FigCFNumber, FigCFDictionary, FigCFArray & FigCF Utilities (85 syms)
 * ========================================================================= */
Boolean FigCFEqual(CFTypeRef a, CFTypeRef b) {
    CM_LOG("");
    return cm_key_equal(a, b) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFEqual)

CFStringRef FigCFCopyCompactDescription(CFTypeRef cf) {
    CM_LOG("cf=%p", cf);
    const char *s = cm_str_cstr(cf);
    return cm_str_create(s ? s : "<FigCFObject>");
}
CM_EXPORT_ALIAS(CFStringRef, FigCFCopyCompactDescription)

CFNumberRef FigCFNumberCreateSInt32(CFAllocatorRef allocator, int32_t value) { (void)allocator; CM_LOG("%d", value); return cm_num_create_i64(value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateSInt32)
CFNumberRef FigCFNumberCreateUInt32(CFAllocatorRef allocator, uint32_t value) { (void)allocator; CM_LOG("%u", value); return cm_num_create_i64((int64_t)value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateUInt32)
CFNumberRef FigCFNumberCreateSInt64(CFAllocatorRef allocator, int64_t value) { (void)allocator; CM_LOG("%" PRId64, value); return cm_num_create_i64(value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateSInt64)
CFNumberRef FigCFNumberCreateUInt64(CFAllocatorRef allocator, uint64_t value) { (void)allocator; CM_LOG("%" PRIu64, value); return cm_num_create_i64((int64_t)value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateUInt64)
CFNumberRef FigCFNumberCreateFloat32(CFAllocatorRef allocator, Float32 value) { (void)allocator; CM_LOG("%f", value); return cm_num_create_f64((double)value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateFloat32)
CFNumberRef FigCFNumberCreateFloat64(CFAllocatorRef allocator, Float64 value) { (void)allocator; CM_LOG("%f", value); return cm_num_create_f64(value); }
CM_EXPORT_ALIAS(CFNumberRef, FigCFNumberCreateFloat64)

Boolean FigCFNumberGetSInt32(CFNumberRef num, int32_t *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(num, &v)) return 0;
    if (valueOut) *valueOut = (int32_t)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFNumberGetSInt32)

Boolean FigCFNumberGetUInt32(CFNumberRef num, uint32_t *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(num, &v)) return 0;
    if (valueOut) *valueOut = (uint32_t)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFNumberGetUInt32)

Boolean FigCFNumberGetSInt64(CFNumberRef num, int64_t *valueOut) {
    CM_LOG("");
    return cm_num_get_i64(num, valueOut) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFNumberGetSInt64)

Boolean FigCFNumberGetUInt64(CFNumberRef num, uint64_t *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(num, &v)) return 0;
    if (valueOut) *valueOut = (uint64_t)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFNumberGetUInt64)

Boolean FigCFNumberGetFloat32(CFNumberRef num, Float32 *valueOut) {
    CM_LOG(""); double v = 0.0;
    if (!cm_num_get_f64(num, &v)) return 0;
    if (valueOut) *valueOut = (Float32)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFNumberGetFloat32)

/* FigCFDictionary (41 functions) */
static void cm_figdict_set_i64(CFMutableDictionaryRef dict, CFTypeRef key, int64_t v) {
    CFNumberRef n = cm_num_create_i64(v);
    cm_dict_set(dict, key, n);
    cm_obj_release(n);
}
static void cm_figdict_set_f64(CFMutableDictionaryRef dict, CFTypeRef key, double v) {
    CFNumberRef n = cm_num_create_f64(v);
    cm_dict_set(dict, key, n);
    cm_obj_release(n);
}

void FigCFDictionarySetValue(CFMutableDictionaryRef dict, CFTypeRef key, CFTypeRef value) { CM_LOG(""); cm_dict_set(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetValue)
void FigCFDictionarySetValueFromKeyInDict(CFMutableDictionaryRef dst, CFTypeRef dstKey, CFDictionaryRef src, CFTypeRef srcKey) {
    CM_LOG("");
    const void *v = cm_dict_get(src, srcKey);
    if (v) cm_dict_set(dst, dstKey, v);
}
CM_EXPORT_ALIAS(void, FigCFDictionarySetValueFromKeyInDict)
void FigCFDictionarySetBoolean(CFMutableDictionaryRef dict, CFTypeRef key, Boolean value) { CM_LOG("%u", value); cm_figdict_set_i64(dict, key, value ? 1 : 0); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetBoolean)
void FigCFDictionarySetInt(CFMutableDictionaryRef dict, CFTypeRef key, int value) { CM_LOG("%d", value); cm_figdict_set_i64(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetInt)
void FigCFDictionarySetInt16(CFMutableDictionaryRef dict, CFTypeRef key, int16_t value) { CM_LOG("%d", value); cm_figdict_set_i64(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetInt16)
void FigCFDictionarySetInt32(CFMutableDictionaryRef dict, CFTypeRef key, int32_t value) { CM_LOG("%d", value); cm_figdict_set_i64(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetInt32)
void FigCFDictionarySetUInt32(CFMutableDictionaryRef dict, CFTypeRef key, uint32_t value) { CM_LOG("%u", value); cm_figdict_set_i64(dict, key, (int64_t)value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetUInt32)
void FigCFDictionarySetInt64(CFMutableDictionaryRef dict, CFTypeRef key, int64_t value) { CM_LOG("%" PRId64, value); cm_figdict_set_i64(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetInt64)
void FigCFDictionarySetCFIndex(CFMutableDictionaryRef dict, CFTypeRef key, CFIndex value) { CM_LOG("%ld", value); cm_figdict_set_i64(dict, key, (int64_t)value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetCFIndex)
void FigCFDictionarySetFloat(CFMutableDictionaryRef dict, CFTypeRef key, float value) { CM_LOG("%f", value); cm_figdict_set_f64(dict, key, (double)value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetFloat)
void FigCFDictionarySetFloat32(CFMutableDictionaryRef dict, CFTypeRef key, Float32 value) { CM_LOG("%f", value); cm_figdict_set_f64(dict, key, (double)value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetFloat32)
void FigCFDictionarySetDouble(CFMutableDictionaryRef dict, CFTypeRef key, double value) { CM_LOG("%f", value); cm_figdict_set_f64(dict, key, value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetDouble)
void FigCFDictionarySetCGFloat(CFMutableDictionaryRef dict, CFTypeRef key, CGFloat value) { CM_LOG("%f", value); cm_figdict_set_f64(dict, key, (double)value); }
CM_EXPORT_ALIAS(void, FigCFDictionarySetCGFloat)

void FigCFDictionarySetCGSize(CFMutableDictionaryRef dict, CFTypeRef key, CGSize sz) {
    CM_LOG("%fx%f", sz.width, sz.height);
    CFMutableDictionaryRef sub = cm_dict_create();
    cm_figdict_set_f64(sub, cm_str_const("Width"), sz.width);
    cm_figdict_set_f64(sub, cm_str_const("Height"), sz.height);
    cm_dict_set(dict, key, sub);
    cm_obj_release(sub);
}
CM_EXPORT_ALIAS(void, FigCFDictionarySetCGSize)

void FigCFDictionarySetCGRect(CFMutableDictionaryRef dict, CFTypeRef key, CGRect r) {
    CM_LOG("");
    CFMutableDictionaryRef sub = cm_dict_create();
    cm_figdict_set_f64(sub, cm_str_const("X"), r.origin.x);
    cm_figdict_set_f64(sub, cm_str_const("Y"), r.origin.y);
    cm_figdict_set_f64(sub, cm_str_const("Width"), r.size.width);
    cm_figdict_set_f64(sub, cm_str_const("Height"), r.size.height);
    cm_dict_set(dict, key, sub);
    cm_obj_release(sub);
}
CM_EXPORT_ALIAS(void, FigCFDictionarySetCGRect)

CFIndex FigCFDictionaryGetCount(CFDictionaryRef dict) { CM_LOG(""); return (CFIndex)cm_dict_count(dict); }
CM_EXPORT_ALIAS(CFIndex, FigCFDictionaryGetCount)
CFTypeRef FigCFDictionaryGetValue(CFDictionaryRef dict, CFTypeRef key) { CM_LOG(""); return cm_dict_get(dict, key); }
CM_EXPORT_ALIAS(CFTypeRef, FigCFDictionaryGetValue)

Boolean FigCFDictionaryGetValueIfPresent(CFDictionaryRef dict, CFTypeRef key, const void **valOut) {
    CM_LOG("");
    const void *v = cm_dict_get(dict, key);
    if (!v) return 0;
    if (valOut) *valOut = v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetValueIfPresent)

Boolean FigCFDictionaryGetValueForCaseInsensitiveKeyIfPresent(CFDictionaryRef dict, CFStringRef key, const void **valOut) {
    CM_LOG("");
    const char *ks = cm_str_cstr(key);
    if (!dict || !ks) return 0;
    size_t n = cm_dict_count(dict);
    for (size_t i = 0; i < n; i++) {
        const void *ek = NULL, *ev = NULL;
        if (cm_dict_get_entry_at(dict, i, &ek, &ev)) {
            const char *eks = cm_str_cstr(ek);
            if (eks && strcasecmp(ks, eks) == 0) {
                if (valOut) *valOut = ev;
                return 1;
            }
        }
    }
    return 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetValueForCaseInsensitiveKeyIfPresent)

CFArrayRef FigCFDictionaryGetArrayValue(CFDictionaryRef dict, CFTypeRef key) {
    CM_LOG("");
    const void *v = cm_dict_get(dict, key);
    return cm_obj_is_kind(v, CM_KIND_ARRAY) ? (CFArrayRef)v : NULL;
}
CM_EXPORT_ALIAS(CFArrayRef, FigCFDictionaryGetArrayValue)

CFDictionaryRef FigCFDictionaryGetDictionaryValue(CFDictionaryRef dict, CFTypeRef key) {
    CM_LOG("");
    const void *v = cm_dict_get(dict, key);
    return cm_obj_is_kind(v, CM_KIND_DICT) ? (CFDictionaryRef)v : NULL;
}
CM_EXPORT_ALIAS(CFDictionaryRef, FigCFDictionaryGetDictionaryValue)

CFNumberRef FigCFDictionaryGetNumberValue(CFDictionaryRef dict, CFTypeRef key) {
    CM_LOG("");
    const void *v = cm_dict_get(dict, key);
    return cm_obj_is_kind(v, CM_KIND_NUMBER) ? (CFNumberRef)v : NULL;
}
CM_EXPORT_ALIAS(CFNumberRef, FigCFDictionaryGetNumberValue)

CFStringRef FigCFDictionaryGetStringValue(CFDictionaryRef dict, CFTypeRef key) {
    CM_LOG("");
    const void *v = cm_dict_get(dict, key);
    return cm_obj_is_kind(v, CM_KIND_STRING) ? (CFStringRef)v : NULL;
}
CM_EXPORT_ALIAS(CFStringRef, FigCFDictionaryGetStringValue)

Boolean FigCFDictionaryGetBooleanIfPresent(CFDictionaryRef dict, CFTypeRef key, Boolean *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = v != 0 ? 1 : 0;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetBooleanIfPresent)

Boolean FigCFDictionaryGetBooleanValue(CFDictionaryRef dict, CFTypeRef key, Boolean defaultVal) {
    Boolean v = defaultVal;
    return FigCFDictionaryGetBooleanIfPresent(dict, key, &v) ? v : defaultVal;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetBooleanValue)

Boolean FigCFDictionaryGetIntIfPresent(CFDictionaryRef dict, CFTypeRef key, int *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = (int)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetIntIfPresent)

Boolean FigCFDictionaryGetInt16IfPresent(CFDictionaryRef dict, CFTypeRef key, int16_t *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = (int16_t)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetInt16IfPresent)

Boolean FigCFDictionaryGetInt32IfPresent(CFDictionaryRef dict, CFTypeRef key, int32_t *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = (int32_t)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetInt32IfPresent)

Boolean FigCFDictionaryGetInt64IfPresent(CFDictionaryRef dict, CFTypeRef key, int64_t *valueOut) {
    CM_LOG("");
    return cm_num_get_i64(cm_dict_get(dict, key), valueOut) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetInt64IfPresent)

Boolean FigCFDictionaryGetCFIndexIfPresent(CFDictionaryRef dict, CFTypeRef key, CFIndex *valueOut) {
    CM_LOG(""); int64_t v = 0;
    if (!cm_num_get_i64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = (CFIndex)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetCFIndexIfPresent)

Boolean FigCFDictionaryGetFloatIfPresent(CFDictionaryRef dict, CFTypeRef key, float *valueOut) {
    CM_LOG(""); double v = 0.0;
    if (!cm_num_get_f64(cm_dict_get(dict, key), &v)) return 0;
    if (valueOut) *valueOut = (float)v;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetFloatIfPresent)

Boolean FigCFDictionaryGetFloat32IfPresent(CFDictionaryRef dict, CFTypeRef key, Float32 *valueOut) {
    return FigCFDictionaryGetFloatIfPresent(dict, key, valueOut);
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetFloat32IfPresent)

Boolean FigCFDictionaryGetDoubleIfPresent(CFDictionaryRef dict, CFTypeRef key, double *valueOut) {
    CM_LOG("");
    return cm_num_get_f64(cm_dict_get(dict, key), valueOut) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetDoubleIfPresent)

Boolean FigCFDictionaryGetCGFloatIfPresent(CFDictionaryRef dict, CFTypeRef key, CGFloat *valueOut) {
    return FigCFDictionaryGetDoubleIfPresent(dict, key, valueOut);
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetCGFloatIfPresent)

Boolean FigCFDictionaryGetCGSizeIfPresent(CFDictionaryRef dict, CFTypeRef key, CGSize *szOut) {
    CM_LOG("");
    CFDictionaryRef sub = FigCFDictionaryGetDictionaryValue(dict, key);
    if (!sub) return 0;
    CGSize sz = { 0.0, 0.0 };
    if (!FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("Width"), &sz.width)) return 0;
    if (!FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("Height"), &sz.height)) return 0;
    if (szOut) *szOut = sz;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetCGSizeIfPresent)

Boolean FigCFDictionaryGetCGRectIfPresent(CFDictionaryRef dict, CFTypeRef key, CGRect *rOut) {
    CM_LOG("");
    CFDictionaryRef sub = FigCFDictionaryGetDictionaryValue(dict, key);
    if (!sub) return 0;
    CGRect r = { { 0.0, 0.0 }, { 0.0, 0.0 } };
    FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("X"), &r.origin.x);
    FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("Y"), &r.origin.y);
    FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("Width"), &r.size.width);
    FigCFDictionaryGetDoubleIfPresent(sub, cm_str_const("Height"), &r.size.height);
    if (rOut) *rOut = r;
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigCFDictionaryGetCGRectIfPresent)

CFMutableDictionaryRef FigCFDictionaryCreateMutableCopy(CFAllocatorRef allocator, CFDictionaryRef src) {
    (void)allocator; CM_LOG("");
    return cm_dict_copy(src);
}
CM_EXPORT_ALIAS(CFMutableDictionaryRef, FigCFDictionaryCreateMutableCopy)

CFMutableDictionaryRef FigCFDictionaryCreateMutableCopyWithCFTypeCallbacks(CFAllocatorRef allocator, CFDictionaryRef src) {
    (void)allocator; CM_LOG("");
    return cm_dict_copy(src);
}
CM_EXPORT_ALIAS(CFMutableDictionaryRef, FigCFDictionaryCreateMutableCopyWithCFTypeCallbacks)

CFArrayRef FigCFDictionaryCopyArrayOfKeys(CFDictionaryRef dict) {
    CM_LOG("");
    CFMutableArrayRef arr = cm_array_create();
    size_t n = cm_dict_count(dict);
    for (size_t i = 0; i < n; i++) {
        const void *k = NULL;
        if (cm_dict_get_entry_at(dict, i, &k, NULL)) cm_array_append(arr, k);
    }
    return arr;
}
CM_EXPORT_ALIAS(CFArrayRef, FigCFDictionaryCopyArrayOfKeys)

void FigCFDictionaryAddEntriesToDictionaryWithRecursion(CFMutableDictionaryRef dst, CFDictionaryRef src, Boolean recurse) {
    (void)recurse;
    CM_LOG("");
    size_t n = cm_dict_count(src);
    for (size_t i = 0; i < n; i++) {
        const void *k = NULL, *v = NULL;
        if (cm_dict_get_entry_at(src, i, &k, &v)) cm_dict_set(dst, k, v);
    }
}
CM_EXPORT_ALIAS(void, FigCFDictionaryAddEntriesToDictionaryWithRecursion)

CFDictionaryRef FigCFCreateCombinedDictionary(CFAllocatorRef allocator, CFDictionaryRef d1, CFDictionaryRef d2) {
    (void)allocator;
    CM_LOG("");
    CFMutableDictionaryRef out = cm_dict_copy(d1);
    FigCFDictionaryAddEntriesToDictionaryWithRecursion(out, d2, 1);
    return out;
}
CM_EXPORT_ALIAS(CFDictionaryRef, FigCFCreateCombinedDictionary)

void FigCFDictionaryApplyBlock(CFDictionaryRef dict, void *block) {
    CM_LOG("");
    if (!dict || !block) return;
    struct CMBlockLiteral *bl = (struct CMBlockLiteral *)block;
    if (!bl->invoke) return;
    typedef void (*dict_blk_fn)(void *, const void *, const void *);
    dict_blk_fn fn = (dict_blk_fn)(uintptr_t)bl->invoke;
    size_t n = cm_dict_count(dict);
    for (size_t i = 0; i < n; i++) {
        const void *k = NULL, *v = NULL;
        if (cm_dict_get_entry_at(dict, i, &k, &v)) fn(block, k, v);
    }
}
CM_EXPORT_ALIAS(void, FigCFDictionaryApplyBlock)

/* FigCFArray (21 functions) */
void FigCFArrayAppendValue(CFMutableArrayRef arr, CFTypeRef value) { CM_LOG(""); cm_array_append(arr, value); }
CM_EXPORT_ALIAS(void, FigCFArrayAppendValue)

static void cm_figarr_append_i64(CFMutableArrayRef arr, int64_t v) {
    CFNumberRef n = cm_num_create_i64(v);
    cm_array_append(arr, n);
    cm_obj_release(n);
}

void FigCFArrayAppendInt(CFMutableArrayRef arr, int value) { CM_LOG("%d", value); cm_figarr_append_i64(arr, value); }
CM_EXPORT_ALIAS(void, FigCFArrayAppendInt)
void FigCFArrayAppendInt16(CFMutableArrayRef arr, int16_t value) { CM_LOG("%d", value); cm_figarr_append_i64(arr, value); }
CM_EXPORT_ALIAS(void, FigCFArrayAppendInt16)
void FigCFArrayAppendInt32(CFMutableArrayRef arr, int32_t value) { CM_LOG("%d", value); cm_figarr_append_i64(arr, value); }
CM_EXPORT_ALIAS(void, FigCFArrayAppendInt32)
void FigCFArrayAppendInt64(CFMutableArrayRef arr, int64_t value) { CM_LOG("%" PRId64, value); cm_figarr_append_i64(arr, value); }
CM_EXPORT_ALIAS(void, FigCFArrayAppendInt64)
void FigCFArrayAppendDouble(CFMutableArrayRef arr, double value) {
    CM_LOG("%f", value);
    CFNumberRef n = cm_num_create_f64(value);
    cm_array_append(arr, n);
    cm_obj_release(n);
}
CM_EXPORT_ALIAS(void, FigCFArrayAppendDouble)

CFTypeRef FigCFArrayGetValueAtIndex(CFArrayRef arr, CFIndex index) {
    CM_LOG("idx=%ld", index);
    return index >= 0 ? cm_array_get(arr, (size_t)index) : NULL;
}
CM_EXPORT_ALIAS(CFTypeRef, FigCFArrayGetValueAtIndex)

CFTypeRef FigCFArrayGetFirstValue(CFArrayRef arr) {
    CM_LOG("");
    return cm_array_get(arr, 0);
}
CM_EXPORT_ALIAS(CFTypeRef, FigCFArrayGetFirstValue)

int FigCFArrayGetIntAtIndex(CFArrayRef arr, CFIndex index) {
    int64_t v = 0; cm_num_get_i64(FigCFArrayGetValueAtIndex(arr, index), &v); return (int)v;
}
CM_EXPORT_ALIAS(int, FigCFArrayGetIntAtIndex)
int16_t FigCFArrayGetInt16AtIndex(CFArrayRef arr, CFIndex index) {
    int64_t v = 0; cm_num_get_i64(FigCFArrayGetValueAtIndex(arr, index), &v); return (int16_t)v;
}
CM_EXPORT_ALIAS(int16_t, FigCFArrayGetInt16AtIndex)
int32_t FigCFArrayGetInt32AtIndex(CFArrayRef arr, CFIndex index) {
    int64_t v = 0; cm_num_get_i64(FigCFArrayGetValueAtIndex(arr, index), &v); return (int32_t)v;
}
CM_EXPORT_ALIAS(int32_t, FigCFArrayGetInt32AtIndex)
int64_t FigCFArrayGetInt64AtIndex(CFArrayRef arr, CFIndex index) {
    int64_t v = 0; cm_num_get_i64(FigCFArrayGetValueAtIndex(arr, index), &v); return v;
}
CM_EXPORT_ALIAS(int64_t, FigCFArrayGetInt64AtIndex)
double FigCFArrayGetDoubleAtIndex(CFArrayRef arr, CFIndex index) {
    double v = 0.0; cm_num_get_f64(FigCFArrayGetValueAtIndex(arr, index), &v); return v;
}
CM_EXPORT_ALIAS(double, FigCFArrayGetDoubleAtIndex)
CGFloat FigCFArrayGetCGFloatAtIndex(CFArrayRef arr, CFIndex index) {
    return (CGFloat)FigCFArrayGetDoubleAtIndex(arr, index);
}
CM_EXPORT_ALIAS(CGFloat, FigCFArrayGetCGFloatAtIndex)
float FigCFArrayGetFloatAtIndex(CFArrayRef arr, CFIndex index) {
    return (float)FigCFArrayGetDoubleAtIndex(arr, index);
}
CM_EXPORT_ALIAS(float, FigCFArrayGetFloatAtIndex)
Float32 FigCFArrayGetFloat32AtIndex(CFArrayRef arr, CFIndex index) {
    return (Float32)FigCFArrayGetDoubleAtIndex(arr, index);
}
CM_EXPORT_ALIAS(Float32, FigCFArrayGetFloat32AtIndex)

Boolean FigCFArrayContainsValue(CFArrayRef arr, CFTypeRef val) {
    CM_LOG("");
    size_t n = cm_array_count(arr);
    for (size_t i = 0; i < n; i++) {
        if (cm_key_equal(cm_array_get(arr, i), val)) return 1;
    }
    return 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFArrayContainsValue)

Boolean FigCFArrayContainsInt(CFArrayRef arr, int val) {
    CM_LOG("%d", val);
    size_t n = cm_array_count(arr);
    for (size_t i = 0; i < n; i++) {
        int64_t iv = 0;
        if (cm_num_get_i64(cm_array_get(arr, i), &iv) && (int)iv == val) return 1;
    }
    return 0;
}
CM_EXPORT_ALIAS(Boolean, FigCFArrayContainsInt)

CFMutableArrayRef FigCFArrayCreateMutableCopy(CFAllocatorRef allocator, CFArrayRef src) {
    (void)allocator; CM_LOG("");
    return cm_array_copy(src);
}
CM_EXPORT_ALIAS(CFMutableArrayRef, FigCFArrayCreateMutableCopy)

void FigCFArrayApplyFunction(CFArrayRef arr, void (*fn)(const void *val, void *ctx), void *ctx) {
    CM_LOG("");
    if (!arr || !fn) return;
    size_t n = cm_array_count(arr);
    for (size_t i = 0; i < n; i++) fn(cm_array_get(arr, i), ctx);
}
CM_EXPORT_ALIAS(void, FigCFArrayApplyFunction)

void FigCFArrayApplyBlock(CFArrayRef arr, void *block) {
    CM_LOG("");
    if (!arr || !block) return;
    struct CMBlockLiteral *bl = (struct CMBlockLiteral *)block;
    if (!bl->invoke) return;
    typedef void (*arr_blk_fn)(void *, const void *);
    arr_blk_fn fn = (arr_blk_fn)(uintptr_t)bl->invoke;
    size_t n = cm_array_count(arr);
    for (size_t i = 0; i < n; i++) fn(block, cm_array_get(arr, i));
}
CM_EXPORT_ALIAS(void, FigCFArrayApplyBlock)

/* FigCFString / FigCFURL / FigCFWeakReference */
CFStringRef FigCFStringCreateLoggingIdentifierOfLength(CFAllocatorRef allocator, CFIndex len) {
    (void)allocator;
    CM_LOG("len=%ld", len);
    char buf[64];
    size_t n = (len > 0 && (size_t)len < sizeof(buf) - 1) ? (size_t)len : 8;
    for (size_t i = 0; i < n; i++) buf[i] = "0123456789abcdef"[(cm_monotonic_ns() >> (i * 4)) & 0xf];
    buf[n] = '\0';
    return cm_str_create(buf);
}
CM_EXPORT_ALIAS(CFStringRef, FigCFStringCreateLoggingIdentifierOfLength)

OSStatus FigCFStringGetCStringPtrAndBufferToFree(CFStringRef str, uint32_t encoding, const char **cstrOut, char **bufToFreeOut) {
    (void)encoding;
    CM_LOG("");
    if (bufToFreeOut) *bufToFreeOut = NULL;
    const char *s = cm_str_cstr(str);
    if (!s) return -12780;
    if (cstrOut) *cstrOut = s;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigCFStringGetCStringPtrAndBufferToFree)

OSStatus FigCFURLCreateFromTemporaryFileWithDirectory(CFAllocatorRef allocator, CFURLRef dirURL, CFStringRef prefix, CFURLRef *urlOut, int *fdOut) {
    (void)allocator;
    CM_LOG("");
    const char *dir = cm_str_cstr(dirURL);
    const char *pfx = cm_str_cstr(prefix);
    char tmpl[512];
    snprintf(tmpl, sizeof(tmpl), "%s/%s-XXXXXX", (dir && dir[0]) ? dir : "/tmp", (pfx && pfx[0]) ? pfx : "fig");
    int fd = mkstemp(tmpl);
    if (fd < 0) return -12782;
    if (fdOut) *fdOut = fd; else close(fd);
    if (urlOut) *urlOut = (CFURLRef)cm_str_create(tmpl);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigCFURLCreateFromTemporaryFileWithDirectory)

typedef struct FigWeakHolderObj {
    CMObjHeader hdr;
    const void *target;
} FigWeakHolderObj;

CFTypeRef FigCFWeakReferenceHolderCreateWithReferencedObject(CFTypeRef obj) {
    CM_LOG("obj=%p", obj);
    FigWeakHolderObj *w = (FigWeakHolderObj *)cm_obj_alloc(sizeof(*w), CM_KIND_WEAK_HOLDER, NULL);
    if (w) w->target = obj;
    return w;
}
CM_EXPORT_ALIAS(CFTypeRef, FigCFWeakReferenceHolderCreateWithReferencedObject)

CFTypeRef FigCFWeakReferenceHolderCopyReferencedObject(CFTypeRef holder) {
    CM_LOG("holder=%p", holder);
    if (!holder || !cm_obj_is_kind(holder, CM_KIND_WEAK_HOLDER)) return NULL;
    return cm_obj_retain(((const FigWeakHolderObj *)holder)->target);
}
CM_EXPORT_ALIAS(CFTypeRef, FigCFWeakReferenceHolderCopyReferencedObject)

void FigCFWeakReferenceInit(const void **slot) { CM_LOG(""); if (slot) *slot = NULL; }
CM_EXPORT_ALIAS(void, FigCFWeakReferenceInit)
void FigCFWeakReferenceStore(const void **slot, CFTypeRef obj) { CM_LOG(""); if (slot) *slot = obj; }
CM_EXPORT_ALIAS(void, FigCFWeakReferenceStore)
CFTypeRef FigCFWeakReferenceLoadAndRetain(const void **slot) { CM_LOG(""); return (slot && *slot) ? cm_obj_retain(*slot) : NULL; }
CM_EXPORT_ALIAS(CFTypeRef, FigCFWeakReferenceLoadAndRetain)
void FigCFWeakReferenceDestroy(const void **slot) { CM_LOG(""); if (slot) *slot = NULL; }
CM_EXPORT_ALIAS(void, FigCFWeakReferenceDestroy)

/* =========================================================================
 * 5. FigTag, FigTagCollection, FigFile & FigAtomStream / FigAtomWriter
 * ========================================================================= */
Boolean FigTagEqualToTag(CMTag t1, CMTag t2) {
    CM_LOG("");
    return (t1.category == t2.category && t1.dataType == t2.dataType && t1.value == t2.value) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigTagEqualToTag)

int64_t FigTagGetSInt64Value(CMTag tag) {
    CM_LOG("");
    return CMTagGetSInt64Value(tag);
}
CM_EXPORT_ALIAS(int64_t, FigTagGetSInt64Value)

CFTypeID FigTagCollectionGetTypeID(void) {
    CM_LOG("");
    return 0x46544743UL;
}
CM_EXPORT_ALIAS(CFTypeID, FigTagCollectionGetTypeID)

Boolean FigTagCollectionContainsTag(CMTagCollectionRef tc, CMTag tag) {
    CM_LOG("");
    CMItemCount n = cm_tagcoll_get_count(tc);
    const CMTag *p = cm_tagcoll_get_ptr(tc);
    for (CMItemCount i = 0; i < n; i++) {
        if (FigTagEqualToTag(p[i], tag)) return 1;
    }
    return 0;
}
CM_EXPORT_ALIAS(Boolean, FigTagCollectionContainsTag)

OSStatus FigTagCollectionGetTagsWithCategory(CMTagCollectionRef tc, CMTagCategory cat, CMTag *buf, CMItemCount cap, CMItemCount *copiedOut) {
    CM_LOG("");
    return CMTagCollectionGetTagsWithCategory(tc, cat, buf, cap, copiedOut);
}
CM_EXPORT_ALIAS(OSStatus, FigTagCollectionGetTagsWithCategory)

OSStatus FigTagCollectionCopyAsData(CMTagCollectionRef tc, CFAllocatorRef allocator, CFDataRef *dataOut) {
    (void)allocator;
    CM_LOG("");
    if (!tc || !dataOut) return kCMTagError_ParamErr;
    CMItemCount n = cm_tagcoll_get_count(tc);
    const CMTag *p = cm_tagcoll_get_ptr(tc);
    *dataOut = cm_data_create((const uint8_t *)p, (size_t)n * sizeof(CMTag));
    return *dataOut ? noErr : kCMTagError_AllocationFailed;
}
CM_EXPORT_ALIAS(OSStatus, FigTagCollectionCopyAsData)

OSStatus FigTagCollectionCreateFromData(CFAllocatorRef allocator, CFDataRef data, CMTagCollectionRef *tcOut) {
    CM_LOG("");
    size_t len = 0;
    const uint8_t *p = cm_data_bytes(data, &len);
    return CMTagCollectionCreate(allocator, (const CMTag *)p, (CMItemCount)(len / sizeof(CMTag)), tcOut);
}
CM_EXPORT_ALIAS(OSStatus, FigTagCollectionCreateFromData)

/* FigFile POSIX fork operations */
Boolean FigFileDoesFileExist(CFURLRef url) {
    CM_LOG("");
    const char *p = cm_str_cstr(url);
    struct stat st;
    return (p && stat(p, &st) == 0) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigFileDoesFileExist)

OSStatus FigFileDeleteFile(CFURLRef url) {
    CM_LOG("");
    const char *p = cm_str_cstr(url);
    if (!p) return -12780;
    return (unlink(p) == 0 || errno == ENOENT) ? noErr : -12782;
}
CM_EXPORT_ALIAS(OSStatus, FigFileDeleteFile)

OSStatus FigFileGetFileInfo(CFURLRef url, uint64_t *sizeOut, void *extraOut) {
    (void)extraOut;
    CM_LOG("");
    const char *p = cm_str_cstr(url);
    struct stat st;
    if (!p || stat(p, &st) != 0) return -12782;
    if (sizeOut) *sizeOut = (uint64_t)st.st_size;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileGetFileInfo)

OSStatus FigFileForkOpenMainByCFURL(CFURLRef url, int flags, int *forkOut) {
    CM_LOG("");
    const char *p = cm_str_cstr(url);
    if (!p || !forkOut) return -12780;
    int fd = open(p, flags ? flags : O_RDONLY, 0644);
    if (fd < 0) return -12782;
    *forkOut = fd;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileForkOpenMainByCFURL)

OSStatus FigFileForkClose(int forkFD) {
    CM_LOG("fd=%d", forkFD);
    if (forkFD >= 0) close(forkFD);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileForkClose)

OSStatus FigFileForkGetLengthAtOffset(int forkFD, int64_t off, int64_t *lenOut) {
    CM_LOG("fd=%d", forkFD);
    struct stat st;
    if (forkFD < 0 || fstat(forkFD, &st) != 0) return -12782;
    if (lenOut) *lenOut = (st.st_size > off) ? (st.st_size - off) : 0;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileForkGetLengthAtOffset)

OSStatus FigFileForkRead(int forkFD, int64_t off, size_t len, void *buf, size_t *readOut) {
    CM_LOG("fd=%d, off=%" PRId64 ", len=%zu", forkFD, off, len);
    if (forkFD < 0 || !buf) return -12780;
    ssize_t n = pread(forkFD, buf, len, (off_t)off);
    if (n < 0) return -12782;
    if (readOut) *readOut = (size_t)n;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileForkRead)

OSStatus FigFileForkWrite(int forkFD, int64_t off, size_t len, const void *buf, size_t *writtenOut) {
    CM_LOG("fd=%d, off=%" PRId64 ", len=%zu", forkFD, off, len);
    if (forkFD < 0 || !buf) return -12780;
    ssize_t n = pwrite(forkFD, buf, len, (off_t)off);
    if (n < 0) return -12782;
    if (writtenOut) *writtenOut = (size_t)n;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigFileForkWrite)

/* FigAtomStream & FigAtomWriter */
typedef struct FigAtomStreamState {
    CMBlockBufferRef bbuf;
    size_t offset;
    size_t end;
    uint32_t cur_type;
    size_t cur_hdr_len;
    size_t cur_data_len;
} FigAtomStreamState;

OSStatus FigAtomStreamInitWithBBuf(FigAtomStreamState *as, CMBlockBufferRef bbuf, size_t offset, size_t len) {
    CM_LOG("bbuf=%p", (const void *)bbuf);
    if (!as) return -12780;
    memset(as, 0, sizeof(*as));
    as->bbuf = bbuf;
    as->offset = offset;
    as->end = bbuf ? ((len > 0) ? (offset + len) : CMBlockBufferGetDataLength(bbuf)) : 0;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamInitWithBBuf)

OSStatus FigAtomStreamInitWithByteStream(FigAtomStreamState *as, CMByteStreamRef bs, int64_t offset, int64_t len) {
    CM_LOG("bs=%p", (const void *)bs);
    CMBlockBufferRef bbuf = NULL;
    if (bs) CMCreateContiguousBlockBufferFromStream(NULL, bs, offset, len > 0 ? (size_t)len : 0, &bbuf);
    return FigAtomStreamInitWithBBuf(as, bbuf, 0, bbuf ? CMBlockBufferGetDataLength(bbuf) : 0);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamInitWithByteStream)

OSStatus FigAtomStreamInitWithParent(FigAtomStreamState *as, const FigAtomStreamState *parent) {
    CM_LOG("");
    if (!as || !parent) return -12780;
    return FigAtomStreamInitWithBBuf(as, parent->bbuf, parent->offset + parent->cur_hdr_len, parent->cur_data_len);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamInitWithParent)

OSStatus FigAtomStreamAdvanceToNextAtom(FigAtomStreamState *as) {
    CM_LOG("");
    if (!as || !as->bbuf) return -12785;
    size_t next = as->offset + as->cur_hdr_len + as->cur_data_len;
    if (next + 8 > as->end) return -12785; /* EOF */
    uint8_t hdr[8];
    if (CMBlockBufferCopyDataBytes(as->bbuf, next, 8, hdr) != noErr) return -12785;
    uint32_t sz = ((uint32_t)hdr[0] << 24) | ((uint32_t)hdr[1] << 16) | ((uint32_t)hdr[2] << 8) | hdr[3];
    uint32_t tp = ((uint32_t)hdr[4] << 24) | ((uint32_t)hdr[5] << 16) | ((uint32_t)hdr[6] << 8) | hdr[7];
    if (sz < 8 || next + sz > as->end) return -12785;
    as->offset = next;
    as->cur_type = tp;
    as->cur_hdr_len = 8;
    as->cur_data_len = sz - 8;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamAdvanceToNextAtom)

OSStatus FigAtomStreamGetCurrentAtomTypeAndDataLength(const FigAtomStreamState *as, uint32_t *typeOut, int64_t *lenOut) {
    CM_LOG("");
    if (!as) return -12780;
    if (typeOut) *typeOut = as->cur_type;
    if (lenOut) *lenOut = (int64_t)as->cur_data_len;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamGetCurrentAtomTypeAndDataLength)

int64_t FigAtomStreamGetCurrentAtomDataGlobalOffset(const FigAtomStreamState *as) {
    CM_LOG("");
    return as ? (int64_t)(as->offset + as->cur_hdr_len) : 0;
}
CM_EXPORT_ALIAS(int64_t, FigAtomStreamGetCurrentAtomDataGlobalOffset)

OSStatus FigAtomStreamGetCurrentAtomUUIDType(const FigAtomStreamState *as, uint8_t uuidOut[16]) {
    CM_LOG("");
    if (!as || !uuidOut) return -12780;
    memset(uuidOut, 0, 16);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamGetCurrentAtomUUIDType)

OSStatus FigAtomStreamGetCurrentAtomVersionAndFlags(const FigAtomStreamState *as, uint8_t *verOut, uint32_t *flagsOut) {
    CM_LOG("");
    if (!as || !as->bbuf || as->cur_data_len < 4) return -12780;
    uint8_t vf[4] = { 0 };
    CMBlockBufferCopyDataBytes(as->bbuf, as->offset + as->cur_hdr_len, 4, vf);
    if (verOut) *verOut = vf[0];
    if (flagsOut) *flagsOut = ((uint32_t)vf[1] << 16) | ((uint32_t)vf[2] << 8) | vf[3];
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamGetCurrentAtomVersionAndFlags)

OSStatus FigAtomStreamReadCurrentAtomData(const FigAtomStreamState *as, size_t off, size_t len, void *dst) {
    CM_LOG("");
    if (!as || !as->bbuf || !dst || off + len > as->cur_data_len) return -12780;
    return CMBlockBufferCopyDataBytes(as->bbuf, as->offset + as->cur_hdr_len + off, len, dst);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamReadCurrentAtomData)

OSStatus FigAtomStreamReadCurrentAtomDataAndCreateBBuf(const FigAtomStreamState *as, size_t off, size_t len, CMBlockBufferRef *bbufOut) {
    CM_LOG("");
    if (!as || !as->bbuf || !bbufOut) return -12780;
    if (len == 0) len = as->cur_data_len - off;
    return CMBlockBufferCreateContiguous(NULL, as->bbuf, NULL, NULL, as->offset + as->cur_hdr_len + off, len, 0, bbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomStreamReadCurrentAtomDataAndCreateBBuf)

typedef struct FigAtomWriterState {
    CMBlockBufferRef bbuf;
    size_t atom_start;
    bool active;
} FigAtomWriterState;

OSStatus FigAtomWriterInitWithBlockBuffer(FigAtomWriterState *aw, CMBlockBufferRef bbuf) {
    CM_LOG("");
    if (!aw) return -12780;
    memset(aw, 0, sizeof(*aw));
    aw->bbuf = bbuf;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterInitWithBlockBuffer)

OSStatus FigAtomWriterInitWithByteStream(FigAtomWriterState *aw, CMByteStreamRef bs) {
    CM_LOG("");
    if (!aw) return -12780;
    memset(aw, 0, sizeof(*aw));
    if (bs && cm_obj_is_kind(bs, CM_KIND_BYTE_STREAM)) aw->bbuf = ((struct OpaqueCMByteStream *)bs)->bbuf;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterInitWithByteStream)

OSStatus FigAtomWriterInitWithParent(FigAtomWriterState *aw, FigAtomWriterState *parent) {
    CM_LOG("");
    if (!aw || !parent) return -12780;
    return FigAtomWriterInitWithBlockBuffer(aw, parent->bbuf);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterInitWithParent)

OSStatus FigAtomWriterBeginAtom(FigAtomWriterState *aw, uint32_t atomType) {
    CM_LOG("type=0x%08x", atomType);
    if (!aw || !aw->bbuf) return -12780;
    aw->atom_start = CMBlockBufferGetDataLength(aw->bbuf);
    uint8_t hdr[8] = { 0, 0, 0, 8, (uint8_t)(atomType >> 24), (uint8_t)(atomType >> 16), (uint8_t)(atomType >> 8), (uint8_t)atomType };
    aw->active = true;
    return CMBlockBufferAppendMemoryBlock(aw->bbuf, hdr, 8, NULL, NULL, 0, 8, kCMBlockBufferAlwaysCopyDataFlag);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterBeginAtom)

OSStatus FigAtomWriterBeginUUIDAtom(FigAtomWriterState *aw, const uint8_t uuid[16]) {
    CM_LOG("");
    OSStatus st = FigAtomWriterBeginAtom(aw, 0x75756964u /* 'uuid' */);
    if (st == noErr && uuid) st = CMBlockBufferAppendMemoryBlock(aw->bbuf, (void *)(uintptr_t)uuid, 16, NULL, NULL, 0, 16, kCMBlockBufferAlwaysCopyDataFlag);
    return st;
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterBeginUUIDAtom)

OSStatus FigAtomWriterAppendData(FigAtomWriterState *aw, const void *data, size_t len) {
    CM_LOG("len=%zu", len);
    if (!aw || !aw->bbuf) return -12780;
    return CMBlockBufferAppendMemoryBlock(aw->bbuf, (void *)(uintptr_t)data, len, NULL, NULL, 0, len, kCMBlockBufferAlwaysCopyDataFlag);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterAppendData)

OSStatus FigAtomWriterAppendBlockBufferData(FigAtomWriterState *aw, CMBlockBufferRef src, size_t off, size_t len) {
    CM_LOG("len=%zu", len);
    if (!aw || !aw->bbuf || !src) return -12780;
    return CMBlockBufferAppendBufferReference(aw->bbuf, src, off, len, 0);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterAppendBlockBufferData)

int64_t FigAtomWriterGetAtomDataSize(const FigAtomWriterState *aw) {
    CM_LOG("");
    if (!aw || !aw->bbuf || !aw->active) return 0;
    size_t cur = CMBlockBufferGetDataLength(aw->bbuf);
    return (cur >= aw->atom_start + 8) ? (int64_t)(cur - aw->atom_start - 8) : 0;
}
CM_EXPORT_ALIAS(int64_t, FigAtomWriterGetAtomDataSize)

OSStatus FigAtomWriterEndAtom(FigAtomWriterState *aw) {
    CM_LOG("");
    if (!aw || !aw->bbuf || !aw->active) return -12780;
    uint32_t sz = (uint32_t)(CMBlockBufferGetDataLength(aw->bbuf) - aw->atom_start);
    uint8_t b[4] = { (uint8_t)(sz >> 24), (uint8_t)(sz >> 16), (uint8_t)(sz >> 8), (uint8_t)sz };
    aw->active = false;
    return CMBlockBufferReplaceDataBytes(b, aw->bbuf, aw->atom_start, 4);
}
CM_EXPORT_ALIAS(OSStatus, FigAtomWriterEndAtom)

/* =========================================================================
 * 6. Remaining Private Fig* / CM* Codec Bridges, Registries, Queues & Logs
 * ========================================================================= */
int32_t CMVideoFormatDescriptionGetVideoDynamicRange(CMVideoFormatDescriptionRef desc) {
    CM_LOG("desc=%p", (const void *)desc);
    return 1; /* SDR = 1 */
}
CM_EXPORT_ALIAS(int32_t, CMVideoFormatDescriptionGetVideoDynamicRange)

static int g_default_notif_center = 1;
void *CMNotificationCenterGetDefaultLocalCenter(void) { CM_LOG(""); return &g_default_notif_center; }
CM_EXPORT_ALIAS(void *, CMNotificationCenterGetDefaultLocalCenter)
OSStatus CMNotificationCenterPostNotification(void *center, CFStringRef name, const void *obj, CFDictionaryRef info, uint32_t flags) {
    (void)center; (void)name; (void)obj; (void)info; (void)flags;
    CM_LOG("");
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, CMNotificationCenterPostNotification)
OSStatus FigNotificationCenterAddWeakListener(void *center, const void *listener, void *cb, CFStringRef name, const void *obj, uint32_t flags) {
    (void)center; (void)listener; (void)cb; (void)name; (void)obj; (void)flags;
    CM_LOG(""); return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigNotificationCenterAddWeakListener)
OSStatus FigNotificationCenterRemoveWeakListener(void *center, const void *listener, void *cb, CFStringRef name, const void *obj) {
    (void)center; (void)listener; (void)cb; (void)name; (void)obj;
    CM_LOG(""); return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigNotificationCenterRemoveWeakListener)
void FigNotificationCenterCheckWeakListenersWereRemovedBeforeFinalization(const void *listener) {
    (void)listener; CM_LOG("");
}
CM_EXPORT_ALIAS(void, FigNotificationCenterCheckWeakListenersWereRemovedBeforeFinalization)
void FigDispatchAsyncPostNotification(void *center, CFStringRef name, const void *obj, CFDictionaryRef info) {
    (void)center; (void)name; (void)obj; (void)info; CM_LOG("");
}
CM_EXPORT_ALIAS(void, FigDispatchAsyncPostNotification)

static int g_dummy_dispatch_queue = 1;
dispatch_queue_t FigDispatchQueueCreateWithPriority(const char *label, void *attr, int prio) {
    (void)label; (void)attr; (void)prio; CM_LOG("%s", label ? label : ""); return &g_dummy_dispatch_queue;
}
CM_EXPORT_ALIAS(dispatch_queue_t, FigDispatchQueueCreateWithPriority)
dispatch_queue_t FigDispatchQueueCreateWithPriorityAndClientPID(const char *label, void *attr, int prio, int pid) {
    (void)label; (void)attr; (void)prio; (void)pid; CM_LOG(""); return &g_dummy_dispatch_queue;
}
CM_EXPORT_ALIAS(dispatch_queue_t, FigDispatchQueueCreateWithPriorityAndClientPID)
dispatch_queue_t FigDispatchQueueCreateTargetingPThreadRootQueueWithPriority(const char *label, int prio) {
    (void)label; (void)prio; CM_LOG(""); return &g_dummy_dispatch_queue;
}
CM_EXPORT_ALIAS(dispatch_queue_t, FigDispatchQueueCreateTargetingPThreadRootQueueWithPriority)
OSStatus FigDispatchQueueSetPriorityAndClientPID(dispatch_queue_t q, int prio, int pid) {
    (void)q; (void)prio; (void)pid; CM_LOG(""); return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigDispatchQueueSetPriorityAndClientPID)
Boolean FigIsTypeOfDispatchQueue(const void *p) { CM_LOG(""); return p == &g_dummy_dispatch_queue ? 1 : 0; }
CM_EXPORT_ALIAS(Boolean, FigIsTypeOfDispatchQueue)

/* FigMemoryPool, FigCreate*, FigDerivedClock, FigSampleBuffer, FigFormatDescription */
static CMMemoryPoolRef g_common_pool = NULL;
CMMemoryPoolRef FigCopyCommonMemoryPool(void) {
    CM_LOG("");
    if (!g_common_pool) g_common_pool = CMMemoryPoolCreate(NULL);
    return (CMMemoryPoolRef)cm_obj_retain(g_common_pool);
}
CM_EXPORT_ALIAS(CMMemoryPoolRef, FigCopyCommonMemoryPool)

void FigCommonMemoryPoolReleaseAndClear(CMMemoryPoolRef *poolInOut) {
    CM_LOG("");
    if (poolInOut && *poolInOut) { cm_obj_release(*poolInOut); *poolInOut = NULL; }
}
CM_EXPORT_ALIAS(void, FigCommonMemoryPoolReleaseAndClear)

OSStatus FigMemoryPoolCreateBlockBuffer(CMMemoryPoolRef pool, size_t size, CMBlockBufferRef *bbufOut) {
    (void)pool; CM_LOG("size=%zu", size);
    return CMBlockBufferCreateWithMemoryBlock(NULL, NULL, size, NULL, NULL, 0, size, kCMBlockBufferAssureMemoryNowFlag, bbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigMemoryPoolCreateBlockBuffer)

OSStatus FigMemoryPoolCreateBlockBufferWithOptions(CMMemoryPoolRef pool, size_t size, CFDictionaryRef opts, CMBlockBufferRef *bbufOut) {
    (void)opts; return FigMemoryPoolCreateBlockBuffer(pool, size, bbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigMemoryPoolCreateBlockBufferWithOptions)

OSStatus FigCreateBlockBufferWithCFDataNoCopy(CFAllocatorRef allocator, CFDataRef data, CMBlockBufferRef *bbufOut) {
    CM_LOG("");
    size_t len = 0;
    const uint8_t *ptr = cm_data_bytes(data, &len);
    return CMBlockBufferCreateWithMemoryBlock(allocator, (void *)(uintptr_t)ptr, len, NULL, NULL, 0, len, kCMBlockBufferAlwaysCopyDataFlag, bbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigCreateBlockBufferWithCFDataNoCopy)

OSStatus FigCreateCFDataFromCFPropertyList(CFAllocatorRef allocator, CFPropertyListRef plist, CFDataRef *dataOut) {
    (void)allocator; (void)plist; CM_LOG("");
    if (!dataOut) return -12780;
    static const uint8_t bplist[] = "bplist00\x00\x08\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x09";
    *dataOut = cm_data_create(bplist, sizeof(bplist) - 1);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigCreateCFDataFromCFPropertyList)

OSStatus FigCreateCFPropertyListFromData(CFAllocatorRef allocator, CFDataRef data, uint32_t opts, CFPropertyListRef *plistOut) {
    (void)allocator; (void)data; (void)opts; CM_LOG("");
    if (!plistOut) return -12780;
    *plistOut = cm_dict_create();
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigCreateCFPropertyListFromData)

OSStatus FigDerivedClockCreateWithGetTimeCallback(CFAllocatorRef allocator, CMTime (*cb)(void *), size_t storageSize, CMClockRef *clockOut) {
    (void)allocator; CM_LOG("");
    if (!clockOut) return -12780;
    CMClockRef c = cm_create_derived_clock(cb, storageSize);
    if (!c) return -12781;
    *clockOut = c;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigDerivedClockCreateWithGetTimeCallback)

void *FigDerivedClockGetDerivedStorage(CMClockRef clock) {
    CM_LOG("");
    return cm_get_derived_clock_storage(clock);
}
CM_EXPORT_ALIAS(void *, FigDerivedClockGetDerivedStorage)

Boolean FigDerivedClockVerifyCallbacksMatch(CMClockRef clock, const void *cb) {
    (void)clock; (void)cb; CM_LOG("");
    return 1;
}
CM_EXPORT_ALIAS(Boolean, FigDerivedClockVerifyCallbacksMatch)

CMFormatDescriptionRef FigFormatDescriptionRetain(CMFormatDescriptionRef fd) {
    CM_LOG(""); return (CMFormatDescriptionRef)cm_obj_retain(fd);
}
CM_EXPORT_ALIAS(CMFormatDescriptionRef, FigFormatDescriptionRetain)

void FigFormatDescriptionRelease(CMFormatDescriptionRef fd) {
    CM_LOG(""); cm_obj_release(fd);
}
CM_EXPORT_ALIAS(void, FigFormatDescriptionRelease)

OSStatus FigDerivedFormatDescriptionCreate(CFAllocatorRef allocator, CMMediaType mediaType, FourCharCode subType, CFDictionaryRef ext, size_t storageSz, CMFormatDescriptionRef *fdOut) {
    (void)storageSz; CM_LOG("");
    if (mediaType == kCMMediaType_Video || mediaType == 0) {
        return CMVideoFormatDescriptionCreate(allocator, subType ? subType : 0x61766331u, 1920, 1080, ext, fdOut);
    }
    return CMMetadataFormatDescriptionCreateWithMetadataSpecifications(allocator, subType, NULL, fdOut);
}
CM_EXPORT_ALIAS(OSStatus, FigDerivedFormatDescriptionCreate)

OSStatus FigSampleBufferCreateCopyWithNewFormatDescription(CFAllocatorRef allocator, CMSampleBufferRef orig, CMFormatDescriptionRef newFD, CMSampleBufferRef *sbufOut) {
    CM_LOG("");
    if (!orig || !sbufOut) return kCMSampleBufferError_RequiredParameterMissing;
    CMSampleTimingInfo ti;
    CMItemCount nti = 0;
    CMSampleBufferGetSampleTimingInfoArray(orig, 0, NULL, &nti);
    const CMSampleTimingInfo *tip = NULL;
    if (nti > 0 && CMSampleBufferGetSampleTimingInfo(orig, 0, &ti) == noErr) tip = &ti;
    size_t sz = CMSampleBufferGetSampleSize(orig, 0);
    return CMSampleBufferCreate(allocator, CMSampleBufferGetDataBuffer(orig), CMSampleBufferDataIsReady(orig), NULL, NULL, newFD, CMSampleBufferGetNumSamples(orig), tip ? 1 : 0, tip, sz > 0 ? 1 : 0, sz > 0 ? &sz : NULL, sbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigSampleBufferCreateCopyWithNewFormatDescription)

OSStatus FigSampleBufferCreateCopyWithNewSizesAndDataBuffer(CFAllocatorRef allocator, CMSampleBufferRef orig, CMBlockBufferRef newBBuf, CMItemCount numSizes, const size_t *sizes, CMSampleBufferRef *sbufOut) {
    CM_LOG("");
    if (!orig || !sbufOut) return kCMSampleBufferError_RequiredParameterMissing;
    CMSampleTimingInfo ti;
    bool has_ti = (CMSampleBufferGetSampleTimingInfo(orig, 0, &ti) == noErr);
    return CMSampleBufferCreate(allocator, newBBuf, 1, NULL, NULL, CMSampleBufferGetFormatDescription(orig), CMSampleBufferGetNumSamples(orig), has_ti ? 1 : 0, has_ti ? &ti : NULL, numSizes, sizes, sbufOut);
}
CM_EXPORT_ALIAS(OSStatus, FigSampleBufferCreateCopyWithNewSizesAndDataBuffer)

void *FigSampleBufferGetDecryptor(CMSampleBufferRef sbuf) { (void)sbuf; CM_LOG(""); return NULL; }
CM_EXPORT_ALIAS(void *, FigSampleBufferGetDecryptor)
OSStatus FigSampleBufferSetDecryptor(CMSampleBufferRef sbuf, void *dec) { (void)sbuf; (void)dec; CM_LOG(""); return noErr; }
CM_EXPORT_ALIAS(OSStatus, FigSampleBufferSetDecryptor)

/* Preferences, Debug, ManagedFilePool, OSTransaction, PriorityQueue, Registry */
Boolean FigDebugIsInternalBuild(void) { CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigDebugIsInternalBuild)
Boolean FigIsHDRAllowedOnDevice(void) { CM_LOG(""); return 1; }
CM_EXPORT_ALIAS(Boolean, FigIsHDRAllowedOnDevice)
void FigKTraceInit(void) { CM_LOG(""); }
CM_EXPORT_ALIAS(void, FigKTraceInit)
void FigNote_AllowInternalDefaultLogs(void) { CM_LOG(""); }
CM_EXPORT_ALIAS(void, FigNote_AllowInternalDefaultLogs)
void FigPowerReduceUtilitySFI(void) { CM_LOG(""); }
CM_EXPORT_ALIAS(void, FigPowerReduceUtilitySFI)
OSStatus FigSignalErrorAtGM(OSStatus err, uint32_t line, const char *file) {
    CM_LOG("err=%d at %s:%u", err, file ? file : "?", line);
    return err;
}
CM_EXPORT_ALIAS(OSStatus, FigSignalErrorAtGM)

Boolean FigGetBooleanFromCFTypeWithDefault(CFTypeRef cf, Boolean defVal) {
    CM_LOG(""); int64_t v = 0;
    if (cm_num_get_i64(cf, &v)) return v != 0 ? 1 : 0;
    return defVal;
}
CM_EXPORT_ALIAS(Boolean, FigGetBooleanFromCFTypeWithDefault)
Boolean FigGetCFPreferenceBooleanWithDefault(CFStringRef key, CFStringRef domain, Boolean defVal) {
    (void)key; (void)domain; CM_LOG(""); return defVal;
}
CM_EXPORT_ALIAS(Boolean, FigGetCFPreferenceBooleanWithDefault)
int64_t FigGetCFPreferenceNumberWithDefault(CFStringRef key, CFStringRef domain, int64_t defVal) {
    (void)key; (void)domain; CM_LOG(""); return defVal;
}
CM_EXPORT_ALIAS(int64_t, FigGetCFPreferenceNumberWithDefault)

static int g_managed_file_pool = 1;
void *FigGetDefaultManagedFilePool(void) { CM_LOG(""); return &g_managed_file_pool; }
CM_EXPORT_ALIAS(void *, FigGetDefaultManagedFilePool)
OSStatus FigManagedFilePoolCreateByteStreamForFile(void *pool, CFURLRef url, int flags, CFDictionaryRef opts, CMByteStreamRef *streamOut) {
    (void)pool; return CMByteStreamCreateForFileURL(NULL, url, flags, opts, streamOut);
}
CM_EXPORT_ALIAS(OSStatus, FigManagedFilePoolCreateByteStreamForFile)
CFTypeRef FigOSTransactionCreate(const char *reason) { CM_LOG("%s", reason ? reason : ""); return cm_str_create(reason ? reason : "FigOSTransaction"); }
CM_EXPORT_ALIAS(CFTypeRef, FigOSTransactionCreate)

/* FigPriorityQueue */
typedef struct FigPQObj {
    CMObjHeader hdr;
    CFMutableArrayRef items;
} FigPQObj;

static void cm_pq_destroy(void *p) { cm_obj_release(((FigPQObj *)p)->items); }

OSStatus FigPriorityQueueCreate(CFAllocatorRef allocator, void *cmpFn, FigPQObj **pqOut) {
    (void)allocator; (void)cmpFn; CM_LOG("");
    if (!pqOut) return -12780;
    FigPQObj *pq = (FigPQObj *)cm_obj_alloc(sizeof(*pq), CM_KIND_PRIORITY_QUEUE, cm_pq_destroy);
    if (!pq) return -12781;
    pq->items = cm_array_create();
    *pqOut = pq;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigPriorityQueueCreate)

OSStatus FigPriorityQueueInsertItemAndCreateUpdateToken(FigPQObj *pq, const void *item, int64_t prio, void **tokOut) {
    (void)prio; CM_LOG("");
    if (!pq || !cm_obj_is_kind(pq, CM_KIND_PRIORITY_QUEUE)) return -12780;
    cm_array_append(pq->items, item);
    if (tokOut) *tokOut = (void *)(uintptr_t)item;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigPriorityQueueInsertItemAndCreateUpdateToken)

const void *FigPriorityQueueGetItem(FigPQObj *pq) {
    CM_LOG("");
    if (!pq || !cm_obj_is_kind(pq, CM_KIND_PRIORITY_QUEUE)) return NULL;
    return cm_array_get(pq->items, 0);
}
CM_EXPORT_ALIAS(const void *, FigPriorityQueueGetItem)

const void *FigPriorityQueueRemoveItem(FigPQObj *pq) {
    CM_LOG("");
    if (!pq || !cm_obj_is_kind(pq, CM_KIND_PRIORITY_QUEUE)) return NULL;
    CMCFArrayObj *a = (CMCFArrayObj *)pq->items;
    pthread_mutex_lock(&a->lock);
    const void *first = NULL;
    if (a->count > 0) {
        first = a->items[0];
        for (size_t i = 1; i < a->count; i++) a->items[i - 1] = a->items[i];
        a->count--;
    }
    pthread_mutex_unlock(&a->lock);
    return first;
}
CM_EXPORT_ALIAS(const void *, FigPriorityQueueRemoveItem)

OSStatus FigPriorityQueueTokenUpdatePriority(FigPQObj *pq, void *tok, int64_t newPrio) {
    (void)pq; (void)tok; (void)newPrio; CM_LOG(""); return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigPriorityQueueTokenUpdatePriority)

/* FigRegistry */
typedef struct FigRegistryObj {
    CMObjHeader hdr;
    CFMutableArrayRef items;
} FigRegistryObj;

static void cm_regobj_destroy(void *p) { cm_obj_release(((FigRegistryObj *)p)->items); }

OSStatus FigRegistryCreate(CFAllocatorRef allocator, CFDictionaryRef opts, FigRegistryObj **regOut) {
    (void)allocator; (void)opts; CM_LOG("");
    if (!regOut) return -12780;
    FigRegistryObj *r = (FigRegistryObj *)cm_obj_alloc(sizeof(*r), CM_KIND_REGISTRY, cm_regobj_destroy);
    if (!r) return -12781;
    r->items = cm_array_create();
    *regOut = r;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigRegistryCreate)
OSStatus FigRegistryAddItem(FigRegistryObj *reg, const void *item) { CM_LOG(""); if (reg) cm_array_append(reg->items, item); return noErr; }
CM_EXPORT_ALIAS(OSStatus, FigRegistryAddItem)
OSStatus FigRegistryRemoveItem(FigRegistryObj *reg, const void *item) { (void)reg; (void)item; CM_LOG(""); return noErr; }
CM_EXPORT_ALIAS(OSStatus, FigRegistryRemoveItem)
OSStatus FigRegistryAddSearchPathWithOptions(FigRegistryObj *reg, CFStringRef path, CFDictionaryRef opts) { (void)reg; (void)path; (void)opts; CM_LOG(""); return noErr; }
CM_EXPORT_ALIAS(OSStatus, FigRegistryAddSearchPathWithOptions)
OSStatus FigRegistryRescan(FigRegistryObj *reg) { (void)reg; CM_LOG(""); return noErr; }
CM_EXPORT_ALIAS(OSStatus, FigRegistryRescan)
OSStatus FigRegistryCopyItemList(FigRegistryObj *reg, CFArrayRef *listOut) {
    CM_LOG(""); if (!listOut) return -12780;
    *listOut = reg ? cm_array_copy(reg->items) : cm_array_create();
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigRegistryCopyItemList)
OSStatus FigRegistryCopyFilteredItemList(FigRegistryObj *reg, CFDictionaryRef filter, CFArrayRef *listOut) {
    (void)filter; return FigRegistryCopyItemList(reg, listOut);
}
CM_EXPORT_ALIAS(OSStatus, FigRegistryCopyFilteredItemList)
CFTypeRef FigRegistryItemCreateCopy(CFAllocatorRef alloc, CFTypeRef item) { (void)alloc; CM_LOG(""); return cm_obj_retain(item); }
CM_EXPORT_ALIAS(CFTypeRef, FigRegistryItemCreateCopy)
CFTypeRef FigRegistryItemCreateCopy2(CFAllocatorRef alloc, CFTypeRef item, CFDictionaryRef opts) { (void)alloc; (void)opts; CM_LOG(""); return cm_obj_retain(item); }
CM_EXPORT_ALIAS(CFTypeRef, FigRegistryItemCreateCopy2)
CFTypeRef FigRegistryItemCopyBundle(CFTypeRef item) { (void)item; CM_LOG(""); return NULL; }
CM_EXPORT_ALIAS(CFTypeRef, FigRegistryItemCopyBundle)
CFStringRef FigRegistryItemCopyDescription(CFTypeRef item) { (void)item; CM_LOG(""); return cm_str_create("FigRegistryItem"); }
CM_EXPORT_ALIAS(CFStringRef, FigRegistryItemCopyDescription)
CFDictionaryRef FigRegistryItemCopyMatchingInfo(CFTypeRef item) { (void)item; CM_LOG(""); return cm_dict_create(); }
CM_EXPORT_ALIAS(CFDictionaryRef, FigRegistryItemCopyMatchingInfo)
void *FigRegistryItemGetFactory(CFTypeRef item) { (void)item; CM_LOG(""); return NULL; }
CM_EXPORT_ALIAS(void *, FigRegistryItemGetFactory)

/* FigAV1Bridge / FigH264Bridge / FigHEVCBridge / FigVideoFormatDescription */
OSStatus FigAV1Bridge_GetChromaFormatAndBitDepthsFromAV1CodecConfigurationRecord(const uint8_t *cfg, size_t len, uint8_t *chromaOut, uint8_t *lumaBitOut, uint8_t *chromaBitOut) {
    (void)cfg; (void)len; CM_LOG("");
    if (chromaOut) *chromaOut = 1; /* 4:2:0 */
    if (lumaBitOut) *lumaBitOut = 8;
    if (chromaBitOut) *chromaBitOut = 8;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigAV1Bridge_GetChromaFormatAndBitDepthsFromAV1CodecConfigurationRecord)

OSStatus FigH264Bridge_GetSPSChromaFormatAndBitDepths(const uint8_t *sps, size_t len, uint8_t *chromaOut, uint8_t *lumaBitOut, uint8_t *chromaBitOut) {
    (void)sps; (void)len; CM_LOG("");
    if (chromaOut) *chromaOut = 1;
    if (lumaBitOut) *lumaBitOut = 8;
    if (chromaBitOut) *chromaBitOut = 8;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigH264Bridge_GetSPSChromaFormatAndBitDepths)

OSStatus FigH264Bridge_GetSPSFromAVCC(const uint8_t *avcc, size_t len, const uint8_t **spsOut, size_t *spsLenOut) {
    CM_LOG("");
    if (!avcc || len < 8) return -12780;
    size_t slen = ((size_t)avcc[6] << 8) | avcc[7];
    if (8 + slen > len) return -12780;
    if (spsOut) *spsOut = avcc + 8;
    if (spsLenOut) *spsLenOut = slen;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigH264Bridge_GetSPSFromAVCC)

OSStatus FigH264Bridge_GetSPS_VUI_ChromaLocation(const uint8_t *sps, size_t len, int32_t *locOut) {
    (void)sps; (void)len; CM_LOG(""); if (locOut) *locOut = 0; return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigH264Bridge_GetSPS_VUI_ChromaLocation)

OSStatus FigH264Bridge_GetSPS_VUI_NCLC(const uint8_t *sps, size_t len, uint16_t *primOut, uint16_t *tfOut, uint16_t *matOut, Boolean *fullRangeOut) {
    (void)sps; (void)len; CM_LOG("");
    if (primOut) *primOut = 1; /* BT.709 */
    if (tfOut) *tfOut = 1;
    if (matOut) *matOut = 1;
    if (fullRangeOut) *fullRangeOut = 0;
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigH264Bridge_GetSPS_VUI_NCLC)

static OSStatus cm_hevc_nal_blob(CFDataRef *dataOut) {
    static const uint8_t nal[6] = { 0x4E, 0x01, 0x05, 0x01, 0x00, 0x80 };
    if (!dataOut) return -12780;
    *dataOut = cm_data_create(nal, sizeof(nal));
    return noErr;
}

OSStatus FigHEVCBridge_CreateAlphaInfoSEI(uint32_t flags, CFDataRef *out) { (void)flags; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateAlphaInfoSEI)
OSStatus FigHEVCBridge_CreateAmbientViewingEnvironmentSEINAL(const void *info, CFDataRef *out) { (void)info; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateAmbientViewingEnvironmentSEINAL)
OSStatus FigHEVCBridge_CreateDolbyRPUNAL(const void *rpu, size_t len, CFDataRef *out) { (void)rpu; (void)len; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateDolbyRPUNAL)
OSStatus FigHEVCBridge_CreateHDR10PlusITUT35Payload(const void *info, CFDataRef *out) { (void)info; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateHDR10PlusITUT35Payload)
OSStatus FigHEVCBridge_CreateSEIMessageWithITUT35Payload(const void *payload, size_t len, CFDataRef *out) { (void)payload; (void)len; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateSEIMessageWithITUT35Payload)
OSStatus FigHEVCBridge_CreateSMPTE_ST2094_50ITUT35Payload(const void *info, CFDataRef *out) { (void)info; CM_LOG(""); return cm_hevc_nal_blob(out); }
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateSMPTE_ST2094_50ITUT35Payload)

OSStatus FigHEVCBridge_CreateMuxedAlphaDataBuffer(CMBlockBufferRef base, CMBlockBufferRef alpha, CMBlockBufferRef *out) {
    (void)alpha; CM_LOG("");
    if (!base || !out) return -12780;
    return CMBlockBufferCreateContiguous(NULL, base, NULL, NULL, 0, CMBlockBufferGetDataLength(base), 0, out);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateMuxedAlphaDataBuffer)

OSStatus FigHEVCBridge_CreateMuxedAlphaFormatDescription(CMFormatDescriptionRef baseFD, CMFormatDescriptionRef alphaFD, CMFormatDescriptionRef *out) {
    (void)alphaFD; CM_LOG("");
    if (!out) return -12780;
    if (baseFD) { *out = (CMFormatDescriptionRef)cm_obj_retain(baseFD); return noErr; }
    return CMVideoFormatDescriptionCreate(NULL, 0x6d757861u /* 'muxa' */, 1920, 1080, NULL, out);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateMuxedAlphaFormatDescription)

OSStatus FigHEVCBridge_CreateSelectedLayerFormatDescriptionFromMuxedAlphaFormatDescription(CMFormatDescriptionRef muxFD, int layerID, CMFormatDescriptionRef *out) {
    (void)layerID; return FigHEVCBridge_CreateMuxedAlphaFormatDescription(muxFD, NULL, out);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateSelectedLayerFormatDescriptionFromMuxedAlphaFormatDescription)

OSStatus FigHEVCBridge_CreateFormatDescriptionWithSelectedLayersFromMultiviewMuxedAlphaFormatDescription(CMFormatDescriptionRef muxFD, CFArrayRef layers, CMFormatDescriptionRef *out) {
    (void)layers; return FigHEVCBridge_CreateMuxedAlphaFormatDescription(muxFD, NULL, out);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_CreateFormatDescriptionWithSelectedLayersFromMultiviewMuxedAlphaFormatDescription)

OSStatus FigHEVCBridge_GetHEVCParameterSetAtIndex(CMFormatDescriptionRef desc, size_t idx, const uint8_t **ptrOut, size_t *szOut, size_t *cntOut, int *nalOut) {
    CM_LOG("");
    return CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(desc, idx, ptrOut, szOut, cntOut, nalOut);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetHEVCParameterSetAtIndex)

OSStatus FigHEVCBridge_GetSPSChromaFormatAndBitDepths(const uint8_t *sps, size_t len, uint8_t *chromaOut, uint8_t *lumaBitOut, uint8_t *chromaBitOut) {
    return FigH264Bridge_GetSPSChromaFormatAndBitDepths(sps, len, chromaOut, lumaBitOut, chromaBitOut);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetSPSChromaFormatAndBitDepths)

OSStatus FigHEVCBridge_GetSPSProfileTierLevel(const uint8_t *sps, size_t len, uint8_t *profileOut, uint8_t *tierOut, uint8_t *levelOut) {
    (void)sps; (void)len; CM_LOG("");
    if (profileOut) *profileOut = 1; /* Main */
    if (tierOut) *tierOut = 0;
    if (levelOut) *levelOut = 120; /* Level 4.0 */
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetSPSProfileTierLevel)

OSStatus FigHEVCBridge_GetSPS_VUI_ChromaLocation(const uint8_t *sps, size_t len, int32_t *locOut) {
    return FigH264Bridge_GetSPS_VUI_ChromaLocation(sps, len, locOut);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetSPS_VUI_ChromaLocation)

OSStatus FigHEVCBridge_GetSPS_VUI_NCLC(const uint8_t *sps, size_t len, uint16_t *primOut, uint16_t *tfOut, uint16_t *matOut, Boolean *fullRangeOut) {
    return FigH264Bridge_GetSPS_VUI_NCLC(sps, len, primOut, tfOut, matOut, fullRangeOut);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetSPS_VUI_NCLC)

OSStatus FigHEVCBridge_GetVPSAlphaChannelNuhLayerId(const uint8_t *vps, size_t len, uint8_t *layerIdOut) {
    (void)vps; (void)len; CM_LOG(""); if (layerIdOut) *layerIdOut = 1; return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_GetVPSAlphaChannelNuhLayerId)

OSStatus FigHEVCBridge_ParseMuxedAlphaFrameAndWriteSelectedLayerIDsNALUnitsToBuffer(const uint8_t *src, size_t srcLen, const void *layers, CMBlockBufferRef dst) {
    (void)layers; CM_LOG("len=%zu", srcLen);
    if (!src || !dst) return -12780;
    return CMBlockBufferAppendMemoryBlock(dst, (void *)(uintptr_t)src, srcLen, NULL, NULL, 0, srcLen, kCMBlockBufferAlwaysCopyDataFlag);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_ParseMuxedAlphaFrameAndWriteSelectedLayerIDsNALUnitsToBuffer)

OSStatus FigHEVCBridge_WritePaddingNALU(CMBlockBufferRef dst, size_t totalBytes, int nalLen) {
    (void)nalLen; CM_LOG("bytes=%zu", totalBytes);
    if (!dst) return -12780;
    return CMBlockBufferAppendMemoryBlock(dst, NULL, totalBytes, NULL, NULL, 0, totalBytes, kCMBlockBufferAssureMemoryNowFlag);
}
CM_EXPORT_ALIAS(OSStatus, FigHEVCBridge_WritePaddingNALU)

Boolean FigVideoFormatDescriptionConformsToDolbyVisionProfile10p0(CMFormatDescriptionRef fd) { (void)fd; CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionConformsToDolbyVisionProfile10p0)
Boolean FigVideoFormatDescriptionConformsToDolbyVisionProfile10p4(CMFormatDescriptionRef fd) { (void)fd; CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionConformsToDolbyVisionProfile10p4)
Boolean FigVideoFormatDescriptionConformsToDolbyVisionProfile81(CMFormatDescriptionRef fd) { (void)fd; CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionConformsToDolbyVisionProfile81)
Boolean FigVideoFormatDescriptionConformsToDolbyVisionProfile84(CMFormatDescriptionRef fd) { (void)fd; CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionConformsToDolbyVisionProfile84)
Boolean FigVideoFormatDescriptionContainsAlphaChannel(CMFormatDescriptionRef fd) {
    CM_LOG("");
    return (fd && CMFormatDescriptionGetMediaSubType(fd) == 0x6d757861u) ? 1 : 0;
}
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionContainsAlphaChannel)
Boolean FigVideoFormatDescriptionContainsStereoMultiviewVideo(CMFormatDescriptionRef fd) { (void)fd; CM_LOG(""); return 0; }
CM_EXPORT_ALIAS(Boolean, FigVideoFormatDescriptionContainsStereoMultiviewVideo)

OSStatus FigVideoFormatDescriptionCopyFigTagCollectionArrayWithExtraChannels(CMFormatDescriptionRef fd, CFArrayRef *arrOut) {
    (void)fd; CM_LOG("");
    if (!arrOut) return -12780;
    *arrOut = cm_array_create();
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigVideoFormatDescriptionCopyFigTagCollectionArrayWithExtraChannels)

CFDictionaryRef FigVideoFormatDescriptionCreateSecurityInfoExtension(const void *info) { (void)info; CM_LOG(""); return cm_dict_create(); }
CM_EXPORT_ALIAS(CFDictionaryRef, FigVideoFormatDescriptionCreateSecurityInfoExtension)

OSStatus FigVideoFormatDescriptionCreateUpdatedHVCCWithAdditionalHEVCParameterSets(CFDataRef origHVCC, size_t cnt, const uint8_t *const *ptrs, const size_t *sizes, CFDataRef *outHVCC) {
    (void)cnt; (void)ptrs; (void)sizes; CM_LOG("");
    if (!outHVCC) return -12780;
    size_t len = 0;
    const uint8_t *p = cm_data_bytes(origHVCC, &len);
    *outHVCC = cm_data_create(p, len);
    return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigVideoFormatDescriptionCreateUpdatedHVCCWithAdditionalHEVCParameterSets)

OSStatus FigVideoFormatDescriptionCreateWithSampleDescriptionExtensionAtom(CFAllocatorRef alloc, CMVideoCodecType codec, int32_t w, int32_t h, FourCharCode atomType, const uint8_t *atomData, size_t atomLen, CFDictionaryRef ext, CMVideoFormatDescriptionRef *fdOut) {
    (void)atomType; (void)atomData; (void)atomLen; CM_LOG("");
    return CMVideoFormatDescriptionCreate(alloc, codec, w > 0 ? w : 1920, h > 0 ? h : 1080, ext, fdOut);
}
CM_EXPORT_ALIAS(OSStatus, FigVideoFormatDescriptionCreateWithSampleDescriptionExtensionAtom)

OSStatus FigVideoFormatDescriptionDetermineCompatibilityWithCoreMediaRequirementsForHEVCWithAlpha(CMFormatDescriptionRef fd, Boolean *compatOut) {
    (void)fd; CM_LOG(""); if (compatOut) *compatOut = 1; return noErr;
}
CM_EXPORT_ALIAS(OSStatus, FigVideoFormatDescriptionDetermineCompatibilityWithCoreMediaRequirementsForHEVCWithAlpha)

/* fig_log_* private logging SPI */
static int g_fig_log_emitter = 1;
void *fig_log_get_emitter(const char *subsystem, const char *category) {
    CM_LOG("sub=%s, cat=%s", subsystem ? subsystem : "", category ? category : "");
    return &g_fig_log_emitter;
}
CM_EXPORT_ALIAS(void *, fig_log_get_emitter)

void *fig_log_emitter_get_os_log_and_send_and_compose_flags_and_os_log_type(void *emitter, int level, uint32_t *flagsOut, uint8_t *typeOut) {
    (void)emitter; (void)level; CM_LOG("");
    if (flagsOut) *flagsOut = 0;
    if (typeOut) *typeOut = 0;
    return &g_fig_log_emitter;
}
CM_EXPORT_ALIAS(void *, fig_log_emitter_get_os_log_and_send_and_compose_flags_and_os_log_type)

void fig_log_call_emit_and_clean_up_after_send_and_compose(void *emitter, void *buf) {
    (void)emitter; (void)buf; CM_LOG("");
}
CM_EXPORT_ALIAS(void, fig_log_call_emit_and_clean_up_after_send_and_compose)

OSStatus fig_note_initialize_category_with_default_work_cf(void *cat, CFStringRef name, CFStringRef sub) {
    (void)cat; (void)name; (void)sub; CM_LOG(""); return noErr;
}
CM_EXPORT_ALIAS(OSStatus, fig_note_initialize_category_with_default_work_cf)
