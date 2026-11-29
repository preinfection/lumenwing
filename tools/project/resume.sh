#!/bin/bash
# Resume a paused run after a source fix: archive stop.json, touch go, wait for the next stop (max $2 s) and print it.
L=$1/live; n=$(ls $L | grep -c "^stop-"); mv $L/stop.json $L/stop-$((n+10)).json; touch $L/go
for i in $(seq 1 ${2:-30}); do [ -f $L/stop.json ] && break; sleep 1; done
python3 -c "import json;d=json.load(open('$L/reload.json'));print('reload failed:',d['failed'])"
[ -f $L/stop.json ] && python3 -c "import json;d=json.load(open('$L/stop.json'));print('STOP:',d['error'][:1500]);print(d.get('hostFrames'))" || echo "no new stop within ${2:-30}s"
