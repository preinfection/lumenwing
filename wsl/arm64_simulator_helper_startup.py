"""Opt-in native helper startup during bootstatus, on the root's normal poll path."""
import json,os,shlex,time,uuid
from pathlib import Path
from types import SimpleNamespace

def configure(process,environment):
    if os.environ.get('LUMENWING_SIM_HELPERS_DURING_BOOT')!='1' or process is None:return None
    if not process.spawn_children or process.child_report is not None:return None
    if Path(process.kernel.main_path or '').name!='simctl' and os.environ.get('LUMENWING_NATIVE_ASYNC_BOOT','0')=='0':return None
    from guest_debugger import allows_handler_reload
    if (os.environ.get('LUMENWING_LIVE_RELOAD')!='0' and not allows_handler_reload(process.kernel)) or os.environ.get('LUMENWING_ALLOW_STATE_QUERY')!='0':raise ValueError('Early simulator helpers require disabled source reload and executable queries')
    config=json.loads(os.environ['LUMENWING_SIM_HELPERS']);device=str(uuid.UUID(config['device'])).upper()
    kinds=config['kinds']
    if config['device']!=device or not isinstance(kinds,list) or len(kinds)!=len(set(kinds)) or not set(kinds)<=set(('frame','hid')):raise ValueError('Simulator helper configuration is invalid')
    from arm64_boot_client_identity import validate_boot_client
    validate_boot_client(process.kernel.main_path or '',shlex.split(os.environ.get('LUMENWING_GUEST_ARGS','')),device)
    live=getattr(process.kernel,'live_session',None);folder=Path(os.environ['LUMENWING_LIVE_DIR'])
    if live is None or live.owner_pid!=os.getpid() or Path(live.folder)!=folder or not folder.is_absolute() or not folder.is_dir():raise ValueError('Simulator helper live-folder owner is invalid')
    developer=environment.get('DEVELOPER_DIR') if environment else None
    if not isinstance(developer,str) or not developer or not Path(developer).is_dir():raise ValueError('Simulator helper developer directory is missing')
    registry=Path(os.environ['LUMENWING_PROC_REGISTRY'])
    if not registry.is_dir() or registry.parent!=folder.parent:raise ValueError('Simulator helper registry is outside its owning run')
    previous=process.__dict__.get('_boot_simulator_helpers')
    if previous is not None:
        if (previous.owner!=os.getpid() or previous.kernel is not process.kernel or previous.registry!=registry
                or previous.manager.device!=device or previous.kinds!=tuple(kinds) or previous.manager.environment!=dict(environment)):
            raise ValueError('Simulator helper startup image or configuration changed')
        return previous
    from arm64_service_helpers import SimulatorHelpers
    state=SimpleNamespace(owner=os.getpid(),group=os.getpgrp(),kernel=process.kernel,kinds=tuple(kinds),registry=registry,manager=SimulatorHelpers(folder,config,environment),started=False,busy=False,next_check=0)
    with (folder/'helper-startup-policy.json').open('x') as f:json.dump(dict(at=time.time(),owner=state.owner,group=state.group,device=device,kinds=kinds,policy='during native boot after live render and backboard providers',native_messages_injected=0),f)
    process._boot_simulator_helpers=state
    return state

def providers_ready(registry,group):
    wanted={'SimRenderServer','backboardd'};found=set()
    for index,p in enumerate(registry.iterdir()):
        if index>=4096:raise ValueError('Simulator provider registry exceeds bounds')
        if not p.name.isdecimal():continue
        try:
            with p.open() as f:text=f.read(8193)
            if len(text)>8192:raise ValueError('Simulator provider path exceeds bounds')
            name=Path(text.strip()).name
            if name not in wanted:continue
            folder=Path('/proc')/p.name
            if folder.stat().st_uid!=os.geteuid():continue
            a=(folder/'stat').read_text().rsplit(')',1)[1].split()
            if int(a[2])!=group or a[0] in 'XZ':continue
            b=(folder/'stat').read_text().rsplit(')',1)[1].split()
            if a[19]!=b[19] or int(b[2])!=group or b[0] in 'XZ' or p.read_text()!=text:continue
            found.add(name)
        except (FileNotFoundError,ProcessLookupError):continue
    return found==wanted

def poll(process,after_exit=False,require_providers=False):
    state=process.__dict__.get('_boot_simulator_helpers')
    if state is None or state.busy or state.owner!=os.getpid() or state.group!=os.getpgrp():return
    if process.child_report is not None or process.kernel is not state.kernel:return
    if not after_exit:
        import arm64_runner
        runner=arm64_runner.Runner.active
        if runner is None or runner.machine is not process.kernel.machine or runner.in_emulation:return
    if not state.started and (not after_exit or require_providers):
        now=time.monotonic()
        if now<state.next_check:return
        state.next_check=now+.5
        if not providers_ready(state.registry,state.group):return
    state.started=True;state.busy=True
    try:state.manager.poll(process)
    finally:state.busy=False
