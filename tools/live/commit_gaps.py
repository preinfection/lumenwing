"""Read-only Xcode boot, child-loader and same-window commit-gap report.

Run from WSL on the original run directory. Capture mtimes approximate wall
time; source_received_ns and boot phase at values use the producer monotonic
clock. Never estimate a constant offset between those clocks. A commit is not
a guarantee of visible content. An idle window need not produce new commits.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median


def lines(path):
    if not path.exists():
        return
    with path.open() as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                if not line.endswith('\n'):
                    break  # live writer
                raise
            yield row


def phases(rows):
    active = {}
    for row in rows:
        pid = row['pid']
        phase = row['phase']
        if phase == 'image_begin':
            active[pid] = {'tool': Path(row['path']).name}
        if pid in active:
            active[pid][phase] = row['at']
            if phase == 'guest_started':
                yield pid, active.pop(pid)


def boot_report(run, first):
    timing = defaultdict(list)
    startup = []
    for pid, launch in phases(lines(run/'boot-phases.jsonl')):
        tool = launch['tool']
        if tool == 'Xcode' and pid in first:
            elapsed = first[pid] - launch['image_begin']
            if elapsed >= 0:
                startup.append({'pid': pid, 'firstCommitSeconds': round(elapsed, 3)})
        if {'loader_initialized', 'loader_constructed', 'start_slot_held'} <= launch.keys():
            timing[tool].append((launch['guest_started'] - launch['image_begin'],
                                 launch['start_slot_held'] - launch['loader_constructed'],
                                 launch['loader_initialized'] - launch['start_slot_held']))
    stats = {}
    for tool, values in timing.items():
        total, slot, loader = zip(*values)
        stats[tool] = dict(launches=len(values), medianLaunch=round(median(total), 3),
                           totalLaunch=round(sum(total), 3), totalSlotWait=round(sum(slot), 3),
                           totalLoader=round(sum(loader), 3))
    return {'startup': startup, 'summedProcessSecondsMayOverlap': stats}


def describe(before, after, samples, events, pid):
    start, finish = before[2], after[2]
    span = [row for row in samples if row.get('pid') == pid and start < row['epoch'] < finish]
    event = max((row for row in events if start < row['at'] < finish),
                key=lambda row: row['at'], default=None)
    gap = dict(indices=[before[0], after[0]], monotonicSeconds=round(after[1]-before[1], 3),
               fileWallSeconds=round(finish-start, 3), samples=len(span))
    if event:
        gap['lastDelivery'] = dict(event=event.get('event'), latencyMs=event.get('latency_ms'),
                                   secondsToCommitFile=round(finish-event['at'], 3))
    if len(span) > 1:
        gap['sampledCpuSeconds'] = round(span[-1]['cpuSeconds'] - span[0]['cpuSeconds'], 3)
        gap['sampledMonotonicSeconds'] = round(span[-1]['monotonic'] - span[0]['monotonic'], 3)
        hits = Counter()
        for sample in span:
            hits.update(sorted({frame['image'] for frame in sample.get('frames', []) if frame.get('image')}))
        gap['samplesContainingImage'] = dict(hits.most_common(6))
    return gap


def report(run, window=None, minimum=30):
    groups = defaultdict(list)
    first = {}
    for path in (run/'capture').glob('*-commit.json'):
        try:
            record = json.loads(path.read_text())
            wall = path.stat().st_mtime
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        if not all(record.get(key) is not None for key in ('source_token','source_epoch','source_received_ns')):
            continue
        pid = record['source_epoch']
        received = record['source_received_ns'] / 1e9
        first[pid] = min(first.get(pid, received), received)
        target = (record.get('window_mapping') or {}).get('window')
        if target is None or (window is not None and target != window):
            continue
        key = pid, record['source_token'], record['context'], target
        groups[key].append((record['index'], received, wall))
    samples = list(lines(run/'live/progress-history.jsonl'))
    delivered = defaultdict(list)
    for row in lines(run/'input/input-log.jsonl'):
        if row.get('action') == 'delivered':
            delivered[row.get('window')].append(row)
    result = boot_report(run, first)
    windows = []
    for (pid, token, context, target), commits in sorted(groups.items()):
        commits.sort()
        gaps = [describe(a, b, samples, delivered[target], pid)
                for a, b in zip(commits, commits[1:]) if b[1] - a[1] >= minimum]
        windows.append(dict(source=token, context=context, window=target, commits=len(commits), gaps=gaps))
    result['windows'] = windows
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--window', type=int)
    parser.add_argument('--minimum', type=float, default=30)
    args = parser.parse_args()
    print(json.dumps(report(args.run, args.window, args.minimum), indent=2))
