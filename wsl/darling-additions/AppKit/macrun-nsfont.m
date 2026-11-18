/* A fixed-pitch font guarantees equal-width digits for timer menu labels.
 * Weight is currently limited by Cocotron's fixed-pitch font selection. */
@implementation NSFont (MacrunMonospacedDigits)
+ (NSFont *) monospacedDigitSystemFontOfSize: (CGFloat) size weight: (CGFloat) weight {
    return [self userFixedPitchFontOfSize: size];
}
@end
