#!/usr/bin/env python3
"""macrun: fixes in Cocotron's NSColor subclasses (idempotent).

1. NSColor_catalog -colorUsingColorSpaceName:device: replaced its own _color
   ivar with the autoreleased converted colour (no retain; the old one leaked),
   leaving a dangling pointer once the pool drained. Return it instead.
2. NSColor_catalog -highlightWithLevel: was a STUB returning self; blend toward
   white as documented.
3. NSColor_CGColor conversion gave up ("Unable to convert color to space") for
   colours labelled with a space it doesn't list (e.g. NSNamedColorSpace) even
   though they carry plain gray or RGB components; convert from those.

4. NSColor_CGColor kept a pattern colour's image without retaining it but
   released it in -dealloc (crash when a window's pattern background changed).

usage: patch-colors.py <cocotron AppKit/NSColor.subproj dir>
"""
import sys, os

d = sys.argv[1]

def patch(name, old, new, marker):
    p = os.path.join(d, name)
    s = open(p).read()
    if marker in s:
        return
    if s.count(old) != 1:
        sys.exit(f"{name}: anchor not found for '{marker}'")
    if not os.path.exists(p + '.macrun-orig'):
        open(p + '.macrun-orig', 'w').write(s)
    open(p, 'w').write(s.replace(old, new))
    print(f"patched {name}")

patch('NSColor_catalog.m',
"""    _color = [_color colorUsingColorSpaceName: colorSpace device: device];""",
"""    /* macrun: don't overwrite _color with an autoreleased object */
    return [_color colorUsingColorSpaceName: colorSpace device: device];""",
"macrun: don't overwrite _color")

patch('NSColor_catalog.m',
"""- (NSColor *) highlightWithLevel: (CGFloat) level {
    printf("STUB %s\\n", __PRETTY_FUNCTION__);""",
"""- (NSColor *) highlightWithLevel: (CGFloat) level {
    /* macrun: blend toward the highlight colour (white) */
    level = MIN(1.0, MAX(0.0, level));
    return [self blendedColorWithFraction: level ofColor: [NSColor whiteColor]];
}

- (NSColor *) macrunUnusedStubHighlightWithLevel: (CGFloat) level {""",
"macrun: blend toward the highlight colour")

patch('NSColor_CGColor.m',
"""        _pattern = (NSImage *) CGPatternGetImage(pattern);""",
"""        /* macrun: retained, as -dealloc releases it */
        _pattern = [(NSImage *) CGPatternGetImage(pattern) retain];""",
"macrun: retained, as -dealloc releases it")

patch('NSColor_CGColor.m',
"""    NSLog(@"Unable to convert color to space %@ from %@", otherSpaceName,
          _colorSpaceName);""",
"""    /* macrun: a colour labelled with another space name (e.g. a named system
       colour) still carries plain gray or RGB(A) components: convert from those */
    if (components != NULL) {
        size_t n = CGColorGetNumberOfComponents(_colorRef);
        BOOL isWhite = [_colorSpaceName isEqualToString: NSDeviceWhiteColorSpace] ||
                       [_colorSpaceName isEqualToString: NSCalibratedWhiteColorSpace];
        BOOL isRGB = [_colorSpaceName isEqualToString: NSDeviceRGBColorSpace] ||
                     [_colorSpaceName isEqualToString: NSCalibratedRGBColorSpace];
        CGFloat r = 0, g = 0, b = 0, a = 1;
        BOOL ok = NO;
        if (n == 2 && !isWhite) { r = g = b = components[0]; a = components[1]; ok = YES; }
        if (n == 4 && !isRGB) { r = components[0]; g = components[1]; b = components[2]; a = components[3]; ok = YES; }
        if (ok) {
            if ([otherSpaceName isEqualToString: NSCalibratedRGBColorSpace])
                return [NSColor colorWithCalibratedRed: r green: g blue: b alpha: a];
            if ([otherSpaceName isEqualToString: NSDeviceRGBColorSpace])
                return [NSColor colorWithDeviceRed: r green: g blue: b alpha: a];
            if ([otherSpaceName isEqualToString: NSCalibratedWhiteColorSpace])
                return [NSColor colorWithCalibratedWhite: 0.299 * r + 0.587 * g + 0.114 * b alpha: a];
            if ([otherSpaceName isEqualToString: NSDeviceWhiteColorSpace])
                return [NSColor colorWithDeviceWhite: 0.299 * r + 0.587 * g + 0.114 * b alpha: a];
            return [[NSColor colorWithDeviceRed: r green: g blue: b alpha: a]
                    colorUsingColorSpaceName: otherSpaceName device: device];
        }
    }

    NSLog(@"Unable to convert color to space %@ from %@", otherSpaceName,
          _colorSpaceName);""",
"macrun: a colour labelled with another space name")
