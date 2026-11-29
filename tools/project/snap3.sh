#!/bin/bash
# Wait for followers of contexts to catch up, then snap PNGs. Usage: snap3.sh <run> <tag> <ctx>...
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
run=$1; tag=$2; shift 2
for c in "$@"; do bash $D/waitfollow.sh $run $c $tag-c$c.png 2>&1 | tail -1; done
