"""run_timeline.py must add up what the records show and name what they do not."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'tools/live'))
import run_timeline as timeline

WALL = 1000.0  # wall clock minus monotonic clock in these records


def marks(pid, path, *times):
    return [dict(at=at, pid=pid, path=path, phase=phase) for phase, at in zip(timeline.STEPS, times)]


def process(pid, name, start, end=None, code=0):
    row = dict(pid=pid, lastExecutable=name, registered=WALL + start)
    if end is not None: row.update(completed=WALL + end, exit=code, error=None)
    return row


SERVER = marks(5, '/x/lldb-rpc-server', 10, 10.5, 10.6, 13, 13.5, 13.6, 14)
HELLO = marks(6, '/y/Hello', 60, 60.1, 60.2, 60.5, 60.9)
STUB = marks(7, '/x/debugserver', 60.2, 60.3, 60.4, 60.8, 60.9, 61, 61.1)
LIVE = dict(product='/p/Debug/Hello', actions=[dict(name='Run', start=(WALL + 2) * 1000)], logs=[],
            processes=[process(5, 'lldb-rpc-server', 10), process(6, 'Hello', 60), process(7, 'debugserver', 60.2)])


def popup(gap_index=6):
    """Windows 1 and 2 are recorded, five others are not. Window 2 appears at 100 s and gets content only after the long gap."""
    def row(index, at, root): return dict(index=index, at=int(at * 1e9), root=root, mapping={})
    one = [row(6 + 6 * i, 90 + i, 1) for i in range(10)]  # commit numbers 6, 12, ... 60
    two = [row(67, 100.1, 0)]
    one.append(row(66, 100, 1))
    one.append(row(67 + gap_index, 150, 1)); two.append(row(68 + gap_index, 150.1, 1))
    return {'1': one, '2': two}


class Timeline(unittest.TestCase):
    def test_clock_samples_match_run_and_cover_debugger(self):
        live = dict(LIVE, name='a')
        rows = [dict(guest_ns=9_750_000_000, unix=1011.75, run='a'),
                dict(guest_ns=10_000_000_000, unix=2031, run='b'),
                dict(guest_ns=10_250_000_000, unix=1012.25, run='a')]
        wall = timeline.sampled_clock(live, rows)
        self.assertEqual(wall(10), 1012)
        steps, _ = timeline.debugger(live, SERVER + HELLO + STUB, wall)
        self.assertEqual(dict(steps)['Run click to lldb-rpc-server'], 10)
        with self.assertRaises(ValueError): timeline.sampled_clock(dict(name='c'), rows)

    def test_clock_samples_reject_extrapolation_gaps_and_clock_steps(self):
        samples = [dict(run='a', guest_ns=t * 10**9, unix=u) for t,u in [(1, 23), (3, 25), (4, 29)]]
        wall = timeline.sampled_clock(dict(name='a'), samples)
        self.assertEqual(wall(3), 25)
        for t in (0, 2, 3.5, 5): self.assertIsNone(wall(t))

    def test_debugger_steps_add_up(self):
        steps, missing = timeline.debugger(LIVE, SERVER + HELLO + STUB)
        steps = {label: None if seconds is None else round(seconds, 3) for label, seconds in steps}
        self.assertEqual(steps['Run click to lldb-rpc-server'], 8)
        self.assertEqual(steps['lldb-rpc-server running, program not yet launched'], 46)
        self.assertEqual(steps['debugserver: waiting for a start slot'], .1)
        self.assertEqual(steps['debugserver: linking'], .4)
        self.assertIsNone(steps['Hello: waiting for the parent to release it'])
        self.assertTrue(any('Hello has no launch_released mark' in item for item in missing))
        self.assertTrue(any('attach' in item for item in missing))  # never claimed from these records

    def test_absent_debugserver_and_clock_are_missing_not_zero(self):
        steps, missing = timeline.debugger(dict(LIVE, processes=[], actions=[]), SERVER)
        self.assertFalse(any('click' in label or 'debugserver' in label for label, _ in steps))
        text = '\n'.join(missing)
        for part in ('no Run action', 'clocks cannot be joined', 'Hello was never started', 'debugserver was never started'): self.assertIn(part, text)

    def test_only_the_last_launch_is_used(self):
        early = [dict(row, at=row['at'] - 9) for row in STUB]
        steps = dict(timeline.debugger(LIVE, early + SERVER + HELLO + STUB)[0])
        self.assertAlmostEqual(steps['debugserver: linking'], .4)

    def test_a_replaced_program_is_a_separate_image(self):
        found = timeline.images(marks(9, '/b/swift-frontend', 1, 2) + marks(9, '/b/swift-driver', 5, 6))
        self.assertEqual([(image['name'], image['marks']['image_begin']) for image in found], [('swift-frontend', 1), ('swift-driver', 5)])

    def test_clock_reports_its_disagreement(self):
        live = dict(LIVE, processes=[process(5, 'a', 10.2), process(7, 'b', 60.2)])
        middle, spread = timeline.clock(live, SERVER + STUB)
        self.assertAlmostEqual(middle, WALL + .1); self.assertAlmostEqual(spread, .1)
        self.assertIsNone(timeline.clock(dict(processes=[]), SERVER))

    def test_stall_names_the_waiting_window(self):
        found, = timeline.stalls(popup())
        self.assertAlmostEqual(found['seconds'], 49.9, places=3)
        self.assertEqual((found['waiting'], found['complete']), (['2'], False))  # five unrecorded windows
        self.assertEqual(timeline.stalls(popup(), minimum=60), [])

    def test_extra_commit_numbers_mean_another_window_may_have_drawn(self):
        self.assertFalse(timeline.stalls(popup(gap_index=20))[0]['complete'])

    def test_cross_context_gap_survives_a_change_of_window_order(self):
        rows = {'12': [dict(index=788, at=1_000_000_000, root=0)],
                '7': [dict(index=789, at=103_000_000_000, root=1)], '8': []}
        gap, = timeline.stalls(rows)
        self.assertEqual((gap['seconds'], gap['waiting'], gap['complete']), (102, ['12'], True))

    def test_stall_report_lists_what_ran_without_naming_a_cause(self):
        live = dict(LIVE, logs=[dict(kind='Test', title='Test Hello', t0=WALL, t1=WALL + 120, elapsed=120)],
                    processes=LIVE['processes'] + [process(20 + i, 'DTServiceHub', 110 + 4 * i, 112 + 4 * i, 1) for i in range(3)])
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / 'live').write_text(json.dumps(live)); (folder / 'popup').write_text(json.dumps(popup()))
            (folder / 'boot').write_text('\n'.join(map(json.dumps, SERVER)))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                timeline.main(['stalls', str(folder / 'live'), str(folder / 'popup'), '--phases', str(folder / 'boot')])
                timeline.main(['stalls', str(folder / 'live'), str(folder / 'popup')])
        self.assertIn("started 3 DTServiceHub, exits ['1']", out.getvalue())
        self.assertIn('closed the log "Test Hello" 19.9 s in', out.getvalue())
        self.assertIn('MISSING: --phases', out.getvalue())

    def test_build_gaps_cover_the_time_without_a_program(self):
        live = dict(logs=[dict(kind='Build', t0=WALL, t1=WALL + 40, elapsed=40), dict(kind='Test', t0=WALL, t1=WALL + 40, elapsed=40)],
                    processes=[process(1, 'clang', 20, 22, 1), process(2, 'ld', 21, 25), process(3, 'codesign', 30, 35), process(4, 'late', 50, 51)])
        build, = timeline.builds(live, [dict(pid=1, argv=['clang', '-v'], parentCwd='/', exitCode=1)])
        self.assertEqual([(round(seconds, 3), before, after) for seconds, before, after in build['quiet']],
                         [(20, 'start', 'clang'), (5, 'ld', 'codesign'), (5, 'codesign', 'end')])
        self.assertEqual([program['name'] for program in build['programs']], ['clang', 'ld', 'codesign'])
        self.assertEqual(build['programs'][0]['argv'], ['clang', '-v'])

    def test_repeats_need_the_same_folder_and_exit_code(self):
        rows = [dict(argv=['clang'], parentCwd=folder, exitCode=code) for folder, code in (('/a', 1), ('/a', 1), ('/b', 1), ('/a', 0))]
        self.assertEqual(timeline.repeated(rows), [((('clang',), '/a', 1), 2)])

    def test_call_changes(self):
        earlier = dict(live=[dict(hostCalls=dict(a=5, b=7))]); later = dict(hostCalls=dict(a=9, b=7, c=100))
        self.assertEqual(timeline.call_changes(earlier, later), [('c', 100), ('a', 4)])
        with self.assertRaises(ValueError): timeline.call_changes(later, earlier)
        with self.assertRaises(ValueError): timeline.call_changes({}, later)

    def test_calls_in_an_interval_show_work_or_waiting(self):
        history = [dict(epoch=100 + 5 * i, monotonic=5 * i, pid=1, cpuSeconds=i, hostCalls=dict(a=10 * i)) for i in range(6)]
        pair = timeline.between(history, 107, 118)
        self.assertEqual([row['epoch'] for row in pair], [105, 120])
        self.assertEqual(timeline.busy(*pair), (15, 3))
        with self.assertRaises(ValueError): timeline.between(history, 107, 500)
        with self.assertRaises(ValueError): timeline.busy(history[0], dict(history[1], pid=2))
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / 'history'; path.write_text('\n'.join(map(json.dumps, history)))
            with contextlib.redirect_stdout(io.StringIO()) as out: timeline.main(['calls', str(path), '--between', '107', '118'])
        self.assertIn('15.0 s passed, the process used 3.0 s of CPU', out.getvalue()); self.assertIn('30  a', out.getvalue())


if __name__ == '__main__': unittest.main()
