"""Minimal fxc.exe stand-in: compiles HLSL with Windows' own d3dcompiler_47.dll.
Supports the arguments GPUI's build script passes: /nologo /T <profile> /E <entry> /Fo <out> [/Od] [/Zi] [/O3] <file>"""
import ctypes, sys
from ctypes import wintypes as w

args = sys.argv[1:]
profile = entry = out = src = None
flags = 0
D3DCOMPILE_DEBUG, D3DCOMPILE_SKIP_OPTIMIZATION, D3DCOMPILE_OPTIMIZATION_LEVEL3 = 1, 4, 1 << 15
i = 0
while i < len(args):
    a = args[i]
    if a.lower() == '/t': profile = args[i + 1]; i += 2; continue
    if a.lower() == '/e': entry = args[i + 1]; i += 2; continue
    if a.lower() == '/fo': out = args[i + 1]; i += 2; continue
    if a.lower() == '/od': flags |= D3DCOMPILE_SKIP_OPTIMIZATION
    elif a.lower() == '/zi': flags |= D3DCOMPILE_DEBUG
    elif a.lower() == '/o3': flags |= D3DCOMPILE_OPTIMIZATION_LEVEL3
    elif a.lower() == '/nologo': pass
    else: src = a
    i += 1
if not (profile and entry and out and src):
    sys.exit('usage: fxc /T profile /E entry /Fo out file.hlsl')

class Blob(ctypes.Structure): pass
class BlobVtbl(ctypes.Structure):
    _fields_ = [('QueryInterface', ctypes.c_void_p), ('AddRef', ctypes.c_void_p),
                ('Release', ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)),
                ('GetBufferPointer', ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)),
                ('GetBufferSize', ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p))]
Blob._fields_ = [('vtbl', ctypes.POINTER(BlobVtbl))]

def blob_bytes(p):
    b = ctypes.cast(p, ctypes.POINTER(Blob)).contents.vtbl.contents
    data = ctypes.string_at(b.GetBufferPointer(p), b.GetBufferSize(p))
    b.Release(p)
    return data

d3d = ctypes.WinDLL('d3dcompiler_47.dll')
f = d3d.D3DCompileFromFile
f.argtypes = [w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
              ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
f.restype = ctypes.c_long
code, err = ctypes.c_void_p(), ctypes.c_void_p()
STANDARD_INCLUDE = ctypes.c_void_p(1)
hr = f(src, None, STANDARD_INCLUDE, entry.encode(), profile.encode(), flags, 0, ctypes.byref(code), ctypes.byref(err))
if err.value:
    msg = blob_bytes(err.value).decode(errors='replace')
    print(msg, file=sys.stderr)
if hr < 0 or not code.value:
    sys.exit(f'fxc shim: compile failed (0x{hr & 0xffffffff:08x})')
with open(out, 'wb') as fh:
    fh.write(blob_bytes(code.value))
