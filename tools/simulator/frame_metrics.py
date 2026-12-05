#!/usr/bin/env python3
"""Summarize committed and Windows-presented guest frames from JSONL evidence."""

import argparse
import json
import math
from pathlib import Path
import re
import statistics


SOURCE = 'macrun-source-commit'
SOURCE_CALLBACK = 'macrun-source-consumer-frame'
PRESENTATION = {
    'windows-native-cpp-gdi-dwm-flush',
    'windows-native-direct-cpp-gdi-dwm-flush',
    'windows-native-vulkan-swapchain-dwm-flush',
}
SHA256 = re.compile('[0-9a-f]{64}')


def read_log(path):
    with path.open() as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError('expected a JSON object')
                except ValueError as error:
                    raise ValueError(f'{path}:{number}: {error}') from error
                yield row


def require_int(row, key, minimum=1):
    value = row.get(key)
    if type(value) is not int or value < minimum:
        raise ValueError(f'invalid or missing {key}')
    return value


def validate_frames(rows, kinds, known_epoch=None):
    previous_sequence = 0
    epoch = known_epoch
    result = []
    for row in rows:
        if row.get('kind') not in kinds:
            raise ValueError(f'unexpected frame evidence kind: {row.get("kind")!r}')
        if row.get('source_epoch_verified') is not True or row.get('source', 'guest') != 'guest':
            raise ValueError('frame evidence requires verified guest provenance')
        if row['kind'] in (SOURCE, SOURCE_CALLBACK) and row.get('present_order_verified') is not True:
            raise ValueError('source evidence requires verified present ordering')
        current_epoch = require_int(row, 'source_epoch')
        if epoch is None:
            epoch = current_epoch
        if current_epoch != epoch:
            raise ValueError('frame evidence crosses source epochs')
        sequence = require_int(row, 'sequence')
        if sequence <= previous_sequence:
            raise ValueError('frame sequences must strictly increase')
        previous_sequence = sequence
        digest = row.get('sha256')
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ValueError('frame evidence requires a SHA-256 content digest')
        result.append(row)
    return result, epoch


def percentiles_ms(samples):
    values = sorted(samples)
    if not values:
        return None
    return dict(p50=round(statistics.median(values) / 1e6, 3),
                **{f'p{p}': round(values[math.ceil(p * len(values) / 100) - 1] / 1e6, 3) for p in (95, 99)})


def measure(rows, timestamp, bounds=None):
    times = [require_int(row, timestamp) for row in rows]
    if any(after < before for before, after in zip(times, times[1:])):
        raise ValueError(f'{timestamp} goes backwards')
    start, end = bounds or ((times[0], times[-1]) if times else (0, 0))
    if end < start or bounds is not None and end == start:
        raise ValueError(f'invalid measurement interval for {timestamp}')
    last = None
    changes = []
    spans = []
    last_change = None
    frames = duplicates = 0
    for time, row in zip(times, rows):
        digest = row['sha256']
        if time < start:
            last = digest
            continue
        if time > end:
            break
        frames += 1
        if digest == last:
            duplicates += 1
            continue
        if last is not None:
            changes.append((time, row))
        if last_change is not None:
            spans.append(time - last_change)
        last = digest
        last_change = time
    elapsed = (end - start) / 1e9
    seconds = elapsed if elapsed else None
    totals = dict(observation_seconds=seconds, frames=frames,
                  distinct_content_transitions=len(changes), duplicate_content_frames=duplicates,
                  distinct_fps=round(len(changes) / elapsed, 3) if elapsed and last is not None else None,
                  distinct_interval_ms=percentiles_ms(spans),
                  distinct_interval_median_ns=statistics.median(spans) if spans else None,
                  longest_distinct_interval_ms=round(max(spans) / 1e6, 3) if spans else None)
    return totals, changes


def stage_delay(rows, begin, end):
    spans = [require_int(row, end) - require_int(row, begin) for row in rows
             if begin in row and end in row]
    if any(span < 0 for span in spans):
        raise ValueError(f'invalid QPC ordering from {begin} to {end}')
    return dict(samples=len(spans), ms=percentiles_ms(spans))


def input_latency(input_rows, changes, sources, epoch, selected=None):
    collected = {}
    for row in input_rows:
        number = require_int(row, 'input_sequence')
        if selected is not None and number not in selected:
            continue
        if require_int(row, 'source_epoch') != epoch:
            raise ValueError('input evidence belongs to a different source epoch')
        if number in collected:
            raise ValueError('input sequence repeated in input evidence')
        collected[number] = row
    if selected is not None and collected.keys() != selected:
        raise ValueError('some selected input sequences are missing from input evidence')
    matched = {}
    for time, row in changes:
        commit = row if sources is None else sources.get(row['sequence'])
        if not commit or commit.get('present_order_verified') is not True or 'causal_input_sequence' not in commit:
            continue
        sequence = require_int(commit, 'causal_input_sequence')
        if sequence in collected and sequence not in matched:
            source = collected[sequence]
            stamp = require_int(source, 'collected_qpc_ns')
            if time < stamp:
                raise ValueError('causal presentation precedes input collection')
            sample = dict(input_sequence=sequence, frame_sequence=row['sequence'], latency_ns=time - stamp)
            if 'viewer_ack_qpc_ns' in source and 'viewer_ack_unix_ns' in source:
                ack = require_int(source, 'viewer_ack_qpc_ns')
                if ack < stamp:
                    raise ValueError('input acknowledgment precedes collection')
                sample['composition_unix_ns'] = require_int(source, 'viewer_ack_unix_ns') + (time - ack)
            matched[sequence] = sample
    latencies = [sample['latency_ns'] for sample in matched.values()]
    return dict(inputs=len(collected), causally_linked=len(matched),
                to_composition_barrier_ms=percentiles_ms(latencies),
                median_ns=statistics.median(latencies) if latencies else None,
                linked_presentations=list(matched.values()))


def summarize(present_rows, source_rows=None, input_rows=None, windows_bounds=None, source_bounds=None,
              input_sequences=None):
    present, epoch = validate_frames(present_rows, PRESENTATION)
    viewers = {row.get('pid') for row in present}
    viewer_pid = next(iter(viewers)) if len(viewers) == 1 else None
    present_metrics, changed = measure(present, 'composition_barrier_return_qpc_ns', windows_bounds)
    drawn_metrics, _ = measure(present, 'drawn_qpc_ns', windows_bounds)
    observed = present if windows_bounds is None else [row for row in present
                if windows_bounds[0] <= row['composition_barrier_return_qpc_ns'] <= windows_bounds[1]]
    stages = dict(
        receive_to_submit=stage_delay(observed, 'receive_qpc_ns', 'submit_qpc_ns'),
        submit_to_draw=stage_delay(observed, 'submit_qpc_ns', 'drawn_qpc_ns'),
        draw_to_composition_barrier=stage_delay(observed, 'drawn_qpc_ns', 'composition_barrier_return_qpc_ns'),
    )
    sources = None
    source_metrics = None
    callback_metrics = None
    verification = None
    if source_rows is not None:
        source, epoch = validate_frames(source_rows, {SOURCE, SOURCE_CALLBACK}, epoch)
        kinds = {row['kind'] for row in source}
        if len(kinds) > 1:
            raise ValueError('use one source timing stage per source evidence log')
        if SOURCE_CALLBACK in kinds:
            callback_metrics, _ = measure(source, 'source_observed_monotonic_ns', source_bounds)
        else:
            source_metrics, _ = measure(source, 'source_commit_monotonic_ns', source_bounds)
        sources = {row['sequence']: row for row in source}
        for row in present:
            commit = sources.get(row['sequence'])
            if commit is not None:
                if row['sha256'] != commit['sha256']:
                    raise ValueError('source and presented content differ for the same sequence')
                if ('source_commit' in row and 'source_commit' in commit
                        and row['source_commit'] != commit['source_commit']):
                    raise ValueError('source commit IDs differ for the same sequence')
        selected_matches = sum(row['sequence'] in sources for row in observed)
        selected_commits = sum(row['sequence'] in sources and row.get('source_commit') is not None
                               and sources[row['sequence']].get('source_commit') == row['source_commit']
                               for row in observed)
        verification = dict(matched_presented_sequences=selected_matches,
                            matched_commit_ids=selected_commits,
                            unmatched_presented_sequences=len(observed) - selected_matches)
    latency = input_latency(input_rows, changed, sources, epoch, input_sequences) if input_rows is not None else None
    present_metrics['producer_order_verified_receipts'] = sum(row.get('present_order_verified') is True
                                                              for row in observed)
    return dict(source_epoch=epoch, viewer_pid=viewer_pid,
                source_commit=source_metrics, source_consumer_callback=callback_metrics,
                windows_draw=drawn_metrics,
                windows_composition_barrier=present_metrics,
                physical_scanout_verified=False, sequence_verification=verification, qpc_stage_ms=stages,
                input_to_visible=latency)


def fully_matched(result):
    displayed = result['windows_composition_barrier']
    matched = result['sequence_verification'] or {}
    frames = displayed['frames']
    return (frames > 0 and matched.get('matched_commit_ids') == frames
            and displayed['producer_order_verified_receipts'] == frames)


def live_budget(result, limit_ms):
    """Assess the measured window using exact medians and ordered source proof."""
    displayed = result['windows_composition_barrier']
    input_result = result['input_to_visible'] or {}
    frame_ns = displayed['distinct_interval_median_ns']
    input_ns = input_result.get('median_ns')
    problems = []
    if not fully_matched(result):
        problems.append('ordered source evidence must match every displayed receipt in the window')
    if input_result.get('inputs') != input_result.get('causally_linked'):
        problems.append('some selected input events lack a verified visible response')
    for label, median in (('frame time', frame_ns), ('input-to-visible latency', input_ns)):
        if median is None:
            problems.append(f'no measurable {label} median')
        elif median >= limit_ms * 1e6:
            problems.append(f'{label} median must be below {limit_ms:g} ms')
    return dict(passed=not problems, limit_ms=limit_ms, frame_median_ns=frame_ns,
                input_to_visible_median_ns=input_ns, problems=problems)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('presentation', type=Path, help='verified native viewer receipts')
    parser.add_argument('--source', type=Path, help='producer commit or verified source-side callback evidence')
    parser.add_argument('--input', type=Path, help='causally linked Windows input collection evidence')
    parser.add_argument('--input-sequences', nargs='+', type=int, metavar='ID',
                        help='input events planned for the visible-response workload (default: all in the input log)')
    parser.add_argument('--windows-window', nargs=2, type=int, metavar=('START_QPC_NS', 'END_QPC_NS'))
    parser.add_argument('--source-window', nargs=2, type=int, metavar=('START_MONOTONIC_NS', 'END_MONOTONIC_NS'))
    parser.add_argument('--live-budget-ms', type=float, help='fail unless both verified live medians are below this limit')
    args = parser.parse_args()
    if args.live_budget_ms is not None and not 0 < args.live_budget_ms < math.inf:
        parser.error('--live-budget-ms must be positive and finite')
    selected = set(args.input_sequences) if args.input_sequences else None
    if selected is not None and (args.input is None or min(selected) < 1 or len(selected) != len(args.input_sequences)):
        parser.error('--input-sequences requires --input and unique positive IDs')
    try:
        result = summarize(read_log(args.presentation), read_log(args.source) if args.source else None,
                           read_log(args.input) if args.input else None, args.windows_window, args.source_window,
                           selected)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.live_budget_ms is not None:
        result['live_budget'] = live_budget(result, args.live_budget_ms)
    print(json.dumps(result, indent=2))
    return int(args.live_budget_ms is not None and not result['live_budget']['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
