import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import assign, cleanup, fd_count, fixture, request, ExecRequest
from arm64_process import SETEXEC, CLOEXEC_DEFAULT
from arm64_spawn_actions import ActionError


class Actions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.p = fixture(self.root)
        self.k = self.p.kernel
        self.addCleanup(cleanup, self.k)

    def apply(self, actions, default=False):
        self.assertEqual(self.p.check_file_actions(actions, default), 0)
        self.p.apply_file_actions(actions, default)

    def test_binary_actions(self):
        data = bytearray(8+6*1040)
        struct.pack_into('<ii', data, 0, 6, 6)
        for i in range(6):
            struct.pack_into('<iii', data, 8+1040*i, i, 5, 8)
        data[22:24] = b'f\0'
        data[5216:5218] = b'b\0'
        self.k.read = lambda where, size: data[:size]
        self.assertEqual(self.p.file_actions(len(data), 1), [
            ('open', 5, 'f', 8, 0), ('close', 5), ('dup2', 5, 8), ('inherit', 5),
            ('fileport_dup2', 5, 8), ('chdir', 'b')])
        struct.pack_into('<i', data, 8, 91)
        for size in (0, 8, len(data)):
            with self.assertRaises(ValueError):
                self.p.file_actions(size, 1)

    def test_thread_rename_setexec(self):
        k, p = self.k, self.p
        assign(k, '/b', False)
        assign(k, '/a', True)
        k.current = k.threads[2]
        assign(k, '/b/deep', True)
        k.current = k.threads[1]
        (self.root / 'a').rename(self.root / 'renamed')
        self.assertEqual(k.working_directory, '/renamed')
        old = k.directories.current_reference()
        actions = [('chdir', 'child'), ('open', 9, 'x', 0, 0)]
        args = (0, request(), {}, actions, SETEXEC | 8, (0, 42))
        self.assertEqual(p._spawn_request(0, request(), {}, actions+[('close', 10)], SETEXEC|8, (0, 9)), (0, 9))
        self.assertIs(old, k.directories.current_reference())
        self.assertEqual(k.signal_mask, 0)
        self.assertFalse(k.files)
        with self.assertRaises(ExecRequest) as outcome:
            p._spawn_request(*args)
        self.assertEqual(k.signal_mask, 42)
        self.assertEqual(k.working_directory, '/renamed/child')
        self.assertIsNone(old.fd)
        self.assertTrue(all(not hasattr(t, '_thread_directory') for t in k.threads.values()))
        p.commit_exec(outcome.exception)
        self.assertEqual(p.working_directory, '/renamed/child')
        self.assertEqual(p.files[9]['handle'].read(), b'ABC')
        (self.root / 'renamed/child').rename(self.root / 'moved')
        self.assertEqual(k.working_directory, '/moved')

    def test_symlinks_resets_and_errors(self):
        (self.root / 'a/link').symlink_to('/b/deep')
        (self.root / 'a/local').symlink_to('../b/deep')
        (self.root / 'a/loop').symlink_to('loop')
        for name in ('link', 'local'):
            self.assertEqual(self.p.check_file_actions([('chdir', name+'/..'), ('open', 3, 'data', 0, 0)]), 0)
        for name, error in [('', 2), ('loop', 62), ('f', 20), ('f/..', 20), ('nothing/..', 2)]:
            self.assertEqual(self.p.check_file_actions([('chdir', name), ('close', 11)]), error)
        self.assertEqual(self.p.check_file_actions([('open', 3, 'link', 0x100, 0)]), 62)
        self.apply([('chdir', 'link'), ('chdir', '/a'), ('open', 3, 'child', 0, 0)])
        self.assertEqual(self.k.working_directory, '/a')
        self.assertEqual(self.k.files[3]['_native_directory'].path(self.k), '/a/child')

    def test_noctty_regular_file_redirection(self):
        # LLDB's shell expansion uses these Darwin flags for its stdio.
        actions = [('open', 0, 'f', 0x20000, 0),
                   ('open', 1, 'out', 0x20601, 0o640),
                   ('open', 2, 'err', 0x20601, 0o640)]
        self.assertEqual(self.p.check_file_actions(actions, True, forked=True), 0)
        self.assertFalse((self.root/'a/out').exists())
        self.p.apply_file_actions(actions, True, forked=True)
        self.assertEqual(self.k.files[0]['handle'].read(), b'ABC')
        for fd, name in [(1, 'out'), (2, 'err')]:
            self.k.files[fd]['handle'].write(name.encode())
            self.assertEqual((self.root/'a'/name).read_bytes(), name.encode())

    def test_creates_truncation_and_validation(self):
        actions = [('open', 3, 'new', 0x201, 0o600), ('open', 4, './new', 0, 0)]
        self.assertEqual(self.p.check_file_actions(actions), 0)
        self.assertEqual(self.p.check_file_actions(actions+[('open', 5, 'new', 0xa01, 0)]), 17)
        self.assertEqual(self.p.check_file_actions(actions+[('chdir', 'new')]), 20)
        self.assertFalse((self.root/'a/new').exists())
        bad = [('open', 3, 'f', 0x401, 0), ('close', 11)]
        self.assertEqual(self.p._spawn_request(0, request(), {}, bad, SETEXEC, None), (0, 9))
        self.assertEqual((self.root/'a/f').read_bytes(), b'ABC')
        self.apply(actions)
        self.k.files[3]['handle'].write(b'Z')
        self.assertEqual(self.k.files[4]['handle'].read(), b'Z')
        self.assertEqual(self.k.files[3]['access'], 1)

    def test_fileport_and_alias_lifetime(self):
        self.apply([('open', 3, 'f', 0, 0), ('dup2', 3, 4)])
        e = self.k.files[3]
        self.assertEqual(e['handle'].read(1), b'A')
        self.k.ports[34] = dict(kind='fileport', urefs=1, entry=e)
        self.p.cloexec.update((3, 4))
        self.apply([('close', 3), ('close', 4), ('fileport_dup2', 34, 8), ('dup2', 8, 9)], True)
        self.assertIs(self.k.files[8], self.k.files[9])
        self.assertEqual(self.k.files[8]['handle'].read(1), b'B')
        self.apply([('close', 8), ('close', 9)])
        self.assertFalse(e['handle'].closed)
        self.apply([('fileport_dup2', 34, 3)])
        self.k.ports.clear()
        self.apply([('close', 3)])
        self.assertTrue(e['handle'].closed)

    def test_guards_flags_and_streams(self):
        self.apply([('open', 3, 'f', 0, 0)])
        e = self.k.files[3]
        e['guard'] = (1234, 3)
        self.k.ports[9] = dict(kind='fileport', urefs=1, entry=dict(handle=None))
        for action in [('open', 3, 'f', 0, 0), ('close', 3), ('inherit', 3),
                       ('dup2', 3, 4), ('fileport_dup2', 9, 3)]:
            self.assertEqual(self.p.check_file_actions([action]), 1)
        self.assertEqual(e['guard'], (1234, 3))
        del e['guard']
        for action, error in [(('dup2', 1, 3), 45), (('dup2', 2, 12), 9), (('close', 1), 45),
                              (('fileport_dup2', 44, 3), 22), (('open', -1, 'x', 0, 0), 9)]:
            self.assertEqual(self.p.check_file_actions([action]), error)
        self.p.cloexec.add(3)
        self.apply([('dup2', 1, 1), ('dup2', 3, 3), ('dup2', 3, 4)])
        self.assertFalse(self.p.cloexec)
        self.p.cloexec.add(3)
        self.p.commit_exec(request())
        self.assertEqual(list(self.p.files), [4])
        self.assertFalse(e['handle'].closed)

    def test_exhausted_replacement_and_fork_rules(self):
        self.apply([('open', fd, 'f', 0, 0) for fd in range(12)])
        self.k.files[3]['clofork'] = True
        self.assertEqual(self.p.check_file_actions([('inherit', 3)], forked=True), 9)
        self.assertEqual(self.p.check_file_actions([('inherit', 3)], forked=False), 0)
        old = self.k.files[4]['handle']
        self.apply([('open', 4, 'f', 1, 0)], True)
        self.assertEqual(list(self.k.files), [4])
        self.assertTrue(old.closed)

    def test_pipe_identity_and_eof(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        os.set_blocking(r, False)
        self.k.files[4] = dict(handle=os.fdopen(w, 'wb', 0), pipe=True)
        self.apply([('dup2', 4, 1), ('close', 4)], True)
        self.k.files[1]['handle'].write(b'X')
        self.assertEqual(os.read(r, 1), b'X')
        self.apply([('open', 1, '/dev/null', 1, 0)])
        self.assertEqual(os.read(r, 1), b'')

    def test_failure_cleanup(self):
        self.apply([('open', 4, 'f', 0, 0)])
        entry = self.k.files[4]
        entry['handle'].read(1)
        self.p.cloexec.add(4)
        assign(self.k, '/a', False)
        ref = self.p._process_directory
        before = fd_count()
        actions = [('open', 4, 'child', 0, 0), ('open', 6, 'f', 0, 0), ('open', 5, 'f', 1, 0)]
        with patch.object(type(self.k), 'open_writable', return_value=(0, 24)):
            for _ in range(100):
                self.assertEqual(self.p.check_file_actions(actions), 0)
                with self.assertRaises(ActionError):
                    self.p.apply_file_actions(actions, False)
        self.assertEqual(fd_count(), before)
        self.assertIs(self.k.files[4], entry)
        self.assertEqual(entry['handle'].tell(), 1)
        self.assertEqual(self.p.cloexec, {4})
        self.assertIs(self.p._process_directory, ref)

    def test_pty_slave_and_ordered_master(self):
        import sys
        from types import SimpleNamespace

        class HostPipeEnd:
            def __init__(self, fd, writing):
                self.fd = fd

            def close(self):
                os.close(self.fd)

        master, slave = os.openpty()
        self.addCleanup(os.close, os.dup(master))  # parent still owns its master
        self.addCleanup(os.close, slave)
        path = '/dev/ttys012'
        self.k.files[3] = dict(pty_master=True, pty_slave=path, pty_host_slave=os.ttyname(slave),
                               handle=HostPipeEnd(master, True))
        with patch.dict(sys.modules, {'arm64_mach': SimpleNamespace(HostPipeEnd=HostPipeEnd)}), \
                patch.dict(os.environ, {}, clear=True):
            action = ('open', 1, path, 0x601, 0)
            self.assertEqual(self.p.check_file_actions([('close', 3), action]), 2)
            self.apply([action, ('close', 3)])
            self.assertTrue(os.isatty(self.k.files[1]['handle'].fd))

    def test_fd_flag_is_per_alias(self):
        import sys
        from types import SimpleNamespace
        self.apply([('open', 3, 'f', 0, 0), ('dup2', 3, 4)])
        with patch.dict(sys.modules, {'unicorn': SimpleNamespace(UcError=RuntimeError)}):
            self.assertEqual(self.p.bsd_call(92, [3, 2, 1], {}), (0, 0))
            self.assertEqual(self.p.bsd_call(92, [4, 1, 0], {}), (0, 0))
        self.p.commit_exec(request())
        self.assertEqual(list(self.p.files), [4])
        self.assertFalse(self.p.files[4]['handle'].closed)

    def test_no_implicit_cwd_or_unknown_action(self):
        self.p.working_directory = ''
        self.assertEqual(self.p.check_file_actions([('open', 3, 'README.md', 0, 0)]), 2)
        self.assertEqual(self.p.check_file_actions([('open', 3, '', 0, 0)]), 2)
        self.assertEqual(self.p.check_file_actions([('open', 3, '/a/f', 0, 0)]), 0)
        with self.assertRaises(ValueError):
            self.p.check_file_actions([('future', 1)])

    def test_no_chdir_promotes_renamed_reference(self):
        assign(self.k, '/a', True)
        (self.root/'a').rename(self.root/'renamed')
        self.apply([('open', 3, 'f', 0, 0)])
        self.assertEqual(self.p.working_directory, '/renamed')
        self.assertEqual(self.k.working_directory, '/renamed')
        self.assertFalse(hasattr(self.k.current, '_thread_directory'))

    def test_missing_action_block(self):
        import sys
        from types import SimpleNamespace
        self.k.read = lambda pointer, length: struct.pack('<18Q', 0, 0, 1048, *([0]*15))
        with patch.dict(sys.modules, {'unicorn': SimpleNamespace(UcError=RuntimeError)}):
            self.assertEqual(self.p.bsd_call(244, [0, 0, 1, 0, 0], {}), (0, 14))
