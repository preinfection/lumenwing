#!/bin/bash
# Resume a paused child process after a fix. Usage: rchild.sh <run dir> <child pid> [wait s]
L=$1/live/child-$2
n=$(ls $L | grep -c "^stop-"); mv $L/stop.json $L/stop-$((n+1)).json; touch $L/go
for i in $(seq 1 ${3:-20}); do [ -f $L/stop.json ] && break; sleep 1; done
python3 -c "import json;print('reload failed:',json.load(open('$L/reload.json'))['failed'])" 2>/dev/null
[ -f $L/stop.json ] && python3 -c "import json;d=json.load(open('$L/stop.json'));print('STOP:',d['error'][:600]);print(d.get('hostFrames'))" || echo "no new stop in ${3:-20}s"
