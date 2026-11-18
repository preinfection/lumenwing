#!/usr/bin/env python3
"""macrun: teach Cocotron's NSNib to read NIBArchive nibs (idempotent).

1. include macrun-nibarchive.m (the decoder) near the top of NSNib.m
2. pick it when the nib data starts with "NIBArchive"
3. find keyedobjects-<version>.nib inside .nib bundles (newer Xcode writes
   per-deployment-target variants when keyedobjects.nib is absent)

usage: patch-nsnib.py <cocotron AppKit/nib.subproj dir>
"""
import os, sys

d = sys.argv[1]
p = os.path.join(d, 'NSNib.m')
s = open(p).read()
orig = s

def sub(old, new, marker):
    global s
    if marker in s:
        return
    if s.count(old) != 1:
        sys.exit(f"NSNib.m: anchor not found for '{marker}'")
    s = s.replace(old, new)

sub('#import <Foundation/NSURL.h>\n',
    '#import <Foundation/NSURL.h>\n#include "macrun-nibarchive.m" /* macrun: NIBArchive reader */\n',
    'macrun-nibarchive.m')

sub("""            unarchiver = keyed = [[[NSKeyedUnarchiver alloc]
                    initForReadingWithData: _data] autorelease];""",
    """            if ([MacrunNibArchiveDecoder isNibArchiveData: _data]) /* macrun: binary nib */
                unarchiver = keyed = (NSKeyedUnarchiver *) [[[MacrunNibArchiveDecoder alloc]
                        initForReadingWithData: _data] autorelease];
            else
                unarchiver = keyed = [[[NSKeyedUnarchiver alloc]
                        initForReadingWithData: _data] autorelease];""",
    'macrun: binary nib')

sub("""        if ([[NSFileManager defaultManager] fileExistsAtPath: objects])
            _flags._isKeyed = TRUE;""",
    """        if (![[NSFileManager defaultManager] fileExistsAtPath: objects]) {
            /* macrun: keyedobjects-<version>.nib variants; take the newest */
            NSString *best = nil;
            for (NSString *f in [[NSFileManager defaultManager] contentsOfDirectoryAtPath: path error: NULL])
                if ([f hasPrefix: @"keyedobjects-"] && [f hasSuffix: @".nib"] &&
                    (best == nil || [f compare: best options: NSNumericSearch] == NSOrderedDescending))
                    best = f;
            if (best != nil)
                objects = [path stringByAppendingPathComponent: best];
        }
        if ([[NSFileManager defaultManager] fileExistsAtPath: objects])
            _flags._isKeyed = TRUE;""",
    'keyedobjects-<version>.nib variants')

if s != orig:
    if not os.path.exists(p + '.macrun-orig'):
        open(p + '.macrun-orig', 'w').write(orig)
    open(p, 'w').write(s)
    print('patched NSNib.m')
