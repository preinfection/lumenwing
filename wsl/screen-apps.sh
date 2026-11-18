#!/bin/bash
# Installs every .zip/.dmg in a folder into Darling and reports how many symbols
# each app needs that Darling lacks (libSystem entries are reported separately:
# the checker can't see libSystem's re-exports, so those are mostly false alarms).
#   screen-apps.sh <linux folder>   -> /tmp/screen-apps.txt (sorted, fewest missing first)
dir="$1"; out=/tmp/screen-apps.txt; : > "$out"
for f in "$dir"/*.zip "$dir"/*.dmg; do
  [ -f "$f" ] || continue
  name=$(basename "$f"); name="${name%.*}"
  bash /root/install-mac-app.sh "$name" "$f" >/dev/null 2>&1 || { echo "999 999 $name (install failed)" >> "$out"; continue; }
  app=$(ls -d "/root/macrun-apps/$name/"*.app 2>/dev/null | head -1)
  [ -z "$app" ] && { echo "999 999 $name (no .app)" >> "$out"; continue; }
  exe="$app/Contents/MacOS/$(/usr/bin/python3 -c "import plistlib,sys;print(plistlib.load(open(sys.argv[1],'rb')).get('CFBundleExecutable',''))" "$app/Contents/Info.plist" 2>/dev/null)"
  archs=$(file -b "$exe" 2>/dev/null | grep -oE 'x86_64|arm64' | sort -u | tr '\n' '+')
  report=$(bash /root/missing-symbols.sh "$name" 2>/dev/null)
  sys=$(echo "$report" | awk '$1=="libSystem"{print $2+0}')
  real=$(echo "$report" | awk '$1!="libSystem" && NF{s+=$2+0} END{print s+0}')
  libs=$(echo "$report" | awk '$1!="libSystem" && NF{printf "%s(%d) ", $1, $2+0}')
  echo "${real:-0} ${sys:-0} $name [$archs] $libs" >> "$out"
done
sort -n "$out" -o "$out"
cat "$out"
