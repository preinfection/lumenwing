"""Tick conversion never makes a deadline early, and a clock read still sees every change of clock."""
import json
import os
import pathlib
import random
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
import guest_clock as clock

NAME = 'LUMENWING_SHARED_CPU_DIR'


@unittest.skipIf(clock.NS_TICKS, 'the old one-to-one ticks need no conversion')
class Ticks(unittest.TestCase):
    def values(self):
        rng = random.Random(5)
        return [*range(400), *(rng.randrange(1 << 62) for _ in range(20000))]

    def test_a_deadline_is_the_first_nanosecond_that_reaches_its_tick(self):
        for ticks in self.values():
            ns = clock.ns_from_ticks(ticks)
            self.assertEqual(clock.ticks_from_ns(ns), ticks)
            if ticks: self.assertEqual(clock.ticks_from_ns(ns - 1), ticks - 1)

    def test_the_earlier_rounding_was_early(self):
        self.assertEqual(clock.ticks_from_ns(1 * 125 // 3), 0)  # due at 41 ns, while the counter still read 0

    def test_whole_microseconds_are_exact_and_time_never_runs_back(self):
        for count in range(1, 2000): self.assertEqual(clock.ns_from_ticks(24 * count), 1000 * count)
        stamps = sorted(self.values()); ticks = [clock.ticks_from_ns(ns) for ns in stamps]
        self.assertEqual(ticks, sorted(ticks))


class Reader(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ)); os.environ.pop(NAME, None)
        for name, value in (('_reader', None), ('_directory', None), ('_checked', False), ('_raw', None)):
            self.enterContext(patch.object(clock, name, value))

    def folder(self, text=None):
        path = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        if text is not None: (path / 'ready.json').write_text(text)
        return path

    def test_without_a_shared_clock_the_host_clocks_are_returned(self):
        for _ in range(3): self.assertIsNone(clock.reader())
        for guest, host in ((clock.monotonic_ns, time.monotonic_ns), (clock.time_ns, time.time_ns)):
            low = host(); value = guest(); self.assertTrue(low <= value <= host())

    def test_the_next_read_sees_a_new_clock_and_its_removal(self):
        self.assertIsNone(clock.reader())
        path = self.folder(json.dumps({'debugger_clock': {'pid': 1}})); made = []

        class Made:
            def __init__(self, descriptor): made.append(self); self.closed = False
            def close(self): self.closed = True
        with patch.object(clock, 'ClockReader', Made):
            os.environ[NAME] = str(path)
            self.assertIs(clock.reader(), clock.reader()); self.assertEqual(len(made), 1)
            os.environ[NAME] = str(self.folder(json.dumps({'debugger_clock': {'pid': 2}})))
            self.assertIs(clock.reader(), made[1]); self.assertTrue(made[0].closed)
            del os.environ[NAME]
            self.assertIsNone(clock.reader()); self.assertTrue(made[1].closed)

    def test_a_clock_that_could_not_be_opened_is_tried_again(self):
        path = self.folder(); os.environ[NAME] = str(path)
        for _ in range(2):
            with self.assertRaises(FileNotFoundError): clock.reader()
        (path / 'ready.json').write_text('{}')
        self.assertIsNone(clock.reader()); self.assertTrue(clock._checked)

    @unittest.skipUnless(hasattr(os, 'memfd_create'), 'the shared clock is Linux code')
    def test_a_paused_clock_stands_still_and_resumes_without_a_jump(self):
        owner = clock.ClockOwner(); self.addCleanup(owner.close)
        os.environ[NAME] = str(self.folder(json.dumps({'debugger_clock': owner.descriptor()})))
        first = clock.monotonic_ns(); owner.pause()
        stopped = clock.monotonic_ns(), clock.time_ns(); time.sleep(.5)
        self.assertEqual((clock.monotonic_ns(), clock.time_ns()), stopped)
        owner.resume()
        self.assertGreaterEqual(stopped[0], first)
        self.assertLess(clock.monotonic_ns() - stopped[0], 400_000_000)  # the 500 ms pause is not counted


if __name__ == '__main__':
    unittest.main(verbosity=2)
