"""Per-component validation and Linux VFS shortcut tests. No guest CPU needed."""
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from host import harness
from arm64_file_metadata import lookup, LookupStep

Host = harness()


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.tree = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.upper, self.lower = self.tree/'upper', self.tree/'lower'
        for root in (self.upper, self.lower):
            (root/'work/sub/child').mkdir(parents=True)
        self.path = '/work/sub/child/file'
        self.leaf = self.lower/self.path.lstrip('/')
        self.leaf.touch()
        self.k = Host([self.upper, self.lower])
        self.addCleanup(self.k.close)

    # This test counts individual component walks. The opt-in batch path has
    # its own call-count and differential tests in test_lookup_batch.py.
    @patch('arm64_file_metadata.BATCH', False)
    def test_every_step_checks_links_and_admission_using_one_set_of_candidates(self):
        self.assertTrue(self.k.supports_lookup_steps())
        with patch.object(self.k, 'view_candidates', wraps=self.k.view_candidates) as names:
            self.assertEqual(lookup(self.k, self.path)[1], str(self.leaf))
            self.assertEqual([args[0][0] for args in names.call_args_list],
                             ['/work', '/work/sub', '/work/sub/child', self.path])
        self.assertEqual((self.k.links, self.k.lookups), (4, 4))

    def test_overridden_single_argument_admission_is_respected(self):
        allowed = self.k.host_path
        def policy(guest):
            return None if guest == '/work/sub' else allowed(guest)
        with patch.object(self.k, 'host_path', policy):
            self.assertFalse(self.k.supports_lookup_steps())
            with self.assertRaises(FileNotFoundError):
                lookup(self.k, self.path)
        with patch.object(self.k, 'link_at', lambda path: None):
            self.assertFalse(self.k.supports_lookup_steps())
            self.assertEqual(lookup(self.k, self.path)[1], str(self.leaf))

    @unittest.skipUnless(hasattr(os, 'O_PATH') and Path('/proc/self/fd').exists(), 'requires Linux O_PATH')
    def test_kernel_directory_proof_rejects_aliases_and_closes_fds(self):
        step = LookupStep(self.k, '/work/sub', True)
        self.assertTrue(step.direct(str(self.upper/'work/sub')))
        (self.upper/'alias').symlink_to('work')
        self.assertFalse(step.direct(str(self.upper/'alias')))
        self.assertFalse(step.direct(str(self.upper/'alias/sub')))
        self.assertFalse(step.direct(str(self.leaf)))
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(os, 'readlink', side_effect=OSError(errno.EACCES, 'no procfs')):
            for _ in range(12):
                self.assertEqual(lookup(self.k, self.path)[1], str(self.leaf))
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)

    def test_no_stale_names_across_overlay_shadow_and_removal(self):
        self.assertEqual(lookup(self.k, self.path)[1], str(self.leaf))
        top = self.upper/self.path.lstrip('/')
        top.touch()
        self.assertEqual(lookup(self.k, self.path)[1], str(top))
        top.unlink()
        top.parent.rmdir()
        top.parent.symlink_to('/work/absent')
        with self.assertRaises(FileNotFoundError):
            lookup(self.k, self.path)
        top.parent.unlink()
        self.assertEqual(lookup(self.k, self.path)[1], str(self.leaf))


if __name__ == '__main__':
    unittest.main()
