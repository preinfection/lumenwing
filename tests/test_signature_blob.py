"""Read-only CS_OPS_BLOB handling, including Darwin length probes."""
from pathlib import Path
import struct
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import arm64_codesign as cs


def fixture():
    directory = struct.pack(">6I", cs.MAGIC_CODEDIRECTORY, 29, 0, 0, 0, 24) + b"test\0"
    blob = struct.pack(">5I", cs.MAGIC_SUPERBLOB, 20 + len(directory), 1, 0, 20) + directory
    header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 2, 2, 1, 16, 0, 0)
    return header + struct.pack("<4I", 0x1d, 16, 48, len(blob)+12) + blob + bytes(12), blob


class BlobTest(unittest.TestCase):
    def setUp(self):
        self.writes = []
        self.kernel = SimpleNamespace(writable_pointer=lambda addr, size: addr == 4096 and size <= 4096,
            machine=SimpleNamespace(mem_write=lambda addr, data: self.writes.append(bytes(data))))
        self.data, self.blob = fixture()
        self.signed = cs._parse(self.data)

    def read(self, size, addr=4096):
        return cs.copy_signature_blob(self.kernel, self.signed, addr, size)

    def test_length_and_exact_bytes(self):
        self.assertEqual(self.signed["identity"], "test")
        self.assertEqual(self.read(7), 34)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.read(8), 34)
        self.assertEqual(self.writes.pop(), struct.pack(">II", 0, len(self.blob)))
        for size in (len(self.blob), 1024):
            self.assertEqual(self.read(size), 0)
            self.assertEqual(self.writes.pop(), self.blob)

    def test_unsigned_or_bad_destination(self):
        self.assertEqual(self.read(8, 0), 14)
        self.assertEqual(self.read(512, 0), 14)
        self.signed = None
        self.assertEqual(self.read(512), 22)
        self.assertEqual(self.writes, [])

    def test_invalid_claimed_length(self):
        for n in (0, 12, len(self.blob)-1, len(self.data)+1):
            data = bytearray(self.data)
            struct.pack_into(">I", data, 52, n)
            self.signed = cs._parse(data)
            self.assertEqual(self.read(512), 22)
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
