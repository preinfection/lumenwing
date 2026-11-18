import argparse
import sys

def parse_args():
    parser = argparse.ArgumentParser(description="xcodebuild wrapper")
    parser.add_argument("-project", help="Path to .xcodeproj")
    parser.add_argument("-scheme", help="Build scheme")
    parser.add_argument("-configuration", help="Build configuration")
    parser.add_argument("-destination", action='append', help="Build destination")
    return parser.parse_known_args()

if __name__ == "__main__":
    args, unknown = parse_args()
    print(f"Wrapper parsed: {args}")
    print(f"Unknown args: {unknown}")
