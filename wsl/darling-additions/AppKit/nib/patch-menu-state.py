"""Preserve a keyed nib's NSMenuItem state, without changing absent-key defaults."""
from pathlib import Path
import sys

path=Path(sys.argv[1]);text=path.read_text();marker='macrun: keyed menu state'
if marker not in text and 'decodeIntForKey: @"NSState"' not in text:
    anchor='        _tag = [keyed decodeIntForKey: @"NSTag"];'
    if text.count(anchor)!=1:raise SystemExit('NSMenuItem keyed-decoding anchor is ambiguous or absent')
    text=text.replace(anchor,anchor+'\n        if ([keyed containsValueForKey: @"NSState"]) /* '+marker+' */\n            [self setState: [keyed decodeIntForKey: @"NSState"]];',1)
    path.write_text(text)
