#!/bin/bash
# Build one of the no-copy buffer checks (SRC=..., default metal_nocopy_buffer_check.m) with Xcode's clang under Lumenwing and run it
# with the simulator Metal device and call recording; prints what the GPU buffer held when bound.
# Usage (WSL root): SRC=metal_nocopy_subrange_check.m tools/simulator/nocopy-check.sh LABEL [LUMENWING_METAL_NO_COPY_MIRROR: 1|0]
# Checked 2026-12-06: the sub-range check gives 0 of 65536 pattern bytes with 0 (the old fallback) and 65536 with 1.
H=/root/macrun-prof/cli/devhome; L=$(cd "$(dirname "$0")/../.." && pwd)
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer; T=$D/Toolchains/XcodeDefault.xctoolchain/usr/bin; S=$D/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
SCOUT=/root/macrun-prof/metal-scout.aLdEY5
M="{\"scout\":\"$SCOUT\",\"overlay\":\"/root/macrun-prof/s59-continuation-overlay\",\"work\":\"/root/macrun-prof/s59-metal-integration\",\"backend\":\"$SCOUT/gpu-time-artifacts/libxnu_m2v.so\"}"
W=$H/private/var/root/dev/nocopy; mkdir -p $W; rm -f $W/macrun-s59-metal-probe; cp $L/tools/simulator/${SRC:-metal_nocopy_buffer_check.m} $W/; cd $L
python3 tools/cli/run_tool.py --home $H --seconds 600 --cwd /var/root/dev/nocopy $T/clang -- -isysroot $S -fobjc-arc -w -framework Foundation -framework Metal \
  ${SRC:-metal_nocopy_buffer_check.m} -o macrun-s59-metal-probe >/dev/null
[ -f $W/macrun-s59-metal-probe ] || { echo "build failed"; exit 1; }
REC=/root/macrun-prof/rec-nocopy-${1:-fix}; rm -rf $REC
LUMENWING_SIM_METAL_RECORD=$REC LUMENWING_METAL_NO_COPY_MIRROR=${2:-1} python3 tools/cli/run_tool.py --home $H --cores 2 --seconds 600 --sim-metal "$M" $W/macrun-s59-metal-probe >/dev/null
d=$(ls -td /root/macrun-prof/cli/macrun-s59-metal-probe-* | head -1)
python3 -c "import json,sys;s=open(sys.argv[1],errors='replace').read();i=s.find('{\n');t=json.loads(s[i:]) if i>=0 else {};print('exit',t.get('exitCode'));print((t.get('stdout') or s[-1200:]).rstrip())" $d/launch.log
python3 - $REC <<'PY'
import json,sys,glob
from pathlib import Path
for r in glob.glob(sys.argv[1]+'/metal-*'):
    root=Path(r)
    for l in (root/'calls.jsonl').read_text().splitlines():
        try:row=json.loads(l)
        except ValueError:break
        c=row.get('call','')
        if c.startswith('buffer_new'):print(' ',c,'->',row.get('result_handle'))
        if 'buffer_write' in row:
            d=(root/'blobs'/row['data']['blob']).read_bytes();print('  GPU buffer #%s bytes at bind: %d of %d are 0xab'%(row['buffer_write'],d.count(0xab),len(d)))
PY
