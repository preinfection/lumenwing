#!/bin/bash
# macrun's Dynarmic fork: /root/macrun-tools/dynarmic-macrun/{dynarmic (git, branch macrun), build, install}.
# Created from the Nov 2026 spike's azahar-emu/dynarmic checkout (a466015); macrun changes are commits on branch `macrun`.
set -euo pipefail
root=/root/macrun-tools/dynarmic-macrun
if [ ! -d "$root/dynarmic/.git" ]; then
  mkdir -p "$root"
  git clone -q /root/macrun-tools/dynarmic-spike/dynarmic "$root/dynarmic"
  git -C "$root/dynarmic" checkout -q -b macrun
  # bundled externals come from the spike checkout's submodules
  rsync -a /root/macrun-tools/dynarmic-spike/dynarmic/externals/ "$root/dynarmic/externals/"
fi
cmake -S "$root/dynarmic" -B "$root/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
  -DDYNARMIC_FRONTENDS=A64 -DDYNARMIC_TESTS=OFF -DDYNARMIC_USE_BUNDLED_EXTERNALS=ON -DDYNARMIC_WARNINGS_AS_ERRORS=OFF \
  -DCMAKE_INSTALL_PREFIX="$root/install" > "$root/cmake.log"
nice -n 10 ninja -C "$root/build" -j4 > "$root/ninja.log" 2>&1 || { tail -30 "$root/ninja.log"; exit 1; }
ninja -C "$root/build" install > /dev/null
echo "installed $root/install ($(git -C "$root/dynarmic" log --oneline -1))"
