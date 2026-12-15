"""Read sanitized registry samples or launches.jsonl offline. Emit no input strings."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys


def summary(values):
    values = sorted(values)
    if not values:
        return None
    return dict(n=len(values), min=values[0], p50=values[(len(values)-1)//2],
                p95=values[math.ceil(.95*len(values))-1], max=values[-1])


def windows(pairs):
    """Half-open, complete pairs only. A missing end is never imputed."""
    points, durations = [], []
    for a, b in pairs:
        if a is not None and b is not None and b >= a:
            durations.append(b-a)
            if b > a:
                points.extend([(a, 1), (b, -1)])
    peak = active = 0
    for _, step in sorted(points):
        active += step
        peak = max(peak, active)
    return dict(duration_ms=summary(durations), observed_peak=peak if durations else None)


def number(x):
    return type(x) is int and x >= 0


def sample(rows):
    unique, conflicts = {}, set()
    duplicates = malformed = 0
    for r in rows:
        if not isinstance(r, dict) or not number(r.get('index')):
            malformed += 1
            continue
        key = r['index']
        if key in unique:
            if unique[key] != r:
                conflicts.add(key)
            else:
                duplicates += 1
        else:
            unique[key] = r
    starts, pairs = [], []
    status, facts = Counter(), Counter()
    for key, r in unique.items():
        if key in conflicts:
            continue
        start, dt = r.get('registry_delta_ms'), r.get('report_after_registry_ms')
        if number(start):
            starts.append(start)
        else:
            facts['missing_start'] += 1
        if r.get('report_present') is not True:
            facts['missing_report'] += 1
            status['unknown'] += 1
            continue
        if number(start) and number(dt):
            pairs.append((start, start+dt))
        else:
            facts['unpaired_report'] += 1
        code = r.get('exit')
        status[str(code) if number(code) else 'unknown'] += 1
        for name in ('error_present', 'stdout_present', 'stderr_present'):
            facts[name] += r.get(name) is True
        if ['bsd', 202, 2] in (r.get('tail') or []):
            facts['tail_202_result_2'] += 1
            facts['tail_202_result_2_exit_1'] += code == 1
    starts.sort()
    return dict(records=len(unique)-len(conflicts), duplicates=duplicates, conflicts=len(conflicts),
                malformed=malformed, status=dict(status), facts=dict(facts), lineage=None,
                registration_gap_ms=summary([b-a for a, b in zip(starts, starts[1:])]),
                registration_to_report=windows(pairs))


def identifier(x):
    return isinstance(x, str) and re.fullmatch('[0-9a-f]{32}', x) is not None


def traces(lines):
    unique, conflicts = {}, set()
    duplicates = malformed = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            if (not isinstance(r, dict) or r.get('v') != 1 or
                    not all(identifier(r.get(k)) for k in ('clock', 'task', 'event', 'image')) or
                    not number(r.get('ns')) or not number(r.get('generation')) or
                    not isinstance(r.get('phase'), str)):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            malformed += 1
            continue
        key = r['clock'], r['event']
        if key in unique:
            if r == unique[key]:
                duplicates += 1
            else:
                conflicts.add(key)
        else:
            unique[key] = r
    domains = defaultdict(lambda: defaultdict(list))
    for key, row in unique.items():
        if key not in conflicts:
            domains[key[0]][row['task']].append(row)
    results = []
    for clock, by_task in sorted(domains.items()):
        tasks, pairs = [], []
        for task, rows in sorted(by_task.items()):
            rows.sort(key=lambda r: r['ns'])
            phase = defaultdict(list)
            for r in rows:
                phase[r['phase']].append(r)
            start = phase['start']
            ends = phase['exit'] or phase['report']
            a = start[0]['ns'] if len(start) == 1 else None
            b = ends[0]['ns'] if len(ends) == 1 else None
            duration = None
            if a is not None and b is not None and b >= a:
                pairs.append((a/1e6, b/1e6))
                duration = (b-a)/1e6
            statuses = {r['status'] for r in rows if r['phase'] in ('exit', 'report', 'eof')
                        and number(r.get('status'))}
            parents = {r['parent'] for r in rows if identifier(r.get('parent'))}
            sources = {r['source'] for r in rows if identifier(r.get('source'))}
            images = {(r['generation'], r['image']) for r in rows}
            waits = {r['host_wait'] for r in phase['wait'] if number(r.get('host_wait'))}
            guests = {r['guest_wait'] for r in rows if number(r.get('guest_wait'))}
            def single(values):
                return next(iter(values)) if len(values) == 1 else None
            keys = ('ns', 'argc', 'envc', 'errno', 'action_count', 'sampled', 'open', 'close',
                    'dup2', 'inherit', 'fileport_dup2', 'chdir', 'ordinary', 'standard',
                    'negative', 'suspended', 'setexec', 'closed_default', 'cwd_ok')
            decisions = [{k: r[k] for k in keys if number(r.get(k))} for r in phase['decision']]
            tasks.append(dict(task=task, parent=single(parents), source_image=single(sources),
                              decisions=decisions, termination_seen=bool(phase['terminate']),
                              start_ns=a, end_ns=b,
                              error_classes=sorted({r['error'] for r in rows
                                                    if r.get('error') in ('guest', 'signal', 'action')}),
                              missing_parent=bool(parents-by_task.keys()), images=sorted(images),
                              root=bool(phase['root']), start_seen=bool(start), exit_seen=bool(phase['exit']),
                              report_seen=bool(phase['report']), eof_seen=bool(phase['eof']),
                              host_wait=single(waits), guest_wait=single(guests), status=single(statuses),
                              rejected=any(r.get('validation_ok') == 0 for r in phase['decision']),
                              gate_seen=bool(phase['gate']), resumed=bool(phase['resume']),
                              duration_ms=duration, report_end_only=not phase['exit'] and bool(ends),
                              ambiguous=(len(statuses)>1 or len(parents)>1 or len(start)>1 or len(ends)>1
                                         or (a is not None and b is not None and b<a))))
        results.append(dict(clock=clock, tasks=tasks, start_to_exit_or_report=windows(pairs)))
    return dict(domains=results, conflicts=len(conflicts), duplicates=duplicates, malformed=malformed)


def analyze(path):
    path = Path(path)
    if path.is_dir():
        path /= 'launches.jsonl'
    if path.suffix == '.json':
        data = json.loads(path.read_bytes())
        if isinstance(data, dict) and all(isinstance(v, list) for v in data.values()):
            return {key: sample(rows) for key, rows in data.items()}
    with path.open('rb') as stream:
        return traces(stream)


if __name__ == '__main__':
    print(json.dumps(analyze(sys.argv[1]), indent=2))
