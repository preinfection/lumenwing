/*
 * macrun: power/thermal state API on NSProcessInfo for Darling's Foundation.
 * Included at the end of foundation/src/NSProcessInfo.m.
 *
 * Darling can't see the host's power settings, so Low Power Mode is reported
 * off and the thermal state nominal; the notifications exist so apps can
 * observe them (they are never posted).
 */
#import <Foundation/NSProcessInfo.h>
#import <Foundation/NSString.h>

FOUNDATION_EXPORT NSString* const NSProcessInfoPowerStateDidChangeNotification;
FOUNDATION_EXPORT NSString* const NSProcessInfoThermalStateDidChangeNotification;

NSString* const NSProcessInfoPowerStateDidChangeNotification = @"NSProcessInfoPowerStateDidChangeNotification";
NSString* const NSProcessInfoThermalStateDidChangeNotification = @"NSProcessInfoThermalStateDidChangeNotification";

@interface NSProcessInfo (MacrunPowerState)
- (BOOL)isLowPowerModeEnabled;
- (NSInteger)thermalState;
@end

@implementation NSProcessInfo (MacrunPowerState)

- (BOOL)isLowPowerModeEnabled
{
	return NO;
}

/* NSProcessInfoThermalStateNominal */
- (NSInteger)thermalState
{
	return 0;
}

@end
