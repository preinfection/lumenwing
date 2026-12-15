import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
from arm64_ca_relocation import center_clipped_bezel


class BezelTests(unittest.TestCase):
    mapping = dict(window=10, context=10, ordered=True, width=320, height=320)
    child = struct.pack("<Q", 0x123456789)
    host = (struct.pack("<dd", 320, 320) + bytes.fromhex("00010100000001000000")
            + child + b"NSHostingView DVTBezelAlertContentView")

    def record(self, x=0, y=0, width=0):
        return (self.child + bytes(29) + bytes.fromhex("ff000101119f0f00006002804080010512000000")
                + struct.pack("<6d", x, y, 0, 0, width, 0))

    def apply(self, data, anchors, **mapping):
        parts = [(2, data, "stream"), (3, b"untouched", "surface")]
        return center_clipped_bezel(parts, dict(self.mapping, **mapping), anchors)

    def test_centers_presentation_copy_and_later_animation(self):
        anchors = {}
        for data in (self.record() + self.host, self.record(47, 47)):
            parts, offset = self.apply(data, anchors)
            self.assertEqual(offset, 57)
            self.assertEqual(parts[0][1], data[:57] + struct.pack("<dd", 160, 160) + data[73:])
            self.assertEqual(parts[1], (3, b"untouched", "surface"))

    def test_only_matching_window_and_anchor(self):
        anchors = {}
        self.assertIsNone(self.apply(self.record(), anchors)[1])
        self.apply(self.host, anchors)
        for change in (dict(window=9), dict(context=1), dict(ordered=False),
                       dict(width=500), dict(width=480, height=480)):
            self.assertIsNone(self.apply(self.record(), anchors, **change)[1])

    def test_other_or_malformed_layers_are_preserved(self):
        for data in (self.record() + self.host.replace(b"DVTBezel", b"Other"),
                     self.record() + b"DVTBezelAlertContentView", self.record()[:70],
                     self.record(width=30) + self.host, self.record(2, 3) + self.host,
                     self.record(160, 160) + self.host, self.record(-1, -1) + self.host):
            parts, offset = self.apply(data, {})
            self.assertIsNone(offset)
            self.assertIs(parts[0][1], data)


if __name__ == "__main__":
    unittest.main()
