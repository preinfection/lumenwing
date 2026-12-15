"""Check the optional native lossless graphics codec without starting an app."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'wsl'))
from arm64_zstd import Zstandard


def validate_library(path):
    path=Path(path).resolve(strict=True)
    if not path.is_file():raise ValueError('Zstandard library must be a regular file')
    codec=Zstandard(path);data=bytes(range(256))*256
    if codec.decompress(codec.compress(data),len(data))!=data:raise ValueError('Native Zstandard roundtrip differs')
    return dict(zstd_library=str(path),zstd_library_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        zstd_codec_source_sha256=hashlib.sha256((Path(__file__).resolve().parents[2]/'wsl/arm64_zstd.py').read_bytes()).hexdigest(),
        lossless_codec_roundtrip_bytes=len(data))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('library',type=Path);args=parser.parse_args()
    try:receipt=validate_library(args.library)
    except (OSError,AttributeError,ValueError) as error:parser.error(str(error))
    print(json.dumps(receipt))
