"""Queue synthetic input for a running project-source.py Xcode through its input folder (never the user's mouse).
  click.py <run> windows                      list contexts: window id, size, ordered, commits, last commit index
  click.py <run> click <window> <x> <y> [n]   left click (n = click count, default 1) at window points (top-left origin)
  click.py <run> key <window> <vk> [chars] [flags]
  click.py <run> type <window> <text>         key-down/up per character (vk 0 + chars)
  click.py <run> scroll <window> <x> <y> <lines>
  click.py <run> log [n]                      last n input-log lines"""
import json, sys, time, glob, os
from pathlib import Path
run = Path(sys.argv[1]); cmd = sys.argv[2]

def ident():
    r = json.loads((run / 'ready.json').read_text()); return r['pid'], r['source_token']

def send(kind, window, x=0, y=0, **f):
    pid, token = ident()
    ev = dict(event=kind, x=x, y=y, window=window, source_token=token, source_epoch=pid, at=time.time(), **f)
    t = run / 'input' / f'{time.time_ns()}.tmp'; t.write_text(json.dumps(ev)); t.rename(t.with_suffix('.json'))

if cmd == 'windows':
    ctx = {}
    for p in glob.glob(str(run / 'capture/*-commit.json')):
        try: m = json.loads(open(p).read())
        except ValueError: continue
        c = m.get('context'); i = m.get('index', int(os.path.basename(p).split('-')[0]))
        e = ctx.setdefault(c, dict(n=0, last=-1, w=None))
        e['n'] += 1
        if m.get('window_mapping') and i >= e['last']: e['w'] = m['window_mapping']
        e['last'] = max(e['last'], i)
    for c, e in sorted(ctx.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
        w = e['w'] or {}
        print(f"ctx {c}: window {w.get('window')} {w.get('width')}x{w.get('height')} ordered={w.get('ordered')} commits={e['n']} last={e['last']}")
elif cmd == 'click':
    w, x, y = int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5]); n = int(sys.argv[6]) if len(sys.argv) > 6 else 1
    send('mouse-moved', w, x, y); time.sleep(.05)
    for k in range(1, n + 1):
        send('left-down', w, x, y, clicks=k); time.sleep(.08); send('left-up', w, x, y, clicks=k); time.sleep(.08)
elif cmd == 'key':
    w, vk = int(sys.argv[3]), int(sys.argv[4], 0); chars = sys.argv[5] if len(sys.argv) > 5 else ''; fl = int(sys.argv[6], 0) if len(sys.argv) > 6 else 0
    send('key-down', w, vk=vk, chars=chars, flags=fl); time.sleep(.05); send('key-up', w, vk=vk, chars=chars, flags=fl)
elif cmd == 'type':
    w = int(sys.argv[3])
    for ch in sys.argv[4]:  # Windows virtual-key codes: letters/digits are their upper-case ASCII; Shift (0x20000) for capitals
        vk = {' ': 0x20, '-': 0xBD, '.': 0xBE, ',': 0xBC, '/': 0xBF}.get(ch) or ord(ch.upper()); fl = 0x20000 if ch.isupper() else 0
        send('key-down', w, vk=vk, chars=ch, flags=fl); time.sleep(.04); send('key-up', w, vk=vk, chars=ch, flags=fl); time.sleep(.04)
elif cmd == 'scroll':
    send('scroll-wheel', int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5]), lines=int(sys.argv[6]))
elif cmd == 'log':
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    for l in open(run / 'input/input-log.jsonl').read().splitlines()[-n:]: print(l[:300])
