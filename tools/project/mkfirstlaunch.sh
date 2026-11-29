#!/bin/bash
# Root with the four first-launch packages installed at their package install locations (what clicking Install does), plus the
# license-accepted record. Usage: mkfirstlaunch.sh
D=/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/dyn
P=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Resources/Packages
R=/root/macrun-tools/first-launch-27.2
rm -rf $R; mkdir -p $R
python3 $D/pkgextract.py $P/CoreTypes.pkg $R /
python3 $D/pkgextract.py $P/MobileDevice.pkg $R Library/Apple
python3 $D/pkgextract.py $P/MobileDeviceDevelopment.pkg $R Library/Apple
python3 $D/pkgextract.py $P/XcodeSystemResources.pkg $R /
cp -a /root/macrun-tools/license-root/Library/Preferences $R/Library/
find $R -maxdepth 4 | head -30; du -sh $R
