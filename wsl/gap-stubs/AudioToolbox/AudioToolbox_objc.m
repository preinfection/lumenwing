#define _POSIX_C_SOURCE 200809L

#include "AudioToolbox_objc.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void at_copy_str(char *dst, size_t cap, const char *src) {
    if (!dst || cap == 0) return;
    snprintf(dst, cap, "%s", src ? src : "");
}

/* ============================================================================
 * ATObject Base
 * ============================================================================ */

@implementation ATObject

+ (id)alloc { return class_createInstance(self, 0); }
+ (id)new { return [[self alloc] init]; }

- (id)init {
    _retainCount = 1;
    return self;
}

- (id)retain {
    __atomic_add_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST);
    return self;
}

- (oneway void)release {
    if (__atomic_sub_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST) <= 0) {
        [self dealloc];
    }
}

- (id)autorelease { return self; }

- (unsigned int)retainCount {
    int c = __atomic_load_n(&_retainCount, __ATOMIC_SEQ_CST);
    return c > 0 ? (unsigned int)c : 0U;
}

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wobjc-missing-super-calls"
- (void)dealloc {
    object_dispose(self);
}
#pragma clang diagnostic pop

- (BOOL)isKindOfClass:(Class)aClass {
    Class cls = object_getClass(self);
    while (cls != Nil) {
        if (cls == aClass) return YES;
        cls = class_getSuperclass(cls);
    }
    return NO;
}

@end

/* ============================================================================
 * 1. AUAudioUnitPreset, 2. AUParameter, 3. AUParameterTree
 * ============================================================================ */

@implementation AUAudioUnitPreset

+ (AUAudioUnitPreset *)presetWithNumber:(int)number name:(const char *)name {
    AUAudioUnitPreset *p = [[self alloc] init];
    if (p) {
        p->_number = number;
        at_copy_str(p->_name, sizeof(p->_name), name);
    }
    return p;
}

- (int)number { return _number; }
- (void)setNumber:(int)number { _number = number; }
- (const char *)name { return _name; }
- (void)setName:(const char *)name { at_copy_str(_name, sizeof(_name), name); }

@end

@implementation AUParameter

+ (AUParameter *)parameterWithIdentifier:(const char *)ident name:(const char *)name address:(uint64_t)addr min:(float)minVal max:(float)maxVal {
    AUParameter *p = [[self alloc] init];
    if (p) {
        at_copy_str(p->_identifier, sizeof(p->_identifier), ident);
        at_copy_str(p->_displayName, sizeof(p->_displayName), name);
        p->_address = addr;
        p->_minValue = minVal;
        p->_maxValue = maxVal >= minVal ? maxVal : minVal;
        p->_value = minVal;
    }
    return p;
}

- (const char *)identifier { return _identifier; }
- (const char *)displayName { return _displayName; }
- (uint64_t)address { return _address; }
- (float)minValue { return _minValue; }
- (float)maxValue { return _maxValue; }
- (float)value { return _value; }

- (void)setValue:(float)value {
    if (value < _minValue) value = _minValue;
    if (value > _maxValue) value = _maxValue;
    _value = value;
}

@end

@implementation AUParameterTree

+ (AUParameterTree *)createTreeWithChildren:(AUParameter * const *)children count:(size_t)count {
    AUParameterTree *t = [[self alloc] init];
    if (t && children) {
        for (size_t i = 0; i < count; ++i) [t addParameter:children[i]];
    }
    return t;
}

- (void)dealloc {
    for (size_t i = 0; i < _paramCount; ++i) [_params[i] release];
    [super dealloc];
}

- (void)addParameter:(AUParameter *)param {
    if (!param || _paramCount >= AT_MAX_TREE_PARAMS) return;
    [param retain];
    _params[_paramCount++] = param;
}

- (size_t)parameterCount { return _paramCount; }

- (AUParameter *)parameterWithAddress:(uint64_t)address {
    for (size_t i = 0; i < _paramCount; ++i) {
        if ([_params[i] address] == address) return _params[i];
    }
    return nil;
}

- (AUParameter *)parameterAtIndex:(size_t)idx {
    return (idx < _paramCount) ? _params[idx] : nil;
}

@end

/* ============================================================================
 * 4. AUAudioUnitBus & 5. AUAudioUnitBusArray
 * ============================================================================ */

@implementation AUAudioUnitBus

- (id)initWithFormat:(AudioStreamBasicDescription)format {
    self = [super init];
    if (self) {
        _format = format;
        _enabled = YES;
        at_copy_str(_name, sizeof(_name), "MainBus");
        _index = 0;
        _contextPresentationLatency = 0.0;
    }
    return self;
}

- (AudioStreamBasicDescription)format { return _format; }

- (BOOL)setFormat:(AudioStreamBasicDescription)format error:(OSStatus *)outErr {
    if (format.mSampleRate <= 0.0 || format.mChannelsPerFrame == 0) {
        if (outErr) *outErr = kAudioUnitErr_FormatNotSupported;
        return NO;
    }
    _format = format;
    if (outErr) *outErr = noErr;
    return YES;
}

- (BOOL)isEnabled { return _enabled; }
- (void)setEnabled:(BOOL)enabled { _enabled = enabled; }
- (const char *)name { return _name; }
- (void)setName:(const char *)name { at_copy_str(_name, sizeof(_name), name); }
- (size_t)index { return _index; }
- (void)setIndex:(size_t)idx { _index = idx; }
- (double)contextPresentationLatency { return _contextPresentationLatency; }
- (void)setContextPresentationLatency:(double)lat { _contextPresentationLatency = lat; }

@end

@implementation AUAudioUnitBusArray

- (id)initWithBuses:(AUAudioUnitBus * const *)buses count:(size_t)count {
    self = [super init];
    if (self) {
        _countChangeable = NO;
        _count = 0;
        for (size_t i = 0; i < count && buses && _count < AT_MAX_BUSES; ++i) {
            if (buses[i]) {
                [buses[i] retain];
                [buses[i] setIndex:_count];
                _buses[_count++] = buses[i];
            }
        }
    }
    return self;
}

- (void)dealloc {
    for (size_t i = 0; i < _count; ++i) [_buses[i] release];
    [super dealloc];
}

- (size_t)count { return _count; }
- (BOOL)isCountChangeable { return _countChangeable; }
- (void)setCountChangeable:(BOOL)changeable { _countChangeable = changeable; }

- (AUAudioUnitBus *)objectAtIndexedSubscript:(size_t)idx {
    return (idx < _count) ? _buses[idx] : nil;
}

- (BOOL)setBusCount:(size_t)count error:(OSStatus *)outErr {
    if (!_countChangeable || count > AT_MAX_BUSES) {
        if (outErr) *outErr = kAudioUnitErr_PropertyNotWritable;
        return NO;
    }
    while (_count > count) {
        [_buses[--_count] release];
        _buses[_count] = nil;
    }
    AudioStreamBasicDescription defFmt = { 48000.0, kAudioFormatLinearPCM,
                                           kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked,
                                           8, 1, 8, 2, 32, 0 };
    while (_count < count) {
        AUAudioUnitBus *b = [[AUAudioUnitBus alloc] initWithFormat:defFmt];
        [b setIndex:_count];
        _buses[_count++] = b;
    }
    if (outErr) *outErr = noErr;
    return YES;
}

@end

/* ============================================================================
 * 6. AUAudioUnit
 * ============================================================================ */

@implementation AUAudioUnit

+ (id)instantiateWithComponentDescription:(AudioComponentDescription)desc options:(uint32_t)options error:(OSStatus *)outErr {
    return [[self alloc] initWithComponentDescription:desc options:options error:outErr];
}

- (id)initWithComponentDescription:(AudioComponentDescription)desc options:(uint32_t)options error:(OSStatus *)outErr {
    (void)options;
    ATAdditionsLogCall("-[AUAudioUnit initWithComponentDescription:options:error:]", "type=0x%08x sub=0x%08x",
                       desc.componentType, desc.componentSubType);
    AudioComponent comp = AudioComponentFindNext(NULL, &desc);
    if (!comp && desc.componentType != 0) {
        if (outErr) *outErr = kAudioComponentErr_InstanceInvalidated;
        [self release];
        return nil;
    }

    self = [super init];
    if (self) {
        _componentDescription = comp ? (AudioComponentGetDescription(comp, &_componentDescription), _componentDescription) : desc;
        at_copy_str(_manufacturerName, sizeof(_manufacturerName), "Apple");
        at_copy_str(_audioUnitName, sizeof(_audioUnitName), "AUAudioUnit");
        snprintf(_componentName, sizeof(_componentName), "%s: %s", _manufacturerName, _audioUnitName);
        _componentVersion = 0x00010700U;
        if (comp) AudioComponentGetVersion(comp, &_componentVersion);

        _renderResourcesAllocated = NO;
        _maximumFramesToRender = 512U;
        _shouldBypassEffect = NO;
        _canPerformInput = (_componentDescription.componentSubType == kAudioUnitSubType_HALOutput ||
                            _componentDescription.componentType != kAudioUnitType_Output);
        _canPerformOutput = YES;
        _inputEnabled = NO;
        _outputEnabled = YES;
        _latency = 0.002;
        _tailTime = 0.0;
        _renderQuality = 64;

        AudioStreamBasicDescription fmt = { 48000.0, kAudioFormatLinearPCM,
                                            kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked,
                                            8, 1, 8, 2, 32, 0 };
        AUAudioUnitBus *inBus = [[AUAudioUnitBus alloc] initWithFormat:fmt];
        AUAudioUnitBus *outBus = [[AUAudioUnitBus alloc] initWithFormat:fmt];
        _inputBuses = [[AUAudioUnitBusArray alloc] initWithBuses:&inBus count:1];
        _outputBuses = [[AUAudioUnitBusArray alloc] initWithBuses:&outBus count:1];
        [inBus release];
        [outBus release];
        _parameterTree = nil;
        _currentPreset = nil;
    }
    if (outErr) *outErr = noErr;
    return self;
}

- (void)dealloc {
    if (_inputBuses) [_inputBuses release];
    if (_outputBuses) [_outputBuses release];
    if (_parameterTree) [_parameterTree release];
    if (_currentPreset) [_currentPreset release];
    [super dealloc];
}

- (AudioComponentDescription)componentDescription { return _componentDescription; }
- (const char *)componentName { return _componentName; }
- (const char *)audioUnitName { return _audioUnitName; }
- (const char *)manufacturerName { return _manufacturerName; }
- (uint32_t)componentVersion { return _componentVersion; }
- (BOOL)renderResourcesAllocated { return _renderResourcesAllocated; }

- (BOOL)allocateRenderResourcesAndReturnError:(OSStatus *)outErr {
    ATAdditionsLogCall("-[AUAudioUnit allocateRenderResourcesAndReturnError:]", "%p", (void *)self);
    _renderResourcesAllocated = YES;
    if (outErr) *outErr = noErr;
    return YES;
}

- (void)deallocateRenderResources {
    ATAdditionsLogCall("-[AUAudioUnit deallocateRenderResources]", "%p", (void *)self);
    _renderResourcesAllocated = NO;
}

- (void)reset {
    ATAdditionsLogCall("-[AUAudioUnit reset]", "%p", (void *)self);
}

- (UInt32)maximumFramesToRender { return _maximumFramesToRender; }
- (void)setMaximumFramesToRender:(UInt32)maxFrames {
    if (!_renderResourcesAllocated && maxFrames > 0) _maximumFramesToRender = maxFrames;
}
- (BOOL)shouldBypassEffect { return _shouldBypassEffect; }
- (void)setShouldBypassEffect:(BOOL)bypass { _shouldBypassEffect = bypass; }
- (BOOL)canPerformInput { return _canPerformInput; }
- (BOOL)canPerformOutput { return _canPerformOutput; }
- (BOOL)isInputEnabled { return _inputEnabled; }
- (void)setInputEnabled:(BOOL)enabled { if (_canPerformInput) _inputEnabled = enabled; }
- (BOOL)isOutputEnabled { return _outputEnabled; }
- (void)setOutputEnabled:(BOOL)enabled { if (_canPerformOutput) _outputEnabled = enabled; }
- (double)latency { return _latency; }
- (double)tailTime { return _tailTime; }
- (int)renderQuality { return _renderQuality; }
- (void)setRenderQuality:(int)quality {
    if (quality < 0) quality = 0;
    if (quality > 127) quality = 127;
    _renderQuality = quality;
}
- (AUAudioUnitBusArray *)inputBuses { return _inputBuses; }
- (AUAudioUnitBusArray *)outputBuses { return _outputBuses; }
- (AUParameterTree *)parameterTree { return _parameterTree; }
- (void)setParameterTree:(AUParameterTree *)tree {
    if (tree) [tree retain];
    if (_parameterTree) [_parameterTree release];
    _parameterTree = tree;
}
- (AUAudioUnitPreset *)currentPreset { return _currentPreset; }
- (void)setCurrentPreset:(AUAudioUnitPreset *)preset {
    if (preset) [preset retain];
    if (_currentPreset) [_currentPreset release];
    _currentPreset = preset;
}

@end

/* ============================================================================
 * 7. STSController (Spatial / Head-Tracking Audio Controller)
 * ============================================================================ */

static STSController *g_sts_shared = nil;
static pthread_mutex_t g_sts_mutex = PTHREAD_MUTEX_INITIALIZER;

@implementation STSController

+ (STSController *)sharedController {
    pthread_mutex_lock(&g_sts_mutex);
    if (!g_sts_shared) {
        g_sts_shared = [[STSController alloc] init];
    }
    STSController *inst = g_sts_shared;
    pthread_mutex_unlock(&g_sts_mutex);
    return inst;
}

- (id)init {
    self = [super init];
    if (self) {
        _trackingEnabled = NO;
        _spatialAudioSupported = YES;
        _yaw = 0.0;
        _pitch = 0.0;
        _roll = 0.0;
        _sampleCount = 0;
    }
    return self;
}

- (BOOL)isSpatialAudioSupported { return _spatialAudioSupported; }
- (BOOL)isTrackingEnabled { return _trackingEnabled; }

- (BOOL)startTracking {
    ATAdditionsLogCall("-[STSController startTracking]", "%p", (void *)self);
    _trackingEnabled = YES;
    return YES;
}

- (void)stopTracking {
    ATAdditionsLogCall("-[STSController stopTracking]", "%p", (void *)self);
    _trackingEnabled = NO;
}

- (void)resetPose {
    _yaw = 0.0;
    _pitch = 0.0;
    _roll = 0.0;
}

- (void)setHeadPoseYaw:(double)yaw pitch:(double)pitch roll:(double)roll {
    _yaw = yaw;
    _pitch = pitch;
    _roll = roll;
    _sampleCount++;
}

- (double)headPoseYaw { return _yaw; }
- (double)headPosePitch { return _pitch; }
- (double)headPoseRoll { return _roll; }
- (uint64_t)sampleCount { return _sampleCount; }

@end

#ifdef __ELF__
#define AT_EXPORT_OBJC_SYMBOLS(CLS) \
    void *OBJC_CLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *OBJC_METACLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *_OBJC_CLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *_OBJC_METACLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS;

AT_EXPORT_OBJC_SYMBOLS(AUAudioUnit)
AT_EXPORT_OBJC_SYMBOLS(AUAudioUnitBus)
AT_EXPORT_OBJC_SYMBOLS(AUAudioUnitBusArray)
AT_EXPORT_OBJC_SYMBOLS(AUAudioUnitPreset)
AT_EXPORT_OBJC_SYMBOLS(AUParameter)
AT_EXPORT_OBJC_SYMBOLS(AUParameterTree)
AT_EXPORT_OBJC_SYMBOLS(STSController)
#endif
