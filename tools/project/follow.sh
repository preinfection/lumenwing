#!/bin/bash
# Persistent offline renderer for one context: keeps drawing new commits; snap.py takes PNGs of its latest frame.
# Usage: follow.sh <run> <ctx> <w> <h>   (runs in background; output dir /root/macrun-prof/follow-<run>-c<ctx>)
run=$1; ctx=$2; w=$3; h=$4
root=/root/macrun-prof; repo=/mnt/c/Users/ekfb2/projects/macrun
out=$root/follow-$(basename $run)-c$ctx; rm -rf "$out"
env PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH=/root/macrun-tools/dynarmic-unicorn \
    LUMENWING_FAST_MEMORY=1 LUMENWING_CACHE_MAP_WHOLE=1 LUMENWING_FAST_REGISTERS=1 LUMENWING_NATIVE_THREAD_CONTEXT=1 LUMENWING_TCG_DYLD=1 LUMENWING_NATIVE_SELECTOR=1 \
    VK_DRIVER_FILES=$root/dozen-86x44cze/dzn.json LD_LIBRARY_PATH=$root/dozen-86x44cze/sdk/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib \
    LUMENWING_METAL_SAMPLE_CACHE=1 LUMENWING_METAL_WORKER=1 \
    python3 -u $repo/scripts/probe-quartzcore-metal.py --scout $root/metal-scout.aLdEY5 \
    --bridge-library $root/metal-scout.aLdEY5/gpu-time-artifacts/libxnu_m2v.so \
    --source $run/capture --out "$out" --width $w --height $h --context $ctx \
    --changed-frames-only --inline-metal-calls --wall-seconds 7200 > "$out.log" 2>&1 &
echo "follower pid $! -> $out"
wait
