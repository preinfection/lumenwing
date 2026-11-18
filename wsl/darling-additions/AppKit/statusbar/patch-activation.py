#!/usr/bin/env python3
"""macrun: app activation and the running-apps list in Cocotron (idempotent).

- -[NSWorkspace runningApplications] returned @[]: return the current app.
- -[NSApplication activateIgnoringOtherApps:] was NSUnimplementedMethod():
  mark the app active (see NSRunningApplication.m, macrun version).

usage: patch-activation.py <cocotron AppKit dir>
"""
import sys, os

d = sys.argv[1]

def patch(name, old, new, marker):
    p = os.path.join(d, name)
    s = open(p).read()
    if marker in s:
        return
    if s.count(old) != 1:
        sys.exit(f"{name}: anchor not found for '{marker}'")
    if not os.path.exists(p + '.macrun-orig'):
        open(p + '.macrun-orig', 'w').write(s)
    open(p, 'w').write(s.replace(old, new))
    print(f"patched {name}")

patch('NSWorkspace.m',
"""- (NSArray *) runningApplications {
    // NSInvalidAbstractInvocation();
    return @[];
}""",
"""- (NSArray *) runningApplications {
    /* macrun: a Darling process can describe only itself */
    id me = [NSClassFromString(@"NSRunningApplication") performSelector: @selector(currentApplication)];
    return me ? [NSArray arrayWithObject: me] : [NSArray array];
}""",
"macrun: a Darling process can describe only itself")

patch('MacWorkspace.m',
"""- (NSArray *) runningApplications {
    NSUnimplementedMethod();
    return @[];
}""",
"""- (NSArray *) runningApplications {
    /* macrun: a Darling process can describe only itself */
    id me = [NSClassFromString(@"NSRunningApplication") performSelector: @selector(currentApplication)];
    return me ? [NSArray arrayWithObject: me] : [NSArray array];
}""",
"macrun: a Darling process can describe only itself")

patch('NSApplication.m',
"""- (void) activateIgnoringOtherApps: (BOOL) flag {
    NSUnimplementedMethod();
}""",
"""- (void) activateIgnoringOtherApps: (BOOL) flag {
    /* macrun: menu-bar apps have no key window to become active through */
    extern void MacrunSetAppActive(BOOL);
    MacrunSetAppActive(YES);
}""",
"macrun: menu-bar apps have no key window")
