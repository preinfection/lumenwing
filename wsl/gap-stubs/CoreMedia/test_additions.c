#define _POSIX_C_SOURCE 200809L
#include "CoreMedia_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void test_logging_telemetry(void) {
    CMStubResetLogCount();
    assert(CMStubGetLogCount() == 0);

    int pipefd[2];
    assert(pipe(pipefd) == 0);
    int saved_stderr = dup(STDERR_FILENO);
    assert(saved_stderr >= 0);
    fflush(stderr);
    assert(dup2(pipefd[1], STDERR_FILENO) >= 0);
    close(pipefd[1]);

    CMStubSetLoggingEnabled(true);
    CMTime t = CMTimeMake(300, 600);
    double s = CMTimeGetSeconds(t);
    fflush(stderr);
    CMStubSetLoggingEnabled(false);

    assert(dup2(saved_stderr, STDERR_FILENO) >= 0);
    close(saved_stderr);

    char logbuf[512] = { 0 };
    ssize_t nr = read(pipefd[0], logbuf, sizeof(logbuf) - 1);
    close(pipefd[0]);

    assert(fabs(s - 0.5) < 1e-9);
    assert(CMStubGetLogCount() >= 2);
    assert(nr > 0);
    assert(strstr(logbuf, "[CoreMedia-stub] CMTimeMake") != NULL);
    assert(strstr(logbuf, "[CoreMedia-stub] CMTimeGetSeconds") != NULL);
    printf("  [PASS] diagnostic stderr logging & atomic call counter (%llu calls)\n",
           (unsigned long long)CMStubGetLogCount());
}

static void test_cmtime_and_timerange(void) {
    CMTime a = CMTimeMake(150, 600);      /* 0.25s */
    CMTime b = CMTimeMake(1, 2);          /* 0.50s */
    CMTime sum = CMTimeAdd(a, b);
    assert(fabs(CMTimeGetSeconds(sum) - 0.75) < 1e-9);
    assert(CMTimeCompare(a, b) < 0);
    assert(CMTimeCompare(b, a) > 0);
    assert(CMTimeCompare(CMTimeMake(300, 600), b) == 0);

    CMTime diff = CMTimeSubtract(b, a);
    assert(fabs(CMTimeGetSeconds(diff) - 0.25) < 1e-9);

    /* Rounding modes */
    CMTime third = CMTimeMake(1, 3);
    CMTime conv_half = CMTimeConvertScale(third, 1000, kCMTimeRoundingMethod_RoundHalfAwayFromZero);
    CMTime conv_ceil = CMTimeConvertScale(third, 1000, kCMTimeRoundingMethod_RoundTowardPositiveInfinity);
    assert(conv_half.value == 333 && (conv_half.flags & kCMTimeFlags_HasBeenRounded) != 0);
    assert(conv_ceil.value == 334);

    /* Dictionary round-trip & description */
    CFDictionaryRef dict = CMTimeCopyAsDictionary(sum, NULL);
    assert(dict != NULL);
    CMTime rt = CMTimeMakeFromDictionary(dict);
    assert(CMTimeCompare(sum, rt) == 0);
    CMCFRelease(dict);

    CFStringRef desc = CMTimeCopyDescription(NULL, sum);
    assert(desc != NULL && strstr(CMCFStringGetCStringPtr(desc), "0.750000") != NULL);
    CMCFRelease(desc);

    /* CMTimeRange operations */
    CMTimeRange r1 = CMTimeRangeMake(CMTimeMake(1, 1), CMTimeMake(4, 1)); /* [1, 5) */
    CMTimeRange r2 = CMTimeRangeFromTimeToTime(CMTimeMake(3, 1), CMTimeMake(8, 1)); /* [3, 8) */
    assert(CMTimeRangeContainsTime(r1, CMTimeMake(2, 1)) == 1);
    assert(CMTimeRangeContainsTime(r1, CMTimeMake(5, 1)) == 0);

    CMTimeRange inter = CMTimeRangeGetIntersection(r1, r2);
    assert(fabs(CMTimeGetSeconds(inter.start) - 3.0) < 1e-9);
    assert(fabs(CMTimeGetSeconds(inter.duration) - 2.0) < 1e-9);

    CMTimeRange uni = CMTimeRangeGetUnion(r1, r2);
    assert(fabs(CMTimeGetSeconds(uni.start) - 1.0) < 1e-9);
    assert(fabs(CMTimeGetSeconds(CMTimeRangeGetEnd(uni)) - 8.0) < 1e-9);
    assert(CMTimeRangeContainsTimeRange(uni, r1) == 1 && CMTimeRangeContainsTimeRange(uni, r2) == 1);
    printf("  [PASS] CMTime & CMTimeRange rational math, rounding, dictionary round-trip & set ops\n");
}

static void test_block_buffer_and_bytestream(void) {
    const char *hello = "CoreMedia-BlockBuffer-Payload!";
    size_t hlen = strlen(hello);

    CMBlockBufferRef bb = NULL;
    assert(CMBlockBufferCreateWithMemoryBlock(NULL, (void *)(uintptr_t)hello, hlen, NULL, NULL, 0, hlen, kCMBlockBufferAlwaysCopyDataFlag, &bb) == noErr);
    assert(CMBlockBufferGetDataLength(bb) == hlen);
    assert(CMBlockBufferIsRangeContiguous(bb, 0, hlen) == 1);

    assert(CMBlockBufferAppendMemoryBlock(bb, "ABCD", 4, NULL, NULL, 0, 4, kCMBlockBufferAlwaysCopyDataFlag) == noErr);
    assert(CMBlockBufferGetDataLength(bb) == hlen + 4);

    assert(CMBlockBufferFillDataBytes('!', bb, hlen, 2) == noErr);
    assert(CMBlockBufferReplaceDataBytes("OK", bb, hlen + 2, 2) == noErr);

    char out[64] = { 0 };
    assert(CMBlockBufferCopyDataBytes(bb, 0, hlen + 4, out) == noErr);
    assert(memcmp(out + hlen, "!!OK", 4) == 0);

    char *raw = NULL;
    size_t len_at = 0, total = 0;
    assert(CMBlockBufferGetDataPointer(bb, 10, &len_at, &total, &raw) == noErr);
    assert(total == hlen + 4 && len_at == hlen + 4 - 10 && memcmp(raw, hello + 10, 5) == 0);

    /* CMByteStream round-trip */
    CMByteStreamRef bs = NULL;
    assert(CMByteStreamCreateWritableForBlockBuffer(NULL, NULL, NULL, &bs) == noErr);
    assert(CMByteStreamAppend(bs, "STREAM-", 7) == noErr);
    assert(CMByteStreamAppendBlockBuffer(bs, bb, 0, 9) == noErr);
    CMBlockBufferRef snap = NULL;
    assert(CMCreateContiguousBlockBufferFromStream(NULL, bs, 0, 16, &snap) == noErr);
    char sbuf[32] = { 0 };
    assert(CMBlockBufferCopyDataBytes(snap, 0, 16, sbuf) == noErr);
    assert(strcmp(sbuf, "STREAM-CoreMedia") == 0);

    CMCFRelease(snap);
    CMCFRelease(bs);
    CMCFRelease(bb);
    printf("  [PASS] CMBlockBuffer & CMByteStream read/write/append/contiguous round-trip\n");
}

static OSStatus count_samples_cb(CMSampleBufferRef sbuf, CMItemCount index, void *refcon) {
    (void)sbuf;
    CMItemCount *acc = (CMItemCount *)refcon;
    *acc += (index + 1);
    return noErr;
}

static void test_format_description_and_sample_buffer(void) {
    static const uint8_t vps[] = { 0x40, 0x01, 0x0c, 0x01, 0xff, 0xff };
    static const uint8_t sps[] = { 0x42, 0x01, 0x01, 0x01, 0x60, 0x00 };
    static const uint8_t pps[] = { 0x44, 0x01, 0xc1, 0x73, 0xd1, 0x89 };
    const uint8_t *ps_ptrs[3] = { vps, sps, pps };
    const size_t ps_sizes[3] = { sizeof(vps), sizeof(sps), sizeof(pps) };

    CMFormatDescriptionRef hevc_fd = NULL;
    assert(CMVideoFormatDescriptionCreateFromHEVCParameterSets(NULL, 3, ps_ptrs, ps_sizes, 4, NULL, &hevc_fd) == noErr);
    assert(CMFormatDescriptionGetMediaType(hevc_fd) == kCMMediaType_Video);
    assert(CMFormatDescriptionGetMediaSubType(hevc_fd) == 0x68766331u);
    CMVideoDimensions dims = CMVideoFormatDescriptionGetDimensions(hevc_fd);
    assert(dims.width == 1920 && dims.height == 1080);

    const uint8_t *got_sps = NULL;
    size_t got_sz = 0, got_cnt = 0;
    int got_nal = 0;
    assert(CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(hevc_fd, 1, &got_sps, &got_sz, &got_cnt, &got_nal) == noErr);
    assert(got_cnt == 3 && got_nal == 4 && got_sz == sizeof(sps) && memcmp(got_sps, sps, sizeof(sps)) == 0);

    /* Big-endian QuickTime ImageDescription round-trip */
    CMBlockBufferRef id_bb = NULL;
    assert(CMVideoFormatDescriptionCopyAsBigEndianImageDescriptionBlockBuffer(NULL, hevc_fd, 0, NULL, &id_bb) == noErr);
    CMVideoFormatDescriptionRef parsed_fd = NULL;
    assert(CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionBlockBuffer(NULL, id_bb, 0, NULL, &parsed_fd) == noErr);
    assert(CMFormatDescriptionEqualIgnoringExtensionKeys(hevc_fd, parsed_fd, NULL, NULL) == 1);

    /* CMSampleBuffer with 3 samples + attachments propagation */
    uint8_t frame_bytes[300];
    memset(frame_bytes, 0x5A, sizeof(frame_bytes));
    CMBlockBufferRef data_bb = NULL;
    assert(CMBlockBufferCreateWithMemoryBlock(NULL, frame_bytes, sizeof(frame_bytes), NULL, NULL, 0, sizeof(frame_bytes), kCMBlockBufferAlwaysCopyDataFlag, &data_bb) == noErr);

    CMSampleTimingInfo ti = {
        CMTimeMake(10, 600),   /* duration: 1/60s */
        CMTimeMake(600, 600),  /* PTS: 1.0s */
        CMTimeMake(590, 600)   /* DTS */
    };
    size_t sample_sz = 100;
    CMSampleBufferRef sb = NULL;
    assert(CMSampleBufferCreateReady(NULL, data_bb, hevc_fd, 3, 1, &ti, 1, &sample_sz, &sb) == noErr);
    assert(CMSampleBufferIsValid(sb) == 1 && CMSampleBufferDataIsReady(sb) == 1);
    assert(CMSampleBufferGetNumSamples(sb) == 3);
    assert(CMSampleBufferGetTotalSampleSize(sb) == 300);
    assert(CMSampleBufferGetSampleSize(sb, 2) == 100);
    assert(fabs(CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sb)) - 1.0) < 1e-9);
    assert(fabs(CMTimeGetSeconds(CMSampleBufferGetOutputDuration(sb)) - 0.05) < 1e-9);

    CMItemCount cb_sum = 0;
    assert(CMSampleBufferCallForEachSample(sb, count_samples_cb, &cb_sum) == noErr);
    assert(cb_sum == 6); /* (0+1) + (1+1) + (2+1) */

    CFStringRef kCustom = CMCFStringCreate("TestTrackLabel");
    CFStringRef vCustom = CMCFStringCreate("MainCamera");
    CMSetAttachment(sb, kCustom, vCustom, kCMAttachmentMode_ShouldPropagate);

    CMSampleTimingInfo new_ti = { CMTimeMake(10, 600), CMTimeMake(1200, 600), kCMTimeInvalid };
    CMSampleBufferRef sb2 = NULL;
    assert(CMSampleBufferCreateCopyWithNewTiming(NULL, sb, 1, &new_ti, &sb2) == noErr);
    CMAttachmentMode mode = 0;
    CFTypeRef propagated = CMGetAttachment(sb2, kCustom, &mode);
    assert(propagated != NULL && mode == kCMAttachmentMode_ShouldPropagate);
    assert(strcmp(CMCFStringGetCStringPtr((CFStringRef)propagated), "MainCamera") == 0);

    CMCFRelease(kCustom); CMCFRelease(vCustom);
    CMCFRelease(sb2); CMCFRelease(sb); CMCFRelease(data_bb);
    CMCFRelease(parsed_fd); CMCFRelease(id_bb); CMCFRelease(hevc_fd);
    printf("  [PASS] CMVideoFormatDescription (HEVC + ImageDescription) & CMSampleBuffer + attachments\n");
}

static void *sem_signaler_thread(void *arg) {
    FigSemaphoreRef sem = (FigSemaphoreRef)arg;
    struct timespec ts = { 0, 5000000L }; /* 5 ms */
    nanosleep(&ts, NULL);
    FigSemaphoreSignal(sem);
    return NULL;
}

static void test_clocks_queues_tags_sync_and_figcf(void) {
    /* Clock + Timebase + CMSync */
    CMClockRef host = CMClockGetHostTimeClock();
    assert(host != NULL);
    CMTime t0 = CMClockGetTime(host);
    assert((t0.flags & kCMTimeFlags_Valid) != 0 && t0.value > 0);
    uint64_t sys_u = CMClockConvertHostTimeToSystemUnits(t0);
    assert(CMTimeCompare(CMClockMakeHostTimeFromSystemUnits(sys_u), t0) == 0);

    CMTimebaseRef tb = NULL, child_tb = NULL;
    assert(CMTimebaseCreateWithSourceClock(NULL, host, &tb) == noErr);
    assert(CMTimebaseSetTime(tb, CMTimeMake(10, 1)) == noErr);
    assert(CMTimebaseSetRate(tb, 2.0) == noErr);
    assert(CMTimebaseCreateReadOnlyTimebase(NULL, tb, &child_tb) == noErr);
    assert(CMTimebaseSetRate(child_tb, 1.0) == kCMTimebaseError_ReadOnly);
    assert(fabs(CMTimebaseGetEffectiveRate(child_tb) - 2.0) < 1e-9);
    assert(fabs(CMSyncGetRelativeRate(tb, host) - 2.0) < 1e-9);
    CMCFRelease(child_tb);
    CMCFRelease(tb);

    /* CMSimpleQueue */
    CMSimpleQueueRef sq = NULL;
    assert(CMSimpleQueueCreate(NULL, 2, &sq) == noErr);
    int x = 11, y = 22, z = 33;
    assert(CMSimpleQueueEnqueue(sq, &x) == noErr);
    assert(CMSimpleQueueEnqueue(sq, &y) == noErr);
    assert(CMSimpleQueueEnqueue(sq, &z) == kCMSimpleQueueError_QueueIsFull);
    assert(CMSimpleQueueDequeue(sq) == &x);
    assert(CMSimpleQueueDequeue(sq) == &y);
    assert(CMSimpleQueueDequeue(sq) == NULL);
    CMCFRelease(sq);

    /* CMTag, CMTagCollection & CMTaggedBufferGroup */
    CMTag tags[2] = { kCMTagStereoLeftEye, CMTagMakeWithSInt64Value(kCMTagCategory_VideoLayerID, 7) };
    assert(CMTagGetSInt64Value(tags[1]) == 7);
    CMTagCollectionRef tc = NULL;
    assert(CMTagCollectionCreate(NULL, tags, 2, &tc) == noErr);
    CMTag found;
    CMItemCount copied = 0;
    assert(CMTagCollectionGetTagsWithCategory(tc, kCMTagCategory_VideoLayerID, &found, 1, &copied) == noErr);
    assert(copied == 1 && CMTagGetSInt64Value(found) == 7);

    CFMutableArrayRef tcs = CMCFArrayCreateMutable();
    CFMutableArrayRef bufs = CMCFArrayCreateMutable();
    FigCFArrayAppendValue(tcs, tc);
    FigCFArrayAppendValue(bufs, (CFTypeRef)0xCAFEBABE00ULL);
    CMTaggedBufferGroupRef grp = NULL;
    assert(CMTaggedBufferGroupCreate(NULL, tcs, bufs, &grp) == noErr);
    assert(CMTaggedBufferGroupGetCount(grp) == 1);
    assert(CMTaggedBufferGroupGetTagCollectionAtIndex(grp, 0) == tc);
    assert(CMTaggedBufferGroupGetCVPixelBufferAtIndex(grp, 0) == (CVPixelBufferRef)0xCAFEBABE00ULL);
    CMCFRelease(grp); CMCFRelease(bufs); CMCFRelease(tcs); CMCFRelease(tc);

    /* FigSemaphore + FigReentrantMutex + FigReadWriteLock + FigAtomic */
    FigSemaphoreRef sem = NULL;
    assert(FigSemaphoreCreate(&sem) == noErr);
    assert(FigSemaphoreWaitRelative(sem, CMTimeMake(1, 1000)) != noErr); /* immediate timeout */
    pthread_t th;
    assert(pthread_create(&th, NULL, sem_signaler_thread, sem) == 0);
    assert(FigSemaphoreWaitRelative(sem, CMTimeMake(2, 1)) == noErr);
    pthread_join(th, NULL);
    FigSemaphoreDestroy(sem);

    FigReentrantMutexRef rm = FigReentrantMutexCreate();
    FigReentrantMutexLock(rm);
    FigReentrantMutexLock(rm); /* recursive! */
    FigReentrantMutexUnlock(rm);
    FigReentrantMutexUnlock(rm);
    FigReentrantMutexDestroy(rm);

    volatile int32_t ctr = 10;
    assert(FigAtomicIncrement32(&ctr) == 11);
    assert(FigAtomicDecrement32(&ctr) == 10);

    /* FigCFDictionary & FigCFArray typed accessors */
    CFMutableDictionaryRef d = CMCFDictionaryCreateMutable();
    CFStringRef k1 = CMCFStringCreate("BitRate");
    FigCFDictionarySetInt64(d, k1, 12000000LL);
    int64_t br = 0;
    assert(FigCFDictionaryGetInt64IfPresent(d, k1, &br) == 1 && br == 12000000LL);
    CMCFRelease(k1);
    CMCFRelease(d);
    printf("  [PASS] CMClock, CMTimebase, CMSync, CMSimpleQueue, CMTag*, FigSemaphore & FigCF*\n");
}

static void test_all_585_symbols_and_macho_aliases(void) {
    static const char *const expected[] = {
#define CM_EXPECTED_SYM(name) name,
#include "cm_expected_symbols.inc"
#undef CM_EXPECTED_SYM
    };
    const size_t count = sizeof(expected) / sizeof(expected[0]);
    assert(count == 585);

    void *dl = dlopen("./libCoreMedia_additions.so", RTLD_NOW);
    assert(dl != NULL);

    for (size_t i = 0; i < count; i++) {
        const char *elf_sym = expected[i];
        char macho_sym[256];
        snprintf(macho_sym, sizeof(macho_sym), "_%s", elf_sym);

        void *p_elf = dlsym(dl, elf_sym);
        void *p_macho = dlsym(dl, macho_sym);
        if (!p_elf || !p_macho) {
            fprintf(stderr, "MISSING SYMBOL: %s (elf=%p, macho=%p)\n", elf_sym, p_elf, p_macho);
            assert(p_elf != NULL && p_macho != NULL);
        }

        /* Verify CFStringRef constants dereference to valid non-empty strings */
        if ((strncmp(elf_sym, "kCM", 3) == 0 || strncmp(elf_sym, "kFig", 4) == 0) &&
            strncmp(elf_sym, "kCMTimeInvalid", 14) != 0 &&
            strncmp(elf_sym, "kCMTimeIndefinite", 17) != 0 &&
            strncmp(elf_sym, "kCMTimePositiveInfinity", 23) != 0 &&
            strncmp(elf_sym, "kCMTimeNegativeInfinity", 23) != 0 &&
            strncmp(elf_sym, "kCMTimeZero", 11) != 0 &&
            strncmp(elf_sym, "kCMTimeRangeInvalid", 19) != 0 &&
            strncmp(elf_sym, "kCMTag", 6) != 0 &&
            strncmp(elf_sym, "kFigTag", 7) != 0) {
            CFStringRef sref = *(const CFStringRef *)p_elf;
            const char *cs = CMCFStringGetCStringPtr(sref);
            assert(sref != NULL && cs != NULL && cs[0] != '\0');
        }
    }
    dlclose(dl);
    printf("  [PASS] verified 585 / 585 ELF + 585 / 585 Mach-O CoreMedia symbols (%zu total lookups)\n", count * 2);
}

int main(void) {
    printf("=== libCoreMedia_additions verification suite ===\n");
    test_logging_telemetry();
    test_cmtime_and_timerange();
    test_block_buffer_and_bytestream();
    test_format_description_and_sample_buffer();
    test_clocks_queues_tags_sync_and_figcf();
    test_all_585_symbols_and_macho_aliases();
    printf("ALL CoreMedia TESTS PASSED (585/585 Xcode 27.2 symbols verified).\n");
    return 0;
}
