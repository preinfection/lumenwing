/*
 * macrun: NSStatusItem for Cocotron on Linux (Darling), original code.
 *
 * macOS shows status items in the menu bar. Darling's X server (WSLg/Weston)
 * has no system tray, so every item of the app is drawn in one small
 * borderless "status strip" window at the top-right of the screen, light like
 * the macOS menu bar so template (black) icons read correctly. Clicking an
 * item pops its menu up below it, or sends its action; right-click prefers
 * the menu. Custom views (-setView:) live inside the strip.
 *
 * Replaces Cocotron's NSStatusItem.m, which only implemented the Win32 tray.
 * Debug: LUMENWING_STATUS_OPEN_MENU=<seconds> opens the first item's menu (or
 * performs its click) after that many seconds, for tests without input.
 */
#import <AppKit/AppKit.h>
#import <AppKit/NSStatusItem+Private.h>
#import <objc/runtime.h>
#import <objc/message.h>
#import <AppKit/NSMenuWindow.h>
#import <AppKit/NSDisplay.h>

static const CGFloat kStripHeight = 24;
static const CGFloat kItemPad = 6;
static const CGFloat kStripMargin = 6;

/* ------------------------------------------------------------ declarations */

@interface NSStatusBarButton : NSButton {
    NSStatusItem *_macrunItem; /* not retained: the item owns the button */
    BOOL _appearsDisabled;
}
- (void) _macrunSetItem: (NSStatusItem *) item;
- (BOOL) appearsDisabled;
- (void) setAppearsDisabled: (BOOL) flag;
@end

@interface MacrunStatusStripView : NSView
@end

@interface MacrunStatusStripWindow : NSWindow
@end

@interface MacrunStatusStrip : NSObject
+ (void) addItem: (NSStatusItem *) item;
+ (void) removeItem: (NSStatusItem *) item;
+ (void) setNeedsLayout;
+ (void) layoutNow;
+ (NSArray *) visibleItems;
+ (NSRect) rectOfItem: (NSStatusItem *) item;
+ (NSStatusItem *) highlightedItem;
+ (void) setHighlightedItem: (NSStatusItem *) item;
+ (NSWindow *) window;
+ (void) debugOpenMenu;
+ (void) cancelOpenMenu;
+ (void) menuWatchdog: (NSTimer *) timer;
+ (void) releaseFocusProxy;
@end

/* menu tracking state (status menus are modal: Cocotron's loop runs until a
   mouse-up on X, Return or Escape) */
static NSMenu *gTrackingMenu = nil;
static BOOL gOpeningMenu = NO;       /* inside menuNeedsUpdate:/menuWillOpen: */
static BOOL gCancelBeforeOpen = NO;  /* -cancelTracking called while opening */
static BOOL gMenuHadFocus = NO;
static int gFocusAttempts = 0;
static BOOL gEscapePosted = NO;

@interface NSStatusItem ()
- (NSImage *) _macrunImage;
- (NSString *) _macrunTitle;
- (NSAttributedString *) _macrunAttributedTitle;
- (CGFloat) _macrunWidth;
- (void) _macrunActivateWithEvent: (NSEvent *) event right: (BOOL) right;
- (void) _macrunPopUpMenu: (NSMenu *) menu withEvent: (NSEvent *) event;
- (NSStatusBarButton *) button;
- (BOOL) isVisible;
@end

/* diagnostics go to a file: NSLog output stops reaching stderr once some
   apps finish launching. LUMENWING_STATUS_LOG=1 -> /tmp/macrun-status.log (Linux /tmp) */
static void stripLog(NSString *format, ...) {
    if (getenv("LUMENWING_STATUS_LOG") == NULL && getenv("LUMENWING_STATUS_OPEN_MENU") == NULL)
        return;
    va_list ap;
    va_start(ap, format);
    NSString *line = [[[NSString alloc] initWithFormat: format arguments: ap] autorelease];
    va_end(ap);
    FILE *f = fopen("/Volumes/SystemRoot/tmp/macrun-status.log", "a");
    if (f != NULL) {
        fprintf(f, "%.3f %s\n", [NSDate timeIntervalSinceReferenceDate], [line UTF8String]);
        fclose(f);
    }
}

static char kVisibleKey, kBehaviorKey, kAutosaveKey, kToolTipKey, kButtonKey;

static NSDictionary *titleAttributes(BOOL disabled) {
    NSFont *font = [NSFont menuBarFontOfSize: 0];
    if (font == nil)
        font = [NSFont systemFontOfSize: 13];
    NSColor *color = disabled ? [NSColor colorWithCalibratedWhite: 0.0 alpha: 0.4]
                              : [NSColor blackColor];
    return [NSDictionary dictionaryWithObjectsAndKeys: font, NSFontAttributeName,
                                                       color, NSForegroundColorAttributeName, nil];
}

/* image size fitted to the strip, keeping the aspect ratio */
static NSSize fittedImageSize(NSImage *image) {
    NSSize s = [image size];
    CGFloat maxH = kStripHeight - 6;
    if (s.height <= 0 || s.width <= 0)
        return NSMakeSize(maxH, maxH);
    if (s.height > maxH) {
        s.width = s.width * maxH / s.height;
        s.height = maxH;
    }
    return s;
}

/* ------------------------------------------------------------ the strip */

static MacrunStatusStripWindow *gStripWindow = nil;
static NSMutableArray *gStripItems = nil;    /* display order, left to right */
static BOOL gLayoutPending = NO;
static NSStatusItem *gHighlighted = nil;

@implementation MacrunStatusStrip

+ (void) addItem: (NSStatusItem *) item {
    if (gStripItems == nil)
        gStripItems = [[NSMutableArray alloc] init];
    if ([gStripItems indexOfObjectIdenticalTo: item] == NSNotFound)
        [gStripItems insertObject: item atIndex: 0]; /* newest goes leftmost, as on macOS */
    [self setNeedsLayout];
}

+ (void) removeItem: (NSStatusItem *) item {
    if (gHighlighted == item)
        gHighlighted = nil;
    NSView *view = [item view];
    if ([view superview] != nil)
        [view removeFromSuperview];
    [gStripItems removeObjectIdenticalTo: item];
    [self setNeedsLayout];
}

+ (void) setNeedsLayout {
    if (gLayoutPending)
        return;
    gLayoutPending = YES;
    [self performSelectorOnMainThread: @selector(layoutNow) withObject: nil waitUntilDone: NO];
}

+ (NSArray *) visibleItems {
    NSMutableArray *result = [NSMutableArray array];
    for (NSStatusItem *item in gStripItems)
        if ([item isVisible])
            [result addObject: item];
    return result;
}

+ (NSRect) rectOfItem: (NSStatusItem *) target {
    CGFloat x = kStripMargin;
    for (NSStatusItem *item in [self visibleItems]) {
        CGFloat w = [item _macrunWidth];
        if (item == target)
            return NSMakeRect(x, 0, w, kStripHeight);
        x += w;
    }
    return NSZeroRect;
}

+ (NSWindow *) window {
    return gStripWindow;
}

+ (NSStatusItem *) highlightedItem {
    return gHighlighted;
}

+ (void) setHighlightedItem: (NSStatusItem *) item {
    gHighlighted = item;
    if (gStripWindow != nil) {
        [[gStripWindow contentView] setNeedsDisplay: YES];
        [gStripWindow displayIfNeeded];
    }
}

+ (void) layoutNow {
    gLayoutPending = NO;
    NSArray *items = [self visibleItems];
    stripLog(@"layout %lu item(s), debug env=%s", (unsigned long) [items count], getenv("LUMENWING_STATUS_OPEN_MENU") ?: "(none)");

    if ([items count] == 0) {
        [gStripWindow orderOut: nil];
        return;
    }

    CGFloat width = 2 * kStripMargin;
    for (NSStatusItem *item in items)
        width += [item _macrunWidth];

    NSRect screen = [[NSScreen mainScreen] frame];
    NSRect frame = NSMakeRect(NSMaxX(screen) - width - 12, NSMaxY(screen) - kStripHeight,
                              width, kStripHeight);

    if (gStripWindow == nil) {
        gStripWindow = [[MacrunStatusStripWindow alloc] initWithContentRect: frame
                                                                  styleMask: NSBorderlessWindowMask
                                                                    backing: NSBackingStoreBuffered
                                                                      defer: NO];
        [gStripWindow setReleasedWhenClosed: NO];
        [gStripWindow setLevel: NSStatusWindowLevel];
        [gStripWindow setHidesOnDeactivate: NO];
        [gStripWindow setOpaque: YES];
        [gStripWindow setTitle: @"Status bar"];
        MacrunStatusStripView *view = [[MacrunStatusStripView alloc]
                initWithFrame: NSMakeRect(0, 0, width, kStripHeight)];
        [gStripWindow setContentView: view];
        [view release];
    } else {
        [gStripWindow setFrame: frame display: NO];
    }

    /* place custom views and give buttons their frames */
    NSView *content = [gStripWindow contentView];
    for (NSStatusItem *item in items) {
        NSRect r = [self rectOfItem: item];
        NSView *view = [item view];
        if (view != nil) {
            if ([view superview] != content)
                [content addSubview: view];
            [view setFrame: r];
        }
        NSStatusBarButton *button = objc_getAssociatedObject(item, &kButtonKey);
        if (button != nil)
            [button setFrame: r];
    }

    [content setNeedsDisplay: YES];
    [gStripWindow orderFront: nil];
    [gStripWindow displayIfNeeded];

    static BOOL debugScheduled = NO;
    const char *debug = getenv("LUMENWING_STATUS_OPEN_MENU");
    if (debug != NULL && !debugScheduled) {
        debugScheduled = YES;
        stripLog(@"%lu item(s); will open a menu in %s s", (unsigned long) [items count], debug);
        [self performSelector: @selector(debugOpenMenu) withObject: nil afterDelay: atof(debug)];
    }
}

/* the X window of the open menu, if any */
+ (NSWindow *) openMenuWindow {
    for (NSWindow *w in [NSApp windows])
        if ([w isKindOfClass: [NSMenuWindow class]] && [w isVisible])
            return w;
    return nil;
}

/* end the menu loop the way the Escape key does */
+ (void) cancelOpenMenu {
    if (gTrackingMenu == nil || gEscapePosted)
        return;
    NSWindow *w = [self openMenuWindow];
    unichar esc = 27;
    NSString *chars = [NSString stringWithCharacters: &esc length: 1];
    NSEvent *event = [NSEvent keyEventWithType: NSKeyDown
                                      location: NSZeroPoint
                                 modifierFlags: 0
                                     timestamp: [NSDate timeIntervalSinceReferenceDate]
                                  windowNumber: [w windowNumber]
                                       context: nil
                                    characters: chars
                   charactersIgnoringModifiers: chars
                                     isARepeat: NO
                                       keyCode: 53];
    gEscapePosted = YES;
    [NSApp postEvent: event atStart: NO];
    /* the menu loop sleeps in -runMode:beforeDate: until a source fires (a
       timer doesn't count): stop it so it returns and reads the Escape */
    CFRunLoopStop(CFRunLoopGetCurrent());
    stripLog(@"menu: cancelled");
}

/* WSLg never shows X a click that lands in a Windows app (and X focus doesn't
   change), so a Cocotron menu would wait forever and freeze the app. X does
   see the pointer leave the app's windows (macrun-x11focus.m records it): if
   the pointer has been away from the strip and menu for a few seconds, close
   the menu as an outside click would. LUMENWING_STATUS_MENU_STAYS=1 disables it
   (tests that open menus without a pointer). */
static const NSTimeInterval kMenuAwayTimeout = 3.0;
static NSTimeInterval gMenuOpenedAt = 0;

+ (void) releaseFocusProxy {
}

+ (void) menuWatchdog: (NSTimer *) timer {
    if (gTrackingMenu == nil || getenv("LUMENWING_STATUS_MENU_STAYS") != NULL)
        return;
    id display = [NSDisplay currentDisplay];
    SEL leftAtSel = @selector(macrunPointerLeftAt);
    if (![display respondsToSelector: leftAtSel])
        return;
    double leftAt = ((double (*)(id, SEL)) objc_msgSend)(display, leftAtSel);
    if (leftAt < 0)
        return; /* the pointer is over the strip or the menu */
    NSTimeInterval away = [NSDate timeIntervalSinceReferenceDate] - MAX(leftAt, gMenuOpenedAt);
    if (away > kMenuAwayTimeout) {
        stripLog(@"menu: pointer away for %.1f s", away);
        [self cancelOpenMenu];
    }
}

+ (void) debugOpenMenu {
    NSArray *items = [self visibleItems];
    if ([items count] == 0 || gStripWindow == nil)
        return;
    /* a real left click on the first item, through the event queue, so the app
       sees the same current event as for a user's click */
    NSRect r = [self rectOfItem: [items objectAtIndex: 0]];
    BOOL right = getenv("LUMENWING_STATUS_DEBUG_RIGHT") != NULL;
    NSEvent *click = [NSEvent mouseEventWithType: right ? NSRightMouseDown : NSLeftMouseDown
                                        location: NSMakePoint(NSMidX(r), NSMidY(r))
                                   modifierFlags: 0
                                       timestamp: [[NSApp currentEvent] timestamp]
                                    windowNumber: [gStripWindow windowNumber]
                                         context: nil
                                     eventNumber: 0
                                      clickCount: 1
                                        pressure: 1.0];
    NSEvent *up = [NSEvent mouseEventWithType: right ? NSRightMouseUp : NSLeftMouseUp
                                     location: [click locationInWindow]
                                modifierFlags: 0
                                    timestamp: [click timestamp] + 0.1
                                 windowNumber: [gStripWindow windowNumber]
                                      context: nil
                                  eventNumber: 0
                                   clickCount: 1
                                     pressure: 0.0];
    stripLog(@"debug click on the first item: number=%ld eventWindow=%@ strip=%@ content=%@ windows=%@", (long)[click windowNumber], [click window], gStripWindow, [gStripWindow contentView], [NSApp windows]);
    [NSApp postEvent: click atStart: NO];
    [NSApp postEvent: up atStart: NO];
    /* Posting from a timer does not wake Cocotron's X11 event source. */
    CFRunLoopStop(CFRunLoopGetCurrent());
}

@end

@implementation MacrunStatusStripWindow

- (BOOL) canBecomeKeyWindow {
    return NO;
}

- (BOOL) canBecomeMainWindow {
    return NO;
}

@end

@implementation MacrunStatusStripView

- (BOOL) isOpaque {
    return YES;
}

- (BOOL) acceptsFirstMouse: (NSEvent *) event {
    return YES;
}

- (void) drawRect: (NSRect) dirty {
    NSRect bounds = [self bounds];
    [[NSColor colorWithCalibratedWhite: 0.93 alpha: 1.0] set];
    NSRectFill(bounds);
    [[NSColor colorWithCalibratedWhite: 0.72 alpha: 1.0] set];
    NSRectFill(NSMakeRect(0, 0, NSWidth(bounds), 1));

    for (NSStatusItem *item in [MacrunStatusStrip visibleItems]) {
        NSRect r = [MacrunStatusStrip rectOfItem: item];
        BOOL highlighted = (item == [MacrunStatusStrip highlightedItem]);
        [item drawStatusBarBackgroundInRect: r withHighlight: highlighted];
        if ([item view] != nil)
            continue; /* the view draws itself */

        BOOL disabled = ![item isEnabled] || [[item button] appearsDisabled];
        CGFloat x = NSMinX(r) + kItemPad;
        NSImage *image = [item _macrunImage];
        if (highlighted && [item alternateImage] != nil)
            image = [item alternateImage];
        if (image != nil) {
            NSSize s = fittedImageSize(image);
            NSRect ir = NSMakeRect(x, floor((kStripHeight - s.height) / 2), s.width, s.height);
            [image drawInRect: ir
                     fromRect: NSZeroRect
                    operation: NSCompositeSourceOver
                     fraction: disabled ? 0.4 : 1.0];
            x += s.width + 4;
        }
        NSAttributedString *title = [item _macrunAttributedTitle];
        if ([title length] > 0) {
            NSSize ts = [title size];
            [title drawAtPoint: NSMakePoint(x, floor((kStripHeight - ts.height) / 2))];
        }
    }
}

- (NSStatusItem *) itemAtPoint: (NSPoint) p {
    for (NSStatusItem *item in [MacrunStatusStrip visibleItems])
        if (NSPointInRect(p, [MacrunStatusStrip rectOfItem: item]))
            return item;
    return nil;
}

/* Press highlights; release activates (opens the menu or sends the action).
   Opening on release keeps the click's own mouse-up out of the menu's
   tracking loop, which would otherwise close the menu straight away. */
static NSStatusItem *gPressed = nil;

- (NSStatusItem *) itemForEvent: (NSEvent *) event {
    return [self itemAtPoint: [self convertPoint: [event locationInWindow] fromView: nil]];
}

- (void) mouseDown: (NSEvent *) event {
    gPressed = [self itemForEvent: event];
    stripLog(@"press %@ item %p", NSStringFromPoint([event locationInWindow]), gPressed);
    if (gPressed != nil)
        [MacrunStatusStrip setHighlightedItem: gPressed];
}

- (void) rightMouseDown: (NSEvent *) event {
    [self mouseDown: event];
}

- (void) finishClick: (NSEvent *) event right: (BOOL) right {
    NSStatusItem *pressed = gPressed;
    gPressed = nil;
    [MacrunStatusStrip setHighlightedItem: nil];
    if (pressed != nil && [self itemForEvent: event] == pressed)
        [pressed _macrunActivateWithEvent: event right: right];
}

- (void) mouseUp: (NSEvent *) event {
    [self finishClick: event right: NO];
}

- (void) rightMouseUp: (NSEvent *) event {
    [self finishClick: event right: YES];
}

@end

/* ------------------------------------------------------------ button */

@implementation NSStatusBarButton

- (void) _macrunSetItem: (NSStatusItem *) item {
    _macrunItem = item;
}

- (BOOL) appearsDisabled {
    return _appearsDisabled;
}

- (void) setAppearsDisabled: (BOOL) flag {
    _appearsDisabled = flag;
    [MacrunStatusStrip setNeedsLayout];
}

/* the button lives in the strip window (apps anchor popovers to it) */
- (NSWindow *) window {
    return [MacrunStatusStrip window];
}

- (void) setImage: (NSImage *) image {
    [super setImage: image];
    [MacrunStatusStrip setNeedsLayout];
}

- (void) setAlternateImage: (NSImage *) image {
    [super setAlternateImage: image];
    [MacrunStatusStrip setNeedsLayout];
}

- (void) setTitle: (NSString *) title {
    [super setTitle: title];
    [MacrunStatusStrip setNeedsLayout];
}

- (void) setAttributedTitle: (NSAttributedString *) title {
    [super setAttributedTitle: title];
    [MacrunStatusStrip setNeedsLayout];
}

- (void) performClick: (id) sender {
    NSRect r = [MacrunStatusStrip rectOfItem: _macrunItem];
    NSEvent *event = [NSEvent mouseEventWithType: NSLeftMouseDown
                                        location: r.origin
                                   modifierFlags: 0
                                       timestamp: [NSDate timeIntervalSinceReferenceDate]
                                    windowNumber: [[MacrunStatusStrip window] windowNumber]
                                         context: nil
                                     eventNumber: 0
                                      clickCount: 1
                                        pressure: 1.0];
    [_macrunItem _macrunActivateWithEvent: event right: NO];
}

@end

/* ------------------------------------------------------------ the item */

@implementation NSStatusItem

- (id) init {
    self = [super init];
    if (self) {
        _enabled = YES;
        _highlightMode = YES;
        _length = NSVariableStatusItemLength;
        _actionMask = NSLeftMouseUpMask;
    }
    return self;
}

- (void) dealloc {
    [MacrunStatusStrip removeItem: self];
    NSStatusBarButton *button = objc_getAssociatedObject(self, &kButtonKey);
    [button _macrunSetItem: nil];
    objc_setAssociatedObject(self, &kButtonKey, nil, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    [_image release];
    [_alternateImage release];
    [_title release];
    [_atrTitle release];
    [_view release];
    [_menu release];
    [super dealloc];
}

- (NSStatusBar *) statusBar {
    return [NSStatusBar systemStatusBar];
}

/* actions */

- (SEL) action {
    return _action;
}

- (void) setAction: (SEL) action {
    _action = action;
}

- (SEL) doubleAction {
    return _doubleAction;
}

- (void) setDoubleAction: (SEL) action {
    _doubleAction = action;
}

- (id) target {
    return _target;
}

- (void) setTarget: (id) target {
    _target = target;
}

- (NSInteger) sendActionOn: (NSInteger) mask {
    NSInteger previous = _actionMask;
    _actionMask = mask;
    NSStatusBarButton *button = [self button];
    if ([button respondsToSelector: @selector(sendActionOn:)])
        [button sendActionOn: mask];
    return previous;
}

/* content */

- (NSImage *) image {
    return _image;
}

- (void) setImage: (NSImage *) image {
    [image retain];
    [_image release];
    _image = image;
    [MacrunStatusStrip setNeedsLayout];
}

- (NSImage *) alternateImage {
    return _alternateImage;
}

- (void) setAlternateImage: (NSImage *) image {
    [image retain];
    [_alternateImage release];
    _alternateImage = image;
    [MacrunStatusStrip setNeedsLayout];
}

- (NSString *) title {
    return _title;
}

- (void) setTitle: (NSString *) title {
    title = [title copy];
    [_title release];
    _title = title;
    [MacrunStatusStrip setNeedsLayout];
}

- (NSAttributedString *) attributedTitle {
    return _atrTitle;
}

- (void) setAttributedTitle: (NSAttributedString *) title {
    title = [title copy];
    [_atrTitle release];
    _atrTitle = title;
    [MacrunStatusStrip setNeedsLayout];
}

- (NSString *) toolTip {
    return objc_getAssociatedObject(self, &kToolTipKey);
}

- (void) setToolTip: (NSString *) toolTip {
    objc_setAssociatedObject(self, &kToolTipKey, toolTip, OBJC_ASSOCIATION_COPY_NONATOMIC);
}

- (NSView *) view {
    return _view;
}

- (void) setView: (NSView *) view {
    if (view == _view)
        return;
    if ([_view superview] != nil)
        [_view removeFromSuperview];
    [view retain];
    [_view release];
    _view = view;
    [MacrunStatusStrip setNeedsLayout];
}

- (NSMenu *) menu {
    return _menu;
}

- (void) setMenu: (NSMenu *) menu {
    [menu retain];
    [_menu release];
    _menu = menu;
}

/* state */

- (BOOL) highlightMode {
    return _highlightMode;
}

- (void) setHighlightMode: (BOOL) flag {
    _highlightMode = flag;
}

- (BOOL) isEnabled {
    return _enabled;
}

- (void) setEnabled: (BOOL) flag {
    _enabled = flag;
    [MacrunStatusStrip setNeedsLayout];
}

- (CGFloat) length {
    return _length;
}

- (void) setLength: (CGFloat) len {
    _length = len;
    [MacrunStatusStrip setNeedsLayout];
}

- (BOOL) isVisible {
    NSNumber *v = objc_getAssociatedObject(self, &kVisibleKey);
    return v == nil ? YES : [v boolValue];
}

- (void) setVisible: (BOOL) flag {
    objc_setAssociatedObject(self, &kVisibleKey, [NSNumber numberWithBool: flag], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    [MacrunStatusStrip setNeedsLayout];
}

- (NSUInteger) behavior {
    return [objc_getAssociatedObject(self, &kBehaviorKey) unsignedIntegerValue];
}

- (void) setBehavior: (NSUInteger) behavior {
    objc_setAssociatedObject(self, &kBehaviorKey, [NSNumber numberWithUnsignedInteger: behavior], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

- (NSString *) autosaveName {
    return objc_getAssociatedObject(self, &kAutosaveKey);
}

- (void) setAutosaveName: (NSString *) name {
    objc_setAssociatedObject(self, &kAutosaveKey, name, OBJC_ASSOCIATION_COPY_NONATOMIC);
}

/* the modern API: an NSStatusBarButton whose image/title the strip shows */
- (NSStatusBarButton *) button {
    NSStatusBarButton *button = objc_getAssociatedObject(self, &kButtonKey);
    if (button == nil && _view == nil) {
        button = [[NSStatusBarButton alloc] initWithFrame: [MacrunStatusStrip rectOfItem: self]];
        [button setTitle: @""];
        [button setBordered: NO];
        [button _macrunSetItem: self];
        objc_setAssociatedObject(self, &kButtonKey, button, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        [button release];
    }
    return button;
}

/* what the strip draws: the item's own content, else the button's */

- (NSImage *) _macrunImage {
    if (_image != nil)
        return _image;
    return [objc_getAssociatedObject(self, &kButtonKey) image];
}

- (NSString *) _macrunTitle {
    if ([_title length] > 0)
        return _title;
    return [objc_getAssociatedObject(self, &kButtonKey) title];
}

- (NSAttributedString *) _macrunAttributedTitle {
    BOOL disabled = !_enabled || [objc_getAssociatedObject(self, &kButtonKey) appearsDisabled];
    if ([_atrTitle length] > 0)
        return _atrTitle;
    NSString *title = [self _macrunTitle];
    if ([title length] == 0)
        return nil;
    return [[[NSAttributedString alloc] initWithString: title attributes: titleAttributes(disabled)] autorelease];
}

- (CGFloat) _macrunWidth {
    if (_length == NSSquareStatusItemLength)
        return kStripHeight;
    if (_length > 0)
        return _length;
    if (_view != nil)
        return NSWidth([_view frame]);
    CGFloat w = 0;
    NSImage *image = [self _macrunImage];
    if (image != nil)
        w += fittedImageSize(image).width;
    NSAttributedString *title = [self _macrunAttributedTitle];
    if ([title length] > 0)
        w += (image != nil ? 4 : 0) + ceil([title size].width);
    if (w < 12)
        w = 12;
    return w + 2 * kItemPad;
}

/* clicks: a menu wins (as on macOS); right-click prefers the menu */

- (void) _macrunActivateWithEvent: (NSEvent *) event right: (BOOL) right {
    if (!_enabled)
        return;
    NSStatusBarButton *button = objc_getAssociatedObject(self, &kButtonKey);
    SEL action = _action ? _action : [button action];
    id target = _action ? _target : [button target];
    stripLog(@"activate right=%d action=%@ target=%@ menu=%@", right, NSStringFromSelector(action), target, _menu);
    if ([event clickCount] == 2 && _doubleAction)
        action = _doubleAction, target = _target;

    if (_menu != nil && (right || action == NULL)) {
        [self _macrunPopUpMenu: _menu withEvent: event];
        return;
    }
    if (action != NULL) {
        [MacrunStatusStrip setHighlightedItem: self];
        [NSApp sendAction: action to: target from: button != nil ? (id) button : (id) self];
        [MacrunStatusStrip setHighlightedItem: nil];
        return;
    }
}

- (void) _macrunPopUpMenu: (NSMenu *) menu withEvent: (NSEvent *) event {
    NSWindow *strip = [MacrunStatusStrip window];
    if (menu == nil || strip == nil)
        return;
    NSRect r = [MacrunStatusStrip rectOfItem: self];
    if (gTrackingMenu != nil)
        return; /* one status menu at a time */
    id delegate = [menu delegate];
    gOpeningMenu = YES;
    gCancelBeforeOpen = NO;
    @try {
        if ([delegate respondsToSelector: @selector(menuNeedsUpdate:)])
            [delegate menuNeedsUpdate: menu];
        if ([delegate respondsToSelector: @selector(menuWillOpen:)])
            [delegate menuWillOpen: menu];
    } @catch (NSException *e) {
        stripLog(@"menu delegate failed: %@: %@", [e name], [e reason]);
    }
    gOpeningMenu = NO;
    if (gCancelBeforeOpen) {
        /* the app cancelled from menuWillOpen: (e.g. to show its own UI) */
        stripLog(@"menu: cancelled by the app before opening");
        if ([delegate respondsToSelector: @selector(menuDidClose:)])
            [delegate menuDidClose: menu];
        return;
    }

    [MacrunStatusStrip setHighlightedItem: self];
    /* anchor the menu's top-left at the item's bottom-left */
    NSEvent *anchored = [NSEvent mouseEventWithType: NSLeftMouseDown
                                           location: NSMakePoint(NSMinX(r), NSMinY(r))
                                      modifierFlags: event ? [event modifierFlags] : 0
                                          timestamp: event ? [event timestamp] : [NSDate timeIntervalSinceReferenceDate]
                                       windowNumber: [strip windowNumber]
                                            context: nil
                                        eventNumber: 0
                                         clickCount: 1
                                           pressure: 1.0];
    stripLog(@"menu: %lu item(s) at %@", (unsigned long) [[menu itemArray] count], NSStringFromRect(r));

    gTrackingMenu = menu;
    gMenuOpenedAt = [NSDate timeIntervalSinceReferenceDate];
    gMenuHadFocus = NO;
    gFocusAttempts = 0;
    gEscapePosted = NO;
    NSTimer *watchdog = [NSTimer timerWithTimeInterval: 0.25
                                                target: [MacrunStatusStrip class]
                                              selector: @selector(menuWatchdog:)
                                              userInfo: nil
                                               repeats: YES];
    [[NSRunLoop currentRunLoop] addTimer: watchdog forMode: NSEventTrackingRunLoopMode];
    [[NSRunLoop currentRunLoop] addTimer: watchdog forMode: NSDefaultRunLoopMode];
    @try {
        [NSMenu popUpContextMenu: menu withEvent: anchored forView: [strip contentView]];
    } @catch (NSException *e) {
        stripLog(@"menu failed: %@: %@\n%@", [e name], [e reason], [[e callStackSymbols] componentsJoinedByString: @"\n"]);
    }
    [watchdog invalidate];
    [MacrunStatusStrip releaseFocusProxy];
    gTrackingMenu = nil;
    stripLog(@"menu closed");
    [MacrunStatusStrip setHighlightedItem: nil];

    if ([delegate respondsToSelector: @selector(menuDidClose:)])
        [delegate menuDidClose: menu];
}

- (void) popUpStatusItemMenu: (NSMenu *) menu {
    [self _macrunPopUpMenu: menu withEvent: nil];
}

- (void) _showContextMenu {
    [self _macrunPopUpMenu: _menu withEvent: nil];
}

- (void) drawStatusBarBackgroundInRect: (NSRect) rect withHighlight: (BOOL) highlight {
    if (highlight && _highlightMode) {
        [[NSColor colorWithCalibratedWhite: 0.0 alpha: 0.16] set];
        [[NSBezierPath bezierPathWithRect: NSInsetRect(rect, 1, 2)] fill];
    }
}

@end

/* ------------------------------------------------------------ NSMenu */

/* -cancelTracking (documented NSMenu API, missing in Cocotron): closes an open
   status menu; called from menuWillOpen: it stops the menu from opening. */
@implementation NSMenu (MacrunCancelTracking)

- (void) cancelTracking {
    if (gOpeningMenu)
        gCancelBeforeOpen = YES;
    else
        [MacrunStatusStrip cancelOpenMenu];
}

- (void) cancelTrackingWithoutAnimation {
    [self cancelTracking];
}

@end
