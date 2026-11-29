#!/bin/bash
# click.py on a run, any args. Usage: ck.sh <run> <click.py args...>
run=$1; shift
python3 /mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn/click.py $run "$@"
