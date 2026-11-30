"""A simulator process's shared cache: the runtime's dyld_sim_shared_cache_arm64 plus the host Mac's own copies of the libraries it leaves out.

Read 2026-11-30 from the iOS 27.2 runtime: in its simulator cache, libsystem_kernel, libsystem_platform and libsystem_pthread are placeholders
whose __text is zero-filled (0x1784, 0x28c and 0x33c bytes). On a Mac the host's own copies serve a simulator process instead; they talk to
the Mac's kernel, which is what this emulator stands in for. Their data segments sit at 0x1e0...0x1ed..., inside the simulator cache's range
(0x1c0000000-0x2a7e60000), so they are placed at a slide, HOST_SLIDE, as the Mac's kernel slides its cache for such a process.

  - The whole host cache is placed at the slide, as the Mac does for such a process; its pages come through its own slide-info decoding, every
    pointer moved by the same slide.
  - Simulator pages holding pointers into the placeholders are found once, by scanning the simulator cache's data mappings, and those pointers are
    re-pointed by symbol name to the host copies. Those pages are then served through page(), not mapped whole.
"""
import bisect, os, struct
from types import SimpleNamespace
from dyld_cache import Cache

HOST_LIBRARIES = ('/usr/lib/system/libsystem_kernel.dylib', '/usr/lib/system/libsystem_platform.dylib', '/usr/lib/system/libsystem_pthread.dylib')
HOST_SLIDE = 0x180000000  # host 0x180000000.. -> 0x300000000..; clear of the simulator cache and below the guest's other regions
PAGE = 4096


def guest_root(): return (os.environ.get('LUMENWING_SIM_GUEST_ROOT') or '').rstrip('/')


def guest_path(image):
    """An image's path as a simulator process sees it: dyld reports the runtime's own libraries under DYLD_ROOT_PATH, and only the Mac's three without it.
    Without this, CFBundle looked for a framework's resources at /System/Library/..., where the Mac's differently laid out copy answers."""
    path = str(image.path); root = guest_root(); host = (os.environ.get('LUMENWING_SIM_ROOT') or '').rstrip('/')
    if not root or not host: return path
    if hasattr(image, 'cache'): return path if path in HOST_LIBRARIES or path.startswith(root + '/') else root + path
    return root + path[len(host):] if path.startswith(host + '/') else path


class SimHostCache(Cache):
    def canonical(self, name):
        for prefix in (guest_root(), (os.environ.get('LUMENWING_SIM_ROOT') or '').rstrip('/')):
            if prefix and str(name).startswith(prefix + '/'): name = str(name)[len(prefix):]; break  # dyld's own rule for a path under DYLD_ROOT_PATH
        return super().canonical(name)

    def __init__(self, sim_path, host_path):
        super().__init__(sim_path)
        self.host = Cache(host_path)
        sim_low = min(m.address for m in self.mappings); sim_high = max(m.address + m.size for m in self.mappings)
        self.host_ranges = []      # unslid (start, end) of the host libraries' segments, for pointer translation
        self.placeholders = {}     # name -> list of (start, end) of the simulator cache's placeholder segments
        self.placeholder_images = {}  # name -> the simulator cache's own (placeholder) image, kept before the host's takes its place
        for name in HOST_LIBRARIES:
            image = self.host.image(name)
            if image is None: raise ValueError(f'Host cache has no {name}')
            placeholder = Cache.image(self, name)
            self.placeholders[name] = [(vm, vm + span) for vm, span, _, _, prot in placeholder.segments if prot and span <= 64 * 1024 * 1024]
            self.placeholder_images[name] = placeholder
            self.images[name] = image.address + HOST_SLIDE
            self.loaded_images.pop(name, None)
        # The whole host cache is placed, slid as one: the Mac's cache builder turns calls between its libraries into direct branches (measured:
        # host libsystem_kernel/pthread code branched to a branch island in libobjcMsgSend at 0x18808c860), so a host library needs the rest of
        # its cache where it expects it, at the same slide. Pages are mapped only when touched. Measured: the 27.2 host cache spans
        # 0x180000000-0x34bb24000, so it lands at 0x300000000-0x4cbb24000.
        host_low = min(m.address for m in self.host.mappings); host_high = max(m.address + m.size for m in self.host.mappings)
        if host_low + HOST_SLIDE < sim_high and host_high + HOST_SLIDE > sim_low: raise ValueError('Slid host cache overlaps the simulator cache')
        self.host_ranges = [(host_low, host_high)]
        for mapping in self.host.mappings:
            unit = mapping.slide.page_size if mapping.slide else PAGE
            self.mappings.append(SimpleNamespace(address=mapping.address + HOST_SLIDE, size=mapping.size, file=mapping.file, file_offset=mapping.file_offset,
                                                 flags=mapping.flags, protection=mapping.protection, host_mapping=mapping, host_start=mapping.address,
                                                 slide=SimpleNamespace(page_size=unit) if mapping.slide else None))
        self.mappings.sort(key=lambda m: m.address); self.starts = [m.address for m in self.mappings]
        self.patch_simulator_pointers()

    # ----- host side -----
    def host_translate(self, target):
        low, high = self.host_ranges[0]
        tag = target & 0xff00000000000000; address = target & 0x00ffffffffffffff  # slide info v5 keeps a pointer's top byte (high8) apart
        if low <= address < high: return tag | (address + HOST_SLIDE)
        raise ValueError(f'Host cache pointer {target:#x} is outside the host cache')

    def image(self, name):
        image = super().image(name)
        if image is not None and self.canonical(name) in HOST_LIBRARIES:
            # Its header is read at the slide, but its load commands hold the host cache's own addresses: the slide says how far they moved,
            # as for any slid image (vm + slide). Measured 2026-11-30: without it, an export resolver of a host library fell outside its segments.
            image.slide = HOST_SLIDE
        return image

    # ----- simulator side -----
    def patch_simulator_pointers(self):
        import numpy
        targets = {}
        for name in HOST_LIBRARIES:
            placeholder = self.placeholder_images[name]  # each export is one 4-byte slot of the zero-filled __text
            for symbol, record in placeholder.own_exports.items():
                found = self.host.resolve(name, symbol); host_address = found[1]['address'] if found else None  # a resolver export's stub calls its resolver itself
                if host_address is not None: targets[record['address']] = host_address + HOST_SLIDE
        ranges = sorted(r for rs in self.placeholders.values() for r in rs)
        self.sim_patches = {}; unresolved = set()
        for mapping in list(self.mappings):
            if getattr(mapping, 'host_mapping', None) is not None or mapping.protection & 4 or mapping.size > 512 * 1024 * 1024: continue  # text, and the 1 GB symbol-table mapping
            step = 8 * 1024 * 1024
            for chunk in range(0, mapping.size, step):
                data = numpy.frombuffer(os.pread(mapping.file.fileno(), min(step, mapping.size - chunk), mapping.file_offset + chunk), dtype='<u8')  # the file's bytes: no slide info here
                hits = numpy.zeros(len(data), dtype=bool)
                for start, end in ranges: hits |= (data >= start) & (data < end)
                for index in numpy.nonzero(hits)[0]:
                    value = int(data[index]); new = targets.get(value)
                    if new is None: unresolved.add(value); continue
                    address = mapping.address + chunk + int(index) * 8
                    self.sim_patches.setdefault(address // PAGE * PAGE, []).append((address % PAGE, new))
            if any(mapping.address <= page < mapping.address + mapping.size for page in self.sim_patches):
                mapping.patched = True; mapping.slide = SimpleNamespace(page_size=PAGE)
        self.unresolved_placeholder_pointers = sorted(unresolved)

    # ----- pages -----
    def page(self, mapping, index, unsigned_auth=False, aliases=None):
        host = getattr(mapping, 'host_mapping', None)
        if host is not None:
            unit = mapping.slide.page_size if mapping.slide else PAGE
            host_index = (mapping.host_start - host.address) // unit + index
            if host.slide:
                key = (host.address, host_index, unsigned_auth); data = _PAGES.get(key)
                if data is None:
                    data = self.host.page(host, host_index, unsigned_auth, self.host_translate)
                    if len(_PAGES) < PAGES_KEPT: _PAGES[key] = data
                return data
            return self.host.read(host.address + host_index * unit, unit)
        if getattr(mapping, 'patched', False):
            if (index + 1) * PAGE > mapping.size: raise ValueError('Cache page exceeds mapping')
            address = mapping.address + index * PAGE; data = bytearray(self.read(address, PAGE))
            for offset, value in self.sim_patches.get(address, ()): struct.pack_into('<Q', data, offset, value)
            return bytes(data)
        return super().page(mapping, index, unsigned_auth, aliases)

    def read(self, address, size):
        try: return super().read(address, size)
        except ValueError as error:
            if 'outside shared-cache mappings' not in str(error): raise
            # Host __LINKEDIT (export tries, symbols) is read where it is in the host cache; it is not placed in guest memory.
            return self.host.read(address, size)

    def close(self):
        if any(kept is self for kept in _OPEN.values()): return  # kept for the next image of this process, and for its forks
        super().close(); self.host.close()


_OPEN = {}  # (simulator cache, host cache) -> the opened pair. A task forked from one that has it inherits it: opening and re-pointing took 10% of a start.
_PAGES = {}  # decoded host pages, likewise inherited; bounded below
PAGES_KEPT = 2048


def open_cache(path):
    """The cache for this process: a simulator process (LUMENWING_SIM_ROOT, set by arm64_process.simulator_options) gets SimHostCache."""
    host = os.environ.get('LUMENWING_HOST_SHARED_CACHE')
    if os.environ.get('LUMENWING_SIM_ROOT') and host and os.path.basename(str(path)).startswith('dyld_sim_shared_cache'):
        cache = _OPEN.get((str(path), host))
        if cache is None: cache = _OPEN[str(path), host] = SimHostCache(path, host)
        else: cache.loaded_images = {}  # a new image's loader starts with none of the last one's linked images
        return cache
    return Cache(path)
