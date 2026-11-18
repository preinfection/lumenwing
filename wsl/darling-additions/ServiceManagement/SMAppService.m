/*
 * macrun: SMAppService (macOS 13 login items / agents / daemons API) for
 * Darling's ServiceManagement.framework.
 *
 * Darling has no login-session launchd to register with, so registration is
 * recorded in the user's preferences (domain com.apple.ServiceManagement.macrun)
 * and reported back faithfully through -status. Nothing is launched at login.
 */
#import <Foundation/Foundation.h>

typedef NS_ENUM(NSInteger, SMAppServiceStatus) {
	SMAppServiceStatusNotRegistered = 0,
	SMAppServiceStatusEnabled = 1,
	SMAppServiceStatusRequiresApproval = 2,
	SMAppServiceStatusNotFound = 3,
};

static NSString* const kMacrunSMDomain = @"com.apple.ServiceManagement.macrun";

@interface SMAppService : NSObject {
	NSString* _kind;
	NSString* _name;
}
+ (instancetype)mainAppService;
+ (instancetype)agentServiceWithPlistName:(NSString*)plistName;
+ (instancetype)daemonServiceWithPlistName:(NSString*)plistName;
+ (instancetype)loginItemServiceWithIdentifier:(NSString*)identifier;
+ (SMAppServiceStatus)statusForLegacyURL:(NSURL*)url;
+ (void)openSystemSettingsLoginItems;
- (BOOL)registerAndReturnError:(NSError**)error;
- (BOOL)unregisterAndReturnError:(NSError**)error;
- (void)unregisterWithCompletionHandler:(void (^)(NSError* error))handler;
@property (readonly) SMAppServiceStatus status;
@end

@implementation SMAppService

- (instancetype)initWithKind:(NSString*)kind name:(NSString*)name
{
	if ((self = [super init])) {
		_kind = [kind copy];
		_name = [name copy];
	}
	return self;
}

- (void)dealloc
{
	[_kind release];
	[_name release];
	[super dealloc];
}

+ (instancetype)mainAppService
{
	NSString* ident = [[NSBundle mainBundle] bundleIdentifier];
	return [[[self alloc] initWithKind:@"main" name:ident ? ident : @"unknown"] autorelease];
}

+ (instancetype)agentServiceWithPlistName:(NSString*)plistName
{
	return [[[self alloc] initWithKind:@"agent" name:plistName] autorelease];
}

+ (instancetype)daemonServiceWithPlistName:(NSString*)plistName
{
	return [[[self alloc] initWithKind:@"daemon" name:plistName] autorelease];
}

+ (instancetype)loginItemServiceWithIdentifier:(NSString*)identifier
{
	return [[[self alloc] initWithKind:@"loginitem" name:identifier] autorelease];
}

+ (SMAppServiceStatus)statusForLegacyURL:(NSURL*)url
{
	return SMAppServiceStatusNotRegistered;
}

+ (void)openSystemSettingsLoginItems
{
	NSLog(@"SMAppService: there is no System Settings login-items pane under Darling");
}

- (NSString*)key
{
	return [NSString stringWithFormat:@"%@:%@", _kind, _name];
}

/* The service's file must exist inside the app bundle (as on macOS). */
- (BOOL)exists
{
	NSBundle* b = [NSBundle mainBundle];
	NSString* path = nil;
	if ([_kind isEqualToString:@"main"])
		return YES;
	if ([_kind isEqualToString:@"agent"])
		path = [[b bundlePath] stringByAppendingPathComponent:[@"Contents/Library/LaunchAgents" stringByAppendingPathComponent:_name]];
	else if ([_kind isEqualToString:@"daemon"])
		path = [[b bundlePath] stringByAppendingPathComponent:[@"Contents/Library/LaunchDaemons" stringByAppendingPathComponent:_name]];
	else {
		NSString* dir = [[b bundlePath] stringByAppendingPathComponent:@"Contents/Library/LoginItems"];
		for (NSString* item in [[NSFileManager defaultManager] contentsOfDirectoryAtPath:dir error:NULL]) {
			NSBundle* helper = [NSBundle bundleWithPath:[dir stringByAppendingPathComponent:item]];
			if ([[helper bundleIdentifier] isEqualToString:_name])
				return YES;
		}
		return NO;
	}
	return [[NSFileManager defaultManager] fileExistsAtPath:path];
}

- (NSMutableDictionary*)registry
{
	CFPropertyListRef v = CFPreferencesCopyAppValue(CFSTR("Registered"), (CFStringRef) kMacrunSMDomain);
	NSMutableDictionary* d = [NSMutableDictionary dictionary];
	if (v && CFGetTypeID(v) == CFDictionaryGetTypeID())
		[d addEntriesFromDictionary:(NSDictionary*) v];
	if (v)
		CFRelease(v);
	return d;
}

- (void)saveRegistry:(NSDictionary*)d
{
	CFPreferencesSetAppValue(CFSTR("Registered"), (CFPropertyListRef) d, (CFStringRef) kMacrunSMDomain);
	CFPreferencesAppSynchronize((CFStringRef) kMacrunSMDomain);
}

- (SMAppServiceStatus)status
{
	if (![self exists])
		return SMAppServiceStatusNotFound;
	return [[self registry] objectForKey:[self key]] ? SMAppServiceStatusEnabled : SMAppServiceStatusNotRegistered;
}

- (NSError*)notFoundError
{
	/* kSMErrorJobNotFound */
	return [NSError errorWithDomain:@"SMAppServiceErrorDomain" code:113
		userInfo:@{ NSLocalizedDescriptionKey: @"The service could not be found in the app bundle." }];
}

- (BOOL)registerAndReturnError:(NSError**)error
{
	if (![self exists]) {
		if (error) *error = [self notFoundError];
		return NO;
	}
	NSMutableDictionary* d = [self registry];
	[d setObject:[NSDate date] forKey:[self key]];
	[self saveRegistry:d];
	return YES;
}

- (BOOL)unregisterAndReturnError:(NSError**)error
{
	NSMutableDictionary* d = [self registry];
	if (![d objectForKey:[self key]]) {
		/* kSMErrorJobNotFound, as on macOS when it wasn't registered */
		if (error) *error = [self notFoundError];
		return NO;
	}
	[d removeObjectForKey:[self key]];
	[self saveRegistry:d];
	return YES;
}

- (void)unregisterWithCompletionHandler:(void (^)(NSError* error))handler
{
	NSError* err = nil;
	[self unregisterAndReturnError:&err];
	if (handler) {
		void (^h)(NSError*) = [handler copy];
		[err retain];
		dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
			h(err);
			[err release];
			[h release];
		});
	}
}

- (NSString*)description
{
	return [NSString stringWithFormat:@"<SMAppService %p %@ %@ status=%ld>", self, _kind, _name, (long) [self status]];
}

@end
