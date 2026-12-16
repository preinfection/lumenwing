#!/bin/bash
# Download and install the iOS simulator runtime that Xcode 27.2 expects (iOS 27.2, build 24B8117) into the emulated Mac's
# /Library/Developer/CoreSimulator/Profiles/Runtimes, where Xcode finds it as it would on a real Mac. Run inside WSL.
# Files come straight from Apple; nothing of Apple's is stored in this repository.
#
# Needs: python3, curl, openssl, fusermount, the ipsw tool (github.com/blacktop/ipsw) and a built apfs-fuse
# (github.com/sgan81/apfs-fuse). About 9 GB to download, 20 GB installed, plus 17 GB of temporary files that are deleted.
set -euo pipefail
BUILD=${BUILD:-24B8117}
ROOT=${ROOT:-/root/lumenwing-tools/first-launch-27.2}     # the library root holding the first launch files (mkfirstlaunch.sh)
WORK=${WORK:-/root/lumenwing-tools/ios-runtime-work}      # temporary files
IPSW=${IPSW:-ipsw}
APFS_FUSE=${APFS_FUSE:-apfs-fuse}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$WORK"; cd "$WORK"

echo "1/6 Apple's root certificate (to verify gdmf.apple.com)"
curl -fsSL -o AppleRoot.cer https://www.apple.com/appleca/AppleIncRootCertificate.cer
openssl x509 -inform DER -in AppleRoot.cer -out AppleRoot.pem

echo "2/6 Asking Apple for the iOS runtime $BUILD"
read -r URL SIZE KEY SHA1 < <(python3 "$HERE/ios_runtime.py" query "$BUILD" AppleRoot.pem)
echo "    $URL ($SIZE bytes)"

echo "3/6 Downloading (resumes if stopped)"
curl -fL -C - -o runtime.aar "$URL"
[ "$(stat -c %s runtime.aar)" = "$SIZE" ] || { echo "size differs from Apple's $SIZE"; exit 1; }
if [ -n "$SHA1" ]; then
  got=$(openssl dgst -sha1 -binary runtime.aar | base64)
  [ "$got" = "$SHA1" ] || { echo "SHA-1 differs from Apple's ($got vs $SHA1)"; exit 1; }
fi

echo "4/6 Decrypting and unpacking the disk image"
"$IPSW" fw aea -b "$KEY" -o "$WORK" runtime.aar
decrypted=$(ls -S "$WORK" | grep -v -E '\.(aar|cer|pem|dmg)$' | head -1)
python3 "$HERE/ios_runtime.py" unpack "$WORK/$decrypted" runtime.dmg
rm -f "$WORK/$decrypted"

echo "5/6 Copying iOS 27.2.simruntime into $ROOT"
unmount_tool=$(command -v fusermount3 || command -v fusermount) || {
  echo "Install fuse3 before mounting the simulator image." >&2
  exit 1
}
mkdir -p mnt; "$unmount_tool" -u mnt 2>/dev/null || true
"$APFS_FUSE" -o ro runtime.dmg mnt
target="$ROOT/Library/Developer/CoreSimulator/Profiles/Runtimes"; mkdir -p "$target"
cp -a "mnt/root/Library/Developer/CoreSimulator/Profiles/Runtimes/"*.simruntime "$target/"
"$unmount_tool" -u mnt

echo "6/6 Checking"
grep -A1 ProductBuildVersion "$target/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/System/Library/CoreServices/SystemVersion.plist" | tail -1
echo "Installed. Remove $WORK to free about 17 GB (keep runtime.aar if you may reinstall)."
