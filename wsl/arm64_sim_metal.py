"""Opt-in real Vulkan-backed Metal device for the simulator's rendering tasks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import types

from arm64_callbacks import Sequence
from arm64_objc import GuestCall


METAL_LIBRARIES = (
    '/System/Library/Frameworks/Metal.framework/Versions/A/Metal',
    '/System/Library/Frameworks/Metal.framework/Metal',
)
DEVICE_LIBRARY = '/usr/local/lib/libmacrun_sim_metal_device.dylib'
METAL_APIS = {
    '_MTLCreateSystemDefaultDevice': '_macrun_default_metal_device',
    '_MTLCopyAllDevices': '_macrun_copy_metal_devices',
    '_MTLCopyAllDevicesWithObserver': '_macrun_observe_metal_devices',
    '_MTLRemoveDeviceObserver': '_macrun_remove_metal_observer',
    '_MTLCopyDeviceForRegistryID': '_macrun_metal_device_with_registry_id',
}
METAL_HOST_TASKS = frozenset((
    'CoreSimulatorService', 'com.apple.CoreSimulator.CoreSimulatorService',
    'SimRenderServer', 'SimMetalHost', 'simctl', 'simdiskimaged', 'macrun-s59-metal-probe',
    'metal_frame_bench',  # tools/simulator/frame-bench.sh: lavapipe vs Dozen
))


def configuration(path):
    value = os.environ.get('LUMENWING_SIM_METAL')
    if not value or Path(path).name not in METAL_HOST_TASKS:
        return None
    return json.loads(value)


def load_component(config):
    repo = Path(__file__).resolve().parents[1]
    work = Path(tempfile.mkdtemp(prefix=f'metal-{os.getpid()}-', dir=config['work']))
    remote = config.get('remote_descriptor')
    options = argparse.Namespace(
        repo=repo, scout=Path(config['scout']), out=work/'bridge',
        bridge_library=None if remote else Path(config['backend']),
        # LUMENWING_SIM_METAL_TRACE=1: print every bridged Metal call (HOST_METAL / SHADER lines) of the simulator's Metal host tasks.
        width=1, height=1, trace_calls=os.environ.get('LUMENWING_SIM_METAL_TRACE')=='1', split_render_begin=False,
        # LUMENWING_SIM_METAL_RECORD=<folder>: record each Metal host task's exact bridge calls and payloads into <folder>/metal-<pid>,
        # for offline replay with scripts/replay-metal-calls.py (private: they hold the guest's shaders and pixels).
        native_window=False, metal_remote_descriptor=Path(remote) if remote else None,
        record_metal_calls=(Path(os.environ['LUMENWING_SIM_METAL_RECORD'])/f'metal-{os.getpid()}') if os.environ.get('LUMENWING_SIM_METAL_RECORD') else None,
        inline_metal_calls=False,
    )
    entry = repo/'scripts'/'probe-quartzcore-metal.py'
    if remote:
        from arm64_metal_rpc import RemoteLibrary
        # A live guest can read shared surface memory or notify another task
        # immediately after this wait. Replay deferral must not report GPU
        # completion before the actual Windows command has finished.
        library = RemoteLibrary(options.metal_remote_descriptor,synchronous_waits=True)
    else:
        from arm64_metal_library import load_isolated_library
        library = load_isolated_library(config['backend'])
    try:
        return runpy.run_path(str(entry), init_globals={
            'metal_component_options': options,
            'metal_component_library': library,
        })['attach_metal_backend']
    except BaseException:
        if remote:
            library.close()
        raise


def drain_idle_queue(backend, queue, device):
    """Wait on a private one-pixel pass submitted after the queue's guest work."""
    import ctypes

    descriptor = struct.pack('<10Q', 2, 80, 1, 1, 1, 1, 1, 1, 0, 4)
    make_texture, drop_texture, _ = backend['constructors']['_xm2v_texture_new']
    texture = make_texture(device, ctypes.create_string_buffer(descriptor))
    if not texture:
        raise RuntimeError('Could not allocate texture for the idle-queue barrier')
    try:
        command = backend['command_buffer_new'](queue)
        if not command:
            raise RuntimeError('Could not allocate command buffer for the idle-queue barrier')
        try:
            pass_data = bytearray(648)
            struct.pack_into('<I', pass_data, 0, 1)
            struct.pack_into('<5Q4d', pass_data, 8, texture, 0, 0, 2, 1, 0, 0, 0, 0)
            encoder = backend['encoder_new'](command, ctypes.create_string_buffer(bytes(pass_data)))
            commit = backend['scalar_calls']['_xm2v_command_buffer_commit'][0]
            wait = backend['scalar_calls']['_xm2v_command_buffer_wait_until_completed'][0]
            if not encoder or not backend['encoder_release'](encoder) or not commit(command) or not wait(command, 2000):
                raise RuntimeError('The old GPU queue did not complete its idle barrier')
        finally:
            backend['command_buffer_release'](command)
    finally:
        drop_texture(texture)


def move_unused_device(kernel, config, *, allow_idle=False):
    """Switch providers at a guest safe point with no live host rendering resources."""
    import ctypes

    trap = vars(kernel).get('bsd_trap')
    if trap is None or Path(trap.__code__.co_filename).name != 'probe-quartzcore-metal.py':
        raise ValueError('Simulator Metal handler is not attached')
    previous = trap.__globals__
    device = previous['dev']
    old_queues = previous['queues']
    if (previous['resources'] or previous['native_setters'] or
            previous['sample_cache'] or previous['pending_readback'] or previous['compositor_clear_queue'] or
            previous['batched_clear_target'] or previous['batched_clear_command'] or
            getattr(previous['native'], 'is_remote', False)):
        raise ValueError('Simulator Metal device has existing renderer state')
    calls = previous['durations']
    if not allow_idle and (old_queues or set(calls) - {'_xm2v_device_open_direct', '_xm2v_device_max_buffer_length'}):
        raise ValueError('Simulator Metal device has already rendered')
    if len(old_queues) > 8:
        raise ValueError('Too many idle GPU queues to move at one safe point')
    if not device and old_queues:
        raise ValueError('An unopened Metal device cannot own queues')
    if '_xm2v_device_supports_family' in calls:
        raise ValueError('The guest has queried device families on the existing provider')
    original = trap.__closure__[trap.__code__.co_freevars.index('original')].cell_contents
    attach_backend = load_component(config)
    replacement = attach_backend.__globals__
    new_device = None
    try:
        new_device = replacement['open_device'](b'libvulkan.so.1', None, None, None)
        if not new_device:
            raise RuntimeError(f'Windows Vulkan device could not open: {replacement["error"]()!r}')
        name = ctypes.create_string_buffer(512)
        replacement['name'](new_device, name, len(name))
        adapter = name.value.decode(errors='replace')
        required = config['required_adapter']
        if required.casefold() not in adapter.casefold():
            raise ValueError(f'Expected Vulkan adapter {required!r}, got {adapter!r}')
        old_limit = previous['limit'](device) if device else None
        new_limit = replacement['limit'](new_device)
        if old_limit is not None and new_limit < old_limit:
            raise ValueError(f'Replacement device buffer limit {new_limit} is below the cached limit {old_limit}')
        if device and '_xm2v_device_max_threads_per_threadgroup' in calls:
            old_threads, new_threads = (ctypes.c_uint64 * 3)(), (ctypes.c_uint64 * 3)()
            old_ok = previous['threads'](device, old_threads)
            new_ok = replacement['threads'](new_device, new_threads)
            if old_ok and (not new_ok or any(new < old for old, new in zip(old_threads, new_threads))):
                raise ValueError(f'Replacement threadgroup limits are below the cached limits {tuple(old_threads)}')
        for ident, queue in old_queues.items():
            drain_idle_queue(previous, queue, device)
            new_queue = replacement['queue_new'](new_device)
            if not new_queue:
                raise RuntimeError(f'Could not recreate Metal queue {ident}')
            replacement['queues'][ident] = new_queue
        replacement['dev'] = new_device
        replacement['device_claimed'] = previous.get('device_claimed', bool(device))
        kernel.bsd_trap = original
        attach_backend(kernel)
    except BaseException:
        kernel.bsd_trap = trap
        for queue in replacement['queues'].values():
            replacement['queue_release'](queue)
        if new_device:
            replacement['release'](new_device)
        replacement['native'].close()
        raise
    for queue in old_queues.values():
        previous['queue_release'](queue)
    if device:
        previous['release'](device)
    previous['dev'] = None
    return dict(adapter=adapter, previous_limit=old_limit, new_limit=new_limit, moved_queues=len(old_queues))


def attach(kernel, bridge, loader, config):
    """Reuse the actual rendering bridge while leaving Apple's XPC renderer in charge."""
    load_component(config)(kernel)

    original = bridge.invoke
    active_image = None
    name_prefix = '@sim-metal:'
    exports = {}
    for name, target in METAL_APIS.items():
        for library in METAL_LIBRARIES:
            address = bridge.cache.lookup(library, name)
            if address is not None:
                bridge.calls[address] = name_prefix + name
                exports[name_prefix + name] = target
                break
    if name_prefix + '_MTLCopyAllDevices' not in exports:
        raise ValueError('Apple Metal enumeration export is missing')

    def invoke(name, a, b, c, event):
        nonlocal active_image
        export = exports.get(name)
        if export is None:
            return original(name, a, b, c, event)
        from arm64_dyld import find_export
        from unicorn.arm64_const import UC_ARM64_REG_LR

        pending = []
        if active_image is None:
            caller = bridge.machine.reg_read(UC_ARM64_REG_LR)
            handle, image = loader.open_native(DEVICE_LIBRARY, caller, loader.RTLD_LOCAL)
            if not handle:
                raise ValueError(f'Cannot load simulator Metal device adapter: {loader.last_error}')
            active_image = image
            pending = loader.take_initializers_for(image)
        address = find_export(active_image, export)
        if address is None:
            raise ValueError(f'Simulator Metal device adapter fails to export {export}')
        call = GuestCall(address)
        return Sequence(pending, result=call) if pending else call

    bridge.invoke = invoke


def refresh_stopped_backend():
    """Replace only the backend handler code during the normal retry-safe live reload."""
    # Includes resource-lifetime and texture-view fixes; native handles stay.
    frame = sys._getframe().f_back
    while frame and frame.f_code.co_name != 'pause':
        frame = frame.f_back
    if frame is None or frame.f_globals.get('__name__') != 'arm64_live':
        return
    session = frame.f_locals['self']
    kernel = session.kernel
    trap = vars(kernel).get('bsd_trap') if kernel is not None else None
    if trap is None or 'probe-quartzcore-metal.py' not in trap.__code__.co_filename:
        return
    path = Path(trap.__code__.co_filename)
    backend_source = path.read_bytes()
    compiled = compile(backend_source, str(path), 'exec')
    attach = next(code for code in compiled.co_consts
                  if isinstance(code, types.CodeType) and code.co_name == 'attach_metal_backend')
    replacement = next(code for code in attach.co_consts
                       if isinstance(code, types.CodeType) and code.co_name == 'trap')
    if replacement.co_freevars != trap.__code__.co_freevars:
        raise ValueError('The live Metal handler would change captured host device state')
    source_mtime = path.stat().st_mtime_ns
    trap.__code__ = replacement
    session.result.setdefault('metalBackendReloadedAtStops', []).append(session.stops)
    session.result['metalBackendSourceMtimeNs'] = source_mtime
    session.result['metalBackendSourceSha256'] = hashlib.sha256(backend_source).hexdigest()


refresh_stopped_backend()
