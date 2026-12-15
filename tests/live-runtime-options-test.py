"""Explicit CPU and paging choices survive both live harness defaults."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/live'))
from runtime_options import select_runtime


class RuntimeOptions(unittest.TestCase):
    def test_old_defaults_are_preserved_without_opt_ins(self):
        environment={'LIBUNICORN_PATH':'original','LUMENWING_CACHE_MAP_WHOLE':'1'}
        self.assertEqual(select_runtime(environment),environment)

    def test_selected_backend_reaches_source_and_renderer_loaders(self):
        environment={'LIBUNICORN_PATH':'historical-default','LUMENWING_TEST_UNICORN':'other-default',
                     'LUMENWING_DYNARMIC_BACKEND_DIRECTORY':'/verified/backend'}
        result=select_runtime(environment)
        self.assertEqual(result['LIBUNICORN_PATH'],'/verified/backend')
        self.assertEqual(result['LUMENWING_TEST_UNICORN'],'/verified/backend')
        self.assertEqual(environment['LIBUNICORN_PATH'],'historical-default')

    def test_lazy_private_selection_cannot_be_overridden_by_a_whole_cache_default(self):
        environment={'LUMENWING_CACHE_MAP_WHOLE':'1','LUMENWING_CACHE_PRIVATE_CHUNKS':'1','OTHER':'preserved'}
        result=select_runtime(environment)
        self.assertNotIn('LUMENWING_CACHE_MAP_WHOLE',result)
        self.assertEqual(result['OTHER'],'preserved')

    def test_explicit_native_checkpoint_is_restored_after_the_historical_dynarmic_filter(self):
        environment={'LUMENWING_NATIVE_QUANTUM_LIBRARY':'/verified/checkpoint.so'}
        self.assertEqual(select_runtime(environment)['LUMENWING_NATIVE_QUANTUM'],'/verified/checkpoint.so')


if __name__=='__main__':unittest.main()
