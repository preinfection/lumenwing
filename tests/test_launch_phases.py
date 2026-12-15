"""The phase log separates the wait for a start slot from the linking that follows it."""
import fcntl
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

WSL = pathlib.Path(__file__).resolve().parents[1] / 'wsl'
sys.path.insert(0, str(WSL))
spec = importlib.util.spec_from_file_location('experiment', WSL / 'arm64-experiment.py')
experiment = importlib.util.module_from_spec(spec); spec.loader.exec_module(experiment)


class LaunchPhases(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.log = pathlib.Path(folder.name) / 'phases.jsonl'; self.registry = pathlib.Path(folder.name) / 'procs'
        change = patch.dict(os.environ, LUMENWING_BOOT_PHASES=str(self.log), LUMENWING_PROC_REGISTRY=str(self.registry), LUMENWING_START_SLOTS='1')
        change.start(); self.addCleanup(change.stop)
        os.environ.pop('LUMENWING_RESERVED_BOOT_SLOT', None)

    def rows(self): return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_mark_comes_only_when_the_slot_is_held(self):
        entered = threading.Event()
        def link():
            with experiment.start_slot('/bundle/debugserver'): entered.set()
        with open(f'{self.registry}.slot0', 'w') as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            worker = threading.Thread(target=link, daemon=True); worker.start()
            self.assertFalse(entered.wait(.2))
            self.assertEqual(self.rows(), [])
            released = time.monotonic()
        worker.join(5)
        self.assertTrue(entered.is_set())
        row, = self.rows()
        self.assertEqual((row['phase'], row['path'], row['pid']), ('start_slot_held', '/bundle/debugserver', os.getpid()))
        self.assertGreaterEqual(row['at'], released)

    def test_no_log_without_the_variable(self):
        del os.environ['LUMENWING_BOOT_PHASES']
        with experiment.start_slot('/bundle/tool'): pass
        self.assertEqual(self.rows(), [])

    def test_unlimited_starts_have_no_slot_mark(self):
        os.environ['LUMENWING_START_SLOTS'] = '0'
        with experiment.start_slot('/bundle/tool'): pass
        self.assertEqual(self.rows(), [])


if __name__ == '__main__':
    unittest.main()
