# After dl_win.ps1: join parts -> system.dmg.aea (deleting each part as it is appended), decrypt with ipsw under a 3 GB memory cap,
# mount the APFS volume read-only with apfs-fuse, copy the signing tools out to E:, unmount. Log: /mnt/e/lumenwing-macos-27.2/after.log
set -u; O=/mnt/e/lumenwing-macos-27.2; cd $O; exec >> $O/after.log 2>&1
I=/root/macrun-tools/ipsw-v3.1.741/ipsw; F=/root/macrun-tools/apfs-fuse/build/apfs-fuse
if [ ! -f system.dmg.aea ]; then
  : > system.dmg.aea.tmp
  for p in parts/p??; do cat $p >> system.dmg.aea.tmp && rm $p || { echo JOIN FAILED $p; exit 1; }; done
  mv system.dmg.aea.tmp system.dmg.aea; rmdir parts 2>/dev/null
fi
ls -la system.dmg.aea; head -c 4 system.dmg.aea | xxd | head -1
$I fw aea --info system.dmg.aea | head -20
if [ ! -f system.dmg ]; then
  echo "== decrypt $(date)"
  mkdir -p $O/dec; systemd-run --scope -q -p MemoryMax=3G -p MemorySwapMax=0 $I fw aea system.dmg.aea -o $O/dec || { echo DECRYPT FAILED; exit 1; }
  ls -la dec; f=$(ls -S dec/* | head -1); mv "$f" system.dmg && rm -rf dec && rm -f system.dmg.aea
fi
echo "== mount $(date)"; M=/root/macos-sys-mnt; mkdir -p $M; umount $M 2>/dev/null
$F -o allow_other system.dmg $M || $F system.dmg $M || { echo MOUNT FAILED; exit 1; }
ls $M; R=$M; [ -d $M/root ] && R=$M/root
mkdir -p tools; for t in usr/bin/codesign usr/bin/codesign_allocate usr/bin/derq bin/sh bin/bash bin/zsh usr/bin/csreq; do
  [ -e $R/$t ] && { mkdir -p tools/$(dirname $t); cp -L $R/$t tools/$t; file tools/$t; }; done
umount $M; echo "== DONE $(date)"; du -sh tools
