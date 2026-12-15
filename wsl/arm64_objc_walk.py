"""Opt-in (LUMENWING_NATIVE_OBJC_WALK=1): _dyld_for_each_objc_class and _dyld_for_each_objc_protocol walk in guest code, as in real dyld.

The normal bridge stops the CPU for the call and again after every block call, and saves and restores 63 registers around the walk. A common
name is in hundreds of cached images, so one question can cost hundreds of stops.

Here the CPU hook only finds the name in the cache's real table. A short guest routine then calls the block for each entry, reading the
table itself. What the block sees is the same as before:
- every entry, in the table's order, until it sets *stop, and none after that;
- isLoaded read from guest memory just before each call, because objc4 sets it as it maps images, also from inside the block;
- its own *stop, on the stack, so nested walks and other guest threads cannot share one.
Any error in the hook goes to the normal bridge with the argument registers unchanged.
"""
import os
import struct
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as r
from arm64_reg_batch import read_x

KINDS = {'__dyld_for_each_objc_class': 'classes', '__dyld_for_each_objc_protocol': 'protocols'}
LIMIT = 65536  # names kept; emptied when full, and a forgotten name is only looked up again
LONGEST = 65536  # CacheBridge.cstring's own limit

# x1 block, x2 first table entry, x3 entry count (at least 1), x4 cache base, x5 first image header, x6 header size
CODE = struct.pack('<33I',
    0xa9bb7bfd,  # stp x29, x30, [sp, #-80]!
    0x910003fd,  # mov x29, sp
    0xa90153f3,  # stp x19, x20, [sp, #16]
    0xa9025bf5,  # stp x21, x22, [sp, #32]
    0xa90363f7,  # stp x23, x24, [sp, #48]
    0x390103ff,  # strb wzr, [sp, #64]        bool stop = false
    0xaa0103f3,  # mov x19, x1
    0xaa0203f4,  # mov x20, x2
    0x8b030c55,  # add x21, x2, x3, lsl #3    end of the entries
    0xaa0403f6,  # mov x22, x4
    0xaa0503f7,  # mov x23, x5
    0xaa0603f8,  # mov x24, x6
    # next:
    0xf8408689,  # ldr x9, [x20], #8          isDuplicate:1, objectCacheOffset:47, dylibObjCIndex:16
    0xd341bd21,  # ubfx x1, x9, #1, #47
    0x8b160021,  # add x1, x1, x22            the object
    0xd370fd2a,  # lsr x10, x9, #48
    0x9b185d4a,  # madd x10, x10, x24, x23
    0xf940014a,  # ldr x10, [x10]
    0x12000142,  # and w2, w10, #1            isLoaded, read now
    0xaa1303e0,  # mov x0, x19
    0x910103e3,  # add x3, sp, #64            &stop
    0xf9400a68,  # ldr x8, [x19, #16]         block->invoke
    0xd63f0100,  # blr x8
    0x394103e9,  # ldrb w9, [sp, #64]
    0x35000069,  # cbnz w9, done
    0xeb15029f,  # cmp x20, x21
    0x54fffe41,  # b.ne next
    # done:
    0xa94363f7,  # ldp x23, x24, [sp, #48]
    0xa9425bf5,  # ldp x21, x22, [sp, #32]
    0xa94153f3,  # ldp x19, x20, [sp, #16]
    0xa8c57bfd,  # ldp x29, x30, [sp], #80
    0xd2800000,  # mov x0, #0                 as the bridge answers
    0xd65f03c0)  # ret


def entries(table, name):
    """(address of the first entry, count) for a name in an ObjectHashTable, or None. objects() checks the entries as it decodes them."""
    found = table.objects(name)
    if not found: return None
    index = table.try_get_index(name)
    duplicate, value, count = table._entry(table.objects_address + 8 * index)
    return (table.duplicates_address + 8 * value, count) if duplicate else (table.objects_address + 8 * index, 1)


class ObjCWalk:
    def __init__(self, bridge, intercept, kinds):
        from arm64_objc_dyld import ObjectHashTable
        self.bridge = bridge; self.machine = bridge.machine; self.intercept = intercept; self.kinds = kinds
        cache = bridge.cache; self.base = cache.base
        self.tables = {kind: ObjectHashTable(cache.read, cache.objc_tables[kind], cache.base) for kind in set(kinds.values())}
        header = cache.objc_tables['headerInfoRW']
        self.headers = header + 8
        self.stride = struct.unpack('<I', bridge.read(header + 4, 4))[0]  # entsize, fixed when the cache was built
        self.known = {}; self.handles = []
        self.walks = self.absent = self.offered = self.fallbacks = 0
        # Beside the bridge's thunks and outside their hook range, so running it stops nothing.
        self.entry = bridge.CODE + bridge.CODE_SIZE
        self.machine.mem_map(self.entry, 16384)
        self.machine.mem_write(self.entry, CODE)
        self.machine.mem_protect(self.entry, 16384, 5)

    def name(self, pointer):
        """CacheBridge.cstring without paging memory in: an unmapped page raises here, and the bridge then maps it."""
        if not pointer: raise ValueError('Unexpected NULL C string')
        result = b''
        while len(result) < LONGEST:
            length = min(256, 4096 - (pointer + len(result) & 4095))
            data = bytes(self.machine.mem_read(pointer + len(result), length)); end = data.find(b'\0')
            if end >= 0: return result + data[:end]
            result += data
        raise ValueError('Guest C string exceeds bridge budget')

    def hook(self, uc, address, size, user):
        try:
            registers = read_x(self.machine, 31)
            kind = self.kinds[address]; key = (kind, self.name(registers[0]))
            if key in self.known: found = self.known[key]
            else:
                found = entries(self.tables[kind], key[1])
                if len(self.known) >= LIMIT: self.known.clear()
                self.known[key] = found
            write = self.machine.reg_write
            if found is None:
                write(r.UC_ARM64_REG_PC, registers[30]); write(r.UC_ARM64_REG_X0, 0)
                self.absent += 1
                return
            for register, value in ((r.UC_ARM64_REG_X2, found[0]), (r.UC_ARM64_REG_X3, found[1]), (r.UC_ARM64_REG_X4, self.base),
                                    (r.UC_ARM64_REG_X5, self.headers), (r.UC_ARM64_REG_X6, self.stride)): write(register, value)
            write(r.UC_ARM64_REG_PC, self.entry)  # x30 still holds the caller, so the routine returns there
            self.walks += 1; self.offered += found[1]
        except Exception:
            # x2 to x6 are not arguments of these functions, so the bridge sees the question as it was asked.
            self.fallbacks += 1
            self.intercept(uc, address, size, user)

    def report(self):
        """offered: entries in the walked lists. A block that stops early sees fewer."""
        return dict(walks=self.walks, offered=self.offered, absent=self.absent, fallbacks=self.fallbacks, names=len(self.known))


def install(bridge, intercept):
    """The addresses answered here, which must not get the normal stopping hook as well."""
    if os.environ.get('LUMENWING_NATIVE_OBJC_WALK') != '1' or os.environ.get('LUMENWING_SIM_ROOT'): return set()
    cache = getattr(bridge, 'cache', None)
    if cache is None or getattr(bridge.machine, 'macrun_shared_backend', False): return set()
    if cache.objc_tables.get('headerInfoRW') is None: return set()
    kinds = {address: KINDS[name] for address, name in bridge.calls.items()
             if name in KINDS and cache.objc_tables.get(KINDS[name]) and not bridge.CODE <= address < bridge.CODE + bridge.CODE_SIZE}
    if not kinds: return set()
    walk = bridge.objc_walk = ObjCWalk(bridge, intercept, kinds)
    for address in kinds:
        walk.handles.append(bridge.machine.hook_add(UC_HOOK_CODE, walk.hook, begin=address, end=address))
    return set(kinds)
