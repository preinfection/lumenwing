#!/bin/bash
echo "Installing xcodebuild wrapper..."
# Backup original
mv /usr/bin/xcodebuild /usr/bin/xcodebuild.darling-orig
# Symlink our wrapper
ln -s /path/to/repo/wsl/xcodebuild_wrapper/cli.py /usr/bin/xcodebuild
echo "Installed."
