#!/bin/bash
run=$(head -1 /root/macrun-prof/project-$1.txt)
for c in $run/live/child-*; do echo "== $c"; ls $c; [ -f $c/child-report.json ] && python3 -c "import json;d=json.load(open('$c/child-report.json'));print('exit',d.get('exitCode'),'err',str(d.get('error'))[:300]);print('lookups',[(s['name'],s['answer']) for s in d.get('serviceLookups',[])][:12])"; [ -f $c/stop.json ] && python3 -c "import json;print('STOP',json.load(open('$c/stop.json'))['error'][:400])"; tail -c 600 $c/stderr.txt 2>/dev/null; done
ps -eo pid,pcpu,rss,etime,args | grep arm64-exp | grep -v grep | cut -c1-60
grep -a -c "Database mapping failed" $run/guest-watch.txt
grep -a "launch service\|launched" $run/guest-watch.txt | head -5
