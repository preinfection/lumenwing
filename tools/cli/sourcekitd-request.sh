#!/bin/bash
# Send one raw SourceKit request about tools/cli/fixtures/sourcekit/sample.swift through real sourcekit-lsp's debug command, which loads
# Xcode 27.2's sourcekitd. Usage (WSL root): tools/cli/sourcekitd-request.sh xpc|inproc diagnostics|complete
# xpc = sourcekitd.framework, which runs SourceKitService over XPC (as Xcode's editor); inproc = sourcekitdInProc.
# Checked 2026-12-06, both modes: diagnostics return the two real errors in sample.swift; completion after "names." returns Array members.
H=/root/macrun-prof/cli/devhome; L=$(cd "$(dirname "$0")/../.." && pwd); W=$H/private/var/root/dev/sk; mkdir -p $W
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer; T=$D/Toolchains/XcodeDefault.xctoolchain; S=$D/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
cp $L/tools/cli/fixtures/sourcekit/sample.swift $W/; python3 $L/tools/cli/fixtures/sourcekit/make_requests.py /private/var/root/dev/sk $S $W >/dev/null
if [ "$1" = inproc ]; then K=$T/usr/lib/sourcekitdInProc.framework/sourcekitdInProc; else K=$T/usr/lib/sourcekitd.framework/sourcekitd; fi
cd $L
python3 tools/cli/run_tool.py --home $H --cores 2 --memory-gb 6 --seconds 900 --cwd /private/var/root/dev/sk \
  --launch-services com.apple.SourceKitService.6.4.2.1.9_default $T/usr/bin/sourcekit-lsp -- debug run-sourcekitd-request --sourcekitd $K --request-file /private/var/root/dev/sk/req-$2.yaml
d=$(ls -td /root/macrun-prof/cli/sourcekit-lsp-* | head -1); echo "RUN $d exit $(cat $d/exit)"
python3 -c "import json,sys;s=open(sys.argv[1],errors='replace').read();i=s.find('{\n');t=json.loads(s[i:]) if i>=0 else {};print('exit',t.get('exitCode'));print((t.get('stdout') or '')[:5000]);print('ERR',(t.get('stderr') or '')[-2000:]) if i>=0 else print(s[-2000:])" $d/launch.log
