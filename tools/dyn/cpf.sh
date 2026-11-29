#!/bin/bash
# Benchmark: real Xcode source-only, 60 Hz scroll; reports guest main-thread host CPU per window commit (the frame cost
# that decides whether Xcode makes each 16.7 ms display-link slot). Usage: cpf.sh <label> [extra env...]
label=$1; shift
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
bash $D/source-ab.sh cpf-$label ${LIB:-/root/macrun-tools/dynarmic-unicorn} LUMENWING_THREAD_CPU=1 LUMENWING_TCG_DYLD=1 LUMENWING_NATIVE_SELECTOR=1 LUMENWING_SCROLL_TRACE=0 \
  LUMENWING_PAC_LIBRARY=/root/macrun-tools/unicorn-fast/libmacrun_pac_service.so LUMENWING_NATIVE_PAC_INTERRUPT=1 LUMENWING_NATIVE_CLOCK=1 \
  LUMENWING_NATIVE_TLV=/root/macrun-tools/unicorn-fast/libmacrun_tlv_v1.so LUMENWING_CA_LEAN_CAPTURE=1 LUMENWING_CA_CAPTURE_CONTEXT=1 \
  LUMENWING_SCROLL_RATE=60 LUMENWING_SCROLL_EVENTS=600 LUMENWING_SCROLL_SETTLE=10 "$@" > /dev/null 2>&1
run=$(head -1 /root/macrun-prof/source-cpf-$label.txt | tr -d '\r')
python3 - "$run" "$label" <<'PY'
import json, glob, os, sys, statistics
run, label = sys.argv[1].rstrip('/'), sys.argv[2]
rows = [json.loads(l) for l in open(run + '/live/threads-cpu.jsonl')]
off = os.stat(run + '/live/threads-cpu.jsonl').st_mtime - rows[-1]['at'] / 1e9
sc = sorted(json.loads(l)['at'] for l in open(run + '/input/input-log.jsonl') if '"scroll-wheel"' in l and '"delivered"' in l)
lo, hi = sc[1], sc[-1]
rr = [r for r in rows if lo <= r['at'] / 1e9 + off <= hi]
a, b = rr[0], rr[-1]; t0, t1 = a['at'] / 1e9 + off, b['at'] / 1e9 + off
cs = sorted(glob.glob(run + '/capture/*-commit.json'), key=lambda p: int(p.split('/')[-1].split('-')[0]))
first = json.load(open(cs[0])); coff = os.stat(cs[0]).st_mtime - first['source_received_ns'] / 1e9
w = [m['source_received_ns'] / 1e9 + coff for m in (json.load(open(p)) for p in cs) if m.get('context') == 1]
n = len([x for x in w if t0 <= x <= t1]); span = t1 - t0
main = (b['cpu'].get('1', 0) - a['cpu'].get('1', 0)) / 1e6
allt = sum(b['cpu'].get(k, 0) - a['cpu'].get(k, 0) for k in b['cpu']) / 1e6
print(f'{label}: {span:.1f} s, {n} window commits ({n/span:.1f}/s); main thread {main/n:.2f} ms CPU per commit, '
      f'all guest threads {allt/n:.2f} ms per commit; main busy {100*main/1e3/span:.0f}% all {100*allt/1e3/span:.0f}%')
sa, sb = a.get('syscalls') or {}, b.get('syscalls') or {}
if sb:
    d = {k: (v[0] - sa.get(k, [0, 0])[0], v[1] - sa.get(k, [0, 0])[1]) for k, v in sb.items()}
    timed = sorted(((k, c, t) for k, (c, t) in d.items() if not k.startswith('all:')), key=lambda x: -x[2])
    total = sum(t for _, _, t in timed) / 1e6
    print(f'  deferred kernel calls: {total/n:.2f} ms per commit in handlers; top by time (calls/commit, us each, ms/commit):')
    for k, c, t in timed[:14]: print(f'    {k:10s} {c/n:6.1f}/commit {t/max(c,1)/1e3:7.1f} us  {t/1e6/n:5.2f} ms')
    counts = sorted(((k[4:], c) for k, (c, t) in d.items() if k.startswith('all:')), key=lambda x: -x[1])
    print('  all system calls per commit (incl. inline):', ', '.join(f'{k} {c/n:.1f}' for k, c in counts[:14]))
PY
