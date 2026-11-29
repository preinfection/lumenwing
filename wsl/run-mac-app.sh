#!/bin/bash
# Runs a .app (already copied under /root/macrun-apps/<name>/) inside Darling
# with WSLg's X server, for a limited time, logging everything.
#   run-mac-app.sh <name> [seconds]   -> log in /tmp/macrun-<name>.log
name="$1"; secs="${2:-90}"
if [[ ! "$name" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ || ! "$secs" =~ ^[0-9]+$ ]]; then
  echo "usage: run-mac-app.sh <installed-app-name> [seconds]" >&2
  exit 2
fi
app=$(ls -d "/root/macrun-apps/$name/"*.app 2>/dev/null | head -1)
if [ -z "$app" ]; then echo "no .app under /root/macrun-apps/$name"; exit 2; fi
exe_name=$(/usr/bin/python3 -c "import plistlib,sys;print(plistlib.load(open(sys.argv[1],'rb')).get('CFBundleExecutable',''))" "$app/Contents/Info.plist" 2>/dev/null)
[ -z "$exe_name" ] && exe_name=$(ls "$app/Contents/MacOS" | head -1)
exe="$app/Contents/MacOS/$exe_name"
log="/tmp/macrun-$name.log"
echo "app: $app" > "$log"
echo "exe: $exe" >> "$log"
export DISPLAY=:0
# WSLg has no DRI3: Darling's OpenGL window backing renders black unless Mesa uses its software renderer
export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe MESA_LOADER_DRIVER_OVERRIDE=llvmpipe
# darling shell doesn't pass the Linux environment on: forward macrun's own
# switches (LUMENWING_*, e.g. LUMENWING_AX_TRUSTED, LUMENWING_STATUS_OPEN_MENU) explicitly
# CFLOG_FORCE_STDERR: keep NSLog/CFLog output in the log after launch (CF
# otherwise switches it away from stderr, hiding exceptions AppKit catches)
fwd=(env CFLOG_FORCE_STDERR=1)
while IFS='=' read -r k v; do fwd+=("$k=$v"); done < <(env | grep '^LUMENWING_')
# LUMENWING_CRASHLOG=1: inject wsl/crashlog (signal + backtrace report on a crash)
[ -n "$LUMENWING_CRASHLOG" ] && [ -f /root/macrun-tools/crashlog.dylib ] && \
  fwd+=("DYLD_INSERT_LIBRARIES=/Volumes/SystemRoot/root/macrun-tools/crashlog.dylib")
# setsid + no stdin: without a terminal Darling would be frozen by job control (SIGTTOU)
if [ "$secs" = "0" ]; then  # real launch from macrun: no time limit
  setsid -w darling shell "${fwd[@]}" "/Volumes/SystemRoot$exe" < /dev/null >> "$log" 2>&1
else
  setsid -w timeout -s KILL "$secs" darling shell "${fwd[@]}" "/Volumes/SystemRoot$exe" < /dev/null >> "$log" 2>&1
fi
result=$?
echo "exit=$result" >> "$log"
exit "$result"
