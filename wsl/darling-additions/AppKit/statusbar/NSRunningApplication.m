/*
 * macrun: NSRunningApplication for Cocotron on Darling, original code.
 *
 * Darling's class was a dummy, and -[NSWorkspace runningApplications] returned
 * an empty array, so apps that look for themselves among the running apps
 * (Flycut: "is the active app me?") could never find an answer. A process
 * under Darling can only describe itself, so the current application is the
 * one instance; its properties come from the main bundle and the process.
 *
 * Active state: the app is active if one of its windows is (Cocotron's
 * -[NSApplication isActive]) or it has been activated through
 * -activateIgnoringOtherApps: / -activateWithOptions: (menu-bar apps have no
 * key window to make them active otherwise).
 */
#import <AppKit/AppKit.h>
#import <AppKit/NSRunningApplication.h>
#include <unistd.h>
#include <signal.h>

static BOOL gMacrunActivated = NO;

BOOL MacrunAppIsActive(void) {
    return gMacrunActivated || [NSApp isActive];
}

/* called by -[NSApplication activateIgnoringOtherApps:] and -deactivate */
void MacrunSetAppActive(BOOL flag) {
    if (flag == gMacrunActivated)
        return;
    NSNotificationCenter *center = [NSNotificationCenter defaultCenter];
    if (flag) {
        [center postNotificationName: NSApplicationWillBecomeActiveNotification object: NSApp];
        gMacrunActivated = YES;
        [center postNotificationName: NSApplicationDidBecomeActiveNotification object: NSApp];
    } else {
        [center postNotificationName: NSApplicationWillResignActiveNotification object: NSApp];
        gMacrunActivated = NO;
        [center postNotificationName: NSApplicationDidResignActiveNotification object: NSApp];
    }
}

static NSDate *gLaunchDate = nil;

@implementation NSRunningApplication

+ (void) initialize {
    if (self == [NSRunningApplication class] && gLaunchDate == nil)
        gLaunchDate = [[NSDate alloc] init]; /* first use, close to launch */
}

+ (NSRunningApplication *) currentApplication {
    static NSRunningApplication *current = nil;
    if (current == nil)
        current = [[NSRunningApplication alloc] init];
    return current;
}

+ (NSArray<NSRunningApplication *> *) runningApplicationsWithBundleIdentifier: (NSString *) bundleIdentifier {
    NSRunningApplication *me = [self currentApplication];
    if (bundleIdentifier != nil && [bundleIdentifier isEqualToString: [me bundleIdentifier]])
        return [NSArray arrayWithObject: me];
    return [NSArray array];
}

+ (NSRunningApplication *) runningApplicationWithProcessIdentifier: (pid_t) pid {
    NSRunningApplication *me = [self currentApplication];
    return pid == [me processIdentifier] ? me : nil;
}

+ (void) terminateAutomaticallyTerminableApplications {
}

/* identity */

- (NSString *) bundleIdentifier {
    return [[NSBundle mainBundle] bundleIdentifier];
}

- (NSURL *) bundleURL {
    return [[NSBundle mainBundle] bundleURL];
}

- (NSURL *) executableURL {
    return [[NSBundle mainBundle] executableURL];
}

- (NSInteger) executableArchitecture {
    return 0x01000007; /* NSBundleExecutableArchitectureX86_64 */
}

- (NSString *) localizedName {
    NSDictionary *info = [[NSBundle mainBundle] localizedInfoDictionary];
    NSString *name = [info objectForKey: @"CFBundleDisplayName"];
    if (name == nil)
        name = [[NSBundle mainBundle] objectForInfoDictionaryKey: @"CFBundleDisplayName"];
    if (name == nil)
        name = [[NSBundle mainBundle] objectForInfoDictionaryKey: @"CFBundleName"];
    if (name == nil)
        name = [[NSProcessInfo processInfo] processName];
    return name;
}

- (pid_t) processIdentifier {
    return getpid();
}

- (NSDate *) launchDate {
    return gLaunchDate;
}

- (NSImage *) icon {
    return [NSApp applicationIconImage];
}

- (NSApplicationActivationPolicy) activationPolicy {
    NSBundle *bundle = [NSBundle mainBundle];
    if ([[bundle objectForInfoDictionaryKey: @"LSBackgroundOnly"] boolValue])
        return NSApplicationActivationPolicyProhibited;
    if ([[bundle objectForInfoDictionaryKey: @"LSUIElement"] boolValue])
        return NSApplicationActivationPolicyAccessory;
    return NSApplicationActivationPolicyRegular;
}

/* state */

- (BOOL) isActive {
    return MacrunAppIsActive();
}

- (BOOL) isHidden {
    return [NSApp isHidden];
}

- (BOOL) isFinishedLaunching {
    return YES;
}

- (BOOL) isTerminated {
    return NO;
}

- (BOOL) ownsMenuBar {
    return MacrunAppIsActive() && [self activationPolicy] == NSApplicationActivationPolicyRegular;
}

/* actions */

- (BOOL) activateWithOptions: (NSUInteger) options {
    [NSApp activateIgnoringOtherApps: YES];
    return YES;
}

- (BOOL) hide {
    [NSApp hide: nil];
    return YES;
}

- (BOOL) unhide {
    [NSApp unhide: nil];
    return YES;
}

- (BOOL) terminate {
    [NSApp terminate: nil];
    return YES;
}

- (BOOL) forceTerminate {
    kill(getpid(), SIGKILL);
    return YES;
}

- (NSString *) description {
    return [NSString stringWithFormat: @"<NSRunningApplication %p: %@ (%@) pid %d>", self,
                                       [self localizedName], [self bundleIdentifier], [self processIdentifier]];
}

@end

/* NSWorkspace's views of the running apps */
@implementation NSWorkspace (MacrunRunningApplications)

- (NSRunningApplication *) frontmostApplication {
    return MacrunAppIsActive() ? [NSRunningApplication currentApplication] : nil;
}

- (NSRunningApplication *) menuBarOwningApplication {
    return [self frontmostApplication];
}

@end
