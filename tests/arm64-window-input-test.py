"""The viewer's click path: a person's click in the viewer becomes a file, and the runtime turns the file into WindowServer's real event datagrams."""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wsl'))
spec = importlib.util.spec_from_file_location('iosurface_viewer', ROOT / 'windows/iosurface_viewer.py')
viewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(viewer)
import arm64_window_input as window_input


class Viewer(unittest.TestCase):
    def test_a_click_goes_to_the_run_the_frame_came_from_or_nowhere(self):
        # r71: a viewer kept r70's folder while its title said r71, and a click was lost with no error.
        with tempfile.TemporaryDirectory() as temp:
            frames=Path(temp)/'frames';frames.mkdir()
            self.assertIsNone(viewer.followed_input(frames,'2607029:1793915550364589337'),'no status yet')
            (Path(temp)/'status.json').write_text(json.dumps(dict(source=dict(folder='/mnt/c/Users/x/live/r71',pid=2607029,run='r71'))))
            self.assertEqual(viewer.followed_input(frames,'2607029:1793915550364589337'),'C:\\Users\\x\\live\\r71\\input')
            self.assertIsNone(viewer.followed_input(frames,'2585992:1793904706862586801'),"a stale frame from r70's process")
            self.assertIsNone(viewer.followed_input(frames,None),'a frame naming no process')
            (Path(temp)/'status.json').write_text(json.dumps(dict(source=None)))
            self.assertIsNone(viewer.followed_input(frames,'2607029:1'),'the follower names no run')
    def test_separate_companion_frames_route_to_explicit_source_mailbox(self):
        with tempfile.TemporaryDirectory() as folder:
            frames=Path(folder)/'companion-frames';mailbox=Path(folder)/'source-input'
            viewer.write_click(frames,1,'left-down',1,2,7,'101:789',123,input_directory=mailbox)
            viewer.write_key(frames,2,'key-down',65,30,'a',7,'101:789',123,input_directory=mailbox)
            self.assertFalse((frames/'input').exists())
            records=[json.loads(path.read_text()) for path in sorted(mailbox.glob('*.json'))]
            self.assertEqual([r['event'] for r in records],['left-down','key-down'])
            self.assertTrue(all(r['source_token']=='101:789' and r['source_epoch']==123 for r in records))
    def test_a_client_point_maps_through_the_same_fit_as_drawing(self):
        self.assertEqual(viewer.client_to_frame(240, 174, 480, 348, 480, 348), (240, 174))
        self.assertEqual(viewer.client_to_frame(480, 348, 960, 696, 480, 348), (240, 174))     # Twice the size.
        self.assertEqual(viewer.client_to_frame(260, 0, 1000, 348, 480, 348), (0, 0))          # Bars left and right of the frame.
        self.assertIsNone(viewer.client_to_frame(10, 0, 1000, 348, 480, 348))                  # A click on the bar is not a click on the window.
        self.assertIsNone(viewer.client_to_frame(0, 0, 480, 348, 0, 348))

    def test_a_click_file_is_whole_and_in_order(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'left-down', 10.5, 20, 7)
            viewer.write_click(folder, 2, 'left-up', 10.5, 20, 7)
            names = sorted((Path(folder) / 'input').glob('*'))
            self.assertEqual([path.suffix for path in names], ['.json', '.json'])
            self.assertEqual(json.loads(names[0].read_text())['event'], 'left-down')
            self.assertEqual(json.loads(names[1].read_text())['event'], 'left-up')


class Server:
    def __init__(self):
        self.windows = {7: dict(endpoint=5)}
        self.connections = {3: dict(endpoints=[5])}
        self.posted = []

    def post_scroll_event(self, owner, window, x, y, delta):
        self.posted.append(('wheel', owner, window, x, y, delta))

    def post_mouse_event(self, owner, event, x, y, window, **extra):
        self.posted.append((owner, event, x, y, window) + ((extra,) if extra else ()))

    def post_key_event(self, owner, event, code, chars, window, flags=0):
        self.posted.append((owner,event,code,chars,window,flags))


class Runtime(unittest.TestCase):
    def test_actual_modifier_snapshot_survives_key_file_and_runtime_delivery(self):
        from unittest.mock import patch
        keys=bytearray(256);keys[0x10]=0x80;keys[0x11]=0x80;keys[0x14]=1
        self.assertEqual(viewer.keyboard_flags(keys),0x70000) # SDK CapsLock|Shift|Control.
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'LUMENWING_INPUT_DIR':str(Path(folder)/'input')}):
            viewer.write_key(folder,1,'key-down',0x4d,0x32,'M',7,flags=viewer.keyboard_flags(keys))
            viewer.write_key(folder,2,'key-up',0x4d,0x32,'',7) # Legacy default remains no flags.
            kernel=self.kernel();self.assertEqual(window_input.poll_input(kernel),2)
            self.assertEqual(kernel.launchd.windowserver.posted,[(3,10,0x2e,'M',7,0x70000),(3,11,0x2e,'',7,0)])
        keys[0x12]=0x80;keys[0x5b]=0x80
        self.assertEqual(viewer.keyboard_flags(keys),0x1f0000)
        self.assertEqual(viewer.keyboard_flags(bytearray(256)),0)
    def kernel(self):
        events = []
        return SimpleNamespace(launchd=SimpleNamespace(windowserver=Server()), record=events.append, events=events)

    def test_only_a_clicks_own_events_are_delivered_in_order_and_once(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'left-down', 10.5, 20, 7)
            viewer.write_click(folder, 2, 'left-up', 10.5, 20, 7)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 2)
                self.assertEqual(kernel.launchd.windowserver.posted, [(3, 1, 10.5, 20, 7), (3, 2, 10.5, 20, 7)])
                kernel.input_next_poll = 0
                self.assertEqual(window_input.poll_input(kernel), 0)                           # Nothing is invented or repeated.
                self.assertEqual(len(kernel.launchd.windowserver.posted), 2)
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_moves_collapse_and_click_counts_arrive(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'mouse-moved', 1, 1, 7)
            viewer.write_click(folder, 2, 'mouse-moved', 2, 2, 7)                              # Only this move matters: the next event is not a move.
            viewer.write_click(folder, 3, 'left-down', 2, 2, 7, clicks=2)
            viewer.write_click(folder, 4, 'left-dragged', 3, 3, 7)
            viewer.write_click(folder, 5, 'left-up', 3, 3, 7, clicks=2)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 4)
                self.assertEqual(kernel.launchd.windowserver.posted, [(3, 5, 2, 2, 7, dict(click_state=0)), (3, 1, 2, 2, 7, dict(click_state=2)), (3, 6, 3, 3, 7), (3, 2, 3, 3, 7, dict(click_state=2))])
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_an_impossible_click_count_stops_rather_than_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'left-down', 2, 2, 7, clicks=9)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                with self.assertRaisesRegex(ValueError, 'impossible click count'):
                    window_input.poll_input(self.kernel())
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_trace_waits_for_its_file_and_a_failure_does_not_end_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            mailbox = Path(folder) / 'input';mailbox.mkdir()
            os.environ['LUMENWING_INPUT_DIR'] = str(mailbox)
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 0)
                self.assertFalse(getattr(kernel, 'input_trace_installed', False))
                (mailbox / 'trace-on').touch();kernel.input_next_poll = 0
                self.assertEqual(window_input.poll_input(kernel), 0)                           # Request files are looked for once a second, not at every poll.
                self.assertFalse(getattr(kernel, 'input_trace_installed', False))
                kernel.input_next_poll = 0;kernel.input_next_request_poll = 0
                self.assertEqual(window_input.poll_input(kernel), 0)                           # This fake kernel has no loader or read: it must only be reported.
                log = [json.loads(line) for line in (mailbox / window_input.LOG_NAME).read_text().splitlines()]
                self.assertEqual(log[0]['action'], 'input trace failed')
                self.assertTrue(kernel.input_trace_installed)
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_wheel_reaches_the_server_and_is_logged(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_wheel(folder, 1, 100, 200, -3, 7)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 1)
                self.assertEqual(kernel.launchd.windowserver.posted, [('wheel', 3, 7, 100, 200, -3)])
                log = json.loads((Path(folder) / 'input' / window_input.LOG_NAME).read_text().splitlines()[0])
                self.assertEqual((log['action'], log['event'], log['lines']), ('delivered', 'scroll-wheel', -3))
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_a_close_box_moves_the_pointer_then_asks_appkit_to_close_that_window(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'close-window', 440, 0, 7)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 0)  # Not a click: nothing counted as delivered.
                self.assertEqual(kernel.launchd.windowserver.posted, [(3, 5, 440, 0, 7, dict(click_state=0))])
                self.assertEqual(kernel.window_close_requests, [7])  # Closed at the next main-thread event boundary (arm64_window_close).
                log = json.loads((Path(folder) / 'input' / window_input.LOG_NAME).read_text().splitlines()[0])
                self.assertEqual((log['action'], log['window']), ('close requested', 7))
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_an_impossible_wheel_value_stops_rather_than_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_wheel(folder, 1, 100, 200, 5000, 7)
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                with self.assertRaisesRegex(ValueError, 'impossible wheel value'):
                    window_input.poll_input(self.kernel())
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_wheel_notches_become_lines_and_a_fine_wheel_accumulates(self):
        self.assertEqual(viewer.wheel_lines(0, 120), (3, 0))
        self.assertEqual(viewer.wheel_lines(0, -240), (-6, 0))
        self.assertEqual(viewer.wheel_lines(0, 40), (0, 40))
        self.assertEqual(viewer.wheel_lines(40, 80), (3, 0))
        self.assertEqual(viewer.wheel_lines(-40, -100), (-3, -20))

    def test_click_count_and_clamp_helpers(self):
        self.assertEqual(viewer.next_click_count(None, 10, 5, 5, 0.5), 1)
        self.assertEqual(viewer.next_click_count((10, 5, 5, 1), 10.4, 6, 6, 0.5), 2)
        self.assertEqual(viewer.next_click_count((10, 5, 5, 1), 10.6, 5, 5, 0.5), 1)   # Too slow.
        self.assertEqual(viewer.next_click_count((10, 5, 5, 1), 10.4, 50, 5, 0.5), 1)  # Too far.
        self.assertEqual(viewer.next_click_count((10, 5, 5, 3), 10.1, 5, 5, 0.5), 1)   # No fourth click.
        self.assertEqual(viewer.clamp_to_frame(-20, 900, 480, 628, 480, 628), (0.0, 627.0))

    def test_log_is_readable_while_running_and_never_read_as_input(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'left-down', 10.5, 20, 7)
            viewer.write_click(folder, 2, 'left-down', 1, 2, 99)                               # No such window yet.
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 1)
                log = [json.loads(line) for line in (Path(folder) / 'input' / window_input.LOG_NAME).read_text().splitlines()]
                self.assertEqual([entry['action'] for entry in log], ['delivered', 'dropped click: no such window yet'])
                self.assertEqual((log[0]['event'], log[0]['x'], log[0]['y'], log[0]['window']), ('left-down', 10.5, 20, 7))
                kernel.input_next_poll = 0
                self.assertEqual(window_input.poll_input(kernel), 0)                           # The log itself is not a click.
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_stale_and_unknown_clicks_are_dropped_and_recorded_not_delivered(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_click(folder, 1, 'left-down', 1, 2, 99)                               # No such window yet.
            stale = Path(folder) / 'input' / '00000000000000000000-000000.json'
            stale.write_text(json.dumps(dict(event='left-down', x=1, y=2, window=7, at=time.time() - window_input.STALE_SECONDS - 60)))
            os.environ['LUMENWING_INPUT_DIR'] = str(Path(folder) / 'input')
            try:
                kernel = self.kernel()
                self.assertEqual(window_input.poll_input(kernel), 0)
                self.assertEqual(kernel.launchd.windowserver.posted, [])
                self.assertEqual(sorted(event['action'] for event in kernel.events), ['dropped click: no such window yet', 'dropped stale click'])
            finally:
                del os.environ['LUMENWING_INPUT_DIR']

    def test_without_the_setting_nothing_is_read(self):
        os.environ.pop('LUMENWING_INPUT_DIR', None)
        self.assertEqual(window_input.poll_input(self.kernel()), 0)

    def test_old_or_untagged_frame_input_cannot_target_replacement_xcode_window(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'LUMENWING_INPUT_DIR':str(Path(folder)/'input')}):
            kernel=self.kernel();kernel.guest_pid=101;kernel.task_start_ns=789;kernel.main_path='/Applications/Xcode.app/Contents/MacOS/Xcode'
            viewer.write_click(folder,1,'left-down',1,2,7,source_token='100:788')
            viewer.write_click(folder,2,'left-up',1,2,7) # Legacy data is refused only for strict source targets.
            self.assertEqual(window_input.poll_input(kernel),0);self.assertEqual(kernel.launchd.windowserver.posted,[])
            self.assertEqual(len(kernel.events),2)
            kernel.input_next_poll=0
            viewer.write_click(folder,3,'left-down',1,2,7,source_token='101:789',source_epoch=os.getpid())
            viewer.write_click(folder,4,'left-up',1,2,7,source_token='101:789',source_epoch=os.getpid())
            self.assertEqual(window_input.poll_input(kernel),2)
            self.assertEqual(kernel.launchd.windowserver.posted,[(3,1,1,2,7),(3,2,1,2,7)])

    def test_key_file_carries_same_frame_source_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            viewer.write_key(folder,1,'key-down',65,30,'a',7,source_token='101:789',source_epoch=os.getpid())
            path=next((Path(folder)/'input').glob('*.json'))
            self.assertEqual(json.loads(path.read_text())['source_token'],'101:789')
            self.assertEqual(json.loads(path.read_text())['source_epoch'],os.getpid())

    def test_restored_same_task_refuses_input_from_old_host_epoch(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'LUMENWING_INPUT_DIR':str(Path(folder)/'input')}):
            kernel=self.kernel();kernel.guest_pid=101;kernel.task_start_ns=789;kernel.main_path='/Applications/Xcode.app/Contents/MacOS/Xcode'
            viewer.write_click(folder,1,'left-down',1,2,7,source_token='101:789',source_epoch=os.getpid()+1)
            viewer.write_click(folder,2,'left-up',1,2,7,source_token='101:789')
            self.assertEqual(window_input.poll_input(kernel),0)
            self.assertEqual(kernel.launchd.windowserver.posted,[])
            self.assertEqual(len(kernel.events),2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
