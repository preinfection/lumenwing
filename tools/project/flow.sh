#!/bin/bash
# Start Xcode (first-launch components root), then click the known setup screens, waiting for Xcode to settle after each.
# Usage: flow.sh <label> [extra env...]
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
label=$1; shift
pkill -f "dyn/project-source.py" ; sleep 1; pkill -f "wsl/arm64-experiment.py /root/macrun-apps"; pkill -f "probe-quartzcore-metal.py --scout"; sleep 2
bash $D/project-run.sh $label LUMENWING_PROJECT_EXTRA_ROOT=/root/macrun-tools/first-launch-27.2 LUMENWING_PROJECT_WATCH=1 "$@" &
bash $D/waitready.sh $label
run=$(head -1 /root/macrun-prof/project-$label.txt)
count() { python3 -c "import json;print(json.load(open('$run/capture/capture-format.json'))['valid_count'])"; }
settle() {  # until the commit count is unchanged for 4 s (max $1 s)
  local last=-1 same=0 t=0
  while [ $t -lt ${1:-60} ]; do c=$(count); if [ "$c" = "$last" ]; then same=$((same+1)); else same=0; fi; last=$c
    [ $same -ge 4 ] && break; sleep 1; t=$((t+1)); done
  [ -f $run/live/stop.json ] && { echo "STOP:"; python3 -c "import json;print(json.load(open('$run/live/stop.json'))['error'][:300])"; exit 1; }
  echo "  settled at $last commits after ${t}s"
}
settle 40
click() { echo "click $1: $2,$3"; python3 $D/click.py $run click 1 $2 $3; settle ${4:-60}; }
click skip 52 594
click ios-off 392 289 30
click continue 414 594
click never 91 388 30
click continue 414 594 90
[ -n "$NEWPROJECT" ] && click new-project 330 260 90
python3 $D/click.py $run windows
python3 $D/click.py $run log 2 | cut -c1-140
echo "run $run"
