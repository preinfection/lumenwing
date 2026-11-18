#!/usr/bin/env python3
from pathlib import Path
import sys
p=Path(sys.argv[1]); text=p.read_text()
if 'macrun: main storyboard' in text: sys.exit(0)
old='''    if (![NSBundle loadNibNamed: nibFile owner: NSApp])
        NSLog(@"Unable to load main nib file %@", nibFile);'''
new='''    /* macrun: main storyboard */
    NSString *storyboardName = [[bundle infoDictionary] objectForKey: @"NSMainStoryboardFile"];
    if (storyboardName != nil && nibFile == nil) {
        id storyboard = [NSClassFromString(@"NSStoryboard") performSelector: @selector(storyboardWithName:bundle:) withObject: storyboardName withObject: bundle];
        objc_setAssociatedObject(NSApp, @selector(instantiateInitialController), storyboard, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        [storyboard performSelector: @selector(_macrunLoadMainMenu)];
        id controller = [storyboard performSelector: @selector(instantiateInitialController)];
        if ([controller respondsToSelector: @selector(showWindow:)])
            [controller performSelector: @selector(showWindow:) withObject: nil];
    } else if (![NSBundle loadNibNamed: nibFile owner: NSApp])
        NSLog(@"Unable to load main nib file %@", nibFile);'''
assert text.count(old)==1, 'Main nib-loading anchor changed'
backup=Path(str(p)+'.macrun-orig')
if not backup.exists(): backup.write_text(text)
text='#import <objc/runtime.h>\n'+text.replace(old,new)
p.write_text(text)
