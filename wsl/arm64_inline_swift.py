"""Opt-in (LUMENWING_SWIFT_INLINE=1): answer __dyld_find_protocol_conformance inside the CPU hook.

The normal bridge stops the CPU, runs the lookup in the runner loop and starts the CPU again. Measured 2026-12-13: SWBBuildService asks
215,313 times in one unchanged Hello build, 9.6 s in total, with very few different questions.

What is kept: the candidate entries for a question, in dyld's order. They come from read-only tables in the cache file and cannot change.
What is never kept: whether a candidate's image is loaded. objc4 sets that bit in guest memory as it maps images, so it is read for every call.
Anything unusual (an unmapped header page, an unknown header size, any error) goes to the normal bridge with the registers unchanged.
"""
import os
import struct
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as r
from arm64_reg_batch import read_x

NAME = '__dyld_find_protocol_conformance'
LIMIT = 65536  # questions kept; the table is emptied when full, and a forgotten answer is only read again


class InlineSwift:
    def __init__(self, bridge, intercept):
        self.bridge = bridge; self.machine = bridge.machine; self.intercept = intercept
        self.known = {}; self.handles = []
        self.hits = self.lookups = self.fallbacks = 0

    def candidates(self, protocol, metadata, descriptor):
        """(cache offset, image index) pairs: the type table's, then the metadata table's. The first one from a loaded image is the answer,
        which is what CacheBridge.swift_api finds by asking the second table only when the first has no loaded entry."""
        cache = self.bridge.cache; base = cache.base; end = base + cache.region_size
        if not base <= protocol < end: return ()
        # A pointer outside the cache cannot be in either table. One shared key for all of them keeps heap metadata from filling the table.
        if not base <= metadata < end: metadata = 0
        if not base <= descriptor < end: descriptor = 0
        key = (protocol, metadata, descriptor)
        found = self.known.get(key)
        if found is not None:
            self.hits += 1
            return found
        swift = cache.swift_optimizations(); entries = []
        if swift is not None:
            if descriptor and swift.types is not None: entries += swift.types.find_conformances(descriptor - base, protocol - base)
            if metadata and swift.metadata is not None: entries += swift.metadata.find_conformances(metadata - base, protocol - base)
        if len(self.known) >= LIMIT: self.known.clear()
        found = self.known[key] = tuple(entries)
        self.lookups += 1
        return found

    def loaded(self, index):
        """CacheBridge.objc_image_loaded without paging memory in: an unmapped page raises here, and the bridge then maps it."""
        table = self.bridge.cache.objc_tables.get('headerInfoRW')
        if table is None: return False
        size = self.bridge.__dict__['objc_header_entry_size']  # KeyError until the bridge has read it once
        return bool(struct.unpack('<Q', self.machine.mem_read(table + 8 + index * size, 8))[0] & 1)

    def hook(self, uc, address, size, user):
        wrote = False
        try:
            registers = read_x(self.machine, 31)
            protocol, metadata, descriptor = registers[:3]
            descriptor_found, status = 0, 2  # _dyld_protocol_conformance_result_kind_not_found
            for offset, index in self.candidates(protocol, metadata, descriptor):
                if self.loaded(index):
                    descriptor_found, status = self.bridge.cache.base + offset, 0
                    break
            wrote = True
            self.machine.reg_write(r.UC_ARM64_REG_X1, descriptor_found)
            self.machine.reg_write(r.UC_ARM64_REG_X0, status)
            self.machine.reg_write(r.UC_ARM64_REG_PC, registers[30])  # last: the hook changes nothing unless all of it worked
        except Exception:
            self.fallbacks += 1
            if wrote:
                self.machine.reg_write(r.UC_ARM64_REG_X0, protocol)
                self.machine.reg_write(r.UC_ARM64_REG_X1, metadata)
            self.intercept(uc, address, size, user)

    def report(self):
        return dict(hits=self.hits, lookups=self.lookups, fallbacks=self.fallbacks, questions=len(self.known))


def install(bridge, intercept):
    """The addresses answered here, which must not get the normal stopping hook as well."""
    if os.environ.get('LUMENWING_SWIFT_INLINE') != '1': return set()
    if getattr(bridge, 'cache', None) is None or getattr(bridge.machine, 'macrun_shared_backend', False): return set()
    entries = [address for address, name in bridge.calls.items()
               if name == NAME and not bridge.CODE <= address < bridge.CODE + bridge.CODE_SIZE]
    if not entries: return set()
    inline = bridge.inline_swift = InlineSwift(bridge, intercept)
    for address in entries:
        inline.handles.append(bridge.machine.hook_add(UC_HOOK_CODE, inline.hook, begin=address, end=address))
    return set(entries)
