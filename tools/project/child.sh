#!/bin/bash
# Inspect one child of a run. Usage: child.sh <run> <child pid>
c=$1/live/child-$2
ls -la $c
for f in stop.json child-report.json; do [ -f $c/$f ] && python3 -c "import json;d=json.load(open('$c/$f'));print('$f:',str(d.get('error'))[:600]);print(d.get('hostFrames'))"; done
tail -c 1500 $c/stderr.txt 2>/dev/null
ps -o pid,pcpu,rss,etime,args -p $2 | cut -c1-200
grep -a "launch service" $1/guest-watch.txt | tail -3
