#!/usr/bin/env bash
set -e
export LIBUNICORN_PATH=/root/.local/share/lumenwing/native-27.2-v002/dynarmic-unicorn
export LUMENWING_DYNARMIC_FALLBACK=/root/.local/share/lumenwing/native-27.2-v002/fallback/libunicorn.so.2
export PYTHONPATH=/root/macrun-tools/arm64-deps
python3 -B - <<'PY'
import os
from pathlib import Path
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_X0
m=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
m.mem_map(0x4000,0x1000)
m.mem_write(0x4000,bytes.fromhex("400580d2"))
m.emu_start(0x4000,0x4004)
print('ARM64 result',m.reg_read(UC_ARM64_REG_X0))
assert m.reg_read(UC_ARM64_REG_X0)==42
import ctypes
lib=ctypes.CDLL(os.environ['LIBUNICORN_PATH']+'/libunicorn.so.2')
lib.uc_strerror.restype=ctypes.c_char_p
print('Fallback message',lib.uc_strerror(0))
paths={l.split()[-1] for l in Path('/proc/self/maps').read_text().splitlines() if '/libunicorn.so' in l}
print(paths)
assert paths=={os.environ['LIBUNICORN_PATH']+'/libunicorn.so.2',os.environ['LUMENWING_DYNARMIC_FALLBACK']}
PY
