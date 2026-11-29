import json
import os
import subprocess
import sys
import time
from pathlib import Path
root=Path('/root/macrun-prof')
source=root/(sys.argv[1] if len(sys.argv)>1 else 'macrun-xcode-scroll-trace-xkxmbr65')/'capture'
output=sys.argv[2] if len(sys.argv)>2 else 'xcode-mode-index-fixed-live'
stream=sys.argv[3] if len(sys.argv)>3 else 'glass-fixed-stream.json'
while True:
    try:
        header=json.loads((source/'capture-format.json').read_text())
        manifest=json.loads((source/'1-commit.json').read_text())
        mapping=manifest.get('window_mapping') or {}
        if manifest.get('source_epoch')==header['source_epoch'] and mapping.get('ordered') and (mapping.get('width'),mapping.get('height'))==(480,632):break
    except (OSError,ValueError):pass
    time.sleep(.5)
print('Attaching actual Xcode source',header['source_epoch'],flush=True)
if os.environ.get('LUMENWING_FRAME_BIND')=='auto':
    os.environ['LUMENWING_FRAME_BIND']=subprocess.check_output(['hostname','-I'],text=True).split()[0]
command=['python3','-u','/mnt/c/Users/ekfb2/projects/macrun/scripts/probe-quartzcore-metal.py',
         '--scout',str(root/'metal-scout.aLdEY5'),
         '--bridge-library',os.environ.get('LUMENWING_RENDER_BRIDGE',str(root/'metal-scout.aLdEY5/metrics-artifacts/libxnu_m2v.so')),
         '--source',str(source),'--source-pid',str(header['source_epoch']),
         '--out',str(root/output),
         '--stream-frames','/mnt/c/Users/ekfb2/Documents/Codex/2026-11-26/c/work/'+stream,
         '--width','480','--height','632','--changed-frames-only','--inline-metal-calls','--damage-only',
         '--wall-seconds','180']
with (root/(output+'.log')).open('w') as log:
    result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
print('Live renderer exit',result.returncode,flush=True)
