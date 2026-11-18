#!/bin/bash
# Runs a .app under Darling's xtrace for a limited time to see where it blocks.
#   trace-mac-app.sh <name> [seconds]  -> /tmp/macrun-trace-<name>.log
name="$1"; secs="${2:-40}"
app=$(ls -d "/root/macrun-apps/$name/"*.app 2>/dev/null | head -1)
[ -z "$app" ] && { echo "no .app for $name"; exit 2; }
exe_name=$(/usr/bin/python3 -c "import plistlib,sys;print(plistlib.load(open(sys.argv[1],'rb')).get('CFBundleExecutable',''))" "$app/Contents/Info.plist")
exe="$app/Contents/MacOS/$exe_name"
log="/tmp/macrun-trace-$name.log"
export DISPLAY=:0
# WSLg has no DRI3: Darling's OpenGL window backing renders black unless Mesa uses its software renderer
export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe MESA_LOADER_DRIVER_OVERRIDE=llvmpipe
setsid -w timeout -s KILL "$secs" darling shell xtrace "/Volumes/SystemRoot$exe" < /dev/null > "$log" 2>&1
echo "exit=$?" >> "$log"
wc -l < "$log"
