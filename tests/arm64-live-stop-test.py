"""External stop requests must escape a reload, while source errors stay retryable."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import arm64_live as live


class LiveStopTests(unittest.TestCase):
    def check_reload_error(self,problem,fatal):
        name='arm64_test_stop_module'
        module=types.ModuleType(name)
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(live,'source_hashes',side_effect=({name:'old'},{name:'new'})), \
             patch.dict(sys.modules,{name:module}), \
             patch.object(live,'patch_module',side_effect=problem):
            result={}
            session=live.LiveSession(folder,lambda:{},result)
            (Path(folder)/'go').touch()
            if fatal:
                with self.assertRaisesRegex(RuntimeError,'measurement limit'):
                    session.pause(ValueError('initial retryable stop'))
                self.assertFalse((Path(folder)/'reload.json').exists())
            else:
                session.pause(ValueError('initial retryable stop'))
                self.assertEqual(result['liveReloads'][0]['failed'],[f'{name}: {problem}'])

    def test_external_signal_is_not_swallowed_during_reload(self):
        self.check_reload_error(RuntimeError('Signal 15 from outside; this is a measurement limit'),True)

    def test_a_source_error_stays_retryable(self):
        self.check_reload_error(ValueError('invalid edited source'),False)


if __name__=='__main__':unittest.main(verbosity=2)
