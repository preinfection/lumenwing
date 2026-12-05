"""Start the real trust daemon early for an explicitly bound simulator boot."""
import json,os,shlex,time,uuid
from pathlib import Path

FLAG='LUMENWING_PRESTART_NATIVE_TRUST'
DEVICE='LUMENWING_PRESTART_TRUST_DEVICE'
BOOT_PATH='LUMENWING_PRESTART_TRUST_BOOT_PATH'
CORE='com.apple.CoreSimulator.CoreSimulatorService'
TRUST='com.apple.trustd'

def maybe_prestart(launchd,name):
    if name!=CORE or os.environ.get(FLAG,'0')=='0':return None
    if os.environ[FLAG]!='1':raise ValueError('Invalid native trust startup option')
    from arm64_process import _CURRENT_PROCESS
    process=_CURRENT_PROCESS.get()
    if process is None or process.child_report is not None:return None
    if process.kernel is not launchd.kernel or not process.spawn_children or process.world is None:raise ValueError('Native trust startup requires the owning root broker')
    device=os.environ.get(DEVICE,'');expected=os.environ.get(BOOT_PATH,'')
    try:canonical=str(uuid.UUID(device)).upper()
    except ValueError:raise ValueError('Native trust startup device binding is invalid') from None
    if device!=canonical or not Path(expected).is_absolute():raise ValueError('Native trust startup binding is incomplete')
    from arm64_boot_client_identity import validate_boot_client
    validate_boot_client(launchd.kernel.main_path or '',shlex.split(os.environ.get('LUMENWING_GUEST_ARGS','')),device,expected_path=expected)
    from guest_debugger import allows_handler_reload
    if (os.environ.get('LUMENWING_LIVE_RELOAD')!='0' and not allows_handler_reload(launchd.kernel)) or os.environ.get('LUMENWING_ALLOW_STATE_QUERY')!='0':raise ValueError('Native trust startup requires immutable source and disabled executable queries')
    folder=Path(os.environ.get('LUMENWING_LIVE_DIR',''));registry=Path(os.environ.get('LUMENWING_PROC_REGISTRY',''));live=getattr(launchd.kernel,'live_session',None)
    if live is None or live.owner_pid!=os.getpid() or Path(live.folder)!=folder or not folder.is_absolute() or not folder.is_dir() or folder.is_symlink():raise ValueError('Native trust startup live owner differs')
    if not registry.is_dir() or registry.is_symlink() or registry.resolve().parent!=folder.resolve().parent:raise ValueError('Native trust startup registry is outside this run')
    previous=launchd.__dict__.get('_native_trust_prestarted')
    if previous is not None:
        from owned_child_cleanup import identity
        current=identity(previous['child'])
        if previous['owner']!=os.getpid() or previous['device']!=device or current is None or current['start']!=previous['start_ticks'] or current['boot']!=previous['boot_id'] or current['parent']!=os.getpid():raise ValueError('Prestarted native trust daemon identity changed')
        state=Path('/proc',str(previous['child']),'stat').read_text().rsplit(')',1)[1].split()[0]
        if state in 'XZ':raise ValueError('Prestarted native trust daemon ended')
        return previous
    target=folder/'prestarted-native-trust.json'
    if target.exists() or target.is_symlink():raise FileExistsError('Native trust startup receipt already exists')
    if TRUST not in os.environ.get('LUMENWING_LAUNCH_SERVICES','').split(','):raise ValueError('Native trust daemon is not admitted by this run')
    from arm64_service_launch import launch_daemon
    port=launch_daemon(launchd,TRUST)
    entry=launchd.__dict__.get('launched_services',{}).get(TRUST)
    if port is None or entry is None or entry.get('path')!='/usr/libexec/trustd':raise ValueError('Native trust daemon launch did not identify its real executable')
    pid=entry.get('pid');child=process.children.get(pid)
    from owned_child_cleanup import identity
    pin=identity(pid) if type(pid) is int else None
    if child is None or pin is None or child.get('host_identity')!=pin or pin['parent']!=os.getpid() or pin['start']!=entry.get('start_ticks'):raise ValueError('Native trust daemon child birth differs')
    state=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[0]
    if state in 'XZ':raise ValueError('Native trust daemon ended during startup')
    receipt=dict(at=time.time(),owner=os.getpid(),device=device,child=pid,start_ticks=pin['start'],boot_id=pin['boot'],path=entry['path'],before_service=CORE,native_daemon_start_requested=True,native_daemon_ready=False,signature_checks_skipped=False)
    target=folder/'prestarted-native-trust.json'
    with target.open('x') as stream:json.dump(receipt,stream)
    launchd._native_trust_prestarted=receipt
    return receipt
