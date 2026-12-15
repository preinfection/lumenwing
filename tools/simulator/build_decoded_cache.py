"""Offline decoder preparation only: no guest instructions or apps execute."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--host-cache',type=Path,required=True)
    parser.add_argument('--simulator-cache',type=Path)
    parser.add_argument('--dependencies',type=Path,default=Path('/root/macrun-tools/arm64-deps'))
    parser.add_argument('--max-output-gib',type=float,default=4)
    parser.add_argument('--inspect-only',action='store_true')
    parser.add_argument('--verify-only',action='store_true',help='verify immutable files and compare first/middle/last pages with the original decoder')
    args=parser.parse_args()
    if not args.root.is_absolute():parser.error('Output root must be absolute')
    if args.inspect_only and args.verify_only:parser.error('Choose inspection or verification')
    if not 0<args.max_output_gib<=8:parser.error('Output bound must be greater than zero and at most 8 GiB')
    sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'wsl'),str(args.dependencies)]
    from dyld_cache import Cache
    from sim_cache import SimHostCache
    from arm64_decoded_cache import Backing,build
    caches=[]
    try:
        caches.append(Cache(args.host_cache))
        if args.simulator_cache is not None:caches.append(SimHostCache(args.simulator_cache,args.host_cache))
        inventory=[{'kind':type(cache).__name__,'bytes':sum(mapping.size for mapping in cache.mappings if mapping.slide),
                    'mappings':sum(bool(mapping.slide) for mapping in cache.mappings)} for cache in caches]
        total=sum(row['bytes'] for row in inventory)
        if total>args.max_output_gib*1024**3:parser.error('Decoded output exceeds the explicit storage bound')
        print(json.dumps({'offline_only':True,'inventory':inventory,'total_bytes':total}),flush=True)
        if not args.inspect_only:
            for cache in caches:
                if args.verify_only:
                    backing=Backing(cache,args.root,True);pages=0;verified=0
                    for mapping in cache.mappings:
                        if not mapping.slide:continue
                        descriptor=backing.descriptor(mapping);unit=mapping.slide.page_size
                        for index in sorted({0,mapping.size//unit//2,mapping.size//unit-1}):
                            expected=cache.page(mapping,index,True,{})
                            if os.pread(descriptor,unit,index*unit)!=expected:raise ValueError('Decoded artifact differs from original page decoder')
                            pages+=1
                        verified+=mapping.size
                    print(json.dumps({'kind':type(cache).__name__,'verified_bytes':verified,'sampled_pages_equal':pages}),flush=True)
                else:
                    result=build(cache,args.root,unsigned_auth=True)
                    print(json.dumps({'kind':type(cache).__name__,**result}),flush=True)
    finally:
        for cache in reversed(caches):cache.close()


if __name__=='__main__':main()
