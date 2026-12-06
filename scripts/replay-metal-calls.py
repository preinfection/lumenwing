"""Replay private real Metal bridge recordings on a selected native graphics DLL."""
import argparse,ctypes as c,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_replay import Replay
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--recording',required=True,type=Path);p.add_argument('--library',required=True,type=Path)
p.add_argument('--loader',default='vulkan-1.dll' if os.name=='nt' else 'libvulkan.so.1')
p.add_argument('--out',required=True,type=Path);p.add_argument('--dll-directory',action='append',default=[])
p.add_argument('--cache',type=Path,help='reuse a shader cache for a warm comparison')
p.add_argument('--allow-incomplete',action='store_true',help='replay a recording cut off by its task ending (no closing record)')
p.add_argument('--save-readbacks',type=Path,help='save the first and last completed GPU readback as PNG evidence')
args=p.parse_args()
directories=[os.add_dll_directory(path) for path in args.dll_directory] if os.name=='nt' else []
args.out.mkdir(parents=True,exist_ok=False)
native=c.CDLL(str(args.library.resolve()))
replay=Replay(args.recording,native,args.loader,args.cache or args.out/'shader-cache',args.save_readbacks,args.allow_incomplete)
try:result=replay.run()
finally:replay.close()
(args.out/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(dict(calls=result['calls'],readbacks=len(result['readbacks']),elapsed_ms=result['elapsed_ms'],
    exact_readbacks=sum(r['differing_bytes']==0 for r in result['readbacks']),live_fps_evidence=False)))
