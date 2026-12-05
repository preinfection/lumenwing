#!/usr/bin/env python3
"""Observe an existing standalone simulator process group from inside WSL."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time


PROC = Path('/proc')
BOOT_ID = PROC / 'sys/kernel/random/boot_id'
CLK_TCK = os.sysconf('SC_CLK_TCK')
GONE = (FileNotFoundError, ProcessLookupError)
MEM_FIELDS = ('Size', 'Rss', 'Pss', 'Private_Dirty', 'Swap', 'SwapPss')
REQUIRED = ('SpringBoard', 'backboardd', 'SimRenderServer', 'launchd_sim')


@dataclass(frozen=True)
class Process:
    pid: int
    state: str
    ppid: int
    pgid: int
    sid: int
    cpu_ticks: int
    major_faults: int
    threads: int
    start_ticks: int


def read_stat(pid):
    # comm can contain spaces, newlines and closing parentheses.
    tail = (PROC / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
    return Process(pid, tail[0], int(tail[1]), int(tail[2]), int(tail[3]),
                   int(tail[11]) + int(tail[12]), int(tail[9]), int(tail[17]), int(tail[19]))


def belongs(stat, identity):
    if (stat.pgid, stat.sid) != (identity['root_pid'], identity['root_pid']):
        return False
    if stat.start_ticks < identity['start_ticks']:
        return False
    if stat.pid == identity['root_pid']:
        return stat.start_ticks == identity['start_ticks']
    return True


def registry_matches(pid, registry):
    environ = (PROC / str(pid) / 'environ').read_bytes()
    return os.fsencode(f'LUMENWING_PROC_REGISTRY={registry}') in environ.split(b'\0')


def open_session(run):
    session = json.loads((run / 'session.json').read_text())
    stat = read_stat(int(session['pid']))
    registry = run / 'procs'
    cmdline = (PROC / str(stat.pid) / 'cmdline').read_bytes().split(b'\0')[:-1]
    identity = dict(root_pid=stat.pid, start_ticks=stat.start_ticks,
                    boot_id=BOOT_ID.read_text().strip(), registry=str(registry))
    if (stat.state in 'ZX' or not belongs(stat, identity)
            or cmdline != [os.fsencode(arg) for arg in session['command']]
            or not registry_matches(stat.pid, registry)
            or read_stat(stat.pid).start_ticks != stat.start_ticks):
        raise ValueError('session.json does not identify the active emulator process')
    return identity


def members(identity):
    """Read-only enumeration, including unregistered and orphaned descendants."""
    if BOOT_ID.read_text().strip() != identity['boot_id']:
        raise ValueError('WSL boot ID changed since the recorded session')
    for entry in PROC.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            stat = read_stat(int(entry.name))
            if belongs(stat, identity) and (stat.state in 'ZX'
                    or registry_matches(stat.pid, identity['registry'])):
                yield stat
        except GONE:
            continue


def memory_fields(lines):
    return {label: int(value.split()[0]) for line in lines
            for label, _, value in [line.partition(':')] if label in MEM_FIELDS}


def host_sample():
    vm_counts = ('oom_kill', 'pgmajfault', 'pswpin', 'pswpout')
    return dict(psi={kind: (PROC / 'pressure' / kind).read_text().splitlines()
                     for kind in ('cpu', 'memory', 'io')},
                meminfo_kib={key: int(value.split()[0])
                             for line in (PROC / 'meminfo').read_text().splitlines()
                             for key, _, value in [line.partition(':')]
                             if key in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree',
                                        'CommitLimit', 'Committed_AS', 'AnonPages', 'Shmem')},
                vmstat={key: int(value) for key, value in
                        (line.split() for line in (PROC / 'vmstat').read_text().splitlines())
                        if key in vm_counts},
                loadavg=(PROC / 'loadavg').read_text().strip())


def memory_alerts(host, initial_oom=None):
    memory = host['meminfo_kib']
    alerts = []
    if memory['MemAvailable'] <= 512 * 1024 and memory['SwapFree'] <= 512 * 1024:
        alerts.append('critical-memory-and-swap-headroom')
    elif memory['MemAvailable'] <= 1024 * 1024 and memory['SwapFree'] <= 2 * 1024 * 1024:
        alerts.append('low-memory-and-swap-headroom')
    oom = host['vmstat'].get('oom_kill')
    if oom is not None and initial_oom is not None and oom > initial_oom:
        alerts.append('host-oom-kill-since-observer-start')
    return alerts


def map_kind(path, perms):
    name = path.rsplit('/', 1)[-1]
    if name.startswith(('dyld_shared_cache_', 'dyld_sim_shared_cache_')):
        return 'shared_cache'
    if not path or path.startswith('[anon:'):
        return 'anonymous_executable' if 'x' in perms else 'anonymous'
    if path.startswith(('memfd:', '/memfd:', '/dev/shm/', '[anon_shmem:')):
        return 'shared_memory'
    if path == '[heap]':
        return 'heap'
    if path == '[stack]':
        return 'stack'
    if path.startswith('['):
        return 'special'
    return 'other_file'


def map_memory(path):
    groups = {}
    kind = None
    with path.open() as stream:
        for line in stream:
            # VMA headers look like "start-end rw-p offset dev inode [path]".
            fields = line.split(None, 5) if '-' in line.split(' ', 1)[0] else ()
            if len(fields) >= 5:
                kind = map_kind(fields[5].strip() if len(fields) == 6 else '', fields[1])
                groups.setdefault(kind, Counter())
            elif kind is not None:
                label, _, value = line.partition(':')
                if label in MEM_FIELDS:
                    groups[kind][label] += int(value.split()[0])
    return groups


def process_sample(stat, registry, maps, pss):
    path = PROC / str(stat.pid)
    registered = registry / str(stat.pid)
    try:
        guest = Path(registered.read_text().strip()).name
    except FileNotFoundError:
        guest = None
    row = dict(pid=stat.pid, start_ticks=stat.start_ticks, ppid=stat.ppid,
               state=stat.state, guest=guest, host_threads=stat.threads,
               cpu_ticks=stat.cpu_ticks, major_faults=stat.major_faults)
    if stat.state in 'ZX':
        return row
    if pss or maps:
        memory = memory_fields((path / 'smaps_rollup').read_text().splitlines())
    else:
        status = {'VmRSS': 'Rss', 'VmSwap': 'Swap'}
        memory = {status[label]: int(value.split()[0]) for line in (path / 'status').read_text().splitlines()
                  for label, _, value in [line.partition(':')] if label in status}
    row.update(fds=len(list((path / 'fd').iterdir())), memory_kib=memory)
    if maps:
        row['maps_kib'] = map_memory(path / 'smaps')
    if read_stat(stat.pid).start_ticks != stat.start_ticks:
        raise ProcessLookupError(stat.pid)
    return row


def sample(identity, maps=False, previous=None, pss=True):
    start = time.monotonic()
    registry = Path(identity['registry'])
    tasks = []
    vanished = []
    totals = Counter()
    for stat in members(identity):
        try:
            row = process_sample(stat, registry, maps, pss)
        except GONE:
            vanished.append(stat.pid)
            continue
        tasks.append(row)
        totals.update(row.get('memory_kib', {}))
    if previous is not None:
        prior = {(task['pid'], task['start_ticks']): task for task in previous['tasks']}
        elapsed = start - previous['monotonic']
        for row in tasks:
            old = prior.get((row['pid'], row['start_ticks']))
            if old is not None and elapsed > 0:
                row['cpu_percent_of_one_core'] = round((row['cpu_ticks'] - old['cpu_ticks'])
                                                        * 100 / CLK_TCK / elapsed, 2)
                row['major_faults_delta'] = row['major_faults'] - old['major_faults']
    return dict(kind='sample', utc=datetime.now(timezone.utc).isoformat(), monotonic=start,
                tasks=tasks, vanished_during_sample=vanished, host=host_sample(), memory_kib=totals,
                proportional_memory_sample=bool(pss or maps),
                fds=sum(row.get('fds', 0) for row in tasks),
                host_threads=sum(row['host_threads'] for row in tasks),
                sample_wall_seconds=round(time.monotonic() - start, 4))


def required_failure(current, identity, tracked):
    live = {(task['pid'], task['start_ticks']) for task in current['tasks'] if task['state'] not in 'ZX'}
    if (identity['root_pid'], identity['start_ticks']) not in live:
        return 'emulator process group leader exited'
    missing = sorted(name for name, instances in tracked.items() if not instances & live)
    if missing:
        return 'required original process exited: ' + ', '.join(missing)
    return None


def exit_reports(current, identity, tracked):
    """Look for the runtime's existing bounded terminal reports after a loss."""
    live = {task['pid'] for task in current['tasks'] if task['state'] not in 'ZX'}
    expected = {pid for instances in tracked.values() for pid, _ in instances}
    root_pid = identity['root_pid']
    expected.add(root_pid)
    run = Path(identity['registry']).parent
    reports = []
    for pid in sorted(expected - live):
        if pid == root_pid:
            paths = [run / 'trace.json']
        else:
            paths = [run / f'trace.json.child-{pid}']
            paths.extend((run / 'live').glob(f'**/child-{pid}/child-report.json'))
        for path in paths:
            try:
                with path.open('rb') as stream:
                    data = stream.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    reports.append(dict(pid=pid, path=str(path), details='report exceeds read budget'))
                    continue
                result = json.loads(data)
                reports.append(dict(pid=pid, path=str(path), status=result.get('status'),
                                    error=result.get('error'), exit_code=result.get('exitCode')))
            except (OSError, ValueError):
                continue
    return reports


def monitor(identity, out, seconds, interval, maps_every, required, pss_every=300):
    def emit(value):
        print(json.dumps(value, separators=(',', ':')), file=out, flush=True)

    start = time.monotonic()
    initial_oom = host_sample()['vmstat'].get('oom_kill')
    emit(dict(kind='start', identity=identity, planned_seconds=seconds, required_tasks=required,
              initial_host_oom_kills=initial_oom))
    reason = 'interrupted'
    previous = None
    next_maps = start if maps_every else float('inf')
    next_pss = start
    tracked = None
    terminal_reports = []
    try:
        while True:
            now = time.monotonic()
            final_sample = now - start >= seconds
            maps = bool(maps_every and (final_sample or now >= next_maps))
            if maps:
                next_maps = now + maps_every
            pss = final_sample or maps or now >= next_pss
            if pss:
                next_pss = now + pss_every
            current = sample(identity, maps, previous, pss)
            current['memory_alerts'] = memory_alerts(current['host'], initial_oom)
            emit(current)
            if tracked is None:
                tracked = {name: {(task['pid'], task['start_ticks']) for task in current['tasks']
                                  if task['guest'] == name and task['state'] not in 'ZX'} for name in required}
            failure = required_failure(current, identity, tracked)
            if failure is not None:
                reason = failure
                terminal_reports = exit_reports(current, identity, tracked)
                break
            if final_sample:
                reason = 'process and resource observation completed'
                break
            previous = current
            due = min(current['monotonic'] + interval, start + seconds)
            time.sleep(max(0, due - time.monotonic()))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        reason = str(error)
    emit(dict(kind='end', reason=reason, elapsed_seconds=time.monotonic() - start,
              terminal_reports=terminal_reports))
    return 0 if reason == 'process and resource observation completed' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('preflight', help='report host memory, swap, and cumulative OOM kills')
    observe = commands.add_parser('observe', help='sample resources without controlling the launcher')
    observe.add_argument('run', type=Path)
    observe.add_argument('--out', type=Path, required=True)
    observe.add_argument('--seconds', type=float, default=3600)
    observe.add_argument('--interval', type=float, default=30)
    observe.add_argument('--maps-every', type=float, default=300, help='0 disables full smaps attribution')
    observe.add_argument('--pss-every', type=float, default=300, help='seconds between proportional page walks')
    observe.add_argument('--require', nargs='*', default=REQUIRED, metavar='GUEST')
    clean = commands.add_parser('check-clean', help='check the previously recorded session after stop')
    clean.add_argument('observation', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'preflight':
            host = host_sample()
            print(json.dumps(dict(boot_id=BOOT_ID.read_text().strip(), host=host,
                                  overcommit_memory=int((PROC / 'sys/vm/overcommit_memory').read_text()),
                                  memory_alerts=memory_alerts(host))))
            return 0
        if args.action == 'check-clean':
            with args.observation.open() as stream:
                start = json.loads(stream.readline())
            if start['kind'] != 'start':
                raise ValueError('expected a soak start record')
            survivors = [vars(stat) for stat in members(start['identity'])]
            print(json.dumps(dict(survivors=survivors)))
            return bool(survivors)
        if not (0 < args.seconds <= 86400 and 0 < args.interval <= 86400
                and 0 <= args.maps_every <= 86400 and 0 < args.pss_every <= 86400):
            parser.error('invalid observation duration or intervals')
        identity = open_session(args.run.resolve())
        with args.out.open('x') as out:
            return monitor(identity, out, args.seconds, args.interval, args.maps_every, args.require, args.pss_every)
    except (KeyError, OSError, ValueError) as error:
        print(f'{parser.prog}: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
