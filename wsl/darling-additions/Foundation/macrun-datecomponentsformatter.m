/* Original duration formatting for Darling. English unit names are currently
 * used; calendar-dependent year/month conversion and spell-out are unsupported. */
#import <Foundation/NSDateComponentsFormatter.h>
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <math.h>
static char macrunDurationOptions;
static NSMutableDictionary *durationOptions(id self) {
    NSMutableDictionary *options = objc_getAssociatedObject(self, &macrunDurationOptions);
    if (!options) {
        options = [NSMutableDictionary dictionary];
        objc_setAssociatedObject(self, &macrunDurationOptions, options, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    }
    return options;
}
@implementation NSDateComponentsFormatter
#define OPTION(type, getter, setter, fallback) \
- (type)getter { id n = [durationOptions(self) objectForKey: @#getter]; return n ? (type)[n integerValue] : (fallback); } \
- (void)setter:(type)v { [durationOptions(self) setObject:[NSNumber numberWithInteger:v] forKey:@#getter]; }
OPTION(NSInteger, unitsStyle, setUnitsStyle, 0)
OPTION(NSUInteger, allowedUnits, setAllowedUnits, NSCalendarUnitDay|NSCalendarUnitHour|NSCalendarUnitMinute|NSCalendarUnitSecond)
OPTION(NSInteger, maximumUnitCount, setMaximumUnitCount, 0)
OPTION(NSUInteger, zeroFormattingBehavior, setZeroFormattingBehavior, 1)
OPTION(BOOL, allowsFractionalUnits, setAllowsFractionalUnits, NO)
OPTION(BOOL, includesApproximationPhrase, setIncludesApproximationPhrase, NO)
OPTION(BOOL, includesTimeRemainingPhrase, setIncludesTimeRemainingPhrase, NO)
#undef OPTION
- (NSString *)stringFromTimeInterval:(NSTimeInterval)interval {
    if (!isfinite(interval) || fabs(interval) > 1e15) return nil;
    NSInteger style = [self unitsStyle];
    if (style < 0 || style > 5 || style == 4) return nil;
    const NSUInteger units[] = {NSCalendarUnitWeekOfMonth,NSCalendarUnitDay,NSCalendarUnitHour,NSCalendarUnitMinute,NSCalendarUnitSecond};
    const double seconds[] = {604800,86400,3600,60,1};
    const char *singular[] = {"week","day","hour","minute","second"};
    const char *abbrev[] = {"w","d","h","m","s"};
    const char *shorts[] = {"wk","day","hr","min","sec"};
    NSUInteger allowed = [self allowedUnits];
    if (!allowed || (allowed & (NSCalendarUnitYear|NSCalendarUnitMonth))) return nil;
    double remaining = fabs(interval);
    NSMutableArray *parts = [NSMutableArray array];
    int last = -1;
    for (int i=0;i<5;i++) if (allowed & units[i]) last=i;
    if (last<0) return nil;
    for (int i=0;i<5;i++) {
        if (!(allowed & units[i])) continue;
        double value = floor(remaining/seconds[i]);
        if (i==last && [self allowsFractionalUnits]) value=remaining/seconds[i];
        remaining -= floor(value)*seconds[i];
        BOOL positional = style==0;
        if (value==0 && !([parts count] && positional) && i!=last) continue;
        if (value==0 && [parts count] && !positional) continue;
        NSString *number = value==floor(value) ? [NSString stringWithFormat:@"%.0f",value] : [NSString stringWithFormat:@"%g",value];
        if (positional) {
            if ([parts count]) number=[NSString stringWithFormat:@"%02.0f",value];
            [parts addObject:number];
        } else if (style==3) {
            [parts addObject:[NSString stringWithFormat:@"%@ %s%s",number,singular[i],value==1?"":"s"]];
        } else if (style==2) {
            [parts addObject:[NSString stringWithFormat:@"%@ %s",number,shorts[i]]];
        } else {
            [parts addObject:[NSString stringWithFormat:@"%@%s",number,abbrev[i]]];
        }
        if ([self maximumUnitCount]>0 && [parts count]>=(NSUInteger)[self maximumUnitCount]) break;
    }
    NSString *result=[parts componentsJoinedByString:style==0?@":":style==5?@" ":@", "];
    if (interval<0) result=[@"-" stringByAppendingString:result];
    if ([self includesApproximationPhrase]) result=[@"About " stringByAppendingString:result];
    if ([self includesTimeRemainingPhrase]) result=[result stringByAppendingString:@" remaining"];
    return result;
}
- (NSString *)stringForObjectValue:(id)value {
    return [value isKindOfClass:[NSNumber class]] ? [self stringFromTimeInterval:[value doubleValue]] : nil;
}
- (id)copyWithZone:(NSZone *)zone {
    id copy=[[[self class] allocWithZone:zone] init];
    objc_setAssociatedObject(copy,&macrunDurationOptions,[NSMutableDictionary dictionaryWithDictionary:durationOptions(self)],OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return copy;
}
@end
