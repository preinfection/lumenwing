
/* macrun: NSColor shading helpers (documented AppKit API) for Cocotron.
 * Included at the end of NSColor.subproj/NSColor.m.
 * shadowWithLevel: blends toward the shadow colour (black),
 * highlightWithLevel: toward the highlight colour (white); level is 0...1. */
@implementation NSColor (MacrunShading)

- (NSColor *) shadowWithLevel: (CGFloat) level
{
    if (level < 0) level = 0;
    if (level > 1) level = 1;
    return [self blendedColorWithFraction: level ofColor: [NSColor blackColor]];
}

- (NSColor *) highlightWithLevel: (CGFloat) level
{
    if (level < 0) level = 0;
    if (level > 1) level = 1;
    return [self blendedColorWithFraction: level ofColor: [NSColor whiteColor]];
}

@end

/* NSColor_CGColor implements only -colorUsingColorSpaceName:device:; the
 * one-argument form is documented as the same call with a nil device.
 * (NSColor.m already includes NSColor_CGColor.h, which has no include guard.) */

@implementation NSColor_CGColor (MacrunColorSpace)

- (NSColor *) colorUsingColorSpaceName: (NSColorSpaceName) colorSpace
{
    return [self colorUsingColorSpaceName: colorSpace device: nil];
}

@end

/* Named system colours from macOS 10.10-10.15 that Cocotron predates, with
 * their light-appearance values (the published system palette). */
static NSColor *macrunRGB(CGFloat r, CGFloat g, CGFloat b, CGFloat a) {
    return [NSColor colorWithCalibratedRed: r / 255.0 green: g / 255.0 blue: b / 255.0 alpha: a];
}

@implementation NSColor (MacrunSystemColors)
+ (NSColor *) systemBlueColor { return macrunRGB(0, 122, 255, 1); }
+ (NSColor *) systemRedColor { return macrunRGB(255, 59, 48, 1); }
+ (NSColor *) systemGreenColor { return macrunRGB(40, 205, 65, 1); }
+ (NSColor *) systemOrangeColor { return macrunRGB(255, 149, 0, 1); }
+ (NSColor *) systemYellowColor { return macrunRGB(255, 204, 0, 1); }
+ (NSColor *) systemPinkColor { return macrunRGB(255, 45, 85, 1); }
+ (NSColor *) systemPurpleColor { return macrunRGB(175, 82, 222, 1); }
+ (NSColor *) systemGrayColor { return macrunRGB(142, 142, 147, 1); }
+ (NSColor *) systemTealColor { return macrunRGB(89, 173, 196, 1); }
+ (NSColor *) systemIndigoColor { return macrunRGB(88, 86, 214, 1); }
+ (NSColor *) systemBrownColor { return macrunRGB(162, 132, 94, 1); }
+ (NSColor *) controlAccentColor { return [self systemBlueColor]; }
+ (NSColor *) secondaryLabelColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.5]; }
+ (NSColor *) tertiaryLabelColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.26]; }
+ (NSColor *) quaternaryLabelColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.1]; }
+ (NSColor *) placeholderTextColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.25]; }
+ (NSColor *) separatorColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.1]; }
+ (NSColor *) systemFillColor { return [NSColor colorWithCalibratedWhite: 0 alpha: 0.1]; }
+ (NSColor *) findHighlightColor { return macrunRGB(255, 255, 0, 1); }
+ (NSColor *) underPageBackgroundColor { return [NSColor colorWithCalibratedWhite: 0.85 alpha: 1]; }
@end
