#ifndef AVFOUNDATION_ADDITIONS_H
#define AVFOUNDATION_ADDITIONS_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <objc/Object.h>
#include <objc/runtime.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef unsigned long NSUInteger;
typedef long NSInteger;

#ifndef CGFLOAT_DEFINED
#define CGFLOAT_DEFINED 1
typedef double CGFloat;
#endif

#ifndef CGGEOMETRY_TYPES_DEFINED
#define CGGEOMETRY_TYPES_DEFINED 1
typedef struct CGPoint {
    CGFloat x;
    CGFloat y;
} CGPoint;

typedef struct CGSize {
    CGFloat width;
    CGFloat height;
} CGSize;

typedef struct CGRect {
    CGPoint origin;
    CGSize size;
} CGRect;

typedef struct CGAffineTransform {
    CGFloat a, b, c, d;
    CGFloat tx, ty;
} CGAffineTransform;
#endif

#ifndef CMTIME_TYPES_DEFINED
#define CMTIME_TYPES_DEFINED 1
typedef int64_t CMTimeValue;
typedef int32_t CMTimeScale;
typedef int64_t CMTimeEpoch;
typedef uint32_t CMTimeFlags;

enum {
    kCMTimeFlags_Valid = 1UL << 0,
    kCMTimeFlags_HasBeenRounded = 1UL << 1,
    kCMTimeFlags_PositiveInfinity = 1UL << 2,
    kCMTimeFlags_NegativeInfinity = 1UL << 3,
    kCMTimeFlags_Indefinite = 1UL << 4
};

typedef struct CMTime {
    CMTimeValue value;
    CMTimeScale timescale;
    CMTimeFlags flags;
    CMTimeEpoch epoch;
} CMTime;

typedef struct CMTimeRange {
    CMTime start;
    CMTime duration;
} CMTimeRange;
#endif

typedef struct AVSyntheticCGImage *CGImageRef;
typedef void *CVPixelBufferRef;
typedef void *CVPixelBufferPoolRef;
typedef void *CMSampleBufferRef;

/* Status enumerations matching Apple AVFoundation SDK */
typedef NSInteger AVKeyValueStatus;
enum {
    AVKeyValueStatusUnknown = 0,
    AVKeyValueStatusLoading = 1,
    AVKeyValueStatusLoaded = 2,
    AVKeyValueStatusFailed = 3,
    AVKeyValueStatusCancelled = 4
};

typedef NSInteger AVPlayerStatus;
enum {
    AVPlayerStatusUnknown = 0,
    AVPlayerStatusReadyToPlay = 1,
    AVPlayerStatusFailed = 2
};

typedef NSInteger AVPlayerItemStatus;
enum {
    AVPlayerItemStatusUnknown = 0,
    AVPlayerItemStatusReadyToPlay = 1,
    AVPlayerItemStatusFailed = 2
};

typedef NSInteger AVPlayerTimeControlStatus;
enum {
    AVPlayerTimeControlStatusPaused = 0,
    AVPlayerTimeControlStatusWaitingToPlayAtSpecifiedRate = 1,
    AVPlayerTimeControlStatusPlaying = 2
};

typedef NSInteger AVAssetWriterStatus;
enum {
    AVAssetWriterStatusUnknown = 0,
    AVAssetWriterStatusWriting = 1,
    AVAssetWriterStatusCompleted = 2,
    AVAssetWriterStatusFailed = 3,
    AVAssetWriterStatusCancelled = 4
};

typedef NSInteger AVAssetExportSessionStatus;
enum {
    AVAssetExportSessionStatusUnknown = 0,
    AVAssetExportSessionStatusWaiting = 1,
    AVAssetExportSessionStatusExporting = 2,
    AVAssetExportSessionStatusCompleted = 3,
    AVAssetExportSessionStatusFailed = 4,
    AVAssetExportSessionStatusCancelled = 5
};

typedef NSInteger AVCaptureDevicePosition;
enum {
    AVCaptureDevicePositionUnspecified = 0,
    AVCaptureDevicePositionBack = 1,
    AVCaptureDevicePositionFront = 2
};

typedef NSInteger AVAuthorizationStatus;
enum {
    AVAuthorizationStatusNotDetermined = 0,
    AVAuthorizationStatusRestricted = 1,
    AVAuthorizationStatusDenied = 2,
    AVAuthorizationStatusAuthorized = 3
};

/* Inline CMTime helpers */
static inline CMTime AVCMTimeMake(int64_t value, int32_t timescale) {
    CMTime t;
    t.value = value;
    t.timescale = timescale;
    t.flags = (timescale > 0) ? kCMTimeFlags_Valid : 0;
    t.epoch = 0;
    return t;
}

static inline double AVCMTimeGetSeconds(CMTime time) {
    if ((time.flags & kCMTimeFlags_Valid) == 0 || time.timescale <= 0) {
        return 0.0;
    }
    return (double)time.value / (double)time.timescale;
}

static inline CMTimeRange AVCMTimeRangeMake(CMTime start, CMTime duration) {
    CMTimeRange r;
    r.start = start;
    r.duration = duration;
    return r;
}

/* C Function exported by AVFoundation (imported by TestResultsUI) */
CGRect AVMakeRectWithAspectRatioInsideRect(CGSize aspectRatio, CGRect boundingRect);

/* Synthetic CGImage helpers for test & headless callers */
size_t AVCGImageGetWidth(CGImageRef image);
size_t AVCGImageGetHeight(CGImageRef image);
void AVCGImageRelease(CGImageRef image);

/* Forward declarations */
@class AVBaseObject;
@class AVString;
@class AVURL;
@class AVArray;
@class AVAsset;
@class AVURLAsset;
@class AVComposition;
@class AVMutableComposition;
@class AVAssetTrack;
@class AVMutableCompositionTrack;
@class AVMetadataItem;
@class AVMutableMetadataItem;
@class AVTimedMetadataGroup;
@class AVAssetImageGenerator;
@class AVAssetExportSession;
@class AVPlayer;
@class AVQueuePlayer;
@class AVPlayerItem;
@class AVPlayerItemOutput;
@class AVPlayerItemVideoOutput;
@class AVPlayerLayer;
@class AVPlayerCaptionLayer;
@class AVVideoComposition;
@class AVMutableVideoComposition;
@class AVVideoCompositionInstruction;
@class AVMutableVideoCompositionInstruction;
@class AVVideoCompositionLayerInstruction;
@class AVMutableVideoCompositionLayerInstruction;
@class AVAssetWriter;
@class AVAssetWriterInput;
@class AVAssetWriterInputPixelBufferAdaptor;
@class AVAssetWriterInputMetadataAdaptor;
@class AVCaptureSession;
@class AVCaptureDevice;
@class AVCaptureDeviceDiscoverySession;
@class AVCaptureInput;
@class AVCaptureDeviceInput;
@class AVCaptureOutput;
@class AVCaptureVideoDataOutput;
@class AVCaptureConnection;

/* =========================================================================
 * Exported String Constants (all 45 Xcode 27.2 imports + 17 companions)
 * ========================================================================= */
extern AVString *AVMediaTypeVideo;
extern AVString *AVMediaTypeAudio;
extern AVString *AVMediaTypeMetadata;
extern AVString *AVMediaTypeText;
extern AVString *AVMediaTypeClosedCaption;
extern AVString *AVMediaTypeSubtitle;
extern AVString *AVMediaTypeTimecode;

extern AVString *AVMediaCharacteristicContainsAlphaChannel;
extern AVString *AVMediaCharacteristicVisual;
extern AVString *AVMediaCharacteristicAudible;

extern AVString *AVFileTypeQuickTimeMovie;
extern AVString *AVFileTypeMPEG4;
extern AVString *AVFileType3GPP;
extern AVString *AVFileTypeAppleM4V;

extern AVString *AVVideoCodecKey;
extern AVString *AVVideoWidthKey;
extern AVString *AVVideoHeightKey;
extern AVString *AVVideoCodecH264;
extern AVString *AVVideoCodecTypeH264;
extern AVString *AVVideoCodecTypeHEVC;
extern AVString *AVVideoCodecTypeHEVCWithAlpha;
extern AVString *AVVideoCompressionPropertiesKey;
extern AVString *AVVideoAverageBitRateKey;
extern AVString *AVVideoMaxKeyFrameIntervalKey;
extern AVString *AVVideoProfileLevelKey;
extern AVString *AVVideoProfileLevelH264HighAutoLevel;
extern AVString *AVVideoColorPropertiesKey;
extern AVString *AVVideoColorPrimariesKey;
extern AVString *AVVideoColorPrimaries_ITU_R_709_2;
extern AVString *AVVideoTransferFunctionKey;
extern AVString *AVVideoTransferFunction_ITU_R_709_2;
extern AVString *AVVideoYCbCrMatrixKey;
extern AVString *AVVideoYCbCrMatrix_ITU_R_709_2;

extern AVString *AVLayerVideoGravityResizeAspect;
extern AVString *AVLayerVideoGravityResizeAspectFill;
extern AVString *AVLayerVideoGravityResize;

extern AVString *AVPlayerItemDidPlayToEndTimeNotification;
extern AVString *AVFoundationErrorDomain;
extern AVString *AVURLAssetOverrideFileTypeKey;
extern AVString *AVURLAssetPreferPreciseDurationAndTimingKey;

extern AVString *AVCaptureSessionPresetHigh;
extern AVString *AVCaptureSessionPresetMedium;
extern AVString *AVCaptureSessionPresetLow;
extern AVString *AVCaptureSessionPresetPhoto;

extern AVString *AVCaptureDeviceTypeBuiltInWideAngleCamera;
extern AVString *AVCaptureDeviceTypeBuiltInDualCamera;
extern AVString *AVCaptureDeviceTypeBuiltInLiDARDepthCamera;
extern AVString *AVCaptureDeviceTypeBuiltInTelephotoCamera;
extern AVString *AVCaptureDeviceTypeBuiltInTripleCamera;
extern AVString *AVCaptureDeviceTypeBuiltInTrueDepthCamera;
extern AVString *AVCaptureDeviceTypeBuiltInUltraWideCamera;
extern AVString *AVCaptureDeviceTypeContinuityCamera;
extern AVString *AVCaptureDeviceTypeDeskViewCamera;
extern AVString *AVCaptureDeviceTypeExternal;
extern AVString *AVCaptureDeviceTypeExternalUnknown;

extern AVString *AVMetadataCommonIdentifierTitle;
extern AVString *AVMetadataCommonIdentifierCreationDate;
extern AVString *AVMetadataFormatQuickTimeMetadata;
extern AVString *AVMetadataKeySpaceCommon;
extern AVString *AVAssetExportPresetHighestQuality;
extern AVString *AVAssetExportPresetMediumQuality;
extern AVString *AVAssetExportPresetPassthrough;

/* =========================================================================
 * Lightweight Foundation-Compatible Base & Value Shims
 * ========================================================================= */
@interface AVBaseObject : Object {
@public
    int _retainCount;
    BOOL _immortal;
}
+ (id)alloc;
+ (id)allocWithZone:(void *)zone;
+ (id)new;
+ (Class)class;
+ (Class)superclass;
- (id)init;
- (id)retain;
- (oneway void)release;
- (id)autorelease;
- (NSUInteger)retainCount;
- (void)dealloc;
- (id)copy;
- (id)copyWithZone:(void *)zone;
- (BOOL)isKindOfClass:(Class)aClass;
- (BOOL)respondsToSelector:(SEL)aSelector;
- (const char *)UTF8String;
@end

@interface AVString : AVBaseObject {
@public
    char *_utf8;
    size_t _len;
}
+ (AVString *)stringWithUTF8String:(const char *)cstr;
- (id)initWithUTF8String:(const char *)cstr;
- (const char *)UTF8String;
- (const char *)cString;
- (NSUInteger)length;
- (BOOL)isEqual:(id)other;
- (BOOL)isEqualToString:(id)other;
@end

@interface AVURL : AVBaseObject {
    AVString *_path;
    AVString *_abs;
    BOOL _isFile;
}
+ (AVURL *)fileURLWithPath:(const char *)path;
+ (AVURL *)URLWithString:(const char *)urlStr;
- (id)initFileURLWithPath:(const char *)path;
- (id)initWithString:(const char *)urlStr;
- (AVString *)path;
- (AVString *)absoluteString;
- (const char *)fileSystemRepresentation;
- (BOOL)isFileURL;
@end

@interface AVArray : AVBaseObject {
    id *_items;
    NSUInteger _count;
    NSUInteger _cap;
}
+ (AVArray *)array;
+ (AVArray *)arrayWithObject:(id)obj;
+ (AVArray *)arrayWithObjects:(const id *)objs count:(NSUInteger)cnt;
- (NSUInteger)count;
- (id)objectAtIndex:(NSUInteger)idx;
- (id)firstObject;
- (id)lastObject;
- (BOOL)containsObject:(id)obj;
- (void)addObject:(id)obj;
- (void)removeObject:(id)obj;
- (void)removeAllObjects;
@end

/* =========================================================================
 * Metadata Classes
 * ========================================================================= */
@interface AVMetadataItem : AVBaseObject {
    AVString *_identifier;
    id _key;
    AVString *_keySpace;
    id _value;
    CMTime _time;
    CMTime _duration;
}
+ (AVArray *)metadataItemsFromArray:(AVArray *)items withKey:(id)key keySpace:(id)keySpace;
+ (AVArray *)metadataItemsFromArray:(AVArray *)items filteredByIdentifier:(id)identifier;
- (AVString *)identifier;
- (id)key;
- (AVString *)keySpace;
- (id)value;
- (AVString *)stringValue;
- (CMTime)time;
- (CMTime)duration;
@end

@interface AVMutableMetadataItem : AVMetadataItem
+ (AVMutableMetadataItem *)metadataItem;
- (void)setIdentifier:(AVString *)identifier;
- (void)setKey:(id)key;
- (void)setKeySpace:(AVString *)keySpace;
- (void)setValue:(id)value;
- (void)setTime:(CMTime)time;
- (void)setDuration:(CMTime)duration;
@end

@interface AVTimedMetadataGroup : AVBaseObject {
    AVArray *_items;
    CMTimeRange _timeRange;
}
- (id)initWithItems:(AVArray *)items timeRange:(CMTimeRange)timeRange;
- (AVArray *)items;
- (CMTimeRange)timeRange;
@end

/* =========================================================================
 * Asset & Track Introspection Classes
 * ========================================================================= */
@interface AVAssetTrack : AVBaseObject {
    AVAsset *_asset;
    int32_t _trackID;
    AVString *_mediaType;
    CGSize _naturalSize;
    CGAffineTransform _preferredTransform;
    float _preferredVolume;
    float _nominalFrameRate;
    float _estimatedDataRate;
    CMTimeRange _timeRange;
    int32_t _naturalTimeScale;
    BOOL _enabled;
    BOOL _selfContained;
    BOOL _playable;
    BOOL _hasAlpha;
    AVArray *_commonMetadata;
    AVArray *_formatDescriptions;
}
- (id)initWithAsset:(AVAsset *)asset trackID:(int32_t)trackID mediaType:(AVString *)mediaType duration:(CMTime)duration;
- (AVAsset *)asset;
- (int32_t)trackID;
- (AVString *)mediaType;
- (CGSize)naturalSize;
- (void)setNaturalSize:(CGSize)sz;
- (CGAffineTransform)preferredTransform;
- (void)setPreferredTransform:(CGAffineTransform)xf;
- (float)preferredVolume;
- (float)nominalFrameRate;
- (void)setNominalFrameRate:(float)fps;
- (float)estimatedDataRate;
- (CMTimeRange)timeRange;
- (int32_t)naturalTimeScale;
- (BOOL)isEnabled;
- (BOOL)isSelfContained;
- (BOOL)isPlayable;
- (void)setHasAlpha:(BOOL)flag;
- (BOOL)hasMediaCharacteristic:(id)mediaCharacteristic;
- (AVArray *)commonMetadata;
- (AVArray *)metadata;
- (AVArray *)formatDescriptions;
@end

@interface AVMutableCompositionTrack : AVAssetTrack
- (BOOL)insertTimeRange:(CMTimeRange)timeRange ofTrack:(AVAssetTrack *)track atTime:(CMTime)startTime error:(id *)outError;
@end

@interface AVAsset : AVBaseObject {
    CMTime _duration;
    float _preferredRate;
    float _preferredVolume;
    CGAffineTransform _preferredTransform;
    BOOL _playable;
    BOOL _exportable;
    BOOL _readable;
    BOOL _composable;
    BOOL _hasProtectedContent;
    AVArray *_tracks;
    AVArray *_commonMetadata;
    BOOL _cancelledLoading;
}
+ (id)assetWithURL:(id)URL;
- (CMTime)duration;
- (float)preferredRate;
- (float)preferredVolume;
- (CGAffineTransform)preferredTransform;
- (BOOL)isPlayable;
- (BOOL)isExportable;
- (BOOL)isReadable;
- (BOOL)isComposable;
- (BOOL)hasProtectedContent;
- (AVArray *)tracks;
- (AVArray *)tracksWithMediaType:(id)mediaType;
- (AVArray *)tracksWithMediaCharacteristic:(id)mediaCharacteristic;
- (AVAssetTrack *)trackWithTrackID:(int32_t)trackID;
- (AVArray *)commonMetadata;
- (AVArray *)metadata;
- (AVArray *)availableMetadataFormats;
- (AVArray *)metadataForFormat:(id)format;
- (AVKeyValueStatus)statusOfValueForKey:(id)key error:(id *)outError;
- (void)loadValuesAsynchronouslyForKeys:(id)keys completionHandler:(void (*)(void))handler;
- (void)cancelLoading;
@end

@interface AVURLAsset : AVAsset {
    id _URL;
    id _options;
}
+ (AVURLAsset *)URLAssetWithURL:(id)URL options:(id)options;
+ (AVArray *)audiovisualTypes;
+ (AVArray *)audiovisualMIMETypes;
+ (BOOL)isPlayableExtendedMIMEType:(id)extendedMIMEType;
- (id)initWithURL:(id)URL options:(id)options;
- (id)URL;
@end

@interface AVComposition : AVAsset {
    CGSize _naturalSize;
}
- (CGSize)naturalSize;
@end

@interface AVMutableComposition : AVComposition
+ (AVMutableComposition *)composition;
- (AVMutableCompositionTrack *)addMutableTrackWithMediaType:(id)mediaType preferredTrackID:(int32_t)preferredTrackID;
- (void)removeTrack:(AVAssetTrack *)track;
- (BOOL)insertTimeRange:(CMTimeRange)timeRange ofAsset:(AVAsset *)asset atTime:(CMTime)startTime error:(id *)outError;
@end

/* =========================================================================
 * Thumbnail Generation & Export Classes
 * ========================================================================= */
@interface AVAssetImageGenerator : AVBaseObject {
    AVAsset *_asset;
    BOOL _appliesPreferredTrackTransform;
    CGSize _maximumSize;
    CMTime _requestedTimeToleranceBefore;
    CMTime _requestedTimeToleranceAfter;
}
+ (AVAssetImageGenerator *)assetImageGeneratorWithAsset:(AVAsset *)asset;
- (id)initWithAsset:(AVAsset *)asset;
- (AVAsset *)asset;
- (BOOL)appliesPreferredTrackTransform;
- (void)setAppliesPreferredTrackTransform:(BOOL)flag;
- (CGSize)maximumSize;
- (void)setMaximumSize:(CGSize)sz;
- (CMTime)requestedTimeToleranceBefore;
- (void)setRequestedTimeToleranceBefore:(CMTime)t;
- (CMTime)requestedTimeToleranceAfter;
- (void)setRequestedTimeToleranceAfter:(CMTime)t;
- (CGImageRef)copyCGImageAtTime:(CMTime)requestedTime actualTime:(CMTime *)actualTime error:(id *)outError;
- (void)cancelAllCGImageGeneration;
@end

@interface AVAssetExportSession : AVBaseObject {
    AVAsset *_asset;
    AVString *_presetName;
    id _outputURL;
    AVString *_outputFileType;
    AVAssetExportSessionStatus _status;
    float _progress;
    id _error;
    CMTimeRange _timeRange;
    BOOL _shouldOptimizeForNetworkUse;
}
+ (AVAssetExportSession *)exportSessionWithAsset:(AVAsset *)asset presetName:(id)presetName;
+ (AVArray *)allExportPresets;
+ (AVArray *)exportPresetsCompatibleWithAsset:(AVAsset *)asset;
- (id)initWithAsset:(AVAsset *)asset presetName:(id)presetName;
- (AVAsset *)asset;
- (AVString *)presetName;
- (id)outputURL;
- (void)setOutputURL:(id)url;
- (AVString *)outputFileType;
- (void)setOutputFileType:(id)fileType;
- (AVAssetExportSessionStatus)status;
- (float)progress;
- (id)error;
- (CMTimeRange)timeRange;
- (void)setTimeRange:(CMTimeRange)range;
- (BOOL)shouldOptimizeForNetworkUse;
- (void)setShouldOptimizeForNetworkUse:(BOOL)flag;
- (AVArray *)supportedFileTypes;
- (void)exportSynchronously;
- (void)exportAsynchronouslyWithCompletionHandler:(void (*)(void))handler;
- (void)cancelExport;
@end

/* =========================================================================
 * Playback & Layer Classes
 * ========================================================================= */
@interface AVPlayerItemOutput : AVBaseObject {
    BOOL _suppressesPlayerRendering;
}
- (CMTime)itemTimeForHostTime:(double)hostTimeInSeconds;
- (BOOL)suppressesPlayerRendering;
- (void)setSuppressesPlayerRendering:(BOOL)flag;
@end

@interface AVPlayerItemVideoOutput : AVPlayerItemOutput {
    id _pixelBufferAttributes;
}
- (id)initWithPixelBufferAttributes:(id)pixelBufferAttributes;
- (id)initWithOutputSettings:(id)outputSettings;
- (BOOL)hasNewPixelBufferForItemTime:(CMTime)itemTime;
- (CVPixelBufferRef)copyPixelBufferForItemTime:(CMTime)itemTime itemTimeForDisplay:(CMTime *)outItemTimeForDisplay;
@end

@interface AVPlayerItem : AVBaseObject {
    AVAsset *_asset;
    AVPlayerItemStatus _status;
    CMTime _currentTime;
    CGSize _presentationSize;
    AVArray *_outputs;
    id _videoComposition;
    id _error;
}
+ (AVPlayerItem *)playerItemWithURL:(id)URL;
+ (AVPlayerItem *)playerItemWithAsset:(AVAsset *)asset;
- (id)initWithURL:(id)URL;
- (id)initWithAsset:(AVAsset *)asset;
- (AVAsset *)asset;
- (AVPlayerItemStatus)status;
- (CMTime)duration;
- (CMTime)currentTime;
- (CGSize)presentationSize;
- (AVArray *)tracks;
- (AVArray *)outputs;
- (id)videoComposition;
- (void)setVideoComposition:(id)vc;
- (id)error;
- (BOOL)isPlaybackLikelyToKeepUp;
- (BOOL)isPlaybackBufferFull;
- (BOOL)isPlaybackBufferEmpty;
- (void)seekToTime:(CMTime)time;
- (void)seekToTime:(CMTime)time toleranceBefore:(CMTime)before toleranceAfter:(CMTime)after;
- (void)addOutput:(AVPlayerItemOutput *)output;
- (void)removeOutput:(AVPlayerItemOutput *)output;
@end

@interface AVPlayer : AVBaseObject {
    AVPlayerItem *_currentItem;
    float _rate;
    float _volume;
    BOOL _muted;
    AVPlayerStatus _status;
    AVPlayerTimeControlStatus _timeControlStatus;
    NSInteger _actionAtItemEnd;
    BOOL _allowsExternalPlayback;
    id _error;
}
+ (AVPlayer *)playerWithURL:(id)URL;
+ (AVPlayer *)playerWithPlayerItem:(AVPlayerItem *)item;
- (id)initWithURL:(id)URL;
- (id)initWithPlayerItem:(AVPlayerItem *)item;
- (AVPlayerItem *)currentItem;
- (void)replaceCurrentItemWithPlayerItem:(AVPlayerItem *)item;
- (float)rate;
- (void)setRate:(float)rate;
- (float)volume;
- (void)setVolume:(float)volume;
- (BOOL)isMuted;
- (void)setMuted:(BOOL)muted;
- (AVPlayerStatus)status;
- (AVPlayerTimeControlStatus)timeControlStatus;
- (id)error;
- (void)play;
- (void)pause;
- (void)playImmediatelyAtRate:(float)rate;
- (CMTime)currentTime;
- (void)seekToTime:(CMTime)time;
- (void)seekToTime:(CMTime)time toleranceBefore:(CMTime)before toleranceAfter:(CMTime)after;
@end

@interface AVQueuePlayer : AVPlayer {
    AVArray *_queue;
}
+ (AVQueuePlayer *)queuePlayerWithItems:(AVArray *)items;
- (id)initWithItems:(AVArray *)items;
- (AVArray *)items;
- (void)advanceToNextItem;
- (BOOL)canInsertItem:(AVPlayerItem *)item afterItem:(AVPlayerItem *)afterItem;
- (void)insertItem:(AVPlayerItem *)item afterItem:(AVPlayerItem *)afterItem;
- (void)removeItem:(AVPlayerItem *)item;
- (void)removeAllItems;
@end

@interface AVPlayerLayer : AVBaseObject {
    AVPlayer *_player;
    AVString *_videoGravity;
    CGRect _bounds;
    CGRect _frame;
    BOOL _readyForDisplay;
}
+ (AVPlayerLayer *)playerLayerWithPlayer:(AVPlayer *)player;
- (AVPlayer *)player;
- (void)setPlayer:(AVPlayer *)player;
- (AVString *)videoGravity;
- (void)setVideoGravity:(id)gravity;
- (CGRect)bounds;
- (void)setBounds:(CGRect)bounds;
- (CGRect)frame;
- (void)setFrame:(CGRect)frame;
- (BOOL)isReadyForDisplay;
- (CGRect)videoRect;
@end

@interface AVPlayerCaptionLayer : AVBaseObject {
    AVPlayer *_player;
    CGRect _bounds;
    CGRect _frame;
}
+ (AVPlayerCaptionLayer *)captionLayerWithPlayer:(AVPlayer *)player;
- (AVPlayer *)player;
- (void)setPlayer:(AVPlayer *)player;
- (CGRect)bounds;
- (void)setBounds:(CGRect)bounds;
- (CGRect)frame;
- (void)setFrame:(CGRect)frame;
@end

/* =========================================================================
 * Video Composition Classes
 * ========================================================================= */
@interface AVVideoCompositionLayerInstruction : AVBaseObject {
    int32_t _trackID;
    CGAffineTransform _startTransform;
    CGAffineTransform _endTransform;
    float _startOpacity;
    float _endOpacity;
}
- (int32_t)trackID;
@end

@interface AVMutableVideoCompositionLayerInstruction : AVVideoCompositionLayerInstruction
+ (AVMutableVideoCompositionLayerInstruction *)videoCompositionLayerInstructionWithAssetTrack:(AVAssetTrack *)track;
+ (AVMutableVideoCompositionLayerInstruction *)videoCompositionLayerInstruction;
- (void)setTrackID:(int32_t)trackID;
- (void)setTransform:(CGAffineTransform)transform atTime:(CMTime)time;
- (void)setTransformRampFromStartTransform:(CGAffineTransform)startTransform
                            toEndTransform:(CGAffineTransform)endTransform
                                 timeRange:(CMTimeRange)timeRange;
- (void)setOpacity:(float)opacity atTime:(CMTime)time;
- (void)setOpacityRampFromStartOpacity:(float)startOpacity
                          toEndOpacity:(float)endOpacity
                             timeRange:(CMTimeRange)timeRange;
@end

@interface AVVideoCompositionInstruction : AVBaseObject {
    CMTimeRange _timeRange;
    AVArray *_layerInstructions;
    BOOL _enablePostProcessing;
}
- (CMTimeRange)timeRange;
- (AVArray *)layerInstructions;
- (BOOL)enablePostProcessing;
@end

@interface AVMutableVideoCompositionInstruction : AVVideoCompositionInstruction
+ (AVMutableVideoCompositionInstruction *)videoCompositionInstruction;
- (void)setTimeRange:(CMTimeRange)timeRange;
- (void)setLayerInstructions:(AVArray *)layerInstructions;
- (void)setEnablePostProcessing:(BOOL)flag;
@end

@interface AVVideoComposition : AVBaseObject {
    CGSize _renderSize;
    CMTime _frameDuration;
    float _renderScale;
    AVArray *_instructions;
}
- (CGSize)renderSize;
- (CMTime)frameDuration;
- (float)renderScale;
- (AVArray *)instructions;
@end

@interface AVMutableVideoComposition : AVVideoComposition
+ (AVMutableVideoComposition *)videoComposition;
+ (AVMutableVideoComposition *)videoCompositionWithPropertiesOfAsset:(AVAsset *)asset;
- (void)setRenderSize:(CGSize)sz;
- (void)setFrameDuration:(CMTime)fd;
- (void)setRenderScale:(float)scale;
- (void)setInstructions:(AVArray *)instructions;
@end

/* =========================================================================
 * Asset Writer Classes
 * ========================================================================= */
@interface AVAssetWriterInput : AVBaseObject {
    AVString *_mediaType;
    id _outputSettings;
    BOOL _readyForMoreMediaData;
    BOOL _expectsMediaDataInRealTime;
    BOOL _finished;
    CGAffineTransform _transform;
    AVArray *_metadata;
    NSUInteger _appendedSamples;
}
+ (AVAssetWriterInput *)assetWriterInputWithMediaType:(id)mediaType outputSettings:(id)outputSettings;
- (id)initWithMediaType:(id)mediaType outputSettings:(id)outputSettings;
- (AVString *)mediaType;
- (id)outputSettings;
- (BOOL)isReadyForMoreMediaData;
- (BOOL)expectsMediaDataInRealTime;
- (void)setExpectsMediaDataInRealTime:(BOOL)flag;
- (CGAffineTransform)transform;
- (void)setTransform:(CGAffineTransform)xf;
- (AVArray *)metadata;
- (void)setMetadata:(AVArray *)meta;
- (BOOL)appendSampleBuffer:(CMSampleBufferRef)sampleBuffer;
- (void)markAsFinished;
@end

@interface AVAssetWriterInputPixelBufferAdaptor : AVBaseObject {
    AVAssetWriterInput *_input;
    id _sourcePixelBufferAttributes;
    NSUInteger _appendedFrames;
    CMTime _lastPresentationTime;
}
+ (AVAssetWriterInputPixelBufferAdaptor *)assetWriterInputPixelBufferAdaptorWithAssetWriterInput:(AVAssetWriterInput *)input
                                                                     sourcePixelBufferAttributes:(id)sourcePixelBufferAttributes;
- (id)initWithAssetWriterInput:(AVAssetWriterInput *)input sourcePixelBufferAttributes:(id)sourcePixelBufferAttributes;
- (AVAssetWriterInput *)assetWriterInput;
- (id)sourcePixelBufferAttributes;
- (CVPixelBufferPoolRef)pixelBufferPool;
- (BOOL)appendPixelBuffer:(CVPixelBufferRef)pixelBuffer withPresentationTime:(CMTime)presentationTime;
- (NSUInteger)appendedFrameCount;
@end

@interface AVAssetWriterInputMetadataAdaptor : AVBaseObject {
    AVAssetWriterInput *_input;
    NSUInteger _appendedGroups;
}
+ (AVAssetWriterInputMetadataAdaptor *)assetWriterInputMetadataAdaptorWithAssetWriterInput:(AVAssetWriterInput *)input;
- (id)initWithAssetWriterInput:(AVAssetWriterInput *)input;
- (AVAssetWriterInput *)assetWriterInput;
- (BOOL)appendTimedMetadataGroup:(AVTimedMetadataGroup *)timedMetadataGroup;
- (NSUInteger)appendedGroupCount;
@end

@interface AVAssetWriter : AVBaseObject {
    id _outputURL;
    AVString *_outputFileType;
    AVAssetWriterStatus _status;
    id _error;
    AVArray *_inputs;
    AVArray *_metadata;
    BOOL _shouldOptimizeForNetworkUse;
    CMTime _sessionStartTime;
}
+ (AVAssetWriter *)assetWriterWithURL:(id)outputURL fileType:(id)outputFileType error:(id *)outError;
- (id)initWithURL:(id)outputURL fileType:(id)outputFileType error:(id *)outError;
- (id)outputURL;
- (AVString *)outputFileType;
- (AVAssetWriterStatus)status;
- (id)error;
- (AVArray *)inputs;
- (AVArray *)metadata;
- (void)setMetadata:(AVArray *)meta;
- (BOOL)shouldOptimizeForNetworkUse;
- (void)setShouldOptimizeForNetworkUse:(BOOL)flag;
- (BOOL)canApplyOutputSettings:(id)outputSettings forMediaType:(id)mediaType;
- (BOOL)canAddInput:(AVAssetWriterInput *)input;
- (void)addInput:(AVAssetWriterInput *)input;
- (BOOL)startWriting;
- (void)startSessionAtSourceTime:(CMTime)startTime;
- (void)endSessionAtSourceTime:(CMTime)endTime;
- (void)cancelWriting;
- (BOOL)finishWriting;
- (void)finishWritingWithCompletionHandler:(void (*)(void))handler;
@end

/* =========================================================================
 * Capture Classes (Headless-Safe Non-Crashing Defaults)
 * ========================================================================= */
@interface AVCaptureDevice : AVBaseObject {
    AVString *_uniqueID;
    AVString *_modelID;
    AVString *_localizedName;
    AVString *_deviceType;
    AVCaptureDevicePosition _position;
    BOOL _connected;
}
+ (AVArray *)devices;
+ (AVArray *)devicesWithMediaType:(id)mediaType;
+ (AVCaptureDevice *)defaultDeviceWithMediaType:(id)mediaType;
+ (AVCaptureDevice *)defaultDeviceWithDeviceType:(id)deviceType mediaType:(id)mediaType position:(AVCaptureDevicePosition)position;
+ (AVAuthorizationStatus)authorizationStatusForMediaType:(id)mediaType;
- (id)initWithUniqueID:(const char *)uid localizedName:(const char *)name deviceType:(AVString *)dtype position:(AVCaptureDevicePosition)pos;
- (AVString *)uniqueID;
- (AVString *)modelID;
- (AVString *)localizedName;
- (AVString *)deviceType;
- (AVCaptureDevicePosition)position;
- (BOOL)isConnected;
- (BOOL)hasMediaType:(id)mediaType;
@end

@interface AVCaptureDeviceDiscoverySession : AVBaseObject {
    AVArray *_devices;
}
+ (AVCaptureDeviceDiscoverySession *)discoverySessionWithDeviceTypes:(id)deviceTypes
                                                           mediaType:(id)mediaType
                                                            position:(AVCaptureDevicePosition)position;
- (AVArray *)devices;
- (AVArray *)supportedMultiCamDeviceSets;
@end

@interface AVCaptureInput : AVBaseObject {
    AVArray *_ports;
}
- (AVArray *)ports;
@end

@interface AVCaptureDeviceInput : AVCaptureInput {
    AVCaptureDevice *_device;
}
+ (AVCaptureDeviceInput *)deviceInputWithDevice:(AVCaptureDevice *)device error:(id *)outError;
- (id)initWithDevice:(AVCaptureDevice *)device error:(id *)outError;
- (AVCaptureDevice *)device;
@end

@interface AVCaptureConnection : AVBaseObject {
    AVArray *_inputPorts;
    AVCaptureOutput *_output;
    BOOL _enabled;
    BOOL _active;
    NSInteger _videoOrientation;
    BOOL _videoMirrored;
}
- (id)initWithOutput:(AVCaptureOutput *)output;
- (AVArray *)inputPorts;
- (AVCaptureOutput *)output;
- (BOOL)isEnabled;
- (void)setEnabled:(BOOL)flag;
- (BOOL)isActive;
- (BOOL)isVideoOrientationSupported;
- (NSInteger)videoOrientation;
- (void)setVideoOrientation:(NSInteger)orientation;
- (BOOL)isVideoMirroringSupported;
- (BOOL)isVideoMirrored;
- (void)setVideoMirrored:(BOOL)flag;
@end

@interface AVCaptureOutput : AVBaseObject {
    AVArray *_connections;
}
- (AVArray *)connections;
- (AVCaptureConnection *)connectionWithMediaType:(id)mediaType;
@end

@interface AVCaptureVideoDataOutput : AVCaptureOutput {
    id _videoSettings;
    BOOL _alwaysDiscardsLateVideoFrames;
    id _sampleBufferDelegate;
    void *_sampleBufferCallbackQueue;
}
- (id)videoSettings;
- (void)setVideoSettings:(id)settings;
- (BOOL)alwaysDiscardsLateVideoFrames;
- (void)setAlwaysDiscardsLateVideoFrames:(BOOL)flag;
- (void)setSampleBufferDelegate:(id)delegate queue:(void *)queue;
- (id)sampleBufferDelegate;
- (void *)sampleBufferCallbackQueue;
- (AVArray *)availableVideoCVPixelFormatTypes;
- (AVArray *)availableVideoCodecTypes;
@end

@interface AVCaptureSession : AVBaseObject {
    AVString *_sessionPreset;
    AVArray *_inputs;
    AVArray *_outputs;
    AVArray *_connections;
    BOOL _running;
    BOOL _interrupted;
}
- (AVString *)sessionPreset;
- (void)setSessionPreset:(id)preset;
- (BOOL)canSetSessionPreset:(id)preset;
- (AVArray *)inputs;
- (AVArray *)outputs;
- (AVArray *)connections;
- (BOOL)isRunning;
- (BOOL)isInterrupted;
- (BOOL)canAddInput:(AVCaptureInput *)input;
- (void)addInput:(AVCaptureInput *)input;
- (void)removeInput:(AVCaptureInput *)input;
- (BOOL)canAddOutput:(AVCaptureOutput *)output;
- (void)addOutput:(AVCaptureOutput *)output;
- (void)removeOutput:(AVCaptureOutput *)output;
- (void)beginConfiguration;
- (void)commitConfiguration;
- (void)startRunning;
- (void)stopRunning;
@end

#ifdef __cplusplus
}
#endif

#endif /* AVFOUNDATION_ADDITIONS_H */
