#!/bin/bash
# Guest thread dump (non-idle threads). Usage: tdump.sh <run>
cd $1; rm -f threads-dump.json; touch threads-dump-request
for i in $(seq 1 40); do [ -f threads-dump.json ] && break; sleep 0.5; done
[ -f threads-dump.json ] || { echo "no dump (guest not polling)"; exit 1; }
python3 - <<'P'
import json
d=json.load(open("threads-dump.json"));ts=d if isinstance(d,list) else d.get("threads",d)
for t in ts:
  if not isinstance(t,dict) or "workqueue idle" in json.dumps(t.get("wait")):continue
  fr=t.get("frames") or t.get("stack") or []
  print(t.get("thread"),t.get("state"),json.dumps(t.get("wait"))[:100])
  print("    "+" <- ".join(str(x.get("name") if isinstance(x,dict) else x)[:70] for x in fr[:14]))
P
python3 -c "import json;print('commits',json.load(open('capture/capture-format.json'))['valid_count'])"
ls live
