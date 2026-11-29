// Minimal AppKit app used to test whether Darling can show a Mac window.
// Uses only AppKit + Foundation. Logs when the window is on screen.
#import <AppKit/AppKit.h>

@interface Delegate : NSObject <NSApplicationDelegate>
@property (strong) NSWindow *window;
@end

@implementation Delegate
- (void)applicationDidFinishLaunching:(NSNotification *)note {
    NSRect frame = NSMakeRect(200, 200, 480, 220);
    self.window = [[NSWindow alloc] initWithContentRect:frame
                                              styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable)
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    [self.window setTitle:@"macrun AppKit test"];
    NSTextField *label = [[NSTextField alloc] initWithFrame:NSMakeRect(20, 90, 440, 40)];
    [label setStringValue:@"Hello from a native Mac (AppKit) app on Windows"];
    [label setBezeled:NO];
    [label setDrawsBackground:NO];
    [label setEditable:NO];
    [label setFont:[NSFont systemFontOfSize:18]];
    [[self.window contentView] addSubview:label];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    fprintf(stderr, "LUMENWING_APPKIT_WINDOW_SHOWN visible=%d\n", (int)[self.window isVisible]);
    fflush(stderr);
}
@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        fprintf(stderr, "LUMENWING_APPKIT_START\n");
        fflush(stderr);
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        Delegate *d = [Delegate new];
        [app setDelegate:d];
        [app run];
    }
    return 0;
}
