"""Launching an embedded XPC service as a real child process, on the first lookup of its name. Opt-in: child tasks must be on.

A real launchd holds a service's receive right before the service runs: a client can look the name up and send at once, and the service
takes the right, with whatever waits in it, when it checks in. So does this. The executable comes from the service's real bundle, unmodified.

Only names in LUMENWING_LAUNCH_SERVICES (comma separated) launch. Each child is another guest of about 800 MB, and real Xcode looks up other embedded services on its way to its window
(measured on r61: com.apple.ViewBridgeAuxiliary), which it goes on without when they are unavailable. Any other name gets the same unavailable answer as before.

The whole XPCService dictionary goes to the service, so real libxpc in the service enforces _AllowedClients itself, through real code-signing evaluation of its client: measured in the rehearsal, with
_xpc_support_evaluate_connection. Nothing here answers that check for it. _RoleAccount is launchd's alone and is not applied: this guest runs everything as root, so a service runs as root whichever role it names.
"""
import os,plistlib
from arm64_process import ExecRequest,_CURRENT_PROCESS


def service_environment(name,inherited):
    """What launchd gives a service. XPC_SERVICE_NAME and XPC_FLAGS are real launchd's names; the rest is inherited from this guest's own environment, which is an inference about what such a service reads."""
    env=dict(inherited)
    env.update(XPC_SERVICE_NAME=name,XPC_FLAGS='0x0')
    return env


def start(launchd,name,guest,host,argv,environment,xpcservice):
    """Hold the receive right as launchd does, and start the real executable. In the forked child, spawn_child raises ExecRequest, and it leaves through the normal exec path."""
    k=launchd.kernel
    known=launchd.__dict__.setdefault('launched_services',{})
    port=k.new_port('guest',receive=True,send=True,checked_in=True);k._port(port)
    known[name]=dict(port=port,path=guest,checked_in=False,xpcservice=xpcservice)
    launchd.services[name]=port
    event=dict(kind='bootstrap',action='launch service',name=name,path=guest);k.record(event)
    _CURRENT_PROCESS.get().spawn_child(0,ExecRequest(host,guest,argv,environment),event)
    known[name]['pid']=event.get('childPid')
    return port


def allowed(launchd,name):
    if name not in os.environ.get('LUMENWING_LAUNCH_SERVICES','').split(','):return False
    process=_CURRENT_PROCESS.get()
    return process is not None and process.spawn_children


def daemon_plist(kernel,name):
    """The real launchd plist claiming this Mach name, or None. Usually the file has the name's own name. The real icon agent's does not: com.apple.iconservices is claimed by com.apple.iconservices.iconservicesagent.plist, so the folder is read as launchd reads it, by what each plist claims."""
    # Both folders real launchd loads system daemons from: Apple's own, and /Library/LaunchDaemons, where installed software puts its daemons
    # (real CoreSimulator names that folder for simdiskimaged, 2026-11-29).
    for guest in ('/System/Library/LaunchDaemons','/Library/LaunchDaemons'):
        folder=kernel.host_path(guest)
        if folder is None or not os.path.isdir(folder):continue
        named=os.path.join(folder,f'{name}.plist')
        if os.path.isfile(named):return named
        for entry in sorted(os.listdir(folder)):
            if not entry.endswith('.plist'):continue
            path=os.path.join(folder,entry)
            with open(path,'rb') as stream:job=plistlib.load(stream)
            if name in job.get('MachServices',{}):return path
    return None


def job_claims_event(launchd,pid,stream):
    """Whether the launched daemon with this pid has this event stream under LaunchEvents in its real plist."""
    for name,entry in launchd.__dict__.get('launched_services',{}).items():
        if entry.get('pid')!=pid:continue
        plist=daemon_plist(launchd.kernel,name)
        if plist is None:return False
        with open(plist,'rb') as file:return stream in plistlib.load(file).get('LaunchEvents',{})
    return False


def launch_daemon(launchd,name):
    """A real system daemon, from its real launchd plist, on the first lookup of a name that plist claims. The port, or None if it is not on the list or has no plist here. _RoleAccount-like settings, UserName here, are not applied: this guest runs everything as root."""
    k=launchd.kernel
    known=launchd.__dict__.get('launched_services',{})
    if name in known:return known[name]['port']
    if not allowed(launchd,name):return None
    plist=daemon_plist(k,name);runtime=None
    if plist is None:
        # Opt-in, LUMENWING_RUNTIME_DAEMONS=<guest path of a simulator runtime's RuntimeRoot>: a daemon this Mac view lacks is taken from that
        # runtime, and runs as a simulator process (DYLD_ROOT_PATH). First for notifyd: the extracted macOS files hold none, and real
        # CoreSimulatorService's device boot ends at "Unable to register for darwin notifications" without it (measured 2026-11-30). The Darwin
        # notification protocol is libnotify's on both systems. INFERENCE: the runtime's notifyd serves Mac clients as the Mac's would.
        runtime=os.environ.get('LUMENWING_RUNTIME_DAEMONS')
        found=k.host_path(runtime.rstrip('/')+'/System/Library/LaunchDaemons') if runtime else None
        if found:
            for entry in sorted(os.listdir(found)):
                if not entry.endswith('.plist'):continue
                with open(os.path.join(found,entry),'rb') as stream:candidate=plistlib.load(stream)
                if name in candidate.get('MachServices',{}):plist=os.path.join(found,entry);break
        if plist is None:return None
    with open(plist,'rb') as stream:job=plistlib.load(stream)
    if name not in job.get('MachServices',{}):raise ValueError(f'launchd plist for {name} does not claim that name: {sorted(job.get("MachServices",{}))}')
    arguments=job.get('ProgramArguments') or [job['Program']]
    if runtime is not None:
        arguments=[runtime.rstrip('/')+arguments[0]]+list(arguments[1:])
        job.setdefault('EnvironmentVariables',{})['DYLD_ROOT_PATH']=runtime.rstrip('/')
        from arm64_launchd import SIM_LAUNCHD_NAME
        job['EnvironmentVariables']['XPC_SIMULATOR_LAUNCHD_NAME']=SIM_LAUNCHD_NAME # its launchd requests come to this launchd
    host=k.host_path(arguments[0])
    if host is None or not os.path.isfile(host):raise ValueError(f'daemon {name}: no executable at {arguments[0]}')
    # A job's other names: real launchd holds a receive right for each before the job runs, and runs the job once. Real lsd's plist claims 13. Each is taken when the job checks in to that name, and clients may look any of them up meanwhile.
    k_known=launchd.__dict__.setdefault('launched_services',{})
    siblings=[other for other in job['MachServices'] if other!=name and other not in k_known]
    for other in siblings:
        port=k.new_port('guest',receive=True,send=True,checked_in=True);k._port(port)
        k_known[other]=dict(port=port,path=arguments[0],checked_in=False,xpcservice={});launchd.services[other]=port
    port=start(launchd,name,arguments[0],host,tuple(arguments),dict(job.get('EnvironmentVariables',{})),{})
    for other in siblings:k_known[other]['pid']=k_known[name].get('pid')
    return port


def submit_job(launchd,job):
    """launchd SubmitJob (legacy launch_msg, routine 100): a job a real client hands launchd, as real CoreSimulatorService does to boot a device
    (measured 2026-11-30: Label com.apple.CoreSimulator.SimDevice.<UUID>, Program simulator-trampoline, ProgramArguments ending in the runtime's
    launchd_sim and the device's launchd_bootstrap.plist, one MachService of the label's name). Started at once, as LaunchOnlyOnce with no
    keep-alive conditions; each MachService is held for the job to check in to, as for a daemon. Only with child tasks enabled."""
    k=launchd.kernel
    process=_CURRENT_PROCESS.get()
    if process is None or not process.spawn_children:raise ValueError(f"SubmitJob {job.get('Label')!r} needs child tasks (LUMENWING_SPAWN_CHILDREN=1)")
    label=job['Label'];names=list(job.get('MachServices',{})) or [label]
    arguments=list(job.get('ProgramArguments') or [job['Program']])
    guest=job.get('Program') or arguments[0]
    host=k.host_path(guest)
    if host is None or not os.path.isfile(host):raise ValueError(f'SubmitJob {label}: no executable at {guest}')
    known=launchd.__dict__.setdefault('launched_services',{})
    if any(name in known for name in names):raise ValueError(f'SubmitJob {label}: a job already holds one of {names}')
    launchd.__dict__.setdefault('submitted_jobs',{})[label]=dict(job=job,names=names)
    for other in names[1:]:
        port=k.new_port('guest',receive=True,send=True,checked_in=True);k._port(port)
        known[other]=dict(port=port,path=guest,checked_in=False,xpcservice={});launchd.services[other]=port
    port=start(launchd,names[0],guest,host,tuple(arguments),dict(job.get('EnvironmentVariables',{})),{})
    for other in names[1:]:known[other]['pid']=known[names[0]].get('pid')
    launchd.submitted_jobs[label]['pid']=known[names[0]].get('pid')
    return port


def launch(launchd,name,service):
    """The port a client gets for this service, or None if it cannot be launched here."""
    k=launchd.kernel
    known=launchd.__dict__.setdefault('launched_services',{})
    if name in known:return known[name]['port']
    if not allowed(launchd,name):return None
    bundle=service['bundle']
    host_bundle=k.host_path(bundle)
    if host_bundle is None:raise ValueError(f'XPC service {name}: bundle {bundle} has no host path')
    with open(os.path.join(host_bundle,'Contents','Info.plist'),'rb') as stream:info=plistlib.load(stream)
    guest=f"{bundle}/Contents/MacOS/{info['CFBundleExecutable']}"
    host=k.host_path(guest)
    if host is None or not os.path.isfile(host):raise ValueError(f'XPC service {name}: no executable at {guest}')
    return start(launchd,name,guest,host,(guest,),service_environment(name,getattr(k,'guest_environment',None) or {}),info.get('XPCService',{}))
