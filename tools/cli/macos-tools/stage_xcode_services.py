"""Stage local Xcode testing and shell tools from a mounted macOS system volume.

Run in WSL with an empty output directory. Pass that directory to xcode-live.ps1
as -ExtraLibraryRoot together with -SystemServices. No remote daemon is installed.
"""
import argparse
import plistlib
import shutil
from pathlib import Path


AGENT = "System/Library/LaunchAgents/com.apple.testmanagerd.plist"
TOOLS = ("usr/libexec/testmanagerd", "bin/sh", "bin/bash", "bin/zsh",
         "usr/bin/env", "usr/bin/arch", "usr/bin/touch")


def stage(source, output):
    source = source.resolve(strict=True)
    agent = plistlib.loads((source / AGENT).read_bytes())
    if agent.get("Program") != "/usr/libexec/testmanagerd" or not {
        "com.apple.testmanagerd.control", "com.apple.testmanagerd"
    }.issubset(agent.get("MachServices", {})):
        raise ValueError("Expected the macOS login agent serving local XCTest sessions")
    paths = {}
    for name in (AGENT, *TOOLS):
        path = (source / name).resolve(strict=True)
        if not path.is_relative_to(source) or not path.is_file():
            raise ValueError(f"Expected a file on the source volume at {name}")
        paths[name] = path
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Use a new staging directory to preserve existing guest tools")
    for name, path in paths.items():
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        dest.chmod(0o644 if name == AGENT else 0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.source, args.output)
