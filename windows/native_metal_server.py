"""Authenticated local graphics sessions using the actual Windows Vulkan driver."""
import argparse,ctypes as c,hmac,json,os,secrets,socket,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_rpc import RemoteExecutor,receive_exact
from arm64_surface_stream import local_stream_host
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--library',required=True,type=Path);p.add_argument('--descriptor',required=True,type=Path)
p.add_argument('--cache',required=True,type=Path);p.add_argument('--host',required=True)
p.add_argument('--dll-directory',action='append',default=[])
p.add_argument('--native-viewer-library',type=Path);p.add_argument('--presentation-log',type=Path)
p.add_argument('--timing-descriptor-base',type=Path);p.add_argument('--input-stream-descriptor',type=Path)
p.add_argument('--input-log',type=Path);p.add_argument('--snapshot-directory',type=Path)
p.add_argument('--dark-window-chrome',action='store_true')
p.add_argument('--window-icon',type=Path)
p.add_argument('--timings',type=Path,help='Record native Windows operation timings, separately from rendered FPS')
p.add_argument('--native-dispatch-library',type=Path)
p.add_argument('--zstd-library',type=Path,help='Lossless compression for large graphics replies')
p.add_argument('--gpu-presentation',action='store_true',help='Experimental Vulkan swapchain presentation; retains diagnostic readback')
p.add_argument('--multiple-clients',action='store_true',help='Headless simulator workers: separate executor and resource ownership for every connection')
p.add_argument('--max-clients',type=int,default=8,help='Simultaneous headless connections, including authenticating peers (1..32)')
args=p.parse_args();local_stream_host(args.host)
if not 1<=args.max_clients<=32:p.error('Maximum clients must be 1..32')
if args.multiple_clients and (args.native_viewer_library or args.gpu_presentation):p.error('Multiple clients require headless graphics; native windows retain their single-client owner')
if args.gpu_presentation:
    if not args.native_viewer_library:p.error('GPU presentation requires its native window')
    os.environ['LUMENWING_GPU_PRESENTATION']='1'
if args.native_viewer_library and not args.presentation_log:p.error('Native window presentation requires its own log')
if os.name!='nt':raise SystemExit('Native Windows Metal server must run on Windows')
directories=[os.add_dll_directory(path) for path in args.dll_directory]
native=c.CDLL(str(args.library.resolve()));presenter=None
codec=None
if args.zstd_library:
    from arm64_zstd import Zstandard
    codec=Zstandard(args.zstd_library.resolve())
if args.native_viewer_library:
    from native_frame_presenter import NativePresenter
    if args.window_icon:
        # Give the Xcode host its own taskbar group, separate from other Python windows.
        set_app_id=c.WinDLL('shell32').SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes=[c.c_wchar_p];set_app_id.restype=c.c_long
        if set_app_id('Lumenwing.Xcode')<0:raise RuntimeError('Failed to set Xcode taskbar identity')
    presenter=NativePresenter(args.native_viewer_library,args.presentation_log,timing_base=args.timing_descriptor_base,
        input_descriptor=args.input_stream_descriptor,input_log=args.input_log,snapshot_dir=args.snapshot_directory,gpu_library=native if args.gpu_presentation else None,dark=args.dark_window_chrome,window_icon=args.window_icon)
dispatcher=None
if args.native_dispatch_library and not args.multiple_clients:
    from native_metal_dispatch import NativeDispatch
    dispatcher=NativeDispatch(args.native_dispatch_library,native)
executor=None if args.multiple_clients else RemoteExecutor(native,'vulkan-1.dll',args.cache,frame_presenter=presenter,profile=bool(args.timings),dispatcher=dispatcher)
session_timings=[]
def new_session():
    from native_metal_sessions import OwnedSession
    # ctypes stores mutable ABI declarations on function objects. Give each
    # executor its own CDLL wrapper as well as its own native handle inventory.
    library=c.CDLL(str(args.library.resolve()));drawing=None
    try:
        if args.native_dispatch_library:
            from native_metal_dispatch import NativeDispatch
            drawing=NativeDispatch(args.native_dispatch_library,library)
        session=RemoteExecutor(library,'vulkan-1.dll',args.cache,profile=bool(args.timings),dispatcher=drawing)
        return OwnedSession(session,drawing,lambda finished:session_timings.append(finished.timings) if args.timings else None)
    except BaseException:
        if drawing:drawing.close()
        raise
token=secrets.token_bytes(32)
try:
    with socket.socket() as listener:
        listener.bind((args.host,0));listener.listen(4)
        config=dict(version=1,host=args.host,port=listener.getsockname()[1],token=token.hex())
        if args.multiple_clients:config.update(multiple_clients=True,max_clients=args.max_clients)
        if codec is not None:config['compression']='zstd'
        args.descriptor.parent.mkdir(parents=True,exist_ok=True)
        temporary=args.descriptor.with_suffix('.tmp');temporary.write_text(json.dumps(config));os.replace(temporary,args.descriptor)
        print('Native graphics session ready',flush=True)
        if args.multiple_clients:
            from native_metal_sessions import serve_sessions
            serve_sessions(listener,token,new_session,codec=codec,max_clients=args.max_clients,
                on_error=lambda error:print('Native graphics client failed:',type(error).__name__,str(error),file=sys.stderr,flush=True))
        else:
            while True:
                peer,address=listener.accept();peer.settimeout(30)
                try:
                    supplied=receive_exact(peer,32)
                    if hmac.compare_digest(supplied,token):break
                except (OSError,EOFError):pass
                peer.close()
            with peer:
                from native_metal_sessions import serve_peer
                serve_peer(peer,executor,codec)
finally:
    if executor is not None:executor.close()
    if presenter:presenter.close()
    if dispatcher:dispatcher.close()
    if args.timings:
        args.timings.write_text(json.dumps(dict(native_windows_operation_timings=executor.timings if executor is not None else {},
            native_headless_session_timings=session_timings,
            native_window_phase_timings=presenter.phase_timings if presenter else {},
            units=['calls','total_ns','maximum_ns'],live_fps_evidence=False),indent=2))
