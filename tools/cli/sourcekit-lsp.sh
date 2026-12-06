#!/bin/bash
# Run Xcode 27.2's real sourcekit-lsp under Lumenwing on tools/cli/fixtures/sourcekit/sample.swift: one LSP session asking for a
# completion and diagnostics. sourcekit-lsp loads the real sourcekitd.framework, which runs SourceKitService over XPC.
# Usage (WSL root): tools/cli/sourcekit-lsp.sh [wait seconds for SourceKit, default 600]. Env CORES, MEM (GB).
# Needs /bin/sh in the dev home (tools/cli/fixtures/dash/README.md): xcrun runs xcodebuild through it to find the SDK.
# State 2026-12-06: initialize and shutdown answer and SourceKitService launches over XPC, but through this LSP session completion still
# reports "Timed out" and diagnostics come back empty: sourcekitd answers its requests "Request Cancelled" (SOURCEKIT_LOGGING=3 shows it).
# The same requests sent directly (tools/cli/sourcekitd-request.sh) succeed over XPC, so the gap is in the LSP layer (codecomplete.open,
# the plugin API), not in SourceKit's work or the XPC transport. Child reports: <run>/live/child-<pid>/child-report.json.
set -u
H=/root/macrun-prof/cli/devhome; L=$(cd "$(dirname "$0")/../.." && pwd)
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer; T=$D/Toolchains/XcodeDefault.xctoolchain; S=$D/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
W=$H/private/var/root/dev/sk; mkdir -p $W; cp $L/tools/cli/fixtures/sourcekit/sample.swift $W/
python3 $L/tools/cli/fixtures/sourcekit/make_lsp_script.py $W/lsp-session.json /private/var/root/dev/sk $S ${1:-600} >/dev/null
cd $L
python3 tools/cli/run_tool.py --home $H --cores ${CORES:-2} --memory-gb ${MEM:-6} --seconds $(( ${1:-600} + 300 )) --cwd /private/var/root/dev/sk \
  ${SOURCEKIT_LOGGING:+--env SOURCEKIT_LOGGING=$SOURCEKIT_LOGGING} \
  --launch-services ${SERVICES:-com.apple.SourceKitService.6.4.2.1.9_default} --stdin-script $W/lsp-session.json $T/usr/bin/sourcekit-lsp
d=$(ls -td /root/macrun-prof/cli/sourcekit-lsp-* | head -1); echo "RUN $d exit $(cat $d/exit)"
python3 - "$d/launch.log" <<'PY'
import json,sys,re
s=open(sys.argv[1],errors='replace').read();i=s.find('{\n')
try:t=json.loads(s[i:]) if i>=0 else {}
except ValueError:t={};print(s[-2000:])
out=t.get('stdout','');print('exit',t.get('exitCode'),'stdout bytes',len(out))
for body in re.split(r'Content-Length: \d+\r\n\r\n',out):
    if body.strip():print(' <-',body[:700])
print('stderr:',t.get('stderr','')[-1500:])
PY
