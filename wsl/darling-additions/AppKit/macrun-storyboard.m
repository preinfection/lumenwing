/* Original storyboard container loader. Scenes use the normal NSNib decoder.
 * Segue transitions and controller relationships require separate support. */
#import <AppKit/AppKit.h>
#import <AppKit/NSStoryboard.h>
#import <objc/runtime.h>
static char macrunStoryboardState;
@interface NSStoryboard (MacrunLoading)
+ (instancetype)storyboardWithName:(NSString *)name bundle:(NSBundle *)bundle;
- (instancetype)initWithName:(NSString *)name bundle:(NSBundle *)bundle;
- (id)instantiateInitialController;
- (id)instantiateControllerWithIdentifier:(NSString *)identifier;
- (BOOL)_macrunLoadMainMenu;
@end
@implementation NSStoryboard
+ (instancetype)storyboardWithName:(NSString *)name bundle:(NSBundle *)bundle {
    return [[[self alloc] initWithName:name bundle:bundle] autorelease];
}
- (instancetype)initWithName:(NSString *)name bundle:(NSBundle *)bundle {
    if (!(self=[super init])) return nil;
    if (!bundle) bundle=[NSBundle mainBundle];
    NSString *path=[bundle pathForResource:[name stringByDeletingPathExtension] ofType:@"storyboardc"];
    NSDictionary *info=path?[NSDictionary dictionaryWithContentsOfFile:[path stringByAppendingPathComponent:@"Info.plist"]]:nil;
    if (!info) { NSLog(@"Storyboard %@ has no readable Info.plist",name); [self release]; return nil; }
    NSMutableDictionary *state=[NSMutableDictionary dictionaryWithObjectsAndKeys:path,@"path",info,@"info",bundle,@"bundle",[NSMutableArray array],@"objects",nil];
    objc_setAssociatedObject(self,&macrunStoryboardState,state,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return self;
}
- (NSArray *)_macrunObjectsForScene:(NSString *)scene {
    NSDictionary *state=objc_getAssociatedObject(self,&macrunStoryboardState);
    NSString *root=[state objectForKey:@"path"];
    if (![scene isKindOfClass:[NSString class]] || ![[scene lastPathComponent] isEqualToString:scene]) return nil;
    NSString *path=[root stringByAppendingPathComponent:[scene stringByAppendingPathExtension:@"nib"]];
    NSNib *nib=[[[NSNib alloc] initWithContentsOfURL:[NSURL fileURLWithPath:path]] autorelease];
    NSArray *objects=nil;
    if (![nib instantiateNibWithOwner:NSApp topLevelObjects:&objects]) { NSLog(@"Storyboard scene %@ could not instantiate",scene); return nil; }
    [[state objectForKey:@"objects"] addObjectsFromArray:objects];
    return objects;
}
- (BOOL)_macrunLoadMainMenu {
    NSDictionary *state=objc_getAssociatedObject(self,&macrunStoryboardState);
    NSString *scene=[[state objectForKey:@"info"] objectForKey:@"NSStoryboardMainMenu"];
    if (!scene) return YES;
    for (id object in [self _macrunObjectsForScene:scene])
        if ([object isKindOfClass:[NSMenu class]]) { [NSApp setMainMenu:object]; return YES; }
    return NO;
}
- (id)instantiateInitialController {
    NSDictionary *state=objc_getAssociatedObject(self,&macrunStoryboardState);
    NSString *identifier=[[state objectForKey:@"info"] objectForKey:@"NSStoryboardDesignatedEntryPointIdentifier"];
    return identifier?[self instantiateControllerWithIdentifier:identifier]:nil;
}
- (id)instantiateControllerWithIdentifier:(NSString *)identifier {
    NSDictionary *state=objc_getAssociatedObject(self,&macrunStoryboardState);
    NSDictionary *info=[state objectForKey:@"info"];
    NSString *scene=[[info objectForKey:@"NSViewControllerIdentifiersToNibNames"] objectForKey:identifier];
    NSDictionary *reference=[[info objectForKey:@"NSViewControllerIdentifiersToExternalStoryboardReferences"] objectForKey:identifier];
    if (reference) {
        NSMutableDictionary *thread=[[NSThread currentThread] threadDictionary];
        NSMutableSet *loading=[thread objectForKey:@"macrun.storyboard.loading"];
        if (!loading) { loading=[NSMutableSet set]; [thread setObject:loading forKey:@"macrun.storyboard.loading"]; }
        NSString *key=[[state objectForKey:@"path"] stringByAppendingFormat:@"/%@",identifier];
        if ([loading containsObject:key]) { NSLog(@"Storyboard reference cycle at %@",key); return nil; }
        [loading addObject:key];
        id result=nil;
        @try {
            NSStoryboard *other=[NSStoryboard storyboardWithName:[reference objectForKey:@"NSReferencedStoryboardName"] bundle:[state objectForKey:@"bundle"]];
            NSString *otherID=[reference objectForKey:@"NSReferencedStoryboardEntryPointIdentifier"];
            result=otherID?[other instantiateControllerWithIdentifier:otherID]:[other instantiateInitialController];
            if (other) [[state objectForKey:@"objects"] addObject:other];
        } @finally { [loading removeObject:key]; }
        return result;
    }
    if (!scene) { NSLog(@"Unknown storyboard controller %@",identifier); return nil; }
    for (id object in [self _macrunObjectsForScene:scene])
        if ([object isKindOfClass:[NSWindowController class]] || [object isKindOfClass:[NSViewController class]]) return object;
    NSLog(@"Storyboard scene %@ has no supported top-level controller",scene);
    return nil;
}
@end

@interface NSStoryboardControllerPlaceholder : NSObject <NSCoding>
@end
@implementation NSStoryboardControllerPlaceholder
- (id)initWithCoder:(NSCoder *)coder {
    [self release];
    NSLog(@"Storyboard controller relationships are not yet supported");
    return nil;
}
- (void)encodeWithCoder:(NSCoder *)coder {}
@end
