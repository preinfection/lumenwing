import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_native_tools as tools


class Reused(Exception):
    pass


class SdkCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sdk = self.root/'MacOSX.sdk'
        (self.sdk/'include').mkdir(parents=True)
        self.header = self.sdk/'include/sample.h'
        self.header.write_text('int a;')
        self.tool = self.root/(tools.TOOLCHAIN_SUFFIX.lstrip('/')+'clang-stat-cache')
        self.tool.parent.mkdir(parents=True)
        self.tool.write_bytes(b'unit-test')
        self.output = self.root/'test.sdkstatcache'
        self.request = SimpleNamespace(host_path=str(self.tool), argv=[str(self.tool), str(self.sdk), '-o', str(self.output)])
        self.kernel = SimpleNamespace(host_path=os.path.realpath, writable_host=lambda p: p)
        def report(status, result=None):
            raise Reused(status)
        self.process = SimpleNamespace(kernel=self.kernel, report_and_exit=report)
        env = patch.dict(os.environ, LUMENWING_TOOL_CACHE='1', LUMENWING_TOOL_CACHE_DIR=str(self.root/'store'))
        env.start()
        self.addCleanup(env.stop)
        self.data = b'Stat'+(256).to_bytes(4,'little')+bytes(12)+os.fsencode(self.sdk)+bytes(300)

    def publish(self, status=0):
        self.output.write_bytes(self.data)
        tools.after_child(self.kernel, {'request':self.request}, status)
        self.output.unlink()

    @unittest.skipUnless(hasattr(os,'fork'), 'needs a host fork')
    def test_verified_hit_is_not_republished_under_a_new_sdk_identity(self):
        from arm64_process import ProcessSupport
        self.publish()
        parent=ProcessSupport()
        parent.kernel=self.kernel
        reader, writer=os.pipe()
        pid=os.fork()
        if not pid:
            try:
                os.close(reader)
                parent.child_report=writer
                os.environ.pop('LUMENWING_CHILD_LOG',None)
                os.environ.pop('LUMENWING_LIVE_DIR',None)
                tools.reuse_stat_cache(parent,self.request)
            finally:
                os._exit(127)
        os.close(writer)
        child=dict(request=self.request,pipe=reader,path=self.request.host_path,data=b'')
        parent.children[pid]=child
        parent.read_child(child)
        self.header.write_text('int changed_before_reap;')
        with patch.object(tools,'stat_cache_job', wraps=tools.stat_cache_job) as scan:
            self.assertEqual(parent.reap([pid],0),pid)
            self.assertEqual(parent.finished_children[0]['exitCode'],0)
            self.assertEqual(parent.finished_children[0]['stdout'],'')
            self.assertEqual(parent.finished_children[0]['stderr'],'')
            scan.assert_not_called()
        self.assertEqual(self.output.read_bytes(), self.data)
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))

    def test_reuse_only_verified_bytes(self):
        self.publish()
        for _ in range(2):
            with self.assertRaises(Reused) as result:
                tools.reuse_stat_cache(self.process,self.request)
            self.assertEqual(result.exception.args,(0,))
            self.assertEqual(self.output.read_bytes(),self.data)
        store = Path(tools.stat_cache_job(self.kernel,self.request)[3])
        store.write_bytes(self.data[:-1]+b'x')
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))

    def test_changes_and_aliases_miss(self):
        self.publish()
        alias = self.root/'MacOSX27.2.sdk'
        alias.symlink_to(self.sdk)
        self.request.argv[1] = str(alias)
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))
        self.request.argv[1] = str(self.sdk)
        self.header.write_text('int updated;')
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))
        self.publish()
        self.tool.write_text('changed')
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))

    def test_failure_and_arbitrary_existing_file_do_not_authorize_reuse(self):
        self.publish(status=1)
        self.output.write_bytes(b'invalid')
        self.assertFalse(tools.reuse_stat_cache(self.process,self.request))
        self.assertEqual(self.output.read_bytes(),b'invalid')

    def test_corrupt_or_incomplete_outputs_are_never_published(self):
        for data in (b'', b'bad', self.data[:100], self.data.replace(b'MacOSX',b'FooBar')):
            self.output.write_bytes(data)
            tools.after_child(self.kernel, {'request':self.request}, 0)
            self.assertFalse(tools.reuse_stat_cache(self.process,self.request))

    def test_external_symlink_is_not_cacheable(self):
        (self.sdk/'external').symlink_to(self.tool)
        self.assertIsNone(tools.stat_cache_job(self.kernel,self.request))

    def test_downward_link_chain_rejects_indirect_escape(self):
        (self.sdk/'Headers').symlink_to('include/current')
        link = self.sdk/'include/current'
        link.symlink_to('sample.h')
        self.assertIsNotNone(tools.stat_cache_job(self.kernel,self.request))
        link.unlink()
        link.symlink_to('../../outside')
        self.assertIsNone(tools.stat_cache_job(self.kernel,self.request))

    def test_parent_link_inside_sdk_can_be_cached(self):
        (self.sdk/'include/alias').symlink_to('../include/sample.h')
        self.publish()
        with self.assertRaises(Reused):
            tools.reuse_stat_cache(self.process,self.request)


if __name__=='__main__':
    unittest.main()
