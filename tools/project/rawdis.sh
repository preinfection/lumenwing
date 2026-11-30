#!/bin/bash
# Disassemble a raw arm64 code dump at a base address. Usage: rawdis.sh <file.bin> <base hex> [lines]
python3 - "$1" "$2" <<'P' > /tmp/rawdis.txt
import sys
data=open(sys.argv[1],'rb').read(); base=int(sys.argv[2],16)
print(' '.join(f'0x{b:02x}' for b in data))
P
llvm-mc-15 --disassemble -triple=arm64e-apple-macos -mattr=+v8.5a,+pauth < /tmp/rawdis.txt 2>/dev/null | grep -v "^\s*\.text" | awk -v base=$((16#${2#0x})) '{printf "%x: %s\n", base+4*(NR-1), $0}' | head -${3:-160}
