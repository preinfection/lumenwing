"""Run on both revisions. Use the supplied probe's guest namespace unchanged."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'wsl'))
from arm64_process import ProcessSupport
import os


class View:
    def __init__(self, root, process):
        self.root, self.process_support = root, process
        self.files, self.ports = {}, {}

    @property
    def working_directory(self):
        return self.process_support.working_directory

    def host_path(self, path):
        if not path:
            return None
        p = self.root / os.path.normpath(os.path.join(self.working_directory, path)).lstrip('/')
        return str(p) if p.exists() else None

    def descriptor_limit(self):
        return 256


class Reproductions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / 'start/child').mkdir(parents=True)
        (root / 'start/child/f').write_bytes(b'correct')
        (root / 'start/wrong').touch()
        p = self.p = ProcessSupport(True)
        p.working_directory = '/start'
        p.kernel = View(root, p)

    def check(self, actions, expected):
        result = self.p.check_file_actions(actions)
        self.assertEqual(self.p.working_directory, '/start')
        self.assertEqual(self.p.kernel.files, {})
        self.assertEqual(result, expected)

    def test_valid(self):
        self.check([('chdir', 'child'), ('open', 9, 'f', 0, 0)], 0)

    def test_missing(self):
        self.check([('chdir', 'child'), ('open', 9, 'wrong', 0, 0)], 2)

    def test_chain(self):
        self.check([('chdir', 'child'), ('chdir', '../child')], 0)

    def test_bad_target(self):
        self.check([('dup2', 1, -1)], 9)


if __name__ == '__main__':
    unittest.main()
