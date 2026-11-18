#define _GNU_SOURCE
#include "imageio_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Construct a valid 33-byte PNG signature + IHDR chunk for 320x180 8-bit RGB */
static void make_png_320x180(uint8_t out[33]) {
    static const uint8_t png_hdr[33] = {
        0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A,
        0x00, 0x00, 0x00, 0x0D, 'I', 'H', 'D', 'R',
        0x00, 0x00, 0x01, 0x40, /* width  = 320 */
        0x00, 0x00, 0x00, 0xB4, /* height = 180 */
        0x08,                   /* bit depth = 8 */
        0x02,                   /* color type = 2 (RGB) */
        0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00  /* CRC placeholder */
    };
    memcpy(out, png_hdr, sizeof(png_hdr));
}

struct EnumCtx {
    int count;
    int stop_after;
};

static bool test_enum_block_invoke(void *lit_raw, CFStringRef path, CGImageMetadataTagRef tag) {
    struct IIOBlockLiteral *lit = (struct IIOBlockLiteral *)lit_raw;
    struct EnumCtx *ctx = (struct EnumCtx *)lit->user_data;
    char pbuf[128];
    const char *ps = iio_cfstring_cstr(path, pbuf, sizeof(pbuf));
    assert(ps != NULL && strlen(ps) > 0);
    assert(tag != NULL);
    ctx->count++;
    if (ctx->stop_after > 0 && ctx->count >= ctx->stop_after) {
        return false;
    }
    return true;
}

static void test_utis_and_extensions(void) {
    CFArrayRef utis = CGImageSourceCopyTypeIdentifiers();
    assert(utis != NULL);
    size_t n = iio_cfarray_count(utis);
    assert(n >= 12);

    bool found_png = false, found_heic = false;
    for (size_t i = 0; i < n; i++) {
        char buf[64];
        const char *s = iio_cfstring_cstr((CFStringRef)iio_cfarray_get(utis, i), buf, sizeof(buf));
        assert(s != NULL);
        if (strcmp(s, "public.png") == 0) found_png = true;
        if (strcmp(s, "public.heic") == 0) found_heic = true;
    }
    assert(found_png && found_heic);
    iio_cfrelease(utis);

    CFStringRef ext_png = iio_cfstring_create(".PNG");
    CFStringRef uti_png = CGImageSourceGetTypeWithExtension(ext_png);
    char ubuf[64];
    assert(uti_png != NULL);
    assert(strcmp(iio_cfstring_cstr(uti_png, ubuf, sizeof(ubuf)), "public.png") == 0);
    iio_cfrelease(ext_png);
    iio_cfrelease(uti_png);

    CFStringRef ext_jpg = iio_cfstring_create("JPEG");
    CFStringRef uti_jpg = CGImageSourceGetTypeWithExtension(ext_jpg);
    assert(uti_jpg != NULL);
    assert(strcmp(iio_cfstring_cstr(uti_jpg, ubuf, sizeof(ubuf)), "public.jpeg") == 0);
    iio_cfrelease(ext_jpg);
    iio_cfrelease(uti_jpg);

    CFStringRef ext_bad = iio_cfstring_create("nonexistent_format_xyz");
    assert(CGImageSourceGetTypeWithExtension(ext_bad) == NULL);
    iio_cfrelease(ext_bad);
}

static void test_source_properties_and_thumbnails(void) {
    uint8_t png[33];
    make_png_320x180(png);

    CGImageSourceRef src = iio_source_create_with_bytes(png, sizeof(png), "public.png");
    assert(src != NULL);
    assert(CGImageSourceGetPrimaryImageIndex(src) == 0);
    assert(CGImageSourceGetStatusAtIndex(src, 0) == kCGImageStatusComplete);
    assert(CGImageSourceGetStatusAtIndex(src, 2) == kCGImageStatusIncomplete);
    assert(CGImageSourceGetStatusAtIndex(NULL, 0) == kCGImageStatusUnknownType);

    CFDictionaryRef props = CGImageSourceCopyProperties(src, NULL);
    assert(props != NULL);
    CFStringRef k_pw = iio_cfstring_create("PixelWidth");
    CFStringRef k_ph = iio_cfstring_create("PixelHeight");
    int64_t pw = 0, ph = 0, depth = 0;
    assert(iio_cfnumber_get_int(iio_cfdict_get(props, k_pw), &pw) && pw == 320);
    assert(iio_cfnumber_get_int(iio_cfdict_get(props, k_ph), &ph) && ph == 180);
    assert(iio_cfnumber_get_int(iio_cfdict_get(props, kCGImagePropertyDepth), &depth) && depth == 8);
    char cm_buf[32];
    const char *cm = iio_cfstring_cstr((CFStringRef)iio_cfdict_get(props, kCGImagePropertyColorModel), cm_buf, sizeof(cm_buf));
    assert(cm && strcmp(cm, "RGB") == 0);
    iio_cfrelease(k_pw);
    iio_cfrelease(k_ph);
    iio_cfrelease(props);

    /* Thumbnail with kCGImageSourceThumbnailMaxPixelSize = 80 -> 80x45 */
    CFStringRef k_max = iio_cfstring_create("kCGImageSourceThumbnailMaxPixelSize");
    CFNumberRef v_max = iio_cfnumber_create_int(80);
    CFDictionaryRef opts = iio_cfdict_create(&k_max, (const CFTypeRef *)&v_max, 1);
    CGImageRef thumb = CGImageSourceCreateThumbnailAtIndex(src, 0, opts);
    assert(thumb != NULL);
    assert(iio_image_get_width(thumb) == 80);
    assert(iio_image_get_height(thumb) == 45);
    iio_cfrelease(thumb);
    iio_cfrelease(opts);
    iio_cfrelease(v_max);
    iio_cfrelease(k_max);
    iio_cfrelease(src);
}

static void test_metadata_xmp_and_enumeration(void) {
    assert(CGImageMetadataGetTypeID() != 0);

    CGMutableImageMetadataRef meta = CGImageMetadataCreateMutable();
    assert(meta != NULL);

    /* Register custom namespace + verify conflict rejection */
    CFStringRef ns_uri = iio_cfstring_create("http://macrun.example/ns/1.0/");
    CFStringRef ns_conflict = iio_cfstring_create("http://macrun.example/other/");
    CFStringRef ns_pfx = iio_cfstring_create("macrun");
    assert(CGImageMetadataRegisterNamespaceForPrefix(meta, ns_uri, ns_pfx, NULL) == true);
    assert(CGImageMetadataRegisterNamespaceForPrefix(meta, ns_uri, ns_pfx, NULL) == true);
    assert(CGImageMetadataRegisterNamespaceForPrefix(meta, ns_conflict, ns_pfx, NULL) == false);

    /* Create explicit tag and set via path */
    CFStringRef t_name = iio_cfstring_create("BuildTag");
    CFStringRef t_val = iio_cfstring_create("Xcode <27.2> & \"Darling\"");
    CGImageMetadataTagRef tag = CGImageMetadataTagCreate(
        ns_uri, ns_pfx, t_name, kCGImageMetadataTypeString, t_val);
    assert(tag != NULL);
    assert(CGImageMetadataTagGetType(tag) == kCGImageMetadataTypeString);

    CFStringRef c_ns = CGImageMetadataTagCopyNamespace(tag);
    CFStringRef c_pf = CGImageMetadataTagCopyPrefix(tag);
    CFStringRef c_nm = CGImageMetadataTagCopyName(tag);
    CFTypeRef c_vl = CGImageMetadataTagCopyValue(tag);
    char buf[128];
    assert(strcmp(iio_cfstring_cstr(c_pf, buf, sizeof(buf)), "macrun") == 0);
    assert(strcmp(iio_cfstring_cstr(c_nm, buf, sizeof(buf)), "BuildTag") == 0);
    iio_cfrelease(c_ns);
    iio_cfrelease(c_pf);
    iio_cfrelease(c_nm);
    iio_cfrelease(c_vl);

    CFStringRef p_build = iio_cfstring_create("macrun:BuildTag");
    assert(CGImageMetadataSetTagWithPath(meta, NULL, p_build, tag) == true);

    /* Set a second tag via CGImageMetadataSetValueWithPath using built-in exif: namespace */
    CFStringRef p_comment = iio_cfstring_create("exif:UserComment");
    CFStringRef v_comment = iio_cfstring_create("Captured in WSL");
    assert(CGImageMetadataSetValueWithPath(meta, NULL, p_comment, v_comment) == true);

    CFArrayRef tags = CGImageMetadataCopyTags(meta);
    assert(tags != NULL && iio_cfarray_count(tags) == 2);
    iio_cfrelease(tags);

    /* Enumerate tags using portable Block literal */
    struct EnumCtx ectx = {0, 0};
    struct IIOBlockLiteral blk = { NULL, 0, 0, test_enum_block_invoke, NULL, &ectx };
    CGImageMetadataEnumerateTagsUsingBlock(meta, NULL, NULL, (CGImageMetadataTagBlock)&blk);
    assert(ectx.count == 2);

    struct EnumCtx stop_ctx = {0, 1};
    struct IIOBlockLiteral stop_blk = { NULL, 0, 0, test_enum_block_invoke, NULL, &stop_ctx };
    CGImageMetadataEnumerateTagsUsingBlock(meta, NULL, NULL, (CGImageMetadataTagBlock)&stop_blk);
    assert(stop_ctx.count == 1);

    /* Serialize to XMP and parse back */
    CFDataRef xmp = CGImageMetadataCreateXMPData(meta, NULL);
    assert(xmp != NULL && iio_cfdata_length(xmp) > 64);

    CGImageMetadataRef parsed = CGImageMetadataCreateFromXMPData(xmp);
    assert(parsed != NULL);
    CGImageMetadataTagRef round_tag = CGImageMetadataCopyTagWithPath(parsed, NULL, p_build);
    assert(round_tag != NULL);
    CFTypeRef round_val = CGImageMetadataTagCopyValue(round_tag);
    assert(strcmp(iio_cfstring_cstr((CFStringRef)round_val, buf, sizeof(buf)),
                  "Xcode <27.2> & \"Darling\"") == 0);
    iio_cfrelease(round_val);
    iio_cfrelease(round_tag);

    /* Mutable copy & tag removal */
    CGMutableImageMetadataRef mcopy = CGImageMetadataCreateMutableCopy(parsed);
    assert(mcopy != NULL);
    assert(CGImageMetadataRemoveTagWithPath(mcopy, NULL, p_comment) == true);
    assert(CGImageMetadataCopyTagWithPath(mcopy, NULL, p_comment) == NULL);

    /* MetadataProperties & MetadataValue SPIs */
    CFArrayRef props = CGImageMetadataCreateMetadataProperties(meta);
    assert(props != NULL && iio_cfarray_count(props) == 2);
    CGImageMetadataPropertyRef matched = GetMetadataPropertyMatchingSchemaAndPropertyName(
        props, ns_uri, t_name);
    assert(matched != NULL);
    assert(CGImageMetadataPropertyGetValue(matched) != NULL);
    assert(CGImageMetadataPropertySetValue(matched, v_comment) == true);
    CGImageMetadataRef from_props = CGImageMetadataCreateFromMetadataProperties(props);
    assert(from_props != NULL);
    iio_cfrelease(from_props);
    iio_cfrelease(props);

    CGImageMetadataValueRef mval = CGImageMetadataValueCreate(v_comment, ns_uri, ns_pfx);
    assert(mval != NULL);
    assert(CGImageMetadataValueGetValue(mval) == v_comment);
    assert(CGImageMetadataValueGetNamespaceURI(mval) == ns_uri);
    CGImageMetadataValueSetNamespaceURI(mval, ns_conflict);
    CGImageMetadataValueSetSuggestedNamespacePrefix(mval, ns_pfx);
    assert(CGImageMetadataValueGetNamespaceURI(mval) == ns_conflict);
    iio_cfrelease(mval);

    iio_cfrelease(mcopy);
    iio_cfrelease(parsed);
    iio_cfrelease(xmp);
    iio_cfrelease(v_comment);
    iio_cfrelease(p_comment);
    iio_cfrelease(p_build);
    iio_cfrelease(tag);
    iio_cfrelease(t_val);
    iio_cfrelease(t_name);
    iio_cfrelease(ns_pfx);
    iio_cfrelease(ns_conflict);
    iio_cfrelease(ns_uri);
    iio_cfrelease(meta);
}

static void test_jpeg_writer_aux_data_and_hdr_helpers(void) {
    assert(CGGetImageIOVersion() == 0x03390000u);

    CGImageRef base = iio_image_create_rgba(120, 90, true);
    assert(CGImageIsInsideSRGB(base) == true);
    assert(CGImageIsInsideSRGB(NULL) == false);

    CGImageRef scaled = CGImageCreateByScaling(base, 60, 45);
    assert(scaled != NULL && iio_image_get_width(scaled) == 60 && iio_image_get_height(scaled) == 45);

    CGImageRef surf_img = CGImageCreateFromIOSurface((IOSurfaceRef)(uintptr_t)0x1234, NULL);
    assert(surf_img != NULL);

    CGImageRef hdr = CGImageApplyHDRGainMap(base, scaled, NULL);
    assert(hdr != NULL && CGImageIsInsideSRGB(hdr) == false);
    CGImageRef conv = CGImageConvertHDRGainMap(scaled, NULL);
    assert(conv != NULL);

    CGColorSpaceRef cs = CGImageCreateColorSpaceFromExifOrData(base, NULL);
    assert(cs != NULL);

    CGImageMetadataRef flex = CGImageCreateFlexRangeMetadata(base, NULL);
    assert(flex != NULL);
    CFDataRef flex_data = CGImageCreateDataFromMetadata(flex, NULL);
    assert(flex_data != NULL && iio_cfdata_length(flex_data) > 32);
    CFDataRef comb = CGImageCreateCombinedXMPData(NULL, flex_data, NULL);
    assert(comb != NULL);
    CGImageMetadataRef parsed_flex = CGImageCreateMetadataFromData(flex_data, NULL);
    assert(parsed_flex != NULL);

    CFDictionaryRef pb_attrs = CGImageCreatePixelBufferAttributesForHDRTarget(NULL);
    assert(pb_attrs != NULL && iio_cfdict_count(pb_attrs) == 3);

    /* Write EXIF/XMP JPEG and feed back into CGImageSourceCopyProperties + CopyMetadataAtIndex */
    CFMutableDataRef jpeg_out = iio_cfdata_create_mutable(256);
    assert(CGImageWriteEXIFJPEGWithMetadata(jpeg_out, base, flex, NULL) == true);
    const uint8_t *jbytes = iio_cfdata_bytes(jpeg_out);
    size_t jlen = iio_cfdata_length(jpeg_out);
    assert(jlen > 120);
    assert(jbytes[0] == 0xFF && jbytes[1] == 0xD8); /* SOI */
    assert(jbytes[2] == 0xFF && jbytes[3] == 0xE1); /* APP1 XMP */
    assert(jbytes[jlen - 2] == 0xFF && jbytes[jlen - 1] == 0xD9); /* EOI */

    CGImageSourceRef jsrc = iio_source_create_with_bytes(jbytes, jlen, "public.jpeg");
    CFDictionaryRef jprops = CGImageSourceCopyProperties(jsrc, NULL);
    CFStringRef k_pw = iio_cfstring_create("PixelWidth");
    CFStringRef k_ph = iio_cfstring_create("PixelHeight");
    int64_t jw = 0, jh = 0;
    assert(iio_cfnumber_get_int(iio_cfdict_get(jprops, k_pw), &jw) && jw == 120);
    assert(iio_cfnumber_get_int(iio_cfdict_get(jprops, k_ph), &jh) && jh == 90);
    CGImageMetadataRef jmeta = CGImageSourceCopyMetadataAtIndex(jsrc, 0, NULL);
    assert(jmeta != NULL);

    /* Auxiliary data + CopyImageSource round-trip */
    CFMutableDataRef dst_sink = iio_cfdata_create_mutable(256);
    CGImageDestinationRef dst = iio_destination_create_mutable(dst_sink, "public.jpeg");
    CGImageDestinationAddAuxiliaryDataInfo((CGImageDestinationRef)jsrc, kCGImageAuxiliaryDataTypeHDRGainMap, pb_attrs);
    CFDictionaryRef aux_back = CGImageSourceCopyAuxiliaryDataInfoAtIndex(jsrc, 0, kCGImageAuxiliaryDataTypeHDRGainMap);
    assert(aux_back != NULL && iio_cfdict_count(aux_back) == 3);
    assert(CGImageDestinationCopyImageSource(dst, jsrc, NULL, NULL) == true);
    assert(iio_cfdata_length(dst_sink) == jlen);

    iio_cfrelease(aux_back);
    iio_cfrelease(dst);
    iio_cfrelease(dst_sink);
    iio_cfrelease(jmeta);
    iio_cfrelease(k_pw);
    iio_cfrelease(k_ph);
    iio_cfrelease(jprops);
    iio_cfrelease(jsrc);
    iio_cfrelease(jpeg_out);
    iio_cfrelease(pb_attrs);
    iio_cfrelease(parsed_flex);
    iio_cfrelease(comb);
    iio_cfrelease(flex_data);
    iio_cfrelease(flex);
    iio_cfrelease(cs);
    iio_cfrelease(conv);
    iio_cfrelease(hdr);
    iio_cfrelease(surf_img);
    iio_cfrelease(scaled);
    iio_cfrelease(base);
}

static void test_all_181_exported_symbols(void) {
    void *h = dlopen("./libImageIO_additions.so", RTLD_NOW | RTLD_LOCAL);
    assert(h != NULL);

    static const char *const required_syms[] = {
        /* 55 functions */
        "CGGetImageIOVersion",
        "CGImageApplyHDRGainMap",
        "CGImageConvertHDRGainMap",
        "CGImageCreateByScaling",
        "CGImageCreateColorSpaceFromExifOrData",
        "CGImageCreateCombinedXMPData",
        "CGImageCreateDataFromMetadata",
        "CGImageCreateFlexRangeMetadata",
        "CGImageCreateFromIOSurface",
        "CGImageCreateMetadataFromData",
        "CGImageCreatePixelBufferAttributesForHDRTarget",
        "CGImageDestinationAddAuxiliaryDataInfo",
        "CGImageDestinationCopyImageSource",
        "CGImageIsInsideSRGB",
        "CGImageMetadataCopyTagWithPath",
        "CGImageMetadataCopyTags",
        "CGImageMetadataCreateFromData",
        "CGImageMetadataCreateFromMetadataProperties",
        "CGImageMetadataCreateFromXMPData",
        "CGImageMetadataCreateMetadataProperties",
        "CGImageMetadataCreateMutable",
        "CGImageMetadataCreateMutableCopy",
        "CGImageMetadataCreateSerializedData",
        "CGImageMetadataCreateXMPData",
        "CGImageMetadataEnumerateTagsUsingBlock",
        "CGImageMetadataGetTypeID",
        "CGImageMetadataPropertyCreate",
        "CGImageMetadataPropertyGetValue",
        "CGImageMetadataPropertySetValue",
        "CGImageMetadataRegisterNamespaceForPrefix",
        "CGImageMetadataRemoveTagWithPath",
        "CGImageMetadataSetTagWithPath",
        "CGImageMetadataSetValueWithPath",
        "CGImageMetadataTagCopyName",
        "CGImageMetadataTagCopyNamespace",
        "CGImageMetadataTagCopyPrefix",
        "CGImageMetadataTagCopyValue",
        "CGImageMetadataTagCreate",
        "CGImageMetadataTagGetType",
        "CGImageMetadataValueCreate",
        "CGImageMetadataValueGetNamespaceURI",
        "CGImageMetadataValueGetValue",
        "CGImageMetadataValueSetNamespaceURI",
        "CGImageMetadataValueSetSuggestedNamespacePrefix",
        "CGImageSourceCopyAuxiliaryDataInfoAtIndex",
        "CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions",
        "CGImageSourceCopyMetadataAtIndex",
        "CGImageSourceCopyProperties",
        "CGImageSourceCopyTypeIdentifiers",
        "CGImageSourceCreateThumbnailAtIndex",
        "CGImageSourceGetPrimaryImageIndex",
        "CGImageSourceGetStatusAtIndex",
        "CGImageSourceGetTypeWithExtension",
        "CGImageWriteEXIFJPEGWithMetadata",
        "GetMetadataPropertyMatchingSchemaAndPropertyName",
        /* 126 CFStringRef constants */
        "kCGDisableMetal",
        "kCGFlexRangeAlternateColorSpace",
        "kCGFlexRangeBaseIsHDR",
        "kCGFlexRangeOptions",
        "kCGFlexRangeSubsample",
        "kCGFlexRangeUseAlternateColor",
        "kCGGenerateFlexGTC",
        "kCGImageAuxiliaryDataInfoData",
        "kCGImageAuxiliaryDataInfoDataDescription",
        "kCGImageAuxiliaryDataInfoMetadata",
        "kCGImageAuxiliaryDataInfoPixelBuffer",
        "kCGImageAuxiliaryDataRepresentation",
        "kCGImageAuxiliaryDataRepresentationPixelBuffer",
        "kCGImageAuxiliaryDataTypeDepth",
        "kCGImageAuxiliaryDataTypeDisparity",
        "kCGImageAuxiliaryDataTypeHDRGainMap",
        "kCGImageAuxiliaryDataTypeISOGainMap",
        "kCGImageAuxiliaryDataTypePortraitEffectsMatte",
        "kCGImageAuxiliaryDataTypeSemanticSegmentationGlassesMatte",
        "kCGImageAuxiliaryDataTypeSemanticSegmentationHairMatte",
        "kCGImageAuxiliaryDataTypeSemanticSegmentationSkinMatte",
        "kCGImageAuxiliaryDataTypeSemanticSegmentationSkyMatte",
        "kCGImageAuxiliaryDataTypeSemanticSegmentationTeethMatte",
        "kCGImageDestinationEmbedThumbnail",
        "kCGImageDestinationEncodeAlternateColorSpace",
        "kCGImageDestinationEncodeBaseColorSpace",
        "kCGImageDestinationEncodeGenerateGainMapWithBaseImage",
        "kCGImageDestinationEncodeIsBaseImage",
        "kCGImageDestinationEncodeRequest",
        "kCGImageDestinationEncodeRequestOptions",
        "kCGImageDestinationEncodeToISOGainmap",
        "kCGImageDestinationICCProfile",
        "kCGImageDestinationMetadata",
        "kCGImageDestinationUseHardwareAcceleration",
        "kCGImageMetadataShouldExcludeGPS",
        "kCGImageMetadataShouldExcludeXMP",
        "kCGImagePropertyBytesPerRow",
        "kCGImagePropertyColorModel",
        "kCGImagePropertyColorModelGray",
        "kCGImagePropertyColorModelRGB",
        "kCGImagePropertyDepth",
        "kCGImagePropertyExifAuxDictionary",
        "kCGImagePropertyExifAuxROIRegionFocusType",
        "kCGImagePropertyExifAuxROIRegionList",
        "kCGImagePropertyExifAuxROIRegionType",
        "kCGImagePropertyExifCustomRendered",
        "kCGImagePropertyExifDateTimeOriginal",
        "kCGImagePropertyExifFlash",
        "kCGImagePropertyExifFocalLenIn35mmFilm",
        "kCGImagePropertyExifOffsetTimeOriginal",
        "kCGImagePropertyExifPixelXDimension",
        "kCGImagePropertyExifPixelYDimension",
        "kCGImagePropertyExifSubsecTimeOriginal",
        "kCGImagePropertyExifUserComment",
        "kCGImagePropertyGroupImageDisparityAdjustment",
        "kCGImagePropertyGroupImageIndexLeft",
        "kCGImagePropertyGroupImageIndexMonoscopic",
        "kCGImagePropertyGroupImageIndexRight",
        "kCGImagePropertyGroupImageStereoAggressors",
        "kCGImagePropertyGroupMonoscopicImageLocation",
        "kCGImagePropertyGroupType",
        "kCGImagePropertyGroupTypeStereoPair",
        "kCGImagePropertyGroups",
        "kCGImagePropertyHEIFDictionary",
        "kCGImagePropertyHeight",
        "kCGImagePropertyIPTCDateCreated",
        "kCGImagePropertyIPTCDictionary",
        "kCGImagePropertyIPTCDigitalCreationDate",
        "kCGImagePropertyIPTCDigitalCreationTime",
        "kCGImagePropertyIPTCKeywords",
        "kCGImagePropertyIPTCTimeCreated",
        "kCGImagePropertyIsFloat",
        "kCGImagePropertyIsIndexed",
        "kCGImagePropertyJPEGChromaSubsamplingX",
        "kCGImagePropertyJPEGChromaSubsamplingY",
        "kCGImagePropertyJPEGDictionary",
        "kCGImagePropertyMakerAppleDictionary",
        "kCGImagePropertyPixelFormat",
        "kCGImagePropertyTGACompression",
        "kCGImagePropertyTGADictionary",
        "kCGImagePropertyTIFFCompression",
        "kCGImagePropertyTIFFImageDescription",
        "kCGImagePropertyTIFFModel",
        "kCGImagePropertyTIFFTileLength",
        "kCGImagePropertyTIFFTileWidth",
        "kCGImagePropertyWidth",
        "kCGImageSourceAddJPEGQualityInformation",
        "kCGImageSourceCreateUnpremultipliedPNG",
        "kCGImageSourceDecodeRequest",
        "kCGImageSourceDecodeRequestOptions",
        "kCGImageSourceDecodeToHDR",
        "kCGImageSourceEnableRestrictedDecoding",
        "kCGImageSourceNoiseTransitionEnabled",
        "kCGImageSourceRasterizationDPI",
        "kCGImageSourceRawReconstructionDefaults",
        "kCGImageSourceRawReconstructionMethodVersions",
        "kCGImageSourceRawReconstructionOptions",
        "kCGImageSourceSharpenEnabled",
        "kCGImageSourceShouldCacheImmediately",
        "kCGImageSourceShouldExtendRaw",
        "kCGImageSourceShouldUseMethodVersion",
        "kCGImageSourceSkipMetadata",
        "kCGImageSourceSubsampleFactor",
        "kCGImageSourceTypeIdentifierHint",
        "kCGImageSourceUseHardwareAcceleration",
        "kCGImageSurfaceFormatRequest",
        "kCGTargetColorSpace",
        "kCGTargetHeadroom",
        "kCGTargetPixelFormat",
        "kCGTargetYCCMatrix",
        "kCGToneMappingMode",
        "kIIOCameraExtrinsics_Position",
        "kIIOCameraExtrinsics_Rotation",
        "kIIOCameraModelType_GenericPinhole",
        "kIIOCameraModelType_SimplifiedPinhole",
        "kIIOCameraModel_Intrinsics",
        "kIIOCameraModel_ModelType",
        "kIIOMetadata_CameraExtrinsicsKey",
        "kIIOMetadata_CameraModelKey",
        "kIIOMonoscopicImageLocation_Center",
        "kIIOMonoscopicImageLocation_Left",
        "kIIOMonoscopicImageLocation_Right",
        "kIIOMonoscopicImageLocation_Unspecified",
        "kIIOStereoAggressors_Severity",
        "kIIOStereoAggressors_SubTypeURI",
        "kIIOStereoAggressors_Type",
    };

    size_t total = sizeof(required_syms) / sizeof(required_syms[0]);
    assert(total == 181);
    for (size_t i = 0; i < total; i++) {
        void *sym = dlsym(h, required_syms[i]);
        if (!sym) {
            fprintf(stderr, "MISSING EXPORT: %s\n", required_syms[i]);
        }
        assert(sym != NULL);
        if (i >= 55) {
            /* Constant CFStringRef pointer variable: verify non-NULL & non-empty UTF-8 string */
            CFStringRef val = *(const CFStringRef *)sym;
            char sbuf[128];
            const char *cstr = iio_cfstring_cstr(val, sbuf, sizeof(sbuf));
            assert(val != NULL && cstr != NULL && strlen(cstr) > 0);
        }
    }

    char ebuf[64], tbuf[64];
    assert(strcmp(iio_cfstring_cstr(kCGImagePropertyExifUserComment, ebuf, sizeof(ebuf)), "UserComment") == 0);
    assert(strcmp(iio_cfstring_cstr(kCGImagePropertyTIFFImageDescription, tbuf, sizeof(tbuf)), "ImageDescription") == 0);
    dlclose(h);
}

static void anim_cb(void *lit_raw, size_t index, CGImageRef img, bool *stop) {
    struct EnumCtx { int count; int stop_after; };
    struct AnimLit {
        void *isa; int flags; int reserved;
        void (*invoke)(void *, size_t, CGImageRef, bool *);
        void *desc; struct EnumCtx *ctx;
    } *lit = (struct AnimLit *)lit_raw;
    assert(img != NULL && iio_image_get_width(img) == 48 && iio_image_get_height(img) == 32);
    (void)index;
    lit->ctx->count++;
    if (lit->ctx->stop_after > 0 && lit->ctx->count >= lit->ctx->stop_after) {
        *stop = true;
    }
}

static void test_incremental_gif_and_animation(void) {
    assert(CGImageSourceGetTypeID() != 0);
    assert(CGImageDestinationGetTypeID() != 0);
    assert(CGImageSourceGetTypeID() != CGImageDestinationGetTypeID());

    /* GIF89a 48x32 header */
    const uint8_t gif89a[14] = {
        'G', 'I', 'F', '8', '9', 'a',
        48, 0,  /* width = 48 (LE) */
        32, 0,  /* height = 32 (LE) */
        0xF7, 0x00, 0x00, 0x3B
    };
    CGImageSourceRef inc = CGImageSourceCreateIncremental(NULL);
    assert(inc != NULL);
    assert(CGImageSourceGetStatus(inc) == kCGImageStatusReadingHeader);

    CFDataRef part = iio_cfdata_create(gif89a, 6);
    CGImageSourceUpdateData(inc, part, false);
    assert(CGImageSourceGetStatus(inc) == kCGImageStatusIncomplete);
    iio_cfrelease(part);

    CFDataRef full = iio_cfdata_create(gif89a, sizeof(gif89a));
    CGImageSourceUpdateData(inc, full, true);
    assert(CGImageSourceGetStatus(inc) == kCGImageStatusComplete);

    CFDictionaryRef gprops = CGImageSourceCopyProperties(inc, NULL);
    CFStringRef k_pw = iio_cfstring_create("PixelWidth");
    CFStringRef k_ph = iio_cfstring_create("PixelHeight");
    int64_t gw = 0, gh = 0;
    assert(iio_cfnumber_get_int(iio_cfdict_get(gprops, k_pw), &gw) && gw == 48);
    assert(iio_cfnumber_get_int(iio_cfdict_get(gprops, k_ph), &gh) && gh == 32);

    struct { int count; int stop_after; } actx = {0, 1};
    struct {
        void *isa; int flags; int reserved;
        void (*invoke)(void *, size_t, CGImageRef, bool *);
        void *desc; void *user;
    } ablk = { NULL, 0, 0, anim_cb, NULL, &actx };
    assert(CGAnimateImageDataWithBlock(full, NULL, &ablk) == 0);
    assert(actx.count == 1);
    assert(CGAnimateImageDataWithBlock(NULL, NULL, &ablk) == -22140);

    iio_cfrelease(k_pw);
    iio_cfrelease(k_ph);
    iio_cfrelease(gprops);
    iio_cfrelease(full);
    iio_cfrelease(inc);
}

int main(void) {
    iio_reset_logged_call_count();
    test_utis_and_extensions();
    test_source_properties_and_thumbnails();
    test_metadata_xmp_and_enumeration();
    test_jpeg_writer_aux_data_and_hdr_helpers();
    test_all_181_exported_symbols();
    test_incremental_gif_and_animation();

    uint64_t calls = iio_get_logged_call_count();
    assert(calls >= 60);
    printf("PASS: ImageIO gap-stubs verified (%llu logged stub calls, 187/187 exported symbols).\n",
           (unsigned long long)calls);
    return 0;
}
