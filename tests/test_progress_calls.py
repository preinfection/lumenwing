"""Progress reports carry call totals and CPU time, and keep a history only when asked."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import arm64_progress as progress


class ProgressCalls(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.folder = Path(folder.name)
        patcher = mock.patch.dict(os.environ, LUMENWING_PROGRESS_HISTORY=""); patcher.start(); self.addCleanup(patcher.stop)
        self.bridge = SimpleNamespace(loader=None, quiet_counts={"_dlopen": 3})
        live = SimpleNamespace(folder=str(self.folder), kernel=SimpleNamespace(events=[]), result={})
        self.reporter = progress.Reporter(SimpleNamespace(reg_read=lambda register: 0), self.bridge, live)

    def current(self): return json.loads((self.folder / "progress.json").read_text())

    def test_totals_are_copied_at_each_report(self):
        self.reporter.report(); first = self.current()
        self.bridge.quiet_counts["_dlopen"] = 8; self.bridge.objc_walk = SimpleNamespace(walks=20, absent=4, fallbacks=1)
        self.reporter.report(); second = self.current()
        self.assertEqual(first["hostCalls"], {"_dlopen": 3})
        self.assertEqual(second["hostCalls"], {"_dlopen": 8, "objc walks in guest code": 20, "objc names not in the cache": 4,
                                               "objc walks sent to the bridge": 1})
        self.assertEqual(self.bridge.quiet_counts, {"_dlopen": 8})
        self.assertGreaterEqual(second["monotonic"], first["monotonic"]); self.assertGreaterEqual(second["cpuSeconds"], first["cpuSeconds"])

    def test_history_is_off_until_asked_for_even_in_a_running_session(self):
        history = self.folder / "progress-history.jsonl"
        self.reporter.report(); self.assertFalse(history.exists())
        (self.folder / "progress-history-on").touch()
        self.reporter.report(); self.reporter.report()
        self.assertEqual([json.loads(line)["reports"] for line in history.read_text().splitlines()], [2, 3])

    def test_a_reporter_without_call_counts_still_reports(self):
        del self.reporter.bridge  # one made before this code was reloaded
        self.reporter.report()
        self.assertEqual(self.current()["hostCalls"], {})


if __name__ == "__main__":
    unittest.main()
