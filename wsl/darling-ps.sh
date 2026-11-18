#!/bin/bash
# Shows what Darling's processes are blocked on (state, kernel wait channel, syscall per thread).
ps -eo pid,stat,wchan:28,cmd | grep -iE "${1:-AppKitTest}|darlingserver|launchd|mldr" | grep -v -E "grep|darling-ps" | cut -c1-150
for p in $(pgrep -f "${1:-AppKitTest}"); do
  echo "== pid $p ($(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | cut -c1-80)) threads: $(ls /proc/$p/task 2>/dev/null | wc -l)"
  for t in $(ls /proc/$p/task 2>/dev/null | head -8); do
    echo "   tid $t wchan=$(cat /proc/$p/task/$t/wchan 2>/dev/null) syscall=$(cut -d' ' -f1 /proc/$p/task/$t/syscall 2>/dev/null) state=$(awk '/State/{print $2}' /proc/$p/task/$t/status 2>/dev/null)"
  done
done
