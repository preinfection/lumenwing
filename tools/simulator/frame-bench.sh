#!/bin/bash
# GPU path benchmark: tools/simulator/metal_frame_bench.m on the simulator Metal device, on lavapipe (CPU, the default) and on Dozen
# (Vulkan over WSL's D3D12 on the host GPU; tools/cli/dozen-setup.sh first). Usage (WSL root): tools/simulator/frame-bench.sh [frames]
H=/root/macrun-prof/cli/devhome; L=$(cd "$(dirname "$0")/../.." && pwd)
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer; T=$D/Toolchains/XcodeDefault.xctoolchain/usr/bin; S=$D/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
SCOUT=/root/macrun-prof/metal-scout.aLdEY5; P=${DOZEN_PREFIX:-/root/macrun-tools/mesa-kisak}
M="{\"scout\":\"$SCOUT\",\"overlay\":\"/root/macrun-prof/s59-continuation-overlay\",\"work\":\"/root/macrun-prof/s59-metal-integration\",\"backend\":\"$SCOUT/gpu-time-artifacts/libxnu_m2v.so\"}"
W=$H/private/var/root/dev/framebench; mkdir -p $W; cp $L/tools/simulator/metal_frame_bench.m $W/; cd $L
if [ ! -f $W/metal_frame_bench ] || [ $W/metal_frame_bench.m -nt $W/metal_frame_bench ]; then
  python3 tools/cli/run_tool.py --home $H --seconds 600 --cwd /var/root/dev/framebench $T/clang -- -isysroot $S -fobjc-arc -w \
    -framework Foundation -framework Metal metal_frame_bench.m -o metal_frame_bench >/dev/null
  [ -f $W/metal_frame_bench ] || { echo "build failed"; exit 1; }
fi
for renderer in lavapipe dozen; do
  if [ $renderer = dozen ]; then export LUMENWING_VK_DRIVER_FILES=$P/dzn_icd.json LUMENWING_VK_LIBRARY_PATH=$P/root/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib; fi
  python3 tools/cli/run_tool.py --home $H --cores 2 --seconds 900 --sim-metal "$M" $W/metal_frame_bench -- ${1:-60} >/dev/null
  d=$(ls -td /root/macrun-prof/cli/metal_frame_bench-* | head -1)
  printf '%-9s ' $renderer
  python3 -c "import json,sys;s=open(sys.argv[1],errors='replace').read();i=s.find('{\n');t=json.loads(s[i:]) if i>=0 else {};o=(t.get('stdout') or '');print(' | '.join(l for l in o.splitlines() if l.startswith(('RESULT','device','frame'))) or ('exit %s %s'%(t.get('exitCode'),(t.get('error') or s[-400:])[:400])))" $d/launch.log
done
