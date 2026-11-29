"""Per-commit main-thread CPU of a source-only run, using only the Xcode process's own samples (pid = commits' source_epoch).
Usage: cpfan.py <run dir> <label>"""
import json, glob, os, sys
run, label = sys.argv[1].rstrip('/'), sys.argv[2]
cs = sorted(glob.glob(run + '/capture/*-commit.json'), key=lambda p: int(p.split('/')[-1].split('-')[0]))
ms = [json.load(open(p)) for p in cs]
pid = next(m['source_epoch'] for m in ms if m.get('source_epoch'))
rows = [r for r in (json.loads(l) for l in open(run + '/live/threads-cpu.jsonl')) if r.get('pid') in (None, pid)]
offs = sorted(os.stat(p).st_mtime - m['source_received_ns'] / 1e9 for p, m in zip(cs[-50:], ms[-50:])); off = offs[len(offs) // 2]
sc = sorted(json.loads(l)['at'] for l in open(run + '/input/input-log.jsonl') if '"scroll-wheel"' in l and '"delivered"' in l)
lo, hi = sc[1] - off, sc[-1] - off
rr = [r for r in rows if lo <= r['at'] / 1e9 <= hi]
a, b = rr[0], rr[-1]; t0, t1 = a['at'] / 1e9, b['at'] / 1e9
n = sum(1 for m in ms if m.get('context') == 1 and t0 <= m['source_received_ns'] / 1e9 <= t1); span = t1 - t0
main = (b['cpu'].get('1', 0) - a['cpu'].get('1', 0)) / 1e6
allt = sum(b['cpu'].get(k, 0) - a['cpu'].get(k, 0) for k in b['cpu']) / 1e6
print(f'{label} (pid {pid}, {len(rows)} own samples): {span:.1f} s, {n} window commits ({n/span:.1f}/s); main {main/n:.2f} ms CPU/commit, '
      f'all threads {allt/n:.2f}; main busy {100*main/1e3/span:.0f}% all {100*allt/1e3/span:.0f}%')
