#ifndef LUMENWING_IMAGEIO_ADDITIONS_H
#define LUMENWING_IMAGEIO_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* --------------------------------------------------------------------------
 * CoreFoundation / CoreGraphics compatible opaque types
 * -------------------------------------------------------------------------- */

typedef const void *CFTypeRef;
typedef const struct __CFAllocator *CFAllocatorRef;
typedef const struct __CFString *CFStringRef;
typedef const struct __CFData *CFDataRef;
typedef struct __CFData *CFMutableDataRef;
typedef const struct __CFArray *CFArrayRef;
typedef const struct __CFDictionary *CFDictionaryRef;
typedef struct __CFError *CFErrorRef;
typedef const struct __CFNumber *CFNumberRef;
typedef unsigned long CFTypeID;
typedef long CFIndex;
typedef int32_t OSStatus;

typedef struct CGImage *CGImageRef;
typedef struct CGColorSpace *CGColorSpaceRef;
typedef struct __IOSurface *IOSurfaceRef;
typedef struct CGImageSource *CGImageSourceRef;
typedef struct CGImageDestination *CGImageDestinationRef;
typedef const struct CGImageMetadata *CGImageMetadataRef;
typedef struct CGImageMetadata *CGMutableImageMetadataRef;
typedef struct CGImageMetadataTag *CGImageMetadataTagRef;
typedef struct CGImageMetadataProperty *CGImageMetadataPropertyRef;
typedef struct CGImageMetadataValue *CGImageMetadataValueRef;

/* Enums matching MacOSX27.2.sdk/System/Library/Frameworks/ImageIO.framework */
typedef enum CGImageSourceStatus {
    kCGImageStatusUnexpectedEOF = -5,
    kCGImageStatusInvalidData   = -4,
    kCGImageStatusUnknownType   = -3,
    kCGImageStatusReadingHeader = -2,
    kCGImageStatusIncomplete    = -1,
    kCGImageStatusComplete      =  0
} CGImageSourceStatus;

typedef enum CGImageMetadataType {
    kCGImageMetadataTypeInvalid        = -1,
    kCGImageMetadataTypeDefault        =  0,
    kCGImageMetadataTypeString         =  1,
    kCGImageMetadataTypeArrayUnordered =  2,
    kCGImageMetadataTypeArrayOrdered   =  3,
    kCGImageMetadataTypeAlternateArray =  4,
    kCGImageMetadataTypeAlternateText  =  5,
    kCGImageMetadataTypeStructure      =  6
} CGImageMetadataType;

typedef enum CGImageMetadataErrors {
    kCGImageMetadataErrorUnknown              = 0,
    kCGImageMetadataErrorUnsupportedFormat    = 1,
    kCGImageMetadataErrorBadArgument          = 2,
    kCGImageMetadataErrorConflictingArguments = 3,
    kCGImageMetadataErrorPrefixConflict       = 4
} CGImageMetadataErrors;

/* Block type for CGImageMetadataEnumerateTagsUsingBlock (Clang Block ABI or fn wrapper) */
#if defined(__BLOCKS__)
typedef bool (^CGImageMetadataTagBlock)(CFStringRef path, CGImageMetadataTagRef tag);
#else
typedef void *CGImageMetadataTagBlock;
#endif

/* Portable Apple Block literal ABI structure so non-blocks C callers/tests can construct one */
struct IIOBlockLiteral {
    void *isa;
    int flags;
    int reserved;
    bool (*invoke)(void *block_literal, CFStringRef path, CGImageMetadataTagRef tag);
    void *descriptor;
    void *user_data;
};

/* --------------------------------------------------------------------------
 * Standalone / Dual-Mode CF Inspection Helpers (used by stubs & unit tests)
 * -------------------------------------------------------------------------- */

CFStringRef iio_cfstring_create(const char *utf8);
const char *iio_cfstring_cstr(CFStringRef str, char *buf, size_t buf_size);
CFDataRef iio_cfdata_create(const uint8_t *bytes, size_t length);
CFMutableDataRef iio_cfdata_create_mutable(size_t capacity);
const uint8_t *iio_cfdata_bytes(CFDataRef data);
size_t iio_cfdata_length(CFDataRef data);
CFNumberRef iio_cfnumber_create_int(int64_t value);
bool iio_cfnumber_get_int(CFTypeRef num, int64_t *out_value);
CFDictionaryRef iio_cfdict_create(const CFStringRef *keys, const CFTypeRef *values, size_t count);
CFTypeRef iio_cfdict_get(CFDictionaryRef dict, CFStringRef key);
size_t iio_cfdict_count(CFDictionaryRef dict);
CFArrayRef iio_cfarray_create(const CFTypeRef *items, size_t count);
size_t iio_cfarray_count(CFArrayRef arr);
CFTypeRef iio_cfarray_get(CFArrayRef arr, size_t index);
CFTypeRef iio_cfretain(CFTypeRef obj);
void iio_cfrelease(CFTypeRef obj);

/* Test / bridge helpers for standalone CGImageSource / CGImageDestination / CGImage */
CGImageSourceRef iio_source_create_with_bytes(const uint8_t *bytes, size_t len, const char *uti_hint);
CGImageDestinationRef iio_destination_create_mutable(CFMutableDataRef sink, const char *uti);
CGImageRef iio_image_create_rgba(size_t width, size_t height, bool inside_srgb);
size_t iio_image_get_width(CGImageRef img);
size_t iio_image_get_height(CGImageRef img);
uint64_t iio_get_logged_call_count(void);
void iio_reset_logged_call_count(void);

/* --------------------------------------------------------------------------
 * 55 Missing ImageIO Functions Imported Across Xcode 27.2
 * -------------------------------------------------------------------------- */

/* Version & Image / HDR / ColorSpace / IOSurface utilities */
uint32_t CGGetImageIOVersion(void);
bool CGImageIsInsideSRGB(CGImageRef image);
CGImageRef CGImageCreateByScaling(CGImageRef image, size_t width, size_t height);
CGImageRef CGImageCreateFromIOSurface(IOSurfaceRef surface, CFDictionaryRef options);
CGImageRef CGImageApplyHDRGainMap(CGImageRef baseImage, CGImageRef gainMap, CFDictionaryRef options);
CGImageRef CGImageConvertHDRGainMap(CGImageRef gainMap, CFDictionaryRef options);
CGColorSpaceRef CGImageCreateColorSpaceFromExifOrData(CFTypeRef exifOrData, CFDictionaryRef options);
CFDataRef CGImageCreateCombinedXMPData(CGImageMetadataRef metadata, CFDataRef existingXMP, CFDictionaryRef options);
CFDataRef CGImageCreateDataFromMetadata(CGImageMetadataRef metadata, CFDictionaryRef options);
CGImageMetadataRef CGImageCreateFlexRangeMetadata(CGImageRef image, CFDictionaryRef options);
CGImageMetadataRef CGImageCreateMetadataFromData(CFDataRef data, CFDictionaryRef options);
CFDictionaryRef CGImageCreatePixelBufferAttributesForHDRTarget(CFDictionaryRef options);
bool CGImageWriteEXIFJPEGWithMetadata(CFMutableDataRef destData, CGImageRef image, CGImageMetadataRef metadata, CFDictionaryRef options);

/* CGImageSource & CGImageAnimation additions */
CFTypeID CGImageSourceGetTypeID(void);
CFTypeID CGImageDestinationGetTypeID(void);
CGImageSourceStatus CGImageSourceGetStatus(CGImageSourceRef isrc);
CGImageSourceRef CGImageSourceCreateIncremental(CFDictionaryRef options);
void CGImageSourceUpdateData(CGImageSourceRef isrc, CFDataRef data, bool final_chunk);
OSStatus CGAnimateImageDataWithBlock(CFDataRef data, CFDictionaryRef options, void *block);
CFArrayRef CGImageSourceCopyTypeIdentifiers(void);
CFDictionaryRef CGImageSourceCopyProperties(CGImageSourceRef isrc, CFDictionaryRef options);
CGImageRef CGImageSourceCreateThumbnailAtIndex(CGImageSourceRef isrc, size_t index, CFDictionaryRef options);
size_t CGImageSourceGetPrimaryImageIndex(CGImageSourceRef isrc);
CGImageSourceStatus CGImageSourceGetStatusAtIndex(CGImageSourceRef isrc, size_t index);
CFStringRef CGImageSourceGetTypeWithExtension(CFStringRef extension);
CGImageMetadataRef CGImageSourceCopyMetadataAtIndex(CGImageSourceRef isrc, size_t index, CFDictionaryRef options);
CFDictionaryRef CGImageSourceCopyAuxiliaryDataInfoAtIndex(CGImageSourceRef isrc, size_t index, CFStringRef auxiliaryImageDataType);
CFDictionaryRef CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions(CGImageSourceRef isrc, size_t index, CFStringRef auxiliaryImageDataType, CFDictionaryRef options);

/* CGImageDestination additions */
void CGImageDestinationAddAuxiliaryDataInfo(CGImageDestinationRef idst, CFStringRef auxiliaryImageDataType, CFDictionaryRef auxiliaryDataInfoDictionary);
bool CGImageDestinationCopyImageSource(CGImageDestinationRef idst, CGImageSourceRef isrc, CFDictionaryRef options, CFErrorRef *err);

/* CGImageMetadata & CGImageMetadataTag public + SPI surface */
CFTypeID CGImageMetadataGetTypeID(void);
CGMutableImageMetadataRef CGImageMetadataCreateMutable(void);
CGMutableImageMetadataRef CGImageMetadataCreateMutableCopy(CGImageMetadataRef metadata);
CGImageMetadataRef CGImageMetadataCreateFromXMPData(CFDataRef data);
CGImageMetadataRef CGImageMetadataCreateFromData(CFDataRef data, CFDictionaryRef options);
CFDataRef CGImageMetadataCreateXMPData(CGImageMetadataRef metadata, CFDictionaryRef options);
CFDataRef CGImageMetadataCreateSerializedData(CGImageMetadataRef metadata, CFDictionaryRef options);
bool CGImageMetadataRegisterNamespaceForPrefix(CGMutableImageMetadataRef metadata, CFStringRef xmlns, CFStringRef prefix, CFErrorRef *err);
CFArrayRef CGImageMetadataCopyTags(CGImageMetadataRef metadata);
CGImageMetadataTagRef CGImageMetadataCopyTagWithPath(CGImageMetadataRef metadata, CGImageMetadataTagRef parent, CFStringRef path);
bool CGImageMetadataSetTagWithPath(CGMutableImageMetadataRef metadata, CGImageMetadataTagRef parent, CFStringRef path, CGImageMetadataTagRef tag);
bool CGImageMetadataSetValueWithPath(CGMutableImageMetadataRef metadata, CGImageMetadataTagRef parent, CFStringRef path, CFTypeRef value);
bool CGImageMetadataRemoveTagWithPath(CGMutableImageMetadataRef metadata, CGImageMetadataTagRef parent, CFStringRef path);
void CGImageMetadataEnumerateTagsUsingBlock(CGImageMetadataRef metadata, CFStringRef rootPath, CFDictionaryRef options, CGImageMetadataTagBlock block);

CGImageMetadataTagRef CGImageMetadataTagCreate(CFStringRef xmlns, CFStringRef prefix, CFStringRef name, CGImageMetadataType type, CFTypeRef value);
CFStringRef CGImageMetadataTagCopyNamespace(CGImageMetadataTagRef tag);
CFStringRef CGImageMetadataTagCopyPrefix(CGImageMetadataTagRef tag);
CFStringRef CGImageMetadataTagCopyName(CGImageMetadataTagRef tag);
CFTypeRef CGImageMetadataTagCopyValue(CGImageMetadataTagRef tag);
CGImageMetadataType CGImageMetadataTagGetType(CGImageMetadataTagRef tag);

/* CGImageMetadataProperty & CGImageMetadataValue SPIs */
CFArrayRef CGImageMetadataCreateMetadataProperties(CGImageMetadataRef metadata);
CGImageMetadataRef CGImageMetadataCreateFromMetadataProperties(CFArrayRef properties);
CGImageMetadataPropertyRef CGImageMetadataPropertyCreate(CFStringRef schema, CFStringRef name, CFTypeRef value);
CFTypeRef CGImageMetadataPropertyGetValue(CGImageMetadataPropertyRef property);
bool CGImageMetadataPropertySetValue(CGImageMetadataPropertyRef property, CFTypeRef value);
CGImageMetadataPropertyRef GetMetadataPropertyMatchingSchemaAndPropertyName(CFArrayRef properties, CFStringRef schema, CFStringRef name);

CGImageMetadataValueRef CGImageMetadataValueCreate(CFTypeRef value, CFStringRef namespaceURI, CFStringRef prefix);
CFStringRef CGImageMetadataValueGetNamespaceURI(CGImageMetadataValueRef metaValue);
CFTypeRef CGImageMetadataValueGetValue(CGImageMetadataValueRef metaValue);
void CGImageMetadataValueSetNamespaceURI(CGImageMetadataValueRef metaValue, CFStringRef namespaceURI);
void CGImageMetadataValueSetSuggestedNamespacePrefix(CGImageMetadataValueRef metaValue, CFStringRef prefix);

/* --------------------------------------------------------------------------
 * 126 Missing ImageIO CFStringRef Constants Imported Across Xcode 27.2
 * -------------------------------------------------------------------------- */

extern const CFStringRef kCGDisableMetal;
extern const CFStringRef kCGFlexRangeAlternateColorSpace;
extern const CFStringRef kCGFlexRangeBaseIsHDR;
extern const CFStringRef kCGFlexRangeOptions;
extern const CFStringRef kCGFlexRangeSubsample;
extern const CFStringRef kCGFlexRangeUseAlternateColor;
extern const CFStringRef kCGGenerateFlexGTC;
extern const CFStringRef kCGImageAuxiliaryDataInfoData;
extern const CFStringRef kCGImageAuxiliaryDataInfoDataDescription;
extern const CFStringRef kCGImageAuxiliaryDataInfoMetadata;
extern const CFStringRef kCGImageAuxiliaryDataInfoPixelBuffer;
extern const CFStringRef kCGImageAuxiliaryDataRepresentation;
extern const CFStringRef kCGImageAuxiliaryDataRepresentationPixelBuffer;
extern const CFStringRef kCGImageAuxiliaryDataTypeDepth;
extern const CFStringRef kCGImageAuxiliaryDataTypeDisparity;
extern const CFStringRef kCGImageAuxiliaryDataTypeHDRGainMap;
extern const CFStringRef kCGImageAuxiliaryDataTypeISOGainMap;
extern const CFStringRef kCGImageAuxiliaryDataTypePortraitEffectsMatte;
extern const CFStringRef kCGImageAuxiliaryDataTypeSemanticSegmentationGlassesMatte;
extern const CFStringRef kCGImageAuxiliaryDataTypeSemanticSegmentationHairMatte;
extern const CFStringRef kCGImageAuxiliaryDataTypeSemanticSegmentationSkinMatte;
extern const CFStringRef kCGImageAuxiliaryDataTypeSemanticSegmentationSkyMatte;
extern const CFStringRef kCGImageAuxiliaryDataTypeSemanticSegmentationTeethMatte;
extern const CFStringRef kCGImageDestinationEmbedThumbnail;
extern const CFStringRef kCGImageDestinationEncodeAlternateColorSpace;
extern const CFStringRef kCGImageDestinationEncodeBaseColorSpace;
extern const CFStringRef kCGImageDestinationEncodeGenerateGainMapWithBaseImage;
extern const CFStringRef kCGImageDestinationEncodeIsBaseImage;
extern const CFStringRef kCGImageDestinationEncodeRequest;
extern const CFStringRef kCGImageDestinationEncodeRequestOptions;
extern const CFStringRef kCGImageDestinationEncodeToISOGainmap;
extern const CFStringRef kCGImageDestinationICCProfile;
extern const CFStringRef kCGImageDestinationMetadata;
extern const CFStringRef kCGImageDestinationUseHardwareAcceleration;
extern const CFStringRef kCGImageMetadataShouldExcludeGPS;
extern const CFStringRef kCGImageMetadataShouldExcludeXMP;
extern const CFStringRef kCGImagePropertyBytesPerRow;
extern const CFStringRef kCGImagePropertyColorModel;
extern const CFStringRef kCGImagePropertyColorModelGray;
extern const CFStringRef kCGImagePropertyColorModelRGB;
extern const CFStringRef kCGImagePropertyDepth;
extern const CFStringRef kCGImagePropertyExifAuxDictionary;
extern const CFStringRef kCGImagePropertyExifAuxROIRegionFocusType;
extern const CFStringRef kCGImagePropertyExifAuxROIRegionList;
extern const CFStringRef kCGImagePropertyExifAuxROIRegionType;
extern const CFStringRef kCGImagePropertyExifCustomRendered;
extern const CFStringRef kCGImagePropertyExifDateTimeOriginal;
extern const CFStringRef kCGImagePropertyExifFlash;
extern const CFStringRef kCGImagePropertyExifFocalLenIn35mmFilm;
extern const CFStringRef kCGImagePropertyExifOffsetTimeOriginal;
extern const CFStringRef kCGImagePropertyExifPixelXDimension;
extern const CFStringRef kCGImagePropertyExifPixelYDimension;
extern const CFStringRef kCGImagePropertyExifSubsecTimeOriginal;
extern const CFStringRef kCGImagePropertyExifUserComment;
extern const CFStringRef kCGImagePropertyGroupImageDisparityAdjustment;
extern const CFStringRef kCGImagePropertyGroupImageIndexLeft;
extern const CFStringRef kCGImagePropertyGroupImageIndexMonoscopic;
extern const CFStringRef kCGImagePropertyGroupImageIndexRight;
extern const CFStringRef kCGImagePropertyGroupImageStereoAggressors;
extern const CFStringRef kCGImagePropertyGroupMonoscopicImageLocation;
extern const CFStringRef kCGImagePropertyGroupType;
extern const CFStringRef kCGImagePropertyGroupTypeStereoPair;
extern const CFStringRef kCGImagePropertyGroups;
extern const CFStringRef kCGImagePropertyHEIFDictionary;
extern const CFStringRef kCGImagePropertyHeight;
extern const CFStringRef kCGImagePropertyIPTCDateCreated;
extern const CFStringRef kCGImagePropertyIPTCDictionary;
extern const CFStringRef kCGImagePropertyIPTCDigitalCreationDate;
extern const CFStringRef kCGImagePropertyIPTCDigitalCreationTime;
extern const CFStringRef kCGImagePropertyIPTCKeywords;
extern const CFStringRef kCGImagePropertyIPTCTimeCreated;
extern const CFStringRef kCGImagePropertyIsFloat;
extern const CFStringRef kCGImagePropertyIsIndexed;
extern const CFStringRef kCGImagePropertyJPEGChromaSubsamplingX;
extern const CFStringRef kCGImagePropertyJPEGChromaSubsamplingY;
extern const CFStringRef kCGImagePropertyJPEGDictionary;
extern const CFStringRef kCGImagePropertyMakerAppleDictionary;
extern const CFStringRef kCGImagePropertyPixelFormat;
extern const CFStringRef kCGImagePropertyTGACompression;
extern const CFStringRef kCGImagePropertyTGADictionary;
extern const CFStringRef kCGImagePropertyTIFFCompression;
extern const CFStringRef kCGImagePropertyTIFFImageDescription;
extern const CFStringRef kCGImagePropertyTIFFModel;
extern const CFStringRef kCGImagePropertyTIFFTileLength;
extern const CFStringRef kCGImagePropertyTIFFTileWidth;
extern const CFStringRef kCGImagePropertyWidth;
extern const CFStringRef kCGImageSourceAddJPEGQualityInformation;
extern const CFStringRef kCGImageSourceCreateUnpremultipliedPNG;
extern const CFStringRef kCGImageSourceDecodeRequest;
extern const CFStringRef kCGImageSourceDecodeRequestOptions;
extern const CFStringRef kCGImageSourceDecodeToHDR;
extern const CFStringRef kCGImageSourceEnableRestrictedDecoding;
extern const CFStringRef kCGImageSourceNoiseTransitionEnabled;
extern const CFStringRef kCGImageSourceRasterizationDPI;
extern const CFStringRef kCGImageSourceRawReconstructionDefaults;
extern const CFStringRef kCGImageSourceRawReconstructionMethodVersions;
extern const CFStringRef kCGImageSourceRawReconstructionOptions;
extern const CFStringRef kCGImageSourceSharpenEnabled;
extern const CFStringRef kCGImageSourceShouldCacheImmediately;
extern const CFStringRef kCGImageSourceShouldExtendRaw;
extern const CFStringRef kCGImageSourceShouldUseMethodVersion;
extern const CFStringRef kCGImageSourceSkipMetadata;
extern const CFStringRef kCGImageSourceSubsampleFactor;
extern const CFStringRef kCGImageSourceTypeIdentifierHint;
extern const CFStringRef kCGImageSourceUseHardwareAcceleration;
extern const CFStringRef kCGImageSurfaceFormatRequest;
extern const CFStringRef kCGTargetColorSpace;
extern const CFStringRef kCGTargetHeadroom;
extern const CFStringRef kCGTargetPixelFormat;
extern const CFStringRef kCGTargetYCCMatrix;
extern const CFStringRef kCGToneMappingMode;
extern const CFStringRef kIIOCameraExtrinsics_Position;
extern const CFStringRef kIIOCameraExtrinsics_Rotation;
extern const CFStringRef kIIOCameraModelType_GenericPinhole;
extern const CFStringRef kIIOCameraModelType_SimplifiedPinhole;
extern const CFStringRef kIIOCameraModel_Intrinsics;
extern const CFStringRef kIIOCameraModel_ModelType;
extern const CFStringRef kIIOMetadata_CameraExtrinsicsKey;
extern const CFStringRef kIIOMetadata_CameraModelKey;
extern const CFStringRef kIIOMonoscopicImageLocation_Center;
extern const CFStringRef kIIOMonoscopicImageLocation_Left;
extern const CFStringRef kIIOMonoscopicImageLocation_Right;
extern const CFStringRef kIIOMonoscopicImageLocation_Unspecified;
extern const CFStringRef kIIOStereoAggressors_Severity;
extern const CFStringRef kIIOStereoAggressors_SubTypeURI;
extern const CFStringRef kIIOStereoAggressors_Type;

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_IMAGEIO_ADDITIONS_H */
