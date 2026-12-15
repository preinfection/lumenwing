"""Offline syscall checks. Actual guest memory, scheduling and UI remain PC tests."""
import errno
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import ROOT, harness
from wire import decode, records, COMMON, VOLUME, FILE, DIR, RETURNED, ERROR, PROTECTION
import arm64_file_identity as identity
import arm64_file_metadata as metadata
from arm64_thread_directories import DirectoryReference, ThreadDirectories
sys.path.insert(0, str(ROOT/'tools/file-panel'))
from analyze import inspect

Host = harness()
ROOT_MASK = (0x86079e0d, 0, 4, 0, 0)
BASIC = (0x8e00000d, 0, 0, 0, 0)


def bits(table):
    return sum(bit for bit, _, _ in table)


def ino(buf):
    return struct.unpack_from('<Q', buf, 8)[0]


class Metadata(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.upper, self.lower = self.base/'upper', self.base/'lower'
        for root in self.upper, self.lower:
            (root/'work').mkdir(parents=True)
        self.leaf = self.lower/'work/leaf'
        self.leaf.write_text('payload')
        self.k = Host([self.upper, self.lower])
        self.addCleanup(self.k.close)

    def row(self, path, masks=BASIC, directory=False, **kw):
        raw = self.k.ask(path, *masks, **kw)
        self.assertEqual(self.k.error, 0)
        return decode(raw, masks, directory, kw.get('options', 0))

    def test_root_layout(self):
        raw = self.k.ask('/', *ROOT_MASK)
        if self.k.error == 45:
            self.skipTest('host lacks birth time or statx')
        self.assertEqual(len(raw), 148)
        self.assertEqual(struct.unpack_from('<I5IiI', raw), (148, *ROOT_MASK, 120, 2))
        self.assertEqual(raw[144:], b'/\0\0\0')
        r = decode(raw, ROOT_MASK, True)
        self.assertEqual((r['fixed_end'], r['name'], r['type'], r['mountpoint']), (144, '/', 2, 1))
        s = self.upper.stat()
        self.assertEqual((r['id'], r['parent'], r['fsid']), (s.st_ino, 1, (s.st_dev & 0x7fffffff, 0)))
        self.assertEqual((r['uid'], r['gid'], r['mode']), (s.st_uid, s.st_gid, s.st_mode))
        for field, ns in zip(('modified', 'changed', 'accessed'), (s.st_mtime_ns, s.st_ctime_ns, s.st_atime_ns)):
            self.assertEqual(r[field], divmod(ns, 10**9))
        self.assertTrue(0 <= r['birth'][1] < 10**9)
        self.k.entry('/')
        self.assertEqual(self.k.ask(number=228, common=ROOT_MASK[0], directory=4), raw)
        self.assertEqual(ino(self.k.ask(number=338)), r['id'])
        self.assertEqual(ino(self.k.ask(number=339)), r['id'])
        root = self.row('/..', directory=True, options=1)
        self.assertEqual((root['path'], root['name'], root['parent']), ('/', '/', 1))

    def test_mixed_attributes_and_extended_path(self):
        for path, isdir in [('leaf', False), ('.', True)]:
            self.k.entry('/work' if isdir else '/work/leaf', fd=3+isdir)
            for flags in (32, 40):
                common = (bits(COMMON) & ~0x40240) | RETURNED | PROTECTION | ERROR
                masks = common, 0, bits(DIR), bits(FILE), 32
                row = self.row(path, masks, isdir, options=flags)
                by_fd = self.row('', masks, isdir, options=flags, number=228, fd=3+isdir)
                # Reading directory entries can change atime.
                for key in row.keys()-{'accessed'}:
                    self.assertEqual(row[key], by_fd[key], key)
                self.assertEqual(row['path'], row['no_firmlink'])
                self.assertEqual(row['object'], row['id'])
                self.assertEqual(row['finder'], bytes(32))
                self.assertTrue(row['access'] & 4)
                if isdir:
                    self.assertEqual(row['entries'], 1)
                else:
                    self.assertEqual(row['total'], row['length'])
                    self.assertEqual(row['length'], 7)
                    self.assertEqual(row['resource'], 0)
                    self.assertEqual(row['allocated'], self.leaf.stat().st_blocks*512)
        self.assertEqual(self.row('leaf', (ERROR | 1, 0, 0, 0, 0))['name'], 'leaf')

    def test_every_volume_field_and_capability(self):
        masks = (RETURNED | 4, RETURNED | bits(VOLUME), 0, 0, 0)
        self.assertEqual(masks[1], 0xf0fef0ff)
        self.k.entry('/')
        r = self.row('/', masks, True)
        self.assertEqual(r['caps'], (0x306, 0, 0, 0)*2)
        self.assertEqual(r['valid'][1:], (masks[1], 4, 0x362d, 0, 0, 0, 0, 0, 0))
        self.assertFalse(r['valid'][0] & 0x40)
        self.assertEqual((r['mount'], r['type_name'], r['device'], r['fstype']), ('/', 'macrun', 'macrun-view', 0))
        self.assertEqual(r['size']-r['free'], r['used'])
        for bit, label, _ in VOLUME:
            single = RETURNED, RETURNED | bit, 0, 0, 0
            for number in (220, 228):
                got = self.row('/', single, True, number=number)
                self.assertIn(label, got)
                if label not in ('free', 'used', 'available'):
                    self.assertEqual(got[label], r[label])
        for number in (345, 346, 347):
            statfs = self.k.ask(number=number, cap=2168)
            self.assertEqual(struct.unpack_from('<2I', statfs, 48), r['fsid'])
            self.assertEqual(struct.unpack_from('<I', statfs, 64)[0], r['mount_flags'])
        self.assertEqual(r['mount_flags'], 0x1000)
        self.assertEqual(self.row('leaf', (0, 0x80004000, 0, 0, 0))['mount_flags'], 0x1001)
        for isdir, name in ((True, '/'), (False, 'leaf')):
            valid = r['valid'][:5]
            self.row(name, (valid[0], 0, *valid[2:]), isdir)

    def test_unavailable_measurements(self):
        with patch.object(metadata, 'statx', return_value=None):
            valid = self.row('/', (RETURNED, 0xc0000000, 0, 0, 0), True)['valid']
            self.assertFalse(valid[0] & 0x40200)
            for bit in (0x200, 0x40000, 0x40):
                self.k.ask(common=RETURNED | bit)
                self.assertEqual(self.k.error, 45)
        with patch.object(metadata, 'statx', return_value=bytes(256)):
            self.k.ask(common=0x200)
            self.assertEqual(self.k.error, 45)

    def test_bounds_and_failure_atomicity(self):
        self.k.entry('/work/leaf')
        for number in (220, 228):
            for flags in (0, 4):
                full = self.k.ask('leaf', *BASIC, number=number, options=flags)
                for cap in range(len(full)+2):
                    got = self.k.ask('leaf', *BASIC, cap=cap, options=flags, number=number)
                    self.assertEqual(self.k.error, 34 if cap < 4 else 0)
                    if cap >= 4:
                        length = len(full) if flags else min(cap, len(full))
                        self.assertEqual(got, struct.pack('<I', length)+full[4:cap])
            for bad in (dict(count=4), dict(common=16), dict(fork=32), dict(options=8),
                        dict(common=PROTECTION), dict(options=64), dict(file=0x800),
                        dict(volume=256), dict(directory=64), dict(fork=1), dict(volume=1, file=1)):
                self.k.ask('leaf', number=number, **bad)
                self.assertEqual(self.k.error, 22, bad)
        self.k.entry('/work', fd=4)
        for number in (220, 228, 461):
            for fault in ('read', 'short', 'write', 'name') if number == 220 else ('read', 'short', 'write'):
                self.k.fail = fault
                self.k.ask('/work', *BASIC, number=number, fd=4)
                self.assertEqual(self.k.error, 14, (number, fault))
        self.k.fail = None
        for bad in (dict(reserved=1), dict(volume=1), dict(file=0x800)):
            self.k.ask(number=461, fd=4, common=RETURNED | 1, **bad)
            self.assertEqual(self.k.error, 22)
        self.k.ask(number=228, fd=99)
        self.assertEqual(self.k.error, 9)

    def test_cwd_rename_threads_and_relative_fd(self):
        k = self.k
        k.directories = ThreadDirectories(k)
        sub = self.upper/'work/sub'
        sub.mkdir()
        (sub/'obj').touch()
        k.directories.assign(DirectoryReference(k, '/work', self.upper/'work'), False)
        k.directories.assign(DirectoryReference(k, '/work/sub', sub), True)
        k.entry('/work/sub')
        k.entry('obj', 4)
        new = self.upper/'work/new'
        sub.rename(new)
        sub.mkdir()
        self.assertEqual(self.row('.', directory=True, options=1)['name'], 'new')
        self.assertEqual(self.row('obj')['path'], '/work/new/obj')
        self.assertEqual(self.row('', number=228, fd=4)['path'], '/work/new/obj')
        k.current = k.threads[2] = SimpleNamespace()
        self.assertEqual(self.row('.', directory=True, options=1)['name'], 'work')
        self.assertEqual(ino(k.ask('obj', number=470)), (new/'obj').stat().st_ino)
        self.assertEqual(ino(k.ask(number=339)), new.stat().st_ino)
        (new/'obj').unlink()
        new.rmdir()
        k.current = k.threads[1]
        k.ask('.', *BASIC)
        self.assertEqual(k.error, 70)
        k.ask(common=0x2000000, number=228, fd=4)
        self.assertEqual(k.error, 0)

    def test_symlinks_admission_and_merged_parents(self):
        parent = self.upper/'work'
        (parent/'absolute').symlink_to('/work/leaf')
        (self.lower/'work/link').symlink_to('../work/leaf')
        (parent/'bad').symlink_to(self.base/'unrelated')
        (self.base/'unrelated').touch()
        (parent/'loop').symlink_to('loop')
        for name in ('absolute', 'link'):
            self.assertEqual(self.row(name)['path'], '/work/leaf')
            link = self.row(name, options=1)
            self.assertEqual((link['name'], link['type'], link['parent']), (name, 5, parent.stat().st_ino))
            self.assertEqual(ino(self.k.ask(name, number=340)), link['id'])
            self.assertEqual(ino(self.k.ask(name, number=338)), self.leaf.stat().st_ino)
        for bad, code in [('bad', 2), ('loop', 62), ('missing/../leaf', 2), ('leaf/..', 20), ('leaf/', 20)]:
            self.k.ask(bad, *BASIC)
            self.assertEqual(self.k.error, code)
        self.assertEqual(self.row('bad', options=1)['type'], 5)
        (self.lower/'hidden').symlink_to('work')
        (self.upper/'hidden').mkdir()
        self.k.ask('/hidden/leaf', *BASIC)
        self.assertEqual(self.k.error, 2)
        self.assertEqual(self.row('/hidden', (0, 0, 2, 0, 0), True)['entries'], 0)

    def test_descriptor_visibility_and_aliases(self):
        k = self.k
        k.entry('/work/leaf')
        before = self.row('leaf')
        os.link(self.leaf, self.leaf.with_name('alias'))
        self.assertEqual(self.row('alias')['id'], before['id'])
        self.assertEqual(self.row('alias')['name'], 'alias')
        shadow = self.upper/'work/leaf'
        shadow.touch()
        with self.assertRaises(PermissionError):
            identity.guest_path(k, str(self.leaf))
        k.ask(number=228, common=1)
        self.assertEqual(k.error, 13)
        shadow.unlink()
        new = self.leaf.with_name('moved')
        self.leaf.rename(new)
        self.leaf.touch()
        self.assertEqual(self.row('', number=228)['path'], '/work/moved')
        self.assertNotEqual(self.row('leaf')['id'], before['id'])
        new.unlink()
        new.with_name('alias').unlink()
        k.ask(number=228, common=1)
        self.assertEqual(k.error, 2)
        self.assertEqual(ino(k.ask(number=339)), before['id'])
        self.assertEqual(self.row('', (0x82000000, 0, 0, 0, 0), number=228)['id'], before['id'])

    def test_literal_bundle_and_reverse(self):
        bundle = self.base/'literal.app'
        bundle.mkdir()
        (bundle/'file').touch()
        k = self.k
        k.file_roots = (k.file_roots[0], str(bundle))
        k.view_allowed.append(str(bundle))
        path = str(bundle/'file')
        self.assertEqual(self.row(path)['path'], path)
        self.assertEqual(identity.guest_path(k, path), path)
        self.assertEqual(identity.guest_path(k, str(self.upper)), '/')
        with self.assertRaises(PermissionError):
            identity.guest_path(k, str(self.lower))
        self.assertEqual(identity.guest_path(k, str(self.leaf)), '/work/leaf')
        self.assertEqual(self.row(str(self.leaf))['name'], 'leaf')
        self.assertEqual(self.row(str(self.base), (0, 0, 2, 0, 0), True)['entries'], 1)

    def test_bulk_stream_alignment_resume_and_dirents(self):
        k = self.k
        folder = self.upper/'work'
        (folder/'a').mkdir()
        (folder/'z').symlink_to('/work/leaf')
        (folder/'中').touch()
        entry = k.entry('/work')
        raw = k.ask(number=344)
        names = {}
        at = 0
        while at < k.value:
            ident, _, size, length, _ = struct.unpack_from('<QQHHB', raw, at)
            names[os.fsdecode(raw[at+21:at+21+length])] = ident
            at += size
        self.assertEqual(k.cookie, 6)
        self.assertEqual((names['.'], names['..']), (folder.stat().st_ino, self.upper.stat().st_ino))
        entry['position'] = 0
        masks = BASIC[0] | ERROR, 0, 4, 0x200, 32
        data = k.ask('', *masks, number=461, options=32, cap=2048)
        batch = list(records(data))
        self.assertEqual(k.value, len(batch))
        self.assertEqual(len(batch), 4)
        for record, name in zip(batch, ['a', 'leaf', 'z', '中']):
            actual = decode(record, masks, name == 'a', 32, bulk=True)
            wanted = self.row(name, masks, name == 'a', options=33)
            self.assertEqual(actual, wanted)
            self.assertEqual(actual['id'], names[name])
            self.assertEqual(actual['parent'], names['.'])
        entry['position'] = 0
        for cap in (35, 36):
            data = k.ask(common=RETURNED | 1, number=461, cap=cap)
            if cap == 35:
                self.assertEqual((k.error, entry['position']), (34, 0))
            else:
                self.assertEqual(len(data), 36)
                self.assertEqual(decode(data, (RETURNED | 1, 0, 0, 0, 0), True, bulk=True)['name'], 'a')
        (folder/'leaf').touch()
        k.ask(common=RETURNED | 1, number=461)
        self.assertEqual(k.error, 70)
        entry['position'] = 0
        k.ask(common=RETURNED | 1, number=461)
        self.assertEqual((k.value, k.error), (4, 0))
        self.assertEqual(k.ask(common=RETURNED | 1, number=461), b'')
        self.assertEqual(k.value, 0)
        root = k.entry('/', 4)
        self.assertEqual(k.directory_listing(root)[1][1], self.upper.stat().st_ino)

    def isolate_handles(self):
        os.environ['LUMENWING_FILE_IDENTITIES'] = '1'
        self.enterContext(patch.object(identity, '_capabilities', {}))
        self.enterContext(patch.object(identity, '_mounts', {}))
        identity._named_handle.cache_clear()
        self.addCleanup(identity._named_handle.cache_clear)
        self.addCleanup(lambda: [os.close(fd) for fd in identity._mounts.values()])

    def test_generation_double_and_reverse_syscall(self):
        self.isolate_handles()
        k = self.k
        fd = k.entry('/work/leaf')['handle'].fileno()
        old = os.fstat(fd)
        fsid = (old.st_dev & 0x7fffffff, 0)
        value = 0xfedcba9876543210

        def generation(path, follow=True, descriptor=None):
            info = os.fstat(descriptor) if descriptor is not None else os.stat(path, follow_symlinks=follow)
            return struct.pack('<Q', value if os.path.samestat(info, old) else info.st_ino)

        def reopen(mount, object_id):
            if object_id == value:
                return os.dup(fd)
            raise OSError(errno.ESTALE, 'retired test generation')

        with patch.object(identity, '_read_handle', generation), patch.object(identity, '_open', reopen):
            ids = (0x82000060, 0, 0, 0, 0)
            row = self.row('leaf', ids)
            self.assertEqual([row[key] for key in ('object', 'permanent', 'id')], [value]*3)
            self.assertEqual(row, self.row('', ids, number=228))
            self.assertEqual(ino(k.ask(number=339)), value)
            self.assertEqual(ino(k.ask('leaf', number=338)), value)
            caps = self.row('/', (0, 0x40020000, 0, 0, 0), True)
            self.assertEqual(caps['caps'][0], 0x24307)
            self.assertTrue(caps['valid'][0] & 64)
            k.entry('/work', 4)
            masks = (RETURNED | 65, 0, 0, 0, 0)
            buf = k.ask('', *masks, number=461, fd=4)
            self.assertEqual(decode(buf, masks, False, bulk=True)['permanent'], value)
            self.assertEqual(identity.resolve(k, fsid, value)[0], '/work/leaf')
            dest = self.leaf.with_name('renamed')
            self.leaf.rename(dest)
            k.request = struct.pack('<2I', *fsid)
            k.used = 0
            k.area[:] = b'\xa5'*len(k.area)
            self.assertEqual(identity.syscall(k, 217, (300, 4, 200, value, 0x280), {}), (0, 63))
            self.assertFalse(k.used)
            answer = b'/work/renamed\0'
            self.assertEqual(identity.syscall(k, 427, (300, 256, 200, value), {}), (len(answer), 0))
            self.assertEqual(k.area[16:16+k.used], answer)
            dest.unlink()
            dest.touch()
            self.assertEqual(identity.syscall(k, 427, (300, 256, 200, value), {}), (0, 70))
            self.assertEqual(self.row('', ids, number=228), row)
            self.assertNotEqual(self.row('renamed', ids)['id'], value)
            k.fail = 'read'
            self.assertEqual(identity.syscall(k, 427, (300, 256, 200, value), {}), (0, 14))

    def test_real_generation_roundtrip_if_supported(self):
        self.isolate_handles()
        if not identity.supported(self.leaf):
            self.skipTest('no usable FILEID_INO32_GEN and open_by_handle_at')
        r = self.row('leaf', (0x82000044, 0, 0, 0, 0))
        self.assertEqual(r['id'], r['permanent'])
        self.assertEqual(identity.resolve(self.k, r['fsid'], r['id'])[0], '/work/leaf')
        self.leaf.rename(self.leaf.with_name('other'))
        self.assertEqual(identity.resolve(self.k, r['fsid'], r['id'])[0], '/work/other')

    def test_fd_failure_teardown(self):
        self.isolate_handles()
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(identity, '_read_handle', return_value=bytes(8)), \
                patch.object(identity, '_open', side_effect=PermissionError(errno.EPERM, 'denied')):
            for _ in range(1000):
                self.k.entry('/work/leaf')
                self.k.entry('/work', 4)
                try:
                    self.k.ask(number=228, common=0x40)
                    self.assertEqual(self.k.error, 45)
                    self.k.fail = 'read'
                    self.k.ask(number=461, common=0x80000001, fd=4)
                    self.assertEqual(self.k.error, 14)
                finally:
                    self.k.fail = None
                    self.k.close()
        self.assertEqual(len(os.listdir('/proc/self/fd'))-before, 0)
        self.assertFalse(identity._mounts)

    def test_live_trace_is_private_and_reserves_root_panel_samples(self):
        trace = self.base/'file-metadata.jsonl'
        os.environ['LUMENWING_LIVE_DIR'] = str(self.base)
        k = self.k
        expected = k.ask('/', *ROOT_MASK)
        self.assertFalse(trace.exists())
        os.environ['LUMENWING_FILE_METADATA_TRACE'] = '1'
        for _ in range(80):
            k.ask('/', *BASIC)
        for i in range(10):
            self.assertEqual(k.ask('/', ROOT_MASK[0], 0, 4, i % 2, 0, options=37, cap=910), expected)
        rows = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertEqual(len(rows), 64)
        self.assertEqual([inspect(r) for r in rows[-8:]], ['root coherent']*8)
        self.assertEqual(trace.stat().st_mode & 0o077, 0)
        trace.unlink()
        trace.symlink_to(self.leaf)
        k.ask('leaf', *BASIC)
        self.assertEqual(k.error, 0)
        self.assertEqual(self.leaf.read_text(), 'payload')

    def test_diagnostics_opt_in_bounded_and_failure_isolated(self):
        k = self.k
        initial = k.ask('/', *ROOT_MASK)
        self.assertNotIn('fileMetadata', k.event)
        error = k.error
        os.environ['LUMENWING_FILE_METADATA_TRACE'] = '1'
        with patch.object(metadata, 'diagnose', side_effect=RuntimeError('diagnostic failure')):
            self.assertEqual(k.ask('/', *ROOT_MASK), initial)
            self.assertEqual(k.error, error)
            k.ask('missing', *BASIC)
            self.assertEqual(k.error, 2)
        for path in ('leaf', '/'):
            emitted = 0
            for _ in range(80):
                if path == '/':
                    k.ask(path, *ROOT_MASK, cap=100)
                else:
                    k.ask(path, *BASIC)
                if 'fileMetadata' not in k.event:
                    continue
                emitted += 1
                row = k.event['fileMetadata']
                self.assertEqual(row['root'], path == '/')
                self.assertFalse(set(row)-set('masks options capacity error root fd needed written truncated returned checks'.split()))
                self.assertNotIn('leaf', json.dumps(row))
                self.assertNotIn(str(self.base), json.dumps(row))
                if path == '/' and not error:
                    self.assertEqual(inspect(row), 'root truncated')
            self.assertEqual(emitted, 64)

    def test_synthetic_analyzer(self):
        rows = (Path(__file__).parent/'synthetic.jsonl').read_text().splitlines()
        self.assertEqual([inspect(json.loads(s)) for s in rows],
                         ['root coherent', 'root truncated',
                          'root mask difference, missing or failed parent', 'error 45'])
        self.assertEqual(inspect({'name': 'private'}), 'invalid')
        self.assertEqual(inspect(dict(path='private', fileMetadata=json.loads(rows[0]))), 'root coherent')
