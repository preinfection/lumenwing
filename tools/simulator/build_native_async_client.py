"""Compile a native client of Apple's asynchronous CoreSimulator boot API."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import sys

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--cache',type=Path,required=True,help='Supplied macOS ARM64 dyld shared cache')
parser.add_argument('--output',type=Path,required=True,help='Build directory outside the source tree')
args=parser.parse_args()
SOURCE=Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SOURCE / 'wsl'), '/root/macrun-tools/arm64-deps']
from dyld_cache import Cache

ROOT=args.output.resolve()
ROOT.mkdir(parents=True,exist_ok=True)
SYSTEM = '/usr/lib/libSystem.B.dylib'
FRAMEWORK = '/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator'
SYMBOLS = ['_objc_getClass', '_sel_registerName', '_objc_msgSend', '_objc_retain',
           '_class_getInstanceMethod', '_method_getTypeEncoding', '_printf', '_fflush', '_exit',
           '_getenv', '__NSConcreteGlobalBlock', '_dispatch_get_global_queue',
           '_dispatch_async', '_dispatch_main', '_CFStringCreateWithCString']
with Cache(args.cache) as cache:
    defines = []
    for symbol in SYMBOLS:
        address = next((value for library in [SYSTEM, '/usr/lib/libobjc.A.dylib',
                        '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation']
                        if (value := cache.lookup(library, symbol)) is not None), None)
        assert address is not None, symbol
        defines.append(f'#define N{symbol} {address:#x}ULL\n')

program=Path(__file__).with_name('native_async_boot_client.c').read_text()
app = ROOT / 'NativeAsyncBootClient.app'
binary = app / 'Contents/MacOS/NativeAsyncBootClient'
binary.parent.mkdir(parents=True, exist_ok=True)
(app / 'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable=binary.name,
    CFBundleIdentifier='com.codex.NativeAsyncBootClient', CFBundlePackageType='APPL')))
c = ROOT / 'native-async-boot-client.c'
c.write_text(''.join(defines) + program)
assembly = ROOT / 'stub.S'
assembly.write_text('.text\n.globl _fixture_unused\n_fixture_unused:\n ret\n')
stub = ROOT / 'core-simulator-stub.dylib'
base = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld']
subprocess.run([*base, '-dynamiclib', '-Wl,-install_name,' + FRAMEWORK, str(assembly), '-o', str(stub)],
               capture_output=True, text=True, check=True)
subprocess.run([*base, '-O1', '-fno-stack-protector', '-Wl,-e,_main', '-Wl,-needed_library,' + str(stub),
                str(c), '-o', str(binary)], capture_output=True, text=True, check=True)
binary.chmod(0o555)
manifest = dict(binary=str(binary), sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                c_source=str(c), c_source_sha256=hashlib.sha256(c.read_bytes()).hexdigest(),
                apple_framework_modified=False, original_device_opened=False, native_api_probe_passed=False)
work = ROOT
(work / 'native-async-client-build.json').write_text(json.dumps(manifest, indent=2))
print(json.dumps(manifest), flush=True)
