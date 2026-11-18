#!/bin/bash
# Lists which Apple frameworks Darling provides (and how big each binary is).
#   fw-check.sh [Name ...]
F=/usr/local/libexec/darling/System/Library/Frameworks
names="$*"
[ -z "$names" ] && names="AppKit Foundation CoreGraphics QuartzCore Carbon JavaScriptCore Combine SwiftUI CoreDisplay AppIntents"
for x in $names; do
  if [ -d "$F/$x.framework" ]; then
    b=$(find -L "$F/$x.framework" -maxdepth 3 -type f -name "$x" 2>/dev/null | head -1)
    printf "%-16s %s bytes\n" "$x" "$(stat -L -c %s "$b" 2>/dev/null)"
  else
    printf "%-16s missing\n" "$x"
  fi
done
