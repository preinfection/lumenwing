"""Measure actual Windows clicks to the next changed display frame.

Use on Windows in the same boot as the live viewer. No input or capture is
requested. The next changed frame may be unrelated to the click. Inspect
the editor itself before calling a change an action completion.
"""
import argparse
import json
from pathlib import Path
import sys
import time


def records(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            if not line.endswith('\n'):
                return  # A live writer is appending this record.
            yield json.loads(line)


def clock_offset():
    samples = []
    for _ in range(20):
        before = time.perf_counter_ns()
        wall = time.time_ns()
        after = time.perf_counter_ns()
        samples.append((after - before, wall - (after + before) // 2))
    return min(samples)[1]


def measure(inputs, draws, offset, window=None):
    frames = [r for r in draws if r.get('source_epoch_verified') is True and r.get('sha256')
              and type(r.get('drawn_qpc_ns')) is int and type(r.get('presentation_sequence')) is int]
    by_seq = {(r.get('source_epoch'), r['presentation_sequence']): r for r in frames}
    for e in inputs:
        if e.get('event') != 'left-down' or (window is not None and e.get('window') != window):
            continue
        epoch = e.get('source_epoch')
        before = by_seq.get((epoch, e.get('presentation_sequence')))
        if not epoch or not isinstance(e.get('at'), (float, int)) or type(e.get('presentation_sequence')) is not int:
            continue
        start = round(e['at'] * 1e9)
        exact = before is not None
        if before is None:
            # Identical pixels can be suppressed, leaving a gap in the sequence log.
            before = next((r for r in reversed(frames) if r.get('source_epoch') == epoch
                           and r['presentation_sequence'] < e['presentation_sequence']
                           and r['drawn_qpc_ns'] + offset < start), None)
            if before is None:
                continue
        # The native viewer and this tool sample QPC on the same Windows host.
        if before['drawn_qpc_ns'] + offset > start + 5_000_000:
            continue
        row = dict(window=e['window'], x=e['x'], y=e['y'], clicked_at=e['at'],
                   exact_sequence=exact, before=before.get('source_commit'), next_change_s=None)
        for frame in frames:
            if (frame.get('source_epoch') != epoch or frame['sha256'] == before['sha256']
                    or frame['presentation_sequence'] <= e['presentation_sequence']):
                continue
            elapsed = frame['drawn_qpc_ns'] + offset - start
            if elapsed < 0:
                continue
            row.update(after=frame.get('source_commit'), next_change_s=round(elapsed / 1e9, 4))
            break
        yield row


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='Windows live run folder')
    parser.add_argument('--window', type=int)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('Measure on Windows, where the viewer recorded its high-resolution clock')
    rows = measure(records(args.run / 'input.jsonl'), records(args.run / 'presentation.jsonl'),
                   clock_offset(), args.window)
    print(json.dumps(dict(note='Next changed viewer frame, not proof of action completion. Assumes no wall clock step.',
                          clicks=list(rows)), indent=2))
