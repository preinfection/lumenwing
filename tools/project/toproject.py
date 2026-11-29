"""From a running Xcode at its first launch screens to the save panel of a new App project. Finds windows by size.
Usage: toproject.py <run dir> [product name] [organization identifier]"""
import json, re, subprocess, sys, time
from pathlib import Path
D = Path(__file__).parent; run = Path(sys.argv[1])
name = sys.argv[2] if len(sys.argv) > 2 else 'HelloWorld'; org = sys.argv[3] if len(sys.argv) > 3 else 'com.example'

def ck(*a): subprocess.run([sys.executable, str(D / 'click.py'), str(run), *map(str, a)], check=True)
def count(): return json.loads((run / 'capture/capture-format.json').read_text())['valid_count']
def stopped():
    p = run / 'live/stop.json'
    if p.exists(): sys.exit('STOP: ' + json.loads(p.read_text())['error'][:400])
def settle(limit=60, quiet=4):
    last, same, t = -1, 0, 0
    while t < limit:
        c = count(); same = same + 1 if c == last else 0; last = c
        if same >= quiet: break
        time.sleep(1); t += 1
    stopped(); print(f'  settled at {last} after {t}s', flush=True)
def windows():
    out = subprocess.run([sys.executable, str(D / 'click.py'), str(run), 'windows'], capture_output=True, text=True).stdout
    rows = []
    for l in out.splitlines():
        m = re.match(r'ctx (\d+): window (\S+) (\S+)x(\S+) ordered=(\S+)', l)
        if m and m.group(2) != 'None': rows.append(dict(window=int(m.group(2)), w=m.group(3), ordered=m.group(5) == 'True'))
    return rows
def wait_window(width, after=0, limit=300, ordered=None):
    t = 0
    while t < limit:
        hits = [r['window'] for r in windows() if r['w'] == width and r['window'] > after and (ordered is None or r['ordered'] == ordered)]
        if hits: return max(hits)
        stopped(); time.sleep(2); t += 2
    sys.exit(f'no {width}-wide window after {limit}s')
def step(label, *a, limit=60, quiet=4):
    print(label, a, flush=True); ck(*a); settle(limit, quiet)

settle(40)
for label, x, y, lim in (('skip', 52, 594, 60), ('ios off', 392, 289, 30), ('continue', 414, 594, 60), ('never', 91, 388, 30), ('continue', 414, 594, 120)):
    step(label, 'click', 1, x, y, limit=lim)
whats_new = wait_window('460'); alert = wait_window('453'); print('whats new', whats_new, 'alert', alert); settle(180, 10)
step('alert ok (brings it forward)', 'click', alert, 418, 135, limit=40)
step("what's new continue", 'click', whats_new, 369, 593, limit=120, quiet=8)
welcome = wait_window('None', after=alert, ordered=True); print('welcome', welcome); settle(60, 6)
step('new project menu', 'click', welcome, 330, 260, limit=40)
menu = wait_window('302', after=welcome, ordered=True); print('menu', menu)
step('up', 'key', menu, 0x26, limit=20); step('return', 'key', menu, 0x0D, limit=120, quiet=8)
chooser = wait_window('730', after=menu); print('template chooser', chooser); settle(120, 8)
step('next', 'click', chooser, 662, 484, limit=90, quiet=6)
step('type name', 'type', chooser, name, limit=40)
step('organization field', 'click', chooser, 434, 227, limit=30)
step('type org', 'type', chooser, org, limit=40)
step('next to save panel', 'click', chooser, 662, 484, limit=180, quiet=8)
panel = wait_window('880', after=chooser, limit=300); print('save panel', panel); settle(60, 6)
print('ready for Create on window', panel, flush=True)
