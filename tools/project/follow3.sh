#!/bin/bash
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
run=$1; shift
while [ $# -ge 3 ]; do bash $D/follow.sh $run $1 $2 $3 > /dev/null & shift 3; done
wait
