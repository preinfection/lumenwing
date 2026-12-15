import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
from arm64_process import ProcessSupport
from arm64_guest_processes import signal_group


class GuestTermination(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        registry = patch.dict(os.environ, LUMENWING_PROC_REGISTRY=directory.name)
        registry.start()
        self.addCleanup(registry.stop)
        self.child = ProcessSupport()
        self.child.child_report = 1
        self.child.report_and_exit = Mock()
        self.child.kernel = SimpleNamespace(signal_actions={}, signal_mask=0)
        self.pid = os.getpid()

    def send(self, number):
        self.assertTrue(self.child.request_kill(self.pid, number, 1234))

    def poll(self):
        self.child.kill_poll_at = 0
        self.child.poll_kill_request(self.pid)

    def test_default_term_reports_signal_once(self):
        self.send(15)
        self.poll()
        self.poll()
        self.child.report_and_exit.assert_called_once_with(None, error="killed by signal 15 from pid 1234")

    def test_ignored_term_is_consumed(self):
        self.child.kernel.signal_actions[15] = (1, 0, 0)
        self.send(15)
        self.poll()
        self.child.kernel.signal_actions.clear()
        self.poll()
        self.child.report_and_exit.assert_not_called()

    def test_pending_term_waits_for_unmask(self):
        self.child.kernel.signal_mask = 1 << 14
        self.send(15)
        self.poll()
        self.child.report_and_exit.assert_not_called()
        self.child.kernel.signal_mask = 0
        self.poll()
        self.child.report_and_exit.assert_called_once()

    def test_kill_survives_later_term_during_exec(self):
        self.child.kernel = None
        self.send(9)
        self.send(15)
        self.poll()
        self.child.report_and_exit.assert_called_once_with(None, error="killed by signal 9 from pid 1234")

    def test_custom_handler_is_not_default_termination(self):
        self.child.kernel.signal_actions[15] = (0x123456, 0, 0)
        self.send(15)
        self.poll()
        self.assertEqual(self.child.kernel.pending_signals, {15})
        self.child.report_and_exit.assert_not_called()

    def test_abort_is_separate_from_term_and_obeys_mask(self):
        self.child.kernel.signal_mask = 1 << 5
        self.send(6)
        self.poll()
        self.child.report_and_exit.assert_not_called()
        self.child.kernel.signal_mask = 0
        self.poll()
        self.poll()
        self.child.report_and_exit.assert_called_once_with(None, error="killed by signal 6 from pid 1234")

    def test_caught_abort_enqueues_guest_signal(self):
        self.child.kernel.signal_actions[6] = (0x123456, 0, 0)
        self.send(6)
        self.poll()
        self.assertEqual(self.child.kernel.pending_signals, {6})
        self.child.report_and_exit.assert_not_called()

    def test_reused_pid_does_not_receive_signal(self):
        self.send(15)
        with patch.object(self.child, "host_start", return_value=-1):
            self.poll()
        self.child.report_and_exit.assert_not_called()

    def test_preview_job_group_handles_exit_and_reuse(self):
        caller = SimpleNamespace(guest_pid=400, guest_pgid=401)
        def member(pid, group=901):
            return dict(group=group, host_pid=pid, euid=os.geteuid(), identity=('boot', 50))
        rows = [member(901), member(902), member(903), member(904), member(905, 912)]
        with patch('arm64_guest_processes.tasks', return_value=rows), \
             patch.object(ProcessSupport, 'task_ended', side_effect=lambda pid: pid == 901), \
             patch.object(ProcessSupport, 'host_start', side_effect=lambda pid: 51 if pid == 904 else 50), \
             patch('os.kill', side_effect=AssertionError), patch('os.killpg', side_effect=AssertionError):
            self.assertEqual(signal_group(caller, 901, 15), (0, 2))
            self.assertEqual(signal_group(caller, 999, 15), (3, 0))
            self.assertEqual(signal_group(caller, 401, 15), (1, 0))
            self.assertEqual(signal_group(caller, 912, 0), (0, 1))
            self.assertEqual(sorted(os.listdir(os.environ['LUMENWING_PROC_REGISTRY'])), ['902.term', '903.term'])


if __name__ == "__main__":
    unittest.main()
