#!/bin/bash
# Opt-in Cython build of macrun's hot kernel modules (LUMENWING_CYTHON_DIR=<out> uses them; arm64_cython.py checks the
# manifest so a .py edited after the build is never shadowed by a stale compiled copy). Usage: build.sh [out dir]
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-/root/macrun-tools/cython-kernel}
mods=${MODS:-"arm64_dyld dyld_cache arm64_process arm64_select arm64_sockets arm64_task_link arm64_ipc arm64_mach arm64_threads arm64_kqueue arm64_runner arm64_timers arm64_windowserver arm64_ca_render arm64_cache_bridge arm64_bridge arm64_window_input_fast arm64_window_input arm64_scout arm64_pac arm64_reg_batch arm64_trace_paths arm64_callbacks arm64_vouchers"}
work=$out.build; rm -rf "$work" "$out.tmp"; mkdir -p "$work" "$out.tmp"
for m in $mods; do cp "$here/$m.py" "$work/$m.py"; done
cd "$work"
export PYTHONPATH=${CYTHON_PKGS:-/root/macrun-tools/cython31-pkgs}
python3 - $mods <<'PY'
import sys, hashlib, json
from Cython.Build import cythonize
mods = sys.argv[1:]
# binding/always_allow_keywords keep functions behaving like Python functions (keywords, introspection, monkeypatching).
directives = dict(language_level=3, binding=True, always_allow_keywords=True, embedsignature=False)
cythonize([m + ".py" for m in mods], compiler_directives=directives, nthreads=int(__import__("os").environ.get("JOBS","4")), quiet=True)
json.dump({m: hashlib.sha256(open(m + '.py', 'rb').read()).hexdigest() for m in mods}, open('manifest.json', 'w'), indent=1)
PY
inc=$(python3 -c "import sysconfig;print(sysconfig.get_paths()['include'])")
suffix=$(python3 -c "import sysconfig;print(sysconfig.get_config_var('EXT_SUFFIX'))")
for m in $mods; do
  (gcc -O2 -fPIC -shared -w -I"$inc" "$m.c" -o "$out.tmp/$m$suffix" 2> "$m.gcc.log" || echo "gcc failed: $m") &
  while [ "$(jobs -r | wc -l)" -ge ${JOBS:-4} ]; do sleep 0.2; done
done
wait
python3 - "$out.tmp" "$suffix" <<'PY'
import json, os, sys
out, suffix = sys.argv[1], sys.argv[2]
manifest = json.load(open('manifest.json'))
built = {m: d for m, d in manifest.items() if os.path.exists(os.path.join(out, m + suffix))}
for m in sorted(set(manifest) - set(built)): print('not compiled (stays plain Python):', m)
json.dump(built, open(os.path.join(out, 'manifest.json'), 'w'), indent=1)
PY
rm -rf "$out"; mv "$out.tmp" "$out"
echo "built $(ls $out/*.so | wc -l) modules into $out"
