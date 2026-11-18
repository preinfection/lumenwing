#!/usr/bin/env python3
"""macrun: +[NSImage imageNamed:] falls back to the bundles' Assets.car
(macrun-assetcatalog.m, included at the end of NSImage.m). Idempotent.

usage: patch-nsimage.py <cocotron AppKit dir>
"""
import os, sys

p = os.path.join(sys.argv[1], 'NSImage.m')
s = open(p).read()
MARK = 'macrun: asset catalogs'
if MARK in s:
    sys.exit(0)
old = """    // Cocoa AppKit always returns the same shared cached image
    return image;"""
new = """    if (image == nil) { /* macrun: asset catalogs (Assets.car) */
        Class catalogClass = NSClassFromString(@"MacrunAssetCatalog");
        NSArray *bundles = [self _checkBundles];
        for (NSUInteger i = 0; catalogClass && image == nil && i < [bundles count]; i++) {
            id catalog = [catalogClass performSelector: @selector(catalogForBundle:)
                                            withObject: [bundles objectAtIndex: i]];
            image = [catalog performSelector: @selector(imageNamed:) withObject: name];
        }
        if (image != nil)
            [image setName: name];
    }

    // Cocoa AppKit always returns the same shared cached image
    return image;"""
if s.count(old) != 1:
    sys.exit("NSImage.m: imageNamed: anchor not found")
if not os.path.exists(p + '.macrun-orig'):
    open(p + '.macrun-orig', 'w').write(s)
open(p, 'w').write(s.replace(old, new) + '\n#include "macrun-assetcatalog.m"\n')
print('patched NSImage.m')
