
/* macrun: NSTextField's documented cell-forwarding properties for Cocotron.
 * Included at the end of NSTextField.m. NSCell already stores
 * allowsEditingTextAttributes; importsGraphics is kept per field. */
#import <objc/runtime.h>

static char macrunImportsGraphicsKey;

@implementation NSTextField (MacrunTextAttributes)

- (BOOL) allowsEditingTextAttributes
{
    return [[self cell] allowsEditingTextAttributes];
}

- (void) setAllowsEditingTextAttributes: (BOOL) allow
{
    [[self cell] setAllowsEditingTextAttributes: allow];
}

- (BOOL) importsGraphics
{
    return [objc_getAssociatedObject(self, &macrunImportsGraphicsKey) boolValue];
}

- (void) setImportsGraphics: (BOOL) value
{
    objc_setAssociatedObject(self, &macrunImportsGraphicsKey, [NSNumber numberWithBool: value], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    /* importing graphics implies rich text, as in AppKit */
    if (value)
        [[self cell] setAllowsEditingTextAttributes: YES];
}

@end

/* macOS 10.12 convenience constructors (documented configurations) */
@implementation NSTextField (MacrunConvenience)

+ (instancetype) labelWithString: (NSString *) string {
    NSTextField *field = [[[self alloc] initWithFrame: NSZeroRect] autorelease];
    [field setStringValue: string ? string : @""];
    [field setEditable: NO];
    [field setSelectable: NO];
    [field setBezeled: NO];
    [field setBordered: NO];
    [field setDrawsBackground: NO];
    [field setFont: [NSFont systemFontOfSize: 0]];
    [field setTextColor: [NSColor labelColor]];
    [field sizeToFit];
    return field;
}

+ (instancetype) labelWithAttributedString: (NSAttributedString *) string {
    NSTextField *field = [self labelWithString: @""];
    [field setAttributedStringValue: string];
    [field sizeToFit];
    return field;
}

+ (instancetype) wrappingLabelWithString: (NSString *) string {
    NSTextField *field = [self labelWithString: string];
    [field setSelectable: YES];
    [[field cell] setWraps: YES];
    [[field cell] setLineBreakMode: NSLineBreakByWordWrapping];
    return field;
}

+ (instancetype) textFieldWithString: (NSString *) string {
    NSTextField *field = [[[self alloc] initWithFrame: NSZeroRect] autorelease];
    [field setStringValue: string ? string : @""];
    [field setEditable: YES];
    [field setSelectable: YES];
    [field setBezeled: YES];
    [field setDrawsBackground: YES];
    [field setFont: [NSFont systemFontOfSize: 0]];
    [field sizeToFit];
    return field;
}

@end

/* -sendActionOn: (documented NSControl/NSCell API, missing in Cocotron):
 * remembers which mouse events trigger the action; Cocotron's controls keep
 * sending on mouse-up, the default. */
static char macrunActionMaskKey;

@implementation NSControl (MacrunSendActionOn)

- (NSInteger) sendActionOn: (NSInteger) mask {
    NSNumber *old = objc_getAssociatedObject(self, &macrunActionMaskKey);
    objc_setAssociatedObject(self, &macrunActionMaskKey, [NSNumber numberWithInteger: mask], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return old ? [old integerValue] : NSLeftMouseUpMask;
}

@end

@implementation NSCell (MacrunSendActionOn)

- (NSInteger) sendActionOn: (NSInteger) mask {
    NSNumber *old = objc_getAssociatedObject(self, &macrunActionMaskKey);
    objc_setAssociatedObject(self, &macrunActionMaskKey, [NSNumber numberWithInteger: mask], OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return old ? [old integerValue] : NSLeftMouseUpMask;
}

@end
