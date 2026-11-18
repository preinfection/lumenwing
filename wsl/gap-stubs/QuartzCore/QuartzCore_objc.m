#define _POSIX_C_SOURCE 200809L

#include "QuartzCore_objc.h"

#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static uint64_t g_next_layer_render_id = 1000;
static uint64_t g_next_batch_id = 1;
static uint64_t g_next_effect_id = 1;
static pthread_mutex_t g_objc_singleton_lock = PTHREAD_MUTEX_INITIALIZER;

static void qc_copy_str(char *dst, size_t cap, const char *src) {
    if (!dst || cap == 0) return;
    if (!src) {
        dst[0] = '\0';
        return;
    }
    snprintf(dst, cap, "%s", src);
}

/* ============================================================================
 * Base Classes: QCObject, QCLayer, QCAnimation
 * ============================================================================ */

@implementation QCObject

+ (id)alloc {
    return class_createInstance(self, 0);
}

+ (id)new {
    return [[self alloc] init];
}

- (id)init {
    _retainCount = 1;
    return self;
}

- (id)retain {
    __atomic_add_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST);
    return self;
}

- (oneway void)release {
    int rem = __atomic_sub_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST);
    if (rem <= 0) {
        [self dealloc];
    }
}

- (id)autorelease {
    return self;
}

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

- (BOOL)respondsToSelector:(SEL)aSelector {
    if (!aSelector) return NO;
    return class_respondsToSelector(object_getClass(self), aSelector);
}

- (id)performSelector:(SEL)aSelector {
    if (!aSelector) return nil;
    IMP imp = objc_msg_lookup(self, aSelector);
    if (!imp) return nil;
    return ((id (*)(id, SEL))imp)(self, aSelector);
}

- (id)performSelector:(SEL)aSelector withObject:(id)anObject {
    if (!aSelector) return nil;
    IMP imp = objc_msg_lookup(self, aSelector);
    if (!imp) return nil;
    return ((id (*)(id, SEL, id))imp)(self, aSelector, anObject);
}

- (const char *)classNameCString {
    return object_getClassName(self);
}

@end

@implementation QCLayer

+ (id)layer {
    return [[self alloc] init];
}

- (id)init {
    self = [super init];
    if (self) {
        _bounds = (QCRect){{0.0, 0.0}, {0.0, 0.0}};
        _position = (QCPoint){0.0, 0.0};
        _anchorPoint = (QCPoint){0.5, 0.5};
        _zPosition = 0.0;
        _opacity = 1.0f;
        _cornerRadius = 0.0;
        qc_copy_str(_cornerCurve, sizeof(_cornerCurve), kCACornerCurveCircular);
        _contentsScale = 1.0;
        _hidden = NO;
        _opaque = NO;
        _masksToBounds = NO;
        _delegate = nil;
        _name[0] = '\0';
        _renderId = __atomic_fetch_add(&g_next_layer_render_id, 1, __ATOMIC_SEQ_CST);
        _superlayer = nil;
        _sublayers = NULL;
        _sublayerCount = 0;
        _sublayerCap = 0;
    }
    return self;
}

- (void)dealloc {
    for (size_t i = 0; i < _sublayerCount; ++i) {
        if (_sublayers[i]) {
            _sublayers[i]->_superlayer = nil;
            [_sublayers[i] release];
        }
    }
    free(_sublayers);
    _sublayers = NULL;
    [super dealloc];
}

- (QCRect)bounds { return _bounds; }
- (void)setBounds:(QCRect)bounds { _bounds = bounds; }

- (QCRect)frame {
    QCRect f;
    f.size = _bounds.size;
    f.origin.x = _position.x - _anchorPoint.x * _bounds.size.width;
    f.origin.y = _position.y - _anchorPoint.y * _bounds.size.height;
    return f;
}

- (void)setFrame:(QCRect)frame {
    _bounds.size = frame.size;
    _position.x = frame.origin.x + _anchorPoint.x * frame.size.width;
    _position.y = frame.origin.y + _anchorPoint.y * frame.size.height;
}

- (QCPoint)position { return _position; }
- (void)setPosition:(QCPoint)position { _position = position; }
- (QCPoint)anchorPoint { return _anchorPoint; }
- (void)setAnchorPoint:(QCPoint)anchorPoint { _anchorPoint = anchorPoint; }
- (double)zPosition { return _zPosition; }
- (void)setZPosition:(double)zPosition { _zPosition = zPosition; }

- (float)opacity { return _opacity; }
- (void)setOpacity:(float)opacity {
    if (opacity < 0.0f) opacity = 0.0f;
    if (opacity > 1.0f) opacity = 1.0f;
    _opacity = opacity;
}

- (double)cornerRadius { return _cornerRadius; }
- (void)setCornerRadius:(double)radius { _cornerRadius = radius >= 0.0 ? radius : 0.0; }
- (const char *)cornerCurve { return _cornerCurve; }
- (void)setCornerCurve:(const char *)curve { qc_copy_str(_cornerCurve, sizeof(_cornerCurve), curve); }
- (double)contentsScale { return _contentsScale; }
- (void)setContentsScale:(double)scale { _contentsScale = scale > 0.0 ? scale : 1.0; }
- (BOOL)isHidden { return _hidden; }
- (void)setHidden:(BOOL)hidden { _hidden = hidden; }
- (BOOL)isOpaque { return _opaque; }
- (void)setOpaque:(BOOL)opaque { _opaque = opaque; }
- (BOOL)masksToBounds { return _masksToBounds; }
- (void)setMasksToBounds:(BOOL)masks { _masksToBounds = masks; }
- (id)delegate { return _delegate; }
- (void)setDelegate:(id)delegate { _delegate = delegate; }
- (const char *)name { return _name; }
- (void)setName:(const char *)name { qc_copy_str(_name, sizeof(_name), name); }
- (uint64_t)renderId { return _renderId; }
- (QCLayer *)superlayer { return _superlayer; }

- (void)addSublayer:(QCLayer *)sublayer {
    if (!sublayer || sublayer == self) return;
    if (sublayer->_superlayer == self) return;
    if (sublayer->_superlayer) {
        [sublayer removeFromSuperlayer];
    }
    if (_sublayerCount == _sublayerCap) {
        size_t newCap = _sublayerCap ? _sublayerCap * 2 : 4;
        QCLayer **grown = (QCLayer **)realloc(_sublayers, newCap * sizeof(QCLayer *));
        if (!grown) return;
        _sublayers = grown;
        _sublayerCap = newCap;
    }
    [sublayer retain];
    sublayer->_superlayer = self;
    _sublayers[_sublayerCount++] = sublayer;
}

- (void)removeFromSuperlayer {
    QCLayer *parent = _superlayer;
    if (!parent) return;
    for (size_t i = 0; i < parent->_sublayerCount; ++i) {
        if (parent->_sublayers[i] == self) {
            for (size_t j = i + 1; j < parent->_sublayerCount; ++j) {
                parent->_sublayers[j - 1] = parent->_sublayers[j];
            }
            parent->_sublayerCount--;
            _superlayer = nil;
            [self release];
            return;
        }
    }
}

- (size_t)sublayerCount { return _sublayerCount; }

- (QCLayer *)sublayerAtIndex:(size_t)index {
    if (index >= _sublayerCount) return nil;
    return _sublayers[index];
}

- (BOOL)containsPoint:(QCPoint)pt {
    return (pt.x >= _bounds.origin.x &&
            pt.y >= _bounds.origin.y &&
            pt.x <= _bounds.origin.x + _bounds.size.width &&
            pt.y <= _bounds.origin.y + _bounds.size.height) ? YES : NO;
}

- (QCLayer *)hitTest:(QCPoint)pt {
    if (_hidden || _opacity <= 0.001f) return nil;
    QCRect f = [self frame];
    QCPoint localPt = {pt.x - f.origin.x + _bounds.origin.x,
                       pt.y - f.origin.y + _bounds.origin.y};
    if (_masksToBounds && ![self containsPoint:localPt]) {
        return nil;
    }
    for (size_t i = _sublayerCount; i > 0; --i) {
        QCLayer *hit = [_sublayers[i - 1] hitTest:localPt];
        if (hit) return hit;
    }
    return [self containsPoint:localPt] ? self : nil;
}

@end

@implementation QCAnimation

+ (id)animation {
    return [[self alloc] init];
}

+ (id)animationWithKeyPath:(const char *)keyPath {
    QCAnimation *anim = [[self alloc] init];
    if (anim) {
        [anim setKeyPath:keyPath];
    }
    return anim;
}

- (id)init {
    self = [super init];
    if (self) {
        _keyPath[0] = '\0';
        _duration = 0.0;
        _beginTime = 0.0;
        _speed = 1.0f;
        _timeOffset = 0.0;
        _repeatCount = 0.0f;
        _autoreverses = NO;
        _removedOnCompletion = YES;
        qc_copy_str(_fillMode, sizeof(_fillMode), "removed");
        _fromScalar = 0.0;
        _toScalar = 1.0;
        _byScalar = 0.0;
    }
    return self;
}

- (const char *)keyPath { return _keyPath; }
- (void)setKeyPath:(const char *)keyPath { qc_copy_str(_keyPath, sizeof(_keyPath), keyPath); }
- (double)duration { return _duration; }
- (void)setDuration:(double)duration { _duration = duration >= 0.0 ? duration : 0.0; }
- (double)beginTime { return _beginTime; }
- (void)setBeginTime:(double)beginTime { _beginTime = beginTime; }
- (float)speed { return _speed; }
- (void)setSpeed:(float)speed { _speed = speed; }
- (double)timeOffset { return _timeOffset; }
- (void)setTimeOffset:(double)timeOffset { _timeOffset = timeOffset; }
- (float)repeatCount { return _repeatCount; }
- (void)setRepeatCount:(float)repeatCount { _repeatCount = repeatCount; }
- (BOOL)autoreverses { return _autoreverses; }
- (void)setAutoreverses:(BOOL)autoreverses { _autoreverses = autoreverses; }
- (BOOL)isRemovedOnCompletion { return _removedOnCompletion; }
- (void)setRemovedOnCompletion:(BOOL)removed { _removedOnCompletion = removed; }
- (const char *)fillMode { return _fillMode; }
- (void)setFillMode:(const char *)fillMode { qc_copy_str(_fillMode, sizeof(_fillMode), fillMode); }
- (double)fromScalar { return _fromScalar; }
- (void)setFromScalar:(double)val { _fromScalar = val; }
- (double)toScalar { return _toScalar; }
- (void)setToScalar:(double)val { _toScalar = val; }
- (double)byScalar { return _byScalar; }
- (void)setByScalar:(double)val { _byScalar = val; }

@end

/* ============================================================================
 * 1. CASpringAnimation
 * ============================================================================ */

@implementation CASpringAnimation

- (id)init {
    self = [super init];
    if (self) {
        _mass = 1.0;
        _stiffness = 100.0;
        _damping = 10.0;
        _initialVelocity = 0.0;
        _allowsOverdamping = NO;
        _perceptualDuration = 0.0;
        _bounce = 0.0;
    }
    return self;
}

- (id)initWithPerceptualDuration:(double)perceptualDuration bounce:(double)bounce {
    self = [self init];
    if (self) {
        if (perceptualDuration <= 0.001) perceptualDuration = 0.5;
        if (bounce < -0.99) bounce = -0.99;
        if (bounce > 0.99) bounce = 0.99;
        _perceptualDuration = perceptualDuration;
        _bounce = bounce;
        _mass = 1.0;
        double omega = (2.0 * M_PI) / perceptualDuration;
        _stiffness = omega * omega;
        if (bounce >= 0.0) {
            _damping = (4.0 * M_PI * (1.0 - bounce)) / perceptualDuration;
        } else {
            _allowsOverdamping = YES;
            _damping = (4.0 * M_PI) / (perceptualDuration * (1.0 + bounce));
        }
        _duration = [self settlingDuration];
    }
    return self;
}

- (double)mass { return _mass; }
- (void)setMass:(double)mass { _mass = mass > 1e-6 ? mass : 1e-6; }
- (double)stiffness { return _stiffness; }
- (void)setStiffness:(double)stiffness { _stiffness = stiffness > 1e-6 ? stiffness : 1e-6; }
- (double)damping { return _damping; }
- (void)setDamping:(double)damping { _damping = damping >= 0.0 ? damping : 0.0; }
- (double)initialVelocity { return _initialVelocity; }
- (void)setInitialVelocity:(double)velocity { _initialVelocity = velocity; }
- (BOOL)allowsOverdamping { return _allowsOverdamping; }
- (void)setAllowsOverdamping:(BOOL)allows { _allowsOverdamping = allows; }
- (double)perceptualDuration { return _perceptualDuration; }
- (double)bounce { return _bounce; }

- (double)settlingDuration {
    if (_damping <= 1e-9) return 1000.0;
    double omega0 = sqrt(_stiffness / _mass);
    double zeta = _damping / (2.0 * sqrt(_stiffness * _mass));
    if (!_allowsOverdamping && zeta > 1.0) zeta = 1.0;

    const double eps = 0.001;
    if (zeta < 1.0 - 1e-6) {
        double omegaD = omega0 * sqrt(1.0 - zeta * zeta);
        double b = (_initialVelocity - zeta * omega0) / omegaD;
        double amp = sqrt(1.0 + b * b);
        if (amp < eps) return 0.0;
        return log(amp / eps) / (zeta * omega0);
    } else if (zeta <= 1.0 + 1e-6) {
        double b = fabs(_initialVelocity - omega0);
        double lo = 0.0;
        double hi = (log(1.0 / eps) + 8.0 + b) / omega0;
        for (int i = 0; i < 32; ++i) {
            double mid = 0.5 * (lo + hi);
            double env = (1.0 + b * mid) * exp(-omega0 * mid);
            if (env > eps) lo = mid;
            else hi = mid;
        }
        return hi;
    } else {
        double s = omega0 * sqrt(zeta * zeta - 1.0);
        double r1 = -zeta * omega0 + s;
        double r2 = -zeta * omega0 - s;
        double c1 = (_initialVelocity + r2) / (2.0 * s);
        double c2 = -1.0 - c1;
        double amp = fabs(c1) + fabs(c2);
        if (amp < 1.0) amp = 1.0;
        return log(amp / eps) / fabs(r1);
    }
}

- (double)solveForInput:(double)timeFraction {
    if (timeFraction <= 0.0) return 0.0;
    double totalDur = (_duration > 0.0) ? _duration : [self settlingDuration];
    double t = timeFraction * totalDur;
    double omega0 = sqrt(_stiffness / _mass);
    double zeta = _damping / (2.0 * sqrt(_stiffness * _mass));
    if (!_allowsOverdamping && zeta > 1.0) zeta = 1.0;

    if (zeta < 1.0 - 1e-6) {
        double omegaD = omega0 * sqrt(1.0 - zeta * zeta);
        double b = (_initialVelocity - zeta * omega0) / omegaD;
        return 1.0 + exp(-zeta * omega0 * t) * (-cos(omegaD * t) + b * sin(omegaD * t));
    } else if (zeta <= 1.0 + 1e-6) {
        double b = _initialVelocity - omega0;
        return 1.0 + exp(-omega0 * t) * (-1.0 + b * t);
    } else {
        double s = omega0 * sqrt(zeta * zeta - 1.0);
        double r1 = -zeta * omega0 + s;
        double r2 = -zeta * omega0 - s;
        double c1 = (_initialVelocity + r2) / (2.0 * s);
        double c2 = -1.0 - c1;
        return 1.0 + c1 * exp(r1 * t) + c2 * exp(r2 * t);
    }
}

@end

/* ============================================================================
 * 2. CAKeyframeAnimation
 * ============================================================================ */

@implementation CAKeyframeAnimation

- (id)init {
    self = [super init];
    if (self) {
        _values = NULL;
        _valueCount = 0;
        _keyTimes = NULL;
        _keyTimeCount = 0;
        _tensions = NULL;
        _tensionCount = 0;
        qc_copy_str(_calculationMode, sizeof(_calculationMode), "linear");
        _rotationMode[0] = '\0';
    }
    return self;
}

- (void)dealloc {
    free(_values);
    free(_keyTimes);
    free(_tensions);
    [super dealloc];
}

- (const char *)calculationMode { return _calculationMode; }
- (void)setCalculationMode:(const char *)mode { qc_copy_str(_calculationMode, sizeof(_calculationMode), mode); }
- (const char *)rotationMode { return _rotationMode; }
- (void)setRotationMode:(const char *)mode { qc_copy_str(_rotationMode, sizeof(_rotationMode), mode); }

- (void)setScalarValues:(const double *)values count:(size_t)count {
    free(_values);
    _values = NULL;
    _valueCount = 0;
    if (!values || count == 0) return;
    _values = (double *)malloc(count * sizeof(double));
    if (_values) {
        memcpy(_values, values, count * sizeof(double));
        _valueCount = count;
    }
}

- (size_t)scalarValueCount { return _valueCount; }
- (double)scalarValueAtIndex:(size_t)idx {
    return (idx < _valueCount) ? _values[idx] : 0.0;
}

- (void)setKeyTimeValues:(const double *)times count:(size_t)count {
    free(_keyTimes);
    _keyTimes = NULL;
    _keyTimeCount = 0;
    if (!times || count == 0) return;
    _keyTimes = (double *)malloc(count * sizeof(double));
    if (_keyTimes) {
        memcpy(_keyTimes, times, count * sizeof(double));
        _keyTimeCount = count;
    }
}

- (size_t)keyTimeCount { return _keyTimeCount; }
- (double)keyTimeAtIndex:(size_t)idx {
    return (idx < _keyTimeCount) ? _keyTimes[idx] : 0.0;
}

- (void)setTensionValues:(const double *)tensions count:(size_t)count {
    free(_tensions);
    _tensions = NULL;
    _tensionCount = 0;
    if (!tensions || count == 0) return;
    _tensions = (double *)malloc(count * sizeof(double));
    if (_tensions) {
        memcpy(_tensions, tensions, count * sizeof(double));
        _tensionCount = count;
    }
}

- (size_t)tensionValueCount { return _tensionCount; }

- (double)evaluateAtProgress:(double)progress {
    if (_valueCount == 0) return 0.0;
    if (_valueCount == 1) return _values[0];
    if (progress <= 0.0) return _values[0];
    if (progress >= 1.0) return _values[_valueCount - 1];

    bool customTimes = (_keyTimeCount == _valueCount);
    size_t seg = 0;
    double t0 = 0.0, t1 = 1.0;

    for (size_t i = 0; i + 1 < _valueCount; ++i) {
        double a = customTimes ? _keyTimes[i] : (double)i / (double)(_valueCount - 1);
        double b = customTimes ? _keyTimes[i + 1] : (double)(i + 1) / (double)(_valueCount - 1);
        if (progress <= b || i + 2 == _valueCount) {
            seg = i;
            t0 = a;
            t1 = b;
            break;
        }
    }

    if (progress <= t0) return _values[seg];
    double u = (t1 - t0 > 1e-12) ? (progress - t0) / (t1 - t0) : 0.0;
    if (u < 0.0) u = 0.0;
    if (u > 1.0) u = 1.0;

    if (strcmp(_calculationMode, "discrete") == 0) {
        return (u >= 1.0) ? _values[seg + 1] : _values[seg];
    }
    if (strcmp(_calculationMode, "cubic") == 0 || strcmp(_calculationMode, "cubicPaced") == 0) {
        double vPrev = (seg > 0) ? _values[seg - 1] : _values[0];
        double v0 = _values[seg];
        double v1 = _values[seg + 1];
        double vNext = (seg + 2 < _valueCount) ? _values[seg + 2] : _values[_valueCount - 1];
        double tau0 = (seg < _tensionCount) ? _tensions[seg] : 0.0;
        double tau1 = (seg + 1 < _tensionCount) ? _tensions[seg + 1] : 0.0;
        double m0 = 0.5 * (1.0 - tau0) * (v1 - vPrev);
        double m1 = 0.5 * (1.0 - tau1) * (vNext - v0);
        double u2 = u * u;
        double u3 = u2 * u;
        double h00 = 2.0 * u3 - 3.0 * u2 + 1.0;
        double h10 = u3 - 2.0 * u2 + u;
        double h01 = -2.0 * u3 + 3.0 * u2;
        double h11 = u3 - u2;
        return h00 * v0 + h10 * m0 + h01 * v1 + h11 * m1;
    }
    return _values[seg] + u * (_values[seg + 1] - _values[seg]);
}

@end

/* ============================================================================
 * 3. CAFilter
 * ============================================================================ */

static const char * const g_filter_types[] = {
    "gaussianBlur", "variableBlur", "colorMonochrome", "colorMatrix",
    "colorSaturate", "colorContrast", "colorInvert", "colorAdd",
    "colorSubtract", "luminanceToAlpha", "luminanceMap", "luminanceCurveMap",
    "curves", "alphaThreshold", "multiplyColor", "plusD", "plusL",
    "screenBlendMode", "vibrantColorMatrix"
};

@implementation CAFilter

+ (id)filterWithType:(const char *)type {
    return [[self alloc] initWithType:type];
}

+ (id)filterWithName:(const char *)name {
    return [[self alloc] initWithType:name];
}

+ (size_t)filterTypeCount {
    return sizeof(g_filter_types) / sizeof(g_filter_types[0]);
}

+ (const char *)filterTypeAtIndex:(size_t)idx {
    size_t n = [self filterTypeCount];
    return (idx < n) ? g_filter_types[idx] : NULL;
}

- (id)initWithType:(const char *)type {
    self = [super init];
    if (self) {
        qc_copy_str(_type, sizeof(_type), type ? type : "gaussianBlur");
        qc_copy_str(_name, sizeof(_name), _type);
        _enabled = YES;
        _cachesInputImage = NO;
        memset(_used, 0, sizeof(_used));
        memset(_objVals, 0, sizeof(_objVals));
        memset(_numVals, 0, sizeof(_numVals));
        [self setDefaults];
    }
    return self;
}

- (void)dealloc {
    for (size_t i = 0; i < QC_FILTER_MAX_KV; ++i) {
        if (_used[i] && _objVals[i]) {
            [_objVals[i] release];
        }
    }
    [super dealloc];
}

- (const char *)type { return _type; }
- (const char *)name { return _name; }
- (void)setName:(const char *)name { qc_copy_str(_name, sizeof(_name), name); }
- (BOOL)isEnabled { return _enabled; }
- (void)setEnabled:(BOOL)enabled { _enabled = enabled; }
- (BOOL)cachesInputImage { return _cachesInputImage; }
- (void)setCachesInputImage:(BOOL)caches { _cachesInputImage = caches; }

static int qc_filter_slot(CAFilter *f, const char *key, bool create) {
    if (!key || !*key) return -1;
    int freeIdx = -1;
    for (int i = 0; i < QC_FILTER_MAX_KV; ++i) {
        if (f->_used[i] && strcmp(f->_keys[i], key) == 0) return i;
        if (!f->_used[i] && freeIdx < 0) freeIdx = i;
    }
    if (create && freeIdx >= 0) {
        f->_used[freeIdx] = YES;
        qc_copy_str(f->_keys[freeIdx], sizeof(f->_keys[freeIdx]), key);
        f->_objVals[freeIdx] = nil;
        f->_numVals[freeIdx] = 0.0;
        return freeIdx;
    }
    return -1;
}

- (void)setValue:(id)val forKey:(const char *)key {
    int slot = qc_filter_slot(self, key, true);
    if (slot < 0) return;
    if (val) [val retain];
    if (_objVals[slot]) [_objVals[slot] release];
    _objVals[slot] = val;
}

- (id)valueForKey:(const char *)key {
    int slot = qc_filter_slot(self, key, false);
    return (slot >= 0) ? _objVals[slot] : nil;
}

- (void)setDoubleValue:(double)val forKey:(const char *)key {
    int slot = qc_filter_slot(self, key, true);
    if (slot >= 0) _numVals[slot] = val;
}

- (double)doubleValueForKey:(const char *)key {
    int slot = qc_filter_slot(self, key, false);
    return (slot >= 0) ? _numVals[slot] : 0.0;
}

- (void)setDefaults {
    if (strcmp(_type, "gaussianBlur") == 0 || strcmp(_type, "variableBlur") == 0) {
        [self setDoubleValue:10.0 forKey:kCAFilterInputRadius];
        [self setDoubleValue:0.0 forKey:kCAFilterInputHardEdges];
        [self setDoubleValue:1.0 forKey:kCAFilterInputNormalizeEdges];
    } else if (strcmp(_type, "colorSaturate") == 0 || strcmp(_type, "colorContrast") == 0) {
        [self setDoubleValue:1.0 forKey:kCAFilterInputAmount];
    } else if (strcmp(_type, "alphaThreshold") == 0) {
        [self setDoubleValue:0.5 forKey:kCAFilterInputAmount];
    }
}

@end

/* ============================================================================
 * 4. CADisplay
 * ============================================================================ */

static CADisplay *g_main_display = nil;
static CADisplay *g_tvout_display = nil;

@implementation CADisplay

+ (CADisplay *)mainDisplay {
    pthread_mutex_lock(&g_objc_singleton_lock);
    if (!g_main_display) {
        QCRect b = {{0.0, 0.0}, {2560.0, 1440.0}};
        g_main_display = [[CADisplay alloc] initWithName:"LCD" displayId:1U bounds:b refreshRate:120.0];
    }
    CADisplay *d = g_main_display;
    pthread_mutex_unlock(&g_objc_singleton_lock);
    return d;
}

+ (CADisplay *)TVOutDisplay {
    pthread_mutex_lock(&g_objc_singleton_lock);
    if (!g_tvout_display) {
        QCRect b = {{0.0, 0.0}, {1920.0, 1080.0}};
        g_tvout_display = [[CADisplay alloc] initWithName:"TVOut" displayId:2U bounds:b refreshRate:60.0];
        [g_tvout_display setExternal:YES];
    }
    CADisplay *d = g_tvout_display;
    pthread_mutex_unlock(&g_objc_singleton_lock);
    return d;
}

+ (size_t)displayCount {
    (void)[self mainDisplay];
    return g_tvout_display ? 2U : 1U;
}

+ (CADisplay *)displayAtIndex:(size_t)idx {
    if (idx == 0) return [self mainDisplay];
    if (idx == 1 && g_tvout_display) return g_tvout_display;
    return nil;
}

- (id)initWithName:(const char *)name displayId:(uint32_t)displayId bounds:(QCRect)bounds refreshRate:(double)hz {
    self = [super init];
    if (self) {
        qc_copy_str(_name, sizeof(_name), name ? name : "Display");
        snprintf(_deviceName, sizeof(_deviceName), "CoreAnimation-%s-%u", _name, displayId);
        _displayId = displayId;
        _seed = 1U;
        _tag = 0;
        _bounds = bounds;
        _safeBounds = bounds;
        _refreshRate = hz > 0.0 ? hz : 60.0;
        _heartbeatRate = _refreshRate;
        _overscanAmount = 0.0;
        _overscanned = NO;
        _cloned = NO;
        _cloningSupported = YES;
        _external = NO;
        _supported = YES;
        _allowsVirtualModes = YES;
        qc_copy_str(_colorMode, sizeof(_colorMode), "sRGB");
    }
    return self;
}

- (const char *)name { return _name; }
- (const char *)deviceName { return _deviceName; }
- (uint32_t)displayId { return _displayId; }
- (uint32_t)seed { return _seed; }
- (int32_t)tag { return _tag; }
- (void)setTag:(int32_t)tag { _tag = tag; }
- (QCRect)bounds { return _bounds; }
- (QCRect)frame { return _bounds; }
- (QCRect)safeBounds { return _safeBounds; }
- (double)refreshRate { return _refreshRate; }
- (void)setRefreshRate:(double)hz { if (hz > 0.0) { _refreshRate = hz; _heartbeatRate = hz; } }
- (double)minimumRefreshDuration { return _refreshRate > 0.0 ? (1.0 / _refreshRate) : (1.0 / 60.0); }
- (double)heartbeatRate { return _heartbeatRate; }
- (double)overscanAmount { return _overscanAmount; }
- (void)setOverscanAmount:(double)amount {
    _overscanAmount = amount;
    _overscanned = (amount > 0.0) ? YES : NO;
}
- (BOOL)isOverscanned { return _overscanned; }
- (BOOL)isCloned { return _cloned; }
- (BOOL)isCloningSupported { return _cloningSupported; }
- (BOOL)isExternal { return _external; }
- (void)setExternal:(BOOL)ext { _external = ext; }
- (BOOL)isSupported { return _supported; }
- (BOOL)allowsVirtualModes { return _allowsVirtualModes; }
- (void)setAllowsVirtualModes:(BOOL)allows { _allowsVirtualModes = allows; }
- (const char *)colorMode { return _colorMode; }
- (void)setColorMode:(const char *)mode { qc_copy_str(_colorMode, sizeof(_colorMode), mode); }
- (void)update { _seed++; }

@end

/* ============================================================================
 * 5. CADisplayLink
 * ============================================================================ */

@implementation CADisplayLink

+ (CADisplayLink *)displayLinkWithTarget:(id)target selector:(SEL)sel {
    return [[self alloc] initWithTarget:target selector:sel];
}

- (id)initWithTarget:(id)target selector:(SEL)sel {
    self = [super init];
    if (self) {
        _target = target;
        _selector = sel;
        _timestamp = 0.0;
        _duration = 1.0 / 60.0;
        _targetTimestamp = _duration;
        _paused = NO;
        _invalidated = NO;
        _frameInterval = 1;
        _preferredFPS = 60;
        _preferredRange = CAFrameRateRangeMake(60.0f, 120.0f, 60.0f);
        _userInfo = nil;
        _modeCount = 0;
    }
    return self;
}

- (id)target { return _target; }
- (SEL)selector { return _selector; }
- (double)timestamp { return _timestamp; }
- (double)duration { return _duration; }
- (double)targetTimestamp { return _targetTimestamp; }
- (BOOL)isPaused { return _paused; }
- (void)setPaused:(BOOL)paused { _paused = paused; }
- (BOOL)isInvalidated { return _invalidated; }

- (int)frameInterval { return _frameInterval; }
- (void)setFrameInterval:(int)interval {
    _frameInterval = interval > 0 ? interval : 1;
}

- (int)preferredFramesPerSecond { return _preferredFPS; }
- (void)setPreferredFramesPerSecond:(int)fps {
    _preferredFPS = fps >= 0 ? fps : 0;
    if (_preferredFPS > 0) {
        _duration = 1.0 / (double)_preferredFPS;
        _preferredRange = CAFrameRateRangeMake((float)_preferredFPS, (float)_preferredFPS, (float)_preferredFPS);
    }
}

- (CAFrameRateRange)preferredFrameRateRange { return _preferredRange; }
- (void)setPreferredFrameRateRange:(CAFrameRateRange)range {
    _preferredRange = range;
    float hz = range.preferred > 0.0f ? range.preferred : (range.maximum > 0.0f ? range.maximum : 60.0f);
    _duration = 1.0 / (double)hz;
}

- (id)userInfo { return _userInfo; }
- (void)setUserInfo:(id)info { _userInfo = info; }

- (void)addToRunLoop:(id)runloop forMode:(const char *)mode {
    (void)runloop;
    if (_invalidated || !mode || !*mode) return;
    if ([self isRegisteredInMode:mode]) return;
    if (_modeCount < QC_DISPLAYLINK_MAX_MODES) {
        qc_copy_str(_modes[_modeCount++], sizeof(_modes[0]), mode);
    }
}

- (void)removeFromRunLoop:(id)runloop forMode:(const char *)mode {
    (void)runloop;
    if (!mode) return;
    for (size_t i = 0; i < _modeCount; ++i) {
        if (strcmp(_modes[i], mode) == 0) {
            for (size_t j = i + 1; j < _modeCount; ++j) {
                qc_copy_str(_modes[j - 1], sizeof(_modes[0]), _modes[j]);
            }
            _modeCount--;
            return;
        }
    }
}

- (BOOL)isRegisteredInMode:(const char *)mode {
    if (!mode) return NO;
    for (size_t i = 0; i < _modeCount; ++i) {
        if (strcmp(_modes[i], mode) == 0) return YES;
    }
    return NO;
}

- (void)invalidate {
    _invalidated = YES;
    _paused = YES;
    _modeCount = 0;
    _target = nil;
}

- (void)stepWithTimestamp:(double)ts {
    if (_invalidated || _paused) return;
    _timestamp = ts;
    _targetTimestamp = ts + _duration * (double)_frameInterval;
    if (_target && _selector) {
        IMP imp = objc_msg_lookup(_target, _selector);
        if (imp) {
            ((void (*)(id, SEL, id))imp)(_target, _selector, self);
        }
    }
}

@end

/* ============================================================================
 * 6. CABackdropLayer
 * ============================================================================ */

@implementation CABackdropLayer

- (id)init {
    self = [super init];
    if (self) {
        _enabled = YES;
        _groupName[0] = '\0';
        qc_copy_str(_groupNamespace, sizeof(_groupNamespace), "owningContext");
        _scale = 1.0;
        _backdropRect = (QCRect){{0.0, 0.0}, {0.0, 0.0}};
        _marginWidth = 0.0;
        _zoom = 0.0;
        _usesGlobalGroupNamespace = NO;
        _capturesOnly = NO;
        _allowsInPlaceFiltering = YES;
        _ignoresOffscreenGroups = NO;
    }
    return self;
}

- (BOOL)isEnabled { return _enabled; }
- (void)setEnabled:(BOOL)enabled { _enabled = enabled; }
- (const char *)groupName { return _groupName; }
- (void)setGroupName:(const char *)name { qc_copy_str(_groupName, sizeof(_groupName), name); }
- (const char *)groupNamespace { return _groupNamespace; }
- (void)setGroupNamespace:(const char *)ns { qc_copy_str(_groupNamespace, sizeof(_groupNamespace), ns); }
- (double)scale { return _scale; }
- (void)setScale:(double)scale { _scale = scale > 0.0 ? scale : 1.0; }
- (QCRect)backdropRect { return _backdropRect; }
- (void)setBackdropRect:(QCRect)rect { _backdropRect = rect; }
- (double)marginWidth { return _marginWidth; }
- (void)setMarginWidth:(double)width { _marginWidth = width >= 0.0 ? width : 0.0; }
- (double)zoom { return _zoom; }
- (void)setZoom:(double)zoom { _zoom = zoom; }
- (BOOL)usesGlobalGroupNamespace { return _usesGlobalGroupNamespace; }
- (void)setUsesGlobalGroupNamespace:(BOOL)uses { _usesGlobalGroupNamespace = uses; }
- (BOOL)capturesOnly { return _capturesOnly; }
- (void)setCapturesOnly:(BOOL)captures { _capturesOnly = captures; }
- (BOOL)allowsInPlaceFiltering { return _allowsInPlaceFiltering; }
- (void)setAllowsInPlaceFiltering:(BOOL)allows { _allowsInPlaceFiltering = allows; }
- (BOOL)ignoresOffscreenGroups { return _ignoresOffscreenGroups; }
- (void)setIgnoresOffscreenGroups:(BOOL)ignores { _ignoresOffscreenGroups = ignores; }

@end

/* ============================================================================
 * 7. CAPortalLayer
 * ============================================================================ */

@implementation CAPortalLayer

- (id)init {
    self = [super init];
    if (self) {
        _sourceLayer = nil;
        _sourceLayerRenderId = 0;
        _sourceContextId = 0;
        _hidesSourceLayer = NO;
        _matchesOpacity = NO;
        _matchesPosition = NO;
        _matchesTransform = NO;
        _allowsBackdropGroups = NO;
    }
    return self;
}

- (QCLayer *)sourceLayer { return _sourceLayer; }
- (void)setSourceLayer:(QCLayer *)layer {
    _sourceLayer = layer;
    _sourceLayerRenderId = layer ? [layer renderId] : 0;
}
- (uint64_t)sourceLayerRenderId { return _sourceLayerRenderId; }
- (void)setSourceLayerRenderId:(uint64_t)renderId { _sourceLayerRenderId = renderId; }
- (uint32_t)sourceContextId { return _sourceContextId; }
- (void)setSourceContextId:(uint32_t)contextId { _sourceContextId = contextId; }
- (BOOL)hidesSourceLayer { return _hidesSourceLayer; }
- (void)setHidesSourceLayer:(BOOL)hides { _hidesSourceLayer = hides; }
- (BOOL)matchesOpacity { return _matchesOpacity; }
- (void)setMatchesOpacity:(BOOL)matches { _matchesOpacity = matches; }
- (BOOL)matchesPosition { return _matchesPosition; }
- (void)setMatchesPosition:(BOOL)matches { _matchesPosition = matches; }
- (BOOL)matchesTransform { return _matchesTransform; }
- (void)setMatchesTransform:(BOOL)matches { _matchesTransform = matches; }
- (BOOL)allowsBackdropGroups { return _allowsBackdropGroups; }
- (void)setAllowsBackdropGroups:(BOOL)allows { _allowsBackdropGroups = allows; }

@end

/* ============================================================================
 * 8. CATextLayer
 * ============================================================================ */

@implementation CATextLayer

- (id)init {
    self = [super init];
    if (self) {
        _text = NULL;
        qc_copy_str(_fontName, sizeof(_fontName), "Helvetica");
        _fontSize = 36.0;
        _fgRGBA[0] = 1.0f;
        _fgRGBA[1] = 1.0f;
        _fgRGBA[2] = 1.0f;
        _fgRGBA[3] = 1.0f;
        _wrapped = NO;
        qc_copy_str(_truncationMode, sizeof(_truncationMode), "none");
        qc_copy_str(_alignmentMode, sizeof(_alignmentMode), "natural");
        _allowsFontSubpixelQuantization = NO;
    }
    return self;
}

- (void)dealloc {
    free(_text);
    [super dealloc];
}

- (const char *)string { return _text ? _text : ""; }
- (void)setString:(const char *)str {
    free(_text);
    _text = str ? strdup(str) : NULL;
}
- (const char *)fontName { return _fontName; }
- (void)setFontName:(const char *)fontName { qc_copy_str(_fontName, sizeof(_fontName), fontName); }
- (double)fontSize { return _fontSize; }
- (void)setFontSize:(double)fontSize { _fontSize = fontSize > 0.0 ? fontSize : 12.0; }

- (void)setForegroundColorRed:(float)r green:(float)g blue:(float)b alpha:(float)a {
    _fgRGBA[0] = r;
    _fgRGBA[1] = g;
    _fgRGBA[2] = b;
    _fgRGBA[3] = a;
}

- (void)getForegroundColorRGBA:(float[4])outRGBA {
    if (!outRGBA) return;
    memcpy(outRGBA, _fgRGBA, sizeof(_fgRGBA));
}

- (BOOL)isWrapped { return _wrapped; }
- (void)setWrapped:(BOOL)wrapped { _wrapped = wrapped; }
- (const char *)truncationMode { return _truncationMode; }
- (void)setTruncationMode:(const char *)mode { qc_copy_str(_truncationMode, sizeof(_truncationMode), mode); }
- (const char *)alignmentMode { return _alignmentMode; }
- (void)setAlignmentMode:(const char *)mode { qc_copy_str(_alignmentMode, sizeof(_alignmentMode), mode); }
- (BOOL)allowsFontSubpixelQuantization { return _allowsFontSubpixelQuantization; }
- (void)setAllowsFontSubpixelQuantization:(BOOL)allows { _allowsFontSubpixelQuantization = allows; }

- (QCSize)preferredFrameSize {
    if (!_text || !*_text) return (QCSize){0.0, 0.0};
    const double glyphAdvance = _fontSize * 0.58;
    const double lineHeight = _fontSize * 1.25;
    size_t maxCols = 0;
    size_t curCols = 0;
    size_t lines = 1;
    for (const char *p = _text; *p; ++p) {
        if (*p == '\n') {
            if (curCols > maxCols) maxCols = curCols;
            curCols = 0;
            lines++;
        } else {
            curCols++;
        }
    }
    if (curCols > maxCols) maxCols = curCols;
    double w = (double)maxCols * glyphAdvance;
    if (_wrapped && _bounds.size.width > glyphAdvance) {
        size_t wrapCols = (size_t)floor(_bounds.size.width / glyphAdvance);
        if (wrapCols == 0) wrapCols = 1;
        lines = (maxCols + wrapCols - 1) / wrapCols;
        if (w > _bounds.size.width) w = _bounds.size.width;
    }
    return (QCSize){ceil(w), ceil((double)lines * lineHeight)};
}

@end

/* ============================================================================
 * 9. CALayerHost
 * ============================================================================ */

@implementation CALayerHost

- (id)init {
    self = [super init];
    if (self) {
        _contextId = 0;
        _inheritsSecurity = NO;
        _preservesFlip = NO;
        _rendersAsynchronously = NO;
        _asynchronousOpaque = NO;
    }
    return self;
}

- (uint32_t)contextId { return _contextId; }
- (void)setContextId:(uint32_t)contextId { _contextId = contextId; }
- (BOOL)inheritsSecurity { return _inheritsSecurity; }
- (void)setInheritsSecurity:(BOOL)inherits { _inheritsSecurity = inherits; }
- (BOOL)preservesFlip { return _preservesFlip; }
- (void)setPreservesFlip:(BOOL)preserves { _preservesFlip = preserves; }
- (BOOL)rendersAsynchronously { return _rendersAsynchronously; }
- (void)setRendersAsynchronously:(BOOL)async { _rendersAsynchronously = async; }
- (BOOL)asynchronousOpaque { return _asynchronousOpaque; }
- (void)setAsynchronousOpaque:(BOOL)opaque { _asynchronousOpaque = opaque; }

- (CARenderContext *)hostedContext {
    if (_contextId == 0) return NULL;
    return CARenderContextById(_contextId);
}

@end

/* ============================================================================
 * 10. CATransformLayer
 * ============================================================================ */

@implementation CATransformLayer

- (id)init {
    self = [super init];
    if (self) {
        CATransform3DMakeTranslation_(&_sublayerTransform, 0.0, 0.0, 0.0);
        _opaque = NO;
    }
    return self;
}

/* Per CoreAnimation specification, CATransformLayer is never opaque. */
- (BOOL)isOpaque { return NO; }
- (void)setOpaque:(BOOL)opaque { (void)opaque; _opaque = NO; }

- (CATransform3D)sublayerTransform { return _sublayerTransform; }
- (void)setSublayerTransform:(CATransform3D)transform { _sublayerTransform = transform; }

- (QCPoint)transformPointToSublayerSpace:(QCPoint)pt {
    QCPoint out;
    out.x = pt.x * _sublayerTransform.m11 + pt.y * _sublayerTransform.m21 + _sublayerTransform.m41;
    out.y = pt.x * _sublayerTransform.m12 + pt.y * _sublayerTransform.m22 + _sublayerTransform.m42;
    return out;
}

/* CATransformLayer does not hit-test itself, only its sublayers. */
- (QCLayer *)hitTest:(QCPoint)pt {
    if (_hidden || _opacity <= 0.001f) return nil;
    QCRect f = [self frame];
    QCPoint localPt = {pt.x - f.origin.x + _bounds.origin.x,
                       pt.y - f.origin.y + _bounds.origin.y};
    for (size_t i = _sublayerCount; i > 0; --i) {
        QCLayer *hit = [_sublayers[i - 1] hitTest:localPt];
        if (hit) return hit;
    }
    return nil;
}

@end

/* ============================================================================
 * 11. CAWindowServer
 * ============================================================================ */

static CAWindowServer *g_window_server = nil;
static pthread_mutex_t g_ws_singleton_lock = PTHREAD_MUTEX_INITIALIZER;

@implementation CAWindowServer

+ (CAWindowServer *)server {
    pthread_mutex_lock(&g_ws_singleton_lock);
    if (!g_window_server) {
        g_window_server = [[CAWindowServer alloc] init];
    }
    CAWindowServer *ws = g_window_server;
    pthread_mutex_unlock(&g_ws_singleton_lock);
    return ws;
}

+ (CAWindowServer *)serverIfRunning {
    pthread_mutex_lock(&g_ws_singleton_lock);
    CAWindowServer *ws = (g_window_server && [g_window_server isRunning]) ? g_window_server : nil;
    pthread_mutex_unlock(&g_ws_singleton_lock);
    return ws;
}

+ (CAWindowServer *)serverWithOptions:(id)options {
    (void)options;
    return [self server];
}

+ (CARenderContext *)context {
    return CARenderContextNew(0, 0);
}

+ (CARenderContext *)contextWithOptions:(id)options {
    (void)options;
    return CARenderContextNew(0, 1U);
}

- (id)init {
    self = [super init];
    if (self) {
        _running = YES;
        _rendererFlags = 0U;
        _mirroringEnabled = NO;
        _secure = NO;
        _displayCount = 0;
        CARenderServerStart(kCAWindowServerLocal);
        [self addDisplay:[CADisplay mainDisplay]];
    }
    return self;
}

- (BOOL)isRunning { return _running; }
- (void)setRunning:(BOOL)running {
    _running = running;
    if (running) CARenderServerStart(kCAWindowServerLocal);
    else CARenderServerShutdown();
}
- (uint32_t)rendererFlags { return _rendererFlags; }
- (void)setRendererFlags:(uint32_t)flags { _rendererFlags = flags; }
- (BOOL)isMirroringEnabled { return _mirroringEnabled; }
- (void)setMirroringEnabled:(BOOL)enabled { _mirroringEnabled = enabled; }
- (BOOL)isSecure { return _secure; }
- (void)setSecure:(BOOL)secure { _secure = secure; }

- (void)addDisplay:(CADisplay *)display {
    if (!display || _displayCount >= QC_WS_MAX_DISPLAYS) return;
    for (size_t i = 0; i < _displayCount; ++i) {
        if (_displays[i] == display) return;
    }
    [display retain];
    _displays[_displayCount++] = display;
}

- (void)removeDisplay:(CADisplay *)display {
    for (size_t i = 0; i < _displayCount; ++i) {
        if (_displays[i] == display) {
            [display release];
            for (size_t j = i + 1; j < _displayCount; ++j) {
                _displays[j - 1] = _displays[j];
            }
            _displayCount--;
            return;
        }
    }
}

- (void)removeAllDisplays {
    for (size_t i = 0; i < _displayCount; ++i) {
        [_displays[i] release];
        _displays[i] = nil;
    }
    _displayCount = 0;
}

- (size_t)displayCount { return _displayCount; }

- (CADisplay *)displayWithName:(const char *)name {
    if (!name) return nil;
    for (size_t i = 0; i < _displayCount; ++i) {
        if (strcmp([_displays[i] name], name) == 0) return _displays[i];
    }
    return nil;
}

- (CADisplay *)displayWithDisplayId:(uint32_t)displayId {
    for (size_t i = 0; i < _displayCount; ++i) {
        if ([_displays[i] displayId] == displayId) return _displays[i];
    }
    return nil;
}

@end

/* ============================================================================
 * 12. CAPackage
 * ============================================================================ */

@implementation CAPackage

+ (CAPackage *)packageWithPath:(const char *)path type:(const char *)type options:(id)options {
    (void)options;
    return [[self alloc] initWithPath:path type:type];
}

- (id)initWithPath:(const char *)path type:(const char *)type {
    self = [super init];
    if (self) {
        _rootLayer = [[QCLayer alloc] init];
        [_rootLayer setBounds:(QCRect){{0.0, 0.0}, {100.0, 100.0}}];
        _geometryFlipped = NO;
        qc_copy_str(_packageType, sizeof(_packageType), type ? type : kCAPackageTypeCAMLBundle);
        qc_copy_str(_sourcePath, sizeof(_sourcePath), path ? path : "");
        _pubCount = 0;
    }
    return self;
}

- (void)dealloc {
    [_rootLayer release];
    for (size_t i = 0; i < _pubCount; ++i) {
        if (_pubObjects[i]) [_pubObjects[i] release];
    }
    [super dealloc];
}

- (QCLayer *)rootLayer { return _rootLayer; }
- (void)setRootLayer:(QCLayer *)layer {
    if (layer) [layer retain];
    if (_rootLayer) [_rootLayer release];
    _rootLayer = layer;
}
- (BOOL)isGeometryFlipped { return _geometryFlipped; }
- (void)setGeometryFlipped:(BOOL)flipped { _geometryFlipped = flipped; }
- (const char *)packageType { return _packageType; }
- (const char *)sourcePath { return _sourcePath; }

- (void)publishObject:(id)obj withName:(const char *)name {
    if (!name || !*name || !obj) return;
    for (size_t i = 0; i < _pubCount; ++i) {
        if (strcmp(_pubNames[i], name) == 0) {
            [obj retain];
            [_pubObjects[i] release];
            _pubObjects[i] = obj;
            return;
        }
    }
    if (_pubCount < QC_PACKAGE_MAX_PUBLISHED) {
        qc_copy_str(_pubNames[_pubCount], sizeof(_pubNames[0]), name);
        [obj retain];
        _pubObjects[_pubCount] = obj;
        _pubCount++;
    }
}

- (id)publishedObjectWithName:(const char *)name {
    if (!name) return nil;
    for (size_t i = 0; i < _pubCount; ++i) {
        if (strcmp(_pubNames[i], name) == 0) return _pubObjects[i];
    }
    return nil;
}

- (size_t)publishedObjectCount { return _pubCount; }

- (const char *)publishedObjectNameAtIndex:(size_t)idx {
    return (idx < _pubCount) ? _pubNames[idx] : NULL;
}

@end

/* ============================================================================
 * 13. CAStateController
 * ============================================================================ */

@implementation CAStateController

- (id)initWithLayer:(QCLayer *)layer {
    self = [super init];
    if (self) {
        _layer = layer ? [layer retain] : nil;
        _delegate = nil;
        _entryCount = 0;
        _timersCancelled = NO;
    }
    return self;
}

- (void)dealloc {
    if (_layer) [_layer release];
    [super dealloc];
}

- (QCLayer *)layer { return _layer; }
- (id)delegate { return _delegate; }
- (void)setDelegate:(id)delegate { _delegate = delegate; }

- (void)setStateName:(const char *)stateName ofLayer:(QCLayer *)targetLayer transitionSpeed:(float)speed {
    if (!targetLayer) targetLayer = _layer;
    if (!targetLayer || !stateName) return;
    for (size_t i = 0; i < _entryCount; ++i) {
        if (_stateLayers[i] == targetLayer) {
            qc_copy_str(_stateNames[i], sizeof(_stateNames[0]), stateName);
            _stateSpeeds[i] = speed;
            return;
        }
    }
    if (_entryCount < QC_STATE_MAX_ENTRIES) {
        _stateLayers[_entryCount] = targetLayer;
        qc_copy_str(_stateNames[_entryCount], sizeof(_stateNames[0]), stateName);
        _stateSpeeds[_entryCount] = speed;
        _entryCount++;
    }
}

- (void)setStateName:(const char *)stateName ofLayer:(QCLayer *)targetLayer {
    [self setStateName:stateName ofLayer:targetLayer transitionSpeed:1.0f];
}

- (const char *)stateNameOfLayer:(QCLayer *)targetLayer {
    if (!targetLayer) targetLayer = _layer;
    for (size_t i = 0; i < _entryCount; ++i) {
        if (_stateLayers[i] == targetLayer) return _stateNames[i];
    }
    return NULL;
}

- (float)transitionSpeedOfLayer:(QCLayer *)targetLayer {
    if (!targetLayer) targetLayer = _layer;
    for (size_t i = 0; i < _entryCount; ++i) {
        if (_stateLayers[i] == targetLayer) return _stateSpeeds[i];
    }
    return 0.0f;
}

- (void)setInitialStatesOfLayer:(QCLayer *)targetLayer {
    [self setStateName:"Initial" ofLayer:targetLayer transitionSpeed:0.0f];
}

- (void)removeAllStateChanges {
    _entryCount = 0;
}

- (void)cancelTimers {
    _timersCancelled = YES;
}

- (BOOL)timersCancelled {
    return _timersCancelled;
}

@end

/* ============================================================================
 * 14. CAEDRMetadata
 * ============================================================================ */

@implementation CAEDRMetadata

+ (CAEDRMetadata *)HDR10MetadataWithDisplayInfo:(const void *)displayInfo contentInfo:(const void *)contentInfo opticalOutputScale:(float)scale {
    (void)displayInfo;
    (void)contentInfo;
    return [self HDR10MetadataWithMinLuminance:0.005f maxLuminance:1000.0f opticalOutputScale:scale];
}

+ (CAEDRMetadata *)HDR10MetadataWithMinLuminance:(float)minNits maxLuminance:(float)maxNits opticalOutputScale:(float)scale {
    CAEDRMetadata *m = [[self alloc] init];
    if (m) {
        m->_minLuminance = minNits;
        m->_maxLuminance = maxNits;
        m->_opticalOutputScale = scale > 0.0f ? scale : 100.0f;
        m->_isHDR10 = YES;
        m->_isHLG = NO;
    }
    return m;
}

+ (CAEDRMetadata *)HLGMetadata {
    CAEDRMetadata *m = [[self alloc] init];
    if (m) {
        m->_minLuminance = 0.01f;
        m->_maxLuminance = 1000.0f;
        m->_opticalOutputScale = 1.0f;
        m->_isHLG = YES;
        m->_isHDR10 = NO;
    }
    return m;
}

+ (CAEDRMetadata *)HLGMetadataWithAmbientViewingEnvironment:(const void *)env {
    (void)env;
    return [self HLGMetadata];
}

+ (BOOL)isAvailable { return YES; }

- (float)minLuminance { return _minLuminance; }
- (float)maxLuminance { return _maxLuminance; }
- (float)opticalOutputScale { return _opticalOutputScale; }
- (BOOL)isHLG { return _isHLG; }
- (BOOL)isHDR10 { return _isHDR10; }

- (BOOL)isEqualToMetadata:(CAEDRMetadata *)other {
    if (!other) return NO;
    if (other == self) return YES;
    return (_isHLG == other->_isHLG &&
            _isHDR10 == other->_isHDR10 &&
            fabsf(_minLuminance - other->_minLuminance) < 1e-4f &&
            fabsf(_maxLuminance - other->_maxLuminance) < 1e-4f &&
            fabsf(_opticalOutputScale - other->_opticalOutputScale) < 1e-4f) ? YES : NO;
}

@end

/* ============================================================================
 * 15. CAMutableMeshTransform
 * ============================================================================ */

@implementation CAMutableMeshTransform

+ (CAMutableMeshTransform *)meshTransform {
    return [[self alloc] init];
}

- (id)init {
    self = [super init];
    if (self) {
        _vertices = NULL;
        _vertexCount = 0;
        _vertexCap = 0;
        _faces = NULL;
        _faceCount = 0;
        _faceCap = 0;
        qc_copy_str(_depthNormalization, sizeof(_depthNormalization), kCADepthNormalizationNone);
        _subdivisionSteps = -1;
        _replicatesEdges = NO;
    }
    return self;
}

- (id)initWithVertexCount:(size_t)vCount vertices:(const CAMeshVertex *)verts faceCount:(size_t)fCount faces:(const CAMeshFace *)faces depthNormalization:(const char *)norm {
    self = [self init];
    if (self) {
        if (norm) qc_copy_str(_depthNormalization, sizeof(_depthNormalization), norm);
        for (size_t i = 0; i < vCount && verts; ++i) [self addVertex:verts[i]];
        for (size_t i = 0; i < fCount && faces; ++i) [self addFace:faces[i]];
    }
    return self;
}

- (void)dealloc {
    free(_vertices);
    free(_faces);
    [super dealloc];
}

- (const char *)depthNormalization { return _depthNormalization; }
- (void)setDepthNormalization:(const char *)norm { qc_copy_str(_depthNormalization, sizeof(_depthNormalization), norm); }
- (int)subdivisionSteps { return _subdivisionSteps; }
- (void)setSubdivisionSteps:(int)steps { _subdivisionSteps = steps; }
- (BOOL)replicatesEdges { return _replicatesEdges; }
- (void)setReplicatesEdges:(BOOL)replicates { _replicatesEdges = replicates; }

- (size_t)vertexCount { return _vertexCount; }
- (CAMeshVertex)vertexAtIndex:(size_t)idx {
    if (idx >= _vertexCount) return (CAMeshVertex){{0.0, 0.0}, 0.0, 0.0, 0.0};
    return _vertices[idx];
}

- (void)addVertex:(CAMeshVertex)vertex {
    if (_vertexCount == _vertexCap) {
        size_t cap = _vertexCap ? _vertexCap * 2 : 8;
        CAMeshVertex *grown = (CAMeshVertex *)realloc(_vertices, cap * sizeof(CAMeshVertex));
        if (!grown) return;
        _vertices = grown;
        _vertexCap = cap;
    }
    _vertices[_vertexCount++] = vertex;
}

- (void)replaceVertexAtIndex:(size_t)idx withVertex:(CAMeshVertex)vertex {
    if (idx < _vertexCount) _vertices[idx] = vertex;
}

- (void)removeVertexAtIndex:(size_t)idx {
    if (idx >= _vertexCount) return;
    for (size_t i = idx + 1; i < _vertexCount; ++i) _vertices[i - 1] = _vertices[i];
    _vertexCount--;
}

- (size_t)faceCount { return _faceCount; }
- (CAMeshFace)faceAtIndex:(size_t)idx {
    if (idx >= _faceCount) return (CAMeshFace){{0, 0, 0, 0}, {0.0f, 0.0f, 0.0f, 0.0f}};
    return _faces[idx];
}

- (void)addFace:(CAMeshFace)face {
    if (_faceCount == _faceCap) {
        size_t cap = _faceCap ? _faceCap * 2 : 4;
        CAMeshFace *grown = (CAMeshFace *)realloc(_faces, cap * sizeof(CAMeshFace));
        if (!grown) return;
        _faces = grown;
        _faceCap = cap;
    }
    _faces[_faceCount++] = face;
}

- (void)replaceFaceAtIndex:(size_t)idx withFace:(CAMeshFace)face {
    if (idx < _faceCount) _faces[idx] = face;
}

- (void)removeFaceAtIndex:(size_t)idx {
    if (idx >= _faceCount) return;
    for (size_t i = idx + 1; i < _faceCount; ++i) _faces[i - 1] = _faces[i];
    _faceCount--;
}

@end

/* ============================================================================
 * 16. CABatchHandle
 * ============================================================================ */

@implementation CABatchHandle

+ (CABatchHandle *)batchHandle {
    return [[self alloc] initWithPort:0U];
}

+ (CABatchHandle *)batchHandleWithPort:(uint32_t)port {
    return [[self alloc] initWithPort:port];
}

- (id)initWithPort:(uint32_t)port {
    self = [super init];
    if (self) {
        uint64_t bid = __atomic_fetch_add(&g_next_batch_id, 1, __ATOMIC_SEQ_CST);
        _batchId = bid;
        _portName = port ? port : (uint32_t)(0xB000U + (bid & 0xFFFFU));
        _invalidated = NO;
    }
    return self;
}

- (uint32_t)portName { return _portName; }
- (uint64_t)batchId { return _batchId; }
- (BOOL)isUsable { return !_invalidated && _portName != 0U; }
- (BOOL)isInvalidated { return _invalidated; }

- (uint64_t)createXPCRepresentation {
    if (_invalidated) return 0ULL;
    return ((uint64_t)_portName << 32) | (_batchId & 0xFFFFFFFFULL);
}

- (CABatchHandle *)copyHandle {
    if (_invalidated) return nil;
    return [[CABatchHandle alloc] initWithPort:_portName];
}

- (void)invalidate {
    _invalidated = YES;
}

@end

/* ============================================================================
 * 17. CAStereoMetalTexture
 * ============================================================================ */

@implementation CAStereoMetalTexture

+ (CAStereoMetalTexture *)stereoTextureWithLeft:(void *)leftTex right:(void *)rightTex width:(uint32_t)w height:(uint32_t)h pixelFormat:(uint32_t)fmt {
    return [[self alloc] initWithLeft:leftTex right:rightTex width:w height:h pixelFormat:fmt];
}

- (id)initWithLeft:(void *)leftTex right:(void *)rightTex width:(uint32_t)w height:(uint32_t)h pixelFormat:(uint32_t)fmt {
    self = [super init];
    if (self) {
        _leftTexture = leftTex;
        _rightTexture = rightTex;
        _width = w;
        _height = h;
        _pixelFormat = fmt;
        _flipped = NO;
    }
    return self;
}

- (void *)leftTexture { return _leftTexture; }
- (void *)rightTexture { return _rightTexture; }
- (void *)textureForEye:(int)eye { return (eye == 1) ? _rightTexture : _leftTexture; }
- (uint32_t)width { return _width; }
- (uint32_t)height { return _height; }
- (uint32_t)pixelFormat { return _pixelFormat; }
- (BOOL)isFlipped { return _flipped; }
- (void)setFlipped:(BOOL)flipped { _flipped = flipped; }

@end

/* ============================================================================
 * 18. CARemoteEffect & 19-21 Subclasses
 * ============================================================================ */

@implementation CARemoteEffect

+ (id)effectWithName:(const char *)name {
    CARemoteEffect *e = [[self alloc] init];
    if (e) [e setName:name];
    return e;
}

- (id)init {
    self = [super init];
    if (self) {
        _effectId = __atomic_fetch_add(&g_next_effect_id, 1, __ATOMIC_SEQ_CST);
        _name[0] = '\0';
        qc_copy_str(_baseState, sizeof(_baseState), "default");
        _blendFactor = 1.0;
        _enabled = YES;
    }
    return self;
}

- (uint64_t)effectId { return _effectId; }
- (const char *)name { return _name; }
- (void)setName:(const char *)name { qc_copy_str(_name, sizeof(_name), name); }
- (const char *)baseState { return _baseState; }
- (void)setBaseState:(const char *)state { qc_copy_str(_baseState, sizeof(_baseState), state); }
- (double)blendFactor { return _blendFactor; }
- (void)setBlendFactor:(double)factor {
    if (factor < 0.0) factor = 0.0;
    if (factor > 1.0) factor = 1.0;
    _blendFactor = factor;
}
- (BOOL)isEnabled { return _enabled; }
- (void)setEnabled:(BOOL)enabled { _enabled = enabled; }

@end

@implementation CARemoteEffectGroup

+ (CARemoteEffectGroup *)groupWithEffects:(CARemoteEffect * const *)effects count:(size_t)count {
    CARemoteEffectGroup *g = [[self alloc] init];
    if (g && effects) {
        for (size_t i = 0; i < count; ++i) {
            [g addEffect:effects[i]];
        }
    }
    return g;
}

- (id)init {
    self = [super init];
    if (self) {
        _groupName[0] = '\0';
        _matched = NO;
        _source = NO;
        _effectCount = 0;
    }
    return self;
}

- (void)dealloc {
    for (size_t i = 0; i < _effectCount; ++i) {
        [_effects[i] release];
    }
    [super dealloc];
}

- (const char *)groupName { return _groupName; }
- (void)setGroupName:(const char *)groupName { qc_copy_str(_groupName, sizeof(_groupName), groupName); }
- (BOOL)isMatched { return _matched; }
- (void)setMatched:(BOOL)matched { _matched = matched; }
- (BOOL)isSource { return _source; }
- (void)setSource:(BOOL)source { _source = source; }

- (void)addEffect:(CARemoteEffect *)effect {
    if (!effect || _effectCount >= QC_REMOTE_GROUP_MAX) return;
    [effect retain];
    _effects[_effectCount++] = effect;
}

- (void)removeEffect:(CARemoteEffect *)effect {
    for (size_t i = 0; i < _effectCount; ++i) {
        if (_effects[i] == effect) {
            [effect release];
            for (size_t j = i + 1; j < _effectCount; ++j) {
                _effects[j - 1] = _effects[j];
            }
            _effectCount--;
            return;
        }
    }
}

- (size_t)effectCount { return _effectCount; }
- (CARemoteEffect *)effectAtIndex:(size_t)idx {
    return (idx < _effectCount) ? _effects[idx] : nil;
}

@end

@implementation CARemoteExternalEffect

+ (CARemoteExternalEffect *)externalEffectWithIdentifier:(const char *)identifier {
    CARemoteExternalEffect *e = [[self alloc] init];
    if (e) [e setExternalIdentifier:identifier];
    return e;
}

- (id)init {
    self = [super init];
    if (self) {
        _externalIdentifier[0] = '\0';
        _priority = 0;
        _duration = 0.25;
        _replacesContent = NO;
    }
    return self;
}

- (const char *)externalIdentifier { return _externalIdentifier; }
- (void)setExternalIdentifier:(const char *)identifier { qc_copy_str(_externalIdentifier, sizeof(_externalIdentifier), identifier); }
- (int)priority { return _priority; }
- (void)setPriority:(int)priority { _priority = priority; }
- (double)duration { return _duration; }
- (void)setDuration:(double)duration { _duration = duration >= 0.0 ? duration : 0.0; }
- (BOOL)replacesContent { return _replacesContent; }
- (void)setReplacesContent:(BOOL)replaces { _replacesContent = replaces; }

@end

@implementation CARemotePropertyEffect

+ (CARemotePropertyEffect *)effectWithKeyPath:(const char *)keyPath {
    CARemotePropertyEffect *e = [[self alloc] init];
    if (e) [e setKeyPath:keyPath];
    return e;
}

- (id)init {
    self = [super init];
    if (self) {
        _keyPath[0] = '\0';
        _stateCount = 0;
    }
    return self;
}

- (const char *)keyPath { return _keyPath; }
- (void)setKeyPath:(const char *)keyPath { qc_copy_str(_keyPath, sizeof(_keyPath), keyPath); }

- (void)setScalarValue:(double)value forState:(const char *)state {
    if (!state || !*state) return;
    for (size_t i = 0; i < _stateCount; ++i) {
        if (strcmp(_states[i], state) == 0) {
            _values[i] = value;
            return;
        }
    }
    if (_stateCount < QC_REMOTE_PROP_MAX_STATES) {
        qc_copy_str(_states[_stateCount], sizeof(_states[0]), state);
        _values[_stateCount] = value;
        _stateCount++;
    }
}

- (double)scalarValueForState:(const char *)state {
    if (!state) return 0.0;
    for (size_t i = 0; i < _stateCount; ++i) {
        if (strcmp(_states[i], state) == 0) return _values[i];
    }
    return 0.0;
}

- (BOOL)hasValueForState:(const char *)state {
    if (!state) return NO;
    for (size_t i = 0; i < _stateCount; ++i) {
        if (strcmp(_states[i], state) == 0) return YES;
    }
    return NO;
}

- (size_t)stateCount { return _stateCount; }

@end

/* ============================================================================
 * Exported Objective-C Class & Metaclass Symbol Descriptors (ELF + Mach-O ABI)
 * ============================================================================ */

#ifdef __ELF__
#define QC_EXPORT_OBJC_SYMBOLS(CLS) \
    void *OBJC_CLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *OBJC_METACLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *_OBJC_CLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS; \
    void *_OBJC_METACLASS_$_##CLS __attribute__((visibility("default"))) = (void *)#CLS;

QC_EXPORT_OBJC_SYMBOLS(CABackdropLayer)
QC_EXPORT_OBJC_SYMBOLS(CABatchHandle)
QC_EXPORT_OBJC_SYMBOLS(CADisplay)
QC_EXPORT_OBJC_SYMBOLS(CADisplayLink)
QC_EXPORT_OBJC_SYMBOLS(CAEDRMetadata)
QC_EXPORT_OBJC_SYMBOLS(CAFilter)
QC_EXPORT_OBJC_SYMBOLS(CAKeyframeAnimation)
QC_EXPORT_OBJC_SYMBOLS(CALayerHost)
QC_EXPORT_OBJC_SYMBOLS(CAMutableMeshTransform)
QC_EXPORT_OBJC_SYMBOLS(CAPackage)
QC_EXPORT_OBJC_SYMBOLS(CAPortalLayer)
QC_EXPORT_OBJC_SYMBOLS(CARemoteEffect)
QC_EXPORT_OBJC_SYMBOLS(CARemoteEffectGroup)
QC_EXPORT_OBJC_SYMBOLS(CARemoteExternalEffect)
QC_EXPORT_OBJC_SYMBOLS(CARemotePropertyEffect)
QC_EXPORT_OBJC_SYMBOLS(CASpringAnimation)
QC_EXPORT_OBJC_SYMBOLS(CAStateController)
QC_EXPORT_OBJC_SYMBOLS(CAStereoMetalTexture)
QC_EXPORT_OBJC_SYMBOLS(CATextLayer)
QC_EXPORT_OBJC_SYMBOLS(CATransformLayer)
QC_EXPORT_OBJC_SYMBOLS(CAWindowServer)
#endif
