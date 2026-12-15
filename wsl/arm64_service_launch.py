"""Launching an embedded XPC service as a real child process, on the first lookup of its name. Opt-in: child tasks must be on.

A real launchd holds a service's receive right before the service runs: a client can look the name up and send at once, and the service
takes the right, with whatever waits in it, when it checks in. So does this. The executable comes from the service's real bundle, unmodified.

Only names in LUMENWING_LAUNCH_SERVICES (comma separated) launch. Each child is another guest of about 800 MB, and real Xcode looks up other embedded services on its way to its window
(measured on r61: com.apple.ViewBridgeAuxiliary), which it goes on without when they are unavailable. Any other name gets the same unavailable answer as before.

The whole XPCService dictionary goes to the service, so real libxpc in the service enforces _AllowedClients itself, through real code-signing evaluation of its client: measured in the rehearsal, with
_xpc_support_evaluate_connection. Nothing here answers that check for it. _RoleAccount is launchd's alone and is not applied: this guest runs everything as root, so a service runs as root whichever role it names.
"""
import os,plistlib
from arm64_process import ExecRequest,ProcessSupport,_CURRENT_PROCESS


def service_environment(name,inherited):
    """What launchd gives a service. XPC_SERVICE_NAME and XPC_FLAGS are real launchd's names; the rest is inherited from this guest's own environment, which is an inference about what such a service reads."""
    env=dict(inherited)
    env.update(XPC_SERVICE_NAME=name,XPC_FLAGS='0x0')
    if (name == 'com.apple.CoreSimulator.CoreSimulatorService'
            and os.environ.get('LUMENWING_CORE_SIM_DIRECT_PREFERENCES') == '1'):
        # Let Apple's own NSUserDefaults open its suite plist when this host
        # has no cfprefsd. The numeric preference still arms the native watchdog.
        env['__CFPREFERENCES_AVOID_DAEMON'] = '1'
    return env


def start(launchd,name,guest,host,argv,environment,xpcservice):
    """Hold the receive right as launchd does, and start the real executable. In the forked child, spawn_child raises ExecRequest, and it leaves through the normal exec path."""
    from arm64_prestart_native_trust import maybe_prestart
    maybe_prestart(launchd,name)
    k=launchd.kernel
    known=launchd.__dict__.setdefault('launched_services',{})
    port=k.new_port('guest',receive=True,send=True,checked_in=True);k._port(port)
    known[name]=dict(port=port,path=guest,checked_in=False,xpcservice=xpcservice)
    launchd.services[name]=port
    event=dict(kind='bootstrap',action='launch service',name=name,path=guest);k.record(event)
    _CURRENT_PROCESS.get().spawn_child(0,ExecRequest(host,guest,argv,environment),event)
    known[name]['pid']=event.get('childPid')
    with open(f"/proc/{known[name]['pid']}/stat") as stream:
        known[name]['start_ticks']=int(stream.read().rsplit(')',1)[1].split()[19])
    from arm64_prestart_native_sim_io import maybe_prestart as maybe_prestart_io
    maybe_prestart_io(launchd,name,guest)
    return port

def remove_submitted_job(launchd,label,wait=False):
    """Remove a registered legacy job and request termination of its exact child."""
    import signal
    jobs=launchd.__dict__.get('submitted_jobs',{})
    job=jobs.get(label)
    if job is None:return 3 # ESRCH: Mach service registration alone is not a job.
    process=_CURRENT_PROCESS.get()
    pid=job.get('pid')
    if process is None or process.kernel is not launchd.kernel or pid not in process.children:
        raise ValueError(f'RemoveJob {label!r} does not identify an owned child')
    child=process.children[pid]
    program=job['job'].get('Program') or (job['job'].get('ProgramArguments') or [None])[0]
    if child['path']!=program:
        raise ValueError(f'RemoveJob {label!r} child executable differs from its submission')
    known=launchd.__dict__.get('launched_services',{})
    entries=[]
    for name in job['names']:
        entry=known.get(name)
        if entry is None or entry.get('pid')!=pid or launchd.services.get(name)!=entry['port']:
            raise ValueError(f'RemoveJob {label!r} service ownership changed')
        port=launchd.kernel.ports.get(entry['port'])
        if port is not None and port['kind']=='guest' and port.get('receive') and (port.get('server_held') or port.get('in_transit') or port.get('pdrequest')):
            raise ValueError(f'RemoveJob {label!r} service receive ownership is not held by launchd')
        entries.append((name,entry))
    # A still-waitable direct child plus a pidfd prevents a reused numeric PID
    # from receiving the signal. Older live job records predate start_ticks;
    # they must also pass the parent, group, waitability and executable checks.
    def stat():
        with open(f'/proc/{pid}/stat') as stream:
            return stream.read().rsplit(')',1)[1].split()
    before=stat()
    if int(before[1])!=os.getpid() or int(before[2])!=os.getpgrp():
        raise ValueError(f'RemoveJob {label!r} child is outside its owning process group')
    for name,entry in entries:
        if entry.get('start_ticks',int(before[19]))!=int(before[19]):
            raise ValueError(f'RemoveJob {label!r} child start identity changed')
    descriptor=os.pidfd_open(pid,0)
    try:
        after=stat()
        if before[19]!=after[19]:raise ValueError(f'RemoveJob {label!r} PID was reused')
        ended=os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
        if ended is None:signal.pidfd_send_signal(descriptor,signal.SIGTERM,None,0)
    finally:
        os.close(descriptor)
    if wait:
        import time
        deadline=time.monotonic()+30
        while os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT) is None:
            if time.monotonic()>=deadline:raise ValueError(f'RemoveJob {label!r} is still waiting for its child to terminate')
            world=getattr(launchd.kernel,'task_world',None)
            if world is not None:world.poll()
            time.sleep(.005)
    for name,entry in entries:
        port_name=entry['port'];port=launchd.kernel.ports.get(port_name)
        if port is not None and port['kind']=='guest' and port.get('receive'):
            # A removed job can never check in to a launchd-held receive right.
            # Use the kernel's ordinary destruction path so queued send-once
            # replies receive their Mach notification and descriptors release
            # their real rights. A different live service is left untouched.
            if port.get('server_held') or port.get('in_transit') or port.get('pdrequest'):
                raise ValueError(f'RemoveJob {label!r} service receive ownership is not held by launchd')
            launchd.kernel.remove_port(port_name,port)
            if launchd.kernel.ports.get(port_name) is port and port['kind']=='dead' and port.get('urefs',0):
                error=launchd.kernel.port_deallocate(launchd.kernel.SELF,port_name)
                if error:raise ValueError(f'RemoveJob {label!r} could not release its dead service reference: {error}')
        del known[name]
        del launchd.services[name]
    del jobs[label]
    launchd.kernel.record(dict(kind='bootstrap',action='RemoveJob',label=label,pid=pid,start_ticks=int(before[19])))
    return 0


def allowed(launchd,name):
    if name not in os.environ.get('LUMENWING_LAUNCH_SERVICES','').split(','):return False
    process=_CURRENT_PROCESS.get()
    return process is not None and process.spawn_children


def daemon_plists(kernel,guest):
    """Enumerate one overlaid daemon directory; earlier files shadow names."""
    folder=kernel.host_path(guest)
    if folder is None or not os.path.isdir(folder):return
    seen=set()
    for directory in kernel.view_directories(guest,folder):
        for entry in sorted(os.listdir(directory)):
            if entry in seen:continue
            seen.add(entry)
            if entry.endswith('.plist'):yield os.path.join(directory,entry)

def daemon_plist(kernel,name):
    """The real launchd plist claiming this Mach name, or None. Usually the file has the name's own name. The real icon agent's does not: com.apple.iconservices is claimed by com.apple.iconservices.iconservicesagent.plist, so the folder is read as launchd reads it, by what each plist claims."""
    # Both folders real launchd loads system daemons from: Apple's own, and /Library/LaunchDaemons, where installed software puts its daemons
    # (real CoreSimulator names that folder for simdiskimaged, 2026-11-29).
    # A login session may publish local testing services from an agent
    # with the same filename as a separate remote system daemon.
    for guest in ('/System/Library/LaunchDaemons','/Library/LaunchDaemons',
                  '/System/Library/LaunchAgents','/Library/LaunchAgents'):
        named=kernel.host_path(guest+'/'+name+'.plist')
        if named is not None and os.path.isfile(named):
            with open(named,'rb') as stream:job=plistlib.load(stream)
            if name in job.get('MachServices',{}):return named
        for path in daemon_plists(kernel,guest):
            if path==named:continue
            with open(path,'rb') as stream:job=plistlib.load(stream)
            if name in job.get('MachServices',{}):return path
    return None


def job_claims_event(launchd,pid,stream):
    """Only the launched job can claim event streams declared by its plist."""
    for name,entry in launchd.__dict__.get('launched_services',{}).items():
        if entry.get('pid')!=pid:continue
        plist=daemon_plist(launchd.kernel,name)
        if plist is None:continue
        with open(plist,'rb') as file:job=plistlib.load(file)
        if stream in job.get('LaunchEvents',{}):return True
        # remoted delivers RemoteServices using this event stream. A local
        # session has no remote peers, so there is no event to enqueue.
        if stream=='com.apple.remoted.service' and job.get('RemoteServices'):return True
    return False


def launch_daemon(launchd,name):
    """A real system daemon, from its real launchd plist, on the first lookup of a name that plist claims. The port, or None if it is not on the list or has no plist here. _RoleAccount-like settings, UserName here, are not applied: this guest runs everything as root."""
    k=launchd.kernel
    known=launchd.__dict__.get('launched_services',{})
    if name in known:return launchd.named_service_port(name)
    if not allowed(launchd,name):return None
    plist=daemon_plist(k,name);runtime=None
    if plist is None:
        # Opt-in, LUMENWING_RUNTIME_DAEMONS=<guest path of a simulator runtime's RuntimeRoot>: a daemon this Mac view lacks is taken from that
        # runtime, and runs as a simulator process (DYLD_ROOT_PATH). First for notifyd: the extracted macOS files hold none, and real
        # CoreSimulatorService's device boot ends at "Unable to register for darwin notifications" without it (measured 2026-11-30). The Darwin
        # notification protocol is libnotify's on both systems. INFERENCE: the runtime's notifyd serves Mac clients as the Mac's would.
        runtime=os.environ.get('LUMENWING_RUNTIME_DAEMONS')
        if runtime:
            for path in daemon_plists(k,runtime.rstrip('/')+'/System/Library/LaunchDaemons'):
                with open(path,'rb') as stream:candidate=plistlib.load(stream)
                if name in candidate.get('MachServices',{}):plist=path;break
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
    if name in known:
        port = launchd.named_service_port(name)
        if port is not None:
            return port
        previous = known[name]
        pid = previous.get('pid')
        if pid is None or not ProcessSupport.task_ended(pid):
            return None
        del known[name]
        if launchd.services.get(name) == previous['port']:
            del launchd.services[name]
    if not allowed(launchd,name):return None
    bundle=service['bundle']
    host_bundle=k.host_path(bundle)
    if host_bundle is None:raise ValueError(f'XPC service {name}: bundle {bundle} has no host path')
    with open(os.path.join(host_bundle,'Contents','Info.plist'),'rb') as stream:info=plistlib.load(stream)
    guest=f"{bundle}/Contents/MacOS/{info['CFBundleExecutable']}"
    host=k.host_path(guest)
    if host is None or not os.path.isfile(host):raise ValueError(f'XPC service {name}: no executable at {guest}')
    argv=(guest,)
    if name=='com.apple.CoreSimulator.SimRenderingServices.SimRenderServer':
        policy=os.environ.get('LUMENWING_SIM_FRAMEBUFFER_POLICY')
        if policy:
            if policy not in ('memcpy','metal'):
                raise ValueError(f'Invalid simulator framebuffer renderer policy: {policy!r}')
            argv+=('-FramebufferServerRendererPolicy',policy)
    environment=service_environment(name,getattr(k,'guest_environment',None) or {})
    environment.update(launchd.__dict__.get('pid_domain_environment') or {}) # What the client registered for its pid domain (routine 802).
    return start(launchd,name,guest,host,argv,environment,info.get('XPCService',{}))


def launch_xpc_instance(launchd, endpoint, instance):
    """Resolve each name declared by a multiple-instance job to the same child."""
    services = getattr(launchd, 'pid_domain_services', {})
    name = endpoint if endpoint in services else endpoint.rpartition('.')[0]
    service = services.get(name)
    if not service or not allowed(launchd, name):
        return None
    bundle = service['bundle']
    kernel = launchd.kernel
    path = kernel.host_path(bundle)
    if path is None:
        return None
    with open(os.path.join(path, 'Contents', 'Info.plist'), 'rb') as stream:
        info = plistlib.load(stream)
    details = info.get('XPCService', {})
    declared = details.get('_AdditionalSubServices', {})
    if details.get('_MultipleInstances') is not True:
        return None
    if endpoint != name and declared.get(endpoint.rsplit('.', 1)[1]) is not True:
        return None

    instances = launchd.__dict__.setdefault('xpc_instances', {})
    key = (name, instance)
    previous = instances.get(key)
    if previous is not None:
        port = previous['ports'][endpoint]['port']
        held = kernel.ports.get(port)
        if held is not None and held['kind'] != 'dead':
            return port
        # The instance's process destroyed its receive right, as it does when it
        # exits. launchd runs the job again for the next lookup. Do not wait for
        # the host process to go: its rights die first, and a client retries at
        # once. Answering None here would start a by-name child instead.
        del instances[key]

    guest = f"{bundle}/Contents/MacOS/{info['CFBundleExecutable']}"
    host = kernel.host_path(guest)
    if host is None or not os.path.isfile(host):
        raise ValueError(f'XPC service {name}: no executable at {guest}')
    names = [name, *(f'{name}.{key}' for key, enabled in declared.items() if enabled is True)]
    ports = {}
    for declared_endpoint in names:
        port = kernel.new_port('guest', receive=True, send=True, checked_in=True)
        kernel._port(port)
        ports[declared_endpoint] = dict(port=port, checked_in=False)

    environment = service_environment(name, getattr(kernel, 'guest_environment', None) or {})
    environment.update(launchd.__dict__.get('pid_domain_environment') or {}) # Routine 802, as for a by-name service.
    event = dict(kind='bootstrap', action='launch XPC instance', name=name, path=guest, instance=instance)
    kernel.record(event)
    try:
        _CURRENT_PROCESS.get().spawn_child(0, ExecRequest(host, guest, (guest,), environment), event)
    except OSError:
        for entry in ports.values():
            kernel.remove_port(entry['port'], kernel.ports[entry['port']])
        raise
    instances[key] = dict(pid=event['childPid'], identifier=name, xpcservice=details,
                          ports=ports, instance=instance)
    return ports[endpoint]['port']
