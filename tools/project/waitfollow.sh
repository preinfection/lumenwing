#!/bin/bash
# Wait until a follower has drawn up to the latest commit of its context, then snap a PNG. Usage: waitfollow.sh <run> <ctx> <png>
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
run=$1; ctx=$2; out=/root/macrun-prof/follow-$(basename $run)-c$ctx
for i in $(seq 1 300); do
  s=$(python3 -c "import json;print(json.load(open('$out/status.json')).get('status'))" 2>/dev/null)
  [ "$s" = "waiting-for-commit" ] || [ "$s" = "stopped" ] && break; sleep 1
done
echo "status $s after ${i}s"
python3 $D/snap.py $out $D/$3
