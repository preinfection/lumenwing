"""Do not count another popup's receipt as the window being timed."""
from pathlib import Path
import json
import runpy
import tempfile
import unittest

matches = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/live/measure-window-latency.py"))["matches_window"]


matches_tile = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/live/measure-window-latency.py"))["matches_tile"]


class WindowTiming(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.capture = Path(tmp.name)
        self.row = dict(source_commit=37, source_epoch=82, source_epoch_verified=True, drawn_qpc_ns=999)
        self.window = dict(window=4, context=25)
        self.manifest = dict(index=37, source_epoch=82, context=25, window_mapping=dict(window=4, ordered=True))
        self.path = self.capture / "37-commit.json"
        self.path.write_text(json.dumps(self.manifest))

    def draw(self, **kwargs):
        return matches(dict(self.row, **kwargs), self.capture, 31, self.window, 82)

    def test_composite_ending_in_another_context(self):
        row = dict(self.row, source_commit=40, tile_windows=[7, 4])
        self.assertTrue(matches_tile(row, self.capture, 37, self.window, 82))
        for change in (dict(tile_windows=[]), dict(tile_windows=[7]), dict(source_commit=36),
                       dict(source_epoch=83), dict(source_epoch_verified=False), dict(drawn_qpc_ns=None)):
            self.assertFalse(matches_tile(dict(row, **change), self.capture, 37, self.window, 82))
        self.path.unlink()
        self.assertFalse(matches_tile(row, self.capture, 37, self.window, 82))

    def test_snapshot_must_identify_the_same_frame(self):
        row = dict(self.row, source_commit=40, sequence=3, presentation_sequence=41, sha256='ab'*32)
        snap = dict(row, window_tiles=[dict(window=4)])
        self.assertTrue(matches_tile(row, self.capture, 37, self.window, 82, snap))
        for change in (dict(window_tiles=[]), dict(sequence=4), dict(source_epoch_verified=False),
                       dict(presentation_sequence=40), dict(sha256='cd'*32), dict(source_epoch=81)):
            self.assertFalse(matches_tile(row, self.capture, 37, self.window, 82, dict(snap, **change)))

    def test_later_draw_of_requested_window(self):
        self.assertTrue(self.draw())

    def test_reused_id_or_another_window(self):
        for change in (dict(context=26), dict(index=38), dict(source_epoch=81),
                       dict(window_mapping=dict(window=7, ordered=True)),
                       dict(window_mapping=dict(window=4, ordered=False))):
            self.path.write_text(json.dumps(dict(self.manifest, **change)))
            self.assertFalse(self.draw())

    def test_incomplete_and_stale(self):
        for change in (dict(source_epoch=79), dict(source_epoch_verified=False), dict(drawn_qpc_ns=None)):
            self.assertFalse(self.draw(**change))
        self.assertFalse(matches(self.row, self.capture, 38, self.window, 82))
        self.path.write_text("{")
        self.assertFalse(self.draw())
        self.path.unlink()
        self.assertFalse(self.draw())


if __name__ == "__main__":
    unittest.main()
