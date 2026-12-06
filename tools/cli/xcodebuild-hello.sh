#!/bin/bash
# Build tools/cli/fixtures/Hello (a one-file Swift command-line project) with Xcode 27.2's real xcodebuild under Lumenwing, then run the product.
# Usage (WSL root): tools/cli/xcodebuild-hello.sh   -- env CORES, MEM (GB), SECS; XB_EXTRA replaces the default extra build setting.
# Signs like a Mac ("Sign to Run Locally", ad hoc): needs Apple's /usr/bin/codesign + derq staged (tools/cli/macos-tools/README.md).
# Measured 2026-12-06: BUILD SUCCEEDED, signed with get-task-allow, 221 s at 2 cores. XB_EXTRA=CODE_SIGNING_ALLOWED=NO builds unsigned.
set -u
H=/root/macrun-prof/cli/devhome; L=$(cd "$(dirname "$0")/../.." && pwd)
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer
rm -rf $H/private/var/root/dev/Hello $H/private/var/root/dd; mkdir -p $H/private/var/root/dev; cp -r $L/tools/cli/fixtures/Hello $H/private/var/root/dev/
cd $L
python3 tools/cli/run_tool.py --home $H --cores ${CORES:-2} --memory-gb ${MEM:-6} --seconds ${SECS:-1800} --cwd /var/root/dev/Hello $D/usr/bin/xcodebuild -- \
  -project Hello.xcodeproj -scheme Hello -configuration Debug -derivedDataPath /var/root/dd ${XB_EXTRA:-} build >/dev/null
d=$(ls -td /root/macrun-prof/cli/xcodebuild-* | head -1)
grep -o -E '\*\* BUILD [A-Z]+ \*\*' $d/launch.log || { echo "xcodebuild stopped: $d (exit $(cat $d/exit))"; exit 1; }
python3 tools/cli/run_tool.py --home $H --seconds 300 $H/private/var/root/dd/Build/Products/Debug/Hello >/dev/null
r=$(ls -td /root/macrun-prof/cli/Hello-* | head -1)
python3 -c "import json,sys;s=open(sys.argv[1]).read();t=json.loads(s[s.find('{\n'):]);print('Hello exit',t.get('exitCode'),'stdout',repr(t.get('stdout')))" $r/launch.log
