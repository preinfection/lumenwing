#!/usr/bin/env python3
"""Resolve public event window numbers before calling the window-object initializer."""
from pathlib import Path
import sys
p=Path(sys.argv[1])/'NSEvent.subproj/NSEvent_mouse.m'
s=p.read_text()
old='window: (id) windowNumber'
if old in s:
    backup=Path(str(p)+'.macrun-orig')
    if not backup.exists(): backup.write_text(s)
    s=s.replace('#import <AppKit/NSEvent_mouse.h>', '#import <AppKit/NSEvent_mouse.h>\n#import <AppKit/NSApplication.h>')
    s=s.replace(old,'window: [NSApp windowWithWindowNumber: windowNumber]')
    p.write_text(s)
