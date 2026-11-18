#!/bin/bash
# Lists every symbol a Mac app (its executable + bundled frameworks/dylibs) needs
# from macOS libraries that Darling doesn't export, grouped by library.
#   missing-symbols.sh <name>   (app under /root/macrun-apps/<name>/)
D=/usr/local/libexec/darling
CACHE=/root/.macrun-darling-exports.txt
if [ ! -s "$CACHE" ] || [ -n "$REFRESH" ]; then
  find "$D/System/Library/Frameworks" "$D/System/Library/PrivateFrameworks" "$D/usr/lib" -type f 2>/dev/null \
    | while read -r f; do llvm-nm-15 -gU "$f" 2>/dev/null; done | awk 'NF>=3{print $3}' | sort -u > "$CACHE"
fi
app=$(ls -d "/root/macrun-apps/$1/"*.app | head -1)
# symbols the app's own binaries define (bundled frameworks satisfy each other)
own=$(mktemp); need=$(mktemp)
find "$app" -type f \( -perm -u+x -o -name '*.dylib' \) | while read -r f; do
  file -b "$f" 2>/dev/null | grep -q Mach-O || continue
  llvm-nm-15 -gU "$f" 2>/dev/null | awk 'NF>=3{print $3}' >> "$own"
  llvm-nm-15 -m -u "$f" 2>/dev/null | sed -n 's/.*external \([^ ]*\) (from \([^)]*\)).*/\1 \2/p' >> "$need"
done
sort -u -o "$own" "$own"
sort -u "$need" | while read -r sym lib; do
  grep -qxF "$sym" "$CACHE" && continue
  grep -qxF "$sym" "$own" && continue
  echo "$lib $sym"
done | sort | awk '{c[$1]++; s[$1]=s[$1]" "$2} END{for(l in c) printf "%-28s %3d:%s\n", l, c[l], substr(s[l],1,400)}'
rm -f "$own" "$need"
