#!/bin/bash
set -euo pipefail
REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${LUMENWING_DARLING_TEST_OUTPUT:-$(mktemp -d /root/macrun-tools/darling-compat.XXXXXX)}"
SDK=/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
mkdir -p "$OUT"
clang-15 -target x86_64-apple-macos11 -isysroot "$SDK" \
  -fuse-ld=/root/darling/build/src/external/cctools-port/cctools/ld64/src/x86_64-apple-darwin20-ld \
  -fblocks -Wno-nullability-completeness -Wno-deprecated-declarations -Wno-availability -Wno-undef-prefix \
  -DDARLING -DDARWIN -D_DARWIN_C_SOURCE -DOBJC_OLD_DISPATCH_PROTOTYPES=1 -DTARGET_OS_MAC=1 \
  -Wl,-syslibroot,/usr/local/libexec/darling \
  -I/root/darling/build/src/include -I/root/darling/src/include \
  -I/root/darling/basic-headers -I/root/darling/framework-include \
  "$REPO/tests/darling-compat-frameworks.m" \
  /usr/local/libexec/darling/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation \
  /usr/local/libexec/darling/usr/lib/libobjc.A.dylib -o "$OUT/framework-test"
setsid -w timeout 30 darling shell "/Volumes/SystemRoot$OUT/framework-test" </dev/null
