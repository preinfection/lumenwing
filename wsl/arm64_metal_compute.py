"""Translate Metal compute calls into the existing XNULinux Vulkan C ABI."""
import ctypes as c
import struct


POINTER = c.c_void_p
WORD = c.c_uint64
INDEX = c.c_uint32
PIPELINE_PROPS = frozenset(('max_threads', 'thread_width', 'static_tg_mem'))
ENCODER_BINDINGS = {
    'set_pipeline': ('compute_pipeline', ()),
    'set_buffer': ('buffer', (WORD, INDEX)),
    'set_texture': ('texture', (INDEX,)),
    'set_sampler': ('sampler', (INDEX,)),
    'use_buffer': ('buffer', (WORD,)),
    'use_texture': ('texture', (WORD,)),
    'update_fence': ('fence', ()),
    'wait_fence': ('fence', ()),
}


def execute(call, argument, dev, machine, signature, types, resources, resource, retain, sync_buffer):
    device_token = argument(0)
    if call.startswith('_xm2v_compute_pipeline_'):
        action = call.removeprefix('_xm2v_compute_pipeline_')
        if 'compute_pipeline' not in types:
            types['compute_pipeline'] = signature('compute_pipeline_release', None, POINTER)
        if action == 'new':
            constructor = signature('compute_pipeline_new', POINTER, POINTER, POINTER)
            return retain(constructor(dev, resource(argument(1), 'function')), 'compute_pipeline')
        if action == 'new_with_linked':
            constructor = signature('compute_pipeline_new_with_linked', POINTER, POINTER, POINTER,
                                    POINTER, INDEX, POINTER, INDEX)
            def functions(pointer, size):
                if not size:
                    return None
                tokens = struct.iter_unpack('<Q', machine.mem_read(pointer, size*8))
                return (POINTER*size)(*(resource(token, 'function') for token, in tokens))
            linked_count, private_count = argument(3) & 0xffffffff, argument(5) & 0xffffffff
            linked = functions(argument(2), linked_count)
            private = functions(argument(4), private_count)
            handle = constructor(dev, resource(argument(1), 'function'), linked, linked_count, private, private_count)
            return retain(handle, 'compute_pipeline')
        if action == 'release':
            handle = resource(device_token, 'compute_pipeline')
            types['compute_pipeline'](handle)
            resources.pop(device_token)
            return 0
        if action in PIPELINE_PROPS:
            return signature(call[6:], WORD, POINTER)(resource(device_token, 'compute_pipeline'))
    if call.startswith('_xm2v_compute_encoder_'):
        action = call.removeprefix('_xm2v_compute_encoder_')
        if 'compute_encoder' not in types:
            types['compute_encoder'] = signature('compute_encoder_end', c.c_bool, POINTER)
        if action == 'new':
            handle = signature('compute_encoder_new', POINTER, POINTER)(resource(device_token, 'command_buffer'))
            return retain(handle, 'compute_encoder')
        encoder = resource(device_token, 'compute_encoder')
        if action == 'end':
            result = types['compute_encoder'](encoder)
            resources.pop(device_token)
            return result
        binding = ENCODER_BINDINGS.get(action)
        if binding:
            kind, parameters = binding
            token = argument(1)
            handle = resource(token, kind) if token else None
            if handle and kind == 'buffer':
                sync_buffer(token, handle)
            return signature(call[6:], c.c_bool, POINTER, POINTER, *parameters)(
                encoder, handle, *(argument(index) for index in range(2, 2+len(parameters))))
        if action == 'set_bytes':
            size = argument(2)
            payload = bytes(machine.mem_read(argument(1), size)) if size else None
            return signature(call[6:], c.c_bool, POINTER, POINTER, c.c_size_t, INDEX)(
                encoder, payload, size, argument(3))
        if action == 'set_threadgroup_memory_length':
            return signature(call[6:], c.c_bool, POINTER, INDEX, INDEX)(encoder, argument(1), argument(2))
        if action in ('dispatch_threads', 'dispatch_threadgroups'):
            return signature(call[6:], c.c_bool, POINTER, *([WORD]*6))(
                encoder, *(argument(index) for index in range(1, 7)))
    return None
