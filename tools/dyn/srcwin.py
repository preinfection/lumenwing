import json,glob,os,sys
name=sys.argv[1]
st=json.load(open(f'/root/macrun-prof/xcode-{name}/status.json'));run=os.path.dirname(st['source'])
cs=sorted(glob.glob(run+'/capture/*-commit.json'),key=lambda p:int(p.split('/')[-1].split('-')[0]))
ms=[json.load(open(p)) for p in cs]
offs=sorted(os.stat(p).st_mtime-m['source_received_ns']/1e9 for p,m in zip(cs[-50:],ms[-50:]));off=offs[len(offs)//2]
sc=sorted(json.loads(l)['at'] for l in open(run+'/input/input-log.jsonl') if '"scroll-wheel"' in l and '"delivered"' in l)
lo,hi=sc[1]-off,sc[min(599,len(sc)-1)]-off
rows=[json.loads(l) for l in open(run+'/live/threads-cpu.jsonl')];src=st.get('source_pid') or json.load(open(cs[0])).get('source_epoch');rows=[r for r in rows if r.get('pid') in (None,src)];print('rows for source pid',src,len(rows))
rr=[r for r in rows if lo<=r['at']/1e9<=hi];a,b=rr[0],rr[-1];t0,t1=a['at']/1e9,b['at']/1e9
n=sum(1 for m in ms if m.get('context')==1 and t0<=m['source_received_ns']/1e9<=t1)
sa,sb=a.get('syscalls') or {},b.get('syscalls') or {}
d={k:(v[0]-sa.get(k,[0,0])[0],v[1]-sa.get(k,[0,0])[1]) for k,v in sb.items()}
span=t1-t0
print(f'{name} SOURCE main scroll {span:.1f} s, {n} window commits ({n/span:.1f}/s)')
tot=sum(t for k,(c,t) in d.items() if not k.startswith(('all:','msg:')))
print(f'  deferred handlers {tot/1e6/n:.2f} ms per commit ({100*tot/1e9/span:.0f}% of wall); top:')
for k,(c,t) in sorted(d.items(),key=lambda kv:-kv[1][1])[:16]:
    if not k.startswith('all:'):print(f'    {k:16s} {c/n:6.1f}/commit {t/max(c,1)/1e3:8.1f} us each {t/1e6/n:6.2f} ms/commit')
