#ifndef COREMEDIA_ADDITIONS_H
#define COREMEDIA_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* =========================================================================
 * Base Darwin / CoreFoundation / CoreGraphics Bridge Types
 * ========================================================================= */
typedef int32_t OSStatus;
typedef unsigned char Boolean;
typedef long CFIndex;
typedef unsigned long CFTypeID;
typedef uint32_t FourCharCode;
typedef FourCharCode OSType;
typedef uint32_t CFStringEncoding;
typedef double Float64;
typedef float Float32;

typedef const void *CFTypeRef;
typedef const struct __CFAllocator *CFAllocatorRef;
typedef const struct __CFString *CFStringRef;
typedef const struct __CFDictionary *CFDictionaryRef;
typedef struct __CFDictionary *CFMutableDictionaryRef;
typedef const struct __CFArray *CFArrayRef;
typedef struct __CFArray *CFMutableArrayRef;
typedef const struct __CFData *CFDataRef;
typedef struct __CFData *CFMutableDataRef;
typedef const struct __CFNumber *CFNumberRef;
typedef const struct __CFURL *CFURLRef;
typedef CFTypeRef CFPropertyListRef;
typedef void *dispatch_source_t;
typedef void *dispatch_queue_t;

#ifndef CGFLOAT_DEFINED
#define CGFLOAT_DEFINED 1
typedef double CGFloat;
#endif

#ifndef CGGEOMETRY_TYPES_DEFINED
#define CGGEOMETRY_TYPES_DEFINED 1
typedef struct CGPoint { CGFloat x; CGFloat y; } CGPoint;
typedef struct CGSize  { CGFloat width; CGFloat height; } CGSize;
typedef struct CGRect  { CGPoint origin; CGSize size; } CGRect;
#endif

/* =========================================================================
 * CoreMedia Fundamental Types & Error Codes
 * ========================================================================= */
typedef long CMItemCount;
typedef long CMItemIndex;
typedef FourCharCode CMMediaType;
typedef FourCharCode CMVideoCodecType;
typedef FourCharCode CMMetadataFormatType;
typedef CFStringRef CMImageDescriptionFlavor;
typedef uint32_t CMAttachmentMode;
typedef CFTypeRef CMAttachmentBearerRef;

enum {
    kCMMediaType_Video          = 0x76696465u, /* 'vide' */
    kCMMediaType_Audio          = 0x736f756eu, /* 'soun' */
    kCMMediaType_Muxed          = 0x6d757878u, /* 'muxx' */
    kCMMediaType_Text           = 0x74657874u, /* 'text' */
    kCMMediaType_ClosedCaption  = 0x636c6370u, /* 'clcp' */
    kCMMediaType_Subtitle       = 0x7362746cu, /* 'sbtl' */
    kCMMediaType_TimeCode       = 0x746d6364u, /* 'tmcd' */
    kCMMediaType_Metadata       = 0x6d657461u  /* 'meta' */
};

enum {
    kCMAttachmentMode_ShouldNotPropagate = 0,
    kCMAttachmentMode_ShouldPropagate    = 1
};

enum {
    noErr = 0,
    kCMBlockBufferNoErr                     = 0,
    kCMBlockBufferStructureAllocationFailedErr = -12700,
    kCMBlockBufferBlockAllocationFailedErr  = -12701,
    kCMBlockBufferBadCustomBlockSourceErr   = -12702,
    kCMBlockBufferBadOffsetParameterErr     = -12703,
    kCMBlockBufferBadLengthParameterErr     = -12704,
    kCMBlockBufferBadPointerParameterErr    = -12705,
    kCMBlockBufferEmptyBBufErr              = -12706,
    kCMSampleBufferError_AllocationFailed   = -12730,
    kCMSampleBufferError_RequiredParameterMissing = -12731,
    kCMSampleBufferError_Invalidated        = -12733,
    kCMSampleBufferError_BufferHasNoSampleSizes = -12735,
    kCMSampleBufferError_SampleIndexOutOfRange  = -12736,
    kCMSampleBufferError_InvalidSampleData  = -12737,
    kCMFormatDescriptionError_InvalidParameter = -12710,
    kCMFormatDescriptionError_AllocationFailed = -12711,
    kCMFormatDescriptionError_ValueNotAvailable = -12718,
    kCMSimpleQueueError_AllocationFailed    = -12770,
    kCMSimpleQueueError_RequiredParameterMissing = -12771,
    kCMSimpleQueueError_ParameterOutOfRange = -12772,
    kCMSimpleQueueError_QueueIsFull         = -12773,
    kCMTimebaseError_MissingRequiredParameter = -12748,
    kCMTimebaseError_InvalidParameter       = -12749,
    kCMTimebaseError_ReadOnly               = -12751,
    kCMTagError_ParamErr                    = -15730,
    kCMTagError_AllocationFailed            = -15731
};

/* CMTime & CMTimeRange */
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
    kCMTimeFlags_Indefinite = 1UL << 4,
    kCMTimeFlags_ImpliedValueFlagsMask =
        kCMTimeFlags_PositiveInfinity | kCMTimeFlags_NegativeInfinity | kCMTimeFlags_Indefinite
};

typedef uint32_t CMTimeRoundingMethod;
enum {
    kCMTimeRoundingMethod_RoundHalfAwayFromZero = 1,
    kCMTimeRoundingMethod_RoundTowardZero = 2,
    kCMTimeRoundingMethod_RoundAwayFromZero = 3,
    kCMTimeRoundingMethod_QuickTime = 4,
    kCMTimeRoundingMethod_RoundTowardPositiveInfinity = 5,
    kCMTimeRoundingMethod_RoundTowardNegativeInfinity = 6,
    kCMTimeRoundingMethod_Default = kCMTimeRoundingMethod_RoundHalfAwayFromZero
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

typedef struct CMTimeMapping {
    CMTimeRange source;
    CMTimeRange target;
} CMTimeMapping;
#endif

/* CMTag */
typedef uint32_t CMTagCategory;
enum {
    kCMTagCategory_Undefined        = 0,
    kCMTagCategory_MediaType        = 0x6d646961u, /* 'mdia' */
    kCMTagCategory_MediaSubType     = 0x6d737562u, /* 'msub' */
    kCMTagCategory_TrackID          = 0x7472616bu, /* 'trak' */
    kCMTagCategory_ChannelID        = 0x7663686eu, /* 'vchn' */
    kCMTagCategory_VideoLayerID     = 0x766c6179u, /* 'vlay' */
    kCMTagCategory_PixelFormat      = 0x70697866u, /* 'pixf' */
    kCMTagCategory_PackingType      = 0x7061636bu, /* 'pack' */
    kCMTagCategory_ProjectionType   = 0x70726f6au, /* 'proj' */
    kCMTagCategory_StereoView       = 0x65796573u, /* 'eyes' */
    kCMTagCategory_StereoViewInterpretation = 0x65796970u /* 'eyip' */
};

typedef uint32_t CMTagDataType;
enum {
    kCMTagDataType_Invalid = 0,
    kCMTagDataType_SInt64  = 2,
    kCMTagDataType_Float64 = 3,
    kCMTagDataType_OSType  = 5,
    kCMTagDataType_Flags   = 7
};

typedef uint64_t CMTagValue;

typedef struct CMTag {
    CMTagCategory category;
    CMTagDataType dataType;
    CMTagValue value;
} CMTag;

/* Opaque CoreMedia / CoreVideo References */
typedef struct OpaqueCMBlockBuffer *CMBlockBufferRef;
typedef struct opaqueCMFormatDescription *CMFormatDescriptionRef;
typedef CMFormatDescriptionRef CMVideoFormatDescriptionRef;
typedef CMFormatDescriptionRef CMAudioFormatDescriptionRef;
typedef CMFormatDescriptionRef CMMetadataFormatDescriptionRef;
typedef struct opaqueCMSampleBuffer *CMSampleBufferRef;
typedef struct opaqueCMSimpleQueue *CMSimpleQueueRef;
typedef struct OpaqueCMClock *CMClockRef;
typedef struct OpaqueCMTimebase *CMTimebaseRef;
typedef CFTypeRef CMClockOrTimebaseRef;
typedef struct OpaqueCMMemoryPool *CMMemoryPoolRef;
typedef struct OpaqueCMTagCollection *CMTagCollectionRef;
typedef struct OpaqueCMTaggedBufferGroup *CMTaggedBufferGroupRef;
typedef struct OpaqueCMByteStream *CMByteStreamRef;
typedef struct OpaqueCMBaseObject *CMBaseObjectRef;
typedef void *CVImageBufferRef;
typedef void *CVPixelBufferRef;

typedef uint32_t CMBlockBufferFlags;
enum {
    kCMBlockBufferAssureMemoryNowFlag       = (1u << 0),
    kCMBlockBufferAlwaysCopyDataFlag        = (1u << 1),
    kCMBlockBufferDontOptimizeDepthFlag     = (1u << 2),
    kCMBlockBufferPermitEmptyReferenceFlag  = (1u << 3)
};

typedef struct CMBlockBufferCustomBlockSource {
    uint32_t version;
    void *(*AllocateBlock)(void *refCon, size_t sizeInBytes);
    void (*FreeBlock)(void *refCon, void *doomedMemoryBlock, size_t sizeInBytes);
    void *refCon;
} CMBlockBufferCustomBlockSource;

typedef struct CMVideoDimensions {
    int32_t width;
    int32_t height;
} CMVideoDimensions;

typedef struct CMSampleTimingInfo {
    CMTime duration;
    CMTime presentationTimeStamp;
    CMTime decodeTimeStamp;
} CMSampleTimingInfo;

typedef OSStatus (*CMSampleBufferMakeDataReadyCallback)(CMSampleBufferRef sbuf, void *makeDataReadyRefcon);
typedef OSStatus (*CMSampleBufferForEachCallback)(CMSampleBufferRef sampleBuffer, CMItemCount index, void *refcon);

/* =========================================================================
 * Diagnostic Logging & Standalone Test Bridge Helpers
 * ========================================================================= */
void CMStubSetLoggingEnabled(bool enabled);
bool CMStubIsLoggingEnabled(void);
uint64_t CMStubGetLogCount(void);
void CMStubResetLogCount(void);

/* Standalone Linux CF-compatible helpers for tests */
CFStringRef CMCFStringCreate(const char *cstr);
const char *CMCFStringGetCStringPtr(CFStringRef str);
CFMutableDictionaryRef CMCFDictionaryCreateMutable(void);
CFMutableArrayRef CMCFArrayCreateMutable(void);
void CMCFRelease(CFTypeRef cf);
CFTypeRef CMCFRetain(CFTypeRef cf);

/* =========================================================================
 * Struct & Scalar Constants (24)
 * ========================================================================= */
extern const CMTime kCMTimeInvalid;
extern const CMTime kCMTimeIndefinite;
extern const CMTime kCMTimePositiveInfinity;
extern const CMTime kCMTimeNegativeInfinity;
extern const CMTime kCMTimeZero;
extern const CMTimeRange kCMTimeRangeInvalid;

extern const CMTag kCMTagInvalid;
extern const CMTag kCMTagStereoLeftEye;
extern const CMTag kCMTagStereoRightEye;

extern const CMTag kFigTagInvalid;
extern const CMTag kFigTagMediaSubTypeMebx;
extern const CMTag kFigTagMediaTypeMetadata;
extern const CMTag kFigTagMediaTypeVideo;
extern const CMTag kFigTagPackingTypeNone;
extern const CMTag kFigTagPackingTypeOverUnder;
extern const CMTag kFigTagPackingTypeSideBySide;
extern const CMTag kFigTagProjectionTypeFisheye;
extern const CMTag kFigTagProjectionTypeRectangular;
extern const CMTag kFigTagResourceTypeVenueDescription;
extern const CMTag kFigTagStereoLeftAndRightEye;
extern const CMTag kFigTagStereoLeftEye;
extern const CMTag kFigTagStereoNone;
extern const CMTag kFigTagStereoRightEye;

extern uint32_t gGMFigKTraceEnabled;

/* =========================================================================
 * Public CoreMedia SDK Functions (120)
 * ========================================================================= */
CMTime CMTimeMake(int64_t value, int32_t timescale);
CMTime CMTimeMakeWithSeconds(Float64 seconds, int32_t preferredTimescale);
Float64 CMTimeGetSeconds(CMTime time);
CMTime CMTimeAdd(CMTime lhs, CMTime rhs);
CMTime CMTimeSubtract(CMTime lhs, CMTime rhs);
int32_t CMTimeCompare(CMTime time1, CMTime time2);
CMTime CMTimeConvertScale(CMTime time, int32_t newTimescale, CMTimeRoundingMethod method);
CMTime CMTimeMultiplyByFloat64(CMTime time, Float64 multiplier);
CMTime CMTimeMinimum(CMTime time1, CMTime time2);
CMTime CMTimeMaximum(CMTime time1, CMTime time2);
CFDictionaryRef CMTimeCopyAsDictionary(CMTime time, CFAllocatorRef allocator);
CMTime CMTimeMakeFromDictionary(CFDictionaryRef dictionaryRepresentation);
CFStringRef CMTimeCopyDescription(CFAllocatorRef allocator, CMTime time);

CMTimeRange CMTimeRangeMake(CMTime start, CMTime duration);
CMTimeRange CMTimeRangeFromTimeToTime(CMTime start, CMTime end);
CMTime CMTimeRangeGetEnd(CMTimeRange range);
Boolean CMTimeRangeEqual(CMTimeRange range1, CMTimeRange range2);
Boolean CMTimeRangeContainsTime(CMTimeRange range, CMTime time);
Boolean CMTimeRangeContainsTimeRange(CMTimeRange range, CMTimeRange otherRange);
CMTimeRange CMTimeRangeGetIntersection(CMTimeRange range, CMTimeRange otherRange);
CMTimeRange CMTimeRangeGetUnion(CMTimeRange range, CMTimeRange otherRange);

CFTypeID CMBlockBufferGetTypeID(void);
OSStatus CMBlockBufferCreateEmpty(CFAllocatorRef structureAllocator, uint32_t subBlockCapacity, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut);
OSStatus CMBlockBufferCreateWithMemoryBlock(CFAllocatorRef structureAllocator, void *memoryBlock, size_t blockLength, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut);
OSStatus CMBlockBufferCreateWithBufferReference(CFAllocatorRef structureAllocator, CMBlockBufferRef bufferReference, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut);
OSStatus CMBlockBufferCreateContiguous(CFAllocatorRef structureAllocator, CMBlockBufferRef sourceBuffer, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags, CMBlockBufferRef *blockBufferOut);
OSStatus CMBlockBufferAppendMemoryBlock(CMBlockBufferRef theBuffer, void *memoryBlock, size_t blockLength, CFAllocatorRef blockAllocator, const CMBlockBufferCustomBlockSource *customBlockSource, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags);
OSStatus CMBlockBufferAppendBufferReference(CMBlockBufferRef theBuffer, CMBlockBufferRef targetBBuf, size_t offsetToData, size_t dataLength, CMBlockBufferFlags flags);
OSStatus CMBlockBufferCopyDataBytes(CMBlockBufferRef theSourceBuffer, size_t offsetToData, size_t dataLength, void *destination);
OSStatus CMBlockBufferReplaceDataBytes(const void *sourceBytes, CMBlockBufferRef destinationBuffer, size_t offsetIntoDestination, size_t dataLength);
OSStatus CMBlockBufferFillDataBytes(char fillByte, CMBlockBufferRef destinationBuffer, size_t offsetIntoDestination, size_t dataLength);
OSStatus CMBlockBufferGetDataPointer(CMBlockBufferRef theBuffer, size_t offset, size_t *lengthAtOffsetOut, size_t *totalLengthOut, char **dataPointerOut);
size_t CMBlockBufferGetDataLength(CMBlockBufferRef theBuffer);
Boolean CMBlockBufferIsRangeContiguous(CMBlockBufferRef theBuffer, size_t offset, size_t length);

CMMemoryPoolRef CMMemoryPoolCreate(CFDictionaryRef options);

CFTypeID CMFormatDescriptionGetTypeID(void);
CMMediaType CMFormatDescriptionGetMediaType(CMFormatDescriptionRef desc);
FourCharCode CMFormatDescriptionGetMediaSubType(CMFormatDescriptionRef desc);
CFDictionaryRef CMFormatDescriptionGetExtensions(CMFormatDescriptionRef desc);
CFPropertyListRef CMFormatDescriptionGetExtension(CMFormatDescriptionRef desc, CFStringRef extensionKey);
Boolean CMFormatDescriptionEqualIgnoringExtensionKeys(CMFormatDescriptionRef formatDescription, CMFormatDescriptionRef otherFormatDescription, CFTypeRef formatDescriptionExtensionKeysToIgnore, CFTypeRef sampleDescriptionExtensionAtomKeysToIgnore);

OSStatus CMVideoFormatDescriptionCreate(CFAllocatorRef allocator, CMVideoCodecType codecType, int32_t width, int32_t height, CFDictionaryRef extensions, CMVideoFormatDescriptionRef *formatDescriptionOut);
OSStatus CMVideoFormatDescriptionCreateForImageBuffer(CFAllocatorRef allocator, CVImageBufferRef imageBuffer, CMVideoFormatDescriptionRef *formatDescriptionOut);
OSStatus CMVideoFormatDescriptionCreateFromHEVCParameterSets(CFAllocatorRef allocator, size_t parameterSetCount, const uint8_t *const *parameterSetPointers, const size_t *parameterSetSizes, int NALUnitHeaderLength, CFDictionaryRef extensions, CMFormatDescriptionRef *formatDescriptionOut);
OSStatus CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionData(CFAllocatorRef allocator, const uint8_t *imageDescriptionData, size_t size, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMVideoFormatDescriptionRef *formatDescriptionOut);
OSStatus CMVideoFormatDescriptionCreateFromBigEndianImageDescriptionBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef imageDescriptionBlockBuffer, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMVideoFormatDescriptionRef *formatDescriptionOut);
OSStatus CMVideoFormatDescriptionCopyAsBigEndianImageDescriptionBlockBuffer(CFAllocatorRef allocator, CMVideoFormatDescriptionRef videoFormatDescription, CFStringEncoding stringEncoding, CMImageDescriptionFlavor flavor, CMBlockBufferRef *blockBufferOut);
CMVideoDimensions CMVideoFormatDescriptionGetDimensions(CMVideoFormatDescriptionRef videoDesc);
CGRect CMVideoFormatDescriptionGetCleanAperture(CMVideoFormatDescriptionRef videoDesc, Boolean originIsAtTopLeft);
OSStatus CMVideoFormatDescriptionGetH264ParameterSetAtIndex(CMFormatDescriptionRef videoDesc, size_t parameterSetIndex, const uint8_t **parameterSetPointerOut, size_t *parameterSetSizeOut, size_t *parameterSetCountOut, int *NALUnitHeaderLengthOut);
OSStatus CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(CMFormatDescriptionRef videoDesc, size_t parameterSetIndex, const uint8_t **parameterSetPointerOut, size_t *parameterSetSizeOut, size_t *parameterSetCountOut, int *NALUnitHeaderLengthOut);

OSStatus CMMetadataFormatDescriptionCreateWithMetadataSpecifications(CFAllocatorRef allocator, CMMetadataFormatType metadataType, CFArrayRef metadataSpecifications, CMMetadataFormatDescriptionRef *formatDescriptionOut);

CFTypeID CMSampleBufferGetTypeID(void);
OSStatus CMSampleBufferCreate(CFAllocatorRef allocator, CMBlockBufferRef dataBuffer, Boolean dataReady, CMSampleBufferMakeDataReadyCallback makeDataReadyCallback, void *makeDataReadyRefcon, CMFormatDescriptionRef formatDescription, CMItemCount numSamples, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMItemCount numSampleSizeEntries, const size_t *sampleSizeArray, CMSampleBufferRef *sampleBufferOut);
OSStatus CMSampleBufferCreateReady(CFAllocatorRef allocator, CMBlockBufferRef dataBuffer, CMFormatDescriptionRef formatDescription, CMItemCount numSamples, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMItemCount numSampleSizeEntries, const size_t *sampleSizeArray, CMSampleBufferRef *sampleBufferOut);
OSStatus CMSampleBufferCreateForImageBuffer(CFAllocatorRef allocator, CVImageBufferRef imageBuffer, Boolean dataReady, CMSampleBufferMakeDataReadyCallback makeDataReadyCallback, void *makeDataReadyRefcon, CMVideoFormatDescriptionRef formatDescription, const CMSampleTimingInfo *sampleTiming, CMSampleBufferRef *sampleBufferOut);
OSStatus CMSampleBufferCreateCopyWithNewTiming(CFAllocatorRef allocator, CMSampleBufferRef originalSBuf, CMItemCount numSampleTimingEntries, const CMSampleTimingInfo *sampleTimingArray, CMSampleBufferRef *sampleBufferOut);
Boolean CMSampleBufferIsValid(CMSampleBufferRef sbuf);
Boolean CMSampleBufferDataIsReady(CMSampleBufferRef sbuf);
OSStatus CMSampleBufferSetDataReady(CMSampleBufferRef sbuf);
CMBlockBufferRef CMSampleBufferGetDataBuffer(CMSampleBufferRef sbuf);
OSStatus CMSampleBufferSetDataBuffer(CMSampleBufferRef sbuf, CMBlockBufferRef dataBuffer);
CVImageBufferRef CMSampleBufferGetImageBuffer(CMSampleBufferRef sbuf);
CMFormatDescriptionRef CMSampleBufferGetFormatDescription(CMSampleBufferRef sbuf);
CMItemCount CMSampleBufferGetNumSamples(CMSampleBufferRef sbuf);
CMTime CMSampleBufferGetOutputDuration(CMSampleBufferRef sbuf);
CMTime CMSampleBufferGetPresentationTimeStamp(CMSampleBufferRef sbuf);
CMTime CMSampleBufferGetOutputPresentationTimeStamp(CMSampleBufferRef sbuf);
OSStatus CMSampleBufferSetOutputPresentationTimeStamp(CMSampleBufferRef sbuf, CMTime outputPresentationTimeStamp);
CMTime CMSampleBufferGetDecodeTimeStamp(CMSampleBufferRef sbuf);
OSStatus CMSampleBufferGetSampleTimingInfo(CMSampleBufferRef sbuf, CMItemIndex sampleIndex, CMSampleTimingInfo *timingInfoOut);
OSStatus CMSampleBufferGetSampleTimingInfoArray(CMSampleBufferRef sbuf, CMItemCount numSampleTimingEntries, CMSampleTimingInfo *timingArrayOut, CMItemCount *timingArrayEntriesNeededOut);
size_t CMSampleBufferGetSampleSize(CMSampleBufferRef sbuf, CMItemIndex sampleIndex);
OSStatus CMSampleBufferGetSampleSizeArray(CMSampleBufferRef sbuf, CMItemCount sizeArrayEntries, size_t *sizeArrayOut, CMItemCount *sizeArrayEntriesNeededOut);
size_t CMSampleBufferGetTotalSampleSize(CMSampleBufferRef sbuf);
CFArrayRef CMSampleBufferGetSampleAttachmentsArray(CMSampleBufferRef sbuf, Boolean createIfNecessary);
OSStatus CMSampleBufferCallForEachSample(CMSampleBufferRef sbuf, CMSampleBufferForEachCallback callback, void *refcon);

void CMSetAttachment(CMAttachmentBearerRef target, CFStringRef key, CFTypeRef value, CMAttachmentMode attachmentMode);
CFTypeRef CMGetAttachment(CMAttachmentBearerRef target, CFStringRef key, CMAttachmentMode *attachmentModeOut);
void CMSetAttachments(CMAttachmentBearerRef target, CFDictionaryRef theAttachments, CMAttachmentMode attachmentMode);
CFDictionaryRef CMCopyDictionaryOfAttachments(CFAllocatorRef allocator, CMAttachmentBearerRef target, CMAttachmentMode attachmentMode);
void CMPropagateAttachments(CMAttachmentBearerRef source, CMAttachmentBearerRef destination);

OSStatus CMSimpleQueueCreate(CFAllocatorRef allocator, int32_t capacity, CMSimpleQueueRef *queueOut);
OSStatus CMSimpleQueueEnqueue(CMSimpleQueueRef queue, const void *element);
const void *CMSimpleQueueDequeue(CMSimpleQueueRef queue);

CFTypeID CMClockGetTypeID(void);
CMClockRef CMClockGetHostTimeClock(void);
OSStatus CMAudioClockCreate(CFAllocatorRef allocator, CMClockRef *clockOut);
CMTime CMClockGetTime(CMClockRef clock);
uint64_t CMClockConvertHostTimeToSystemUnits(CMTime hostTime);
CMTime CMClockMakeHostTimeFromSystemUnits(uint64_t hostTime);

CFTypeID CMTimebaseGetTypeID(void);
OSStatus CMTimebaseCreateWithSourceClock(CFAllocatorRef allocator, CMClockRef sourceClock, CMTimebaseRef *timebaseOut);
OSStatus CMTimebaseCreateWithSourceTimebase(CFAllocatorRef allocator, CMTimebaseRef sourceTimebase, CMTimebaseRef *timebaseOut);
OSStatus CMTimebaseCreateReadOnlyTimebase(CFAllocatorRef allocator, CMTimebaseRef sourceTimebase, CMTimebaseRef *timebaseOut);
CMClockOrTimebaseRef CMTimebaseCopySource(CMTimebaseRef timebase);
OSStatus CMTimebaseSetSourceClock(CMTimebaseRef timebase, CMClockRef newSourceClock);
OSStatus CMTimebaseSetSourceTimebase(CMTimebaseRef timebase, CMTimebaseRef newSourceTimebase);
CMTime CMTimebaseGetTime(CMTimebaseRef timebase);
OSStatus CMTimebaseSetTime(CMTimebaseRef timebase, CMTime time);
Float64 CMTimebaseGetRate(CMTimebaseRef timebase);
OSStatus CMTimebaseSetRate(CMTimebaseRef timebase, Float64 rate);
OSStatus CMTimebaseSetRateAndAnchorTime(CMTimebaseRef timebase, Float64 rate, CMTime timebaseTime, CMTime immediateSourceTime);
Float64 CMTimebaseGetEffectiveRate(CMTimebaseRef timebase);
OSStatus CMTimebaseAddTimerDispatchSource(CMTimebaseRef timebase, dispatch_source_t timerSource);
OSStatus CMTimebaseRemoveTimerDispatchSource(CMTimebaseRef timebase, dispatch_source_t timerSource);
OSStatus CMTimebaseSetTimerDispatchSourceNextFireTime(CMTimebaseRef timebase, dispatch_source_t timerSource, CMTime fireTime, uint32_t flags);

CMTime CMSyncGetTime(CMClockOrTimebaseRef clockOrTimebase);
Float64 CMSyncGetRelativeRate(CMClockOrTimebaseRef ofClockOrTimebase, CMClockOrTimebaseRef relativeToClockOrTimebase);
OSStatus CMSyncGetRelativeRateAndAnchorTime(CMClockOrTimebaseRef ofClockOrTimebase, CMClockOrTimebaseRef relativeToClockOrTimebase, Float64 *outRelativeRate, CMTime *outOfClockOrTimebaseAnchorTime, CMTime *outRelativeToClockOrTimebaseAnchorTime);
CMTime CMSyncConvertTime(CMTime time, CMClockOrTimebaseRef fromClockOrTimebase, CMClockOrTimebaseRef toClockOrTimebase);
Boolean CMSyncMightDrift(CMClockOrTimebaseRef clockOrTimebase1, CMClockOrTimebaseRef clockOrTimebase2);

CMTag CMTagMakeWithSInt64Value(CMTagCategory category, int64_t value);
int64_t CMTagGetSInt64Value(CMTag tag);
OSStatus CMTagCollectionCreate(CFAllocatorRef allocator, const CMTag *tags, CMItemCount tagCount, CMTagCollectionRef *newCollectionOut);
OSStatus CMTagCollectionGetTagsWithCategory(CMTagCollectionRef tagCollection, CMTagCategory category, CMTag *tagBuffer, CMItemCount tagBufferCount, CMItemCount *numberOfTagsCopied);

OSStatus CMTaggedBufferGroupCreate(CFAllocatorRef allocator, CFArrayRef tagCollections, CFArrayRef buffers, CMTaggedBufferGroupRef *groupOut);
CMItemCount CMTaggedBufferGroupGetCount(CMTaggedBufferGroupRef group);
CMTagCollectionRef CMTaggedBufferGroupGetTagCollectionAtIndex(CMTaggedBufferGroupRef group, CFIndex index);
CVPixelBufferRef CMTaggedBufferGroupGetCVPixelBufferAtIndex(CMTaggedBufferGroupRef group, CFIndex index);
CMSampleBufferRef CMTaggedBufferGroupGetCMSampleBufferAtIndex(CMTaggedBufferGroupRef group, CFIndex index);

/* Private synchronization & FigCF helpers also exposed for direct testing */
typedef struct OpaqueFigSemaphore *FigSemaphoreRef;
typedef struct OpaqueFigSimpleMutex *FigSimpleMutexRef;
typedef struct OpaqueFigReentrantMutex *FigReentrantMutexRef;
typedef struct OpaqueFigReadWriteLock *FigReadWriteLockRef;

OSStatus FigSemaphoreCreate(FigSemaphoreRef *outSemaphore);
void FigSemaphoreDestroy(FigSemaphoreRef sem);
OSStatus FigSemaphoreSignal(FigSemaphoreRef sem);
OSStatus FigSemaphoreWaitRelative(FigSemaphoreRef sem, CMTime relativeTimeout);

FigSimpleMutexRef FigSimpleMutexCreate(void);
void FigSimpleMutexDestroy(FigSimpleMutexRef mtx);
void FigSimpleMutexLock(FigSimpleMutexRef mtx);
void FigSimpleMutexUnlock(FigSimpleMutexRef mtx);

FigReentrantMutexRef FigReentrantMutexCreate(void);
void FigReentrantMutexDestroy(FigReentrantMutexRef mtx);
void FigReentrantMutexLock(FigReentrantMutexRef mtx);
void FigReentrantMutexUnlock(FigReentrantMutexRef mtx);

FigReadWriteLockRef FigReadWriteLockCreate(void);
void FigReadWriteLockDestroy(FigReadWriteLockRef rwl);
void FigReadWriteLockLockForRead(FigReadWriteLockRef rwl);
void FigReadWriteLockLockForWrite(FigReadWriteLockRef rwl);
void FigReadWriteLockUnlockForRead(FigReadWriteLockRef rwl);
void FigReadWriteLockUnlockForWrite(FigReadWriteLockRef rwl);

int32_t FigAtomicIncrement32(volatile int32_t *val);
int32_t FigAtomicDecrement32(volatile int32_t *val);
int64_t FigAtomicIncrement64(volatile int64_t *val);
void FigMemoryBarrier(void);
uint64_t FigGetUpTimeNanoseconds(void);

OSStatus CMByteStreamCreateForBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef bbuf, CFDictionaryRef options, CMByteStreamRef *streamOut);
OSStatus CMByteStreamCreateWritableForBlockBuffer(CFAllocatorRef allocator, CMBlockBufferRef bbuf, CFDictionaryRef options, CMByteStreamRef *streamOut);
OSStatus CMByteStreamAppend(CMByteStreamRef stream, const void *bytes, size_t length);
OSStatus CMByteStreamAppendBlockBuffer(CMByteStreamRef stream, CMBlockBufferRef bbuf, size_t offset, size_t length);
OSStatus CMByteStreamWriteBlockBuffer(CMByteStreamRef stream, int64_t streamOffset, CMBlockBufferRef bbuf, size_t bbufOffset, size_t length);
OSStatus CMCreateContiguousBlockBufferFromStream(CFAllocatorRef allocator, CMByteStreamRef stream, int64_t offset, size_t length, CMBlockBufferRef *bbufOut);

void FigCFDictionarySetInt32(CFMutableDictionaryRef dict, CFTypeRef key, int32_t value);
void FigCFDictionarySetInt64(CFMutableDictionaryRef dict, CFTypeRef key, int64_t value);
void FigCFDictionarySetDouble(CFMutableDictionaryRef dict, CFTypeRef key, double value);
void FigCFDictionarySetBoolean(CFMutableDictionaryRef dict, CFTypeRef key, Boolean value);
void FigCFDictionarySetValue(CFMutableDictionaryRef dict, CFTypeRef key, CFTypeRef value);
Boolean FigCFDictionaryGetInt32IfPresent(CFDictionaryRef dict, CFTypeRef key, int32_t *valueOut);
Boolean FigCFDictionaryGetInt64IfPresent(CFDictionaryRef dict, CFTypeRef key, int64_t *valueOut);
Boolean FigCFDictionaryGetDoubleIfPresent(CFDictionaryRef dict, CFTypeRef key, double *valueOut);
Boolean FigCFDictionaryGetBooleanIfPresent(CFDictionaryRef dict, CFTypeRef key, Boolean *valueOut);
CFTypeRef FigCFDictionaryGetValue(CFDictionaryRef dict, CFTypeRef key);
CFIndex FigCFDictionaryGetCount(CFDictionaryRef dict);

void FigCFArrayAppendValue(CFMutableArrayRef arr, CFTypeRef value);
void FigCFArrayAppendInt32(CFMutableArrayRef arr, int32_t value);
void FigCFArrayAppendInt64(CFMutableArrayRef arr, int64_t value);
void FigCFArrayAppendDouble(CFMutableArrayRef arr, double value);
CFTypeRef FigCFArrayGetValueAtIndex(CFArrayRef arr, CFIndex index);
int32_t FigCFArrayGetInt32AtIndex(CFArrayRef arr, CFIndex index);
int64_t FigCFArrayGetInt64AtIndex(CFArrayRef arr, CFIndex index);
double FigCFArrayGetDoubleAtIndex(CFArrayRef arr, CFIndex index);

CFNumberRef FigCFNumberCreateSInt32(CFAllocatorRef allocator, int32_t value);
CFNumberRef FigCFNumberCreateSInt64(CFAllocatorRef allocator, int64_t value);
CFNumberRef FigCFNumberCreateFloat32(CFAllocatorRef allocator, Float32 value);
CFNumberRef FigCFNumberCreateFloat64(CFAllocatorRef allocator, Float64 value);
Boolean FigCFNumberGetSInt32(CFNumberRef num, int32_t *valueOut);
Boolean FigCFNumberGetSInt64(CFNumberRef num, int64_t *valueOut);
Boolean FigCFNumberGetFloat32(CFNumberRef num, Float32 *valueOut);

#ifdef __cplusplus
}
#endif

#endif /* COREMEDIA_ADDITIONS_H */
