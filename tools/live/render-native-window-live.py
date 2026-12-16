import json,os,subprocess,sys,time
from pathlib import Path
root=Path('/root/macrun-prof');source=root/sys.argv[1]/'capture';out=root/sys.argv[2]
early=all(os.environ.get(key)=='1' for key in ('LUMENWING_PRESTART_RENDERER','LUMENWING_INTERACTIVE',
                                              'LUMENWING_DISPLAY_COMPOSITE','LUMENWING_NATIVE_WINDOWS'))
while True:
    try:
        if early and (source.parent/'renderer-source.json').is_file():
            # The atlas has a fixed size. No window geometry is required
            # during setup. CommitFeed still validates the actual source PID.
            receipt=json.loads((source.parent/'renderer-source.json').read_text())
            pid=receipt.get('pid')
            if (type(pid) is int and pid>1 and receipt.get('source')==str(source.resolve())
                    and Path('/proc',str(pid)).is_dir()):
                header={'source_epoch':pid}
                mapping=None
                break
        header=json.loads((source/'capture-format.json').read_text())
        manifest=json.loads((source/'1-commit.json').read_text());mapping=manifest.get('window_mapping') or {}
        # The scroll benchmark's 480x632 first-launch window; LUMENWING_INTERACTIVE=1 takes Xcode's first ordered window at its own size.
        if manifest.get('source_epoch')==header['source_epoch'] and mapping.get('ordered') and (
                (mapping.get('width'),mapping.get('height'))==(480,632) or
                (os.environ.get('LUMENWING_INTERACTIVE')=='1' and mapping.get('width',0)>=200 and mapping.get('height',0)>=150)):break
    except (OSError,ValueError):pass
    time.sleep(.5)
print('Preparing native Windows presenter for Xcode process',header['source_epoch'],flush=True)
if mapping is not None:
    context,size='1',(mapping['width'],mapping['height'])
if os.environ.get('LUMENWING_DISPLAY_COMPOSITE')=='1':
    # The whole display (every Xcode window, menu and sheet where the WindowServer places it): arm64_ca_companion --context 0.
    try:display=json.loads((source/'windows.json').read_text())['display']
    except (OSError,ValueError,KeyError):display=dict(width=1280,height=800)
    context,size='0',(display['width'],display['height'])
    if os.environ.get('LUMENWING_NATIVE_WINDOWS')=='1':
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'wsl'))
        from arm64_window_atlas import ATLAS_SIZE
        size=ATLAS_SIZE
command=['python3','-u',str(Path(__file__).resolve().parents[2]/'scripts/probe-quartzcore-metal.py'),
    '--scout',str(Path('/root/.local/share/lumenwing/native-27.2-v002/metal') if os.environ.get('LUMENWING_PACKAGED_RUNTIME')=='1' else Path('/root/macrun-tools/metal') if Path('/root/macrun-tools/metal/cross-plugin/functions.json').is_file() else root/'metal-scout.aLdEY5'),'--bridge-library',os.environ['LUMENWING_RENDER_BRIDGE'],
    '--source',str(source),'--source-pid',str(header['source_epoch']),'--out',str(out),
    '--context',context,'--width',str(size[0]),'--height',str(size[1]),'--changed-frames-only','--inline-metal-calls','--damage-only',
    '--native-window','--metal-remote-descriptor',os.environ['LUMENWING_METAL_REMOTE_DESCRIPTOR'],'--wall-seconds',os.environ.get('LUMENWING_RENDER_SECONDS','180')]
with (root/(out.name+'.log')).open('w') as log:result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
print('Native Windows direct renderer exit',result.returncode,flush=True)
raise SystemExit(result.returncode)
