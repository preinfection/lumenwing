"""Prove a run of plain parent folders with one host call per view root.

arm64_file_metadata.lookup checks each component of a guest path on its own. For the common path
whose parents are all real folders, openat2 with RESOLVE_NO_SYMLINKS answers the same questions
for the whole run at once:

  opened   every component is a real folder in this root, and none is a link
  ENOENT   the components before the first missing one are real folders, and none is a link
  other    a link, a file or an error is in the way: use the component walk

Roots are asked in view order. An earlier root that only says ENOENT cannot shadow anything with a
link or a file, so a later root that opens proves every first visible component to be a folder.
Anything else, and any name with a special rule, is left to the component walk. Nothing is kept
for the next lookup except that this host has no openat2.
"""
import ctypes
import errno
from itertools import islice
import os
import struct

OPENAT2 = 437  # the same number on every Linux architecture
NO_SYMLINKS = 0x04
_call = None
_missing = False


def probe(path):
    """0 if path is a folder reached through no link at all, else the errno; None without openat2."""
    global _call, _missing
    if _missing or not hasattr(os, 'O_PATH'):
        return None
    if _call is None:
        _call = ctypes.CDLL(None, use_errno=True).syscall
        _call.restype = ctypes.c_long
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    how = struct.pack('<3Q', flags, 0, NO_SYMLINKS)
    fd = _call(ctypes.c_long(OPENAT2), ctypes.c_long(-100), ctypes.c_char_p(os.fsencode(path)),
               ctypes.c_char_p(how), ctypes.c_size_t(len(how)))
    if fd >= 0:
        os.close(fd)
        return 0
    error = ctypes.get_errno()
    if error in (errno.ENOSYS, errno.EPERM):
        _missing = True  # an old kernel, or a filter that refuses the call
        return None
    return error


def inside(path, base):
    return path == base or path.startswith(base + '/')


def overlay_directories(k, path, host):
    """Find contributions to a merged directory, with no cross-call caching.

    A single no-link probe covers a complete directory path, including the
    root. Missing paths have no contribution. A symlink in the root itself
    is allowed, so retry anything ambiguous with the original realpath walk.
    """
    folders = [host]
    for root in k.file_roots[0]:
        candidate = os.path.join(root, path.lstrip('/')).rstrip('/') or '/'
        status = None
        if (candidate.startswith('/') and not candidate.startswith('//')
                and candidate == os.path.normpath(candidate)):
            status = probe(candidate)
        if status == errno.ENOENT:
            continue
        if status != 0:
            candidate = os.path.join(os.path.realpath(root), path.lstrip('/')).rstrip('/') or '/'
            if candidate != os.path.realpath(candidate) or not os.path.isdir(candidate):
                continue
        if candidate not in folders and any(inside(candidate, base) for base in k.view_allowed):
            folders.append(candidate)
    return folders


def advance(k, here, todo):
    """(guest folder, components used) if a run of parents is proven, False to stop trying, None to
    walk one component first. The last component is always left to the caller."""
    names = []
    used = 0
    for part in islice(todo, len(todo) - 1):
        if part == '..':
            break
        used += 1
        if part != '.':
            names.append(part)
    if len(names) < 2:
        return False
    first = os.path.join(here, names[0])
    parent = os.path.join(here, *names)
    allowed = getattr(k, 'view_allowed', None)
    if allowed is None:
        return None  # the walk's first host_path fills it
    if parent.count('/') > 32 or parent.startswith('/dev/'):
        return False
    # The program and its folder are visible without any root.
    if k.main_path and any(inside(parent, p) for p in (k.main_path, os.path.dirname(k.main_path))):
        return False
    # A bundle or a literal root adds a candidate below itself only. Start the run there, so that
    # every component in it has the same candidates.
    roots = k.file_roots[0] if k.file_roots else ()
    for base in (*k.view_bundles(), *(str(root).rstrip('/') for root in roots)):
        if base and inside(parent, base) and not inside(here, base):
            return None
    tail = parent[len(first):]
    for candidate in k.view_candidates(parent):
        if not candidate.endswith(tail) or os.path.normpath(candidate) != candidate:
            return False
        # host_path skips a candidate outside the admitted folders; link_at does not. Leave that to them.
        start = candidate[:len(candidate) - len(tail)]
        if not any(start == base or start.startswith(base + os.sep) for base in allowed):
            return False
        error = probe(candidate)
        if error == 0:
            return parent, used
        if error != errno.ENOENT:
            return False
    return False
