# ImageIO.framework Gap Stubs (`wsl/gap-stubs/ImageIO`)

Provides complete implementations for all **181** missing `ImageIO.framework` symbols (`55` C functions + `126` `CFStringRef` property/option constants) imported anywhere across the 2,024 Mach-O binaries in **Xcode 27.2** (`llvm-nm-18 -m -u` against `/root/macrun-apps/Xcode27_2/Xcode.app` compared with Darling's `/usr/local/libexec/darling/System/Library/Frameworks/ImageIO.framework/Versions/A/ImageIO`).

## Audit Coverage Summary

- **Audit Rank:** `#24` overall (`Leaf Tier = 0`, `136` transitive / `13` direct Xcode Mach-O references)
- **Top-level macOS Xcode blockers (`5/5` covered):**
  1. `CGImageSourceCopyProperties` — sniffs PNG (`IHDR`), JPEG (`SOF0`/`SOF1`/`SOF2`), and GIF headers (or delegates to Darling's `CGImageSourceCopyPropertiesAtIndex` when loaded) and returns a populated `CFDictionaryRef` (`FileSize`, `PixelWidth`, `PixelHeight`, `Depth`, `ColorModel`).
  2. `CGImageSourceCopyTypeIdentifiers` — returns a `CFArrayRef` of 14 standard image UTIs (`public.png`, `public.jpeg`, `public.tiff`, `com.compuserve.gif`, `public.heic`, `public.heif`, `org.webmproject.webp`, `com.microsoft.bmp`, `com.microsoft.ico`, `com.apple.icns`, `com.adobe.pdf`, `public.jpeg-2000`, `com.truevision.tga-image`, `com.adobe.raw-image`).
  3. `CGImageSourceCreateThumbnailAtIndex` — respects `kCGImageSourceThumbnailMaxPixelSize` with aspect-preserving proportional scaling (and delegates to Darling's `CGImageSourceCreateImageAtIndex` for native Darling sources).
  4. `kCGImagePropertyExifUserComment` (`"UserComment"`)
  5. `kCGImagePropertyTIFFImageDescription` (`"ImageDescription"`)
- **Full Xcode 27.2 Bundle Coverage (`181/181` missing symbols, bringing total `ImageIO` coverage from `35/216` to `216/216` = `100%`):**
  - **9 `CGImageSource` functions:** `CGImageSourceCopyTypeIdentifiers`, `CGImageSourceCopyProperties`, `CGImageSourceCreateThumbnailAtIndex`, `CGImageSourceGetPrimaryImageIndex`, `CGImageSourceGetStatusAtIndex`, `CGImageSourceGetTypeWithExtension`, `CGImageSourceCopyMetadataAtIndex`, `CGImageSourceCopyAuxiliaryDataInfoAtIndex`, `CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions`
  - **2 `CGImageDestination` functions:** `CGImageDestinationAddAuxiliaryDataInfo`, `CGImageDestinationCopyImageSource`
  - **19 `CGImageMetadata` & `CGImageMetadataTag` functions:** stateful XMP metadata tree, built-in + custom namespace registry with conflict validation, hierarchical path get/set/remove, portable Block-ABI tag enumeration (`CGImageMetadataEnumerateTagsUsingBlock`), and UTF-8 XMP RDF XML serialization & parsing (`CGImageMetadataCreateXMPData` / `CGImageMetadataCreateFromXMPData`)
  - **12 `CGImageMetadataProperty` & `CGImageMetadataValue` SPIs:** `CGImageMetadataCreateMetadataProperties`, `CGImageMetadataCreateFromMetadataProperties`, `CGImageMetadataPropertyCreate`, `CGImageMetadataPropertyGetValue`, `CGImageMetadataPropertySetValue`, `GetMetadataPropertyMatchingSchemaAndPropertyName`, `CGImageMetadataValueCreate`, `CGImageMetadataValueGetNamespaceURI`, `CGImageMetadataValueGetValue`, `CGImageMetadataValueSetNamespaceURI`, `CGImageMetadataValueSetSuggestedNamespacePrefix`, `CGImageMetadataCreateSerializedData`
  - **13 Image / HDR / Scaling / IOSurface / EXIF-JPEG functions:** `CGGetImageIOVersion`, `CGImageIsInsideSRGB`, `CGImageCreateByScaling`, `CGImageCreateFromIOSurface`, `CGImageApplyHDRGainMap`, `CGImageConvertHDRGainMap`, `CGImageCreateColorSpaceFromExifOrData`, `CGImageCreateCombinedXMPData`, `CGImageCreateDataFromMetadata`, `CGImageCreateFlexRangeMetadata`, `CGImageCreateMetadataFromData`, `CGImageCreatePixelBufferAttributesForHDRTarget`, `CGImageWriteEXIFJPEGWithMetadata` (writes a valid SOI + APP1 XMP + DQT + SOF0 + DHT + SOS + EOI baseline JPEG stream)
  - **126 `CFStringRef` constants:** ABI-compatible with Darling's `CF_CONST_STRING` (`__CFConstantStringClassReference` resolved automatically via `dlsym` constructor when CoreFoundation is loaded).

## Logging

All stub entry points log invocations and parameters to `stderr` (`[ImageIO-stub] <fn>(...)`). Set `LUMENWING_IMAGEIO_LOG=0` to silence stderr logging while preserving the internal atomic call counter (`iio_get_logged_call_count()`).

## Build & Test

```bash
make test
```
