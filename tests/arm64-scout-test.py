"""Scouting mode: real errors for what is not implemented, and nothing else. Small guest, real libSystem calls where they exist."""
import importlib.util,json,os,pathlib,sys,tempfile,unittest
from unittest import mock
spec=importlib.util.spec_from_file_location('runtime_tests',pathlib.Path(__file__).resolve().parent/'arm64-native-runtime-test.py')
tests=importlib.util.module_from_spec(spec);spec.loader.exec_module(tests)
import arm64_scout
SOURCE=tests.RAW+r'''
int main(void){
    int failed=0;static char b[8];
    long r=sys(499+1000,0,0,0,0,0,0,&failed);      /* A syscall with no number here. */
    if(!failed||r!=78)return 90;
    failed=0;long fd=sys(5,(long)"/data",0x1000000,0,0,0,0,&failed);if(failed)return 91;
    failed=0;r=sys(92,fd,9999,0,0,0,0,&failed);     /* fcntl with a command that stops by name. */
    if(!failed||r!=78)return 92;
    failed=0;r=sys(3,fd,(long)b,6,0,0,0,&failed);   /* Everything else still works. */
    if(failed||r!=6||b[0]!='c')return 93;
    return 42;
}'''


class Scout(unittest.TestCase):
    def setUp(self):
        self.runner=tests.NativeRuntimeTests('run')
    def guest(self,**env):
        with tempfile.TemporaryDirectory() as view:
            (pathlib.Path(view)/'data').write_bytes(b'cached')
            with mock.patch.dict(os.environ,env):
                return self.runner.guest(SOURCE,view=view)
    def test_named_stops_answer_real_errors_and_the_list_says_what_is_sure(self):
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,'scout.json')
            result=self.guest(LUMENWING_SCOUT=path)
            self.assertEqual(result['exitCode'],42)
            entries=json.load(open(path))
            self.assertTrue(entries['scouting'])
            self.assertEqual([e['sure'] for e in entries['entries']],[True,False])
            self.assertEqual([e['answer'] for e in entries['entries']],['errno 78','errno 78'])
            self.assertIn('1499',entries['entries'][0]['what'])
            self.assertIn('fcntl command 9999',entries['entries'][1]['what'])
            # The trace says what it is, and can be written.
            self.assertEqual(len(json.loads(json.dumps(result,default=str))['scouting']['entries']),2)
    def test_off_by_default_a_missing_syscall_still_stops_by_name(self):
        with self.assertRaisesRegex(Exception,'Unsupported Darwin syscall 1499'):
            self.guest()
    def test_a_scouting_run_refuses_input(self):
        with mock.patch.dict(os.environ,LUMENWING_SCOUT='/tmp/x',LUMENWING_INPUT_DIR='/tmp/y'):
            with self.assertRaisesRegex(ValueError,'takes no input'):arm64_scout.require_no_input()
    def test_only_named_stops_are_scouted(self):
        self.assertTrue(arm64_scout.is_named_stop(ValueError('fcntl command 44 is not implemented')))
        self.assertFalse(arm64_scout.is_named_stop(ValueError('Malformed WindowServer request')))
        self.assertFalse(arm64_scout.is_named_stop(ValueError('Guest CPU exception 7 at or near 0x1; no recovery was synthesized')))


if __name__=='__main__':unittest.main()
