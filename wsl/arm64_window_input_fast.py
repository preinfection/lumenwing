"""Event-driven input, guest-watch, and CoreAnimation commit watcher using Linux inotify.

Replaces main-thread Path.stat / os.path.exists / os.listdir polling in arm64_window_input.py
with an inotify watcher (pyinotify when installed, otherwise raw libc inotify via ctypes)
covering:
  - <LUMENWING_INPUT_DIR>/*.json and trace-on
  - <live>/guest-watch.txt and request files (threads-dump-request, watch-on, messages-on,
    watch-at.json, calls-on)
  - <live>/ca-commits/*-commit.json and capture-format.json

On native Linux filesystems (ext4, tmpfs), events are queued asynchronously by the kernel in a
non-blocking inotify descriptor with zero userspace threads (staying completely fork-safe for
arm64_process.py's posix_spawn). On WSL2 9P (/mnt/c, V9FS_MAGIC 0x01021997), where kernel
inotify_add_watch succeeds without emitting host VFS notifications, an off-main-thread scanner
relays directory deltas into a real local /tmp inotify descriptor so the emulator main thread
still executes zero stat/exists syscalls during steady-state execution.
"""
from arm64_host_wait import select_fds as _macrun_host_select
import atexit
import ctypes
import ctypes.util
import errno
import os
import pathlib
import select
import shutil
import struct
import sys
import tempfile
import threading
import time

try:
    import pyinotify as _pyinotify  # Optional; raw ctypes inotify is used when absent.
except ImportError:
    _pyinotify = None

IN_ACCESS = 0x00000001
IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ISDIR = 0x40000000

IN_CLOEXEC = 0x00080000
IN_NONBLOCK = 0x00000800

WATCH_MASK = (
    IN_MODIFY
    | IN_ATTRIB
    | IN_CLOSE_WRITE
    | IN_MOVED_FROM
    | IN_MOVED_TO
    | IN_CREATE
    | IN_DELETE
    | IN_DELETE_SELF
    | IN_MOVE_SELF
)
PRESENT_MASK = IN_CREATE | IN_CLOSE_WRITE | IN_MOVED_TO | IN_MODIFY | IN_ATTRIB
ABSENT_MASK = IN_DELETE | IN_MOVED_FROM

V9FS_MAGIC = 0x01021997
LIVE_REQUEST_FILES = frozenset({'threads-dump-request', 'watch-on', 'messages-on', 'watch-at.json', 'calls-on'})
INPUT_REQUEST_FILES = frozenset({'trace-on'})
EVENT_HEADER = struct.Struct('<iIII')


def wait_for_input(kernel,seconds):
    """Interrupt an idle sleep on the existing input watch, without faking a timeout.

    The scheduler polls/delivers the actual event after this returns. Other watch
    notifications may wake it too; they do not make any guest thread runnable.
    """
    if seconds<=0:return
    binding=getattr(kernel,'_input_watcher_binding',None)
    watcher=binding[2] if binding is not None else None
    if watcher is not None and watcher.owner_pid==os.getpid() and not watcher._closed and watcher._fd>=0:
        _macrun_host_select([watcher._fd],[],[],seconds)
    else:time.sleep(seconds)

_LIBC = None
_LIBC_READY = None
_ENV_DATA = getattr(os.environ, '_data', None)


def _env_str(key_str, key_bytes):
    if _ENV_DATA is not None:
        raw = _ENV_DATA.get(key_bytes)
        return None if raw is None else raw.decode('utf-8', 'surrogateescape')
    return os.environ.get(key_str)


def _load_libc():
    global _LIBC, _LIBC_READY
    if _LIBC_READY is not None:
        return _LIBC if _LIBC_READY else None
    if not sys.platform.startswith('linux'):
        _LIBC_READY = False
        return None
    try:
        name = ctypes.util.find_library('c') or 'libc.so.6'
        libc = ctypes.CDLL(name, use_errno=True)
        libc.inotify_init1.argtypes = [ctypes.c_int]
        libc.inotify_init1.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        libc.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
        libc.inotify_rm_watch.restype = ctypes.c_int
        probe_fd = libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if probe_fd < 0:
            _LIBC_READY = False
            return None
        os.close(probe_fd)
        _LIBC = libc
        _LIBC_READY = True
        return libc
    except Exception:
        _LIBC_READY = False
        return None


def is_inotify_available():
    """True when Linux inotify (via pyinotify or libc ctypes) is usable and not disabled."""
    if _ENV_DATA is not None:
        if _ENV_DATA.get(b'LUMENWING_DISABLE_INOTIFY') == b'1':
            return False
    elif os.environ.get('LUMENWING_DISABLE_INOTIFY') == '1':
        return False
    if _LIBC_READY is True:
        return True
    if _pyinotify is not None and sys.platform.startswith('linux'):
        return True
    return _load_libc() is not None


def _statfs_magic(path):
    """Filesystem f_type magic for path (or nearest existing ancestor), or 0 if unknown."""
    libc = _load_libc()
    if libc is None:
        return 0
    candidate = os.path.abspath(str(path))
    while candidate and not os.path.exists(candidate):
        parent = os.path.dirname(candidate)
        if parent == candidate:
            break
        candidate = parent
    buf = (ctypes.c_uint64 * 16)()
    try:
        fn = getattr(libc, 'statfs64', None) or getattr(libc, 'statfs', None)
        if fn is None:
            return 0
        if fn(os.fsencode(candidate), ctypes.byref(buf)) != 0:
            return 0
        return int(buf[0]) & 0xFFFFFFFF
    except Exception:
        return 0


def _is_commit_manifest(name):
    if not name.endswith('-commit.json'):
        return None
    prefix = name[:-12]
    return int(prefix) if prefix.isdigit() else None


class InotifyInputWatcher:
    """Watches input_dir, live_dir (guest-watch.txt + request flags), and ca-commits/*-commit.json."""

    def __init__(self, folder, commits_dir=None):
        libc = _load_libc()
        if libc is None:
            raise OSError(errno.ENOSYS, 'inotify is unavailable on this platform')
        self._libc = libc
        self.owner_pid = os.getpid()
        self.input_dir = os.path.abspath(str(folder))
        self.live_dir = os.path.dirname(self.input_dir)
        self.commits_dir = os.path.abspath(str(commits_dir)) if commits_dir else os.path.join(self.live_dir, 'ca-commits')
        self.backend = 'pyinotify+inotify' if _pyinotify is not None else 'ctypes-inotify'

        self._lock = threading.Lock()
        self._closed = False
        self._fd = libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if self._fd < 0:
            err = ctypes.get_errno() or errno.ENOSYS
            raise OSError(err, os.strerror(err))

        self._wd_to_role = {}
        self._role_to_wd = {}

        self.pending_inputs = set()
        self.request_flags = set()
        self.guest_watch_exists = False
        self.guest_watch_seq = 0
        self.guest_watch_updated_at = 0.0
        self.commit_files = set()
        self.commit_timestamps = {}
        self.latest_commit_index = None
        self.capture_format_seq = 0
        self.events_processed = 0

        self._dirty = False
        self._last_poll_mono = 0.0
        self._consecutive_tight_polls = 0
        self._next_peek_mono = 0.0

        magic = _statfs_magic(self.input_dir) or _statfs_magic(self.live_dir)
        self.uses_v9fs_relay = (magic == V9FS_MAGIC)
        self._relay_dir = None
        self._relay_file = None
        self._v9fs_snapshot = None
        self._relay_thread = None

        with self._lock:
            if self.uses_v9fs_relay:
                self._relay_dir = tempfile.mkdtemp(prefix=f'macrun-inotify-{self.owner_pid}-')
                self._relay_file = os.path.join(self._relay_dir, 'pulse')
                self._add_watch_locked('relay', self._relay_dir)
                self._sync_from_filesystem_locked()
            else:
                self._attach_watches_locked()

        if self.uses_v9fs_relay:
            self._relay_thread = threading.Thread(
                target=self._v9fs_relay_loop,
                name='macrun-v9fs-inotify-relay',
                daemon=True,
            )
            self._relay_thread.start()

    def _add_watch_locked(self, role, path):
        if self._closed or not path or not os.path.isdir(path):
            return False
        if self._role_to_wd.get(role) is not None:
            return True
        wd = self._libc.inotify_add_watch(self._fd, os.fsencode(path), WATCH_MASK)
        if wd < 0:
            return False
        self._wd_to_role[wd] = role
        self._role_to_wd[role] = wd
        return True

    def _attach_watches_locked(self):
        # Add watches BEFORE seeding directory entries so no file created between
        # mkdir and inotify_add_watch can slip through unrecorded.
        if self._add_watch_locked('live', self.live_dir):
            self._seed_live_locked()
        if self._add_watch_locked('input', self.input_dir):
            self._seed_input_locked()
        if self._add_watch_locked('commits', self.commits_dir):
            self._seed_commits_locked()

    def _seed_input_locked(self):
        try:
            with os.scandir(self.input_dir) as it:
                for entry in it:
                    name = entry.name
                    if name in INPUT_REQUEST_FILES:
                        self.request_flags.add(name)
                    elif name.endswith('.json') and not name.startswith('.'):
                        self.pending_inputs.add(name)
        except OSError:
            pass

    def _seed_live_locked(self):
        try:
            with os.scandir(self.live_dir) as it:
                for entry in it:
                    name = entry.name
                    if name in LIVE_REQUEST_FILES:
                        self.request_flags.add(name)
                    elif name == 'guest-watch.txt':
                        self.guest_watch_exists = True
                        self.guest_watch_seq += 1
                        self.guest_watch_updated_at = time.time()
        except OSError:
            pass

    def _seed_commits_locked(self):
        now = time.time()
        try:
            with os.scandir(self.commits_dir) as it:
                for entry in it:
                    name = entry.name
                    idx = _is_commit_manifest(name)
                    if idx is not None:
                        self.commit_files.add(name)
                        self.commit_timestamps.setdefault(idx, now)
                        if self.latest_commit_index is None or idx > self.latest_commit_index:
                            self.latest_commit_index = idx
                    elif name == 'capture-format.json':
                        self.capture_format_seq += 1
        except OSError:
            pass

    def _collect_v9fs_snapshot(self, include_ancillary=True):
        """Scan 9P directories outside self._lock so main-thread polls never block on 9P RPCs."""
        inputs = set()
        input_req = set()
        try:
            with os.scandir(self.input_dir) as it:
                for entry in it:
                    name = entry.name
                    if name in INPUT_REQUEST_FILES:
                        input_req.add(name)
                    elif name.endswith('.json') and not name.startswith('.'):
                        inputs.add(name)
        except OSError:
            pass

        if not include_ancillary and self._v9fs_snapshot is not None:
            _, prev_live_flags, gw_stat, prev_commits, fmt_stat = self._v9fs_snapshot
            return (frozenset(inputs), prev_live_flags, gw_stat, prev_commits, fmt_stat), input_req

        live_flags = set()
        gw_stat = None
        commits = set()
        fmt_stat = None

        try:
            with os.scandir(self.live_dir) as it:
                for entry in it:
                    name = entry.name
                    if name in LIVE_REQUEST_FILES:
                        live_flags.add(name)
                    elif name == 'guest-watch.txt':
                        try:
                            st = entry.stat()
                            gw_stat = (st.st_size, st.st_mtime_ns)
                        except OSError:
                            gw_stat = (0, 0)
        except OSError:
            pass

        try:
            with os.scandir(self.commits_dir) as it:
                for entry in it:
                    name = entry.name
                    idx = _is_commit_manifest(name)
                    if idx is not None:
                        commits.add(name)
                    elif name == 'capture-format.json':
                        try:
                            st = entry.stat()
                            fmt_stat = (st.st_size, st.st_mtime_ns)
                        except OSError:
                            fmt_stat = (0, 0)
        except OSError:
            pass

        return (frozenset(inputs), frozenset(live_flags), gw_stat, frozenset(commits), fmt_stat), input_req

    def _apply_v9fs_snapshot_locked(self, snapshot, input_req):
        full = (snapshot[0], snapshot[1] | frozenset(input_req), snapshot[2], snapshot[3], snapshot[4])
        if full == self._v9fs_snapshot:
            return False
        prev_gw = self._v9fs_snapshot[2] if self._v9fs_snapshot is not None else None
        prev_fmt = self._v9fs_snapshot[4] if self._v9fs_snapshot is not None else None
        self._v9fs_snapshot = full
        self.pending_inputs = set(snapshot[0])
        self.request_flags = set(snapshot[1]) | set(input_req)
        gw_stat = snapshot[2]
        if gw_stat is not None:
            self.guest_watch_exists = True
            if gw_stat != prev_gw:
                self.guest_watch_seq += 1
                self.guest_watch_updated_at = time.time()
        else:
            self.guest_watch_exists = False
        now = time.time()
        commits = set(snapshot[3])
        new_commits = commits - self.commit_files
        self.commit_files = commits
        for name in new_commits:
            idx = _is_commit_manifest(name)
            if idx is not None:
                self.commit_timestamps[idx] = now
                if self.latest_commit_index is None or idx > self.latest_commit_index:
                    self.latest_commit_index = idx
        fmt_stat = snapshot[4]
        if fmt_stat is not None and fmt_stat != prev_fmt:
            self.capture_format_seq += 1
        self._dirty = True
        return True

    def _sync_from_filesystem_locked(self):
        snapshot, input_req = self._collect_v9fs_snapshot(include_ancillary=True)
        return self._apply_v9fs_snapshot_locked(snapshot, input_req)

    def _v9fs_relay_loop(self):
        interval = float(os.environ.get('LUMENWING_V9FS_SCAN_SECONDS', '0.006'))
        tick = 0
        while not self._closed:
            time.sleep(interval)
            if self._closed:
                break
            tick += 1
            snapshot, input_req = self._collect_v9fs_snapshot(include_ancillary=(tick % 32 == 0))
            changed = False
            with self._lock:
                if not self._closed:
                    changed = self._apply_v9fs_snapshot_locked(snapshot, input_req)
            if changed and self._relay_file:
                try:
                    with open(self._relay_file, 'wb') as handle:
                        handle.write(b'1')
                except OSError:
                    pass

    def _read_fd_locked(self):
        if self._closed or self._fd < 0:
            return 0
        count = 0
        while True:
            try:
                raw = os.read(self._fd, 65536)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                break
            if not raw:
                break
            pos = 0
            limit = len(raw)
            while pos + EVENT_HEADER.size <= limit:
                wd, mask, _cookie, name_len = EVENT_HEADER.unpack_from(raw, pos)
                pos += EVENT_HEADER.size
                raw_name = raw[pos:pos + name_len]
                pos += name_len
                name = raw_name.split(b'\0', 1)[0].decode('utf-8', errors='surrogateescape')
                count += 1
                self.events_processed += 1
                self._apply_event_locked(wd, mask, name)
        if count:
            self._dirty = True
        return count

    def _apply_event_locked(self, wd, mask, name):
        if mask & IN_Q_OVERFLOW:
            self._resync_all_locked()
            return
        role = self._wd_to_role.get(wd)
        if role is None:
            return
        if mask & (IN_IGNORED | IN_DELETE_SELF | IN_MOVE_SELF):
            self._wd_to_role.pop(wd, None)
            if self._role_to_wd.get(role) == wd:
                self._role_to_wd.pop(role, None)
            if role == 'input':
                self.pending_inputs.clear()
                self.request_flags.difference_update(INPUT_REQUEST_FILES)
            return
        if role == 'relay':
            self._dirty = True
            return
        if not name:
            return

        if role == 'input':
            if name in INPUT_REQUEST_FILES:
                if mask & PRESENT_MASK:
                    self.request_flags.add(name)
                elif mask & ABSENT_MASK:
                    self.request_flags.discard(name)
            elif name.endswith('.json') and not name.startswith('.'):
                if mask & (IN_CREATE | IN_CLOSE_WRITE | IN_MOVED_TO):
                    self.pending_inputs.add(name)
                elif mask & ABSENT_MASK:
                    self.pending_inputs.discard(name)
        elif role == 'live':
            input_leaf = os.path.basename(self.input_dir)
            commits_leaf = os.path.basename(self.commits_dir)
            if name == input_leaf and (mask & PRESENT_MASK):
                if self._add_watch_locked('input', self.input_dir):
                    self._seed_input_locked()
            elif name == commits_leaf and (mask & PRESENT_MASK):
                if self._add_watch_locked('commits', self.commits_dir):
                    self._seed_commits_locked()
            elif name in LIVE_REQUEST_FILES:
                if mask & PRESENT_MASK:
                    self.request_flags.add(name)
                elif mask & ABSENT_MASK:
                    self.request_flags.discard(name)
            elif name == 'guest-watch.txt':
                if mask & PRESENT_MASK:
                    self.guest_watch_exists = True
                    self.guest_watch_seq += 1
                    self.guest_watch_updated_at = time.time()
                elif mask & ABSENT_MASK:
                    self.guest_watch_exists = False
        elif role == 'commits':
            idx = _is_commit_manifest(name)
            if idx is not None:
                if mask & PRESENT_MASK:
                    self.commit_files.add(name)
                    self.commit_timestamps[idx] = time.time()
                    if self.latest_commit_index is None or idx > self.latest_commit_index:
                        self.latest_commit_index = idx
                elif mask & ABSENT_MASK:
                    self.commit_files.discard(name)
            elif name == 'capture-format.json' and (mask & PRESENT_MASK):
                self.capture_format_seq += 1

    def _resync_all_locked(self):
        self.pending_inputs.clear()
        self.request_flags.clear()
        self.commit_files.clear()
        self._attach_watches_locked()

    def drain(self, force_sync=False):
        with self._lock:
            if self._closed:
                return
            if self.uses_v9fs_relay:
                if force_sync:
                    self._sync_from_filesystem_locked()
                self._read_fd_locked()
            else:
                if ('input' not in self._role_to_wd or 'commits' not in self._role_to_wd) and force_sync:
                    self._attach_watches_locked()
                self._read_fd_locked()
            self._dirty = False

    def has_pending_requests(self, kernel):
        if getattr(kernel, 'guest_watch', None) is not None:
            return True
        flags = self.request_flags
        if not flags:
            return False
        if 'threads-dump-request' in flags or 'watch-on' in flags:
            return True
        if 'trace-on' in flags and not getattr(kernel, 'input_trace_installed', False):
            return True
        return False

    def take_input_paths(self):
        with self._lock:
            if not self.pending_inputs:
                return []
            names = sorted(self.pending_inputs)
            self.pending_inputs.clear()
        base = pathlib.Path(self.input_dir)
        return [base / name for name in names]

    def has_commit(self, index):
        return f'{index}-commit.json' in self.commit_files

    def snapshot(self):
        """Non-syscall view of watched guest-watch.txt, *-commit.json, and input state."""
        with self._lock:
            return dict(
                backend=self.backend,
                uses_v9fs_relay=self.uses_v9fs_relay,
                pending_inputs=sorted(self.pending_inputs),
                request_flags=sorted(self.request_flags),
                guest_watch_exists=self.guest_watch_exists,
                guest_watch_seq=self.guest_watch_seq,
                guest_watch_updated_at=self.guest_watch_updated_at,
                latest_commit_index=self.latest_commit_index,
                commit_count=len(self.commit_files),
                commit_timestamps=dict(self.commit_timestamps),
                capture_format_seq=self.capture_format_seq,
                events_processed=self.events_processed,
            )

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            fd = self._fd
            self._fd = -1
            relay_dir = self._relay_dir
            self._relay_dir = None
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if relay_dir and self.owner_pid == os.getpid():
            shutil.rmtree(relay_dir, ignore_errors=True)


_WATCHERS_LOCK = threading.Lock()
_WATCHERS = {}
_MAX_WATCHERS = 16


def _reset_watchers_in_child():
    """Forked children get their own fresh watcher table and never share parent inotify fds."""
    global _WATCHERS_LOCK, _WATCHERS
    old = list(_WATCHERS.values())
    _WATCHERS_LOCK = threading.Lock()
    _WATCHERS = {}
    for watcher in old:
        watcher._closed = True
        if watcher._fd >= 0:
            try:
                os.close(watcher._fd)
            except OSError:
                pass
            watcher._fd = -1


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_watchers_in_child)


def get_watcher(folder, commits_dir=None):
    """Return the active InotifyInputWatcher for folder, creating it on first use."""
    key = (os.path.abspath(str(folder)), os.path.abspath(str(commits_dir)) if commits_dir else '')
    with _WATCHERS_LOCK:
        watcher = _WATCHERS.get(key)
        if watcher is not None and not watcher._closed and watcher.owner_pid == os.getpid():
            return watcher
        if len(_WATCHERS) >= _MAX_WATCHERS:
            oldest_key = next(iter(_WATCHERS))
            old = _WATCHERS.pop(oldest_key, None)
            if old is not None:
                old.close()
        watcher = InotifyInputWatcher(folder, commits_dir=commits_dir)
        _WATCHERS[key] = watcher
        return watcher


def close_all_watchers():
    with _WATCHERS_LOCK:
        watchers = list(_WATCHERS.values())
        _WATCHERS.clear()
    for watcher in watchers:
        watcher.close()


atexit.register(close_all_watchers)


def poll_input_fast(kernel, deliver_paths, handle_requests):
    """Event-driven replacement for arm64_window_input.poll_input's filesystem polling loop."""
    if _ENV_DATA is not None:
        raw_folder = _ENV_DATA.get(b'LUMENWING_INPUT_DIR')
        if not raw_folder:
            return 0
        raw_commits = _ENV_DATA.get(b'LUMENWING_COMMITS_DIR')
    else:
        raw_folder = os.environ.get('LUMENWING_INPUT_DIR')
        if not raw_folder:
            return 0
        raw_commits = os.environ.get('LUMENWING_COMMITS_DIR')

    kdict = getattr(kernel, '__dict__', None)
    binding = kdict.get('_input_watcher_binding') if kdict is not None else getattr(kernel, '_input_watcher_binding', None)
    if (
        binding is not None
        and binding[0] == raw_folder
        and binding[1] == raw_commits
        and not binding[2]._closed
        and binding[2].owner_pid == os.getpid()
    ):
        watcher = binding[2]
        folder = binding[3]
    else:
        folder = raw_folder.decode('utf-8', 'surrogateescape') if isinstance(raw_folder, bytes) else raw_folder
        commits_dir = raw_commits.decode('utf-8', 'surrogateescape') if isinstance(raw_commits, bytes) else raw_commits
        watcher = get_watcher(folder, commits_dir=commits_dir)
        if kdict is not None:
            kdict['_input_watcher_binding'] = (raw_folder, raw_commits, watcher, folder)
    now = time.monotonic()

    explicit_reset = (kdict.get('input_next_poll', 0) if kdict is not None else getattr(kernel, 'input_next_poll', 0)) == 0
    dt = now - watcher._last_poll_mono
    watcher._last_poll_mono = now
    if dt > 0.005 or explicit_reset:
        watcher._consecutive_tight_polls = 0
    else:
        watcher._consecutive_tight_polls += 1

    gw = kdict.get('guest_watch') if kdict is not None else getattr(kernel, 'guest_watch', None)
    next_req = kdict.get('input_next_request_poll', 0) if kdict is not None else getattr(kernel, 'input_next_request_poll', 0)
    request_due = now >= next_req or gw is not None

    # Fast zero-syscall return inside tight MachVM.time_trap loops when nothing changed.
    if (
        not explicit_reset
        and not watcher._dirty
        and not watcher.pending_inputs
        and watcher._consecutive_tight_polls > 2
        and now < watcher._next_peek_mono
        and not (request_due and watcher.has_pending_requests(kernel))
    ):
        return 0

    if watcher.uses_v9fs_relay and not explicit_reset:
        # On 9P, the background relay thread populates pending_inputs and sets _dirty;
        # the main thread never calls scandir/stat across 9P during steady-state traps!
        if watcher._dirty:
            watcher.drain(force_sync=False)
    else:
        watcher.drain(force_sync=explicit_reset)
    watcher._next_peek_mono = now + 0.002
    kernel.input_next_poll = now + 0.05

    if request_due:
        kernel.input_next_request_poll = now + 1.0
        if watcher.has_pending_requests(kernel):
            handle_requests(kernel, folder, watcher)
            watcher.drain(force_sync=watcher.uses_v9fs_relay)

    paths = watcher.take_input_paths()
    if not paths:
        return 0
    return deliver_paths(kernel, folder, paths)
