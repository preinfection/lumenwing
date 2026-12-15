"""Build the simulator's Indigo input host (indigo_host.c) for the iOS Simulator from Linux with Clang and ld64.lld."""
import argparse
from pathlib import Path
import subprocess
import tempfile

SDK = Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer/Platforms/iPhoneSimulator.platform/Developer/SDKs/iPhoneSimulator.sdk')


def stage_stubs(sdk, staging):
    # The linker may predate the SDK's arm64e.x1 TAPI spelling: give those stubs an arm64 target too.
    for source in (sdk/'usr/lib').rglob('*.tbd'):
        if source.is_file():
            dest = staging/source.relative_to(sdk)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(source.read_text().replace('arm64e.x1-', 'arm64-'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', type=Path, default=SDK)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--clang', default='clang')
    parser.add_argument('--linker', default='ld64.lld-15')
    args = parser.parse_args()
    sdk = args.sdk.resolve(strict=True)
    source = Path(__file__).with_name('indigo_host.c')
    with tempfile.TemporaryDirectory(prefix='lumenwing-indigo-build-') as temporary:
        root = Path(temporary)
        obj = root/'indigo_host.o'
        stage_stubs(sdk, root)
        subprocess.run([args.clang, '-target', 'arm64-apple-ios27.0-simulator', '-isysroot', str(sdk),
                        '-O2', '-Wall', '-Wextra', '-Werror', '-c', str(source), '-o', str(obj)], check=True)
        subprocess.run([args.linker, '-arch', 'arm64', '-platform_version', 'ios-simulator', '27.0', '27.2',
                        '-syslibroot', str(root), '-lSystem', '-adhoc_codesign', str(obj), '-o', str(args.output)], check=True)


if __name__ == '__main__':
    main()
