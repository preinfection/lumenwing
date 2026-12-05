"""Marshal native Metal texture blits to the existing Vulkan bridge."""
import ctypes as c


POINTER = c.c_void_p
WORD = c.c_uint64
TEXTURE_COPY = (POINTER, *([WORD]*8), POINTER, *([WORD]*5))
TEXTURE_OPS = frozenset(('generate_mipmaps', 'synchronize_texture'))
FENCE_OPS = frozenset(('update_fence', 'wait_fence'))


def execute(call, argument, signature, types, resources, resource, retain):
    prefix = '_xm2v_blit_encoder_'
    if not call.startswith(prefix):
        return None
    action = call.removeprefix(prefix)
    token = argument(0)
    if 'blit_encoder' not in types:
        types['blit_encoder'] = signature('blit_encoder_end', c.c_bool, POINTER)
    if action == 'new':
        encoder = signature('blit_encoder_new', POINTER, POINTER)(resource(token, 'command_buffer'))
        return retain(encoder, 'blit_encoder')
    encoder = resource(token, 'blit_encoder')
    if action == 'end':
        result = types['blit_encoder'](encoder)
        resources.pop(token)
        return result
    if action == 'copy_texture_to_texture':
        source = resource(argument(1), 'texture')
        target = resource(argument(10), 'texture')
        copy = signature(call[6:], c.c_bool, POINTER, *TEXTURE_COPY)
        return copy(encoder, source, *(argument(index) for index in range(2, 10)),
                    target, *(argument(index) for index in range(11, 16)))
    if action in TEXTURE_OPS or action in FENCE_OPS:
        handle = resource(argument(1), 'texture' if action in TEXTURE_OPS else 'fence')
        return signature(call[6:], c.c_bool, POINTER, POINTER)(encoder, handle)
    return None
