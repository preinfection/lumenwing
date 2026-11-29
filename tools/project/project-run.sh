#!/bin/bash
# Source-only real Xcode on Dynarmic with the fast source options, every window captured. Usage: project-run.sh <label> [extra env...]
label=$1; shift
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
sync; echo 3 > /proc/sys/vm/drop_caches
env PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH=${LIB:-/root/macrun-tools/dynarmic-unicorn} \
    LUMENWING_FAST_MEMORY=1 LUMENWING_CACHE_MAP_WHOLE=1 LUMENWING_FAST_REGISTERS=1 LUMENWING_NATIVE_THREAD_CONTEXT=1 \
    LUMENWING_TCG_DYLD=1 LUMENWING_NATIVE_SELECTOR=1 \
    LUMENWING_PAC_LIBRARY=/root/macrun-tools/unicorn-fast/libmacrun_pac_service.so LUMENWING_NATIVE_PAC_INTERRUPT=1 LUMENWING_NATIVE_CLOCK=1 \
    LUMENWING_NATIVE_TLV=/root/macrun-tools/unicorn-fast/libmacrun_tlv_v1.so LUMENWING_NOMINAL_REFRESH_PAGE=1 \
    LUMENWING_CYTHON_DIR=/root/macrun-tools/cython-kernel "$@" \
    timeout -s KILL 4000 python3 -u $D/project-source.py > /root/macrun-prof/project-$label.txt 2>&1
echo "exit=$?" >> /root/macrun-prof/project-$label.txt
