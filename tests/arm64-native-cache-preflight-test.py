"""Persistent native scanner reuse, source identity and original-decoder equality."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_cache_trie as native
from dyld_cache import Cache


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('cc'),'requires the Linux native helper compiler')
class NativeCache(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.folder=Path(self.temporary.name)/'native';self.folder.mkdir(mode=0o700)
        self.environment=patch.dict(os.environ,{'LUMENWING_NATIVE_HELPER_CACHE':str(self.folder)})
        self.environment.start();self.addCleanup(self.environment.stop)
        native.scanner.cache_clear();self.addCleanup(native.scanner.cache_clear)

    def test_native_output_matches_the_original_alias_decoder(self):
        edge=b'/usr/lib/Test.dylib\0';offset=2+len(edge)+1
        data=bytes((0,1))+edge+bytes((offset,1,0,0))
        self.assertEqual(list(native.records(data,1)),list(Cache.alias_records(data,1)))

    def test_a_fresh_process_import_can_reuse_the_verified_library_without_compiling(self):
        first=native.scanner();self.assertIsNotNone(first)
        receipt=first._lumenwing_receipt
        code='''import json,arm64_cache_trie as native
def forbidden(*args):raise AssertionError("warm load must not invoke a compiler")
native.build=forbidden
scanner=native.scanner()
assert scanner is not None
print(json.dumps(scanner._lumenwing_receipt))
'''
        child=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=10,
            env=dict(os.environ,PYTHONPATH=str(Path(native.__file__).parent)))
        self.assertEqual(child.returncode,0,child.stderr)
        self.assertEqual(json.loads(child.stdout),receipt)

    def test_wrong_embedded_source_identity_is_rejected(self):
        source=Path(native.__file__).with_suffix('.c').read_bytes()
        digest=hashlib.sha256(source).hexdigest()
        library=self.folder/f'cache-trie-{os.uname().machine}-{digest[:20]}.so'
        wrong=source.replace(b'return MACRUN_SOURCE_SHA256;',b'return "wrong-source";')
        self.assertNotEqual(wrong,source);native.build(library,wrong)
        self.assertIsNone(native.scanner())

    def test_unsafe_directory_permissions_cannot_load_or_compile_a_helper(self):
        self.folder.chmod(0o777)
        with patch.object(native,'build',side_effect=AssertionError('unsafe location')):
            self.assertIsNone(native.scanner())


if __name__=='__main__':unittest.main()
