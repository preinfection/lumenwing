#!/bin/bash
# Puts a Mac app into Darling's environment with symlinks intact.
#   install-mac-app.sh <name> <archive (.zip/.dmg) or .app dir, as a Linux path>
# -> /root/macrun-apps/<name>/<App>.app
set -e
name="$1"; src="$2"
dest="/root/macrun-apps/$name"
rm -rf "$dest"; mkdir -p "$dest"
case "$src" in
  *.zip) command -v unzip >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q unzip >/dev/null; unzip -q "$src" -d "$dest" ;;
  *.dmg) command -v 7z >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q p7zip-full >/dev/null; 7z x -y -o"$dest/dmg" "$src" >/dev/null || true
         app=$(find "$dest/dmg" -maxdepth 3 -name '*.app' -type d | head -1); mv "$app" "$dest/"; rm -rf "$dest/dmg" ;;
  *.app) cp -a "$src" "$dest/" ;;
esac
# drop macOS metadata folders some zips carry
rm -rf "$dest/__MACOSX"
chmod -R u+rwX "$dest"
find "$dest" -maxdepth 1 -name '*.app'
echo "symlinks kept: $(find "$dest" -type l | wc -l)"
