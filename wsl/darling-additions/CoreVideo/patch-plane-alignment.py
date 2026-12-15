"""Add the public constant only when the target Darling tree lacks it."""
from pathlib import Path
import re
import sys

root=Path(sys.argv[1]);source=root/'src/constants.c';header=root/'include/CoreVideo/CVPixelBuffer.h'
symbol='kCVPixelBufferPlaneAlignmentKey'
text=source.read_text()
if re.search(r'\b'+symbol+r'\s*=',text):
    cleaned=text.replace('#include "macrun-plane-alignment.c"','')
    if cleaned!=text:source.write_text(cleaned)
elif 'macrun-plane-alignment.c' not in text:
    source.write_text(text+'\n#include "macrun-plane-alignment.c"\n')
text=header.read_text()
if symbol not in text:
    anchor='__END_DECLS'
    if text.count(anchor)!=1:raise SystemExit('CoreVideo declaration boundary is ambiguous or absent')
    header.write_text(text.replace(anchor,'extern const CFStringRef '+symbol+';\n\n'+anchor,1))
