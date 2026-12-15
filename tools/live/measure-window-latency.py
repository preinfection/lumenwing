"""Time one new guest window from a click to the Windows presenter drawing it.

Usage (WSL, root): python3 tools/live/measure-window-latency.py <run-name> <window> <x> <y> [--wait 40]

Reports three intervals, each from real evidence:
  click -> guest map     capture/windows.json gains a new window (the guest app's own work)
  guest map -> commit    first capture/N-commit.json for that window's context
  commit -> drawn        presentation.jsonl drawn_qpc_ns, converted with a Windows QPC/wall calibration
Sends one click. Optional --snapshot-check asks an older viewer for a local snapshot.
"""
import json, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def qpc_calibration():
    """(qpc_ns, unix_s) sampled together on the Windows side."""
    out = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                          '[Diagnostics.Stopwatch]::GetTimestamp();[Diagnostics.Stopwatch]::Frequency;'
                          '[DateTimeOffset]::Now.ToUnixTimeMilliseconds()'],
                         capture_output=True, text=True, check=True).stdout.split()
    ticks, frequency, millis = map(int, out[:3])
    return ticks * 1_000_000_000 // frequency, millis / 1000


def matches_window(row, capture, first, window, epoch):
    """A later commit for a different window gives no evidence of this window drawing."""
    index = row.get('source_commit')
    if (type(index) is not int or index < first or row.get('source_epoch') != epoch
            or row.get('source_epoch_verified') is not True or not isinstance(row.get('drawn_qpc_ns'), int)):
        return False
    try:
        manifest = json.loads((capture / f'{index}-commit.json').read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    mapping = manifest.get('window_mapping') or {}
    return (manifest.get('index') == index and manifest.get('source_epoch') == epoch
            and manifest.get('context') == window['context'] and mapping.get('window') == window['window']
            and mapping.get('ordered') is True)


def matches_tile(row, capture, first, window, epoch, snapshot=None):
    """A composite frame's final commit may belong to another context.

    Require the requested tile in this exact presentation plus a valid
    ordered commit for the requested window. Legacy receipts can be joined
    to an explicitly requested viewer snapshot by sequence, hash and epoch.
    """
    if type(row.get('source_commit')) is not int or row['source_commit'] < first:
        return False
    tiles = row.get('tile_windows')
    if tiles is None and snapshot:
        keys = ('sequence', 'presentation_sequence', 'source_epoch', 'source_commit', 'sha256')
        if (snapshot.get('source_epoch_verified') is not True
                or any(row.get(k) is None or snapshot.get(k) != row[k] for k in keys)):
            return False
        tiles = [t.get('window') for t in snapshot.get('window_tiles', [])]
    if not isinstance(tiles, list) or window['window'] not in tiles:
        return False
    return matches_window(dict(row, source_commit=first), capture, first, window, epoch)


def main():
    run, window, x, y = sys.argv[1:5]
    wait = float(sys.argv[sys.argv.index('--wait') + 1]) if '--wait' in sys.argv else 40
    rdir = HERE.parents[2] / 'lumenwing-runs' / 'live' / run
    receipt = json.loads((rdir / 'labelled-live-processes.json').read_text())
    source = Path(receipt['source'])
    render_log = Path(receipt['output'] + '.log')
    windows = lambda: {w['window']: w for w in json.loads((source / 'capture/windows.json').read_text())['windows']}
    before = windows()
    presented = len((rdir / 'presentation.jsonl').read_text().splitlines())
    qpc_ns, qpc_unix = qpc_calibration()
    snapshot = json.loads((source/'capture/capture-format.json').read_text())
    first_index = snapshot['valid_count']
    epoch = snapshot['source_epoch']
    next_snapshot = 0
    drawn_commit = None
    clicked = time.time()
    subprocess.run(['python3', str(HERE / 'xcode-drive.py'), run, 'click-window', window, x, y], capture_output=True, check=True)
    mapped = None
    while time.time() - clicked < wait and mapped is None:
        new = [w for w in windows().values() if w['window'] not in before]
        if new: mapped = (time.time() - clicked, new[0])
        time.sleep(0.05)
    if mapped is None:
        print(json.dumps(dict(run=run, mapped=False, waited_s=wait))); return 1
    context = mapped[1]['context']
    commit = None
    drawn = None
    # Mapping may precede the first commit, and the first commit can have no
    # root layer. The native presenter excludes those empty tiles.
    deadline = max(clicked + wait, time.time() + 10)
    while drawn is None and time.time() < deadline:
        if commit is None:
            for line in render_log.read_text(errors='replace').splitlines():
                if not line.startswith('LIVE_APPLIED='): continue
                fields = line.split('=', 1)[1].split(',')
                if len(fields) != 6 or fields[4] != '1' or fields[2] != str(context): continue
                index = int(fields[1])
                if index < first_index: continue
                f = source / 'capture' / f'{index}-commit.json'
                commit = (index, f.stat().st_mtime - clicked)
                break
            if commit is None:
                time.sleep(0.05)
                continue
        snapshot = None
        if '--snapshot-check' in sys.argv:
            snaps = rdir / 'snapshots'
            try:
                snapshot = json.loads((snaps / 'latest.json').read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            if snaps.is_dir() and not (snaps / 'request').exists() and time.time() >= next_snapshot:
                (snaps / 'request').touch()
                next_snapshot = time.time() + 0.8
        for line in (rdir / 'presentation.jsonl').read_text().splitlines()[presented:]:
            try: row = json.loads(line)
            except json.JSONDecodeError: continue
            if (matches_tile(row, source/'capture', commit[0], mapped[1], epoch, snapshot)
                    or ('tile_windows' not in row and matches_window(row, source/'capture', commit[0], mapped[1], epoch))):
                drawn_commit = row['source_commit']
                drawn = (row['drawn_qpc_ns'] - qpc_ns) / 1e9 + qpc_unix - clicked; break
        time.sleep(0.1)
    print(json.dumps(dict(run=run, window=mapped[1], click_to_map_s=round(mapped[0], 2),
                          drawn_commit=drawn_commit, first_commit=commit and commit[0], click_to_commit_s=commit and round(commit[1], 2),
                          click_to_drawn_s=drawn and round(drawn, 2)), indent=1))
    return 0 if drawn is not None else 1


if __name__ == '__main__':
    sys.exit(main())
