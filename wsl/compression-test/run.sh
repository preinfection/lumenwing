#!/bin/bash
set -euo pipefail
SDK=/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
ROOT=/mnt/c/Users/ekfb2/projects/macrun
mkdir -p /root/macrun-tools
clang-15 -target x86_64-apple-macos11 -isysroot "$SDK" -fuse-ld=lld \
  -I/root/darling/src/libcompression/include -I/root/darling/src/external/lzfse/src \
  "$ROOT/wsl/compression-test/main.c" /usr/local/libexec/darling/usr/lib/libcompression.dylib \
  /root/darling/build/src/external/lzfse/liblzfse.a -o /root/macrun-tools/compression-test
setsid -w timeout 30 darling shell /Volumes/SystemRoot/root/macrun-tools/compression-test </dev/null
