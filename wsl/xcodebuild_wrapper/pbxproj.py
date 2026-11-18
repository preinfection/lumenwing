import plistlib
import os

def parse_pbxproj(path):
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        # Note: pbxproj is often a text-based plist, not binary.
        # plistlib might need special handling if it's the old OpenStep format
        # but often it works if it's standard or XML.
        # For full support, a custom parser is often needed for the old OpenStep format.
        # Let's try standard loading first.
        try:
            return plistlib.load(f)
        except Exception as e:
            print(f"Error parsing pbxproj: {e}")
            return None
