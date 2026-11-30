#!/bin/bash
# Run Xcode through setup with watch points on CoreSimulator's _loadValidCoreSimulatorService block, then show what was hit.
# Usage: simwatch.sh <label> [extra env...]
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
label=$1; shift
bash $D/project-run.sh $label LUMENWING_PROJECT_EXTRA_ROOT=/root/macrun-tools/first-launch-27.2 LUMENWING_PROJECT_WATCH=1 LUMENWING_SPAWN_CHILDREN=1 LUMENWING_CYTHON_DIR= \
  LUMENWING_LAUNCH_SERVICES=com.apple.lsd.mapdb,com.apple.lsd.modifydb,com.apple.CoreSimulator.CoreSimulatorService,com.apple.CoreSimulator.simdiskimaged LUMENWING_LAUNCHD_LOG=/root/macrun-prof/launchd-$label.jsonl "$@" &
bash $D/waitready.sh $label
run=$(head -1 /root/macrun-prof/project-$label.txt)
pt() { printf '["CoreSimulator+%s", "%s"]' $1 "$2"; }
echo "[$(pt 0x306b0 'BEGIN loadValid block entry STACK'),$(pt 0x30764 'after bundleVersionAtPlistPath x0=version'),$(pt 0x30780 'after compare x0=equal'),$(pt 0x30784 'xpc_init_services'),$(pt 0x3078c 'after bundleVersionCorrespondingToService x0'),$(pt 0x307c4 'NSLog mismatch'),$(pt 0x30880 'xpc_add_bundle'),$(pt 0x30984 'error path A'),$(pt 0x30a2c 'path B'),$(pt 0x30958 'usleep poll')]" > $run/watch-at.json
cat $run/watch-at.json
bash $D/setupclicks.sh $label > /dev/null 2>&1
sleep 90
grep -a -E "watching|^.{9}at 0x" $run/guest-watch.txt | cut -c1-300 | head -60
echo "run $run"
