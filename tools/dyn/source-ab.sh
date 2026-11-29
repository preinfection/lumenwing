#!/bin/bash
# Real Xcode 27.2 source process (app + scripted scroll input) on one emulator library, minimal shared options.
# Usage: source-ab.sh <label> <LIBUNICORN_PATH> [extra env...]   Result dir is printed first by the harness.
label=$1; lib=$2; shift 2
W=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work
started=$(date +%s.%N)
env PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH="$lib" \
    LUMENWING_FAST_MEMORY=1 LUMENWING_CACHE_MAP_WHOLE=1 LUMENWING_FAST_REGISTERS=1 LUMENWING_NATIVE_THREAD_CONTEXT=1 \
    LUMENWING_SCROLL_WARMUP=10 LUMENWING_SCROLL_SETTLE=40 LUMENWING_SOURCE_PROGRESS=0 "$@" \
    timeout -s KILL 1500 python3 -u $W/capture-profiled-source.py > /root/macrun-prof/source-$label.txt 2>&1
echo "exit=$? wall=$(echo "$(date +%s.%N) - $started" | bc)" >> /root/macrun-prof/source-$label.txt
cat /root/macrun-prof/source-$label.txt
