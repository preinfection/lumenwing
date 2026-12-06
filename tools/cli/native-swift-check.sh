#!/bin/bash
# Feasibility of native compilers for Xcode builds under Lumenwing (measured 2026-12-06):
# the open-source Swift 6.4.2 for Linux (same version as Xcode 27.2's swiftlang-6.4.2.1.9; signed tarball from download.swift.org,
# unpacked to /root/macrun-tools/swift-6.4.2) compiles Swift for arm64-apple-macos with Xcode's SDK when given Xcode's resource
# directory (its own lacks the macOS SwiftShims): 4.7 s cold, 1.7 s with the module cache warm, against ~30 s for Apple's
# swift-frontend under emulation. Open-source ld64.lld cannot read the 27.2 SDK's .tbd files (unknown target arm64e.x1), so this links
# with Apple's ld under Lumenwing (~9 s). The program runs under Lumenwing. Next: route xcodebuild's swift-frontend/clang spawns here.
set -u
N=${NATIVE_SWIFT:-/root/macrun-tools/swift-6.4.2}; D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer
S=$D/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk; T=$D/Toolchains/XcodeDefault.xctoolchain
H=/root/macrun-prof/cli/devhome; W=$H/private/var/root/dev/native; L=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p $W; printf 'import Foundation\nprint("Hello from a native compiler, \(["Ada", "Grace"].joined(separator: " & "))")\n' > $W/hello.swift
cd $W; rm -f hello.o hello; t=$(date +%s.%N)
$N/usr/bin/swiftc -target arm64-apple-macos15.0 -sdk $S -resource-dir $T/usr/lib/swift -c hello.swift -o hello.o || exit 1
echo "native compile: $(echo "$(date +%s.%N) - $t" | bc) s"
cd $L; python3 tools/cli/run_tool.py --home $H --seconds 600 $T/usr/bin/ld -- -arch arm64 -platform_version macos 15.0 27.2 -syslibroot $S \
  -lSystem -L$S/usr/lib/swift -rpath /usr/lib/swift /var/root/dev/native/hello.o -o /var/root/dev/native/hello >/dev/null
python3 tools/cli/run_tool.py --home $H --seconds 300 $W/hello >/dev/null; d=$(ls -td /root/macrun-prof/cli/hello-* | head -1)
python3 -c "import json,sys;s=open(sys.argv[1]).read();t=json.loads(s[s.find('{\n'):]);print('run exit',t.get('exitCode'),repr(t.get('stdout')))" $d/launch.log
