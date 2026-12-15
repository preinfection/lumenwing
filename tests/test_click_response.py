import runpy
import unittest
from pathlib import Path

measure = runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/live/measure-click-response.py'))['measure']


class Clicks(unittest.TestCase):
    def setUp(self):
        self.click = dict(event='left-down', window=7, at=6.0, source_epoch=13, presentation_sequence=5, x=10, y=20)

    def frame(self, seq, digest, **kw):
        return dict(dict(source_epoch=13, source_epoch_verified=True, presentation_sequence=seq,
                         source_commit=seq-1, sha256=digest, drawn_qpc_ns=seq*10**9), **kw)

    def run_rows(self, frames, **kwargs):
        return list(measure([dict(self.click, **kwargs)], frames, 500_000_000, window=7))

    def test_changed_only(self):
        rows=self.run_rows([self.frame(5,'abc'),self.frame(6,'abc'),self.frame(7,'def')])
        self.assertEqual(rows[0]['next_change_s'], 1.5)
        self.assertTrue(rows[0]['exact_sequence'])

    def test_gap_in_presentations(self):
        rows=self.run_rows([self.frame(3,'abc'), self.frame(8,'def')])
        self.assertFalse(rows[0]['exact_sequence'])
        self.assertEqual(rows[0]['next_change_s'], 2.5)

    def test_exclude_unverified_and_foreign(self):
        rows=self.run_rows([self.frame(5,'abc'),self.frame(6,'def',source_epoch=15),
                            self.frame(7,'ghi',source_epoch_verified=False)])
        self.assertIsNone(rows[0]['next_change_s'])

    def test_exclude_wrong_window_and_clock_reversal(self):
        frames=[self.frame(5,'abc')]
        self.assertFalse(self.run_rows(frames,window=8))
        self.assertFalse(self.run_rows(frames,at=3.0))
        self.assertFalse(self.run_rows(frames,event='mouse-moved'))


if __name__ == '__main__':
    unittest.main()
