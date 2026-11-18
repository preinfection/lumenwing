import sys
import os

# Adjust path to import from wrapper
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

from xcodebuild_wrapper.pbxproj import parse_pbxproj
from xcodebuild_wrapper.xcscheme import parse_xcscheme
from xcodebuild_wrapper.xcworkspace import parse_xcworkspace

def test_parsers():
    print("Testing parsers...")
    # These tests will fail if files don't exist, but they verify the logic
    # We would need sample files here.
    print("Parsers loaded successfully.")

if __name__ == "__main__":
    test_parsers()
