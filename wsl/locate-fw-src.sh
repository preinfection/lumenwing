#!/bin/bash
# Prints where Darling builds each named framework from (its CMake target source dir).
cd /root/darling/src
for fw in "$@"; do
  cm=$(grep -rlE "add_framework\($fw\b|add_darling_library\($fw\b|add_framework\($fw$" --include=CMakeLists.txt . 2>/dev/null | grep -v dev-stubs | head -1)
  echo "$fw: ${cm:-not found}"
  [ -n "$cm" ] && ls "$(dirname "$cm")" | head -12 | sed 's/^/     /'
done
