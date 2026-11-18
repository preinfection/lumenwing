#!/bin/bash
# Adds the corecrypto functions Darling implements but doesn't export to its
# export list, rebuilds only libcorecrypto, and installs it into the prefix.
set -e
EXP=/root/darling/src/external/corecrypto/scripts/exported-symbols.exp
LIB_INSTALLED=/usr/local/libexec/darling/usr/lib/system/libcorecrypto.dylib
[ -f /tmp/hidden-cc.txt ] || bash /root/find-hidden-exports.sh >/dev/null
cp -n "$EXP" "$EXP.orig" || true
added=0
while read -r s; do
  [ -z "$s" ] && continue
  grep -qx "$s" "$EXP" || { echo "$s" >> "$EXP"; added=$((added+1)); }
done < /tmp/hidden-cc.txt
echo "added $added symbols to the export list"
cd /root/darling/build
target=$(grep -oE '^build [^:]*libcorecrypto\.dylib' build.ninja | head -1 | sed 's/^build //')
echo "target: $target"
rm -f "$target"   # the export list is not a tracked input: force the relink
ninja -j4 "$target" 2>&1 | tail -3
cp "$LIB_INSTALLED" "$LIB_INSTALLED.bak-macrun" 2>/dev/null || true
cp "$target" "$LIB_INSTALLED"
echo "exported now: $(llvm-nm-15 -gU "$LIB_INSTALLED" | grep -c ' T ')"
llvm-nm-15 -gU "$LIB_INSTALLED" | grep -E '_ccdh_ccn_size|_cchkdf_expand' || true
