#!/bin/bash
# Adds macrun's missing-macOS-function implementations (wsl/darling-additions)
# to the Darling source tree, rebuilds only the affected libraries and installs
# them. Safe to re-run: every patch is idempotent and each touched source file
# and installed library is backed up once (*.macrun-orig / *.bak-macrun).
#
#   apply-darling-additions.sh [--no-build] [component ...]
#   components: AE AppKit CarbonCore CoreGraphics QuartzCore CoreFoundation HIToolbox
#               HIServices
#               ServiceManagement Foundation CFNetwork xar corecrypto CloudKit
#               CoreVideo CoreThemeDefinition
#               (default: all existing Darling source additions)
#   gap:<component> builds a standalone experimental gap library in the staging
#   directory; it never replaces an installed Darling framework.
set -e
SRC="${LUMENWING_DARLING_SRC:-/root/darling/src}"
BUILD="${LUMENWING_DARLING_BUILD:-/root/darling/build}"
INST="${LUMENWING_DARLING_INST:-/usr/local/libexec/darling}"
ADD="${LUMENWING_DARLING_ADD:-/root/macrun-darling-additions}"
WIN="${LUMENWING_DARLING_WIN:-/mnt/c/Users/ekfb2/projects/macrun/wsl/darling-additions}"
GAP_STUBS="${LUMENWING_GAP_STUBS:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/gap-stubs}"

NOBUILD=
MANIFEST_ONLY=
while [[ "$1" == --* ]]; do
  case "$1" in
    --no-build) NOBUILD=1; shift ;;
    --manifest-only) MANIFEST_ONLY=1; NOBUILD=1; shift ;;
    *) break ;;
  esac
done
COMPONENTS=("$@")
[ ${#COMPONENTS[@]} -eq 0 ] && COMPONENTS=(AE libcompression libtrace AppKit Onyx2D CarbonCore CoreGraphics QuartzCore CoreFoundation HIToolbox HIServices ServiceManagement Foundation CFNetwork xar corecrypto CloudKit CoreVideo CoreThemeDefinition)

# fresh LF copy of the additions
rm -rf "$ADD"; mkdir -p "$ADD"
(cd "$WIN" && find . -type f) | while read -r f; do
  mkdir -p "$ADD/$(dirname "$f")"; sed 's/\r$//' "$WIN/$f" > "$ADD/$f"
done

emit_manifest() {
  python3 - "$ADD" "$INST" "$WIN" "${COMPONENTS[@]}" <<'PY'
import json, os, re, sys, time
from pathlib import Path

add_dir = Path(sys.argv[1])
inst_dir = Path(sys.argv[2])
win_dir = Path(sys.argv[3])
components = sys.argv[4:]

TARGETS = {
    'AE': ('src/frameworks/CoreServices/src/AE/AE', None, '/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/AE.framework/Versions/A/AE'),
    'libcompression': ('src/libcompression/libcompression.dylib', 'usr/lib/libcompression.dylib', '/usr/lib/libcompression.dylib'),
    'libtrace': ('src/external/libtrace/libsystem_trace.dylib', 'usr/lib/system/libsystem_trace.dylib', '/usr/lib/system/libsystem_trace.dylib'),
    'AppKit': ('src/external/cocotron/AppKit/AppKit', None, '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'),
    'Onyx2D': ('src/external/cocotron/Onyx2D/Onyx2D', None, '/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics'),
    'CarbonCore': ('src/frameworks/CoreServices/src/CarbonCore/CarbonCore', None, '/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/CarbonCore.framework/Versions/A/CarbonCore'),
    'CoreGraphics': ('src/external/cocotron/CoreGraphics/CoreGraphics', None, '/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics'),
    'QuartzCore': ('src/external/cocotron/QuartzCore/QuartzCore', None, '/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore'),
    'CoreFoundation': ('src/external/corefoundation/CoreFoundation', None, '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation'),
    'HIToolbox': ('src/frameworks/Carbon/HIToolbox/HIToolbox', None, '/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/HIToolbox'),
    'HIServices': ('src/frameworks/ApplicationServices/HIServices/HIServices', None, '/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/HIServices.framework/Versions/A/HIServices'),
    'ServiceManagement': ('src/frameworks/ServiceManagement/ServiceManagement', None, '/System/Library/Frameworks/ServiceManagement.framework/Versions/A/ServiceManagement'),
    'Foundation': ('src/external/foundation/Foundation', None, '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation'),
    'CFNetwork': ('src/external/cfnetwork/src/CFNetwork', None, '/System/Library/Frameworks/CFNetwork.framework/Versions/A/CFNetwork'),
    'xar': ('src/external/xar/libxar.1.dylib', None, '/usr/lib/libxar.1.dylib'),
    'corecrypto': ('src/external/corecrypto/libcorecrypto.dylib', None, '/usr/lib/system/libcorecrypto.dylib'),
    'CloudKit': ('src/frameworks/CloudKit/CloudKit', None, '/System/Library/Frameworks/CloudKit.framework/Versions/A/CloudKit'),
    'CoreVideo': ('src/frameworks/CoreVideo/CoreVideo', None, '/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo'),
    'CoreThemeDefinition': ('src/frameworks/CoreThemeDefinition/CoreThemeDefinition', 'System/Library/PrivateFrameworks/CoreThemeDefinition.framework/Versions/A/CoreThemeDefinition', '/System/Library/PrivateFrameworks/CoreThemeDefinition.framework/Versions/A/CoreThemeDefinition'),
}

C_FUNC_RE = re.compile(r'^(?:extern\s+(?:"C"\s+)?)?(?:[A-Za-z_][A-Za-z0-9_\s\*]*?\s+)\*?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{', re.M)
OBJC_IMPL_RE = re.compile(r'^@implementation\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([A-Za-z_][A-Za-z0-9_]*)\))?', re.M)
CONST_RE = re.compile(r'^(?:const\s+)?(?:NSString|CFStringRef|CATransform3D)[A-Za-z0-9_\s\*]*\b([A-Za-z_][A-Za-z0-9_]*)\s*=', re.M)
SKIP_NAMES = {'if', 'while', 'for', 'switch', 'sizeof', 'return', 'static'}


def find_installed(name, explicit_rel):
    if explicit_rel:
        cand = inst_dir / explicit_rel
        return str(cand) if cand.is_file() else None
    if not inst_dir.is_dir():
        return None
    for root, dirs, files in os.walk(inst_dir):
        if '/Headers' in root:
            continue
        if name in files:
            cand = Path(root) / name
            if cand.is_file():
                return str(cand)
    return None


stubs = []
for comp in components:
    comp_dir = add_dir / comp
    files = sorted(str(p.relative_to(add_dir)).replace('\\', '/') for p in comp_dir.rglob('*') if p.is_file()) if comp_dir.is_dir() else []
    syms = set()
    for rel in files:
        p = add_dir / rel
        if p.suffix not in ('.c', '.cpp', '.m', '.mm'):
            continue
        text = p.read_text(encoding='utf-8', errors='replace')
        for m in C_FUNC_RE.finditer(text):
            line_start = text.rfind('\n', 0, m.start()) + 1
            prefix = text[line_start:m.start()]
            fn = m.group(1)
            if fn not in SKIP_NAMES and 'static ' not in prefix:
                syms.add('_' + fn)
        for m in OBJC_IMPL_RE.finditer(text):
            cls, cat = m.group(1), m.group(2)
            if not cat:
                syms.add(f'_OBJC_CLASS_$_{cls}')
                syms.add(f'_OBJC_METACLASS_$_{cls}')
        for m in CONST_RE.finditer(text):
            line_start = text.rfind('\n', 0, m.start()) + 1
            if 'static ' not in text[line_start:m.start()]:
                syms.add('_' + m.group(1))
    build_out, explicit_rel, macos_name = TARGETS.get(comp, ('', None, ''))
    leaf = os.path.basename(build_out) if build_out else comp
    installed = find_installed(leaf, explicit_rel)
    stubs.append(dict(
        component=comp,
        files=files,
        build_output=build_out,
        install_path=installed,
        macos_install_name=macos_name,
        symbols=sorted(syms),
    ))

manifest = dict(
    version=1,
    generated_at=time.time(),
    additions_dir=str(add_dir),
    source_dir=str(win_dir),
    install_root=str(inst_dir),
    components=components,
    stubs=stubs,
)
(add_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
PY
}

if [ -n "$MANIFEST_ONLY" ]; then
  emit_manifest
  exit 0
fi

backup() { [ -e "$1.macrun-orig" ] || cp -a "$1" "$1.macrun-orig"; }
# put file $1 into directory $2
place() { backup_target="$2/$(basename "$1")"; cp "$ADD/$1" "$backup_target"; }
# append an #include line to a source file once
include_once() {
  grep -qxF "$2" "$1" && return 0
  backup "$1"; printf '\n%s\n' "$2" >> "$1"
}

OUTPUTS=()
declare -A DEST   # optional explicit install path (relative to $INST) per output
want() { OUTPUTS+=("$1"); [ -n "$2" ] && DEST["$1"]="$2"; return 0; }

for c in "${COMPONENTS[@]}"; do
  case $c in
  AE)
    d=$SRC/frameworks/CoreServices/src/AE
    backup $d/stub.c; cp $ADD/AE/stub.c $d/stub.c
    # Apple declares AEDesc/AEKeyDesc under #pragma pack(2) (dataHandle at
    # offset 4, sizeof 12); Darling's header didn't, so AE code read the data
    # pointer at offset 8 from descriptors apps built (Flycut crashed in
    # CreateObjSpecifier on its static kAENull).
    h=$SRC/frameworks/CoreServices/include/AE/AEDataModel.h
    if ! grep -q 'macrun: Carbon packing' $h; then
      backup $h
      sed -i 's|^struct AEDesc {|/* macrun: Carbon packing, as in Apple'"'"'s headers */\n#pragma pack(push, 2)\nstruct AEDesc {|' $h
      sed -i 's|^typedef struct AEKeyDesc                AEKeyDesc;|&\n#pragma pack(pop)|' $h
      grep -q '#pragma pack(pop)' $h || { echo "AEDataModel.h: packing patch failed"; exit 1; }
    fi
    want src/frameworks/CoreServices/src/AE/AE ;;
  CarbonCore)
    d=$SRC/frameworks/CoreServices
    h=$d/include/CoreServices/FileManager.h
    # the header's "const FSRefPtr" (FSRef *const) didn't match the definition,
    # so FSGetCatalogInfo compiled as a C++ overload and was never exported
    if grep -q 'FSGetCatalogInfo(const FSRefPtr ref' $h; then
      backup $h
      sed -i 's/OSStatus FSGetCatalogInfo(const FSRefPtr ref, \(.*\), FSRefPtr parentDir);/OSStatus FSGetCatalogInfo(const struct FSRef* ref, \1, struct FSRef* parentDir);/' $h
    fi
    grep -q 'FSCopyObjectSync' $h || { backup $h; sed -i '/^OSStatus FSGetCatalogInfo(/a OSStatus FSCopyObjectSync(const struct FSRef* source, const struct FSRef* destDir, CFStringRef destName, struct FSRef* target, OptionBits options);' $h; }
    place CarbonCore/macrun-fscopy.cpp $d/src/CarbonCore
    include_once $d/src/CarbonCore/FileManager.cpp '#include "macrun-fscopy.cpp"'
    want src/frameworks/CoreServices/src/CarbonCore/CarbonCore ;;
  CoreGraphics)
    d=$SRC/external/cocotron/CoreGraphics
    place CoreGraphics/macrun-cgevent.m $d
    include_once $d/CGEventSource.m '#include "macrun-cgevent.m"'
    want src/external/cocotron/CoreGraphics/CoreGraphics ;;
  QuartzCore)
    d=$SRC/external/cocotron/QuartzCore
    place QuartzCore/macrun-transform3d.m $d
    include_once $d/CATransform3D.m '#include "macrun-transform3d.m"'
    place QuartzCore/macrun-shapelayer.m $d
    include_once $d/CAShapeLayer.m '#include "macrun-shapelayer.m"'
    want src/external/cocotron/QuartzCore/QuartzCore ;;
  CoreFoundation)
    d=$SRC/external/corefoundation
    place CoreFoundation/macrun-CFFileDescriptor.c $d
    include_once $d/CFMachPort.c '#include "macrun-CFFileDescriptor.c"'
    want src/external/corefoundation/CoreFoundation ;;
  HIToolbox)
    d=$SRC/frameworks/Carbon/HIToolbox/src
    place HIToolbox/macrun-symbolic-hotkeys.c $d
    include_once $d/constants.c '#include "macrun-symbolic-hotkeys.c"'
    want src/frameworks/Carbon/HIToolbox/HIToolbox ;;
  ServiceManagement)
    d=$SRC/frameworks/ServiceManagement
    place ServiceManagement/SMAppService.m $d
    if ! grep -q 'SMAppService.m' $d/CMakeLists.txt; then
      backup $d/CMakeLists.txt
      sed -i 's/^\(\s*\)ServiceManagement\.c$/&\n\1SMAppService.m/' $d/CMakeLists.txt
      sed -i 's/^\s*DEPENDENCIES$/&\n\t\tobjc\n\t\tFoundation/' $d/CMakeLists.txt
    fi
    want src/frameworks/ServiceManagement/ServiceManagement ;;
  Foundation)
    f=$SRC/external/foundation/src/NSDateComponentsFormatter.m
    backup $f; cp $ADD/Foundation/macrun-datecomponentsformatter.m $f
    d=$SRC/external/foundation/src
    place Foundation/macrun-processinfo.m $d
    include_once $d/NSProcessInfo.m '#include "macrun-processinfo.m"'
    place Foundation/macrun-numberformatter.m $d
    include_once $d/NSNumberFormatter.m '#include "macrun-numberformatter.m"'
    want src/external/foundation/Foundation ;;
  CFNetwork)
    f=$SRC/external/cfnetwork/src/URL/NSURLSession.m
    if ! grep -q 'macrun: NSURLSessionConfiguration' $f; then
      backup $f
      python3 - "$f" "$ADD/CFNetwork/macrun-sessionconfig.m" <<'PY'
import re, sys
path, block = sys.argv[1], open(sys.argv[2]).read()
src = open(path).read()
new, n = re.subn(r'@implementation NSURLSessionConfiguration\b.*?^@end\s*', block, src, flags=re.S | re.M)
if n != 1:
    sys.exit("NSURLSessionConfiguration block not found")
open(path, 'w').write(new)
PY
    fi
    # the i386 slice uses the legacy runtime: synthesized properties need
    # ivars declared in the @interface
    h=$SRC/external/foundation/include/Foundation/NSURLSession.h
    if ! grep -q '_timeoutIntervalForResource;' $h; then
      backup $h
      python3 - "$h" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
ivars = '''@interface NSURLSessionConfiguration : NSObject <NSCopying> {
    NSString *_identifier;
    NSURLRequestCachePolicy _requestCachePolicy;
    NSTimeInterval _timeoutIntervalForRequest;
    NSTimeInterval _timeoutIntervalForResource;
    NSURLRequestNetworkServiceType _networkServiceType;
    BOOL _allowsCellularAccess;
    BOOL _discretionary;
    BOOL _sessionSendsLaunchEvents;
    NSDictionary *_connectionProxyDictionary;
    SSLProtocol _TLSMinimumSupportedProtocol;
    SSLProtocol _TLSMaximumSupportedProtocol;
    BOOL _HTTPShouldUsePipelining;
    BOOL _HTTPShouldSetCookies;
    NSHTTPCookieAcceptPolicy _HTTPCookieAcceptPolicy;
    NSDictionary *_HTTPAdditionalHeaders;
    NSInteger _HTTPMaximumConnectionsPerHost;
    NSHTTPCookieStorage *_HTTPCookieStorage;
    NSURLCredentialStorage *_URLCredentialStorage;
    NSURLCache *_URLCache;
    NSArray *_protocolClasses;
}'''
old = '@interface NSURLSessionConfiguration : NSObject <NSCopying>'
assert s.count(old) == 1, 'interface not found'
open(p, 'w').write(s.replace(old, ivars))
PY
    fi
    want src/external/cfnetwork/src/CFNetwork ;;
  xar)
    d=$SRC/external/xar/xar/lib
    place xar/macrun-safe-path.c $d
    include_once $d/util.c '#include "macrun-safe-path.c"'
    want src/external/xar/libxar.1.dylib ;;
  corecrypto)
    d=$SRC/external/corecrypto
    place corecrypto/macrun-drbg.c $d/src
    include_once $d/src/ccrng.c '#include "macrun-drbg.c"'
    grep -qx '_ccDRBGGetRngState' $d/scripts/exported-symbols.exp || { backup $d/scripts/exported-symbols.exp; echo _ccDRBGGetRngState >> $d/scripts/exported-symbols.exp; }
    # the export list isn't a tracked dependency: force a relink
    rm -f $BUILD/src/external/corecrypto/libcorecrypto.dylib
    want src/external/corecrypto/libcorecrypto.dylib ;;
  AppKit)
    backup $SRC/external/cocotron/AppKit/NSStoryboard.m
    cp $ADD/AppKit/macrun-storyboard.m $SRC/external/cocotron/AppKit/NSStoryboard.m
    python3 $ADD/AppKit/patch-storyboard-main.py $SRC/external/cocotron/AppKit/NSApplication.m
    python3 $ADD/AppKit/patch-mouse-events.py $SRC/external/cocotron/AppKit
    place AppKit/macrun-nsfont.m $SRC/external/cocotron/AppKit
    include_once $SRC/external/cocotron/AppKit/NSFont.m '#include "macrun-nsfont.m"'
    d=$SRC/external/cocotron/AppKit/NSColor.subproj
    place AppKit/macrun-nscolor.m $d
    include_once $d/NSColor.m '#include "macrun-nscolor.m"'
    python3 $ADD/AppKit/patch-colors.py $d
    # status items: macrun's strip window replaces Cocotron's Win32-only tray code
    python3 $ADD/AppKit/statusbar/patch-activation.py $SRC/external/cocotron/AppKit
    # NIBArchive (binary) nib reader
    place AppKit/nib/macrun-nibarchive.m $SRC/external/cocotron/AppKit/nib.subproj
    python3 $ADD/AppKit/nib/patch-nsnib.py $SRC/external/cocotron/AppKit/nib.subproj
    backup $SRC/external/cocotron/AppKit/NSMenu.subproj/NSMenuItem.m
    python3 $ADD/AppKit/nib/patch-menu-state.py $SRC/external/cocotron/AppKit/NSMenu.subproj/NSMenuItem.m
    # asset catalog (Assets.car) images for +imageNamed:
    place AppKit/assets/macrun-assetcatalog.m $SRC/external/cocotron/AppKit
    python3 $ADD/AppKit/assets/patch-nsimage.py $SRC/external/cocotron/AppKit
    for f in NSStatusItem.m NSStatusBar.m NSRunningApplication.m; do
      backup $SRC/external/cocotron/AppKit/$f; cp $ADD/AppKit/statusbar/$f $SRC/external/cocotron/AppKit/$f
    done
    # pointer-crossing record lives in the X11 backend (the only part that links Xlib)
    xd=$SRC/external/cocotron/AppKit/X11.backend/X11Display.m
    place AppKit/statusbar/macrun-x11focus.m $SRC/external/cocotron/AppKit/X11.backend
    include_once $xd '#include "macrun-x11focus.m"'
    if ! grep -q 'MacrunNoteCrossing' $xd; then
      backup $xd
      sed -i 's|^\(\s*\)NSLog(@"EnterNotify");|&\n\1{ extern void MacrunNoteCrossing(int, int); MacrunNoteCrossing(1, ev->xcrossing.detail); }|' $xd
      sed -i 's|^\(\s*\)NSLog(@"LeaveNotify");|&\n\1{ extern void MacrunNoteCrossing(int, int); MacrunNoteCrossing(0, ev->xcrossing.detail); }|' $xd
      [ "$(grep -c 'MacrunNoteCrossing(' $xd)" -ge 2 ] || { echo "X11Display.m: crossing hook failed"; exit 1; }
    fi
    want src/external/cocotron/AppKit/X11 System/Library/Frameworks/AppKit.framework/Versions/C/Resources/Backends/X11.backend/Contents/MacOS/X11
    place AppKit/macrun-nstextfield.m $SRC/external/cocotron/AppKit
    include_once $SRC/external/cocotron/AppKit/NSTextField.m '#include "macrun-nstextfield.m"'
    want src/external/cocotron/AppKit/AppKit ;;
  libtrace)
    d=$SRC/external/libtrace/libsystem_trace
    place libtrace/macrun-log-entrypoints.c $d
    include_once $d/os_log.c '#include "macrun-log-entrypoints.c"'
    want src/external/libtrace/libsystem_trace.dylib usr/lib/system/libsystem_trace.dylib ;;
  libcompression)
    # buffer API on Darling's bundled lzfse (the library was all stubs)
    d=$SRC/libcompression
    backup $d/src/compression.c; cp $ADD/libcompression/compression.c $d/src/compression.c
    if ! grep -q 'macrun: lzfse' $d/CMakeLists.txt; then
      backup $d/CMakeLists.txt
      python3 - "$d/CMakeLists.txt" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
text = p.read_text()
old = 'target_link_libraries(compression system)'
assert old in text, 'libcompression link declaration not found'
p.write_text(text.replace(old, '''# macrun: lzfse backs the buffer API
target_include_directories(compression PRIVATE ${CMAKE_SOURCE_DIR}/src/external/lzfse/src)
target_link_libraries(compression system lzfse)''', 1))
PY
      grep -q 'macrun: lzfse' $d/CMakeLists.txt || { echo "libcompression CMakeLists patch failed"; exit 1; }
    fi
    want src/libcompression/libcompression.dylib usr/lib/libcompression.dylib ;;
  Onyx2D)
    d=$SRC/external/cocotron/Onyx2D
    place Onyx2D/macrun-compatible-context.m $d
    include_once $d/O2Context_builtin.m '#include "macrun-compatible-context.m"'
    want src/external/cocotron/Onyx2D/Onyx2D ;;
  HIServices)
    python3 $ADD/HIServices/patch-ax-trust.py $SRC/frameworks/ApplicationServices/HIServices/src/HIServices.c
    want src/frameworks/ApplicationServices/HIServices/HIServices ;;
  CloudKit)
    d=$SRC/frameworks/CloudKit/src
    place CloudKit/macrun-constants.m $d
    include_once $d/CloudKit.m '#include "macrun-constants.m"'
    grep -rq 'CKCurrentUserDefaultName' $d/*.m || include_once $d/macrun-constants.m 'NSString* const CKCurrentUserDefaultName = @"__defaultOwner__";'
    want src/frameworks/CloudKit/CloudKit ;;
  CoreVideo)
    d=$SRC/frameworks/CoreVideo
    backup $d/src/constants.c; backup $d/include/CoreVideo/CVPixelBuffer.h
    if ! cmp -s "$ADD/CoreVideo/macrun-plane-alignment.c" "$d/src/macrun-plane-alignment.c"; then
      place CoreVideo/macrun-plane-alignment.c $d/src
    fi
    python3 $ADD/CoreVideo/patch-plane-alignment.py $d
    want src/frameworks/CoreVideo/CoreVideo ;;
  CoreThemeDefinition)
    d=$SRC/frameworks/CoreThemeDefinition
    # Preserve a pre-existing upstream/full implementation instead of replacing it.
    if [ -f "$d/CMakeLists.txt" ] && ! grep -q 'macrun: loading surface' "$d/CMakeLists.txt"; then
      echo 'CoreThemeDefinition already provided by Darling; preserving it'
      continue
    fi
    mkdir -p "$d/include/CoreThemeDefinition"
    for file in CoreThemeDefinition.h CoreThemeDefinition.m CMakeLists.txt; do
      target=$d
      [ "$file" != CoreThemeDefinition.h ] || target=$d/include/CoreThemeDefinition
      if ! cmp -s "$ADD/CoreThemeDefinition/$file" "$target/$file"; then
        place CoreThemeDefinition/$file $target
      fi
    done
    if ! grep -q 'add_subdirectory(CoreThemeDefinition)' "$SRC/frameworks/CMakeLists.txt"; then
      backup "$SRC/frameworks/CMakeLists.txt"
      printf '\n# macrun: CoreThemeDefinition loading surface\nadd_subdirectory(CoreThemeDefinition)\n' >> "$SRC/frameworks/CMakeLists.txt"
    fi
    want src/frameworks/CoreThemeDefinition/CoreThemeDefinition System/Library/PrivateFrameworks/CoreThemeDefinition.framework/Versions/A/CoreThemeDefinition ;;
  gap:*|libobjc|libswiftDarwin|SoftLinking|libMobileGestalt|OSLog)
    gap_component="${c#gap:}"
    [[ "$gap_component" =~ ^[A-Za-z0-9_]+$ ]] || { echo "invalid gap component $c"; exit 1; }
    d="$GAP_STUBS/$gap_component"
    [ -f "$d/Makefile" ] || { echo "unknown gap component $gap_component"; exit 1; }
    if [ -n "$NOBUILD" ]; then
      echo "skipped standalone gap build: $gap_component (--no-build)"
      continue
    fi
    make -C "$d" all
    stage="$ADD/gap-stubs/$gap_component"
    mkdir -p "$stage"
    while IFS= read -r -d '' library; do
      cp "$library" "$stage/$(basename "$library")"
    done < <(find "$d" -maxdepth 2 -type f \( -name '*.so' -o -name '*.dylib' \) -print0)
    echo "staged standalone gap library: $gap_component -> $stage"
    ;;
  *) echo "unknown component $c"; exit 1 ;;
  esac
done

echo "patched: ${COMPONENTS[*]}"
emit_manifest
[ -n "$NOBUILD" ] && exit 0

if [ ${#OUTPUTS[@]} -gt 0 ]; then
  cd "$BUILD"
  ninja -k 0 -j"${LUMENWING_BUILD_JOBS:-2}" "${OUTPUTS[@]}"
fi

# install each output over the copy Darling uses (backup once)
for o in "${OUTPUTS[@]}"; do
  name=$(basename "$o")
  if [ -n "${DEST[$o]}" ]; then dest="$INST/${DEST[$o]}"
  else dest=$(find $INST -name "$name" -type f -not -path '*/Headers/*' | head -1); fi
  [ -z "$dest" ] && { echo "!! no installed copy of $name"; exit 1; }
  mkdir -p "$(dirname "$dest")"
  if [ -e "$dest" ] && [ ! -e "$dest.bak-macrun" ]; then cp -a "$dest" "$dest.bak-macrun"; fi
  cp "$BUILD/$o" "$dest"
  echo "installed $name -> $dest"
  if [ "$o" = src/frameworks/CoreThemeDefinition/CoreThemeDefinition ]; then
    framework="$INST/System/Library/PrivateFrameworks/CoreThemeDefinition.framework"
    mkdir -p "$framework/Versions/A/Headers"
    cp "$ADD/CoreThemeDefinition/CoreThemeDefinition.h" "$framework/Versions/A/Headers/CoreThemeDefinition.h"
    [ -e "$framework/Versions/Current" ] || ln -s A "$framework/Versions/Current"
    [ -e "$framework/CoreThemeDefinition" ] || ln -s Versions/Current/CoreThemeDefinition "$framework/CoreThemeDefinition"
    [ -e "$framework/Headers" ] || ln -s Versions/Current/Headers "$framework/Headers"
  fi
done
emit_manifest
