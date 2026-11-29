#!/bin/bash
# Runs every tests/arm64*.py once per emulator library; records exit code + last line. Usage: suite.sh <label> <LIBUNICORN_PATH>
label=$1; lib=$2
cd /mnt/c/Users/ekfb2/projects/macrun
export PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 LIBUNICORN_PATH=$lib LUMENWING_FAST_MEMORY=${FAST:-0}
out=/root/macrun-prof/suite-$label; mkdir -p $out; : > $out/summary.tsv
for t in ${LIST:-tests/arm64*.py}; do
  n=$(basename $t .py); s=$(date +%s.%N)
  timeout -s KILL ${T:-300} python3 -u $t > $out/$n.log 2>&1; rc=$?
  e=$(date +%s.%N)
  printf "%s\t%s\t%.1f\t%s\n" "$n" "$rc" "$(echo "$e - $s" | bc)" "$(grep -E 'Ran |^OK|FAILED|Error|ok$' $out/$n.log | tail -1 | tr '\t' ' ' | cut -c1-120)" >> $out/summary.tsv
done
echo done $label $(wc -l < $out/summary.tsv)
