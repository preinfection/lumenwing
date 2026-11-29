import json,glob,os,statistics,bisect,sys
run=sys.argv[1]
ev=[json.loads(l) for l in open(run+'/input/input-log.jsonl')]
ev=[e for e in ev if e.get('action')=='delivered']
lat=[e['latency_ms'] for e in ev if 'latency_ms' in e]
q=lambda v,p:sorted(v)[int(p*(len(v)-1))]
print('events',len(ev),'| relay->guest queue latency ms: median',round(statistics.median(lat),1),'p90',round(q(lat,.9),1),'max',round(max(lat),1))
cs=sorted(glob.glob(run+'/capture/*-commit.json'),key=lambda p:int(p.split('/')[-1].split('-')[0]))
first=json.load(open(cs[0]));off=os.stat(cs[0]).st_mtime-first['source_received_ns']/1e9
w=[]
for p in cs:
    m=json.load(open(p))
    if m.get('context')==1:w.append(m['source_received_ns']/1e9+off)
w.sort()
gap=[]
for e in ev:
    i=bisect.bisect_right(w,e['at'])
    if i<len(w):gap.append((w[i]-e['at'])*1000)
print('delivered -> next Xcode window commit ms: median',round(statistics.median(gap),1),'p90',round(q(gap,.9),1))
# isolated events (no other input within 300 ms before) = clicks/first scroll ticks: true response time
iso=[]
ats=[e['at'] for e in ev]
for k,e in enumerate(ev):
    if k==0 or e['at']-ats[k-1]>0.3:
        i=bisect.bisect_right(w,e['at'])
        if i<len(w):iso.append(((w[i]-e['queued_at'])*1000,e.get('event')))
print('isolated inputs: queued -> first window commit ms',[(round(a),b) for a,b in iso[:20]])
