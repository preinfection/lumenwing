"""Guest namespace and Darwin metadata copyout. No persistent pathname cache."""
from collections import deque
import errno
import os
import re
import stat
import struct

RETURNED = 0x80000000
VOLUME = 0xf0fef0ff
FILE = 0x362f  # no DATAEXTENTS slot in this packer
# Opt-in. Within one lookup, a root found to lack a folder is not asked for that
# folder's children. Answers stay the same; nothing is kept for the next lookup.
PRUNE = os.environ.get('LUMENWING_LOOKUP_PRUNE') == '1'
# Opt-in. A run of parents that are all real folders is proven with one host call
# per root (arm64_lookup_batch). Links, files, errors and special names still walk.
BATCH = os.environ.get('LUMENWING_LOOKUP_BATCH') == '1'


def error_code(k, exc):
    return {errno.ESTALE: 70, errno.EOPNOTSUPP: 45, errno.ELOOP: 62}.get(
        exc.errno, k.DARWIN_ERRNO.get(exc.errno, exc.errno))


def admitted(k, guest, step=None):
    host = k.host_path(guest, 0, step) if step else k.host_path(guest)
    if host is None:
        if getattr(k, 'lookup_error', 0) == 62:
            raise OSError(errno.ELOOP, 'Guest link limit')
        raise FileNotFoundError(errno.ENOENT, 'No visible object')
    return host


class LookupStep:
    """Share this component's candidate names between link, admission and hiding checks.

    With pruning enabled, missing prefixes last at most one lookup. The VFS can
    confirm a direct path through the open descriptor. Links take the usual path.
    """
    __slots__ = ('names', 'every', 'directory')

    def __init__(self, k, guest, directory):
        self.names = self.every = k.view_candidates(guest)
        self.directory = directory

    def prune(self, missing):
        """Keep the names that may exist, in order; return the host paths found missing.

        `missing` holds paths this lookup already found missing, so a child of one
        is missing too. Only names before the first that exists are tested, which
        is as far as link_at looks. Later names stay for admission to decide.
        """
        # Avoid scanning or splitting lower names on a first-layer hit.
        if self.every and os.path.lexists(self.every[0]):
            return ()
        kept = []
        absent = set()
        for i, name in enumerate(self.every):
            if i == 0 or (missing and os.path.dirname(name) in missing) or not os.path.lexists(name):
                absent.add(name)
            else:
                kept = self.every[i:]
                break
        self.names = kept
        return absent

    def direct(self, candidate):
        if (not PRUNE and not self.directory) or not hasattr(os, 'O_PATH'):
            return False
        try:
            fd = os.open(candidate, os.O_PATH | (os.O_DIRECTORY if self.directory else 0) | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                # O_PATH | O_NOFOLLOW can open the symlink itself.
                if not self.directory and stat.S_ISLNK(os.fstat(fd).st_mode):
                    return False
                return os.readlink(f'/proc/self/fd/{fd}') == candidate
            finally:
                os.close(fd)
        except OSError:
            return False


def nowhere(k, guest):
    """Whether a name that no root holds is certainly invisible.

    Only for a walk from the guest's /: link_at has then checked every prefix, so
    host_path would find no absolute link to follow. Names it finds elsewhere
    than in a root (the program itself, a terminal, folders above a bundle) are
    left to it.
    """
    return (not guest.startswith('/dev/ttys') and
            not (k.main_path and guest in (k.main_path, os.path.dirname(k.main_path))) and
            k.bundle_child(guest) is None)


def terminal(k, path):
    """The slave of a terminal this run allocated, as open() already finds it.

    The guest view need not contain a /dev folder, so a component walk cannot
    reach the name. Darwin's ptsname() stats it and fails with ENOENT then.
    Another task's slave is visible only while its master is still open.
    """
    host = k.host_path(path)
    if host is None:
        from arm64_pty import remote_master
        owner = remote_master(path)
        if owner is None:
            raise FileNotFoundError(errno.ENOENT, 'No such terminal')
        host = f'/dev/pts/{int(path[9:])}'
        info = os.stat(host)
        if remote_master(path) != owner:
            raise FileNotFoundError(errno.ENOENT, 'Terminal owner changed')
        return path, host, info
    return path, host, os.stat(host)


def lookup(k, path, nofollow=False):
    """Return an absolute guest spelling, admitted backing and matching stat.

    Consume a component before accepting a later '..'. Resolve absolute link
    targets from guest / even if a same-named file exists on the host.
    """
    if not path or '\0' in path:
        raise FileNotFoundError(errno.ENOENT, 'Empty or invalid name')
    if not path.startswith('/'):
        try:
            base = k.working_directory
        except ValueError as exc:
            raise OSError(errno.ESTALE, 'Unreachable working directory') from exc
        if not base or not base.startswith('/'):
            raise FileNotFoundError(errno.ENOENT, 'No guest cwd')
        path = os.path.join(base, path)
    if path.strip('/') == '':
        host = admitted(k, '/')
        return '/', host, os.stat(host)
    if path.startswith('/dev/ttys') and re.fullmatch(r'/dev/ttys[0-9]{3,9}', path):
        return terminal(k, path)

    # Loader roots can themselves be literal guest aliases. Their physical
    # ancestors are not thereby guest directories. Never walk up through one.
    roots = k.file_roots[0] if k.file_roots else ()
    literal = max((str(r).rstrip('/') for r in roots if
                   path == str(r) or path.startswith(str(r).rstrip('/') + '/')),
                  key=len, default='')
    if k.main_path and path in (k.main_path, os.path.dirname(k.main_path)):
        literal = path
    here = literal or '/'
    todo = deque(piece for piece in path[len(literal):].split('/') if piece)
    if path.endswith('/'):
        todo.append('.')
    supports = getattr(k, 'supports_lookup_steps', None)
    share = supports is not None and supports()
    batch = BATCH and share
    links = 0
    host = None
    missing = ()
    if literal:
        host = admitted(k, literal)
        if todo and not os.path.isdir(host):
            raise NotADirectoryError(errno.ENOTDIR, 'Non-directory prefix')
    while todo:
        if batch and len(todo) > 2:
            from arm64_lookup_batch import advance
            moved = advance(k, here, todo)
            if moved is not None:
                batch = False  # one attempt per run of names; a link starts a new run
            if moved:
                here, used = moved
                for _ in range(used):
                    todo.popleft()
                host = None
                missing = ()
        part = todo.popleft()
        if part == '.':
            continue
        if part == '..':
            here = os.path.dirname(here)
            host = admitted(k, here)
            if not os.path.isdir(host):
                raise NotADirectoryError(errno.ENOTDIR, 'Non-directory parent')
            continue
        guest = os.path.join(here, part)
        step = LookupStep(k, guest, bool(todo)) if share else None
        # host_path counts links for a path of more than 32 parts, missing or not.
        if PRUNE and step and guest.count('/') <= 32:
            missing = step.prune(missing)
            if not step.names and not literal and nowhere(k, guest):
                k.lookup_error = 0  # as host_path leaves it for ENOENT
                raise FileNotFoundError(errno.ENOENT, 'No visible object')
        link = k.link_at(guest, step) if step else k.link_at(guest)
        if link is not None:
            # link_at locates a directory entry, not an admission decision.
            # A lower layer may contribute the link to a merged parent.
            admitted(k, here)
            parent = os.path.dirname(link)
            if (os.path.realpath(parent) != parent or
                    not any(parent == base or parent.startswith(base + os.sep)
                            for base in k.view_allowed)):
                raise PermissionError(errno.EACCES, 'Link outside admitted directories')
            if nofollow and not todo:
                return guest, link, os.lstat(link)
            links += 1
            if links > 32:
                raise OSError(errno.ELOOP, 'Guest link limit')
            target = os.readlink(link)
            if target.startswith('/'):
                here = '/'
            host = None
            if target.endswith('/'):
                todo.appendleft('.')
            todo.extendleft(reversed([p for p in target.split('/') if p]))
            batch = BATCH and share
            continue
        host = admitted(k, guest, step)
        # A shadowed lower symlink cannot contribute a directory to the
        # union. host_path can follow that hidden prefix via Linux realpath.
        if (host != guest and not guest.startswith('/dev/ttys') and
                host not in (step.every if step else k.view_candidates(guest)) and
                not any(host == os.path.join(os.path.realpath(root), guest[1:]) for root in roots)):
            raise FileNotFoundError(errno.ENOENT, 'Hidden backing path')
        if todo and not os.path.isdir(host):
            raise NotADirectoryError(errno.ENOTDIR, 'Non-directory prefix')
        here = guest
    if host is None:
        host = admitted(k, here)
    return here, host, os.stat(host)


def parent_id(k, path, *, dirent=False):
    from arm64_file_identity import object_id
    if path == '/' and not dirent:
        return 1  # existing Darwin root-parent sentinel
    parent = admitted(k, os.path.dirname(path))
    return object_id(parent, os.stat(parent))


def host_fd(entry):
    ref = entry.get('_native_directory')
    if ref is not None:
        return ref.fd
    handle = entry.get('handle')
    return handle.fileno() if handle is not None else None


def descriptor_object(k, entry, need_path):
    """Keep ID-only operations usable on unlinked open objects."""
    fd = host_fd(entry)
    path, host = entry['path'], entry['host']
    info = os.fstat(fd) if fd is not None else os.stat(host)
    if need_path:
        if not info.st_nlink:
            raise FileNotFoundError(errno.ENOENT, 'Unlinked object')
        symlink = stat.S_ISLNK(info.st_mode)
        try:
            guest, backing, named = lookup(k, path, symlink)
            if os.path.samestat(info, named):
                return guest, backing, info, fd
        except OSError:
            pass
        if fd is None:
            raise OSError(errno.ESTALE, 'Directory no longer visible')
        from arm64_file_identity import guest_path
        host = os.readlink(f'/proc/self/fd/{fd}')
        path = guest_path(k, host, symlink)
        path, host, named = lookup(k, path, symlink)
        if not os.path.samestat(info, named):
            raise OSError(errno.ESTALE, 'Descriptor changed during lookup')
    return path, host, info, fd


def statx(host, nofollow, fd):
    import ctypes
    buf = ctypes.create_string_buffer(256)
    call = getattr(ctypes.CDLL(None), 'statx', None)
    if call is None:
        return None
    flags = 0x1000 if fd is not None else (0x100 if nofollow else 0)
    if call(fd if fd is not None else -100, ctypes.c_char_p(b'' if fd is not None else os.fsencode(host)),
            flags, 0xfff, buf):
        return None
    return buf.raw


def read_request(k, address):
    try:
        return struct.unpack('<HH5I', bytes(k.read(address, 24)))
    except Exception as exc:
        if isinstance(exc, (struct.error, ValueError)) or type(exc).__name__ == 'UcError':
            return None
        raise


def valid(request, options, bulk=False):
    count, reserved, common, volume, directory, file, fork = request
    if count != 5 or (bulk and reserved) or options & ~(0x2f if bulk else 0x22f):
        return False
    if common & ~0xee27de6f or directory & ~0x3f or file & ~FILE or fork & ~0x20 or volume & ~VOLUME:
        return False
    if (options & 8 or common & 0x40000000) and not common & RETURNED:
        return False
    if fork and not options & 0x20:
        return False
    if bulk and (volume or common & 0x80000001 != 0x80000001):
        return False
    if volume and (fork or directory or file or common & ~0x8806860e):
        return False
    return True


def copyout(k, buffer, capacity, options, payload):
    if isinstance(payload, int):
        return payload
    needed = 4 + len(payload)
    if capacity < 4:
        return 34
    fit = min(capacity, needed)
    if not k.writable_pointer(buffer, fit):
        return 14
    data = struct.pack('<I', needed if options & 4 else fit) + payload
    k.machine.mem_write(buffer, data[:fit])
    return 0


def answer(k, args, event, *, entry=None):
    """Shared path/fd validation, packing and bounded copyout."""
    _, pointer, buffer, size, opt = args[:5]
    options = opt & 0xffffffff
    request = read_request(k, pointer)
    if request is None:
        return 14
    _, _, common, volume, directory, file, fork = request
    guest = host = info = fd = payload = None
    error = 22
    try:
        if not valid(request, options):
            return error
        if entry is None:
            try:
                path = k.c_string(args[0])
            except Exception as exc:
                if isinstance(exc, ValueError) or type(exc).__name__ == 'UcError':
                    error = 63 if str(exc).startswith('Guest C string exceeds') else 14
                    return error
                raise
            event.update(path=path, common=hex(common), volume=hex(volume), directory=hex(directory))
            guest, host, info = lookup(k, path, options & 1)
        else:
            event.update(volume=hex(volume))
            if not entry.get('host') or entry.get('pipe'):
                return error
            need_path = bool(common & 0x0c200001 or fork or directory & 6 or volume & 0x4000)
            guest, host, info, fd = descriptor_object(k, entry, need_path)
        pack = getattr(k, 'attribute_payload', None)
        if pack is None:  # Bare MachVM also handles the legacy FULLPATH and volume calls.
            from arm64_ipc import IPCKernel
            pack = IPCKernel.attribute_payload.__get__(k)
        payload = pack(guest, host, info, common, volume, directory, options,
                       fork=fork, file=file, descriptor=fd)
        error = copyout(k, buffer, size, options, payload)
    except OSError as exc:
        error = error_code(k, exc)
    finally:
        if os.environ.get('LUMENWING_FILE_METADATA_TRACE') == '1':
            try:
                diagnose(k, event, request, options, size, error, guest, host, info, payload)
            except Exception:
                pass
    return error


def diagnose(k, event, request, options, capacity, error, guest, host, info, payload):
    """Add only bounded scalar facts. Never attach raw objects, names or IDs."""
    # Keep 8 of the 64 root samples for the panel's request during a busy startup.
    budget = '_metadata_root' if guest == '/' else '_metadata_other'
    remaining = vars(k).get(budget, 64)
    # Foundation requests a link count for files and mount status for directories
    # in the same call. Only the mount status applies to the root.
    panel = guest == '/' and request[2:] in ((0x86079e0d, 0, 4, 0, 0),
                                             (0x86079e0d, 0, 4, 1, 0))
    if not remaining or (guest == '/' and remaining <= 8 and not panel):
        return
    setattr(k, budget, remaining - 1)
    row = dict(masks=list(request[2:]), options=options, capacity=capacity, error=error,
               root=None if guest is None else guest == '/', fd=event.get('number') == 228)
    if isinstance(payload, bytes):
        size = len(payload) + 4
        row.update(needed=size, written=0 if error else min(size, capacity), truncated=capacity < size)
        if request[2] & RETURNED:
            row['returned'] = list(struct.unpack_from('<5I', payload))
        if panel and len(payload) >= 140:
            delta, length = struct.unpack_from('<iI', payload, 20)
            fsid, aux, kind = struct.unpack_from('<3I', payload, 28)
            fileid, parent, mount = struct.unpack_from('<QQI', payload, 120)
            statbuf = k.stat_bytes(info, host)
            row['checks'] = dict(name=delta == 120 and length == 2 and payload[140:142] == b'/\0',
                                 fsid=(fsid, aux) == (struct.unpack_from('<I', statbuf)[0], 0),
                                 directory=kind == 2, parent=parent == 1, mount=mount == 1,
                                 file_id=fileid == struct.unpack_from('<Q', statbuf, 8)[0])
    event['fileMetadata'] = row
    live = os.environ.get('LUMENWING_LIVE_DIR')
    if live:
        import json
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(os.path.join(live, 'file-metadata.jsonl'), flags, 0o600)
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.write(fd, (json.dumps(row, separators=(',', ':')) + '\n').encode())
        finally:
            os.close(fd)
