#!/bin/bash
# Builds macrun's Dynarmic-backed libunicorn.so.2 into /root/macrun-tools/dynarmic-unicorn (opt-in: point LIBUNICORN_PATH there).
# DYNARMIC_PREFIX: an installed Dynarmic (default: the macrun fork if built, else the Nov 2026 spike install).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${OUT:-/root/macrun-tools/dynarmic-unicorn}
prefix=${DYNARMIC_PREFIX:-}
if [ -z "$prefix" ]; then
  if [ -f /root/macrun-tools/dynarmic-macrun/install/lib/libdynarmic.a ]; then prefix=/root/macrun-tools/dynarmic-macrun/install
  else prefix=/root/macrun-tools/dynarmic-spike/install; fi
fi
build=${prefix%/install}/build
unicorn_inc=/root/macrun-tools/unicorn-src/unicorn-2.1.4/include
zycore=$(find "$build" -name libZycore.a | head -1)
mkdir -p "$out"
g++ -O2 -g -std=c++20 -shared -fPIC -fvisibility=hidden -DUNICORN_SHARED -DUNICORN_EXPORT='__attribute__((visibility("default")))' \
    -I"$prefix/include" -I"$unicorn_inc" \
    "$here/unicorn_dynarmic.cpp" \
    -Wl,--whole-archive "$prefix/lib/libdynarmic.a" -Wl,--no-whole-archive \
    "$prefix/lib/libZydis.a" ${zycore:+"$zycore"} "$prefix/lib/libfmt.a" "$prefix/lib/libmcl.a" \
    -Wl,--exclude-libs,ALL -Wl,-soname,libunicorn.so.2 -lpthread -ldl \
    -o "$out/libunicorn.so.2.tmp"
mv "$out/libunicorn.so.2.tmp" "$out/libunicorn.so.2"
ln -sf libunicorn.so.2 "$out/libunicorn.so"
echo "built $out/libunicorn.so.2 against $prefix"
nm -D --defined-only "$out/libunicorn.so.2" | grep -c ' T uc_'
