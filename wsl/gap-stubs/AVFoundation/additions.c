#define _POSIX_C_SOURCE 200809L
#include "AVFoundation_additions.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>

struct AVSyntheticCGImage {
    uint32_t magic;
    size_t width;
    size_t height;
    uint8_t pixel_rgba[16];
};

#define AV_CGIMAGE_MAGIC 0x41564347u /* "AVCG" */

static CGAffineTransform av_identity_transform(void) {
    CGAffineTransform xf = { 1.0, 0.0, 0.0, 1.0, 0.0, 0.0 };
    return xf;
}

CGRect AVMakeRectWithAspectRatioInsideRect(CGSize aspectRatio, CGRect boundingRect) {
    CGRect out = { { boundingRect.origin.x, boundingRect.origin.y }, { 0.0, 0.0 } };
    if (aspectRatio.width <= 0.0 || aspectRatio.height <= 0.0 ||
        boundingRect.size.width <= 0.0 || boundingRect.size.height <= 0.0) {
        return out;
    }
    double scale_w = boundingRect.size.width / aspectRatio.width;
    double scale_h = boundingRect.size.height / aspectRatio.height;
    double scale = (scale_w < scale_h) ? scale_w : scale_h;
    double w = aspectRatio.width * scale;
    double h = aspectRatio.height * scale;
    out.size.width = w;
    out.size.height = h;
    out.origin.x = boundingRect.origin.x + (boundingRect.size.width - w) * 0.5;
    out.origin.y = boundingRect.origin.y + (boundingRect.size.height - h) * 0.5;
    return out;
}

size_t AVCGImageGetWidth(CGImageRef image) {
    if (!image || image->magic != AV_CGIMAGE_MAGIC) return 0;
    return image->width;
}

size_t AVCGImageGetHeight(CGImageRef image) {
    if (!image || image->magic != AV_CGIMAGE_MAGIC) return 0;
    return image->height;
}

void AVCGImageRelease(CGImageRef image) {
    if (image && image->magic == AV_CGIMAGE_MAGIC) {
        image->magic = 0;
        free(image);
    }
}

/* =========================================================================
 * Exported String Constants (45 Xcode 27.2 imports + 17 companions)
 * ========================================================================= */
AVString *AVMediaTypeVideo = nil;
AVString *AVMediaTypeAudio = nil;
AVString *AVMediaTypeMetadata = nil;
AVString *AVMediaTypeText = nil;
AVString *AVMediaTypeClosedCaption = nil;
AVString *AVMediaTypeSubtitle = nil;
AVString *AVMediaTypeTimecode = nil;

AVString *AVMediaCharacteristicContainsAlphaChannel = nil;
AVString *AVMediaCharacteristicVisual = nil;
AVString *AVMediaCharacteristicAudible = nil;

AVString *AVFileTypeQuickTimeMovie = nil;
AVString *AVFileTypeMPEG4 = nil;
AVString *AVFileType3GPP = nil;
AVString *AVFileTypeAppleM4V = nil;

AVString *AVVideoCodecKey = nil;
AVString *AVVideoWidthKey = nil;
AVString *AVVideoHeightKey = nil;
AVString *AVVideoCodecH264 = nil;
AVString *AVVideoCodecTypeH264 = nil;
AVString *AVVideoCodecTypeHEVC = nil;
AVString *AVVideoCodecTypeHEVCWithAlpha = nil;
AVString *AVVideoCompressionPropertiesKey = nil;
AVString *AVVideoAverageBitRateKey = nil;
AVString *AVVideoMaxKeyFrameIntervalKey = nil;
AVString *AVVideoProfileLevelKey = nil;
AVString *AVVideoProfileLevelH264HighAutoLevel = nil;
AVString *AVVideoColorPropertiesKey = nil;
AVString *AVVideoColorPrimariesKey = nil;
AVString *AVVideoColorPrimaries_ITU_R_709_2 = nil;
AVString *AVVideoTransferFunctionKey = nil;
AVString *AVVideoTransferFunction_ITU_R_709_2 = nil;
AVString *AVVideoYCbCrMatrixKey = nil;
AVString *AVVideoYCbCrMatrix_ITU_R_709_2 = nil;

AVString *AVLayerVideoGravityResizeAspect = nil;
AVString *AVLayerVideoGravityResizeAspectFill = nil;
AVString *AVLayerVideoGravityResize = nil;

AVString *AVPlayerItemDidPlayToEndTimeNotification = nil;
AVString *AVFoundationErrorDomain = nil;
AVString *AVURLAssetOverrideFileTypeKey = nil;
AVString *AVURLAssetPreferPreciseDurationAndTimingKey = nil;

AVString *AVCaptureSessionPresetHigh = nil;
AVString *AVCaptureSessionPresetMedium = nil;
AVString *AVCaptureSessionPresetLow = nil;
AVString *AVCaptureSessionPresetPhoto = nil;

AVString *AVCaptureDeviceTypeBuiltInWideAngleCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInDualCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInLiDARDepthCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInTelephotoCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInTripleCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInTrueDepthCamera = nil;
AVString *AVCaptureDeviceTypeBuiltInUltraWideCamera = nil;
AVString *AVCaptureDeviceTypeContinuityCamera = nil;
AVString *AVCaptureDeviceTypeDeskViewCamera = nil;
AVString *AVCaptureDeviceTypeExternal = nil;
AVString *AVCaptureDeviceTypeExternalUnknown = nil;

AVString *AVMetadataCommonIdentifierTitle = nil;
AVString *AVMetadataCommonIdentifierCreationDate = nil;
AVString *AVMetadataFormatQuickTimeMetadata = nil;
AVString *AVMetadataKeySpaceCommon = nil;
AVString *AVAssetExportPresetHighestQuality = nil;
AVString *AVAssetExportPresetMediumQuality = nil;
AVString *AVAssetExportPresetPassthrough = nil;

static void avf_ensure_initialized(void);

/* =========================================================================
 * Base & Value Shims
 * ========================================================================= */
@implementation AVBaseObject

+ (id)alloc {
    avf_ensure_initialized();
    id obj = class_createInstance(self, 0);
    if (obj) {
        ((AVBaseObject *)obj)->_retainCount = 1;
        ((AVBaseObject *)obj)->_immortal = NO;
    }
    return obj;
}

+ (id)allocWithZone:(void *)zone {
    (void)zone;
    return [self alloc];
}

+ (id)new {
    return [[self alloc] init];
}

+ (Class)class {
    return self;
}

+ (Class)superclass {
    return class_getSuperclass(self);
}

- (id)init {
    if (_retainCount <= 0) {
        _retainCount = 1;
    }
    return self;
}

- (id)retain {
    if (!_immortal) {
        __atomic_add_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST);
    }
    return self;
}

- (oneway void)release {
    if (_immortal) return;
    if (__atomic_sub_fetch(&_retainCount, 1, __ATOMIC_SEQ_CST) <= 0) {
        [self dealloc];
    }
}

- (id)autorelease {
    return self;
}

- (NSUInteger)retainCount {
    if (_immortal) return (NSUInteger)0x7fffffffUL;
    return (NSUInteger)(_retainCount > 0 ? _retainCount : 1);
}

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wobjc-missing-super-calls"
- (void)dealloc {
    object_dispose(self);
}
#pragma clang diagnostic pop

- (id)copy {
    return [self retain];
}

- (id)copyWithZone:(void *)zone {
    (void)zone;
    return [self copy];
}

- (BOOL)isKindOfClass:(Class)aClass {
    Class cur = object_getClass(self);
    while (cur != Nil) {
        if (cur == aClass) return YES;
        cur = class_getSuperclass(cur);
    }
    return NO;
}

- (BOOL)respondsToSelector:(SEL)aSelector {
    if (!aSelector) return NO;
    return class_respondsToSelector(object_getClass(self), aSelector) ? YES : NO;
}

- (const char *)UTF8String {
    return "";
}

@end

@implementation AVString

+ (AVString *)stringWithUTF8String:(const char *)cstr {
    return [[[self alloc] initWithUTF8String:cstr] autorelease];
}

- (id)initWithUTF8String:(const char *)cstr {
    self = [super init];
    if (self) {
        const char *src = cstr ? cstr : "";
        _len = strlen(src);
        _utf8 = (char *)malloc(_len + 1);
        if (_utf8) {
            memcpy(_utf8, src, _len + 1);
        } else {
            _len = 0;
        }
    }
    return self;
}

- (void)dealloc {
    free(_utf8);
    _utf8 = NULL;
    [super dealloc];
}

- (const char *)UTF8String {
    return _utf8 ? _utf8 : "";
}

- (const char *)cString {
    return [self UTF8String];
}

- (NSUInteger)length {
    return (NSUInteger)_len;
}

- (BOOL)isEqualToString:(id)other {
    if (!other) return NO;
    if (other == self) return YES;
    if ([other respondsToSelector:@selector(UTF8String)]) {
        const char *o = [(AVBaseObject *)other UTF8String];
        if (o) {
            return strcmp([self UTF8String], o) == 0 ? YES : NO;
        }
    }
    return NO;
}

- (BOOL)isEqual:(id)other {
    return [self isEqualToString:other];
}

@end

static AVString *av_make_immortal_string(const char *s) {
    Class cls = objc_getClass("AVString");
    AVString *str = (AVString *)class_createInstance(cls, 0);
    if (str) {
        str->_retainCount = 1;
        str->_immortal = YES;
        const char *src = s ? s : "";
        str->_len = strlen(src);
        str->_utf8 = (char *)malloc(str->_len + 1);
        if (str->_utf8) memcpy(str->_utf8, src, str->_len + 1);
    }
    return str;
}

static const char *av_extract_cstr(id obj) {
    if (!obj) return NULL;
    if ([obj respondsToSelector:@selector(fileSystemRepresentation)]) {
        return [(AVURL *)obj fileSystemRepresentation];
    }
    if ([obj respondsToSelector:@selector(path)]) {
        id p = [(AVURL *)obj path];
        if (p && [p respondsToSelector:@selector(UTF8String)]) {
            return [(AVBaseObject *)p UTF8String];
        }
    }
    if ([obj respondsToSelector:@selector(UTF8String)]) {
        return [(AVBaseObject *)obj UTF8String];
    }
    return NULL;
}

static AVString *av_coerce_string(id obj, AVString *fallback) {
    if (!obj) return fallback;
    if ([obj isKindOfClass:[AVString class]]) {
        return (AVString *)obj;
    }
    const char *cs = av_extract_cstr(obj);
    if (cs) {
        return [[AVString alloc] initWithUTF8String:cs];
    }
    return fallback;
}

@implementation AVURL

+ (AVURL *)fileURLWithPath:(const char *)path {
    return [[[self alloc] initFileURLWithPath:path] autorelease];
}

+ (AVURL *)URLWithString:(const char *)urlStr {
    return [[[self alloc] initWithString:urlStr] autorelease];
}

- (id)initFileURLWithPath:(const char *)path {
    self = [super init];
    if (self) {
        const char *p = path ? path : "";
        _path = [[AVString alloc] initWithUTF8String:p];
        size_t n = strlen(p) + 8;
        char *buf = (char *)malloc(n);
        if (buf) {
            snprintf(buf, n, "file://%s", p);
            _abs = [[AVString alloc] initWithUTF8String:buf];
            free(buf);
        } else {
            _abs = [_path retain];
        }
        _isFile = YES;
    }
    return self;
}

- (id)initWithString:(const char *)urlStr {
    self = [super init];
    if (self) {
        const char *u = urlStr ? urlStr : "";
        _abs = [[AVString alloc] initWithUTF8String:u];
        if (strncmp(u, "file://", 7) == 0) {
            _path = [[AVString alloc] initWithUTF8String:u + 7];
            _isFile = YES;
        } else {
            _path = [[AVString alloc] initWithUTF8String:u];
            _isFile = (u[0] == '/') ? YES : NO;
        }
    }
    return self;
}

- (void)dealloc {
    [_path release];
    [_abs release];
    [super dealloc];
}

- (AVString *)path {
    return _path;
}

- (AVString *)absoluteString {
    return _abs;
}

- (const char *)fileSystemRepresentation {
    return _path ? [_path UTF8String] : "";
}

- (BOOL)isFileURL {
    return _isFile;
}

@end

@implementation AVArray

+ (AVArray *)array {
    return [[[self alloc] init] autorelease];
}

+ (AVArray *)arrayWithObject:(id)obj {
    AVArray *a = [[self alloc] init];
    if (obj) [a addObject:obj];
    return [a autorelease];
}

+ (AVArray *)arrayWithObjects:(const id *)objs count:(NSUInteger)cnt {
    AVArray *a = [[self alloc] init];
    for (NSUInteger i = 0; i < cnt; i++) {
        if (objs[i]) [a addObject:objs[i]];
    }
    return [a autorelease];
}

- (id)init {
    self = [super init];
    if (self) {
        _items = NULL;
        _count = 0;
        _cap = 0;
    }
    return self;
}

- (void)dealloc {
    [self removeAllObjects];
    free(_items);
    _items = NULL;
    [super dealloc];
}

- (NSUInteger)count {
    return _count;
}

- (id)objectAtIndex:(NSUInteger)idx {
    if (idx >= _count) return nil;
    return _items[idx];
}

- (id)firstObject {
    return (_count > 0) ? _items[0] : nil;
}

- (id)lastObject {
    return (_count > 0) ? _items[_count - 1] : nil;
}

- (BOOL)containsObject:(id)obj {
    if (!obj) return NO;
    for (NSUInteger i = 0; i < _count; i++) {
        if (_items[i] == obj || [_items[i] isEqual:obj]) return YES;
    }
    return NO;
}

- (void)addObject:(id)obj {
    if (!obj) return;
    if (_count == _cap) {
        NSUInteger ncap = (_cap == 0) ? 4 : (_cap * 2);
        id *nitems = (id *)realloc(_items, ncap * sizeof(id));
        if (!nitems) return;
        _items = nitems;
        _cap = ncap;
    }
    _items[_count++] = [obj retain];
}

- (void)removeObject:(id)obj {
    if (!obj) return;
    for (NSUInteger i = 0; i < _count; i++) {
        if (_items[i] == obj || [_items[i] isEqual:obj]) {
            [_items[i] release];
            for (NSUInteger j = i + 1; j < _count; j++) {
                _items[j - 1] = _items[j];
            }
            _count--;
            return;
        }
    }
}

- (void)removeAllObjects {
    for (NSUInteger i = 0; i < _count; i++) {
        [_items[i] release];
    }
    _count = 0;
}

@end

/* =========================================================================
 * Metadata Classes
 * ========================================================================= */
@implementation AVMetadataItem

+ (AVArray *)metadataItemsFromArray:(AVArray *)items withKey:(id)key keySpace:(id)keySpace {
    AVArray *out = [AVArray array];
    if (!items) return out;
    NSUInteger n = [items count];
    for (NSUInteger i = 0; i < n; i++) {
        AVMetadataItem *it = (AVMetadataItem *)[items objectAtIndex:i];
        BOOL key_ok = (!key) || ([[it key] isEqual:key]);
        BOOL ks_ok = (!keySpace) || ([[it keySpace] isEqual:keySpace]);
        if (key_ok && ks_ok) [out addObject:it];
    }
    return out;
}

+ (AVArray *)metadataItemsFromArray:(AVArray *)items filteredByIdentifier:(id)identifier {
    AVArray *out = [AVArray array];
    if (!items) return out;
    NSUInteger n = [items count];
    for (NSUInteger i = 0; i < n; i++) {
        AVMetadataItem *it = (AVMetadataItem *)[items objectAtIndex:i];
        if (!identifier || [[it identifier] isEqual:identifier]) {
            [out addObject:it];
        }
    }
    return out;
}

- (id)init {
    self = [super init];
    if (self) {
        _time = AVCMTimeMake(0, 600);
        _duration = AVCMTimeMake(0, 600);
    }
    return self;
}

- (void)dealloc {
    [_identifier release];
    [_key release];
    [_keySpace release];
    [_value release];
    [super dealloc];
}

- (AVString *)identifier { return _identifier; }
- (id)key { return _key; }
- (AVString *)keySpace { return _keySpace; }
- (id)value { return _value; }

- (AVString *)stringValue {
    if ([_value isKindOfClass:[AVString class]]) {
        return (AVString *)_value;
    }
    const char *cs = av_extract_cstr(_value);
    return cs ? [AVString stringWithUTF8String:cs] : nil;
}

- (CMTime)time { return _time; }
- (CMTime)duration { return _duration; }

@end

@implementation AVMutableMetadataItem

+ (AVMutableMetadataItem *)metadataItem {
    return [[[self alloc] init] autorelease];
}

- (void)setIdentifier:(AVString *)identifier {
    AVString *nv = [identifier retain];
    [_identifier release];
    _identifier = nv;
}

- (void)setKey:(id)key {
    id nv = [key retain];
    [_key release];
    _key = nv;
}

- (void)setKeySpace:(AVString *)keySpace {
    AVString *nv = [keySpace retain];
    [_keySpace release];
    _keySpace = nv;
}

- (void)setValue:(id)value {
    id nv = [value retain];
    [_value release];
    _value = nv;
}

- (void)setTime:(CMTime)time { _time = time; }
- (void)setDuration:(CMTime)duration { _duration = duration; }

@end

@implementation AVTimedMetadataGroup

- (id)initWithItems:(AVArray *)items timeRange:(CMTimeRange)timeRange {
    self = [super init];
    if (self) {
        _items = items ? [items retain] : [[AVArray alloc] init];
        _timeRange = timeRange;
    }
    return self;
}

- (void)dealloc {
    [_items release];
    [super dealloc];
}

- (AVArray *)items { return _items; }
- (CMTimeRange)timeRange { return _timeRange; }

@end

/* =========================================================================
 * Asset & Track Introspection (+ MP4/MOV mvhd probe)
 * ========================================================================= */
static uint32_t av_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static uint64_t av_be64(const uint8_t *p) {
    return ((uint64_t)av_be32(p) << 32) | (uint64_t)av_be32(p + 4);
}

static BOOL av_probe_isobmff_duration(const char *path, CMTime *out_dur) {
    if (!path || !path[0]) return NO;
    FILE *fp = fopen(path, "rb");
    if (!fp) return NO;
    uint8_t hdr[16];
    BOOL found = NO;
    while (fread(hdr, 1, 8, fp) == 8) {
        uint64_t box_sz = av_be32(hdr);
        uint32_t box_type = av_be32(hdr + 4);
        long hdr_len = 8;
        if (box_sz == 1) {
            if (fread(hdr + 8, 1, 8, fp) != 8) break;
            box_sz = av_be64(hdr + 8);
            hdr_len = 16;
        }
        if (box_type == 0x6D6F6F76u && box_sz >= (uint64_t)hdr_len + 8 && box_sz <= (64ULL << 20)) { /* 'moov' */
            size_t payload_len = (size_t)(box_sz - (uint64_t)hdr_len);
            uint8_t *moov = (uint8_t *)malloc(payload_len);
            if (moov && fread(moov, 1, payload_len, fp) == payload_len) {
                size_t off = 0;
                while (off + 8 <= payload_len) {
                    uint32_t sub_sz = av_be32(moov + off);
                    uint32_t sub_tp = av_be32(moov + off + 4);
                    if (sub_sz < 8 || off + sub_sz > payload_len) break;
                    if (sub_tp == 0x6D766864u && sub_sz >= 32) { /* 'mvhd' */
                        uint8_t ver = moov[off + 8];
                        if (ver == 0 && sub_sz >= 28) {
                            uint32_t ts = av_be32(moov + off + 20);
                            uint32_t dv = av_be32(moov + off + 24);
                            if (ts > 0) {
                                *out_dur = AVCMTimeMake((int64_t)dv, (int32_t)ts);
                                found = YES;
                            }
                        } else if (ver == 1 && sub_sz >= 40) {
                            uint32_t ts = av_be32(moov + off + 28);
                            uint64_t dv = av_be64(moov + off + 32);
                            if (ts > 0) {
                                *out_dur = AVCMTimeMake((int64_t)dv, (int32_t)ts);
                                found = YES;
                            }
                        }
                        break;
                    }
                    off += sub_sz;
                }
            }
            free(moov);
            break;
        }
        if (box_sz < (uint64_t)hdr_len) break;
        if (fseek(fp, (long)(box_sz - (uint64_t)hdr_len), SEEK_CUR) != 0) break;
    }
    fclose(fp);
    return found;
}

@implementation AVAssetTrack

- (id)initWithAsset:(AVAsset *)asset trackID:(int32_t)trackID mediaType:(AVString *)mediaType duration:(CMTime)duration {
    self = [super init];
    if (self) {
        _asset = asset; /* weak back-reference */
        _trackID = trackID;
        _mediaType = mediaType ? [mediaType retain] : [AVMediaTypeVideo retain];
        _preferredTransform = av_identity_transform();
        _preferredVolume = 1.0f;
        _timeRange = AVCMTimeRangeMake(AVCMTimeMake(0, duration.timescale > 0 ? duration.timescale : 600), duration);
        _enabled = YES;
        _selfContained = YES;
        _playable = YES;
        _hasAlpha = NO;
        _commonMetadata = [[AVArray alloc] init];
        _formatDescriptions = [[AVArray alloc] init];
        if ([_mediaType isEqualToString:AVMediaTypeVideo]) {
            _naturalSize.width = 1920.0;
            _naturalSize.height = 1080.0;
            _nominalFrameRate = 60.0f;
            _estimatedDataRate = 8000000.0f;
            _naturalTimeScale = 600;
            [_formatDescriptions addObject:AVVideoCodecTypeH264];
        } else if ([_mediaType isEqualToString:AVMediaTypeAudio]) {
            _naturalSize.width = 0.0;
            _naturalSize.height = 0.0;
            _nominalFrameRate = 0.0f;
            _estimatedDataRate = 192000.0f;
            _naturalTimeScale = 48000;
        } else {
            _naturalSize.width = 0.0;
            _naturalSize.height = 0.0;
            _nominalFrameRate = 0.0f;
            _estimatedDataRate = 0.0f;
            _naturalTimeScale = 600;
        }
    }
    return self;
}

- (void)dealloc {
    [_mediaType release];
    [_commonMetadata release];
    [_formatDescriptions release];
    [super dealloc];
}

- (AVAsset *)asset { return _asset; }
- (int32_t)trackID { return _trackID; }
- (AVString *)mediaType { return _mediaType; }
- (CGSize)naturalSize { return _naturalSize; }
- (void)setNaturalSize:(CGSize)sz { _naturalSize = sz; }
- (CGAffineTransform)preferredTransform { return _preferredTransform; }
- (void)setPreferredTransform:(CGAffineTransform)xf { _preferredTransform = xf; }
- (float)preferredVolume { return _preferredVolume; }
- (float)nominalFrameRate { return _nominalFrameRate; }
- (void)setNominalFrameRate:(float)fps { _nominalFrameRate = fps; }
- (float)estimatedDataRate { return _estimatedDataRate; }
- (CMTimeRange)timeRange { return _timeRange; }
- (int32_t)naturalTimeScale { return _naturalTimeScale; }
- (BOOL)isEnabled { return _enabled; }
- (BOOL)isSelfContained { return _selfContained; }
- (BOOL)isPlayable { return _playable; }
- (void)setHasAlpha:(BOOL)flag { _hasAlpha = flag; }

- (BOOL)hasMediaCharacteristic:(id)mediaCharacteristic {
    if (!mediaCharacteristic) return NO;
    if ([mediaCharacteristic isEqual:AVMediaCharacteristicContainsAlphaChannel]) {
        return _hasAlpha;
    }
    if ([mediaCharacteristic isEqual:AVMediaCharacteristicVisual]) {
        return [_mediaType isEqualToString:AVMediaTypeVideo];
    }
    if ([mediaCharacteristic isEqual:AVMediaCharacteristicAudible]) {
        return [_mediaType isEqualToString:AVMediaTypeAudio];
    }
    return NO;
}

- (AVArray *)commonMetadata { return _commonMetadata; }
- (AVArray *)metadata { return _commonMetadata; }
- (AVArray *)formatDescriptions { return _formatDescriptions; }

@end

@implementation AVMutableCompositionTrack

- (BOOL)insertTimeRange:(CMTimeRange)timeRange ofTrack:(AVAssetTrack *)track atTime:(CMTime)startTime error:(id *)outError {
    (void)startTime;
    if (outError) *outError = nil;
    if (!track) return NO;
    _naturalSize = [track naturalSize];
    _nominalFrameRate = [track nominalFrameRate];
    int32_t ts = timeRange.duration.timescale > 0 ? timeRange.duration.timescale : 600;
    double cur_sec = AVCMTimeGetSeconds(_timeRange.duration);
    double add_sec = AVCMTimeGetSeconds(timeRange.duration);
    _timeRange.duration = AVCMTimeMake((int64_t)((cur_sec + add_sec) * ts), ts);
    return YES;
}

@end

@implementation AVAsset

+ (id)assetWithURL:(id)URL {
    return [[[AVURLAsset alloc] initWithURL:URL options:nil] autorelease];
}

- (id)init {
    self = [super init];
    if (self) {
        avf_ensure_initialized();
        _duration = AVCMTimeMake(6000, 600); /* 10.0s default */
        _preferredRate = 1.0f;
        _preferredVolume = 1.0f;
        _preferredTransform = av_identity_transform();
        _playable = YES;
        _exportable = YES;
        _readable = YES;
        _composable = YES;
        _hasProtectedContent = NO;
        _tracks = [[AVArray alloc] init];
        _commonMetadata = [[AVArray alloc] init];
        _cancelledLoading = NO;
    }
    return self;
}

- (void)dealloc {
    [_tracks release];
    [_commonMetadata release];
    [super dealloc];
}

- (CMTime)duration { return _duration; }
- (float)preferredRate { return _preferredRate; }
- (float)preferredVolume { return _preferredVolume; }
- (CGAffineTransform)preferredTransform { return _preferredTransform; }
- (BOOL)isPlayable { return _playable; }
- (BOOL)isExportable { return _exportable; }
- (BOOL)isReadable { return _readable; }
- (BOOL)isComposable { return _composable; }
- (BOOL)hasProtectedContent { return _hasProtectedContent; }
- (AVArray *)tracks { return _tracks; }

- (AVArray *)tracksWithMediaType:(id)mediaType {
    AVArray *res = [AVArray array];
    NSUInteger n = [_tracks count];
    for (NSUInteger i = 0; i < n; i++) {
        AVAssetTrack *tr = (AVAssetTrack *)[_tracks objectAtIndex:i];
        if (mediaType && [[tr mediaType] isEqual:mediaType]) {
            [res addObject:tr];
        }
    }
    return res;
}

- (AVArray *)tracksWithMediaCharacteristic:(id)mediaCharacteristic {
    AVArray *res = [AVArray array];
    NSUInteger n = [_tracks count];
    for (NSUInteger i = 0; i < n; i++) {
        AVAssetTrack *tr = (AVAssetTrack *)[_tracks objectAtIndex:i];
        if ([tr hasMediaCharacteristic:mediaCharacteristic]) {
            [res addObject:tr];
        }
    }
    return res;
}

- (AVAssetTrack *)trackWithTrackID:(int32_t)trackID {
    NSUInteger n = [_tracks count];
    for (NSUInteger i = 0; i < n; i++) {
        AVAssetTrack *tr = (AVAssetTrack *)[_tracks objectAtIndex:i];
        if ([tr trackID] == trackID) return tr;
    }
    return nil;
}

- (AVArray *)commonMetadata { return _commonMetadata; }
- (AVArray *)metadata { return _commonMetadata; }

- (AVArray *)availableMetadataFormats {
    return [AVArray arrayWithObject:AVMetadataFormatQuickTimeMetadata];
}

- (AVArray *)metadataForFormat:(id)format {
    (void)format;
    return _commonMetadata;
}

- (AVKeyValueStatus)statusOfValueForKey:(id)key error:(id *)outError {
    (void)key;
    if (outError) *outError = nil;
    return _cancelledLoading ? AVKeyValueStatusCancelled : AVKeyValueStatusLoaded;
}

- (void)loadValuesAsynchronouslyForKeys:(id)keys completionHandler:(void (*)(void))handler {
    (void)keys;
    _cancelledLoading = NO;
    if (handler) handler();
}

- (void)cancelLoading {
    _cancelledLoading = YES;
}

@end

@implementation AVURLAsset

+ (AVURLAsset *)URLAssetWithURL:(id)URL options:(id)options {
    return [[[self alloc] initWithURL:URL options:options] autorelease];
}

+ (AVArray *)audiovisualTypes {
    id types[4] = { AVFileTypeQuickTimeMovie, AVFileTypeMPEG4, AVFileTypeAppleM4V, AVFileType3GPP };
    return [AVArray arrayWithObjects:types count:4];
}

+ (AVArray *)audiovisualMIMETypes {
    id mimes[2] = {
        [AVString stringWithUTF8String:"video/mp4"],
        [AVString stringWithUTF8String:"video/quicktime"]
    };
    return [AVArray arrayWithObjects:mimes count:2];
}

+ (BOOL)isPlayableExtendedMIMEType:(id)extendedMIMEType {
    const char *m = av_extract_cstr(extendedMIMEType);
    if (!m || !m[0]) return NO;
    return (strncmp(m, "video/", 6) == 0 || strncmp(m, "audio/", 6) == 0) ? YES : NO;
}

- (id)initWithURL:(id)URL options:(id)options {
    self = [super init];
    if (self) {
        _URL = [URL retain];
        _options = [options retain];

        const char *path = av_extract_cstr(URL);
        CMTime probed;
        if (path && av_probe_isobmff_duration(path, &probed)) {
            _duration = probed;
        }

        BOOL is_audio_only = NO;
        if (path) {
            const char *dot = strrchr(path, '.');
            if (dot && (strcasecmp(dot, ".m4a") == 0 || strcasecmp(dot, ".mp3") == 0 ||
                        strcasecmp(dot, ".wav") == 0 || strcasecmp(dot, ".aac") == 0)) {
                is_audio_only = YES;
            }
        }

        int32_t next_id = 1;
        if (!is_audio_only) {
            AVAssetTrack *vtr = [[AVAssetTrack alloc] initWithAsset:self
                                                            trackID:next_id++
                                                          mediaType:AVMediaTypeVideo
                                                           duration:_duration];
            [_tracks addObject:vtr];
            [vtr release];
        }
        AVAssetTrack *atr = [[AVAssetTrack alloc] initWithAsset:self
                                                        trackID:next_id++
                                                      mediaType:AVMediaTypeAudio
                                                       duration:_duration];
        [_tracks addObject:atr];
        [atr release];

        /* Populate default title metadata from URL basename */
        const char *title_src = "Untitled Media";
        if (path && path[0]) {
            const char *slash = strrchr(path, '/');
            title_src = (slash && slash[1]) ? (slash + 1) : path;
        }
        AVMutableMetadataItem *titleItem = [[AVMutableMetadataItem alloc] init];
        [titleItem setIdentifier:AVMetadataCommonIdentifierTitle];
        [titleItem setKey:[AVString stringWithUTF8String:"title"]];
        [titleItem setKeySpace:AVMetadataKeySpaceCommon];
        [titleItem setValue:[AVString stringWithUTF8String:title_src]];
        [_commonMetadata addObject:titleItem];
        [titleItem release];
    }
    return self;
}

- (void)dealloc {
    [_URL release];
    [_options release];
    [super dealloc];
}

- (id)URL { return _URL; }

@end

@implementation AVComposition

- (id)init {
    self = [super init];
    if (self) {
        _duration = AVCMTimeMake(0, 600);
        _naturalSize.width = 1920.0;
        _naturalSize.height = 1080.0;
    }
    return self;
}

- (CGSize)naturalSize { return _naturalSize; }

@end

@implementation AVMutableComposition

+ (AVMutableComposition *)composition {
    return [[[self alloc] init] autorelease];
}

- (AVMutableCompositionTrack *)addMutableTrackWithMediaType:(id)mediaType preferredTrackID:(int32_t)preferredTrackID {
    int32_t tid = (preferredTrackID > 0) ? preferredTrackID : (int32_t)([_tracks count] + 1);
    AVString *mt = av_coerce_string(mediaType, AVMediaTypeVideo);
    BOOL owned = (mt != mediaType && mt != AVMediaTypeVideo);
    AVMutableCompositionTrack *tr = [[AVMutableCompositionTrack alloc] initWithAsset:self
                                                                             trackID:tid
                                                                           mediaType:mt
                                                                            duration:AVCMTimeMake(0, 600)];
    if (owned) [mt release];
    [_tracks addObject:tr];
    return [tr autorelease];
}

- (void)removeTrack:(AVAssetTrack *)track {
    [_tracks removeObject:track];
}

- (BOOL)insertTimeRange:(CMTimeRange)timeRange ofAsset:(AVAsset *)asset atTime:(CMTime)startTime error:(id *)outError {
    if (outError) *outError = nil;
    if (!asset) return NO;
    AVArray *srcTracks = [asset tracks];
    NSUInteger n = [srcTracks count];
    for (NSUInteger i = 0; i < n; i++) {
        AVAssetTrack *st = (AVAssetTrack *)[srcTracks objectAtIndex:i];
        AVMutableCompositionTrack *dt = [self addMutableTrackWithMediaType:[st mediaType] preferredTrackID:0];
        [dt insertTimeRange:timeRange ofTrack:st atTime:startTime error:NULL];
    }
    double end_s = AVCMTimeGetSeconds(startTime) + AVCMTimeGetSeconds(timeRange.duration);
    if (end_s > AVCMTimeGetSeconds(_duration)) {
        _duration = AVCMTimeMake((int64_t)(end_s * 600.0), 600);
    }
    return YES;
}

@end

/* =========================================================================
 * Thumbnail Generation & Export Classes
 * ========================================================================= */
@implementation AVAssetImageGenerator

+ (AVAssetImageGenerator *)assetImageGeneratorWithAsset:(AVAsset *)asset {
    return [[[self alloc] initWithAsset:asset] autorelease];
}

- (id)initWithAsset:(AVAsset *)asset {
    self = [super init];
    if (self) {
        _asset = [asset retain];
        _appliesPreferredTrackTransform = NO;
        _maximumSize.width = 0.0;
        _maximumSize.height = 0.0;
        _requestedTimeToleranceBefore = AVCMTimeMake(300, 600);
        _requestedTimeToleranceAfter = AVCMTimeMake(300, 600);
    }
    return self;
}

- (void)dealloc {
    [_asset release];
    [super dealloc];
}

- (AVAsset *)asset { return _asset; }
- (BOOL)appliesPreferredTrackTransform { return _appliesPreferredTrackTransform; }
- (void)setAppliesPreferredTrackTransform:(BOOL)flag { _appliesPreferredTrackTransform = flag; }
- (CGSize)maximumSize { return _maximumSize; }
- (void)setMaximumSize:(CGSize)sz { _maximumSize = sz; }
- (CMTime)requestedTimeToleranceBefore { return _requestedTimeToleranceBefore; }
- (void)setRequestedTimeToleranceBefore:(CMTime)t { _requestedTimeToleranceBefore = t; }
- (CMTime)requestedTimeToleranceAfter { return _requestedTimeToleranceAfter; }
- (void)setRequestedTimeToleranceAfter:(CMTime)t { _requestedTimeToleranceAfter = t; }

- (CGImageRef)copyCGImageAtTime:(CMTime)requestedTime actualTime:(CMTime *)actualTime error:(id *)outError {
    if (outError) *outError = nil;
    if (!_asset) return NULL;

    CGSize srcSize = { 1920.0, 1080.0 };
    AVArray *vtracks = [_asset tracksWithMediaType:AVMediaTypeVideo];
    if ([vtracks count] > 0) {
        srcSize = [(AVAssetTrack *)[vtracks firstObject] naturalSize];
    }
    if (_maximumSize.width > 0.0 && _maximumSize.height > 0.0) {
        CGRect bounds = { { 0.0, 0.0 }, _maximumSize };
        CGRect fit = AVMakeRectWithAspectRatioInsideRect(srcSize, bounds);
        if (fit.size.width >= 1.0 && fit.size.height >= 1.0) {
            srcSize = fit.size;
        }
    }

    if (actualTime) {
        CMTime dur = [_asset duration];
        double req_s = AVCMTimeGetSeconds(requestedTime);
        double dur_s = AVCMTimeGetSeconds(dur);
        if (req_s < 0.0) req_s = 0.0;
        if (dur_s > 0.0 && req_s > dur_s) req_s = dur_s;
        int32_t ts = requestedTime.timescale > 0 ? requestedTime.timescale : 600;
        *actualTime = AVCMTimeMake((int64_t)(req_s * ts), ts);
    }

    CGImageRef img = (CGImageRef)calloc(1, sizeof(struct AVSyntheticCGImage));
    if (!img) return NULL;
    img->magic = AV_CGIMAGE_MAGIC;
    img->width = (size_t)(srcSize.width > 0.0 ? llround(srcSize.width) : 1);
    img->height = (size_t)(srcSize.height > 0.0 ? llround(srcSize.height) : 1);
    img->pixel_rgba[0] = 0x20;
    img->pixel_rgba[1] = 0x60;
    img->pixel_rgba[2] = 0xC0;
    img->pixel_rgba[3] = 0xFF;
    return img;
}

- (void)cancelAllCGImageGeneration {}

@end

@implementation AVAssetExportSession

+ (AVAssetExportSession *)exportSessionWithAsset:(AVAsset *)asset presetName:(id)presetName {
    return [[[self alloc] initWithAsset:asset presetName:presetName] autorelease];
}

+ (AVArray *)allExportPresets {
    id presets[3] = {
        AVAssetExportPresetHighestQuality,
        AVAssetExportPresetMediumQuality,
        AVAssetExportPresetPassthrough
    };
    return [AVArray arrayWithObjects:presets count:3];
}

+ (AVArray *)exportPresetsCompatibleWithAsset:(AVAsset *)asset {
    (void)asset;
    return [self allExportPresets];
}

- (id)initWithAsset:(AVAsset *)asset presetName:(id)presetName {
    self = [super init];
    if (self) {
        _asset = [asset retain];
        AVString *pn = av_coerce_string(presetName, AVAssetExportPresetHighestQuality);
        _presetName = (pn == presetName || pn == AVAssetExportPresetHighestQuality) ? [pn retain] : pn;
        _outputFileType = [AVFileTypeMPEG4 retain];
        _status = AVAssetExportSessionStatusUnknown;
        _progress = 0.0f;
        _timeRange = AVCMTimeRangeMake(AVCMTimeMake(0, 600), asset ? [asset duration] : AVCMTimeMake(0, 600));
        _shouldOptimizeForNetworkUse = YES;
    }
    return self;
}

- (void)dealloc {
    [_asset release];
    [_presetName release];
    [_outputURL release];
    [_outputFileType release];
    [_error release];
    [super dealloc];
}

- (AVAsset *)asset { return _asset; }
- (AVString *)presetName { return _presetName; }
- (id)outputURL { return _outputURL; }

- (void)setOutputURL:(id)url {
    id nv = [url retain];
    [_outputURL release];
    _outputURL = nv;
}

- (AVString *)outputFileType { return _outputFileType; }

- (void)setOutputFileType:(id)fileType {
    AVString *ft = av_coerce_string(fileType, AVFileTypeMPEG4);
    BOOL owned = (ft != fileType && ft != AVFileTypeMPEG4);
    [_outputFileType release];
    _outputFileType = owned ? ft : [ft retain];
}

- (AVAssetExportSessionStatus)status { return _status; }
- (float)progress { return _progress; }
- (id)error { return _error; }
- (CMTimeRange)timeRange { return _timeRange; }
- (void)setTimeRange:(CMTimeRange)range { _timeRange = range; }
- (BOOL)shouldOptimizeForNetworkUse { return _shouldOptimizeForNetworkUse; }
- (void)setShouldOptimizeForNetworkUse:(BOOL)flag { _shouldOptimizeForNetworkUse = flag; }

- (AVArray *)supportedFileTypes {
    return [AVURLAsset audiovisualTypes];
}

- (void)exportSynchronously {
    const char *out_path = av_extract_cstr(_outputURL);
    if (out_path && out_path[0]) {
        /* Emit minimal valid ISO-BMFF ftyp + moov/mvhd header so file consumers can stat/open */
        static const uint8_t minimal_mp4[] = {
            0x00,0x00,0x00,0x14, 'f','t','y','p', 'm','p','4','2', 0x00,0x00,0x00,0x00, 'm','p','4','2',
            0x00,0x00,0x00,0x24, 'm','o','o','v',
            0x00,0x00,0x00,0x1C, 'm','v','h','d', 0x00,0x00,0x00,0x00,
            0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
            0x00,0x00,0x02,0x58, /* timescale = 600 */
            0x00,0x00,0x17,0x70  /* duration = 6000 (10s) */
        };
        FILE *fp = fopen(out_path, "wb");
        if (fp) {
            fwrite(minimal_mp4, 1, sizeof(minimal_mp4), fp);
            fclose(fp);
        }
    }
    _progress = 1.0f;
    _status = AVAssetExportSessionStatusCompleted;
}

- (void)exportAsynchronouslyWithCompletionHandler:(void (*)(void))handler {
    [self exportSynchronously];
    if (handler) handler();
}

- (void)cancelExport {
    _status = AVAssetExportSessionStatusCancelled;
}

@end

/* =========================================================================
 * Playback & Layer Classes
 * ========================================================================= */
@implementation AVPlayerItemOutput

- (CMTime)itemTimeForHostTime:(double)hostTimeInSeconds {
    return AVCMTimeMake((int64_t)(hostTimeInSeconds * 600.0), 600);
}

- (BOOL)suppressesPlayerRendering { return _suppressesPlayerRendering; }
- (void)setSuppressesPlayerRendering:(BOOL)flag { _suppressesPlayerRendering = flag; }

@end

@implementation AVPlayerItemVideoOutput

- (id)initWithPixelBufferAttributes:(id)pixelBufferAttributes {
    self = [super init];
    if (self) {
        _pixelBufferAttributes = [pixelBufferAttributes retain];
    }
    return self;
}

- (id)initWithOutputSettings:(id)outputSettings {
    return [self initWithPixelBufferAttributes:outputSettings];
}

- (void)dealloc {
    [_pixelBufferAttributes release];
    [super dealloc];
}

- (BOOL)hasNewPixelBufferForItemTime:(CMTime)itemTime {
    (void)itemTime;
    return NO;
}

- (CVPixelBufferRef)copyPixelBufferForItemTime:(CMTime)itemTime itemTimeForDisplay:(CMTime *)outItemTimeForDisplay {
    if (outItemTimeForDisplay) *outItemTimeForDisplay = itemTime;
    return NULL;
}

@end

@implementation AVPlayerItem

+ (AVPlayerItem *)playerItemWithURL:(id)URL {
    return [[[self alloc] initWithURL:URL] autorelease];
}

+ (AVPlayerItem *)playerItemWithAsset:(AVAsset *)asset {
    return [[[self alloc] initWithAsset:asset] autorelease];
}

- (id)initWithURL:(id)URL {
    AVURLAsset *asset = [[AVURLAsset alloc] initWithURL:URL options:nil];
    id res = [self initWithAsset:asset];
    [asset release];
    return res;
}

- (id)initWithAsset:(AVAsset *)asset {
    self = [super init];
    if (self) {
        _asset = [asset retain];
        _status = asset ? AVPlayerItemStatusReadyToPlay : AVPlayerItemStatusUnknown;
        _currentTime = AVCMTimeMake(0, 600);
        _presentationSize.width = 1920.0;
        _presentationSize.height = 1080.0;
        if (asset) {
            AVArray *vt = [asset tracksWithMediaType:AVMediaTypeVideo];
            if ([vt count] > 0) {
                _presentationSize = [(AVAssetTrack *)[vt firstObject] naturalSize];
            }
        }
        _outputs = [[AVArray alloc] init];
    }
    return self;
}

- (void)dealloc {
    [_asset release];
    [_outputs release];
    [_videoComposition release];
    [_error release];
    [super dealloc];
}

- (AVAsset *)asset { return _asset; }
- (AVPlayerItemStatus)status { return _status; }
- (CMTime)duration { return _asset ? [_asset duration] : AVCMTimeMake(0, 600); }
- (CMTime)currentTime { return _currentTime; }
- (CGSize)presentationSize { return _presentationSize; }
- (AVArray *)tracks { return _asset ? [_asset tracks] : [AVArray array]; }
- (AVArray *)outputs { return _outputs; }
- (id)videoComposition { return _videoComposition; }

- (void)setVideoComposition:(id)vc {
    id nv = [vc retain];
    [_videoComposition release];
    _videoComposition = nv;
}

- (id)error { return _error; }
- (BOOL)isPlaybackLikelyToKeepUp { return YES; }
- (BOOL)isPlaybackBufferFull { return YES; }
- (BOOL)isPlaybackBufferEmpty { return NO; }

- (void)seekToTime:(CMTime)time {
    CMTime dur = [self duration];
    double s = AVCMTimeGetSeconds(time);
    double d = AVCMTimeGetSeconds(dur);
    if (s < 0.0) s = 0.0;
    if (d > 0.0 && s > d) s = d;
    int32_t ts = time.timescale > 0 ? time.timescale : 600;
    _currentTime = AVCMTimeMake((int64_t)(s * ts), ts);
}

- (void)seekToTime:(CMTime)time toleranceBefore:(CMTime)before toleranceAfter:(CMTime)after {
    (void)before;
    (void)after;
    [self seekToTime:time];
}

- (void)addOutput:(AVPlayerItemOutput *)output {
    [_outputs addObject:output];
}

- (void)removeOutput:(AVPlayerItemOutput *)output {
    [_outputs removeObject:output];
}

@end

@implementation AVPlayer

+ (AVPlayer *)playerWithURL:(id)URL {
    return [[[self alloc] initWithURL:URL] autorelease];
}

+ (AVPlayer *)playerWithPlayerItem:(AVPlayerItem *)item {
    return [[[self alloc] initWithPlayerItem:item] autorelease];
}

- (id)init {
    return [self initWithPlayerItem:nil];
}

- (id)initWithURL:(id)URL {
    AVPlayerItem *item = [[AVPlayerItem alloc] initWithURL:URL];
    id res = [self initWithPlayerItem:item];
    [item release];
    return res;
}

- (id)initWithPlayerItem:(AVPlayerItem *)item {
    self = [super init];
    if (self) {
        _currentItem = [item retain];
        _rate = 0.0f;
        _volume = 1.0f;
        _muted = NO;
        _status = AVPlayerStatusReadyToPlay;
        _timeControlStatus = AVPlayerTimeControlStatusPaused;
        _actionAtItemEnd = 1;
        _allowsExternalPlayback = NO;
    }
    return self;
}

- (void)dealloc {
    [_currentItem release];
    [_error release];
    [super dealloc];
}

- (AVPlayerItem *)currentItem { return _currentItem; }

- (void)replaceCurrentItemWithPlayerItem:(AVPlayerItem *)item {
    AVPlayerItem *nv = [item retain];
    [_currentItem release];
    _currentItem = nv;
}

- (float)rate { return _rate; }

- (void)setRate:(float)rate {
    _rate = rate;
    _timeControlStatus = (rate > 0.0f) ? AVPlayerTimeControlStatusPlaying : AVPlayerTimeControlStatusPaused;
}

- (float)volume { return _volume; }
- (void)setVolume:(float)volume { _volume = volume; }
- (BOOL)isMuted { return _muted; }
- (void)setMuted:(BOOL)muted { _muted = muted; }
- (AVPlayerStatus)status { return _status; }
- (AVPlayerTimeControlStatus)timeControlStatus { return _timeControlStatus; }
- (id)error { return _error; }

- (void)play {
    [self setRate:1.0f];
}

- (void)pause {
    [self setRate:0.0f];
}

- (void)playImmediatelyAtRate:(float)rate {
    [self setRate:rate];
}

- (CMTime)currentTime {
    return _currentItem ? [_currentItem currentTime] : AVCMTimeMake(0, 600);
}

- (void)seekToTime:(CMTime)time {
    if (_currentItem) [_currentItem seekToTime:time];
}

- (void)seekToTime:(CMTime)time toleranceBefore:(CMTime)before toleranceAfter:(CMTime)after {
    if (_currentItem) [_currentItem seekToTime:time toleranceBefore:before toleranceAfter:after];
}

@end

@implementation AVQueuePlayer

+ (AVQueuePlayer *)queuePlayerWithItems:(AVArray *)items {
    return [[[self alloc] initWithItems:items] autorelease];
}

- (id)initWithItems:(AVArray *)items {
    AVPlayerItem *first = (items && [items count] > 0) ? (AVPlayerItem *)[items firstObject] : nil;
    self = [super initWithPlayerItem:first];
    if (self) {
        _queue = [[AVArray alloc] init];
        if (items) {
            NSUInteger n = [items count];
            for (NSUInteger i = 0; i < n; i++) {
                [_queue addObject:[items objectAtIndex:i]];
            }
        }
    }
    return self;
}

- (void)dealloc {
    [_queue release];
    [super dealloc];
}

- (AVArray *)items { return _queue; }

- (void)advanceToNextItem {
    if ([_queue count] > 0) {
        [_queue removeObject:[_queue firstObject]];
    }
    [self replaceCurrentItemWithPlayerItem:(AVPlayerItem *)[_queue firstObject]];
}

- (BOOL)canInsertItem:(AVPlayerItem *)item afterItem:(AVPlayerItem *)afterItem {
    (void)afterItem;
    return item != nil && ![_queue containsObject:item];
}

- (void)insertItem:(AVPlayerItem *)item afterItem:(AVPlayerItem *)afterItem {
    (void)afterItem;
    if (!item || [_queue containsObject:item]) return;
    [_queue addObject:item];
    if (!_currentItem) {
        [self replaceCurrentItemWithPlayerItem:item];
    }
}

- (void)removeItem:(AVPlayerItem *)item {
    [_queue removeObject:item];
    if (_currentItem == item) {
        [self replaceCurrentItemWithPlayerItem:(AVPlayerItem *)[_queue firstObject]];
    }
}

- (void)removeAllItems {
    [_queue removeAllObjects];
    [self replaceCurrentItemWithPlayerItem:nil];
}

@end

@implementation AVPlayerLayer

+ (AVPlayerLayer *)playerLayerWithPlayer:(AVPlayer *)player {
    AVPlayerLayer *layer = [[self alloc] init];
    [layer setPlayer:player];
    return [layer autorelease];
}

- (id)init {
    self = [super init];
    if (self) {
        avf_ensure_initialized();
        _videoGravity = [AVLayerVideoGravityResizeAspect retain];
        _bounds.origin.x = 0.0;
        _bounds.origin.y = 0.0;
        _bounds.size.width = 640.0;
        _bounds.size.height = 360.0;
        _frame = _bounds;
        _readyForDisplay = YES;
    }
    return self;
}

- (void)dealloc {
    [_player release];
    [_videoGravity release];
    [super dealloc];
}

- (AVPlayer *)player { return _player; }

- (void)setPlayer:(AVPlayer *)player {
    AVPlayer *nv = [player retain];
    [_player release];
    _player = nv;
}

- (AVString *)videoGravity { return _videoGravity; }

- (void)setVideoGravity:(id)gravity {
    AVString *gv = av_coerce_string(gravity, AVLayerVideoGravityResizeAspect);
    BOOL owned = (gv != gravity && gv != AVLayerVideoGravityResizeAspect);
    [_videoGravity release];
    _videoGravity = owned ? gv : [gv retain];
}

- (CGRect)bounds { return _bounds; }
- (void)setBounds:(CGRect)bounds { _bounds = bounds; }
- (CGRect)frame { return _frame; }
- (void)setFrame:(CGRect)frame { _frame = frame; _bounds.size = frame.size; }
- (BOOL)isReadyForDisplay { return _readyForDisplay; }

- (CGRect)videoRect {
    CGSize aspect = { 16.0, 9.0 };
    if (_player && [_player currentItem]) {
        CGSize ps = [[_player currentItem] presentationSize];
        if (ps.width > 0.0 && ps.height > 0.0) aspect = ps;
    }
    if ([_videoGravity isEqualToString:AVLayerVideoGravityResize]) {
        return _bounds;
    }
    return AVMakeRectWithAspectRatioInsideRect(aspect, _bounds);
}

@end

@implementation AVPlayerCaptionLayer

+ (AVPlayerCaptionLayer *)captionLayerWithPlayer:(AVPlayer *)player {
    AVPlayerCaptionLayer *l = [[self alloc] init];
    [l setPlayer:player];
    return [l autorelease];
}

- (void)dealloc {
    [_player release];
    [super dealloc];
}

- (AVPlayer *)player { return _player; }

- (void)setPlayer:(AVPlayer *)player {
    AVPlayer *nv = [player retain];
    [_player release];
    _player = nv;
}

- (CGRect)bounds { return _bounds; }
- (void)setBounds:(CGRect)bounds { _bounds = bounds; }
- (CGRect)frame { return _frame; }
- (void)setFrame:(CGRect)frame { _frame = frame; _bounds.size = frame.size; }

@end

/* =========================================================================
 * Video Composition Classes
 * ========================================================================= */
@implementation AVVideoCompositionLayerInstruction

- (id)init {
    self = [super init];
    if (self) {
        _trackID = 1;
        _startTransform = av_identity_transform();
        _endTransform = av_identity_transform();
        _startOpacity = 1.0f;
        _endOpacity = 1.0f;
    }
    return self;
}

- (int32_t)trackID { return _trackID; }

@end

@implementation AVMutableVideoCompositionLayerInstruction

+ (AVMutableVideoCompositionLayerInstruction *)videoCompositionLayerInstructionWithAssetTrack:(AVAssetTrack *)track {
    AVMutableVideoCompositionLayerInstruction *li = [[self alloc] init];
    if (track) [li setTrackID:[track trackID]];
    return [li autorelease];
}

+ (AVMutableVideoCompositionLayerInstruction *)videoCompositionLayerInstruction {
    return [[[self alloc] init] autorelease];
}

- (void)setTrackID:(int32_t)trackID { _trackID = trackID; }

- (void)setTransform:(CGAffineTransform)transform atTime:(CMTime)time {
    (void)time;
    _startTransform = transform;
    _endTransform = transform;
}

- (void)setTransformRampFromStartTransform:(CGAffineTransform)startTransform
                            toEndTransform:(CGAffineTransform)endTransform
                                 timeRange:(CMTimeRange)timeRange {
    (void)timeRange;
    _startTransform = startTransform;
    _endTransform = endTransform;
}

- (void)setOpacity:(float)opacity atTime:(CMTime)time {
    (void)time;
    _startOpacity = opacity;
    _endOpacity = opacity;
}

- (void)setOpacityRampFromStartOpacity:(float)startOpacity
                          toEndOpacity:(float)endOpacity
                             timeRange:(CMTimeRange)timeRange {
    (void)timeRange;
    _startOpacity = startOpacity;
    _endOpacity = endOpacity;
}

@end

@implementation AVVideoCompositionInstruction

- (id)init {
    self = [super init];
    if (self) {
        _timeRange = AVCMTimeRangeMake(AVCMTimeMake(0, 600), AVCMTimeMake(6000, 600));
        _layerInstructions = [[AVArray alloc] init];
        _enablePostProcessing = YES;
    }
    return self;
}

- (void)dealloc {
    [_layerInstructions release];
    [super dealloc];
}

- (CMTimeRange)timeRange { return _timeRange; }
- (AVArray *)layerInstructions { return _layerInstructions; }
- (BOOL)enablePostProcessing { return _enablePostProcessing; }

@end

@implementation AVMutableVideoCompositionInstruction

+ (AVMutableVideoCompositionInstruction *)videoCompositionInstruction {
    return [[[self alloc] init] autorelease];
}

- (void)setTimeRange:(CMTimeRange)timeRange { _timeRange = timeRange; }

- (void)setLayerInstructions:(AVArray *)layerInstructions {
    AVArray *nv = [layerInstructions retain];
    [_layerInstructions release];
    _layerInstructions = nv;
}

- (void)setEnablePostProcessing:(BOOL)flag { _enablePostProcessing = flag; }

@end

@implementation AVVideoComposition

- (id)init {
    self = [super init];
    if (self) {
        _renderSize.width = 1920.0;
        _renderSize.height = 1080.0;
        _frameDuration = AVCMTimeMake(10, 600); /* 60 fps */
        _renderScale = 1.0f;
        _instructions = [[AVArray alloc] init];
    }
    return self;
}

- (void)dealloc {
    [_instructions release];
    [super dealloc];
}

- (CGSize)renderSize { return _renderSize; }
- (CMTime)frameDuration { return _frameDuration; }
- (float)renderScale { return _renderScale; }
- (AVArray *)instructions { return _instructions; }

@end

@implementation AVMutableVideoComposition

+ (AVMutableVideoComposition *)videoComposition {
    return [[[self alloc] init] autorelease];
}

+ (AVMutableVideoComposition *)videoCompositionWithPropertiesOfAsset:(AVAsset *)asset {
    AVMutableVideoComposition *vc = [[self alloc] init];
    if (asset) {
        AVArray *vt = [asset tracksWithMediaType:AVMediaTypeVideo];
        if ([vt count] > 0) {
            AVAssetTrack *tr = (AVAssetTrack *)[vt firstObject];
            [vc setRenderSize:[tr naturalSize]];
            float fps = [tr nominalFrameRate];
            if (fps > 0.0f) {
                [vc setFrameDuration:AVCMTimeMake(1, (int32_t)llroundf(fps))];
            }
        }
    }
    return [vc autorelease];
}

- (void)setRenderSize:(CGSize)sz { _renderSize = sz; }
- (void)setFrameDuration:(CMTime)fd { _frameDuration = fd; }
- (void)setRenderScale:(float)scale { _renderScale = scale; }

- (void)setInstructions:(AVArray *)instructions {
    AVArray *nv = [instructions retain];
    [_instructions release];
    _instructions = nv;
}

@end

/* =========================================================================
 * Asset Writer Classes
 * ========================================================================= */
@implementation AVAssetWriterInput

+ (AVAssetWriterInput *)assetWriterInputWithMediaType:(id)mediaType outputSettings:(id)outputSettings {
    return [[[self alloc] initWithMediaType:mediaType outputSettings:outputSettings] autorelease];
}

- (id)initWithMediaType:(id)mediaType outputSettings:(id)outputSettings {
    self = [super init];
    if (self) {
        AVString *mt = av_coerce_string(mediaType, AVMediaTypeVideo);
        BOOL owned = (mt != mediaType && mt != AVMediaTypeVideo);
        _mediaType = owned ? mt : [mt retain];
        _outputSettings = [outputSettings retain];
        _readyForMoreMediaData = YES;
        _expectsMediaDataInRealTime = NO;
        _finished = NO;
        _transform = av_identity_transform();
        _metadata = [[AVArray alloc] init];
        _appendedSamples = 0;
    }
    return self;
}

- (void)dealloc {
    [_mediaType release];
    [_outputSettings release];
    [_metadata release];
    [super dealloc];
}

- (AVString *)mediaType { return _mediaType; }
- (id)outputSettings { return _outputSettings; }
- (BOOL)isReadyForMoreMediaData { return !_finished && _readyForMoreMediaData; }
- (BOOL)expectsMediaDataInRealTime { return _expectsMediaDataInRealTime; }
- (void)setExpectsMediaDataInRealTime:(BOOL)flag { _expectsMediaDataInRealTime = flag; }
- (CGAffineTransform)transform { return _transform; }
- (void)setTransform:(CGAffineTransform)xf { _transform = xf; }
- (AVArray *)metadata { return _metadata; }

- (void)setMetadata:(AVArray *)meta {
    AVArray *nv = [meta retain];
    [_metadata release];
    _metadata = nv;
}

- (BOOL)appendSampleBuffer:(CMSampleBufferRef)sampleBuffer {
    (void)sampleBuffer;
    if (_finished) return NO;
    _appendedSamples++;
    return YES;
}

- (void)markAsFinished {
    _finished = YES;
    _readyForMoreMediaData = NO;
}

@end

@implementation AVAssetWriterInputPixelBufferAdaptor

+ (AVAssetWriterInputPixelBufferAdaptor *)assetWriterInputPixelBufferAdaptorWithAssetWriterInput:(AVAssetWriterInput *)input
                                                                     sourcePixelBufferAttributes:(id)sourcePixelBufferAttributes {
    return [[[self alloc] initWithAssetWriterInput:input sourcePixelBufferAttributes:sourcePixelBufferAttributes] autorelease];
}

- (id)initWithAssetWriterInput:(AVAssetWriterInput *)input sourcePixelBufferAttributes:(id)sourcePixelBufferAttributes {
    self = [super init];
    if (self) {
        _input = [input retain];
        _sourcePixelBufferAttributes = [sourcePixelBufferAttributes retain];
        _appendedFrames = 0;
        _lastPresentationTime = AVCMTimeMake(0, 600);
    }
    return self;
}

- (void)dealloc {
    [_input release];
    [_sourcePixelBufferAttributes release];
    [super dealloc];
}

- (AVAssetWriterInput *)assetWriterInput { return _input; }
- (id)sourcePixelBufferAttributes { return _sourcePixelBufferAttributes; }
- (CVPixelBufferPoolRef)pixelBufferPool { return NULL; }

- (BOOL)appendPixelBuffer:(CVPixelBufferRef)pixelBuffer withPresentationTime:(CMTime)presentationTime {
    (void)pixelBuffer;
    if (!_input || ![_input isReadyForMoreMediaData]) return NO;
    _appendedFrames++;
    _lastPresentationTime = presentationTime;
    return YES;
}

- (NSUInteger)appendedFrameCount { return _appendedFrames; }

@end

@implementation AVAssetWriterInputMetadataAdaptor

+ (AVAssetWriterInputMetadataAdaptor *)assetWriterInputMetadataAdaptorWithAssetWriterInput:(AVAssetWriterInput *)input {
    return [[[self alloc] initWithAssetWriterInput:input] autorelease];
}

- (id)initWithAssetWriterInput:(AVAssetWriterInput *)input {
    self = [super init];
    if (self) {
        _input = [input retain];
        _appendedGroups = 0;
    }
    return self;
}

- (void)dealloc {
    [_input release];
    [super dealloc];
}

- (AVAssetWriterInput *)assetWriterInput { return _input; }

- (BOOL)appendTimedMetadataGroup:(AVTimedMetadataGroup *)timedMetadataGroup {
    if (!timedMetadataGroup || !_input || ![_input isReadyForMoreMediaData]) return NO;
    _appendedGroups++;
    return YES;
}

- (NSUInteger)appendedGroupCount { return _appendedGroups; }

@end

@implementation AVAssetWriter

+ (AVAssetWriter *)assetWriterWithURL:(id)outputURL fileType:(id)outputFileType error:(id *)outError {
    return [[[self alloc] initWithURL:outputURL fileType:outputFileType error:outError] autorelease];
}

- (id)initWithURL:(id)outputURL fileType:(id)outputFileType error:(id *)outError {
    if (outError) *outError = nil;
    if (!outputURL) return nil;
    self = [super init];
    if (self) {
        _outputURL = [outputURL retain];
        AVString *ft = av_coerce_string(outputFileType, AVFileTypeQuickTimeMovie);
        BOOL owned = (ft != outputFileType && ft != AVFileTypeQuickTimeMovie);
        _outputFileType = owned ? ft : [ft retain];
        _status = AVAssetWriterStatusUnknown;
        _inputs = [[AVArray alloc] init];
        _metadata = [[AVArray alloc] init];
        _shouldOptimizeForNetworkUse = NO;
        _sessionStartTime = AVCMTimeMake(0, 600);
    }
    return self;
}

- (void)dealloc {
    [_outputURL release];
    [_outputFileType release];
    [_error release];
    [_inputs release];
    [_metadata release];
    [super dealloc];
}

- (id)outputURL { return _outputURL; }
- (AVString *)outputFileType { return _outputFileType; }
- (AVAssetWriterStatus)status { return _status; }
- (id)error { return _error; }
- (AVArray *)inputs { return _inputs; }
- (AVArray *)metadata { return _metadata; }

- (void)setMetadata:(AVArray *)meta {
    AVArray *nv = [meta retain];
    [_metadata release];
    _metadata = nv;
}

- (BOOL)shouldOptimizeForNetworkUse { return _shouldOptimizeForNetworkUse; }
- (void)setShouldOptimizeForNetworkUse:(BOOL)flag { _shouldOptimizeForNetworkUse = flag; }

- (BOOL)canApplyOutputSettings:(id)outputSettings forMediaType:(id)mediaType {
    (void)outputSettings;
    (void)mediaType;
    return YES;
}

- (BOOL)canAddInput:(AVAssetWriterInput *)input {
    return (input != nil && _status == AVAssetWriterStatusUnknown) ? YES : NO;
}

- (void)addInput:(AVAssetWriterInput *)input {
    if ([self canAddInput:input]) {
        [_inputs addObject:input];
    }
}

- (BOOL)startWriting {
    if (_status != AVAssetWriterStatusUnknown) return NO;
    _status = AVAssetWriterStatusWriting;
    return YES;
}

- (void)startSessionAtSourceTime:(CMTime)startTime {
    _sessionStartTime = startTime;
}

- (void)endSessionAtSourceTime:(CMTime)endTime {
    (void)endTime;
}

- (void)cancelWriting {
    _status = AVAssetWriterStatusCancelled;
}

- (BOOL)finishWriting {
    if (_status != AVAssetWriterStatusWriting) return NO;
    const char *out_path = av_extract_cstr(_outputURL);
    if (out_path && out_path[0]) {
        static const uint8_t minimal_mov[] = {
            0x00,0x00,0x00,0x14, 'f','t','y','p', 'q','t',' ',' ', 0x20,0x05,0x03,0x00, 'q','t',' ',' ',
            0x00,0x00,0x00,0x24, 'm','o','o','v',
            0x00,0x00,0x00,0x1C, 'm','v','h','d', 0x00,0x00,0x00,0x00,
            0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
            0x00,0x00,0x02,0x58,
            0x00,0x00,0x02,0x58
        };
        FILE *fp = fopen(out_path, "wb");
        if (fp) {
            fwrite(minimal_mov, 1, sizeof(minimal_mov), fp);
            fclose(fp);
        }
    }
    _status = AVAssetWriterStatusCompleted;
    return YES;
}

- (void)finishWritingWithCompletionHandler:(void (*)(void))handler {
    [self finishWriting];
    if (handler) handler();
}

@end

/* =========================================================================
 * Capture Classes (Headless-Safe Non-Crashing Defaults)
 * ========================================================================= */
@implementation AVCaptureDevice

+ (AVArray *)devices {
    return [AVArray array];
}

+ (AVArray *)devicesWithMediaType:(id)mediaType {
    (void)mediaType;
    return [AVArray array];
}

+ (AVCaptureDevice *)defaultDeviceWithMediaType:(id)mediaType {
    (void)mediaType;
    return nil;
}

+ (AVCaptureDevice *)defaultDeviceWithDeviceType:(id)deviceType mediaType:(id)mediaType position:(AVCaptureDevicePosition)position {
    (void)deviceType;
    (void)mediaType;
    (void)position;
    return nil;
}

+ (AVAuthorizationStatus)authorizationStatusForMediaType:(id)mediaType {
    (void)mediaType;
    return AVAuthorizationStatusDenied;
}

- (id)initWithUniqueID:(const char *)uid localizedName:(const char *)name deviceType:(AVString *)dtype position:(AVCaptureDevicePosition)pos {
    self = [super init];
    if (self) {
        _uniqueID = [[AVString alloc] initWithUTF8String:uid ? uid : "mock-cam-0"];
        _modelID = [[AVString alloc] initWithUTF8String:"WSL2MockCamera"];
        _localizedName = [[AVString alloc] initWithUTF8String:name ? name : "WSL2 Virtual Camera"];
        _deviceType = dtype ? [dtype retain] : [AVCaptureDeviceTypeBuiltInWideAngleCamera retain];
        _position = pos;
        _connected = NO;
    }
    return self;
}

- (void)dealloc {
    [_uniqueID release];
    [_modelID release];
    [_localizedName release];
    [_deviceType release];
    [super dealloc];
}

- (AVString *)uniqueID { return _uniqueID; }
- (AVString *)modelID { return _modelID; }
- (AVString *)localizedName { return _localizedName; }
- (AVString *)deviceType { return _deviceType; }
- (AVCaptureDevicePosition)position { return _position; }
- (BOOL)isConnected { return _connected; }

- (BOOL)hasMediaType:(id)mediaType {
    return mediaType && [mediaType isEqual:AVMediaTypeVideo];
}

@end

@implementation AVCaptureDeviceDiscoverySession

+ (AVCaptureDeviceDiscoverySession *)discoverySessionWithDeviceTypes:(id)deviceTypes
                                                           mediaType:(id)mediaType
                                                            position:(AVCaptureDevicePosition)position {
    (void)deviceTypes;
    (void)mediaType;
    (void)position;
    return [[[self alloc] init] autorelease];
}

- (id)init {
    self = [super init];
    if (self) {
        _devices = [[AVArray alloc] init];
    }
    return self;
}

- (void)dealloc {
    [_devices release];
    [super dealloc];
}

- (AVArray *)devices { return _devices; }
- (AVArray *)supportedMultiCamDeviceSets { return [AVArray array]; }

@end

@implementation AVCaptureInput

- (id)init {
    self = [super init];
    if (self) {
        _ports = [[AVArray alloc] init];
    }
    return self;
}

- (void)dealloc {
    [_ports release];
    [super dealloc];
}

- (AVArray *)ports { return _ports; }

@end

@implementation AVCaptureDeviceInput

+ (AVCaptureDeviceInput *)deviceInputWithDevice:(AVCaptureDevice *)device error:(id *)outError {
    if (!device) {
        if (outError) *outError = AVFoundationErrorDomain;
        return nil;
    }
    return [[[self alloc] initWithDevice:device error:outError] autorelease];
}

- (id)initWithDevice:(AVCaptureDevice *)device error:(id *)outError {
    if (outError) *outError = nil;
    if (!device) return nil;
    self = [super init];
    if (self) {
        _device = [device retain];
    }
    return self;
}

- (void)dealloc {
    [_device release];
    [super dealloc];
}

- (AVCaptureDevice *)device { return _device; }

@end

@implementation AVCaptureConnection

- (id)initWithOutput:(AVCaptureOutput *)output {
    self = [super init];
    if (self) {
        _inputPorts = [[AVArray alloc] init];
        _output = output;
        _enabled = YES;
        _active = YES;
        _videoOrientation = 1;
        _videoMirrored = NO;
    }
    return self;
}

- (void)dealloc {
    [_inputPorts release];
    [super dealloc];
}

- (AVArray *)inputPorts { return _inputPorts; }
- (AVCaptureOutput *)output { return _output; }
- (BOOL)isEnabled { return _enabled; }
- (void)setEnabled:(BOOL)flag { _enabled = flag; }
- (BOOL)isActive { return _active; }
- (BOOL)isVideoOrientationSupported { return YES; }
- (NSInteger)videoOrientation { return _videoOrientation; }
- (void)setVideoOrientation:(NSInteger)orientation { _videoOrientation = orientation; }
- (BOOL)isVideoMirroringSupported { return YES; }
- (BOOL)isVideoMirrored { return _videoMirrored; }
- (void)setVideoMirrored:(BOOL)flag { _videoMirrored = flag; }

@end

@implementation AVCaptureOutput

- (id)init {
    self = [super init];
    if (self) {
        _connections = [[AVArray alloc] init];
    }
    return self;
}

- (void)dealloc {
    [_connections release];
    [super dealloc];
}

- (AVArray *)connections { return _connections; }

- (AVCaptureConnection *)connectionWithMediaType:(id)mediaType {
    (void)mediaType;
    if ([_connections count] == 0) {
        AVCaptureConnection *c = [[AVCaptureConnection alloc] initWithOutput:self];
        [_connections addObject:c];
        [c release];
    }
    return (AVCaptureConnection *)[_connections firstObject];
}

@end

@implementation AVCaptureVideoDataOutput

- (id)init {
    self = [super init];
    if (self) {
        _alwaysDiscardsLateVideoFrames = YES;
    }
    return self;
}

- (void)dealloc {
    [_videoSettings release];
    [super dealloc];
}

- (id)videoSettings { return _videoSettings; }

- (void)setVideoSettings:(id)settings {
    id nv = [settings retain];
    [_videoSettings release];
    _videoSettings = nv;
}

- (BOOL)alwaysDiscardsLateVideoFrames { return _alwaysDiscardsLateVideoFrames; }
- (void)setAlwaysDiscardsLateVideoFrames:(BOOL)flag { _alwaysDiscardsLateVideoFrames = flag; }

- (void)setSampleBufferDelegate:(id)delegate queue:(void *)queue {
    _sampleBufferDelegate = delegate;
    _sampleBufferCallbackQueue = queue;
}

- (id)sampleBufferDelegate { return _sampleBufferDelegate; }
- (void *)sampleBufferCallbackQueue { return _sampleBufferCallbackQueue; }
- (AVArray *)availableVideoCVPixelFormatTypes { return [AVArray array]; }

- (AVArray *)availableVideoCodecTypes {
    id codecs[2] = { AVVideoCodecTypeH264, AVVideoCodecTypeHEVC };
    return [AVArray arrayWithObjects:codecs count:2];
}

@end

@implementation AVCaptureSession

- (id)init {
    self = [super init];
    if (self) {
        avf_ensure_initialized();
        _sessionPreset = [AVCaptureSessionPresetHigh retain];
        _inputs = [[AVArray alloc] init];
        _outputs = [[AVArray alloc] init];
        _connections = [[AVArray alloc] init];
        _running = NO;
        _interrupted = NO;
    }
    return self;
}

- (void)dealloc {
    [_sessionPreset release];
    [_inputs release];
    [_outputs release];
    [_connections release];
    [super dealloc];
}

- (AVString *)sessionPreset { return _sessionPreset; }

- (void)setSessionPreset:(id)preset {
    AVString *pr = av_coerce_string(preset, AVCaptureSessionPresetHigh);
    BOOL owned = (pr != preset && pr != AVCaptureSessionPresetHigh);
    [_sessionPreset release];
    _sessionPreset = owned ? pr : [pr retain];
}

- (BOOL)canSetSessionPreset:(id)preset {
    return preset != nil ? YES : NO;
}

- (AVArray *)inputs { return _inputs; }
- (AVArray *)outputs { return _outputs; }
- (AVArray *)connections { return _connections; }
- (BOOL)isRunning { return _running; }
- (BOOL)isInterrupted { return _interrupted; }

- (BOOL)canAddInput:(AVCaptureInput *)input {
    return input != nil && ![_inputs containsObject:input];
}

- (void)addInput:(AVCaptureInput *)input {
    if ([self canAddInput:input]) [_inputs addObject:input];
}

- (void)removeInput:(AVCaptureInput *)input {
    [_inputs removeObject:input];
}

- (BOOL)canAddOutput:(AVCaptureOutput *)output {
    return output != nil && ![_outputs containsObject:output];
}

- (void)addOutput:(AVCaptureOutput *)output {
    if ([self canAddOutput:output]) [_outputs addObject:output];
}

- (void)removeOutput:(AVCaptureOutput *)output {
    [_outputs removeObject:output];
}

- (void)beginConfiguration {}
- (void)commitConfiguration {}
- (void)startRunning { _running = YES; }
- (void)stopRunning { _running = NO; }

@end

/* =========================================================================
 * Mach-O / ELF Objective-C Class Symbol Exports (all 36 AV* classes)
 * ========================================================================= */
#define AV_DEFINE_OBJC_SYM(CLS) \
    void *OBJC_CLASS_$_##CLS = NULL; \
    void *OBJC_METACLASS_$_##CLS = NULL

AV_DEFINE_OBJC_SYM(AVAsset);
AV_DEFINE_OBJC_SYM(AVURLAsset);
AV_DEFINE_OBJC_SYM(AVComposition);
AV_DEFINE_OBJC_SYM(AVMutableComposition);
AV_DEFINE_OBJC_SYM(AVAssetTrack);
AV_DEFINE_OBJC_SYM(AVMutableCompositionTrack);
AV_DEFINE_OBJC_SYM(AVMetadataItem);
AV_DEFINE_OBJC_SYM(AVMutableMetadataItem);
AV_DEFINE_OBJC_SYM(AVTimedMetadataGroup);
AV_DEFINE_OBJC_SYM(AVAssetImageGenerator);
AV_DEFINE_OBJC_SYM(AVAssetExportSession);
AV_DEFINE_OBJC_SYM(AVPlayer);
AV_DEFINE_OBJC_SYM(AVQueuePlayer);
AV_DEFINE_OBJC_SYM(AVPlayerItem);
AV_DEFINE_OBJC_SYM(AVPlayerItemOutput);
AV_DEFINE_OBJC_SYM(AVPlayerItemVideoOutput);
AV_DEFINE_OBJC_SYM(AVPlayerLayer);
AV_DEFINE_OBJC_SYM(AVPlayerCaptionLayer);
AV_DEFINE_OBJC_SYM(AVVideoComposition);
AV_DEFINE_OBJC_SYM(AVMutableVideoComposition);
AV_DEFINE_OBJC_SYM(AVVideoCompositionInstruction);
AV_DEFINE_OBJC_SYM(AVMutableVideoCompositionInstruction);
AV_DEFINE_OBJC_SYM(AVVideoCompositionLayerInstruction);
AV_DEFINE_OBJC_SYM(AVMutableVideoCompositionLayerInstruction);
AV_DEFINE_OBJC_SYM(AVAssetWriter);
AV_DEFINE_OBJC_SYM(AVAssetWriterInput);
AV_DEFINE_OBJC_SYM(AVAssetWriterInputPixelBufferAdaptor);
AV_DEFINE_OBJC_SYM(AVAssetWriterInputMetadataAdaptor);
AV_DEFINE_OBJC_SYM(AVCaptureSession);
AV_DEFINE_OBJC_SYM(AVCaptureDevice);
AV_DEFINE_OBJC_SYM(AVCaptureDeviceDiscoverySession);
AV_DEFINE_OBJC_SYM(AVCaptureInput);
AV_DEFINE_OBJC_SYM(AVCaptureDeviceInput);
AV_DEFINE_OBJC_SYM(AVCaptureOutput);
AV_DEFINE_OBJC_SYM(AVCaptureVideoDataOutput);
AV_DEFINE_OBJC_SYM(AVCaptureConnection);

static int g_avf_init_done = 0;

void _avf_post_objc_init(void);

static void avf_ensure_initialized(void) {
    if (__atomic_load_n(&g_avf_init_done, __ATOMIC_SEQ_CST)) {
        return;
    }
    if (objc_getClass("AVString") == Nil) {
        return;
    }
    if (__atomic_exchange_n(&g_avf_init_done, 1, __ATOMIC_SEQ_CST)) {
        return;
    }

#define INIT_STR(VAR, LIT) VAR = av_make_immortal_string(LIT)
    INIT_STR(AVMediaTypeVideo, "vide");
    INIT_STR(AVMediaTypeAudio, "soun");
    INIT_STR(AVMediaTypeMetadata, "meta");
    INIT_STR(AVMediaTypeText, "text");
    INIT_STR(AVMediaTypeClosedCaption, "clcp");
    INIT_STR(AVMediaTypeSubtitle, "sbtl");
    INIT_STR(AVMediaTypeTimecode, "tmcd");

    INIT_STR(AVMediaCharacteristicContainsAlphaChannel, "AVMediaCharacteristicContainsAlphaChannel");
    INIT_STR(AVMediaCharacteristicVisual, "AVMediaCharacteristicVisual");
    INIT_STR(AVMediaCharacteristicAudible, "AVMediaCharacteristicAudible");

    INIT_STR(AVFileTypeQuickTimeMovie, "com.apple.quicktime-movie");
    INIT_STR(AVFileTypeMPEG4, "public.mpeg-4");
    INIT_STR(AVFileType3GPP, "public.3gpp");
    INIT_STR(AVFileTypeAppleM4V, "com.apple.m4v-video");

    INIT_STR(AVVideoCodecKey, "AVVideoCodecKey");
    INIT_STR(AVVideoWidthKey, "AVVideoWidthKey");
    INIT_STR(AVVideoHeightKey, "AVVideoHeightKey");
    INIT_STR(AVVideoCodecH264, "avc1");
    INIT_STR(AVVideoCodecTypeH264, "avc1");
    INIT_STR(AVVideoCodecTypeHEVC, "hvc1");
    INIT_STR(AVVideoCodecTypeHEVCWithAlpha, "muxa");
    INIT_STR(AVVideoCompressionPropertiesKey, "AVVideoCompressionPropertiesKey");
    INIT_STR(AVVideoAverageBitRateKey, "AverageBitRate");
    INIT_STR(AVVideoMaxKeyFrameIntervalKey, "MaxKeyFrameInterval");
    INIT_STR(AVVideoProfileLevelKey, "ProfileLevel");
    INIT_STR(AVVideoProfileLevelH264HighAutoLevel, "H264_High_AutoLevel");
    INIT_STR(AVVideoColorPropertiesKey, "ColorProperties");
    INIT_STR(AVVideoColorPrimariesKey, "ColorPrimaries");
    INIT_STR(AVVideoColorPrimaries_ITU_R_709_2, "ITU_R_709_2");
    INIT_STR(AVVideoTransferFunctionKey, "TransferFunction");
    INIT_STR(AVVideoTransferFunction_ITU_R_709_2, "ITU_R_709_2");
    INIT_STR(AVVideoYCbCrMatrixKey, "YCbCrMatrix");
    INIT_STR(AVVideoYCbCrMatrix_ITU_R_709_2, "ITU_R_709_2");

    INIT_STR(AVLayerVideoGravityResizeAspect, "AVLayerVideoGravityResizeAspect");
    INIT_STR(AVLayerVideoGravityResizeAspectFill, "AVLayerVideoGravityResizeAspectFill");
    INIT_STR(AVLayerVideoGravityResize, "AVLayerVideoGravityResize");

    INIT_STR(AVPlayerItemDidPlayToEndTimeNotification, "AVPlayerItemDidPlayToEndTimeNotification");
    INIT_STR(AVFoundationErrorDomain, "AVFoundationErrorDomain");
    INIT_STR(AVURLAssetOverrideFileTypeKey, "AVURLAssetOverrideFileTypeKey");
    INIT_STR(AVURLAssetPreferPreciseDurationAndTimingKey, "AVURLAssetPreferPreciseDurationAndTimingKey");

    INIT_STR(AVCaptureSessionPresetHigh, "AVCaptureSessionPresetHigh");
    INIT_STR(AVCaptureSessionPresetMedium, "AVCaptureSessionPresetMedium");
    INIT_STR(AVCaptureSessionPresetLow, "AVCaptureSessionPresetLow");
    INIT_STR(AVCaptureSessionPresetPhoto, "AVCaptureSessionPresetPhoto");

    INIT_STR(AVCaptureDeviceTypeBuiltInWideAngleCamera, "AVCaptureDeviceTypeBuiltInWideAngleCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInDualCamera, "AVCaptureDeviceTypeBuiltInDualCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInLiDARDepthCamera, "AVCaptureDeviceTypeBuiltInLiDARDepthCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInTelephotoCamera, "AVCaptureDeviceTypeBuiltInTelephotoCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInTripleCamera, "AVCaptureDeviceTypeBuiltInTripleCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInTrueDepthCamera, "AVCaptureDeviceTypeBuiltInTrueDepthCamera");
    INIT_STR(AVCaptureDeviceTypeBuiltInUltraWideCamera, "AVCaptureDeviceTypeBuiltInUltraWideCamera");
    INIT_STR(AVCaptureDeviceTypeContinuityCamera, "AVCaptureDeviceTypeContinuityCamera");
    INIT_STR(AVCaptureDeviceTypeDeskViewCamera, "AVCaptureDeviceTypeDeskViewCamera");
    INIT_STR(AVCaptureDeviceTypeExternal, "AVCaptureDeviceTypeExternal");
    INIT_STR(AVCaptureDeviceTypeExternalUnknown, "AVCaptureDeviceTypeExternalUnknown");

    INIT_STR(AVMetadataCommonIdentifierTitle, "common/title");
    INIT_STR(AVMetadataCommonIdentifierCreationDate, "common/creationDate");
    INIT_STR(AVMetadataFormatQuickTimeMetadata, "mdta");
    INIT_STR(AVMetadataKeySpaceCommon, "comn");
    INIT_STR(AVAssetExportPresetHighestQuality, "AVAssetExportPresetHighestQuality");
    INIT_STR(AVAssetExportPresetMediumQuality, "AVAssetExportPresetMediumQuality");
    INIT_STR(AVAssetExportPresetPassthrough, "AVAssetExportPresetPassthrough");
#undef INIT_STR

#define BIND_OBJC_SYM(CLS) do { \
    OBJC_CLASS_$_##CLS = (void *)objc_getClass(#CLS); \
    OBJC_METACLASS_$_##CLS = (void *)objc_getMetaClass(#CLS); \
} while (0)

    BIND_OBJC_SYM(AVAsset);
    BIND_OBJC_SYM(AVURLAsset);
    BIND_OBJC_SYM(AVComposition);
    BIND_OBJC_SYM(AVMutableComposition);
    BIND_OBJC_SYM(AVAssetTrack);
    BIND_OBJC_SYM(AVMutableCompositionTrack);
    BIND_OBJC_SYM(AVMetadataItem);
    BIND_OBJC_SYM(AVMutableMetadataItem);
    BIND_OBJC_SYM(AVTimedMetadataGroup);
    BIND_OBJC_SYM(AVAssetImageGenerator);
    BIND_OBJC_SYM(AVAssetExportSession);
    BIND_OBJC_SYM(AVPlayer);
    BIND_OBJC_SYM(AVQueuePlayer);
    BIND_OBJC_SYM(AVPlayerItem);
    BIND_OBJC_SYM(AVPlayerItemOutput);
    BIND_OBJC_SYM(AVPlayerItemVideoOutput);
    BIND_OBJC_SYM(AVPlayerLayer);
    BIND_OBJC_SYM(AVPlayerCaptionLayer);
    BIND_OBJC_SYM(AVVideoComposition);
    BIND_OBJC_SYM(AVMutableVideoComposition);
    BIND_OBJC_SYM(AVVideoCompositionInstruction);
    BIND_OBJC_SYM(AVMutableVideoCompositionInstruction);
    BIND_OBJC_SYM(AVVideoCompositionLayerInstruction);
    BIND_OBJC_SYM(AVMutableVideoCompositionLayerInstruction);
    BIND_OBJC_SYM(AVAssetWriter);
    BIND_OBJC_SYM(AVAssetWriterInput);
    BIND_OBJC_SYM(AVAssetWriterInputPixelBufferAdaptor);
    BIND_OBJC_SYM(AVAssetWriterInputMetadataAdaptor);
    BIND_OBJC_SYM(AVCaptureSession);
    BIND_OBJC_SYM(AVCaptureDevice);
    BIND_OBJC_SYM(AVCaptureDeviceDiscoverySession);
    BIND_OBJC_SYM(AVCaptureInput);
    BIND_OBJC_SYM(AVCaptureDeviceInput);
    BIND_OBJC_SYM(AVCaptureOutput);
    BIND_OBJC_SYM(AVCaptureVideoDataOutput);
    BIND_OBJC_SYM(AVCaptureConnection);
#undef BIND_OBJC_SYM
}

void _avf_post_objc_init(void) {
    avf_ensure_initialized();
}
