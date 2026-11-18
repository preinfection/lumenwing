#!/bin/bash
set -euo pipefail
ROOT=/mnt/c/Users/ekfb2/projects/macrun
SDK=/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
python3 "$ROOT/wsl/nib-test/fixtures.py"
clang-15 -target x86_64-apple-macos11 -isysroot "$SDK" -fuse-ld=/root/darling/build/src/external/cctools-port/cctools/ld64/src/x86_64-apple-darwin20-ld -fblocks \
  -Wno-nullability-completeness -Wno-deprecated-declarations -Wno-availability -Wno-undef-prefix \
  -DDARLING -DDARWIN -D_DARWIN_C_SOURCE -DOBJC_OLD_DISPATCH_PROTOTYPES=1 -DTARGET_OS_MAC=1 \
  -Wl,-dylib_file,/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation:/usr/local/libexec/darling/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation \
  -Wl,-dylib_file,/usr/lib/libobjc.A.dylib:/usr/local/libexec/darling/usr/lib/libobjc.A.dylib \
  -I/root/darling/build/src/include -I/root/darling/src/include \
  -I/root/darling/basic-headers -I/root/darling/framework-include \
  "$ROOT/wsl/nib-test/main.m" /usr/local/libexec/darling/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation \
  /usr/local/libexec/darling/usr/lib/libobjc.A.dylib -o /root/macrun-tools/nib-test
setsid -w timeout 30 darling shell /Volumes/SystemRoot/root/macrun-tools/nib-test </dev/null
