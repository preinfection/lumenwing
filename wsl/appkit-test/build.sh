#!/bin/bash
# Builds the minimal AppKit test (plain C + Objective-C runtime) against Darling's
# Mac SDK and installs it as /root/macrun-apps/AppKitTest/AppKitTest.app.
set -e
SDK=/root/darling/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
SRC=/mnt/c/Users/ekfb2/projects/macrun/wsl/appkit-test/main.c
OUT=/root/macrun-apps/AppKitTest/AppKitTest.app/Contents
mkdir -p "$OUT/MacOS"
clang-15 -target x86_64-apple-macos10.13 -isysroot "$SDK" -fuse-ld=lld /usr/local/libexec/darling/usr/lib/libobjc.A.dylib -o "$OUT/MacOS/AppKitTest" "$SRC"
cat > "$OUT/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>AppKitTest</string>
<key>CFBundleIdentifier</key><string>com.macrun.appkittest</string>
<key>CFBundleName</key><string>AppKitTest</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
ls -la "$OUT/MacOS/AppKitTest"
