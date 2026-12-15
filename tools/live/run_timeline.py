"""Where the time of a live Xcode run went. Reads saved records only; starts nothing.

  run_timeline.py stalls   live.json popup.json [--phases boot.jsonl] [--clock samples.jsonl] [--minimum 10]
  run_timeline.py debugger live.json boot.jsonl [--clock samples.jsonl]
  run_timeline.py builds   live.json [--tools tool-runs.jsonl]
  run_timeline.py calls    earlier-progress.json later-progress.json
  run_timeline.py calls    progress-history.jsonl --between START END     (wall clock, as printed by stalls)

live.json     process registry times and Xcode's log times (wall clock)
popup.json    drawing commits per window, in host monotonic nanoseconds
boot.jsonl    LUMENWING_BOOT_PHASES, host monotonic seconds
tool-runs     LUMENWING_TOOL_RUN_LOG: command lines and exit codes
calls         hostCalls and cpuSeconds in two progress reports of one process. Reports are written only at host calls, so their pc shows
              what is asked often, not where the time goes

Nothing is guessed. A step without a record is printed as missing, and an overlap in time is never called a cause."""
import argparse, bisect, json, statistics

STEPS = ('image_begin', 'loader_constructed', 'start_slot_held', 'loader_initialized', 'native_entry', 'launch_released', 'guest_started')
NAMES = {'loader_constructed': 'reading the image and folders', 'start_slot_held': 'waiting for a start slot', 'loader_initialized': 'linking',
         'native_entry': 'kernel setup', 'launch_released': 'waiting for the parent to release it', 'guest_started': 'prewarming'}


def base(path): return path.rsplit('/', 1)[-1]


def images(rows):
    """One entry per started program: {pid, name, marks: {phase: time}}. A process that replaces its program gives several."""
    found = []; current = {}
    for row in sorted(rows, key=lambda row: row['at']):
        if row['phase'] == 'image_begin' or row['pid'] not in current:
            current[row['pid']] = dict(pid=row['pid'], name=base(row['path']), marks={}); found.append(current[row['pid']])
        current[row['pid']]['marks'].setdefault(row['phase'], row['at'])
    return found


def clock(live, rows):
    """(wall minus monotonic, largest disagreement), from processes in both records; None when there is none.
    A registry time is taken near the first image_begin, not at it, so treat results as good to about a second."""
    first = {}
    for image in images(rows):
        if 'image_begin' in image['marks']: first.setdefault(image['pid'], image['marks']['image_begin'])
    offsets = [process['registered'] - first[process['pid']] for process in live['processes'] if process['pid'] in first]
    if not offsets: return None
    middle = statistics.median(offsets)
    return middle, max(abs(value - middle) for value in offsets)


def sampled_clock(live, samples):
    """Interpolate Windows time only within short, same-run guest-clock intervals."""
    if not live.get('name'): raise ValueError('A run name is required to match samples')
    points = sorted((r['guest_ns'] / 1e9, r['unix']) for r in samples if r.get('run') == live['name'])
    if not points: raise ValueError('No clock samples for this run')
    def wall(at):
        i = bisect.bisect_left(points, (at,))
        if i < len(points) and points[i][0] == at: return points[i][1]
        if i == 0 or i == len(points): return None
        a, t = points[i - 1]
        b, u = points[i]
        if b - a > 1 or u <= t or abs((u - t) - (b - a)) > .05: return None
        return t + (at - a) * (u - t) / (b - a)
    return wall


def running(live, start, end):
    """{name: [count, exit codes]} of processes started in the interval."""
    found = {}
    for process in live['processes']:
        if start <= process['registered'] < end:
            row = found.setdefault(process['lastExecutable'], [0, []]); row[0] += 1
            row[1].append(process.get('exit') if 'completed' in process else 'no exit recorded')
    return found


def stalls(popup, minimum=10):
    """Measure every consecutive commit pair, including pairs from different contexts.
    A gap in commit indices means activity in other windows cannot be ruled out."""
    commits = sorted((row['index'], row['at'] / 1e9) for rows in popup.values() for row in rows)
    shown = {window: next((row['at'] / 1e9 for row in rows if row['root']), None) for window, rows in popup.items()}
    created = {window: rows[0]['at'] / 1e9 for window, rows in popup.items() if rows}
    found = []
    for (before, start), (after, end) in zip(commits, commits[1:]):
        if end - start < minimum: continue
        waiting = [window for window in created if created[window] <= start and (shown[window] is None or shown[window] >= end)]
        found.append(dict(start=start, end=end, seconds=end - start, waiting=sorted(waiting, key=int),
                          complete=after == before + 1))
    return found


def debugger(live, rows, wall=None):
    """The last debugger launch as steps [(label, seconds or None)], with what the records cannot show listed as missing."""
    started = images(rows); missing = []; steps = []
    def last(name): return next((image for image in reversed(started) if image['name'] == name), None)
    server, stub = last('lldb-rpc-server'), last('debugserver')
    program = base(live['product']) if live.get('product') else None
    target = last(program) if program else None
    both = clock(live, rows)
    click = [action for action in live.get('actions', ()) if action['name'] == 'Run']
    if not click: missing.append('no Run action recorded')
    if wall is None and both is None: missing.append('no process is in both records, so the clocks cannot be joined')
    if click and (wall or both) and server and 'image_begin' in server['marks']:
        at = server['marks']['image_begin']
        when = wall(at) if wall else at + both[0]
        if when is None: missing.append('clock samples do not cover the debugger start')
        else: steps.append(('Run click to lldb-rpc-server', when - click[-1]['start'] / 1000))
    for label, image in (('lldb-rpc-server', server), (program or 'the program', target), ('debugserver', stub)):
        if image is None: missing.append(f'{label} was never started, or its phases were not recorded'); continue
        previous = image['marks'].get('image_begin')
        for phase in STEPS[1:]:
            at = image['marks'].get(phase)
            steps.append((f'{label}: {NAMES[phase]}', None if at is None or previous is None else at - previous))
            if at is None: missing.append(f'{label} has no {phase} mark: it had not got there when this was saved'); break
            previous = at
    if server and target and 'guest_started' in server['marks'] and 'image_begin' in target['marks']:
        # Xcode and lldb-rpc-server both work here. These records cannot say which one is slow.
        steps.insert(next(i for i, step in enumerate(steps) if step[0].startswith(target['name'] + ':')),
                     ('lldb-rpc-server running, program not yet launched', target['marks']['image_begin'] - server['marks']['guest_started']))
    missing.append('the first packet, the handshake and the attach are not in these records; W-handshakes.json style call records are needed')
    return steps, missing


def builds(live, tools=()):
    """Each build in Xcode's log: the programs started in it and the longest gaps in their registry records.
    Native compiler jobs are not in the process registry, so a stretch can hold one."""
    found = []
    for log in live['logs']:
        if log['kind'] != 'Build': continue
        inside = sorted((p for p in live['processes'] if log['t0'] <= p['registered'] < log['t1'] and p['lastExecutable'] != 'DTServiceHub'),
                        key=lambda p: p['registered'])
        quiet = []; reached = log['t0']; previous = 'start'
        for process in inside:
            if process['registered'] > reached: quiet.append((process['registered'] - reached, previous, process['lastExecutable']))
            end = process.get('completed', log['t1'])
            if end > reached: reached, previous = min(end, log['t1']), process['lastExecutable']
        if log['t1'] > reached: quiet.append((log['t1'] - reached, previous, 'end'))
        commands = {row['pid']: row for row in tools}
        found.append(dict(seconds=log['elapsed'], quiet=sorted(quiet, reverse=True), programs=[
            dict(name=p['lastExecutable'], seconds=p['completed'] - p['registered'] if 'completed' in p else None, exit=p.get('exit'),
                 argv=commands.get(p['pid'], {}).get('argv')) for p in inside]))
    return found


def repeated(tools):
    """Command lines run more than once from the same parent folder with the same exit code: candidates to look at, not proof that a result
    may be reused."""
    seen = {}
    for row in tools: seen.setdefault((tuple(row['argv']), row.get('parentCwd'), row['exitCode']), []).append(row)
    return [(key, len(rows)) for key, rows in seen.items() if len(rows) > 1]


def call_changes(earlier, later):
    """[(call, increase)] between the hostCalls totals of two snapshots, largest first."""
    def totals(value):
        if isinstance(value, dict):
            if isinstance(value.get('hostCalls'), dict): return value['hostCalls']
            value = list(value.values())
        if isinstance(value, list):
            for item in value:
                found = totals(item)
                if found is not None: return found
        return None
    before, after = totals(earlier), totals(later)
    if before is None or after is None: raise ValueError('A report has no hostCalls; it needs patch 0003')
    changes = {name: count - before.get(name, 0) for name, count in after.items()}
    if any(value < 0 for value in changes.values()): raise ValueError('The totals went down: these snapshots are in the wrong order or from two processes')
    return sorted(((name, value) for name, value in changes.items() if value), key=lambda item: -item[1])


def between(history, start, end):
    """The reports that enclose a wall-clock interval. An interval the history does not cover is an error, not a shorter answer."""
    before = [row for row in history if row['epoch'] <= start]; after = [row for row in history if row['epoch'] >= end]
    if not before or not after: raise ValueError('The history does not cover this interval')
    return before[-1], after[0]


def busy(earlier, later):
    """(wall seconds, CPU seconds) of the process between two reports: near equal when it worked, far apart when it waited."""
    if earlier['pid'] != later['pid']: raise ValueError('These reports are from two processes')
    return later['monotonic'] - earlier['monotonic'], later['cpuSeconds'] - earlier['cpuSeconds']


def lines(path):
    with open(path) as stream: return [json.loads(line) for line in stream if line.strip()]


def load(path):
    with open(path) as stream: return json.load(stream)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('report', choices=('stalls', 'debugger', 'builds', 'calls')); parser.add_argument('files', nargs='+')
    parser.add_argument('--phases'); parser.add_argument('--tools'); parser.add_argument('--minimum', type=float, default=10)
    parser.add_argument('--between', nargs=2, type=float, metavar=('START', 'END'))
    parser.add_argument('--clock', help='Windows clock samples for the same run (guest_ns, unix, run)')
    options = parser.parse_args(arguments)
    if options.between and options.report != 'calls': parser.error('--between is only valid for calls')
    if options.clock and options.report not in ('debugger', 'stalls'): parser.error('--clock requires debugger or stalls')
    if options.between: pair = between(lines(options.files[0]), *options.between)
    else: first = load(options.files[0])
    wall = sampled_clock(first, lines(options.clock)) if options.clock else None
    if options.report == 'calls':
        if not options.between: pair = first, load(options.files[1])
        if all('cpuSeconds' in report for report in pair):
            wall, used = busy(*pair); print(f'{wall:.1f} s passed, the process used {used:.1f} s of CPU')
        for name, count in call_changes(*pair)[:25]: print(f'{count:10d}  {name}')
    elif options.report == 'debugger':
        steps, missing = debugger(first, lines(options.files[1]), wall)
        for label, seconds in steps: print(f'{seconds:9.3f} s  {label}' if seconds is not None else f'  missing    {label}')
        for item in missing: print('MISSING: ' + item)
    elif options.report == 'builds':
        tools = lines(options.tools) if options.tools else []
        for build in builds(first, tools):
            print(f"Build, {build['seconds']:.1f} s")
            for seconds, before, after in build['quiet'][:5]: print(f'{seconds:9.1f} s  gap in recorded tool activity between {before} and {after}')
            for program in build['programs']:
                took = 'no end recorded' if program['seconds'] is None else f"{program['seconds']:.1f} s"
                print(f"           {program['name']}: {took}, exit {program['exit']}" + (f"  {' '.join(program['argv'])[:300]}" if program['argv'] else ''))
        for (argv, folder, code), count in repeated(tools): print(f"ran {count} times, exit {code}: {' '.join(argv)[:300]}")
        if not tools: print('MISSING: command lines. Record them with LUMENWING_TOOL_RUN_LOG')
    else:
        both = clock(first, lines(options.phases)) if options.phases else None
        if wall: print('Wall times estimated from matching Windows samples. Durations use guest monotonic time.')
        elif both is None: print('MISSING: --phases with a process in both records, needed to place these on the wall clock')
        else: print(f'Approximate wall times. Largest clock offset deviation {both[1]:.3f} s')
        for stall in stalls(load(options.files[1]), options.minimum):
            print(f"{stall['seconds']:7.1f} s without a commit, {stall['start']:.1f} to {stall['end']:.1f}; windows waiting for content: "
                  f"{', '.join(stall['waiting']) or 'none'}" + ('' if stall['complete'] else '; another window may have drawn'))
            if wall:
                start, end = wall(stall['start']), wall(stall['end'])
                if start is None or end is None:
                    print('           MISSING: clock samples at a gap boundary')
                    continue
            elif both: start, end = stall['start'] + both[0], stall['end'] + both[0]
            else: continue
            print(f'           wall clock {start:.1f} {end:.1f}')
            for name, (count, codes) in running(first, start, end).items(): print(f'           started {count} {name}, exits {sorted(set(map(str, codes)))}')
            for log in first['logs']:
                if start <= log['t1'] <= end: print(f"           Xcode closed the log \"{log['title']}\" {log['t1'] - start:.1f} s in")


if __name__ == '__main__': main()
