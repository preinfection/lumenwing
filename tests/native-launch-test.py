#!/usr/bin/env python3
import contextlib, importlib.util, io, json, unittest
from pathlib import Path
from unittest.mock import patch, Mock
p=Path(__file__).resolve().parents[1]/'wsl/native-launch.py'
spec=importlib.util.spec_from_file_location('native_launch',p)
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)

class NativeLaunchTests(unittest.TestCase):
    def test_names_reject_traversal_and_shell_syntax(self):
        for name in ['..','../Flycut','a/b',';echo hi','-option','']:
            with self.subTest(name=name), self.assertRaises(ValueError): module.app_info(name)
    def test_readiness_ignores_unmapped_windows(self):
        tree=' 0x123 "Preferences": ("Flycut" "Flycut")\n 0x124 "Status bar": ("Flycut" "Flycut")\n 0x125 "Other": ("Other" "Other")'
        replies=[Mock(stdout=tree),Mock(stdout='Map State: IsUnMapped'),Mock(stdout='Map State: IsViewable')]
        with patch.object(module.subprocess,'run',side_effect=replies):
            self.assertEqual(module.visible_windows('Flycut'),['0x124'])
    def run_main(self,windows,child=None):
        output=io.StringIO()
        with patch.object(module.sys,'argv',['native-launch.py','Flycut']), patch.object(module,'app_info',return_value=(Path('/fake'), 'Flycut')), patch.object(module,'visible_windows',side_effect=windows), patch.object(module.subprocess,'run',return_value=Mock(stdout='')), patch.object(module.subprocess,'Popen',return_value=child) as popen, contextlib.redirect_stdout(output):
            code=module.main()
        return code,[json.loads(s) for s in output.getvalue().splitlines()],popen
    def test_existing_window_avoids_duplicate_process(self):
        code,events,popen=self.run_main([['0x123']])
        self.assertEqual(code,0); self.assertTrue(events[-1]['existing']); popen.assert_not_called()
    def test_early_exit_is_failure(self):
        code,events,_=self.run_main([[]],Mock(pid=123,poll=Mock(return_value=7)))
        self.assertEqual(code,1); self.assertEqual(events[-1]['exitCode'],7)
    def test_process_without_visible_ui_is_not_ready(self):
        with patch.object(module.time,'monotonic',side_effect=[0,21]):
            code,events,_=self.run_main([[]],Mock(pid=123))
        self.assertEqual(code,1); self.assertEqual(events[-1]['state'],'failed')
    def test_ready_requires_visible_window(self):
        code,events,_=self.run_main([[],['0x456']],Mock(pid=123,poll=Mock(return_value=None)))
        self.assertEqual(code,0); self.assertEqual(events[-1]['windows'],['0x456'])

if __name__=='__main__': unittest.main(verbosity=2)
