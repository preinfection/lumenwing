# During a live run's main scroll, request 5 guest thread dumps from the Xcode source. Usage: dumps.sh <live name>
name=$1; out=/root/macrun-prof/dumps-$name; mkdir -p $out
for i in $(seq 1 900); do
  src=$(python3 -c "import json;print(json.load(open('/root/macrun-prof/xcode-$name/status.json'))['source'])" 2>/dev/null)
  [ -n "$src" ] && [ "$(grep -c '"scroll-wheel"' $(dirname $src)/input/input-log.jsonl 2>/dev/null || echo 0)" -ge 90 ] && break
  sleep 1
done
run=$(dirname $src); echo "run $run"
for k in 1 2 3 4 5; do
  rm -f $run/threads-dump.json; touch $run/threads-dump-request
  for w in $(seq 1 40); do [ -f $run/threads-dump.json ] && break; sleep 0.1; done
  cp $run/threads-dump.json $out/dump-$k.json 2>/dev/null && echo "dump $k ok" || echo "dump $k missing"
  sleep 1.2
done
python3 - $out <<'P'
import json,sys,glob,collections
waits=collections.Counter();tops=collections.Counter()
for f in sorted(glob.glob(sys.argv[1]+'/dump-*.json')):
    d=json.load(open(f));ts=d if isinstance(d,list) else d.get('threads',d)
    for t in ts:
        if not isinstance(t,dict):continue
        key=(t.get('thread'),t.get('kind'),t.get('state'),json.dumps(t.get('wait'))[:80])
        waits[key]+=1
        fr=t.get('frames') or t.get('stack') or []
        if t.get('thread')==1:print(f.split('/')[-1],'main',t.get('state'),json.dumps(t.get('wait'))[:100],' <- '.join(str(x.get('name') if isinstance(x,dict) else x)[:50] for x in fr[:6]))
for k,n in waits.most_common(20):print(n,k)
P
