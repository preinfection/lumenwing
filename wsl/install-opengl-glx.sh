#!/bin/bash
# Builds Darling's OpenGL.framework from the GLX port and installs it.
set -e
SRC=/root/darling/src/frameworks/OpenGL/OpenGL.c
cp -n "$SRC" "$SRC.orig" || true
cp /mnt/c/Users/ekfb2/projects/macrun/wsl/darling-OpenGL-glx.c "$SRC"
cd /root/darling/build
targets=$(grep -oE '^build [^:]*OpenGL\.framework/Versions/A/OpenGL[^:]*' build.ninja | sed 's/^build //' | head -3)
[ -z "$targets" ] && targets=$(grep -oE '^build [^ :]*/OpenGL(_[a-z0-9]+)?(\.dylib)?:' build.ninja | sed -e 's/^build //' -e 's/:$//' | head -3)
echo "targets: $targets"
for t in $targets; do rm -f "$t"; done
ninja -j4 $targets 2>&1 | grep -E "error|warning: implicit|Linking|FAILED" | head -15
dest=/usr/local/libexec/darling/System/Library/Frameworks/OpenGL.framework/Versions/A/OpenGL
built=$(echo "$targets" | grep 'Versions/A/OpenGL$' | head -1)
[ -z "$built" ] && built=$(echo "$targets" | head -1)
cp "$dest" "$dest.bak-macrun" 2>/dev/null || true
cp "$built" "$dest"
echo "installed $built -> $dest"
llvm-nm-15 -u "$dest" | grep -cE '_glX' | sed 's/^/glX imports: /'
llvm-nm-15 -u "$dest" | grep -cE '_egl' | sed 's/^/egl imports: /'
