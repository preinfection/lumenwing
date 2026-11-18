#!/bin/bash
# Install codesign shim.
set -e
DARLING_PATH=/usr/local/libexec/darling/usr/bin
if [ ! -f "$DARLING_PATH/codesign.darling-orig" ]; then
    cp "$DARLING_PATH/codesign" "$DARLING_PATH/codesign.darling-orig"
fi
cp "$(dirname "$0")/codesign" "$DARLING_PATH/codesign"
chmod +x "$DARLING_PATH/codesign"
