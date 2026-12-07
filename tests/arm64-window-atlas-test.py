import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
from arm64_window_atlas import pack_windows


class Atlas(unittest.TestCase):
    def test_a_packed_window_keeps_its_screen_place_and_level_for_the_viewer(self):
        # The Welcome window and the New Project menu (2026-12-07): the viewer pins the menu (level 101) beside the window
        # from their screen places, whatever atlas cells they get.
        layout = [dict(window=1, context=1, x=400, y=60, width=480, height=632, level=0),
                  dict(window=9, context=9, x=610, y=271, width=302, height=291, level=101)]
        rows = {row['window']: row for row in pack_windows(layout, 2048, 1600)}
        self.assertEqual((rows[1]['screen_x'], rows[1]['screen_y'], rows[1]['level']), (400, 60, 0))
        self.assertEqual((rows[9]['screen_x'], rows[9]['screen_y'], rows[9]['level']), (610, 271, 101))
        self.assertEqual((rows[9]['x'], rows[9]['y']), (0, 0))  # the foremost window is packed first


if __name__ == '__main__':
    unittest.main()
