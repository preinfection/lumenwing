"""Check the 60 Hz budget using native companion frame publications.

Run against a sustained, changing workload. This measures the time the
companion publishes complete frames; physical scan-out requires a separate
Windows presentation trace.
"""
import argparse
import json
import math
import re
import statistics
from pathlib import Path

BUDGET_NS = math.ceil(1_000_000_000 / 60)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='companion output directory, not the frames subdirectory')
    parser.add_argument('--warmup-frames', type=int, default=10)
    parser.add_argument('--min-intervals', type=int, default=600)
    args = parser.parse_args()
    if args.warmup_frames < 0 or args.min_intervals < 1:
        parser.error('warmup must be nonnegative and minimum intervals must be positive')

    receipts = {}
    for path in args.run.glob('frame-*-receipt.json'):
        match = re.fullmatch(r'frame-(\d+)-receipt\.json', path.name)
        if match:
            seq = int(match[1])
            item = json.loads(path.read_text(encoding='utf8'))
            if seq != item['sequence'] or item['kind'] != 'native-quartzcore-companion':
                parser.error(f'Unexpected frame receipt: {path.name}')
            if seq in receipts:
                parser.error(f'Duplicate frame sequence: {seq}')
            receipts[seq] = item

    frames = [item for _, item in sorted(receipts.items())][args.warmup_frames:]
    intervals = []
    gaps = unchanged = invalid = 0
    for earlier, later in zip(frames, frames[1:]):
        if later['sequence'] != earlier['sequence'] + 1 or later['source_epoch'] != earlier['source_epoch']:
            gaps += 1
            continue
        if later['native_render_calls'] <= earlier['native_render_calls']:
            invalid += 1
            continue
        ns = later.get('timing_ns', {}).get('publish_interval')
        if type(ns) is not int or ns <= 0:
            invalid += 1
            continue
        unchanged += later['sha256'] == earlier['sha256']
        intervals.append(ns)

    ordered = sorted(intervals)
    missed = sum(ns > BUDGET_NS for ns in intervals)
    status_path = args.run / 'status.json'
    run_status = json.loads(status_path.read_text(encoding='utf8')) if status_path.exists() else {}
    status = run_status.get('status', 'unknown')
    enough = len(intervals) >= args.min_intervals
    stable = enough and status == 'completed' and not (missed or gaps or invalid or unchanged)
    result = dict(measurement='native QuartzCore frame publication', renderer=run_status.get('renderer', 'software'),
                  completed=status == 'completed',
                  intervals=len(intervals), frame_budget_ms=BUDGET_NS/1e6,
                  mean_hz=len(intervals)*1e9/sum(intervals) if intervals else None,
                  median_ms=statistics.median(intervals)/1e6 if intervals else None,
                  p99_ms=ordered[math.ceil(len(ordered)*.99)-1]/1e6 if ordered else None,
                  max_ms=ordered[-1]/1e6 if ordered else None,
                  missed_budget=missed, sequence_gaps=gaps, invalid_intervals=invalid,
                  unchanged_frames=unchanged, sufficient_samples=enough, meets_60hz_budget=stable)
    print(json.dumps(result, indent=2))
    return 0 if stable else 2


if __name__ == '__main__':
    raise SystemExit(main())
