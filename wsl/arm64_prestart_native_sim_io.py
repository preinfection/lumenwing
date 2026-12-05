"""Warm admitted singleton I/O services before Apple's serial plugin loading.

Jobs still run Apple's executables and accept requests through ordinary XPC.
An allocated launchd endpoint is never treated as a ready native service.
"""
import json
import os
import plistlib
import time
from pathlib import Path

CORE = 'com.apple.CoreSimulator.CoreSimulatorService'
FLAG = 'LUMENWING_PRESTART_NATIVE_SIM_IO'


def singleton_jobs(kernel, executable):
    framework = next((p for p in Path(executable).parents
                      if p.name == 'CoreSimulator.framework'), None)
    if framework is None:
        raise ValueError('Native I/O startup requires the real CoreSimulator framework')
    resources = framework / 'Resources'
    host = kernel.host_path(str(resources))
    if host is None or not Path(host).is_dir():
        raise ValueError('Native CoreSimulator I/O resources are unavailable')
    jobs = []
    for plugin in sorted(Path(host).glob('*.simdeviceio')):
        for bundle in sorted((plugin / 'Contents/XPCServices').glob('*.xpc')):
            with (bundle / 'Contents/Info.plist').open('rb') as stream:
                info = plistlib.load(stream)
            if info.get('XPCService', {}).get('_MultipleInstances', False):
                continue  # Native callers must supply these jobs' instance UUIDs.
            identifier = info['CFBundleIdentifier']
            if not isinstance(identifier, str) or not identifier.startswith('com.apple.CoreSimulator.'):
                raise ValueError('An I/O service has an unexpected bundle identity')
            relative = bundle.relative_to(host)
            jobs.append((identifier, dict(bundle=str(resources / relative),
                                          image=str(framework), routine='native I/O warmup')))
    return jobs


def maybe_prestart(launchd, name, executable):
    if name != CORE or os.environ.get(FLAG, '0') == '0':
        return None
    if os.environ[FLAG] != '1':
        raise ValueError('Invalid native simulator I/O startup option')
    from arm64_process import _CURRENT_PROCESS
    process = _CURRENT_PROCESS.get()
    if process is None or process.child_report is not None:
        return None
    trust = launchd.__dict__.get('_native_trust_prestarted')
    if (process.kernel is not launchd.kernel or not process.spawn_children
            or process.world is None or trust is None or trust['owner'] != os.getpid()):
        raise ValueError('Native I/O startup needs the bound original boot broker')
    previous = launchd.__dict__.get('_native_sim_io_prestarted')
    if previous is not None:
        return previous
    services = launchd.__dict__.setdefault('pid_domain_services', {})
    from arm64_service_launch import allowed
    jobs = []
    for identifier, service in singleton_jobs(launchd.kernel, executable):
        if not allowed(launchd, identifier):
            continue
        previous_service = services.get(identifier)
        if previous_service is not None and previous_service['bundle'] != service['bundle']:
            # Different textual aliases may resolve to the same real bundle.
            old = launchd.kernel.host_path(previous_service['bundle'])
            new = launchd.kernel.host_path(service['bundle'])
            if old is None or new is None or Path(old).resolve() != Path(new).resolve():
                raise ValueError('Native I/O bundle differs from its registered job')
        else:
            services.setdefault(identifier, service)
        port = launchd.launch_service(identifier, services[identifier])
        entry = launchd.__dict__.get('launched_services', {}).get(identifier)
        if port is None or entry is None:
            raise ValueError('An admitted native I/O job did not start')
        jobs.append(dict(name=identifier, pid=entry['pid'], port=port,
                         path=entry['path'], native_service_ready=False))
    receipt = dict(at=time.time(), owner=os.getpid(), device=trust['device'], jobs=jobs,
                   native_replies_synthesized=0, multi_instance_jobs_prestarted=0)
    folder = Path(os.environ['LUMENWING_LIVE_DIR'])
    with (folder / 'prestarted-native-sim-io.json').open('x') as stream:
        json.dump(receipt, stream, indent=2)
    launchd._native_sim_io_prestarted = receipt
    return receipt
