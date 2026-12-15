"""Best-effort process lifecycle events. No descriptors or locks survive a call."""
import json
import os
import stat
import time

LIMIT = 8 << 20
NAME = 'launches.jsonl'
KINDS = ('open', 'close', 'dup2', 'inherit', 'fileport_dup2', 'chdir')
PHASES = ('root', 'decision', 'forked', 'start', 'applied', 'exec', 'gate', 'resume',
          'terminate', 'exit', 'report', 'eof', 'wait', 'fork_error')
NUMBERS = {'status', 'errno', 'host_wait', 'guest_wait', 'signal', 'suspended',
           'argc', 'envc', 'closed_default', 'cwd_ok', 'action_count', 'sampled',
           'standard', 'ordinary', 'negative', 'pipe_ok', 'setexec', 'fork_only',
           'validation_ok', *KINDS}


def nonce():
    return os.urandom(16).hex()


def _append(folder, record):
    import fcntl  # Optional Linux-only diagnostics. Keep imports portable.
    data = b'\n' + json.dumps(record, separators=(',', ':')).encode('ascii') + b'\n'
    if len(data) > 1536:
        return
    directory = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            return
        fd = os.open(NAME, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_CLOEXEC |
                     os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    info.st_uid != os.geteuid() or info.st_mode & 0o077):
                return
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.fstat(fd).st_size + len(data) <= LIMIT:
                os.write(fd, data)  # short lines are discarded by the analyzer
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def start():
    try:
        folder = os.getenv('LUMENWING_SPAWN_AUDIT_DIR')
        if not folder or not os.path.isabs(folder) or os.path.normpath(folder) != folder:
            return None
        audit = Audit(folder, nonce(), time.monotonic_ns())
        audit.emit('root')
        return audit
    except Exception:
        return None


class Audit:
    def __init__(self, folder, clock, epoch, parent=None):
        self.folder, self.clock, self.epoch = folder, clock, epoch
        self.task = self.image = nonce()
        self.parent = parent.task if parent else None
        self.source = parent.image if parent else None
        self.generation = 0
        self.children = {}

    def emit(self, phase, *, error=None, **fields):
        try:
            if phase not in PHASES:
                return
            with open('/proc/self/stat', 'rb') as f:
                birth = int(f.read(4096).rsplit(b')', 1)[1].split()[19])
            row = dict(v=1, clock=self.clock, task=self.task, parent=self.parent,
                       source=self.source, image=self.image, generation=self.generation,
                       event=nonce(), phase=phase, pid=os.getpid(), birth=birth,
                       ns=time.monotonic_ns()-self.epoch)
            if error:
                row['error'] = ('signal' if isinstance(error, str) and error.startswith('killed by signal ')
                                else 'action' if type(error).__name__ == "ActionError" else 'guest')
            for key, value in fields.items():
                if key in NUMBERS and type(value) in (int, bool) and -(1 << 32) <= value < 1 << 32:
                    row[key] = int(value)
            _append(self.folder, row)
        except Exception:
            pass

    def decision(self, actions=(), request=None, *, error=0, close=False, replace=False, fork=False, cwd_ok=None):
        try:
            target = self if replace else Audit(self.folder, self.clock, self.epoch, self)
            counts = dict.fromkeys(KINDS, 0)
            counts.update(negative=0, standard=0, ordinary=0)
            for a in actions[:512]:
                kind = a[0]
                if kind not in KINDS:
                    continue
                counts[kind] += 1
                for fd in (a[1:3] if kind == 'dup2' else a[2:3] if kind == 'fileport_dup2'
                           else () if kind == 'chdir' else a[1:2]):
                    counts['negative' if fd < 0 else 'standard' if fd < 3 else 'ordinary'] += 1
            if request is not None:
                counts.update(argc=len(request.argv), envc=len(request.env),
                              suspended=bool(request.start_suspended))
            if cwd_ok is None and not error and counts['chdir']:
                cwd_ok = True
            target.emit('decision', cwd_ok=cwd_ok, action_count=len(actions), sampled=min(len(actions), 512),
                        errno=error, validation_ok=not error, closed_default=close,
                        setexec=replace, fork_only=fork, **counts)
            return target
        except Exception:
            return None

    def exec(self, request):
        try:
            self.image = nonce()
            self.generation += 1
            self.emit('exec', argc=len(request.argv), envc=len(request.env))
        except Exception:
            pass

    def remember(self, child, ticket):
        try:
            if ticket is not None:
                ticket.emit('forked')
                if len(self.children) < 4096:
                    self.children[id(child)] = ticket  # in-memory only
        except Exception:
            pass

    def observe(self, child, phase, **fields):
        try:
            ticket = (self.children.pop if phase == 'wait' else self.children.get)(id(child), None)
            if ticket:
                ticket.emit(phase, **fields)
        except Exception:
            pass
