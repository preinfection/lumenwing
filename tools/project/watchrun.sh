#!/bin/bash
# Watch a project run until it stops at a kernel stop, or commits stay unchanged for $2 s (default 60). Prints window changes.
run=$1; quiet=${2:-60}
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
last=""; same=0; prevc=-1
while true; do
  if [ -f $run/live/stop.json ] && [ $run/live/stop.json -nt $run/live/go ] 2>/dev/null || [ -f $run/live/stop.json -a ! -f $run/live/go ]; then
    python3 -c "import json;print('STOP:',json.load(open('$run/live/stop.json'))['error'][:500])"; break; fi
  w=$(python3 $D/click.py $run windows | grep "ordered=True")
  c=$(python3 -c "import json;print(json.load(open('$run/capture/capture-format.json'))['valid_count'])")
  [ "$w" != "$last" ] && { echo "$(date +%T) commits $c"; echo "$w"; last=$w; }
  if [ "$c" = "$prevc" ]; then same=$((same+5)); else same=0; fi; prevc=$c
  [ $same -ge $quiet ] && { echo "$(date +%T) quiet at $c commits"; break; }
  pgrep -f "wsl/arm64-experiment.py /root/macrun-apps" >/dev/null || { echo "Xcode process gone"; break; }
  sleep 5
done
