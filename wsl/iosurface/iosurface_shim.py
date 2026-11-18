import ctypes

class IOSurface:
    def __init__(self, width, height, format):
        self.width = width
        self.height = height
        self.format = format
        self.buffer = ctypes.create_string_buffer(width * height * 4) # Assuming RGBA
        self.locked = False
    
    def get_base_address(self):
        return ctypes.addressof(self.buffer)

# Registry of surfaces
_surfaces = {}
_next_id = 1

def IOSurfaceCreate(properties):
    global _next_id
    width = properties.get('Width', 0)
    height = properties.get('Height', 0)
    surf = IOSurface(width, height, properties.get('PixelFormat', 'RGBA'))
    id = _next_id
    _surfaces[id] = surf
    _next_id += 1
    return id

def IOSurfaceLock(id, options):
    if id in _surfaces:
        _surfaces[id].locked = True
        return 0 # kIOReturnSuccess
    return -1 # kIOReturnError

def IOSurfaceUnlock(id, options):
    if id in _surfaces:
        _surfaces[id].locked = False
        return 0
    return -1

def IOSurfaceGetBaseAddress(id):
    if id in _surfaces:
        return _surfaces[id].get_base_address()
    return 0
