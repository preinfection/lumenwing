"""Tests for provenance-based metrics and read-only WSL session observation."""
import json
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'simulator'))
import frame_metrics
import verify_soak
if sys.platform.startswith('linux'):
    import soak


class FrameMetrics(unittest.TestCase):
    def frame(self, sequence, content, stamp):
        return dict(kind='windows-native-cpp-gdi-dwm-flush', sequence=sequence, source_epoch=10,
                    sha256=content * 64, source_epoch_verified=True,
                    receive_qpc_ns=stamp - 9_000_000, submit_qpc_ns=stamp - 6_000_000,
                    drawn_qpc_ns=stamp - 2_000_000, composition_barrier_return_qpc_ns=stamp)

    def test_duplicate_content_and_tail_time_do_not_inflate_fps(self):
        rows = [self.frame(i, content, 1_000_000_000 + i * 25_000_000)
                for i, content in enumerate('aabbac', 1)]
        result = frame_metrics.summarize(rows, windows_bounds=(1_000_000_000, 2_000_000_000))
        display = result['windows_composition_barrier']
        self.assertEqual(display['distinct_content_transitions'], 3)
        self.assertEqual(display['duplicate_content_frames'], 2)
        self.assertEqual(display['distinct_fps'], 3)
        self.assertEqual(display['distinct_interval_ms'], {'p50': 50, 'p95': 50, 'p99': 50})
        self.assertEqual(result['qpc_stage_ms']['receive_to_submit']['ms']['p99'], 3)
        self.assertIsNone(result['source_commit'])
        self.assertEqual(result['windows_draw']['distinct_fps'], 3)

    def test_window_counts_change_from_known_pre_window_frame(self):
        rows = [self.frame(1, 'a', 900_000_000), self.frame(2, 'b', 1_100_000_000)]
        result = frame_metrics.summarize(rows, windows_bounds=(1_000_000_000, 2_000_000_000))
        self.assertEqual(result['windows_composition_barrier']['distinct_fps'], 1)
        self.assertIsNone(result['windows_composition_barrier']['distinct_interval_ms'])

    def test_source_and_windows_clocks_are_separate_and_latency_requires_causality(self):
        windows = [self.frame(1, 'a', 1_000_000_000), self.frame(3, 'c', 1_050_000_000)]
        source = [dict(kind=frame_metrics.SOURCE, sequence=i, source_epoch=10,
                       source_epoch_verified=True, present_order_verified=True,
                       source_commit_monotonic_ns=i * 30_000_000,
                       sha256=content * 64) for i, content in enumerate('abc', 1)]
        source[-1]['causal_input_sequence'] = 5
        inputs = [dict(source_epoch=10, input_sequence=i, collected_qpc_ns=1_030_000_000) for i in (5, 6)]
        result = frame_metrics.summarize(windows, source, inputs)
        self.assertEqual(result['sequence_verification']['matched_presented_sequences'], 2)
        self.assertEqual(result['source_commit']['distinct_interval_ms']['p50'], 30)
        self.assertEqual(result['windows_composition_barrier']['distinct_interval_ms']['p50'], 50)
        self.assertEqual(result['input_to_visible']['causally_linked'], 1)
        self.assertEqual(result['input_to_visible']['to_composition_barrier_ms']['p50'], 20)
        source[-1]['sha256'] = 'd' * 64
        with self.assertRaisesRegex(ValueError, 'content differ'):
            frame_metrics.summarize(windows, source, inputs)

    def test_rejects_unverified_or_reused_sequences(self):
        frame = self.frame(1, 'a', 1_000_000_000)
        with self.assertRaisesRegex(ValueError, 'strictly increase'):
            frame_metrics.summarize([frame, frame])
        frame['source_epoch_verified'] = False
        with self.assertRaisesRegex(ValueError, 'verified guest'):
            frame_metrics.summarize([frame])

    def test_consumer_callback_timing_has_its_own_stage(self):
        frame = self.frame(1, 'a', 1_000_000_000)
        callback = dict(frame, kind=frame_metrics.SOURCE_CALLBACK, present_order_verified=True,
                        source_observed_monotonic_ns=40_000_000)
        result = frame_metrics.summarize([frame], [callback])
        self.assertIsNone(result['source_commit'])
        self.assertEqual(result['source_consumer_callback']['frames'], 1)

    def test_live_budget_uses_true_median_and_strict_limit(self):
        start = 1_000_000_000
        windows = [dict(self.frame(i, chr(96+i), start+offset), present_order_verified=True, source_commit=i, pid=90)
                   for i, offset in enumerate((0, 10_000_000, 40_000_000), 1)]
        sources = [dict(row, kind=frame_metrics.SOURCE, source_commit_monotonic_ns=i*10_000_000)
                   for i, row in enumerate(windows, 1)]
        sources[1]['causal_input_sequence'] = 5
        inputs = [dict(source_epoch=10, input_sequence=5, collected_qpc_ns=start+5_000_000,
                       viewer_ack_qpc_ns=start+9_000_000, viewer_ack_unix_ns=2_000_000_000)]
        report = frame_metrics.summarize(windows, sources, inputs)
        result = frame_metrics.live_budget(report, 20)
        self.assertFalse(result['passed'])
        self.assertEqual(result['frame_median_ns'], 20_000_000)
        self.assertEqual(result['input_to_visible_median_ns'], 5_000_000)
        self.assertEqual(report['input_to_visible']['linked_presentations'][0]['composition_unix_ns'], 2_001_000_000)
        self.assertTrue(frame_metrics.live_budget(report, 21)['passed'])
        extra = [*inputs, dict(source_epoch=10, input_sequence=6, collected_qpc_ns=start+7_000_000)]
        incomplete = frame_metrics.summarize(windows, sources, extra)
        self.assertIn('some selected input events lack a verified visible response',
                      frame_metrics.live_budget(incomplete, 21)['problems'])
        selected = frame_metrics.summarize(windows, sources, extra, input_sequences={5})
        self.assertTrue(frame_metrics.live_budget(selected, 21)['passed'])
        with self.assertRaisesRegex(ValueError, 'selected input sequences are missing'):
            frame_metrics.summarize(windows, sources, extra, input_sequences={5, 7})
        del sources[0]['source_commit']
        self.assertFalse(frame_metrics.live_budget(frame_metrics.summarize(windows, sources, inputs), 21)['passed'])
        sources[0]['source_commit'] = 1
        windows[0]['present_order_verified'] = False
        self.assertFalse(frame_metrics.live_budget(frame_metrics.summarize(windows, sources, inputs), 21)['passed'])


class SoakEvidence(unittest.TestCase):
    def test_requires_full_overlap_and_visible_activity_throughout(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        tasks = [dict(guest=name, pid=pid, start_ticks=100+pid, state='S') for pid, name in
                 enumerate(('SimRenderServer', 'SpringBoard', 'backboardd', 'launchd_sim', 'simctl'), 10)]
        wsl = [dict(kind='start', identity=dict(root_pid=14, start_ticks=114), required_tasks=list(verify_soak.CORE))]
        windows = [dict(kind='start', viewer_pid=90)]
        for sec in (0, 1830, 3660):
            stamp = (start+timedelta(seconds=sec)).isoformat()
            wsl.append(dict(kind='sample', utc=stamp, monotonic=sec+100, tasks=tasks,
                            memory_kib=dict(Pss=100, SwapPss=2, Private_Dirty=90), fds=32, host_threads=9))
            windows.append(dict(kind='sample', utc=stamp, elapsed_seconds=sec, viewer_pid=90,
                                viewer_private_bytes=10, viewer_handles=11, viewer_threads=12))
        wsl.append(dict(kind='end', elapsed_seconds=3660, reason='process and resource observation completed'))
        windows.append(dict(kind='end', elapsed_seconds=3660, reason='viewer and Windows resources observed'))
        performance = dict(source_epoch=10, viewer_pid=90, windows_composition_barrier=dict(
            frames=10, distinct_interval_median_ns=16_000_000, producer_order_verified_receipts=10),
            sequence_verification=dict(unmatched_presented_sequences=0, matched_commit_ids=10),
            input_to_visible=dict(median_ns=12_000_000, inputs=1, causally_linked=1, linked_presentations=[
                dict(composition_unix_ns=int(start.timestamp()*1e9) - 1_000_000_000)]))
        timestamps = [int((start+timedelta(seconds=value)).timestamp()*1e9) for value in (20, 3620)]
        activity = dict(performance, input_to_visible=dict(
            linked_presentations=[dict(composition_unix_ns=stamp) for stamp in timestamps]))
        result = verify_soak.verify(wsl, windows, performance, activity)
        self.assertTrue(result['passed'])
        self.assertEqual(result['largest_windows_sample_gap_seconds'], 1830)
        self.assertEqual(result['longest_without_verified_response_seconds'], 3600)
        with self.assertRaisesRegex(ValueError, 'ordered source and presentation'):
            verify_soak.verify(wsl, windows, performance, dict(activity, sequence_verification=None))
        with self.assertRaisesRegex(ValueError, 'visible responses'):
            verify_soak.verify(wsl, windows, performance, dict(activity, input_to_visible=None))
        windows[-2]['utc'] = (start+timedelta(seconds=3590)).isoformat()
        with self.assertRaisesRegex(ValueError, 'do not overlap'):
            verify_soak.verify(wsl, windows, performance, activity)


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Linux /proc')
class Soak(unittest.TestCase):
    def test_memory_alerts_use_swap_headroom_and_increase_in_oom_count(self):
        host = dict(meminfo_kib=dict(MemAvailable=256 * 1024, SwapFree=0), vmstat=dict(oom_kill=3))
        self.assertEqual(soak.memory_alerts(host, 2), [
            'critical-memory-and-swap-headroom', 'host-oom-kill-since-observer-start'])
        host['meminfo_kib']['SwapFree'] = 3 * 1024 * 1024
        self.assertEqual(soak.memory_alerts(host, 3), [])

    def test_observes_and_checks_only_the_verified_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            registry = run / 'procs'
            registry.mkdir()
            command = [sys.executable, '-c', 'import time; time.sleep(5)']
            process = subprocess.Popen(command, env=dict(os.environ, LUMENWING_PROC_REGISTRY=str(registry)),
                                       start_new_session=True)
            try:
                (registry / str(process.pid)).write_text('/test/Guest')
                manifest = run / 'session.json'
                manifest.write_text(json.dumps(dict(pid=process.pid, command=command + ['wrong'])))
                with self.assertRaisesRegex(ValueError, 'does not identify'):
                    soak.open_session(run)
                manifest.write_text(json.dumps(dict(pid=process.pid, command=command)))
                identity = soak.open_session(run)
                self.assertEqual([p.pid for p in soak.members(identity)], [process.pid])
                with (run / 'observation.jsonl').open('w') as stream:
                    self.assertEqual(soak.monitor(identity, stream, 0.1, 0.04, 0, ['Guest']), 0)
                rows = list(frame_metrics.read_log(run / 'observation.jsonl'))
                self.assertEqual(rows[-1]['reason'], 'process and resource observation completed')
                self.assertGreaterEqual(rows[-1]['elapsed_seconds'], 0.1)
                self.assertGreater(rows[1]['memory_kib']['Pss'], 0)
                light = soak.sample(identity, pss=False)
                self.assertFalse(light['proportional_memory_sample'])
                self.assertNotIn('Pss', light['memory_kib'])
                self.assertEqual(rows[1]['tasks'][0]['guest'], 'Guest')
                self.assertIsNotNone(soak.required_failure(rows[1], identity, {'Guest': {(process.pid, -1)}}))
                failed_pid = process.pid + 100_000
                (run / f'trace.json.child-{failed_pid}').write_text(json.dumps({'error': 'child failure'}))
                failure = soak.exit_reports(rows[1], identity, {'Helper': {(failed_pid, 1)}})
                self.assertEqual([(r['pid'], r['error']) for r in failure], [(failed_pid, 'child failure')])
            finally:
                process.terminate()
                process.wait(timeout=5)
            self.assertEqual(list(soak.members(identity)), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
