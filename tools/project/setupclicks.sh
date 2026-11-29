#!/bin/bash
# The five first-launch screens on window 1 of a running project run (Skip, iOS off, Continue, Never, Continue). Usage: setupclicks.sh <label>
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
bash $D/waitready.sh $1
run=$(head -1 /root/macrun-prof/project-$1.txt)
sleep 5
for step in "52 594 60" "392 289 30" "414 594 60" "91 388 30" "414 594 120"; do
  set -- $step; bash $D/clicksettle.sh $run 1 $1 $2 $3 | grep -E "^commits|STOP"
done
python3 $D/click.py $run windows | grep "ordered=True"
echo "run $run"
