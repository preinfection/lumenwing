#ifndef QUARTZCORE_OBJC_H
#define QUARTZCORE_OBJC_H

#include "QuartzCore_additions.h"
#include <objc/Object.h>
#include <objc/message.h>
#include <objc/runtime.h>

/* ============================================================================
 * Base Objective-C Classes (GNU libobjc standalone + Darling compatible)
 * ============================================================================ */

@interface QCObject : Object {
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
- (BOOL)respondsToSelector:(SEL)aSelector;
- (id)performSelector:(SEL)aSelector;
- (id)performSelector:(SEL)aSelector withObject:(id)anObject;
- (const char *)classNameCString;
@end

@interface QCLayer : QCObject {
    QCRect _bounds;
    QCPoint _position;
    QCPoint _anchorPoint;
    double _zPosition;
    float _opacity;
    double _cornerRadius;
    char _cornerCurve[32];
    double _contentsScale;
    BOOL _hidden;
    BOOL _opaque;
    BOOL _masksToBounds;
    id _delegate;
    char _name[64];
    uint64_t _renderId;
    QCLayer *_superlayer;
    QCLayer **_sublayers;
    size_t _sublayerCount;
    size_t _sublayerCap;
}
+ (id)layer;
- (QCRect)bounds;
- (void)setBounds:(QCRect)bounds;
- (QCRect)frame;
- (void)setFrame:(QCRect)frame;
- (QCPoint)position;
- (void)setPosition:(QCPoint)position;
- (QCPoint)anchorPoint;
- (void)setAnchorPoint:(QCPoint)anchorPoint;
- (double)zPosition;
- (void)setZPosition:(double)zPosition;
- (float)opacity;
- (void)setOpacity:(float)opacity;
- (double)cornerRadius;
- (void)setCornerRadius:(double)radius;
- (const char *)cornerCurve;
- (void)setCornerCurve:(const char *)curve;
- (double)contentsScale;
- (void)setContentsScale:(double)scale;
- (BOOL)isHidden;
- (void)setHidden:(BOOL)hidden;
- (BOOL)isOpaque;
- (void)setOpaque:(BOOL)opaque;
- (BOOL)masksToBounds;
- (void)setMasksToBounds:(BOOL)masks;
- (id)delegate;
- (void)setDelegate:(id)delegate;
- (const char *)name;
- (void)setName:(const char *)name;
- (uint64_t)renderId;
- (QCLayer *)superlayer;
- (void)addSublayer:(QCLayer *)sublayer;
- (void)removeFromSuperlayer;
- (size_t)sublayerCount;
- (QCLayer *)sublayerAtIndex:(size_t)index;
- (BOOL)containsPoint:(QCPoint)pt;
- (QCLayer *)hitTest:(QCPoint)pt;
@end

@interface QCAnimation : QCObject {
    char _keyPath[128];
    double _duration;
    double _beginTime;
    float _speed;
    double _timeOffset;
    float _repeatCount;
    BOOL _autoreverses;
    BOOL _removedOnCompletion;
    char _fillMode[32];
    double _fromScalar;
    double _toScalar;
    double _byScalar;
}
+ (id)animation;
+ (id)animationWithKeyPath:(const char *)keyPath;
- (const char *)keyPath;
- (void)setKeyPath:(const char *)keyPath;
- (double)duration;
- (void)setDuration:(double)duration;
- (double)beginTime;
- (void)setBeginTime:(double)beginTime;
- (float)speed;
- (void)setSpeed:(float)speed;
- (double)timeOffset;
- (void)setTimeOffset:(double)timeOffset;
- (float)repeatCount;
- (void)setRepeatCount:(float)repeatCount;
- (BOOL)autoreverses;
- (void)setAutoreverses:(BOOL)autoreverses;
- (BOOL)isRemovedOnCompletion;
- (void)setRemovedOnCompletion:(BOOL)removed;
- (const char *)fillMode;
- (void)setFillMode:(const char *)fillMode;
- (double)fromScalar;
- (void)setFromScalar:(double)val;
- (double)toScalar;
- (void)setToScalar:(double)val;
- (double)byScalar;
- (void)setByScalar:(double)val;
@end

/* ============================================================================
 * 21 QuartzCore Objective-C Classes (15 Missing + 6 Replaced Stub Classes)
 * ============================================================================ */

/* 1. CASpringAnimation */
@interface CASpringAnimation : QCAnimation {
    double _mass;
    double _stiffness;
    double _damping;
    double _initialVelocity;
    BOOL _allowsOverdamping;
    double _perceptualDuration;
    double _bounce;
}
- (id)initWithPerceptualDuration:(double)perceptualDuration bounce:(double)bounce;
- (double)mass;
- (void)setMass:(double)mass;
- (double)stiffness;
- (void)setStiffness:(double)stiffness;
- (double)damping;
- (void)setDamping:(double)damping;
- (double)initialVelocity;
- (void)setInitialVelocity:(double)velocity;
- (BOOL)allowsOverdamping;
- (void)setAllowsOverdamping:(BOOL)allows;
- (double)perceptualDuration;
- (double)bounce;
- (double)settlingDuration;
- (double)solveForInput:(double)timeFraction;
@end

/* 2. CAKeyframeAnimation */
@interface CAKeyframeAnimation : QCAnimation {
    double *_values;
    size_t _valueCount;
    double *_keyTimes;
    size_t _keyTimeCount;
    double *_tensions;
    size_t _tensionCount;
    char _calculationMode[32];
    char _rotationMode[32];
}
- (const char *)calculationMode;
- (void)setCalculationMode:(const char *)mode;
- (const char *)rotationMode;
- (void)setRotationMode:(const char *)mode;
- (void)setScalarValues:(const double *)values count:(size_t)count;
- (size_t)scalarValueCount;
- (double)scalarValueAtIndex:(size_t)idx;
- (void)setKeyTimeValues:(const double *)times count:(size_t)count;
- (size_t)keyTimeCount;
- (double)keyTimeAtIndex:(size_t)idx;
- (void)setTensionValues:(const double *)tensions count:(size_t)count;
- (size_t)tensionValueCount;
- (double)evaluateAtProgress:(double)progress;
@end

/* 3. CAFilter */
#define QC_FILTER_MAX_KV 16
@interface CAFilter : QCObject {
    char _type[64];
    char _name[64];
    BOOL _enabled;
    BOOL _cachesInputImage;
    char _keys[QC_FILTER_MAX_KV][64];
    id _objVals[QC_FILTER_MAX_KV];
    double _numVals[QC_FILTER_MAX_KV];
    BOOL _used[QC_FILTER_MAX_KV];
}
+ (id)filterWithType:(const char *)type;
+ (id)filterWithName:(const char *)name;
+ (size_t)filterTypeCount;
+ (const char *)filterTypeAtIndex:(size_t)idx;
- (id)initWithType:(const char *)type;
- (const char *)type;
- (const char *)name;
- (void)setName:(const char *)name;
- (BOOL)isEnabled;
- (void)setEnabled:(BOOL)enabled;
- (BOOL)cachesInputImage;
- (void)setCachesInputImage:(BOOL)caches;
- (void)setValue:(id)val forKey:(const char *)key;
- (id)valueForKey:(const char *)key;
- (void)setDoubleValue:(double)val forKey:(const char *)key;
- (double)doubleValueForKey:(const char *)key;
- (void)setDefaults;
@end

/* 4. CADisplay */
@interface CADisplay : QCObject {
    char _name[64];
    char _deviceName[64];
    uint32_t _displayId;
    uint32_t _seed;
    int32_t _tag;
    QCRect _bounds;
    QCRect _safeBounds;
    double _refreshRate;
    double _heartbeatRate;
    double _overscanAmount;
    BOOL _overscanned;
    BOOL _cloned;
    BOOL _cloningSupported;
    BOOL _external;
    BOOL _supported;
    BOOL _allowsVirtualModes;
    char _colorMode[32];
}
+ (CADisplay *)mainDisplay;
+ (CADisplay *)TVOutDisplay;
+ (size_t)displayCount;
+ (CADisplay *)displayAtIndex:(size_t)idx;
- (id)initWithName:(const char *)name displayId:(uint32_t)displayId bounds:(QCRect)bounds refreshRate:(double)hz;
- (const char *)name;
- (const char *)deviceName;
- (uint32_t)displayId;
- (uint32_t)seed;
- (int32_t)tag;
- (void)setTag:(int32_t)tag;
- (QCRect)bounds;
- (QCRect)frame;
- (QCRect)safeBounds;
- (double)refreshRate;
- (void)setRefreshRate:(double)hz;
- (double)minimumRefreshDuration;
- (double)heartbeatRate;
- (double)overscanAmount;
- (void)setOverscanAmount:(double)amount;
- (BOOL)isOverscanned;
- (BOOL)isCloned;
- (BOOL)isCloningSupported;
- (BOOL)isExternal;
- (void)setExternal:(BOOL)ext;
- (BOOL)isSupported;
- (BOOL)allowsVirtualModes;
- (void)setAllowsVirtualModes:(BOOL)allows;
- (const char *)colorMode;
- (void)setColorMode:(const char *)mode;
- (void)update;
@end

/* 5. CADisplayLink */
#define QC_DISPLAYLINK_MAX_MODES 8
@interface CADisplayLink : QCObject {
    id _target;
    SEL _selector;
    double _timestamp;
    double _duration;
    double _targetTimestamp;
    BOOL _paused;
    BOOL _invalidated;
    int _frameInterval;
    int _preferredFPS;
    CAFrameRateRange _preferredRange;
    id _userInfo;
    char _modes[QC_DISPLAYLINK_MAX_MODES][64];
    size_t _modeCount;
}
+ (CADisplayLink *)displayLinkWithTarget:(id)target selector:(SEL)sel;
- (id)initWithTarget:(id)target selector:(SEL)sel;
- (id)target;
- (SEL)selector;
- (double)timestamp;
- (double)duration;
- (double)targetTimestamp;
- (BOOL)isPaused;
- (void)setPaused:(BOOL)paused;
- (BOOL)isInvalidated;
- (int)frameInterval;
- (void)setFrameInterval:(int)interval;
- (int)preferredFramesPerSecond;
- (void)setPreferredFramesPerSecond:(int)fps;
- (CAFrameRateRange)preferredFrameRateRange;
- (void)setPreferredFrameRateRange:(CAFrameRateRange)range;
- (id)userInfo;
- (void)setUserInfo:(id)info;
- (void)addToRunLoop:(id)runloop forMode:(const char *)mode;
- (void)removeFromRunLoop:(id)runloop forMode:(const char *)mode;
- (BOOL)isRegisteredInMode:(const char *)mode;
- (void)invalidate;
- (void)stepWithTimestamp:(double)ts;
@end

/* 6. CABackdropLayer */
@interface CABackdropLayer : QCLayer {
    BOOL _enabled;
    char _groupName[64];
    char _groupNamespace[64];
    double _scale;
    QCRect _backdropRect;
    double _marginWidth;
    double _zoom;
    BOOL _usesGlobalGroupNamespace;
    BOOL _capturesOnly;
    BOOL _allowsInPlaceFiltering;
    BOOL _ignoresOffscreenGroups;
}
- (BOOL)isEnabled;
- (void)setEnabled:(BOOL)enabled;
- (const char *)groupName;
- (void)setGroupName:(const char *)name;
- (const char *)groupNamespace;
- (void)setGroupNamespace:(const char *)ns;
- (double)scale;
- (void)setScale:(double)scale;
- (QCRect)backdropRect;
- (void)setBackdropRect:(QCRect)rect;
- (double)marginWidth;
- (void)setMarginWidth:(double)width;
- (double)zoom;
- (void)setZoom:(double)zoom;
- (BOOL)usesGlobalGroupNamespace;
- (void)setUsesGlobalGroupNamespace:(BOOL)uses;
- (BOOL)capturesOnly;
- (void)setCapturesOnly:(BOOL)captures;
- (BOOL)allowsInPlaceFiltering;
- (void)setAllowsInPlaceFiltering:(BOOL)allows;
- (BOOL)ignoresOffscreenGroups;
- (void)setIgnoresOffscreenGroups:(BOOL)ignores;
@end

/* 7. CAPortalLayer */
@interface CAPortalLayer : QCLayer {
    QCLayer *_sourceLayer;
    uint64_t _sourceLayerRenderId;
    uint32_t _sourceContextId;
    BOOL _hidesSourceLayer;
    BOOL _matchesOpacity;
    BOOL _matchesPosition;
    BOOL _matchesTransform;
    BOOL _allowsBackdropGroups;
}
- (QCLayer *)sourceLayer;
- (void)setSourceLayer:(QCLayer *)layer;
- (uint64_t)sourceLayerRenderId;
- (void)setSourceLayerRenderId:(uint64_t)renderId;
- (uint32_t)sourceContextId;
- (void)setSourceContextId:(uint32_t)contextId;
- (BOOL)hidesSourceLayer;
- (void)setHidesSourceLayer:(BOOL)hides;
- (BOOL)matchesOpacity;
- (void)setMatchesOpacity:(BOOL)matches;
- (BOOL)matchesPosition;
- (void)setMatchesPosition:(BOOL)matches;
- (BOOL)matchesTransform;
- (void)setMatchesTransform:(BOOL)matches;
- (BOOL)allowsBackdropGroups;
- (void)setAllowsBackdropGroups:(BOOL)allows;
@end

/* 8. CATextLayer */
@interface CATextLayer : QCLayer {
    char *_text;
    char _fontName[64];
    double _fontSize;
    float _fgRGBA[4];
    BOOL _wrapped;
    char _truncationMode[32];
    char _alignmentMode[32];
    BOOL _allowsFontSubpixelQuantization;
}
- (const char *)string;
- (void)setString:(const char *)str;
- (const char *)fontName;
- (void)setFontName:(const char *)fontName;
- (double)fontSize;
- (void)setFontSize:(double)fontSize;
- (void)setForegroundColorRed:(float)r green:(float)g blue:(float)b alpha:(float)a;
- (void)getForegroundColorRGBA:(float[4])outRGBA;
- (BOOL)isWrapped;
- (void)setWrapped:(BOOL)wrapped;
- (const char *)truncationMode;
- (void)setTruncationMode:(const char *)mode;
- (const char *)alignmentMode;
- (void)setAlignmentMode:(const char *)mode;
- (BOOL)allowsFontSubpixelQuantization;
- (void)setAllowsFontSubpixelQuantization:(BOOL)allows;
- (QCSize)preferredFrameSize;
@end

/* 9. CALayerHost */
@interface CALayerHost : QCLayer {
    uint32_t _contextId;
    BOOL _inheritsSecurity;
    BOOL _preservesFlip;
    BOOL _rendersAsynchronously;
    BOOL _asynchronousOpaque;
}
- (uint32_t)contextId;
- (void)setContextId:(uint32_t)contextId;
- (BOOL)inheritsSecurity;
- (void)setInheritsSecurity:(BOOL)inherits;
- (BOOL)preservesFlip;
- (void)setPreservesFlip:(BOOL)preserves;
- (BOOL)rendersAsynchronously;
- (void)setRendersAsynchronously:(BOOL)async;
- (BOOL)asynchronousOpaque;
- (void)setAsynchronousOpaque:(BOOL)opaque;
- (CARenderContext *)hostedContext;
@end

/* 10. CATransformLayer */
@interface CATransformLayer : QCLayer {
    CATransform3D _sublayerTransform;
}
- (CATransform3D)sublayerTransform;
- (void)setSublayerTransform:(CATransform3D)transform;
- (QCPoint)transformPointToSublayerSpace:(QCPoint)pt;
@end

/* 11. CAWindowServer */
#define QC_WS_MAX_DISPLAYS 16
@interface CAWindowServer : QCObject {
    BOOL _running;
    uint32_t _rendererFlags;
    BOOL _mirroringEnabled;
    BOOL _secure;
    CADisplay *_displays[QC_WS_MAX_DISPLAYS];
    size_t _displayCount;
}
+ (CAWindowServer *)server;
+ (CAWindowServer *)serverIfRunning;
+ (CAWindowServer *)serverWithOptions:(id)options;
+ (CARenderContext *)context;
+ (CARenderContext *)contextWithOptions:(id)options;
- (BOOL)isRunning;
- (void)setRunning:(BOOL)running;
- (uint32_t)rendererFlags;
- (void)setRendererFlags:(uint32_t)flags;
- (BOOL)isMirroringEnabled;
- (void)setMirroringEnabled:(BOOL)enabled;
- (BOOL)isSecure;
- (void)setSecure:(BOOL)secure;
- (void)addDisplay:(CADisplay *)display;
- (void)removeDisplay:(CADisplay *)display;
- (void)removeAllDisplays;
- (size_t)displayCount;
- (CADisplay *)displayWithName:(const char *)name;
- (CADisplay *)displayWithDisplayId:(uint32_t)displayId;
@end

/* 12. CAPackage */
#define QC_PACKAGE_MAX_PUBLISHED 32
@interface CAPackage : QCObject {
    QCLayer *_rootLayer;
    BOOL _geometryFlipped;
    char _packageType[64];
    char _sourcePath[256];
    char _pubNames[QC_PACKAGE_MAX_PUBLISHED][64];
    id _pubObjects[QC_PACKAGE_MAX_PUBLISHED];
    size_t _pubCount;
}
+ (CAPackage *)packageWithPath:(const char *)path type:(const char *)type options:(id)options;
- (id)initWithPath:(const char *)path type:(const char *)type;
- (QCLayer *)rootLayer;
- (void)setRootLayer:(QCLayer *)layer;
- (BOOL)isGeometryFlipped;
- (void)setGeometryFlipped:(BOOL)flipped;
- (const char *)packageType;
- (const char *)sourcePath;
- (void)publishObject:(id)obj withName:(const char *)name;
- (id)publishedObjectWithName:(const char *)name;
- (size_t)publishedObjectCount;
- (const char *)publishedObjectNameAtIndex:(size_t)idx;
@end

/* 13. CAStateController */
#define QC_STATE_MAX_ENTRIES 32
@interface CAStateController : QCObject {
    QCLayer *_layer;
    id _delegate;
    QCLayer *_stateLayers[QC_STATE_MAX_ENTRIES];
    char _stateNames[QC_STATE_MAX_ENTRIES][64];
    float _stateSpeeds[QC_STATE_MAX_ENTRIES];
    size_t _entryCount;
    BOOL _timersCancelled;
}
- (id)initWithLayer:(QCLayer *)layer;
- (QCLayer *)layer;
- (id)delegate;
- (void)setDelegate:(id)delegate;
- (void)setStateName:(const char *)stateName ofLayer:(QCLayer *)targetLayer transitionSpeed:(float)speed;
- (void)setStateName:(const char *)stateName ofLayer:(QCLayer *)targetLayer;
- (const char *)stateNameOfLayer:(QCLayer *)targetLayer;
- (float)transitionSpeedOfLayer:(QCLayer *)targetLayer;
- (void)setInitialStatesOfLayer:(QCLayer *)targetLayer;
- (void)removeAllStateChanges;
- (void)cancelTimers;
- (BOOL)timersCancelled;
@end

/* 14. CAEDRMetadata */
@interface CAEDRMetadata : QCObject {
    float _minLuminance;
    float _maxLuminance;
    float _opticalOutputScale;
    BOOL _isHLG;
    BOOL _isHDR10;
}
+ (CAEDRMetadata *)HDR10MetadataWithDisplayInfo:(const void *)displayInfo contentInfo:(const void *)contentInfo opticalOutputScale:(float)scale;
+ (CAEDRMetadata *)HDR10MetadataWithMinLuminance:(float)minNits maxLuminance:(float)maxNits opticalOutputScale:(float)scale;
+ (CAEDRMetadata *)HLGMetadata;
+ (CAEDRMetadata *)HLGMetadataWithAmbientViewingEnvironment:(const void *)env;
+ (BOOL)isAvailable;
- (float)minLuminance;
- (float)maxLuminance;
- (float)opticalOutputScale;
- (BOOL)isHLG;
- (BOOL)isHDR10;
- (BOOL)isEqualToMetadata:(CAEDRMetadata *)other;
@end

/* 15. CAMutableMeshTransform */
@interface CAMutableMeshTransform : QCObject {
    CAMeshVertex *_vertices;
    size_t _vertexCount;
    size_t _vertexCap;
    CAMeshFace *_faces;
    size_t _faceCount;
    size_t _faceCap;
    char _depthNormalization[64];
    int _subdivisionSteps;
    BOOL _replicatesEdges;
}
+ (CAMutableMeshTransform *)meshTransform;
- (id)initWithVertexCount:(size_t)vCount vertices:(const CAMeshVertex *)verts faceCount:(size_t)fCount faces:(const CAMeshFace *)faces depthNormalization:(const char *)norm;
- (const char *)depthNormalization;
- (void)setDepthNormalization:(const char *)norm;
- (int)subdivisionSteps;
- (void)setSubdivisionSteps:(int)steps;
- (BOOL)replicatesEdges;
- (void)setReplicatesEdges:(BOOL)replicates;
- (size_t)vertexCount;
- (CAMeshVertex)vertexAtIndex:(size_t)idx;
- (void)addVertex:(CAMeshVertex)vertex;
- (void)replaceVertexAtIndex:(size_t)idx withVertex:(CAMeshVertex)vertex;
- (void)removeVertexAtIndex:(size_t)idx;
- (size_t)faceCount;
- (CAMeshFace)faceAtIndex:(size_t)idx;
- (void)addFace:(CAMeshFace)face;
- (void)replaceFaceAtIndex:(size_t)idx withFace:(CAMeshFace)face;
- (void)removeFaceAtIndex:(size_t)idx;
@end

/* 16. CABatchHandle */
@interface CABatchHandle : QCObject {
    uint32_t _portName;
    uint64_t _batchId;
    BOOL _invalidated;
}
+ (CABatchHandle *)batchHandle;
+ (CABatchHandle *)batchHandleWithPort:(uint32_t)port;
- (id)initWithPort:(uint32_t)port;
- (uint32_t)portName;
- (uint64_t)batchId;
- (BOOL)isUsable;
- (BOOL)isInvalidated;
- (uint64_t)createXPCRepresentation;
- (CABatchHandle *)copyHandle;
- (void)invalidate;
@end

/* 17. CAStereoMetalTexture */
@interface CAStereoMetalTexture : QCObject {
    void *_leftTexture;
    void *_rightTexture;
    uint32_t _width;
    uint32_t _height;
    uint32_t _pixelFormat;
    BOOL _flipped;
}
+ (CAStereoMetalTexture *)stereoTextureWithLeft:(void *)leftTex right:(void *)rightTex width:(uint32_t)w height:(uint32_t)h pixelFormat:(uint32_t)fmt;
- (id)initWithLeft:(void *)leftTex right:(void *)rightTex width:(uint32_t)w height:(uint32_t)h pixelFormat:(uint32_t)fmt;
- (void *)leftTexture;
- (void *)rightTexture;
- (void *)textureForEye:(int)eye;
- (uint32_t)width;
- (uint32_t)height;
- (uint32_t)pixelFormat;
- (BOOL)isFlipped;
- (void)setFlipped:(BOOL)flipped;
@end

/* 18. CARemoteEffect */
@interface CARemoteEffect : QCObject {
    uint64_t _effectId;
    char _name[64];
    char _baseState[64];
    double _blendFactor;
    BOOL _enabled;
}
+ (id)effectWithName:(const char *)name;
- (uint64_t)effectId;
- (const char *)name;
- (void)setName:(const char *)name;
- (const char *)baseState;
- (void)setBaseState:(const char *)state;
- (double)blendFactor;
- (void)setBlendFactor:(double)factor;
- (BOOL)isEnabled;
- (void)setEnabled:(BOOL)enabled;
@end

/* 19. CARemoteEffectGroup */
#define QC_REMOTE_GROUP_MAX 16
@interface CARemoteEffectGroup : CARemoteEffect {
    char _groupName[64];
    BOOL _matched;
    BOOL _source;
    CARemoteEffect *_effects[QC_REMOTE_GROUP_MAX];
    size_t _effectCount;
}
+ (CARemoteEffectGroup *)groupWithEffects:(CARemoteEffect * const *)effects count:(size_t)count;
- (const char *)groupName;
- (void)setGroupName:(const char *)groupName;
- (BOOL)isMatched;
- (void)setMatched:(BOOL)matched;
- (BOOL)isSource;
- (void)setSource:(BOOL)source;
- (void)addEffect:(CARemoteEffect *)effect;
- (void)removeEffect:(CARemoteEffect *)effect;
- (size_t)effectCount;
- (CARemoteEffect *)effectAtIndex:(size_t)idx;
@end

/* 20. CARemoteExternalEffect */
@interface CARemoteExternalEffect : CARemoteEffect {
    char _externalIdentifier[64];
    int _priority;
    double _duration;
    BOOL _replacesContent;
}
+ (CARemoteExternalEffect *)externalEffectWithIdentifier:(const char *)identifier;
- (const char *)externalIdentifier;
- (void)setExternalIdentifier:(const char *)identifier;
- (int)priority;
- (void)setPriority:(int)priority;
- (double)duration;
- (void)setDuration:(double)duration;
- (BOOL)replacesContent;
- (void)setReplacesContent:(BOOL)replaces;
@end

/* 21. CARemotePropertyEffect */
#define QC_REMOTE_PROP_MAX_STATES 16
@interface CARemotePropertyEffect : CARemoteEffect {
    char _keyPath[128];
    char _states[QC_REMOTE_PROP_MAX_STATES][64];
    double _values[QC_REMOTE_PROP_MAX_STATES];
    size_t _stateCount;
}
+ (CARemotePropertyEffect *)effectWithKeyPath:(const char *)keyPath;
- (const char *)keyPath;
- (void)setKeyPath:(const char *)keyPath;
- (void)setScalarValue:(double)value forState:(const char *)state;
- (double)scalarValueForState:(const char *)state;
- (BOOL)hasValueForState:(const char *)state;
- (size_t)stateCount;
@end

#endif /* QUARTZCORE_OBJC_H */
