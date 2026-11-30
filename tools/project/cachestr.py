"""C strings at dyld-cache addresses. Usage: cachestr.py <address hex>..."""
import sys
sys.path.insert(0, '/mnt/c/Users/ekfb2/projects/macrun/wsl')
import dyld_cache
cache = dyld_cache.Cache('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
for a in sys.argv[1:]:
    data = cache.read(int(a, 16), 96); print(a, data.split(b'\0')[0].decode('utf8', 'replace'))
