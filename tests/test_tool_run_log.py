"""The optional tool run log records finished children and never changes how one is handled."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import arm64_native_tools as native

KERNEL = SimpleNamespace(working_directory="/var/root/dev/Hello")


def child(stderr="", **changes):
    request = SimpleNamespace(argv=("clang", "-v"), env={"SECRET": "hidden-value"}, host_path="/x/clang")
    return dict(dict(path="/usr/bin/clang", request=request, host_identity=dict(pid=42), data=json.dumps(dict(exitCode=1, stderr=stderr)).encode()), **changes)


class ToolRunLog(unittest.TestCase):
    def record(self, *children, log=True):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "runs"
            with mock.patch.dict(os.environ, LUMENWING_TOOL_RUN_LOG=str(path) if log else "", LUMENWING_TOOL_CACHE=""):
                for item, status in children: self.assertIsNone(native.after_child(KERNEL, item, status))
            return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else None

    def test_failed_and_successful_children(self):
        failed, passed = self.record((child("x" * 5000 + "the reason"), 1), (child("a warning"), 0))
        self.assertEqual((failed["pid"], failed["argv"], failed["exitCode"], failed["parentCwd"]), (42, ["clang", "-v"], 1, "/var/root/dev/Hello"))
        self.assertEqual(len(failed["stderr"]), 2000); self.assertTrue(failed["stderr"].endswith("the reason"))
        self.assertEqual((passed["exitCode"], passed["stderr"]), (0, ""))
        self.assertNotIn("hidden-value", json.dumps([failed, passed]))

    def test_off_by_default(self):
        self.assertIsNone(self.record((child(), 1), log=False))

    def test_a_child_without_a_request_or_with_a_bad_report_changes_nothing(self):
        self.assertIsNone(self.record((child(request=None), 1), (child(data=b"not json"), 1)))

    def test_an_unwritable_log_changes_nothing(self):
        with mock.patch.dict(os.environ, LUMENWING_TOOL_RUN_LOG="/no/such/folder/runs", LUMENWING_TOOL_CACHE=""):
            self.assertIsNone(native.after_child(KERNEL, child(), 1))


if __name__ == "__main__":
    unittest.main()
