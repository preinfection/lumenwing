"""Build/verify exact cache header copies offline; never executes guest code."""
import argparse
import json
import os
from pathlib import Path
import sys

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',required=True,type=Path);parser.add_argument('--host-cache',required=True,type=Path)
    parser.add_argument('--simulator-cache',type=Path);parser.add_argument('--verify-only',action='store_true')
    args=parser.parse_args()
    os.environ.pop('LUMENWING_CACHE_HEADERS_ROOT',None)
    sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'wsl'),'/root/macrun-tools/arm64-deps']
    from dyld_cache import Cache
    from sim_cache import SimHostCache
    from arm64_cache_headers import Backing,build,signature,original_header
    caches=[]
    try:
        caches.append(Cache(args.host_cache))
        if args.simulator_cache:caches.append(SimHostCache(args.simulator_cache,args.host_cache))
        for cache in caches:
            if args.verify_only:
                backing=Backing(args.root,signature(cache));count=0
                try:
                    for address in sorted(set(cache.images.values())):
                        if backing.read(cache,address)!=original_header(cache,address):raise ValueError('Packed header differs from original cache bytes')
                        count+=1
                finally:backing.close()
                result=dict(verified_images=count,all_original_bytes_equal=True)
            else:result=build(cache,args.root)
            print(json.dumps(dict(kind=type(cache).__name__,offline_only=True,**result)),flush=True)
    finally:
        for cache in reversed(caches):cache.close()

if __name__=='__main__':main()
