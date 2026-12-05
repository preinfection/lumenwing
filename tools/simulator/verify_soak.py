#!/usr/bin/env python3
"""Verify a continuous hour of overlapping simulator, viewer, and input evidence."""

import argparse
from datetime import datetime
import json
from pathlib import Path

from frame_metrics import fully_matched, live_budget, read_log, require_int


HOUR = 3600
CORE = {'SpringBoard', 'backboardd', 'SimRenderServer', 'launchd_sim'}


def read_observation(rows, expected_end, timer):
    records = list(rows)
    if len(records) < 4 or records[0]['kind'] != 'start' or records[-1]['kind'] != 'end':
        raise ValueError('expected a complete observation with start, samples, and end')
    header, end = records[0], records[-1]
    if end['reason'] != expected_end or end['elapsed_seconds'] < HOUR:
        raise ValueError(f'observation did not complete an hour ({end["reason"]})')
    samples = records[1:-1]
    if any(row['kind'] != 'sample' for row in samples):
        raise ValueError('unexpected record in observation')
    ticks = [row[timer] for row in samples]
    dates = [datetime.fromisoformat(row['utc']) for row in samples]
    if any(date.utcoffset() is None for date in dates):
        raise ValueError('observation timestamps must specify their UTC offset')
    stamps = [date.timestamp() for date in dates]
    if ticks[-1] - ticks[0] < HOUR or any(b <= a for a, b in zip(ticks, ticks[1:])):
        raise ValueError('observation samples lack one continuous monotonic hour')
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        raise ValueError('observation wall timestamps are out of order')
    return header, samples, stamps[0], stamps[-1]


def drift(samples, keys):
    return {key: dict(first=samples[0][key], last=samples[-1][key],
                      change=samples[-1][key] - samples[0][key]) for key in keys}


def largest_gap(timestamps):
    return max(later - earlier for earlier, later in zip(timestamps, timestamps[1:]))


def verify(wsl, windows, performance, activity):
    budget = live_budget(performance, 20)
    if not budget['passed']:
        raise ValueError('verified pre-soak latency budget did not pass')
    guest, guest_samples, guest_start, guest_end = read_observation(
        wsl, 'process and resource observation completed', 'monotonic')
    viewer, viewer_samples, viewer_start, viewer_end = read_observation(
        windows, 'viewer and Windows resources observed', 'elapsed_seconds')
    begin, end = max(guest_start, viewer_start), min(guest_end, viewer_end)
    if end - begin < HOUR:
        raise ValueError('Windows and WSL observations do not overlap for one hour')
    prior_inputs = performance['input_to_visible']['linked_presentations']
    if not prior_inputs or any(require_int(sample, 'composition_unix_ns') / 1e9 > begin for sample in prior_inputs):
        raise ValueError('verified latency input responses must precede the interactive soak')
    if not CORE <= set(guest['required_tasks']):
        raise ValueError('WSL observation did not track the core simulator processes')
    viewer_pid = require_int(viewer, 'viewer_pid')
    renderer = require_int(performance, 'source_epoch')
    if (performance.get('viewer_pid') != viewer_pid or activity.get('viewer_pid') != viewer_pid
            or activity.get('source_epoch') != renderer):
        raise ValueError('viewer or renderer changed between performance and soak evidence')
    def live_tasks(row):
        return {(t['guest'], t['pid'], t['start_ticks']) for t in row['tasks'] if t['state'] not in 'ZX'}

    initial = live_tasks(guest_samples[0])
    identity = guest['identity']
    root = (identity['root_pid'], identity['start_ticks'])
    for row in guest_samples:
        live = live_tasks(row)
        names = {name for name, _, _ in live & initial}
        if not CORE <= names or not any((pid, ticks) == root for _, pid, ticks in live):
            raise ValueError('an original core process was absent during the soak')
        if not any(name == 'SimRenderServer' and pid == renderer for name, pid, _ in live & initial):
            raise ValueError('verified renderer was absent during the soak')
    if any(row['viewer_pid'] != viewer_pid for row in viewer_samples):
        raise ValueError('viewer PID changed during the soak')
    if not fully_matched(activity):
        raise ValueError('activity lacks matching ordered source and presentation receipts')
    inputs = (activity['input_to_visible'] or {}).get('linked_presentations', ())
    verified = sorted(value / 1e9 for sample in inputs
                      if type(value := sample.get('composition_unix_ns')) is int and begin <= value / 1e9 <= end)
    midpoint = (begin + end) / 2
    if not verified or verified[0] >= midpoint or verified[-1] <= midpoint:
        raise ValueError('the interval lacks verified visible responses in both halves of the soak')
    return dict(passed=True, overlap_seconds=end - begin, viewer_pid=viewer_pid, renderer_pid=renderer,
                causal_responses=len(verified), response_span_seconds=verified[-1] - verified[0],
                longest_without_verified_response_seconds=largest_gap([begin, *verified, end]),
                largest_wsl_sample_gap_seconds=largest_gap([row['monotonic'] for row in guest_samples]),
                largest_windows_sample_gap_seconds=largest_gap([row['elapsed_seconds'] for row in viewer_samples]),
                pre_soak_latency=budget,
                wsl_memory_kib=drift([row['memory_kib'] for row in (guest_samples[0], guest_samples[-1])],
                                     ('Pss', 'SwapPss', 'Private_Dirty')),
                wsl_resources=drift(guest_samples, ('fds', 'host_threads')),
                windows_resources=drift(viewer_samples, ('viewer_handles', 'viewer_threads', 'viewer_private_bytes')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wsl', type=Path, help='soak.py observation JSONL')
    parser.add_argument('windows', type=Path, help='observe-windows.ps1 observation JSONL')
    parser.add_argument('performance', type=Path, help='pre-soak frame_metrics result')
    parser.add_argument('activity', type=Path, help='frame_metrics result for the soak')
    args = parser.parse_args()
    try:
        result = verify(read_log(args.wsl), read_log(args.windows), json.loads(args.performance.read_text()),
                        json.loads(args.activity.read_text()))
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(json.dumps(dict(passed=False, error=str(error))))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
