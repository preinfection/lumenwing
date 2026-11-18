#!/bin/bash
set -euo pipefail
SDK=/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
clang-15 -target x86_64-apple-macos11 -isysroot "$SDK" -fuse-ld=lld -dynamiclib \
 /mnt/c/Users/ekfb2/projects/macrun/wsl/crashlog/crashlog.c \
 /usr/local/libexec/darling/usr/lib/libobjc.A.dylib -o /root/macrun-tools/crashlog.dylib
