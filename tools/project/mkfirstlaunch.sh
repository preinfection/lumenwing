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
# simdiskimaged's launchd job. Not found in any package or image available here; real CoreSimulator names /Library/LaunchDaemons for it and
# looks the daemon up by its Mach name. RECONSTRUCTED in the standard launchd plist format: label = Mach name, program = the real binary in
# CoreSimulator.framework/Resources/bin.
mkdir -p $R/Library/LaunchDaemons
python3 - $R/Library/LaunchDaemons/com.apple.CoreSimulator.simdiskimaged.plist <<'P'
import plistlib,sys
plistlib.dump({'Label':'com.apple.CoreSimulator.simdiskimaged',
 'ProgramArguments':['/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Resources/bin/simdiskimaged'],
 'MachServices':{'com.apple.CoreSimulator.simdiskimaged':True},'RunAtLoad':False},open(sys.argv[1],'wb'))
P
ls -la $R/Library/LaunchDaemons
