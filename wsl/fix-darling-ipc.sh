#!/bin/bash
# Lets Mac apps' OpenGL frames reach WSLg's X server: Darling's startup put the
# Mac environment in a private SysV IPC namespace, so X11 MIT-SHM (used by Mesa's
# software renderer to present frames) fails and windows stay black. Keep the
# private UTS namespace, share IPC with Linux, rebuild and install `darling`.
set -e
SRC=/root/darling/src/startup/darling.c
cp -n "$SRC" "$SRC.orig" || true
sed -i 's/unshare(CLONE_NEWUTS | CLONE_NEWIPC)/unshare(CLONE_NEWUTS) \/* macrun: share IPC so X11 MIT-SHM works *\//' "$SRC"
grep -n 'unshare(CLONE_NEWUTS' "$SRC"
cd /root/darling/build
target=$(grep -oE '^build [^:]*src/startup/darling(\.[a-z]+)?:' build.ninja | head -1 | sed -e 's/^build //' -e 's/:$//')
echo "target: $target"
ninja -j4 "$target" 2>&1 | tail -2
installed=$(command -v darling)
cp "$installed" "$installed.bak-macrun" 2>/dev/null || true
install -m "$(stat -c %a "$installed")" "$target" "$installed"
ls -la "$installed"
