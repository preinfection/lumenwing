import json,os,subprocess,sys,time
from pathlib import Path
root=Path('/root/macrun-prof');source=root/sys.argv[1]/'capture';out=root/sys.argv[2]
while True:
    try:
        header=json.loads((source/'capture-format.json').read_text())
        manifest=json.loads((source/'1-commit.json').read_text());mapping=manifest.get('window_mapping') or {}
        if manifest.get('source_epoch')==header['source_epoch'] and mapping.get('ordered') and (mapping.get('width'),mapping.get('height'))==(480,632):break
    except (OSError,ValueError):pass
    time.sleep(.5)
print('Attaching verified actual Xcode source to native Windows presenter',header['source_epoch'],flush=True)
command=['python3','-u','/mnt/c/Users/ekfb2/projects/macrun/scripts/probe-quartzcore-metal.py',
    '--scout',str(root/'metal-scout.aLdEY5'),'--bridge-library',os.environ['LUMENWING_RENDER_BRIDGE'],
    '--source',str(source),'--source-pid',str(header['source_epoch']),'--out',str(out),
    '--width','480','--height','632','--changed-frames-only','--inline-metal-calls','--damage-only',
    '--native-window','--metal-remote-descriptor',os.environ['LUMENWING_METAL_REMOTE_DESCRIPTOR'],'--wall-seconds','180']
with (root/(out.name+'.log')).open('w') as log:result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
print('Native Windows direct renderer exit',result.returncode,flush=True)
raise SystemExit(result.returncode)
