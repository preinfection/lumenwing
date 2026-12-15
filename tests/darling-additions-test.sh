#!/bin/bash
# Exercises wsl/apply-darling-additions.sh against a disposable synthetic Darling
# source/build/install tree in /tmp (never touches /root/darling) and compiles +
# runs the standalone C stubs directly on the Linux host.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
TMP="$(mktemp -d /tmp/macrun-darling-test.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

SRC="$TMP/src"
BUILD="$TMP/build"
INST="$TMP/inst"
ADD="$TMP/add"
WIN="$TMP/win"
cp -a "$REPO/wsl/darling-additions" "$WIN"
# plant CRLF in one addition to verify CRLF stripping into $ADD
printf '\r\n' >> "$WIN/CloudKit/macrun-constants.m"

mk() { mkdir -p "$(dirname "$1")"; cat > "$1"; }

mk "$SRC/frameworks/CoreServices/src/AE/stub.c" <<'EOF'
/* orig AE stub */
EOF
mk "$SRC/frameworks/CoreServices/include/AE/AEDataModel.h" <<'EOF'
struct AEDesc {
    DescType descriptorType;
    AEDataStorage dataHandle;
};
typedef struct AEDesc AEDesc;
struct AEKeyDesc {
    AEKeyword descKey;
    AEDesc descContent;
};
typedef struct AEKeyDesc                AEKeyDesc;
EOF
mk "$SRC/frameworks/CoreServices/include/CoreServices/FileManager.h" <<'EOF'
OSStatus FSGetCatalogInfo(const FSRefPtr ref, FSCatalogInfoBitmap whichInfo, FSCatalogInfo* catalogInfo, HFSUniStr255* outName, FSSpecPtr fsSpec, FSRefPtr parentDir);
EOF
mk "$SRC/frameworks/CoreServices/src/CarbonCore/FileManager.cpp" <<'EOF'
/* orig FileManager.cpp */
EOF
mk "$SRC/external/cocotron/CoreGraphics/CGEventSource.m" <<'EOF'
/* orig CGEventSource.m */
EOF
mk "$SRC/external/cocotron/QuartzCore/CATransform3D.m" <<'EOF'
/* orig CATransform3D.m */
EOF
mk "$SRC/external/cocotron/QuartzCore/CAShapeLayer.m" <<'EOF'
/* orig CAShapeLayer.m */
EOF
mk "$SRC/external/corefoundation/CFMachPort.c" <<'EOF'
/* orig CFMachPort.c */
EOF
mk "$SRC/frameworks/Carbon/HIToolbox/src/constants.c" <<'EOF'
/* orig constants.c */
EOF
mk "$SRC/frameworks/ServiceManagement/CMakeLists.txt" <<'EOF'
add_framework(ServiceManagement
	SOURCES
		ServiceManagement.c
	DEPENDENCIES
		system
)
EOF
mk "$SRC/external/foundation/src/NSDateComponentsFormatter.m" <<'EOF'
/* orig NSDateComponentsFormatter.m */
EOF
mk "$SRC/external/foundation/src/NSProcessInfo.m" <<'EOF'
/* orig NSProcessInfo.m */
EOF
mk "$SRC/external/foundation/src/NSNumberFormatter.m" <<'EOF'
/* orig NSNumberFormatter.m */
EOF
mk "$SRC/external/cfnetwork/src/URL/NSURLSession.m" <<'EOF'
@implementation NSURLSessionConfiguration
@end
EOF
mk "$SRC/external/foundation/include/Foundation/NSURLSession.h" <<'EOF'
@interface NSURLSessionConfiguration : NSObject <NSCopying>
@end
EOF
mk "$SRC/external/xar/xar/lib/util.c" <<'EOF'
/* orig xar util.c */
EOF
mk "$SRC/external/corecrypto/src/ccrng.c" <<'EOF'
/* orig ccrng.c */
EOF
mk "$SRC/external/corecrypto/scripts/exported-symbols.exp" <<'EOF'
_ccrng
EOF
mk "$SRC/external/cocotron/AppKit/NSStoryboard.m" <<'EOF'
/* orig NSStoryboard.m */
EOF
mk "$SRC/external/cocotron/AppKit/NSApplication.m" <<'EOF'
int NSApplicationMain(int argc, const char *argv[]) {
    if (![NSBundle loadNibNamed: nibFile owner: NSApp])
        NSLog(@"Unable to load main nib file %@", nibFile);
    return 0;
}
- (void) activateIgnoringOtherApps: (BOOL) flag {
    NSUnimplementedMethod();
}
EOF
mk "$SRC/external/cocotron/AppKit/NSEvent.subproj/NSEvent_mouse.m" <<'EOF'
#import <AppKit/NSEvent_mouse.h>
id e = [self initWithType: t location: p modifierFlags: f window: (id) windowNumber];
EOF
mk "$SRC/external/cocotron/AppKit/NSFont.m" <<'EOF'
/* orig NSFont.m */
EOF
mk "$SRC/external/cocotron/AppKit/NSColor.subproj/NSColor.m" <<'EOF'
/* orig NSColor.m */
EOF
mk "$SRC/external/cocotron/AppKit/NSColor.subproj/NSColor_catalog.m" <<'EOF'
    _color = [_color colorUsingColorSpaceName: colorSpace device: device];
- (NSColor *) highlightWithLevel: (CGFloat) level {
    printf("STUB %s\n", __PRETTY_FUNCTION__);
    return self;
}
EOF
mk "$SRC/external/cocotron/AppKit/NSColor.subproj/NSColor_CGColor.m" <<'EOF'
        _pattern = (NSImage *) CGPatternGetImage(pattern);
    NSLog(@"Unable to convert color to space %@ from %@", otherSpaceName,
          _colorSpaceName);
EOF
mk "$SRC/external/cocotron/AppKit/NSWorkspace.m" <<'EOF'
- (NSArray *) runningApplications {
    // NSInvalidAbstractInvocation();
    return @[];
}
EOF
mk "$SRC/external/cocotron/AppKit/MacWorkspace.m" <<'EOF'
- (NSArray *) runningApplications {
    NSUnimplementedMethod();
    return @[];
}
EOF
mk "$SRC/external/cocotron/AppKit/nib.subproj/NSNib.m" <<'EOF'
#import <Foundation/NSURL.h>
- (void) test {
        if ([[NSFileManager defaultManager] fileExistsAtPath: objects])
            _flags._isKeyed = TRUE;
            unarchiver = keyed = [[[NSKeyedUnarchiver alloc]
                    initForReadingWithData: _data] autorelease];
}
EOF
mk "$SRC/external/cocotron/AppKit/NSMenu.subproj/NSMenuItem.m" <<'EOF'
        _tag = [keyed decodeIntForKey: @"NSTag"];
EOF
mk "$SRC/frameworks/CoreVideo/src/constants.c" <<'EOF'
/* existing CoreVideo constants */
EOF
mk "$SRC/frameworks/CoreVideo/include/CoreVideo/CVPixelBuffer.h" <<'EOF'
__BEGIN_DECLS
__END_DECLS
EOF
mk "$SRC/frameworks/CMakeLists.txt" <<'EOF'
add_subdirectory(CoreVideo)
EOF
mk "$SRC/external/cocotron/AppKit/NSImage.m" <<'EOF'
    // Cocoa AppKit always returns the same shared cached image
    return image;
EOF
for f in NSStatusItem.m NSStatusBar.m NSRunningApplication.m NSTextField.m; do
  mk "$SRC/external/cocotron/AppKit/$f" <<EOF
/* orig $f */
EOF
done
mk "$SRC/external/cocotron/AppKit/X11.backend/X11Display.m" <<'EOF'
    NSLog(@"EnterNotify");
    NSLog(@"LeaveNotify");
EOF
mk "$SRC/external/libtrace/libsystem_trace/os_log.c" <<'EOF'
/* orig os_log.c */
EOF
mk "$SRC/libcompression/src/compression.c" <<'EOF'
/* orig compression.c */
EOF
mk "$SRC/libcompression/CMakeLists.txt" <<'EOF'
target_link_libraries(compression system)
EOF
mk "$SRC/external/cocotron/Onyx2D/O2Context_builtin.m" <<'EOF'
/* orig O2Context_builtin.m */
EOF
mk "$SRC/frameworks/ApplicationServices/HIServices/src/HIServices.c" <<'EOF'
void* AXAPIEnabled(void)
{
    if (verbose) puts("STUB: AXAPIEnabled called");
    return NULL;
}
void* AXIsProcessTrusted(void)
{
    if (verbose) puts("STUB: AXIsProcessTrusted called");
    return NULL;
}
void* AXIsProcessTrustedWithOptions(void)
{
    if (verbose) puts("STUB: AXIsProcessTrustedWithOptions called");
    return NULL;
}
EOF
mk "$SRC/frameworks/CloudKit/src/CloudKit.m" <<'EOF'
/* orig CloudKit.m */
EOF

export LUMENWING_DARLING_SRC="$SRC" LUMENWING_DARLING_BUILD="$BUILD" LUMENWING_DARLING_INST="$INST" LUMENWING_DARLING_ADD="$ADD" LUMENWING_DARLING_WIN="$WIN"
OUT1=$(bash "$REPO/wsl/apply-darling-additions.sh" --no-build)
grep -q '^patched: AE libcompression libtrace AppKit Onyx2D CarbonCore CoreGraphics QuartzCore CoreFoundation HIToolbox HIServices ServiceManagement Foundation CFNetwork xar corecrypto CloudKit CoreVideo CoreThemeDefinition$' <<<"$OUT1"
! grep -q $'\r' "$ADD/CloudKit/macrun-constants.m"
grep -q '#pragma pack(push, 2)' "$SRC/frameworks/CoreServices/include/AE/AEDataModel.h"
grep -q '#pragma pack(pop)' "$SRC/frameworks/CoreServices/include/AE/AEDataModel.h"
grep -q 'FSGetCatalogInfo(const struct FSRef\* ref' "$SRC/frameworks/CoreServices/include/CoreServices/FileManager.h"
grep -q 'FSCopyObjectSync(' "$SRC/frameworks/CoreServices/include/CoreServices/FileManager.h"
grep -q 'macrun: NSURLSessionConfiguration' "$SRC/external/cfnetwork/src/URL/NSURLSession.m"
grep -q '_timeoutIntervalForResource;' "$SRC/external/foundation/include/Foundation/NSURLSession.h"
grep -q 'SMAppService.m' "$SRC/frameworks/ServiceManagement/CMakeLists.txt"
grep -q 'target_link_libraries(compression system lzfse)' "$SRC/libcompression/CMakeLists.txt"
grep -qx '_ccDRBGGetRngState' "$SRC/external/corecrypto/scripts/exported-symbols.exp"
grep -q 'MacrunNibArchiveDecoder' "$SRC/external/cocotron/AppKit/nib.subproj/NSNib.m"
grep -q 'MacrunAssetCatalog' "$SRC/external/cocotron/AppKit/NSImage.m"
grep -q 'windowWithWindowNumber:' "$SRC/external/cocotron/AppKit/NSEvent.subproj/NSEvent_mouse.m"
grep -q 'MacrunNoteCrossing(1,' "$SRC/external/cocotron/AppKit/X11.backend/X11Display.m"
echo "STEP1_OK"

SNAP1=$(find "$SRC" -type f ! -name '*.macrun-orig' | sort | xargs sha256sum)
bash "$REPO/wsl/apply-darling-additions.sh" --no-build >/dev/null
SNAP2=$(find "$SRC" -type f ! -name '*.macrun-orig' | sort | xargs sha256sum)
[ "$SNAP1" = "$SNAP2" ]
grep -qx '/\* orig xar util.c \*/' "$SRC/external/xar/xar/lib/util.c.macrun-orig"
grep -qx '_ccrng' "$SRC/external/corecrypto/scripts/exported-symbols.exp.macrun-orig"
if bash "$REPO/wsl/apply-darling-additions.sh" --no-build nonexistent_component >/dev/null 2>&1; then exit 1; fi
echo "STEP2_OK"

mkdir -p "$TMP/bin" "$BUILD" "$INST/usr/lib" "$INST/System/Library/Frameworks/xar.framework"
printf 'orig-comp' > "$INST/usr/lib/libcompression.dylib"
printf 'orig-xar' > "$INST/System/Library/Frameworks/xar.framework/libxar.1.dylib"
cat > "$TMP/bin/ninja" <<'EOF'
#!/bin/bash
while [[ $# -gt 0 ]]; do
  case "$1" in -k|-j*) shift; [[ "${1:-}" =~ ^[0-9]+$ ]] && shift || true ;; -*) shift ;; *) break ;; esac
done
for out in "$@"; do mkdir -p "$(dirname "$out")"; printf 'built:%s' "$(basename "$out")" > "$out"; done
EOF
chmod +x "$TMP/bin/ninja"
PATH="$TMP/bin:$PATH" bash "$REPO/wsl/apply-darling-additions.sh" libcompression xar >/dev/null
[ "$(cat "$INST/usr/lib/libcompression.dylib")" = "built:libcompression.dylib" ]
[ "$(cat "$INST/usr/lib/libcompression.dylib.bak-macrun")" = "orig-comp" ]
[ "$(cat "$INST/System/Library/Frameworks/xar.framework/libxar.1.dylib")" = "built:libxar.1.dylib" ]
PATH="$TMP/bin:$PATH" bash "$REPO/wsl/apply-darling-additions.sh" libcompression >/dev/null
[ "$(cat "$INST/usr/lib/libcompression.dylib.bak-macrun")" = "orig-comp" ]
echo "STEP3_OK"

mkdir -p "$TMP/inc/CoreFoundation" "$TMP/inc/QuartzCore" "$TMP/inc/CoreGraphics"
cat > "$TMP/inc/CoreFoundation/CoreFoundation.h" <<'EOF'
#pragma once
#include <stdint.h>
#include <stddef.h>
typedef uint32_t UInt32;
typedef int32_t SInt32;
typedef unsigned char Boolean;
typedef const void* CFArrayRef;
typedef const void* CFDictionaryRef;
#define kCFAllocatorDefault NULL
static const int kCFTypeArrayCallBacks = 0;
static inline CFArrayRef CFArrayCreate(const void* a, const void** v, long n, const void* cb) { (void)a;(void)v;(void)cb; return (CFArrayRef)(uintptr_t)(0xCAFE0000u + (unsigned)n); }
EOF
cat > "$TMP/inc/CoreGraphics/CGAffineTransform.h" <<'EOF'
#pragma once
typedef double CGFloat;
typedef struct { CGFloat a, b, c, d, tx, ty; } CGAffineTransform;
static inline CGAffineTransform CGAffineTransformMake(CGFloat a, CGFloat b, CGFloat c, CGFloat d, CGFloat tx, CGFloat ty) { CGAffineTransform m = {a,b,c,d,tx,ty}; return m; }
EOF
cat > "$TMP/inc/QuartzCore/CATransform3D.h" <<'EOF'
#pragma once
#include <CoreGraphics/CGAffineTransform.h>
#define CA_EXPORT
typedef struct { CGFloat m11,m12,m13,m14, m21,m22,m23,m24, m31,m32,m33,m34, m41,m42,m43,m44; } CATransform3D;
static const CATransform3D CATransform3DIdentity = {1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
EOF

cat > "$TMP/stubs_test.c" <<EOF
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <CoreFoundation/CoreFoundation.h>

typedef const char* xar_file_t;
static char* xar_get_path(xar_file_t f) { return f ? strdup(f) : NULL; }
#include "$ADD/xar/macrun-safe-path.c"

struct ccrng_state { int tag; };
static struct ccrng_state g_rng = { 77 };
static struct ccrng_state* ccrng(int* err) { (void)err; return &g_rng; }
#include "$ADD/corecrypto/macrun-drbg.c"

typedef void* os_log_t;
typedef uint8_t os_log_type_t;
static int g_log_calls = 0;
static os_log_type_t g_last_type = 0;
static void _os_log_impl(void *dso, os_log_t log, os_log_type_t type, const char *fmt, uint8_t *buf, uint32_t sz) {
    (void)dso; (void)log; (void)fmt; (void)buf; (void)sz;
    g_log_calls++; g_last_type = type;
}
#include "$ADD/libtrace/macrun-log-entrypoints.c"

static int verbose = 0;
#include "$SRC/frameworks/ApplicationServices/HIServices/src/HIServices.c"
#include "$ADD/HIToolbox/macrun-symbolic-hotkeys.c"
#include "$ADD/QuartzCore/macrun-transform3d.m"

int main(void) {
    char* s1 = xar_get_safe_path("///../a/./b//../c.txt");
    assert(s1 && strcmp(s1, "a/b/c.txt") == 0);
    free(s1);
    assert(xar_get_safe_path("/.././..") == NULL);
    assert(xar_get_safe_path(NULL) == NULL);

    unsetenv("LUMENWING_AX_TRUSTED");
    assert(AXIsProcessTrusted() == 1 && AXAPIEnabled() == 1 && AXIsProcessTrustedWithOptions(NULL) == 1);
    setenv("LUMENWING_AX_TRUSTED", "0", 1);
    assert(AXIsProcessTrusted() == 0 && AXAPIEnabled() == 0 && AXIsProcessTrustedWithOptions(NULL) == 0);

    assert(ccDRBGGetRngState() == &g_rng && ccDRBGGetRngState()->tag == 77);
    _os_log_error_impl(NULL, NULL, 16, "e", NULL, 0);
    _os_log_fault_impl(NULL, NULL, 17, "f", NULL, 0);
    _os_log_debug_impl(NULL, NULL, 2, "d", NULL, 0);
    assert(g_log_calls == 3 && g_last_type == 2);

    CFArrayRef hk = NULL;
    assert(CopySymbolicHotKeys(NULL) == -50 && CopySymbolicHotKeys(&hk) == 0 && hk != NULL);
    assert(GetSymbolicHotKeyMode() == 0);
    void* t1 = PushSymbolicHotKeyMode(1);
    void* t2 = PushSymbolicHotKeyMode(3);
    assert(GetSymbolicHotKeyMode() == 3);
    PopSymbolicHotKeyMode(t2);
    assert(GetSymbolicHotKeyMode() == 1);
    PopSymbolicHotKeyMode(t1);
    assert(GetSymbolicHotKeyMode() == 0);

    CATransform3D tr = CATransform3DTranslate(CATransform3DMakeScale(2, 3, 1), 5, -4, 0);
    assert(CATransform3DIsAffine(tr) && !CATransform3DIsIdentity(tr));
    CATransform3D prod = CATransform3DConcat(tr, CATransform3DInvert(tr));
    for (int i = 0; i < 16; i++) assert(fabs(((CGFloat*)&prod)[i] - ((CGFloat*)&CATransform3DIdentity)[i]) < 1e-9);
    return 0;
}
EOF
gcc -Wno-deprecated -O1 -I"$TMP/inc" "$TMP/stubs_test.c" -lm -lpthread -o "$TMP/stubs_test"
"$TMP/stubs_test"
echo "STEP4_OK"

# Standalone ELF gap libraries must not replace Darling's Mach-O libraries.
# The no-build option must also skip their Makefiles entirely.
GAP="$TMP/gaps/CoreFoundation"
mkdir -p "$GAP"
cat > "$GAP/Makefile" <<'EOF'
all:
	printf 'standalone fixture' > libcf_additions.so
EOF
SENTINEL="$INST/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation"
mkdir -p "$(dirname "$SENTINEL")"
printf 'existing Darling framework' > "$SENTINEL"
LUMENWING_GAP_STUBS="$TMP/gaps" bash "$REPO/wsl/apply-darling-additions.sh" --no-build gap:CoreFoundation
[ ! -f "$GAP/libcf_additions.so" ]
[ "$(cat "$SENTINEL")" = 'existing Darling framework' ]
LUMENWING_GAP_STUBS="$TMP/gaps" bash "$REPO/wsl/apply-darling-additions.sh" gap:CoreFoundation
[ "$(cat "$ADD/gap-stubs/CoreFoundation/libcf_additions.so")" = 'standalone fixture' ]
[ "$(cat "$SENTINEL")" = 'existing Darling framework' ]
echo "STEP5_OK"

# The new private framework has no pre-existing installed destination. A real
# Mach-O build is verified separately; this checks installer ownership/layout.
mkdir -p "$INST/System/Library/Frameworks/CoreVideo.framework/Versions/A"
printf 'existing CoreVideo' > "$INST/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo"
PATH="$TMP/bin:$PATH" bash "$REPO/wsl/apply-darling-additions.sh" CoreVideo CoreThemeDefinition >/dev/null
THEME="$INST/System/Library/PrivateFrameworks/CoreThemeDefinition.framework"
[ "$(cat "$THEME/CoreThemeDefinition")" = 'built:CoreThemeDefinition' ]
[ "$(readlink "$THEME/Versions/Current")" = A ]
test -f "$THEME/Headers/CoreThemeDefinition.h"
grep -q 'kCVPixelBufferPlaneAlignmentKey' "$SRC/frameworks/CoreVideo/include/CoreVideo/CVPixelBuffer.h"
# A future upstream implementation must not be overwritten by loading stubs.
printf 'upstream full implementation\n' > "$SRC/frameworks/CoreThemeDefinition/CMakeLists.txt"
bash "$REPO/wsl/apply-darling-additions.sh" --no-build CoreThemeDefinition >/dev/null
grep -qx 'upstream full implementation' "$SRC/frameworks/CoreThemeDefinition/CMakeLists.txt"
printf '\nconst CFStringRef kCVPixelBufferPlaneAlignmentKey = CFSTR("PlaneAlignment");\n' >> "$SRC/frameworks/CoreVideo/src/constants.c"
bash "$REPO/wsl/apply-darling-additions.sh" --no-build CoreVideo >/dev/null
! grep -q '#include "macrun-plane-alignment.c"' "$SRC/frameworks/CoreVideo/src/constants.c"
grep -q 'kCVPixelBufferPlaneAlignmentKey =' "$SRC/frameworks/CoreVideo/src/constants.c"
echo "STEP6_OK"
