import argparse
import ctypes as c
import json
import math
import os
import struct
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

parser = argparse.ArgumentParser(
    description="Replay Apple QuartzCore commits with an isolated XNULinux Metal bridge."
)
parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
parser.add_argument("--scout", type=Path, required=True)
parser.add_argument(
    "--bridge-library",
    type=Path,
    help="Host xnu-m2v library, defaults to the scout debug build",
)
parser.add_argument("--source", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--width", type=int, required=True)
parser.add_argument("--height", type=int, required=True)
parser.add_argument("--context", type=int, default=1)
parser.add_argument("--source-pid", type=int, default=0)
parser.add_argument("--wall-seconds", type=int, default=120)
parser.add_argument('--native-window',action='store_true',help='keep GPU pixels in the authenticated native Windows graphics server')
parser.add_argument("--max-commits", type=int)
parser.add_argument("--stream-frames", type=Path)
parser.add_argument("--trace-calls", action="store_true")
parser.add_argument("--inline-metal-calls", action="store_true")
parser.add_argument("--changed-frames-only", action="store_true")
parser.add_argument("--damage-only", action="store_true")
parser.add_argument("--dump-native-tree", action="store_true")
parser.add_argument("--split-render-begin", action="store_true",
                    help="diagnostic: settle preceding render work separately before timing encoder creation")
parser.add_argument("--record-metal-calls", type=Path,
                    help="private diagnostic: record relocatable bridge calls and exact guest payloads")
parser.add_argument("--metal-remote-descriptor",type=Path,
                    default=os.environ.get('LUMENWING_METAL_REMOTE_DESCRIPTOR'),
                    help="execute real Metal bridge work in an authenticated native Windows session")
parser.add_argument("--portal-evidence", type=Path)
parser.add_argument("--relocate-portals",action=argparse.BooleanOptionalAction,default=True,
                    help="Relocate verified self-context portal fields so native button labels resolve")
component_options = globals().get("metal_component_options")
args = component_options if component_options is not None else parser.parse_args()
if not (1 <= args.width <= 4096 and 1 <= args.height <= 4096):
    parser.error("Invalid render size")
repo = (args.repo / "wsl").resolve()
sys.path.insert(0, str(repo))
import arm64_cython  # noqa: E402
arm64_cython.activate()  # opt-in compiled kernel modules (LUMENWING_CYTHON_DIR)
import arm64_ca_companion  # noqa: E402
import arm64_ipc  # noqa: E402
from unicorn import arm64_const as r  # noqa: E402

base = args.scout.resolve()
out = base / "cross-plugin"
native = globals().get('metal_component_library')
if native is None:
    native = c.CDLL(
        str(
            args.bridge_library.resolve()
            if args.bridge_library
            else base / "bridge-target/debug/libxnu_m2v.so"
        )
    ) if args.metal_remote_descriptor is None else __import__('arm64_metal_rpc').RemoteLibrary(args.metal_remote_descriptor)
recording=None
if args.record_metal_calls:
    from arm64_metal_recording import Recording
    recording=Recording(args.record_metal_calls,native)


def signature(name, result, *args):
    fn = getattr(native, "xm2v_" + name)
    fn.restype = result
    fn.argtypes = args
    return recording.wrap(name,fn,result,args) if recording is not None else fn


ptr, sz, u64 = c.c_void_p, c.c_size_t, c.c_uint64
open_device = signature(
    "device_open_direct", ptr, c.c_char_p, ptr, c.c_char_p, c.c_char_p
)
name = signature("device_name", sz, ptr, ptr, sz)
limit = signature("device_max_buffer_length", u64, ptr)
threads = signature("device_max_threads_per_threadgroup", c.c_bool, ptr, c.POINTER(u64))
family = signature("device_supports_family", c.c_bool, ptr, c.c_int64)
error = signature("last_error", c.c_char_p)
release = signature("device_release", None, ptr)
queue_new = signature("queue_new", ptr, ptr)
queue_release = signature("queue_release", None, ptr)
command_buffer_new = signature("command_buffer_new", ptr, ptr)
command_buffer_release = signature("command_buffer_release", None, ptr)
encoder_new = signature("render_encoder_new", ptr, ptr, ptr)
encoder_release = signature("render_encoder_end", c.c_bool, ptr)
begin_settle = signature("command_buffer_error", sz, ptr, ptr, sz) if args.split_render_begin else None
begin_error_buffer = c.create_string_buffer(1024) if args.split_render_begin else None
library_new = signature("library_new_with_data", ptr, ptr, ptr, sz)
library_release = signature("library_release", None, ptr)
buffer_new = {
    name: signature(name, ptr, ptr, u64, u64, ptr)
    for name in ("buffer_new", "buffer_new_page_aligned")
}
buffer_release = signature("buffer_release", None, ptr)
buffer_length = signature("buffer_length", u64, ptr)
buffer_contents = signature("buffer_contents", ptr, ptr)
linear_texture = signature("buffer_new_linear_texture", ptr, ptr, ptr, u64, u64, u64)
texture_release = signature("texture_release", None, ptr)
use_sample_cache = os.environ.get("LUMENWING_METAL_SAMPLE_CACHE") == "1"
sample_cache = None
sample_upload = signature("texture_replace_region", c.c_bool, ptr, *[u64]*8, ptr, u64, u64)
if use_sample_cache:
    buffer_clone = signature("buffer_clone", ptr, ptr)
queues = {}
compositor_clear_queue = None
batched_clear_target = None
batched_clear_command = None
batched_clear_stats = dict(armed=0,encoded=0,submitted=0,readbacks=0)
from arm64_metal_interrupt import Resources
resources = Resources()
native_setters = None
native_memmove = None
gpu_times = []
gpu_timing_enabled = os.environ.get('LUMENWING_METAL_GPU_TIMES') == '1' and args.metal_remote_descriptor is None
cpu_timing_enabled = os.environ.get('LUMENWING_RENDER_CPU_TIMES') == '1'
if gpu_timing_enabled and not hasattr(native,'xm2v_command_buffer_times'):
    raise ValueError('GPU timing requires the isolated command-buffer-times bridge')
linear_descriptors = deque(maxlen=4096)
constructors = {}
for kind, size in (
    ("depth_stencil", 112),
    ("texture", 80),
    ("event", 0),
    ("sampler", 80),
    ("fence", 0),
):
    new = (
        signature(kind + "_new", ptr, ptr, ptr)
        if size
        else signature(kind + "_new", ptr, ptr)
    )
    drop = signature(kind + "_release", None, ptr)
    constructors["_xm2v_" + kind + "_new"] = (new, drop, size)
symbols = json.loads((out / "functions.json").read_text())
inline_encoder_calls = {
    "_xm2v_render_encoder_set_" + operation
    for operation in (
        "viewport",
        "scissor",
        "cull_mode",
        "front_facing_winding",
        "stencil_reference_values",
        "blend_color",
        "depth_stencil",
        "vertex_texture",
        "vertex_sampler",
        "fragment_texture",
        "fragment_sampler",
    )
}
if args.metal_remote_descriptor is not None:
    # These remote operations touch only already-owned mirrors and the ordered
    # command queue. They do not allocate guest mappings or submit GPU work.
    inline_encoder_calls.update({
        '_xm2v_render_encoder_set_vertex_buffer','_xm2v_render_encoder_set_fragment_buffer',
        '_xm2v_render_encoder_draw_primitives','_xm2v_render_encoder_draw_indexed_primitives',
    })
run = args.out.resolve()
run.mkdir(parents=True, exist_ok=False)
row_size = args.width * 4
frame_size = row_size * args.height
readback = c.create_string_buffer(frame_size)
partial_clear_zero = c.create_string_buffer(frame_size) if os.environ.get('LUMENWING_CA_PARTIAL_CLEAR')=='1' else None
partial_clear_stats = dict(calls=0,pixels=0,full_target_pixels=0)
download = signature("texture_get_bytes", c.c_bool, ptr, ptr, *[u64] * 10)
durations = defaultdict(lambda: [0, 0, 0])
frame_calls = defaultdict(lambda: [0, 0, 0])
frame_profiles = []
pending_readback = None


def consume_readback(address, size):
    global pending_readback
    if pending_readback is None or pending_readback[0] != address:
        raise ValueError("Native Metal frame marker has no matching readback")
    _, pixels = pending_readback
    pending_readback = None
    if len(pixels) != size:
        raise ValueError("Native Metal readback size differs from the render canvas")
    return pixels


types = {
    "render_encoder": encoder_release,
    "command_buffer": command_buffer_release,
    "library": library_release,
    "buffer": buffer_release,
    "texture": texture_release,
}
for kind in ("depth_stencil", "sampler", "fence", "event"):
    types[kind] = constructors["_xm2v_" + kind + "_new"][1]
for kind in ("function", "render_pipeline"):
    types[kind] = signature(kind + "_release", None, ptr)
resources.kinds = {id(encoder_release):1,id(constructors['_xm2v_depth_stencil_new'][1]):2,
                   id(constructors['_xm2v_sampler_new'][1]):3,id(buffer_release):4,
                   id(types['render_pipeline']):5,id(texture_release):6}
scalar_calls = {}
for operation, kind, params in (
    ("render_encoder_set_viewport", "render_encoder", "dddddd"),
    ("render_encoder_set_scissor", "render_encoder", "uuuu"),
    ("render_encoder_set_stencil_reference_values", "render_encoder", "ii"),
    ("render_encoder_set_blend_color", "render_encoder", "ffff"),
    ("render_encoder_set_cull_mode", "render_encoder", "u"),
    ("render_encoder_set_front_facing_winding", "render_encoder", "u"),
    ("render_encoder_draw_primitives", "render_encoder", "uuuuu"),
    ("command_buffer_commit", "command_buffer", ""),
    ("command_buffer_wait_until_completed", "command_buffer", "u"),
):
    scalar_calls["_xm2v_" + operation] = (
        signature(
            operation,
            c.c_bool,
            ptr,
            *[
                {"d": c.c_double, "f": c.c_float, "i": c.c_uint32, "u": u64}[p]
                for p in params
            ],
        ),
        kind,
        params,
    )
dev = None
device_claimed = False
init = arm64_ipc.IPCKernel.__init__


def attach_metal_backend(kernel):
    global native_memmove
    native_memmove=getattr(kernel.read.__self__,'native_memmove',None)
    kernel.BSD_SYSCALLS = kernel.BSD_SYSCALLS | {32752, 32753, 32754}
    original = kernel.bsd_trap
    mirrors = {}
    borrowed_mirrors = set()  # no-copy buffers whose mirror is the guest's own memory
    batch_registers = os.environ.get("LUMENWING_METAL_BATCH_REGISTERS") == "1"
    if batch_registers:
        from arm64_register_batch import IntegerBatch
        argument_registers = IntegerBatch(kernel.machine, [getattr(r, f"UC_ARM64_REG_X{i}") for i in range(4)])
        flags_register = IntegerBatch(kernel.machine, [r.UC_ARM64_REG_NZCV])
        result_registers = IntegerBatch(kernel.machine, [r.UC_ARM64_REG_X0, r.UC_ARM64_REG_NZCV, r.UC_ARM64_REG_PC])

    def metal_result(value,pc):
        if batch_registers:
            flags, = flags_register.read()
            if args.metal_remote_descriptor is not None and kernel.machine.reg_read(r.UC_ARM64_REG_PC)==pc+4:
                kernel.machine.reg_write(r.UC_ARM64_REG_X0,int(value)&((1<<64)-1))
                kernel.machine.reg_write(r.UC_ARM64_REG_NZCV,flags&~(1<<29))
            else:result_registers.write((int(value)&((1<<64)-1), flags&~(1<<29), pc+4))
        else:
            kernel.set_result(int(value),False)
            if args.metal_remote_descriptor is None or kernel.machine.reg_read(r.UC_ARM64_REG_PC)!=pc+4:
                kernel.machine.reg_write(r.UC_ARM64_REG_PC,pc+4)

    def sync_buffer(token, handle, offset=0, count=None):
        mirror = mirrors.get(token)
        if mirror is None:
            return
        address, length, pointer = mirror
        count = length if count is None else count
        if offset + count > length:
            raise ValueError("Buffer update exceeds guest mirror")
        if not count:
            return
        host = kernel.hosts.get(address)
        if host is not None and host[0].address + host[1] == pointer:
            c.memmove(buffer_contents(handle) + offset, pointer + offset, count)
        else:
            c.memmove(
                buffer_contents(handle) + offset,
                bytes(kernel.read(address + offset, count)),
                count,
            )

    def mirror_source(token):
        mirror = mirrors.get(token)
        if mirror is None:return None
        address, length, pointer = mirror
        host = kernel.hosts.get(address)
        return (pointer, length) if host is not None and host[0].address + host[1] == pointer else None

    def trap(number, pc, call=None):
        global dev, device_claimed, pending_readback, sample_cache, native_setters, compositor_clear_queue, batched_clear_target, batched_clear_command
        if number not in (32752, 32753, 32754):
            return original(number, pc)
        m = kernel.machine
        if number == 32754:
            if os.environ.get('LUMENWING_CA_CLEAR_TARGET')!='1':raise ValueError('Native compositor clear was not enabled')
            token=m.reg_read(r.UC_ARM64_REG_X0);target,drop=resources[token]
            if drop is not texture_release:raise ValueError('Native compositor clear requires its Metal target')
            if os.environ.get('LUMENWING_CA_BATCH_CLEAR')=='1':
                if partial_clear_zero is not None:raise ValueError('Batched full clear cannot use partial clear')
                if batched_clear_target is not None or batched_clear_command is not None:
                    raise ValueError('Previous native clear was not submitted')
                batched_clear_target=target;batched_clear_stats['armed']+=1
                metal_result(0,pc);return
            if partial_clear_zero is not None:
                x,y,w,h=struct.unpack('<4d',bytes(m.mem_read(m.reg_read(r.UC_ARM64_REG_X1),32)))
                if not all(math.isfinite(v) for v in (x,y,w,h)) or w<=0 or h<=0:
                    raise ValueError('Native partial clear requires finite positive original bounds')
                left=max(0,min(args.width,math.floor(x)));right=max(0,min(args.width,math.ceil(x+w)))
                bottom=max(0,min(args.height,math.floor(y)));top=max(0,min(args.height,math.ceil(y+h)))
                width=right-left;height=top-bottom
                if width and height and not sample_upload(target,left,bottom,0,width,height,1,0,0,partial_clear_zero,width*4,0):
                    raise RuntimeError('Native partial transparent clear failed')
                partial_clear_stats['calls']+=1;partial_clear_stats['pixels']+=width*height
                partial_clear_stats['full_target_pixels']+=args.width*args.height
                metal_result(0,pc);return
            if compositor_clear_queue is None:
                compositor_clear_queue=queue_new(dev)
                if not compositor_clear_queue:raise RuntimeError('Native compositor clear queue creation failed')
            command=command_buffer_new(compositor_clear_queue)
            if not command:raise RuntimeError('Native compositor clear command allocation failed')
            encoder=None
            try:
                descriptor=bytearray(648)
                struct.pack_into('<I',descriptor,0,1)
                # The existing bridge's repr(C) render-pass descriptor:
                # texture, level, slice, load=Clear, store=Store, RGBA=(0,0,0,0).
                struct.pack_into('<5Q4d',descriptor,8,target,0,0,2,1,0,0,0,0)
                encoder=encoder_new(command,c.create_string_buffer(bytes(descriptor)))
                if not encoder:raise RuntimeError('Native compositor clear encoder allocation failed')
                ended=encoder_release(encoder);encoder=None
                if not ended:raise RuntimeError('Native compositor clear encoding failed')
                if not scalar_calls['_xm2v_command_buffer_commit'][0](command):raise RuntimeError('Native compositor clear submission failed')
                if not scalar_calls['_xm2v_command_buffer_wait_until_completed'][0](command,5000):raise RuntimeError('Native compositor clear did not complete')
            finally:
                if encoder:encoder_release(encoder)
                command_buffer_release(command)
            metal_result(0,pc)
            return
        if number == 32753:
            if os.environ.get('LUMENWING_CA_BATCH_CLEAR')=='1':
                if batched_clear_target is not None or batched_clear_command is not None:
                    raise ValueError('Native frame readback preceded its clear submission')
                batched_clear_stats['readbacks']+=1
            if pending_readback is not None:
                raise ValueError("Unpublished Metal readback")
            start = time.monotonic_ns()
            token = m.reg_read(r.UC_ARM64_REG_X1)
            target, drop = resources[token]
            if drop is not texture_release:
                raise ValueError("QuartzCore readback requires a Metal texture")
            if args.native_window:
                if args.metal_remote_descriptor is None:raise ValueError('Direct native window requires the Windows graphics backend')
                if os.environ.get('LUMENWING_NATIVE_ASYNC_READBACK')=='1':
                    # Pipelined presentation: publish the previous frame (its outcome numbers this one), then send this
                    # frame's readback without waiting; Windows renders and presents it while the guest continues.
                    flush_previous=getattr(kernel,'native_flush_deferred',None)
                    if flush_previous is not None:flush_previous()
                    metadata=kernel.native_frame_metadata()
                    proof=native.readback_native_window_async(metadata,download,target,readback,row_size,0,0,0,0,args.width,args.height,1,0,0)
                else:
                    metadata=kernel.native_frame_metadata()
                    proof=native.readback_native_window(metadata,download,target,readback,row_size,0,0,0,0,args.width,args.height,1,0,0)
                pending_readback=(m.reg_read(r.UC_ARM64_REG_X0),proof)
                frame_profiles.append(dict(download_ns=time.monotonic_ns()-start,pack_ns=0,
                    pixels_remained_on_windows=True,sampled_pixels_verified=getattr(proof,'sampled_pixels_verified',None),
                    calls_since_previous_readback=dict(frame_calls)))
                frame_calls.clear();metal_result(0,pc);return
            if not target or not download(
                target, readback, row_size, 0, 0, 0, 0, args.width, args.height, 1, 0, 0
            ):
                raise RuntimeError(f"GPU readback failed: {error()!r}")
            downloaded_ns = time.monotonic_ns()
            raw = memoryview(readback).cast("B")
            flipped = b"".join(
                raw[offset : offset + row_size]
                for offset in range(frame_size - row_size, -1, -row_size)
            )
            pending_readback = (m.reg_read(r.UC_ARM64_REG_X0), flipped)
            frame_profiles.append(
                {
                    "download_ns": downloaded_ns - start,
                    "pack_ns": time.monotonic_ns() - downloaded_ns,
                    "calls_since_previous_readback": dict(frame_calls),
                }
            )
            frame_calls.clear()
            metal_result(0,pc)
            return
        if call is None:
            call = symbols[m.reg_read(r.UC_ARM64_REG_X15)]
        start = time.monotonic_ns()
        a, b, d, e = cached_arguments = argument_registers.read() if batch_registers else (
            m.reg_read(r.UC_ARM64_REG_X0),
            m.reg_read(r.UC_ARM64_REG_X1),
            m.reg_read(r.UC_ARM64_REG_X2),
            m.reg_read(r.UC_ARM64_REG_X3),
        )
        result = 0
        if args.trace_calls:
            print("HOST_METAL", call, flush=True)

        def argument(index):
            if index < 4:
                return cached_arguments[index]
            if index < 8:
                return m.reg_read(getattr(r, f"UC_ARM64_REG_X{index}"))
            sp = m.reg_read(r.UC_ARM64_REG_SP)
            return struct.unpack("<Q", m.mem_read(sp + (index - 8) * 8, 8))[0]

        def resource(token, kind):
            handle, drop = resources[token]
            if kind == "texture" and drop is constructors["_xm2v_texture_new"][1]:
                return handle
            if drop is not types[kind]:
                raise ValueError(f"Expected {kind} for {call}")
            return handle

        def retain(handle, kind):
            if not handle:
                raise RuntimeError(f"{call}: {error()!r}")
            token = max(resources, default=0xFFF) + 1
            resources[token] = (handle, types[kind])
            return token

        def string(address):
            if not address:
                return None
            value = bytearray()
            while len(value) < 4096:
                block = bytes(m.mem_read(address, min(256, 4096 - (address % 4096))))
                part, sep, _ = block.partition(b"\0")
                value.extend(part)
                if sep:
                    return bytes(value)
                address += len(block)
            raise ValueError("Unterminated Metal name")

        def scalar_arguments(params):
            integer, fp = 1, 0
            for p in params:
                if p in ("d", "f"):
                    reg = getattr(r, f"UC_ARM64_REG_Q{fp}")
                    yield struct.unpack_from(
                        "<" + p, m.reg_read(reg).to_bytes(16, "little")
                    )[0]
                    fp += 1
                else:
                    yield argument(integer)
                    integer += 1

        if call == "_xm2v_device_open_direct":
            if globals().get('device_claimed', False):
                raise RuntimeError("Duplicate device request")
            if not dev:
                dev = open_device(
                    b"libvulkan.so.1", None, None, os.fsencode(out / "pipeline-cache")
                )
            if not dev:
                raise RuntimeError(f"XNULinux Vulkan device: {error()!r}")
            if use_sample_cache:
                from arm64_metal_sample_cache import SampleCache
                sample_cache = SampleCache(dev, buffer_clone, buffer_contents, buffer_length,
                    constructors["_xm2v_texture_new"][0], sample_upload, texture_release, buffer_release)
            setters_path=os.environ.get('LUMENWING_METAL_NATIVE_SETTERS')
            remote_queue=getattr(native,'command_queue',None) if args.metal_remote_descriptor is not None else None
            if setters_path and recording is None and (args.metal_remote_descriptor is None or remote_queue is not None):
                from arm64_metal_interrupt import NativeSetters
                native_setters=NativeSetters(m,setters_path,native,symbols,remote_queue=remote_queue)
                native_setters.attach()
                resources.dispatch=native_setters
            buffer = c.create_string_buffer(512)
            name(dev, buffer, len(buffer))
            print("HOST_METAL_DEVICE", buffer.value, flush=True)
            device_claimed = True
            result = 1
        elif not dev:
            raise RuntimeError("Guest called without a live device")
        elif call in scalar_calls:
            fn, kind, params = scalar_calls[call]
            handle = resource(a, kind)
            if component_options is not None and call == '_xm2v_command_buffer_wait_until_completed':
                from arm64_metal_wait import wait_for_completion
                def failed():
                    detail = c.create_string_buffer(2048)
                    signature('command_buffer_error', sz, ptr, ptr, sz)(handle, detail, len(detail))
                    print('HOST_METAL_COMMAND_FAILURE', call, detail.value, flush=True)
                wait_for_completion(kernel, pc, handle, argument(1), fn,
                                    signature('command_buffer_status', c.c_uint32, ptr), failed)
                return
            result = fn(handle, *scalar_arguments(params))
            if not result:
                if kind == "command_buffer":
                    status = signature("command_buffer_status", c.c_uint32, ptr)(handle)
                    detail = c.create_string_buffer(2048)
                    signature("command_buffer_error", sz, ptr, ptr, sz)(handle, detail, len(detail))
                    message = (f"{call}: command buffer status {status}, command error {detail.value!r}, "
                               f"last native error {error()!r}")
                    # The Metal guest method is void and exposes a terminal failure
                    # through the command buffer's status and error accessors.
                    if component_options is None or call != "_xm2v_command_buffer_wait_until_completed" or status != 5:
                        raise RuntimeError(message)
                    print("HOST_METAL_COMMAND_FAILURE", message, flush=True)
                else:
                    raise RuntimeError(f"{call}: {error()!r}")
            if call=='_xm2v_command_buffer_commit' and batched_clear_command==handle:
                batched_clear_command=None;batched_clear_stats['submitted']+=1
        elif call == "_xm2v_render_encoder_end":
            handle = resource(a, "render_encoder")
            resources.pop(a)
            result = encoder_release(handle)
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call == "_xm2v_render_encoder_draw_indexed_primitives":
            token = argument(4)
            index_buffer = resource(token, "buffer")
            if sample_cache is not None:sample_cache.disable_buffer(index_buffer)
            sync_buffer(token, index_buffer)
            base_vertex = c.c_int64(argument(7)).value
            sp = m.reg_read(r.UC_ARM64_REG_SP)
            (base_instance,) = struct.unpack("<Q", m.mem_read(sp, 8))
            fn = signature(
                call[6:], c.c_bool, ptr, u64, u64, u64, ptr, u64, u64, c.c_int64, u64
            )
            result = fn(
                resource(a, "render_encoder"),
                b,
                d,
                e,
                index_buffer,
                argument(5),
                argument(6),
                base_vertex,
                base_instance,
            )
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call == "_xm2v_texture_replace_region":
            if sample_cache is not None:sample_cache.disable(a)
            dimensions = [argument(i) for i in range(1, 9)]
            row, image = argument(10), argument(11)
            size = (image or row * max(1, dimensions[4])) * max(1, dimensions[5])
            if not 0 < size <= 64 * 1024 * 1024:
                raise ValueError("Texture upload size out of range")
            data = bytes(m.mem_read(argument(9), size))
            fn = signature(call[6:], c.c_bool, ptr, *[u64] * 8, ptr, u64, u64)
            result = fn(resource(a, "texture"), *dimensions, data, row, image)
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call == "_xm2v_texture_get_bytes":
            dimensions = [argument(i) for i in range(4, 12)]
            size = (e or d * max(1, dimensions[4])) * max(1, dimensions[5])
            if not 0 < size <= 64 * 1024 * 1024 or not kernel.writable_pointer(b, size):
                raise ValueError("Invalid guest Metal texture readback destination")
            owner = kernel.allocations.containing(b)
            mapped = kernel.hosts.get(owner[0]) if owner and b+size <= owner[0]+owner[1] else None
            if mapped:
                host, offset = mapped
                target = c.c_void_p(host.address + offset + b-owner[0])
            else:
                data = m.mem_read(b, size)
                target = (c.c_ubyte * size).from_buffer(data)
            result = download(resource(a, "texture"), target, d, e, *dimensions)
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
            if not mapped:
                m.mem_write(b, bytes(data))
            if args.trace_calls:
                # What the GPU produced and where it went: a frame of zeros is a transparent render, not a lost copy.
                got = bytes(data) if not mapped else c.string_at(target, size)
                print("HOST_METAL_READBACK", dict(destination=hex(b), size=size, row=d, mapped=bool(mapped), region=dimensions[:6],
                      nonzero_bytes=size - got.count(0), alpha_nonzero=sum(1 for x in got[3::4] if x)), flush=True)
        elif call == "_xm2v_command_buffer_status":
            result = signature(call[6:], c.c_uint32, ptr)(resource(a, "command_buffer"))
        elif call == "_xm2v_command_buffer_error":
            if d > 1024 * 1024 or d and not kernel.writable_pointer(b, d):
                raise ValueError("Invalid guest Metal command error destination")
            detail = c.create_string_buffer(d) if d else None
            result = signature(call[6:], sz, ptr, ptr, sz)(resource(a, "command_buffer"), detail, d)
            if result and d:
                m.mem_write(b, detail.raw[:min(d, result + 1)])
        elif call == "_xm2v_buffer_did_modify_range":
            handle = resource(a, "buffer")
            sync_buffer(a, handle, b, d)
            signature(call[6:], None, ptr, u64, u64)(handle, b, d)
        elif call == "_xm2v_render_encoder_set_depth_stencil":
            fn = signature(call[6:], c.c_bool, ptr, ptr)
            result = fn(
                resource(a, "render_encoder"),
                resource(b, "depth_stencil") if b else None,
            )
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call in ("_xm2v_library_function_count", "_xm2v_library_extern_function_count"):
            result = signature(call[6:], sz, ptr)(resource(a, "library"))
        elif call in ("_xm2v_library_function_name_at", "_xm2v_library_extern_function_name_at"):
            if e > 1024 * 1024 or e and not kernel.writable_pointer(d, e):
                raise ValueError("Invalid guest Metal library function name destination")
            name_buffer = c.create_string_buffer(e) if e else None
            result = signature(call[6:], sz, ptr, sz, ptr, sz)(resource(a, "library"), b, name_buffer, e)
            if result and e:
                m.mem_write(d, name_buffer.raw[:min(e, result + 1)])
        elif call in (
            "_xm2v_library_new_function_with_descriptor",
            "_xm2v_library_new_function",
            "_xm2v_library_new_extern_function",
            "_xm2v_library_new_function_specialized",
            "_xm2v_library_new_function_specialized_zero_rest",
        ):
            keepalive = []

            def constants(address, count):
                if not 0 <= count <= 1024:
                    raise ValueError("Unexpected Metal constant count")
                if not count:
                    return None
                raw = bytearray(m.mem_read(address, 40 * count))
                for off in range(0, len(raw), 40):
                    addr, data, length = struct.unpack_from("<QQQ", raw, off + 16)
                    if length > 4096:
                        raise ValueError("Unexpected Metal constant size")
                    label = c.create_string_buffer(string(addr)) if addr else None
                    value = (
                        c.create_string_buffer(bytes(m.mem_read(data, length)))
                        if length
                        else None
                    )
                    keepalive.extend((label, value))
                    struct.pack_into(
                        "<QQ",
                        raw,
                        off + 16,
                        c.addressof(label) if label else 0,
                        c.addressof(value) if value else 0,
                    )
                return c.create_string_buffer(bytes(raw))

            label = string(b)
            if args.trace_calls:
                print("SHADER", label, flush=True)
            if call.endswith("_with_descriptor"):
                fn = signature(
                    call[6:], ptr, ptr, c.c_char_p, c.c_char_p, ptr, c.c_uint32, u64
                )
                handle = fn(
                    resource(a, "library"),
                    label,
                    string(d),
                    constants(e, argument(4)),
                    argument(4),
                    argument(5),
                )
            elif "_specialized" in call:
                fn = signature(call[6:], ptr, ptr, c.c_char_p, ptr, c.c_uint32)
                handle = fn(resource(a, "library"), label, constants(d, e), e)
            else:
                fn = signature(call[6:], ptr, ptr, c.c_char_p)
                handle = fn(resource(a, "library"), label)
            result = retain(handle, "function")
        elif call == "_xm2v_function_type":
            result = signature(call[6:], c.c_uint32, ptr)(resource(a, "function"))
        elif call == "_xm2v_texture_new_view":
            view = signature("texture_new_view", ptr, ptr, *[u64]*6)(
                resource(a, "texture"), *(argument(index) for index in range(1,7)))
            result = retain(view, "texture")
        elif call in ("_xm2v_function_release", "_xm2v_render_pipeline_release", "_xm2v_library_release"):
            kind = call[6:-8]
            handle = resource(a, kind)
            resources.pop(a)
            types[kind](handle)
        elif call == "_xm2v_render_pipeline_new" and a == 1:
            data = bytearray(m.mem_read(b, 720))
            keepalive = []
            for offset in (0, 8):
                (token,) = struct.unpack_from("<Q", data, offset)
                struct.pack_into(
                    "<Q", data, offset, resource(token, "function") if token else 0
                )
            for offset, size in zip(range(624, 720, 16), (8, 8, 8, 8, 24, 32)):
                address, count = struct.unpack_from("<QI", data, offset)
                if count > 1024:
                    raise ValueError("Unexpected Metal pipeline descriptor count")
                host = 0
                if count:
                    raw = bytes(m.mem_read(address, size * count))
                    if size == 8:
                        raw = struct.pack(
                            "<" + "Q" * count,
                            *(
                                resource(t, "function")
                                for (t,) in struct.iter_unpack("<Q", raw)
                            ),
                        )
                    value = c.create_string_buffer(raw)
                    host = c.addressof(value)
                    keepalive.append(value)
                struct.pack_into("<Q", data, offset, host)
            result = retain(
                signature(call[6:], ptr, ptr, ptr)(
                    dev, c.create_string_buffer(bytes(data))
                ),
                "render_pipeline",
            )
        elif call == "_xm2v_render_encoder_set_pipeline":
            result = signature(call[6:], c.c_bool, ptr, ptr)(
                resource(a, "render_encoder"), resource(b, "render_pipeline")
            )
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call.startswith(
            ("_xm2v_render_encoder_set_vertex_", "_xm2v_render_encoder_set_fragment_")
        ):
            kind = call.split("_")[-1]
            enc = resource(a, "render_encoder")
            if kind == "bytes":
                if d > 65536:
                    raise ValueError("Unexpected Metal inline byte length")
                raw = bytes(m.mem_read(b, d)) if d else None
                result = signature(call[6:], c.c_bool, ptr, ptr, sz, c.c_uint32)(
                    enc, raw, d, e
                )
            elif kind == "buffer":
                buffer = resource(b, kind) if b else None
                if sample_cache is not None and buffer:sample_cache.disable_buffer(buffer)
                sync_buffer(b, buffer)
                result = signature(call[6:], c.c_bool, ptr, ptr, u64, c.c_uint32)(
                    enc, buffer, d, e
                )
            elif kind in ("texture", "sampler"):
                cached = sample_cache.bind(b, resources, sync_buffer, mirror_source) if sample_cache is not None and b and kind == "texture" else None
                result = signature(call[6:], c.c_bool, ptr, ptr, c.c_uint32)(
                    enc, cached if cached is not None else (resource(b, kind) if b else None), d
                )
            else:
                raise RuntimeError(f"Unwired XNULinux call {call}")
            if not result:
                raise RuntimeError(f"{call}: {error()!r}")
        elif call == "_xm2v_device_name" and a == 1:
            if b and not 0 < d <= 16384:
                raise RuntimeError("Bad device name buffer size")
            buffer = c.create_string_buffer(d) if b else None
            result = name(dev, buffer, d)
            if buffer is not None:
                m.mem_write(b, buffer.raw)
        elif call == "_xm2v_device_max_buffer_length" and a == 1:
            result = limit(dev)
        elif call == "_xm2v_queue_new" and a == 1:
            handle = queue_new(dev)
            if not handle:
                raise RuntimeError(f"Could not open queue: {error()!r}")
            result = 2 + len(queues)
            while result in queues:
                result += 1
            queues[result] = handle
        elif call == "_xm2v_queue_release" and a in queues:
            queue_release(queues.pop(a))
        elif call == "_xm2v_command_buffer_new" and a in queues:
            handle = command_buffer_new(queues[a])
            if not handle:
                raise RuntimeError(f"Host command buffer failed: {error()!r}")
            if batched_clear_target is not None:
                # Encode the exact full transparent pass first in QuartzCore's
                # own next command buffer. Original draw commands then follow
                # in the same submission; its normal wait/readback verifies
                # completion. No extra queue or intermediate host wait.
                descriptor=bytearray(648);struct.pack_into('<I',descriptor,0,1)
                struct.pack_into('<5Q4d',descriptor,8,batched_clear_target,0,0,2,1,0,0,0,0)
                clear_encoder=encoder_new(handle,c.create_string_buffer(bytes(descriptor)))
                if not clear_encoder:raise RuntimeError('Batched transparent clear encoder failed')
                if not encoder_release(clear_encoder):raise RuntimeError('Batched transparent clear encoding failed')
                batched_clear_target=None;batched_clear_command=handle;batched_clear_stats['encoded']+=1
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            resources[result] = (handle, command_buffer_release)
        elif (
            call == "_xm2v_command_buffer_release"
            and a in resources
            and resources[a][1] is command_buffer_release
        ):
            handle, drop = resources.pop(a)
            if gpu_timing_enabled:
                values=(c.c_double*4)()
                timed=signature('command_buffer_times',c.c_bool,ptr,c.POINTER(c.c_double))(handle,values)
                row=dict(token=a,readbacks_seen=len(frame_profiles),observed_ns=time.monotonic_ns(),available=bool(timed))
                if timed:
                    row.update(gpu_start_seconds=values[0],gpu_end_seconds=values[1],
                               kernel_start_seconds=values[2],kernel_end_seconds=values[3])
                    row['gpu_duration_ns']=round((values[1]-values[0])*1e9) if all(map(math.isfinite,values)) and values[1]>=values[0]>0 else None
                else:
                    message=error()
                    row['error']=message.decode('utf8','replace') if message else None
                gpu_times.append(row)
            drop(handle)
        elif (
            call == "_xm2v_render_encoder_new"
            and a in resources
            and resources[a][1] is command_buffer_release
        ):
            encoder_started = time.monotonic_ns()
            data = bytearray(m.mem_read(b, 648))
            (count,) = struct.unpack_from("<I", data)
            if count > 8:
                raise RuntimeError("Bad color attachment count")
            for offset in [*(8 + 72 * i for i in range(count)), 584, 616]:
                (texture,) = struct.unpack_from("<Q", data, offset)
                if texture:
                    if sample_cache is not None:sample_cache.disable(texture)
                    handle, drop = resources[texture]
                    if (
                        drop is not texture_release
                        and drop is not constructors["_xm2v_texture_new"][1]
                    ):
                        raise RuntimeError("Expected texture handle")
                    struct.pack_into("<Q", data, offset, handle)
            encoder_marshaled = time.monotonic_ns()
            if begin_settle is not None:
                failed=begin_settle(resources[a][0],begin_error_buffer,len(begin_error_buffer))
                if failed: raise RuntimeError(f"Prior render work failed: {begin_error_buffer.value!r}")
            encoder_settled = time.monotonic_ns() if begin_settle is not None else encoder_marshaled
            encoder_cpu_started=time.thread_time_ns() if cpu_timing_enabled else None
            handle = encoder_new(resources[a][0], c.create_string_buffer(bytes(data)))
            encoder_cpu_elapsed=time.thread_time_ns()-encoder_cpu_started if encoder_cpu_started is not None else None
            encoder_created = time.monotonic_ns()
            if not handle:
                raise RuntimeError(f"Host render encoder failed: {error()!r}")
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            encoder_allocated = time.monotonic_ns()
            for phase, elapsed in (("marshal", encoder_marshaled-encoder_started),
                                   ("settle_end", encoder_settled-encoder_marshaled),
                                   ("native", encoder_created-encoder_settled),
                                   ("handle", encoder_allocated-encoder_created)):
                for run_stats in (durations, frame_calls):
                    stats = run_stats[f"encoder_new_phase_{phase}"]
                    stats[0] += 1
                    stats[1] += elapsed
                    stats[2] = max(stats[2], elapsed)
            if encoder_cpu_elapsed is not None:
                for run_stats in (durations,frame_calls):
                    stats=run_stats['encoder_new_phase_native_thread_cpu']
                    stats[0]+=1;stats[1]+=encoder_cpu_elapsed;stats[2]=max(stats[2],encoder_cpu_elapsed)
            resources[result] = (handle, encoder_release)
        elif call == "_xm2v_buffer_new_no_copy_dealloc" and a == 1:
            # Guest virtual addresses cannot be passed into Linux's Vulkan driver, so the GPU gets an owned buffer. A no-copy buffer
            # names guest memory that keeps changing after it is made, and the guest memory becomes the buffer's mirror: every use
            # copies the live bytes in (sync_buffer), and contents answers the guest's own pointer, as newBufferWithBytesNoCopy does.
            # The old null answer chose the upstream plugin's owned-buffer fallback, which copies the memory once and remaps the pages:
            # over a sub-range of memory shared with another process (as SimMetalHost wraps what backboardd writes each frame), the
            # GPU never saw a later write (tools/simulator/metal_nocopy_subrange_check.m; measured 2026-12-06: every CoreAnimation draw
            # read zeros and the simulator's framebuffers stayed black). LUMENWING_METAL_NO_COPY_MIRROR=0 restores the null answer.
            if os.environ.get("LUMENWING_METAL_NO_COPY_MIRROR", "1") == "1" and b:
                if not 0 < d <= 64 * 1024 * 1024:
                    raise RuntimeError("Guest Metal no-copy buffer size out of range")
                handle = buffer_new["buffer_new_page_aligned"](dev, d, e, bytes(m.mem_read(b, d)))
                if not handle:
                    raise RuntimeError(f"Host Metal buffer failed: {error()!r}")
                result = 0x1000 + len(resources)
                while result in resources:
                    result += 1
                resources[result] = (handle, buffer_release)
                owner = kernel.allocations.containing(b)
                mapped = kernel.hosts.get(owner[0]) if owner and b + d <= owner[0] + owner[1] else None
                mirrors[result] = (b, d, mapped[0].address + mapped[1] + b - owner[0] if mapped else 0)
                borrowed_mirrors.add(result)  # the guest owns this memory: releasing the buffer must not unmap it
        elif call in {"_xm2v_" + name for name in buffer_new} and a == 1:
            if not 0 < b <= 64 * 1024 * 1024:
                raise RuntimeError("Guest Metal buffer size out of range")
            raw = bytes(m.mem_read(e, b)) if e else None
            handle = buffer_new[call[6:]](dev, b, d, raw)
            if not handle:
                raise RuntimeError(f"Host Metal buffer failed: {error()!r}")
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            resources[result] = (handle, buffer_release)
        elif call == "_xm2v_buffer_release" and a in resources:
            if a in borrowed_mirrors:
                # A no-copy buffer's mirror is the guest's own memory. Its deallocator is not run here: the memory stays mapped (a leak,
                # not a wrong value) until the guest frees it itself.
                borrowed_mirrors.discard(a);mirrors.pop(a, None)
            elif a in mirrors:
                address, length, mirror_pointer = mirrors.pop(a)
                if native_setters is not None:
                    native_setters.unwatch_mirror(mirror_pointer)
                kernel.deallocate(kernel.SELF, address, length)
            handle, drop = resources.pop(a)
            drop(handle)
        elif (
            call == "_xm2v_buffer_length"
            and a in resources
            and resources[a][1] is buffer_release
        ):
            result = buffer_length(resources[a][0])
        elif (
            call == "_xm2v_buffer_contents"
            and a in resources
            and resources[a][1] is buffer_release
        ):
            if a not in mirrors:
                handle = resources[a][0]
                pointer = buffer_contents(handle)
                if pointer:
                    length = buffer_length(handle)
                    if not 0 < length <= 64 * 1024 * 1024:
                        raise RuntimeError("GPU buffer mirror size out of range")
                    rc, address = kernel.map_anonymous(0, length, 1, 0, 3)
                    if rc:
                        raise RuntimeError(
                            f"Guest buffer mirror allocation failed: {rc}"
                        )
                    host, offset = kernel.hosts[address]
                    mirror_pointer = host.address + offset
                    c.memmove(mirror_pointer, pointer, length)
                    mirrors[a] = (address, length, mirror_pointer)
                    if native_setters is not None:
                        native_setters.watch_mirror(address,length,mirror_pointer)
                        native_setters.mirror(a,mirror_pointer,pointer,length)
            result = mirrors[a][0] if a in mirrors else 0
        elif (
            call == "_xm2v_buffer_new_linear_texture"
            and a in resources
            and resources[a][1] is buffer_release
        ):
            handle = resources[a][0]
            descriptor_bytes = bytes(m.mem_read(b, 80))
            descriptor = c.create_string_buffer(descriptor_bytes)
            sync_buffer(a, handle)
            fields = struct.unpack("<10Q", descriptor_bytes)
            linear_descriptors.append(dict(fields=fields, offset=d, row=e))
            texture = linear_texture(handle, descriptor, d, e, m.reg_read(r.UC_ARM64_REG_X4))
            if not texture:
                raise RuntimeError(f"Host linear texture failed: {error()!r}")
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            resources[result] = (texture, texture_release)
            if sample_cache is not None:
                cached=sample_cache.add(result, a, handle, descriptor_bytes, d, e, resources[a])
                if cached and native_setters is not None:native_setters.disable_buffer(a)
        elif call == "_xm2v_library_new_with_data" and a == 1:
            if not 0 < d <= 256 * 1024 * 1024:
                raise RuntimeError("Guest Metal library size out of range")
            memory = bytes(m.mem_read(b, d))
            handle = library_new(dev, memory, len(memory))
            if not handle:
                raise RuntimeError(f"Host Metal library failed: {error()!r}")
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            resources[result] = (handle, library_release)
        elif call in constructors and a == 1:
            new, drop, size = constructors[call]
            arguments = [dev]
            if size:
                arguments.append(c.create_string_buffer(bytes(m.mem_read(b, size))))
            handle = new(*arguments)
            if not handle:
                raise RuntimeError(f"Host {call} failed: {error()!r}")
            result = 0x1000 + len(resources)
            while result in resources:
                result += 1
            resources[result] = (handle, drop)
        elif call in {x[:-4] + "_release" for x in constructors} and a in resources:
            if sample_cache is not None:sample_cache.remove(a)
            handle, drop = resources.pop(a)
            drop(handle)
        elif call == "_xm2v_device_supports_family" and a == 1:
            result = family(dev, b)
        elif call == "_xm2v_device_max_threads_per_threadgroup" and a == 1:
            buffer = (u64 * 3)()
            result = threads(dev, buffer)
            if result:
                m.mem_write(b, bytes(buffer))
        elif call == "_xm2v_pixel_format_is_ycbcr":
            # A pure question about a Metal pixel format; the bridge's own export answers it (xnu_m2v.h: bool (uint64_t)).
            result = int(signature(call[6:], c.c_bool, u64)(a))
        else:
            from arm64_metal_compute import execute
            result = execute(call, argument, dev, m, signature, types, resources, resource, retain, sync_buffer)
            if result is None:
                from arm64_metal_blit import execute as execute_blit
                result = execute_blit(call, argument, signature, types, resources, resource, retain)
            if result is None:
                raise RuntimeError(f"Unwired XNULinux call {call}")
        metal_result(result,pc)
        elapsed = time.monotonic_ns() - start
        for run_stats in (durations, frame_calls):
            stats = run_stats[call]
            stats[0] += 1
            stats[1] += elapsed
            stats[2] = max(stats[2], elapsed)

    kernel.bsd_trap = trap
    if args.inline_metal_calls:

        def try_inline(number, pc):
            if number != 32752:
                return False
            call = symbols[kernel.machine.reg_read(r.UC_ARM64_REG_X15)]
            if call not in inline_encoder_calls:
                return False
            # These setters only touch host encoder state and guest registers.
            # Calls that map memory, submit work or wait still leave Unicorn.
            trap(number, pc, call)
            return True

        kernel.inline_bsd_trap = try_inline


def instrument(kernel, *a, **kw):
    init(kernel, *a, **kw)
    attach_metal_backend(kernel)


if component_options is None:
    arm64_ipc.IPCKernel.__init__ = instrument


def prepare_driver(text):
    if os.environ.get('LUMENWING_CA_CLEAR_TARGET')=='1':
        # Initialize compositor storage on the GPU. QuartzCore still performs
        # every layer/filter draw; no UI or frame pixels are supplied by Python.
        text=text.replace('render(renderer,u);',r'''{
    register u64 clear_token asm("x0")=gpu_token;
#if PARTIAL_NATIVE_CLEAR && DAMAGE_ONLY
    register const Rect *clear_bounds asm("x1")=&c;
#else
    register const Rect *clear_bounds asm("x1")=&bounds;
#endif
    register long clear_number asm("x16")=32754;
    asm volatile("svc #0x80" : "+r"(clear_token) : "r"(clear_bounds),"r"(clear_number) : "memory", "cc");
   }render(renderer,u);''')
    for anchor in (
        "void*renderer=make(callbacks,0,0);if(!renderer)return 94;",
        "dest(renderer,pixels,WIDTH*4,32,0,0,0,0,WIDTH,HEIGHT);",
        'if(rendered){say("LIVE_FRAME=',
    ):
        if text.count(anchor) != 1:
            raise ValueError(f"Unexpected QuartzCore companion driver layout: {anchor}")
    text = text.replace(
        "void*renderer=make(callbacks,0,0);if(!renderer)return 94;",
        r"""
 void *plugin=dlopen_("/usr/local/lib/libmacrun_xnu_cpu_metal.dylib",1);
 if(!plugin){say("GPU_PLUGIN_DLOPEN_FAILED\n");return 94;}
 void *(*device_open)(const char*,const char*,const char*,u32)=need(plugin,"xnu_cpu_metal_open_device");
 if(!device_open)return 94;
 void *device=device_open("host",0,0,0);
 value("GUEST_METAL_DEVICE=",(u64)device);
 if(!device)return 94;
 callbacks=need(qc,"kCARenderMetalCallbacks");
 void *renderer=make(callbacks,device,0);
 value("GUEST_METAL_RENDERER=",(u64)renderer);
 if(!renderer)return 94;
 void *objc_for_gpu=dlopen_("/usr/lib/libobjc.A.dylib",1);
 void*(*sel_gpu)(const char*)=need(objc_for_gpu,"sel_registerName");
 void*(*cls_gpu)(const char*)=need(objc_for_gpu,"objc_getClass");
 void*msg_gpu=need(objc_for_gpu,"objc_msgSend");
 void *desc=((void*(*)(void*,void*,u64,u64,u64,int))msg_gpu)(cls_gpu("MTLTextureDescriptor"),
          sel_gpu("texture2DDescriptorWithPixelFormat:width:height:mipmapped:"),80,WIDTH,HEIGHT,0);
 ((void(*)(void*,void*,u64))msg_gpu)(desc,sel_gpu("setUsage:"),5);
 void *gpu_target=((void*(*)(void*,void*,void*))msg_gpu)(device,sel_gpu("newTextureWithDescriptor:"),desc);
 value("GUEST_METAL_TARGET=",(u64)gpu_target);
 if(!gpu_target)return 94;
 void *(*get_ivar)(void*,const char*)=need(objc_for_gpu,"class_getInstanceVariable");
 long (*ivar_offset)(void*)=need(objc_for_gpu,"ivar_getOffset");
 if(!get_ivar||!ivar_offset)return 94;
 void *handle_ivar=get_ivar(cls_gpu("XcmTexture"),"_handle");
 if(!handle_ivar)return 94;
 u64 gpu_token=*(const u64*)((const char*)gpu_target+ivar_offset(handle_ivar));
 void(*dest_gpu)(void*,void*,void*,int)=need(qc,"CARenderOGLSetDestinationTexture");
 if(!dest_gpu)return 94;dest_gpu(renderer,0,gpu_target,0);
 void(*flush_gpu)(void*)=need(qc,"CARenderOGLFlush");
 void(*finish_gpu)(void*)=need(qc,"CARenderOGLFinish");
 if(!flush_gpu||!finish_gpu)return 94;
 """,
    )
    return (
        text.replace("dest(renderer,pixels,WIDTH*4,32,0,0,0,0,WIDTH,HEIGHT);", "")
        .replace("clear_(pixels,0,WIDTH*HEIGHT*4);", "")
        .replace(
            'if(rendered){say("LIVE_FRAME=',
            r"""if(rendered){
    flush_gpu(renderer);finish_gpu(renderer);
    register void *destination asm("x0")=pixels;
    register u64 texture_token asm("x1")=gpu_token;
    register long syscall_number asm("x16")=32753;
    asm volatile("svc #0x80" : "+r"(destination) : "r"(texture_token),"r"(syscall_number) : "memory", "cc");
    say("LIVE_FRAME=""",
        )
    )


if component_options is None:
    guest = run / "guest-root"
    guest.mkdir(parents=True, exist_ok=True)
    if not (guest / "usr").exists():
        (guest / "usr").symlink_to(out / "guest/usr", target_is_directory=True)
    companion_args = [
        "--source",
        str(args.source.resolve()),
        "--out",
        str(run),
        "--width",
        str(args.width),
        "--height",
        str(args.height),
        "--context",
        str(args.context),
        "--wall-seconds",
        str(args.wall_seconds),
        "--frames-per-commit",
        "1",
        "--source-label",
        "Apple QuartzCore Metal via native Windows Vulkan" if args.metal_remote_descriptor else "Apple QuartzCore Metal via experimental XNULinux bridge",
    ]
    if args.source_pid:
        companion_args.extend(("--source-pid", str(args.source_pid)))
    else:
        companion_args.append("--apply-future-commits-now")
    if args.max_commits:
        companion_args.extend(("--max-commits", str(args.max_commits)))
    if args.stream_frames:
        companion_args.extend(("--stream-frames", str(args.stream_frames.resolve())))
    if args.damage_only:
        companion_args.append("--damage-only")
    if args.dump_native_tree:
        companion_args.append("--dump-native-tree")
    if args.portal_evidence:
        if not args.relocate_portals:parser.error('--portal-evidence requires portal relocation')
        companion_args.extend(
            ("--relocate-portals", "--portal-evidence", str(args.portal_evidence.resolve()))
        )
    elif args.relocate_portals:
        companion_args.append('--relocate-portals')
    try:
        sys.exit(
            arm64_ca_companion.main(
                companion_args,
                prepare_driver=prepare_driver,
                read_frame=consume_readback,
                renderer="native-windows-metal2vulkan" if args.metal_remote_descriptor else "xnulinux-metal2vulkan",
                changed_frames_only=args.changed_frames_only,
                native_presentation=args.native_window,
            )
        )
    finally:
        if gpu_timing_enabled:
            (run/'gpu-command-buffer-times.json').write_text(json.dumps(gpu_times,indent=2))
        if native_memmove is not None:
            (run/'native-memmove-counts.json').write_text(json.dumps(dict(calls=native_memmove.state.calls,
                bytes=native_memmove.state.bytes,fallbacks=native_memmove.state.fallbacks,
                rangeCalls=native_memmove.state.range_calls)))
            native_memmove.close()
        if native_setters is not None:
            (run/'native-setter-counts.json').write_text(json.dumps(dict(calls=native_setters.state.calls,error=native_setters.state.error,
                abi=native_setters.abi,sparse_stage=native_setters.remote_queue.snapshot_stats() if native_setters.remote_queue is not None else None)))
            native_setters.close()
            resources.dispatch=None
        if sample_cache is not None:
            (run / "sample-cache-counts.json").write_text(json.dumps(sample_cache.stats, indent=2))
            sample_cache.close()
        (run / "metal-call-timings.json").write_text(json.dumps(durations, indent=2) + "\n")
        if partial_clear_zero is not None:(run/'native-partial-clear.json').write_text(json.dumps(partial_clear_stats,indent=2))
        if os.environ.get('LUMENWING_CA_BATCH_CLEAR')=='1':(run/'native-batched-clear.json').write_text(json.dumps(batched_clear_stats,indent=2))
        (run / "metal-frame-timings.json").write_text(
            json.dumps(frame_profiles, indent=2) + "\n"
        )
        (run / "linear-texture-descriptors.json").write_text(json.dumps(list(linear_descriptors), indent=2))
        if dev and hasattr(native, "xm2v_device_work_counts_text"):
            snapshot = signature("device_work_counts_text", ptr, ptr)(dev)
            if snapshot:
                try:
                    (run / "metal-runtime-counts.txt").write_text(c.string_at(snapshot).decode("utf-8"))
                finally:
                    signature("work_counts_release", None, ptr)(snapshot)
        for handle, drop in resources.values():
            drop(handle)
        for queue in queues.values():
            queue_release(queue)
        if compositor_clear_queue:queue_release(compositor_clear_queue)
        if dev:
            release(dev)
        if recording is not None:
            failure=sys.exc_info()[1]
            recording.close(failure is None or isinstance(failure,SystemExit) and failure.code in (None,0))
        if args.metal_remote_descriptor is not None:
            try:native.close()
            finally:
                (run/'native-windows-transport.json').write_text(json.dumps(dict(
                    roundtrips=native.roundtrips,uploaded_bytes=native.uploaded,
                    native_window_readbacks=native.native_readbacks,native_pixel_validation_samples=native.native_pixel_samples,
                    native_pixel_validation_bytes=native.native_sample_bytes,
                    binary_drawing_batches=native.binary_batches,binary_drawing_commands=native.binary_commands,
                    roundtrip_timings=native.roundtrip_timings,
                    queued_native_calls=native.command_queue.calls if native.command_queue else 0,
                    session_failed=native.failed)))
