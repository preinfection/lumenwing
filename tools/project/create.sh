#!/bin/bash
# Click Create on the save panel (window $2), wait, then show the new project's files and any leftover template placeholders.
# Usage: create.sh <label> <save panel window>
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
run=$(head -1 /root/macrun-prof/project-$1.txt)
python3 $D/click.py $run click $2 820 416
bash $D/watchrun.sh $run 60 | tail -3
p=$run/home/private/var/root/Documents/HelloWorld
find $p -type f | sed "s#$p/##" | sort
echo "--- placeholders left:"; grep -r -o "___[A-Za-z:]*___" $p | sort | uniq -c
echo "--- HelloWorldApp.swift:"; cat $p/HelloWorld/HelloWorldApp.swift 2>/dev/null | head -12
ls $run/live
