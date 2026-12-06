# Decode Apple's "pbze" container (pbzx framing with LZFSE chunks) using the lzfse CLI per chunk. Usage: mtree_decode.py IN OUT
import sys, struct, subprocess
d = open(sys.argv[1], 'rb').read(); o = open(sys.argv[2], 'wb'); p = 12
while p < len(d):
    flags, size = struct.unpack('>QQ', d[p:p+16]); p += 16; chunk = d[p:p+size]; p += size
    if size == flags: o.write(chunk)  # stored
    else: o.write(subprocess.run(['/root/macrun-tools/lzfse/build/bin/lzfse', '-decode'], input=chunk, capture_output=True, check=True).stdout)
print('decoded', o.tell())
