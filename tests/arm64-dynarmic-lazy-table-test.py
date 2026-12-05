"""Verify the opt-in Dynarmic page table on a large pointer-backed mapping."""

import ctypes
import mmap
import os
from pathlib import Path
import struct
import unittest

from unicorn import (
    Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_ERR_READ_UNMAPPED, UC_ERR_WRITE_PROT,
    UC_HOOK_MEM_READ, UC_PROT_ALL, UC_PROT_READ,
)
from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1


@unittest.skipUnless(os.environ.get('LUMENWING_DYNARMIC_LAZY_TABLE') == '1', 'requires the opt-in Dynarmic build')
class LazyTable(unittest.TestCase):
    def test_materializes_only_accessed_pages_and_keeps_permissions_and_hooks(self):
        code, address, size, page = 0x10000, 0x10000000, 64 << 20, 4096
        guest = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        guest.mem_map(code, page)
        guest.mem_write(code, struct.pack('<II', 0x39400001, 0x39000001))  # ldrb, strb
        backend = ctypes.CDLL(str(Path(os.environ['LIBUNICORN_PATH']) / 'libunicorn.so.2'))
        counters = backend.uc_macrun_dynarmic_counts
        counters.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
        counters.restype = None

        def slow_loads():
            values = (ctypes.c_uint64 * 7)()
            counters(guest._uch, values)
            return values[4]

        def read(target):
            guest.reg_write(UC_ARM64_REG_X0, target)
            guest.emu_start(code, code + 4)
            return guest.reg_read(UC_ARM64_REG_X1)

        def write(target, value):
            guest.reg_write(UC_ARM64_REG_X0, target)
            guest.reg_write(UC_ARM64_REG_X1, value)
            guest.emu_start(code + 4, code + 8)

        with mmap.mmap(-1, size) as data, mmap.mmap(-1, page) as replacement:
            data[0], data[-1], replacement[0] = 41, 64, 17
            backing = ctypes.addressof(ctypes.c_ubyte.from_buffer(data))
            guest.mem_map_ptr(address, size, UC_PROT_ALL, backing)
            initial = slow_loads()
            self.assertEqual(read(address), 41)
            self.assertEqual(slow_loads(), initial + 1)
            self.assertEqual(read(address), 41)
            self.assertEqual(slow_loads(), initial + 1)
            self.assertEqual(read(address + size - 1), 64)
            self.assertEqual(slow_loads(), initial + 2)
            write(address, 72)
            self.assertEqual(data[0], 72)

            hits = []
            hook = guest.hook_add(UC_HOOK_MEM_READ, lambda _u, _a, target, _s, _v, _d: hits.append(target))
            self.assertEqual(read(address), 72)
            self.assertEqual(hits, [address])
            guest.hook_del(hook)
            self.assertEqual(read(address), 72)

            guest.mem_protect(address, page, UC_PROT_READ)
            with self.assertRaises(UcError) as fault:
                write(address, 55)
            self.assertEqual(fault.exception.errno, UC_ERR_WRITE_PROT)
            self.assertEqual(data[0], 72)
            guest.mem_unmap(address, page)
            with self.assertRaises(UcError) as fault:
                read(address)
            self.assertEqual(fault.exception.errno, UC_ERR_READ_UNMAPPED)

            backing = ctypes.addressof(ctypes.c_ubyte.from_buffer(replacement))
            guest.mem_map_ptr(address, page, UC_PROT_ALL, backing)
            self.assertEqual(read(address), 17)
            self.assertEqual(read(address + size - 1), 64)
            guest.mem_unmap(address, size)


if __name__ == '__main__':
    unittest.main()
