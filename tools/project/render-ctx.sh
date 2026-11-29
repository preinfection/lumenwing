#!/bin/bash
# Render one window context of a project-source run offline (real QuartzCore + Metal in WSL), save the last frame as PNG.
# Usage: render-ctx.sh <run dir> <ctx> <width> <height> <png out (Windows-visible path under /mnt/c)>
run=$1; ctx=$2; w=$3; h=$4; png=$5
root=/root/macrun-prof; repo=/mnt/c/Users/ekfb2/projects/macrun
out=$root/render-$(basename $run)-c$ctx
rm -rf "$out"
env PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH=/root/macrun-tools/dynarmic-unicorn \
    LUMENWING_FAST_MEMORY=1 LUMENWING_CACHE_MAP_WHOLE=1 LUMENWING_FAST_REGISTERS=1 LUMENWING_NATIVE_THREAD_CONTEXT=1 LUMENWING_TCG_DYLD=1 LUMENWING_NATIVE_SELECTOR=1 \
    VK_DRIVER_FILES=$root/dozen-86x44cze/dzn.json LD_LIBRARY_PATH=$root/dozen-86x44cze/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib \
    LUMENWING_METAL_SAMPLE_CACHE=1 LUMENWING_METAL_WORKER=1 \
    timeout -s KILL ${TMO:-900} python3 -u $repo/scripts/probe-quartzcore-metal.py --scout $root/metal-scout.aLdEY5 \
    --bridge-library $root/metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so \
    --source $run/capture --out "$out" --width $w --height $h --context $ctx \
    --changed-frames-only --inline-metal-calls --wall-seconds ${TMO:-900} > "$out.log" 2>&1
echo "render exit=$?"
python3 - "$out" "$png" <<'PY'
import json, sys, zlib, struct
from pathlib import Path
out, png = Path(sys.argv[1]), sys.argv[2]
cur = out / 'frames/current.json'
if not cur.exists(): print('no frame; status:', (out/'status.json').read_text()[:600] if (out/'status.json').exists() else 'none'); sys.exit(1)
h = json.loads(cur.read_text()); W, H, S = h['width'], h['height'], h['stride']
px = (out / 'frames' / h['frame']).read_bytes()
rows = b''.join(b'\0' + bytes(b for i in range(W) for b in (px[y*S+i*4+2], px[y*S+i*4+1], px[y*S+i*4], px[y*S+i*4+3])) for y in range(H))
def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
Path(png).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))
print('png', png, W, H, 'source commit', h.get('source_commit'))
PY
