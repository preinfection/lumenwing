"""The test click's guard: it must refuse anything near Xcode's license buttons, using the frames measured from Apple's dump."""
import importlib.util
import unittest

spec = importlib.util.spec_from_file_location('guarded_click', r'C:\Users\ekfb2\Documents\Codex\2026-11-03\do\work\claude-2\guarded-click.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
BUTTONS = [(20, 572, 91, 36), (262, 572, 91, 36), (369, 572, 91, 36)]


class GuardTests(unittest.TestCase):
    def test_skip_takes_one_click_on_its_own_frame_only(self):
        self.assertEqual(guard.check_skip(52, 590, 'click', False), [])
        self.assertTrue(guard.check_skip(52, 590, 'click', True), 'a second click')
        self.assertTrue(guard.check_skip(52, 590, 'double', False), 'a double click')
        for x, y in ((400, 590), (240, 590), (52, 500), (52, 620), (30, 590), (70, 590)):
            self.assertTrue(guard.check_skip(x, y, 'click', False), (x, y))
    def test_the_toggle_takes_one_click_on_its_own_frame_only(self):
        self.assertEqual(guard.check_toggle(397, 285, 'click', False), [])
        self.assertTrue(guard.check_toggle(397, 285, 'click', True), 'a second click')
        self.assertTrue(guard.check_toggle(397, 285, 'double', False), 'a double click')
        for x, y in ((397, 330), (397, 240), (340, 285), (420, 285)):
            self.assertTrue(guard.check_toggle(x, y, 'click', False), (x, y))
    def test_no_named_target_can_reach_download_and_install(self):
        for x in range(320, 470, 5):
            for y in range(575, 620, 5):
                self.assertTrue(guard.check_toggle(x, y, 'click', False), (x, y))
                self.assertTrue(guard.check_skip(x, y, 'click', False), (x, y))
    def test_continue_needs_the_exact_picture_and_refuses_a_download_button_in_its_place(self):
        reference = bytearray(480 * 628 * 4)
        self.assertEqual(guard.check_continue(424, 598, 'click', False, bytes(reference), bytes(reference)), [])
        changed = bytearray(reference)
        changed[(600 * 480 + 340) * 4] = 255  # One pixel of the area, where only the wider Download & Install button reaches.
        self.assertTrue(guard.check_continue(424, 598, 'click', False, bytes(changed), bytes(reference)))
        self.assertTrue(guard.check_continue(424, 598, 'click', True, bytes(reference), bytes(reference)), 'a second click')
        self.assertTrue(guard.check_continue(424, 598, 'double', False, bytes(reference), bytes(reference)), 'a double click')
        self.assertTrue(guard.check_continue(350, 598, 'click', False, bytes(reference), bytes(reference)), 'outside Continue')
    def test_only_the_spinner_may_differ_on_the_skip_page(self):
        reference = bytearray(480 * 628 * 4)
        spinning = bytearray(reference)
        spinning[(270 * 480 + 240) * 4] = 255  # Inside the spinner's box.
        self.assertEqual(guard.check_page('import-skip', 52, 590, 'click', False, bytes(spinning), bytes(reference)), [])
        changed = bytearray(reference)
        changed[(590 * 480 + 400) * 4] = 255  # Anywhere else.
        self.assertTrue(guard.check_page('import-skip', 52, 590, 'click', False, bytes(changed), bytes(reference)))
        self.assertTrue(guard.check_page('components-continue', 424, 598, 'click', False, bytes(spinning), bytes(reference)), 'only Skip masks it')
    def test_a_page_target_needs_its_own_frame_and_the_exact_picture(self):
        same = bytes(8)
        self.assertEqual(guard.check_page('external-agents-never', 91, 384, 'click', False, same, same), [])
        self.assertEqual(guard.check_page('external-agents-continue', 424, 589, 'click', False, same, same), [])
        self.assertEqual(guard.check_page('external-agents-while-open', 91, 318, 'click', False, same, same), [])
        self.assertTrue(guard.check_page('external-agents-while-open', 91, 252, 'click', False, same, same), 'Always is not this target')
        self.assertTrue(guard.check_page('external-agents-never', 91, 384, 'click', False, bytes(7) + b'x', same), 'a changed page')
        self.assertTrue(guard.check_page('external-agents-never', 91, 384, 'click', True, same, same), 'a second click')
        self.assertTrue(guard.check_page('external-agents-never', 91, 384, 'double', False, same, same), 'a double click')
        self.assertTrue(guard.check_page('anything-else', 91, 384, 'click', False, same, same), 'an unnamed target')
        for x, y in ((91, 252), (91, 318), (70, 590), (424, 384)):
            self.assertTrue(guard.check_page('external-agents-never', x, y, 'click', False, same, same), (x, y))
            self.assertTrue(guard.check_page('external-agents-continue', x, y, 'click', False, same, same), (x, y))
    def test_skip_cannot_reach_the_other_button(self):
        left, top, right, bottom = guard.SKIP
        self.assertLess(right + 100, guard.IMPORT_SETTINGS[0])
    def test_scrollbar_middle_is_allowed(self):
        self.assertEqual(guard.check(474, 300, BUTTONS), [])

    def test_every_point_on_every_button_is_refused(self):
        for bx, by, bw, bh in BUTTONS:
            for x in range(bx, bx + bw, 5):
                for y in range(by, by + bh, 5):
                    self.assertTrue(guard.check(x, y, BUTTONS), (x, y))

    def test_points_mirrored_onto_a_button_are_refused(self):
        self.assertTrue(guard.check(474, 40, BUTTONS))  # 628-40 = 588, on the Agree row.
        self.assertTrue(guard.check(400, 40, BUTTONS))

    def test_no_button_frames_means_no_click(self):
        self.assertTrue(guard.check(474, 300, []))

    def test_every_allowed_point_is_clear_of_the_buttons_either_way_up(self):
        for left, top, right, bottom in guard.ALLOWED:
            for x in range(left, right):
                for y in range(top, bottom):
                    self.assertEqual(guard.check(x, y, BUTTONS), [], (x, y))

    def test_license_text_is_allowed_and_outside_it_is_refused(self):
        self.assertEqual(guard.check(240, 300, BUTTONS), [])
        self.assertTrue(guard.check(30, 300, BUTTONS))    # Left of the text.
        self.assertTrue(guard.check(240, 480, BUTTONS))   # Too close to the buttons.
        self.assertTrue(guard.check(240, 120, BUTTONS))   # Above the allowed area, near the button row if mirrored.


if __name__ == '__main__':
    unittest.main()
