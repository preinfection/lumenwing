#!/bin/bash
# guest-watch between two times matching the regex in pat.txt (avoids shell quoting). Usage: gwp.sh <run> <from> <to> [max]
P=$(cat /mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn/pat.txt)
cd $1; awk -v a="$2" -v b="$3" '$1>=a && $1<=b' guest-watch.txt | grep -a -E "$P" | cut -c1-${W:-300} | head -${4:-40}
