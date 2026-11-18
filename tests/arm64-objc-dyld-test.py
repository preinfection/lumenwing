"""Tests for wsl/arm64_objc_dyld.py (dyld-side ObjC shared-cache SPI).

1. lookup8 is compared with Apple's C implementation, extracted verbatim from
   Darling's dyld include/objc-shared-cache.h and compiled natively.
2. Real macOS 27.2 cache: the ObjC optimization header, the header_opt_ro image
   list, and the selector perfect-hash table. Every selector reference that
   Apple's cache builder already uniqued in real images (__objc_selrefs) must
   round-trip: _dyld_get_objc_selector(string) == the selref's target address.
"""
import importlib.util
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
import arm64_objc_dyld as od

DARLING_HEADER = Path('/root/darling/src/external/dyld/include/objc-shared-cache.h')
CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')


class Lookup8Tests(unittest.TestCase):
    @unittest.skipUnless(DARLING_HEADER.exists(), 'Darling objc-shared-cache.h is unavailable')
    def test_matches_apple_c_lookup8(self):
        lines = DARLING_HEADER.read_text().replace('\r\n', '\n').split('\n')
        start = next(i for i, l in enumerate(lines) if l.startswith('#define mix64('))
        end = next(i for i in range(start, len(lines)) if not lines[i].rstrip().endswith('\\'))
        mix = '\n'.join(lines[start:end + 1]) + '\n'
        start = next(i for i, l in enumerate(lines)
                     if l.startswith('static uint64_t lookup8(') and not l.rstrip().endswith(';'))
        end = next(i for i in range(start, len(lines)) if lines[i] == '}')
        body = '\n'.join(lines[start:end + 1]) + '\n'
        rng = random.Random(27)
        cases = [(bytes(rng.randrange(256) for _ in range(n)), rng.getrandbits(64)) for n in list(range(0, 80)) * 4]
        cases += [(b'alloc', 0), (b'init', 0x1234), (b'initWithFrame:styleMask:backing:defer:', 0xfeedface)]
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'l8.c'
            source.write_text('#include <stdint.h>\n#include <stddef.h>\n#include <stdio.h>\n' + mix + body.replace('#pragma clang diagnostic push', '').replace('#pragma clang diagnostic pop', '').replace('#pragma clang diagnostic ignored "-Wimplicit-fallthrough"', '') +
                              'int main(void){unsigned n;while(scanf("%u",&n)==1){uint8_t k[256];unsigned long long s;'
                              'for(unsigned i=0;i<n;i++){unsigned v;scanf("%u",&v);k[i]=(uint8_t)v;}scanf("%llu",&s);'
                              'printf("%llu\\n",(unsigned long long)lookup8(k,n,s));}return 0;}\n')
            binary = Path(temp) / 'l8'
            built = subprocess.run(['clang-15', '-O1', '-w', str(source), '-o', str(binary)], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr[-1500:])
            stdin = ''.join(f"{len(k)} {' '.join(map(str, k))} {s}\n" for k, s in cases)
            native = subprocess.run([str(binary)], input=stdin, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(len(native), len(cases))
        for (key, salt), expected in zip(cases, native):
            self.assertEqual(od.lookup8(key, salt), int(expected), (key, salt))


class BlockTests(unittest.TestCase):
    def test_block_invoke_matches_clang_compiled_global_block(self):
        source = ('void sink(void (^b)(int));\n'
                  'static int seen;\n'
                  'void use(void){ sink(^(int x){ seen = x; }); }\n')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'b.c'
            path.write_text(source)
            obj = Path(temp) / 'b.o'
            subprocess.run(['clang-15', '-target', 'arm64-apple-macos11', '-fblocks', '-O1', '-c', str(path), '-o', str(obj)], check=True)
            symbols = subprocess.run(['llvm-nm-15', '-n', str(obj)], capture_output=True, text=True, check=True).stdout
            relocs = subprocess.run(['llvm-objdump-15', '--macho', '-r', str(obj)], capture_output=True, text=True, check=True).stdout
        # The compiler's global block literal points its isa at _NSConcreteGlobalBlock and its
        # invoke slot (offset 16) at the block function: exactly what block_invoke() reads.
        self.assertIn('__NSConcreteGlobalBlock', symbols)
        self.assertRegex(symbols, r'___use_block_invoke')
        const = relocs.split('Relocation information (__DATA,__const)')[1].split('Relocation information')[0]
        offsets = {line.split()[-1]: int(line.split()[0], 16) for line in const.splitlines() if 'UNSIGND' in line}
        isa = offsets['__NSConcreteGlobalBlock']
        self.assertEqual(offsets['___use_block_invoke'] - isa, 16)   # BLOCK_LAYOUT invoke slot
        self.assertEqual(offsets['___block_descriptor_tmp'] - isa, 24)  # descriptor slot
        self.assertEqual(od.BLOCK_LAYOUT.size, 32)
        literal = bytearray(od.BLOCK_LAYOUT.pack(0x111, od.BLOCK_IS_GLOBAL | (1 << 30), 0, 0x2222, 0x3333))
        self.assertEqual(od.block_invoke(lambda a, n: bytes(literal[a - 0x9000:a - 0x9000 + n]), 0x9000), 0x2222)
        layout, descriptor = od.global_block(0xAAA0, 0xBBB0, 0xCCC0)
        self.assertEqual(od.BLOCK_LAYOUT.unpack(layout), (0xAAA0, od.BLOCK_IS_GLOBAL, 0, 0xBBB0, 0xCCC0))
        self.assertEqual(od.BLOCK_DESCRIPTOR.unpack(descriptor), (0, 32))
        with self.assertRaises(ValueError):
            od.block_invoke(lambda a, n: bytes(n), 0x9000)


@unittest.skipUnless(CACHE.exists(), 'macOS 27.2 cache is unavailable')
class RealCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, '/root/macrun-tools/arm64-deps')
        spec = importlib.util.spec_from_file_location('cx', ROOT / 'wsl/arm64-cache-experiment.py')
        cx = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cx)
        cls.execution = cx.CachedExecution(str(CACHE), unsigned_auth=True, max_bytes=256 * 1024 * 1024)
        # Native data only: CacheBridge aliases core-library exports (e.g. the
        # NSObject class) to bridge tokens; this test reads Apple's real values.
        cls.execution.pager.pointer_aliases.clear()
        cls.cache = cls.execution.cache
        cls.opt = od.ObjCCacheOptimizations(cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls.execution.close()

    def fixed(self, address, size):
        self.execution.pager.ensure(address, size)
        return bytes(self.execution.machine.mem_read(address, size))

    def test_header_and_tables_are_inside_the_cache(self):
        self.assertIn(self.opt.version, (1, 2, 3, 4))
        for address in (self.opt.header_opt_ro, self.opt.header_opt_rw, self.opt.selector_table_address,
                        self.opt.class_table_address, self.opt.protocol_table_address):
            self.assertTrue(address)
            self.cache.mapping(address)  # raises if outside every cache mapping
        self.assertEqual(self.opt.relative_selector_base, self.cache.selector_base)

    def test_header_opt_ro_lists_exactly_the_cache_objc_images_in_address_order(self):
        headers = self.opt.headers_ro()
        addresses = [mhdr for _, mhdr, _ in headers]
        self.assertEqual(addresses, sorted(addresses))
        images = set(self.cache.images.values())
        self.assertTrue(set(addresses) <= images)
        self.assertEqual(addresses, self.cache.objc_images)
        names = {address: name for name, address in self.cache.images.items()}
        self.assertIn('/usr/lib/libobjc.A.dylib', {names[a] for a in addresses})
        rw_count, entsize = self.opt.headers_rw()
        self.assertEqual(rw_count, len(headers))
        for _, mhdr, info in headers[:50]:
            version, flags = struct.unpack('<iI', self.cache.read(info, 8))
            self.assertEqual(version, 0)  # objc_image_info.version is always 0

    def test_selector_table_round_trips_every_uniqued_selref(self):
        table = self.opt.selectors
        self.assertGreater(table.occupied, 10000)
        checked = 0
        for library in ('/usr/lib/libobjc.A.dylib', '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation',
                        '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit',
                        '/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI'):
            image = self.cache.image(library)
            for label, address, size, flags in image.sections:
                if label != '__objc_selrefs' or not size:
                    continue
                data = self.fixed(address, size)
                for offset in range(0, size, 8):
                    target = struct.unpack_from('<Q', data, offset)[0]
                    name = table.cstring(target)
                    self.assertEqual(self.opt.get_objc_selector(name), target, (library, name))
                    checked += 1
        self.assertGreater(checked, 5000)

    LIBRARIES = ('/usr/lib/libobjc.A.dylib', '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation',
                 '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit',
                 '/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI')

    def section_pointers(self, image, name):
        for label, address, size, flags in image.sections:
            if label == name and size:
                data = self.fixed(address, size)
                yield from (struct.unpack_from('<Q', data, o)[0] for o in range(0, size, 8))

    def test_class_table_finds_every_classlist_class_with_its_image_index(self):
        classes = self.opt.classes
        ro_index = {mhdr: index for index, mhdr, _ in self.opt.headers_ro()}
        self.assertEqual(self.opt.objc_class_count(), classes.occupied + classes.duplicate_count)
        self.assertGreater(self.opt.objc_class_count(), 30000)
        checked = 0
        for library in self.LIBRARIES:
            image = self.cache.image(library)
            dylib_index = ro_index[image.address]
            for cls in self.section_pointers(image, '__objc_classlist'):
                bits = struct.unpack('<Q', self.fixed(cls + 32, 8))[0]
                ro = bits & 0x00007ffffffffff8
                name = self.opt.selectors.cstring(struct.unpack('<Q', self.fixed(ro + 24, 8))[0])
                self.assertIn((cls, dylib_index), classes.objects(name), (library, name))
                checked += 1
        self.assertGreater(checked, 2000)
        nsobject = self.cache.lookup('/usr/lib/libobjc.A.dylib', '_OBJC_CLASS_$_NSObject')
        self.assertIn(nsobject, [address for address, _ in classes.objects('NSObject')])
        self.assertEqual(classes.objects('MacrunNoSuchClass'), [])

    def test_protocol_table_finds_canonical_protocols_for_every_protolist_entry(self):
        # The cache builder canonicalizes protocols: the table points at one
        # canonical protocol_t per name (placed in libobjc's region), recorded
        # once per declaring image. Image-local protolist copies are not the target.
        protocols = self.opt.protocols
        ro_index = {mhdr: index for index, mhdr, _ in self.opt.headers_ro()}
        checked = 0
        for library in self.LIBRARIES:
            image = self.cache.image(library)
            for protocol in self.section_pointers(image, '__objc_protolist'):
                name = self.opt.selectors.cstring(struct.unpack('<Q', self.fixed(protocol + 8, 8))[0])
                found = protocols.objects(name)
                self.assertTrue(found, (library, name))
                self.assertIn(ro_index[image.address], [dylib for _, dylib in found], (library, name))
                for address, _ in found:
                    canonical = self.opt.selectors.cstring(struct.unpack('<Q', self.fixed(address + 8, 8))[0])
                    self.assertEqual(canonical, name)
                checked += 1
        self.assertGreater(checked, 200)

    def test_section_lookup_kinds_match_real_sections(self):
        foundation = self.cache.image('/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation')
        by_name = {name: (address, size) for name, address, size, flags in foundation.sections}
        self.assertEqual(od.lookup_section_info(foundation.sections, 7), by_name['__objc_selrefs'])
        self.assertEqual(od.lookup_section_info(foundation.sections, 12), by_name['__objc_classlist'])
        self.assertEqual(od.lookup_section_info(foundation.sections, 6), by_name['__objc_imageinfo'])
        self.assertEqual(od.lookup_section_info(foundation.sections, 99), (0, (1 << 64) - 1))
        self.assertEqual(od.lookup_section_info([], 13), (0, 0))
        self.assertEqual(len(od.SECTION_KINDS), 21)  # _dyld_section_location_count

    def test_mapped_info_and_callbacks_layouts(self):
        # libobjc 27.2 init2 reads info->mh at +0 and sectionLocationMetadata at +16.
        data = od.pack_mapped_infos([(0x1000, 0x2000, 0x3000, True, 5), (0x4000, 0x5000, 0, False, 0)])
        self.assertEqual(len(data), 64)
        self.assertEqual(struct.unpack_from('<QQQI', data, 0), (0x1000, 0x2000, 0x3000, 1 | (5 << 1)))
        self.assertEqual(struct.unpack_from('<QQQI', data, 32), (0x4000, 0x5000, 0, 0))
        with self.assertRaises(ValueError):
            od.pack_mapped_infos([(0, 0, 0, False, 1 << 31)])
        # The four callbacks libobjc 27.2 registers (from its 0x180405ab8.. setup).
        callbacks = struct.pack('<5Q', 4, 0x180405db0, 0x18040dd48, 0x180429398, 0x18043f034)
        self.assertEqual(od.unpack_callbacks(callbacks)['init'], 0x18040dd48)
        for address in (0x180405db0, 0x18040dd48, 0x180429398, 0x18043f034):
            self.assertEqual(self.cache.read(address, 4), bytes.fromhex('7f2303d5'))  # pacibsp: real entries
        with self.assertRaises(ValueError):
            od.unpack_callbacks(struct.pack('<5Q', 3, 0, 0, 0, 0))

    def test_enumeration_reports_is_loaded_per_header_index(self):
        objc = self.cache.image('/usr/lib/libobjc.A.dylib')
        index = self.opt.header_index(objc.address)
        self.assertEqual(self.opt.headers_ro()[index][1], objc.address)
        self.assertIsNone(self.opt.header_index(objc.address + 8))
        nsobject = self.cache.lookup('/usr/lib/libobjc.A.dylib', '_OBJC_CLASS_$_NSObject')
        self.assertIn((nsobject, False), self.opt.for_each_objc_class('NSObject', set()))
        self.assertIn((nsobject, True), self.opt.for_each_objc_class('NSObject', {index}))
        self.assertTrue(self.opt.for_each_objc_protocol('NSObject', set()))

    def test_cache_range_and_immutability(self):
        start, length = self.opt.shared_cache_range()
        self.assertEqual(start, self.cache.mappings[0].address)
        for mapping in self.cache.mappings:
            self.assertTrue(start <= mapping.address and mapping.address + mapping.size <= start + length)
        objc = self.cache.image('/usr/lib/libobjc.A.dylib')
        text = next(a for n, a, s, f in objc.sections if n == '__text')
        self.assertTrue(self.opt.is_memory_immutable(text, 64))
        writable = next(m for m in self.cache.mappings if m.protection & 2)
        self.assertFalse(self.opt.is_memory_immutable(writable.address, 8))
        self.assertFalse(self.opt.is_memory_immutable(0x1000, 8))
        self.assertFalse(self.opt.is_memory_immutable(text, 0))
        self.assertFalse(self.opt.some_image_overridden())

    def test_unknown_selector_is_null(self):
        self.assertEqual(self.opt.get_objc_selector('macrunSelectorThatAppleNeverShipped:withSuffix:'), 0)
        self.assertEqual(self.opt.get_objc_selector(''), 0)
        self.assertEqual(self.opt.get_objc_selector('alloc'), self.opt.get_objc_selector(b'alloc'))
        self.assertNotEqual(self.opt.get_objc_selector('alloc'), 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
