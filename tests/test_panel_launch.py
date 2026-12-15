"""Check the live launcher's AppKit preference without starting another Xcode."""
import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
PANEL = 'com.apple.appkit.xpc.openAndSavePanelService'


class PanelLaunch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / 'tools/live/capture-profiled-source.py'
        tree = ast.parse(path.read_text())
        block, = [row for row in tree.body if isinstance(row, ast.If)
                  and 'NSUseRemoteSavePanel' in ast.unparse(row.test)]
        cls.program = compile(ast.Module(body=[block], type_ignores=[]), str(path), 'exec')

    def args(self, services='', existing=''):
        env = dict(LUMENWING_LAUNCH_SERVICES=services, LUMENWING_GUEST_ARGS=existing)
        exec(self.program, dict(env=env))
        return env['LUMENWING_GUEST_ARGS']

    def test_local_is_default(self):
        for services in ('', PANEL + '.other', 'other.' + PANEL):
            self.assertEqual(self.args(services), '-NSUseRemoteSavePanel NO')

    def test_service_and_arguments(self):
        self.assertEqual(self.args('abc,' + PANEL + ',xyz', '-Existing YES'),
                         '-Existing YES -NSUseRemoteSavePanel YES')

    def test_explicit_preference(self):
        for services, mode in ((PANEL, 'NO'), ('', 'YES')):
            explicit = '-NSUseRemoteSavePanel ' + mode
            self.assertEqual(self.args(services, explicit), explicit)
