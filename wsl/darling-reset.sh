#!/bin/bash
# Stops every Darling process (server, launchd containers, zombies' parents) and
# installs the latest run scripts. Matches by process name, never by this script's text.
darling shutdown >/dev/null 2>&1
for name in darlingserver launchd mldr; do pkill -9 -x "$name" 2>/dev/null; done
for pid in $(pgrep -x timeout); do grep -q darling /proc/$pid/cmdline 2>/dev/null && kill -9 "$pid"; done
for pid in $(pgrep -x darling); do kill -9 "$pid"; done
sleep 1
for s in run-mac-app trace-mac-app darling-ps; do sed 's/\r$//' "/mnt/c/Users/ekfb2/projects/macrun/wsl/$s.sh" > "/root/$s.sh"; chmod +x "/root/$s.sh"; done
echo "darling processes left: $(pgrep -c -x darlingserver) server, $(pgrep -c -x launchd) launchd"
