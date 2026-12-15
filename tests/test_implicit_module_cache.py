"""Linux host tests. No guest or Xcode launch is required."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/live'))
import implicit_module_cache as cache


class ImplicitCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        change = patch.object(cache, 'ROOT', root)
        change.start()
        self.addCleanup(change.stop)
        self.old = root / 'macrun-xcode-scroll-trace-old'
        self.new = root / 'macrun-xcode-scroll-trace-new'
        self.project = Path('home/private/var/root/dev/Example/Example.xcodeproj')
        for folder in (self.old, self.new):
            (folder/self.project).mkdir(parents=True)
            (folder/self.project/'project.pbxproj').write_bytes(b'sample')
        self.native = root/'swift-frontend'
        self.native.write_bytes(b'native')
        self.expected = {'sdk':'ABC', 'xcode':'123'}
        self.receipt = self.old/cache.RECEIPT
        self.receipt.write_text(json.dumps(self.expected))
        self.jobs = self.old/'native-tools.jsonl'
        self.jobs.write_text(json.dumps(dict(native=str(self.native), exitCode=0,
                                            tool='swift-frontend', argv=['-frontend', '-c'])))
        self.bucket = self.old/cache.MODULES/'3ABCDE99'
        self.bucket.mkdir(parents=True)
        self.pcm = self.bucket/'Foo-12345678.pcm'
        self.pcm.write_bytes(b'CPCHpayload')
        # A previous session's module predates this launch. Newly created
        # DrvFS files can be a little ahead of the WSL clock.
        self.prior = int(time.time()) - 300
        os.utime(self.pcm, (self.prior, self.prior))
        self.dest = self.new/cache.MODULES

    def reuse(self):
        return cache.reuse(self.old, self.new, self.expected, self.new/self.project, self.native)

    def rejected(self):
        with self.assertRaises((ValueError, OSError)):
            self.reuse()
        self.assertFalse(self.dest.exists())

    def test_context_copy_excludes_validation_markers_and_product_files(self):
        for name in ['Foo-12345678.pcm.timestamp','Foo-12345678.pcm.lock',
                     'Foo-12345678.o','Foo-12345678.swiftmodule','junk']:
            (self.bucket/name).write_bytes(b'not a module')
        for name in ['Session.modulevalidation', 'modules.timestamp', 'Bar-12345678.swiftmodule']:
            (self.bucket.parent/name).touch()
        self.assertEqual(self.reuse()['files'], 1)
        copied = self.dest/self.bucket.name/self.pcm.name
        self.assertEqual(set(self.dest.rglob('*')), {copied.parent, copied})
        self.assertEqual(copied.read_bytes(), self.pcm.read_bytes())
        # DrvFS utime truncates to whole seconds. A copy must never look newer.
        age = self.pcm.stat().st_mtime_ns - copied.stat().st_mtime_ns
        self.assertTrue(0 <= age < 1_000_000_000, age)
        copied.write_bytes(b'new')
        self.assertEqual(self.pcm.read_bytes(), b'CPCHpayload')

    def test_missing_receipt_or_different_sdk(self):
        self.receipt.write_text('{}')
        self.rejected()
        self.receipt.unlink()
        self.rejected()

    def test_wrong_project_or_compiler(self):
        settings = self.new/self.project/'project.pbxproj'
        settings.write_bytes(b'new settings')
        self.rejected()
        settings.write_bytes(b'sample')
        os.utime(self.receipt, (1,1))
        self.rejected()

    def test_missing_wrong_or_unrecorded_native_jobs(self):
        original = self.jobs.read_text()
        for data in ('', '{}', original.replace('swift-frontend"', 'unrelated"'), 'null', '[]'):
            self.jobs.write_text(data)
            self.rejected()
        self.jobs.unlink()
        self.rejected()

    def test_symlinked_bucket_or_source_rejected(self):
        real = self.bucket.with_name('saved')
        self.bucket.rename(real)
        self.bucket.symlink_to(real, target_is_directory=True)
        self.rejected()
        self.bucket.unlink()
        real.rename(self.bucket)
        self.pcm.with_name('Other-55555555.pcm').symlink_to(self.pcm)
        self.rejected()

    def test_hardlinks_and_bad_files_rejected(self):
        other = self.bucket/'Other-55555555.pcm'
        os.link(self.pcm, other)
        self.rejected()
        other.unlink()
        self.pcm.write_bytes(b'not a pcm')
        self.rejected()

    def test_limits_and_future_times(self):
        for name in ('MAX_FILES', 'MAX_CONTEXTS', 'MAX_BYTES', 'MAX_ENTRIES'):
            with patch.object(cache, name, 0):
                self.rejected()
        os.utime(self.pcm, (time.time()+300, time.time()+300))
        self.rejected()

    def test_existing_cache_is_left_alone(self):
        self.dest.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.reuse()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_non_native_declines_cleanly(self):
        status = cache.prepare(self.old, self.new, None, self.new/self.project, {})
        self.assertEqual(status['files'], 0)
        self.assertFalse(self.dest.exists())

    @unittest.skipUnless(shutil.which('clang'), 'host clang required')
    def test_clang_consumes_copied_pcm_and_rebuilds_when_header_changes(self):
        self.pcm.unlink()
        self.bucket.rmdir()
        fixture = self.old/'fixture'
        fixture.mkdir()
        (fixture/'module.modulemap').write_text('module Demo { header "Demo.h" export * }')
        header = fixture/'Demo.h'
        header.write_text('#define VALUE 3\n')
        def check(path, expected):
            args = ['clang','-fmodules','-fimplicit-module-maps','-Rmodule-build','-Rmodule-import',
                    '-fmodules-cache-path=' + str(path), '-I',str(fixture),'-x','objective-c',
                    '-fsyntax-only','-']
            source = f'@import Demo;\n_Static_assert(VALUE=={expected}, "wrong value");\n'
            result = subprocess.run(args, input=source, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("importing module 'Demo'", result.stderr)
            return "building module 'Demo'" in result.stderr
        self.assertTrue(check(self.bucket.parent, 3))
        for pcm in self.bucket.parent.glob('*/*.pcm'):
            os.utime(pcm, (self.prior, self.prior))
        self.assertEqual(self.reuse()['files'], 1)
        # The guest sees /var/root/.../ModuleCache.noindex at the same absolute
        # path in every run. Clang deliberately rejects a different spelling.
        source = self.bucket.parent
        source.rename(self.old/'held-cache')
        self.dest.rename(source)
        self.assertFalse(check(source, 3))
        header.write_text('#define VALUE 33333333\n')
        self.assertTrue(check(source, 33333333))


if __name__ == '__main__':
    unittest.main()
