#include "AudioToolbox_additions.h"
#include "AudioToolbox_objc.h"

#include <math.h>
#include <stdint.h>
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

/* Build a valid 16-bit stereo 48kHz RIFF/WAVE image in memory */
static size_t build_test_wav(uint8_t *buf, size_t cap, const int16_t *samples, size_t num_frames) {
    uint32_t data_bytes = (uint32_t)(num_frames * 4U); /* 2 ch * 2 bytes */
    uint32_t riff_size = 36U + data_bytes;
    if (cap < 44U + data_bytes) return 0;
    memcpy(buf + 0, "RIFF", 4);
    memcpy(buf + 4, &riff_size, 4);
    memcpy(buf + 8, "WAVE", 4);
    memcpy(buf + 12, "fmt ", 4);
    uint32_t fmt_size = 16U;
    uint16_t audio_fmt = 1U; /* PCM */
    uint16_t chans = 2U;
    uint32_t sr = 48000U;
    uint32_t byte_rate = 48000U * 4U;
    uint16_t block_align = 4U;
    uint16_t bits = 16U;
    memcpy(buf + 16, &fmt_size, 4);
    memcpy(buf + 20, &audio_fmt, 2);
    memcpy(buf + 22, &chans, 2);
    memcpy(buf + 24, &sr, 4);
    memcpy(buf + 28, &byte_rate, 4);
    memcpy(buf + 32, &block_align, 2);
    memcpy(buf + 34, &bits, 2);
    memcpy(buf + 36, "data", 4);
    memcpy(buf + 40, &data_bytes, 4);
    memcpy(buf + 44, samples, data_bytes);
    return 44U + data_bytes;
}

/* ============================================================================
 * Suite 1: AudioServices SystemSound & Clang Completion Block Invocation
 * ============================================================================ */
typedef struct SoundCompletionBlock {
    ATVoidBlockLiteral hdr;
    int invoked;
} SoundCompletionBlock;

static void on_sound_complete(void *blk_self) {
    SoundCompletionBlock *b = (SoundCompletionBlock *)blk_self;
    b->invoked++;
}

static int test_audio_services_and_completion_block(void) {
    SystemSoundID sid = 0;
    CHECK(AudioServicesCreateSystemSoundID("/System/Library/Sounds/Tink.aiff", &sid) == noErr && sid != 0U, "CreateSystemSoundID");

    UInt32 uiSound = 0;
    UInt32 sz = sizeof(uiSound);
    CHECK(AudioServicesGetProperty(kAudioServicesPropertyIsUISound, sizeof(sid), &sid, &sz, &uiSound) == noErr && uiSound == 1U, "default IsUISound == 1");

    uiSound = 0U;
    CHECK(AudioServicesSetProperty(kAudioServicesPropertyIsUISound, sizeof(sid), &sid, sizeof(uiSound), &uiSound) == noErr, "SetProperty IsUISound=0");
    CHECK(AudioServicesGetProperty(kAudioServicesPropertyIsUISound, sizeof(sid), &sid, &sz, &uiSound) == noErr && uiSound == 0U, "verified IsUISound == 0");

    AudioServicesPlaySystemSound(sid);
    CHECK(AudioServicesStopSystemSound(sid, 1) == noErr, "StopSystemSound");

    SoundCompletionBlock blk;
    memset(&blk, 0, sizeof(blk));
    blk.hdr.invoke = on_sound_complete;
    AudioServicesPlaySystemSoundWithCompletion(sid, &blk);
    CHECK(blk.invoked == 1, "completion block invoked once");

    CHECK(AudioServicesDisposeSystemSoundID(sid) == noErr, "DisposeSystemSoundID");
    CHECK(AudioServicesDisposeSystemSoundID(sid) != noErr, "double dispose rejected");
    return 1;
}

/* ============================================================================
 * Suite 2: AudioComponent Wildcard Discovery
 * ============================================================================ */
static int test_audio_component_discovery(void) {
    CHECK(AudioComponentCount(NULL) >= 6U, "at least 6 builtin Apple AudioComponents");

    AudioComponentDescription outFilter = { kAudioUnitType_Output, 0, kAudioUnitManufacturer_Apple, 0, 0 };
    CHECK(AudioComponentCount(&outFilter) == 3U, "3 Apple output AudioComponents");

    AudioComponent c1 = AudioComponentFindNext(NULL, &outFilter);
    AudioComponent c2 = AudioComponentFindNext(c1, &outFilter);
    AudioComponent c3 = AudioComponentFindNext(c2, &outFilter);
    AudioComponent c4 = AudioComponentFindNext(c3, &outFilter);
    CHECK(c1 && c2 && c3 && !c4, "iterates exact 3 matching components");

    AudioComponentDescription desc;
    UInt32 ver = 0;
    CHECK(AudioComponentGetDescription(c1, &desc) == noErr && desc.componentSubType == kAudioUnitSubType_DefaultOutput, "first is DefaultOutput");
    CHECK(AudioComponentGetVersion(c1, &ver) == noErr && ver >= 0x00010000U, "component version");
    return 1;
}

/* ============================================================================
 * Suite 3: AudioUnit Properties, Listeners, Parameters & Render Callback
 * ============================================================================ */
typedef struct ListenerProbe {
    int hits;
    AudioUnitPropertyID last_prop;
} ListenerProbe;

static void on_prop_changed(void *refcon, AudioUnit unit, AudioUnitPropertyID prop, AudioUnitScope scope, AudioUnitElement elem) {
    (void)unit; (void)scope; (void)elem;
    ListenerProbe *p = (ListenerProbe *)refcon;
    p->hits++;
    p->last_prop = prop;
}

static OSStatus synth_dc_callback(void *refcon,
                                  AudioUnitRenderActionFlags *flags,
                                  const AudioTimeStamp *ts,
                                  UInt32 bus,
                                  UInt32 frames,
                                  AudioBufferList *ioData) {
    (void)flags; (void)ts; (void)bus;
    float dc = *(const float *)refcon;
    float *out = (float *)ioData->mBuffers[0].mData;
    for (UInt32 i = 0; i < frames * 2U; ++i) out[i] = dc;
    return noErr;
}

static int test_audio_unit_dsp_and_listeners(void) {
    AudioComponentDescription desc = { kAudioUnitType_Output, kAudioUnitSubType_DefaultOutput, kAudioUnitManufacturer_Apple, 0, 0 };
    AudioComponent comp = AudioComponentFindNext(NULL, &desc);
    AudioUnit au = NULL;
    CHECK(AudioComponentInstanceNew(comp, &au) == noErr && au != NULL, "AudioComponentInstanceNew");

    ListenerProbe lprobe = {0, 0};
    CHECK(AudioUnitAddPropertyListener(au, kAudioUnitProperty_SampleRate, on_prop_changed, &lprobe) == noErr, "AddPropertyListener");

    Float64 sr = 96000.0;
    CHECK(AudioUnitSetProperty(au, kAudioUnitProperty_SampleRate, kAudioUnitScope_Output, 0, &sr, sizeof(sr)) == noErr, "SetProperty SampleRate");
    CHECK(lprobe.hits == 1 && lprobe.last_prop == kAudioUnitProperty_SampleRate, "listener fired on SetProperty");

    Float64 gotSr = 0.0;
    UInt32 sz = sizeof(gotSr);
    CHECK(AudioUnitGetProperty(au, kAudioUnitProperty_SampleRate, kAudioUnitScope_Output, 0, &gotSr, &sz) == noErr && gotSr == 96000.0, "GetProperty SampleRate");

    CHECK(AudioUnitRemovePropertyListenerWithUserData(au, kAudioUnitProperty_SampleRate, on_prop_changed, &lprobe) == noErr, "RemovePropertyListener");
    sr = 44100.0;
    AudioUnitSetProperty(au, kAudioUnitProperty_SampleRate, kAudioUnitScope_Output, 0, &sr, sizeof(sr));
    CHECK(lprobe.hits == 1, "removed listener did not fire");

    CHECK(AudioUnitSetParameter(au, 7U, kAudioUnitScope_Global, 0, -6.5f, 0) == noErr, "SetParameter");
    AudioUnitParameterValue pval = 0.0f;
    CHECK(AudioUnitGetParameter(au, 7U, kAudioUnitScope_Global, 0, &pval) == noErr, "GetParameter");
    CHECK_NEAR(pval, -6.5f, 1e-5, "parameter value roundtrip");

    /* Render before initialize must fail with kAudioUnitErr_Uninitialized */
    float pcm[128 * 2];
    AudioBufferList abl = { 1, { { 2, sizeof(pcm), pcm } } };
    AudioTimeStamp ts;
    memset(&ts, 0, sizeof(ts));
    CHECK(AudioUnitRender(au, NULL, &ts, 0, 128, &abl) == kAudioUnitErr_Uninitialized, "render before init rejected");

    float dcVal = 0.375f;
    AURenderCallbackStruct rcb = { synth_dc_callback, &dcVal };
    CHECK(AudioUnitSetProperty(au, kAudioUnitProperty_SetRenderCallback, kAudioUnitScope_Input, 0, &rcb, sizeof(rcb)) == noErr, "SetRenderCallback");
    CHECK(AudioUnitInitialize(au) == noErr, "AudioUnitInitialize");
    CHECK(AudioUnitRender(au, NULL, &ts, 0, 128, &abl) == noErr, "AudioUnitRender");
    CHECK_NEAR(pcm[0], 0.375f, 1e-6, "render callback populated sample 0");
    CHECK_NEAR(pcm[255], 0.375f, 1e-6, "render callback populated sample 255");

    CHECK(AudioUnitUninitialize(au) == noErr, "AudioUnitUninitialize");
    CHECK(AudioComponentInstanceDispose(au) == noErr, "AudioComponentInstanceDispose");
    return 1;
}

/* ============================================================================
 * Suite 4: AudioFormat ASBD Calculation & Format Naming
 * ============================================================================ */
static int test_audio_format_properties(void) {
    AudioStreamBasicDescription spec;
    memset(&spec, 0, sizeof(spec));
    spec.mSampleRate = 48000.0;
    spec.mFormatID = kAudioFormatLinearPCM;
    spec.mFormatFlags = kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked;
    spec.mChannelsPerFrame = 2U;
    spec.mBitsPerChannel = 16U;

    UInt32 infoSz = 0;
    CHECK(AudioFormatGetPropertyInfo(kAudioFormatProperty_FormatInfo, sizeof(spec), &spec, &infoSz) == noErr && infoSz == sizeof(spec), "FormatInfo size");
    UInt32 ioSz = sizeof(spec);
    CHECK(AudioFormatGetProperty(kAudioFormatProperty_FormatInfo, sizeof(spec), &spec, &ioSz, &spec) == noErr, "GetProperty FormatInfo");
    CHECK(spec.mBytesPerFrame == 4U && spec.mBytesPerPacket == 4U && spec.mFramesPerPacket == 1U, "16-bit stereo -> 4 bytes/frame");

    char name[64] = "";
    ioSz = sizeof(name);
    spec.mFormatID = kAudioFormatMPEG4AAC;
    CHECK(AudioFormatGetProperty(kAudioFormatProperty_FormatName, sizeof(spec), &spec, &ioSz, name) == noErr, "FormatName");
    CHECK(strcmp(name, "MPEG-4 AAC") == 0, "AAC format name");
    return 1;
}

/* ============================================================================
 * Suite 5: AudioFile Callback Reader & URL Reader on Real RIFF/WAVE Data
 * ============================================================================ */
typedef struct MemWav {
    uint8_t data[512];
    size_t len;
} MemWav;

static OSStatus mem_wav_read(void *client, SInt64 pos, UInt32 req, void *buf, UInt32 *actual) {
    MemWav *m = (MemWav *)client;
    if (pos < 0 || (size_t)pos >= m->len) { *actual = 0; return kAudioFileEndOfFileError; }
    size_t avail = m->len - (size_t)pos;
    size_t n = req < avail ? req : avail;
    memcpy(buf, m->data + pos, n);
    *actual = (UInt32)n;
    return noErr;
}

static SInt64 mem_wav_size(void *client) {
    return (SInt64)((MemWav *)client)->len;
}

static int test_audio_file_wav_callbacks_and_url(void) {
    int16_t frames[8] = { 16384, -16384, 8192, -8192, 32767, -32768, 0, 4096 };
    MemWav mw;
    mw.len = build_test_wav(mw.data, sizeof(mw.data), frames, 4);
    CHECK(mw.len == 60U, "built 60-byte 4-frame stereo WAV");

    AudioFileID af = NULL;
    CHECK(AudioFileOpenWithCallbacks(&mw, mem_wav_read, NULL, mem_wav_size, NULL, 0, &af) == noErr && af != NULL, "AudioFileOpenWithCallbacks");

    AudioStreamBasicDescription dfmt;
    UInt32 sz = sizeof(dfmt);
    CHECK(AudioFileGetProperty(af, kAudioFilePropertyDataFormat, &sz, &dfmt) == noErr, "GetProperty DataFormat");
    CHECK_NEAR(dfmt.mSampleRate, 48000.0, 1e-6, "parsed WAV 48000Hz");
    CHECK(dfmt.mChannelsPerFrame == 2U && dfmt.mBitsPerChannel == 16U, "parsed WAV stereo 16-bit");

    uint64_t byteCount = 0;
    sz = sizeof(byteCount);
    CHECK(AudioFileGetProperty(af, kAudioFilePropertyAudioDataByteCount, &sz, &byteCount) == noErr && byteCount == 16ULL, "16 data bytes");

    int16_t readBack[8] = {0};
    UInt32 numBytes = sizeof(readBack);
    CHECK(AudioFileReadBytes(af, 0, 0, &numBytes, readBack) == noErr && numBytes == 16U, "AudioFileReadBytes");
    CHECK(readBack[0] == 16384 && readBack[1] == -16384 && readBack[4] == 32767, "WAV sample bytes exact");
    CHECK(AudioFileClose(af) == noErr, "AudioFileClose");

    /* Write temp WAV file and test AudioFileOpenURL + ExtAudioFile int16->float32 conversion */
    const char *tmpPath = "/tmp/at_test_sample.wav";
    FILE *fp = fopen(tmpPath, "wb");
    CHECK(fp != NULL, "create temp wav");
    fwrite(mw.data, 1, mw.len, fp);
    fclose(fp);

    AudioFileID urlAf = NULL;
    CHECK(AudioFileOpenURL(tmpPath, 1, 0, &urlAf) == noErr && urlAf != NULL, "AudioFileOpenURL");
    ExtAudioFileRef eaf = NULL;
    CHECK(ExtAudioFileWrapAudioFileID(urlAf, 0, &eaf) == noErr && eaf != NULL, "ExtAudioFileWrapAudioFileID");

    SInt64 lenFrames = 0;
    sz = sizeof(lenFrames);
    CHECK(ExtAudioFileGetProperty(eaf, kExtAudioFileProperty_FileLengthFrames, &sz, &lenFrames) == noErr && lenFrames == 4, "FileLengthFrames == 4");

    AudioStreamBasicDescription clientFloat = {
        48000.0, kAudioFormatLinearPCM, kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked,
        8, 1, 8, 2, 32, 0
    };
    CHECK(ExtAudioFileSetProperty(eaf, kExtAudioFileProperty_ClientDataFormat, sizeof(clientFloat), &clientFloat) == noErr, "Set ClientDataFormat float32");

    float converted[8] = {0};
    AudioBufferList cabl = { 1, { { 2, sizeof(converted), converted } } };
    UInt32 reqFrames = 4U;
    CHECK(ExtAudioFileRead(eaf, &reqFrames, &cabl) == noErr && reqFrames == 4U, "ExtAudioFileRead 4 frames");
    CHECK_NEAR(converted[0], 0.5f, 1e-4, "16384 / 32768 == +0.5f");
    CHECK_NEAR(converted[1], -0.5f, 1e-4, "-16384 / 32768 == -0.5f");
    CHECK_NEAR(converted[2], 0.25f, 1e-4, "8192 / 32768 == +0.25f");
    CHECK_NEAR(converted[5], -1.0f, 1e-4, "-32768 / 32768 == -1.0f");

    CHECK(ExtAudioFileDispose(eaf) == noErr, "ExtAudioFileDispose");
    CHECK(AudioFileClose(urlAf) == noErr, "AudioFileClose wrapped");
    unlink(tmpPath);
    return 1;
}

/* ============================================================================
 * Suite 6: ExtendedAudioBufferList & CACentralStateDump
 * ============================================================================ */
static int test_extended_abl_and_state_dump(void) {
    ExtendedAudioBufferList *eabl = ExtendedAudioBufferList_Create(2U, 1U, 1024U);
    CHECK(eabl != NULL, "ExtendedAudioBufferList_Create");
    AudioBufferList *abl = ExtendedAudioBufferList_GetBufferList(eabl);
    CHECK(abl != NULL && abl->mNumberBuffers == 2U, "2 buffers allocated");
    CHECK(((uintptr_t)abl->mBuffers[0].mData % 64U) == 0U, "64-byte aligned buffer 0");
    CHECK(((uintptr_t)abl->mBuffers[1].mData % 64U) == 0U, "64-byte aligned buffer 1");

    memset(abl->mBuffers[0].mData, 0x7F, 512);
    CHECK(ExtendedAudioBufferList_Prepare(eabl, 512U, 1) == noErr, "Prepare with zeroFill=1");
    CHECK(((uint8_t *)abl->mBuffers[0].mData)[0] == 0U && abl->mBuffers[0].mDataByteSize == 512U, "buffer zeroed & resized");
    CHECK(ExtendedAudioBufferList_Prepare(eabl, 8192U, 0) == kAudio_MemFullError, "exceeding slab capacity rejected");
    ExtendedAudioBufferList_Destroy(eabl);

    uint64_t tok = CACentralStateDumpRegisterSubsystem("XcodeAudioPreview", NULL);
    CHECK(tok > 0ULL, "CACentralStateDumpRegisterSubsystem");
    CACentralStateDumpUnregisterSubsystem(tok);
    return 1;
}

/* ============================================================================
 * Suite 7: Objective-C AUAudioUnit v3, Buses, ParameterTree & STSController
 * ============================================================================ */
static int test_objc_auaudiounit_and_stscontroller(void) {
    CHECK(objc_getClass("AUAudioUnit") != Nil, "AUAudioUnit class registered");
    CHECK(objc_getClass("STSController") != Nil, "STSController class registered");

    AudioComponentDescription desc = { kAudioUnitType_Output, kAudioUnitSubType_HALOutput, kAudioUnitManufacturer_Apple, 0, 0 };
    OSStatus err = -1;
    AUAudioUnit *au = [AUAudioUnit instantiateWithComponentDescription:desc options:0 error:&err];
    CHECK(au != nil && err == noErr, "AUAudioUnit instantiated");
    CHECK([au canPerformInput] == YES && [au canPerformOutput] == YES, "AUHAL supports input & output");
    [au setMaximumFramesToRender:1024U];
    CHECK([au maximumFramesToRender] == 1024U, "maximumFramesToRender");

    CHECK([[au outputBuses] count] == 1U, "1 output bus");
    AUAudioUnitBus *bus0 = [[au outputBuses] objectAtIndexedSubscript:0];
    CHECK(bus0 != nil && [bus0 isEnabled] == YES, "output bus 0 enabled");

    AUParameter *gain = [AUParameter parameterWithIdentifier:"gain" name:"Output Gain" address:100ULL min:-96.0f max:12.0f];
    [gain setValue:24.0f]; /* Clamped to max 12.0 */
    CHECK_NEAR([gain value], 12.0f, 1e-5, "AUParameter clamps to maxValue");
    AUParameter *children[1] = { gain };
    AUParameterTree *tree = [AUParameterTree createTreeWithChildren:children count:1];
    [au setParameterTree:tree];
    CHECK([[au parameterTree] parameterWithAddress:100ULL] == gain, "parameterWithAddress lookup");

    AUAudioUnitPreset *preset = [AUAudioUnitPreset presetWithNumber:3 name:"StudioVoice"];
    [au setCurrentPreset:preset];
    CHECK(strcmp([[au currentPreset] name], "StudioVoice") == 0, "currentPreset");

    CHECK([au allocateRenderResourcesAndReturnError:&err] == YES && [au renderResourcesAllocated] == YES, "allocateRenderResources");
    [au deallocateRenderResources];
    CHECK([au renderResourcesAllocated] == NO, "deallocateRenderResources");

    [preset release];
    [tree release];
    [gain release];
    [au release];

    STSController *sts = [STSController sharedController];
    CHECK(sts != nil && [sts isSpatialAudioSupported] == YES, "STSController sharedController");
    CHECK([sts startTracking] == YES && [sts isTrackingEnabled] == YES, "STSController startTracking");
    [sts setHeadPoseYaw:15.5 pitch:-4.0 roll:1.25];
    CHECK_NEAR([sts headPoseYaw], 15.5, 1e-9, "STSController yaw");
    CHECK_NEAR([sts headPosePitch], -4.0, 1e-9, "STSController pitch");
    CHECK([sts sampleCount] == 1ULL, "STSController sampleCount");
    [sts resetPose];
    CHECK_NEAR([sts headPoseYaw], 0.0, 1e-9, "STSController resetPose");
    [sts stopTracking];
    CHECK([sts isTrackingEnabled] == NO, "STSController stopTracking");
    return 1;
}

int main(void) {
    printf("=== AudioToolbox Substantive Additions Test Suite ===\n");
    RUN_SUITE(test_audio_services_and_completion_block);
    RUN_SUITE(test_audio_component_discovery);
    RUN_SUITE(test_audio_unit_dsp_and_listeners);
    RUN_SUITE(test_audio_format_properties);
    RUN_SUITE(test_audio_file_wav_callbacks_and_url);
    RUN_SUITE(test_extended_abl_and_state_dump);
    RUN_SUITE(test_objc_auaudiounit_and_stscontroller);

    printf("-----------------------------------------------------\n");
    printf("Summary: %d/7 suites passed, %d/%d assertions passed (logged API calls: %llu)\n",
           g_suites_passed,
           g_total_checks - g_failed_checks,
           g_total_checks,
           (unsigned long long)ATAdditionsGetLoggedCallCount());
    return (g_failed_checks == 0 && g_suites_passed == 7) ? 0 : 1;
}
