#ifndef AUDIOTOOLBOX_OBJC_H
#define AUDIOTOOLBOX_OBJC_H

#include "AudioToolbox_additions.h"
#include <objc/Object.h>
#include <objc/message.h>
#include <objc/runtime.h>

@interface ATObject : Object {
    int _retainCount;
}
+ (id)alloc;
+ (id)new;
- (id)init;
- (id)retain;
- (oneway void)release;
- (id)autorelease;
- (unsigned int)retainCount;
- (void)dealloc;
- (BOOL)isKindOfClass:(Class)aClass;
@end

/* 1. AUAudioUnitPreset */
@interface AUAudioUnitPreset : ATObject {
    int _number;
    char _name[64];
}
+ (AUAudioUnitPreset *)presetWithNumber:(int)number name:(const char *)name;
- (int)number;
- (void)setNumber:(int)number;
- (const char *)name;
- (void)setName:(const char *)name;
@end

/* 2. AUParameter & 3. AUParameterTree */
@interface AUParameter : ATObject {
    char _identifier[64];
    char _displayName[64];
    uint64_t _address;
    float _minValue;
    float _maxValue;
    float _value;
}
+ (AUParameter *)parameterWithIdentifier:(const char *)ident name:(const char *)name address:(uint64_t)addr min:(float)minVal max:(float)maxVal;
- (const char *)identifier;
- (const char *)displayName;
- (uint64_t)address;
- (float)minValue;
- (float)maxValue;
- (float)value;
- (void)setValue:(float)value;
@end

#define AT_MAX_TREE_PARAMS 32
@interface AUParameterTree : ATObject {
    AUParameter *_params[AT_MAX_TREE_PARAMS];
    size_t _paramCount;
}
+ (AUParameterTree *)createTreeWithChildren:(AUParameter * const *)children count:(size_t)count;
- (void)addParameter:(AUParameter *)param;
- (size_t)parameterCount;
- (AUParameter *)parameterWithAddress:(uint64_t)address;
- (AUParameter *)parameterAtIndex:(size_t)idx;
@end

/* 4. AUAudioUnitBus & 5. AUAudioUnitBusArray */
@interface AUAudioUnitBus : ATObject {
    AudioStreamBasicDescription _format;
    BOOL _enabled;
    char _name[64];
    size_t _index;
    double _contextPresentationLatency;
}
- (id)initWithFormat:(AudioStreamBasicDescription)format;
- (AudioStreamBasicDescription)format;
- (BOOL)setFormat:(AudioStreamBasicDescription)format error:(OSStatus *)outErr;
- (BOOL)isEnabled;
- (void)setEnabled:(BOOL)enabled;
- (const char *)name;
- (void)setName:(const char *)name;
- (size_t)index;
- (void)setIndex:(size_t)idx;
- (double)contextPresentationLatency;
- (void)setContextPresentationLatency:(double)lat;
@end

#define AT_MAX_BUSES 8
@interface AUAudioUnitBusArray : ATObject {
    AUAudioUnitBus *_buses[AT_MAX_BUSES];
    size_t _count;
    BOOL _countChangeable;
}
- (id)initWithBuses:(AUAudioUnitBus * const *)buses count:(size_t)count;
- (size_t)count;
- (BOOL)isCountChangeable;
- (void)setCountChangeable:(BOOL)changeable;
- (AUAudioUnitBus *)objectAtIndexedSubscript:(size_t)idx;
- (BOOL)setBusCount:(size_t)count error:(OSStatus *)outErr;
@end

/* 6. AUAudioUnit (v3 Audio Unit Objective-C Host & Plug-in Surface) */
@interface AUAudioUnit : ATObject {
    AudioComponentDescription _componentDescription;
    char _componentName[96];
    char _audioUnitName[64];
    char _manufacturerName[64];
    uint32_t _componentVersion;
    BOOL _renderResourcesAllocated;
    UInt32 _maximumFramesToRender;
    BOOL _shouldBypassEffect;
    BOOL _canPerformInput;
    BOOL _canPerformOutput;
    BOOL _inputEnabled;
    BOOL _outputEnabled;
    double _latency;
    double _tailTime;
    int _renderQuality;
    AUAudioUnitBusArray *_inputBuses;
    AUAudioUnitBusArray *_outputBuses;
    AUParameterTree *_parameterTree;
    AUAudioUnitPreset *_currentPreset;
}
+ (id)instantiateWithComponentDescription:(AudioComponentDescription)desc options:(uint32_t)options error:(OSStatus *)outErr;
- (id)initWithComponentDescription:(AudioComponentDescription)desc options:(uint32_t)options error:(OSStatus *)outErr;
- (AudioComponentDescription)componentDescription;
- (const char *)componentName;
- (const char *)audioUnitName;
- (const char *)manufacturerName;
- (uint32_t)componentVersion;
- (BOOL)renderResourcesAllocated;
- (BOOL)allocateRenderResourcesAndReturnError:(OSStatus *)outErr;
- (void)deallocateRenderResources;
- (void)reset;
- (UInt32)maximumFramesToRender;
- (void)setMaximumFramesToRender:(UInt32)maxFrames;
- (BOOL)shouldBypassEffect;
- (void)setShouldBypassEffect:(BOOL)bypass;
- (BOOL)canPerformInput;
- (BOOL)canPerformOutput;
- (BOOL)isInputEnabled;
- (void)setInputEnabled:(BOOL)enabled;
- (BOOL)isOutputEnabled;
- (void)setOutputEnabled:(BOOL)enabled;
- (double)latency;
- (double)tailTime;
- (int)renderQuality;
- (void)setRenderQuality:(int)quality;
- (AUAudioUnitBusArray *)inputBuses;
- (AUAudioUnitBusArray *)outputBuses;
- (AUParameterTree *)parameterTree;
- (void)setParameterTree:(AUParameterTree *)tree;
- (AUAudioUnitPreset *)currentPreset;
- (void)setCurrentPreset:(AUAudioUnitPreset *)preset;
@end

/* 7. STSController (Spatial / Sound Tracking Controller imported by Xcode 27.2) */
@interface STSController : ATObject {
    BOOL _trackingEnabled;
    BOOL _spatialAudioSupported;
    double _yaw;
    double _pitch;
    double _roll;
    uint64_t _sampleCount;
}
+ (STSController *)sharedController;
- (BOOL)isSpatialAudioSupported;
- (BOOL)isTrackingEnabled;
- (BOOL)startTracking;
- (void)stopTracking;
- (void)resetPose;
- (void)setHeadPoseYaw:(double)yaw pitch:(double)pitch roll:(double)roll;
- (double)headPoseYaw;
- (double)headPosePitch;
- (double)headPoseRoll;
- (uint64_t)sampleCount;
@end

#endif /* AUDIOTOOLBOX_OBJC_H */
