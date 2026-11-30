#!/bin/bash
# Stop a project run's Xcode with SIGTERM and wait for its trace.json. Usage: stoprun.sh <run dir>
pkill -f "probe-quartzcore-metal.py --scout"
p=$(pgrep -f "wsl/arm64-experiment.py /root/macrun-apps" | head -1); echo "pid $p"
[ -n "$p" ] && kill -TERM $p
for i in $(seq 1 120); do [ -s $1/trace.json ] && break; sleep 2; done
ls -la $1/trace.json 2>&1
