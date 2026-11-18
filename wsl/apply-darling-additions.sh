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
#               CoreFoundation libobjc libswiftDarwin SoftLinking libMobileGestalt OSLog
#               (default: all)
set -e
SRC=/root/darling/src
BUILD=/root/darling/build
INST=/usr/local/libexec/darling
ADD=/root/macrun-darling-additions
WIN=/mnt/c/Users/ekfb2/projects/macrun/wsl/darling-additions
GAP_STUBS=/mnt/c/Users/ekfb2/projects/macrun/wsl/gap-stubs

NOBUILD=
[ "$1" = "--no-build" ] && { NOBUILD=1; shift; }
COMPONENTS=("$@")
[ ${#COMPONENTS[@]} -eq 0 ] && COMPONENTS=(AE libcompression libtrace AppKit Onyx2D CarbonCore CoreGraphics QuartzCore CoreFoundation HIToolbox HIServices ServiceManagement Foundation CFNetwork xar corecrypto CloudKit libobjc libswiftDarwin SoftLinking libMobileGestalt OSLog)

# fresh LF copy of the additions
rm -rf "$ADD"; mkdir -p "$ADD"
(cd "$WIN" && find . -type f) | while read -r f; do
  mkdir -p "$ADD/$(dirname "$f")"; sed 's/\r$//' "$WIN/$f" > "$ADD/$f"
done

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
  libobjc|CoreFoundation|libswiftDarwin|SoftLinking|libMobileGestalt|OSLog)
    # The gap-stubs/ components are self-contained dylibs built from C/ObjC stubs.
    # We build them via the Makefile in each subdir and install directly.
    d="$GAP_STUBS/$c"
    want_name="lib${c}_additions.so"
    # Need to handle special names
    [[ "$c" == "CoreFoundation" ]] && want_name="libcf_additions.so"
    [[ "$c" == "libobjc" ]] && want_name="libobjc_additions.so"
    [[ "$c" == "libMobileGestalt" ]] && want_name="libMobileGestalt_additions.so"
    [[ "$c" == "OSLog" ]] && want_name="OSLog_additions.so"
    [[ "$c" == "SoftLinking" ]] && want_name="SoftLinking_additions.so"

    # Build it in-place using its Makefile
    (cd "$d" && make -f Makefile)
    
    # Define install destination
    case $c in
        CoreFoundation) dest="$INST/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation" ;;
        libobjc) dest="$INST/usr/lib/libobjc.A.dylib" ;;
        libswiftDarwin) dest="$INST/usr/lib/swift/libswiftDarwin.dylib" ;;
        SoftLinking) dest="$INST/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking" ;;
        libMobileGestalt) dest="$INST/usr/lib/libMobileGestalt.dylib" ;;
        OSLog) dest="$INST/usr/lib/system/libsystem_trace.dylib" ;;
    esac
    
    [ -z "$dest" ] && { echo "!! unknown gap-stub $c"; exit 1; }
    backup "$dest"
    cp "$d/$want_name" "$dest"
    echo "installed $want_name -> $dest"
    # No build/ninja for these - they are already built
    ;;
  *) echo "unknown component $c"; exit 1 ;;
  esac
done

echo "patched: ${COMPONENTS[*]}"
[ -n "$NOBUILD" ] && exit 0

cd $BUILD
ninja -k 0 -j"${MACRUN_BUILD_JOBS:-2}" "${OUTPUTS[@]}"

# install each output over the copy Darling uses (backup once)
for o in "${OUTPUTS[@]}"; do
  name=$(basename "$o")
  if [ -n "${DEST[$o]}" ]; then dest="$INST/${DEST[$o]}"
  else dest=$(find $INST -name "$name" -type f -not -path '*/Headers/*' | head -1); fi
  [ -z "$dest" ] && { echo "!! no installed copy of $name"; exit 1; }
  [ -e "$dest.bak-macrun" ] || cp -a "$dest" "$dest.bak-macrun"
  cp "$BUILD/$o" "$dest"
  echo "installed $name -> $dest"
done
