import guest_clock as guest_time
#!/usr/bin/env python3
"""Persistent native QuartzCore companion for saved commits; source guest read-only.

Own ARM64 driver calls original Apple renderer. Host feeds exact saved attachment
bytes, relocates only context id in the own driver's message copy, and publishes
the untouched completed guest render target. No Python layer/pixel renderer.
"""
import argparse,hashlib,importlib.util,io,json,os,re,signal,struct,subprocess,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
REPO=HERE.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(REPO/'wsl'))
from arm64_ca_commit_feed import CommitFeed
from arm64_window_atlas import pack_windows

def atomic_json(path,data):
    path=Path(path);temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(data,indent=1,default=str))
    for attempt in range(25):
        try:os.replace(temporary,path);return
        except PermissionError:
            if attempt==24:raise
            time.sleep(.01)

def source_alive(pid,proc=Path('/proc')):
    """Read-only check. A checkpoint keeper is not a running source producer."""
    try:
        if (Path('/tmp/macrun-checkpoint-keep')/str(pid)).exists():return False
        cmd=(proc/str(pid)/'cmdline').read_bytes()
        state=(proc/str(pid)/'stat').read_text().rsplit(')',1)[1].split()[0]
        return b'/Contents/MacOS/Xcode\0' in cmd and state!='Z'
    except (FileNotFoundError,ProcessLookupError):return False

_pause_cache={}
def source_pause(folder):
    """An unresolved developer stop is distinct from an app's idle event wait."""
    folder=Path(folder);stop=folder/'stop.json';reload=folder/'reload.json'
    try:
        key=str(folder.resolve());signature=(stop.stat().st_mtime_ns if stop.exists() else None,reload.stat().st_mtime_ns if reload.exists() else None)
        cached=_pause_cache.get(key)
        if cached and cached[0]==signature:return cached[1]
        if signature[0] is None:result=dict(paused=False)
        elif signature[1] is not None and signature[1]>=signature[0]:result=dict(paused=False)
        else:
            data=json.loads(stop.read_text());result=dict(paused=True,stop=data.get('stop'),reason=str(data.get('error',''))[:150])
        _pause_cache[key]=(signature,result);return result
    except (FileNotFoundError,json.JSONDecodeError):return dict(paused=None)

def main(argv=None, *, prepare_driver=None, read_frame=None, renderer='software', changed_frames_only=False,native_presentation=False):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--context',type=int,default=1);p.add_argument('--window',type=int,default=1)
    p.add_argument('--width',type=int,default=480);p.add_argument('--height',type=int,default=628)
    p.add_argument('--max-commits',type=int,default=0);p.add_argument('--idle-seconds',type=int,default=0)
    p.add_argument('--wall-seconds',type=int,default=7200);p.add_argument('--compile-only',action='store_true')
    p.add_argument('--shared-cache',default='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
    p.add_argument('--frames-dir',type=Path);p.add_argument('--source-pid',type=int,default=0)
    p.add_argument('--stream-frames',nargs='?',const=True,type=Path,metavar='DESCRIPTOR',
                   help='deliver frames over localhost, writing a descriptor at OUT/stream.json or the supplied path')
    p.add_argument('--damage-only',action='store_true',help='Draw only the region real QuartzCore reports as changed, over the last frame pixels');p.add_argument('--relocate-portals',action='store_true');p.add_argument('--frames-per-commit',type=int,default=2)
    p.add_argument('--behind-grey',type=float);p.add_argument('--dump-native-tree',action='store_true')
    p.add_argument('--portal-evidence',type=Path,help='completed exact replay with native tree dumps for these same captures')
    p.add_argument('--apply-future-commits-now',action='store_true',
                   help='rebase future scheduling timestamps in saved commit copies to the replay clock')
    p.add_argument('--source-label',default='captured guest commits')
    p.add_argument('--source-design-note',default='')
    args=p.parse_args(argv)
    if native_presentation and (args.stream_frames or args.frames_dir or not args.source_pid or not changed_frames_only):
        p.error('Direct native presentation requires a live source, changed-frame checks and no pixel stream/directory')
    coalesce=int(os.environ.get('LUMENWING_CA_COALESCE_COMMITS','1'))
    clear_target=os.environ.get('LUMENWING_CA_CLEAR_TARGET')=='1'
    event_wait=os.environ.get('LUMENWING_CA_EVENT_WAIT')=='1'
    native_damage=os.environ.get('LUMENWING_CA_NATIVE_DAMAGE')=='1'
    if native_damage and not args.damage_only:p.error('Native damage-region query requires damage-only rendering')
    partial_clear=os.environ.get('LUMENWING_CA_PARTIAL_CLEAR')=='1'
    if partial_clear and (not native_damage or not clear_target):p.error('Partial clear requires original native damage and transparent target clearing')
    replay_frame_time=os.environ.get('LUMENWING_CA_REPLAY_FRAME_TIME')=='1'
    if replay_frame_time and (args.source_pid or not args.apply_future_commits_now):p.error('Recorded render times are for saved replay diagnostics only')
    render_seed_mode=int(os.environ.get('LUMENWING_CA_RENDER_SEED_MODE','0'))
    if render_seed_mode not in (0,1,2):p.error('Render seed mode must be 0 (original), 1 (track completion), or 2 (observe)')
    if clear_target and prepare_driver is None:p.error('Native transparent target initialization requires the Metal companion')
    if not 1<=coalesce<=32:p.error('coalesced transaction bound must be 1–32')
    if not 0<=args.context<=0xffffffff or args.window<1 or not 1<=args.width<=4096 or not 1<=args.height<=4096:p.error('context/window/dimensions out of bounds')
    if args.source_pid<0 or args.max_commits<0 or args.idle_seconds<0 or args.wall_seconds<1:p.error('PID/count/idle/wall limit out of bounds')
    if args.source_pid and args.apply_future_commits_now:p.error('saved-commit clock rebasing cannot be used with a live source PID')
    if args.stream_frames and args.frames_dir is not None:p.error('--stream-frames and --frames-dir select different transports')
    if not 1<=args.frames_per_commit<=4 or args.behind_grey is not None and not 0<=args.behind_grey<=1:p.error('render pass count/background component out of bounds')
    args.out=args.out.resolve();args.out.mkdir(parents=True,exist_ok=True)
    if args.out.is_relative_to(args.source.resolve()):p.error('--out must be outside the source capture directory')
    # This process owns its runtime/debug/output state. Inherited source-run
    # capture, home, checkpoint or input options must never target that source.
    isolated=('LUMENWING_INPUT_DIR','LUMENWING_LIVE_DIR','LUMENWING_NATIVE_CAPTURE_REQUEST','LUMENWING_CA_VIEW_DIR',
              'LUMENWING_CA_CAPTURE_DIR','LUMENWING_WRITABLE_ROOT','LUMENWING_CHECKPOINT','LUMENWING_PROGRESS')
    cleared=[name for name in isolated if name in os.environ]
    for name in isolated:os.environ.pop(name,None)
    import fcntl
    ownership=(args.out/'companion.lock').open('a')
    try:fcntl.flock(ownership,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit('This output directory already has a running companion; choose a new --out')
    root=args.out/'guest-root';root.mkdir(exist_ok=True)
    frames=None if args.stream_frames or native_presentation else (args.frames_dir or args.out/'frames').resolve()
    if frames is not None:
        if frames.is_relative_to(args.source.resolve()):p.error('--frames-dir must be outside the source capture directory')
        frames.mkdir(parents=True,exist_ok=True)
    stream_descriptor=args.out/'stream.json' if args.stream_frames is True else args.stream_frames
    if stream_descriptor is not None:
        stream_descriptor=stream_descriptor.resolve()
        if stream_descriptor.is_relative_to(args.source.resolve()):p.error('stream descriptor must be outside the source capture directory')
    publisher=None
    evidence=None
    if args.portal_evidence:
        if not args.relocate_portals:p.error('--portal-evidence requires --relocate-portals')
        from arm64_ca_relocation import NativePortalEvidence
        evidence=NativePortalEvidence(args.portal_evidence,args.context)
    feed=CommitFeed(args.source,root,args.context,args.width,args.height,args.max_commits,args.idle_seconds,args.relocate_portals,args.source_pid,evidence,
                    memory_packets=True)
    behind=None if args.behind_grey is None else dict(kind='native-CALayer-on-local-CAContext',grey=args.behind_grey,color_space='sRGB',
        provenance='Configured native backing from measured source NSWindow ececec; CGColorCreateSRGB per measured native compositor; not part of source commit')
    driver_path=HERE/'arm64_ca_companion.c'
    driver=driver_path.read_text()
    if prepare_driver is not None:driver=prepare_driver(driver)
    driver_bytes=driver_path.read_bytes() if prepare_driver is None else driver.encode()
    state=dict(status='starting',pid=os.getpid(),source=str(args.source.resolve()),context=args.context,window=args.window,
               width=args.width,height=args.height,commits=0,frames=0,native_render_calls=0,input_enabled=False,started=time.time(),
               source_pid=args.source_pid,frames_directory=str(frames) if frames is not None else None,
               frame_transport='native-windows-direct' if native_presentation else 'localhost' if args.stream_frames else 'files',
               stream_descriptor=str(stream_descriptor) if stream_descriptor is not None else None,
               configured_native_backing=behind,frames_per_commit=args.frames_per_commit,portal_context_relocation=args.relocate_portals,
               native_portal_evidence=str(args.portal_evidence.resolve()) if args.portal_evidence else None,
               apply_future_commits_now=args.apply_future_commits_now,retimed_commits=0,
               coalesce_commit_limit=coalesce,coalesced_commits=0,
               native_transparent_target_clear=clear_target,native_damage_region=native_damage,native_partial_clear=partial_clear,
               replay_recorded_render_time=replay_frame_time,native_batched_clear=os.environ.get('LUMENWING_CA_BATCH_CLEAR')=='1',
               source_label=args.source_label,
               source_design_note=args.source_design_note,
               wall_limit_seconds=args.wall_seconds,emulation_budget_seconds=min(args.wall_seconds,172800),isolated_environment_options=cleared,
               driver_sha256=hashlib.sha256(driver_bytes).hexdigest(),renderer=renderer,unchanged_readbacks=0,
               companion_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               feed_sha256=hashlib.sha256((HERE/'arm64_ca_commit_feed.py').read_bytes()).hexdigest())
    previous_status={};last_status=0.0
    def status(**values):
        nonlocal previous_status,last_status
        state.update(values)
        elapsed=time.monotonic()-last_status
        if (state==previous_status and elapsed<5 or
            elapsed<.1 and state.get('status') not in ('completed','stopped','compile-failed')):return
        previous_status=dict(state);last_status=time.monotonic();atomic_json(args.out/'status.json',dict(state,updated=time.time()))
    spec=importlib.util.spec_from_file_location('companion_runtime',HERE/'arm64-experiment.py')
    runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
    cache_path=Path(args.shared_cache)
    compiler=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
    from dyld_cache import Cache
    qc='/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore'
    system='/usr/lib/libSystem.B.dylib'
    with Cache(cache_path) as cache:
        defines=''.join(f'#define N{n} {cache.lookup(system,n):#x}ULL\n' for n in ('_dlopen','_dlsym'))
        render_address=cache.lookup(qc,'_CARenderOGLRender')
        show_address=cache.lookup(qc,'_CARenderShow')
    if render_address is None:raise ValueError('Original QuartzCore CARenderOGLRender export is unavailable')
    source=driver.replace('WIDTH',str(args.width)).replace('HEIGHT',str(args.height))
    # Low latency for active commits; the C driver backs off while idle.
    active_poll=int(os.environ.get('LUMENWING_CA_POLL_PACKET_US','4000'))
    seed_poll=int(os.environ.get('LUMENWING_CA_POLL_SEED_US','1000'))
    if not 1<=active_poll<=200000 or not 1<=seed_poll<=50000:
        p.error('commit and seed polling intervals out of bounds')
    defines+=f'#define POLL_PACKET_US {active_poll}\n#define POLL_IDLE_US 200000\n#define POLL_SEED_US {seed_poll}\n'
    defines+=f'#define DAMAGE_ONLY {int(args.damage_only)}\n'
    defines+=f'#define APPLY_FUTURE_COMMITS_NOW {int(args.apply_future_commits_now)}\n'
    defines+=f'#define FRAMES_PER_COMMIT {args.frames_per_commit}\n#define BEHIND_ENABLED {int(behind is not None)}\n#define BEHIND_GREY {args.behind_grey if behind is not None else 0.0}\n#define DUMP_NATIVE_TREE {int(args.dump_native_tree)}\n'
    defines+=f'#define COALESCE_COMMITS {coalesce}\n'
    # --context 0: the whole display. Every window's context gets its own native context, and one display context of real
    # CALayerHost layers places them where the WindowServer's published layout (capture/windows.json) puts each window.
    if args.context==0 and behind is not None:p.error('--context 0 (display) does not combine with --behind-grey')
    defines+=f'#define DISPLAY_MODE {int(args.context==0)}\n'
    atlas=args.context==0 and os.environ.get('LUMENWING_NATIVE_WINDOWS')=='1'
    defines+=f'#define DISPLAY_ATLAS {int(atlas)}\n'
    # Atlas tiles are separate opaque Windows surfaces. A translucent
    # AppKit panel needs an appearance-matched backing behind its glyphs.
    backing='0.925' if atlas and os.environ.get('LUMENWING_XCODE_APPEARANCE')=='Light' else '0.12'
    background=float(os.environ.get('LUMENWING_DISPLAY_BACKGROUND',backing))
    if not 0<=background<=1:p.error('LUMENWING_DISPLAY_BACKGROUND must be 0..1')
    defines+=f'#define DISPLAY_BACKGROUND {background}\n'
    defines+=f'#define CLEAR_NATIVE_TARGET {int(clear_target)}\n'
    defines+=f'#define EVENT_SOURCE_WAIT {int(event_wait)}\n'
    defines+=f'#define NATIVE_DAMAGE_REGION {int(native_damage)}\n'
    skip_idle=os.environ.get('LUMENWING_CA_SKIP_IDLE')=='1'
    if skip_idle and not (native_damage and args.damage_only):p.error('LUMENWING_CA_SKIP_IDLE requires the native damage region')
    defines+=f'#define SKIP_IDLE_RENDERS {int(skip_idle)}\n'
    # Display mode: a transaction for a window the layout does not show is applied without its own full draw (arm64_ca_companion.c).
    skip_hidden=os.environ.get('LUMENWING_CA_SKIP_HIDDEN')=='1'
    if skip_hidden and not (args.context==0 and args.damage_only):p.error('LUMENWING_CA_SKIP_HIDDEN requires display mode (--context 0) and --damage-only')
    defines+=f'#define SKIP_HIDDEN_DRAWS {int(skip_hidden)}\n'
    catchup=int(os.environ.get('LUMENWING_CA_CATCHUP_BEFORE') or 0)
    if catchup:
        captured=json.loads((args.source/'capture-format.json').read_bytes())
        if not (args.context==0 and 0<catchup<captured['valid_count'] and captured['source_epoch']==args.source_pid):
            p.error('Display catch-up requires an existing commit in the same live source')
    defines+=f'#define CATCHUP_BEFORE {catchup}\n'
    defines+=f'#define PARTIAL_NATIVE_CLEAR {int(partial_clear)}\n'
    defines+=f'#define REPLAY_RECORDED_FRAME_TIME {int(replay_frame_time)}\n'
    defines+=f'#define RENDER_SEED_MODE {render_seed_mode}\n'
    (root/'main.c').write_text(defines+source)
    built=subprocess.run([*compiler,'-O1','-fno-stack-protector','-fno-builtin','-Wl,-e,_main',str(root/'main.c'),'-o',str(root/'NativeQuartzCoreCompanion')],capture_output=True,text=True)
    (args.out/'compile.log').write_text(built.stdout+built.stderr)
    if built.returncode:status(status='compile-failed',error=built.stderr[-2000:]);return 2
    if args.compile_only:status(status='compiled');return 0
    import arm64_ipc
    from arm64_surface_frames import write_frame
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import UC_ARM64_REG_SP
    original_init=arm64_ipc.IPCKernel.__init__
    source_waiter=None
    if event_wait:
        from arm64_ca_source_wait import SourceWait
        source_waiter=SourceWait(args.source)
    finishers=[]  # run once the guest stops: publishes a frame whose asynchronous readback is still pending
    def install(kernel,*a,**kw):
        original_init(kernel,*a,**kw)
        original_open=kernel.open_path;original_record=kernel.record
        if source_waiter is not None:
            from unicorn.arm64_const import UC_ARM64_REG_X0
            original_bsd=kernel.bsd_trap
            kernel.BSD_SYSCALLS=kernel.BSD_SYSCALLS|{32755}
            def wait_trap(number,pc):
                if number!=32755:return original_bsd(number,pc)
                timeout=kernel.machine.reg_read(UC_ARM64_REG_X0)/1e6
                if not 0<=timeout<=.2:raise ValueError('Source wait exceeds its bound')
                now=guest_time.monotonic_ns()
                deadlines=[t.deadline for t in kernel.threads.values() if t.state=='blocked' and t.deadline is not None]
                if deadlines:timeout=min(timeout,max(0,(min(deadlines)-now)/1e9))
                if any(t.runnable() for t in kernel.run_queue):timeout=0
                def ready():
                    feed.pump()
                    return feed.inflight is not None or feed.done
                source_waiter.wait(timeout,ready)
                kernel.bsd_finish(pc,0)
                kernel.expire_due(guest_time.monotonic_ns())
                if any(t.runnable() for t in kernel.run_queue):kernel.switch()
            kernel.bsd_trap=wait_trap
        consumed=0;pending=b'';last_render_calls=0;frame_sequence=0
        applied_ns=None;render_start_ns=None;previous_publish_ns=None;previous_sha256=None;commit_retimed=False
        render_thread_cpu=None
        coalesced_indices=[]
        cpu_timing_enabled=os.environ.get('LUMENWING_RENDER_CPU_TIMES')=='1'
        atlas_tiles = []
        applied_contexts = set()
        def native_metadata():
            current=feed.inflight
            if current is None:raise ValueError('Native Windows frame has no applied source transaction')
            mapping=current.get('window_mapping') or {}
            if args.context==0:mapping=dict(window=0x7fffffff)  # the display window id: input is hit-tested by the source (route_display_input)
            if (not args.source_pid or current.get('source_epoch')!=args.source_pid) or args.context and (
                mapping.get('context')!=args.context or mapping.get('ordered') is not True or mapping.get('width')!=args.width or mapping.get('height')!=args.height):
                raise ValueError('Native Windows frame has no verified actual source window')
            metadata = dict(source='guest',sequence=frame_sequence+1,presentation_sequence=current['sequence'],
                source_epoch=current['source_epoch'],source_token=current['source_token'],source_epoch_verified=True,
                source_commit=current['index'],window_id=mapping['window'],width=args.width,height=args.height,
                stride=args.width*4,flip_y=True,source_alive=source_alive(args.source_pid))
            if atlas:
                # The layout can arrive before a window's first CA transaction.
                metadata['window_tiles'] = [
                    {key: row.get(key, 0) for key in ('window', 'x', 'y', 'width', 'height', 'screen_x', 'screen_y', 'level')}
                    for row in atlas_tiles if row['context'] in applied_contexts
                ]
            return metadata
        if native_presentation:kernel.native_frame_metadata=native_metadata
        def render_hook(uc,address,size,user):
            nonlocal render_start_ns,render_thread_cpu
            # A native fast clock can run between the driver's write and this
            # hook without a Python kernel record. Consume its pending APPLIED
            # marker before recording the draw's start, preserving real order.
            record(dict(kind='native-render-start'))
            if render_start_ns is None:
                render_start_ns=time.monotonic_ns()
                if cpu_timing_enabled:render_thread_cpu=time.thread_time_ns()
            state['native_render_calls']+=1
        kernel.machine.hook_add(UC_HOOK_CODE,render_hook,begin=render_address,end=render_address)
        tree_number=0
        if args.dump_native_tree:
            # C2 measured CARenderShow's x_stream at this native log-emission
            # site in this actual27.2 cache; observer reads only, no register edits.
            stream_site=0x18de87694
            if show_address is None or not show_address<=stream_site<show_address+4096:raise ValueError('Native CARenderShow observer site does not match this cache')
            def tree_hook(uc,address,size,user):
                nonlocal tree_number
                try:
                    base,current=struct.unpack('<QQ',bytes(kernel.read(uc.reg_read(UC_ARM64_REG_SP)+32,16)))
                    if not 0<=current-base<=8*1024*1024:raise ValueError('Native show stream length out of bounds')
                    data=bytes(kernel.read(base,current-base));tree_number+=1
                    (args.out/f'native-tree-{tree_number}.txt').write_bytes(data)
                    first=re.search(rb'^\(layer \[[^\]]+\] \[([^\]]+)\]',data)
                    if first:
                        values=[float(item) for item in first[1].split()]
                        if len(values)==4:state['native_root_bounds']=values
                    state['native_tree_portal_missing']=data.count(b'source layer not found')
                    state['native_tree_dumps']=tree_number
                except Exception as error:state['native_tree_error']=str(error)
            kernel.machine.hook_add(UC_HOOK_CODE,tree_hook,begin=stream_site,end=stream_site)
        open_checks=dict(due=0.0,stop=False,pause=None)
        layout_state={}  # layout text -> serial (a layout seen again keeps its serial)
        def open_path(path,flags,event,*more):
            nonlocal atlas_tiles
            if path=='/codex-live/render-policy' and flags==0 and (coalesce>1 or skip_hidden):
                descriptor=kernel.lowest_descriptor()
                kernel.files[descriptor]=dict(path=path,host=None,directory=False,position=0,
                    handle=io.BytesIO(struct.pack('<I',int(feed.ready_successor()))),access=0)
                event.update(path=path,flags=hex(flags))
                return descriptor,0
            if path=='/codex-live/layout.bin' and flags==0 and args.context==0:
                # The display layout for the driver: magic 'LAYT', serial, count, then per window (bottom to top) source context, x, y, width, height.
                try:layout=json.loads((args.source/'windows.json').read_text())['windows']
                except (OSError,ValueError,KeyError):return 0,2
                rows=[r for r in layout if r['width']>0 and r['height']>0][-64:]
                if atlas:
                    rows = pack_windows(rows[-63:], args.width, args.height)
                    atlas_tiles = rows
                text=json.dumps(rows);serial=layout_state.setdefault(text,len(layout_state)+1)
                data=struct.pack('<III',0x5459414c,serial,len(rows))+b''.join(struct.pack('<IiiII',r['context'],int(r['x']),int(r['y']),int(r['width']),int(r['height'])) for r in rows)
                descriptor=kernel.lowest_descriptor()
                kernel.files[descriptor]=dict(path=path,host=None,directory=False,position=0,handle=io.BytesIO(data),access=0)
                event.update(path=path,flags=hex(flags));return descriptor,0
            if path=='/codex-live/next.bin' and flags==0:
                # The renderer opens this several times a frame. The operator stop file and the source's developer-pause
                # state are host file checks; they are re-read at most every 50 ms (a stop still takes effect then).
                now_checks=time.monotonic()
                if now_checks>=open_checks['due']:
                    open_checks['due']=now_checks+.05;open_checks['stop']=(args.out/'stop-request').exists()
                    open_checks['pause']=source_pause(args.source.parent) if args.source_pid else None
                if open_checks['stop'] and not feed.inflight and not feed.done:feed.finish('operator ended own companion')
                else:feed.pump()
                if args.source_pid and not feed.inflight and not feed.done and not source_alive(args.source_pid):
                    feed.finish('source process ended; saved commits drained')
                    status(source_ended=True)
                status(status='waiting-for-commit' if not feed.inflight and not feed.done else 'running',
                                   next_source_index=feed.index,commits=feed.acknowledged,
                                   source_pause=open_checks['pause'])
                if feed.wait_reason:status(wait_reason=feed.wait_reason)
                event.update(path=path,flags=hex(flags))
                if feed.packet is None:return 0,2 # ENOENT until the complete packet is staged.
                descriptor=kernel.lowest_descriptor()
                kernel.files[descriptor]=dict(path=path,host=None,directory=False,position=0,
                                              handle=io.BytesIO(feed.packet),access=0)
                return descriptor,0
            return original_open(path,flags,event,*more)
        deferred_frames=[]
        def publish_frame(S,pixels):
            """Receipt and status for one native frame, from the state snapshotted at its marker."""
            nonlocal frame_sequence,previous_publish_ns,previous_sha256
            frame_size=args.width*args.height*4
            if len(pixels)!=frame_size:raise ValueError('Native frame byte count differs from the render canvas')
            from arm64_native_present import NativeFrame
            native_frame=isinstance(pixels,NativeFrame)
            if native_frame:
                if not native_presentation or pixels.metadata['presentation_sequence']!=S['seq'] or pixels.metadata['source_commit']!=S['index'] or pixels.metadata['sequence']!=frame_sequence+1:
                    raise ValueError('Direct native frame has no matching source transaction')
                digest=pixels.sha256
            else:digest=hashlib.sha256(pixels).hexdigest() if changed_frames_only else None
            applied_indices=[*S['coalesced'],S['index']]
            if digest is not None and digest==previous_sha256:
                state['unchanged_readbacks']+=1
                return
            frame_sequence+=1
            mapping=S['inflight'].get('window_mapping')
            mapped=bool(mapping and mapping.get('context')==S['context'] and type(mapping.get('window')) is int and mapping['window']>0)
            bounds=S['bounds']
            if bounds and (bounds[0]<0 or bounds[1]<0 or bounds[0]+bounds[2]>args.width or bounds[1]+bounds[3]>args.height):raise ValueError('Actual native root extent exceeds configured render canvas')
            meta=dict(source='guest',kind='native-quartzcore-companion',surface_id=S['context'],window_id=mapping['window'] if mapped else args.window,window_mapped=mapped,
                      sequence=frame_sequence,width=args.width,height=args.height,stride=args.width*4,pixel_format='BGRA',
                      applied_source_commits=applied_indices,
                      native_transparent_target_clear=clear_target,
                      guest_executable=f'Native QuartzCore companion ({args.source_label})',source_context=S['context'],source_commit=S['index'],
                      native_commit_seed=S['seed'],native_render_calls=S['render_calls'],source_directory=str(args.source.resolve()),
                      input_enabled=pixels.input_enabled if native_frame else False,source_window_mapping=mapping,native_root_bounds=bounds,
                      source_pid=args.source_pid,source_pause=source_pause(args.source.parent) if args.source_pid else None,
                      source_token=S['inflight'].get('source_token'),source_executable=S['inflight'].get('source_executable'),
                      source_epoch=S['inflight'].get('source_epoch'),source_epoch_verified=bool(args.source_pid and S['inflight'].get('source_epoch')==args.source_pid),
                      source_design_note=args.source_design_note,
                      window_shape_matches_canvas=bool(mapped and mapping.get('width')==args.width and mapping.get('height')==args.height),
                      frames_per_commit=args.frames_per_commit,configured_native_backing=behind,
                      commit_time_rebased=S['commit_retimed'],frame_transport=state['frame_transport'],
                      address_relocations=dict(stream_header=True,portal_context_offsets=S['inflight'].get('portal_context_offsets',[]),
                                               source_context=S['context'],native_context=state.get('native_context'),external_contexts=S['inflight'].get('external_portal_contexts',[])),
                      renderer=renderer,
                      note='Apple QuartzCore renders the saved source context and any configured backing into a BGRA frame')
            # Publish before computing the diagnostic hash/counts so
            # the viewer can pick up these pixels while receipts are built.
            if native_frame:
                name=f'native-window-{pixels.presenter_pid}-{pixels.metadata["presentation_sequence"]}'
                meta['native_presentation']=dict(presenter_pid=pixels.presenter_pid,presentation_pixels_remained_on_windows=True,
                    sampled_pixels_verified=pixels.sampled_pixels_verified,presentation_sequence=pixels.metadata['presentation_sequence'])
                meta['source_alive']=pixels.metadata.get('source_alive')
            elif publisher is None:
                _,name=write_frame(frames,meta,pixels)
            else:
                name=publisher.publish(meta,pixels)
            published_ns=time.monotonic_ns()
            source_received_ns=S['inflight'].get('source_received_ns')
            source_to_publish=(published_ns-source_received_ns if meta['source_epoch_verified']
                               and type(source_received_ns) is int and 0<source_received_ns<=published_ns else None)
            # With async readback the receipt may wait for the next frame.
            # The marker ends renderer work. Only Windows can time the draw.
            source_to_marker=(S['render_complete_ns']-source_received_ns
                              if source_to_publish is not None and source_received_ns<=S['render_complete_ns'] else None)
            alpha_nonzero=pixels.alpha_nonzero if native_frame else args.width*args.height-pixels[3::4].count(0)
            nonzero=pixels.nonzero if native_frame else len(pixels)-pixels.count(0)
            previous_sha256=digest or hashlib.sha256(pixels).hexdigest()
            receipt=dict(meta,frame=name,sha256=previous_sha256,nonzero=nonzero,
                         deferred_readback=S['deferred_readback'],
                         alpha_nonzero=alpha_nonzero,rgb_nonzero_bytes=nonzero-alpha_nonzero,inputs=S['inflight']['parts'],
                         timing_ns=dict(stage_to_apply=S['applied_ns']-S['staged_ns'] if S['applied_ns'] is not None and S['staged_ns'] is not None else None,
                                        apply_to_render=S['render_start_ns']-S['applied_ns'] if S['render_start_ns'] is not None and S['applied_ns'] is not None else None,
                                        render_to_marker=S['render_complete_ns']-S['render_start_ns'] if S['render_start_ns'] is not None else None,
                                        render_thread_cpu=S['render_cpu_elapsed'],
                                        source_to_render_marker=source_to_marker,
                                        marker_to_publish=published_ns-S['render_complete_ns'],
                                        source_to_publish=source_to_publish,
                                        publish_interval=published_ns-previous_publish_ns if previous_publish_ns is not None else None))
            previous_publish_ns=published_ns
            atomic_json(args.out/f'frame-{frame_sequence}-receipt.json',receipt)
            status(status='frame-published',frames=frame_sequence,last_frame=name,last_sha256=receipt['sha256'],last_source_commit=S['index'],
                   rgb_nonzero_bytes=receipt['rgb_nonzero_bytes'],alpha_nonzero=receipt['alpha_nonzero'],window_mapped=mapped)
        def flush_deferred_frames():
            while deferred_frames:
                snapshot,lazy=deferred_frames.pop(0)
                publish_frame(snapshot,lazy.resolve())
        kernel.native_flush_deferred=flush_deferred_frames
        finishers.append(flush_deferred_frames)
        def record(event):
            nonlocal consumed,pending,last_render_calls,frame_sequence
            nonlocal applied_ns,render_start_ns,previous_publish_ns,previous_sha256,commit_retimed,render_thread_cpu
            original_record(event)
            bridge=getattr(kernel.read,'__self__',None)
            output=getattr(bridge,'streams',{}).get(1,b'')
            if len(output)<=consumed:return
            pending+=bytes(output[consumed:]);consumed=len(output)
            while b'\n' in pending:
                line,pending=pending.split(b'\n',1);text=line.decode('utf8','replace')
                print(text,flush=True)
                with (args.out/'native.log').open('a') as log:log.write(text+'\n')
                if text.startswith('LIVE_APPLIED='):
                    if atlas and feed.inflight:
                        # A mapped popup can precede the first commit with a
                        # root layer. Avoid presenting its empty backing tile.
                        context=feed.inflight['context']
                        if text.rsplit(',',2)[-2]=='1':
                            applied_contexts.add(context)
                        else:
                            applied_contexts.discard(context)
                    applied_ns=time.monotonic_ns()
                    render_start_ns=None
                    render_thread_cpu=None
                    commit_retimed=text.rsplit(',',1)[1]=='1'
                    state['retimed_commits']+=int(commit_retimed)
                elif text.startswith('LIVE_ACK='):
                    feed.ack(int(text.split('=',1)[1]));status(commits=feed.acknowledged)
                    with (args.out/'commits.jsonl').open('a') as log:
                        for entry in feed.events:log.write(json.dumps(entry)+'\n')
                    feed.events.clear()
                elif text.startswith('LIVE_NATIVE_CONTEXT='):state['native_context']=int(text.split('=',1)[1])
                elif text in ('LIVE_NO_DAMAGE','LIVE_NO_ROOT'):coalesced_indices.clear()
                elif text=='LIVE_HIDDEN_SKIP':state['hidden_skips']=state.get('hidden_skips',0)+1
                elif text=='LIVE_IDLE_SKIP':coalesced_indices.clear();state['idle_skips']=state.get('idle_skips',0)+1
                elif text.startswith('LIVE_COALESCED='):
                    sequence=int(text.split('=',1)[1])
                    if not feed.inflight or sequence!=feed.inflight['sequence']:raise ValueError('Coalesced transaction has no native provenance')
                    coalesced_indices.append(feed.inflight['index']);state['coalesced_commits']+=1
                elif text.startswith('LIVE_FRAME='):
                    render_complete_ns=time.monotonic_ns()
                    render_cpu_elapsed=time.thread_time_ns()-render_thread_cpu if render_thread_cpu is not None else None
                    seq,index,context,seed,address=map(int,text.split('=',1)[1].split(','))
                    if cpu_timing_enabled:
                        with (args.out/'native-render-phases.jsonl').open('a') as log:
                            log.write(json.dumps(dict(presentation_sequence=seq,source_commit=index,
                                render_wall_ns=render_complete_ns-render_start_ns if render_start_ns else None,
                                render_thread_cpu_ns=render_cpu_elapsed))+'\n')
                    if not feed.inflight or seq!=feed.inflight['sequence'] or index!=feed.inflight['index'] or args.context and context!=args.context:raise ValueError('Native frame has no matching staged source commit')
                    if state['native_render_calls']<=last_render_calls:raise ValueError('Frame marker without a new actual native CARenderOGLRender entry')
                    last_render_calls=state['native_render_calls']
                    frame_size=args.width*args.height*4
                    pixels=bytes(kernel.read(address,frame_size)) if read_frame is None else read_frame(address,frame_size)
                    snapshot=dict(seq=seq,index=index,context=context,seed=seed,inflight=feed.inflight,staged_ns=feed.staged_ns,
                                  applied_ns=applied_ns,render_start_ns=render_start_ns,render_complete_ns=render_complete_ns,
                                  render_cpu_elapsed=render_cpu_elapsed,render_calls=last_render_calls,commit_retimed=commit_retimed,
                                  coalesced=list(coalesced_indices),bounds=state.get('native_root_bounds'))
                    coalesced_indices.clear()
                    snapshot['deferred_readback']=bool(getattr(pixels,'deferred',False))
                    if snapshot['deferred_readback']:deferred_frames.append((snapshot,pixels));continue
                    publish_frame(snapshot,pixels)
        kernel.open_path=open_path;kernel.record=record
    arm64_ipc.IPCKernel.__init__=install
    def outside(number,frame):
        import arm64_runner
        error=ValueError(f'Companion measurement limit/signal {number}; not a guest failure')
        if arm64_runner.Runner.active is None:raise error
        arm64_runner.Runner.active.stop_from_outside(error)
    signal.signal(signal.SIGTERM,outside);signal.signal(signal.SIGALRM,outside);signal.alarm(args.wall_seconds)
    status(status='running')
    tools='/root/macrun-tools/'
    try:
        if stream_descriptor is not None:
            from arm64_surface_stream import FrameStreamPublisher
            publisher=FrameStreamPublisher(stream_descriptor)
        result=runtime.run_image(root/'NativeQuartzCoreCompanion',library_root=[root,tools+'xcode-system-resources-27.2',tools+'mobiledevice-27.2/root',tools+'os-files-27.2'],
                                       host_bridge=True,shared_cache=str(cache_path),unsigned_pac=True,native_runtime=True,
                                       instructions=10**12,timeout_us=min(args.wall_seconds,172800)*1000000,memory_mb=4096)
    except Exception as error:
        result=getattr(error,'result',None) or {};result.setdefault('error',str(error));result.setdefault('status','blocked')
    finally:
        signal.alarm(0)
        for finish in finishers:
            try:finish()
            except Exception as error:result_error=str(error);print('NATIVE COMPANION deferred frame failed',result_error,flush=True)
        if publisher is not None:publisher.close()
        if source_waiter is not None:
            atomic_json(args.out/'native-source-wait.json',source_waiter.report())
            source_waiter.close()
    atomic_json(args.out/'trace.json',result)
    passed=result.get('status')=='completed' and result.get('exitCode')==42
    driver_stops={96:'packet header truncated',97:'packet magic/version invalid',98:'packet sequence/dimensions/count mismatch',99:'source context changed',
                  100:'attachment kind/size invalid',101:'guest allocation failed',102:'attachment truncated',103:'inline packet unsupported or malformed',
                  104:'out-of-line stream malformed',105:'named memory entry failed',106:'attachment kind unsupported',107:'native Mach send failed',
                  108:'native commit seed did not advance',109:'native render update unavailable',110:'retained shared source pages exceeded512MiB budget',
                  111:'native backdrop symbols unavailable',112:'native backdrop context unavailable',113:'native backdrop renderContext unavailable',
                  114:'portal relocation table malformed',115:'portal relocation field differs from original source context',116:'real IOSurface symbols unavailable',
                  117:'surface record malformed',118:'real IOSurfaceCreate refused the source shape',119:'the new surface has a different row size or is too small',120:'real IOSurfaceCreateMachPort failed',121:'sync request right could not be made',122:'coalescing readiness reply truncated',123:'native render update seed accessor unavailable',124:'original native region functions unavailable',125:'original native region query failed'}
    status(status='completed' if passed else 'stopped',guest_status=result.get('status'),exit_code=result.get('exitCode'),error=result.get('error'),finished=time.time(),
           capture_blob_cache=dict(feed.blob_stats,retained_bytes=feed.blob_bytes,limit_bytes=feed.blob_limit))
    if result.get('exitCode') in driver_stops:status(driver_stop=driver_stops[result['exitCode']])
    print('NATIVE COMPANION',json.dumps(state),flush=True)
    return 0 if passed else 2
if __name__=='__main__':sys.exit(main())
