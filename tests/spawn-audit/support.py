"""Use real supplied MachVM method bodies and directory code, stub missing runner edges."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'wsl'), str(ROOT / 'tools/spawn-audit')]
from arm64_process import ProcessSupport, ExecRequest
from arm64_thread_directories import ThreadDirectories, DirectoryReference

from arm64_mach import MachVM


class Kernel(MachVM):
    _default_nofile_limit = (12, 12)
    _max_files_per_process = 12
    WRITABLE_PREFIXES = ('/a', '/b')
    DARWIN_ERRNO = {40: 62, 24: 24}
    main_path = None
    guest_pid = 7
    guest_pgid = 7
    signal_mask = 0
    next_descriptor = 3

    def __init__(self, root, p, dirs):
        self.process_support = p
        self.writable_root = str(root)
        self.file_roots = ([root], None)
        self.view_allowed = [str(root)]
        self.files = p.files
        self.ports, self.special_ports = {}, {}
        self.machine = SimpleNamespace(retire_for_exec=lambda: None)
        self.threads = {i: SimpleNamespace() for i in (1, 2)}
        self.current = self.threads[1]
        if dirs:
            self.directories = ThreadDirectories(self)

    def view_bundles(self):
        return ()

    def bundle_child(self, path):
        return None

    def open_path(self, *args):
        raise AssertionError('unexpected open_path')


def fixture(root, dirs=True):
    for folder in ['a/child', 'b/deep']:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for name in ['a/f', 'a/child/x', 'b/data', 'b/deep/y']:
        (root / name).write_bytes(b'ABC')
    p = ProcessSupport(True)
    p.working_directory = '/a'
    p.kernel = Kernel(root, p, dirs)
    return p


def assign(k, path, thread):
    k.directories.assign(DirectoryReference(k, path, k.host_path(path)), thread)


def request():
    return ExecRequest('/never-executed', '/private-name', ('private-arg',), {'private-key': 'private-value'})


def cleanup(k):
    from arm64_spawn_actions import release
    for owner in [*k.threads.values(), k.process_support, k]:
        for key in ('_process_directory', '_thread_directory'):
            ref = vars(owner).pop(key, None)
            if ref:
                ref.close()
    release([*k.files.values(), *(p['entry'] for p in k.ports.values() if p.get('entry'))], ())
    k.files.clear()


def fd_count():
    return len(os.listdir('/proc/self/fd'))
