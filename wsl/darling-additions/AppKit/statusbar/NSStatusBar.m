/*
 * macrun: NSStatusBar for Cocotron on Linux (Darling), original code.
 * Items are drawn by the status strip in NSStatusItem.m (macrun version).
 * Replaces Cocotron's NSStatusBar.m, which only had a Win32 tray path.
 */
#import <AppKit/AppKit.h>

@interface MacrunStatusStrip : NSObject
+ (void) addItem: (NSStatusItem *) item;
+ (void) removeItem: (NSStatusItem *) item;
@end

@implementation NSStatusBar

static NSStatusBar *_statusBar = nil;

+ (NSStatusBar *) systemStatusBar {
    if (_statusBar == nil)
        _statusBar = [[NSStatusBar alloc] init];
    return _statusBar;
}

- (id) init {
    self = [super init];
    if (self)
        _statusItems = [[NSMutableArray alloc] init];
    return self;
}

- (BOOL) isVertical {
    return NO;
}

/* the strip's height, close to the macOS menu bar */
- (CGFloat) thickness {
    return 24;
}

- (NSStatusItem *) statusItemWithLength: (CGFloat) length {
    NSStatusItem *item = [[NSStatusItem alloc] init];
    [item setLength: length];
    /* kept by the bar, so an app that forgets to retain its item still shows it */
    [_statusItems addObject: item];
    [MacrunStatusStrip addItem: item];
    return [item autorelease];
}

- (void) removeStatusItem: (NSStatusItem *) item {
    if (item == nil)
        return;
    [item retain];
    [MacrunStatusStrip removeItem: item];
    [_statusItems removeObjectIdenticalTo: item];
    [item release];
}

@end
