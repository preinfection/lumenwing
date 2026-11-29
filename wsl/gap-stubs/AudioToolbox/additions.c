#define _POSIX_C_SOURCE 200809L

#include "AudioToolbox_additions.h"

#include <math.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ============================================================================
 * 0. Structured Diagnostic Call Logger
 * ============================================================================ */

static atomic_uint_fast64_t g_at_call_count = 0;
static int g_at_log_stderr = -1;
static pthread_mutex_t g_at_log_mutex = PTHREAD_MUTEX_INITIALIZER;
static char g_at_last_func[96] = "";

void ATAdditionsSetLogStderr(bool enabled) {
    pthread_mutex_lock(&g_at_log_mutex);
    g_at_log_stderr = enabled ? 1 : 0;
    pthread_mutex_unlock(&g_at_log_mutex);
}

uint64_t ATAdditionsGetLoggedCallCount(void) {
    return atomic_load(&g_at_call_count);
}

const char *ATAdditionsGetLastLoggedFunction(void) {
    return g_at_last_func;
}

void ATAdditionsLogCall(const char *func, const char *fmt, ...) {
    atomic_fetch_add(&g_at_call_count, 1);
    pthread_mutex_lock(&g_at_log_mutex);
    if (g_at_log_stderr < 0) {
        const char *env = getenv("LUMENWING_AT_LOG");
        g_at_log_stderr = (env && *env && strcmp(env, "0") != 0) ? 1 : 0;
    }
    if (func) snprintf(g_at_last_func, sizeof(g_at_last_func), "%s", func);
    if (g_at_log_stderr > 0) {
        fprintf(stderr, "[AudioToolbox] %s(", func ? func : "unknown");
        if (fmt && *fmt) {
            va_list ap;
            va_start(ap, fmt);
            vfprintf(stderr, fmt, ap);
            va_end(ap);
        }
        fprintf(stderr, ")\n");
    }
    pthread_mutex_unlock(&g_at_log_mutex);
}

/* ============================================================================
 * 1. AudioServices System Sound Registry & Completion Block Engine
 * ============================================================================ */

#define AT_MAX_SOUNDS 128

typedef struct ATSystemSoundSlot {
    bool active;
    bool playing;
    SystemSoundID id;
    char path[256];
    UInt32 is_ui_sound;
    UInt32 complete_if_dies;
    uint32_t play_count;
} ATSystemSoundSlot;

static ATSystemSoundSlot g_sounds[AT_MAX_SOUNDS];
static SystemSoundID g_next_sound_id = 5000U;
static pthread_mutex_t g_sound_mutex = PTHREAD_MUTEX_INITIALIZER;

static ATSystemSoundSlot *at_find_sound_locked(SystemSoundID sid) {
    for (size_t i = 0; i < AT_MAX_SOUNDS; ++i) {
        if (g_sounds[i].active && g_sounds[i].id == sid) return &g_sounds[i];
    }
    return NULL;
}

OSStatus AudioServicesCreateSystemSoundID(const char *inFileURL, SystemSoundID *outSystemSoundID) {
    ATAdditionsLogCall("AudioServicesCreateSystemSoundID", "url=%s", inFileURL ? inFileURL : "NULL");
    if (!inFileURL || !outSystemSoundID) return kAudio_ParamError;
    *outSystemSoundID = 0;

    pthread_mutex_lock(&g_sound_mutex);
    for (size_t i = 0; i < AT_MAX_SOUNDS; ++i) {
        if (!g_sounds[i].active) {
            SystemSoundID sid = ++g_next_sound_id;
            g_sounds[i].active = true;
            g_sounds[i].playing = false;
            g_sounds[i].id = sid;
            snprintf(g_sounds[i].path, sizeof(g_sounds[i].path), "%s", inFileURL);
            g_sounds[i].is_ui_sound = 1U;
            g_sounds[i].complete_if_dies = 0U;
            g_sounds[i].play_count = 0U;
            *outSystemSoundID = sid;
            pthread_mutex_unlock(&g_sound_mutex);
            return kAudioServicesNoError;
        }
    }
    pthread_mutex_unlock(&g_sound_mutex);
    return kAudio_MemFullError;
}

OSStatus AudioServicesDisposeSystemSoundID(SystemSoundID inSystemSoundID) {
    ATAdditionsLogCall("AudioServicesDisposeSystemSoundID", "id=%u", inSystemSoundID);
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(inSystemSoundID);
    if (!slot) {
        pthread_mutex_unlock(&g_sound_mutex);
        return kAudio_ParamError;
    }
    memset(slot, 0, sizeof(*slot));
    pthread_mutex_unlock(&g_sound_mutex);
    return kAudioServicesNoError;
}

void AudioServicesPlaySystemSound(SystemSoundID inSystemSoundID) {
    ATAdditionsLogCall("AudioServicesPlaySystemSound", "id=%u", inSystemSoundID);
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(inSystemSoundID);
    if (slot) {
        slot->playing = true;
        slot->play_count++;
    }
    pthread_mutex_unlock(&g_sound_mutex);
}

void AudioServicesPlayAlertSound(SystemSoundID inSystemSoundID) {
    ATAdditionsLogCall("AudioServicesPlayAlertSound", "id=%u", inSystemSoundID);
    AudioServicesPlaySystemSound(inSystemSoundID);
}

void AudioServicesPlaySystemSoundWithCompletion(SystemSoundID inSystemSoundID, void *inCompletionBlock) {
    ATAdditionsLogCall("AudioServicesPlaySystemSoundWithCompletion", "id=%u, block=%p", inSystemSoundID, inCompletionBlock);
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(inSystemSoundID);
    if (slot) {
        slot->playing = false;
        slot->play_count++;
    }
    pthread_mutex_unlock(&g_sound_mutex);

    if (inCompletionBlock) {
        ATVoidBlockLiteral *blk = (ATVoidBlockLiteral *)inCompletionBlock;
        if (blk->invoke) {
            blk->invoke(blk);
        }
    }
}

OSStatus AudioServicesStopSystemSound(SystemSoundID inSystemSoundID, Boolean inStopNow) {
    ATAdditionsLogCall("AudioServicesStopSystemSound", "id=%u, now=%u", inSystemSoundID, (unsigned)inStopNow);
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(inSystemSoundID);
    if (!slot && inSystemSoundID != kSystemSoundID_UserPreferredAlert && inSystemSoundID != kSystemSoundID_FlashScreen) {
        pthread_mutex_unlock(&g_sound_mutex);
        return kAudio_ParamError;
    }
    if (slot) slot->playing = false;
    pthread_mutex_unlock(&g_sound_mutex);
    return kAudioServicesNoError;
}

OSStatus AudioServicesGetPropertyInfo(AudioServicesPropertyID inPropertyID,
                                      UInt32 inSpecifierSize,
                                      const void *inSpecifier,
                                      UInt32 *outPropertyDataSize,
                                      Boolean *outWritable) {
    (void)inSpecifierSize;
    (void)inSpecifier;
    ATAdditionsLogCall("AudioServicesGetPropertyInfo", "prop=0x%08x", inPropertyID);
    if (inPropertyID != kAudioServicesPropertyIsUISound &&
        inPropertyID != kAudioServicesPropertyCompletePlaybackIfAppDies) {
        return kAudioServicesUnsupportedPropertyError;
    }
    if (outPropertyDataSize) *outPropertyDataSize = sizeof(UInt32);
    if (outWritable) *outWritable = 1;
    return kAudioServicesNoError;
}

OSStatus AudioServicesGetProperty(AudioServicesPropertyID inPropertyID,
                                  UInt32 inSpecifierSize,
                                  const void *inSpecifier,
                                  UInt32 *ioPropertyDataSize,
                                  void *outPropertyData) {
    ATAdditionsLogCall("AudioServicesGetProperty", "prop=0x%08x", inPropertyID);
    if (!ioPropertyDataSize || !outPropertyData || *ioPropertyDataSize < sizeof(UInt32)) {
        return kAudioServicesBadPropertySizeError;
    }
    SystemSoundID sid = (inSpecifier && inSpecifierSize >= sizeof(SystemSoundID)) ? *(const SystemSoundID *)inSpecifier : 0U;
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(sid);
    UInt32 val = 0U;
    if (inPropertyID == kAudioServicesPropertyIsUISound) {
        val = slot ? slot->is_ui_sound : 1U;
    } else if (inPropertyID == kAudioServicesPropertyCompletePlaybackIfAppDies) {
        val = slot ? slot->complete_if_dies : 0U;
    } else {
        pthread_mutex_unlock(&g_sound_mutex);
        return kAudioServicesUnsupportedPropertyError;
    }
    pthread_mutex_unlock(&g_sound_mutex);
    *(UInt32 *)outPropertyData = val;
    *ioPropertyDataSize = sizeof(UInt32);
    return kAudioServicesNoError;
}

OSStatus AudioServicesSetProperty(AudioServicesPropertyID inPropertyID,
                                  UInt32 inSpecifierSize,
                                  const void *inSpecifier,
                                  UInt32 inPropertyDataSize,
                                  const void *inPropertyData) {
    ATAdditionsLogCall("AudioServicesSetProperty", "prop=0x%08x", inPropertyID);
    if (!inPropertyData || inPropertyDataSize < sizeof(UInt32)) {
        return kAudioServicesBadPropertySizeError;
    }
    if (inPropertyID != kAudioServicesPropertyIsUISound &&
        inPropertyID != kAudioServicesPropertyCompletePlaybackIfAppDies) {
        return kAudioServicesUnsupportedPropertyError;
    }
    SystemSoundID sid = (inSpecifier && inSpecifierSize >= sizeof(SystemSoundID)) ? *(const SystemSoundID *)inSpecifier : 0U;
    UInt32 val = *(const UInt32 *)inPropertyData;
    pthread_mutex_lock(&g_sound_mutex);
    ATSystemSoundSlot *slot = at_find_sound_locked(sid);
    if (slot) {
        if (inPropertyID == kAudioServicesPropertyIsUISound) slot->is_ui_sound = val;
        else slot->complete_if_dies = val;
    }
    pthread_mutex_unlock(&g_sound_mutex);
    return kAudioServicesNoError;
}

/* ============================================================================
 * 2. AudioComponent Registry & AudioUnit DSP / Property Listener Engine
 * ============================================================================ */

struct OpaqueAudioComponent {
    AudioComponentDescription desc;
    const char *name;
    UInt32 version;
};

static const struct OpaqueAudioComponent g_builtin_components[] = {
    { { kAudioUnitType_Output, kAudioUnitSubType_DefaultOutput, kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: DefaultOutputUnit", 0x00010700U },
    { { kAudioUnitType_Output, kAudioUnitSubType_SystemOutput,  kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: SystemOutputUnit",  0x00010700U },
    { { kAudioUnitType_Output, kAudioUnitSubType_HALOutput,     kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: AUHAL",             0x00010700U },
    { { kAudioUnitType_FormatConverter, kAudioUnitSubType_NewTimePitch, kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: AUNewTimePitch", 0x00010500U },
    { { kAudioUnitType_Effect, kAudioUnitSubType_DynamicsProcessor, kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: AUDynamicsProcessor", 0x00010600U },
    { { kAudioUnitType_Mixer,  kAudioUnitSubType_MultiChannelMixer, kAudioUnitManufacturer_Apple, 0, 0 }, "Apple: AUMultiChannelMixer", 0x00010800U }
};

#define AT_COMPONENT_COUNT (sizeof(g_builtin_components) / sizeof(g_builtin_components[0]))

static bool at_component_matches(const AudioComponentDescription *cand, const AudioComponentDescription *pat) {
    if (!pat) return true;
    if (pat->componentType != 0 && pat->componentType != cand->componentType) return false;
    if (pat->componentSubType != 0 && pat->componentSubType != cand->componentSubType) return false;
    if (pat->componentManufacturer != 0 && pat->componentManufacturer != cand->componentManufacturer) return false;
    return true;
}

AudioComponent AudioComponentFindNext(AudioComponent inComponent, const AudioComponentDescription *inDesc) {
    ATAdditionsLogCall("AudioComponentFindNext", "prev=%p type=0x%08x sub=0x%08x",
                       (void *)inComponent,
                       inDesc ? inDesc->componentType : 0U,
                       inDesc ? inDesc->componentSubType : 0U);
    size_t start = 0;
    if (inComponent) {
        for (size_t i = 0; i < AT_COMPONENT_COUNT; ++i) {
            if (inComponent == &g_builtin_components[i]) {
                start = i + 1U;
                break;
            }
        }
    }
    for (size_t i = start; i < AT_COMPONENT_COUNT; ++i) {
        if (at_component_matches(&g_builtin_components[i].desc, inDesc)) {
            return (AudioComponent)&g_builtin_components[i];
        }
    }
    return NULL;
}

UInt32 AudioComponentCount(const AudioComponentDescription *inDesc) {
    ATAdditionsLogCall("AudioComponentCount", "");
    UInt32 n = 0;
    for (size_t i = 0; i < AT_COMPONENT_COUNT; ++i) {
        if (at_component_matches(&g_builtin_components[i].desc, inDesc)) n++;
    }
    return n;
}

OSStatus AudioComponentGetDescription(AudioComponent inComponent, AudioComponentDescription *outDesc) {
    ATAdditionsLogCall("AudioComponentGetDescription", "%p", (void *)inComponent);
    if (!inComponent || !outDesc) return kAudio_ParamError;
    *outDesc = inComponent->desc;
    return noErr;
}

OSStatus AudioComponentGetVersion(AudioComponent inComponent, UInt32 *outVersion) {
    ATAdditionsLogCall("AudioComponentGetVersion", "%p", (void *)inComponent);
    if (!inComponent || !outVersion) return kAudio_ParamError;
    *outVersion = inComponent->version;
    return noErr;
}

#define AT_AU_MAX_LISTENERS 16
#define AT_AU_MAX_PARAMS    32

typedef struct ATPropertyListener {
    bool active;
    AudioUnitPropertyID prop_id;
    AudioUnitPropertyListenerProc proc;
    void *user_data;
} ATPropertyListener;

typedef struct ATParamEntry {
    bool used;
    AudioUnitParameterID id;
    AudioUnitScope scope;
    AudioUnitElement elem;
    AudioUnitParameterValue val;
} ATParamEntry;

struct OpaqueAudioComponentInstance {
    uint32_t magic;
    AudioComponent component;
    bool initialized;
    AudioStreamBasicDescription input_format;
    AudioStreamBasicDescription output_format;
    UInt32 max_frames_per_slice;
    UInt32 bypass_effect;
    Float64 latency;
    AURenderCallbackStruct render_cb;
    ATPropertyListener listeners[AT_AU_MAX_LISTENERS];
    ATParamEntry params[AT_AU_MAX_PARAMS];
    pthread_mutex_t lock;
};

#define AT_AU_MAGIC 0x4155494EU /* 'AUIN' */

static AudioStreamBasicDescription at_default_stereo_float_asbd(Float64 sr) {
    AudioStreamBasicDescription asbd;
    memset(&asbd, 0, sizeof(asbd));
    asbd.mSampleRate = sr > 0.0 ? sr : 48000.0;
    asbd.mFormatID = kAudioFormatLinearPCM;
    asbd.mFormatFlags = kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked;
    asbd.mBytesPerPacket = 8U;
    asbd.mFramesPerPacket = 1U;
    asbd.mBytesPerFrame = 8U;
    asbd.mChannelsPerFrame = 2U;
    asbd.mBitsPerChannel = 32U;
    return asbd;
}

OSStatus AudioComponentInstanceNew(AudioComponent inComponent, AudioComponentInstance *outInstance) {
    ATAdditionsLogCall("AudioComponentInstanceNew", "comp=%p", (void *)inComponent);
    if (!inComponent || !outInstance) return kAudio_ParamError;
    *outInstance = NULL;

    struct OpaqueAudioComponentInstance *inst =
        (struct OpaqueAudioComponentInstance *)calloc(1, sizeof(struct OpaqueAudioComponentInstance));
    if (!inst) return kAudio_MemFullError;
    inst->magic = AT_AU_MAGIC;
    inst->component = inComponent;
    inst->initialized = false;
    inst->input_format = at_default_stereo_float_asbd(48000.0);
    inst->output_format = at_default_stereo_float_asbd(48000.0);
    inst->max_frames_per_slice = 1156U;
    inst->bypass_effect = 0U;
    inst->latency = 0.002;
    pthread_mutex_init(&inst->lock, NULL);
    *outInstance = inst;
    return noErr;
}

OSStatus AudioComponentInstanceDispose(AudioComponentInstance inInstance) {
    ATAdditionsLogCall("AudioComponentInstanceDispose", "inst=%p", (void *)inInstance);
    if (!inInstance || inInstance->magic != AT_AU_MAGIC) return kAudio_ParamError;
    inInstance->magic = 0;
    pthread_mutex_destroy(&inInstance->lock);
    free(inInstance);
    return noErr;
}

OSStatus AudioUnitInitialize(AudioUnit inUnit) {
    ATAdditionsLogCall("AudioUnitInitialize", "unit=%p", (void *)inUnit);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    inUnit->initialized = true;
    pthread_mutex_unlock(&inUnit->lock);
    return noErr;
}

OSStatus AudioUnitUninitialize(AudioUnit inUnit) {
    ATAdditionsLogCall("AudioUnitUninitialize", "unit=%p", (void *)inUnit);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    inUnit->initialized = false;
    pthread_mutex_unlock(&inUnit->lock);
    return noErr;
}

OSStatus AudioUnitReset(AudioUnit inUnit, AudioUnitScope inScope, AudioUnitElement inElement) {
    (void)inScope;
    (void)inElement;
    ATAdditionsLogCall("AudioUnitReset", "unit=%p", (void *)inUnit);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC) return kAudio_ParamError;
    return noErr;
}

OSStatus AudioUnitGetPropertyInfo(AudioUnit inUnit,
                                  AudioUnitPropertyID inID,
                                  AudioUnitScope inScope,
                                  AudioUnitElement inElement,
                                  UInt32 *outDataSize,
                                  Boolean *outWritable) {
    (void)inScope;
    (void)inElement;
    ATAdditionsLogCall("AudioUnitGetPropertyInfo", "unit=%p id=%u", (void *)inUnit, inID);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC) return kAudio_ParamError;
    UInt32 sz = 0;
    Boolean wr = 1;
    switch (inID) {
    case kAudioUnitProperty_StreamFormat: sz = sizeof(AudioStreamBasicDescription); break;
    case kAudioUnitProperty_SampleRate:   sz = sizeof(Float64); break;
    case kAudioUnitProperty_MaximumFramesPerSlice: sz = sizeof(UInt32); break;
    case kAudioUnitProperty_BypassEffect: sz = sizeof(UInt32); break;
    case kAudioUnitProperty_SetRenderCallback: sz = sizeof(AURenderCallbackStruct); break;
    case kAudioUnitProperty_Latency:      sz = sizeof(Float64); wr = 0; break;
    default: return kAudioUnitErr_InvalidProperty;
    }
    if (outDataSize) *outDataSize = sz;
    if (outWritable) *outWritable = wr;
    return noErr;
}

OSStatus AudioUnitGetProperty(AudioUnit inUnit,
                              AudioUnitPropertyID inID,
                              AudioUnitScope inScope,
                              AudioUnitElement inElement,
                              void *outData,
                              UInt32 *ioDataSize) {
    (void)inElement;
    ATAdditionsLogCall("AudioUnitGetProperty", "unit=%p id=%u scope=%u", (void *)inUnit, inID, inScope);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !outData || !ioDataSize) return kAudio_ParamError;

    pthread_mutex_lock(&inUnit->lock);
    OSStatus err = noErr;
    switch (inID) {
    case kAudioUnitProperty_StreamFormat:
        if (*ioDataSize < sizeof(AudioStreamBasicDescription)) err = kAudio_ParamError;
        else {
            *(AudioStreamBasicDescription *)outData = (inScope == kAudioUnitScope_Input) ? inUnit->input_format : inUnit->output_format;
            *ioDataSize = sizeof(AudioStreamBasicDescription);
        }
        break;
    case kAudioUnitProperty_SampleRate:
        if (*ioDataSize < sizeof(Float64)) err = kAudio_ParamError;
        else {
            *(Float64 *)outData = (inScope == kAudioUnitScope_Input) ? inUnit->input_format.mSampleRate : inUnit->output_format.mSampleRate;
            *ioDataSize = sizeof(Float64);
        }
        break;
    case kAudioUnitProperty_MaximumFramesPerSlice:
        if (*ioDataSize < sizeof(UInt32)) err = kAudio_ParamError;
        else { *(UInt32 *)outData = inUnit->max_frames_per_slice; *ioDataSize = sizeof(UInt32); }
        break;
    case kAudioUnitProperty_BypassEffect:
        if (*ioDataSize < sizeof(UInt32)) err = kAudio_ParamError;
        else { *(UInt32 *)outData = inUnit->bypass_effect; *ioDataSize = sizeof(UInt32); }
        break;
    case kAudioUnitProperty_Latency:
        if (*ioDataSize < sizeof(Float64)) err = kAudio_ParamError;
        else { *(Float64 *)outData = inUnit->latency; *ioDataSize = sizeof(Float64); }
        break;
    default:
        err = kAudioUnitErr_InvalidProperty;
        break;
    }
    pthread_mutex_unlock(&inUnit->lock);
    return err;
}

OSStatus AudioUnitSetProperty(AudioUnit inUnit,
                              AudioUnitPropertyID inID,
                              AudioUnitScope inScope,
                              AudioUnitElement inElement,
                              const void *inData,
                              UInt32 inDataSize) {
    ATAdditionsLogCall("AudioUnitSetProperty", "unit=%p id=%u scope=%u", (void *)inUnit, inID, inScope);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !inData) return kAudio_ParamError;

    ATPropertyListener snap[AT_AU_MAX_LISTENERS];
    size_t notify_count = 0;

    pthread_mutex_lock(&inUnit->lock);
    OSStatus err = noErr;
    switch (inID) {
    case kAudioUnitProperty_StreamFormat:
        if (inDataSize < sizeof(AudioStreamBasicDescription)) err = kAudio_ParamError;
        else {
            if (inScope == kAudioUnitScope_Input) inUnit->input_format = *(const AudioStreamBasicDescription *)inData;
            else inUnit->output_format = *(const AudioStreamBasicDescription *)inData;
        }
        break;
    case kAudioUnitProperty_SampleRate:
        if (inDataSize < sizeof(Float64)) err = kAudio_ParamError;
        else {
            Float64 sr = *(const Float64 *)inData;
            if (sr <= 0.0) err = kAudioUnitErr_FormatNotSupported;
            else if (inScope == kAudioUnitScope_Input) inUnit->input_format.mSampleRate = sr;
            else inUnit->output_format.mSampleRate = sr;
        }
        break;
    case kAudioUnitProperty_MaximumFramesPerSlice:
        if (inDataSize < sizeof(UInt32)) err = kAudio_ParamError;
        else inUnit->max_frames_per_slice = *(const UInt32 *)inData;
        break;
    case kAudioUnitProperty_BypassEffect:
        if (inDataSize < sizeof(UInt32)) err = kAudio_ParamError;
        else inUnit->bypass_effect = *(const UInt32 *)inData;
        break;
    case kAudioUnitProperty_SetRenderCallback:
        if (inDataSize < sizeof(AURenderCallbackStruct)) err = kAudio_ParamError;
        else inUnit->render_cb = *(const AURenderCallbackStruct *)inData;
        break;
    case kAudioUnitProperty_Latency:
        err = kAudioUnitErr_PropertyNotWritable;
        break;
    default:
        err = kAudioUnitErr_InvalidProperty;
        break;
    }

    if (err == noErr) {
        for (size_t i = 0; i < AT_AU_MAX_LISTENERS; ++i) {
            if (inUnit->listeners[i].active && inUnit->listeners[i].prop_id == inID) {
                snap[notify_count++] = inUnit->listeners[i];
            }
        }
    }
    pthread_mutex_unlock(&inUnit->lock);

    for (size_t i = 0; i < notify_count; ++i) {
        snap[i].proc(snap[i].user_data, inUnit, inID, inScope, inElement);
    }
    return err;
}

OSStatus AudioUnitSetParameter(AudioUnit inUnit,
                               AudioUnitParameterID inID,
                               AudioUnitScope inScope,
                               AudioUnitElement inElement,
                               AudioUnitParameterValue inValue,
                               UInt32 inBufferOffsetInFrames) {
    (void)inBufferOffsetInFrames;
    ATAdditionsLogCall("AudioUnitSetParameter", "unit=%p param=%u val=%.3f", (void *)inUnit, inID, inValue);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    int free_idx = -1;
    for (int i = 0; i < AT_AU_MAX_PARAMS; ++i) {
        if (inUnit->params[i].used &&
            inUnit->params[i].id == inID &&
            inUnit->params[i].scope == inScope &&
            inUnit->params[i].elem == inElement) {
            inUnit->params[i].val = inValue;
            pthread_mutex_unlock(&inUnit->lock);
            return noErr;
        }
        if (!inUnit->params[i].used && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        inUnit->params[free_idx] = (ATParamEntry){ true, inID, inScope, inElement, inValue };
    }
    pthread_mutex_unlock(&inUnit->lock);
    return noErr;
}

OSStatus AudioUnitGetParameter(AudioUnit inUnit,
                               AudioUnitParameterID inID,
                               AudioUnitScope inScope,
                               AudioUnitElement inElement,
                               AudioUnitParameterValue *outValue) {
    ATAdditionsLogCall("AudioUnitGetParameter", "unit=%p param=%u", (void *)inUnit, inID);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !outValue) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    for (int i = 0; i < AT_AU_MAX_PARAMS; ++i) {
        if (inUnit->params[i].used &&
            inUnit->params[i].id == inID &&
            inUnit->params[i].scope == inScope &&
            inUnit->params[i].elem == inElement) {
            *outValue = inUnit->params[i].val;
            pthread_mutex_unlock(&inUnit->lock);
            return noErr;
        }
    }
    pthread_mutex_unlock(&inUnit->lock);
    *outValue = 0.0f;
    return noErr;
}

OSStatus AudioUnitAddPropertyListener(AudioUnit inUnit,
                                      AudioUnitPropertyID inID,
                                      AudioUnitPropertyListenerProc inProc,
                                      void *inProcUserData) {
    ATAdditionsLogCall("AudioUnitAddPropertyListener", "unit=%p id=%u", (void *)inUnit, inID);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !inProc) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    for (size_t i = 0; i < AT_AU_MAX_LISTENERS; ++i) {
        if (!inUnit->listeners[i].active) {
            inUnit->listeners[i] = (ATPropertyListener){ true, inID, inProc, inProcUserData };
            pthread_mutex_unlock(&inUnit->lock);
            return noErr;
        }
    }
    pthread_mutex_unlock(&inUnit->lock);
    return kAudio_MemFullError;
}

OSStatus AudioUnitRemovePropertyListenerWithUserData(AudioUnit inUnit,
                                                     AudioUnitPropertyID inID,
                                                     AudioUnitPropertyListenerProc inProc,
                                                     void *inProcUserData) {
    ATAdditionsLogCall("AudioUnitRemovePropertyListenerWithUserData", "unit=%p id=%u", (void *)inUnit, inID);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !inProc) return kAudio_ParamError;
    pthread_mutex_lock(&inUnit->lock);
    for (size_t i = 0; i < AT_AU_MAX_LISTENERS; ++i) {
        if (inUnit->listeners[i].active &&
            inUnit->listeners[i].prop_id == inID &&
            inUnit->listeners[i].proc == inProc &&
            inUnit->listeners[i].user_data == inProcUserData) {
            memset(&inUnit->listeners[i], 0, sizeof(inUnit->listeners[i]));
        }
    }
    pthread_mutex_unlock(&inUnit->lock);
    return noErr;
}

OSStatus AudioUnitRender(AudioUnit inUnit,
                         AudioUnitRenderActionFlags *ioActionFlags,
                         const AudioTimeStamp *inTimeStamp,
                         UInt32 inOutputBusNumber,
                         UInt32 inNumberFrames,
                         AudioBufferList *ioData) {
    ATAdditionsLogCall("AudioUnitRender", "unit=%p frames=%u", (void *)inUnit, inNumberFrames);
    if (!inUnit || inUnit->magic != AT_AU_MAGIC || !ioData) return kAudio_ParamError;

    pthread_mutex_lock(&inUnit->lock);
    bool init = inUnit->initialized;
    UInt32 max_frames = inUnit->max_frames_per_slice;
    AURenderCallbackStruct cb = inUnit->render_cb;
    pthread_mutex_unlock(&inUnit->lock);

    if (!init) return kAudioUnitErr_Uninitialized;
    if (inNumberFrames > max_frames) return kAudioUnitErr_TooManyFramesToProcess;

    AudioUnitRenderActionFlags localFlags = 0U;
    AudioUnitRenderActionFlags *flagsPtr = ioActionFlags ? ioActionFlags : &localFlags;

    if (cb.inputProc) {
        return cb.inputProc(cb.inputProcRefCon, flagsPtr, inTimeStamp, inOutputBusNumber, inNumberFrames, ioData);
    }

    for (UInt32 i = 0; i < ioData->mNumberBuffers; ++i) {
        if (ioData->mBuffers[i].mData && ioData->mBuffers[i].mDataByteSize > 0) {
            memset(ioData->mBuffers[i].mData, 0, ioData->mBuffers[i].mDataByteSize);
        }
    }
    return noErr;
}

/* ============================================================================
 * 3. AudioFormat, RIFF/WAVE AudioFile, ExtAudioFile & ExtendedAudioBufferList
 * ============================================================================ */

OSStatus AudioFormatGetPropertyInfo(AudioFormatPropertyID inPropertyID,
                                    UInt32 inSpecifierSize,
                                    const void *inSpecifier,
                                    UInt32 *outPropertyDataSize) {
    (void)inSpecifierSize;
    (void)inSpecifier;
    ATAdditionsLogCall("AudioFormatGetPropertyInfo", "prop=0x%08x", inPropertyID);
    if (!outPropertyDataSize) return kAudio_ParamError;
    switch (inPropertyID) {
    case kAudioFormatProperty_FormatInfo:
    case kAudioFormatProperty_ASBDFromESDS:
        *outPropertyDataSize = sizeof(AudioStreamBasicDescription);
        return noErr;
    case kAudioFormatProperty_FormatName:
        *outPropertyDataSize = 64U;
        return noErr;
    case kAudioFormatProperty_AreChannelLayoutsEquivalent:
        *outPropertyDataSize = sizeof(UInt32);
        return noErr;
    default:
        return kAudio_ParamError;
    }
}

OSStatus AudioFormatGetProperty(AudioFormatPropertyID inPropertyID,
                                UInt32 inSpecifierSize,
                                const void *inSpecifier,
                                UInt32 *ioPropertyDataSize,
                                void *outPropertyData) {
    ATAdditionsLogCall("AudioFormatGetProperty", "prop=0x%08x", inPropertyID);
    if (!ioPropertyDataSize || !outPropertyData) return kAudio_ParamError;

    if (inPropertyID == kAudioFormatProperty_FormatInfo) {
        if (*ioPropertyDataSize < sizeof(AudioStreamBasicDescription)) return kAudio_ParamError;
        AudioStreamBasicDescription *asbd = (AudioStreamBasicDescription *)outPropertyData;
        if (inSpecifier && inSpecifierSize >= sizeof(AudioStreamBasicDescription)) {
            *asbd = *(const AudioStreamBasicDescription *)inSpecifier;
        }
        if (asbd->mSampleRate <= 0.0) asbd->mSampleRate = 48000.0;
        if (asbd->mChannelsPerFrame == 0) asbd->mChannelsPerFrame = 2U;
        if (asbd->mFormatID == kAudioFormatLinearPCM) {
            if (asbd->mBitsPerChannel == 0) {
                asbd->mBitsPerChannel = (asbd->mFormatFlags & kAudioFormatFlagIsFloat) ? 32U : 16U;
            }
            UInt32 bps = (asbd->mBitsPerChannel + 7U) / 8U;
            bool nonInterleaved = (asbd->mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0;
            asbd->mFramesPerPacket = 1U;
            asbd->mBytesPerFrame = nonInterleaved ? bps : (bps * asbd->mChannelsPerFrame);
            asbd->mBytesPerPacket = asbd->mBytesPerFrame;
        } else if (asbd->mFormatID == kAudioFormatMPEG4AAC) {
            asbd->mFramesPerPacket = 1024U;
        } else if (asbd->mFormatID == kAudioFormatMPEGLayer3) {
            asbd->mFramesPerPacket = 1152U;
        }
        *ioPropertyDataSize = sizeof(AudioStreamBasicDescription);
        return noErr;
    }
    if (inPropertyID == kAudioFormatProperty_FormatName) {
        const char *label = "Linear PCM";
        if (inSpecifier && inSpecifierSize >= sizeof(AudioStreamBasicDescription)) {
            const AudioStreamBasicDescription *asbd = (const AudioStreamBasicDescription *)inSpecifier;
            if (asbd->mFormatID == kAudioFormatMPEG4AAC) label = "MPEG-4 AAC";
            else if (asbd->mFormatID == kAudioFormatMPEGLayer3) label = "MPEG Layer 3";
            else if (asbd->mFormatID == kAudioFormatAppleLossless) label = "Apple Lossless";
            else if (asbd->mFormatID == kAudioFormatFLAC) label = "FLAC";
        }
        snprintf((char *)outPropertyData, *ioPropertyDataSize, "%s", label);
        return noErr;
    }
    if (inPropertyID == kAudioFormatProperty_AreChannelLayoutsEquivalent) {
        if (*ioPropertyDataSize < sizeof(UInt32)) return kAudio_ParamError;
        *(UInt32 *)outPropertyData = 1U;
        *ioPropertyDataSize = sizeof(UInt32);
        return noErr;
    }
    return kAudio_ParamError;
}

struct OpaqueAudioFileID {
    uint32_t magic;
    FILE *fp;
    void *client_data;
    AudioFile_ReadProc read_proc;
    AudioFile_GetSizeProc size_proc;
    AudioStreamBasicDescription data_format;
    SInt64 data_offset;
    uint64_t data_byte_count;
    UInt32 file_format;
};

#define AT_AF_MAGIC 0x4155464CU /* 'AUFL' */

static uint16_t at_le16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static uint32_t at_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static OSStatus at_af_raw_read(struct OpaqueAudioFileID *af, SInt64 pos, UInt32 req, void *buf, UInt32 *actual) {
    if (af->read_proc) {
        return af->read_proc(af->client_data, pos, req, buf, actual);
    }
    if (af->fp) {
        if (fseek(af->fp, (long)pos, SEEK_SET) != 0) return kAudioFilePositionError;
        size_t n = fread(buf, 1, req, af->fp);
        if (actual) *actual = (UInt32)n;
        return (n == 0 && req > 0) ? kAudioFileEndOfFileError : noErr;
    }
    return kAudioFileNotOpenError;
}

static SInt64 at_af_total_size(struct OpaqueAudioFileID *af) {
    if (af->size_proc) return af->size_proc(af->client_data);
    if (af->fp) {
        long cur = ftell(af->fp);
        fseek(af->fp, 0, SEEK_END);
        long end = ftell(af->fp);
        if (cur >= 0) fseek(af->fp, cur, SEEK_SET);
        return (SInt64)end;
    }
    return 0;
}

static OSStatus at_af_parse_header(struct OpaqueAudioFileID *af) {
    uint8_t hdr[12];
    UInt32 got = 0;
    if (at_af_raw_read(af, 0, 12, hdr, &got) != noErr || got < 12) {
        return kAudioFileInvalidFileError;
    }
    if (memcmp(hdr, "RIFF", 4) != 0 || memcmp(hdr + 8, "WAVE", 4) != 0) {
        return kAudioFileUnsupportedFileTypeError;
    }
    af->file_format = 0x57415645U; /* 'WAVE' */

    SInt64 total = at_af_total_size(af);
    SInt64 pos = 12;
    bool saw_fmt = false, saw_data = false;

    while (pos + 8 <= total) {
        uint8_t chdr[8];
        if (at_af_raw_read(af, pos, 8, chdr, &got) != noErr || got < 8) break;
        uint32_t csize = at_le32(chdr + 4);
        if (memcmp(chdr, "fmt ", 4) == 0 && csize >= 16) {
            uint8_t fmt[16];
            if (at_af_raw_read(af, pos + 8, 16, fmt, &got) == noErr && got == 16) {
                uint16_t audioFmt = at_le16(fmt + 0); /* 1 = PCM, 3 = IEEE float */
                uint16_t chans = at_le16(fmt + 2);
                uint32_t sr = at_le32(fmt + 4);
                uint16_t blockAlign = at_le16(fmt + 12);
                uint16_t bits = at_le16(fmt + 14);
                memset(&af->data_format, 0, sizeof(af->data_format));
                af->data_format.mSampleRate = (Float64)sr;
                af->data_format.mFormatID = kAudioFormatLinearPCM;
                af->data_format.mFormatFlags = (audioFmt == 3 ? kAudioFormatFlagIsFloat : kAudioFormatFlagIsSignedInteger) | kAudioFormatFlagIsPacked;
                af->data_format.mFramesPerPacket = 1U;
                af->data_format.mChannelsPerFrame = chans;
                af->data_format.mBitsPerChannel = bits;
                af->data_format.mBytesPerFrame = blockAlign ? blockAlign : (chans * ((bits + 7U) / 8U));
                af->data_format.mBytesPerPacket = af->data_format.mBytesPerFrame;
                saw_fmt = true;
            }
        } else if (memcmp(chdr, "data", 4) == 0) {
            af->data_offset = pos + 8;
            af->data_byte_count = csize;
            saw_data = true;
            break;
        }
        pos += 8 + (SInt64)csize + (csize & 1U);
    }

    return (saw_fmt && saw_data) ? noErr : kAudioFileInvalidFileError;
}

OSStatus AudioFileOpenURL(const char *inFileRef,
                          int8_t inPermissions,
                          UInt32 inFileTypeHint,
                          AudioFileID *outAudioFile) {
    (void)inPermissions;
    (void)inFileTypeHint;
    ATAdditionsLogCall("AudioFileOpenURL", "path=%s", inFileRef ? inFileRef : "NULL");
    if (!inFileRef || !outAudioFile) return kAudio_ParamError;
    *outAudioFile = NULL;
    const char *path = (strncmp(inFileRef, "file://", 7) == 0) ? (inFileRef + 7) : inFileRef;
    FILE *fp = fopen(path, "rb");
    if (!fp) return kAudio_FileNotFoundError;

    struct OpaqueAudioFileID *af = (struct OpaqueAudioFileID *)calloc(1, sizeof(struct OpaqueAudioFileID));
    if (!af) { fclose(fp); return kAudio_MemFullError; }
    af->magic = AT_AF_MAGIC;
    af->fp = fp;
    OSStatus err = at_af_parse_header(af);
    if (err != noErr) {
        fclose(fp);
        free(af);
        return err;
    }
    *outAudioFile = af;
    return noErr;
}

OSStatus AudioFileOpenWithCallbacks(void *inClientData,
                                    AudioFile_ReadProc inReadFunc,
                                    void *inWriteFunc,
                                    AudioFile_GetSizeProc inGetSizeFunc,
                                    void *inSetSizeFunc,
                                    UInt32 inFileTypeHint,
                                    AudioFileID *outAudioFile) {
    (void)inWriteFunc;
    (void)inSetSizeFunc;
    (void)inFileTypeHint;
    ATAdditionsLogCall("AudioFileOpenWithCallbacks", "client=%p", inClientData);
    if (!inReadFunc || !inGetSizeFunc || !outAudioFile) return kAudio_ParamError;
    *outAudioFile = NULL;

    struct OpaqueAudioFileID *af = (struct OpaqueAudioFileID *)calloc(1, sizeof(struct OpaqueAudioFileID));
    if (!af) return kAudio_MemFullError;
    af->magic = AT_AF_MAGIC;
    af->client_data = inClientData;
    af->read_proc = inReadFunc;
    af->size_proc = inGetSizeFunc;
    OSStatus err = at_af_parse_header(af);
    if (err != noErr) {
        free(af);
        return err;
    }
    *outAudioFile = af;
    return noErr;
}

OSStatus AudioFileGetPropertyInfo(AudioFileID inAudioFile,
                                  AudioFilePropertyID inPropertyID,
                                  UInt32 *outDataSize,
                                  UInt32 *isWritable) {
    ATAdditionsLogCall("AudioFileGetPropertyInfo", "af=%p prop=0x%08x", (void *)inAudioFile, inPropertyID);
    if (!inAudioFile || inAudioFile->magic != AT_AF_MAGIC) return kAudio_ParamError;
    UInt32 sz = 0;
    switch (inPropertyID) {
    case kAudioFilePropertyDataFormat:         sz = sizeof(AudioStreamBasicDescription); break;
    case kAudioFilePropertyFileFormat:         sz = sizeof(UInt32); break;
    case kAudioFilePropertyAudioDataByteCount: sz = sizeof(uint64_t); break;
    case kAudioFilePropertyAudioDataPacketCount: sz = sizeof(uint64_t); break;
    case kAudioFilePropertyMaximumPacketSize:  sz = sizeof(UInt32); break;
    case kAudioFilePropertyDataOffset:         sz = sizeof(SInt64); break;
    case kAudioFilePropertyEstimatedDuration:  sz = sizeof(Float64); break;
    default: return kAudioFileUnsupportedFileTypeError;
    }
    if (outDataSize) *outDataSize = sz;
    if (isWritable) *isWritable = 0U;
    return noErr;
}

OSStatus AudioFileGetProperty(AudioFileID inAudioFile,
                              AudioFilePropertyID inPropertyID,
                              UInt32 *ioDataSize,
                              void *outPropertyData) {
    ATAdditionsLogCall("AudioFileGetProperty", "af=%p prop=0x%08x", (void *)inAudioFile, inPropertyID);
    if (!inAudioFile || inAudioFile->magic != AT_AF_MAGIC || !ioDataSize || !outPropertyData) return kAudio_ParamError;

    switch (inPropertyID) {
    case kAudioFilePropertyDataFormat:
        if (*ioDataSize < sizeof(AudioStreamBasicDescription)) return kAudio_ParamError;
        *(AudioStreamBasicDescription *)outPropertyData = inAudioFile->data_format;
        *ioDataSize = sizeof(AudioStreamBasicDescription);
        return noErr;
    case kAudioFilePropertyFileFormat:
        if (*ioDataSize < sizeof(UInt32)) return kAudio_ParamError;
        *(UInt32 *)outPropertyData = inAudioFile->file_format;
        *ioDataSize = sizeof(UInt32);
        return noErr;
    case kAudioFilePropertyAudioDataByteCount:
        if (*ioDataSize < sizeof(uint64_t)) return kAudio_ParamError;
        *(uint64_t *)outPropertyData = inAudioFile->data_byte_count;
        *ioDataSize = sizeof(uint64_t);
        return noErr;
    case kAudioFilePropertyAudioDataPacketCount:
        if (*ioDataSize < sizeof(uint64_t)) return kAudio_ParamError;
        *(uint64_t *)outPropertyData = inAudioFile->data_format.mBytesPerPacket > 0
            ? (inAudioFile->data_byte_count / inAudioFile->data_format.mBytesPerPacket) : 0ULL;
        *ioDataSize = sizeof(uint64_t);
        return noErr;
    case kAudioFilePropertyMaximumPacketSize:
        if (*ioDataSize < sizeof(UInt32)) return kAudio_ParamError;
        *(UInt32 *)outPropertyData = inAudioFile->data_format.mBytesPerPacket;
        *ioDataSize = sizeof(UInt32);
        return noErr;
    case kAudioFilePropertyDataOffset:
        if (*ioDataSize < sizeof(SInt64)) return kAudio_ParamError;
        *(SInt64 *)outPropertyData = inAudioFile->data_offset;
        *ioDataSize = sizeof(SInt64);
        return noErr;
    case kAudioFilePropertyEstimatedDuration: {
        if (*ioDataSize < sizeof(Float64)) return kAudio_ParamError;
        uint64_t frames = inAudioFile->data_format.mBytesPerFrame > 0
            ? (inAudioFile->data_byte_count / inAudioFile->data_format.mBytesPerFrame) : 0ULL;
        *(Float64 *)outPropertyData = inAudioFile->data_format.mSampleRate > 0.0
            ? ((Float64)frames / inAudioFile->data_format.mSampleRate) : 0.0;
        *ioDataSize = sizeof(Float64);
        return noErr;
    }
    default:
        return kAudioFileUnsupportedFileTypeError;
    }
}

OSStatus AudioFileReadBytes(AudioFileID inAudioFile,
                            Boolean inUseCache,
                            SInt64 inStartingByte,
                            UInt32 *ioNumBytes,
                            void *outBuffer) {
    (void)inUseCache;
    ATAdditionsLogCall("AudioFileReadBytes", "af=%p start=%lld req=%u",
                       (void *)inAudioFile, (long long)inStartingByte, ioNumBytes ? *ioNumBytes : 0U);
    if (!inAudioFile || inAudioFile->magic != AT_AF_MAGIC || !ioNumBytes || !outBuffer) return kAudio_ParamError;
    if (inStartingByte < 0) return kAudioFilePositionError;
    if ((uint64_t)inStartingByte >= inAudioFile->data_byte_count) {
        *ioNumBytes = 0;
        return kAudioFileEndOfFileError;
    }
    uint64_t avail = inAudioFile->data_byte_count - (uint64_t)inStartingByte;
    UInt32 to_read = (*ioNumBytes > avail) ? (UInt32)avail : *ioNumBytes;
    UInt32 actual = 0;
    OSStatus err = at_af_raw_read(inAudioFile, inAudioFile->data_offset + inStartingByte, to_read, outBuffer, &actual);
    *ioNumBytes = actual;
    return err;
}

OSStatus AudioFileClose(AudioFileID inAudioFile) {
    ATAdditionsLogCall("AudioFileClose", "af=%p", (void *)inAudioFile);
    if (!inAudioFile || inAudioFile->magic != AT_AF_MAGIC) return kAudio_ParamError;
    if (inAudioFile->fp) fclose(inAudioFile->fp);
    inAudioFile->magic = 0;
    free(inAudioFile);
    return noErr;
}

/* ExtAudioFile */
struct OpaqueExtAudioFile {
    uint32_t magic;
    AudioFileID af;
    bool owns_af;
    AudioStreamBasicDescription client_format;
    bool has_client_format;
    SInt64 frame_cursor;
};

#define AT_EAF_MAGIC 0x4541464CU /* 'EAFL' */

OSStatus ExtAudioFileWrapAudioFileID(AudioFileID inFileID,
                                     Boolean inForWriting,
                                     ExtAudioFileRef *outExtAudioFile) {
    (void)inForWriting;
    ATAdditionsLogCall("ExtAudioFileWrapAudioFileID", "af=%p", (void *)inFileID);
    if (!inFileID || inFileID->magic != AT_AF_MAGIC || !outExtAudioFile) return kAudio_ParamError;
    *outExtAudioFile = NULL;
    struct OpaqueExtAudioFile *eaf = (struct OpaqueExtAudioFile *)calloc(1, sizeof(struct OpaqueExtAudioFile));
    if (!eaf) return kAudio_MemFullError;
    eaf->magic = AT_EAF_MAGIC;
    eaf->af = inFileID;
    eaf->owns_af = false;
    eaf->client_format = inFileID->data_format;
    eaf->has_client_format = false;
    eaf->frame_cursor = 0;
    *outExtAudioFile = eaf;
    return noErr;
}

OSStatus ExtAudioFileOpenURL(const char *inURL, ExtAudioFileRef *outExtAudioFile) {
    ATAdditionsLogCall("ExtAudioFileOpenURL", "url=%s", inURL ? inURL : "NULL");
    AudioFileID af = NULL;
    OSStatus err = AudioFileOpenURL(inURL, 1, 0, &af);
    if (err != noErr) return err;
    err = ExtAudioFileWrapAudioFileID(af, 0, outExtAudioFile);
    if (err != noErr) {
        AudioFileClose(af);
        return err;
    }
    (*outExtAudioFile)->owns_af = true;
    return noErr;
}

OSStatus ExtAudioFileGetProperty(ExtAudioFileRef inExtAudioFile,
                                 ExtAudioFilePropertyID inPropertyID,
                                 UInt32 *ioPropertyDataSize,
                                 void *outPropertyData) {
    ATAdditionsLogCall("ExtAudioFileGetProperty", "eaf=%p prop=0x%08x", (void *)inExtAudioFile, inPropertyID);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC || !ioPropertyDataSize || !outPropertyData) {
        return kAudio_ParamError;
    }
    switch (inPropertyID) {
    case kExtAudioFileProperty_FileDataFormat:
        if (*ioPropertyDataSize < sizeof(AudioStreamBasicDescription)) return kAudio_ParamError;
        *(AudioStreamBasicDescription *)outPropertyData = inExtAudioFile->af->data_format;
        *ioPropertyDataSize = sizeof(AudioStreamBasicDescription);
        return noErr;
    case kExtAudioFileProperty_ClientDataFormat:
        if (*ioPropertyDataSize < sizeof(AudioStreamBasicDescription)) return kAudio_ParamError;
        *(AudioStreamBasicDescription *)outPropertyData = inExtAudioFile->client_format;
        *ioPropertyDataSize = sizeof(AudioStreamBasicDescription);
        return noErr;
    case kExtAudioFileProperty_FileLengthFrames:
        if (*ioPropertyDataSize < sizeof(SInt64)) return kAudio_ParamError;
        *(SInt64 *)outPropertyData = inExtAudioFile->af->data_format.mBytesPerFrame > 0
            ? (SInt64)(inExtAudioFile->af->data_byte_count / inExtAudioFile->af->data_format.mBytesPerFrame) : 0;
        *ioPropertyDataSize = sizeof(SInt64);
        return noErr;
    case kExtAudioFileProperty_AudioFile:
        if (*ioPropertyDataSize < sizeof(AudioFileID)) return kAudio_ParamError;
        *(AudioFileID *)outPropertyData = inExtAudioFile->af;
        *ioPropertyDataSize = sizeof(AudioFileID);
        return noErr;
    default:
        return kAudio_ParamError;
    }
}

OSStatus ExtAudioFileSetProperty(ExtAudioFileRef inExtAudioFile,
                                 ExtAudioFilePropertyID inPropertyID,
                                 UInt32 inPropertyDataSize,
                                 const void *inPropertyData) {
    ATAdditionsLogCall("ExtAudioFileSetProperty", "eaf=%p prop=0x%08x", (void *)inExtAudioFile, inPropertyID);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC || !inPropertyData) return kAudio_ParamError;
    if (inPropertyID == kExtAudioFileProperty_ClientDataFormat) {
        if (inPropertyDataSize < sizeof(AudioStreamBasicDescription)) return kAudio_ParamError;
        inExtAudioFile->client_format = *(const AudioStreamBasicDescription *)inPropertyData;
        inExtAudioFile->has_client_format = true;
        return noErr;
    }
    return kAudio_ParamError;
}

OSStatus ExtAudioFileRead(ExtAudioFileRef inExtAudioFile,
                          UInt32 *ioNumberFrames,
                          AudioBufferList *ioData) {
    ATAdditionsLogCall("ExtAudioFileRead", "eaf=%p reqFrames=%u",
                       (void *)inExtAudioFile, ioNumberFrames ? *ioNumberFrames : 0U);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC || !ioNumberFrames || !ioData) {
        return kAudio_ParamError;
    }
    if (ioData->mNumberBuffers == 0 || !ioData->mBuffers[0].mData) return kAudio_ParamError;

    const AudioStreamBasicDescription *fFmt = &inExtAudioFile->af->data_format;
    const AudioStreamBasicDescription *cFmt = &inExtAudioFile->client_format;
    if (fFmt->mBytesPerFrame == 0) return kAudioFileUnsupportedDataFormatError;

    SInt64 totalFrames = (SInt64)(inExtAudioFile->af->data_byte_count / fFmt->mBytesPerFrame);
    if (inExtAudioFile->frame_cursor >= totalFrames) {
        *ioNumberFrames = 0;
        return noErr;
    }

    UInt32 availFrames = (UInt32)(totalFrames - inExtAudioFile->frame_cursor);
    UInt32 framesToRead = (*ioNumberFrames > availFrames) ? availFrames : *ioNumberFrames;
    UInt32 rawBytes = framesToRead * fFmt->mBytesPerFrame;

    bool fileInt16 = (fFmt->mBitsPerChannel == 16 && (fFmt->mFormatFlags & kAudioFormatFlagIsSignedInteger));
    bool clientFloat32 = (cFmt->mBitsPerChannel == 32 && (cFmt->mFormatFlags & kAudioFormatFlagIsFloat));

    if (inExtAudioFile->has_client_format && fileInt16 && clientFloat32 &&
        cFmt->mChannelsPerFrame == fFmt->mChannelsPerFrame) {
        int16_t *tmp = (int16_t *)malloc(rawBytes);
        if (!tmp) return kAudio_MemFullError;
        UInt32 gotBytes = rawBytes;
        OSStatus err = AudioFileReadBytes(inExtAudioFile->af, 0,
                                          inExtAudioFile->frame_cursor * (SInt64)fFmt->mBytesPerFrame,
                                          &gotBytes, tmp);
        if (err != noErr && err != kAudioFileEndOfFileError) {
            free(tmp);
            return err;
        }
        UInt32 gotFrames = gotBytes / fFmt->mBytesPerFrame;
        size_t totalSamples = (size_t)gotFrames * fFmt->mChannelsPerFrame;
        float *dst = (float *)ioData->mBuffers[0].mData;
        for (size_t i = 0; i < totalSamples; ++i) {
            dst[i] = (float)tmp[i] / 32768.0f;
        }
        ioData->mBuffers[0].mDataByteSize = (UInt32)(totalSamples * sizeof(float));
        inExtAudioFile->frame_cursor += gotFrames;
        *ioNumberFrames = gotFrames;
        free(tmp);
        return noErr;
    }

    UInt32 gotBytes = rawBytes;
    if (gotBytes > ioData->mBuffers[0].mDataByteSize) {
        gotBytes = (ioData->mBuffers[0].mDataByteSize / fFmt->mBytesPerFrame) * fFmt->mBytesPerFrame;
    }
    OSStatus err = AudioFileReadBytes(inExtAudioFile->af, 0,
                                      inExtAudioFile->frame_cursor * (SInt64)fFmt->mBytesPerFrame,
                                      &gotBytes, ioData->mBuffers[0].mData);
    if (err != noErr && err != kAudioFileEndOfFileError) return err;
    UInt32 gotFrames = gotBytes / fFmt->mBytesPerFrame;
    ioData->mBuffers[0].mDataByteSize = gotBytes;
    inExtAudioFile->frame_cursor += gotFrames;
    *ioNumberFrames = gotFrames;
    return noErr;
}

OSStatus ExtAudioFileSeek(ExtAudioFileRef inExtAudioFile, SInt64 inFrameOffset) {
    ATAdditionsLogCall("ExtAudioFileSeek", "eaf=%p frame=%lld", (void *)inExtAudioFile, (long long)inFrameOffset);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC || inFrameOffset < 0) return kAudio_ParamError;
    inExtAudioFile->frame_cursor = inFrameOffset;
    return noErr;
}

OSStatus ExtAudioFileTell(ExtAudioFileRef inExtAudioFile, SInt64 *outFrameOffset) {
    ATAdditionsLogCall("ExtAudioFileTell", "eaf=%p", (void *)inExtAudioFile);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC || !outFrameOffset) return kAudio_ParamError;
    *outFrameOffset = inExtAudioFile->frame_cursor;
    return noErr;
}

OSStatus ExtAudioFileDispose(ExtAudioFileRef inExtAudioFile) {
    ATAdditionsLogCall("ExtAudioFileDispose", "eaf=%p", (void *)inExtAudioFile);
    if (!inExtAudioFile || inExtAudioFile->magic != AT_EAF_MAGIC) return kAudio_ParamError;
    if (inExtAudioFile->owns_af && inExtAudioFile->af) {
        AudioFileClose(inExtAudioFile->af);
    }
    inExtAudioFile->magic = 0;
    free(inExtAudioFile);
    return noErr;
}

/* ExtendedAudioBufferList */
struct ExtendedAudioBufferList {
    UInt32 magic;
    UInt32 capacity_per_buffer;
    UInt32 channels_per_buffer;
    uint8_t *slab;
    AudioBufferList *abl;
};

#define AT_EABL_MAGIC 0x4541424CU /* 'EABL' */

ExtendedAudioBufferList *ExtendedAudioBufferList_Create(UInt32 numBuffers,
                                                        UInt32 channelsPerBuffer,
                                                        UInt32 bytesPerBuffer) {
    ATAdditionsLogCall("ExtendedAudioBufferList_Create", "bufs=%u ch=%u bytes=%u",
                       numBuffers, channelsPerBuffer, bytesPerBuffer);
    if (numBuffers == 0 || bytesPerBuffer == 0) return NULL;
    ExtendedAudioBufferList *eabl = (ExtendedAudioBufferList *)calloc(1, sizeof(ExtendedAudioBufferList));
    if (!eabl) return NULL;
    size_t abl_bytes = offsetof(AudioBufferList, mBuffers) + (size_t)numBuffers * sizeof(AudioBuffer);
    eabl->abl = (AudioBufferList *)calloc(1, abl_bytes);
    size_t aligned_buf = ((bytesPerBuffer + 63U) / 64U) * 64U;
    void *slab = NULL;
    if (!eabl->abl || posix_memalign(&slab, 64U, aligned_buf * numBuffers) != 0 || !slab) {
        free(eabl->abl);
        free(eabl);
        return NULL;
    }
    memset(slab, 0, aligned_buf * numBuffers);
    eabl->magic = AT_EABL_MAGIC;
    eabl->capacity_per_buffer = (UInt32)aligned_buf;
    eabl->channels_per_buffer = channelsPerBuffer ? channelsPerBuffer : 1U;
    eabl->slab = (uint8_t *)slab;
    eabl->abl->mNumberBuffers = numBuffers;
    for (UInt32 i = 0; i < numBuffers; ++i) {
        eabl->abl->mBuffers[i].mNumberChannels = eabl->channels_per_buffer;
        eabl->abl->mBuffers[i].mDataByteSize = bytesPerBuffer;
        eabl->abl->mBuffers[i].mData = eabl->slab + (size_t)i * aligned_buf;
    }
    return eabl;
}

OSStatus ExtendedAudioBufferList_Prepare(ExtendedAudioBufferList *eabl,
                                         UInt32 bytesPerBuffer,
                                         Boolean zeroFill) {
    ATAdditionsLogCall("ExtendedAudioBufferList_Prepare", "eabl=%p bytes=%u zero=%u",
                       (void *)eabl, bytesPerBuffer, (unsigned)zeroFill);
    if (!eabl || eabl->magic != AT_EABL_MAGIC) return kAudio_ParamError;
    if (bytesPerBuffer > eabl->capacity_per_buffer) return kAudio_MemFullError;
    for (UInt32 i = 0; i < eabl->abl->mNumberBuffers; ++i) {
        eabl->abl->mBuffers[i].mDataByteSize = bytesPerBuffer;
        eabl->abl->mBuffers[i].mData = eabl->slab + (size_t)i * eabl->capacity_per_buffer;
        if (zeroFill && bytesPerBuffer > 0) {
            memset(eabl->abl->mBuffers[i].mData, 0, bytesPerBuffer);
        }
    }
    return noErr;
}

AudioBufferList *ExtendedAudioBufferList_GetBufferList(ExtendedAudioBufferList *eabl) {
    return (eabl && eabl->magic == AT_EABL_MAGIC) ? eabl->abl : NULL;
}

void ExtendedAudioBufferList_Destroy(ExtendedAudioBufferList *eabl) {
    ATAdditionsLogCall("ExtendedAudioBufferList_Destroy", "eabl=%p", (void *)eabl);
    if (!eabl || eabl->magic != AT_EABL_MAGIC) return;
    eabl->magic = 0;
    free(eabl->slab);
    free(eabl->abl);
    free(eabl);
}

static atomic_uint_fast64_t g_ca_dump_token = 100;

uint64_t CACentralStateDumpRegisterSubsystem(const char *subsystemName, void *dumpCallback) {
    (void)dumpCallback;
    ATAdditionsLogCall("CACentralStateDumpRegisterSubsystem", "name=%s", subsystemName ? subsystemName : "NULL");
    return atomic_fetch_add(&g_ca_dump_token, 1);
}

void CACentralStateDumpUnregisterSubsystem(uint64_t token) {
    ATAdditionsLogCall("CACentralStateDumpUnregisterSubsystem", "token=%llu", (unsigned long long)token);
}
