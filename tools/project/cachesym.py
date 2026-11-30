"""Address and raw instructions of exported symbols in the dyld shared cache (macrun's own reader, low memory).
Usage: cachesym.py <image name> <symbol> [instruction count]"""
import struct, sys
sys.path.insert(0, '/mnt/c/Users/ekfb2/projects/macrun/wsl')
import dyld_cache
cache = dyld_cache.Cache('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
image, symbol = sys.argv[1], sys.argv[2]; count = int(sys.argv[3]) if len(sys.argv) > 3 else 0
address = cache.lookup(image, symbol)
print(symbol, hex(address) if address else address)
if address and count:
    data = cache.read(address & ~1, 4 * count)
    open(f'/tmp/{symbol}.bin', 'wb').write(data)
    print('raw', len(data), 'bytes -> /tmp/' + symbol + '.bin')
