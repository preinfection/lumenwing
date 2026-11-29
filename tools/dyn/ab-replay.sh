#!/bin/bash
# Same saved Xcode QuartzCore replay (40 recorded commits, frame hashes) on one emulator library, with only the options
# both translators support. Usage: ab-replay.sh <label> <LIBUNICORN_PATH> [extra env assignments...]
label=$1; lib=$2; shift 2
root=/root/macrun-prof; repo=/mnt/c/Users/ekfb2/projects/macrun
out=$root/xcode-dyn-$label
rm -rf "$out" "$out.log"
env PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH="$lib" \
    LUMENWING_FAST_MEMORY=1 LUMENWING_CACHE_MAP_WHOLE=1 LUMENWING_FAST_REGISTERS=1 LUMENWING_NATIVE_THREAD_CONTEXT=1 \
    VK_DRIVER_FILES=$root/dozen-86x44cze/dzn.json LD_LIBRARY_PATH=$root/dozen-86x44cze/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib \
    LUMENWING_METAL_SAMPLE_CACHE=1 LUMENWING_METAL_WORKER=1 LUMENWING_RENDER_CPU_TIMES=1 "$@" \
    timeout -s KILL 900 python3 -u $repo/scripts/probe-quartzcore-metal.py --scout $root/metal-scout.aLdEY5 \
    --bridge-library $root/metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so \
    --source ${SRC:-$root/macrun-xcode-scroll-trace-1pymnzik/capture} --out "$out" --width 480 --height 632 \
    --max-commits ${COMMITS:-40} --changed-frames-only --inline-metal-calls --damage-only --wall-seconds 600 > "$out.log" 2>&1
echo "$label exit=$?"
python3 - "$out" <<'PY'
import json, statistics, sys
from pathlib import Path
p = Path(sys.argv[1])
rows = sorted((json.loads(f.read_text()) for f in p.glob('frame-*-receipt.json')), key=lambda r: r['sequence'])
st = json.loads((p / 'status.json').read_text()) if (p / 'status.json').exists() else {}
t = [r['timing_ns']['render_to_marker'] / 1e6 for r in rows if r.get('timing_ns', {}).get('render_to_marker') is not None]
print(json.dumps(dict(status=st.get('status'), frames=len(rows), draws=st.get('native_render_calls'),
                      median_render_ms=round(statistics.median(t), 2) if t else None,
                      median_after_4_ms=round(statistics.median(t[4:]), 2) if len(t) > 4 else None,
                      hashes={r['source_commit']: r['sha256'][:12] for r in rows})))
PY
