"""Host-only checks for the saved-capture Xcode layout diagnostic."""
import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tools/live'), str(ROOT/'wsl')]
import inspect_debug_area as audit


def layer(x, y, width, height, name=None):
    block = bytearray(88)
    struct.pack_into('<6d', block, 40, x,y,0,0,width,height)
    return dict(block=block.hex(), name=dict(text=name) if name else None)


def pair():
    return [dict(action='delivered',event=e,event_number=9,window=7,owner=1,x=344,y=757,at=idx,latency_ms=1)
            for idx,e in enumerate(['left-down','left-up'])]


class DebugArea(unittest.TestCase):
    def test_bounds_only_preserves_position_and_position_only_preserves_bounds(self):
        nodes = {}
        audit.update(nodes, [(5,25,0x2220a01a,layer(290,52,990,48,'panel'))], 135)
        audit.update(nodes, [(5,25,0x22200010,layer(0,0,730,48))], 1888)
        self.assertEqual(nodes[5]['position'], (290,52))
        audit.update(nodes, [(5,25,0x22200008,layer(290,0,0,0))], 1900)
        self.assertEqual(nodes[5]['size'], (730,48))
        self.assertEqual(nodes[5]['position'], (290,0))

    def test_different_identity_is_ignored(self):
        nodes = {}
        audit.update(nodes, [(5,25,0x18,layer(6,7,8,9,'a'))], 1)
        audit.update(nodes, [(5,24,0x18,layer(0,0,0,0))], 2)
        self.assertEqual(nodes[5]['size'], (8,9))

    def test_truncated_candidate_is_not_a_layer(self):
        self.assertEqual(list(audit.candidates(struct.pack('<BQIB', 2,5,25,30),[])), [])

    def test_real_button_bounds_and_half_open_edges(self):
        rows = pair()
        self.assertTrue(all(r['inside_estimate'] for r in audit.check_pair(rows,7,9,(329,739,359,775))))
        rows[1]['x'] = 359
        self.assertFalse(audit.check_pair(rows,7,9,(329,739,359,775))[1]['inside_estimate'])

    def test_rejects_incomplete_or_mismatched_pair(self):
        rows = pair()
        for bad in [rows[:1],rows[::-1],rows*2,[rows[0],dict(rows[1], owner=2)]]:
            with self.assertRaises(ValueError):
                audit.check_pair(bad,7,9,(329,739,359,775))

    def test_stale_capture_or_altered_stream_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'capture'
            root.mkdir()
            (root/'capture-format.json').write_text(json.dumps(dict(source_epoch=12,valid_count=1)))
            record = dict(index=0,source_epoch=11,window_mapping=dict(window=7),
                          parts=[dict(file='sample.bin',sha256=hashlib.sha256(b'old').hexdigest())])
            for epoch, message in [(11,'Mismatched'),(12,'Changed')]:
                (root/'0-commit.json').write_text(json.dumps(dict(record,source_epoch=epoch)))
                (root/'sample.bin').write_bytes(b'new')
                with self.assertRaisesRegex(ValueError,message):
                    audit.inspect(root.parent,7,0,9)


if __name__ == '__main__':
    unittest.main()
