"""Metrics of one real-Xcode source run (capture-profiled-source.py layout):
startup = run folder birth -> first ordered-window commit; cadence = commits received during scripted scrolling."""
import json, statistics, subprocess, sys
from pathlib import Path
run = Path(sys.argv[1]); cap = run / 'capture'
born = float(subprocess.run(['stat', '-c', '%W', str(run)], capture_output=True, text=True).stdout)
commits = sorted(cap.glob('*-commit.json'), key=lambda p: int(p.name.split('-')[0]))
first = commits[0]
offset = first.stat().st_mtime - json.loads(first.read_text())['source_received_ns'] / 1e9  # monotonic -> wall
received = [json.loads(p.read_text())['source_received_ns'] / 1e9 + offset for p in commits]
scrolls = sorted(json.loads(l)['at'] for l in (run / 'input/input-log.jsonl').read_text().splitlines()
                 if '"scroll-wheel"' in l and '"delivered"' in l)
main = scrolls[1:] if len(scrolls) > 1 else scrolls          # the first wheel is the warm-up
lo, hi = main[0], main[-1] + 2.0
during = [t for t in received if lo <= t <= hi]
gaps = [(b - a) * 1000 for a, b in zip(during, during[1:])]
latency = [json.loads(l)['latency_ms'] for l in (run / 'input/input-log.jsonl').read_text().splitlines()
           if '"scroll-wheel"' in l and '"delivered"' in l]
print(json.dumps(dict(run=run.name, total_commits=len(commits), startup_s=round(received[0] - born, 1),
                      scroll_events=len(main), scroll_window_s=round(hi - lo, 1), commits_during_scroll=len(during),
                      commits_per_s=round(len(during) / (hi - lo), 2), median_commit_gap_ms=round(statistics.median(gaps), 1) if gaps else None,
                      p90_commit_gap_ms=round(sorted(gaps)[int(len(gaps) * 0.9)], 1) if gaps else None,
                      median_input_delivery_ms=round(statistics.median(latency), 1))))
