# Darling Framework & Symbol Gap Audit for Xcode 27.2 (November 2026)

- **Date:** 2026-11-17
- **Agent:** c8
- **Branch:** `analysis/darling-gap-2026-11`
- **Audit tool:** `wsl/scripts/framework_audit.py` (read-only, deterministic, re-runnable)
- **Machine-readable dataset:** `docs/darling-gap-audit-data.json`
- **Target app:** `/root/macrun-apps/Xcode27_2/Xcode.app` (`Xcode 27.2`)

---

## 1. Executive Summary

| Metric | Count |
|---|---:|
| Seed Mach-O binaries walked (`Contents/MacOS` + `Contents/Frameworks`) | **56** |
| Transitive Xcode bundled Mach-O binaries (`+SharedFrameworks`, `SystemFrameworks`, etc.) | **231** |
| Total transitive macOS / Developer dependencies required | **399** |
| Present in `/root/darling/src/` | **242 / 399** |
| Installed in `/usr/local/libexec/darling/` | **241 / 399** |
| Patched/stubbed in `wsl/darling-additions/` | **15** |
| **Total Identified Gaps** (`251` Darling OS + `5` `/Library/Developer` `.pkg` payloads) | **256** |
| — Missing library completely (`dyld: Library not loaded`) | **158** |
| — Library present, missing Xcode-imported symbols (`dyld: Symbol not found`) | **46** |
| — Library present, Xcode-imported symbols are auto-generated `STUB:`s / hollow shells | **52** |
| — **Actionable Leaf Tier-0 Darling OS Gaps** (`0` missing-library deps; buildable today) | **126** |

> **Note on `/Library/Developer/...` companion frameworks (`5` entries at the tail of Section 4):** Frameworks under `/Library/Developer/PrivateFrameworks/` (`CoreDevice`, `CoreSimulator`, `ROCKit`, `DVTDownloads`) are **Apple Xcode first-launch `.pkg` payloads** (`Contents/Resources/Packages/{XcodeSystemResources.pkg, MobileDeviceDevelopment.pkg}`, already unpacked in `/root/macrun-tools/xcode-system-resources-27.2/Library/` and `/root/macrun-tools/mobiledevice-27.2/`), not macOS libraries in `/root/darling/src/`. They should be staged into `/usr/local/libexec/darling/Library/Developer/` rather than re-stubbed in C, so Section 2 focuses strictly on true Darling `/System/Library` and `/usr/lib` targets.

---

## 2. Prioritized "Next 20 Stubs to Write" Worklist (for `c1`)

Ordered top-to-bottom so `c1` can implement them sequentially without hitting downstream link blockers:
1. **Leaves first (`Leaf Tier = 0`):** Every library below has zero uninstalled (`missing-library`) dependencies — all of its own `LC_LOAD_DYLIB` targets already exist in `/usr/local/libexec/darling`.
2. **Strong load-graph blockers before weak-only links:** Prioritizes libraries/symbols that abort `dyld` / `dlopen` during Xcode startup (`libIDEApplicationLoader` -> `DVTFoundation` -> `SymbolicationDT` -> `DebugSymbolsDT` -> `IDEKit`).
3. **Maximum Xcode binary fan-in per LOC (WSJF):** Ranked by `(Xcode binary refs * blocker weight) / (sqrt(est_LOC) * depth_factor)`.

| # | Dependency (`install_name`) | In `darling/src` | In `additions` | Impl / Decl (%) | Xcode Refs (Trans / Dir) | Xcode Syms (Miss / Stub / Tot) | Leaf Tier | Est. LOC | Action for `c1` |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `/usr/lib/libobjc.A.dylib` | Yes | No | 364/445 (81.8%) | 231 / 218 | 3 / 0 / 123 | 0 | ~48 | Add 3 missing exports (+0 stubs) in `darling-additions/libobjc` |
| 2 | `/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation` | Yes | Yes | 2006/3547 (56.5%) | 226 / 171 | 9 / 0 / 398 | 0 | ~152 | Add 9 missing exports (+0 stubs) in `darling-additions/CoreFoundation` |
| 3 | `/System/Library/Frameworks/SystemConfiguration.framework/Versions/A/SystemConfiguration` | Yes | No | 500/1125 (44.4%) | 208 / 2 | 3 / 0 / 3 | 0 | ~48 | Add 3 missing exports (+0 stubs) in `darling-additions/SystemConfiguration` |
| 4 | `/System/Library/PrivateFrameworks/FeatureFlags.framework/Versions/A/FeatureFlags` | **No** | No | 0/7 (0.0%) | 123 / 1 | 0 / 0 / 0 | 0 | ~55 | New stub target (`FeatureFlags`); export 0 Xcode syms |
| 5 | `/usr/lib/swift/libswiftDarwin.dylib` | Yes | No | 264/285 (92.6%) | 188 / 140 | 1 / 0 / 27 | 0 | ~46 | Add 1 missing exports (+0 stubs) in `darling-additions/libswiftDarwin` |
| 6 | `/System/Library/Frameworks/Security.framework/Versions/A/Security` | Yes | No | 4099/4712 (87.0%) | 208 / 24 | 9 / 0 / 167 | 0 | ~108 | Add 9 missing exports (+0 stubs) in `darling-additions/Security` |
| 7 | `/usr/lib/libc++.1.dylib` | Yes | No | 2080/2310 (90.0%) | 228 / 36 | 19 / 0 / 343 | 0 | ~208 | Add 19 missing exports (+0 stubs) in `darling-additions/libc++` |
| 8 | `/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking` | **No** | No | 0/2 (0.0%) | 99 / 1 | 1 / 0 / 1 | 0 | ~55 | New stub target (`SoftLinking`); export 1 Xcode syms |
| 9 | `/System/Library/Frameworks/OpenGL.framework/Versions/A/OpenGL` | Yes | No | 1345/1438 (93.5%) | 137 / 3 | 3 / 0 / 50 | 0 | ~48 | Add 3 missing exports (+0 stubs) in `darling-additions/OpenGL` |
| 10 | `/usr/lib/libAppleArchive.dylib` | **No** | No | 0/232 (0.0%) | 106 / 1 | 0 / 0 / 0 | 0 | ~55 | New stub target (`libAppleArchive`); export 0 Xcode syms |
| 11 | `/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit` | Yes | No | 1150/2379 (48.3%) | 208 / 10 | 14 / 0 / 47 | 0 | ~158 | Add 14 missing exports (+0 stubs) in `darling-additions/IOKit` |
| 12 | `/System/Library/Frameworks/OSLog.framework/Versions/A/OSLog` | **No** | No | 0/70 (0.0%) | 153 / 2 | 2 / 0 / 2 | 0 | ~109 | New stub target (`OSLog`); export 2 Xcode syms |
| 13 | `/System/Library/Frameworks/ImageIO.framework/Versions/A/ImageIO` | Yes | No | 44/13020 (0.3%) | 136 / 13 | 5 / 0 / 35 | 0 | ~68 | Add 5 missing exports (+0 stubs) in `darling-additions/ImageIO` |
| 14 | `/usr/lib/libMobileGestalt.dylib` | Yes | No | 0/1391 (0.0%) | 208 / 6 | 11 / 4 / 15 | 0 | ~168 | Add 11 missing exports (+4 stubs) in `darling-additions/libMobileGestalt` |
| 15 | `/usr/lib/libSystem.B.dylib` | Yes | No | 6145/9149 (67.2%) | 231 / 231 | 86 / 0 / 1202 | 0 | ~878 | Add 86 missing exports (+0 stubs) in `darling-additions/libSystem` |
| 16 | `/System/Library/Frameworks/CFNetwork.framework/Versions/A/CFNetwork` | Yes | Yes | 356/955 (37.3%) | 208 / 2 | 16 / 0 / 22 | 0 | ~178 | Add 16 missing exports (+0 stubs) in `darling-additions/CFNetwork` |
| 17 | `/usr/lib/libRosetta.dylib` | **No** | No | 0/42 (0.0%) | 99 / 2 | 9 / 0 / 9 | 0 | ~135 | New stub target (`libRosetta`); export 9 Xcode syms |
| 18 | `/usr/lib/libCoreEntitlements.dylib` | **No** | No | 0/62 (0.0%) | 93 / 1 | 6 / 0 / 6 | 0 | ~105 | New stub target (`libCoreEntitlements`); export 6 Xcode syms |
| 19 | `/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo` | Yes | No | 65/2200 (2.9%) | 138 / 8 | 14 / 0 / 34 | 0 | ~158 | Add 14 missing exports (+0 stubs) in `darling-additions/CoreVideo` |
| 20 | `/System/Library/PrivateFrameworks/SignpostSupport.framework/Versions/A/SignpostSupport` | **No** | No | 0/758 (0.0%) | 89 / 1 | 2 / 0 / 2 | 0 | ~109 | New stub target (`SignpostSupport`); export 2 Xcode syms |

### Concrete Symbol Targets for the Top 20 Worklist

1. **`libobjc`** (`src/external/objc4/runtime`) — missing: `__class_setCustomDeallocInitiation`, `_objc_claimAutoreleasedReturnValue`, `_objc_enumerateClasses`
2. **`CoreFoundation`** (`src/external/corefoundation`) — missing: `_CFStreamCreateBoundPair`, `_NSCalendarDayChangedNotification`, `_NSStringTransformStripDiacritics`, `_NSURLContentTypeKey`, `_OBJC_CLASS_$_NSConstantArray`, `_OBJC_CLASS_$_NSConstantDictionary`, `__CFRunLoopIsCurrent`, `___NSArray0__struct`, `___NSDictionary0__struct`
3. **`SystemConfiguration`** (`src/external/configd/SystemConfiguration.fproj`) — missing: `_SCNetworkInterfaceCopyAll`, `_SCNetworkInterfaceGetBSDName`, `_SCNetworkInterfaceGetLocalizedDisplayName`
4. **`FeatureFlags`** *(absent from `/root/darling/src`)* — umbrella / transitive / ObjC runtime lookup (provide linkable dylib + `LC_ID_DYLIB`)
5. **`libswiftDarwin`** (`src/external/swift`) — missing: `__swift_FORCE_LOAD_$_swift_Builtin_float`
6. **`Security`** (`src/external/security/OSX`) — missing: `_SecGenerateSelfSignedCertificateWithError`, `_SecIdentitySignCertificateWithParameters`, `_SecPolicyCreateAppleExternalDeveloperOptionalExpiry`, `_kSecCSRBasicConstraintsCA`, `_kSecCertificateExtendedKeyUsage`, `_kSecCertificateLifetime`, `_kSecCertificateSerialNumber`, `_kSecEKUServerAuth`, `_kSecSubjectAltNameIPAddress`
7. **`libc++`** (`src/external/libcxx`) — missing: `__ZNKSt3__14__fs10filesystem28recursive_directory_iterator13__dereferenceEv`, `__ZNKSt3__14__fs10filesystem4path10__filenameEv`, `__ZNKSt3__14__fs10filesystem4path11__extensionEv`, `__ZNKSt3__14__fs10filesystem4path13__parent_pathEv`, `__ZNKSt3__14__fs10filesystem4path9__compareENS_17basic_string_viewIcNS_11char_traitsIcEEEE`, `__ZNSt3__122__libcpp_verbose_abortEPKcz`, `__ZNSt3__14__fs10filesystem18__weakly_canonicalERKNS1_4pathEPNS_10error_codeE`, `__ZNSt3__14__fs10filesystem28recursive_directory_iterator11__incrementEPNS_10error_codeE`, `__ZNSt3__14__fs10filesystem28recursive_directory_iteratorC1ERKNS1_4pathENS1_17directory_optionsEPNS_10error_codeE`, `__ZNSt3__14__fs10filesystem8__statusERKNS1_4pathEPNS_10error_codeE`, ...
8. **`SoftLinking`** *(absent from `/root/darling/src`)* — missing: `__sl_dlopen`
9. **`OpenGL`** (`src/frameworks/OpenGL`) — missing: `_CGLGetVirtualScreen`, `_CGLUpdateContext`, `_glSwapAPPLE`
10. **`libAppleArchive`** *(absent from `/root/darling/src`)* — umbrella / transitive / ObjC runtime lookup (provide linkable dylib + `LC_ID_DYLIB`)
11. **`IOKit`** (`src/external/IOKitUser`) — missing: `_IOHIDEventGetDoubleValue`, `_IOHIDEventGetEventFlags`, `_IOHIDEventGetFloatValue`, `_IOHIDEventGetPhase`, `_IOHIDEventGetScrollMomentum`, `_IOHIDEventGetSenderID`, `_IOHIDEventGetTimeStamp`, `_IOHIDEventSystemClientCancel`, `_IOHIDEventSystemClientRegisterEventFilterCallbackWithPriority`, `_IOHIDEventSystemClientScheduleWithDispatchQueue`, ...
12. **`OSLog`** *(absent from `/root/darling/src`)* — missing: `_OBJC_CLASS_$_OSLogEntryLog`, `_OBJC_CLASS_$_OSLogStore`
13. **`ImageIO`** (`src/frameworks/ImageIO`) — missing: `_CGImageSourceCopyProperties`, `_CGImageSourceCopyTypeIdentifiers`, `_CGImageSourceCreateThumbnailAtIndex`, `_kCGImagePropertyExifUserComment`, `_kCGImagePropertyTIFFImageDescription`
14. **`libMobileGestalt`** (`src/libMobileGestalt`) — missing: `_MobileGestalt_copy_buildVersion_obj`, `_MobileGestalt_copy_hwModelStr_obj`, `_MobileGestalt_copy_productType_obj`, `_MobileGestalt_copy_productVersion_obj`, `_MobileGestalt_copy_runnableArchitectures_obj`, `_MobileGestalt_copy_supplementalBuildVersion_obj`, `_MobileGestalt_copy_uniqueDeviceID_obj`, `_MobileGestalt_copy_userAssignedDeviceName_obj`, `_MobileGestalt_get_cpuSubType`, `_MobileGestalt_get_cpuType`, ...; stub-only: `_MGCopyAnswer`, `_MGGetProductType`, `_MGGetSInt64Answer`, `_MGGetStringAnswer`
15. **`libSystem`** (`src/external/libsystem`) — missing: `_CONTAINER_PERSONA_PRIMARY`, `___chkstk_darwin`, `___invert_f4`, `__launch_service_stats_copy_impl`, `__os_feature_enabled_impl`, `_backtrace_async`, `_bzero`, `_container_copy_sandbox_token`, `_container_error_copy_unlocalized_description`, `_container_get_path`, ...
16. **`CFNetwork`** (`src/external/cfnetwork/src`) — missing: `__CFHTTPServerConnectionSetClient`, `__CFHTTPServerConnectionSetDispatchQueue`, `__CFHTTPServerCreateWithAcceptedSocket`, `__CFHTTPServerRequestCopyProperty`, `__CFHTTPServerRequestCreateResponseMessage`, `__CFHTTPServerResponseCreateWithBodyStream`, `__CFHTTPServerResponseCreateWithData`, `__CFHTTPServerResponseEnqueue`, `__CFHTTPServerSetDispatchQueue`, `__CFHTTPServerSetProperty`, ...
17. **`libRosetta`** *(absent from `/root/darling/src`)* — missing: `_aot_address_in_shared_cache`, `_aot_get_shared_cache_fragment_type`, `_aot_get_x86_address`, `_aot_get_x86_address_shared_cache`, `_aot_init_shared_cache_info`, `_aot_symbolication_session_create`, `_aot_symbolication_session_destroy`, `_rosetta_get_runtime_location`, `_rosetta_is_process_translated`
18. **`libCoreEntitlements`** *(absent from `/root/darling/src`)* — missing: `_CECRuntime`, `_CEContextIsSubset`, `_CEManagedContextFromCFData`, `_CEReleaseManagedContext`, `_CESerializeCFDictionary`, `_kCENoError`
19. **`CoreVideo`** (`src/frameworks/CoreVideo`) — missing: `_CVBufferPropagateAttachments`, `_CVDisplayLinkSetOutputHandler`, `_CVPixelBufferCreate`, `_CVPixelBufferCreateWithBytes`, `_CVPixelBufferGetBytesPerRow`, `_CVPixelBufferGetHeightOfPlane`, `_CVPixelBufferGetPixelFormatType`, `_CVPixelBufferGetTypeID`, `_CVPixelBufferGetWidthOfPlane`, `_CVPixelBufferPoolCreate`, ...
20. **`SignpostSupport`** *(absent from `/root/darling/src`)* — missing: `_OBJC_CLASS_$_SignpostSupportObjectExtractor`, `_OBJC_CLASS_$_SignpostSupportSubsystemCategoryAllowlist`

---

## 3. Methodology

1. **Binary & Transitive Import Extraction (`llvm-otool-18 -L` + Mach-O load commands):**
   - Walked `Xcode.app/Contents/MacOS` and `Xcode.app/Contents/Frameworks` (56 seed Mach-O binaries).
   - Resolved `@rpath`, `@loader_path`, and `@executable_path` across `LC_RPATH` entries and Xcode's bundle directories (`SharedFrameworks`, `SystemFrameworks`, `PlugIns`, `Library/Frameworks`, `Developer/...`), transitively expanding via `llvm-otool-18 -L` to **231** Xcode Mach-O images.
   - Transitively expanded system dependencies across `/usr/local/libexec/darling/` via `llvm-otool-18 -L` and cross-checked missing libraries' direct system prerequisites against macOS 27.2's `dyld_shared_cache_arm64e`, yielding **399** canonical macOS system libraries.
2. **Darling Presence & Symbol Implementation Audit:**
   - **(a) `/root/darling/src/`:** Indexed all 659 `/root/darling/build/**/cmake_install.cmake` install manifests plus `/root/darling/src/{frameworks,private-frameworks,external}` `CMakeLists.txt` targets.
   - **(b) `wsl/darling-additions/`:** Indexed all component directories, source files, and exported C/ObjC/constant symbols.
   - **(c) Implemented vs Declared Symbols:** Extracted authoritative macOS 27.2 declared symbol sets from `dyld_shared_cache_arm64e` export tries (with `MacOSX27.2.sdk` `.tbd` fallback and full `LC_REEXPORT_DYLIB` umbrella expansion). Extracted Darling's actual binary exports via `llvm-nm-18 -gU`, then scanned `/root/darling/src/` C/ObjC sources to subtract auto-generated placeholders (`puts("STUB: ...")`, `NSLog(@"Stub called: ...")`, `STUB()`, `UNIMPLEMENTED`). Simultaneously extracted all undefined symbols imported by Xcode (`llvm-nm-18 -m -u`) per two-level namespace library.
3. **Leaf-First Graph Ranking & LOC Estimation:**
   - `Leaf Tier = 0` means zero uninstalled (`missing-library`) dependencies in `/usr/local/libexec/darling`; higher tiers equal `1 + max(child.leaf_tier)` over the system dependency graph.
   - `Estimated LOC` models target scaffolding (`18` LOC existing Darling target vs `45` LOC new CMake target) plus per-symbol costs calibrated against existing `wsl/darling-additions/` implementations (`~10` LOC/C fn, `~32` LOC/ObjC class, `~28` LOC/Swift descriptor).

---

## 4. Complete Ranked Gap List (256 Gaps)

| Rank | Dependency | Short Name | `darling/src` | Installed | `additions` | Impl / Decl | Xcode Refs (T/D) | Weak Only | Xcode Miss / Stub | Leaf Tier | Est. LOC | Score |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | `/usr/lib/libobjc.A.dylib` | `libobjc` | Y | Y | N | 364/445 (82%) | 231/218 | N | 3/0 | 0 | 48 | 95.999 |
| 2 | `/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation` | `CoreFoundation` | Y | Y | Y | 2006/3547 (57%) | 226/171 | N | 9/0 | 0 | 152 | 47.855 |
| 3 | `/System/Library/Frameworks/SystemConfiguration.framework/Versions/A/SystemConfiguration` | `SystemConfiguration` | Y | Y | N | 500/1125 (44%) | 208/2 | N | 3/0 | 0 | 48 | 45.534 |
| 4 | `/System/Library/PrivateFrameworks/FeatureFlags.framework/Versions/A/FeatureFlags` | `FeatureFlags` | N | N | N | 0/7 (0%) | 123/1 | N | 0/0 | 0 | 55 | 33.985 |
| 5 | `/usr/lib/swift/libswiftDarwin.dylib` | `libswiftDarwin` | Y | Y | N | 264/285 (93%) | 188/140 | N | 1/0 | 0 | 46 | 32.849 |
| 6 | `/System/Library/Frameworks/Security.framework/Versions/A/Security` | `Security` | Y | Y | N | 4099/4712 (87%) | 208/24 | N | 9/0 | 0 | 108 | 32.218 |
| 7 | `/usr/lib/libc++.1.dylib` | `libc++` | Y | Y | N | 2080/2310 (90%) | 228/36 | N | 19/0 | 0 | 208 | 28.123 |
| 8 | `/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking` | `SoftLinking` | N | N | N | 0/2 (0%) | 99/1 | N | 1/0 | 0 | 55 | 27.794 |
| 9 | `/System/Library/Frameworks/OpenGL.framework/Versions/A/OpenGL` | `OpenGL` | Y | Y | N | 1345/1438 (94%) | 137/3 | N | 3/0 | 0 | 48 | 27.106 |
| 10 | `/usr/lib/libAppleArchive.dylib` | `libAppleArchive` | N | N | N | 0/232 (0%) | 106/1 | N | 0/0 | 0 | 55 | 26.11 |
| 11 | `/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit` | `IOKit` | Y | Y | N | 1150/2379 (48%) | 208/10 | N | 14/0 | 0 | 158 | 25.758 |
| 12 | `/System/Library/Frameworks/OSLog.framework/Versions/A/OSLog` | `OSLog` | N | N | N | 0/70 (0%) | 153/2 | N | 2/0 | 0 | 109 | 25.432 |
| 13 | `/System/Library/Frameworks/ImageIO.framework/Versions/A/ImageIO` | `ImageIO` | Y | Y | N | 44/13020 (0%) | 136/13 | N | 5/0 | 0 | 68 | 25.09 |
| 14 | `/usr/lib/libMobileGestalt.dylib` | `libMobileGestalt` | Y | Y | N | 0/1391 (0%) | 208/6 | N | 11/4 | 0 | 168 | 24.747 |
| 15 | `/usr/lib/libSystem.B.dylib` | `libSystem` | Y | Y | N | 6145/9149 (67%) | 231/231 | N | 86/0 | 0 | 878 | 24.214 |
| 16 | `/System/Library/Frameworks/CFNetwork.framework/Versions/A/CFNetwork` | `CFNetwork` | Y | Y | Y | 356/955 (37%) | 208/2 | N | 16/0 | 0 | 178 | 22.786 |
| 17 | `/usr/lib/libRosetta.dylib` | `libRosetta` | N | N | N | 0/42 (0%) | 99/2 | N | 9/0 | 0 | 135 | 16.876 |
| 18 | `/usr/lib/libCoreEntitlements.dylib` | `libCoreEntitlements` | N | N | N | 0/62 (0%) | 93/1 | N | 6/0 | 0 | 105 | 16.008 |
| 19 | `/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo` | `CoreVideo` | Y | Y | N | 65/2200 (3%) | 138/8 | N | 14/0 | 0 | 158 | 15.803 |
| 20 | `/System/Library/PrivateFrameworks/SignpostSupport.framework/Versions/A/SignpostSupport` | `SignpostSupport` | N | N | N | 0/758 (0%) | 89/1 | N | 2/0 | 0 | 109 | 15.292 |
| 21 | `/System/Library/PrivateFrameworks/AppleSystemInfo.framework/Versions/A/AppleSystemInfo` | `AppleSystemInfo` | Y | Y | N | 2/31 (6%) | 87/2 | N | 1/5 | 0 | 78 | 15.04 |
| 22 | `/System/Library/PrivateFrameworks/AssertionServices.framework/Versions/A/AssertionServices` | `AssertionServices` | Y | Y | N | 0/46 (0%) | 117/2 | N | 0/1 | 0 | 28 | 14.857 |
| 23 | `/System/Library/Frameworks/UniformTypeIdentifiers.framework/Versions/A/UniformTypeIdentifiers` | `UniformTypeIdentifiers` | Y | Y | N | 222/259 (86%) | 137/19 | N | 0/1 | 0 | 50 | 14.747 |
| 24 | `/System/Library/Frameworks/Metal.framework/Versions/A/Metal` | `Metal` | Y | Y | N | 37/1480 (2%) | 137/6 | N | 1/4 | 0 | 178 | 14.728 |
| 25 | `/System/Library/PrivateFrameworks/CoreSVG.framework/Versions/A/CoreSVG` | `CoreSVG` | N | N | N | 0/298 (0%) | 82/2 | N | 5/0 | 0 | 95 | 14.706 |
| 26 | `/System/Library/Frameworks/CoreImage.framework/Versions/A/CoreImage` | `CoreImage` | Y | Y | N | 42/699 (6%) | 137/13 | N | 3/6 | 0 | 208 | 14.403 |
| 27 | `/System/Library/PrivateFrameworks/LoggingSupport.framework/Versions/A/LoggingSupport` | `LoggingSupport` | Y | Y | N | 0/336 (0%) | 154/5 | N | 1/7 | 0 | 252 | 13.837 |
| 28 | `/System/Library/Frameworks/CoreText.framework/Versions/A/CoreText` | `CoreText` | Y | Y | N | 189/1031 (18%) | 113/10 | N | 13/0 | 0 | 148 | 13.319 |
| 29 | `/usr/lib/libspindump.dylib` | `libspindump` | N | N | N | 0/26 (0%) | 56/1 | N | 1/0 | 0 | 55 | 13.135 |
| 30 | `/System/Library/Frameworks/Network.framework/Versions/A/Network` | `Network` | Y | Y | N | 0/17862 (0%) | 130/4 | N | 8/0 | 0 | 206 | 12.908 |
| 31 | `/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore` | `QuartzCore` | Y | Y | Y | 692/5437 (13%) | 137/27 | N | 7/8 | 0 | 302 | 12.353 |
| 32 | `/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface` | `IOSurface` | Y | Y | N | 106/610 (17%) | 124/8 | N | 1/0 | 0 | 50 | 12.188 |
| 33 | `/usr/lib/liboah.dylib` | `liboah` | N | N | N | 0/42 (0%) | 46/2 | N | 2/0 | 0 | 65 | 11.795 |
| 34 | `/System/Library/Frameworks/AudioToolbox.framework/Versions/A/AudioToolbox` | `AudioToolbox` | Y | Y | N | 137/2110 (6%) | 58/3 | N | 3/0 | 0 | 48 | 11.739 |
| 35 | `/System/Library/PrivateFrameworks/StreamingZip.framework/Versions/A/StreamingZip` | `StreamingZip` | Y | Y | N | 2/95 (2%) | 91/1 | N | 0/1 | 0 | 28 | 11.376 |
| 36 | `/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics` | `CoreGraphics` | Y | Y | Y | 364/5656 (6%) | 140/61 | N | 61/1 | 0 | 638 | 11.276 |
| 37 | `/System/Library/Frameworks/Accelerate.framework/Versions/A/Accelerate` | `Accelerate` | Y | Y | N | 0/14351 (0%) | 108/2 | N | 7/9 | 0 | 178 | 11.078 |
| 38 | `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/ApplicationServices` | `ApplicationServices` | Y | Y | N | 3889/32377 (12%) | 111/11 | N | 1/18 | 0 | 208 | 11.048 |
| 39 | `/System/Library/Frameworks/CoreServices.framework/Versions/A/CoreServices` | `CoreServices` | Y | Y | N | 3114/9953 (31%) | 153/34 | N | 32/3 | 0 | 478 | 11.008 |
| 40 | `/usr/lib/swift/libswiftDemangle.dylib` | `libswiftDemangle` | N | N | N | 0/238 (0%) | 47/1 | N | 3/0 | 0 | 75 | 10.755 |
| 41 | `/System/Library/PrivateFrameworks/TCC.framework/Versions/A/TCC` | `TCC` | Y | Y | N | 90/362 (25%) | 93/2 | N | 0/2 | 0 | 38 | 10.352 |
| 42 | `/System/Library/PrivateFrameworks/CrashReporterSupport.framework/Versions/A/CrashReporterSupport` | `CrashReporterSupport` | Y | Y | N | 0/620 (0%) | 93/2 | N | 0/2 | 0 | 38 | 10.032 |
| 43 | `/System/Library/PrivateFrameworks/PlugInKit.framework/Versions/A/PlugInKit` | `PlugInKit` | Y | Y | N | 1/219 (0%) | 122/3 | N | 0/2 | 0 | 82 | 9.082 |
| 44 | `/usr/lib/swift/libswiftCore.dylib` | `libswiftCore` | Y | Y | N | 12994/15184 (86%) | 202/156 | N | 118/0 | 0 | 3010 | 8.942 |
| 45 | `/System/Library/PrivateFrameworks/DiskImages.framework/Versions/A/DiskImages` | `DiskImages` | Y | Y | N | 0/274 (0%) | 82/2 | N | 0/2 | 0 | 38 | 8.858 |
| 46 | `/System/Library/Frameworks/QuickLook.framework/Versions/A/QuickLook` | `QuickLook` | Y | Y | N | 0/608 (0%) | 39/2 | N | 2/1 | 0 | 48 | 8.711 |
| 47 | `/System/Library/PrivateFrameworks/CoreUI.framework/Versions/A/CoreUI` | `CoreUI` | Y | Y | N | 0/1606 (0%) | 121/6 | N | 0/4 | 0 | 102 | 8.664 |
| 48 | `/System/Library/Frameworks/SecurityFoundation.framework/Versions/A/SecurityFoundation` | `SecurityFoundation` | Y | Y | N | 1/4973 (0%) | 89/2 | N | 0/1 | 0 | 50 | 8.374 |
| 49 | `/System/Library/Frameworks/Carbon.framework/Versions/A/Carbon` | `Carbon` | Y | Y | N | 5004/33973 (15%) | 76/7 | N | 12/3 | 0 | 168 | 8.196 |
| 50 | `/System/Library/PrivateFrameworks/DiskManagement.framework/Versions/A/DiskManagement` | `DiskManagement` | Y | Y | N | 0/54 (0%) | 85/2 | N | 0/1 | 0 | 50 | 8.141 |
| 51 | `/System/Library/PrivateFrameworks/ViewBridge.framework/Versions/A/ViewBridge` | `ViewBridge` | Y | Y | N | 0/62 (0%) | 58/3 | N | 2/2 | 0 | 114 | 8.018 |
| 52 | `/System/Library/PrivateFrameworks/AssetCacheServices.framework/Versions/A/AssetCacheServices` | `AssetCacheServices` | Y | Y | N | 8/62 (13%) | 81/1 | N | 0/1 | 0 | 50 | 7.583 |
| 53 | `/usr/lib/libsandbox.1.dylib` | `libsandbox` | Y | Y | N | 0/36 (0%) | 52/1 | N | 0/2 | 0 | 38 | 6.704 |
| 54 | `/usr/lib/libcompression.dylib` | `libcompression` | Y | Y | Y | 7/54 (13%) | 160/4 | N | 0/0 | 0 | 59 | 6.456 |
| 55 | `/System/Library/Frameworks/CoreLocation.framework/Versions/A/CoreLocation` | `CoreLocation` | Y | Y | N | 0/436 (0%) | 89/3 | N | 0/3 | 0 | 92 | 6.207 |
| 56 | `/usr/lib/swift/libswift_RegexParser.dylib` | `libswift_RegexParser` | N | N | N | 0/2557 (0%) | 134/1 | N | 58/0 | 0 | 1669 | 6.097 |
| 57 | `/System/Library/Frameworks/AVFAudio.framework/Versions/A/AVFAudio` | `AVFAudio` | Y | Y | N | 0/609 (0%) | 53/1 | N | 5/1 | 0 | 166 | 5.991 |
| 58 | `/System/Library/PrivateFrameworks/PackageKit.framework/Versions/A/PackageKit` | `PackageKit` | Y | Y | N | 3/1093 (0%) | 52/5 | N | 1/5 | 0 | 188 | 5.886 |
| 59 | `/System/Library/PrivateFrameworks/DataDetectorsCore.framework/Versions/A/DataDetectorsCore` | `DataDetectorsCore` | Y | Y | N | 0/335 (0%) | 70/1 | N | 0/5 | 0 | 68 | 5.625 |
| 60 | `/usr/lib/libIOReport.dylib` | `libIOReport` | N | N | N | 0/63 (0%) | 32/1 | N | 8/0 | 0 | 125 | 5.383 |
| 61 | `/System/Library/Frameworks/VideoToolbox.framework/Versions/A/VideoToolbox` | `VideoToolbox` | Y | Y | N | 20/1769 (1%) | 61/1 | N | 0/4 | 0 | 58 | 5.313 |
| 62 | `/usr/lib/swift/libswift_Concurrency.dylib` | `libswift_Concurrency` | N | N | N | 0/1343 (0%) | 181/75 | N | 286/0 | 0 | 7405 | 5.251 |
| 63 | `/System/Library/PrivateFrameworks/AuthKit.framework/Versions/A/AuthKit` | `AuthKit` | Y | Y | N | 3/1705 (0%) | 88/10 | N | 2/4 | 0 | 166 | 4.979 |
| 64 | `/System/Library/PrivateFrameworks/NetworkStatistics.framework/Versions/A/NetworkStatistics` | `NetworkStatistics` | Y | Y | N | 58/282 (21%) | 89/2 | N | 0/13 | 0 | 148 | 4.948 |
| 65 | `/System/Library/PrivateFrameworks/IconServices.framework/Versions/A/IconServices` | `IconServices` | Y | Y | N | 54/621 (9%) | 91/5 | N | 1/6 | 0 | 242 | 3.813 |
| 66 | `/System/Library/Frameworks/AVFoundation.framework/Versions/A/AVFoundation` | `AVFoundation` | Y | Y | N | 71/4380 (2%) | 57/4 | N | 0/3 | 0 | 114 | 3.728 |
| 67 | `/System/Library/Frameworks/AVKit.framework/Versions/A/AVKit` | `AVKit` | Y | Y | N | 0/212 (0%) | 38/3 | N | 0/1 | 0 | 50 | 3.507 |
| 68 | `/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit` | `AppKit` | Y | Y | Y | 7677/60308 (13%) | 111/65 | N | 158/79 | 0 | 5558 | 3.105 |
| 69 | `/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation` | `Foundation` | Y | Y | Y | 3162/19381 (16%) | 208/208 | N | 1176/21 | 0 | 33368 | 3.097 |
| 70 | `/System/Library/PrivateFrameworks/kperf.framework/Versions/A/kperf` | `kperf` | Y | Y | N | 0/117 (0%) | 91/2 | N | 0/50 | 0 | 518 | 3.094 |
| 71 | `/System/Library/PrivateFrameworks/AuthKitUI.framework/Versions/A/AuthKitUI` | `AuthKitUI` | Y | Y | N | 0/643 (0%) | 39/3 | N | 1/1 | 0 | 82 | 3.051 |
| 72 | `/System/Library/Frameworks/SecurityInterface.framework/Versions/A/SecurityInterface` | `SecurityInterface` | Y | Y | N | 0/5044 (0%) | 36/2 | N | 0/2 | 0 | 82 | 2.797 |
| 73 | `/usr/lib/libpmsample.dylib` | `libpmsample` | Y | Y | N | 1/22 (5%) | 55/1 | N | 0/0 | 0 | 45 | 2.601 |
| 74 | `/System/Library/Frameworks/CoreData.framework/Versions/A/CoreData` | `CoreData` | Y | Y | N | 66/957 (7%) | 127/2 | N | 0/0 | 0 | 197 | 2.4 |
| 75 | `/usr/lib/libpmenergy.dylib` | `libpmenergy` | Y | Y | N | 1/7 (14%) | 46/1 | N | 0/0 | 0 | 38 | 2.384 |
| 76 | `/System/Library/Frameworks/PDFKit.framework/Versions/A/PDFKit` | `PDFKit` | Y | Y | N | 4/319 (1%) | 36/2 | N | 0/3 | 0 | 114 | 2.096 |
| 77 | `/System/Library/PrivateFrameworks/MobileAsset.framework/Versions/A/MobileAsset` | `MobileAsset` | Y | Y | N | 0/438 (0%) | 85/1 | N | 0/0 | 0 | 143 | 1.882 |
| 78 | `/System/Library/Frameworks/Quartz.framework/Versions/A/Frameworks/ImageKit.framework/Versions/A/ImageKit` | `ImageKit` | Y | Y | N | 167/2900 (6%) | 36/1 | N | 0/4 | 0 | 146 | 1.827 |
| 79 | `/System/Library/Frameworks/UserNotifications.framework/Versions/A/UserNotifications` | `UserNotifications` | Y | Y | N | 2/334 (1%) | 37/2 | N | 0/6 | 0 | 210 | 1.793 |
| 80 | `/System/Library/Frameworks/WebKit.framework/Versions/A/WebKit` | `WebKit` | Y | Y | N | 8/3971 (0%) | 52/5 | N | 61/11 | 0 | 2018 | 1.703 |
| 81 | `/System/Library/Frameworks/CoreMedia.framework/Versions/A/CoreMedia` | `CoreMedia` | Y | Y | N | 8/9086 (0%) | 85/1 | N | 0/0 | 0 | 268 | 1.374 |
| 82 | `/System/Library/Frameworks/ExecutionPolicy.framework/Versions/A/ExecutionPolicy` | `ExecutionPolicy` | N | N | N | 0/29 (0%) | 6/1 | N | 1/0 | 0 | 77 | 1.277 |
| 83 | `/System/Library/Frameworks/Quartz.framework/Versions/A/Frameworks/QuartzComposer.framework/Versions/A/QuartzComposer` | `QuartzComposer` | Y | Y | N | 96/7572 (1%) | 36/1 | N | 0/12 | 0 | 358 | 1.167 |
| 84 | `/System/Library/Frameworks/GLKit.framework/Versions/A/GLKit` | `GLKit` | Y | Y | N | 2/144 (1%) | 8/2 | N | 0/1 | 0 | 28 | 1.119 |
| 85 | `/System/Library/Frameworks/MapKit.framework/Versions/A/MapKit` | `MapKit` | Y | Y | N | 0/2440 (0%) | 10/3 | N | 2/11 | 0 | 368 | 0.951 |
| 86 | `/System/Library/Frameworks/Cocoa.framework/Versions/A/Cocoa` | `Cocoa` | Y | Y | N | 0/61266 (0%) | 59/6 | N | 0/0 | 0 | 268 | 0.938 |
| 87 | `/System/Library/PrivateFrameworks/iCalendar.framework/Versions/A/iCalendar` | `iCalendar` | N | N | N | 0/408 (0%) | 3/1 | N | 2/0 | 0 | 109 | 0.84 |
| 88 | `/System/Library/PrivateFrameworks/AppContainer.framework/Versions/A/AppContainer` | `AppContainer` | N | N | N | 0/43 (0%) | 3/1 | N | 0/0 | 0 | 55 | 0.787 |
| 89 | `/System/Library/Frameworks/SpriteKit.framework/Versions/A/SpriteKit` | `SpriteKit` | Y | Y | N | 0/190 (0%) | 7/1 | N | 0/1 | 0 | 50 | 0.698 |
| 90 | `/System/Library/Frameworks/AddressBook.framework/Versions/A/AddressBook` | `AddressBook` | Y | Y | N | 25/5293 (0%) | 7/1 | N | 0/2 | 0 | 82 | 0.545 |
| 91 | `/System/Library/Frameworks/DiscRecording.framework/Versions/A/DiscRecording` | `DiscRecording` | Y | Y | N | 0/1483 (0%) | 7/1 | N | 0/2 | 0 | 82 | 0.545 |
| 92 | `/System/Library/Frameworks/Quartz.framework/Versions/A/Quartz` | `Quartz` | Y | Y | N | 1548/17634 (9%) | 36/2 | N | 0/0 | 0 | 268 | 0.538 |
| 93 | `/System/Library/Frameworks/OSAKit.framework/Versions/A/OSAKit` | `OSAKit` | Y | Y | N | 0/364 (0%) | 7/1 | N | 0/6 | 0 | 210 | 0.34 |
| 94 | `/System/Library/PrivateFrameworks/MobileDevice.framework/Versions/A/MobileDevice` | `MobileDevice` | Y | Y | N | 0/603 (0%) | 6/3 | N | 0/23 | 0 | 248 | 0.313 |
| 95 | `/System/Library/Frameworks/Automator.framework/Versions/A/Automator` | `Automator` | Y | Y | N | 0/1323 (0%) | 7/1 | N | 0/9 | 0 | 306 | 0.282 |
| 96 | `/System/Library/Frameworks/DiscRecordingUI.framework/Versions/A/DiscRecordingUI` | `DiscRecordingUI` | Y | Y | N | 0/47 (0%) | 7/1 | N | 0/0 | 0 | 59 | 0.257 |
| 97 | `/System/Library/Frameworks/MultipeerConnectivity.framework/Versions/A/MultipeerConnectivity` | `MultipeerConnectivity` | Y | Y | N | 0/15 (0%) | 2/2 | N | 0/0 | 0 | 41 | 0.247 |
| 98 | `/System/Library/Frameworks/SceneKit.framework/Versions/A/SceneKit` | `SceneKit` | Y | Y | N | 234/483 (48%) | 9/2 | N | 0/27 | 0 | 634 | 0.24 |
| 99 | `/usr/lib/swift/libswift_Builtin_float.dylib` | `libswift_Builtin_float` | N | N | N | 0/16 (0%) | 181/0 | Y | 0/0 | 0 | 55 | 20.338 |
| 100 | `/usr/lib/swift/libswift_DarwinFoundation1.dylib` | `libswift_DarwinFoundation1` | N | N | N | 0/94 (0%) | 135/0 | Y | 0/0 | 0 | 55 | 15.169 |
| 101 | `/usr/lib/swift/libswift_DarwinFoundation2.dylib` | `libswift_DarwinFoundation2` | N | N | N | 0/15 (0%) | 121/0 | Y | 0/0 | 0 | 55 | 13.596 |
| 102 | `/usr/lib/libSpatial.dylib` | `libSpatial` | N | N | N | 0/0 (0%) | 100/0 | Y | 0/0 | 0 | 55 | 12.383 |
| 103 | `/usr/lib/libperfcheck.dylib` | `libperfcheck` | N | N | N | 0/96 (0%) | 116/0 | Y | 0/0 | 0 | 55 | 12.349 |
| 104 | `/usr/lib/libapp_launch_measurement.dylib` | `libapp_launch_measurement` | N | N | N | 0/30 (0%) | 89/0 | Y | 0/0 | 0 | 55 | 10.189 |
| 105 | `/usr/lib/swift/libswift_DarwinFoundation3.dylib` | `libswift_DarwinFoundation3` | N | N | N | 0/6 (0%) | 89/0 | Y | 0/0 | 0 | 55 | 10.001 |
| 106 | `/usr/lib/libAccessibility.dylib` | `libAccessibility` | Y | Y | N | 0/1305 (0%) | 89/1 | Y | 0/2 | 0 | 38 | 9.552 |
| 107 | `/usr/lib/libAXSafeCategoryBundle.dylib` | `libAXSafeCategoryBundle` | N | N | N | 0/8 (0%) | 89/0 | Y | 0/0 | 0 | 55 | 9.474 |
| 108 | `/usr/lib/libCRFSuite.dylib` | `libCRFSuite` | N | N | N | 0/152 (0%) | 60/0 | Y | 0/0 | 0 | 55 | 6.869 |
| 109 | `/System/Library/PrivateFrameworks/GPURawCounter.framework/Versions/A/GPURawCounter` | `GPURawCounter` | N | N | N | 0/31 (0%) | 89/1 | Y | 4/0 | 0 | 129 | 6.221 |
| 110 | `/usr/lib/libsysmon.dylib` | `libsysmon` | Y | Y | N | 0/36 (0%) | 89/2 | Y | 0/8 | 0 | 98 | 5.981 |
| 111 | `/usr/lib/libReverseProxyDevice.dylib` | `libReverseProxyDevice` | N | N | N | 0/9 (0%) | 55/0 | Y | 0/0 | 0 | 55 | 5.855 |
| 112 | `/System/Library/Frameworks/PreferencePanes.framework/Versions/A/PreferencePanes` | `PreferencePanes` | N | N | N | 0/162 (0%) | 57/0 | Y | 0/0 | 0 | 55 | 5.578 |
| 113 | `/System/Library/PrivateFrameworks/AutomationMode.framework/Versions/A/AutomationMode` | `AutomationMode` | N | N | N | 0/23 (0%) | 56/1 | Y | 3/0 | 0 | 75 | 5.062 |
| 114 | `/System/Library/PrivateFrameworks/DFRFoundation.framework/Versions/A/DFRFoundation` | `DFRFoundation` | N | N | N | 0/149 (0%) | 52/2 | Y | 2/0 | 0 | 65 | 4.987 |
| 115 | `/System/Library/Frameworks/_LocationEssentials.framework/Versions/A/_LocationEssentials` | `_LocationEssentials` | N | N | N | 0/50 (0%) | 38/0 | Y | 0/0 | 0 | 55 | 4.045 |
| 116 | `/System/Library/Frameworks/ReplayKit.framework/Versions/A/ReplayKit` | `ReplayKit` | N | N | N | 0/137 (0%) | 38/0 | Y | 0/0 | 0 | 55 | 3.719 |
| 117 | `/System/Library/PrivateFrameworks/ConfigurationProfiles.framework/Versions/A/ConfigurationProfiles` | `ConfigurationProfiles` | Y | Y | N | 5/288 (2%) | 48/1 | Y | 0/2 | 0 | 82 | 3.524 |
| 118 | `/System/Library/PrivateFrameworks/AssistantServices.framework/Versions/A/AssistantServices` | `AssistantServices` | Y | Y | N | 0/2861 (0%) | 89/1 | Y | 0/0 | 0 | 268 | 1.439 |
| 119 | `/System/Library/PrivateFrameworks/SpotlightIndex.framework/Versions/A/SpotlightIndex` | `SpotlightIndex` | Y | Y | N | 0/871 (0%) | 51/4 | Y | 0/0 | 0 | 195 | 0.999 |
| 120 | `/usr/lib/libdscsym.dylib` | `libdscsym` | N | N | N | 0/10 (0%) | 4/0 | Y | 0/0 | 0 | 55 | 0.426 |
| 121 | `/System/Library/PrivateFrameworks/CallstackAnalysis.framework/Versions/A/CallstackAnalysis` | `CallstackAnalysis` | N | N | N | 0/10 (0%) | 3/1 | Y | 3/0 | 0 | 141 | 0.233 |
| 122 | `/usr/lib/librealtime_safety.dylib` | `librealtime_safety` | N | N | N | 0/8 (0%) | 1/0 | Y | 0/0 | 0 | 55 | 0.124 |
| 123 | `/usr/lib/libate.dylib` | `libate` | N | N | N | 0/19 (0%) | 1/0 | Y | 0/0 | 0 | 55 | 0.117 |
| 124 | `/usr/lib/libParallelCompression.dylib` | `libParallelCompression` | N | N | N | 0/76 (0%) | 1/0 | Y | 0/0 | 0 | 55 | 0.114 |
| 125 | `/System/Library/SubFrameworks/ARKitFoundation.framework/Versions/A/ARKitFoundation` | `ARKitFoundation` | N | N | N | 0/326 (0%) | 1/0 | Y | 0/0 | 0 | 55 | 0.106 |
| 126 | `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vImage.framework/Versions/A/Libraries/libCGInterfaces.dylib` | `libCGInterfaces` | N | N | N | 0/1 (0%) | 1/0 | Y | 0/0 | 0 | 55 | 0.099 |
| 127 | `/usr/lib/swift/libswiftOSLog.dylib` | `libswiftOSLog` | N | N | N | 0/13 (0%) | 153/98 | N | 2/0 | 1 | 101 | 30.068 |
| 128 | `/usr/lib/swift/libswiftSystem_Foundation.dylib` | `libswiftSystem_Foundation` | N | N | N | 3238/19381 (17%) | 90/1 | N | 0/0 | 1 | 55 | 15.398 |
| 129 | `/usr/lib/swift/libswiftObservation.dylib` | `libswiftObservation` | N | N | N | 0/101 (0%) | 181/15 | N | 9/0 | 1 | 297 | 15.258 |
| 130 | `/System/Library/PrivateFrameworks/BaseBoard.framework/Versions/A/BaseBoard` | `BaseBoard` | N | N | N | 0/694 (0%) | 92/1 | N | 1/0 | 1 | 77 | 13.136 |
| 131 | `/System/Library/PrivateFrameworks/RemoteXPC.framework/Versions/A/RemoteXPC` | `RemoteXPC` | N | N | N | 0/87 (0%) | 55/1 | N | 5/0 | 1 | 95 | 7.185 |
| 132 | `/usr/lib/swift/libswiftUniformTypeIdentifiers.dylib` | `libswiftUniformTypeIdentifiers` | N | N | N | 0/630 (0%) | 136/96 | N | 56/0 | 1 | 1613 | 7.053 |
| 133 | `/usr/lib/swift/libswift_StringProcessing.dylib` | `libswift_StringProcessing` | N | N | N | 0/373 (0%) | 134/30 | N | 48/0 | 1 | 1389 | 5.665 |
| 134 | `/usr/lib/swift/libswiftSystem.dylib` | `libswiftSystem` | N | N | N | 0/838 (0%) | 108/16 | N | 38/0 | 1 | 1109 | 4.686 |
| 135 | `/System/Library/PrivateFrameworks/ArgumentParserInternal.framework/Versions/A/ArgumentParserInternal` | `ArgumentParserInternal` | N | N | N | 0/707 (0%) | 121/2 | N | 65/0 | 1 | 1865 | 3.565 |
| 136 | `/System/Library/PrivateFrameworks/CoreThemeDefinition.framework/Versions/A/CoreThemeDefinition` | `CoreThemeDefinition` | N | N | N | 0/493 (0%) | 28/3 | N | 6/0 | 1 | 215 | 2.785 |
| 137 | `/usr/lib/swift/libswiftSpatial.dylib` | `libswiftSpatial` | N | N | N | 0/2028 (0%) | 100/83 | Y | 1/0 | 1 | 73 | 12.261 |
| 138 | `/usr/lib/swift/libswiftSynchronization.dylib` | `libswiftSynchronization` | N | N | N | 0/228 (0%) | 126/3 | Y | 2/0 | 1 | 101 | 7.487 |
| 139 | `/usr/lib/libTLE.dylib` | `libTLE` | N | N | N | 0/54 (0%) | 92/0 | Y | 0/0 | 1 | 55 | 7.044 |
| 140 | `/System/Library/PrivateFrameworks/SignpostMetrics.framework/Versions/A/SignpostMetrics` | `SignpostMetrics` | N | N | N | 0/3 (0%) | 89/0 | Y | 0/0 | 1 | 55 | 6.814 |
| 141 | `/usr/lib/swift/libswiftCoreMIDI.dylib` | `libswiftCoreMIDI` | N | N | N | 0/289 (0%) | 57/28 | Y | 1/0 | 1 | 73 | 6.015 |
| 142 | `/System/Library/Frameworks/Symbols.framework/Versions/A/Symbols` | `Symbols` | N | N | N | 0/711 (0%) | 69/0 | Y | 0/0 | 1 | 55 | 5.029 |
| 143 | `/System/Library/PrivateFrameworks/UniversalAccess.framework/Versions/A/Libraries/libUAPreferences.dylib` | `libUAPreferences` | N | N | N | 0/359 (0%) | 57/0 | Y | 0/0 | 1 | 55 | 4.42 |
| 144 | `/usr/lib/libamsupport.dylib` | `libamsupport` | N | N | N | 0/510 (0%) | 55/0 | Y | 0/0 | 1 | 55 | 4.211 |
| 145 | `/usr/lib/libScreenReader.dylib` | `libScreenReader` | N | N | N | 0/57 (0%) | 57/0 | Y | 0/0 | 1 | 55 | 4.205 |
| 146 | `/System/Library/Frameworks/AppIntentsTypeSupport.framework/Versions/A/AppIntentsTypeSupport` | `AppIntentsTypeSupport` | N | N | N | 0/483 (0%) | 38/0 | Y | 0/0 | 1 | 55 | 2.838 |
| 147 | `/System/Library/PrivateFrameworks/OAHSoftwareUpdate.framework/Versions/A/OAHSoftwareUpdate` | `OAHSoftwareUpdate` | N | N | N | 0/41 (0%) | 46/1 | Y | 2/0 | 1 | 87 | 2.782 |
| 148 | `/usr/lib/libmis.dylib` | `libmis` | N | N | N | 0/630 (0%) | 50/1 | Y | 14/0 | 1 | 185 | 2.108 |
| 149 | `/System/Library/PrivateFrameworks/MetricMeasurement.framework/Versions/A/MetricMeasurement` | `MetricMeasurement` | N | N | N | 0/142 (0%) | 55/2 | Y | 31/0 | 1 | 773 | 1.102 |
| 150 | `/usr/lib/swift/libswiftDistributed.dylib` | `libswiftDistributed` | N | N | N | 0/274 (0%) | 2/0 | Y | 0/0 | 1 | 55 | 0.159 |
| 151 | `/usr/lib/libchannel.dylib` | `libchannel` | N | N | N | 0/32 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.078 |
| 152 | `/usr/lib/libAudioStatistics.dylib` | `libAudioStatistics` | N | N | N | 0/34 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.077 |
| 153 | `/System/Library/SubFrameworks/RealityCoreDeformation.framework/Versions/A/RealityCoreDeformation` | `RealityCoreDeformation` | N | N | N | 0/263 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.075 |
| 154 | `/System/Library/SubFrameworks/RealityCoreTextureProcessing.framework/Versions/A/RealityCoreTextureProcessing` | `RealityCoreTextureProcessing` | N | N | N | 0/94 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.075 |
| 155 | `/usr/lib/libAudioDSPCore.dylib` | `libAudioDSPCore` | N | N | N | 0/392 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.075 |
| 156 | `/usr/lib/swift/libswiftCoreMediaIO.dylib` | `libswiftCoreMediaIO` | N | N | N | 0/40 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.075 |
| 157 | `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vImage.framework/Versions/A/vImage` | `vImage` | N | N | N | 0/782 (0%) | 1/0 | Y | 0/0 | 1 | 55 | 0.073 |
| 158 | `/System/Library/Frameworks/DeveloperToolsSupport.framework/Versions/A/DeveloperToolsSupport` | `DeveloperToolsSupport` | N | N | N | 0/460 (0%) | 82/3 | N | 5/0 | 2 | 185 | 6.204 |
| 159 | `/System/Library/PrivateFrameworks/OSAnalytics.framework/Versions/A/OSAnalytics` | `OSAnalytics` | N | N | N | 0/385 (0%) | 49/3 | N | 4/0 | 2 | 107 | 5.046 |
| 160 | `/System/Library/Frameworks/CryptoKit.framework/Versions/A/CryptoKit` | `CryptoKit` | N | N | N | 0/1893 (0%) | 128/17 | N | 35/0 | 2 | 1025 | 4.297 |
| 161 | `/System/Library/Frameworks/Combine.framework/Versions/A/Combine` | `Combine` | N | N | N | 0/2023 (0%) | 181/28 | N | 186/0 | 2 | 5253 | 2.879 |
| 162 | `/usr/lib/swift/libswiftRegexBuilder.dylib` | `libswiftRegexBuilder` | N | N | N | 0/207 (0%) | 67/10 | N | 42/0 | 2 | 1221 | 2.223 |
| 163 | `/System/Library/PrivateFrameworks/PreviewsServices.framework/Versions/A/PreviewsServices` | `PreviewsServices` | N | N | N | 0/145 (0%) | 55/4 | N | 54/0 | 2 | 1561 | 1.381 |
| 164 | `/System/Library/PrivateFrameworks/TextureIO.framework/Versions/A/TextureIO` | `TextureIO` | N | N | N | 0/64 (0%) | 1/1 | N | 0/0 | 2 | 55 | 0.383 |
| 165 | `/System/Library/Frameworks/SwiftData.framework/Versions/A/SwiftData` | `SwiftData` | N | N | N | 0/1863 (0%) | 3/1 | N | 48/0 | 2 | 1389 | 0.133 |
| 166 | `/System/Library/Frameworks/LightweightCodeRequirements.framework/Versions/A/LightweightCodeRequirements` | `LightweightCodeRequirements` | N | N | N | 0/692 (0%) | 92/0 | Y | 0/0 | 2 | 55 | 5.5 |
| 167 | `/System/Library/PrivateFrameworks/BoardServices.framework/Versions/A/BoardServices` | `BoardServices` | N | N | N | 0/351 (0%) | 92/0 | Y | 0/0 | 2 | 55 | 5.446 |
| 168 | `/System/Library/Frameworks/StateReporting.framework/Versions/A/StateReporting` | `StateReporting` | N | N | N | 0/132 (0%) | 89/0 | Y | 0/0 | 2 | 55 | 5.269 |
| 169 | `/System/Library/Frameworks/DataDetection.framework/Versions/A/DataDetection` | `DataDetection` | N | N | N | 0/449 (0%) | 69/0 | Y | 0/0 | 2 | 55 | 4.166 |
| 170 | `/System/Library/Frameworks/MetalPerformanceShadersGraph.framework/Versions/A/MetalPerformanceShadersGraph` | `MetalPerformanceShadersGraph` | N | N | N | 0/464 (0%) | 60/0 | Y | 0/0 | 2 | 55 | 3.552 |
| 171 | `/usr/lib/libUniversalAccess.dylib` | `libUniversalAccess` | N | N | N | 0/27 (0%) | 57/0 | Y | 0/0 | 2 | 55 | 3.342 |
| 172 | `/usr/lib/libFDR.dylib` | `libFDR` | N | N | N | 0/303 (0%) | 55/0 | Y | 0/0 | 2 | 55 | 3.288 |
| 173 | `/System/Library/PrivateFrameworks/InstalledContentLibrary.framework/Versions/A/InstalledContentLibrary` | `InstalledContentLibrary` | N | N | N | 0/291 (0%) | 48/0 | Y | 0/0 | 2 | 55 | 2.87 |
| 174 | `/System/Library/PrivateFrameworks/TextInput.framework/Versions/A/TextInput` | `TextInput` | N | N | N | 0/1084 (0%) | 52/1 | Y | 1/0 | 2 | 77 | 2.702 |
| 175 | `/System/Library/Frameworks/RelevanceKit.framework/Versions/A/RelevanceKit` | `RelevanceKit` | N | N | N | 0/322 (0%) | 38/0 | Y | 0/0 | 2 | 55 | 2.25 |
| 176 | `/System/Library/PrivateFrameworks/FeedbackService.framework/Versions/A/FeedbackService` | `FeedbackService` | N | N | N | 0/1608 (0%) | 38/0 | Y | 0/0 | 2 | 55 | 2.25 |
| 177 | `/System/Library/Frameworks/ScreenCaptureKit.framework/Versions/A/ScreenCaptureKit` | `ScreenCaptureKit` | N | N | N | 0/209 (0%) | 38/0 | Y | 0/0 | 2 | 55 | 2.186 |
| 178 | `/System/Library/Frameworks/PHASE.framework/Versions/A/PHASE` | `PHASE` | N | N | N | 0/230 (0%) | 1/0 | Y | 0/0 | 2 | 55 | 0.059 |
| 179 | `/usr/lib/swift/libswiftDispatch.dylib` | `libswiftDispatch` | Y | Y | N | 634/743 (85%) | 179/134 | N | 7/0 | 3 | 214 | 13.179 |
| 180 | `/usr/lib/swift/libswiftCoreFoundation.dylib` | `libswiftCoreFoundation` | Y | Y | N | 8/153 (5%) | 178/133 | N | 9/0 | 3 | 270 | 11.673 |
| 181 | `/usr/lib/swift/libswiftXPC.dylib` | `libswiftXPC` | Y | Y | N | 26/608 (4%) | 178/133 | N | 10/0 | 3 | 298 | 11.111 |
| 182 | `/usr/lib/swift/libswiftAccelerate.dylib` | `libswiftAccelerate` | Y | Y | N | 1169/4059 (29%) | 105/72 | N | 4/0 | 3 | 130 | 10.121 |
| 183 | `/usr/lib/swift/libswiftos.dylib` | `libswiftos` | Y | Y | N | 49/748 (7%) | 169/123 | N | 22/0 | 3 | 634 | 7.249 |
| 184 | `/System/Library/PrivateFrameworks/RemoteServiceDiscovery.framework/Versions/A/RemoteServiceDiscovery` | `RemoteServiceDiscovery` | N | N | N | 0/167 (0%) | 55/2 | N | 4/0 | 3 | 85 | 4.908 |
| 185 | `/usr/lib/swift/libswiftAppleArchive.dylib` | `libswiftAppleArchive` | N | N | N | 0/911 (0%) | 101/17 | N | 17/0 | 3 | 521 | 4.162 |
| 186 | `/System/Library/PrivateFrameworks/IconFoundation.framework/Versions/A/IconFoundation` | `IconFoundation` | N | N | N | 0/396 (0%) | 51/1 | N | 3/0 | 3 | 141 | 3.549 |
| 187 | `/System/Library/Frameworks/CoreTransferable.framework/Versions/A/CoreTransferable` | `CoreTransferable` | N | N | N | 0/255 (0%) | 69/2 | N | 13/0 | 3 | 409 | 2.941 |
| 188 | `/usr/lib/swift/libswiftCoreGraphics.dylib` | `libswiftCoreGraphics` | Y | Y | N | 391/5656 (7%) | 85/17 | N | 0/0 | 3 | 268 | 0.754 |
| 189 | `/usr/lib/swift/libswiftCoreMedia.dylib` | `libswiftCoreMedia` | Y | Y | N | 55/9086 (1%) | 57/1 | N | 0/0 | 3 | 268 | 0.429 |
| 190 | `/usr/lib/libtailspin.dylib` | `libtailspin` | N | N | N | 0/220 (0%) | 4/1 | N | 7/0 | 3 | 115 | 0.336 |
| 191 | `/System/Library/Frameworks/ExtensionFoundation.framework/Versions/A/ExtensionFoundation` | `ExtensionFoundation` | N | N | N | 0/1737 (0%) | 92/0 | Y | 0/0 | 3 | 55 | 4.439 |
| 192 | `/System/Library/Frameworks/MetricKit.framework/Versions/A/MetricKit` | `MetricKit` | N | N | N | 0/1440 (0%) | 89/0 | Y | 0/0 | 3 | 55 | 4.329 |
| 193 | `/System/Library/Frameworks/MLCompute.framework/Versions/A/MLCompute` | `MLCompute` | N | N | N | 0/519 (0%) | 60/0 | Y | 0/0 | 3 | 55 | 2.918 |
| 194 | `/System/Library/Frameworks/TabularData.framework/Versions/A/TabularData` | `TabularData` | N | N | N | 0/1560 (0%) | 91/1 | Y | 5/0 | 3 | 185 | 2.486 |
| 195 | `/System/Library/PrivateFrameworks/PromptKit.framework/Versions/A/PromptKit` | `PromptKit` | N | N | N | 0/9324 (0%) | 38/1 | Y | 0/0 | 3 | 55 | 1.888 |
| 196 | `/usr/lib/swift/libswiftCoreAudio.dylib` | `libswiftCoreAudio` | Y | Y | N | 33/781 (4%) | 85/65 | Y | 0/0 | 3 | 182 | 1.4 |
| 197 | `/usr/lib/swift/libswiftCoreLocation.dylib` | `libswiftCoreLocation` | Y | Y | N | 6/393 (2%) | 53/24 | Y | 0/0 | 3 | 136 | 0.885 |
| 198 | `/usr/lib/swift/libswiftAVFoundation.dylib` | `libswiftAVFoundation` | Y | Y | N | 42/1622 (3%) | 57/28 | Y | 0/0 | 3 | 256 | 0.68 |
| 199 | `/System/Library/Frameworks/_SwiftData_CoreData.framework/Versions/A/_SwiftData_CoreData` | `_SwiftData_CoreData` | N | N | N | 0/6 (0%) | 2/0 | Y | 0/0 | 3 | 55 | 0.099 |
| 200 | `/System/Library/SubFrameworks/ShaderGraph.framework/Versions/A/ShaderGraph` | `ShaderGraph` | N | N | N | 0/6793 (0%) | 1/0 | Y | 0/0 | 3 | 55 | 0.049 |
| 201 | `/System/Library/PrivateFrameworks/GameServices.framework/Versions/A/GameServices` | `GameServices` | N | N | N | 0/4851 (0%) | 2/2 | Y | 174/0 | 3 | 4917 | 0.031 |
| 202 | `/System/Library/PrivateFrameworks/RunningBoardServices.framework/Versions/A/RunningBoardServices` | `RunningBoardServices` | N | N | N | 0/381 (0%) | 92/2 | N | 4/0 | 4 | 173 | 4.777 |
| 203 | `/System/Library/PrivateFrameworks/CoreRE.framework/Versions/A/CoreRE` | `CoreRE` | N | N | N | 0/9921 (0%) | 1/1 | N | 111/0 | 4 | 1155 | 0.059 |
| 204 | `/System/Library/PrivateFrameworks/AXCoreUtilities.framework/Versions/A/AXCoreUtilities` | `AXCoreUtilities` | N | N | N | 0/3950 (0%) | 89/0 | Y | 0/0 | 4 | 55 | 3.724 |
| 205 | `/System/Library/PrivateFrameworks/MetricKitSource.framework/Versions/A/MetricKitSource` | `MetricKitSource` | N | N | N | 0/58 (0%) | 89/1 | Y | 1/0 | 4 | 77 | 3.122 |
| 206 | `/usr/lib/swift/libswiftMLCompute.dylib` | `libswiftMLCompute` | N | N | N | 0/114 (0%) | 60/12 | Y | 1/0 | 4 | 73 | 2.58 |
| 207 | `/System/Library/Frameworks/FileProvider.framework/Versions/A/FileProvider` | `FileProvider` | N | N | N | 0/1036 (0%) | 52/0 | Y | 0/0 | 4 | 55 | 2.132 |
| 208 | `/System/Library/PrivateFrameworks/MobileInstallation.framework/Versions/A/MobileInstallation` | `MobileInstallation` | N | N | N | 0/342 (0%) | 48/1 | Y | 1/0 | 4 | 77 | 1.681 |
| 209 | `/System/Library/Frameworks/FSKit.framework/Versions/A/FSKit` | `FSKit` | N | N | N | 0/337 (0%) | 38/0 | Y | 0/0 | 4 | 55 | 1.558 |
| 210 | `/System/Library/PrivateFrameworks/GenerativeFunctionsFoundation.framework/Versions/A/GenerativeFunctionsFoundation` | `GenerativeFunctionsFoundation` | N | N | N | 0/11395 (0%) | 38/2 | Y | 14/0 | 4 | 437 | 0.597 |
| 211 | `/System/Library/SubFrameworks/RealityCoreRenderer.framework/Versions/A/RealityCoreRenderer` | `RealityCoreRenderer` | N | N | N | 0/1396 (0%) | 1/0 | Y | 0/0 | 4 | 55 | 0.041 |
| 212 | `/System/Library/Frameworks/GroupActivities.framework/Versions/A/GroupActivities` | `GroupActivities` | N | N | N | 0/6209 (0%) | 1/0 | Y | 0/0 | 4 | 55 | 0.04 |
| 213 | `/System/Library/Frameworks/Accessibility.framework/Versions/A/Accessibility` | `Accessibility` | Y | N | N | 0/492 (0%) | 84/1 | N | 1/0 | 5 | 77 | 5.758 |
| 214 | `/System/Library/Frameworks/CoreML.framework/Versions/A/CoreML` | `CoreML` | N | N | N | 0/1601 (0%) | 60/2 | N | 6/0 | 5 | 237 | 2.327 |
| 215 | `/System/Library/Frameworks/RealityFoundation.framework/Versions/A/RealityFoundation` | `RealityFoundation` | N | N | N | 0/28049 (0%) | 1/1 | N | 18/0 | 5 | 549 | 0.075 |
| 216 | `/System/Library/PrivateFrameworks/FrontBoardServices.framework/Versions/A/FrontBoardServices` | `FrontBoardServices` | N | N | N | 0/1569 (0%) | 82/1 | Y | 0/0 | 5 | 55 | 2.94 |
| 217 | `/System/Library/PrivateFrameworks/UniversalAccess.framework/Versions/A/Frameworks/UniversalAccessCore.framework/Versions/A/UniversalAccessCore` | `UniversalAccessCore` | N | N | N | 0/966 (0%) | 57/0 | Y | 0/0 | 5 | 55 | 2.056 |
| 218 | `/System/Library/PrivateFrameworks/InstallCoordination.framework/Versions/A/InstallCoordination` | `InstallCoordination` | N | N | N | 0/250 (0%) | 48/1 | Y | 1/0 | 5 | 77 | 1.461 |
| 219 | `/System/Library/PrivateFrameworks/GenerativeFunctions.framework/Versions/A/GenerativeFunctions` | `GenerativeFunctions` | N | N | N | 0/507 (0%) | 38/1 | Y | 0/0 | 5 | 55 | 1.388 |
| 220 | `/System/Library/Frameworks/QuickLookThumbnailing.framework/Versions/A/QuickLookThumbnailing` | `QuickLookThumbnailing` | N | N | N | 0/283 (0%) | 38/0 | Y | 0/0 | 5 | 55 | 1.354 |
| 221 | `/System/Library/Frameworks/CoreSpotlight.framework/Versions/A/CoreSpotlight` | `CoreSpotlight` | N | N | N | 0/2536 (0%) | 52/1 | Y | 5/0 | 5 | 205 | 0.969 |
| 222 | `/System/Library/PrivateFrameworks/VectorSearch.framework/Versions/A/VectorSearch` | `VectorSearch` | N | N | N | 0/738 (0%) | 49/1 | Y | 15/0 | 5 | 465 | 0.607 |
| 223 | `/System/Library/PrivateFrameworks/AXRuntime.framework/Versions/A/AXRuntime` | `AXRuntime` | N | N | N | 0/731 (0%) | 58/1 | Y | 93/0 | 5 | 975 | 0.504 |
| 224 | `/System/Library/PrivateFrameworks/ModelCatalog.framework/Versions/A/ModelCatalog` | `ModelCatalog` | N | N | N | 0/19417 (0%) | 38/2 | Y | 57/0 | 5 | 1641 | 0.264 |
| 225 | `/System/Library/PrivateFrameworks/UniversalAccess.framework/Versions/A/UniversalAccess` | `UniversalAccess` | N | N | N | 0/1038 (0%) | 57/1 | N | 1/0 | 6 | 55 | 4.07 |
| 226 | `/System/Library/Frameworks/NaturalLanguage.framework/Versions/A/NaturalLanguage` | `NaturalLanguage` | N | N | N | 0/333 (0%) | 60/3 | N | 5/0 | 6 | 161 | 2.518 |
| 227 | `/System/Library/PrivateFrameworks/AccessibilityPlatformTranslation.framework/Versions/A/AccessibilityPlatformTranslation` | `AccessibilityPlatformTranslation` | N | N | N | 0/49 (0%) | 5/1 | N | 2/0 | 6 | 109 | 0.278 |
| 228 | `/System/Library/Frameworks/SwiftUICore.framework/Versions/A/SwiftUICore` | `SwiftUICore` | N | N | N | 0/46428 (0%) | 69/0 | Y | 0/0 | 6 | 55 | 2.198 |
| 229 | `/System/Library/PrivateFrameworks/GenerativeModelsFoundation.framework/Versions/A/GenerativeModelsFoundation` | `GenerativeModelsFoundation` | N | N | N | 0/10959 (0%) | 38/1 | Y | 0/0 | 6 | 55 | 1.214 |
| 230 | `/System/Library/Frameworks/Intents.framework/Versions/A/Intents` | `Intents` | N | N | N | 0/5644 (0%) | 38/0 | Y | 0/0 | 6 | 55 | 1.198 |
| 231 | `/System/Library/SubFrameworks/ARKitCore.framework/Versions/A/ARKitCore` | `ARKitCore` | N | N | N | 0/1536 (0%) | 1/0 | Y | 0/0 | 6 | 55 | 0.032 |
| 232 | `/System/Library/SubFrameworks/RealityFoundationCloth.framework/Versions/A/RealityFoundationCloth` | `RealityFoundationCloth` | N | N | N | 0/1021 (0%) | 1/0 | Y | 0/0 | 6 | 55 | 0.031 |
| 233 | `/System/Library/PrivateFrameworks/GameServicesCore.framework/Versions/A/GameServicesCore` | `GameServicesCore` | N | N | N | 0/3325 (0%) | 2/1 | Y | 41/0 | 6 | 1193 | 0.027 |
| 234 | `/usr/lib/swift/libswiftNaturalLanguage.dylib` | `libswiftNaturalLanguage` | Y | Y | N | 15/29 (52%) | 60/13 | N | 3/0 | 7 | 102 | 2.674 |
| 235 | `/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI` | `SwiftUI` | N | N | N | 0/67573 (0%) | 69/32 | N | 1894/0 | 7 | 53077 | 0.206 |
| 236 | `/System/Library/PrivateFrameworks/AccessibilityUtilities.framework/Versions/A/AccessibilityUtilities` | `AccessibilityUtilities` | N | N | N | 0/9914 (0%) | 52/1 | Y | 0/0 | 7 | 55 | 1.477 |
| 237 | `/System/Library/PrivateFrameworks/TokenGenerationCore.framework/Versions/A/TokenGenerationCore` | `TokenGenerationCore` | N | N | N | 0/8312 (0%) | 38/1 | Y | 13/0 | 7 | 409 | 0.399 |
| 238 | `/System/Library/Frameworks/ARKit.framework/Versions/A/ARKit` | `ARKit` | N | N | N | 0/1539 (0%) | 1/0 | Y | 0/0 | 7 | 55 | 0.028 |
| 239 | `/System/Library/Frameworks/TipKit.framework/Versions/A/TipKit` | `TipKit` | N | N | N | 0/725 (0%) | 35/1 | N | 29/0 | 8 | 857 | 0.536 |
| 240 | `/System/Library/Frameworks/RealityKit.framework/Versions/A/RealityKit` | `RealityKit` | N | N | N | 0/38460 (0%) | 1/1 | N | 0/0 | 8 | 55 | 0.17 |
| 241 | `/System/Library/PrivateFrameworks/PreviewsServicesUI.framework/Versions/A/PreviewsServicesUI` | `PreviewsServicesUI` | N | N | N | 0/318 (0%) | 3/2 | N | 21/0 | 8 | 633 | 0.067 |
| 242 | `/System/Library/Frameworks/ExtensionKit.framework/Versions/A/ExtensionKit` | `ExtensionKit` | N | N | N | 0/2202 (0%) | 38/0 | Y | 0/0 | 8 | 55 | 0.977 |
| 243 | `/System/Library/PrivateFrameworks/TokenGeneration.framework/Versions/A/TokenGeneration` | `TokenGeneration` | N | N | N | 0/10693 (0%) | 38/3 | Y | 24/0 | 8 | 717 | 0.291 |
| 244 | `/System/Library/Frameworks/_WebKit_SwiftUI.framework/Versions/A/_WebKit_SwiftUI` | `_WebKit_SwiftUI` | N | N | N | 0/95 (0%) | 12/1 | Y | 10/0 | 8 | 325 | 0.132 |
| 245 | `/System/Library/PrivateFrameworks/GenerativeModels.framework/Versions/A/GenerativeModels` | `GenerativeModels` | N | N | N | 0/23576 (0%) | 38/2 | Y | 36/0 | 9 | 1053 | 0.217 |
| 246 | `/System/Library/Frameworks/AppIntents.framework/Versions/A/AppIntents` | `AppIntents` | N | N | N | 0/16780 (0%) | 38/0 | Y | 0/0 | 10 | 55 | 0.819 |
| 247 | `/System/Library/Frameworks/_AppIntents_AppKit.framework/Versions/A/_AppIntents_AppKit` | `_AppIntents_AppKit` | N | N | N | 0/124 (0%) | 38/0 | Y | 0/0 | 11 | 55 | 0.759 |
| 248 | `/System/Library/Frameworks/QuickLookUI.framework/Versions/A/QuickLookUI` | `QuickLookUI` | N | N | N | 328/931 (35%) | 38/2 | N | 4/0 | 12 | 173 | 0.98 |
| 249 | `/usr/lib/swift/libswiftQuickLookUI.dylib` | `libswiftQuickLookUI` | N | N | N | 0/8 (0%) | 38/23 | Y | 1/0 | 13 | 73 | 1.021 |
| 250 | `/System/Library/Frameworks/_QuickLook_SwiftUI.framework/Versions/A/_QuickLook_SwiftUI` | `_QuickLook_SwiftUI` | N | N | N | 0/4 (0%) | 38/1 | N | 0/0 | 14 | 55 | 1.456 |
| 251 | `/System/Library/PrivateFrameworks/Feedback.framework/Versions/A/Feedback` | `Feedback` | N | N | N | 0/2724 (0%) | 38/1 | N | 18/0 | 15 | 549 | 0.418 |
| 252 | `/Library/Developer/PrivateFrameworks/CoreDevice.framework/Versions/A/CoreDevice` | `CoreDevice` | N | N | N | 0/0 (0%) | 55/7 | N | 469/0 | 0 | 13159 | 2.04 |
| 253 | `/Library/Developer/PrivateFrameworks/DVTDownloads.framework/Versions/A/DVTDownloads` | `DVTDownloads` | N | N | N | 0/0 (0%) | 16/2 | N | 113/0 | 0 | 3191 | 1.31 |
| 254 | `/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator` | `CoreSimulator` | Y | Y | N | 53/183 (29%) | 24/8 | N | 14/12 | 0 | 520 | 0.902 |
| 255 | `/Library/Developer/PrivateFrameworks/CoreDeviceUtilities.framework/Versions/A/CoreDeviceUtilities` | `CoreDeviceUtilities` | N | N | N | 0/0 (0%) | 3/1 | N | 8/0 | 0 | 269 | 0.854 |
| 256 | `/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/Frameworks/CoreSimulatorUtilities.framework/Versions/A/CoreSimulatorUtilities` | `CoreSimulatorUtilities` | N | N | N | 0/0 (0%) | 5/1 | Y | 0/0 | 0 | 55 | 1.335 |

---

## 5. Non-Gap / Satisfied System Dependencies (143 Libraries)

Libraries present and installed in Darling where 100% of Xcode's imported symbols are non-stub implementations:

| Dependency | `darling/src` Dir | `additions` | Impl / Decl (%) | Xcode Refs (T/D) | Xcode Syms Impl |
|---|---|---:|---:|---:|---:|
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libBLAS.dylib` | `src/frameworks/Accelerate/vecLib/BLAS` | No | 0/1464 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libBNNS.dylib` | `src/frameworks/Accelerate/vecLib/BNNS` | No | 0/392 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libLAPACK.dylib` | `src/frameworks/Accelerate/vecLib/LAPACK` | No | 0/10014 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libLinearAlgebra.dylib` | `src/frameworks/Accelerate/vecLib/LinearAlgebra` | No | 0/42 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libQuadrature.dylib` | `src/frameworks/Accelerate/vecLib/Quadrature` | No | 0/1 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libSparse.dylib` | `src/frameworks/Accelerate/vecLib/Sparse` | No | 0/462 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libSparseBLAS.dylib` | `src/frameworks/Accelerate/vecLib/SparseBLAS` | No | 0/131 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libvDSP.dylib` | `src/frameworks/Accelerate/vecLib/vDSP` | No | 0/469 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/libvMisc.dylib` | `src/frameworks/Accelerate/vecLib/vMisc` | No | 0/594 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accelerate.framework/Versions/A/Frameworks/vecLib.framework/Versions/A/vecLib` | `src/frameworks/Accelerate/vecLib` | No | 0/13569 (0.0%) | 108/0 | 0/0 |
| `/System/Library/Frameworks/Accounts.framework/Versions/A/Accounts` | `src/frameworks/Accounts` | No | 0/531 (0.0%) | 52/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/ATS.framework/Versions/A/ATS` | `src/frameworks/ApplicationServices/ATS` | No | 32/414 (7.7%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/ColorSyncLegacy.framework/Versions/A/ColorSyncLegacy` | `src/frameworks/ApplicationServices/ColorSyncLegacy` | No | 0/126 (0.0%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/HIServices.framework/Versions/A/HIServices` | `src/frameworks/ApplicationServices/HIServices` | Yes | 23/627 (3.7%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/LangAnalysis.framework/Versions/A/LangAnalysis` | `src/frameworks/ApplicationServices/LangAnalysis` | No | 0/90 (0.0%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/PrintCore.framework/Versions/A/PrintCore` | `src/frameworks/ApplicationServices/PrintCore` | No | 0/423 (0.0%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/QD.framework/Versions/A/QD` | `src/frameworks/ApplicationServices/QD` | No | 0/324 (0.0%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/SpeechSynthesis.framework/Versions/A/SpeechSynthesis` | `src/frameworks/ApplicationServices/SpeechSynthesis` | No | 0/260 (0.0%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/CommonPanels.framework/Versions/A/CommonPanels` | `src/frameworks/Carbon/CommonPanels` | No | 0/43 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/HIToolbox` | `src/frameworks/Carbon/HIToolbox` | Yes | 54/1201 (4.5%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/Help.framework/Versions/A/Help` | `src/frameworks/Carbon/Help` | No | 0/23 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/ImageCapture.framework/Versions/A/ImageCapture` | `src/frameworks/Carbon/ImageCapture` | No | 0/58 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/Ink.framework/Versions/A/Ink` | `src/frameworks/Carbon/Ink` | No | 0/22 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/OpenScripting.framework/Versions/A/OpenScripting` | `src/frameworks/Carbon/OpenScripting` | No | 0/127 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/Print.framework/Versions/A/Print` | `src/frameworks/Carbon/Print` | No | 0/0 (100.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/SecurityHI.framework/Versions/A/SecurityHI` | `src/frameworks/Carbon/SecurityHI` | No | 0/26 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/SpeechRecognition.framework/Versions/A/SpeechRecognition` | `src/frameworks/Carbon/SpeechRecognition` | No | 0/95 (0.0%) | 76/0 | 0/0 |
| `/System/Library/Frameworks/CloudKit.framework/Versions/A/CloudKit` | `src/frameworks/CloudKit` | Yes | 2/4503 (0.0%) | 1/0 | 0/0 |
| `/System/Library/Frameworks/ColorSync.framework/Versions/A/ColorSync` | `src/frameworks/ColorSync` | No | 8/553 (1.5%) | 111/0 | 0/0 |
| `/System/Library/Frameworks/Contacts.framework/Versions/A/Contacts` | `src/frameworks/Contacts` | No | 30/2298 (1.3%) | 52/0 | 0/0 |
| `/System/Library/Frameworks/CoreAudio.framework/Versions/A/CoreAudio` | `src/CoreAudio/CoreAudio` | No | 24/633 (3.8%) | 85/0 | 0/0 |
| `/System/Library/Frameworks/CoreBluetooth.framework/Versions/A/CoreBluetooth` | `src/frameworks/CoreBluetooth` | No | 9/832 (1.1%) | 52/0 | 0/0 |
| `/System/Library/Frameworks/CoreMIDI.framework/Versions/A/CoreMIDI` | `src/frameworks/CoreMIDI` | No | 7/248 (2.8%) | 57/0 | 0/0 |
| `/System/Library/Frameworks/CoreMediaIO.framework/Versions/A/CoreMediaIO` | `src/frameworks/CoreMediaIO` | No | 0/380 (0.0%) | 1/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/AE.framework/Versions/A/AE` | `src/frameworks/CoreServices/src/AE` | Yes | 32/248 (12.9%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/CarbonCore.framework/Versions/A/CarbonCore` | `src/frameworks/CoreServices/src/CarbonCore` | Yes | 262/1950 (13.4%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/DictionaryServices.framework/Versions/A/DictionaryServices` | `src/frameworks/CoreServices/src/DictionaryServices` | No | 0/141 (0.0%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/FSEvents.framework/Versions/A/FSEvents` | `src/frameworks/CoreServices/src/FSEvents` | No | 12/22 (54.5%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/LaunchServices.framework/Versions/A/LaunchServices` | `src/frameworks/CoreServices/src/LaunchServices` | No | 224/1289 (17.4%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/Metadata.framework/Versions/A/Metadata` | `src/frameworks/CoreServices/src/Metadata` | No | 192/1182 (16.2%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/OSServices.framework/Versions/A/OSServices` | `src/frameworks/CoreServices/src/OSServices` | No | 0/323 (0.0%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/SearchKit.framework/Versions/A/SearchKit` | `src/frameworks/CoreServices/src/SearchKit` | No | 9/101 (8.9%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/SharedFileList.framework/Versions/A/SharedFileList` | `src/frameworks/CoreServices/src/SharedFileList` | No | 1/173 (0.6%) | 153/0 | 0/0 |
| `/System/Library/Frameworks/CryptoTokenKit.framework/Versions/A/CryptoTokenKit` | `src/frameworks/CryptoTokenKit` | No | 0/227 (0.0%) | 208/0 | 0/0 |
| `/System/Library/Frameworks/DiskArbitration.framework/Versions/A/DiskArbitration` | `src/frameworks/DiskArbitration` | No | 57/125 (45.6%) | 85/2 | 5/5 |
| `/System/Library/Frameworks/ImageCaptureCore.framework/Versions/A/ImageCaptureCore` | `src/frameworks/ImageCaptureCore` | No | 1/117 (0.9%) | 36/0 | 0/0 |
| `/System/Library/Frameworks/LocalAuthentication.framework/Versions/A/LocalAuthentication` | `src/frameworks/LocalAuthentication` | No | 0/322 (0.0%) | 208/0 | 0/0 |
| `/System/Library/Frameworks/MediaAccessibility.framework/Versions/A/MediaAccessibility` | `src/frameworks/MediaAccessibility` | No | 0/357 (0.0%) | 89/0 | 0/0 |
| `/System/Library/Frameworks/MediaToolbox.framework/Versions/A/MediaToolbox` | `src/frameworks/MediaToolbox` | No | 0/7038 (0.0%) | 57/0 | 0/0 |
| `/System/Library/Frameworks/MetalKit.framework/Versions/A/MetalKit` | `src/external/metal` | No | 2/42 (4.8%) | 1/0 | 0/0 |
| `/System/Library/Frameworks/MetalPerformanceShaders.framework/Versions/A/MetalPerformanceShaders` | `src/external/metal` | No | 0/2038 (0.0%) | 60/0 | 0/0 |
| `/System/Library/Frameworks/ModelIO.framework/Versions/A/ModelIO` | `src/frameworks/ModelIO` | No | 0/203 (0.0%) | 28/0 | 0/0 |
| `/System/Library/Frameworks/OpenGL.framework/Versions/A/Libraries/libGL.dylib` | `src/native` | No | 1262/1278 (98.8%) | 140/0 | 0/0 |
| `/System/Library/Frameworks/OpenGL.framework/Versions/A/Libraries/libGLU.dylib` | `src/native` | No | 59/80 (73.8%) | 137/0 | 0/0 |
| `/System/Library/Frameworks/Quartz.framework/Versions/A/Frameworks/QuartzFilters.framework/Versions/A/QuartzFilters` | `src/frameworks/Quartz/QuartzFilters` | No | 149/473 (31.5%) | 36/0 | 0/0 |
| `/System/Library/PrivateFrameworks/AppleFSCompression.framework/Versions/A/AppleFSCompression` | `src/private-frameworks/AppleFSCompression` | No | 1/45 (2.2%) | 208/0 | 0/0 |
| `/System/Library/PrivateFrameworks/AppleSauce.framework/Versions/A/AppleSauce` | `src/private-frameworks/AppleSauce` | No | 19/19 (100.0%) | 110/0 | 0/0 |
| `/System/Library/PrivateFrameworks/CoreAnalytics.framework/Versions/A/CoreAnalytics` | `src/private-frameworks/CoreAnalytics` | No | 38/117 (32.5%) | 110/6 | 3/3 |
| `/System/Library/PrivateFrameworks/CoreSymbolication.framework/Versions/A/CoreSymbolication` | `src/private-frameworks/CoreSymbolication` | No | 1/424 (0.2%) | 93/0 | 0/0 |
| `/System/Library/PrivateFrameworks/FMDB.framework/Versions/A/FMDB` | `src/external/fmdb` | No | 56/56 (100.0%) | 153/0 | 0/0 |
| `/System/Library/PrivateFrameworks/Onyx2D.framework/Versions/A/Onyx2D` | `src/external/cocotron/Onyx2D` | No | 1308/1308 (100.0%) | 142/0 | 0/0 |
| `/System/Library/PrivateFrameworks/login.framework/Versions/A/login` | `src/private-frameworks/login` | No | 73/289 (25.3%) | 46/1 | 1/1 |
| `/usr/lib/libDiagnosticMessagesClient.dylib` | `src/libDiagnosticMessagesClient` | No | 0/12 (0.0%) | 208/0 | 0/0 |
| `/usr/lib/libarchive.2.dylib` | `src/external/libarchive/libarchive` | No | 408/427 (95.5%) | 94/1 | 21/21 |
| `/usr/lib/libbsm.0.dylib` | `src/external/bsm` | No | 158/180 (87.8%) | 208/1 | 1/1 |
| `/usr/lib/libbz2.1.0.dylib` | `src/external/bzip2` | No | 24/24 (100.0%) | 208/1 | 2/2 |
| `/usr/lib/libc++abi.dylib` | `src/external/libcxxabi` | No | 356/388 (91.8%) | 228/1 | 10/10 |
| `/usr/lib/libcharset.1.dylib` | `src/external/libiconv` | No | 2/2 (100.0%) | 156/0 | 0/0 |
| `/usr/lib/libcoretls.dylib` | `src/external/coretls` | No | 0/143 (0.0%) | 208/0 | 0/0 |
| `/usr/lib/libcoretls_cfhelpers.dylib` | `src/external/coretls` | No | 19/21 (90.5%) | 208/0 | 0/0 |
| `/usr/lib/libdtrace.dylib` | `src/external/dtrace` | No | 95/95 (100.0%) | 89/1 | 0/0 |
| `/usr/lib/libedit.3.dylib` | `src/external/libedit` | No | 150/150 (100.0%) | 94/2 | 19/19 |
| `/usr/lib/libenergytrace.dylib` | `src/external/energytrace` | No | 0/8 (0.0%) | 208/0 | 0/0 |
| `/usr/lib/libexslt.0.dylib` | `src/external/libxslt` | No | 17/17 (100.0%) | 47/1 | 1/1 |
| `/usr/lib/libform.5.4.dylib` | `src/external/ncurses/ncurses/form` | No | 97/100 (97.0%) | 5/1 | 0/0 |
| `/usr/lib/libiconv.2.dylib` | `src/external/libiconv` | No | 10/97 (10.3%) | 156/0 | 0/0 |
| `/usr/lib/libicucore.A.dylib` | `src/external/icu/icuSources` | No | 7788/8914 (87.4%) | 226/9 | 36/36 |
| `/usr/lib/liblzma.5.dylib` | `src/external/liblzma` | No | 98/107 (91.6%) | 110/0 | 0/0 |
| `/usr/lib/libncurses.5.4.dylib` | `src/external/ncurses/ncurses/ncurses` | No | 613/943 (65.0%) | 98/5 | 44/44 |
| `/usr/lib/libpam.2.dylib` | `src/external/openpam` | No | 53/56 (94.6%) | 208/0 | 0/0 |
| `/usr/lib/libpanel.5.4.dylib` | `src/external/ncurses/ncurses/panel` | No | 15/15 (100.0%) | 5/1 | 4/4 |
| `/usr/lib/libresolv.9.dylib` | `src/external/libresolv` | No | 145/155 (93.5%) | 231/1 | 3/3 |
| `/usr/lib/libsqlite3.dylib` | `src/external/sqlite` | No | 252/388 (65.0%) | 208/4 | 41/41 |
| `/usr/lib/libxar.1.dylib` | `src/external/xar` | Yes | 193/211 (91.5%) | 208/1 | 0/0 |
| `/usr/lib/libxml2.2.dylib` | `src/external/libxml2` | No | 1679/1683 (99.8%) | 208/7 | 105/105 |
| `/usr/lib/libxslt.1.dylib` | `src/external/libxslt` | No | 245/251 (97.6%) | 47/1 | 0/0 |
| `/usr/lib/libz.1.dylib` | `src/external/zlib` | No | 79/82 (96.3%) | 209/12 | 19/19 |
| `/usr/lib/native/libEGL.dylib` | `src/native` | No | 44/44 (100.0%) | 137/0 | 0/0 |
| `/usr/lib/native/libFreeType.dylib` | `src/native` | No | 220/220 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/native/libavcodec.dylib` | `src/CoreAudio` | No | 177/177 (100.0%) | 58/0 | 0/0 |
| `/usr/lib/native/libavformat.dylib` | `src/CoreAudio` | No | 155/155 (100.0%) | 58/0 | 0/0 |
| `/usr/lib/native/libavutil.dylib` | `src/CoreAudio` | No | 592/592 (100.0%) | 58/0 | 0/0 |
| `/usr/lib/native/libfontconfig.dylib` | `src/native` | No | 240/240 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/native/libgif.dylib` | `src/native` | No | 62/62 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/native/libjpeg.dylib` | `src/native` | No | 127/127 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/native/libpng.dylib` | `src/native` | No | 246/246 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/native/libpulse.dylib` | `src/CoreAudio` | No | 378/378 (100.0%) | 85/0 | 0/0 |
| `/usr/lib/native/libswresample.dylib` | `src/CoreAudio` | No | 25/25 (100.0%) | 58/0 | 0/0 |
| `/usr/lib/native/libtiff.dylib` | `src/native` | No | 193/193 (100.0%) | 142/0 | 0/0 |
| `/usr/lib/swift/libswiftCompression.dylib` | `src/external/swift` | No | 67/70 (95.7%) | 138/61 | 1/1 |
| `/usr/lib/swift/libswiftCoreImage.dylib` | `src/external/swift` | No | 1/1 (100.0%) | 100/83 | 1/1 |
| `/usr/lib/swift/libswiftIOKit.dylib` | `src/external/swift` | No | 53/53 (100.0%) | 178/133 | 1/1 |
| `/usr/lib/swift/libswiftIntents.dylib` | `src/external/swift` | No | 4/217 (1.8%) | 38/0 | 0/0 |
| `/usr/lib/swift/libswiftMetal.dylib` | `src/external/swift` | No | 41/177 (23.2%) | 119/88 | 1/1 |
| `/usr/lib/swift/libswiftMetalKit.dylib` | `src/external/swift` | No | 4/4 (100.0%) | 1/0 | 0/0 |
| `/usr/lib/swift/libswiftModelIO.dylib` | `src/external/swift` | No | 71/77 (92.2%) | 1/0 | 0/0 |
| `/usr/lib/swift/libswiftObjectiveC.dylib` | `src/external/swift` | No | 54/81 (66.7%) | 181/136 | 17/17 |
| `/usr/lib/swift/libswiftQuartzCore.dylib` | `src/external/swift` | No | 6/15 (40.0%) | 119/87 | 1/1 |
| `/usr/lib/swift/libswiftsimd.dylib` | `src/external/swift` | No | 1158/1610 (71.9%) | 119/88 | 1/1 |
| `/usr/lib/system/libcache.dylib` | `src/libcache` | No | 32/34 (94.1%) | 231/0 | 0/0 |
| `/usr/lib/system/libcommonCrypto.dylib` | `src/external/commoncrypto` | No | 232/247 (93.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libcompiler_rt.dylib` | `src/external/compiler-rt/lib/builtins` | No | 32/74 (43.2%) | 231/0 | 0/0 |
| `/usr/lib/system/libcopyfile.dylib` | `src/external/copyfile` | No | 11/11 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libcorecrypto.dylib` | `src/external/corecrypto` | Yes | 388/1140 (34.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libdispatch.dylib` | `src/external/libdispatch` | No | 365/410 (89.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libdyld.dylib` | `src/external/dyld` | No | 123/236 (52.1%) | 231/0 | 0/0 |
| `/usr/lib/system/libkeymgr.dylib` | `src/external/keymgr` | No | 9/11 (81.8%) | 231/0 | 0/0 |
| `/usr/lib/system/libkxld.dylib` | `src/external/xnu/libkern/kxld` | No | 13/13 (100.0%) | 208/0 | 0/0 |
| `/usr/lib/system/liblaunch.dylib` | `src/launchd/liblaunch` | No | 112/112 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libmacho.dylib` | `src/external/cctools/libmacho` | No | 89/90 (98.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libquarantine.dylib` | `src/quarantine` | No | 13/78 (16.7%) | 231/0 | 0/0 |
| `/usr/lib/system/libremovefile.dylib` | `src/external/removefile` | No | 13/14 (92.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_asl.dylib` | `src/external/syslog/libsystem_asl.tproj` | No | 219/219 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_blocks.dylib` | `src/external/libclosure` | No | 19/19 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_c.dylib` | `src/external/libc` | No | 1252/1310 (95.6%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_configuration.dylib` | `src/external/configd` | No | 36/36 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_coreservices.dylib` | `src/libsystem_coreservices` | No | 7/18 (38.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_coretls.dylib` | `src/external/coretls` | No | 300/300 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_darwin.dylib` | `src/external/libc/libdarwin` | No | 67/76 (88.2%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_dnssd.dylib` | `src/lib/system/dnssd` | No | 0/61 (0.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_duct.dylib` | `src/duct/src` | No | 17/17 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_info.dylib` | `src/external/Libinfo` | No | 427/431 (99.1%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_kernel.dylib` | `src/external/xnu/darling/src/libsystem_kernel` | No | 1242/1616 (76.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_m.dylib` | `src/libm` | No | 278/444 (62.6%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_malloc.dylib` | `src/external/libmalloc` | No | 83/118 (70.3%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_networkextension.dylib` | `src/networkextension` | No | 3/188 (1.6%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_notify.dylib` | `src/external/libnotify` | No | 23/23 (100.0%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_platform.dylib` | `src/external/libplatform` | No | 145/185 (78.4%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_pthread.dylib` | `src/external/libpthread/src` | No | 191/209 (91.4%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_sandbox.dylib` | `src/sandbox` | No | 37/173 (21.4%) | 231/0 | 0/0 |
| `/usr/lib/system/libsystem_trace.dylib` | `src/external/libtrace` | Yes | 116/204 (56.9%) | 231/0 | 0/0 |
| `/usr/lib/system/libunwind.dylib` | `src/external/libunwind` | No | 37/44 (84.1%) | 231/0 | 0/0 |
| `/usr/lib/system/libxpc.dylib` | `src/external/libxpc` | No | 505/804 (62.8%) | 231/0 | 0/0 |
