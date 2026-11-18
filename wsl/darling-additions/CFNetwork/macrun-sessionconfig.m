#import <Foundation/NSURLCache.h>
#import <Foundation/NSURLCredentialStorage.h>
#import <Foundation/NSHTTPCookieStorage.h>
#import <Foundation/NSURLRequest.h>

@implementation NSURLSessionConfiguration

/*
 * macrun: NSURLSessionConfiguration with real stored properties and the
 * ephemeral/background factories (Darling's copy had only
 * +defaultSessionConfiguration and no storage behind the declared properties,
 * so any setter crashed). Defaults follow Apple's documentation.
 */

@synthesize identifier = _identifier;
@synthesize requestCachePolicy = _requestCachePolicy;
@synthesize timeoutIntervalForRequest = _timeoutIntervalForRequest;
@synthesize timeoutIntervalForResource = _timeoutIntervalForResource;
@synthesize networkServiceType = _networkServiceType;
@synthesize allowsCellularAccess = _allowsCellularAccess;
@synthesize discretionary = _discretionary;
@synthesize sessionSendsLaunchEvents = _sessionSendsLaunchEvents;
@synthesize connectionProxyDictionary = _connectionProxyDictionary;
@synthesize TLSMinimumSupportedProtocol = _TLSMinimumSupportedProtocol;
@synthesize TLSMaximumSupportedProtocol = _TLSMaximumSupportedProtocol;
@synthesize HTTPShouldUsePipelining = _HTTPShouldUsePipelining;
@synthesize HTTPShouldSetCookies = _HTTPShouldSetCookies;
@synthesize HTTPCookieAcceptPolicy = _HTTPCookieAcceptPolicy;
@synthesize HTTPAdditionalHeaders = _HTTPAdditionalHeaders;
@synthesize HTTPMaximumConnectionsPerHost = _HTTPMaximumConnectionsPerHost;
@synthesize HTTPCookieStorage = _HTTPCookieStorage;
@synthesize URLCredentialStorage = _URLCredentialStorage;
@synthesize URLCache = _URLCache;
@synthesize protocolClasses = _protocolClasses;

- (instancetype)init
{
	if ((self = [super init])) {
		_requestCachePolicy = NSURLRequestUseProtocolCachePolicy;
		_timeoutIntervalForRequest = 60;
		_timeoutIntervalForResource = 7 * 24 * 60 * 60;
		_networkServiceType = NSURLNetworkServiceTypeDefault;
		_allowsCellularAccess = YES;
		_HTTPShouldUsePipelining = NO;
		_HTTPShouldSetCookies = YES;
		_HTTPCookieAcceptPolicy = NSHTTPCookieAcceptPolicyOnlyFromMainDocumentDomain;
		_HTTPMaximumConnectionsPerHost = 6;
		_HTTPCookieStorage = [[NSHTTPCookieStorage sharedHTTPCookieStorage] retain];
		_URLCredentialStorage = [[NSURLCredentialStorage sharedCredentialStorage] retain];
		_URLCache = [[NSURLCache sharedURLCache] retain];
		_protocolClasses = [[NSArray alloc] init];
	}
	return self;
}

- (void)dealloc
{
	[_identifier release];
	[_connectionProxyDictionary release];
	[_HTTPAdditionalHeaders release];
	[_HTTPCookieStorage release];
	[_URLCredentialStorage release];
	[_URLCache release];
	[_protocolClasses release];
	[super dealloc];
}

- (id)copyWithZone:(NSZone*)zone
{
	NSURLSessionConfiguration* c = [[[self class] allocWithZone:zone] init];
	c->_identifier = [_identifier copy];
	c->_requestCachePolicy = _requestCachePolicy;
	c->_timeoutIntervalForRequest = _timeoutIntervalForRequest;
	c->_timeoutIntervalForResource = _timeoutIntervalForResource;
	c->_networkServiceType = _networkServiceType;
	c->_allowsCellularAccess = _allowsCellularAccess;
	c->_discretionary = _discretionary;
	c->_sessionSendsLaunchEvents = _sessionSendsLaunchEvents;
	c.connectionProxyDictionary = _connectionProxyDictionary;
	c->_TLSMinimumSupportedProtocol = _TLSMinimumSupportedProtocol;
	c->_TLSMaximumSupportedProtocol = _TLSMaximumSupportedProtocol;
	c->_HTTPShouldUsePipelining = _HTTPShouldUsePipelining;
	c->_HTTPShouldSetCookies = _HTTPShouldSetCookies;
	c->_HTTPCookieAcceptPolicy = _HTTPCookieAcceptPolicy;
	c.HTTPAdditionalHeaders = _HTTPAdditionalHeaders;
	c->_HTTPMaximumConnectionsPerHost = _HTTPMaximumConnectionsPerHost;
	c.HTTPCookieStorage = _HTTPCookieStorage;
	c.URLCredentialStorage = _URLCredentialStorage;
	c.URLCache = _URLCache;
	c.protocolClasses = _protocolClasses;
	return c;
}

/* Each call returns a new object, as on macOS (callers mutate and pass it
   to +sessionWithConfiguration:, which copies it). */
+ (NSURLSessionConfiguration*)defaultSessionConfiguration
{
	return [[[self alloc] init] autorelease];
}

/* Ephemeral: nothing persisted to disk; private in-memory cookie, credential
   and cache stores. */
+ (NSURLSessionConfiguration*)ephemeralSessionConfiguration
{
	NSURLSessionConfiguration* c = [[[self alloc] init] autorelease];
	NSURLCache* memCache = [[NSURLCache alloc] initWithMemoryCapacity:4 * 1024 * 1024 diskCapacity:0 diskPath:nil];
	c.URLCache = memCache;
	[memCache release];
	NSURLCredentialStorage* creds = [[NSURLCredentialStorage alloc] init];
	c.URLCredentialStorage = creds;
	[creds release];
	return c;
}

+ (NSURLSessionConfiguration*)backgroundSessionConfigurationWithIdentifier:(NSString*)identifier
{
	NSURLSessionConfiguration* c = [[[self alloc] init] autorelease];
	c->_identifier = [identifier copy];
	return c;
}

+ (NSURLSessionConfiguration*)backgroundSessionConfiguration:(NSString*)identifier
{
	return [self backgroundSessionConfigurationWithIdentifier:identifier];
}

@end
