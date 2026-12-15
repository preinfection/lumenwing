"""Offline tests for the same-source gap report."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/live'))
from commit_gaps import report


class CommitGaps(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in ('capture', 'live', 'input'):
            (self.root/name).mkdir()

    def commit(self, index, clock, wall, context=12, window=10, token='11:a'):
        path = self.root/'capture'/f'{index}-commit.json'
        path.write_text(json.dumps(dict(index=index, source_token=token, source_epoch=11,
                                        source_received_ns=int(clock*1e9), context=context,
                                        window_mapping=dict(window=window))))
        os.utime(path, (wall, wall))

    def write(self, name, rows):
        (self.root/name).write_text(''.join(json.dumps(row)+'\n' for row in rows))

    def test_process_context_and_window_isolation(self):
        self.commit(1, 1, 101)
        self.commit(2, 40, 140, token='11:b')
        self.commit(3, 50, 150, context=18)
        self.commit(4, 60, 160, window=11)
        output = report(self.root, window=10)
        self.assertEqual(len(output['windows']), 3)
        self.assertTrue(all(not item['gaps'] for item in output['windows']))

    def test_clock_drift_and_sample_isolation(self):
        self.commit(1, 100, 1250)
        self.commit(2, 205, 1350)
        self.write('input/input-log.jsonl',
                   [dict(window=w, at=t, action='delivered', event='mouse-moved')
                    for w, t in [(10, 1348), (11, 1349), (10, 1351)]])
        self.write('live/progress-history.jsonl',
                   [dict(pid=pid, epoch=t, monotonic=t-1100, cpuSeconds=c,
                         frames=[dict(image='AppKit'), dict(image='AppKit')])
                    for pid, t, c in [(11, 1251, 1), (11, 1349, 90), (12, 1349, 700)]])
        gap = report(self.root)['windows'][0]['gaps'][0]
        self.assertEqual(gap['monotonicSeconds'], 105)
        self.assertEqual(gap['fileWallSeconds'], 100)
        self.assertEqual(gap['lastDelivery']['secondsToCommitFile'], 2)
        self.assertEqual(gap['sampledCpuSeconds'], 89)
        self.assertEqual(gap['samplesContainingImage'], {'AppKit': 2})

    def test_boot_pid_reuse_interleaving_and_incomplete_lines(self):
        self.commit(1, 50, 1250)
        self.write('boot-phases.jsonl', [
            dict(pid=pid, phase=phase, at=t, path=name)
            for pid, phase, t, name in [(11, 'image_begin', 1, 'other'),
                                        (11, 'image_begin', 3, 'Xcode'),
                                        (12, 'image_begin', 4, 'xctest'),
                                        (11, 'guest_started', 5, 'Xcode'),
                                        (12, 'loader_constructed', 6, 'xctest'),
                                        (12, 'start_slot_held', 7, 'xctest'),
                                        (12, 'loader_initialized', 10, 'xctest'),
                                        (12, 'guest_started', 11, 'xctest')]])
        with (self.root/'boot-phases.jsonl').open('a') as out:
            out.write('{"pid":')
        result = report(self.root)
        self.assertEqual(result['startup'], [dict(pid=11, firstCommitSeconds=47)])
        test = result['summedProcessSecondsMayOverlap']['xctest']
        self.assertEqual((test['totalLaunch'], test['totalSlotWait'], test['totalLoader']), (7, 1, 3))


if __name__ == '__main__':
    unittest.main()
