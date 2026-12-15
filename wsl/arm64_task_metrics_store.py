"""Bounded Linux IPC for one private run registry. No host usage sampling.

Each publisher is single-writer. Readers pin the guest registration when a
port is created. The only process lookup is the supplied birth identity helper.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import secrets
import stat
import time
import uuid

import arm64_guest_processes as registry
from arm64_task_metrics import validate

DIR = '.task-metrics'
LIMIT = 4096
SIZE = 4096
INTERVAL = 250_000_000
HEARTBEAT = 1_000_000_000
TTL = 2_000_000_000
MAX_PID = (1 << 31) - 1
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
ERRORS = (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError)


def _require(ok):
    if not ok:
        raise ValueError('invalid task metrics record')


def _number(value, low=0, high=(1 << 63) - 1):
    _require(type(value) is int and low <= value <= high)
    return value


def _owned(st):
    _require(st.st_uid == os.geteuid() and not st.st_mode & 0o022)


@contextmanager
def _directory(path, parent=None):
    fd = os.open(path, DIR_FLAGS, dir_fd=parent)
    try:
        _owned(os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _root():
    path = os.environ.get('LUMENWING_PROC_REGISTRY')
    _require(path and os.path.isabs(path) and '..' not in path.split('/'))
    parts = [v for v in path.split('/') if v and v != '.']
    _require(parts)
    fd = os.open('/', DIR_FLAGS)
    try:
        for part in parts:
            nxt = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
        _owned(os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


def _keys(pairs):
    d = dict(pairs)
    _require(len(d) == len(pairs))
    return d


def _read(folder, name, *, private=False):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    try:
        st = os.fstat(fd)
        _owned(st)
        _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= SIZE)
        if private:
            _require(not st.st_mode & 0o077)
        raw = os.read(fd, SIZE + 1)
        after = os.fstat(fd)
        _require(len(raw) == st.st_size == after.st_size and st.st_ctime_ns == after.st_ctime_ns)
        data = json.loads(raw.decode('utf8'), object_pairs_hook=_keys)
        _require(type(data) is dict)
        return data, st
    finally:
        os.close(fd)


def _entries(folder):
    with os.scandir(folder) as entries:
        for i, entry in enumerate(entries):
            _require(i < LIMIT)
            yield entry.name


def _resolve(root, guest):
    """tasks() merges duplicate guest IDs, so inspect the same v1 rows directly."""
    _number(guest, 1, MAX_PID)
    found = None
    with _directory('.guest-tasks', root) as folder:
        for name in _entries(folder):
            if not name.endswith('.json') or not name[:-5].isdecimal():
                continue
            record, st = _read(folder, name)
            _number(record['version'], 1, 1)
            host = _number(record['host_pid'], 1, MAX_PID)
            _require(name == f'{host}.json')
            pid = _number(record['guest_pid'], 1, MAX_PID)
            for key in ('parent', 'group', 'uid', 'euid'):
                _number(record[key], 0, MAX_PID)
            _require(record['uid'] == os.getuid() and record['euid'] == os.geteuid())
            ident = record['identity']
            _require(type(ident) is list and len(ident) == 2 and type(ident[0]) is str)
            _require(str(uuid.UUID(ident[0])) == ident[0])
            _number(ident[1])
            if pid != guest or registry.host_identity(host) != tuple(ident):
                continue
            _require(found is None)
            found = (pid, host, *ident, st.st_dev, st.st_ino, st.st_ctime_ns)
    _require(found is not None)
    return found


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _packet(binding, stamp, sample):
    packet = dict(version=1, binding=binding, time_ns=stamp, sample=sample)
    packet['sha256'] = hashlib.sha256(_encode(packet)).hexdigest()
    return _encode(packet)


def _verify(packet, binding, now, validator=validate):
    digest = packet.pop('sha256')
    _require(packet.keys() == {'version', 'binding', 'time_ns', 'sample'})
    _require(digest == hashlib.sha256(_encode(packet)).hexdigest())
    _number(packet['version'], 1, 1)
    _require(_encode(packet['binding']) == _encode(binding))
    _require(0 <= now - _number(packet['time_ns']) <= TTL)
    return validator(packet['sample'])


def _atomic(folder, name, data):
    _require(len(data) <= SIZE)
    # Only serialize the short capacity check and rename, never guest work.
    fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        names = set(_entries(folder))
        _require(len(names) < LIMIT)
        if name in names:
            st = os.stat(name, dir_fd=folder, follow_symlinks=False)
            _owned(st)
            _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
        tmp = '.' + secrets.token_hex(16)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        finally:
            try:
                os.unlink(tmp, dir_fd=folder)
            except FileNotFoundError:
                pass
    finally:
        fcntl.flock(folder, fcntl.LOCK_UN)


class Store:
    directory = DIR
    validator = staticmethod(validate)

    def __init__(self, kernel, clock=time.monotonic_ns):
        self.kernel = kernel
        self.clock = clock
        self._attempt = self._published = None
        self._last = None
        self._owner = os.getpid()

    def bind(self, guest):
        """Capture once at port creation. Never refresh an existing right by PID."""
        try:
            with _root() as root:
                return _resolve(root, guest)
        except ERRORS:
            return None

    def read(self, guest, binding):
        try:
            with _root() as root:
                current = _resolve(root, guest)
                _require(type(binding) is tuple and _encode(binding) == _encode(current))
                with _directory(self.directory, root) as folder:
                    packet, _ = _read(folder, f'{current[1]}.json', private=True)
                _require(_resolve(root, guest) == current)
                return _verify(packet, current, _number(self.clock()), self.validator)
        except ERRORS:
            return None

    def _own(self, root):
        _require(self._owner == os.getpid())
        current = _resolve(root, self.kernel.guest_pid)
        _require(current[1] == self._owner)
        return current

    def publish(self, ledger):
        """True only on a committed publication. Call at event-loop safe points."""
        try:
            now = _number(self.clock())
            if self._attempt is not None and now - self._attempt < INTERVAL:
                return False
            self._attempt = now
            sample = self.validator(ledger.snapshot())
            if (sample == self._last and self._published is not None
                    and now - self._published < HEARTBEAT):
                return False
            with _root() as root:
                current = self._own(root)
                try:
                    os.mkdir(self.directory, 0o700, dir_fd=root)
                except FileExistsError:
                    pass
                with _directory(self.directory, root) as folder:
                    _atomic(folder, f'{self._owner}.json', _packet(current, now, sample))
                _require(self._own(root) == current)
            self._last, self._published = sample, now
            return True
        except ERRORS:
            return False

    def withdraw(self):
        """Best effort before exec, loss of continuity or normal exit."""
        self._last = self._published = self._attempt = None
        try:
            with _root() as root:
                self._own(root)
                with _directory(self.directory, root) as folder:
                    os.unlink(f'{self._owner}.json', dir_fd=folder)
            return True
        except ERRORS:
            return False
