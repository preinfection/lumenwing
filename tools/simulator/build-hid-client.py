"""Build the owned Apple-framework HID helper from Linux with Clang and ld64.lld."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def stage_stubs(sdk, staging):
    # LLVM's Mach-O linker may predate the SDK's arm64e.x1 TAPI target. Give
    # those declarations an arm64 target for linking. The runtime loads each
    # stub's original Apple install name from the Mac cache.
    for source in (sdk/'usr/lib').rglob('*.tbd'):
        if not source.is_file():
            continue
        dest = staging/source.relative_to(sdk)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Eliminate the unknown spelling everywhere, supplying an arm64
        # target alongside the existing arm64e target in the link metadata.
        dest.write_text(source.read_text().replace('arm64e.x1-', 'arm64-'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--clang', default='clang')
    parser.add_argument('--linker', default='ld64.lld-15')
    args = parser.parse_args()
    sdk = args.sdk.resolve(strict=True)
    source = Path(__file__).with_name('hid_client.m')
    with tempfile.TemporaryDirectory(prefix='macrun-hid-build-') as temporary:
        root = Path(temporary)
        obj = root/'hid.o'
        stage_stubs(sdk, root)
        subprocess.run([args.clang, '-target', 'arm64-apple-macos15.0', '-isysroot', str(sdk),
                        '-O2', '-Wall', '-Wextra', '-Werror', '-fblocks', '-DOS_OBJECT_USE_OBJC=0',
                        '-c', str(source), '-o', str(obj)], check=True)
        subprocess.run([args.linker, '-arch', 'arm64', '-platform_version', 'macos', '15.0', '27.2',
                        '-syslibroot', str(root), '-lSystem', '-lobjc',
                        str(obj), '-o', str(args.output)], check=True)


if __name__ == '__main__':
    main()
