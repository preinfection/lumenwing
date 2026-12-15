"""CPU-free adapter. Compile production methods and the exact syscall branches."""
import ast
import os
from pathlib import Path
import stat
import struct
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'wsl'))


def load(root):
    view = ast.parse('class View: pass')
    body = view.body[0].body
    for module, cls, methods, cases in (
            ('arm64_mach', 'MachVM',
             'supports_lookup_steps working_directory view_candidates view_bundles bundle_child bundle_children host_path '
             'link_at absolute_link_target guest_realpath mount_flags writable_host view_directories '
             'directory_listing stat_bytes file_call_rest symlink_in_path', (228,)),
            ('arm64_ipc', 'IPCKernel', 'attribute_payload answer_getattrlist', (347, 461))):
        tree = ast.parse((root/'wsl'/(module+'.py')).read_text())
        view.body[:0] = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                         and n.name == 'followed_links_exceed']
        members = next(c for c in tree.body if isinstance(c, ast.ClassDef) and c.name == cls).body
        body.extend(m for m in members if isinstance(m, ast.FunctionDef) and m.name in methods.split())
        trap = next(m for m in members if isinstance(m, ast.FunctionDef) and m.name == 'bsd_trap')
        for number in cases:
            branch = next(b for b in trap.body if isinstance(b, ast.If)
                          and ast.unparse(b.test) == f'number == {number}')
            func = ast.parse(f'def syscall_{number}(self,number,pc,args,event): pass').body[0]
            func.body = [branch]
            body.append(func)
    env = dict(os=os, struct=struct, Path=Path, stat=stat, read_x=lambda m, n: m.args[:n])
    exec(compile(ast.fix_missing_locations(view), '<filesystem methods>', 'exec'), env)
    return env['View']


def harness(root=ROOT):
    class Host(load(root)):
        main_path = None
        DARWIN_ERRNO = {40: 62, 36: 63}
        WRITABLE_PREFIXES = ('/work', '/tmp', '/private/tmp')
        def __init__(self, layers):
            self.file_roots = (layers, None)
            self.view_allowed = [str(p) for p in layers]
            self.writable_root = str(layers[0])
            self.process_support = SimpleNamespace(working_directory='/work')
            self.current = SimpleNamespace()
            self.threads = {1: self.current}
            self.files = {}
            self.machine = self
            self.lookups = self.links = 0
            self.fail = None

        def supports_lookup_steps(self):
            # This harness wraps the kernel methods to count them. Older trees
            # lack this protocol, and per-instance overrides may be single-arg.
            return (hasattr(super(), 'supports_lookup_steps') and
                    getattr(self.host_path, '__func__', None) is Host.host_path and
                    getattr(self.link_at, '__func__', None) is Host.link_at)

        def host_path(self, *args):
            self.lookups += 1
            return super().host_path(*args)

        def link_at(self, *args):
            self.links += 1
            return super().link_at(*args)

        def open_path(self, *args):
            raise AssertionError('unexpected open')

        def c_string(self, address):
            if self.fail == 'name':
                raise ValueError('Unmapped guest memory read')
            assert address == 100
            return self.path

        def read(self, address, size):
            if self.fail == 'read':
                raise ValueError('Unmapped guest memory read')
            if self.fail == 'short':
                return b''
            assert address == 200
            return self.request[:size]

        def record(self, event):
            self.event = event

        def writable_pointer(self, addr, size):
            if addr == 280 and size == 8:
                return True
            return self.fail != 'write' and 300 <= addr <= 300+self.cap-size

        def mem_write(self, addr, data):
            assert self.writable_pointer(addr, len(data))
            if addr == 280:
                self.cookie, = struct.unpack('<q', data)
                return
            pos = addr-300+16
            self.area[pos:pos+len(data)] = data
            self.used = max(self.used, pos+len(data)-16)

        def bsd_return(self, pc, event, value, error):
            self.value, self.error = value, error

        def bsd_finish(self, pc, value, error):
            self.error, self.value = (value, 0) if error else (0, value)

        def ask(self, path='/', common=0, volume=0, directory=0, file=0, fork=0,
                options=0, cap=512, number=220, fd=3, count=5, reserved=0):
            self.path, self.cap = path, cap
            self.request = struct.pack('<HH5I', count, reserved, common, volume, directory, file, fork)
            self.area = bytearray(b'\xa5')*(cap+32)
            self.error, self.used, self.value = None, 0, None
            first = 100 if number == 220 else fd
            self.args = (first, 200, 300, cap, options, 0, 0, 0)
            self.event = dict(number=number)
            if number == 220:
                assert self.answer_getattrlist(0)
            elif number in (228, 347, 461):
                if number == 347:
                    self.args = (300, cap, 0)
                getattr(self, f'syscall_{number}')(number, 0, self.args, self.event)
            else:
                args = (fd, 100, 300, options) if number == 470 else (
                    100 if number in (338, 340, 345) else fd, 300, 0, 0)
                if number == 344:
                    args = fd, 300, cap, 280
                self.value, self.error = self.file_call_rest(number, args, self.event)
            assert self.error is not None
            assert self.area[:16] == b'\xa5'*16 and self.area[16+self.used:] == b'\xa5'*(cap+16-self.used)
            if self.error:
                assert self.used == 0
            return bytes(self.area[16:16+self.used])

        def entry(self, path, fd=3, hold=True):
            host = self.host_path(path)
            directory = os.path.isdir(host)
            entry = dict(path=path, host=host, directory=directory, position=0,
                         handle=None if directory else open(host, 'rb'))
            if directory and hold:
                from arm64_thread_directories import DirectoryReference
                entry['_native_directory'] = DirectoryReference(self, path, host)
            self.files[fd] = entry
            return entry

        def close(self):
            for e in self.files.values():
                for key in ('handle', '_native_directory'):
                    if e.get(key):
                        e[key].close()
            self.files.clear()
            for obj in [self.process_support, self.current, *self.threads.values()]:
                for key in ('_thread_directory', '_process_directory'):
                    ref = vars(obj).pop(key, None)
                    if ref is not None:
                        ref.close()
    return Host
