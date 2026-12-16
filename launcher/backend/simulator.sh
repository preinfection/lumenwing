#!/usr/bin/env bash
# Use the same Apple runtime as the tested notifyd service. No prior roots replaced.
set -euo pipefail
cd "$(dirname "$0")/../.."
tools=/root/macrun-tools
dest="$tools/first-launch-27.2/Library/Developer/CoreSimulator/Profiles/Runtimes"
name="iOS 27.2.simruntime"
[[ -d "$tools/first-launch-27.2/Library/Developer" && ! -e "$dest/$name" ]] || {
  echo 'Check the first-launch packages and existing simulator runtime.' >&2
  exit 1
}
stage=$(mktemp -d "$tools/.lw-ios-XXXXXXXX")
echo "Temporary downloads and staging directory: $stage"
export ROOT="$stage/stage" WORK="$stage/work" BUILD=24B8117
export IPSW="$tools/ipsw-v3.1.741/ipsw" APFS_FUSE="$tools/apfs-fuse/build/apfs-fuse"
trap 'if mountpoint -q "$WORK/mnt"; then umount "$WORK/mnt"; fi' EXIT
bash tools/project/install-ios-runtime.sh
src="$ROOT/Library/Developer/CoreSimulator/Profiles/Runtimes/$name"
python3 - "$src" <<'PY'
import plistlib,sys
from pathlib import Path
runtime=Path(sys.argv[1])/'Contents/Resources/RuntimeRoot'
info=plistlib.loads((runtime/'System/Library/CoreServices/SystemVersion.plist').read_bytes())
if info.get('ProductBuildVersion')!='24B8117' or not (runtime/'usr/sbin/notifyd').is_file():
    raise ValueError('Unexpected iOS runtime')
PY
mkdir -p "$dest"
mv --no-clobber -T "$src" "$dest/$name"
test ! -d "$src"

