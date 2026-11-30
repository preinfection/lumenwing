#!/bin/bash
# Real memory of emulator processes (PSS / private dirty), plus totals.
free -m | head -3
for p in $(pgrep -f "wsl/arm64-experiment.py"); do
  echo "$p $(grep -E '^(Rss|Pss|Private_Dirty|Swap):' /proc/$p/smaps_rollup | tr -s ' ' | tr '\n' ' ')"
done
