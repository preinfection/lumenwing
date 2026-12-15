"""Optional native cache cannot silently substitute stale machine code."""
import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
try:
    from arm64_dict_watch_support import validate_helper
except ImportError:validate_helper=None


@unittest.skipIf(validate_helper is None,'source-matched optional native helper not built')
class SourceChecks(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.source=Path(self.folder.name)/'helper.cpp';self.source.write_text('reviewed source')
        self.module=SimpleNamespace(ABI_VERSION=1,source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())

    def test_exact_source_is_accepted(self):
        self.assertEqual(validate_helper(self.module,self.source)['dictionary_watch_abi'],1)

    def test_source_change_rejects_old_helper(self):
        self.source.write_text('new source')
        with self.assertRaises(ImportError):validate_helper(self.module,self.source)

    def test_wrong_abi_is_rejected(self):
        self.module.ABI_VERSION=2
        with self.assertRaises(ImportError):validate_helper(self.module,self.source)

    def test_missing_source_is_rejected(self):
        self.source.unlink()
        with self.assertRaises(ImportError):validate_helper(self.module,self.source)


if __name__=='__main__':unittest.main()
