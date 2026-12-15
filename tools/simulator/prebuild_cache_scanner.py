"""Prepare the source-verified persistent alias scanner without starting a guest."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-directory',type=Path)
    args=parser.parse_args()
    if args.cache_directory is not None:
        if not args.cache_directory.is_absolute():parser.error('Cache directory must be absolute')
        os.environ['LUMENWING_NATIVE_HELPER_CACHE']=str(args.cache_directory)
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'wsl'))
    from arm64_cache_trie import scanner
    native=scanner()
    if native is None:parser.error('Native alias scanner preparation/verification failed')
    print(json.dumps(native._lumenwing_receipt))


if __name__=='__main__':main()
