"""Ordered guest file actions. Checking never opens a target or edits the task."""
import os

CREATE, TRUNCATE, EXCL, NOFOLLOW = 0x200, 0x400, 0x800, 0x100
NOCTTY = 0x20000  # Darwin sys/fcntl.h
CAPTURE = object()


class ActionError(ValueError):
    def __init__(self, number):
        self.number = number
        super().__init__(f'spawn file action failed with guest errno {number}')


def require(condition, number):
    if not condition:
        raise ActionError(number)


def port_entries(k):
    return [p['entry'] for p in getattr(k, 'ports', {}).values()
            if p and p.get('kind') == 'fileport' and p.get('urefs', 0) > 0 and p.get('entry')]


def release(entries, survivors):
    """An alias (including a live fileport) keeps the open description alive."""
    live = {id(e) for e in survivors}
    for entry in entries:
        if id(entry) in live:
            continue
        live.add(id(entry))
        for resource in (entry.get('handle'), entry.get('_native_directory')):
            if resource is not None:
                try:
                    resource.close()
                except OSError:
                    pass  # A close cannot safely be retried after table publication.


class OpenView:
    """Give MachVM.open_writable and the PTY helper a private output slot."""
    def __init__(self, kernel, files, fd):
        self.kernel, self.fd = kernel, fd
        self.files = {n: e for n, e in files.items() if e is not CAPTURE}

    def lowest_descriptor(self):
        return self.fd  # addopen replaces this validated slot, even at the limit

    def __getattr__(self, name):
        return getattr(self.kernel, name)


def _path(k, cwd, name, created, flags=0):
    require(name, 2)
    if not name.startswith('/'):
        require(cwd and cwd.startswith('/'), 2)
        name = os.path.join(cwd, name)
    # Resolve links before '..'. A plain normpath would also erase missing
    # or non-directory components in paths such as regular/../existing.
    parts = [part for part in name.split('/') if part]
    resolved = []
    links = 0
    link_at = getattr(k, 'link_at', None)
    while parts:
        part = parts.pop(0)
        if part == '.':
            continue
        if part == '..':
            if resolved:
                resolved.pop()
            continue
        guest = '/' + '/'.join(resolved + [part])
        link = link_at(guest) if link_at else None
        if link:
            if not parts and not name.endswith('/'):
                require((flags & (CREATE | EXCL)) != (CREATE | EXCL), 17)
                require(not flags & NOFOLLOW, 62)
            links += 1
            require(links <= 32, 62)
            target = os.readlink(link)
            if target.startswith('/'):
                resolved.clear()
            parts[:0] = [p for p in target.split('/') if p]
            continue
        if parts or name.endswith('/'):
            require(guest not in created, 20)
            host = k.host_path(guest)
            # Some view roots expose a bundle or device without exposing
            # its ancestors. Only insist on missing prefixes before . or ..
            # or a trailing slash. The final guest lookup decides visibility.
            if host is None:
                require(parts and parts[0] not in ('.', '..'), getattr(k, 'lookup_error', 0) or 2)
            else:
                require(os.path.isdir(host), 20)
        resolved.append(part)
    return '/' + '/'.join(resolved)


class Actions:
    def __init__(self, process, execute, forked):
        self.p, self.k, self.execute = process, process.kernel, execute
        self.limit = self.k.descriptor_limit()
        self.files = dict(self.k.files)
        for fd in (1, 2):
            self.files.setdefault(fd, CAPTURE)
        if forked:
            for fd, e in list(self.files.items()):
                if e is not CAPTURE and (e.get('clofork') or e.get('kqueue') or e.get('confined')):
                    del self.files[fd]
        self.flags = {fd for fd, e in self.files.items() if e is not CAPTURE and
                      (fd in process.cloexec or e.get('cloexec'))}
        self.keep = set()
        self.created = {}
        self.owned = {}
        self.cwd = None
        self.moved = False
        self.cwd_ok = None
        self.closed_stdio = set()

    def path(self, name, flags=0):
        if name and not name.startswith('/') and self.cwd is None:
            self.cwd = self.k.working_directory
        return _path(self.k, self.cwd, name, self.created, flags)

    def open(self, fd, name, flags, mode):
        k = self.k
        path = self.path(name, flags)
        access = flags & 3
        require(access != 3, 22)
        if path.startswith('/dev/ttys'):
            from arm64_pty import open_path
            view = OpenView(k, self.files, fd)
            result = open_path(view, path, flags, check=not self.execute)
            require(result is not None, 2)
            number, error = result
            require(not error, error)
            return view.files[number] if self.execute else {}
        if path in ('/dev/null', '/dev/console'):
            if not self.execute:
                return {}
            return dict(path=path, host=os.devnull, directory=False, position=0,
                        handle=open(os.devnull, 'r+b', buffering=0), access=access)
        # Regular files cannot become controlling terminals. PTYs above
        # enforce O_NOCTTY on the host independently of the guest flag.
        require(not flags & ~(3 | 8 | NOFOLLOW | CREATE | TRUNCATE | EXCL | NOCTTY | 0x01000000 | 0x08000000), 45)
        host = self.created.get(path) or k.host_path(path)
        if not host and getattr(k, 'lookup_error', 0):
            raise ActionError(k.lookup_error)
        if flags & CREATE and flags & EXCL:
            require(host is None, 17)
        directory = host is not None and path not in self.created and os.path.isdir(host)
        if host and not directory and path not in self.created:
            require(os.path.isfile(host), 45)
        if access or flags & TRUNCATE or (flags & CREATE and not host):
            target = k.writable_host(path)
            require(target is not None, 30)
            require(not os.path.islink(target), 62)  # never follow a Linux absolute leaf
            require(not directory and not os.path.isdir(target), 21)
            require(not os.path.exists(target) or os.path.isfile(target), 45)
            if flags & CREATE and flags & EXCL:
                require(not os.path.lexists(target), 17)
            require(host is not None or flags & CREATE, 2)
            parent = os.path.dirname(target)
            require(os.path.isdir(parent), 20 if os.path.exists(parent) else 2)
            if not self.execute:
                if not host:
                    self.created[path] = target
                return {}
            view = OpenView(k, self.files, fd)
            number, error = type(k).open_writable(view, path, target, flags | NOFOLLOW, mode)
            require(not error, error)
            return view.files[number]
        require(host is not None, 2)
        if not self.execute:
            return {'directory': directory}
        entry = dict(path=path, host=host, directory=directory, position=0,
                     handle=None if directory else open(host, 'rb'))
        if directory and getattr(k, 'directories', None) is not None:
            k.directories.hold_entry(entry)
        return entry

    def discard(self, fd):
        old = self.files.pop(fd, None)
        if id(old) in self.owned and not any(e is old for e in self.files.values()):
            release([self.owned.pop(id(old))], ())

    def valid(self, fd):
        require(0 <= fd < self.limit, 9)

    def unguarded(self, fd):
        entry = self.files.get(fd)
        if entry is not None and entry is not CAPTURE:
            require(entry.get('guard') is None, 1)

    def step(self, action):
        kind, arg, *rest = action
        if kind == 'chdir':
            self.cwd_ok = False
            path = self.path(arg)
            require(path not in self.created, 20)
            host = self.k.host_path(path)
            require(host is not None, getattr(self.k, 'lookup_error', 0) or 2)
            require(os.path.isdir(host), 20)
            self.cwd, self.moved, self.cwd_ok = path, True, True
            return
        if kind not in ('open', 'close', 'inherit', 'dup2', 'fileport_dup2'):
            raise ValueError('unsupported spawn file action')
        if kind == 'fileport_dup2':
            port = self.k.ports.get(arg) or {}
            require(port.get('kind') == 'fileport' and port.get('urefs', 0) > 0 and
                    isinstance(port.get('entry'), dict) and 'handle' in port['entry'], 22)
            entry, fd = port['entry'], rest[0]
            require(entry.get('guard') is None, 1)
        else:
            self.valid(arg)
            fd = arg
            if kind != 'open':
                require(arg in self.files, 9)
                self.unguarded(arg)
                entry = self.files[arg]
                if kind == 'close':
                    self.discard(arg)
                    self.flags.discard(arg)
                    self.keep.discard(arg)
                    if arg < 3:
                        self.closed_stdio.add(arg)
                    return
                if kind == 'dup2':
                    fd = rest[0]
                    self.valid(fd)
                    require(fd == arg or entry is not CAPTURE, 45)
        self.valid(fd)
        self.unguarded(fd)
        if kind == 'open':
            entry = self.open(fd, *rest)
            if self.execute:
                self.owned[id(entry)] = entry
        if self.files.get(fd) is not entry:
            self.discard(fd)
        self.files[fd] = entry
        self.closed_stdio.discard(fd)
        self.keep.add(fd)
        self.flags.discard(fd)

    def run(self, actions, close_others):
        for action in actions:
            self.step(action)
        # attach_world installs stdin and MachVM captures absent stdout/err.
        # Explicitly leaving a standard stream closed cannot be represented.
        require(not self.closed_stdio, 45)
        if close_others:
            self.files = {fd: e for fd, e in self.files.items() if fd in self.keep}
        if not self.execute:
            return
        k = self.k
        directories = getattr(k, 'directories', None)
        if directories is not None:
            replacement = None
            if self.moved:
                from arm64_thread_directories import DirectoryReference
                host = k.host_path(self.cwd)
                require(host is not None, 2)
                replacement = DirectoryReference(k, self.cwd, host)
            directories.promote_for_exec(replacement)
        elif self.moved:
            old = vars(self.p).pop('_process_directory', None)
            if old is not None:
                old.close()
            self.p.working_directory = self.cwd
        files = {fd: e for fd, e in self.files.items() if e is not CAPTURE}
        previous = list(k.files.values())
        k.files.clear()
        k.files.update(files)
        self.p.cloexec = self.flags.intersection(files)
        # FD_CLOEXEC is per slot. A shared entry flag cannot express two
        # different values. The descriptor set is authoritative from here.
        for entry in files.values():
            if entry.get('cloexec'):
                entry['cloexec'] = False
        release(previous, [*files.values(), *port_entries(k)])


def perform(process, actions, close_others=False, *, execute=False, forked=False, facts=None):
    k = process.kernel
    saved = vars(k).get('lookup_error')
    state = Actions(process, execute, forked)
    try:
        state.run(actions, close_others)
        return 0
    except OSError as exc:
        return getattr(k, 'DARWIN_ERRNO', {}).get(exc.errno, exc.errno)
    except ActionError as exc:
        return exc.number
    finally:
        if facts is not None:
            facts['cwd_ok'] = state.cwd_ok
        if state.owned:
            release(state.owned.values(), k.files.values())
        if saved is None:
            vars(k).pop('lookup_error', None)
        else:
            k.lookup_error = saved
