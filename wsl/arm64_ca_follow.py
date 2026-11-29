#!/usr/bin/env python3
"""Follow an owner's active Xcode capture folders with one native companion.

Start under the Windows heavy_queue memory guard. Reads source progress,
cmdline and immutable captures only. Does not start, signal, reload or send input
to Xcode. On source replacement, start a fresh native context from its commits.
"""
import argparse,json,math,os,re,signal,subprocess,sys,time
from pathlib import Path
from arm64_ca_companion import atomic_json,source_alive,source_pause

def active_sources(root,proc=Path('/proc')):
    result=[]
    for folder in Path(root).glob('r[0-9]*'):
        if not re.fullmatch(r'r[0-9]+',folder.name) or not (folder/'ca-capture-on').exists():continue
        try:
            pid=json.loads((folder/'progress.json').read_text())['pid']
            if type(pid) is not int or pid<1 or not source_alive(pid,proc):continue
            command=(proc/str(pid)/'cmdline').read_bytes().split(b'\0')
            if not any(Path(arg.decode()).name==f'xcode-{folder.name}.json' for arg in command if arg):continue
            try:environment=(proc/str(pid)/'environ').read_bytes().split(b'\0')
            except FileNotFoundError:environment=[]
            extra=next((item for item in environment if item.startswith(b'LUMENWING_EXTRA_ROOT=')),b'')
            design='Classic UI requested via original Apple feature flags; source-owner opt-in, older style' if b'/classic-design-root' in extra else ''
            result.append(dict(folder=str(folder.resolve()),pid=pid,run=folder.name,source_pause=source_pause(folder),design_note=design))
        except (FileNotFoundError,ProcessLookupError,json.JSONDecodeError,KeyError,UnicodeDecodeError):continue
    return sorted(result,key=lambda item:int(item['run'][1:]))

def measured_canvas(status):
    """Only a failed native-root extent check can enlarge a render canvas."""
    if 'Actual native root extent exceeds configured render canvas' not in str(status.get('error','')):return None
    bounds=status.get('native_root_bounds')
    if not isinstance(bounds,list) or len(bounds)!=4 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in bounds):return None
    x,y,w,h=bounds
    if x<0 or y<0 or w<=0 or h<=0:return None
    width,height=math.ceil(x+w),math.ceil(y+h)
    if not 1<=width<=4096 or not 1<=height<=4096:return None
    if width<=status.get('width',0) and height<=status.get('height',0):return None
    return max(width,status['width']),max(height,status['height'])

def captured_source_ready(source):
    """Do not allocate a native guest merely to wait for source startup."""
    root=Path(source['folder'])/'ca-commits';header=root/'capture-format.json'
    try:
        if header.exists():
            data=json.loads(header.read_text())
            if data.get('source_epoch') is not None and data['source_epoch']!=source['pid']:return False
            if data.get('valid_count')==0:return False
        return (root/'0-commit.json').is_file() or (root/'0-order.txt').is_file()
    except (FileNotFoundError,json.JSONDecodeError):return False

def missing_history(source):
    """The first saved commit, when commit 0 was never saved: capture was turned on late (r68, index 3). Commits are deltas, so that history can never render, and real QuartzCore faults replaying it (measured, r68).
    None when the history starts at 0 or nothing is saved yet."""
    root=Path(source['folder'])/'ca-commits'
    try:
        first=json.loads((root/'capture-format.json').read_text()).get('first_manifest_index',0)
    except (FileNotFoundError,json.JSONDecodeError):return None
    if not first or (root/'0-commit.json').is_file() or (root/'0-order.txt').is_file():return None
    return first

def active_peer_clients(path,proc=Path('/proc')):
    """Explicit owner-coordinated peers, read-only. Exact argv avoids PID reuse.
    This is not a global scheduler and never starts/stops a peer process."""
    if not Path(path).exists():return []
    peers=json.loads(Path(path).read_text());active=[]
    if not isinstance(peers,list):raise ValueError('Peer client list must be an array')
    for peer in peers:
        pid=peer.get('pid');required=peer.get('required_args')
        if type(pid) is not int or pid<1 or not isinstance(required,list) or not required or not all(isinstance(a,str) and a for a in required):raise ValueError('Peer client needs PID and exact required_args')
        try:
            if (Path('/tmp/macrun-checkpoint-keep')/str(pid)).exists():continue
            command=[a.decode() for a in (proc/str(pid)/'cmdline').read_bytes().split(b'\0') if a]
            state=(proc/str(pid)/'stat').read_text().rsplit(')',1)[1].split()[0]
            if state!='Z' and all(a in command for a in required):active.append(pid)
        except (FileNotFoundError,ProcessLookupError,UnicodeDecodeError):continue
    return active

def main():
    # Measured, render-ab, r71's real commits: one pass 1.26 s against two passes 2.69 s a commit, with every frame the same but the spinner's animation cell; whole mapping 1.18 s and a first big commit of 5.3 s against 8.3 s. The tree dump made no difference.
    os.environ.setdefault('LUMENWING_CACHE_MAP_WHOLE','1')
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--live-root',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--frames-dir',type=Path);p.add_argument('--wall-seconds',type=int,default=28800);p.add_argument('--poll-seconds',type=float,default=3)
    p.add_argument('--context',type=int,default=1);p.add_argument('--width',type=int,default=480);p.add_argument('--height',type=int,default=628)
    p.add_argument('--behind-grey',type=float,default=.925)
    args=p.parse_args();args.out=args.out.resolve();args.out.mkdir(parents=True,exist_ok=True)
    if args.out.is_relative_to(args.live_root.resolve()):p.error('--out must stay outside source live-root')
    import fcntl
    ownership=(args.out/'follow.lock').open('a');fcntl.flock(ownership,fcntl.LOCK_EX|fcntl.LOCK_NB)
    frames=(args.frames_dir or args.out/'frames').resolve();frames.mkdir(parents=True,exist_ok=True)
    if frames.is_relative_to(args.live_root.resolve()):p.error('--frames-dir must stay outside source live-root')
    state=dict(status='waiting-for-source',pid=os.getpid(),input_enabled=False,frames_directory=str(frames),started=time.time())
    child=None;child_folder=None;console=None;key=None;blocked=None;settled=None;stop_since=None;terminated_at=None;restart_pending=False;started=time.monotonic();ending=False;canvases={}
    def end(number,frame):
        nonlocal ending
        ending=True
    signal.signal(signal.SIGTERM,end);signal.signal(signal.SIGINT,end)
    def save(**values):state.update(values);atomic_json(args.out/'status.json',dict(state,updated=time.time()))
    try:
        while not ending and time.monotonic()-started<args.wall_seconds:
            if (args.out/'stop').exists():ending=True;break
            sources=active_sources(args.live_root);source=sources[-1] if sources else None
            try:peers=active_peer_clients(args.out/'peer-clients.json');peer_error=None
            except (ValueError,json.JSONDecodeError) as error:peers=[];peer_error=str(error)
            available=source is not None and captured_source_ready(source) and len(peers)<2 and peer_error is None
            candidate=(source['folder'],source['pid']) if available else None
            save(active_peer_clients=peers,peer_config_error=peer_error,source_history_starts_at=missing_history(source) if source else None)
            restart=args.out/'restart'
            if restart.exists():
                restart.unlink();blocked=None;settled=None
                if child is not None:(child_folder/'stop-request').touch();restart_pending=True
            if child is not None:
                code=child.poll()
                if code is not None:
                    console.close();console=None
                    try:child_status=json.loads((child_folder/'status.json').read_text())
                    except (FileNotFoundError,json.JSONDecodeError):child_status={}
                    save(last_child_status=child_status,last_child_returncode=code,last_child_out=str(child_folder),
                         companion_pid=None,companion_out=None,child_command=None)
                    if not restart_pending:
                        canvas=measured_canvas(child_status) if code!=0 else None
                        if canvas:
                            canvases[key]=canvas;blocked=None;settled=None;save(status='enlarging-canvas-from-actual-native-root',measured_canvas=canvas)
                        elif code!=0:blocked=key;save(status='companion-stopped',blocked_source=key)
                        else:settled=key;save(status='source-session-ended')
                    child=None;key=None;stop_since=None;terminated_at=None;restart_pending=False
                elif candidate!=key or restart_pending:
                    if candidate!=key:restart_pending=True # Availability/peer deferral must remain resumable.
                    (child_folder/'stop-request').touch();stop_since=stop_since or time.monotonic()
                    save(status='draining-old-source')
                    if time.monotonic()-stop_since>45 and terminated_at is None:
                        child.terminate();terminated_at=time.monotonic();save(status='ending-own-companion-at-source-change')
                    elif terminated_at is not None and time.monotonic()-terminated_at>6:child.kill()
                else:
                    save(status='following',source=source,companion_pid=child.pid,companion_out=str(child_folder))
            if child is None and candidate is not None:
                retry=args.out/'retry'
                if retry.exists():retry.unlink();blocked=None;settled=None
                if candidate not in (blocked,settled):
                    key=candidate;child_folder=args.out/f"{source['run']}-{source['pid']}-{time.time_ns()}";child_folder.mkdir()
                    width,height=canvases.get(key,(args.width,args.height))
                    command=[sys.executable,'-u',str(Path(__file__).with_name('arm64_ca_companion.py')),
                             '--source',str(Path(source['folder'])/'ca-commits'),'--source-pid',str(source['pid']),
                             '--out',str(child_folder),'--frames-dir',str(frames),'--context',str(args.context),
                             '--relocate-portals','--frames-per-commit','1','--behind-grey',str(args.behind_grey),'--dump-native-tree',
                             '--source-label',f"Xcode {source['run']} commits",
                             '--source-design-note',source.get('design_note',''),
                             '--width',str(width),'--height',str(height),'--wall-seconds',str(max(1,int(args.wall_seconds-(time.monotonic()-started))))]
                    console=(child_folder/'console.log').open('wb');child=subprocess.Popen(command,stdout=console,stderr=subprocess.STDOUT)
                    save(status='starting-companion',source=source,companion_pid=child.pid,companion_out=str(child_folder),child_command=command)
                    print('FOLLOW_ATTACH',source['run'],source['pid'],'companion',child.pid,flush=True)
            elif child is None and candidate is None:
                save(status='waiting-for-peer-configuration' if peer_error else 'waiting-for-native-client-slot' if len(peers)>=2 else 'waiting-for-source-commits' if source else 'waiting-for-source',source=source)
            time.sleep(max(.1,min(args.poll_seconds,15)))
    finally:
        if child is not None and child.poll() is None:
            (child_folder/'stop-request').touch()
            try:child.wait(timeout=45)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:child.wait(timeout=6)
                except subprocess.TimeoutExpired:child.kill();child.wait()
        if console is not None:console.close()
        save(status='ended',companion_pid=None,companion_out=None,child_command=None,finished=time.time())
if __name__=='__main__':main()
