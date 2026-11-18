# Darling Framework & Symbol Gap Status Tracker (November 2026)

This document tracks the implementation and integration status of gaps identified in the Darling framework audit.

| Gap | Stub branch | Integrated | Verified in r-run | Notes |
|---|---|---|---|---|
| `/usr/lib/libobjc.A.dylib` | `feat/gap-libobjc-2026-11` | Yes | Yes | Claimed by c5 |
| `/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation` | `feat/gap-corefoundation-2026-11` | Yes | Yes | Claimed by c3 |
| `/System/Library/Frameworks/SystemConfiguration.framework/Versions/A/SystemConfiguration` | - | Yes | Yes | Claimed by c7 |
| `/System/Library/PrivateFrameworks/FeatureFlags.framework/Versions/A/FeatureFlags` | - | Yes | Yes | Claimed by c7 |
| `/usr/lib/swift/libswiftDarwin.dylib` | `feat/gap-libswiftdarwin-and-audit-deepen-2026-11` | Yes | No | Claimed by c8 |
| `/System/Library/Frameworks/SecurityFoundation.framework/Versions/A/SecurityFoundation` | `unassigned` | No | No | SecurityFoundation (Medium, ~50 LOC) |
| `/usr/lib/libSystem.B.dylib` | `unassigned` | No | No | libSystem (Hard, ~878 LOC) |
| `/System/Library/Frameworks/AVFoundation.framework/Versions/A/AVFoundation` | `unassigned` | No | No | AVFoundation (Medium, ~114 LOC) |
| `/usr/lib/swift/libswiftCore.dylib` | `unassigned` | No | No | libswiftCore (Hard, ~3010 LOC) |
| `/System/Library/Frameworks/OSLog.framework/Versions/A/OSLog` | `unassigned` | No | No | OSLog (Medium, ~109 LOC) |
| `/usr/lib/libAppleArchive.dylib` | `unassigned` | No | No | libAppleArchive (Medium, ~55 LOC) |
| `/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking` | `unassigned` | No | No | SoftLinking (Medium, ~55 LOC) |
| `/System/Library/PrivateFrameworks/AssertionServices.framework/Versions/A/AssertionServices` | `unassigned` | No | No | AssertionServices (Easy, ~28 LOC) |
| `/usr/lib/libcompression.dylib` | `unassigned` | No | No | libcompression (Medium, ~59 LOC) |
| `/System/Library/Frameworks/Security.framework/Versions/A/Security` | `unassigned` | No | No | Security (Medium, ~108 LOC) |
| `/System/Library/Frameworks/OpenGL.framework/Versions/A/OpenGL` | `unassigned` | No | No | OpenGL (Easy, ~48 LOC) |
| `/System/Library/Frameworks/UniformTypeIdentifiers.framework/Versions/A/UniformTypeIdentifiers` | `unassigned` | No | No | UniformTypeIdentifiers (Medium, ~50 LOC) |
| `/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface` | `unassigned` | No | No | IOSurface (Medium, ~50 LOC) |
| `/System/Library/PrivateFrameworks/StreamingZip.framework/Versions/A/StreamingZip` | `unassigned` | No | No | StreamingZip (Easy, ~28 LOC) |
| `/System/Library/PrivateFrameworks/SignpostSupport.framework/Versions/A/SignpostSupport` | `unassigned` | No | No | SignpostSupport (Medium, ~109 LOC) |
| `/usr/lib/libRosetta.dylib` | `unassigned` | No | No | libRosetta (Medium, ~135 LOC) |
| `/System/Library/PrivateFrameworks/CoreSVG.framework/Versions/A/CoreSVG` | `unassigned` | No | No | CoreSVG (Medium, ~95 LOC) |
| `/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit` | `unassigned` | No | No | IOKit (Medium, ~158 LOC) |
| `/System/Library/Frameworks/ImageIO.framework/Versions/A/ImageIO` | `unassigned` | No | No | ImageIO (Medium, ~68 LOC) |
| `/usr/lib/libMobileGestalt.dylib` | `unassigned` | No | No | libMobileGestalt (Medium, ~168 LOC) |
