"""dyld-side Objective-C shared-cache optimization SPI for the ARM64 runtime.

Native objc4 (macOS 27.2 libobjc) asks dyld for the shared cache's precomputed
ObjC tables. This module answers those queries from the REAL cache data; it does
not invent tables. Sources (on disk under /root/macrun-tools/runtime-assets):
  DyldSharedCache.h   ObjCOptimizationHeader (cache header objcOptsOffset)
  OptimizerObjC.h     StringHashTable / SelectorHashTable, objc_headeropt_ro_t,
                      objc_header_info_ro_t<uint64_t>
  Darling dyld include/objc-shared-cache.h  lookup8 (Bob Jenkins, public domain)

Pure functions over a dyld_cache.Cache plus a byte reader. Wiring the libdyld
trap names to these functions is the bridge owner's job.
"""
import struct

MASK64 = (1 << 64) - 1
GOLDEN = 0x9e3779b97f4a7c13
MAX_TABLE_CAPACITY = 1 << 24
MAX_SELECTOR = 4096


def _mix64(a, b, c):
    a = (a - b - c) & MASK64; a ^= c >> 43
    b = (b - c - a) & MASK64; b ^= (a << 9) & MASK64
    c = (c - a - b) & MASK64; c ^= b >> 8
    a = (a - b - c) & MASK64; a ^= c >> 38
    b = (b - c - a) & MASK64; b ^= (a << 23) & MASK64
    c = (c - a - b) & MASK64; c ^= b >> 5
    a = (a - b - c) & MASK64; a ^= c >> 35
    b = (b - c - a) & MASK64; b ^= (a << 49) & MASK64
    c = (c - a - b) & MASK64; c ^= b >> 11
    a = (a - b - c) & MASK64; a ^= c >> 12
    b = (b - c - a) & MASK64; b ^= (a << 18) & MASK64
    c = (c - a - b) & MASK64; c ^= b >> 22
    return a, b, c


def lookup8(key, level):
    """Bob Jenkins' lookup8, exactly as objc-shared-cache.h uses it."""
    k = bytes(key)
    length = len(k)
    a = b = level & MASK64
    c = GOLDEN
    pos = 0
    remaining = length
    while remaining >= 24:
        a = (a + int.from_bytes(k[pos:pos + 8], 'little')) & MASK64
        b = (b + int.from_bytes(k[pos + 8:pos + 16], 'little')) & MASK64
        c = (c + int.from_bytes(k[pos + 16:pos + 24], 'little')) & MASK64
        a, b, c = _mix64(a, b, c)
        pos += 24
        remaining -= 24
    c = (c + length) & MASK64
    tail = k[pos:]
    # The first byte of c is reserved for the length: bytes 16..22 go to c<<8.
    for i in range(min(remaining, 23) - 1, 15, -1):
        c = (c + (tail[i] << (8 * (i - 15)))) & MASK64
    for i in range(min(remaining, 16) - 1, 7, -1):
        b = (b + (tail[i] << (8 * (i - 8)))) & MASK64
    for i in range(min(remaining, 8) - 1, -1, -1):
        a = (a + (tail[i] << (8 * i))) & MASK64
    a, b, c = _mix64(a, b, c)
    return c


class StringHashTable:
    """OptimizerObjC.h StringHashTable at a cache address (read-only view)."""
    # version, capacity, occupied, shift, mask (u32), padding, salt (u64 at +24)
    HEADER = struct.Struct('<IIIII4xQ')

    def __init__(self, read, address):
        self.read = read
        self.address = address
        (self.version, self.capacity, self.occupied, self.shift, self.mask,
         self.salt) = self.HEADER.unpack(read(address, self.HEADER.size))
        if self.capacity > MAX_TABLE_CAPACITY or self.occupied > self.capacity:
            raise ValueError('ObjC string hash table exceeds bounds')
        if self.mask & (self.mask + 1) or self.mask >= 1 << 24:
            raise ValueError('ObjC string hash table mask is not a power of two minus one')
        self.scramble = struct.unpack('<256I', read(address + self.HEADER.size, 1024))
        self.tab_address = address + self.HEADER.size + 1024
        self.check_address = self.tab_address + self.mask + 1
        self.offsets_address = self.check_address + self.capacity

    def hash(self, key):
        value = lookup8(key, self.salt)
        high = 0 if self.shift == 64 else value >> self.shift
        tab = self.read(self.tab_address + (value & self.mask), 1)[0]
        return (high ^ self.scramble[tab]) & 0xffffffff

    @staticmethod
    def checkbyte(key):
        return ((key[0] & 0x7) << 5) | (len(key) & 0x1f)

    def cstring(self, address, limit=MAX_SELECTOR + 1):
        data = bytearray()
        while len(data) < limit:
            chunk = self.read(address + len(data), 64)
            end = chunk.find(b'\0')
            if end >= 0:
                data.extend(chunk[:end])
                return bytes(data)
            data.extend(chunk)
        raise ValueError('ObjC table string exceeds bound')

    def try_get_index(self, key):
        if not key:
            return None
        index = self.hash(key)
        if index >= self.capacity:
            return None
        if self.read(self.check_address + index, 1)[0] != self.checkbyte(key):
            return None
        offset = struct.unpack('<i', self.read(self.offsets_address + 4 * index, 4))[0]
        if offset == 0:
            return None
        # strcmp, as tryGetIndex does: a stored name longer than key is a plain mismatch, so only key's length plus its NUL matter.
        if self.read(self.address + offset, len(key) + 1) != key + b'\0':
            return None
        return index

    def string_address(self, index):
        offset = struct.unpack('<i', self.read(self.offsets_address + 4 * index, 4))[0]
        return self.address + offset if offset else None


# dyld_priv.h enum _dyld_section_location_kind (apple-oss-distributions/dyld,
# main branch; the header states entries are append-only and never reordered).
# Verified against 27.2 libobjc: load_images (init2) looks up kind 13 first.
SECTION_KINDS = (
    ('__TEXT', '__swift5_protos'), ('__TEXT', '__swift5_proto'), ('__TEXT', '__swift5_types'),
    ('__TEXT', '__swift5_replace'), ('__TEXT', '__swift5_replac2'), ('__TEXT', '__swift5_acfuncs'),
    ('DATA', '__objc_imageinfo'), ('DATA', '__objc_selrefs'), ('DATA', '__objc_msgrefs'),
    ('DATA', '__objc_classrefs'), ('DATA', '__objc_superrefs'), ('DATA', '__objc_protorefs'),
    ('DATA', '__objc_classlist'), ('DATA', '__objc_nlclslist'), ('DATA', '__objc_stublist'),
    ('DATA', '__objc_catlist'), ('DATA', '__objc_catlist2'), ('DATA', '__objc_nlcatlist'),
    ('DATA', '__objc_protolist'), ('DATA', '__objc_fork_ok'), ('DATA', '__objc_rawisa'),
)
SECTION_UNKNOWN = (0, (1 << 64) - 1)  # { nullptr, -1 }
SECTION_ABSENT = (0, 0)               # { nullptr, 0 }
MAPPED_INFO = struct.Struct('<QQQI4x')  # mh, path, sectionLocationMetadata, refsOptimized:1|flags:31
CALLBACKS_V4 = struct.Struct('<QQQQQ')  # version(4), mapped3, init2, unmapped, patches


def lookup_section_info(sections, kind):
    """_dyld_lookup_section_info result (buffer, bufferSize) for one image.

    `sections` is the image's (sectname, address, size, flags) list. The image's
    section table only carries section names: TEXT kinds are __swift5_* and DATA
    kinds __objc_*, whose names do not occur in other segments of Apple images.
    """
    if not 0 <= kind < len(SECTION_KINDS):
        return SECTION_UNKNOWN
    wanted = SECTION_KINDS[kind][1]
    for name, address, size, flags in sections:
        if name == wanted:
            return (address, size)
    return SECTION_ABSENT


def pack_mapped_infos(records):
    """Serialize _dyld_objc_notify_mapped_info[] for the mapped3 callback.

    records: iterable of (mh, path_ptr, section_handle, refs_optimized, flags)."""
    data = bytearray()
    for mh, path, handle, optimized, flags in records:
        if flags >> 31:
            raise ValueError('mapped-info flags exceed 31 bits')
        data += MAPPED_INFO.pack(mh, path, handle, (1 if optimized else 0) | (flags << 1))
    return bytes(data)


# Blocks ABI (Block_private.h): struct Block_layout { void *isa; int32_t flags;
# int32_t reserved; invoke; struct Block_descriptor_1 *descriptor; } and
# struct Block_descriptor_1 { unsigned long reserved; unsigned long size; }.
BLOCK_IS_GLOBAL = 1 << 28
BLOCK_LAYOUT = struct.Struct('<QiiQQ')
BLOCK_DESCRIPTOR = struct.Struct('<QQ')


def block_invoke(read, block):
    """Address of a guest block's invoke function (call it with the block as x0)."""
    if not block:
        raise ValueError('NULL block')
    isa, flags, reserved, invoke, descriptor = BLOCK_LAYOUT.unpack(read(block, BLOCK_LAYOUT.size))
    if not invoke:
        raise ValueError(f'Block {block:#x} has no invoke function')
    return invoke


def global_block(concrete_global_block_class, invoke, descriptor_address):
    """(layout bytes, descriptor bytes) for a dyld-provided global block, such as
    _dyld_objc_mark_image_mutable. Place the descriptor at descriptor_address.
    The isa must be libsystem_blocks' _NSConcreteGlobalBlock."""
    layout = BLOCK_LAYOUT.pack(concrete_global_block_class, BLOCK_IS_GLOBAL, 0, invoke, descriptor_address)
    return layout, BLOCK_DESCRIPTOR.pack(0, BLOCK_LAYOUT.size)


def unpack_callbacks(data):
    """Decode struct _dyld_objc_callbacks_v4; other versions are rejected."""
    version = struct.unpack_from('<Q', data)[0]
    if version != 4:
        raise ValueError(f'Unsupported _dyld_objc_callbacks version {version}')
    version, mapped, init, unmapped, patches = CALLBACKS_V4.unpack_from(data)
    return dict(version=version, mapped=mapped, init=init, unmapped=unmapped, patches=patches)


class ObjectHashTable(StringHashTable):
    """OptimizerObjC.h ObjectHashTable (ClassHashTable / ProtocolHashTable).

    After the string table's int32 offsets[capacity]: ObjectData
    objectOffsets[capacity] (u64 bitfield isDuplicate:1, objectCacheOffset:47
    from the cache base, dylibObjCIndex:16 into header_opt), then u32
    duplicateCount and ObjectData duplicateOffsets[duplicateCount]; a duplicate
    entry holds {isDuplicate=1, index:47, count:16} into that array.
    """
    MAX_DUPLICATES = 1 << 20

    def __init__(self, read, address, cache_base):
        super().__init__(read, address)
        self.cache_base = cache_base
        self.objects_address = self.offsets_address + 4 * self.capacity
        self.duplicate_count = struct.unpack('<I', read(self.objects_address + 8 * self.capacity, 4))[0]
        if self.duplicate_count > self.MAX_DUPLICATES:
            raise ValueError('ObjC object hash table duplicate count exceeds bound')
        self.duplicates_address = self.objects_address + 8 * self.capacity + 4

    def _entry(self, address):
        raw = struct.unpack('<Q', self.read(address, 8))[0]
        return raw & 1, (raw >> 1) & ((1 << 47) - 1), raw >> 48

    def objects(self, name):
        """[(object address, dylibObjCIndex)] for every implementation of name."""
        if isinstance(name, str):
            name = name.encode('utf8')
        index = self.try_get_index(name)
        if index is None:
            return []
        duplicate, value, extra = self._entry(self.objects_address + 8 * index)
        if not duplicate:
            return [(self.cache_base + value, extra)]
        if value + extra > self.duplicate_count:
            raise ValueError('ObjC duplicate object range exceeds the table')
        result = []
        for position in range(value, value + extra):
            flag, offset, dylib = self._entry(self.duplicates_address + 8 * position)
            if flag:
                raise ValueError('Nested ObjC duplicate object entry')
            result.append((self.cache_base + offset, dylib))
        return result

    def count(self):
        """ClassHashTable::classCount(): occupied + duplicateCount."""
        return self.occupied + self.duplicate_count


class ObjCCacheOptimizations:
    """The cache's ObjCOptimizationHeader and the tables it locates."""
    HEADER = struct.Struct('<IIQQQQQQ')

    def __init__(self, cache, read=None):
        self.cache = cache
        self.read = read or cache.read
        header = cache.read(cache.base, 480)
        offset, size = struct.unpack_from('<QQ', header, 464)
        if not offset or size < self.HEADER.size:
            raise ValueError('Shared cache has no ObjC optimization header')
        self.address = cache.base + offset
        (self.version, self.flags, ro, rw, selectors, classes, protocols,
         relative_base) = self.HEADER.unpack(self.read(self.address, self.HEADER.size))
        if self.version not in (1, 2, 3, 4):
            raise ValueError(f'Unknown ObjC optimization header version {self.version}')
        self.header_opt_ro = cache.base + ro if ro else 0
        self.header_opt_rw = cache.base + rw if rw else 0
        self.selector_table_address = cache.base + selectors if selectors else 0
        self.class_table_address = cache.base + classes if classes else 0
        self.protocol_table_address = cache.base + protocols if protocols else 0
        self.relative_selector_base = cache.base + relative_base if relative_base else 0
        self._selectors = None
        self._classes = None
        self._protocols = None

    @property
    def classes(self):
        if self._classes is None:
            if not self.class_table_address:
                raise ValueError('Shared cache has no class hash table')
            self._classes = ObjectHashTable(self.read, self.class_table_address, self.cache.base)
        return self._classes

    @property
    def protocols(self):
        if self._protocols is None:
            if not self.protocol_table_address:
                raise ValueError('Shared cache has no protocol hash table')
            self._protocols = ObjectHashTable(self.read, self.protocol_table_address, self.cache.base)
        return self._protocols

    def objc_class_count(self):
        """_dyld_objc_class_count(): ClassHashTable::classCount()."""
        return self.classes.count()

    def for_each_objc_class(self, name, loaded_indexes):
        """[(classPtr, isLoaded)] for _dyld_for_each_objc_class's block.

        isLoaded: the class's image (header_opt index) was already passed to
        objc's mapped notifier (dyld_priv.h)."""
        return [(address, index in loaded_indexes) for address, index in self.classes.objects(name)]

    def for_each_objc_protocol(self, name, loaded_indexes):
        return [(address, index in loaded_indexes) for address, index in self.protocols.objects(name)]

    def header_index(self, mach_header):
        """header_opt_ro index of a cache image, or None (binary search like dyld)."""
        headers = self.headers_ro()
        lo, hi = 0, len(headers) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            address = headers[mid][1]
            if address == mach_header:
                return mid
            if mach_header < address:
                hi = mid - 1
            else:
                lo = mid + 1
        return None

    def shared_cache_range(self):
        """_dyld_get_shared_cache_range: (start, length) of the mapped cache."""
        start = self.cache.mappings[0].address
        end = max(m.address + m.size for m in self.cache.mappings)
        return start, end - start

    def is_memory_immutable(self, address, length):
        """True only inside one cache mapping whose protection lacks write.

        Loaded non-cache images are the loader's to answer; this covers the cache."""
        if length <= 0:
            return False
        for mapping in self.cache.mappings:
            if mapping.address <= address and address + length <= mapping.address + mapping.size:
                return not mapping.protection & 2
        return False

    @staticmethod
    def some_image_overridden():
        """dyld_shared_cache_some_image_overridden: this runtime never loads an
        on-disk copy of a cache dylib instead of the cache image."""
        return False

    @property
    def selectors(self):
        if self._selectors is None:
            if not self.selector_table_address:
                raise ValueError('Shared cache has no selector hash table')
            self._selectors = StringHashTable(self.read, self.selector_table_address)
        return self._selectors

    def get_objc_selector(self, name):
        """_dyld_get_objc_selector(const char*): the cache's unique selector, or 0."""
        if isinstance(name, str):
            name = name.encode('utf8')
        index = self.selectors.try_get_index(name)
        return 0 if index is None else self.selectors.string_address(index)

    def headers_ro(self):
        """(index, mach_header address, objc_image_info address) for every RO entry.

        OptimizerObjC.h documents {int64 mhdr_offset, int64 info_offset}, each
        relative to its own field. The 27.2 cache uses entsize 24: the third
        field is not described by the on-disk sources and is not interpreted.
        """
        count, entsize = struct.unpack('<II', self.read(self.header_opt_ro, 8))
        if entsize not in (16, 24) or count > 32768:
            raise ValueError('Unknown objc_headeropt_ro_t layout')
        data = self.read(self.header_opt_ro + 8, count * entsize)
        result = []
        for index in range(count):
            element = self.header_opt_ro + 8 + index * entsize
            mhdr, info = struct.unpack_from('<qq', data, index * entsize)
            result.append((index, element + mhdr, element + 8 + info))
        return result

    def headers_rw(self):
        """(count, entsize) of objc_headeropt_rw_t; entries are objc's to update."""
        count, entsize = struct.unpack('<II', self.read(self.header_opt_rw, 8))
        if count > 32768 or entsize not in (8, 16):
            raise ValueError('Unknown objc_headeropt_rw_t layout')
        return count, entsize
