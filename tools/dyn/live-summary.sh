#!/bin/bash
# Waits for a live run, then: Windows delivery evidence + max frames/s + source window-commit rate during the main scroll.
name=$1; W=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode
f=$W/work/$name-launch.stdout.txt
for i in $(seq 1 300); do grep -qE "resume_exit|Traceback|exited" $f 2>/dev/null && break; sleep 10; done
tail -2 $f | cut -c1-160
cd $W && python3 work/analyze-labelled-live.py xcode-$name $name-presentation.jsonl ${name}-evidence.json >/dev/null && python3 work/summ.py outputs/${name}-evidence.json | head -9
python3 - $name <<'P'
import json,glob,os,statistics,sys
name=sys.argv[1];W='/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode'
rows=[json.loads(l) for l in open(f'{W}/outputs/{name}-presentation.jsonl')]
t=[r['composition_barrier_return_qpc_ns']/1e6 for r in rows];best=0
for i in range(len(t)):
    j=i
    while j<len(t) and t[j]-t[i]<=1000:j+=1
    best=max(best,j-i)
st=json.load(open(f'/root/macrun-prof/xcode-{name}/status.json'))
run=os.path.dirname(st['source'])
cs=sorted(glob.glob(run+'/capture/*-commit.json'),key=lambda p:int(p.split('/')[-1].split('-')[0]))
off=os.stat(cs[0]).st_mtime-json.load(open(cs[0]))['source_received_ns']/1e9
w=[json.load(open(p))['source_received_ns']/1e9+off for p in cs if json.load(open(p)).get('context')==1]
sc=sorted(json.loads(l)['at'] for l in open(run+'/input/input-log.jsonl') if '"scroll-wheel"' in l and '"delivered"' in l)
n=int(os.environ.get('EVENTS','600'));lo=sc[1];hi=sc[min(n,len(sc)-1)]+1
d=[x for x in w if lo<=x<=hi];g=[(b-a)*1000 for a,b in zip(d,d[1:])]
print('max frames in 1 s',best,'| source window commits during main scroll',round(len(d)/(hi-lo),1),'/s, median gap',round(statistics.median(g),1) if g else None,
      '| renders',st.get('native_render_calls'),'unchanged',st.get('unchanged_readbacks'),'coalesced',st.get('coalesced_commits'))
P
