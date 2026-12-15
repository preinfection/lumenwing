"""Compiled preflight reads files only; it cannot execute a guest or module."""
import hashlib
import importlib.machinery
import importlib.util
import json
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/simulator'))
from kernel_options import validate_compiled_kernel,validate_decoded_cache_root,validate_translation_backend,validate_cpu_backend,validate_native_quantum


class KernelOptions(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.folder=Path(self.temporary.name);self.source=self.folder/'source';self.source.mkdir()
        self.module='arm64_fixture';self.contents=b'VALUE=42\n'
        (self.source/(self.module+'.py')).write_bytes(self.contents)
        self.library=self.folder/(self.module+importlib.machinery.EXTENSION_SUFFIXES[0])
        self.library.write_bytes(b'offline fixture; must never be imported')
        self.manifest={self.module:hashlib.sha256(self.contents).hexdigest()}
        self.write_manifest()

    def write_manifest(self):
        (self.folder/'manifest.json').write_text(json.dumps(self.manifest))

    def decoded_root(self):
        root=self.folder/'decoded';root.mkdir(mode=0o700)
        namespace=root/('a'*64);namespace.mkdir(mode=0o700)
        manifest=namespace/'manifest.json';manifest.write_text('{}');manifest.chmod(0o444)
        return root,namespace,manifest

    def test_source_matched_snapshot_is_described_without_importing_it(self):
        with patch.object(importlib.machinery.ExtensionFileLoader,'exec_module',side_effect=AssertionError('no native module execution')):
            receipt=validate_compiled_kernel(self.folder,self.source)
        self.assertEqual(receipt['compiled_kernel_modules'],[self.module])
        self.assertEqual(len(receipt['compiled_kernel_manifest_sha256']),64)
        self.assertNotIn(self.module,sys.modules)

    def test_translation_preflight_checks_actual_backend_exports_without_creating_a_cpu(self):
        (self.folder/'libunicorn.so.2').write_bytes(b'host-library-fixture')
        backend=SimpleNamespace(uc_macrun_park=object(),uc_macrun_keep_counts=object(),uc_macrun_keep_pages=object())
        with patch('kernel_options.ctypes.CDLL',return_value=backend) as load:
            receipt=validate_translation_backend(self.folder,True)
        load.assert_called_once();self.assertTrue(receipt['prewarm_kept_translations'])
        self.assertEqual(receipt['translation_backend_sha256'],hashlib.sha256(b'host-library-fixture').hexdigest())

    def test_backend_without_requested_translation_support_is_rejected(self):
        (self.folder/'libunicorn.so.2').write_bytes(b'host-library-fixture')
        with patch('kernel_options.ctypes.CDLL',return_value=SimpleNamespace()),\
             self.assertRaisesRegex(ValueError,'lacks verified'):validate_translation_backend(self.folder,True)

    def test_basic_backend_does_not_need_the_optional_translation_interface(self):
        (self.folder/'libunicorn.so.2').write_bytes(b'backend-fixture')
        backend=SimpleNamespace(**{key:object() for key in ('uc_open','uc_close','uc_emu_start','uc_mem_map_ptr')})
        with patch('kernel_options.ctypes.CDLL',return_value=backend):
            self.assertEqual(validate_cpu_backend(self.folder)['cpu_backend_directory'],str(self.folder))

    def test_native_checkpoint_checks_both_backend_support_and_helper_abi(self):
        (self.folder/'libunicorn.so.2').write_bytes(b'backend-fixture')
        helper=self.folder/'checkpoint.so';helper.write_bytes(b'checkpoint-fixture')
        backend=SimpleNamespace(uc_macrun_set_quantum=object())
        native=SimpleNamespace(macrun_quantum_abi=lambda:1,macrun_quantum_poll=object())
        with patch('kernel_options.ctypes.CDLL',side_effect=[backend,native]):
            receipt=validate_native_quantum(self.folder,helper)
        self.assertTrue(receipt['translated_cpu_checkpoint']);self.assertEqual(receipt['native_quantum_abi'],1)

    def test_native_checkpoint_rejects_an_incompatible_helper_abi(self):
        (self.folder/'libunicorn.so.2').write_bytes(b'backend-fixture')
        helper=self.folder/'checkpoint.so';helper.write_bytes(b'checkpoint-fixture')
        native=SimpleNamespace(macrun_quantum_abi=lambda:2,macrun_quantum_poll=object())
        with patch('kernel_options.ctypes.CDLL',side_effect=[SimpleNamespace(uc_macrun_set_quantum=object()),native]),\
             self.assertRaisesRegex(ValueError,'Unsupported native quantum ABI'):
            validate_native_quantum(self.folder,helper)

    def test_shared_worker_translation_reuse_conflict_cannot_create_a_run(self):
        spec=importlib.util.spec_from_file_location('simulator_translation_cli',ROOT/'tools/simulator/run.py')
        cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
        with patch.object(sys,'argv',['run.py','--keep-shared-translations','--cpu-worker-directory',str(self.folder)]),\
             patch.dict(os.environ,{},clear=True),patch('sys.stderr'),\
             patch.object(cli.subprocess,'Popen',side_effect=AssertionError('no app starts')),\
             patch.object(cli.tempfile,'mkdtemp',side_effect=AssertionError('no run starts')),\
             self.assertRaises(SystemExit) as result:cli.main()
        self.assertEqual(result.exception.code,2)

    def test_changed_source_rejects_the_stale_optimization(self):
        (self.source/(self.module+'.py')).write_text('VALUE=43\n')
        with self.assertRaisesRegex(ValueError,'stale'):validate_compiled_kernel(self.folder,self.source)

    def test_missing_native_module_rejects_before_launch(self):
        self.library.unlink()
        with self.assertRaisesRegex(ValueError,'missing'):validate_compiled_kernel(self.folder,self.source)

    def test_empty_or_invalid_manifest_is_rejected(self):
        for value in ('{}','[]','null','not json'):
            (self.folder/'manifest.json').write_text(value)
            with self.subTest(value=value),self.assertRaises(ValueError):validate_compiled_kernel(self.folder,self.source)

    def test_module_paths_and_bad_hashes_are_rejected(self):
        for manifest in ({'../escape':'0'*64},{'arm64_fixture':'bad'},{'arm64_fixture':None}):
            self.manifest=manifest;self.write_manifest()
            with self.subTest(manifest=manifest),self.assertRaises(ValueError):validate_compiled_kernel(self.folder,self.source)

    def test_compiled_and_live_reload_conflict_cannot_start_a_process(self):
        spec=importlib.util.spec_from_file_location('simulator_cli',ROOT/'tools/simulator/run.py')
        cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
        with patch.object(sys,'argv',['run.py','--compiled-kernel-directory',str(self.folder),'--live-reload']),\
             patch.dict(os.environ,{},clear=True),patch('sys.stderr'),\
             patch.object(cli.subprocess,'Popen',side_effect=AssertionError('no app starts')),\
             patch.object(cli.tempfile,'mkdtemp',side_effect=AssertionError('no run starts')),\
             self.assertRaises(SystemExit) as result:cli.main()
        self.assertEqual(result.exception.code,2)

    def test_decoded_preflight_accepts_completed_private_namespace(self):
        root,_,_=self.decoded_root();receipt=validate_decoded_cache_root(root)
        self.assertEqual(receipt['decoded_cache_namespace_count'],1)

    def test_empty_and_relative_decoded_roots_are_rejected(self):
        root=self.folder/'empty';root.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError,'completed'):validate_decoded_cache_root(root)
        with self.assertRaisesRegex(ValueError,'absolute'):validate_decoded_cache_root('relative')

    def test_writable_decoded_manifest_and_world_readable_root_are_rejected(self):
        root,_,manifest=self.decoded_root();manifest.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'immutable'):validate_decoded_cache_root(root)
        manifest.chmod(0o444);root.chmod(0o777)
        with self.assertRaisesRegex(ValueError,'owner-only'):validate_decoded_cache_root(root)

    def test_decoded_cache_does_not_require_the_slower_shared_cpu_worker(self):
        root,_,_=self.decoded_root()
        spec=importlib.util.spec_from_file_location('simulator_cli',ROOT/'tools/simulator/run.py')
        cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli);stderr=io.StringIO()
        argv=['run.py','--decoded-cache-root',str(root),'--assets',str(self.folder/'no-assets')]
        with patch.object(sys,'argv',argv),patch.dict(os.environ,{},clear=True),patch('sys.stderr',stderr),\
             patch.object(cli.subprocess,'Popen',side_effect=AssertionError('no app starts')),\
             patch.object(cli.tempfile,'mkdtemp',side_effect=AssertionError('no run starts')),\
             self.assertRaises(SystemExit) as result:cli.main()
        self.assertEqual(result.exception.code,2)
        self.assertIn('simctl executable is missing',stderr.getvalue())
        self.assertNotIn('requires an explicit shared worker',stderr.getvalue())


if __name__=='__main__':unittest.main()
